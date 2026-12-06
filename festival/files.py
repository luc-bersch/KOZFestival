"""Foto's en pdf's bij taken en opbouwlijsten.

Een foto wordt met Pillow gedecodeerd en opnieuw als JPEG opgeslagen. Dat haalt
metadata weg (ook de GPS-locatie die een telefoon meestuurt), zet de foto
rechtop en maakt hem klein genoeg voor de database. Een pdf wordt ongewijzigd
bewaard en altijd als download aangeboden, nooit in de pagina getoond.

Alles wat hier binnenkomt is door een ingelogd account geüpload, maar wordt
toch als onbetrouwbaar behandeld: het type volgt uit de inhoud en niet uit de
naam, en er zijn grenzen aan grootte en aantal.
"""

import io

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.utils.http import content_disposition_header

from uren.locking import domain_transaction

from . import limits

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_FILES_PER_UPLOAD = 10
MAX_FILES_PER_OWNER = 40
# Ruim genoeg voor een telefoonfoto (12-24 megapixel); een bestand dat klein
# lijkt maar tot honderden megabytes uitpakt komt hier niet doorheen.
MAX_PIXELS = 26_000_000
IMAGE_SIDE = 1600
THUMB_SIDE = 400
IMAGE_FORMATS = ("JPEG", "PNG", "WEBP")


def _jpeg(image, side, quality):
    copy = image.copy()
    copy.thumbnail((side, side))
    # Niets uit het origineel mag mee, ook geen commentaarveld: Pillow neemt
    # dat anders over in de nieuwe JPEG.
    copy.info.clear()
    out = io.BytesIO()
    copy.save(out, format="JPEG", quality=quality, optimize=True)
    return out.getvalue()


def read_upload(upload):
    """Geeft (soort, bytes, miniatuur) voor een geüpload bestand.

    ``soort`` is "foto" of "pdf". Alles wat geen foto of pdf is, te groot is of
    niet te lezen valt, geeft een ``ValidationError`` met een zin voor de
    gebruiker.
    """
    from PIL import Image, ImageOps

    name = upload.name or "bestand"
    if upload.size > MAX_IMAGE_BYTES:
        raise ValidationError(f"{name} is te groot (maximaal 12 MB).")
    head = upload.read(5)
    upload.seek(0)
    if head == b"%PDF-":
        if upload.size > MAX_PDF_BYTES:
            raise ValidationError(f"{name} is te groot (een pdf mag hoogstens 5 MB zijn).")
        return "pdf", upload.read(), b""
    data = upload.read()
    try:
        image = Image.open(io.BytesIO(data), formats=IMAGE_FORMATS)
        if image.width * image.height > MAX_PIXELS:
            raise ValidationError(f"{name} heeft te veel pixels.")
        # Een JPEG laat zich meteen op kleiner formaat decoderen; dat scheelt
        # het meeste geheugen. Daarna eerst verkleinen en dan pas bewerken,
        # zodat er nooit meer dan één volledige kopie in het geheugen staat.
        image.draft("RGB", (IMAGE_SIDE, IMAGE_SIDE))
        image.load()
        image.thumbnail((IMAGE_SIDE * 2, IMAGE_SIDE * 2))
        image = ImageOps.exif_transpose(image)
    except ValidationError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ValidationError(
            f"{name} kan niet worden toegevoegd. Gebruik een foto (JPG, PNG of WebP) of een pdf."
        ) from exc
    # Ook het omzetten zelf kan op een beschadigd bestand stuklopen; Pillow
    # geeft daarbij allerlei soorten fouten. Voor de gebruiker is het steeds
    # hetzelfde: dit bestand kan er niet bij.
    try:
        return "foto", *_as_jpegs(image)
    except Exception as exc:  # noqa: BLE001
        raise ValidationError(
            f"{name} kan niet worden toegevoegd. Gebruik een foto (JPG, PNG of WebP) of een pdf."
        ) from exc


def _as_jpegs(image):
    """(foto, miniatuur) als JPEG-bytes van een ingelezen afbeelding."""
    from PIL import Image

    image.thumbnail((IMAGE_SIDE, IMAGE_SIDE))
    if image.mode in ("RGBA", "LA", "P"):
        # Doorzichtige delen worden wit; JPEG kent geen doorzichtigheid.
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        image = flat
    else:
        image = image.convert("RGB")
    return _jpeg(image, IMAGE_SIDE, 82), _jpeg(image, THUMB_SIDE, 75)


