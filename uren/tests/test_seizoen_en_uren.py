"""Seizoen, bewezen uren en de bevindingen uit de functionele test (2.0).

Eén bestand voor de besluiten van 3 november 2026: urenperiode heet seizoen,
bewezen uren keuren vanzelf goed, Start toont seizoensvoortgang, beheer krijgt
"sinds je laatste bezoek", en de bugs B5–B13 plus de losse bevindingen.
"""

import ast
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import password_validation
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from uren import services
from uren.forms import PayoutAccountForm
from uren.models import (
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    AuditEvent,
    Availability,
    BuildDay,
    ClockMode,
    CreditCondition,
    CreditRule,
    CreditsPage,
    CreditType,
    HoursSeason,
    Invitation,
    Kiosk,
    PlatformSettings,
    Shift,
    TimeEntry,
    TimeEntryRevision,
    User,
)
from uren.overview import admin_overview, mark_seen
from uren.seasons import reward_progress, season_totals, seasons_for
from uren.security import hash_token, issue_qr_payload
from uren.timeutils import format_time

from .factories import location, mark_recent, passkey, user


def _no_passkey_required(**extra):
    PlatformSettings.objects.update_or_create(
        pk=1,
        defaults={
            "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
            "passkey_policy_reason": "testomgeving zonder passkeyhardware",
            **extra,
        },
    )


def _entry(volunteer, *, hours=2, ago=timedelta(hours=1), status=TimeEntry.Status.APPROVED, **extra):
    ended = timezone.now() - ago
    return TimeEntry.objects.create(
        volunteer=volunteer,
        started_at=ended - timedelta(hours=hours),
        ended_at=ended,
        source=extra.pop("source", TimeEntry.Source.MANUAL),
        status=status,
        **extra,
    )


class _Base(TestCase):
    def setUp(self):
        _no_passkey_required()
        self.spot = location("Bouwplaats")
        self.volunteer = user(username="seizoenvrijwilliger", full_name="Sanne Seizoen")
        self.admin = user(
            username="seizoenbeheer", full_name="Bram Beheer", is_admin=True, is_volunteer=False
        )
        self.admin_key = passkey(self.admin)
        self.client.force_login(self.volunteer)

    def admin_client(self):
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        return client

    def kiosk(self, name="Ingang"):
        return Kiosk.objects.create(name=name, location=self.spot, clock_mode=ClockMode.TOGGLE)

    def qr_clock(self, kiosk, client=None):
        client = client or self.client
        token, _ = issue_qr_payload(kiosk)
        client.get(f"{reverse('qr_scan')}?code={token}")
        page = client.get(reverse("clock_confirm"))
        return client.post(
            reverse("clock_action"),
            {
                "proof_id": str(page.context["proof"].pk),
                "idempotency_key": page.context["idempotency_key"],
            },
            follow=True,
        )


# --------------------------------------------------------------------------
# 1. Bewezen uren keuren automatisch goed
# --------------------------------------------------------------------------


