"""Weigerpaden van de WebAuthn-ceremonies.

Een passkey is de tweede sleutel onder elke beheerhandeling en elke
klokactie. Wat hier staat: een uitdaging die ontbreekt of verlopen is, een
koppel- of herstelsessie die onderweg vervalt, een tweede toestel zonder
bevestiging met het eerste, en een kapotte respons van de browser. Elk daarvan
hoort een nette weigering te geven en niets te registreren.
"""

import base64
import json
import time
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from uren.models import Passkey, PlatformSettings

from .factories import mark_recent, passkey, user


def registered(credential_id=b"nieuw-toestel"):
    return SimpleNamespace(credential_id=credential_id, credential_public_key=b"cose", sign_count=0)


class RegistrationRefusalTests(TestCase):
    def setUp(self):
        self.account = user(username="sleutelhouder")
        self.client.force_login(self.account)

    def complete(self, body=None):
        return self.client.post(
            reverse("passkey_registration_complete"),
            data=json.dumps(body if body is not None else {"credential": {}, "name": "Telefoon"}),
            content_type="application/json",
        )

    @patch("uren.webauthn.verify_registration_response", return_value=registered())
    def test_without_a_started_ceremony_nothing_is_registered(self, verify):
        response = self.complete()
        self.assertEqual(response.status_code, 400)
        self.assertIn("ontbreekt of is verlopen", response.json()["error"])
        verify.assert_not_called()
        self.assertFalse(Passkey.objects.exists())

    @override_settings(WEBAUTHN_CHALLENGE_SECONDS=60)
    @patch("uren.webauthn.verify_registration_response", return_value=registered())
    def test_an_expired_challenge_is_refused_and_cannot_be_reused(self, verify):
        self.client.post(reverse("passkey_registration_options"))
        session = self.client.session
        session["webauthn_registration_started_at"] = int(time.time()) - 61
        session.save()
        self.assertEqual(self.complete().status_code, 400)
        # De uitdaging is bij de weigering verbruikt; opnieuw proberen helpt niet.
        self.assertEqual(self.complete().status_code, 400)
        verify.assert_not_called()
        self.assertFalse(Passkey.objects.exists())

    @patch("uren.webauthn.verify_registration_response", return_value=registered())
    def test_a_second_device_needs_the_first_one_to_confirm(self, verify):
        passkey(self.account)
        # Zonder recente bevestiging geeft de server niet eens een uitdaging.
        self.assertEqual(self.client.post(reverse("passkey_registration_options")).status_code, 403)

        mark_recent(self.client, Passkey.objects.get(), purpose="passkey_management")
        self.assertEqual(self.client.post(reverse("passkey_registration_options")).status_code, 200)
        # Vervalt die bevestiging tussen start en afronding, dan stopt het daar.
        session = self.client.session
        session.pop("passkey_verified_at")
        session.save()
        response = self.complete()
        self.assertEqual(response.status_code, 400)
        verify.assert_not_called()
        self.assertEqual(Passkey.objects.count(), 1)

    @patch("uren.webauthn.verify_registration_response", return_value=registered())
    def test_a_pairing_session_that_expired_midway_registers_nothing(self, verify):
        source = passkey(self.account)
        mark_recent(self.client, source, purpose="passkey_management")
        self.client.post(reverse("passkey_registration_options"))
        session = self.client.session
        session["passkey_pairing_id"] = 999999
        session["passkey_pairing_until"] = int(time.time()) + 300
        session.save()
        response = self.complete()
        self.assertEqual(response.status_code, 400)
        self.assertIn("koppellink", response.json()["error"])
        self.assertEqual(Passkey.objects.count(), 1)

    @patch("uren.webauthn.verify_registration_response", return_value=registered())
    def test_a_recovery_session_that_expired_midway_registers_nothing(self, verify):
        self.client.post(reverse("passkey_registration_options"))
        session = self.client.session
        session["passkey_recovery_id"] = 999999
        session["passkey_recovery_until"] = int(time.time()) + 300
        session.save()
        response = self.complete()
        self.assertEqual(response.status_code, 400)
        self.assertIn("herstelsessie", response.json()["error"])
        self.assertFalse(Passkey.objects.exists())

    def test_a_malformed_request_body_is_a_bad_request(self):
        self.client.post(reverse("passkey_registration_options"))
        for body in ("geen json", json.dumps({"name": "zonder credential"})):
            with self.subTest(body=body):
                self.client.post(reverse("passkey_registration_options"))
                response = self.client.post(reverse("passkey_registration_complete"), data=body,
                                            content_type="application/json")
                self.assertEqual(response.status_code, 400)
        self.assertFalse(Passkey.objects.exists())


