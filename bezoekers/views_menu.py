"""Het beheer van de menukaart per punt op de kaart (bezoekers/menu.py)."""

from django.contrib import messages
from django.db import transaction
from django.core.exceptions import ValidationError
from django.db.models import Max
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from festival import ai
from festival.access import org_required
from uren import rate_limits
from uren.audit import record_event

from . import content, menu
from .forms import MenuItemEditForm, MenuItemForm, MenuUploadForm
from .models import MenuItem, Poi


def _poi(poi_id):
    return get_object_or_404(Poi, pk=poi_id, edition__is_current=True)


def _to_menu(poi, anchor=""):
    response = redirect("bezoekers_menu", poi.pk)
    if anchor:
        response["Location"] += f"#{anchor}"
    return response


def _changed(poi, what, count=1):
    """De kaart is aangepast. Staat het punt al in de app, dan komt dat in het
    auditlog: wat er gebeurde en hoeveel regels, niet de tekst."""
    if poi.active and content.visible_map(poi.edition).exists():
        record_event(
            "bezoekers.public_changed",
            target=poi,
            details={"what": "menukaart", "name": poi.name, "fields": [what], "count": count},
        )
    content.changed()


def _next_position(poi):
    return (poi.menu_items.aggregate(last=Max("position"))["last"] or 0) + 1


def _room(poi):
    return poi.menu_items.count() < menu.MAX_ITEMS_PER_POI


FULL = f"Er passen hoogstens {menu.MAX_ITEMS_PER_POI} regels op één kaart."


@org_required
def menu_page(request, poi_id):
    poi = _poi(poi_id)
    form = MenuItemForm(request.POST or None, prefix="regel")
    if request.method == "POST" and form.is_valid():
        if not _room(poi):
            form.add_error(None, FULL)
        else:
            item = form.save(commit=False)
            item.poi = poi
            item.position = _next_position(poi)
            item.save()
            _changed(poi, "toegevoegd")
            messages.success(request, f"Toegevoegd: {item.name}")
            return _to_menu(poi, "nieuw")
    if request.method == "POST":
        messages.error(request, "Niet toegevoegd. Kijk bij Regel toevoegen wat er nog moet.")
    return render(
        request,
        "bezoekers/menu.html",
        {
            "poi": poi,
            "items": list(poi.menu_items.all()),
            "form": form,
            "upload": MenuUploadForm(prefix="kaart"),
            "ai_enabled": ai.enabled(),
            "public": poi.active and content.visible_map(poi.edition).exists(),
        },
    )


@org_required
def menu_item(request, item_id):
    item = get_object_or_404(MenuItem.objects.select_related("poi"), pk=item_id, poi__edition__is_current=True)
    form = MenuItemEditForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        form.save()
        if form.changed_data:
            _changed(item.poi, "aangepast")
        messages.success(request, "De regel is bijgewerkt.")
        return _to_menu(item.poi)
    return render(request, "bezoekers/menu_item.html", {"form": form, "item": item, "poi": item.poi})


@require_POST
@org_required
def menu_item_delete(request, item_id):
    item = get_object_or_404(MenuItem.objects.select_related("poi"), pk=item_id, poi__edition__is_current=True)
    poi, name = item.poi, item.name
    item.delete()
    _changed(poi, "weggehaald")
    messages.success(request, f"Weggehaald: {name}")
    return _to_menu(poi)


@require_POST
@org_required
def menu_clear(request, poi_id):
    poi = _poi(poi_id)
    removed = poi.menu_items.all().delete()[0]
    if removed:
        _changed(poi, "leeggemaakt", removed)
    messages.success(request, "De menukaart is leeg.")
    return _to_menu(poi)


