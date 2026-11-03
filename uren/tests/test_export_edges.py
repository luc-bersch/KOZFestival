"""Exports: namen die een beheerder intypt, en wie wanneer mag downloaden.

De naam van een QR-scherm of sticker komt letterlijk in de uren-export. Een
beheerder typt hem in, maar een spreadsheet die hem als formule leest voert
hem uit bij wie het bestand opent (FB-007). En een export bevat de uren van
iedereen: zonder recente bevestiging of boven de grens komt er geen bestand.
"""

import csv
import io
from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from uren.models import AttendanceProof, AuditEvent, Kiosk, NFCTag, TimeEntry

from .factories import location, mark_recent, passkey, user


class ExportEdgeTests(TestCase):
    def setUp(self):
        self.admin = user(username="beheer", full_name="Bea Beheer", is_volunteer=False, is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        self.place = location()
        self.volunteer = user(username="vera")

    def rows(self, response):
        return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))

    def test_device_names_are_exported_as_text(self):
        kiosk = Kiosk.objects.create(name='=HYPERLINK("http://x.example","klik")', location=self.place)
        tag = NFCTag.objects.create(name="+SUM(1;2)", location=self.place)
        start = timezone.now() - timedelta(hours=3)

        def proof(**source):
            return AttendanceProof.objects.create(session_key_hash="x", location=self.place, clock_mode="toggle",
                                                  expires_at=start, user=self.volunteer, **source)

        TimeEntry.objects.create(
            volunteer=self.volunteer, started_at=start, ended_at=start + timedelta(hours=2),
            source=TimeEntry.Source.QR, status=TimeEntry.Status.APPROVED, start_location=self.place,
            start_proof=proof(source="qr", kiosk=kiosk, window=1), end_proof=proof(source="nfc", tag=tag, counter=4),
        )
        mark_recent(self.client, self.key)
        response = self.client.get(reverse("export_selection"), {"file_type": "csv"})
        header, row = self.rows(response)
        self.assertEqual(row[header.index("Inklokpunt")], "'" + kiosk.name)
        self.assertEqual(row[header.index("Uitklokpunt")], "'+SUM(1;2)")

    def test_an_export_needs_a_fresh_confirmation(self):
        for url in (reverse("export_selection") + "?file_type=csv", reverse("credits_export", args=["csv"])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response["Location"].startswith(reverse("admin_dashboard")))
        self.assertFalse(AuditEvent.objects.filter(action="export.created").exists())

    def test_invalid_filters_produce_no_file(self):
        mark_recent(self.client, self.key)
        for url, data in ((reverse("export_selection"), {"file_type": "pdf"}),
                          (reverse("export_selection"), {"file_type": "csv", "date_from": "gisteren"}),
                          (reverse("credits_export", args=["csv"]), {"volunteer": "999999"})):
            with self.subTest(url=url, data=data):
                response = self.client.get(url, data)
                if url == reverse("export_selection"):
                    # Sinds 2.0 terug naar het downloadpaneel met de filters
                    # en de fout bij het veld, in plaats van naar /beheer/ (B12).
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.context["panel"], "downloaden")
                    self.assertTrue(response.context["export_form"].errors)
                else:
                    self.assertRedirects(response, reverse("admin_dashboard"), fetch_redirect_response=False)
        self.assertFalse(AuditEvent.objects.filter(action="export.created").exists())

    def test_an_unknown_file_type_in_the_path_is_not_found(self):
        mark_recent(self.client, self.key)
        self.assertEqual(self.client.get(reverse("credits_export", args=["pdf"])).status_code, 404)
        volunteer_client = self.client_class()
        volunteer_client.force_login(self.volunteer)
        self.assertEqual(volunteer_client.get(reverse("own_credits_export", args=["exe"])).status_code, 404)
        self.assertEqual(volunteer_client.get(reverse("own_hours_export", args=["exe"])).status_code, 404)

    @override_settings(RATE_LIMIT_EXPORT=2)
    def test_exports_are_rate_limited_per_account(self):
        mark_recent(self.client, self.key)
        url = reverse("credits_export", args=["csv"])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 429)
        self.assertEqual(self.client.get(reverse("export_selection"), {"file_type": "csv"}).status_code, 429)
        self.assertEqual(AuditEvent.objects.filter(action="export.created").count(), 2)

    def test_a_volunteer_export_only_holds_their_own_hours(self):
        other = user(username="ander", full_name="Anne Ander")
        start = timezone.now() - timedelta(hours=5)
        for person in (self.volunteer, other):
            TimeEntry.objects.create(volunteer=person, started_at=start, ended_at=start + timedelta(hours=1),
                                     source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.APPROVED)
        volunteer_client = self.client_class()
        volunteer_client.force_login(self.volunteer)
        rows = self.rows(volunteer_client.get(reverse("own_hours_export", args=["csv"])))
        self.assertEqual([row[1] for row in rows[1:]], ["vera"])
