"""De sponsoradministratie uit Excel inlezen (tabblad Sponsoroverzicht).

Tot 2027 stond de administratie in een Excel-bestand met één regel per
sponsor: bedrijf, contactpersoon, hoogstens drie pakketten ("01 - Brons"),
vrijkaarten per dag en vinkjes voor logo, factuur en betaling. Dat bestand
gaat in twee stappen de app in, net als de contacten: eerst uploaden en per
regel zien wat ermee gebeurt, daarna pas bevestigen.

Een regel wordt een relatie (als die er nog niet is, zonder debiteurnummer) en
een deal met de pakketten als regels. Een dubbele sponsor wordt nooit stil
overgeslagen of overschreven: bij elke dubbele regel kies je wat er gebeurt
(``CHOICES``). Dubbel is een sponsor die in deze editie al een deal heeft, een
naam die op een bestaande relatie lijkt (``duplicates.look_alike``) of een
sponsor die twee keer in het bestand staat. Zonder keuze gebeurt het
voorzichtigste: niets veranderen. Er wordt bij het inlezen nooit een factuur
gemaakt, en een deal met een factuur houdt zijn pakketten.

Het bestand komt van buiten: de grenzen en het veilige uitpakken zijn die van
de contactenimport (``festival/contact_import.py``).
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.core import signing
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError

from festival.contact_import import MAX_BYTES, ImportProblem, _xlsx_rows
from uren.audit import record_event
from uren.locking import domain_transaction

from . import duplicates, services
from .models import MAX_AMOUNT, Deal, DealLine, Package, Relation

__all__ = ["MAX_BYTES", "ImportProblem", "read", "load_payload", "save"]

MAX_ROWS = 300
PAYLOAD_SALT = "sponsoring.excel_import"
PAYLOAD_MAX_AGE = 60 * 60

# Kolomkoppen, in kleine letters en zonder wat tussen haakjes staat.
COLUMNS = {
    "datum binnenkomst": "date",
    "bedrijfsnaam": "name",
    "contactpersoon": "person",
    "e-mailadres": "email",
    "pakket 1": "package1",
    "prijs pakket 1": "price1",
    "pakket 2": "package2",
    "prijs pakket 2": "price2",
    "pakket 3": "package3",
    "prijs pakket 3": "price3",
    "totaal vrijkaarten": "tickets",
    "vrijkaarten vrijdag": "friday",
    "vrijkaarten zaterdag": "saturday",
    "logo ontvangen?": "logo",
    "factuuradres afwijkend?": "invoice_address",
    "factuur verstuurd?": "invoiced",
    "betaling ontvangen?": "paid",
    "notities": "note",
}


# Wat er met een dubbele regel kan gebeuren. Welke keuzes een regel krijgt,
# hangt af van wat er al staat (``judge``).
CHOICES = {
    "nieuw": "Nieuwe sponsor",
    "andere": "Andere sponsor: nieuw aanmaken",
    "koppel": "Zelfde sponsor: deal bij de bestaande relatie",
    "samenvoegen": "Samenvoegen: pakketten uit de Excel erbij",
    "vervangen": "Vervangen: alles zoals in de Excel",
    "overnemen": "Gegevens uit de Excel overnemen",
    "behouden": "Bestaande houden",
    "bij-regel": "Samenvoegen met de eerdere regel",
    "overslaan": "Overslaan",
}
# De keuzes die een deal veranderen; bij een deal met een factuur kan dat
# alleen zonder de pakketten aan te raken.
TOUCHES_LINES = ("samenvoegen", "vervangen")
# Keuzes waarbij een regel pakketten in een deal zet: alleen dan kan een
# latere regel uit hetzelfde bestand er "bij".
TAKES_LINES = ("nieuw", "andere", "koppel", "samenvoegen", "vervangen")


@dataclass
class Row:
    line: int
    data: dict
    state: str = "nieuw"
    reason: str = ""
    packages: list = field(default_factory=list)
    # Bij een dubbele regel: de bestaande relatie en deal, en wat je kunt kiezen.
    relation: object = None
    deal: object = None
    existing: list = field(default_factory=list)
    choices: list = field(default_factory=list)
    default: str = "nieuw"
    earlier: int = 0

    @property
    def needs_choice(self):
        return len(self.choices) > 1

    @property
    def choice_options(self):
        return [(value, CHOICES[value]) for value in self.choices]


@dataclass
class Parsed:
    rows: list

    @property
    def fresh(self):
        return [row for row in self.rows if row.state == "nieuw"]

    @property
    def skipped(self):
        return [row for row in self.rows if row.state != "nieuw" and not row.needs_choice]

    @property
    def doubles(self):
        return [row for row in self.rows if row.needs_choice]

    @property
    def actionable(self):
        return [row for row in self.rows if row.state == "nieuw" or row.needs_choice]

    def payload_for(self, user):
        return signing.dumps([row.data for row in self.rows], salt=_salt(user), compress=True)


def _salt(user):
    return f"{PAYLOAD_SALT}.{user.pk}"


def _header(value):
    text = re.sub(r"\(.*?\)", "", str(value or "")).strip().lower()
    return " ".join(text.split())


def _text(value, limit=200):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split())[:limit]


def _yes(value):
    return _text(value).lower() in ("ja", "j", "yes", "x", "true", "1")


def _number(value):
    try:
        number = int(float(str(value).replace(",", ".")))
    except (TypeError, ValueError, OverflowError):
        # Ook "nan" en "inf": een cel met een kapotte formule.
        return 0
    return number if 0 <= number <= 2000 else 0


def _count(value):
    """Een aantal, of ``None`` als de cel leeg is of er geen bruikbaar getal
    in staat: dat is "onbekend", niet nul."""
    try:
        number = int(float(str(value).replace(",", ".")))
    except (TypeError, ValueError, OverflowError):
        return None
    return number if 0 <= number <= 2000 else None


def _money(value):
    if value in (None, ""):
        return None
    text = str(value).replace("€", "").replace(" ", "").replace("\xa0", "").removesuffix(",-")
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif isinstance(value, str) and re.fullmatch(r"\d{1,3}(\.\d{3})+", text):
        # Als tekst getypt: 1.250 is twaalfhonderdvijftig, net als in de formulieren.
        text = text.replace(".", "")
    try:
        amount = Decimal(text).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() and 0 <= amount <= MAX_AMOUNT else None


def _date(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    match = re.fullmatch(r"(\d{1,2})-(\d{1,2})-(\d{4})", _text(value))
    if match:
        try:
            return date(int(match[3]), int(match[2]), int(match[1])).isoformat()
        except ValueError:
            return ""
    return ""


def _package(value, price):
    """``"01 - Brons"`` wordt ``{"number": 1, "name": "Brons", "price": "300.00"}``.
    De lege keuze uit de Excel ("22 - NVT") levert niets op."""
    text = _text(value)
    match = re.fullmatch(r"(\d{1,3})\s*[-–]\s*(.+)", text)
    if not match:
        return None
    name = match[2].strip()
    if name.lower() in ("nvt", "n.v.t."):
        return None
    amount = _money(price)
    return {"number": int(match[1]), "name": name[:120], "price": str(amount) if amount is not None else ""}


def read(data, filename=""):
    """Leest het bestand en beoordeelt elke regel tegen wat er al staat."""
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise ImportProblem("Kies het Excel-bestand van de sponsoradministratie (.xlsx).")
    columns, raw = None, []
    for index, cells in enumerate(_xlsx_rows(data), start=1):
        if columns is None:
            found = {COLUMNS[_header(cell)]: position for position, cell in enumerate(cells) if _header(cell) in COLUMNS}
            if "name" in found and "package1" in found:
                columns = found
            elif index > 10:
                break
            continue
        values = {key: cells[position] if position < len(cells) else None for key, position in columns.items()}
        if not _text(values.get("name")):
            continue
        raw.append((index, values))
        if len(raw) > MAX_ROWS:
            raise ImportProblem(f"Er staan meer dan {MAX_ROWS} sponsoren in dit bestand.")
    if columns is None:
        raise ImportProblem(
            "Dit lijkt niet de sponsoradministratie: de kolommen Bedrijfsnaam en Pakket 1 ontbreken."
        )
    if not raw:
        raise ImportProblem("Er staan geen sponsoren in dit bestand.")
    rows = []
    for index, values in raw:
        packages = [
            package
            for package in (_package(values.get(f"package{n}"), values.get(f"price{n}")) for n in (1, 2, 3))
            if package
        ]
        note = _text(values.get("note"), 1000)
        email = _text(values.get("email"), 254)
        try:
            validate_email(email) if email else None
        except ValidationError:
            note = f"{note}\nE-mail in de Excel: {email}".strip()
            email = ""
        address = _text(values.get("invoice_address"), 200)
        if address and address.lower() not in ("nee", "n"):
            note = f"{note}\nFactuuradres: {address}".strip()
        status = Deal.Status.AGREED
        if _yes(values.get("paid")):
            status = Deal.Status.PAID
        elif _yes(values.get("invoiced")):
            status = Deal.Status.INVOICED
        rows.append(
            Row(
                line=index,
                data={
                    # Het regelnummer in de Excel: daarop staan de keuzes.
                    "line": index,
                    "name": _text(values.get("name"), 160),
                    "person": _text(values.get("person"), 120),
                    "email": email,
                    "date": _date(values.get("date")),
                    "packages": packages,
                    "tickets": _count(values.get("tickets")),
                    "friday": _number(values.get("friday")),
                    "saturday": _number(values.get("saturday")),
                    "logo": _yes(values.get("logo")),
                    "status": status,
                    "note": note,
                },
            )
        )
    return Parsed(rows)


def _line_identity(package, name, amount):
    """Waarop twee pakketregels hetzelfde zijn: het pakket (of de naam bij
    maatwerk) en het bedrag."""
    label = f"pakket:{package.pk}" if package is not None else f"naam:{services._key(str(name))}"
    return (label, str(amount if amount is not None else ""))


def _excel_lines(row):
    result = []
    for item in row.packages:
        package = item["package"]
        amount = item["amount"]
        if package is not None and amount is None:
            amount = package.price
        result.append(_line_identity(package, item["name"], amount))
    return sorted(result)


def _deal_lines(deal):
    return sorted(
        _line_identity(line.package if line.package_id else None, line.description, line.amount)
        for line in deal.lines.select_related("package")
        if line.kind != DealLine.Kind.TICKETS
    )


def _deal_choices(row, deal):
    """De keuzes voor een sponsor die in deze editie al een deal heeft."""
    row.existing = [
        line.package.name if line.package_id else line.description
        for line in deal.lines.select_related("package")
        if line.kind != DealLine.Kind.TICKETS
    ]
    same = _excel_lines(row) == _deal_lines(deal)
    if deal.lines_locked:
        row.reason = "heeft al een deal met een factuur; de pakketten blijven zoals ze zijn"
        return ["behouden", "overnemen"], "behouden"
    if same:
        row.reason = "heeft al een deal met dezelfde pakketten"
        return ["behouden", "overnemen"], "behouden"
    row.reason = "heeft al een deal met andere pakketten"
    return ["overslaan", "samenvoegen", "vervangen"], "overslaan"


def judge(rows, edition):
    """Zet bij elke regel wat er al staat en wat je kunt kiezen."""
    # Vergeleken zonder leestekens en rechtsvorm: een sponsor die intussen aan
    # WeFact is gekoppeld en daar "Bakkerij Jansen B.V." heet, is dezelfde.
    index = services.relation_index()
    deals = {deal.relation_id: deal for deal in Deal.objects.filter(edition=edition).select_related("relation")}
    candidates = list(index.values())
    packages = {package.number: package for package in Package.objects.filter(edition=edition)}
    seen = {}
    for row in rows:
        row.packages = [
            {**item, "package": _same_package(packages.get(item["number"]), item), "amount": _money(item["price"])}
            for item in row.data["packages"]
        ]
        key = _name_key(row.data["name"])
        if key in seen:
            first = seen[key]
            row.state, row.earlier = "dubbel in bestand", first.line
            if _excel_lines(row) == _excel_lines(first):
                row.reason = f"staat al in regel {first.line} met dezelfde pakketten"
                row.choices, row.default = ["overslaan"], "overslaan"
            else:
                row.reason = f"staat ook in regel {first.line}, met andere pakketten"
                row.choices = ["overslaan", *(["bij-regel"] if _can_take(first) else [])]
                row.default = "overslaan"
            continue
        seen[key] = row
        relation = index.get(key)
        if relation is not None:
            row.relation = relation
            deal = deals.get(relation.pk)
            if deal is None:
                row.state, row.reason = "nieuw", f"komt bij de bestaande relatie {relation.name}"
                row.choices, row.default = ["nieuw"], "nieuw"
            else:
                row.state, row.deal = "dubbel", deal
                row.choices, row.default = _deal_choices(row, deal)
            continue
        alike = duplicates.find_look_alikes(row.data["name"], candidates)
        if not alike:
            earlier = next(
                (other for other_key, other in seen.items() if other_key != key and duplicates.look_alike(key, other_key)),
                None,
            )
            if earlier is None:
                row.choices, row.default = ["nieuw"], "nieuw"
            else:
                row.state, row.earlier = "dubbel in bestand", earlier.line
                row.reason = f"lijkt op {earlier.data['name']} in regel {earlier.line}"
                row.choices = ["overslaan", "andere", *(["bij-regel"] if _can_take(earlier) else [])]
                row.default = "overslaan"
            continue
        # De beste kandidaat: die met een deal in deze editie, anders de eerste.
        alike.sort(key=lambda item: (item.pk not in deals, item.pk))
        relation = alike[0]
        row.state, row.relation = "lijkt op", relation
        deal = deals.get(relation.pk)
        if deal is None:
            row.reason = f"lijkt op de relatie {relation.name}"
            row.choices, row.default = ["overslaan", "andere", "koppel"], "overslaan"
        else:
            row.deal = deal
            choices, _default = _deal_choices(row, deal)
            row.reason = f"lijkt op {relation.name}, die " + row.reason
            row.choices, row.default = ["overslaan", "andere", *[c for c in choices if c != "overslaan"]], "overslaan"
    return rows


_name_key = services.name_key


def _can_take(row):
    return any(choice in TAKES_LINES for choice in row.choices)


def _same_package(package, item):
    """Het pakket met dit nummer, als het ook zo heet. Zijn de nummers in de
    app anders dan in de Excel, dan wordt de regel maatwerk met de naam en de
    prijs uit de Excel in plaats van stil een ander pakket."""
    if package is None:
        return None
    ours, theirs = services._key(package.name), services._key(str(item.get("name", "")))
    if not ours or not theirs or ours in theirs or theirs in ours:
        return package
    return None




def load_payload(payload, user):
    try:
        rows = signing.loads(payload, salt=_salt(user), max_age=PAYLOAD_MAX_AGE)
    except signing.BadSignature:
        return None
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        return None
    return [row for row in rows if isinstance(row, dict)]


def _weekday_day(days, weekday):
    """De showdag op deze weekdag, als dat er precies één is."""
    found = [day for day in days if day.date.weekday() == weekday]
    return found[0] if len(found) == 1 else None


def _agreed_on(data):
    if data.get("date"):
        try:
            return date.fromisoformat(data["date"])
        except ValueError:
            return None
    return None


def _add_lines(deal, row, *, skip=()):
    """De pakketten uit de Excel als regels van de deal. ``skip``: wat er al
    op staat (bij samenvoegen). Geeft de vrijkaarten uit de pakketten."""
    from_lines = 0
    skip = list(skip)
    for item in row.packages:
        package = item["package"]
        price = _money(item["price"])
        if package is not None:
            line = DealLine(
                deal=deal,
                kind=DealLine.Kind.PACKAGE,
                package=package,
                description=f"Sponsorpakket {package.name}"[:200],
                unit_price=package.price if price is None else price,
                free_tickets=package.free_tickets,
            )
        else:
            # Een pakket dat hier niet bestaat (maatwerk, KOZ Kids).
            line = DealLine(
                deal=deal,
                kind=DealLine.Kind.CUSTOM,
                description=str(item["name"])[:200],
                unit_price=price or Decimal("0"),
            )
        identity = _line_identity(package, item["name"], line.unit_price * line.quantity)
        if identity in skip:
            skip.remove(identity)
            continue
        line.save()
        from_lines += line.free_tickets
    return from_lines


def _set_tickets(deal, data, from_lines, friday, saturday):
    """De vrijkaarten uit de Excel: het totaal (als dat anders is dan wat de
    pakketten geven) en de verdeling over vrijdag en zaterdag."""
    tickets = data.get("tickets")
    if isinstance(tickets, int) and not isinstance(tickets, bool) and 0 <= tickets <= 2000 and tickets != from_lines:
        deal.free_tickets_override = tickets
        deal.save(update_fields=["free_tickets_override"])
    ticket_row = services.sync_free_tickets(deal)
    if ticket_row is not None:
        counts = {}
        if friday and data.get("friday"):
            counts[friday.pk] = data["friday"]
        if saturday and data.get("saturday"):
            counts[saturday.pk] = counts.get(saturday.pk, 0) + data["saturday"]
        if counts and sum(counts.values()) <= ticket_row.count:
            services.set_type_counts(ticket_row, counts)


def _take_over(deal, data, *, lines_too):
    """De gegevens uit de Excel bij een bestaande deal en relatie. Een deal
    met een factuur houdt zijn stand: die volgt WeFact."""
    relation = deal.relation
    changed = []
    for field_name, value in (("contact_person", data.get("person")), ("email", data.get("email"))):
        if value and getattr(relation, field_name) != value:
            setattr(relation, field_name, value)
            changed.append(field_name)
    if changed:
        relation.save(update_fields=changed)
    # De stand gaat alleen vooruit: een deal die met de hand op Betaald staat,
    # gaat niet terug naar Toegezegd omdat de Excel dat zegt.
    wanted = data.get("status")
    if (
        not deal.lines_locked
        and wanted in Deal.Status.values
        and duplicates.STATUS_RANK.get(wanted, 0) > duplicates.STATUS_RANK.get(deal.status, 0)
    ):
        deal.status = wanted
    deal.agreed_on = _agreed_on(data) or deal.agreed_on
    deal.logo_received = deal.logo_received or bool(data.get("logo"))
    if lines_too:
        # Nieuwe pakketten: de vrijkaarten volgen die, tenzij de Excel een
        # totaal noemt (``_set_tickets``).
        deal.free_tickets_override = None
    deal.note = duplicates._combine(deal.note, data.get("note"), 5000)
    deal.save()


def _fold(rows, choices):
    """Regels die met een eerdere regel samengaan: hun pakketten en notitie
    gaan naar die eerdere regel."""
    by_line = {row.line: row for row in rows}
    for row in rows:
        if row.state == "dubbel in bestand" and choices.get(row.line) == "bij-regel":
            first = by_line.get(row.earlier)
            if first is None:
                continue
            have = set(_excel_lines(first))
            packages, items = list(first.packages), list(first.data["packages"])
            for package, item in zip(row.packages, row.data["packages"], strict=True):
                amount = package["amount"]
                if package["package"] is not None and amount is None:
                    amount = package["package"].price
                identity = _line_identity(package["package"], package["name"], amount)
                if identity in have:
                    continue
                have.add(identity)
                packages.append(package)
                items.append(item)
            first.packages = packages
            tickets = first.data.get("tickets")
            extra = row.data.get("tickets")
            if _is_count(tickets) and _is_count(extra):
                tickets = tickets + extra
            first.data = {
                **first.data,
                "packages": items,
                "tickets": tickets,
                "note": duplicates._combine(first.data.get("note"), row.data.get("note"), 1000),
            }


def _is_count(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _line_of(row, fallback):
    line = row.get("line")
    return line if isinstance(line, int) and not isinstance(line, bool) else fallback


def save(rows, *, edition, actor, choices=None, room=None):
    """Slaat de regels op volgens de keuzes. ``choices``: {regelnummer: keuze};
    een keuze die bij een regel niet kan (of ontbreekt) wordt het voorzichtige
    standaardantwoord. Geeft ``{"added": n, "updated": n}`` terug."""
    choices = choices or {}
    parsed = judge(
        [Row(line=_line_of(row, index), data=row) for index, row in enumerate(rows, start=1)], edition
    )
    chosen = {}
    for row in parsed:
        wanted = choices.get(row.line)
        chosen[row.line] = wanted if wanted in row.choices else row.default
    for row in parsed:
        # Samenvoegen met een regel die zelf niets inleest, zou de pakketten
        # stil laten verdwijnen: dan wordt het overslaan.
        if chosen[row.line] == "bij-regel" and chosen.get(row.earlier) not in TAKES_LINES:
            chosen[row.line] = "overslaan"
    _fold(parsed, chosen)
    creating = sum(1 for row in parsed if chosen[row.line] in ("nieuw", "andere", "koppel"))
    if room is not None and creating > room:
        raise ImportProblem("Zoveel deals passen er niet meer bij in deze editie.")
    days = services.show_days(edition)
    kinds = services.ticket_types(edition)
    # De Excel kent vrijkaarten voor vrijdag en zaterdag; hier gaan ze per
    # ticketsoort, dus de soort die bij die dag hoort.
    friday, saturday = (
        services.type_for_day(day, kinds) if day else None
        for day in (_weekday_day(days, 4), _weekday_day(days, 5))
    )
    # Eén keer alle relaties op naam, niet per regel opnieuw.
    index = services.relation_index()
    try:
        result = _store(parsed, chosen, edition=edition, actor=actor, index=index, days=(friday, saturday))
    except (Deal.DoesNotExist, IntegrityError) as error:
        raise ImportProblem(
            "Intussen is er bij de deals iets veranderd. Lees het bestand opnieuw in."
        ) from error
    return result


def _store(parsed, chosen, *, edition, actor, index, days):
    friday, saturday = days
    added = updated = skipped = 0
    with domain_transaction():
        for row in parsed:
            choice = chosen[row.line]
            data = row.data
            if choice == "bij-regel":
                continue
            if choice == "overslaan":
                skipped += 1
                continue
            if choice == "behouden":
                if row.deal is not None and data.get("note"):
                    deal = Deal.objects.select_for_update().get(pk=row.deal.pk)
                    combined = duplicates._combine(deal.note, data["note"], 5000)
                    if combined != deal.note:
                        deal.note = combined
                        deal.save(update_fields=["note", "updated_at"])
                        updated += 1
                        continue
                skipped += 1
                continue
            if choice in ("samenvoegen", "vervangen", "overnemen"):
                deal = Deal.objects.select_for_update().select_related("relation").get(pk=row.deal.pk)
                if choice in TOUCHES_LINES and deal.lines_locked:
                    skipped += 1
                    continue
                if choice == "samenvoegen":
                    _add_lines(deal, row, skip=_deal_lines(deal))
                    deal.note = duplicates._combine(deal.note, data.get("note"), 5000)
                    deal.save()
                    services.sync_free_tickets(deal)
                else:
                    from_lines = None
                    if choice == "vervangen":
                        # Verkochte tickets staan niet in de Excel: die blijven.
                        deal.lines.exclude(kind=DealLine.Kind.TICKETS).delete()
                        from_lines = _add_lines(deal, row)
                    _take_over(deal, data, lines_too=choice == "vervangen")
                    if from_lines is None:
                        from_lines = services.ticket_counts(deal)["tickets_from_lines"]
                    _set_tickets(deal, data, from_lines, friday, saturday)
                updated += 1
                continue
            # Een nieuwe deal: bij de bestaande relatie, of een nieuwe relatie.
            relation = None
            if choice == "koppel" and row.relation is not None:
                relation = Relation.objects.filter(pk=row.relation.pk).first()
            elif choice == "nieuw":
                relation = services.find_relation(data["name"], index)
            if relation is not None and Deal.objects.filter(edition=edition, relation=relation).exists():
                # Een eerdere regel van dit bestand gaf deze relatie al een deal.
                skipped += 1
                continue
            if relation is None:
                relation = Relation.objects.create(
                    name=data["name"], contact_person=data["person"], email=data["email"]
                )
                index.setdefault(services.name_key(relation.name), relation)
            deal = Deal.objects.create(
                edition=edition,
                relation=relation,
                status=data["status"] if data["status"] in Deal.Status.values else Deal.Status.AGREED,
                agreed_on=_agreed_on(data),
                logo_received=bool(data["logo"]),
                note=str(data["note"])[:5000],
                created_by=actor,
            )
            _set_tickets(deal, data, _add_lines(deal, row), friday, saturday)
            added += 1
        if added or updated:
            record_event(
                "sponsoring.deals_imported",
                actor=actor,
                target=edition,
                details={"count": added, "updated": updated},
            )
    return {"added": added, "updated": updated, "skipped": skipped}
