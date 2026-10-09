"""Tegoedregels, voorwaarden en speciale dagen beheren, en wat dat met saldi doet.

Een voorwaarde weghalen of een venster verschuiven verandert direct wat
vrijwilligers tegoed hebben. Elke wijziging moet daarom bevestigd zijn, in het
auditlog staan met oud en nieuw, en mag niets verwijderen waar nog een regel
of boeking aan hangt.
"""

from datetime import datetime
from decimal import Decimal

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from uren.credits import render_credits_content
from uren.credits_engine import summarise
from uren.forms import CreditRuleForm
from uren.models import (
    AuditEvent,
    CreditCondition,
    CreditEntry,
    CreditRule,
    CreditType,
    SpecialDay,
    TimeEntry,
)

from .factories import mark_recent, passkey, user
from .test_audit_old_values import as_post


def moment(day, hour):
    return timezone.make_aware(datetime(2026, 8, day, hour))


class CreditConfigurationTests(TestCase):
    def setUp(self):
        self.admin = user(username="beheer", full_name="Bea Beheer", is_volunteer=False, is_admin=True)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        self.money = CreditType.objects.get(key="uitbetaling")
        self.volunteer = user()
        TimeEntry.objects.create(volunteer=self.volunteer, started_at=moment(20, 8), ended_at=moment(20, 16),
                                 source=TimeEntry.Source.MANUAL, status=TimeEntry.Status.APPROVED)
        self.day = SpecialDay.objects.create(key="opbouwdag", name="Opbouwdag",
                                             starts_at=moment(20, 6), ends_at=moment(20, 12))
        self.bonus = CreditRule.objects.create(credit_type=self.money, name="Bonus",
                                               payout_kind=CreditRule.Payout.FIXED, amount=Decimal("50"))
        self.condition = CreditCondition.objects.create(rule=self.bonus, kind=CreditCondition.Kind.MIN_HOURS_TOTAL,
                                                        threshold_hours=Decimal(10))

    def post(self, name, *args, data=None, confirmed=True):
        if confirmed:
            mark_recent(self.client, self.key)
        return self.client.post(reverse(name, args=args), data or {})

    def balance(self):
        return summarise(self.volunteer).result_for("uitbetaling").balance

    def test_removing_a_condition_pays_out_the_rule_and_is_logged(self):
        self.assertEqual(self.balance(), Decimal("0.00"))
        self.post("credit_condition_delete", self.condition.pk, confirmed=False)
        self.assertTrue(CreditCondition.objects.filter(pk=self.condition.pk).exists())

        response = self.post("credit_condition_delete", self.condition.pk)
        self.assertRedirects(response, reverse("credit_rule_edit", args=[self.bonus.pk]),
                             fetch_redirect_response=False)
        self.assertFalse(CreditCondition.objects.filter(pk=self.condition.pk).exists())
        self.assertEqual(self.balance(), Decimal("50.00"))
        event = AuditEvent.objects.get(action="credits.condition_deleted")
        self.assertEqual(event.details["rule"], "Bonus")
        self.assertIn("10", event.details["condition"])

    def test_changing_the_amount_of_a_rule_changes_the_balance(self):
        CreditCondition.objects.all().delete()
        data = as_post(CreditRuleForm(instance=self.bonus), amount="62.50")
        data["actie"] = "regel"
        self.post("credit_rule_edit", self.bonus.pk, data=data, confirmed=False)
        self.assertEqual(self.balance(), Decimal("50.00"), "zonder bevestiging verandert er niets")
        response = self.post("credit_rule_edit", self.bonus.pk, data=data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.balance(), Decimal("62.50"))

    def test_a_special_day_in_use_cannot_be_deleted(self):
        CreditCondition.objects.create(rule=self.bonus, kind=CreditCondition.Kind.MIN_HOURS_ON_DAY,
                                       special_day=self.day, threshold_hours=Decimal(2))
        response = self.post("special_day_delete", self.day.pk)
        self.assertRedirects(response, reverse("special_days"), fetch_redirect_response=False)
        self.assertTrue(SpecialDay.objects.filter(pk=self.day.pk).exists())
        self.assertFalse(AuditEvent.objects.filter(action="credits.specialday_deleted").exists())

        CreditCondition.objects.filter(special_day=self.day).delete()
        self.post("special_day_delete", self.day.pk)
        self.assertFalse(SpecialDay.objects.filter(pk=self.day.pk).exists())
        event = AuditEvent.objects.get(action="credits.specialday_deleted")
        self.assertEqual(event.details, {"key": "opbouwdag", "name": "Opbouwdag"})

    def test_moving_a_special_day_changes_its_hours_and_is_logged(self):
        rate = CreditRule.objects.create(credit_type=self.money, name="Opbouwtarief", amount=Decimal("3"),
                                         hours_scope="day", hours_special_day=self.day)
        self.assertIsNotNone(rate.pk)
        CreditCondition.objects.all().delete()
        self.bonus.delete()
        self.assertEqual(self.balance(), Decimal("12.00"))  # 08:00–12:00 binnen het venster

        url_args = (self.day.pk,)
        bad = self.post("special_day_edit", *url_args, data={
            "name": "Opbouwdag", "starts_at": "2026-08-20T12:00", "ends_at": "2026-08-20T06:00", "active": "on",
        })
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, "De eindtijd moet na de begintijd liggen")

        self.post("special_day_edit", *url_args, data={
            "key": "anders", "name": "Opbouwdag", "starts_at": "2026-08-20T06:00",
            "ends_at": "2026-08-20T14:00", "active": "on",
        })
        self.day.refresh_from_db()
        self.assertEqual(self.day.key, "opbouwdag", "de sleutel ligt vast")
        self.assertEqual(self.balance(), Decimal("18.00"))
        self.assertTrue(AuditEvent.objects.filter(action="credits.specialday_updated").exists())

    def test_a_credit_type_with_bookings_cannot_be_deleted(self):
        response = self.post("credit_type_delete", self.money.pk)
        self.assertRedirects(response, reverse("credit_types"), fetch_redirect_response=False)
        self.assertTrue(CreditType.objects.filter(pk=self.money.pk).exists())

        spare = CreditType.objects.create(key="reserve", name="Reserve", unit_singular="stuk", unit_plural="stuks")
        CreditEntry.objects.create(user=self.volunteer, credit_type=spare, kind=CreditEntry.Kind.ADJUSTMENT,
                                   amount=Decimal("1"), hours_cycle=1, reason="test")
        self.post("credit_type_delete", spare.pk)
        self.assertTrue(CreditType.objects.filter(pk=spare.pk).exists())

        unused = CreditType.objects.create(key="ongebruikt", name="Ongebruikt", unit_singular="x", unit_plural="x")
        self.post("credit_type_delete", unused.pk)
        self.assertFalse(CreditType.objects.filter(pk=unused.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(action="credits.type_deleted",
                                                  details__key="ongebruikt").exists())


class PlaceholderRoundingTests(SimpleTestCase):
    """De afronding per placeholder, ook op de halve cent."""

    def test_each_suffix_rounds_the_product_its_own_way(self):
        # 100 minuten = 1,6667 uur; × 2,5 = 4,1667.
        cases = {
            "%2,5*AANTAL_UREN_GOEDGEKEURD": "4,17",
            "%2,5*AANTAL_UREN_GOEDGEKEURD|2dec": "4,17",
            "%2,5*AANTAL_UREN_GOEDGEKEURD|omlaag": "4",
            "%2,5*AANTAL_UREN_GOEDGEKEURD|omhoog": "5",
            "%2,5*AANTAL_UREN_GOEDGEKEURD|exact": "4,1667",
        }
        for content, expected in cases.items():
            with self.subTest(content=content):
                self.assertEqual(render_credits_content(content, 100), expected)

    def test_without_suffix_a_half_cent_also_rounds_up(self):
        # Zelfde afronding als saldi en |2dec; eerder half-naar-even (0,22).
        self.assertEqual(render_credits_content("%0,3*AANTAL_UREN_GOEDGEKEURD", 45), "0,23")
        self.assertEqual(render_credits_content("%0,1*AANTAL_UREN_GOEDGEKEURD", 15), "0,03")

    def test_two_decimals_round_a_half_cent_up(self):
        # 45 minuten × 0,3 = 0,225: geld rondt een halve cent naar boven af.
        self.assertEqual(render_credits_content("%0,3*AANTAL_UREN_GOEDGEKEURD|2dec", 45), "0,23")
        self.assertEqual(render_credits_content("%AANTAL_UREN_GOEDGEKEURD|2dec", 45), "0,75")

    def test_the_calculation_rounding_applies_before_multiplying(self):
        self.assertEqual(render_credits_content("%3*AANTAL_UREN_GOEDGEKEURD", 100, "down"), "3")
        self.assertEqual(render_credits_content("%3*AANTAL_UREN_GOEDGEKEURD", 100, "up"), "6")

    def test_a_milestone_counts_the_unrounded_hours(self):
        content = "%MINIMAAL_1,5_UREN_GEHAALD"
        self.assertEqual(render_credits_content(content, 89, "up"), "niet")
        self.assertEqual(render_credits_content(content, 90), "wel")
