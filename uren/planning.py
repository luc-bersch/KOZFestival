"""Bouwdagen, en wie er komt en mee-eet.

Het festival wordt in drie à vier maanden opgebouwd, op tientallen losse
dagen. De beheerder zet die dagen klaar als *bouwdag* (los of als reeks:
"elke za en zo van 5 sep t/m 29 nov"); vrijwilligers geven per bouwdag aan
welke dagdelen ze komen en of ze mee-eten. Lunch is er op elke bouwdag,
avondeten alleen als de bouwdag dat aangeeft (``BuildDay.dinner``).

Er wordt niet meer ingeroosterd (besluit december 2026): de beheerder ziet
per bouwdag wie er komt en hoeveel mensen mee-eten, en dat is genoeg. Oude
diensten (``Shift``) blijven als geschiedenis bestaan.
"""
from dataclasses import dataclass, field
from datetime import date, time, timedelta

from django.db import transaction
from django.utils import timezone

from .audit import record_event
from .models import Availability, BuildDay, User

PART_KEYS = ("morning", "afternoon", "evening")
PART_LABELS = {"morning": "Ochtend", "afternoon": "Middag", "evening": "Avond"}
WHOLE_DAY = "all"
MEAL_KEYS = ("lunch", "dinner")
MEAL_LABELS = {"lunch": "Lunch", "dinner": "Avondeten"}
DEFAULT_PART_TIMES = {
    "morning": (time(9), time(13)),
    "afternoon": (time(13), time(18)),
    "evening": (time(18), time(23)),
}
# Zo ver vooruit ziet een vrijwilliger de bouwdagen op zijn beschikbaarheidspagina.
AVAILABILITY_WEEKS = 8
# Een reeks van een heel seizoen in het weekend is ongeveer 35 dagen; dit vangt
# een vergissing in het jaartal af.
MAX_SERIES_DAYS = 200
MAX_SERIES_SPAN_DAYS = 366
WEEKDAY_CHOICES = (
    ("0", "ma"),
    ("1", "di"),
    ("2", "wo"),
    ("3", "do"),
    ("4", "vr"),
    ("5", "za"),
    ("6", "zo"),
)


# --- Weken -------------------------------------------------------------------


def monday_of(day):
    return day - timedelta(days=day.weekday())


def iso_week_value(day):
    """``2026-W45`` voor een datum: de waarde van ``<input type="week">``."""
    year, week, _weekday = day.isocalendar()
    return f"{year}-W{week:02d}"


def parse_iso_week(value):
    """De maandag van ``2026-W45`` (of ``2026W45``), of None als het niet klopt."""
    value = (value or "").strip().upper().replace("W", "-W").replace("--", "-")
    try:
        year_part, week_part = value.split("-W")
        return date.fromisocalendar(int(year_part), int(week_part), 1)
    except (ValueError, TypeError):
        return None


def week_label(monday):
    """"Week 45 · 2–8 nov"."""
    sunday = monday + timedelta(days=6)
    from django.utils.formats import date_format

    if monday.month == sunday.month:
        span = f"{monday.day}–{date_format(sunday, 'j b')}"
    else:
        span = f"{date_format(monday, 'j b')} – {date_format(sunday, 'j b')}"
    return f"Week {monday.isocalendar()[1]} · {span}"


def week_navigation(monday, *, today=None):
    """Alles wat een weekkiezer nodig heeft, rond de week die op ``monday`` begint."""
    today = today or timezone.localdate()
    current = monday_of(today)
    return {
        "value": iso_week_value(monday),
        "label": week_label(monday),
        "start": monday,
        "end": monday + timedelta(days=6),
        "previous": iso_week_value(monday - timedelta(days=7)),
        "next": iso_week_value(monday + timedelta(days=7)),
        "current": iso_week_value(current),
        "is_current": monday == current,
    }


# --- Bouwdagen ---------------------------------------------------------------


def series_dates(first, last, weekdays):
    """Alle datums van ``first`` t/m ``last`` op de gekozen weekdagen (0 = maandag)."""
    weekdays = {int(day) for day in weekdays}
    days = []
    day = first
    while day <= last:
        if day.weekday() in weekdays:
            days.append(day)
        day += timedelta(days=1)
    return days




def build_day_values(day):
    """De gegevens van een bouwdag voor het auditlog."""
    values = {
        "date": day.date.isoformat(),
        "label": day.label,
        "note": day.note,
        "dinner": day.dinner,
    }
    for part in PART_KEYS:
        for edge in ("start", "end"):
            moment = getattr(day, f"{part}_{edge}")
            if moment:
                values[f"{part}_{edge}"] = moment.strftime("%H:%M")
    return values


