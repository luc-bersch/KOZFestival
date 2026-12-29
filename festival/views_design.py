"""Vormgeving: de bestellijst voor drukwerk en de ontwerpen (docs/VORMGEVING.md).

Op Backstage, voor de organisatie en voor wie de module Vormgeving heeft (de
vormgever). Per regel: wat, formaat, aantal, materiaal, deadline en de
bestandsnaam waarmee TVE het bestand aan de bestelling koppelt. Met het vinkje
*ontwerp nodig* en een soort ontwerp maakt de app het bestand zelf, op het
moment dat iemand het opvraagt: niets wordt bewaard, dus een aangepaste regel
geeft meteen een aangepast bestand.
"""

import zipfile

from django.contrib import messages
from django.db.models import Case, IntegerField, Value, When
from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_POST

from uren.audit import record_event

from . import limits
from .access import design_required
from .contact_import import ImportProblem
from .drukwerk import naming, orders
from .forms import PrintItemForm
from .models import Act, Edition, PrintItem
from .shortcuts import NEW_IDS, back, no_edition, search_term, wanted
from .views_runsheet import clock_key

FILTERS = {
    "": "Alles",
    "ontwerp": "Ontwerp nodig",
    "kan_starten": "Kan starten",
    "niet_starten": "Kan niet starten",
    "gereed": "Gereed",
    "besteld": "Besteld",
    "letop": "Let op",
}
STATUS_RANK = Case(
    When(status=PrintItem.Status.READY, then=Value(0)),
    When(status=PrintItem.Status.BLOCKED, then=Value(1)),
    When(status=PrintItem.Status.DONE, then=Value(2)),
    default=Value(3),
    output_field=IntegerField(),
)


def _items(edition):
    return PrintItem.objects.filter(edition=edition).select_related("event_day")


@design_required
def design_list(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    form = PrintItemForm(request.POST or None, edition=edition, auto_id=NEW_IDS)
    if request.method == "POST" and form.is_valid():
        if limits.room_left(
            request, PrintItem.objects.filter(edition=edition).count(), limits.MAX_PRINT_ITEMS, "regels"
        ):
            item = form.save(commit=False)
            item.edition = edition
            item.created_by = request.user
            if not item.template:
                item.template, item.icon, title, content = orders.suggest(item.name, item.note)
                item.title = item.title or title
                item.content = item.content or content
            item.save()
            messages.success(request, f"Toegevoegd: {item.name}")
        return back(request, "festival_design")

    everything = list(_items(edition))
    chosen = request.GET.get("toon", "")
    if chosen not in FILTERS:
        chosen = ""
    query = search_term(request).casefold()
    shown = everything
    if chosen == "ontwerp":
        shown = [i for i in shown if i.design_needed]
    elif chosen == "letop":
        shown = [i for i in shown if i.filename_problems]
    elif chosen:
        shown = [i for i in shown if i.status == chosen]
    if query:
        shown = [
            i for i in shown
            if query in f"{i.name} {i.group} {i.effective_filename} {i.note}".casefold()
        ]
    groups = {}
    for item in shown:
        groups.setdefault(item.group or "Zonder onderdeel", []).append(item)
    counts = {
        "": len(everything),
        "ontwerp": sum(1 for i in everything if i.design_needed),
        "letop": sum(1 for i in everything if i.filename_problems),
        **{s: sum(1 for i in everything if i.status == s) for s in PrintItem.Status.values},
    }
    renderable = [i for i in everything if i.design_needed and i.can_render]
    big = orders.too_big(everything)
    return render(
        request,
        "festival/design_list.html",
        {
            "edition": edition,
            "form": form,
            "groups": sorted(groups.items(), key=lambda pair: (pair[0] == "Zonder onderdeel", pair[0].casefold())),
            "filters": [(key, label, counts.get(key, 0)) for key, label in FILTERS.items()],
            "chosen": chosen,
            "query": search_term(request),
            "total": len(everything),
            "renderable": len(renderable),
            "big": big,
            "scale": orders.order_scale(everything),
            "statuses": PrintItem.Status.choices,
        },
    )


@design_required
def design_edit(request, item_id):
    item = get_object_or_404(PrintItem.objects.select_related("edition"), pk=item_id)
    form = PrintItemForm(request.POST or None, instance=item, edition=item.edition)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "De regel is bijgewerkt.")
        return back(request, "festival_design")
    return render(
        request,
        "festival/design_edit.html",
        {
            "form": form,
            "item": item,
            "files": orders.files_for(item),
            "auto_filename": item.auto_filename,
        },
    )


@require_POST
@design_required
def design_toggle(request, item_id):
    """Het vinkje *ontwerp nodig*."""
    item = get_object_or_404(PrintItem, pk=item_id)
    want = wanted(request, item.design_needed)
    if want != item.design_needed:
        item.design_needed = want
        item.save(update_fields=["design_needed", "updated_at"])
    return back(request, "festival_design")


@require_POST
@design_required
def design_status(request, item_id):
    item = get_object_or_404(PrintItem, pk=item_id)
    status = request.POST.get("status", "")
    if status in PrintItem.Status.values and status != item.status:
        item.status = status
        item.save(update_fields=["status", "updated_at"])
    return back(request, "festival_design")


@require_POST
@design_required
def design_delete(request, item_id):
    item = get_object_or_404(PrintItem, pk=item_id)
    record_event(
        "festival.print_item_deleted",
        target=item,
        details={"name": item.name, "filename": item.effective_filename},
    )
    name = item.name
    item.delete()
    messages.success(request, f"Verwijderd: {name}")
    return back(request, "festival_design")


# --- Ontwerpen ---------------------------------------------------------------


