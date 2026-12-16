"""Beheer: accounts, uitnodigingen, beveiliging, passkeys, platform, seizoen en instellingen."""

import re
import secrets
from datetime import datetime, time, timedelta
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import (
    Case,
    IntegerField,
    Q,
    Value,
    When,
)
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .. import iban as iban_tools
from ..audit import record_event
from ..decorators import (
    admin_required,
)
from ..exports import export_credits, export_queryset
from ..forms import (
    AuditFilterForm,
    BrandingForm,
    ExportFilterForm,
    PasskeyPolicyForm,
    PasskeyUserPolicyForm,
    PayoutSettingsForm,
    PlatformSettingsForm,
    SeasonCloseForm,
    SeasonSettingsForm,
)
from ..models import (
    AuditEvent,
    CreditPayoutBatch,
    CreditPayoutBatchLine,
    Invitation,
    Kiosk,
    Location,
    NFCTag,
    Passkey,
    PasskeyRecovery,
    PasswordResetGrant,
    PlatformSettings,
    TimeEntry,
    User,
    VolunteerBadge,
)
from ..payouts import (
    accounts_with_credits,
)
from ..rate_limits import (
    EXPORT,
    enforce,
    user_identity,
)
from ..security import (
    hash_token,
    require_recent_passkey,
)
from ..services import (
    other_active_admin_exists,
)
from ..timeutils import format_datetime
from .common import (
    _account_modules,
    _account_rows,
    _alert_other_admins,
    _apply_export_filters,
    _close_season_for_everyone,
    _credits_admin_context,
    _deliver_export,
    _end_user_sessions,
    _freeze_credits,
    _invitation_expiry_context,
    _next_season_name,
    _passkey_policy_rows,
    _posted_action,
    _practice_summary,
    _render_admin_dashboard,
    _safe_next,
    crew_absolute_uri,
    season_close_summary,
)


@admin_required
def platform_settings_edit(request):
    platform, _ = PlatformSettings.objects.get_or_create(
        pk=1,
        defaults={"name": settings.PASSKEY_RP_NAME},
    )
    action = _posted_action(request, "platform")
    form = PlatformSettingsForm(
        request.POST if action == "platform" else None, instance=platform
    )
    payout_form = PayoutSettingsForm(
        request.POST if action == "uitbetaling" else None,
        instance=platform,
        prefix="uitbetaling",
    )
    if request.method == "POST" and action == "platform" and form.is_valid():
        require_recent_passkey(request)
        platform = form.save(commit=False)
        platform.updated_by = request.user
        platform.save()
        record_event(
            "platform.updated",
            target=platform,
            details={"name": platform.name, "slogan": platform.slogan},
        )
        messages.success(request, "De platformnaam en slogan zijn bijgewerkt.")
        return redirect("platform_settings_edit")
    if (
        request.method == "POST"
        and action == "uitbetaling"
        and payout_form.is_valid()
    ):
        require_recent_passkey(request)
        required_before = PlatformSettings.objects.filter(
            pk=1, payout_account_required=True
        ).exists()
        platform = payout_form.save(commit=False)
        platform.updated_by = request.user
        platform.save()
        record_event(
            "platform.payout_updated",
            target=platform,
            details={
                "debtor_name": platform.payout_debtor_name,
                "iban_laatste_vier": iban_tools.last_digits(
                    platform.payout_debtor_iban
                ),
                "sepa_format": platform.sepa_format,
            },
        )
        if platform.payout_account_required != required_before:
            record_event(
                "platform.payout_requirement_updated",
                target=platform,
                details={"required": platform.payout_account_required},
            )
        messages.success(request, "De uitbetaalrekening is opgeslagen.")
        return redirect("platform_settings_edit")
    return render(
        request,
        "uren/platform_settings.html",
        {
            "form": form,
            "payout_form": payout_form,
            "platform": platform,
            "practice_summary": _practice_summary(),
            "branding_form": BrandingForm(
                prefix="merk", initial={"icon_background": platform.icon_background}
            ),
        },
    )


@admin_required
def passkey_policy_settings(request):
    platform, _ = PlatformSettings.objects.get_or_create(
        pk=1,
        defaults={"name": settings.PASSKEY_RP_NAME},
    )
    # Vóór is_valid(): het formulier zet de nieuwe waarden al op ``platform``.
    old_policy = platform.passkey_policy
    old_reason = platform.passkey_policy_reason
    form = PasskeyPolicyForm(request.POST or None, instance=platform)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(
            request,
            purpose="security_policy",
            consume=True,
            always=True,
        )
        platform = form.save(commit=False)
        platform.passkey_policy_updated_by = request.user
        platform.passkey_policy_updated_at = timezone.now()
        platform.save()
        record_event(
            "security.passkey_policy_updated",
            target=platform,
            details={
                "old_policy": old_policy,
                "new_policy": platform.passkey_policy,
                "old_reason": old_reason,
                "reason": platform.passkey_policy_reason,
            },
        )
        if platform.passkey_policy == PlatformSettings.PasskeyPolicy.DISABLED:
            messages.warning(
                request,
                "De noodstand is actief. Gewone acties vragen tijdelijk geen passkey.",
            )
        else:
            messages.success(request, "Het passkeybeleid is bijgewerkt.")
        return redirect("passkey_policy_settings")
    return render(
        request,
        "uren/passkey_policy_settings.html",
        {
            "form": form,
            "platform": platform,
            "policy_rows": _passkey_policy_rows(platform),
        },
    )


