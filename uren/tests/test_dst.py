"""Zomer- en wintertijd: duur is de werkelijk verstreken tijd (W-FB-01).

Een formulier levert tijdstippen in Europe/Amsterdam met één gedeeld
``ZoneInfo``-object. Python trekt die op wandkloktijd van elkaar af, dus
29 maart 2026 00:30–04:30 werd vier uur terwijl de klok om 02:00 naar 03:00
sprong. Die waarde kwam in ``stored_duration_minutes`` en liep door in
totalen, tegoeden en exports, terwijl het scherm na herladen (uit de database,
in UTC) "3 u" toonde.

Elke test hieronder dekt beide richtingen: maart (een uur minder) en oktober
(een uur meer), en de eerstvolgende overgang op 25 oktober 2026.
"""
import csv
import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib import import_module
from zoneinfo import ZoneInfo

from django.apps import apps as global_apps
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from uren import services
from uren.credits_engine import summarise
from uren.forms import ManualEntryForm, ShiftForm, SpecialDayForm
from uren.models import (
    AttendanceRound,
    CreditRule,
    CreditType,
    PlatformSettings,
    Shift,
    SpecialDay,
    TimeEntry,
)
from uren.timeutils import DST_GAP_MESSAGE, elapsed_minutes, to_utc
from uren.views import _round_remaining_entries

from .factories import location, user

AMS = ZoneInfo("Europe/Amsterdam")

# Begin, eind (lokale wandklok) en de werkelijk verstreken minuten.
MAART = ("2026-03-29T00:30", "2026-03-29T04:30", 180)
OKTOBER = ("2026-10-25T00:30", "2026-10-25T04:30", 300)
OKTOBER_2025 = ("2025-10-26T00:30", "2025-10-26T04:30", 300)
GEWOON = ("2026-08-20T00:30", "2026-08-20T04:30", 240)


def local(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M").replace(tzinfo=AMS)


def _no_passkey_required():
    PlatformSettings.objects.update_or_create(
        pk=1,
        defaults={
            "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
            "passkey_policy_reason": "testomgeving zonder passkeyhardware",
        },
    )


class HelperTests(TestCase):
    def test_same_zoneinfo_object_would_subtract_on_the_wall_clock(self):
        """De oorzaak, vastgelegd: zonder UTC klopt het verschil niet."""
        start, end = local(MAART[0]), local(MAART[1])
        self.assertEqual(end - start, timedelta(hours=4))
        self.assertEqual(elapsed_minutes(start, end), 180)

    def test_elapsed_minutes_in_both_directions(self):
        for begin, eind, minuten in (MAART, OKTOBER, OKTOBER_2025, GEWOON):
            with self.subTest(begin=begin):
                self.assertEqual(elapsed_minutes(local(begin), local(eind)), minuten)

    def test_to_utc_leaves_none_and_naive_alone(self):
        self.assertIsNone(to_utc(None))
        naive = datetime(2026, 10, 25, 2, 30)
        self.assertIs(to_utc(naive), naive)
        self.assertEqual(to_utc(local(OKTOBER[0])).tzinfo, UTC)


@freeze_time("2026-11-01 12:00:00+00:00")
class ManualEntryDurationTests(TestCase):
    def setUp(self):
        _no_passkey_required()
        self.volunteer = user(username="dst-vrijwilliger")

    def _form(self, begin, eind, **extra):
        data = {"started_at": begin, "ended_at": eind, "note": ""}
        data.update(extra)
        return ManualEntryForm(data, volunteer=self.volunteer)

    def test_the_form_hands_out_utc(self):
        form = self._form(*MAART[:2])
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["started_at"].tzinfo, UTC)
        self.assertEqual(
            form.cleaned_data["started_at"], datetime(2026, 3, 28, 23, 30, tzinfo=UTC)
        )

    def test_stored_duration_is_the_elapsed_time(self):
        for begin, eind, minuten in (MAART, OKTOBER, OKTOBER_2025, GEWOON):
            with self.subTest(begin=begin):
                TimeEntry.objects.filter(volunteer=self.volunteer).delete()
                form = self._form(begin, eind)
                self.assertTrue(form.is_valid(), form.errors)
                entry = services.submit_manual_entry(
                    user=self.volunteer,
                    started_at=form.cleaned_data["started_at"],
                    ended_at=form.cleaned_data["ended_at"],
                    note="",
                    passkey=None,
                )
                self.assertEqual(entry.stored_duration_minutes, minuten)
                entry.refresh_from_db()
                # Scherm (herladen, UTC) en geld (opgeslagen) zeggen hetzelfde.
                self.assertEqual(entry.duration_minutes, minuten)
                self.assertEqual(entry.stored_duration_minutes, minuten)

    def test_the_view_stores_the_elapsed_time(self):
        self.client.force_login(self.volunteer)
        response = self.client.post(
            reverse("manual_entry"),
            {"started_at": OKTOBER[0], "ended_at": OKTOBER[1], "note": "nacht"},
        )
        self.assertEqual(response.status_code, 302)
        entry = TimeEntry.objects.get(volunteer=self.volunteer)
        self.assertEqual(entry.stored_duration_minutes, 300)
        self.assertEqual(entry.duration_label, "5 u")

    def test_editing_across_the_change_recomputes(self):
        self.client.force_login(self.volunteer)
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=datetime(2026, 3, 28, 20, 0, tzinfo=UTC),
            ended_at=datetime(2026, 3, 28, 22, 0, tzinfo=UTC),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )
        self.client.post(
            reverse("manual_entry_edit", args=[entry.pk]),
            {"started_at": MAART[0], "ended_at": MAART[1], "note": ""},
        )
        entry.refresh_from_db()
        self.assertEqual(entry.stored_duration_minutes, 180)

    def test_a_break_cannot_exceed_the_elapsed_time(self):
        """Pauze-check en maximumduur rekenen ook op werkelijke tijd."""
        PlatformSettings.objects.filter(pk=1).update(breaks_enabled=True)
        form = self._form(*MAART[:2], break_minutes=200)
        self.assertFalse(form.is_valid())
        self.assertIn("break_minutes", form.errors)
        form = self._form(*MAART[:2], break_minutes=170)
        self.assertTrue(form.is_valid(), form.errors)

    def test_a_time_that_does_not_exist_is_refused(self):
        form = self._form("2026-03-29T02:30", "2026-03-29T05:00")
        self.assertFalse(form.is_valid())
        self.assertIn("started_at", form.errors)

    def test_an_ambiguous_time_is_refused_not_guessed(self):
        """02:30 op 25 oktober bestaat twee keer; raden zou een uur kunnen schelen."""
        form = self._form("2026-10-25T02:30", "2026-10-25T05:00")
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["started_at"], [DST_GAP_MESSAGE])


