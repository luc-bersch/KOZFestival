"""Besluiten en de inrichting van de organisatiemodule."""

import hashlib
import hmac

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from uren.audit import record_event
from uren.security import passkey_required, require_recent_passkey
from uren.decorators import admin_required

from . import limits, retention, security_status
from .access import org_required, org_users
from .forms import CategoryForm, DecisionForm, EditionForm, EventDayForm
from .models import Category, Decision, Edition, EventDay
from .rollover import copy_yearly, day_added, pending_yearly_count, refresh_deadlines
from .shortcuts import NEW_IDS, back, no_edition, search_term


# --- Besluiten ---------------------------------------------------------------


@org_required
def decisions(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)

    form = DecisionForm(request.POST or None, edition=edition, auto_id=NEW_IDS)
    if (
        request.method == "POST"
        and form.is_valid()
        and limits.room_left(
            request,
            Decision.objects.filter(edition=edition).count(),
            limits.MAX_DECISIONS_PER_EDITION,
            "besluiten",
        )
    ):
        decision = form.save(commit=False)
        decision.edition = edition
        decision.created_by = request.user
        decision.save()
        messages.success(request, "Het besluit is vastgelegd.")
        return back(request, "festival_decisions")

    query = search_term(request)
    grouping = request.GET.get("per", "dag")
    if grouping not in {"dag", "datum"}:
        grouping = "dag"
    items = Decision.objects.filter(edition=edition).select_related(
        "event_day", "category", "created_by", "meeting"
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
    old = {"title": decision.title, "text": _fingerprint(decision.text)}
    if request.method == "POST" and form.is_valid():
        decision = form.save(commit=False)
        decision.updated_by = request.user
        decision.updated_at = timezone.now()
        decision.save()
        new = {"title": decision.title, "text": _fingerprint(decision.text)}
        if new != old:
            # Een besluit is een afspraak en mag niet ongemerkt veranderen. Het
            # log houdt de titel en een vingerafdruk van de tekst bij, niet de
            # tekst zelf: daar kunnen namen en bedragen in staan, en het log
            # blijft zeven jaar.
            record_event(
                "festival.decision_updated",
                target=decision,
                details={"old": old, "new": new},
            )
        messages.success(request, "Het besluit is bijgewerkt.")
        return redirect("festival_decisions")
    return render(
        request, "festival/decision_edit.html", {"form": form, "decision": decision}
    )


def _fingerprint(text):
    """Lengte en een vingerafdruk van een tekst: genoeg om te zien dát hij
    veranderde en om een bewaarde kopie te controleren, zonder de inhoud te
    bewaren. Met de sleutel van de app (HMAC), zodat wie alleen het log heeft
    een korte tekst als "Wordt 2,50" niet kan raden en narekenen."""
    digest = hmac.new(settings.SECRET_KEY.encode(), text.encode(), hashlib.sha256).hexdigest()[:16]
    return f"{len(text)} tekens, vingerafdruk {digest}"


@require_POST
@org_required
def decision_delete(request, decision_id):
    decision = get_object_or_404(Decision, pk=decision_id)
    title = decision.title
    record_event(
        "festival.decision_deleted",
        target=decision,
        details={"title": title, "text": _fingerprint(decision.text), "decided_on": str(decision.decided_on)},
    )
    decision.delete()
    messages.success(request, f"Verwijderd: {title}")
    return back(request, "festival_decisions")


# --- Inrichting (alleen beheerders) --------------------------------------------


@admin_required
def setup(request):
    edition = Edition.current()
    forms = {
        "edition": EditionForm(prefix="editie", initial={"is_current": True}),
        "category": CategoryForm(prefix="categorie", initial={"active": True}),
        "day": EventDayForm(prefix="dag", edition=edition) if edition else None,
    }
    action = request.POST.get("action", "")
    if request.method == "POST" and action == "edition":
        forms["edition"] = form = EditionForm(request.POST, prefix="editie")
        if form.is_valid():
            new_edition = form.save()
            record_event(
                "festival.edition_created",
                target=new_edition,
                details={"name": new_edition.name, "current": new_edition.is_current},
            )
            copied = copy_yearly(new_edition, request.user) if new_edition.is_current else None
            messages.success(
                request,
                "De editie is toegevoegd." + (f" {copied.sentence}" if copied and copied.total else ""),
            )
            return redirect("festival_setup")
    elif request.method == "POST" and action == "yearly" and edition:
        copied = copy_yearly(edition, request.user)
        messages.success(request, copied.sentence if copied.total else "Er viel niets over te nemen.")
        return redirect("festival_setup")
    elif request.method == "POST" and action == "day" and edition:
        forms["day"] = form = EventDayForm(request.POST, prefix="dag", edition=edition)
        if form.is_valid():
            day_added(form.save())
            messages.success(request, "De eventdag is toegevoegd.")
            return redirect("festival_setup")
    elif request.method == "POST" and action == "retention":
        # Weg is weg: met toestel, als de beheerder er een heeft.
        require_recent_passkey(request)
        with transaction.atomic():
            done = retention.run()
            record_event("festival.retention_run", details=done.counts())
        messages.success(request, "Opgeruimd." if done.total else "Er was niets op te ruimen.")
        return redirect(f"{reverse('festival_setup')}#bewaren")
    elif request.method == "POST" and action == "retention_keep":
        pk = request.POST.get("id", "")
        name = retention.keep(request.POST.get("kind", ""), int(pk), request.user) if pk.isdecimal() else None
        if name:
            record_event("festival.retention_kept", details={"kind": request.POST.get("kind", "")})
            messages.success(request, f"{name} blijft bewaard.")
        return redirect(f"{reverse('festival_setup')}#bewaren")
    elif request.method == "POST" and action == "category":
        forms["category"] = form = CategoryForm(request.POST, prefix="categorie")
        if form.is_valid():
            form.save()
            messages.success(request, "De categorie is toegevoegd.")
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
            "yearly_pending": pending_yearly_count(edition) if edition else 0,
            "security": security_status.checks(request),
            "retention": retention.plan(),
            "retention_passkey": passkey_required(request.user, purpose="privileged"),
            "retention_years": settings.PRIVACY_ORG_RETENTION_YEARS,
            "forms": forms,
            "open_form": action if request.method == "POST" else "",
        },
    )


