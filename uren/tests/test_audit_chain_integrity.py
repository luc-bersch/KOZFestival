"""De auditketen tegen tail-truncatie, verzette tijdstippen en de app-rol (FB-003).

De audit van 8 oktober 2026 verwijderde de laatste gebeurtenis via de
retentievlag, schakelde daarna de trigger uit en verschoof alle tijdstippen
dertig dagen. `verify_audit` bleef "Auditketen geldig" melden, met een
applicatierol die superuser was.
"""

import json
import tempfile
import uuid
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from uren.audit import (
    AuditChainError,
    event_hash_for,
    record_event,
    verify_chain,
)
from uren.db_roles import apply_app_role_grants
from uren.management.commands import runworker
from uren.models import AuditChainAnchor, AuditEvent, WorkerHeartbeat

from .factories import user
from .test_financial_migration import migrate_to_latest


def as_superuser(sql, params=None):
    """Wat iemand met de oude superuser-rechten van de app kon doen."""
    with connection.cursor() as cursor:
        # Django maakt foreign keys uitgesteld; ALTER TABLE weigert zolang er
        # binnen de testtransactie nog controles openstaan.
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("ALTER TABLE uren_auditevent DISABLE TRIGGER USER")
        try:
            cursor.execute(sql, params or [])
        finally:
            cursor.execute("ALTER TABLE uren_auditevent ENABLE TRIGGER USER")


def verify(**options):
    out = StringIO()
    call_command("verify_audit", stdout=out, **options)
    return out.getvalue()


class ChainHashTests(TestCase):
    def setUp(self):
        for index in range(3):
            record_event("test.event", details={"i": index})

    def test_new_events_use_hash_version_two(self):
        self.assertEqual(set(AuditEvent.objects.values_list("hash_version", flat=True)), {2})
        self.assertIn("geldig", verify())

    def test_a_shifted_timestamp_breaks_the_chain(self):
        as_superuser("UPDATE uren_auditevent SET occurred_at = occurred_at - interval '30 days'")
        with self.assertRaises(CommandError):
            verify()

    def test_a_shifted_single_timestamp_breaks_the_chain(self):
        middle = AuditEvent.objects.order_by("sequence")[1]
        as_superuser(
            "UPDATE uren_auditevent SET occurred_at = occurred_at + interval '1 second' WHERE id = %s",
            [middle.pk],
        )
        with self.assertRaises(CommandError):
            verify()

    def test_a_hole_in_the_positions_is_reported(self):
        last = AuditEvent.objects.order_by("-sequence").first()
        as_superuser("UPDATE uren_auditevent SET sequence = sequence + 5 WHERE id = %s", [last.pk])
        with self.assertRaisesMessage(CommandError, "ontbreekt"):
            verify()

    def test_a_downgrade_to_version_one_is_a_break(self):
        last = AuditEvent.objects.order_by("-sequence").first()
        previous = AuditEvent.objects.order_by("-sequence")[1]
        forged = event_hash_for(
            version=1, previous=previous.event_hash, action=last.action, actor_id=last.actor_id,
            target_type=last.target_type, target_id=last.target_id, details=last.details,
        )
        as_superuser(
            "UPDATE uren_auditevent SET hash_version = 1, event_hash = %s WHERE id = %s",
            [forged, last.pk],
        )
        with self.assertRaisesMessage(CommandError, "oude hashversie"):
            verify()


class DatabaseGuardTests(TestCase):
    def setUp(self):
        for index in range(3):
            record_event("test.event", details={"i": index})

    def refused(self, sql, params=None):
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, params or [])

    def test_the_old_retention_flag_no_longer_deletes_audit_events(self):
        # De eerste stap van de reproductie uit de audit.
        last = AuditEvent.objects.order_by("-sequence").first()
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL feestbouwers.retention_cleanup = 'on'")
            cursor.execute("DELETE FROM uren_auditevent WHERE id = %s", [last.pk])
        self.assertTrue(AuditEvent.objects.filter(pk=last.pk).exists())

    def test_even_the_prune_flag_cannot_take_the_tail(self):
        last = AuditEvent.objects.order_by("-sequence").first()
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL feestbouwers.audit_prune = 'on'")
            cursor.execute("DELETE FROM uren_auditevent WHERE id = %s", [last.pk])

    def test_the_anchor_only_moves_through_the_prune_function(self):
        self.refused(
            "INSERT INTO uren_auditchainanchor (id, previous_hash, pruned_count, last_sequence, updated_at) "
            "VALUES (1, 'x', 0, 99, now())"
        )

    def test_the_prune_function_refuses_anything_younger_than_a_year(self):
        self.refused("SELECT uren_prune_audit_prefix(%s)", [timezone.now() - timedelta(days=30)])

    def test_the_prune_function_takes_an_old_prefix_and_moves_the_anchor(self):
        first = AuditEvent.objects.order_by("sequence").first()
        as_superuser(
            "UPDATE uren_auditevent SET occurred_at = now() - interval '800 days' WHERE id = %s",
            [first.pk],
        )
        # De hash van het eerste event klopt nu niet meer; dat maakt voor het
        # snoeien niet uit — het event verdwijnt — en de rest blijft geldig.
        with connection.cursor() as cursor:
            cursor.execute("SELECT uren_prune_audit_prefix(%s)", [timezone.now() - timedelta(days=700)])
            self.assertEqual(cursor.fetchone()[0], 1)
        anchor = AuditChainAnchor.objects.get(pk=1)
        self.assertEqual(anchor.last_sequence, first.sequence)
        self.assertEqual(anchor.previous_hash, first.event_hash)
        self.assertIn("geldig", verify())


