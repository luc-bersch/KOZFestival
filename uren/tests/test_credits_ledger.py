from datetime import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.credits_engine import summarise
from uren.models import (
    AuditEvent,
    CreditEntry,
    CreditRule,
    CreditType,
    TimeEntry,
)

from .factories import mark_recent, passkey, user


def moment(day, hour, minute=0):
    return timezone.make_aware(datetime(2026, 8, day, hour, minute))


class LedgerBase(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.tokens = CreditType.objects.get(key="munten")
        TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=moment(20, 8),
            ended_at=moment(20, 18),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        CreditRule.objects.create(
            credit_type=self.tokens,
            name="Munten per uur",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=Decimal("2"),
        )

    def result(self):
        return summarise(self.volunteer).result_for("munten")


class LedgerTests(LedgerBase):
    def test_a_correction_moves_the_balance_but_not_what_was_earned(self):
        CreditEntry.objects.create(
            user=self.volunteer,
            credit_type=self.tokens,
            kind=CreditEntry.Kind.ADJUSTMENT,
            amount=Decimal("-4"),
            hours_cycle=self.volunteer.current_hours_cycle,
            reason="Munt teruggegeven",
        )
        result = self.result()
        self.assertEqual(result.earned, Decimal("20"))
        self.assertEqual(result.balance, Decimal("16"))

    def test_a_handout_lowers_the_balance(self):
        CreditEntry.objects.create(
            user=self.volunteer,
            credit_type=self.tokens,
            kind=CreditEntry.Kind.PAYOUT,
            amount=Decimal("-20"),
            hours_cycle=self.volunteer.current_hours_cycle,
        )
        result = self.result()
        self.assertEqual(result.paid, Decimal("20"))
        self.assertEqual(result.balance, Decimal("0"))

    def test_a_balance_may_go_negative_after_hours_are_rejected(self):
        CreditEntry.objects.create(
            user=self.volunteer,
            credit_type=self.tokens,
            kind=CreditEntry.Kind.PAYOUT,
            amount=Decimal("-20"),
            hours_cycle=self.volunteer.current_hours_cycle,
        )
        TimeEntry.objects.update(status=TimeEntry.Status.REJECTED)
        result = self.result()
        self.assertEqual(result.earned, Decimal("0"))
        self.assertEqual(result.balance, Decimal("-20"))

    def test_ledger_rows_are_never_edited(self):
        entry = CreditEntry.objects.create(
            user=self.volunteer,
            credit_type=self.tokens,
            kind=CreditEntry.Kind.ADJUSTMENT,
            amount=Decimal("2"),
            hours_cycle=1,
            reason="Bonus",
        )
        entry.amount = Decimal("200")
        with self.assertRaises(ValidationError):
            entry.save()

    def test_an_excluded_account_earns_nothing(self):
        self.volunteer.credits_excluded = True
        self.volunteer.credits_excluded_reason = "Bestuurslid"
        self.volunteer.save(
            update_fields=("credits_excluded", "credits_excluded_reason")
        )
        self.assertEqual(self.result().earned, Decimal("0"))


class FreezeOnResetTests(LedgerBase):
    def setUp(self):
        super().setUp()
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)

    def test_resetting_the_hours_keeps_the_balance(self):
        mark_recent(self.client, self.key)
        self.assertEqual(self.result().balance, Decimal("20"))
        response = self.client.post(
            reverse("account_hours_reset", args=[self.volunteer.pk])
        )
        self.assertRedirects(response, reverse("admin_accounts"))
        self.volunteer.refresh_from_db()
        result = self.result()
        self.assertEqual(result.earned, Decimal("0"))
        self.assertEqual(result.carried, Decimal("20"))
        self.assertEqual(result.balance, Decimal("20"))
        self.assertTrue(
            AuditEvent.objects.filter(action="credits.frozen_on_reset").exists()
        )

    def test_two_resets_in_a_row_do_not_count_twice(self):
        mark_recent(self.client, self.key)
        self.client.post(reverse("account_hours_reset", args=[self.volunteer.pk]))
        mark_recent(self.client, self.key)
        self.client.post(reverse("account_hours_reset", args=[self.volunteer.pk]))
        self.volunteer.refresh_from_db()
        self.assertEqual(self.result().balance, Decimal("20"))
        self.assertEqual(
            CreditEntry.objects.filter(kind=CreditEntry.Kind.FROZEN).count(), 1
        )

    def test_resetting_everyone_freezes_everyone(self):
        mark_recent(self.client, self.key)
        response = self.client.post(reverse("all_account_hours_reset"))
        self.assertRedirects(response, reverse("admin_accounts"))
        self.volunteer.refresh_from_db()
        self.assertEqual(self.result().balance, Decimal("20"))

    def test_a_payout_survives_the_reset_without_doubling(self):
        CreditEntry.objects.create(
            user=self.volunteer,
            credit_type=self.tokens,
            kind=CreditEntry.Kind.PAYOUT,
            amount=Decimal("-5"),
            hours_cycle=self.volunteer.current_hours_cycle,
        )
        mark_recent(self.client, self.key)
        self.client.post(reverse("account_hours_reset", args=[self.volunteer.pk]))
        self.volunteer.refresh_from_db()
        self.assertEqual(self.result().balance, Decimal("15"))