class AutoApprovalTests(_Base):
    def test_qr_in_and_out_without_risk_is_approved_by_the_system(self):
        kiosk = self.kiosk()
        with freeze_time("2026-10-27 08:00:00"):
            self.qr_clock(kiosk)
        with freeze_time("2026-10-27 12:00:00"):
            response = self.qr_clock(kiosk)
        entry = TimeEntry.objects.get(volunteer=self.volunteer)
        self.assertEqual(entry.status, TimeEntry.Status.APPROVED)
        self.assertIsNone(entry.approved_by)
        self.assertEqual(entry.risks, [])
        event = AuditEvent.objects.get(action="entry.auto_approved", target_id=str(entry.pk))
        self.assertIsNone(event.actor_id)
        self.assertEqual(event.details["rule"], "bewezen_uren")
        self.assertEqual(event.action_label, "Bewezen uren automatisch goedgekeurd")
        self.assertContains(response, "Je uren zijn goedgekeurd")

    def test_platform_setting_off_sends_proven_hours_to_review(self):
        PlatformSettings.objects.filter(pk=1).update(auto_approve_proven=False)
        kiosk = self.kiosk()
        with freeze_time("2026-10-27 08:00:00"):
            self.qr_clock(kiosk)
        with freeze_time("2026-10-27 12:00:00"):
            self.qr_clock(kiosk)
        entry = TimeEntry.objects.get(volunteer=self.volunteer)
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        # Zonder aandachtspunt: de bulkactie "bewezen" pakt hem op.
        self.assertEqual(entry.risks, [])
        self.assertFalse(AuditEvent.objects.filter(action="entry.auto_approved").exists())

    def test_longer_than_a_normal_shift_waits_with_a_reason(self):
        kiosk = self.kiosk()
        with freeze_time("2026-10-27 06:00:00"):
            self.qr_clock(kiosk)
        with freeze_time("2026-10-27 19:30:00"):
            # Na twaalf uur is de sessie verlopen; opnieuw inloggen hoort erbij.
            self.client.force_login(self.volunteer)
            self.qr_clock(kiosk)
        entry = TimeEntry.objects.get(volunteer=self.volunteer)
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertIn("langer_dan_normaal", entry.risks)
        self.assertIn("langer dan een normale dienst", entry.risk_labels)

    def test_a_crowded_qr_window_blocks_automatic_approval(self):
        kiosk = self.kiosk()
        now = timezone.now()
        proofs = [
            AttendanceProof.objects.create(
                source=AttendanceProof.Source.QR,
                session_key_hash=f"sessie-{index}",
                location=self.spot,
                clock_mode=ClockMode.TOGGLE,
                kiosk=kiosk,
                window=4242,
                user=user(username=f"doorgestuurd{index}", full_name=f"Door Gestuurd {index}"),
                expires_at=now + timedelta(minutes=2),
            )
            for index in range(11)
        ]
        own = AttendanceProof.objects.create(
            source=AttendanceProof.Source.QR,
            session_key_hash="eigen",
            location=self.spot,
            clock_mode=ClockMode.TOGGLE,
            kiosk=kiosk,
            window=4242,
            user=self.volunteer,
            expires_at=now + timedelta(minutes=2),
        )
        end = AttendanceProof.objects.create(
            source=AttendanceProof.Source.QR,
            session_key_hash="eigen-uit",
            location=self.spot,
            clock_mode=ClockMode.TOGGLE,
            kiosk=kiosk,
            window=9999,
            expires_at=now + timedelta(minutes=2),
        )
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=now - timedelta(hours=3),
            ended_at=now,
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
            start_proof=own,
        )
        approve, extra = services.proven_approval(entry, end)
        self.assertFalse(approve)
        self.assertEqual(extra, ["gedeelde_qr_code"])
        self.assertEqual(len(proofs), 11)

    def test_self_entered_hours_never_approve_automatically(self):
        entry = services.submit_manual_entry(
            user=self.volunteer,
            started_at=timezone.now() - timedelta(hours=3),
            ended_at=timezone.now() - timedelta(hours=1),
            note="",
            passkey=None,
        )
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)

    def test_admin_can_still_reject_automatically_approved_hours(self):
        entry = _entry(self.volunteer, source=TimeEntry.Source.QR)
        response = self.admin_client().post(
            reverse("entry_reject", args=[entry.pk]), {"reason": "Was er niet"}, follow=True
        )
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.REJECTED)
        self.assertContains(response, "zijn afgewezen")
        self.assertContains(response, "Ze waren al goedgekeurd")
        event = AuditEvent.objects.get(action="entry.rejected", target_id=str(entry.pk))
        self.assertEqual(event.details["previous_status"], TimeEntry.Status.APPROVED)


class DoubleScanTests(_Base):
    def test_a_second_scan_within_a_minute_keeps_the_entry_running(self):
        with freeze_time("2026-10-27 08:00:00"):
            self.qr_clock(self.kiosk("Ingang links"))
        with freeze_time("2026-10-27 08:00:25"):
            response = self.qr_clock(self.kiosk("Ingang rechts"))
        entry = TimeEntry.objects.get(volunteer=self.volunteer)
        self.assertIsNone(entry.ended_at)
        self.assertEqual(entry.status, TimeEntry.Status.OPEN)
        self.assertContains(response, "blijft ingeklokt")
        event = AuditEvent.objects.get(action="clock.duplicate_ignored")
        self.assertEqual(event.target_id, str(entry.pk))
        self.assertEqual(event.action_label, "Dubbele scan genegeerd")
        self.assertFalse(TimeEntry.objects.filter(stored_duration_minutes=0, ended_at__isnull=False).exists())

    def test_after_a_minute_the_scan_clocks_out(self):
        kiosk = self.kiosk()
        with freeze_time("2026-10-27 08:00:00"):
            self.qr_clock(kiosk)
        with freeze_time("2026-10-27 08:02:00"):
            self.qr_clock(kiosk)
        entry = TimeEntry.objects.get(volunteer=self.volunteer)
        self.assertIsNotNone(entry.ended_at)


# --------------------------------------------------------------------------
# 2. Urenperiode = seizoen
# --------------------------------------------------------------------------


