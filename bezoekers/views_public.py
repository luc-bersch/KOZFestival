"""Wat op het bezoekersadres te bereiken is. Alles hier is openbaar en
alleen-lezen: geen login, geen sessie, geen persoonsgegevens.

De pagina's worden zonder de contextprocessors van de crew-app gerenderd; die
verwijzen naar routes die op dit adres niet bestaan.
"""

import hashlib
import ipaddress
import json

from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.template import loader
from django.templatetags.static import static
from django.utils.cache import get_conditional_response
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_safe

from festival.models import Edition
from uren.push import public_key_b64, push_available
from uren.rate_limits import (
    VISITOR_COUNT,
    VISITOR_USAGE,
    VISITOR_FEEDBACK,
    VISITOR_LOST,
    VISITOR_PUSH,
    VISITOR_SURVEY,
    hit,
    ip_identity,
)

from . import content, counts, feedback, lost, push, survey, usage
from .images import jpeg_response
from .models import DayInfo, Farewell, PublicApp

# De bestanden die de telefoon bij de eerste keer bewaart, zodat de app daarna
# zonder netwerk opent (zie sw.js). Allemaal met een hash in de naam.
APP_ASSETS = (
    "bezoekers/app.css",
    "bezoekers/app.js",
    "bezoekers/kids.css",
    "bezoekers/kids.js",
    "bezoekers/push.js",
    "uren/qr-scanner.umd.min.js",
    "bezoekers/icon-192.png",
    "bezoekers/logo.png",
    "bezoekers/icon-512.png",
    "bezoekers/fonts/bricolage-grotesque-latin.woff2",
    "bezoekers/fonts/inter-latin.woff2",
)

# De scanner laadt zijn worker onder de vaste naam naast zichzelf
# (import("./qr-scanner-worker.min.js")), dus zonder hash in de naam.
QR_WORKER = settings.STATIC_URL + "uren/qr-scanner-worker.min.js"

# Kort, zodat een gewijzigde tijd snel bij iedereen staat; een CDN vangt in
# die minuut alle verzoeken op.
CONTENT_CACHE = "public, max-age=60"
# De website vraagt de sponsoren zelf maar eens in de paar minuten op.
WEBSITE_CACHE = "public, max-age=120"


def _page(template, context=None, status=200):
    body = loader.render_to_string(
        template,
        {"stylesheet": static("bezoekers/publiek.css"), "logo": static("bezoekers/logo.png"), **(context or {})},
    )
    return HttpResponse(body, status=status)


def _shared(response, cache_control=CONTENT_CACHE):
    """Markeert een antwoord als voor iedereen hetzelfde."""
    response["Cache-Control"] = cache_control
    response["X-Content-Type-Options"] = "nosniff"
    response.allow_public_cache = True
    return response


def app_context(**extra):
    """Wat de app-pagina nodig heeft; ook voor het voorbeeld in het beheer."""
    return {
        "app_css": static("bezoekers/app.css"),
        "app_js": static("bezoekers/app.js"),
        "push_js": static("bezoekers/push.js"),
        "kids_css": static("bezoekers/kids.css"),
        "kids_js": static("bezoekers/kids.js"),
        # De QR-scanner van de crew-app (MIT, static/uren/qr-scanner.LICENSE.txt);
        # op een iPhone heeft Safari geen BarcodeDetector.
        "qr_js": static("uren/qr-scanner.umd.min.js"),
        "icon": static("bezoekers/icon-192.png"),
        "logo": static("bezoekers/logo.png"),
        **extra,
    }


@require_safe
def index(request):
    edition = Edition.current()
    if not content.is_open():
        return _shared(_page("bezoekers/publiek/index.html", {"edition": edition}))
    body = loader.render_to_string(
        "bezoekers/publiek/app.html",
        app_context(
            edition=edition,
            content_url="/api/inhoud.json",
            count_url="/api/telling",
            service_worker="/sw.js",
            push_key=public_key_b64() if push_available() else "",
            preview=False,
        ),
    )
    return _shared(HttpResponse(body), "public, max-age=0, must-revalidate")


