"""De regels van sponsoring: wat een deal waard is, wat er van een pakket nog
vrij is, wanneer er een factuur komt en wat er op de vrijkaartenlijst staat."""

from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from festival.models import EventDay
from uren.audit import record_event

from . import wefact
from .models import (
    VAT_HIGH,
    Config,
    Deal,
    DealLine,
    FreeTicket,
    FreeTicketDay,
    Package,
    Relation,
)

CENT = Decimal("0.01")
ZERO = Decimal("0")
# Wat er in het veld ``FreeTicket.count`` past.
MAX_TICKETS_PER_ROW = 32767
# Zoveel mag het totaal in WeFact afwijken van dat van de app (afronding per
# regel); meer wijst op een verkeerde btw-code.
AMOUNT_TOLERANCE = Decimal("0.10")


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
    from_lines = sum(line.free_tickets for line in lines)
    override = deal.free_tickets_override
    return {
        "excl": excl,
        "vat": [{"rate": rate, "amount": value} for rate, value in vat.items()],
        "incl": excl + sum(vat.values(), ZERO),
        "tickets_from_lines": from_lines,
        "tickets": from_lines if override is None else override,
    }


def free_tickets(deal):
    if deal.free_tickets_override is not None:
        return deal.free_tickets_override
    return deal.lines.aggregate(total=Sum("free_tickets"))["total"] or 0


# --- Pakketten -----------------------------------------------------------------


