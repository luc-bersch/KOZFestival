import hashlib
import hmac
import time
from dataclasses import dataclass

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import render

from .middleware import request_ip
from .models import RequestRateLimit


@dataclass(frozen=True)
class RateLimit:
    """Een venster met een grens die pas bij gebruik uit de instellingen komt.

    De grens werd eerder op importmoment ingevroren. Dat werkte in productie --
    een gewijzigde ``.env`` gaat toch pas na een herstart in -- maar maakte de
    limieten onbereikbaar voor ``override_settings`` en daarmee onbewijsbaar in
    tests.
    """

    scope: str
    setting: str
    window_seconds: int

    @property
    def limit(self):
        return int(getattr(settings, self.setting))


LOGIN_IP = RateLimit("login_ip", "RATE_LIMIT_LOGIN_IP", 300)
# Mislukte pogingen voor één account tellen per IP-adres (S-13). Wie een
# gebruikersnaam kent, kon met tien foute wachtwoorden dat account voor
# iedereen een kwartier dichtzetten. Nu blokkeert die alleen het eigen adres. De
# ruime totaalgrens per account vangt raden vanaf veel adressen tegelijk op.
LOGIN_ACCOUNT = RateLimit("login_account_ip", "RATE_LIMIT_LOGIN_ACCOUNT", 900)
LOGIN_ACCOUNT_TOTAL = RateLimit("login_account", "RATE_LIMIT_LOGIN_ACCOUNT_TOTAL", 900)
PUBLIC_FORM = RateLimit("public_form", "RATE_LIMIT_PUBLIC_FORM", 3600)
PROOF_SCAN = RateLimit("proof_scan", "RATE_LIMIT_PROOF_SCAN", 60)
# Op een festivalterrein zit iedereen achter hetzelfde gedeelde wifi-adres. De
# ruime IP-grens hierboven moet daar plaats voor bieden, waardoor één account
# dat blijft hameren erin verdwijnt. Deze tweede grens telt per account.
PROOF_SCAN_ACCOUNT = RateLimit(
    "proof_scan_account", "RATE_LIMIT_PROOF_SCAN_ACCOUNT", 60
)
KIOSK_REFRESH = RateLimit("kiosk_refresh", "RATE_LIMIT_KIOSK_REFRESH", 60)
# Een leesstation dat blijft hameren is een defect of een aanval; een
# rij vrijwilligers bij de ingang haalt deze grens nooit.
BADGE_TAP = RateLimit("badge_tap", "RATE_LIMIT_BADGE_TAP", 60)
PASSKEY_API = RateLimit("passkey_api", "RATE_LIMIT_PASSKEY_API", 300)
EXPORT = RateLimit("export", "RATE_LIMIT_EXPORT", 60)
# Riders uitlezen en bedrijfsgegevens opzoeken (festival/ai.py), per account.
AI_CALL = RateLimit("ai_call", "RATE_LIMIT_AI_CALL", 3600)
CONTACT_API = RateLimit("contact_api", "RATE_LIMIT_CONTACT_API", 3600)
CONTACT_API_NEW = RateLimit("contact_api_new", "RATE_LIMIT_CONTACT_API_NEW", 86400)
MEDIA_UPLOAD = RateLimit("media_upload", "RATE_LIMIT_MEDIA_UPLOAD", 86400)
VISITOR_COUNT = RateLimit("visitor_count", "RATE_LIMIT_VISITOR_COUNT", 3600)
# Het anonieme gebruik (bezoekers/usage.py): elke twee minuten per open app.
# Ruim, want op het terrein delen veel telefoons één adres van de provider.
VISITOR_USAGE = RateLimit("visitor_usage", "RATE_LIMIT_VISITOR_USAGE", 3600)
VISITOR_PUSH = RateLimit("visitor_push", "RATE_LIMIT_VISITOR_PUSH", 3600)
VISITOR_FEEDBACK = RateLimit("visitor_feedback", "RATE_LIMIT_VISITOR_FEEDBACK", 3600)
VISITOR_SURVEY = RateLimit("visitor_survey", "RATE_LIMIT_VISITOR_SURVEY", 3600)
# Verloren of gevonden melden (bezoekers/lost.py): zelden nodig, dus krap.
VISITOR_LOST = RateLimit("visitor_lost", "RATE_LIMIT_VISITOR_LOST", 3600)
# Nieuwe pushabonnementen: per adres, en voor alle adressen samen (bezoekers/push.py).
VISITOR_PUSH_NEW = RateLimit("visitor_push_new", "RATE_LIMIT_VISITOR_PUSH_NEW", 3600)
VISITOR_PUSH_NEW_TOTAL = RateLimit("visitor_push_new_total", "RATE_LIMIT_VISITOR_PUSH_NEW_TOTAL", 3600)


