from datetime import datetime
from decimal import Decimal
from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from uren.models import (
    AuditEvent,
    CreditEntry,
    CreditRule,
    CreditType,
    PayoutAccount,
    TimeEntry,
)

from .factories import mark_recent, passkey, user


NL_IBAN = "NL91ABNA0417164300"


def moment(day, hour):
    return timezone.make_aware(datetime(2026, 8, day, hour))


class CreditExportTests(TestCase):
    def setUp(self):
        self.volunteer = user(full_name="Vera Vrijwilliger")
        self.admin = user(
            username="beheerder",
            full_name="Bea Beheerder",
            is_admin=True,
            is_volunteer=False,
        )
        self.key = passkey(self.admin)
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
        CreditEntry.objects.create(
            user=self.volunteer,
            credit_type=self.tokens,
            kind=CreditEntry.Kind.PAYOUT,
            amount=Decimal("-5"),
            hours_cycle=1,
        )
        PayoutAccount.objects.create(
            user=self.volunteer,
            holder_name="Vera Vrijwilliger",
            iban=NL_IBAN,
            check_status=PayoutAccount.Check.VERIFIED,
        )
        self.client.force_login(self.admin)
        mark_recent(self.client, self.key)

    def workbook(self, response):
        return load_workbook(BytesIO(response.content))

    def test_the_excel_export_gets_a_credits_sheet(self):
        response = self.client.get(
            reverse("export_selection"),
            {"file_type": "xlsx", "hours_cycle": "current", "include_credits": "on"},
        )
        self.assertEqual(response.status_code, 200)
        workbook = self.workbook(response)
        self.assertIn("Tegoeden", workbook.sheetnames)
        sheet = workbook["Tegoeden"]
        headers = [cell.value for cell in sheet[1]]
        self.assertEqual(headers[0], "Naam")
        self.assertIn("Saldo", headers)
        row = [cell.value for cell in sheet[2]]
        self.assertEqual(row[0], "Vera Vrijwilliger")
        self.assertEqual(row[2], "Munten")
        self.assertEqual(row[headers.index("Verdiend")], 20)
        self.assertEqual(row[headers.index("Uitgekeerd")], 5)
        self.assertEqual(row[headers.index("Saldo")], 15)
        self.assertEqual(row[headers.index("IBAN")], "NL91 ABNA 0417 1643 00")
        self.assertEqual(row[headers.index("IBAN-status")], "akkoord door beheer")

    def test_leaving_credits_out_leaves_the_sheet_out(self):
        response = self.client.get(
            reverse("export_selection"),
            {"file_type": "xlsx", "hours_cycle": "current"},
        )
        self.assertNotIn("Tegoeden", self.workbook(response).sheetnames)

    def test_the_separate_csv_export_uses_dutch_numbers(self):
        response = self.client.get(reverse("credits_export", args=["csv"]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8-sig")
        self.assertIn("Tegoedsoort", body)
        self.assertIn("Vera Vrijwilliger", body)
        self.assertIn("NL91 ABNA 0417 1643 00", body)
        self.assertIn(";15;", body)

    def test_the_credit_export_is_written_to_the_audit_log(self):
        self.client.get(reverse("credits_export", args=["xlsx"]))
        event = AuditEvent.objects.filter(action="export.created").latest("sequence")
        self.assertTrue(event.details["credits"])
        self.assertEqual(event.details["accounts"], 1)

    def test_filtering_on_a_credit_type_limits_the_rows(self):
        response = self.client.get(
            reverse("credits_export", args=["xlsx"]),
            {"credit_type": CreditType.objects.get(key="uitbetaling").pk},
        )
        sheet = self.workbook(response)["Tegoeden"]
        self.assertEqual(sheet.max_row, 1)

    def test_someone_with_only_a_frozen_balance_is_still_exported(self):
        # Na een urenreset heeft deze persoon geen uren meer in de huidige
        # periode, maar zijn tegoed staat er nog.
        stille = user(username="stille", full_name="Stille Sjaak")
        CreditEntry.objects.create(
            user=stille,
            credit_type=self.tokens,
            kind=CreditEntry.Kind.FROZEN,
            amount=Decimal("12"),
            hours_cycle=1,
        )
        response = self.client.get(reverse("credits_export", args=["csv"]))
        body = response.content.decode("utf-8-sig")
        self.assertIn("Stille Sjaak", body)

    def test_a_volunteer_can_download_their_own_credits(self):
        self.client.force_login(self.volunteer)
        response = self.client.get(reverse("own_credits_export", args=["csv"]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8-sig")
        self.assertIn("Vera Vrijwilliger", body)

    def test_a_volunteer_cannot_download_everyones_credits(self):
        self.client.force_login(self.volunteer)
        self.assertEqual(
            self.client.get(reverse("credits_export", args=["csv"])).status_code,
            403,
        )

    def test_the_own_hours_export_carries_the_credits_sheet(self):
        self.client.force_login(self.volunteer)
        response = self.client.get(reverse("own_hours_export", args=["xlsx"]))
        sheet = self.workbook(response)["Tegoeden"]
        self.assertEqual([cell.value for cell in sheet[2]][0], "Vera Vrijwilliger")

    def test_an_unknown_file_type_is_not_found(self):
        self.assertEqual(
            self.client.get(reverse("credits_export", args=["pdf"])).status_code,
            404,
        )
