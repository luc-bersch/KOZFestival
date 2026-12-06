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

from bisect import bisect_right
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
from .locking import read_consistently, serialised
from .timeutils import local_day_pieces, to_utc


MINUTES_PER_HOUR = Decimal(60)


def duration_text(minutes):
    """"28 u 04 min": voor mensen, zoals de urentotalen elders in de app.
    ``hours_label`` (met decimalen) blijft voor berekeningen in de uitleg."""
    hours, remainder = divmod(int(minutes or 0), 60)
    return f"{hours} u" if not remainder else f"{hours} u {remainder:02d} min"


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
    # Welke uren de regel meetelde, als (venster, minuten). Alleen gebruikt
    # als de regel zijn uren verbruikt; ``None`` als venster is: overal.
    consumption: list = field(default_factory=list)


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
    # De regels samen kwamen boven het jaarmaximum van de soort uit.
    annual_capped: bool = False

    @property
    def annual_cap_note(self):
        if not self.annual_capped:
            return ""
        return (
            "begrensd op jaarmaximum "
            f"{self.credit_type.format_amount(self.credit_type.annual_max)}"
        )

    @property
    def explanations(self):
        """De uitleg per regel, met de begrenzing op het jaarmaximum erachter."""
        lines = [outcome.explanation for outcome in self.outcomes]
        if self.annual_capped:
            lines.append(f"Samen {self.annual_cap_note}")
        return lines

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
        return duration_text(self.minutes_to_go)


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


class _Windows:
    """Een of meer losse vensters die zich gedragen als een speciale dag.

    Gebruikt voor één keer uit een reeks en voor een kalenderdag binnen een
    venster. Alles wat de pot met een dag doet, loopt via ``windows()``.
    """

    def __init__(self, spans, name=""):
        self.spans = [(to_utc(start), to_utc(end)) for start, end in spans if end > start]
        self.name = name

    def windows(self):
        return self.spans

    @property
    def starts_at(self):
        return self.spans[0][0] if self.spans else None

    @property
    def ends_at(self):
        return self.spans[-1][1] if self.spans else None


def _windows(day):
    """De vensters van een speciale dag, een reeks of een los tijdvak."""
    windows = getattr(day, "windows", None)
    if callable(windows):
        return windows()
    return [(to_utc(day.starts_at), to_utc(day.ends_at))]


def _overlapping(windows, start, end):
    """De vensters die [start, end) raken. ``windows`` is gesorteerd en overlapt niet."""
    if len(windows) == 1:
        window_start, window_end = windows[0]
        return windows if window_start < end and window_end > start else []
    ends = [window_end for _, window_end in windows]
    index = bisect_right(ends, start)
    found = []
    while index < len(windows) and windows[index][0] < end:
        found.append(windows[index])
        index += 1
    return found


def _day_minutes(entry, day):
    """Hoeveel van de meetellende minuten van deze registratie binnen het venster vallen.

    De pauze wordt naar rato afgetrokken. Zou je de ruwe overlap gebruiken, dan
    kan de som van de dagdelen groter worden dan de duur die daadwerkelijk
    meetelt, en dan betaalt een dagregel meer uren uit dan er gewerkt zijn.
    """
    total = 0
    for window_start, window_end in _overlapping(_windows(day), entry.started_at, entry.ended_at):
        start = max(entry.started_at, window_start)
        end = min(entry.ended_at, window_end)
        if end > start:
            total += HourPot._minutes(entry, start, end)
    return total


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
        if day is not None:
            windows = _windows(day)
            clipped = []
            for left, right in spans:
                for window_start, window_end in _overlapping(windows, left, right):
                    clipped.append((max(left, window_start), min(right, window_end)))
            spans = clipped
        for window in excluded:
            if not spans:
                break
            low = min(left for left, _ in spans)
            high = max(right for _, right in spans)
            for window_start, window_end in _overlapping(_windows(window), low, high):
                spans = self._subtract(spans, window_start, window_end)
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

    def minutes_per_local_day(self, day=None, excluded=()):
        """Beschikbare minuten per lokale kalenderdag.

        Een registratie over middernacht telt voor beide dagen mee, elk met
        zijn eigen deel. Omdat ``_minutes`` cumulatief rekent, tellen de delen
        precies op tot het geheel.
        """
        result = {}
        for index, entry in enumerate(self.entries):
            for start, end in self._eligible(index, day, excluded):
                for piece_start, piece_end, date in local_day_pieces(start, end):
                    minutes = self._minutes(entry, piece_start, piece_end)
                    if minutes:
                        result[date] = result.get(date, 0) + minutes
        return result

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
class _Occurrence:
    """Wat iemand binnen één venster van een speciale dag werkte."""

    starts_at: object
    ends_at: object
    minutes: int = 0
    first_start: object = None
    last_end: object = None


