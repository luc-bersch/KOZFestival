"""Gedeelde hulpfuncties en constanten van de urenschermen (C8: uit views.py)."""

import hashlib
import json
import logging
import re
import secrets
import uuid
from datetime import datetime, time, timedelta
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.sessions.models import Session
from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import (
    Count,
    F,
    OuterRef,
    Q,
    Subquery,
    Sum,
)
from django.db.models.functions import Coalesce
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import SimpleLazyObject
from django.utils.http import url_has_allowed_host_and_scheme

from ..audit import record_event
from ..credits_engine import (
    dashboard_special_days,
    freeze_for,
    summarise,
)
from ..exports import ExportSpaceError
from ..forms import (
    ExportFilterForm,
    PasskeyUserPolicyForm,
)
from ..middleware import payout_account_missing
from ..models import (
    AttendanceObservation,
    AttendanceRound,
    AuditEvent,
    BuildDay,
    CreditEntry,
    CreditsPage,
    CreditType,
    Kiosk,
    Location,
    NFCTag,
    Notification,
    PasskeyRecovery,
    PlatformSettings,
    Shift,
    SpecialDay,
    TagProvisioningToken,
    TimeEntry,
    TimeEntryRevision,
    User,
    VolunteerBadge,
)
from ..planning import volunteer_planning_context
from ..rate_limits import (
    PROOF_SCAN,
    PROOF_SCAN_ACCOUNT,
    enforce,
    ip_identity,
)
from ..risk import detect_signals
from ..security import (
    hash_token,
    kiosk_credential_matches,
    passkey_required,
)
from ..services import (
    clock_with_badge,
    other_active_admin_exists,
)
from ..timeutils import format_datetime, format_range, format_time


def crew_absolute_uri(request, location):
    """Een volledige link die buiten de app wordt gebruikt: in een uitnodiging,
    een wachtwoordlink, een kiosk, een poster of een NFC-sticker. Die horen
    altijd bij het crew-adres, ook als de beheerder ze op Backstage maakt; daar
    wordt ingelogd en geklokt, en een sticker kun je niet meer veranderen."""
    if getattr(request, "on_backstage", False) and settings.CREW_HOST:
        return f"https://{settings.CREW_HOST}{location}"
    return request.build_absolute_uri(location)


logger = logging.getLogger(__name__)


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


# Hoeveel accounts het saldo-overzicht hoogstens doorrekent. Per account is dat
# een berekening over zijn uren; zonder grens zou één klik het hele bestand
# doorrekenen.
BALANCE_LIST_LIMIT = 50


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


def _practice_summary():
    from ..practice import practice_summary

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
    from ..seasons import current_season, reward_progress, season_totals, seasons_for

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
    # De beschikbaarheid: hoeveel van de komende bouwdagen de vrijwilliger
    # heeft ingevuld. Niet in het live-fragment dat elke paar seconden wordt
    # opgehaald.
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


# Hoeveel rijen het beoordeelpaneel hoogstens toont. De lijst
# wordt afgekapt om de pagina hanteerbaar te houden; dat de lijst is afgekapt
# hoort er dan wel bij te staan.
PENDING_PANEL_LIMIT = 50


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


def _render_admin_dashboard(request, requested_panel, phase, *, export_form=None, status=200):
    from ..overview import admin_overview, mark_seen, open_not_found_entries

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


def _account_modules(account):
    from festival.access import modules_of

    return modules_of(account)


def _invitation_expiry_context():
    """Standaard en grenzen voor de einddatum van een uitnodigingslink.

    Als datum (``JJJJ-MM-DD``) voor een ``<input type="date">``: ``value``,
    ``min`` en ``max``.
    """
    from ..seasons import (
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


def _close_season_for_everyone(request, *, back, season_name="", next_season_name=None):
    """Sluit het seizoen voor alle accounts af: elke urenteller op nul.

    Eén implementatie voor de knop onder Mensen & toegang en de begeleide stap
    "Seizoen afsluiten". Weigert zolang er iemand ingeklokt is of er uren op
    beoordeling wachten; bevriest eerst ieders tegoed (zie DESIGN.md) en legt
    het afgesloten seizoen per account vast, zodat het alleen-lezen zichtbaar
    blijft.
    """
    from ..seasons import current_season_name, record_closed_season, season_start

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
    from ..credits_engine import build_context, summarise
    from ..payouts import accounts_with_credits
    from ..seasons import platform_season_totals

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


def _bearer(request):
    value = request.headers.get("Authorization", "")
    return value[7:] if value.startswith("Bearer ") else ""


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


def _safe_next(request):
    """A local ``next`` from the form, or ``None``."""
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return None


WELCOME_STEPS = ("app", "passkey", "rekening")


def _preparation_checklist():
    """What still needs doing before an event, as a list of steps.

    Each step says whether it is done and links to the page where it is done.
    The first open step is highlighted; nothing is enforced.
    """
    volunteers = User.objects.filter(is_volunteer=True, status=User.Status.ACTIVE).count()
    waiting = User.objects.filter(status=User.Status.PENDING).count()
    admins = User.objects.filter(is_admin=True, status=User.Status.ACTIVE).count()
    places = Location.objects.filter(active=True).count()
    kiosks = Kiosk.objects.filter(
        active=True, revoked_at__isnull=True, deleted_at__isnull=True
    ).exclude(credential_hash="").count()
    build_days = BuildDay.objects.filter(date__gte=timezone.localdate()).count()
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
            "title": "Bouwdagen klaarzetten",
            "detail": f"{build_days} komende bouwdag{'en' if build_days != 1 else ''}",
            "done": build_days > 0,
            "url": reverse("admin_build_days"),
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


def _alert_other_admins(actor, title, body):
    """Tell every other active admin about a change to admin access.

    One admin can create admin identities, reset links and recoveries; with
    a second admin around, these messages make sure that never goes unseen.
    """
    from ..push import notify

    for admin in User.objects.filter(is_admin=True, status=User.Status.ACTIVE).exclude(pk=actor.pk):
        notify(admin, kind=Notification.Kind.ADMIN_ACCESS, title=title, body=body[:300])