@freeze_time("2026-11-01 12:00:00+00:00")
class CreditsAcrossTheChangeTests(TestCase):
    """€ 5 per uur: maart 3 uur = € 15, oktober 5 uur = € 25."""

    def setUp(self):
        self.volunteer = user(username="dst-tegoed")
        self.money = CreditType.objects.get(key="uitbetaling")
        CreditRule.objects.create(
            credit_type=self.money,
            name="Uurtarief",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("5"),
            order=0,
        )

    def _approved(self, begin, eind):
        form = ManualEntryForm(
            {"started_at": begin, "ended_at": eind, "note": ""}, volunteer=self.volunteer
        )
        self.assertTrue(form.is_valid(), form.errors)
        return TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=form.cleaned_data["started_at"],
            ended_at=form.cleaned_data["ended_at"],
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )

    def test_march(self):
        self._approved(*MAART[:2])
        earned = summarise(self.volunteer).result_for("uitbetaling").earned
        self.assertEqual(earned, Decimal("15.00"))

    def test_october(self):
        self._approved(*OKTOBER[:2])
        earned = summarise(self.volunteer).result_for("uitbetaling").earned
        self.assertEqual(earned, Decimal("25.00"))

    def test_special_day_window_over_the_change(self):
        """Een venster 00:00–06:00 op 25 oktober duurt zes werkelijke uren."""
        form = SpecialDayForm(
            {
                "key": "wisselnacht",
                "name": "Wisselnacht",
                "starts_at": "2026-10-25T00:00",
                "ends_at": "2026-10-25T06:00",
                "description": "",
                "active": "on",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        day = form.save()
        entry = self._approved(*OKTOBER[:2])
        self.assertEqual(day.overlap_minutes(entry.started_at, entry.ended_at), 300)
        self.assertEqual(day.starts_at.tzinfo, UTC)

    def test_validity_window_over_the_change(self):
        """Een regel geldig t/m 24 oktober telt niets van de nacht erna mee."""
        CreditRule.objects.update(valid_through=datetime(2026, 10, 24).date())
        self._approved(*OKTOBER[:2])
        earned = summarise(self.volunteer).result_for("uitbetaling").earned
        self.assertEqual(earned, Decimal("0.00"))


@freeze_time("2026-11-01 12:00:00+00:00")
class ExportAcrossTheChangeTests(TestCase):
    def test_csv_shows_the_elapsed_minutes(self):
        admin = user(username="dst-beheer", is_admin=True, is_volunteer=False)
        volunteer = user(username="dst-export")
        form = ManualEntryForm(
            {"started_at": MAART[0], "ended_at": MAART[1], "note": ""}, volunteer=volunteer
        )
        self.assertTrue(form.is_valid(), form.errors)
        TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=form.cleaned_data["started_at"],
            ended_at=form.cleaned_data["ended_at"],
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        from uren.exports import HEADERS, export_queryset

        from django.test import RequestFactory

        request = RequestFactory().get("/beheer/export/")
        request.user = admin
        response = export_queryset(request, TimeEntry.objects.all(), "csv")
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(rows[0], HEADERS)
        row = dict(zip(rows[0], rows[1]))
        self.assertEqual(row[HEADERS[3]], "29-03-2026 00:30")
        self.assertEqual(row[HEADERS[4]], "29-03-2026 04:30")
        self.assertEqual(row[HEADERS[5]], "180")
        self.assertEqual(row[HEADERS[7]], "180")


class ShiftAcrossTheChangeTests(TestCase):
    def setUp(self):
        self.volunteer = user(username="dst-rooster")
        self.place = location("Bar")

    def _shift(self, begin, eind):
        form = ShiftForm(
            {
                "volunteer": self.volunteer.pk,
                "location": self.place.pk,
                "starts_at": begin,
                "ends_at": eind,
                "note": "",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        return form.save()

    def test_night_shift_in_october_is_nine_hours(self):
        shift = self._shift("2026-10-24T22:00", "2026-10-25T06:00")
        self.assertEqual(shift.duration_minutes, 9 * 60)
        self.assertEqual(shift.duration_label, "9 u")

    def test_night_shift_in_march_is_seven_hours(self):
        shift = self._shift("2026-03-28T22:00", "2026-03-29T06:00")
        self.assertEqual(shift.duration_minutes, 7 * 60)
        shift.refresh_from_db()
        self.assertEqual(shift.duration_minutes, 7 * 60)

    def test_the_shift_maximum_counts_real_hours(self):
        """Een dienst van 12 kloktijd-uren in oktober duurt er 13."""
        from django.test import override_settings

        with override_settings(SHIFT_MAX_HOURS=12):
            form = ShiftForm(
                {
                    "volunteer": self.volunteer.pk,
                    "location": self.place.pk,
                    "starts_at": "2026-10-24T20:00",
                    "ends_at": "2026-10-25T08:00",
                    "note": "",
                }
            )
            self.assertFalse(form.is_valid())
            self.assertIn("ends_at", form.errors)


class ClockedEntriesAcrossTheChangeTests(TestCase):
    """Geklokte registraties, de automatische afsluiting en de presentieronde."""

    def setUp(self):
        self.volunteer = user(username="dst-klok")
        self.place = location("Ingang")

    def test_auto_close_after_sixteen_real_hours(self):
        # 24 oktober 18:00 zomertijd (16:00 UTC). Zestien werkelijke uren
        # later is het 25 oktober 09:00 wintertijd, niet 10:00 op de wandklok;
        # de duur is precies 960 minuten.
        started = datetime(2026, 10, 24, 16, 0, tzinfo=UTC)
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=started,
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
            start_location=self.place,
        )
        services.auto_close_stale_entries(now=started + timedelta(hours=17))
        entry.refresh_from_db()
        self.assertEqual(entry.stored_duration_minutes, 960)
        self.assertEqual(timezone.localtime(entry.ended_at).strftime("%H:%M"), "09:00")

    def test_a_round_in_the_repeated_hour_sees_who_clocked_in_before_it(self):
        controller = user(username="dst-controle", is_controller=True)
        # Ingeklokt om 01:30 zomertijd (23:30 UTC op de 24e).
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=datetime(2026, 10, 24, 23, 30, tzinfo=UTC),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
            start_location=self.place,
        )
        # Ronde om 02:30 wintertijd (01:30 UTC): twee werkelijke uren later.
        with freeze_time("2026-10-25 01:30:00+00:00"):
            round_obj = AttendanceRound.objects.create(
                controller=controller, location=self.place
            )
            self.assertIn(entry, list(_round_remaining_entries(round_obj)))
            self.assertEqual(entry.duration_minutes, 120)
            obs = services.record_observation(
                round_obj=round_obj,
                volunteer=self.volunteer,
                outcome="present",
                note="",
            )
            self.assertIsNotNone(obs)


class MigrationRecomputeTests(TestCase):
    def test_wrong_stored_durations_are_recomputed(self):
        volunteer = user(username="dst-migratie")
        entry = TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=datetime(2026, 3, 28, 23, 30, tzinfo=UTC),
            ended_at=datetime(2026, 3, 29, 2, 30, tzinfo=UTC),
            break_minutes=15,
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        untouched = TimeEntry.objects.create(
            volunteer=user(username="dst-migratie-2"),
            started_at=datetime(2026, 8, 1, 8, 0, tzinfo=UTC),
            ended_at=datetime(2026, 8, 1, 10, 0, tzinfo=UTC),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        # Wat 1.11 opsloeg: vier uur op de wandklok min de pauze.
        TimeEntry.objects.filter(pk=entry.pk).update(stored_duration_minutes=225)
        migration = import_module("uren.migrations.0052_recompute_dst_durations")
        migration.recompute(global_apps, None)
        entry.refresh_from_db()
        untouched.refresh_from_db()
        self.assertEqual(entry.stored_duration_minutes, 165)
        self.assertEqual(untouched.stored_duration_minutes, 120)