class SeasonTests(_Base):
    def test_season_totals_and_start(self):
        _entry(self.volunteer, hours=2)
        _entry(self.volunteer, hours=1, ago=timedelta(hours=5), status=TimeEntry.Status.PENDING)
        totals = season_totals(self.volunteer)
        self.assertEqual(totals["approved"], "2 u")
        self.assertEqual(totals["pending"], "1 u")
        self.assertEqual(totals["cycle"], 1)
        self.assertTrue(totals["current"])
        self.assertIsNotNone(totals["start_date"])
        self.assertTrue(totals["name"].startswith("Seizoen "))

    def test_start_and_my_hours_default_to_the_whole_season(self):
        _entry(self.volunteer, hours=3, ago=timedelta(days=45))
        _entry(self.volunteer, hours=1)
        start = self.client.get(reverse("dashboard"))
        self.assertEqual(start.context["volunteer_totals"]["approved"], "4 u")
        self.assertEqual(start.context["hours_period"], "seizoen")
        self.assertEqual(start.context["season"]["approved"], "4 u")
        hours = self.client.get(reverse("my_hours"))
        self.assertEqual(hours.context["hours_period_label"], hours.context["season"]["name"])
        month = self.client.get(reverse("my_hours"), {"periode": "month"})
        self.assertEqual(month.context["volunteer_totals"]["approved"], "1 u")

    def test_closing_the_season_keeps_earlier_hours_visible_read_only(self):
        old = _entry(self.volunteer, hours=2, note="vorig seizoen")
        response = self.admin_client().post(
            reverse("season_close"),
            {
                "actie": "afsluiten",
                "season_name": "Opbouw 2026",
                "next_season_name": "Seizoen 2027",
                "confirm": "on",
            },
            follow=True,
        )
        self.assertContains(response, "Het seizoen is afgesloten")
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.current_hours_cycle, 2)
        season = HoursSeason.objects.get(user=self.volunteer, cycle=1)
        self.assertEqual(season.name, "Opbouw 2026")
        self.assertEqual(PlatformSettings.current().season_name, "Seizoen 2027")

        current = self.client.get(reverse("my_hours"))
        self.assertNotContains(current, "vorig seizoen")
        self.assertEqual(len(current.context["seasons"]), 2)
        self.assertEqual(current.context["season"]["name"], "Seizoen 2027")

        previous = self.client.get(reverse("my_hours"), {"seizoen": 1})
        self.assertTrue(previous.context["season_readonly"])
        self.assertEqual([e.pk for e in previous.context["recent_entries"]], [old.pk])
        self.assertEqual(previous.context["volunteer_totals"]["approved"], "2 u")
        self.assertContains(previous, "Opbouw 2026")
        self.assertNotContains(previous, reverse("manual_entry_edit", args=[old.pk]))
        self.assertEqual(
            self.client.get(reverse("manual_entry_edit", args=[old.pk])).status_code, 404
        )

    def test_seasons_from_before_2_0_are_derived_from_the_entries(self):
        _entry(self.volunteer, hours=2)
        User.objects.filter(pk=self.volunteer.pk).update(current_hours_cycle=2)
        self.volunteer.refresh_from_db()
        seasons = seasons_for(self.volunteer)
        self.assertEqual([season.cycle for season in seasons], [2, 1])
        self.assertTrue(seasons[1].name.startswith("Seizoen "))

    def test_closing_is_blocked_while_hours_wait_for_review(self):
        _entry(self.volunteer, status=TimeEntry.Status.PENDING)
        client = self.admin_client()
        page = client.get(reverse("season_close"))
        self.assertFalse(page.context["summary"]["can_close"])
        self.assertEqual(page.context["summary"]["pending_entries"], 1)
        self.assertIn("Sanne Seizoen", page.context["summary"]["blocking_names"])
        response = client.post(
            reverse("season_close"),
            {"actie": "afsluiten", "season_name": "X", "confirm": "on"},
            follow=True,
        )
        self.assertContains(response, "niet gereset")
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.current_hours_cycle, 1)

    def test_closing_requires_the_confirmation(self):
        response = self.admin_client().post(
            reverse("season_close"), {"actie": "afsluiten", "season_name": "X"}
        )
        self.assertEqual(response.status_code, 400)
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.current_hours_cycle, 1)

    def test_checklist_shows_credits_not_handed_out_and_export(self):
        CreditsPage.objects.create(pk=1, enabled=True, content="<p>x</p>")
        tickets = CreditType.objects.create(
            key="testmunten", name="Munten", unit=CreditType.Unit.TOKEN,
            unit_singular="munt", unit_plural="munten",
        )
        CreditRule.objects.create(
            credit_type=tickets, name="Munt per uur", payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("1"),
        )
        _entry(self.volunteer, hours=3)
        summary = self.admin_client().get(reverse("season_close")).context["summary"]
        self.assertEqual(
            [step["key"] for step in summary["steps"]],
            ["uitklokken", "beoordelen", "tegoeden", "export"],
        )
        self.assertEqual(summary["credits_outstanding"][0]["total_label"], "3 munten")
        self.assertFalse(summary["export"]["exported_this_season"])
        self.assertTrue(summary["can_close"])

    def test_single_account_reset_also_records_the_season(self):
        _entry(self.volunteer)
        self.admin_client().post(reverse("account_hours_reset", args=[self.volunteer.pk]))
        self.assertTrue(HoursSeason.objects.filter(user=self.volunteer, cycle=1).exists())

    def test_season_settings_are_saved_and_logged(self):
        response = self.admin_client().post(
            reverse("season_close"),
            {
                "actie": "instellingen",
                "season_name": "Opbouw 2026",
                "season_ends_on": "2026-12-20",
                # auto_approve_proven niet aangevinkt: uit.
            },
            follow=True,
        )
        self.assertContains(response, "seizoensinstellingen zijn opgeslagen")
        platform = PlatformSettings.current()
        self.assertEqual(platform.season_name, "Opbouw 2026")
        self.assertFalse(platform.auto_approve_proven)
        self.assertTrue(AuditEvent.objects.filter(action="platform.season_updated").exists())


