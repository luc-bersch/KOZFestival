"""Web push zonder extra afhankelijkheid.

De gebruikelijke bibliotheken versleutelen ook de inhoud van het bericht
volgens RFC 8291. Die versleuteling met de hand implementeren is precies het
soort crypto dat je niet zelf hoort te schrijven, en de lockfiles zijn
hash-vastgezet.

Daarom sturen we een push **zonder inhoud**. Zo'n bericht wekt alleen de
service worker; die haalt de tekst daarna zelf op via een gewoon, ingelogd
verzoek aan de server. Er gaat dus nooit persoonsgegeven over de pushdienst
van Google of Mozilla, en er is alleen VAPID-ondertekening nodig. Dat is een
ES256-JWT, en dat kan met de al aanwezige ``cryptography``.
"""

import base64
import json
import logging
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from django.conf import settings
from django.utils import timezone
from .locking import domain_transaction
from .push_transport import deliver, validate_endpoint


logger = logging.getLogger(__name__)

# Voorbij deze tijd weigeren pushdiensten het token.
VAPID_TOKEN_LIFETIME = 12 * 3600


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _load_private_key():
    """De VAPID-sleutel uit het geconfigureerde bestand of de omgeving."""
    pem = settings.VAPID_PRIVATE_KEY
    if not pem and settings.VAPID_PRIVATE_KEY_FILE:
        path = Path(settings.VAPID_PRIVATE_KEY_FILE)
        if path.exists():
            pem = path.read_text()
    if not pem:
        return None
    return serialization.load_pem_private_key(pem.strip().encode(), password=None)


def public_key_bytes():
    """De applicationServerKey die de browser nodig heeft, of None."""
    private_key = _load_private_key()
    if private_key is None:
        return None
    return private_key.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )


def public_key_b64():
    raw = public_key_bytes()
    return _b64(raw) if raw else ""


def push_available():
    from . import push_native

    return bool(public_key_b64() and settings.VAPID_CONTACT) or push_native.available()


def generate_private_key_pem():
    """Voor het beheercommando dat een nieuwe sleutel aanmaakt."""
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


def _vapid_headers(endpoint):
    private_key = _load_private_key()
    if private_key is None:
        raise RuntimeError("Er is geen VAPID-sleutel geconfigureerd.")
    origin = urlparse(endpoint)
    audience = f"{origin.scheme}://{origin.netloc}"
    header = _b64(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    payload = _b64(
        json.dumps(
            {
                "aud": audience,
                "exp": int(time.time()) + VAPID_TOKEN_LIFETIME,
                "sub": settings.VAPID_CONTACT,
            },
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{payload}".encode()
    der = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    # JWS verlangt de kale r||s van elk 32 bytes; cryptography levert DER.
    r, s = decode_dss_signature(der)
    signature = _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return {
        "Authorization": f"vapid t={header}.{payload}.{signature}, k={public_key_b64()}",
        "TTL": str(settings.PUSH_TTL_SECONDS),
        "Content-Length": "0",
        "Urgency": "normal",
    }


def _latest_message(subscription):
    """De tekst voor een app uit de store: de nieuwste ongelezen melding van
    het account. Een bezoeker heeft geen account; daar geeft de aanroeper de
    tekst zelf mee."""
    from .models import Notification

    user_id = getattr(subscription, "user_id", None)
    latest = (
        Notification.objects.filter(user_id=user_id, read_at__isnull=True).order_by("-created_at").first()
        if user_id
        else None
    )
    if latest is None:
        return ("KOZ Festival", "Er is een nieuwe melding.", "")
    return (latest.title, latest.body, latest.url)


def send_wakeup(subscription, *, timeout=2, message=None):
    """Wek de service worker van één abonnement.

    Geeft (geslaagd, verwijderen) terug. ``verwijderen`` is True wanneer de
    pushdienst meldt dat het abonnement niet meer bestaat; dan hoort het uit de
    database te verdwijnen.

    Een app uit de store (``fcm:``) krijgt de tekst mee: ``message`` is
    (titel, tekst, adres), anders de nieuwste melding van het account.
    """
    from . import push_native

    if push_native.is_native(subscription.endpoint):
        title, body, url = message or _latest_message(subscription)
        return push_native.send(subscription.endpoint, title, body, url, timeout=max(timeout, 3))
    try:
        validate_endpoint(subscription.endpoint)
        headers = _vapid_headers(subscription.endpoint)
    except (RuntimeError, ValueError) as exc:
        logger.warning("VAPID-ondertekening mislukt: %s", exc)
        return False, False

    try:
        status = deliver(subscription.endpoint, headers, timeout=timeout)
        return 200 <= status < 300, status in (404, 410)
    except (OSError, ValueError) as exc:
        logger.warning("Push onbereikbaar (%s)", type(exc).__name__)
        return False, False


def notify(user, *, kind, title, body, url="", push=True):
    """Leg een melding vast en probeer het toestel te wekken.

    De melding staat altijd in de app, ook wanneer iemand geen pushtoestemming
    heeft gegeven of de push niet aankomt. Push is de aanjager, niet het
    kanaal.
    """
    from .models import Notification

    notification = Notification.objects.create(
        user=user, kind=kind, title=title, body=body, url=url
    )
    # Bij een bulkactie wordt push uitgezet en daarna per toestel één keer
    # gewekt; anders zou één verzoek tientallen HTTPS-aanroepen naar de
    # pushdienst doen en de servertimeout kunnen overschrijden.
    if push and push_available():
        wake(user)
    return notification


def wake(user):
    """Queue/coalesce delivery; no network operation runs in a web request."""
    from .models import PushDelivery, PushSubscription
    count = 0
    with domain_transaction():
        for subscription in PushSubscription.objects.filter(user=user):
            job, created = PushDelivery.objects.get_or_create(subscription=subscription)
            if not created:
                job.generation += 1
                job.attempts = 0
                job.next_attempt_at = timezone.now()
                job.save(update_fields=("generation", "attempts", "next_attempt_at"))
            count += 1
    return count


def deliver_pending(*, limit=10, now=None):
    from .models import PushDelivery
    from django.db.models import Q
    now = now or timezone.now()
    delivered = 0
    for _ in range(limit):
        with domain_transaction():
            job = (PushDelivery.objects.select_for_update(of=("self",))
                   .select_related("subscription__user")
                   .filter(next_attempt_at__lte=now)
                   .filter(Q(lease_until__isnull=True) | Q(lease_until__lt=now))
                   .order_by("next_attempt_at", "pk").first())
            if job is None:
                break
            if not job.subscription.user.is_active_operator:
                job.delete()
                continue
            job.lease_until = now + timedelta(minutes=2)
            job.save(update_fields=("lease_until",))
            generation = job.generation
            subscription = job.subscription
        ok, gone = send_wakeup(subscription)
        with domain_transaction():
            current = PushDelivery.objects.select_for_update().filter(pk=job.pk).first()
            if current is None:
                continue
            if gone:
                subscription.delete()
            elif current.generation != generation:
                current.lease_until = None
                current.save(update_fields=("lease_until",))
            elif ok or current.attempts >= 4:
                current.delete()
                delivered += int(ok)
            else:
                current.attempts += 1
                current.lease_until = None
                current.next_attempt_at = now + timedelta(seconds=30 * 2 ** current.attempts)
                current.save(update_fields=("attempts", "lease_until", "next_attempt_at"))
    return delivered
