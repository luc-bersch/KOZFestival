from contextvars import ContextVar
from ipaddress import ip_address, ip_network

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from django.utils.cache import add_never_cache_headers

from .models import PayoutAccount


current_request = ContextVar("current_request", default=None)


def _camera_scanner_allowed(request):
    match = getattr(request, "resolver_match", None)
    user = getattr(request, "user", None)
    return bool(
        match
        and match.url_name == "dashboard"
        and user
        and user.is_authenticated
        and user.is_volunteer
    )


def _allow_scanner_sources(policy):
    directives = []
    worker_directive_found = False
    image_directive_found = False
    for raw_directive in policy.split(";"):
        directive = raw_directive.strip()
        if not directive:
            continue
        if directive.startswith("worker-src "):
            worker_directive_found = True
            values = directive.split()
            if "blob:" not in values:
                values.append("blob:")
            directive = " ".join(values)
        elif directive.startswith("img-src "):
            image_directive_found = True
            values = directive.split()
            if "blob:" not in values:
                values.append("blob:")
            directive = " ".join(values)
        directives.append(directive)
    if not worker_directive_found:
        directives.append("worker-src 'self' blob:")
    if not image_directive_found:
        directives.append("img-src 'self' data: blob:")
    return "; ".join(directives)


def _allow_media_origin(policy, origin):
    """C12: op de fotopagina mag de browser naar de bucket uploaden
    (connect-src, alleen die ene herkomst) en een gekozen filmpje lokaal
    openen voor het voorbeeldplaatje (media-src blob:). Bekijken gaat via een
    doorverwijzing in een nieuw tabblad en heeft hier niets nodig."""
    extra = {"connect-src": origin, "media-src": "blob:"}
    directives = []
    found = set()
    for raw_directive in policy.split(";"):
        directive = raw_directive.strip()
        if not directive:
            continue
        name = directive.split()[0]
        if name in extra:
            found.add(name)
            if extra[name] not in directive.split():
                directive = f"{directive} {extra[name]}"
        directives.append(directive)
    for name, value in extra.items():
        if name not in found:
            directives.append(f"{name} 'self' {value}")
    return "; ".join(directives)