# --------------------------------------------------------------------------
# 3. Startscherm van de vrijwilliger
# --------------------------------------------------------------------------


class VolunteerStartTests(_Base):
    def shift(self, starts_in, hours=4):
        start = timezone.now() + starts_in
        return Shift.objects.create(
            volunteer=self.volunteer, location=self.spot, starts_at=start,
            ends_at=start + timedelta(hours=hours),
        )

    def test_upcoming_shifts_are_limited_to_five(self):
        for day in range(1, 8):
            self.shift(timedelta(days=day))
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(len(response.context["upcoming_shifts"]), 5)

    def test_scan_is_prominent_around_a_shift_or_when_clocked_in(self):
        self.assertFalse(self.client.get(reverse("dashboard")).context["scan_prominent"])
        tomorrow = self.shift(timedelta(days=1))
        self.assertFalse(self.client.get(reverse("dashboard")).context["scan_prominent"])
        tomorrow.delete()
        soon = self.shift(timedelta(minutes=30))
        self.assertTrue(self.client.get(reverse("dashboard")).context["scan_prominent"])
        soon.delete()
        self.shift(-timedelta(hours=2), hours=6)  # loopt nu
        self.assertTrue(self.client.get(reverse("dashboard")).context["scan_prominent"])
        Shift.objects.all().delete()
        TimeEntry.objects.create(
            volunteer=self.volunteer, started_at=timezone.now() - timedelta(hours=1),
            source=TimeEntry.Source.QR, status=TimeEntry.Status.OPEN,
        )
        self.assertTrue(self.client.get(reverse("dashboard")).context["scan_prominent"])

    def test_progress_towards_the_next_reward_without_money(self):
        CreditsPage.objects.create(pk=1, enabled=True, content="<p>x</p>")
        tickets = CreditType.objects.create(
            key="testtickets", name="Tickets", unit=CreditType.Unit.TICKET,
            unit_singular="ticket", unit_plural="tickets",
        )
        rule = CreditRule.objects.create(
            credit_type=tickets, name="Weekendticket", payout_kind=CreditRule.Payout.FIXED,
            amount=Decimal("1"),
        )
        CreditCondition.objects.create(
            rule=rule, kind=CreditCondition.Kind.MIN_HOURS_TOTAL, threshold_hours=Decimal("20")
        )
        money = CreditType.objects.create(
            key="testgeld", name="Vergoeding", unit=CreditType.Unit.MONEY, decimals=2,
            unit_singular="euro", unit_plural="euro", payable=True,
        )
        CreditRule.objects.create(
            credit_type=money, name="Uurloon", payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("5"),
        )
        _entry(self.volunteer, hours=8)
        progress = self.client.get(reverse("dashboard")).context["reward_progress"]
        self.assertTrue(progress["visible"])
        self.assertEqual(progress["next"]["label"], "Nog 12 u tot Weekendticket")
        self.assertEqual(progress["next"]["minutes_to_go"], 12 * 60)
        self.assertEqual(progress["next"]["reward_label"], "1 ticket")
        self.assertEqual(progress["next"]["progress_percent"], 40)
        self.assertNotIn("Vergoeding", [row["name"] for row in progress["earned"]])
        self.assertNotIn("€", str(reward_progress(self.volunteer)))

    def test_state_after_clocking_out_during_a_shift(self):
        kiosk = self.kiosk()
        with freeze_time("2026-10-27 08:00:00"):
            Shift.objects.create(
                volunteer=self.volunteer, location=self.spot,
                starts_at=timezone.now(), ends_at=timezone.now() + timedelta(hours=10),
            )
            self.qr_clock(kiosk)
        with freeze_time("2026-10-27 16:02:00"):
            self.qr_clock(kiosk)
            response = self.client.get(reverse("dashboard"))
            expected = f"Uitgeklokt om {format_time(timezone.now())}"
        self.assertEqual(response.context["clock_state"]["state"], "clocked_out")
        self.assertEqual(response.context["clock_state"]["text"], expected)
        self.assertContains(response, expected)
        self.assertNotContains(response, "Je bent nog niet ingeklokt")


