"""Real PostgreSQL interleavings; assert blocking in pg_stat_activity.

The losing writer is observed waiting on a database lock before releasing the
first writer. These tests do not infer concurrency from sequential requests.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import connection, connections
from django.test import Client, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from uren import credits_engine, retention
from uren.views import beheer_uren, tegoeden
from uren.credits_engine import summarise
from uren.models import CreditRule, CreditType, PayoutAccount, PlatformSettings, TimeEntry, User
from uren.payouts import create_batch
from uren.services import submit_manual_entry
from .factories import mark_recent, passkey, user


class FinancialInterleavingTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.assertEqual(connection.vendor, "postgresql", "Interleaving tests require real PostgreSQL")
        self.admin = user(username="raceadmin", is_admin=True, is_volunteer=False)
        self.key = passkey(self.admin)
        self.person = user(username="raceworker")
        self.money, _ = CreditType.objects.get_or_create(key="uitbetaling", defaults={
            "name": "Uitbetaling", "unit": "money", "decimals": 2, "payable": True,
        })
        CreditRule.objects.create(name="Tarief", credit_type=self.money, amount=5)
        self.start = (timezone.now()-timedelta(days=2)).replace(second=0, microsecond=0)
        self.entry = TimeEntry.objects.create(volunteer=self.person, started_at=self.start,
            ended_at=self.start+timedelta(hours=10), status="approved", source="manual")
        PayoutAccount.objects.create(user=self.person, holder_name=self.person.full_name, iban="NL91ABNA0417164300")
        self.platform = PlatformSettings.objects.create(pk=1, payout_debtor_name="Club", payout_debtor_iban="NL02ABNA0123456789")

    def admin_client(self):
        client = Client()
        client.force_login(self.admin)
        mark_recent(client, self.key)
        return client

    def batch(self):
        return create_batch(actor=self.admin, execution_date=timezone.localdate(), platform=self.platform)[0]

    def reset(self):
        return self.admin_client().post(reverse("account_hours_reset", args=[self.person.pk]))

    def interleave(self, module, name, first, second):
        original = getattr(module, name)
        reached, release = threading.Event(), threading.Event()
        local = threading.local()

        def checkpoint(*args, **kwargs):
            if getattr(local, "first", False) and not reached.is_set():
                reached.set()
                if not release.wait(8):
                    raise AssertionError("First writer was not released")
            return original(*args, **kwargs)

        def run(function, is_first):
            connections.close_all()
            local.first = is_first
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('application_name', %s, false)",
                                   ["audit-first" if is_first else "audit-second"])
                return function()
            finally:
                connections.close_all()

        with patch.object(module, name, new=checkpoint), ThreadPoolExecutor(max_workers=2) as pool:
            one = pool.submit(run, first, True)
            two = None
            try:
                self.assertTrue(reached.wait(5), "First writer never reached the interleaving point")
                two = pool.submit(run, second, False)
                deadline = time.monotonic()+4
                blocked = False
                while time.monotonic() < deadline:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND application_name='audit-second' AND wait_event_type='Lock')")
                        blocked = cursor.fetchone()[0]
                    if blocked:
                        break
                    time.sleep(.01)
                self.assertTrue(blocked, "Second writer was not observed waiting on the domain gate")
            finally:
                release.set()
            return one.result(timeout=15), two.result(timeout=15)

    def assert_settled_balance(self, batch):
        self.assertEqual(batch.total, Decimal("50.00"))
        person = User.objects.get(pk=self.person.pk)
        self.assertEqual(person.current_hours_cycle, 2)
        self.assertEqual(summarise(person).result_for("uitbetaling").balance, Decimal("0.00"))

    def test_batch_reading_hours_excludes_parallel_reset(self):
        batch, response = self.interleave(credits_engine, "_collect_entries", self.batch, self.reset)
        self.assertEqual(response.status_code, 302)
        self.assert_settled_balance(batch)

    def test_reset_freezing_hours_excludes_parallel_batch(self):
        response, batch = self.interleave(credits_engine, "_collect_entries", self.reset, self.batch)
        self.assertEqual(response.status_code, 302)
        self.assert_settled_balance(batch)

    def correct_as_admin(self):
        return self.admin_client().post(reverse("admin_entry_edit", args=[self.entry.pk]), {
            "started_at": timezone.localtime(self.start).strftime("%Y-%m-%dT%H:%M"),
            "ended_at": timezone.localtime(self.start+timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M"),
            "note": "Beheercorrectie",
        })

    def test_admin_and_volunteer_correction_use_same_lock_order(self):
        def own_correction():
            return submit_manual_entry(user=User.objects.get(pk=self.person.pk), started_at=self.start,
                ended_at=self.start+timedelta(hours=7), note="Eigen correctie", passkey=None,
                entry=TimeEntry.objects.get(pk=self.entry.pk))
        response, _entry = self.interleave(beheer_uren, "validate_manual_interval", self.correct_as_admin, own_correction)
        self.assertEqual(response.status_code, 302)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.duration_minutes, 420)
        self.assertEqual(self.entry.revisions.count(), 2)

    def test_retention_and_correction_use_same_lock_order(self):
        response, _result = self.interleave(beheer_uren, "validate_manual_interval", self.correct_as_admin, retention.enforce_retention)
        self.assertEqual(response.status_code, 302)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.duration_minutes, 480)

    def test_download_waiting_on_a_reversal_gets_no_bank_file(self):
        # FB-001: een download die tijdens een terugdraaiing binnenkomt mag
        # niet alsnog een uitvoerbaar bestand opleveren.
        batch = self.batch()

        def reverse_it():
            return self.admin_client().post(reverse("credit_payout_reverse", args=[batch.pk]),
                                            {"reason": "Bank weigerde"})

        def download():
            return self.admin_client().get(reverse("credit_payout_file", args=[batch.pk]))

        reversed_response, download_response = self.interleave(tegoeden, "reverse_batch", reverse_it, download)
        self.assertEqual(reversed_response.status_code, 302)
        self.assertEqual(download_response.status_code, 302)
        self.assertNotIn(b"CstmrCdtTrfInitn", download_response.content)
        batch.refresh_from_db()
        self.assertEqual(batch.status, "reversed")
        self.assertIsNone(batch.file_downloaded_at)
