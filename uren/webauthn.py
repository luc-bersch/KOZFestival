import time
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)
from .audit import record_event
from .models import Passkey, PasskeyPairing, PasskeyRecovery, PlatformSettings
from .security import mark_passkey_recent, require_recent_passkey


def active_pairing(request, *, for_update=False):
    pairing_id = request.session.get("passkey_pairing_id")
    valid_until = request.session.get("passkey_pairing_until", 0)
    if not pairing_id or int(valid_until) <= int(time.time()):
        return None
    queryset = PasskeyPairing.objects.select_related("source_passkey").filter(
        pk=pairing_id,
        user=request.user,
        used_at__isnull=True,
        expires_at__gt=timezone.now(),
        source_passkey__revoked_at__isnull=True,
    )
    if for_update:
        queryset = queryset.select_for_update()
    return queryset.first()


def active_recovery(request, *, for_update=False):
    recovery_id = request.session.get("passkey_recovery_id")
    valid_until = request.session.get("passkey_recovery_until", 0)
    if not recovery_id or int(valid_until) <= int(time.time()):
        return None
    queryset = PasskeyRecovery.objects.filter(
        pk=recovery_id,
        user=request.user,
        status=PasskeyRecovery.Status.APPROVED,
        used_at__isnull=True,
        expires_at__gt=timezone.now(),
    )
    if for_update:
        queryset = queryset.select_for_update()
    return queryset.first()


def counted_passkeys(user):
    """De passkeys die meetellen: niet die van een vorig adres
    (PlatformSettings.passkey_rp_changed_at). Die werken niet meer en zijn
    ingetrokken; zonder deze grens moest iedereen die er een had eerst herstel
    vragen bij een beheerder, en een enige beheerder kon dat nooit."""
    passkeys = Passkey.objects.filter(user=user)
    moved = PlatformSettings.objects.filter(pk=1).values_list("passkey_rp_changed_at", flat=True).first()
    return passkeys.filter(created_at__gte=moved) if moved else passkeys


def registration_options(request):
    passkeys = counted_passkeys(request.user)
    has_history = passkeys.exists()
    has_active = passkeys.filter(revoked_at__isnull=True).exists()
    recovery = active_recovery(request)
    pairing = active_pairing(request)
    if has_history and not recovery and not pairing:
        if not has_active:
            raise PermissionDenied(
                "Alle gekoppelde toestellen zijn ingetrokken. Vraag eerst herstel aan bij een beheerder."
            )
        require_recent_passkey(
            request,
            purpose="passkey_management",
            always=True,
        )
    options = generate_registration_options(
        rp_id=settings.PASSKEY_RP_ID,
        rp_name=PlatformSettings.current().name,
        user_id=str(request.user.pk).encode(),
        user_name=request.user.username,
        user_display_name=request.user.get_full_name(),
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=bytes(p.credential_id))
            for p in request.user.passkeys.filter(revoked_at__isnull=True)
        ],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    request.session["webauthn_registration_challenge"] = options.challenge.hex()
    request.session["webauthn_registration_started_at"] = int(time.time())
    return options_to_json(options)


