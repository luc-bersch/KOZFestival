"""Tegoeden voor een opbouwseizoen (2.0).

Zeven besluiten van de eigenaar, elk met eigen tests:

1. uitreiken nooit boven het saldo, en geld nooit via uitreiken;
2. een nieuwe regel staat uit tot de beheerder hem aanzet;
3. een beloning per gewerkte dag met minstens X uur;
4. een jaarmaximum voor geld per persoon per kalenderjaar;
5. speciale dagen als reeks ("elke zaterdag van … t/m …");
6. een omschrijving op het afschrift met platform en jaar;
7. een mislukte uitbetaalronde noemt de persoon.
"""

import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.accounting import capture_policy, pin_period, restore_policy
from uren.credits_engine import build_context, summarise
from uren.forms import CreditHandoutForm, CreditRuleForm, SpecialDayForm
from uren.models import (
    AuditEvent,
    CreditCondition,
    CreditEntry,
    CreditPayoutBatch,
    CreditRule,
    CreditType,
    PayoutAccount,
    PlatformSettings,
    SpecialDay,
    TimeEntry,
)
from uren.payouts import (
    create_batch,
    payout_preview,
    record_handout,
    remittance_for,
    reverse_batch,
)

from .factories import mark_recent, passkey, user


NL_IBAN = "NL91ABNA0417164300"
CLUB_IBAN = "NL02ABNA0123456789"


def local(year, month, day, hour, minute=0):
    return timezone.make_aware(datetime(year, month, day, hour, minute))


