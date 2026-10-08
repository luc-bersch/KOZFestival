"""Het bronlabel van een registratie noemt het echte eindbewijs (FB-008)."""

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from uren.models import AttendanceProof, ClockMode, TimeEntry

from .factories import location, user


class EndProofLabelTests(TestCase):
    def entry_ending_with(self, source):
        place = location(name=f"Plek {source}")
        proof = AttendanceProof.objects.create(
            source=source, session_key_hash="x", location=place, clock_mode=ClockMode.TOGGLE,
            expires_at=timezone.now() + timedelta(minutes=2),
        )
        start = timezone.now() - timedelta(hours=3)
        return TimeEntry.objects.create(
            volunteer=user(username=f"v-{source}"), started_at=start, ended_at=start + timedelta(hours=2),
            source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.PENDING,
            risks=["handmatig_geklokt"], end_proof=proof,
        )

    def test_manual_in_and_badge_out_is_labelled_as_a_badge(self):
        self.assertEqual(
            self.entry_ending_with(AttendanceProof.Source.BADGE).source_label, "Handmatig → Pasje"
        )

    def test_the_other_end_proofs_keep_their_label(self):
        self.assertEqual(self.entry_ending_with(AttendanceProof.Source.NFC).source_label, "Handmatig → NFC-sticker")
        self.assertEqual(self.entry_ending_with(AttendanceProof.Source.QR).source_label, "Handmatig → QR-scherm")
