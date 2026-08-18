"""Berekening van tegoeden uit goedgekeurde uren.

Eén plek waar wordt uitgerekend wat iemand verdiend heeft, zodat de
tegoedenpagina, het beheerscherm, de export en de tests gegarandeerd hetzelfde
getal zien. De functie heeft geen bijwerkingen: alles wat níét uit de regels
volgt — handmatige correcties, uitkeringen, bevriezen bij een urenreset —
komt uit het grootboek en wordt hier bewust buiten gehouden.

Twee afspraken die de rest verklaren:

*Voorwaarden kijken naar de werkelijkheid.* "Minimaal vijftien uur gehaald"
blijft waar, ook als een dagvergoeding acht van die uren al heeft verbruikt.
Verbruik gaat over uitbetalen, niet over wat iemand gewerkt heeft.

*Verbruik geldt per tegoedsoort.* Uren die voor geld zijn opgegaan leveren nog
gewoon munten op. Moet dat niet, dan zet een regel de speciale dag op zijn
uitsluitlijst.
"""

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from django.db.models import Sum
from django.utils import timezone

from .models import (
    CreditCondition,
    CreditRule,
    CreditType,
    SpecialDay,
    TimeEntry,
)


MINUTES_PER_HOUR = Decimal(60)


def hours_label(minutes):
    """Uren als leesbaar getal, met een komma en zonder nullen erachter."""
    hours = (Decimal(minutes) / MINUTES_PER_HOUR).quantize(Decimal("0.01"))
    text = f"{hours:f}".rstrip("0").rstrip(".")
    return (text or "0").replace(".", ",")


@dataclass
class _EntryHours:
    """Eén goedgekeurde registratie, met wat er nog van over is."""

    started_at: object
    ended_at: object
    gross_minutes: int
    counted_minutes: int
    remaining: int


@dataclass
class RuleOutcome:
    rule: object
    amount: Decimal
    minutes_used: int
    explanation: str


@dataclass
class CreditResult:
    """Wat één tegoedsoort voor één vrijwilliger oplevert.

    ``earned`` volgt uit de regels. ``adjustments`` en ``paid`` komen uit het
    grootboek en staan hier al in de vorm waarin de pagina, de export en de
    placeholders ze verwachten; zolang er nog geen grootboek is, zijn ze nul.
    """

    credit_type: object
    earned: Decimal
    outcomes: list = field(default_factory=list)
    milestone_rules_exist: bool = False
    milestone_reached: bool = False
    minutes_to_go: int = None
    adjustments: Decimal = Decimal(0)
    paid: Decimal = Decimal(0)

    @property
    def balance(self):
        return self.credit_type.quantize(self.earned + self.adjustments - self.paid)

    @property
    def earned_label(self):
        return self.credit_type.format_amount(self.earned)

    @property
    def adjustments_label(self):
        return self.credit_type.format_amount(self.adjustments)

    @property
    def paid_label(self):
        return self.credit_type.format_amount(self.paid)

    @property
    def balance_label(self):
        return self.credit_type.format_amount(self.balance)

    @property
    def hours_to_go_label(self):
        if not self.minutes_to_go:
            return ""
        return f"{hours_label(self.minutes_to_go)} uur"


@dataclass
class CreditSummary:
    user: object
    approved_minutes: int
    pending_minutes: int
    day_minutes: dict
    results: list

    def result_for(self, key):
        for result in self.results:
            if result.credit_type.key == key:
                return result
        return None


