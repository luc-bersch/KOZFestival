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


class RailwayAppRoleTests(TestCase):
    """S13: op Railway verbindt de app als koz_app, niet als eigenaar."""

    def test_the_password_is_stable_and_differs_per_role(self):
        from uren.db_roles import derived_password

        self.assertEqual(derived_password("sleutel", "koz_app"), derived_password("sleutel", "koz_app"))
        self.assertNotEqual(derived_password("sleutel", "koz_app"), derived_password("sleutel", "ander"))
        self.assertNotEqual(derived_password("sleutel", "koz_app"), derived_password("andere", "koz_app"))
        self.assertNotIn("sleutel", derived_password("sleutel", "koz_app"))

    def test_the_url_keeps_host_port_and_database(self):
        from uren.management.commands.koz_app_rol import url_for

        url = url_for("postgresql://postgres:eigenaar@db.internal:5433/railway?sslmode=require", "koz_app", "ab/c@d")
        self.assertEqual(url, "postgresql://koz_app:ab%2Fc%40d@db.internal:5433/railway?sslmode=require")

    def test_the_app_cannot_read_the_installation_secrets(self):
        if connection.vendor != "postgresql":
            self.skipTest("Alleen PostgreSQL kent rollen.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            if not cursor.fetchone()[0]:
                self.skipTest("Rollen aanmaken vraagt een superuser in de testdatabase.")
        from uren.db_roles import apply_app_role_grants

        role = f"fb_app_{uuid.uuid4().hex[:8]}"
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE IF NOT EXISTS koz_installatie_geheim (naam text, waarde text)")
        try:
            ensure_app_role(role, "een-lang-wachtwoord-voor-de-test")
            apply_app_role_grants(role)
            with connection.cursor() as cursor:
                cursor.execute("SELECT has_table_privilege(%s, 'koz_installatie_geheim', 'SELECT')", [role])
                self.assertFalse(cursor.fetchone()[0])
                cursor.execute("SELECT has_table_privilege(%s, 'uren_auditevent', 'DELETE')", [role])
                self.assertFalse(cursor.fetchone()[0])
                cursor.execute("SELECT has_table_privilege(%s, 'uren_auditevent', 'INSERT')", [role])
                self.assertTrue(cursor.fetchone()[0])
        finally:
            with connection.cursor() as cursor:
                cursor.execute(f'DROP OWNED BY "{role}"')
                cursor.execute(f'DROP ROLE "{role}"')


class BucketCheckpointTests(TestCase):
    """Het ankerpunt in de bucket overleeft een herstart (S13)."""

    def test_round_trip_through_the_bucket(self):
        from unittest import mock

        from uren import audit, media_store

        stored = {}
        with (
            override_settings(AUDIT_CHECKPOINT_PATH="bucket:audit/checkpoint.json"),
            mock.patch.object(media_store, "read_bytes", side_effect=lambda key: stored.get(key)),
            mock.patch.object(media_store, "write_bytes", side_effect=lambda key, data, **kw: stored.__setitem__(key, data)),
        ):
            location = audit.checkpoint_path()
            self.assertEqual(str(location), "bucket:audit/checkpoint.json")
            self.assertIsNone(audit.load_checkpoint())
            head = audit.verify_chain()
            self.assertTrue(audit.write_checkpoint(head))
            self.assertEqual(audit.load_checkpoint(), {"sequence": head.sequence, "hash": head.event_hash})
            self.assertIn("audit/checkpoint.json", stored)


class CheckpointRobustnessTests(TestCase):
    """Review S13: de bucket mag geen valse breuk geven en niets laten crashen."""

    def test_a_bucket_outage_is_not_an_audit_break(self):
        from unittest import mock

        from botocore.exceptions import EndpointConnectionError

        from uren import audit, media_store

        down = EndpointConnectionError(endpoint_url="https://bucket.invalid")
        with (
            override_settings(AUDIT_CHECKPOINT_PATH="bucket:audit/checkpoint.json"),
            mock.patch.object(media_store, "read_bytes", side_effect=down),
            mock.patch.object(media_store, "write_bytes", side_effect=down),
        ):
            self.assertIsNone(audit.load_checkpoint())
            self.assertFalse(audit.write_checkpoint(audit.verify_chain()))

    def test_a_newer_head_from_another_worker_is_not_a_shortening(self):
        from uren import audit
        from uren.models import AuditEvent

        audit.record_event("test.een")
        older = audit.verify_chain()
        audit.record_event("test.twee")
        newer = AuditEvent.objects.order_by("-sequence").first()
        # De andere worker legde het nieuwere hoofd al vast; deze zag het oude.
        audit.compare_with_checkpoint(older, {"sequence": newer.sequence, "hash": newer.event_hash})
        with self.assertRaises(audit.AuditChainError):
            audit.compare_with_checkpoint(older, {"sequence": newer.sequence + 5, "hash": "x"})

    def test_the_anchor_never_moves_back(self):
        from unittest import mock

        from uren import audit, media_store

        audit.record_event("test.een")
        head = audit.verify_chain()
        stored = {"audit/checkpoint.json": b'{"sequence": 999999, "hash": "later"}'}
        with (
            override_settings(AUDIT_CHECKPOINT_PATH="bucket:audit/checkpoint.json"),
            mock.patch.object(media_store, "read_bytes", side_effect=lambda key: stored.get(key)),
            mock.patch.object(media_store, "write_bytes", side_effect=lambda key, data, **kw: stored.__setitem__(key, data)),
        ):
            self.assertFalse(audit.write_checkpoint(head))
        self.assertIn(b"999999", stored["audit/checkpoint.json"])


class AppRoleCommandTests(TestCase):
    def test_without_a_working_login_nothing_is_printed(self):
        from io import StringIO
        from unittest import mock

        from django.core.management import CommandError, call_command

        from uren.management.commands import koz_app_rol

        out = StringIO()
        with (
            mock.patch.dict("os.environ", {"DATABASE_URL": "postgresql://eigenaar:x@db:5432/app"}),
            override_settings(SECRET_KEY="een-echte-sleutel-voor-de-test"),
            mock.patch.object(koz_app_rol, "can_log_in", return_value=False),
            mock.patch.object(koz_app_rol, "ensure_app_role"),
            mock.patch.object(koz_app_rol, "apply_app_role_grants"),
            self.assertRaises(CommandError),
        ):
            call_command("koz_app_rol", stdout=out)
        self.assertEqual(out.getvalue(), "")

    def test_a_dev_key_is_refused(self):
        from unittest import mock

        from django.core.management import CommandError, call_command

        with (
            mock.patch.dict("os.environ", {"DATABASE_URL": "postgresql://eigenaar:x@db:5432/app"}),
            override_settings(SECRET_KEY="dev-only-change-me"),
            self.assertRaises(CommandError),
        ):
            call_command("koz_app_rol")
