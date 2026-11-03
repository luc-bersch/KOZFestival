"""Regressietests bij de bevindingen uit de bug- en interface-audit.

Elke test hieronder faalde vóór de bijbehorende fix. Waar het kan lopen ze via
de echte views en services in plaats van via de ORM: precies dáár zat het
probleem bij de bulkgoedkeuring, die in de tests werkte op een toestand die de
applicatie zelf nooit maakt.
"""

from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from uren import services
from uren.models import (
    AttendanceObservation,
    AttendanceRound,
    AttendanceRoundParticipant,
    ClockMode,
    Kiosk,
    PlatformSettings,
    Shift,
    TimeEntry,
)
from uren.security import issue_qr_payload
from uren.views import PENDING_PANEL_LIMIT, RECENT_ENTRY_LIMIT, SHIFT_LIST_LIMIT

from .factories import location, mark_recent, passkey, user


def _no_passkey_required():
    """Noodstand: de tests hebben geen echte passkeyhardware."""
    PlatformSettings.objects.update_or_create(
        pk=1,
        defaults={
            "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
            "passkey_policy_reason": "testomgeving zonder passkeyhardware",
        },
    )


class ManualEntryBreakTests(TestCase):
    """De vastgelegde pauze mag niet verdwijnen bij het aanpassen.

    Het bewerkformulier vulde het pauzeveld niet voor, en het opslaan schreef
    onvoorwaardelijk ``0``. Wie alleen zijn opmerking bijwerkte zag zijn duur
    daardoor per bewerking met de hele pauze groeien.
    """

    def setUp(self):
        _no_passkey_required()
        PlatformSettings.objects.filter(pk=1).update(breaks_enabled=True)
        self.volunteer = user(username="pauzevrijwilliger")
        self.client.force_login(self.volunteer)
        start = timezone.now() - timedelta(hours=8)
        self.entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=start,
            ended_at=start + timedelta(hours=6),
            break_minutes=45,
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
            note="oorspronkelijk",
        )

    def _post(self, **overrides):
        payload = {
            "started_at": timezone.localtime(self.entry.started_at).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "ended_at": timezone.localtime(self.entry.ended_at).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "note": "alleen de opmerking aangepast",
        }
        payload.update(overrides)
        return self.client.post(
            reverse("manual_entry_edit", args=[self.entry.pk]), payload
        )

    def test_the_edit_form_prefills_the_recorded_break(self):
        response = self.client.get(
            reverse("manual_entry_edit", args=[self.entry.pk])
        )
        self.assertEqual(response.context["form"]["break_minutes"].value(), 45)

    def test_resubmitting_the_untouched_form_keeps_the_break(self):
        """Precies wat een browser doet: het formulier terugsturen zoals het
        werd gerenderd, met alleen de opmerking gewijzigd."""
        self.assertEqual(self.entry.duration_minutes, 315)
        page = self.client.get(reverse("manual_entry_edit", args=[self.entry.pk]))
        rendered = page.context["form"]
        self._post(break_minutes=rendered["break_minutes"].value())
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.break_minutes, 45)
        self.assertEqual(self.entry.duration_minutes, 315)

    def test_the_break_can_still_be_cleared_on_purpose(self):
        self._post(break_minutes=0)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.break_minutes, 0)
        self.assertEqual(self.entry.duration_minutes, 360)

    def test_turning_breaks_off_does_not_wipe_recorded_breaks(self):
        """Zonder pauzeveld doet het formulier geen uitspraak over de pauze."""
        PlatformSettings.objects.filter(pk=1).update(breaks_enabled=False)
        response = self.client.get(
            reverse("manual_entry_edit", args=[self.entry.pk])
        )
        self.assertNotIn("break_minutes", response.context["form"].fields)
        self._post()
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.break_minutes, 45)


