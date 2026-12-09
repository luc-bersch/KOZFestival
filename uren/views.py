import base64
import csv
import hashlib
import io
import json
import logging
import os
import re
import secrets
import uuid
from pathlib import Path
from urllib.parse import quote, urlsplit
from datetime import datetime, time, timedelta
import qrcode
import qrcode.image.svg
from cryptography.exceptions import InvalidTag
from webauthn.helpers.exceptions import WebAuthnException
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.sessions.models import Session
from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, connection, transaction
from django.db.models import (
    Case,
    Count,
    F,
    IntegerField,
    OuterRef,
    ProtectedError,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.templatetags.static import static
from django.utils.http import url_has_allowed_host_and_scheme
from django.shortcuts import get_object_or_404, redirect, render

from .home import home_url
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.utils.functional import SimpleLazyObject
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from .audit import record_event
from .middleware import payout_account_missing
from .credits import (
    CREDIT_TABLE_MARKER,
    render_credits_content,
    render_credits_page,
)
from .credits_engine import (
    build_context,
    dashboard_special_days,
    freeze_for,
    notify_new_awards,
    summarise,
)
from . import iban as iban_tools
from .payouts import (
    BankRejectionRequired,
    accounts_with_credits,
    claim_bank_file,
    create_batch,
    names_look_alike,
    payout_preview,
    record_handout,
    reverse_batch,
)
from .sepa import build_credit_transfer
from .planning import volunteer_planning_context
from .push import notify, public_key_b64, push_available, wake
from .rich_text import sanitize_credits_html
from .risk import detect_signals
from .decorators import (
    active_operator_required,
    admin_required,
    controller_required,
    volunteer_required,
)
from .exports import ExportSpaceError, export_credits, export_queryset, safe_spreadsheet_value
from .forms import (
    AccountEmailForm,
    AdminEntryEditForm,
    AdminPayoutAccountForm,
    AuditFilterForm,
    BreakSettingsForm,
    CreditAdjustmentForm,
    CreditConditionForm,
    CreditExclusionForm,
    CreditHandoutForm,
    CreditRuleForm,
    CreditsPageForm,
    CreditTypeForm,
    ExportFilterForm,
    LocationForm,
    LocationEditForm,
    ManualEntryForm,
    KioskForm,
    NFCTagForm,
    ObservationForm,
    PasskeyPolicyForm,
    PasskeyUserPolicyForm,
    PayoutAccountForm,
    PayoutBatchForm,
    PayoutReversalForm,
    PayoutSettingsForm,
    BrandingForm,
    PlatformSettingsForm,
    PosterTextForm,
    RegistrationForm,
    RejectionForm,
    RoundStartForm,
    SeasonCloseForm,
    SeasonSettingsForm,
    BadgeRevokeForm,
    ShiftFilterForm,
    NewShiftForm,
    ShiftForm,
    SpecialDayForm,
    VolunteerBadgeForm,
)
from .timeutils import format_date, format_datetime, format_range, format_time
from .models import (
    ActionIdempotency,
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    AttendanceRoundParticipant,
    AuditEvent,
    ClockMode,
    CreditCondition,
    CreditEntry,
    CreditPayoutBatch,
    CreditPayoutBatchLine,
    CreditRule,
    CreditsPage,
    CreditType,
    Invitation,
    Kiosk,
    Location,
    NFCTag,
    Passkey,
    PasskeyPairing,
    PasskeyRecovery,
    PasswordResetGrant,
    Notification,
    PayoutAccount,
    POSTER_DEFAULTS,
    PlatformSettings,
    PushSubscription,
    Shift,
    SpecialDay,
    TagProvisioningToken,
    TimeEntry,
    TimeEntryRevision,
    User,
    VolunteerBadge,
    WorkerHeartbeat,
)
from .security import (
    decrypt_tag_key,
    hash_token,
    issue_qr_payload,
    kiosk_credential_matches,
    ntag_sdm_mac,
    passkey_required,
    recent_passkey,
    require_recent_passkey,
    verify_qr_payload,
)
from .rate_limits import (
    BADGE_TAP,
    EXPORT,
    KIOSK_REFRESH,
    PASSKEY_API,
    PROOF_SCAN,
    PROOF_SCAN_ACCOUNT,
    PUBLIC_FORM,
    enforce,
    ip_identity,
    user_identity,
)
from .services import (
    QRAlreadyUsed,
    admin_clock_out,
    badge_clock_location,
    bind_badge_tap,
    clock_with_badge,
    bind_nfc_tap,
    bind_qr_scan,
    clock_manually,
    clock_with_proof,
    other_active_admin_exists,
    qr_clock_in_location,
    record_observation,
    self_approval_override,
    submit_manual_entry,
    validate_manual_interval,
)
from . import webauthn as passkey_service
from .security import parse_sdm_counter


def crew_absolute_uri(request, location):
    """Een volledige link die buiten de app wordt gebruikt: in een uitnodiging,
    een wachtwoordlink, een kiosk, een poster of een NFC-sticker. Die horen
    altijd bij het crew-adres, ook als de beheerder ze op Backstage maakt; daar
    wordt ingelogd en geklokt, en een sticker kun je niet meer veranderen."""
    if getattr(request, "on_backstage", False) and settings.CREW_HOST:
        return f"https://{settings.CREW_HOST}{location}"
    return request.build_absolute_uri(location)

logger = logging.getLogger(__name__)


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
    payload = {
        "status": "ok" if worker_ok else "degraded",
        "database": "ok",
        "worker": "ok" if worker_ok else "stale",
        # Apart van de status: een gebroken auditketen is een incident voor een
        # mens, geen reden om de containers ongezond te verklaren (FB-003).
        "audit": (
            "broken" if heartbeat and heartbeat.audit_error
            else "ok" if heartbeat and heartbeat.last_audit_check_at
            else "unchecked"
        ),
    }
    if heartbeat and heartbeat.last_success_at:
        payload["worker_last_success"] = heartbeat.last_success_at.isoformat()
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
            "start_url": "/organisatie/sponsoring/" if on_backstage else home_url(),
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


SERVICE_WORKER_SHELL = (
    "uren/app.css",
    "uren/app.js",
    "uren/htmx.min.js",
    "uren/qr-camera.js",
    "uren/qr-scanner.umd.min.js",
    "uren/qr-scanner-worker.min.js",
    "uren/icon.svg",
    "uren/icon-192.png",
    "uren/icon-512.png",
    "uren/icon-maskable-512.png",
    "uren/apple-touch-icon.png",
)


def _service_worker_shell():
    """Resolve the shell through staticfiles so the hashes match the pages."""
    urls = []
    for path in SERVICE_WORKER_SHELL:
        try:
            urls.append(staticfiles_storage.url(path))
        except ValueError:
            # Een bestand dat (nog) niet is verzameld mag de registratie van de
            # service worker niet blokkeren; het wordt dan simpelweg niet
            # voorgeladen.
            continue
    urls.append(reverse("manifest"))
    urls.append(reverse("offline"))
    version = hashlib.sha256("|".join(urls).encode()).hexdigest()[:16]
    return urls, version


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
    from .push_transport import validate_endpoint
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


# Hoeveel eigen registraties het dashboard meestuurt. De lijst vouwt zichzelf
# in met "Meer tonen"; deze grens houdt de live-verversing klein.
RECENT_ENTRY_LIMIT = 40


def _current_hours_entries(queryset):
    return queryset.filter(hours_cycle=F("volunteer__current_hours_cycle"))


def _is_uuid(value):
    try:
        uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return False
    return True


@active_operator_required
def credits(request):
    page = CreditsPage.objects.filter(pk=1).first()
    if not page:
        page = CreditsPage(pk=1)
    if not page.enabled and not request.user.is_admin:
        raise Http404
    summary = summarise(request.user)
    rendered = render_credits_content(
        sanitize_credits_html(page.content),
        summary.approved_minutes,
        page.calculation_rounding,
        page.display_rounding,
    )
    rendered = render_credits_page(
        rendered,
        summary=summary,
        page=page,
        user=request.user,
    )
    if not request.user.is_admin:
        # Een onbekende placeholder blijft voor beheerders zichtbaar staan (zo
        # zie je de tikfout); een vrijwilliger hoeft "%ONBEKEND" niet te lezen.
        rendered = re.sub(r"%[A-Z][A-Z0-9_]*(?:\|[a-z0-9]+)?", "", rendered)
    # %TEGOEDENTABEL bepaalt waar de tabel komt. Staat hij er niet, dan gaat de
    # tabel boven de tekst: die is de reden dat iemand de pagina opent.
    before, marker, after = rendered.partition(CREDIT_TABLE_MARKER)
    rows = [
        result
        for result in summary.results
        if result.credit_type.visible_on_page and result.worth_showing
    ]
    return render(
        request,
        "uren/credits.html",
        {
            "credits_page": page,
            "content_before": before,
            "content_after": after,
            "table_inline": bool(marker),
            "credit_rows": rows,
            "summary": summary,
        },
    )


@admin_required
def credits_edit(request):
    page, _ = CreditsPage.objects.get_or_create(pk=1)
    form = CreditsPageForm(request.POST or None, instance=page)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        page = form.save(commit=False)
        page.updated_by = request.user
        page.save()
        record_event(
            "credits.updated",
            target=page,
            details={
                "enabled": page.enabled,
                "display_rounding": page.display_rounding,
                "calculation_rounding": page.calculation_rounding,
            },
        )
        messages.success(request, "De pagina Tegoeden is bijgewerkt.")
        return redirect("credits_edit")
    return render(
        request,
        "uren/credits_edit.html",
        {
            "form": form,
            "credits_page": page,
            "credits_editor_html": sanitize_credits_html(form["content"].value()),
            "credit_types": CreditType.objects.filter(active=True),
            "special_days": SpecialDay.objects.filter(active=True),
            **_credits_admin_context("tekst"),
        },
    )


# De tabbladen van het tegoedenbeheer. Bewust geen extra tab in
# ADMIN_PANELS: die strip past al niet op een telefoon.
# Volgorde naar hoe vaak je ze nodig hebt: saldi en uitreiken het vaakst,
# de inrichting (regels, soorten, dagen, tekst) aan het begin van het seizoen.
CREDITS_TABS = (
    ("saldi", "Saldi", "credit_balances"),
    ("uitbetalen", "Uitbetalen", "credit_payouts"),
    ("seizoen", "Seizoen afsluiten", "season_close"),
    ("regels", "Regels", "credit_rules"),
    ("soorten", "Soorten", "credit_types"),
    ("dagen", "Speciale dagen", "special_days"),
    ("tekst", "Tekst", "credits_edit"),
)


def _posted_action(request, default):
    """Welk formulier van een pagina met meerdere formulieren is verstuurd.

    Bij een GET is het antwoord ``None``. ``request.POST`` is dan een lege
    QueryDict en geen ``None``; wie daarmee een formulier vult, krijgt een
    *gebonden* formulier zonder gegevens. Dat toonde lege velden met "Dit veld
    is verplicht." en in Mijn account een leeg e-mailveld, waarna opslaan het
    adres wiste (UI-FB-02).
    """
    if request.method != "POST":
        return None
    return request.POST.get("actie", default)


def _credits_admin_context(active_tab):
    return {"credits_tabs": CREDITS_TABS, "credits_tab": active_tab}


@admin_required
def credit_types(request):
    form = CreditTypeForm(request.POST or None, prefix="soort")
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        credit_type = form.save()
        record_event(
            "credits.type_created",
            target=credit_type,
            details={
                "key": credit_type.key,
                "name": credit_type.name,
                "unit": credit_type.unit,
            },
        )
        messages.success(request, f"Tegoedsoort ‘{credit_type.name}’ is aangemaakt.")
        return redirect("credit_types")
    return render(
        request,
        "uren/credits_types.html",
        {
            "form": form,
            "credit_types": CreditType.objects.all(),
            **_credits_admin_context("soorten"),
        },
    )


@admin_required
def credit_type_edit(request, type_id):
    credit_type = get_object_or_404(CreditType, pk=type_id)
    # Vóór is_valid(): een ModelForm zet de ingevulde waarden al op het object,
    # en dan zou het auditlog twee keer de nieuwe waarde noemen.
    old = {
        "name": credit_type.name,
        "unit": credit_type.unit,
        "payable": credit_type.payable,
        "annual_max": str(credit_type.annual_max) if credit_type.annual_max is not None else None,
        "active": credit_type.active,
    }
    form = CreditTypeForm(request.POST or None, instance=credit_type)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        credit_type = form.save()
        record_event(
            "credits.type_updated",
            target=credit_type,
            details={
                "key": credit_type.key,
                "old": old,
                "new": {
                    "name": credit_type.name,
                    "unit": credit_type.unit,
                    "payable": credit_type.payable,
                    "annual_max": (
                        str(credit_type.annual_max)
                        if credit_type.annual_max is not None else None
                    ),
                    "active": credit_type.active,
                },
            },
        )
        messages.success(request, "De tegoedsoort is bijgewerkt.")
        return redirect("credit_types")
    return render(
        request,
        "uren/credits_object_edit.html",
        {
            "title": "Tegoedsoort aanpassen",
            "intro": "",
            "form": form,
            "back_url": reverse("credit_types"),
            "back_label": "Soorten",
        },
    )


@require_POST
@admin_required
def credit_type_delete(request, type_id):
    require_recent_passkey(request)
    credit_type = get_object_or_404(CreditType, pk=type_id)
    details = {"key": credit_type.key, "name": credit_type.name}
    try:
        credit_type.delete()
    except ProtectedError:
        messages.error(
            request,
            f"‘{credit_type.name}’ is nog in gebruik en kan niet worden "
            "verwijderd. Zet de soort op inactief om hem uit te faseren.",
        )
        return redirect("credit_types")
    record_event("credits.type_deleted", details=details)
    messages.success(request, f"Tegoedsoort ‘{details['name']}’ is verwijderd.")
    return redirect("credit_types")


@admin_required
def special_days(request):
    form = SpecialDayForm(request.POST or None, prefix="dag")
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        day = form.save(commit=False)
        day.created_by = request.user
        day.save()
        record_event(
            "credits.specialday_created",
            target=day,
            details={
                "key": day.key,
                "name": day.name,
                "starts_at": day.starts_at.isoformat(),
                "ends_at": day.ends_at.isoformat(),
                "series": day.series_label,
            },
        )
        messages.success(request, f"Speciale dag ‘{day.name}’ is aangemaakt.")
        return redirect("special_days")
    return render(
        request,
        "uren/credits_days.html",
        {
            "form": form,
            "special_days": SpecialDay.objects.all(),
            **_credits_admin_context("dagen"),
        },
    )


@admin_required
def special_day_edit(request, day_id):
    day = get_object_or_404(SpecialDay, pk=day_id)
    # Vóór is_valid(): een ModelForm zet de ingevulde waarden al op het object,
    # en dan zou het auditlog twee keer de nieuwe waarde noemen.
    old = {
        "name": day.name,
        "starts_at": day.starts_at.isoformat(),
        "ends_at": day.ends_at.isoformat(),
        "series": day.series_label,
        "active": day.active,
    }
    form = SpecialDayForm(request.POST or None, instance=day)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        day = form.save()
        record_event(
            "credits.specialday_updated",
            target=day,
            details={
                "key": day.key,
                "old": old,
                "new": {
                    "name": day.name,
                    "starts_at": day.starts_at.isoformat(),
                    "ends_at": day.ends_at.isoformat(),
                    "series": day.series_label,
                    "active": day.active,
                },
            },
        )
        messages.success(request, "De speciale dag is bijgewerkt.")
        return redirect("special_days")
    return render(
        request,
        "uren/credits_object_edit.html",
        {
            "title": "Speciale dag aanpassen",
            "intro": "",
            "form": form,
            "back_url": reverse("special_days"),
            "back_label": "Speciale dagen",
        },
    )


@require_POST
@admin_required
def special_day_delete(request, day_id):
    require_recent_passkey(request)
    day = get_object_or_404(SpecialDay, pk=day_id)
    details = {"key": day.key, "name": day.name}
    try:
        day.delete()
    except ProtectedError:
        messages.error(
            request,
            f"‘{day.name}’ wordt nog door een tegoedregel gebruikt en kan niet "
            "worden verwijderd. Zet de dag op inactief om hem uit te faseren.",
        )
        return redirect("special_days")
    record_event("credits.specialday_deleted", details=details)
    messages.success(request, f"Speciale dag ‘{details['name']}’ is verwijderd.")
    return redirect("special_days")


@admin_required
def credit_rules(request):
    form = CreditRuleForm(request.POST or None, prefix="regel")
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        rule = form.save(commit=False)
        rule.created_by = request.user
        rule.save()
        form.save_m2m()
        record_event(
            "credits.rule_created",
            target=rule,
            details={
                "name": rule.name,
                "credit_type": rule.credit_type.key,
                "payout_kind": rule.payout_kind,
                "amount": str(rule.amount),
                "active": rule.active,
            },
        )
        messages.success(
            request,
            f"Regel ‘{rule.name}’ is aangemaakt en telt al mee."
            if rule.active
            else (
                f"Regel ‘{rule.name}’ is aangemaakt en staat nog uit. Voeg hieronder "
                "de voorwaarden toe en zet hem daarna aan."
            ),
        )
        return redirect("credit_rule_edit", rule_id=rule.pk)
    rules = (
        CreditRule.objects.select_related("credit_type", "hours_special_day")
        .prefetch_related("conditions__special_day")
        .all()
    )
    return render(
        request,
        "uren/credits_rules.html",
        {
            "form": form,
            "rules": rules,
            **_credits_admin_context("regels"),
        },
    )


@admin_required
def credit_rule_edit(request, rule_id):
    rule = get_object_or_404(
        CreditRule.objects.select_related("credit_type"), pk=rule_id
    )
    # Vóór is_valid(): een ModelForm zet de ingevulde waarden al op het object,
    # en dan zou het auditlog twee keer de nieuwe waarde noemen.
    old = {
        "name": rule.name,
        "amount": str(rule.amount),
        "active": rule.active,
    }
    action = _posted_action(request, "regel")
    rule_form = CreditRuleForm(
        request.POST if action == "regel" else None,
        instance=rule,
    )
    condition_form = CreditConditionForm(
        request.POST if action == "voorwaarde" else None,
        prefix="voorwaarde",
    )
    if request.method == "POST" and action == "regel" and rule_form.is_valid():
        require_recent_passkey(request)
        rule = rule_form.save()
        record_event(
            "credits.rule_updated",
            target=rule,
            details={
                "old": old,
                "new": {
                    "name": rule.name,
                    "amount": str(rule.amount),
                    "active": rule.active,
                },
            },
        )
        messages.success(request, "De regel is bijgewerkt.")
        return redirect("credit_rule_edit", rule_id=rule.pk)
    if request.method == "POST" and action == "voorwaarde" and condition_form.is_valid():
        require_recent_passkey(request)
        condition = condition_form.save(commit=False)
        condition.rule = rule
        condition.save()
        record_event(
            "credits.condition_created",
            target=condition,
            details={"rule": rule.name, "condition": condition.describe()},
        )
        messages.success(request, "De voorwaarde is toegevoegd.")
        return redirect("credit_rule_edit", rule_id=rule.pk)
    return render(
        request,
        "uren/credits_rule_edit.html",
        {
            "rule": rule,
            "form": rule_form,
            "condition_form": condition_form,
            "conditions": rule.conditions.select_related("special_day"),
            **_credits_admin_context("regels"),
        },
    )


@require_POST
@admin_required
def credit_rule_toggle(request, rule_id):
    """Zet een regel aan of uit, zonder de rest van het formulier."""
    require_recent_passkey(request)
    rule = get_object_or_404(CreditRule, pk=rule_id)
    wanted = request.POST.get("active") in ("1", "true", "on")
    if rule.active != wanted:
        old = rule.active
        rule.active = wanted
        rule.save(update_fields=("active", "updated_at"))
        record_event(
            "credits.rule_updated",
            target=rule,
            details={
                "old": {"name": rule.name, "active": old},
                "new": {"name": rule.name, "active": wanted},
            },
        )
    messages.success(
        request,
        f"Regel ‘{rule.name}’ telt nu mee."
        if wanted
        else f"Regel ‘{rule.name}’ staat uit.",
    )
    target = request.POST.get("terug")
    if target == "lijst":
        return redirect("credit_rules")
    return redirect("credit_rule_edit", rule_id=rule.pk)


@require_POST
@admin_required
def credit_rule_delete(request, rule_id):
    require_recent_passkey(request)
    rule = get_object_or_404(CreditRule, pk=rule_id)
    details = {"name": rule.name, "credit_type": rule.credit_type.key}
    try:
        rule.delete()
    except ProtectedError:
        messages.error(
            request,
            f"‘{rule.name}’ is nog in gebruik en kan niet worden verwijderd. "
            "Zet de regel op inactief om hem uit te faseren.",
        )
        return redirect("credit_rules")
    record_event("credits.rule_deleted", details=details)
    messages.success(request, f"Regel ‘{details['name']}’ is verwijderd.")
    return redirect("credit_rules")


@require_POST
@admin_required
def credit_condition_delete(request, condition_id):
    require_recent_passkey(request)
    condition = get_object_or_404(
        CreditCondition.objects.select_related("rule"), pk=condition_id
    )
    rule = condition.rule
    details = {"rule": rule.name, "condition": condition.describe()}
    condition.delete()
    record_event("credits.condition_deleted", details=details)
    messages.success(request, "De voorwaarde is verwijderd.")
    return redirect("credit_rule_edit", rule_id=rule.pk)


# Hoeveel accounts het saldo-overzicht hoogstens doorrekent. Per account is dat
# een berekening over zijn uren; zonder grens zou één klik het hele bestand
# doorrekenen.
BALANCE_LIST_LIMIT = 50


@admin_required
def credit_balances(request):
    search = request.GET.get("zoek", "").strip()
    accounts = User.objects.exclude(status=User.Status.DELETED).order_by(
        "full_name", "username"
    )
    if search:
        accounts = accounts.filter(
            Q(full_name__icontains=search) | Q(username__icontains=search)
        )
    total = accounts.count()
    rows = []
    # Soorten, regels en dagen zijn voor iedereen hetzelfde; die hoeven niet per
    # rij opnieuw uit de database te komen.
    context = build_context()
    for account in accounts[:BALANCE_LIST_LIMIT].select_related("payout_account"):
        summary = summarise(account, context=context, with_pending=False)
        rows.append(
            {
                "account": account,
                "results": [
                    result
                    for result in summary.results
                    if result.has_history or result.balance
                ],
            }
        )
    return render(
        request,
        "uren/credits_balances.html",
        {
            "rows": rows,
            "search": search,
            "total": total,
            "limit": BALANCE_LIST_LIMIT,
            "truncated": total > BALANCE_LIST_LIMIT,
            **_credits_admin_context("saldi"),
        },
    )


def _booking_operation(request, account, kind, credit_type, amount, reason):
    try:
        operation_id = uuid.UUID(request.POST.get("operation_id", ""))
    except ValueError as exc:
        raise PermissionDenied("De boekingsidentiteit ontbreekt. Open het formulier opnieuw.") from exc
    previous = CreditEntry.objects.filter(operation_id=operation_id).first()
    if previous and (previous.user_id != account.pk or previous.kind != kind
                     or previous.credit_type_id != credit_type.pk or previous.amount != amount
                     or previous.reason != reason):
        raise PermissionDenied("Deze boekingsidentiteit hoort bij andere gegevens. Open een nieuw formulier.")
    return operation_id, previous is not None


@admin_required
def credit_balance_detail(request, user_id):
    account = get_object_or_404(
        User.objects.exclude(status=User.Status.DELETED), pk=user_id
    )
    action = _posted_action(request, "")
    adjustment_form = CreditAdjustmentForm(
        request.POST if action == "correctie" else None, prefix="correctie"
    )
    handout_form = CreditHandoutForm(
        request.POST if action == "uitreiken" else None, prefix="uitreiken"
    )
    exclusion_form = CreditExclusionForm(
        request.POST if action == "uitsluiting" else None,
        instance=account,
        prefix="uitsluiting",
    )

    # Functiescheiding (FB-002) ook voor geld: wie beheerder is, boekt niet op
    # het eigen saldo en keurt de eigen rekening niet goed zolang er een
    # andere beheerder is die dat kan doen.
    if (
        request.method == "POST"
        and account.pk == request.user.pk
        and action in ("correctie", "uitreiken", "uitbetaling_invullen", "uitbetaling_goedkeuren")
        and other_active_admin_exists(request.user)
    ):
        messages.error(request, "Dit legt een andere beheerder vast voor jouw eigen account.")
        return redirect("credit_balance_detail", user_id=account.pk)

    if request.method == "POST" and action == "correctie" and adjustment_form.is_valid():
        require_recent_passkey(request)
        operation_id, repeated = _booking_operation(request, account, CreditEntry.Kind.ADJUSTMENT,
            adjustment_form.cleaned_data["credit_type"], adjustment_form.cleaned_data["amount"], adjustment_form.cleaned_data["reason"])
        if repeated:
            return redirect("credit_balance_detail", user_id=account.pk)
        entry = CreditEntry.objects.create(
            operation_id=operation_id,
            user=account,
            credit_type=adjustment_form.cleaned_data["credit_type"],
            kind=CreditEntry.Kind.ADJUSTMENT,
            amount=adjustment_form.cleaned_data["amount"],
            hours_cycle=account.current_hours_cycle,
            reason=adjustment_form.cleaned_data["reason"],
            created_by=request.user,
        )
        record_event(
            "credits.adjustment_created",
            target=entry,
            details={
                "account": account.get_full_name(),
                "credit_type": entry.credit_type.key,
                "amount": str(entry.amount),
                "reason": entry.reason,
            },
        )
        messages.success(request, "De correctie is geboekt.")
        return redirect("credit_balance_detail", user_id=account.pk)

    if request.method == "POST" and action == "uitreiken" and handout_form.is_valid():
        require_recent_passkey(request)
        operation_id, repeated = _booking_operation(request, account, CreditEntry.Kind.PAYOUT,
            handout_form.cleaned_data["credit_type"], -handout_form.cleaned_data["amount"], handout_form.cleaned_data["reason"])
        if repeated:
            return redirect("credit_balance_detail", user_id=account.pk)
        try:
            entry = record_handout(
                account=account,
                credit_type=handout_form.cleaned_data["credit_type"],
                amount=handout_form.cleaned_data["amount"],
                reason=handout_form.cleaned_data["reason"],
                actor=request.user,
                operation_id=operation_id,
            )
        except ValidationError as exc:
            handout_form.add_error("amount", exc.messages)
        else:
            record_event(
                "credits.handout_recorded",
                target=entry,
                details={
                    "account": account.get_full_name(),
                    "credit_type": entry.credit_type.key,
                    "amount": str(-entry.amount),
                    "reason": entry.reason,
                },
            )
            messages.success(request, "Het uitreiken is vastgelegd.")
            return redirect("credit_balance_detail", user_id=account.pk)

    if request.method == "POST" and action == "uitbetaling_invullen":
        require_recent_passkey(request)
        payout = getattr(account, "payout_account", None)
        admin_payout_form = AdminPayoutAccountForm(request.POST, instance=payout)
        if admin_payout_form.is_valid():
            payout = admin_payout_form.save(commit=False)
            payout.user = account
            payout.filled_by = request.user
            if other_active_admin_exists(request.user):
                # Een rekeningnummer dat een beheerder voor een ander invult,
                # gaat pas mee na akkoord van een tweede beheerder: anders kan
                # één persoon geld naar een eigen rekening laten gaan.
                payout.check_status = PayoutAccount.Check.MISMATCH
                payout.checked_by = None
                payout.checked_at = None
            else:
                # De enige beheerder: diens bevestiging is de controle.
                payout.check_status = PayoutAccount.Check.VERIFIED
                payout.checked_by = request.user
                payout.checked_at = timezone.now()
            payout.save()
            record_event(
                "account.payout_filled_by_admin",
                target=account,
                details={
                    "iban_laatste_vier": iban_tools.last_digits(payout.iban),
                    "holder_name": payout.holder_name,
                },
            )
            messages.success(
                request,
                f"De uitbetaalgegevens van {account.get_full_name()} zijn "
                "vastgelegd.",
            )
            return redirect("credit_balance_detail", user_id=account.pk)
    else:
        admin_payout_form = AdminPayoutAccountForm(
            instance=getattr(account, "payout_account", None)
        )

    if request.method == "POST" and action in ("uitbetaling_goedkeuren", "uitbetaling_afkeuren"):
        require_recent_passkey(request)
        payout = getattr(account, "payout_account", None)
        if payout is None:
            messages.error(request, "Dit account heeft geen uitbetaalgegevens.")
            return redirect("credit_balance_detail", user_id=account.pk)
        if not secrets.compare_digest(request.POST.get("payout_fingerprint", ""), payout.fingerprint):
            messages.error(request, "De uitbetaalgegevens zijn gewijzigd. Beoordeel de actuele gegevens opnieuw.")
            return redirect("credit_balance_detail", user_id=account.pk)
        approved = action == "uitbetaling_goedkeuren"
        if approved and payout.filled_by_id == request.user.pk and other_active_admin_exists(request.user):
            messages.error(request, "Je hebt deze gegevens zelf ingevuld; een andere beheerder keurt ze goed.")
            return redirect("credit_balance_detail", user_id=account.pk)
        payout.check_status = (
            PayoutAccount.Check.VERIFIED if approved else PayoutAccount.Check.MISMATCH
        )
        # ``filled_by`` blijft staan, ook bij blokkeren: anders kon de
        # beheerder die het nummer zelf invulde het eerst blokkeren en daarna
        # in zijn eentje goedkeuren, en was de tweede beheerder omzeild.
        payout.checked_by = request.user
        payout.checked_at = timezone.now()
        payout.save(update_fields=("check_status", "checked_by", "checked_at", "updated_at"))
        record_event(
            "account.payout_verified" if approved else "account.payout_rejected",
            target=account,
            details={
                "iban_laatste_vier": iban_tools.last_digits(payout.iban),
                "holder_name": payout.holder_name,
            },
        )
        messages.success(
            request,
            "De uitbetaalgegevens zijn goedgekeurd."
            if approved
            else "De uitbetaalgegevens zijn afgekeurd.",
        )
        return redirect("credit_balance_detail", user_id=account.pk)

    if (
        request.method == "POST"
        and action == "uitsluiting"
        and exclusion_form.is_valid()
    ):
        require_recent_passkey(request)
        was_excluded = User.objects.filter(
            pk=account.pk, credits_excluded=True
        ).exists()
        account = exclusion_form.save()
        record_event(
            "account.credits_exclusion_updated",
            target=account,
            details={
                "was_excluded": was_excluded,
                "excluded": account.credits_excluded,
                "reason": account.credits_excluded_reason,
            },
        )
        messages.success(request, "De uitsluiting is opgeslagen.")
        return redirect("credit_balance_detail", user_id=account.pk)

    summary = summarise(account)
    return render(
        request,
        "uren/credits_balance_detail.html",
        {
            "account": account,
            "summary": summary,
            "booking_adjustment": str(uuid.uuid4()),
            "booking_handout": str(uuid.uuid4()),
            "payout": getattr(account, "payout_account", None),
            "admin_payout_form": admin_payout_form,
            "payout_required": PlatformSettings.current().payout_account_required,
            "name_matches": (
                names_look_alike(
                    account.payout_account.holder_name, account.get_full_name()
                )
                if hasattr(account, "payout_account")
                else None
            ),
            "adjustment_form": adjustment_form,
            "handout_form": handout_form,
            "exclusion_form": exclusion_form,
            "ledger": (
                CreditEntry.objects.filter(user=account)
                .select_related("credit_type", "created_by")[:50]
            ),
            **_credits_admin_context("saldi"),
        },
    )


@admin_required
def credit_payouts(request):
    platform = PlatformSettings.current()
    form = PayoutBatchForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        if not platform.payout_ready:
            messages.error(
                request,
                "Vul eerst de rekening van de vereniging in bij Beheer → Platform.",
            )
            return redirect("credit_payouts")
        try:
            batch, preview = create_batch(
                actor=request.user,
                execution_date=form.cleaned_data["execution_date"],
                platform=platform,
            )
        except (IntegrityError, ValueError) as exc:
            messages.error(
                request,
                f"De uitbetaalronde kon niet worden vastgelegd: {exc}",
            )
            return redirect("credit_payouts")
        if batch is None:
            messages.info(
                request,
                "Er staat op dit moment niemand klaar voor een uitbetaling.",
            )
            return redirect("credit_payouts")
        record_event(
            "credits.batch_created",
            target=batch,
            details={
                "reference": batch.reference,
                "lines": batch.lines.count(),
                "total": str(batch.total),
                "execution_date": batch.execution_date.isoformat(),
            },
        )
        messages.success(
            request,
            f"Uitbetaalronde {batch.reference} is vastgelegd. "
            "Haal het bankbestand hieronder op.",
        )
        return redirect("credit_payout_detail", batch_id=batch.pk)

    # Lui en via TemplateResponse: het overzicht (seconden rekenwerk bij
    # honderden saldi) wordt pas na de view opgebouwd, dus ná het loslaten van
    # de domeinlock die de middleware om elke POST zet. Een afgekeurd formulier
    # hield anders het klokken bij de ingang op (W-FB-05).
    preview = SimpleLazyObject(
        lambda: payout_preview(
            template=platform.payout_remittance_template,
            platform_name=platform.name,
        )
    )
    return TemplateResponse(
        request,
        "uren/credits_payouts.html",
        {
            "form": form,
            "preview": preview,
            "platform": platform,
            "batches": CreditPayoutBatch.objects.all()[:20],
            **_credits_admin_context("uitbetalen"),
        },
    )


@admin_required
def credit_payout_detail(request, batch_id):
    batch = get_object_or_404(
        CreditPayoutBatch.objects.prefetch_related("lines__user"), pk=batch_id
    )
    if request.method == "POST" and request.POST.get("actie") == "bank_uitgevoerd":
        require_recent_passkey(request)
        if batch.status == CreditPayoutBatch.Status.FINAL and not batch.file_downloaded_at:
            messages.error(request, "Download eerst het bankbestand; pas daarna kan de bank de ronde uitvoeren.")
        elif batch.status == CreditPayoutBatch.Status.FINAL:
            batch.status = CreditPayoutBatch.Status.SETTLED
            batch.settled_at = timezone.now()
            batch.save(update_fields=("status", "settled_at"))
            record_event("credits.batch_settled", target=batch)
        return redirect("credit_payout_detail", batch_id=batch.pk)
    return render(
        request,
        "uren/credits_payout_detail.html",
        {
            "batch": batch,
            "lines": batch.lines.all(),
            "reversal_form": PayoutReversalForm(batch=batch),
            **_credits_admin_context("uitbetalen"),
        },
    )


def _refuse_reversed_bank_file(request, batch):
    record_event(
        "credits.batch_download_refused",
        target=batch,
        details={"reference": batch.reference, "status": batch.status},
    )
    messages.error(
        request,
        f"Ronde {batch.reference} is teruggedraaid. Een teruggedraaide ronde "
        "levert geen bankbestand meer op; gebruik het overzicht als bewijs van "
        "wat er is aangeboden.",
    )
    return redirect("credit_payout_detail", batch_id=batch.pk)


@admin_required
def credit_payout_file(request, batch_id):
    """Het bankbestand, elke keer opnieuw opgebouwd uit de vastgelegde regels.

    Het bevat de rekeningnummers van alle vrijwilligers tegelijk en komt daarom
    nooit op schijf te staan. Een teruggedraaide ronde levert het niet meer op:
    haar bedragen staan weer op het saldo en gaan mee in de volgende ronde, dus
    een tweede uitvoerbaar bestand voor hetzelfde geld mag niet bestaan.
    """
    limited = enforce(request, EXPORT, user_identity(request))
    if limited:
        return limited
    batch = get_object_or_404(CreditPayoutBatch, pk=batch_id)
    # Ophalen legt vast dat het bestand is gedownload. Dat mag alleen vanaf
    # de eigen pagina (of het adres zelf intikken) gebeuren, niet via een link
    # op een andere site waar een beheerder op klikt.
    if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
        messages.error(request, "Haal het bankbestand op met de knop op deze pagina.")
        return redirect("credit_payout_detail", batch_id=batch.pk)
    if batch.reversed:
        return _refuse_reversed_bank_file(request, batch)
    try:
        require_recent_passkey(request)
    except PermissionDenied:
        messages.error(
            request,
            "Bevestig met de schermvergrendeling van je toestel en probeer het opnieuw.",
        )
        return redirect("credit_payout_detail", batch_id=batch.pk)
    lines = list(batch.lines.all())
    if any(not line.iban for line in lines):
        return HttpResponse("Deze ronde is geanonimiseerd en is geen uitvoerbare bankopdracht meer.", status=410)
    # Onder de rijvergrendeling opnieuw kijken: een terugdraaiing die net vóór
    # deze regel binnenkwam, wint.
    claimed = claim_bank_file(batch)
    if claimed is None:
        return _refuse_reversed_bank_file(request, batch)
    payload = build_credit_transfer(claimed, lines, created_at=claimed.created_at)
    record_event(
        "credits.batch_downloaded",
        target=claimed,
        details={"reference": claimed.reference, "lines": len(lines)},
    )
    response = HttpResponse(payload, content_type="application/xml")
    response["Content-Disposition"] = (
        f'attachment; filename="{claimed.reference}.xml"'
    )
    return response


@admin_required
def credit_payout_overview(request, batch_id):
    """Een overzicht van een ronde dat bij geen enkele bank in te dienen is.

    Bedoeld als bewijs van wat er is aangeboden, vooral bij een teruggedraaide
    ronde. Geen pain.001 en geen volledige rekeningnummers: sommige banken
    lezen ook CSV-batches in, en met alleen de laatste cijfers kan dat niet.
    """
    limited = enforce(request, EXPORT, user_identity(request))
    if limited:
        return limited
    batch = get_object_or_404(CreditPayoutBatch, pk=batch_id)
    lines = list(batch.lines.select_related("user"))
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="{batch.reference}-overzicht.csv"'
    )
    response.write("\ufeff")
    writer = csv.writer(response, dialect="excel", delimiter=";")
    banner = (
        "TERUGGEDRAAID - dit is geen bankopdracht"
        if batch.reversed
        else "Overzicht - dit is geen bankopdracht"
    )
    writer.writerow([banner, batch.reference, batch.get_status_display()])
    writer.writerow(["Vrijwilliger", "Tenaamstelling", "Rekening (laatste cijfers)", "Bedrag", "Omschrijving"])
    for line in lines:
        writer.writerow([
            safe_spreadsheet_value(line.user.get_full_name()),
            safe_spreadsheet_value(line.holder_name),
            f"...{iban_tools.last_digits(line.iban)}" if line.iban else "",
            f"{line.amount:.2f}".replace(".", ","),
            safe_spreadsheet_value(line.remittance_info),
        ])
    record_event(
        "credits.batch_overview_downloaded",
        target=batch,
        details={"reference": batch.reference, "status": batch.status, "lines": len(lines)},
    )
    return response