def work(volunteer, start, hours=0, *, minutes=0, break_minutes=0):
    return TimeEntry.objects.create(
        volunteer=volunteer,
        started_at=start,
        ended_at=start + timedelta(hours=hours, minutes=minutes),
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


def saturdays(**overrides):
    """Elke zaterdag van 5 september t/m 28 november 2026, 09:00–18:00."""
    values = {
        "key": "zaterdag",
        "name": "Zaterdagen",
        "weekdays": "5",
        "repeat_from": date(2026, 9, 5),
        "repeat_until": date(2026, 11, 28),
        "daily_starts": time(9),
        "daily_ends": time(18),
    }
    values.update(overrides)
    return SpecialDay.objects.create(**values)


class SeasonBase(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.tokens = CreditType.objects.get(key="munten")
        self.money = CreditType.objects.get(key="uitbetaling")
        self.ticket = CreditType.objects.get(key="weekendticket")

    def result(self, key, **kwargs):
        return summarise(self.volunteer, **kwargs).result_for(key)

    def earned(self, key):
        return self.result(key).earned


# ---------------------------------------------------------------------------
# 1. Uitreiken nooit boven het saldo, geld nooit via uitreiken
# ---------------------------------------------------------------------------


class HandoutLimitTests(SeasonBase):
    def setUp(self):
        super().setUp()
        self.admin = user(
            username="beheerder", full_name="Bea Beheerder", is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        # 6 uur × 10 munten = 60 munten verdiend.
        rule(self.tokens, amount=Decimal("10"))
        work(self.volunteer, local(2026, 9, 5, 9), 6)
        self.url = reverse("credit_balance_detail", args=[self.volunteer.pk])

    def hand_out(self, credit_type, amount, operation=None):
        mark_recent(self.client, self.key)
        return self.client.post(self.url, {
            "actie": "uitreiken",
            "operation_id": operation or str(uuid.uuid4()),
            "uitreiken-credit_type": credit_type.pk,
            "uitreiken-amount": str(amount),
            "uitreiken-reason": "Opgehaald bij de balie",
        })

    def test_more_than_the_balance_is_refused_with_the_open_amount(self):
        response = self.hand_out(self.tokens, 999)
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Er staat nog 60 munten open; meer uitreiken kan niet. Boek eerst "
            "een correctie met reden als je iemand extra wilt geven.",
        )
        self.assertFalse(CreditEntry.objects.filter(kind=CreditEntry.Kind.PAYOUT).exists())
        self.assertEqual(self.result("munten").balance, Decimal("60"))
        self.assertFalse(AuditEvent.objects.filter(action="credits.handout_recorded").exists())

    def test_exactly_the_balance_is_allowed_and_then_nothing_more(self):
        self.assertEqual(self.hand_out(self.tokens, 60).status_code, 302)
        self.assertEqual(self.result("munten").balance, Decimal("0"))
        response = self.hand_out(self.tokens, 1)
        self.assertContains(response, "Er staat niets open voor Munten; uitreiken kan niet.")
        self.assertEqual(CreditEntry.objects.filter(kind=CreditEntry.Kind.PAYOUT).count(), 1)

    def test_a_ticket_that_was_never_earned_cannot_be_handed_out(self):
        response = self.hand_out(self.ticket, 2)
        self.assertContains(response, "Er staat niets open voor Weekendticket")
        self.assertFalse(CreditEntry.objects.exists())

    def test_after_a_correction_the_extra_can_be_handed_out(self):
        CreditEntry.objects.create(
            user=self.volunteer, credit_type=self.ticket,
            kind=CreditEntry.Kind.ADJUSTMENT, amount=Decimal("2"),
            hours_cycle=self.volunteer.current_hours_cycle, reason="Extra voor de crew",
        )
        self.assertEqual(self.hand_out(self.ticket, 2).status_code, 302)
        self.assertEqual(self.result("weekendticket").balance, Decimal("0"))

    def test_money_is_never_handed_out(self):
        work(self.volunteer, local(2026, 9, 6, 9), 4)
        rule(self.money, amount=Decimal("5"))
        response = self.hand_out(self.money, 10)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "uitbetaalronde")
        self.assertFalse(CreditEntry.objects.filter(credit_type=self.money).exists())

    def test_money_is_not_offered_in_the_handout_form(self):
        form = CreditHandoutForm()
        offered = {value for value, _label in form.fields["credit_type"].choices if value}
        self.assertNotIn(self.money.pk, {int(str(value)) for value in offered})
        self.assertIn(self.tokens.pk, {int(str(value)) for value in offered})
        bound = CreditHandoutForm({"credit_type": self.money.pk, "amount": "1"})
        self.assertFalse(bound.is_valid())
        self.assertIn("uitbetaalronde", bound.errors["credit_type"][0])

    def test_the_service_checks_the_balance_itself(self):
        with self.assertRaisesMessage(ValidationError, "Er staat nog 60 munten open"):
            record_handout(account=self.volunteer, credit_type=self.tokens,
                           amount=Decimal("61"), reason="", actor=self.admin)
        with self.assertRaisesMessage(ValidationError, "uitbetaalronde"):
            record_handout(account=self.volunteer, credit_type=self.money,
                           amount=Decimal("1"), reason="", actor=self.admin)
        entry = record_handout(account=self.volunteer, credit_type=self.tokens,
                               amount=Decimal("60"), reason="", actor=self.admin)
        self.assertEqual(entry.amount, Decimal("-60"))

    def test_a_repeated_submission_stays_exactly_once(self):
        operation = str(uuid.uuid4())
        self.assertEqual(self.hand_out(self.tokens, 40, operation).status_code, 302)
        self.assertEqual(self.hand_out(self.tokens, 40, operation).status_code, 302)
        self.assertEqual(CreditEntry.objects.filter(operation_id=operation).count(), 1)
        self.assertEqual(self.result("munten").balance, Decimal("20"))


# ---------------------------------------------------------------------------
# 2. Een nieuwe regel staat uit tot de beheerder hem aanzet
# ---------------------------------------------------------------------------


class NewRuleStartsInactiveTests(SeasonBase):
    def setUp(self):
        super().setUp()
        self.admin = user(
            username="beheerder", full_name="Bea Beheerder", is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        work(self.volunteer, local(2026, 9, 5, 9), 5)

    def create(self, **extra):
        mark_recent(self.client, self.key)
        data = {
            "regel-name": "Munt per uur",
            "regel-credit_type": self.tokens.pk,
            "regel-payout_kind": CreditRule.Payout.PER_HOUR,
            "regel-amount": "1",
            "regel-hours_scope": CreditRule.HoursScope.ALL,
            "regel-rounding": CreditRule.Rounding.EXACT,
            "regel-condition_operator": CreditRule.Operator.ALL,
            "regel-order": "0",
        }
        data.update(extra)
        return self.client.post(reverse("credit_rules"), data, follow=True)

    def test_the_create_form_has_in_use_switched_off(self):
        form = CreditRuleForm(prefix="regel")
        self.assertFalse(form["active"].value())
        self.assertIn("Staat uit", form.fields["active"].help_text)
        page = self.client.get(reverse("credit_rules"))
        self.assertNotContains(page, 'name="regel-active" checked')

    def test_a_new_rule_does_not_count_until_switched_on(self):
        response = self.create()
        created = CreditRule.objects.get(name="Munt per uur")
        self.assertFalse(created.active)
        self.assertContains(response, "staat nog uit")
        self.assertEqual(self.earned("munten"), Decimal("0"))

        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_rule_toggle", args=[created.pk]), {"active": "1"}
        )
        self.assertRedirects(response, reverse("credit_rule_edit", args=[created.pk]))
        created.refresh_from_db()
        self.assertTrue(created.active)
        self.assertEqual(self.earned("munten"), Decimal("5"))
        event = AuditEvent.objects.filter(action="credits.rule_updated").latest("sequence")
        self.assertEqual(event.details["new"]["active"], True)

        mark_recent(self.client, self.key)
        self.client.post(
            reverse("credit_rule_toggle", args=[created.pk]),
            {"active": "0", "terug": "lijst"},
        )
        created.refresh_from_db()
        self.assertFalse(created.active)

    def test_switching_on_while_creating_is_an_explicit_choice(self):
        self.create(**{"regel-active": "on"})
        self.assertTrue(CreditRule.objects.get(name="Munt per uur").active)

    def test_existing_rules_keep_their_state_when_edited(self):
        existing = rule(self.tokens, name="Bestaand")
        self.assertTrue(existing.active)
        form = CreditRuleForm(instance=existing)
        self.assertTrue(form["active"].value())

    def test_toggle_needs_a_recent_passkey(self):
        existing = rule(self.tokens, name="Bestaand", active=False)
        self.client.post(reverse("credit_rule_toggle", args=[existing.pk]), {"active": "1"})
        existing.refresh_from_db()
        self.assertFalse(existing.active)


# ---------------------------------------------------------------------------
# 3. Per gewerkte dag met minstens X uur
# ---------------------------------------------------------------------------


class PerWorkedDayTests(SeasonBase):
    def per_day(self, **overrides):
        values = {
            "name": "Bouwdag",
            "payout_kind": CreditRule.Payout.PER_DAY,
            "amount": Decimal("2"),
            "min_hours_per_day": Decimal("4"),
        }
        values.update(overrides)
        return rule(self.tokens, **values)

    def test_each_day_with_enough_hours_counts_once(self):
        work(self.volunteer, local(2026, 9, 5, 9), 5)
        work(self.volunteer, local(2026, 9, 6, 9), 3)
        work(self.volunteer, local(2026, 9, 12, 9), 4)
        self.per_day()
        result = self.result("munten")
        self.assertEqual(result.earned, Decimal("4"))
        self.assertEqual(
            result.outcomes[0].explanation,
            "Bouwdag: 2 gewerkte dagen van ≥ 4 uur × 2 munten = 4 munten",
        )

    def test_hours_of_one_day_are_added_up(self):
        work(self.volunteer, local(2026, 9, 5, 9), 2)
        work(self.volunteer, local(2026, 9, 5, 13), 2)
        self.per_day()
        self.assertEqual(self.earned("munten"), Decimal("2"))
        self.assertIn("1 gewerkte dag van ≥ 4 uur", self.result("munten").outcomes[0].explanation)

    def test_a_shift_over_midnight_is_split_per_calendar_day(self):
        # Za 22:00 – zo 04:00: twee uur op zaterdag, vier op zondag.
        work(self.volunteer, local(2026, 9, 5, 22), 6)
        self.per_day()
        self.assertEqual(self.earned("munten"), Decimal("2"))
        self.per_day(name="Twee uur", min_hours_per_day=Decimal("2"), amount=Decimal("1"))
        self.assertEqual(self.earned("munten"), Decimal("4"))

    def test_a_break_counts_proportionally(self):
        work(self.volunteer, local(2026, 9, 5, 9), 4, break_minutes=30)
        self.per_day()
        self.assertEqual(self.earned("munten"), Decimal("0"))

    def test_rounding_applies_to_the_hours_of_each_day(self):
        work(self.volunteer, local(2026, 9, 5, 9), 3, minutes=30)
        self.per_day()
        self.assertEqual(self.earned("munten"), Decimal("0"))
        CreditRule.objects.update(rounding=CreditRule.Rounding.UP)
        self.assertEqual(self.earned("munten"), Decimal("2"))

    def test_the_maximum_caps_the_rule(self):
        for day in (5, 6, 12, 13):
            work(self.volunteer, local(2026, 9, day, 9), 5)
        self.per_day(max_amount=Decimal("5"))
        result = self.result("munten")
        self.assertEqual(result.earned, Decimal("5"))
        self.assertIn("afgetopt op 5 munten", result.outcomes[0].explanation)

    def test_validity_dates_limit_which_days_count(self):
        work(self.volunteer, local(2026, 9, 5, 9), 5)
        work(self.volunteer, local(2026, 9, 12, 9), 5)
        work(self.volunteer, local(2026, 9, 19, 9), 5)
        self.per_day(valid_from=date(2026, 9, 6), valid_through=date(2026, 9, 12))
        self.assertEqual(self.earned("munten"), Decimal("2"))

    def test_scope_limits_to_hours_inside_a_special_day(self):
        day = SpecialDay.objects.create(
            key="afbreek", name="Afbreekdag",
            starts_at=local(2026, 9, 5, 12), ends_at=local(2026, 9, 5, 23),
        )
        work(self.volunteer, local(2026, 9, 5, 9), 5)  # 2 uur binnen het venster
        work(self.volunteer, local(2026, 9, 6, 9), 5)  # buiten het venster
        self.per_day(hours_scope=CreditRule.HoursScope.DAY, hours_special_day=day,
                     min_hours_per_day=Decimal("2"))
        result = self.result("munten")
        self.assertEqual(result.earned, Decimal("2"))
        self.assertIn("op Afbreekdag", result.outcomes[0].explanation)

    def test_consuming_takes_only_the_qualifying_days(self):
        work(self.volunteer, local(2026, 9, 5, 9), 5)
        work(self.volunteer, local(2026, 9, 6, 9), 3)
        self.per_day(order=0, consumes_hours=True)
        rule(self.tokens, name="Per uur", amount=Decimal("1"), order=1)
        # 2 munten voor zaterdag; de 3 uur van zondag blijven voor het uurtarief.
        self.assertEqual(self.earned("munten"), Decimal("5"))

    def test_highest_rule_wins_also_with_a_per_day_rule(self):
        self.tokens.combine = CreditType.Combine.HIGHEST
        self.tokens.save()
        work(self.volunteer, local(2026, 9, 5, 9), 5)
        work(self.volunteer, local(2026, 9, 6, 9), 5)
        self.per_day(amount=Decimal("10"))
        rule(self.tokens, name="Per uur", amount=Decimal("1"))
        self.assertEqual(self.earned("munten"), Decimal("20"))

    def test_the_minimum_per_day_is_validated(self):
        incomplete = CreditRule(credit_type=self.tokens, name="x",
                                payout_kind=CreditRule.Payout.PER_DAY, amount=Decimal("1"))
        with self.assertRaises(ValidationError) as caught:
            incomplete.full_clean()
        self.assertIn("min_hours_per_day", caught.exception.message_dict)
        too_long = CreditRule(credit_type=self.tokens, name="x", amount=Decimal("1"),
                              payout_kind=CreditRule.Payout.PER_DAY,
                              min_hours_per_day=Decimal("25"))
        with self.assertRaises(ValidationError):
            too_long.full_clean()
        stray = CreditRule(credit_type=self.tokens, name="x", amount=Decimal("1"),
                           payout_kind=CreditRule.Payout.PER_HOUR,
                           min_hours_per_day=Decimal("4"))
        with self.assertRaises(ValidationError):
            stray.full_clean()

    def test_the_form_drops_a_minimum_for_other_kinds(self):
        form = CreditRuleForm({
            "name": "Per uur", "credit_type": self.tokens.pk,
            "payout_kind": CreditRule.Payout.PER_HOUR, "amount": "1",
            "min_hours_per_day": "4", "hours_scope": CreditRule.HoursScope.ALL,
            "rounding": CreditRule.Rounding.EXACT,
            "condition_operator": CreditRule.Operator.ALL, "order": "0",
        })
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.save().min_hours_per_day)

    def test_the_payout_label_names_the_minimum(self):
        self.assertEqual(self.per_day().payout_label,
                         "2 munten per gewerkte dag van minstens 4 uur")

    def test_a_pinned_period_keeps_the_minimum(self):
        work(self.volunteer, local(2026, 9, 5, 9), 5)
        per_day = self.per_day()
        pin_period(self.volunteer)
        per_day.min_hours_per_day = Decimal("6")
        per_day.save()
        self.assertEqual(self.earned("munten"), Decimal("2"))

    def test_a_day_is_the_local_calendar_day_across_the_clock_change(self):
        # 25 oktober 2026 duurt 25 uur. Een dienst van 00:30 tot 23:30 lokale
        # tijd valt helemaal op die ene dag.
        start = local(2026, 10, 25, 0, 30)
        TimeEntry.objects.create(
            volunteer=self.volunteer, started_at=start,
            ended_at=local(2026, 10, 25, 23, 30),
            source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.APPROVED,
        )
        self.per_day(min_hours_per_day=Decimal("23.5"))
        self.assertEqual(self.earned("munten"), Decimal("2"))