# --------------------------------------------------------------------------
# 4. Beheeroverzicht "sinds je laatste bezoek"
# --------------------------------------------------------------------------


class AdminOverviewTests(_Base):
    def test_opening_the_overview_records_the_visit(self):
        client = self.admin_client()
        response = client.get(reverse("admin_dashboard"))
        self.assertTrue(response.context["overview"]["first_visit"])
        self.admin.refresh_from_db()
        self.assertIsNotNone(self.admin.admin_overview_seen_at)

    def test_new_since_last_visit(self):
        old = _entry(self.volunteer, status=TimeEntry.Status.PENDING, ago=timedelta(days=3))
        TimeEntry.objects.filter(pk=old.pk).update(updated_at=timezone.now() - timedelta(days=3))
        User.objects.filter(pk=self.admin.pk).update(
            admin_overview_seen_at=timezone.now() - timedelta(days=2)
        )
        _entry(self.volunteer, status=TimeEntry.Status.PENDING)
        user(username="nieuwkomer", full_name="Nina Nieuw", status=User.Status.PENDING)
        TimeEntry.objects.create(
            volunteer=self.volunteer, started_at=timezone.now() - timedelta(minutes=30),
            source=TimeEntry.Source.QR, status=TimeEntry.Status.OPEN,
        )
        build_day = BuildDay.objects.create(date=timezone.localdate() + timedelta(days=1))
        for name in ("een", "twee"):
            Availability.objects.create(
                volunteer=user(username=f"bouwer{name}", full_name=f"Bouwer {name}"),
                build_day=build_day, morning=True, lunch=name == "een",
            )
        overview = self.admin_client().get(reverse("admin_dashboard")).context["overview"]
        self.assertFalse(overview["first_visit"])
        self.assertEqual(overview["pending_review"]["count"], 2)
        self.assertEqual(overview["pending_review"]["new"], 1)
        self.assertEqual(overview["pending_activations"]["count"], 1)
        self.assertEqual(overview["pending_activations"]["new"], 1)
        self.assertIn("Nina Nieuw", overview["new_registrations"]["names"])
        self.assertEqual(overview["at_work"]["count"], 1)
        self.assertEqual(overview["at_work"]["people"][0]["name"], "Sanne Seizoen")
        self.assertEqual(overview["upcoming_totals"]["people"], 2)
        self.assertEqual(overview["upcoming"][0]["lunch"], 1)
        self.assertEqual(sum(day["people"] for day in overview["upcoming"]), 2)
        self.assertEqual(overview["season"]["active_volunteers"], 1)
        self.assertIn("signals", overview)
        self.assertTrue(overview["needs_attention"])

    def test_switching_panels_in_one_visit_keeps_the_new_counts(self):
        User.objects.filter(pk=self.admin.pk).update(
            admin_overview_seen_at=timezone.now() - timedelta(days=2)
        )
        _entry(self.volunteer, status=TimeEntry.Status.PENDING)
        client = self.admin_client()
        first = client.get(reverse("admin_dashboard")).context["overview"]
        # Het overzicht staat alleen op zijn eigen tabblad en wordt alleen
        # daar berekend; het bezoek loopt op de andere tabbladen wel door.
        other = client.get(f"{reverse('admin_dashboard')}?deel=werk")
        self.assertNotIn("overview", other.context)
        second = client.get(reverse("admin_dashboard")).context["overview"]
        self.assertEqual(first["pending_review"]["new"], 1)
        self.assertEqual(second["pending_review"]["new"], 1)

    def test_function_directly(self):
        previous = mark_seen(self.admin)
        self.assertIsNone(previous)
        overview = admin_overview(self.admin, since=None, include_signals=False)
        self.assertNotIn("signals", overview)
        self.assertEqual(overview["running_rounds"]["count"], 0)


# --------------------------------------------------------------------------
# 5. Bugs uit de functionele test
# --------------------------------------------------------------------------