@admin_required
def edition_edit(request, edition_id):
    edition = get_object_or_404(Edition, pk=edition_id)
    form = EditionForm(request.POST or None, instance=edition)
    if request.method == "POST" and form.is_valid():
        edition = form.save()
        record_event(
            "festival.edition_updated",
            target=edition,
            details={"name": edition.name, "current": edition.is_current},
        )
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
        # Naam, datum of soort kan zijn veranderd: koppelingen en deadlines
        # van overgenomen taken gaan mee.
        day_added(form.save())
        messages.success(request, "De eventdag is bijgewerkt.")
        return redirect("festival_setup")
    return render(
        request,
        "festival/setup_edit.html",
        {
            "form": form,
            "title": day.name,
            "delete_url": reverse("festival_day_delete", args=[day.pk]),
            "delete_confirm": f"Eventdag {day.name} verwijderen?\nTaken en besluiten van deze dag blijven bestaan, zonder dag. Het draaiboek van deze dag verdwijnt.",
        },
    )


@require_POST
@admin_required
def day_delete(request, day_id):
    day = get_object_or_404(EventDay, pk=day_id)
    name = day.name
    record_event(
        "festival.day_deleted",
        target=day,
        details={
            "name": name,
            "date": str(day.date),
            "edition": day.edition.name,
            "run_items": day.run_items.count(),
        },
    )
    edition = day.edition
    day.delete()
    refresh_deadlines(edition)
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