# ---------------------------------------------------------------------------
# 4. Jaarmaximum voor geld
# ---------------------------------------------------------------------------


class AnnualMaximumEngineTests(SeasonBase):
    def setUp(self):
        super().setUp()
        self.money.annual_max = Decimal("100")
        self.money.save()

    def test_earnings_above_the_maximum_are_not_earned(self):
        work(self.volunteer, local(2026, 9, 5, 9), 8)
        work(self.volunteer, local(2026, 9, 6, 9), 7)
        rule(self.money, name="Uurtarief", amount=Decimal("10"))
        result = self.result("uitbetaling")
        self.assertEqual(result.earned, Decimal("100.00"))
        self.assertTrue(result.annual_capped)
        self.assertEqual(
            result.explanations[-1], "Samen begrensd op jaarmaximum € 100,00"
        )

    def test_the_maximum_applies_across_rules(self):
        work(self.volunteer, local(2026, 9, 5, 9), 8)
        rule(self.money, name="Uurtarief", amount=Decimal("10"))
        rule(self.money, name="Bonus", payout_kind=CreditRule.Payout.FIXED,
             amount=Decimal("50"), order=1)
        self.assertEqual(self.earned("uitbetaling"), Decimal("100.00"))

    def test_below_the_maximum_nothing_changes(self):
        work(self.volunteer, local(2026, 9, 5, 9), 4)
        rule(self.money, amount=Decimal("10"))
        result = self.result("uitbetaling")
        self.assertEqual(result.earned, Decimal("40.00"))
        self.assertFalse(result.annual_capped)
        self.assertEqual(result.annual_cap_note, "")

    def test_only_a_payable_type_can_have_a_maximum(self):
        self.tokens.annual_max = Decimal("10")
        with self.assertRaises(ValidationError) as caught:
            self.tokens.full_clean()
        self.assertIn("annual_max", caught.exception.message_dict)
        self.money.annual_max = Decimal("0")
        with self.assertRaises(ValidationError):
            self.money.full_clean()

    def test_the_pinned_period_keeps_the_maximum(self):
        work(self.volunteer, local(2026, 9, 5, 9), 15)
        rule(self.money, amount=Decimal("10"))
        pin_period(self.volunteer)
        CreditType.objects.filter(pk=self.money.pk).update(annual_max=None)
        self.assertEqual(self.earned("uitbetaling"), Decimal("100.00"))