class SecurityHeadersMiddleware:
    """Headers not currently supplied by Django's SecurityMiddleware."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        camera_allowed = _camera_scanner_allowed(request)
        content_security_policy = settings.CONTENT_SECURITY_POLICY
        # De bezoekersapp scant de QR-borden van de speurtocht met de camera
        # (bezoekers/static/bezoekers/kids.js); alleen op haar eigen pagina.
        match = getattr(request, "resolver_match", None)
        visitor_camera = bool(
            getattr(request, "is_visitor_host", False) and match and match.url_name == "pub_index"
        )
        if camera_allowed or visitor_camera:
            content_security_policy = _allow_scanner_sources(content_security_policy)
        if match and match.url_name == "build_photos":
            from .media_store import origin

            media_origin = origin()
            if media_origin:
                content_security_policy = _allow_media_origin(content_security_policy, media_origin)
        response["Content-Security-Policy"] = content_security_policy
        # Ook de locatie, alleen op die pagina: "Mijn fiets staat hier" bewaart
        # de plek op de telefoon (bezoekers/static/bezoekers/app.js, parkHere).
        response["Permissions-Policy"] = (
            f"camera=({'self' if camera_allowed or visitor_camera else ''}), "
            f"geolocation=({'self' if visitor_camera else ''}), "
            # De microfoon alleen op de pagina van een vergadering, voor de
            # opname (festival/static/festival/opname.js).
            f"microphone=({'self' if match and match.url_name == 'festival_meeting' else ''}), payment=(), "
            "usb=(), interest-cohort=()"
        )
        # Sponsorlogo's staan ook op koz-festival.nl (WordPress haalt de lijst
        # uit /api/sponsoren.json); alleen dat ene plaatje mag een andere site
        # tonen. Het is al openbaar en draagt geen gegevens van een bezoeker.
        shared_image = (
            match and match.url_name == "pub_sponsor_image" and response.status_code in (200, 304)
        )
        response["Cross-Origin-Resource-Policy"] = "cross-origin" if shared_image else "same-origin"
        response["X-Permitted-Cross-Domain-Policies"] = "none"
        # Downloads, redirects en fouten kunnen ook persoons- of tokengegevens
        # bevatten. Alleen expliciet publieke infrastructuur blijft cachebaar.
        match = getattr(request, "resolver_match", None)
        public = match and match.url_name in {"assetlinks", "manifest", "service_worker", "health"}
        # Het logo en de pictogrammen staan op elke pagina en zijn van niemand
        # geheim; hun adres draagt een versie. Zonder dit haalde elke
        # paginaweergave ze opnieuw op.
        if match and match.url_name in {"brand_logo", "brand_icon"} and response.status_code in (200, 304):
            public = True
        # De agendalink zet zelf "private, max-age=900": de agenda-app mag hem
        # even bewaren, een gedeelde cache niet (festival/views_agenda.py).
        if match and match.url_name == "calendar_feed" and response.status_code == 200:
            public = True
        static = request.path_info.startswith(settings.STATIC_URL) and response.status_code == 200
        # Publieke inhoud van de bezoekersapp zet zelf een Cache-Control en
        # meldt dat met ``allow_public_cache`` (bezoekers/views_public.py).
        shared = getattr(response, "allow_public_cache", False)
        if not public and not static and not shared:
            add_never_cache_headers(response)
        return response


class TrustedProxyHeadersMiddleware:
    """Accept forwarded headers only from explicitly configured proxy addresses."""

    forwarded_headers = (
        "HTTP_X_FORWARDED_FOR",
        "HTTP_X_FORWARDED_HOST",
        "HTTP_X_FORWARDED_PORT",
        "HTTP_X_FORWARDED_PROTO",
    )

    def __init__(self, get_response):
        self.get_response = get_response
        self.networks = tuple(
            ip_network(value, strict=False) for value in settings.TRUSTED_PROXY_IPS
        )

    def __call__(self, request):
        trusted = False
        if settings.TRUST_PROXY_HEADERS:
            try:
                remote = ip_address(request.META.get("REMOTE_ADDR", ""))
                trusted = any(remote in network for network in self.networks)
            except ValueError:
                trusted = False
        request.feestbouwers_trusted_proxy = trusted
        client_header = settings.CLIENT_IP_META
        if not trusted:
            if client_header:
                request.META.pop(client_header, None)
            for header in self.forwarded_headers:
                request.META.pop(header, None)
        return self.get_response(request)


class AuditContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = current_request.set(request)
        try:
            return self.get_response(request)
        finally:
            current_request.reset(token)


def request_ip(request):
    if getattr(request, "feestbouwers_trusted_proxy", False):
        # Sommige hosters (Railway) zetten het adres van de bezoeker in een
        # eigen kop en overschrijven wat de bezoeker daar zelf in stuurt. In
        # X-Forwarded-For staat daar als laatste het adres van hun eigen rand,
        # zodat anders iedereen hetzelfde adres lijkt te hebben.
        if settings.CLIENT_IP_META:
            try:
                return str(ip_address(request.META.get(settings.CLIENT_IP_META, "").strip()))
            except ValueError:
                pass  # ontbreekt of is geen adres: val terug op de keten
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            # A reverse proxy appends the real peer to any client-supplied
            # values. The final address therefore cannot be forged by the
            # originating client.
            return forwarded.split(",")[-1].strip() or None
    return request.META.get("REMOTE_ADDR") or None


# Wat wacht tot het rekeningnummer is ingevuld: alleen de pagina's over geld
# van de vrijwilliger zelf. De rest (Start, klokken, uren, activiteiten,
# checklists) blijft gewoon open; Start en Klokken tonen een melding om het in
# te vullen.
# Eerder ging het andersom en werd een nieuwe vrijwilliger na het inloggen
# meteen weggestuurd, ook van Start.
PAYOUT_BLOCKED_VIEWS = frozenset({"credits", "own_credits_export", "own_hours_export"})


def payout_account_missing(user):
    """Moet deze vrijwilliger nog een rekeningnummer invullen?

    Buiten schot blijven: wie is uitgesloten van tegoeden — dat vinkje is de
    ontsnapping voor wie geen geld aanneemt — en wie alleen met een pasje
    werkt, want die kan niet inloggen en dus niets invullen. Een beheerder
    wordt nooit weggestuurd: die zou anders van de pagina worden geleid waar de
    schakelaar staat.
    """
    from .models import PlatformSettings

    if not getattr(user, "is_authenticated", False):
        return False
    if not user.is_volunteer or user.is_admin:
        return False
    if not user.is_active_operator:
        return False
    if user.credits_excluded or user.badge_only:
        return False
    if not PlatformSettings.current().payout_account_required:
        return False
    return not PayoutAccount.objects.filter(user=user).exists()


class PayoutAccountRequiredMiddleware:
    """Leidt naar het invulformulier zolang het rekeningnummer ontbreekt.

    Alleen wanneer een beheerder de verplichting heeft aangezet, en alleen
    voor de eigen tegoeden en downloads (PAYOUT_BLOCKED_VIEWS).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if not match or match.url_name not in PAYOUT_BLOCKED_VIEWS:
            return None
        if not payout_account_missing(getattr(request, "user", None)):
            return None
        messages.warning(
            request,
            "Vul eerst je rekeningnummer in. Klokken en uren indienen blijven "
            "gewoon werken.",
        )
        return redirect("passkey_manage")


class DialogRedirectMiddleware:
    """Een formulier in de dialoog van ui.js mag na opslaan niet zelf de
    redirect volgen: fetch zou de volgende pagina dan al ophalen en de
    melding ("Dienst opgeslagen") daar verbruiken. Bij de kop ``X-Dialog``
    wordt een redirect daarom een lege 204 met de bestemming in
    ``X-Location``; het script navigeert er zelf heen.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (
            request.headers.get("X-Dialog") == "1"
            and response.status_code in (301, 302, 303)
            and response.has_header("Location")
        ):
            from django.http import HttpResponse

            replacement = HttpResponse(status=204)
            replacement["X-Location"] = response["Location"]
            for header in ("Cache-Control",):
                if response.has_header(header):
                    replacement[header] = response[header]
            replacement.cookies = response.cookies
            return replacement
        return response
