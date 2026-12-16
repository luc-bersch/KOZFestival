"""Account: passkeys, wachtwoord, welkom, uitnodiging, registreren, privacy en merk."""

import base64
import io
import json
import secrets
from datetime import timedelta

import qrcode
import qrcode.image.svg
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import (
    F,
)
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from webauthn.helpers.exceptions import WebAuthnException

from .. import iban as iban_tools
from .. import webauthn as passkey_service
from ..audit import record_event
from ..decorators import (
    active_operator_required,
)
from ..forms import (
    AccountEmailForm,
    PayoutAccountForm,
    RegistrationForm,
)
from ..home import home_url
from ..middleware import payout_account_missing
from ..models import (
    CreditsPage,
    CreditType,
    Invitation,
    Passkey,
    PasskeyPairing,
    PasskeyRecovery,
    PasswordResetGrant,
    PayoutAccount,
    PlatformSettings,
    User,
)
from ..payouts import (
    names_look_alike,
)
from ..rate_limits import (
    PASSKEY_API,
    PUBLIC_FORM,
    enforce,
    ip_identity,
    user_identity,
)
from ..security import (
    hash_token,
    passkey_required,
    recent_passkey,
    require_recent_passkey,
)
from .common import (
    WELCOME_STEPS,
    _brand_image_response,
    _brand_row,
    _end_user_sessions,
    _passkey_ceremony_body,
    _posted_action,
    _recovery_state,
    _safe_next,
    crew_absolute_uri,
)


def register(request):
    if not settings.PUBLIC_REGISTRATION:
        raise Http404("Openbare registratie is uitgeschakeld.")
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        limited = enforce(request, PUBLIC_FORM, f"ip:{ip_identity(request)}")
        if limited:
            return limited
    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        user.status = User.Status.PENDING
        user.is_active = True
        user.save()
        record_event("account.registered", target=user)
        return render(request, "uren/registration_pending.html")
    return render(request, "uren/register.html", {"form": form})


def password_help(request):
    return render(
        request,
        "registration/password_help.html",
        {"email_recovery_available": bool(settings.EMAIL_HOST)},
    )


def privacy(request):
    platform = PlatformSettings.current()
    privacy_email = settings.PRIVACY_CONTACT_EMAIL
    if not privacy_email and not settings.DEFAULT_FROM_EMAIL.endswith("@localhost"):
        privacy_email = settings.DEFAULT_FROM_EMAIL
    return render(
        request,
        "uren/privacy.html",
        {
            "privacy_contact_name": (
                settings.PRIVACY_CONTACT_NAME or platform.name
            ),
            "privacy_contact_email": privacy_email,
            "hours_retention_years": settings.PRIVACY_HOURS_RETENTION_YEARS,
            "org_retention_years": settings.PRIVACY_ORG_RETENTION_YEARS,
            "audit_retention_years": settings.PRIVACY_AUDIT_RETENTION_YEARS,
            "audit_network_data": bool(
                settings.AUDIT_STORE_IP or settings.AUDIT_STORE_USER_AGENT
            ),
        },
    )


