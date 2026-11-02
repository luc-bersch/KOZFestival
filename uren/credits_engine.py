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

from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from django.db.models import Sum
from django.utils import timezone

from .models import (
    CreditCondition,
    CreditEntry,
    CreditRule,
    CreditType,
    SpecialDay,
    TimeEntry,
)
from .locking import serialised
from .timeutils import to_utc


MINUTES_PER_HOUR = Decimal(60)


def hours_label(minutes):
    """Uren als leesbaar getal, met een komma en zonder nullen erachter."""
    hours = (Decimal(minutes) / MINUTES_PER_HOUR).quantize(Decimal("0.01"))
    text = f"{hours:f}".rstrip("0").rstrip(".")
    return (text or "0").replace(".", ",")


@dataclass
class _EntryHours:
    """A span over one original cumulative whole-minute allocation.

Clipping changes the visible span and its counted minutes, never the original
allocation basis. Otherwise each intersecting window rounds the pause again.
"""

    started_at: object
    ended_at: object
    gross_minutes: int
    counted_minutes: int
    remaining: int
    allocation_started_at: object = None
    allocation_ended_at: object = None
    allocation_minutes: int = None

    def __post_init__(self):
        # Alle rekenwerk hieronder trekt tijdstippen van elkaar af; in UTC is
        # dat de werkelijk verstreken tijd, ook over een klokwissel (W-FB-01).
        self.started_at = to_utc(self.started_at)
        self.ended_at = to_utc(self.ended_at)
        self.allocation_started_at = to_utc(self.allocation_started_at)
        self.allocation_ended_at = to_utc(self.allocation_ended_at)
        if self.allocation_started_at is None:
            self.allocation_started_at = self.started_at
        if self.allocation_ended_at is None:
            self.allocation_ended_at = self.ended_at
        if self.allocation_minutes is None:
            self.allocation_minutes = self.counted_minutes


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
    carried: Decimal = Decimal(0)
    adjustments: Decimal = Decimal(0)
    paid: Decimal = Decimal(0)
    has_rules: bool = False

    @property
    def total_earned(self):
        """Verdiend in deze periode plus wat bij een reset is bevroren."""
        return self.credit_type.quantize(self.earned + self.carried)

    @property
    def balance(self):
        return self.credit_type.quantize(
            self.earned + self.carried + self.adjustments - self.paid
        )

    @property
    def has_history(self):
        return bool(
            self.outcomes or self.carried or self.adjustments or self.paid
        )

    @property
    def worth_showing(self):
        """Zegt deze soort de lezer iets?

        Een soort zonder regel kan nooit verdiend worden; die tonen zou een rij
        nullen opleveren waar niets aan te doen valt.
        """
        return bool(self.has_rules or self.has_history or self.balance)

    @property
    def earned_label(self):
        return self.credit_type.format_amount(self.earned)

    @property
    def total_earned_label(self):
        return self.credit_type.format_amount(self.total_earned)

    @property
    def carried_label(self):
        return self.credit_type.format_amount(self.carried)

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
    start = max(entry.started_at, day.starts_at)
    end = min(entry.ended_at, day.ends_at)
    if end <= start:
        return 0
    return HourPot._minutes(entry, start, end)


