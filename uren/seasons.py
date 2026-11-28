"""Seizoenen: de urenperiode zoals vrijwilligers en beheer haar kennen.

Technisch is een seizoen nog steeds de urenperiode van één account: de teller
``User.current_hours_cycle`` en het startmoment ``hours_cycle_started_at``.
Elke registratie draagt haar ``hours_cycle`` mee en verandert daar nooit meer
van. Een afgesloten seizoen krijgt bij het afsluiten een ``HoursSeason``-rij
met naam en grenzen; zo blijven vorige seizoenen alleen-lezen zichtbaar onder
Mijn uren, in plaats van dat de geschiedenis na een reset leeg lijkt.

Het seizoen is een opbouwseizoen van drie à vier maanden met losse bouwdagen,
geen festivalweekend. Daarom is het seizoenstotaal het standaardgetal op
Start en Mijn uren, en niet "deze maand".
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from django.db.models import Count, F, Max, Min, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import HoursSeason, PlatformSettings, TimeEntry, User


def duration_label(minutes):
    """"7 u" of "7 u 05 min", dezelfde notatie als de urentotalen elders."""
    hours, remainder = divmod(int(minutes or 0), 60)
    return f"{hours} u" if not remainder else f"{hours} u {remainder:02d} min"


def default_season_name(started_at=None):
    """"Seizoen 2026": het jaartal van de start van het seizoen."""
    moment = started_at or timezone.now()
    return f"Seizoen {timezone.localtime(moment).year}"


def current_season_name(started_at=None, platform=None):
    platform = platform or PlatformSettings.current()
    return (platform.season_name or "").strip() or default_season_name(started_at)


@dataclass
class Season:
    cycle: int
    name: str
    started_at: object
    ended_at: object
    current: bool

    @property
    def label(self):
        return self.name

    @property
    def start_date(self):
        return timezone.localtime(self.started_at).date() if self.started_at else None

    @property
    def end_date(self):
        return timezone.localtime(self.ended_at).date() if self.ended_at else None


def season_start(user):
    """Het begin van het huidige seizoen van dit account.

    Na een reset is dat het moment van de reset. Daarvóór bestaat er geen
    vastgelegd begin; dan geldt de eerste registratie, of de aanmaakdatum van
    het account als er nog niets is.
    """
    if user.hours_cycle_started_at:
        return user.hours_cycle_started_at
    first = (
        TimeEntry.objects.filter(volunteer=user, hours_cycle=user.current_hours_cycle)
        .aggregate(first=Min("started_at"))["first"]
    )
    return first or user.date_joined


def current_season(user, platform=None):
    started_at = season_start(user)
    return Season(
        cycle=user.current_hours_cycle,
        name=current_season_name(started_at, platform),
        started_at=started_at,
        ended_at=None,
        current=True,
    )


def seasons_for(user):
    """Alle seizoenen van dit account, het huidige eerst.

    Vorige seizoenen zonder ``HoursSeason``-rij (resets van vóór 2.0) worden
    afgeleid uit de registraties zelf. Een vorig seizoen zonder enige
    registratie wordt niet getoond: daar valt niets te bekijken.
    """
    seasons = [current_season(user)]
    stored = {row.cycle: row for row in HoursSeason.objects.filter(user=user)}
    spans = {
        row["hours_cycle"]: row
        for row in TimeEntry.objects.filter(
            volunteer=user, hours_cycle__lt=user.current_hours_cycle, practice=False
        )
        .values("hours_cycle")
        .annotate(first=Min("started_at"), last=Max("ended_at"), count=Count("id"))
    }
    for cycle in sorted(set(stored) | set(spans), reverse=True):
        if cycle >= user.current_hours_cycle:
            continue
        row = stored.get(cycle)
        span = spans.get(cycle)
        if row is None and span is None:
            continue
        if row is not None:
            seasons.append(
                Season(cycle, row.name, row.started_at or (span and span["first"]), row.ended_at, False)
            )
        else:
            seasons.append(
                Season(
                    cycle,
                    default_season_name(span["first"]),
                    span["first"],
                    span["last"],
                    False,
                )
            )
    # Twee vorige seizoenen met hetzelfde jaartal zijn anders niet uit elkaar
    # te houden in de keuzelijst.
    names = [season.name for season in seasons]
    for season in seasons:
        if names.count(season.name) > 1 and not season.current:
            season.name = f"{season.name} ({season.cycle})"
    return seasons


def season_for(user, cycle):
    """Het seizoen met dit nummer, of het huidige als het nummer onbekend is."""
    for season in seasons_for(user):
        if season.cycle == cycle:
            return season
    return current_season(user)


def season_totals(user, cycle=None):
    """Goedgekeurde en te beoordelen uren van één seizoen, plus de start.

    Telt alleen afgesloten registraties; een lopende telt pas mee na het
    uitklokken. Tijdens een oefening tellen oefenuren hier mee, net als in de
    lijst op Mijn uren; ze verdwijnen bij het beëindigen van de oefening.
    """
    season = current_season(user) if cycle in (None, user.current_hours_cycle) else season_for(user, cycle)
    totals = TimeEntry.objects.filter(
        volunteer=user,
        hours_cycle=season.cycle,
        ended_at__isnull=False,
    ).aggregate(
        approved=Coalesce(
            Sum("stored_duration_minutes", filter=Q(status=TimeEntry.Status.APPROVED)), 0
        ),
        pending=Coalesce(
            Sum("stored_duration_minutes", filter=Q(status=TimeEntry.Status.PENDING)), 0
        ),
    )
    approved = totals["approved"]
    pending = totals["pending"]
    return {
        "cycle": season.cycle,
        "name": season.name,
        "current": season.current,
        "started_at": season.started_at,
        "start_date": season.start_date,
        "ended_at": season.ended_at,
        "approved_minutes": approved,
        "pending_minutes": pending,
        "registered_minutes": approved + pending,
        "approved": duration_label(approved),
        "pending": duration_label(pending),
        "registered": duration_label(approved + pending),
    }


def platform_season_totals():
    """Seizoenstotaal over alle accounts: voor het beheeroverzicht."""
    rows = TimeEntry.objects.filter(
        hours_cycle=F("volunteer__current_hours_cycle"),
        ended_at__isnull=False,
        practice=False,
    )
    totals = rows.aggregate(
        approved=Coalesce(
            Sum("stored_duration_minutes", filter=Q(status=TimeEntry.Status.APPROVED)), 0
        ),
        pending=Coalesce(
            Sum("stored_duration_minutes", filter=Q(status=TimeEntry.Status.PENDING)), 0
        ),
        volunteers=Count(
            "volunteer",
            distinct=True,
            filter=Q(status__in=(TimeEntry.Status.APPROVED, TimeEntry.Status.PENDING)),
        ),
    )
    starts = User.objects.exclude(status=User.Status.DELETED).aggregate(
        latest=Max("hours_cycle_started_at")
    )
    platform = PlatformSettings.current()
    return {
        "name": current_season_name(starts["latest"], platform),
        "started_at": starts["latest"],
        "ends_on": platform.season_ends_on,
        "approved_minutes": totals["approved"],
        "pending_minutes": totals["pending"],
        "approved": duration_label(totals["approved"]),
        "pending": duration_label(totals["pending"]),
        "active_volunteers": totals["volunteers"],
    }


def record_closed_season(account, *, name, ended_at, actor):
    """Leg het aflopende seizoen van dit account vast, vóór de teller omhoog gaat."""
    HoursSeason.objects.update_or_create(
        user=account,
        cycle=account.current_hours_cycle,
        defaults={
            "name": (name or "").strip()[:80] or default_season_name(season_start(account)),
            "started_at": season_start(account),
            "ended_at": ended_at,
            "closed_by": actor,
        },
    )


def default_invitation_expiry(now=None):
    """Standaard einddatum van een algemene uitnodigingslink.

    Het einde van het seizoen als dat bekend is en nog in de toekomst ligt
    (binnen de grens van zes maanden), anders 120 dagen.
    """
    now = now or timezone.now()
    platform = PlatformSettings.current()
    if platform.season_ends_on:
        end = timezone.make_aware(datetime.combine(platform.season_ends_on, time(23, 59)))
        if now < end <= now + GENERAL_INVITE_MAX:
            return end
    return now + timedelta(days=120)


GENERAL_INVITE_MAX = timedelta(days=183)
PERSONAL_INVITE_DEFAULT = timedelta(hours=48)
PERSONAL_INVITE_MAX = timedelta(days=14)


def reward_progress(user, *, now=None):
    """Voortgang naar de volgende beloning in munten of tickets.

    De dichtstbijzijnde nog niet gehaalde drempel ("minimaal N uur in de
    urenperiode") van een regel voor een soort die géén geld is. Bij een regel
    die per drempel herhaalt, telt de eerstvolgende veelvoud. Geld blijft hier
    bewust buiten: dat staat alleen op de pagina Tegoeden.

    Geeft ``{"visible", "next", "earned"}`` terug. ``next`` is ``None`` als er
    geen drempel meer te halen valt; ``earned`` is per soort (geen geld) wat er
    tot nu toe is verdiend, met het saldo.
    """
    from decimal import Decimal

    from .credits_engine import build_context, summarise
    from .models import CreditCondition, CreditsPage, CreditType

    empty = {"visible": False, "next": None, "earned": []}
    if not user.is_volunteer or user.credits_excluded:
        return empty
    if not CreditsPage.objects.filter(pk=1, enabled=True).exists():
        return empty
    now = now or timezone.now()
    today = timezone.localdate(now)

    def is_money(credit_type):
        return credit_type.unit == CreditType.Unit.MONEY or credit_type.payable

    context = build_context(now=now)
    summary = summarise(user, now=now, context=context, with_pending=False)
    approved = summary.approved_minutes
    from festival.access import crew_group
    group = crew_group(user)
    candidates = []
    for credit_type in context.credit_types:
        if is_money(credit_type) or not credit_type.active:
            continue
        for rule in context.rules_by_type.get(credit_type.pk, []):
            if getattr(rule, "audience", "") and rule.audience != group:
                continue
            if rule.valid_through and rule.valid_through < today:
                continue
            conditions = list(rule.conditions.all())
            for condition in conditions:
                if condition.kind != CreditCondition.Kind.MIN_HOURS_TOTAL:
                    continue
                threshold = int(Decimal(condition.threshold_hours) * 60)
                if threshold <= 0:
                    continue
                target = threshold
                if approved >= threshold:
                    if not rule.repeat_per_threshold:
                        continue
                    target = threshold * (approved // threshold + 1)
                missing = target - approved
                candidates.append(
                    {
                        "credit_type": credit_type,
                        "rule": rule,
                        "rule_name": rule.name,
                        "reward_label": (
                            credit_type.format_amount(rule.amount)
                            if rule.payout_kind == rule.Payout.FIXED
                            else rule.payout_label
                        ),
                        "threshold_minutes": target,
                        "minutes_to_go": missing,
                        "hours_to_go_label": duration_label(missing),
                        "progress_percent": min(100, int(approved * 100 / target)),
                        "label": f"Nog {duration_label(missing)} tot {rule.name}",
                        "has_other_conditions": len(conditions) > 1,
                    }
                )
    candidates.sort(
        key=lambda item: (item["minutes_to_go"], item["rule"].order, item["rule"].pk)
    )
    earned = [
        {
            "credit_type": result.credit_type,
            "name": result.credit_type.name,
            "earned_label": result.total_earned_label,
            "balance_label": result.balance_label,
            "balance": result.balance,
        }
        for result in summary.results
        if not is_money(result.credit_type)
        and result.credit_type.visible_on_page
        and result.worth_showing
    ]
    return {
        "visible": bool(candidates or earned),
        "next": candidates[0] if candidates else None,
        "earned": earned,
    }
