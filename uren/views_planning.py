"""Bouwdagen, beschikbaarheid en het overzicht "Wie komt".

Los van ``views.py`` gehouden: dat bestand is al groot, en dit is een
afgebakend onderdeel met eigen pagina's. De logica staat in
``uren.planning``; hier zitten alleen verzoek, rechten en meldingen.
"""
from datetime import timedelta

from django.contrib import messages
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .audit import record_event
from .decorators import admin_required, volunteer_required
from .forms import AvailabilityForm, BuildDayEditForm, BuildDayForm
from .models import Availability, BuildDay, User
from .planning import (
    PART_KEYS,
    PART_LABELS,
    WHOLE_DAY,
    AvailabilityClosed,
    availability_row,
    availability_weeks,
    build_day_values,
    create_build_days,
    delete_build_day,
    iso_week_value,
    monday_of,
    parse_iso_week,
    planning_overview,
    set_availability,
    set_week,
    week_navigation,
)
from .security import require_recent_passkey
from .timeutils import format_date

# "Alles" op de planningspagina: zo ver vooruit.
PLANNING_ALL_WEEKS = 26


def _safe_back(request, fallback):
    back = request.POST.get("next") or request.GET.get("next") or ""
    if back and url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        return back
    return fallback


def _is_htmx(request):
    return request.headers.get("HX-Request") == "true"


def _date_list(days):
    return ", ".join(format_date(day) for day in days)


# --- Bouwdagen ---------------------------------------------------------------


@admin_required
def admin_build_days(request):
    """Bouwdagen klaarzetten: los of als reeks, en de lijst van komende dagen."""
    form = BuildDayForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        created, existing = create_build_days(
            form.cleaned_data["dates"],
            label=form.cleaned_data.get("label", ""),
            note=form.cleaned_data.get("note", ""),
            times=form.part_times(),
            dinner=form.cleaned_data.get("dinner", False),
            actor=request.user,
        )
        if created:
            count = len(created)
            messages.success(
                request, f"{count} bouwdag{'en' if count != 1 else ''} toegevoegd."
            )
        if existing:
            messages.warning(
                request,
                f"Al een bouwdag, niet opnieuw toegevoegd: {_date_list(existing)}.",
            )
        return redirect("admin_build_days")

    today = timezone.localdate()
    show_past = request.GET.get("toon") == "geweest"
    days = BuildDay.objects.annotate(
        available=Count(
            "availabilities",
            filter=~Q(availabilities__volunteer__status__in=(User.Status.BLOCKED, User.Status.DELETED)),
        )
    )
    if show_past:
        days = days.filter(date__lt=today).order_by("-date")
    else:
        days = days.filter(date__gte=today).order_by("date")
    return render(
        request,
        "uren/build_days.html",
        {
            "form": form,
            "build_days": days,
            "show_past": show_past,
            "past_count": BuildDay.objects.filter(date__lt=today).count(),
        },
    )


@admin_required
def build_day_edit(request, day_id):
    build_day = get_object_or_404(BuildDay, pk=day_id)
    old = build_day_values(build_day)
    form = BuildDayEditForm(request.POST or None, instance=build_day)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        build_day = form.save()
        if not build_day.dinner:
            # Geen avondeten meer: oude keuzes tellen anders ongemerkt weer mee
            # als het later terugkomt.
            build_day.availabilities.filter(dinner=True).update(dinner=False)
        record_event(
            "planning.buildday_updated",
            target=build_day,
            details={"old": old, "new": build_day_values(build_day)},
        )
        messages.success(request, "De bouwdag is bijgewerkt.")
        return redirect("admin_build_days")
    return render(
        request,
        "uren/build_day_edit.html",
        {
            "form": form,
            "build_day": build_day,
            "available": build_day.availabilities.count(),
        },
    )


@require_POST
@admin_required
def build_day_delete(request, day_id):
    require_recent_passkey(request)
    build_day = get_object_or_404(BuildDay, pk=day_id)
    label = str(build_day)
    removed = delete_build_day(build_day, actor=request.user)
    message = f"Bouwdag {label} is verwijderd."
    if removed:
        message += f" De beschikbaarheid van {removed} vrijwilliger{'s' if removed != 1 else ''} is vervallen."
    messages.success(request, message)
    return redirect(_safe_back(request, reverse("admin_build_days")))


# --- Planning ----------------------------------------------------------------


@admin_required
def old_roster(request):
    """Het rooster is weg (december 2026); een oude bladwijzer komt hier."""
    return redirect("admin_planning")


def _planning_url(request, week_value):
    query = request.GET.copy()
    query["week"] = week_value
    return f"{reverse('admin_planning')}?{query.urlencode()}"


