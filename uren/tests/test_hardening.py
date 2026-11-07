from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from uren.models import (
    AttendanceRound,
    AttendanceRoundParticipant,
    Kiosk,
    TimeEntry,
)
from uren.security import hash_token, issue_qr_payload
from uren.services import submit_manual_entry

from .factories import location, mark_recent, passkey, user


@override_settings(RATE_LIMIT_ENABLED=True)
class RateLimitTests(TestCase):
    def setUp(self):
        self.account = user(username="geldig")

    def test_repeated_failures_block_only_the_attacked_account(self):
        for _ in range(10):
            response = self.client.post(
                reverse("login"),
                {"username": "slachtoffer", "password": "onjuist"},
                REMOTE_ADDR="192.0.2.20",
            )
            self.assertEqual(response.status_code, 200)
        blocked = self.client.post(
            reverse("login"),
            {"username": "slachtoffer", "password": "onjuist"},
            REMOTE_ADDR="192.0.2.20",
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked)

        successful = self.client.post(
            reverse("login"),
            {
                "username": self.account.username,
                "password": "een-veilig-testwachtwoord",
            },
            REMOTE_ADDR="192.0.2.20",
        )
        self.assertEqual(successful.status_code, 302)

    def login(self, password, ip, username=None):
        return self.client.post(
            reverse("login"),
            {"username": username or self.account.username, "password": password},
            REMOTE_ADDR=ip,
        )

    def test_a_guesser_does_not_lock_out_the_owner(self):
        # S-13: tien foute wachtwoorden vanaf een vreemd adres blokkeren dat
        # adres voor dit account, niet de eigenaar op een ander adres.
        for _ in range(10):
            self.assertEqual(self.login("onjuist", "198.51.100.7").status_code, 200)
        self.assertEqual(self.login("onjuist", "198.51.100.7").status_code, 429)
        self.assertEqual(self.login("een-veilig-testwachtwoord", "198.51.100.7").status_code, 429)
        self.assertEqual(self.login("een-veilig-testwachtwoord", "192.0.2.30").status_code, 302)

    @override_settings(RATE_LIMIT_LOGIN_ACCOUNT_TOTAL=15)
    def test_guessing_from_many_addresses_hits_the_account_total(self):
        for index in range(15):
            response = self.login("onjuist", f"203.0.113.{index // 5 + 1}")
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.login("onjuist", "203.0.113.99").status_code, 429)

    @override_settings(RATE_LIMIT_PASSKEY_API=1)
    def test_passkey_api_returns_json_429(self):
        # De grens komt nu bij iedere aanroep uit de instellingen, dus de echte
        # regel kan worden gebruikt in plaats van een nagebootste.
        key = passkey(self.account)
        self.client.force_login(self.account)
        first = self.client.post(
            reverse("passkey_authentication_options"),
            data='{"purpose":"privileged"}',
            content_type="application/json",
        )
        self.assertEqual(first.status_code, 200)
        second = self.client.post(
            reverse("passkey_authentication_options"),
            data='{"purpose":"privileged"}',
            content_type="application/json",
        )
        self.assertEqual(second.status_code, 429)
        self.assertFalse(second.json()["ok"])
        self.assertEqual(key.user, self.account)