def _spec(item, scale):
    from .drukwerk.render import Spec

    acts = ()
    if item.template == PrintItem.Template.TIMETABLE and item.event_day_id:
        found = Act.objects.filter(event_day_id=item.event_day_id, start_time__isnull=False)
        acts = tuple(
            (act.start_time.strftime("%H:%M"), act.name, getattr(act, "stage", "") or "")
            for act in sorted(found, key=lambda a: (clock_key(a.start_time), a.name.casefold()))
        )
    return Spec(
        name=item.name,
        title=item.title or item.name,
        content=item.content,
        icon=item.icon,
        width=item.width,
        height=item.height,
        material=item.material,
        quantity=item.quantity,
        scale=scale,
        acts=acts,
    )


def _render(item, scale):
    """[(bestandsnaam, pdf-bytes), ...] voor deze regel."""
    from .drukwerk.render import render as draw

    names = {number: name for name, number in orders.files_for(item)}
    result = []
    for number, data in draw(_spec(item, scale), item.template):
        result.append((names.get(number) or item.effective_filename, data))
    return result


def _pdf_response(name, data, download):
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(download, name)
    response["X-Content-Type-Options"] = "nosniff"
    return response


class _Sink:
    """Een schrijfbaar doel voor ``zipfile`` dat de bytes doorgeeft zodra ze er
    zijn: de zip gaat zo naar de browser zonder hem eerst helemaal in het
    geheugen te bouwen (35 borden van elk 2 MB)."""

    def __init__(self):
        self.parts, self.size = [], 0

    def write(self, data):
        self.parts.append(bytes(data))
        self.size += len(data)
        return len(data)

    def tell(self):
        return self.size

    def flush(self):
        pass

    def take(self):
        data, self.parts = b"".join(self.parts), []
        return data


def _zip_stream(entries):
    """``entries``: een iterator van (naam, bytes). Levert de zip in stukken."""
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, data in entries:
            archive.writestr(name, data)
            yield sink.take()
    yield sink.take()


@require_GET
@design_required
def design_file(request, item_id):
    """Het ontwerp van één regel: de pdf, of een zip bij een genummerde reeks.
    Met ``?download=1`` als bestand, anders om te bekijken."""
    blocked = limits.limited(request, limits.UPLOAD)
    if blocked:
        return blocked
    item = get_object_or_404(PrintItem.objects.select_related("edition"), pk=item_id)
    if not item.can_render:
        raise Http404("Voor deze regel maakt de app geen ontwerp.")
    scale = orders.order_scale(_items(item.edition))
    download = request.GET.get("download") == "1"
    if item.template == PrintItem.Template.NUMBERS:
        files = _render(item, scale)
        names = {number: name for name, number in orders.files_for(item)}
        asked = request.GET.get("nummer", "")
        if asked.isdigit() and len(asked) < 4:
            for name, data in files:
                if name == names.get(int(asked)):
                    return _pdf_response(name, data, download)
        if not download:
            return _pdf_response(*files[0], False)
        name = naming.name_part(item.name) or "reeks"
        response = StreamingHttpResponse(_zip_stream(iter(files)), content_type="application/zip")
        response["Content-Disposition"] = content_disposition_header(True, f"KOZ_{name}.zip")
        return response
    name, data = _render(item, scale)[0]
    return _pdf_response(name, data, download)


@require_GET
@design_required
def design_zip(request):
    """Alle ontwerpen die de app kan maken en die het vinkje *ontwerp nodig*
    hebben, in één zip, elk met de juiste bestandsnaam."""
    blocked = limits.limited(request, limits.UPLOAD)
    if blocked:
        return blocked
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    everything = list(_items(edition))
    scale = orders.order_scale(everything)
    chosen = [item for item in everything if item.design_needed and item.can_render]
    if not chosen:
        messages.error(request, "Er is nog geen regel met het vinkje Ontwerp nodig waarvoor de app een ontwerp maakt.")
        return redirect("festival_design")

    def entries():
        seen = set()
        for item in chosen:
            for name, data in _render(item, scale):
                if name in seen:  # twee regels met dezelfde naam: TVE ziet er één
                    continue
                seen.add(name)
                yield name, data

    response = StreamingHttpResponse(_zip_stream(entries()), content_type="application/zip")
    response["Content-Disposition"] = content_disposition_header(True, f"KOZ_Ontwerpen_{orders.stamp()}.zip")
    return response


@require_GET
@design_required
def design_order(request):
    """De bestellijst voor TVE als Excel, om over te nemen in hun Google Sheet."""
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    data = orders.order_workbook(_items(edition).order_by("group", "position", "name"))
    response = HttpResponse(
        data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = content_disposition_header(True, f"KOZ_Bestellijst_TVE_{orders.stamp()}.xlsx")
    return response


@design_required
def design_import(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    problem = ""
    if request.method == "POST":
        blocked = limits.limited(request, limits.UPLOAD)
        if blocked:
            return blocked
        upload = request.FILES.get("file")
        if upload is None:
            problem = "Kies een Excel- of CSV-bestand."
        elif upload.size > orders.MAX_BYTES:
            problem = "Het bestand is groter dan 500 kB."
        else:
            try:
                rows = orders.read_rows(upload.read(), upload.name)
            except ImportProblem as error:
                problem = str(error)
            else:
                room = limits.MAX_PRINT_ITEMS - PrintItem.objects.filter(edition=edition).count()
                added, skipped = orders.import_rows(edition, rows[: max(room, 0)], request.user)
                record_event("festival.print_items_imported", details={"count": added})
                note = f" {skipped} stonden er al en zijn niet veranderd." if skipped else ""
                messages.success(request, f"{added} regel{'s' if added != 1 else ''} toegevoegd.{note}")
                return redirect("festival_design")
    return render(request, "festival/design_import.html", {"problem": problem})
