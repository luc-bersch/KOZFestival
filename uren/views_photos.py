"""C12 "Foto's van de opbouw": vrijwilligers zetten foto's en video's bij een
bouwdag. Het bestand gaat rechtstreeks van de telefoon naar de bucket
(``uren.media_store``); de server legt alleen vast wat er is en bewaart een
klein voorbeeld. De regels staan in ``uren.photos``.

Uploaden in drie stappen (``static/uren/photos.js``):
1. ``build_photo_start``: de server controleert type en grootte, maakt een rij
   (nog niet klaar) en geeft een ondertekend formulier voor de bucket.
2. De browser stuurt het bestand naar de bucket.
3. ``build_photo_done``: de server kijkt of het bestand er is en bewaart het
   voorbeeld (opnieuw opgeslagen als JPEG). Pas dan is het zichtbaar.
"""

import uuid
from itertools import groupby

from django.contrib import messages
from django.db.models import BooleanField, Case, Count, Value, When
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from . import media_store, photos, rate_limits
from .audit import record_event
from .decorators import crew_or_admin_required
from .models import BuildPhoto

DAYS_PER_PAGE = 8


def _page(request):
    value = request.POST.get("pagina") or request.GET.get("pagina") or "1"
    return int(value) if value.isdecimal() and 0 < int(value) < 10_000 else 1


@crew_or_admin_required
@require_safe
def build_photos(request):
    ready = BuildPhoto.objects.filter(ready=True)
    days = list(ready.values("day").annotate(count=Count("pk")).order_by("-day"))
    page = _page(request)
    shown = [row["day"] for row in days[(page - 1) * DAYS_PER_PAGE: page * DAYS_PER_PAGE]]
    items = (
        ready.filter(day__in=shown)
        .select_related("build_day", "uploaded_by")
        .defer("thumbnail")
        .annotate(has_thumb=Case(When(thumbnail=b"", then=Value(False)), default=Value(True), output_field=BooleanField()))
        .order_by("-day", "-created_at")
    )
    groups = []
    for day, photos_of_day in groupby(items, key=lambda photo: photo.day):
        photos_of_day = list(photos_of_day)
        for photo in photos_of_day:
            photo.may_delete = photos.may_delete(request.user, photo)
        label = next((p.build_day.label for p in photos_of_day if p.build_day and p.build_day.label), "")
        groups.append({"day": day, "label": label, "photos": photos_of_day})
    return render(
        request,
        "uren/build_photos.html",
        {
            "groups": groups,
            "available": media_store.available(),
            "upload_days": list(photos.upload_days()),
            "page": page,
            "next_page": page + 1 if len(days) > page * DAYS_PER_PAGE else None,
            "previous_page": page - 1 if page > 1 else None,
            "max_photo_mb": photos.MAX_SIZE[BuildPhoto.Kind.PHOTO] // (1024 * 1024),
            "max_video_mb": photos.MAX_SIZE[BuildPhoto.Kind.VIDEO] // (1024 * 1024),
        },
    )


def _error(text, status=400):
    return JsonResponse({"error": text}, status=status)


@crew_or_admin_required
@require_POST
def build_photo_start(request):
    if not media_store.available():
        return _error("Foto's zijn nog niet ingesteld.", 503)
    content_type = (request.POST.get("type") or "").lower()
    kind = photos.TYPES.get(content_type)
    if kind is None:
        return _error("Dit soort bestand kan niet. Kies een foto (jpg, png, heic) of filmpje (mp4, mov).")
    try:
        size = int(request.POST.get("size") or 0)
    except ValueError:
        size = 0
    limit = photos.MAX_SIZE[kind]
    if size <= 0 or size > limit:
        what = "foto" if kind == BuildPhoto.Kind.PHOTO else "filmpje"
        return _error(f"Te groot: een {what} mag hoogstens {limit // (1024 * 1024)} MB zijn.")
    day_id = request.POST.get("build_day", "")
    build_day = photos.upload_days().filter(pk=day_id).first() if day_id.isdecimal() else None
    if build_day is None:
        return _error("Kies een bouwdag.")
    if photos.bytes_today(request.user) + size > photos.DAILY_BYTES or not rate_limits.hit(
        rate_limits.MEDIA_UPLOAD, f"account:{request.user.pk}"
    )[0]:
        return _error("Je hebt vandaag al heel veel geüpload. Probeer het morgen weer.", 429)
    key = f"opbouw/{build_day.date:%Y-%m-%d}/{uuid.uuid4().hex}.{photos.EXTENSIONS[content_type]}"
    photo = BuildPhoto.objects.create(
        build_day=build_day,
        day=build_day.date,
        kind=kind,
        key=key,
        content_type=content_type,
        name=(request.POST.get("name") or "")[:160],
        size=size,
        uploaded_by=request.user,
    )
    form = media_store.upload_form(key, content_type, limit)
    return JsonResponse({"id": photo.pk, "url": form["url"], "fields": form["fields"]})


@crew_or_admin_required
@require_POST
def build_photo_done(request, photo_id):
    photo = get_object_or_404(BuildPhoto, pk=photo_id, uploaded_by=request.user, ready=False)
    size = media_store.size_of(photo.key)
    if size is None:
        return _error("Het bestand is niet aangekomen. Probeer het opnieuw.", 409)
    photo.size = size
    photo.thumbnail = photos.thumbnail(request.FILES.get("thumbnail"))
    photo.ready = True
    photo.save(update_fields=("size", "thumbnail", "ready"))
    record_event("media.build_photo_added", target=photo, details={"kind": photo.kind, "size": size})
    return JsonResponse({"ok": True})


@crew_or_admin_required
@require_safe
def build_photo_thumbnail(request, photo_id):
    data = BuildPhoto.objects.filter(pk=photo_id, ready=True).values_list("thumbnail", flat=True).first()
    if not data:
        raise Http404
    response = HttpResponse(bytes(data), content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=86400"
    return response


@crew_or_admin_required
@require_safe
def build_photo_file(request, photo_id):
    photo = get_object_or_404(BuildPhoto, pk=photo_id, ready=True)
    if not media_store.available():
        raise Http404
    name = photos.download_name(photo) if request.GET.get("bewaren") == "1" else ""
    response = redirect(media_store.view_url(photo.key, download_name=name))
    response["Cache-Control"] = "private, no-store"
    return response


@crew_or_admin_required
@require_POST
def build_photo_delete(request, photo_id):
    photo = get_object_or_404(BuildPhoto, pk=photo_id)
    if not photos.may_delete(request.user, photo):
        raise Http404
    record_event("media.build_photo_deleted", target=photo, details={"kind": photo.kind})
    if photos.remove(photo):
        messages.success(request, "Verwijderd.")
    else:
        messages.warning(request, "Niet meer te zien in de app. Uit de opslag gaat het binnen een uur, dat lukte nu niet meteen.")
    page = _page(request)
    return redirect(reverse("build_photos") + (f"?pagina={page}" if page > 1 else ""))
