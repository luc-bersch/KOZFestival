"""UI-punten uit de audit van 9 oktober 2026 die op de server te toetsen zijn.

De layoutpunten zelf staan in de Playwright-suite (``e2e/test_ui.py``); hier
staat wat aan de HTML of de view te zien is.
"""

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from uren.models import CreditRule, CreditType, PlatformSettings

from .factories import mark_recent, passkey, user


class FormsAreUnboundOnGetTests(TestCase):
    """UI-FB-02: een GET toonde formulieren alsof ze leeg waren verstuurd."""

    def setUp(self):
        self.admin = user(
            username="beheer",
            full_name="Bea Beheer",
            is_admin=True,
            email="bea.beheer@example.org",
        )
        mark_recent(self.client, passkey(self.admin))
        self.client.force_login(self.admin)

    def test_my_account_shows_the_current_email_address(self):
        response = self.client.get(reverse("passkey_manage"))
        html = response.content.decode()
        self.assertFalse(response.context["email_form"].is_bound)
        self.assertIn('value="bea.beheer@example.org"', html)
        self.assertNotIn("errorlist", html)

    def test_resubmitting_the_untouched_email_form_keeps_the_address(self):
        """Wat een browser doet: het getoonde formulier ongewijzigd opslaan."""
        page = self.client.get(reverse("passkey_manage"))
        shown = page.context["email_form"]["email"].value()
        self.client.post(reverse("passkey_manage"), {"actie": "email", "email": shown})
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.email, "bea.beheer@example.org")

    def test_platform_shows_name_and_slogan_without_errors(self):
        PlatformSettings.objects.update_or_create(
            pk=1, defaults={"name": "Zomerfeest", "slogan": "Samen bouwen"}
        )
        response = self.client.get(reverse("platform_settings_edit"))
        html = response.content.decode()
        self.assertFalse(response.context["form"].is_bound)
        self.assertIn('value="Zomerfeest"', html)
        self.assertIn('value="Samen bouwen"', html)
        self.assertNotIn("Dit veld is verplicht", html)

    def test_rule_edit_shows_the_rule(self):
        rule = CreditRule.objects.create(
            credit_type=CreditType.objects.get(key="uitbetaling"),
            name="Uurtarief opbouw",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("5"),
            order=0,
        )
        response = self.client.get(reverse("credit_rule_edit", args=[rule.pk]))
        html = response.content.decode()
        self.assertFalse(response.context["form"].is_bound)
        self.assertFalse(response.context["condition_form"].is_bound)
        self.assertIn('value="Uurtarief opbouw"', html)
        self.assertNotIn("Dit veld is verplicht", html)

    def test_a_post_still_binds_the_chosen_form(self):
        response = self.client.post(
            reverse("passkey_manage"), {"actie": "email", "email": "geen-adres"}
        )
        self.assertTrue(response.context["email_form"].is_bound)
        self.assertFalse(response.context["payout_form"].is_bound)


class OfflinePageTests(TestCase):
    """UI-FB-15: de geïnstalleerde app toonde offline een kale browserfout."""

    def test_offline_page_carries_no_personal_data(self):
        person = user(username="offline", full_name="Olga Offline")
        self.client.force_login(person)
        response = self.client.get(reverse("offline"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("<h1>Geen verbinding</h1>", html)
        self.assertNotIn("Olga", html)
        self.assertNotIn("csrfmiddlewaretoken", html)

    def test_the_service_worker_precaches_it_and_falls_back_to_it(self):
        import json

        body = self.client.get(reverse("service_worker")).content.decode()
        shell = json.loads(body.split("const SHELL = ", 1)[1].split(";", 1)[0])
        self.assertIn(reverse("offline"), shell)
        self.assertIn('request.mode === "navigate"', body)
        self.assertIn("caches.match(OFFLINE_URL)", body)


class SmallTextFixesTests(TestCase):
    def test_invitation_roles_read_as_a_sentence(self):
        """UI-FB-34: "Na activatie kun je: eigen uren."."""
        from uren.models import Invitation

        invitation = Invitation(roles=["volunteer"])
        self.assertEqual(invitation.roles_sentence, "je eigen uren bijhouden")
        invitation.roles = ["volunteer", "controller", "admin"]
        self.assertEqual(
            invitation.roles_sentence,
            "je eigen uren bijhouden, aanwezigheid controleren en het platform beheren",
        )

    def test_no_table_has_an_empty_header(self):
        """UI-FB-18: axe empty-table-header bij elke actiekolom."""
        from pathlib import Path

        from django.conf import settings

        offenders = [
            str(path) for path in (Path(settings.BASE_DIR) / "templates").rglob("*.html")
            if "<th></th>" in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(offenders, [])


class AdminManualMessagesTests(TestCase):
    """W-FB-04: een beheerder kreeg "direct goedgekeurd" terwijl de uren wachtten."""

    def test_admin_manual_hours_say_they_await_review(self):
        from datetime import timedelta

        from django.utils import timezone

        from uren.models import PlatformSettings, TimeEntry

        PlatformSettings.objects.update_or_create(
            pk=1,
            defaults={
                "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
                "passkey_policy_reason": "test",
            },
        )
        admin = user(username="beheerhandmatig", is_admin=True)
        user(username="tweedebeheerder", is_admin=True)
        self.client.force_login(admin)
        start = timezone.localtime(timezone.now() - timedelta(hours=5))
        response = self.client.post(
            reverse("manual_entry"),
            {
                "started_at": start.strftime("%Y-%m-%dT%H:%M"),
                "ended_at": (start + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M"),
                "note": "",
            },
            follow=True,
        )
        entry = TimeEntry.objects.get(volunteer=admin)
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        texts = [str(message) for message in response.context["messages"]]
        self.assertIn("De uren staan klaar voor beoordeling.", texts)

    def test_admin_manual_clock_out_says_it_awaits_review(self):
        from uren.models import PlatformSettings, TimeEntry

        PlatformSettings.objects.update_or_create(
            pk=1,
            defaults={
                "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
                "passkey_policy_reason": "test",
            },
        )
        admin = user(username="beheerklok", is_admin=True)
        user(username="tweedebeheerder2", is_admin=True)
        self.client.force_login(admin)
        self.client.post(reverse("manual_clock_action"), {"action": "in", "idempotency_key": "a1"})
        response = self.client.post(
            reverse("manual_clock_action"),
            {"action": "out", "idempotency_key": "a2"},
            follow=True,
        )
        entry = TimeEntry.objects.get(volunteer=admin)
        self.assertNotEqual(entry.status, TimeEntry.Status.APPROVED)
        texts = " ".join(str(message) for message in response.context["messages"])
        self.assertNotIn("direct goedgekeurd", texts)
        self.assertIn("klaar voor beoordeling", texts)