class HourPot:
    """De uren van één urenperiode, per tegoedsoort apart bijgehouden.

    De pot maakt een eigen kopie van de registraties. Twee tegoedsoorten die
    dezelfde uren gebruiken mogen elkaar niet leegeten, en bij "hoogste regel
    wint" krijgt iedere regel een verse pot.
    """

    def __init__(self, entries):
        self.entries = [replace(entry, remaining=entry.counted_minutes) for entry in entries]
        self.spans = [[(entry.started_at, entry.ended_at)] for entry in self.entries]

    @staticmethod
    def _subtract(spans, start, end):
        result = []
        for left, right in spans:
            if end <= left or start >= right:
                result.append((left, right))
            else:
                if left < start:
                    result.append((left, start))
                if end < right:
                    result.append((end, right))
        return result

    def _eligible(self, index, day, excluded):
        spans = self.spans[index]
        if day:
            spans = [(max(a, day.starts_at), min(b, day.ends_at))
                     for a, b in spans if a < day.ends_at and b > day.starts_at]
        for window in excluded:
            spans = self._subtract(spans, window.starts_at, window.ends_at)
        return spans

    @staticmethod
    def _microseconds(delta):
        return ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds)

    @classmethod
    def _cumulative(cls, entry, moment):
        duration = cls._microseconds(entry.allocation_ended_at - entry.allocation_started_at)
        elapsed = cls._microseconds(moment - entry.allocation_started_at)
        return entry.allocation_minutes * elapsed // duration

    @classmethod
    def _minutes(cls, entry, start, end):
        return cls._cumulative(entry, end) - cls._cumulative(entry, start)

    def available(self, day=None, excluded=()):
        return sum(
            self._minutes(entry, start, end)
            for index, entry in enumerate(self.entries)
            for start, end in self._eligible(index, day, excluded)
        )

    def consume(self, minutes, day=None, excluded=()):
        """Haal hoogstens ``minutes`` minuten uit de pot en geef terug hoeveel."""
        taken = 0
        for index, entry in enumerate(self.entries):
            for start, end in self._eligible(index, day, excluded):
                if taken >= minutes:
                    return taken
                available = self._minutes(entry, start, end)
                share = min(available, minutes - taken)
                if share <= 0:
                    continue
                if share < available:
                    # End at the first microsecond whose cumulative allocation
                    # reaches this whole-minute threshold.
                    base = self._cumulative(entry, start)
                    micros = self._microseconds(entry.allocation_ended_at - entry.allocation_started_at)
                    target = (micros * (base + share) + entry.allocation_minutes - 1) // entry.allocation_minutes
                    end = entry.allocation_started_at + timedelta(microseconds=target)
                self.spans[index] = self._subtract(self.spans[index], start, end)
                taken += share
        return taken


@dataclass
class _WorkFacts:
    """Wat iemand écht gewerkt heeft. Verbruik raakt deze cijfers niet."""

    approved_minutes: int
    day_minutes: dict
    day_first_start: dict
    day_last_end: dict
    retained_conditions: dict = field(default_factory=dict)


