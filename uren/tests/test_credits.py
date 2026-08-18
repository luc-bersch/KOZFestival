from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.models import AuditEvent, CreditType, SpecialDay

from .factories import mark_recent, passkey, user


class CreditTypeModelTests(TestCase):
    def test_startset_is_available_after_migrating(self):
        keys = set(CreditType.objects.values_list("key", flat=True))
        self.assertEqual(
            keys,
            {
                "weekendticket",
                "donderdagticket",
                "vrijdagticket",
                "zaterdagticket",
                "munten",
                "uitbetaling",
            },
        )
        payout = CreditType.objects.get(key="uitbetaling")
        self.assertEqual(payout.unit, CreditType.Unit.MONEY)
        self.assertEqual(payout.decimals, 2)
        self.assertTrue(payout.payable)
        self.assertFalse(CreditType.objects.get(key="munten").payable)

    def test_money_always_has_two_decimals(self):
        soort = CreditType(
            key="bonus",
            name="Bonus",
            unit=CreditType.Unit.MONEY,
            unit_singular="euro",
            unit_plural="euro",
            decimals=0,
        )
        with self.assertRaises(ValidationError) as raised:
            soort.full_clean()
        self.assertIn("decimals", raised.exception.message_dict)

    def test_only_money_can_be_paid_out(self):
        soort = CreditType(
            key="bonusmunt",
            name="Bonusmunt",
            unit=CreditType.Unit.TOKEN,
            unit_singular="munt",
            unit_plural="munten",
            payable=True,
        )
        with self.assertRaises(ValidationError) as raised:
            soort.full_clean()
        self.assertIn("payable", raised.exception.message_dict)

    def test_key_is_restricted_to_placeholder_safe_characters(self):
        soort = CreditType(
            key="Munten-2",
            name="Munten",
            unit=CreditType.Unit.TOKEN,
            unit_singular="munt",
            unit_plural="munten",
        )
        with self.assertRaises(ValidationError) as raised:
            soort.full_clean()
        self.assertIn("key", raised.exception.message_dict)

    def test_amounts_are_formatted_with_unit_and_dutch_decimal_comma(self):
        money = CreditType.objects.get(key="uitbetaling")
        tokens = CreditType.objects.get(key="munten")
        self.assertEqual(money.format_amount(Decimal("170")), "€ 170,00")
        self.assertEqual(money.format_amount(Decimal("12.345")), "€ 12,35")
        self.assertEqual(tokens.format_amount(Decimal("1")), "1 munt")
        self.assertEqual(tokens.format_amount(Decimal("29")), "29 munten")
        self.assertEqual(tokens.format_amount(Decimal("0")), "0 munten")


class SpecialDayModelTests(TestCase):
    def setUp(self):
        self.start = timezone.now().replace(microsecond=0)
        self.day = SpecialDay.objects.create(
            key="opbouwdag",
            name="Opbouwdag",
            starts_at=self.start,
            ends_at=self.start + timedelta(hours=8),
        )

    def test_end_must_be_after_start(self):
        self.day.ends_at = self.day.starts_at
        with self.assertRaises(ValidationError) as raised:
            self.day.full_clean()
        self.assertIn("ends_at", raised.exception.message_dict)

    def test_overlap_counts_only_the_minutes_inside_the_window(self):
        # Dienst die twee uur vóór het venster begint en er middenin eindigt.
        minutes = self.day.overlap_minutes(
            self.start - timedelta(hours=2),
            self.start + timedelta(hours=3),
        )
        self.assertEqual(minutes, 180)

    def test_a_shift_around_midnight_still_counts(self):
        # Het venster loopt zelf over middernacht; de dienst valt er volledig in.
        night = SpecialDay.objects.create(
            key="nachtdienst",
            name="Nachtdienst",
            starts_at=self.start + timedelta(hours=20),
            ends_at=self.start + timedelta(hours=30),
        )
        minutes = night.overlap_minutes(
            self.start + timedelta(hours=22),
            self.start + timedelta(hours=28),
        )
        self.assertEqual(minutes, 360)

    def test_a_shift_outside_the_window_counts_nothing(self):
        self.assertEqual(
            self.day.overlap_minutes(
                self.start + timedelta(hours=9),
                self.start + timedelta(hours=12),
            ),
            0,
        )


