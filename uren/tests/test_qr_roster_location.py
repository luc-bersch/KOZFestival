"""Inklokken via de kiosk-QR krijgt de werkplek uit het rooster (W-FB-03).

Piet heeft een dienst aan de bar en scant de QR bij de ingang. Vroeger werd
zijn werkplek "Ingang", en zag een presentieronde aan de bar hem niet: die
zoekt op ``start_location``. Pasjes losten dat al op met het rooster; de QR
volgt nu dezelfde regel.
"""
from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from uren.models import (
    AttendanceObservation,
    AttendanceRound,
    ClockMode,
    Kiosk,
    PlatformSettings,
    Shift,
    TimeEntry,
)
from uren.security import issue_qr_payload
from uren.services import record_observation
from uren.views import _round_remaining_entries

from .factories import location, user


class QrRosterLocationTests(TestCase):
    def setUp(self):
        PlatformSettings.objects.update_or_create(
            pk=1,
            defaults={
                "passkey_policy": PlatformSettings.PasskeyPolicy.DISABLED,
                "passkey_policy_reason": "testomgeving zonder passkeyhardware",
            },
        )
        self.entrance = location("Ingang")
        self.bar = location("Bar")
        self.piet = user(username="piet", full_name="Piet Pietersen")
        self.controller = user(username="controle", is_controller=True)
        self.client.force_login(self.piet)
        self.kiosk = Kiosk.objects.create(
            name="QR ingang", location=self.entrance, clock_mode=ClockMode.TOGGLE
        )

    def _scan(self):
        token, _ = issue_qr_payload(self.kiosk)
        self.client.get(f"{reverse('qr_scan')}?code={token}")
        return self.client.get(reverse("clock_confirm"))

    def _clock(self, page):
        return self.client.post(
            reverse("clock_action"),
            {
                "proof_id": str(page.context["proof"].pk),
                "idempotency_key": page.context["idempotency_key"],
            },
        )

    def _shift(self, place, starts_in=timedelta(minutes=-10)):
        start = timezone.now() + starts_in
        return Shift.objects.create(
            volunteer=self.piet, location=place, starts_at=start, ends_at=start + timedelta(hours=4)
        )

    def test_rostered_workplace_wins_over_the_entrance(self):
        self._shift(self.bar)
        page = self._scan()
        self.assertEqual(page.context["workplace"], self.bar)
        # Sinds 2.0: "Rooster: <werkplek>" onder de gescande plek.
        self.assertContains(page, '<p class="hero-title">Ingang</p>', html=False)
        self.assertContains(page, "Rooster: Bar ·")
        self._clock(page)
        entry = TimeEntry.objects.get(volunteer=self.piet)
        self.assertEqual(entry.start_location, self.bar)
        # Het bewijs houdt de plek van de scan.
        self.assertEqual(entry.start_proof.location, self.entrance)

    def test_the_bar_round_finds_him_and_can_record_him(self):
        self._shift(self.bar)
        self._clock(self._scan())
        entry = TimeEntry.objects.get(volunteer=self.piet)
        round_obj = AttendanceRound.objects.create(controller=self.controller, location=self.bar)
        self.assertIn(entry, list(_round_remaining_entries(round_obj)))
        observation = record_observation(
            round_obj=round_obj,
            volunteer=self.piet,
            outcome=AttendanceObservation.Outcome.PRESENT,
            note="",
        )
        self.assertEqual(observation.entry, entry)

    def test_an_upcoming_shift_counts_like_for_badges(self):
        self._shift(self.bar, starts_in=timedelta(minutes=30))
        self._clock(self._scan())
        self.assertEqual(TimeEntry.objects.get(volunteer=self.piet).start_location, self.bar)

    def test_without_a_shift_the_kiosk_location_stays(self):
        page = self._scan()
        self.assertNotContains(page, "Rooster:")
        self._clock(page)
        self.assertEqual(TimeEntry.objects.get(volunteer=self.piet).start_location, self.entrance)

    def test_a_shift_at_an_unavailable_workplace_is_ignored(self):
        self._shift(self.bar)
        self.bar.active = False
        self.bar.save()
        self._clock(self._scan())
        self.assertEqual(TimeEntry.objects.get(volunteer=self.piet).start_location, self.entrance)

    # In en uit direct na elkaar zou als dubbele scan gelden (2.0).
    @override_settings(DOUBLE_SCAN_SECONDS=0)
    def test_clocking_out_lands_where_the_person_scans(self):
        self._shift(self.bar)
        self._clock(self._scan())
        self.kiosk = Kiosk.objects.create(name="QR ingang 2", location=self.entrance)
        page = self._scan()
        self.assertEqual(page.context["clock_action_label"], "Uitklokken")
        self._clock(page)
        entry = TimeEntry.objects.get(volunteer=self.piet)
        self.assertEqual(entry.start_location, self.bar)
        self.assertEqual(entry.end_location, self.entrance)
