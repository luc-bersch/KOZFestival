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
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from django.conf import settings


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
    return bool(public_key_b64() and settings.VAPID_CONTACT)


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


def send_wakeup(subscription, *, timeout=5):
    """Wek de service worker van één abonnement.

    Geeft (geslaagd, verwijderen) terug. ``verwijderen`` is True wanneer de
    pushdienst meldt dat het abonnement niet meer bestaat; dan hoort het uit de
    database te verdwijnen.
    """
    try:
        headers = _vapid_headers(subscription.endpoint)
    except (RuntimeError, ValueError) as exc:
        logger.warning("VAPID-ondertekening mislukt: %s", exc)
        return False, False

    request = urllib.request.Request(  # noqa: S310 - endpoint komt van de browser-pushdienst
        subscription.endpoint, data=b"", headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return 200 <= response.status < 300, False
    except urllib.error.HTTPError as exc:
        # 404/410 betekent: dit abonnement bestaat niet meer.
        gone = exc.code in (404, 410)
        if not gone:
            logger.warning("Push naar %s gaf HTTP %s", subscription.endpoint[:60], exc.code)
        return False, gone
    except (urllib.error.URLError, OSError) as exc:
        logger.warning("Push onbereikbaar: %s", exc)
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
    """Stuur een lege push naar alle toestellen van deze gebruiker."""
    from .models import PushSubscription

    delivered = 0
    for subscription in PushSubscription.objects.filter(user=user):
        ok, gone = send_wakeup(subscription)
        if gone:
            subscription.delete()
        elif ok:
            delivered += 1
    return delivered