class BulkApprovalReachabilityTests(TestCase):
    """De bulkgoedkeuring moet een categorie hebben die echt voorkomt.

    Alle zeven productiepaden naar ``PENDING`` zetten óf een risicomarkering óf
    ``source=manual``. Met alleen ``risks=[]`` als voorwaarde was de knop
    daardoor onbereikbaar. Deze tests rijden de echte flows.
    """

    def setUp(self):
        _no_passkey_required()
        self.spot = location("Bar")
        self.volunteer = user(username="bulkvrijwilliger")
        self.controller = user(
            username="bulkcontroleur",
            full_name="Cor Controleur",
            is_volunteer=False,
            is_controller=True,
        )
        self.admin = user(username="bulkbeheer", full_name="Bo Beheer", is_admin=True)
        self.admin_key = passkey(self.admin)
        self.volunteer_client = Client()
        self.volunteer_client.force_login(self.volunteer)
        self._kiosks = iter(
            [
                Kiosk.objects.create(
                    name=f"Tablet {index}",
                    location=self.spot,
                    clock_mode=ClockMode.TOGGLE,
                )
                for index in range(6)
            ]
        )

    def _qr_clock(self):
        """Eén echte klokactie: scan, bevestigscherm, versturen.

        Elk tijdvenster van twintig seconden mag per (kiosk, account) maar één
        keer worden gebruikt, dus elke actie krijgt een eigen kiosk.
        """
        token, _ = issue_qr_payload(next(self._kiosks))
        self.volunteer_client.get(f"{reverse('qr_scan')}?code={token}")
        page = self.volunteer_client.get(reverse("clock_confirm"))
        return self.volunteer_client.post(
            reverse("clock_action"),
            {
                "proof_id": str(page.context["proof"].pk),
                "idempotency_key": page.context["idempotency_key"],
            },
        )

    def _open_entry(self):
        return TimeEntry.objects.get(
            volunteer=self.volunteer, ended_at__isnull=True
        )

    def _controller_clocks_out(self, outcome=AttendanceObservation.Outcome.PRESENT):
        round_obj = AttendanceRound.objects.create(
            controller=self.controller,
            location=self.spot,
            roster_frozen_at=timezone.now(),
        )
        entry = self._open_entry()
        AttendanceRoundParticipant.objects.create(
            round=round_obj, volunteer=self.volunteer, entry=entry
        )
        services.record_observation(
            round_obj=round_obj,
            volunteer=self.volunteer,
            outcome=outcome,
            note="",
            clock_out=True,
        )
        entry.refresh_from_db()
        return entry

    def _admin_client(self):
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        return client

    def _clean_count(self):
        response = self._admin_client().get(
            f"{reverse('admin_dashboard')}?deel=beoordelen"
        )
        return response.context["clean_pending_count"]

    def test_a_controller_clockout_is_bulk_approvable(self):
        self._qr_clock()
        entry = self._controller_clocks_out()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertEqual(entry.risks, ["uitgeklokt_door_controleur"])
        self.assertEqual(self._clean_count(), 1)

        self._admin_client().post(reverse("entries_approve_clean"))
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.APPROVED)
        self.assertEqual(entry.approved_by_id, self.admin.pk)

    def test_a_missing_volunteer_is_never_bulk_approved(self):
        self._qr_clock()
        entry = self._controller_clocks_out(
            outcome=AttendanceObservation.Outcome.NOT_FOUND
        )
        self.assertIn("niet_aangetroffen", entry.risks)
        self.assertEqual(self._clean_count(), 0)

        self._admin_client().post(reverse("entries_approve_clean"))
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)

    def test_a_manual_clockout_is_never_bulk_approved(self):
        self._qr_clock()
        services.clock_manually(
            user=self.volunteer,
            passkey=None,
            expected_action="out",
            idempotency_key="handmatig-uit",
        )
        entry = TimeEntry.objects.filter(volunteer=self.volunteer).latest("pk")
        self.assertIn("handmatig_geklokt", entry.risks)
        self.assertEqual(self._clean_count(), 0)

    def test_an_auto_closed_entry_is_never_bulk_approved(self):
        """De eindtijd is starttijd plus AUTO_CLOSE_HOURS en dus verzonnen."""
        self._qr_clock()
        entry = self._open_entry()
        TimeEntry.objects.filter(pk=entry.pk).update(
            started_at=timezone.now() - timedelta(hours=48)
        )
        services.auto_close_stale_entries()
        entry.refresh_from_db()
        self.assertIn("automatisch_afgesloten", entry.risks)
        self.assertEqual(self._clean_count(), 0)

        self._admin_client().post(reverse("entries_approve_clean"))
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)

    def test_self_entered_hours_are_never_bulk_approved(self):
        start = timezone.now() - timedelta(hours=30)
        services.submit_manual_entry(
            user=self.volunteer,
            started_at=start,
            ended_at=start + timedelta(hours=2),
            note="voorbereiding",
            passkey=None,
        )
        self.assertEqual(self._clean_count(), 0)