def create_build_days(dates, *, label="", note="", times=None, dinner=False, actor):
    """Maak bouwdagen aan; datums die al een bouwdag zijn worden overgeslagen.

    Geeft ``(aangemaakt, overgeslagen)`` terug, beide lijsten.
    """
    times = times or {}
    created, existing = [], []
    with transaction.atomic():
        taken = set(
            BuildDay.objects.filter(date__in=dates).values_list("date", flat=True)
        )
        for day in sorted(set(dates)):
            if day in taken:
                existing.append(day)
                continue
            build_day = BuildDay.objects.create(
                date=day,
                label=label,
                note=note,
                dinner=bool(dinner),
                created_by=actor,
                **times,
            )
            record_event(
                "planning.buildday_created",
                actor=actor,
                target=build_day,
                details=build_day_values(build_day),
            )
            created.append(build_day)
    return created, existing


def delete_build_day(build_day, *, actor):
    """Verwijder een bouwdag met de opgegeven beschikbaarheid."""
    with transaction.atomic():
        availabilities = build_day.availabilities.count()
        details = build_day_values(build_day)
        details["availabilities_removed"] = availabilities
        record_event(
            "planning.buildday_deleted",
            actor=actor,
            target=build_day,
            details=details,
        )
        build_day.delete()
    return availabilities


# --- Beschikbaarheid ---------------------------------------------------------


def normalise_parts(parts):
    """``["all"]`` wordt alle drie; onbekende waarden vallen weg."""
    parts = set(parts or ())
    if WHOLE_DAY in parts:
        return list(PART_KEYS)
    return [part for part in PART_KEYS if part in parts]


def meal_keys(build_day, parts=None):
    """De maaltijden op een bouwdag: lunch altijd, avondeten als die er is.

    Met ``parts`` alleen wat bij die dagdelen past: lunch bij de ochtend of
    de middag, avondeten bij de middag of de avond. Zo vraagt het scherm niet
    naar lunch van wie alleen 's avonds komt.
    """
    offered = [meal for meal in MEAL_KEYS if meal == "lunch" or build_day.dinner]
    if parts is None:
        return offered
    parts = set(parts)
    fits = {"lunch": bool(parts & {"morning", "afternoon"}), "dinner": bool(parts & {"afternoon", "evening"})}
    return [meal for meal in offered if fits[meal]]


class AvailabilityClosed(Exception):
    """Een bouwdag die al voorbij is, kan niet meer worden aangepast."""


def set_availability(volunteer, build_day, parts, *, meals=(), today=None):
    """Sla de beschikbaarheid voor één dag op. Zonder dagdelen wordt ze gewist.

    Mee-eten kan alleen samen met minstens één dagdeel: zonder dagdeel
    verdwijnt de hele rij, maaltijden incluis. Avondeten op een dag zonder
    avondeten wordt genegeerd.

    Geeft de opgeslagen ``Availability`` terug, of None als er niets meer staat.
    """
    today = today or timezone.localdate()
    if build_day.date < today:
        raise AvailabilityClosed("Deze bouwdag is al geweest.")
    parts = normalise_parts(parts)
    if not parts:
        Availability.objects.filter(volunteer=volunteer, build_day=build_day).delete()
        return None
    offered = meal_keys(build_day, parts)
    chosen_meals = set(meals or ())
    availability, _created = Availability.objects.update_or_create(
        volunteer=volunteer,
        build_day=build_day,
        defaults={
            **{part: part in parts for part in PART_KEYS},
            **{meal: meal in offered and meal in chosen_meals for meal in MEAL_KEYS},
            # Besluit december 2026: geen opmerking of dieetwens meer. Een
            # oude opmerking verdwijnt bij de eerstvolgende wijziging.
            "note": "",
        },
    )
    return availability


def upcoming_build_days(*, today=None, weeks=AVAILABILITY_WEEKS):
    today = today or timezone.localdate()
    return BuildDay.objects.filter(
        date__gte=today, date__lt=today + timedelta(weeks=weeks)
    )


def set_week(volunteer, monday, whole, *, today=None):
    """De hele week in één keer: ``whole`` zet elke komende bouwdag van die
    week op de hele dag (gekozen maaltijden blijven staan), anders wist het
    de week. Geeft het aantal bouwdagen terug."""
    today = today or timezone.localdate()
    days = list(
        upcoming_build_days(today=today).filter(date__gte=monday, date__lt=monday + timedelta(days=7))
    )
    current = {
        availability.build_day_id: availability
        for availability in Availability.objects.filter(volunteer=volunteer, build_day__in=days)
    }
    with transaction.atomic():
        for build_day in days:
            mine = current.get(build_day.pk)
            meals = [meal for meal in MEAL_KEYS if mine and getattr(mine, meal)]
            set_availability(volunteer, build_day, [WHOLE_DAY] if whole else [], meals=meals, today=today)
    return len(days)


def availability_row(build_day, availability):
    """Eén bouwdag op de beschikbaarheidspagina van een vrijwilliger."""
    chosen = set(availability.parts) if availability else set()
    return {
        "day": build_day,
        "availability": availability,
        "parts": [
            {
                "key": part,
                "label": PART_LABELS[part],
                "times": "{}–{}".format(*(moment.strftime("%H:%M") for moment in build_day.part_times(part))),
                "chosen": part in chosen,
            }
            for part in PART_KEYS
        ],
        "meals": [
            {
                "key": meal,
                "label": MEAL_LABELS[meal],
                "chosen": bool(availability and getattr(availability, meal)),
            }
            for meal in (meal_keys(build_day, chosen) if chosen else [])
        ],
        "whole_day": bool(availability and availability.whole_day),
        "is_today": build_day.date == timezone.localdate(),
    }


