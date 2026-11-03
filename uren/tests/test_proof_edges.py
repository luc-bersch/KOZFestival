"""Weigerpaden rond NFC-stickers, kiosk-QR en het afronden van een klokactie.

De geslaagde paden staan in ``test_clocking`` en ``test_provisioning``. Hier
staat wat er gebeurt met een sticker die niemand kent, een sleutel die niet
meer past, een QR-code van een kiosk die intussen anders is ingesteld, en een
instelsessie die halverwege van chip wisselt. Elk van die paden hoort te
weigeren zonder iets half achter te laten — en niet als serverfout.
"""

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
import tempfile

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from uren.models import (
    AttendanceProof,
    AuditEvent,
    ClockMode,
    Kiosk,
    NFCTag,
    PlatformSettings,
    TagProvisioningToken,
    TimeEntry,
)
from uren.security import (
    _decode_key,
    encrypt_tag_key,
    hash_token,
    issue_qr_payload,
    master_key,
    ntag_sdm_mac,
    verify_ntag_sdm,
    verify_qr_payload,
)

from .factories import location, mark_recent, passkey, user

TAG_KEY = bytes.fromhex("00112233445566778899aabbccddeeff")
UID = "0490A1B2C3D480"


class MasterKeyTests(SimpleTestCase):
    def test_hex_and_base64_keys_of_the_three_aes_sizes_are_accepted(self):
        for size in (16, 24, 32):
            raw = bytes(range(size))
            with self.subTest(size=size):
                self.assertEqual(_decode_key(raw.hex()), raw)
                self.assertEqual(_decode_key(base64.urlsafe_b64encode(raw).decode().rstrip("=") + "\n"), raw)

    def test_a_key_of_the_wrong_length_or_form_is_a_configuration_error(self):
        for value in ("00" * 20, "a", "!!!!"):
            with self.subTest(value=value), self.assertRaises(ImproperlyConfigured):
                _decode_key(value)

    def test_the_key_file_is_used_when_the_variable_is_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nfc_master_key"
            path.write_text("33" * 32 + "\n")
            with override_settings(NFC_MASTER_KEY="", NFC_MASTER_KEY_FILE=str(path)):
                self.assertEqual(master_key(), bytes.fromhex("33" * 32))

    def test_production_without_a_key_refuses_instead_of_deriving_one(self):
        with override_settings(NFC_MASTER_KEY="", NFC_MASTER_KEY_FILE="/bestaat/niet", DEBUG=False):
            with self.assertRaisesMessage(ImproperlyConfigured, "ontbreekt"):
                master_key()

    def test_development_derives_a_stable_key_from_the_secret_key(self):
        with override_settings(NFC_MASTER_KEY="", NFC_MASTER_KEY_FILE="/bestaat/niet", DEBUG=True):
            first = master_key()
            self.assertEqual(len(first), 32)
            self.assertEqual(master_key(), first)
        with override_settings(NFC_MASTER_KEY="", NFC_MASTER_KEY_FILE="/bestaat/niet", DEBUG=True,
                               SECRET_KEY="een-andere-geheime-sleutel-voor-deze-test-0123456789"):
            self.assertNotEqual(master_key(), first)


@override_settings(NFC_MASTER_KEY="11" * 32)
class SunVerificationTests(SimpleTestCase):
    class Tag:
        uid = UID
        encrypted_key = None

    def setUp(self):
        self.tag = self.Tag()
        self.tag.encrypted_key = encrypt_tag_key(TAG_KEY, uid=UID)

    def test_the_correct_mac_verifies(self):
        self.assertTrue(verify_ntag_sdm(self.tag, 7, ntag_sdm_mac(TAG_KEY, UID, 7).hex()))

    def test_malformed_input_is_a_refusal_not_an_exception(self):
        good = ntag_sdm_mac(TAG_KEY, UID, 7).hex()
        self.assertFalse(verify_ntag_sdm(self.tag, 7, "zz" * 8))
        self.assertFalse(verify_ntag_sdm(self.tag, 7, good[:-2]))
        self.assertFalse(verify_ntag_sdm(self.tag, 0x1000000, good))
        self.assertFalse(verify_ntag_sdm(self.tag, -1, good))

    def test_a_key_sealed_for_another_uid_does_not_verify(self):
        self.tag.encrypted_key = encrypt_tag_key(TAG_KEY, uid="04FFFFFFFFFFFF")
        self.assertFalse(verify_ntag_sdm(self.tag, 7, ntag_sdm_mac(TAG_KEY, UID, 7).hex()))


