"""Bands en riders: per act een afvinklijst in twee stappen.

De organisatie zet de acts en de riderregels klaar. Iedereen met de module
Bands (artiestenbegeleiding, de organisatie en beheerders) ziet ze en vinkt af:
vooraf *geregeld*, op de dag zelf *klaar*.
"""

from datetime import time

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Case, Count, F, Max, Q, Value, When
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from uren.audit import record_event

from . import limits
from .access import bands_required, is_org_member
from .files import MAX_FILES_PER_UPLOAD, fetch, serve, store_uploads
from .forms import ActForm, RiderItemForm
from .models import Act, ActAttachment, Edition, RiderItem
from .shortcuts import no_edition, to_anchor, wanted
from .views_runsheet import DAY_STARTS


def _manager_only(request):
    """Klaarzetten en aanpassen is aan de organisatie."""
    if not is_org_member(request.user):
        raise PermissionDenied


def with_progress(queryset):
    return queryset.annotate(
        item_total=Count("items", distinct=True),
        item_arranged=Count("items", filter=Q(items__arranged=True), distinct=True),
        item_ready=Count("items", filter=Q(items__ready=True), distinct=True),
    )


def in_running_order(queryset):
    """Op dag, dan op begintijd; acts zonder dag of tijd achteraan. Een
    festivaldag loopt tot 05:00, net als in het draaiboek: een act om 00:30
    komt dus na die van 23:00."""
    return queryset.annotate(
        after_midnight=Case(
            When(start_time__lt=time(DAY_STARTS // 60, DAY_STARTS % 60), then=Value(1)),
            default=Value(0),
        )
    ).order_by(
        F("event_day__date").asc(nulls_last=True),
        "after_midnight",
        F("start_time").asc(nulls_last=True),
        "name",
    )


def _to_act(act, anchor=""):
    return to_anchor("festival_act", act.pk, anchor)


@bands_required
def acts(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    can_manage = is_org_member(request.user)

    form = ActForm(request.POST or None, edition=edition) if can_manage else None
    if request.method == "POST":
        _manager_only(request)
        if form.is_valid() and limits.room_left(
            request, Act.objects.filter(edition=edition).count(), limits.MAX_ACTS_PER_EDITION, "bands"
        ):
            act = form.save(commit=False)
            act.edition = edition
            act.created_by = request.user
            act.save()
            messages.success(request, "De band is toegevoegd.")
            return _to_act(act)

    groups = []
    for act in in_running_order(
        with_progress(Act.objects.filter(edition=edition).select_related("event_day"))
    ):
        heading = act.event_day or "Nog geen dag"
        if not groups or groups[-1]["heading"] != heading:
            groups.append({"heading": heading, "acts": []})
        groups[-1]["acts"].append(act)

    return render(
        request,
        "festival/acts.html",
        {"edition": edition, "form": form, "can_manage": can_manage, "groups": groups},
    )


@bands_required
def act_detail(request, act_id):
    act = get_object_or_404(Act.objects.select_related("event_day", "host"), pk=act_id)
    items = list(act.items.select_related("arranged_by", "ready_by"))
    sections = []
    for kind, title in RiderItem.Kind.choices:
        rows = [item for item in items if item.kind == kind]
        if rows:
            sections.append(
                {
                    "kind": kind,
                    "title": title,
                    "items": rows,
                    "ready": sum(1 for item in rows if item.ready),
                }
            )
    can_manage = is_org_member(request.user)
    return render(
        request,
        "festival/act.html",
        {
            "act": act,
            "sections": sections,
            "total": len(items),
            "arranged": sum(1 for item in items if item.arranged),
            "ready": sum(1 for item in items if item.ready),
            "attachments": act.attachments.defer("data", "thumbnail"),
            "can_manage": can_manage,
            "item_form": RiderItemForm() if can_manage else None,
            "max_files": MAX_FILES_PER_UPLOAD,
        },
    )


@bands_required
def act_edit(request, act_id):
    _manager_only(request)
    act = get_object_or_404(Act, pk=act_id)
    form = ActForm(request.POST or None, instance=act, edition=act.edition)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "De band is bijgewerkt.")
        return _to_act(act)
    return render(request, "festival/act_edit.html", {"form": form, "act": act})


@require_POST
@bands_required
def act_delete(request, act_id):
    _manager_only(request)
    act = get_object_or_404(Act, pk=act_id)
    name = act.name
    record_event(
        "festival.act_deleted",
        target=act,
        details={
            "name": name,
            "items": act.items.count(),
            "attachments": act.attachments.count(),
        },
    )
    act.delete()
    messages.success(request, f"Verwijderd: {name}")
    return redirect("festival_acts")


# --- Riderregels -------------------------------------------------------------


@require_POST
@bands_required
def rider_item_add(request, act_id):
    _manager_only(request)
    act = get_object_or_404(Act, pk=act_id)
    form = RiderItemForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Vul in wat de band nodig heeft.")
    elif limits.room_left(request, act.items.count(), limits.MAX_ITEMS_PER_ACT, "regels"):
        item = form.save(commit=False)
        item.act = act
        item.position = (act.items.aggregate(last=Max("position"))["last"] or 0) + 1
        item.save()
        return _to_act(act, f"regel-{item.pk}")
    return _to_act(act, "toevoegen")


@require_POST
@bands_required
def rider_item_toggle(request, item_id, step):
    """Eén van de twee vinkjes zetten of weghalen: de kern van de module, voor
    iedereen die de bands mag zien."""
    item = get_object_or_404(RiderItem.objects.select_related("act"), pk=item_id)
    current = item.ready if step == RiderItem.Step.READY else item.arranged
    want = wanted(request, current)
    if want != current:
        item.set_step(step, want, request.user)
        item.save()
    return _to_act(item.act, f"regel-{item.pk}")


@require_POST
@bands_required
def rider_item_delete(request, item_id):
    _manager_only(request)
    item = get_object_or_404(RiderItem.objects.select_related("act"), pk=item_id)
    act = item.act
    item.delete()
    return _to_act(act)


# --- De rider zelf en andere bijlagen ----------------------------------------


@require_POST
@bands_required
def act_attachment_add(request, act_id):
    _manager_only(request)
    act = get_object_or_404(Act, pk=act_id)
    blocked = limits.limited(request, limits.UPLOAD)
    if blocked:
        return blocked
    added = store_uploads(
        request,
        existing=act.attachments.count(),
        create=lambda **fields: ActAttachment.objects.create(act=act, **fields),
    )
    if added:
        messages.success(
            request, "1 bijlage toegevoegd." if added == 1 else f"{added} bijlagen toegevoegd."
        )
    return _to_act(act, "bijlagen")


@require_GET
@bands_required
def act_attachment_file(request, attachment_id, thumbnail=False):
    return serve(fetch(ActAttachment, attachment_id, thumbnail), thumbnail)


@require_POST
@bands_required
def act_attachment_delete(request, attachment_id):
    _manager_only(request)
    attachment = get_object_or_404(
        ActAttachment.objects.defer("data", "thumbnail").select_related("act"),
        pk=attachment_id,
    )
    act = attachment.act
    attachment.delete()
    return _to_act(act, "bijlagen")
