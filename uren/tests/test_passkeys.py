import base64
import json
import time
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from django.test import Client, TestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from webauthn.helpers.exceptions import InvalidRegistrationResponse
from uren.models import Passkey, PasskeyPairing, PasskeyRecovery, User
from .factories import mark_recent, passkey, user


class PasskeyCeremonyTests(TestCase):
    def setUp(self):
        self.user = user(username="passkeyuser")
        self.client.force_login(self.user)

    @patch("uren.webauthn.verify_registration_response")
    def test_registration_creates_passkey_and_local_confirmation(self, verify):
        start = self.client.post(reverse("passkey_registration_options"))
        self.assertEqual(start.status_code, 200)
        verify.return_value = SimpleNamespace(
            credential_id=b"new-credential",
            credential_public_key=b"cose-public-key",
            sign_count=0,
        )
        response = self.client.post(
            reverse("passkey_registration_complete"),
            data=json.dumps(
                {
                    "name": "Telefoon",
                    "credential": {"response": {"transports": ["internal"]}},
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        key = Passkey.objects.get(user=self.user)
        self.assertEqual(key.name, "Telefoon")
        self.assertEqual(key.transports, ["internal"])
        self.assertEqual(self.client.session["passkey_purpose"], "registration")

    def test_revoked_passkey_history_requires_approved_recovery(self):
        key = passkey(self.user)
        key.revoked_at = timezone.now()
        key.save(update_fields=("revoked_at",))

        response = self.client.post(reverse("passkey_registration_options"))

        self.assertEqual(response.status_code, 403)
        self.assertIn("herstel", response.json()["error"].lower())
        self.assertNotIn("webauthn_registration_challenge", self.client.session)
        manage = self.client.get(reverse("passkey_manage"))
        # Sinds 2.0: de koppelknop is uitgeschakeld en verwijst naar het
        # herstelverzoek bij een beheerder.
        self.assertContains(manage, "Vraag eerst hulp aan een beheerder")
        self.assertContains(
            manage,
            'type="button" disabled data-passkey-name-input="#current-device-name"',
            html=False,
        )
        self.assertNotContains(manage, "data-passkey-register ", html=False)
        self.assertNotContains(manage, "data-passkey-confirm-register", html=False)
        self.assertContains(manage, f'action="{reverse("passkey_recovery_request")}"', html=False)

    @patch("uren.webauthn.verify_registration_response")
    def test_registration_is_rechecked_when_existing_key_is_revoked_mid_ceremony(
        self,
        verify,
    ):
        key = passkey(self.user)
        mark_recent(self.client, key, purpose="passkey_management")
        start = self.client.post(reverse("passkey_registration_options"))
        self.assertEqual(start.status_code, 200)
        key.revoked_at = timezone.now()
        key.save(update_fields=("revoked_at",))

        response = self.client.post(
            reverse("passkey_registration_complete"),
            data=json.dumps(
                {
                    "name": "Nieuw toestel",
                    "credential": {"response": {"transports": ["internal"]}},
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("herstel", response.json()["error"].lower())
        verify.assert_not_called()
        self.assertEqual(Passkey.objects.filter(user=self.user).count(), 1)

    @patch("uren.webauthn.verify_registration_response")
    def test_approved_recovery_allows_new_key_after_all_keys_were_revoked(
        self,
        verify,
    ):
        old_key = passkey(self.user)
        old_key.revoked_at = timezone.now()
        old_key.save(update_fields=("revoked_at",))
        recovery = PasskeyRecovery.objects.create(
            user=self.user,
            status=PasskeyRecovery.Status.APPROVED,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        session = self.client.session
        session["passkey_recovery_id"] = recovery.pk
        session["passkey_recovery_until"] = int(
            (timezone.now() + timedelta(minutes=10)).timestamp()
        )
        session.save()
        start = self.client.post(reverse("passkey_registration_options"))
        self.assertEqual(start.status_code, 200)
        verify.return_value = SimpleNamespace(
            credential_id=b"recovered-credential",
            credential_public_key=b"recovered-public-key",
            sign_count=0,
        )

        response = self.client.post(
            reverse("passkey_registration_complete"),
            data=json.dumps(
                {
                    "name": "Herstelde telefoon",
                    "credential": {"response": {"transports": ["internal"]}},
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        recovery.refresh_from_db()
        self.assertEqual(recovery.status, PasskeyRecovery.Status.USED)
        self.assertTrue(
            Passkey.objects.filter(
                user=self.user,
                name="Herstelde telefoon",
                revoked_at__isnull=True,
            ).exists()
        )

    @patch("uren.webauthn.verify_authentication_response")
    def test_authentication_sets_requested_purpose_and_updates_counter(self, verify):
        key = passkey(self.user)
        response = self.client.post(
            reverse("passkey_authentication_options"),
            data=json.dumps({"purpose": "manual:new"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        verify.return_value = SimpleNamespace(new_sign_count=12)
        raw_id = base64.urlsafe_b64encode(bytes(key.credential_id)).decode().rstrip("=")
        response = self.client.post(
            reverse("passkey_authentication_complete"),
            data=json.dumps({"credential": {"rawId": raw_id}}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        key.refresh_from_db()
        self.assertEqual(key.sign_count, 12)
        self.assertEqual(self.client.session["passkey_purpose"], "manual:new")
        self.assertEqual(response.json()["recent_for"], 900)

    @patch("uren.webauthn.verify_authentication_response")
    def test_revoked_passkey_cannot_finish_authentication(self, verify):
        key = passkey(self.user)
        self.client.post(
            reverse("passkey_authentication_options"),
            data=json.dumps({"purpose": "privileged"}),
            content_type="application/json",
        )
        from django.utils import timezone

        key.revoked_at = timezone.now()
        key.save(update_fields=("revoked_at",))
        raw_id = base64.urlsafe_b64encode(bytes(key.credential_id)).decode().rstrip("=")
        response = self.client.post(
            reverse("passkey_authentication_complete"),
            data=json.dumps({"credential": {"rawId": raw_id}}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        verify.assert_not_called()

    def test_security_setup_ribbon_only_shows_without_active_device_key(self):
        self.user.is_admin = True
        self.user.save(update_fields=("is_admin",))
        key = passkey(self.user)

        ribbon = "Koppel eerst een toestel om wijzigingen te kunnen opslaan."
        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, ribbon)

        response = self.client.get(reverse("admin_dashboard"))
        self.assertNotContains(response, ribbon)

        key.revoked_at = timezone.now()
        key.save(update_fields=("revoked_at",))
        response = self.client.get(reverse("admin_dashboard"))
        self.assertContains(response, ribbon)
        self.assertContains(response, f'href="{reverse("passkey_manage")}"', html=False)

    def test_user_can_disconnect_an_old_device_but_not_the_last_one(self):
        first = passkey(self.user)
        second = Passkey.objects.create(
            user=self.user,
            name="Oude laptop",
            credential_id=b"old-laptop",
            public_key=b"test-public-key",
        )
        mark_recent(self.client, first, purpose="passkey_management")
        response = self.client.post(
            reverse("passkey_self_revoke", args=[second.pk])
        )
        self.assertRedirects(response, reverse("passkey_manage"))
        second.refresh_from_db()
        self.assertIsNotNone(second.revoked_at)

        mark_recent(self.client, first, purpose="passkey_management")
        response = self.client.post(
            reverse("passkey_self_revoke", args=[first.pk]),
            follow=True,
        )
        self.assertRedirects(response, reverse("passkey_manage"))
        self.assertContains(response, "laatste toestel")
        first.refresh_from_db()
        self.assertIsNone(first.revoked_at)

    def test_admin_cannot_disconnect_own_last_device_from_account_management(self):
        self.user.is_admin = True
        self.user.is_volunteer = False
        self.user.status = User.Status.ACTIVE
        self.user.save(update_fields=("is_admin", "is_volunteer", "status"))
        key = passkey(self.user)
        mark_recent(self.client, key)

        response = self.client.post(
            reverse("passkey_revoke", args=[key.pk]),
            follow=True,
        )

        self.assertRedirects(response, reverse("admin_accounts"))
        self.assertContains(response, "laatste toestel")
        key.refresh_from_db()
        self.assertIsNone(key.revoked_at)
        # De accountpagina biedt het loskoppelen van je enige toestel niet aan.
        detail = self.client.get(reverse("account_detail", args=[self.user.pk]))
        self.assertContains(detail, "Je enige toestel")
        self.assertNotContains(detail, reverse("passkey_revoke", args=[key.pk]))

    def test_admin_can_disconnect_another_users_last_device_for_recovery(self):
        self.user.is_admin = True
        self.user.status = User.Status.ACTIVE
        self.user.save(update_fields=("is_admin", "status"))
        admin_key = passkey(self.user)
        mark_recent(self.client, admin_key)
        other = user(username="toestelkwijt")
        other_key = passkey(other)

        response = self.client.post(
            reverse("passkey_revoke", args=[other_key.pk]),
        )

        self.assertRedirects(response, reverse("admin_accounts"))
        other_key.refresh_from_db()
        self.assertIsNotNone(other_key.revoked_at)

    @override_settings(WEBAUTHN_CHALLENGE_SECONDS=60)
    @patch("uren.webauthn.verify_authentication_response")
    def test_expired_authentication_challenge_is_rejected(self, verify):
        key = passkey(self.user)
        self.client.post(
            reverse("passkey_authentication_options"),
            data=json.dumps({"purpose": "privileged"}),
            content_type="application/json",
        )
        session = self.client.session
        session["webauthn_authentication_started_at"] = int(time.time()) - 61
        session.save()
        raw_id = base64.urlsafe_b64encode(bytes(key.credential_id)).decode().rstrip("=")
        response = self.client.post(
            reverse("passkey_authentication_complete"),
            data=json.dumps({"credential": {"rawId": raw_id}}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        verify.assert_not_called()

    @patch("uren.views.account.secrets.token_urlsafe", return_value="pair-token")
    @patch("uren.webauthn.verify_registration_response")
    def test_pairing_adds_new_device_without_revoking_source(
        self,
        verify_registration,
        _token,
    ):
        source = passkey(self.user)
        mark_recent(self.client, source, purpose="passkey_management")
        created = self.client.post(reverse("passkey_pairing_create"))
        self.assertEqual(created.status_code, 200)
        self.assertContains(created, "pair-token")

        new_device = Client()
        new_device.force_login(self.user)
        claimed = new_device.get(
            reverse("passkey_pairing_claim", args=["pair-token"])
        )
        self.assertRedirects(claimed, reverse("passkey_pairing_finish"))
        options = new_device.post(reverse("passkey_registration_options"))
        self.assertEqual(options.status_code, 200)

        verify_registration.return_value = SimpleNamespace(
            credential_id=b"paired-phone",
            credential_public_key=b"paired-public-key",
            sign_count=0,
        )
        completed = new_device.post(
            reverse("passkey_registration_complete"),
            data=json.dumps(
                {
                    "name": "Telefoon",
                    "credential": {"response": {"transports": ["internal"]}},
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(completed.status_code, 200)
        source.refresh_from_db()
        pairing = PasskeyPairing.objects.get()
        self.assertTrue(source.active)
        self.assertIsNotNone(pairing.used_at)
        self.assertEqual(
            list(
                self.user.passkeys.filter(revoked_at__isnull=True)
                .order_by("name")
                .values_list("name", flat=True)
            ),
            ["Telefoon", "Testtelefoon"],
        )
        reused = new_device.get(
            reverse("passkey_pairing_claim", args=["pair-token"])
        )
        self.assertEqual(reused.status_code, 403)

    @patch("uren.views.account.secrets.token_urlsafe", return_value="private-pair-token")
    def test_pairing_is_account_bound_and_revoking_source_invalidates_it(
        self,
        _token,
    ):
        source = passkey(self.user)
        mark_recent(self.client, source, purpose="passkey_management")
        self.client.post(reverse("passkey_pairing_create"))

        other = user(username="ander")
        other_client = Client()
        other_client.force_login(other)
        wrong_account = other_client.get(
            reverse("passkey_pairing_claim", args=["private-pair-token"])
        )
        self.assertEqual(wrong_account.status_code, 403)

        source.revoked_at = timezone.now()
        source.save(update_fields=("revoked_at",))
        revoked_source = self.client.get(
            reverse("passkey_pairing_claim", args=["private-pair-token"])
        )
        self.assertEqual(revoked_source.status_code, 403)

    def test_cross_device_authentication_does_not_restrict_transport(self):
        passkey(self.user)
        response = self.client.post(
            reverse("passkey_authentication_options"),
            data=json.dumps({"purpose": "privileged"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        descriptors = response.json()["allowCredentials"]
        self.assertEqual(len(descriptors), 1)
        self.assertNotIn("transports", descriptors[0])

    @patch(
        "uren.webauthn.verify_registration_response",
        side_effect=InvalidRegistrationResponse("Ongeldige passkeyrespons."),
    )
    def test_invalid_registration_response_returns_400_instead_of_500(self, _verify):
        self.client.post(reverse("passkey_registration_options"))
        response = self.client.post(
            reverse("passkey_registration_complete"),
            data=json.dumps({"credential": {}, "name": "Onjuist toestel"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Passkey.objects.filter(user=self.user).exists())


class PasskeyAccountIsolationTests(TestCase):
    def setUp(self):
        self.first = user(username="eerste")
        self.first_key = passkey(self.first)
        self.second = user(
            username="tweede",
            full_name="Tweede Beheerder",
            is_admin=True,
        )
        self.second_key = passkey(self.second)

    def test_logout_and_login_as_another_account_clears_recent_passkey(self):
        self.assertTrue(
            self.client.login(
                username=self.first.username,
                password="een-veilig-testwachtwoord",
            )
        )
        mark_recent(self.client, self.first_key)

        self.client.post(reverse("logout"))
        login = self.client.post(
            reverse("login"),
            {
                "username": self.second.username,
                "password": "een-veilig-testwachtwoord",
            },
        )

        self.assertRedirects(login, reverse("start"))
        self.assertNotIn("passkey_verified_at", self.client.session)
        self.assertNotIn("passkey_id", self.client.session)
        self.assertNotIn("passkey_purpose", self.client.session)
        denied = self.client.post(
            reverse("platform_settings_edit"),
            {"name": "Mag niet wijzigen", "slogan": "Zonder bevestiging"},
        )
        self.assertEqual(denied.status_code, 403)

    def test_direct_account_switch_also_clears_recent_passkey(self):
        self.assertTrue(
            self.client.login(
                username=self.first.username,
                password="een-veilig-testwachtwoord",
            )
        )
        mark_recent(self.client, self.first_key)

        switched = self.client.post(
            reverse("login"),
            {
                "username": self.second.username,
                "password": "een-veilig-testwachtwoord",
            },
        )

        self.assertRedirects(switched, reverse("start"))
        self.assertNotIn("passkey_verified_at", self.client.session)
        self.assertNotIn("passkey_id", self.client.session)
        self.assertNotIn("passkey_purpose", self.client.session)
        options = self.client.post(
            reverse("passkey_authentication_options"),
            data=json.dumps({"purpose": "privileged"}),
            content_type="application/json",
        )
        self.assertEqual(options.status_code, 200)
        allowed_ids = {
            descriptor["id"] for descriptor in options.json()["allowCredentials"]
        }
        expected = base64.urlsafe_b64encode(
            bytes(self.second_key.credential_id)
        ).decode().rstrip("=")
        previous = base64.urlsafe_b64encode(
            bytes(self.first_key.credential_id)
        ).decode().rstrip("=")
        self.assertEqual(allowed_ids, {expected})
        self.assertNotIn(previous, allowed_ids)
