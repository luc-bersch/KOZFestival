
from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from .audit import record_event
from .locking import serialised
from .models import (
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    AttendanceRoundParticipant,
    AuditChainAnchor,
    AuditEvent,
    CreditEntry,
    CreditPayoutBatch,
    TimeEntry,
    TimeEntryRevision,
)


RETENTION_AUDIT_LOCK = 734822


def years_ago(moment, years):
    if years < 1:
        raise ValueError("Een bewaartermijn moet minimaal één jaar zijn.")
    try:
        return moment.replace(year=moment.year - years)
    except ValueError:
        # 29 februari wordt in een niet-schrikkeljaar 28 februari.
        return moment.replace(year=moment.year - years, day=28)


def retention_cutoffs(now=None):
    now = now or timezone.now()
    return {
        "hours": years_ago(now, settings.PRIVACY_HOURS_RETENTION_YEARS),
        "audit": years_ago(now, settings.PRIVACY_AUDIT_RETENTION_YEARS),
    }


def _expired_audit_prefix(cutoff):
    """The contiguous head of the chain that the retention policy will remove.

    Shared by the preview and the enforcement so the announced number and the
    deleted number cannot drift apart. See ``_prune_audit_prefix`` for why the
    boundary is applied on ``sequence``.
    """
    last_expired = (
        AuditEvent.objects.filter(occurred_at__lt=cutoff)
        .order_by("-sequence")
        .first()
    )
    if not last_expired:
        return None, AuditEvent.objects.none()
    return last_expired, AuditEvent.objects.filter(
        sequence__lte=last_expired.sequence
    )


def retention_preview(now=None):
    cutoffs = retention_cutoffs(now)
    expired_entries = _expired_entries(cutoffs["hours"])
    entry_ids = expired_entries.values("pk")
    return {
        "hours_cutoff": cutoffs["hours"],
        "audit_cutoff": cutoffs["audit"],
        "entries": expired_entries.count(),
        "revisions": TimeEntryRevision.objects.filter(entry_id__in=entry_ids).count(),
        "observations": AttendanceObservation.objects.filter(
            entry_id__in=entry_ids
        ).count(),
        "participants": AttendanceRoundParticipant.objects.filter(
            entry_id__in=entry_ids
        ).count(),
        "credit_entries": CreditEntry.objects.filter(
            created_at__lt=cutoffs["hours"]
        ).count(),
        "payout_batches": _expired_batches(cutoffs["hours"]).count(),
        "audit_events": _expired_audit_prefix(cutoffs["audit"])[1].count(),
    }


def _expired_entries(cutoff):
    """Registrations whose term has passed, together with their whole history.

    Revisions and attendance observations are append-only. Since S-4 the
    database itself only lets one go once its own timestamp is a year old;
    ``ended_at`` can be edited and therefore proves nothing. A registration
    that was corrected or checked recently stays until that history has
    expired too, so the job never asks the database for a delete it refuses.
    """
    young_revisions = TimeEntryRevision.objects.filter(created_at__gte=cutoff).values("entry_id")
    young_observations = AttendanceObservation.objects.filter(checked_at__gte=cutoff).values("entry_id")
    return (
        TimeEntry.objects.filter(ended_at__isnull=False, ended_at__lt=cutoff)
        .exclude(pk__in=young_revisions)
        .exclude(pk__in=young_observations)
    )


def _expired_batches(cutoff):
    """Payout rounds past their term whose ledger postings have all expired.

    A posting is append-only and only goes once it is a year old (S-4). A
    round with a younger posting, such as a late reversal, waits for it.
    """
    young = CreditEntry.objects.filter(
        created_at__gte=cutoff, batch_line__isnull=False
    ).values("batch_line__batch_id")
    return CreditPayoutBatch.objects.filter(created_at__lt=cutoff).exclude(pk__in=young)


def _allow_retention_deletes():
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute(
                "SET LOCAL feestbouwers.retention_cleanup = 'on'"
            )


def _prune_audit_prefix(cutoff):
    """Remove a contiguous prefix of the audit chain.

    The retention boundary is a moment in time, but the deletion is made on
    ``sequence``: only the chain position is strictly monotonic. Were the two
    orders ever to disagree -- a clock stepping backwards, or two events
    sharing a microsecond -- deleting on ``occurred_at`` would punch a hole in
    the middle of the chain instead of taking a prefix off the front. The first
    surviving event would then carry a ``previous_hash`` that matches nothing,
    and ``verify_audit`` would fail permanently with no way back.

    Taking the prefix can therefore remove an event whose own timestamp has not
    quite expired yet. That window is microseconds wide, and a verifiable chain
    is worth more than an exact per-event boundary.
    """
    # Anchor on the highest chain sequence in the pruned prefix so the first
    # surviving event keeps a verifiable predecessor hash and the sequence stays
    # monotonic even once every stored event has been removed.
    if connection.vendor == "postgresql":
        # FB-003: op PostgreSQL alleen via de SECURITY DEFINER-functie uit
        # migratie 0050. Die snoeit dezelfde prefix en verzet het anker in één
        # handeling, maar weigert alles wat jonger is dan een jaar. De rol van
        # de applicatie heeft zelf geen DELETE op de audittabel, en de oude
        # sessievlag werkt voor die tabel niet meer.
        with connection.cursor() as cursor:
            cursor.execute("SELECT uren_prune_audit_prefix(%s)", [cutoff])
            return int(cursor.fetchone()[0])
    last_expired, expired = _expired_audit_prefix(cutoff)
    if not last_expired:
        return 0

    count = expired.count()
    anchor, _ = AuditChainAnchor.objects.select_for_update().get_or_create(pk=1)
    anchor.previous_hash = last_expired.event_hash
    anchor.pruned_count += count
    anchor.pruned_through_at = last_expired.occurred_at
    anchor.last_sequence = last_expired.sequence
    anchor.save(
        update_fields=(
            "previous_hash",
            "pruned_count",
            "pruned_through_at",
            "last_sequence",
            "updated_at",
        )
    )
    expired._raw_delete(expired.db)
    return count


