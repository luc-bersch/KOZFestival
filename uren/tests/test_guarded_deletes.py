"""Append-only-regels: de sessievlag alleen is geen vrijbrief meer (S-4).

Wie de credentials van de app heeft, kan ``SET LOCAL
feestbouwers.retention_cleanup = 'on'`` zetten. Daarmee mocht vroeger elke
urencorrectie, controle of grootboekregel weg. Nu laat de database per regel
alleen los wat minstens een jaar oud is of bij een oefenregistratie hoort.
"""
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import DatabaseError, connection, transaction
from django.test import TestCase
from django.utils import timezone

from uren.db_roles import apply_app_role_grants
from uren.models import (
    AttendanceObservation,
    AttendanceRound,
    CreditEntry,
    CreditType,
    PlatformSettings,
    TimeEntry,
    TimeEntryRevision,
)

from .factories import location, user


class GuardedDeleteTests(TestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Alleen PostgreSQL heeft de triggers.")
        self.volunteer = user(username="vera", full_name="Vera")
        self.controller = user(username="carl", full_name="Carl", is_controller=True)
        self.location = location()
        self.old = timezone.now() - timedelta(days=400)

    def entry(self, *, practice=False):
        # ``TimeEntry.save`` legt bij het aanmaken vast of het een oefening is;
        # daarna ligt dat vast.
        PlatformSettings.objects.update_or_create(
            pk=1, defaults={"practice_started_at": timezone.now() - timedelta(days=1) if practice else None}
        )
        entry = TimeEntry.objects.create(
            volunteer=self.volunteer,
            started_at=timezone.now() - timedelta(hours=3),
            ended_at=timezone.now() - timedelta(hours=1),
            source=TimeEntry.Source.MANUAL,
            status=TimeEntry.Status.APPROVED,
        )
        self.assertEqual(entry.practice, practice)
        return entry

    def revision(self, entry, at=None):
        with patch("django.utils.timezone.now", return_value=at or timezone.now()):
            return TimeEntryRevision.objects.create(
                entry=entry, changed_by=self.controller, old_values={}, new_values={"note": "x"}
            )

    def observation(self, entry, at=None):
        with patch("django.utils.timezone.now", return_value=at or timezone.now()):
            round_obj = AttendanceRound.objects.create(controller=self.controller, location=self.location)
            return AttendanceObservation.objects.create(
                round=round_obj,
                volunteer=self.volunteer,
                entry=entry,
                outcome=AttendanceObservation.Outcome.PRESENT,
            )

    def credit(self, at=None):
        kind, _ = CreditType.objects.get_or_create(
            key="munten", defaults={"name": "Munten", "unit_singular": "munt", "unit_plural": "munten"}
        )
        with patch("django.utils.timezone.now", return_value=at or timezone.now()):
            return CreditEntry.objects.create(
                user=self.volunteer, credit_type=kind, kind=CreditEntry.Kind.ADJUSTMENT,
                amount=Decimal("1"), hours_cycle=1, reason="test",
            )

    def delete(self, table, pk, *, flag=True, role=None):
        with transaction.atomic(), connection.cursor() as cursor:
            if role:
                cursor.execute(f'SET LOCAL ROLE "{role}"')
            if flag:
                cursor.execute("SET LOCAL feestbouwers.retention_cleanup = 'on'")
            # ``table`` komt alleen uit de vaste namen in deze tests.
            cursor.execute(f"DELETE FROM {table} WHERE id = %s", [pk])  # noqa: S608

    def refused(self, table, pk, **kwargs):
        with self.assertRaises(DatabaseError):
            self.delete(table, pk, **kwargs)

    def test_the_flag_no_longer_deletes_recent_history(self):
        entry = self.entry()
        revision = self.revision(entry)
        observation = self.observation(entry)
        credit = self.credit()
        self.refused("uren_timeentryrevision", revision.pk)
        self.refused("uren_attendanceobservation", observation.pk)
        self.refused("uren_creditentry", credit.pk)
        self.assertTrue(TimeEntryRevision.objects.filter(pk=revision.pk).exists())
        self.assertTrue(AttendanceObservation.objects.filter(pk=observation.pk).exists())
        self.assertTrue(CreditEntry.objects.filter(pk=credit.pk).exists())

    def test_history_older_than_a_year_can_go_with_the_flag(self):
        entry = self.entry()
        revision = self.revision(entry, at=self.old)
        observation = self.observation(entry, at=self.old)
        credit = self.credit(at=self.old)
        self.delete("uren_timeentryrevision", revision.pk)
        self.delete("uren_attendanceobservation", observation.pk)
        self.delete("uren_creditentry", credit.pk)
        self.assertFalse(TimeEntryRevision.objects.filter(pk=revision.pk).exists())
        self.assertFalse(AttendanceObservation.objects.filter(pk=observation.pk).exists())
        self.assertFalse(CreditEntry.objects.filter(pk=credit.pk).exists())

    def test_without_the_flag_even_old_history_stays(self):
        revision = self.revision(self.entry(), at=self.old)
        credit = self.credit(at=self.old)
        self.refused("uren_timeentryrevision", revision.pk, flag=False)
        self.refused("uren_creditentry", credit.pk, flag=False)

    def test_practice_history_can_go_with_the_flag(self):
        entry = self.entry(practice=True)
        revision = self.revision(entry)
        observation = self.observation(entry)
        self.delete("uren_timeentryrevision", revision.pk)
        self.delete("uren_attendanceobservation", observation.pk)
        self.assertFalse(TimeEntryRevision.objects.filter(entry=entry).exists())

    def test_a_real_registration_cannot_be_turned_into_practice(self):
        entry = self.entry()
        with self.assertRaises(DatabaseError), transaction.atomic():
            TimeEntry.objects.filter(pk=entry.pk).update(practice=True)
        practice = self.entry(practice=True)
        with self.assertRaises(DatabaseError), transaction.atomic():
            TimeEntry.objects.filter(pk=practice.pk).update(practice=False)
        # Gewoon bewerken blijft kunnen.
        TimeEntry.objects.filter(pk=entry.pk).update(note="Bijgewerkt")

    def test_updates_stay_refused(self):
        revision = self.revision(self.entry(), at=self.old)
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL feestbouwers.retention_cleanup = 'on'")
            cursor.execute(
                "UPDATE uren_timeentryrevision SET created_at = created_at - interval '2 years' WHERE id = %s",
                [revision.pk],
            )

    def test_the_application_role_cannot_use_the_flag_on_recent_history(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            if not cursor.fetchone()[0]:
                self.skipTest("Rollen aanmaken vraagt een superuser in de testdatabase.")
            role = f"fb_app_{uuid.uuid4().hex[:8]}"
            cursor.execute(f'CREATE ROLE "{role}" NOLOGIN')
        apply_app_role_grants(role)
        entry = self.entry()
        revision = self.revision(entry)
        credit = self.credit()
        self.refused("uren_timeentryrevision", revision.pk, role=role)
        self.refused("uren_creditentry", credit.pk, role=role)
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'SET LOCAL ROLE "{role}"')
            cursor.execute("UPDATE uren_timeentry SET practice = true WHERE id = %s", [entry.pk])
        old = self.revision(self.entry(), at=self.old)
        self.delete("uren_timeentryrevision", old.pk, role=role)
        self.assertFalse(TimeEntryRevision.objects.filter(pk=old.pk).exists())