def availability_weeks(volunteer, *, today=None, weeks=AVAILABILITY_WEEKS):
    """De komende bouwdagen per week, met wat de vrijwilliger heeft ingevuld.

    ``[{"week": "2026-W45", "label": "Week 45 · 2–8 nov", "days": [rij, ...]}]``;
    een rij is ``availability_row``.
    """
    today = today or timezone.localdate()
    days = list(upcoming_build_days(today=today, weeks=weeks))
    if not days:
        return []
    mine = {
        availability.build_day_id: availability
        for availability in Availability.objects.filter(
            volunteer=volunteer, build_day__in=days
        )
    }
    grouped = []
    for build_day in days:
        monday = monday_of(build_day.date)
        if not grouped or grouped[-1]["start"] != monday:
            grouped.append(
                {
                    "week": iso_week_value(monday),
                    "label": week_label(monday),
                    "start": monday,
                    "days": [],
                }
            )
        grouped[-1]["days"].append(availability_row(build_day, mine.get(build_day.pk)))
    for week in grouped:
        week["any"] = any(row["availability"] for row in week["days"])
    return grouped


def availability_summary(volunteer, *, today=None, weeks=AVAILABILITY_WEEKS):
    """Kort overzicht voor het startscherm.

    ``open_days``: bouwdagen in de komende weken; ``answered``: hoeveel daarvan
    de vrijwilliger heeft ingevuld; ``next``: de eerstvolgende ingevulde dagen.
    """
    today = today or timezone.localdate()
    days = upcoming_build_days(today=today, weeks=weeks)
    mine = list(
        Availability.objects.filter(volunteer=volunteer, build_day__in=days)
        .select_related("build_day")
        .order_by("build_day__date")
    )
    open_days = days.count()
    return {
        "open_days": open_days,
        "answered": len(mine),
        "unanswered": open_days - len(mine),
        "next": [
            {"day": availability.build_day, "availability": availability}
            for availability in mine[:3]
        ],
        "next_build_day": days.first(),
    }


def volunteer_planning_context(user):
    """Contextvariabelen voor het startscherm en "Mijn uren"."""
    if not user.is_volunteer:
        return {}
    return {"availability_summary": availability_summary(user)}


# --- Wie komt: overzicht voor beheer -----------------------------------------


@dataclass
class PlanningPart:
    key: str
    label: str
    start: time
    end: time
    people: list = field(default_factory=list)  # Availability-rijen, op naam

    @property
    def times(self):
        return f"{self.start:%H:%M}–{self.end:%H:%M}"

    @property
    def count(self):
        return len(self.people)


@dataclass
class PlanningDay:
    build_day: BuildDay
    parts: list = field(default_factory=list)
    people: list = field(default_factory=list)  # iedereen die komt, op naam
    lunch: list = field(default_factory=list)  # wie meeluncht
    dinner: list = field(default_factory=list)  # wie mee-eet 's avonds

    @property
    def date(self):
        return self.build_day.date

    @property
    def coming_count(self):
        return len(self.people)

    @property
    def lunch_count(self):
        return len(self.lunch)

    @property
    def dinner_count(self):
        return len(self.dinner)


def planning_overview(first, last):
    """Per bouwdag van ``first`` t/m ``last``: wie komt wanneer, en wie eet mee.

    Een lijst ``PlanningDay``. Elk dagdeel (``PlanningPart``) heeft de
    ``Availability``-rijen van wie dan komt; ``lunch`` en ``dinner`` zijn de
    rijen van wie mee-eet. Geblokkeerde en verwijderde accounts tellen niet mee.
    Avondeten telt alleen op een dag waarop er avondeten is.
    """
    days = BuildDay.objects.filter(date__gte=first, date__lte=last).prefetch_related(
        "availabilities__volunteer"
    )
    overview = []
    for build_day in days:
        people = sorted(
            (
                availability
                for availability in build_day.availabilities.all()
                if availability.volunteer.is_volunteer
                and availability.volunteer.status
                not in (User.Status.BLOCKED, User.Status.DELETED)
            ),
            key=lambda availability: availability.volunteer.get_full_name().lower(),
        )
        planning_day = PlanningDay(
            build_day=build_day,
            people=people,
            lunch=[availability for availability in people if availability.lunch],
            dinner=(
                [availability for availability in people if availability.dinner]
                if build_day.dinner
                else []
            ),
        )
        for part in PART_KEYS:
            start, end = build_day.part_times(part)
            planning_day.parts.append(
                PlanningPart(
                    key=part,
                    label=PART_LABELS[part],
                    start=start,
                    end=end,
                    people=[availability for availability in people if getattr(availability, part)],
                )
            )
        overview.append(planning_day)
    return overview
