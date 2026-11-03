"""Tests bij de functionele uitbreidingen na de productie-gereedheidsronde."""

import json
import signal
import time
from datetime import timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from uren.models import (
    AttendanceProof,
    AttendanceRound,
    AuditEvent,
    ClockMode,
    Kiosk,
    Location,
    Notification,
    Passkey,
    PlatformSettings,
    PushSubscription,
    RequestRateLimit,
    Shift,
    TimeEntry,
    User,
    WorkerHeartbeat,
)
from uren.security import hash_token, issue_qr_payload

from .factories import (
    location,
    mark_recent,
    next_audit_sequence,
    passkey,
    user,
)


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
            self.client.get(reverse("my_hours")),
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
        start = next_audit_sequence()
        for index in range(120):
            AuditEvent.objects.create(
                action="clock.in" if index % 2 else "passkey.verified",
                actor=self.admin if index % 3 else self.other,
                event_hash=f"{index:064d}",
                sequence=start + index,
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
        self.assertContains(response, "2 bewezen goedkeuren")
        self.assertContains(response, f'action="{reverse("entries_approve_clean")}"', html=False)
        self.assertContains(response, 'data-confirm="2 bewezen registraties goedkeuren?', html=False)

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
        # Deze tests gaan over het gedrag mét pauzes; de hoofdschakelaar staat
        # standaard uit en wordt hier bewust aangezet.
        self.platform = PlatformSettings.objects.create(pk=1, breaks_enabled=True)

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

    def test_automatic_break_is_off_until_a_rule_is_set(self):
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
            f"{reverse('export_selection')}?file_type=csv&hours_cycle=all"
        ).content.decode("utf-8-sig")
        self.assertIn("Bruto (minuten)", body)
        self.assertIn("Pauze (minuten)", body)
        self.assertIn("600;60;540", body)

    def test_a_break_may_not_consume_the_whole_registration(self):
        from uren.forms import ManualEntryForm

        PlatformSettings.objects.filter(pk=1).update(breaks_enabled=True)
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
        # Sinds 2.0 toont het rooster standaard de hele huidige week, ook wat
        # al geweest is; onder "Alles" blijft "Vanaf nu" de standaard.
        self.assertEqual(
            self.client.get(reverse("admin_shifts"), {"week": "alles"}).context["total"], 0
        )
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

    # Sinds 2.0: een dienst binnen een uur (of een lopende dienst) staat
    # bovenaan als grote kaart; latere diensten staan onder "Je diensten".
    def test_next_shift_is_shown(self):
        self._shift(3, note="Neem een jas mee")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Je diensten")
        self.assertContains(response, "Kassa")
        self.assertContains(response, "Neem een jas mee")
        self.assertNotContains(response, "Je staat nog niet ingepland.")

    def test_a_shift_within_the_hour_is_the_big_card(self):
        self._shift(0.5, note="Neem een jas mee")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, 'aria-label="Je volgende dienst"', html=False)
        self.assertContains(response, '<span class="hero-title">Kassa</span>', html=False)
        self.assertContains(response, "Neem een jas mee")

    def test_running_shift_is_shown_as_current(self):
        self._shift(-1, hours=4)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Je dienst nu")
        self.assertContains(response, '<span class="hero-title">Kassa</span>', html=False)
        # Nog niet ingeklokt: de knop nodigt uit om in te klokken.
        self.assertContains(response, "Scan om in te klokken")
        self.assertNotContains(response, "Je bent aan het werk")

    def test_running_shift_with_open_entry_shows_no_warning(self):
        self._shift(-1, hours=4)
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(minutes=30),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.OPEN,
        )
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Je bent aan het werk")
        self.assertContains(response, "Scan om uit te klokken")
        self.assertNotContains(response, "Scan om in te klokken")
        self.assertNotContains(response, "nog niet ingeklokt")

    def test_past_and_cancelled_shifts_are_not_shown(self):
        self._shift(-10, hours=2)
        self._shift(5, cancelled_at=timezone.now())
        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, "Je volgende dienst")
        self.assertNotContains(response, "Je dienst nu")
        self.assertNotContains(response, "Kassa")
        self.assertContains(response, "Je staat nog niet ingepland.")

    def test_someone_elses_shift_is_not_shown(self):
        other = user(username="niet-ik", full_name="Nina Niet")
        self._shift(3, volunteer=other)
        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, "Je volgende dienst")
        self.assertNotContains(response, "Kassa")
        self.assertContains(response, "Je staat nog niet ingepland.")