class QRPayloadTests(SimpleTestCase):
    class Kiosk:
        pk = "a644d978-2e0d-4f71-a9fe-8e9b1c3a7090"
        location_id = 7
        clock_mode = "toggle"

    def signed(self, *, version=2, window=None, now=None):
        import hashlib
        import hmac
        import struct
        import uuid

        from uren.security import _QR_LAYOUT, _qr_key

        window = window if window is not None else int(datetime.now(UTC).timestamp()) // 20
        body = struct.pack(_QR_LAYOUT, version, uuid.UUID(self.Kiosk.pk).bytes, window, 0, b"abcdef")
        mac = hmac.new(_qr_key(), body, hashlib.sha256).digest()[:12]
        return base64.urlsafe_b64encode(body + mac).decode().rstrip("=")

    @freeze_time("2026-07-23 12:00:05 UTC")
    def test_a_signed_payload_of_an_unknown_version_is_refused(self):
        with self.assertRaisesMessage(PermissionDenied, "onbekend formaat"):
            verify_qr_payload(self.signed(version=3))

    @freeze_time("2026-07-23 12:00:05 UTC")
    def test_an_old_window_is_refused_even_when_signed(self):
        window = int(datetime.now(UTC).timestamp()) // 20
        with self.assertRaisesMessage(PermissionDenied, "verlopen"):
            verify_qr_payload(self.signed(window=window - 1))

    @freeze_time("2026-07-23 12:00:05 UTC")
    def test_the_code_is_short(self):
        token, _ = issue_qr_payload(self.Kiosk())
        self.assertLessEqual(len(token), 58)

    def test_a_token_with_a_foreign_signature_is_invalid(self):
        with self.assertRaisesMessage(PermissionDenied, "ongeldig"):
            verify_qr_payload("eyJ2IjoxfQ:1t0000:verkeerd")


