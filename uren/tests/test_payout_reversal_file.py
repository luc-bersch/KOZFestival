"""Een teruggedraaide ronde is geen uitvoerbare bankopdracht meer (FB-001).

De audit van 8 oktober 2026 reproduceerde dat een ronde na terugdraaien nog
steeds een geldig pain.001 opleverde, terwijl de volgende ronde dezelfde
bedragen opnieuw uitbetaalde: twee indienbare bestanden voor hetzelfde geld.
"""

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from uren.credits_engine import summarise
from uren.models import AuditEvent, CreditPayoutBatch
from uren.payouts import BankRejectionRequired, reverse_batch

from .factories import mark_recent
from .test_credits_payouts import PayoutFixture


class ReversedBatchFileTests(PayoutFixture, TestCase):
    def batch(self):
        self.create_batch()
        return CreditPayoutBatch.objects.get()

    def download(self, batch):
        mark_recent(self.client, self.key)
        return self.client.get(reverse("credit_payout_file", args=[batch.pk]))

    def reverse(self, batch, **extra):
        mark_recent(self.client, self.key)
        return self.client.post(
            reverse("credit_payout_reverse", args=[batch.pk]),
            {"reason": "Bank weigerde", **extra},
        )

    def test_a_reversed_batch_no_longer_yields_a_bank_file(self):
        batch = self.batch()
        self.reverse(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.status, CreditPayoutBatch.Status.REVERSED)

        response = self.download(batch)

        self.assertRedirects(response, reverse("credit_payout_detail", args=[batch.pk]))
        self.assertNotIn(b"CstmrCdtTrfInitn", response.content)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="credits.batch_download_refused", target_id=str(batch.pk)
            ).exists()
        )
        self.assertFalse(
            AuditEvent.objects.filter(action="credits.batch_downloaded").exists()
        )

    def test_reproduction_only_the_new_batch_is_executable(self):
        # De reproductie uit de audit: ronde 1 terug, ronde 2 betaalt opnieuw.
        first = self.batch()
        self.reverse(first)
        self.create_batch()
        second = CreditPayoutBatch.objects.exclude(pk=first.pk).get()
        old = self.download(first)
        new = self.download(second)
        self.assertNotIn(b"<CtrlSum>50.00</CtrlSum>", old.content)
        self.assertEqual(new.status_code, 200)
        self.assertIn(b"<CtrlSum>50.00</CtrlSum>", new.content)

    def test_the_detail_page_hides_the_bank_file_button_once_reversed(self):
        batch = self.batch()
        page = self.client.get(reverse("credit_payout_detail", args=[batch.pk]))
        self.assertContains(page, "Bankbestand</button>", html=False)
        self.assertContains(
            page, f'data-passkey-success-url="{reverse("credit_payout_file", args=[batch.pk])}"', html=False
        )
        self.reverse(batch)
        page = self.client.get(reverse("credit_payout_detail", args=[batch.pk]))
        self.assertNotContains(page, "Bankbestand</button>", html=False)
        self.assertNotContains(page, reverse("credit_payout_file", args=[batch.pk]))
        self.assertContains(page, reverse("credit_payout_overview", args=[batch.pk]))

    def test_the_overview_is_not_an_executable_instruction(self):
        batch = self.batch()
        self.reverse(batch)
        response = self.client.get(reverse("credit_payout_overview", args=[batch.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8-sig")
        self.assertTrue(body.startswith("TERUGGEDRAAID - dit is geen bankopdracht"))
        self.assertNotIn("NL91ABNA0417164300", body)
        self.assertIn("...4300", body)
        self.assertNotIn("<", body)
        self.assertTrue(
            AuditEvent.objects.filter(action="credits.batch_overview_downloaded").exists()
        )

    def test_a_downloaded_file_needs_a_bank_rejection_before_reversal(self):
        batch = self.batch()
        self.assertEqual(self.download(batch).status_code, 200)
        batch.refresh_from_db()
        self.assertIsNotNone(batch.file_downloaded_at)

        self.reverse(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.status, CreditPayoutBatch.Status.FINAL)
        self.assertEqual(
            summarise(self.volunteer).result_for("uitbetaling").balance, Decimal("0.00")
        )

        self.reverse(batch, bank_rejected="on")
        batch.refresh_from_db()
        self.assertEqual(batch.status, CreditPayoutBatch.Status.REVERSED)
        self.assertTrue(batch.reversal_bank_rejected)
        self.assertEqual(
            summarise(self.volunteer).result_for("uitbetaling").balance, Decimal("50.00")
        )
        event = AuditEvent.objects.get(action="credits.batch_reversed")
        self.assertIs(event.details["bank_rejected"], True)

    def test_the_service_refuses_without_confirmation_too(self):
        batch = self.batch()
        self.download(batch)
        batch.refresh_from_db()
        with self.assertRaises(BankRejectionRequired):
            reverse_batch(batch, actor=self.admin, reason="x")
        self.assertTrue(reverse_batch(batch, actor=self.admin, reason="x", bank_rejected=True))

    def test_the_first_download_moment_is_kept(self):
        batch = self.batch()
        self.download(batch)
        batch.refresh_from_db()
        first = batch.file_downloaded_at
        self.download(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.file_downloaded_at, first)
