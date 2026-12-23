"""Beheer van uren, pauzes, locaties, kiosks, pasjes, tags en apparaten."""

import io
import json
import os
import secrets
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

import qrcode
import qrcode.image.svg
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from ..audit import record_event
from ..credits_engine import (
    notify_new_awards,
)
from ..decorators import (
    admin_required,
)
from ..forms import (
    AdminEntryEditForm,
    BadgeRevokeForm,
    BreakSettingsForm,
    KioskForm,
    LocationEditForm,
    LocationForm,
    NFCTagForm,
    PosterTextForm,
    RejectionForm,
    VolunteerBadgeForm,
)
from ..models import (
    POSTER_DEFAULTS,
    Kiosk,
    Location,
    NFCTag,
    Notification,
    PlatformSettings,
    TagProvisioningToken,
    TimeEntry,
    TimeEntryRevision,
    User,
    VolunteerBadge,
)
from ..push import notify, wake
from ..security import (
    hash_token,
    require_recent_passkey,
)
from ..services import (
    admin_clock_out,
    other_active_admin_exists,
    self_approval_override,
    validate_manual_interval,
)
from ..timeutils import format_date, format_range, format_time
from .common import (
    _clean_pending_entries,
    _current_hours_entries,
    _poster_link,
    _provisioning_deep_link,
    _safe_next,
    crew_absolute_uri,
)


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


@admin_required
def admin_devices(request):
    apk_path = Path(settings.ANDROID_APK_PATH) if settings.ANDROID_APK_PATH else None
    return render(
        request,
        "uren/admin_devices.html",
        {
            "locations": Location.objects.filter(deleted_at__isnull=True).order_by("name"),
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
    location = get_object_or_404(Location, pk=location_id, deleted_at__isnull=True)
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
            "delete_location": location,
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
def location_delete(request, location_id):
    """Een werkplek weghalen. Is er nooit iets mee gedaan, dan verdwijnt hij
    echt; hangen er uren of oude klokpunten aan, dan verdwijnt hij uit elke
    lijst en blijven die uren staan."""
    require_recent_passkey(request)
    location = get_object_or_404(Location, pk=location_id, deleted_at__isnull=True)
    back_to = f"{reverse('admin_devices')}?tab=werkplekken"
    screens = Kiosk.objects.filter(location=location, deleted_at__isnull=True).count()
    stickers = NFCTag.objects.filter(location=location, deleted_at__isnull=True).count()
    if screens or stickers:
        parts = []
        if screens:
            parts.append(f"{screens} QR-scherm{'en' if screens != 1 else ''}")
        if stickers:
            parts.append(f"{stickers} NFC-sticker{'s' if stickers != 1 else ''}")
        tabs = " en ".join(
            tab for tab, count in (("QR-schermen", screens), ("NFC-stickers", stickers)) if count
        )
        messages.error(
            request,
            f"{location.name} kan nog niet weg: er hoort nog {' en '.join(parts)} bij. "
            f"Verwijder die eerst op het tabblad {tabs}, of zet ze daar op een andere werkplek.",
        )
        return redirect(back_to)
    name = location.name
    try:
        with transaction.atomic():
            record_event("location.deleted", target=location, details={"kept": False})
            location.delete()
    except ProtectedError:
        # De naam komt vrij voor een nieuwe werkplek; bij oude uren staat erbij
        # dat de plek is verwijderd.
        location.active = False
        location.deleted_at = timezone.now()
        location.name = f"{name[:100]} (verwijderd {location.pk})"
        location.save(update_fields=("active", "deleted_at", "name"))
        record_event("location.deleted", target=location, details={"kept": True})
        messages.success(request, f"De werkplek {name} is verwijderd. Geregistreerde uren blijven bewaard.")
        return redirect(back_to)
    messages.success(request, f"De werkplek {name} is verwijderd.")
    return redirect(back_to)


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
