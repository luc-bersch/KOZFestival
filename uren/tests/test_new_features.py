"""Tests bij de functionele uitbreidingen na de productie-gereedheidsronde."""

from datetime import timedelta

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from uren.models import (
    AttendanceProof,
    AuditEvent,
    ClockMode,
    Kiosk,
    RequestRateLimit,
    TimeEntry,
)
from uren.security import hash_token, issue_qr_payload

from .factories import location, mark_recent, passkey, user


def closed_entry(volunteer, *, minutes=60, status=TimeEntry.Status.PENDING, **extra):
    started = timezone.now() - timedelta(minutes=minutes + 30)
    return TimeEntry.objects.create(
        volunteer=volunteer,
        started_at=started,
        ended_at=started + timedelta(minutes=minutes),
        source=extra.pop("source", TimeEntry.Source.QR),
        status=status,
        **extra,
    )


@override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMIT_PROOF_SCAN_ACCOUNT=3)
class ScanRateLimitTests(TestCase):
    """De IP-grens moet ruim zijn voor een team op één wifi-adres; daardoor
    verdween één hamerend account erin."""

    def setUp(self):
        RequestRateLimit.objects.all().delete()
        self.volunteer = user()
        self.client.force_login(self.volunteer)

    def _scan(self):
        return self.client.get(f"{reverse('qr_scan')}?code=ongeldig")

    def test_account_limit_bites_before_the_generous_ip_limit(self):
        for attempt in range(3):
            self.assertNotEqual(self._scan().status_code, 429, f"poging {attempt}")
        self.assertEqual(self._scan().status_code, 429)

    def test_limit_is_per_account_not_per_ip(self):
        for _ in range(4):
            self._scan()
        self.assertEqual(self._scan().status_code, 429)

        other = user(username="andere")
        second = Client()
        second.force_login(other)
        response = second.get(f"{reverse('qr_scan')}?code=ongeldig")
        self.assertNotEqual(
            response.status_code,
            429,
            "een ander account op hetzelfde IP mag niet worden meegetrokken",
        )

    @override_settings(RATE_LIMIT_PROOF_SCAN=2)
    def test_ip_limit_still_applies_to_anonymous_scans(self):
        anonymous = Client()
        for _ in range(2):
            anonymous.get(f"{reverse('qr_scan')}?code=ongeldig")
        self.assertEqual(
            anonymous.get(f"{reverse('qr_scan')}?code=ongeldig").status_code, 429
        )

    def test_a_valid_scan_is_not_blocked_by_the_new_limit(self):
        spot = location("Scanplein")
        kiosk = Kiosk.objects.create(
            name="Tablet",
            location=spot,
            clock_mode=ClockMode.TOGGLE,
            credential_hash=hash_token("cred"),
            enrolled_at=timezone.now(),
        )
        # Zonder bevroren tijd kan het 20-secondenvenster tussen het uitgeven en
        # het scannen omslaan; dat maakte deze test wisselvallig.
        with freeze_time("2026-07-25 12:00:05 UTC"):
            token, _ = issue_qr_payload(kiosk)
            response = self.client.get(f"{reverse('qr_scan')}?code={token}")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AttendanceProof.objects.filter(kiosk=kiosk).exists())