def _day_minutes(entry, day):
    """Hoeveel van de meetellende minuten van deze registratie binnen het venster vallen.

    De pauze wordt naar rato afgetrokken. Zou je de ruwe overlap gebruiken, dan
    kan de som van de dagdelen groter worden dan de duur die daadwerkelijk
    meetelt, en dan betaalt een dagregel meer uren uit dan er gewerkt zijn.
    """
    overlap = day.overlap_minutes(entry.started_at, entry.ended_at)
    if overlap <= 0 or entry.gross_minutes <= 0:
        return 0
    if overlap >= entry.gross_minutes:
        return entry.counted_minutes
    return int(entry.counted_minutes * overlap // entry.gross_minutes)


class HourPot:
    """De uren van één urenperiode, per tegoedsoort apart bijgehouden.

    De pot maakt een eigen kopie van de registraties. Twee tegoedsoorten die
    dezelfde uren gebruiken mogen elkaar niet leegeten, en bij "hoogste regel
    wint" krijgt iedere regel een verse pot.
    """

    def __init__(self, entries):
        self.entries = [
            _EntryHours(
                started_at=entry.started_at,
                ended_at=entry.ended_at,
                gross_minutes=entry.gross_minutes,
                counted_minutes=entry.counted_minutes,
                remaining=entry.counted_minutes,
            )
            for entry in entries
        ]

    def _entry_available(self, entry, day, excluded):
        base = entry.remaining
        if day is not None:
            base = min(base, _day_minutes(entry, day))
        for excluded_day in excluded:
            base -= _day_minutes(entry, excluded_day)
        return max(0, base)

    def available(self, day=None, excluded=()):
        return sum(
            self._entry_available(entry, day, excluded) for entry in self.entries
        )

    def consume(self, minutes, day=None, excluded=()):
        """Haal hoogstens ``minutes`` minuten uit de pot en geef terug hoeveel."""
        taken = 0
        for entry in self.entries:
            if taken >= minutes:
                break
            share = min(
                self._entry_available(entry, day, excluded), minutes - taken
            )
            if share <= 0:
                continue
            entry.remaining -= share
            taken += share
        return taken


@dataclass
class _WorkFacts:
    """Wat iemand écht gewerkt heeft. Verbruik raakt deze cijfers niet."""

    approved_minutes: int
    day_minutes: dict
    day_first_start: dict
    day_last_end: dict


def _collect_entries(user, cycle):
    entries = list(
        TimeEntry.objects.filter(
            volunteer=user,
            hours_cycle=cycle,
            status=TimeEntry.Status.APPROVED,
            ended_at__isnull=False,
        ).only("started_at", "ended_at", "break_minutes", "stored_duration_minutes")
    )
    collected = []
    for entry in entries:
        gross = entry.gross_duration_minutes
        counted = entry.stored_duration_minutes or entry.duration_minutes
        if counted <= 0:
            continue
        collected.append(
            _EntryHours(
                started_at=entry.started_at,
                ended_at=entry.ended_at,
                gross_minutes=gross,
                counted_minutes=counted,
                remaining=counted,
            )
        )
    return collected


def _build_facts(entries, days):
    day_minutes = {}
    day_first_start = {}
    day_last_end = {}
    for day in days:
        minutes = 0
        first_start = None
        last_end = None
        for entry in entries:
            share = _day_minutes(entry, day)
            if share <= 0:
                continue
            minutes += share
            if first_start is None or entry.started_at < first_start:
                first_start = entry.started_at
            if last_end is None or entry.ended_at > last_end:
                last_end = entry.ended_at
        day_minutes[day.pk] = minutes
        day_first_start[day.pk] = first_start
        day_last_end[day.pk] = last_end
    return _WorkFacts(
        approved_minutes=sum(entry.counted_minutes for entry in entries),
        day_minutes=day_minutes,
        day_first_start=day_first_start,
        day_last_end=day_last_end,
    )


def _condition_minutes(condition, facts):
    if condition.kind == CreditCondition.Kind.MIN_HOURS_TOTAL:
        return facts.approved_minutes
    return facts.day_minutes.get(condition.special_day_id, 0)


def _condition_met(condition, facts):
    if condition.kind in CreditCondition.HOUR_KINDS:
        threshold = Decimal(condition.threshold_hours) * MINUTES_PER_HOUR
        return Decimal(_condition_minutes(condition, facts)) >= threshold
    if condition.kind == CreditCondition.Kind.CLOCK_IN_BEFORE:
        start = facts.day_first_start.get(condition.special_day_id)
        return start is not None and start <= condition.moment
    end = facts.day_last_end.get(condition.special_day_id)
    return end is not None and end >= condition.moment


def _rounded_hours(minutes, rounding):
    hours = Decimal(minutes) / MINUTES_PER_HOUR
    if rounding == CreditRule.Rounding.DOWN:
        return hours.to_integral_value(rounding=ROUND_FLOOR)
    if rounding == CreditRule.Rounding.UP:
        return hours.to_integral_value(rounding=ROUND_CEILING)
    return hours


def _scope_label(rule):
    if rule.hours_scope == CreditRule.HoursScope.DAY and rule.hours_special_day:
        return f" op {rule.hours_special_day.name}"
    return ""


def _evaluate_rule(rule, pot, facts, credit_type):
    """Wat levert deze regel op? ``None`` als hij niets uitkeert."""
    conditions = list(rule.conditions.all())
    if conditions:
        met = [_condition_met(condition, facts) for condition in conditions]
        satisfied = (
            all(met)
            if rule.condition_operator == CreditRule.Operator.ALL
            else any(met)
        )
        if not satisfied:
            return None

    day = rule.hours_special_day if rule.hours_scope == CreditRule.HoursScope.DAY else None
    excluded = list(rule.excluded_special_days.all())
    available = pot.available(day, excluded)

    if rule.payout_kind == CreditRule.Payout.PER_HOUR:
        hours = _rounded_hours(available, rule.rounding)
        if hours <= 0:
            return None
        amount = rule.amount * hours
        minutes_used = available
        explanation = (
            f"{hours_label(int(hours * MINUTES_PER_HOUR))} uur{_scope_label(rule)}"
            f" × {credit_type.format_amount(rule.amount)}"
        )
    else:
        multiplier = 1
        minutes_used = available
        if rule.repeat_per_threshold:
            condition = rule.threshold_condition
            if condition is None:
                return None
            threshold_minutes = int(
                Decimal(condition.threshold_hours) * MINUTES_PER_HOUR
            )
            actual = _condition_minutes(condition, facts)
            multiplier = actual // threshold_minutes if threshold_minutes else 0
            if multiplier < 1:
                return None
            minutes_used = min(available, multiplier * threshold_minutes)
        amount = rule.amount * multiplier
        if multiplier > 1:
            explanation = (
                f"{multiplier} × {credit_type.format_amount(rule.amount)}"
                f"{_scope_label(rule)}"
            )
        else:
            explanation = f"vast bedrag{_scope_label(rule)}"

    if rule.max_amount is not None and amount > rule.max_amount:
        amount = rule.max_amount
        explanation += f", afgetopt op {credit_type.format_amount(rule.max_amount)}"
    amount = credit_type.quantize(amount)
    if amount <= 0:
        return None
    explanation = f"{rule.name}: {explanation} = {credit_type.format_amount(amount)}"
    if rule.consumes_hours:
        explanation += "; deze uren tellen niet nog een keer mee"
    return RuleOutcome(
        rule=rule,
        amount=amount,
        minutes_used=minutes_used,
        explanation=explanation,
    )


def _milestone_state(rules, facts):
    """Is er een drempel, is die gehaald, en hoeveel scheelt het nog?"""
    exists = False
    reached = False
    to_go = None
    for rule in rules:
        for condition in rule.conditions.all():
            if condition.kind not in CreditCondition.HOUR_KINDS:
                continue
            exists = True
            threshold = int(Decimal(condition.threshold_hours) * MINUTES_PER_HOUR)
            actual = _condition_minutes(condition, facts)
            if actual >= threshold:
                reached = True
                continue
            missing = threshold - actual
            if to_go is None or missing < to_go:
                to_go = missing
    return exists, reached, to_go


def summarise(user, *, now=None, credit_types=None):
    """Alle tegoeden van deze vrijwilliger in de huidige urenperiode."""
    now = now or timezone.now()
    cycle = user.current_hours_cycle
    entries = _collect_entries(user, cycle)

    if credit_types is None:
        credit_types = list(CreditType.objects.filter(active=True))
    rules_by_type = {credit_type.pk: [] for credit_type in credit_types}
    rules = (
        CreditRule.objects.filter(credit_type__in=credit_types, active=True)
        .select_related("credit_type", "hours_special_day")
        .prefetch_related("conditions__special_day", "excluded_special_days")
        .order_by("order", "id")
    )
    # Alle actieve speciale dagen, ook die geen enkele regel gebruikt: de
    # placeholder %UREN_OP_<dag> hoort te werken zodra de dag bestaat.
    days = {day.pk: day for day in SpecialDay.objects.filter(active=True)}
    for rule in rules:
        if not rule.applies_on(now):
            continue
        rules_by_type[rule.credit_type_id].append(rule)
        if rule.hours_special_day_id:
            days[rule.hours_special_day_id] = rule.hours_special_day
        for excluded in rule.excluded_special_days.all():
            days[excluded.pk] = excluded
        for condition in rule.conditions.all():
            if condition.special_day_id:
                days[condition.special_day_id] = condition.special_day

    facts = _build_facts(entries, list(days.values()))
    excluded_from_credits = getattr(user, "credits_excluded", False)

    results = []
    for credit_type in credit_types:
        type_rules = rules_by_type.get(credit_type.pk, [])
        outcomes = []
        earned = Decimal(0)
        if not excluded_from_credits:
            if credit_type.combine == CreditType.Combine.HIGHEST:
                # Alleen de hoogste regel keert uit, dus elke regel rekent op de
                # volledige pot. Verbruik heeft hier per definitie geen betekenis.
                candidates = []
                for rule in type_rules:
                    outcome = _evaluate_rule(
                        rule, HourPot(entries), facts, credit_type
                    )
                    if outcome:
                        candidates.append(outcome)
                if candidates:
                    best = max(candidates, key=lambda item: item.amount)
                    outcomes = [best]
                    earned = best.amount
            else:
                pot = HourPot(entries)
                for rule in type_rules:
                    outcome = _evaluate_rule(rule, pot, facts, credit_type)
                    if not outcome:
                        continue
                    if rule.consumes_hours:
                        day = (
                            rule.hours_special_day
                            if rule.hours_scope == CreditRule.HoursScope.DAY
                            else None
                        )
                        pot.consume(
                            outcome.minutes_used,
                            day,
                            list(rule.excluded_special_days.all()),
                        )
                    outcomes.append(outcome)
                    earned += outcome.amount
        exists, reached, to_go = _milestone_state(type_rules, facts)
        results.append(
            CreditResult(
                credit_type=credit_type,
                earned=credit_type.quantize(earned),
                outcomes=outcomes,
                milestone_rules_exist=exists,
                milestone_reached=reached,
                minutes_to_go=to_go,
            )
        )

    pending_minutes = (
        TimeEntry.objects.filter(
            volunteer=user,
            hours_cycle=cycle,
            status=TimeEntry.Status.PENDING,
            ended_at__isnull=False,
        )
        .aggregate(total=Sum("stored_duration_minutes"))
        .get("total")
        or 0
    )

    return CreditSummary(
        user=user,
        approved_minutes=facts.approved_minutes,
        pending_minutes=pending_minutes,
        day_minutes={
            day.key: facts.day_minutes.get(day.pk, 0) for day in days.values()
        },
        results=results,
    )
