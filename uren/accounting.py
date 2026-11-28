"""Historical valuation and financial-only retention inputs.

Terms are pinned when a period is paid, closed or compacted. Subsequent
corrections of a closed period produce signed difference entries. Retention
keeps aggregate minutes per policy interval, never copies names, notes, device
proofs or individual clock timestamps into the financial archive.
"""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.utils import timezone

from .locking import serialised
from .models import (
    CreditCondition, CreditEntry, CreditRule, CreditType, FinancialPeriod,
    FinancialPolicyVersion, FinancialPolicyCreditType, SpecialDay,
)


TYPE_FIELDS = ("id", "key", "name", "unit", "unit_singular", "unit_plural", "decimals", "combine", "payable", "visible_on_page", "active", "sort_order", "annual_max")
RULE_FIELDS = ("id", "name", "credit_type_id", "payout_kind", "amount", "max_amount", "hours_scope", "hours_special_day_id", "condition_operator", "repeat_per_threshold", "consumes_hours", "rounding", "order", "notify_on_award", "valid_from", "valid_through", "active", "min_hours_per_day", "audience")
DAY_FIELDS = ("id", "key", "name", "starts_at", "ends_at", "weekdays", "repeat_from", "repeat_until", "daily_starts", "daily_ends")
# Velden die pas in 2.0 bij de waardering kwamen. Een oudere momentopname heeft
# ze niet; dan gelden de standaardwaarden (geen jaarmaximum, geen reeks).
_LATER_FIELDS = {"annual_max", "min_hours_per_day", "audience", "weekdays", "repeat_from",
                 "repeat_until", "daily_starts", "daily_ends"}
CONDITION_FIELDS = ("id", "kind", "special_day_id", "threshold_hours", "moment")


def _fields(obj, names):
    return {name: getattr(obj, name) for name in names}


def capture_policy(context):
    from .credits_engine import _validity_exclusions
    terms = {
        "version": 1,
        "timezone": timezone.get_current_timezone_name(),
        "types": [_fields(item, TYPE_FIELDS) for item in context.credit_types],
        "days": [_fields(item, DAY_FIELDS) for item in context.days.values()],
        "rules": [
            {**_fields(rule, RULE_FIELDS),
             "validity": [{"starts_at": item.starts_at, "ends_at": item.ends_at}
                          for item in _validity_exclusions(rule)],
             "conditions": [_fields(item, CONDITION_FIELDS) for item in rule.conditions.all()],
             "excluded": [item.pk for item in rule.excluded_special_days.all()]}
            for rules in context.rules_by_type.values() for rule in rules
        ],
    }
    encoded = json.dumps(terms, cls=DjangoJSONEncoder, sort_keys=True, separators=(",", ":"))
    policy = FinancialPolicyVersion.objects.get_or_create(
        digest=hashlib.sha256(encoded.encode()).hexdigest(),
        defaults={"terms": json.loads(encoded)},
    )[0]
    for credit_type in context.credit_types:
        FinancialPolicyCreditType.objects.get_or_create(policy=policy, credit_type_id=credit_type.pk)
    return policy


def restore_policy(policy):
    from .credits_engine import EngineContext
    from types import SimpleNamespace
    terms = policy.terms
    types = {}
    for row in terms["types"]:
        row = dict(row)
        if row.get("annual_max") is not None:
            row["annual_max"] = Decimal(row["annual_max"])
        types[row["id"]] = CreditType(**row)
    days = {}
    for row in terms["days"]:
        row = {**row,
               "starts_at": datetime.fromisoformat(row["starts_at"]),
               "ends_at": datetime.fromisoformat(row["ends_at"])}
        for name in ("repeat_from", "repeat_until"):
            if row.get(name):
                row[name] = date.fromisoformat(row[name])
        for name in ("daily_starts", "daily_ends"):
            if row.get(name):
                row[name] = dt_time.fromisoformat(row[name])
        if row.get("weekdays") is None:
            row.pop("weekdays", None)
        days[row["id"]] = SpecialDay(**row)
    rules = {pk: [] for pk in types}
    for stored in terms["rules"]:
        row = {name: stored[name] for name in RULE_FIELDS
               if name in stored or name not in _LATER_FIELDS}
        for name in ("amount", "max_amount", "min_hours_per_day"):
            if name in row:
                row[name] = Decimal(row[name]) if row[name] is not None else None
        for name in ("valid_from", "valid_through"):
            row[name] = date.fromisoformat(row[name]) if row[name] else None
        rule = CreditRule(**row)
        if "validity" in stored:
            rule._historical_validity_exclusions = [SimpleNamespace(
                starts_at=datetime.fromisoformat(item["starts_at"]),
                ends_at=datetime.fromisoformat(item["ends_at"]),
            ) for item in stored["validity"]]
        rule.credit_type = types[rule.credit_type_id]
        if rule.hours_special_day_id:
            rule.hours_special_day = days[rule.hours_special_day_id]
        conditions = []
        for condition_row in stored["conditions"]:
            condition_row = dict(condition_row)
            if condition_row["moment"]:
                condition_row["moment"] = datetime.fromisoformat(condition_row["moment"])
            if condition_row["threshold_hours"] is not None:
                condition_row["threshold_hours"] = Decimal(condition_row["threshold_hours"])
            condition = CreditCondition(**condition_row)
            condition.rule = rule
            if condition.special_day_id:
                condition.special_day = days[condition.special_day_id]
            conditions.append(condition)
        rule._prefetched_objects_cache = {
            "conditions": conditions,
            "excluded_special_days": [days[pk] for pk in stored["excluded"]],
        }
        rules[rule.credit_type_id].append(rule)
    return EngineContext(list(types.values()), rules, days)


