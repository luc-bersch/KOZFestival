from django.test import TestCase
from django.urls import reverse

from uren.models import CreditPayoutBatch
from . import test_credits_payouts as payouts
from .factories import mark_recent, passkey, user


def assert_private(test, response):
    directives = set(response["Cache-Control"].split(", "))
    test.assertTrue({"private", "no-store", "no-cache", "max-age=0"} <= directives)
    test.assertNotIn("public", directives)


class ExportCacheTests(TestCase):
    def test_own_and_admin_exports_are_private_for_both_formats(self):
        person = user(is_admin=True)
        self.client.force_login(person)
        mark_recent(self.client, passkey(person))
        for file_type in ("csv", "xlsx"):
            for name in ("own_hours_export", "own_credits_export", "credits_export", "export_selection"):
                with self.subTest(file_type=file_type, name=name):
                    url = reverse(name, args=[file_type]) if name != "export_selection" else reverse(name)
                    response = self.client.get(url, {"file_type": file_type})
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("attachment", response["Content-Disposition"])
                    assert_private(self, response)

    def test_denied_and_missing_sensitive_routes_are_private(self):
        for url in (reverse("own_hours_export", args=["csv"]),
                    "/wachtwoord/beheer/secret/", "/unknown/secret/?token=secret"):
            with self.subTest(url=url):
                assert_private(self, self.client.get(url))


class BankCacheTests(TestCase):
    setUp = payouts.PayoutBatchTests.setUp
    make_volunteer = payouts.PayoutBatchTests.make_volunteer
    create_batch = payouts.PayoutBatchTests.create_batch

    def test_bank_download_is_private(self):
        self.create_batch()
        batch = CreditPayoutBatch.objects.get()
        mark_recent(self.client, self.key)
        response = self.client.get(reverse("credit_payout_file", args=[batch.pk]))
        self.assertEqual(response.status_code, 200)
        assert_private(self, response)
