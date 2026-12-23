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
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from uren import rate_limits
from uren.audit import record_event
from uren.locking import domain_transaction

from . import ai, limits
from .access import bands_required, is_org_member
from .files import MAX_FILES_PER_UPLOAD, fetch, serve, store_uploads
from .forms import ActForm, RiderItemForm
from .models import RIDER_CATEGORY, Act, ActAttachment, Category, Edition, RiderKind, Task, TaskEvent
from .shortcuts import back, no_edition, search_term, to_anchor, wanted
from .views_runsheet import DAY_STARTS


def _safe_next(request):
    """Het scherm om naar terug te gaan, alleen als het een adres op deze
    site is: het komt in een link op de pagina te staan."""
    target = request.POST.get("next") or request.GET.get("next", "")
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return ""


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

    query = search_term(request)
    found = Act.objects.filter(edition=edition)
    total = found.count()
    if query:
        found = found.filter(
            Q(name__icontains=query) | Q(stage__icontains=query) | Q(contact_name__icontains=query)
        )
    groups = []
    for act in in_running_order(with_progress(found.select_related("event_day"))):
        heading = act.event_day or "Nog geen dag"
        if not groups or groups[-1]["heading"] != heading:
            groups.append({"heading": heading, "acts": []})
        groups[-1]["acts"].append(act)

    return render(
        request,
        "festival/acts.html",
        {
            "edition": edition,
            "form": form,
            "can_manage": can_manage,
            "groups": groups,
            "query": query,
            "total": total,
        },
    )


def rider_category():
    """De algemene categorie waar riderregels onder vallen."""
    return Category.objects.get_or_create(name=RIDER_CATEGORY, task_list=None)[0]


def _log(task, actor, text):
    TaskEvent.objects.create(task=task, actor=actor, kind=TaskEvent.Kind.CHANGE, text=text)


def _rider_sections(act):
    """De riderregels van een act, per soort, met de twee vinkjes erbij."""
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
    return items, sections


@bands_required
def rider_checklist(request, act_id):
    """De rider als checklist bij Bouw en breek, in de crew-app: alleen wat er
    klaar moet staan en de vinkjes. Contactgegevens van de band en het
    klaarzetten zelf staan op Backstage, bij Bands."""
    act = get_object_or_404(Act.objects.select_related("event_day"), pk=act_id)
    items, sections = _rider_sections(act)
    return render(
        request,
        "festival/rider_checklist.html",
        {
            "act": act,
            "sections": sections,
            "total": len(items),
            "arranged": sum(1 for item in items if item.arranged),
            "ready": sum(1 for item in items if item.ready),
        },
    )


@bands_required
def act_detail(request, act_id):
    act = get_object_or_404(Act.objects.select_related("event_day", "host"), pk=act_id)
    items, sections = _rider_sections(act)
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
            "can_read_rider": can_manage and ai.enabled(),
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
        # Vanuit het draaiboek aangepast: daar ook weer terug.
        if request.POST.get("next"):
            return back(request, "festival_runsheet")
        return _to_act(act)
    return render(
        request,
        "festival/act_edit.html",
        {"form": form, "act": act, "next": _safe_next(request)},
    )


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


def _room_for_item(request, act):
    return limits.room_left(
        request, act.tasks.count(), limits.MAX_ITEMS_PER_ACT, "regels"
    ) and limits.room_left(
        request,
        Task.objects.filter(edition=act.edition).count(),
        limits.MAX_TASKS_PER_EDITION,
        "taken",
    )


def _create_item(act, form, actor):
    item = Task.objects.create(
        edition=act.edition,
        title=form.title(),
        description=form.cleaned_data["note"],
        category=rider_category(),
        event_day=act.event_day,
        act=act,
        rider_kind=form.cleaned_data["kind"],
        created_by=actor,
    )
    _log(item, actor, f"Riderregel bij {act.name}")
    return item


@require_POST
@bands_required
def rider_item_add(request, act_id):
    _manager_only(request)
    act = get_object_or_404(Act, pk=act_id)
    form = RiderItemForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Vul in wat de band nodig heeft.")
    elif _room_for_item(request, act):
        item = _create_item(act, form, request.user)
        # Terug naar het formulier: een rider tik je regel na regel in.
        messages.success(request, f"Toegevoegd: {item.title}")
    return _to_act(act, "toevoegen")


