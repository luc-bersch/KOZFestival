"""Een klokpunt van aanmaken tot intrekken, via de beheerschermen.

Intrekken is de noodrem bij een gestolen tablet of een losgetrokken sticker.
Het moet direct werken: geen nieuwe QR-codes meer, geen instelsessie die nog
afgemaakt kan worden, en een bewijs dat vlak ervoor is gescand telt niet meer.
"""

import json
import re
from datetime import timedelta

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from uren.models import AttendanceProof, AuditEvent, Kiosk, NFCTag, TagProvisioningToken, TimeEntry
from uren.security import encrypt_tag_key, hash_token, ntag_sdm_mac

from .factories import location, mark_recent, passkey, user

TAG_KEY = bytes.fromhex("00112233445566778899aabbccddeeff")
UID = "0490A1B2C3D480"


class AdminDeviceMixin:
    def setUp(self):
        self.admin = user(username="beheer", full_name="Bea Beheer", is_volunteer=False, is_admin=True)
        self.key = passkey(self.admin)
        self.place = location()
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def forget_confirmation(self):
        session = self.client.session
        session.pop("passkey_verified_at", None)
        session.save()


class KioskLifecycleTests(AdminDeviceMixin, TestCase):
    def create_and_enroll(self):
        page = self.client.post(reverse("kiosk_create"), {
            "kiosk-name": "Tablet ingang", "kiosk-location": self.place.pk, "kiosk-clock_mode": "toggle",
        })
        self.assertEqual(page.status_code, 200)
        kiosk = Kiosk.objects.get(name="Tablet ingang")
        link = re.search(r"/kiosk/[0-9a-f-]+/enroll/[^\"<\s]+/", page.content.decode()).group(0)
        tablet = Client()
        enrolled = tablet.post(link)
        self.assertEqual(enrolled.status_code, 200)
        credential = enrolled.context["credential"]
        self.assertTrue(credential)
        # De koppellink werkt maar één keer.
        self.assertEqual(Client().post(link).status_code, 403)
        return kiosk, tablet, credential

    def qr(self, client, kiosk, credential):
        return client.get(reverse("kiosk_qr_api", args=[kiosk.pk]), HTTP_AUTHORIZATION=f"Bearer {credential}")

    def test_create_enroll_serve_and_revoke(self):
        kiosk, tablet, credential = self.create_and_enroll()
        served = self.qr(tablet, kiosk, credential)
        self.assertEqual(served.status_code, 200)
        self.assertIn("/bewijs/qr/?code=", served.json()["scan_url"])
        self.assertEqual(self.qr(tablet, kiosk, "verkeerd").status_code, 403)

        response = self.client.post(reverse("kiosk_revoke", args=[kiosk.pk]))
        self.assertRedirects(response, reverse("admin_devices"), fetch_redirect_response=False)
        kiosk.refresh_from_db()
        self.assertFalse(kiosk.active)
        self.assertEqual(kiosk.credential_hash, "")
        self.assertEqual(self.qr(tablet, kiosk, credential).status_code, 403)
        self.assertEqual(Client().get(reverse("kiosk_display", args=[kiosk.pk])).status_code, 404)
        self.assertTrue(AuditEvent.objects.filter(action="kiosk.revoked", target_id=str(kiosk.pk)).exists())

    def test_revoking_needs_a_fresh_confirmation(self):
        kiosk, tablet, credential = self.create_and_enroll()
        self.forget_confirmation()
        self.client.post(reverse("kiosk_revoke", args=[kiosk.pk]))
        kiosk.refresh_from_db()
        self.assertTrue(kiosk.active)
        self.assertEqual(self.qr(tablet, kiosk, credential).status_code, 200)

    def test_an_invalid_kiosk_form_creates_nothing(self):
        response = self.client.post(reverse("kiosk_create"), {"kiosk-name": "", "kiosk-location": ""}, follow=True)
        self.assertContains(response, "Controleer de gegevens van het QR-scherm")
        self.assertFalse(Kiosk.objects.exists())

    def test_an_expired_enrollment_link_is_refused(self):
        page = self.client.post(reverse("kiosk_create"), {
            "kiosk-name": "Laat", "kiosk-location": self.place.pk, "kiosk-clock_mode": "toggle",
        })
        link = re.search(r"/kiosk/[0-9a-f-]+/enroll/[^\"<\s]+/", page.content.decode()).group(0)
        Kiosk.objects.update(enrollment_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(Client().get(link).status_code, 403)
        self.assertIsNone(Kiosk.objects.get().enrolled_at)

    @override_settings(RATE_LIMIT_KIOSK_REFRESH=2)
    def test_a_kiosk_that_keeps_refreshing_is_slowed_down(self):
        kiosk, tablet, credential = self.create_and_enroll()
        self.assertEqual(self.qr(tablet, kiosk, credential).status_code, 200)
        self.assertEqual(self.qr(tablet, kiosk, credential).status_code, 200)
        self.assertEqual(self.qr(tablet, kiosk, credential).status_code, 429)

    def test_a_kiosk_on_a_disabled_location_serves_no_codes(self):
        kiosk, tablet, credential = self.create_and_enroll()
        self.place.active = False
        self.place.save(update_fields=("active",))
        self.assertEqual(self.qr(tablet, kiosk, credential).status_code, 403)

    def test_the_qr_image_needs_a_plausible_token(self):
        self.assertEqual(Client().get(reverse("kiosk_qr_image")).status_code, 400)
        self.assertEqual(Client().get(reverse("kiosk_qr_image"), {"data": "x" * 2049}).status_code, 400)
        self.assertEqual(Client().get(reverse("kiosk_qr_image"), {"data": "niet-ondertekend"}).status_code, 403)


@override_settings(NFC_MASTER_KEY="11" * 32)
class StickerLifecycleTests(AdminDeviceMixin, TestCase):
    def configured_tag(self):
        self.client.post(reverse("tag_create"), {
            "tag-name": "Poort noord", "tag-location": self.place.pk, "tag-clock_mode": "toggle",
        })
        tag = NFCTag.objects.get(name="Poort noord")
        self.assertTrue(AuditEvent.objects.filter(action="nfc.tag_created", target_id=str(tag.pk)).exists())
        NFCTag.objects.filter(pk=tag.pk).update(uid=UID, encrypted_key=encrypt_tag_key(TAG_KEY, uid=UID),
                                                configured_at=timezone.now())
        tag.refresh_from_db()
        return tag

    def test_an_invalid_sticker_form_creates_nothing(self):
        response = self.client.post(reverse("tag_create"), {"tag-name": ""}, follow=True)
        self.assertContains(response, "Controleer de gegevens van de NFC-sticker")
        self.assertFalse(NFCTag.objects.exists())

    def test_revoking_stops_taps_open_provisioning_and_already_scanned_proofs(self):
        tag = self.configured_tag()
        volunteer = user()
        volunteer_key = passkey(volunteer)
        phone = Client()
        phone.force_login(volunteer)
        mac = ntag_sdm_mac(TAG_KEY, UID, 1).hex()
        self.assertEqual(phone.get(reverse("nfc_tap"), {"uid": UID, "ctr": "000001", "cmac": mac}).status_code, 302)
        proof = AttendanceProof.objects.get()
        provisioning = TagProvisioningToken.objects.create(
            token_hash=hash_token("open-instelsessie"), tag=tag, created_by=self.admin,
            expires_at=timezone.now() + timedelta(minutes=5),
        )

        self.client.post(reverse("tag_revoke", args=[tag.pk]))
        tag.refresh_from_db()
        self.assertFalse(tag.active)
        self.assertIsNotNone(tag.revoked_at)
        provisioning.refresh_from_db()
        self.assertLessEqual(provisioning.expires_at, timezone.now())

        mark_recent(phone, volunteer_key, purpose=f"clock:{proof.pk}")
        response = phone.post(reverse("clock_action"), {"proof_id": proof.pk, "idempotency_key": "na-intrekken"})
        self.assertContains(response, "inmiddels ingetrokken", status_code=403)
        self.assertFalse(TimeEntry.objects.exists())

        mac = ntag_sdm_mac(TAG_KEY, UID, 2).hex()
        self.assertEqual(phone.get(reverse("nfc_tap"), {"uid": UID, "ctr": "000002", "cmac": mac}).status_code, 403)
        claim = Client().post(reverse("tag_provision_api"),
                              data=json.dumps({"token": "open-instelsessie", "uid": UID}),
                              content_type="application/json")
        self.assertEqual(claim.status_code, 403)

    def test_revoking_a_sticker_needs_a_fresh_confirmation(self):
        tag = self.configured_tag()
        self.forget_confirmation()
        self.client.post(reverse("tag_revoke", args=[tag.pk]))
        tag.refresh_from_db()
        self.assertTrue(tag.active)
        self.assertFalse(AuditEvent.objects.filter(action="nfc.tag_revoked").exists())
