"""Bands en riders: per act een afvinklijst in twee stappen.

De organisatie zet de acts en de riderregels klaar. Een riderregel is een taak
bij de act (``Task.act``, categorie Riders) en staat dus ook tussen de taken:
open, bezig (*geregeld*) of klaar. Iedereen met de module Bands
(artiestenbegeleiding, de organisatie en beheerders) ziet ze hier en vinkt af.
"""

from datetime import time

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Case, Count, F, Q, Value, When
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from uren.audit import record_event

from . import limits
from .access import bands_required, is_org_member
from .files import MAX_FILES_PER_UPLOAD, fetch, serve, store_uploads
from .forms import ActForm, RiderItemForm
from .models import RIDER_CATEGORY, Act, ActAttachment, Category, Edition, RiderKind, Task, TaskEvent
from .shortcuts import no_edition, to_anchor, wanted
from .views_runsheet import DAY_STARTS


def _manager_only(request):
    """Klaarzetten en aanpassen is aan de organisatie."""
    if not is_org_member(request.user):
        raise PermissionDenied


def with_progress(queryset):
    return queryset.annotate(
        item_total=Count("tasks", distinct=True),
        item_arranged=Count("tasks", filter=~Q(tasks__status=Task.Status.OPEN), distinct=True),
        item_ready=Count("tasks", filter=Q(tasks__status=Task.Status.DONE), distinct=True),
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


def rider_category():
    """De algemene categorie waar riderregels onder vallen."""
    return Category.objects.get_or_create(name=RIDER_CATEGORY, task_list=None)[0]


def _log(task, actor, text):
    TaskEvent.objects.create(task=task, actor=actor, kind=TaskEvent.Kind.CHANGE, text=text)


@bands_required
def act_detail(request, act_id):
    act = get_object_or_404(Act.objects.select_related("event_day", "host"), pk=act_id)
    items = list(act.tasks.select_related("completed_by").order_by("pk"))
    for item in items:
        item.ready = item.status == Task.Status.DONE
        item.arranged = item.status != Task.Status.OPEN
    sections = []
    for kind, title in RiderKind.choices:
        rows = [item for item in items if (item.rider_kind or RiderKind.OTHER) == kind]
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
        act = form.save()
        # De riderregels horen bij de dag van de act.
        act.tasks.exclude(event_day=act.event_day).update(event_day=act.event_day)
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
            "items": act.tasks.count(),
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
    elif limits.room_left(
        request, act.tasks.count(), limits.MAX_ITEMS_PER_ACT, "regels"
    ) and limits.room_left(
        request,
        Task.objects.filter(edition=act.edition).count(),
        limits.MAX_TASKS_PER_EDITION,
        "taken",
    ):
        item = Task.objects.create(
            edition=act.edition,
            title=form.title(),
            description=form.cleaned_data["note"],
            category=rider_category(),
            event_day=act.event_day,
            act=act,
            rider_kind=form.cleaned_data["kind"],
            created_by=request.user,
        )
        _log(item, request.user, f"Riderregel bij {act.name}")
        return _to_act(act, f"regel-{item.pk}")
    return _to_act(act, "toevoegen")


def _rider_task(item_id):
    return get_object_or_404(Task.objects.select_related("act"), pk=item_id, act__isnull=False)


@require_POST
@bands_required
def rider_item_toggle(request, item_id, step):
    """Eén van de twee vinkjes zetten of weghalen: de kern van de module, voor
    iedereen die de bands mag zien. Geregeld is de taak op bezig, klaar is de
    taak klaar; geregeld weghalen zet hem weer open."""
    item = _rider_task(item_id)
    if step == "klaar":
        current = item.status == Task.Status.DONE
        target = Task.Status.DONE if wanted(request, current) else Task.Status.BUSY
    else:
        current = item.status != Task.Status.OPEN
        target = Task.Status.BUSY if wanted(request, current) else Task.Status.OPEN
        if target == Task.Status.BUSY and item.status == Task.Status.DONE:
            target = Task.Status.DONE  # wat klaarstaat is ook geregeld
    if target != item.status:
        item.set_status(target, request.user)
        item.save(update_fields=["status", "completed_by", "completed_at"])
        _log(
            item,
            request.user,
            {
                Task.Status.DONE: "Afgerond",
                Task.Status.BUSY: "Op bezig gezet",
                Task.Status.OPEN: "Weer opengezet",
            }[target],
        )
    return _to_act(item.act, f"regel-{item.pk}")


@require_POST
@bands_required
def rider_item_delete(request, item_id):
    _manager_only(request)
    item = _rider_task(item_id)
    act = item.act
    record_event(
        "festival.task_deleted",
        target=item,
        details={
            "title": item.title,
            "steps": item.subtasks.count(),
            "attachments": item.attachments.count(),
            "comments": item.events.filter(kind=TaskEvent.Kind.COMMENT).count(),
        },
    )
    item.delete()
    return _to_act(act)


# --- De rider zelf en andere bijlagen ----------------------------------------


@require_POST
@bands_required
def act_attachment_add(request, act_id):
    _manager_only(request)
    act = get_object_or_404(Act, pk=act_id)
    # De uploadlimiet telt de toegangscontrole al (festival/access.py).
    added = store_uploads(
        request,
        existing=act.attachments.count,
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
