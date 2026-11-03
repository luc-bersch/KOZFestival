from django.test import Client, TestCase
from django.urls import reverse

from uren.models import AuditEvent

from .factories import mark_recent, passkey, user


class AccountEmailTests(TestCase):
    def setUp(self):
        self.account = user(
            username="emailinstellingen",
            full_name="Eline E-mail",
            email=None,
        )
        self.key = passkey(self.account)
        self.client = Client()
        self.client.force_login(self.account)

    def confirm_email_change(self):
        mark_recent(self.client, self.key, purpose="account_email")

    def test_account_page_shows_email_settings(self):
        response = self.client.get(reverse("passkey_manage"))

        self.assertContains(response, "Mijn account")
        self.assertContains(response, "E-mailadres")
        # Sinds 2.0 staat het formulier in een sheet "E-mailadres" met "Opslaan".
        self.assertContains(response, '<input type="hidden" name="actie" value="email">', html=False)
        self.assertContains(response, 'name="email"', html=False)
        self.assertContains(
            response,
            'data-passkey-purpose="account_email"',
            html=False,
        )

    def test_general_confirmation_cannot_change_email(self):
        mark_recent(self.client, self.key)

        response = self.client.post(
            reverse("passkey_manage"),
            {"email": "nieuw@example.nl"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Bevestig deze actie eerst met de schermvergrendeling van je toestel.",
        )
        self.account.refresh_from_db()
        self.assertIsNone(self.account.email)

    def test_user_can_add_change_and_remove_email(self):
        self.confirm_email_change()
        response = self.client.post(
            reverse("passkey_manage"),
            {"email": "  ELINE@EXAMPLE.NL  "},
        )

        self.assertRedirects(response, reverse("passkey_manage"))
        self.account.refresh_from_db()
        self.assertEqual(self.account.email, "eline@example.nl")
        event = AuditEvent.objects.get(action="account.email_updated")
        self.assertEqual(event.target_id, str(self.account.pk))
        self.assertEqual(event.details, {"change": "toegevoegd"})
        self.assertNotIn("passkey_id", self.client.session)

        self.confirm_email_change()
        self.client.post(
            reverse("passkey_manage"),
            {"email": "ander@example.nl"},
        )
        self.account.refresh_from_db()
        self.assertEqual(self.account.email, "ander@example.nl")
        self.assertTrue(
            AuditEvent.objects.filter(
                action="account.email_updated",
                details={"change": "gewijzigd"},
            ).exists()
        )

        self.confirm_email_change()
        self.client.post(reverse("passkey_manage"), {"email": ""})
        self.account.refresh_from_db()
        self.assertIsNone(self.account.email)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="account.email_updated",
                details={"change": "verwijderd"},
            ).exists()
        )

    def test_email_must_be_unique_case_insensitively(self):
        user(
            username="anderaccount",
            full_name="Ander Account",
            email="gebruikt@example.nl",
        )
        self.confirm_email_change()

        response = self.client.post(
            reverse("passkey_manage"),
            {"email": "GEBRUIKT@example.nl"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Dit e-mailadres wordt al door een ander account gebruikt.",
        )
        self.account.refresh_from_db()
        self.assertIsNone(self.account.email)
        self.assertFalse(
            AuditEvent.objects.filter(action="account.email_updated").exists()
        )
