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
from django.conf import settings
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import urlencode
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from uren.audit import record_event

from . import limits, notify, task_ask, weekly
from .access import org_required, org_users
from .files import MAX_FILES_PER_UPLOAD, fetch, serve, store_uploads
from .forms import CommentForm, SubtaskForm, TaskForm
from .models import (
    Category,
    Decision,
    Edition,
    Meeting,
    Phase,
    EventDay,
    Subtask,
    Task,
    TaskAttachment,
    TaskEvent,
    TaskList,
    WeeklyMail,
)
from .shortcuts import NEW_IDS, as_id, back, no_edition, search_term, to_anchor, wanted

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


def people_for(user):
    """De keuzelijst Wie: jijzelf bovenaan, dan de rest op naam."""
    people = [{"pk": person.pk, "label": str(person)} for person in org_users()]
    mine = [person for person in people if person["pk"] == user.pk]
    for person in mine:
        person["label"] = f"Ik ({person['label']})"
    return mine + [person for person in people if person["pk"] != user.pk]


def log(task, actor, text):
    """Eén regel in het logboek van de taak."""
    return TaskEvent.objects.create(
        task=task, actor=actor, kind=TaskEvent.Kind.CHANGE, text=text
    )


def _to_task(task, anchor=""):
    return to_anchor("festival_task", task.pk, anchor)


NO_CATEGORY_KEY = (1, 0, "")


def _category_key(category):
    """Categorieën in de volgorde die de lijst ze geeft, dan op naam."""
    return (0, category.position, category.name.casefold())


def _group_tasks(tasks, grouping, today):
    """Verdeelt taken over koppen. Groepen zonder waarde komen onderaan."""
    groups = {}

    def add(key, heading, task, category=None):
        groups.setdefault(
            key, {"heading": heading, "tasks": [], "category": category, "key": key}
        )["tasks"].append(task)

    for task in tasks:
        if grouping == "categorie":
            if task.category:
                add(_category_key(task.category), task.category.name, task, task.category)
            else:
                add(NO_CATEGORY_KEY, "Zonder categorie", task)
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
            "unassigned_count": Task.objects.filter(
                edition=edition, assignee__isnull=True, act__isnull=True, phase=Phase.BEFORE
            )
            .exclude(status=Task.Status.DONE)
            .count(),
            "next_day": next_day,
            "days_until": (next_day.date - today).days if next_day else None,
            "decisions": Decision.objects.filter(edition=edition)
            .select_related("event_day")
            .order_by("-created_at")[:3],
            # C13: wat er verder deze week speelt, en de weekmail.
            "week": {
                "deadlines": weekly.deadlines_of_others(edition, request.user, today),
                "signups": weekly.new_signups(today),
            },
            "week_mail": not WeeklyMail.objects.filter(user=request.user, by_mail=False).exists(),
            "mail_on": bool(settings.EMAIL_HOST and request.user.email),
        },
    )


@require_POST
@org_required
def week_mail(request):
    """Het weekoverzicht op maandag ook per mail, of niet."""
    wanted = request.POST.get("by_mail") == "1"
    WeeklyMail.objects.update_or_create(user=request.user, defaults={"by_mail": wanted})
    record_event("festival.week_mail", details={"on": wanted})
    messages.success(request, "Je krijgt het weekoverzicht ook per mail." if wanted else "Geen weekoverzicht meer per mail.")
    return redirect("festival_home")


def _link(params, **changes):
    """Het adres van dit scherm met één of meer keuzes anders. Lege keuzes
    vallen weg, zodat een adres kort en deelbaar blijft."""
    merged = {**params, **changes}
    query = urlencode({key: value for key, value in merged.items() if value not in ("", None)})
    return f"?{query}" if query else "?"


def _chosen_list(request, lists):
    """(lijst of None, alleen taken zonder lijst?) volgens ``?lijst=``."""
    chosen = request.GET.get("lijst", "")
    if chosen == "geen":
        return None, True
    return next((item for item in lists if str(item.pk) == chosen), None), False


