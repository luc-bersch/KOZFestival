"""Backstage: de schermen van de organisatie op een eigen adres.

De crew-app (``CREW_HOST``) is voor vrijwilligers: uren en de checklists van
bouw en breek. Wat alleen de organisatie aangaat (de taken van vooraf en na
afloop, sponsoring, vrijkaarten, contacten, besluiten, draaiboek, bands, het
beheer van de bezoekersapp, Inrichting) staat op
``BACKSTAGE_HOST``, bijvoorbeeld backstage.koz-festival.nl. Het is dezelfde
installatie en dezelfde database; elk adres toont alleen zijn eigen schermen.
Zonder ``BACKSTAGE_HOST`` verandert er niets.

**Welk scherm waar.** ``side()`` beslist op het pad. Een pad van Backstage
bestaat op het crew-adres niet: wie is ingelogd gaat via de overstap naar
Backstage, wie dat niet is naar de inlogpagina. Andersom gaat een pad van de
crew-app op Backstage naar het crew-adres.

**Inloggen gebeurt alleen op het crew-adres**, zodat er één plek is met de
inloglimieten. Beheer (uren, accounts, uitbetalen), Vergoedingen en de
controlerondes staan op Backstage. Ze vragen een bevestiging met een toestel;
dat kan daar omdat de passkeys voor het gedeelde domein gelden
(``PASSKEY_RP_ID`` = koz-festival.nl, ``PASSKEY_ORIGINS`` met beide adressen).
Die bevestiging geldt per adres: wie op Backstage iets beheert, bevestigt daar.

**De overstap** deelt geen cookie: een sessiecookie voor heel
koz-festival.nl zou ook naar de publiekssite en elk ander subdomein gaan. In
plaats daarvan:

1. Backstage zet in de browser een eigen, willekeurig cookie (``state_cookie``)
   en stuurt naar het crew-adres, met alleen de hash daarvan.
2. Het crew-adres (waar je bent ingelogd, of eerst inlogt) maakt een
   ondertekend kaartje met die hash erin en legt het vast (``HandoffNonce``).
   Het geldt één minuut, wordt alleen gemaakt voor een actief account dat op
   Backstage iets te zoeken heeft, en vervalt als het wachtwoord verandert.
3. Backstage streept het kaartje af bij de eerste aankomst, wat de uitkomst
   ook is, en wisselt het alleen in de browser met het cookie van stap 1 in
   voor een eigen sessie. Een kaartje dat uitlekt (een logregel, een
   meekijker) is elders dus niets waard, en niemand kan een ander ongemerkt
   onder zijn eigen account laten werken.

**De sessie op Backstage hangt aan die op het crew-adres** (``LINK_KEY``): ze
leeft zolang de sessie bestaat waarmee het kaartje is gemaakt. Afmelden op het
crew-adres, daar als iemand anders inloggen, een ander wachtwoord of een
verlopen sessie beëindigt dus ook Backstage; wie nog is ingelogd, stapt bij de
volgende klik vanzelf opnieuw over. Afmelden op Backstage meldt ook het
crew-adres af. De bevestiging met een toestel gaat niet mee: die doe je op
Backstage opnieuw.
"""

import hashlib
import secrets
from datetime import timedelta
from urllib.parse import quote, urlencode

from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model, login
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.decorators import login_required
from django.contrib.auth.signals import user_logged_out
from django.contrib.sessions.models import Session
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.dispatch import receiver
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.http.request import split_domain_port
from django.shortcuts import render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from uren.audit import record_event

from .access import can_see_bands, can_see_design, can_see_media, is_org_member
from .models import HandoffNonce

