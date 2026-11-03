import json
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import (
    AttendanceProof,
    AuditEvent,
    ClockMode,
    CreditRule,
    CreditType,
    Kiosk,
    Location,
    NFCTag,
    Shift,
    TagProvisioningToken,
    TimeEntry,
    User,
    VolunteerBadge,
)
from uren.risk import detect_signals
from uren.views import CLEAN_APPROVAL_SOURCES
from uren.security import (
    decrypt_tag_key,
    encrypt_tag_key,
    hash_token,
    kiosk_binding,
    ntag_sdm_mac,
)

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
        # Wie al een geldig pasje heeft, staat niet meer in de keuzelijst; een
        # geforceerde keuze wordt geweigerd en er komt geen tweede pasje bij.
        self.assertTrue(response.context["form"].errors.get("user"))
        self.assertEqual(VolunteerBadge.objects.count(), 1)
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

    def test_the_revoke_form_asks_for_a_reason(self):
        mark_recent(self.client, self.key)
        self.issue()
        response = self.client.get(reverse("admin_badges"))
        badge = VolunteerBadge.objects.get()
        self.assertContains(response, f'action="{reverse("badge_revoke", args=[badge.pk])}"', html=False)
        self.assertContains(
            response,
            f'<input id="reden-{badge.pk}" type="text" name="reason" maxlength="200" required',
            html=False,
        )
        self.assertContains(response, f'<label for="reden-{badge.pk}">Reden</label>', html=False)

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
            "<strong>Nog geen pasjes</strong>",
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
        self.assertContains(response, "Een pasje werkt bij het QR-scherm op de locatie")
        for verklikker in ("geldig", "ongeldig", "ingetrokken", "onbekend"):
            with self.subTest(verklikker=verklikker):
                self.assertNotContains(response, verklikker)