class TruncatedListTests(TestCase):
    """Een afgekapte lijst hoort te zeggen dat hij is afgekapt."""

    def setUp(self):
        _no_passkey_required()
        self.admin = user(username="lijstbeheer", full_name="Lia Lijst", is_admin=True)
        self.client.force_login(self.admin)
        self.spot = location("Podium")

    def test_review_panel_reports_its_own_truncation(self):
        volunteer = user(username="veeluren")
        base = timezone.now() - timedelta(days=3)
        TimeEntry.objects.bulk_create(
            [
                TimeEntry(
                    volunteer=volunteer,
                    started_at=base + timedelta(minutes=index * 10),
                    ended_at=base + timedelta(minutes=index * 10 + 5),
                    source=TimeEntry.Source.MANUAL,
                    status=TimeEntry.Status.PENDING,
                )
                for index in range(PENDING_PANEL_LIMIT + 5)
            ]
        )
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        self.assertTrue(response.context["pending_truncated"])
        self.assertEqual(len(response.context["pending"]), PENDING_PANEL_LIMIT)
        self.assertContains(response, f"De {PENDING_PANEL_LIMIT} oudste van {PENDING_PANEL_LIMIT + 5}.")

    def test_the_oldest_pending_entries_are_shown_first(self):
        """Met nieuwste-eerst viel de langst wachtende buiten de afkapping."""
        volunteer = user(username="wachtend")
        oldest = TimeEntry.objects.create(
            volunteer=volunteer,
            started_at=timezone.now() - timedelta(days=30),
            ended_at=timezone.now() - timedelta(days=30, minutes=-60),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )
        for index in range(3):
            TimeEntry.objects.create(
                volunteer=volunteer,
                started_at=timezone.now() - timedelta(hours=index + 1),
                ended_at=timezone.now() - timedelta(minutes=index * 10 + 5),
                source=TimeEntry.Source.MANUAL,
                status=TimeEntry.Status.PENDING,
            )
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        self.assertEqual(list(response.context["pending"])[0].pk, oldest.pk)

    def test_a_short_review_list_reports_no_truncation(self):
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        self.assertFalse(response.context["pending_truncated"])

    def test_the_roster_reports_its_own_truncation(self):
        volunteer = user(username="roostervrijwilliger")
        base = timezone.now() + timedelta(days=1)
        Shift.objects.bulk_create(
            [
                Shift(
                    volunteer=volunteer,
                    location=self.spot,
                    starts_at=base + timedelta(hours=index * 2),
                    ends_at=base + timedelta(hours=index * 2 + 1),
                )
                for index in range(SHIFT_LIST_LIMIT + 3)
            ]
        )
        # Sinds 2.0 toont het rooster standaard één week; "Alles" is de lange lijst.
        response = self.client.get(reverse("admin_shifts"), {"week": "alles"})
        self.assertTrue(response.context["shifts_truncated"])
        self.assertEqual(len(response.context["shifts"]), SHIFT_LIST_LIMIT)
        self.assertContains(
            response, f"De eerste {SHIFT_LIST_LIMIT} van {SHIFT_LIST_LIMIT + 3} diensten. Filter om de rest te zien."
        )


