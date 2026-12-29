"""Het startscherm: de voordeur van de app.

Iedereen komt hier binnen en ziet een blok per module waar zijn account bij
mag: Uren (in één tik in- of uitklokken), Organisatie (taken van deze week,
afvinken en snel toevoegen), Opbouw, Bands, en tegels naar de rest. Welke
modules dat zijn, stelt een beheerder in onder Crew.
"""

import os
import secrets
from datetime import datetime, time, timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Q
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from uren.middleware import payout_account_missing
from uren.models import CreditsPage, TimeEntry
from uren.security import passkey_required
from uren.timeutils import format_time

from . import backstage
from .access import can_see_bands, can_see_build, can_see_design, can_see_media, is_org_member
from .models import Act, BuildList, Edition, EventDay, RunItem, Task
from .views_activities import open_spots
from .views_bands import in_running_order, with_progress
from .views_runsheet import festival_now, mark_states, rows_for
from .views_tasks import PRIORITY_RANK

START_TASK_LIMIT = 5


def _clock(user):
    """De kloktoestand voor de grote klokknop op Start.

    De knop klokt in één tik in of uit (``manual_clock_action``); daarvoor
    gaan de verwachte actie en een eenmalige sleutel mee, zodat een dubbele
    tik of een verouderd scherm niets dubbel doet.
    """
    open_entry = (
        TimeEntry.objects.filter(volunteer=user, ended_at__isnull=True)
        .select_related("start_location")
        .order_by("-started_at")
        .first()
    )
    action = "out" if open_entry else "in"
    clock = {
        "action": action,
        "idempotency_key": secrets.token_urlsafe(18),
        "entry": open_entry,
        # Zonder vingerafdruk is het een gewone POST: één tik, geen omweg
        # langs de passkey-API. De server controleert het opnieuw.
        "passkey_required": passkey_required(user, purpose=f"manual_clock:{action}"),
    }
    if open_entry:
        clock.update(
            working=True,
            text=f"Ingeklokt sinds {format_time(open_entry.started_at)}",
        )
        return clock
    day_start = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
    last_end = (
        TimeEntry.objects.filter(volunteer=user, ended_at__gte=day_start)
        .order_by("-ended_at")
        .values_list("ended_at", flat=True)
        .first()
    )
    clock.update(
        working=False,
        text=(
            f"Uitgeklokt om {format_time(last_end)}" if last_end else "Je bent niet ingeklokt"
        ),
    )
    return clock


def _tasks(user, edition, today):
    """Wat nu aandacht vraagt: te laat, deze week en waar je mee bezig bent."""
    mine = (
        Task.objects.filter(edition=edition, assignee=user)
        .exclude(status=Task.Status.DONE)
        .select_related("category")
        .order_by(F("due_date").asc(nulls_last=True), PRIORITY_RANK, "title")
    )
    week_end = today + timedelta(days=7)
    mine = list(mine)
    urgent = [
        task
        for task in mine
        if (task.due_date and task.due_date <= week_end) or task.status == Task.Status.BUSY
    ]
    late = sum(1 for task in urgent if task.due_date and task.due_date < today)
    return {
        "items": urgent[:START_TASK_LIMIT],
        "more": max(0, len(urgent) - START_TASK_LIMIT),
        "open_total": len(mine),
        "late": late,
        "this_week": sum(
            1 for task in urgent if task.due_date and today <= task.due_date <= week_end
        ),
        "busy": sum(1 for task in urgent if task.status == Task.Status.BUSY),
        "later": len(mine) - len(urgent),
    }


def _build_lists(edition):
    """Opbouwlijsten die nog niet af zijn, de eerstvolgende dag voorop."""
    lists = (
        BuildList.objects.filter(edition=edition)
        .select_related("event_day")
        .annotate(
            item_total=Count("items", distinct=True),
            item_done=Count("items", filter=Q(items__done=True), distinct=True),
        )
        .order_by(F("event_day__date").asc(nulls_last=True), "title")
    )
    open_lists = [item for item in lists if item.item_total == 0 or item.item_done < item.item_total]
    return {
        "items": open_lists[:START_TASK_LIMIT],
        "more": max(0, len(open_lists) - START_TASK_LIMIT),
        "total": len(lists),
        "open": len(open_lists),
    }


