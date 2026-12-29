"""Drukklare pdf's in de KOZ-huisstijl, volgens de aanleverspecificaties van TVE.

Alles wat hier getekend wordt is vector, behalve de achtergrond:

- de achtergrond is het verloop van 2026, in CMYK, zonder tekst of vormen
  (``assets/achtergrond_*.jpg``, de staande, liggende of vierkante versie die
  het best past, bijgesneden tot de pagina vol is);
- de golflijnen, het kleine logo en de pictogrammen komen als vectorvorm uit
  de werkbestanden van 2026 (``assets/vormen.json``);
- tekst wordt omgezet in lettercontouren (Space Grotesk, ``assets/fonts``):
  TVE vraagt dat, dan kan er bij hen geen ander lettertype in komen.

De pagina is het brutoformaat (met afloop), de TrimBox het nettoformaat en de
BleedBox het brutoformaat; geen snijtekens. Kleuren zijn CMYK.

Een ontwerp is een functie die op een ``Sheet`` tekent. De maat is altijd het
nettoformaat in mm, met linksboven (0, 0) en y naar beneden.
"""

import contextlib
import io
import json
import math
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont
from reportlab import rl_config
from reportlab.lib.colors import CMYKColor
from reportlab.pdfgen import canvas as rl_canvas

from . import naming

ASSETS = Path(__file__).resolve().parent / "assets"
# De achtergrond (een JPEG) gaat binair de pdf in. Met ASCII85 zou reportlab
# hem in Python omzetten: twee seconden per bestand, en een derde groter.
rl_config.useA85 = 0
PT_PER_MM = 72 / 25.4

# De huisstijlkleuren zoals in de bestanden van 2026.
CMYK = {
    "creme": (0.05, 0.04, 0.17, 0.0),
    "navy": (1.0, 1.0, 0.25, 0.46),
    "golf": (1.0, 0.9, 0.35, 0.23),
    "rood": (0.0, 0.98, 0.98, 0.0),
}


def color(name):
    return CMYKColor(*CMYK[name])


# --- Bouwstenen --------------------------------------------------------------


@cache
def shapes():
    with open(ASSETS / "vormen.json", encoding="utf-8") as handle:
        return json.load(handle)


@cache
def font(weight):
    return TTFont(ASSETS / "fonts" / f"SpaceGrotesk-{weight}.ttf")


@cache
def _font_tables(weight):
    face = font(weight)
    return face.getBestCmap(), face["hmtx"], face.getGlyphSet(), face["head"].unitsPerEm


def text_width(text, size, weight="Bold"):
    cmap, hmtx, _, upm = _font_tables(weight)
    total = 0
    for ch in text:
        name = cmap.get(ord(ch)) or cmap.get(ord("?"))
        total += hmtx[name][0] if name else upm * 0.5
    return total * size / upm


def cap_height(size, weight="Bold"):
    """De hoogte van een hoofdletter bij deze lettergrootte, in dezelfde eenheid."""
    face = font(weight)
    os2 = face["OS/2"]
    cap = getattr(os2, "sCapHeight", 0) or face["head"].unitsPerEm * 0.7
    return cap * size / face["head"].unitsPerEm


class _OutlinePen(BasePen):
    """Zet een glyph om in een reportlab-pad, via de transformatie van het blad."""

    def __init__(self, glyphset, path, place):
        super().__init__(glyphset)
        self.path, self.place = path, place

    def _moveTo(self, p):
        self.path.moveTo(*self.place(p))

    def _lineTo(self, p):
        self.path.lineTo(*self.place(p))

    def _curveToOne(self, p1, p2, p3):
        self.path.curveTo(*self.place(p1), *self.place(p2), *self.place(p3))

    def _closePath(self):
        self.path.close()


@dataclass
class Box:
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self):
        return self.x + self.w

    @property
    def bottom(self):
        return self.y + self.h


# --- Het blad ----------------------------------------------------------------


class _Canvas(rl_canvas.Canvas):
    """Een reportlab-canvas zonder het standaardlettertype in de pagina: alle
    tekst hier is contour, en een verwijzing naar Helvetica zonder ingesloten
    lettertype keurt een drukkerij af."""

    def _make_preamble(self):
        self._preamble = "1 0 0 1 0 0 cm"