class DashboardPeriodTests(TestCase):
    """Het periodefilter gold alleen voor de samenvatting, niet voor de lijst."""

    def setUp(self):
        _no_passkey_required()
        self.volunteer = user(username="periodevrijwilliger")
        self.client.force_login(self.volunteer)
        now = timezone.now()
        self.recent = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=now - timedelta(hours=3),
            ended_at=now - timedelta(hours=1),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )
        self.old = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=now - timedelta(days=400),
            ended_at=now - timedelta(days=400, minutes=-90),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )

    def _entry_ids(self, period):
        response = self.client.get(f"{reverse('dashboard')}?periode={period}")
        return [entry.pk for entry in response.context["recent_entries"]]

    def test_the_month_filter_also_applies_to_the_table(self):
        self.assertEqual(self._entry_ids("month"), [self.recent.pk])

    def test_everything_shows_the_full_history(self):
        self.assertEqual(
            sorted(self._entry_ids("all")), sorted([self.recent.pk, self.old.pk])
        )

    def test_more_than_eight_entries_stay_reachable(self):
        """De lijst stond hard op acht en kwam nooit aan "Meer tonen" toe."""
        now = timezone.now()
        for index in range(15):
            TimeEntry.objects.create(
                volunteer=self.volunteer,
                started_at=now - timedelta(hours=index + 5),
                ended_at=now - timedelta(hours=index + 5, minutes=-30),
                source=TimeEntry.Source.QR,
                status=TimeEntry.Status.APPROVED,
            )
        response = self.client.get(f"{reverse('dashboard')}?periode=all")
        self.assertEqual(len(response.context["recent_entries"]), 17)
        self.assertLessEqual(len(response.context["recent_entries"]), RECENT_ENTRY_LIMIT)


class DashboardQueryTests(TestCase):
    """Het dashboard berekende een beheerstatistiek die geen sjabloon las."""

    def test_no_unused_risk_statistic_is_computed(self):
        _no_passkey_required()
        admin = user(username="statbeheer", full_name="Sam Stat", is_admin=True)
        self.client.force_login(admin)
        response = self.client.get(reverse("dashboard"))
        self.assertNotIn("risks", response.context["admin_stats"])


class AuditFilterQueryTests(TestCase):
    """De actiegroepen kwamen uit een DISTINCT over de hele audittabel."""

    def test_action_groups_do_not_query_the_audit_table(self):
        from uren.forms import AuditFilterForm

        # Het bouwen van het formulier raakt de database niet meer: de groepen
        # zijn vast en de actorlijst is een luie queryset.
        with self.assertNumQueries(0):
            choices = AuditFilterForm().fields["action"].choices
        values = [value for value, _ in choices]
        self.assertEqual(values[0], "")
        for prefix in ("clock", "entry", "passkey", "security", "shift"):
            self.assertIn(prefix, values)

    def test_every_recorded_action_falls_into_a_group(self):
        """De vaste groepenlijst mag geen actie laten wegvallen.

        De lijst werd eerder uit de tabel afgeleid en klopte daardoor vanzelf.
        Nu hij vast is, moet een nieuw actievoorvoegsel deze test laten falen.
        """
        from uren.forms import AuditFilterForm
        from uren.models import AuditEvent

        groups = {prefix for prefix, _ in AuditFilterForm.ACTION_GROUPS}
        recorded = {
            action.split(".", 1)[0]
            for action in AuditEvent(action="").action_label_map
        }
        self.assertEqual(recorded - groups, set())


class UserPolicyFormQuerysetTests(TestCase):
    """Het actorfilter joinde de hele gebruikers- op de audittabel."""

    def test_only_actors_with_events_are_offered(self):
        from uren.forms import AuditFilterForm

        acting = user(username="actor", full_name="Ada Actor", is_admin=True)
        user(username="stil", full_name="Stil Persoon")
        client = Client()
        client.force_login(acting)  # levert authentication.login op

        actors = list(AuditFilterForm().fields["actor"].queryset)
        self.assertIn(acting, actors)
        self.assertEqual(len(actors), len({a.pk for a in actors}))
