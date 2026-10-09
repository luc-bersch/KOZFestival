from datetime import datetime, timedelta
from decimal import Decimal
from xml.etree import ElementTree

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.credits_engine import summarise
from uren.models import (
    AuditEvent,
    CreditEntry,
    CreditPayoutBatch,
    CreditRule,
    CreditType,
    PayoutAccount,
    PlatformSettings,
    TimeEntry,
)
from uren.payouts import payout_preview
from uren.risk import detect_signals
from uren.sepa import sepa_text

from .factories import mark_recent, passkey, user


NL_IBAN = "NL91ABNA0417164300"
BE_IBAN = "BE68539007547034"
TR_IBAN = "TR330006100519786457841326"
CLUB_IBAN = "NL02ABNA0123456789"
NAMESPACE = "{urn:iso:std:iso:20022:tech:xsd:pain.001.001.03}"


def moment(day, hour):
    return timezone.make_aware(datetime(2026, 8, day, hour))


class SepaTextTests(TestCase):
    def test_accents_and_unusual_letters_are_transliterated(self):
        self.assertEqual(sepa_text("José Müller-Straße"), "Jose Muller-Strasse")

    def test_forbidden_characters_become_spaces(self):
        self.assertEqual(sepa_text("Vera & Co #1"), "Vera Co 1")

    def test_text_is_cut_at_the_allowed_length(self):
        self.assertEqual(len(sepa_text("a" * 200)), 70)
        self.assertEqual(len(sepa_text("a" * 200, 140)), 140)


