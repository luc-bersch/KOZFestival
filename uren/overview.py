"""Beheeroverzicht "sinds je laatste bezoek".

Beheerders kijken niet elke dag of elke week: ze kijken af en toe even. Het
overzicht vertelt dus niet wat er deze week moet gebeuren, maar wat er is
bijgekomen sinds deze beheerder het overzicht de vorige keer opende, en wat er
nu op iemand wacht. ``User.admin_overview_seen_at`` houdt dat moment bij.

Alles hier is alleen lezen. ``mark_seen`` zet het moment; de view roept dat
aan bij het openen van het overzicht (niet bij de live-verversing).
"""

from datetime import timedelta

from django.db.models import Count, F, Q
from django.utils import timezone

from .models import (
    AttendanceObservation,
    AttendanceRound,
    BuildDay,
    PasskeyRecovery,
    TimeEntry,
    User,
)
from .seasons import platform_season_totals

UPCOMING_DAYS = 7
AT_WORK_LIST_LIMIT = 10


def _current(queryset):
    return queryset.filter(hours_cycle=F("volunteer__current_hours_cycle"))


def _new_since(queryset, field, since):
    """Hoeveel hiervan is nieuw sinds ``since``? Zonder eerder bezoek: alles."""
    if since is None:
        return queryset.count()
    return queryset.filter(**{f"{field}__gt": since}).count()


def open_not_found_entries():
    """Registraties met een openstaande "niet aangetroffen".

    Telt registraties, niet waarnemingen, en alleen zolang er nog iets mee
    moet: de registratie loopt nog of wacht op beoordeling, in het huidige
    seizoen. Een eenmaal beoordeelde registratie is afgehandeld; het oude
    getal telde elke waarneming ooit en liep dus alleen maar op (B8).
    """
    return _current(
        TimeEntry.objects.filter(
            pk__in=AttendanceObservation.objects.filter(
                outcome=AttendanceObservation.Outcome.NOT_FOUND
            ).values("entry_id"),
            status__in=(TimeEntry.Status.OPEN, TimeEntry.Status.PENDING),
        )
    )


def upcoming_build_days(now=None, days=UPCOMING_DAYS):
    """De bouwdagen van de komende ``days`` dagen, vandaag inbegrepen.

    Per dag hoeveel mensen komen en hoeveel er meelunchen en mee-eten
    's avonds (avondeten alleen op een dag met avondeten). Geblokkeerde en
    verwijderde accounts tellen niet mee, net als in "Wie komt".
    """
    now = now or timezone.now()
    today = timezone.localdate(now)
    counted = Q(availabilities__volunteer__is_volunteer=True) & ~Q(
        availabilities__volunteer__status__in=(User.Status.BLOCKED, User.Status.DELETED)
    )
    build_days = (
        BuildDay.objects.filter(date__gte=today, date__lt=today + timedelta(days=days))
        .annotate(
            coming=Count("availabilities", filter=counted),
            lunch=Count("availabilities", filter=counted & Q(availabilities__lunch=True)),
            dinner_count=Count(
                "availabilities", filter=counted & Q(availabilities__dinner=True)
            ),
        )
        .order_by("date")
    )
    return [
        {
            "date": build_day.date,
            "label": build_day.label,
            "people": build_day.coming,
            "lunch": build_day.lunch,
            "has_dinner": build_day.dinner,
            "dinner": build_day.dinner_count if build_day.dinner else 0,
        }
        for build_day in build_days
    ]