@require_POST
@admin_required
def credit_payout_reverse(request, batch_id):
    require_recent_passkey(request)
    batch = get_object_or_404(CreditPayoutBatch, pk=batch_id)
    form = PayoutReversalForm(request.POST, batch=batch)
    if not form.is_valid():
        messages.error(request, "Vul een reden in om de ronde terug te draaien.")
        return redirect("credit_payout_detail", batch_id=batch.pk)
    try:
        reversed_now = reverse_batch(
            batch,
            actor=request.user,
            reason=form.cleaned_data["reason"],
            bank_rejected=form.cleaned_data.get("bank_rejected", False),
        )
    except BankRejectionRequired as exc:
        messages.error(request, str(exc))
        return redirect("credit_payout_detail", batch_id=batch.pk)
    if not reversed_now:
        batch.refresh_from_db()
        messages.info(
            request,
            "Deze ronde was al teruggedraaid."
            if batch.status == CreditPayoutBatch.Status.REVERSED
            else "Deze ronde kan niet worden teruggedraaid.",
        )
        return redirect("credit_payout_detail", batch_id=batch.pk)
    record_event(
        "credits.batch_reversed",
        target=batch,
        details={
            "reference": batch.reference,
            "reason": form.cleaned_data["reason"],
            "bank_rejected": form.cleaned_data.get("bank_rejected", False),
        },
    )
    messages.success(
        request,
        f"Ronde {batch.reference} is teruggedraaid. De saldi staan er weer.",
    )
    return redirect("credit_payout_detail", batch_id=batch.pk)


