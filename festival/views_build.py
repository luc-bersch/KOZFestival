"""Opbouwlijsten: wat er nodig is en wat er moet gebeuren, om af te vinken.

De organisatie zet de lijsten klaar en past ze aan. Iedereen met de module
Opbouw (de opbouwploeg, de organisatie en beheerders) kan ze bekijken en
afvinken.
"""

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from uren.audit import record_event

from . import backstage, limits
from .access import build_required, can_see_bands, is_org_member
from .files import MAX_FILES_PER_UPLOAD, fetch, serve, store_uploads
from .forms import BuildItemForm, BuildListForm
from .models import Act, BuildAttachment, BuildItem, BuildList, Edition
from .shortcuts import NEW_IDS, no_edition, to_anchor, wanted


def can_manage_here(request):
    """Klaarzetten en aanpassen is aan de organisatie, en gebeurt op
    Backstage: in de crew-app vink je alleen af. Zonder Backstage is er maar
    één adres en kan het daar."""
    if not is_org_member(request.user):
        return False
    return not backstage.enabled() or bool(getattr(request, "on_backstage", False))


def _manage_url(request):
    """Voor de organisatie in de crew-app: hetzelfde scherm op Backstage."""
    if backstage.enabled() and not getattr(request, "on_backstage", False) and is_org_member(request.user):
        return f"https://{settings.BACKSTAGE_HOST}{request.path}"
    return ""


def _manager_only(request):
    if not can_manage_here(request):
        raise PermissionDenied


def _with_progress(queryset):
    return queryset.annotate(
        item_total=Count("items", distinct=True),
        item_done=Count("items", filter=Q(items__done=True), distinct=True),
    )


def _to_list(build_list, anchor=""):
    return to_anchor("festival_build_list", build_list.pk, anchor)


@build_required
def build_lists(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    can_manage = can_manage_here(request)

    form = BuildListForm(request.POST or None, edition=edition) if can_manage else None
    if request.method == "POST":
        _manager_only(request)
        if form.is_valid() and limits.room_left(
            request,
            BuildList.objects.filter(edition=edition).count(),
            limits.MAX_BUILD_LISTS_PER_EDITION,
            "checklists",
        ):
            build_list = form.save(commit=False)
            build_list.edition = edition
            build_list.created_by = request.user
            build_list.save()
            messages.success(request, "De checklist is toegevoegd.")
            return _to_list(build_list)

    lists = list(
        _with_progress(
            BuildList.objects.filter(edition=edition).select_related("event_day", "lead")
        ).order_by("title")
    )
    sections = []
    for kind, title in BuildList.Kind.choices:
        groups = {}
        for item in lists:
            if item.kind != kind:
                continue
            if item.event_day:
                key = (0, str(item.event_day.date), item.event_day.name)
                heading = item.event_day
            else:
                key, heading = (1, "", ""), "Zonder dag"
            groups.setdefault(key, {"heading": heading, "lists": []})["lists"].append(item)
        if groups:
            sections.append({"title": title, "groups": [groups[key] for key in sorted(groups)]})
    # De rider van een band is ook een checklist, voor wie de bands mag zien.
    acts = []
    if can_see_bands(request.user):
        from .views_bands import in_running_order, with_progress

        acts = [
            act
            for act in in_running_order(
                with_progress(Act.objects.filter(edition=edition).select_related("event_day"))
            )
            if act.item_total
        ]

    return render(
        request,
        "festival/build_lists.html",
        {
            "edition": edition,
            "form": form,
            "can_manage": can_manage,
            "manage_url": _manage_url(request),
            "sections": sections,
            "acts": acts,
        },
    )


@build_required
def build_list_detail(request, list_id):
    build_list = get_object_or_404(
        BuildList.objects.select_related("event_day", "lead"), pk=list_id
    )
    items = list(build_list.items.select_related("done_by"))
    sections = [
        {
            "kind": kind,
            "title": title,
            "items": [item for item in items if item.kind == kind],
        }
        for kind, title in (
            (BuildItem.Kind.NEEDED, "Wat is er nodig"),
            (BuildItem.Kind.TODO, "Wat moet er gebeuren"),
        )
    ]
    for section in sections:
        section["done"] = sum(1 for item in section["items"] if item.done)
    can_manage = can_manage_here(request)
    return render(
        request,
        "festival/build_list.html",
        {
            "manage_url": _manage_url(request),
            "build_list": build_list,
            "sections": sections,
            "total": len(items),
            "done": sum(1 for item in items if item.done),
            "attachments": build_list.attachments.defer("data", "thumbnail"),
            "can_manage": can_manage,
            "item_form": BuildItemForm(auto_id=NEW_IDS) if can_manage else None,
            "max_files": MAX_FILES_PER_UPLOAD,
        },
    )


@build_required
def build_list_edit(request, list_id):
    _manager_only(request)
    build_list = get_object_or_404(BuildList, pk=list_id)
    form = BuildListForm(
        request.POST or None, instance=build_list, edition=build_list.edition
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "De checklist is bijgewerkt.")
        return _to_list(build_list)
    return render(
        request,
        "festival/build_list_edit.html",
        {"form": form, "build_list": build_list},
    )


@require_POST
@build_required
def build_list_delete(request, list_id):
    _manager_only(request)
    build_list = get_object_or_404(BuildList, pk=list_id)
    title = build_list.title
    record_event(
        "festival.build_list_deleted",
        target=build_list,
        details={
            "title": title,
            "items": build_list.items.count(),
            "attachments": build_list.attachments.count(),
        },
    )
    build_list.delete()
    messages.success(request, f"Verwijderd: {title}")
    return redirect("festival_build_lists")


@require_POST
@build_required
def build_list_reset(request, list_id):
    """Alle vinkjes weg, bijvoorbeeld na een oefenronde."""
    _manager_only(request)
    build_list = get_object_or_404(BuildList, pk=list_id)
    cleared = build_list.items.filter(done=True).update(
        done=False, done_by=None, done_at=None
    )
    messages.success(
        request, f"{cleared} vinkje{'s' if cleared != 1 else ''} weggehaald."
    )
    return _to_list(build_list)


# --- Regels ------------------------------------------------------------------


@build_required
def build_item_edit(request, item_id):
    """Een regel verbeteren zonder hem weg te gooien en opnieuw te typen."""
    _manager_only(request)
    item = get_object_or_404(BuildItem.objects.select_related("build_list"), pk=item_id)
    form = BuildItemForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "De regel is bijgewerkt.")
        return _to_list(item.build_list, f"regel-{item.pk}")
    return render(request, "festival/build_item_edit.html", {"form": form, "item": item, "build_list": item.build_list})