class AnnualMaximumPayoutTests(SeasonBase):
    def setUp(self):
        super().setUp()
        self.admin = user(username="beheerder", full_name="Bea Beheerder",
                          is_admin=True, is_volunteer=False)
        self.platform = PlatformSettings.objects.create(
            pk=1, name="KOZ Crew", payout_debtor_name="Stichting KOZ",
            payout_debtor_iban=CLUB_IBAN,
        )
        self.money.annual_max = Decimal("100")
        self.money.save()
        PayoutAccount.objects.create(user=self.volunteer, holder_name="Vera Vrijwilliger",
                                     iban=NL_IBAN)
        work(self.volunteer, local(2026, 9, 5, 9), 8)
        rule(self.money, amount=Decimal("10"))  # € 80

    def adjust(self, amount):
        CreditEntry.objects.create(
            user=self.volunteer, credit_type=self.money,
            kind=CreditEntry.Kind.ADJUSTMENT, amount=Decimal(amount),
            hours_cycle=self.volunteer.current_hours_cycle, reason="Extra",
        )

    def batch(self, execution_date):
        batch, _preview = create_batch(actor=self.admin, execution_date=execution_date,
                                       platform=self.platform)
        return batch

    def test_a_round_never_pays_more_than_what_is_left_of_the_year(self):
        first = self.batch(date(2026, 11, 10))
        self.assertEqual(first.total, Decimal("80.00"))
        self.adjust("50")
        preview = payout_preview(execution_date=date(2026, 12, 1))
        candidate = preview.candidates[0]
        self.assertEqual(candidate.amount, Decimal("20.00"))
        self.assertTrue(candidate.capped)
        self.assertEqual(
            candidate.cap_note,
            "begrensd op jaarmaximum € 100,00 voor 2026; € 30,00 blijft staan",
        )
        second = self.batch(date(2026, 12, 1))
        self.assertEqual(second.total, Decimal("20.00"))
        self.assertEqual(self.result("uitbetaling").balance, Decimal("30.00"))

        preview = payout_preview(execution_date=date(2026, 12, 15))
        self.assertEqual(preview.candidates, [])
        self.assertIn("jaarmaximum van € 100,00 voor 2026", preview.blocked[0].reason)

    def test_a_new_calendar_year_has_room_again(self):
        self.batch(date(2026, 11, 10))
        self.adjust("50")
        self.batch(date(2026, 12, 1))
        preview = payout_preview(execution_date=date(2027, 1, 5))
        self.assertEqual(preview.candidates[0].amount, Decimal("30.00"))
        self.assertFalse(preview.candidates[0].capped)

    def test_a_reversed_round_does_not_count(self):
        first = self.batch(date(2026, 11, 10))
        reverse_batch(first, actor=self.admin, reason="Geweigerd")
        self.adjust("50")
        preview = payout_preview(execution_date=date(2026, 11, 20))
        self.assertEqual(preview.candidates[0].amount, Decimal("100.00"))

    def test_the_year_is_the_execution_date_not_the_creation_date(self):
        self.batch(date(2027, 1, 4))
        self.adjust("50")
        preview = payout_preview(execution_date=date(2026, 12, 20))
        self.assertEqual(preview.candidates[0].amount, Decimal("50.00"))

    def test_the_maximum_is_part_of_the_credit_type_form(self):
        from uren.forms import CreditTypeForm

        form = CreditTypeForm(instance=self.money)
        self.assertIn("annual_max", form.fields)
        data = {
            "name": "Munten", "unit": CreditType.Unit.TOKEN, "unit_singular": "munt",
            "unit_plural": "munten", "decimals": "0", "combine": CreditType.Combine.SUM,
            "annual_max": "50", "visible_on_page": "on", "active": "on", "sort_order": "5",
        }
        form = CreditTypeForm(data, instance=self.tokens)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.save().annual_max)


