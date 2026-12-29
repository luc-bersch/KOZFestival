"""Bestandsnamen en maten voor het drukwerk bij TVE Reclameproducties.

TVE verwerkt bestellingen automatisch (docs/VORMGEVING.md). Hun systeem
koppelt een pdf aan een regel van de bestellijst op de bestandsnaam, letter
voor letter, en kiest het materiaal op een vast woord in die naam. Daarom:

- de naam eindigt op ``.pdf`` en begint niet met een cijfer;
- er staat precies één materiaalwoord in, exact zoals TVE het schrijft;
- geen leestekens die TVE weigert, en liever ``_`` dan een spatie;
- het formaat en het aantal staan erin (hun aanleverspecificaties).

Een naam die de organisatie zelf invult wordt letterlijk overgenomen; wat
daaraan schort, meldt ``problems`` als waarschuwing.
"""

import re
import unicodedata

# De materialen zoals TVE ze in de bestandsnaam wil zien.
MATERIALS = (
    "FRONTLIT",
    "MESH",
    "MULTIPLEX",
    "WIT_GEGROND",
    "FOREX",
    "ACRYLAAT",
    "OPAAL",
    "VLAGGENDOEK",
    "DISPRO",
    "POLARIS",
    "BACKLITE",
    "BLOCKOUTPVC",
    "PVCBLACKBACK",
    "DIBOND",
)
# Plaatmateriaal: 3 mm afloop rondom (aanleverspecificaties panelen). Al het
# andere is doek of PVC: 1 cm afloop rondom (aanleverspecificaties PVC).
PANELS = {"FOREX", "DIBOND", "MULTIPLEX", "ACRYLAAT", "OPAAL", "WIT_GEGROND"}
BLEED_PANEL_MM = 3
BLEED_PVC_MM = 10
# Tot hier kan een pdf op ware grootte (TVE: "maximaal 5 x 5 m"). Is één
# bestand van de bestelling groter, dan gaat alles op 10%.
MAX_FULL_SIZE_MM = 5000

# Wat TVE in een bestandsnaam weigert: hun lijst ( , $#^%<>^"'?!~`*) en die
# uit de algemene specificaties (@ # % + =), plus wat in een bestandsnaam
# sowieso niet hoort.
FORBIDDEN = set(" ,$#^%<>\"'?!~`*@+=/\\:;|&{}[]()")


def bleed_mm(material):
    return BLEED_PANEL_MM if material in PANELS else BLEED_PVC_MM


def _plain(text):
    """Zonder accenten: é wordt e, ë wordt e."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def name_part(text):
    """Een stuk tekst als deel van een bestandsnaam: woorden met een hoofdletter
    gescheiden door ``_``, zonder leestekens die TVE weigert.

    ``"Nooduitgang links"`` wordt ``Nooduitgang_Links``; een woord dat al
    hoofdletters heeft (``DJ``, ``KOZ``) blijft zoals het is.
    """
    words = []
    for word in re.split(r"[\s_]+", _plain(text or "").strip()):
        word = "".join(ch for ch in word if ch not in FORBIDDEN and ch.isprintable())
        word = word.strip("-.")
        if not word:
            continue
        words.append(word if any(ch.isupper() for ch in word) else word[:1].upper() + word[1:])
    return "_".join(words)


def size_part(width, height):
    if width and height:
        return f"{width}x{height}mm"
    return ""


def make_filename(name, width, height, material, quantity, suffix=""):
    """De bestandsnaam volgens het patroon van de bestellijst:

    ``KOZ_DJ_Booth_5000x1000mm_FRONTLIT_4x.pdf``

    ``suffix`` komt achter de naam, voor het formaat: het nummer bij een reeks
    (``KOZ_Fietsenstalling_Rij_07_2400x1530mm_FRONTLIT_1x.pdf``).
    """
    base = name_part(name)
    if base.upper().startswith("KOZ_") or base.upper() == "KOZ":
        base = base[4:]
    parts = ["KOZ"]
    if base:
        parts.append(base)
    if suffix:
        parts.append(name_part(suffix))
    size = size_part(width, height)
    if size:
        parts.append(size)
    if material:
        parts.append(material)
    if quantity:
        parts.append(f"{quantity}x")
    return "_".join(parts) + ".pdf"


def problems(filename, width=None, height=None, material="", quantity=None):
    """Wat er aan een bestandsnaam schort voor de automatische verwerking van
    TVE. Een lege lijst: in orde."""
    found = []
    if not filename:
        return ["Er is nog geen bestandsnaam."]
    if not filename.endswith(".pdf"):
        found.append("De naam moet eindigen op .pdf.")
    if filename[:1].isdigit():
        found.append("De naam mag niet met een cijfer beginnen.")
    bad = sorted({ch for ch in filename if ch in FORBIDDEN})
    if bad:
        shown = " ".join("spatie" if ch == " " else ch for ch in bad)
        found.append(f"Deze tekens weigert TVE: {shown}")
    if _plain(filename) != filename:
        found.append("Gebruik geen letters met accenten.")
    stem = filename[:-4] if filename.endswith(".pdf") else filename
    words = set(stem.split("_")) | ({"WIT_GEGROND"} if "WIT_GEGROND" in stem else set())
    named = [m for m in MATERIALS if m in words]
    if not named:
        found.append("Er staat geen materiaal van TVE in de naam (zoals FRONTLIT of FOREX).")
    elif material and material in MATERIALS and material not in named:
        found.append(f"In de naam staat {named[0]}, maar het materiaal is {material}.")
    elif len(named) > 1:
        found.append("Er staan meer materialen in de naam; TVE herkent er één.")
    if width and height and f"{width}x{height}mm" not in stem:
        found.append(f"Het formaat {width}x{height}mm staat niet in de naam.")
    if quantity and not re.search(rf"(^|_){quantity}x($|_)", stem):
        found.append(f"Het aantal ({quantity}x) staat niet in de naam.")
    return found


SIZE_RE = re.compile(r"^\s*(\d{2,5})\s*[xX×*]\s*(\d{2,5})\s*(mm)?\s*$")
PAPER = {"A0": (841, 1189), "A1": (594, 841), "A2": (420, 594), "A3": (297, 420), "A4": (210, 297), "A5": (148, 210)}


def parse_size(text):
    """(breedte, hoogte) in mm uit ``"4870x480"``, ``"500 x 500"`` of ``"A4"``;
    (None, None) als het geen maat is (``"Zie bijlage"``, ``"?"``)."""
    text = (text or "").strip()
    match = SIZE_RE.match(text)
    if match:
        return int(match.group(1)), int(match.group(2))
    if text.upper() in PAPER:
        return PAPER[text.upper()]
    return None, None


def parse_material(text):
    """Het materiaalwoord van TVE bij wat iemand in de lijst typte, of ``""``.

    ``"Frontlit "`` wordt ``FRONTLIT``; ``"PVC blockout"`` wordt ``BLOCKOUTPVC``.
    """
    plain = re.sub(r"[^A-Z]", "", _plain(text or "").upper())
    if not plain:
        return ""
    aliases = {"FRONTLITE": "FRONTLIT", "PVCBLOCKOUT": "BLOCKOUTPVC", "BLOCKOUT": "BLOCKOUTPVC",
               "BACKLIT": "BACKLITE", "WITGEGROND": "WIT_GEGROND", "VLAG": "VLAGGENDOEK"}
    if plain in aliases:
        return aliases[plain]
    for material in MATERIALS:
        if plain == material.replace("_", ""):
            return material
    return ""
