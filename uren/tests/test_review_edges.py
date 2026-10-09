"""Beoordelen en controleren: de randen van FB-002 en de presentieronde.

Wat ``test_admin_self_approval`` niet afdekt: een reden van alleen spaties,
een geblokkeerde tweede beheerder die niet als beoordelaar telt, de
htmx-variant van goedkeuren, en een presentieronde die al voorbij is of
iemand controleert die er niet (meer) bij hoort.
"""

from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import (
    AttendanceObservation,
    AttendanceRound,
    AttendanceRoundParticipant,
    AuditEvent,
    TimeEntry,
    User,
)

from .factories import location, mark_recent, passkey, user


class SelfApprovalEdgeTests(TestCase):
    def setUp(self):
        self.admin = user(username="adm", full_name="Ad Min", is_admin=True)
        self.key = passkey(self.admin)
        start = timezone.now() - timedelta(hours=6)
        self.own = TimeEntry.objects.create(volunteer=self.admin, started_at=start, ended_at=start + timedelta(hours=4),
                                            source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.PENDING)

    def approve(self, entry, headers=None, **data):
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.key)
        return client.post(reverse("entry_approve", args=[entry.pk]), data, **(headers or {}))

    def test_a_reason_of_only_spaces_is_no_reason(self):
        self.approve(self.own, self_approval_reason="   \n ")
        self.own.refresh_from_db()
        self.assertEqual(self.own.status, TimeEntry.Status.PENDING)
        self.assertTrue(AuditEvent.objects.filter(action="entry.self_approval_refused").exists())
        self.assertFalse(AuditEvent.objects.filter(action="entry.self_approved").exists())

    def test_a_blocked_or_unactivated_admin_is_no_reviewer(self):
        user(username="geblokkeerd", full_name="Gerda Geblokkeerd", is_admin=True, status=User.Status.BLOCKED,
             is_active=False)
        user(username="wachtend", full_name="Wim Wachtend", is_admin=True, status=User.Status.PENDING)
        self.approve(self.own, self_approval_reason="Enige actieve beheerder op de opbouwdag")
        self.own.refresh_from_db()
        self.assertEqual(self.own.status, TimeEntry.Status.APPROVED)
        self.assertEqual(self.own.approved_by, self.admin)
        self.assertEqual(AuditEvent.objects.get(action="entry.self_approved").details["route"], "entry_approve")

    def test_the_htmx_refusal_is_a_403_with_the_reason(self):
        response = self.approve(self.own, headers={"HTTP_HX_REQUEST": "true"})
        self.assertEqual(response.status_code, 403)
        self.assertIn("reden", response.content.decode())
        self.own.refresh_from_db()
        self.assertEqual(self.own.status, TimeEntry.Status.PENDING)

    def test_the_htmx_approval_of_someone_else_answers_empty(self):
        volunteer = user(username="vera")
        start = timezone.now() - timedelta(hours=3)
        entry = TimeEntry.objects.create(volunteer=volunteer, started_at=start, ended_at=start + timedelta(hours=2),
                                         source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.PENDING)
        response = self.approve(entry, headers={"HTTP_HX_REQUEST": "true"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")
        entry.refresh_from_db()
        self.assertEqual((entry.status, entry.approved_by), (TimeEntry.Status.APPROVED, self.admin))

    def test_only_pending_closed_entries_can_be_approved(self):
        volunteer = user(username="vera")
        running = TimeEntry.objects.create(volunteer=volunteer, started_at=timezone.now() - timedelta(hours=1),
                                           source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.PENDING)
        self.assertEqual(self.approve(running).status_code, 404)
        rejected = TimeEntry.objects.create(volunteer=volunteer, started_at=timezone.now() - timedelta(days=2),
                                            ended_at=timezone.now() - timedelta(days=2) + timedelta(hours=1),
                                            source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.REJECTED,
                                            rejection_reason="Dubbel")
        self.assertEqual(self.approve(rejected).status_code, 404)
        rejected.refresh_from_db()
        self.assertEqual(rejected.status, TimeEntry.Status.REJECTED)


class PresenceRoundEdgeTests(TestCase):
    def setUp(self):
        self.controller = user(username="controle", full_name="Cor Controle", is_volunteer=False, is_controller=True)
        self.key = passkey(self.controller)
        self.place = location()
        self.volunteer = user(username="vera")
        self.entry = TimeEntry.objects.create(volunteer=self.volunteer, started_at=timezone.now() - timedelta(hours=2),
                                              source=TimeEntry.Source.QR, status=TimeEntry.Status.OPEN,
                                              start_location=self.place)
        self.round = AttendanceRound.objects.create(controller=self.controller, location=self.place)
        self.client.force_login(self.controller)

    def observe(self, round_obj=None, htmx=False, **data):
        mark_recent(self.client, self.key)
        extra = {"HTTP_HX_REQUEST": "true"} if htmx else {}
        return self.client.post(reverse("observe", args=[(round_obj or self.round).pk, self.volunteer.pk]),
                                {"outcome": "present", **data}, **extra)

    def test_a_completed_round_takes_no_more_observations(self):
        AttendanceRound.objects.filter(pk=self.round.pk).update(completed_at=timezone.now())
        response = self.observe(htmx=True)
        self.assertEqual(response.status_code, 422)
        self.assertIn("al afgerond", response.content.decode())
        self.assertFalse(AttendanceObservation.objects.exists())

    def test_a_frozen_roster_only_covers_its_participants(self):
        AttendanceRound.objects.filter(pk=self.round.pk).update(roster_frozen_at=timezone.now())
        response = self.observe(htmx=True)
        self.assertEqual(response.status_code, 422)
        self.assertIn("niet meer actief", response.content.decode())

        AttendanceRoundParticipant.objects.create(round=self.round, volunteer=self.volunteer, entry=self.entry)
        self.assertEqual(self.observe(htmx=True).status_code, 200)
        self.assertEqual(AttendanceObservation.objects.get().entry, self.entry)

    def test_clocking_out_someone_who_already_left_is_refused(self):
        AttendanceRound.objects.filter(pk=self.round.pk).update(roster_frozen_at=timezone.now())
        AttendanceRoundParticipant.objects.create(round=self.round, volunteer=self.volunteer, entry=self.entry)
        ended = timezone.now() - timedelta(minutes=5)
        TimeEntry.objects.filter(pk=self.entry.pk).update(ended_at=ended, status=TimeEntry.Status.APPROVED)
        response = self.observe(htmx=True, clock_out="on")
        self.assertEqual(response.status_code, 422)
        self.assertIn("al uitgeklokt", response.content.decode())
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.ended_at, ended)
        self.assertFalse(AttendanceObservation.objects.exists())

    def test_a_controller_cannot_record_in_someone_elses_round(self):
        other = user(username="ander", full_name="Andere Controle", is_volunteer=False, is_controller=True)
        theirs = AttendanceRound.objects.create(controller=other, location=self.place)
        self.assertEqual(self.observe(round_obj=theirs).status_code, 404)
        self.assertFalse(AttendanceObservation.objects.exists())

    def test_a_controller_clock_out_without_admin_role_waits_for_review(self):
        self.observe(clock_out="on")
        self.entry.refresh_from_db()
        self.assertIsNotNone(self.entry.ended_at)
        self.assertEqual(self.entry.status, TimeEntry.Status.PENDING)
        self.assertIn("uitgeklokt_door_controleur", self.entry.risks)
        self.assertIsNone(self.entry.approved_by)