# ---------------------------------------------------------------------------
# 5. Speciale dagen als reeks
# ---------------------------------------------------------------------------


class SeriesWindowTests(SeasonBase):
    def test_every_saturday_is_a_window_of_its_own(self):
        day = saturdays()
        windows = day.windows()
        self.assertEqual(len(windows), 13)
        self.assertEqual(day.starts_at, local(2026, 9, 5, 9))
        self.assertEqual(day.ends_at, local(2026, 11, 28, 18))
        # Na de klokwissel van 25 oktober blijft het 09:00 lokale tijd.
        self.assertIn((local(2026, 10, 24, 9), local(2026, 10, 24, 18)), windows)
        self.assertIn((local(2026, 10, 31, 9), local(2026, 10, 31, 18)), windows)
        self.assertEqual(local(2026, 10, 24, 9).utcoffset(), timedelta(hours=2))
        self.assertEqual(local(2026, 10, 31, 9).utcoffset(), timedelta(hours=1))

    def test_a_window_may_cross_midnight(self):
        day = saturdays(key="nacht", weekdays="4", daily_starts=time(20), daily_ends=time(4))
        first_start, first_end = day.windows()[0]
        self.assertEqual(first_start, local(2026, 9, 11, 20))
        self.assertEqual(first_end, local(2026, 9, 12, 4))
        self.assertIn("(tot de volgende dag)", day.series_label)

    def test_the_label_reads_naturally(self):
        self.assertEqual(saturdays().window_label,
                         "elke zaterdag van 5 sep t/m 28 nov 2026, 09:00–18:00")
        both = saturdays(key="weekend", weekdays="5,6")
        self.assertTrue(both.series_label.startswith("elke zaterdag en zondag"))

    def test_validation_of_a_series(self):
        empty = SpecialDay(key="leeg", name="Leeg", weekdays="0",
                           repeat_from=date(2026, 9, 1), repeat_until=date(2026, 9, 6),
                           daily_starts=time(9), daily_ends=time(18))
        # 1 t/m 6 september 2026 valt op di–zo: geen maandag.
        with self.assertRaisesMessage(ValidationError, "geen enkele gekozen weekdag"):
            empty.full_clean()
        backwards = SpecialDay(key="terug", name="Terug", weekdays="5",
                               repeat_from=date(2026, 9, 30), repeat_until=date(2026, 9, 1),
                               daily_starts=time(9), daily_ends=time(18))
        with self.assertRaises(ValidationError):
            backwards.full_clean()
        missing = SpecialDay(key="mist", name="Mist", weekdays="5")
        with self.assertRaises(ValidationError) as caught:
            missing.full_clean()
        self.assertIn("daily_starts", caught.exception.message_dict)

    def test_a_single_day_is_unchanged(self):
        day = SpecialDay.objects.create(
            key="opbouw", name="Opbouwdag",
            starts_at=local(2026, 8, 20, 20), ends_at=local(2026, 8, 21, 4),
        )
        self.assertFalse(day.is_series)
        self.assertEqual(day.windows(), [(day.starts_at, day.ends_at)])
        self.assertEqual(day.series_label, "")

    def test_the_form_creates_a_series(self):
        form = SpecialDayForm({
            "key": "zaterdag", "name": "Zaterdagen", "repeat": "on",
            "repeat_weekdays": ["5"], "repeat_from": "2026-09-05",
            "repeat_until": "2026-11-28", "daily_starts": "09:00", "daily_ends": "18:00",
            "show_on_dashboard": "on", "active": "on",
        })
        self.assertTrue(form.is_valid(), form.errors)
        day = form.save()
        self.assertEqual(day.weekdays, "5")
        self.assertEqual(day.occurrence_count, 13)
        edit = SpecialDayForm(instance=day)
        self.assertTrue(edit["repeat"].value())
        self.assertEqual(edit["repeat_weekdays"].value(), ["5"])

    def test_the_form_refuses_an_incomplete_series(self):
        form = SpecialDayForm({"key": "z", "name": "Z", "repeat": "on",
                               "repeat_from": "2026-09-05"})
        self.assertFalse(form.is_valid())
        for name in ("repeat_weekdays", "repeat_until", "daily_starts", "daily_ends"):
            self.assertIn(name, form.errors)

    def test_the_form_still_creates_a_single_day(self):
        form = SpecialDayForm({"key": "opbouw", "name": "Opbouwdag",
                               "starts_at": "2026-08-20T20:00", "ends_at": "2026-08-21T04:00",
                               "repeat_weekdays": ["5"], "repeat_from": "2026-09-05",
                               "active": "on"})
        self.assertTrue(form.is_valid(), form.errors)
        day = form.save()
        self.assertFalse(day.is_series)
        self.assertIsNone(day.repeat_from)
        single = SpecialDayForm({"key": "x", "name": "X", "active": "on"})
        self.assertFalse(single.is_valid())
        self.assertIn("starts_at", single.errors)

    def test_admin_can_create_a_series_on_the_days_page(self):
        admin = user(username="beheerder", full_name="Bea Beheerder", is_admin=True,
                     is_volunteer=False)
        key = passkey(admin)
        self.client.force_login(admin)
        mark_recent(self.client, key)
        response = self.client.post(reverse("special_days"), {
            "dag-key": "zaterdag", "dag-name": "Zaterdagen", "dag-repeat": "on",
            "dag-repeat_weekdays": ["5"], "dag-repeat_from": "2026-09-05",
            "dag-repeat_until": "2026-11-28", "dag-daily_starts": "09:00",
            "dag-daily_ends": "18:00", "dag-active": "on",
        })
        self.assertRedirects(response, reverse("special_days"))
        day = SpecialDay.objects.get(key="zaterdag")
        self.assertTrue(day.is_series)
        event = AuditEvent.objects.get(action="credits.specialday_created")
        self.assertIn("elke zaterdag", event.details["series"])
        page = self.client.get(reverse("special_days"))
        self.assertContains(page, "elke zaterdag van 5 sep t/m 28 nov 2026")


