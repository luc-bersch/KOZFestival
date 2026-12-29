"""PWA en techniek: manifest, service worker, offline, healthz, push en meldingen."""

import json
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from ..decorators import (
    active_operator_required,
)
from ..home import home_url
from ..models import (
    PlatformSettings,
    PushSubscription,
    WorkerHeartbeat,
)
from ..push import public_key_b64, push_available
from ..rate_limits import (
    PASSKEY_API,
    enforce,
    user_identity,
)
from .common import (
    _service_worker_shell,
)


def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    heartbeat = WorkerHeartbeat.objects.filter(name="periodic").first()
    max_age = settings.WORKER_HEARTBEAT_MAX_AGE_SECONDS
    worker_ok = bool(
        heartbeat
        and heartbeat.last_success_at
        and heartbeat.last_success_at >= timezone.now() - timedelta(seconds=max_age)
        and not heartbeat.last_error
    )
    # Dit adres is openbaar. Het zegt alleen of de app draait; de staat van de
    # auditketen en tijdstippen ziet een beheerder in de app zelf (de banner
    # "Auditketen gebroken"), niet iemand die hier van buiten kijkt.
    payload = {
        "status": "ok" if worker_ok else "degraded",
        "database": "ok",
        "worker": "ok" if worker_ok else "stale",
    }
    return JsonResponse(payload, status=200 if worker_ok else 503)


def manifest(request):
    platform = PlatformSettings.current()
    # Backstage (festival/backstage.py) is een eigen app op een eigen adres.
    on_backstage = getattr(request, "on_backstage", False)
    return JsonResponse(
        {
            "id": "/",
            "name": "KOZ Backstage" if on_backstage else platform.name,
            "short_name": "Backstage" if on_backstage else platform.name[:30],
            # Op Backstage stuurt "/" iedereen naar zijn eigen beginscherm;
            # een vaste pagina gaf een 403 voor wie die module niet heeft.
            "start_url": "/" if on_backstage else home_url(),
            "scope": "/",
            "display": "standalone",
            # Gelijk aan --paper; #f3f0e9 week af van de pagina (UI-FB-36). Een
            # donkere variant kent het manifest (nog) niet.
            "background_color": "#F5F0DC",
            "theme_color": "#211A4A",
            "lang": "nl",
            "description": platform.slogan,
            # Kiosken en tablets draaien liggend; de layout werkt in beide
            # standen (UI-FB-36).
            "orientation": "any",
            "prefer_related_applications": False,
            "icons": [
                {
                    "src": f"{reverse('brand_icon', args=[size])}?v={platform.branding_version}",
                    "sizes": "512x512" if "512" in size else "192x192",
                    "type": "image/png",
                    "purpose": "maskable" if size.startswith("maskable") else "any",
                }
                for size in ("192", "512", "maskable-512")
            ],
        }
    )


@require_GET
@active_operator_required
def notifications_api(request):
    """Meldingen voor de service worker en de app zelf."""
    pending = list(
        request.user.notifications.filter(read_at__isnull=True)[:20]
    )
    return JsonResponse(
        {
            "count": len(pending),
            "notifications": [
                {
                    "id": item.pk,
                    "title": item.title,
                    "body": item.body,
                    "url": item.url or reverse("dashboard"),
                }
                for item in pending
            ],
        }
    )


@require_POST
@active_operator_required
def notifications_mark_read(request):
    request.user.notifications.filter(read_at__isnull=True).update(
        read_at=timezone.now()
    )
    return JsonResponse({"ok": True})


@require_GET
@active_operator_required
def push_public_key(request):
    return JsonResponse(
        {"available": push_available(), "public_key": public_key_b64()}
    )


