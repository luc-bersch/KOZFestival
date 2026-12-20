"""De regels van sponsoring: wat een deal waard is, wat er van een pakket nog
vrij is, wanneer er een factuur komt en wat er op de vrijkaartenlijst staat."""

import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Prefetch, Q, Sum
from django.utils import timezone

from festival.models import EventDay
from uren.audit import record_event
from uren.locking import domain_transaction, serialised

from . import wefact
from .models import (
    APP_LOGO_RANK,
    WEB_MAIN_FROM,
    WEB_TIER_LABEL,
    WEB_TIER_RANK,
    VAT_HIGH,
    VAT_LOW,
    AppLogo,
    Config,
    Deal,
    DealLine,
    FreeTicket,
    FreeTicketType,
    Package,
    Relation,
    TicketType,
    WebTier,
)

CENT = Decimal("0.01")
ZERO = Decimal("0")
# Wat er in het veld ``FreeTicket.count`` past.
MAX_TICKETS_PER_ROW = 32767
# Zoveel mag het totaal in WeFact afwijken van dat van de app (afronding per
# regel); meer wijst op een verkeerde btw-code.
AMOUNT_TOLERANCE = Decimal("0.10")
# Wat er in ``Deal.invoice_amount`` en ``invoice_outstanding`` past.
MAX_STORED_AMOUNT = Decimal("9999999.99")
# Zo lang kan een verzoek aan WeFact hoogstens onderweg zijn (twee aanroepen
# van elk ``wefact.TIMEOUT``, ruim genomen). Pas daarna mag "Stand ophalen" de
# claim van een deal opruimen.
BUSY_GRACE = timedelta(minutes=2)
BUSY_TEXT = "Er wordt al aan de factuur van deze deal gewerkt. Wacht even en kijk dan opnieuw."
UNKNOWN_TEXT = (
    "Bij een eerdere poging is niet zeker geworden of de factuur in WeFact is gemaakt. "
    "Kijk in WeFact bij de concepten. Staat hij er niet, kies dan hier Opnieuw mogelijk maken."
)

logger = logging.getLogger(__name__)


class Refusal(wefact.WeFactError):
    """De app zelf zegt nee (de deal is er niet klaar voor, er wordt al aan
    gewerkt). Er is niets naar WeFact gegaan; het is geen fout van de factuur
    en wordt dus niet bij de deal bewaard."""


# --- Bedragen en vrijkaarten van één deal -------------------------------------


def totals(deal, lines=None):
    """Bedrag exclusief btw, de btw per tarief, het totaal en de vrijkaarten."""
    lines = list(deal.lines.all()) if lines is None else lines
    excl = sum((line.amount for line in lines), ZERO)
    by_rate = {}
    for line in lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, ZERO) + line.amount
    vat = {
        rate: (base * rate / 100).quantize(CENT, rounding=ROUND_HALF_UP)
        for rate, base in sorted(by_rate.items(), reverse=True)
        if base
    }
    return {
        "excl": excl,
        "vat": [{"rate": rate, "amount": value} for rate, value in vat.items()],
        "incl": excl + sum(vat.values(), ZERO),
        **ticket_counts(deal, lines),
    }


def ticket_counts(deal, lines=None):
    """De vrijkaarten van een deal. Wat de pakketten geven is het begin
    (``tickets_from_lines``); dat aantal kan bij de deal zelf anders worden
    gezet (``free_tickets_override``). Tickets die gratis zijn toegevoegd
    komen daar altijd bovenop."""
    lines = list(deal.lines.all()) if lines is None else lines
    from_lines = sum(line.free_tickets for line in lines if line.kind != DealLine.Kind.TICKETS)
    gifts = sum(line.free_tickets for line in lines if line.kind == DealLine.Kind.TICKETS)
    override = deal.free_tickets_override
    base = from_lines if override is None else override
    return {
        "tickets_from_lines": from_lines,
        "tickets_base": base,
        "tickets_gifts": gifts,
        "tickets": base + gifts,
    }


def free_tickets(deal):
    return ticket_counts(deal)["tickets"]


# --- Logo's in de bezoekersapp -------------------------------------------------


def app_logo(deal, lines=None):
    """Of het logo van deze sponsor in de bezoekersapp hoort, en hoe groot.
    Wat bij de deal zelf is gekozen gaat voor; anders het ruimste recht uit
    de pakketten van de deal."""
    if deal.app_logo:
        return deal.app_logo
    lines = list(deal.lines.select_related("package")) if lines is None else lines
    best = AppLogo.NONE
    for line in lines:
        wanted = line.package.app_logo if line.package_id else AppLogo.NONE
        if APP_LOGO_RANK.get(wanted, 0) > APP_LOGO_RANK[best]:
            best = AppLogo(wanted)
    return best


def app_partners(edition):
    """Wie er op de tegel "Mede mogelijk gemaakt door" staat: elke toegezegde
    deal (of verder) met recht op een logo. Groot eerst, dan op bedrag.

    Dit is de enige bron: valt een deal af of verliest hij het recht, dan is
    het logo weg uit de app zonder dat iemand een tweede lijst bijwerkt."""
    deals = (
        Deal.objects.filter(edition=edition, status__in=Deal.CONFIRMED)
        .select_related("relation")
        .prefetch_related(Prefetch("lines", queryset=DealLine.objects.select_related("package")))
    )
    rows = []
    for deal in deals:
        lines = list(deal.lines.all())
        size = app_logo(deal, lines)
        if size == AppLogo.NONE:
            continue
        rows.append(
            {
                "deal": deal,
                "relation": deal.relation,
                "size": size,
                "amount": sum((line.amount for line in lines), ZERO),
            }
        )
    rows.sort(
        key=lambda row: (-APP_LOGO_RANK[row["size"]], -row["amount"], row["relation"].name.casefold())
    )
    return rows


def web_tier(deal, lines=None):
    """In welke categorie deze sponsor op de website staat. Wat bij de deal
    zelf is gekozen gaat voor; anders de hoogste plek uit de pakketten, en
    vanaf ``WEB_MAIN_FROM`` (zonder tickets) minstens Hoofdsponsor."""
    if deal.web_tier:
        return WebTier(deal.web_tier)
    lines = list(deal.lines.select_related("package")) if lines is None else lines
    best = WebTier.NONE
    for line in lines:
        wanted = line.package.web_tier if line.package_id else WebTier.NONE
        if WEB_TIER_RANK.get(wanted, 0) > WEB_TIER_RANK[best]:
            best = WebTier(wanted)
    amount = sum((line.amount for line in lines if line.kind != DealLine.Kind.TICKETS), ZERO)
    if amount >= WEB_MAIN_FROM and WEB_TIER_RANK[best] < WEB_TIER_RANK[WebTier.MAIN]:
        return WebTier.MAIN
    return best