@never_cache
def invitation_accept(request, token):
    if request.method == "POST":
        limited = enforce(request, PUBLIC_FORM, f"ip:{ip_identity(request)}")
        if limited:
            return limited
    invitation = Invitation.objects.filter(
        token_hash=hash_token(token),
        used_at__isnull=True,
        revoked_at__isnull=True,
        expires_at__gt=timezone.now(),
    ).first()
    if not invitation or not invitation.usable:
        return render(
            request,
            "uren/proof_error.html",
            {"error": "Deze uitnodiging is ongeldig, verlopen of al gebruikt."},
            status=403,
        )
    form = RegistrationForm(request.POST or None, initial={"email": invitation.email})
    if request.method == "POST" and form.is_valid():
        if invitation.email and (
            form.cleaned_data.get("email", "").casefold()
            != invitation.email.casefold()
        ):
            form.add_error("email", "Gebruik het e-mailadres waarvoor je bent uitgenodigd.")
        else:
            with transaction.atomic():
                locked = Invitation.objects.select_for_update().get(pk=invitation.pk)
                if not locked.usable:
                    raise PermissionDenied("Deze uitnodiging is inmiddels gebruikt.")
                user = form.save(commit=False)
                user.status = User.Status.ACTIVE
                user.is_volunteer = "volunteer" in locked.roles
                user.is_controller = "controller" in locked.roles
                user.is_admin = "admin" in locked.roles
                user.save()
                from festival.access import (
                    MODULE_KEYS,
                    MODULES_FOR_GROUP_INVITES,
                    sync_modules,
                )

                granted = [
                    role
                    for role in locked.roles
                    if role in MODULE_KEYS
                    and not (locked.multi_use and role not in MODULES_FOR_GROUP_INVITES)
                ]
                if granted:
                    sync_modules(user, granted, actor=locked.created_by)
                locked.use_count += 1
                # Een link die zijn grens raakt wordt hier gesloten in plaats
                # van bij de volgende poging: zo verdwijnt hij meteen uit
                # "Open uitnodigingen" en is aan het overzicht te zien wat er
                # nog leeft.
                exhausted = (
                    locked.max_uses is not None
                    and locked.use_count >= locked.max_uses
                )
                if locked.multi_use and not exhausted:
                    locked.save(update_fields=("use_count",))
                else:
                    locked.used_at = timezone.now()
                    locked.save(update_fields=("used_at", "use_count"))
                record_event(
                    "account.invitation_accepted",
                    actor=user,
                    target=locked,
                    details={
                        "roles": locked.roles,
                        "multi_use": locked.multi_use,
                        "use_count": locked.use_count,
                        "max_uses": locked.max_uses,
                    },
                )
            login(request, user)
            messages.success(request, "Welkom! Je account is actief.")
            return redirect("welcome")
    return render(request, "uren/invitation_accept.html", {"form": form, "invitation": invitation})


@require_POST
@active_operator_required
def passkey_registration_options(request):
    limited = enforce(request, PASSKEY_API, user_identity(request))
    if limited:
        return limited
    try:
        options = passkey_service.registration_options(request)
    except (ValueError, ValidationError, PermissionDenied) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=403)
    return HttpResponse(options, content_type="application/json")


@require_POST
@active_operator_required
def passkey_registration_complete(request):
    limited = enforce(request, PASSKEY_API, user_identity(request))
    if limited:
        return limited
    try:
        data, credential = _passkey_ceremony_body(request)
        passkey = passkey_service.complete_registration(
            request, credential, data.get("name", "")
        )
    except (
        KeyError,
        ValueError,
        ValidationError,
        PermissionDenied,
        WebAuthnException,
    ) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    return JsonResponse({"ok": True, "id": passkey.pk})


@require_POST
def passkey_login_options(request):
    """Inloggen met de telefoon, stap 1: een uitdaging zonder gebruikersnaam."""
    limited = enforce(request, PASSKEY_API, f"ip:{ip_identity(request)}")
    if limited:
        return limited
    return HttpResponse(passkey_service.login_options(request), content_type="application/json")


@require_POST
def passkey_login_complete(request):
    """Inloggen met de telefoon, stap 2: de passkey controleren en inloggen."""
    limited = enforce(request, PASSKEY_API, f"ip:{ip_identity(request)}")
    if limited:
        return limited
    try:
        data = json.loads(request.body or "{}")
        passkey = passkey_service.complete_login(request, data["credential"])
    except PermissionDenied as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=403)
    except (KeyError, TypeError, ValueError, AttributeError):
        return JsonResponse({"ok": False, "error": "Dit verzoek klopt niet."}, status=400)
    user = passkey.user
    login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])
    record_event("account.passkey_login", actor=user, target=passkey)
    target = str(data.get("next") or "")
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        target = home_url()
    return JsonResponse({"ok": True, "redirect": target})


@require_POST
@active_operator_required
def passkey_authentication_options(request):
    limited = enforce(request, PASSKEY_API, user_identity(request))
    if limited:
        return limited
    try:
        data = json.loads(request.body or "{}")
        purpose = str(data.get("purpose", "privileged"))[:120]
        if not purpose:
            purpose = "privileged"
        if not passkey_required(request.user, purpose=purpose):
            return JsonResponse({"ok": True, "passkey_required": False})
        options = passkey_service.authentication_options(request, purpose)
    except (ValueError, PermissionDenied) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=403)
    return HttpResponse(options, content_type="application/json")