def period_context(user, cycle):
    from .credits_engine import _EntryHours
    period = FinancialPeriod.objects.select_related("policy").filter(user=user, hours_cycle=cycle).first()
    if not period or not period.policy_id:
        return None, [], {}, None
    retained = []
    for row in period.retained_inputs.get("buckets", []):
        start = datetime.fromisoformat(row["start"]) + timedelta(microseconds=1)
        end = datetime.fromisoformat(row["end"]) - timedelta(microseconds=1)
        retained.append(_EntryHours(start, end, max(1, int((end-start).total_seconds()//60)), row["minutes"], row["minutes"]))
    return (restore_policy(period.policy), retained,
            period.retained_inputs.get("conditions", {}),
            period.credits_excluded if period.closed_at else None)


@serialised
def pin_period(user, cycle=None):
    from .credits_engine import build_context
    cycle = cycle or user.current_hours_cycle
    period = FinancialPeriod.objects.filter(user=user, hours_cycle=cycle).first()
    if period:
        return period
    # Older freezes have no recorded rule versions. Do not fabricate historical
    # terms by assigning today's tariff to them.
    legacy = cycle != user.current_hours_cycle and CreditEntry.objects.filter(
        user=user, hours_cycle=cycle, kind=CreditEntry.Kind.FROZEN,
    ).exists()
    return FinancialPeriod.objects.create(
        user=user, hours_cycle=cycle,
        policy=None if legacy else capture_policy(build_context()),
        credits_excluded=user.credits_excluded,
        closed_at=timezone.now() if legacy else None,
    )


@serialised
def close_period(user, *, now=None):
    from .credits_engine import summarise
    period = pin_period(user)
    if period.closed_at:
        return None
    summary = summarise(user, now=now, ledger=False)
    period.earned = {str(item.credit_type.pk): str(item.earned) for item in summary.results}
    period.credits_excluded = summary.user.credits_excluded
    period.closed_at = now or timezone.now()
    period.save(update_fields=("earned", "closed_at", "credits_excluded"))
    return summary


@serialised
def correct_closed_period(entry, *, actor, reason):
    from .audit import record_event
    from .credits_engine import summarise
    if entry.hours_cycle == entry.volunteer.current_hours_cycle:
        return
    period = pin_period(entry.volunteer, entry.hours_cycle)
    if not period.policy_id:
        raise ValidationError(
            "Voor deze oude periode ontbreekt een historische waardering. "
            "Leg eerst een gecontroleerde financiële reconstructie vast; "
            "de huidige tarieven worden niet op oude tegoeden toegepast."
        )
    if not period.closed_at:
        # A pre-ledger period has no frozen claim to correct.
        return
    summary = summarise(entry.volunteer, cycle=entry.hours_cycle, ledger=False, historical=True)
    for result in summary.results:
        previous = Decimal(period.earned.get(str(result.credit_type.pk), "0"))
        delta = result.earned - previous
        if delta:
            booking = CreditEntry.objects.create(
                user=entry.volunteer, credit_type_id=result.credit_type.pk,
                kind=CreditEntry.Kind.ADJUSTMENT, amount=delta,
                hours_cycle=entry.hours_cycle, created_by=actor,
                reason=f"Historische urencorrectie #{entry.pk}: {reason}",
            )
            record_event("credits.adjustment_created", actor=actor, target=booking,
                         details={"entry": entry.pk, "policy": period.policy.digest, "amount": str(delta)})
    period.earned = {str(item.credit_type.pk): str(item.earned) for item in summary.results}
    period.save(update_fields=("earned",))


@serialised
def retain_financial_inputs(entries):
    """Aggregate expired inputs at policy boundaries, without per-entry dates."""
    from .credits_engine import (
        HourPot, _EntryHours, _build_facts, _condition_met, _local_day_bounds, _narrow,
        _validity_entries, _validity_exclusions, retained_condition_key,
    )
    from .timeutils import local_day_pieces
    groups = {}
    for entry in entries:
        if entry.status == entry.Status.APPROVED:
            groups.setdefault((entry.volunteer_id, entry.hours_cycle), []).append(entry)
    for (_user_id, cycle), rows in groups.items():
        period = pin_period(rows[0].volunteer, cycle)
        if not period.policy_id:
            continue  # Legacy balances already reside in the ledger.
        context = restore_policy(period.policy)
        inputs = [_EntryHours(row.started_at, row.ended_at, row.gross_duration_minutes,
                              row.duration_minutes, row.duration_minutes) for row in rows]
        boundaries = {datetime(1, 1, 1, tzinfo=UTC), datetime(9999, 1, 1, tzinfo=UTC)}
        hits = dict(period.retained_inputs.get("conditions", {}))
        for day in context.days.values():
            # Bij een reeks is elke keer een eigen venster.
            for window_start, window_end in day.windows():
                boundaries.update((window_start, window_end))
        per_day = False
        for rules in context.rules_by_type.values():
            for rule in rules:
                per_day = per_day or rule.payout_kind == CreditRule.Payout.PER_DAY
                for window in _validity_exclusions(rule):
                    boundaries.update((window.starts_at, window.ends_at))
                facts = _build_facts(_validity_entries(inputs, rule), list(context.days.values()))
                for condition in rule.conditions.all():
                    if not condition.moment:
                        continue
                    boundaries.add(condition.moment)
                    key = retained_condition_key(condition)
                    hits[key] = hits.get(key, False) or _condition_met(condition, facts)
                    day = context.days.get(condition.special_day_id)
                    if day is None or not day.is_series:
                        continue
                    for occurrence in facts.occurrences.get(day.pk, []):
                        boundaries.add(day.moment_in_occurrence(condition.moment, occurrence.starts_at))
                        key = retained_condition_key(condition, occurrence)
                        hits[key] = hits.get(key, False) or _condition_met(
                            condition, _narrow(facts, day.pk, occurrence))
        if per_day:
            # Een regel per gewerkte dag moet ook na het samenvoegen nog weten
            # hoeveel er op elke kalenderdag gewerkt is. Daarom ook een grens
            # op elke lokale middernacht waarop gewerkt is; niet meer dan dat.
            # Alleen middernachten: een begin- of eindtijd van een registratie
            # hoort niet in het financiële archief.
            for entry in inputs:
                for _start, _end, day in local_day_pieces(entry.started_at, entry.ended_at):
                    boundaries.update(_local_day_bounds(day))
        boundaries = sorted(boundaries)
        buckets = {(row["start"], row["end"]): row["minutes"]
                   for row in period.retained_inputs.get("buckets", [])}
        for left, right in zip(boundaries, boundaries[1:], strict=False):
            minutes = sum(HourPot._minutes(entry, max(left, entry.started_at), min(right, entry.ended_at))
                          for entry in inputs if entry.started_at < right and entry.ended_at > left)
            if minutes:
                key = (left.isoformat(), right.isoformat())
                buckets[key] = buckets.get(key, 0) + minutes
        period.retained_inputs = {
            "buckets": [{"start": key[0], "end": key[1], "minutes": minutes}
                        for key, minutes in sorted(buckets.items())],
            "conditions": hits,
        }
        period.save(update_fields=("retained_inputs",))


@serialised
def compact_ledger(queryset):
    """Replace expired postings with net opening balances, never forgive debt."""
    from django.db.models import Sum
    rows = list(queryset.values("user_id", "credit_type_id", "kind", "hours_cycle").annotate(total=Sum("amount")))
    removed, _ = queryset.delete()
    for row in rows:
        if row["total"]:
            CreditEntry.objects.create(
                user_id=row["user_id"], credit_type_id=row["credit_type_id"],
                kind=row["kind"], amount=row["total"], hours_cycle=row["hours_cycle"],
                reason="Openingssaldo na financiële retentie; historische boekingen gecompacteerd.",
            )
    return removed