@require_POST
@active_operator_required
def push_subscribe(request):
    limited = enforce(request, PASSKEY_API, user_identity(request))
    if limited:
        return limited
    try:
        endpoint = str(json.loads(request.body)["endpoint"])
    except (KeyError, ValueError, TypeError):
        return JsonResponse({"ok": False, "error": "Ongeldige aanvraag."}, status=400)
    from ..push_transport import validate_endpoint
    try:
        validate_endpoint(endpoint)
    except ValueError:
        return JsonResponse({"ok": False, "error": "Onbekende pushdienst of ongeldig endpoint."}, status=400)
    if (not PushSubscription.objects.filter(user=request.user, endpoint=endpoint).exists()
            and PushSubscription.objects.filter(user=request.user).count() >= 5):
        return JsonResponse({"ok": False, "error": "Maximaal vijf pushtoestellen per account."}, status=409)
    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            "user": request.user,
            "user_agent": request.META.get("HTTP_USER_AGENT", "")[:200],
        },
    )
    return JsonResponse({"ok": True})


@require_POST
@active_operator_required
def push_unsubscribe(request):
    try:
        endpoint = str(json.loads(request.body).get("endpoint", ""))
    except (ValueError, TypeError):
        endpoint = ""
    queryset = request.user.push_subscriptions.all()
    if endpoint:
        queryset = queryset.filter(endpoint=endpoint)
    queryset.delete()
    return JsonResponse({"ok": True})


@require_GET
def offline_page(request):
    """De offlinepagina voor de service worker (UI-FB-15).

    Zonder request gerenderd: geen context processors, geen gebruiker, geen
    CSRF-token. De worker bewaart dit antwoord op het toestel.
    """
    response = HttpResponse(render_to_string("uren/offline.html"))
    response["Cache-Control"] = "no-cache, max-age=0"
    return response


@require_GET
def service_worker(request):
    urls, version = _service_worker_shell()
    response = render(
        request,
        "uren/service-worker.js",
        {
            "shell_urls": json.dumps(urls),
            "shell_version": json.dumps(f"platform-shell-{version}"),
            "static_prefix": json.dumps(settings.STATIC_URL),
        },
        content_type="application/javascript",
    )
    response["Service-Worker-Allowed"] = "/"
    # Zonder dit blijft een oude worker met een verouderde schil-lijst hangen.
    response["Cache-Control"] = "no-cache, max-age=0"
    return response


@require_GET
@never_cache
def assetlinks(request):
    """Digital Asset Links, zodat Android de instellink kan verifiëren.

    Zonder dit bestand kan Android niet vaststellen dat deze site en de
    beheerapp bij elkaar horen, en blijft alleen het custom scheme over. Dat
    scheme is niet exclusief: elke andere app die het registreert kan de
    instellink en daarmee het tagsleutelmateriaal onderscheppen.
    """
    statements = []
    if settings.ANDROID_APP_FINGERPRINTS:
        statements.append(
            {
                "relation": ["delegate_permission/common.handle_all_urls"],
                "target": {
                    "namespace": "android_app",
                    "package_name": settings.ANDROID_APP_PACKAGE,
                    "sha256_cert_fingerprints": settings.ANDROID_APP_FINGERPRINTS,
                },
            }
        )
    # De crew-app uit de Play Store (docs/APPS.md): mag inloggen met de
    # passkeys en wachtwoorden van dit domein.
    if settings.CREW_APP_ANDROID_FINGERPRINTS:
        statements.append(
            {
                "relation": [
                    "delegate_permission/common.handle_all_urls",
                    "delegate_permission/common.get_login_creds",
                ],
                "target": {
                    "namespace": "android_app",
                    "package_name": settings.CREW_APP_ANDROID_PACKAGE,
                    "sha256_cert_fingerprints": settings.CREW_APP_ANDROID_FINGERPRINTS,
                },
            }
        )
    if not statements:
        raise Http404("Er zijn geen Android-vingerafdrukken geconfigureerd.")
    return JsonResponse(statements, safe=False)


def apple_app_site_association(request):
    """Voor de crew-app uit de App Store (docs/APPS.md): de app mag de
    passkeys en wachtwoorden van dit domein gebruiken. Zonder ingestelde app
    bestaat het bestand niet."""
    if not settings.CREW_APP_IOS_IDS:
        raise Http404("Er is geen iOS-app geconfigureerd.")
    return JsonResponse({"webcredentials": {"apps": settings.CREW_APP_IOS_IDS}})