class ReviewMessagesTests(_Base):
    def test_b5_rejecting_shows_a_message(self):
        entry = _entry(self.volunteer, status=TimeEntry.Status.PENDING)
        response = self.admin_client().post(
            reverse("entry_reject", args=[entry.pk]), {"reason": "Dubbel"}, follow=True
        )
        self.assertContains(response, "Sanne Seizoen")
        self.assertContains(response, "zijn afgewezen")

    def test_b6_completing_a_round_shows_a_message(self):
        controller = user(
            username="rondecontroleur", full_name="Ronde Controleur",
            is_controller=True, is_volunteer=False,
        )
        key = passkey(controller)
        client = Client()
        client.force_login(controller)
        mark_recent(client, key)
        round_obj = AttendanceRound.objects.create(
            controller=controller, location=self.spot, roster_frozen_at=timezone.now()
        )
        response = client.post(reverse("round_complete", args=[round_obj.pk]), follow=True)
        self.assertContains(response, "is afgerond")

    def test_b8_not_found_counts_only_open_cases(self):
        controller = user(username="b8controle", full_name="B8", is_controller=True)
        round_obj = AttendanceRound.objects.create(controller=controller, location=self.spot)
        handled = _entry(self.volunteer, status=TimeEntry.Status.APPROVED)
        open_case = _entry(self.volunteer, status=TimeEntry.Status.PENDING, ago=timedelta(hours=5))
        other = user(username="b8tweede", full_name="B8 Twee")
        for volunteer, entry in ((self.volunteer, handled), (other, open_case)):
            AttendanceObservation.objects.create(
                round=round_obj, volunteer=volunteer, entry=entry,
                outcome=AttendanceObservation.Outcome.NOT_FOUND,
            )
        response = self.admin_client().get(reverse("admin_dashboard"))
        self.assertEqual(response.context["missed_controls"], 1)
        self.assertEqual(response.context["overview"]["not_found"]["count"], 1)

    def test_review_rows_show_note_change_and_date_across_midnight(self):
        start = datetime(2026, 10, 27, 11, 2, tzinfo=UTC)
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer, started_at=start, ended_at=start + timedelta(hours=20),
            source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.PENDING,
            note="Nachtwacht bij het podium",
        )
        TimeEntryRevision.objects.create(
            entry=entry, changed_by=self.volunteer,
            old_values={"started_at": start.isoformat(), "ended_at": (start + timedelta(hours=8)).isoformat(),
                        "break_minutes": 0, "note": "", "status": "approved"},
            new_values={"started_at": start.isoformat(), "ended_at": (start + timedelta(hours=20)).isoformat(),
                        "break_minutes": 0, "note": "Nachtwacht bij het podium", "status": "pending"},
        )
        response = self.admin_client().get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        row = response.context["pending"][0]
        self.assertIn("27 okt", row.range_label)
        self.assertIn("28 okt", row.range_label)
        self.assertEqual(row.review_note, "Nachtwacht bij het podium")
        self.assertEqual(row.review_change["changed_by"], "Sanne Seizoen")
        self.assertIn("27 okt", row.review_change["before"]["range_label"])
        self.assertEqual(row.review_change["before"]["status_label"], "Goedgekeurd")
        self.assertContains(response, "28 okt")
        self.assertContains(response, "Nachtwacht bij het podium")


class AdminCorrectionChoiceTests(_Base):
    def post(self, entry, **data):
        local_start = timezone.localtime(entry.started_at)
        return self.admin_client().post(
            reverse("admin_entry_edit", args=[entry.pk]),
            {
                "started_at": (local_start - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M"),
                "ended_at": timezone.localtime(entry.ended_at).strftime("%Y-%m-%dT%H:%M"),
                "note": "",
                **data,
            },
        )

    def test_correct_and_keep_pending(self):
        entry = _entry(self.volunteer, status=TimeEntry.Status.PENDING, source=TimeEntry.Source.QR)
        self.post(entry, outcome="pending")
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertIn("door_beheer_aangepast", entry.risks)
        self.assertIsNone(entry.approved_by)

    def test_correct_and_reject_needs_a_reason(self):
        entry = _entry(self.volunteer, status=TimeEntry.Status.PENDING)
        response = self.post(entry, outcome="reject")
        self.assertContains(response, "Een reden is verplicht bij afwijzen")
        self.post(entry, outcome="reject", rejection_reason="Niet gewerkt")
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.REJECTED)
        self.assertEqual(entry.rejection_reason, "Niet gewerkt")

    def test_default_still_approves(self):
        entry = _entry(self.volunteer, status=TimeEntry.Status.PENDING)
        self.post(entry)
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.APPROVED)


class PayoutFormTests(TestCase):
    def test_b9_an_invalid_iban_gives_one_error(self):
        form = PayoutAccountForm(
            data={"holder_name": "Vera Vrijwilliger", "iban": "NL91ABNA0417164301", "confirmed": "on"}
        )
        self.assertFalse(form.is_valid())
        self.assertEqual(len(form.errors["iban"]), 1)
        self.assertIn("klopt niet", form.errors["iban"][0])


