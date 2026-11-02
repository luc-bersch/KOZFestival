"""Regressions for the code audit of 2 November 2026.

Each test names the finding it guards. The report and the status per finding
are in docs/AUDIT_20261102.md.
"""
import io
from datetime import date, time, timedelta

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from uren.forms import CreditAdjustmentForm, PayoutAccountForm
from uren.models import (
    AttendanceObservation,
    AttendanceRound,
    AttendanceRoundParticipant,
    CreditEntry,
    CreditType,
    Invitation,
    Notification,
    PasskeyRecovery,
    PasswordResetGrant,
    PayoutAccount,
    PlatformSettings,
    Shift,
    TimeEntry,
)
from uren.payouts import payout_preview
from uren.roster import copy_shifts, parse_roster_csv
from uren.security import hash_token, issue_qr_payload, verify_qr_payload
from uren.services import record_observation
from uren.timeutils import to_utc

from .factories import location, mark_recent, passkey, user
from .test_credits_payouts import NL_IBAN, PayoutFixture


class SepaNameTests(PayoutFixture, TestCase):
    """Domein 1: a name the bank file cannot carry blocked the whole batch."""

    def test_the_form_refuses_a_name_in_another_script(self):
        form = PayoutAccountForm(
            data={"holder_name": "Олена Коваленко", "iban": NL_IBAN, "confirmed": "on"},
            account_name="Olena",
        )
        self.assertFalse(form.is_valid())
        self.assertIn("holder_name", form.errors)

    def test_an_existing_unusable_name_blocks_only_that_person(self):
        other = self.make_volunteer("olena", "Олена Коваленко", "NL02ABNA0123456789")
        PayoutAccount.objects.filter(user=other).update(holder_name="Олена Коваленко")
        preview = payout_preview()
        self.assertIn(self.volunteer, [c.user for c in preview.candidates])
        self.assertIn(other, [b.user for b in preview.blocked])


class SubCentTests(TestCase):
    """Domein 5: 10,005 euro paid 10,01 and left -0,01 behind."""

    def test_a_money_correction_has_at_most_two_decimals(self):
        money = CreditType.objects.get(key="uitbetaling")
        form = CreditAdjustmentForm(
            data={"correctie-credit_type": money.pk, "correctie-amount": "10.005", "correctie-reason": "x"},
            prefix="correctie",
        )
        self.assertFalse(form.is_valid())
        self.assertIn("amount", form.errors)


class FinancialSeparationTests(PayoutFixture, TestCase):
    """Security 1 and 2: an admin books on, or redirects money to, an own account."""

    def setUp(self):
        super().setUp()
        self.second = user(username="tweede", full_name="Tom Tweede", is_admin=True, is_volunteer=False)

    def test_an_admin_does_not_correct_the_own_balance(self):
        mark_recent(self.client, self.key)
        self.client.post(
            reverse("credit_balance_detail", args=[self.admin.pk]),
            {
                "actie": "correctie",
                "correctie-credit_type": self.money.pk,
                "correctie-amount": "500",
                "correctie-reason": "compensatie",
            },
        )
        self.assertFalse(CreditEntry.objects.filter(user=self.admin).exists())

    def test_an_iban_filled_in_by_an_admin_waits_for_another_admin(self):
        newcomer = self.make_volunteer("nina", "Nina Nieuw", None)
        mark_recent(self.client, self.key)
        self.client.post(
            reverse("credit_balance_detail", args=[newcomer.pk]),
            {
                "actie": "uitbetaling_invullen",
                "holder_name": "Nina Nieuw",
                "iban": "NL02ABNA0123456789",
                "confirmed": "on",
            },
        )
        account = PayoutAccount.objects.get(user=newcomer)
        self.assertFalse(account.payable)
        self.assertIn("andere beheerder", account.blocking_reason)
        mark_recent(self.client, self.key)
        self.client.post(
            reverse("credit_balance_detail", args=[newcomer.pk]),
            {"actie": "uitbetaling_goedkeuren", "payout_fingerprint": account.fingerprint},
        )
        account.refresh_from_db()
        self.assertFalse(account.payable)


class ControllerSelfCheckTests(TestCase):
    """Security 3: a controller marked himself present and skipped review."""

    def setUp(self):
        self.place = location()
        self.controller = user(username="cor", full_name="Cor Controleur", is_controller=True)
        self.entry = TimeEntry.objects.create(
            volunteer=self.controller,
            started_at=timezone.now() - timedelta(hours=1),
            source=TimeEntry.Source.NFC,
            start_location=self.place,
        )

    def test_the_own_registration_is_not_part_of_the_round(self):
        client = Client()
        client.force_login(self.controller)
        mark_recent(client, passkey(self.controller))
        client.post(reverse("round_start"), {"location": self.place.pk})
        round_obj = AttendanceRound.objects.get()
        self.assertFalse(AttendanceRoundParticipant.objects.filter(round=round_obj).exists())

    def test_an_observation_of_oneself_is_refused(self):
        round_obj = AttendanceRound.objects.create(controller=self.controller, location=self.place)
        with self.assertRaisesMessage(ValidationError, "jezelf"):
            record_observation(
                round_obj=round_obj,
                volunteer=self.controller,
                outcome=AttendanceObservation.Outcome.PRESENT,
                note="",
            )