def web_sponsors(edition):
    """Wie er op de website staat: elke sponsor met een toegezegde deal (of
    verder), een plek op de website en een logo. De hoogste categorie eerst,
    daarbinnen op naam (een sponsor heeft één deal per editie).

    Net als ``app_partners`` de enige bron: de website haalt deze lijst op."""
    deals = (
        Deal.objects.filter(edition=edition, status__in=Deal.CONFIRMED)
        .exclude(relation__logo_hash="")
        .select_related("relation")
        .prefetch_related(Prefetch("lines", queryset=DealLine.objects.select_related("package")))
    )
    rows = []
    for deal in deals:
        lines = list(deal.lines.all())
        tier = web_tier(deal, lines)
        if tier != WebTier.NONE:
            label = deal.web_label.strip() or WEB_TIER_LABEL.get(tier, "")
            rows.append({"relation": deal.relation, "tier": tier, "label": label})
    # Binnen een categorie op naam: de volgorde verraadt dan niet wie meer betaalt.
    rows.sort(key=lambda row: (-WEB_TIER_RANK[row["tier"]], row["relation"].name.casefold()))
    return rows


# --- Pakketten -----------------------------------------------------------------


def package_usage(edition):
    """Per pakket: hoeveel er verkocht zijn (toegezegd of verder), hoeveel er
    in een voorstel zitten, hoeveel er nog vrij zijn (``None`` = onbeperkt) en
    welke sponsoren het hebben."""
    sold, proposed, revenue = {}, {}, {}
    rows = (
        DealLine.objects.filter(deal__edition=edition, package__isnull=False)
        .exclude(deal__status=Deal.Status.LOST)
        .order_by("deal__relation__name", "deal_id")
        .values_list(
            "package_id", "deal__status", "quantity", "unit_price", "deal_id", "deal__relation__name"
        )
    )
    # Wie het pakket heeft: per deal één regel, met het aantal en of het al
    # is toegezegd.
    holders = {}
    for package_id, status, quantity, unit_price, deal_id, name in rows:
        holder = holders.setdefault(package_id, {}).setdefault(
            deal_id, {"deal_id": deal_id, "name": name, "quantity": 0, "confirmed": status in Deal.CONFIRMED}
        )
        holder["quantity"] += quantity
        target = sold if status in Deal.CONFIRMED else proposed
        target[package_id] = target.get(package_id, 0) + quantity
        if status in Deal.CONFIRMED:
            # Wat er echt is afgesproken, niet de lijstprijs: een pakket kan
            # met korting of als combinatie zijn verkocht.
            revenue[package_id] = revenue.get(package_id, ZERO) + quantity * unit_price
    usage = []
    for package in Package.objects.filter(edition=edition):
        n_sold = sold.get(package.pk, 0)
        n_proposed = proposed.get(package.pk, 0)
        left = None if package.available is None else package.available - n_sold
        # Een pakket dat niet meer wordt aangeboden, staat niet meer te koop.
        for_sale = left is not None and package.active
        usage.append(
            {
                "package": package,
                "sold": n_sold,
                "proposed": n_proposed,
                "left": left,
                "full": left is not None and left <= 0,
                "over": left is not None and left < 0,
                "revenue": revenue.get(package.pk, ZERO),
                "holders": list(holders.get(package.pk, {}).values()),
                "open_value": package.price * max(left, 0) if for_sale else None,
            }
        )
    return usage


def copy_packages(source, target, *, actor=None):
    """Zet de pakketten van ``source`` over naar ``target``, als basis voor het
    nieuwe jaar. Nummers die er al staan blijven zoals ze zijn."""
    taken = set(Package.objects.filter(edition=target).values_list("number", flat=True))
    fresh = [
        Package(
            edition=target,
            number=package.number,
            name=package.name,
            group=package.group,
            price=package.price,
            benefits=package.benefits,
            free_tickets=package.free_tickets,
            available=package.available,
            note=package.note,
            app_logo=package.app_logo,
            active=package.active,
        )
        for package in Package.objects.filter(edition=source)
        if package.number not in taken
    ]
    Package.objects.bulk_create(fresh)
    if fresh:
        record_event(
            "sponsoring.packages_copied",
            actor=actor,
            target=target,
            details={"from": source.name, "count": len(fresh)},
        )
    return len(fresh)


# --- Het overzicht -------------------------------------------------------------


def dashboard(edition):
    deals = list(
        Deal.objects.filter(edition=edition).select_related("relation").prefetch_related("lines")
    )
    by_status = {status: {"count": 0, "amount": ZERO} for status in Deal.Status.values}
    tickets = 0
    for deal in deals:
        value = totals(deal, list(deal.lines.all()))
        by_status[deal.status]["count"] += 1
        by_status[deal.status]["amount"] += value["excl"]
        if deal.confirmed:
            tickets += value["tickets"]
    confirmed = sum((by_status[s]["amount"] for s in Deal.CONFIRMED), ZERO)
    usage = package_usage(edition)
    open_value = sum((row["open_value"] for row in usage if row["open_value"]), ZERO)
    return {
        "confirmed": confirmed,
        "confirmed_count": sum(by_status[s]["count"] for s in Deal.CONFIRMED),
        "paid": by_status[Deal.Status.PAID]["amount"],
        # Een concept is nog niet verstuurd en telt dus als nog te factureren.
        "to_invoice": by_status[Deal.Status.AGREED]["amount"] + by_status[Deal.Status.CONCEPT]["amount"],
        "to_invoice_count": by_status[Deal.Status.AGREED]["count"] + by_status[Deal.Status.CONCEPT]["count"],
        "outstanding": by_status[Deal.Status.INVOICED]["amount"],
        "outstanding_count": by_status[Deal.Status.INVOICED]["count"],
        "proposed": by_status[Deal.Status.PROPOSED]["amount"],
        "proposed_count": by_status[Deal.Status.PROPOSED]["count"],
        "open_value": open_value,
        "tickets": tickets,
        "usage": usage,
        "sold_packages": sum(row["sold"] for row in usage),
        "open_packages": sum(
            row["left"] for row in usage if row["left"] and row["left"] > 0 and row["package"].active
        ),
    }


# --- Vrijkaarten ---------------------------------------------------------------


