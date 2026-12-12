import base64
import binascii
import hashlib
import hmac
import os
import secrets
import struct
import time
import uuid
import re
from datetime import timedelta
from pathlib import Path
from cryptography.hazmat.primitives.ciphers import algorithms
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.cmac import CMAC
from cryptography.exceptions import InvalidTag
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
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


QR_VERSION = 2
_QR_LAYOUT = ">B16sII6s"  # version, kiosk uuid, window, config tag, nonce
_QR_BODY_LENGTH = struct.calcsize(_QR_LAYOUT)
_QR_MAC_LENGTH = 12


def _qr_key():
    return hashlib.sha256(("uren.kiosk.qr.v2:" + settings.SECRET_KEY).encode()).digest()


def _qr_tag_key():
    # A separate key, so the config tag and the MAC never share one.
    return hashlib.sha256(("uren.kiosk.qr.v2.config:" + settings.SECRET_KEY).encode()).digest()


def kiosk_config_tag(location_id, clock_mode):
    """Four bytes that change when a kiosk's place or clock mode changes.

    A code shown before the change must not clock someone in at the old place;
    the full values stay on the server, the code only carries this tag.
    """
    digest = hmac.new(_qr_tag_key(), f"{location_id}:{clock_mode}".encode(), hashlib.sha256).digest()
    return int.from_bytes(digest[:4], "big")


def issue_qr_payload(kiosk, now=None):
    """A short signed code for the kiosk screen.

    Version 2 packs the kiosk, the 20-second window, a config tag and a nonce
    in 31 bytes plus a 96-bit HMAC: 58 characters instead of about 240 for the
    JSON form of version 1. A QR code with a shorter URL has fewer, larger
    modules and scans faster from a distance and on cheap phone cameras.
    """
    now = now or timezone.now()
    window = int(now.timestamp()) // settings.QR_WINDOW_SECONDS
    nonce = secrets.token_bytes(6)
    tag = kiosk_config_tag(kiosk.location_id, kiosk.clock_mode)
    body = struct.pack(_QR_LAYOUT, QR_VERSION, uuid.UUID(str(kiosk.pk)).bytes, window, tag, nonce)
    mac = hmac.new(_qr_key(), body, hashlib.sha256).digest()[:_QR_MAC_LENGTH]
    token = base64.urlsafe_b64encode(body + mac).decode().rstrip("=")
    payload = {
        "v": QR_VERSION,
        "kiosk": str(kiosk.pk),
        "location": kiosk.location_id,
        "mode": kiosk.clock_mode,
        "config": tag,
        "window": window,
        "exp": (window + 1) * settings.QR_WINDOW_SECONDS,
        "nonce": nonce.hex(),
    }
    return token, payload


def verify_qr_payload(token, now=None):
    now = now or timezone.now()
    try:
        if not isinstance(token, str) or len(token) > 128:
            raise ValueError("length")
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except (ValueError, TypeError, binascii.Error) as exc:
        raise PermissionDenied("De QR-code is ongeldig.") from exc
    # Strict: only the canonical spelling of these bytes is accepted. Base64
    # leaves unused bits in the last character, and other characters would
    # otherwise decode to the same token.
    if (
        len(raw) != _QR_BODY_LENGTH + _QR_MAC_LENGTH
        or base64.urlsafe_b64encode(raw).decode().rstrip("=") != token
    ):
        raise PermissionDenied("De QR-code is ongeldig.")
    body, mac = raw[:_QR_BODY_LENGTH], raw[_QR_BODY_LENGTH:]
    expected = hmac.new(_qr_key(), body, hashlib.sha256).digest()[:_QR_MAC_LENGTH]
    if not hmac.compare_digest(mac, expected):
        raise PermissionDenied("De QR-code is ongeldig.")
    version, kiosk_bytes, window, tag, nonce = struct.unpack(_QR_LAYOUT, body)
    if version != QR_VERSION:
        raise PermissionDenied("De QR-code heeft een onbekend formaat.")
    exp = (window + 1) * settings.QR_WINDOW_SECONDS
    # Only the arrival of the scan request must beat this deadline. After binding,
    # the AttendanceProof has its own completion TTL. A short grace keeps a scan
    # that left the phone in time but crossed slow event wifi from failing; the
    # one-use rule per kiosk, account and window still applies.
    now_ts = now.timestamp()
    if now_ts >= exp + max(0, settings.QR_GRACE_SECONDS):
        raise PermissionDenied("De QR-code is verlopen. Scan de nieuwe code.")
    if window > int(now_ts) // settings.QR_WINDOW_SECONDS:
        raise PermissionDenied("De QR-code hoort niet bij het huidige tijdvenster.")
    return {
        "v": version,
        "kiosk": str(uuid.UUID(bytes=kiosk_bytes)),
        "config": tag,
        "window": window,
        "exp": exp,
        "nonce": nonce.hex(),
    }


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
# In de stand "optioneel": ook beschermd voor wie een passkey heeft.
OPTIONAL_STILL_PROTECTED = {"payout_account", "account_email", "visitor_broadcast"}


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

    platform_policy = PlatformSettings.current().passkey_policy
    if platform_policy == PlatformSettings.PasskeyPolicy.OPTIONAL:
        # Niemand hoeft een passkey. Wie er wel een heeft, gebruikt hem voor
        # wat een gestolen wachtwoord niet mag kunnen: het beleid en de eigen
        # toestellen, rekeningnummer en e-mailadres, en voor beheerders en
        # controleurs hun beheeracties (geld, uren, accounts). Klokken blijft
        # zonder. Zonder passkey gaat alles met het wachtwoord, anders kon een
        # beheerder zonder toestel het beleid nooit meer aanpassen.
        if purpose in ALWAYS_PASSKEY_PURPOSES or purpose in OPTIONAL_STILL_PROTECTED or (
            (user.is_admin or user.is_controller) and not _is_personal_hours_purpose(purpose)
        ):
            return user.passkeys.filter(revoked_at__isnull=True).exists()
        return False

    if purpose in ALWAYS_PASSKEY_PURPOSES:
        return True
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
    if always:
        # Beleid en toestellen: altijd een passkey, behalve in de stand
        # "optioneel" voor wie er geen heeft (zie passkey_required).
        if not passkey_required(request.user, purpose="security_policy"):
            return None
    elif not passkey_required(request.user, purpose=purpose):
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