# Wat op Backstage staat. Alles daarbuiten is van de crew-app.
BACKSTAGE_PREFIXES = (
    "/beheer/",
    "/controle/",
    "/organisatie/backstage/",
    "/organisatie/taken/",
    "/organisatie/activiteiten/",
    "/organisatie/sponsoring/",
    "/organisatie/vrijkaarten/",
    "/organisatie/contacten/",
    "/organisatie/besluiten/",
    "/organisatie/vergaderingen/",
    "/organisatie/draaiboek/",
    "/organisatie/bands/",
    "/organisatie/vormgeving/",
    "/organisatie/bezoekers/",
    "/organisatie/inrichting/",
    "/organisatie/vraag/",
)
# Mijn week van de organisatie: alleen dit ene pad, niet alles eronder.
BACKSTAGE_EXACT = ("/organisatie/",)
# Checklists voor bouw en breek: de organisatie zet ze klaar op Backstage, de
# crew vinkt af in de crew-app. Het zijn dezelfde schermen op beide adressen;
# aanpassen kan alleen op Backstage (festival/views_build.py).
# Ook de shots voor fotografen (festival/views_media.py): wie alleen de module
# Media heeft, komt niet op Backstage.
MEDIA_PREFIX = "/organisatie/media/"
BOTH_PREFIXES = ("/organisatie/opbouw/", MEDIA_PREFIX)
# Schermen die een bevestiging met een toestel vragen. Ze staan alleen op
# Backstage als de passkeys daar ook werken (PASSKEY_RP_ID = het gedeelde
# domein, ``covers``); anders blijven ze op het crew-adres. Zo maakt het niet
# uit of de code of de variabele eerst verandert.
PASSKEY_PREFIXES = (
    "/beheer/",
    "/controle/",
    "/organisatie/inrichting/vergoedingen/",
    # Berichten aan alle bezoekers vragen het toestel van wie er een heeft (M3).
    "/organisatie/bezoekers/meldingen/",
    "/organisatie/bezoekers/app/",
)
# Bestaat op beide adressen: bestanden, de overstap zelf, afmelden, de
# onderdelen van de geïnstalleerde app en de gelezen-vinkjes van meldingen.
SHARED_PREFIXES = (
    "/static/",
    "/overstap/",
    "/uitloggen/",
    "/healthz",
    "/status/versie/",
    "/manifest.webmanifest",
    "/service-worker.js",
    "/merk/",
    "/offline/",
    "/api/meldingen/",
    # De bevestiging met een toestel bij een beheeractie, op beide adressen.
    "/api/passkeys/bevestiging/",
)
HOME = "/organisatie/sponsoring/"
CHECK_PREFIX = "/controle/"
CHECK_HOME = "/controle/rondes/starten/"
# Het startscherm met alle onderdelen; daar wijst het logo en de knop Start heen.
START = "/organisatie/backstage/"
BANDS_HOME = "/organisatie/bands/"
DESIGN_HOME = "/organisatie/vormgeving/"
NAME = "KOZ Backstage"

SALT = "festival.backstage.overstap"
TICKET_SECONDS = 60
LINK_KEY = "overstap_crewsessie"
STATE_SECONDS = 600


def state_cookie():
    """De naam van het cookie van stap 1. Met ``__Host-`` neemt de browser het
    alleen aan van dit adres zelf, over https: een ander subdomein van
    koz-festival.nl kan het dan niet voor Backstage klaarzetten. Zonder https
    (ontwikkelen) kent de browser dat voorvoegsel niet."""
    return "__Host-overstap" if settings.SESSION_COOKIE_SECURE else "overstap"


def enabled():
    return bool(settings.BACKSTAGE_HOST)


def covers(address):
    """Geldt een passkey voor ``address`` op het crew-adres, en met Backstage
    ook daar? Dat is zo voor het crew-adres zelf (zonder Backstage) en voor
    het gedeelde domein erboven (koz-festival.nl). Het moet een domein zijn
    dat je kunt registreren: een browser weigert ``nl`` of ``up.railway.app``."""
    hosts = [h for h in (settings.CREW_HOST, settings.BACKSTAGE_HOST) if h]
    if not hosts or "." not in (address or ""):
        return False
    return all(host == address or host.endswith("." + address) for host in hosts)


def passkey_domain():
    """Wat PASSKEY_RP_ID moet zijn: met Backstage het gedeelde domein."""
    if settings.BACKSTAGE_HOST and settings.CREW_HOST.count(".") >= 2:
        return settings.CREW_HOST.split(".", 1)[1]
    return settings.CREW_HOST


