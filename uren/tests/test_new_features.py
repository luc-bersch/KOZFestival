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
    PlatformSettings,
    RequestRateLimit,
    Shift,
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


class BreakTests(TestCase):
    """Een dienst van tien uur met een uur pauze telde volledig mee."""

    def setUp(self):
        self.volunteer = user(username="pauzenemer", full_name="Piet Pauze")
        self.platform = PlatformSettings.objects.create(pk=1)

    def _entry(self, gross_minutes, break_minutes=0):
        started = timezone.now() - timedelta(minutes=gross_minutes + 5)
        return TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=started,
            ended_at=started + timedelta(minutes=gross_minutes),
            break_minutes=break_minutes,
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )

    def test_break_is_subtracted_from_the_counted_duration(self):
        entry = self._entry(600, break_minutes=60)
        self.assertEqual(entry.gross_duration_minutes, 600)
        self.assertEqual(entry.duration_minutes, 540)
        entry.refresh_from_db()
        self.assertEqual(entry.stored_duration_minutes, 540)
        self.assertEqual(entry.duration_label, "9 u")

    def test_without_a_break_nothing_changes(self):
        entry = self._entry(120)
        entry.refresh_from_db()
        self.assertEqual(entry.duration_minutes, 120)
        self.assertEqual(entry.stored_duration_minutes, 120)

    def test_changing_only_the_break_updates_the_stored_total(self):
        entry = self._entry(180)
        entry.break_minutes = 30
        entry.save(update_fields=("break_minutes", "updated_at"))
        entry.refresh_from_db()
        self.assertEqual(entry.stored_duration_minutes, 150)

    def test_automatic_break_is_off_by_default(self):
        self.assertEqual(self.platform.automatic_break_for(600), 0)

    def test_automatic_break_applies_above_the_threshold(self):
        self.platform.auto_break_after_hours = 6
        self.platform.auto_break_minutes = 30
        self.platform.save()
        self.assertEqual(self.platform.automatic_break_for(359), 0)
        self.assertEqual(self.platform.automatic_break_for(360), 30)
        self.assertEqual(self.platform.automatic_break_for(600), 30)

    def test_automatic_break_never_empties_a_registration(self):
        self.platform.auto_break_after_hours = 1
        self.platform.auto_break_minutes = 600
        self.platform.save()
        self.assertEqual(self.platform.automatic_break_for(60), 59)

    def test_clocking_out_applies_the_policy_once_and_records_it(self):
        from uren.services import apply_automatic_break

        self.platform.auto_break_after_hours = 4
        self.platform.auto_break_minutes = 45
        self.platform.save()
        started = timezone.now() - timedelta(hours=8)
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=started,
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.OPEN,
        )
        entry.ended_at = started + timedelta(hours=8)
        apply_automatic_break(entry)
        entry.save()
        entry.refresh_from_db()
        self.assertEqual(entry.break_minutes, 45)
        self.assertEqual(entry.stored_duration_minutes, 480 - 45)

    def test_a_manually_entered_break_is_never_overwritten(self):
        from uren.services import apply_automatic_break

        self.platform.auto_break_after_hours = 4
        self.platform.auto_break_minutes = 45
        self.platform.save()
        entry = self._entry(600, break_minutes=15)
        self.assertEqual(apply_automatic_break(entry), 15)

    def test_later_policy_change_does_not_alter_past_registrations(self):
        entry = self._entry(600)
        self.platform.auto_break_after_hours = 4
        self.platform.auto_break_minutes = 45
        self.platform.save()
        entry.refresh_from_db()
        self.assertEqual(entry.break_minutes, 0)
        self.assertEqual(entry.stored_duration_minutes, 600)

    def test_export_shows_gross_break_and_net(self):
        admin = user(username="pauzebeheer", is_admin=True)
        key = passkey(admin)
        client = Client()
        client.force_login(admin)
        mark_recent(client, key)
        self._entry(600, break_minutes=60)
        body = client.get(
            f"{reverse('export_entries', args=['csv'])}?hours_cycle=all"
        ).content.decode("utf-8-sig")
        self.assertIn("Bruto (minuten)", body)
        self.assertIn("Pauze (minuten)", body)
        self.assertIn("600;60;540", body)

    def test_a_break_may_not_consume_the_whole_registration(self):
        from uren.forms import ManualEntryForm

        started = timezone.localtime(timezone.now() - timedelta(hours=3))
        form = ManualEntryForm(
            {
                "started_at": started.strftime("%Y-%m-%dT%H:%M"),
                "ended_at": (started + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M"),
                "break_minutes": 120,
                "note": "",
            },
            volunteer=self.volunteer,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("break_minutes", form.errors)


class ShiftTests(TestCase):
    """De app wist wel wat er gebeurde, maar niet wat gepland was."""

    def setUp(self):
        self.admin = user(username="roosterbeheer", full_name="Rita Rooster", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.volunteer = user(username="dienstdoener", full_name="Daan Dienst")
        self.spot = location("Podiumbar")

    def _post_shift(self, start_offset_hours=2, hours=4, **overrides):
        start = timezone.localtime(timezone.now() + timedelta(hours=start_offset_hours))
        data = {
            "volunteer": self.volunteer.pk,
            "location": self.spot.pk,
            "starts_at": start.strftime("%Y-%m-%dT%H:%M"),
            "ends_at": (start + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M"),
            "note": "",
        }
        data.update(overrides)
        return self.client.post(reverse("admin_shifts"), data)

    def test_admin_can_plan_a_shift(self):
        response = self._post_shift()
        self.assertEqual(response.status_code, 302)
        shift = Shift.objects.get()
        self.assertEqual(shift.volunteer, self.volunteer)
        self.assertEqual(shift.created_by, self.admin)
        self.assertEqual(shift.state, "upcoming")
        self.assertEqual(shift.duration_label, "4 u")

    def test_planning_is_recorded_in_the_audit_log(self):
        self._post_shift()
        event = AuditEvent.objects.get(action="shift.created")
        self.assertEqual(event.action_label, "Dienst ingepland")
        self.assertEqual(event.target_label, "dienst")

    def test_overlapping_shifts_for_one_volunteer_are_refused(self):
        self._post_shift(start_offset_hours=2, hours=4)
        response = self._post_shift(start_offset_hours=3, hours=4)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "staat op dat moment al ingepland")
        self.assertEqual(Shift.objects.count(), 1)

    def test_adjacent_shifts_are_allowed(self):
        self._post_shift(start_offset_hours=2, hours=2)
        response = self._post_shift(start_offset_hours=4, hours=2)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Shift.objects.count(), 2)

    def test_another_volunteer_may_work_at_the_same_time(self):
        self._post_shift()
        other = user(username="tweede", full_name="Tess Tweede")
        response = self._post_shift(volunteer=other.pk)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Shift.objects.count(), 2)

    def test_end_before_start_is_refused(self):
        start = timezone.localtime(timezone.now() + timedelta(hours=5))
        response = self.client.post(
            reverse("admin_shifts"),
            {
                "volunteer": self.volunteer.pk,
                "location": self.spot.pk,
                "starts_at": start.strftime("%Y-%m-%dT%H:%M"),
                "ends_at": (start - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
                "note": "",
            },
        )
        self.assertContains(response, "eindtijd moet na de begintijd")
        self.assertFalse(Shift.objects.exists())

    @override_settings(SHIFT_MAX_HOURS=8)
    def test_absurdly_long_shift_is_refused(self):
        response = self._post_shift(hours=20)
        self.assertContains(response, "maximaal 8 uur")

    def test_cancelling_keeps_the_shift_for_reconstruction(self):
        self._post_shift()
        shift = Shift.objects.get()
        response = self.client.post(reverse("shift_cancel", args=[shift.pk]))
        self.assertEqual(response.status_code, 302)
        shift.refresh_from_db()
        self.assertTrue(shift.cancelled)
        self.assertEqual(shift.state_label, "Geannuleerd")
        self.assertTrue(Shift.objects.filter(pk=shift.pk).exists())

    def test_a_cancelled_shift_no_longer_blocks_a_new_one(self):
        self._post_shift(start_offset_hours=2, hours=4)
        self.client.post(reverse("shift_cancel", args=[Shift.objects.get().pk]))
        response = self._post_shift(start_offset_hours=3, hours=4)
        self.assertEqual(response.status_code, 302)

    def test_editing_a_shift_does_not_clash_with_itself(self):
        self._post_shift()
        shift = Shift.objects.get()
        start = timezone.localtime(shift.starts_at)
        response = self.client.post(
            reverse("shift_edit", args=[shift.pk]),
            {
                "volunteer": self.volunteer.pk,
                "location": self.spot.pk,
                "starts_at": start.strftime("%Y-%m-%dT%H:%M"),
                "ends_at": (start + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M"),
                "note": "Verlengd",
            },
        )
        self.assertEqual(response.status_code, 302)
        shift.refresh_from_db()
        self.assertEqual(shift.note, "Verlengd")
        self.assertEqual(shift.duration_label, "5 u")

    def test_planning_requires_a_passkey_confirmation(self):
        session = self.client.session
        session.pop("passkey_verified_at", None)
        session.save()
        self.assertEqual(self._post_shift().status_code, 403)
        self.assertFalse(Shift.objects.exists())

    def test_a_volunteer_cannot_reach_the_roster(self):
        volunteer_client = Client()
        volunteer_client.force_login(self.volunteer)
        self.assertEqual(
            volunteer_client.get(reverse("admin_shifts")).status_code, 403
        )

    def test_filters_narrow_the_list(self):
        self._post_shift(start_offset_hours=2, hours=2)
        other = user(username="derde", full_name="Ties Derde")
        self._post_shift(start_offset_hours=2, hours=2, volunteer=other.pk)
        response = self.client.get(
            f"{reverse('admin_shifts')}?volunteer={other.pk}&period=upcoming"
        )
        self.assertEqual(response.context["total"], 1)

    def test_past_shifts_are_hidden_by_default(self):
        started = timezone.now() - timedelta(hours=8)
        Shift.objects.create(
            volunteer=self.volunteer,
            location=self.spot,
            starts_at=started,
            ends_at=started + timedelta(hours=4),
        )
        self.assertEqual(self.client.get(reverse("admin_shifts")).context["total"], 0)
        self.assertEqual(
            self.client.get(f"{reverse('admin_shifts')}?period=past").context["total"],
            1,
        )


class VolunteerShiftViewTests(TestCase):
    """Een vrijwilliger moet op zijn dashboard zien wanneer hij verwacht wordt."""

    def setUp(self):
        self.volunteer = user(username="kijker", full_name="Kim Kijk")
        self.spot = location("Kassa")
        self.client.force_login(self.volunteer)

    def _shift(self, start_offset_hours, hours=4, **extra):
        start = timezone.now() + timedelta(hours=start_offset_hours)
        return Shift.objects.create(
            volunteer=extra.pop("volunteer", self.volunteer),
            location=self.spot,
            starts_at=start,
            ends_at=start + timedelta(hours=hours),
            **extra,
        )

    def test_next_shift_is_shown(self):
        self._shift(3, note="Neem een jas mee")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Je volgende dienst")
        self.assertContains(response, "Kassa")
        self.assertContains(response, "Neem een jas mee")

    def test_running_shift_is_shown_as_current(self):
        self._shift(-1, hours=4)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Je dienst nu")
        self.assertContains(response, "nog niet ingeklokt")

    def test_running_shift_with_open_entry_shows_no_warning(self):
        self._shift(-1, hours=4)
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(minutes=30),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.OPEN,
        )
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Je dienst nu")
        self.assertNotContains(response, "nog niet ingeklokt")

    def test_past_and_cancelled_shifts_are_not_shown(self):
        self._shift(-10, hours=2)
        self._shift(5, cancelled_at=timezone.now())
        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, "Je volgende dienst")
        self.assertNotContains(response, "Je dienst nu")

    def test_someone_elses_shift_is_not_shown(self):
        other = user(username="niet-ik", full_name="Nina Niet")
        self._shift(3, volunteer=other)
        self.assertNotContains(self.client.get(reverse("dashboard")), "Je volgende dienst")


@override_settings(
    RISK_SHARED_QR_ACCOUNTS=3,
    RISK_MAX_DAILY_HOURS=16,
    RISK_IDENTICAL_DURATION_COUNT=4,
    RISK_LOOKBACK_DAYS=30,
)
class RiskSignalTests(TestCase):
    """Signalen zijn read-only: ze veranderen nooit zelf een registratie."""

    def setUp(self):
        self.spot = location("Signaalplein")
        self.kiosk = Kiosk.objects.create(
            name="Tablet ingang",
            location=self.spot,
            clock_mode=ClockMode.TOGGLE,
        )

    def _proof(self, volunteer, window, created=None):
        proof = AttendanceProof.objects.create(
            source=AttendanceProof.Source.QR,
            session_key_hash="x" * 64,
            location=self.spot,
            clock_mode=ClockMode.TOGGLE,
            kiosk=self.kiosk,
            window=window,
            user=volunteer,
            expires_at=timezone.now() + timedelta(minutes=2),
        )
        if created:
            AttendanceProof.objects.filter(pk=proof.pk).update(created_at=created)
        return proof

    def test_forwarded_qr_is_detected(self):
        """Het gedocumenteerde restrisico: één kioskcode, meerdere accounts."""
        from uren.risk import detect_signals

        for index in range(3):
            self._proof(user(username=f"deler{index}", full_name=f"Deler {index}"), 900)
        signals = [s for s in detect_signals() if s.kind == "doorgestuurde_qr"]
        self.assertEqual(len(signals), 1)
        self.assertTrue(signals[0].is_high)
        self.assertIn("3 verschillende", signals[0].detail)
        self.assertEqual(len(signals[0].people), 3)

    def test_two_people_in_one_window_is_not_flagged(self):
        from uren.risk import detect_signals

        for index in range(2):
            self._proof(user(username=f"paar{index}"), 901)
        self.assertFalse([s for s in detect_signals() if s.kind == "doorgestuurde_qr"])

    def test_separate_windows_are_not_flagged(self):
        from uren.risk import detect_signals

        for index in range(4):
            self._proof(user(username=f"los{index}"), 1000 + index)
        self.assertFalse([s for s in detect_signals() if s.kind == "doorgestuurde_qr"])

    def test_excessive_daily_total_is_detected(self):
        from uren.risk import detect_signals

        volunteer = user(username="marathon", full_name="Mo Marathon")
        day_start = timezone.now().replace(hour=1, minute=0, second=0, microsecond=0)
        for offset in (0, 7, 14):
            TimeEntry.objects.create(
                volunteer=volunteer,
                started_at=day_start + timedelta(hours=offset),
                ended_at=day_start + timedelta(hours=offset + 6),
                source=TimeEntry.Source.MANUAL,
                status=TimeEntry.Status.PENDING,
            )
        signals = [s for s in detect_signals() if s.kind == "dagtotaal"]
        self.assertEqual(len(signals), 1)
        self.assertTrue(signals[0].is_high)

    def test_rejected_entries_do_not_count_towards_the_daily_total(self):
        from uren.risk import detect_signals

        volunteer = user(username="afgekeurd")
        day_start = timezone.now().replace(hour=1, minute=0, second=0, microsecond=0)
        for offset in (0, 7, 14):
            TimeEntry.objects.create(
                volunteer=volunteer,
                started_at=day_start + timedelta(hours=offset),
                ended_at=day_start + timedelta(hours=offset + 6),
                source=TimeEntry.Source.MANUAL,
                status=TimeEntry.Status.REJECTED,
            )
        self.assertFalse([s for s in detect_signals() if s.kind == "dagtotaal"])

    def test_repeated_identical_manual_durations_are_flagged(self):
        from uren.risk import detect_signals

        volunteer = user(username="patroon", full_name="Pia Patroon")
        for index in range(4):
            start = timezone.now() - timedelta(days=index + 1)
            TimeEntry.objects.create(
                volunteer=volunteer,
                started_at=start,
                ended_at=start + timedelta(minutes=240),
                source=TimeEntry.Source.MANUAL,
                status=TimeEntry.Status.APPROVED,
            )
        signals = [s for s in detect_signals() if s.kind == "identieke_duur"]
        self.assertEqual(len(signals), 1)
        self.assertFalse(signals[0].is_high)
        self.assertIn("240 minuten", signals[0].detail)

    def test_qr_entries_with_identical_duration_are_not_flagged(self):
        from uren.risk import detect_signals

        volunteer = user(username="scanner")
        for index in range(5):
            start = timezone.now() - timedelta(days=index + 1)
            TimeEntry.objects.create(
                volunteer=volunteer,
                started_at=start,
                ended_at=start + timedelta(minutes=240),
                source=TimeEntry.Source.QR,
                status=TimeEntry.Status.APPROVED,
            )
        self.assertFalse([s for s in detect_signals() if s.kind == "identieke_duur"])

    def test_no_show_is_detected(self):
        from uren.risk import detect_signals

        volunteer = user(username="afwezig", full_name="Nina Niet")
        start = timezone.now() - timedelta(hours=6)
        Shift.objects.create(
            volunteer=volunteer,
            location=self.spot,
            starts_at=start,
            ends_at=start + timedelta(hours=4),
        )
        signals = [s for s in detect_signals() if s.kind == "niet_gewerkt"]
        self.assertEqual(len(signals), 1)
        self.assertIn("Nina Niet", signals[0].detail)

    def test_a_worked_shift_is_not_a_no_show(self):
        from uren.risk import detect_signals

        volunteer = user(username="aanwezig")
        start = timezone.now() - timedelta(hours=6)
        Shift.objects.create(
            volunteer=volunteer,
            location=self.spot,
            starts_at=start,
            ends_at=start + timedelta(hours=4),
        )
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=start + timedelta(minutes=5),
            ended_at=start + timedelta(hours=3),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )
        self.assertFalse([s for s in detect_signals() if s.kind == "niet_gewerkt"])

    def test_a_cancelled_shift_is_never_a_no_show(self):
        from uren.risk import detect_signals

        volunteer = user(username="geannuleerd")
        start = timezone.now() - timedelta(hours=6)
        Shift.objects.create(
            volunteer=volunteer,
            location=self.spot,
            starts_at=start,
            ends_at=start + timedelta(hours=4),
            cancelled_at=timezone.now(),
        )
        self.assertFalse([s for s in detect_signals() if s.kind == "niet_gewerkt"])

    def test_clocking_outside_the_roster_is_flagged(self):
        from uren.risk import detect_signals

        volunteer = user(username="buitenrooster", full_name="Bram Buiten")
        planned = timezone.now() - timedelta(days=3)
        Shift.objects.create(
            volunteer=volunteer,
            location=self.spot,
            starts_at=planned,
            ends_at=planned + timedelta(hours=2),
        )
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=planned + timedelta(hours=1),
            ended_at=planned + timedelta(hours=2),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )
        stray = timezone.now() - timedelta(hours=5)
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=stray,
            ended_at=stray + timedelta(hours=2),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )
        signals = [s for s in detect_signals() if s.kind == "buiten_rooster"]
        self.assertEqual(len(signals), 1)
        self.assertIn("Bram Buiten", signals[0].detail)

    def test_organisations_without_a_roster_get_no_roster_noise(self):
        from uren.risk import detect_signals

        volunteer = user(username="zonderrooster")
        start = timezone.now() - timedelta(hours=4)
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=start,
            ended_at=start + timedelta(hours=2),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )
        kinds = {s.kind for s in detect_signals()}
        self.assertNotIn("buiten_rooster", kinds)
        self.assertNotIn("niet_gewerkt", kinds)

    def test_signals_never_change_a_registration(self):
        from uren.risk import detect_signals

        volunteer = user(username="onaangeroerd")
        start = timezone.now() - timedelta(hours=4)
        entry = TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=start,
            ended_at=start + timedelta(hours=2),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )
        before = (entry.status, list(entry.risks), entry.updated_at)
        detect_signals()
        entry.refresh_from_db()
        self.assertEqual((entry.status, list(entry.risks), entry.updated_at), before)

    def test_high_severity_signals_are_listed_first(self):
        from uren.risk import detect_signals

        for index in range(3):
            self._proof(user(username=f"hoog{index}"), 1500)
        volunteer = user(username="laag", full_name="Lia Laag")
        for index in range(4):
            start = timezone.now() - timedelta(days=index + 1)
            TimeEntry.objects.create(
                volunteer=volunteer,
                started_at=start,
                ended_at=start + timedelta(minutes=120),
                source=TimeEntry.Source.MANUAL,
                status=TimeEntry.Status.APPROVED,
            )
        signals = detect_signals()
        self.assertTrue(signals[0].is_high)
        self.assertFalse(signals[-1].is_high)

    def test_admin_panel_renders_the_signals(self):
        admin = user(username="signaalbeheer", is_admin=True)
        key = passkey(admin)
        client = Client()
        client.force_login(admin)
        mark_recent(client, key)
        for index in range(3):
            self._proof(user(username=f"paneel{index}"), 1600)
        response = client.get(f"{reverse('admin_dashboard')}?deel=signalen")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "accounts op één QR-venster")
        self.assertContains(response, "verandert nooit zelf een registratie")

    def test_signal_panel_is_not_live_polled(self):
        admin = user(username="pollbeheer", is_admin=True)
        key = passkey(admin)
        client = Client()
        client.force_login(admin)
        mark_recent(client, key)
        response = client.get(f"{reverse('admin_dashboard')}?deel=signalen")
        self.assertNotContains(response, "data-live-url")