@dataclass
class _WorkFacts:
    """Wat iemand écht gewerkt heeft. Verbruik raakt deze cijfers niet.

    ``occurrences`` geeft per speciale dag de cijfers per venster. Bij een
    losse dag is dat er één; bij een reeks één per keer. ``narrowed`` noemt de
    dagen waarvoor deze feiten tot één keer zijn ingeperkt.
    """

    approved_minutes: int
    day_minutes: dict
    day_first_start: dict
    day_last_end: dict
    retained_conditions: dict = field(default_factory=dict)
    occurrences: dict = field(default_factory=dict)
    days: dict = field(default_factory=dict)
    narrowed: dict = field(default_factory=dict)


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
    occurrences = {}
    for day in days:
        windows = _windows(day)
        stats = [_Occurrence(start, end) for start, end in windows]
        positions = {window: index for index, window in enumerate(windows)}
        for entry in entries:
            for window in _overlapping(windows, entry.started_at, entry.ended_at):
                start = max(entry.started_at, window[0])
                end = min(entry.ended_at, window[1])
                share = HourPot._minutes(entry, start, end) if end > start else 0
                if share <= 0:
                    continue
                occurrence = stats[positions[window]]
                occurrence.minutes += share
                if occurrence.first_start is None or entry.started_at < occurrence.first_start:
                    occurrence.first_start = entry.started_at
                if occurrence.last_end is None or entry.ended_at > occurrence.last_end:
                    occurrence.last_end = entry.ended_at
        occurrences[day.pk] = stats
        day_minutes[day.pk] = sum(item.minutes for item in stats)
        starts = [item.first_start for item in stats if item.first_start is not None]
        ends = [item.last_end for item in stats if item.last_end is not None]
        day_first_start[day.pk] = min(starts) if starts else None
        day_last_end[day.pk] = max(ends) if ends else None
    return _WorkFacts(
        approved_minutes=sum(entry.counted_minutes for entry in entries),
        day_minutes=day_minutes,
        day_first_start=day_first_start,
        day_last_end=day_last_end,
        occurrences=occurrences,
        days={day.pk: day for day in days},
    )


def _narrow(facts, day_id, occurrence):
    """Dezelfde feiten, maar voor deze dag alleen deze ene keer."""
    return replace(
        facts,
        day_minutes={**facts.day_minutes, day_id: occurrence.minutes},
        day_first_start={**facts.day_first_start, day_id: occurrence.first_start},
        day_last_end={**facts.day_last_end, day_id: occurrence.last_end},
        occurrences={**facts.occurrences, day_id: [occurrence]},
        narrowed={**facts.narrowed, day_id: occurrence},
    )


def retained_condition_key(condition, occurrence=None):
    """Sleutel van een behouden voorwaarde-uitkomst; per keer bij een reeks."""
    if occurrence is None:
        return str(condition.pk)
    return f"{condition.pk}@{to_utc(occurrence.starts_at).isoformat()}"


