from datetime import datetime, UTC
from cryptography.exceptions import InvalidTag
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.test import RequestFactory
from django.test import SimpleTestCase, override_settings
from freezegun import freeze_time
from uren.security import (
    decrypt_tag_key,
    encrypt_tag_key,
    issue_qr_payload,
    ntag_sdm_mac,
    verify_qr_payload,
)
from uren.middleware import TrustedProxyHeadersMiddleware, request_ip


@override_settings(NFC_MASTER_KEY="00" * 32)
class NFCCryptoTests(SimpleTestCase):
    def test_tag_key_round_trip_is_bound_to_uid(self):
        key = bytes.fromhex("00112233445566778899aabbccddeeff")
        encrypted = encrypt_tag_key(key, uid="0490A1B2C3D480")
        self.assertNotIn(key, encrypted)
        self.assertEqual(decrypt_tag_key(encrypted, uid="0490A1B2C3D480"), key)
        # De UID is authenticated data van AES-GCM; een andere UID moet de
        # ontsleuteling laten falen met precies deze fout.
        with self.assertRaises(InvalidTag):
            decrypt_tag_key(encrypted, uid="0490A1B2C3D481")

    def test_sdm_mac_is_deterministic_and_truncated(self):
        mac = ntag_sdm_mac(bytes(16), "0490A1B2C3D480", 42)
        self.assertEqual(len(mac), 8)
        self.assertEqual(mac, ntag_sdm_mac(bytes(16), "0490A1B2C3D480", 42))
        self.assertNotEqual(mac, ntag_sdm_mac(bytes(16), "0490A1B2C3D480", 43))

    def test_sdm_mac_matches_nxp_an12196_vector(self):
        # AN12196 rev. 2.0, section 3.4.4.2.1: zero file-read key,
        # UID 04DE5F1EACC040 and LSB counter 3D0000.
        self.assertEqual(
            ntag_sdm_mac(bytes(16), "04DE5F1EACC040", 0x3D).hex().upper(),
            "94EED9EE65337086",
        )


class QRSigningTests(SimpleTestCase):
    class Kiosk:
        pk = "a644d978-2e0d-4f71-a9fe-8e9b1c3a7090"
        location_id = 7
        clock_mode = "toggle"

    @freeze_time("2026-07-23 12:00:18 UTC")
    def test_scan_with_two_seconds_left_gets_accepted(self):
        token, payload = issue_qr_payload(self.Kiosk())
        self.assertEqual(payload["exp"] - int(datetime.now(UTC).timestamp()), 2)
        self.assertEqual(verify_qr_payload(token)["window"], payload["window"])

    @freeze_time("2026-07-23 12:00:18 UTC")
    def test_scan_within_the_grace_after_the_deadline_gets_accepted(self):
        token, payload = issue_qr_payload(self.Kiosk())
        with freeze_time("2026-07-23 12:00:22.900 UTC"):
            self.assertEqual(verify_qr_payload(token)["window"], payload["window"])

    @freeze_time("2026-07-23 12:00:18 UTC")
    def test_code_expires_when_the_grace_is_over(self):
        token, _ = issue_qr_payload(self.Kiosk())
        with freeze_time("2026-07-23 12:00:23 UTC"):
            with self.assertRaisesMessage(PermissionDenied, "verlopen"):
                verify_qr_payload(token)

    @freeze_time("2026-07-23 12:00:18 UTC")
    def test_a_code_from_a_future_window_is_refused(self):
        token, _ = issue_qr_payload(self.Kiosk())
        with freeze_time("2026-07-23 11:59:58 UTC"):
            with self.assertRaisesMessage(PermissionDenied, "tijdvenster"):
                verify_qr_payload(token)

    @freeze_time("2026-07-23 12:00:18 UTC")
    def test_tampered_code_is_rejected(self):
        token, _ = issue_qr_payload(self.Kiosk())
        with self.assertRaises(PermissionDenied):
            verify_qr_payload(token[:-1] + ("a" if token[-1] != "a" else "b"))


@override_settings(
    TRUST_PROXY_HEADERS=True,
    TRUSTED_PROXY_IPS=["172.18.0.1"],
    SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
)
class TrustedProxyHeaderTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @staticmethod
    def response(request):
        return JsonResponse(
            {"secure": request.is_secure(), "ip": request_ip(request)}
        )

    def test_configured_proxy_can_mark_request_secure(self):
        request = self.factory.get(
            "/",
            REMOTE_ADDR="172.18.0.1",
            HTTP_X_FORWARDED_PROTO="https",
            HTTP_X_FORWARDED_FOR="vervalst, 203.0.113.10",
        )
        response = TrustedProxyHeadersMiddleware(self.response)(request)
        self.assertJSONEqual(
            response.content,
            {"secure": True, "ip": "203.0.113.10"},
        )

    def test_direct_client_cannot_spoof_forwarded_headers(self):
        request = self.factory.get(
            "/",
            REMOTE_ADDR="198.51.100.20",
            HTTP_X_FORWARDED_PROTO="https",
            HTTP_X_FORWARDED_FOR="203.0.113.10",
        )
        response = TrustedProxyHeadersMiddleware(self.response)(request)
        self.assertJSONEqual(
            response.content,
            {"secure": False, "ip": "198.51.100.20"},
        )