@serialised
def sync_free_tickets(deal):
    """De regel van een deal op de vrijkaartenlijst: staat er zodra de deal is
    toegezegd en vrijkaarten heeft, en verdwijnt als dat niet meer zo is."""
    row = FreeTicket.objects.filter(deal=deal).first()
    if not deal.confirmed:
        # Niet (meer) toegezegd: de regel staat niet op de lijst
        # (``listed_tickets``). Wat iemand er zelf bij zette (de verdeling over
        # de dagen, een notitie, uitgegeven) blijft bewaard voor als de deal
        # terugkomt: één verkeerde tik op de status gooit dat niet weg.
        if row is not None and not (row.handed_out or row.note or row.types.exists()):
            row.delete()
        return None
    count = min(free_tickets(deal), MAX_TICKETS_PER_ROW)
    if count <= 0:
        if row is not None:
            row.delete()
        return None
    if row is None:
        row = FreeTicket.objects.create(
            edition=deal.edition,
            category=FreeTicket.Category.SPONSOR,
            name=deal.relation.name[:160],
            count=count,
            deal=deal,
        )
    elif row.count != count or row.name != deal.relation.name[:160]:
        row.count = count
        row.name = deal.relation.name[:160]
        row.save(update_fields=["count", "name"])
        # Minder kaarten dan er over de soorten verdeeld waren: de verdeling
        # klopt niet meer en moet opnieuw.
        if (row.types.aggregate(total=Sum("count"))["total"] or 0) > count:
            row.types.all().delete()
    _place_gifts(deal, row)
    return row


def _place_gifts(deal, row):
    """Tickets die bij de deal gratis zijn weggegeven hebben al een soort: die
    staan dus meteen verdeeld. Past het niet (iemand verdeelde de kaarten al
    anders), dan blijft de verdeling zoals zij is."""
    gifts = {}
    for line in deal.lines.all():
        if line.is_gift and line.ticket_type_id:
            gifts[line.ticket_type_id] = gifts.get(line.ticket_type_id, 0) + line.tickets
    if not gifts:
        return
    split = {item.ticket_type_id: item.count for item in row.types.all()}
    wanted = dict(split)
    for type_id, count in gifts.items():
        wanted[type_id] = max(wanted.get(type_id, 0), count)
    if wanted != split and sum(wanted.values()) <= row.count:
        set_type_counts(row, wanted)


def listed_tickets():
    """De regels die op de vrijkaartenlijst staan: de eigen regels en die van
    toegezegde deals. De regel van een deal die (even) niet is toegezegd,
    slaapt (``sync_free_tickets``)."""
    return FreeTicket.objects.filter(Q(deal__isnull=True) | Q(deal__status__in=Deal.CONFIRMED))


def show_days(edition):
    return list(EventDay.objects.filter(edition=edition, kind=EventDay.Kind.SHOW))


def ticket_types(edition, *, for_row=None):
    """De ticketsoorten om uit te kiezen: wat aan staat, plus wat deze regel
    al gebruikt."""
    chosen = Q(active=True)
    if for_row is not None and for_row.pk:
        chosen |= Q(free_rows__ticket=for_row)
    return list(TicketType.objects.filter(chosen, edition=edition).distinct())


# De soort die bij een showdag hoort, als de naam van de dag het niet zegt:
# donderdag de cantus, vrijdag de tributes, zaterdag het festival, zondag Kids.
DAY_WORDS = ("cantus", "tribute", "festival", "kids", "weekender")
WEEKDAY_WORDS = {3: "cantus", 4: "tribute", 5: "festival", 6: "kids"}


def type_for_day(day, kinds):
    """De ticketsoort voor een showdag, of None als die er niet is."""
    name = day.name.lower()
    words = [word for word in DAY_WORDS if word in name] or [WEEKDAY_WORDS.get(day.date.weekday(), "")]
    for word in words:
        for kind in kinds:
            if word and word in kind.name.lower():
                return kind
    return None


def copy_ticket_types(source, target, *, actor=None):
    """Neemt de ticketsoorten van een eerdere editie over; namen die er al
    staan blijven zoals ze zijn."""
    have = {name.lower() for name in TicketType.objects.filter(edition=target).values_list("name", flat=True)}
    new = [
        TicketType(edition=target, name=item.name, price=item.price, position=item.position, active=item.active)
        for item in TicketType.objects.filter(edition=source)
        if item.name.lower() not in have
    ]
    with transaction.atomic():
        TicketType.objects.bulk_create(new)
        if new:
            record_event(
                "sponsoring.ticket_types_copied", actor=actor, target=target, details={"count": len(new)}
            )
    return len(new)


def set_type_counts(ticket, counts):
    """``counts``: ``{ticketsoort-id: aantal}``. Nul of leeg haalt de soort weg."""
    with transaction.atomic():
        ticket.types.all().delete()
        FreeTicketType.objects.bulk_create(
            [
                FreeTicketType(ticket=ticket, ticket_type_id=type_id, count=count)
                for type_id, count in counts.items()
                if count > 0
            ]
        )