@org_required
def tasks(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    # Twee lijsten van de organisatie: wat er vooraf moet gebeuren (de
    # actielijst, in te delen in lijsten) en wat er na afloop nog moet.
    phase = request.GET.get("fase", "")
    if phase not in Phase.values:
        phase = Phase.BEFORE
    after = phase == Phase.AFTER
    lists = [] if after else list(TaskList.objects.all())
    current, loose = _chosen_list(request, lists)

    people = people_for(request.user)
    form = TaskForm(
        request.POST or None,
        edition=edition,
        initial={
            "assignee": request.user.pk,
            "task_list": current.pk if current else None,
            "phase": phase,
            "yearly": after,
        },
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

    # In een lijst kijk je standaard naar alles, per categorie: het bord van
    # die lijst. Zonder lijst blijft het wat het was: mijn taken op datum.
    in_list = current is not None or loose
    scope = request.GET.get("toon", "")
    if scope not in {"mij", "alle", "niemand", "klaar"}:
        scope = "alle" if in_list or after else "mij"
    grouping = request.GET.get("per", "")
    if grouping not in GROUPINGS:
        grouping = "categorie" if current else "datum"
    query = search_term(request)

    # Riderregels zijn ook taken, maar horen bij hun band (Bouw en breek).
    in_edition = Task.objects.filter(edition=edition, phase=phase, act__isnull=True)
    scoped = in_edition
    if current:
        scoped = scoped.filter(task_list=current)
    elif loose:
        scoped = scoped.filter(task_list__isnull=True)

    # De categorieën om op te filteren: die van de lijst, plus wat de taken
    # hier verder gebruiken.
    used = set(scoped.exclude(category__isnull=True).values_list("category_id", flat=True))
    wanted_categories = Q(pk__in=used)
    if current:
        wanted_categories |= Q(task_list=current, active=True)
    categories = list(
        Category.objects.filter(wanted_categories)
        .select_related("task_list")
        .order_by(
            F("task_list__position").asc(nulls_first=True), "task_list__name", "position", "name"
        )
    )
    cat = request.GET.get("cat", "")
    category = next((item for item in categories if str(item.pk) == cat), None)
    if category is None and cat != "geen":
        cat = ""

    items = (
        scoped.select_related("category", "assignee", "event_day", "task_list")
        .annotate(
            subtask_total=_count(Subtask),
            subtask_done=_count(Subtask, done=True),
            attachment_total=_count(TaskAttachment),
            comment_total=_count(TaskEvent, kind=TaskEvent.Kind.COMMENT),
        )
        .order_by(F("due_date").asc(nulls_last=True), PRIORITY_RANK, "title")
    )
    if category:
        items = items.filter(category=category)
    elif cat == "geen":
        items = items.filter(category__isnull=True)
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
        "niemand": open_items.filter(assignee__isnull=True).count(),
        "klaar": items.filter(status=Task.Status.DONE).count(),
    }
    if scope == "mij":
        items = open_items.filter(assignee=request.user)
    elif scope == "alle":
        items = open_items
    elif scope == "niemand":
        items = open_items.filter(assignee__isnull=True)
    else:
        items = items.filter(status=Task.Status.DONE).order_by("-completed_at")

    groups = _group_tasks(list(items), grouping, timezone.localdate())
    board = bool(current) and grouping == "categorie" and scope != "klaar" and not query and not cat
    if board:
        # Het bord toont elke categorie van de lijst, ook als hij leeg is: zo
        # zie je de indeling en kun je er meteen een taak onder typen.
        shown = {group["category"].pk for group in groups if group["category"]}
        for item in categories:
            if item.task_list_id == current.pk and item.active and item.pk not in shown:
                groups.append(
                    {"heading": item.name, "tasks": [], "category": item, "key": _category_key(item)}
                )
        if all(group["category"] for group in groups):
            groups.append(
                {"heading": "Zonder categorie", "tasks": [], "category": None, "key": NO_CATEGORY_KEY}
            )
        groups.sort(key=lambda group: group["key"])

    open_per_list = dict(
        in_edition.exclude(status=Task.Status.DONE)
        .values_list("task_list")
        .annotate(total=Count("pk"))
        .order_by()
    )
    chosen = str(current.pk) if current else ("geen" if loose else "")
    params = {
        "fase": phase if after else "",
        "lijst": chosen,
        "cat": cat,
        "toon": scope,
        "per": grouping,
        "q": query,
    }
    list_chips = [
        {
            "label": "Alle taken",
            "url": "?",
            "current": not in_list,
            "count": sum(open_per_list.values()),
        }
    ]
    list_chips += [
        {
            "label": item.name,
            "url": _link({}, lijst=item.pk),
            "current": item == current,
            "count": open_per_list.get(item.pk, 0),
        }
        for item in lists
    ]
    if lists and (open_per_list.get(None) or loose):
        list_chips.append(
            {
                "label": "Zonder lijst",
                "url": _link({}, lijst="geen"),
                "current": loose,
                "count": open_per_list.get(None, 0),
            }
        )
    category_chips = []
    if categories:
        category_chips = [
            {"label": "Alle categorieën", "url": _link(params, cat=""), "current": not cat}
        ]
        category_chips += [
            {
                "label": item.name
                if current or not item.task_list_id
                else f"{item.task_list} · {item.name}",
                "url": _link(params, cat=item.pk),
                "current": item == category,
            }
            for item in categories
        ]
        category_chips.append(
            {"label": "Zonder categorie", "url": _link(params, cat="geen"), "current": cat == "geen"}
        )

    return render(
        request,
        "festival/tasks.html",
        {
            "edition": edition,
            "form": form,
            "scope": scope,
            "grouping": grouping,
            "query": query,
            "counts": counts,
            "groups": groups,
            "lists": lists,
            "task_phase": phase,
            "after": after,
            "current_list": current,
            "loose": loose,
            "board": board,
            "list_chips": list_chips,
            "category_chips": category_chips,
            "scope_chips": [
                {
                    "label": label,
                    "url": _link(params, toon=key),
                    "current": scope == key,
                    "count": counts[key],
                }
                for key, label in (("mij", "Van mij"), ("alle", "Iedereen"), ("niemand", "Nog niemand"), ("klaar", "Klaar"))
            ],
            "grouping_label": GROUPINGS[grouping],
            # In de algemene weergave staat de categorie in het menu; de knop
            # noemt hem dan, anders zie je niet dat er gefilterd wordt.
            "current_category_label": (
                category.name if category else ("Zonder categorie" if cat == "geen" else "")
            ),
            "grouping_links": [
                {"label": f"Per {label.lower()}", "url": _link(params, per=key), "current": grouping == key}
                for key, label in GROUPINGS.items()
            ],
            "hidden": {key: value for key, value in params.items() if value and key != "q"},
            "people": people,
            "people_ids": {person["pk"] for person in people},
            "quick": {
                # Wie je het laatst koos blijft staan: zo wijs je een rij
                # taken uit een overleg achter elkaar aan dezelfde toe.
                "who": request.user.pk if scope == "mij" else request.session.get(QUICK_WHO),
                "list": chosen if current else "",
                "cat": category.pk if category else "",
                "scope": scope,
                "phase": phase,
            },
        },
    )


QUICK_WHO = "taak_snel_wie"


@require_POST
@org_required
def task_assign(request, task_id):
    """Een taak aan iemand geven (of aan niemand) met één keuze in de lijst,
    zonder het hele formulier."""
    task = get_object_or_404(Task, pk=task_id)
    raw = request.POST.get("assignee", "")
    person = org_users().filter(pk=as_id(raw)).first() if raw else None
    if raw and person is None:
        messages.error(request, "Die persoon kan geen taken krijgen.")
        return back(request, "festival_tasks")
    if (person.pk if person else None) != task.assignee_id:
        task.assignee = person
        task.save(update_fields=["assignee"])
        # Een ander krijgt de taak: die is over deze deadline nog niet herinnerd.
        Task.objects.filter(pk=task.pk).update(reminded_soon_for=None, reminded_late_for=None)
        log(task, request.user, f"Toegewezen aan {person}" if person else "Niemand meer toegewezen")
        notify.task_assigned(task, request.user)
    messages.success(request, f"{task.title}: voor {person}" if person else f"{task.title}: nog niemand")
    return back(request, "festival_tasks")


@require_POST
@org_required
def task_quick_add(request):
    """Een taak toevoegen door alleen de titel te typen, onder een categorie
    of bovenaan een lijst. De rest vul je later in, als het nodig is."""
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    title = " ".join(request.POST.get("title", "").replace("\x00", "").split())[:160]
    if not title:
        messages.error(request, "Typ eerst wat er moet gebeuren.")
        return back(request, "festival_tasks")
    task_list = TaskList.objects.filter(pk=as_id(request.POST.get("lijst"))).first()
    category = Category.objects.filter(pk=as_id(request.POST.get("cat")), active=True).first()
    if category is not None and category.task_list_id:
        task_list = category.task_list  # de categorie bepaalt de lijst
    # Getypt op de pagina van een overleg: dan hoort de actie daarbij.
    meeting = Meeting.objects.filter(pk=as_id(request.POST.get("overleg")), edition=edition).first()
    after = request.POST.get("fase") == Phase.AFTER
    if after:
        task_list = None
        if category is not None and category.task_list_id:
            category = None
    # Wie: de keuze naast het typvak. Zonder die keuze (een oud scherm) geldt
    # wat er altijd gold: in "Van mij" is de taak voor jezelf.
    if "wie" in request.POST:
        assignee = org_users().filter(pk=as_id(request.POST.get("wie"))).first()
        request.session[QUICK_WHO] = assignee.pk if assignee else None
    else:
        assignee = request.user if request.POST.get("toon") == "mij" else None
    if limits.room_left(
        request, Task.objects.filter(edition=edition).count(), limits.MAX_TASKS_PER_EDITION, "taken"
    ):
        task = Task.objects.create(
            edition=edition,
            title=title,
            task_list=task_list,
            category=category,
            phase=Phase.AFTER if after else Phase.BEFORE,
            # Wat na afloop moet, moet dat volgend jaar meestal weer.
            yearly=after,
            assignee=assignee,
            meeting=meeting,
            created_by=request.user,
        )
        log(task, request.user, "Taak aangemaakt")
        notify.task_assigned(task, request.user)
        # Op Start staat alleen wat deze week af moet; zonder melding leek
        # een taak zonder datum daar in het niets te verdwijnen.
        other = assignee is not None and assignee.pk != request.user.pk
        messages.success(request, f"Toegevoegd voor {assignee}: {task.title}" if other else f"Toegevoegd: {task.title}")
    return back(request, "festival_tasks")


@org_required
def task_detail(request, task_id):
    task = get_object_or_404(
        Task.objects.select_related(
            "category", "task_list", "assignee", "event_day", "created_by", "completed_by", "contact"
        ),
        pk=task_id,
    )
    subtasks = list(task.subtasks.select_related("done_by"))
    people = people_for(request.user)
    return render(
        request,
        "festival/task_detail.html",
        {
            "task": task,
            "ask": task_ask.links(task),
            "task_phase": task.phase,
            "subtasks": subtasks,
            "subtasks_done": sum(1 for item in subtasks if item.done),
            "attachments": task.attachments.defer("data", "thumbnail").select_related("uploaded_by"),
            "events": task.events.select_related("actor"),
            "people": people,
            "people_ids": {person["pk"] for person in people},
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
    if old["task_list_id"] != task.task_list_id:
        lines.append(f"Lijst: {task.task_list}" if task.task_list else "Uit de lijst gehaald")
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
            "category_id", "event_day_id", "description", "yearly", "task_list_id",
        )
    }
    form = TaskForm(request.POST or None, instance=task, edition=task.edition)
    if request.method == "POST" and form.is_valid():
        task = form.save()
        for line in _describe_changes(old, task):
            log(task, request.user, line)
        if old["assignee_id"] != task.assignee_id:
            # Een ander krijgt de taak: die is over deze deadline nog niet
            # herinnerd.
            Task.objects.filter(pk=task.pk).update(reminded_soon_for=None, reminded_late_for=None)
            notify.task_assigned(task, request.user)
        messages.success(request, "De taak is bijgewerkt.")
        return _to_task(task)
    return render(request, "festival/task_edit.html", {"form": form, "task": task, "task_phase": task.phase})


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
    return back(request, "festival_tasks")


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
    # De uploadlimiet telt de toegangscontrole al (festival/access.py).
    added = store_uploads(
        request,
        existing=task.attachments.count,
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