class AuditLabelTests(TestCase):
    """B10: elke actie die de code vastlegt, heeft een Nederlands label."""

    def _actions_in_code(self):
        root = Path(__file__).resolve().parents[1]
        literal, patterns = set(), set()
        for path in root.rglob("*.py"):
            if "tests" in path.parts:
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                candidates = []
                if name == "record_event" and node.args:
                    candidates.append(node.args[0])
                candidates += [kw.value for kw in node.keywords if kw.arg == "action"]
                for value in candidates:
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        if "." in value.value:
                            literal.add(value.value)
                    elif isinstance(value, ast.JoinedStr):
                        parts = [
                            re.escape(part.value) if isinstance(part, ast.Constant) else "[a-z_]+"
                            for part in value.values
                        ]
                        patterns.add("".join(parts))
        return literal, patterns

    def test_every_recorded_action_has_a_label(self):
        labels = AuditEvent.action_label_map
        literal, patterns = self._actions_in_code()
        self.assertGreater(len(literal), 50)
        missing = sorted(action for action in literal if action not in labels)
        self.assertEqual(missing, [], f"Acties zonder label: {missing}")
        for pattern in patterns:
            self.assertTrue(
                any(re.fullmatch(pattern, key) for key in labels),
                f"Geen label voor {pattern}",
            )

    def test_branding_update_has_a_dutch_label(self):
        event = AuditEvent(action="platform.branding_updated")
        self.assertEqual(event.action_label, "Logo en app-pictogram aangepast")


class ManualEntryTests(_Base):
    def post(self, hours, **extra):
        end = timezone.localtime(timezone.now() - timedelta(hours=1)).replace(second=0, microsecond=0)
        start = end - timedelta(hours=hours)
        return self.client.post(
            reverse("manual_entry"),
            {
                "started_at": start.strftime("%Y-%m-%dT%H:%M"),
                "ended_at": end.strftime("%Y-%m-%dT%H:%M"),
                "note": "",
                **extra,
            },
        )

    def test_b11_an_empty_break_uses_the_automatic_rule(self):
        PlatformSettings.objects.filter(pk=1).update(
            breaks_enabled=True, auto_break_after_hours=6, auto_break_minutes=30
        )
        self.post(8, break_minutes="")
        entry = TimeEntry.objects.get(volunteer=self.volunteer)
        self.assertEqual(entry.break_minutes, 30)
        self.assertEqual(entry.stored_duration_minutes, 7 * 60 + 30)

    def test_b11_an_explicit_zero_break_is_kept(self):
        PlatformSettings.objects.filter(pk=1).update(
            breaks_enabled=True, auto_break_after_hours=6, auto_break_minutes=30
        )
        self.post(8, break_minutes="0")
        self.assertEqual(TimeEntry.objects.get(volunteer=self.volunteer).break_minutes, 0)

    def test_a_very_long_entry_asks_for_confirmation_first(self):
        response = self.post(20)
        self.assertEqual(response.status_code, 200)
        self.assertIn("20 uur", response.context["form"].long_entry_warning)
        self.assertContains(response, "Ja, deze tijden kloppen")
        self.assertFalse(TimeEntry.objects.exists())
        response = self.post(20, confirm_long="on")
        self.assertRedirects(response, reverse("my_hours"))
        self.assertEqual(TimeEntry.objects.get().status, TimeEntry.Status.PENDING)

    def test_a_normal_entry_needs_no_confirmation(self):
        self.assertRedirects(self.post(6), reverse("my_hours"))

    def test_cancel_on_the_edit_form_goes_to_my_hours(self):
        entry = _entry(self.volunteer, status=TimeEntry.Status.PENDING)
        page = self.client.get(reverse("manual_entry_edit", args=[entry.pk]))
        self.assertContains(
            page, f'<a class="button text" href="{reverse("my_hours")}" data-dialog-close>Annuleren</a>', html=False
        )


class ExportFilterTests(_Base):
    def test_b12_dates_in_the_wrong_order_return_to_the_panel_with_filters(self):
        response = self.admin_client().get(
            reverse("export_selection"),
            {"date_from": "2026-10-10", "date_through": "2026-10-01", "file_type": "csv", "status": "approved"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.context["panel"], "downloaden")
        form = response.context["export_form"]
        self.assertIn("date_through", form.errors)
        self.assertContains(response, 'value="2026-10-10"', status_code=400)
        self.assertContains(response, "niet vóór de begindatum", status_code=400)


class StartPageTests(TestCase):
    def test_b13_a_controller_without_volunteer_role_lands_on_the_check(self):
        controller = user(
            username="alleencontrole", full_name="Alleen Controle",
            is_volunteer=False, is_controller=True,
        )
        self.client.force_login(controller)
        self.assertRedirects(self.client.get(reverse("my_hours")), reverse("round_start"))
        self.assertRedirects(self.client.get(reverse("dashboard")), reverse("round_start"))

    def test_an_admin_without_volunteer_role_keeps_start(self):
        admin = user(username="alleenbeheer", full_name="Alleen Beheer", is_volunteer=False, is_admin=True)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)
        self.assertRedirects(self.client.get(reverse("my_hours")), reverse("dashboard"))