@admin_required
def break_settings_edit(request):
    """Pauzeregels op een eigen, vindbare plek onder Beheer.

    Stond eerder verstopt onderaan de platformpagina, die over naam en slogan
    gaat. De hoofdschakelaar bepaalt of er überhaupt een pauzeveld verschijnt
    bij het invoeren van uren.
    """
    platform, _ = PlatformSettings.objects.get_or_create(
        pk=1,
        defaults={"name": settings.PASSKEY_RP_NAME},
    )
    was_enabled = platform.breaks_enabled
    form = BreakSettingsForm(request.POST or None, instance=platform)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        platform = form.save(commit=False)
        platform.updated_by = request.user
        platform.save()
        record_event(
            "platform.breaks_updated",
            target=platform,
            details={
                "was_enabled": was_enabled,
                "enabled": platform.breaks_enabled,
                "after_hours": platform.auto_break_after_hours,
                "minutes": platform.auto_break_minutes,
            },
        )
        messages.success(
            request,
            "De pauzeregels zijn opgeslagen."
            if platform.breaks_enabled
            else "Pauzes staan uit. Het pauzeveld is verdwenen uit het urenformulier.",
        )
        return redirect("break_settings_edit")
    return render(
        request,
        "uren/break_settings.html",
        {"form": form, "platform": platform},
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


def _practice_summary():
    from .practice import practice_summary

    return practice_summary()


def _passkey_policy_rows(platform):
    rows = []
    for account in (
        User.objects.exclude(status=User.Status.DELETED)
        .annotate(active_passkey_count=Count(
            "passkeys",
            filter=Q(passkeys__revoked_at__isnull=True),
        ))
        .order_by("full_name", "username")
    ):
        if platform.passkey_policy == PlatformSettings.PasskeyPolicy.DISABLED:
            effective = "Noodstand: niet verplicht"
        elif platform.passkey_policy == PlatformSettings.PasskeyPolicy.OPTIONAL:
            effective = "Optioneel"
        elif platform.passkey_policy == PlatformSettings.PasskeyPolicy.REQUIRED:
            effective = "Verplicht door platform"
        elif account.is_admin or account.is_controller:
            effective = "Verplicht voor beheer en controle"
        elif account.passkey_requirement == User.PasskeyRequirement.REQUIRED:
            effective = "Altijd verplicht"
        elif account.passkey_requirement == User.PasskeyRequirement.EXEMPT:
            if (
                account.passkey_exempt_until
                and account.passkey_exempt_until <= timezone.now()
            ):
                effective = "Verplicht: uitzondering verlopen"
            elif account.passkey_exempt_until:
                effective = (
                    "Uitzondering voor eigen uren tot "
                    f"{format_datetime(account.passkey_exempt_until)}"
                )
            else:
                effective = "Uitzondering voor eigen uren"
        else:
            effective = "Verplicht: volgt platform"
        rows.append(
            {
                "account": account,
                "form": PasskeyUserPolicyForm(
                    instance=account,
                    prefix=f"account-{account.pk}",
                    platform_policy=platform.passkey_policy,
                ),
                "effective": effective,
            }
        )
    return rows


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


def _start_page_name(user):
    """De startpagina van dit account.

    Een controleur zonder vrijwilligersrol had geen eigen startscherm: Start en
    Mijn uren toonden een lege pagina (B13). Voor hem is de check de start.
    Een beheerder zonder vrijwilligersrol houdt Start met zijn snelkoppelingen.
    """
    if user.is_volunteer or user.is_admin:
        return "dashboard"
    if user.is_controller:
        return "round_start"
    return "dashboard"


@login_required
def dashboard(request):
    """Klokken: shift, clock state and the scan button."""
    if request.user.is_active_operator and _start_page_name(request.user) != "dashboard":
        return redirect(_start_page_name(request.user))
    # Een account zonder de module Uren (en zonder beheer) heeft hier niets te
    # zoeken; het startscherm toont de modules die het wel heeft.
    if (
        request.user.is_active_operator
        and not (request.user.is_volunteer or request.user.is_admin)
        and home_url() != reverse("dashboard")
    ):
        return redirect(home_url())
    return _volunteer_page(request, "dashboard")


@login_required
def my_hours(request):
    """Mijn uren: totals, registrations, special days and downloads."""
    if request.user.is_active_operator and not request.user.is_volunteer:
        return redirect(_start_page_name(request.user))
    return _volunteer_page(request, "my_hours")


# Periodes onder Mijn uren. Het seizoen is de standaard: een opbouwseizoen van
# drie à vier maanden, geen kalendermaand. "all" is de oude naam voor het hele
# seizoen en blijft werken voor bestaande links.
HOURS_PERIODS = ("seizoen", "month", "year", "all")
# Hoe ver vooruit en achteruit een dienst de grote scanknop naar voren haalt.
SCAN_PROMINENT_MINUTES = 60
UPCOMING_SHIFT_LIMIT = 5


def _clock_state(user, open_entry, now):
    """De kloktoestand als zin: ingeklokt, vandaag uitgeklokt of nog niet.

    Na het uitklokken zei Start "Je bent nog niet ingeklokt" onder "Je dienst
    nu"; dat klopte niet meer.
    """
    if open_entry:
        return {
            "state": "working",
            "since": open_entry.started_at,
            "text": f"Ingeklokt sinds {format_time(open_entry.started_at)}",
        }
    day_start = timezone.make_aware(datetime.combine(timezone.localdate(now), time.min))
    last = (
        TimeEntry.objects.filter(
            volunteer=user, ended_at__isnull=False, ended_at__gte=day_start
        )
        .order_by("-ended_at")
        .first()
    )
    if last:
        return {
            "state": "clocked_out",
            "since": last.ended_at,
            "text": f"Uitgeklokt om {format_time(last.ended_at)}",
        }
    return {"state": "idle", "since": None, "text": "Je bent nog niet ingeklokt."}


def _volunteer_page(request, page):
    if not request.user.is_active_operator:
        return render(request, "uren/account_pending.html")
    from .seasons import current_season, reward_progress, season_totals, seasons_for

    # Het seizoen dat wordt getoond. Standaard het huidige; onder Mijn uren kan
    # een vorig seizoen worden gekozen, alleen-lezen. Na een reset leek de
    # geschiedenis anders leeg, terwijl de uren gewoon bewaard waren.
    seasons = seasons_for(request.user) if page == "my_hours" else [current_season(request.user)]
    selected_season = seasons[0]
    requested_season = request.GET.get("seizoen", "")
    if page == "my_hours" and requested_season.isdecimal():
        selected_season = next(
            (season for season in seasons if season.cycle == int(requested_season)),
            seasons[0],
        )
    season_readonly = not selected_season.current
    # De lijst toont de locatie en hoe er is uitgeklokt: in dezelfde query,
    # niet twee extra per regel.
    user_entries = TimeEntry.objects.filter(
        volunteer=request.user, hours_cycle=selected_season.cycle
    ).select_related("start_location", "end_proof")
    open_entry = _current_hours_entries(
        TimeEntry.objects.filter(volunteer=request.user, ended_at__isnull=True)
    ).first()
    hours_period = request.GET.get("periode", "seizoen")
    if hours_period not in HOURS_PERIODS or season_readonly:
        hours_period = "seizoen"
    total_entries = user_entries.filter(
        ended_at__isnull=False,
        status__in=(TimeEntry.Status.APPROVED, TimeEntry.Status.PENDING),
    )
    local_today = timezone.localdate()
    # Het periodefilter gold eerder alleen voor de samenvatting. De lijst
    # eronder toonde altijd de laatste registraties, zodat "Deze maand" de
    # totalen wel veranderde en de tabel niet -- twee getallen die elkaar op
    # hetzelfde scherm tegenspraken.
    period_entries = user_entries
    if hours_period == "month":
        period_start = timezone.make_aware(
            datetime.combine(local_today.replace(day=1), time.min)
        )
        total_entries = total_entries.filter(started_at__gte=period_start)
        period_entries = period_entries.filter(started_at__gte=period_start)
        hours_period_label = "Deze maand"
    elif hours_period == "year":
        period_start = timezone.make_aware(
            datetime.combine(local_today.replace(month=1, day=1), time.min)
        )
        total_entries = total_entries.filter(started_at__gte=period_start)
        period_entries = period_entries.filter(started_at__gte=period_start)
        hours_period_label = "Dit jaar"
    else:
        hours_period_label = selected_season.name
    # Ruim genoeg dat "Meer tonen" het overneemt; de lijst begon met acht en
    # kwam daarmee nooit aan dat vouwpunt toe, waardoor registratie negen en
    # verder nergens in de app te zien was.
    recent_entries = period_entries[:RECENT_ENTRY_LIMIT]
    period_totals = total_entries.aggregate(
        approved=Coalesce(
            Sum(
                "stored_duration_minutes",
                filter=Q(status=TimeEntry.Status.APPROVED),
            ),
            0,
        ),
        pending=Coalesce(
            Sum(
                "stored_duration_minutes",
                filter=Q(status=TimeEntry.Status.PENDING),
            ),
            0,
        ),
    )
    approved_minutes = period_totals["approved"]
    pending_minutes = period_totals["pending"]
    admin_stats = None
    if request.user.is_admin:
        admin_stats = {
            "active": _current_hours_entries(
                TimeEntry.objects.filter(ended_at__isnull=True)
            ).count(),
            "pending_accounts": User.objects.filter(status=User.Status.PENDING).count(),
            "pending_entries": _current_hours_entries(
                TimeEntry.objects.filter(status=TimeEntry.Status.PENDING)
            ).count(),
            "auto_closed": _current_hours_entries(
                TimeEntry.objects.filter(
                    auto_closed=True,
                    status=TimeEntry.Status.PENDING,
                )
            ).count(),
        }
    # Eigen diensten: de lopende of eerstvolgende, plus de bouwdagen daarna.
    now = timezone.now()
    upcoming_shifts = list(
        Shift.objects.filter(
            volunteer=request.user,
            cancelled_at__isnull=True,
            ends_at__gte=now,
        )
        .select_related("location")
        .order_by("starts_at")[:UPCOMING_SHIFT_LIMIT]
    )
    # De grote scanknop staat voorop als iemand ingeklokt is of er binnen een
    # uur voor of na nu een dienst is (ook een lopende dienst); anders eerst
    # de seizoensvoortgang en de komende bouwdagen.
    margin = timedelta(minutes=SCAN_PROMINENT_MINUTES)
    scan_prominent = bool(open_entry) or any(
        shift.starts_at <= now + margin and shift.ends_at >= now - margin
        for shift in upcoming_shifts
    ) or Shift.objects.filter(
        volunteer=request.user,
        cancelled_at__isnull=True,
        ends_at__gte=now - margin,
        ends_at__lt=now,
    ).exists()
    current_shift = next(
        (shift for shift in upcoming_shifts if shift.starts_at <= now), None
    )
    next_shift = next(
        (shift for shift in upcoming_shifts if shift.starts_at > now), None
    )

    # De speciale dagen komen uit dezelfde berekening als de tegoedenpagina.
    # Alleen ophalen als er iets te tonen valt: zonder dagen is het een
    # overbodige berekening op elke dashboardweergave.
    special_day_rows = []
    live_request = request.headers.get("X-Live-Region") == "true"
    if page == "my_hours" and not live_request and SpecialDay.objects.filter(
        active=True, show_on_dashboard=True, ends_at__gte=now - timedelta(days=14)
    ).exists():
        special_day_rows = dashboard_special_days(
            request.user, summarise(request.user), now=now
        )

    context = {
        "special_days": special_day_rows,
        "open_entry": open_entry,
        "recent_entries": recent_entries,
        "current_shift": current_shift,
        "next_shift": next_shift,
        "upcoming_shifts": upcoming_shifts,
        "admin_stats": admin_stats,
        "has_passkey": request.user.passkeys.filter(revoked_at__isnull=True).exists(),
        "payout_account_missing": payout_account_missing(request.user),
        "hours_period": hours_period,
        "hours_period_label": hours_period_label,
        "hours_periods": [
            ("seizoen", selected_season.name),
            ("month", "Deze maand"),
            ("year", "Dit jaar"),
        ],
        "season": season_totals(request.user, selected_season.cycle),
        "seasons": [
            {
                "cycle": season.cycle,
                "name": season.name,
                "current": season.current,
                "selected": season.cycle == selected_season.cycle,
                "started_at": season.started_at,
                "ended_at": season.ended_at,
                "url": (
                    reverse("my_hours")
                    if season.current
                    else f"{reverse('my_hours')}?seizoen={season.cycle}"
                ),
            }
            for season in seasons
        ],
        "season_readonly": season_readonly,
        "scan_prominent": scan_prominent,
        "clock_state": _clock_state(request.user, open_entry, now),
        # Munten en tickets op Start, geld alleen op de pagina Tegoeden. Lui:
        # de berekening draait pas als een template erom vraagt.
        "reward_progress": (
            SimpleLazyObject(lambda: reward_progress(request.user, now=now))
            if page == "dashboard" and request.user.is_volunteer
            else {"visible": False, "next": None, "earned": []}
        ),
        "dashboard_live_url": (
            f"{reverse(page)}?periode={hours_period}"
            + (f"&seizoen={selected_season.cycle}" if season_readonly else "")
        ),
        "auto_closed_entries": [
            entry for entry in recent_entries if entry.auto_closed and entry.status == TimeEntry.Status.PENDING
        ],
        "period_minutes": approved_minutes + pending_minutes,
        "manual_clock_action": "out" if open_entry else "in",
        "manual_clock_label": "Uitklokken" if open_entry else "Inklokken",
        "manual_clock_auto_approve": PlatformSettings.current().auto_approve_manual_clock,
        "manual_clock_passkey_required": passkey_required(
            request.user,
            purpose=f"manual_clock:{'out' if open_entry else 'in'}",
        ),
        "manual_clock_idempotency_key": secrets.token_urlsafe(18),
        "volunteer_totals": {
            "approved": _duration_label(approved_minutes),
            "pending": _duration_label(pending_minutes),
            "registered": _duration_label(approved_minutes + pending_minutes),
        },
    }
    # "Mijn rooster" en de beschikbaarheid: de komende diensten (tot tien) en
    # hoeveel van de komende bouwdagen de vrijwilliger heeft ingevuld. Niet in
    # het live-fragment dat elke paar seconden wordt opgehaald.
    if not live_request:
        context.update(volunteer_planning_context(request.user))
    templates = {
        "dashboard": ("uren/dashboard.html", "uren/_dashboard_live.html"),
        "my_hours": ("uren/my_hours.html", "uren/_my_hours_live.html"),
    }[page]
    if live_request:
        return render(request, templates[1], context)
    return render(request, templates[0], context)


def _enforce_scan_limits(request):
    """Begrens scans per IP en, voor een ingelogd account, ook per account.

    De IP-grens moet ruim zijn omdat een heel vrijwilligersteam achter één
    gedeeld wifi-adres zit; zonder de tweede grens zou één account dat blijft
    scannen daarin onopgemerkt blijven.
    """
    limited = enforce(request, PROOF_SCAN, f"ip:{ip_identity(request)}")
    if limited:
        return limited
    if request.user.is_authenticated:
        return enforce(request, PROOF_SCAN_ACCOUNT, f"user:{request.user.pk}")
    return None


def nfc_tap(request):
    limited = _enforce_scan_limits(request)
    if limited:
        return limited
    try:
        # NTAG 424 mirrors the three counter bytes as six hexadecimal digits.
        counter = parse_sdm_counter(request.GET.get("ctr", ""))
        proof = bind_nfc_tap(
            request,
            uid=request.GET.get("uid", "").upper(),
            counter=counter,
            mac=request.GET.get("cmac", ""),
        )
    except (ValueError, PermissionDenied) as exc:
        return render(
            request,
            "uren/proof_error.html",
            {"error": str(exc), "scan_error": True},
            status=403,
        )
    request.session["pending_proof"] = str(proof.pk)
    if not request.user.is_authenticated:
        messages.info(
            request,
            "Log binnen 2 minuten in met een actief vrijwilligersaccount. "
            "Nog geen account? Vraag er een aan en scan na activatie opnieuw.",
        )
        return redirect(f"{reverse('login')}?next={reverse('clock_confirm')}")
    return redirect("clock_confirm")


def qr_scan(request):
    limited = _enforce_scan_limits(request)
    if limited:
        return limited
    try:
        proof = bind_qr_scan(request, token=request.GET.get("code", ""))
    except QRAlreadyUsed:
        messages.info(request, "Deze scan is al verwerkt. Hieronder zie je of je in- of uitgeklokt bent.")
        return redirect("dashboard")
    except PermissionDenied as exc:
        return render(
            request,
            "uren/proof_error.html",
            {"error": str(exc), "scan_error": True},
            status=403,
        )
    request.session["pending_proof"] = str(proof.pk)
    if not request.user.is_authenticated:
        messages.info(
            request,
            "Log binnen 2 minuten in met een actief vrijwilligersaccount. "
            "Nog geen account? Vraag er een aan en scan na activatie opnieuw.",
        )
        return redirect(f"{reverse('login')}?next={reverse('clock_confirm')}")
    return redirect("clock_confirm")


@volunteer_required
def clock_confirm(request):
    proof_id = request.session.get("pending_proof")
    if not proof_id:
        return render(
            request,
            "uren/proof_error.html",
            {"error": "Scan eerst de NFC-sticker of QR-code op je werkplek."},
            status=400,
        )
    proof = (
        AttendanceProof.objects.select_related("location")
        .filter(pk=proof_id)
        .first()
        if _is_uuid(proof_id)
        else None
    )
    if proof is None:
        request.session.pop("pending_proof", None)
        return render(
            request,
            "uren/proof_error.html",
            {
                "error": (
                    "Dit aanwezigheidsbewijs is onbekend of verlopen. "
                    "Scan de NFC-sticker of QR-code opnieuw."
                )
            },
            status=403,
        )
    open_started = (
        TimeEntry.objects.filter(volunteer=request.user, ended_at__isnull=True)
        .values_list("started_at", flat=True)
        .first()
    )
    has_open_entry = open_started is not None
    # Binnen DOUBLE_SCAN_SECONDS na het inklokken telt een scan niet als
    # uitklokken (services.clock); zeg dat vooraf in plaats van achteraf.
    just_clocked_in = bool(
        open_started
        and (timezone.now() - open_started).total_seconds() < getattr(settings, "DOUBLE_SCAN_SECONDS", 60)
    )
    if proof.clock_mode == "clock_in":
        clock_action_label = "Inklokken"
    elif proof.clock_mode == "clock_out":
        clock_action_label = "Uitklokken"
    else:
        clock_action_label = "Uitklokken" if has_open_entry else "Inklokken"
    passkey_purpose = f"clock:{proof.pk}"
    idempotency_key = secrets.token_urlsafe(18)
    # Inklokken via de kiosk-QR krijgt de werkplek uit het rooster (W-FB-03);
    # laat zien welke dat wordt als die afwijkt van de plek van het scherm.
    workplace = (
        qr_clock_in_location(request.user, proof)
        if clock_action_label == "Inklokken"
        else proof.location
    )
    return render(
        request,
        "uren/clock_confirm.html",
        {
            "proof": proof,
            "workplace": workplace,
            "idempotency_key": idempotency_key,
            "passkey_recent": bool(recent_passkey(request, purpose=passkey_purpose)),
            "passkey_required": passkey_required(
                request.user,
                purpose=passkey_purpose,
            ),
            "passkey_purpose": passkey_purpose,
            "clock_action_label": clock_action_label,
            "is_clock_out": clock_action_label == "Uitklokken",
            "just_clocked_in": just_clocked_in,
        },
    )


@require_POST
@volunteer_required
def clock_action(request):
    proof_id = request.POST.get("proof_id", "")
    idempotency_key = request.POST.get("idempotency_key", "")
    if not idempotency_key:
        raise ValidationError("Idempotentiesleutel ontbreekt.")
    prior = ActionIdempotency.objects.filter(
        user=request.user, key=idempotency_key
    ).first()
    if prior:
        request.session.pop("pending_proof", None)
        return redirect("dashboard")
    passkey = require_recent_passkey(
        request, purpose=f"clock:{proof_id}", consume=True
    )
    try:
        entry, action = clock_with_proof(
            request,
            proof_id=proof_id,
            passkey=passkey,
            idempotency_key=idempotency_key,
        )
    except (PermissionDenied, ValidationError) as exc:
        return render(request, "uren/proof_error.html", {"error": str(exc)}, status=403)
    request.session.pop("pending_proof", None)
    if action == "duplicate":
        messages.info(
            request,
            "Je was net al ingeklokt en blijft ingeklokt. Scan bij het weggaan opnieuw.",
        )
    elif action == "in":
        messages.success(request, "Je bent ingeklokt.")
    elif entry.status == TimeEntry.Status.APPROVED:
        messages.success(request, "Je bent uitgeklokt. Je uren zijn goedgekeurd.")
    else:
        messages.success(
            request, "Je bent uitgeklokt. Een beheerder bekijkt de registratie nog."
        )
    return redirect("dashboard")


@require_POST
@volunteer_required
def manual_clock_action(request):
    # De grote klokknop op Start stuurt mee waar hij vandaan komt, zodat je
    # na de tik gewoon op Start blijft. Alleen een adres op deze site.
    back_to = _safe_next(request) or reverse("dashboard")
    expected_action = request.POST.get("action", "")
    idempotency_key = request.POST.get("idempotency_key", "")
    if expected_action not in {"in", "out"} or not idempotency_key:
        messages.error(request, "De handmatige klokactie kon niet worden uitgevoerd.")
        return redirect(back_to)
    prior = ActionIdempotency.objects.filter(
        user=request.user,
        key=idempotency_key,
    ).first()
    if prior:
        return redirect(back_to)
    try:
        passkey = require_recent_passkey(
            request,
            purpose=f"manual_clock:{expected_action}",
            consume=True,
        )
        entry, action = clock_manually(
            user=request.user,
            passkey=passkey,
            expected_action=expected_action,
            idempotency_key=idempotency_key,
        )
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, str(exc))
        return redirect(back_to)
    # De melding zegt wat er echt gebeurde: goedgekeurd door de app, of
    # klaar voor beoordeling (nooit "direct goedgekeurd" als dat niet zo is,
    # W-FB-04).
    if action == "in":
        messages.success(request, "Je bent ingeklokt.")
    elif entry.status == TimeEntry.Status.APPROVED:
        messages.success(
            request, f"Je bent uitgeklokt. {entry.duration_label} staat erbij."
        )
    else:
        messages.success(
            request,
            "Je bent uitgeklokt. Je uren staan klaar voor beoordeling.",
        )
    return redirect(back_to)


@volunteer_required
def manual_entry(request, entry_id=None):
    entry = None
    if entry_id:
        entry = get_object_or_404(
            TimeEntry,
            pk=entry_id,
            volunteer=request.user,
            hours_cycle=request.user.current_hours_cycle,
        )
    initial = None
    if entry:
        initial = {
            "started_at": timezone.localtime(entry.started_at).strftime("%Y-%m-%dT%H:%M"),
            "ended_at": timezone.localtime(entry.ended_at).strftime("%Y-%m-%dT%H:%M") if entry.ended_at else "",
            "note": entry.note,
            # Zonder de vastgelegde pauze toonde het formulier een leeg
            # pauzeveld, en zette het opslaan de pauze op nul. Wie alleen een
            # opmerking bijwerkte, zag zijn duur daardoor per keer met de hele
            # pauze groeien.
            "break_minutes": entry.break_minutes,
        }
    form = ManualEntryForm(
        request.POST or None,
        initial=initial,
        volunteer=request.user,
        entry=entry,
        allow_override=request.user.is_admin,
    )
    passkey_purpose = f"manual:{entry.pk if entry else 'new'}"
    if request.method == "POST" and form.is_valid():
        try:
            passkey = require_recent_passkey(
                request, purpose=passkey_purpose, consume=True
            )
            submit_manual_entry(
                user=request.user,
                started_at=form.cleaned_data["started_at"],
                ended_at=form.cleaned_data["ended_at"],
                note=form.cleaned_data["note"],
                passkey=passkey,
                entry=entry,
                # Staat het pauzeveld niet in het formulier, dan geeft dit
                # formulier geen uitspraak over de pauze en blijft de
                # vastgelegde waarde staan. Bij nieuwe uren betekent een leeg
                # veld: de automatische pauzeregel, net als bij klokken (B11).
                break_minutes=(
                    None
                    if "break_minutes" not in form.fields
                    else form.cleaned_data.get("break_minutes")
                    if entry is None
                    else form.cleaned_data.get("break_minutes") or 0
                ),
                allow_conflict=bool(form.cleaned_data.get("allow_conflict")),
                override_reason=form.cleaned_data.get("override_reason", ""),
            )
        except (PermissionDenied, ValidationError) as exc:
            message = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            form.add_error(None, message)
        else:
            messages.success(request, "De uren staan klaar voor beoordeling.")
            return redirect("my_hours")
    return render(
        request,
        "uren/manual_entry.html",
        {
            "form": form,
            "entry": entry,
            "passkey_recent": bool(recent_passkey(request, purpose=passkey_purpose)),
            "passkey_purpose": passkey_purpose,
            "passkey_required": passkey_required(
                request.user,
                purpose=passkey_purpose,
            ),
        },
    )


def _passkey_ceremony_body(request):
    """De JSON van een afgeronde ceremonie: een object met een credential-object.

    Een lijst, een getal of een tekst op die plek liep anders als TypeError of
    AttributeError door tot een serverfout, terwijl het gewoon een kapot
    verzoek is.
    """
    data = json.loads(request.body)
    credential = data.get("credential") if isinstance(data, dict) else None
    if not isinstance(credential, dict):
        raise ValueError("Ongeldige passkeyrespons.")
    return data, credential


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


def _next_season_name(current_name):
    """De naam van het volgende seizoen: het jaartal in de huidige naam plus
    één ("Opbouw KOZ 2027" -> "Opbouw KOZ 2028"), anders volgend jaar."""
    match = re.search(r"(19|20)\d{2}", current_name or "")
    if match:
        year = int(match.group(0))
        return f"{current_name[:match.start()]}{year + 1}{current_name[match.end():]}"
    return f"Seizoen {timezone.localdate().year + 1}"


