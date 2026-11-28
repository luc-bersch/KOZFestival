"""Takenlijsten en hun categorieën beheren.

De organisatie deelt haar taken zelf in: een lijst per onderwerp (Sponsoring,
Productie, Vergunning), en binnen een lijst categorieën. Dat doet ieder
organisatielid, niet alleen een beheerder: wie het werk doet, weet hoe het
ingedeeld moet zijn.

Een lijst hoort niet bij één editie. Verwijder je een lijst, dan blijven de
taken bestaan, zonder lijst; de categorieën van de lijst verdwijnen wel.
"""

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from uren.audit import record_event

from . import limits
from .access import org_required
from .forms import ListCategoryForm, TaskListForm
from .models import Category, Edition, Task, TaskList
from .shortcuts import NEW_IDS


def _to_lists(task_list=None):
    response = redirect("festival_task_lists")
    if task_list is not None:
        response["Location"] += f"#lijst-{task_list.pk}"
    return response


def _next_position(queryset):
    return (queryset.aggregate(last=Max("position"))["last"] or 0) + 1


@transaction.atomic
def move(siblings, item, direction):
    """Zet ``item`` één plek omhoog of omlaag tussen zijn buren en nummert de
    rij opnieuw, zodat de volgorde altijd eenduidig is."""
    order = list(siblings.order_by("position", "name", "pk"))
    index = next((i for i, other in enumerate(order) if other.pk == item.pk), None)
    if index is None:
        return
    target = index - 1 if direction == "omhoog" else index + 1
    if 0 <= target < len(order):
        order[index], order[target] = order[target], order[index]
    for position, other in enumerate(order, start=1):
        if other.position != position:
            type(other).objects.filter(pk=other.pk).update(position=position)


@org_required
def task_lists(request):
    form = TaskListForm(request.POST or None, auto_id=NEW_IDS)
    if request.method == "POST" and form.is_valid():
        if limits.room_left(request, TaskList.objects.count(), limits.MAX_TASK_LISTS, "lijsten"):
            task_list = form.save(commit=False)
            task_list.created_by = request.user
            task_list.position = _next_position(TaskList.objects.all())
            task_list.save()
            messages.success(request, f"De lijst {task_list.name} is er. Voeg nu de categorieën toe.")
            return _to_lists(task_list)
        return _to_lists()

    edition = Edition.current()
    lists = list(
        TaskList.objects.annotate(
            open_total=Count(
                "tasks",
                filter=Q(tasks__edition=edition) & ~Q(tasks__status=Task.Status.DONE),
            )
        )
        # Bij een telling vervalt de standaardvolgorde van het model.
        .order_by("position", "name")
        .prefetch_related("categories")
    )
    return render(
        request,
        "festival/task_lists.html",
        {"form": form, "lists": lists, "edition": edition},
    )


@org_required
def task_list_edit(request, list_id):
    task_list = get_object_or_404(TaskList, pk=list_id)
    form = TaskListForm(request.POST or None, instance=task_list)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "De lijst is bijgewerkt.")
        return _to_lists(task_list)
    return render(
        request,
        "festival/task_list_edit.html",
        {
            "form": form,
            "title": task_list.name,
            "heading": "Lijst aanpassen",
            "delete_url": reverse("festival_task_list_delete", args=[task_list.pk]),
            "delete_confirm": (
                f"Lijst {task_list.name} verwijderen?\n"
                "De taken blijven bestaan, zonder lijst. De categorieën van deze lijst verdwijnen."
            ),
        },
    )


@require_POST
@org_required
def task_list_delete(request, list_id):
    task_list = get_object_or_404(TaskList, pk=list_id)
    name = task_list.name
    record_event(
        "festival.task_list_deleted",
        target=task_list,
        details={
            "name": name,
            "tasks": task_list.tasks.count(),
            "categories": task_list.categories.count(),
        },
    )
    task_list.delete()
    messages.success(request, f"De lijst {name} is verwijderd. De taken staan nu onder Zonder lijst.")
    return _to_lists()


@require_POST
@org_required
def task_list_move(request, list_id):
    task_list = get_object_or_404(TaskList, pk=list_id)
    move(TaskList.objects.all(), task_list, request.POST.get("richting"))
    return _to_lists(task_list)


@require_POST
@org_required
def list_category_add(request, list_id):
    task_list = get_object_or_404(TaskList, pk=list_id)
    form = ListCategoryForm(request.POST, task_list=task_list)
    if not form.is_valid():
        messages.error(request, " ".join(form.errors.get("name", ["Vul een naam in."])))
    elif limits.room_left(
        request, task_list.categories.count(), limits.MAX_CATEGORIES_PER_LIST, "categorieën"
    ):
        category = form.save(commit=False)
        category.position = _next_position(task_list.categories.all())
        category.save()
    return _to_lists(task_list)


def _own_category(category_id):
    """Een categorie van een lijst. De algemene categorieën beheert een
    beheerder onder Inrichting en zijn hier niet te bereiken."""
    return get_object_or_404(
        Category.objects.select_related("task_list"), pk=category_id, task_list__isnull=False
    )


@org_required
def list_category_edit(request, category_id):
    category = _own_category(category_id)
    form = ListCategoryForm(request.POST or None, instance=category, task_list=category.task_list)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "De categorie is bijgewerkt.")
        return _to_lists(category.task_list)
    in_use = Task.objects.filter(category=category).count()
    return render(
        request,
        "festival/task_list_edit.html",
        {
            "form": form,
            "title": category.name,
            "heading": "Categorie aanpassen",
            "delete_url": reverse("festival_list_category_delete", args=[category.pk]),
            "delete_confirm": (
                f"Categorie {category.name} verwijderen?\n"
                + (
                    f"{in_use} ta{'ak' if in_use == 1 else 'ken'} blijven bestaan, zonder categorie."
                    if in_use
                    else "Er hangen geen taken aan."
                )
            ),
        },
    )


@require_POST
@org_required
def list_category_delete(request, category_id):
    category = _own_category(category_id)
    task_list, name = category.task_list, category.name
    category.delete()
    messages.success(request, f"Categorie {name} is verwijderd.")
    return _to_lists(task_list)


@require_POST
@org_required
def list_category_move(request, category_id):
    category = _own_category(category_id)
    move(category.task_list.categories.all(), category, request.POST.get("richting"))
    return _to_lists(category.task_list)