@override_settings(
    RISK_SHARED_QR_ACCOUNTS=3,
    RISK_MAX_DAILY_HOURS=16,
    RISK_IDENTICAL_DURATION_COUNT=4,
    RISK_UNPLANNED_MIN_COUNT=1,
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

    def test_a_group_during_an_arrival_peak_is_only_attention(self):
        """W-FB-09: drie mensen in twintig seconden is normaal bij een piek."""
        from uren.risk import detect_signals

        number = 0
        for window in range(1200, 1207):
            for _ in range(3):
                self._proof(user(username=f"piek{number}"), window)
                number += 1
        signals = [s for s in detect_signals() if s.kind == "doorgestuurde_qr"]
        self.assertTrue(signals)
        self.assertFalse([s for s in signals if s.is_high])
        self.assertIn("aankomstpiek", signals[0].detail)

    def test_more_than_a_kiosk_can_serve_is_always_high(self):
        from uren.risk import detect_signals

        number = 0
        for window in range(1300, 1307):
            for _ in range(3 if window != 1303 else 12):
                self._proof(user(username=f"veel{number}"), window)
                number += 1
        signals = [s for s in detect_signals() if s.kind == "doorgestuurde_qr"]
        high = [s for s in signals if s.is_high]
        self.assertEqual(len(high), 1)
        self.assertIn("12 verschillende", high[0].detail)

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
        self.assertIn("1 registratie buiten het rooster", signals[0].title)

    @override_settings(RISK_UNPLANNED_MIN_COUNT=2)
    def test_a_single_stray_entry_is_not_worth_a_signal(self):
        """Eén afwijking hoort bij een ingesprongen dienst."""
        from uren.risk import detect_signals

        volunteer = user(username="eenmalig", full_name="Eva Eenmalig")
        planned = timezone.now() - timedelta(days=6)
        Shift.objects.create(
            volunteer=volunteer,
            location=self.spot,
            starts_at=planned,
            ends_at=planned + timedelta(hours=2),
        )
        stray = timezone.now() - timedelta(hours=5)
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=stray,
            ended_at=stray + timedelta(hours=2),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )
        self.assertFalse([s for s in detect_signals() if s.kind == "buiten_rooster"])

    def test_unplanned_entries_are_grouped_per_person(self):
        """Eén regel per persoon; per registratie verdrongen tientallen regels
        de zwaardere signalen."""
        from uren.risk import detect_signals

        volunteer = user(username="veelklokker", full_name="Vera Veel")
        planned = timezone.now() - timedelta(days=6)
        Shift.objects.create(
            volunteer=volunteer,
            location=self.spot,
            starts_at=planned,
            ends_at=planned + timedelta(hours=2),
        )
        for index in range(5):
            start = timezone.now() - timedelta(days=index + 1, hours=3)
            TimeEntry.objects.create(
                volunteer=volunteer,
                started_at=start,
                ended_at=start + timedelta(hours=2),
                source=TimeEntry.Source.QR,
                status=TimeEntry.Status.APPROVED,
            )
        signals = [s for s in detect_signals() if s.kind == "buiten_rooster"]
        self.assertEqual(len(signals), 1, "moet één regel per persoon zijn")
        self.assertIn("5 registraties", signals[0].title)
        self.assertIn("10 uur", signals[0].detail)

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
        self.assertContains(response, "Een signaal is geen oordeel en verandert niets")

    def test_signal_panel_is_not_live_polled(self):
        admin = user(username="pollbeheer", is_admin=True)
        key = passkey(admin)
        client = Client()
        client.force_login(admin)
        mark_recent(client, key)
        response = client.get(f"{reverse('admin_dashboard')}?deel=signalen")
        self.assertNotContains(response, "data-live-url")


