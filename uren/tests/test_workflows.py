from datetime import timedelta
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from freezegun import freeze_time
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from uren.models import (
    AttendanceObservation,
    AttendanceRound,
    AuditEvent,
    CreditsPage,
    TimeEntry,
    TimeEntryRevision,
)
from uren.services import auto_close_stale_entries, record_observation, submit_manual_entry
from .factories import location, mark_recent, passkey, user


class ManualAndApprovalTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.key = passkey(self.volunteer)
        self.admin = user(
            username="admin",
            full_name="Ada Admin",
            is_volunteer=False,
            is_admin=True,
        )
        self.admin_key = passkey(self.admin)

    def test_manual_entry_is_always_pending_and_revision_preserves_values(self):
        start = timezone.now() - timedelta(hours=3)
        entry = submit_manual_entry(
            user=self.volunteer,
            started_at=start,
            ended_at=start + timedelta(hours=2),
            note="Opbouw",
            passkey=self.key,
        )
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        entry.status = TimeEntry.Status.APPROVED
        entry.save()
        submit_manual_entry(
            user=self.volunteer,
            started_at=start,
            ended_at=start + timedelta(hours=2, minutes=30),
            note="Opbouw gecorrigeerd",
            passkey=self.key,
            entry=entry,
        )
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        revision = TimeEntryRevision.objects.get()
        self.assertEqual(revision.old_values["note"], "Opbouw")
        self.assertEqual(revision.new_values["note"], "Opbouw gecorrigeerd")

    def test_manual_view_consumes_purpose_bound_confirmation(self):
        client = Client()
        client.force_login(self.volunteer)
        mark_recent(client, self.key, purpose="manual:new")
        start = timezone.localtime(timezone.now() - timedelta(hours=2)).strftime(
            "%Y-%m-%dT%H:%M"
        )
        end = timezone.localtime(timezone.now() - timedelta(hours=1)).strftime(
            "%Y-%m-%dT%H:%M"
        )
        response = client.post(
            reverse("manual_entry"),
            {"started_at": start, "ended_at": end, "note": "Kassa"},
        )
        self.assertRedirects(response, reverse("my_hours"))
        self.assertEqual(
            TimeEntry.objects.get(volunteer=self.volunteer).status,
            TimeEntry.Status.PENDING,
        )
        self.assertNotIn("passkey_id", client.session)

    def test_admin_manual_hours_go_to_review_like_everyone_elses(self):
        # FB-002 (audit 2026-10-08): eerder keurde een beheerder zijn eigen
        # handmatige uren direct goed. Functiescheiding gaat voor gemak.
        start = timezone.now() - timedelta(hours=2)
        entry = submit_manual_entry(
            user=self.admin,
            started_at=start,
            ended_at=start + timedelta(hours=1),
            note="Beheerwerk",
            passkey=self.admin_key,
        )
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertIsNone(entry.approved_by)
        self.assertIsNone(entry.approved_at)

        submit_manual_entry(
            user=self.admin,
            started_at=start,
            ended_at=start + timedelta(hours=1, minutes=15),
            note="Beheerwerk bijgewerkt",
            passkey=self.admin_key,
            entry=entry,
        )
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertIsNone(entry.approved_by)
        self.assertEqual(TimeEntryRevision.objects.filter(entry=entry).count(), 1)

    def test_admin_can_publish_text_only_credits_page(self):
        client = Client()
        client.force_login(self.volunteer)
        self.assertEqual(client.get(reverse("credits")).status_code, 404)
        self.assertNotContains(client.get(reverse("dashboard")), "Tegoeden")

        admin_client = Client()
        admin_client.force_login(self.admin)
        mark_recent(admin_client, self.admin_key)
        response = admin_client.post(
            reverse("credits_edit"),
            {
                "enabled": "on",
                "display_rounding": CreditsPage.DisplayRounding.DECIMAL,
                "calculation_rounding": CreditsPage.CalculationRounding.EXACT,
                "content": "Consumptietegoed\n\n<script>niet uitvoeren</script>",
            },
        )
        self.assertRedirects(response, reverse("credits_edit"))
        page = CreditsPage.objects.get(pk=1)
        self.assertTrue(page.enabled)
        self.assertEqual(page.updated_by, self.admin)

        visible = client.get(reverse("credits"))
        self.assertContains(visible, "Consumptietegoed")
        self.assertNotContains(visible, "<script>", html=False)
        self.assertContains(visible, "&lt;script&gt;", html=False)
        self.assertContains(client.get(reverse("dashboard")), "Tegoeden")

        start = timezone.now() - timedelta(hours=3)
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=start,
            ended_at=start + timedelta(hours=2, minutes=30),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.APPROVED,
        )
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=start,
            ended_at=start + timedelta(hours=4),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )
        page.content = (
            "Je hebt %AANTAL_UREN_GOEDGEKEURD uren gewerkt en "
            "%10*AANTAL_UREN_GOEDGEKEURD munten verdiend. "
            "Twee uur heb je %MINIMAAL_2_UREN_GEHAALD gehaald, "
            "Vijf uur heb je %MINIMAAL_5_UREN_GEHAALD gehaald, "
            "vijftien uur %MINIMAAL_15_UREN_GEHAALD."
        )
        page.save()
        personalized = client.get(reverse("credits"))
        self.assertContains(personalized, "Je hebt 2,5 uren gewerkt")
        self.assertContains(personalized, "25 munten verdiend")
        self.assertContains(personalized, "Twee uur heb je wel gehaald")
        self.assertContains(personalized, "Vijf uur heb je niet gehaald")
        self.assertContains(personalized, "vijftien uur niet")
        self.assertNotContains(personalized, "6,5")

        page.calculation_rounding = CreditsPage.CalculationRounding.DOWN
        page.save()
        rounded_down = client.get(reverse("credits"))
        self.assertContains(rounded_down, "Je hebt 2,5 uren gewerkt")
        self.assertContains(rounded_down, "20 munten verdiend")
        self.assertContains(rounded_down, "Vijf uur heb je niet gehaald")

        page.calculation_rounding = CreditsPage.CalculationRounding.UP
        page.save()
        rounded_up = client.get(reverse("credits"))
        self.assertContains(rounded_up, "Je hebt 2,5 uren gewerkt")
        self.assertContains(rounded_up, "30 munten verdiend")
        self.assertContains(rounded_up, "Vijf uur heb je niet gehaald")

        page.calculation_rounding = CreditsPage.CalculationRounding.EXACT
        page.display_rounding = CreditsPage.DisplayRounding.DOWN
        page.save()
        display_down = client.get(reverse("credits"))
        self.assertContains(display_down, "Je hebt 2 uren gewerkt")
        self.assertContains(display_down, "25 munten verdiend")
        self.assertContains(display_down, "Twee uur heb je wel gehaald")

        page.display_rounding = CreditsPage.DisplayRounding.UP
        page.save()
        display_up = client.get(reverse("credits"))
        self.assertContains(display_up, "Je hebt 3 uren gewerkt")
        self.assertContains(display_up, "25 munten verdiend")
        self.assertContains(display_up, "Vijf uur heb je niet gehaald")

    # Mid-month: entries from one and two days ago must fall in "this month"
    # whatever day the suite runs on.
    @freeze_time("2026-07-15 12:00:00 UTC")
    def test_volunteer_dashboard_shows_filtered_hour_totals(self):
        now = timezone.now()
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=now - timedelta(days=1, hours=2),
            ended_at=now - timedelta(days=1),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.APPROVED,
        )
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=now - timedelta(days=2, hours=1),
            ended_at=now - timedelta(days=2),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=now - timedelta(days=400, hours=4),
            ended_at=now - timedelta(days=400),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
        )
        client = Client()
        client.force_login(self.volunteer)
        # Standaard het hele seizoen (2.0); "Deze maand" is een keuze.
        season = client.get(reverse("my_hours"))
        self.assertContains(season, "Registraties")
        self.assertEqual(season.context["volunteer_totals"]["registered"], "7 u")
        # Sinds 2.0 staan goedgekeurd en wacht-op-beoordeling apart in beeld.
        approved = '<span class="stat-value">{} <span class="unit">u</span></span><span class="stat-label">goedgekeurd</span>'
        pending = '<span class="stat-value">{} <span class="unit">u</span></span><span class="stat-label">wacht op beoordeling</span>'
        current_month = client.get(reverse("my_hours"), {"periode": "month"})
        self.assertContains(current_month, "Registraties")
        self.assertEqual(current_month.context["volunteer_totals"]["registered"], "3 u")
        self.assertContains(current_month, approved.format(2), html=False)
        self.assertContains(current_month, pending.format(1), html=False)
        all_time = client.get(
            reverse("my_hours"),
            {"periode": "all"},
            HTTP_X_LIVE_REGION="true",
        )
        self.assertEqual(all_time.context["volunteer_totals"]["registered"], "7 u")
        self.assertContains(all_time, approved.format(6), html=False)
        self.assertContains(all_time, pending.format(1), html=False)
        self.assertContains(all_time, 'data-live-url="/mijn-uren/?periode=all"', html=False)

    def test_rejection_requires_reason(self):
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=2),
            ended_at=timezone.now(),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
        )
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        response = client.post(reverse("entry_reject", args=[entry.pk]), {"reason": ""})
        self.assertRedirects(response, f"{reverse('admin_dashboard')}?deel=beoordelen")
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        response = client.post(reverse("entry_reject", args=[entry.pk]), {"reason": "Niet op locatie"})
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.REJECTED)
        self.assertEqual(entry.rejection_reason, "Niet op locatie")

    def test_admin_correction_is_immediately_approved_and_revisioned(self):
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=3),
            ended_at=timezone.now() - timedelta(hours=1),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.PENDING,
            note="Oud",
        )
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        start = timezone.localtime(timezone.now() - timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M")
        end = timezone.localtime(timezone.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
        response = client.post(
            reverse("admin_entry_edit", args=[entry.pk]),
            {"started_at": start, "ended_at": end, "note": "Gecontroleerd"},
        )
        self.assertRedirects(response, f"{reverse('admin_dashboard')}?deel=beoordelen")
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.APPROVED)
        self.assertEqual(entry.approved_by, self.admin)
        self.assertEqual(entry.revisions.get().old_values["note"], "Oud")

    def test_only_finished_pending_entries_can_be_approved_or_rejected(self):
        approved = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=2),
            ended_at=timezone.now() - timedelta(hours=1),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        running = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(minutes=30),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
        )
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        self.assertEqual(
            client.post(reverse("entry_approve", args=[approved.pk])).status_code,
            404,
        )
        self.assertEqual(
            client.post(
                reverse("entry_reject", args=[running.pk]),
                {"reason": "Mag niet"},
            ).status_code,
            404,
        )
        # Sinds 2.0 keuren bewezen uren vanzelf goed; afwijzen moet daarna
        # nog kunnen.
        self.assertEqual(
            client.post(
                reverse("entry_reject", args=[approved.pk]),
                {"reason": "Toch niet"},
            ).status_code,
            302,
        )
        approved.refresh_from_db()
        self.assertEqual(approved.status, TimeEntry.Status.REJECTED)


class AttendanceAndWorkerTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.controller = user(
            username="controleur",
            full_name="Conny Controle",
            is_volunteer=False,
            is_controller=True,
        )
        self.controller_key = passkey(self.controller)
        self.location = location()
        self.entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=1),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.OPEN,
            start_location=self.location,
        )
        self.round = AttendanceRound.objects.create(
            controller=self.controller, location=self.location
        )

    def test_not_found_marks_risk_but_does_not_stop_timer(self):
        observation = record_observation(
            round_obj=self.round,
            volunteer=self.volunteer,
            outcome=AttendanceObservation.Outcome.NOT_FOUND,
            note="Na twee keer zoeken",
        )
        self.entry.refresh_from_db()
        self.assertIsNone(self.entry.ended_at)
        self.assertIn("niet_aangetroffen", self.entry.risks)
        with self.assertRaises(ValidationError):
            observation.save()

    def test_controller_can_explicitly_clock_out_to_pending(self):
        record_observation(
            round_obj=self.round,
            volunteer=self.volunteer,
            outcome=AttendanceObservation.Outcome.NOT_FOUND,
            note="",
            clock_out=True,
        )
        self.entry.refresh_from_db()
        self.assertIsNotNone(self.entry.ended_at)
        self.assertEqual(self.entry.status, TimeEntry.Status.PENDING)
        self.assertIn("uitgeklokt_door_controleur", self.entry.risks)

    def test_admin_controller_can_clock_out_present_person_directly(self):
        self.controller.is_admin = True
        self.controller.save(update_fields=("is_admin",))
        record_observation(
            round_obj=self.round,
            volunteer=self.volunteer,
            outcome=AttendanceObservation.Outcome.PRESENT,
            note="Aanwezig bij uitgang",
            clock_out=True,
        )
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, TimeEntry.Status.APPROVED)
        self.assertEqual(self.entry.approved_by, self.controller)
        self.assertIsNotNone(self.entry.approved_at)

    def test_admin_controller_does_not_bypass_a_not_found_risk(self):
        self.controller.is_admin = True
        self.controller.save(update_fields=("is_admin",))
        record_observation(
            round_obj=self.round,
            volunteer=self.volunteer,
            outcome=AttendanceObservation.Outcome.NOT_FOUND,
            note="Niet gezien",
            clock_out=True,
        )
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, TimeEntry.Status.PENDING)
        self.assertIsNone(self.entry.approved_by)

    def test_auto_close_marks_risk_and_pending(self):
        self.entry.started_at = timezone.now() - timedelta(hours=17)
        self.entry.save()
        self.assertEqual(auto_close_stale_entries(), 1)
        self.entry.refresh_from_db()
        self.assertTrue(self.entry.auto_closed)
        self.assertEqual(self.entry.status, TimeEntry.Status.PENDING)
        self.assertIn("automatisch_afgesloten", self.entry.risks)

    def test_one_tap_observation_stays_visible_and_is_listed_after_refresh(self):
        client = Client()
        client.force_login(self.controller)
        mark_recent(client, self.controller_key)
        initial_page = client.get(reverse("round_detail", args=[self.round.pk]))
        self.assertContains(
            initial_page,
            'name="outcome" value="present"',
            html=False,
        )
        self.assertNotContains(initial_page, ">Opslaan</button>", html=False)
        response = client.post(
            reverse("observe", args=[self.round.pk, self.volunteer.pk]),
            {"outcome": AttendanceObservation.Outcome.PRESENT},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.volunteer.get_full_name())
        # Sinds 2.0: de rij krijgt het label "Aanwezig" en de tijd van vastleggen.
        from uren.timeutils import format_time

        observation = AttendanceObservation.objects.get(round=self.round, volunteer=self.volunteer)
        self.assertContains(response, f'<li id="vrijwilliger-{self.volunteer.pk}"', html=False)
        self.assertContains(response, '<span class="tag success">Aanwezig</span>', html=False)
        self.assertContains(
            response,
            f'<span class="item-sub">{format_time(observation.checked_at)}',
            html=False,
        )
        self.assertEqual(
            AttendanceObservation.objects.filter(
                round=self.round,
                volunteer=self.volunteer,
            ).count(),
            1,
        )

        page = client.get(reverse("round_detail", args=[self.round.pk]))
        self.assertContains(page, 'Gecontroleerd <span class="count">1</span>', html=False)
        self.assertContains(page, self.volunteer.get_full_name())

    def test_round_live_region_returns_current_results(self):
        record_observation(
            round_obj=self.round,
            volunteer=self.volunteer,
            outcome=AttendanceObservation.Outcome.PRESENT,
            note="Gezien bij de ingang",
        )
        client = Client()
        client.force_login(self.controller)
        response = client.get(
            reverse("round_detail", args=[self.round.pk]),
            HTTP_X_LIVE_REGION="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="round-live"', html=False)
        self.assertContains(response, "Gezien bij de ingang")
        self.assertNotContains(response, "<!doctype html>", html=False)

    def test_observation_for_another_location_is_rejected_cleanly(self):
        other_location = location("Andere werkplek")
        other_volunteer = user(username="elders", full_name="Els Elders")
        TimeEntry.objects.create(
            volunteer=other_volunteer,
            started_at=timezone.now() - timedelta(minutes=20),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.OPEN,
            start_location=other_location,
        )
        client = Client()
        client.force_login(self.controller)
        mark_recent(client, self.controller_key)
        response = client.post(
            reverse("observe", args=[self.round.pk, other_volunteer.pk]),
            {"outcome": AttendanceObservation.Outcome.PRESENT},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 422)
        self.assertContains(
            response,
            "niet meer actief op deze werkplek",
            status_code=422,
        )

    def test_duplicate_observation_and_early_round_completion_are_rejected(self):
        second = user(username="tweede", full_name="Tessa Tweede")
        TimeEntry.objects.create(
            volunteer=second,
            started_at=timezone.now() - timedelta(minutes=30),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
            start_location=self.location,
        )
        client = Client()
        client.force_login(self.controller)
        mark_recent(client, self.controller_key)
        data = {"outcome": AttendanceObservation.Outcome.PRESENT}
        self.assertEqual(
            client.post(
                reverse("observe", args=[self.round.pk, self.volunteer.pk]),
                data,
            ).status_code,
            302,
        )
        duplicate = client.post(
            reverse("observe", args=[self.round.pk, self.volunteer.pk]),
            data,
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(duplicate.status_code, 422)
        early = client.post(reverse("round_complete", args=[self.round.pk]))
        self.assertRedirects(
            early,
            reverse("round_detail", args=[self.round.pk]),
        )
        self.round.refresh_from_db()
        self.assertIsNone(self.round.completed_at)
        client.post(
            reverse("observe", args=[self.round.pk, second.pk]),
            {"outcome": AttendanceObservation.Outcome.NOT_CHECKED},
        )
        client.post(reverse("round_complete", args=[self.round.pk]))
        self.round.refresh_from_db()
        self.assertIsNotNone(self.round.completed_at)

    def test_open_round_can_be_resumed_and_cancelled(self):
        client = Client()
        client.force_login(self.controller)
        mark_recent(client, self.controller_key)
        # Een controleur zonder vrijwilligersrol begint op de check (B13).
        dashboard = client.get(reverse("dashboard"))
        self.assertRedirects(dashboard, reverse("round_start"))
        overview = client.get(reverse("round_start"))
        self.assertContains(overview, '<h2>Bezig <span class="count">1</span></h2>', html=False)
        self.assertContains(
            overview,
            reverse("round_detail", args=[self.round.pk]),
        )
        response = client.post(reverse("round_cancel", args=[self.round.pk]))
        self.assertRedirects(response, reverse("round_start"))
        self.round.refresh_from_db()
        self.assertIsNotNone(self.round.cancelled_at)
        self.assertIsNotNone(self.round.completed_at)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="attendance.round_cancelled",
                target_id=str(self.round.pk),
            ).exists()
        )

    def test_admin_can_cancel_a_stuck_round_from_management_overview(self):
        admin = user(
            username="rondebeheer",
            full_name="Ronde Beheer",
            is_volunteer=False,
            is_admin=True,
        )
        admin_key = passkey(admin)
        client = Client()
        client.force_login(admin)
        mark_recent(client, admin_key)
        page = client.get(f"{reverse('admin_dashboard')}?deel=rondes")
        self.assertContains(page, self.location.name)
        self.assertContains(
            page,
            reverse("round_cancel", args=[self.round.pk]),
        )
        self.assertRedirects(
            client.post(reverse("round_cancel", args=[self.round.pk])),
            reverse("admin_dashboard"),
        )
        self.round.refresh_from_db()
        self.assertIsNotNone(self.round.cancelled_at)

    def test_dual_role_user_sees_own_open_round_only_under_attendance(self):
        operator = user(
            username="dubbelrol",
            full_name="Dani Dubbelrol",
            is_volunteer=False,
            is_controller=True,
            is_admin=True,
        )
        operator_key = passkey(operator)
        own_round = AttendanceRound.objects.create(
            controller=operator,
            location=self.location,
        )
        client = Client()
        client.force_login(operator)
        mark_recent(client, operator_key)

        management = client.get(reverse("admin_dashboard"))
        self.assertNotContains(
            management,
            reverse("round_detail", args=[own_round.pk]),
        )
        attendance = client.get(reverse("round_start"))
        self.assertContains(attendance, '<h2>Bezig <span class="count">1</span></h2>', html=False)
        self.assertContains(
            attendance,
            reverse("round_detail", args=[own_round.pk]),
        )


class ExportAndAuditTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="exportadmin",
            full_name="Evert Export",
            is_volunteer=False,
            is_admin=True,
        )
        self.key = passkey(self.admin)
        self.volunteer = user(username="exportvrijwilliger")
        self.export_location = location("Exporthal")
        self.entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=2),
            ended_at=timezone.now(),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
            start_location=self.export_location,
        )
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def test_csv_and_excel_exports(self):
        csv_response = self.client.get(f"{reverse('export_selection')}?file_type=csv&hours_cycle=all")
        self.assertEqual(csv_response.status_code, 200)
        self.assertIn("Vera Vrijwilliger", csv_response.content.decode())
        xlsx_response = self.client.get(f"{reverse('export_selection')}?file_type=xlsx&hours_cycle=all")
        workbook = load_workbook(filename=__import__("io").BytesIO(xlsx_response.content))
        self.assertEqual(workbook.sheetnames, ["Detail", "Totalen"])
        self.assertEqual(workbook["Detail"]["A2"].value, "Vera Vrijwilliger")
        self.assertTrue(AuditEvent.objects.filter(action="export.created").exists())

    def test_export_describes_mixed_manual_clock_source(self):
        mixed = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=1),
            ended_at=timezone.now(),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.PENDING,
            risks=["handmatig_geklokt"],
        )
        response = self.client.get(f"{reverse('export_selection')}?file_type=csv&hours_cycle=all")
        content = response.content.decode("utf-8-sig")
        self.assertIn("QR-scherm → handmatig", content)
        self.assertIn("handmatig in- of uitgeklokt", content)
        self.assertTrue(TimeEntry.objects.filter(pk=mixed.pk).exists())

    def test_filtered_export_selects_records_and_format(self):
        other = user(
            username="anderevrijwilliger",
            full_name="Olaf Andere",
        )
        other_location = location("Andere hal")
        TimeEntry.objects.create(
            volunteer=other,
            started_at=timezone.now() - timedelta(hours=1),
            ended_at=timezone.now(),
            source=TimeEntry.Source.NFC,
            status=TimeEntry.Status.PENDING,
            start_location=other_location,
            risks=["niet_aangetroffen"],
        )
        entry_date = timezone.localdate(self.entry.started_at).isoformat()
        response = self.client.get(
            reverse("export_selection"),
            {
                "date_from": entry_date,
                "date_through": entry_date,
                "volunteer": self.volunteer.pk,
                "status": TimeEntry.Status.APPROVED,
                "source": TimeEntry.Source.MANUAL,
                "location": self.export_location.pk,
                "risk": "without",
                "file_type": "csv",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('filename="uren-export.csv"', response["Content-Disposition"])
        content = response.content.decode("utf-8-sig")
        self.assertIn("Vera Vrijwilliger", content)
        self.assertNotIn("Olaf Andere", content)

    def test_export_filter_is_available_on_admin_dashboard(self):
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=downloaden")
        self.assertContains(response, 'id="exporteren"', html=False)
        self.assertContains(response, 'name="date_from"', html=False)
        self.assertContains(response, 'name="volunteer"', html=False)
        self.assertContains(response, 'name="risk"', html=False)
        self.assertContains(response, "data-requires-passkey", html=False)

    def test_admin_dashboard_shows_hours_per_volunteer(self):
        response = self.client.get(f"{reverse('admin_dashboard')}?deel=uren")
        self.assertContains(response, "<h2>Per persoon</h2>", html=False)
        self.assertContains(response, "<td>Vera Vrijwilliger</td>", html=False)
        self.assertContains(response, '<td class="num" data-label="Goedgekeurd">2 u</td>', html=False)

    def test_export_escapes_spreadsheet_formulas_and_keeps_duplicate_names_separate(self):
        self.entry.note = "=HYPERLINK(\"https://example.invalid\")"
        self.entry.save(update_fields=("note", "updated_at"))
        duplicate = user(
            username="andere-gebruiker",
            full_name=self.volunteer.get_full_name(),
        )
        TimeEntry.objects.create(
            volunteer=duplicate,
            started_at=timezone.now() - timedelta(hours=1),
            ended_at=timezone.now(),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        response = self.client.get(f"{reverse('export_selection')}?file_type=xlsx&hours_cycle=all")
        workbook = load_workbook(
            filename=__import__("io").BytesIO(response.content)
        )
        detail = workbook["Detail"]
        note_column = [cell.value for cell in detail[1]].index("Opmerking") + 1
        notes = [
            detail.cell(row, note_column).value
            for row in range(2, detail.max_row + 1)
        ]
        self.assertTrue(
            any(value and value.startswith("'=") for value in notes)
        )
        totals = workbook["Totalen"]
        self.assertEqual(totals.max_row, 3)
