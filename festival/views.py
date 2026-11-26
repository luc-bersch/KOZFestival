from django.contrib import messages
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from uren.decorators import admin_required

from .access import org_required, org_users
from .forms import (
    CategoryForm,
    DecisionForm,
    EditionForm,
    EventDayForm,
    MemberAddForm,
)
from .models import Category, Decision, Edition, EventDay, OrgMember
from .rollover import copy_yearly_tasks, day_added, pending_yearly

def _back(request, fallback):
    """Terug naar de lijst waar de actie vandaan kwam, met filters en al."""
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(target)
    return redirect(fallback)


def _no_edition(request):
    return render(request, "festival/no_edition.html")


# --- Besluiten ---------------------------------------------------------------


@org_required
def decisions(request):
    edition = Edition.current()
    if edition is None:
        return _no_edition(request)

    form = DecisionForm(request.POST or None, edition=edition)
    if request.method == "POST" and form.is_valid():
        decision = form.save(commit=False)
        decision.edition = edition
        decision.created_by = request.user
        decision.save()
        messages.success(request, "Het besluit is vastgelegd.")
        return _back(request, "festival_decisions")

    query = request.GET.get("q", "").strip()
    grouping = request.GET.get("per", "dag")
    if grouping not in {"dag", "datum"}:
        grouping = "dag"
    items = Decision.objects.filter(edition=edition).select_related(
        "event_day", "category", "created_by"
    )
    if query:
        items = items.filter(Q(title__icontains=query) | Q(text__icontains=query))

    groups = {}
    for item in items:
        if grouping == "dag":
            if item.event_day:
                key = (1, str(item.event_day.date), item.event_day.name)
                heading = item.event_day
            else:
                key, heading = (0, "", ""), "Algemeen"
        else:
            key = (-item.decided_on.toordinal(),)
            heading = item.decided_on
        groups.setdefault(key, {"heading": heading, "items": []})["items"].append(item)

    return render(
        request,
        "festival/decisions.html",
        {
            "edition": edition,
            "form": form,
            "query": query,
            "grouping": grouping,
            "groups": [groups[key] for key in sorted(groups)],
            "total": Decision.objects.filter(edition=edition).count(),
        },
    )


@org_required
def decision_edit(request, decision_id):
    decision = get_object_or_404(Decision, pk=decision_id)
    form = DecisionForm(
        request.POST or None, instance=decision, edition=decision.edition
    )
    if request.method == "POST" and form.is_valid():
        decision = form.save(commit=False)
        decision.updated_by = request.user
        decision.updated_at = timezone.now()
        decision.save()
        messages.success(request, "Het besluit is bijgewerkt.")
        return redirect("festival_decisions")
    return render(
        request, "festival/decision_edit.html", {"form": form, "decision": decision}
    )


@require_POST
@org_required
def decision_delete(request, decision_id):
    decision = get_object_or_404(Decision, pk=decision_id)
    title = decision.title
    decision.delete()
    messages.success(request, f"Verwijderd: {title}")
    return _back(request, "festival_decisions")


# --- Inrichting (alleen beheerders) --------------------------------------------


@admin_required
def setup(request):
    edition = Edition.current()
    forms = {
        "edition": EditionForm(prefix="editie", initial={"is_current": True}),
        "category": CategoryForm(prefix="categorie", initial={"active": True}),
        "member": MemberAddForm(prefix="lid"),
        "day": EventDayForm(prefix="dag", edition=edition) if edition else None,
    }
    action = request.POST.get("action", "")
    if request.method == "POST" and action == "edition":
        forms["edition"] = form = EditionForm(request.POST, prefix="editie")
        if form.is_valid():
            new_edition = form.save()
            copied = copy_yearly_tasks(new_edition, request.user) if new_edition.is_current else 0
            messages.success(
                request,
                "De editie is toegevoegd."
                + (f" {copied} jaarlijkse ta{'ak' if copied == 1 else 'ken'} overgenomen." if copied else ""),
            )
            return redirect("festival_setup")
    elif request.method == "POST" and action == "yearly" and edition:
        copied = copy_yearly_tasks(edition, request.user)
        messages.success(request, f"{copied} jaarlijkse ta{'ak' if copied == 1 else 'ken'} overgenomen in {edition}.")
        return redirect("festival_setup")
    elif request.method == "POST" and action == "day" and edition:
        forms["day"] = form = EventDayForm(request.POST, prefix="dag", edition=edition)
        if form.is_valid():
            day_added(form.save())
            messages.success(request, "De eventdag is toegevoegd.")
            return redirect("festival_setup")
    elif request.method == "POST" and action == "category":
        forms["category"] = form = CategoryForm(request.POST, prefix="categorie")
        if form.is_valid():
            form.save()
            messages.success(request, "De categorie is toegevoegd.")
            return redirect("festival_setup")
    elif request.method == "POST" and action == "member":
        forms["member"] = form = MemberAddForm(request.POST, prefix="lid")
        if form.is_valid():
            user = form.cleaned_data["user"]
            OrgMember.objects.get_or_create(
                user=user, defaults={"added_by": request.user}
            )
            messages.success(request, f"{user} hoort nu bij de organisatie.")
            return redirect("festival_setup")

    return render(
        request,
        "festival/setup.html",
        {
            "edition": edition,
            "editions": Edition.objects.all(),
            "days": edition.days.all() if edition else [],
            "categories": Category.objects.all(),
            "members": org_users(),
            "yearly_pending": pending_yearly(edition).count() if edition else 0,
            "forms": forms,
            "open_form": action if request.method == "POST" else "",
        },
    )


@admin_required
def edition_edit(request, edition_id):
    edition = get_object_or_404(Edition, pk=edition_id)
    form = EditionForm(request.POST or None, instance=edition)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "De editie is bijgewerkt.")
        return redirect("festival_setup")
    return render(
        request,
        "festival/setup_edit.html",
        {"form": form, "title": edition.name},
    )


@admin_required
def day_edit(request, day_id):
    day = get_object_or_404(EventDay, pk=day_id)
    form = EventDayForm(request.POST or None, instance=day, edition=day.edition)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "De eventdag is bijgewerkt.")
        return redirect("festival_setup")
    return render(
        request,
        "festival/setup_edit.html",
        {
            "form": form,
            "title": day.name,
            "delete_url": reverse("festival_day_delete", args=[day.pk]),
            "delete_confirm": f"Eventdag {day.name} verwijderen?\nTaken en besluiten van deze dag blijven bestaan, zonder dag.",
        },
    )


@require_POST
@admin_required
def day_delete(request, day_id):
    day = get_object_or_404(EventDay, pk=day_id)
    name = day.name
    day.delete()
    messages.success(request, f"Eventdag {name} is verwijderd.")
    return redirect("festival_setup")


@admin_required
def category_edit(request, category_id):
    category = get_object_or_404(Category, pk=category_id)
    form = CategoryForm(request.POST or None, instance=category)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "De categorie is bijgewerkt.")
        return redirect("festival_setup")
    return render(
        request,
        "festival/setup_edit.html",
        {"form": form, "title": category.name},
    )


@require_POST
@admin_required
def member_remove(request, user_id):
    membership = get_object_or_404(OrgMember, user_id=user_id)
    name = str(membership.user)
    try:
        membership.delete()
    except ProtectedError:
        messages.error(request, f"{name} kan niet worden verwijderd.")
    else:
        messages.success(request, f"{name} hoort niet meer bij de organisatie.")
    return redirect("festival_setup")
