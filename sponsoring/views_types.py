"""De ticketsoorten van de editie (KOZ Cantus, KOZ Weekender, KOZ Kids kind)
met hun gewone prijs. Een deal rekent ermee: tegen de gewone prijs, met korting
of gratis. De vrijkaartenlijst verdeelt haar kaarten over dezelfde soorten."""

from django.contrib import messages
from django.db import transaction
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from festival.access import org_required
from festival.models import Edition
from festival.shortcuts import NEW_IDS, no_edition
from uren.audit import record_event

from . import limits, services
from .forms import TicketTypeForm
from .models import TicketType


def _previous(edition):
    return (
        Edition.objects.exclude(pk=edition.pk)
        .filter(ticket_types__isnull=False)
        .distinct()
        .order_by("-name")
        .first()
    )


@org_required
def ticket_types(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    form = TicketTypeForm(request.POST or None, edition=edition, auto_id=NEW_IDS)
    items = list(TicketType.objects.filter(edition=edition))
    if request.method == "POST" and form.is_valid():
        if limits.room_left(request, len(items), limits.MAX_TICKET_TYPES, "ticketsoorten"):
            item = form.save(commit=False)
            item.edition = edition
            item.save()
            record_event("sponsoring.ticket_type_created", target=item, details={"name": item.name})
            messages.success(request, f"Toegevoegd: {item.name}")
            return redirect("sponsoring_ticket_types")
    if request.method != "POST":
        form.initial["position"] = max((item.position for item in items), default=0) + 1
    return render(
        request,
        "sponsoring/ticket_types.html",
        {
            "edition": edition,
            "form": form,
            "open_form": request.method == "POST",
            "items": items,
            "previous": _previous(edition),
        },
    )


def _in_use(item):
    return item.lines.exists() or item.free_rows.exists()


@org_required
def ticket_type_edit(request, type_id):
    item = get_object_or_404(TicketType, pk=type_id, edition=Edition.current())
    form = TicketTypeForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        item = form.save()
        if form.changed_data:
            record_event(
                "sponsoring.ticket_type_updated", target=item, details={"fields": sorted(form.changed_data)}
            )
        messages.success(request, "Opgeslagen.")
        return redirect("sponsoring_ticket_types")
    return render(
        request, "sponsoring/ticket_type_edit.html", {"form": form, "item": item, "in_use": _in_use(item)}
    )


@require_POST
@org_required
def ticket_type_delete(request, type_id):
    item = get_object_or_404(TicketType, pk=type_id, edition=Edition.current())
    try:
        with transaction.atomic():
            record_event("sponsoring.ticket_type_deleted", target=item, details={"name": item.name})
            item.delete()
    except ProtectedError:
        messages.error(
            request, "Deze ticketsoort is in gebruik en kan niet weg. Zet 'te kiezen' uit om hem te verbergen."
        )
        return redirect("sponsoring_ticket_type_edit", item.pk)
    messages.success(request, f"Verwijderd: {item.name}")
    return redirect("sponsoring_ticket_types")


@require_POST
@org_required
def ticket_types_copy(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    source = _previous(edition)
    if source is None:
        messages.error(request, "Er is geen eerdere editie met ticketsoorten.")
        return redirect("sponsoring_ticket_types")
    count = services.copy_ticket_types(source, edition, actor=request.user)
    if count:
        messages.success(request, f"{count} ticketsoort{'en' if count != 1 else ''} overgenomen van {source.name}.")
    else:
        messages.info(request, f"Alle ticketsoorten van {source.name} staan er al.")
    return redirect("sponsoring_ticket_types")