def _controller(user):
    return bool(getattr(user, "is_controller", False)) and user.is_active_operator


def may_enter(user):
    """Wie op Backstage iets te zoeken heeft: de organisatie (beheerders horen
    daar altijd bij), wie de module Bands heeft en wie aanwezigheid
    controleert, en de vormgever (module Vormgeving). Elk scherm controleert
    daarna zelf zijn eigen recht."""
    return is_org_member(user) or can_see_bands(user) or can_see_design(user) or _controller(user)


def home_for(user):
    if is_org_member(user):
        return HOME
    if can_see_bands(user):
        return BANDS_HOME
    return DESIGN_HOME if can_see_design(user) else CHECK_HOME


def path_for(user, path):
    """Waar de overstap mag uitkomen voor wie niet bij de organisatie hoort:
    alleen bij de schermen die hij mag zien, anders bij zijn eigen begin."""
    if is_org_member(user):
        return path
    if path.startswith(DESIGN_HOME) and can_see_design(user):
        return path
    if path.startswith(BANDS_HOME) and can_see_bands(user):
        return path
    if path.startswith(CHECK_PREFIX) and _controller(user):
        return path
    if path.startswith(MEDIA_PREFIX):
        return path if can_see_media(user) else home_for(user)
    if path.startswith(BOTH_PREFIXES):
        return path
    return home_for(user)


def side(path):
    """``"backstage"``, ``"crew"`` of ``"shared"`` voor dit pad."""
    if path.startswith(SHARED_PREFIXES) or path.startswith(BOTH_PREFIXES):
        return "shared"
    if path in BACKSTAGE_EXACT:
        return "backstage"
    if path.startswith(PASSKEY_PREFIXES) and not covers(settings.PASSKEY_RP_ID):
        return "crew"
    if path.startswith(BACKSTAGE_PREFIXES):
        return "backstage"
    return "crew"


def exists_on_backstage(path):
    """Mag de overstap hier uitkomen? Een scherm van Backstage zelf, of een
    checklist (die staat op beide adressen)."""
    bare = path.split("?", 1)[0].split("#", 1)[0]
    return side(bare) == "backstage" or bare.startswith(BOTH_PREFIXES)


def _local_path(value, fallback):
    """Alleen een pad binnen de app; nooit een ander adres."""
    value = value or ""
    if value.startswith("/") and url_has_allowed_host_and_scheme(value, allowed_hosts=None):
        return value
    return fallback


def _redirect(url, request=None):
    """Naar ``url``. Een htmx-verzoek kan een doorverwijzing naar een ander
    adres niet volgen; dat krijgt de opdracht om de hele pagina te wisselen."""
    if request is not None and request.headers.get("HX-Request"):
        response = HttpResponse(status=204)
        response["HX-Redirect"] = url
    else:
        response = HttpResponseRedirect(url)
    response["Cache-Control"] = "no-store"
    return response


