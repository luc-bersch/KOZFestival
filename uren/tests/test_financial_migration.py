from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class ConservativeFinancialMigrationTests(TransactionTestCase):
    serialized_rollback = True

    def test_award_notice_migration_preserves_identity_when_live_rule_is_deleted(self):
        old_target = [("uren", "0047_financial_period_exclusion")]
        new_target = [("uren", "0048_snapshot_award_notices")]
        executor = MigrationExecutor(connection)
        try:
            executor.migrate(old_target)
            old = executor.loader.project_state(old_target).apps
            person = old.get_model("uren", "User").objects.create(username="legacy-notice", full_name="Legacy")
            credit_type = old.get_model("uren", "CreditType").objects.create(key="legacy_notice", name="Tegoed")
            rule = old.get_model("uren", "CreditRule").objects.create(name="Historische regel", credit_type=credit_type, amount=1)
            notice = old.get_model("uren", "CreditAwardNotice").objects.create(user=person, rule=rule, hours_cycle=1)
            MigrationExecutor(connection).migrate(new_target)
            from uren.models import CreditAwardNotice, CreditRule
            restored = CreditAwardNotice.objects.get(pk=notice.pk)
            self.assertEqual(restored.rule_identity, rule.pk)
            self.assertEqual(restored.created_at, notice.created_at)
            CreditRule.objects.get(pk=rule.pk).delete()
            restored.refresh_from_db()
            self.assertIsNone(restored.rule_id)
            self.assertEqual(restored.rule_identity, rule.pk)
        finally:
            MigrationExecutor(connection).migrate(new_target)

    def test_legacy_freeze_is_preserved_without_inventing_historical_terms(self):
        old_target = [("uren", "0044_payout_self_declared")]
        new_target = [("uren", "0048_snapshot_award_notices")]
        executor = MigrationExecutor(connection)
        try:
            executor.migrate(old_target)
            old = executor.loader.project_state(old_target).apps
            person = old.get_model("uren", "User").objects.create(
                username="legacy-valuation", full_name="Legacy", current_hours_cycle=2,
            )
            credit_type = old.get_model("uren", "CreditType").objects.create(
                key="legacy_money", name="Legacy money", unit="money", decimals=2,
            )
            entry = old.get_model("uren", "CreditEntry").objects.create(
                user=person, credit_type=credit_type, amount=Decimal("123.45"),
                kind="frozen", hours_cycle=1, reason="Bestaande aanspraak",
            )
            MigrationExecutor(connection).migrate(new_target)
            from uren.models import CreditEntry, FinancialPeriod, User
            self.assertEqual(CreditEntry.objects.get(pk=entry.pk).amount, Decimal("123.45"))
            self.assertEqual(User.objects.get(pk=person.pk).current_hours_cycle, 2)
            period = FinancialPeriod.objects.get(user_id=person.pk, hours_cycle=1)
            self.assertIsNone(period.policy_id)
            self.assertEqual(period.earned, {str(credit_type.pk): "123.4500"})
        finally:
            MigrationExecutor(connection).migrate(new_target)