def _condition_minutes(condition, facts):
    """Minuten waar een urenvoorwaarde naar kijkt.

    Bij een reeks telt de beste keer en niet het totaal: "minimaal vier uur op
    een zaterdag" is niet gehaald met vier zaterdagen van één uur.
    """
    if condition.kind == CreditCondition.Kind.MIN_HOURS_TOTAL:
        return facts.approved_minutes
    occurrences = facts.occurrences.get(condition.special_day_id)
    if occurrences is None:
        return facts.day_minutes.get(condition.special_day_id, 0)
    return max((item.minutes for item in occurrences), default=0)


def _condition_met(condition, facts):
    if condition.kind in CreditCondition.HOUR_KINDS:
        threshold = Decimal(condition.threshold_hours) * MINUTES_PER_HOUR
        return Decimal(_condition_minutes(condition, facts)) >= threshold
    day = facts.days.get(condition.special_day_id)
    narrowed = facts.narrowed.get(condition.special_day_id)
    if narrowed is not None and day is not None and day.is_series:
        if facts.retained_conditions.get(retained_condition_key(condition, narrowed)):
            return True
    elif facts.retained_conditions.get(str(condition.pk)):
        return True
    occurrences = facts.occurrences.get(condition.special_day_id)
    if occurrences is None:
        occurrences = [_Occurrence(
            None, None,
            first_start=facts.day_first_start.get(condition.special_day_id),
            last_end=facts.day_last_end.get(condition.special_day_id),
        )]
    for occurrence in occurrences:
        moment = condition.moment
        if day is not None and day.is_series and occurrence.starts_at is not None:
            moment = day.moment_in_occurrence(condition.moment, occurrence.starts_at)
        if condition.kind == CreditCondition.Kind.CLOCK_IN_BEFORE:
            if occurrence.first_start is not None and occurrence.first_start <= moment:
                return True
        elif occurrence.last_end is not None and occurrence.last_end >= moment:
            return True
    return False


def _rounded_hours(minutes, rounding):
    hours = Decimal(minutes) / MINUTES_PER_HOUR
    if rounding == CreditRule.Rounding.DOWN:
        return hours.to_integral_value(rounding=ROUND_FLOOR)
    if rounding == CreditRule.Rounding.UP:
        return hours.to_integral_value(rounding=ROUND_CEILING)
    return hours


def _scope_label(rule, anchor=None):
    if rule.hours_scope == CreditRule.HoursScope.DAY and rule.hours_special_day:
        return f" op {rule.hours_special_day.name}"
    if anchor is not None:
        return f" op {anchor.name}"
    return ""


def _rule_anchor(rule):
    """De reeks waarover deze regel per keer rekent, of ``None``.

    Telt een regel alleen de uren binnen een reeks, dan rekent hij per keer:
    afronden, voorwaarden en een vast bedrag gelden voor elke zaterdag apart.
    Een vast bedrag met een voorwaarde over een reeks keert ook per keer uit
    dat de voorwaarde klopt. Een bedrag per uur of per dag over álle uren
    rekent één keer; een voorwaarde over een reeks is dan gehaald zodra één
    keer hem haalt.
    """
    if rule.hours_scope == CreditRule.HoursScope.DAY and rule.hours_special_day_id:
        day = rule.hours_special_day
        if day is not None and day.is_series:
            return day
        return None
    if rule.payout_kind != CreditRule.Payout.FIXED:
        return None
    for condition in rule.conditions.all():
        if condition.kind in CreditCondition.DAY_KINDS and condition.special_day_id:
            day = condition.special_day
            if day is not None and day.is_series:
                return day
    return None


@dataclass
class _Part:
    """Wat een regel over één stuk uren oplevert, vóór plafond en afronding."""

    quantity: Decimal
    minutes_used: int
    consumption: list


