"""Wat op het bezoekersadres te bereiken is. Alles hier is openbaar en
alleen-lezen: geen login, geen sessie, geen persoonsgegevens.

De pagina's worden zonder de contextprocessors van de crew-app gerenderd; die
verwijzen naar routes die op dit adres niet bestaan.
"""

import hashlib
import json

from django.http import Http404, HttpResponse, JsonResponse
from django.template import loader
from django.templatetags.static import static
from django.utils.cache import get_conditional_response
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_safe

from festival.models import Edition
from uren.rate_limits import VISITOR_COUNT, hit, ip_identity

from . import content, counts
from .images import jpeg_response
from .models import PublicApp

# De bestanden die de telefoon bij de eerste keer bewaart, zodat de app daarna
# zonder netwerk opent (zie sw.js). Allemaal met een hash in de naam.
APP_ASSETS = (
    "bezoekers/app.css",
    "bezoekers/app.js",
    "bezoekers/kids.css",
    "bezoekers/kids.js",
    "bezoekers/icon-192.png",
    "bezoekers/icon-512.png",
    "uren/fonts/rubik-latin-variable.woff2",
)

# Kort, zodat een gewijzigde tijd snel bij iedereen staat; een CDN vangt in
# die minuut alle verzoeken op.
CONTENT_CACHE = "public, max-age=60"


def _page(template, context=None, status=200):
    body = loader.render_to_string(
        template, {"stylesheet": static("bezoekers/publiek.css"), **(context or {})}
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
        "kids_css": static("bezoekers/kids.css"),
        "kids_js": static("bezoekers/kids.js"),
        "icon": static("bezoekers/icon-192.png"),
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
        {"version": version, "assets": json.dumps(["/", "/manifest.webmanifest", *assets])},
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
    allowed, retry_after = hit(VISITOR_COUNT, f"ip:{ip_identity(request)}")
    if not allowed:
        response = HttpResponse(status=429)
        response["Retry-After"] = str(retry_after)
        return _no_store(response)
    try:
        data = json.loads(request.body)
        day_ids = list(content.visible_days(edition).values_list("pk", flat=True))
        answers = counts.clean(data, day_ids)
    except (ValueError, counts.Invalid):
        return _no_store(HttpResponse(status=400))
    counts.add(edition, answers)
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
