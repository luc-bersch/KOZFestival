"""Herstel en uitnodigingen blijven ingetrokken, ook bij concurrerend gebruik."""

from datetime import timedelta

from django.contrib.auth.tokens import default_token_generator
from django.db import connection, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from uren.models import Invitation, PasswordResetGrant, User
from uren.security import hash_token
from . import test_financial_interleavings as races
from .factories import mark_recent, passkey, user


PASSWORD = {"new_password1": "Nieuwe-veilige-testzin-2026", "new_password2": "Nieuwe-veilige-testzin-2026"}


class RevocationTests(TestCase):
    def setUp(self):
        self.owner = user(username="owner", is_admin=True)
        self.issuer = user(username="issuer", is_admin=True)
        self.person = user(username="recipient")
        self.invite = Invitation.objects.create(created_by=self.issuer,
            token_hash=hash_token("invite"), roles=["admin"], multi_use=True,
            expires_at=timezone.now()+timedelta(hours=1))
        self.grant = PasswordResetGrant.objects.create(created_by=self.issuer,
            user=self.person, token_hash=hash_token("grant"),
            expires_at=timezone.now()+timedelta(hours=1))

    def assert_revoked(self):
        self.invite.refresh_from_db()
        self.grant.refresh_from_db()
        self.assertIsNotNone(self.invite.revoked_at)
        self.assertIsNotNone(self.grant.used_at)
        self.assertFalse(self.invite.usable)
        self.assertFalse(self.grant.usable)
        self.assertEqual(Client().get(reverse("invitation_accept", args=["invite"])).status_code, 403)
        self.assertEqual(Client().post(reverse("admin_password_reset_confirm", args=["grant"]), PASSWORD).status_code, 403)

    def test_block_then_unblock_does_not_revive_issued_authorisations(self):
        self.issuer.status = User.Status.BLOCKED
        self.issuer.save(update_fields=["status"])
        self.issuer.status = User.Status.ACTIVE
        self.issuer.save(update_fields=["status"])
        self.assert_revoked()

    def test_demote_then_promote_does_not_revive_issued_authorisations(self):
        self.issuer.is_admin = False
        self.issuer.save(update_fields=["is_admin"])
        self.issuer.is_admin = True
        self.issuer.save(update_fields=["is_admin"])
        self.assert_revoked()

    def test_account_delete_revokes_issued_authorisations(self):
        key = passkey(self.owner)
        self.client.force_login(self.owner)
        mark_recent(self.client, key)
        response = self.client.post(reverse("account_delete", args=[self.issuer.pk]))
        self.assertEqual(response.status_code, 302)
        self.assert_revoked()

    def test_use_checks_current_issuer_even_for_legacy_rows(self):
        # Simuleer een oude rij, van vóór de nieuwe intrekking bij save().
        User.objects.filter(pk=self.issuer.pk).update(is_admin=False)
        self.assertFalse(Invitation.objects.get(pk=self.invite.pk).usable)
        self.assertFalse(PasswordResetGrant.objects.get(pk=self.grant.pk).usable)
        self.assertEqual(Client().post(reverse("admin_password_reset_confirm", args=["grant"]), PASSWORD).status_code, 403)
        self.assertEqual(Client().get(reverse("invitation_accept", args=["invite"])).status_code, 403)

    def test_recipient_block_then_unblock_does_not_revive_reset(self):
        self.person.status = User.Status.BLOCKED
        self.person.save(update_fields=["status"])
        self.person.status = User.Status.ACTIVE
        self.person.save(update_fields=["status"])
        self.grant.refresh_from_db()
        self.assertFalse(self.grant.usable)

    def test_password_save_invalidates_grants_atomically(self):
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.person.set_password("changed")
            self.person.save(update_fields=["password"])
            self.assertFalse(PasswordResetGrant.objects.filter(user=self.person, used_at=None).exists())
            raise RuntimeError("rollback")
        self.grant.refresh_from_db()
        self.assertTrue(self.grant.usable)

    def test_unrelated_save_does_not_revoke(self):
        self.issuer.full_name = "Andere naam"
        self.issuer.save(update_fields=["full_name"])
        self.person.save(update_fields=["last_login"])
        self.invite.refresh_from_db()
        self.grant.refresh_from_db()
        self.assertTrue(self.invite.usable)
        self.assertTrue(self.grant.usable)


@override_settings(ROOT_URLCONF="uren.tests.reset_urls")
class ResetInterleavingTests(TransactionTestCase):
    serialized_rollback = True
    interleave = races.FinancialInterleavingTests.interleave

    def setUp(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.issuer = user(username="issuer", is_admin=True)
        self.person = user(username="recipient")
        self.grant = PasswordResetGrant.objects.create(created_by=self.issuer,
            user=self.person, token_hash=hash_token("grant"),
            expires_at=timezone.now()+timedelta(hours=1))
        self.email_client = Client()
        self.uid = urlsafe_base64_encode(force_bytes(self.person.pk))
        self.token = default_token_generator.make_token(self.person)
        response = self.email_client.get(reverse("password_reset_confirm", args=[self.uid, self.token]))
        self.assertEqual(response.status_code, 302)
        self.email_url = response.url

    def email_reset(self):
        return self.email_client.post(self.email_url, PASSWORD)

    def grant_reset(self):
        return Client().post(reverse("admin_password_reset_confirm", args=["grant"]), PASSWORD)

    def test_email_reset_invalidates_separate_grant(self):
        self.assertEqual(self.email_reset().status_code, 302)
        self.assertEqual(self.grant_reset().status_code, 403)

    def test_email_reset_wins_concurrent_grant(self):
        first, second = self.interleave(User, "save", self.email_reset, self.grant_reset)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 403)

    def test_grant_reset_wins_concurrent_email(self):
        first, second = self.interleave(User, "save", self.grant_reset, self.email_reset)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(second.context["validlink"])

    def test_two_email_resets_cannot_both_consume_same_token(self):
        other = Client()
        other.get(reverse("password_reset_confirm", args=[self.uid, self.token]))
        first, second = self.interleave(User, "save", self.email_reset,
            lambda: other.post(self.email_url, PASSWORD))
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(second.context["validlink"])

    def test_issuer_revocation_wins_concurrent_grant(self):
        user(username="other-admin", is_admin=True)

        def revoke():
            self.issuer.is_admin = False
            self.issuer.save(update_fields=["is_admin"])

        # De checkpoint zit na het nemen van de domeinlock, vóór de save.
        from uren.locking import serialised
        _, response = self.interleave(User, "save", serialised(revoke), self.grant_reset)
        self.assertEqual(response.status_code, 403)
