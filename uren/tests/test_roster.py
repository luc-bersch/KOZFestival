from datetime import date, timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import Shift
from uren.roster import copy_shifts, parse_roster_csv
from uren.timeutils import to_utc

from .factories import location, mark_recent, passkey, user


def csv_bytes(*lines, header="vrijwilliger;werkplek;datum;begin;eind;toelichting"):
    return ("\r\n".join((header, *lines)) + "\r\n").encode("utf-8-sig")


class RosterImportTests(TestCase):
    def setUp(self):
        self.sanne = user(username="sanne", full_name="Sanne Stal", email="sanne@example.org")
        self.bar = location("Bar")
        self.admin = user(username="admin", full_name="Ada Admin", is_volunteer=False, is_admin=True)
        self.admin_key = passkey(self.admin)

    def test_reads_names_emails_and_overnight_shifts(self):
        parsed = parse_roster_csv(
            csv_bytes(
                "Sanne Stal;bar;14-06-2027;18:00;23:00;Bar links",
                "sanne@example.org;Bar;15-06-2027;22:00;03:00;",
            )
        )
        self.assertTrue(parsed.valid, [row.errors for row in parsed.rows])
        night = parsed.rows[1]
        self.assertEqual(night.ends_at - night.starts_at, timedelta(hours=5))
        self.assertEqual(timezone.localtime(night.ends_at).date(), date(2027, 6, 16))

    def test_comma_separated_and_unknown_people_and_places_are_reported(self):
        parsed = parse_roster_csv(
            csv_bytes(
                "Onbekend,Bar,14-06-2027,18:00,23:00,",
                "sanne,Nergens,14-06-2027,18:00,23:00,",
                header="naam,werkplek,datum,begin,eind,toelichting",
            )
        )
        self.assertFalse(parsed.valid)
        self.assertIn("niet gevonden", parsed.rows[0].errors[0])
        self.assertIn("Nergens", parsed.rows[1].errors[0])

    def test_overlap_within_the_file_and_with_the_roster_is_refused(self):
        Shift.objects.create(
            volunteer=self.sanne,
            location=self.bar,
            starts_at=to_utc(timezone.make_aware(timezone.datetime(2027, 6, 13, 18))),
            ends_at=to_utc(timezone.make_aware(timezone.datetime(2027, 6, 13, 22))),
        )
        parsed = parse_roster_csv(
            csv_bytes(
                "sanne;Bar;13-06-2027;20:00;23:00;",
                "sanne;Bar;14-06-2027;18:00;23:00;",
                "sanne;Bar;14-06-2027;22:00;23:30;",
            )
        )
        self.assertIn("bestaande dienst", parsed.rows[0].errors[0])
        self.assertEqual(parsed.rows[1].errors, [])
        self.assertIn("regel 3", parsed.rows[2].errors[0])

    def test_missing_columns_and_dst_gap(self):
        self.assertIn("ontbreken", parse_roster_csv(b"naam;datum\r\nx;y\r\n").errors[0])
        parsed = parse_roster_csv(csv_bytes("sanne;Bar;28-03-2027;02:30;05:00;"))
        self.assertIn("zomer- of wintertijd", parsed.rows[0].errors[0])

    def test_view_previews_then_imports_everything_at_once(self):
        client = Client()
        client.force_login(self.admin)
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile(
            "rooster.csv", csv_bytes("sanne;Bar;14-06-2027;18:00;23:00;"), content_type="text/csv"
        )
        response = client.post(reverse("roster_import"), {"file": upload})
        self.assertContains(response, "Alles klopt")
        self.assertFalse(Shift.objects.exists())
        mark_recent(client, self.admin_key)
        client.post(
            reverse("roster_import"),
            {"action": "import", "payload": response.context["payload"]},
        )
        self.assertEqual(Shift.objects.count(), 1)

    def test_example_file_parses_once_people_and_places_exist(self):
        from uren.roster import EXAMPLE_CSV

        parsed = parse_roster_csv(EXAMPLE_CSV.encode())
        self.assertEqual(len(parsed.rows), 2)
        self.assertTrue(parsed.valid, [row.errors for row in parsed.rows])


class RosterCopyTests(TestCase):
    def setUp(self):
        self.sanne = user(username="sanne", full_name="Sanne Stal")
        self.bar = location("Bar")
        self.admin = user(username="admin", full_name="Ada Admin", is_volunteer=False, is_admin=True)
        self.admin_key = passkey(self.admin)

    def _shift(self, day, start, end):
        return Shift.objects.create(
            volunteer=self.sanne,
            location=self.bar,
            starts_at=to_utc(timezone.make_aware(timezone.datetime.combine(day, start))),
            ends_at=to_utc(timezone.make_aware(timezone.datetime.combine(day, end))),
        )

    def test_copy_keeps_wall_clock_time_across_dst(self):
        from datetime import time

        shift = self._shift(date(2027, 3, 27), time(18), time(22))
        result = copy_shifts([shift], [date(2027, 3, 28)], actor=self.admin)
        copied = result.created[0]
        self.assertEqual(timezone.localtime(copied.starts_at).hour, 18)
        self.assertEqual(copied.ends_at - copied.starts_at, timedelta(hours=4))

    def test_copy_skips_overlaps_and_view_copies_a_whole_day(self):
        from datetime import time

        self._shift(date(2027, 6, 14), time(18), time(22))
        self._shift(date(2027, 6, 15), time(20), time(23))
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        client.post(
            reverse("roster_copy"),
            {"source_day": "2027-06-14", "target_days": "15-06-2027, 16-06-2027"},
        )
        self.assertEqual(Shift.objects.count(), 3)

    def test_print_lists_each_volunteer(self):
        from datetime import time

        self._shift(timezone.localdate() + timedelta(days=2), time(18), time(22))
        client = Client()
        client.force_login(self.admin)
        response = client.get(reverse("roster_print"))
        self.assertContains(response, "Sanne Stal")
        self.assertContains(response, "Bar")