def complete_registration(request, credential, name):
    challenge_hex = request.session.pop("webauthn_registration_challenge", None)
    started_at = request.session.pop("webauthn_registration_started_at", 0)
    if (
        not challenge_hex
        or int(time.time()) - int(started_at) > settings.WEBAUTHN_CHALLENGE_SECONDS
    ):
        raise ValidationError("De registratie-uitdaging ontbreekt of is verlopen.")
    pairing_session = bool(request.session.get("passkey_pairing_id"))
    recovery_session = bool(request.session.get("passkey_recovery_id"))
    with transaction.atomic():
        # Serialise registration per account. This prevents two first-device
        # ceremonies from both bypassing the existing-device/recovery check.
        request.user.__class__.objects.select_for_update().get(pk=request.user.pk)
        pairing = active_pairing(request, for_update=True)
        recovery = active_recovery(request, for_update=True)
        if pairing_session and not pairing:
            raise ValidationError("Deze koppellink is inmiddels verlopen of gebruikt.")
        if recovery_session and not recovery:
            raise ValidationError("Deze herstelsessie is inmiddels verlopen of gebruikt.")
        passkeys = counted_passkeys(request.user)
        has_history = passkeys.exists()
        has_active = passkeys.filter(revoked_at__isnull=True).exists()
        if has_history and not pairing and not recovery:
            if not has_active:
                raise PermissionDenied(
                    "Alle gekoppelde toestellen zijn ingetrokken. Vraag eerst herstel aan bij een beheerder."
                )
            require_recent_passkey(
                request,
                purpose="passkey_management",
                always=True,
            )
        verification = verify_registration_response(
            credential=credential,
            expected_challenge=bytes.fromhex(challenge_hex),
            expected_rp_id=settings.PASSKEY_RP_ID,
            expected_origin=settings.PASSKEY_ORIGINS,
            require_user_verification=True,
        )
        passkey = Passkey.objects.create(
            user=request.user,
            name=(name or "Mijn toestel")[:100],
            credential_id=verification.credential_id,
            public_key=verification.credential_public_key,
            sign_count=verification.sign_count,
            transports=credential.get("response", {}).get("transports", []),
        )
        if pairing:
            pairing.used_at = timezone.now()
            pairing.save(update_fields=("used_at",))
            record_event("passkey.pairing_completed", target=pairing)
        if recovery:
            now = timezone.now()
            request.user.passkeys.exclude(pk=passkey.pk).filter(
                revoked_at__isnull=True
            ).update(revoked_at=now)
            recovery.status = PasskeyRecovery.Status.USED
            recovery.used_at = now
            recovery.save(update_fields=("status", "used_at"))
            record_event("passkey.recovery_completed", target=recovery)
    mark_passkey_recent(request, passkey, purpose="registration")
    request.session.pop("passkey_pairing_id", None)
    request.session.pop("passkey_pairing_until", None)
    request.session.pop("passkey_recovery_id", None)
    request.session.pop("passkey_recovery_until", None)
    record_event("passkey.registered", target=passkey)
    _tell_owner(passkey)
    return passkey


def authentication_options(request, purpose):
    active = list(request.user.passkeys.filter(revoked_at__isnull=True))
    if not active:
        raise PermissionDenied("Registreer eerst een passkey.")
    options = generate_authentication_options(
        rp_id=settings.PASSKEY_RP_ID,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=bytes(p.credential_id)) for p in active
        ],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    request.session["webauthn_authentication_challenge"] = options.challenge.hex()
    request.session["webauthn_authentication_purpose"] = purpose[:120]
    request.session["webauthn_authentication_started_at"] = int(time.time())
    return options_to_json(options)


def complete_authentication(request, credential):
    challenge_hex = request.session.pop("webauthn_authentication_challenge", None)
    started_at = request.session.pop("webauthn_authentication_started_at", 0)
    if (
        not challenge_hex
        or int(time.time()) - int(started_at) > settings.WEBAUTHN_CHALLENGE_SECONDS
    ):
        raise ValidationError("De bevestigingsuitdaging ontbreekt of is verlopen.")
    purpose = request.session.pop("webauthn_authentication_purpose", "privileged")
    try:
        credential_id = _b64url_decode(credential["rawId"])
        passkey = request.user.passkeys.get(
            credential_id=credential_id, revoked_at__isnull=True
        )
    except (KeyError, TypeError, ValueError, Passkey.DoesNotExist) as exc:
        # TypeError/ValueError: een rawId die geen base64url-tekst is.
        raise PermissionDenied("Deze passkey is onbekend of ingetrokken.") from exc
    verification = verify_authentication_response(
        credential=credential,
        expected_challenge=bytes.fromhex(challenge_hex),
        expected_rp_id=settings.PASSKEY_RP_ID,
        expected_origin=settings.PASSKEY_ORIGINS,
        credential_public_key=bytes(passkey.public_key),
        credential_current_sign_count=passkey.sign_count,
        require_user_verification=True,
    )
    passkey.sign_count = verification.new_sign_count
    passkey.last_used_at = timezone.now()
    passkey.save(update_fields=("sign_count", "last_used_at"))
    mark_passkey_recent(request, passkey, purpose=purpose)
    record_event("passkey.verified", target=passkey)
    return passkey


def _b64url_decode(value):
    import base64

    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