def _acts(edition, today):
    """Bands waarvan de rider nog niet klaarstaat, in volgorde van optreden.
    Wat al geweest is, hoeft niet meer op het startscherm."""
    acts = in_running_order(
        with_progress(
            Act.objects.filter(edition=edition)
            .filter(Q(event_day__isnull=True) | Q(event_day__date__gte=today))
            .select_related("event_day")
        )
    )
    open_acts = [act for act in acts if act.item_total == 0 or act.item_ready < act.item_total]
    return {
        "items": open_acts[:START_TASK_LIMIT],
        "more": max(0, len(open_acts) - START_TASK_LIMIT),
        "total": len(acts),
        "open": len(open_acts),
    }


def _runsheet(edition):
    """Op een festivaldag: wat nu loopt en wat eraan komt."""
    today, now_key = festival_now()
    day = EventDay.objects.filter(edition=edition, date=today).order_by("name").first()
    if day is None:
        return None
    rows = rows_for(day)
    if not rows:
        return None
    mark_states(rows, now_key)
    ahead = [row for row in rows if row.state != "voorbij"]
    return {
        "day": day,
        "items": ahead[:START_TASK_LIMIT],
        "more": max(0, len(ahead) - START_TASK_LIMIT),
    }


@login_required
def start(request):
    user = request.user
    if not user.is_active_operator:
        return render(request, "uren/account_pending.html")
    today = timezone.localdate()
    edition = Edition.current()
    show_org = is_org_member(user)
    context = {
        "first_name": (user.get_full_name() or user.username).split()[0],
        "show_hours": user.is_volunteer,
        "show_org": show_org,
        "show_check": user.is_controller,
        "show_admin": user.is_admin,
        "edition": edition,
    }
    if user.is_volunteer:
        context["clock"] = _clock(user)
        context["credits_visible"] = CreditsPage.objects.filter(pk=1, enabled=True).exists()
        context["payout_account_missing"] = payout_account_missing(user)
        # S9: klussen met plek, bovenaan, met inschrijven in één tik.
        context["open_activities"] = open_spots(user)
    # Met Backstage staan de taken van de organisatie daar, niet in de crew-app.
    context["show_tasks"] = show_org and not backstage.enabled()
    if show_org and edition:
        if context["show_tasks"]:
            context["tasks"] = _tasks(user, edition, today)
        context["runsheet"] = _runsheet(edition)
    show_build = can_see_build(user)
    context["show_build"] = show_build
    if show_build and edition:
        context["build_lists"] = _build_lists(edition)
    show_bands = can_see_bands(user)
    context["show_bands"] = show_bands
    if show_bands and edition:
        # Na middernacht is het nog de festivaldag van gisteren: de bands van
        # die avond blijven staan, net als het draaiboek.
        context["acts"] = _acts(edition, festival_now()[0])
    # Shots: voor wie de module Media zelf heeft (de organisatie komt er via Showdagen).
    show_media = (not show_org) and can_see_media(user)
    context["show_media"] = show_media
    if show_media and edition:
        context["my_shots"] = RunItem.objects.filter(
            edition=edition, kind=RunItem.Kind.SHOT, photographer=user, done=False
        ).count()
    if (show_org or show_build or show_bands) and edition:
        next_day = (
            EventDay.objects.filter(edition=edition, date__gte=today)
            .order_by("date")
            .first()
        )
        if next_day:
            context["next_day"] = next_day
            context["days_until"] = (next_day.date - today).days
    # Vormgeving: voor de vormgever die alleen deze module heeft (de
    # organisatie komt er via Backstage).
    context["show_design"] = (not show_org) and can_see_design(user)
    context["nothing"] = not (
        user.is_volunteer
        or show_org
        or show_build
        or show_bands
        or show_media
        or context["show_design"]
        or user.is_controller
        or user.is_admin
    )
    return render(request, "festival/start.html", context)


def version(request):
    """Welke commit er draait. Daarmee controleert de rooktest na een uitrol
    dat de nieuwe versie er echt staat. Zegt verder niets over de app."""
    commit = os.environ.get("RAILWAY_GIT_COMMIT_SHA", "")[:7] or "onbekend"
    return HttpResponse(commit + "\n", content_type="text/plain; charset=utf-8")