# --- De rider laten uitlezen (festival/ai.py) --------------------------------


@require_POST
@bands_required
def rider_read(request, act_id):
    """Laat de AI-dienst de rider (pdf's en foto's bij de band) lezen en toont
    wat hij vond als voorstel. Er wordt hier niets opgeslagen: pas wat de
    organisatie aanvinkt en bevestigt, wordt een riderregel
    (``rider_import``)."""
    _manager_only(request)
    act = get_object_or_404(Act, pk=act_id)
    if not ai.enabled():
        messages.error(request, "De AI-koppeling staat nog niet aan.")
        return _to_act(act, "bijlagen")
    if not rate_limits.hit(rate_limits.AI_CALL, f"account:{request.user.pk}")[0]:
        messages.error(request, "Je hebt dit uur al vaak iets laten uitlezen. Probeer het later opnieuw.")
        return _to_act(act, "bijlagen")
    # Pdf's eerst: daar staat de rider meestal in. Wat niet meer past, blijft
    # liggen; dat zeggen we erbij.
    files, size, skipped = [], 0, 0
    for item in sorted(act.attachments.defer("thumbnail"), key=lambda item: item.kind != "pdf"):
        if len(files) >= ai.MAX_FILES or size + item.size > ai.MAX_TOTAL_BYTES:
            skipped += 1
            continue
        files.append((item.kind, bytes(item.data)))
        size += item.size
    if skipped:
        messages.warning(
            request,
            f"Niet alles paste in één keer: {skipped} bestand{'en' if skipped != 1 else ''} "
            "is niet gelezen.",
        )
    try:
        found = ai.read_rider(files)
    except ai.AIError as error:
        messages.error(request, str(error))
        return _to_act(act, "bijlagen")
    with domain_transaction():
        # Alleen aantallen: het auditlog is niet te wissen.
        record_event(
            "festival.rider_read", target=act, details={"files": len(files), "items": len(found)}
        )
    if not found:
        messages.warning(request, "Er is niets gevonden in de rider. Zet de regels er met de hand in.")
        return _to_act(act, "toevoegen")
    existing = {title.casefold() for title in act.tasks.values_list("title", flat=True)}
    labels = dict(RiderKind.choices)
    rows = []
    for index, item in enumerate(found):
        form = RiderItemForm(item)
        if not form.is_valid():
            continue
        item["index"] = index
        item["known"] = form.title().casefold() in existing
        rows.append(item)
    sections = [
        {"title": labels[kind], "items": [row for row in rows if row["kind"] == kind]}
        for kind in RiderKind.values
    ]
    return render(
        request,
        "festival/rider_read.html",
        {
            "act": act,
            "sections": [section for section in sections if section["items"]],
            "total": len(rows),
            "files": len(files),
        },
    )


@require_POST
@bands_required
def rider_import(request, act_id):
    """Zet de aangevinkte voorstellen als riderregels bij de band. Elke
    regel gaat door hetzelfde formulier als een regel die je zelf intikt."""
    _manager_only(request)
    act = get_object_or_404(Act, pk=act_id)
    added = 0
    for index in request.POST.getlist("use")[: ai.MAX_ITEMS]:
        if not index.isdecimal() or len(index) > 3:
            continue
        form = RiderItemForm(
            {name: request.POST.get(f"{name}-{index}", "") for name in ("kind", "text", "amount", "note")}
        )
        if not form.is_valid():
            continue
        if not _room_for_item(request, act):
            break
        _create_item(act, form, request.user)
        added += 1
    if added:
        messages.success(
            request, "1 regel toegevoegd." if added == 1 else f"{added} regels toegevoegd."
        )
    else:
        messages.warning(request, "Er is niets toegevoegd.")
    return _to_act(act)


def _rider_task(item_id):
    return get_object_or_404(Task.objects.select_related("act"), pk=item_id, act__isnull=False)


@require_POST
@bands_required
def rider_item_toggle(request, item_id, step, checklist=False):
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
    if checklist:
        return to_anchor("festival_rider_checklist", item.act.pk, f"regel-{item.pk}")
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
