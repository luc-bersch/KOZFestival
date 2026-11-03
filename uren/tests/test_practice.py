from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from uren.credits_engine import _collect_entries
from uren.models import (
    AttendanceObservation,
    AttendanceRound,
    AuditEvent,
    PlatformSettings,
    TimeEntry,
    TimeEntryRevision,
)
from uren.practice import PracticeError, end_practice, practice_summary, start_practice
from uren.services import record_observation, submit_manual_entry

from .factories import location, mark_recent, passkey, user


class PracticeModeTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.key = passkey(self.volunteer)
        self.admin = user(
            username="admin", full_name="Ada Admin", is_volunteer=False, is_admin=True
        )
        self.admin_key = passkey(self.admin)
        self.place = location()

    def _start_practice(self, hours_ago=6):
        start_practice(actor=self.admin)
        PlatformSettings.objects.filter(pk=1).update(
            practice_started_at=timezone.now() - timedelta(hours=hours_ago)
        )

    def _entry(self, hours_ago=3, length=2):
        start = timezone.now() - timedelta(hours=hours_ago)
        return submit_manual_entry(
            user=self.volunteer,
            started_at=start,
            ended_at=start + timedelta(hours=length),
            note="Opbouw",
            passkey=self.key,
        )

    def test_registrations_during_practice_are_marked_and_do_not_count(self):
        real = self._entry(hours_ago=8)
        self._start_practice()
        practice = self._entry(hours_ago=3)
        # Real hours from before the practice, passed on during it, stay real.
        late_real = self._entry(hours_ago=30)
        self.assertFalse(late_real.practice)
        self.assertFalse(real.practice)
        self.assertTrue(practice.practice)
        TimeEntry.objects.filter(pk__in=(real.pk, practice.pk)).update(
            status=TimeEntry.Status.APPROVED
        )
        TimeEntry.objects.filter(pk=late_real.pk).update(status=TimeEntry.Status.APPROVED)
        counted = _collect_entries(self.volunteer, self.volunteer.current_hours_cycle)
        self.assertEqual(len(counted), 2)

    def test_ending_practice_deletes_practice_data_and_keeps_real_hours(self):
        real = self._entry(hours_ago=8)
        self._start_practice()
        practice = self._entry(hours_ago=3)
        # A correction creates a revision; a round adds an observation. Both are
        # append-only and must still go with the practice registration.
        submit_manual_entry(
            user=self.volunteer,
            started_at=practice.started_at,
            ended_at=practice.ended_at + timedelta(minutes=15),
            note="Gecorrigeerd",
            passkey=self.key,
            entry=practice,
        )
        open_practice = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(minutes=30),
            source=TimeEntry.Source.QR,
            start_location=self.place,
        )
        round_obj = AttendanceRound.objects.create(controller=self.admin, location=self.place)
        record_observation(
            round_obj=round_obj,
            volunteer=self.volunteer,
            outcome=AttendanceObservation.Outcome.PRESENT,
            note="",
        )
        self.assertEqual(practice_summary()["entries"], 2)

        counts = end_practice(actor=self.admin)

        self.assertEqual(counts["entries"], 2)
        self.assertEqual(list(TimeEntry.objects.values_list("pk", flat=True)), [real.pk])
        self.assertFalse(TimeEntryRevision.objects.filter(entry_id=practice.pk).exists())
        self.assertFalse(AttendanceObservation.objects.filter(entry_id=open_practice.pk).exists())
        self.assertFalse(AttendanceRound.objects.filter(pk=round_obj.pk).exists())
        self.assertFalse(PlatformSettings.current().practice_active)
        self.assertTrue(AuditEvent.objects.filter(action="practice.ended").exists())

    def test_practice_cannot_start_while_someone_is_clocked_in_for_real(self):
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(minutes=10),
            source=TimeEntry.Source.QR,
            start_location=self.place,
        )
        with self.assertRaisesMessage(PracticeError, "ingeklokt"):
            start_practice(actor=self.admin)

    def test_hours_reset_is_refused_during_practice(self):
        start_practice(actor=self.admin)
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        cycle = self.volunteer.current_hours_cycle
        client.post(reverse("account_hours_reset", args=[self.volunteer.pk]))
        self.volunteer.refresh_from_db()
        self.assertEqual(self.volunteer.current_hours_cycle, cycle)

    def test_admin_toggles_practice_and_everyone_sees_the_banner(self):
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.admin_key)
        # Starten vraagt een uitdrukkelijke bevestiging: het geldt voor iedereen.
        client.post(reverse("practice_toggle"), {"action": "start", "confirm": "1"})
        self.assertTrue(PlatformSettings.current().practice_active)
        volunteer_client = Client()
        volunteer_client.force_login(self.volunteer)
        self.assertContains(volunteer_client.get(reverse("dashboard")), "Oefenmodus")
        mark_recent(client, self.admin_key)
        client.post(reverse("practice_toggle"), {"action": "end"})
        self.assertFalse(PlatformSettings.current().practice_active)

    def test_volunteer_cannot_toggle_practice(self):
        client = Client()
        client.force_login(self.volunteer)
        mark_recent(client, self.key)
        response = client.post(reverse("practice_toggle"), {"action": "start"})
        self.assertIn(response.status_code, (302, 403))
        self.assertFalse(PlatformSettings.current().practice_active)
