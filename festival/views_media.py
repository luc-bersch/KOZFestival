"""Shots voor fotografen (``festival/shots.py``): de lijst, zelf oppakken en
afvinken. Voor wie de module Media heeft; de organisatie mag hier ook bij."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import shots
from .access import is_org_member, media_required
from .models import Edition, RunItem
from .shortcuts import no_edition, wanted

FILTERS = {"mij": "Van mij", "vrij": "Nog vrij", "alles": "Alles"}


def _back(request, item=None):
    show = request.POST.get("toon", "")
    query = f"?toon={show}" if show in FILTERS else ""
    return redirect(f"{reverse('festival_media_shots')}{query}" + (f"#shot-{item.pk}" if item else ""))


def _shot(item_id):
    return get_object_or_404(
        RunItem.objects.select_related("event_day", "photographer"),
        pk=item_id,
        kind=RunItem.Kind.SHOT,
        edition__is_current=True,
    )


@media_required
def media_shots(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    items = list(
        RunItem.objects.filter(edition=edition, kind=RunItem.Kind.SHOT)
        .select_related("event_day", "photographer")
        .order_by("event_day__date", "start_time", "title")
    )
    mine = [item for item in items if item.photographer_id == request.user.pk]
    show = request.GET.get("toon", "")
    if show not in FILTERS:
        show = "mij" if mine else "alles"
    if show == "mij":
        shown = mine
    elif show == "vrij":
        shown = [item for item in items if item.is_free]
    else:
        shown = items
    days = {}
    for item in sorted(shown, key=lambda item: (item.event_day.date, item.start_time, shots.PRIORITY_ORDER[item.priority])):
        item.is_mine = item.photographer_id == request.user.pk
        days.setdefault(item.event_day, []).append(item)
    return render(
        request,
        "festival/media_shots.html",
        {
            "edition": edition,
            "days": [{"day": day, "items": found} for day, found in days.items()],
            "show": show,
            "filters": FILTERS.items(),
            "total": len(items),
            "mine_total": len(mine),
            "mine_done": sum(1 for item in mine if item.done),
            "is_org": is_org_member(request.user),
        },
    )


@require_POST
@media_required
def media_shot_take(request, item_id):
    """Een vrij shot oppakken, of een eigen shot teruggeven."""
    item = _shot(item_id)
    if request.POST.get("actie") == "terug":
        if item.done:
            messages.error(request, "Dit shot is al afgevinkt. Haal eerst het vinkje weg.")
        elif item.photographer_id == request.user.pk:
            item.photographer = None
            item.save(update_fields=["photographer"])
            messages.success(request, f"Teruggegeven: {item.title}")
    elif item.is_free:
        item.photographer = request.user
        item.save(update_fields=["photographer"])
        messages.success(request, f"Op jouw naam: {item.title}")
    elif item.photographer_id != request.user.pk:
        messages.error(request, f"{item.title} is al opgepakt door {item.taken_by}.")
    return _back(request, item)


@require_POST
@media_required
def media_shot_done(request, item_id):
    """Afvinken kan wie het shot heeft, en de organisatie."""
    item = _shot(item_id)
    if item.photographer_id != request.user.pk and not is_org_member(request.user):
        messages.error(request, "Dit shot staat niet op jouw naam.")
        return _back(request, item)
    want = wanted(request, item.done)
    if want != item.done:
        item.set_done(want, request.user)
        item.save(update_fields=["done", "done_by", "done_at"])
    return _back(request, item)
