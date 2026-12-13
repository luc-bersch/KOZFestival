"""C12: regels voor foto's en video's van de opbouw, los van de verzoeken
(``uren/views_photos.py``): welke bestanden mogen, hoe groot, het voorbeeld
en het opruimen van uploads die nooit zijn afgemaakt."""

import io
from datetime import timedelta

from django.db.models import Sum
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from . import media_store
from .models import BuildDay, BuildPhoto

TYPES = {
    "image/jpeg": BuildPhoto.Kind.PHOTO,
    "image/png": BuildPhoto.Kind.PHOTO,
    "image/webp": BuildPhoto.Kind.PHOTO,
    "image/heic": BuildPhoto.Kind.PHOTO,
    "image/heif": BuildPhoto.Kind.PHOTO,
    "video/mp4": BuildPhoto.Kind.VIDEO,
    "video/quicktime": BuildPhoto.Kind.VIDEO,
    "video/webm": BuildPhoto.Kind.VIDEO,
}
EXTENSIONS = {
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/heic": "heic",
    "image/heif": "heif", "video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm",
}
MAX_SIZE = {BuildPhoto.Kind.PHOTO: 30 * 1024 * 1024, BuildPhoto.Kind.VIDEO: 300 * 1024 * 1024}
# Per account per etmaal: genoeg voor een flinke bouwdag, niet voor misbruik
# (de opslag kost per gigabyte).
DAILY_BYTES = 5 * 1024 * 1024 * 1024
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024
THUMBNAIL_EDGE = 480
# Foto's horen bij een bouwdag van de afgelopen tijd of vandaag.
UPLOAD_DAYS_BACK = 60
PENDING_HOURS = 24


def upload_days():
    today = timezone.localdate()
    return BuildDay.objects.filter(
        date__lte=today, date__gte=today - timedelta(days=UPLOAD_DAYS_BACK)
    ).order_by("-date")


def may_delete(user, photo):
    return user.is_admin or photo.uploaded_by_id == user.pk


def thumbnail(upload):
    """Het voorbeeld dat de telefoon maakte, opnieuw opgeslagen als JPEG: er
    komt nooit iets van buiten ongezien terug op de pagina."""
    if upload is None or upload.size > MAX_THUMBNAIL_BYTES:
        return b""
    try:
        # Alleen JPEG (dat maakt photos.js), en eerst de afmetingen bekijken:
        # een klein bestand kan een gigantisch plaatje zijn.
        image = Image.open(upload, formats=["JPEG"])
        if max(image.size) > 2048:
            return b""
        image.draft("RGB", (THUMBNAIL_EDGE, THUMBNAIL_EDGE))
        image.thumbnail((THUMBNAIL_EDGE, THUMBNAIL_EDGE))
        out = io.BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=80)
        return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return b""


def bytes_today(user, now=None):
    since = (now or timezone.now()) - timedelta(hours=24)
    return BuildPhoto.objects.filter(uploaded_by=user, created_at__gte=since).aggregate(total=Sum("size"))["total"] or 0


def remove(photo):
    """Uit de opslag en uit de app. Lukt het weghalen uit de opslag niet,
    dan blijft de rij als onafgemaakt staan, zodat de opruimronde het later
    opnieuw probeert: een foto die weg moet, mag niet stil blijven staan."""
    try:
        media_store.delete(photo.key)
    except Exception:  # noqa: BLE001
        BuildPhoto.objects.filter(pk=photo.pk).update(
            ready=False, created_at=timezone.now() - timedelta(hours=PENDING_HOURS + 1)
        )
        return False
    photo.delete()
    return True


def download_name(photo):
    return f"KOZ-opbouw-{photo.day:%Y-%m-%d}-{photo.pk}.{EXTENSIONS.get(photo.content_type, 'bin')}"


def cleanup_unfinished(now=None):
    """Uploads die nooit zijn afgemaakt (verbinding weg, app dicht): na een
    dag weg, met het eventuele halve bestand. Draait in de worker."""
    if not media_store.available():
        return 0
    cutoff = (now or timezone.now()) - timedelta(hours=PENDING_HOURS)
    removed = 0
    for photo in BuildPhoto.objects.filter(ready=False, created_at__lt=cutoff)[:50]:
        try:
            media_store.delete(photo.key)
        except Exception:  # noqa: BLE001 - opslag onbereikbaar: volgende ronde opnieuw
            break
        photo.delete()
        removed += 1
    return removed