@require_safe
def service_worker(request):
    """De service worker staat in de root, zodat hij de hele app mag bedienen.
    Zijn versie is de hash van de bestanden die hij bewaart: na een uitrol met
    nieuwe bestanden ruimt hij de oude op."""
    assets = [static(name) for name in APP_ASSETS]
    version = hashlib.sha256("|".join(assets).encode()).hexdigest()[:12]
    body = loader.render_to_string(
        "bezoekers/publiek/sw.js",
        {
            "version": version,
            "assets": json.dumps(["/", "/manifest.webmanifest", *assets, QR_WORKER]),
            "icon": static("bezoekers/icon-192.png"),
        },
    )
    response = HttpResponse(body, content_type="text/javascript; charset=utf-8")
    return _shared(response, "public, max-age=0, must-revalidate")


@require_safe
def manifest(request):
    edition = Edition.current()
    response = JsonResponse(
        {
            "id": "/",
            "name": "KOZ Festival",
            "short_name": "KOZ",
            "description": (
                f"Timetable en plattegrond van {edition.name}" if edition else "KOZ Festival"
            ),
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#160F2E",
            "theme_color": "#160F2E",
            "lang": "nl",
            "orientation": "portrait",
            "icons": [
                {"src": static("bezoekers/icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
                {"src": static("bezoekers/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
                {"src": static("bezoekers/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
            ],
        },
        content_type="application/manifest+json",
    )
    return _shared(response, "public, max-age=3600")


def _no_store(response):
    response["Cache-Control"] = "private, no-store"
    return response


@csrf_exempt
@require_POST
def count(request):
    """De antwoorden van de eerste start, één keer per toestel (bezoekers/counts.py).

    Geen cookie en dus geen CSRF-risico: er is niemand ingelogd en het enige
    wat dit doet is een teller ophogen. Klein, gevalideerd tegen vaste lijsten
    en met een limiet per adres.
    """
    edition = Edition.current()
    if not PublicApp.is_open_for(edition):
        raise Http404
    if request.content_type != "application/json":
        return _no_store(HttpResponse(status=415))
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = counts.MAX_BODY + 1
    if not 0 < length <= counts.MAX_BODY:
        return _no_store(HttpResponse(status=413 if length else 400))
    allowed, retry_after = hit(VISITOR_COUNT, visitor_identity(request))
    if not allowed:
        response = HttpResponse(status=429)
        response["Retry-After"] = str(retry_after)
        return _no_store(response)
    try:
        data = json.loads(request.body)
        day_ids = list(content.visible_days(edition).values_list("pk", flat=True))
        answers = counts.clean(data, day_ids)
    except (ValueError, RecursionError, counts.Invalid):
        return _no_store(HttpResponse(status=400))
    counts.add(edition, answers)
    return _no_store(HttpResponse(status=204))


@csrf_exempt
@require_POST
def usage_report(request):
    """Het anonieme gebruik van de app (bezoekers/usage.py): alleen optellingen,
    zonder toestel of adres. Het adres telt alleen even mee voor de limiet."""
    edition = Edition.current()
    if not PublicApp.is_open_for(edition):
        raise Http404
    if request.content_type != "application/json":
        return _no_store(HttpResponse(status=415))
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = usage.MAX_BODY + 1
    if not 0 < length <= usage.MAX_BODY:
        return _no_store(HttpResponse(status=413 if length else 400))
    allowed, retry_after = hit(VISITOR_USAGE, visitor_identity(request))
    if not allowed:
        response = HttpResponse(status=429)
        response["Retry-After"] = str(retry_after)
        return _no_store(response)
    try:
        report = usage.clean(json.loads(request.body))
    except (ValueError, RecursionError):
        return _no_store(HttpResponse(status=400))
    usage.record(edition, report)
    return _no_store(HttpResponse(status=204))


@csrf_exempt
@require_POST
def feedback_submit(request):
    """Wat iemand van een dag vond (bezoekers/feedback.py). Anoniem: er wordt
    niets over het toestel of het adres bewaard; het adres telt alleen even
    mee voor de limiet. Alleen voor een zichtbare dag die open is."""
    edition = Edition.current()
    if not PublicApp.is_open_for(edition):
        raise Http404
    if request.content_type != "application/json":
        return _no_store(HttpResponse(status=415))
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = feedback.MAX_BODY + 1
    if not 0 < length <= feedback.MAX_BODY:
        return _no_store(HttpResponse(status=413 if length else 400))
    allowed, retry_after = hit(VISITOR_FEEDBACK, visitor_identity(request))
    if not allowed:
        response = HttpResponse(status=429)
        response["Retry-After"] = str(retry_after)
        return _no_store(response)
    try:
        data = json.loads(request.body)
        answer = feedback.clean(data, set(content.visible_days(edition).values_list("pk", flat=True)))
    except (ValueError, RecursionError):
        return _no_store(HttpResponse(status=400))
    if answer["day_id"] not in {day.pk for day in feedback.open_days(edition)}:
        # Een bestaande dag, maar (nog) niet open: de app zegt dat het formulier dicht is.
        return _no_store(HttpResponse(status=410))
    if not feedback.room(edition, answer["day_id"]):
        response = HttpResponse(status=429)
        response["Retry-After"] = "3600"
        return _no_store(response)
    feedback.add(edition, answer)
    return _no_store(HttpResponse(status=204))


@csrf_exempt
@require_POST
def lost_submit(request):
    """Iets verloren of gevonden (bezoekers/lost.py). De enige route die
    gegevens van een persoon aanneemt: een naam en een telefoonnummer of
    e-mailadres om terug te bellen. Alleen de organisatie ziet de melding;
    er komt nooit iets van terug op dit adres."""
    edition = Edition.current()
    if not PublicApp.is_open_for(edition):
        raise Http404
    if request.content_type != "application/json":
        return _no_store(HttpResponse(status=415))
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = lost.MAX_BODY + 1
    if not 0 < length <= lost.MAX_BODY:
        return _no_store(HttpResponse(status=413 if length else 400))
    # Eerst kijken of het een melding is: een tikfout telt niet mee voor de
    # limiet, want op het festival delen veel telefoons één adres.
    try:
        report = lost.clean(json.loads(request.body))
    except (ValueError, RecursionError):
        return _no_store(HttpResponse(status=400))
    if not lost.is_open(edition):
        return _no_store(HttpResponse(status=410))
    allowed, retry_after = hit(VISITOR_LOST, visitor_identity(request, ipv6_prefix=48))
    if not allowed:
        response = HttpResponse(status=429)
        response["Retry-After"] = str(retry_after)
        return _no_store(response)
    if not lost.room(edition):
        response = HttpResponse(status=429)
        response["Retry-After"] = "3600"
        return _no_store(response)
    lost.add(edition, report)
    return _no_store(HttpResponse(status=204))


@csrf_exempt
@require_POST
def survey_submit(request):
    """De mini-enquête over het hele festival (bezoekers/survey.py): een
    cijfer en keuzes, anoniem. Alleen na de laatste dag, zolang hij open is."""
    edition = Edition.current()
    if not PublicApp.is_open_for(edition):
        raise Http404
    if request.content_type != "application/json":
        return _no_store(HttpResponse(status=415))
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = survey.MAX_BODY + 1
    if not 0 < length <= survey.MAX_BODY:
        return _no_store(HttpResponse(status=413 if length else 400))
    allowed, retry_after = hit(VISITOR_SURVEY, visitor_identity(request))
    if not allowed:
        response = HttpResponse(status=429)
        response["Retry-After"] = str(retry_after)
        return _no_store(response)
    try:
        answer = survey.clean(json.loads(request.body), survey.farewell(edition))
    except (ValueError, RecursionError):
        return _no_store(HttpResponse(status=400))
    if not survey.is_open(edition):
        # Nog niet (of niet meer) open: de app zegt dat de enquête dicht is.
        return _no_store(HttpResponse(status=410))
    if not survey.room(edition):
        response = HttpResponse(status=429)
        response["Retry-After"] = "3600"
        return _no_store(response)
    survey.add(edition, answer)
    return _no_store(HttpResponse(status=204))


@require_safe
def content_json(request):
    body, etag, _open = content.current()
    # Een CDN of browser mag meerdere of zwakke validators sturen (W/"..",
    # een lijst, *); Django's eigen vergelijking kent ze allemaal. Alleen een
    # 304 telt: op If-Match of If-Unmodified-Since zou Django een 412 geven,
    # en die mag nooit als gedeeld antwoord in een cache belanden.
    response = get_conditional_response(request, etag=etag)
    if response is None or response.status_code != 304:
        response = HttpResponse(body, content_type="application/json; charset=utf-8")
    response["ETag"] = etag
    response["X-Robots-Tag"] = "noindex"
    return _shared(response)


def _first_or_404(queryset):
    found = queryset.first()
    if found is None:
        raise Http404
    return found


def _open_edition():
    edition = Edition.current()
    if not PublicApp.is_open_for(edition):
        raise Http404
    return edition


@require_safe
def map_image(request, image_hash):
    _open_edition()
    site_map = _first_or_404(
        content.visible_map(Edition.current()).filter(image_hash=image_hash)
    )
    return jpeg_response(site_map.image, public=True)


@require_safe
def farewell_image(request, image_hash):
    form = _first_or_404(Farewell.objects.filter(edition=_open_edition(), photo_hash=image_hash))
    return jpeg_response(form.photo, public=True)


@require_safe
def sponsor_image(request, sponsor_id, image_hash):
    # Ook als de app dicht is: de website toont dezelfde logo's.
    edition = Edition.current()
    sponsor = _first_or_404(
        content.visible_sponsor_logos(edition, PublicApp.is_open_for(edition)).filter(
            relation_id=sponsor_id, relation__logo_hash=image_hash
        )
    )
    return jpeg_response(sponsor.data, public=True)


@require_safe
def sponsors_json(request):
    """De sponsoren per categorie, voor koz-festival.nl/sponsors. De website
    haalt dit op en bewaart het zelf een paar minuten."""
    # Het eigen adres, niet dat uit het verzoek: dit antwoord mag in een
    # gedeelde cache en de website vertrouwt alleen logo's van dit adres.
    base = f"https://{settings.VISITOR_HOST or 'app.koz-festival.nl'}"
    response = JsonResponse(
        content.website_payload(Edition.current(), lambda path: base + path),
        json_dumps_params={"ensure_ascii": False},
    )
    response["X-Robots-Tag"] = "noindex"
    return _shared(response, WEBSITE_CACHE)


@require_safe
def day_image(request, day_id, image_hash):
    # Alleen van een dag die in het pakket staat.
    day = _first_or_404(
        content.visible_days(_open_edition()).filter(pk=day_id, visitor_info__image_hash=image_hash)
    )
    return jpeg_response(DayInfo.objects.values_list("image", flat=True).get(event_day=day), public=True)


@require_safe
def act_image(request, act_id, image_hash):
    # Dezelfde regels als het pakket: een foto van een verborgen act, een
    # verborgen dag of een eerdere editie bestaat hier niet.
    listing = _first_or_404(
        content.visible_listings(_open_edition()).filter(
            act_id=act_id, image_hash=image_hash
        )
    )
    return jpeg_response(listing.image, public=True)


def _plain(text, status):
    return HttpResponse(text, content_type="text/plain; charset=utf-8", status=status)


def bad_request(request, exception=None):
    return _plain("Dit verzoek klopt niet.", 400)


def forbidden(request, exception=None):
    return _plain("Dit mag niet.", 403)


def not_found(request, exception=None):
    return _page("bezoekers/publiek/fout.html", {"title": "Niet gevonden"}, status=404)


def server_error(request):
    return _plain("Er ging iets mis. Probeer het zo nog eens.", 500)


# --- Pushmeldingen (bezoekers/push.py) -------------------------------------------------


def visitor_identity(request, ipv6_prefix=64):
    """Het adres voor de limieten op de schrijfroutes. Een IPv6-aansluiting
    krijgt een heel /64-blok, dus tellen we per blok, niet per adres. Waar
    persoonsgegevens binnenkomen tellen we nog grover (/48): wie een heel
    blok huurt, heeft anders duizenden adressen."""
    address = ip_identity(request)
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return f"ip:{address}"
    if parsed.version == 6:
        if parsed.ipv4_mapped:
            return f"ip:{parsed.ipv4_mapped}"
        return f"ip6:{ipaddress.ip_network((parsed, ipv6_prefix), strict=False).network_address}"
    return f"ip:{parsed}"


def _json_post(request, limit_bytes=2048):
    """Leest een klein JSON-verzoek van een telefoon, met een limiet per adres.
    Geeft (data, None) of (None, foutantwoord)."""
    if request.content_type != "application/json":
        return None, _no_store(HttpResponse(status=415))
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = limit_bytes + 1
    if not 0 < length <= limit_bytes:
        return None, _no_store(HttpResponse(status=413 if length else 400))
    allowed, retry_after = hit(VISITOR_PUSH, visitor_identity(request))
    if not allowed:
        response = HttpResponse(status=429)
        response["Retry-After"] = str(retry_after)
        return None, _no_store(response)
    try:
        return json.loads(request.body), None
    except (ValueError, RecursionError):  # ook "[[[[..." diep genest
        return None, _no_store(HttpResponse(status=400))


@csrf_exempt
@require_POST
def push_subscribe(request):
    """Aanmelden of bijwerken: het pushadres, de dagen en de favorieten. Geen
    cookie, dus geen CSRF-risico; het adres van de pushdienst wordt gecontroleerd
    tegen de bekende diensten (uren/push_transport.py)."""
    edition = Edition.current()
    if not PublicApp.is_open_for(edition) or not push_available():
        raise Http404
    data, error = _json_post(request)
    if error:
        return error
    try:
        endpoint, days, acts = push.clean(data, edition)
    except push.Invalid:
        return _no_store(HttpResponse(status=400))
    if not push.subscribe(edition, endpoint, days, acts, visitor_identity(request)):
        response = HttpResponse(status=429)
        response["Retry-After"] = "3600"
        return _no_store(response)
    return _no_store(HttpResponse(status=204))


@csrf_exempt
@require_POST
def push_unsubscribe(request):
    data, error = _json_post(request, limit_bytes=1024)
    if error:
        return error
    endpoint = data.get("endpoint") if isinstance(data, dict) else None
    if not isinstance(endpoint, str) or len(endpoint) > 500:
        return _no_store(HttpResponse(status=400))
    push.unsubscribe(endpoint)
    return _no_store(HttpResponse(status=204))


@require_safe
def push_feed(request):
    """Wat de service worker na een wekker ophaalt. Voor iedereen hetzelfde."""
    edition = Edition.current()
    if not PublicApp.is_open_for(edition):
        raise Http404
    response = JsonResponse(push.feed(edition))
    response["X-Robots-Tag"] = "noindex"
    # Nergens onthouden: na een wekker moet het nieuwste bericht erin staan.
    return _no_store(response)
