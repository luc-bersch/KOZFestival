"""C10 "Jouw seizoen": je uren en bouwdagen van één seizoen, en een plaatje
om te delen (1080 × 1350, staand, past in een post en een verhaal).

Alleen goedgekeurde uren tellen; oefenuren nooit. Op het plaatje staat geen
naam: wie het deelt, kiest zelf wat erbij komt.
"""

import io
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db.models import Sum
from django.db.models.functions import Coalesce, TruncDate
from PIL import Image, ImageDraw, ImageFont

from .models import PlatformSettings, TimeEntry
from .seasons import current_season, season_for

WIDTH, HEIGHT = 1080, 1350
NIGHT = (33, 26, 74)
PINK = (233, 72, 80)
CREAM = (255, 246, 236)
SOFT = (196, 190, 230)
FONTS = Path(settings.BASE_DIR) / "static" / "uren" / "fonts"


def stats(user, cycle=None):
    season = current_season(user) if cycle in (None, user.current_hours_cycle) else season_for(user, cycle)
    entries = TimeEntry.objects.filter(
        volunteer=user,
        hours_cycle=season.cycle,
        status=TimeEntry.Status.APPROVED,
        practice=False,
        ended_at__isnull=False,
    )
    minutes = entries.aggregate(total=Coalesce(Sum("stored_duration_minutes"), 0))["total"]
    days = entries.annotate(day=TruncDate("started_at")).values("day").distinct().count()
    # Halve uren naar boven (round() rondt 2,5 af op 2).
    hours = int(minutes / 60 + 0.5) if minutes >= 60 else (1 if minutes else 0)
    return {
        "season": season,
        "minutes": minutes,
        "hours": hours,
        "days": days,
        "platform": PlatformSettings.current().name,
    }


@lru_cache(maxsize=48)
def _font(name, size, weight=None):
    font = ImageFont.truetype(str(FONTS / name), size)
    if weight:
        font.set_variation_by_name(weight)
    return font


def _centered(draw, y, text, font, fill):
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text(((WIDTH - (right - left)) / 2 - left, y - top), text, font=font, fill=fill)
    return y + (bottom - top)


def _fit(draw, text, name, size, max_width, weight=None):
    """Kleiner lettertype tot de tekst past (lange namen, grote getallen)."""
    while size > 20:
        font = _font(name, size, weight)
        left, _, right, _ = draw.textbbox((0, 0), text, font=font)
        if right - left <= max_width:
            return font
        size -= 8
    return _font(name, size, weight)


def _logo():
    row = PlatformSettings.objects.filter(pk=1).only("logo").first()
    data = bytes(row.logo) if row and row.logo else b""
    if not data:
        return None
    try:
        logo = Image.open(io.BytesIO(data))
        logo.load()
    except (OSError, ValueError):
        return None
    logo = logo.convert("RGBA")
    logo.thumbnail((420, 220))
    return logo


def image(data):
    """PNG-bytes van het deelplaatje."""
    canvas = Image.new("RGB", (WIDTH, HEIGHT), NIGHT)
    draw = ImageDraw.Draw(canvas)
    # Een roze band onderaan, als op de posters.
    draw.rectangle((0, HEIGHT - 150, WIDTH, HEIGHT), fill=PINK)
    y = 190
    logo = _logo()
    if logo is not None:
        canvas.paste(logo, ((WIDTH - logo.width) // 2, y), logo)
        y += logo.height + 70
    else:
        y = _centered(draw, y, data["platform"].upper(), _fit(draw, data["platform"].upper(), "bebas-neue-latin.woff2", 110, 900), CREAM) + 90
    y = _centered(draw, y, "IK BOUWDE MEE", _font("bebas-neue-latin.woff2", 110), PINK) + 50
    number = str(data["hours"])
    y = _centered(draw, y, number, _fit(draw, number, "bebas-neue-latin.woff2", 430, 900), CREAM) + 20
    y = _centered(draw, y, "UUR", _font("bebas-neue-latin.woff2", 130), CREAM) + 60
    days = data["days"]
    line = f"op {days} bouwdag{'en' if days != 1 else ''}"
    _centered(draw, y, line, _font("rubik-latin-variable.woff2", 60, b"Medium"), SOFT)
    footer = f"{data['platform']} · {data['season'].name}"
    _centered(draw, HEIGHT - 108, footer, _fit(draw, footer, "rubik-latin-variable.woff2", 52, 960, b"SemiBold"), CREAM)
    out = io.BytesIO()
    canvas.save(out, "PNG")
    return out.getvalue()


def cached_image(user, data):
    """Het plaatje wordt op de pagina, bij delen en bij bewaren opgevraagd;
    zolang de cijfers gelijk blijven, hoeft het maar één keer getekend."""
    key = f"season-card:{user.pk}:{data['season'].cycle}:{data['hours']}:{data['days']}:{data['platform']}"
    png = cache.get(key)
    if png is None:
        png = image(data)
        cache.set(key, png, 3600)
    return png