class BadgeTapTests(TestCase):
    """De tap zelf: dezelfde vier controles als bij een sticker, plus het account."""

    def setUp(self):
        self.volunteer = user(full_name="Hanna Handmatig")
        self.location = location("Ingang")
        self.kiosk = Kiosk.objects.create(
            name="Leesstation",
            location=self.location,
            reads_badges=True,
            credential_hash=hash_token("apparaatsleutel"),
            enrolled_at=timezone.now(),
        )
        self.badge_key = b"\x11" * 16
        self.badge = VolunteerBadge.objects.create(
            user=self.volunteer,
            label="Pasje 001",
            uid=UID,
            encrypted_key=encrypt_tag_key(self.badge_key, uid=UID),
            configured_at=timezone.now(),
        )

    def tap(self, counter=5, *, key=None, uid=UID, credential="apparaatsleutel"):
        mac = ntag_sdm_mac(key or self.badge_key, uid, counter).hex()
        return self.client.post(
            reverse("kiosk_badge_api", args=[self.kiosk.pk]),
            data=json.dumps({"uid": uid, "ctr": f"{counter:06X}", "cmac": mac}),
            content_type="application/json",
            headers={"authorization": "Bearer apparaatsleutel"}
            if credential
            else {},
        )

    def test_a_valid_tap_becomes_a_proof(self):
        response = self.tap()
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["name"], "Hanna")
        self.assertEqual(payload["location"], "Ingang")
        proof = AttendanceProof.objects.get()
        self.assertEqual(proof.source, AttendanceProof.Source.BADGE)
        self.assertEqual(proof.user, self.volunteer)
        self.assertEqual(proof.badge, self.badge)
        self.assertEqual(proof.kiosk, self.kiosk)
        self.assertEqual(proof.location, self.location)
        self.badge.refresh_from_db()
        self.assertEqual(self.badge.last_counter, 5)
        self.assertTrue(AuditEvent.objects.filter(action="badge.tap_bound").exists())

    def test_the_proof_is_bound_to_the_reader_and_not_to_a_session(self):
        self.tap()
        proof = AttendanceProof.objects.get()
        self.assertEqual(proof.session_key_hash, kiosk_binding(self.kiosk))

    def test_a_replayed_counter_is_refused(self):
        self.tap(counter=5)
        response = self.tap(counter=5)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            AuditEvent.objects.filter(action="badge.replay_rejected").exists()
        )

    def test_a_lower_counter_is_refused(self):
        self.tap(counter=9)
        self.assertEqual(self.tap(counter=8).status_code, 403)

    def test_a_wrong_signature_is_refused(self):
        response = self.tap(key=b"\x22" * 16)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            AuditEvent.objects.filter(action="badge.mac_rejected").exists()
        )
        self.badge.refresh_from_db()
        self.assertEqual(self.badge.last_counter, 0)

    def test_an_unknown_badge_is_refused(self):
        response = self.tap(uid="04FFFFFFFFFF80")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            AuditEvent.objects.filter(action="badge.unknown_rejected").exists()
        )

    def test_a_revoked_badge_is_refused(self):
        self.badge.revoked_at = timezone.now()
        self.badge.active = False
        self.badge.save(update_fields=("revoked_at", "active"))
        response = self.tap()
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            AuditEvent.objects.filter(action="badge.revoked_rejected").exists()
        )

    def test_a_blocked_account_cannot_clock_with_a_badge(self):
        self.volunteer.status = User.Status.BLOCKED
        self.volunteer.save(update_fields=("status",))
        response = self.tap()
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="badge.inactive_account_rejected"
            ).exists()
        )
        self.assertFalse(AttendanceProof.objects.exists())

    def test_every_refusal_says_the_same_thing(self):
        # Wie een gevonden pasje probeert, hoort niet te leren waaróm het niet
        # werkt. Het auditlog kent het verschil wel.
        teksten = {self.tap(uid="04FFFFFFFFFF80").json()["error"]}
        teksten.add(self.tap(key=b"\x22" * 16).json()["error"])
        self.badge.revoked_at = timezone.now()
        self.badge.save(update_fields=("revoked_at",))
        teksten.add(self.tap().json()["error"])
        self.assertEqual(len(teksten), 1)

    def test_a_reader_without_the_flag_refuses(self):
        self.kiosk.reads_badges = False
        self.kiosk.save(update_fields=("reads_badges",))
        self.assertEqual(self.tap().status_code, 403)
        self.assertFalse(AttendanceProof.objects.exists())

    def test_a_revoked_reader_refuses(self):
        self.kiosk.revoked_at = timezone.now()
        self.kiosk.save(update_fields=("revoked_at",))
        self.assertEqual(self.tap().status_code, 403)

    def test_without_the_device_credential_nothing_happens(self):
        response = self.client.post(
            reverse("kiosk_badge_api", args=[self.kiosk.pk]),
            data=json.dumps({"uid": UID, "ctr": "000005", "cmac": "00"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AttendanceProof.objects.exists())

    def test_a_malformed_request_is_a_bad_request(self):
        response = self.client.post(
            reverse("kiosk_badge_api", args=[self.kiosk.pk]),
            data=json.dumps({"uid": "kort", "ctr": "zz", "cmac": ""}),
            content_type="application/json",
            headers={"authorization": "Bearer apparaatsleutel"},
        )
        self.assertEqual(response.status_code, 400)


class BadgeClockTests(TestCase):
    """Klokken met een pasje: werkplek, goedkeuring en het scherm."""

    def setUp(self):
        self.volunteer = user(full_name="Hanna Handmatig")
        self.entrance = location("Ingang")
        self.kiosk = Kiosk.objects.create(
            name="Leesstation",
            location=self.entrance,
            reads_badges=True,
            credential_hash=hash_token("apparaatsleutel"),
            enrolled_at=timezone.now(),
        )
        self.badge_key = b"\x11" * 16
        self.badge = VolunteerBadge.objects.create(
            user=self.volunteer,
            label="Pasje 001",
            uid=UID,
            encrypted_key=encrypt_tag_key(self.badge_key, uid=UID),
            configured_at=timezone.now(),
        )
        self.counter = 0

    def tap(self):
        self.counter += 1
        mac = ntag_sdm_mac(self.badge_key, UID, self.counter).hex()
        return self.client.post(
            reverse("kiosk_badge_api", args=[self.kiosk.pk]),
            data=json.dumps(
                {"uid": UID, "ctr": f"{self.counter:06X}", "cmac": mac}
            ),
            content_type="application/json",
            headers={"authorization": "Bearer apparaatsleutel"},
        )

    def choose(self, proof, location_obj):
        return self.client.post(
            reverse("kiosk_badge_location_api", args=[self.kiosk.pk]),
            data=json.dumps({"proof": proof, "location": location_obj.pk}),
            content_type="application/json",
            headers={"authorization": "Bearer apparaatsleutel"},
        )

    def age_last_entry(self):
        """Zet de begintijd een uur terug.

        Zo is de koeltijd voorbij zonder de klok te manipuleren, en duurt de
        registratie precies een uur zodra hij wordt afgesloten.
        """
        TimeEntry.objects.filter(volunteer=self.volunteer).update(
            started_at=timezone.now() - timedelta(hours=1)
        )

    def test_one_location_needs_no_extra_tap(self):
        payload = self.tap().json()
        self.assertEqual(payload["action"], "in")
        self.assertEqual(payload["location"], "Ingang")
        self.assertNotIn("needs_location", payload)
        entry = TimeEntry.objects.get()
        self.assertEqual(entry.source, TimeEntry.Source.BADGE)
        self.assertEqual(entry.assurance, TimeEntry.Assurance.BADGE)
        self.assertEqual(entry.start_location, self.entrance)

    def test_a_planned_shift_decides_the_location(self):
        bar = location("Bar")
        Shift.objects.create(
            volunteer=self.volunteer,
            location=bar,
            starts_at=timezone.now() - timedelta(minutes=5),
            ends_at=timezone.now() + timedelta(hours=4),
        )
        payload = self.tap().json()
        self.assertEqual(payload["location"], "Bar")
        self.assertEqual(TimeEntry.objects.get().start_location, bar)

    def test_without_a_shift_and_with_a_choice_the_screen_asks(self):
        bar = location("Bar")
        payload = self.tap().json()
        self.assertTrue(payload["needs_location"])
        self.assertEqual(
            {item["name"] for item in payload["locations"]}, {"Ingang", "Bar"}
        )
        self.assertFalse(TimeEntry.objects.exists())

        done = self.choose(payload["proof"], bar).json()
        self.assertEqual(done["action"], "in")
        self.assertEqual(done["location"], "Bar")
        self.assertEqual(TimeEntry.objects.get().start_location, bar)

    def test_clocking_out_never_asks(self):
        location("Bar")
        payload = self.tap().json()
        self.choose(payload["proof"], self.entrance)
        self.age_last_entry()
        out = self.tap().json()
        self.assertEqual(out["action"], "out")
        self.assertNotIn("needs_location", out)

    def test_badge_hours_are_approved_straight_away(self):
        self.tap()
        self.age_last_entry()
        self.tap()
        entry = TimeEntry.objects.get()
        self.assertEqual(entry.status, TimeEntry.Status.APPROVED)
        self.assertIsNone(entry.approved_by)
        self.assertIsNotNone(entry.approved_at)

    def test_the_screen_shows_hours_and_credits_on_the_way_out(self):
        tokens = CreditType.objects.get(key="munten")
        CreditRule.objects.create(
            credit_type=tokens,
            name="Munten per uur",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("2"),
        )
        self.tap()
        self.age_last_entry()
        payload = self.tap().json()
        self.assertEqual(payload["action"], "out")
        self.assertEqual(payload["name"], "Hanna")
        self.assertEqual(payload["duration"], "1 u")
        self.assertEqual(payload["period_total"], "1 u")
        self.assertEqual(
            payload["credits"], [{"name": "Munten", "balance": "2 munten"}]
        )

    def test_a_double_tap_does_not_undo_the_first(self):
        self.tap()
        second = self.tap()
        self.assertEqual(second.status_code, 409)
        self.assertIn("net al geklokt", second.json()["error"])
        self.assertEqual(
            TimeEntry.objects.filter(ended_at__isnull=True).count(), 1
        )

    def test_a_second_person_cannot_use_the_pending_choice(self):
        location("Bar")
        payload = self.tap().json()
        # Zonder apparaatsleutel komt de keuze niet binnen.
        response = self.client.post(
            reverse("kiosk_badge_location_api", args=[self.kiosk.pk]),
            data=json.dumps(
                {"proof": payload["proof"], "location": self.entrance.pk}
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    def test_a_used_proof_cannot_be_spent_twice(self):
        location("Bar")
        payload = self.tap().json()
        self.choose(payload["proof"], self.entrance)
        again = self.choose(payload["proof"], self.entrance)
        self.assertEqual(again.status_code, 403)
        self.assertEqual(TimeEntry.objects.count(), 1)

    def test_badge_hours_join_the_bulk_approval_sources(self):
        self.assertIn(TimeEntry.Source.BADGE, CLEAN_APPROVAL_SOURCES)


class BadgeReaderScreenTests(TestCase):
    """Het leesstation zelf: wat er op het scherm staat en wanneer."""

    def setUp(self):
        self.entrance = location("Ingang")
        self.kiosk = Kiosk.objects.create(
            name="Leesstation",
            location=self.entrance,
            credential_hash=hash_token("apparaatsleutel"),
            enrolled_at=timezone.now(),
        )

    def page(self):
        return self.client.get(reverse("kiosk_display", args=[self.kiosk.pk]))

    def test_without_the_reader_flag_the_panel_stays_away(self):
        response = self.page()
        self.assertNotContains(response, "data-badge-panel")
        self.assertNotContains(response, "Pasjeslezer starten")
        self.assertNotContains(response, "data-badge-tap-url")

    def test_with_the_flag_the_panel_and_the_endpoints_are_there(self):
        self.kiosk.reads_badges = True
        self.kiosk.save(update_fields=("reads_badges",))
        response = self.page()
        self.assertContains(response, "data-badge-panel")
        self.assertContains(response, "Pasjeslezer starten")
        self.assertContains(
            response, reverse("kiosk_badge_api", args=[self.kiosk.pk])
        )
        self.assertContains(
            response, reverse("kiosk_badge_location_api", args=[self.kiosk.pk])
        )
        # De uitnodiging staat in de pagina maar is verborgen tot de lezer draait.
        self.assertContains(response, "data-badge-hint hidden")

    def test_the_screen_never_carries_the_device_credential_in_the_markup(self):
        self.kiosk.reads_badges = True
        self.kiosk.save(update_fields=("reads_badges",))
        self.assertNotContains(self.page(), "apparaatsleutel")


class BadgeOnlyAccountTests(TestCase):
    """Accounts voor vrijwilligers zonder telefoon."""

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

    def set_roles(self, **overrides):
        data = {"volunteer": "on", "status": "active"}
        data.update(overrides)
        mark_recent(self.client, self.key)
        return self.client.post(
            reverse("account_activate", args=[self.volunteer.pk]), data
        )

    def test_marking_an_account_badge_only_takes_away_the_password(self):
        self.assertTrue(self.volunteer.has_usable_password())
        self.set_roles(badge_only="on")
        self.volunteer.refresh_from_db()
        self.assertTrue(self.volunteer.badge_only)
        self.assertFalse(self.volunteer.has_usable_password())
        self.assertTrue(
            AuditEvent.objects.filter(action="account.badge_only_updated").exists()
        )

    def test_such_an_account_cannot_log_in(self):
        self.set_roles(badge_only="on")
        self.client.logout()
        self.assertFalse(
            self.client.login(
                username=self.volunteer.username,
                password="een-veilig-testwachtwoord",
            )
        )

    def test_such_an_account_still_counts_as_an_active_volunteer(self):
        self.set_roles(badge_only="on")
        self.volunteer.refresh_from_db()
        self.assertTrue(self.volunteer.is_active_operator)
        self.assertTrue(self.volunteer.is_volunteer)

    def test_a_controller_or_admin_cannot_be_badge_only(self):
        response = self.set_roles(badge_only="on", controller="on")
        self.assertRedirects(response, reverse("admin_accounts"))
        self.volunteer.refresh_from_db()
        self.assertFalse(self.volunteer.badge_only)
        self.assertTrue(self.volunteer.has_usable_password())

    def test_switching_it_off_leaves_the_password_unusable(self):
        # Bewust: er is geen wachtwoord om naar terug te keren. De beheerder
        # gebruikt daarvoor het gewone wachtwoordherstel.
        self.set_roles(badge_only="on")
        self.set_roles()
        self.volunteer.refresh_from_db()
        self.assertFalse(self.volunteer.badge_only)
        self.assertFalse(self.volunteer.has_usable_password())


class BadgeCleanupTests(TestCase):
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
        self.badge = VolunteerBadge.objects.create(
            user=self.volunteer,
            label="Pasje 001",
            uid=UID,
            encrypted_key=encrypt_tag_key(b"\x11" * 16, uid=UID),
            configured_at=timezone.now(),
        )

    def test_deleting_an_account_makes_the_badge_useless(self):
        mark_recent(self.client, self.key)
        self.client.post(reverse("account_delete", args=[self.volunteer.pk]))
        self.badge.refresh_from_db()
        self.assertFalse(self.badge.usable)
        self.assertIsNotNone(self.badge.deleted_at)
        self.assertIsNone(self.badge.uid)
        self.assertEqual(bytes(self.badge.encrypted_key), b"")
        self.assertEqual(self.badge.revoked_reason, "Account verwijderd")


class BadgeJumpSignalTests(TestCase):
    def setUp(self):
        self.volunteer = user(full_name="Hanna Handmatig")
        self.gate = location("Ingang")
        self.bar = location("Bar")
        self.badge = VolunteerBadge.objects.create(
            user=self.volunteer, label="Pasje 001", uid=UID
        )

    def proof(self, where, minutes_ago):
        moment = timezone.now() - timedelta(minutes=minutes_ago)
        proof = AttendanceProof.objects.create(
            source=AttendanceProof.Source.BADGE,
            session_key_hash="x" * 64,
            location=where,
            clock_mode="toggle",
            badge=self.badge,
            user=self.volunteer,
            counter=minutes_ago,
            expires_at=moment + timedelta(minutes=2),
        )
        AttendanceProof.objects.filter(pk=proof.pk).update(created_at=moment)
        return proof

    def signals(self):
        return [
            signal
            for signal in detect_signals()
            if signal.kind == "pasje_op_twee_plekken"
        ]

    def test_two_places_within_minutes_is_a_high_signal(self):
        self.proof(self.gate, 10)
        self.proof(self.bar, 8)
        signals = self.signals()
        self.assertEqual(len(signals), 1)
        self.assertTrue(signals[0].is_high)
        self.assertIn("Pasje 001", signals[0].detail)
        self.assertIn("Ingang", signals[0].detail)
        self.assertIn("Bar", signals[0].detail)

    def test_the_same_place_twice_is_normal(self):
        self.proof(self.gate, 10)
        self.proof(self.gate, 9)
        self.assertEqual(self.signals(), [])

    def test_enough_time_in_between_is_normal(self):
        self.proof(self.gate, 60)
        self.proof(self.bar, 10)
        self.assertEqual(self.signals(), [])


class BadgeClockOutLocationTests(TestCase):
    """Waar een uitklokking landt.

    De werkplek waar iemand wérkte staat op de begintijd; dat is wat een
    presentieronde gebruikt. Het uitklokken gebeurt bij het leesstation, en dat
    is wat de eindtijd hoort te zeggen.
    """

    def setUp(self):
        self.volunteer = user(full_name="Hanna Handmatig")
        self.entrance = location("Ingang")
        self.bar = location("Bar")
        self.kiosk = Kiosk.objects.create(
            name="Leesstation",
            location=self.entrance,
            reads_badges=True,
            credential_hash=hash_token("apparaatsleutel"),
            enrolled_at=timezone.now(),
        )
        self.badge_key = b"\x11" * 16
        self.badge = VolunteerBadge.objects.create(
            user=self.volunteer,
            label="Pasje 001",
            uid=UID,
            encrypted_key=encrypt_tag_key(self.badge_key, uid=UID),
            configured_at=timezone.now(),
        )
        Shift.objects.create(
            volunteer=self.volunteer,
            location=self.bar,
            starts_at=timezone.now() - timedelta(minutes=5),
            ends_at=timezone.now() + timedelta(hours=6),
        )
        self.counter = 0

    def tap(self):
        self.counter += 1
        mac = ntag_sdm_mac(self.badge_key, UID, self.counter).hex()
        return self.client.post(
            reverse("kiosk_badge_api", args=[self.kiosk.pk]),
            data=json.dumps(
                {"uid": UID, "ctr": f"{self.counter:06X}", "cmac": mac}
            ),
            content_type="application/json",
            headers={"authorization": "Bearer apparaatsleutel"},
        )

    def test_the_start_follows_the_shift_and_the_end_the_reader(self):
        self.tap()
        TimeEntry.objects.filter(volunteer=self.volunteer).update(
            started_at=timezone.now() - timedelta(hours=1)
        )
        out = self.tap().json()
        self.assertEqual(out["action"], "out")
        self.assertEqual(out["location"], "Ingang")
        entry = TimeEntry.objects.get()
        self.assertEqual(entry.start_location, self.bar)
        self.assertEqual(entry.end_location, self.entrance)

    def test_a_clock_out_only_reader_never_asks_for_a_location(self):
        Location.objects.create(name="Podium")
        self.kiosk.clock_mode = ClockMode.CLOCK_OUT
        self.kiosk.save(update_fields=("clock_mode",))
        Shift.objects.all().delete()
        response = self.tap()
        # Geen open registratie: de dienst is een fout van de vrijwilliger, geen
        # vraag om een werkplek.
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("needs_location", response.json())