class PayoutFixture:
    """Beheerder, vereniging, een uurtarief en één vrijwilliger met €50."""

    def setUp(self):
        self.money = CreditType.objects.get(key="uitbetaling")
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        self.platform = PlatformSettings.objects.create(
            pk=1,
            name="FeestBouwers",
            payout_debtor_name="Stichting FeestBouwers",
            payout_debtor_iban=CLUB_IBAN,
        )
        CreditRule.objects.create(
            credit_type=self.money,
            name="Uurtarief",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("5"),
        )
        self.volunteer = self.make_volunteer("vera", "Vera Vrijwilliger", NL_IBAN)

    def make_volunteer(self, username, full_name, iban, hours=10, verified=True):
        """``verified=False`` zet de tenaamstelling op afwijkend; dat is nu het
        enige dat een uitbetaling nog tegenhoudt."""
        account = user(username=username, full_name=full_name)
        TimeEntry.objects.create(
            volunteer=account,
            started_at=moment(20, 8),
            ended_at=moment(20, 8) + timedelta(hours=hours),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        if iban:
            PayoutAccount.objects.create(
                user=account,
                holder_name=full_name,
                iban=iban,
                check_status=(
                    PayoutAccount.Check.VERIFIED
                    if verified
                    else PayoutAccount.Check.MISMATCH
                ),
            )
        return account

    def create_batch(self):
        mark_recent(self.client, self.key)
        return self.client.post(
            reverse("credit_payouts"),
            {"execution_date": (timezone.localdate() + timedelta(days=3)).isoformat()},
        )


class PayoutBatchTests(PayoutFixture, TestCase):
    def test_the_preview_lists_who_is_ready(self):
        preview = payout_preview()
        self.assertEqual(len(preview.candidates), 1)
        self.assertEqual(preview.candidates[0].amount, Decimal("50.00"))
        self.assertEqual(preview.total_label, "€ 50,00")

    def test_unverified_and_non_sepa_accounts_are_held_back(self):
        self.make_volunteer("piet", "Piet Pietersen", NL_IBAN, verified=False)
        self.make_volunteer("tarik", "Tarik Turan", TR_IBAN)
        self.make_volunteer("nina", "Nina Nergens", "")
        preview = payout_preview()
        reasons = {blocked.user.username: blocked.reason for blocked in preview.blocked}
        self.assertIn("wijkt af", reasons["piet"])
        self.assertIn("buiten de SEPA-zone", reasons["tarik"])
        self.assertIn("geen uitbetaalgegevens", reasons["nina"])
        self.assertEqual(len(preview.candidates), 1)

    def test_an_excluded_account_is_held_back(self):
        self.volunteer.credits_excluded = True
        self.volunteer.credits_excluded_reason = "Bestuurslid"
        self.volunteer.save(
            update_fields=("credits_excluded", "credits_excluded_reason")
        )
        preview = payout_preview()
        self.assertEqual(len(preview.candidates), 0)

    def test_creating_a_batch_takes_the_amount_off_the_balance(self):
        response = self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        self.assertRedirects(
            response, reverse("credit_payout_detail", args=[batch.pk])
        )
        self.assertEqual(batch.lines.count(), 1)
        self.assertEqual(batch.total, Decimal("50.00"))
        self.assertEqual(
            summarise(self.volunteer).result_for("uitbetaling").balance,
            Decimal("0.00"),
        )
        self.assertTrue(
            AuditEvent.objects.filter(action="credits.batch_created").exists()
        )

    def test_a_second_batch_does_not_pay_the_same_person_again(self):
        self.create_batch()
        self.assertEqual(len(payout_preview().candidates), 0)
        response = self.create_batch()
        self.assertRedirects(response, reverse("credit_payouts"))
        self.assertEqual(CreditPayoutBatch.objects.count(), 1)

    def test_the_bank_file_matches_the_recorded_lines(self):
        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        mark_recent(self.client, self.key)
        response = self.client.get(reverse("credit_payout_file", args=[batch.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn(batch.reference, response["Content-Disposition"])
        # Eigen uitvoer, geen invoer van buiten.
        root = ElementTree.fromstring(response.content)  # noqa: S314
        header = root.find(f"{NAMESPACE}CstmrCdtTrfInitn/{NAMESPACE}GrpHdr")
        self.assertEqual(header.find(f"{NAMESPACE}NbOfTxs").text, "1")
        self.assertEqual(header.find(f"{NAMESPACE}CtrlSum").text, "50.00")
        payment = root.find(f"{NAMESPACE}CstmrCdtTrfInitn/{NAMESPACE}PmtInf")
        self.assertEqual(payment.find(f"{NAMESPACE}PmtMtd").text, "TRF")
        self.assertEqual(payment.find(f"{NAMESPACE}ChrgBr").text, "SLEV")
        self.assertEqual(
            payment.find(
                f"{NAMESPACE}DbtrAcct/{NAMESPACE}Id/{NAMESPACE}IBAN"
            ).text,
            CLUB_IBAN,
        )
        self.assertEqual(
            payment.find(
                f"{NAMESPACE}DbtrAgt/{NAMESPACE}FinInstnId/{NAMESPACE}Othr/"
                f"{NAMESPACE}Id"
            ).text,
            "NOTPROVIDED",
        )
        transfer = payment.find(f"{NAMESPACE}CdtTrfTxInf")
        amount = transfer.find(f"{NAMESPACE}Amt/{NAMESPACE}InstdAmt")
        self.assertEqual(amount.text, "50.00")
        self.assertEqual(amount.attrib["Ccy"], "EUR")
        self.assertEqual(
            transfer.find(f"{NAMESPACE}CdtrAcct/{NAMESPACE}Id/{NAMESPACE}IBAN").text,
            NL_IBAN,
        )
        self.assertTrue(
            AuditEvent.objects.filter(action="credits.batch_downloaded").exists()
        )

    def test_downloading_twice_gives_the_same_lines(self):
        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        mark_recent(self.client, self.key)
        first = self.client.get(reverse("credit_payout_file", args=[batch.pk]))
        # Ook als de vrijwilliger daarna een ander rekeningnummer invult.
        account = PayoutAccount.objects.get(user=self.volunteer)
        account.iban = BE_IBAN
        account.save(update_fields=("iban",))
        mark_recent(self.client, self.key)
        second = self.client.get(reverse("credit_payout_file", args=[batch.pk]))
        self.assertIn(NL_IBAN.encode(), second.content)
        self.assertNotIn(BE_IBAN.encode(), second.content)
        self.assertEqual(
            ElementTree.fromstring(first.content).find(  # noqa: S314
                f"{NAMESPACE}CstmrCdtTrfInitn/{NAMESPACE}GrpHdr/{NAMESPACE}CtrlSum"
            ).text,
            "50.00",
        )

    def test_reversing_a_batch_gives_the_balance_back(self):
        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_payout_reverse", args=[batch.pk]),
            {"reason": "Bestand door de bank geweigerd"},
        )
        self.assertRedirects(
            response, reverse("credit_payout_detail", args=[batch.pk])
        )
        batch.refresh_from_db()
        self.assertEqual(batch.status, CreditPayoutBatch.Status.REVERSED)
        self.assertEqual(
            summarise(self.volunteer).result_for("uitbetaling").balance,
            Decimal("50.00"),
        )
        self.assertEqual(CreditEntry.objects.filter(batch_line__isnull=False).count(), 2)
        self.assertTrue(
            AuditEvent.objects.filter(action="credits.batch_reversed").exists()
        )

    def test_a_batch_is_reversed_only_once(self):
        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        for _ in range(2):
            mark_recent(self.client, self.key)
            self.client.post(
                reverse("credit_payout_reverse", args=[batch.pk]),
                {"reason": "Geweigerd"},
            )
        self.assertEqual(
            summarise(self.volunteer).result_for("uitbetaling").balance,
            Decimal("50.00"),
        )

    def test_a_batch_without_a_club_account_is_refused(self):
        self.platform.payout_debtor_iban = ""
        self.platform.payout_debtor_name = ""
        self.platform.save()
        response = self.create_batch()
        self.assertRedirects(response, reverse("credit_payouts"))
        self.assertFalse(CreditPayoutBatch.objects.exists())

    def test_an_execution_date_in_the_past_is_refused(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_payouts"),
            {"execution_date": (timezone.localdate() - timedelta(days=1)).isoformat()},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(CreditPayoutBatch.objects.exists())

    def test_a_volunteer_cannot_reach_the_payout_screens(self):
        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        self.client.force_login(self.volunteer)
        for url in (
            reverse("credit_payouts"),
            reverse("credit_payout_detail", args=[batch.pk]),
            reverse("credit_payout_file", args=[batch.pk]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def _payout_events(self, *actions):
        from uren.audit import record_event

        for action in actions:
            record_event(action, actor=self.volunteer, target=self.volunteer, details={})

    def _change_signals(self):
        return [
            signal
            for signal in detect_signals()
            if signal.kind == "rekening_vlak_voor_uitbetaling_gewijzigd"
        ]

    def test_a_recent_change_before_a_batch_is_a_signal(self):
        self._payout_events("account.payout_updated", "account.payout_updated")
        self.create_batch()
        signals = self._change_signals()
        self.assertEqual(len(signals), 1)
        self.assertIn("Vera Vrijwilliger", signals[0].detail)

    def test_filling_in_for_the_first_time_is_not_a_change(self):
        """W-FB-09: vlak vóór de eerste ronde vult iedereen zijn rekening in."""
        self._payout_events("account.payout_updated")
        self.create_batch()
        self.assertEqual(self._change_signals(), [])

    def test_removing_and_entering_again_is_a_change(self):
        self._payout_events(
            "account.payout_updated", "account.payout_removed", "account.payout_updated"
        )
        self.create_batch()
        self.assertEqual(len(self._change_signals()), 1)

    def test_an_admin_approving_the_name_is_not_a_change(self):
        """Het akkoord raakt updated_at, maar niet het nummer."""
        self._payout_events("account.payout_updated")
        account = self.volunteer.payout_account
        account.check_status = PayoutAccount.Check.VERIFIED
        account.save()
        self.create_batch()
        self.assertEqual(self._change_signals(), [])


class PayoutSettingsTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)

    def test_admin_can_store_the_club_account(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("platform_settings_edit"),
            {
                "actie": "uitbetaling",
                "uitbetaling-payout_debtor_name": "Stichting FeestBouwers",
                "uitbetaling-payout_debtor_iban": CLUB_IBAN,
                "uitbetaling-payout_debtor_bic": "",
                "uitbetaling-payout_remittance_template": "Vergoeding {periode} - {naam}",
                "uitbetaling-sepa_format": "pain.001.001.03",
            },
        )
        self.assertRedirects(response, reverse("platform_settings_edit"))
        platform = PlatformSettings.objects.get(pk=1)
        self.assertEqual(platform.payout_debtor_iban, CLUB_IBAN)
        self.assertTrue(platform.payout_ready)
        event = AuditEvent.objects.get(action="platform.payout_updated")
        self.assertEqual(event.details["iban_laatste_vier"], "6789")

    def test_half_filled_details_are_refused(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("platform_settings_edit"),
            {
                "actie": "uitbetaling",
                "uitbetaling-payout_debtor_name": "Stichting FeestBouwers",
                "uitbetaling-payout_debtor_iban": "",
                "uitbetaling-payout_remittance_template": "Vergoeding",
                "uitbetaling-sepa_format": "pain.001.001.03",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PlatformSettings.objects.get(pk=1).payout_ready)

    def test_the_name_and_slogan_form_still_works(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("platform_settings_edit"),
            {"name": "Samen Sterk", "slogan": "Iedere minuut telt."},
        )
        self.assertRedirects(response, reverse("platform_settings_edit"))
        self.assertEqual(PlatformSettings.objects.get(pk=1).name, "Samen Sterk")