@require_POST
@active_operator_required
def passkey_authentication_complete(request):
    limited = enforce(request, PASSKEY_API, user_identity(request))
    if limited:
        return limited
    try:
        _, credential = _passkey_ceremony_body(request)
        passkey = passkey_service.complete_authentication(request, credential)
    except (
        KeyError,
        ValueError,
        ValidationError,
        PermissionDenied,
        WebAuthnException,
    ) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    return JsonResponse(
        {
            "ok": True,
            "id": passkey.pk,
            "recent_for": settings.PASSKEY_RECENT_SECONDS,
        }
    )


@active_operator_required
def passkey_manage(request):
    # Actieve toestellen eerst; een ingetrokken toestel bovenaan de lijst
    # leest als het belangrijkste (UI-FB-23).
    passkeys = request.user.passkeys.order_by(
        F("revoked_at").asc(nulls_first=True), "-created_at"
    )
    has_passkey_history = passkey_service.counted_passkeys(request.user).exists()
    has_active_passkey = passkeys.filter(revoked_at__isnull=True).exists()
    has_active_recovery = bool(passkey_service.active_recovery(request))
    has_active_pairing = bool(passkey_service.active_pairing(request))
    # Twee formulieren op één pagina. Zonder actieveld zou het ene formulier
    # bij het opslaan van het andere als leeg worden gelezen.
    action = _posted_action(request, "email")
    email_form = AccountEmailForm(
        request.POST if action == "email" else None, user=request.user
    )
    payout_account = getattr(request.user, "payout_account", None)
    payout_form = PayoutAccountForm(
        request.POST if action == "uitbetaling" else None,
        instance=payout_account,
        account_name=request.user.get_full_name(),
        prefix="uitbetaling",
    )

    if request.method == "POST" and action == "uitbetaling_wissen" and payout_account:
        try:
            require_recent_passkey(
                request,
                purpose="payout_account",
                consume=True,
            )
        except PermissionDenied as exc:
            messages.error(request, str(exc))
            return redirect("passkey_manage")
        details = {"iban_laatste_vier": iban_tools.last_digits(payout_account.iban)}
        payout_account.delete()
        record_event("account.payout_removed", target=request.user, details=details)
        messages.success(request, "Je uitbetaalgegevens zijn verwijderd.")
        return redirect("passkey_manage")

    if request.method == "POST" and action == "uitbetaling" and payout_form.is_valid():
        try:
            require_recent_passkey(
                request,
                purpose="payout_account",
                consume=True,
            )
        except PermissionDenied as exc:
            payout_form.add_error(None, str(exc))
        else:
            account = payout_form.save(commit=False)
            account.user = request.user
            account.filled_by = None
            matches = names_look_alike(
                account.holder_name, request.user.get_full_name()
            )
            # Elke wijziging vraagt opnieuw een controle: anders zou een
            # goedgekeurde tenaamstelling blijven gelden voor een ander nummer.
            # Zelf opgegeven is genoeg om mee uit te betalen. Alleen een
            # tenaamstelling die afwijkt van de accountnaam wacht op een
            # beheerder, en die beoordeelt niet of het nummer klopt maar of we
            # geld naar iemand anders overmaken.
            account.check_status = (
                PayoutAccount.Check.SELF_DECLARED
                if matches
                else PayoutAccount.Check.MISMATCH
            )
            account.checked_by = None
            account.checked_at = None
            account.save()
            record_event(
                "account.payout_updated",
                target=request.user,
                details={
                    "iban_laatste_vier": iban_tools.last_digits(account.iban),
                    "in_sepa": account.in_sepa,
                    "naam_komt_overeen": matches,
                },
            )
            messages.success(
                request,
                "Je uitbetaalgegevens zijn opgeslagen. Een beheerder controleert ze.",
            )
            return redirect(_safe_next(request) or "passkey_manage")
    if request.method == "POST" and action == "uitbetaling" and payout_form.errors:
        # Vanuit de welkomstwizard: terug naar de wizard met de fout, in plaats
        # van midden in Mijn account te belanden (productie-audit).
        next_url = _safe_next(request)
        if next_url and next_url.startswith(reverse("welcome")):
            errors = [error for field in payout_form.errors.values() for error in field]
            messages.error(request, errors[0] if errors else "Controleer je rekeningnummer.")
            return redirect(next_url)

    if request.method == "POST" and action == "email" and email_form.is_valid():
        new_email = email_form.cleaned_data["email"]
        old_email = request.user.email or None
        if new_email == old_email:
            messages.info(request, "Het e-mailadres is niet gewijzigd.")
            return redirect("passkey_manage")
        try:
            require_recent_passkey(
                request,
                purpose="account_email",
                consume=True,
            )
            with transaction.atomic():
                account = User.objects.select_for_update().get(pk=request.user.pk)
                old_email = account.email or None
                account.email = new_email
                account.save(update_fields=("email",))
                change = (
                    "toegevoegd"
                    if not old_email and new_email
                    else "verwijderd"
                    if old_email and not new_email
                    else "gewijzigd"
                )
                record_event(
                    "account.email_updated",
                    target=account,
                    details={"change": change},
                )
        except PermissionDenied as exc:
            email_form.add_error(None, str(exc))
        except IntegrityError:
            email_form.add_error(
                "email",
                "Dit e-mailadres wordt al door een ander account gebruikt.",
            )
        else:
            messages.success(
                request,
                "Je e-mailadres is verwijderd."
                if not new_email
                else "Je e-mailadres is opgeslagen.",
            )
            return redirect("passkey_manage")

    return render(
        request,
        "uren/passkeys.html",
        {
            "email_form": email_form,
            "payout_form": payout_form,
            "payout_account": payout_account,
            "payout_passkey_required": passkey_required(
                request.user,
                purpose="payout_account",
            ),
            "email_recovery_available": bool(settings.EMAIL_HOST),
            "passkeys": passkeys,
            "has_active_passkey": has_active_passkey,
            # De server weigert het loskoppelen van het laatste toestel; zonder
            # dit aantal zou de knop toch verschijnen en altijd falen.
            "active_passkey_count": passkeys.filter(revoked_at__isnull=True).count(),
            "account_email_passkey_required": passkey_required(
                request.user,
                purpose="account_email",
            ),
            "registration_blocked": (
                has_passkey_history
                and not has_active_passkey
                and not has_active_recovery
                and not has_active_pairing
            ),
            "can_add": not has_passkey_history
            or has_active_recovery
            or has_active_pairing
            or bool(recent_passkey(request)),
            "recovery": request.user.passkey_recoveries.order_by("-requested_at").first(),
            # Wat de vrijwilliger met een herstel kan: wachten, de link van de
            # beheerder openen, of (na afwijzing, gebruik of verlopen) opnieuw
            # hulp vragen. Een verlopen goedkeuring liet iemand eerder vastzitten.
            "recovery_state": _recovery_state(request.user),
        },
    )


