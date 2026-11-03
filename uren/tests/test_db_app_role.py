"""De applicatierol bij een verse installatie (november 2026).

Het init-script van Postgres draait als gebruiker ``postgres`` en kan het
secret van de app (uid 10001, modus 0600) niet lezen. Het maakte de rol dan
aan met een leeg wachtwoord, waarna web bij een verse installatie niet startte.
Nu maakt de migrate-service de rol aan of zet hij het wachtwoord gelijk.
"""
import tempfile
import uuid

from django.db import connection
from django.test import TestCase, override_settings

from uren.db_roles import _app_role_password, apply_grants_after_migrate, ensure_app_role


class AppRoleTests(TestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Alleen PostgreSQL kent rollen.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            if not cursor.fetchone()[0]:
                self.skipTest("Rollen aanmaken vraagt een superuser in de testdatabase.")
        self.role = f"fb_app_{uuid.uuid4().hex[:8]}"

    def tearDown(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [self.role])
            if cursor.fetchone():
                cursor.execute(f'DROP OWNED BY "{self.role}"')
                cursor.execute(f'DROP ROLE "{self.role}"')

    def role_row(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT rolcanlogin, rolsuper, rolpassword IS NOT NULL FROM pg_authid WHERE rolname = %s",
                [self.role],
            )
            return cursor.fetchone()

    def test_a_missing_role_is_created_with_login_and_a_password(self):
        self.assertTrue(ensure_app_role(self.role, "een-lang-wachtwoord-voor-de-test"))
        self.assertEqual(self.role_row(), (True, False, True))

    def test_an_existing_role_gets_its_password_again(self):
        with connection.cursor() as cursor:
            cursor.execute(f'CREATE ROLE "{self.role}" LOGIN')
        self.assertEqual(self.role_row()[2], False)
        ensure_app_role(self.role, "een-lang-wachtwoord-voor-de-test")
        self.assertEqual(self.role_row(), (True, False, True))

    def test_without_a_password_nothing_happens(self):
        self.assertFalse(ensure_app_role(self.role, ""))
        self.assertIsNone(self.role_row())

    def test_a_quote_in_the_password_cannot_break_out(self):
        ensure_app_role(self.role, "x'; DROP ROLE postgres; --")
        self.assertEqual(self.role_row(), (True, False, True))

    def test_migrate_reads_the_password_from_the_secret_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".secret") as secret:
            secret.write("geheim-wachtwoord-uit-een-bestand\n")
            secret.flush()
            with override_settings(DATABASE_APP_ROLE=self.role, DATABASE_APP_PASSWORD_FILE=secret.name):
                from django.conf import settings

                self.assertEqual(_app_role_password(settings), "geheim-wachtwoord-uit-een-bestand")
                apply_grants_after_migrate(sender=None)
        self.assertEqual(self.role_row(), (True, False, True))

    def test_an_unreadable_secret_is_treated_as_missing(self):
        with override_settings(DATABASE_APP_PASSWORD_FILE="/bestaat/niet"):
            from django.conf import settings

            self.assertEqual(_app_role_password(settings), "")