def admin_overview(user, *, since=None, now=None, include_signals=True, signals=None):
    """Alles voor het beheeroverzicht in één woordenboek.

    ``since`` is het vorige bezoek (``None`` bij een eerste bezoek: dan is
    alles nieuw). Elk onderdeel heeft een ``count`` en waar dat zin heeft een
    ``new`` (bijgekomen sinds ``since``).
    """
    now = now or timezone.now()
    pending = _current(
        TimeEntry.objects.filter(status=TimeEntry.Status.PENDING, ended_at__isnull=False)
    )
    at_work = _current(TimeEntry.objects.filter(ended_at__isnull=True)).select_related(
        "volunteer", "start_location"
    )
    rounds = AttendanceRound.objects.filter(completed_at__isnull=True).select_related(
        "controller", "location"
    )
    activations = User.objects.filter(status=User.Status.PENDING)
    recoveries = PasskeyRecovery.objects.filter(status=PasskeyRecovery.Status.PENDING)
    registrations = User.objects.exclude(status=User.Status.DELETED)
    not_found = open_not_found_entries()

    result = {
        "since": since,
        "now": now,
        "first_visit": since is None,
        "pending_review": {
            "count": pending.count(),
            "new": _new_since(pending, "updated_at", since),
            "own": pending.filter(volunteer=user).count(),
            "with_risks": pending.exclude(risks=[]).count(),
        },
        "not_found": {
            "count": not_found.count(),
        },
        "at_work": {
            "count": at_work.count(),
            "people": [
                {
                    "name": entry.volunteer.get_full_name(),
                    "location": entry.start_location.name if entry.start_location else "",
                    "since": entry.started_at,
                }
                for entry in at_work.order_by("started_at")[:AT_WORK_LIST_LIMIT]
            ],
        },
        "running_rounds": {
            "count": rounds.count(),
            "rounds": [
                {
                    "id": round_obj.pk,
                    "controller": round_obj.controller.get_full_name(),
                    "location": round_obj.location.name,
                    "started_at": round_obj.started_at,
                }
                for round_obj in rounds.order_by("-started_at")[:AT_WORK_LIST_LIMIT]
            ],
        },
        "pending_activations": {
            "count": activations.count(),
            "new": _new_since(activations, "date_joined", since),
        },
        "pending_recoveries": {
            "count": recoveries.count(),
            "new": _new_since(recoveries, "requested_at", since),
        },
        "new_registrations": {
            # Ook accounts via een uitnodigingslink: die zijn meteen actief en
            # komen dus nooit langs de activatie, maar je wilt ze wel zien.
            "count": _new_since(registrations, "date_joined", since),
            "names": [
                account.get_full_name()
                for account in (
                    registrations.filter(date_joined__gt=since) if since else registrations.none()
                ).order_by("-date_joined")[:AT_WORK_LIST_LIMIT]
            ],
        },
        "upcoming": upcoming_build_days(now),
        "season": platform_season_totals(),
    }
    result["upcoming_totals"] = {
        "days": len(result["upcoming"]),
        "people": sum(day["people"] for day in result["upcoming"]),
    }
    if include_signals:
        if signals is None:
            from .risk import detect_signals

            signals = detect_signals()
        result["signals"] = {
            "count": len(signals),
            "high": sum(1 for signal in signals if signal.is_high),
            # Een signaal zonder tijdstip is niet te dateren en telt daarom
            # niet als nieuw.
            "new": sum(
                1
                for signal in signals
                if signal.when is not None and (since is None or signal.when > since)
            ),
        }
    result["needs_attention"] = bool(
        result["pending_review"]["count"]
        or result["pending_activations"]["count"]
        or result["pending_recoveries"]["count"]
        or result["not_found"]["count"]
        or (include_signals and result["signals"]["high"])
    )
    return result


def mark_seen(user, now=None):
    """Leg vast dat deze beheerder het overzicht nu heeft gezien.

    Geeft het vorige moment terug, zodat de view daarmee kan rekenen.
    """
    now = now or timezone.now()
    previous = (
        User.objects.filter(pk=user.pk).values_list("admin_overview_seen_at", flat=True).first()
    )
    User.objects.filter(pk=user.pk).update(admin_overview_seen_at=now)
    user.admin_overview_seen_at = now
    return previous


__all__ = [
    "admin_overview",
    "mark_seen",
    "open_not_found_entries",
    "upcoming_build_days",
]