class BalanceScreenTests(LedgerBase):
    def setUp(self):
        super().setUp()
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)

    def test_the_overview_shows_a_balance(self):
        response = self.client.get(reverse("credit_balances"))
        self.assertContains(response, "20 munten")

    def test_admin_can_book_a_correction(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_balance_detail", args=[self.volunteer.pk]),
            {
                "actie": "correctie",
                "operation_id": "853b5d4a-7355-412f-94cc-c2ca3a8b60e1",
                "correctie-credit_type": self.tokens.pk,
                "correctie-amount": "-4",
                "correctie-reason": "Munt teruggegeven",
            },
        )
        self.assertRedirects(
            response, reverse("credit_balance_detail", args=[self.volunteer.pk])
        )
        self.assertEqual(self.result().balance, Decimal("16"))
        self.assertTrue(
            AuditEvent.objects.filter(action="credits.adjustment_created").exists()
        )

    def test_a_correction_without_a_reason_is_refused(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_balance_detail", args=[self.volunteer.pk]),
            {
                "actie": "correctie",
                "correctie-credit_type": self.tokens.pk,
                "correctie-amount": "-4",
                "correctie-reason": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(CreditEntry.objects.exists())

    def test_admin_can_record_a_handout(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_balance_detail", args=[self.volunteer.pk]),
            {
                "actie": "uitreiken",
                "operation_id": "853b5d4a-7355-412f-94cc-c2ca3a8b60e2",
                "uitreiken-credit_type": self.tokens.pk,
                "uitreiken-amount": "20",
                "uitreiken-reason": "Opgehaald bij de balie",
            },
        )
        self.assertRedirects(
            response, reverse("credit_balance_detail", args=[self.volunteer.pk])
        )
        entry = CreditEntry.objects.get(kind=CreditEntry.Kind.PAYOUT)
        self.assertEqual(entry.amount, Decimal("-20"))
        self.assertEqual(self.result().balance, Decimal("0"))

    def test_admin_can_exclude_an_account_with_a_reason(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_balance_detail", args=[self.volunteer.pk]),
            {
                "actie": "uitsluiting",
                "uitsluiting-credits_excluded": "on",
                "uitsluiting-credits_excluded_reason": "Bestuurslid",
            },
        )
        self.assertRedirects(
            response, reverse("credit_balance_detail", args=[self.volunteer.pk])
        )
        self.volunteer.refresh_from_db()
        self.assertTrue(self.volunteer.credits_excluded)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="account.credits_exclusion_updated"
            ).exists()
        )

    def test_excluding_without_a_reason_is_refused(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_balance_detail", args=[self.volunteer.pk]),
            {
                "actie": "uitsluiting",
                "uitsluiting-credits_excluded": "on",
                "uitsluiting-credits_excluded_reason": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.volunteer.refresh_from_db()
        self.assertFalse(self.volunteer.credits_excluded)

    def test_a_volunteer_cannot_reach_the_balances(self):
        self.client.force_login(user(username="andere"))
        self.assertEqual(
            self.client.get(reverse("credit_balances")).status_code, 403
        )
