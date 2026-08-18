from datetime import datetime, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from uren.credits_engine import summarise
from uren.models import (
    CreditCondition,
    CreditRule,
    CreditType,
    SpecialDay,
    TimeEntry,
)

from .factories import user


def moment(day, hour, minute=0):
    return timezone.make_aware(datetime(2026, 8, day, hour, minute))


def approved(volunteer, start, hours, break_minutes=0):
    return TimeEntry.objects.create(
        volunteer=volunteer,
        started_at=start,
        ended_at=start + timedelta(hours=hours),
        source=TimeEntry.Source.MANUAL,
        status=TimeEntry.Status.APPROVED,
        break_minutes=break_minutes,
    )


def rule(credit_type, **overrides):
    values = {
        "credit_type": credit_type,
        "name": "Regel",
        "payout_kind": CreditRule.Payout.PER_HOUR,
        "amount": Decimal("1"),
        "order": 0,
    }
    values.update(overrides)
    return CreditRule.objects.create(**values)


class EngineBaseTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.money = CreditType.objects.get(key="uitbetaling")
        self.tokens = CreditType.objects.get(key="munten")
        self.now = moment(25, 12)

    def earned(self, key):
        summary = summarise(self.volunteer, now=self.now)
        return summary.result_for(key).earned


class PerHourRuleTests(EngineBaseTests):
    def test_a_rate_per_hour_multiplies_the_approved_hours(self):
        approved(self.volunteer, moment(20, 8), 4)
        rule(self.money, amount=Decimal("5"))
        self.assertEqual(self.earned("uitbetaling"), Decimal("20.00"))

    def test_rounding_down_and_up_change_the_counted_hours(self):
        approved(self.volunteer, moment(20, 8), 1)
        entry = approved(self.volunteer, moment(21, 8), 1)
        entry.ended_at = entry.started_at + timedelta(minutes=30)
        entry.save()
        exact = rule(self.money, amount=Decimal("10"))
        self.assertEqual(self.earned("uitbetaling"), Decimal("15.00"))

        exact.rounding = CreditRule.Rounding.DOWN
        exact.save()
        self.assertEqual(self.earned("uitbetaling"), Decimal("10.00"))

        exact.rounding = CreditRule.Rounding.UP
        exact.save()
        self.assertEqual(self.earned("uitbetaling"), Decimal("20.00"))

    def test_a_ceiling_caps_the_payout(self):
        approved(self.volunteer, moment(20, 8), 10)
        rule(self.money, amount=Decimal("5"), max_amount=Decimal("30"))
        self.assertEqual(self.earned("uitbetaling"), Decimal("30.00"))

    def test_a_break_is_not_paid(self):
        approved(self.volunteer, moment(20, 8), 8, break_minutes=30)
        rule(self.money, amount=Decimal("6"))
        # 7,5 uur × € 6,00
        self.assertEqual(self.earned("uitbetaling"), Decimal("45.00"))

    def test_hours_from_an_earlier_period_do_not_count(self):
        approved(self.volunteer, moment(20, 8), 4)
        rule(self.money, amount=Decimal("5"))
        self.volunteer.current_hours_cycle += 1
        self.volunteer.save(update_fields=("current_hours_cycle",))
        self.assertEqual(self.earned("uitbetaling"), Decimal("0.00"))

    def test_hours_still_awaiting_review_do_not_count(self):
        entry = approved(self.volunteer, moment(20, 8), 4)
        entry.status = TimeEntry.Status.PENDING
        entry.save()
        rule(self.money, amount=Decimal("5"))
        summary = summarise(self.volunteer, now=self.now)
        self.assertEqual(summary.result_for("uitbetaling").earned, Decimal("0.00"))
        self.assertEqual(summary.pending_minutes, 240)

    def test_a_rule_outside_its_validity_window_is_skipped(self):
        approved(self.volunteer, moment(20, 8), 4)
        rule(
            self.money,
            amount=Decimal("5"),
            valid_from=datetime(2026, 9, 1).date(),
        )
        self.assertEqual(self.earned("uitbetaling"), Decimal("0.00"))


