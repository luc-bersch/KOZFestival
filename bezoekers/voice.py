"""De ingesproken zinnen van de speurtocht (bezoekers/static/bezoekers/stem/).

Elk bestand heet naar de eerste 16 tekens van sha256("koz-stem2:" + tekst), dus
de app vindt bij een tekst zelf het geluid (kids.js, voiceKey). Gemaakt met
scripts/stem.mjs (Piper, stem "pim", CC0). Een tekst zonder bestand leest de
telefoon zelf voor; na het wijzigen van opdrachten het script opnieuw draaien.
"""

import hashlib
import re
from functools import lru_cache
from pathlib import Path

from django.templatetags.static import static

STEM_DIR = Path(__file__).resolve().parent / "static" / "bezoekers" / "stem"


def key(text):
    return hashlib.sha256(f"koz-stem2:{text.strip()}".encode()).hexdigest()[:16]


@lru_cache(maxsize=1)
def _available():
    return tuple(sorted(p.stem for p in STEM_DIR.glob("*.mp3") if re.fullmatch(r"[0-9a-f]{16}", p.stem)))


def urls():
    """{sleutel: adres} van alle ingesproken zinnen."""
    return {name: static(f"bezoekers/stem/{name}.mp3") for name in _available()}