def _identity_hash(scope, identity):
    value = f"{scope}:{str(identity).strip().casefold()}".encode()
    return hmac.new(
        settings.SECRET_KEY.encode(),
        value,
        hashlib.sha256,
    ).hexdigest()


def ip_identity(request):
    return request_ip(request) or "unknown"


def user_identity(request):
    if request.user.is_authenticated:
        return f"user:{request.user.pk}"
    return f"ip:{ip_identity(request)}"


def account_identity(username):
    return f"account:{str(username).strip().casefold()[:150]}"


def account_ip_identity(username, request):
    return f"{account_identity(username)}|ip:{ip_identity(request)}"


def _current_window(rule, now=None):
    timestamp = int(now or time.time())
    return timestamp // rule.window_seconds


def status(rule, identity, *, now=None):
    if not settings.RATE_LIMIT_ENABLED:
        return False, 0
    window = _current_window(rule, now)
    count = (
        RequestRateLimit.objects.filter(
            scope=rule.scope,
            identity_hash=_identity_hash(rule.scope, identity),
            window=window,
        )
        .values_list("count", flat=True)
        .first()
        or 0
    )
    retry_after = rule.window_seconds - (int(now or time.time()) % rule.window_seconds)
    return count >= rule.limit, max(1, retry_after)


def hit(rule, identity, *, now=None):
    """Consume one attempt and return whether the request may proceed."""

    if not settings.RATE_LIMIT_ENABLED:
        return True, 0
    timestamp = int(now or time.time())
    window = _current_window(rule, timestamp)
    identity_hash = _identity_hash(rule.scope, identity)
    for attempt in range(2):
        try:
            with transaction.atomic():
                counter, _ = (
                    RequestRateLimit.objects.select_for_update().get_or_create(
                        scope=rule.scope,
                        identity_hash=identity_hash,
                        window=window,
                        defaults={"count": 0},
                    )
                )
                if counter.count >= rule.limit:
                    retry_after = rule.window_seconds - (
                        timestamp % rule.window_seconds
                    )
                    return False, max(1, retry_after)
                counter.count += 1
                counter.save(update_fields=("count", "updated_at"))
                return True, 0
        except IntegrityError:
            if attempt:
                raise
    return False, rule.window_seconds


def clear(rule, identity):
    if not settings.RATE_LIMIT_ENABLED:
        return
    RequestRateLimit.objects.filter(
        scope=rule.scope,
        identity_hash=_identity_hash(rule.scope, identity),
        window=_current_window(rule),
    ).delete()


def too_many_requests(request, retry_after):
    message = (
        "Er zijn kort na elkaar te veel verzoeken gedaan. "
        "Wacht even en probeer het daarna opnieuw."
    )
    if request.path.startswith("/api/") or "application/json" in request.headers.get(
        "Accept", ""
    ):
        response = JsonResponse({"ok": False, "error": message}, status=429)
    else:
        response = render(
            request,
            "429.html",
            {"retry_after": retry_after},
            status=429,
        )
    response["Retry-After"] = str(max(1, int(retry_after)))
    return response


def enforce(request, rule, identity):
    allowed, retry_after = hit(rule, identity)
    return None if allowed else too_many_requests(request, retry_after)
