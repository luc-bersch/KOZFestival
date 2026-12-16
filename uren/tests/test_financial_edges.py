"""Randen van het uitbetalen: afronding, weigeringen en wat er dan blijft staan.

Een uitbetaalronde boekt in één handeling af van het saldo, legt bankregels
vast en bouwt een pain.001. Elk van die drie moet hetzelfde bedrag noemen tot
op de cent, en als één ervan faalt mag er van de andere twee niets overblijven.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.views import tegoeden as views
from uren.accounting import pin_period, retain_financial_inputs
from uren.credits_engine import freeze_for, summarise
from uren.iban import IBANError
from uren.models import (
    AuditEvent,
    CreditEntry,
    CreditPayoutBatch,
    CreditRule,
    CreditType,
    FinancialPeriod,
    TimeEntry,
    User,
)
from uren.payouts import names_look_alike, payout_preview, reverse_batch
from uren.sepa import build_credit_transfer

from .factories import mark_recent, user
from .test_credits_payouts import CLUB_IBAN, NL_IBAN, PayoutFixture

BE_IBAN = "BE68539007547034"


def bank_amounts(payload, version="pain.001.001.03"):
    namespace = f"{{urn:iso:std:iso:20022:tech:xsd:{version}}}"
    root = ElementTree.fromstring(payload)  # noqa: S314 - zelf opgebouwd bestand
    amounts = [node.text for node in root.iter(f"{namespace}InstdAmt")]
    control = [node.text for node in root.iter(f"{namespace}CtrlSum")]
    return amounts, control


class PayoutRoundingTests(PayoutFixture, TestCase):
    def test_a_half_cent_rounds_up_everywhere_and_leaves_nothing_behind(self):
        # 2,5 uur × € 1,994 = € 4,985. Gewoon "half naar even" zou € 4,98
        # geven; het saldo op het scherm toont € 4,99. Bank, regel en
        # grootboek moeten dat ene bedrag noemen.
        CreditRule.objects.filter(credit_type=self.money).update(amount=Decimal("1.994"))
        anna = self.make_volunteer("anna", "Anna Afronding", BE_IBAN, hours=2.5)
        self.assertEqual(summarise(anna).result_for("uitbetaling").balance, Decimal("4.99"))
        self.assertEqual(summarise(self.volunteer).result_for("uitbetaling").balance, Decimal("19.94"))

        amounts = {candidate.user.username: candidate.amount for candidate in payout_preview().candidates}
        self.assertEqual(amounts, {"anna": Decimal("4.99"), "vera": Decimal("19.94")})

        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        self.assertEqual(batch.total, Decimal("24.93"))
        lines = list(batch.lines.order_by("end_to_end_id"))
        payload = build_credit_transfer(batch, lines, created_at=batch.created_at)
        instructed, control = bank_amounts(payload)
        self.assertCountEqual(instructed, ["4.99", "19.94"])
        self.assertEqual(control, ["24.93", "24.93"])
        debits = CreditEntry.objects.filter(kind=CreditEntry.Kind.PAYOUT).values_list("amount", flat=True)
        self.assertCountEqual(list(debits), [Decimal("-4.99"), Decimal("-19.94")])
        for account in (anna, self.volunteer):
            self.assertEqual(summarise(account).result_for("uitbetaling").balance, Decimal("0.00"))

    def test_an_excluded_account_with_a_manual_credit_is_held_back(self):
        self.volunteer.credits_excluded = True
        self.volunteer.credits_excluded_reason = "Bestuurslid"
        self.volunteer.save(update_fields=("credits_excluded", "credits_excluded_reason"))
        CreditEntry.objects.create(
            user=self.volunteer, credit_type=self.money, kind=CreditEntry.Kind.ADJUSTMENT,
            amount=Decimal("20"), hours_cycle=self.volunteer.current_hours_cycle, reason="Voorschot",
        )
        preview = payout_preview()
        self.assertEqual(preview.candidates, [])
        [blocked] = preview.blocked
        self.assertEqual(blocked.reason, "dit account is uitgesloten van tegoeden")
        self.assertEqual(blocked.amount_label, "€ 20,00")

        self.create_batch()
        self.assertFalse(CreditPayoutBatch.objects.exists())
        self.assertEqual(summarise(self.volunteer).result_for("uitbetaling").balance, Decimal("20.00"))

    def test_a_blocked_account_keeps_its_claim_but_is_not_paid(self):
        User.objects.filter(pk=self.volunteer.pk).update(status=User.Status.BLOCKED)
        preview = payout_preview()
        self.assertEqual([b.reason for b in preview.blocked], ["dit account is niet actief"])
        self.assertEqual(preview.candidates, [])


class PayoutRefusalTests(PayoutFixture, TestCase):
    def test_a_bank_file_that_fails_validation_books_nothing(self):
        # Een onbruikbare BIC wordt pas bij het opbouwen van het bankbestand
        # zichtbaar. Dan mag er geen ronde, geen afboeking en geen vastgezet
        # waarderingsbeleid achterblijven.
        self.platform.payout_debtor_bic = "GEENBIC"
        self.platform.save(update_fields=("payout_debtor_bic",))
        response = self.create_batch()
        self.assertRedirects(response, reverse("credit_payouts"), fetch_redirect_response=False)
        page = self.client.get(reverse("credit_payouts"))
        self.assertContains(page, "kon niet worden vastgelegd")
        self.assertContains(page, "Ongeldige BIC")
        self.assertFalse(CreditPayoutBatch.objects.exists())
        self.assertFalse(CreditEntry.objects.filter(kind=CreditEntry.Kind.PAYOUT).exists())
        self.assertFalse(FinancialPeriod.objects.filter(user=self.volunteer).exists())
        self.assertFalse(AuditEvent.objects.filter(action="credits.batch_created").exists())
        self.assertEqual(summarise(self.volunteer).result_for("uitbetaling").balance, Decimal("50.00"))

    def test_the_bank_file_needs_a_fresh_confirmation(self):
        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        session = self.client.session
        session.pop("passkey_verified_at", None)
        session.save()
        response = self.client.get(reverse("credit_payout_file", args=[batch.pk]))
        self.assertRedirects(response, reverse("credit_payout_detail", args=[batch.pk]),
                             fetch_redirect_response=False)
        batch.refresh_from_db()
        self.assertIsNone(batch.file_downloaded_at)
        self.assertFalse(AuditEvent.objects.filter(action="credits.batch_downloaded").exists())

    def test_a_reversal_that_lands_just_before_the_download_wins(self):
        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        original = views.claim_bank_file

        def reversed_in_between(claimed):
            # Een tweede beheerder draait de ronde terug ná de eerste controle
            # in de view maar vóór de vergrendelde claim.
            reverse_batch(claimed, actor=self.admin, reason="Bank weigerde")
            return original(claimed)

        mark_recent(self.client, self.key)
        with patch.object(views, "claim_bank_file", side_effect=reversed_in_between):
            response = self.client.get(reverse("credit_payout_file", args=[batch.pk]))
        self.assertRedirects(response, reverse("credit_payout_detail", args=[batch.pk]),
                             fetch_redirect_response=False)
        self.assertNotIn("xml", response.get("Content-Type", ""))
        batch.refresh_from_db()
        self.assertEqual(batch.status, CreditPayoutBatch.Status.REVERSED)
        self.assertIsNone(batch.file_downloaded_at)
        self.assertTrue(AuditEvent.objects.filter(action="credits.batch_download_refused").exists())
        self.assertEqual(summarise(self.volunteer).result_for("uitbetaling").balance, Decimal("50.00"))

    def test_a_settled_batch_can_no_longer_be_reversed(self):
        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        mark_recent(self.client, self.key)
        # Uitgevoerd kan pas als het bankbestand is opgehaald (audit nov 2026).
        self.client.post(reverse("credit_payout_detail", args=[batch.pk]), {"actie": "bank_uitgevoerd"})
        batch.refresh_from_db()
        self.assertEqual(batch.status, CreditPayoutBatch.Status.FINAL)
        CreditPayoutBatch.objects.filter(pk=batch.pk).update(file_downloaded_at=timezone.now())
        mark_recent(self.client, self.key)
        self.client.post(reverse("credit_payout_detail", args=[batch.pk]), {"actie": "bank_uitgevoerd"})
        batch.refresh_from_db()
        self.assertEqual(batch.status, CreditPayoutBatch.Status.SETTLED)
        self.assertFalse(reverse_batch(batch, actor=self.admin, reason="te laat", bank_rejected=True))
        self.assertEqual(summarise(self.volunteer).result_for("uitbetaling").balance, Decimal("0.00"))


class SepaBuilderTests(TestCase):
    def batch(self, **overrides):
        values = {
            "sepa_format": "pain.001.001.03",
            "debtor_name": "Stichting FeestBouwers",
            "debtor_iban": CLUB_IBAN,
            "debtor_bic": "",
            "message_id": "UITB-2026-0001-ABCD",
            "reference": "UITB-2026-0001",
            "execution_date": date(2026, 8, 25),
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def line(self, **overrides):
        values = {
            "iban": NL_IBAN,
            "holder_name": "Vera Vrijwilliger",
            "remittance_info": "Vrijwilligersvergoeding",
            "amount": Decimal("12.50"),
            "end_to_end_id": "UITB-2026-0001-0001",
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def build(self, batch=None, lines=None):
        return build_credit_transfer(
            batch or self.batch(),
            [self.line()] if lines is None else lines,
            created_at=datetime(2026, 8, 22, 12, 0),
        )

    def test_unusable_instructions_are_refused_before_any_xml_is_made(self):
        cases = {
            "Onbekend bankformaat": {"batch": self.batch(sepa_format="pain.001.001.02")},
            "mist regels": {"lines": []},
            "betalersnaam": {"batch": self.batch(debtor_name="### &&&")},
            "Ongeldige BIC": {"batch": self.batch(debtor_bic="abcdNL2A")},
            "positief bedrag": {"lines": [self.line(amount=Decimal("0.00"))]},
            "bruikbare naam": {"lines": [self.line(holder_name="###")]},
            "omschrijving": {"lines": [self.line(remittance_info="")]},
        }
        for message, arguments in cases.items():
            with self.subTest(message), self.assertRaisesMessage(ValueError, message):
                self.build(**arguments)

    def test_an_invalid_account_number_is_refused(self):
        with self.assertRaises(IBANError):
            self.build(lines=[self.line(iban="NL91ABNA0417164301")])
        with self.assertRaises(IBANError):
            self.build(batch=self.batch(debtor_iban="NL00"))

    def test_a_negative_line_cannot_offset_another(self):
        with self.assertRaisesMessage(ValueError, "positief bedrag"):
            self.build(lines=[self.line(amount=Decimal("100")), self.line(amount=Decimal("-90"))])

    def test_a_bic_goes_in_the_element_of_each_version(self):
        for version, element in (("pain.001.001.03", "BIC"), ("pain.001.001.09", "BICFI")):
            with self.subTest(version=version):
                payload = self.build(batch=self.batch(sepa_format=version, debtor_bic="ABNANL2A"))
                namespace = f"{{urn:iso:std:iso:20022:tech:xsd:{version}}}"
                root = ElementTree.fromstring(payload)  # noqa: S314 - zelf opgebouwd bestand
                self.assertEqual([n.text for n in root.iter(namespace + element)], ["ABNANL2A"])
                self.assertEqual(list(root.iter(namespace + "Othr")), [])

    def test_the_control_sum_is_the_sum_of_the_lines(self):
        lines = [self.line(amount=Decimal("0.01"), end_to_end_id="E1"),
                 self.line(amount=Decimal("999.99"), end_to_end_id="E2"),
                 self.line(amount=Decimal("12.5"), end_to_end_id="E3")]
        amounts, control = bank_amounts(self.build(lines=lines))
        self.assertEqual(amounts, ["0.01", "999.99", "12.50"])
        self.assertEqual(control, ["1012.50", "1012.50"])

    def test_an_instruction_the_schema_refuses_is_not_returned(self):
        # Een leeg berichtkenmerk komt door de eigen controles maar niet door
        # het ISO-schema; dat bestand mag de app niet verlaten.
        with self.assertRaisesMessage(ValueError, "ISO-schema"):
            self.build(batch=self.batch(message_id="***"))


class NameCheckTests(TestCase):
    def test_only_a_surname_is_too_little_to_object_to(self):
        self.assertTrue(names_look_alike("Vrijwilliger", "Vera Vrijwilliger"))

    def test_a_parent_with_the_same_surname_still_stands_out(self):
        self.assertFalse(names_look_alike("M. Vrijwilliger", "Vera Vrijwilliger"))
        self.assertTrue(names_look_alike("V.M. Vrijwilliger", "Vera Maria Vrijwilliger"))


class PeriodGuardTests(TestCase):
    def setUp(self):
        self.person = user(username="periode")
        self.money = CreditType.objects.get(key="uitbetaling")
        CreditRule.objects.create(credit_type=self.money, name="Uurloon", amount=5)
        start = (timezone.now() - timedelta(days=2)).replace(hour=8, minute=0, second=0, microsecond=0)
        self.entry = TimeEntry.objects.create(volunteer=self.person, started_at=start,
                                              ended_at=start + timedelta(hours=4),
                                              source="manual", status="approved")

    def test_freezing_the_same_period_twice_does_not_double_the_claim(self):
        first = freeze_for(self.person)
        self.assertEqual([entry.amount for entry in first], [Decimal("20.00")])
        self.assertEqual(freeze_for(self.person), [])
        self.assertEqual(CreditEntry.objects.filter(kind=CreditEntry.Kind.FROZEN).count(), 1)

    def test_a_legacy_period_keeps_its_ledger_and_gets_no_retained_inputs(self):
        # Een bevriezing van vóór het vastleggen van waarderingsbeleid: de
        # aanspraak staat al in het grootboek, en er wordt geen huidig tarief
        # met terugwerkende kracht op losgelaten.
        CreditEntry.objects.create(user=self.person, credit_type=self.money, kind=CreditEntry.Kind.FROZEN,
                                   amount=Decimal("20"), hours_cycle=1)
        User.objects.filter(pk=self.person.pk).update(current_hours_cycle=2)
        self.person.refresh_from_db()
        period = pin_period(self.person, 1)
        self.assertIsNone(period.policy_id)
        self.assertIsNotNone(period.closed_at)

        self.entry.refresh_from_db()
        retain_financial_inputs([self.entry])
        period.refresh_from_db()
        self.assertEqual(period.retained_inputs, {})
        self.assertEqual(summarise(self.person).result_for("uitbetaling").balance, Decimal("20.00"))