def _conditions_hold(rule, conditions, facts):
    if not conditions:
        return True
    met = [_condition_met(condition, facts) for condition in conditions]
    return all(met) if rule.condition_operator == CreditRule.Operator.ALL else any(met)


def _intersect(day, start, end):
    """Het deel van [start, end) dat binnen ``day`` valt; ``day`` mag leeg zijn."""
    if day is None:
        return _Windows([(start, end)])
    return _Windows([
        (max(start, window_start), min(end, window_end))
        for window_start, window_end in _overlapping(_windows(day), start, end)
    ])


def _local_day_bounds(date):
    start = timezone.make_aware(datetime.combine(date, time.min))
    end = timezone.make_aware(datetime.combine(date + timedelta(days=1), time.min))
    return to_utc(start), to_utc(end)


def _evaluate_part(rule, pot, facts, window, excluded, conditions):
    if not _conditions_hold(rule, conditions, facts):
        return None
    if rule.payout_kind == CreditRule.Payout.PER_HOUR:
        available = pot.available(window, excluded)
        hours = _rounded_hours(available, rule.rounding)
        if hours <= 0:
            return None
        # Verbruikt wordt wat de regel meetelde, niet wat er is uitbetaald.
        # Rondt een regel naar beneden af of raakt hij zijn plafond, dan zijn
        # die uren toch aan deze regel opgegaan; ze doorschuiven naar de regel
        # eronder zou hetzelfde uur twee keer laten uitbetalen.
        return _Part(hours, available, [(window, available)])
    if rule.payout_kind == CreditRule.Payout.PER_DAY:
        threshold = Decimal(rule.min_hours_per_day or 0)
        if threshold <= 0:
            return None
        qualifying = [
            (date, minutes)
            for date, minutes in sorted(pot.minutes_per_local_day(window, excluded).items())
            if _rounded_hours(minutes, rule.rounding) >= threshold
        ]
        if not qualifying:
            return None
        consumption = [
            (_intersect(window, *_local_day_bounds(date)), minutes)
            for date, minutes in qualifying
        ]
        return _Part(
            Decimal(len(qualifying)),
            sum(minutes for _, minutes in qualifying),
            consumption,
        )
    available = pot.available(window, excluded)
    multiplier = 1
    minutes_used = available
    if rule.repeat_per_threshold:
        condition = rule.threshold_condition
        if condition is None:
            return None
        threshold_minutes = int(Decimal(condition.threshold_hours) * MINUTES_PER_HOUR)
        actual = _condition_minutes(condition, facts)
        multiplier = actual // threshold_minutes if threshold_minutes else 0
        if multiplier < 1:
            return None
        minutes_used = min(available, multiplier * threshold_minutes)
    return _Part(Decimal(multiplier), minutes_used, [(window, minutes_used)])