class MilestoneRuleTests(EngineBaseTests):
    def make_milestone(self, hours, amount, repeat=False):
        milestone = rule(
            self.tokens,
            name="Mijlpaal",
            payout_kind=CreditRule.Payout.FIXED,
            amount=Decimal(amount),
            repeat_per_threshold=repeat,
        )
        CreditCondition.objects.create(
            rule=milestone,
            kind=CreditCondition.Kind.MIN_HOURS_TOTAL,
            threshold_hours=Decimal(hours),
        )
        return milestone

    def test_just_below_the_threshold_pays_nothing(self):
        approved(self.volunteer, moment(20, 8), 14)
        self.make_milestone(15, 10)
        self.assertEqual(self.earned("munten"), Decimal("0"))

    def test_exactly_on_the_threshold_pays_out(self):
        approved(self.volunteer, moment(20, 8), 15)
        self.make_milestone(15, 10)
        self.assertEqual(self.earned("munten"), Decimal("10"))

    def test_a_single_milestone_pays_once_however_many_hours(self):
        approved(self.volunteer, moment(20, 8), 40)
        self.make_milestone(15, 10)
        self.assertEqual(self.earned("munten"), Decimal("10"))

    def test_a_repeating_milestone_pays_per_completed_threshold(self):
        approved(self.volunteer, moment(20, 8), 16)
        approved(self.volunteer, moment(22, 8), 16)
        self.make_milestone(15, 10, repeat=True)
        self.assertEqual(self.earned("munten"), Decimal("20"))

    def test_the_summary_reports_how_much_is_left_to_go(self):
        approved(self.volunteer, moment(20, 8), 11)
        self.make_milestone(15, 10)
        result = summarise(self.volunteer, now=self.now).result_for("munten")
        self.assertTrue(result.milestone_rules_exist)
        self.assertFalse(result.milestone_reached)
        self.assertEqual(result.minutes_to_go, 240)


class SpecialDayRuleTests(EngineBaseTests):
    def setUp(self):
        super().setUp()
        self.day = SpecialDay.objects.create(
            key="opbouwdag",
            name="Opbouwdag",
            starts_at=moment(20, 6),
            ends_at=moment(20, 20),
        )

    def day_rule(self, **overrides):
        values = {
            "name": "Opbouwdag",
            "payout_kind": CreditRule.Payout.FIXED,
            "amount": Decimal("100"),
            "hours_scope": CreditRule.HoursScope.DAY,
            "hours_special_day": self.day,
        }
        values.update(overrides)
        return rule(self.money, **values)

    def test_hours_inside_the_window_meet_the_minimum(self):
        approved(self.volunteer, moment(20, 8), 8)
        day_rule = self.day_rule()
        CreditCondition.objects.create(
            rule=day_rule,
            kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
            special_day=self.day,
            threshold_hours=Decimal(8),
        )
        self.assertEqual(self.earned("uitbetaling"), Decimal("100.00"))

    def test_hours_outside_the_window_do_not_count_towards_the_day(self):
        approved(self.volunteer, moment(21, 8), 8)
        day_rule = self.day_rule()
        CreditCondition.objects.create(
            rule=day_rule,
            kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
            special_day=self.day,
            threshold_hours=Decimal(8),
        )
        self.assertEqual(self.earned("uitbetaling"), Decimal("0.00"))

    def test_only_the_overlapping_part_of_a_shift_counts(self):
        # 04:00–12:00, waarvan 06:00–12:00 binnen het venster valt.
        approved(self.volunteer, moment(20, 4), 8)
        self.day_rule(
            payout_kind=CreditRule.Payout.PER_HOUR, amount=Decimal("5")
        )
        self.assertEqual(self.earned("uitbetaling"), Decimal("30.00"))

    def test_a_night_shift_across_midnight_counts_inside_the_window(self):
        night = SpecialDay.objects.create(
            key="nacht",
            name="Nacht",
            starts_at=moment(20, 22),
            ends_at=moment(21, 6),
        )
        approved(self.volunteer, moment(20, 20), 10)
        rule(
            self.money,
            name="Nachtvergoeding",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("5"),
            hours_scope=CreditRule.HoursScope.DAY,
            hours_special_day=night,
        )
        # 20:00–06:00, waarvan 22:00–06:00 binnen het venster: acht uur.
        self.assertEqual(self.earned("uitbetaling"), Decimal("40.00"))

    def test_clocking_in_before_a_moment_is_a_condition(self):
        approved(self.volunteer, moment(20, 10), 6)
        day_rule = self.day_rule()
        CreditCondition.objects.create(
            rule=day_rule,
            kind=CreditCondition.Kind.CLOCK_IN_BEFORE,
            special_day=self.day,
            moment=moment(20, 9),
        )
        self.assertEqual(self.earned("uitbetaling"), Decimal("0.00"))

        TimeEntry.objects.all().delete()
        approved(self.volunteer, moment(20, 8), 6)
        self.assertEqual(self.earned("uitbetaling"), Decimal("100.00"))

    def test_clocking_out_after_a_moment_is_a_condition(self):
        approved(self.volunteer, moment(20, 8), 4)
        day_rule = self.day_rule()
        CreditCondition.objects.create(
            rule=day_rule,
            kind=CreditCondition.Kind.CLOCK_OUT_AFTER,
            special_day=self.day,
            moment=moment(20, 18),
        )
        self.assertEqual(self.earned("uitbetaling"), Decimal("0.00"))

        TimeEntry.objects.all().delete()
        approved(self.volunteer, moment(20, 8), 11)
        self.assertEqual(self.earned("uitbetaling"), Decimal("100.00"))

    def test_all_conditions_must_hold_but_any_needs_only_one(self):
        approved(self.volunteer, moment(20, 8), 6)
        day_rule = self.day_rule()
        CreditCondition.objects.create(
            rule=day_rule,
            kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
            special_day=self.day,
            threshold_hours=Decimal(8),
        )
        CreditCondition.objects.create(
            rule=day_rule,
            kind=CreditCondition.Kind.CLOCK_IN_BEFORE,
            special_day=self.day,
            moment=moment(20, 9),
        )
        self.assertEqual(self.earned("uitbetaling"), Decimal("0.00"))

        day_rule.condition_operator = CreditRule.Operator.ANY
        day_rule.save()
        self.assertEqual(self.earned("uitbetaling"), Decimal("100.00"))