class InvitationTests(_Base):
    def create(self, **data):
        return self.admin_client().post(
            reverse("invitation_create"),
            {"invite_type": "general", "label": "Opbouw", "max_uses": "10", "volunteer": "on", **data},
            follow=True,
        )

    def test_invitation_accept_text_says_the_account_is_active_immediately(self):
        raw = "uitnodiging-seizoen-test"
        Invitation.objects.create(
            token_hash=hash_token(raw), roles=["volunteer"], created_by=self.admin,
            expires_at=timezone.now() + timedelta(days=1),
        )
        anonymous = Client()
        page = anonymous.get(reverse("invitation_accept", args=[raw]))
        self.assertContains(page, "meteen actief")
        self.assertNotContains(page, "Na activatie")

    def test_general_link_defaults_to_120_days(self):
        self.create()
        invitation = Invitation.objects.get()
        days = (invitation.expires_at - timezone.now()).days
        self.assertIn(days, (119, 120))

    def test_general_link_defaults_to_the_end_of_the_season(self):
        end = timezone.localdate() + timedelta(days=60)
        PlatformSettings.objects.filter(pk=1).update(season_ends_on=end)
        self.create()
        self.assertEqual(timezone.localtime(Invitation.objects.get().expires_at).date(), end)

    def test_general_link_up_to_six_months(self):
        ok = (timezone.localdate() + timedelta(days=150)).isoformat()
        self.create(expires_on=ok)
        self.assertEqual(timezone.localtime(Invitation.objects.get().expires_at).date().isoformat(), ok)
        too_far = (timezone.localdate() + timedelta(days=240)).isoformat()
        response = self.create(expires_on=too_far)
        self.assertContains(response, "hoogstens zes maanden")
        self.assertEqual(Invitation.objects.count(), 1)

    def test_personal_link_48_hours_or_up_to_14_days(self):
        self.create(invite_type="single", label="")
        invitation = Invitation.objects.get()
        self.assertAlmostEqual(
            (invitation.expires_at - timezone.now()).total_seconds(), 48 * 3600, delta=120
        )
        self.create(invite_type="single", label="", expires_on=(timezone.localdate() + timedelta(days=10)).isoformat())
        self.assertEqual(Invitation.objects.count(), 2)
        response = self.create(
            invite_type="single", label="", expires_on=(timezone.localdate() + timedelta(days=20)).isoformat()
        )
        self.assertContains(response, "hoogstens veertien dagen")
        self.assertEqual(Invitation.objects.count(), 2)

    def test_admin_accounts_offers_the_expiry_dates(self):
        page = self.admin_client().get(reverse("admin_accounts"))
        self.assertIn("invite_general_default", page.context)
        self.assertContains(page, 'name="expires_on"')


class PasswordTextTests(TestCase):
    def test_password_help_uses_je(self):
        texts = " ".join(password_validation.password_validators_help_texts())
        self.assertNotIn("Uw ", texts)
        self.assertNotIn(" uw ", texts)
        self.assertIn("Je wachtwoord", texts)

    def test_reset_subject_is_informal(self):
        from django.template.loader import render_to_string

        from uren.auth_views import RateLimitedPasswordResetView

        self.assertEqual(
            RateLimitedPasswordResetView.subject_template_name,
            "registration/password_reset_subject.txt",
        )
        subject = render_to_string(
            "registration/password_reset_subject.txt", {"platform_name": "KOZ Crew"}
        )
        self.assertEqual(subject.strip(), "Nieuw wachtwoord voor KOZ Crew")


class PracticeConfirmationTests(_Base):
    def test_starting_practice_needs_confirmation(self):
        client = self.admin_client()
        response = client.post(reverse("practice_toggle"), {"action": "start"}, follow=True)
        self.assertContains(response, "voor iedereen geldt")
        self.assertFalse(PlatformSettings.current().practice_active)
        client.post(reverse("practice_toggle"), {"action": "start", "confirm": "1"})
        self.assertTrue(PlatformSettings.current().practice_active)

    def test_settings_page_says_platform_wide(self):
        page = self.admin_client().get(reverse("platform_settings_edit"))
        # Sinds 2.0 zegt de bevestigingsdialoog dat het voor iedereen geldt.
        self.assertContains(
            page,
            'data-confirm="Oefenmodus starten?&#10;Voor iedereen telt vanaf nu niets mee',
            html=False,
        )
        self.assertNotContains(page, "met een kleine groep")
        self.assertContains(page, 'name="confirm"')
