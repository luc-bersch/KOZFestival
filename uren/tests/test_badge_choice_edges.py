"""De werkplekkeuze na een pasjestap: wat er tussen tap en keuze kan veranderen.

Tussen de tap en de keuze op het scherm zitten seconden. In die tijd kan een
werkplek worden uitgezet of het leesstation worden ingetrokken; de keuze moet
dan weigeren in plaats van alsnog uren te boeken.
"""

import json
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone
from django.urls import reverse

from uren.models import AttendanceProof, Kiosk, TimeEntry, VolunteerBadge
from uren.security import encrypt_tag_key, hash_token, ntag_sdm_mac
from uren.services import clock_with_badge

from .factories import location, user

UID = "04A1B2C3D4E5F6"


class BadgeChoiceEdgeTests(TestCase):
    def setUp(self):
        self.volunteer = user(full_name="Hanna Handmatig")
        self.entrance = location("Ingang")
        self.bar = location("Bar")
        self.kiosk = Kiosk.objects.create(name="Leesstation", location=self.entrance, reads_badges=True,
                                          credential_hash=hash_token("apparaatsleutel"), enrolled_at=timezone.now())
        self.key = b"\x11" * 16
        VolunteerBadge.objects.create(user=self.volunteer, label="Pasje 001", uid=UID,
                                      encrypted_key=encrypt_tag_key(self.key, uid=UID), configured_at=timezone.now())

    def post(self, name, payload):
        return self.client.post(reverse(name, args=[self.kiosk.pk]), data=json.dumps(payload),
                                content_type="application/json",
                                headers={"authorization": "Bearer apparaatsleutel"})

    def tap(self, counter=1):
        payload = self.post("kiosk_badge_api", {"uid": UID, "ctr": f"{counter:06X}",
                                                "cmac": ntag_sdm_mac(self.key, UID, counter).hex()}).json()
        self.assertTrue(payload["needs_location"])
        return payload["proof"]

    def choose(self, proof, place_id):
        return self.post("kiosk_badge_location_api", {"proof": proof, "location": place_id})

    def test_a_location_switched_off_after_the_tap_is_refused(self):
        proof = self.tap()
        self.bar.active = False
        self.bar.save(update_fields=("active",))
        self.assertEqual(self.choose(proof, self.bar.pk).status_code, 400)
        self.assertFalse(TimeEntry.objects.exists())
        # De andere keuze kan nog wel.
        self.assertEqual(self.choose(proof, self.entrance.pk).json()["action"], "in")

    def test_a_reader_revoked_after_the_tap_books_nothing(self):
        proof = self.tap()
        Kiosk.objects.filter(pk=self.kiosk.pk).update(revoked_at=timezone.now())
        self.assertEqual(self.choose(proof, self.bar.pk).status_code, 403)
        self.assertFalse(TimeEntry.objects.exists())

    def test_malformed_choices_are_bad_requests(self):
        proof = self.tap()
        for payload in ({"proof": proof}, {"proof": "geen-uuid", "location": self.bar.pk},
                        {"proof": proof, "location": "bar"}, [proof]):
            with self.subTest(payload=payload):
                response = self.client.post(reverse("kiosk_badge_location_api", args=[self.kiosk.pk]),
                                            data=json.dumps(payload), content_type="application/json",
                                            headers={"authorization": "Bearer apparaatsleutel"})
                self.assertEqual(response.status_code, 400)
        self.assertFalse(TimeEntry.objects.exists())

    def test_a_proof_from_another_reader_cannot_be_completed_here(self):
        proof = self.tap()
        other = Kiosk.objects.create(name="Tweede", location=self.entrance, reads_badges=True,
                                     credential_hash=hash_token("andere-sleutel"), enrolled_at=timezone.now())
        response = self.client.post(reverse("kiosk_badge_location_api", args=[other.pk]),
                                    data=json.dumps({"proof": proof, "location": self.bar.pk}),
                                    content_type="application/json",
                                    headers={"authorization": "Bearer andere-sleutel"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(TimeEntry.objects.exists())

    def test_the_service_only_accepts_badge_proofs(self):
        qr = AttendanceProof.objects.create(source="qr", session_key_hash="x", location=self.entrance,
                                            clock_mode="toggle", kiosk=self.kiosk, window=1, user=self.volunteer,
                                            expires_at=timezone.now() + timedelta(minutes=2))
        with self.assertRaisesMessage(PermissionDenied, "niet van een pasje"):
            clock_with_badge(qr, location=self.entrance)
        self.assertFalse(TimeEntry.objects.exists())