@admin_required
def admin_planning(request):
    """Wie komt: per bouwdag wie er per dagdeel komt en wie er mee-eet.

    ``?week=2026-W45`` toont één week (standaard de huidige), ``?week=alles``
    alle bouwdagen van vandaag tot een half jaar vooruit.
    """
    today = timezone.localdate()
    value = request.GET.get("week", "")
    if value == "alles":
        week = None
        first, last = today, today + timedelta(weeks=PLANNING_ALL_WEEKS)
    else:
        monday = parse_iso_week(value) or monday_of(today)
        week = week_navigation(monday, today=today)
        week.update(
            previous_url=_planning_url(request, week["previous"]),
            next_url=_planning_url(request, week["next"]),
            current_url=_planning_url(request, week["current"]),
        )
        first, last = week["start"], week["end"]
    days = planning_overview(first, last)
    next_build_day = None
    if not days:
        next_build_day = BuildDay.objects.filter(date__gt=last).first()
    return render(
        request,
        "uren/planning.html",
        {
            "planning_days": days,
            "planning_week": week,
            "planning_all_url": _planning_url(request, "alles"),
            "next_build_day": next_build_day,
            "next_build_day_url": (
                _planning_url(request, iso_week_value(next_build_day.date))
                if next_build_day
                else ""
            ),
            "build_day_count": BuildDay.objects.filter(date__gte=today).count(),
            "today": today,
        },
    )


# --- Beschikbaarheid (vrijwilliger) ------------------------------------------


@require_POST
@volunteer_required
def availability_week(request, week):
    """Een hele week in één keer: ``action=all`` (hele dag) of ``clear``."""
    monday = parse_iso_week(week)
    action = request.POST.get("action")
    if monday is None or action not in ("all", "clear"):
        return redirect("availability")
    if not set_week(request.user, monday, action == "all"):
        messages.info(request, "In die week zijn geen bouwdagen meer om in te vullen.")
    elif action == "all":
        messages.success(request, "De hele week staat erin: elke bouwdag de hele dag.")
    else:
        messages.success(request, "De week is gewist.")
    return redirect(f"{reverse('availability')}#week-{week}")


@volunteer_required
def availability(request):
    """De komende bouwdagen per week; per dag dagdelen aan- en uitzetten.
    Onderaan de kaart "In je agenda" (festival/views_agenda.py)."""
    from festival.views_agenda import card

    return render(
        request,
        "uren/availability.html",
        {
            "availability_weeks": availability_weeks(request.user),
            "part_choices": [(part, PART_LABELS[part]) for part in PART_KEYS],
            "agenda": card(request),
        },
    )


@require_POST
@volunteer_required
def availability_save(request, day_id):
    """Sla de beschikbaarheid van één dag op (htmx: direct bij elke wijziging).

    ``parts`` mag ``morning``, ``afternoon``, ``evening`` en ``all`` bevatten;
    ``whole_day=1`` is hetzelfde als ``all``, en ``action=clear`` wist de dag.
    ``meals`` mag ``lunch`` en ``dinner`` bevatten; dat telt alleen samen met
    een dagdeel, en avondeten alleen op een dag met avondeten.
    Met htmx komt het bijgewerkte dagblok terug, zonder JavaScript een
    redirect naar de pagina.
    """
    build_day = get_object_or_404(BuildDay, pk=day_id)
    form = AvailabilityForm(request.POST)
    error = ""
    saved = None
    if not form.is_valid():
        error = " ".join(message for errors in form.errors.values() for message in errors)
        saved = Availability.objects.filter(volunteer=request.user, build_day=build_day).first()
    else:
        parts = list(form.cleaned_data["parts"])
        if request.POST.get("whole_day") == "1":
            parts = [WHOLE_DAY]
        if request.POST.get("action") == "clear":
            parts = []
        try:
            saved = set_availability(
                request.user,
                build_day,
                parts,
                meals=form.cleaned_data["meals"],
            )
        except AvailabilityClosed as exc:
            if _is_htmx(request):
                return HttpResponse(str(exc), status=409)
            messages.error(request, str(exc))
            return redirect("availability")
    if _is_htmx(request):
        row = availability_row(build_day, saved)
        return render(
            request,
            "uren/_availability_day.html",
            {"row": row, "error": error, "saved": not error},
        )
    if error:
        messages.error(request, error)
    elif saved:
        messages.success(request, f"Beschikbaarheid voor {format_date(build_day.date)} opgeslagen.")
    else:
        messages.success(request, f"Beschikbaarheid voor {format_date(build_day.date)} gewist.")
    return redirect(f"{reverse('availability')}#dag-{build_day.pk}")
