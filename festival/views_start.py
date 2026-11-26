"""Het startscherm: de voordeur van de app.

Iedereen komt hier binnen en ziet een blok per module waar zijn account bij
mag: Uren (snel naar klokken), Organisatie (taken van deze week), Check en
Beheer. Welke modules dat zijn, stelt een beheerder in onder Crew.
"""

from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import F
from django.shortcuts import render
from django.utils import timezone

from uren.models import CreditsPage, TimeEntry
from uren.timeutils import format_time

from .access import is_org_member
from .models import Edition, EventDay, Task
from .views_tasks import PRIORITY_RANK

START_TASK_LIMIT = 5


def _clock(user):
    """De kloktoestand in één zin, voor het blok Uren."""
    open_entry = (
        TimeEntry.objects.filter(volunteer=user, ended_at__isnull=True)
        .order_by("-started_at")
        .first()
    )
    if open_entry:
        return {
            "working": True,
            "text": f"Ingeklokt sinds {format_time(open_entry.started_at)}",
        }
    return {"working": False, "text": "Je bent niet ingeklokt"}


def _tasks(user, edition, today):
    """Wat nu aandacht vraagt: te laat, deze week en waar je mee bezig bent."""
    mine = (
        Task.objects.filter(edition=edition, assignee=user)
        .exclude(status=Task.Status.DONE)
        .select_related("category")
        .order_by(F("due_date").asc(nulls_last=True), PRIORITY_RANK, "title")
    )
    week_end = today + timedelta(days=7)
    urgent = [
        task
        for task in mine
        if (task.due_date and task.due_date <= week_end) or task.status == Task.Status.BUSY
    ]
    return {
        "items": urgent[:START_TASK_LIMIT],
        "more": max(0, len(urgent) - START_TASK_LIMIT),
        "open_total": len(mine),
        "late_total": sum(1 for task in mine if task.due_date and task.due_date < today),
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
    if show_org and edition:
        context["tasks"] = _tasks(user, edition, today)
        next_day = (
            EventDay.objects.filter(edition=edition, date__gte=today)
            .order_by("date")
            .first()
        )
        if next_day:
            context["next_day"] = next_day
            context["days_until"] = (next_day.date - today).days
    context["nothing"] = not (
        user.is_volunteer or show_org or user.is_controller or user.is_admin
    )
    return render(request, "festival/start.html", context)
