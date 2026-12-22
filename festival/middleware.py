"""Grens op de grootte van een verzoek, vóór er iets van wordt ingelezen.

Django leest bij een formulier de hele inhoud in (bestanden gaan naar schijf)
voordat het CSRF-token wordt gecontroleerd. Zonder grens kan iemand zonder
account met een paar grote uploads tegelijk de schijf vullen en alle
werkprocessen bezet houden. Op een eigen server houdt nginx dat tegen; op
Railway staat er niets voor de app, dus doet de app het zelf.

Alleen de routes waar foto's en pdf's binnenkomen mogen groot zijn. Al het
andere is een formulier of een klein importbestand.
"""

from django.conf import settings
from django.http import HttpResponse
from django.urls import Resolver404, resolve

from .files import MAX_FILES_PER_UPLOAD, MAX_IMAGE_BYTES

DEFAULT_LIMIT = 2 * 1024 * 1024
UPLOAD_LIMIT = MAX_FILES_PER_UPLOAD * MAX_IMAGE_BYTES + 1024 * 1024
UPLOAD_ROUTES = frozenset(
    {
        "festival_attachment_add",
        "festival_build_attachment_add",
        "festival_act_attachment_add",
    }
)
# Routes waar precies één afbeelding binnenkomt (in de bezoekersapp: de
# plattegrond, de foto bij een act, de foto na afloop en de menukaart die
# wordt uitgelezen; bij Sponsoring het logo van een sponsor): ruimte voor één
# foto, niet voor tien.
SINGLE_IMAGE_LIMIT = MAX_IMAGE_BYTES + 1024 * 1024
SINGLE_IMAGE_ROUTES = frozenset(
    {
        "bezoekers_map",
        "bezoekers_listing_edit",
        "bezoekers_day_edit",
        "bezoekers_farewell",
        "bezoekers_menu_read",
        "sponsoring_relation_edit",
    }
)
MESSAGE = (
    "Dit is te groot om te versturen. Kies minder of kleinere bestanden en probeer het opnieuw."
)


def limit_for(path, urlconf=None):
    try:
        name = resolve(path, urlconf).url_name
    except Resolver404:
        return DEFAULT_LIMIT
    if name in UPLOAD_ROUTES:
        return UPLOAD_LIMIT
    if name in SINGLE_IMAGE_ROUTES:
        return SINGLE_IMAGE_LIMIT
    return DEFAULT_LIMIT


class RequestSizeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _length(request):
        try:
            return int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            return 0

    @staticmethod
    def _refuse():
        response = HttpResponse(MESSAGE, status=413, content_type="text/plain; charset=utf-8")
        # De rest van de inhoud lezen we niet meer; de verbinding kan daarna
        # niet opnieuw worden gebruikt.
        response["Connection"] = "close"
        return response

    def __call__(self, request):
        if request.method in ("POST", "PUT", "PATCH"):
            # Grote verzoeken alleen van iemand met een sessie: wie niet is
            # ingelogd, kan op geen enkele route iets uploaden, en hoeft dus
            # ook niet tientallen megabytes naar schijf te laten schrijven
            # voordat de inlogcontrole hem weigert. Hier telt alleen of er een
            # sessiecookie is (goedkoop, en genoeg om de meesten te weigeren);
            # of die sessie ook echt bestaat, kijkt ``process_view`` na.
            signed_in = settings.SESSION_COOKIE_NAME in request.COOKIES
            limit = limit_for(request.path_info, getattr(request, "urlconf", None))
            if self._length(request) > (limit if signed_in else DEFAULT_LIMIT):
                return self._refuse()
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        """Een groot verzoek mag alleen van iemand die echt is ingelogd. Een
        verzonnen sessiecookie meesturen is niet genoeg. Dit draait na het
        inlezen van de sessie en vóór de CSRF-controle, die als eerste de
        inhoud leest."""
        if request.method in ("POST", "PUT", "PATCH") and self._length(request) > DEFAULT_LIMIT:
            user = getattr(request, "user", None)
            if user is None or not user.is_authenticated:
                return self._refuse()
        return None
