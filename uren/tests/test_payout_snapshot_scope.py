from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from uren.credits_engine import summarise
from uren.models import CreditEntry, CreditRule, CreditType, FinancialPeriod, FinancialPolicyVersion, PayoutAccount, PlatformSettings, TimeEntry, User
from uren.payouts import create_batch
from .factories import user


class PayoutSnapshotScopeTests(TestCase):
    def setUp(self):
        self.admin = user(username="admin", is_admin=True)
        self.money = CreditType.objects.get(key="uitbetaling")
        self.rule = CreditRule.objects.create(credit_type=self.money, name="Tarief", amount=5)
        self.platform = PlatformSettings.objects.create(pk=1, payout_debtor_name="Club", payout_debtor_iban="NL02ABNA0123456789")

    def person(self, name, payable=False, blocked=False):
        person = user(username=name, status=User.Status.BLOCKED if blocked else User.Status.ACTIVE)
        TimeEntry.objects.create(volunteer=person, started_at=timezone.now()-timedelta(hours=2),
            ended_at=timezone.now()-timedelta(hours=1), status="approved", source="manual")
        if payable:
            PayoutAccount.objects.create(user=person, holder_name=person.full_name, iban="NL91ABNA0417164300")
        return person

    def batch(self):
        return create_batch(actor=self.admin, execution_date=timezone.localdate(), platform=self.platform)

    def test_noop_keeps_policy_live(self):
        person = self.person("missing-bank")
        self.assertIsNone(self.batch()[0])
        self.assertFalse(FinancialPeriod.objects.exists())
        self.assertFalse(FinancialPolicyVersion.objects.exists())
        self.rule.amount = 9
        self.rule.save()
        self.assertEqual(summarise(person).result_for("uitbetaling").balance, Decimal("9.00"))

    def test_success_pins_only_paid_accounts_and_preserves_balances(self):
        paid = self.person("paid", payable=True)
        missing = self.person("missing")
        blocked = self.person("blocked", payable=True, blocked=True)
        batch, preview = self.batch()
        self.assertEqual(batch.total, Decimal("5.00"))
        self.assertEqual({c.user.pk for c in preview.candidates}, {paid.pk})
        self.assertEqual(set(FinancialPeriod.objects.values_list("user_id", flat=True)), {paid.pk})
        self.rule.amount = 9
        self.rule.save()
        self.assertEqual(summarise(paid).result_for("uitbetaling").balance, Decimal("0.00"))
        for person in (missing, blocked):
            self.assertEqual(summarise(person).result_for("uitbetaling").balance, Decimal("9.00"))
        self.assertIsNone(self.batch()[0])

    def test_failed_bank_validation_rolls_back_snapshot_and_debit(self):
        self.person("paid", payable=True)
        with patch("uren.sepa.build_credit_transfer", side_effect=ValueError("invalid")):
            with self.assertRaises(ValueError):
                self.batch()
        self.assertFalse(FinancialPeriod.objects.exists())
        self.assertFalse(FinancialPolicyVersion.objects.exists())
        self.assertFalse(CreditEntry.objects.exists())

    def test_no_payable_type_does_not_pin(self):
        self.person("paid", payable=True)
        CreditType.objects.all().update(payable=False)
        self.assertIsNone(self.batch()[0])
        self.assertFalse(FinancialPeriod.objects.exists())
        self.assertFalse(FinancialPolicyVersion.objects.exists())

    def test_zero_balance_and_bank_mismatch_do_not_pin(self):
        zero = self.person("zero", payable=True)
        CreditEntry.objects.create(user=zero, credit_type=self.money, amount=-5,
            kind=CreditEntry.Kind.ADJUSTMENT, hours_cycle=1, reason="Correctie", created_by=self.admin)
        mismatch = self.person("mismatch", payable=True)
        PayoutAccount.objects.filter(user=mismatch).update(check_status=PayoutAccount.Check.MISMATCH)
        self.assertIsNone(self.batch()[0])
        self.assertFalse(FinancialPeriod.objects.exists())
        self.assertFalse(FinancialPolicyVersion.objects.exists())
