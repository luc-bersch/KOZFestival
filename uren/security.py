import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time
import re
from datetime import timedelta
from pathlib import Path
from cryptography.hazmat.primitives.ciphers import algorithms
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.cmac import CMAC
from cryptography.exceptions import InvalidTag
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.core.signing import BadSignature, TimestampSigner
from django.utils import timezone


def _decode_key(value):
    value = value.strip()
    try:
        raw = bytes.fromhex(value)
    except ValueError:
        try:
            raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        except (binascii.Error, ValueError) as exc:
            raise ImproperlyConfigured(
                "NFC_MASTER_KEY is geen geldige hex- of base64sleutel."
            ) from exc
    if len(raw) not in (16, 24, 32):
        raise ImproperlyConfigured("NFC_MASTER_KEY moet 16, 24 of 32 bytes zijn.")
    return raw


def master_key():
    if settings.NFC_MASTER_KEY:
        return _decode_key(settings.NFC_MASTER_KEY)
    path = Path(settings.NFC_MASTER_KEY_FILE)
    if path.exists():
        return _decode_key(path.read_text())
    if settings.DEBUG or settings.DATABASES["default"]["ENGINE"].endswith("sqlite3"):
        return hashlib.sha256(settings.SECRET_KEY.encode() + b":nfc-dev").digest()
    raise ImproperlyConfigured("Het NFC master-key secret ontbreekt.")


def encrypt_tag_key(tag_key, *, uid):
    nonce = os.urandom(12)
    encrypted = AESGCM(master_key()).encrypt(nonce, tag_key, uid.encode())
    return nonce + encrypted


def decrypt_tag_key(encrypted, *, uid):
    value = bytes(encrypted)
    return AESGCM(master_key()).decrypt(value[:12], value[12:], uid.encode())


def ntag_sdm_mac(tag_key, uid, counter, mac_input=b""):
    """Reference verifier for this deployment's NTAG 424 SDM file profile.

    The management app mirrors UID and the 3-byte little-endian counter. Per
    NXP's SUN/SDM construction, those values derive KSesSDMFileReadMAC; that
    session key signs the configured SDMMAC input, followed by odd-byte
    truncation. This profile sets SDMMACInputOffset equal to SDMMACOffset, so
    the input is empty.
    """
    uid_bytes = bytes.fromhex(uid)
    if counter < 0 or counter > 0xFFFFFF:
        raise ValueError("Ongeldige NTAG-teller.")
    session_vector = (
        bytes.fromhex("3CC300010080")
        + uid_bytes
        + counter.to_bytes(3, "little")
    )
    session_cmac = CMAC(algorithms.AES(tag_key))
    session_cmac.update(session_vector)
    session_key = session_cmac.finalize()
    cmac = CMAC(algorithms.AES(session_key))
    cmac.update(mac_input)
    full = cmac.finalize()
    return full[1::2]


def verify_ntag_sdm(tag, counter, supplied_mac):
    try:
        supplied = bytes.fromhex(supplied_mac)
        expected = ntag_sdm_mac(decrypt_tag_key(tag.encrypted_key, uid=tag.uid), tag.uid, counter)
    except (InvalidTag, ValueError, TypeError):
        return False
    return hmac.compare_digest(expected, supplied)


