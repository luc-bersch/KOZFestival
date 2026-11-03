from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from uren.models import AuditEvent, PasskeyRecovery, TimeEntry, User
from .factories import mark_recent, passkey, user


class AccountRoleManagementTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="rollenbeheer",
            full_name="Ria Rollenbeheer",
            is_volunteer=False,
            is_admin=True,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def test_last_active_admin_cannot_be_demoted(self):
        response = self.client.post(
            reverse("account_activate", args=[self.admin.pk]),
            {"volunteer": "on"},
            follow=True,
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        self.assertContains(response, User.LAST_ACTIVE_ADMIN_ERROR)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_admin)
        self.assertFalse(self.admin.is_superuser)

    def test_only_active_admin_is_disabled_in_role_form(self):
        # Sinds 2.0 staat het rechtenformulier op de pagina van het account.
        response = self.client.get(reverse("account_detail", args=[self.admin.pk]))
        self.assertContains(
            response, f'action="{reverse("account_activate", args=[self.admin.pk])}"', html=False
        )
        self.assertContains(response, "laatste beheerder")
        self.assertContains(response, '<input type="checkbox" checked disabled>', html=False)
        self.assertContains(response, 'name="admin" value="on"', html=False)
        self.assertNotContains(response, '<input type="checkbox" name="admin"', html=False)

    def test_admin_can_demote_self_when_another_active_admin_exists(self):
        user(
            username="reservebeheer",
            full_name="Renske Reserve",
            is_volunteer=False,
            is_admin=True,
        )
        response = self.client.post(
            reverse("account_activate", args=[self.admin.pk]),
            {"volunteer": "on"},
        )
        self.assertRedirects(response, reverse("dashboard"))
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.is_admin)
        self.assertFalse(self.admin.is_staff)
        self.assertFalse(self.admin.is_superuser)
        self.assertTrue(self.admin.is_volunteer)

    def test_active_account_must_keep_at_least_one_role(self):
        volunteer = user(username="zonderrol")
        response = self.client.post(
            reverse("account_activate", args=[volunteer.pk]),
            {},
            follow=True,
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        self.assertContains(response, "minimaal één recht")
        volunteer.refresh_from_db()
        self.assertTrue(volunteer.is_volunteer)

    def test_account_with_open_timer_cannot_be_blocked_or_lose_volunteer_role(self):
        volunteer = user(username="actiefaanhetwerk")
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=timezone.now(),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
        )
        response = self.client.post(
            reverse("account_activate", args=[volunteer.pk]),
            {
                "volunteer": "on",
                "status": User.Status.BLOCKED,
            },
            follow=True,
        )
        self.assertContains(response, "lopende registratie")
        volunteer.refresh_from_db()
        self.assertEqual(volunteer.status, User.Status.ACTIVE)

        response = self.client.post(
            reverse("account_activate", args=[volunteer.pk]),
            {
                "controller": "on",
                "status": User.Status.ACTIVE,
            },
            follow=True,
        )
        self.assertContains(response, "Eigen uren")
        volunteer.refresh_from_db()
        self.assertTrue(volunteer.is_volunteer)

    def test_last_active_admin_cannot_be_deleted_through_model(self):
        with self.assertRaisesMessage(
            ValidationError, User.LAST_ACTIVE_ADMIN_ERROR
        ):
            self.admin.delete()

    def test_admin_can_block_and_reactivate_an_account(self):
        volunteer = user(username="tijdelijkgeblokkeerd")
        volunteer_client = self.client_class()
        volunteer_client.force_login(volunteer)
        response = self.client.post(
            reverse("account_activate", args=[volunteer.pk]),
            {"volunteer": "on", "status": User.Status.BLOCKED},
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        volunteer.refresh_from_db()
        self.assertEqual(volunteer.status, User.Status.BLOCKED)
        self.assertFalse(volunteer.is_active)
        self.assertNotIn("_auth_user_id", volunteer_client.session)

        response = self.client.post(
            reverse("account_activate", args=[volunteer.pk]),
            {"volunteer": "on", "status": User.Status.ACTIVE},
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        volunteer.refresh_from_db()
        self.assertEqual(volunteer.status, User.Status.ACTIVE)
        self.assertTrue(volunteer.is_active)

    def test_admin_can_remove_account_and_preserve_historical_hours(self):
        volunteer = user(
            username="teverwijderen",
            email="opnieuw@example.nl",
        )
        volunteer_key = passkey(volunteer)
        recovery = PasskeyRecovery.objects.create(user=volunteer)
        entry = TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=timezone.now() - timedelta(hours=1),
            ended_at=timezone.now(),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )
        response = self.client.post(
            reverse("account_delete", args=[volunteer.pk]),
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        volunteer.refresh_from_db()
        volunteer_key.refresh_from_db()
        recovery.refresh_from_db()
        self.assertEqual(volunteer.status, User.Status.DELETED)
        self.assertFalse(volunteer.is_active)
        self.assertFalse(volunteer.is_volunteer)
        self.assertFalse(volunteer.is_controller)
        self.assertFalse(volunteer.is_admin)
        self.assertIsNone(volunteer.email)
        self.assertFalse(volunteer.has_usable_password())
        self.assertIsNotNone(volunteer_key.revoked_at)
        self.assertEqual(recovery.status, PasskeyRecovery.Status.REJECTED)
        self.assertTrue(TimeEntry.objects.filter(pk=entry.pk).exists())
        self.assertTrue(
            AuditEvent.objects.filter(
                action="account.deleted",
                target_id=str(volunteer.pk),
            ).exists()
        )
        self.assertNotContains(
            self.client.get(reverse("admin_accounts")),
            "@teverwijderen",
        )
        replacement = user(
            username="vervanger",
            email="opnieuw@example.nl",
        )
        self.assertEqual(replacement.email, "opnieuw@example.nl")

    def test_account_removal_blocks_self_last_admin_and_open_timer(self):
        response = self.client.post(
            reverse("account_delete", args=[self.admin.pk]),
            follow=True,
        )
        self.assertContains(response, "eigen account niet verwijderen")
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.status, User.Status.ACTIVE)

        volunteer = user(username="lopendeteller")
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=timezone.now(),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
        )
        response = self.client.post(
            reverse("account_delete", args=[volunteer.pk]),
            follow=True,
        )
        self.assertContains(response, "lopende registratie")
        volunteer.refresh_from_db()
        self.assertEqual(volunteer.status, User.Status.ACTIVE)

        reserve_admin = user(
            username="reservevoorverwijderen",
            full_name="Reserve Beheer",
            is_volunteer=False,
            is_admin=True,
        )
        response = self.client.post(
            reverse("account_delete", args=[reserve_admin.pk]),
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        reserve_admin.refresh_from_db()
        self.assertEqual(reserve_admin.status, User.Status.DELETED)

    def test_application_admin_role_does_not_grant_hidden_django_superuser(self):
        volunteer = user(username="nieuwebeheerder")
        response = self.client.post(
            reverse("account_activate", args=[volunteer.pk]),
            {"admin": "on", "status": User.Status.ACTIVE},
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        volunteer.refresh_from_db()
        self.assertTrue(volunteer.is_admin)
        self.assertFalse(volunteer.is_staff)
        self.assertFalse(volunteer.is_superuser)

    @override_settings(TIME_ZONE="UTC")
    def test_footer_uses_configured_timezone_and_short_name(self):
        response = self.client.get(reverse("dashboard"))
        content = response.content.decode()
        self.assertNotIn("<span>FeestBouwers Uren</span>", content)
        # De tijdzone staat sinds november 2026 niet meer in de voettekst.
        self.assertNotIn("Tijdzone:", content)
        # Sinds 2.0 staat de voettekst (slogan en privacy) alleen op de
        # losse schermen zonder navigatie, zoals inloggen.
        self.client.logout()
        content = self.client.get(reverse("login")).content.decode()
        self.assertIn("<span>We gaan een feestje bouwen!</span>", content)
        self.assertIn(f'href="{reverse("privacy")}"', content)
        self.assertNotIn("<span>FeestBouwers Uren</span>", content)
        self.assertNotIn("Tijdzone:", content)
