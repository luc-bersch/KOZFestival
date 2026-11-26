"""Foto's en pdf's bij taken.

Een foto wordt met Pillow gedecodeerd en opnieuw als JPEG opgeslagen. Dat haalt
metadata weg (ook de GPS-locatie die een telefoon meestuurt), zet de foto
rechtop en maakt hem klein genoeg voor de database. Een pdf wordt ongewijzigd
bewaard en altijd als download aangeboden, nooit in de pagina getoond.
"""

import io

from django.core.exceptions import ValidationError

MAX_UPLOAD_BYTES = 12 * 1024 * 1024
MAX_FILES_PER_UPLOAD = 10
MAX_PIXELS = 50_000_000
IMAGE_SIDE = 1600
THUMB_SIDE = 400
IMAGE_FORMATS = ("JPEG", "PNG", "WEBP")


def _jpeg(image, side, quality):
    copy = image.copy()
    copy.thumbnail((side, side))
    out = io.BytesIO()
    copy.save(out, format="JPEG", quality=quality, optimize=True)
    return out.getvalue()


def read_upload(upload):
    """Geeft (soort, bytes, miniatuur) voor een geüpload bestand.

    ``soort`` is "foto" of "pdf". Alles wat geen foto of pdf is, te groot is of
    niet te lezen valt, geeft een ``ValidationError`` met een zin voor de
    gebruiker.
    """
    from PIL import Image, ImageOps, UnidentifiedImageError

    name = upload.name or "bestand"
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError(f"{name} is te groot (maximaal 12 MB).")
    data = upload.read()
    if data[:5] == b"%PDF-":
        return "pdf", data, b""
    try:
        image = Image.open(io.BytesIO(data), formats=IMAGE_FORMATS)
        if image.width * image.height > MAX_PIXELS:
            raise ValidationError(f"{name} heeft te veel pixels.")
        image.load()
        image = ImageOps.exif_transpose(image)
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ValidationError(
            f"{name} kan niet worden toegevoegd. Gebruik een foto (JPG, PNG of WebP) of een pdf."
        ) from exc
    if image.mode in ("RGBA", "LA", "P"):
        # Doorzichtige delen worden wit; JPEG kent geen doorzichtigheid.
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        image = flat
    else:
        image = image.convert("RGB")
    return "foto", _jpeg(image, IMAGE_SIDE, 82), _jpeg(image, THUMB_SIDE, 75)
