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
        response["Content-Security-Policy"] = content_security_policy
        # Ook de locatie, alleen op die pagina: "Mijn fiets staat hier" bewaart
        # de plek op de telefoon (bezoekers/static/bezoekers/app.js, parkHere).
        response["Permissions-Policy"] = (
            f"camera=({'self' if camera_allowed or visitor_camera else ''}), "
            f"geolocation=({'self' if visitor_camera else ''}), microphone=(), payment=(), "
            "usb=(), interest-cohort=()"
        )
        response["Cross-Origin-Resource-Policy"] = "same-origin"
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


# Wat bereikbaar blijft zolang het rekeningnummer ontbreekt. Uren staan
# bovenaan: klokken en indienen zijn het enige wat je écht niet kwijt wilt, en
# iemand die bij de poort staat mag daar nooit op stuklopen. De rest — de
# tegoedenpagina, de downloads — wacht tot het is ingevuld.
PAYOUT_EXEMPT_VIEWS = frozenset(
    {
        "dashboard",
        "manual_entry",
        "manual_entry_edit",
        "manual_clock_action",
        "clock_confirm",
        "clock_action",
        "nfc_tap",
        "qr_scan",
        "badge_tap",
        "passkey_manage",
        "welcome",
        "brand_logo",
        "brand_icon",
        "passkey_pairing_create",
        "passkey_pairing_finish",
        "passkey_pairing_claim",
        "passkey_self_revoke",
        "passkey_recovery_request",
        "passkey_recovery_authorize",
        "passkey_registration_options",
        "passkey_registration_complete",
        "passkey_authentication_options",
        "passkey_authentication_complete",
        "notifications_api",
        "notifications_mark_read",
        "push_public_key",
        "push_subscribe",
        "push_unsubscribe",
        "privacy",
        "health",
        "manifest",
        "service_worker",
        "login",
        "logout",
    }
)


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

    Alleen wanneer een beheerder de verplichting heeft aangezet, en nooit voor
    de paden waarop uren binnenkomen.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        name = match.url_name if match else None
        if name in PAYOUT_EXEMPT_VIEWS or (name or "").startswith("kiosk"):
            return None
        if request.path.startswith(("/static/", "/media/")):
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