class AuthenticationRefusalTests(TestCase):
    def setUp(self):
        self.account = user(username="bevestiger")
        self.client.force_login(self.account)

    def start(self, purpose="privileged"):
        return self.client.post(reverse("passkey_authentication_options"),
                                data=json.dumps({"purpose": purpose}), content_type="application/json")

    def finish(self, credential):
        return self.client.post(reverse("passkey_authentication_complete"),
                                data=json.dumps({"credential": credential}), content_type="application/json")

    def test_without_an_active_passkey_there_is_nothing_to_confirm_with(self):
        response = self.start()
        self.assertEqual(response.status_code, 403)
        self.assertIn("Registreer eerst", response.json()["error"])

    def test_when_the_policy_asks_nothing_the_browser_is_told_so(self):
        platform = PlatformSettings.current()
        platform.passkey_policy = PlatformSettings.PasskeyPolicy.DISABLED
        platform.save()
        self.assertEqual(self.start("manual:new").json(), {"ok": True, "passkey_required": False})
        # Beheer van passkeys blijft ook dan beschermd.
        self.assertEqual(self.start("passkey_management").status_code, 403)

    def test_an_unknown_credential_is_refused(self):
        passkey(self.account)
        self.start()
        response = self.finish({"rawId": base64.urlsafe_b64encode(b"onbekend").decode().rstrip("=")})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("passkey_verified_at", self.client.session)

    def test_a_forged_assertion_for_a_known_credential_is_refused(self):
        key = passkey(self.account)
        self.start()
        raw_id = base64.urlsafe_b64encode(bytes(key.credential_id)).decode().rstrip("=")
        response = self.finish({"rawId": raw_id, "id": raw_id, "type": "public-key",
                                "response": {"clientDataJSON": "e30", "authenticatorData": "AA",
                                             "signature": "AA"}})
        self.assertEqual(response.status_code, 400)
        key.refresh_from_db()
        self.assertIsNone(key.last_used_at)
        self.assertNotIn("passkey_verified_at", self.client.session)


class MalformedCeremonyTests(TestCase):
    """Een kapotte respons is een kapot verzoek (400), geen serverfout.

    Een lijst, getal of tekst waar de browser een object stuurt, en een rawId
    die geen base64url-tekst is, liepen als TypeError of AttributeError door
    tot een 500.
    """

    def setUp(self):
        self.account = user(username="kapot")
        self.key = passkey(self.account)
        self.client.force_login(self.account)

    def post(self, name, body):
        return self.client.post(reverse(name), data=json.dumps(body), content_type="application/json")

    def test_a_malformed_registration_is_a_bad_request(self):
        mark_recent(self.client, self.key, purpose="passkey_management")
        for body in ([1], {"credential": ["lijst"]}, {"credential": 5}, {"credential": "geen-object"}):
            with self.subTest(body=body):
                self.client.post(reverse("passkey_registration_options"))
                response = self.post("passkey_registration_complete", body)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json()["ok"])
        self.assertEqual(Passkey.objects.count(), 1)

    def test_a_malformed_assertion_is_a_bad_request(self):
        for credential in ({"rawId": 12345}, {"rawId": None}, {"rawId": "!!niet base64!!"},
                           "geen-object", ["lijst"]):
            with self.subTest(credential=credential):
                self.post("passkey_authentication_options", {"purpose": "privileged"})
                response = self.post("passkey_authentication_complete", {"credential": credential})
                self.assertEqual(response.status_code, 400)
        response = self.post("passkey_authentication_complete", [1])
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("passkey_verified_at", self.client.session)
