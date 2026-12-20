"""De schermen van sponsoring: overzicht, deals, pakketten, relaties, import
en instellingen. Alles is voor de organisatie (``org_required``); die
controle telt ook elke schrijfactie mee voor de limiet per account."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, ProtectedError, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from bezoekers import content as visitor_content
from bezoekers.images import jpeg_response, read_image
from festival import ai
from festival.access import org_required
from festival.models import Edition
from festival.shortcuts import NEW_IDS, back, no_edition, search_term, to_anchor
from uren import rate_limits
from uren.audit import record_event
from uren.locking import domain_transaction

from . import duplicates, excel_import, limits, services, wefact
from .forms import (
    ConfigForm,
    CustomLineForm,
    DealEditForm,
    DealForm,
    FreeTicketsForm,
    LineEditForm,
    MergeForm,
    PackageForm,
    PackageLineForm,
    RelationForm,
    TicketLineForm,
)
from .models import Config, Deal, DealLine, Package, Relation, RelationLogo, TicketType

# Het logo van een sponsor: zo groot hoogstens, langste zijde in pixels.
LOGO_SIDE = 600

STATUS_TAGS = {
    Deal.Status.PROPOSED: "neutral",
    Deal.Status.AGREED: "warning",
    Deal.Status.CONCEPT: "warning",
    Deal.Status.INVOICED: "warning",
    Deal.Status.PAID: "success",
    Deal.Status.LOST: "error",
}


def _edition(request):
    return Edition.current()


# --- Overzicht ---------------------------------------------------------------------


@org_required
def home(request):
    edition = _edition(request)
    if edition is None:
        return no_edition(request)
    board = services.dashboard(edition)
    return render(
        request,
        "sponsoring/home.html",
        {
            "edition": edition,
            "board": board,
            "form": DealForm(edition=edition, auto_id=NEW_IDS),
            "sponsor_names": _sponsor_names(edition),
            "wefact_ready": wefact.configured(),
            "unlinked": Relation.objects.filter(debtor_code="", deals__edition=edition).distinct().count(),
        },
    )


def _sponsor_names(edition):
    """De relaties die nog geen deal hebben in deze editie: de keuzes onder
    het zoekveld van een nieuwe deal."""
    taken = Deal.objects.filter(edition=edition).values("relation_id")
    return list(Relation.objects.exclude(pk__in=taken).values_list("name", flat=True)[:2000])


# --- Deals -------------------------------------------------------------------------


@org_required
def deals(request):
    edition = _edition(request)
    if edition is None:
        return no_edition(request)
    form = DealForm(request.POST or None, edition=edition, auto_id=NEW_IDS)
    if request.method == "POST" and form.is_valid():
        if limits.room_left(
            request, Deal.objects.filter(edition=edition).count(), limits.MAX_DEALS_PER_EDITION, "deals"
        ):
            relation, package = form.existing, form.cleaned_data["package"]
            try:
                with transaction.atomic():
                    if relation is None:
                        # Een naam die er nog niet is: een nieuwe sponsor. In
                        # WeFact komt hij pas bij de eerste factuur.
                        relation = Relation.objects.create(
                            name=form.cleaned_data["relation"],
                            contact_person=form.cleaned_data["contact_person"],
                            email=form.cleaned_data["email"],
                        )
                        # Geen naam: het auditlog is niet te wissen.
                        record_event("sponsoring.relation_created", target=relation)
                    deal = Deal.objects.create(edition=edition, relation=relation, created_by=request.user)
                    if package is not None:
                        _add_package_line(deal, package, 1)
                    record_event("sponsoring.deal_created", target=deal)
            except IntegrityError:
                messages.error(request, f"{relation.name} heeft al een deal in deze editie.")
                return redirect("sponsoring_deals")
            if form.cleaned_data["status"] == Deal.Status.AGREED:
                if package is None:
                    messages.info(
                        request,
                        "De deal staat op Voorgesteld: voeg eerst toe wat de sponsor doet en zet hem dan op Toegezegd.",
                    )
                else:
                    # Hier komt nooit vanzelf een factuur: dit formulier vraagt
                    # er geen bevestiging voor. Dat gaat op de deal zelf.
                    services.set_status(deal, Deal.Status.AGREED, actor=request.user, invoice=False)
                    if wefact.configured() and Config.load().effective_mode != Config.InvoiceMode.MANUAL:
                        messages.info(request, "Er is nog geen factuur gemaakt; dat doe je hieronder met de knop.")
            return redirect("sponsoring_deal", deal.pk)

    query = search_term(request)
    status = request.GET.get("status", "")
    if status not in Deal.Status.values:
        status = ""
    everything = Deal.objects.filter(edition=edition)
    items = everything.select_related("relation").prefetch_related("lines")
    if status:
        items = items.filter(status=status)
    if query:
        items = items.filter(
            Q(relation__name__icontains=query)
            | Q(relation__contact_person__icontains=query)
            | Q(lines__description__icontains=query)
        ).distinct()
    rows = []
    for deal in items:
        lines = list(deal.lines.all())
        rows.append(
            {
                "deal": deal,
                "total": services.totals(deal, lines),
                "summary": ", ".join(line.description for line in lines[:3])
                + (f" +{len(lines) - 3}" if len(lines) > 3 else ""),
                "tag": STATUS_TAGS[deal.status],
            }
        )
    counts = dict(everything.values_list("status").annotate(n=Count("pk")))
    return render(
        request,
        "sponsoring/deals.html",
        {
            "edition": edition,
            "form": form,
            "open_form": request.method == "POST",
            "rows": rows,
            "query": query,
            "status": status,
            "statuses": [
                {"key": key, "label": label, "count": counts.get(key, 0)}
                for key, label in Deal.Status.choices
                if counts.get(key)
            ],
            "total": everything.count(),
            "sponsor_names": _sponsor_names(edition),
        },
    )


def _add_package_line(deal, package, quantity):
    return DealLine.objects.create(
        deal=deal,
        kind=DealLine.Kind.PACKAGE,
        package=package,
        description=f"Sponsorpakket {package.name}"[:200],
        quantity=quantity,
        unit_price=package.price,
        free_tickets=package.free_tickets * quantity,
    )


def _deal(deal_id):
    return get_object_or_404(
        Deal.objects.select_related("relation", "edition"), pk=deal_id, edition=Edition.current()
    )


def _deal_page(request, deal, **forms):
    lines = list(deal.lines.select_related("package"))
    usage = {row["package"].pk: row for row in services.package_usage(deal.edition)}
    for line in lines:
        row = usage.get(line.package_id)
        line.over = bool(row and row["over"] and deal.confirmed)
    total = services.totals(deal, lines)
    context = {
        "deal": deal,
        "lines": lines,
        # Wat de sponsor doet, en apart daarvan de tickets.
        "main_lines": [line for line in lines if line.kind != DealLine.Kind.TICKETS],
        "ticket_lines": [line for line in lines if line.kind == DealLine.Kind.TICKETS],
        "free_form": FreeTicketsForm(instance=deal, default=total["tickets_from_lines"], prefix="vrij"),
        "total": total,
        "tag": STATUS_TAGS[deal.status],
        "statuses": [
            {"key": key, "label": label, "current": key == deal.status}
            for key, label in Deal.Status.choices
        ],
        "edit_form": DealEditForm(instance=deal),
        "package_form": PackageLineForm(edition=deal.edition, prefix="pakket"),
        "custom_form": CustomLineForm(prefix="maatwerk"),
        "ticket_form": TicketLineForm(edition=deal.edition, prefix="tickets"),
        "has_ticket_types": TicketType.objects.filter(edition=deal.edition, active=True).exists(),
        "missing_for_debtor": deal.relation.missing_for_debtor,
        "open_form": "",
        "wefact_ready": wefact.configured(),
        "invoice_mode": Config.load().effective_mode,
        "sending_enabled": Config.load().sending_enabled,
        "can_change_lines": not deal.lines_locked,
        "app_logo": services.app_logo(deal, lines),
        "web_tier": services.web_tier(deal, lines),
        "ticket_row": getattr(deal, "ticket_row", None),
    }
    context.update(forms)
    return render(request, "sponsoring/deal.html", context)


@org_required
def deal(request, deal_id):
    item = _deal(deal_id)
    if request.method == "POST":
        form = DealEditForm(request.POST, instance=item)
        if not form.is_valid():
            return _deal_page(request, item, edit_form=form, open_form="gegevens")
        item = form.save()
        if form.changed_data:
            record_event(
                "sponsoring.deal_updated", target=item, details={"fields": sorted(form.changed_data)}
            )
        services.sync_free_tickets(item)
        visitor_content.changed()
        messages.success(request, "Opgeslagen.")
        return redirect("sponsoring_deal", item.pk)
    return _deal_page(request, item)


@require_POST
@org_required
def deal_tickets(request, deal_id):
    """Het aantal vrijkaarten bij de pakketten: standaard wat de pakketten
    geven, hier anders te zetten."""
    item = _deal(deal_id)
    default = services.ticket_counts(item)["tickets_from_lines"]
    form = FreeTicketsForm(request.POST, instance=item, default=default, prefix="vrij")
    if not form.is_valid():
        return _deal_page(request, item, free_form=form, open_form="vrijkaarten")
    item = form.save()
    if form.changed_data:
        record_event("sponsoring.deal_updated", target=item, details={"fields": sorted(form.changed_data)})
    services.sync_free_tickets(item)
    messages.success(request, "Opgeslagen.")
    return to_anchor("sponsoring_deal", item.pk, "tickets")


@require_POST
@org_required
def deal_status(request, deal_id):
    item = _deal(deal_id)
    status = request.POST.get("status", "")
    if status not in Deal.Status.values:
        messages.error(request, "Kies een status.")
        return redirect("sponsoring_deal", item.pk)
    if status in Deal.CONFIRMED and not item.lines.exists():
        messages.error(request, "Voeg eerst een pakket of maatwerk toe; een lege deal kun je niet toezeggen.")
        return redirect("sponsoring_deal", item.pk)
    note = services.set_status(item, status, actor=request.user)
    messages.success(request, f"Status: {Deal.Status(status).label}.")
    if note:
        messages.info(request, note)
    return back(request, "sponsoring_deals") if request.POST.get("next") else redirect(
        "sponsoring_deal", item.pk
    )


@require_POST
@org_required
def deal_delete(request, deal_id):
    item = _deal(deal_id)
    if item.invoice_unknown:
        messages.error(
            request,
            "Voor deze deal is een factuur gevraagd en het is niet zeker of WeFact hem heeft gemaakt. "
            "Kijk eerst in WeFact.",
        )
        return redirect("sponsoring_deal", item.pk)
    if item.has_invoice:
        messages.error(
            request,
            "Deze deal heeft een factuur in WeFact en kan niet weg. Zet hem op Afgevallen en "
            "crediteer de factuur in WeFact.",
        )
        return redirect("sponsoring_deal", item.pk)
    record_event("sponsoring.deal_deleted", target=item, details={"status": item.status})
    name = item.relation.name
    item.delete()
    messages.success(request, f"Verwijderd: de deal met {name}.")
    return redirect("sponsoring_deals")


@require_POST
@org_required
def line_add(request, deal_id):
    item = _deal(deal_id)
    if item.lines_locked:
        messages.error(request, "Er is een factuur gemaakt of gevraagd; de regels liggen vast.")
        return redirect("sponsoring_deal", item.pk)
    if not limits.room_left(request, item.lines.count(), limits.MAX_LINES_PER_DEAL, "regels per deal"):
        return redirect("sponsoring_deal", item.pk)
    kind = request.POST.get("kind", "")
    if kind == DealLine.Kind.PACKAGE:
        form = PackageLineForm(request.POST, edition=item.edition, prefix="pakket")
        if not form.is_valid():
            return _deal_page(request, item, package_form=form, open_form="pakket")
        line = _add_package_line(item, form.cleaned_data["package"], form.cleaned_data["quantity"])
    elif kind == DealLine.Kind.CUSTOM:
        form = CustomLineForm(request.POST, prefix="maatwerk")
        if not form.is_valid():
            return _deal_page(request, item, custom_form=form, open_form="maatwerk")
        line = DealLine.objects.create(deal=item, kind=kind, **form.cleaned_data)
    elif kind == DealLine.Kind.TICKETS:
        form = TicketLineForm(request.POST, edition=item.edition, prefix="tickets")
        if not form.is_valid():
            return _deal_page(request, item, ticket_form=form, open_form="tickets")
        line = DealLine.objects.create(deal=item, kind=kind, **form.values())
    else:
        messages.error(request, "Onbekende soort regel.")
        return redirect("sponsoring_deal", item.pk)
    record_event("sponsoring.line_added", target=item, details={"kind": line.kind})
    services.sync_free_tickets(item)
    messages.success(request, f"Toegevoegd: {line.description}")
    return redirect("sponsoring_deal", item.pk)


def _line(line_id):
    return get_object_or_404(
        DealLine.objects.select_related("deal", "deal__relation", "deal__edition"),
        pk=line_id,
        deal__edition=Edition.current(),
    )


@org_required
def line_edit(request, line_id):
    line = _line(line_id)
    if line.deal.lines_locked:
        messages.error(request, "Er is een factuur gemaakt of gevraagd; de regels liggen vast.")
        return redirect("sponsoring_deal", line.deal_id)
    if line.kind == DealLine.Kind.TICKETS and line.ticket_type_id:
        # Tickets van een soort: opnieuw soort, aantal en prijs kiezen.
        form = TicketLineForm(request.POST or None, edition=line.deal.edition, line=line)
    else:
        form = LineEditForm(request.POST or None, instance=line)
    if request.method == "POST" and form.is_valid():
        if isinstance(form, TicketLineForm):
            for name, value in form.values().items():
                setattr(line, name, value)
            line.save()
        else:
            line = form.save()
        if form.changed_data:
            record_event(
                "sponsoring.line_updated", target=line.deal, details={"fields": sorted(form.changed_data)}
            )
        services.sync_free_tickets(line.deal)
        messages.success(request, "Opgeslagen.")
        return redirect("sponsoring_deal", line.deal_id)
    return render(request, "sponsoring/line_edit.html", {"form": form, "line": line, "deal": line.deal})


@require_POST
@org_required
def line_delete(request, line_id):
    line = _line(line_id)
    item = line.deal
    if item.lines_locked:
        messages.error(request, "Er is een factuur gemaakt of gevraagd; de regels liggen vast.")
        return redirect("sponsoring_deal", item.pk)
    record_event("sponsoring.line_deleted", target=item, details={"kind": line.kind})
    line.delete()
    services.sync_free_tickets(item)
    messages.success(request, "De regel is weggehaald.")
    return redirect("sponsoring_deal", item.pk)


@require_POST
@org_required
def deal_invoice(request, deal_id):
    """Factuur maken, versturen, de stand ophalen of loskoppelen. Geld gaat
    nooit stil: elke stap staat in het auditlog (``services``).

    Deze view staat buiten de centrale vergrendeling (``uren/locking.py``):
    WeFact kan traag zijn en daar mag het klokken niet op wachten. Wat wordt
    vastgelegd, vergrendelt ``services`` zelf."""
    item = _deal(deal_id)
    action = request.POST.get("action", "")
    try:
        if action in ("concept", "maak-en-verstuur"):
            if not item.confirmed:
                raise services.Refusal("Zet de deal eerst op Toegezegd.")
            if action == "maak-en-verstuur" and not Config.load().sending_enabled:
                raise services.Refusal(
                    "Versturen vanuit de app staat uit. Maak een concept en verstuur het in WeFact."
                )
            item = services.create_invoice(item, actor=request.user)
            if action == "maak-en-verstuur" and getattr(item, "debtor_is_new", False):
                messages.info(request, services.NEW_DEBTOR_TEXT)
            elif action == "maak-en-verstuur":
                problem = services.amount_problem(item)
                if problem:
                    raise wefact.WeFactError(problem)
                services.send_invoice(item, actor=request.user)
                messages.success(request, "De factuur is gemaakt en verstuurd.")
            else:
                messages.success(request, "Er staat een conceptfactuur klaar in WeFact.")
        elif action == "verstuur":
            services.send_invoice(item, actor=request.user)
            messages.success(request, "De factuur is verstuurd.")
        elif action == "ververs":
            services.refresh_invoice(item)
            messages.success(request, "De stand van de factuur is opgehaald.")
        elif action == "loskoppelen":
            messages.success(request, services.detach_invoice(item, actor=request.user))
        else:
            messages.error(request, "Onbekende actie.")
    except wefact.WeFactError as error:
        services.note_error(item, error)
        messages.error(request, str(error))
    return redirect("sponsoring_deal", item.pk)


# --- Pakketten ---------------------------------------------------------------------


def _previous_edition(edition):
    """De editie waar de pakketten van overgenomen kunnen worden: de meest
    recente andere editie die pakketten heeft."""
    return (
        Edition.objects.exclude(pk=edition.pk)
        .filter(sponsor_packages__isnull=False)
        .distinct()
        .order_by("-name")
        .first()
    )


@org_required
def packages(request):
    edition = _edition(request)
    if edition is None:
        return no_edition(request)
    form = PackageForm(request.POST or None, edition=edition, auto_id=NEW_IDS)
    if request.method == "POST" and form.is_valid():
        if limits.room_left(
            request,
            Package.objects.filter(edition=edition).count(),
            limits.MAX_PACKAGES_PER_EDITION,
            "pakketten",
        ):
            package = form.save(commit=False)
            package.edition = edition
            package.save()
            record_event("sponsoring.package_created", target=package, details={"name": package.name})
            messages.success(request, f"Toegevoegd: {package.name}")
            return redirect("sponsoring_packages")
    usage = services.package_usage(edition)
    numbers = [row["package"].number for row in usage]
    if request.method != "POST":
        form.initial["number"] = max(numbers, default=0) + 1
    return render(
        request,
        "sponsoring/packages.html",
        {
            "edition": edition,
            "form": form,
            "open_form": request.method == "POST",
            "usage": usage,
            "groups": sorted({row["package"].group for row in usage if row["package"].group}),
            "previous": _previous_edition(edition),
        },
    )


@org_required
def package_edit(request, package_id):
    package = get_object_or_404(Package, pk=package_id, edition=Edition.current())
    form = PackageForm(request.POST or None, instance=package)
    if request.method == "POST" and form.is_valid():
        package = form.save()
        if form.changed_data:
            record_event(
                "sponsoring.package_updated", target=package, details={"fields": sorted(form.changed_data)}
            )
            visitor_content.changed()
        messages.success(request, "Opgeslagen.")
        return redirect("sponsoring_packages")
    return render(
        request,
        "sponsoring/package_edit.html",
        {"form": form, "package": package, "in_use": package.lines.exists()},
    )


@require_POST
@org_required
def package_delete(request, package_id):
    package = get_object_or_404(Package, pk=package_id, edition=Edition.current())
    try:
        with transaction.atomic():
            record_event("sponsoring.package_deleted", target=package, details={"name": package.name})
            package.delete()
    except ProtectedError:
        messages.error(
            request,
            "Dit pakket zit in een deal en kan niet weg. Zet 'te kiezen bij een deal' uit om het te verbergen.",
        )
        return redirect("sponsoring_package_edit", package.pk)
    messages.success(request, f"Verwijderd: {package.name}")
    return redirect("sponsoring_packages")


@require_POST
@org_required
def packages_copy(request):
    edition = _edition(request)
    if edition is None:
        return no_edition(request)
    source = _previous_edition(edition)
    if source is None:
        messages.error(request, "Er is geen eerdere editie met pakketten.")
        return redirect("sponsoring_packages")
    count = services.copy_packages(source, edition, actor=request.user)
    if count:
        messages.success(request, f"{count} pakket{'ten' if count != 1 else ''} overgenomen van {source.name}.")
    else:
        messages.info(request, f"Alle pakketten van {source.name} staan er al.")
    return redirect("sponsoring_packages")


# --- Relaties ----------------------------------------------------------------------


@org_required
def relations(request):
    edition = _edition(request)
    query = search_term(request)
    only = request.GET.get("toon", "")
    items = Relation.objects.annotate(
        deal_count=Count("deals", distinct=True),
        current=Count("deals", filter=Q(deals__edition=edition), distinct=True),
    )
    if only == "sponsoren":
        items = items.filter(current__gt=0)
    elif only == "los":
        items = items.filter(debtor_code="")
    if query:
        items = items.filter(
            Q(name__icontains=query)
            | Q(contact_person__icontains=query)
            | Q(email__icontains=query)
            | Q(debtor_code__icontains=query)
        )
    total = Relation.objects.count()
    return render(
        request,
        "sponsoring/relations.html",
        {
            "edition": edition,
            "items": items[: limits.MAX_RELATIONS_SHOWN],
            "shown_limit": limits.MAX_RELATIONS_SHOWN,
            "query": query,
            "only": only,
            "total": total,
            "unlinked": Relation.objects.filter(debtor_code="").count(),
            "doubles": duplicates.group_count(),
            "wefact_ready": wefact.configured(),
            "config": Config.load(),
        },
    )


@require_POST
@org_required
def relations_sync(request):
    try:
        result = services.sync_relations(actor=request.user)
    except wefact.WeFactError as error:
        messages.error(request, str(error))
        return redirect("sponsoring_relations")
    messages.success(
        request,
        f"{result['total']} relaties uit WeFact: {result['added']} nieuw, "
        f"{result['updated']} bijgewerkt, {result['linked']} gekoppeld aan een bestaande sponsor.",
    )
    return redirect("sponsoring_relations")


def _logo(form):
    """Het geüploade logo als (bytes, hash), of None; een fout komt bij het veld."""
    upload = form.cleaned_data.get("picture") if form.is_valid() else None
    if not upload:
        return None
    try:
        return read_image(upload, LOGO_SIDE)[:2]
    except ValidationError as error:
        form.add_error("picture", error.messages[0])
        return None


@org_required
def relation_edit(request, relation_id):
    relation = get_object_or_404(Relation, pk=relation_id)
    form = RelationForm(request.POST or None, request.FILES or None, instance=relation)
    logo = _logo(form) if request.method == "POST" else None
    if request.method == "POST" and form.is_valid():
        relation = form.save(commit=False)
        changed = set(form.changed_data) - {"picture", "remove_picture"}
        if logo:
            RelationLogo.objects.update_or_create(relation=relation, defaults={"data": logo[0]})
            relation.logo_hash = logo[1]
            changed.add("logo")
        elif form.cleaned_data.get("remove_picture"):
            RelationLogo.objects.filter(relation=relation).delete()
            relation.logo_hash = ""
            changed.add("logo")
        relation.save()
        if logo:
            # Het logo is binnen: dat hoeft niemand nog per deal aan te vinken.
            relation.deals.exclude(status=Deal.Status.LOST).filter(
                edition=Edition.current(), logo_received=False
            ).update(logo_received=True)
        if changed:
            # Geen namen of adressen: het auditlog is niet te wissen.
            record_event(
                "sponsoring.relation_updated", target=relation, details={"fields": sorted(changed)}
            )
            visitor_content.changed()
        messages.success(request, "Opgeslagen.")
        # Kwam je van een deal (gegevens aanvullen voor de factuur), dan ga je
        # daar ook naar terug.
        origin = request.GET.get("deal", "")
        if origin.isdigit() and relation.deals.filter(pk=int(origin), edition=Edition.current()).exists():
            return to_anchor("sponsoring_deal", int(origin), "factuur")
        return redirect("sponsoring_relations")
    return _relation_page(request, relation, form)


def _relation_page(request, relation, form, lookup=None):
    origin = request.GET.get("deal", "")
    return render(
        request,
        "sponsoring/relation_edit.html",
        {
            "form": form,
            "relation": relation,
            "deals": relation.deals.select_related("edition").order_by("-edition__name"),
            "merge_form": MergeForm(relation=relation) if not relation.linked else None,
            "origin": origin if origin.isdigit() else "",
            "can_lookup": ai.enabled(),
            "lookup": lookup,
        },
    )


# Wat de AI-dienst kan vinden, en hoe dat veld op het scherm heet.
LOOKUP_FIELDS = {
    "address": "adres", "zipcode": "postcode", "city": "plaats", "coc_number": "KvK-nummer",
    "vat_number": "btw-nummer", "website": "website", "email": "e-mail", "phone": "telefoon",
}


@require_POST
@org_required
def relation_lookup(request, relation_id):
    """Zoekt adres, KvK- en btw-nummer van de sponsor op internet en zet wat
    gevonden is in de lege velden van het formulier. Er wordt niets opgeslagen:
    de organisatie controleert het en kiest zelf Opslaan."""
    relation = get_object_or_404(Relation, pk=relation_id)
    target = redirect("sponsoring_relation_edit", relation.pk)
    if request.GET.get("deal", "").isdigit():
        target["Location"] += f"?deal={request.GET['deal']}"
    if not ai.enabled():
        messages.error(request, "De AI-koppeling staat nog niet aan.")
        return target
    if not rate_limits.hit(rate_limits.AI_CALL, f"account:{request.user.pk}")[0]:
        messages.error(request, "Je hebt dit uur al vaak iets laten opzoeken. Probeer het later opnieuw.")
        return target
    try:
        found = ai.find_company(relation.name, relation.city)
    except ai.AIError as error:
        messages.error(request, str(error))
        return target
    form = RelationForm(instance=relation)
    filled = []
    for name, label in LOOKUP_FIELDS.items():
        # Alleen lege velden: wat er al staat, heeft iemand zelf ingevuld.
        if name in form.fields and found.get(name) and not getattr(relation, name):
            form.initial[name] = found[name]
            filled.append(label)
    if found.get("country") and "country" in form.fields and filled:
        form.initial["country"] = found["country"]
    with domain_transaction():
        # Geen naam of adres: het auditlog is niet te wissen.
        record_event("sponsoring.relation_lookup", target=relation, details={"found": len(filled)})
    return _relation_page(
        request,
        relation,
        form,
        lookup={"filled": filled, "source": found.get("source", ""), "remark": found.get("remark", "")},
    )


@require_GET
@org_required
def relation_logo(request, relation_id, image_hash):
    logo = get_object_or_404(RelationLogo, relation_id=relation_id, relation__logo_hash=image_hash)
    return jpeg_response(logo.data)


@require_POST
@org_required
def relation_merge(request, relation_id):
    """Een relatie zonder debiteurnummer (uit de Excel) samenvoegen met de
    relatie uit WeFact die hetzelfde bedrijf is. De deals verhuizen mee; heeft
    die relatie in dezelfde editie al een deal, dan gaan de deals samen."""
    source = get_object_or_404(Relation, pk=relation_id, debtor_code="")
    form = MergeForm(request.POST, relation=source)
    if not form.is_valid():
        messages.error(request, "Kies de relatie uit WeFact.")
        return redirect("sponsoring_relation_edit", source.pk)
    target = form.cleaned_data["target"]
    try:
        duplicates.merge_relations(target, [source], actor=request.user)
        duplicates.forget_count()
    except duplicates.MergeProblem as problem:
        messages.error(request, str(problem))
        return redirect("sponsoring_relation_edit", source.pk)
    messages.success(request, f"Gekoppeld aan {target.name} ({target.debtor_code}).")
    return redirect("sponsoring_relation_edit", target.pk)


@org_required
def relation_duplicates(request):
    """Relaties die dezelfde zijn of op elkaar lijken, en ze samenvoegen."""
    if request.method == "POST":
        keep = Relation.objects.filter(pk=_int(request.POST.get("blijft"))).first()
        drop_ids = [_int(value) for value in request.POST.getlist("weg")]
        drops = list(Relation.objects.filter(pk__in=[pk for pk in drop_ids if pk]))
        if keep is None or not [item for item in drops if item.pk != keep.pk]:
            messages.error(request, "Kies welke relatie blijft en welke erin opgaan.")
            return redirect("sponsoring_relation_duplicates")
        # Alleen relaties uit één groep van dit scherm.
        wanted = {keep.pk, *(item.pk for item in drops)}
        if not any(
            wanted <= {relation.pk for relation in group["relations"]} for group in duplicates.relation_groups()
        ):
            messages.error(request, "Deze relaties horen niet bij elkaar. Kijk de lijst opnieuw na.")
            return redirect("sponsoring_relation_duplicates")
        try:
            duplicates.merge_relations(keep, drops, actor=request.user)
            duplicates.forget_count()
        except duplicates.MergeProblem as problem:
            messages.error(request, str(problem))
            return redirect("sponsoring_relation_duplicates")
        count = len([item for item in drops if item.pk != keep.pk])
        messages.success(
            request, f"{count} relatie{'s' if count != 1 else ''} samengevoegd met {keep.name}."
        )
        return redirect("sponsoring_relation_duplicates")
    edition = _edition(request)
    groups = duplicates.relation_groups()
    deal_counts = dict(
        Deal.objects.values_list("relation").annotate(total=Count("pk")).values_list("relation", "total")
    )
    current = set(
        Deal.objects.filter(edition=edition).values_list("relation", flat=True) if edition else []
    )
    for group in groups:
        for relation in group["relations"]:
            relation.deal_total = deal_counts.get(relation.pk, 0)
            relation.is_current = relation.pk in current
    return render(
        request,
        "sponsoring/relation_duplicates.html",
        {
            "edition": edition,
            "groups": groups[: duplicates.MAX_GROUPS],
            "more": max(0, len(groups) - duplicates.MAX_GROUPS),
        },
    )


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@require_POST
@org_required
def relation_delete(request, relation_id):
    relation = get_object_or_404(Relation, pk=relation_id)
    try:
        with transaction.atomic():
            record_event("sponsoring.relation_deleted", target=relation)
            relation.delete()
    except ProtectedError:
        messages.error(request, "Deze relatie heeft een deal en kan niet weg.")
        return redirect("sponsoring_relation_edit", relation.pk)
    messages.success(request, "De relatie is weggehaald. Staat hij nog in WeFact, dan komt hij bij ophalen terug.")
    return redirect("sponsoring_relations")


# --- Import en instellingen -------------------------------------------------------


@org_required
def deal_import(request):
    edition = _edition(request)
    if edition is None:
        return no_edition(request)
    parsed, problem = None, ""
    if request.method == "POST":
        if request.POST.get("action") == "import":
            rows = excel_import.load_payload(request.POST.get("payload", ""), request.user)
            if rows is None:
                messages.error(request, "Deze controle is verlopen. Lees het bestand opnieuw in.")
                return redirect("sponsoring_import")
            room = limits.MAX_DEALS_PER_EDITION - Deal.objects.filter(edition=edition).count()
            choices = {}
            for name, value in request.POST.items():
                if name.startswith("keuze-") and name[6:].isdigit():
                    choices[int(name[6:])] = value
            try:
                result = excel_import.save(
                    rows, edition=edition, actor=request.user, choices=choices, room=room
                )
                duplicates.forget_count()
            except excel_import.ImportProblem as error:
                messages.error(request, str(error))
                return redirect("sponsoring_import")
            added, updated, skipped = result["added"], result["updated"], result["skipped"]
            if added or updated:
                parts = []
                if added:
                    parts.append(f"{added} deal{'s' if added != 1 else ''} ingelezen")
                if updated:
                    parts.append(f"{updated} bestaande deal{'s' if updated != 1 else ''} bijgewerkt")
                text = " en ".join(parts).capitalize() + "."
                if skipped:
                    text += f" {skipped} regel{'s' if skipped != 1 else ''} overgeslagen."
                messages.success(request, text)
            else:
                messages.error(request, "Er is niets veranderd: alles stond er al.")
            return redirect("sponsoring_deals")
        upload = request.FILES.get("file")
        if upload is None:
            problem = "Kies het Excel-bestand."
        elif upload.size > excel_import.MAX_BYTES:
            problem = "Het bestand is groter dan 500 kB."
        else:
            try:
                parsed = excel_import.read(upload.read(), upload.name)
                excel_import.judge(parsed.rows, edition)
            except excel_import.ImportProblem as error:
                parsed, problem = None, str(error)
    return render(
        request,
        "sponsoring/import.html",
        {
            "edition": edition,
            "parsed": parsed,
            "problem": problem,
            "payload": parsed.payload_for(request.user) if parsed else "",
            "has_packages": Package.objects.filter(edition=edition).exists(),
        },
    )


@org_required
def settings_page(request):
    """Wat er met facturen gebeurt. Iedereen van de organisatie ziet het;
    alleen een beheerder verandert het: hier staat of de app facturen mag
    versturen."""
    config = Config.load()
    may_change = request.user.is_admin
    if request.method == "POST" and not may_change:
        raise PermissionDenied
    form = ConfigForm(request.POST or None, instance=config, user=request.user)
    if request.method == "POST" and not form.is_valid() and form.password_refused:
        record_event("sponsoring.sending_refused")
    if request.method == "POST" and form.is_valid():
        form.save()
        if {"sending_enabled", "invoice_mode"} & set(form.changed_data):
            record_event(
                "sponsoring.settings_updated",
                details={"invoice_mode": config.invoice_mode, "sending_enabled": config.sending_enabled},
            )
        messages.success(request, "Opgeslagen.")
        return redirect("sponsoring_settings")
    return render(
        request,
        "sponsoring/settings.html",
        {"form": form, "wefact_ready": wefact.configured(), "config": config, "may_change": may_change},
    )
