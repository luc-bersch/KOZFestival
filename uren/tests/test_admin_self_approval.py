"""Functiescheiding: een beheerder keurt nooit zijn eigen uren goed (FB-002).

De audit van 8 oktober 2026 reproduceerde dat een beheerder na "niet
aangetroffen" zijn eigen registratie bij het uitklokken direct goedkeurde, met
zichzelf als goedkeurder. Ook `entry_approve`, de bulkactie en
`admin_entry_edit` keken niet wie de eigenaar was.
"""

from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from uren.models import (
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    AuditEvent,
    Kiosk,
    TimeEntry,
)
from uren.risk import detect_signals
from uren.security import issue_qr_payload
from uren.services import clock_manually, record_observation, submit_manual_entry

from .factories import location, mark_recent, passkey, user


def logged_in(account, key):
    client = Client()
    client.force_login(account)
    mark_recent(client, key)
    return client


class AdminSelfApprovalTests(TestCase):
    def setUp(self):
        self.admin = user(username="adm", full_name="Ad Min", is_admin=True)
        self.key = passkey(self.admin)
        self.place = location()

    def pending_own_entry(self, **extra):
        start = timezone.now() - timedelta(hours=6)
        return TimeEntry.objects.create(
            volunteer=self.admin, started_at=start, ended_at=start + timedelta(hours=4),
            source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.PENDING, **extra,
        )

    def second_admin(self):
        other = user(username="adm2", full_name="Tweede Beheerder", is_admin=True)
        return other, passkey(other)

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_reproduction_not_found_entry_is_not_self_approved_on_clock_out(self):
        kiosk = Kiosk.objects.create(name="K", location=self.place, credential_hash="configured")
        TimeEntry.objects.create(
            volunteer=self.admin, started_at=timezone.now() - timedelta(hours=8),
            source=TimeEntry.Source.QR, status=TimeEntry.Status.OPEN,
            start_location=self.place, risks=["niet_aangetroffen"],
        )
        client = Client()
        client.force_login(self.admin)
        token, _ = issue_qr_payload(kiosk)
        client.get(reverse("qr_scan"), {"code": token})
        proof = AttendanceProof.objects.get()
        mark_recent(client, self.key, purpose=f"clock:{proof.pk}")
        client.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": "y1"})
        entry = TimeEntry.objects.get(volunteer=self.admin)
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertIsNone(entry.approved_by_id)

    def test_manual_clocking_and_manual_entry_of_an_admin_go_to_review(self):
        clock_manually(user=self.admin, passkey=self.key, expected_action="in", idempotency_key="a")
        entry, _ = clock_manually(user=self.admin, passkey=self.key, expected_action="out", idempotency_key="b")
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        start = timezone.now() - timedelta(days=1)
        manual = submit_manual_entry(user=self.admin, started_at=start, ended_at=start + timedelta(hours=2),
                                     note="", passkey=self.key)
        self.assertEqual(manual.status, TimeEntry.Status.PENDING)
        self.assertIsNone(manual.approved_by_id)

    def test_entry_approve_refuses_own_hours_when_another_admin_exists(self):
        self.second_admin()
        entry = self.pending_own_entry()
        response = logged_in(self.admin, self.key).post(
            reverse("entry_approve", args=[entry.pk]), {"self_approval_reason": "Ik weet het zeker"}
        )
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertTrue(AuditEvent.objects.filter(action="entry.self_approval_refused").exists())

    def test_another_admin_can_approve(self):
        other, other_key = self.second_admin()
        entry = self.pending_own_entry()
        logged_in(other, other_key).post(reverse("entry_approve", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.APPROVED)
        self.assertEqual(entry.approved_by, other)

    def test_sole_admin_needs_a_reason_and_leaves_a_trace_and_a_signal(self):
        entry = self.pending_own_entry()
        client = logged_in(self.admin, self.key)
        client.post(reverse("entry_approve", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)

        mark_recent(client, self.key)
        client.post(reverse("entry_approve", args=[entry.pk]),
                    {"self_approval_reason": "Enige beheerder, opbouwdag"})
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.APPROVED)
        event = AuditEvent.objects.get(action="entry.self_approved")
        self.assertEqual(event.details["reason"], "Enige beheerder, opbouwdag")
        signals = [s for s in detect_signals() if s.kind == "zelf_goedgekeurd"]
        self.assertEqual(len(signals), 1)
        self.assertTrue(signals[0].is_high)

    def test_bulk_approval_skips_own_hours(self):
        other_volunteer = user(username="vera")
        start = timezone.now() - timedelta(hours=5)
        mine = TimeEntry.objects.create(volunteer=self.admin, started_at=start, ended_at=start + timedelta(hours=1),
                                        source=TimeEntry.Source.QR, status=TimeEntry.Status.PENDING)
        theirs = TimeEntry.objects.create(volunteer=other_volunteer, started_at=start,
                                          ended_at=start + timedelta(hours=1),
                                          source=TimeEntry.Source.QR, status=TimeEntry.Status.PENDING)
        logged_in(self.admin, self.key).post(reverse("entries_approve_clean"))
        mine.refresh_from_db()
        theirs.refresh_from_db()
        self.assertEqual(mine.status, TimeEntry.Status.PENDING)
        self.assertEqual(theirs.status, TimeEntry.Status.APPROVED)

    def edit_payload(self, entry, **extra):
        return {
            "started_at": timezone.localtime(entry.started_at).strftime("%Y-%m-%dT%H:%M"),
            "ended_at": timezone.localtime(entry.ended_at).strftime("%Y-%m-%dT%H:%M"),
            "note": "Correctie",
            **extra,
        }

    def test_admin_entry_edit_refuses_own_hours_when_another_admin_exists(self):
        self.second_admin()
        entry = self.pending_own_entry()
        response = logged_in(self.admin, self.key).post(
            reverse("admin_entry_edit", args=[entry.pk]),
            self.edit_payload(entry, override_reason="Eigen correctie"),
        )
        self.assertEqual(response.status_code, 403)
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertTrue(AuditEvent.objects.filter(action="entry.self_approval_refused").exists())

    def test_sole_admin_edit_of_own_hours_requires_a_reason(self):
        entry = self.pending_own_entry()
        client = logged_in(self.admin, self.key)
        response = client.post(reverse("admin_entry_edit", args=[entry.pk]), self.edit_payload(entry))
        self.assertEqual(response.status_code, 403)
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        mark_recent(client, self.key)
        client.post(reverse("admin_entry_edit", args=[entry.pk]),
                    self.edit_payload(entry, override_reason="Enige beheerder"))
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.APPROVED)
        self.assertTrue(AuditEvent.objects.filter(action="entry.self_approved").exists())

    def test_an_admin_controller_does_not_clock_out_and_approve_himself(self):
        TimeEntry.objects.create(volunteer=self.admin, started_at=timezone.now() - timedelta(hours=2),
                                 source=TimeEntry.Source.QR, status=TimeEntry.Status.OPEN,
                                 start_location=self.place)
        round_obj = AttendanceRound.objects.create(controller=self.admin, location=self.place)
        # Sinds de audit van november 2026 strenger: een controleur legt over
        # zichzelf helemaal niets vast, dus ook geen uitklok via de ronde.
        from django.core.exceptions import ValidationError

        with self.assertRaisesMessage(ValidationError, "jezelf"):
            record_observation(round_obj=round_obj, volunteer=self.admin,
                               outcome=AttendanceObservation.Outcome.PRESENT, note="", clock_out=True)
        entry = TimeEntry.objects.get(volunteer=self.admin)
        self.assertEqual(entry.status, TimeEntry.Status.OPEN)

    def test_the_review_panel_hides_approve_for_own_hours(self):
        self.second_admin()
        entry = self.pending_own_entry()
        page = logged_in(self.admin, self.key).get(f"{reverse('admin_dashboard')}?deel=beoordelen")
        # Sinds 2.0 staat in de rij het label "Eigen uren" in plaats van de knop.
        self.assertContains(page, '<span class="item-meta">Eigen uren · een andere beheerder keurt ze goed</span>', html=False)
        self.assertNotContains(page, reverse("entry_approve", args=[entry.pk]))
        self.assertNotContains(page, 'name="self_approval_reason"', html=False)