def _recovery_state(user):
    latest = user.passkey_recoveries.order_by("-requested_at").first()
    if not latest:
        return ""
    if latest.status == PasskeyRecovery.Status.PENDING:
        return "pending"
    if (
        latest.status == PasskeyRecovery.Status.APPROVED
        and latest.used_at is None
        and latest.expires_at
        and latest.expires_at > timezone.now()
    ):
        return "approved"
    return ""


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


@controller_required
def round_start(request):
    open_rounds = (
        AttendanceRound.objects.filter(
            controller=request.user,
            completed_at__isnull=True,
        )
        .select_related("location")
        .order_by("-started_at")
    )
    # Een werkplek waar deze controleur al een lopende check heeft, zou de
    # server toch weigeren. Die hoort dus niet in de keuzelijst te staan.
    form = RoundStartForm(
        request.POST or None,
        busy_location_ids=[round_obj.location_id for round_obj in open_rounds],
    )
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        try:
            with transaction.atomic():
                round_obj = AttendanceRound.objects.create(
                    controller=request.user,
                    location=form.cleaned_data["location"],
                    roster_frozen_at=timezone.now(),
                )
                entries = list(
                    TimeEntry.objects.filter(
                        ended_at__isnull=True,
                        start_location=round_obj.location,
                    )
                    # Wie controleert, controleert zichzelf niet: een eigen
                    # "aanwezig" zou een doorgestuurde sticker-uitklok
                    # alsnog goedkeuren (FB-004).
                    .exclude(volunteer=request.user)
                    .only("pk", "volunteer_id")
                )
                AttendanceRoundParticipant.objects.bulk_create(
                    [
                        AttendanceRoundParticipant(
                            round=round_obj,
                            volunteer_id=entry.volunteer_id,
                            entry=entry,
                        )
                        for entry in entries
                    ]
                )
        except IntegrityError:
            messages.error(
                request,
                "Voor deze werkplek heb je al een lopende check. Hervat die eerst.",
            )
            return redirect("round_start")
        record_event("attendance.round_started", target=round_obj)
        return redirect("round_detail", round_id=round_obj.pk)
    return render(
        request,
        "uren/round_start.html",
        {"form": form, "open_rounds": open_rounds},
    )


@controller_required
def round_detail(request, round_id):
    round_obj = get_object_or_404(
        AttendanceRound.objects.select_related("location"), pk=round_id, controller=request.user
    )
    observations = (
        AttendanceObservation.objects.filter(round=round_obj)
        .select_related(
            "volunteer",
            "entry",
            "entry__start_location",
        )
        .order_by("-checked_at")
    )
    active_entries = _round_remaining_entries(round_obj, observations).select_related(
        "volunteer", "start_location", "start_proof"
    )
    if round_obj.completed_at:
        active_entries = active_entries.none()
    context = {
        "round": round_obj,
        "active_entries": active_entries,
        "observations": observations,
    }
    if request.headers.get("X-Live-Region") == "true":
        return render(request, "uren/_round_live.html", context)
    return render(request, "uren/round_detail.html", context)


def _round_remaining_entries(round_obj, observations=None):
    observations = observations or AttendanceObservation.objects.filter(
        round=round_obj
    )
    if round_obj.roster_frozen_at:
        queryset = TimeEntry.objects.filter(
            pk__in=round_obj.participants.values("entry_id")
        )
    else:
        queryset = TimeEntry.objects.filter(
            ended_at__isnull=True,
            start_location=round_obj.location,
        )
    return queryset.exclude(pk__in=observations.values("entry_id"))


@require_POST
@controller_required
def observe(request, round_id, user_id):
    require_recent_passkey(request)
    round_obj = get_object_or_404(AttendanceRound, pk=round_id, controller=request.user)
    if user_id == request.user.pk:
        raise PermissionDenied("Je kunt jezelf niet controleren.")
    volunteer = get_object_or_404(User, pk=user_id, is_volunteer=True)
    form = ObservationForm(request.POST)
    observation = None
    error = ""
    if not form.is_valid():
        error = "Kies een geldige uitkomst."
        messages.error(request, error)
    else:
        try:
            observation = record_observation(
                round_obj=round_obj,
                volunteer=volunteer,
                outcome=form.cleaned_data["outcome"],
                note=form.cleaned_data["note"],
                clock_out=form.cleaned_data["clock_out"],
            )
        except TimeEntry.DoesNotExist:
            error = "Deze vrijwilliger is niet meer actief op deze werkplek."
            messages.error(request, error)
        except IntegrityError:
            error = "Deze vrijwilliger is al vastgelegd in deze check."
            messages.error(request, error)
        except ValidationError as exc:
            error = str(exc)
            messages.error(request, error)
    if request.headers.get("HX-Request") == "true":
        if not observation:
            return HttpResponse(error or "Opslaan is niet gelukt.", status=422)
        remaining_count = _round_remaining_entries(round_obj).count()
        response = render(
            request,
            "uren/_round_observation_response.html",
            {
                "observation": observation,
                "remaining_count": remaining_count,
                "checked_count": round_obj.observations.count(),
            },
        )
        # De live-regio ververst meteen, zodat de persoon naar "Gecontroleerd" schuift.
        response["HX-Trigger"] = "uren-gewijzigd"
        return response
    return redirect("round_detail", round_id=round_obj.pk)


@require_POST
@controller_required
def round_complete(request, round_id):
    require_recent_passkey(request)
    with transaction.atomic():
        round_obj = get_object_or_404(
            AttendanceRound.objects.select_for_update(),
            pk=round_id,
            controller=request.user,
        )
        remaining = _round_remaining_entries(round_obj).exists()
        if remaining:
            messages.error(
                request,
                "Leg voor iedereen een uitkomst vast voordat je de check afrondt.",
            )
            return redirect("round_detail", round_id=round_obj.pk)
        if not round_obj.completed_at:
            round_obj.completed_at = timezone.now()
            round_obj.save(update_fields=("completed_at",))
            record_event("attendance.round_completed", target=round_obj)
            observed = round_obj.observations.count()
            messages.success(
                request,
                f"De aanwezigheidscheck bij {round_obj.location.name} is afgerond: "
                f"{observed} {'persoon' if observed == 1 else 'personen'} vastgelegd.",
            )
        else:
            messages.info(request, "Deze aanwezigheidscheck was al afgerond.")
    return redirect("round_start")


@require_POST
@login_required
def round_cancel(request, round_id):
    if not request.user.is_active_operator or not (
        request.user.is_controller or request.user.is_admin
    ):
        raise PermissionDenied
    require_recent_passkey(request)
    with transaction.atomic():
        round_obj = get_object_or_404(
            AttendanceRound.objects.select_for_update(),
            pk=round_id,
        )
        if not request.user.is_admin and round_obj.controller_id != request.user.pk:
            raise PermissionDenied
        if not round_obj.completed_at:
            now = timezone.now()
            round_obj.cancelled_at = now
            round_obj.completed_at = now
            round_obj.save(update_fields=("cancelled_at", "completed_at"))
            record_event("attendance.round_cancelled", target=round_obj)
    messages.success(request, "De aanwezigheidscheck is geannuleerd.")
    if request.user.is_admin and round_obj.controller_id != request.user.pk:
        return redirect("admin_dashboard")
    return redirect("round_start")


# Panelen van het beheeroverzicht. Voorheen stonden ze alle vijf onder elkaar
# op één pagina: ruim tienduizend pixels op een telefoon, en de live-verversing
# haalde elke vijf seconden het geheel opnieuw op. Nu wordt alleen het
# geopende paneel berekend en ververst.
ADMIN_PANELS = (
    ("overzicht", "Overzicht"),
    ("beoordelen", "Beoordelen"),
    ("werk", "Aan het werk"),
    ("signalen", "Signalen"),
    ("rondes", "Checks"),
    ("uren", "Per persoon"),
    ("downloaden", "Downloaden"),
)
ADMIN_PANEL_NAMES = {name for name, _ in ADMIN_PANELS}
# Het beheer is ingedeeld naar de fase van het evenement. Elk oud paneel hoort
# bij minstens één fase, zodat elke bestaande link (?deel=...) blijft werken.
ADMIN_PHASES = (
    ("voorbereiden", "Voorbereiden"),
    ("tijdens", "Tijdens"),
    ("afronden", "Afronden"),
)
ADMIN_PHASE_PANELS = {
    "voorbereiden": (),
    "tijdens": ("beoordelen", "werk", "signalen", "rondes"),
    "afronden": ("beoordelen", "uren", "downloaden"),
}
# Het downloadpaneel bevat een formulier dat de gebruiker aan het invullen kan
# zijn; dat mag nooit onder zijn handen worden vervangen.
LIVE_ADMIN_PANELS = {"beoordelen", "uren", "werk", "rondes"}
# Signalen worden bij het openen berekend; live verversen zou die
# berekening elke vijf seconden herhalen zonder dat er iets verandert.

# Hoeveel rijen het beoordeelpaneel en het rooster hoogstens tonen. De lijst
# wordt afgekapt om de pagina hanteerbaar te houden; dat de lijst is afgekapt
# hoort er dan wel bij te staan.
PENDING_PANEL_LIMIT = 50
SHIFT_LIST_LIMIT = 200


def _volunteer_hours_overview():
    """Totalen per vrijwilliger, in de database opgeteld."""
    latest_entry = TimeEntry.objects.filter(
        volunteer=OuterRef("pk"),
        hours_cycle=OuterRef("current_hours_cycle"),
    ).order_by("-started_at")
    in_current_cycle = Q(time_entries__hours_cycle=F("current_hours_cycle"))
    closed = Q(time_entries__ended_at__isnull=False)
    volunteers = (
        User.objects.filter(is_volunteer=True)
        .annotate(
            approved_minutes=Coalesce(
                Sum(
                    "time_entries__stored_duration_minutes",
                    filter=in_current_cycle
                    & closed
                    & Q(time_entries__status=TimeEntry.Status.APPROVED),
                ),
                0,
            ),
            pending_minutes=Coalesce(
                Sum(
                    "time_entries__stored_duration_minutes",
                    filter=in_current_cycle
                    & closed
                    & Q(time_entries__status=TimeEntry.Status.PENDING),
                ),
                0,
            ),
            last_started_at=Subquery(latest_entry.values("started_at")[:1]),
            last_status=Subquery(latest_entry.values("status")[:1]),
            last_assurance=Subquery(latest_entry.values("assurance")[:1]),
        )
        .order_by("full_name", "username")
    )
    return [
        {
            "user": volunteer,
            "approved_label": _duration_label(volunteer.approved_minutes),
            "pending_label": _duration_label(volunteer.pending_minutes),
            # Een niet-opgeslagen instantie: puur om dezelfde statuslabels te
            # hergebruiken zonder de rij nogmaals op te halen.
            "last_entry": (
                TimeEntry(
                    started_at=volunteer.last_started_at,
                    status=volunteer.last_status,
                    assurance=volunteer.last_assurance,
                )
                if volunteer.last_started_at
                else None
            ),
        }
        for volunteer in volunteers
    ]


def _revision_values(values):
    """Oude of nieuwe waarden van een revisie, leesbaar voor de beoordelaar."""
    def moment(raw):
        try:
            return datetime.fromisoformat(raw) if raw else None
        except (TypeError, ValueError):
            return None

    started_at = moment(values.get("started_at"))
    ended_at = moment(values.get("ended_at"))
    status = values.get("status")
    return {
        "started_at": started_at,
        "ended_at": ended_at,
        "range_label": format_range(started_at, ended_at) if started_at else "",
        "break_minutes": values.get("break_minutes"),
        "note": values.get("note", ""),
        "status_label": TimeEntry(status=status).status_label if status else "",
    }


def _annotate_review_rows(entries):
    """Zet bij elke te beoordelen registratie wat de beoordelaar moet zien.

    Per registratie: de periode met einddatum als zij over middernacht loopt,
    de opmerking van de vrijwilliger, bij een aangepaste registratie de waarden
    vóór en na de laatste wijziging, en de aandachtspunten. Eén query voor alle
    revisies. Geeft dezelfde registraties terug, met extra attributen.
    """
    entries = list(entries)
    latest = {}
    for revision in (
        TimeEntryRevision.objects.filter(entry__in=entries)
        .select_related("changed_by")
        .order_by("entry_id", "-created_at", "-id")
    ):
        latest.setdefault(revision.entry_id, revision)
    for entry in entries:
        entry.range_label = format_range(entry.started_at, entry.ended_at)
        entry.review_note = entry.note
        entry.review_signals = entry.risk_labels
        revision = latest.get(entry.pk)
        entry.review_change = (
            {
                "changed_by": revision.changed_by.get_full_name(),
                "changed_at": revision.created_at,
                "reason": revision.reason,
                "before": _revision_values(revision.old_values),
                "after": _revision_values(revision.new_values),
            }
            if revision
            else None
        )
    return entries


# Pagina's die binnen dit interval na elkaar worden geopend, horen bij één
# bezoek: wisselen tussen panelen zet "nieuw sinds je laatste bezoek" dan niet
# op nul.
OVERVIEW_VISIT_GAP = timedelta(minutes=30)


def _overview_since(request, mark_seen):
    """Het vorige bezoek van deze beheerder, en leg het huidige vast.

    ``None`` bij een eerste bezoek. Het begin van het lopende bezoek staat in
    de sessie, zodat elke paginaweergave binnen hetzelfde bezoek dezelfde
    "nieuw"-tellers toont.
    """
    now = timezone.now()
    previous = mark_seen(request.user, now)
    key = "admin_overview_since"
    if previous is not None and now - previous < OVERVIEW_VISIT_GAP and key in request.session:
        stored = request.session[key]
        return datetime.fromisoformat(stored) if stored else None
    request.session[key] = previous.isoformat() if previous else ""
    return previous


def _admin_phase_and_panel(requested_panel, phase):
    """Beheer is sinds 2.0 per taak ingedeeld: één overzicht met tabbladen.
    De oude fase-parameter (``?fase=``) wordt nog geaccepteerd, zodat
    bewaarde links blijven werken, maar bepaalt niets meer."""
    panel = requested_panel if requested_panel in ADMIN_PANEL_NAMES else "overzicht"
    return "", tuple(name for name, _ in ADMIN_PANELS), panel


@admin_required
def admin_dashboard(request):
    return _render_admin_dashboard(
        request, request.GET.get("deel", ""), request.GET.get("fase", "")
    )


def _render_admin_dashboard(request, requested_panel, phase, *, export_form=None, status=200):
    from .overview import admin_overview, mark_seen, open_not_found_entries

    phase, phase_panels, panel = _admin_phase_and_panel(requested_panel, phase)
    live_request = request.headers.get("X-Live-Region") == "true"

    pending_queryset = _current_hours_entries(
        TimeEntry.objects.filter(status=TimeEntry.Status.PENDING)
    )
    # De tellers staan boven elk paneel en blijven dus altijd nodig. Het zijn
    # vier COUNT-queries in plaats van complete resultatensets.
    context = {
        "phase": phase,
        "phases": ADMIN_PHASES,
        "panel": panel,
        "panels": ADMIN_PANELS,
        "panel_is_live": panel in LIVE_ADMIN_PANELS,
        "active_count": _current_hours_entries(
            TimeEntry.objects.filter(ended_at__isnull=True)
        ).count(),
        "pending_count": pending_queryset.count(),
        # Alleen openstaande "niet aangetroffen": de registratie loopt nog of
        # wacht op beoordeling. Het oude getal telde elke waarneming ooit (B8).
        "missed_controls": open_not_found_entries().count(),
        "risk_entries": pending_queryset.exclude(risks=[]).count(),
        "live_url": f"{reverse('admin_dashboard')}?deel={panel}",
    }
    if panel == "signalen":
        context["signals"] = detect_signals()
    if not live_request and export_form is None:
        # Het bezoek wordt bij elk paneel vastgelegd; het overzicht zelf (met
        # alle signaalcontroles) staat alleen op het eerste paneel en wordt
        # dus ook alleen daar berekend.
        since = _overview_since(request, mark_seen)
        if panel == "overzicht":
            context["overview"] = admin_overview(request.user, since=since)
    if panel == "overzicht" and not live_request:
        context["checklist"] = _preparation_checklist()
        context["checklist_done"] = sum(1 for step in context["checklist"] if step["done"])

    if panel == "signalen":
        context["lookback_days"] = settings.RISK_LOOKBACK_DAYS
    elif panel == "beoordelen":
        # De kop toont het volledige aantal; zonder deze twee waarden zag een
        # beheerder "80 open" boven vijftig rijen, met eronder de mededeling
        # dat alles werd getoond.
        # Oudste eerst. Met de standaardvolgorde (nieuwste eerst) viel juist de
        # langst wachtende registratie buiten de afkapping en werd die dus
        # nooit beoordeeld; nu loopt de wachtrij leeg.
        context["pending"] = _annotate_review_rows(
            pending_queryset.select_related("volunteer", "end_proof").order_by(
                "started_at", "id"
            )[:PENDING_PANEL_LIMIT]
        )
        context["pending_limit"] = PENDING_PANEL_LIMIT
        context["pending_truncated"] = context["pending_count"] > PENDING_PANEL_LIMIT
        # Eigen uren gaan nooit mee in de bulk (FB-002): die beoordeelt een
        # andere beheerder, of — als er geen is — deze beheerder met een reden.
        context["clean_pending_count"] = _clean_pending_entries(
            pending_queryset.exclude(volunteer=request.user)
        ).count()
        context["self_review_blocked"] = other_active_admin_exists(request.user)
    elif panel == "uren":
        context["volunteer_overview"] = _volunteer_hours_overview()
    elif panel == "werk":
        context["active"] = _current_hours_entries(
            TimeEntry.objects.filter(ended_at__isnull=True)
        ).select_related("volunteer", "start_location")
    elif panel == "rondes":
        context["recent_rounds"] = (
            AttendanceRound.objects.select_related("controller", "location")
            .prefetch_related("observations")
            .exclude(controller=request.user, completed_at__isnull=True)
            .order_by("-started_at")[:8]
        )
    elif panel == "downloaden":
        context["export_form"] = export_form or ExportFilterForm()

    if live_request:
        return render(request, "uren/_admin_dashboard_live.html", context)
    return render(request, "uren/admin_dashboard.html", context, status=status)


def _duration_label(minutes):
    hours, remainder = divmod(minutes, 60)
    return f"{hours} u" if not remainder else f"{hours} u {remainder:02d} min"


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


# Alleen een registratie die achter een klokpunt vandaan komt én waarvan de
# tijden door niemand zijn verzonnen, telt als "bewezen". De bron hoort
# uitdrukkelijk bij die definitie: zelf ingevoerde uren hebben geen enkel bewijs
# achter zich en zijn juist de reden dat er wordt beoordeeld.
CLEAN_APPROVAL_SOURCES = (
    TimeEntry.Source.NFC,
    TimeEntry.Source.QR,
    TimeEntry.Source.BADGE,
)
# Het enige aandachtspunt dat de tijden niet aantast. Een controleur heeft de
# vrijwilliger dan fysiek aangetroffen en op dat moment uitgeklokt; begintijd
# komt van een klokpunt en de eindtijd van een waarneming ter plekke.
#
# Bewust NIET in deze verzameling:
#   handmatig_geklokt            - een van beide tijden is niet geklokt;
#   handmatig_aangepast          - de vrijwilliger heeft zelf bijgesteld;
#   niet_aangetroffen            - juist het geval om te bekijken;
#   automatisch_afgesloten       - eindtijd = begintijd + AUTO_CLOSE_HOURS en
#                                  is dus door niemand waargenomen.
BULK_APPROVABLE_RISKS = ("uitgeklokt_door_controleur",)


def _clean_pending_entries(queryset):
    """Registraties die in bulk mogen worden goedgekeurd.

    Blijft bewust een queryset: de bulkactie draait hem onder
    ``select_for_update`` en de tellers gebruiken ``.count()``. Een filter in
    Python zou die vergrendeling stukmaken.

    De vergelijking op hele lijsten kan omdat ``risks`` uitsluitend groeit via
    ``risks.append(...)`` in een vaste volgorde; er bestaat dus maar één
    schrijfwijze per verzameling. ``risks=[]`` staat er voor het geval een
    toekomstige flow een bewezen registratie zonder enig aandachtspunt naar
    beoordeling stuurt.
    """
    return queryset.filter(
        Q(risks=[]) | Q(risks=list(BULK_APPROVABLE_RISKS)),
        status=TimeEntry.Status.PENDING,
        ended_at__isnull=False,
        source__in=CLEAN_APPROVAL_SOURCES,
    )


@require_POST
@admin_required
def entries_approve_clean(request):
    """Keur in één keer alle bewezen registraties goed.

    Bewezen betekent: gestart bij een klokpunt (NFC of QR) en met tijden die
    niemand heeft verzonnen. In de praktijk is dat de vrijwilliger die door een
    controleur is aangetroffen en ter plekke uitgeklokt -- op een festivaldag
    tientallen per ronde.

    Handmatig geklokt of aangepast, niet aangetroffen, automatisch afgesloten
    en alle zelf ingevoerde uren blijven bewust buiten deze actie. Juist die
    gevallen horen stuk voor stuk te worden bekeken; dat is de kern van de
    beoordelingsflow.
    """
    require_recent_passkey(request)
    now = timezone.now()
    with transaction.atomic():
        entries = list(
            _clean_pending_entries(
                # ``of=("self",)`` beperkt de vergrendeling tot de registraties.
                # Zonder die grens vergrendelt PostgreSQL élke tabel in de
                # query, en die zijn er twee: ``_current_hours_entries``
                # vergelijkt met ``volunteer__current_hours_cycle`` en
                # ``select_related`` haalt de vrijwilliger erbij. De
                # bulkgoedkeuring hield daardoor de accountrij van iedere
                # betrokken vrijwilliger vast, en juist die rij vergrendelen
                # ``clock_with_proof`` en ``clock_manually`` bij elke klokactie.
                # Op een festivaldag stond het klokken stil zolang de
                # goedkeuring liep.
                _current_hours_entries(
                    TimeEntry.objects.select_for_update(of=("self",))
                )
            )
            # Functiescheiding (FB-002): eigen uren nooit in de bulk.
            .exclude(volunteer=request.user)
            .select_related("volunteer")
        )
        if not entries:
            messages.info(
                request,
                "Er zijn geen bewezen registraties om in bulk goed te keuren.",
            )
            return redirect(f"{reverse('admin_dashboard')}?deel=beoordelen")
        for entry in entries:
            entry.status = TimeEntry.Status.APPROVED
            entry.approved_by = request.user
            entry.approved_at = now
            entry.rejection_reason = ""
            # bulk_update slaat auto_now over, dus die zetten we zelf.
            entry.updated_at = now
        TimeEntry.objects.bulk_update(
            entries,
            ("status", "approved_by", "approved_at", "rejection_reason", "updated_at"),
        )
        record_event(
            "entry.bulk_approved",
            target=None,
            details={
                "count": len(entries),
                "entries": sorted(entry.pk for entry in entries),
                "volunteers": sorted({entry.volunteer_id for entry in entries}),
            },
        )
    for entry in entries:
        notify(
            entry.volunteer,
            kind=Notification.Kind.ENTRY_APPROVED,
            title="Je uren zijn goedgekeurd",
            body=(
                f"{entry.duration_label} op "
                f"{format_date(entry.started_at)} is goedgekeurd."
            ),
            push=False,
        )
    # Eén keer per vrijwilliger, ná de hele bulk: de mijlpaal hangt aan het
    # totaal, niet aan één registratie.
    for volunteer in {entry.volunteer for entry in entries}:
        notify_new_awards(volunteer, push=False)
    # Eén keer wekken per persoon in plaats van per registratie.
    for volunteer in {entry.volunteer for entry in entries}:
        wake(volunteer)
    messages.success(
        request,
        f"{len(entries)} bewezen registratie{'s' if len(entries) != 1 else ''} "
        "goedgekeurd. Registraties die stuk voor stuk beoordeeld moeten worden "
        "staan er nog.",
    )
    return redirect(f"{reverse('admin_dashboard')}?deel=beoordelen")