class Sheet:
    """Eén pagina. Tekenen gebeurt in mm op het nettoformaat."""

    def __init__(self, width, height, bleed, scale=1.0):
        self.w, self.h, self.bleed, self.scale = float(width), float(height), float(bleed), scale
        self._buffer = io.BytesIO()
        k = PT_PER_MM * scale
        self.k = k
        page = ((self.w + 2 * self.bleed) * k, (self.h + 2 * self.bleed) * k)
        self.c = _Canvas(self._buffer, pagesize=page, pageCompression=1)
        self.c.setTitle("KOZ Festival")
        self.c.setAuthor("KOZ Festival")
        self.c.setCreator("KOZ Backstage, Vormgeving")
        bleed_pt = self.bleed * k
        self.c.setTrimBox((bleed_pt, bleed_pt, page[0] - bleed_pt, page[1] - bleed_pt))
        self.c.setBleedBox((0, 0, page[0], page[1]))
        self.c.setCropBox((0, 0, page[0], page[1]))
        # Een eenvoudige transformatie (draaien om het midden van een vlak),
        # voor de bovenste helft van een bord over een dranghek.
        self._turn = None

    # Coördinaten ---------------------------------------------------------------

    def place(self, x, y):
        if self._turn is not None:
            area = self._turn
            x = area.x + area.right - x
            y = area.y + area.bottom - y
        return ((self.bleed + x) * self.k, (self.h + self.bleed - y) * self.k)

    def turned(self, area):
        """Teken wat volgt 180 graden gedraaid binnen ``area``."""
        sheet = self

        class _Turn:
            def __enter__(self):
                sheet._turn = area

            def __exit__(self, *exc):
                sheet._turn = None

        return _Turn()

    # Vlakken -------------------------------------------------------------------

    def background(self):
        """Het verloop van 2026 over de hele pagina, met afloop."""
        full_w, full_h = self.w + 2 * self.bleed, self.h + 2 * self.bleed
        ratio = full_w / full_h
        if ratio > 1.25:
            name, size = "liggend", (2001, 1031)
        elif ratio < 0.8:
            name, size = "staand", (1418, 2001)
        else:
            name, size = "vierkant", (2000, 2001)
        # Zo groot dat de pagina vol is (cover), in het midden.
        zoom = max(full_w / size[0], full_h / size[1])
        draw_w, draw_h = size[0] * zoom, size[1] * zoom
        x = (full_w - draw_w) / 2
        y = (full_h - draw_h) / 2
        self.c.drawImage(
            str(ASSETS / f"achtergrond_{name}.jpg"),
            x * self.k,
            y * self.k,
            width=draw_w * self.k,
            height=draw_h * self.k,
        )

    def rect(self, box, fill):
        path = self.c.beginPath()
        corners = ((box.x, box.y), (box.right, box.y), (box.right, box.bottom), (box.x, box.bottom))
        path.moveTo(*self.place(*corners[0]))
        for corner in corners[1:]:
            path.lineTo(*self.place(*corner))
        path.close()
        self.c.setFillColor(color(fill))
        self.c.drawPath(path, stroke=0, fill=1)

    def shadow_box(self, box, fill, shadow, offset):
        """Een vlak met een harde schaduw rechtsonder, zoals de titels van 2026."""
        self.rect(Box(box.x + offset, box.y + offset, box.w, box.h), shadow)
        self.rect(box, fill)

    def shape(self, key, x, y, width=None, height=None, mirror=False, recolor=None):
        """Een vorm uit ``vormen.json`` op (x, y), geschaald naar de breedte
        (of de hoogte). Geeft de gebruikte maat terug."""
        data = shapes()[key]
        if width is None:
            width = data["breedte"] * height / data["hoogte"]
        factor = width / data["breedte"]
        height = data["hoogte"] * factor
        for part in data["delen"]:
            path = self.c.beginPath()
            for op in part["ops"]:
                kind, coords = op[0], op[1:]
                points = []
                for i in range(0, len(coords), 2):
                    px = coords[i] * factor
                    if mirror:
                        px = width - px
                    points.append(self.place(x + px, y + coords[i + 1] * factor))
                if kind == "M":
                    path.moveTo(*points[0])
                elif kind == "L":
                    path.lineTo(*points[0])
                elif kind == "C":
                    path.curveTo(*points[0], *points[1], *points[2])
                elif kind == "Z":
                    path.close()
            name = (recolor or {}).get(part["kleur"], part["kleur"])
            self.c.setFillColor(color(name))
            self.c.drawPath(path, stroke=0, fill=1, fillMode=1 if part["even_odd"] else 0)
        return width, height

    # Tekst ---------------------------------------------------------------------

    def text(self, text, x, baseline, size, fill="creme", weight="Bold", align="left"):
        """Tekst als lettercontouren. ``size`` is de lettergrootte in mm."""
        cmap, hmtx, glyphs, upm = _font_tables(weight)
        width = text_width(text, size, weight)
        if align == "center":
            x -= width / 2
        elif align == "right":
            x -= width
        unit = size / upm
        path = self.c.beginPath()
        cursor = x
        for ch in text:
            name = cmap.get(ord(ch)) or cmap.get(ord("?"))
            if name is None:
                cursor += size * 0.5
                continue
            origin = cursor

            def place(p, origin=origin):
                return self.place(origin + p[0] * unit, baseline - p[1] * unit)

            glyphs[name].draw(_OutlinePen(glyphs, path, place))
            cursor += hmtx[name][0] * unit
        self.c.setFillColor(color(fill))
        self.c.drawPath(path, stroke=0, fill=1, fillMode=0)
        return width

    # Huisstijl -----------------------------------------------------------------

    def unit(self):
        """De maat waar de rest zich naar richt: de korte kant."""
        return min(self.w, self.h)

    def waves(self):
        """De golflijnen rechtsonder, voor een derde in beeld, tot in de afloop."""
        data = shapes()["golven"]
        landscape = self.w / self.h > 1.25
        width = min(self.w, self.unit() * (0.55 if landscape else 1.0)) + self.bleed
        if not landscape:
            width = self.w + 2 * self.bleed
        height = data["hoogte"] * width / data["breedte"]
        self.shape("golven", self.w + self.bleed - width, self.h - height * 0.33, width=width)

    def logo(self, where="midden"):
        """Het kleine logo KOZ FESTIVAL onderaan."""
        width = self.unit() * 0.085
        data = shapes()["logo"]
        height = data["hoogte"] * width / data["breedte"]
        margin = self.unit() * 0.035
        if where == "rechts":
            x = self.w - margin - width
        else:
            x = (self.w - width) / 2
        self.shape("logo", x, self.h - margin - height, width=width)
        return height + margin

    def title_box(self, text, top, max_width, size):
        """Een titel in een navy vlak met crème schaduw, gecentreerd."""
        size = fit_size(text.upper(), max_width * 0.86, size)
        cap = cap_height(size)
        pad_x, pad_y = size * 0.42, cap * 0.62
        width = text_width(text.upper(), size) + 2 * pad_x
        box = Box((self.w - width) / 2, top, width, cap + 2 * pad_y)
        self.shadow_box(box, "navy", "creme", offset=size * 0.16)
        self.text(text.upper(), self.w / 2, box.y + pad_y + cap, size, "creme", align="center")
        return box.h + size * 0.16

    # Klaar ---------------------------------------------------------------------

    def finish(self):
        self.c.showPage()
        self.c.save()
        return self._buffer.getvalue()


