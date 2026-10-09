"""CSV- en Excel-formule-injectie: ook tab, CR en volle breedte (FB-007)."""

import csv
import io
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from uren.exports import safe_spreadsheet_value
from uren.models import TimeEntry

from .factories import mark_recent, passkey, user


class FormulaPrefixTests(TestCase):
    def test_every_dangerous_prefix_becomes_text(self):
        for value in (
            "=1+1", "+1", "-1+1", "-A1", "-5,00+1", "-1,5,2", "@SUM(A1)",
            "\t=1+1", "\r=1+1",
            "＝1+1", "＋1", "－1", "＠SUM(A1)",
            "  =1+1",
        ):
            with self.subTest(value=repr(value)):
                self.assertEqual(safe_spreadsheet_value(value), "'" + value)

    def test_ordinary_values_are_untouched(self):
        for value in ("Anne-Marie", "Notitie", "", 12, None, "1 = 1", "-1", "-5,00", "12,50"):
            with self.subTest(value=repr(value)):
                self.assertEqual(safe_spreadsheet_value(value), value)

    def test_a_note_with_a_tab_prefix_is_text_in_the_csv_export(self):
        admin = user(username="beheer", is_admin=True)
        self.client.force_login(admin)
        mark_recent(self.client, passkey(admin))
        volunteer = user(username="vera")
        TimeEntry.objects.create(
            volunteer=volunteer, started_at=timezone.now() - timedelta(hours=2),
            ended_at=timezone.now() - timedelta(hours=1), source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED, note="\t=HYPERLINK(\"https://example.invalid\")",
        )
        response = self.client.get(f"{reverse('export_selection')}?file_type=csv&hours_cycle=all")
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))
        note_column = rows[0].index("Opmerking")
        notes = [row[note_column] for row in rows[1:] if len(row) > note_column]
        self.assertIn("'\t=HYPERLINK(\"https://example.invalid\")", notes)


class NegativeAmountTests(TestCase):
    def test_a_negative_credit_in_csv_stays_a_number(self):
        """`'-5,00` las Excel als tekst; een kaal getal kan geen formule dragen."""
        from decimal import Decimal
        from uren.exports import _credit_number
        from uren.models import CreditType

        money = CreditType(name="Geld", unit=CreditType.Unit.MONEY)
        for amount in (Decimal("-5"), Decimal("-12.5")):
            cell = _credit_number(amount, money, "csv")
            with self.subTest(cell=cell):
                self.assertTrue(cell.startswith("-"))
                self.assertEqual(safe_spreadsheet_value(cell), cell)
        self.assertEqual(safe_spreadsheet_value("-5,00"), "-5,00")