@require_POST
@admin_required
def entry_approve(request, entry_id):
    require_recent_passkey(request)
    with transaction.atomic():
        entry = get_object_or_404(
            TimeEntry.objects.select_for_update(),
            pk=entry_id,
            status=TimeEntry.Status.PENDING,
            ended_at__isnull=False,
        )
        try:
            self_reason = self_approval_override(
                request.user, entry, request.POST.get("self_approval_reason", "")
            )
        except PermissionDenied as exc:
            record_event(
                "entry.self_approval_refused",
                target=entry,
                details={"route": "entry_approve"},
            )
            if request.headers.get("HX-Request") == "true":
                return HttpResponse(str(exc), status=403)
            messages.error(request, str(exc))
            return redirect(f"{reverse('admin_dashboard')}?deel=beoordelen")
        entry.status = TimeEntry.Status.APPROVED
        entry.approved_by = request.user
        entry.approved_at = timezone.now()
        entry.rejection_reason = ""
        entry.save(update_fields=("status", "approved_by", "approved_at", "rejection_reason", "updated_at"))
        if self_reason is None:
            record_event("entry.approved", target=entry)
        else:
            record_event(
                "entry.self_approved",
                target=entry,
                details={"reason": self_reason, "route": "entry_approve"},
            )
    # Buiten de transactie: ``notify`` doet per pushabonnement een synchrone
    # HTTPS-aanroep met timeout. Binnen de transactie hield dat de vergrendeling
    # op deze registratie seconden vast per toestel van de vrijwilliger.
    notify(
        entry.volunteer,
        kind=Notification.Kind.ENTRY_APPROVED,
        title="Je uren zijn goedgekeurd",
        body=(
            f"{entry.duration_label} op "
            f"{format_date(entry.started_at)} is goedgekeurd."
        ),
    )
    notify_new_awards(entry.volunteer)
    if request.headers.get("HX-Request") == "true":
        # De rij verdwijnt; de tellers en de bulkknop ververst de pagina zelf
        # zodra dit signaal binnenkomt (B4: ze bleven tot een herlaadbeurt staan).
        response = HttpResponse("")
        response["HX-Trigger"] = json.dumps({
            "uren-gewijzigd": True,
            "melding": f"Uren van {entry.volunteer.get_full_name()} goedgekeurd.",
        })
        return response
    messages.success(
        request, f"De uren van {entry.volunteer.get_full_name()} zijn goedgekeurd."
    )
    return redirect(f"{reverse('admin_dashboard')}?deel=beoordelen")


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


@require_POST
@admin_required
def entry_clock_out(request, entry_id):
    """Iemand uitklokken die nog aan het werk staat (Beheer → Aan het werk)."""
    require_recent_passkey(request)
    try:
        entry = admin_clock_out(
            entry_id=entry_id, actor=request.user, reason=request.POST.get("reason", "")
        )
    except TimeEntry.DoesNotExist:
        raise Http404 from None
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(f"{reverse('admin_dashboard')}?deel=werk")
    notify(
        entry.volunteer,
        kind=Notification.Kind.AUTO_CLOSED,
        title="Een beheerder heeft je uitgeklokt",
        body=f"Om {format_time(entry.ended_at)}. De uren worden nog bekeken.",
    )
    messages.success(request, f"{entry.volunteer.get_full_name()} is uitgeklokt; de uren staan bij Beoordelen.")
    return redirect(f"{reverse('admin_dashboard')}?deel=werk")


@require_POST
@admin_required
def entry_reject(request, entry_id):
    """Wijs uren af, ook als ze al (automatisch) zijn goedgekeurd.

    Bewezen uren keuren vanzelf goed; een beheerder die achteraf iets ziet,
    moet ze dus nog kunnen afwijzen. Een registratie uit een afgesloten
    seizoen loopt daarbij via de correctie van die periode (TimeEntry.save).
    """
    require_recent_passkey(request)
    form = RejectionForm(request.POST)
    back = _safe_next(request) or f"{reverse('admin_dashboard')}?deel=beoordelen"
    if not form.is_valid():
        messages.error(request, "Een reden is verplicht.")
        return redirect(back)
    with transaction.atomic():
        entry = get_object_or_404(
            TimeEntry.objects.select_for_update(),
            pk=entry_id,
            status__in=(TimeEntry.Status.PENDING, TimeEntry.Status.APPROVED),
            ended_at__isnull=False,
        )
        previous_status = entry.status
        entry.status = TimeEntry.Status.REJECTED
        entry.rejection_reason = form.cleaned_data["reason"]
        entry.approved_by = None
        entry.approved_at = None
        entry.save(
            update_fields=("status", "rejection_reason", "approved_by", "approved_at", "updated_at"),
            financial_actor=request.user,
            financial_reason=f"Afgewezen: {form.cleaned_data['reason'][:200]}",
        )
        record_event(
            "entry.rejected",
            target=entry,
            details={"reason": form.cleaned_data["reason"], "previous_status": previous_status},
        )
    # Zie entry_approve: pushen hoort niet binnen een vergrendelde transactie.
    notify(
        entry.volunteer,
        kind=Notification.Kind.ENTRY_REJECTED,
        title="Je uren zijn afgewezen",
        body=(
            f"{entry.duration_label} op "
            f"{format_date(entry.started_at)}: "
            f"{form.cleaned_data['reason'][:160]}"
        ),
    )
    messages.success(
        request,
        f"De uren van {entry.volunteer.get_full_name()} op "
        f"{format_date(entry.started_at)} zijn afgewezen."
        + (" Ze waren al goedgekeurd." if previous_status == TimeEntry.Status.APPROVED else ""),
    )
    return redirect(back)


@admin_required
def admin_entry_edit(request, entry_id):
    entry = get_object_or_404(TimeEntry, pk=entry_id)
    initial = {
        "started_at": timezone.localtime(entry.started_at).strftime("%Y-%m-%dT%H:%M"),
        "ended_at": timezone.localtime(entry.ended_at).strftime("%Y-%m-%dT%H:%M") if entry.ended_at else "",
        "note": entry.note,
        "break_minutes": entry.break_minutes,
    }
    form = AdminEntryEditForm(
        request.POST or None,
        initial=initial,
        volunteer=entry.volunteer,
        entry=entry,
        allow_override=True,
    )
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        outcome = form.cleaned_data.get("outcome") or AdminEntryEditForm.APPROVE
        # Een beheercorrectie keurde altijd direct goed. Nu kiest de beheerder:
        # corrigeren en goedkeuren, corrigeren en de beoordeling open laten,
        # of corrigeren en afwijzen. Alleen goedkeuren van eigen uren valt
        # onder de functiescheiding: dat mag alleen als er geen andere actieve
        # beheerder is — met een reden (FB-002). Vóór de transactie, zodat de
        # weigering in het auditlog blijft staan; de eigenaar van een
        # registratie wijzigt nooit, dus de controle verschuift niet onder de
        # lock.
        try:
            self_reason = (
                self_approval_override(
                    request.user, entry, form.cleaned_data.get("override_reason", "")
                )
                if outcome == AdminEntryEditForm.APPROVE
                else None
            )
        except PermissionDenied as exc:
            record_event(
                "entry.self_approval_refused",
                target=entry,
                details={"route": "admin_entry_edit"},
            )
            form.add_error(None, str(exc))
            return render(
                request,
                "uren/admin_entry_edit.html",
                {
                    "entry": entry,
                    "form": form,
                    "own_entry": True,
                    "self_review_blocked": other_active_admin_exists(request.user),
                },
                status=403,
            )
        try:
            with transaction.atomic():
                locked = TimeEntry.objects.select_for_update().get(pk=entry.pk)
                locked_volunteer = User.objects.select_for_update().get(
                    pk=locked.volunteer_id
                )
                # Onder de lock kan de situatie zijn verschoven sinds het
                # formulier werd nagekeken -- bijvoorbeeld door een gelijktijdige
                # urenreset. Dat is een normale afloop en hoort als veldfout
                # terug te komen, niet als serverfout.
                validate_manual_interval(
                    user=locked_volunteer,
                    started_at=form.cleaned_data["started_at"],
                    ended_at=form.cleaned_data["ended_at"],
                    entry=locked,
                    allow_conflict=bool(form.cleaned_data.get("allow_conflict")),
                )
                old = {
                    "started_at": locked.started_at.isoformat(),
                    "ended_at": locked.ended_at.isoformat() if locked.ended_at else None,
                    "break_minutes": locked.break_minutes,
                    "note": locked.note,
                    "status": locked.status,
                }
                old_range = format_range(locked.started_at, locked.ended_at)
                locked.started_at = form.cleaned_data["started_at"]
                locked.ended_at = form.cleaned_data["ended_at"]
                # Het pauzeveld bestaat alleen wanneer de organisatie pauzes
                # gebruikt. Zonder deze regel bleef de oude pauze staan terwijl
                # het formulier suggereerde dat zij was aangepast.
                if "break_minutes" in form.fields:
                    locked.break_minutes = form.cleaned_data.get("break_minutes") or 0
                locked.note = form.cleaned_data["note"]
                times_changed = any(
                    name in form.changed_data
                    for name in ("started_at", "ended_at", "break_minutes")
                )
                if outcome == AdminEntryEditForm.APPROVE:
                    locked.status = TimeEntry.Status.APPROVED
                    locked.approved_by = request.user
                    locked.approved_at = timezone.now()
                    locked.rejection_reason = ""
                elif outcome == AdminEntryEditForm.REJECT:
                    locked.status = TimeEntry.Status.REJECTED
                    locked.approved_by = None
                    locked.approved_at = None
                    locked.rejection_reason = form.cleaned_data["rejection_reason"].strip()
                else:
                    # Beoordeling blijft open, voor een andere beheerder of
                    # later. Gewijzigde tijden zijn geen geklokte tijden meer:
                    # zonder aandachtspunt zou de bulkactie "bewezen" ze
                    # blind goedkeuren.
                    locked.status = TimeEntry.Status.PENDING
                    locked.approved_by = None
                    locked.approved_at = None
                    locked.rejection_reason = ""
                    if times_changed and "door_beheer_aangepast" not in locked.risks:
                        locked.risks = [*locked.risks, "door_beheer_aangepast"]
                locked.save(financial_actor=request.user,
                    financial_reason=form.cleaned_data.get("override_reason", "").strip() or "Correctie door beheerder")
                new = {
                    "started_at": locked.started_at.isoformat(),
                    "ended_at": locked.ended_at.isoformat(),
                    "break_minutes": locked.break_minutes,
                    "note": locked.note,
                    "status": locked.status,
                }
                TimeEntryRevision.objects.create(
                    entry=locked,
                    changed_by=request.user,
                    old_values=old,
                    new_values=new,
                    reason=(
                        form.cleaned_data.get("override_reason", "").strip()
                        or "Correctie door beheerder"
                    ),
                )
                record_event(
                    "entry.admin_corrected",
                    target=locked,
                    details={
                        "old": old,
                        "new": new,
                        "outcome": outcome,
                        "override_reason": form.cleaned_data.get(
                            "override_reason", ""
                        ).strip(),
                        "rejection_reason": locked.rejection_reason,
                    },
                )
                if self_reason is not None:
                    record_event(
                        "entry.self_approved",
                        target=locked,
                        details={"reason": self_reason, "route": "admin_entry_edit"},
                    )
        except (PermissionDenied, ValidationError) as exc:
            message = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            form.add_error(None, message)
        else:
            if locked.status == TimeEntry.Status.APPROVED and locked.volunteer_id != request.user.pk:
                # Een correctie zonder bericht viel vrijwilligers pas op als
                # het totaal niet klopte (productie-audit, november 2026).
                new_range = format_range(locked.started_at, locked.ended_at)
                notify(
                    locked.volunteer,
                    kind=Notification.Kind.ENTRY_APPROVED,
                    title="Je uren zijn aangepast en goedgekeurd",
                    body=(
                        f"{new_range} ({locked.duration_label}), was {old_range}."
                        if new_range != old_range
                        else f"{locked.duration_label} op {format_date(locked.started_at)} is goedgekeurd."
                    ),
                )
            if locked.status == TimeEntry.Status.REJECTED:
                notify(
                    locked.volunteer,
                    kind=Notification.Kind.ENTRY_REJECTED,
                    title="Je uren zijn afgewezen",
                    body=(
                        f"{locked.duration_label} op {format_date(locked.started_at)}: "
                        f"{locked.rejection_reason[:160]}"
                    ),
                )
            messages.success(
                request,
                {
                    AdminEntryEditForm.APPROVE: "De correctie is opgeslagen en goedgekeurd.",
                    AdminEntryEditForm.PENDING: "De correctie is opgeslagen. De beoordeling staat nog open.",
                    AdminEntryEditForm.REJECT: "De correctie is opgeslagen en de uren zijn afgewezen.",
                }[outcome],
            )
            return redirect(f"{reverse('admin_dashboard')}?deel=beoordelen")
    return render(
        request,
        "uren/admin_entry_edit.html",
        {
            "entry": entry,
            "form": form,
            "own_entry": entry.volunteer_id == request.user.pk,
            "self_review_blocked": other_active_admin_exists(request.user),
        },
    )


def _account_rows(request, queryset):
    """Accounts met wat de beheerpagina per account moet weten: aantal
    toestellen en waarom verwijderen of uren op nul zetten (nog) niet kan."""
    active_admin_ids = list(
        User.objects.filter(
            is_admin=True,
            status=User.Status.ACTIVE,
            is_active=True,
        ).values_list("pk", flat=True)[:2]
    )
    accounts = list(queryset.prefetch_related("passkeys"))
    open_entry_user_ids = set(
        TimeEntry.objects.filter(
            ended_at__isnull=True,
            volunteer_id__in=[account.pk for account in accounts],
        ).values_list("volunteer_id", flat=True)
    )
    pending_entry_user_ids = set(
        TimeEntry.objects.filter(
            status=TimeEntry.Status.PENDING,
            volunteer_id__in=[account.pk for account in accounts],
        ).values_list("volunteer_id", flat=True)
    )
    protected_admin_id = (
        active_admin_ids[0] if len(active_admin_ids) == 1 else None
    )
    for account in accounts:
        account.active_passkey_count = sum(
            1 for key in account.passkeys.all() if key.active
        )
        if account.pk == request.user.pk:
            account.deletion_blocked_reason = (
                "Je kunt je eigen account niet verwijderen."
            )
        elif account.pk == protected_admin_id:
            account.deletion_blocked_reason = (
                "Dit is het laatste actieve beheeraccount."
            )
        elif account.pk in open_entry_user_ids:
            account.deletion_blocked_reason = (
                "Klok deze persoon eerst uit."
            )
        else:
            account.deletion_blocked_reason = ""
        if account.pk in open_entry_user_ids:
            account.hours_reset_blocked_reason = (
                "Klok deze persoon eerst uit."
            )
        elif account.pk in pending_entry_user_ids:
            account.hours_reset_blocked_reason = (
                "Beoordeel eerst de openstaande uren."
            )
        else:
            account.hours_reset_blocked_reason = ""
    return accounts, protected_admin_id, open_entry_user_ids | pending_entry_user_ids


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


def _account_modules(account):
    from festival.access import modules_of

    return modules_of(account)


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

def _invitation_expiry_context():
    """Standaard en grenzen voor de einddatum van een uitnodigingslink.

    Als datum (``JJJJ-MM-DD``) voor een ``<input type="date">``: ``value``,
    ``min`` en ``max``.
    """
    from .seasons import (
        GENERAL_INVITE_MAX,
        PERSONAL_INVITE_DEFAULT,
        PERSONAL_INVITE_MAX,
        default_invitation_expiry,
    )

    now = timezone.now()

    def day(moment):
        return timezone.localtime(moment).date().isoformat()

    return {
        "invite_expiry_min": day(now + timedelta(days=1)),
        "invite_general_default": day(default_invitation_expiry(now)),
        "invite_general_max": day(now + GENERAL_INVITE_MAX),
        "invite_personal_default": day(now + PERSONAL_INVITE_DEFAULT),
        "invite_personal_max": day(now + PERSONAL_INVITE_MAX),
    }