class BackstageMiddleware:
    """Houdt de twee adressen uit elkaar. Staat ná de inlogcontrole, zodat
    bekend is wie het verzoek doet."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.on_backstage = False
        if not enabled() or getattr(request, "is_visitor_host", False):
            return self.get_response(request)
        # Alleen de Host-kop telt, net als bij de bezoekersapp.
        domain, _port = split_domain_port(request.META.get("HTTP_HOST", ""))
        request.on_backstage = domain == settings.BACKSTAGE_HOST
        if request.on_backstage:
            _drop_orphan_session(request)
        elif request.user.is_authenticated and request.session.get(LINK_KEY):
            # Een sessie van Backstage hoort alleen daar. Wie haar cookie op
            # het crew-adres aanbiedt (overgenomen van een gedeelde computer),
            # is niemand: anders overleefde ze het afmelden op het crew-adres
            # en gaf ze daar ook nog een nieuw kaartje voor Backstage.
            request.session.flush()
            request.user = AnonymousUser()
        # path_info: het pad waarop Django de route zoekt.
        path_info = request.path_info
        where = side(path_info)
        if where == "shared":
            return self.get_response(request)
        crew = f"https://{settings.CREW_HOST}"
        if request.on_backstage:
            if path_info == "/":
                return _redirect(home_for(request.user) if request.user.is_authenticated else HOME)
            if path_info == "/inloggen/":
                # Inloggen kan alleen op het crew-adres; daarna terug hierheen.
                return _begin(request, _local_path(request.GET.get("next"), HOME))
            if where == "crew":
                # Een formulier gaat niet mee naar een ander adres: de pagina wel.
                path = request.get_full_path() if request.method in ("GET", "HEAD") else request.path
                return _redirect(crew + path, request)
            return self.get_response(request)
        if where == "backstage":
            # Dit scherm bestaat hier niet. Op Backstage volgt, als dat nodig
            # is, vanzelf de overstap.
            path = request.get_full_path() if request.method in ("GET", "HEAD") else request.path
            return _redirect(f"https://{settings.BACKSTAGE_HOST}{path}", request)
        return self.get_response(request)


def _crew_session_alive(key):
    return bool(key) and Session.objects.filter(session_key=key, expire_date__gt=timezone.now()).exists()


def _drop_orphan_session(request):
    """Een sessie op Backstage leeft alleen zolang de sessie op het crew-adres
    bestaat waarmee ze is gemaakt. Is die weg (afgemeld, een ander ingelogd,
    wachtwoord veranderd, verlopen), dan is dit verzoek van niemand meer."""
    if not request.user.is_authenticated:
        return
    if _crew_session_alive(request.session.get(LINK_KEY)):
        return
    request.session.flush()
    request.user = AnonymousUser()


def _state_hash(state):
    return hashlib.sha256(state.encode()).hexdigest()


def _begin(request, path):
    """Stap 1, op Backstage: het cookie zetten en naar het crew-adres."""
    state = secrets.token_urlsafe(24)
    query = urlencode({"pad": path, "s": _state_hash(state)})
    response = _redirect(f"https://{settings.CREW_HOST}/overstap/?{query}", request)
    response.set_cookie(
        state_cookie(),
        state,
        max_age=STATE_SECONDS,
        secure=settings.SESSION_COOKIE_SECURE,
        httponly=True,
        samesite="Lax",
    )
    return response


@never_cache
@require_GET
@login_required
def handoff(request):
    """Stap 2, op het crew-adres: maakt het kaartje en stuurt terug."""
    if not enabled() or request.on_backstage:
        raise Http404
    path = _local_path(request.GET.get("pad"), HOME)
    if not exists_on_backstage(path):
        path = HOME
    state_hash = request.GET.get("s", "")
    if len(state_hash) != 64 or not all(ch in "0123456789abcdef" for ch in state_hash):
        # Zonder cookie van Backstage geen kaartje: daar opnieuw beginnen.
        return _redirect(f"https://{settings.BACKSTAGE_HOST}{path}")
    if not may_enter(request.user):
        raise PermissionDenied
    if request.headers.get("X-Dialog"):
        # Een dialoogverzoek krijgt doorverwijzingen als leesbare kop terug
        # (DialogRedirectMiddleware); het kaartje hoort alleen in de adresbalk.
        raise PermissionDenied
    path = path_for(request.user, path)
    nonce = secrets.token_urlsafe(24)
    HandoffNonce.objects.filter(created_at__lt=timezone.now() - timedelta(hours=1)).delete()
    HandoffNonce.objects.create(nonce=nonce, session_key=request.session.session_key)
    ticket = signing.dumps(
        {
            "u": request.user.pk,
            "h": request.user.get_session_auth_hash(),
            "p": path,
            "n": nonce,
            "s": state_hash,
        },
        salt=SALT,
        compress=True,
    )
    return _redirect(f"https://{settings.BACKSTAGE_HOST}/overstap/aankomst/?t={quote(ticket)}")


def _refused(request):
    """Een kaartje dat niet (meer) geldt. Geen doorverwijzing terug: dat kan
    een lus worden. De link begint de overstap opnieuw."""
    response = render(
        request,
        "festival/overstap_mislukt.html",
        {"hide_navigation": True, "retry_url": "/", "crew_url": f"https://{settings.CREW_HOST}/"},
        status=403,
    )
    response["Cache-Control"] = "no-store"
    response.delete_cookie(state_cookie())
    return response


@never_cache
@require_GET
def arrive(request):
    """Stap 3, op Backstage: wisselt het kaartje in voor een eigen sessie."""
    if not enabled() or not request.on_backstage:
        raise Http404
    try:
        data = signing.loads(request.GET.get("t", ""), salt=SALT, max_age=TICKET_SECONDS)
        user_id, auth_hash, path, nonce, state_hash = (data[key] for key in ("u", "h", "p", "n", "s"))
    except (signing.BadSignature, KeyError, TypeError):
        return _refused(request)
    if not all(isinstance(value, str) for value in (auth_hash, path, nonce, state_hash)) or len(nonce) > 64:
        return _refused(request)
    # Afstrepen vóór elke andere controle: wat er hierna ook misgaat, dit
    # kaartje werkt nergens meer. De database laat maar één verzoek winnen.
    if not HandoffNonce.objects.filter(nonce=nonce, used=False).update(used=True):
        return _refused(request)
    crew_session = HandoffNonce.objects.filter(nonce=nonce).values_list("session_key", flat=True).first()
    # Alleen de browser die de overstap begon, heeft het cookie.
    state = request.COOKIES.get(state_cookie(), "")
    if not state or not constant_time_compare(_state_hash(state), state_hash):
        return _refused(request)
    user = get_user_model().objects.filter(pk=user_id).first()
    if (
        user is None
        or not user.is_active
        or not may_enter(user)
        or not constant_time_compare(auth_hash, user.get_session_auth_hash())
    ):
        return _refused(request)
    # De sessie op het crew-adres moet er nog zijn, en van dit account.
    source = Session.objects.filter(session_key=crew_session, expire_date__gt=timezone.now()).first()
    if source is None or str(source.get_decoded().get(SESSION_KEY)) != str(user.pk):
        return _refused(request)
    login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])
    request.session[LINK_KEY] = crew_session
    record_event("festival.backstage_entered", actor=user, target=user)
    safe = _local_path(path, HOME)
    response = _redirect(safe if exists_on_backstage(safe) else home_for(user))
    response.delete_cookie(state_cookie())
    return response


@receiver(user_logged_out)
def end_linked_sessions(sender, request, user, **kwargs):
    """Afmelden op Backstage meldt ook het crew-adres af. Andersom hoeft hier
    niets: zonder de sessie op het crew-adres geldt die op Backstage niet meer
    (``_drop_orphan_session``)."""
    session = getattr(request, "session", None)
    key = session.get(LINK_KEY) if session is not None else None
    if key:
        Session.objects.filter(session_key=key).delete()


def context(request):
    """Voor de menu's: staat Backstage aan, en zijn we daar nu?"""
    on_backstage = bool(getattr(request, "on_backstage", False))
    values = {"backstage_enabled": enabled(), "on_backstage": on_backstage}
    if enabled():
        values["crew_url"] = f"https://{settings.CREW_HOST}/"
        values["backstage_url"] = f"https://{settings.BACKSTAGE_HOST}{HOME}"
        values["backstage_bands_url"] = f"https://{settings.BACKSTAGE_HOST}{BANDS_HOME}"
        values["backstage_design_url"] = f"https://{settings.BACKSTAGE_HOST}{DESIGN_HOME}"
        values["backstage_origin"] = f"https://{settings.BACKSTAGE_HOST}"
        # Voor de links naar Beheer en Controle in de crew-app.
        if covers(settings.PASSKEY_RP_ID) and not on_backstage:
            values["admin_origin"] = values["backstage_origin"]
    if on_backstage:
        values["platform_name"] = NAME
        user = getattr(request, "user", None)
        signed_in = user is not None and user.is_authenticated
        values["home_url"] = (START if is_org_member(user) else home_for(user)) if signed_in else HOME
    return values