class CreditAdminScreenTests(TestCase):
    def setUp(self):
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)

    def test_admin_can_add_a_credit_type(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("credit_types"),
            {
                "soort-key": "consumptiebon",
                "soort-name": "Consumptiebon",
                "soort-unit": CreditType.Unit.CUSTOM,
                "soort-unit_singular": "bon",
                "soort-unit_plural": "bonnen",
                "soort-decimals": 0,
                "soort-combine": CreditType.Combine.SUM,
                "soort-sort_order": 70,
                "soort-visible_on_page": "on",
                "soort-active": "on",
            },
        )
        self.assertRedirects(response, reverse("credit_types"))
        soort = CreditType.objects.get(key="consumptiebon")
        self.assertEqual(soort.name, "Consumptiebon")
        self.assertTrue(
            AuditEvent.objects.filter(action="credits.type_created").exists()
        )

    def test_adding_a_credit_type_without_confirmation_is_rejected(self):
        response = self.client.post(
            reverse("credit_types"),
            {
                "soort-key": "geenbevestiging",
                "soort-name": "Geen bevestiging",
                "soort-unit": CreditType.Unit.TOKEN,
                "soort-unit_singular": "munt",
                "soort-unit_plural": "munten",
                "soort-decimals": 0,
                "soort-combine": CreditType.Combine.SUM,
                "soort-sort_order": 0,
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(CreditType.objects.filter(key="geenbevestiging").exists())

    def test_the_key_cannot_be_changed_afterwards(self):
        mark_recent(self.client, self.key)
        soort = CreditType.objects.get(key="munten")
        response = self.client.post(
            reverse("credit_type_edit", args=[soort.pk]),
            {
                "key": "andere-sleutel",
                "name": "Fiches",
                "unit": CreditType.Unit.TOKEN,
                "unit_singular": "fiche",
                "unit_plural": "fiches",
                "decimals": 0,
                "combine": CreditType.Combine.SUM,
                "sort_order": 50,
                "visible_on_page": "on",
                "active": "on",
            },
        )
        self.assertRedirects(response, reverse("credit_types"))
        soort.refresh_from_db()
        self.assertEqual(soort.key, "munten")
        self.assertEqual(soort.name, "Fiches")

    def test_admin_can_delete_an_unused_credit_type(self):
        mark_recent(self.client, self.key)
        soort = CreditType.objects.get(key="donderdagticket")
        response = self.client.post(
            reverse("credit_type_delete", args=[soort.pk])
        )
        self.assertRedirects(response, reverse("credit_types"))
        self.assertFalse(CreditType.objects.filter(pk=soort.pk).exists())
        self.assertTrue(
            AuditEvent.objects.filter(action="credits.type_deleted").exists()
        )

    def test_admin_can_add_a_special_day(self):
        mark_recent(self.client, self.key)
        start = timezone.localtime().replace(microsecond=0, second=0)
        response = self.client.post(
            reverse("special_days"),
            {
                "dag-key": "opbouwdag",
                "dag-name": "Opbouwdag",
                "dag-starts_at": start.strftime("%Y-%m-%dT%H:%M"),
                "dag-ends_at": (start + timedelta(hours=8)).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "dag-description": "Acht uur werken levert een vaste vergoeding op.",
                "dag-show_on_dashboard": "on",
                "dag-active": "on",
            },
        )
        self.assertRedirects(response, reverse("special_days"))
        day = SpecialDay.objects.get(key="opbouwdag")
        self.assertEqual(day.created_by, self.admin)
        self.assertTrue(
            AuditEvent.objects.filter(action="credits.specialday_created").exists()
        )

    def test_a_special_day_that_ends_before_it_starts_is_refused(self):
        mark_recent(self.client, self.key)
        start = timezone.localtime().replace(microsecond=0, second=0)
        response = self.client.post(
            reverse("special_days"),
            {
                "dag-key": "omgekeerd",
                "dag-name": "Omgekeerd",
                "dag-starts_at": start.strftime("%Y-%m-%dT%H:%M"),
                "dag-ends_at": (start - timedelta(hours=1)).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "De eindtijd moet na de begintijd liggen.")
        self.assertFalse(SpecialDay.objects.filter(key="omgekeerd").exists())

    def test_the_tab_strip_links_the_three_screens(self):
        response = self.client.get(reverse("credit_types"))
        self.assertContains(response, reverse("credits_edit"))
        self.assertContains(response, reverse("special_days"))


class CreditAdminAccessTests(TestCase):
    def setUp(self):
        self.volunteer = user()
        self.client.force_login(self.volunteer)

    def test_a_volunteer_cannot_reach_the_credit_administration(self):
        for name in ("credit_types", "special_days"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)