class SeriesEngineTests(SeasonBase):
    def setUp(self):
        super().setUp()
        self.day = saturdays()

    def test_hours_within_any_occurrence_count_for_a_scoped_rule(self):
        work(self.volunteer, local(2026, 9, 5, 8), 4)    # 3 uur binnen 09–18
        work(self.volunteer, local(2026, 9, 9, 9), 5)    # woensdag: telt niet
        work(self.volunteer, local(2026, 10, 31, 16), 4)  # 2 uur binnen
        rule(self.tokens, hours_scope=CreditRule.HoursScope.DAY, hours_special_day=self.day)
        self.assertEqual(self.earned("munten"), Decimal("5"))

    def test_placeholder_minutes_add_up_all_occurrences(self):
        work(self.volunteer, local(2026, 9, 5, 9), 3)
        work(self.volunteer, local(2026, 9, 12, 9), 2)
        self.assertEqual(summarise(self.volunteer).day_minutes["zaterdag"], 300)

    def test_a_fixed_amount_is_paid_per_qualifying_occurrence(self):
        work(self.volunteer, local(2026, 9, 5, 9), 5)
        work(self.volunteer, local(2026, 9, 12, 9), 3)
        work(self.volunteer, local(2026, 9, 19, 9), 6)
        bonus = rule(self.tokens, name="Zaterdagbonus", payout_kind=CreditRule.Payout.FIXED,
                     amount=Decimal("5"), hours_scope=CreditRule.HoursScope.DAY,
                     hours_special_day=self.day)
        CreditCondition.objects.create(rule=bonus, kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
                                       special_day=self.day, threshold_hours=Decimal("4"))
        result = self.result("munten")
        self.assertEqual(result.earned, Decimal("10"))
        self.assertEqual(result.outcomes[0].explanation,
                         "Zaterdagbonus: 2 × 5 munten op Zaterdagen = 10 munten")

    def test_the_minimum_is_per_occurrence_not_the_series_total(self):
        work(self.volunteer, local(2026, 9, 5, 9), 3)
        work(self.volunteer, local(2026, 9, 12, 9), 3)
        bonus = rule(self.tokens, name="Bonus", payout_kind=CreditRule.Payout.FIXED,
                     amount=Decimal("5"))
        CreditCondition.objects.create(rule=bonus, kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
                                       special_day=self.day, threshold_hours=Decimal("4"))
        self.assertEqual(self.earned("munten"), Decimal("0"))
        work(self.volunteer, local(2026, 9, 19, 9), 4)
        self.assertEqual(self.earned("munten"), Decimal("5"))

    def test_a_fixed_amount_without_scope_also_pays_per_occurrence(self):
        work(self.volunteer, local(2026, 9, 5, 9), 4)
        work(self.volunteer, local(2026, 9, 12, 9), 4)
        bonus = rule(self.tokens, name="Bonus", payout_kind=CreditRule.Payout.FIXED,
                     amount=Decimal("5"))
        CreditCondition.objects.create(rule=bonus, kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
                                       special_day=self.day, threshold_hours=Decimal("4"))
        self.assertEqual(self.earned("munten"), Decimal("10"))

    def test_a_per_hour_rule_over_all_hours_needs_one_good_occurrence(self):
        work(self.volunteer, local(2026, 9, 5, 9), 4)
        work(self.volunteer, local(2026, 9, 9, 9), 6)
        hourly = rule(self.tokens, amount=Decimal("1"))
        CreditCondition.objects.create(rule=hourly, kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
                                       special_day=self.day, threshold_hours=Decimal("4"))
        # Gehaald op 5 september, dus alle 10 uur tellen; niet tien keer.
        self.assertEqual(self.earned("munten"), Decimal("10"))

    def test_a_clock_in_moment_applies_to_every_occurrence(self):
        early = rule(self.tokens, name="Vroeg", payout_kind=CreditRule.Payout.FIXED,
                     amount=Decimal("3"), hours_scope=CreditRule.HoursScope.DAY,
                     hours_special_day=self.day)
        condition = CreditCondition(rule=early, kind=CreditCondition.Kind.CLOCK_IN_BEFORE,
                                    special_day=self.day, moment=local(2026, 9, 5, 9, 30))
        condition.full_clean()
        condition.save()
        work(self.volunteer, local(2026, 10, 3, 9, 15), 4)   # op tijd
        work(self.volunteer, local(2026, 10, 10, 10), 4)     # te laat
        work(self.volunteer, local(2026, 10, 31, 9, 20), 4)  # op tijd, na de klokwissel
        self.assertEqual(self.earned("munten"), Decimal("6"))
        self.assertIn("09:30", condition.describe())

    def test_a_moment_must_fall_inside_an_occurrence(self):
        bonus = rule(self.tokens, payout_kind=CreditRule.Payout.FIXED, amount=Decimal("1"))
        condition = CreditCondition(rule=bonus, kind=CreditCondition.Kind.CLOCK_IN_BEFORE,
                                    special_day=self.day, moment=local(2026, 9, 9, 10))
        with self.assertRaises(ValidationError) as caught:
            condition.full_clean()
        self.assertIn("elke zaterdag", caught.exception.message_dict["moment"][0])

    def test_rounding_counts_per_occurrence(self):
        work(self.volunteer, local(2026, 9, 5, 9), 1, minutes=30)
        work(self.volunteer, local(2026, 9, 12, 9), 1, minutes=30)
        rule(self.tokens, hours_scope=CreditRule.HoursScope.DAY, hours_special_day=self.day,
             rounding=CreditRule.Rounding.DOWN)
        self.assertEqual(self.earned("munten"), Decimal("2"))

    def test_excluding_a_series_skips_every_occurrence(self):
        work(self.volunteer, local(2026, 9, 5, 9), 4)
        work(self.volunteer, local(2026, 9, 9, 9), 3)
        base = rule(self.tokens)
        base.excluded_special_days.add(self.day)
        self.assertEqual(self.earned("munten"), Decimal("3"))

    def test_consuming_per_occurrence_leaves_the_rest_for_the_next_rule(self):
        work(self.volunteer, local(2026, 9, 5, 9), 4)
        work(self.volunteer, local(2026, 9, 12, 9), 4)
        work(self.volunteer, local(2026, 9, 9, 9), 2)
        bonus = rule(self.tokens, name="Zaterdag", payout_kind=CreditRule.Payout.FIXED,
                     amount=Decimal("10"), hours_scope=CreditRule.HoursScope.DAY,
                     hours_special_day=self.day, consumes_hours=True, order=0)
        CreditCondition.objects.create(rule=bonus, kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
                                       special_day=self.day, threshold_hours=Decimal("4"))
        rule(self.tokens, name="Per uur", order=1)
        # 2 × 10 voor de zaterdagen, en alleen de 2 uur van woensdag per uur.
        self.assertEqual(self.earned("munten"), Decimal("22"))

    def test_a_per_day_rule_inside_a_series(self):
        work(self.volunteer, local(2026, 9, 5, 9), 5)
        work(self.volunteer, local(2026, 9, 12, 9), 2)
        work(self.volunteer, local(2026, 9, 9, 9), 8)
        rule(self.tokens, name="Zaterdag", payout_kind=CreditRule.Payout.PER_DAY,
             amount=Decimal("2"), min_hours_per_day=Decimal("4"),
             hours_scope=CreditRule.HoursScope.DAY, hours_special_day=self.day)
        result = self.result("munten")
        self.assertEqual(result.earned, Decimal("2"))
        self.assertIn("1 gewerkte dag van ≥ 4 uur op Zaterdagen", result.outcomes[0].explanation)

    def test_a_breakdown_day_with_extra_pay_is_just_a_special_day(self):
        teardown = SpecialDay.objects.create(
            key="afbreekdag", name="Afbreekdag",
            starts_at=local(2026, 11, 29, 8), ends_at=local(2026, 11, 29, 20),
        )
        work(self.volunteer, local(2026, 11, 29, 9), 6)
        work(self.volunteer, local(2026, 11, 25, 9), 4)
        rule(self.money, name="Uurtarief", amount=Decimal("5"), order=0)
        rule(self.money, name="Afbreektoeslag", amount=Decimal("2.50"), order=1,
             hours_scope=CreditRule.HoursScope.DAY, hours_special_day=teardown)
        # 10 uur × € 5,00 en daarbovenop 6 uur × € 2,50.
        self.assertEqual(self.earned("uitbetaling"), Decimal("65.00"))

    def test_the_series_survives_a_policy_snapshot(self):
        bonus = rule(self.tokens, payout_kind=CreditRule.Payout.FIXED, amount=Decimal("5"),
                     hours_scope=CreditRule.HoursScope.DAY, hours_special_day=self.day)
        restored = restore_policy(capture_policy(build_context()))
        day = restored.days[self.day.pk]
        self.assertTrue(day.is_series)
        self.assertEqual(day.windows(), self.day.windows())
        restored_rule = next(item for item in restored.rules_by_type[self.tokens.pk]
                             if item.pk == bonus.pk)
        self.assertEqual(restored_rule.hours_special_day.windows(), self.day.windows())

    def test_a_pinned_period_keeps_the_series_as_it_was(self):
        work(self.volunteer, local(2026, 9, 5, 9), 4)
        work(self.volunteer, local(2026, 9, 12, 9), 4)
        rule(self.tokens, hours_scope=CreditRule.HoursScope.DAY, hours_special_day=self.day)
        pin_period(self.volunteer)
        self.day.repeat_until = date(2026, 9, 5)
        self.day.save()
        self.assertEqual(self.earned("munten"), Decimal("8"))

    def test_a_single_special_day_still_behaves_as_before(self):
        single = SpecialDay.objects.create(
            key="opbouw", name="Opbouwdag",
            starts_at=local(2026, 9, 3, 20), ends_at=local(2026, 9, 4, 4),
        )
        work(self.volunteer, local(2026, 9, 3, 18), 8)  # 6 uur binnen het venster
        bonus = rule(self.tokens, name="Opbouw", payout_kind=CreditRule.Payout.FIXED,
                     amount=Decimal("4"), hours_scope=CreditRule.HoursScope.DAY,
                     hours_special_day=single)
        CreditCondition.objects.create(rule=bonus, kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
                                       special_day=single, threshold_hours=Decimal("6"))
        result = self.result("munten")
        self.assertEqual(result.earned, Decimal("4"))
        self.assertEqual(result.outcomes[0].explanation,
                         "Opbouw: vast bedrag op Opbouwdag = 4 munten")