def store_uploads(request, existing, create):
    """Slaat de bestanden uit ``request.FILES["files"]`` op.

    ``existing()`` geeft het aantal bijlagen dat de eigenaar (taak of lijst)
    al heeft; ``create(**velden)`` maakt één bijlage aan. Fouten gaan als
    melding naar de gebruiker. Geeft het aantal toegevoegde bijlagen terug.

    Het verkleinen van foto's kost per stuk al gauw een seconde en gebeurt
    daarom vóór de centrale vergrendeling (de views staan in
    ``uren.locking.UNLOCKED_VIEWS``): het klokken wacht niet op iemand die
    foto's toevoegt. Alleen het vastleggen zelf is vergrendeld, en daar worden
    de grenzen opnieuw geteld.
    """
    uploads = request.FILES.getlist("files")
    if not uploads:
        messages.error(request, "Kies eerst een foto of pdf.")
        return 0
    if len(uploads) > MAX_FILES_PER_UPLOAD:
        messages.error(request, f"Voeg hoogstens {MAX_FILES_PER_UPLOAD} bestanden tegelijk toe.")
        return 0
    full = "De opslag voor foto's en pdf's is vol. Vraag een beheerder om oude bijlagen op te ruimen."
    crowded = f"Hier passen hoogstens {MAX_FILES_PER_OWNER} bijlagen. Haal eerst iets weg."
    # Eerst kijken of het zin heeft, zodat niemand voor niets staat te wachten.
    if stored_bytes() >= limits.MAX_STORED_BYTES:
        messages.error(request, full)
        return 0
    if len(uploads) > MAX_FILES_PER_OWNER - existing():
        messages.error(request, crowded)
        return 0
    ready = []
    for upload in uploads:
        try:
            kind, data, thumbnail = read_upload(upload)
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
            continue
        ready.append((kind, clean_name(upload.name), data, thumbnail))
    if not ready:
        return 0
    with domain_transaction():
        if stored_bytes() >= limits.MAX_STORED_BYTES:
            messages.error(request, full)
            return 0
        if len(ready) > MAX_FILES_PER_OWNER - existing():
            messages.error(request, crowded)
            return 0
        for kind, name, data, thumbnail in ready:
            create(
                kind=kind,
                name=name,
                data=data,
                thumbnail=thumbnail,
                size=len(data),
                uploaded_by=request.user,
            )
    return len(ready)


def stored_bytes():
    """Hoeveel alle bijlagen samen innemen."""
    from django.db.models import Sum

    from .models import ActAttachment, BuildAttachment, TaskAttachment

    return sum(
        model.objects.aggregate(total=Sum("size"))["total"] or 0
        for model in (TaskAttachment, BuildAttachment, ActAttachment)
    )


def clean_name(name):
    """Een bestandsnaam zonder pad of stuurtekens, voor weergave en download."""
    name = (name or "bestand").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    return (name or "bestand")[:160]


def fetch(model, pk, thumbnail=False):
    """Haalt een bijlage op om te serveren. Voor een miniatuur blijft de
    volledige foto in de database: een lijst met veertig foto's zou anders bij
    elke weergave veertig keer het hele bestand ophalen."""
    from django.shortcuts import get_object_or_404

    return get_object_or_404(model.objects.defer("data" if thumbnail else "thumbnail"), pk=pk)


def serve(attachment, thumbnail=False):
    """Het antwoord waarmee een bijlage naar de browser gaat.

    Een foto is altijd een door ons opnieuw gemaakte JPEG. Een pdf gaat als
    download met een veilige naam, en nooit als iets dat de browser in de
    pagina kan uitvoeren.
    """
    if attachment.is_image:
        body = bytes(attachment.thumbnail if thumbnail else attachment.data)
        response = HttpResponse(body, content_type="image/jpeg")
    else:
        response = HttpResponse(bytes(attachment.data), content_type="application/pdf")
        safe = "".join(c for c in attachment.name if c.isalnum() or c in " ._-").strip()
        if not safe.lower().endswith(".pdf"):
            safe = (safe or "bijlage") + ".pdf"
        response["Content-Disposition"] = content_disposition_header(True, safe[:120])
    response["X-Content-Type-Options"] = "nosniff"
    return response
