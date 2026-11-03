from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


def migrate_to_latest():
    """Na een test die terug migreert: weer helemaal naar voren.

    Terug naar alleen het doel van de test zou het schema laten staan op een
    oudere stand dan de tests daarna verwachten, zodra er een migratie bij komt.
    """
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())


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
            migrated = MigrationExecutor(connection)
            migrated.migrate(new_target)
            # De modellen van dát moment, niet de huidige: die kennen kolommen
            # die een latere migratie pas toevoegt.
            new = migrated.loader.project_state(new_target).apps
            CreditAwardNotice = new.get_model("uren", "CreditAwardNotice")
            CreditRule = new.get_model("uren", "CreditRule")
            restored = CreditAwardNotice.objects.get(pk=notice.pk)
            self.assertEqual(restored.rule_identity, rule.pk)
            self.assertEqual(restored.created_at, notice.created_at)
            CreditRule.objects.get(pk=rule.pk).delete()
            restored.refresh_from_db()
            self.assertIsNone(restored.rule_id)
            self.assertEqual(restored.rule_identity, rule.pk)
        finally:
            migrate_to_latest()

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
            # Alleen deze kolom: het huidige User-model kan velden hebben die
            # op dit migratieniveau nog niet bestaan.
            self.assertEqual(
                User.objects.filter(pk=person.pk).values_list("current_hours_cycle", flat=True).get(), 2
            )
            period = FinancialPeriod.objects.get(user_id=person.pk, hours_cycle=1)
            self.assertIsNone(period.policy_id)
            self.assertEqual(period.earned, {str(credit_type.pk): "123.4500"})
        finally:
            migrate_to_latest()

    def test_batches_downloaded_before_the_upgrade_keep_their_download_moment(self):
        # FB-001: zonder deze aanvulling zou een al opgehaalde ronde na de
        # uitrol zonder bankbevestiging terug te draaien zijn.
        old_target = [("uren", "0048_snapshot_award_notices")]
        new_target = [("uren", "0049_payout_file_download")]
        executor = MigrationExecutor(connection)
        try:
            executor.migrate(old_target)
            old = executor.loader.project_state(old_target).apps
            Batch = old.get_model("uren", "CreditPayoutBatch")
            fetched = Batch.objects.create(reference="UITB-OUD-1", message_id="M1", execution_date="2026-09-01",
                                           debtor_name="Club", debtor_iban="NL02ABNA0123456789", sepa_format="x")
            untouched = Batch.objects.create(reference="UITB-OUD-2", message_id="M2", execution_date="2026-09-01",
                                             debtor_name="Club", debtor_iban="NL02ABNA0123456789", sepa_format="x")
            # Via het historische model: de huidige ``record_event`` kent
            # kolommen die er op dit schema nog niet zijn.
            Event = old.get_model("uren", "AuditEvent")
            first = Event.objects.create(action="credits.batch_downloaded", target_type="uren.creditpayoutbatch",
                                         target_id=str(fetched.pk), event_hash="a" * 64, sequence=1)
            Event.objects.create(action="credits.batch_downloaded", target_type="uren.creditpayoutbatch",
                                 target_id=str(fetched.pk), event_hash="b" * 64, sequence=2)
            MigrationExecutor(connection).migrate(new_target)
            from uren.models import CreditPayoutBatch
            self.assertEqual(CreditPayoutBatch.objects.get(pk=fetched.pk).file_downloaded_at, first.occurred_at)
            self.assertIsNone(CreditPayoutBatch.objects.get(pk=untouched.pk).file_downloaded_at)
        finally:
            migrate_to_latest()
