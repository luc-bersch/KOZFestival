"""Contacten in één keer inlezen uit een Excel- of CSV-bestand.

De organisatie houdt haar leveranciers nu in een spreadsheet bij. Die lijst
gaat in twee stappen de app in: eerst uploaden en per regel zien wat ermee
gebeurt, daarna pas bevestigen. Tot de bevestiging wordt er niets opgeslagen.

Een regel gaat door dezelfde controle als het formulier voor één contact
(``ContactForm``). Wie al in de lijst staat (zelfde naam, hoofdletters maken
niet uit) wordt overgeslagen, zodat hetzelfde bestand twee keer inlezen geen
dubbelen geeft. Een regel met een fout wordt ook overgeslagen en met de reden
getoond; de rest gaat gewoon door.

Het bestand komt van buiten en wordt dus gewantrouwd: begrensd in grootte en
aantal regels, en een Excel-bestand (een zip) wordt niet uitgepakt als het
uitgepakt onredelijk groot is.
"""

import csv
import io
import zipfile
from dataclasses import dataclass, field

from django.core import signing
from django.db import transaction

from uren.audit import record_event

from .forms import ContactForm
from .models import Contact

MAX_BYTES = 512 * 1024
MAX_UNPACKED_BYTES = 20 * 1024 * 1024
MAX_ROWS = 500
MAX_CELL = 5000
PAYLOAD_SALT = "festival.contact_import"
PAYLOAD_MAX_AGE = 60 * 60  # een uur om te bevestigen

# Kolomkoppen die we herkennen, in kleine letters. De eerste staat in het
# voorbeeldbestand; de rest is wat mensen in hun eigen lijst hebben staan.
COLUMNS = {
    "name": ("naam of bedrijf", "naam", "bedrijf", "bedrijfsnaam", "organisatie", "leverancier"),
    "kind": ("soort", "type", "categorie"),
    "label": ("label", "etiket", "trefwoord"),
    "role": ("waarvoor", "wat", "levert", "product", "dienst", "omschrijving"),
    "person": ("contactpersoon", "contact", "persoon"),
    "phone": ("telefoon", "telefoonnummer", "tel", "mobiel", "nummer"),
    "email": ("e-mail", "email", "mail", "e-mailadres", "emailadres"),
    "website": ("website", "site", "url", "web"),
    "on_day": ("op de dag", "nodig op de festivaldag", "festivaldag", "noodnummer"),
    "note": ("notitie", "opmerking", "opmerkingen", "toelichting", "notities"),
}
HEADERS = {label: key for key, labels in COLUMNS.items() for label in labels}

KINDS = {}
for _value, _label in Contact.Kind.choices:
    KINDS[_value] = _value
    KINDS[_label.lower()] = _value
KINDS.update(
    {
        "leveranciers": "leverancier",
        "sponsors": "sponsor",
        "gemeente": "overheid",
        "hulpdiensten": "overheid",
        "artiest": "artiest",
        "artiesten": "artiest",
        "boeker": "artiest",
        "pers": "pers",
        "media": "pers",
    }
)
YES = {"ja", "j", "x", "1", "true", "waar", "yes", "y"}
NO = {"", "nee", "n", "0", "false", "onwaar", "no", "-"}

EXAMPLE_CSV = (
    "naam of bedrijf;soort;waarvoor;contactpersoon;telefoon;e-mail;website;op de dag;notitie\r\n"
    "Tentenbouw Voorbeeld;leverancier;Tent en vloer;Jan Jansen;06 12 34 56 78;jan@example.org;"
    "https://example.org;nee;Bouwt donderdag op\r\n"
    "EHBO-post;gemeente en hulpdiensten;Eerste hulp op het terrein;;06 87 65 43 21;;;ja;\r\n"
)


class ImportProblem(Exception):
    """Het bestand als geheel is niet te lezen; de tekst is voor de gebruiker."""


