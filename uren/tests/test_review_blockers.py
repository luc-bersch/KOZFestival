"""Independent-review reproductions through retention, approval and payout callers."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from uren.accounting import pin_period
from uren.credits_engine import (
    HourPot, _EntryHours, _build_facts, _collect_entries, _validity_entries,
    build_context, summarise,
)
from uren.models import (
    AuditEvent, CreditAwardNotice, CreditCondition, CreditEntry, CreditRule,
    CreditType, FinancialPeriod, Notification, PayoutAccount, PlatformSettings,
    SpecialDay, TimeEntry,
)
from uren.payouts import accounts_with_credits, create_batch, payout_preview
from uren.retention import enforce_retention
from .factories import mark_recent, passkey, user


@override_settings(TIME_ZONE="UTC", PRIVACY_HOURS_RETENTION_YEARS=1)
class FinancialReviewBlockers(TestCase):
    def setUp(self):
        self.person = user(username="review-worker")
        self.admin = user(username="review-admin", is_admin=True, is_volunteer=False)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        self.money = CreditType.objects.get(key="uitbetaling")
        self.platform = PlatformSettings.objects.create(pk=1,
            payout_debtor_name="Review Club", payout_debtor_iban="NL02ABNA0123456789")
        PayoutAccount.objects.create(user=self.person, holder_name=self.person.full_name,
                                    iban="NL91ABNA0417164300")

    def entry(self, start, hours, pause=0):
        return TimeEntry.objects.create(volunteer=self.person, started_at=start,
            ended_at=start+timedelta(hours=hours), break_minutes=pause,
            source="manual", status="approved")

    def night_rule(self, combine="sum"):
        self.money.combine = combine
        self.money.save(update_fields=("combine",))
        start = (timezone.now()-timedelta(days=400)).replace(hour=23, minute=0, second=0, microsecond=0)
        entry = self.entry(start, 8, pause=31)
        day = SpecialDay.objects.create(key="review_night", name="Nachtvenster",
            starts_at=start+timedelta(hours=1), ends_at=start+timedelta(hours=3, minutes=21))
        rule = CreditRule.objects.create(credit_type=self.money, name="Nachtvergoeding",
            payout_kind="fixed", amount=100, valid_from=day.starts_at.date(),
            hours_scope="day", hours_special_day=day)
        CreditCondition.objects.create(rule=rule, kind="min_day", special_day=day,
                                       threshold_hours=Decimal("2.20"))
        return entry, day, rule

    def check_night_retention(self, combine):
        _entry, day, rule = self.night_rule(combine)
        # One original distribution: F(201)-F(60), not a new rate calculated
        # from the rounded minutes left after clipping the first hour.
        expected_minutes = (449 * 201 // 480) - (449 * 60 // 480)
        self.assertEqual(expected_minutes, 132)
        scoped = _validity_entries(_collect_entries(self.person, 1), rule)
        self.assertEqual(_build_facts(scoped, [day]).day_minutes[day.pk], expected_minutes)
        before = summarise(self.person)
        self.assertEqual(before.result_for("uitbetaling").earned, Decimal("100.00"))
        enforce_retention()
        self.assertFalse(TimeEntry.objects.filter(volunteer=self.person).exists())
        after = summarise(self.person)
        self.assertEqual(after.day_minutes[day.key], expected_minutes)
        self.assertEqual(after.result_for("uitbetaling").earned, Decimal("100.00"))
        enforce_retention()
        self.assertEqual(summarise(self.person).result_for("uitbetaling").balance, Decimal("100.00"))

    def test_midnight_clipping_and_retention_agree_for_sum(self):
        self.check_night_retention("sum")

    def test_midnight_clipping_and_retention_agree_for_highest(self):
        self.check_night_retention("highest")

    def test_clipped_pot_keeps_original_allocation_when_consuming_part_of_window(self):
        _entry, day, rule = self.night_rule()
        pot = HourPot(_validity_entries(_collect_entries(self.person, 1), rule))
        self.assertEqual(pot.available(day), 132)
        self.assertEqual(pot.consume(70, day), 70)
        self.assertEqual(pot.available(day), 62)
        self.assertEqual(pot.consume(500, day), 62)
        self.assertEqual(pot.available(day), 0)

    def test_allocations_use_exact_microseconds_even_across_wide_retention_buckets(self):
        start = datetime(1, 1, 1, tzinfo=UTC)
        end = datetime(9999, 1, 1, tzinfo=UTC)
        source = _EntryHours(start, end, 1, 3, 3)
        pot = HourPot([source])
        self.assertEqual(pot.consume(1), 1)
        self.assertEqual(pot.available(), 2)
        self.assertEqual(pot.consume(1), 1)
        self.assertEqual(pot.available(), 1)

    def test_new_ledger_type_survives_pinned_terms_without_new_historical_earnings(self):
        self.entry(timezone.now()-timedelta(days=2), 1)
        CreditRule.objects.create(credit_type=self.money, name="Oorspronkelijk tarief", amount=5)
        pin_period(self.person)
        old_context = build_context()
        extra = CreditType.objects.create(key="review_extra", name="Nieuw tegoed",
            unit="money", decimals=2, payable=True)
        CreditRule.objects.create(credit_type=extra, name="Nieuw tarief", amount=1000)
        CreditEntry.objects.create(user=self.person, credit_type=extra, kind="adjustment",
            amount=25, hours_cycle=1, reason="Nieuwe tegoedsoort, bestaande aanspraak")
        for mode, options in (
            ("all", {}), ("explicit type", {"credit_types": [extra]}),
            ("filtered context", {"context": build_context(credit_types=[extra])}),
            ("reused unfiltered context", {"context": old_context}),
        ):
            with self.subTest(mode=mode):
                summary = summarise(self.person, **options)
                result = summary.result_for(extra.key)
                self.assertIsNotNone(result)
                self.assertEqual(result.earned, Decimal("0.00"))
                self.assertEqual(result.balance, Decimal("25.00"))
                if mode in {"explicit type", "filtered context"}:
                    self.assertEqual(len(summary.results), 1)
        self.assertEqual(summarise(self.person, credit_types=[]).results, [])
        historical = summarise(self.person, cycle=1, historical=True, ledger=False)
        self.assertEqual(historical.result_for(extra.key).earned, Decimal("0"))
        exported = self.client.get(reverse("credits_export", args=["csv"]), {"credit_type": extra.pk})
        self.assertContains(exported, "Nieuw tegoed")
        self.assertIn(";25,00;", exported.content.decode("utf-8-sig"))
        amounts = {row.credit_type.pk: row.amount for row in payout_preview().candidates}
        self.assertEqual(amounts, {self.money.pk: Decimal("5"), extra.pk: Decimal("25")})
        batch, _ = create_batch(actor=self.admin, execution_date=timezone.localdate(), platform=self.platform)
        self.assertEqual(batch.total, Decimal("30"))
        self.assertEqual(summarise(self.person).result_for(extra.key).balance, Decimal("0"))

    def test_inactive_new_ledger_type_is_still_visible_without_current_rule_earnings(self):
        pin_period(self.person)
        extra = CreditType.objects.create(key="review_archived", name="Oud tegoed", active=False)
        CreditEntry.objects.create(user=self.person, credit_type=extra, kind="adjustment", amount=-25, hours_cycle=1)
        result = summarise(self.person).result_for(extra.key)
        self.assertIsNotNone(result)
        self.assertEqual(result.earned, Decimal("0"))
        self.assertEqual(result.balance, Decimal("-25"))

    def test_retained_current_hours_remain_exportable_and_payable_without_a_ledger(self):
        self.entry(timezone.now()-timedelta(days=400), 10)
        CreditRule.objects.create(credit_type=self.money, name="Uurtarief", amount=5)
        enforce_retention()
        self.assertFalse(TimeEntry.objects.filter(volunteer=self.person).exists())
        self.assertFalse(CreditEntry.objects.filter(user=self.person).exists())
        self.assertTrue(FinancialPeriod.objects.get(user=self.person).retained_inputs["buckets"])
        self.assertEqual(summarise(self.person).result_for("uitbetaling").balance, Decimal("50"))
        self.assertIn(self.person, accounts_with_credits())
        preview = payout_preview()
        self.assertEqual([(row.user.pk, row.amount) for row in preview.candidates], [(self.person.pk, Decimal("50"))])
        exported = self.client.get(reverse("credits_export", args=["csv"]))
        self.assertContains(exported, self.person.full_name)
        self.assertIn(";50,00;", exported.content.decode("utf-8-sig"))
        batch, _ = create_batch(actor=self.admin, execution_date=timezone.localdate(), platform=self.platform)
        self.assertEqual(batch.total, Decimal("50"))
        self.assertEqual(summarise(self.person).result_for("uitbetaling").balance, Decimal("0"))
        self.assertEqual(payout_preview().candidates, [])


class NotificationReviewBlockers(TransactionTestCase):
    """Use real request commits so deferred foreign-key failures cannot hide."""

    serialized_rollback = True

    def setUp(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.admin = user(username="notice-review-admin", is_admin=True, is_volunteer=False)
        self.person = user(username="notice-review-worker")
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        money, _ = CreditType.objects.get_or_create(key="uitbetaling", defaults={"name": "Geld", "unit": "money", "decimals": 2, "payable": True})
        self.rule = CreditRule.objects.create(name="Historische mijlpaal", credit_type=money,
            amount=100, payout_kind="fixed", notify_on_award=True)
        CreditCondition.objects.create(rule=self.rule, kind="min_total", threshold_hours=2)
        self.entry(1, "approved")
        pin_period(self.person)

    def entry(self, days_ago, status):
        start = timezone.now()-timedelta(days=days_ago)
        return TimeEntry.objects.create(volunteer=self.person, started_at=start,
            ended_at=start+timedelta(hours=1), source="manual", status=status)

    def approve(self, entry):
        response = self.client.post(reverse("entry_approve", args=[entry.pk]))
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.status, "approved")
        self.assertTrue(AuditEvent.objects.filter(action="entry.approved", target_id=str(entry.pk)).exists())

    def delete_rule(self):
        response = self.client.post(reverse("credit_rule_delete", args=[self.rule.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(CreditRule.objects.filter(pk=self.rule.pk).exists())

    def assert_one_award(self):
        notices = Notification.objects.filter(user=self.person, kind=Notification.Kind.CREDIT_AWARDED)
        self.assertEqual(notices.count(), 1)
        self.assertIn("Historische mijlpaal", notices.get().body)
        self.assertEqual(CreditAwardNotice.objects.filter(user=self.person).count(), 1)

    def test_approval_after_pinned_rule_deletion_commits_and_notifies_once(self):
        self.delete_rule()
        self.approve(self.entry(2, "pending"))
        self.assert_one_award()
        self.approve(self.entry(3, "pending"))
        self.assert_one_award()
        self.assertEqual(summarise(self.person).result_for("uitbetaling").balance, Decimal("100"))

    def test_deleting_rule_keeps_an_existing_notice_and_does_not_notify_again(self):
        self.approve(self.entry(2, "pending"))
        self.assert_one_award()
        self.delete_rule()
        self.assert_one_award()
        self.approve(self.entry(3, "pending"))
        self.assert_one_award()