class CheckpointTests(TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "audit" / "checkpoint.json"
        for index in range(3):
            record_event("test.event", details={"i": index})

    def tearDown(self):
        self.directory.cleanup()

    def test_tail_truncation_is_detected_against_the_checkpoint(self):
        verify(checkpoint=str(self.path), write_checkpoint=True)
        stored = json.loads(self.path.read_text())
        self.assertEqual(stored["sequence"], AuditEvent.objects.order_by("-sequence").first().sequence)

        last = AuditEvent.objects.order_by("-sequence").first()
        as_superuser("DELETE FROM uren_auditevent WHERE id = %s", [last.pk])
        # Zonder ankerpunt is het restant een geldige keten — precies het probleem.
        self.assertIn("geldig", verify())
        with self.assertRaisesMessage(CommandError, "ingekort"):
            verify(checkpoint=str(self.path))

    def test_a_rewritten_history_is_detected_against_the_checkpoint(self):
        verify(checkpoint=str(self.path), write_checkpoint=True)
        head = AuditEvent.objects.order_by("-sequence").first()
        as_superuser("UPDATE uren_auditevent SET event_hash = %s WHERE id = %s", ["f" * 64, head.pk])
        with self.assertRaises(CommandError):
            verify(checkpoint=str(self.path))

    def test_the_checkpoint_only_moves_forward(self):
        verify(checkpoint=str(self.path), write_checkpoint=True)
        record_event("test.later")
        verify(checkpoint=str(self.path), write_checkpoint=True)
        self.assertEqual(
            json.loads(self.path.read_text())["sequence"],
            AuditEvent.objects.order_by("-sequence").first().sequence,
        )

    def test_a_reset_is_recorded(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"sequence": 999, "hash": "0" * 64}))
        with self.assertRaises(CommandError):
            verify(checkpoint=str(self.path))
        verify(checkpoint=str(self.path), reset_checkpoint=True)
        self.assertTrue(AuditEvent.objects.filter(action="audit.checkpoint_reset").exists())
        self.assertIn("geldig", verify(checkpoint=str(self.path)))