def ticket_line_values(ticket_type, count, discount):
    """Wat er op een regel met tickets komt te staan. De prijs van de soort is
    inclusief btw; de factuur rekent exclusief. Het hele bedrag wordt in één
    keer omgerekend, zodat het totaal inclusief btw op de cent klopt."""
    incl = (Decimal(ticket_type.price) * count * (100 - discount) / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    excl = (incl * 100 / (100 + VAT_LOW)).quantize(CENT, rounding=ROUND_HALF_UP)
    if discount == 100:
        extra = " (gratis)"
    elif discount:
        extra = f" ({discount}% korting)"
    else:
        extra = ""
    return {
        "description": f"{count} × {ticket_type.name}{extra}"[:200],
        "quantity": 1,
        "unit_price": excl,
        "free_tickets": count if discount == 100 else 0,
        "ticket_type": ticket_type,
        "tickets": count,
        "discount": discount,
    }


def ticket_overview(edition):
    """De lijst per categorie, met per ticketsoort het aantal en wat nog te
    verdelen is."""
    kinds = list(TicketType.objects.filter(edition=edition))
    rows = list(
        listed_tickets().filter(edition=edition).select_related("deal").prefetch_related("types")
    )
    groups, per_type, total, unassigned = [], dict.fromkeys((k.pk for k in kinds), 0), 0, 0
    for key, label in FreeTicket.Category.choices:
        items = []
        for row in rows:
            if row.category != key:
                continue
            split = {item.ticket_type_id: item.count for item in row.types.all()}
            assigned = sum(split.values())
            row.type_split = [(kind, split[kind.pk]) for kind in kinds if split.get(kind.pk)]
            row.unassigned = row.count - assigned
            for type_id, count in split.items():
                if type_id in per_type:
                    per_type[type_id] += count
            total += row.count
            unassigned += max(row.unassigned, 0)
            items.append(row)
        groups.append({"key": key, "label": label, "items": items, "count": sum(i.count for i in items)})
    return {
        "types": kinds,
        "groups": groups,
        "total": total,
        "unassigned": unassigned,
        # Een soort die uit staat en nergens voor gebruikt is, hoeft niet in beeld.
        "per_type": [
            {"type": kind, "count": per_type[kind.pk]} for kind in kinds if kind.active or per_type[kind.pk]
        ],
    }


# --- Status en factuur ---------------------------------------------------------


def tax_code(line):
    return settings.WEFACT_TAX_HIGH if line.vat_rate == VAT_HIGH else settings.WEFACT_TAX_LOW


def invoice_lines(deal):
    return [
        {
            "description": line.description,
            "quantity": line.quantity,
            "price": line.unit_price,
            "tax_code": tax_code(line),
        }
        for line in deal.lines.all()
    ]


def _stored_amount(value):
    """Een bedrag uit WeFact dat niet in de kolom past, is geen bedrag."""
    if value is None or not value.is_finite() or abs(value) > MAX_STORED_AMOUNT:
        return None
    return value


def _store_invoice(deal, state, *, release=True):
    """Legt vast wat WeFact over de factuur zegt. ``release``: de uitkomst van
    het verzoek staat hiermee vast, de claim kan weg."""
    deal.invoice_id = state["id"] or deal.invoice_id
    deal.invoice_code = state["code"] or deal.invoice_code
    deal.invoice_status = state["status"]
    deal.invoice_amount = _stored_amount(state["amount"])
    deal.invoice_outstanding = _stored_amount(state["outstanding"])
    deal.invoice_checked_at = timezone.now()
    deal.invoice_error = _concept_warning(deal)
    if release:
        deal.invoice_busy_since = None
    # De factuur bepaalt de stand van de deal, maar alleen vooruit: een deal
    # die afviel of handmatig op betaald staat, zet WeFact niet terug.
    if deal.status in (Deal.Status.AGREED, Deal.Status.CONCEPT, Deal.Status.INVOICED):
        if state["status"] == 4:
            deal.status = Deal.Status.PAID
        elif state["status"] in (2, 3):
            deal.status = Deal.Status.INVOICED
        elif state["status"] == 0 and deal.status == Deal.Status.AGREED:
            deal.status = Deal.Status.CONCEPT
    deal.save(
        update_fields=[
            "invoice_id", "invoice_code", "invoice_status", "invoice_amount",
            "invoice_outstanding", "invoice_checked_at", "invoice_error", "invoice_busy_since",
            "status", "updated_at",
        ]
    )


def _locked(deal_id):
    """De deal, vergrendeld. Altijd binnen ``domain_transaction()``: eerst de
    centrale vergrendeling, dan de rij (dezelfde volgorde als overal)."""
    return (
        Deal.objects.select_for_update(of=("self",))
        .select_related("relation", "edition")
        .get(pk=deal_id)
    )


def _release(deal_id):
    Deal.objects.filter(pk=deal_id).update(invoice_busy_since=None)


def create_invoice(deal, *, actor=None, system=False):
    """Maakt de factuur van een deal in WeFact, als concept.

    Eén deal krijgt hoogstens één factuur. Dat gaat in drie stappen, zodat de
    app niet stilstaat terwijl WeFact antwoordt en een fout halverwege geen
    tweede factuur oplevert:

    1. nakijken en de deal claimen (``invoice_busy_since``), vastgelegd vóór
       het verzoek de deur uit gaat;
    2. het verzoek aan WeFact, zonder vergrendeling;
    3. de factuur vastleggen en de claim weghalen.

    Zegt WeFact duidelijk nee, dan gaat de claim weg. Is de uitkomst onbekend
    (geen antwoord, of het vastleggen mislukte), dan blijft hij staan en maakt
    de app geen factuur meer tot iemand in WeFact heeft gekeken
    (``detach_invoice``)."""
    with domain_transaction():
        deal = _locked(deal.pk)
        if deal.has_invoice:
            raise Refusal("Deze deal heeft al een factuur in WeFact.")
        if deal.invoice_busy:
            raise Refusal(_busy_text(deal))
        if not deal.confirmed:
            raise Refusal("Zet de deal eerst op Toegezegd.")
        missing = deal.relation.missing_for_debtor
        if missing:
            raise Refusal(
                f"{deal.relation.name} staat nog niet in WeFact. Vul bij de relatie eerst "
                f"{_and(missing)} in; dan maakt de app de klant daar aan."
            )
        lines = invoice_lines(deal)
        if not lines:
            raise Refusal("Deze deal heeft nog geen regels om te factureren.")
        if not wefact.configured():
            raise Refusal("WeFact is nog niet gekoppeld: de sleutel ontbreekt.")
        debtor_code = deal.relation.debtor_code
        relation_id = deal.relation_id
        # Met het nummer van de deal erin, zodat de factuur in WeFact terug te
        # vinden is als het antwoord verloren ging.
        reference = invoice_reference(deal)
        deal.invoice_busy_since = timezone.now()
        deal.save(update_fields=["invoice_busy_since"])

    new_debtor = False
    if not debtor_code:
        # Een sponsor die nog niet in WeFact staat: eerst de klant. Daarbij is
        # nog geen factuur gevraagd, dus mislukt het, dan gaat de claim weg.
        try:
            debtor_code = ensure_debtor(relation_id, actor=actor, system=system)
        except (Refusal, wefact.WeFactError):
            _release(deal.pk)
            raise
        new_debtor = True

    try:
        state = wefact.create_invoice(debtor_code, lines, reference=reference)
        if not state["id"]:
            raise wefact.WeFactUncertain("WeFact gaf geen factuurnummer terug.")
    except wefact.WeFactUncertain as error:
        raise wefact.WeFactUncertain(
            f"{error} Het is niet zeker of de factuur in WeFact is gemaakt: kijk daar bij de "
            f"concepten (kenmerk {reference}) voor je het opnieuw probeert."
        ) from error
    except wefact.WeFactError:
        # Een duidelijk nee: er is niets gemaakt.
        _release(deal.pk)
        raise

    try:
        with domain_transaction():
            deal = _locked(deal.pk)
            before = deal.status
            _store_invoice(deal, state)
            record_event(
                "sponsoring.invoice_created",
                actor=actor,
                system=system,
                target=deal,
                details={"invoice": state["code"], "lines": len(lines)},
            )
            if deal.status != before:
                record_event(
                    "sponsoring.deal_status",
                    system=True,
                    target=deal,
                    details={"from": before, "to": deal.status, "by": "wefact"},
                )
    except Exception as error:
        # De factuur staat in WeFact, maar hier niet. De claim blijft staan,
        # dus er komt geen tweede.
        logger.exception("sponsoring: factuur van deal %s gemaakt maar niet vastgelegd", deal.pk)
        raise wefact.WeFactUncertain(
            f"De factuur {state['code'] or ''} is in WeFact gemaakt, maar vastleggen in de app "
            "lukte niet. Maak geen nieuwe: meld dit aan de beheerder."
        ) from error
    # De klant is in dit verzoek pas gekoppeld of aangemaakt: zo'n factuur gaat
    # nooit in dezelfde adem de deur uit (``NEW_DEBTOR_TEXT``).
    deal.debtor_is_new = new_debtor
    return deal


def invoice_reference(deal):
    return f"Sponsoring {deal.edition.name}"[:48] + f" · {deal.pk}"


def _and(words):
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " en " + words[-1]


def ensure_debtor(relation_id, *, actor=None, system=False):
    """Zorgt dat de sponsor als klant in WeFact staat en geeft het
    debiteurnummer terug. Staat er daar al precies één met exact dezelfde
    naam, dan wordt die gekoppeld; anders maakt de app de klant aan.

    Eerst zoeken, dan pas maken: ging een eerder antwoord verloren, dan vindt
    de volgende poging de klant terug en komt er geen tweede.

    Een naam die er alleen op lijkt ("Jansen" en "Jansen B.V.") koppelt de app
    nooit zelf: een factuur naar het verkeerde bedrijf is erger dan een vraag."""
    relation = Relation.objects.get(pk=relation_id)
    if relation.debtor_code:
        return relation.debtor_code
    # Ook zonder rechtsvorm zoeken: wie op "Jansen B.V." zoekt, vindt de klant
    # "Jansen" of "Jansen BV" niet, en dan kwam er een tweede naast.
    full = " ".join(relation.name.split())
    core = " ".join(
        word for word in full.split() if _key(word) or not any(ch.isalnum() for ch in word)
    ) or full
    rows, most = [], 0
    for wanted in dict.fromkeys((full, core)):
        found = wefact.find_debtors(wanted)
        most = max(most, len(found))
        rows += [row for row in found if row["code"] not in {known["code"] for known in rows}]
    if most >= wefact.SEARCH_LIMIT:
        raise Refusal(
            f"In WeFact staan te veel klanten met {relation.name} in de naam om zeker te zijn. "
            "Haal bij Relaties de klanten op en koppel de juiste met de hand."
        )
    exact = " ".join(relation.name.split()).casefold()
    key = _key(relation.name)
    same = [row for row in rows if " ".join(row["name"].split()).casefold() == exact]
    alike = [row for row in rows if row not in same and key and _key(row["name"]) == key]
    if len(same) > 1:
        raise Refusal(
            f"In WeFact staan {len(same)} klanten die {relation.name} heten. Haal bij Relaties de "
            "klanten op en koppel de juiste met de hand."
        )
    if not same and alike:
        raise Refusal(
            f"In WeFact staat al {alike[0]['name']} ({alike[0]['code']}). Is dat dezelfde sponsor, haal "
            "dan bij Relaties de klanten op en koppel hem. Is het een ander bedrijf, pas dan de naam "
            "van de relatie aan zodat het verschil duidelijk is."
        )
    created = not same
    if same:
        found = same[0]
    else:
        try:
            found = wefact.create_debtor(
                name=relation.name,
                person=relation.contact_person,
                email=relation.email,
                address=relation.address,
                zipcode=relation.zipcode,
                city=relation.city,
                country=relation.country,
                coc_number=relation.coc_number,
                vat_number=relation.vat_number,
            )
        except wefact.WeFactUncertain as error:
            raise wefact.WeFactUncertain(
                f"{error} Het is niet zeker of de klant in WeFact is aangemaakt. Probeer het gerust "
                "opnieuw: de app kijkt eerst of hij er al staat."
            ) from error
    try:
        with domain_transaction():
            relation = Relation.objects.select_for_update().get(pk=relation_id)
            if relation.debtor_code and relation.debtor_code != found["code"]:
                return relation.debtor_code
            relation.debtor_code = found["code"]
            relation.wefact_id = found["id"]
            relation.synced_at = timezone.now()
            relation.save(update_fields=["debtor_code", "wefact_id", "synced_at"])
            # Geen naam of adres: het auditlog is niet te wissen.
            record_event(
                "sponsoring.debtor_created" if created else "sponsoring.debtor_linked",
                actor=actor,
                system=system,
                target=relation,
                details={"debtor": found["code"]},
            )
    except IntegrityError:
        raise Refusal(
            f"De klant {found['code']} in WeFact hoort al bij een andere relatie met dezelfde naam. "
            "Voeg de twee relaties samen bij Relaties."
        ) from None
    return found["code"]


def _busy_text(deal):
    if deal.has_invoice or timezone.now() - deal.invoice_busy_since < BUSY_GRACE:
        return BUSY_TEXT
    return UNKNOWN_TEXT


# Standen in WeFact waarin een factuur niets meer vraagt: een creditfactuur of
# een vervallen (gecrediteerde) factuur.
VOID = (8, 9)
# Alleen een concept of een vervallen factuur kan los van de deal.
DETACHABLE = (0, None, *VOID)


def _invoices_of(deal):
    """Wat er in WeFact op naam van deze sponsor staat, plus wat het bekende
    nummer oplevert. Alleen velden waarvan WeFact zegt dat je erop kunt
    zoeken. Gooit ``Refusal`` als dat geen zeker en volledig antwoord geeft: een
    storing is geen bewijs dat een factuur er niet is."""
    rows = {}
    try:
        for field, value in (("CompanyName", deal.relation.name), ("InvoiceCode", deal.invoice_code)):
            if not value:
                continue
            found = wefact.find_invoices(field, value)
            if len(found) >= wefact.SEARCH_LIMIT:
                raise Refusal(
                    f"In WeFact staan te veel facturen van {deal.relation.name} om zeker te zijn. "
                    "Vraag de beheerder om te kijken."
                )
            rows.update({row["id"]: row for row in found if row["id"]})
    except wefact.WeFactError as error:
        raise Refusal(
            f"{error} Zonder antwoord van WeFact is niet na te gaan of de factuur daar bestaat. "
            "Probeer het later opnieuw."
        ) from error
    return list(rows.values())


def _must_be_gone(deal):
    """Gooit ``Refusal`` als niet vaststaat dat de factuur uit WeFact weg is.
    Daarop loskoppelen levert een tweede factuur op."""
    if any(row["id"] == deal.invoice_id for row in _invoices_of(deal)):
        raise Refusal("De factuur staat nog in WeFact, maar ophalen lukte niet. Probeer het later opnieuw.")


def _lost_invoice(deal):
    """De factuur van een verzoek waarvan het antwoord verloren ging, herkend
    aan het kenmerk. None als hij er niet is."""
    reference = invoice_reference(deal)
    matches = []
    for row in _invoices_of(deal):
        try:
            state = wefact.show_invoice(row["id"])
        except wefact.WeFactError as error:
            raise Refusal(
                f"{error} Daardoor is niet na te gaan of de factuur in WeFact staat. Probeer het later opnieuw."
            ) from error
        if state["reference"] == reference and state["status"] not in VOID:
            matches.append(state)
    if not matches:
        return None
    state = matches[0]
    ours = totals(deal)["incl"]
    if len(matches) > 1 or state["amount"] is None or abs(state["amount"] - ours) > AMOUNT_TOLERANCE:
        # Bijvoorbeeld een oud concept dat al eens is losgekoppeld.
        raise Refusal(
            f"In WeFact staat al een factuur met het kenmerk {reference}, maar het is niet zeker dat "
            "die klopt. Gooi daar de concepten met dit kenmerk weg en probeer het opnieuw."
        )
    return state


def detach_invoice(deal, *, actor=None):
    """Maakt een deal weer vrij voor een nieuwe factuur. Voor twee gevallen:
    onbekend of WeFact de factuur heeft gemaakt (na nakijken in WeFact), en
    een concept dat in WeFact is weggegooid. Een verstuurde factuur gaat nooit
    los. Geeft een tekst terug over wat er is gedaan."""
    current = Deal.objects.select_related("edition", "relation").get(pk=deal.pk)
    state, adopted = None, False
    if current.has_invoice:
        if current.invoice_status not in DETACHABLE:
            raise Refusal(
                "Deze factuur is verstuurd en hoort bij de deal. Crediteer hem in WeFact en haal "
                "daarna hier de stand op."
            )
        if current.status == Deal.Status.PAID:
            raise Refusal(
                "Deze deal staat op Betaald. Zet hem eerst terug op Toegezegd als er echt een nieuwe "
                "factuur moet komen."
            )
        try:
            state = wefact.show_invoice(current.invoice_id)
        except (wefact.WeFactUncertain, wefact.WeFactDenied) as error:
            raise Refusal(
                f"{error} Zonder antwoord van WeFact is niet na te gaan of de factuur daar nog bestaat."
            ) from error
        except wefact.WeFactError:
            if not wefact.configured():
                raise Refusal(
                    "Zonder koppeling met WeFact is niet na te gaan of de factuur daar nog bestaat."
                ) from None
            # Kent WeFact hem niet meer, of kwam de vraag niet goed aan? Pas
            # als zoeken wél lukt en hij er niet bij zit, is hij echt weg.
            _must_be_gone(current)
            state = None
    elif not current.invoice_busy:
        raise Refusal("Deze deal heeft geen factuur.")
    elif timezone.now() - current.invoice_busy_since >= BUSY_GRACE:
        state = _lost_invoice(current)
        adopted = state is not None

    sent = False
    with domain_transaction():
        deal = _locked(deal.pk)
        if (deal.invoice_id, deal.invoice_status) != (current.invoice_id, current.invoice_status):
            # Intussen gemaakt, verstuurd of bijgewerkt: wat WeFact hierboven
            # zei, kan al achterhaald zijn.
            raise Refusal(BUSY_TEXT)
        if deal.invoice_busy and timezone.now() - deal.invoice_busy_since < BUSY_GRACE:
            raise Refusal(BUSY_TEXT)
        if adopted:
            # Het antwoord ging verloren, maar de factuur staat er: die hoort
            # bij deze deal. Loskoppelen zou een tweede opleveren.
            before = deal.status
            _store_invoice(deal, state)
            record_event(
                "sponsoring.invoice_created",
                actor=actor,
                target=deal,
                details={"invoice": state["code"], "found_again": True},
            )
            if deal.status != before:
                record_event(
                    "sponsoring.deal_status",
                    system=True,
                    target=deal,
                    details={"from": before, "to": deal.status, "by": "wefact"},
                )
                sync_free_tickets(deal)
        elif state is not None and state["status"] not in DETACHABLE:
            # Hij blijkt intussen verstuurd: de stand bijwerken, niet loskoppelen.
            before = deal.status
            _store_invoice(deal, state)
            if deal.status != before:
                record_event(
                    "sponsoring.deal_status",
                    system=True,
                    target=deal,
                    details={"from": before, "to": deal.status, "by": "wefact"},
                )
                sync_free_tickets(deal)
            sent = True
        else:
            old = deal.invoice_code or deal.invoice_id
            deal.invoice_id = deal.invoice_code = deal.invoice_error = ""
            deal.invoice_status = deal.invoice_amount = deal.invoice_outstanding = None
            deal.invoice_checked_at = deal.invoice_busy_since = None
            if deal.status in (Deal.Status.CONCEPT, Deal.Status.INVOICED):
                # Het concept is weg of de factuur gecrediteerd: de deal is
                # weer gewoon toegezegd.
                before = deal.status
                deal.status = Deal.Status.AGREED
                record_event(
                    "sponsoring.deal_status",
                    system=True,
                    target=deal,
                    details={"from": before, "to": deal.status, "by": "wefact"},
                )
            deal.save(
                update_fields=[
                    "invoice_id", "invoice_code", "invoice_status", "invoice_amount",
                    "invoice_outstanding", "invoice_checked_at", "invoice_error",
                    "invoice_busy_since", "status", "updated_at",
                ]
            )
            record_event(
                "sponsoring.invoice_detached",
                actor=actor,
                target=deal,
                details={"invoice": old, "in_wefact": state is not None},
            )
    if sent:
        raise Refusal("Deze factuur is intussen verstuurd en blijft bij de deal horen.")
    if adopted:
        return f"De factuur {state['code']} stond toch in WeFact en hangt nu aan deze deal."
    if state is not None and state["status"] in VOID:
        return (
            "De gecrediteerde factuur is losgekoppeld. Je kunt weer een factuur maken voor deze deal. "
            "Was er al iets betaald? Verreken dat dan in WeFact."
        )
    if state is not None:
        return (
            "De factuur is losgekoppeld. Het concept staat nog in WeFact: gooi het daar weg, "
            "anders staan er straks twee."
        )
    return "Je kunt weer een factuur maken voor deze deal."


def _concept_warning(deal):
    """Bij een concept: klopt het bedrag in WeFact met dat van de deal? Staat
    bij de deal tot het klopt of de factuur weg is."""
    if deal.invoice_status not in (0, None) or deal.invoice_amount is None:
        return ""
    return amount_problem(deal)[:300]


def amount_problem(deal):
    """Een tekst als het totaal in WeFact niet dat van de deal is (of niet te
    controleren valt), anders leeg. Vóór vanzelf versturen: een verkeerde
    btw-code mag geen verkeerde factuur de deur uit sturen."""
    ours = totals(deal)["incl"]
    theirs = deal.invoice_amount
    if theirs is not None and abs(theirs - ours) <= AMOUNT_TOLERANCE:
        return ""
    seen = "onbekend" if theirs is None else _euro(theirs)
    return (
        f"De conceptfactuur staat in WeFact, maar het bedrag daar ({seen}) is niet dat van de deal "
        f"({_euro(ours)} incl. btw). Kijk hem in WeFact na; klopt de btw-code? "
        "Versturen kan daarna met de knop."
    )


def _euro(value):
    return f"€ {value:.2f}".replace(".", ",")


def send_invoice(deal, *, actor=None, system=False):
    """Verstuurt de conceptfactuur. Vraagt eerst de stand op: ging een eerder
    antwoord verloren, dan is hij al weg en gaat hij niet nog een keer.

    Net als bij het maken: claimen, WeFact vragen zonder vergrendeling,
    vastleggen. Twee tikken tegelijk versturen samen één keer."""
    with domain_transaction():
        deal = _locked(deal.pk)
        if not deal.has_invoice:
            raise Refusal("Deze deal heeft nog geen factuur.")
        if not deal.confirmed:
            raise Refusal("Zet de deal eerst op Toegezegd.")
        if deal.invoice_status not in (0, None):
            raise Refusal("Deze factuur is al verstuurd.")
        if not Config.load().sending_enabled:
            raise Refusal(
                "Versturen vanuit de app staat uit. Kijk het concept na in WeFact en verstuur het daar."
            )
        # Een claim die nog onderweg kan zijn, houdt een tweede tik tegen. Een
        # oude neemt deze poging over: zij vraagt hieronder eerst de stand op,
        # dus wat toen al verstuurd is gaat niet nog een keer.
        if deal.invoice_busy and timezone.now() - deal.invoice_busy_since < BUSY_GRACE:
            raise Refusal(BUSY_TEXT)
        invoice_id, shown_amount = deal.invoice_id, deal.invoice_amount
        deal.invoice_busy_since = timezone.now()
        deal.save(update_fields=["invoice_busy_since"])

    try:
        state = wefact.show_invoice(invoice_id)
    except wefact.WeFactError:
        # Alleen gekeken: er is niets verstuurd.
        _release(deal.pk)
        raise
    already_sent = state["status"] not in (0, None)
    theirs = _stored_amount(state["amount"])
    if not already_sent and theirs != shown_amount and (
        theirs is None or abs(theirs - totals(deal)["incl"]) > AMOUNT_TOLERANCE
    ):
        # Intussen aangepast in WeFact: wie op Versturen tikte, zag een ander
        # bedrag staan. Klopt het nu juist met de deal, dan mag het gewoon.
        with domain_transaction():
            _store_invoice(_locked(deal.pk), state)
        raise Refusal(
            f"Het concept is in WeFact aangepast: het is nu {_euro(theirs) if theirs is not None else 'onbekend'}, "
            f"de deal is {_euro(totals(deal)['incl'])}. Er is niets verstuurd. Klopt het nieuwe bedrag, tik dan "
            "opnieuw op Versturen."
        )
    if not already_sent:
        try:
            state = wefact.send_invoice(invoice_id)
        except wefact.WeFactUncertain as error:
            raise wefact.WeFactUncertain(
                f"{error} Het is niet zeker of de factuur is verstuurd; haal de stand op voor je "
                "het opnieuw probeert."
            ) from error
        except wefact.WeFactError:
            _release(deal.pk)
            raise
        if state["status"] in (0, None):
            # WeFact zei "gelukt" maar laat geen verstuurde factuur zien. Nog
            # eens kijken; niet zelf invullen dat hij de deur uit is.
            try:
                state = wefact.show_invoice(invoice_id)
            except wefact.WeFactError:
                state = None
            if state is None or state["status"] in (0, None):
                raise wefact.WeFactUncertain(
                    "WeFact meldt niet dat de factuur is verstuurd. Kijk in WeFact en haal daarna "
                    "hier de stand op."
                )

    with domain_transaction():
        deal = _locked(deal.pk)
        before = deal.status
        _store_invoice(deal, state)
        if already_sent:
            if deal.status != before:
                record_event(
                    "sponsoring.deal_status",
                    system=True,
                    target=deal,
                    details={"from": before, "to": deal.status, "by": "wefact"},
                )
        else:
            record_event(
                "sponsoring.invoice_sent",
                actor=actor,
                system=system,
                target=deal,
                details={"invoice": deal.invoice_code},
            )
        sync_free_tickets(deal)
    return deal


def refresh_invoice(deal):
    """Haalt de stand van de factuur op: verstuurd, betaald, openstaand.

    De deal wordt ná het antwoord opnieuw gelezen en vergrendeld: wie hem
    intussen op Afgevallen zette, krijgt zijn status niet teruggedraaid."""
    if not deal.has_invoice:
        return deal
    try:
        state = wefact.show_invoice(deal.invoice_id)
    except wefact.WeFactError as error:
        # Ook een mislukte poging telt als gekeken: zo komt deze deal in het
        # uurlijkse commando niet steeds als eerste aan de beurt.
        Deal.objects.filter(pk=deal.pk).update(invoice_checked_at=timezone.now())
        if type(error) is wefact.WeFactError and deal.invoice_status in (0, None):
            raise wefact.WeFactError(
                f"{error} Is het concept in WeFact weggegooid, kies dan Loskoppelen."
            ) from error
        raise
    with domain_transaction():
        fresh = Deal.objects.select_for_update(of=("self",)).filter(pk=deal.pk).first()
        if fresh is None or not fresh.has_invoice or fresh.invoice_id != deal.invoice_id:
            return deal
        before = fresh.status
        # Een claim van een verzoek dat nog onderweg kan zijn, blijft staan.
        settled = (
            fresh.invoice_busy_since is None
            or timezone.now() - fresh.invoice_busy_since >= BUSY_GRACE
        )
        _store_invoice(fresh, state, release=settled)
        if fresh.status != before:
            record_event(
                "sponsoring.deal_status",
                system=True,
                target=fresh,
                details={"from": before, "to": fresh.status, "by": "wefact"},
            )
            sync_free_tickets(fresh)
    return fresh


def open_invoice_deals():
    """Voor het uurlijkse commando: de deals met een factuur die nog niet af is.
    Een creditfactuur of een vervallen factuur verandert niet meer."""
    return list(
        Deal.objects.filter(
            status__in=(Deal.Status.AGREED, Deal.Status.CONCEPT, Deal.Status.INVOICED)
        )
        .exclude(invoice_id="")
        .exclude(invoice_status__in=(8, 9))
        # Wie het langst niet is nagekeken eerst; nooit nagekeken vooraan.
        .order_by(F("invoice_checked_at").asc(nulls_first=True), "pk")[:500]
    )


def set_status(deal, status, *, actor=None, invoice=True):
    """Zet de status van een deal. Geeft een melding terug over de factuur als
    die er vanzelf bij hoort (of een lege tekst). ``invoice=False``: nooit
    vanzelf een factuur, ook niet als dat zo is ingesteld."""
    if status not in Deal.Status.values:
        raise ValueError(status)
    # Het vastleggen onder de centrale vergrendeling; de factuur die er
    # vanzelf bij kan horen pas daarna, zonder (WeFact kan traag zijn).
    with domain_transaction():
        # Opnieuw gelezen en vergrendeld: wat WeFact intussen zette (het
        # uurlijkse ophalen) wordt niet ongezien overschreven en het auditlog
        # zegt waar de deal echt vandaan kwam.
        fresh = _locked(deal.pk)
        before = fresh.status
        deal.status, deal.agreed_on = fresh.status, fresh.agreed_on
        if status == before:
            return ""
        deal.status = status
        if status in Deal.CONFIRMED and deal.agreed_on is None:
            deal.agreed_on = timezone.localdate()
        deal.save(update_fields=["status", "agreed_on", "updated_at"])
        record_event(
            "sponsoring.deal_status", actor=actor, target=deal, details={"from": before, "to": status}
        )
        sync_free_tickets(deal)
    if not invoice or status != Deal.Status.AGREED or before != Deal.Status.PROPOSED:
        return ""
    return auto_invoice(deal, actor=actor)


def note_error(deal, error):
    """Bewaart bij de deal wat er met de factuur misging. Een weigering van de
    app zelf (``Refusal``) hoort daar niet: met de factuur is niets mis."""
    if not isinstance(error, Refusal):
        Deal.objects.filter(pk=deal.pk).update(invoice_error=str(error)[:300])


NEW_DEBTOR_TEXT = (
    "De conceptfactuur staat klaar. De sponsor is nu pas als klant in WeFact gezet: kijk klant en "
    "concept daar na en verstuur de factuur daarna."
)


def auto_invoice(deal, *, actor=None):
    """Bij een toezegging: de factuur vanzelf, als dat zo is ingesteld."""
    mode = Config.load().effective_mode
    if mode == Config.InvoiceMode.MANUAL or deal.has_invoice or not wefact.configured():
        return ""
    try:
        deal = create_invoice(deal, actor=actor)
    except wefact.WeFactError as error:
        # Twee tikken tegelijk: de andere maakte hem al.
        if Deal.objects.filter(pk=deal.pk).exclude(invoice_id="").exists():
            return ""
        note_error(deal, error)
        return f"De factuur is niet gemaakt. {error}"
    if mode != Config.InvoiceMode.SEND:
        return "Er staat een conceptfactuur klaar in WeFact."
    if getattr(deal, "debtor_is_new", False):
        return NEW_DEBTOR_TEXT
    problem = amount_problem(deal)
    if problem:
        Deal.objects.filter(pk=deal.pk).update(invoice_error=problem[:300])
        return problem
    try:
        send_invoice(deal, actor=actor)
    except wefact.WeFactError as error:
        note_error(deal, error)
        return f"De conceptfactuur staat in WeFact, maar versturen lukte niet. {error}"
    return "De factuur is gemaakt en verstuurd."


# --- Relaties uit WeFact -------------------------------------------------------


def _key(name):
    """Een bedrijfsnaam om op te vergelijken: kleine letters, zonder leestekens
    en zonder rechtsvorm."""
    words = "".join(ch if ch.isalnum() else " " for ch in name.lower()).split()
    return " ".join(word for word in words if word not in {"bv", "vof", "nv", "b", "v"})


def name_key(name):
    """Waarop twee namen dezelfde relatie zijn: rechtsvorm, hoofdletters en
    leestekens tellen niet mee."""
    return _key(str(name)) or str(name).strip().lower()


def relation_index():
    """Alle relaties op naam. Bij meer dan één met dezelfde naam: die uit
    WeFact, en anders de oudste."""
    index = {}
    for relation in Relation.objects.order_by("pk"):
        key = name_key(relation.name)
        if key not in index or (relation.debtor_code and not index[key].debtor_code):
            index[key] = relation
    return index


def find_relation(name, index=None):
    """De bestaande relatie met deze naam, of None. ``index``: voor wie er
    veel achter elkaar zoekt (de Excel-import)."""
    return (relation_index() if index is None else index).get(name_key(name))


SYNC_CHUNK = 200


def sync_relations(*, actor=None):
    """Haalt de debiteuren uit WeFact op. Bestaande relaties worden bijgewerkt
    op debiteurnummer; een relatie zonder nummer (uit de Excel) wordt gekoppeld
    als precies één debiteur dezelfde naam heeft.

    Het ophalen gebeurt zonder vergrendeling; het vastleggen in stukken, zodat
    klokken en taken niet hoeven te wachten op een lange lijst."""
    rows = wefact.debtors()
    now = timezone.now()
    names = {}
    for row in rows:
        names[_key(row["name"])] = names.get(_key(row["name"]), 0) + 1

    counts = {"added": 0, "updated": 0, "linked": 0}
    for start in range(0, len(rows), SYNC_CHUNK):
        with domain_transaction():
            _store_relations(rows[start:start + SYNC_CHUNK], names, now, counts)
    with domain_transaction():
        Relation.objects.filter(debtor_code__in=[row["code"] for row in rows]).update(synced_at=now)
        Config.objects.filter(pk=Config.load().pk).update(relations_synced_at=now)
        record_event("sponsoring.relations_synced", actor=actor, details=dict(counts))
    return {**counts, "total": len(rows)}


def _store_relations(rows, names, now, counts):
    codes = [row["code"] for row in rows]
    by_code = {r.debtor_code: r for r in Relation.objects.filter(debtor_code__in=codes)}
    unlinked = {}
    for relation in Relation.objects.filter(debtor_code=""):
        unlinked.setdefault(_key(relation.name), []).append(relation)
    for row in rows:
        relation = by_code.get(row["code"])
        existing = relation is not None
        kind = "updated"
        if relation is None:
            candidates = unlinked.get(_key(row["name"]), [])
            if len(candidates) == 1 and names[_key(row["name"])] == 1:
                relation = candidates.pop()
                relation.debtor_code = row["code"]
                kind = "linked"
            else:
                relation = Relation(debtor_code=row["code"])
                kind = "added"
        old_name = relation.name
        # Een eigen contactpersoon of adres uit de Excel blijft staan als
        # WeFact er niets over weet.
        wanted = {
            "wefact_id": row["id"],
            "name": row["name"],
            "contact_person": row["person"] or relation.contact_person,
            "email": row["email"] or relation.email,
        }
        # Wat niet veranderd is, wordt niet opnieuw opgeslagen: bij een paar
        # duizend debiteuren scheelt dat even zoveel schrijfacties.
        if existing and all(getattr(relation, name) == value for name, value in wanted.items()):
            counts["updated"] += 1
            continue
        for name, value in wanted.items():
            setattr(relation, name, value)
        relation.synced_at = now
        try:
            with transaction.atomic():
                relation.save()
        except IntegrityError:
            continue
        counts[kind] += 1
        by_code[row["code"]] = relation
        if old_name and old_name != relation.name:
            # De vrijkaartenlijst toont de naam van de sponsor.
            FreeTicket.objects.filter(deal__relation=relation).update(name=relation.name[:160])