class AdminAccessTests(TestCase):
    """Security 5: one admin creating a second admin identity or taking over another."""

    def setUp(self):
        self.ada = user(username="ada", full_name="Ada Admin", is_admin=True, is_volunteer=False)
        self.bob = user(username="bob", full_name="Bob Beheer", is_admin=True, is_volunteer=False)
        self.client = Client()
        self.client.force_login(self.ada)
        self.key = passkey(self.ada)

    def test_an_admin_invitation_is_reported_to_the_other_admins(self):
        mark_recent(self.client, self.key)
        self.client.post(reverse("invitation_create"), {"admin": "on", "label": "Nieuwe"})
        self.assertTrue(Invitation.objects.exists())
        self.assertTrue(
            Notification.objects.filter(user=self.bob, kind=Notification.Kind.ADMIN_ACCESS).exists()
        )

    def test_whoever_made_the_reset_link_does_not_approve_the_recovery(self):
        PasswordResetGrant.objects.create(
            user=self.bob,
            token_hash=hash_token("x"),
            created_by=self.ada,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        recovery = PasskeyRecovery.objects.create(user=self.bob)
        mark_recent(self.client, self.key)
        self.client.post(reverse("passkey_recovery_approve", args=[recovery.pk]))
        recovery.refresh_from_db()
        self.assertEqual(recovery.status, PasskeyRecovery.Status.PENDING)


class RosterRobustnessTests(TestCase):
    """Domein 4 and 7."""

    def setUp(self):
        self.sanne = user(username="sanne", full_name="Sanne Stal")
        self.bar = location("Bar")
        self.admin = user(username="admin", full_name="Ada Admin", is_admin=True, is_volunteer=False)

    def test_a_utf16_excel_export_is_read(self):
        text = "vrijwilliger\twerkplek\tdatum\tbegin\teind\r\nsanne\tBar\t14-06-2027\t18:00\t23:00\r\n"
        parsed = parse_roster_csv(text.encode("utf-16"))
        self.assertTrue(parsed.valid, parsed.errors or [r.errors for r in parsed.rows])

    def test_an_unreadable_file_is_a_message_not_a_crash(self):
        parsed = parse_roster_csv(b'vrijwilliger;werkplek;datum;begin;eind\r\n"sanne\rBar;x;y;z\r\n')
        self.assertFalse(parsed.valid)

    def test_copy_follows_the_rules_of_a_single_shift(self):
        start = to_utc(timezone.make_aware(timezone.datetime.combine(date(2027, 6, 14), time(18))))
        shift = Shift.objects.create(
            volunteer=self.sanne, location=self.bar, starts_at=start, ends_at=start + timedelta(hours=4)
        )
        self.bar.active = False
        self.bar.save(update_fields=("active",))
        shift.refresh_from_db()
        result = copy_shifts([shift], [date(2027, 6, 15)], actor=self.admin)
        self.assertEqual(result.created, [])
        self.assertIn("werkplek", result.skipped[0][2])


class BrandingTests(TestCase):
    """Security 7/11, domein 3/10: heavy reads and hostile uploads."""

    def test_current_settings_do_not_load_the_image_bytes(self):
        PlatformSettings.objects.update_or_create(pk=1, defaults={"logo": b"x" * 1000})
        settings_row = PlatformSettings.current()
        self.assertIn("logo", settings_row.get_deferred_fields())

    def test_a_picture_with_too_many_pixels_is_refused(self):
        from PIL import Image

        from uren.branding import normalise_logo

        buffer = io.BytesIO()
        Image.new("1", (5000, 5000)).save(buffer, format="PNG")
        with self.assertRaises(ValidationError):
            normalise_logo(SimpleUploadedFile("big.png", buffer.getvalue(), content_type="image/png"))

    def test_an_svg_is_refused(self):
        from uren.branding import normalise_logo

        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        with self.assertRaises(ValidationError):
            normalise_logo(SimpleUploadedFile("x.svg", svg, content_type="image/svg+xml"))


class QrTests(TestCase):
    """Security 14."""

    class Kiosk:
        pk = "a644d978-2e0d-4f71-a9fe-8e9b1c3a7090"
        location_id = 7
        clock_mode = "toggle"

    @override_settings(QR_GRACE_SECONDS=-30)
    def test_a_negative_grace_does_not_expire_a_fresh_code(self):
        token, payload = issue_qr_payload(self.Kiosk())
        self.assertEqual(verify_qr_payload(token)["window"], payload["window"])


