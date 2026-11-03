"""Bouwdagen, beschikbaarheid en inplannen.

Het festival wordt in drie à vier maanden opgebouwd, op tientallen losse
dagen. De beheerder zet die dagen klaar als *bouwdag* (los of als reeks:
"elke za en zo van 5 sep t/m 29 nov"); vrijwilligers geven per bouwdag aan
welke dagdelen ze kunnen. Dat is optioneel: wie niets invult kan nog steeds
worden ingeroosterd.

Inplannen vanuit de beschikbaarheid maakt een gewone dienst (``Shift``) met
dezelfde controles als het dienstformulier: geen overlap, niet langer dan
``SHIFT_MAX_HOURS`` en niet in het uur van de zomer-/wintertijdovergang. De
vrijwilliger krijgt er een melding van in de app.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .audit import record_event
from .models import Availability, BuildDay, Notification, Shift, User
from .timeutils import format_date, format_range, format_time

PART_KEYS = ("morning", "afternoon", "evening")
PART_LABELS = {"morning": "Ochtend", "afternoon": "Middag", "evening": "Avond"}
WHOLE_DAY = "all"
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


def local_midnight(day):
    """Lokale middernacht van ``day`` als UTC-moment."""
    from .roster import _aware

    return _aware(day, time.min) or timezone.make_aware(datetime.combine(day, time(1)))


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
    values = {"date": day.date.isoformat(), "label": day.label, "note": day.note}
    for part in PART_KEYS:
        for edge in ("start", "end"):
            moment = getattr(day, f"{part}_{edge}")
            if moment:
                values[f"{part}_{edge}"] = moment.strftime("%H:%M")
    return values


def create_build_days(dates, *, label="", note="", times=None, actor):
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
                date=day, label=label, note=note, created_by=actor, **times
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
    """Verwijder een bouwdag met de opgegeven beschikbaarheid. Diensten blijven staan."""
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


def part_window(build_day, part):
    """Het dagdeel als ``(begint, eindigt)`` in UTC, of None in het uur van de klokwissel."""
    from .roster import _aware

    start, end = build_day.part_times(part)
    end_day = build_day.date + timedelta(days=1) if end <= start else build_day.date
    starts_at = _aware(build_day.date, start)
    ends_at = _aware(end_day, end)
    if starts_at is None or ends_at is None:
        return None
    return starts_at, ends_at


def form_value(moment):
    """Een moment in de notatie van het dienstformulier (``datetime-local``)."""
    return timezone.localtime(moment).strftime("%Y-%m-%dT%H:%M")


# --- Beschikbaarheid ---------------------------------------------------------


def normalise_parts(parts):
    """``["all"]`` wordt alle drie; onbekende waarden vallen weg."""
    parts = set(parts or ())
    if WHOLE_DAY in parts:
        return list(PART_KEYS)
    return [part for part in PART_KEYS if part in parts]


class AvailabilityClosed(Exception):
    """Een bouwdag die al voorbij is, kan niet meer worden aangepast."""


def set_availability(volunteer, build_day, parts, note="", *, today=None):
    """Sla de beschikbaarheid voor één dag op. Zonder dagdelen wordt ze gewist.

    Geeft de opgeslagen ``Availability`` terug, of None als er niets meer staat.
    """
    today = today or timezone.localdate()
    if build_day.date < today:
        raise AvailabilityClosed("Deze bouwdag is al geweest.")
    parts = normalise_parts(parts)
    if not parts:
        Availability.objects.filter(volunteer=volunteer, build_day=build_day).delete()
        return None
    availability, _created = Availability.objects.update_or_create(
        volunteer=volunteer,
        build_day=build_day,
        defaults={
            **{part: part in parts for part in PART_KEYS},
            "note": (note or "").strip()[:120],
        },
    )
    return availability


def upcoming_build_days(*, today=None, weeks=AVAILABILITY_WEEKS):
    today = today or timezone.localdate()
    return BuildDay.objects.filter(
        date__gte=today, date__lt=today + timedelta(weeks=weeks)
    )


def shifts_by_date(volunteer, first, last):
    shifts = (
        Shift.objects.filter(
            volunteer=volunteer,
            cancelled_at__isnull=True,
            starts_at__gte=local_midnight(first),
            starts_at__lt=local_midnight(last + timedelta(days=1)),
        )
        .select_related("location")
        .order_by("starts_at")
    )
    by_date = {}
    for shift in shifts:
        by_date.setdefault(timezone.localtime(shift.starts_at).date(), []).append(shift)
    return by_date


def availability_row(build_day, availability, shifts=()):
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
        "whole_day": bool(availability and availability.whole_day),
        "note": availability.note if availability else "",
        "shifts": list(shifts),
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
    shifts = shifts_by_date(volunteer, days[0].date, days[-1].date)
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
        grouped[-1]["days"].append(
            availability_row(
                build_day, mine.get(build_day.pk), shifts.get(build_day.date, ())
            )
        )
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


def volunteer_roster(volunteer, *, limit=10, now=None):
    """De lopende en eerstvolgende diensten van een vrijwilliger."""
    now = now or timezone.now()
    return list(
        Shift.objects.filter(
            volunteer=volunteer, cancelled_at__isnull=True, ends_at__gte=now
        )
        .select_related("location")
        .order_by("starts_at")[:limit]
    )


def volunteer_planning_context(user):
    """Contextvariabelen voor het startscherm en "Mijn rooster"."""
    if not user.is_volunteer:
        return {}
    return {
        "roster_shifts": volunteer_roster(user),
        "availability_summary": availability_summary(user),
    }


# --- Planningsoverzicht voor beheer -----------------------------------------


@dataclass
class PlanningPerson:
    volunteer: User
    availability: Availability
    scheduled: bool = False  # een dienst die dit dagdeel overlapt
    shifts: list = field(default_factory=list)  # al zijn diensten op deze dag

    @property
    def note(self):
        return self.availability.note


@dataclass
class PlanningPart:
    key: str
    label: str
    start: time
    end: time
    starts_at: datetime | None
    ends_at: datetime | None
    people: list = field(default_factory=list)
    staffed: int = 0  # mensen met een dienst in dit dagdeel, beschikbaar of niet

    @property
    def times(self):
        return f"{self.start:%H:%M}–{self.end:%H:%M}"

    @property
    def available_count(self):
        return len(self.people)

    @property
    def scheduled_count(self):
        return sum(1 for person in self.people if person.scheduled)

    @property
    def open_count(self):
        """Beschikbaar maar nog niet ingepland."""
        return self.available_count - self.scheduled_count

    @property
    def starts_value(self):
        return form_value(self.starts_at) if self.starts_at else ""

    @property
    def ends_value(self):
        return form_value(self.ends_at) if self.ends_at else ""

    @property
    def schedulable(self):
        return self.starts_at is not None


@dataclass
class PlanningDay:
    build_day: BuildDay
    parts: list = field(default_factory=list)
    shifts: list = field(default_factory=list)  # alle actieve diensten die dag
    unannounced: list = field(default_factory=list)  # ingepland zonder beschikbaarheid

    @property
    def date(self):
        return self.build_day.date

    @property
    def available_count(self):
        return len({person.volunteer.pk for part in self.parts for person in part.people})

    @property
    def scheduled_people_count(self):
        return len({shift.volunteer_id for shift in self.shifts})


def _overlaps(shift, starts_at, ends_at):
    return shift.starts_at < ends_at and shift.ends_at > starts_at


def planning_overview(first, last):
    """Per bouwdag van ``first`` t/m ``last``: wie kan wanneer, en wie staat er al.

    Een lijst ``PlanningDay``; elk dagdeel (``PlanningPart``) heeft zijn
    beschikbare mensen (``PlanningPerson``) met een vlag ``scheduled``.
    """
    days = list(
        BuildDay.objects.filter(date__gte=first, date__lte=last).prefetch_related(
            "availabilities__volunteer"
        )
    )
    if not days:
        return []
    shifts = (
        Shift.objects.filter(
            cancelled_at__isnull=True,
            starts_at__gte=local_midnight(days[0].date),
            starts_at__lt=local_midnight(days[-1].date + timedelta(days=1)),
        )
        .select_related("volunteer", "location")
        .order_by("starts_at")
    )
    by_date = {}
    for shift in shifts:
        by_date.setdefault(timezone.localtime(shift.starts_at).date(), []).append(shift)

    overview = []
    for build_day in days:
        day_shifts = by_date.get(build_day.date, [])
        per_person = {}
        for shift in day_shifts:
            per_person.setdefault(shift.volunteer_id, []).append(shift)
        availabilities = sorted(
            (
                availability
                for availability in build_day.availabilities.all()
                if availability.volunteer.is_volunteer
                and availability.volunteer.status
                not in (User.Status.BLOCKED, User.Status.DELETED)
            ),
            key=lambda availability: availability.volunteer.get_full_name().lower(),
        )
        planning_day = PlanningDay(build_day=build_day, shifts=day_shifts)
        for part in PART_KEYS:
            start, end = build_day.part_times(part)
            window = part_window(build_day, part)
            starts_at, ends_at = window if window else (None, None)
            planning_part = PlanningPart(
                key=part,
                label=PART_LABELS[part],
                start=start,
                end=end,
                starts_at=starts_at,
                ends_at=ends_at,
            )
            if window:
                planning_part.staffed = len(
                    {
                        shift.volunteer_id
                        for shift in day_shifts
                        if _overlaps(shift, starts_at, ends_at)
                    }
                )
            for availability in availabilities:
                if not getattr(availability, part):
                    continue
                own = per_person.get(availability.volunteer_id, [])
                planning_part.people.append(
                    PlanningPerson(
                        volunteer=availability.volunteer,
                        availability=availability,
                        scheduled=bool(
                            window
                            and any(_overlaps(shift, starts_at, ends_at) for shift in own)
                        ),
                        shifts=own,
                    )
                )
            planning_day.parts.append(planning_part)
        announced = {availability.volunteer_id for availability in availabilities}
        planning_day.unannounced = [
            shift for shift in day_shifts if shift.volunteer_id not in announced
        ]
        overview.append(planning_day)
    return overview


def schedule_initial(build_day, part, volunteer=None):
    """Beginwaarden voor het dienstformulier vanuit een dagdeel."""
    initial = {}
    if volunteer is not None:
        initial["volunteer"] = volunteer
    window = part_window(build_day, part) if part in PART_KEYS else None
    if window:
        initial["starts_at"] = timezone.localtime(window[0]).replace(tzinfo=None)
        initial["ends_at"] = timezone.localtime(window[1]).replace(tzinfo=None)
    if build_day.label:
        initial["note"] = build_day.label
    return initial


# --- Diensten aanmaken -------------------------------------------------------


def shift_details(shift, **extra):
    return {
        "volunteer": shift.volunteer_id,
        "location": shift.location.name,
        "starts_at": shift.starts_at.isoformat(),
        "ends_at": shift.ends_at.isoformat(),
        **extra,
    }


def save_new_shift(shift, *, actor, source=None):
    """Sla een gecontroleerde nieuwe dienst op en leg hem vast in het auditlog."""
    shift.created_by = actor
    shift.save()
    extra = {"source": source} if source else {}
    record_event("shift.created", actor=actor, target=shift, details=shift_details(shift, **extra))
    return shift


def shift_moment_label(shift):
    """"za 12 sep 09:00–13:00", over middernacht als bereik."""
    start = timezone.localtime(shift.starts_at)
    end = timezone.localtime(shift.ends_at)
    if start.date() == end.date():
        return f"{format_date(start)} {format_time(start)}–{format_time(end)}"
    return format_range(shift.starts_at, shift.ends_at)


def notify_planned(shift):
    """Laat de vrijwilliger in de app weten dat hij is ingepland."""
    from .push import notify

    return notify(
        shift.volunteer,
        kind=Notification.Kind.SHIFT_PLANNED,
        title="Je bent ingepland",
        body=f"Je bent ingepland op {shift_moment_label(shift)} ({shift.location.name}).",
        url=reverse("dashboard"),
    )


def weekly_dates(first_day, until):
    """De dagen een, twee, ... weken na ``first_day``, t/m ``until``."""
    days = []
    day = first_day + timedelta(days=7)
    while day <= until:
        days.append(day)
        day += timedelta(days=7)
    return days


def repeat_weekly(shift, until, *, actor):
    """Herhaal een dienst elke week t/m ``until``; botsingen worden overgeslagen."""
    from .roster import copy_shifts

    first_day = timezone.localtime(shift.starts_at).date()
    result = copy_shifts([shift], weekly_dates(first_day, until), actor=actor, source="repeat")
    if result.created:
        record_event(
            "shift.repeated",
            actor=actor,
            target=shift,
            details={
                "until": until.isoformat(),
                "created": len(result.created),
                "skipped": len(result.skipped),
            },
        )
    return result