def fit_size(text, max_width, size, weight="Bold"):
    """De grootste lettergrootte tot ``size`` waarbij ``text`` in de breedte past."""
    width = text_width(text, size, weight)
    return size if width <= max_width or width == 0 else size * max_width / width


def wrap(text, size, max_width, weight="Regular"):
    """Breekt tekst af op woorden zodat elke regel in de breedte past."""
    lines, current = [], ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if current and text_width(candidate, size, weight) > max_width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


# --- De ontwerpen ------------------------------------------------------------


@dataclass
class Spec:
    """Wat een ontwerp nodig heeft van een regel uit de bestellijst."""

    name: str
    title: str
    content: str
    icon: str
    width: int
    height: int
    material: str
    quantity: int | None
    scale: float = 1.0
    acts: tuple = ()  # (tijd, naam, podium) voor een timetable


def _sheet(spec):
    sheet = Sheet(spec.width, spec.height, naming.bleed_mm(spec.material) * 1.0, spec.scale)
    sheet.background()
    return sheet


def _rows(content):
    """De inhoud als blokken met regels. Een lege regel begint een nieuw blok;
    ``tekst | waarde`` is een regel met een waarde rechts."""
    blocks, block = [], []
    for raw in (content or "").splitlines():
        line = raw.strip()
        if not line:
            if block:
                blocks.append(block)
                block = []
            continue
        if "|" in line:
            label, value = line.split("|", 1)
            block.append((label.strip(), value.strip()))
        else:
            block.append((line, None))
    if block:
        blocks.append(block)
    return blocks


