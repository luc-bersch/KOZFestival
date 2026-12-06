"""Uit de review van december 2026: kleine gaten in beheer en invoer."""

import json

from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from festival.shortcuts import as_id
from uren import iban as iban_tools
from uren.models import AuditEvent, PasswordResetGrant, User

from .factories import mark_recent, passkey, user


class DeletedAccountTests(TestCase):
    """Een verwijderd account is geanonimiseerd en komt niet meer tot leven."""

    def setUp(self):
        self.admin = user(username="beheerder", full_name="Bea Beheerder", is_admin=True, is_volunteer=False)
        self.key = passkey(self.admin)
        self.client.force_login(self.admin)
        self.gone = user(username="weg", full_name="Verwijderd account")
        User.objects.filter(pk=self.gone.pk).update(status=User.Status.DELETED, is_active=False)

    def test_it_cannot_be_activated_again(self):
        mark_recent(self.client, self.key)
        response = self.client.post(
            reverse("account_activate", args=[self.gone.pk]),
            {"volunteer": "on", "admin": "on", "status": User.Status.ACTIVE},
        )
        self.assertEqual(response.status_code, 404)
        self.gone.refresh_from_db()
        self.assertEqual(self.gone.status, User.Status.DELETED)
        self.assertFalse(self.gone.is_active or self.gone.is_admin)

    def test_it_gets_no_link_for_a_new_password(self):
        mark_recent(self.client, self.key)
        response = self.client.post(reverse("admin_password_reset_create", args=[self.gone.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertFalse(PasswordResetGrant.objects.exists())
        self.assertFalse(AuditEvent.objects.filter(action="account.password_reset_created").exists())


class OddInputTests(TestCase):
    def test_a_token_that_is_not_text_is_a_plain_refusal(self):
        for token in (["a"], {"a": 1}, 5, None, True):
            for name, extra in (
                ("tag_provision_api", {}),
                ("tag_validate_api", {"counter": 1, "cmac": "00" * 8}),
            ):
                response = self.client.post(
                    reverse(name),
                    json.dumps({"token": token, "uid": "04A1B2C3D4E5F6", **extra}),
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 400, (name, token))

    def test_digits_that_are_not_numbers_are_not_read_as_numbers(self):
        # "²".isdigit() is waar, maar int("²") breekt.
        for value in ("²", "①", "1²", ""):
            self.assertIsNone(as_id(value))
        self.assertEqual(as_id("12"), 12)
        volunteer = user(username="vera")
        self.client.force_login(volunteer)
        self.assertEqual(self.client.get(reverse("my_hours"), {"seizoen": "²"}).status_code, 200)


class IBANCheckDigitTests(TestCase):
    def _with_check(self, wanted):
        """Een NL-nummer waarvan de juiste controlecijfers ``wanted`` zijn."""
        for number in range(100000):
            bban = f"ABNA{number:010d}"
            remainder = iban_tools._mod97(f"NL00{bban}")
            if f"{98 - remainder:02d}" == wanted:
                return bban
        raise AssertionError(wanted)

    def test_check_digits_outside_02_to_98_are_refused(self):
        # 99 rekent als 02, 00 als 97 en 01 als 98: de som komt uit, maar zo'n nummer bestaat niet.
        for fake, real in (("99", "02"), ("00", "97"), ("01", "98")):
            bban = self._with_check(real)
            self.assertTrue(iban_tools.is_valid(f"NL{real}{bban}"))
            self.assertEqual(iban_tools._mod97(f"NL{fake}{bban}"), 1)
            self.assertFalse(iban_tools.is_valid(f"NL{fake}{bban}"), fake)


class BalanceWithoutTheGateTests(TransactionTestCase):
    """Een saldo tonen wacht niet op de centrale vergrendeling: anders staan
    alle telefoons die hun scherm verversen in dezelfde rij als het klokken."""

    serialized_rollback = True

    def test_a_balance_is_read_while_someone_else_holds_the_gate(self):
        from django.db import OperationalError, connection, connections

        from uren.credits_engine import summarise
        from uren.locking import DOMAIN_LOCK, domain_transaction

        self.assertEqual(connection.vendor, "postgresql")
        person = user(username="vera")
        other = connections.create_connection("default")
        try:
            other.set_autocommit(False)
            with other.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [DOMAIN_LOCK])
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '500ms'")
            try:
                # De vergrendeling is echt bezet: een wijziging zou moeten wachten.
                with self.assertRaises(OperationalError), domain_transaction():
                    pass
                self.assertFalse(connection.in_atomic_block)
                summary = summarise(person)
                self.assertEqual(list(summary.results), list(summarise(person).results))
                self.assertFalse(connection.in_atomic_block)
            finally:
                with connection.cursor() as cursor:
                    cursor.execute("RESET lock_timeout")
        finally:
            other.rollback()
            other.close()

    def test_inside_a_change_it_still_takes_its_turn(self):
        from django.db import connection, transaction

        from uren.credits_engine import summarise
        from uren.locking import DOMAIN_LOCK

        person = user(username="vera")
        with transaction.atomic():
            summarise(person)
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = %s "
                    "AND pid = pg_backend_pid() AND granted",
                    [DOMAIN_LOCK],
                )
                self.assertEqual(cursor.fetchone()[0], 1)
