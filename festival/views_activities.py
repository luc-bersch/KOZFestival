"""Activiteiten: klussen met een aantal plekken waarop vrijwilligers zich
inschrijven. De organisatie zet ze klaar op Backstage; vrijwilligers
schrijven zich in de crew-app in en zien wie er nog meer komt."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from uren.audit import record_event
from uren.decorators import volunteer_required

from . import activities, limits
from .access import org_required
from .forms import ActivityForm
from .models import Activity, ActivitySignup

MAX_UPCOMING = 300
# Zoveel namen tonen we meteen; de rest staat achter "en nog ...".
NAMES_SHOWN = 8


def _with_people(queryset, user=None):
    """Zet per activiteit de lijsten erbij: wie gaat, wie wacht, en waar ik sta."""
    items = list(activities.with_signups(queryset))
    now = timezone.localtime()
    for activity in items:
        activity.going, activity.waiting = activities.split(activity)
        activity.spots_left = max(0, activity.needed - len(activity.going))
        activity.full = activity.spots_left == 0
        activity.over = activities.is_over(activity, now)
        if user is not None:
            going = [signup.volunteer_id for signup in activity.going]
            waiting = [signup.volunteer_id for signup in activity.waiting]
            activity.my_status = "mee" if user.pk in going else ("wacht" if user.pk in waiting else "")
            activity.my_place = waiting.index(user.pk) + 1 if user.pk in waiting else None
    return items


def _upcoming():
    return Activity.objects.filter(date__gte=timezone.localdate())


# Zoveel klussen met plek staan er op Start.
START_SHOWN = 3
START_SCANNED = 40


def open_spots(user, limit=START_SHOWN):
    """Komende klussen met een vrije plek waarvoor ``user`` nog niet staat
    ingeschreven, voor op Start: de eerste ``limit`` en hoeveel er nog meer zijn."""
    # De eerstvolgende tientallen klussen zijn genoeg voor drie met plek.
    found = [
        item
        for item in _with_people(_upcoming()[:START_SCANNED], user)
        if not item.over and not item.full and not item.my_status
    ]
    return {"items": found[:limit], "more": max(0, len(found) - limit)}


def _back_to(activity):
    return redirect(f"{reverse('activities')}#activiteit-{activity.pk}")


# --- Crew-app: inschrijven ---------------------------------------------------


@volunteer_required
def activities_list(request):
    items = [item for item in _with_people(_upcoming()[:MAX_UPCOMING], request.user) if not item.over]
    return render(request, "festival/activities.html", {"items": items, "names_shown": NAMES_SHOWN})


@require_POST
@volunteer_required
def activity_signup(request, activity_id):
    blocked = limits.limited(request, limits.WRITE)
    if blocked:
        return blocked
    activity = get_object_or_404(Activity, pk=activity_id)
    try:
        outcome = activities.sign_up(activity, request.user)
    except activities.Closed:
        messages.error(request, "Inschrijven kan hier niet meer.")
        return redirect("activities")
    if outcome == "mee":
        messages.success(request, f"Je bent ingeschreven: {activity.title}.")
    else:
        messages.info(request, f"Het is vol; je staat op de wachtlijst voor {activity.title}. Komt er plek vrij, dan hoor je het.")
    if request.POST.get("from") == "start":
        return redirect("start")
    return _back_to(activity)


@require_POST
@volunteer_required
def activity_cancel(request, activity_id):
    blocked = limits.limited(request, limits.WRITE)
    if blocked:
        return blocked
    activity = get_object_or_404(Activity, pk=activity_id)
    try:
        if activities.cancel(activity, request.user):
            messages.success(request, f"Je bent afgemeld voor {activity.title}.")
    except activities.Closed:
        messages.error(request, "Deze activiteit is al geweest.")
    return _back_to(activity)


# --- Backstage: klaarzetten --------------------------------------------------


@org_required
def activity_admin(request):
    form = ActivityForm(request.POST or None, initial={"announce": True})
    if request.method == "POST" and form.is_valid():
        if limits.room_left(request, _upcoming().count(), MAX_UPCOMING, "komende activiteiten"):
            activity = form.save(commit=False)
            activity.created_by = request.user
            activity.save()
            told = activities.announce_new(activity, request.user) if form.cleaned_data.get("announce") else 0
            record_event("festival.activity_created", target=activity, details={"needed": activity.needed, "told": told})
            messages.success(
                request,
                f"{activity.title} staat open voor inschrijving."
                + (f" {told} vrijwilliger{'s' if told != 1 else ''} kreeg een melding." if told else ""),
            )
            return redirect("festival_activity", activity.pk)
    past = Activity.objects.filter(date__lt=timezone.localdate()).order_by("-date")[:10]
    return render(
        request,
        "festival/activity_admin.html",
        {"form": form, "items": _with_people(_upcoming()[:MAX_UPCOMING]), "past": _with_people(past)},
    )


@org_required
def activity_detail(request, activity_id):
    activity = get_object_or_404(Activity, pk=activity_id)
    form = ActivityForm(request.POST or None, instance=activity)
    if request.method == "POST" and form.is_valid():
        activities.save_changes(form, request.user)
        record_event("festival.activity_changed", target=activity, details={"needed": activity.needed})
        messages.success(request, "De activiteit is bijgewerkt.")
        return redirect("festival_activity", activity.pk)
    # Een afgekeurd formulier heeft het object al veranderd; de kop en de
    # lijsten tonen wat er echt is opgeslagen.
    (shown,) = _with_people(Activity.objects.filter(pk=activity.pk))
    return render(request, "festival/activity_detail.html", {"activity": shown, "form": form})


@require_POST
@org_required
def activity_delete(request, activity_id):
    activity = get_object_or_404(Activity, pk=activity_id)
    record_event("festival.activity_deleted", target=activity, details={"signups": activity.signups.count()})
    activities.call_off(activity)
    messages.success(request, "De activiteit is weggehaald; wie zich had ingeschreven, krijgt bericht.")
    return redirect("festival_activities")


@require_POST
@org_required
def activity_signup_remove(request, signup_id):
    signup = get_object_or_404(ActivitySignup.objects.select_related("activity", "volunteer"), pk=signup_id)
    activity = signup.activity
    try:
        if activities.cancel(activity, signup.volunteer, actor=request.user):
            record_event("festival.activity_signup_removed", target=activity, details={"volunteer": signup.volunteer_id})
            messages.success(request, f"{signup.volunteer} is afgemeld.")
    except activities.Closed:
        messages.error(request, "Deze activiteit is al geweest.")
    return redirect("festival_activity", activity.pk)