@require_POST
@active_operator_required
@never_cache
def passkey_pairing_create(request):
    source_passkey = require_recent_passkey(
        request,
        purpose="passkey_management",
        always=True,
    )
    if source_passkey is None:
        # Een tweede toestel koppelen gaat via een gekoppeld toestel. Zonder
        # passkey (kan in de stand "optioneel") koppel je gewoon dit toestel.
        raise PermissionDenied("Koppel eerst dit toestel; daarna kun je er een tweede mee koppelen.")
    now = timezone.now()
    PasskeyPairing.objects.filter(
        user=request.user,
        used_at__isnull=True,
        expires_at__gt=now,
    ).update(expires_at=now)
    raw = secrets.token_urlsafe(32)
    pairing = PasskeyPairing.objects.create(
        user=request.user,
        source_passkey=source_passkey,
        token_hash=hash_token(raw),
        expires_at=now + timedelta(minutes=10),
    )
    pairing_url = crew_absolute_uri(
        request,
        reverse("passkey_pairing_claim", args=[raw])
    )
    image = qrcode.make(
        pairing_url,
        image_factory=qrcode.image.svg.SvgPathImage,
        box_size=8,
        border=2,
    )
    output = io.BytesIO()
    image.save(output)
    qr_data_url = (
        "data:image/svg+xml;base64,"
        + base64.b64encode(output.getvalue()).decode()
    )
    record_event(
        "passkey.pairing_created",
        target=pairing,
        details={"source_passkey": source_passkey.pk},
    )
    return render(
        request,
        "uren/passkey_pair_created.html",
        {
            "pairing_url": pairing_url,
            "qr_data_url": qr_data_url,
            "expires_at": pairing.expires_at,
        },
    )


