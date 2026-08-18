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
from datetime import timedelta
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


def build_context(*, now=None, credit_types=None):
    now = now or timezone.now()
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
    return EngineContext(
        credit_types=credit_types,
        rules_by_type=rules_by_type,
        days=days,
    )


def summarise(user, *, now=None, credit_types=None, context=None, with_pending=True):
    """Alle tegoeden van deze vrijwilliger in de huidige urenperiode."""
    now = now or timezone.now()
    cycle = user.current_hours_cycle
    entries = _collect_entries(user, cycle)

    if context is None:
        context = build_context(now=now, credit_types=credit_types)
    credit_types = context.credit_types
    rules_by_type = context.rules_by_type
    days = context.days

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
                has_rules=bool(type_rules),
            )
        )

    _apply_ledger(user, results)

    pending_minutes = 0
    if with_pending:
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


def freeze_for(user, *, actor=None, now=None):
    """Zet het verdiende tegoed van de aflopende urenperiode vast.

    Moet worden aangeroepen vóórdat ``current_hours_cycle`` omhoog gaat, en in
    dezelfde transactie. Daarna rekent de motor over een lege periode; zonder
    deze regels zou een openstaand tegoed bij het op nul zetten van de teller
    verdwijnen.

    Correcties en uitkeringen staan al in het grootboek en blijven daar; alleen
    het berekende deel wordt vastgelegd.
    """
    summary = summarise(user, now=now)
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


def notify_new_awards(user, *, push=True, now=None):
    """Meld regels die deze urenperiode voor het eerst zijn gehaald.

    Alleen regels waarvoor een beheerder dat heeft aangezet, en per regel
    hoogstens één keer per urenperiode. Zonder die grens zou elke goedkeuring
    dezelfde mijlpaal opnieuw melden.
    """
    from .models import CreditAwardNotice, Notification
    from .push import notify

    summary = summarise(user, now=now)
    already = set(
        CreditAwardNotice.objects.filter(
            user=user, hours_cycle=user.current_hours_cycle
        ).values_list("rule_id", flat=True)
    )
    sent = []
    for result in summary.results:
        for outcome in result.outcomes:
            rule = outcome.rule
            if not rule.notify_on_award or rule.pk in already:
                continue
            created = CreditAwardNotice.objects.get_or_create(
                user=user,
                rule=rule,
                hours_cycle=user.current_hours_cycle,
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
