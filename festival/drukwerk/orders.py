"""De bestellijst voor drukwerk: inlezen uit Excel, uitzetten naar de
bestellijst van TVE, en welke bestanden een regel oplevert.

De Excel van de organisatie heeft de kolommen Name, Subitems, Bestandsnaam,
Deadline, Status KOZ, Controle KOZ, Opmerking, Formaat, Aantal, Materiaal en
Bestelling. Inlezen voegt alleen toe: een regel waarvan de naam er al staat,
blijft zoals hij is, zodat hetzelfde bestand twee keer inlezen niets kapot
maakt.
"""

import datetime
import io
import re

from django.db import transaction
from django.utils import timezone

from ..contact_import import MAX_BYTES, ImportProblem, _table, _text
from . import naming

MAX_ROWS = 500

COLUMNS = {
    "name": ("name", "naam", "omschrijving", "wat"),
    "group": ("subitems", "subitem", "onderdeel", "groep"),
    "filename": ("bestandsnaam", "bestand", "filename"),
    "deadline": ("deadline", "uiterlijk", "leverdatum"),
    "status": ("status koz", "status"),
    "checked": ("controle koz", "controle"),
    "note": ("opmerking", "opmerkingen", "toelichting", "notitie"),
    "size": ("formaat (mm) (breedte x hoogte)", "formaat (mm)", "formaat", "afmeting", "maat"),
    "quantity": ("aantal", "stuks"),
    "material": ("materiaal",),
    "order": ("bestelling", "besteld", "ordernummer"),
}
HEADERS = {label: key for key, labels in COLUMNS.items() for label in labels}

STATUSES = {
    "kan niet starten": "niet_starten",
    "kan starten": "kan_starten",
    "gereed": "gereed",
    "klaar": "gereed",
    "besteld": "besteld",
}


def files_for(item):
    """[(bestandsnaam, nummer of None), ...] voor deze regel. Een genummerde
    reeks levert één bestand per nummer, elk met een eigen naam."""
    from .render import number_range

    if item.template != "nummers":
        return [(item.effective_filename, None)]
    numbers = number_range(item.content) or [1]
    result = []
    for number in numbers:
        if item.filename:
            stem = item.filename[:-4] if item.filename.endswith(".pdf") else item.filename
            name = f"{stem}_{number:02d}.pdf"
        else:
            name = naming.make_filename(
                item.name, item.width, item.height, item.material, item.quantity, suffix=f"{number:02d}"
            )
        result.append((name, number))
    return result


def order_scale(items):
    """1.0 of 0.1. TVE wil alles van één bestelling op dezelfde schaal, en een
    pdf boven 5 meter op 10%. Is één regel groter, dan gaat dus alles op 10%."""
    return 0.1 if too_big(items) else 1.0


def too_big(items):
    """De regels die de hele bestelling naar 10% duwen."""
    return [
        item
        for item in items
        if max(item.width or 0, item.height or 0) > naming.MAX_FULL_SIZE_MM
    ]


# --- Een ontwerp voorstellen -------------------------------------------------


def suggest(name, note=""):
    """(template, pictogram, grote tekst, inhoud) die bij deze naam past, of
    lege waarden. Alleen een voorstel: de organisatie kan alles aanpassen."""
    text = f" {(name or '').lower()} "
    plain = re.sub(r"\s+", " ", text)
    if "timetable" in plain or "timatable" in plain or "time table" in plain:
        return "timetable", "", "Timetable", ""
    if "muntlijst" in plain or "munten" in plain and "automaat" not in plain:
        return "munten", "", "Munten", ""
    if "roken" in plain:
        return "pictogram", "niet_roken", "Verboden te roken", ""
    if "nooduitgang" in plain and ("vrij" in plain):
        return "pictogram", "", "Nooduitgang vrijhouden", ""
    if "nooduitgang" in plain:
        icon = "uitgang_links" if " links" in plain or " l " in plain else "uitgang_rechts"
        return "pictogram", icon, "Nooduitgang", ""
    if " uitgang" in plain:
        return "pictogram", "uitgang_rechts", "Uitgang", ""
    if "fiets" in plain:
        match = re.search(r"(\d{1,3})\s*(?:t/m|tot|-)\s*(\d{1,3})", note or "")
        return "nummers", "fiets", "", f"{match.group(1)}-{match.group(2)}" if match else ""
    if "dj booth" in plain or "dj-booth" in plain:
        return "patroon", "", "", ""
    for word, title in (("dranklijst", "Dranklijst"), ("huisregels", "Huisregels"),
                        ("recycle", "Recycle systeem"), ("merchandise", "Merchandise")):
        if word in plain:
            return "bord", "", title, ""
    return "", "", "", ""


# --- Inlezen -----------------------------------------------------------------


