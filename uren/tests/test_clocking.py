from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time
from uren.models import AttendanceProof, AuditEvent, Kiosk, NFCTag, TimeEntry
from uren.security import encrypt_tag_key, issue_qr_payload, ntag_sdm_mac
from .factories import location, mark_recent, passkey, user


@override_settings(NFC_MASTER_KEY="11" * 32)
class NFCTapTests(TestCase):
    def setUp(self):
        self.user = user()
        self.location = location()
        self.tag_key = bytes.fromhex("00112233445566778899aabbccddeeff")
        self.uid = "0490A1B2C3D480"
        self.tag = NFCTag.objects.create(
            name="Poort noord",
            location=self.location,
            uid=self.uid,
            encrypted_key=encrypt_tag_key(self.tag_key, uid=self.uid),
        )

    def tap(self, client, counter):
        mac = ntag_sdm_mac(self.tag_key, self.uid, counter).hex()
        return client.get(reverse("nfc_tap"), {"uid": self.uid, "ctr": f"{counter:06X}", "cmac": mac})

    def test_valid_tap_binds_and_replay_is_rejected(self):
        client = Client()
        client.force_login(self.user)
        response = self.tap(client, 1)
        self.assertRedirects(response, reverse("clock_confirm"))
        proof = AttendanceProof.objects.get()
        self.assertEqual(proof.counter, 1)
        self.assertEqual(client.session["pending_proof"], str(proof.pk))
        response = self.tap(client, 1)
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "al gebruikt", status_code=403)
        self.assertTrue(AuditEvent.objects.filter(action="nfc.replay_rejected").exists())

    def test_counter_must_increase_and_mac_must_match(self):
        client = Client()
        client.force_login(self.user)
        response = client.get(
            reverse("nfc_tap"),
            {"uid": self.uid, "ctr": "000002", "cmac": "00" * 8},
        )
        self.assertEqual(response.status_code, 403)
        self.tag.refresh_from_db()
        self.assertEqual(self.tag.last_counter, 0)

    def test_revoked_tag_never_produces_proof(self):
        self.tag.active = False
        self.tag.revoked_at = timezone.now()
        self.tag.save()
        response = self.tap(Client(), 1)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AttendanceProof.objects.exists())

    def test_inactive_location_never_produces_nfc_proof(self):
        self.location.active = False
        self.location.save(update_fields=("active",))
        response = self.tap(Client(), 1)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AttendanceProof.objects.exists())