class PushAndNotificationTests(TestCase):
    """Meldingen staan altijd in de app; push is alleen de aanjager."""

    def setUp(self):
        self.volunteer = user(username="melder", full_name="Mees Melding")
        self.admin = user(username="meldbeheer", full_name="Marit Beheer", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def _pending_entry(self):
        return closed_entry(self.volunteer, minutes=90)

    def test_approval_creates_a_notification(self):
        entry = self._pending_entry()
        self.client.post(reverse("entry_approve", args=[entry.pk]))
        note = Notification.objects.get(user=self.volunteer)
        self.assertEqual(note.kind, Notification.Kind.ENTRY_APPROVED)
        self.assertIn("goedgekeurd", note.title)

    def test_rejection_notification_contains_the_reason(self):
        entry = self._pending_entry()
        self.client.post(
            reverse("entry_reject", args=[entry.pk]),
            {"reason": "Deze uren staan niet in het rooster."},
        )
        note = Notification.objects.get(user=self.volunteer)
        self.assertEqual(note.kind, Notification.Kind.ENTRY_REJECTED)
        self.assertIn("niet in het rooster", note.body)

    def test_bulk_approval_notifies_everyone(self):
        other = user(username="tweedemelder")
        self._pending_entry()
        closed_entry(other, minutes=60)
        self.client.post(reverse("entries_approve_clean"))
        self.assertEqual(Notification.objects.count(), 2)

    def test_unread_notifications_appear_in_the_app(self):
        Notification.objects.create(
            user=self.volunteer,
            kind=Notification.Kind.ENTRY_APPROVED,
            title="Je uren zijn goedgekeurd",
            body="2 u op 24-07 is goedgekeurd.",
        )
        volunteer_client = Client()
        volunteer_client.force_login(self.volunteer)
        response = volunteer_client.get(reverse("dashboard"))
        self.assertContains(response, "Je uren zijn goedgekeurd")

    def test_marking_as_read_hides_them(self):
        Notification.objects.create(
            user=self.volunteer,
            kind=Notification.Kind.ENTRY_APPROVED,
            title="Gelezen worden",
            body="x",
        )
        volunteer_client = Client()
        volunteer_client.force_login(self.volunteer)
        volunteer_client.post(reverse("notifications_mark_read"))
        self.assertNotContains(
            volunteer_client.get(reverse("dashboard")), "Gelezen worden"
        )

    def test_notifications_api_only_returns_your_own(self):
        Notification.objects.create(
            user=self.volunteer, kind=Notification.Kind.ENTRY_APPROVED,
            title="Van mij", body="x",
        )
        Notification.objects.create(
            user=self.admin, kind=Notification.Kind.ENTRY_APPROVED,
            title="Van iemand anders", body="x",
        )
        volunteer_client = Client()
        volunteer_client.force_login(self.volunteer)
        payload = volunteer_client.get(reverse("notifications_api")).json()
        titles = [item["title"] for item in payload["notifications"]]
        self.assertEqual(titles, ["Van mij"])

    def test_push_is_disabled_without_a_vapid_key(self):
        from uren.push import push_available

        self.assertFalse(push_available())
        payload = self.client.get(reverse("push_public_key")).json()
        self.assertFalse(payload["available"])
        self.assertEqual(payload["public_key"], "")

    def test_generated_key_enables_push_and_yields_a_usable_public_key(self):
        from uren.push import generate_private_key_pem, public_key_bytes, push_available

        pem = generate_private_key_pem()
        with override_settings(
            VAPID_PRIVATE_KEY=pem,
            VAPID_PRIVATE_KEY_FILE="",
            VAPID_CONTACT="mailto:beheer@example.nl",
        ):
            self.assertTrue(push_available())
            raw = public_key_bytes()
            # Ongecomprimeerd EC-punt: 0x04 plus twee coördinaten van 32 bytes.
            self.assertEqual(len(raw), 65)
            self.assertEqual(raw[0], 0x04)

    def test_vapid_header_is_a_correctly_signed_es256_jwt(self):
        import base64 as b64
        import json as jsonlib

        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

        from uren.push import _vapid_headers, generate_private_key_pem

        pem = generate_private_key_pem()
        with override_settings(
            VAPID_PRIVATE_KEY=pem,
            VAPID_PRIVATE_KEY_FILE="",
            VAPID_CONTACT="mailto:beheer@example.nl",
        ):
            headers = _vapid_headers("https://fcm.googleapis.com/fcm/send/abc")

        token = headers["Authorization"].split("t=")[1].split(",")[0]
        header_b64, payload_b64, signature_b64 = token.split(".")

        def unpad(value):
            return b64.urlsafe_b64decode(value + "=" * (-len(value) % 4))

        payload = jsonlib.loads(unpad(payload_b64))
        self.assertEqual(payload["aud"], "https://fcm.googleapis.com")
        self.assertEqual(payload["sub"], "mailto:beheer@example.nl")

        raw = unpad(signature_b64)
        self.assertEqual(len(raw), 64, "JWS verlangt kale r||s, geen DER")
        public_key = serialization.load_pem_private_key(
            pem.encode(), password=None
        ).public_key()
        public_key.verify(
            encode_dss_signature(
                int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
            ),
            f"{header_b64}.{payload_b64}".encode(),
            ec.ECDSA(hashes.SHA256()),
        )

    def test_subscription_endpoint_must_be_https(self):
        volunteer_client = Client()
        volunteer_client.force_login(self.volunteer)
        response = volunteer_client.post(
            reverse("push_subscribe"),
            data=json.dumps({"endpoint": "http://onveilig.example/x"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(PushSubscription.objects.exists())

    def test_subscribe_and_unsubscribe(self):
        volunteer_client = Client()
        volunteer_client.force_login(self.volunteer)
        endpoint = "https://fcm.googleapis.com/fcm/send/token-abc"
        volunteer_client.post(
            reverse("push_subscribe"),
            data=json.dumps({"endpoint": endpoint}),
            content_type="application/json",
        )
        self.assertEqual(PushSubscription.objects.filter(user=self.volunteer).count(), 1)
        volunteer_client.post(
            reverse("push_unsubscribe"),
            data=json.dumps({"endpoint": endpoint}),
            content_type="application/json",
        )
        self.assertFalse(PushSubscription.objects.exists())

    def test_a_gone_subscription_is_cleaned_up(self):
        from uren.push import wake, deliver_pending

        PushSubscription.objects.create(
            user=self.volunteer, endpoint="https://fcm.googleapis.com/fcm/send/verlopen"
        )
        pem = None
        from uren.push import generate_private_key_pem

        pem = generate_private_key_pem()
        with override_settings(
            VAPID_PRIVATE_KEY=pem,
            VAPID_PRIVATE_KEY_FILE="",
            VAPID_CONTACT="mailto:beheer@example.nl",
        ):
            with mock.patch("uren.push.deliver", return_value=410):
                wake(self.volunteer)
                deliver_pending()
        self.assertFalse(PushSubscription.objects.exists())

    def test_a_failing_push_never_breaks_the_notification(self):
        from uren.push import notify

        pem_settings = {
            "VAPID_PRIVATE_KEY": "",
            "VAPID_PRIVATE_KEY_FILE": "",
            "VAPID_CONTACT": "",
        }
        with override_settings(**pem_settings):
            note = notify(
                self.volunteer,
                kind=Notification.Kind.ENTRY_APPROVED,
                title="Zonder push",
                body="Blijft in de app staan.",
            )
        self.assertTrue(Notification.objects.filter(pk=note.pk).exists())

    def test_reminder_for_a_long_running_entry(self):
        from uren.services import remind_long_running_entries

        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=10),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.OPEN,
        )
        with override_settings(CLOCK_REMINDER_HOURS=8):
            self.assertEqual(remind_long_running_entries(), 1)
            # Tweede ronde stuurt niets nogmaals.
            self.assertEqual(remind_long_running_entries(), 0)
        note = Notification.objects.get(kind=Notification.Kind.STILL_CLOCKED_IN)
        self.assertIn("nog aan het werk", note.title)

    def test_reminder_can_be_switched_off(self):
        from uren.services import remind_long_running_entries

        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=20),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.OPEN,
        )
        with override_settings(CLOCK_REMINDER_HOURS=0):
            self.assertEqual(remind_long_running_entries(), 0)
        self.assertFalse(Notification.objects.exists())

    def test_generate_vapid_key_command_writes_a_protected_file(self):
        import os
        import tempfile

        from django.core.management import call_command

        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "vapid.pem")
            call_command("generate_vapid_key", "--output", target)
            self.assertTrue(os.path.exists(target))
            self.assertEqual(oct(os.stat(target).st_mode)[-3:], "600")
            with open(target) as handle:
                self.assertIn("PRIVATE KEY", handle.read())