@require_POST
@build_required
def build_item_add(request, list_id):
    _manager_only(request)
    build_list = get_object_or_404(BuildList, pk=list_id)
    form = BuildItemForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Vul in wat er nodig is of moet gebeuren.")
    elif limits.room_left(
        request, build_list.items.count(), limits.MAX_ITEMS_PER_BUILD_LIST, "regels"
    ):
        item = form.save(commit=False)
        item.build_list = build_list
        last = build_list.items.filter(kind=item.kind).aggregate(last=Max("position"))["last"]
        item.position = (last or 0) + 1
        item.save()
    # Terug naar het formulier: wie een lijst vult, tikt de regels achter elkaar in.
    return _to_list(build_list, "toevoegen")


@require_POST
@build_required
def build_item_toggle(request, item_id):
    """Afvinken of het vinkje weghalen: de kern van de module, voor iedereen
    die de lijst mag zien."""
    item = get_object_or_404(BuildItem.objects.select_related("build_list"), pk=item_id)
    want = wanted(request, item.done)
    if want == item.done:
        return _to_list(item.build_list, f"regel-{item.pk}")
    item.done = want
    item.done_by = request.user if item.done else None
    item.done_at = timezone.now() if item.done else None
    item.save(update_fields=["done", "done_by", "done_at"])
    return _to_list(item.build_list, f"regel-{item.pk}")


@require_POST
@build_required
def build_item_delete(request, item_id):
    _manager_only(request)
    item = get_object_or_404(BuildItem.objects.select_related("build_list"), pk=item_id)
    build_list = item.build_list
    item.delete()
    return _to_list(build_list)


# --- Foto's en bijlagen ------------------------------------------------------


@require_POST
@build_required
def build_attachment_add(request, list_id):
    _manager_only(request)
    build_list = get_object_or_404(BuildList, pk=list_id)
    # De uploadlimiet telt de toegangscontrole al (festival/access.py).
    added = store_uploads(
        request,
        existing=build_list.attachments.count,
        create=lambda **fields: BuildAttachment.objects.create(
            build_list=build_list, **fields
        ),
    )
    if added:
        messages.success(
            request, "1 bijlage toegevoegd." if added == 1 else f"{added} bijlagen toegevoegd."
        )
    return _to_list(build_list, "bijlagen")


@require_GET
@build_required
def build_attachment_file(request, attachment_id, thumbnail=False):
    return serve(fetch(BuildAttachment, attachment_id, thumbnail), thumbnail)


@require_POST
@build_required
def build_attachment_delete(request, attachment_id):
    _manager_only(request)
    attachment = get_object_or_404(
        BuildAttachment.objects.defer("data", "thumbnail").select_related("build_list"),
        pk=attachment_id,
    )
    build_list = attachment.build_list
    attachment.delete()
    return _to_list(build_list, "bijlagen")
