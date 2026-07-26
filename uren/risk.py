"""Risicosignalering op gegevens die al worden vastgelegd.

Bewust read-only: een signaal past nooit zelf een registratie aan. Dat zou
goedgekeurde uren stilzwijgend heropenen en de auditketen laten groeien met
gebeurtenissen die geen mens heeft veroorzaakt. De beheerder ziet het signaal
en handelt via de bestaande beoordelingsflow.

Het belangrijkste signaal is ``doorgestuurde QR``. De documentatie noemt het
doorsturen van een kioskcode als geaccepteerd organisatorisch restrisico, maar
de gegevens om het te zien liggen er al: ``AttendanceProof`` bewaart kiosk,
tijdvenster en gebruiker, en de unieke sleutel is (kiosk, gebruiker, venster).
Eén persoon kan een venster dus niet hergebruiken, maar meerdere personen op
hetzelfde venster is precies de handtekening van een doorgestuurde code.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Q
from django.utils import timezone

from .models import AttendanceProof, Shift, TimeEntry


@dataclass
class Signal:
    kind: str
    severity: str  # "hoog" of "aandacht"
    title: str
    detail: str
    when: object = None
    people: list = field(default_factory=list)

    @property
    def is_high(self):
        return self.severity == "hoog"


def _window_start(days):
    return timezone.now() - timedelta(days=days)


def shared_qr_window_signals(since):
    """Meerdere accounts die aan hetzelfde kiosktijdvenster hangen.

    Een QR-code leeft twintig seconden. Dat twee mensen binnen dat venster
    langslopen kan; een groepje is een aanwijzing dat de code is doorgestuurd.
    """
    threshold = settings.RISK_SHARED_QR_ACCOUNTS
    groups = (
        AttendanceProof.objects.filter(
            source=AttendanceProof.Source.QR,
            created_at__gte=since,
            user__isnull=False,
        )
        .values("kiosk", "window", "kiosk__name")
        .annotate(accounts=Count("user", distinct=True))
        .filter(accounts__gte=threshold)
        .order_by("-accounts", "-window")
    )
    signals = []
    for group in groups[:50]:
        proofs = (
            AttendanceProof.objects.filter(
                source=AttendanceProof.Source.QR,
                kiosk=group["kiosk"],
                window=group["window"],
                user__isnull=False,
            )
            .select_related("user")
            .order_by("created_at")
        )
        names = [proof.user.get_full_name() for proof in proofs]
        first = proofs.first()
        signals.append(
            Signal(
                kind="doorgestuurde_qr",
                severity="hoog",
                title=f"{group['accounts']} accounts op één QR-venster",
                detail=(
                    f"Bij {group['kiosk__name']} hebben {group['accounts']} verschillende "
                    "accounts dezelfde code van twintig seconden gebruikt. Dat kan wijzen "
                    "op een doorgestuurde of gefotografeerde kioskcode."
                ),
                when=first.created_at if first else None,
                people=names,
            )
        )
    return signals


def excessive_daily_hours_signals(since):
    """Meer uren op één kalenderdag dan menselijkerwijs plausibel is."""
    limit = settings.RISK_MAX_DAILY_HOURS
    per_person_day = defaultdict(int)
    names = {}
    entries = (
        TimeEntry.objects.filter(ended_at__isnull=False, started_at__gte=since)
        .exclude(status=TimeEntry.Status.REJECTED)
        .select_related("volunteer")
    )
    for entry in entries:
        day = timezone.localtime(entry.started_at).date()
        per_person_day[(entry.volunteer_id, day)] += entry.stored_duration_minutes
        names[entry.volunteer_id] = entry.volunteer.get_full_name()

    signals = []
    for (volunteer_id, day), minutes in sorted(
        per_person_day.items(), key=lambda item: -item[1]
    ):
        if minutes <= limit * 60:
            continue
        signals.append(
            Signal(
                kind="dagtotaal",
                severity="hoog",
                title=f"{minutes // 60} uur op één dag",
                detail=(
                    f"{names[volunteer_id]} staat op {day:%d-%m-%Y} voor "
                    f"{minutes // 60} uur en {minutes % 60} minuten geregistreerd. "
                    f"De grens staat op {limit} uur."
                ),
                people=[names[volunteer_id]],
            )
        )
    return signals


def repeated_identical_duration_signals(since):
    """Steeds exact dezelfde duur bij zelf ingevoerde uren.

    Echte diensten variëren; een reeks identieke duren wijst op invullen op
    gevoel of op een patroon dat de moeite van het bekijken waard is.
    """
    threshold = settings.RISK_IDENTICAL_DURATION_COUNT
    entries = (
        TimeEntry.objects.filter(
            source=TimeEntry.Source.MANUAL,
            ended_at__isnull=False,
            started_at__gte=since,
        )
        .exclude(status=TimeEntry.Status.REJECTED)
        .select_related("volunteer")
    )
    per_person = defaultdict(Counter)
    names = {}
    for entry in entries:
        per_person[entry.volunteer_id][entry.stored_duration_minutes] += 1
        names[entry.volunteer_id] = entry.volunteer.get_full_name()

    signals = []
    for volunteer_id, counter in per_person.items():
        for minutes, count in counter.most_common(1):
            if count < threshold or not minutes:
                continue
            signals.append(
                Signal(
                    kind="identieke_duur",
                    severity="aandacht",
                    title=f"{count}× exact {minutes} minuten",
                    detail=(
                        f"{names[volunteer_id]} voerde {count} keer een registratie "
                        f"van precies {minutes} minuten in. Zelf ingevoerde uren die "
                        "steeds identiek zijn, zijn het bekijken waard."
                    ),
                    people=[names[volunteer_id]],
                )
            )
    return signals


def no_show_signals(since):
    """Diensten die voorbij zijn zonder enige overlappende registratie."""
    now = timezone.now()
    shifts = (
        Shift.objects.filter(
            cancelled_at__isnull=True,
            ends_at__lt=now,
            ends_at__gte=since,
        )
        .select_related("volunteer", "location")
        .order_by("-starts_at")
    )
    signals = []
    for shift in shifts[:200]:
        # Overlapt er een registratie met deze dienst? Een nog lopende
        # registratie telt ook mee.
        worked = TimeEntry.objects.filter(
            volunteer_id=shift.volunteer_id,
            started_at__lt=shift.ends_at,
        ).filter(Q(ended_at__isnull=True) | Q(ended_at__gt=shift.starts_at))
        if worked.exists():
            continue
        signals.append(
            Signal(
                kind="niet_gewerkt",
                severity="aandacht",
                title="Dienst zonder registratie",
                detail=(
                    f"{shift.volunteer.get_full_name()} stond op "
                    f"{timezone.localtime(shift.starts_at):%d-%m %H:%M} ingepland bij "
                    f"{shift.location.name}, maar heeft in dat tijdvak niet geklokt."
                ),
                when=shift.starts_at,
                people=[shift.volunteer.get_full_name()],
            )
        )
    return signals


def clocked_outside_shift_signals(since):
    """Klokken terwijl er geen dienst gepland stond.

    Alleen voor vrijwilligers die überhaupt in het rooster staan; anders zou
    iedere organisatie zonder rooster één grote waarschuwing zien.
    """
    planned_volunteers = set(
        Shift.objects.filter(cancelled_at__isnull=True).values_list(
            "volunteer_id", flat=True
        )
    )
    if not planned_volunteers:
        return []

    entries = (
        TimeEntry.objects.filter(
            volunteer_id__in=planned_volunteers,
            started_at__gte=since,
            ended_at__isnull=False,
        )
        .exclude(status=TimeEntry.Status.REJECTED)
        .select_related("volunteer")
        .order_by("-started_at")
    )
    # Eén signaal per persoon, niet per registratie. Per registratie leverde dat
    # tientallen regels op die de zwaardere signalen wegdrukten.
    per_person = defaultdict(list)
    names = {}
    for entry in entries[:500]:
        covered = Shift.objects.filter(
            volunteer_id=entry.volunteer_id,
            cancelled_at__isnull=True,
            starts_at__lt=entry.ended_at,
            ends_at__gt=entry.started_at,
        ).exists()
        if covered:
            continue
        per_person[entry.volunteer_id].append(entry)
        names[entry.volunteer_id] = entry.volunteer.get_full_name()

    # Eén losse registratie buiten het rooster is te zwak bewijs; dat gebeurt
    # bij elke ingesprongen dienst of vergeten roosterwijziging. Pas vanaf een
    # patroon is het de aandacht van een beheerder waard.
    minimum = settings.RISK_UNPLANNED_MIN_COUNT
    signals = []
    for volunteer_id, unplanned in per_person.items():
        if len(unplanned) < minimum:
            continue
        latest = unplanned[0]
        total = sum(entry.stored_duration_minutes for entry in unplanned)
        count = len(unplanned)
        signals.append(
            Signal(
                kind="buiten_rooster",
                severity="aandacht",
                title=(
                    f"{count} registratie{'s' if count != 1 else ''} buiten het rooster"
                ),
                detail=(
                    f"{names[volunteer_id]} klokte {count} keer zonder dat daar een "
                    f"dienst voor gepland stond, samen {total // 60} uur en "
                    f"{total % 60} minuten. Laatst op "
                    f"{timezone.localtime(latest.started_at):%d-%m %H:%M}."
                ),
                when=latest.started_at,
                people=[names[volunteer_id]],
            )
        )
    signals.sort(key=lambda signal: signal.when or timezone.now(), reverse=True)
    return signals


DETECTORS = (
    shared_qr_window_signals,
    excessive_daily_hours_signals,
    repeated_identical_duration_signals,
    no_show_signals,
    clocked_outside_shift_signals,
)


def detect_signals(days=None):
    """Alle signalen over de afgelopen periode, ernstigste eerst."""
    since = _window_start(days or settings.RISK_LOOKBACK_DAYS)
    signals = []
    for detector in DETECTORS:
        signals.extend(detector(since))
    signals.sort(key=lambda signal: (not signal.is_high, signal.kind))
    return signals
