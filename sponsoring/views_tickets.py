"""De lijst met vrijkaarten: per categorie (algemeen, sponsoring,
vrijwilligers) wie er hoeveel krijgt en van welke ticketsoort.

De regels van sponsoren komen uit de deals en volgen die; hier zet je er
alleen de verdeling over de ticketsoorten, het vinkje "uitgegeven" en een notitie bij.
Voorlopig is dit alleen registratie: de kaarten zelf maakt de ticketleverancier.
"""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from festival.access import org_required
from festival.models import Edition
from festival.shortcuts import NEW_IDS, back, no_edition, search_term, wanted
from uren.audit import record_event

from . import limits, services
from .forms import FreeTicketForm
from .models import FreeTicket


@org_required
def tickets(request):
    edition = Edition.current()
    if edition is None:
        return no_edition(request)
    form = FreeTicketForm(request.POST or None, kinds=services.ticket_types(edition), auto_id=NEW_IDS)
    if request.method == "POST" and form.is_valid():
        if limits.room_left(
            request,
            FreeTicket.objects.filter(edition=edition).count(),
            limits.MAX_FREE_TICKET_ROWS,
            "regels",
        ):
            row = form.save(commit=False)
            row.edition = edition
            row.created_by = request.user
            row.save()
            services.set_type_counts(row, form.type_counts())
            # Geen naam: het auditlog is niet te wissen.
            record_event(
                "sponsoring.ticket_created", target=row, details={"category": row.category, "count": row.count}
            )
            messages.success(request, f"Toegevoegd: {row.count} voor {row.name}")
            return redirect("sponsoring_tickets")
    overview = services.ticket_overview(edition)
    handed_out = sum(
        row.count for group in overview["groups"] for row in group["items"] if row.handed_out
    )
    # Zoeken en filteren raakt alleen de lijst; de tellers bovenaan blijven
    # over alles gaan.
    query = search_term(request)
    only = "open" if request.GET.get("toon") == "open" else ""
    if query or only:
        needle = query.casefold()
        for group in overview["groups"]:
            group["items"] = [
                row
                for row in group["items"]
                if (not only or not row.handed_out)
                and (not needle or needle in row.name.casefold() or needle in (row.note or "").casefold())
            ]
    return render(
        request,
        "sponsoring/tickets.html",
        {
            "edition": edition,
            "form": form,
            "open_form": request.method == "POST",
            "overview": overview,
            "handed_out": handed_out,
            "query": query,
            "only": only,
            "filtered": bool(query or only),
            "shown": sum(len(group["items"]) for group in overview["groups"]),
        },
    )


def _row(ticket_id):
    return get_object_or_404(
        services.listed_tickets().select_related("deal", "deal__relation"),
        pk=ticket_id,
        edition=Edition.current(),
    )


@org_required
def ticket_edit(request, ticket_id):
    row = _row(ticket_id)
    form = FreeTicketForm(
        request.POST or None, instance=row, kinds=services.ticket_types(row.edition, for_row=row)
    )
    if request.method == "POST" and form.is_valid():
        row = form.save()
        services.set_type_counts(row, form.type_counts())
        if form.changed_data:
            record_event(
                "sponsoring.ticket_updated", target=row, details={"fields": sorted(form.changed_data)}
            )
        messages.success(request, "Opgeslagen.")
        return redirect("sponsoring_tickets")
    return render(request, "sponsoring/ticket_edit.html", {"form": form, "row": row})


@require_POST
@org_required
def ticket_handed_out(request, ticket_id):
    row = _row(ticket_id)
    state = wanted(request, row.handed_out)
    if state != row.handed_out:
        row.handed_out = state
        row.save(update_fields=["handed_out"])
        record_event("sponsoring.ticket_handed_out", target=row, details={"handed_out": state})
    # Terug naar dezelfde lijst, met zoektekst en filter.
    return back(request, "sponsoring_tickets")


@require_POST
@org_required
def ticket_delete(request, ticket_id):
    row = _row(ticket_id)
    if row.deal_id:
        messages.error(
            request, "Deze regel komt uit een sponsordeal. Pas de vrijkaarten aan bij de deal."
        )
        return redirect("sponsoring_ticket_edit", row.pk)
    record_event("sponsoring.ticket_deleted", target=row, details={"category": row.category})
    row.delete()
    messages.success(request, "De regel is weggehaald.")
    return redirect("sponsoring_tickets")
