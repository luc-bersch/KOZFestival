"""Een SUN-URL is niet aan een tijdstip gebonden (FB-004).

De audit van 8 oktober 2026 maakte een URL voor tellerstand 1 en liet die zes
uur later door een ánder account openen en inklokken. Dat blijft technisch
mogelijk zolang niemand de sticker ertussendoor tapt; het is een eigenschap
van SUN. Wat de app wel kan: zo'n tap niet blind vertrouwen, en het zichtbaar
maken.
"""

from datetime import timedelta

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from uren.models import (
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    NFCTag,
    TimeEntry,
)
from uren.risk import detect_signals
from uren.security import encrypt_tag_key, ntag_sdm_mac
from uren.services import record_observation

from .factories import location, mark_recent, passkey, user

TAG_KEY = bytes.fromhex("00112233445566778899aabbccddeeff")
UID = "0490A1B2C3D480"


@override_settings(NFC_MASTER_KEY="11" * 32, NFC_TAP_FRESH_MINUTES=120, RISK_NFC_RAPID_SECONDS=10)
class NFCFreshnessTests(TestCase):
    def setUp(self):
        self.place = location()
        self.tag = NFCTag.objects.create(
            name="Poort", location=self.place, uid=UID,
            encrypted_key=encrypt_tag_key(TAG_KEY, uid=UID),
        )

    def url(self, counter):
        return {"uid": UID, "ctr": f"{counter:06X}", "cmac": ntag_sdm_mac(TAG_KEY, UID, counter).hex()}

    def clock(self, account, key, counter, key_suffix):
        client = Client()
        client.force_login(account)
        response = client.get(reverse("nfc_tap"), self.url(counter))
        self.assertEqual(response.status_code, 302, response.content[:300])
        proof = AttendanceProof.objects.get(tag=self.tag, counter=counter)
        mark_recent(client, key, purpose=f"clock:{proof.pk}")
        client.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": key_suffix})
        return proof

    def test_reproduction_url_opened_hours_later_by_another_account_is_not_trusted(self):
        reader = user(username="lezer", full_name="Lees Lezer")
        friend = user(username="friend", full_name="Thuis Zitter")
        reader_key, friend_key = passkey(reader), passkey(friend)
        start = timezone.now() - timedelta(hours=12)
        with freeze_time(start):
            self.clock(reader, reader_key, 1, "r1")  # laatste geaccepteerde tap van de avond
        # Iemand leest 's avonds tellerstand 2 uit zonder te openen; zes uur
        # later opent een ander account die URL.
        with freeze_time(start + timedelta(hours=6)):
            proof = self.clock(friend, friend_key, 2, "f1")
        self.assertEqual(proof.idle_seconds, 6 * 3600)
        entry = TimeEntry.objects.get(volunteer=friend)
        self.assertIn("nfc_na_stilte", entry.risks)
        self.assertIn("NFC-tap na een lange stilte op die sticker", entry.risk_labels)
        # En het is zichtbaar onder Beheer → Signalen.
        kinds = {signal.kind for signal in detect_signals()}
        self.assertIn("nfc_na_stilte", kinds)

    def test_a_tap_on_a_busy_sticker_is_not_marked(self):
        first, second = user(username="a"), user(username="b")
        start = timezone.now() - timedelta(hours=1)
        with freeze_time(start):
            self.clock(first, passkey(first), 1, "a1")
        with freeze_time(start + timedelta(minutes=5)):
            proof = self.clock(second, passkey(second), 2, "b1")
        self.assertEqual(proof.idle_seconds, 300)
        self.assertEqual(TimeEntry.objects.get(volunteer=second).risks, [])

    def test_sticker_in_and_out_without_a_presence_check_waits_for_review(self):
        person = user(username="vera")
        key = passkey(person)
        start = timezone.now() - timedelta(hours=5)
        with freeze_time(start):
            self.clock(person, key, 1, "in")
        with freeze_time(start + timedelta(minutes=30)):
            self.clock(person, key, 2, "out")
        entry = TimeEntry.objects.get(volunteer=person)
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertEqual(entry.risks, [], "geen aandachtspunt: de bulkactie mag hem goedkeuren")

    def test_a_presence_check_in_between_keeps_automatic_approval(self):
        person = user(username="vera")
        key = passkey(person)
        controller = user(username="ctrl", is_controller=True, is_volunteer=False)
        start = timezone.now() - timedelta(hours=5)
        with freeze_time(start):
            self.clock(person, key, 1, "in")
        with freeze_time(start + timedelta(minutes=10)):
            round_obj = AttendanceRound.objects.create(controller=controller, location=self.place)
            record_observation(round_obj=round_obj, volunteer=person,
                               outcome=AttendanceObservation.Outcome.PRESENT, note="")
        with freeze_time(start + timedelta(minutes=30)):
            self.clock(person, key, 2, "out")
        self.assertEqual(TimeEntry.objects.get(volunteer=person).status, TimeEntry.Status.APPROVED)

    def test_accounts_on_consecutive_counters_within_seconds_are_a_signal(self):
        accounts = [user(username=f"p{index}", full_name=f"Persoon {index}") for index in range(3)]
        start = timezone.now() - timedelta(hours=1)
        for index, account in enumerate(accounts):
            with freeze_time(start + timedelta(seconds=2 * index)):
                self.clock(account, passkey(account), index + 1, f"k{index}")
        signals = [signal for signal in detect_signals() if signal.kind == "nfc_snel_meerdere_accounts"]
        self.assertEqual(len(signals), 1)
        self.assertTrue(signals[0].is_high)
        self.assertEqual(len(signals[0].people), 3)

    def test_a_normal_queue_is_not_a_signal(self):
        accounts = [user(username=f"q{index}") for index in range(3)]
        start = timezone.now() - timedelta(hours=1)
        for index, account in enumerate(accounts):
            with freeze_time(start + timedelta(seconds=30 * index)):
                self.clock(account, passkey(account), index + 1, f"q{index}")
        self.assertFalse([s for s in detect_signals() if s.kind == "nfc_snel_meerdere_accounts"])

    @override_settings(NFC_TAP_FRESH_MINUTES=0)
    def test_the_freshness_rule_can_be_switched_off(self):
        person = user(username="vera")
        key = passkey(person)
        start = timezone.now() - timedelta(days=1)
        with freeze_time(start):
            self.clock(person, key, 1, "a")
        with freeze_time(start + timedelta(hours=8)):
            self.clock(person, key, 2, "b")
        self.assertEqual(TimeEntry.objects.get(volunteer=person).risks, [])
