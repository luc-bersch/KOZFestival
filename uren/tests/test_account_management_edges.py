"""Rechten en status van accounts wijzigen: de randen.

Wie rechten krijgt of verliest, verandert wat hij mag met uren en geld. Een
uitzondering op de passkeyplicht hoort niet mee te verhuizen naar een
beheerrol, een geblokkeerd account hoort meteen uitgelogd te zijn, en een
reset van alle urentellers mag niet half gebeuren.
"""

from datetime import timedelta

from django.contrib.sessions.models import Session
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import AuditEvent, CreditEntry, CreditRule, CreditType, Invitation, TimeEntry, User

from .factories import mark_recent, passkey, user


class AccountAccessTests(TestCase):
    def setUp(self):
        self.admin = user(username="beheer", full_name="Bea Beheer", is_volunteer=False, is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.person = user(username="vera")

    def set_access(self, account, **data):
        mark_recent(self.client, self.key)
        return self.client.post(reverse("account_activate", args=[account.pk]), data)

    def test_an_account_cannot_be_marked_deleted_through_the_access_form(self):
        self.set_access(self.person, volunteer="on", status=User.Status.DELETED)
        self.person.refresh_from_db()
        self.assertEqual(self.person.status, User.Status.ACTIVE)
        self.assertFalse(AuditEvent.objects.filter(action="account.access_updated").exists())

    def test_a_badge_only_account_cannot_be_an_admin(self):
        self.set_access(self.person, volunteer="on", admin="on", badge_only="on", status="active")
        self.person.refresh_from_db()
        self.assertFalse(self.person.is_admin)
        self.assertTrue(self.person.has_usable_password())

    def test_a_passkey_exemption_does_not_survive_a_promotion(self):
        User.objects.filter(pk=self.person.pk).update(
            passkey_requirement=User.PasskeyRequirement.EXEMPT,
            passkey_exemption_reason="Oude telefoon",
            passkey_exempt_until=timezone.now() + timedelta(days=30),
        )
        self.set_access(self.person, volunteer="on", controller="on", status="active")
        self.person.refresh_from_db()
        self.assertTrue(self.person.is_controller)
        self.assertEqual(self.person.passkey_requirement, User.PasskeyRequirement.INHERIT)
        self.assertEqual(self.person.passkey_exemption_reason, "")
        self.assertIsNone(self.person.passkey_exempt_until)
        self.assertEqual(self.person.passkey_policy_updated_by, self.admin)
        self.assertTrue(AuditEvent.objects.filter(action="security.passkey_exception_updated",
                                                  target_id=str(self.person.pk)).exists())
        event = AuditEvent.objects.get(action="account.access_updated")
        self.assertIs(event.details["passkey_exception_cleared"], True)

    def test_blocking_someone_ends_their_open_sessions(self):
        phone = Client()
        phone.force_login(self.person)
        self.assertEqual(phone.get(reverse("dashboard")).status_code, 200)
        self.set_access(self.person, volunteer="on", status="blocked")
        self.person.refresh_from_db()
        self.assertFalse(self.person.is_active)
        self.assertFalse(any(
            session.get_decoded().get("_auth_user_id") == str(self.person.pk)
            for session in Session.objects.all()
        ))
        self.assertRedirects(phone.get(reverse("dashboard")), f"{reverse('login')}?next={reverse('dashboard')}",
                             fetch_redirect_response=False)

    def test_an_admin_who_blocks_himself_is_logged_out(self):
        user(username="tweede", full_name="Twee Beheer", is_volunteer=False, is_admin=True)
        response = self.set_access(self.admin, admin="on", status="blocked")
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_an_admin_who_gives_up_the_role_lands_on_his_dashboard(self):
        user(username="tweede", full_name="Twee Beheer", is_volunteer=False, is_admin=True)
        response = self.set_access(self.admin, volunteer="on", status="active")
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.is_admin)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 403)

    def test_deleting_an_already_deleted_account_changes_nothing(self):
        mark_recent(self.client, self.key)
        self.client.post(reverse("account_delete", args=[self.person.pk]))
        self.person.refresh_from_db()
        self.assertEqual(self.person.status, User.Status.DELETED)
        before = AuditEvent.objects.count()
        mark_recent(self.client, self.key)
        response = self.client.post(reverse("account_delete", args=[self.person.pk]), follow=True)
        self.assertContains(response, "al verwijderd")
        self.assertEqual(AuditEvent.objects.count(), before)


class HoursResetTests(TestCase):
    def setUp(self):
        self.admin = user(username="beheer", full_name="Bea Beheer", is_volunteer=False, is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        money = CreditType.objects.get(key="uitbetaling")
        CreditRule.objects.create(credit_type=money, name="Uurloon", amount=5)
        start = timezone.now() - timedelta(days=1, hours=6)
        self.done = user(username="klaar", full_name="Karel Klaar")
        TimeEntry.objects.create(volunteer=self.done, started_at=start, ended_at=start + timedelta(hours=4),
                                 source="manual", status="approved")
        self.waiting = user(username="wacht", full_name="Wim Wacht")
        TimeEntry.objects.create(volunteer=self.waiting, started_at=start, ended_at=start + timedelta(hours=2),
                                 source="manual", status="pending")

    def test_one_pending_entry_stops_the_reset_for_everyone(self):
        response = self.client.post(reverse("all_account_hours_reset"), follow=True)
        self.assertContains(response, "Wim Wacht heeft nog een lopende of te beoordelen registratie")
        self.assertEqual(set(User.objects.values_list("current_hours_cycle", flat=True)), {1})
        self.assertFalse(CreditEntry.objects.filter(kind=CreditEntry.Kind.FROZEN).exists())

    def test_once_resolved_everyone_moves_on_and_earnings_are_frozen(self):
        TimeEntry.objects.filter(volunteer=self.waiting).update(status="approved")
        mark_recent(self.client, self.key)
        self.client.post(reverse("all_account_hours_reset"))
        self.assertEqual(set(User.objects.values_list("current_hours_cycle", flat=True)), {2})
        frozen = dict(CreditEntry.objects.filter(kind=CreditEntry.Kind.FROZEN).values_list("user__username", "amount"))
        self.assertEqual({name: str(amount) for name, amount in frozen.items()},
                         {"klaar": "20.0000", "wacht": "10.0000"})


class InvitationRefusalTests(TestCase):
    def setUp(self):
        self.admin = user(username="beheer", full_name="Bea Beheer", is_volunteer=False, is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)

    def invite(self, **data):
        mark_recent(self.client, self.key)
        return self.client.post(reverse("invitation_create"), data, follow=True)

    def test_an_invitation_needs_a_role_and_a_general_link_a_name(self):
        self.assertContains(self.invite(), "Kies minimaal één rol")
        self.assertContains(self.invite(invite_type="general", volunteer="on", max_uses="5"),
                            "herkenbare naam")
        self.assertFalse(Invitation.objects.exists())
