"""Het beheer van de bezoekersapp: timetable, podia en plattegrond.

Voor de organisatie. Wat hier wordt klaargezet gaat via het inhoudspakket
(``bezoekers/content.py``) naar het publiek, dus elke wijziging eindigt met
``content.changed()``. Alles wat iets zichtbaar maakt voor het publiek, of het
weer weghaalt, komt in het auditlog.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from festival import limits
from festival.access import org_required
from festival.models import Act, Edition, EventDay
from festival.shortcuts import no_edition
from festival.views_runsheet import clock_key, pick_day
from uren.audit import record_event

from . import content, programme
from .forms import (
    ActAddForm,
    DayInfoForm,
    ListingForm,
    MapForm,
    PoiForm,
    PoiImportForm,
    StageForm,
    show_days,
)
from .images import ACT_SIDE, MAP_SIDE, jpeg_response, read_image
from .models import ActListing, DayInfo, Poi, SiteMap, Stage

MAX_STAGES = 30
MAX_POIS = 300
# Een act hier is ook een act bij Bands; dus hetzelfde plafond.
MAX_ACTS = limits.MAX_ACTS_PER_EDITION

# Elke schrijfactie telt mee voor een limiet per account, en een verzoek met
# een bestand voor de strengere uploadlimiet. Dat doet de toegangscontrole
# zelf (festival/access.py), voor elke view hieronder.


def _public_change(what, target, name, fields):
    """Iets wat het publiek al ziet is aangepast. In het auditlog staan de
    namen van de gewijzigde velden, niet de tekst zelf."""
    if fields:
        record_event(
            "bezoekers.public_changed",
            target=target,
            details={"what": what, "name": name, "fields": sorted(fields)},
        )


def _to_day(day, anchor=""):
    url = reverse("bezoekers_timetable")
    if day:
        url += f"?dag={day.pk}"
    return redirect(url + (f"#{anchor}" if anchor else ""))


def _listing(act):
    try:
        return act.listing
    except ActListing.DoesNotExist:
        return ActListing(act=act)


def _rows(acts, visible_ids):
    """Acts met hun plek in de timetable, in volgorde van optreden (wat na
    middernacht begint staat achteraan). ``visible`` volgt dezelfde regels als
    het pakket voor het publiek; ``published`` is alleen het vinkje."""
    rows = []
    for act in acts:
        listing = _listing(act)
        rows.append(
            {
                "act": act,
                "listing": listing,
                "published": bool(listing.pk and listing.published),
                "visible": act.pk in visible_ids,
            }
        )
    rows.sort(
        key=lambda row: (
            clock_key(row["act"].start_time) if row["act"].start_time else 10_000,
            row["act"].name.casefold(),
        )
    )
    return rows


# --- Timetable ---------------------------------------------------------------


@org_required
def timetable(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    days = list(show_days(edition))
    day = pick_day(days, request.GET.get("dag", ""), timezone.localdate())

    forms = {
        "act": ActAddForm(prefix="act", edition=edition, initial={"event_day": day}),
        "stage": StageForm(prefix="podium", edition=edition),
    }
    action = request.POST.get("action", "")
    if request.method == "POST" and action == "act":
        forms["act"] = form = ActAddForm(request.POST, prefix="act", edition=edition)
        if form.is_valid() and limits.room_left(
            request, Act.objects.filter(edition=edition).count(), MAX_ACTS, "acts"
        ):
            data = form.cleaned_data
            act = Act.objects.create(
                edition=edition,
                name=data["name"],
                event_day=data["event_day"],
                stage=data["stage"].name if data["stage"] else "",
                start_time=data["start_time"],
                end_time=data["end_time"],
                created_by=request.user,
            )
            ActListing.objects.create(act=act, stage=data["stage"], updated_by=request.user)
            messages.success(request, "Toegevoegd. Nog niet zichtbaar in de app.")
            return _to_day(data["event_day"] or day, f"act-{act.pk}")
    elif request.method == "POST" and action == "stage":
        forms["stage"] = form = StageForm(request.POST, prefix="podium", edition=edition)
        if form.is_valid() and limits.room_left(
            request, Stage.objects.filter(edition=edition).count(), MAX_STAGES, "podia"
        ):
            stage = form.save(commit=False)
            stage.edition = edition
            stage.save()
            content.changed()
            messages.success(request, "Het podium is toegevoegd.")
            return _to_day(day, "podia")

    acts = Act.objects.filter(edition=edition).select_related("listing__stage", "event_day")
    visible_ids = set(content.visible_listings(edition).values_list("act_id", flat=True))
    rows = _rows(acts.filter(event_day=day), visible_ids) if day else []
    loose = _rows(acts.exclude(event_day__in=days), visible_ids)
    info = DayInfo.objects.filter(event_day=day).first() if day else None
    return render(
        request,
        "bezoekers/timetable.html",
        {
            "edition": edition,
            "days": days,
            "day": day,
            "info": info,
            "day_visible": bool(info and info.published),
            "rows": rows,
            # Wat de knop "Alles zichtbaar" zou aanzetten.
            "hidden_total": sum(1 for row in rows if not row["published"] and row["act"].start_time),
            "loose": loose,
            "stages": Stage.objects.filter(edition=edition).select_related("poi"),
            "forms": forms,
            "open_form": action if request.method == "POST" else "",
            "can_seed": request.user.is_admin and programme.available_for(edition),
        },
    )


@require_POST
@org_required
def programme_seed(request):
    """Zet de onderdelen van de editie klaar als showdagen. Eventdagen
    aanmaken is aan beheerders, net als onder Inrichting."""
    if not request.user.is_admin:
        raise PermissionDenied
    edition = Edition.current()
    count = programme.seed(edition)
    if count:
        record_event(
            "bezoekers.programme_seeded", target=edition, details={"days": count}
        )
        content.changed()
        messages.success(
            request,
            f"{count} showdagen klaargezet en zichtbaar in de app. Loop de tijden na; "
            "acts zie je pas als je ze zichtbaar maakt.",
        )
    else:
        messages.error(request, "Er zijn al showdagen; er is niets toegevoegd.")
    return redirect("bezoekers_timetable")


@org_required
def listing_edit(request, act_id):
    act = get_object_or_404(Act.objects.select_related("event_day"), pk=act_id)
    listing = _listing(act)
    was_visible = bool(listing.pk and listing.published)
    form = ListingForm(request.POST or None, request.FILES or None, instance=listing, act=act)
    if request.method == "POST":
        photo = None
        if form.is_valid() and form.cleaned_data.get("photo"):
            try:
                photo = read_image(form.cleaned_data["photo"], ACT_SIDE)
            except ValidationError as exc:
                form.add_error("photo", exc.messages[0])
        if form.is_valid():
            listing = form.save(commit=False)
            if photo:
                listing.image, listing.image_hash = photo[0], photo[1]
            elif form.cleaned_data.get("remove_photo"):
                listing.image, listing.image_hash = b"", ""
            listing.updated_by = request.user
            listing.save()
            form.save_act()
            if listing.published != was_visible:
                record_event(
                    "bezoekers.act_visibility",
                    target=act,
                    details={"name": act.name, "visible": listing.published},
                )
            elif was_visible:
                changed = set(form.changed_data) - {"published", "remove_photo"}
                if photo or form.cleaned_data.get("remove_photo"):
                    changed.add("photo")
                _public_change("act", act, act.name, changed)
            content.changed()
            messages.success(request, "Opgeslagen.")
            return _to_day(act.event_day, f"act-{act.pk}")
    return render(
        request,
        "bezoekers/listing_edit.html",
        {"form": form, "act": act, "listing": listing},
    )


@require_GET
@org_required
def listing_image(request, act_id, image_hash):
    listing = get_object_or_404(ActListing, act_id=act_id, image_hash=image_hash)
    return jpeg_response(listing.image)


@require_POST
@org_required
def day_publish(request, day_id):
    """Zet in één keer alle acts van een dag zichtbaar. Acts zonder begintijd
    blijven verborgen: die vallen niet in te delen."""
    day = get_object_or_404(EventDay, pk=day_id, kind=EventDay.Kind.SHOW)
    names = []
    for act in Act.objects.filter(event_day=day, start_time__isnull=False).select_related("listing"):
        listing = _listing(act)
        if not listing.published:
            listing.published = True
            listing.updated_by = request.user
            listing.save()
            names.append(act.name)
    count = len(names)
    if count:
        record_event(
            "bezoekers.day_acts_published",
            target=day,
            details={"day": day.name, "acts": names},
        )
    content.changed()
    messages.success(
        request,
        f"{count} act{'' if count == 1 else 's'} zichtbaar gemaakt." if count else "Alles stond al zichtbaar.",
    )
    return _to_day(day)


@org_required
def day_edit(request, day_id):
    day = get_object_or_404(EventDay, pk=day_id, kind=EventDay.Kind.SHOW)
    info = DayInfo.objects.filter(event_day=day).first() or DayInfo(event_day=day)
    was_visible = bool(info.pk and info.published)
    form = DayInfoForm(request.POST or None, instance=info)
    if request.method == "POST" and form.is_valid():
        info = form.save()
        if info.published != was_visible:
            record_event(
                "bezoekers.day_visibility",
                target=day,
                details={"day": day.name, "visible": info.published},
            )
        elif was_visible:
            _public_change("dag", day, day.name, set(form.changed_data) - {"published"})
        content.changed()
        messages.success(request, "De dag is bijgewerkt.")
        return _to_day(day)
    return render(request, "bezoekers/day_edit.html", {"form": form, "day": day})


@org_required
def stage_edit(request, stage_id):
    stage = get_object_or_404(Stage, pk=stage_id)
    form = StageForm(request.POST or None, instance=stage, edition=stage.edition)
    if request.method == "POST" and form.is_valid():
        old = Stage.objects.get(pk=stage.pk).name
        stage = form.save()
        if stage.name != old:
            # Bij Bands staat het podium als tekst; die volgt de nieuwe naam.
            Act.objects.filter(listing__stage=stage).update(stage=stage.name)
        if content.visible_listings(stage.edition).filter(stage=stage).exists():
            _public_change("podium", stage, stage.name, set(form.changed_data))
        content.changed()
        messages.success(request, "Het podium is bijgewerkt.")
        return _to_day(None, "podia")
    return render(request, "bezoekers/stage_edit.html", {"form": form, "stage": stage})


@require_POST
@org_required
def stage_delete(request, stage_id):
    stage = get_object_or_404(Stage, pk=stage_id)
    name = stage.name
    record_event(
        "bezoekers.stage_deleted",
        target=stage,
        details={"name": name, "acts": stage.listings.count()},
    )
    stage.delete()
    content.changed()
    messages.success(request, f"Verwijderd: {name}")
    return _to_day(None, "podia")


# --- Plattegrond -------------------------------------------------------------


@org_required
def site_map(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    current = SiteMap.objects.filter(edition=edition).defer("image").first()
    forms = {
        "map": MapForm(prefix="kaart"),
        "poi": PoiForm(prefix="punt"),
        "import": PoiImportForm(prefix="punten"),
    }
    action = request.POST.get("action", "")
    if request.method == "POST" and action == "map":
        forms["map"] = form = MapForm(request.POST, request.FILES, prefix="kaart")
        if form.is_valid():
            try:
                data, image_hash, width, height = read_image(form.cleaned_data["image"], MAP_SIDE)
            except ValidationError as exc:
                form.add_error("image", exc.messages[0])
            else:
                # Een nieuwe kaart begint weer verborgen: eerst nakijken of de
                # punten nog kloppen, dan zichtbaar maken.
                site, _ = SiteMap.objects.update_or_create(
                    edition=edition,
                    defaults={
                        "image": data, "image_hash": image_hash, "width": width,
                        "height": height, "uploaded_by": request.user,
                        "published": False,
                    },
                )
                record_event(
                    "bezoekers.map_uploaded",
                    target=site,
                    details={"edition": edition.name, "replaced": bool(current)},
                )
                content.changed()
                messages.success(
                    request,
                    "De plattegrond staat erin. Het publiek ziet haar pas als je haar zichtbaar maakt.",
                )
                return redirect("bezoekers_map")
    elif request.method == "POST" and action == "poi":
        forms["poi"] = form = PoiForm(request.POST, prefix="punt")
        if form.is_valid() and limits.room_left(
            request, Poi.objects.filter(edition=edition).count(), MAX_POIS, "punten"
        ):
            poi = form.save(commit=False)
            poi.edition = edition
            poi.save()
            if poi.active and current and current.published:
                _public_change("punt", poi, poi.name, {"nieuw"})
            content.changed()
            messages.success(request, f"Toegevoegd: {poi.name}")
            return redirect(reverse("bezoekers_map") + f"#punt-{poi.pk}")

    pois = list(Poi.objects.filter(edition=edition))
    groups = []
    for value, label in Poi.Category.choices:
        items = [poi for poi in pois if poi.category == value]
        if items:
            groups.append({"label": label, "pois": items})
    return render(
        request,
        "bezoekers/map.html",
        {
            "edition": edition,
            "site_map": current,
            "pois": pois,
            "groups": groups,
            "forms": forms,
            "open_form": action if request.method == "POST" else "",
        },
    )


@require_POST
@org_required
def site_map_visibility(request):
    """Maakt de plattegrond met haar punten zichtbaar voor het publiek, of
    haalt haar weer weg."""
    site = get_object_or_404(SiteMap, edition__is_current=True)
    site.published = request.POST.get("visible") == "1"
    site.save(update_fields=["published"])
    record_event(
        "bezoekers.map_visibility",
        target=site,
        details={"edition": site.edition.name, "visible": site.published},
    )
    content.changed()
    messages.success(
        request,
        "De plattegrond is zichtbaar in de app." if site.published else "De plattegrond is verborgen.",
    )
    return redirect("bezoekers_map")


@require_POST
@org_required
def poi_import(request):
    """Zet een lijst punten uit een bestand op de kaart. Alles of niets: bij
    een fout in het bestand komt er geen enkel punt bij."""
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    form = PoiImportForm(request.POST, request.FILES, prefix="punten")
    if not form.is_valid():
        messages.error(request, form.errors["file"][0])
        return redirect("bezoekers_map")
    present = Poi.objects.filter(edition=edition)
    seen = {(poi.name.casefold(), poi.category, poi.x, poi.y) for poi in present}
    new = []
    for point in form.cleaned_data["file"]:
        key = (point["name"].casefold(), point["category"], point["x"], point["y"])
        if key in seen:
            continue  # staat er al, of twee keer in het bestand
        seen.add(key)
        new.append(
            Poi(edition=edition, **{name: point[name] for name in ("name", "category", "x", "y", "description", "active")})
        )
    skipped = len(form.cleaned_data["file"]) - len(new)
    if present.count() + len(new) > MAX_POIS:
        messages.error(request, f"Hier passen hoogstens {MAX_POIS} punten.")
        return redirect("bezoekers_map")
    Poi.objects.bulk_create(new)
    if new:
        record_event(
            "bezoekers.pois_imported",
            target=edition,
            details={"added": len(new), "skipped": skipped},
        )
        content.changed()
    messages.success(
        request,
        f"{len(new)} punt{'' if len(new) == 1 else 'en'} toegevoegd"
        + (f", {skipped} stond{'' if skipped == 1 else 'en'} er al." if skipped else "."),
    )
    return redirect("bezoekers_map")


@require_GET
@org_required
def site_map_image(request, image_hash):
    # Op hash en niet op "huidige editie": een punt van een eerdere editie
    # toont bij het aanpassen de kaart van die editie.
    site = get_object_or_404(SiteMap, image_hash=image_hash)
    return jpeg_response(site.image)


@org_required
def poi_edit(request, poi_id):
    poi = get_object_or_404(Poi, pk=poi_id)
    was_active = poi.active
    form = PoiForm(request.POST or None, instance=poi)
    if request.method == "POST" and form.is_valid():
        poi = form.save()
        if (was_active or poi.active) and content.visible_map(poi.edition).exists():
            _public_change("punt", poi, poi.name, set(form.changed_data))
        content.changed()
        messages.success(request, "Het punt is bijgewerkt.")
        return redirect(reverse("bezoekers_map") + f"#punt-{poi.pk}")
    site = SiteMap.objects.filter(edition=poi.edition).defer("image").first()
    others = Poi.objects.filter(edition=poi.edition).exclude(pk=poi.pk)
    return render(
        request,
        "bezoekers/poi_edit.html",
        {"form": form, "poi": poi, "site_map": site, "pois": others},
    )


@require_POST
@org_required
def poi_delete(request, poi_id):
    poi = get_object_or_404(Poi, pk=poi_id)
    name = poi.name
    record_event(
        "bezoekers.poi_deleted",
        target=poi,
        details={"name": name, "category": poi.category},
    )
    poi.delete()
    content.changed()
    messages.success(request, f"Verwijderd: {name}")
    return redirect("bezoekers_map")