class ConsumptionTests(EngineBaseTests):
    """Het voorbeeld uit het bouwplan, doorgerekend."""

    def setUp(self):
        super().setUp()
        self.day = SpecialDay.objects.create(
            key="opbouwdag",
            name="Opbouwdag",
            starts_at=moment(20, 6),
            ends_at=moment(20, 20),
        )
        self.fixed = rule(
            self.money,
            name="Opbouwdag",
            payout_kind=CreditRule.Payout.FIXED,
            amount=Decimal("100"),
            hours_scope=CreditRule.HoursScope.DAY,
            hours_special_day=self.day,
            consumes_hours=True,
            order=1,
        )
        CreditCondition.objects.create(
            rule=self.fixed,
            kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
            special_day=self.day,
            threshold_hours=Decimal(8),
        )
        CreditCondition.objects.create(
            rule=self.fixed,
            kind=CreditCondition.Kind.CLOCK_IN_BEFORE,
            special_day=self.day,
            moment=moment(20, 9),
        )
        self.hourly = rule(
            self.money,
            name="Uurtarief",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("5"),
            order=2,
        )

    def work_22_hours(self):
        approved(self.volunteer, moment(20, 8), 8)
        approved(self.volunteer, moment(22, 8), 14)

    def test_the_fixed_day_rule_eats_its_own_hours(self):
        self.work_22_hours()
        self.assertEqual(self.earned("uitbetaling"), Decimal("170.00"))

    def test_without_consumption_the_same_hours_pay_twice(self):
        self.work_22_hours()
        self.fixed.consumes_hours = False
        self.fixed.save()
        self.assertEqual(self.earned("uitbetaling"), Decimal("210.00"))

    def test_an_unmet_condition_leaves_the_hours_on_the_hourly_rate(self):
        approved(self.volunteer, moment(20, 8), 6)
        approved(self.volunteer, moment(22, 8), 16)
        self.assertEqual(self.earned("uitbetaling"), Decimal("110.00"))

    def test_consumption_is_per_credit_type(self):
        self.work_22_hours()
        rule(
            self.tokens,
            name="Munten per uur",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("2"),
        )
        self.assertEqual(self.earned("uitbetaling"), Decimal("170.00"))
        self.assertEqual(self.earned("munten"), Decimal("44"))

    def test_an_excluded_special_day_keeps_its_hours_out_of_a_rule(self):
        self.work_22_hours()
        tokens_rule = rule(
            self.tokens,
            name="Munten per uur",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("2"),
        )
        tokens_rule.excluded_special_days.add(self.day)
        self.assertEqual(self.earned("munten"), Decimal("28"))

    def test_the_explanation_names_the_rule_and_the_amount(self):
        self.work_22_hours()
        result = summarise(self.volunteer, now=self.now).result_for("uitbetaling")
        self.assertEqual(len(result.outcomes), 2)
        self.assertIn("Opbouwdag", result.outcomes[0].explanation)
        self.assertIn("€ 100,00", result.outcomes[0].explanation)
        self.assertIn("tellen niet nog een keer mee", result.outcomes[0].explanation)
        self.assertIn("14 uur", result.outcomes[1].explanation)
        self.assertIn("€ 70,00", result.outcomes[1].explanation)


class CombineTests(EngineBaseTests):
    def setUp(self):
        super().setUp()
        approved(self.volunteer, moment(20, 8), 20)
        rule(
            self.tokens,
            name="Per uur",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("2"),
            order=1,
        )
        bonus = rule(
            self.tokens,
            name="Bonus",
            payout_kind=CreditRule.Payout.FIXED,
            amount=Decimal("10"),
            order=2,
        )
        CreditCondition.objects.create(
            rule=bonus,
            kind=CreditCondition.Kind.MIN_HOURS_TOTAL,
            threshold_hours=Decimal(15),
        )

    def test_rules_are_added_together_by_default(self):
        self.assertEqual(self.earned("munten"), Decimal("50"))

    def test_the_highest_rule_wins_when_configured(self):
        self.tokens.combine = CreditType.Combine.HIGHEST
        self.tokens.save()
        self.assertEqual(self.earned("munten"), Decimal("40"))
        result = summarise(self.volunteer, now=self.now).result_for("munten")
        self.assertEqual(len(result.outcomes), 1)
        self.assertEqual(result.outcomes[0].rule.name, "Per uur")