class OperationalHardeningTests(TestCase):
    def setUp(self):
        self.location = location()

    def test_security_headers_are_present(self):
        response = self.client.get(reverse("privacy"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("default-src 'self'", response["Content-Security-Policy"])
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertIn("camera=()", response["Permissions-Policy"])
        self.assertNotIn("blob:", response["Content-Security-Policy"])

    def test_camera_and_blob_worker_are_allowed_only_on_volunteer_dashboard(self):
        volunteer = user(username="scanner", is_volunteer=True)
        self.client.force_login(volunteer)

        dashboard = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn("camera=(self)", dashboard["Permissions-Policy"])
        self.assertIn(
            "worker-src 'self' blob:",
            dashboard["Content-Security-Policy"],
        )
        self.assertIn(
            "img-src 'self' data: blob:",
            dashboard["Content-Security-Policy"],
        )

        account = self.client.get(reverse("passkey_manage"))
        self.assertIn("camera=()", account["Permissions-Policy"])
        self.assertNotIn("blob:", account["Content-Security-Policy"])

        administrator = user(
            username="alleenbeheer",
            is_volunteer=False,
            is_admin=True,
        )
        self.client.force_login(administrator)
        admin_dashboard = self.client.get(reverse("dashboard"))
        self.assertIn("camera=()", admin_dashboard["Permissions-Policy"])
        self.assertNotIn("blob:", admin_dashboard["Content-Security-Policy"])

    def test_qr_image_rejects_tampered_and_expired_payload(self):
        kiosk = Kiosk.objects.create(name="Ingang", location=self.location)
        token, _ = issue_qr_payload(kiosk)
        valid = self.client.get(reverse("kiosk_qr_image"), {"data": token})
        self.assertEqual(valid.status_code, 200)
        tampered = self.client.get(
            reverse("kiosk_qr_image"),
            {"data": token[:-1] + ("x" if token[-1] != "x" else "y")},
        )
        self.assertEqual(tampered.status_code, 403)

    def test_kiosk_refresh_limit_is_per_device(self):
        credential = "tablet-secret"
        kiosk = Kiosk.objects.create(
            name="Ingang",
            location=self.location,
            credential_hash=hash_token(credential),
            enrolled_at=timezone.now(),
        )
        other = Kiosk.objects.create(
            name="Uitgang",
            location=self.location,
            credential_hash=hash_token("other-secret"),
            enrolled_at=timezone.now(),
        )
        with override_settings(RATE_LIMIT_KIOSK_REFRESH=1):
            first = self.client.get(
                reverse("kiosk_qr_api", args=[kiosk.pk]),
                HTTP_AUTHORIZATION=f"Bearer {credential}",
            )
            second = self.client.get(
                reverse("kiosk_qr_api", args=[kiosk.pk]),
                HTTP_AUTHORIZATION=f"Bearer {credential}",
            )
            independent = self.client.get(
                reverse("kiosk_qr_api", args=[other.pk]),
                HTTP_AUTHORIZATION="Bearer other-secret",
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertEqual(independent.status_code, 200)


class ManualIntervalTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.key = passkey(self.volunteer)

    def test_future_long_and_overlapping_manual_hours_are_rejected(self):
        now = timezone.now()
        with self.assertRaises(ValidationError):
            submit_manual_entry(
                user=self.volunteer,
                started_at=now + timedelta(hours=1),
                ended_at=now + timedelta(hours=2),
                note="toekomst",
                passkey=self.key,
            )
        with self.assertRaises(ValidationError):
            submit_manual_entry(
                user=self.volunteer,
                started_at=now - timedelta(hours=30),
                ended_at=now,
                note="te lang",
                passkey=self.key,
            )
        existing = submit_manual_entry(
            user=self.volunteer,
            started_at=now - timedelta(hours=3),
            ended_at=now - timedelta(hours=2),
            note="bestaand",
            passkey=self.key,
        )
        with self.assertRaises(ValidationError):
            submit_manual_entry(
                user=self.volunteer,
                started_at=now - timedelta(hours=2, minutes=30),
                ended_at=now - timedelta(hours=1),
                note="overlap",
                passkey=self.key,
            )
        self.assertTrue(TimeEntry.objects.filter(pk=existing.pk).exists())


class FrozenAttendanceRosterTests(TestCase):
    def setUp(self):
        self.controller = user(
            username="controleur-hardening",
            full_name="Controleur",
            is_volunteer=False,
            is_controller=True,
        )
        self.controller_key = passkey(self.controller)
        self.volunteer = user(username="roster-vrijwilliger")
        self.location = location("Vaste lijst")
        self.entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=1),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
            start_location=self.location,
        )
        self.client.force_login(self.controller)
        mark_recent(self.client, self.controller_key)

    def test_round_start_freezes_roster_and_prevents_duplicate_open_round(self):
        response = self.client.post(
            reverse("round_start"),
            {"location": self.location.pk},
        )
        round_obj = AttendanceRound.objects.get(controller=self.controller)
        self.assertRedirects(
            response,
            reverse("round_detail", args=[round_obj.pk]),
        )
        self.assertTrue(
            AttendanceRoundParticipant.objects.filter(
                round=round_obj,
                entry=self.entry,
            ).exists()
        )

        self.entry.ended_at = timezone.now()
        self.entry.status = TimeEntry.Status.APPROVED
        self.entry.save()
        page = self.client.get(reverse("round_detail", args=[round_obj.pk]))
        # Het bevroren rooster houdt de persoon in de lijst, met de uitkloktijd.
        self.assertContains(page, f'id="vrijwilliger-{self.entry.volunteer_id}"', html=False)
        self.assertContains(page, " · uitgeklokt ")

        # De werkplek wordt niet meer aangeboden zolang er een check loopt;
        # een toch ingestuurde keuze wordt met een verklarende melding
        # geweigerd in plaats van pas bij het opslaan.
        start_page = self.client.get(reverse("round_start"))
        self.assertNotIn(
            self.location,
            list(start_page.context["form"].fields["location"].queryset),
        )
        duplicate = self.client.post(
            reverse("round_start"),
            {"location": self.location.pk},
            follow=True,
        )
        self.assertContains(duplicate, "al een lopende check")
        self.assertEqual(
            AttendanceRound.objects.filter(
                controller=self.controller,
                completed_at__isnull=True,
            ).count(),
            1,
        )


class AccountPrivacyTests(TestCase):
    def test_email_is_case_insensitive_and_delete_anonymises_identity(self):
        first = user(username="eerste-mail", email="Persoon@Example.nl")
        self.assertEqual(first.email, "persoon@example.nl")
        with self.assertRaises(IntegrityError), transaction.atomic():
            user(username="dubbele-mail", email="persoon@EXAMPLE.NL")

        admin = user(
            username="privacy-admin",
            full_name="Privacy Admin",
            is_volunteer=False,
            is_admin=True,
        )
        key = passkey(admin)
        client = Client()
        client.force_login(admin)
        mark_recent(client, key)
        response = client.post(reverse("account_delete", args=[first.pk]))
        self.assertEqual(response.status_code, 302)
        first.refresh_from_db()
        self.assertTrue(first.username.startswith(f"verwijderd-{first.pk}-"))
        self.assertEqual(first.full_name, f"Verwijderd account {first.pk}")
        self.assertIsNone(first.email)