def design_board(spec):
    """Een bord met een titel en kaarten met regels, zoals de dranklijst van
    2026: ``Bier | 1`` wordt een regel met puntjes naar de waarde."""
    sheet = _sheet(spec)
    u = sheet.unit()
    margin = u * 0.09
    sheet.waves()
    bottom_reserved = sheet.logo("rechts" if sheet.w / sheet.h > 1.25 else "midden") + u * 0.03
    top = margin
    top += sheet.title_box(spec.title, top, sheet.w - 2 * margin, u * 0.095) + u * 0.06
    blocks = _rows(spec.content)
    if not blocks:
        return [sheet.finish()]
    area_w = sheet.w - 2 * margin
    area_h = sheet.h - top - bottom_reserved
    gap = u * 0.035
    pad = u * 0.035

    def layout(size):
        """Hoogte van alles bij deze lettergrootte, of None als iets niet past."""
        line_gap = size * 0.55
        total, plans = 0, []
        for block in blocks:
            lines = []
            for label, value in block:
                if value is None:
                    for part in wrap(label, size, area_w - 2 * pad):
                        lines.append((part, None))
                else:
                    room = area_w - 2 * pad - text_width(value, size) - size * 1.2
                    parts = wrap(label, size, room)
                    if not parts:
                        return None, None
                    for part in parts[:-1]:
                        lines.append((part, None))
                    lines.append((parts[-1], value))
            height = 2 * pad + len(lines) * size + (len(lines) - 1) * line_gap
            plans.append((lines, height))
            total += height
        total += gap * (len(blocks) - 1)
        return total, plans

    size = u * 0.05
    while size > u * 0.012:
        total, plans = layout(size)
        if total is not None and total <= area_h:
            break
        size *= 0.94
    total, plans = layout(size)
    y = top
    line_gap = size * 0.55
    for lines, height in plans:
        card = Box(margin, y, area_w, height)
        sheet.shadow_box(card, "creme", "navy", offset=u * 0.012)
        baseline = y + pad + cap_height(size, "Regular") + (size - cap_height(size, "Regular")) * 0.35
        for label, value in lines:
            sheet.text(label, margin + pad, baseline, size, "navy", "Regular")
            if value is not None:
                right = margin + area_w - pad
                value_w = sheet.text(value, right, baseline, size, "navy", "Regular", align="right")
                start = margin + pad + text_width(label, size, "Regular") + size * 0.15
                end = right - value_w - size * 0.15
                dot = text_width(".", size, "Regular")
                if end > start and dot:
                    count = int((end - start) / dot)
                    sheet.text("." * count, end, baseline, size, "navy", "Regular", align="right")
            baseline += size + line_gap
        y += height + gap
    return [sheet.finish()]


ICONS = {
    "uitgang_rechts": ("nooduitgang", False, "pijl", False),
    "uitgang_links": ("nooduitgang", True, "pijl", True),
    "pijl_rechts": (None, False, "pijl", False),
    "pijl_links": (None, False, "pijl", True),
    "niet_roken": ("niet_roken", False, None, False),
    "fiets": ("fiets", False, None, False),
}