@active_operator_required
@never_cache
def passkey_pairing_claim(request, token):
    pairing = (
        PasskeyPairing.objects.select_related("source_passkey")
        .filter(
            user=request.user,
            token_hash=hash_token(token),
            used_at__isnull=True,
            expires_at__gt=timezone.now(),
            source_passkey__revoked_at__isnull=True,
        )
        .first()
    )
    if not pairing:
        return render(
            request,
            "uren/proof_error.html",
            {"error": "Deze koppellink is ongeldig, verlopen of al gebruikt."},
            status=403,
        )
    request.session["passkey_pairing_id"] = pairing.pk
    request.session["passkey_pairing_until"] = int(pairing.expires_at.timestamp())
    return redirect("passkey_pairing_finish")


@active_operator_required
@never_cache
def passkey_pairing_finish(request):
    pairing = passkey_service.active_pairing(request)
    if not pairing:
        return render(
            request,
            "uren/proof_error.html",
            {"error": "Deze koppellink is ongeldig, verlopen of al gebruikt."},
            status=403,
        )
    return render(
        request,
        "uren/passkey_pair_finish.html",
        {"pairing": pairing},
    )


@require_POST
@active_operator_required
def passkey_self_revoke(request, passkey_id):
    require_recent_passkey(
        request,
        purpose="passkey_management",
        always=True,
    )
    with transaction.atomic():
        passkey = get_object_or_404(
            Passkey.objects.select_for_update(),
            pk=passkey_id,
            user=request.user,
            revoked_at__isnull=True,
        )
        active_ids = list(
            request.user.passkeys.select_for_update()
            .filter(revoked_at__isnull=True)
            .values_list("pk", flat=True)
        )
        if len(active_ids) <= 1:
            messages.error(
                request,
                "Koppel eerst een ander toestel voordat je dit laatste toestel loskoppelt.",
            )
            return redirect("passkey_manage")
        passkey.revoked_at = timezone.now()
        passkey.save(update_fields=("revoked_at",))
        record_event("passkey.revoked", target=passkey)
    messages.success(request, f"{passkey.name} is losgekoppeld.")
    return redirect("passkey_manage")


@require_POST
@active_operator_required
def passkey_recovery_request(request):
    limited = enforce(request, PUBLIC_FORM, f"ip:{ip_identity(request)}")
    if limited:
        return limited
    request.user.passkey_recoveries.filter(
        status=PasskeyRecovery.Status.APPROVED, expires_at__lte=timezone.now(),
    ).update(status=PasskeyRecovery.Status.REJECTED, token_hash="")
    existing = request.user.passkey_recoveries.filter(
        status__in=(PasskeyRecovery.Status.PENDING, PasskeyRecovery.Status.APPROVED)
    ).first()
    if not existing:
        recovery = PasskeyRecovery.objects.create(user=request.user)
        record_event("passkey.recovery_requested", target=recovery)
    messages.success(request, "Een beheerder beoordeelt je herstelverzoek.")
    return redirect("passkey_manage")


@active_operator_required
@never_cache
def passkey_recovery_authorize(request, token):
    recovery = PasskeyRecovery.objects.filter(
        user=request.user,
        status=PasskeyRecovery.Status.APPROVED,
        token_hash=hash_token(token),
        expires_at__gt=timezone.now(),
        used_at__isnull=True,
    ).first()
    if not recovery:
        return render(
            request,
            "uren/proof_error.html",
            {"error": "Deze link voor een nieuw toestel is ongeldig of verlopen."},
            status=403,
        )
    request.session["passkey_recovery_until"] = int(
        (timezone.now() + timedelta(minutes=10)).timestamp()
    )
    request.session["passkey_recovery_id"] = recovery.pk
    messages.info(request, "Koppel binnen tien minuten een nieuw toestel.")
    return redirect("passkey_manage")


