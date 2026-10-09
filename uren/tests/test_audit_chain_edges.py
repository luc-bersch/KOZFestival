"""Randen van de auditketen: verzegeling, snoeien en het externe ankerpunt.

``test_audit_chain_integrity`` dekt de aanvallen uit de audit van 8 oktober.
Hier staan de paden eromheen: een gedeeltelijk weggesnoeid blok van vóór
hashversie 2, een anker dat na het snoeien nog steeds moet passen, een
onleesbaar of half geschreven ankerpunt, en wat ``verify_audit`` dan zegt.
"""

import json
import tempfile
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from uren.audit import (
    AuditChainError,
    ChainHead,
    _v1_seal_digest,
    compare_with_checkpoint,
    event_hash_for,
    load_checkpoint,
    record_event,
    verify_chain,
    write_checkpoint,
)
from uren.middleware import current_request
from uren.models import AuditChainAnchor, AuditEvent
from uren.retention import retention_cutoffs, years_ago

from .factories import user
from .test_audit_chain_integrity import as_superuser


def verify(**options):
    out = StringIO()
    call_command("verify_audit", stdout=out, **options)
    return out.getvalue()


def prune(cutoff):
    with connection.cursor() as cursor:
        cursor.execute("SELECT uren_prune_audit_prefix(%s)", [cutoff])
        return cursor.fetchone()[0]


def version_one_events(count, *, first_occurred_at=None):
    """Een keten van regels zoals ze vóór hashversie 2 werden geschreven."""
    assert not AuditEvent.objects.exists(), "deze opzet begint op een lege keten"
    previous = ""
    created = []
    for index in range(count):
        digest = event_hash_for(version=1, previous=previous, action="legacy.event", actor_id=None,
                                target_type="", target_id="", details={"n": index})
        occurred_at = timezone.now()
        if index == 0 and first_occurred_at is not None:
            occurred_at = first_occurred_at
        created.append(AuditEvent.objects.create(
            action="legacy.event", details={"n": index}, event_hash=digest, previous_hash=previous,
            sequence=index + 1, occurred_at=occurred_at, hash_version=1,
        ))
        previous = digest
    return created


