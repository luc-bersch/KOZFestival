"""De menukaart per kraam of bar (``MenuItem``, bij een punt op de kaart).

De organisatie vult hem met de hand of laat een bestand uitlezen: een pdf of
foto van de kaart, of een lijst uit Excel. Het uitlezen doet de AI-dienst
(``festival/ai.py``) en geeft een voorstel dat iemand bevestigt; het bestand
zelf wordt niet bewaard.
"""

import io
import zipfile

from django.core.exceptions import ValidationError

from festival import files as festival_files

MAX_ITEMS_PER_POI = 80
MAX_SHEET_BYTES = 2 * 1024 * 1024
MAX_UNPACKED_BYTES = 20 * 1024 * 1024
MAX_SHEETS = 5
MAX_ROWS = 400
MAX_COLUMNS = 12
MAX_CELL = 200
# Gelijk aan festival/ai.py: daarboven weigert de uitlezer toch.
MAX_CHARS = 20_000
ACCEPT = "application/pdf,image/jpeg,image/png,image/webp,.xlsx,.csv"
NOT_READABLE = "Dit bestand is niet te lezen. Gebruik een pdf, een foto, of een lijst uit Excel (.xlsx of .csv)."


def _cell(value):
    return " ".join(str(value).split())[:MAX_CELL] if value is not None else ""


def _lines(rows):
    lines = []
    for row in rows:
        cells = [cell for cell in (_cell(value) for value in row) if cell]
        if cells:
            lines.append(" | ".join(cells))
    return lines


def _xlsx_text(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            unpacked = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile as error:
        raise ValidationError(NOT_READABLE) from error
    if unpacked > MAX_UNPACKED_BYTES:
        raise ValidationError("Dit Excel-bestand is te groot om in te lezen.")

    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as error:  # noqa: BLE001 — openpyxl kent geen eigen foutklasse
        raise ValidationError(NOT_READABLE) from error
    try:
        lines = []
        for sheet in book.worksheets[:MAX_SHEETS]:
            # Een werkblad dat zegt een miljoen regels te hebben, lezen we niet uit.
            rows = sheet.iter_rows(max_row=MAX_ROWS, max_col=MAX_COLUMNS, values_only=True)
            found = _lines(rows)
            if found:
                lines += [f"# {_cell(sheet.title)}", *found]
        return "\n".join(lines)
    except Exception as error:  # noqa: BLE001 — een beschadigd blad loopt pas bij het lezen stuk
        raise ValidationError(NOT_READABLE) from error
    finally:
        book.close()


def _csv_text(data):
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValidationError(NOT_READABLE)
    return "\n".join(_lines(line.replace(";", " | ").split("\t") for line in text.splitlines()[:MAX_ROWS]))


def read_file(upload):
    """Geeft (bestanden, tekst) voor ``ai.read_menu``: een pdf of foto gaat als
    bestand mee, een spreadsheet als platte tekst. Een ``ValidationError`` met
    een zin voor de gebruiker als het bestand niet bruikbaar is."""
    name = (upload.name or "").lower()
    head = upload.read(4)
    upload.seek(0)
    sheet = head == b"PK\x03\x04" or name.endswith((".csv", ".txt"))
    if not sheet:
        kind, data, _thumbnail = festival_files.read_upload(upload)
        return [(kind, data)], ""
    if upload.size > MAX_SHEET_BYTES:
        raise ValidationError("Deze lijst is te groot (maximaal 2 MB).")
    data = upload.read()
    text = _xlsx_text(data) if head == b"PK\x03\x04" else _csv_text(data)
    if not text.strip():
        raise ValidationError("Er staat niets in dit bestand.")
    if len(text) > MAX_CHARS:
        raise ValidationError("De lijst is te lang om in één keer te lezen. Splits hem per kraam.")
    return [], text
