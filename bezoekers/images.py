"""Afbeeldingen voor het publiek: de plattegrond en de foto bij een act.

Zelfde aanpak als ``festival/files.py``: het type volgt uit de inhoud, de
afbeelding wordt gedecodeerd en opnieuw als JPEG opgeslagen (zonder metadata),
en er zijn grenzen aan grootte en pixels. Het verschil is het formaat: een
plattegrond moet je kunnen inzoomen en mag dus groter blijven.
"""

import hashlib
import io

from django.core.exceptions import ValidationError
from django.http import HttpResponse

from festival.files import IMAGE_FORMATS, MAX_IMAGE_BYTES, MAX_PIXELS

MAP_SIDE = 2400
ACT_SIDE = 900
DAY_SIDE = 1400
# De hash van de inhoud staat in het adres, dus een nieuwe afbeelding krijgt
# een nieuw adres en is meteen zichtbaar. De bewaartijd bepaalt daarom alleen
# hoe lang een *weggehaalde* afbeelding nog bij telefoons en een CDN kan
# blijven hangen. Een uur: kort genoeg om een foto die weg moet ook echt weg
# te krijgen, lang genoeg om de server op een festivaldag te ontlasten.
PUBLIC_CACHE = "public, max-age=3600"


def read_image(upload, side, quality=80):
    """Geeft (jpeg-bytes, hash, breedte, hoogte) of een ``ValidationError``
    met een zin voor de gebruiker."""
    from PIL import Image, ImageOps

    name = upload.name or "afbeelding"
    if upload.size > MAX_IMAGE_BYTES:
        raise ValidationError(f"{name} is te groot (maximaal 12 MB).")
    try:
        image = Image.open(io.BytesIO(upload.read()), formats=IMAGE_FORMATS)
        if image.width * image.height > MAX_PIXELS:
            raise ValidationError(f"{name} heeft te veel pixels.")
        image.draft("RGB", (side, side))
        image.load()
        # Eerst verkleinen, dan pas rechtop zetten: zo staat er nooit meer dan
        # één volledige kopie in het geheugen.
        image.thumbnail((side, side))
        image = ImageOps.exif_transpose(image)
        data = _as_jpeg(image, quality)
    except ValidationError:
        raise
    except Exception as exc:  # noqa: BLE001
        # Een kapot of opzettelijk misvormd bestand kan op allerlei manieren
        # stuklopen, in de decoder of pas bij het omzetten; dat is altijd
        # "geen bruikbare afbeelding" en nooit een serverfout.
        raise ValidationError(
            f"{name} kan niet worden gebruikt. Kies een afbeelding (JPG, PNG of WebP)."
        ) from exc
    width, height = image.size
    return data, hashlib.sha256(data).hexdigest()[:16], width, height


def _as_jpeg(image, quality):
    from PIL import Image

    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        image = flat
    else:
        image = image.convert("RGB")
    # Niets uit het origineel mag mee: geen EXIF (locatie), geen kleurprofiel
    # en ook geen commentaarveld, dat Pillow anders overneemt.
    image.info.clear()
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=quality, optimize=True, progressive=True)
    return out.getvalue()


def jpeg_response(data, public=False):
    """Een door ons gemaakte JPEG. ``public`` laat telefoons en een CDN haar
    een tijd bewaren; zonder gaat zij alleen naar de ingelogde organisator.

    De aanroeper zoekt de afbeelding op mét de hash uit het adres, zodat een
    verkeerd adres de bytes niet eens uit de database haalt.
    """
    response = HttpResponse(bytes(data), content_type="image/jpeg")
    response["X-Content-Type-Options"] = "nosniff"
    if public:
        response["Cache-Control"] = PUBLIC_CACHE
        response["X-Robots-Tag"] = "noindex"
        response.allow_public_cache = True
    return response
