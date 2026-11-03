from datetime import timedelta
from tempfile import NamedTemporaryFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from uren.models import AttendanceRound, AuditEvent, Kiosk, NFCTag, TimeEntry
from .factories import location, mark_recent, passkey, user


@override_settings(ANDROID_APK_PATH="")
class EndpointSmokeTests(TestCase):
    def setUp(self):
        self.operator = user(
            username="allesin1",
            full_name="Aline Alles",
            email="aline@example.nl",
            is_volunteer=True,
            is_controller=True,
            is_admin=True,
        )
        self.key = passkey(self.operator)
        self.workplace = location()
        self.entry = TimeEntry.objects.create(
            volunteer=self.operator,
            started_at=timezone.now() - timedelta(hours=2),
            ended_at=timezone.now() - timedelta(hours=1),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )
        self.round = AttendanceRound.objects.create(
            controller=self.operator,
            location=self.workplace,
        )
        self.tag = NFCTag.objects.create(
            name="Teststicker",
            location=self.workplace,
        )
        self.kiosk = Kiosk.objects.create(
            name="Testscherm",
            location=self.workplace,
        )
        self.client.force_login(self.operator)
        mark_recent(self.client, self.key)

    def test_all_role_pages_render_without_server_error(self):
        routes = [
            reverse("dashboard"),
            reverse("manual_entry"),
            reverse("manual_entry_edit", args=[self.entry.pk]),
            reverse("passkey_manage"),
            reverse("round_start"),
            reverse("round_detail", args=[self.round.pk]),
            reverse("admin_dashboard"),
            reverse("admin_accounts"),
            reverse("admin_devices"),
            reverse("admin_activity"),
            reverse("admin_entry_edit", args=[self.entry.pk]),
            reverse("platform_settings_edit"),
            reverse("location_edit", args=[self.workplace.pk]),
            reverse("tag_edit", args=[self.tag.pk]),
            reverse("kiosk_edit", args=[self.kiosk.pk]),
            reverse("kiosk_display", args=[self.kiosk.pk]),
            reverse("manifest"),
            reverse("service_worker"),
            reverse("password_help"),
        ]
        for route in routes:
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertLess(response.status_code, 500, route)
                self.assertIn(response.status_code, (200, 302), route)

        self.assertEqual(self.client.get(reverse("android_apk")).status_code, 404)

    def test_anonymous_account_pages_render(self):
        anonymous = Client()
        for route in (
            reverse("login"),
            reverse("password_help"),
        ):
            with self.subTest(route=route):
                self.assertEqual(anonymous.get(route).status_code, 200)

    @override_settings(PUBLIC_REGISTRATION=True)
    def test_registration_page_renders_when_explicitly_enabled(self):
        self.assertEqual(Client().get(reverse("register")).status_code, 200)

    def test_manifest_describes_an_installable_mobile_app(self):
        manifest = self.client.get(reverse("manifest")).json()
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["scope"], "/")
        self.assertEqual(manifest["id"], "/")
        self.assertEqual(manifest["orientation"], "any")
        self.assertEqual(manifest["background_color"], "#F5F0DC")
        self.assertEqual(
            {(icon["sizes"], icon["purpose"]) for icon in manifest["icons"]},
            {
                ("192x192", "any"),
                ("512x512", "any"),
                ("512x512", "maskable"),
            },
        )

    def test_volunteer_dashboard_offers_local_qr_scanner(self):
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Scan om in te klokken")
        self.assertContains(response, "data-qr-scanner-open", html=False)
        self.assertContains(response, "data-qr-scan-path", html=False)
        self.assertContains(response, "qr-scanner.umd.min.js", html=False)
        self.assertContains(response, "qr-camera.js", html=False)
        self.assertIn("camera=(self)", response["Permissions-Policy"])

        service_worker = self.client.get(reverse("service_worker"))
        self.assertContains(service_worker, "platform-shell-")
        self.assertContains(service_worker, "qr-scanner-worker.min.js")
        self.assertNotContains(service_worker, "&quot;")

    def test_admin_manual_hours_page_explains_time_override(self):
        response = self.client.get(reverse("manual_entry"))
        # Sinds 2.0 staat de uitleg korter in een uitklapblok.
        self.assertContains(response, "Uitzondering op de tijdcontrole")
        self.assertContains(response, "een overlap")
        self.assertContains(response, "een registratie langer dan 24 uur")
        self.assertContains(response, "een eindtijd in de toekomst")
        self.assertContains(response, "De reden komt in het logboek.")
        self.assertContains(response, 'name="allow_conflict"', html=False)
        self.assertContains(response, 'name="override_reason"', html=False)

    def test_admin_can_download_a_published_android_app(self):
        with NamedTemporaryFile(suffix=".apk") as apk:
            apk.write(b"test-apk")
            apk.flush()
            with self.settings(ANDROID_APK_PATH=apk.name):
                page = self.client.get(reverse("admin_devices"), {"tab": "stickers"})
                self.assertContains(page, f'action="{reverse("android_apk")}"', html=False)
                self.assertContains(page, "Instelapp")
                response = self.client.get(reverse("android_apk"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response["Content-Type"],
                    "application/vnd.android.package-archive",
                )
                self.assertIn(
                    "feestbouwers-nfc.apk",
                    response["Content-Disposition"],
                )
                self.assertEqual(b"".join(response.streaming_content), b"test-apk")
        self.assertTrue(
            AuditEvent.objects.filter(action="android.apk_downloaded").exists()
        )

    def test_privileged_forms_ask_for_confirmation_in_the_browser(self):
        device_page = self.client.get(reverse("admin_devices"))
        self.assertContains(
            device_page,
            f'action="{reverse("kiosk_revoke", args=[self.kiosk.pk])}"',
            html=False,
        )
        self.assertContains(device_page, "data-requires-passkey", html=False)

        round_page = self.client.get(reverse("round_start"))
        self.assertContains(round_page, "data-requires-passkey", html=False)
        detail_page = self.client.get(reverse("round_detail", args=[self.round.pk]))
        self.assertContains(detail_page, "data-requires-passkey", html=False)

    def test_account_overview_shows_email_addresses(self):
        page = self.client.get(reverse("admin_accounts"))
        self.assertContains(page, "aline@example.nl")