def parse_sdm_counter(value):
    """NT4H2421Gx §9.3.1: ASCII counter is MSB first; crypto uses LSB first."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{6}", value):
        raise ValueError("Ongeldige NFC-teller: verwacht drie hexbytes.")
    return int(value, 16)


def session_binding(request):
    token = request.session.get("proof_binding")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["proof_binding"] = token
    return hashlib.sha256((settings.SECRET_KEY + token).encode()).hexdigest()


def kiosk_binding(kiosk):
    """Waar een pasjesbewijs aan vastzit.

    Bij een sticker of QR is dat de browsersessie van de vrijwilliger. Een
    pasje heeft die niet: het leesstation handelt, niet de persoon. Het bewijs
    hangt daarom aan het apparaat. De vorm is dezelfde hash, zodat een
    pasjesbewijs nooit per ongeluk op een browsersessie kan matchen.
    """
    return hashlib.sha256(
        (settings.SECRET_KEY + "kiosk:" + str(kiosk.pk)).encode()
    ).hexdigest()


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def kiosk_credential_matches(kiosk, credential):
    return bool(kiosk.credential_hash) and hmac.compare_digest(
        kiosk.credential_hash, hash_token(credential)
    )


def _qr_signer():
    return TimestampSigner(key=settings.SECRET_KEY, salt="uren.kiosk.qr.v1")


def issue_qr_payload(kiosk, now=None):
    now = now or timezone.now()
    seconds = int(now.timestamp())
    window = seconds // settings.QR_WINDOW_SECONDS
    expires = (window + 1) * settings.QR_WINDOW_SECONDS
    payload = {
        "v": 1,
        "kiosk": str(kiosk.pk),
        "location": kiosk.location_id,
        "mode": kiosk.clock_mode,
        "window": window,
        "exp": expires,
        "nonce": secrets.token_urlsafe(12),
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    ).decode().rstrip("=")
    return _qr_signer().sign(encoded), payload


def verify_qr_payload(token, now=None):
    now = now or timezone.now()
    try:
        encoded = _qr_signer().unsign(token)
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    except (BadSignature, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise PermissionDenied("De QR-code is ongeldig.") from exc
    if payload.get("v") != 1 or not all(
        key in payload for key in ("kiosk", "location", "mode", "window", "exp", "nonce")
    ):
        raise PermissionDenied("De QR-code heeft een onbekend formaat.")
    # Only the arrival of the scan request must beat this deadline. After binding,
    # the AttendanceProof has its own completion TTL.
    if now.timestamp() >= int(payload["exp"]):
        raise PermissionDenied("De QR-code is verlopen. Scan de nieuwe code.")
    current_window = int(now.timestamp()) // settings.QR_WINDOW_SECONDS
    if int(payload["window"]) != current_window:
        raise PermissionDenied("De QR-code hoort niet bij het huidige tijdvenster.")
    return payload


def mark_passkey_recent(request, passkey, *, purpose="privileged"):
    request.session["passkey_verified_at"] = int(time.time())
    request.session["passkey_id"] = passkey.pk
    request.session["passkey_purpose"] = purpose


def recent_passkey(request, *, purpose=None):
    verified_at = request.session.get("passkey_verified_at", 0)
    if int(time.time()) - int(verified_at) > settings.PASSKEY_RECENT_SECONDS:
        return None
    passkey_id = request.session.get("passkey_id")
    if not passkey_id:
        return None
    if purpose is not None and request.session.get("passkey_purpose") != purpose:
        return None
    return request.user.passkeys.filter(pk=passkey_id, revoked_at__isnull=True).first()


ALWAYS_PASSKEY_PURPOSES = {"passkey_management", "security_policy"}


def _is_personal_hours_purpose(purpose):
    return bool(
        purpose
        and (
            purpose.startswith("clock:")
            or purpose.startswith("manual_clock:")
            or purpose.startswith("manual:")
        )
    )


def passkey_required(user, *, purpose=None):
    """Return whether this exact action must be confirmed with a passkey.

    Personal exceptions only apply to a volunteer's own hour submissions.
    Security-policy and passkey-management actions always remain protected,
    including while the platform is in emergency mode.
    """
    from .models import PlatformSettings, User

    if purpose in ALWAYS_PASSKEY_PURPOSES:
        return True

    platform_policy = PlatformSettings.current().passkey_policy
    if platform_policy == PlatformSettings.PasskeyPolicy.DISABLED:
        return False
    if platform_policy == PlatformSettings.PasskeyPolicy.REQUIRED:
        return True

    if user.is_admin or user.is_controller:
        return True
    if user.passkey_requirement == User.PasskeyRequirement.REQUIRED:
        return True
    if (
        user.passkey_requirement == User.PasskeyRequirement.EXEMPT
        and _is_personal_hours_purpose(purpose)
        and (
            user.passkey_exempt_until is None
            or user.passkey_exempt_until > timezone.now()
        )
    ):
        return False
    return True


def require_recent_passkey(
    request,
    *,
    purpose=None,
    consume=False,
    always=False,
):
    if not always and not passkey_required(request.user, purpose=purpose):
        return None
    passkey = recent_passkey(request, purpose=purpose)
    if not passkey:
        raise PermissionDenied(
            "Bevestig deze actie eerst met de schermvergrendeling van je toestel."
        )
    if consume:
        request.session.pop("passkey_verified_at", None)
        request.session.pop("passkey_id", None)
        request.session.pop("passkey_purpose", None)
    return passkey


def proof_expiry():
    return timezone.now() + timedelta(seconds=settings.PROOF_TTL_SECONDS)
