"""Het draaiboek: per dag wat er op welk tijdstip gebeurt, waar, en wie het doet.

De organisatie zet de regels klaar en vinkt ze op de dag zelf af. De optredens
en aankomsten uit de module Bands staan er vanzelf tussen, zodat een tijd maar
op één plek wordt bijgehouden.

Een festivaldag loopt door tot na middernacht: alles vóór 05:00 hoort bij de
nacht van de dag ervoor en staat dus achteraan (01:00 komt na 23:00).
"""

from dataclasses import dataclass
from datetime import time, timedelta

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import limits, sharing, shots
from .access import org_required
from .forms import RunItemForm
from .models import Act, Edition, EventDay, RunItem
from .shortcuts import NEW_IDS, no_edition, wanted

DAY_STARTS = 5 * 60  # minuten na middernacht


def clock_key(value):
    """Minuten sinds het begin van de festivaldag (05:00)."""
    return (value.hour * 60 + value.minute - DAY_STARTS) % 1440


def festival_now(now=None):
    """(festivaldag, minuten sinds 05:00) voor dit moment. Om 01:30 is het nog
    de festivaldag van gisteren."""
    now = timezone.localtime(now)
    day = now.date()
    if now.hour * 60 + now.minute < DAY_STARTS:
        day -= timedelta(days=1)
    return day, clock_key(now.time())


@dataclass
class Row:
    start: time
    title: str
    end: time | None = None
    location: str = ""
    owner: object = None
    note: str = ""
    item: RunItem | None = None
    act: Act | None = None
    state: str = ""
    marker: bool = False  # de streep "Nu" staat vóór deze regel
    kind: str = ""
    arrival: bool = False
    photographer: object = None


# De tabbladen van Showdagen die uit het draaiboek komen: de waarde van
# ?soort= met de titel en de soort regel die er nieuw bij komt.
VIEWS = {
    "": ("Draaiboek", RunItem.Kind.CREW),
    "programma": ("Programma", RunItem.Kind.PROGRAMME),
    "shots": ("Shots en effecten", RunItem.Kind.SHOT),
}
VIEW_OF_KIND = {RunItem.Kind.PROGRAMME: "programma", RunItem.Kind.SHOT: "shots"}


def tab_for(kind, asked):
    """Het tabblad waar je na een wijziging terugkomt: waar je was, als de
    regel daar te zien is, anders het tabblad van zijn soort."""
    own = VIEW_OF_KIND.get(kind, "")
    return asked if asked in ("", own) else own


def in_view(row, view):
    """Het draaiboek toont alles. Het programma is wat een bezoeker meemaakt:
    de optredens en de programmaregels. Shots zijn alleen de shots."""
    if view == "programma":
        return (row.act is not None and not row.arrival) or row.kind == RunItem.Kind.PROGRAMME
    if view == "shots":
        return row.kind == RunItem.Kind.SHOT
    return True


def rows_for(day):
    """Alle regels van een dag in volgorde: de eigen regels van het draaiboek
    en, uit Bands, per act de aankomst en het optreden."""
    rows = [
        Row(
            start=item.start_time, end=item.end_time, title=item.title,
            location=item.location, owner=item.owner, note=item.note, item=item,
            kind=item.kind, photographer=item.photographer,
        )
        for item in RunItem.objects.filter(event_day=day).select_related("owner", "done_by", "photographer")
    ]
    for act in Act.objects.filter(event_day=day).select_related("host"):
        if act.arrival_time:
            rows.append(
                Row(
                    start=act.arrival_time, title=f"Aankomst {act.name}", owner=act.host, act=act,
                    arrival=True,
                )
            )
        if act.start_time:
            rows.append(
                Row(
                    start=act.start_time, end=act.end_time, title=act.name,
                    location=act.stage, owner=act.host, act=act,
                )
            )
    rows.sort(key=lambda row: (clock_key(row.start), row.title.casefold()))
    return rows


def mark_states(rows, now_key):
    """Zet per regel of hij voorbij is, nu loopt of nog komt. Een regel zonder
    eindtijd loopt tot de volgende begint."""
    starts = [clock_key(row.start) for row in rows]
    marked = False
    for index, row in enumerate(rows):
        start = starts[index]
        end = clock_key(row.end) if row.end else None
        if end is None or end <= start:
            end = next((later for later in starts[index + 1:] if later > start), start)
        if now_key < start:
            row.state = "straks"
        elif now_key < end:
            row.state = "nu"
        else:
            row.state = "voorbij"
        if not marked and row.state != "voorbij":
            row.marker = marked = True
    return marked


def pick_day(days, requested, today):
    """De gevraagde dag, anders vandaag, anders de eerstvolgende showdag."""
    if not days:
        return None
    by_id = {str(day.pk): day for day in days}
    if requested in by_id:
        return by_id[requested]
    shows = [day for day in days if day.kind == EventDay.Kind.SHOW]
    for candidates in (
        [day for day in days if day.date == today],
        [day for day in shows if day.date >= today],
        shows,
    ):
        if candidates:
            return candidates[0]
    return days[0]


def previous_source(day):
    """De dag met dezelfde naam uit een andere editie (de meest recente) waar een draaiboek van
    is, om over te nemen."""
    return (
        EventDay.objects.filter(name__iexact=day.name, run_items__isnull=False)
        .exclude(edition=day.edition)
        .select_related("edition")
        .order_by("-date")
        .distinct()
        .first()
    )


def _to_day(day, anchor="", mine=False, view=""):
    url = f"{reverse('festival_runsheet')}?dag={day.pk}"
    if view in VIEWS and view:
        url += f"&soort={view}"
    if mine:
        url += "&wie=mij"
    return redirect(url + (f"#{anchor}" if anchor else ""))