@require_POST
@admin_required
def passkey_user_policy_update(request, user_id):
    account = get_object_or_404(
        User.objects.exclude(status=User.Status.DELETED),
        pk=user_id,
    )
    platform = PlatformSettings.current()
    if platform.passkey_policy != PlatformSettings.PasskeyPolicy.FLEXIBLE:
        # Zonder deze grendel zou een POST buiten de interface om een
        # instelling opslaan die vervolgens nergens wordt gelezen.
        messages.error(
            request,
            "Zet het platformbeleid eerst op ‘Uitzonderingen voor vrijwilligers "
            "toestaan’; anders heeft een instelling per account geen effect.",
        )
        return redirect(f"{reverse('passkey_policy_settings')}#account-{account.pk}")

    form = PasskeyUserPolicyForm(
        request.POST,
        instance=account,
        prefix=f"account-{account.pk}",
        platform_policy=platform.passkey_policy,
    )
    if not form.is_valid():
        error = next(
            (
                str(message)
                for messages_list in form.errors.values()
                for message in messages_list
            ),
            "Controleer de gekozen passkey-instelling.",
        )
        messages.error(request, error)
        return redirect(f"{reverse('passkey_policy_settings')}#account-{account.pk}")

    require_recent_passkey(
        request,
        purpose="security_policy",
        always=True,
    )
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=account.pk)
        # Vóór is_valid(): het formulier zet de nieuwe waarden al op ``locked``.
        old = {
            "requirement": locked.passkey_requirement,
            "reason": locked.passkey_exemption_reason,
            "exempt_until": (
                locked.passkey_exempt_until.isoformat()
                if locked.passkey_exempt_until
                else None
            ),
        }
        locked_form = PasskeyUserPolicyForm(
            request.POST,
            instance=locked,
            prefix=f"account-{locked.pk}",
            platform_policy=platform.passkey_policy,
        )
        if not locked_form.is_valid():
            raise ValidationError("De passkey-instelling kon niet worden opgeslagen.")
        locked = locked_form.save(commit=False)
        locked.passkey_policy_updated_by = request.user
        locked.passkey_policy_updated_at = timezone.now()
        locked.save(
            update_fields=(
                "passkey_requirement",
                "passkey_exemption_reason",
                "passkey_exempt_until",
                "passkey_policy_updated_by",
                "passkey_policy_updated_at",
            )
        )
        record_event(
            "security.passkey_exception_updated",
            target=locked,
            details={
                "old": old,
                "new": {
                    "requirement": locked.passkey_requirement,
                    "reason": locked.passkey_exemption_reason,
                    "exempt_until": (
                        locked.passkey_exempt_until.isoformat()
                        if locked.passkey_exempt_until
                        else None
                    ),
                },
            },
        )
    messages.success(
        request,
        f"Het passkeybeleid voor {locked.get_full_name()} is bijgewerkt.",
    )
    return redirect(f"{reverse('passkey_policy_settings')}#account-{locked.pk}")


@require_POST
@admin_required
def passkey_recovery_approve(request, recovery_id):
    require_recent_passkey(request)
    with transaction.atomic():
        # Ook een goedgekeurd maar ongebruikt herstel: de link is maar één keer
        # te zien, en wie hem kwijt is moet een nieuwe kunnen krijgen.
        recovery = get_object_or_404(
            PasskeyRecovery.objects.select_for_update(),
            pk=recovery_id,
            status__in=(PasskeyRecovery.Status.PENDING, PasskeyRecovery.Status.APPROVED),
            used_at__isnull=True,
        )
        # Wie net een herstellink voor dit account maakte, keurt het herstel
        # van de passkey niet zelf goed: samen geven die twee stappen één
        # persoon volledige toegang tot het account van een ander.
        if (
            recovery.user_id != request.user.pk
            and PasswordResetGrant.objects.filter(
                user_id=recovery.user_id,
                created_by=request.user,
                created_at__gte=timezone.now() - timedelta(days=1),
            ).exists()
            and other_active_admin_exists(request.user)
        ):
            messages.error(
                request,
                "Je maakte zelf een herstellink voor dit account. Laat een andere beheerder dit herstel goedkeuren.",
            )
            return redirect("admin_accounts")
        if recovery.user_id == request.user.pk:
            raise PermissionDenied("Je eigen herstel keurt een andere beheerder goed.")
        raw = secrets.token_urlsafe(32)
        recovery.status = PasskeyRecovery.Status.APPROVED
        recovery.approved_by = request.user
        recovery.approved_at = timezone.now()
        recovery.token_hash = hash_token(raw)
        recovery.expires_at = timezone.now() + timedelta(hours=1)
        recovery.save()
        record_event("passkey.recovery_approved", target=recovery)
        if recovery.user.is_admin:
            _alert_other_admins(
                request.user,
                "Passkeyherstel voor een beheerder",
                f"{request.user.get_full_name()} keurde het passkeyherstel van beheerder {recovery.user.get_full_name()} goed.",
            )
    recovery_url = crew_absolute_uri(
        request,
        reverse("passkey_recovery_authorize", args=[raw])
    )
    return render(
        request,
        "uren/device_created.html",
        {
            "done_url": reverse('admin_accounts'),
            "title": "Nieuw toestel toegestaan",
            "explanation": "Geef deze link alleen aan de persoon zelf. Die opent hem op het nieuwe toestel en koppelt dat meteen. De link werkt één uur.",
            "device_url": recovery_url,
        },
    )


@require_POST
@admin_required
def passkey_recovery_reject(request, recovery_id):
    require_recent_passkey(request)
    with transaction.atomic():
        recovery = get_object_or_404(
            PasskeyRecovery.objects.select_for_update(),
            pk=recovery_id,
            status=PasskeyRecovery.Status.PENDING,
        )
        recovery.status = PasskeyRecovery.Status.REJECTED
        recovery.token_hash = ""
        recovery.expires_at = None
        recovery.save(update_fields=("status", "token_hash", "expires_at"))
        record_event("passkey.recovery_rejected", target=recovery)
    messages.success(request, "Het herstelverzoek is afgewezen.")
    return redirect("admin_accounts")