class QRAndClockTests(TestCase):
    def setUp(self):
        self.user = user()
        self.key = passkey(self.user)
        self.location = location()
        self.kiosk = Kiosk.objects.create(
            name="Kiosk tent", location=self.location, credential_hash="configured"
        )

    def logged_in_client(self):
        client = Client()
        client.force_login(self.user)
        return client

    def authorize(self, client, proof):
        mark_recent(client, self.key, purpose=f"clock:{proof.pk}")

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_anonymous_scan_creates_no_hours_and_requires_active_account(self):
        anonymous = Client()
        token, _ = issue_qr_payload(self.kiosk)
        response = anonymous.get(
            reverse("qr_scan"),
            {"code": token},
            follow=True,
        )
        self.assertContains(response, "Log binnen 2 minuten in")
        self.assertContains(response, "Nog geen account?")
        self.assertFalse(TimeEntry.objects.exists())
        self.assertEqual(AttendanceProof.objects.count(), 1)
        self.assertIn("pending_proof", anonymous.session)

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_anonymous_scan_survives_login_in_the_same_browser_session(self):
        client = Client()
        token, _ = issue_qr_payload(self.kiosk)
        client.get(reverse("qr_scan"), {"code": token})
        proof = AttendanceProof.objects.get()
        response = client.post(
            f"{reverse('login')}?next={reverse('clock_confirm')}",
            {
                "username": self.user.username,
                "password": "een-veilig-testwachtwoord",
            },
        )
        self.assertRedirects(response, reverse("clock_confirm"))
        self.authorize(client, proof)
        response = client.post(
            reverse("clock_action"),
            {
                "proof_id": proof.pk,
                "idempotency_key": "anonymous-then-login",
            },
        )
        self.assertRedirects(response, reverse("dashboard"))
        self.assertTrue(
            TimeEntry.objects.filter(
                volunteer=self.user,
                ended_at__isnull=True,
            ).exists()
        )

    def test_manual_clock_requires_confirmation_for_the_exact_action(self):
        client = self.logged_in_client()
        mark_recent(client, self.key, purpose="privileged")
        response = client.post(
            reverse("manual_clock_action"),
            {"action": "in", "idempotency_key": "manual-wrong-purpose"},
        )
        self.assertRedirects(response, reverse("dashboard"))
        self.assertFalse(TimeEntry.objects.exists())

    def test_manual_clock_in_and_out_is_pending_and_idempotent(self):
        client = self.logged_in_client()
        mark_recent(client, self.key, purpose="manual_clock:in")
        data = {"action": "in", "idempotency_key": "manual-in"}
        self.assertRedirects(
            client.post(reverse("manual_clock_action"), data),
            reverse("dashboard"),
        )
        entry = TimeEntry.objects.get(volunteer=self.user)
        self.assertEqual(entry.status, TimeEntry.Status.OPEN)
        self.assertEqual(entry.risks, ["handmatig_geklokt"])
        self.assertEqual(entry.source_label, "Handmatig gestart")
        self.assertIsNone(entry.start_proof)

        # Een retry met dezelfde sleutel mag geen tweede registratie of stop
        # veroorzaken, ook niet nadat de passkeybevestiging is verbruikt.
        self.assertRedirects(
            client.post(reverse("manual_clock_action"), data),
            reverse("dashboard"),
        )
        entry.refresh_from_db()
        self.assertIsNone(entry.ended_at)
        self.assertEqual(TimeEntry.objects.count(), 1)

        mark_recent(client, self.key, purpose="manual_clock:out")
        self.assertRedirects(
            client.post(
                reverse("manual_clock_action"),
                {"action": "out", "idempotency_key": "manual-out"},
            ),
            reverse("dashboard"),
        )
        entry.refresh_from_db()
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertIsNotNone(entry.ended_at)
        self.assertEqual(entry.source_label, "Handmatig → handmatig")
        self.assertTrue(
            AuditEvent.objects.filter(action="clock.manual_in", target_id=str(entry.pk)).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(action="clock.manual_out", target_id=str(entry.pk)).exists()
        )

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_qr_in_then_manual_out_requires_review(self):
        client = self.logged_in_client()
        token, _ = issue_qr_payload(self.kiosk)
        client.get(reverse("qr_scan"), {"code": token})
        proof = AttendanceProof.objects.get()
        self.authorize(client, proof)
        client.post(
            reverse("clock_action"),
            {"proof_id": proof.pk, "idempotency_key": "qr-in"},
        )

        with freeze_time("2026-07-23 12:01:01 UTC"):
            mark_recent(client, self.key, purpose="manual_clock:out")
            client.post(
                reverse("manual_clock_action"),
                {"action": "out", "idempotency_key": "manual-after-qr"},
            )
        entry = TimeEntry.objects.get(volunteer=self.user)
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertEqual(entry.source, TimeEntry.Source.QR)
        self.assertEqual(entry.source_label, "QR-scherm → handmatig")
        self.assertIsNotNone(entry.start_proof)
        self.assertIsNone(entry.end_proof)

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_manual_in_then_qr_out_requires_review(self):
        client = self.logged_in_client()
        mark_recent(client, self.key, purpose="manual_clock:in")
        client.post(
            reverse("manual_clock_action"),
            {"action": "in", "idempotency_key": "manual-before-qr"},
        )
        with freeze_time("2026-07-23 12:01:01 UTC"):
            token, _ = issue_qr_payload(self.kiosk)
            client.get(reverse("qr_scan"), {"code": token})
            proof = AttendanceProof.objects.get()
            self.authorize(client, proof)
            client.post(
                reverse("clock_action"),
                {"proof_id": proof.pk, "idempotency_key": "qr-out"},
            )
        entry = TimeEntry.objects.get(volunteer=self.user)
        self.assertEqual(entry.status, TimeEntry.Status.PENDING)
        self.assertEqual(entry.source_label, "Handmatig → QR-scherm")
        self.assertIsNone(entry.start_proof)
        self.assertIsNotNone(entry.end_proof)

    def test_manual_clock_status_change_is_rejected_without_second_entry(self):
        client = self.logged_in_client()
        TimeEntry.objects.create(
            volunteer=self.user,
            started_at=timezone.now(),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
        )
        mark_recent(client, self.key, purpose="manual_clock:in")
        response = client.post(
            reverse("manual_clock_action"),
            {"action": "in", "idempotency_key": "stale-manual-action"},
            follow=True,
        )
        self.assertContains(response, "klokstatus is intussen gewijzigd")
        self.assertEqual(TimeEntry.objects.count(), 1)

    @freeze_time("2026-07-23 12:00:01 UTC")
    @override_settings(DOUBLE_SCAN_SECONDS=0)
    def test_confirmation_button_matches_current_clock_state(self):
        client = self.logged_in_client()
        token, _ = issue_qr_payload(self.kiosk)
        client.get(reverse("qr_scan"), {"code": token})
        page = client.get(reverse("clock_confirm"))
        self.assertContains(page, ">Inklokken</button>", html=False)

        TimeEntry.objects.create(
            volunteer=self.user,
            started_at=timezone.now(),
            source=TimeEntry.Source.QR,
            status=TimeEntry.Status.OPEN,
            start_location=self.location,
        )
        page = client.get(reverse("clock_confirm"))
        self.assertContains(page, ">Uitklokken</button>", html=False)

    @freeze_time("2026-07-23 12:00:18 UTC")
    def test_last_second_scan_has_independent_completion_ttl(self):
        client = self.logged_in_client()
        token, _ = issue_qr_payload(self.kiosk)
        response = client.get(reverse("qr_scan"), {"code": token})
        self.assertRedirects(response, reverse("clock_confirm"))
        proof = AttendanceProof.objects.get()
        self.authorize(client, proof)
        self.assertEqual(
            int((proof.expires_at - timezone.now()).total_seconds()),
            120,
        )
        with freeze_time("2026-07-23 12:00:35 UTC"):
            response = client.post(
                reverse("clock_action"),
                {
                    "proof_id": proof.pk,
                    "idempotency_key": "last-second-scan",
                },
            )
        self.assertRedirects(response, reverse("dashboard"))
        self.assertTrue(TimeEntry.objects.filter(volunteer=self.user, ended_at__isnull=True).exists())
        self.assertNotIn("passkey_id", client.session)

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_clock_requires_passkey_confirmation_for_this_exact_proof(self):
        client = self.logged_in_client()
        token, _ = issue_qr_payload(self.kiosk)
        client.get(reverse("qr_scan"), {"code": token})
        proof = AttendanceProof.objects.get()
        mark_recent(client, self.key, purpose="manual:new")
        response = client.post(
            reverse("clock_action"),
            {"proof_id": proof.pk, "idempotency_key": "wrong-purpose"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(TimeEntry.objects.exists())

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_scan_is_bound_to_browser_session(self):
        first = self.logged_in_client()
        token, _ = issue_qr_payload(self.kiosk)
        first.get(reverse("qr_scan"), {"code": token})
        proof = AttendanceProof.objects.get()
        second = self.logged_in_client()
        self.authorize(second, proof)
        response = second.post(
            reverse("clock_action"),
            {"proof_id": proof.pk, "idempotency_key": "wrong-session"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(TimeEntry.objects.exists())

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_qr_window_can_only_be_used_once_per_volunteer(self):
        client = self.logged_in_client()
        token, _ = issue_qr_payload(self.kiosk)
        client.get(reverse("qr_scan"), {"code": token})
        proof = AttendanceProof.objects.get()
        self.authorize(client, proof)
        client.post(
            reverse("clock_action"),
            {"proof_id": proof.pk, "idempotency_key": "one"},
        )
        response = client.get(reverse("qr_scan"), {"code": token})
        # Geen tweede bewijs; wel een vriendelijke melding in plaats van een
        # foutpagina, want de eerste scan is al verwerkt.
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)
        self.assertEqual(AttendanceProof.objects.count(), 1)

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_revoking_kiosk_after_scan_blocks_clock_action(self):
        client = self.logged_in_client()
        token, _ = issue_qr_payload(self.kiosk)
        client.get(reverse("qr_scan"), {"code": token})
        proof = AttendanceProof.objects.get()
        self.authorize(client, proof)
        self.kiosk.active = False
        self.kiosk.revoked_at = timezone.now()
        self.kiosk.save()
        response = client.post(
            reverse("clock_action"),
            {"proof_id": proof.pk, "idempotency_key": "revoked"},
        )
        self.assertEqual(response.status_code, 403)

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_inactive_location_blocks_qr_scan_and_bound_proof(self):
        client = self.logged_in_client()
        token, _ = issue_qr_payload(self.kiosk)
        self.location.active = False
        self.location.save(update_fields=("active",))
        self.assertEqual(
            client.get(reverse("qr_scan"), {"code": token}).status_code,
            403,
        )

        self.location.active = True
        self.location.save(update_fields=("active",))
        token, _ = issue_qr_payload(self.kiosk)
        client.get(reverse("qr_scan"), {"code": token})
        proof = AttendanceProof.objects.get()
        self.authorize(client, proof)
        self.location.active = False
        self.location.save(update_fields=("active",))
        response = client.post(
            reverse("clock_action"),
            {"proof_id": proof.pk, "idempotency_key": "inactive-location"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(TimeEntry.objects.exists())

    @freeze_time("2026-07-23 12:00:01 UTC")
    def test_idempotent_clock_action_does_not_duplicate_entry(self):
        client = self.logged_in_client()
        token, _ = issue_qr_payload(self.kiosk)
        client.get(reverse("qr_scan"), {"code": token})
        proof = AttendanceProof.objects.get()
        self.authorize(client, proof)
        data = {"proof_id": proof.pk, "idempotency_key": "same-action"}
        self.assertEqual(client.post(reverse("clock_action"), data).status_code, 302)
        # A browser retry arrives after the redirect. The service returns the prior result.
        client_session = client.session
        client_session["pending_proof"] = str(proof.pk)
        client_session.save()
        self.assertEqual(client.post(reverse("clock_action"), data).status_code, 302)
        self.assertEqual(TimeEntry.objects.count(), 1)