class SeriesRetentionTests(SeasonBase):
    def test_retained_inputs_keep_per_occurrence_moments_and_days(self):
        from uren.accounting import retain_financial_inputs

        day = saturdays()
        early = rule(self.tokens, name="Vroeg", payout_kind=CreditRule.Payout.FIXED,
                     amount=Decimal("3"), hours_scope=CreditRule.HoursScope.DAY,
                     hours_special_day=day)
        CreditCondition.objects.create(rule=early, kind=CreditCondition.Kind.CLOCK_IN_BEFORE,
                                       special_day=day, moment=local(2026, 9, 5, 9, 30))
        rule(self.tokens, name="Dag", payout_kind=CreditRule.Payout.PER_DAY,
             amount=Decimal("1"), min_hours_per_day=Decimal("4"), order=1)
        entries = [
            work(self.volunteer, local(2026, 10, 3, 9, 15), 4),
            work(self.volunteer, local(2026, 10, 10, 10), 4),
        ]
        before = self.earned("munten")
        self.assertEqual(before, Decimal("5"))
        retain_financial_inputs(entries)
        TimeEntry.objects.filter(pk__in=[entry.pk for entry in entries]).delete()
        self.assertEqual(self.earned("munten"), before)


# ---------------------------------------------------------------------------
# 6. Omschrijving op het afschrift
# ---------------------------------------------------------------------------


