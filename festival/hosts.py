"""Het adres van de crew-app verhuizen zonder iets kapot te maken.

De crew-app draaide eerst op het Railway-adres en staat nu op een eigen domein
(``CREW_HOST``, crew.koz-festival.nl). Op de oude adressen (``CREW_OLD_HOSTS``)
staan NFC-stickers, kiosk-QR's, bladwijzers en geïnstalleerde apps. Die
verzoeken gaan met een permanente doorverwijzing naar hetzelfde pad op het
nieuwe adres, met de zoekparameters erbij: een sticker-tap blijft zo werken.

GET en HEAD krijgen een 301; al het andere een 308, zodat de browser de methode
en de inhoud behoudt. Er wordt op het oude adres niets gelezen of opgeslagen:
geen sessie, geen cookie, geen formulier.
"""

from django.conf import settings
from django.http import HttpResponsePermanentRedirect
from django.http.request import split_domain_port


class PermanentRedirectKeepMethod(HttpResponsePermanentRedirect):
    status_code = 308


class CrewHostRedirectMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if settings.CREW_HOST and settings.CREW_OLD_HOSTS:
            # Dezelfde normalisatie als bezoekers/middleware.py; alleen de
            # Host-kop telt, X-Forwarded-Host nooit.
            domain, _port = split_domain_port(request.META.get("HTTP_HOST", ""))
            if domain and domain in settings.CREW_OLD_HOSTS:
                target = f"https://{settings.CREW_HOST}{request.get_full_path()}"
                cls = (
                    HttpResponsePermanentRedirect
                    if request.method in ("GET", "HEAD")
                    else PermanentRedirectKeepMethod
                )
                response = cls(target)
                response["Cache-Control"] = "no-store"
                return response
        return self.get_response(request)