class OwnHoursExportTests(TestCase):
    """De AVG geeft recht op inzage; alleen beheer kon exporteren."""

    def setUp(self):
        self.volunteer = user(username="eigenaar", full_name="Eva Eigenaar")
        self.other = user(username="andermans", full_name="Otto Ander")
        closed_entry(self.volunteer, minutes=120, status=TimeEntry.Status.APPROVED)
        closed_entry(self.other, minutes=90, status=TimeEntry.Status.APPROVED)
        self.client.force_login(self.volunteer)

    def test_volunteer_can_download_own_hours(self):
        for file_type, content in (
            ("csv", "text/csv"),
            ("xlsx", "spreadsheetml"),
        ):
            with self.subTest(file_type=file_type):
                response = self.client.get(
                    reverse("own_hours_export", args=[file_type])
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn(content, response["Content-Type"])
                self.assertIn("attachment", response["Content-Disposition"])

    def test_export_contains_only_own_registrations(self):
        body = self.client.get(reverse("own_hours_export", args=["csv"])).content.decode("utf-8-sig")
        self.assertIn("Eva Eigenaar", body)
        self.assertNotIn("Otto Ander", body)

    def test_unknown_file_type_is_rejected(self):
        self.assertEqual(
            self.client.get(reverse("own_hours_export", args=["pdf"])).status_code, 404
        )

    def test_download_is_recorded_in_the_audit_log(self):
        self.client.get(reverse("own_hours_export", args=["csv"]))
        event = AuditEvent.objects.filter(action="export.created").latest("sequence")
        self.assertEqual(event.actor_id, self.volunteer.pk)

    def test_dashboard_and_privacy_page_offer_the_download(self):
        self.assertContains(
            self.client.get(reverse("dashboard")),
            reverse("own_hours_export", args=["xlsx"]),
        )
        self.assertContains(
            self.client.get(reverse("privacy")),
            reverse("own_hours_export", args=["csv"]),
        )

    def test_anonymous_visitor_gets_no_export(self):
        response = Client().get(reverse("own_hours_export", args=["csv"]))
        self.assertIn(response.status_code, (302, 403))


class AuditFilterTests(TestCase):
    """Tweehonderd ongefilterde regels zijn bij jarenlange bewaring
    onbruikbaar zodra je iets concreets zoekt."""

    def setUp(self):
        self.admin = user(username="logbeheer", full_name="Lynn Log", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.other = user(username="anderelog", full_name="Wim Weg")
        for index in range(120):
            AuditEvent.objects.create(
                action="clock.in" if index % 2 else "passkey.verified",
                actor=self.admin if index % 3 else self.other,
                event_hash=f"{index:064d}",
                sequence=index + 1,
            )

    def test_filter_by_action_group(self):
        response = self.client.get(f"{reverse('admin_activity')}?action=passkey")
        actions = {event.action for event in response.context["events"]}
        self.assertTrue(actions)
        self.assertTrue(all(action.startswith("passkey") for action in actions))

    def test_filter_by_actor(self):
        response = self.client.get(
            f"{reverse('admin_activity')}?actor={self.other.pk}"
        )
        actors = {event.actor_id for event in response.context["events"]}
        self.assertEqual(actors, {self.other.pk})

    def test_free_text_search(self):
        response = self.client.get(f"{reverse('admin_activity')}?search=clock")
        self.assertTrue(response.context["total"])
        for event in response.context["events"]:
            self.assertIn("clock", event.action)

    def test_results_are_paginated_and_ordered_by_chain_position(self):
        response = self.client.get(reverse("admin_activity"))
        page = response.context["page"]
        self.assertEqual(len(response.context["events"]), 100)
        self.assertGreater(page.paginator.num_pages, 1)
        sequences = [event.sequence for event in response.context["events"]]
        self.assertEqual(sequences, sorted(sequences, reverse=True))

        second = self.client.get(f"{reverse('admin_activity')}?pagina=2")
        self.assertEqual(second.context["page"].number, 2)

    def test_invalid_date_range_is_reported(self):
        response = self.client.get(
            f"{reverse('admin_activity')}?date_from=2026-07-10&date_through=2026-07-01"
        )
        self.assertFalse(response.context["form"].is_valid())


class BulkApprovalTests(TestCase):
    """Registraties met een aandachtspunt horen stuk voor stuk te worden
    bekeken; die mogen nooit in een bulkactie meegaan."""

    def setUp(self):
        self.admin = user(username="bulkbeheer", full_name="Bo Bulk", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.volunteer = user(username="bulkvrijwilliger", full_name="Bas Bulk")
        self.clean_one = closed_entry(self.volunteer, minutes=60)
        self.clean_two = closed_entry(self.volunteer, minutes=45)
        self.risky = closed_entry(
            self.volunteer, minutes=30, risks=["handmatig_geklokt"]
        )
        self.open_entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(minutes=10),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.OPEN,
        )

    def test_only_entries_without_risk_are_approved(self):
        response = self.client.post(reverse("entries_approve_clean"))
        self.assertEqual(response.status_code, 302)
        self.clean_one.refresh_from_db()
        self.clean_two.refresh_from_db()
        self.risky.refresh_from_db()
        self.open_entry.refresh_from_db()

        self.assertEqual(self.clean_one.status, TimeEntry.Status.APPROVED)
        self.assertEqual(self.clean_two.status, TimeEntry.Status.APPROVED)
        self.assertEqual(self.clean_one.approved_by_id, self.admin.pk)
        self.assertIsNotNone(self.clean_one.approved_at)
        self.assertEqual(self.risky.status, TimeEntry.Status.PENDING)
        self.assertEqual(self.open_entry.status, TimeEntry.Status.OPEN)

    def test_action_is_recorded_once_with_the_affected_entries(self):
        self.client.post(reverse("entries_approve_clean"))
        event = AuditEvent.objects.get(action="entry.bulk_approved")
        self.assertEqual(event.details["count"], 2)
        self.assertEqual(
            sorted(event.details["entries"]),
            sorted([self.clean_one.pk, self.clean_two.pk]),
        )
        self.assertEqual(event.action_label, "Uren in bulk goedgekeurd")

    def test_updated_at_is_refreshed_despite_bulk_update(self):
        before = self.clean_one.updated_at
        self.client.post(reverse("entries_approve_clean"))
        self.clean_one.refresh_from_db()
        self.assertGreater(self.clean_one.updated_at, before)

    def test_button_is_hidden_when_nothing_qualifies(self):
        TimeEntry.objects.filter(risks=[]).update(risks=["handmatig_geklokt"])
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        self.assertEqual(response.context["clean_pending_count"], 0)
        self.assertNotContains(response, reverse("entries_approve_clean"))

    def test_button_appears_with_the_right_count(self):
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        self.assertEqual(response.context["clean_pending_count"], 2)
        self.assertContains(response, "Alle 2 goedkeuren")

    def test_a_passkey_confirmation_is_required(self):
        session = self.client.session
        session.pop("passkey_verified_at", None)
        session.save()
        self.assertEqual(
            self.client.post(reverse("entries_approve_clean")).status_code, 403
        )
        self.clean_one.refresh_from_db()
        self.assertEqual(self.clean_one.status, TimeEntry.Status.PENDING)

    def test_a_volunteer_cannot_bulk_approve(self):
        volunteer_client = Client()
        volunteer_client.force_login(self.volunteer)
        self.assertEqual(
            volunteer_client.post(reverse("entries_approve_clean")).status_code, 403
        )
