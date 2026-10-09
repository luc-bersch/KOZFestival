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