def design_sign(spec):
    """Een bord met grote tekst en eventueel een pictogram, zoals Uitgang en
    Verboden te roken van 2026."""
    sheet = _sheet(spec)
    u = sheet.unit()
    landscape = sheet.w / sheet.h > 1.25
    sheet.waves()
    sheet.logo("rechts" if landscape else "midden")
    margin = u * 0.08
    title = spec.title.upper()
    lines = [line for line in (spec.content or "").splitlines() if line.strip()]
    first, mirror_first, second, mirror_second = ICONS.get(spec.icon, (None, False, None, False))
    if not landscape and spec.icon:
        # Staand of vierkant: pictogram boven, tekst eronder.
        icon_h = sheet.h * (0.42 if first else 0.3)
        key = first or second
        data = shapes()[key]
        width = min(sheet.w - 2 * margin, data["breedte"] * icon_h / data["hoogte"])
        sheet.shape(key, (sheet.w - width) / 2, margin * 1.2, width=width, mirror=mirror_first if first else mirror_second)
        text_top = margin * 1.2 + data["hoogte"] * width / data["breedte"] + u * 0.08
    else:
        text_top = margin
    words = title.split()
    size = u * 0.17
    while size > u * 0.03:
        title_lines = []
        for word in words:
            if title_lines and text_width(title_lines[-1] + " " + word, size) <= sheet.w - 2 * margin:
                title_lines[-1] += " " + word
            else:
                title_lines.append(word)
        widest = max(text_width(line, size) for line in title_lines)
        if widest <= sheet.w - 2 * margin and len(title_lines) * size * 1.05 <= sheet.h * (0.45 if spec.icon else 0.7):
            break
        size *= 0.95
    small = size * 0.32
    sub_lines = [part for line in lines for part in wrap(line, small, sheet.w - 2 * margin, "Bold")]
    if not spec.icon:
        # Alleen tekst: het blok in het midden, iets boven het midden.
        block = cap_height(size) + (len(title_lines) - 1) * size * 1.05
        if sub_lines:
            block += size * 0.5 + len(sub_lines) * small * 1.3
        text_top = max(margin, (sheet.h - block) / 2 - u * 0.04)
    baseline = text_top + cap_height(size)
    for line in title_lines:
        sheet.text(line, sheet.w / 2, baseline, size, "creme", align="center")
        baseline += size * 1.05
    for part in sub_lines:
        sheet.text(part, sheet.w / 2, baseline - size * 0.25 + small, small, "creme", align="center")
        baseline += small * 1.3
    if landscape and spec.icon:
        # Liggend: tekst boven, pictogrammen naast elkaar in het midden eronder.
        room_top = baseline - size * 0.6 + u * 0.06
        room_h = sheet.h - room_top - u * 0.14
        keys = [(k, m) for k, m in ((first, mirror_first), (second, mirror_second)) if k]
        if mirror_first and len(keys) == 2:
            keys.reverse()  # naar links: eerst de pijl, dan de deur
        gap = u * 0.12
        sizes = []
        for key, _ in keys:
            data = shapes()[key]
            height = room_h * (1.0 if key == "nooduitgang" else 0.7 if key == "pijl" else 0.9)
            sizes.append((data["breedte"] * height / data["hoogte"], height))
        total = sum(w for w, _ in sizes) + gap * (len(sizes) - 1)
        x = (sheet.w - total) / 2
        for (key, mirror), (width, height) in zip(keys, sizes, strict=True):
            sheet.shape(key, x, room_top + (room_h - height) / 2, width=width, mirror=mirror)
            x += width + gap
    return [sheet.finish()]


def _price(text):
    match = re.search(r"(\d+)[,.](\d{2})", text or "")
    return float(f"{match.group(1)}.{match.group(2)}") if match else None


def euro(value):
    return "€ " + f"{value:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def design_coins(spec):
    """De muntlijst: aantal munten met de prijs erachter, in twee kolommen."""
    content = spec.content or ""
    price = _price(content) or 1.99
    amounts = [int(n) for n in re.findall(r"(?<![\d,.])(\d{1,4})(?![\d,.])", content)]
    amounts = sorted({n for n in amounts if 0 < n <= 1000}) or [5, 10, 15, 20, 25, 30, 35, 40, 50, 100]
    sheet = _sheet(spec)
    u = sheet.unit()
    margin = u * 0.09
    sheet.waves()
    bottom = sheet.logo("midden") + u * 0.05
    top = margin + sheet.title_box(spec.title or "Munten", margin, sheet.w - 2 * margin, u * 0.12) + u * 0.07
    half = math.ceil(len(amounts) / 2)
    columns = [amounts[:half], amounts[half:]] if len(amounts) > 5 else [amounts]
    col_w = (sheet.w - 2 * margin) / len(columns)
    rows = max(len(c) for c in columns)
    head = u * 0.04
    size = min(u * 0.09, (sheet.h - top - bottom - head * 1.6) / (rows * 1.25))
    size = min(size, col_w / 5.2)
    amount_w = max(text_width(str(a), size) for a in amounts)
    offset = max(amount_w, text_width("Aantal", head, "Medium")) + size * 0.45
    for index, column in enumerate(columns):
        x = margin + index * col_w
        sheet.text("Aantal", x, top + head, head, "creme", "Medium")
        sheet.text("Prijs", x + offset, top + head, head, "creme", "Medium")
        baseline = top + head * 1.6 + cap_height(size)
        for amount in column:
            sheet.text(str(amount), x, baseline, size, "creme", "Bold")
            sheet.text(euro(amount * price), x + offset, baseline, size, "creme", "Regular")
            baseline += size * 1.25
    return [sheet.finish()]


