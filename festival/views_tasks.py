from datetime import timedelta

from django.contrib import messages
from django.db.models import (
    Case,
    Count,
    F,
    IntegerField,
    Max,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from uren.audit import record_event

from . import limits, notify
from .access import org_required
from .files import MAX_FILES_PER_UPLOAD, fetch, serve, store_uploads
from .forms import CommentForm, SubtaskForm, TaskForm
from .models import Decision, Edition, EventDay, Subtask, Task, TaskAttachment, TaskEvent
from .shortcuts import NEW_IDS, back, no_edition, search_term, to_anchor, wanted

def _count(model, **filters):
    """Telt per taak de gerelateerde rijen in een eigen subquery. Meerdere
    tellingen via joins vermenigvuldigen de rijen met elkaar (stappen x
    bijlagen x logregels), wat bij veel taken de lijst traag maakt."""
    rows = (
        model.objects.filter(task=OuterRef("pk"), **filters)
        .order_by()
        .values("task")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return Coalesce(Subquery(rows), 0)


GROUPINGS = {
    "datum": "Datum",
    "categorie": "Categorie",
    "dag": "Eventdag",
    "persoon": "Persoon",
}

PRIORITY_RANK = Case(
    When(priority=Task.Priority.HIGH, then=Value(0)),
    When(priority=Task.Priority.NORMAL, then=Value(1)),
    default=Value(2),
    output_field=IntegerField(),
)


def log(task, actor, text):
    """Eén regel in het logboek van de taak."""
    return TaskEvent.objects.create(
        task=task, actor=actor, kind=TaskEvent.Kind.CHANGE, text=text
    )


def _to_task(task, anchor=""):
    return to_anchor("festival_task", task.pk, anchor)


def _group_tasks(tasks, grouping, today):
    """Verdeelt taken over koppen. Groepen zonder waarde komen onderaan."""
    groups = {}

    def add(key, heading, task):
        groups.setdefault(key, {"heading": heading, "tasks": []})["tasks"].append(task)

    for task in tasks:
        if grouping == "categorie":
            if task.category:
                add((0, task.category.name), task.category.name, task)
            else:
                add((1, ""), "Zonder categorie", task)
        elif grouping == "dag":
            if task.event_day:
                add((0, task.event_day.date, task.event_day.name), task.event_day, task)
            else:
                add((1,), "Geen bepaalde dag", task)
        elif grouping == "persoon":
            if task.assignee:
                name = task.assignee.get_full_name()
                add((0, name.casefold()), name, task)
            else:
                add((1, ""), "Nog niemand", task)
        else:
            if task.is_done:
                add((5,), "Klaar", task)
            elif task.due_date is None:
                add((4,), "Zonder datum", task)
            elif task.due_date < today:
                add((0,), "Te laat", task)
            elif (task.due_date - today).days <= 7:
                add((1,), "Deze week", task)
            elif (task.due_date - today).days <= 31:
                add((2,), "Deze maand", task)
            else:
                add((3,), "Later", task)
    return [groups[key] for key in sorted(groups)]


@org_required
def home(request):
    """Mijn week: wat moet ik nu doen, en wat speelt er in de organisatie."""
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    today = timezone.localdate()
    mine = (
        Task.objects.filter(edition=edition, assignee=request.user)
        .exclude(status=Task.Status.DONE)
        .select_related("category", "event_day")
        .annotate(subtask_total=_count(Subtask), subtask_done=_count(Subtask, done=True))
        .order_by(F("due_date").asc(nulls_last=True), PRIORITY_RANK, "title")
    )
    week_end = today + timedelta(days=7)
    late = [task for task in mine if task.due_date and task.due_date < today]
    this_week = [task for task in mine if task.due_date and today <= task.due_date <= week_end]
    busy = [
        task for task in mine
        if task.status == Task.Status.BUSY and task not in late and task not in this_week
    ]
    shown = len(late) + len(this_week) + len(busy)
    next_day = (
        EventDay.objects.filter(edition=edition, date__gte=today)
        .order_by("date")
        .first()
    )
    return render(
        request,
        "festival/home.html",
        {
            "edition": edition,
            "sections": [
                {"title": "Te laat", "tasks": late},
                {"title": "Deze week", "tasks": this_week},
                {"title": "Mee bezig", "tasks": busy},
            ],
            "nothing_now": shown == 0,
            "later_count": len(mine) - shown,
            "unassigned_count": Task.objects.filter(edition=edition, assignee__isnull=True)
            .exclude(status=Task.Status.DONE)
            .count(),
            "next_day": next_day,
            "days_until": (next_day.date - today).days if next_day else None,
            "decisions": Decision.objects.filter(edition=edition)
            .select_related("event_day")
            .order_by("-created_at")[:3],
        },
    )


@org_required
def tasks(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)

    form = TaskForm(
        request.POST or None,
        edition=edition,
        initial={"assignee": request.user.pk},
        auto_id=NEW_IDS,
    )
    if (
        request.method == "POST"
        and form.is_valid()
        and limits.room_left(
            request,
            Task.objects.filter(edition=edition).count(),
            limits.MAX_TASKS_PER_EDITION,
            "taken",
        )
    ):
        task = form.save(commit=False)
        task.edition = edition
        task.created_by = request.user
        task.save()
        log(task, request.user, "Taak aangemaakt")
        notify.task_assigned(task, request.user)
        messages.success(request, "De taak is toegevoegd.")
        return back(request, "festival_tasks")

    scope = request.GET.get("toon", "mij")
    if scope not in {"mij", "alle", "klaar"}:
        scope = "mij"
    grouping = request.GET.get("per", "datum")
    if grouping not in GROUPINGS:
        grouping = "datum"
    query = search_term(request)

    items = (
        Task.objects.filter(edition=edition)
        .select_related("category", "assignee", "event_day")
        .annotate(
            subtask_total=_count(Subtask),
            subtask_done=_count(Subtask, done=True),
            attachment_total=_count(TaskAttachment),
            comment_total=_count(TaskEvent, kind=TaskEvent.Kind.COMMENT),
        )
        .order_by(F("due_date").asc(nulls_last=True), PRIORITY_RANK, "title")
    )
    if query:
        items = items.filter(
            Q(title__icontains=query)
            | Q(description__icontains=query)
            | Q(subtasks__title__icontains=query)
        ).distinct()
    open_items = items.exclude(status=Task.Status.DONE)
    counts = {
        "mij": open_items.filter(assignee=request.user).count(),
        "alle": open_items.count(),
        "klaar": items.filter(status=Task.Status.DONE).count(),
    }
    if scope == "mij":
        items = open_items.filter(assignee=request.user)
    elif scope == "alle":
        items = open_items
    else:
        items = items.filter(status=Task.Status.DONE).order_by("-completed_at")

    return render(
        request,
        "festival/tasks.html",
        {
            "edition": edition,
            "form": form,
            "scope": scope,
            "grouping": grouping,
            "groupings": GROUPINGS,
            "query": query,
            "counts": counts,
            "groups": _group_tasks(list(items), grouping, timezone.localdate()),
        },
    )


@org_required
def task_detail(request, task_id):
    task = get_object_or_404(
        Task.objects.select_related(
            "category", "assignee", "event_day", "created_by", "completed_by"
        ),
        pk=task_id,
    )
    subtasks = list(task.subtasks.select_related("done_by"))
    return render(
        request,
        "festival/task_detail.html",
        {
            "task": task,
            "subtasks": subtasks,
            "subtasks_done": sum(1 for item in subtasks if item.done),
            "attachments": task.attachments.defer("data", "thumbnail").select_related("uploaded_by"),
            "events": task.events.select_related("actor"),
            "subtask_form": SubtaskForm(auto_id="stap-%s"),
            "comment_form": CommentForm(),
            "max_files": MAX_FILES_PER_UPLOAD,
        },
    )


def _describe_changes(old, task):
    """Leesbare regels voor wat een bewerking veranderde."""
    lines = []
    if old["title"] != task.title:
        lines.append(f"Titel gewijzigd in: {task.title}")
    if old["assignee_id"] != task.assignee_id:
        lines.append(f"Toegewezen aan {task.assignee}" if task.assignee else "Niemand meer toegewezen")
    if old["due_date"] != task.due_date:
        lines.append(f"Klaar vóór {task.due_date:%d-%m-%Y}" if task.due_date else "Deadline weggehaald")
    if old["priority"] != task.priority:
        lines.append(f"Prioriteit: {task.get_priority_display().lower()}")
    if old["category_id"] != task.category_id:
        lines.append(f"Categorie: {task.category}" if task.category else "Categorie weggehaald")
    if old["event_day_id"] != task.event_day_id:
        lines.append(f"Eventdag: {task.event_day}" if task.event_day else "Eventdag weggehaald")
    if old["description"] != task.description:
        lines.append("Toelichting aangepast")
    if old["yearly"] != task.yearly:
        lines.append("Jaarlijkse taak" if task.yearly else "Niet meer jaarlijks")
    return lines


@org_required
def task_edit(request, task_id):
    task = get_object_or_404(Task, pk=task_id)
    old = {
        name: getattr(task, name)
        for name in (
            "title", "assignee_id", "due_date", "priority",
            "category_id", "event_day_id", "description", "yearly",
        )
    }
    form = TaskForm(request.POST or None, instance=task, edition=task.edition)
    if request.method == "POST" and form.is_valid():
        task = form.save()
        for line in _describe_changes(old, task):
            log(task, request.user, line)
        if old["assignee_id"] != task.assignee_id:
            notify.task_assigned(task, request.user)
        messages.success(request, "De taak is bijgewerkt.")
        return _to_task(task)
    return render(request, "festival/task_edit.html", {"form": form, "task": task})


@require_POST
@org_required
def task_status(request, task_id):
    task = get_object_or_404(Task, pk=task_id)
    status = request.POST.get("status", "")
    if status not in Task.Status.values:
        return back(request, "festival_tasks")
    if status != task.status:
        task.set_status(status, request.user)
        task.save(update_fields=["status", "completed_by", "completed_at"])
        log(
            task,
            request.user,
            {
                Task.Status.DONE: "Afgerond",
                Task.Status.BUSY: "Op bezig gezet",
                Task.Status.OPEN: "Weer opengezet",
            }[status],
        )
    messages.success(
        request,
        {
            Task.Status.DONE: f"Klaar: {task.title}",
            Task.Status.BUSY: f"Bezig: {task.title}",
            Task.Status.OPEN: f"Weer open: {task.title}",
        }[status],
    )
    return back(request, "festival_tasks")


@require_POST
@org_required
def task_delete(request, task_id):
    task = get_object_or_404(Task, pk=task_id)
    title = task.title
    record_event(
        "festival.task_deleted",
        target=task,
        details={
            "title": title,
            "steps": task.subtasks.count(),
            "attachments": task.attachments.count(),
            "comments": task.events.filter(kind=TaskEvent.Kind.COMMENT).count(),
        },
    )
    task.delete()
    messages.success(request, f"Verwijderd: {title}")
    return redirect("festival_tasks")


# --- Subtaken ----------------------------------------------------------------


@require_POST
@org_required
def subtask_add(request, task_id):
    task = get_object_or_404(Task, pk=task_id)
    form = SubtaskForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Vul in wat er moet gebeuren.")
    elif limits.room_left(
        request, task.subtasks.count(), limits.MAX_STEPS_PER_TASK, "stappen"
    ):
        subtask = form.save(commit=False)
        subtask.task = task
        last = task.subtasks.aggregate(last=Max("position"))["last"]
        subtask.position = (last or 0) + 1
        subtask.save()
    return _to_task(task, "stappen")


@require_POST
@org_required
def subtask_toggle(request, subtask_id):
    subtask = get_object_or_404(Subtask.objects.select_related("task"), pk=subtask_id)
    want = wanted(request, subtask.done)
    if want == subtask.done:
        return _to_task(subtask.task, "stappen")
    subtask.done = want
    subtask.done_by = request.user if subtask.done else None
    subtask.done_at = timezone.now() if subtask.done else None
    subtask.save(update_fields=["done", "done_by", "done_at"])
    log(
        subtask.task,
        request.user,
        f"{'Afgevinkt' if subtask.done else 'Vinkje weggehaald'}: {subtask.title}",
    )
    return _to_task(subtask.task, "stappen")


@require_POST
@org_required
def subtask_delete(request, subtask_id):
    subtask = get_object_or_404(Subtask.objects.select_related("task"), pk=subtask_id)
    task = subtask.task
    log(task, request.user, f"Stap verwijderd: {subtask.title}")
    subtask.delete()
    return _to_task(task, "stappen")


# --- Foto's en bijlagen ------------------------------------------------------


@require_POST
@org_required
def attachment_add(request, task_id):
    task = get_object_or_404(Task, pk=task_id)
    blocked = limits.limited(request, limits.UPLOAD)
    if blocked:
        return blocked
    added = store_uploads(
        request,
        existing=task.attachments.count(),
        create=lambda **fields: TaskAttachment.objects.create(task=task, **fields),
    )
    if added:
        text = "1 bijlage toegevoegd" if added == 1 else f"{added} bijlagen toegevoegd"
        log(task, request.user, text)
        messages.success(request, f"{text}.")
    return _to_task(task, "bijlagen")


@require_GET
@org_required
def attachment_file(request, attachment_id, thumbnail=False):
    return serve(fetch(TaskAttachment, attachment_id, thumbnail), thumbnail)


@require_POST
@org_required
def attachment_delete(request, attachment_id):
    attachment = get_object_or_404(
        TaskAttachment.objects.defer("data", "thumbnail").select_related("task"),
        pk=attachment_id,
    )
    task = attachment.task
    name = attachment.name
    attachment.delete()
    log(task, request.user, f"Bijlage verwijderd: {name}")
    return _to_task(task, "bijlagen")


# --- Reacties ----------------------------------------------------------------


@require_POST
@org_required
def comment_add(request, task_id):
    task = get_object_or_404(Task.objects.select_related("assignee", "created_by"), pk=task_id)
    form = CommentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Schrijf eerst een reactie.")
    elif limits.room_left(
        request,
        task.events.filter(kind=TaskEvent.Kind.COMMENT).count(),
        limits.MAX_COMMENTS_PER_TASK,
        "reacties",
    ):
        text = form.cleaned_data["text"]
        TaskEvent.objects.create(
            task=task, actor=request.user, kind=TaskEvent.Kind.COMMENT, text=text
        )
        notify.task_commented(task, request.user, text)
    return _to_task(task, "logboek")