class RemittanceTests(SeasonBase):
    def test_the_default_names_platform_and_year(self):
        text = remittance_for("", user=self.volunteer, reference="UITB-2026-0001",
                              year=2026, platform_name="KOZ Crew")
        self.assertEqual(text, "Vrijwilligersvergoeding KOZ Crew 2026")

    def test_the_new_default_is_the_model_default(self):
        self.assertEqual(PlatformSettings().payout_remittance_template,
                         "Vrijwilligersvergoeding {platform} {jaar}")

    def test_the_old_period_placeholder_becomes_platform_and_year(self):
        text = remittance_for("Vrijwilligersvergoeding {periode} - {naam}",
                              user=self.volunteer, reference="R", year=2027,
                              platform_name="KOZ")
        self.assertEqual(text, "Vrijwilligersvergoeding KOZ 2027 - Vera Vrijwilliger")
        self.assertNotIn("periode 1", text)

    def test_a_long_text_stays_within_the_sepa_limit_on_a_word_boundary(self):
        self.volunteer.full_name = "Maximiliaan " * 20
        text = remittance_for("{kenmerk} {platform} {jaar} {naam}", user=self.volunteer,
                              reference="UITB-2026-0001", year=2026,
                              platform_name="KOZ Crew")
        self.assertLessEqual(len(text), 140)
        self.assertTrue(text.endswith("Maximiliaan"))

    def test_the_round_uses_the_year_of_the_execution_date(self):
        admin = user(username="beheerder", full_name="Bea Beheerder", is_admin=True,
                     is_volunteer=False)
        platform = PlatformSettings.objects.create(
            pk=1, name="KOZ Crew", payout_debtor_name="Stichting KOZ",
            payout_debtor_iban=CLUB_IBAN,
        )
        PayoutAccount.objects.create(user=self.volunteer, holder_name="Vera Vrijwilliger",
                                     iban=NL_IBAN)
        work(self.volunteer, local(2026, 9, 5, 9), 4)
        rule(self.money, amount=Decimal("5"))
        batch, _ = create_batch(actor=admin, execution_date=date(2027, 1, 4), platform=platform)
        line = batch.lines.get()
        self.assertEqual(line.remittance_info, "Vrijwilligersvergoeding KOZ Crew 2027")

    def test_the_migration_replaces_only_the_old_default(self):
        from importlib import import_module

        from django.apps import apps

        migration = import_module("uren.migrations.0057_credits_seizoen")
        PlatformSettings.objects.create(
            pk=1, payout_remittance_template="Vrijwilligersvergoeding {periode} - {naam}")
        migration.new_remittance_default(apps, None)
        self.assertEqual(PlatformSettings.objects.get(pk=1).payout_remittance_template,
                         "Vrijwilligersvergoeding {platform} {jaar}")
        PlatformSettings.objects.filter(pk=1).update(payout_remittance_template="Eigen {naam}")
        migration.new_remittance_default(apps, None)
        self.assertEqual(PlatformSettings.objects.get(pk=1).payout_remittance_template,
                         "Eigen {naam}")


# ---------------------------------------------------------------------------
# 7. Een mislukte ronde noemt de persoon
# ---------------------------------------------------------------------------


class PayoutFailureNamesThePersonTests(SeasonBase):
    def setUp(self):
        super().setUp()
        self.admin = user(username="beheerder", full_name="Bea Beheerder", is_admin=True,
                          is_volunteer=False)
        self.key = passkey(self.admin)
        self.platform = PlatformSettings.objects.create(
            pk=1, name="KOZ Crew", payout_debtor_name="Stichting KOZ",
            payout_debtor_iban=CLUB_IBAN,
        )
        rule(self.money, amount=Decimal("5"))
        work(self.volunteer, local(2026, 9, 5, 9), 4)
        PayoutAccount.objects.create(user=self.volunteer, holder_name="Vera Vrijwilliger",
                                     iban=NL_IBAN)
        # Een rekening die buiten de validatie om kapot is geraakt.
        PayoutAccount.objects.filter(user=self.volunteer).update(iban="NL91ABNA0417164301")

    def test_the_service_names_the_person(self):
        with self.assertRaisesMessage(ValueError, "Vera Vrijwilliger"):
            create_batch(actor=self.admin, execution_date=date(2026, 12, 1),
                         platform=self.platform)
        self.assertFalse(CreditPayoutBatch.objects.exists())
        self.assertFalse(CreditEntry.objects.exists())

    def test_the_page_shows_the_name(self):
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_payouts"),
            {"execution_date": (timezone.localdate() + timedelta(days=3)).isoformat()},
            follow=True,
        )
        self.assertContains(response, "De uitbetaalronde kon niet worden vastgelegd")
        self.assertContains(response, "Vera Vrijwilliger")
        self.assertFalse(CreditPayoutBatch.objects.exists())

    def test_a_database_error_on_one_line_names_the_person(self):
        from django.db import DataError

        PayoutAccount.objects.filter(user=self.volunteer).update(iban=NL_IBAN)
        with patch("uren.payouts.CreditPayoutBatchLine.objects.create",
                   side_effect=DataError("value too long")):
            with self.assertRaisesMessage(ValueError, "de regel voor Vera Vrijwilliger"):
                create_batch(actor=self.admin, execution_date=date(2026, 12, 1),
                             platform=self.platform)
        self.assertFalse(CreditPayoutBatch.objects.exists())
