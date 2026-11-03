import re
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from uren.models import AuditEvent, PasswordResetGrant
from .factories import mark_recent, passkey, user


@override_settings(EMAIL_HOST="")
class PasswordResetTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="herstelbeheer",
            full_name="Heleen Herstel",
            is_volunteer=False,
            is_admin=True,
        )
        self.admin_key = passkey(self.admin)
        self.volunteer = user(username="wachtwoordkwijt")
        self.client.force_login(self.admin)
        mark_recent(self.client, self.admin_key)

    def _create_link(self):
        response = self.client.post(
            reverse("admin_password_reset_create", args=[self.volunteer.pk])
        )
        self.assertEqual(response.status_code, 200)
        match = re.search(
            r'/wachtwoord/beheer/([^/"<>]+)/',
            response.content.decode(),
        )
        self.assertIsNotNone(match)
        return match.group(1)

    def test_login_always_shows_password_help_without_smtp(self):
        self.client.logout()
        login_page = self.client.get(reverse("login"))
        self.assertContains(login_page, "Wachtwoord vergeten?")
        self.assertContains(login_page, f'href="{reverse("password_help")}"', html=False)
        help_page = self.client.get(reverse("password_help"))
        self.assertContains(help_page, "Vraag bij de crewbalie of een beheerder om een herstellink.")
        self.assertNotContains(help_page, "Herstellink aanvragen")

    def test_admin_link_resets_password_once_and_ends_existing_sessions(self):
        volunteer_client = Client()
        volunteer_client.force_login(self.volunteer)
        token = self._create_link()

        public_client = Client()
        reset_page = public_client.get(
            reverse("admin_password_reset_confirm", args=[token])
        )
        self.assertIn("no-store", reset_page["Cache-Control"])
        response = public_client.post(
            reverse("admin_password_reset_confirm", args=[token]),
            {
                "new_password1": "Een-nieuw-veilig-wachtwoord-42",
                "new_password2": "Een-nieuw-veilig-wachtwoord-42",
            },
        )
        self.assertRedirects(response, reverse("login"))
        self.volunteer.refresh_from_db()
        self.assertTrue(
            self.volunteer.check_password("Een-nieuw-veilig-wachtwoord-42")
        )
        self.assertIsNotNone(PasswordResetGrant.objects.get().used_at)
        self.assertRedirects(
            volunteer_client.get(reverse("dashboard")),
            f"{reverse('login')}?next={reverse('dashboard')}",
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                action="account.password_reset_completed",
                target_id=str(self.volunteer.pk),
            ).exists()
        )
        self.assertEqual(
            Client()
            .get(reverse("admin_password_reset_confirm", args=[token]))
            .status_code,
            403,
        )

    def test_using_one_admin_reset_link_invalidates_other_open_links(self):
        first = self._create_link()
        second = self._create_link()
        response = Client().post(
            reverse("admin_password_reset_confirm", args=[first]),
            {
                "new_password1": "Een-nieuw-veilig-wachtwoord-42",
                "new_password2": "Een-nieuw-veilig-wachtwoord-42",
            },
        )
        self.assertRedirects(response, reverse("login"))
        self.assertFalse(
            PasswordResetGrant.objects.filter(
                user=self.volunteer,
                used_at__isnull=True,
            ).exists()
        )
        self.assertEqual(
            Client()
            .get(reverse("admin_password_reset_confirm", args=[second]))
            .status_code,
            403,
        )