def seal(events, chunk_size):
    """De verzegeling die migratie 0050 schrijft, met een eigen blokgrootte."""
    rows = list(AuditEvent.objects.filter(pk__in=[e.pk for e in events])
                .order_by("sequence").values_list("sequence", "occurred_at"))
    first = rows[0][0]
    chunks = {}
    for sequence, occurred_at in rows:
        chunks.setdefault((sequence - first) // chunk_size, []).append((sequence, occurred_at))
    return record_event("audit.chain_upgraded", details={
        "v1_first_sequence": first,
        "v1_last_sequence": rows[-1][0],
        "v1_count": len(rows),
        "chunk_size": chunk_size,
        "chunk_digests": [_v1_seal_digest(chunks[index]) for index in sorted(chunks)],
    })


class RequestContextTests(TestCase):
    def setUp(self):
        self.actor = user(username="ip-actor")
        self.request = RequestFactory().get("/", REMOTE_ADDR="203.0.113.9", HTTP_USER_AGENT="Testbrowser/1.0 " + "x" * 400)
        self.request.user = self.actor

    def record(self):
        token = current_request.set(self.request)
        try:
            return record_event("test.with_request")
        finally:
            current_request.reset(token)

    def test_ip_and_user_agent_are_only_stored_when_enabled(self):
        with override_settings(AUDIT_STORE_IP=False, AUDIT_STORE_USER_AGENT=False):
            plain = self.record()
        self.assertIsNone(plain.ip_address)
        self.assertEqual(plain.user_agent, "")
        # De ingelogde gebruiker van het verzoek is de actor, ook zonder IP.
        self.assertEqual(plain.actor, self.actor)

        with override_settings(AUDIT_STORE_IP=True, AUDIT_STORE_USER_AGENT=True):
            stored = self.record()
        self.assertEqual(stored.ip_address, "203.0.113.9")
        self.assertEqual(len(stored.user_agent), 300)
        self.assertTrue(stored.user_agent.startswith("Testbrowser/1.0"))
        self.assertIn("geldig", verify())


class VersionOneSealEdgeTests(TestCase):
    def test_a_chain_of_only_version_one_counts_as_unsealed(self):
        version_one_events(3)
        head = verify_chain()
        self.assertEqual((head.stored, head.unsealed_v1), (3, 3))
        self.assertIn("van 3 regel(s) van vóór hashversie 2", verify())

    def test_a_version_two_event_without_a_seal_is_a_break(self):
        version_one_events(2)
        record_event("test.niet_de_verzegeling")
        with self.assertRaisesMessage(AuditChainError, "niet verzegeld"):
            verify_chain()

    def test_a_partly_pruned_block_is_unchecked_and_the_rest_still_verified(self):
        events = version_one_events(4, first_occurred_at=timezone.now() - timedelta(days=800))
        seal(events, chunk_size=2)
        self.assertEqual(verify_chain().unsealed_v1, 0)

        self.assertEqual(prune(timezone.now() - timedelta(days=700)), 1)
        head = verify_chain()
        # Blok [1, 2] mist zijn eerste regel en is niet meer na te rekenen;
        # blok [3, 4] is compleet en wordt gewoon gecontroleerd.
        self.assertEqual((head.stored, head.pruned, head.unsealed_v1), (4, 1, 1))
        self.assertIn("1 volgens bewaarbeleid verwijderd", verify())

        third = AuditEvent.objects.get(sequence=3)
        as_superuser(
            "UPDATE uren_auditevent SET occurred_at = occurred_at + interval '1 minute' WHERE id = %s",
            [third.pk],
        )
        with self.assertRaisesMessage(AuditChainError, "tussen positie 3 en 4"):
            verify_chain()

    def test_a_seal_without_a_digest_for_a_block_leaves_that_block_unchecked(self):
        events = version_one_events(3)
        record_event("audit.chain_upgraded", details={
            "v1_first_sequence": 1, "v1_last_sequence": 3, "v1_count": 3,
            "chunk_size": 2, "chunk_digests": [_v1_seal_digest(
                AuditEvent.objects.filter(pk__in=[e.pk for e in events[:2]])
                .order_by("sequence").values_list("sequence", "occurred_at")
            )],
        })
        self.assertEqual(verify_chain().unsealed_v1, 1)


class CheckpointAfterPruningTests(TestCase):
    def setUp(self):
        self.first = record_event("test.old")
        for index in range(3):
            record_event("test.event", details={"i": index})
        as_superuser(
            "UPDATE uren_auditevent SET occurred_at = now() - interval '800 days' WHERE id = %s",
            [self.first.pk],
        )

    def test_a_checkpoint_on_a_pruned_position_holds_if_the_anchor_matches(self):
        checkpoint = {"sequence": self.first.sequence, "hash": self.first.event_hash}
        self.assertEqual(prune(timezone.now() - timedelta(days=700)), 1)
        head = verify_chain()
        compare_with_checkpoint(head, checkpoint)

        with self.assertRaisesMessage(AuditChainError, "anker past niet"):
            compare_with_checkpoint(head, {"sequence": self.first.sequence, "hash": "f" * 64})

    def test_a_checkpoint_behind_the_anchor_cannot_be_checked_and_is_accepted(self):
        self.assertFalse(AuditChainAnchor.objects.filter(pk=1).exists())
        second = AuditEvent.objects.get(sequence=self.first.sequence + 1)
        as_superuser(
            "UPDATE uren_auditevent SET occurred_at = now() - interval '799 days' WHERE id = %s",
            [second.pk],
        )
        self.assertEqual(prune(timezone.now() - timedelta(days=700)), 2)
        anchor = AuditChainAnchor.objects.get(pk=1)
        self.assertEqual(anchor.last_sequence, second.sequence)
        compare_with_checkpoint(verify_chain(), {"sequence": self.first.sequence, "hash": "egal"})

    def test_a_removed_prefix_without_the_prune_function_is_truncation(self):
        checkpoint = {"sequence": self.first.sequence, "hash": self.first.event_hash}
        as_superuser("DELETE FROM uren_auditevent WHERE id = %s", [self.first.pk])
        head = ChainHead(sequence=self.first.sequence + 3, event_hash="", stored=3, pruned=0)
        with self.assertRaisesMessage(AuditChainError, "zonder dat de bewaartermijn"):
            compare_with_checkpoint(head, checkpoint)


class CheckpointFileTests(TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "checkpoint.json"
        record_event("test.event")

    def tearDown(self):
        self.directory.cleanup()

    def test_an_unreadable_checkpoint_stops_the_check(self):
        for content in ("{niet json", json.dumps({"hash": "x"}), json.dumps({"sequence": "drie", "hash": "x"})):
            with self.subTest(content=content):
                self.path.write_text(content)
                with self.assertRaisesMessage(AuditChainError, "onleesbaar"):
                    load_checkpoint(self.path)
                with self.assertRaisesMessage(CommandError, "onleesbaar"):
                    verify(checkpoint=str(self.path))

    def test_a_reset_over_an_unreadable_checkpoint_is_recorded_as_such(self):
        self.path.write_text("{kapot")
        verify(checkpoint=str(self.path), reset_checkpoint=True)
        reset = AuditEvent.objects.get(action="audit.checkpoint_reset")
        self.assertEqual(reset.details["previous"], {"onleesbaar": True})
        stored = load_checkpoint(self.path)
        # Het nieuwe anker staat op het hoofd ná de resetgebeurtenis.
        self.assertEqual(stored["sequence"], reset.sequence)
        self.assertEqual(stored["hash"], reset.event_hash)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_a_reset_needs_a_configured_checkpoint(self):
        with override_settings(AUDIT_CHECKPOINT_PATH=""), \
                self.assertRaisesMessage(CommandError, "geen ankerpunt ingesteld"):
            verify(reset_checkpoint=True)
        self.assertFalse(AuditEvent.objects.filter(action="audit.checkpoint_reset").exists())

    def test_without_a_checkpoint_the_command_warns_about_truncation(self):
        with override_settings(AUDIT_CHECKPOINT_PATH=""):
            output = verify()
        self.assertIn("geen extern ankerpunt", output)
        self.assertFalse(write_checkpoint(verify_chain()))

    def test_a_privileged_database_role_is_reported(self):
        with patch("uren.management.commands.verify_audit.database_role_is_privileged", return_value=True):
            self.assertIn("superuser of als eigenaar", verify(checkpoint=str(self.path)))
        with patch("uren.management.commands.verify_audit.database_role_is_privileged", return_value=False):
            self.assertNotIn("superuser", verify(checkpoint=str(self.path)))

    def test_a_failed_write_keeps_the_old_checkpoint_and_leaves_no_temp_file(self):
        verify(checkpoint=str(self.path), write_checkpoint=True)
        before = self.path.read_text()
        record_event("test.later")
        with patch("uren.audit.os.replace", side_effect=OSError("schijf vol")), \
                self.assertRaises(OSError):
            write_checkpoint(verify_chain(), self.path)
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["checkpoint.json"])


class DatabaseRoleCheckTests(TestCase):
    def test_the_owner_of_the_audit_table_is_seen_as_privileged(self):
        from uren.audit import database_role_is_privileged

        # De testgebruiker heeft de tabellen gemaakt en is dus eigenaar: precies
        # de opstelling waarvoor verify_audit hoort te waarschuwen.
        self.assertTrue(database_role_is_privileged())
        self.assertIn("superuser of als eigenaar", verify())


class RetentionCutoffTests(TestCase):
    def test_a_leap_day_falls_back_to_the_last_day_of_february(self):
        leap_day = datetime(2028, 2, 29, 12, 0, tzinfo=UTC)
        self.assertEqual(years_ago(leap_day, 1), datetime(2027, 2, 28, 12, 0, tzinfo=UTC))
        self.assertEqual(years_ago(leap_day, 4), datetime(2024, 2, 29, 12, 0, tzinfo=UTC))

    def test_a_retention_shorter_than_a_year_is_refused(self):
        with self.assertRaisesMessage(ValueError, "minimaal één jaar"):
            years_ago(timezone.now(), 0)
        with override_settings(PRIVACY_AUDIT_RETENTION_YEARS=0), self.assertRaises(ValueError):
            retention_cutoffs()

    def test_the_shortest_retention_still_passes_the_database_floor(self):
        # De databasefunctie weigert alles jonger dan 364 dagen; één jaar
        # bewaartermijn moet daar op elke datum, ook rond een schrikkeldag, aan
        # voldoen. Anders faalt de retentie stil elke nacht.
        for moment in (datetime(2028, 2, 29, 0, 0, tzinfo=UTC), datetime(2027, 3, 1, 0, 0, tzinfo=UTC)):
            with self.subTest(moment=moment):
                self.assertGreaterEqual(moment - years_ago(moment, 1), timedelta(days=365))
