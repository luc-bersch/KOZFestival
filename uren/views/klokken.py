"""Klokken, controle, eigen uren, bewijs, kiosk en NFC."""

import base64
import io
import json
import secrets

import qrcode
import qrcode.image.svg
from cryptography.exceptions import InvalidTag
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from ..audit import record_event
from ..decorators import (
    controller_required,
    volunteer_required,
)
from ..exports import export_queryset
from ..forms import (
    ManualEntryForm,
    ObservationForm,
    RoundStartForm,
)
from ..home import home_url
from ..models import (
    ActionIdempotency,
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    AttendanceRoundParticipant,
    ClockMode,
    Kiosk,
    Location,
    TimeEntry,
    User,
    VolunteerBadge,
)
from ..rate_limits import (
    BADGE_TAP,
    EXPORT,
    KIOSK_REFRESH,
    PASSKEY_API,
    enforce,
    ip_identity,
    user_identity,
)
from ..security import (
    decrypt_tag_key,
    hash_token,
    issue_qr_payload,
    kiosk_credential_matches,
    ntag_sdm_mac,
    parse_sdm_counter,
    passkey_required,
    recent_passkey,
    require_recent_passkey,
    verify_qr_payload,
)
from ..services import (
    QRAlreadyUsed,
    badge_clock_location,
    bind_badge_tap,
    bind_nfc_tap,
    bind_qr_scan,
    clock_manually,
    clock_with_proof,
    qr_clock_in_location,
    record_observation,
    submit_manual_entry,
)
from .common import (
    _badge_location_options,
    _bearer,
    _chip_kind,
    _chip_uid_taken,
    _deliver_export,
    _enforce_scan_limits,
    _finish_badge_clock,
    _has_open_entry,
    _is_uuid,
    _provisioning_lookup,
    _round_remaining_entries,
    _safe_next,
    _start_page_name,
    _valid_badge_kiosk,
    _volunteer_page,
    crew_absolute_uri,
)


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
def tag_provision_applink(request, token):
    """Landingspagina voor de geverifieerde App Link.

    Android stuurt deze URL rechtstreeks naar de beheerapp. Een browser komt
    hier alleen wanneer de app ontbreekt of de verificatie nog niet rond is.
    De pagina zegt bewust niets over de geldigheid van het token, zodat zij
    geen orakel wordt.
    """
    return render(request, "uren/nfc_provision_applink.html")


@require_GET
def badge_tap(request):
    """Landingspagina wanneer iemand een pasje tegen een telefoon houdt.

    Een pasje wordt door een leesstation uitgelezen, niet door een browser.
    Deze pagina zegt daarom niets over de geldigheid, de eigenaar of de
    tellerstand: zij mag geen orakel worden waarmee een gevonden kaart valt
    thuis te brengen.
    """
    return render(request, "uren/badge_tap.html", status=200)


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
        from ..provisioning import transition_for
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