@require_POST
@admin_required
def passkey_revoke(request, passkey_id):
    require_recent_passkey(request)
    with transaction.atomic():
        passkey = get_object_or_404(
            Passkey.objects.select_for_update(),
            pk=passkey_id,
            revoked_at__isnull=True,
        )
        if passkey.user_id == request.user.pk:
            active_ids = list(
                request.user.passkeys.select_for_update()
                .filter(revoked_at__isnull=True)
                .values_list("pk", flat=True)
            )
            if len(active_ids) <= 1:
                messages.error(
                    request,
                    "Koppel eerst een ander toestel voordat je je laatste toestel loskoppelt.",
                )
                return redirect("admin_accounts")
        passkey.revoked_at = timezone.now()
        passkey.save(update_fields=("revoked_at",))
        record_event("passkey.revoked", target=passkey)
    messages.success(request, "Het toestel is losgekoppeld.")
    return redirect("admin_accounts")


@admin_required
def admin_dashboard(request):
    return _render_admin_dashboard(
        request, request.GET.get("deel", ""), request.GET.get("fase", "")
    )


@admin_required
def admin_activity(request):
    """Doorzoekbaar auditlog.

    Een ongefilterde lijst van de laatste 200 regels is bij een bewaartermijn
    van jaren onbruikbaar zodra je iets concreets wilt terugvinden.
    """
    form = AuditFilterForm(request.GET or None)
    # ``sequence`` is de enige strikt monotone ketenpositie. Sorteren op
    # ``occurred_at`` plus de willekeurig sorterende UUID-sleutel kan
    # gebeurtenissen binnen dezelfde microseconde omdraaien.
    events = AuditEvent.objects.select_related("actor").order_by("-sequence")
    if form.is_valid():
        filters = form.cleaned_data
        if filters.get("actor"):
            events = events.filter(actor=filters["actor"])
        if filters.get("action"):
            events = events.filter(action__startswith=filters["action"])
        if filters.get("date_from"):
            events = events.filter(occurred_at__date__gte=filters["date_from"])
        if filters.get("date_through"):
            events = events.filter(occurred_at__date__lte=filters["date_through"])
        if filters.get("search"):
            term = filters["search"]
            events = events.filter(
                Q(action__icontains=term)
                | Q(target_type__icontains=term)
                | Q(target_id__icontains=term)
            )

    paginator = Paginator(events, 100)
    page = paginator.get_page(request.GET.get("pagina"))
    query = request.GET.copy()
    query.pop("pagina", None)
    return render(
        request,
        "uren/admin_activity.html",
        {
            "form": form,
            "events": page.object_list,
            "page": page,
            "querystring": query.urlencode(),
            "total": paginator.count,
        },
    )


@require_POST
@admin_required
def crew_add_badge_person(request):
    """Iemand zonder smartphone toevoegen: een account dat niet kan inloggen
    en alleen met een pasje klokt. Voorheen kon zo iemand alleen via een
    uitnodiging op andermans telefoon een account krijgen."""
    require_recent_passkey(request)
    full_name = " ".join(request.POST.get("full_name", "").split())[:150]
    if len(full_name) < 2:
        messages.error(request, "Vul de naam in.")
        return redirect(f"{reverse('admin_accounts')}?pasjeshouder=1")
    base = re.sub(r"[^a-z0-9]+", "", full_name.lower())[:20] or "pasje"
    username, suffix = base, 1
    while User.objects.filter(username__iexact=username).exists():
        suffix += 1
        username = f"{base}{suffix}"
    account = User(
        username=username,
        full_name=full_name,
        status=User.Status.ACTIVE,
        is_volunteer=True,
        badge_only=True,
    )
    account.set_unusable_password()
    account.save()
    record_event("account.badge_person_created", target=account, details={"name": full_name})
    messages.success(request, f"{full_name} is toegevoegd. Geef nu een pasje uit.")
    return redirect(f"{reverse('admin_badges')}?voor={account.pk}&nieuw=1")


