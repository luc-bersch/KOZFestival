"""Practice mode: a dress rehearsal with real scans that leaves nothing behind.

Before an event the organisation wants to try the whole flow with a small
group: install the app, add a passkey, scan the kiosk, clock out, review. That
needs the real screens and the real kiosk, but the hours must not count.

While practice mode is on, every new registration is marked ``practice``
(``TimeEntry.save``). Practice registrations never count for credits, payouts
or exports. Ending practice deletes them, together with what hangs off them:
revisions, attendance observations and round participants, and the scan proofs
nobody else refers to. Configuration made during the practice (accounts,
passkeys, kiosks, stickers, badges, shifts) stays: setting that up is half the
point of rehearsing.

The audit log is not touched. It records that practice started, which
registrations were created, and that they were deleted at the end; the chain
stays verifiable.
"""
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone

from .audit import record_event
from .locking import serialised
from .models import (
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    AttendanceRoundParticipant,
    PlatformSettings,
    TimeEntry,
    TimeEntryRevision,
)


class PracticeError(Exception):
    pass


def practice_summary():
    entries = TimeEntry.objects.filter(practice=True)
    return {
        "entries": entries.count(),
        "open": entries.filter(ended_at__isnull=True).count(),
        "people": entries.values("volunteer_id").distinct().count(),
    }


@serialised
def start_practice(*, actor):
    settings_row, _ = PlatformSettings.objects.select_for_update().get_or_create(pk=1)
    if settings_row.practice_started_at:
        raise PracticeError("De oefenmodus staat al aan.")
    if TimeEntry.objects.filter(practice=False, ended_at__isnull=True).exists():
        # A real open registration that is clocked out during practice would
        # stay real while the clock-in moment was real too; that is correct,
        # but it makes the rehearsal confusing. Ask for a clean start.
        raise PracticeError(
            "Er staan nog mensen ingeklokt. Start de oefening als iedereen is uitgeklokt."
        )
    settings_row.practice_started_at = timezone.now()
    settings_row.practice_started_by = actor
    settings_row.save(update_fields=("practice_started_at", "practice_started_by", "updated_at"))
    record_event("practice.started", actor=actor, target=settings_row)
    return settings_row


def _allow_guarded_deletes():
    # Revisions and observations are append-only in PostgreSQL. The same
    # transaction-local switch the retention job uses tells the database this
    # delete is meant; it resets at commit or rollback. The switch alone is not
    # enough (S-4): the database only lets go of history that belongs to a
    # practice registration, and ``practice`` is fixed once a row exists.
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL feestbouwers.retention_cleanup = 'on'")


@serialised
def end_practice(*, actor):
    settings_row = PlatformSettings.objects.select_for_update().filter(pk=1).first()
    if not settings_row or not settings_row.practice_started_at:
        raise PracticeError("De oefenmodus staat niet aan.")
    with transaction.atomic():
        _allow_guarded_deletes()
        entries = TimeEntry.objects.select_for_update().filter(practice=True)
        entry_ids = list(entries.values_list("pk", flat=True))
        proof_ids = {
            proof_id
            for pair in entries.values_list("start_proof_id", "end_proof_id")
            for proof_id in pair
            if proof_id
        }
        round_ids = set(
            AttendanceRoundParticipant.objects.filter(entry_id__in=entry_ids).values_list(
                "round_id", flat=True
            )
        ) | set(
            AttendanceObservation.objects.filter(entry_id__in=entry_ids).values_list(
                "round_id", flat=True
            )
        )
        counts = {"entries": len(entry_ids)}
        revisions = TimeEntryRevision.objects.filter(entry_id__in=entry_ids)
        counts["revisions"] = revisions.count()
        revisions._raw_delete(revisions.db)
        observations = AttendanceObservation.objects.filter(entry_id__in=entry_ids)
        counts["observations"] = observations.count()
        observations._raw_delete(observations.db)
        counts["participants"], _ = AttendanceRoundParticipant.objects.filter(
            entry_id__in=entry_ids
        ).delete()
        # Notifications that link to a registration that is about to go.
        from .models import Notification

        Notification.objects.filter(
            url__in=[reverse("manual_entry_edit", args=[pk]) for pk in entry_ids]
        ).delete()
        entries.delete()
        counts["proofs"], _ = AttendanceProof.objects.filter(pk__in=proof_ids).delete()
        # Rounds held only on practice registrations are empty now.
        counts["rounds"], _ = AttendanceRound.objects.filter(
            pk__in=round_ids, participants__isnull=True, observations__isnull=True
        ).delete()
        started_at = settings_row.practice_started_at
        settings_row.practice_started_at = None
        settings_row.practice_started_by = None
        settings_row.save(
            update_fields=("practice_started_at", "practice_started_by", "updated_at")
        )
        record_event(
            "practice.ended",
            actor=actor,
            target=settings_row,
            details={"started_at": started_at.isoformat(), "entry_ids": entry_ids, **counts},
        )
    return counts