@org_required
def runsheet(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    today, now_key = festival_now()
    days = list(edition.days.all())
    day = pick_day(days, request.GET.get("dag", ""), today)
    mine = request.GET.get("wie") == "mij"
    view = request.GET.get("soort", "")
    if view not in VIEWS:
        view = ""
    title, new_kind = VIEWS[view]

    form = None
    if day:
        form = RunItemForm(
            request.POST or None,
            edition=edition,
            initial={"event_day": day, "kind": new_kind},
            auto_id=NEW_IDS,
        )
    if request.method == "POST" and form is not None:
        if form.is_valid():
            target = form.cleaned_data["event_day"]
            if limits.room_left(
                request, target.run_items.count(), limits.MAX_RUN_ITEMS_PER_DAY, "regels"
            ):
                item = form.save(commit=False)
                item.edition = edition
                item.created_by = request.user
                item.save()
                shots.after_save(item, request.user)
                return _to_day(target, f"regel-{item.pk}", view=tab_for(item.kind, view))
            return _to_day(target, view=view)

    rows, is_today, all_past = [], False, False
    if day:
        rows = [row for row in rows_for(day) if in_view(row, view)]
        is_today = day.date == today
        if is_today:
            all_past = bool(rows) and not mark_states(rows, now_key)
    own = [row.item for row in rows if row.item]
    shown = [row for row in rows if request.user in (row.owner, row.photographer)] if mine else rows
    has_now = is_today and bool(shown)
    if has_now and mine:
        # De streep "Nu" hoort bij wat er op het scherm staat: de eerste van
        # mijn regels die nog niet voorbij is.
        for row in rows:
            row.marker = False
        upcoming = next((row for row in shown if row.state != "voorbij"), None)
        if upcoming:
            upcoming.marker = True
        all_past = upcoming is None
    return render(
        request,
        "festival/runsheet.html",
        {
            "edition": edition,
            "days": days,
            "day": day,
            "view": view,
            "view_title": title,
            "view_query": f"&soort={view}" if view else "",
            "rows": shown,
            "has_rows": bool(rows),
            "mine": mine,
            "is_today": is_today,
            "all_past": all_past and bool(shown),
            "has_now": has_now,
            "now": timezone.localtime(),
            "own_total": len(own),
            "own_done": sum(1 for item in own if item.done),
            "source": previous_source(day) if day and not own and not view else None,
            "form": form,
            "shares": sharing.cards(request, edition),
        },
    )


@org_required
def run_item_edit(request, item_id):
    item = get_object_or_404(RunItem.objects.select_related("event_day"), pk=item_id)
    form = RunItemForm(request.POST or None, instance=item, edition=item.edition)
    # Het tabblad en het filter waar je vandaan kwam, staan in het adres.
    asked = request.GET.get("soort", "")
    if asked not in VIEWS:
        asked = ""
    mine = request.GET.get("wie") == "mij"
    before = shots.snapshot(item)
    if request.method == "POST" and form.is_valid():
        item = form.save()
        shots.after_save(item, request.user, before)
        messages.success(request, "De regel is bijgewerkt.")
        return _to_day(
            item.event_day, f"regel-{item.pk}", mine, view=tab_for(item.kind, asked)
        )
    return render(
        request,
        "festival/run_item_edit.html",
        {
            "form": form,
            "item": item,
            "view": asked,
            "mine": mine,
            "view_title": VIEWS[asked][0],
            "back_query": f"?dag={item.event_day_id}" + (f"&soort={asked}" if asked else "") + ("&wie=mij" if mine else ""),
        },
    )


@require_POST
@org_required
def run_item_toggle(request, item_id):
    item = get_object_or_404(RunItem.objects.select_related("event_day"), pk=item_id)
    want = wanted(request, item.done)
    if want != item.done:
        item.set_done(want, request.user)
        item.save(update_fields=["done", "done_by", "done_at"])
    return _to_day(
        item.event_day, f"regel-{item.pk}", request.POST.get("wie") == "mij",
        view=request.POST.get("soort", ""),
    )


@require_POST
@org_required
def run_item_delete(request, item_id):
    item = get_object_or_404(RunItem.objects.select_related("event_day"), pk=item_id)
    day, title = item.event_day, item.title
    view = tab_for(item.kind, request.POST.get("soort", ""))
    shots.before_delete(item, request.user)
    item.delete()
    messages.success(request, f"Verwijderd: {title}")
    return _to_day(day, mine=request.POST.get("wie") == "mij", view=view)


@require_POST
@org_required
def run_copy(request, day_id):
    """Neemt het draaiboek van dezelfde dag uit een eerdere editie over, met
    alles weer open. Alleen in een dag die nog leeg is."""
    day = get_object_or_404(EventDay, pk=day_id)
    source = previous_source(day)
    if day.run_items.exists() or source is None:
        messages.error(request, "Hier valt niets over te nemen.")
        return _to_day(day)
    copies = RunItem.objects.bulk_create(
        RunItem(
            edition=day.edition, event_day=day, start_time=item.start_time,
            end_time=item.end_time, title=item.title, location=item.location,
            owner=item.owner, note=item.note, kind=item.kind, priority=item.priority,
            created_by=request.user,
        )
        for item in source.run_items.all()[: limits.MAX_RUN_ITEMS_PER_DAY]
    )
    count = len(copies)
    messages.success(
        request,
        f"{count} regel{'' if count == 1 else 's'} overgenomen uit {source.edition}. Loop de tijden na.",
    )
    return _to_day(day)
