import json

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import (
    AuditEvent,
    NFCTag,
    TagProvisioningToken,
    VolunteerBadge,
)
from uren.security import decrypt_tag_key, hash_token, ntag_sdm_mac

from .factories import location, mark_recent, passkey, user


UID = "04A1B2C3D4E580"


class BadgeAdminTests(TestCase):
    def setUp(self):
        self.volunteer = user(full_name="Hanna Handmatig")
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)

    def issue(self, **overrides):
        data = {"pasje-user": self.volunteer.pk, "pasje-label": "Pasje 001"}
        data.update(overrides)
        return self.client.post(reverse("admin_badges"), data)

    def test_admin_can_issue_a_badge(self):
        mark_recent(self.client, self.key)
        response = self.issue()
        self.assertRedirects(response, reverse("admin_badges"))
        badge = VolunteerBadge.objects.get()
        self.assertEqual(badge.user, self.volunteer)
        self.assertEqual(badge.created_by, self.admin)
        self.assertFalse(badge.usable)
        self.assertEqual(badge.status_label, "Nog niet beschreven")
        self.assertTrue(AuditEvent.objects.filter(action="badge.created").exists())

    def test_issuing_without_confirmation_is_refused(self):
        response = self.issue()
        self.assertEqual(response.status_code, 403)
        self.assertFalse(VolunteerBadge.objects.exists())

    def test_a_second_badge_for_the_same_person_is_refused(self):
        mark_recent(self.client, self.key)
        self.issue()
        mark_recent(self.client, self.key)
        response = self.issue(**{"pasje-label": "Pasje 002"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "heeft al een geldig pasje")
        self.assertEqual(VolunteerBadge.objects.count(), 1)

    def test_a_replacement_is_possible_after_revoking(self):
        mark_recent(self.client, self.key)
        self.issue()
        badge = VolunteerBadge.objects.get()
        mark_recent(self.client, self.key)
        self.client.post(
            reverse("badge_revoke", args=[badge.pk]), {"reason": "Kwijtgeraakt"}
        )
        badge.refresh_from_db()
        self.assertIsNotNone(badge.revoked_at)
        self.assertEqual(badge.revoked_reason, "Kwijtgeraakt")
        mark_recent(self.client, self.key)
        response = self.issue(**{"pasje-label": "Pasje 002"})
        self.assertRedirects(response, reverse("admin_badges"))
        self.assertEqual(VolunteerBadge.objects.count(), 2)

    def test_revoking_needs_a_reason(self):
        mark_recent(self.client, self.key)
        self.issue()
        badge = VolunteerBadge.objects.get()
        mark_recent(self.client, self.key)
        self.client.post(reverse("badge_revoke", args=[badge.pk]), {"reason": ""})
        badge.refresh_from_db()
        self.assertIsNone(badge.revoked_at)

    def test_deleting_keeps_the_record_but_clears_the_chip(self):
        mark_recent(self.client, self.key)
        self.issue()
        badge = VolunteerBadge.objects.get()
        badge.uid = UID
        badge.encrypted_key = b"x" * 20
        badge.save(update_fields=("uid", "encrypted_key"))
        mark_recent(self.client, self.key)
        self.client.post(reverse("badge_delete", args=[badge.pk]))
        badge.refresh_from_db()
        self.assertIsNotNone(badge.deleted_at)
        self.assertIsNone(badge.uid)
        self.assertEqual(bytes(badge.encrypted_key), b"")
        # Niet op de hele pagina toetsen: de flashmelding noemt het pasje ook.
        self.assertContains(
            self.client.get(reverse("admin_badges")),
            "Er is nog geen pasje uitgegeven.",
        )

    def test_the_suggested_label_skips_numbers_in_use(self):
        mark_recent(self.client, self.key)
        self.issue()
        response = self.client.get(reverse("admin_badges"))
        self.assertContains(response, "Pasje 002")

    def test_a_volunteer_cannot_reach_the_badge_administration(self):
        self.client.force_login(self.volunteer)
        self.assertEqual(
            self.client.get(reverse("admin_badges")).status_code, 403
        )


class BadgeProvisioningTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        self.badge = VolunteerBadge.objects.create(
            user=self.volunteer, label="Pasje 001"
        )

    def start(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("badge_provision_link", args=[self.badge.pk])
        )
        self.assertEqual(response.status_code, 200)
        token = TagProvisioningToken.objects.get(badge=self.badge)
        self.assertIsNone(token.tag)
        return response.json()

    def test_the_deep_link_has_the_same_shape_as_for_a_sticker(self):
        payload = self.start()
        self.assertIn("deep_link", payload)
        self.assertEqual(payload["link_type"], "custom_scheme")
        self.assertTrue(
            AuditEvent.objects.filter(action="badge.provisioning_started").exists()
        )

    def raw_token(self):
        """De beheerapp krijgt het onversleutelde token; de test maakt er zelf een."""
        raw = "test-token-voor-een-pasje"
        TagProvisioningToken.objects.all().delete()
        TagProvisioningToken.objects.create(
            token_hash=hash_token(raw),
            badge=self.badge,
            created_by=self.admin,
            expires_at=timezone.now() + timezone.timedelta(minutes=5),
        )
        return raw

    def test_the_app_receives_the_badge_landing_url(self):
        raw = self.raw_token()
        response = self.client.post(
            reverse("tag_provision_api"),
            data=json.dumps({"token": raw, "uid": UID}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn(reverse("badge_tap"), payload["sdm_url"])
        self.assertNotIn(reverse("nfc_tap"), payload["sdm_url"])
        self.assertEqual(payload["tag_id"], str(self.badge.pk))

    def test_a_chip_cannot_be_a_sticker_and_a_badge_at_once(self):
        NFCTag.objects.create(name="Bar", location=location(), uid=UID)
        raw = self.raw_token()
        response = self.client.post(
            reverse("tag_provision_api"),
            data=json.dumps({"token": raw, "uid": UID}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409)
        self.assertIn("iets anders", response.json()["error"])

    def test_a_test_tap_activates_the_badge(self):
        raw = self.raw_token()
        self.client.post(
            reverse("tag_provision_api"),
            data=json.dumps({"token": raw, "uid": UID}),
            content_type="application/json",
        )
        token = TagProvisioningToken.objects.get()
        badge_key = decrypt_tag_key(token.encrypted_new_key, uid=UID)
        counter = 1
        response = self.client.post(
            reverse("tag_validate_api"),
            data=json.dumps(
                {
                    "token": raw,
                    "uid": UID,
                    "counter": counter,
                    "cmac": ntag_sdm_mac(badge_key, UID, counter).hex(),
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.badge.refresh_from_db()
        self.assertEqual(self.badge.uid, UID)
        self.assertTrue(self.badge.usable)
        self.assertEqual(self.badge.last_counter, counter)
        self.assertTrue(
            AuditEvent.objects.filter(action="badge.test_tap_validated").exists()
        )

    def test_a_sticker_still_provisions_the_old_way(self):
        tag = NFCTag.objects.create(name="Bar", location=location())
        raw = "test-token-voor-een-sticker"
        TagProvisioningToken.objects.all().delete()
        TagProvisioningToken.objects.create(
            token_hash=hash_token(raw),
            tag=tag,
            created_by=self.admin,
            expires_at=timezone.now() + timezone.timedelta(minutes=5),
        )
        response = self.client.post(
            reverse("tag_provision_api"),
            data=json.dumps({"token": raw, "uid": UID}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(reverse("nfc_tap"), response.json()["sdm_url"])


class BadgeLandingPageTests(TestCase):
    def test_the_landing_page_is_no_oracle(self):
        response = self.client.get(reverse("badge_tap"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "leesstation")
        for verklikker in ("geldig", "ongeldig", "ingetrokken", "onbekend"):
            with self.subTest(verklikker=verklikker):
                self.assertNotContains(response, verklikker)