@dataclass
class Row:
    line: int
    data: dict
    state: str = "nieuw"  # nieuw | bestaat | fout
    errors: list = field(default_factory=list)

    @property
    def name(self):
        return self.data.get("name", "")


@dataclass
class Parsed:
    rows: list

    def _count(self, state):
        return sum(1 for row in self.rows if row.state == state)

    @property
    def new(self):
        return self._count("nieuw")

    @property
    def existing(self):
        return self._count("bestaat")

    @property
    def failed(self):
        return self._count("fout")

    def payload_for(self, user):
        """De goedgekeurde regels, ondertekend, om bij het bevestigen terug te
        krijgen. De handtekening voorkomt dat er onderweg aan gesleuteld wordt;
        bij het opslaan gaat elke regel toch opnieuw door de controle. Geldig
        voor dit account alleen."""
        rows = [row.data for row in self.rows if row.state == "nieuw"]
        return signing.dumps(rows, salt=_salt(user), compress=True)


# --- Het bestand lezen -------------------------------------------------------


def _decode(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _csv_rows(data):
    text = _decode(data)
    first = text.split("\n", 1)[0]
    delimiter = max(";,\t", key=first.count)
    try:
        yield from csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    except csv.Error as error:
        raise ImportProblem("Dit CSV-bestand is niet te lezen.") from error


def _xlsx_rows(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            unpacked = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile as error:
        raise ImportProblem("Dit is geen geldig Excel-bestand.") from error
    if unpacked > MAX_UNPACKED_BYTES:
        raise ImportProblem("Dit Excel-bestand is te groot om in te lezen.")

    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as error:  # noqa: BLE001 — openpyxl kent geen eigen foutklasse
        raise ImportProblem("Dit Excel-bestand is niet te lezen.") from error
    try:
        sheet = book.worksheets[0] if book.worksheets else None
        if sheet is None:
            return
        # Hoogstens het aantal regels en kolommen dat we ooit gebruiken: een
        # werkblad dat zegt een miljoen regels te hebben, lezen we niet uit.
        rows = sheet.iter_rows(max_row=MAX_ROWS + 50, max_col=40, values_only=True)
        while True:
            # Een beschadigd of kwaadaardig werkblad loopt pas stuk tijdens het
            # lezen; ook dat is voor de gebruiker "niet te lezen".
            try:
                row = next(rows)
            except StopIteration:
                return
            except Exception as error:  # noqa: BLE001
                raise ImportProblem("Dit Excel-bestand is niet te lezen.") from error
            yield row
    finally:
        book.close()


def _text(value, key=""):
    """Een celwaarde als nette tekst."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "ja" if value else "nee"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = " ".join(str(value).split()) if key != "note" else str(value).strip()
    # Excel bewaart een telefoonnummer als getal en gooit de voorloopnul weg.
    if key == "phone" and isinstance(value, int) and len(text) == 9:
        text = "0" + text
    return text[:MAX_CELL]


def _table(data, filename):
    name = (filename or "").lower()
    is_xlsx = data.startswith(b"PK\x03\x04")
    if name.endswith(".xls") and not is_xlsx:
        raise ImportProblem(
            "Het oude Excel-formaat (.xls) kan niet worden ingelezen. Sla het bestand op als .xlsx of .csv."
        )
    return _xlsx_rows(data) if is_xlsx else _csv_rows(data)


def read(data, filename=""):
    """Leest het bestand en beoordeelt elke regel. Slaat niets op."""
    if not data:
        raise ImportProblem("Het bestand is leeg.")
    if len(data) > MAX_BYTES:
        raise ImportProblem("Het bestand is groter dan 500 kB. Splits het in delen.")

    lines = iter(enumerate(_table(data, filename), start=1))
    columns = None
    for _number, cells in lines:
        labels = [_text(cell).lower().rstrip(":") for cell in cells]
        if any(labels):
            columns = {
                index: HEADERS[label] for index, label in enumerate(labels) if label in HEADERS
            }
            break
    if columns is None:
        raise ImportProblem("Het bestand is leeg.")
    if "name" not in columns.values():
        raise ImportProblem(
            "De eerste regel moet de kolomkoppen bevatten, met in elk geval een kolom 'naam' of 'bedrijf'."
        )

    raw_rows = []
    for number, cells in lines:
        values = {}
        for index, key in columns.items():
            # Bij een dubbele kolomkop telt de eerste die gevuld is.
            if index < len(cells) and not values.get(key):
                values[key] = _text(cells[index], key)
        if not any(values.values()):
            continue
        if len(raw_rows) >= MAX_ROWS:
            raise ImportProblem(f"Meer dan {MAX_ROWS} regels. Splits het bestand in delen.")
        raw_rows.append((number, values))
    if not raw_rows:
        raise ImportProblem("Er staan geen contacten onder de kolomkoppen.")
    return judge(raw_rows)


# --- Beoordelen en opslaan ---------------------------------------------------


def _form(values):
    """De regel door het gewone contactformulier, met soort en vinkje vertaald.
    Geeft het formulier en de fouten die bij het vertalen al opvielen."""
    errors = []
    data = {key: values.get(key, "") for key in COLUMNS}
    kind = data["kind"].lower()
    if not kind:
        data["kind"] = Contact.Kind.SUPPLIER
    elif kind in KINDS:
        data["kind"] = KINDS[kind]
    else:
        errors.append(f"Onbekende soort '{data['kind']}'.")
        data["kind"] = Contact.Kind.OTHER
    flag = data["on_day"].lower()
    if flag in YES:
        data["on_day"] = "on"
    elif flag in NO:
        data["on_day"] = ""
    else:
        errors.append(f"Bij 'op de dag' staat '{data['on_day']}'; vul ja of nee in.")
        data["on_day"] = ""
    return ContactForm(data), errors


def _key(name):
    return " ".join(name.split()).casefold()


def judge(raw_rows):
    known = {_key(name) for name in Contact.objects.values_list("name", flat=True)}
    seen = set()
    rows = []
    for number, values in raw_rows:
        row = Row(line=number, data=values)
        form, errors = _form(values)
        if not form.is_valid():
            for name, messages in form.errors.items():
                label = form.fields[name].label if name in form.fields else ""
                errors.extend(f"{label.capitalize()}: {message}" if label else message for message in messages)
        key = _key(values.get("name", ""))
        if errors:
            row.state, row.errors = "fout", errors
        elif key in known:
            row.state = "bestaat"
        elif key in seen:
            row.state, row.errors = "bestaat", ["Staat twee keer in het bestand."]
        else:
            seen.add(key)
        rows.append(row)
    return Parsed(rows=rows)


def _salt(user):
    return f"{PAYLOAD_SALT}.{user.pk}"


def load_payload(payload, user):
    """De regels uit de eerste stap, of ``None`` als ze verlopen of niet van ons zijn."""
    try:
        rows = signing.loads(payload, salt=_salt(user), max_age=PAYLOAD_MAX_AGE)
    except signing.BadSignature:
        return None
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        return None
    return [row for row in rows if isinstance(row, dict)]


def save(rows, *, actor, room):
    """Slaat de regels op die (nog steeds) nieuw en geldig zijn, hoogstens
    ``room`` stuks. Geeft het aantal toegevoegde contacten terug."""
    parsed = judge(list(enumerate(rows, start=1)))
    contacts = []
    for row in parsed.rows:
        if row.state != "nieuw" or len(contacts) >= room:
            continue
        form, _ = _form(row.data)
        if not form.is_valid():
            continue
        contact = form.save(commit=False)
        contact.created_by = actor
        contacts.append(contact)
    if contacts:
        with transaction.atomic():
            Contact.objects.bulk_create(contacts)
            # Alleen het aantal: het auditlog is niet te wissen.
            record_event("festival.contacts_imported", actor=actor, details={"count": len(contacts)})
    return len(contacts)
