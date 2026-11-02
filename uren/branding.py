"""The organisation's own logo and app icon.

An administrator uploads a logo under Platform. It shows in the header, on
the kiosk and on printed pages, and is the base for the browser tab icon, the
home-screen icon and the push-notification icon.

Uploads are decoded and re-encoded with Pillow before they are stored. That
strips metadata and anything that is not pixels; SVG is not accepted because
it can carry script. The stored image is a PNG of at most ``LOGO_MAX_SIDE``
pixels. Icons are derived on request: the logo centred on a square in the
platform's icon background colour, cached per logo version.
"""
import io

from django.core.exceptions import ValidationError

LOGO_MAX_BYTES = 1024 * 1024  # nginx accepts request bodies up to 1 MB
LOGO_MAX_SIDE = 512
LOGO_MAX_PIXELS = 16_000_000
LOGO_MAX_STORED_BYTES = 600 * 1024
ICON_SIZES = {"32": 32, "180": 180, "192": 192, "512": 512, "maskable-512": 512}
ALLOWED_FORMATS = ("PNG", "JPEG", "WEBP")


def normalise_logo(upload):
    """Return PNG bytes for an uploaded image, or raise ``ValidationError``."""
    from PIL import Image, UnidentifiedImageError

    if upload.size > LOGO_MAX_BYTES:
        raise ValidationError("Het bestand is te groot (maximaal 1 MB).")
    data = upload.read()
    try:
        # Only these decoders; the header is read first, so the pixel count is
        # checked before anything is decoded.
        image = Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS)
        if image.width * image.height > LOGO_MAX_PIXELS:
            raise ValidationError("De afbeelding heeft te veel pixels (maximaal 16 megapixel).")
        image.load()
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ValidationError("Gebruik een PNG-, JPG- of WebP-afbeelding.") from exc
    image = image.convert("RGBA")
    image.thumbnail((LOGO_MAX_SIDE, LOGO_MAX_SIDE))
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    if out.tell() > LOGO_MAX_STORED_BYTES:
        # A photo with noise compresses badly as PNG; quantise to a palette.
        out = io.BytesIO()
        image.quantize(colors=256).save(out, format="PNG", optimize=True)
    if out.tell() > LOGO_MAX_STORED_BYTES:
        raise ValidationError("Deze afbeelding is te zwaar voor een logo. Gebruik een eenvoudiger beeld.")
    return out.getvalue()


def _hex_to_rgba(value):
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4)) + (255,)


_icon_cache = {}


def render_icon(source_png, size, background, *, maskable=False, version=0):
    """Square icon: the logo centred on ``background``.

    Cached per process on (version, size, background), not on the bytes: a new
    upload gets a new version. A maskable icon keeps the logo inside the
    central safe zone, because Android crops it to a circle or rounded square.
    """
    from PIL import Image

    key = (version, size, background, maskable)
    if key in _icon_cache:
        return _icon_cache[key]
    logo = Image.open(io.BytesIO(source_png), formats=("PNG",)).convert("RGBA")
    canvas = Image.new("RGBA", (size, size), _hex_to_rgba(background))
    inner = int(size * (0.72 if maskable else 0.88))
    logo.thumbnail((inner, inner))
    canvas.alpha_composite(logo, ((size - logo.width) // 2, (size - logo.height) // 2))
    out = io.BytesIO()
    canvas.convert("RGB").save(out, format="PNG", optimize=True)
    if len(_icon_cache) > 16:
        _icon_cache.clear()
    _icon_cache[key] = out.getvalue()
    return _icon_cache[key]