def _freeze_credits(account, actor):
    """Zet het openstaande tegoed vast vóórdat de urenteller op nul gaat.

    Zonder deze stap zou het verhogen van ``current_hours_cycle`` het verdiende
    tegoed laten verdampen: de motor rekent alleen over de huidige periode.
    Correcties en uitkeringen staan al in het grootboek en blijven daar.
    """
    frozen = freeze_for(account, actor=actor)
    if not frozen:
        return
    record_event(
        "credits.frozen_on_reset",
        target=account,
        details={
            "cycle": account.current_hours_cycle,
            "amounts": {
                entry.credit_type.key: str(entry.amount) for entry in frozen
            },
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
        from .seasons import current_season_name, record_closed_season, season_start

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


def _close_season_for_everyone(request, *, back, season_name="", next_season_name=None):
    """Sluit het seizoen voor alle accounts af: elke urenteller op nul.

    Eén implementatie voor de knop onder Mensen & toegang en de begeleide stap
    "Seizoen afsluiten". Weigert zolang er iemand ingeklokt is of er uren op
    beoordeling wachten; bevriest eerst ieders tegoed (zie DESIGN.md) en legt
    het afgesloten seizoen per account vast, zodat het alleen-lezen zichtbaar
    blijft.
    """
    from .seasons import current_season_name, record_closed_season, season_start

    platform = PlatformSettings.current()
    if platform.practice_active:
        messages.error(request, "Beëindig eerst de oefenmodus; daarna kun je de urentellers resetten.")
        return redirect(back)
    with transaction.atomic():
        accounts = list(
            User.objects.select_for_update()
            .exclude(status=User.Status.DELETED)
            .order_by("pk")
        )
        if not accounts:
            messages.info(request, "Er zijn geen accounts om te resetten.")
            return redirect(back)
        unresolved = (
            # Ook hier ``of=("self",)``: ``select_related`` haalt de
            # vrijwilliger erbij, en zonder die grens vergrendelt PostgreSQL de
            # accountrijen een tweede keer, in een andere volgorde dan de
            # expliciete lock hierboven.
            TimeEntry.objects.select_for_update(of=("self",))
            .filter(volunteer__in=accounts)
            .filter(
                Q(ended_at__isnull=True)
                | Q(status=TimeEntry.Status.PENDING)
            )
            .select_related("volunteer")
        )
        blocked = unresolved.first()
        if blocked:
            messages.error(
                request,
                (
                    "De urentellers zijn niet gereset. "
                    f"{blocked.volunteer.get_full_name()} heeft nog een lopende "
                    "of te beoordelen registratie. Rond eerst alle openstaande uren af."
                ),
            )
            return redirect(back)
        now = timezone.now()
        closing_name = (season_name or "").strip()
        for account in accounts:
            _freeze_credits(account, request.user)
            record_closed_season(
                account,
                name=closing_name or current_season_name(season_start(account), platform),
                ended_at=now,
                actor=request.user,
            )
            account.current_hours_cycle += 1
            account.hours_cycle_started_at = now
        User.objects.bulk_update(
            accounts,
            ("current_hours_cycle", "hours_cycle_started_at"),
        )
        if next_season_name is not None:
            # Een nieuw seizoen: de naam van het oude mag niet blijven hangen,
            # en de einddatum hoorde bij het oude seizoen.
            PlatformSettings.objects.update_or_create(
                pk=1,
                defaults={"season_name": next_season_name.strip()[:80], "season_ends_on": None},
            )
        record_event(
            "account.hours_reset_all",
            details={
                "accounts": len(accounts),
                "reset_at": now.isoformat(),
                "season": closing_name,
                "next_season": (next_season_name or "").strip(),
            },
        )
    messages.success(
        request,
        f"Het seizoen is afgesloten: de urentellers van {len(accounts)} accounts staan weer op nul. "
        "Alle eerdere uren blijven zichtbaar en beschikbaar voor export.",
    )
    return redirect(back)


def season_close_summary():
    """De checklist van "Seizoen afsluiten".

    Wat moet er gebeuren voordat iedereen weer op nul begint: niemand meer
    ingeklokt, niets meer te beoordelen, tegoeden uitgereikt of uitbetaald en
    een export bewaard. Alleen de eerste twee blokkeren het afsluiten; de
    tegoeden worden bij het afsluiten bevroren en gaan dus niet verloren, en de
    export blijft later ook mogelijk, maar beide zijn het controleren waard.
    """
    from .credits_engine import build_context, summarise
    from .payouts import accounts_with_credits
    from .seasons import platform_season_totals

    accounts = User.objects.exclude(status=User.Status.DELETED)
    open_entries = TimeEntry.objects.filter(ended_at__isnull=True, volunteer__in=accounts)
    pending_entries = TimeEntry.objects.filter(
        status=TimeEntry.Status.PENDING, volunteer__in=accounts
    )
    blocking_names = list(
        User.objects.filter(
            pk__in=open_entries.values("volunteer_id").union(
                pending_entries.values("volunteer_id")
            )
        )
        .order_by("full_name", "username")
        .values_list("full_name", flat=True)[:10]
    )

    context = build_context()
    outstanding = {}
    for account in accounts_with_credits():
        for result in summarise(account, context=context, with_pending=False).results:
            if result.balance <= 0:
                continue
            row = outstanding.setdefault(
                result.credit_type.pk,
                {"credit_type": result.credit_type, "total": 0, "people": 0},
            )
            row["total"] += result.balance
            row["people"] += 1
    credits_rows = [
        {
            "credit_type": row["credit_type"],
            "name": row["credit_type"].name,
            "is_money": row["credit_type"].unit == CreditType.Unit.MONEY,
            "total_label": row["credit_type"].format_amount(row["total"]),
            "people": row["people"],
            "url": reverse("credit_payouts")
            if row["credit_type"].payable
            else reverse("credit_balances"),
        }
        for row in sorted(outstanding.values(), key=lambda item: item["credit_type"].sort_order)
    ]

    season = platform_season_totals()
    last_export = (
        AuditEvent.objects.filter(action="export.created")
        .order_by("-sequence")
        .values_list("occurred_at", flat=True)
        .first()
    )
    exported_this_season = bool(
        last_export and (season["started_at"] is None or last_export >= season["started_at"])
    )
    open_count = open_entries.count()
    pending_count = pending_entries.count()
    practice = PlatformSettings.current().practice_active
    return {
        "season": season,
        "open_entries": open_count,
        "pending_entries": pending_count,
        "blocking_names": blocking_names,
        "credits_outstanding": credits_rows,
        "export": {
            "url": f"{reverse('export_selection')}?hours_cycle=current&file_type=xlsx&include_credits=on",
            "panel_url": f"{reverse('admin_dashboard')}?deel=downloaden",
            "last_export_at": last_export,
            "exported_this_season": exported_this_season,
        },
        "practice_active": practice,
        "can_close": not open_count and not pending_count and not practice,
        "steps": [
            {
                "key": "uitklokken",
                "title": "Iedereen uitgeklokt",
                "done": not open_count,
                "blocking": True,
                "detail": "Niemand is meer ingeklokt" if not open_count else f"Nog {open_count} ingeklokt",
                "url": f"{reverse('admin_dashboard')}?deel=werk",
            },
            {
                "key": "beoordelen",
                "title": "Alle uren beoordeeld",
                "done": not pending_count,
                "blocking": True,
                "detail": "Alles is beoordeeld" if not pending_count else f"Nog {pending_count} te beoordelen",
                "url": f"{reverse('admin_dashboard')}?deel=beoordelen",
            },
            {
                "key": "tegoeden",
                "title": "Tegoeden uitgereikt en uitbetaald",
                "done": not credits_rows,
                "blocking": False,
                "detail": (
                    "Niets meer open"
                    if not credits_rows
                    else "Nog open: "
                    + ", ".join(
                        f"{row['total_label']} bij {row['people']} {'persoon' if row['people'] == 1 else 'mensen'}"
                        for row in credits_rows
                    )
                    + ". Wat openstaat, telt door in het nieuwe seizoen."
                ),
                "url": reverse("credit_balances"),
            },
            {
                "key": "export",
                "title": "Uren en tegoeden geëxporteerd",
                "done": exported_this_season,
                "blocking": False,
                "detail": (
                    f"Laatst op {format_datetime(last_export)}"
                    if last_export
                    else "Nog niet gedownload"
                ),
                "url": f"{reverse('admin_dashboard')}?deel=downloaden",
            },
        ],
    }


@admin_required
def season_close(request):
    """Begeleide stap "Seizoen afsluiten".

    Toont de checklist en sluit met bevestiging en passkey het seizoen voor
    iedereen af; dat is dezelfde reset als "Alle urentellers op nul" onder
    Mensen & toegang (``_close_season_for_everyone``). Het tweede formulier op
    de pagina zet de naam en einddatum van het seizoen en de automatische
    goedkeuring van bewezen uren.
    """
    from .seasons import current_season_name, platform_season_totals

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


def _end_user_sessions(user):
    """Gooi de lopende sessies van dit account er meteen uit.

    Django doet dit ook uit zichzelf, maar pas bij het volgende verzoek: een
    gewijzigd wachtwoord verandert ``get_session_auth_hash()`` en een
    geblokkeerd account valt af op ``ModelBackend.get_user()``. Deze scan is er
    voor de onmiddellijkheid -- een geopend tabblad hoort niet nog een
    paginaweergave lang mee te kunnen kijken.

    De sessietabel heeft geen kolom met de gebruiker, dus er is geen filter
    mogelijk: elke geldige sessie moet ontsleuteld worden. Dat is lineair in het
    aantal ingelogde gebruikers en daarmee prima op deze schaal. Alleen de twee
    kolommen die nodig zijn worden gelezen, en het verwijderen gebeurt in één
    query in plaats van per rij.
    """
    doomed = [
        session.session_key
        for session in Session.objects.filter(expire_date__gte=timezone.now())
        .only("session_key", "session_data")
        .iterator(chunk_size=500)
        if str(session.get_decoded().get("_auth_user_id", "")) == str(user.pk)
    ]
    if doomed:
        Session.objects.filter(session_key__in=doomed).delete()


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
    from .seasons import (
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


def _shift_queryset(filters):
    shifts = Shift.objects.select_related("volunteer", "location")
    period = filters.get("period") or "upcoming"
    now = timezone.now()
    if period == "upcoming":
        shifts = shifts.filter(ends_at__gte=now)
    elif period == "past":
        shifts = shifts.filter(ends_at__lt=now).order_by("-starts_at", "-id")
    elif period == "today":
        local_today = timezone.localdate()
        day_start = timezone.make_aware(datetime.combine(local_today, time.min))
        shifts = shifts.filter(
            starts_at__lt=day_start + timedelta(days=1),
            ends_at__gt=day_start,
        )
    if filters.get("volunteer"):
        shifts = shifts.filter(volunteer=filters["volunteer"])
    if filters.get("location"):
        shifts = shifts.filter(location=filters["location"])
    return shifts


@admin_required
def admin_shifts(request):
    """Rooster beheren: plannen wat er moet gebeuren.

    Zonder rooster kent de app alleen wat er gebeurd is. Een vrijwilliger die
    niet komt opdagen laat geen registratie achter en is daardoor onzichtbaar.
    """
    from .planning import repeat_weekly, save_new_shift
    from .roster import roster_days

    # Eigen id's: de bewerkdialoog van een dienst staat op dezelfde pagina.
    form = NewShiftForm(request.POST or None, auto_id="nieuw-%s")
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        with transaction.atomic():
            shift = save_new_shift(form.save(commit=False), actor=request.user)
            until = form.cleaned_data.get("repeat_until")
            repeated = repeat_weekly(shift, until, actor=request.user) if until else None
        messages.success(
            request,
            f"Dienst voor {shift.volunteer.get_full_name()} ingepland.",
        )
        if repeated is not None:
            _report_copy(request, repeated, verb="herhaald")
        if shift.starts_at < timezone.now():
            messages.warning(request, "Let op: deze dienst ligt in het verleden.")
        return redirect(f"{reverse('admin_shifts')}?{request.GET.urlencode()}")

    # Eigen id's: het nieuwe-dienstformulier op dezelfde pagina heeft ook
    # `id_volunteer` en `id_location`, en dan wezen de labels van dit formulier
    # naar de velden van het andere (FB-015). Geen prefix: dat zou de namen in
    # de querystring veranderen en bestaande filterlinks breken.
    filter_form = ShiftFilterForm(request.GET or None, auto_id="filter_%s")
    filters = filter_form.cleaned_data if filter_form.is_valid() else {}
    week = _roster_week(request)
    if week is not None:
        # Een week: alle zeven dagen, ongeacht het periodefilter.
        shifts = _shift_queryset({**filters, "period": "all"}).filter(
            starts_at__gte=week["starts_at"], starts_at__lt=week["ends_at"]
        )
        total = shifts.count()
        shown = list(shifts)
        days = roster_days(
            shown, days=[week["start"] + timedelta(days=offset) for offset in range(7)]
        )
        truncated = False
    else:
        shifts = _shift_queryset(filters)
        total = shifts.count()
        shown = list(shifts[:SHIFT_LIST_LIMIT])
        days = roster_days(shown)
        truncated = total > SHIFT_LIST_LIMIT
    return render(
        request,
        "uren/admin_shifts.html",
        {
            "form": form,
            "filter_form": filter_form,
            "shifts": shown,
            "roster_days": days,
            "roster_week": week,
            "roster_all_url": _roster_week_url(request, "alles"),
            "total": total,
            "shift_limit": SHIFT_LIST_LIMIT,
            "shifts_truncated": truncated,
        },
    )


def _roster_week_url(request, value):
    query = request.GET.copy()
    query["week"] = value
    return f"{reverse('admin_shifts')}?{query.urlencode()}"


def _roster_week(request):
    """De week van het rooster (``?week=2026-W45``), of None voor "Alles".

    Zonder ``week`` is het de huidige week, behalve wanneer er een periode is
    gekozen: dan geldt het oude periodefilter, zodat bestaande links naar
    "Geweest" of "Vandaag" blijven werken.
    """
    from .planning import local_midnight, monday_of, parse_iso_week, week_navigation

    value = request.GET.get("week", "")
    if value == "alles":
        return None
    monday = parse_iso_week(value)
    if monday is None:
        if request.GET.get("period"):
            return None
        monday = monday_of(timezone.localdate())
    week = week_navigation(monday)
    week.update(
        starts_at=local_midnight(monday),
        ends_at=local_midnight(monday + timedelta(days=7)),
        previous_url=_roster_week_url(request, week["previous"]),
        next_url=_roster_week_url(request, week["next"]),
        current_url=_roster_week_url(request, week["current"]),
    )
    return week


def _report_copy(request, result, *, verb="gekopieerd"):
    """Meld wat er is gekopieerd of herhaald, en wat is overgeslagen.

    Bij nul geslaagde kopieën alleen de waarschuwing: een groene "0 diensten
    gekopieerd." naast de melding dat alles botste, was verwarrend.
    """
    count = len(result.created)
    if count:
        messages.success(request, f"{count} dienst{'en' if count != 1 else ''} {verb}.")
    if result.skipped:
        names = ", ".join(
            sorted({shift.volunteer.get_full_name() for shift, _day, _reason in result.skipped})
        )
        reasons = ", ".join(sorted({reason for _shift, _day, reason in result.skipped}))
        messages.warning(
            request,
            f"{len(result.skipped)} niet {verb} ({reasons}): {names}.",
        )
    elif not count:
        messages.warning(request, f"Er is niets {verb}: kies een andere dag dan de brondag.")


@admin_required
def shift_edit(request, shift_id):
    shift = get_object_or_404(Shift, pk=shift_id)
    # Vóór is_valid(): een ModelForm zet de ingevulde waarden al op het object,
    # en dan zou het auditlog twee keer de nieuwe waarde noemen.
    old = {
        "volunteer": shift.volunteer_id,
        "location": shift.location.name,
        "starts_at": shift.starts_at.isoformat(),
        "ends_at": shift.ends_at.isoformat(),
    }
    form = ShiftForm(request.POST or None, instance=shift)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        shift = form.save()
        record_event(
            "shift.updated",
            target=shift,
            details={
                "old": old,
                "new": {
                    "volunteer": shift.volunteer_id,
                    "location": shift.location.name,
                    "starts_at": shift.starts_at.isoformat(),
                    "ends_at": shift.ends_at.isoformat(),
                },
            },
        )
        messages.success(request, "De dienst is bijgewerkt.")
        return redirect("admin_shifts")
    return render(request, "uren/admin_shift_edit.html", {"form": form, "shift": shift})


@require_POST
@admin_required
def shift_cancel(request, shift_id):
    require_recent_passkey(request)
    shift = get_object_or_404(Shift, pk=shift_id, cancelled_at__isnull=True)
    shift.cancelled_at = timezone.now()
    shift.save(update_fields=("cancelled_at", "updated_at"))
    record_event(
        "shift.cancelled",
        target=shift,
        details={"volunteer": shift.volunteer_id},
    )
    messages.success(request, "De dienst is geannuleerd.")
    return redirect("admin_shifts")


@admin_required
def admin_devices(request):
    apk_path = Path(settings.ANDROID_APK_PATH) if settings.ANDROID_APK_PATH else None
    return render(
        request,
        "uren/admin_devices.html",
        {
            "locations": Location.objects.order_by("name"),
            "kiosks": Kiosk.objects.filter(deleted_at__isnull=True)
            .select_related("location")
            .order_by("name"),
            "tags": NFCTag.objects.filter(deleted_at__isnull=True)
            .select_related("location")
            .order_by("name"),
            "location_form": LocationForm(prefix="location"),
            "kiosk_form": KioskForm(prefix="kiosk"),
            "tag_form": NFCTagForm(prefix="tag"),
            "android_apk_available": bool(
                apk_path and apk_path.is_file() and os.access(apk_path, os.R_OK)
            ),
        },
    )


@admin_required
def location_edit(request, location_id):
    location = get_object_or_404(Location, pk=location_id)
    old = {"name": location.name, "active": location.active}
    affected_kiosks = list(
        Kiosk.objects.filter(
            location=location,
            active=True,
            deleted_at__isnull=True,
        ).values_list("name", flat=True)
    )
    affected_tags = list(
        NFCTag.objects.filter(
            location=location,
            active=True,
            deleted_at__isnull=True,
        ).values_list("name", flat=True)
    )
    affected_devices = [
        *(f"QR-scherm ‘{name}’" for name in affected_kiosks),
        *(f"NFC-sticker ‘{name}’" for name in affected_tags),
    ]
    form = LocationEditForm(request.POST or None, instance=location)
    confirm_disable_required = False
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        disabling_in_use = (
            old["active"]
            and not form.cleaned_data["active"]
            and bool(affected_devices)
        )
        if disabling_in_use and request.POST.get("confirm_in_use") != "yes":
            confirm_disable_required = True
            form.add_error(
                "active",
                "Deze werkplek wordt nog door actieve klokpunten gebruikt. Bevestig hieronder dat je ze wilt stoppen.",
            )
        else:
            location = form.save()
            record_event(
                "location.updated",
                target=location,
                details={
                    "old": old,
                    "new": {"name": location.name, "active": location.active},
                    "affected_devices": affected_devices if disabling_in_use else [],
                },
            )
            if disabling_in_use:
                messages.warning(
                    request,
                    "De werkplek en de gekoppelde actieve klokpunten zijn nu niet beschikbaar.",
                )
            else:
                messages.success(request, "De werkplek is bijgewerkt.")
            return redirect(f"{reverse('admin_devices')}?tab=werkplekken")
    return render(
        request,
        "uren/admin_device_edit.html",
        {
            "title": "Werkplek aanpassen",
            "intro": "Wijzig de naam of maak deze werkplek tijdelijk onbeschikbaar.",
            "form": form,
            "affected_devices": affected_devices,
            "confirm_disable_required": confirm_disable_required,
        },
    )


@require_POST
@admin_required
def location_create(request):
    try:
        require_recent_passkey(request)
    except PermissionDenied:
        messages.error(
            request,
            "Bevestig met de schermvergrendeling van je toestel en probeer het opnieuw.",
        )
        return redirect(f"{reverse('admin_devices')}?tab=werkplekken")
    form = LocationForm(request.POST, prefix="location")
    if not form.is_valid():
        messages.error(
            request,
            "Die werkplek bestaat al. Kies een andere naam.",
        )
        return redirect(f"{reverse('admin_devices')}?tab=werkplekken&nieuw=1")
    location = form.save()
    record_event("location.created", target=location)
    messages.success(request, f"Werkplek ‘{location.name}’ toegevoegd.")
    return redirect(f"{reverse('admin_devices')}?tab=werkplekken")


@admin_required
def kiosk_edit(request, kiosk_id):
    kiosk = get_object_or_404(Kiosk, pk=kiosk_id, deleted_at__isnull=True)
    # Vóór is_valid(): een ModelForm zet de ingevulde waarden al op het object,
    # en dan zou het auditlog twee keer de nieuwe waarde noemen.
    old = {
        "name": kiosk.name,
        "location": kiosk.location_id,
        "clock_mode": kiosk.clock_mode,
        "reads_badges": kiosk.reads_badges,
    }
    form = KioskForm(request.POST or None, instance=kiosk)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        kiosk = form.save()
        record_event(
            "kiosk.updated",
            target=kiosk,
            details={
                "old": old,
                "new": {
                    "name": kiosk.name,
                    "location": kiosk.location_id,
                    "clock_mode": kiosk.clock_mode,
                },
            },
        )
        messages.success(request, "Het QR-scherm is bijgewerkt.")
        return redirect("admin_devices")
    return render(
        request,
        "uren/admin_device_edit.html",
        {
            "title": "QR-scherm aanpassen",
            "intro": (
                "De eerstvolgende QR-code gebruikt deze instellingen. "
                "Opnieuw koppelen is niet nodig."
            ),
            "form": form,
        },
    )


@require_POST
@admin_required
def kiosk_create(request):
    require_recent_passkey(request)
    form = KioskForm(request.POST, prefix="kiosk")
    if not form.is_valid():
        messages.error(request, "Controleer de gegevens van het QR-scherm.")
        return redirect("admin_devices")
    raw = secrets.token_urlsafe(32)
    kiosk = form.save(commit=False)
    kiosk.enrollment_token_hash = hash_token(raw)
    kiosk.enrollment_expires_at = timezone.now() + timedelta(minutes=15)
    kiosk.save()
    record_event("kiosk.created", target=kiosk)
    enrollment_url = crew_absolute_uri(
        request,
        reverse("kiosk_enroll", args=[kiosk.pk, raw])
    )
    return render(
        request,
        "uren/device_created.html",
        {
            "done_url": f"{reverse('admin_devices')}",
            "title": "QR-scherm aangemaakt",
            "explanation": "Open deze link één keer op de tablet. Hij verloopt over 15 minuten.",
            "device_url": enrollment_url,
        },
    )


@require_POST
@admin_required
def kiosk_revoke(request, kiosk_id):
    require_recent_passkey(request)
    kiosk = get_object_or_404(Kiosk, pk=kiosk_id, deleted_at__isnull=True)
    kiosk.active = False
    kiosk.revoked_at = timezone.now()
    kiosk.credential_hash = ""
    kiosk.save(update_fields=("active", "revoked_at", "credential_hash"))
    record_event("kiosk.revoked", target=kiosk)
    messages.success(request, "Het QR-scherm is uitgeschakeld.")
    return redirect("admin_devices")


@require_POST
@admin_required
def kiosk_reenroll(request, kiosk_id):
    require_recent_passkey(request)
    kiosk = get_object_or_404(Kiosk, pk=kiosk_id, deleted_at__isnull=True)
    raw = secrets.token_urlsafe(32)
    kiosk.active = True
    kiosk.revoked_at = None
    kiosk.credential_hash = ""
    kiosk.enrolled_at = None
    kiosk.enrollment_token_hash = hash_token(raw)
    kiosk.enrollment_expires_at = timezone.now() + timedelta(minutes=15)
    kiosk.save(
        update_fields=(
            "active",
            "revoked_at",
            "credential_hash",
            "enrolled_at",
            "enrollment_token_hash",
            "enrollment_expires_at",
        )
    )
    record_event("kiosk.reenrollment_created", target=kiosk)
    enrollment_url = crew_absolute_uri(
        request,
        reverse("kiosk_enroll", args=[kiosk.pk, raw])
    )
    return render(
        request,
        "uren/device_created.html",
        {
            "done_url": f"{reverse('admin_devices')}",
            "title": "Nieuwe koppellink gemaakt",
            "explanation": (
                "Open deze link één keer op het QR-scherm. "
                "De vorige apparaatkoppeling werkt niet meer."
            ),
            "device_url": enrollment_url,
        },
    )


@require_POST
@admin_required
def kiosk_delete(request, kiosk_id):
    require_recent_passkey(request)
    kiosk = get_object_or_404(Kiosk, pk=kiosk_id, deleted_at__isnull=True)
    now = timezone.now()
    kiosk.active = False
    kiosk.revoked_at = kiosk.revoked_at or now
    kiosk.deleted_at = now
    kiosk.credential_hash = ""
    kiosk.enrollment_token_hash = ""
    kiosk.enrollment_expires_at = None
    kiosk.save(
        update_fields=(
            "active",
            "revoked_at",
            "deleted_at",
            "credential_hash",
            "enrollment_token_hash",
            "enrollment_expires_at",
        )
    )
    record_event("kiosk.deleted", target=kiosk)
    messages.success(request, "Het QR-scherm is verwijderd.")
    return redirect("admin_devices")


@admin_required
def tag_edit(request, tag_id):
    tag = get_object_or_404(NFCTag, pk=tag_id, deleted_at__isnull=True)
    # Vóór is_valid(): een ModelForm zet de ingevulde waarden al op het object,
    # en dan zou het auditlog twee keer de nieuwe waarde noemen.
    old = {
        "name": tag.name,
        "location": tag.location_id,
        "clock_mode": tag.clock_mode,
    }
    form = NFCTagForm(request.POST or None, instance=tag)
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        tag = form.save()
        record_event(
            "nfc.tag_updated",
            target=tag,
            details={
                "old": old,
                "new": {
                    "name": tag.name,
                    "location": tag.location_id,
                    "clock_mode": tag.clock_mode,
                },
            },
        )
        messages.success(request, "De NFC-sticker is bijgewerkt.")
        return redirect(f"{reverse('admin_devices')}?tab=stickers")
    return render(
        request,
        "uren/admin_device_edit.html",
        {
            "title": "NFC-sticker aanpassen",
            "intro": (
                "Naam, werkplek en klokrichting veranderen direct. "
                "Je hoeft de sticker hiervoor niet opnieuw te scannen."
            ),
            "form": form,
        },
    )


@require_POST
@admin_required
def tag_create(request):
    require_recent_passkey(request)
    form = NFCTagForm(request.POST, prefix="tag")
    if not form.is_valid():
        messages.error(request, "Controleer de gegevens van de NFC-sticker.")
        return redirect(f"{reverse('admin_devices')}?tab=stickers")
    tag = form.save()
    record_event("nfc.tag_created", target=tag)
    messages.success(request, "NFC-sticker toegevoegd. Stel hem nu in met de Android-app.")
    return redirect(f"{reverse('admin_devices')}?tab=stickers")


@require_POST
@admin_required
def tag_revoke(request, tag_id):
    require_recent_passkey(request)
    tag = get_object_or_404(NFCTag, pk=tag_id, deleted_at__isnull=True)
    tag.active = False
    tag.revoked_at = timezone.now()
    tag.save(update_fields=("active", "revoked_at", "updated_at"))
    TagProvisioningToken.objects.filter(tag=tag).update(expires_at=timezone.now())
    record_event("nfc.tag_revoked", target=tag)
    messages.success(request, "De NFC-sticker is uitgeschakeld.")
    return redirect(f"{reverse('admin_devices')}?tab=stickers")


@require_POST
@admin_required
def tag_delete(request, tag_id):
    require_recent_passkey(request)
    tag = get_object_or_404(NFCTag, pk=tag_id, deleted_at__isnull=True)
    now = timezone.now()
    tag.active = False
    tag.revoked_at = tag.revoked_at or now
    tag.deleted_at = now
    tag.save(update_fields=("active", "revoked_at", "deleted_at", "updated_at"))
    TagProvisioningToken.objects.filter(
        tag=tag,
        expires_at__gt=now,
    ).update(expires_at=now)
    record_event("nfc.tag_deleted", target=tag)
    messages.success(request, "De NFC-sticker is verwijderd.")
    return redirect(f"{reverse('admin_devices')}?tab=stickers")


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


def _apply_export_filters(queryset, filters):
    hours_cycle = filters.get("hours_cycle") or "current"
    if hours_cycle == "current":
        queryset = queryset.filter(
            hours_cycle=F("volunteer__current_hours_cycle")
        )
    elif hours_cycle == "previous":
        queryset = queryset.filter(
            hours_cycle__lt=F("volunteer__current_hours_cycle")
        )
    if filters.get("date_from"):
        queryset = queryset.filter(started_at__date__gte=filters["date_from"])
    if filters.get("date_through"):
        queryset = queryset.filter(started_at__date__lte=filters["date_through"])
    if filters.get("volunteer"):
        queryset = queryset.filter(volunteer=filters["volunteer"])
    if filters.get("status"):
        queryset = queryset.filter(status=filters["status"])
    if filters.get("source"):
        queryset = queryset.filter(source=filters["source"])
    if filters.get("location"):
        queryset = queryset.filter(
            Q(start_location=filters["location"]) | Q(end_location=filters["location"])
        )
    if filters.get("risk") == "with":
        queryset = queryset.exclude(risks=[])
    elif filters.get("risk") == "without":
        queryset = queryset.filter(risks=[])
    return queryset


EXPORT_SPACE_MESSAGE = (
    "Het Excel-bestand kon nu niet worden gemaakt: de tijdelijke opslag van de "
    "server is vol. Kies CSV, of probeer het over enkele minuten opnieuw."
)


def _deliver_export(request, build, back):
    """Een export, of bij een volle tijdelijke opslag een melding (W-FB-13)."""
    try:
        return build()
    except ExportSpaceError:
        logger.warning("Excel-export mislukt: tijdelijke opslag vol.")
        messages.error(request, EXPORT_SPACE_MESSAGE)
        return redirect(back)


@volunteer_required
def own_hours_export(request, file_type):
    """Eigen urenoverzicht downloaden.

    De AVG geeft recht op inzage en dataportabiliteit. Tot nu toe kon alleen
    beheer exporteren, waardoor een vrijwilliger zijn eigen registraties niet
    kon opvragen. De selectie is hard begrensd op het eigen account.
    """
    if file_type not in ("csv", "xlsx"):
        raise Http404
    limited = enforce(request, EXPORT, user_identity(request))
    if limited:
        return limited
    queryset = TimeEntry.objects.filter(volunteer=request.user)
    return _deliver_export(
        request,
        lambda: export_queryset(
            request,
            queryset,
            file_type,
            include_credits=True,
            credit_users=[request.user],
        ),
        reverse("dashboard"),
    )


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


@volunteer_required
def own_credits_export(request, file_type):
    """De eigen tegoeden als los bestand, net als de eigen uren."""
    if file_type not in ("csv", "xlsx"):
        raise Http404
    limited = enforce(request, EXPORT, user_identity(request))
    if limited:
        return limited
    return _deliver_export(
        request,
        lambda: export_credits(request, [request.user], file_type),
        reverse("credits"),
    )


def _bearer(request):
    value = request.headers.get("Authorization", "")
    return value[7:] if value.startswith("Bearer ") else ""


@never_cache
def kiosk_enroll(request, kiosk_id, token):
    kiosk = get_object_or_404(Kiosk, pk=kiosk_id, deleted_at__isnull=True)

    def valid(candidate):
        return (
            candidate.active
            and not candidate.enrolled_at
            and candidate.enrollment_expires_at
            and candidate.enrollment_expires_at > timezone.now()
            and secrets.compare_digest(
                candidate.enrollment_token_hash,
                hash_token(token),
            )
        )

    if not valid(kiosk):
        return render(
            request,
            "uren/proof_error.html",
            {"error": "Deze koppellink is ongeldig of al gebruikt."},
            status=403,
        )
    if request.method != "POST":
        return render(request, "uren/kiosk_enroll.html", {"kiosk": kiosk})
    with transaction.atomic():
        kiosk = Kiosk.objects.select_for_update().get(pk=kiosk.pk)
        if not valid(kiosk):
            return render(
                request,
                "uren/proof_error.html",
                {"error": "Deze koppellink is inmiddels gebruikt of verlopen."},
                status=403,
            )
        credential = secrets.token_urlsafe(40)
        kiosk.credential_hash = hash_token(credential)
        kiosk.enrolled_at = timezone.now()
        kiosk.enrollment_token_hash = ""
        kiosk.enrollment_expires_at = None
        kiosk.save(
            update_fields=(
                "credential_hash",
                "enrolled_at",
                "enrollment_token_hash",
                "enrollment_expires_at",
            )
        )
        record_event("kiosk.enrolled", target=kiosk)
    return render(
        request,
        "uren/kiosk.html",
        {
            "kiosk": kiosk,
            "credential": credential,
            "badge_tap_url": reverse("kiosk_badge_api", args=[kiosk.pk]),
            "badge_location_url": reverse(
                "kiosk_badge_location_api", args=[kiosk.pk]
            ),
        },
    )


def kiosk_display(request, kiosk_id):
    kiosk = get_object_or_404(
        Kiosk,
        pk=kiosk_id,
        active=True,
        revoked_at__isnull=True,
        deleted_at__isnull=True,
        location__active=True,
    )
    return render(
        request,
        "uren/kiosk.html",
        {
            "kiosk": kiosk,
            "credential": "",
            "badge_tap_url": reverse("kiosk_badge_api", args=[kiosk.pk]),
            "badge_location_url": reverse(
                "kiosk_badge_location_api", args=[kiosk.pk]
            ),
        },
    )


@require_GET
@never_cache
def kiosk_qr_api(request, kiosk_id):
    kiosk = get_object_or_404(
        Kiosk.objects.select_related("location"),
        pk=kiosk_id,
        deleted_at__isnull=True,
    )
    if (
        not kiosk.active
        or kiosk.revoked_at
        or not kiosk.location.active
        or not kiosk_credential_matches(kiosk, _bearer(request))
    ):
        return JsonResponse({"error": "Ongeldige apparaatcredential."}, status=403)
    limited = enforce(request, KIOSK_REFRESH, f"kiosk:{kiosk.pk}")
    if limited:
        return limited
    now = timezone.now()
    token, payload = issue_qr_payload(kiosk, now=now)
    scan_url = crew_absolute_uri(request, f"{reverse('qr_scan')}?code={token}")
    return JsonResponse(
        {
            "window": payload["window"],
            "expires": payload["exp"],
            # Een relatieve resterende tijd laat de kiosk aftellen op de eigen
            # klok. Een tablet met een verkeerd ingestelde tijd zou anders elke
            # code direct als verlopen zien en blijven verversen.
            "ttl": max(0, int(payload["exp"] - now.timestamp())),
            "window_seconds": settings.QR_WINDOW_SECONDS,
            "scan_url": scan_url,
            "image_url": crew_absolute_uri(request, f"{reverse('kiosk_qr_image')}?data={token}"),
            "location": kiosk.location.name,
            "mode": kiosk.get_clock_mode_display(),
        }
    )


@csrf_exempt
@require_POST
@never_cache
def kiosk_badge_api(request, kiosk_id):
    """Een pasjestap die een leesstation heeft uitgelezen.

    Het leesstation is de handelende partij: het bewijst zichzelf met de
    apparaatsleutel die het bij het inschrijven kreeg. De vrijwilliger heeft
    hier geen sessie en geen passkey — dat is precies het punt van een pasje.

    Deze fase levert alleen het aanwezigheidsbewijs op; het klokken zelf komt
    er in de volgende stap bij.
    """
    kiosk = get_object_or_404(
        Kiosk.objects.select_related("location"),
        pk=kiosk_id,
        deleted_at__isnull=True,
    )
    if (
        not kiosk.active
        or kiosk.revoked_at
        or not kiosk.location.active
        or not kiosk_credential_matches(kiosk, _bearer(request))
    ):
        return JsonResponse({"ok": False, "error": "Ongeldige apparaatcredential."}, status=403)
    if not kiosk.reads_badges:
        return JsonResponse(
            {"ok": False, "error": "Dit scherm leest geen pasjes."}, status=403
        )
    limited = enforce(request, BADGE_TAP, f"kiosk:{kiosk.pk}")
    if limited:
        return limited
    try:
        data = json.loads(request.body)
        uid = str(data["uid"]).upper()
        if len(uid) != 14:
            raise ValueError
        bytes.fromhex(uid)
        # De NTAG spiegelt de teller als zes hexadecimale tekens, net als in de
        # URL die een telefoon zou openen.
        counter = parse_sdm_counter(data["ctr"])
        mac = str(data["cmac"])
    except (KeyError, TypeError, ValueError):
        return JsonResponse({"ok": False, "error": "Ongeldige pasjestap."}, status=400)
    try:
        proof = bind_badge_tap(kiosk, uid=uid, counter=counter, mac=mac)
    except PermissionDenied:
        # Eén tekst voor alle weigeringen: wie een gevonden pasje probeert,
        # hoort niet te leren of het bestaat, ingetrokken is of alleen de
        # verkeerde handtekening had. Het auditlog kent het verschil wel.
        return JsonResponse(
            {"ok": False, "error": "Dit pasje werkt hier niet. Meld je bij de organisatie."},
            status=403,
        )
    if _has_open_entry(proof.user) or kiosk.clock_mode == ClockMode.CLOCK_OUT:
        # Uitklokken gebeurt waar je nu staat — bij het leesstation — en vraagt
        # dus nooit iets. De werkplek waar iemand wérkte staat al op de
        # begintijd van de registratie; die is wat een presentieronde gebruikt.
        return _finish_badge_clock(proof, kiosk.location)
    location, options = badge_clock_location(proof.user)
    if location is None:
        return JsonResponse(
            {
                "ok": True,
                "needs_location": True,
                "proof": str(proof.pk),
                "name": proof.user.get_full_name().split(" ")[0],
                "locations": _badge_location_options(options),
            }
        )
    return _finish_badge_clock(proof, location)


def _has_open_entry(user):
    return TimeEntry.objects.filter(volunteer=user, ended_at__isnull=True).exists()


def _badge_feedback(entry, action, *, location, user):
    """Wat het leesstation aan de vrijwilliger laat zien.

    Bij het inklokken alleen waar en hoe laat: er is nog niets te melden en er
    staat iemand achter je te wachten. Bij het uitklokken de duur, het totaal
    van deze urenperiode en wat daar aan tegoed tegenover staat — voor wie geen
    telefoon heeft is dit scherm de enige plek waar hij die getallen ziet.
    """
    payload = {
        "ok": True,
        "action": action,
        "name": user.get_full_name().split(" ")[0],
        "location": location.name,
        "time": timezone.localtime(
            entry.started_at if action == "in" else entry.ended_at
        ).strftime("%H:%M"),
    }
    if action == "in":
        return payload
    totals = _current_hours_entries(
        TimeEntry.objects.filter(
            volunteer=user,
            status=TimeEntry.Status.APPROVED,
            ended_at__isnull=False,
        )
    ).aggregate(total=Coalesce(Sum("stored_duration_minutes"), 0))
    payload["duration"] = entry.duration_label
    payload["period_total"] = _duration_label(totals["total"])
    payload["credits"] = [
        {
            "name": result.credit_type.name,
            "balance": result.credit_type.format_amount(result.balance),
        }
        for result in summarise(user).results
        if result.credit_type.visible_on_page and result.worth_showing
    ]
    return payload


def _badge_location_options(options):
    return [{"id": item.pk, "name": item.name} for item in options]


@csrf_exempt
@require_POST
@never_cache
def kiosk_badge_location_api(request, kiosk_id):
    """De werkplek die de vrijwilliger op het scherm koos.

    Alleen nodig wanneer het rooster niets weet én er meer dan één werkplek is.
    """
    kiosk = _valid_badge_kiosk(kiosk_id, request)
    if kiosk is None:
        return JsonResponse(
            {"ok": False, "error": "Ongeldige apparaatcredential."}, status=403
        )
    limited = enforce(request, BADGE_TAP, f"kiosk:{kiosk.pk}")
    if limited:
        return limited
    try:
        data = json.loads(request.body)
        proof = AttendanceProof.objects.select_related("user", "kiosk").get(
            pk=data["proof"],
            kiosk=kiosk,
            source=AttendanceProof.Source.BADGE,
        )
        location = Location.objects.get(pk=int(data["location"]), active=True)
    except (
        KeyError,
        TypeError,
        ValueError,
        ValidationError,
        AttendanceProof.DoesNotExist,
        Location.DoesNotExist,
    ):
        return JsonResponse({"ok": False, "error": "Ongeldige keuze."}, status=400)
    return _finish_badge_clock(proof, location)


def _valid_badge_kiosk(kiosk_id, request):
    kiosk = (
        Kiosk.objects.select_related("location")
        .filter(pk=kiosk_id, deleted_at__isnull=True)
        .first()
    )
    if (
        kiosk is None
        or not kiosk.active
        or kiosk.revoked_at
        or not kiosk.location.active
        or not kiosk.reads_badges
        or not kiosk_credential_matches(kiosk, _bearer(request))
    ):
        return None
    return kiosk


def _finish_badge_clock(proof, location):
    try:
        entry, action = clock_with_badge(proof, location=location)
    except ValidationError as exc:
        return JsonResponse(
            {"ok": False, "error": exc.messages[0]}, status=409
        )
    except PermissionDenied as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=403)
    return JsonResponse(
        _badge_feedback(entry, action, location=location, user=proof.user)
    )


@require_GET
def kiosk_qr_image(request):
    token = request.GET.get("data", "")
    if not token or len(token) > 2048:
        return HttpResponse(status=400)
    try:
        # De uitkomst wordt niet gebruikt; het gaat om de weigering. Zonder deze
        # controle zou elke tekenreeks een QR-plaatje opleveren.
        verify_qr_payload(token)
    except PermissionDenied:
        return HttpResponse(status=403)
    # Per client, niet per kiosk. Deze URL is openbaar zodra iemand de code
    # scant -- het token zit in de scan-URL -- en met een grens per kiosk kon
    # één scanner in die twintig seconden de emmer van het scherm zelf
    # leegtrekken, waarna het echte scherm de rest van de minuut 429 kreeg. Nu
    # sluit een misbruiker alleen zichzelf buiten; de kiosk haalt zijn eigen
    # afbeelding op en blijft binnen zijn eigen grens.
    limited = enforce(request, KIOSK_REFRESH, f"kiosk-image-ip:{ip_identity(request)}")
    if limited:
        return limited
    scan_url = crew_absolute_uri(request, f"{reverse('qr_scan')}?code={token}")
    image = qrcode.make(scan_url, image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=2)
    output = io.BytesIO()
    image.save(output)
    return HttpResponse(output.getvalue(), content_type="image/svg+xml")


@require_GET
@never_cache
def assetlinks(request):
    """Digital Asset Links, zodat Android de instellink kan verifiëren.

    Zonder dit bestand kan Android niet vaststellen dat deze site en de
    beheerapp bij elkaar horen, en blijft alleen het custom scheme over. Dat
    scheme is niet exclusief: elke andere app die het registreert kan de
    instellink en daarmee het tagsleutelmateriaal onderscheppen.
    """
    if not settings.ANDROID_APP_FINGERPRINTS:
        raise Http404("Er zijn geen Android-vingerafdrukken geconfigureerd.")
    return JsonResponse(
        [
            {
                "relation": ["delegate_permission/common.handle_all_urls"],
                "target": {
                    "namespace": "android_app",
                    "package_name": settings.ANDROID_APP_PACKAGE,
                    "sha256_cert_fingerprints": settings.ANDROID_APP_FINGERPRINTS,
                },
            }
        ],
        safe=False,
    )


@require_GET
@never_cache
def tag_provision_applink(request, token):
    """Landingspagina voor de geverifieerde App Link.

    Android stuurt deze URL rechtstreeks naar de beheerapp. Een browser komt
    hier alleen wanneer de app ontbreekt of de verificatie nog niet rond is.
    De pagina zegt bewust niets over de geldigheid van het token, zodat zij
    geen orakel wordt.
    """
    return render(request, "uren/nfc_provision_applink.html")


@admin_required
def admin_badges(request):
    form = VolunteerBadgeForm(
        request.POST or None,
        prefix="pasje",
        initial={"user": request.GET.get("voor")} if request.GET.get("voor") else None,
    )
    if request.method == "POST" and form.is_valid():
        require_recent_passkey(request)
        badge = form.save(commit=False)
        badge.created_by = request.user
        badge.save()
        record_event(
            "badge.created",
            target=badge,
            details={"label": badge.label, "user": badge.user.get_full_name()},
        )
        messages.success(
            request,
            f"Pasje ‘{badge.label}’ is uitgegeven aan {badge.user.get_full_name()}. "
            "Beschrijf de kaart met de instelapp.",
        )
        return redirect("admin_badges")
    badges = (
        VolunteerBadge.objects.filter(deleted_at__isnull=True)
        .select_related("user")
        .order_by("label")
    )
    return render(
        request,
        "uren/admin_badges.html",
        {
            "form": form,
            "badges": badges,
        },
    )


@require_POST
@admin_required
def badge_revoke(request, badge_id):
    require_recent_passkey(request)
    badge = get_object_or_404(
        VolunteerBadge, pk=badge_id, deleted_at__isnull=True
    )
    form = BadgeRevokeForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Vul een reden in om het pasje in te trekken.")
        return redirect("admin_badges")
    if badge.revoked_at:
        messages.info(request, "Dit pasje was al ingetrokken.")
        return redirect("admin_badges")
    badge.revoked_at = timezone.now()
    badge.revoked_reason = form.cleaned_data["reason"]
    badge.active = False
    badge.save(update_fields=("revoked_at", "revoked_reason", "active", "updated_at"))
    TagProvisioningToken.objects.filter(badge=badge).update(expires_at=timezone.now())
    record_event(
        "badge.revoked",
        target=badge,
        details={"label": badge.label, "reason": badge.revoked_reason},
    )
    messages.success(
        request,
        f"Pasje ‘{badge.label}’ is ingetrokken. Een tap wordt vanaf nu geweigerd "
        "en vastgelegd.",
    )
    return redirect("admin_badges")


@require_POST
@admin_required
def badge_delete(request, badge_id):
    require_recent_passkey(request)
    badge = get_object_or_404(
        VolunteerBadge, pk=badge_id, deleted_at__isnull=True
    )
    # Zacht verwijderen: de registraties die met dit pasje zijn geklokt wijzen
    # ernaar terug, en een harde verwijdering zou die geschiedenis breken.
    badge.deleted_at = timezone.now()
    badge.active = False
    badge.uid = None
    badge.encrypted_key = b""
    badge.save(
        update_fields=(
            "deleted_at",
            "active",
            "uid",
            "encrypted_key",
            "updated_at",
        )
    )
    record_event("badge.deleted", target=badge, details={"label": badge.label})
    messages.success(request, f"Pasje ‘{badge.label}’ is verwijderd.")
    return redirect("admin_badges")


@require_POST
@admin_required
def badge_provision_link(request, badge_id):
    """Een instelsessie van vijf minuten voor de beheerapp.

    Zelfde vorm, zelfde URL en zelfde antwoord als bij een sticker: de app
    hoeft niet te weten dat dit een pasje is.
    """
    require_recent_passkey(request)
    badge = get_object_or_404(
        VolunteerBadge, pk=badge_id, deleted_at__isnull=True
    )
    TagProvisioningToken.objects.filter(
        badge=badge,
        expires_at__gt=timezone.now(),
    ).update(expires_at=timezone.now())
    raw = secrets.token_urlsafe(32)
    TagProvisioningToken.objects.create(
        token_hash=hash_token(raw),
        badge=badge,
        created_by=request.user,
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    deep_link, link_type = _provisioning_deep_link(request, raw)
    record_event(
        "badge.provisioning_started",
        target=badge,
        details={"label": badge.label, "link_type": link_type},
    )
    return JsonResponse({"deep_link": deep_link, "link_type": link_type})


@require_GET
def badge_tap(request):
    """Landingspagina wanneer iemand een pasje tegen een telefoon houdt.

    Een pasje wordt door een leesstation uitgelezen, niet door een browser.
    Deze pagina zegt daarom niets over de geldigheid, de eigenaar of de
    tellerstand: zij mag geen orakel worden waarmee een gevonden kaart valt
    thuis te brengen.
    """
    return render(request, "uren/badge_tap.html", status=200)


def _provisioning_lookup(token):
    """De openstaande instelsessie voor dit token, sticker of pasje."""
    return (
        # ``of=("self",)``: het filter raakt twee nullable relaties, dus
        # PostgreSQL maakt er een outer join van — en de nullable kant daarvan
        # valt niet te vergrendelen. Alleen de tokenrij hoeft op slot.
        TagProvisioningToken.objects.select_for_update(of=("self",))
        .select_related("tag", "badge")
        .filter(
            Q(tag__isnull=False, tag__deleted_at__isnull=True)
            | Q(badge__isnull=False, badge__deleted_at__isnull=True),
            token_hash=hash_token(token),
            created_by__is_admin=True,
            created_by__is_active=True,
            created_by__status=User.Status.ACTIVE,
        )
    )


def _chip_kind(target):
    return "badge" if isinstance(target, VolunteerBadge) else "nfc"


def _chip_uid_taken(target, uid):
    """Een fysieke chip kan maar één ding zijn: een klokpunt óf een pasje."""
    tags = NFCTag.objects.filter(uid=uid)
    badges = VolunteerBadge.objects.filter(uid=uid, deleted_at__isnull=True)
    if isinstance(target, VolunteerBadge):
        badges = badges.exclude(pk=target.pk)
    else:
        tags = tags.exclude(pk=target.pk)
    return tags.exists() or badges.exists()


def _provisioning_deep_link(request, raw):
    """De link die de beheerapp opent, voor een sticker én voor een pasje.

    De app krijgt alleen een token en een adres; wat er aan de andere kant van
    dat token hangt, hoeft hij niet te weten. Daardoor werkt dezelfde APK voor
    allebei.
    """
    if settings.ANDROID_APP_LINK_ENABLED and settings.ANDROID_APP_FINGERPRINTS:
        # Geverifieerde App Link: Android levert hem uitsluitend af bij de app
        # waarvan de handtekening in assetlinks.json staat. De app leidt het
        # serveradres af uit de geverifieerde origin van de link zelf. Zet deze
        # schakelaar pas om wanneer elk beheertoestel de nieuwe app heeft.
        return (
            crew_absolute_uri(
        request,
                reverse("tag_provision_applink", args=[raw])
            ),
            "app_link",
        )
    api_url = crew_absolute_uri(request, reverse("tag_provision_api"))
    return (
        f"feestbouwers://provision?token={raw}&api={quote(api_url, safe='')}",
        "custom_scheme",
    )


@require_POST
@admin_required
@never_cache
def tag_provision_link(request, tag_id):
    require_recent_passkey(request)
    tag = get_object_or_404(NFCTag, pk=tag_id, deleted_at__isnull=True)
    TagProvisioningToken.objects.filter(
        tag=tag,
        expires_at__gt=timezone.now(),
    ).update(expires_at=timezone.now())
    raw = secrets.token_urlsafe(32)
    TagProvisioningToken.objects.create(
        token_hash=hash_token(raw),
        tag=tag,
        created_by=request.user,
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    deep_link, link_type = _provisioning_deep_link(request, raw)
    record_event(
        "nfc.provisioning_started",
        target=tag,
        details={"link_type": link_type},
    )
    return JsonResponse(
        {"deep_link": deep_link, "expires_in": 300, "link_type": link_type}
    )


@csrf_exempt
@require_POST
@never_cache
def tag_provision_api(request):
    limited = enforce(request, PASSKEY_API, f"nfc-ip:{ip_identity(request)}")
    if limited:
        return limited
    try:
        data = json.loads(request.body)
        raw_token = data["token"]
        if not isinstance(raw_token, str):
            raise ValueError
        uid = str(data["uid"]).upper()
        if len(uid) != 14:
            raise ValueError
        bytes.fromhex(uid)
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": "Ongeldige aanvraag."}, status=400)
    with transaction.atomic():
        provisioning = _provisioning_lookup(raw_token).filter(
            expires_at__gt=timezone.now(),
        ).first()
        if not provisioning:
            return JsonResponse({"error": "Token ongeldig of verlopen."}, status=403)
        tag = provisioning.target
        kind = _chip_kind(tag)
        chip = "pasje" if kind == "badge" else "sticker"
        if _chip_uid_taken(tag, uid):
            return JsonResponse(
                {"error": f"Deze fysieke {chip} hoort al bij iets anders."},
                status=409,
            )
        if tag.uid and tag.uid != uid:
            return JsonResponse(
                {"error": f"Deze fysieke {chip} hoort niet bij dit beheerrecord."},
                status=409,
            )
        from .provisioning import transition_for
        try:
            transition = transition_for(provisioning, tag, uid)
        except ValidationError as exc:
            return JsonResponse({"error": exc.messages[0]}, status=409)
        if provisioning.used_at:
            if provisioning.claimed_uid != uid or not provisioning.encrypted_new_key:
                return JsonResponse(
                    {"error": "Deze instelsessie is al voor een andere sticker gebruikt."},
                    status=409,
                )
            try:
                tag_key = decrypt_tag_key(
                    provisioning.encrypted_new_key,
                    uid=provisioning.claimed_uid,
                )
            except (InvalidTag, ValueError):
                return JsonResponse(
                    {"error": "De tijdelijke tagsleutel kan niet worden gelezen."},
                    status=409,
                )
        else:
            tag_key = decrypt_tag_key(transition.encrypted_new_key, uid=uid)
            provisioning.claimed_uid = uid
            provisioning.encrypted_new_key = transition.encrypted_new_key
            provisioning.used_at = timezone.now()
            provisioning.save(
                update_fields=("claimed_uid", "encrypted_new_key", "used_at")
            )
            tag.active = False
            tag.save(update_fields=("active", "updated_at"))
            record_event(
                f"{kind}.provisioning_claimed",
                actor=provisioning.created_by,
                target=tag,
                details={"uid": uid},
            )
        try:
            current_key = decrypt_tag_key(transition.encrypted_old_key, uid=uid)
        except (InvalidTag, ValueError):
            return JsonResponse(
                {
                    "error": (
                        "De huidige tagsleutel kan niet worden gelezen. "
                        "Controleer NFC_MASTER_KEY."
                    )
                },
                status=409,
            )
    return JsonResponse(
        {
            "tag_id": str(tag.pk),
            "key": base64.b64encode(tag_key).decode(),
            "current_key": base64.b64encode(current_key).decode(),
            "key_version": transition.key_version,
            "factory_keys": transition.factory_keys,
            "completed": bool(transition.completed_at),
            "sdm_url": crew_absolute_uri(
        request,
                reverse("badge_tap" if kind == "badge" else "nfc_tap")
            )
            + "?uid=00000000000000&ctr=000000&cmac=0000000000000000",
            "validation_url": crew_absolute_uri(request, reverse("tag_validate_api")),
            "lock_ndef": True,
        }
    )


@csrf_exempt
@require_POST
@never_cache
def tag_validate_api(request):
    limited = enforce(request, PASSKEY_API, f"nfc-ip:{ip_identity(request)}")
    if limited:
        return limited
    try:
        data = json.loads(request.body)
        token = data["token"]
        if not isinstance(token, str):
            raise ValueError
        uid = str(data["uid"]).upper()
        if len(uid) != 14:
            raise ValueError
        bytes.fromhex(uid)
        counter = int(data["counter"])
        if not 0 <= counter <= 0xFFFFFF:
            raise ValueError
        supplied = bytes.fromhex(data["cmac"])
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False, "error": "Ongeldige proeftap."}, status=400)
    with transaction.atomic():
        provisioning = _provisioning_lookup(token).filter(
            used_at__isnull=False,
            expires_at__gt=timezone.now(),
            claimed_uid=uid,
        ).first()
        if not provisioning:
            return JsonResponse({"ok": False, "error": "Validatietoken ongeldig of verlopen."}, status=403)
        tag = provisioning.target
        if not provisioning.encrypted_new_key:
            return JsonResponse(
                {"ok": False, "error": "De nieuwe tagsleutel ontbreekt."},
                status=409,
            )
        try:
            pending_key = decrypt_tag_key(
                provisioning.encrypted_new_key,
                uid=provisioning.claimed_uid,
            )
        except (InvalidTag, ValueError):
            return JsonResponse(
                {"ok": False, "error": "De tijdelijke tagsleutel kan niet worden gelezen."},
                status=409,
            )
        expected = ntag_sdm_mac(
            pending_key,
            uid,
            counter,
        )
        transition = provisioning.transition
        if transition and transition.completed_at:
            if secrets.compare_digest(expected, supplied) and counter == transition.validated_counter:
                return JsonResponse({"ok": True, "tag_id": str(tag.pk)})
            return JsonResponse({"ok": False, "error": "Deze instelling is al afgerond."}, status=409)
        if not secrets.compare_digest(expected, supplied) or counter <= 0:
            return JsonResponse({"ok": False, "error": "SUN/SDM-validatie mislukt."}, status=403)
        tag.uid = uid
        tag.encrypted_key = provisioning.encrypted_new_key
        tag.key_version = transition.key_version if transition else (tag.key_version + 1) % 256
        tag.key_generation = transition.key_generation if transition else tag.key_generation + 1
        tag.last_counter = counter
        tag.configured_at = timezone.now()
        tag.active = True
        tag.revoked_at = None
        velden = [
            "uid",
            "encrypted_key",
            "key_version",
            "key_generation",
            "last_counter",
            "configured_at",
            "active",
            "revoked_at",
            "updated_at",
        ]
        if isinstance(tag, VolunteerBadge):
            # Een pasje dat opnieuw wordt beschreven is weer in omloop; de reden
            # van intrekken hoort dan niet als losse tekst achter te blijven.
            tag.revoked_reason = ""
            velden.append("revoked_reason")
        tag.save(update_fields=tuple(velden))
        if transition:
            transition.completed_at = timezone.now()
            transition.validated_counter = counter
            transition.save(update_fields=("completed_at", "validated_counter"))
        record_event(
            f"{_chip_kind(tag)}.test_tap_validated",
            actor=provisioning.created_by,
            target=tag,
            details={"counter": counter},
        )
    return JsonResponse({"ok": True, "tag_id": str(tag.pk)})


@admin_required
def android_apk(request):
    require_recent_passkey(request)
    if not settings.ANDROID_APK_PATH:
        raise Http404("Er is nog geen gesigneerde APK gepubliceerd.")
    try:
        apk_file = open(settings.ANDROID_APK_PATH, "rb")
    except (FileNotFoundError, PermissionError) as exc:
        raise Http404 from exc
    record_event("android.apk_downloaded")
    return FileResponse(
        apk_file,
        as_attachment=True,
        filename="feestbouwers-nfc.apk",
        content_type="application/vnd.android.package-archive",
    )


@require_POST
@admin_required
def practice_toggle(request):
    """Start or end practice mode. Ending deletes all practice registrations."""
    from .practice import PracticeError, end_practice, start_practice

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
def roster_import(request):
    """Import shifts from a CSV file: upload, check every row, then save all."""
    import base64

    from .roster import import_roster, parse_roster_csv

    parsed = None
    payload = ""
    if request.method == "POST":
        if request.POST.get("action") == "import":
            payload = request.POST.get("payload", "")
            try:
                data = base64.b64decode(payload.encode(), validate=True)
            except ValueError:
                messages.error(request, "Het bestand is onderweg beschadigd. Upload het opnieuw.")
                return redirect("roster_import")
            parsed = parse_roster_csv(data)
            if parsed.valid:
                require_recent_passkey(request)
                created = import_roster(parsed, actor=request.user)
                messages.success(
                    request,
                    f"{len(created)} dienst{'en' if len(created) != 1 else ''} ingepland.",
                )
                return redirect("admin_shifts")
            messages.error(request, "Het rooster is intussen veranderd; bekijk de fouten hieronder.")
        else:
            upload = request.FILES.get("file")
            if not upload:
                messages.error(request, "Kies een CSV-bestand.")
                return redirect("roster_import")
            data = upload.read()
            parsed = parse_roster_csv(data)
            payload = base64.b64encode(data).decode()
    return render(
        request,
        "uren/roster_import.html",
        {"parsed": parsed, "payload": payload},
    )


@admin_required
def roster_example(request):
    from .roster import EXAMPLE_CSV

    response = HttpResponse(EXAMPLE_CSV.encode("utf-8-sig"), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="rooster-voorbeeld.csv"'
    return response


@require_POST
@admin_required
def roster_copy(request):
    """Copy selected shifts, or all shifts of one day, to one or more days."""
    from .roster import copy_shifts, parse_day_list, parse_days, shifts_on

    back = request.POST.get("next") or reverse("admin_shifts")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        back = reverse("admin_shifts")
    try:
        # Meerdere datumvelden met dezelfde naam; een oude lijst met komma's
        # in één veld werkt ook nog.
        target_days = parse_day_list(request.POST.getlist("target_days"))
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(back)
    if not target_days:
        messages.error(request, "Kies minstens één dag om naartoe te kopiëren.")
        return redirect(back)
    shift_ids = [value for value in request.POST.getlist("shift") if value.isdecimal()]
    if shift_ids:
        shifts = list(
            Shift.objects.filter(pk__in=shift_ids, cancelled_at__isnull=True).select_related(
                "volunteer", "location"
            )
        )
    else:
        try:
            (source_day,) = parse_days(request.POST.get("source_day", ""))
        except ValueError:
            messages.error(request, "Kies de dag die je wilt kopiëren.")
            return redirect(back)
        shifts = list(shifts_on(source_day))
    if not shifts:
        messages.error(request, "Er zijn geen diensten om te kopiëren.")
        return redirect(back)
    require_recent_passkey(request)
    result = copy_shifts(shifts, target_days, actor=request.user)
    _report_copy(request, result)
    return redirect(back)


@admin_required
def roster_print(request):
    """Printable overview: one page per volunteer with their own shifts.

    Meant for people who clock with a badge and have no phone to look up their
    roster. Uses the same filters as the roster page.
    """
    filter_form = ShiftFilterForm(request.GET or None, auto_id="filter_%s")
    filters = filter_form.cleaned_data if filter_form.is_valid() else {}
    shifts = _shift_queryset(filters).filter(cancelled_at__isnull=True).order_by(
        "volunteer__full_name", "starts_at"
    )
    if request.GET.get("alleen_pasje") == "1":
        shifts = shifts.filter(volunteer__badge_only=True)
    people = []
    for shift in shifts:
        if not people or people[-1]["volunteer"].pk != shift.volunteer_id:
            people.append({"volunteer": shift.volunteer, "shifts": []})
        people[-1]["shifts"].append(shift)
    return render(request, "uren/roster_print.html", {"people": people})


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


def _brand_image_response(request, data, version):
    etag = f'"brand-{version}-{len(data)}"'
    if request.headers.get("If-None-Match") == etag:
        return HttpResponse(status=304)
    response = HttpResponse(data, content_type="image/png")
    response["ETag"] = etag
    # The URL carries ?v=<version>; a new upload gets a new URL.
    response["Cache-Control"] = "public, max-age=31536000, immutable" if request.GET.get("v") else "public, max-age=300"
    return response


def _brand_row():
    return PlatformSettings.objects.filter(pk=1).only(
        "logo", "app_icon", "icon_background", "branding_updated_at"
    ).first()


def brand_logo(request):
    platform = _brand_row()
    if not platform or not platform.logo:
        return redirect(static("uren/icon.svg"))
    return _brand_image_response(request, bytes(platform.logo), platform.branding_version)


def brand_icon(request, size):
    from .branding import ICON_SIZES, render_icon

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


def _safe_next(request):
    """A local ``next`` from the form, or ``None``."""
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return None


WELCOME_STEPS = ("app", "passkey", "rekening")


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


def _preparation_checklist():
    """What still needs doing before an event, as a list of steps.

    Each step says whether it is done and links to the page where it is done.
    The first open step is highlighted; nothing is enforced.
    """
    now = timezone.now()
    volunteers = User.objects.filter(is_volunteer=True, status=User.Status.ACTIVE).count()
    waiting = User.objects.filter(status=User.Status.PENDING).count()
    admins = User.objects.filter(is_admin=True, status=User.Status.ACTIVE).count()
    places = Location.objects.filter(active=True).count()
    kiosks = Kiosk.objects.filter(
        active=True, revoked_at__isnull=True, deleted_at__isnull=True
    ).exclude(credential_hash="").count()
    shifts = Shift.objects.filter(cancelled_at__isnull=True, ends_at__gte=now).count()
    badge_people = User.objects.filter(badge_only=True, status=User.Status.ACTIVE)
    without_badge = badge_people.exclude(
        badges__active=True, badges__configured_at__isnull=False, badges__revoked_at__isnull=True
    ).distinct().count()
    platform = PlatformSettings.current()
    payable = CreditType.objects.filter(active=True, payable=True).exists()
    credits_on = CreditsPage.objects.filter(pk=1, enabled=True).exists()
    steps = [
        {
            "title": "Crew uitnodigen",
            "detail": f"{volunteers} vrijwilliger{'s' if volunteers != 1 else ''} actief"
            + (f", {waiting} wacht{'en' if waiting != 1 else ''} op activatie" if waiting else ""),
            "done": volunteers > 0 and not waiting,
            "url": reverse("admin_accounts"),
        },
        {
            "title": "Tweede beheerder",
            "detail": f"{admins} beheerder{'s' if admins != 1 else ''}. Met twee kom je nooit buitengesloten te staan.",
            "done": admins >= 2,
            "url": reverse("admin_accounts"),
        },
        {
            "title": "Werkplekken",
            "detail": f"{places} werkplek{'ken' if places != 1 else ''}",
            "done": places > 0,
            "url": reverse("admin_devices"),
        },
        {
            "title": "Kiosk bij de ingang koppelen",
            "detail": f"{kiosks} gekoppeld" if kiosks else "Open de koppellink één keer op de tablet",
            "done": kiosks > 0,
            "url": reverse("admin_devices"),
        },
        {
            "title": "Rooster vullen",
            "detail": f"{shifts} dienst{'en' if shifts != 1 else ''} gepland · importeren uit Excel kan",
            "done": shifts > 0,
            "url": reverse("admin_shifts"),
        },
        {
            "title": "Pasjes",
            "detail": (
                f"{without_badge} pasjeshouder{'s' if without_badge != 1 else ''} zonder werkend pasje"
                if without_badge
                else "Iedereen die alleen met een pasje werkt, heeft er een"
            ),
            "done": not without_badge,
            "url": reverse("admin_badges"),
        },
        {
            "title": "Tegoeden",
            "detail": "Pagina staat aan" if credits_on else "Nog niet ingesteld (optioneel)",
            "done": credits_on,
            "url": reverse("credits_edit"),
        },
    ]
    if payable:
        steps.append(
            {
                "title": "Rekening van de vereniging",
                "detail": "Ingevuld" if platform.payout_ready else "Nodig om tegoeden in geld over te maken",
                "done": platform.payout_ready,
                "url": reverse("platform_settings_edit"),
            }
        )
    for step in steps:
        if not step["done"]:
            step["next"] = True
            break
    return steps


def _closing_steps(pending_count):
    return [
        {
            "title": "Uren beoordelen",
            "detail": "Alles is beoordeeld" if not pending_count else f"Nog {pending_count} te beoordelen",
            "done": not pending_count,
            "url": f"{reverse('admin_dashboard')}?deel=beoordelen",
        },
        {
            "title": "Tegoeden controleren",
            "detail": "Saldo per persoon, correcties en uitreiken",
            "done": False,
            "url": reverse("credit_balances"),
        },
        {
            "title": "Uitbetalen",
            "detail": "Bankbestand (SEPA) maken voor de overboekingen",
            "done": False,
            "url": reverse("credit_payouts"),
        },
        {
            "title": "Bewaren en afsluiten",
            "detail": "Export downloaden, daarna de urentellers op nul bij Mensen & toegang",
            "done": False,
            "url": f"{reverse('admin_dashboard')}?deel=downloaden",
        },
    ]



def _poster_link(request):
    """The link on the poster: a same-site URL the admin pasted, or the home page."""
    raw = (request.GET.get("link") or "").strip()
    home = crew_absolute_uri(request, reverse("dashboard"))
    if not raw:
        return home
    parts = urlsplit(raw)
    allowed = settings.CREW_HOST or request.get_host()
    if parts.scheme in ("http", "https") and parts.netloc == allowed:
        return raw
    return None


@admin_required
def poster(request):
    """A4 poster for the entrance: first time crew? Scan here.

    Invitation links are only shown once when they are made, so the admin
    pastes one here; without a link the poster points to the home page.
    """
    link = _poster_link(request)
    if link is None:
        messages.error(request, "Gebruik een link van deze site, zoals een uitnodigingslink.")
        return redirect("poster")
    link_param = request.GET.get("link", "")
    back = reverse("poster") + (f"?link={quote(link_param, safe='')}" if link_param else "")
    platform, _ = PlatformSettings.objects.get_or_create(pk=1, defaults={"name": settings.PASSKEY_RP_NAME})
    action = request.POST.get("actie") if request.method == "POST" else ""
    form = PosterTextForm(request.POST if action == "tekst" else None, instance=platform)
    if action == "standaard":
        require_recent_passkey(request)
        for name, value in POSTER_DEFAULTS.items():
            setattr(platform, name, value)
        platform.updated_by = request.user
        platform.save(update_fields=[*POSTER_DEFAULTS, "updated_by", "updated_at"])
        record_event("platform.poster_updated", target=platform, details={"standaard": True})
        messages.success(request, "De poster heeft weer de standaardtekst.")
        return redirect(back)
    if action == "tekst" and form.is_valid():
        require_recent_passkey(request)
        platform = form.save(commit=False)
        platform.updated_by = request.user
        platform.save(update_fields=[*POSTER_DEFAULTS, "updated_by", "updated_at"])
        record_event("platform.poster_updated", target=platform, details={"kop": platform.poster_title})
        messages.success(request, "De tekst van de poster is opgeslagen.")
        return redirect(back)
    return render(
        request,
        "uren/poster.html",
        {"link": link, "link_param": link_param, "poster": platform, "poster_form": form},
    )


@admin_required
def poster_qr(request):
    link = _poster_link(request)
    if link is None:
        return HttpResponse(status=400)
    image = qrcode.make(link, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=1)
    output = io.BytesIO()
    image.save(output)
    return HttpResponse(output.getvalue(), content_type="image/svg+xml")


def _alert_other_admins(actor, title, body):
    """Tell every other active admin about a change to admin access.

    One admin can create admin identities, reset links and recoveries; with
    a second admin around, these messages make sure that never goes unseen.
    """
    from .push import notify

    for admin in User.objects.filter(is_admin=True, status=User.Status.ACTIVE).exclude(pk=actor.pk):
        notify(admin, kind=Notification.Kind.ADMIN_ACCESS, title=title, body=body[:300])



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
