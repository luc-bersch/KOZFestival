import base64
import json
from urllib.parse import parse_qs, urlparse
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from uren.models import (
    AuditEvent,
    Invitation,
    Kiosk,
    Location,
    NFCTag,
    PasskeyRecovery,
    User,
)
from uren.security import decrypt_tag_key, encrypt_tag_key, ntag_sdm_mac
from .factories import location, mark_recent, passkey, user


def provisioning_token(deep_link):
    """Het instelToken uit een deep link, ongeacht de vorm.

    Bij het custom scheme staat het token in de query, bij een geverifieerde
    App Link in het pad. Deze tests gaan over de instelvolgorde en horen niet
    om te vallen wanneer ANDROID_APP_LINK_ENABLED wisselt.
    """
    parsed = urlparse(deep_link)
    query = parse_qs(parsed.query)
    if "token" in query:
        return query["token"][0]
    return parsed.path.rstrip("/").rsplit("/", 1)[-1]


@override_settings(NFC_MASTER_KEY="22" * 32)
class DeviceProvisioningTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="deviceadmin",
            full_name="Demi Device",
            is_volunteer=False,
            is_admin=True,
        )
        self.key = passkey(self.admin)
        self.location = location()
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def test_admin_can_create_location_before_creating_devices(self):
        response = self.client.post(
            reverse("location_create"),
            {"location-name": "Werkplaats"},
        )
        self.assertRedirects(response, f"{reverse('admin_devices')}?tab=werkplekken")
        created = Location.objects.get(name="Werkplaats")
        self.assertTrue(created.active)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="location.created",
                target_id=str(created.pk),
            ).exists()
        )

    def test_location_form_requests_passkey_instead_of_ending_on_forbidden(self):
        session = self.client.session
        session.pop("passkey_verified_at", None)
        session.pop("passkey_id", None)
        session.pop("passkey_purpose", None)
        session.save()

        page = self.client.get(reverse("admin_devices"))
        self.assertContains(page, "data-requires-passkey", html=False)

        response = self.client.post(
            reverse("location_create"),
            {"location-name": "Zonder bevestiging"},
            follow=True,
        )
        self.assertRedirects(response, f"{reverse('admin_devices')}?tab=werkplekken")
        self.assertContains(response, "schermvergrendeling van je toestel")
        self.assertFalse(Location.objects.filter(name="Zonder bevestiging").exists())

    def test_disabling_location_in_use_requires_explicit_second_confirmation(self):
        kiosk = Kiosk.objects.create(
            name="Actief scherm",
            location=self.location,
        )
        edit_url = reverse("location_edit", args=[self.location.pk])
        page = self.client.get(edit_url)
        # Sinds 2.0: de bewerkpagina noemt de klokpunten die de werkplek
        # gebruiken; pas bij uitschakelen volgt de waarschuwing met tweede knop.
        self.assertContains(page, "In gebruik door QR-scherm ‘Actief scherm’.")
        self.assertNotContains(page, 'name="confirm_in_use"', html=False)

        first = self.client.post(
            edit_url,
            {"name": self.location.name},
        )
        self.assertEqual(first.status_code, 200)
        self.assertContains(first, "Klokpunten stoppen?")
        self.assertContains(first, "Daarna kan niemand meer klokken met QR-scherm ‘Actief scherm’.")
        self.assertContains(
            first,
            'type="submit" name="confirm_in_use" value="yes">Toch uitschakelen</button>',
            html=False,
        )
        self.location.refresh_from_db()
        self.assertTrue(self.location.active)

        confirmed = self.client.post(
            edit_url,
            {
                "name": self.location.name,
                "confirm_in_use": "yes",
            },
            follow=True,
        )
        self.assertRedirects(confirmed, f"{reverse('admin_devices')}?tab=werkplekken")
        self.assertContains(confirmed, "actieve klokpunten")
        self.location.refresh_from_db()
        kiosk.refresh_from_db()
        self.assertFalse(self.location.active)
        self.assertTrue(kiosk.active)

    def test_nfc_tag_stays_disabled_until_server_validates_test_tap(self):
        tag = NFCTag.objects.create(name="Nieuwe tag", location=self.location)
        link_response = self.client.post(reverse("tag_provision_link", args=[tag.pk]))
        deep_link = link_response.json()["deep_link"]
        token = provisioning_token(deep_link)
        uid = "0490A1B2C3D480"
        claim = self.client.post(
            reverse("tag_provision_api"),
            data=json.dumps({"token": token, "uid": uid}),
            content_type="application/json",
        )
        self.assertEqual(claim.status_code, 200)
        repeated_claim = self.client.post(
            reverse("tag_provision_api"),
            data=json.dumps({"token": token, "uid": uid}),
            content_type="application/json",
        )
        self.assertEqual(repeated_claim.status_code, 200)
        self.assertEqual(repeated_claim.json()["key"], claim.json()["key"])
        tag.refresh_from_db()
        self.assertFalse(tag.active)
        self.assertFalse(tag.encrypted_key)
        tag_key = base64.b64decode(claim.json()["key"])
        mac = ntag_sdm_mac(tag_key, uid, 1).hex()
        validation = self.client.post(
            reverse("tag_validate_api"),
            data=json.dumps(
                {"token": token, "uid": uid, "counter": 1, "cmac": mac}
            ),
            content_type="application/json",
        )
        self.assertEqual(validation.status_code, 200)
        tag.refresh_from_db()
        self.assertTrue(tag.active)
        self.assertEqual(tag.last_counter, 1)

    def test_reprovisioning_keeps_old_key_until_new_test_tap_succeeds(self):
        uid = "0490A1B2C3D480"
        old_key = bytes.fromhex("11" * 16)
        tag = NFCTag.objects.create(
            name="Bestaande tag",
            location=self.location,
            uid=uid,
            encrypted_key=encrypt_tag_key(old_key, uid=uid),
            configured_at=timezone.now(),
            key_version=4,
            last_counter=20,
        )
        link_response = self.client.post(reverse("tag_provision_link", args=[tag.pk]))
        token = provisioning_token(link_response.json()["deep_link"])
        claim = self.client.post(
            reverse("tag_provision_api"),
            data=json.dumps({"token": token, "uid": uid}),
            content_type="application/json",
        )
        self.assertEqual(base64.b64decode(claim.json()["current_key"]), old_key)
        new_key = base64.b64decode(claim.json()["key"])
        tag.refresh_from_db()
        self.assertEqual(decrypt_tag_key(tag.encrypted_key, uid=uid), old_key)
        self.assertFalse(tag.active)

        validation = self.client.post(
            reverse("tag_validate_api"),
            data=json.dumps(
                {
                    "token": token,
                    "uid": uid,
                    "counter": 21,
                    "cmac": ntag_sdm_mac(new_key, uid, 21).hex(),
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(validation.status_code, 200)
        tag.refresh_from_db()
        self.assertEqual(decrypt_tag_key(tag.encrypted_key, uid=uid), new_key)
        self.assertEqual(tag.key_version, 5)
        self.assertTrue(tag.active)

    def test_kiosk_enrollment_is_one_time(self):
        response = self.client.post(
            reverse("kiosk_create"),
            {
                "kiosk-name": "Tablet foyer",
                "kiosk-location": self.location.pk,
                "kiosk-clock_mode": "toggle",
            },
        )
        self.assertEqual(response.status_code, 200)
        kiosk = Kiosk.objects.get()
        link = response.context["device_url"]
        first = Client().get(urlparse(link).path)
        self.assertEqual(first.status_code, 200)
        self.assertIn("no-cache", first["Cache-Control"])
        self.assertIn("no-store", first["Cache-Control"])
        kiosk.refresh_from_db()
        self.assertFalse(kiosk.credential_hash)
        enrolled = Client().post(urlparse(link).path)
        self.assertEqual(enrolled.status_code, 200)
        self.assertIn("no-store", enrolled["Cache-Control"])
        kiosk.refresh_from_db()
        self.assertTrue(kiosk.credential_hash)
        second = Client().get(urlparse(link).path)
        self.assertEqual(second.status_code, 403)

    def test_reenrollment_revokes_old_credential_and_creates_new_link(self):
        kiosk = Kiosk.objects.create(
            name="Bestaand scherm",
            location=self.location,
            enrolled_at=timezone.now(),
            credential_hash="oud",
        )
        response = self.client.post(reverse("kiosk_reenroll", args=[kiosk.pk]))
        self.assertEqual(response.status_code, 200)
        kiosk.refresh_from_db()
        self.assertEqual(kiosk.credential_hash, "")
        self.assertIsNone(kiosk.enrolled_at)
        self.assertTrue(kiosk.active)
        link = urlparse(response.context["device_url"]).path
        self.assertEqual(Client().get(link).status_code, 200)
        self.assertEqual(Client().post(link).status_code, 200)
        kiosk.refresh_from_db()
        self.assertNotEqual(kiosk.credential_hash, "oud")

    def test_device_location_and_direction_can_change_without_reprovisioning(self):
        other = location("Tweede werkplek")
        tag = NFCTag.objects.create(
            name="Sticker oud",
            location=self.location,
            uid="0490A1B2C3D480",
        )
        kiosk = Kiosk.objects.create(
            name="Scherm oud",
            location=self.location,
        )

        response = self.client.post(
            reverse("tag_edit", args=[tag.pk]),
            {
                "name": "Sticker nieuw",
                "location": other.pk,
                "clock_mode": "clock_out",
            },
        )
        self.assertRedirects(response, f"{reverse('admin_devices')}?tab=stickers")
        tag.refresh_from_db()
        self.assertEqual(tag.location, other)
        self.assertEqual(tag.clock_mode, "clock_out")
        self.assertEqual(tag.uid, "0490A1B2C3D480")

        response = self.client.post(
            reverse("kiosk_edit", args=[kiosk.pk]),
            {
                "name": "Scherm nieuw",
                "location": other.pk,
                "clock_mode": "clock_in",
            },
        )
        self.assertRedirects(response, reverse("admin_devices"))
        kiosk.refresh_from_db()
        self.assertEqual(kiosk.location, other)
        self.assertEqual(kiosk.clock_mode, "clock_in")

    def test_a_workplace_can_be_deleted(self):
        back = f"{reverse('admin_devices')}?tab=werkplekken"
        # Nooit gebruikt: echt weg.
        unused = Location.objects.create(name="Nooit gebruikt")
        self.assertEqual(self.client.get(reverse("location_delete", args=[unused.pk])).status_code, 405)
        self.assertRedirects(self.client.post(reverse("location_delete", args=[unused.pk])), back)
        self.assertFalse(Location.objects.filter(pk=unused.pk).exists())
        # Met een klokpunt eraan: eerst dat klokpunt weg.
        used = Location.objects.create(name="Met scherm")
        kiosk = Kiosk.objects.create(name="Scherm", location=used)
        self.client.post(reverse("location_delete", args=[used.pk]))
        used.refresh_from_db()
        self.assertIsNone(used.deleted_at)
        # Een verwijderd klokpunt verwijst er nog naar: uit de lijst, de naam vrij.
        self.client.post(reverse("kiosk_delete", args=[kiosk.pk]))
        self.assertRedirects(self.client.post(reverse("location_delete", args=[used.pk])), back)
        used.refresh_from_db()
        self.assertIsNotNone(used.deleted_at)
        self.assertFalse(used.active)
        page = self.client.get(back).content.decode()
        self.assertNotIn("Met scherm", page)
        self.assertEqual(self.client.get(reverse("location_edit", args=[used.pk])).status_code, 404)
        # Een verwijderde werkplek is niet meer te kiezen bij een nieuw klokpunt.
        self.assertNotIn(f'<option value="{used.pk}"', self.client.get(reverse("admin_devices")).content.decode())
        self.client.post(reverse("kiosk_create"), {"kiosk-name": "Nieuw scherm", "kiosk-location": used.pk, "kiosk-clock_mode": "toggle"})
        self.assertFalse(Kiosk.objects.filter(name="Nieuw scherm").exists())
        Location.objects.create(name="Met scherm")

    def test_deleted_devices_disappear_but_history_record_is_preserved(self):
        tag = NFCTag.objects.create(name="Oude sticker", location=self.location)
        kiosk = Kiosk.objects.create(name="Oud scherm", location=self.location)

        self.assertRedirects(
            self.client.post(reverse("tag_delete", args=[tag.pk])),
            f"{reverse('admin_devices')}?tab=stickers",
        )
        self.assertRedirects(
            self.client.post(reverse("kiosk_delete", args=[kiosk.pk])),
            reverse("admin_devices"),
        )
        tag.refresh_from_db()
        kiosk.refresh_from_db()
        self.assertFalse(tag.active)
        self.assertFalse(kiosk.active)
        self.assertIsNotNone(tag.deleted_at)
        self.assertIsNotNone(kiosk.deleted_at)

        page = self.client.get(reverse("admin_devices"), {"tab": "stickers"})
        self.assertNotContains(page, "Oude sticker")
        page = self.client.get(reverse("admin_devices"), {"tab": "kiosks"})
        self.assertNotContains(page, "Oud scherm")
        self.assertTrue(
            AuditEvent.objects.filter(
                action="nfc.tag_deleted",
                target_id=str(tag.pk),
            ).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                action="kiosk.deleted",
                target_id=str(kiosk.pk),
            ).exists()
        )


class InvitationAndRecoveryTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="securityadmin",
            full_name="Saar Security",
            is_volunteer=False,
            is_admin=True,
        )
        self.admin_key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.admin_key)

    def test_invitation_activates_additive_roles_once(self):
        response = self.client.post(
            reverse("invitation_create"),
            {"email": "combi@example.nl", "volunteer": "on", "controller": "on"},
        )
        invite_url = response.context["device_url"]
        signup = Client()
        response = signup.post(
            urlparse(invite_url).path,
            {
                "username": "combi",
                "full_name": "Cato Combi",
                "email": "combi@example.nl",
                "password1": "Lang-genoeg-testwachtwoord-42",
                "password2": "Lang-genoeg-testwachtwoord-42",
            },
        )
        self.assertRedirects(response, reverse("welcome"))
        account = User.objects.get(username="combi")
        self.assertEqual(account.status, User.Status.ACTIVE)
        self.assertTrue(account.is_volunteer)
        self.assertTrue(account.is_controller)
        self.assertFalse(account.is_admin)
        invitation = Invitation.objects.get()
        self.assertIsNotNone(invitation.used_at)
        self.assertEqual(invitation.use_count, 1)
        self.assertEqual(Client().get(urlparse(invite_url).path).status_code, 403)

    def test_general_invitation_creates_multiple_accounts_with_fixed_roles(self):
        response = self.client.post(
            reverse("invitation_create"),
            {
                "invite_type": "general",
                "label": "Vrijwilligers zomerfestival",
                "max_uses": "5",
                "volunteer": "on",
                "controller": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        invite_path = urlparse(response.context["device_url"]).path
        for number in (1, 2):
            signup = Client()
            result = signup.post(
                invite_path,
                {
                    "username": f"algemeen{number}",
                    "full_name": f"Algemene Vrijwilliger {number}",
                    "email": f"algemeen{number}@example.nl",
                    "password1": "Lang-genoeg-testwachtwoord-42",
                    "password2": "Lang-genoeg-testwachtwoord-42",
                },
            )
            self.assertRedirects(result, reverse("welcome"))
            account = User.objects.get(username=f"algemeen{number}")
            self.assertTrue(account.is_volunteer)
            self.assertTrue(account.is_controller)
            self.assertFalse(account.is_admin)
        invitation = Invitation.objects.get()
        invitation.refresh_from_db()
        self.assertTrue(invitation.multi_use)
        self.assertIsNone(invitation.used_at)
        self.assertEqual(invitation.use_count, 2)
        self.assertEqual(Client().get(invite_path).status_code, 200)

    def test_general_invitation_cannot_grant_admin_access(self):
        response = self.client.post(
            reverse("invitation_create"),
            {
                "invite_type": "general",
                "label": "Onveilige link",
                "max_uses": "5",
                "volunteer": "on",
                "admin": "on",
            },
        )
        self.assertRedirects(response, f"{reverse('admin_accounts')}?uitnodigen=groep")
        self.assertFalse(Invitation.objects.exists())

    def test_general_invitation_requires_a_usable_maximum(self):
        """Een algemene link maakt meteen actieve accounts; zonder bovengrens
        is één gelekte link goed voor onbeperkt werkende accounts."""
        for invalid in ("", "0", "501", "veel"):
            response = self.client.post(
                reverse("invitation_create"),
                {
                    "invite_type": "general",
                    "label": "Zonder grens",
                    "max_uses": invalid,
                    "volunteer": "on",
                },
            )
            self.assertRedirects(response, f"{reverse('admin_accounts')}?uitnodigen=groep")
            self.assertFalse(Invitation.objects.exists(), invalid)

    def test_general_invitation_closes_itself_at_its_maximum(self):
        response = self.client.post(
            reverse("invitation_create"),
            {
                "invite_type": "general",
                "label": "Twee plekken",
                "max_uses": "2",
                "volunteer": "on",
            },
        )
        invite_path = urlparse(response.context["device_url"]).path
        for number in (1, 2):
            signup = Client()
            result = signup.post(
                invite_path,
                {
                    "username": f"grens{number}",
                    "full_name": f"Grens Gebruiker {number}",
                    "password1": "Lang-genoeg-testwachtwoord-42",
                    "password2": "Lang-genoeg-testwachtwoord-42",
                },
            )
            self.assertRedirects(result, reverse("welcome"))

        invitation = Invitation.objects.get()
        self.assertEqual(invitation.use_count, 2)
        self.assertIsNotNone(invitation.used_at)
        self.assertFalse(invitation.usable)
        self.assertEqual(invitation.remaining_uses, 0)

        # De derde poging komt niet meer langs de link, en het overzicht van
        # open uitnodigingen toont hem niet meer.
        self.assertEqual(Client().get(invite_path).status_code, 403)
        self.assertFalse(User.objects.filter(username="grens3").exists())
        overview = self.client.get(reverse("admin_accounts"))
        self.assertNotIn(invitation, overview.context["invitations"])

    def test_recovery_requires_admin_approval(self):
        volunteer = user(username="lostkey", full_name="Loes Lost")
        passkey(volunteer)
        requester = Client()
        requester.force_login(volunteer)
        response = requester.post(reverse("passkey_recovery_request"))
        self.assertRedirects(response, reverse("passkey_manage"))
        recovery = PasskeyRecovery.objects.get(user=volunteer)
        self.assertEqual(recovery.status, PasskeyRecovery.Status.PENDING)
        response = self.client.post(
            reverse("passkey_recovery_approve", args=[recovery.pk])
        )
        self.assertEqual(response.status_code, 200)
        recovery.refresh_from_db()
        self.assertEqual(recovery.status, PasskeyRecovery.Status.APPROVED)
        recovery_path = urlparse(response.context["device_url"]).path
        self.assertRedirects(requester.get(recovery_path), reverse("passkey_manage"))
        self.assertGreater(
            requester.session["passkey_recovery_until"], int(timezone.now().timestamp())
        )

    def test_admin_can_reject_a_recovery_request(self):
        volunteer = user(username="rejectedkey", full_name="Ria Herstel")
        requester = Client()
        requester.force_login(volunteer)
        requester.post(reverse("passkey_recovery_request"))
        recovery = PasskeyRecovery.objects.get(user=volunteer)

        response = self.client.post(
            reverse("passkey_recovery_reject", args=[recovery.pk])
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        recovery.refresh_from_db()
        self.assertEqual(recovery.status, PasskeyRecovery.Status.REJECTED)
        self.assertEqual(recovery.token_hash, "")
        self.assertTrue(
            AuditEvent.objects.filter(
                action="passkey.recovery_rejected",
                target_id=str(recovery.pk),
            ).exists()
        )

    def test_unused_invitation_can_be_revoked(self):
        response = self.client.post(
            reverse("invitation_create"),
            {"email": "later@example.nl", "volunteer": "on"},
        )
        invite_url = response.context["device_url"]
        invitation = Invitation.objects.get(email="later@example.nl")
        accounts_page = self.client.get(reverse("admin_accounts"))
        self.assertContains(accounts_page, "later@example.nl")

        response = self.client.post(
            reverse("invitation_revoke", args=[invitation.pk])
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.revoked_at)
        self.assertEqual(Client().get(urlparse(invite_url).path).status_code, 403)