@require_POST
@org_required
def menu_read(request, poi_id):
    """Laat de AI-dienst een geüploade menukaart lezen en toont wat hij vond
    als voorstel. Hier wordt niets opgeslagen, ook het bestand niet: pas wat
    iemand aanvinkt en bevestigt, komt op de kaart (``menu_import``)."""
    poi = _poi(poi_id)
    if not ai.enabled():
        messages.error(request, "De AI-koppeling staat nog niet aan.")
        return _to_menu(poi, "uitlezen")
    form = MenuUploadForm(request.POST, request.FILES, prefix="kaart")
    if not form.is_valid():
        messages.error(request, "Kies eerst een bestand met de menukaart.")
        return _to_menu(poi, "uitlezen")
    try:
        files, text = menu.read_file(form.cleaned_data["file"])
    except ValidationError as error:
        messages.error(request, error.messages[0])
        return _to_menu(poi, "uitlezen")
    if not rate_limits.hit(rate_limits.AI_CALL, f"account:{request.user.pk}")[0]:
        messages.error(request, "Je hebt dit uur al vaak iets laten uitlezen. Probeer het later opnieuw.")
        return _to_menu(poi, "uitlezen")
    try:
        found = ai.read_menu(files, text)
    except ai.AIError as error:
        messages.error(request, str(error))
        return _to_menu(poi, "uitlezen")
    # Alleen aantallen in het auditlog, niet wat er op de kaart staat.
    record_event("bezoekers.menu_read", target=poi, details={"name": poi.name, "found": len(found)})
    existing = {name.casefold() for name in poi.menu_items.values_list("name", flat=True)}
    rows = []
    for index, row in enumerate(found):
        check = MenuItemForm(row)
        if not check.is_valid():
            # Een prijs die geen getal is, is geen reden om de regel te laten vallen.
            row = {**row, "price": ""}
            check = MenuItemForm(row)
            if not check.is_valid():
                continue
        rows.append(
            {
                **row,
                "index": index,
                "price": check.cleaned_data["price"],
                "known": check.cleaned_data["name"].casefold() in existing,
            }
        )
    if not rows:
        messages.warning(request, "Er is niets gevonden op deze kaart. Vul hem met de hand in of probeer een scherpere foto.")
        return _to_menu(poi, "uitlezen")
    return render(
        request,
        "bezoekers/menu_read.html",
        {"poi": poi, "rows": rows, "total": len(rows), "current": len(existing)},
    )


@require_POST
@org_required
def menu_import(request, poi_id):
    """Zet de aangevinkte voorstellen op de kaart. Elke regel gaat door
    hetzelfde formulier als een regel die je zelf intikt."""
    poi = _poi(poi_id)
    forms, seen = [], set()
    for index in request.POST.getlist("use")[: ai.MAX_MENU_ITEMS]:
        if not index.isdecimal() or len(index) > 3 or index in seen:
            continue
        seen.add(index)
        form = MenuItemForm(
            {
                name: request.POST.get(f"{name}-{index}", "")
                for name in ("name", "price", "note", "vegetarian", "alcohol_free")
            }
        )
        if form.is_valid():
            forms.append(form)
    if not forms:
        messages.warning(request, "Er is niets overgenomen.")
        return _to_menu(poi)
    replace = request.POST.get("replace") == "1"
    # Weghalen en toevoegen horen bij elkaar: gaat er iets mis, dan blijft de
    # oude kaart staan.
    with transaction.atomic():
        removed = poi.menu_items.all().delete()[0] if replace else 0
        # Wat er al staat komt er niet nog eens bij (zonder vervangen).
        names = {name.casefold() for name in poi.menu_items.values_list("name", flat=True)}
        position, added, skipped, full = _next_position(poi), 0, 0, False
        for form in forms:
            name = form.cleaned_data["name"].casefold()
            if name in names:
                skipped += 1
                continue
            if len(names) >= menu.MAX_ITEMS_PER_POI:
                full = True
                break
            item = form.save(commit=False)
            item.poi, item.position = poi, position
            item.save()
            names.add(name)
            position += 1
            added += 1
    if full:
        messages.warning(request, FULL)
    if added or removed:
        _changed(poi, "vervangen" if removed else "toegevoegd", added)
    text = "1 regel overgenomen." if added == 1 else f"{added} regels overgenomen."
    if skipped:
        text += f" {skipped} stond{'en' if skipped != 1 else ''} er al."
    messages.success(request, text) if added else messages.warning(request, text)
    return _to_menu(poi)
