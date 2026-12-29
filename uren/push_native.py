"""Pushmeldingen naar de apps uit de App Store en de Play Store, via Firebase
Cloud Messaging (FCM, HTTP v1). Zie docs/APPS.md.

De app in de store meldt zich aan met een FCM-token in plaats van een
webpush-adres. Dat token staat in hetzelfde veld als een webpush-adres, met
``fcm:`` ervoor (``PushSubscription`` voor de crew, ``VisitorPush`` voor de
bezoekers), zodat aanmelden, opruimen en de wachtrij hetzelfde blijven.

Anders dan bij webpush gaat de tekst van de melding mee: een app in de store
toont hem zelf, zonder service worker. Apple en Google zien die tekst dus. Dat
staat in de privacytekst.

Instellen: de variabele ``FCM_SERVICE_ACCOUNT`` met de JSON van een
serviceaccount uit Firebase (een geheim, net als de andere sleutels). Zonder
die variabele gaat er niets naar de apps; de webpush werkt gewoon door.
"""

import base64
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from django.conf import settings

logger = logging.getLogger(__name__)

PREFIX = "fcm:"
TOKEN = re.compile(r"^[A-Za-z0-9_:\-]{20,400}$")
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
OAUTH_URL = "https://oauth2.googleapis.com/token"
SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"

_lock = threading.Lock()
_cached = {"token": "", "expires": 0.0}


def is_native(endpoint):
    return isinstance(endpoint, str) and endpoint.startswith(PREFIX)


def validate(endpoint):
    """Het token uit ``fcm:<token>``, of ValueError."""
    if not is_native(endpoint) or not TOKEN.match(endpoint[len(PREFIX):]):
        raise ValueError("Ongeldig apptoken.")
    return endpoint[len(PREFIX):]


def _account():
    raw = getattr(settings, "FCM_SERVICE_ACCOUNT", "") or ""
    if not raw:
        return None
    try:
        account = json.loads(raw)
    except ValueError:
        logger.warning("FCM_SERVICE_ACCOUNT is geen geldige JSON.")
        return None
    if not all(account.get(key) for key in ("project_id", "client_email", "private_key")):
        logger.warning("FCM_SERVICE_ACCOUNT mist project_id, client_email of private_key.")
        return None
    return account


def available():
    return _account() is not None


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _assertion(account, now):
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(
        json.dumps(
            {"iss": account["client_email"], "scope": SCOPE, "aud": OAUTH_URL, "iat": int(now), "exp": int(now) + 3600}
        ).encode()
    )
    key = serialization.load_pem_private_key(account["private_key"].encode(), password=None)
    signature = key.sign(f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{claims}.{_b64(signature)}"


def _post(url, data, headers, timeout):
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")  # noqa: S310 — vaste https-adressen
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — vaste https-adressen
            return response.status, response.read(65536)
    except urllib.error.HTTPError as error:
        return error.code, error.read(65536)


def _access_token(account, timeout):
    """Een toegangstoken van Google, onthouden tot vlak voor het verloopt."""
    with _lock:
        if _cached["token"] and _cached["expires"] > time.time() + 60:
            return _cached["token"]
        body = urllib.parse.urlencode(
            {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": _assertion(account, time.time())}
        ).encode()
        status, raw = _post(OAUTH_URL, body, {"Content-Type": "application/x-www-form-urlencoded"}, timeout)
        if status != 200:
            raise RuntimeError(f"Google gaf {status} op het toegangstoken.")
        data = json.loads(raw)
        _cached["token"] = data["access_token"]
        _cached["expires"] = time.time() + int(data.get("expires_in", 3600))
        return _cached["token"]


def message_for(token, title, body, url=""):
    """Het bericht voor FCM: de tekst zichtbaar, het adres om te openen als data."""
    return {
        "message": {
            "token": token,
            "notification": {"title": title[:120], "body": body[:400]},
            "data": {"url": url[:500]},
            "android": {"priority": "HIGH", "notification": {"channel_id": "koz"}},
            "apns": {"headers": {"apns-priority": "10"}, "payload": {"aps": {"sound": "default"}}},
        }
    }


def send(endpoint, title, body, url="", *, timeout=3):
    """Eén melding naar één app. Geeft (gelukt, token weg) terug, net als
    ``uren.push.send_wakeup``: bij een token dat niet meer bestaat hoort de
    aanmelding weg."""
    account = _account()
    if account is None:
        return False, False
    try:
        token = validate(endpoint)
        access = _access_token(account, timeout)
        status, raw = _post(
            SEND_URL.format(project=account["project_id"]),
            json.dumps(message_for(token, title, body, url)).encode(),
            {"Content-Type": "application/json", "Authorization": f"Bearer {access}"},
            timeout,
        )
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        logger.warning("FCM onbereikbaar (%s)", type(exc).__name__)
        return False, False
    if 200 <= status < 300:
        return True, False
    gone = status == 404 or b"UNREGISTERED" in raw or (status == 400 and b"registration token" in raw.lower())
    if not gone:
        logger.warning("FCM gaf %s", status)
    return False, gone