@override_settings(NFC_MASTER_KEY="11" * 32)
class NFCTapRefusalTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.key = passkey(self.volunteer)
        self.place = location()
        self.tag = NFCTag.objects.create(
            name="Poort", location=self.place, uid=UID, encrypted_key=encrypt_tag_key(TAG_KEY, uid=UID),
        )
        self.client.force_login(self.volunteer)

    def tap(self, counter, *, uid=UID, mac=None, ctr=None):
        return self.client.get(reverse("nfc_tap"), {
            "uid": uid,
            "ctr": ctr if ctr is not None else f"{counter:06X}",
            "cmac": mac if mac is not None else ntag_sdm_mac(TAG_KEY, uid, counter).hex(),
        })

    def test_an_unknown_sticker_is_refused_and_the_refusal_survives_the_rollback(self):
        response = self.tap(1, uid="04AAAAAAAAAAAA")
        self.assertContains(response, "niet bekend", status_code=403)
        self.assertFalse(AttendanceProof.objects.exists())
        event = AuditEvent.objects.get(action="nfc.unknown_rejected")
        self.assertEqual(event.details["uid"], "04AAAAAAAAAAAA")

    def test_a_malformed_counter_is_refused_before_anything_is_looked_up(self):
        for ctr in ("", "00001", "0000001", "00000G", "-00001"):
            with self.subTest(ctr=ctr):
                self.assertEqual(self.tap(1, ctr=ctr).status_code, 403)
        self.tag.refresh_from_db()
        self.assertEqual(self.tag.last_counter, 0)
        self.assertFalse(AttendanceProof.objects.exists())

    def test_a_forged_mac_does_not_advance_the_counter(self):
        response = self.tap(5, mac="not-hex")
        self.assertContains(response, "handtekening", status_code=403)
        self.tag.refresh_from_db()
        self.assertEqual(self.tag.last_counter, 0)
        self.assertTrue(AuditEvent.objects.filter(action="nfc.mac_rejected").exists())
        # De echte tap met dezelfde teller werkt daarna nog gewoon.
        self.assertEqual(self.tap(5).status_code, 302)

    def test_a_gap_in_the_counter_is_recorded_on_the_proof(self):
        self.tap(1)
        with freeze_time(timezone.now() + timedelta(minutes=3)):
            self.tap(9)
        proof = AttendanceProof.objects.get(counter=9)
        self.assertEqual(proof.counter_gap, 8)
        self.assertGreaterEqual(proof.idle_seconds, 179)

    def test_a_tag_reprovisioned_after_the_tap_invalidates_the_proof(self):
        self.tap(1)
        proof = AttendanceProof.objects.get()
        NFCTag.objects.filter(pk=self.tag.pk).update(key_generation=self.tag.key_generation + 1)
        mark_recent(self.client, self.key, purpose=f"clock:{proof.pk}")
        response = self.client.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": "k1"})
        self.assertContains(response, "opnieuw ingesteld", status_code=403)
        self.assertFalse(TimeEntry.objects.exists())

    @override_settings(NFC_TAP_FRESH_MINUTES=120)
    def test_a_stale_tap_at_clock_out_sends_the_entry_to_review(self):
        start = timezone.now() - timedelta(hours=10)
        with freeze_time(start):
            self.tap(1)
            proof = AttendanceProof.objects.get(counter=1)
            mark_recent(self.client, self.key, purpose=f"clock:{proof.pk}")
            self.client.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": "in"})
        with freeze_time(start + timedelta(hours=4)):
            self.tap(2)
            proof = AttendanceProof.objects.get(counter=2)
            mark_recent(self.client, self.key, purpose=f"clock:{proof.pk}")
            self.client.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": "out"})
        entry = TimeEntry.objects.get()
        self.assertIsNotNone(entry.ended_at)
        self.assertIn("nfc_na_stilte", entry.risks)
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertIsNone(entry.approved_at)

    def test_a_clock_in_only_sticker_refuses_a_second_clock_in(self):
        NFCTag.objects.filter(pk=self.tag.pk).update(clock_mode=ClockMode.CLOCK_IN)
        for counter, key in ((1, "a"), (2, "b")):
            self.tap(counter)
            proof = AttendanceProof.objects.get(counter=counter)
            mark_recent(self.client, self.key, purpose=f"clock:{proof.pk}")
            response = self.client.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": key})
        self.assertContains(response, "al ingeklokt", status_code=403)
        self.assertEqual(TimeEntry.objects.count(), 1)
        # Het geweigerde bewijs is niet verbruikt.
        self.assertIsNone(AttendanceProof.objects.get(counter=2).consumed_at)

    def test_a_clock_out_only_sticker_refuses_without_an_open_entry(self):
        NFCTag.objects.filter(pk=self.tag.pk).update(clock_mode=ClockMode.CLOCK_OUT)
        self.tap(1)
        proof = AttendanceProof.objects.get()
        mark_recent(self.client, self.key, purpose=f"clock:{proof.pk}")
        response = self.client.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": "k"})
        self.assertContains(response, "geen actieve registratie", status_code=403)
        self.assertFalse(TimeEntry.objects.exists())

    def test_a_proof_claimed_by_another_account_cannot_be_used(self):
        self.tap(1)
        proof = AttendanceProof.objects.get()
        other = user(username="ander", full_name="Anne Ander")
        AttendanceProof.objects.filter(pk=proof.pk).update(user=other)
        mark_recent(self.client, self.key, purpose=f"clock:{proof.pk}")
        response = self.client.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": "k"})
        self.assertContains(response, "ander account", status_code=403)
        self.assertFalse(TimeEntry.objects.exists())

    # Twee taps direct na elkaar zouden als dubbele scan gelden (2.0).
    @override_settings(DOUBLE_SCAN_SECONDS=0)
    def test_without_passkey_policy_a_clock_out_is_recorded_as_session_assurance(self):
        platform = PlatformSettings.current()
        platform.passkey_policy = PlatformSettings.PasskeyPolicy.DISABLED
        platform.save()
        for counter in (1, 2):
            self.tap(counter)
            proof = AttendanceProof.objects.get(counter=counter)
            self.client.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": f"k{counter}"})
        entry = TimeEntry.objects.get()
        self.assertIsNotNone(entry.ended_at)
        self.assertEqual(entry.assurance, TimeEntry.Assurance.SESSION)
        self.assertIsNone(entry.submitted_by_passkey)

    def test_a_clock_action_without_idempotency_key_is_a_client_error(self):
        self.tap(1)
        proof = AttendanceProof.objects.get()
        mark_recent(self.client, self.key, purpose=f"clock:{proof.pk}")
        response = self.client.post(reverse("clock_action"), {"proof_id": proof.pk})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(TimeEntry.objects.exists())
        self.assertIsNone(AttendanceProof.objects.get().consumed_at)


class KioskQRRefusalTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.place = location()
        self.kiosk = Kiosk.objects.create(name="Kiosk", location=self.place, credential_hash="ingesteld")
        self.client.force_login(self.volunteer)

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_a_code_of_a_deleted_kiosk_is_unknown(self):
        token, _ = issue_qr_payload(self.kiosk)
        self.kiosk.delete()
        response = self.client.get(reverse("qr_scan"), {"code": token})
        self.assertContains(response, "niet bekend", status_code=403)
        self.assertFalse(AttendanceProof.objects.exists())

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_a_code_from_before_a_configuration_change_is_refused(self):
        token, _ = issue_qr_payload(self.kiosk)
        Kiosk.objects.filter(pk=self.kiosk.pk).update(clock_mode=ClockMode.CLOCK_OUT)
        response = self.client.get(reverse("qr_scan"), {"code": token})
        self.assertContains(response, "kioskconfiguratie is gewijzigd", status_code=403)

        other = location("Bar")
        token, _ = issue_qr_payload(Kiosk.objects.get(pk=self.kiosk.pk))
        Kiosk.objects.filter(pk=self.kiosk.pk).update(location=other)
        response = self.client.get(reverse("qr_scan"), {"code": token})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AttendanceProof.objects.exists())

    @freeze_time("2026-07-23 12:00:01 UTC", tick=True)
    def test_one_qr_window_clocks_once_even_when_scanned_twice_before_login(self):
        # Anoniem kan dezelfde code twee bewijzen opleveren: er is nog geen
        # account om ze aan te koppelen. Pas bij het verbruiken krijgen ze een
        # eigenaar, en daar mag hetzelfde venster maar één keer tellen.
        key = passkey(self.volunteer)
        browser = Client()
        token, _ = issue_qr_payload(self.kiosk)
        browser.get(reverse("qr_scan"), {"code": token})
        browser.get(reverse("qr_scan"), {"code": token})
        first, second = AttendanceProof.objects.order_by("created_at")
        browser.post(reverse("login"), {"username": self.volunteer.username,
                                        "password": "een-veilig-testwachtwoord"})
        mark_recent(browser, key, purpose=f"clock:{first.pk}")
        browser.post(reverse("clock_action"), {"proof_id": first.pk, "idempotency_key": "eerste"})
        entry = TimeEntry.objects.get()
        self.assertIsNone(entry.ended_at)

        mark_recent(browser, key, purpose=f"clock:{second.pk}")
        response = browser.post(reverse("clock_action"), {"proof_id": second.pk, "idempotency_key": "tweede"})
        self.assertContains(response, "al gebruikt", status_code=403)
        entry.refresh_from_db()
        self.assertIsNone(entry.ended_at, "het uitklokken is mee teruggedraaid")
        self.assertIsNone(AttendanceProof.objects.get(pk=second.pk).consumed_at)