def package_usage(edition):
    """Per pakket: hoeveel er verkocht zijn (toegezegd of verder), hoeveel er
    in een voorstel zitten en hoeveel er nog vrij zijn (``None`` = onbeperkt)."""
    sold, proposed = {}, {}
    rows = (
        DealLine.objects.filter(deal__edition=edition, package__isnull=False)
        .exclude(deal__status=Deal.Status.LOST)
        .values_list("package_id", "deal__status", "quantity")
    )
    for package_id, status, quantity in rows:
        target = sold if status in Deal.CONFIRMED else proposed
        target[package_id] = target.get(package_id, 0) + quantity
    usage = []
    for package in Package.objects.filter(edition=edition):
        n_sold = sold.get(package.pk, 0)
        n_proposed = proposed.get(package.pk, 0)
        left = None if package.available is None else package.available - n_sold
        usage.append(
            {
                "package": package,
                "sold": n_sold,
                "proposed": n_proposed,
                "left": left,
                "full": left is not None and left <= 0,
                "over": left is not None and left < 0,
                "revenue": package.price * n_sold,
                "open_value": package.price * max(left, 0) if left is not None else None,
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
        "to_invoice": by_status[Deal.Status.AGREED]["amount"],
        "to_invoice_count": by_status[Deal.Status.AGREED]["count"],
        "outstanding": by_status[Deal.Status.INVOICED]["amount"],
        "outstanding_count": by_status[Deal.Status.INVOICED]["count"],
        "proposed": by_status[Deal.Status.PROPOSED]["amount"],
        "proposed_count": by_status[Deal.Status.PROPOSED]["count"],
        "open_value": open_value,
        "tickets": tickets,
        "usage": usage,
        "sold_packages": sum(row["sold"] for row in usage),
        "open_packages": sum(row["left"] for row in usage if row["left"] and row["left"] > 0),
    }


# --- Vrijkaarten ---------------------------------------------------------------


def sync_free_tickets(deal):
    """De regel van een deal op de vrijkaartenlijst: staat er zodra de deal is
    toegezegd en vrijkaarten heeft, en verdwijnt als dat niet meer zo is."""
    count = min(free_tickets(deal), MAX_TICKETS_PER_ROW) if deal.confirmed else 0
    row = FreeTicket.objects.filter(deal=deal).first()
    if count <= 0:
        if row is not None:
            row.delete()
        return None
    if row is None:
        return FreeTicket.objects.create(
            edition=deal.edition,
            category=FreeTicket.Category.SPONSOR,
            name=deal.relation.name[:160],
            count=count,
            deal=deal,
        )
    if row.count != count or row.name != deal.relation.name[:160]:
        row.count = count
        row.name = deal.relation.name[:160]
        row.save(update_fields=["count", "name"])
        # Minder kaarten dan er over de dagen verdeeld waren: de verdeling
        # klopt niet meer en moet opnieuw.
        if (row.days.aggregate(total=Sum("count"))["total"] or 0) > count:
            row.days.all().delete()
    return row


def show_days(edition):
    return list(EventDay.objects.filter(edition=edition, kind=EventDay.Kind.SHOW))


def set_day_counts(ticket, counts):
    """``counts``: ``{dag-id: aantal}``. Nul of leeg haalt de dag weg."""
    with transaction.atomic():
        ticket.days.all().delete()
        FreeTicketDay.objects.bulk_create(
            [
                FreeTicketDay(ticket=ticket, day_id=day_id, count=count)
                for day_id, count in counts.items()
                if count > 0
            ]
        )


def ticket_overview(edition):
    """De lijst per categorie, met per dag het aantal en wat nog te verdelen is."""
    days = show_days(edition)
    rows = list(
        FreeTicket.objects.filter(edition=edition).select_related("deal").prefetch_related("days")
    )
    groups, per_day, total, unassigned = [], dict.fromkeys((d.pk for d in days), 0), 0, 0
    for key, label in FreeTicket.Category.choices:
        items = []
        for row in rows:
            if row.category != key:
                continue
            split = {item.day_id: item.count for item in row.days.all()}
            assigned = sum(split.values())
            row.day_split = [(day, split[day.pk]) for day in days if split.get(day.pk)]
            row.unassigned = row.count - assigned
            for day_id, count in split.items():
                if day_id in per_day:
                    per_day[day_id] += count
            total += row.count
            unassigned += max(row.unassigned, 0)
            items.append(row)
        groups.append({"key": key, "label": label, "items": items, "count": sum(i.count for i in items)})
    return {
        "days": days,
        "groups": groups,
        "total": total,
        "unassigned": unassigned,
        "per_day": [{"day": day, "count": per_day[day.pk]} for day in days],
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


def _store_invoice(deal, state):
    deal.invoice_id = state["id"] or deal.invoice_id
    deal.invoice_code = state["code"] or deal.invoice_code
    deal.invoice_status = state["status"]
    deal.invoice_amount = state["amount"]
    deal.invoice_outstanding = state["outstanding"]
    deal.invoice_checked_at = timezone.now()
    deal.invoice_error = ""
    # De factuur bepaalt de stand van de deal, maar alleen vooruit: een deal
    # die afviel of handmatig op betaald staat, zet WeFact niet terug.
    if deal.status in (Deal.Status.AGREED, Deal.Status.INVOICED):
        if state["status"] == 4:
            deal.status = Deal.Status.PAID
        elif state["status"] in (2, 3):
            deal.status = Deal.Status.INVOICED
    deal.save(
        update_fields=[
            "invoice_id", "invoice_code", "invoice_status", "invoice_amount",
            "invoice_outstanding", "invoice_checked_at", "invoice_error", "status", "updated_at",
        ]
    )


def create_invoice(deal, *, actor=None, system=False):
    """Maakt de factuur van een deal in WeFact, als concept.

    Eén deal krijgt hoogstens één factuur: de rij wordt vergrendeld zodat twee
    tikken (of de knop en de automaat) er samen niet twee maken."""
    with transaction.atomic():
        deal = Deal.objects.select_for_update(of=("self",)).select_related("relation", "edition").get(pk=deal.pk)
        if deal.has_invoice:
            raise wefact.WeFactError("Deze deal heeft al een factuur in WeFact.")
        if not deal.confirmed:
            raise wefact.WeFactError("Zet de deal eerst op Toegezegd.")
        if not deal.relation.debtor_code:
            raise wefact.WeFactError(
                "Deze sponsor is nog niet gekoppeld aan een relatie in WeFact. Koppel hem eerst bij Relaties."
            )
        lines = invoice_lines(deal)
        if not lines:
            raise wefact.WeFactError("Deze deal heeft nog geen regels om te factureren.")
        try:
            state = wefact.create_invoice(
                deal.relation.debtor_code,
                lines,
                # Met het nummer van de deal erin, zodat een dubbele in WeFact
                # terug te vinden is.
                reference=f"Sponsoring {deal.edition.name}"[:48] + f" · {deal.pk}",
            )
            if not state["id"]:
                raise wefact.WeFactUncertain("WeFact gaf geen factuurnummer terug.")
        except wefact.WeFactUncertain as error:
            raise wefact.WeFactUncertain(
                f"{error} Het is niet zeker of de factuur in WeFact is gemaakt: kijk daar bij de "
                "concepten voor je het opnieuw probeert."
            ) from error
        _store_invoice(deal, state)
        record_event(
            "sponsoring.invoice_created",
            actor=actor,
            system=system,
            target=deal,
            details={"invoice": state["code"], "lines": len(lines)},
        )
    return deal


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
    antwoord verloren, dan is hij al weg en gaat hij niet nog een keer."""
    with transaction.atomic():
        deal = Deal.objects.select_for_update().get(pk=deal.pk)
        if not deal.has_invoice:
            raise wefact.WeFactError("Deze deal heeft nog geen factuur.")
        if not deal.confirmed:
            raise wefact.WeFactError("Zet de deal eerst op Toegezegd.")
        if deal.invoice_status not in (0, None):
            raise wefact.WeFactError("Deze factuur is al verstuurd.")
        if not Config.load().sending_enabled:
            raise wefact.WeFactError(
                "Versturen vanuit de app staat uit. Kijk het concept na in WeFact en verstuur het daar."
            )
        before = deal.status
        state = wefact.show_invoice(deal.invoice_id)
        already_sent = state["status"] not in (0, None)
        if not already_sent:
            try:
                state = wefact.send_invoice(deal.invoice_id)
            except wefact.WeFactUncertain as error:
                raise wefact.WeFactUncertain(
                    f"{error} Het is niet zeker of de factuur is verstuurd; haal de stand op voor je "
                    "het opnieuw probeert."
                ) from error
            # Na het versturen is de stand hoe dan ook "verzonden", ook als
            # WeFact die niet meestuurt.
            if state["status"] in (0, None):
                state["status"] = 2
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
    state = wefact.show_invoice(deal.invoice_id)
    with transaction.atomic():
        fresh = Deal.objects.select_for_update().filter(pk=deal.pk).first()
        if fresh is None or not fresh.has_invoice:
            return deal
        before = fresh.status
        _store_invoice(fresh, state)
        changed = fresh.status != before
        if changed:
            record_event(
                "sponsoring.deal_status",
                system=True,
                target=fresh,
                details={"from": before, "to": fresh.status, "by": "wefact"},
            )
    if changed:
        sync_free_tickets(fresh)
    return fresh


def open_invoice_deals():
    """Voor het uurlijkse commando: de deals met een factuur die nog niet af is.
    Een creditfactuur of een vervallen factuur verandert niet meer."""
    return list(
        Deal.objects.filter(status__in=(Deal.Status.AGREED, Deal.Status.INVOICED))
        .exclude(invoice_id="")
        .exclude(invoice_status__in=(8, 9))
        .order_by("invoice_checked_at")[:500]
    )


def set_status(deal, status, *, actor=None, invoice=True):
    """Zet de status van een deal. Geeft een melding terug over de factuur als
    die er vanzelf bij hoort (of een lege tekst). ``invoice=False``: nooit
    vanzelf een factuur, ook niet als dat zo is ingesteld."""
    if status not in Deal.Status.values:
        raise ValueError(status)
    before = deal.status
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
        Deal.objects.filter(pk=deal.pk).update(invoice_error=str(error)[:300])
        return f"De factuur is niet gemaakt. {error}"
    if mode != Config.InvoiceMode.SEND:
        return "Er staat een conceptfactuur klaar in WeFact."
    problem = amount_problem(deal)
    if problem:
        Deal.objects.filter(pk=deal.pk).update(invoice_error=problem[:300])
        return problem
    try:
        send_invoice(deal, actor=actor)
    except wefact.WeFactError as error:
        Deal.objects.filter(pk=deal.pk).update(invoice_error=str(error)[:300])
        return f"De conceptfactuur staat in WeFact, maar versturen lukte niet. {error}"
    return "De factuur is gemaakt en verstuurd."


# --- Relaties uit WeFact -------------------------------------------------------


def _key(name):
    """Een bedrijfsnaam om op te vergelijken: kleine letters, zonder leestekens
    en zonder rechtsvorm."""
    words = "".join(ch if ch.isalnum() else " " for ch in name.lower()).split()
    return " ".join(word for word in words if word not in {"bv", "vof", "nv", "b", "v"})


def sync_relations(*, actor=None):
    """Haalt de debiteuren uit WeFact op. Bestaande relaties worden bijgewerkt
    op debiteurnummer; een relatie zonder nummer (uit de Excel) wordt gekoppeld
    als precies één debiteur dezelfde naam heeft."""
    rows = wefact.debtors()
    now = timezone.now()
    by_code = {r.debtor_code: r for r in Relation.objects.exclude(debtor_code="")}
    unlinked = {}
    for relation in Relation.objects.filter(debtor_code=""):
        unlinked.setdefault(_key(relation.name), []).append(relation)
    names = {}
    for row in rows:
        names[_key(row["name"])] = names.get(_key(row["name"]), 0) + 1

    added = updated = linked = 0
    for row in rows:
        relation = by_code.get(row["code"])
        existing = relation is not None
        if relation is None:
            candidates = unlinked.get(_key(row["name"]), [])
            if len(candidates) == 1 and names[_key(row["name"])] == 1:
                relation = candidates.pop()
                relation.debtor_code = row["code"]
                linked += 1
            else:
                relation = Relation(debtor_code=row["code"])
                added += 1
        else:
            updated += 1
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
            continue
        for name, value in wanted.items():
            setattr(relation, name, value)
        relation.synced_at = now
        try:
            with transaction.atomic():
                relation.save()
        except IntegrityError:
            continue
        by_code[row["code"]] = relation
        if old_name and old_name != relation.name:
            # De vrijkaartenlijst toont de naam van de sponsor.
            FreeTicket.objects.filter(deal__relation=relation).update(name=relation.name[:160])
    Relation.objects.filter(debtor_code__in=[row["code"] for row in rows]).update(synced_at=now)
    Config.objects.filter(pk=Config.load().pk).update(relations_synced_at=now)
    record_event(
        "sponsoring.relations_synced",
        actor=actor,
        details={"added": added, "updated": updated, "linked": linked},
    )
    return {"added": added, "updated": updated, "linked": linked, "total": len(rows)}
