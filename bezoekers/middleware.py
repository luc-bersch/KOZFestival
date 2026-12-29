"""Twee adressen, één installatie.

De crew-app en de bezoekersapp draaien in hetzelfde proces, elk op een eigen
hostnaam. Op het bezoekersadres (``VISITOR_HOST``) gelden alleen de routes uit
``bezoekers/urls_public.py``: de inlogpagina, het beheer en alle crew-routes
bestaan daar niet. Andersom bestaan de publieke routes niet op het crew-adres.
De browser houdt beide origins vanzelf gescheiden (cookies, service worker,
pushabonnementen).

Op het bezoekersadres geldt bovendien, voor élk verzoek en vóór de rest van de
app het ziet:

- alleen GET en HEAD. Al het andere krijgt hier een kale 405, zodat een
  anonieme POST nooit bij de CSRF-controle, de domeinlock of het inlezen van
  een upload komt. De enige uitzondering is een POST op ``COUNT_PATH``, de
  tellingen van de eerste start (bezoekers/counts.py): klein, zonder cookie,
  buiten de domeinlock en met een eigen limiet;
- geen cookies. Een meegestuurde sessiecookie van de crew-app wordt genegeerd,
  dus er is hier nooit een ingelogde gebruiker en er wordt nooit een sessie
  opgezocht.
"""

from django.conf import settings
from django.http import HttpResponseNotAllowed
from django.http.request import split_domain_port
from django.utils.cache import cc_delim_re

PUBLIC_URLCONF = "bezoekers.urls_public"
SAFE_METHODS = ("GET", "HEAD")
COUNT_PATH = "/api/telling"
# De enige routes waar een POST mag: de tellingen, het aan- en afmelden voor
# pushmeldingen, de feedback na een dag, de enquête en een melding van iets wat
# verloren of gevonden is, en het anonieme gebruik (bezoekers/usage.py).
# Allemaal klein, zonder cookie en met een eigen limiet.
WRITE_PATHS = frozenset(
    {COUNT_PATH, "/api/push", "/api/push/stop", "/api/feedback", "/api/enquete", "/api/gevonden", "/api/gebruik"}
)


def is_visitor_host(request):
    host = settings.VISITOR_HOST
    if not host:
        return False
    # Dezelfde normalisatie als Django's eigen controle op ALLOWED_HOSTS:
    # kleine letters, zonder poort en zonder punt aan het eind. Anders zou
    # "app.koz-festival.nl." wel door ALLOWED_HOSTS komen maar hier als
    # crew-adres gelden, en stond de inlogpagina op het bezoekersdomein.
    # Alleen de Host-kop telt; X-Forwarded-Host wordt nergens gebruikt.
    domain, _port = split_domain_port(request.META.get("HTTP_HOST", ""))
    return bool(domain) and domain == host


def _private(response):
    response.allow_public_cache = False
    response["Cache-Control"] = "private, no-store"
    return response


class VisitorHostMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.is_visitor_host = is_visitor_host(request)
        if request.is_visitor_host:
            if request.method not in SAFE_METHODS and not (
                request.method == "POST" and request.path_info in WRITE_PATHS
            ):
                return _private(HttpResponseNotAllowed(SAFE_METHODS))
            request.META.pop("HTTP_COOKIE", None)
            request.urlconf = PUBLIC_URLCONF
        response = self.get_response(request)
        if getattr(response, "allow_public_cache", False):
            if (
                not request.is_visitor_host
                or response.cookies
                or response.status_code not in (200, 304)
            ):
                # Alleen het bezoekersadres deelt inhoud met iedereen, en nooit
                # een antwoord dat een cookie zet of een fout is. Komt de vlag
                # toch ergens anders vandaan, dan wint de veilige kant.
                return _private(response)
            # De sessiemiddleware zet "Vary: Cookie" zodra iets naar de
            # gebruiker kijkt. Publieke inhoud hangt niet van een cookie af;
            # met die kop zou een CDN haar per bezoeker apart bewaren.
            vary = [
                value
                for value in cc_delim_re.split(response.get("Vary", ""))
                if value and value.lower() != "cookie"
            ]
            if vary:
                response["Vary"] = ", ".join(vary)
            elif response.has_header("Vary"):
                del response["Vary"]
        return response