@never_cache
def admin_password_reset_confirm(request, token):
    token_hash = hash_token(token)
    grant = (
        PasswordResetGrant.objects.select_related("user")
        .filter(
            token_hash=token_hash,
            used_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        .first()
    )
    if not grant or not grant.usable:
        return render(
            request,
            "uren/proof_error.html",
            {"error": "Deze herstellink is ongeldig, verlopen of al gebruikt."},
            status=403,
        )

    form = SetPasswordForm(grant.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            locked = (
                PasswordResetGrant.objects.select_for_update()
                .select_related("user")
                .filter(
                    pk=grant.pk,
                    used_at__isnull=True,
                    expires_at__gt=timezone.now(),
                )
                .first()
            )
            if not locked or not locked.usable:
                return render(
                    request,
                    "uren/proof_error.html",
                    {"error": "Deze herstellink is inmiddels gebruikt of verlopen."},
                    status=403,
                )
            locked.user.set_password(form.cleaned_data["new_password1"])
            locked.user.save(update_fields=("password",))
            used_at = timezone.now()
            PasswordResetGrant.objects.filter(
                user=locked.user,
                used_at__isnull=True,
            ).update(used_at=used_at)
            locked.used_at = used_at
            record_event(
                "account.password_reset_completed",
                actor=locked.user,
                target=locked.user,
                details={"grant": locked.pk},
            )
        _end_user_sessions(grant.user)
        messages.success(
            request,
            "Je wachtwoord is gewijzigd. Je kunt nu opnieuw inloggen.",
        )
        return redirect("login")
    return render(
        request,
        "registration/admin_password_reset_confirm.html",
        {"form": form, "reset_user": grant.user},
    )


def brand_logo(request):
    platform = _brand_row()
    if not platform or not platform.logo:
        return redirect(static("uren/icon.svg"))
    return _brand_image_response(request, bytes(platform.logo), platform.branding_version)


def brand_icon(request, size):
    from ..branding import ICON_SIZES, render_icon

    if size not in ICON_SIZES:
        raise Http404
    platform = _brand_row()
    source = bytes((platform.app_icon or platform.logo) if platform else b"")
    if not source:
        fallback = {"32": "uren/icon-192.png", "180": "uren/apple-touch-icon.png", "192": "uren/icon-192.png",
                    "512": "uren/icon-512.png", "maskable-512": "uren/icon-maskable-512.png"}[size]
        return redirect(static(fallback))
    data = render_icon(
        source,
        ICON_SIZES[size],
        platform.icon_background,
        maskable=size.startswith("maskable"),
        version=platform.branding_version,
    )
    return _brand_image_response(request, data, f"{platform.branding_version}-{size}")


@login_required
def welcome(request):
    """First visit: three short steps instead of a page full of settings.

    1. put the app on the home screen, 2. add a passkey, 3. the bank account
    (only when money can be paid out to this person). Every step can be
    skipped; the account page keeps all of it.
    """
    if not request.user.is_active_operator:
        return redirect("dashboard")
    passkeys = passkey_service.counted_passkeys(request.user)
    has_active_passkey = passkeys.filter(revoked_at__isnull=True).exists()
    has_history = passkeys.exists()
    needs_payout = payout_account_missing(request.user) or (
        request.user.is_volunteer
        and not request.user.credits_excluded
        and not request.user.badge_only
        and CreditsPage.objects.filter(pk=1, enabled=True).exists()
        and CreditType.objects.filter(active=True, payable=True).exists()
        and not PayoutAccount.objects.filter(user=request.user).exists()
    )
    steps = [step for step in WELCOME_STEPS if step != "rekening" or needs_payout]
    # Zijn passkeys optioneel, dan blijft de stap staan maar als keuze: de
    # tekst zegt dat het mag en niet hoeft.
    passkeys_optional = PlatformSettings.current().passkey_policy in (
        PlatformSettings.PasskeyPolicy.OPTIONAL,
        PlatformSettings.PasskeyPolicy.DISABLED,
    )
    step = request.GET.get("stap", steps[0])
    if step not in steps:
        step = steps[0]
    index = steps.index(step)
    next_url = (
        f"{reverse('welcome')}?stap={steps[index + 1]}" if index + 1 < len(steps) else reverse("dashboard")
    )
    payout_form = None
    if step == "rekening":
        payout_form = PayoutAccountForm(
            instance=getattr(request.user, "payout_account", None),
            account_name=request.user.get_full_name(),
            prefix="uitbetaling",
        )
    return render(
        request,
        "uren/welcome.html",
        {
            "step": step,
            "steps": steps,
            "step_number": index + 1,
            "step_states": [
                "done" if i < index else "current" if i == index else "" for i in range(len(steps))
            ],
            "next_url": next_url,
            "previous_url": f"{reverse('welcome')}?stap={steps[index - 1]}" if index else "",
            "has_active_passkey": has_active_passkey,
            "passkeys_optional": passkeys_optional,
            "can_add": not has_history or bool(recent_passkey(request)),
            "registration_blocked": has_history and not has_active_passkey,
            "payout_form": payout_form,
            "payout_blocked": not has_active_passkey
            and passkey_required(request.user, purpose="payout_account"),
        },
    )