@serialised
def enforce_retention(now=None):
    """Apply configured privacy retention while preserving audit verification."""

    now = now or timezone.now()
    cutoffs = retention_cutoffs(now)
    counts = {
        "entries": 0,
        "revisions": 0,
        "observations": 0,
        "participants": 0,
        "rounds": 0,
        "proofs": 0,
        "credit_entries": 0,
        "payout_batches": 0,
        "audit_events": 0,
    }

    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(%s)",
                    [RETENTION_AUDIT_LOCK],
                )
        _allow_retention_deletes()

        expired_entries = _expired_entries(cutoffs["hours"]).select_for_update()
        entry_ids = list(expired_entries.values_list("pk", flat=True))
        if entry_ids:
            from .accounting import retain_financial_inputs
            retain_financial_inputs(list(expired_entries.select_related("volunteer")))
            proof_ids = {
                value
                for pair in expired_entries.values_list(
                    "start_proof_id",
                    "end_proof_id",
                )
                for value in pair
                if value
            }
            round_ids = set(
                AttendanceRoundParticipant.objects.filter(
                    entry_id__in=entry_ids
                ).values_list("round_id", flat=True)
            )
            round_ids.update(
                AttendanceObservation.objects.filter(
                    entry_id__in=entry_ids
                ).values_list("round_id", flat=True)
            )

            revisions = TimeEntryRevision.objects.filter(entry_id__in=entry_ids)
            counts["revisions"] = revisions.count()
            revisions._raw_delete(revisions.db)

            observations = AttendanceObservation.objects.filter(
                entry_id__in=entry_ids
            )
            counts["observations"] = observations.count()
            observations._raw_delete(observations.db)

            participants = AttendanceRoundParticipant.objects.filter(
                entry_id__in=entry_ids
            )
            counts["participants"], _ = participants.delete()

            counts["entries"] = len(entry_ids)
            expired_entries.delete()

            if proof_ids:
                counts["proofs"], _ = AttendanceProof.objects.filter(
                    pk__in=proof_ids
                ).delete()

            if round_ids:
                empty_rounds = AttendanceRound.objects.filter(
                    pk__in=round_ids,
                ).filter(
                    Q(completed_at__lt=cutoffs["hours"])
                    | Q(cancelled_at__lt=cutoffs["hours"])
                    | Q(
                        completed_at__isnull=True,
                        cancelled_at__isnull=True,
                        started_at__lt=cutoffs["hours"],
                    ),
                )
                empty_rounds = empty_rounds.filter(
                    participants__isnull=True,
                    observations__isnull=True,
                )
                counts["rounds"], _ = empty_rounds.delete()

        referenced_start_proofs = TimeEntry.objects.exclude(
            start_proof_id__isnull=True
        ).values("start_proof_id")
        referenced_end_proofs = TimeEntry.objects.exclude(
            end_proof_id__isnull=True
        ).values("end_proof_id")
        orphaned_proofs = AttendanceProof.objects.filter(
            created_at__lt=cutoffs["hours"]
        ).exclude(pk__in=referenced_start_proofs).exclude(
            pk__in=referenced_end_proofs
        )
        orphaned_count, _ = orphaned_proofs.delete()
        counts["proofs"] += orphaned_count

        # Grootboekregels volgen dezelfde termijn als de uren waar ze uit
        # voortkomen. Ze horen bij de financiële administratie en niet bij de
        # auditketen, dus ze gaan gewoon weg in plaats van in een prefix.
        expired_credit_entries = CreditEntry.objects.filter(
            created_at__lt=cutoffs["hours"]
        )
        from .accounting import compact_ledger
        counts["credit_entries"] = compact_ledger(expired_credit_entries)

        # Een uitbetaalronde bewaart naam en rekeningnummer als momentopname.
        # Die horen niet langer te blijven staan dan de uren waar ze uit
        # voortkomen. De grootboekregels die er nog naar wijzen gaan mee, ook
        # als ze zelf jonger zijn: zonder de ronde zeggen ze niets meer.
        expired_batches = _expired_batches(cutoffs["hours"])
        batch_ids = list(expired_batches.values_list("pk", flat=True))
        if batch_ids:
            trailing = CreditEntry.objects.filter(batch_line__batch_id__in=batch_ids)
            removed = compact_ledger(trailing)
            counts["credit_entries"] += removed
            counts["payout_batches"], _ = expired_batches.delete()

        counts["audit_events"] = _prune_audit_prefix(cutoffs["audit"])

        if any(counts.values()):
            record_event(
                "privacy.retention_enforced",
                details={
                    **counts,
                    "hours_cutoff": cutoffs["hours"].isoformat(),
                    "audit_cutoff": cutoffs["audit"].isoformat(),
                },
            )

    return counts
