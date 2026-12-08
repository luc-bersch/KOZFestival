"""De sponsoradministratie uit Excel inlezen (tabblad Sponsoroverzicht).

Tot 2027 stond de administratie in een Excel-bestand met één regel per
sponsor: bedrijf, contactpersoon, hoogstens drie pakketten ("01 - Brons"),
vrijkaarten per dag en vinkjes voor logo, factuur en betaling. Dat bestand
gaat in twee stappen de app in, net als de contacten: eerst uploaden en per
regel zien wat ermee gebeurt, daarna pas bevestigen.

Een regel wordt een relatie (als die er nog niet is, zonder debiteurnummer) en
een deal met de pakketten als regels. Wie in deze editie al een deal heeft,
wordt overgeslagen: hetzelfde bestand twee keer inlezen geeft geen dubbelen.
Er wordt bij het inlezen nooit een factuur gemaakt.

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
from django.db import transaction

from festival.contact_import import MAX_BYTES, ImportProblem, _xlsx_rows
from uren.audit import record_event

from . import services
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


@dataclass
class Row:
    line: int
    data: dict
    state: str = "nieuw"
    reason: str = ""
    packages: list = field(default_factory=list)


@dataclass
class Parsed:
    rows: list

    @property
    def fresh(self):
        return [row for row in self.rows if row.state == "nieuw"]

    @property
    def skipped(self):
        return [row for row in self.rows if row.state != "nieuw"]

    def payload_for(self, user):
        return signing.dumps([row.data for row in self.fresh], salt=_salt(user), compress=True)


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


def judge(rows, edition):
    """Zet bij elke regel of hij nieuw is, en welke pakketten erbij horen."""
    # Vergeleken zonder leestekens en rechtsvorm: een sponsor die intussen aan
    # WeFact is gekoppeld en daar "Bakkerij Jansen B.V." heet, is dezelfde.
    known = {
        _name_key(name)
        for name in Deal.objects.filter(edition=edition).values_list("relation__name", flat=True)
    }
    packages = {package.number: package for package in Package.objects.filter(edition=edition)}
    seen = set()
    for row in rows:
        key = _name_key(row.data["name"])
        if key in known:
            row.state, row.reason = "overgeslagen", "heeft al een deal in deze editie"
        elif key in seen:
            row.state, row.reason = "overgeslagen", "staat twee keer in het bestand"
        seen.add(key)
        row.packages = [
            {**item, "package": _same_package(packages.get(item["number"]), item), "amount": _money(item["price"])}
            for item in row.data["packages"]
        ]
    return rows


def _name_key(name):
    return services._key(str(name)) or str(name).strip().lower()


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


def _relation_for(name):
    """De bestaande relatie met deze naam. Bij meer dan één: die uit WeFact,
    en anders de oudste."""
    return services.find_relation(name)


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


def save(rows, *, edition, actor):
    """Slaat de regels op die nog steeds nieuw zijn. Geeft het aantal deals terug."""
    parsed = judge([Row(line=index, data=row) for index, row in enumerate(rows, start=1)], edition)
    days = services.show_days(edition)
    kinds = services.ticket_types(edition)
    # De Excel kent vrijkaarten voor vrijdag en zaterdag; hier gaan ze per
    # ticketsoort, dus de soort die bij die dag hoort.
    friday, saturday = (
        services.type_for_day(day, kinds) if day else None
        for day in (_weekday_day(days, 4), _weekday_day(days, 5))
    )
    added = 0
    with transaction.atomic():
        for row in parsed:
            if row.state != "nieuw":
                continue
            data = row.data
            relation = _relation_for(data["name"])
            if relation is None:
                relation = Relation.objects.create(
                    name=data["name"], contact_person=data["person"], email=data["email"]
                )
            agreed_on = None
            if data["date"]:
                try:
                    agreed_on = date.fromisoformat(data["date"])
                except ValueError:
                    agreed_on = None
            deal = Deal.objects.create(
                edition=edition,
                relation=relation,
                status=data["status"] if data["status"] in Deal.Status.values else Deal.Status.AGREED,
                agreed_on=agreed_on,
                logo_received=bool(data["logo"]),
                note=str(data["note"])[:5000],
                created_by=actor,
            )
            from_lines = 0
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
                line.save()
                from_lines += line.free_tickets
            tickets = data.get("tickets")
            if isinstance(tickets, int) and not isinstance(tickets, bool) and 0 <= tickets <= 2000 and tickets != from_lines:
                deal.free_tickets_override = tickets
                deal.save(update_fields=["free_tickets_override"])
            ticket_row = services.sync_free_tickets(deal)
            if ticket_row is not None:
                counts = {}
                if friday and data["friday"]:
                    counts[friday.pk] = data["friday"]
                if saturday and data["saturday"]:
                    counts[saturday.pk] = counts.get(saturday.pk, 0) + data["saturday"]
                if counts and sum(counts.values()) <= ticket_row.count:
                    services.set_type_counts(ticket_row, counts)
            added += 1
        if added:
            record_event(
                "sponsoring.deals_imported", actor=actor, target=edition, details={"count": added}
            )
    return added