def _collect_entries(user, cycle):
    entries = list(
        TimeEntry.objects.filter(
            volunteer=user,
            hours_cycle=cycle,
            status=TimeEntry.Status.APPROVED,
            ended_at__isnull=False,
            practice=False,
        ).only("started_at", "ended_at", "break_minutes", "stored_duration_minutes").order_by("started_at", "pk")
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
    if facts.retained_conditions.get(str(condition.pk)):
        return True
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
    if facts.approved_minutes <= 0:
        return None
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
        # Verbruikt wordt wat de regel meetelde, niet wat er is uitbetaald.
        # Rondt een regel naar beneden af of raakt hij zijn plafond, dan zijn
        # die uren toch aan deze regel opgegaan; ze doorschuiven naar de regel
        # eronder zou hetzelfde uur twee keer laten uitbetalen.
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


@dataclass
class EngineContext:
    """Wat voor iedereen hetzelfde is: soorten, regels en speciale dagen.

    Eén keer opbouwen en hergebruiken scheelt drie queries per vrijwilliger.
    Dat telt op zodra een scherm het hele bestand doorrekent — het saldo-
    overzicht en de uitbetaalronde doen precies dat.
    """

    credit_types: list
    rules_by_type: dict
    days: dict
    # None means the full type universe; a supplied list is an explicit filter.
    selected_type_ids: frozenset | None = None


def build_context(*, now=None, credit_types=None):
    now = now or timezone.now()
    filtered = credit_types is not None
    if credit_types is None:
        # Inactive types can still have outstanding historical claims.
        credit_types = list(CreditType.objects.all())
    rules_by_type = {credit_type.pk: [] for credit_type in credit_types}
    rules = (
        CreditRule.objects.filter(credit_type__in=credit_types, credit_type__active=True, active=True)
        .select_related("credit_type", "hours_special_day")
        .prefetch_related("conditions__special_day", "excluded_special_days")
        .order_by("order", "id")
    )
    # Alle actieve speciale dagen, ook die geen enkele regel gebruikt: de
    # placeholder %UREN_OP_<dag> hoort te werken zodra de dag bestaat.
    days = {day.pk: day for day in SpecialDay.objects.filter(active=True)}
    for rule in rules:
        rules_by_type[rule.credit_type_id].append(rule)
        if rule.hours_special_day_id:
            days[rule.hours_special_day_id] = rule.hours_special_day
        for excluded in rule.excluded_special_days.all():
            days[excluded.pk] = excluded
        for condition in rule.conditions.all():
            if condition.special_day_id:
                days[condition.special_day_id] = condition.special_day
    return EngineContext(
        credit_types=credit_types,
        rules_by_type=rules_by_type,
        days=days,
        selected_type_ids=frozenset(item.pk for item in credit_types) if filtered else None,
    )


@serialised
def summarise(user, *, now=None, credit_types=None, context=None, with_pending=True,
              cycle=None, ledger=True, historical=False):
    """Alle tegoeden van deze vrijwilliger in de huidige urenperiode."""
    now = now or timezone.now()
    from .models import User
    user = User.objects.get(pk=user.pk)
    cycle = cycle or user.current_hours_cycle
    entries = _collect_entries(user, cycle)

    from .accounting import period_context
    stored_context, retained, retained_conditions, historical_exclusion = period_context(user, cycle)
    entries.extend(retained)
    entries.sort(key=lambda entry: (entry.started_at, entry.ended_at))

    if context is None:
        context = build_context(now=now, credit_types=credit_types)
    if stored_context is not None:
        # Terms determine historical earning, not which ledger accounts exist.
        # A type added after pinning may carry corrections or payouts even
        # though no rule for that type belongs to this historical period.
        current_types = {item.pk: item for item in context.credit_types}
        selection = context.selected_type_ids
        if credit_types is not None:
            selection = frozenset(item.pk for item in credit_types)
        if selection is None:
            # Reused unfiltered contexts may predate an added ledger type.
            # Refresh the account universe, but never add its new live rules to
            # a pinned period's earning calculation.
            current_types.update({item.pk: item for item in CreditType.objects.exclude(pk__in=current_types)})
        snapshot_types = {item.pk: item for item in stored_context.credit_types}
        combined_types = {**current_types, **snapshot_types}
        selected = set(combined_types) if selection is None else selection
        context = EngineContext(
            [item for pk, item in combined_types.items() if pk in selected],
            {pk: stored_context.rules_by_type.get(pk, []) for pk in selected},
            stored_context.days,
            selected_type_ids=selection,
        )
    credit_types = context.credit_types
    rules_by_type = context.rules_by_type
    days = context.days

    facts = _build_facts(entries, list(days.values()))
    facts.retained_conditions = retained_conditions
    excluded_from_credits = (
        historical_exclusion if historical and historical_exclusion is not None
        else user.credits_excluded
    )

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
                    scoped = _validity_entries(entries, rule)
                    rule_facts = _build_facts(scoped, list(days.values()))
                    rule_facts.retained_conditions = retained_conditions
                    outcome = _evaluate_rule(
                        rule, HourPot(scoped), rule_facts, credit_type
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
                    scoped = _validity_entries(entries, rule)
                    rule_facts = _build_facts(scoped, list(days.values()))
                    rule_facts.retained_conditions = retained_conditions
                    # A validity window is an additional exclusion from the
                    # shared pot; consuming still applies to the same intervals.
                    original_exclusions = list(rule.excluded_special_days.all())
                    exclusions = original_exclusions + _validity_exclusions(rule)
                    rule._prefetched_objects_cache["excluded_special_days"] = exclusions
                    outcome = _evaluate_rule(rule, pot, rule_facts, credit_type)
                    if not outcome:
                        rule._prefetched_objects_cache["excluded_special_days"] = original_exclusions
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
                    rule._prefetched_objects_cache["excluded_special_days"] = original_exclusions
        exists, reached, to_go = _milestone_state(type_rules, facts)
        results.append(
            CreditResult(
                credit_type=credit_type,
                earned=credit_type.quantize(earned),
                outcomes=outcomes,
                milestone_rules_exist=exists,
                milestone_reached=reached,
                minutes_to_go=to_go,
                has_rules=bool(type_rules),
            )
        )

    if ledger:
        _apply_ledger(user, results)

    pending_minutes = 0
    if with_pending:
        pending_minutes = (
            TimeEntry.objects.filter(
                volunteer=user,
                hours_cycle=cycle,
                status=TimeEntry.Status.PENDING,
                ended_at__isnull=False,
                practice=False,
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


def _apply_ledger(user, results):
    """Bevriezingen, correcties en uitkeringen bij de berekende bedragen leggen."""
    totals = {}
    rows = (
        CreditEntry.objects.filter(
            user=user,
            credit_type__in=[result.credit_type for result in results],
        )
        .values("credit_type_id", "kind")
        .annotate(total=Sum("amount"))
    )
    for row in rows:
        totals.setdefault(row["credit_type_id"], {})[row["kind"]] = row["total"]
    for result in results:
        per_kind = totals.get(result.credit_type.pk, {})
        result.carried = per_kind.get(CreditEntry.Kind.FROZEN) or Decimal(0)
        result.adjustments = per_kind.get(CreditEntry.Kind.ADJUSTMENT) or Decimal(0)
        # Uitkeringen staan negatief in het grootboek; als kolom hoort er een
        # positief getal te staan.
        result.paid = -(per_kind.get(CreditEntry.Kind.PAYOUT) or Decimal(0))


@serialised
def freeze_for(user, *, actor=None, now=None):
    """Zet het verdiende tegoed van de aflopende urenperiode vast.

    Moet worden aangeroepen vóórdat ``current_hours_cycle`` omhoog gaat, en in
    dezelfde transactie. Daarna rekent de motor over een lege periode; zonder
    deze regels zou een openstaand tegoed bij het op nul zetten van de teller
    verdwijnen.

    Correcties en uitkeringen staan al in het grootboek en blijven daar; alleen
    het berekende deel wordt vastgelegd.
    """
    from .accounting import close_period
    summary = close_period(user, now=now)
    if summary is None:
        return []
    frozen = []
    for result in summary.results:
        if result.earned <= 0:
            continue
        frozen.append(
            CreditEntry(
                user=user,
                credit_type=result.credit_type,
                kind=CreditEntry.Kind.FROZEN,
                amount=result.earned,
                hours_cycle=user.current_hours_cycle,
                reason="Vastgelegd bij het op nul zetten van de urenteller.",
                created_by=actor,
            )
        )
    for entry in frozen:
        entry.save()
    return frozen


def _validity_exclusions(rule):
    if hasattr(rule, "_historical_validity_exclusions"):
        return rule._historical_validity_exclusions
    from datetime import UTC
    from types import SimpleNamespace
    result = []
    # Grenzen in UTC: twee lokale grenzen met hetzelfde tzinfo-object zouden
    # anders op wandkloktijd van elkaar worden afgetrokken (W-FB-01).
    if rule.valid_from:
        result.append(SimpleNamespace(
            starts_at=datetime(1, 1, 1, tzinfo=UTC),
            ends_at=to_utc(timezone.make_aware(datetime.combine(rule.valid_from, time.min))),
        ))
    if rule.valid_through:
        result.append(SimpleNamespace(
            starts_at=to_utc(timezone.make_aware(datetime.combine(rule.valid_through + timedelta(days=1), time.min))),
            ends_at=datetime(9999, 1, 1, tzinfo=UTC),
        ))
    return result


def _validity_entries(entries, rule):
    result = []
    for entry in entries:
        spans = [(entry.started_at, entry.ended_at)]
        for window in _validity_exclusions(rule):
            spans = HourPot._subtract(spans, window.starts_at, window.ends_at)
        for start, end in spans:
            minutes = HourPot._minutes(entry, start, end)
            if minutes:
                result.append(replace(entry, started_at=start, ended_at=end,
                    gross_minutes=max(1, HourPot._microseconds(end-start)//60_000_000),
                    counted_minutes=minutes, remaining=minutes))
    return result


def dashboard_special_days(user, summary, *, now=None, limit=4):
    """Speciale dagen die een vrijwilliger op zijn dashboard hoort te zien.

    Bij een dag die geweest is telt of er iets is verdiend; bij een dag die nog
    komt telt wat er te verdienen valt. Beide komen uit dezelfde berekening als
    de tegoedenpagina, zodat de twee schermen elkaar niet tegenspreken.
    """
    now = now or timezone.now()
    horizon = now - timedelta(days=14)
    days = list(
        SpecialDay.objects.filter(
            active=True,
            show_on_dashboard=True,
            ends_at__gte=horizon,
        ).order_by("starts_at")[:limit]
    )
    if not days:
        return []
    day_ids = {day.pk for day in days}
    rules_by_day = {day.pk: [] for day in days}
    for rule in (
        CreditRule.objects.filter(active=True)
        .select_related("credit_type", "hours_special_day")
        .prefetch_related("conditions")
    ):
        linked = set()
        if rule.hours_special_day_id in day_ids:
            linked.add(rule.hours_special_day_id)
        for condition in rule.conditions.all():
            if condition.special_day_id in day_ids:
                linked.add(condition.special_day_id)
        for day_id in linked:
            rules_by_day[day_id].append(rule)

    awarded_rules = {
        outcome.rule.pk
        for result in summary.results
        for outcome in result.outcomes
    }
    rows = []
    for day in days:
        rules = rules_by_day[day.pk]
        rows.append(
            {
                "day": day,
                "rules": rules,
                "minutes": summary.day_minutes.get(day.key, 0),
                "hours_label": hours_label(summary.day_minutes.get(day.key, 0)),
                "earned": [
                    rule for rule in rules if rule.pk in awarded_rules
                ],
                "finished": day.ends_at <= now,
            }
        )
    return rows


@serialised
def notify_new_awards(user, *, push=True, now=None):
    """Meld regels die deze urenperiode voor het eerst zijn gehaald.

    Alleen regels waarvoor een beheerder dat heeft aangezet, en per regel
    hoogstens één keer per urenperiode. Zonder die grens zou elke goedkeuring
    dezelfde mijlpaal opnieuw melden.
    """
    from .models import CreditAwardNotice, Notification
    from .push import notify

    summary = summarise(user, now=now)
    user = summary.user
    already = set(
        CreditAwardNotice.objects.filter(
            user=user, hours_cycle=user.current_hours_cycle
        ).values_list("rule_identity", flat=True)
    )
    live_rule_ids = set(CreditRule.objects.filter(pk__in=[
        outcome.rule.pk for result in summary.results for outcome in result.outcomes
    ]).values_list("pk", flat=True))
    sent = []
    for result in summary.results:
        for outcome in result.outcomes:
            rule = outcome.rule
            if not rule.notify_on_award or rule.pk in already:
                continue
            created = CreditAwardNotice.objects.get_or_create(
                user=user,
                rule_identity=rule.pk,
                hours_cycle=user.current_hours_cycle,
                defaults={"rule_id": rule.pk if rule.pk in live_rule_ids else None},
            )[1]
            if not created:
                continue
            notify(
                user,
                kind=Notification.Kind.CREDIT_AWARDED,
                title="Je hebt een tegoed verdiend",
                body=(
                    f"{rule.name}: "
                    f"{result.credit_type.format_amount(outcome.amount)}."
                ),
                url="/tegoeden/",
                push=push,
            )
            sent.append(rule)
    return sent