# --- Inloggen met een passkey ------------------------------------------------------
#
# Zonder gebruikersnaam: de telefoon kiest zelf de passkey voor dit adres.
# Registratie vraagt om een "vindbare" passkey (resident_key PREFERRED); bijna
# elke telefoon doet dat. Een toestel dat het niet kan, logt in met wachtwoord. De
# uitdaging staat in de sessie van de bezoeker en geldt één keer.

LOGIN_CHALLENGE = "webauthn_login_challenge"
LOGIN_STARTED = "webauthn_login_started_at"


def login_options(request):
    options = generate_authentication_options(
        rp_id=settings.PASSKEY_RP_ID,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    request.session[LOGIN_CHALLENGE] = options.challenge.hex()
    request.session[LOGIN_STARTED] = int(time.time())
    return options_to_json(options)


def complete_login(request, credential):
    """Geeft de passkey terug waarmee iemand zich heeft aangemeld, of weigert.

    Alleen een actief account met een niet-ingetrokken passkey komt erin. De
    melding is bij elke weigering dezelfde, zodat niemand zo kan nagaan welke
    passkeys of accounts bestaan."""
    from .models import User

    refused = PermissionDenied("Inloggen met je telefoon is niet gelukt. Probeer het opnieuw of log in met je wachtwoord.")
    challenge_hex = request.session.pop(LOGIN_CHALLENGE, None)
    started_at = request.session.pop(LOGIN_STARTED, 0)
    if not challenge_hex or int(time.time()) - int(started_at) > settings.WEBAUTHN_CHALLENGE_SECONDS:
        raise refused
    try:
        credential_id = _b64url_decode(credential["rawId"])
    except (KeyError, TypeError, ValueError) as exc:
        raise refused from exc
    passkey = (
        Passkey.objects.select_related("user")
        .filter(credential_id=credential_id, revoked_at__isnull=True)
        .first()
    )
    if passkey is None:
        raise refused
    user = passkey.user
    # Dezelfde regels als inloggen met een wachtwoord (uren/backends.py):
    # een pasjeshouder logt nooit in, ook niet met een oude passkey.
    if not user.is_active or user.status != User.Status.ACTIVE or user.badge_only:
        raise refused
    # De telefoon zegt bij een vindbare passkey ook voor welk account hij is;
    # dat moet hetzelfde account zijn als dat van de passkey.
    response = credential.get("response")
    if not isinstance(response, dict):
        raise refused
    handle = response.get("userHandle")
    if handle:
        try:
            if _b64url_decode(handle) != str(user.pk).encode():
                raise refused
        except (TypeError, ValueError) as exc:
            raise refused from exc
    try:
        verification = verify_authentication_response(
            credential=credential,
            expected_challenge=bytes.fromhex(challenge_hex),
            expected_rp_id=settings.PASSKEY_RP_ID,
            expected_origin=settings.PASSKEY_ORIGINS,
            credential_public_key=bytes(passkey.public_key),
            credential_current_sign_count=passkey.sign_count,
            require_user_verification=True,
        )
    except Exception as exc:  # noqa: BLE001 - elke fout van de controle is een weigering
        raise refused from exc
    passkey.sign_count = verification.new_sign_count
    passkey.last_used_at = timezone.now()
    passkey.save(update_fields=("sign_count", "last_used_at"))
    return passkey


def _tell_owner(passkey):
    """Een nieuwe telefoon is ook een nieuwe manier om in te loggen: de eigenaar
    hoort het altijd, in de app en (als er mail is) per e-mail. Zo valt een
    passkey op die iemand met een gestolen wachtwoord koppelde."""
    from django.core.mail import send_mail

    from .models import Notification
    from .push import notify

    user = passkey.user
    body = f"'{passkey.name}' is gekoppeld aan je account. Was jij dit niet? Wijzig je wachtwoord; dan vervallen alle gekoppelde telefoons."
    notify(user, kind=Notification.Kind.PASSKEY_ADDED, title="Telefoon gekoppeld", body=body[:300])
    if settings.EMAIL_HOST and user.email:
        send_mail(
            f"{PlatformSettings.current().name}: telefoon gekoppeld",
            body,
            None,
            [user.email],
            fail_silently=True,
        )