class WorkerAuditCheckTests(TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "checkpoint.json"
        record_event("test.event")
        self.heartbeat = WorkerHeartbeat.objects.create(name="periodic", last_seen_at=timezone.now(),
                                                        last_success_at=timezone.now())

    def tearDown(self):
        self.directory.cleanup()

    def run_check(self, alerts):
        self.heartbeat.refresh_from_db()
        self.heartbeat.last_audit_check_at = None
        with override_settings(AUDIT_CHECKPOINT_PATH=str(self.path)), \
                patch.object(runworker, "alert_worker", side_effect=alerts.append):
            return runworker.run_audit_check(self.heartbeat, timezone.now(), StringIO())

    def test_the_worker_verifies_writes_the_anchor_and_alerts_once_on_a_break(self):
        alerts = []
        self.assertEqual(self.run_check(alerts), "")
        self.assertTrue(self.path.exists())
        self.assertNotIn("audit", Client().get(reverse("health")).json())

        last = AuditEvent.objects.order_by("-sequence").first()
        as_superuser("DELETE FROM uren_auditevent WHERE id = %s", [last.pk])
        self.assertIn("ingekort", self.run_check(alerts))
        self.assertEqual(len(alerts), 1)
        self.run_check(alerts)
        self.assertEqual(len(alerts), 1, "dezelfde breuk wordt niet elk uur opnieuw gemeld")
        # Van buiten niet te zien (C9); de beheerder ziet het in de app.
        self.assertNotIn("audit", Client().get(reverse("health")).json())

        admin = user(username="beheer", is_admin=True)
        client = Client()
        client.force_login(admin)
        self.assertContains(client.get(reverse("dashboard"), follow=True), "Auditketen gebroken")

    def test_the_check_is_spaced_by_the_interval(self):
        self.heartbeat.last_audit_check_at = timezone.now()
        with patch.object(runworker, "verify_audit_chain") as check:
            self.assertIsNone(runworker.run_audit_check(self.heartbeat, timezone.now(), StringIO()))
        check.assert_not_called()


class VersionOneSealTests(TransactionTestCase):
    """De migratie verzegelt tijdstippen van regels die al bestonden."""

    serialized_rollback = True

    def test_existing_rows_keep_verifying_and_their_timestamps_are_sealed(self):
        executor = MigrationExecutor(connection)
        try:
            executor.migrate([("uren", "0049_payout_file_download")])
            old = executor.loader.project_state([("uren", "0049_payout_file_download")]).apps
            Event = old.get_model("uren", "AuditEvent")
            previous = ""
            start = (AuditEvent.objects.order_by("-sequence").values_list("sequence", flat=True).first() or 0) + 1
            for offset in range(3):
                digest = event_hash_for(version=1, previous=previous, action="legacy.event", actor_id=None,
                                        target_type="", target_id="", details={"n": offset})
                Event.objects.create(action="legacy.event", details={"n": offset}, event_hash=digest,
                                     previous_hash=previous, sequence=start + offset)
                previous = digest
            migrate_to_latest()

            seal = AuditEvent.objects.get(action="audit.chain_upgraded")
            self.assertEqual(seal.hash_version, 2)
            self.assertEqual(seal.details["v1_count"], 3)
            head = verify_chain()
            self.assertEqual(head.unsealed_v1, 0)

            legacy = AuditEvent.objects.filter(action="legacy.event").order_by("sequence")[1]
            as_superuser(
                "UPDATE uren_auditevent SET occurred_at = occurred_at - interval '30 days' WHERE id = %s",
                [legacy.pk],
            )
            with self.assertRaisesMessage(AuditChainError, "Tijdstip"):
                verify_chain()
        finally:
            migrate_to_latest()


class ApplicationRoleTests(TransactionTestCase):
    """Met de rechten van de applicatierol is de keten niet meer te slopen."""

    serialized_rollback = True

    def setUp(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            if not cursor.fetchone()[0]:
                self.skipTest("Rollen aanmaken vraagt een superuser in de testdatabase.")
            self.role = f"fb_app_{uuid.uuid4().hex[:8]}"
            cursor.execute(f'CREATE ROLE "{self.role}" NOLOGIN')
        apply_app_role_grants(self.role)
        for index in range(3):
            record_event("test.event", details={"i": index})

    def tearDown(self):
        with connection.cursor() as cursor:
            cursor.execute("RESET ROLE")
            cursor.execute(f'DROP OWNED BY "{self.role}"')
            cursor.execute(f'DROP ROLE "{self.role}"')

    def as_app(self, sql, params=None):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'SET LOCAL ROLE "{self.role}"')
            cursor.execute(sql, params or [])
            return cursor.fetchall() if cursor.description else None

    def test_the_application_role_cannot_rewrite_or_truncate_the_chain(self):
        last = AuditEvent.objects.order_by("-sequence").first()
        for sql in (
            "DELETE FROM uren_auditevent",
            "TRUNCATE uren_auditevent",
            "UPDATE uren_auditevent SET occurred_at = occurred_at - interval '1 day'",
            "ALTER TABLE uren_auditevent DISABLE TRIGGER ALL",
            "UPDATE uren_auditchainanchor SET last_sequence = 0",
            "INSERT INTO django_migrations (app, name, applied) VALUES ('x', 'y', now())",
        ):
            with self.subTest(sql=sql), self.assertRaises(DatabaseError):
                self.as_app(sql)
        with self.assertRaises(DatabaseError):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f'SET LOCAL ROLE "{self.role}"')
                cursor.execute("SET LOCAL feestbouwers.retention_cleanup = 'on'")
                cursor.execute("DELETE FROM uren_auditevent WHERE id = %s", [last.pk])
        with self.assertRaises(DatabaseError):
            self.as_app("SELECT uren_prune_audit_prefix(%s)", [timezone.now() - timedelta(days=1)])
        self.assertEqual(AuditEvent.objects.count(), 3)

    def test_the_application_role_can_read_append_and_prune_old_events(self):
        self.assertEqual(self.as_app("SELECT count(*) FROM uren_auditevent")[0][0], 3)
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'SET LOCAL ROLE "{self.role}"')
            record_event("test.as_app")
            cursor.execute("SELECT uren_prune_audit_prefix(%s)", [timezone.now() - timedelta(days=400)])
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            self.assertFalse(cursor.fetchone()[0])
        self.assertTrue(AuditEvent.objects.filter(action="test.as_app").exists())
        self.assertIn("geldig", verify())

    def test_unknown_and_superuser_roles_are_refused(self):
        with self.assertRaisesMessage(RuntimeError, "bestaat niet"):
            apply_app_role_grants("bestaat-niet-" + uuid.uuid4().hex[:6])
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_user")
            superuser = cursor.fetchone()[0]
        with self.assertRaisesMessage(RuntimeError, "superuser"):
            apply_app_role_grants(superuser)
