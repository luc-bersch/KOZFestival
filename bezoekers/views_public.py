"""Wat op het bezoekersadres te bereiken is. Alles hier is openbaar en
alleen-lezen: geen login, geen sessie, geen persoonsgegevens.

De pagina's worden zonder de contextprocessors van de crew-app gerenderd; die
verwijzen naar routes die op dit adres niet bestaan.
"""

from django.http import Http404, HttpResponse
from django.template import loader
from django.templatetags.static import static
from django.utils.cache import get_conditional_response
from django.views.decorators.http import require_safe

from festival.models import Edition

from . import content
from .images import jpeg_response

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


@require_safe
def index(request):
    edition = Edition.current()
    return _shared(_page("bezoekers/publiek/index.html", {"edition": edition}))


@require_safe
def content_json(request):
    body, etag = content.current()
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


@require_safe
def map_image(request, image_hash):
    site_map = _first_or_404(
        content.visible_map(Edition.current()).filter(image_hash=image_hash)
    )
    return jpeg_response(site_map.image, public=True)


@require_safe
def act_image(request, act_id, image_hash):
    # Dezelfde regels als het pakket: een foto van een verborgen act, een
    # verborgen dag of een eerdere editie bestaat hier niet.
    listing = _first_or_404(
        content.visible_listings(Edition.current()).filter(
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