def _date(value):
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    text = _text(value)
    for pattern in ("%d-%m-%Y", "%d-%m-%y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return None


def _quantity(value):
    """(aantal, aantal in woorden). ``3`` is 3; ``"1 per stuk (35 stuks)"``
    blijft als tekst staan, met 1 als aantal per bestand."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value), ""
    text = _text(value)
    if text.isdigit():
        return int(text), ""
    match = re.match(r"\s*(\d{1,5})\b", text)
    return (int(match.group(1)) if match else None), text


def read_rows(data, filename=""):
    """De regels uit het bestand als lijst van dicts. Slaat niets op."""
    if not data:
        raise ImportProblem("Het bestand is leeg.")
    if len(data) > MAX_BYTES:
        raise ImportProblem("Het bestand is groter dan 500 kB.")
    lines = iter(_table(data, filename))
    columns = None
    for cells in lines:
        labels = [_text(cell).lower().rstrip(":") for cell in cells]
        if any(labels):
            columns = {i: HEADERS[label] for i, label in enumerate(labels) if label in HEADERS}
            break
    if not columns or "name" not in columns.values():
        raise ImportProblem("De eerste regel moet de kolomkoppen bevatten, met in elk geval een kolom 'Name' of 'Naam'.")
    rows = []
    for cells in lines:
        raw = {key: cells[i] for i, key in columns.items() if i < len(cells)}
        name = _text(raw.get("name"))[:120]
        if not name:
            continue
        if len(rows) >= MAX_ROWS:
            raise ImportProblem(f"Meer dan {MAX_ROWS} regels.")
        width, height = naming.parse_size(_text(raw.get("size")))
        quantity, quantity_note = _quantity(raw.get("quantity"))
        material_text = _text(raw.get("material"))
        material = naming.parse_material(material_text)
        rows.append(
            {
                "name": name,
                "group": _text(raw.get("group"))[:60],
                "filename": _text(raw.get("filename"))[:160],
                "deadline": _date(raw.get("deadline")),
                "status": STATUSES.get(_text(raw.get("status")).lower(), "niet_starten"),
                "checked": _text(raw.get("checked"))[:120],
                "note": _text(raw.get("note"), "note")[:5000],
                "width": width,
                "height": height,
                "size_note": "" if width else _text(raw.get("size"))[:60],
                "quantity": quantity,
                "quantity_note": quantity_note[:60],
                "material": material,
                "material_other": "" if material else material_text[:40],
                "order": _text(raw.get("order"))[:120],
            }
        )
    if not rows:
        raise ImportProblem("Er staan geen regels onder de kolomkoppen.")
    return rows


def import_rows(edition, rows, actor):
    """Voegt de regels toe die er nog niet zijn. Geeft (toegevoegd, al aanwezig)."""
    from ..models import PrintItem

    known = {
        name.casefold()
        for name in PrintItem.objects.filter(edition=edition).values_list("name", flat=True)
    }
    days = list(edition.days.all())
    added, skipped = [], 0
    for position, row in enumerate(rows, start=1):
        if row["name"].casefold() in known:
            skipped += 1
            continue
        known.add(row["name"].casefold())
        template, icon, title, content = suggest(row["name"], row["note"])
        day = None
        if template == "timetable":
            # De dag uit de naam: "Timetable Zaterdag" hoort bij de dag Zaterdag.
            day = next((d for d in days if d.name.casefold() in row["name"].casefold()), None)
        added.append(
            PrintItem(
                edition=edition,
                position=position,
                created_by=actor,
                template=template,
                icon=icon,
                title=title,
                content=content,
                event_day=day,
                **row,
            )
        )
    with transaction.atomic():
        PrintItem.objects.bulk_create(added)
    return len(added), skipped


# --- De bestellijst voor TVE -------------------------------------------------

ORDER_HEADER = (
    "Bestandsnaam", "Area", "Materiaal", "Breedte (mm)", "Hoogte (mm)", "Aantal",
    "Uiterlijke leverdatum", "Naam", "Onderdeel", "Status", "Let op",
)


def order_workbook(items):
    """Een Excel met de kolommen die TVE in hun bestellijst wil, één regel per
    bestand. Regels zonder materiaal van TVE (zoals stickers) staan er niet in:
    die verwerkt hun systeem niet."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "Bestellijst TVE"
    sheet.append(ORDER_HEADER)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for item in items:
        if item.material not in naming.MATERIALS:
            continue
        for filename, _number in files_for(item):
            warnings = naming.problems(filename, item.width, item.height, item.material, item.quantity)
            sheet.append(
                [
                    filename, item.area, item.material, item.width, item.height, item.quantity,
                    item.deadline, item.name, item.group, item.get_status_display(), " ".join(warnings),
                ]
            )
    for column, width in zip("ABCDEFGHIJK", (58, 12, 14, 13, 13, 8, 20, 32, 16, 16, 50), strict=True):
        sheet.column_dimensions[column].width = width
    for row in sheet.iter_rows(min_row=2, min_col=7, max_col=7):
        for cell in row:
            cell.number_format = "DD-MM-YYYY"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def stamp():
    return timezone.localtime().strftime("%Y%m%d")