def number_range(content):
    """``"1-35"`` of ``"1 t/m 35"`` als lijst nummers; losse nummers mogen ook."""
    numbers = []
    for start, end in re.findall(r"(\d{1,3})\s*(?:-|t/m|tot)\s*(\d{1,3})", content or ""):
        a, b = int(start), int(end)
        numbers.extend(range(min(a, b), max(a, b) + 1))
    rest = re.sub(r"(\d{1,3})\s*(?:-|t/m|tot)\s*(\d{1,3})", " ", content or "")
    numbers.extend(int(n) for n in re.findall(r"\d{1,3}", rest))
    return sorted({n for n in numbers if 0 < n < 1000})[:200]


def design_numbers(spec):
    """Een reeks genummerde borden over een dranghek, zoals de fietsenstalling
    van 2026: de bovenste helft gedraaid, zodat het van beide kanten te lezen
    is als het doek over het hek hangt. Eén bestand per nummer."""
    files = []
    for number in number_range(spec.content) or [1]:
        sheet = _sheet(spec)
        full = Box(0, 0, sheet.w, sheet.h)
        for turned in (False, True):
            # Teken in de onderste helft; gedraaid komt hetzelfde boven.
            with sheet.turned(full) if turned else contextlib.nullcontext():
                _number_half(sheet, spec, number)
        files.append((number, sheet.finish()))
    return files


def _number_half(sheet, spec, number):
    base, half_h = sheet.h / 2, sheet.h / 2
    u = min(sheet.w, half_h)
    sheet.waves()
    size = u * 0.85
    sheet.text(str(number), sheet.w * 0.62, base + (half_h + cap_height(size)) / 2, size, "creme", align="center")
    if spec.icon != "geen":
        sheet.shape("fiets", sheet.w * 0.06, base + half_h * 0.24, height=half_h * 0.5)
    data = shapes()["logo"]
    logo_w = u * 0.13
    logo_h = data["hoogte"] * logo_w / data["breedte"]
    sheet.shape("logo", sheet.w - logo_w - u * 0.06, sheet.h - logo_h - u * 0.06, width=logo_w)


def design_pattern(spec):
    """KOZ zo vaak het past, bijvoorbeeld voor de achterkant van de DJ-booth."""
    sheet = _sheet(spec)
    data = shapes()["logo"]
    height = sheet.h * 0.62
    width = data["breedte"] * height / data["hoogte"]
    count = max(1, int((sheet.w + width * 0.25) / (width * 1.25)))
    gap = (sheet.w - count * width) / count
    x = gap / 2
    for _ in range(count):
        sheet.shape("logo", x, (sheet.h - height) / 2, width=width)
        x += width + gap
    return [sheet.finish()]


def design_timetable(spec):
    """De timetable van een dag uit Bands: tijd, band en podium."""
    lines = []
    for time, name, stage in spec.acts:
        label = f"{time}  {name}" + (f"  ({stage})" if stage else "")
        lines.append(label)
    content = "\n".join(lines) or "Nog geen bands met een tijd"
    return design_board(Spec(**{**spec.__dict__, "content": content}))


DESIGNS = {
    "bord": design_board,
    "pictogram": design_sign,
    "munten": design_coins,
    "nummers": design_numbers,
    "patroon": design_pattern,
    "timetable": design_timetable,
}


def render(spec, template):
    """[(bestandsnaam-toevoeging of None, pdf-bytes), ...] voor dit ontwerp."""
    result = DESIGNS[template](spec)
    if template == "nummers":
        return result
    return [(None, data) for data in result]