def _evaluate_rule(rule, pot, facts, credit_type, excluded=None):
    """Wat levert deze regel op? ``None`` als hij niets uitkeert."""
    conditions = list(rule.conditions.all())
    if facts.approved_minutes <= 0:
        return None
    if excluded is None:
        excluded = list(rule.excluded_special_days.all())
    scope = rule.hours_special_day if rule.hours_scope == CreditRule.HoursScope.DAY else None
    anchor = _rule_anchor(rule)
    parts = []
    if anchor is None:
        part = _evaluate_part(rule, pot, facts, scope, excluded, conditions)
        if part:
            parts.append(part)
    else:
        for occurrence in facts.occurrences.get(anchor.pk, []):
            # Een keer waarop iemand niet werkte levert nooit iets op, ook niet
            # bij een vast bedrag zonder voorwaarden.
            if occurrence.minutes <= 0:
                continue
            narrowed = _narrow(facts, anchor.pk, occurrence)
            window = scope
            if scope is not None and scope.pk == anchor.pk:
                window = _Windows([(occurrence.starts_at, occurrence.ends_at)], anchor.name)
            part = _evaluate_part(rule, pot, narrowed, window, excluded, conditions)
            if part:
                parts.append(part)
    if not parts:
        return None

    quantity = sum((part.quantity for part in parts), start=Decimal(0))
    minutes_used = sum(part.minutes_used for part in parts)
    consumption = [item for part in parts for item in part.consumption]
    amount = rule.amount * quantity
    scope_label = _scope_label(rule, anchor)
    rate = credit_type.format_amount(rule.amount)
    if rule.payout_kind == CreditRule.Payout.PER_HOUR:
        explanation = (
            f"{hours_label(int(quantity * MINUTES_PER_HOUR))} uur{scope_label} × {rate}"
        )
    elif rule.payout_kind == CreditRule.Payout.PER_DAY:
        days = int(quantity)
        explanation = (
            f"{days} gewerkte {'dag' if days == 1 else 'dagen'} van ≥ "
            f"{hours_label(int(Decimal(rule.min_hours_per_day) * MINUTES_PER_HOUR))} uur"
            f"{scope_label} × {rate}"
        )
    elif quantity > 1:
        explanation = f"{int(quantity)} × {rate}{scope_label}"
    else:
        explanation = f"vast bedrag{scope_label}"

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
        consumption=consumption,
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


@read_consistently
def summarise(user, *, now=None, credit_types=None, context=None, with_pending=True,
              cycle=None, ledger=True, historical=False, entry_filter=None):
    """Alle tegoeden van deze vrijwilliger in de huidige urenperiode."""
    now = now or timezone.now()
    from .models import User
    user = User.objects.get(pk=user.pk)
    cycle = cycle or user.current_hours_cycle
    entries = _collect_entries(user, cycle)

    from .accounting import period_context
    stored_context, retained, retained_conditions, historical_exclusion = period_context(user, cycle)
    entries.extend(retained)
    if entry_filter is not None:
        # Voor een deelberekening, bijvoorbeeld wat iemand in één kalendermaand
        # verdiende (festival/allowance.py). Nooit samen met het grootboek.
        entries = [entry for entry in entries if entry_filter(entry)]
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

    from festival.access import crew_group
    group = crew_group(user)

    results = []
    for credit_type in credit_types:
        type_rules = [
            rule for rule in rules_by_type.get(credit_type.pk, [])
            if not getattr(rule, "audience", "") or rule.audience == group
        ]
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
                        rule, HourPot(scoped), rule_facts, credit_type,
                        list(rule.excluded_special_days.all()),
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
                    exclusions = list(rule.excluded_special_days.all()) + _validity_exclusions(rule)
                    outcome = _evaluate_rule(rule, pot, rule_facts, credit_type, exclusions)
                    if not outcome:
                        continue
                    if rule.consumes_hours:
                        for window, minutes in outcome.consumption:
                            pot.consume(minutes, window, exclusions)
                    outcomes.append(outcome)
                    earned += outcome.amount
        annual_capped = False
        annual_max = getattr(credit_type, "annual_max", None)
        if annual_max is not None and earned > annual_max:
            # Wat boven het jaarmaximum uitkomt wordt niet verdiend. De
            # uitbetaalronde bewaakt daarnaast wat er dat jaar al is betaald.
            earned = Decimal(annual_max)
            annual_capped = True
        exists, reached, to_go = _milestone_state(type_rules, facts)
        results.append(
            CreditResult(
                credit_type=credit_type,
                earned=credit_type.quantize(earned),
                annual_capped=annual_capped,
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
    from festival.access import crew_group
    group = crew_group(user)
    for rule in (
        CreditRule.objects.filter(active=True)
        .select_related("credit_type", "hours_special_day")
        .prefetch_related("conditions")
    ):
        if rule.audience and rule.audience != group:
            continue  # een regel voor de andere groep valt hier niets te verdienen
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
                "hours_label": duration_text(summary.day_minutes.get(day.key, 0)),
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
