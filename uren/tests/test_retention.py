from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from uren.audit import record_event
from uren.models import (
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    AttendanceRoundParticipant,
    AuditChainAnchor,
    AuditEvent,
    ClockMode,
    TimeEntry,
    TimeEntryRevision,
)
from uren.retention import enforce_retention, retention_preview

from .factories import location, user


@override_settings(
    PRIVACY_HOURS_RETENTION_YEARS=1,
    PRIVACY_AUDIT_RETENTION_YEARS=1,
)
class RetentionTests(TestCase):
    def setUp(self):
        self.now = timezone.now().replace(microsecond=0)
        self.old = self.now - timedelta(days=400)
        self.volunteer = user()
        self.controller = user(
            username="retentie-controleur",
            full_name="Rita Retentie",
            is_volunteer=False,
            is_controller=True,
        )
        self.location = location()

    def create_old_entry_graph(self):
        proof = AttendanceProof.objects.create(
            source=AttendanceProof.Source.QR,
            session_key_hash="retentie",
            location=self.location,
            clock_mode=ClockMode.TOGGLE,
            user=self.volunteer,
            expires_at=self.old + timedelta(minutes=2),
        )
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=self.old,
            ended_at=self.old + timedelta(hours=2),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.APPROVED,
            start_location=self.location,
            start_proof=proof,
            note="Oude persoonlijke notitie",
        )
        # De geschiedenis is net zo oud als de registratie; sinds S-4 laat de
        # database een correctie of controle pas na een jaar los.
        with patch("django.utils.timezone.now", return_value=self.old + timedelta(hours=3)):
            TimeEntryRevision.objects.create(
                entry=entry,
                changed_by=self.controller,
                old_values={"note": "Oud"},
                new_values={"note": "Oude persoonlijke notitie"},
            )
            round_obj = AttendanceRound.objects.create(
                controller=self.controller,
                location=self.location,
                completed_at=self.old + timedelta(hours=1),
            )
            AttendanceRoundParticipant.objects.create(
                round=round_obj,
                volunteer=self.volunteer,
                entry=entry,
            )
            AttendanceObservation.objects.create(
                round=round_obj,
                volunteer=self.volunteer,
                entry=entry,
                outcome=AttendanceObservation.Outcome.PRESENT,
                note="Oude observatie",
            )
        return entry, proof, round_obj

    def test_preview_does_not_mutate_data(self):
        entry, _, _ = self.create_old_entry_graph()

        preview = retention_preview(now=self.now)

        self.assertEqual(preview["entries"], 1)
        self.assertEqual(preview["revisions"], 1)
        self.assertEqual(preview["observations"], 1)
        self.assertTrue(TimeEntry.objects.filter(pk=entry.pk).exists())

    def test_expired_hour_graph_is_removed_but_recent_entry_remains(self):
        entry, proof, round_obj = self.create_old_entry_graph()
        recent = TimeEntry.objects.create(
            volunteer=self.controller,
            started_at=self.now - timedelta(hours=2),
            ended_at=self.now - timedelta(hours=1),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )

        result = enforce_retention(now=self.now)

        self.assertEqual(result["entries"], 1)
        self.assertEqual(result["revisions"], 1)
        self.assertEqual(result["observations"], 1)
        self.assertFalse(TimeEntry.objects.filter(pk=entry.pk).exists())
        self.assertFalse(AttendanceProof.objects.filter(pk=proof.pk).exists())
        self.assertFalse(AttendanceRound.objects.filter(pk=round_obj.pk).exists())
        self.assertTrue(TimeEntry.objects.filter(pk=recent.pk).exists())

    def test_abandoned_old_proof_is_removed(self):
        with patch("django.utils.timezone.now", return_value=self.old):
            proof = AttendanceProof.objects.create(
                source=AttendanceProof.Source.QR,
                session_key_hash="verlaten",
                location=self.location,
                clock_mode=ClockMode.TOGGLE,
                user=self.volunteer,
                expires_at=self.old + timedelta(minutes=2),
            )

        result = enforce_retention(now=self.now)

        self.assertEqual(result["proofs"], 1)
        self.assertFalse(AttendanceProof.objects.filter(pk=proof.pk).exists())

    def test_audit_prefix_is_pruned_and_remaining_chain_stays_valid(self):
        with patch("django.utils.timezone.now", return_value=self.old):
            old_event = record_event("retention.old")
        recent_event = record_event("retention.recent")

        result = enforce_retention(now=self.now)

        self.assertEqual(result["audit_events"], 1)
        self.assertFalse(AuditEvent.objects.filter(pk=old_event.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(pk=recent_event.pk).exists())
        anchor = AuditChainAnchor.objects.get(pk=1)
        self.assertEqual(anchor.previous_hash, old_event.event_hash)
        self.assertEqual(anchor.pruned_count, 1)
        call_command("verify_audit", stdout=StringIO())

    def test_dry_run_command_reports_without_deleting(self):
        entry, _, _ = self.create_old_entry_graph()
        output = StringIO()

        call_command("enforce_retention", "--dry-run", stdout=output)

        self.assertIn("1 urenregistratie", output.getvalue())
        self.assertTrue(TimeEntry.objects.filter(pk=entry.pk).exists())

    def test_an_old_entry_with_a_recent_correction_waits(self):
        entry, _, _ = self.create_old_entry_graph()
        TimeEntryRevision.objects.create(
            entry=entry,
            changed_by=self.controller,
            old_values={"note": "Oude persoonlijke notitie"},
            new_values={"note": "Gisteren nog gecorrigeerd"},
        )

        self.assertEqual(retention_preview(now=self.now)["entries"], 0)
        result = enforce_retention(now=self.now)

        self.assertEqual(result["entries"], 0)
        self.assertTrue(TimeEntry.objects.filter(pk=entry.pk).exists())
        self.assertEqual(TimeEntryRevision.objects.filter(entry=entry).count(), 2)