@admin_required
def admin_accounts(request):
    accounts, protected_admin_id, blocked_ids = _account_rows(
        request,
        User.objects.exclude(status=User.Status.DELETED)
        # Wie op een beheerder wacht staat bovenaan.
        .annotate(
            status_priority=Case(
                When(status=User.Status.PENDING, then=Value(0)),
                When(status=User.Status.ACTIVE, then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            )
        )
        .order_by("status_priority", "full_name"),
    )
    return render(
        request,
        "uren/admin_accounts.html",
        {
            "accounts": accounts,
            "protected_admin_id": protected_admin_id,
            "hours_reset_blocked_count": len(blocked_ids),
            "recoveries": PasskeyRecovery.objects.filter(
                Q(status=PasskeyRecovery.Status.PENDING)
                | Q(
                    status=PasskeyRecovery.Status.APPROVED,
                    used_at__isnull=True,
                    expires_at__gt=timezone.now(),
                )
            ).select_related("user").order_by("requested_at"),
            "invitations": Invitation.objects.filter(
                used_at__isnull=True,
                revoked_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            .select_related("created_by")
            .order_by("-created_at"),
            **_invitation_expiry_context(),
        },
    )


@admin_required
def account_detail(request, account_id):
    """Eén account beheren: rechten, toegang, uren en verwijderen. Opent als
    dialoog vanuit Crew; zonder JavaScript als gewone pagina."""
    accounts, protected_admin_id, _ = _account_rows(
        request,
        User.objects.exclude(status=User.Status.DELETED).filter(pk=account_id),
    )
    if not accounts:
        raise Http404
    return render(
        request,
        "uren/admin_account.html",
        {
            "account": accounts[0],
            "protected_admin_id": protected_admin_id,
            "account_modules": _account_modules(accounts[0]),
        },
    )


@require_POST
@admin_required
def account_hours_reset(request, user_id):
    require_recent_passkey(request)
    if PlatformSettings.current().practice_active:
        messages.error(request, "Beëindig eerst de oefenmodus; daarna kun je de urentellers resetten.")
        return redirect("admin_accounts")
    with transaction.atomic():
        account = get_object_or_404(
            User.objects.select_for_update(),
            pk=user_id,
        )
        if account.status == User.Status.DELETED:
            messages.error(request, "Een verwijderd account kan niet worden gereset.")
            return redirect("admin_accounts")
        unresolved = (
            TimeEntry.objects.select_for_update()
            .filter(volunteer=account)
            .filter(
                Q(ended_at__isnull=True)
                | Q(status=TimeEntry.Status.PENDING)
            )
        )
        if unresolved.exists():
            messages.error(
                request,
                "Klok deze persoon uit en beoordeel alle openstaande uren voordat je de teller op nul zet.",
            )
            return redirect("admin_accounts")
        previous_cycle = account.current_hours_cycle
        now = timezone.now()
        _freeze_credits(account, request.user)
        from ..seasons import current_season_name, record_closed_season, season_start

        record_closed_season(
            account,
            name=current_season_name(season_start(account)),
            ended_at=now,
            actor=request.user,
        )
        account.current_hours_cycle += 1
        account.hours_cycle_started_at = now
        account.save(
            update_fields=("current_hours_cycle", "hours_cycle_started_at")
        )
        record_event(
            "account.hours_reset",
            target=account,
            details={
                "previous_cycle": previous_cycle,
                "new_cycle": account.current_hours_cycle,
                "reset_at": now.isoformat(),
            },
        )
    messages.success(
        request,
        f"Het seizoen van {account.get_full_name()} is afgesloten; de teller staat weer op nul. "
        "De eerdere uren blijven zichtbaar en beschikbaar voor export.",
    )
    return redirect("admin_accounts")


@require_POST
@admin_required
def all_account_hours_reset(request):
    require_recent_passkey(request)
    return _close_season_for_everyone(request, back="admin_accounts")


@admin_required
def season_close(request):
    """Begeleide stap "Seizoen afsluiten".

    Toont de checklist en sluit met bevestiging en passkey het seizoen voor
    iedereen af; dat is dezelfde reset als "Alle urentellers op nul" onder
    Mensen & toegang (``_close_season_for_everyone``). Het tweede formulier op
    de pagina zet de naam en einddatum van het seizoen en de automatische
    goedkeuring van bewezen uren.
    """
    from ..seasons import current_season_name, platform_season_totals

    platform, _ = PlatformSettings.objects.get_or_create(
        pk=1, defaults={"name": settings.PASSKEY_RP_NAME}
    )
    action = _posted_action(request, "afsluiten")
    current_name = platform_season_totals()["name"]
    settings_form = SeasonSettingsForm(
        request.POST if request.method == "POST" and action == "instellingen" else None,
        instance=platform,
    )
    close_form = SeasonCloseForm(
        request.POST if request.method == "POST" and action == "afsluiten" else None,
        initial={
            "season_name": current_name,
            # Het volgende seizoen: dit jaartal, of het volgende als het
            # huidige seizoen al zo heet (afsluiten na het festival).
            "next_season_name": _next_season_name(current_name),
        },
    )
    if request.method == "POST":
        require_recent_passkey(request)
        if action == "instellingen" and settings_form.is_valid():
            before = {
                "season_name": platform.season_name,
                "season_ends_on": platform.season_ends_on.isoformat() if platform.season_ends_on else None,
                "auto_approve_proven": platform.auto_approve_proven,
                "auto_approve_manual_clock": platform.auto_approve_manual_clock,
            }
            platform = settings_form.save(commit=False)
            platform.updated_by = request.user
            platform.save()
            record_event(
                "platform.season_updated",
                target=platform,
                details={
                    "before": before,
                    "season_name": platform.season_name,
                    "season_ends_on": platform.season_ends_on.isoformat() if platform.season_ends_on else None,
                    "auto_approve_proven": platform.auto_approve_proven,
                    "auto_approve_manual_clock": platform.auto_approve_manual_clock,
                },
            )
            messages.success(request, "De seizoensinstellingen zijn opgeslagen.")
            return redirect("season_close")
        if action == "afsluiten" and close_form.is_valid():
            return _close_season_for_everyone(
                request,
                back="season_close",
                season_name=close_form.cleaned_data["season_name"],
                next_season_name=close_form.cleaned_data["next_season_name"],
            )
    return render(
        request,
        "uren/season_close.html",
        {
            "summary": season_close_summary(),
            "settings_form": settings_form,
            "close_form": close_form,
            "season_name": current_name or current_season_name(),
            "platform": platform,
            **_credits_admin_context("seizoen"),
        },
        status=400 if request.method == "POST" else 200,
    )


@require_POST
@admin_required
def admin_password_reset_create(request, user_id):
    require_recent_passkey(request)
    # Een verwijderd account is geanonimiseerd en komt nooit meer tot leven.
    user = get_object_or_404(User.objects.exclude(status=User.Status.DELETED), pk=user_id)
    raw = secrets.token_urlsafe(32)
    grant = PasswordResetGrant.objects.create(
        user=user,
        token_hash=hash_token(raw),
        created_by=request.user,
        expires_at=timezone.now() + timedelta(hours=1),
    )
    record_event(
        "account.password_reset_created",
        target=user,
        details={"grant": grant.pk, "expires_at": grant.expires_at.isoformat()},
    )
    if user.is_admin:
        _alert_other_admins(
            request.user,
            "Herstellink voor een beheerder",
            f"{request.user.get_full_name()} maakte een wachtwoordherstellink voor beheerder {user.get_full_name()}.",
        )
    reset_url = crew_absolute_uri(
        request,
        reverse("admin_password_reset_confirm", args=[raw])
    )
    return render(
        request,
        "uren/device_created.html",
        {
            "done_url": reverse('admin_accounts'),
            "title": "Herstellink aangemaakt",
            "explanation": (
                "Geef deze eenmalige link alleen aan de accounteigenaar. "
                "De link verloopt over één uur."
            ),
            "device_url": reset_url,
            "device_label": "Eenmalige herstellink",
        },
    )


@require_POST
@admin_required
def account_delete(request, user_id):
    require_recent_passkey(request)
    if user_id == request.user.pk:
        messages.error(request, "Je kunt je eigen account niet verwijderen.")
        return redirect("admin_accounts")
    with transaction.atomic():
        # Vergrendel alle actieve beheerders zodat twee gelijktijdige
        # verwijderacties nooit samen de laatste beheerder kunnen weghalen.
        active_admin_ids = list(
            User.objects.select_for_update()
            .filter(
                is_admin=True,
                status=User.Status.ACTIVE,
                is_active=True,
            )
            .values_list("pk", flat=True)
        )
        account = get_object_or_404(
            User.objects.select_for_update(),
            pk=user_id,
        )
        if account.status == User.Status.DELETED:
            messages.info(request, "Dit account was al verwijderd.")
            return redirect("admin_accounts")
        if CreditPayoutBatchLine.objects.filter(user=account, batch__status=CreditPayoutBatch.Status.FINAL).exists():
            messages.error(request, "Rond eerst de openstaande bankopdracht af of draai deze terug voordat je dit account verwijdert.")
            return redirect("admin_accounts")
        if TimeEntry.objects.select_for_update().filter(
            volunteer=account,
            ended_at__isnull=True,
        ).exists():
            messages.error(
                request,
                "Dit account heeft nog een lopende registratie. Klok de persoon eerst uit.",
            )
            return redirect("admin_accounts")
        if account.is_active_admin and len(active_admin_ids) <= 1:
            messages.error(request, User.LAST_ACTIVE_ADMIN_ERROR)
            return redirect("admin_accounts")

        now = timezone.now()
        removed_display_name = account.get_full_name()
        old_access = {
            "had_email": bool(account.email),
            "volunteer": account.is_volunteer,
            "controller": account.is_controller,
            "admin": account.is_admin,
            "status": account.status,
        }
        account.username = f"verwijderd-{account.pk}-{secrets.token_hex(4)}"
        account.full_name = f"Verwijderd account {account.pk}"
        account.first_name = ""
        account.last_name = ""
        account.email = None
        account.status = User.Status.DELETED
        account.is_active = False
        account.is_volunteer = False
        account.is_controller = False
        account.is_admin = False
        account.passkey_requirement = User.PasskeyRequirement.INHERIT
        account.passkey_exemption_reason = ""
        account.passkey_exempt_until = None
        account.passkey_policy_updated_by = None
        account.passkey_policy_updated_at = None
        account.credits_excluded = False
        account.credits_excluded_reason = ""
        account.set_unusable_password()
        account.save()
        payout = getattr(account, "payout_account", None)
        if payout is not None:
            old_access["had_payout_account"] = True
            payout.delete()
        # De bedragen in oude uitbetaalrondes blijven staan — de boekhouding
        # moet kloppen — maar de persoonsgegevens erin niet.
        scrubbed = CreditPayoutBatchLine.objects.filter(user=account).update(
            holder_name=account.full_name,
            iban="",
            remittance_info="Geanonimiseerde uitbetaling",
        )
        if scrubbed:
            old_access["payout_lines_anonymised"] = scrubbed
        # Een pasje van een verwijderd account hoort nergens meer op te werken.
        # De rij blijft staan omdat registraties ernaar terugwijzen; de chip
        # erachter wordt onbruikbaar gemaakt.
        badges = VolunteerBadge.objects.filter(
            user=account, deleted_at__isnull=True
        ).update(
            active=False,
            revoked_at=now,
            revoked_reason="Account verwijderd",
            deleted_at=now,
            uid=None,
            encrypted_key=b"",
        )
        if badges:
            old_access["badges_revoked"] = badges
        account.passkeys.filter(revoked_at__isnull=True).update(revoked_at=now)
        # Beschikbaarheid met opmerkingen is persoonsgebonden en zonder
        # account zinloos.
        account.availabilities.all().delete()
        PasswordResetGrant.objects.filter(
            user=account,
            used_at__isnull=True,
        ).update(used_at=now)
        PasskeyRecovery.objects.filter(
            user=account,
            status__in=(
                PasskeyRecovery.Status.PENDING,
                PasskeyRecovery.Status.APPROVED,
            ),
        ).update(status=PasskeyRecovery.Status.REJECTED)
        record_event(
            "account.deleted",
            target=account,
            details=old_access,
        )
    _end_user_sessions(account)
    messages.success(
        request,
        f"Het account van {removed_display_name} is verwijderd. Historische uren en activiteiten blijven geanonimiseerd bewaard.",
    )
    return redirect("admin_accounts")


@require_POST
@admin_required
def invitation_create(request):
    require_recent_passkey(request)
    multi_use = request.POST.get("invite_type") == "general"
    from festival.access import MODULE_KEYS, MODULES_FOR_GROUP_INVITES

    roles = [
        role
        for role in ("volunteer", "controller", "admin", *MODULE_KEYS)
        if request.POST.get(role) == "on"
    ]
    # Een groepslink maakt accounts die meteen actief zijn. Daarmee deel je
    # geen toegang tot de organisatie uit, net zomin als beheerrechten.
    if multi_use and any(
        role in MODULE_KEYS and role not in MODULES_FOR_GROUP_INVITES for role in roles
    ):
        messages.error(
            request,
            "Een algemene link kan geen toegang tot de organisatie geven. Gebruik daarvoor een eenmalige uitnodiging.",
        )
        return redirect(f"{reverse('admin_accounts')}?uitnodigen=groep")
    if not roles:
        messages.error(request, "Kies minimaal één rol.")
        return redirect(f"{reverse('admin_accounts')}?uitnodigen={'groep' if request.POST.get('invite_type') == 'general' else '1'}")
    if multi_use and "admin" in roles:
        messages.error(
            request,
            "Een algemene link kan geen beheerrechten uitdelen. Gebruik daarvoor een eenmalige uitnodiging.",
        )
        return redirect(f"{reverse('admin_accounts')}?uitnodigen={'groep' if request.POST.get('invite_type') == 'general' else '1'}")
    label = request.POST.get("label", "").strip()[:120]
    if multi_use and not label:
        messages.error(request, "Geef de algemene link een herkenbare naam.")
        return redirect(f"{reverse('admin_accounts')}?uitnodigen={'groep' if request.POST.get('invite_type') == 'general' else '1'}")
    # Een algemene link maakt meteen actieve accounts aan. Zonder bovengrens is
    # één gelekte link genoeg voor onbeperkt werkende accounts, dertig dagen
    # lang. De grens is daarom verplicht en niet met een lege waarde te omzeilen.
    max_uses = None
    if multi_use:
        requested_max = (request.POST.get("max_uses") or "").strip()
        if not requested_max.isdecimal() or not 1 <= int(requested_max) <= 500:
            messages.error(
                request,
                "Geef op hoeveel accounts deze link mag aanmaken: een getal van 1 tot en met 500.",
            )
            return redirect(f"{reverse('admin_accounts')}?uitnodigen={'groep' if request.POST.get('invite_type') == 'general' else '1'}")
        max_uses = int(requested_max)
    # Een opbouwseizoen duurt drie à vier maanden; een algemene link van dertig
    # dagen verliep halverwege. Nu een einddatum naar keuze: hoogstens zes
    # maanden, standaard het einde van het seizoen (of 120 dagen). Een
    # persoonlijke link houdt 48 uur, met hoogstens veertien dagen.
    from ..seasons import (
        GENERAL_INVITE_MAX,
        PERSONAL_INVITE_DEFAULT,
        PERSONAL_INVITE_MAX,
        default_invitation_expiry,
    )

    now = timezone.now()
    requested_end = (request.POST.get("expires_on") or "").strip()
    if requested_end:
        try:
            end_day = datetime.strptime(requested_end, "%Y-%m-%d").date()
        except ValueError:
            messages.error(request, "Kies een geldige einddatum voor de link.")
            return redirect(f"{reverse('admin_accounts')}?uitnodigen={'groep' if request.POST.get('invite_type') == 'general' else '1'}")
        expires_at = timezone.make_aware(datetime.combine(end_day, time(23, 59)))
        limit = GENERAL_INVITE_MAX if multi_use else PERSONAL_INVITE_MAX
        if expires_at <= now:
            messages.error(request, "De einddatum van de link moet in de toekomst liggen.")
            return redirect(f"{reverse('admin_accounts')}?uitnodigen={'groep' if request.POST.get('invite_type') == 'general' else '1'}")
        if expires_at > now + limit + timedelta(days=1):
            messages.error(
                request,
                "Een algemene link mag hoogstens zes maanden geldig zijn."
                if multi_use
                else "Een persoonlijke uitnodiging mag hoogstens veertien dagen geldig zijn.",
            )
            return redirect(f"{reverse('admin_accounts')}?uitnodigen={'groep' if request.POST.get('invite_type') == 'general' else '1'}")
    else:
        expires_at = default_invitation_expiry(now) if multi_use else now + PERSONAL_INVITE_DEFAULT
    raw = secrets.token_urlsafe(32)
    invitation = Invitation.objects.create(
        token_hash=hash_token(raw),
        label=label,
        max_uses=max_uses,
        email=(
            None
            if multi_use
            else (request.POST.get("email") or "").strip().casefold() or None
        ),
        roles=roles,
        multi_use=multi_use,
        expires_at=expires_at,
        created_by=request.user,
    )
    if "admin" in roles:
        _alert_other_admins(
            request.user,
            "Uitnodiging met beheerrechten",
            f"{request.user.get_full_name()} maakte een uitnodiging met beheerrechten"
            + (f" ({label})" if label else "")
            + ".",
        )
    record_event(
        "account.invitation_created",
        target=invitation,
        details={
            "roles": roles,
            "multi_use": multi_use,
            "label": label,
            "max_uses": max_uses,
            "expires_at": expires_at.isoformat(),
        },
    )
    invite_url = crew_absolute_uri(request, reverse("invitation_accept", args=[raw]))
    return render(
        request,
        "uren/device_created.html",
        {
            "done_url": reverse('admin_accounts'),
            "title": (
                "Algemene uitnodigingslink gemaakt"
                if multi_use
                else "Uitnodiging aangemaakt"
            ),
            "explanation": (
                f"Met deze link kunnen {max_uses} account{'s' if max_uses != 1 else ''} "
                f"met de gekozen rechten worden aangemaakt, tot {format_datetime(expires_at)}. "
                "Daarna sluit de link zichzelf. Trek hem eerder in wanneer hij "
                "niet meer nodig is."
                if multi_use
                else "De link maakt één account met de gekozen rechten en verloopt "
                f"op {format_datetime(expires_at)}."
            ),
            "device_url": invite_url,
            # Een groepslink hoort op de poster; daarna is hij niet meer op te vragen.
            "poster_url": (
                f"{reverse('poster')}?link={quote(invite_url, safe='')}" if multi_use else ""
            ),
        },
    )


@require_POST
@admin_required
def invitation_revoke(request, invitation_id):
    require_recent_passkey(request)
    invitation = get_object_or_404(
        Invitation,
        pk=invitation_id,
        used_at__isnull=True,
        revoked_at__isnull=True,
    )
    invitation.revoked_at = timezone.now()
    invitation.save(update_fields=("revoked_at",))
    record_event("account.invitation_revoked", target=invitation)
    messages.success(request, "De uitnodiging is ingetrokken.")
    return redirect("admin_accounts")


@require_POST
@admin_required
def account_activate(request, user_id):
    require_recent_passkey(request)
    requested_roles = {
        "volunteer": request.POST.get("volunteer") == "on",
        "controller": request.POST.get("controller") == "on",
        "admin": request.POST.get("admin") == "on",
    }
    # De module Organisatie (taken en besluiten) hoort bij de festival-app en
    # staat los van de rollen hierboven; een account met alleen die module is
    # geldig.
    from festival.access import modules_of, requested_modules, sync_modules

    wanted_modules = requested_modules(request.POST)
    if not (any(requested_roles.values()) or wanted_modules):
        messages.error(request, "Een account moet minimaal één recht hebben.")
        return redirect("admin_accounts")
    requested_status = request.POST.get("status", User.Status.ACTIVE)
    if requested_status not in (User.Status.ACTIVE, User.Status.BLOCKED):
        messages.error(request, "Kies een geldige accountstatus.")
        return redirect("admin_accounts")
    badge_only = request.POST.get("badge_only") == "on"
    if badge_only and (requested_roles["controller"] or requested_roles["admin"]):
        messages.error(
            request,
            "Een controleur of beheerder moet kunnen inloggen en kan dus niet "
            "alleen met een pasje werken.",
        )
        return redirect("admin_accounts")

    with transaction.atomic():
        # Serialiseer gelijktijdige rolwijzigingen van admins, zodat twee
        # beheerders elkaar niet tegelijk als laatste admin kunnen verwijderen.
        list(
            User.objects.select_for_update()
            .filter(
                is_admin=True,
                status=User.Status.ACTIVE,
                is_active=True,
            )
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        # Een verwijderd account is geanonimiseerd: het krijgt geen rechten
        # of status meer terug.
        user = get_object_or_404(
            User.objects.select_for_update().exclude(status=User.Status.DELETED), pk=user_id
        )
        has_open_entry = TimeEntry.objects.select_for_update().filter(
            volunteer=user,
            ended_at__isnull=True,
        ).exists()
        if has_open_entry and (
            requested_status != User.Status.ACTIVE
            or not requested_roles["volunteer"]
        ):
            messages.error(
                request,
                "Dit account heeft nog een lopende registratie. Klok de persoon eerst uit voordat je het account blokkeert of het recht ‘Eigen uren’ verwijdert.",
            )
            return redirect("admin_accounts")
        old = {
            "status": user.status,
            "volunteer": user.is_volunteer,
            "controller": user.is_controller,
            "admin": user.is_admin,
            "badge_only": user.badge_only,
        }
        user.status = requested_status
        user.is_active = requested_status == User.Status.ACTIVE
        user.is_volunteer = requested_roles["volunteer"]
        user.is_controller = requested_roles["controller"]
        became_admin = requested_roles["admin"] and not user.is_admin
        user.is_admin = requested_roles["admin"]
        if became_admin:
            _alert_other_admins(
                request.user,
                "Nieuwe beheerder",
                f"{request.user.get_full_name()} gaf {user.get_full_name()} beheerrechten.",
            )
        policy_cleared = bool(
            (user.is_admin or user.is_controller)
            and user.passkey_requirement == User.PasskeyRequirement.EXEMPT
        )
        update_fields = [
            "status",
            "is_volunteer",
            "is_controller",
            "is_admin",
            "is_active",
        ]
        if badge_only != user.badge_only:
            user.badge_only = badge_only
            update_fields.append("badge_only")
            if badge_only:
                # Geen bruikbaar wachtwoord betekent: niet in te loggen. Dat is
                # het hele punt — dit account bestaat alleen om uren aan te
                # hangen en klokt via het leesstation.
                user.set_unusable_password()
                update_fields.append("password")
                PasswordResetGrant.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
        if policy_cleared:
            user.passkey_requirement = User.PasskeyRequirement.INHERIT
            user.passkey_exemption_reason = ""
            user.passkey_exempt_until = None
            user.passkey_policy_updated_by = request.user
            user.passkey_policy_updated_at = timezone.now()
            update_fields.extend(
                (
                    "passkey_requirement",
                    "passkey_exemption_reason",
                    "passkey_exempt_until",
                    "passkey_policy_updated_by",
                    "passkey_policy_updated_at",
                )
            )
        try:
            user.save(update_fields=update_fields)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect("admin_accounts")
        old_modules = sorted(modules_of(user))
        module_changes = sync_modules(user, wanted_modules, actor=request.user)
        if module_changes["toegevoegd"] or module_changes["weggehaald"]:
            record_event(
                "account.modules_updated",
                target=user,
                details={"old": old_modules, "new": sorted(wanted_modules)},
            )
        if old["badge_only"] != user.badge_only:
            record_event(
                "account.badge_only_updated",
                target=user,
                details={"badge_only": user.badge_only},
            )
        record_event(
            (
                "account.activated"
                if old["status"] != User.Status.ACTIVE
                and user.status == User.Status.ACTIVE
                else "account.access_updated"
            ),
            target=user,
            details={
                "old": old,
                "new": {"status": user.status, **requested_roles},
                "passkey_exception_cleared": policy_cleared,
            },
        )
        if policy_cleared:
            record_event(
                "security.passkey_exception_updated",
                target=user,
                details={
                    "reason": "Automatisch verwijderd na toekenning van beheer- of controlerechten.",
                    "new": {"requirement": User.PasskeyRequirement.INHERIT},
                },
            )

    if user.status == User.Status.BLOCKED:
        if user.pk == request.user.pk:
            logout(request)
            messages.success(request, "Je account is geblokkeerd en je bent afgemeld.")
            return redirect("login")
        _end_user_sessions(user)
    messages.success(request, f"Toegang van {user.get_full_name()} is opgeslagen.")
    if user.pk == request.user.pk and not user.is_admin:
        return redirect("dashboard")
    return redirect("admin_accounts")


@admin_required
def export_selection(request):
    limited = enforce(request, EXPORT, user_identity(request))
    if limited:
        return limited
    try:
        require_recent_passkey(request)
    except PermissionDenied:
        messages.error(
            request,
            "Bevestig met de schermvergrendeling van je toestel en probeer het opnieuw.",
        )
        return redirect(f"{reverse('admin_dashboard')}?deel=downloaden#exporteren")
    form = ExportFilterForm(request.GET)
    if not form.is_valid():
        # Terug naar het downloadpaneel mét de gekozen filters en de fout bij
        # het veld. Eerder ging dit naar /beheer/ met een algemene melding en
        # was de hele selectie weg (B12).
        messages.error(request, "Controleer de gekozen exportfilters.")
        return _render_admin_dashboard(
            request, "downloaden", "afronden", export_form=form, status=400
        )
    queryset = _apply_export_filters(TimeEntry.objects.filter(practice=False), form.cleaned_data)
    return _deliver_export(
        request,
        lambda: export_queryset(
            request,
            queryset,
            form.cleaned_data["file_type"],
            include_credits=form.cleaned_data.get("include_credits", False),
            credit_types=form.selected_credit_types(),
        ),
        f"{reverse('admin_dashboard')}?deel=downloaden#exporteren",
    )


@admin_required
def credits_export(request, file_type):
    """Alleen de tegoeden. Dekt het gat dat CSV zonder tabbladen achterlaat."""
    if file_type not in ("csv", "xlsx"):
        raise Http404
    limited = enforce(request, EXPORT, user_identity(request))
    if limited:
        return limited
    try:
        require_recent_passkey(request)
    except PermissionDenied:
        messages.error(
            request,
            "Bevestig met de schermvergrendeling van je toestel en probeer het opnieuw.",
        )
        return redirect(f"{reverse('admin_dashboard')}?deel=downloaden#exporteren")
    # Het bestandsformaat staat in het pad, niet in de filters. Zonder deze
    # aanvulling zou het formulier op zijn eigen verplichte veld struikelen.
    filters = request.GET.copy()
    filters.setdefault("file_type", file_type)
    form = ExportFilterForm(filters)
    if not form.is_valid():
        messages.error(request, "Controleer de gekozen exportfilters.")
        return redirect("admin_dashboard")
    # De datum-, locatie- en statusfilters gaan over losse registraties; een
    # tegoed hangt aan de urenperiode als geheel. Voor dit bestand tellen
    # daarom alleen de vrijwilliger en de tegoedsoort. Zou het wel op datum
    # filteren, dan zou het bedrag niet meer optellen tot het saldo dat de
    # vrijwilliger op zijn eigen pagina ziet.
    accounts = accounts_with_credits()
    if form.cleaned_data.get("volunteer"):
        accounts = accounts.filter(pk=form.cleaned_data["volunteer"].pk)
    return _deliver_export(
        request,
        lambda: export_credits(
            request,
            accounts,
            file_type,
            credit_types=form.selected_credit_types(),
        ),
        f"{reverse('admin_dashboard')}?deel=downloaden#exporteren",
    )


@require_POST
@admin_required
def practice_toggle(request):
    """Start or end practice mode. Ending deletes all practice registrations."""
    from ..practice import PracticeError, end_practice, start_practice

    require_recent_passkey(request)
    action = request.POST.get("action")
    if action == "start" and request.POST.get("confirm") != "1":
        # De oefenmodus geldt voor het hele platform, niet voor een groepje:
        # alles wat iedereen vanaf nu registreert telt niet mee en wordt aan
        # het eind gewist. Dat vraagt een uitdrukkelijke bevestiging.
        messages.error(
            request,
            "Bevestig eerst dat de oefenmodus voor iedereen geldt: alle uren die "
            "vanaf nu worden geregistreerd tellen niet mee en worden na afloop gewist.",
        )
        return redirect(_safe_next(request) or "platform_settings_edit")
    try:
        if action == "start":
            start_practice(actor=request.user)
            messages.success(
                request,
                "Oefenmodus staat aan voor het hele platform. Alles wat iemand nu registreert, telt niet mee en wordt gewist als je de oefening beëindigt.",
            )
        elif action == "end":
            counts = end_practice(actor=request.user)
            messages.success(
                request,
                f"Oefening beëindigd. {counts['entries']} oefenregistratie"
                f"{'s' if counts['entries'] != 1 else ''} gewist.",
            )
        else:
            messages.error(request, "Onbekende actie.")
    except PracticeError as exc:
        messages.error(request, str(exc))
    return redirect(_safe_next(request) or "platform_settings_edit")


@admin_required
def branding_update(request):
    """Upload or remove the logo and app icon (Platform settings)."""
    platform, _ = PlatformSettings.objects.get_or_create(
        pk=1, defaults={"name": settings.PASSKEY_RP_NAME}
    )
    if request.method != "POST":
        return redirect("platform_settings_edit")
    # Before the upload is decoded: only a confirmed admin spends that work.
    require_recent_passkey(request)
    form = BrandingForm(request.POST, request.FILES, prefix="merk")
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return redirect("platform_settings_edit")
    data = form.cleaned_data
    changed = []
    if data["remove_logo"]:
        platform.logo = b""
        changed.append("logo verwijderd")
    elif data["logo"]:
        platform.logo = data["logo"]
        changed.append("logo")
    if data["remove_app_icon"]:
        platform.app_icon = b""
        changed.append("pictogram verwijderd")
    elif data["app_icon"]:
        platform.app_icon = data["app_icon"]
        changed.append("pictogram")
    if data["icon_background"].upper() != platform.icon_background.upper():
        platform.icon_background = data["icon_background"].upper()
        changed.append("achtergrond")
    if changed:
        platform.branding_updated_at = timezone.now()
        platform.updated_by = request.user
        platform.save()
        record_event("platform.branding_updated", target=platform, details={"changed": changed})
        messages.success(request, "Logo en pictogram zijn bijgewerkt.")
    return redirect("platform_settings_edit")


@admin_required
def admin_settings(request):
    """Instellingen: de onderdelen die je bij de start van een seizoen
    inricht en daarna zelden aanraakt, als één lijst."""
    platform = PlatformSettings.current()
    return render(
        request,
        "uren/admin_settings.html",
        {
            "platform": platform,
            "kiosk_count": Kiosk.objects.filter(revoked_at__isnull=True).count(),
            "location_count": Location.objects.filter(active=True).count(),
            "tag_count": NFCTag.objects.filter(revoked_at__isnull=True).count(),
        },
    )