@override_settings(NFC_MASTER_KEY="22" * 32)
class ProvisioningApiRefusalTests(TestCase):
    def setUp(self):
        self.admin = user(username="beheer", full_name="Bea Beheer", is_volunteer=False, is_admin=True)
        self.place = location()
        self.tag = NFCTag.objects.create(name="Nieuwe sticker", location=self.place)
        self.raw = "instel-token-" + "x" * 20
        TagProvisioningToken.objects.create(
            token_hash=hash_token(self.raw), tag=self.tag, created_by=self.admin,
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.api = Client()

    def claim(self, uid=UID, token=None, body=None):
        data = body if body is not None else json.dumps({"token": token or self.raw, "uid": uid})
        return self.api.post(reverse("tag_provision_api"), data=data, content_type="application/json")

    def validate(self, counter, *, key=None, uid=UID, token=None, cmac=None):
        mac = cmac if cmac is not None else ntag_sdm_mac(key, uid, counter).hex()
        return self.api.post(reverse("tag_validate_api"), data=json.dumps({
            "token": token or self.raw, "uid": uid, "counter": counter, "cmac": mac,
        }), content_type="application/json")

    def test_malformed_claims_are_bad_requests(self):
        for body in ("geen json", json.dumps({"token": self.raw}), json.dumps([1, 2]),
                     json.dumps({"token": self.raw, "uid": "0490A1"}),
                     json.dumps({"token": self.raw, "uid": "ZZ90A1B2C3D480"})):
            with self.subTest(body=body):
                self.assertEqual(self.claim(body=body).status_code, 400)
        self.assertFalse(TagProvisioningToken.objects.filter(used_at__isnull=False).exists())

    def test_an_unknown_or_expired_token_is_refused(self):
        self.assertEqual(self.claim(token="iets-anders").status_code, 403)
        TagProvisioningToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.claim().status_code, 403)

    def test_a_token_of_a_demoted_admin_is_refused(self):
        user(username="tweede", full_name="Twee Beheer", is_volunteer=False, is_admin=True)
        self.admin.is_admin = False
        self.admin.save()
        self.assertEqual(self.claim().status_code, 403)

    def test_a_chip_that_already_belongs_to_another_sticker_is_refused(self):
        NFCTag.objects.create(name="Bestaande", location=self.place, uid=UID,
                              encrypted_key=encrypt_tag_key(TAG_KEY, uid=UID))
        response = self.claim()
        self.assertContains(response, "hoort al bij iets anders", status_code=409)
        self.tag.refresh_from_db()
        self.assertFalse(self.tag.uid)

    def test_a_configured_sticker_cannot_be_rewritten_onto_another_chip(self):
        NFCTag.objects.filter(pk=self.tag.pk).update(uid=UID, encrypted_key=encrypt_tag_key(TAG_KEY, uid=UID))
        response = self.claim(uid="04BBBBBBBBBBBB")
        self.assertContains(response, "hoort niet bij dit beheerrecord", status_code=409)

    def test_a_claimed_session_cannot_switch_to_another_chip(self):
        self.assertEqual(self.claim().status_code, 200)
        response = self.claim(uid="04BBBBBBBBBBBB")
        self.assertEqual(response.status_code, 409)
        self.assertIn("oorspronkelijke fysieke chip", response.json()["error"])

    def test_the_test_tap_must_carry_the_new_key_and_a_positive_counter(self):
        claim = self.claim().json()
        new_key = base64.b64decode(claim["key"])
        self.assertFalse(claim["completed"])
        self.assertTrue(claim["factory_keys"])

        self.assertEqual(self.validate(1, key=TAG_KEY).status_code, 403, "oude/fabriekssleutel")
        self.assertEqual(self.validate(0, key=new_key).status_code, 403, "teller 0 is geen echte tap")
        self.tag.refresh_from_db()
        self.assertFalse(self.tag.active)
        self.assertFalse(self.tag.uid)

        self.assertEqual(self.validate(3, key=new_key).json(), {"ok": True, "tag_id": str(self.tag.pk)})
        self.tag.refresh_from_db()
        self.assertTrue(self.tag.active)
        self.assertEqual((self.tag.uid, self.tag.last_counter), (UID, 3))

        # Een herhaling van precies dezelfde proeftap is idempotent; een
        # andere tap op een afgeronde instelling niet.
        self.assertTrue(self.validate(3, key=new_key).json()["ok"])
        response = self.validate(4, key=new_key)
        self.assertEqual(response.status_code, 409)
        self.assertIn("al afgerond", response.json()["error"])

    def test_malformed_test_taps_are_bad_requests(self):
        self.claim()
        for payload in ({"uid": UID, "counter": 1, "cmac": "00" * 8},
                        {"token": self.raw, "uid": UID, "counter": 0x1000000, "cmac": "00" * 8},
                        {"token": self.raw, "uid": UID, "counter": "een", "cmac": "00" * 8},
                        {"token": self.raw, "uid": UID, "counter": 1, "cmac": "geen-hex"},
                        {"token": self.raw, "uid": "04", "counter": 1, "cmac": "00" * 8}):
            with self.subTest(payload=payload):
                response = self.api.post(reverse("tag_validate_api"), data=json.dumps(payload),
                                         content_type="application/json")
                self.assertEqual(response.status_code, 400)

    def test_a_test_tap_before_the_claim_or_for_another_chip_is_refused(self):
        self.assertEqual(self.validate(1, key=TAG_KEY).status_code, 403)
        self.claim()
        self.assertEqual(self.validate(1, key=TAG_KEY, uid="04BBBBBBBBBBBB").status_code, 403)