class BreakMasterSwitchTests(TestCase):
    """De pauzefunctie moet als geheel aan en uit kunnen, inclusief het
    invoerveld."""

    def setUp(self):
        self.admin = user(username="pauzeschakelaar", full_name="Puck Pauze", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.platform = PlatformSettings.objects.create(pk=1)

    def test_breaks_are_off_by_default(self):
        self.assertFalse(self.platform.breaks_enabled)
        self.assertEqual(self.platform.automatic_break_for(600), 0)

    def test_break_field_is_hidden_when_the_feature_is_off(self):
        volunteer = user(username="zonderpauze")
        volunteer_client = Client()
        volunteer_client.force_login(volunteer)
        response = volunteer_client.get(reverse("manual_entry"))
        self.assertNotContains(response, "Pauze in minuten")
        self.assertNotIn("break_minutes", response.context["form"].fields)

    def test_break_field_appears_when_the_feature_is_on(self):
        PlatformSettings.objects.filter(pk=1).update(breaks_enabled=True)
        volunteer = user(username="metpauze")
        volunteer_client = Client()
        volunteer_client.force_login(volunteer)
        response = volunteer_client.get(reverse("manual_entry"))
        self.assertContains(response, "Pauze in minuten")
        self.assertIn("break_minutes", response.context["form"].fields)

    def test_automatic_deduction_never_runs_while_switched_off(self):
        PlatformSettings.objects.filter(pk=1).update(
            breaks_enabled=False, auto_break_after_hours=4, auto_break_minutes=45
        )
        self.assertEqual(PlatformSettings.current().automatic_break_for(600), 0)

    def test_switching_off_also_clears_the_automatic_rule(self):
        """Anders blijft er een verborgen instelling achter die later
        onverwacht weer aanslaat."""
        PlatformSettings.objects.filter(pk=1).update(
            breaks_enabled=True, auto_break_after_hours=6, auto_break_minutes=30
        )
        response = self.client.post(
            reverse("break_settings_edit"),
            {"auto_break_after_hours": 6, "auto_break_minutes": 30},
        )
        self.assertEqual(response.status_code, 302)
        platform = PlatformSettings.current()
        self.assertFalse(platform.breaks_enabled)
        self.assertEqual(platform.auto_break_after_hours, 0)
        self.assertEqual(platform.auto_break_minutes, 0)

    def test_enabling_with_a_rule_is_recorded(self):
        response = self.client.post(
            reverse("break_settings_edit"),
            {
                "breaks_enabled": "on",
                "auto_break_after_hours": 6,
                "auto_break_minutes": 30,
            },
        )
        self.assertEqual(response.status_code, 302)
        platform = PlatformSettings.current()
        self.assertTrue(platform.breaks_enabled)
        self.assertEqual(platform.automatic_break_for(400), 30)
        event = AuditEvent.objects.get(action="platform.breaks_updated")
        self.assertEqual(event.action_label, "Pauzeregels aangepast")
        self.assertTrue(event.details["enabled"])

    def test_a_rule_without_minutes_is_refused(self):
        response = self.client.post(
            reverse("break_settings_edit"),
            {"breaks_enabled": "on", "auto_break_after_hours": 6, "auto_break_minutes": 0},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Vul in hoeveel minuten")

    def test_settings_live_under_beheer_and_not_on_the_platform_page(self):
        platform_page = self.client.get(reverse("platform_settings_edit"))
        self.assertNotContains(platform_page, "Automatisch pauze aftrekken")
        self.assertNotContains(platform_page, 'name="breaks_enabled"', html=False)
        # Sinds 2.0: Beheer -> Instellingen -> Pauzes.
        self.assertContains(
            self.client.get(reverse("admin_dashboard")),
            f'href="{reverse("admin_settings")}"',
            html=False,
        )
        self.assertContains(
            self.client.get(reverse("admin_settings")),
            f'href="{reverse("break_settings_edit")}"',
            html=False,
        )

    def test_existing_breaks_survive_switching_off(self):
        """Al vastgelegde pauzes horen bij afgeronde uren en veranderen niet."""
        PlatformSettings.objects.filter(pk=1).update(breaks_enabled=True)
        volunteer = user(username="oudepauze")
        started = timezone.now() - timedelta(hours=5)
        entry = TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=started,
            ended_at=started + timedelta(hours=4),
            break_minutes=30,
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        PlatformSettings.objects.filter(pk=1).update(breaks_enabled=False)
        entry.refresh_from_db()
        self.assertEqual(entry.break_minutes, 30)
        self.assertEqual(entry.stored_duration_minutes, 210)

    def test_a_volunteer_cannot_change_the_break_rules(self):
        volunteer = user(username="geenbeheer")
        volunteer_client = Client()
        volunteer_client.force_login(volunteer)
        self.assertEqual(
            volunteer_client.get(reverse("break_settings_edit")).status_code, 403
        )


class NotificationRetentionTests(TestCase):
    """Meldingen zijn een hulpmiddel, geen administratie; zonder opruiming
    groeit die tabel oneindig."""

    def setUp(self):
        self.volunteer = user(username="opruimen")

    def _note(self, *, age_days, read):
        note = Notification.objects.create(
            user=self.volunteer,
            kind=Notification.Kind.ENTRY_APPROVED,
            title="x",
            body="y",
            read_at=timezone.now() - timedelta(days=age_days) if read else None,
        )
        Notification.objects.filter(pk=note.pk).update(
            created_at=timezone.now() - timedelta(days=age_days)
        )
        return note

    @override_settings(NOTIFICATION_RETENTION_DAYS=60)
    def test_old_read_and_unread_notifications_are_removed(self):
        from uren.services import cleanup_read_notifications

        old_read = self._note(age_days=90, read=True)
        old_unread = self._note(age_days=90, read=False)
        recent = self._note(age_days=5, read=True)
        self.assertEqual(cleanup_read_notifications(), 2)
        remaining = set(Notification.objects.values_list("pk", flat=True))
        self.assertEqual(remaining, {recent.pk})
        self.assertNotIn(old_read.pk, remaining)
        self.assertNotIn(old_unread.pk, remaining)

    @override_settings(NOTIFICATION_RETENTION_DAYS=0)
    def test_cleanup_can_be_switched_off(self):
        from uren.services import cleanup_read_notifications

        self._note(age_days=400, read=True)
        self.assertEqual(cleanup_read_notifications(), 0)
        self.assertEqual(Notification.objects.count(), 1)


class BulkPushTests(TestCase):
    """Bulkgoedkeuren mag niet één HTTPS-aanroep per registratie doen; dat kan
    de servertimeout overschrijden."""

    def test_each_device_is_woken_once_per_bulk_action(self):
        admin = user(username="bulkpush", is_admin=True)
        key = passkey(admin)
        client = Client()
        client.force_login(admin)
        mark_recent(client, key)
        volunteer = user(username="veelmeldingen")
        for _ in range(5):
            closed_entry(volunteer, minutes=60)

        with mock.patch("uren.views.wake") as wake_mock:
            with mock.patch("uren.push.push_available", return_value=True):
                client.post(reverse("entries_approve_clean"))
        self.assertEqual(Notification.objects.count(), 5)
        self.assertEqual(
            wake_mock.call_count,
            1,
            "vijf registraties van één persoon mogen één wekverzoek geven",
        )


class KioskReachabilityTests(TestCase):
    """Zonder link moest een beheerder de UUID van een QR-scherm met de hand
    intypen om het na een browserherstart weer te openen."""

    def setUp(self):
        self.admin = user(username="kioskbeheer", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.spot = location("Kioskplein")

    def test_enrolled_kiosk_can_be_opened_from_the_overview(self):
        kiosk = Kiosk.objects.create(
            name="Tablet ingang",
            location=self.spot,
            clock_mode=ClockMode.TOGGLE,
            credential_hash=hash_token("cred"),
            enrolled_at=timezone.now(),
        )
        response = self.client.get(reverse("admin_devices"))
        self.assertContains(response, reverse("kiosk_display", args=[kiosk.pk]))

    def test_an_unenrolled_kiosk_offers_no_display_link(self):
        kiosk = Kiosk.objects.create(
            name="Nog koppelen", location=self.spot, clock_mode=ClockMode.TOGGLE
        )
        response = self.client.get(reverse("admin_devices"))
        self.assertNotContains(response, reverse("kiosk_display", args=[kiosk.pk]))


class PasskeyPolicyClarityTests(TestCase):
    """Bij elk ander platformbeleid dan 'flexibel' negeert passkey_required()
    de instelling per account. Een bedienbaar veld dat niets doet is
    misleidend."""

    def setUp(self):
        self.admin = user(username="beleidbeheer", full_name="Bo Beleid", is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        # Deze view vraagt een actiegebonden bevestiging voor beveiligingsbeleid.
        mark_recent(self.client, self.key, purpose="security_policy")
        self.volunteer = user(username="beleidvrijwilliger", full_name="Vic Beleid")
        self.platform = PlatformSettings.objects.create(pk=1)

    def _set_policy(self, policy):
        PlatformSettings.objects.filter(pk=1).update(passkey_policy=policy)

    def _post_exception(self):
        prefix = f"account-{self.volunteer.pk}"
        return self.client.post(
            reverse("passkey_user_policy_update", args=[self.volunteer.pk]),
            {
                f"{prefix}-passkey_requirement": "exempt",
                f"{prefix}-passkey_exemption_reason": "Werkt zonder smartphone.",
                f"{prefix}-passkey_exempt_until": "",
            },
        )

    def test_fields_are_disabled_under_the_strict_policy(self):
        self._set_policy(PlatformSettings.PasskeyPolicy.REQUIRED)
        response = self.client.get(reverse("passkey_policy_settings"))
        row = next(
            r for r in response.context["policy_rows"]
            if r["account"].pk == self.volunteer.pk
        )
        self.assertFalse(row["form"].effective_here)
        self.assertTrue(row["form"].fields["passkey_requirement"].disabled)
        # Sinds 2.0 staat er geen (onbruikbaar) formulier per persoon, maar
        # een verwijzing naar het beleid dat uitzonderingen toestaat.
        self.assertContains(response, "om per persoon af te wijken")
        self.assertNotContains(
            response,
            f'action="{reverse("passkey_user_policy_update", args=[self.volunteer.pk])}"',
            html=False,
        )

    def test_fields_are_editable_under_the_flexible_policy(self):
        self._set_policy(PlatformSettings.PasskeyPolicy.FLEXIBLE)
        response = self.client.get(reverse("passkey_policy_settings"))
        row = next(
            r for r in response.context["policy_rows"]
            if r["account"].pk == self.volunteer.pk
        )
        self.assertTrue(row["form"].effective_here)
        self.assertFalse(row["form"].fields["passkey_requirement"].disabled)

    def test_saving_is_refused_under_the_strict_policy(self):
        """Ook buiten de interface om: anders staat er een instelling in de
        database die nergens wordt gelezen."""
        self._set_policy(PlatformSettings.PasskeyPolicy.REQUIRED)
        response = self._post_exception()
        self.assertEqual(response.status_code, 302)
        self.volunteer.refresh_from_db()
        self.assertEqual(
            self.volunteer.passkey_requirement, User.PasskeyRequirement.INHERIT
        )

    def test_saving_works_under_the_flexible_policy(self):
        self._set_policy(PlatformSettings.PasskeyPolicy.FLEXIBLE)
        self._post_exception()
        self.volunteer.refresh_from_db()
        self.assertEqual(
            self.volunteer.passkey_requirement, User.PasskeyRequirement.EXEMPT
        )

    def test_saving_is_refused_in_emergency_mode_too(self):
        self._set_policy(PlatformSettings.PasskeyPolicy.DISABLED)
        self._post_exception()
        self.volunteer.refresh_from_db()
        self.assertEqual(
            self.volunteer.passkey_requirement, User.PasskeyRequirement.INHERIT
        )


class UiPromiseTests(TestCase):
    """Geen bedienbaar element dat de server hoe dan ook weigert."""

    def test_last_passkey_offers_no_disconnect_button(self):
        volunteer = user(username="eentoestel")
        only_key = passkey(volunteer)
        client = Client()
        client.force_login(volunteer)
        response = client.get(reverse("passkey_manage"))
        self.assertEqual(response.context["active_passkey_count"], 1)
        self.assertNotContains(
            response, reverse("passkey_self_revoke", args=[only_key.pk])
        )
        # Sinds 2.0 staat het toestel in de lijst zonder ⋯-menu.
        self.assertContains(response, '<span class="item-title">Testtelefoon</span>', html=False)
        self.assertNotContains(response, 'aria-label="Meer voor Testtelefoon"', html=False)
        self.assertNotContains(response, "Loskoppelen")

    def test_a_second_passkey_unlocks_disconnecting(self):
        volunteer = user(username="tweetoestellen")
        first = passkey(volunteer)
        Passkey.objects.create(
            user=volunteer,
            name="Tweede toestel",
            credential_id=b"tweede-credential",
            public_key=b"y" * 32,
        )
        client = Client()
        client.force_login(volunteer)
        response = client.get(reverse("passkey_manage"))
        self.assertEqual(response.context["active_passkey_count"], 2)
        self.assertContains(
            response, reverse("passkey_self_revoke", args=[first.pk])
        )

    def test_a_location_with_an_open_round_is_not_offered_again(self):
        controller = user(username="rondecontroleur", is_controller=True)
        key = passkey(controller)
        busy = location("Bezet plein")
        free = location("Vrij plein")
        AttendanceRound.objects.create(controller=controller, location=busy)
        client = Client()
        client.force_login(controller)
        mark_recent(client, key)
        response = client.get(reverse("round_start"))
        choices = list(response.context["form"].fields["location"].queryset)
        self.assertIn(free, choices)
        self.assertNotIn(busy, choices, "de server zou deze keuze toch weigeren")

    def test_an_inactive_location_is_never_offered(self):
        controller = user(username="controle2", is_controller=True)
        key = passkey(controller)
        location("Actief plein")
        Location.objects.create(name="Dicht plein", active=False)
        client = Client()
        client.force_login(controller)
        mark_recent(client, key)
        names = [
            spot.name
            for spot in client.get(reverse("round_start")).context["form"]
            .fields["location"].queryset
        ]
        self.assertIn("Actief plein", names)
        self.assertNotIn("Dicht plein", names)


class BulkApprovalScopeTests(TestCase):
    """De bulkgoedkeuring mag alleen doen wat haar eigen knop belooft.

    Het paneel zegt letterlijk: "Deze zijn via NFC of QR geklokt en hebben geen
    risicomarkering." De filter keek alleen naar een lege ``risks``-lijst.
    Daardoor liftten twee categorieën mee die juist stuk voor stuk beoordeeld
    horen te worden: zelf ingevoerde uren, en via een klokpunt geregistreerde
    uren die de vrijwilliger daarna zelf had bijgesteld.
    """

    def setUp(self):
        self.admin = user(username="bulkbeheer", full_name="Bea Beheer", is_admin=True)
        self.admin_key = passkey(self.admin)
        self.volunteer = user(username="bulkvrijwilliger")
        self.volunteer_key = passkey(self.volunteer)
        self.spot = location("Bulkplein")

    def _edit_as_volunteer(self, entry, *, hours_back):
        """De vrijwilliger past zijn eigen registratie aan, zoals in de app.

        De bevestiging is aan deze ene registratie gebonden; dat is precies wat
        de view via ``manual:<pk>`` verlangt.
        """
        client = Client()
        client.force_login(self.volunteer)
        mark_recent(client, self.volunteer_key, purpose=f"manual:{entry.pk}")
        started = timezone.localtime(timezone.now() - timedelta(hours=hours_back))
        ended = timezone.localtime(timezone.now() - timedelta(minutes=5))
        response = client.post(
            reverse("manual_entry_edit", args=[entry.pk]),
            {
                "started_at": started.strftime("%Y-%m-%dT%H:%M"),
                "ended_at": ended.strftime("%Y-%m-%dT%H:%M"),
                "note": "",
            },
        )
        self.assertRedirects(response, reverse("my_hours"))
        return response

    def _clocked_entry(self, **overrides):
        started = timezone.now() - timedelta(hours=3)
        defaults = {
            "volunteer": self.volunteer,
            "started_at": started,
            "ended_at": started + timedelta(hours=1),
            "source": TimeEntry.Source.QR,
            "status": TimeEntry.Status.PENDING,
            "start_location": self.spot,
        }
        defaults.update(overrides)
        return TimeEntry.objects.create(**defaults)

    def _bulk_approve(self):
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        return client.post(reverse("entries_approve_clean"))

    def test_a_clocked_entry_without_risks_is_still_approved(self):
        entry = self._clocked_entry()
        self._bulk_approve()
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.APPROVED)

    def test_self_entered_hours_are_never_bulk_approved(self):
        entry = self._clocked_entry(source=TimeEntry.Source.MANUAL)
        self._bulk_approve()
        entry.refresh_from_db()
        self.assertEqual(
            entry.status,
            TimeEntry.Status.PENDING,
            "zelf ingevoerde uren hebben geen bewijs en horen los te worden bekeken",
        )

    def test_self_entered_hours_are_not_counted_as_clean(self):
        self._clocked_entry(source=TimeEntry.Source.MANUAL)
        client = Client()
        client.force_login(self.admin)
        response = client.get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        self.assertEqual(response.context["clean_pending_count"], 0)

    def test_editing_a_clocked_entry_marks_it_and_blocks_bulk_approval(self):
        entry = self._clocked_entry(status=TimeEntry.Status.APPROVED)
        self._edit_as_volunteer(entry, hours_back=9)
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertIn("handmatig_aangepast", entry.risks)
        self.assertIn("tijden achteraf zelf aangepast", entry.risk_labels)

        self._bulk_approve()
        entry.refresh_from_db()
        self.assertEqual(
            entry.status,
            TimeEntry.Status.PENDING,
            "een zelf opgerekte registratie mag niet blind worden goedgekeurd",
        )

    def test_the_adjustment_is_visible_in_the_review_panel(self):
        entry = self._clocked_entry()
        self._edit_as_volunteer(entry, hours_back=4)
        client = Client()
        client.force_login(self.admin)
        response = client.get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        self.assertContains(response, "tijden achteraf zelf aangepast")

    def test_the_revision_records_the_added_marker(self):
        entry = self._clocked_entry()
        self._edit_as_volunteer(entry, hours_back=4)
        revision = entry.revisions.get()
        self.assertEqual(revision.old_values["risks"], [])
        self.assertEqual(revision.new_values["risks"], ["handmatig_aangepast"])


class AdminCorrectionTests(TestCase):
    """De beheercorrectie moet doen wat het formulier toont."""

    def setUp(self):
        self.admin = user(username="correctiebeheer", is_admin=True)
        self.key = passkey(self.admin)
        self.volunteer = user(username="correctievrijwilliger")
        self.client = Client()
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def _entry(self, break_minutes=0):
        started = timezone.now() - timedelta(hours=5)
        return TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=started,
            ended_at=started + timedelta(hours=4),
            break_minutes=break_minutes,
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )

    def test_the_pause_field_is_shown_and_applied_when_breaks_are_enabled(self):
        PlatformSettings.objects.update_or_create(
            pk=1, defaults={"breaks_enabled": True}
        )
        entry = self._entry(break_minutes=45)
        page = self.client.get(reverse("admin_entry_edit", args=[entry.pk]))
        self.assertContains(page, "break_minutes")

        started = timezone.localtime(entry.started_at)
        ended = timezone.localtime(entry.ended_at)
        self.client.post(
            reverse("admin_entry_edit", args=[entry.pk]),
            {
                "started_at": started.strftime("%Y-%m-%dT%H:%M"),
                "ended_at": ended.strftime("%Y-%m-%dT%H:%M"),
                "note": "",
                "break_minutes": 15,
            },
        )
        entry.refresh_from_db()
        self.assertEqual(entry.break_minutes, 15)
        self.assertEqual(entry.stored_duration_minutes, 4 * 60 - 15)

    def test_the_pause_is_left_alone_when_breaks_are_disabled(self):
        PlatformSettings.objects.update_or_create(
            pk=1, defaults={"breaks_enabled": False}
        )
        entry = self._entry(break_minutes=30)
        started = timezone.localtime(entry.started_at)
        ended = timezone.localtime(entry.ended_at)
        self.client.post(
            reverse("admin_entry_edit", args=[entry.pk]),
            {
                "started_at": started.strftime("%Y-%m-%dT%H:%M"),
                "ended_at": ended.strftime("%Y-%m-%dT%H:%M"),
                "note": "",
            },
        )
        entry.refresh_from_db()
        self.assertEqual(entry.break_minutes, 30)

    def test_a_late_conflict_becomes_a_form_error_instead_of_a_server_error(self):
        entry = self._entry()
        started = timezone.localtime(entry.started_at)
        ended = timezone.localtime(entry.ended_at)
        with mock.patch(
            "uren.views.validate_manual_interval",
            side_effect=ValidationError("Deze tijd overlapt met een bestaande registratie."),
        ):
            response = self.client.post(
                reverse("admin_entry_edit", args=[entry.pk]),
                {
                    "started_at": started.strftime("%Y-%m-%dT%H:%M"),
                    "ended_at": ended.strftime("%Y-%m-%dT%H:%M"),
                    "note": "",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "overlapt met een bestaande registratie")


class WorkerShutdownTests(TestCase):
    """Een stopsignaal moet het wachten meteen afbreken.

    Met een gewone ``time.sleep`` liep het interval na SIGTERM gewoon uit: bij
    de ingestelde zestig seconden duurde afsluiten tot een minuut, terwijl
    Docker na tien seconden SIGKILL stuurt.
    """

    def test_a_stop_signal_ends_the_wait_immediately(self):
        captured = {}

        def capture(signum, handler):
            captured[signum] = handler

        started = time.monotonic()
        with mock.patch("uren.management.commands.runworker.signal.signal", capture):
            with mock.patch(
                "uren.management.commands.runworker.threading.Event"
            ) as event_class:
                event = event_class.return_value
                # Eerste ronde draait, daarna is het stopsignaal binnen.
                event.is_set.side_effect = [False, True]
                call_command("runworker", "--interval", "600")
        self.assertLess(time.monotonic() - started, 30)
        event.wait.assert_called_once_with(600)

        # De geregistreerde handler zet het event; hij slaapt niet zelf.
        self.assertIn(signal.SIGTERM, captured)
        captured[signal.SIGTERM](signal.SIGTERM, None)
        event.set.assert_called_once_with()

    def test_one_cycle_records_a_successful_heartbeat(self):
        call_command("runworker", "--once")
        heartbeat = WorkerHeartbeat.objects.get(name="periodic")
        self.assertIsNotNone(heartbeat.last_success_at)
        self.assertEqual(heartbeat.last_error, "")
