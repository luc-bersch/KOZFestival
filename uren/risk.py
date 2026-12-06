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
from django.db.models import Count, F
from django.utils import timezone

from .timeutils import format_date, format_datetime


def _duration(minutes):
    """"18 u" of "1 u 05 min", zoals overal in de app."""
    hours, rest = divmod(int(minutes), 60)
    if not hours:
        return f"{rest} min"
    return f"{hours} u" if not rest else f"{hours} u {rest:02d} min"

from .models import (
    AttendanceProof,
    AuditEvent,
    CreditPayoutBatchLine,
    PayoutAccount,
    Shift,
    TimeEntry,
    User,
)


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

    Bij een aankomstpiek aan één kiosk zijn drie mensen in twintig seconden
    echter normaal, en een hoog signaal dat bij elke piek afgaat wordt genegeerd
    (W-FB-09). Daarom telt de doorstroom van dezelfde kiosk in de omliggende
    vensters mee: een groep midden in een drukte is *aandacht*, een groep in een
    verder rustige periode blijft *hoog*. Meer accounts dan één scherm in
    twintig seconden fysiek kan bedienen (``RISK_SHARED_QR_MAX_PLAUSIBLE``) is
    altijd hoog.
    """
    threshold = settings.RISK_SHARED_QR_ACCOUNTS
    neighbours = settings.RISK_SHARED_QR_NEIGHBOUR_WINDOWS
    plausible = settings.RISK_SHARED_QR_MAX_PLAUSIBLE
    proofs_qs = AttendanceProof.objects.filter(
        source=AttendanceProof.Source.QR,
        created_at__gte=since,
        user__isnull=False,
    )
    groups = (
        proofs_qs.values("kiosk", "window", "kiosk__name")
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
        around = (
            proofs_qs.filter(
                kiosk=group["kiosk"],
                window__gte=group["window"] - neighbours,
                window__lte=group["window"] + neighbours,
            )
            .exclude(window=group["window"])
            .values("user")
            .distinct()
            .count()
        )
        busy = around >= threshold * neighbours
        high = group["accounts"] > plausible or not busy
        detail = (
            f"Bij {group['kiosk__name']} hebben {group['accounts']} verschillende "
            "accounts dezelfde code van twintig seconden gebruikt. Dat kan wijzen "
            "op een doorgestuurde of gefotografeerde kioskcode."
        )
        if not high:
            detail += (
                f" Het was druk bij dit scherm: {around} andere accounts in de "
                "omliggende minuten, dus dit past ook bij een gewone aankomstpiek."
            )
        signals.append(
            Signal(
                kind="doorgestuurde_qr",
                severity="hoog" if high else "aandacht",
                title=f"{group['accounts']} accounts op één QR-venster",
                detail=detail,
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
                    f"{names[volunteer_id]} staat op {format_date(day)} voor "
                    f"{_duration(minutes)} geregistreerd. "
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


def _entries_by_volunteer(volunteer_ids, since):
    """Alle relevante registraties in één query, gegroepeerd per vrijwilliger.

    Eerder deed elke dienst en elke registratie zijn eigen overlapquery; dat
    liep bij een normaal festivalweekend in de honderden query's per
    paginaweergave.
    """
    grouped = defaultdict(list)
    if not volunteer_ids:
        return grouped
    for entry in TimeEntry.objects.filter(
        volunteer_id__in=volunteer_ids, started_at__gte=since
    ).only("volunteer_id", "started_at", "ended_at"):
        grouped[entry.volunteer_id].append((entry.started_at, entry.ended_at))
    return grouped


def _overlaps(spans, start, end):
    for span_start, span_end in spans:
        if span_start < end and (span_end is None or span_end > start):
            return True
    return False


def no_show_signals(since):
    """Diensten die voorbij zijn zonder enige overlappende registratie."""
    now = timezone.now()
    shifts = list(
        Shift.objects.filter(
            cancelled_at__isnull=True,
            ends_at__lt=now,
            ends_at__gte=since,
        )
        .select_related("volunteer", "location")
        .order_by("-starts_at")[:200]
    )
    # Registraties kunnen vóór het venster begonnen zijn en er doorheen lopen,
    # dus kijk ruim terug.
    worked_by_volunteer = _entries_by_volunteer(
        {shift.volunteer_id for shift in shifts},
        min([shift.starts_at for shift in shifts], default=since),
    )
    signals = []
    for shift in shifts:
        if _overlaps(
            worked_by_volunteer.get(shift.volunteer_id, ()),
            shift.starts_at,
            shift.ends_at,
        ):
            continue
        signals.append(
            Signal(
                kind="niet_gewerkt",
                severity="aandacht",
                title="Dienst zonder registratie",
                detail=(
                    f"{shift.volunteer.get_full_name()} stond op "
                    f"{format_datetime(shift.starts_at)} ingepland bij "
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
    entries = list(entries[:500])
    # Alle diensten van de betrokken vrijwilligers in één query.
    shifts_by_volunteer = defaultdict(list)
    for shift_start, shift_end, shift_volunteer in Shift.objects.filter(
        volunteer_id__in={entry.volunteer_id for entry in entries},
        cancelled_at__isnull=True,
    ).values_list("starts_at", "ends_at", "volunteer_id"):
        shifts_by_volunteer[shift_volunteer].append((shift_start, shift_end))

    per_person = defaultdict(list)
    names = {}
    for entry in entries:
        if _overlaps(
            shifts_by_volunteer.get(entry.volunteer_id, ()),
            entry.started_at,
            entry.ended_at,
        ):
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
                    f"{format_datetime(latest.started_at)}."
                ),
                when=latest.started_at,
                people=[names[volunteer_id]],
            )
        )
    signals.sort(key=lambda signal: signal.when or timezone.now(), reverse=True)
    return signals


def badge_jump_signals(since):
    """Eén pasje dat te snel op twee werkplekken opduikt.

    Niemand loopt binnen een paar minuten van de ene kant van het terrein naar
    de andere. Twee taps van hetzelfde pasje op verschillende werkplekken
    binnen dat venster is de handtekening van een kaart die is doorgegeven —
    hetzelfde patroon als de doorgestuurde QR, maar dan voor een pasje.
    """
    window = timedelta(minutes=settings.RISK_BADGE_JUMP_MINUTES)
    proofs = (
        AttendanceProof.objects.filter(
            source=AttendanceProof.Source.BADGE,
            created_at__gte=since,
            badge__isnull=False,
        )
        .select_related("badge__user", "location")
        .order_by("badge_id", "created_at")
    )
    signals = []
    vorige = {}
    for proof in proofs:
        eerder = vorige.get(proof.badge_id)
        vorige[proof.badge_id] = proof
        if eerder is None or eerder.location_id == proof.location_id:
            continue
        verschil = proof.created_at - eerder.created_at
        if verschil > window:
            continue
        name = proof.badge.user.get_full_name()
        signals.append(
            Signal(
                kind="pasje_op_twee_plekken",
                severity="hoog",
                title="Eén pasje op twee werkplekken kort na elkaar",
                detail=(
                    f"Pasje ‘{proof.badge.label}’ van {name} klokte om "
                    f"{format_datetime(eerder.created_at)} bij "
                    f"{eerder.location.name} en {int(verschil.total_seconds() // 60)} "
                    f"minuten later bij {proof.location.name}. Dat is de "
                    "handtekening van een doorgegeven kaart."
                ),
                when=proof.created_at,
                people=[name],
            )
        )
    return signals


def payout_account_signals(since):
    """Uitbetaalgegevens die om aandacht van een beheerder vragen.

    Deze twee kijken naar de huidige stand en niet naar een periode: een
    rekeningnummer dat vandaag gedeeld wordt, is vandaag een probleem, ook als
    het maanden geleden is ingevuld. Het venster wordt hier dus genegeerd.
    """
    signals = []
    per_iban = defaultdict(list)
    accounts = (
        PayoutAccount.objects.select_related("user", "filled_by")
        .exclude(user__status=User.Status.DELETED)
        .order_by("user__full_name")
    )
    for account in accounts:
        per_iban[account.iban].append(account)
        if (
            account.check_status == PayoutAccount.Check.MISMATCH
            and account.filled_by_id
            # Na blokkeren wacht er niets meer op een tweede beheerder.
            and not account.checked_by_id
        ):
            # Door een beheerder ingevuld: de naam kan best kloppen; het gaat
            # om het vier-ogenprincipe. Het oude signaal zei hier ten onrechte
            # dat de tenaamstelling afweek.
            name = account.user.get_full_name()
            signals.append(
                Signal(
                    kind="rekening_wacht_op_tweede_beheerder",
                    severity="aandacht",
                    title="Rekening wacht op een tweede beheerder",
                    detail=(
                        f"{account.filled_by.get_full_name()} vulde de rekening van {name} in. "
                        "Een andere beheerder keurt die goed voordat er iets wordt overgemaakt."
                    ),
                    when=account.updated_at,
                    people=[name],
                )
            )
        elif account.check_status == PayoutAccount.Check.MISMATCH:
            name = account.user.get_full_name()
            signals.append(
                Signal(
                    kind="tenaamstelling_wijkt_af",
                    severity="aandacht",
                    title="Tenaamstelling wijkt af van de accountnaam",
                    detail=(
                        f"De rekening van {name} staat op naam van "
                        f"‘{account.holder_name}’. Controleer of dat klopt "
                        "voordat er iets wordt overgemaakt."
                    ),
                    when=account.updated_at,
                    people=[name],
                )
            )
    for iban, group in per_iban.items():
        if len(group) < 2:
            continue
        names = [account.user.get_full_name() for account in group]
        signals.append(
            Signal(
                kind="gedeeld_rekeningnummer",
                severity="hoog",
                title=f"{len(group)} accounts delen één rekeningnummer",
                detail=(
                    f"{', '.join(names)} laten allemaal uitbetalen op een "
                    f"rekening die eindigt op {iban[-4:]}. Dat kan kloppen bij "
                    "huisgenoten, maar het is ook de handtekening van een "
                    "account dat door iemand anders wordt gebruikt."
                ),
                when=max(account.updated_at for account in group),
                people=names,
            )
        )
    return signals


PAYOUT_DETAIL_EVENTS = (
    "account.payout_updated",
    "account.payout_filled_by_admin",
    "account.payout_removed",
)


def _payout_change_before(user_id, start, end):
    """Wanneer de uitbetaalgegevens in [start, end] zijn *gewijzigd*, of ``None``.

    Het eerste invullen is geen wijziging: vlak vóór de eerste ronde vult
    iedereen zijn rekening in, en dat liet dit signaal bij iedereen afgaan
    (W-FB-09). Een akkoord van een beheerder op de tenaamstelling raakt
    ``updated_at`` ook, maar verandert niets aan het nummer; daarom het
    auditlog en niet de tijdstempel van de rij.
    """
    events = list(
        AuditEvent.objects.filter(
            target_type="uren.user",
            target_id=str(user_id),
            action__in=PAYOUT_DETAIL_EVENTS,
            occurred_at__lte=end,
        )
        .order_by("sequence")
        .values_list("action", "occurred_at")
    )
    for index, (action, moment) in enumerate(events):
        if index == 0 or action == "account.payout_removed":
            continue
        if moment >= start:
            return moment
    return None


def payout_changed_before_batch_signals(since):
    """Een rekeningnummer dat vlak vóór een uitbetaling is aangepast.

    Op zichzelf onschuldig — mensen wisselen van bank. Vlak voor een ronde is
    het de goedkoopste manier om geld naar een andere rekening te laten lopen,
    en dus het bekijken waard.
    """
    window = timedelta(days=settings.RISK_PAYOUT_CHANGE_DAYS)
    signals = []
    lines = (
        CreditPayoutBatchLine.objects.filter(batch__created_at__gte=since)
        .select_related("batch", "user__payout_account")
        .order_by("-batch__created_at")
    )
    for line in lines:
        account = getattr(line.user, "payout_account", None)
        if account is None:
            continue
        created = line.batch.created_at
        changed = _payout_change_before(line.user_id, created - window, created)
        if changed is None:
            continue
        name = line.user.get_full_name()
        signals.append(
            Signal(
                kind="rekening_vlak_voor_uitbetaling_gewijzigd",
                severity="aandacht",
                title="Rekeningnummer vlak vóór een uitbetaling aangepast",
                detail=(
                    f"{name} paste de uitbetaalgegevens aan op "
                    f"{format_datetime(changed)}, en stond op "
                    f"{format_datetime(created)} in ronde "
                    f"{line.batch.reference} voor {line.amount_label}."
                ),
                when=changed,
                people=[name],
            )
        )
    return signals


def nfc_after_silence_signals(since):
    """NFC-taps die volgden op een lange stilte op die sticker.

    Een SUN-URL draagt geen tijdstip. Lag de sticker uren stil, dan kan de
    URL al die tijd hebben klaargelegen: uitgelezen met een NFC-app en later,
    thuis of door een ander, geopend (FB-004). Sprong de teller bovendien meer
    dan één stand, dan heeft iemand de sticker aantoonbaar uitgelezen zonder
    de URL meteen te openen; dat maakt het signaal hoog.
    """
    limit = settings.NFC_TAP_FRESH_MINUTES
    if not limit:
        return []
    proofs = (
        AttendanceProof.objects.filter(
            source=AttendanceProof.Source.NFC,
            created_at__gte=since,
            user__isnull=False,
            idle_seconds__gt=limit * 60,
        )
        .select_related("user", "tag", "location")
        .order_by("-created_at")[:100]
    )
    signals = []
    for proof in proofs:
        name = proof.user.get_full_name()
        hours = proof.idle_seconds // 3600
        minutes = (proof.idle_seconds % 3600) // 60
        skipped = (proof.counter_gap or 1) - 1
        detail = (
            f"{name} opende om {format_datetime(proof.created_at)} een URL "
            f"van sticker ‘{proof.tag.name}’ bij {proof.location.name}, nadat die "
            f"{_duration(hours * 60 + minutes)} stil had gelegen. Een uitgelezen URL kan "
            "zo lang hebben klaargelegen."
        )
        if skipped:
            detail += (
                f" Tussen de vorige geaccepteerde tap en deze zijn {skipped} tellerstand(en) "
                "uitgelezen zonder dat de URL is geopend."
            )
        signals.append(
            Signal(
                kind="nfc_na_stilte",
                severity="hoog" if skipped else "aandacht",
                title="NFC-tap na een lange stilte",
                detail=detail,
                when=proof.created_at,
                people=[name],
            )
        )
    return signals


def nfc_rapid_accounts_signals(since):
    """Verschillende accounts op opeenvolgende tellerstanden, vlak na elkaar.

    Twee mensen kunnen niet binnen een paar seconden na elkaar dezelfde
    sticker tappen én hun telefoon de pagina laten openen. Opeenvolgende
    tellerstanden die zo snel door verschillende accounts worden gebruikt,
    passen bij URL's die vooraf zijn uitgelezen en doorgestuurd (FB-004).
    """
    window = timedelta(seconds=settings.RISK_NFC_RAPID_SECONDS)
    proofs = (
        AttendanceProof.objects.filter(
            source=AttendanceProof.Source.NFC,
            created_at__gte=since,
            user__isnull=False,
            tag__isnull=False,
        )
        .select_related("user", "tag")
        .order_by("tag_id", "counter")
    )
    groups = []
    current = []
    for proof in proofs:
        if (
            current
            and current[-1].tag_id == proof.tag_id
            and proof.counter == current[-1].counter + 1
            and proof.created_at - current[-1].created_at <= window
        ):
            current.append(proof)
            continue
        if current:
            groups.append(current)
        current = [proof]
    if current:
        groups.append(current)
    signals = []
    for group in groups:
        accounts = {proof.user_id for proof in group}
        if len(accounts) < 2:
            continue
        names = list(dict.fromkeys(proof.user.get_full_name() for proof in group))
        signals.append(
            Signal(
                kind="nfc_snel_meerdere_accounts",
                severity="hoog" if len(accounts) >= settings.RISK_SHARED_QR_ACCOUNTS else "aandacht",
                title=f"{len(accounts)} accounts vlak na elkaar op één sticker",
                detail=(
                    f"Sticker ‘{group[0].tag.name}’ gaf tellerstanden {group[0].counter} tot en "
                    f"met {group[-1].counter} aan {len(accounts)} verschillende accounts, telkens "
                    f"binnen {settings.RISK_NFC_RAPID_SECONDS} seconden. Dat is sneller dan "
                    "mensen na elkaar kunnen tappen en past bij vooraf uitgelezen, "
                    "doorgestuurde URL's."
                ),
                when=group[0].created_at,
                people=names,
            )
        )
    return signals


def self_approved_signals(since):
    """Uren die door hun eigen eigenaar zijn goedgekeurd.

    Normaal kan dat niet meer: een beheerder keurt zijn eigen uren niet goed.
    De enige uitzondering is de enige actieve beheerder, met een reden. Dat
    blijft een afwijking van de functiescheiding, en dus hoort een tweede paar
    ogen het te zien zodra dat er wel is (FB-002).
    """
    entries = (
        TimeEntry.objects.filter(
            approved_by_id=F("volunteer_id"),
            status=TimeEntry.Status.APPROVED,
            approved_at__gte=since,
        )
        .select_related("volunteer")
        .order_by("-approved_at")[:100]
    )
    signals = []
    for entry in entries:
        name = entry.volunteer.get_full_name()
        signals.append(
            Signal(
                kind="zelf_goedgekeurd",
                severity="hoog",
                title="Eigen uren zelf goedgekeurd",
                detail=(
                    f"{name} keurde op "
                    f"{format_datetime(entry.approved_at)} de eigen "
                    f"registratie van {format_datetime(entry.started_at)} "
                    f"goed ({entry.duration_label}). De reden staat in het auditlog."
                ),
                when=entry.approved_at,
                people=[name],
            )
        )
    return signals


DETECTORS = (
    self_approved_signals,
    shared_qr_window_signals,
    nfc_after_silence_signals,
    nfc_rapid_accounts_signals,
    excessive_daily_hours_signals,
    repeated_identical_duration_signals,
    no_show_signals,
    clocked_outside_shift_signals,
    payout_account_signals,
    payout_changed_before_batch_signals,
    badge_jump_signals,
)


def detect_signals(days=None):
    """Alle signalen over de afgelopen periode, ernstigste eerst."""
    since = _window_start(days or settings.RISK_LOOKBACK_DAYS)
    signals = []
    for detector in DETECTORS:
        signals.extend(detector(since))
    signals.sort(key=lambda signal: (not signal.is_high, signal.kind))
    return signals
