from datetime import datetime, time, timedelta
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import Q, Sum
from django.utils import timezone
from .audit import record_event
from .locking import domain_transaction, serialised
from .timeutils import elapsed, to_utc
from .models import (
    ActionIdempotency,
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    AttendanceRoundParticipant,
    ClockMode,
    Kiosk,
    Location,
    NFCTag,
    Shift,
    TimeEntry,
    TimeEntryRevision,
    User,
    VolunteerBadge,
)
from .security import (
    kiosk_binding,
    kiosk_config_tag,
    proof_expiry,
    session_binding,
    verify_ntag_sdm,
    verify_qr_payload,
)


class NFCValidationError(PermissionDenied):
    def __init__(self, message, *, action, tag=None, details=None):
        super().__init__(message)
        self.action = action
        self.tag = tag
        self.details = details or {}


def nfc_proof_may_be_stale(proof):
    """Kan deze NFC-URL al lang vóór het openen zijn uitgelezen?

    Een SUN-URL draagt geen tijdstip. Het enige wat de server weet is hoe lang
    de sticker vóór deze tap stillag: zo lang kan een uitgelezen URL hooguit
    hebben klaargelegen. Daarboven vertrouwt de app het tijdstip niet meer
    blind (FB-004).
    """
    if proof is None or proof.source != AttendanceProof.Source.NFC:
        return False
    limit = settings.NFC_TAP_FRESH_MINUTES
    return bool(limit and proof.idle_seconds is not None and proof.idle_seconds > limit * 60)


def _sticker_to_sticker_without_check(entry, end_proof):
    """In én uit via een NFC-sticker, zonder presentiecontrole ertussen.

    Een SUN-URL is over te dragen: wie de sticker uitlas, kan de URL later of
    door een ander laten openen. Twee stickertaps samen bewijzen dus minder dan
    twee QR-scans van twintig seconden. Zonder een controleur die de persoon
    heeft gezien, wacht zo'n registratie op een beheerder (FB-004).
    """
    if end_proof.source != AttendanceProof.Source.NFC or entry.source != TimeEntry.Source.NFC:
        return False
    return not AttendanceObservation.objects.filter(
        entry=entry, outcome=AttendanceObservation.Outcome.PRESENT
    ).exists()


def _shared_qr_window_crowded(proof, volunteer_id):
    """Hangen er aan dit kiosktijdvenster meer accounts dan één scherm aankan?

    Drie mensen in twintig seconden is bij een aankomstpiek normaal (W-FB-09)
    en hoort een automatische goedkeuring niet tegen te houden. Meer dan
    ``RISK_SHARED_QR_MAX_PLAUSIBLE`` accounts is fysiek niet te scannen en
    wijst op een doorgestuurde code: hetzelfde hoge signaal als onder
    Beheer → Signalen.
    """
    if proof is None or proof.source != AttendanceProof.Source.QR or proof.window is None:
        return False
    others = (
        AttendanceProof.objects.filter(
            source=AttendanceProof.Source.QR,
            kiosk_id=proof.kiosk_id,
            window=proof.window,
            user__isnull=False,
        )
        .exclude(user_id=volunteer_id)
        .values("user_id")
        .distinct()
        .count()
    )
    return others + 1 > settings.RISK_SHARED_QR_MAX_PLAUSIBLE


def _day_total_too_long(entry):
    """Komt deze persoon met deze registratie boven het plausibele dagtotaal?"""
    day = timezone.localtime(entry.started_at).date()
    start = timezone.make_aware(datetime.combine(day, time.min))
    others = (
        TimeEntry.objects.filter(
            volunteer_id=entry.volunteer_id,
            started_at__gte=start,
            started_at__lt=start + timedelta(days=1),
            ended_at__isnull=False,
        )
        .exclude(pk=entry.pk)
        .exclude(status=TimeEntry.Status.REJECTED)
        .aggregate(total=Sum("stored_duration_minutes"))["total"]
        or 0
    )
    return others + entry.duration_minutes > settings.RISK_MAX_DAILY_HOURS * 60


def proven_approval(entry, end_proof):
    """Mag deze registratie bij het afsluiten vanzelf goedkeuren?

    Bewezen uren: begonnen én geëindigd bij een klokpunt (kiosk-QR, pasje of
    NFC), zonder aandachtspunt en binnen een normale duur. Geeft
    ``(goedkeuren, nieuwe_aandachtspunten)`` terug. De nieuwe aandachtspunten
    zijn de signalen uit ``uren.risk`` die op deze ene registratie te zien
    zijn; ze komen bij de registratie te staan, zodat de beoordelaar ziet
    waarom zij wacht.

    Blijven altijd staan voor beoordeling: zelf ingevoerd of aangepast,
    handmatig geklokt, automatisch gestopt, niet aangetroffen, een NFC-tap na
    een lange stilte, in én uit via een sticker zonder controle ertussen
    (FB-004), en alles zolang de platforminstelling uit staat.
    """
    from .models import PlatformSettings

    extra = []
    if (
        entry.gross_duration_minutes > settings.AUTO_APPROVE_MAX_HOURS * 60
        or _day_total_too_long(entry)
    ):
        extra.append("langer_dan_normaal")
    if _shared_qr_window_crowded(
        entry.start_proof, entry.volunteer_id
    ) or _shared_qr_window_crowded(end_proof, entry.volunteer_id):
        extra.append("gedeelde_qr_code")
    extra = [risk for risk in extra if risk not in entry.risks]
    approve = bool(
        PlatformSettings.current().auto_approve_proven
        and entry.start_proof_id
        and end_proof is not None
        and entry.source
        in (TimeEntry.Source.NFC, TimeEntry.Source.QR, TimeEntry.Source.BADGE)
        and not entry.auto_closed
        and not entry.risks
        and not extra
        and not _sticker_to_sticker_without_check(entry, end_proof)
    )
    return approve, extra


def _record_auto_approval(entry, end_proof):
    """Auditregel voor een automatische goedkeuring: de app keurt, geen mens."""
    record_event(
        "entry.auto_approved",
        target=entry,
        system=True,
        details={
            "rule": "bewezen_uren",
            "start_source": entry.start_proof.source if entry.start_proof_id else "",
            "end_source": end_proof.source,
            "minutes": entry.duration_minutes,
        },
    )


def _median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _crew_comparison(entry, start, end, *, factor, margin_hours):
    """Hoe verhoudt het totaal van deze persoon zich tot de rest van de crew?

    Telt per persoon de afgesloten, niet-afgewezen minuten die in
    ``[start, end)`` begonnen. Geeft ``None`` als er te weinig anderen zijn om
    iets over "normaal" te zeggen, anders een dict met het eigen totaal, de
    mediaan van de anderen, de drempel en of dit een uitschieter is.
    """
    base = (
        TimeEntry.objects.filter(
            started_at__gte=start, started_at__lt=end, ended_at__isnull=False
        )
        .exclude(status=TimeEntry.Status.REJECTED)
        .exclude(pk=entry.pk)
    )
    crew = [
        row["total"]
        for row in base.exclude(volunteer_id=entry.volunteer_id)
        .values("volunteer_id")
        .annotate(total=Sum("stored_duration_minutes"))
        if row["total"]
    ]
    if len(crew) < settings.RISK_PEER_MIN_PEOPLE:
        return None
    own = (
        base.filter(volunteer_id=entry.volunteer_id).aggregate(
            total=Sum("stored_duration_minutes")
        )["total"]
        or 0
    ) + entry.duration_minutes
    median = _median(crew)
    threshold = max(median * factor, median + margin_hours * 60)
    return {
        "own": own,
        "median": round(median),
        "threshold": round(threshold),
        "outlier": own > threshold,
    }


def manual_clock_approval(entry):
    """Mag een met de grote knop afgesloten registratie vanzelf goedkeuren?

    Management by exception: wie gewoon zijn dienst draait, hoeft niet op een
    beheerder te wachten. Een registratie blijft alleen staan als ze opvalt,
    en krijgt dan een aandachtspunt dat zegt waarom:

    - ``langer_dan_normaal``: één dienst boven ``AUTO_APPROVE_MAX_HOURS`` of
      een dagtotaal boven ``RISK_MAX_DAILY_HOURS``;
    - ``meer_dan_crew_vandaag``: het dagtotaal is een uitschieter tegenover de
      rest van de crew die dag;
    - ``meer_dan_crew_deze_week``: idem over de afgelopen zeven dagen;
    - ``eerder_afgewezen``: deze persoon had kort geleden afgewezen uren.

    Bewust uitlegbare regels in plaats van een model: elke beslissing is na te
    rekenen, staat in de auditlog en vraagt geen gegevens van vrijwilligers
    buiten de app. Met te weinig anderen om mee te vergelijken (begin van het
    seizoen, een rustige dag) tellen alleen de vaste grenzen.

    Blijft ook staan zonder nieuw aandachtspunt: de platforminstelling uit, een
    ander aandachtspunt dan alleen "handmatig geklokt" (bijvoorbeeld niet
    aangetroffen bij een check), of automatisch gestopt. Geeft
    ``(goedkeuren, nieuwe_aandachtspunten, vergelijking)`` terug.
    """
    from .models import PlatformSettings

    extra = []
    if (
        entry.gross_duration_minutes > settings.AUTO_APPROVE_MAX_HOURS * 60
        or _day_total_too_long(entry)
    ):
        extra.append("langer_dan_normaal")

    day = timezone.localtime(entry.started_at).date()
    day_start = timezone.make_aware(datetime.combine(day, time.min))
    today = _crew_comparison(
        entry,
        day_start,
        day_start + timedelta(days=1),
        factor=settings.RISK_PEER_DAY_FACTOR,
        margin_hours=settings.RISK_PEER_DAY_MARGIN_HOURS,
    )
    if today and today["outlier"]:
        extra.append("meer_dan_crew_vandaag")
    end = entry.ended_at or timezone.now()
    week = _crew_comparison(
        entry,
        end - timedelta(days=7),
        end,
        factor=settings.RISK_PEER_WEEK_FACTOR,
        margin_hours=settings.RISK_PEER_WEEK_MARGIN_HOURS,
    )
    if week and week["outlier"]:
        extra.append("meer_dan_crew_deze_week")

    if (
        TimeEntry.objects.filter(
            volunteer_id=entry.volunteer_id,
            status=TimeEntry.Status.REJECTED,
            started_at__gte=end - timedelta(days=settings.RISK_REJECTED_LOOKBACK_DAYS),
        )
        .exclude(pk=entry.pk)
        .exists()
    ):
        extra.append("eerder_afgewezen")

    extra = [risk for risk in extra if risk not in entry.risks]
    approve = bool(
        PlatformSettings.current().auto_approve_manual_clock
        and set(entry.risks) <= {"handmatig_geklokt"}
        and not entry.auto_closed
        and not extra
    )
    return approve, extra, {"vandaag": today, "week": week}


def _is_double_scan(open_entry, now):
    """Een uitklokscan vlak na het inklokken is bijna altijd een dubbele scan."""
    return bool(
        open_entry
        and settings.DOUBLE_SCAN_SECONDS
        and elapsed(open_entry.started_at, now)
        < timedelta(seconds=settings.DOUBLE_SCAN_SECONDS)
    )


def other_active_admin_exists(user):
    """Is er naast ``user`` nog een actieve beheerder die kan beoordelen?"""
    return (
        User.objects.filter(is_admin=True, status=User.Status.ACTIVE, is_active=True)
        .exclude(pk=user.pk)
        .exists()
    )


def self_approval_override(actor, entry, reason):
    """Functiescheiding: niemand keurt zijn eigen uren goed.

    Geeft ``None`` terug als het niet om eigen uren gaat. Gaat het wél om eigen
    uren, dan is er een andere actieve beheerder nodig; alleen wie de enige
    actieve beheerder is mag het met een vastgelegde reden toch doen. Die reden
    komt terug in het auditlog en als signaal onder Beheer → Signalen.
    """
    if entry.volunteer_id != actor.pk:
        return None
    if other_active_admin_exists(actor):
        raise PermissionDenied(
            "Je eigen uren worden door een andere beheerder beoordeeld."
        )
    reason = (reason or "").strip()
    if not reason:
        raise PermissionDenied(
            "Je bent de enige actieve beheerder. Je eigen uren goedkeuren kan "
            "alleen met een reden; die komt in het auditlog en als signaal."
        )
    return reason


def apply_automatic_break(entry):
    """Vul de automatische pauzeaftrek in bij het afsluiten.

    Alleen wanneer er nog geen pauze is vastgelegd: een vrijwilliger of
    beheerder die bewust 0 of een eigen waarde invulde, wordt niet overruled.
    De concrete waarde wordt opgeslagen, zodat achteraf zichtbaar blijft wat er
    is afgetrokken -- ook als het beleid later verandert.
    """
    if entry.break_minutes:
        return entry.break_minutes
    from .models import PlatformSettings

    entry.break_minutes = PlatformSettings.current().automatic_break_for(
        entry.gross_duration_minutes
    )
    return entry.break_minutes


def _assurance_for(passkey):
    return (
        TimeEntry.Assurance.PASSKEY
        if passkey is not None
        else TimeEntry.Assurance.SESSION
    )


def _passkey_id(passkey):
    return passkey.pk if passkey is not None else None


def bind_nfc_tap(request, *, uid, counter, mac):
    try:
        with domain_transaction():
            try:
                tag = NFCTag.objects.select_for_update().select_related("location").get(uid=uid.upper())
            except NFCTag.DoesNotExist as exc:
                raise NFCValidationError(
                    "Deze NFC-tag is niet bekend.",
                    action="nfc.unknown_rejected",
                    details={"uid": uid[:32]},
                ) from exc
            if (
                not tag.active
                or tag.revoked_at
                or tag.deleted_at
                or not tag.location.active
            ):
                raise NFCValidationError(
                    "Deze NFC-tag is ingetrokken.",
                    action="nfc.revoked_rejected",
                    tag=tag,
                    details={"counter": counter},
                )
            if counter <= tag.last_counter:
                raise NFCValidationError(
                    "Deze NFC-tap is al gebruikt.",
                    action="nfc.replay_rejected",
                    tag=tag,
                    details={"counter": counter, "last_counter": tag.last_counter},
                )
            if not verify_ntag_sdm(tag, counter, mac):
                raise NFCValidationError(
                    "De NFC-handtekening is ongeldig.",
                    action="nfc.mac_rejected",
                    tag=tag,
                    details={"counter": counter},
                )
            now = timezone.now()
            idle_seconds = (
                max(0, int((now - tag.last_tap_at).total_seconds()))
                if tag.last_tap_at
                else None
            )
            counter_gap = counter - tag.last_counter
            tag.last_counter = counter
            tag.last_tap_at = now
            tag.save(update_fields=("last_counter", "last_tap_at", "updated_at"))
            proof = AttendanceProof.objects.create(
                source=AttendanceProof.Source.NFC,
                session_key_hash=session_binding(request),
                location=tag.location,
                clock_mode=tag.clock_mode,
                tag=tag,
                counter=counter,
                idle_seconds=idle_seconds,
                counter_gap=counter_gap,
                key_generation=tag.key_generation,
                user=request.user if request.user.is_authenticated else None,
                expires_at=proof_expiry(),
            )
            record_event(
                "nfc.tap_bound",
                target=proof,
                details={
                    "tag": str(tag.pk),
                    "counter": counter,
                    "idle_seconds": idle_seconds,
                    "counter_gap": counter_gap,
                },
            )
            return proof
    except NFCValidationError as exc:
        # Record after the lock transaction has rolled back; otherwise the
        # security rejection itself would disappear together with that rollback.
        record_event(exc.action, target=exc.tag, details=exc.details)
        raise PermissionDenied(str(exc)) from exc


class BadgeValidationError(PermissionDenied):
    def __init__(self, message, *, action, badge=None, details=None):
        super().__init__(message)
        self.action = action
        self.badge = badge
        self.details = details or {}


def bind_badge_tap(kiosk, *, uid, counter, mac):
    """Maak een aanwezigheidsbewijs van een pasjestap op een leesstation.

    Dezelfde vier controles als bij een sticker — bekend, niet ingetrokken,
    teller hoger, handtekening juist — plus één die daar niet bestaat: het
    account achter het pasje moet nog actief zijn. Een sticker weet niet wie
    hem aanraakt en laat die vraag aan de sessie; een pasje ís de identiteit,
    dus die vraag hoort hier gesteld te worden.

    Het bewijs hangt aan het leesstation en niet aan een browsersessie: bij een
    pasje handelt het apparaat, niet de persoon.
    """
    try:
        with domain_transaction():
            try:
                badge = (
                    VolunteerBadge.objects.select_for_update()
                    .select_related("user")
                    .get(uid=uid.upper(), deleted_at__isnull=True)
                )
            except VolunteerBadge.DoesNotExist as exc:
                raise BadgeValidationError(
                    "Dit pasje is niet bekend.",
                    action="badge.unknown_rejected",
                    details={"uid": uid[:32]},
                ) from exc
            if not badge.active or badge.revoked_at:
                raise BadgeValidationError(
                    "Dit pasje is ingetrokken.",
                    action="badge.revoked_rejected",
                    badge=badge,
                    details={"counter": counter},
                )
            if not badge.user.is_active_operator or not badge.user.is_volunteer:
                raise BadgeValidationError(
                    "Dit pasje hoort bij een account dat niet meer actief is.",
                    action="badge.inactive_account_rejected",
                    badge=badge,
                    details={"status": badge.user.status},
                )
            if counter <= badge.last_counter:
                raise BadgeValidationError(
                    "Deze pasjestap is al gebruikt.",
                    action="badge.replay_rejected",
                    badge=badge,
                    details={"counter": counter, "last_counter": badge.last_counter},
                )
            if not verify_ntag_sdm(badge, counter, mac):
                raise BadgeValidationError(
                    "De handtekening van dit pasje is ongeldig.",
                    action="badge.mac_rejected",
                    badge=badge,
                    details={"counter": counter},
                )
            badge.last_counter = counter
            badge.save(update_fields=("last_counter", "updated_at"))
            proof = AttendanceProof.objects.create(
                source=AttendanceProof.Source.BADGE,
                session_key_hash=kiosk_binding(kiosk),
                location=kiosk.location,
                clock_mode=kiosk.clock_mode,
                kiosk=kiosk,
                badge=badge,
                counter=counter,
                key_generation=badge.key_generation,
                user=badge.user,
                expires_at=proof_expiry(),
            )
            record_event(
                "badge.tap_bound",
                actor=badge.user,
                target=proof,
                details={
                    "badge": str(badge.pk),
                    "label": badge.label,
                    "counter": counter,
                    "kiosk": str(kiosk.pk),
                },
            )
            return proof
    except BadgeValidationError as exc:
        # Ná de terugrol vastleggen, anders verdwijnt de weigering samen met de
        # transactie die haar veroorzaakte.
        record_event(exc.action, target=exc.badge, details=exc.details)
        raise PermissionDenied(str(exc)) from exc


class QRAlreadyUsed(PermissionDenied):
    """Dezelfde code nog eens gescand, meestal per ongeluk direct na de eerste
    scan. Geen fout voor de vrijwilliger: de eerste scan is al verwerkt."""


@serialised
def bind_qr_scan(request, *, token):
    # Gemeten bij aankomst, niet na het wachten op de domeinlock (W-FB-05/06).
    now = getattr(request, "arrived_at", None) or timezone.now()
    payload = verify_qr_payload(token, now=now)
    try:
        kiosk = Kiosk.objects.select_related("location").get(pk=payload["kiosk"])
    except (Kiosk.DoesNotExist, ValueError) as exc:
        raise PermissionDenied("Deze kiosk is niet bekend.") from exc
    if (
        not kiosk.active
        or kiosk.revoked_at
        or kiosk.deleted_at
        or not kiosk.location.active
    ):
        raise PermissionDenied("Deze kiosk is ingetrokken.")
    if kiosk_config_tag(kiosk.location_id, kiosk.clock_mode) != payload["config"]:
        raise PermissionDenied("De kioskconfiguratie is gewijzigd. Scan de nieuwe code.")
    user = request.user if request.user.is_authenticated else None
    if user and AttendanceProof.objects.filter(
        source=AttendanceProof.Source.QR,
        kiosk=kiosk,
        user=user,
        window=payload["window"],
    ).exists():
        raise QRAlreadyUsed("Je hebt deze QR-code al gebruikt.")
    try:
        proof = AttendanceProof.objects.create(
            source=AttendanceProof.Source.QR,
            session_key_hash=session_binding(request),
            location=kiosk.location,
            clock_mode=kiosk.clock_mode,
            kiosk=kiosk,
            window=payload["window"],
            nonce=payload["nonce"],
            user=user,
            expires_at=proof_expiry(),
        )
    except IntegrityError as exc:
        raise QRAlreadyUsed("Je hebt deze QR-code al gebruikt.") from exc
    record_event(
        "qr.scan_bound",
        target=proof,
        details={
            "kiosk": str(kiosk.pk),
            "window": payload["window"],
            "credential_registered": bool(kiosk.credential_hash),
        },
    )
    return proof


def _resolve_action(mode, has_open):
    if mode == ClockMode.CLOCK_IN:
        if has_open:
            raise ValidationError("Je bent al ingeklokt.")
        return "in"
    if mode == ClockMode.CLOCK_OUT:
        if not has_open:
            raise ValidationError("Je hebt geen actieve registratie.")
        return "out"
    return "out" if has_open else "in"


def _shared_lock(model, pk):
    """Let validations run together while still ordering them before revocation."""
    if connection.vendor == "postgresql":
        table = connection.ops.quote_name(model._meta.db_table)
        column = connection.ops.quote_name(model._meta.pk.column)
        with connection.cursor() as cursor:
            cursor.execute(
                # Identifiers come exclusively from Django model metadata and
                # are quoted by the active database backend; only ``pk`` is
                # external data and remains a bound parameter.
                f"SELECT {column} FROM {table} WHERE {column} = %s FOR SHARE",  # noqa: S608  # nosec B608
                [pk],
            )
            if cursor.fetchone() is None:
                raise model.DoesNotExist
    return model.objects.get(pk=pk)


@serialised
def clock_with_proof(request, *, proof_id, passkey, idempotency_key):
    now = timezone.now()
    with transaction.atomic():
        prior = ActionIdempotency.objects.select_related("result_entry").filter(
            user=request.user, key=idempotency_key
        ).first()
        if prior:
            return prior.result_entry, "idempotent"
        # Een lock per account voorkomt dat twee tabbladen tegelijk allebei
        # een nieuwe open registratie proberen te maken.
        User.objects.select_for_update().get(pk=request.user.pk)
        # Een onbekend, opgeruimd of ongeldig gevormd bewijs is een normale
        # afloop -- bijvoorbeeld nadat de bewaartermijn het bewijs heeft
        # verwijderd -- en mag nooit als serverfout eindigen.
        try:
            proof = (
                AttendanceProof.objects.select_for_update(of=("self",))
                .select_related("location")
                .get(pk=proof_id)
            )
            # Bewijzen zijn uniek per browser. Werkplek en klokpunt krijgen in
            # PostgreSQL een gedeelde lock: veel vrijwilligers kunnen hierdoor
            # tegelijk klokken, terwijl uitschakelen netjes vóór of ná deze
            # acties wordt geordend.
            location = _shared_lock(Location, proof.location_id)
            tag = (
                _shared_lock(NFCTag, proof.tag_id)
                if proof.tag_id
                else None
            )
            kiosk = (
                _shared_lock(Kiosk, proof.kiosk_id)
                if proof.kiosk_id
                else None
            )
        except (
            AttendanceProof.DoesNotExist,
            Location.DoesNotExist,
            NFCTag.DoesNotExist,
            Kiosk.DoesNotExist,
            # Een ``proof_id`` die geen geldige UUID is levert een
            # ValidationError of ValueError op bij het opzoeken zelf.
            ValidationError,
            ValueError,
        ) as exc:
            raise PermissionDenied(
                "Dit aanwezigheidsbewijs is onbekend of verlopen. "
                "Scan de NFC-sticker of QR-code opnieuw."
            ) from exc
        if proof.session_key_hash != session_binding(request):
            raise PermissionDenied("Dit aanwezigheidsbewijs hoort bij een andere browsersessie.")
        if not proof.usable:
            raise PermissionDenied("Dit aanwezigheidsbewijs is verlopen of al gebruikt.")
        if not location.active:
            raise PermissionDenied("Deze werkplek is niet beschikbaar.")
        if tag and (not tag.active or tag.revoked_at or tag.deleted_at):
            raise PermissionDenied("Deze NFC-tag is inmiddels ingetrokken.")
        if tag and proof.key_generation != tag.key_generation:
            raise PermissionDenied("Deze NFC-tag is opnieuw ingesteld. Scan opnieuw.")
        if kiosk and (not kiosk.active or kiosk.revoked_at or kiosk.deleted_at):
            raise PermissionDenied("Deze kiosk is inmiddels ingetrokken.")
        if proof.user_id not in (None, request.user.pk):
            raise PermissionDenied("Dit bewijs is door een ander account gebruikt.")
        open_entry = (
            TimeEntry.objects.select_for_update()
            .filter(volunteer=request.user, ended_at__isnull=True)
            .first()
        )
        action = _resolve_action(proof.clock_mode, bool(open_entry))
        if action == "out" and _is_double_scan(open_entry, now):
            # Twee keer scannen leverde een registratie van 0 minuten op die
            # ook nog vanzelf goedkeurde. De registratie blijft nu lopen; het
            # bewijs is wel verbruikt en de scan staat in het auditlog.
            proof.user = request.user
            proof.consumed_at = now
            try:
                proof.save(update_fields=("user", "consumed_at"))
            except IntegrityError as exc:
                raise PermissionDenied("Je hebt dit QR-venster al gebruikt.") from exc
            ActionIdempotency.objects.create(
                user=request.user, key=idempotency_key, result_entry=open_entry
            )
            record_event(
                "clock.duplicate_ignored",
                actor=request.user,
                target=open_entry,
                details={
                    "proof": str(proof.pk),
                    "source": proof.source,
                    "seconds_after_start": int(
                        elapsed(open_entry.started_at, now).total_seconds()
                    ),
                },
            )
            return open_entry, "duplicate"
        approved_automatically = False
        if action == "in":
            workplace = qr_clock_in_location(request.user, proof, now=now)
            if workplace.pk != location.pk:
                workplace = _shared_lock(Location, workplace.pk)
                if not workplace.active:
                    workplace = location
            source = (
                TimeEntry.Source.NFC
                if proof.source == AttendanceProof.Source.NFC
                else TimeEntry.Source.QR
            )
            entry = TimeEntry.objects.create(
                volunteer=request.user,
                started_at=now,
                source=source,
                status=TimeEntry.Status.OPEN,
                start_location=workplace,
                start_proof=proof,
                assurance=_assurance_for(passkey),
                submitted_by_passkey=passkey,
                risks=["nfc_na_stilte"] if nfc_proof_may_be_stale(proof) else [],
            )
        else:
            entry = open_entry
            entry.ended_at = now
            entry.end_location = location
            entry.end_proof = proof
            apply_automatic_break(entry)
            if passkey is None:
                entry.assurance = TimeEntry.Assurance.SESSION
            if nfc_proof_may_be_stale(proof) and "nfc_na_stilte" not in entry.risks:
                entry.risks = [*entry.risks, "nfc_na_stilte"]
            # Ook voor een beheerder: een aandachtspunt gaat naar beoordeling
            # door iemand anders. Vroeger keurde een beheerder hier zijn eigen
            # registratie goed, zelfs na "niet aangetroffen" (FB-002).
            approved_automatically, extra_risks = proven_approval(entry, proof)
            entry.risks = [*entry.risks, *extra_risks]
            entry.status = (
                TimeEntry.Status.APPROVED
                if approved_automatically
                else TimeEntry.Status.PENDING
            )
            if entry.status == TimeEntry.Status.APPROVED:
                entry.approved_at = now
                entry.approved_by = None
            entry.save(
                update_fields=(
                    "ended_at",
                    "end_location",
                    "end_proof",
                    "break_minutes",
                    "assurance",
                    "risks",
                    "status",
                    "approved_by",
                    "approved_at",
                    "updated_at",
                )
            )
        try:
            proof.user = request.user
            proof.consumed_at = now
            proof.save(update_fields=("user", "consumed_at"))
        except IntegrityError as exc:
            raise PermissionDenied("Je hebt dit QR-venster al gebruikt.") from exc
        ActionIdempotency.objects.create(
            user=request.user, key=idempotency_key, result_entry=entry
        )
        record_event(
            f"clock.{action}",
            actor=request.user,
            target=entry,
            details={
                "proof": str(proof.pk),
                "source": proof.source,
                "location": location.name,
                "passkey": _passkey_id(passkey),
                "assurance": entry.assurance,
            },
        )
        if approved_automatically:
            _record_auto_approval(entry, proof)
        return entry, action


def roster_location(user, *, now=None):
    """De werkplek van de lopende of eerstvolgende dienst, of ``None``.

    Dezelfde regel voor pasjes en kiosk-QR: een dienst die nu loopt of binnen
    ``BADGE_SHIFT_LOOKAHEAD_MINUTES`` begint, op een beschikbare werkplek.
    """
    now = now or timezone.now()
    horizon = now + timedelta(minutes=settings.BADGE_SHIFT_LOOKAHEAD_MINUTES)
    shift = (
        Shift.objects.filter(
            volunteer=user,
            cancelled_at__isnull=True,
            starts_at__lte=horizon,
            ends_at__gte=now,
            location__active=True,
        )
        .select_related("location")
        .order_by("starts_at")
        .first()
    )
    return shift.location if shift else None


def qr_clock_in_location(user, proof, *, now=None):
    """Waar een inklokker via de kiosk-QR gaat werken.

    Een QR-scherm staat vaak bij de ingang. Kreeg iedereen die daar scant de
    ingang als werkplek, dan zag een presentieronde op de bar die mensen niet:
    ``_round_remaining_entries`` zoekt op ``start_location`` (W-FB-03). Net als
    bij pasjes geeft daarom het rooster de werkplek; zonder dienst blijft het
    de plek van het scherm. Het bewijs zelf houdt de plek van de scan.
    """
    if proof.source != AttendanceProof.Source.QR:
        return proof.location
    return roster_location(user, now=now) or proof.location


def badge_clock_location(user, *, now=None):
    """Waar deze persoon gaat werken.

    Het leesstation staat bij de ingang en weet dus niet waar iemand aan de
    slag gaat. Het rooster weet dat meestal wel; is er maar één werkplek, dan
    valt er niets te kiezen. Alleen als beide niets opleveren wordt er iets
    gevraagd.

    Geeft ``(werkplek, keuzes)`` terug: precies één van de twee is gevuld.
    """
    rostered = roster_location(user, now=now)
    if rostered:
        return rostered, []
    active = list(Location.objects.filter(active=True).order_by("name"))
    if len(active) == 1:
        return active[0], []
    return None, active


def _recent_badge_clock(user, now):
    """Heeft deze persoon net al geklokt?

    Een NFC-lezer vuurt bij één kaart vaak twee keer. Zonder deze grens zou de
    tweede puls meteen weer uitklokken, en staat iemand een dienst lang op nul
    minuten.
    """
    grens = now - timedelta(seconds=settings.BADGE_TAP_COOLDOWN_SECONDS)
    return (
        TimeEntry.objects.filter(volunteer=user)
        .filter(Q(started_at__gte=grens) | Q(ended_at__gte=grens))
        .exists()
    )


@serialised
def clock_with_badge(proof, *, location, now=None):
    """Klok in of uit op grond van een pasjesbewijs.

    Geen sessie en geen passkey: het leesstation heeft zich al bewezen met zijn
    apparaatsleutel en het pasje met zijn handtekening. Het bevestigingsniveau
    legt vast waarop deze registratie rust.
    """
    now = now or timezone.now()
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=proof.user_id)
        proof = (
            AttendanceProof.objects.select_for_update(of=("self",))
            .select_related("kiosk")
            .get(pk=proof.pk)
        )
        if proof.source != AttendanceProof.Source.BADGE:
            raise PermissionDenied("Dit bewijs komt niet van een pasje.")
        if not proof.usable:
            raise PermissionDenied("Deze pasjestap is verlopen of al gebruikt.")
        badge = VolunteerBadge.objects.select_for_update().get(pk=proof.badge_id)
        if (
            not user.is_active_operator or not user.is_volunteer
            or not badge.usable or badge.user_id != user.pk
            or proof.key_generation != badge.key_generation
        ):
            raise PermissionDenied("Dit pasje of account is inmiddels ingetrokken.")
        werkplek = _shared_lock(Location, location.pk)
        if not werkplek.active:
            raise PermissionDenied("Deze werkplek is niet beschikbaar.")
        kiosk = _shared_lock(Kiosk, proof.kiosk_id)
        if not kiosk.active or kiosk.revoked_at or kiosk.deleted_at:
            raise PermissionDenied("Dit leesstation is inmiddels ingetrokken.")
        open_entry = (
            TimeEntry.objects.select_for_update()
            .filter(volunteer=user, ended_at__isnull=True)
            .first()
        )
        if _recent_badge_clock(user, now):
            raise ValidationError("Je hebt net al geklokt.")
        action = _resolve_action(proof.clock_mode, bool(open_entry))
        if action == "out" and _is_double_scan(open_entry, now):
            # Zie clock_with_proof: geen registratie van 0 minuten.
            raise ValidationError(
                "Je bent net ingeklokt en blijft ingeklokt. Uitklokken kan over een minuut."
            )
        approved_automatically = False
        if action == "in":
            entry = TimeEntry.objects.create(
                volunteer=user,
                started_at=now,
                source=TimeEntry.Source.BADGE,
                status=TimeEntry.Status.OPEN,
                start_location=werkplek,
                start_proof=proof,
                assurance=TimeEntry.Assurance.BADGE,
            )
        else:
            entry = open_entry
            entry.ended_at = now
            entry.end_location = werkplek
            entry.end_proof = proof
            apply_automatic_break(entry)
            entry.assurance = TimeEntry.Assurance.BADGE
            # Beide tijden komen van een apparaat op locatie en niemand heeft
            # ze kunnen typen; dat is precies de voorwaarde waaronder een
            # registratie zonder aandachtspunt meteen goedkeurt.
            approved_automatically, extra_risks = proven_approval(entry, proof)
            entry.risks = [*entry.risks, *extra_risks]
            entry.status = (
                TimeEntry.Status.APPROVED
                if approved_automatically
                else TimeEntry.Status.PENDING
            )
            if entry.status == TimeEntry.Status.APPROVED:
                entry.approved_at = now
                entry.approved_by = None
            entry.save(
                update_fields=(
                    "ended_at",
                    "end_location",
                    "end_proof",
                    "break_minutes",
                    "assurance",
                    "risks",
                    "status",
                    "approved_by",
                    "approved_at",
                    "updated_at",
                )
            )
        proof.consumed_at = now
        proof.save(update_fields=("consumed_at",))
        record_event(
            f"clock.{action}",
            actor=user,
            target=entry,
            details={
                "proof": str(proof.pk),
                "source": proof.source,
                "location": werkplek.name,
                "badge": str(proof.badge_id),
                "assurance": entry.assurance,
            },
        )
        if approved_automatically:
            _record_auto_approval(entry, proof)
        return entry, action


@serialised
def clock_manually(
    *,
    user,
    passkey,
    expected_action,
    idempotency_key,
):
    """Start of stop de lopende teller zonder aanwezigheidsbewijs.

    Zodra één klokmoment handmatig is, blijft de registratie herkenbaar als
    aandachtspunt en kan een veilige NFC-/QR-stop hem niet automatisch
    goedkeuren.
    """
    if expected_action not in {"in", "out"}:
        raise ValidationError("De klokactie is ongeldig.")
    now = timezone.now()
    with transaction.atomic():
        prior = ActionIdempotency.objects.select_related("result_entry").filter(
            user=user,
            key=idempotency_key,
        ).first()
        if prior:
            return prior.result_entry, "idempotent"
        User.objects.select_for_update().get(pk=user.pk)
        open_entry = (
            TimeEntry.objects.select_for_update()
            .filter(volunteer=user, ended_at__isnull=True)
            .first()
        )
        action = "out" if open_entry else "in"
        if action != expected_action:
            raise ValidationError(
                "Je klokstatus is intussen gewijzigd. Vernieuw het overzicht en probeer opnieuw."
            )

        # Niemand keurt zijn eigen uren goed, ook een beheerder niet (FB-002).
        # Wel kan de app ze goedkeuren als niets opvalt
        # (manual_clock_approval): dan staat er geen mens als goedkeurder,
        # maar een systeemregel in de auditlog.
        direct_approval = False
        exceptions = []
        comparison = {}
        if action == "in":
            entry = TimeEntry.objects.create(
                volunteer=user,
                started_at=now,
                source=TimeEntry.Source.MANUAL,
                status=TimeEntry.Status.OPEN,
                risks=["handmatig_geklokt"],
                assurance=_assurance_for(passkey),
                submitted_by_passkey=passkey,
            )
        else:
            entry = open_entry
            risks = list(entry.risks)
            if "handmatig_geklokt" not in risks:
                risks.append("handmatig_geklokt")
            entry.ended_at = now
            entry.risks = risks
            apply_automatic_break(entry)
            direct_approval, exceptions, comparison = manual_clock_approval(entry)
            entry.risks = [*entry.risks, *exceptions]
            entry.status = (
                TimeEntry.Status.APPROVED
                if direct_approval
                else TimeEntry.Status.PENDING
            )
            if passkey is None:
                entry.assurance = TimeEntry.Assurance.SESSION
            entry.submitted_by_passkey = passkey
            entry.approved_by = None
            entry.approved_at = now if direct_approval else None
            entry.rejection_reason = ""
            entry.save(
                update_fields=(
                    "ended_at",
                    "risks",
                    "break_minutes",
                    "status",
                    "assurance",
                    "submitted_by_passkey",
                    "approved_by",
                    "approved_at",
                    "rejection_reason",
                    "updated_at",
                )
            )

        ActionIdempotency.objects.create(
            user=user,
            key=idempotency_key,
            result_entry=entry,
        )
        record_event(
            f"clock.manual_{action}",
            actor=user,
            target=entry,
            details={
                "passkey": _passkey_id(passkey),
                "assurance": entry.assurance,
                "approved_directly": bool(action == "out" and direct_approval),
                "exceptions": exceptions,
            },
        )
        if direct_approval:
            record_event(
                "entry.auto_approved",
                target=entry,
                system=True,
                details={
                    "rule": "handmatig_zonder_uitzondering",
                    "minutes": entry.duration_minutes,
                    "crew_median_day": (comparison.get("vandaag") or {}).get("median"),
                    "crew_median_week": (comparison.get("week") or {}).get("median"),
                },
            )
        return entry, action


def manual_interval_issues(*, user, started_at, ended_at, entry=None):
    """Alle bezwaren tegen dit tijdvak, als losse zinnen.

    Eén bron voor twee aanroepers: ``ManualEntryForm`` hangt de zinnen aan een
    veld, ``validate_manual_interval`` bundelt ze tot een uitzondering. Ze
    stonden eerder in ``forms.py`` en hier apart uitgeschreven; twee kopieën van
    dezelfde regels lopen vroeg of laat uiteen, en dan bepaalt het pad welke
    controle je krijgt in plaats van de regel zelf.

    Overlap wordt gezocht binnen de urenperiode van de registratie zélf. Werd
    daar altijd de huidige periode genomen, dan vergeleek een beheerder die een
    registratie uit een afgesloten periode corrigeert met een verzameling waar
    die registratie niet eens in zit: elke botsing met haar eigen buren bleef
    dan onzichtbaar.
    """
    issues = []
    if elapsed(started_at, ended_at) > timedelta(hours=settings.MANUAL_ENTRY_MAX_HOURS):
        issues.append(
            f"Een registratie mag maximaal {settings.MANUAL_ENTRY_MAX_HOURS:g} uur duren."
        )
    if ended_at > timezone.now() + timedelta(
        minutes=settings.MANUAL_ENTRY_FUTURE_TOLERANCE_MINUTES
    ):
        issues.append("De eindtijd mag niet in de toekomst liggen.")
    conflicts = TimeEntry.objects.filter(
        volunteer=user,
        hours_cycle=entry.hours_cycle if entry else user.current_hours_cycle,
        started_at__lt=ended_at,
    ).filter(Q(ended_at__isnull=True) | Q(ended_at__gt=started_at))
    if entry:
        conflicts = conflicts.exclude(pk=entry.pk)
    if conflicts.exists():
        issues.append("Deze tijd overlapt met een bestaande registratie.")
    return issues


def validate_manual_interval(
    *, user, started_at, ended_at, entry=None, allow_conflict=False
):
    if ended_at <= started_at:
        raise ValidationError("De eindtijd moet na de begintijd liggen.")
    issues = manual_interval_issues(
        user=user,
        started_at=started_at,
        ended_at=ended_at,
        entry=entry,
    )
    if issues and not allow_conflict:
        raise ValidationError(" ".join(issues))


@serialised
def submit_manual_entry(
    *,
    user,
    started_at,
    ended_at,
    note,
    passkey,
    entry=None,
    allow_conflict=False,
    override_reason="",
    break_minutes=None,
):
    """Sla zelf ingevoerde uren op, of werk een bestaande registratie bij.

    ``break_minutes=None`` betekent uitdrukkelijk "laat de vastgelegde pauze
    staan". Dat is niet hetzelfde als 0: een aanroeper die het pauzeveld niet
    heeft (omdat de organisatie geen pauzes gebruikt) mag een eerder
    vastgelegde pauze niet stilzwijgend wegpoetsen.
    """
    if allow_conflict and (not user.is_admin or not override_reason.strip()):
        raise PermissionDenied(
            "Alleen een beheerder kan met een vastgelegde reden een afwijking toestaan."
        )
    # Zelf ingevoerde uren gaan altijd naar beoordeling, ook die van een
    # beheerder: niemand keurt zijn eigen uren goed (FB-002).
    direct_approval = False
    now = timezone.now()
    with transaction.atomic():
        locked_user = User.objects.select_for_update().get(pk=user.pk)
        validate_manual_interval(
            user=locked_user,
            started_at=started_at,
            ended_at=ended_at,
            entry=entry,
            allow_conflict=allow_conflict,
        )
        if entry:
            entry = TimeEntry.objects.select_for_update().get(pk=entry.pk)
            if entry.volunteer_id != user.pk:
                raise PermissionDenied
            if entry.hours_cycle != locked_user.current_hours_cycle:
                raise PermissionDenied(
                    "Deze registratie hoort bij een eerdere urenperiode en kan niet meer worden aangepast."
                )
            old = {
                "started_at": entry.started_at.isoformat(),
                "ended_at": entry.ended_at.isoformat() if entry.ended_at else None,
                "break_minutes": entry.break_minutes,
                "note": entry.note,
                "status": entry.status,
                "risks": list(entry.risks),
            }
            entry.started_at = started_at
            entry.ended_at = ended_at
            if break_minutes is not None:
                entry.break_minutes = break_minutes
            entry.note = note
            # Een door de vrijwilliger bijgestelde tijd is geen geklokte tijd
            # meer. Zonder deze markering hield een via NFC of QR geregistreerde
            # registratie na het aanpassen haar schone uiterlijk -- inclusief het
            # bronlabel "QR-scherm" -- en werd zij door de bulkgoedkeuring
            # zonder aandachtspunt alsnog blind goedgekeurd.
            risks = list(entry.risks)
            if "handmatig_aangepast" not in risks:
                risks.append("handmatig_aangepast")
            entry.risks = risks
            entry.status = (
                TimeEntry.Status.APPROVED
                if direct_approval
                else TimeEntry.Status.PENDING
            )
            entry.rejection_reason = ""
            entry.approved_by = user if direct_approval else None
            entry.approved_at = now if direct_approval else None
            if passkey is None:
                entry.assurance = TimeEntry.Assurance.SESSION
            entry.submitted_by_passkey = passkey
            entry.save()
            new = {
                "started_at": started_at.isoformat(),
                "ended_at": ended_at.isoformat(),
                "break_minutes": entry.break_minutes,
                "note": note,
                "status": entry.status,
                "risks": list(entry.risks),
            }
            TimeEntryRevision.objects.create(
                entry=entry,
                changed_by=user,
                old_values=old,
                new_values=new,
                reason=override_reason.strip(),
            )
            action = "manual.updated"
        else:
            if break_minutes is None:
                # Leeg pauzeveld: dezelfde automatische aftrek als bij klokken.
                # Acht uur geklokt kostte dertig minuten, acht uur ingevoerd
                # niets (B11). Wie zelf een pauze invult -- ook 0 --, houdt die.
                from .models import PlatformSettings

                break_minutes = PlatformSettings.current().automatic_break_for(
                    TimeEntry.minutes_between(started_at, ended_at)
                )
            entry = TimeEntry.objects.create(
                volunteer=locked_user,
                started_at=started_at,
                ended_at=ended_at,
                break_minutes=break_minutes or 0,
                source=TimeEntry.Source.MANUAL,
                status=(
                    TimeEntry.Status.APPROVED
                    if direct_approval
                    else TimeEntry.Status.PENDING
                ),
                note=note,
                assurance=_assurance_for(passkey),
                submitted_by_passkey=passkey,
                approved_by=locked_user if direct_approval else None,
                approved_at=now if direct_approval else None,
            )
            action = "manual.submitted"
        record_event(
            action,
            actor=user,
            target=entry,
            details={
                "passkey": _passkey_id(passkey),
                "assurance": entry.assurance,
                "approved_directly": direct_approval,
                "override_reason": override_reason.strip(),
            },
        )
        return entry


@serialised
def record_observation(*, round_obj, volunteer, outcome, note, clock_out=False):
    now = timezone.now()
    with transaction.atomic():
        locked_round = AttendanceRound.objects.select_for_update().get(pk=round_obj.pk)
        if locked_round.completed_at:
            raise ValidationError("Deze presentieronde is al afgerond.")
        if locked_round.controller_id == volunteer.pk:
            raise ValidationError("Je kunt jezelf niet controleren.")
        if locked_round.roster_frozen_at:
            try:
                participant = AttendanceRoundParticipant.objects.get(
                    round=locked_round,
                    volunteer=volunteer,
                )
            except AttendanceRoundParticipant.DoesNotExist as exc:
                raise TimeEntry.DoesNotExist from exc
            entry = TimeEntry.objects.select_for_update().get(pk=participant.entry_id)
        else:
            entry = TimeEntry.objects.select_for_update().get(
                volunteer=volunteer,
                ended_at__isnull=True,
                start_location=locked_round.location,
            )
        if clock_out and entry.ended_at:
            raise ValidationError(
                "Deze vrijwilliger is inmiddels al uitgeklokt."
            )
        observation = AttendanceObservation.objects.create(
            round=locked_round,
            volunteer=volunteer,
            entry=entry,
            outcome=outcome,
            note=note,
        )
        had_risks_before_check = bool(entry.risks)
        if outcome == AttendanceObservation.Outcome.NOT_FOUND:
            risks = list(entry.risks)
            if "niet_aangetroffen" not in risks:
                risks.append("niet_aangetroffen")
                entry.risks = risks
                update_fields = ["risks", "updated_at"]
                if entry.ended_at and entry.status == TimeEntry.Status.APPROVED:
                    entry.status = TimeEntry.Status.PENDING
                    entry.approved_by = None
                    entry.approved_at = None
                    update_fields.extend(("status", "approved_by", "approved_at"))
                entry.save(update_fields=update_fields, financial_actor=locked_round.controller,
                           financial_reason="Niet aangetroffen bij een late aanwezigheidscontrole")
        if clock_out:
            entry.ended_at = now
            apply_automatic_break(entry)
            direct_approval = bool(
                locked_round.controller.is_admin
                and locked_round.controller_id != entry.volunteer_id
                and outcome != AttendanceObservation.Outcome.NOT_FOUND
                and not had_risks_before_check
            )
            entry.status = (
                TimeEntry.Status.APPROVED
                if direct_approval
                else TimeEntry.Status.PENDING
            )
            entry.approved_by = locked_round.controller if direct_approval else None
            entry.approved_at = now if direct_approval else None
            risks = list(entry.risks)
            if "uitgeklokt_door_controleur" not in risks:
                risks.append("uitgeklokt_door_controleur")
            entry.risks = risks
            entry.end_location = locked_round.location
            entry.save(
                update_fields=(
                    "ended_at",
                    "status",
                    "risks",
                    "break_minutes",
                    "end_location",
                    "approved_by",
                    "approved_at",
                    "updated_at",
                )
            )
        record_event(
            "attendance.observed",
            actor=locked_round.controller,
            target=observation,
            details={
                "outcome": outcome,
                "location": locked_round.location.name,
                "clock_out": clock_out,
                "approved_directly": bool(
                    clock_out and entry.status == TimeEntry.Status.APPROVED
                ),
            },
        )
        return observation


@serialised
def admin_clock_out(*, entry_id, actor, reason):
    """Een beheerder klokt iemand uit die dat zelf vergat.

    Zonder deze actie kon een beheerder iemand niet blokkeren of de
    oefenmodus niet starten zolang die persoon ingeklokt stond. De uren gaan
    altijd ter beoordeling, met de reden en wie het deed in het auditlog.
    """
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("Geef een reden.")
    now = timezone.now()
    entry = TimeEntry.objects.select_for_update().get(pk=entry_id)
    if entry.ended_at:
        raise ValueError("Deze persoon is al uitgeklokt.")
    entry.ended_at = now
    apply_automatic_break(entry)
    entry.status = TimeEntry.Status.PENDING
    entry.approved_by = None
    entry.approved_at = None
    risks = list(entry.risks)
    if "uitgeklokt_door_beheer" not in risks:
        risks.append("uitgeklokt_door_beheer")
    entry.risks = risks
    entry.save(
        update_fields=(
            "ended_at",
            "status",
            "risks",
            "break_minutes",
            "approved_by",
            "approved_at",
            "updated_at",
        )
    )
    record_event(
        "entry.admin_clocked_out",
        actor=actor,
        target=entry,
        details={"reason": reason[:300], "volunteer": entry.volunteer.get_full_name()},
    )
    return entry


@serialised
def auto_close_stale_entries(now=None):
    now = now or timezone.now()
    cutoff = now - timedelta(hours=settings.AUTO_CLOSE_HOURS)
    count = 0
    for entry_id in TimeEntry.objects.filter(
        ended_at__isnull=True, started_at__lte=cutoff
    ).values_list("pk", flat=True):
        with transaction.atomic():
            entry = TimeEntry.objects.select_for_update().filter(
                pk=entry_id, ended_at__isnull=True
            ).first()
            if not entry:
                continue
            entry.ended_at = to_utc(entry.started_at) + timedelta(hours=settings.AUTO_CLOSE_HOURS)
            apply_automatic_break(entry)
            entry.status = TimeEntry.Status.PENDING
            entry.auto_closed = True
            risks = list(entry.risks)
            if "automatisch_afgesloten" not in risks:
                risks.append("automatisch_afgesloten")
            entry.risks = risks
            entry.save(
                update_fields=(
                    "ended_at",
                    "break_minutes",
                    "status",
                    "auto_closed",
                    "risks",
                    "updated_at",
                )
            )
            record_event("clock.auto_closed", target=entry, details={"cutoff": cutoff.isoformat()})
            _notify_auto_closed(entry)
            count += 1
    return count


def _notify_auto_closed(entry):
    """Tell the volunteer their registration was closed for them.

    Without this message someone only finds out when the hours turn out lower
    than expected. The link opens the registration so they can correct the end
    time; a correction goes to review like any other change.
    """
    from django.urls import reverse

    from .models import Notification
    from .push import notify
    from .timeutils import format_datetime

    notify(
        entry.volunteer,
        kind=Notification.Kind.AUTO_CLOSED,
        title="Je bent automatisch uitgeklokt",
        body=(
            f"Je registratie van {format_datetime(entry.started_at)} stond na "
            f"{settings.AUTO_CLOSE_HOURS} uur nog open en is afgesloten. Klopt de "
            "eindtijd niet? Pas hem aan; een beheerder beoordeelt de registratie."
        ),
        url=reverse("manual_entry_edit", args=[entry.pk]),
    )


def remind_long_running_entries(now=None):
    """Waarschuw wie al lang ingeklokt staat.

    De automatische afsluiting na AUTO_CLOSE_HOURS stuurt een registratie
    altijd naar beoordeling. Deze herinnering is bedoeld om dat te voorkomen:
    hij komt eerder en vraagt of iemand nog aan het werk is.
    """
    from .models import Notification
    from .push import notify

    hours = settings.CLOCK_REMINDER_HOURS
    if not hours:
        return 0
    now = now or timezone.now()
    cutoff = now - timedelta(hours=hours)
    reminded = 0
    for entry in TimeEntry.objects.filter(
        ended_at__isnull=True, started_at__lte=cutoff
    ).select_related("volunteer"):
        # Eén herinnering per registratie: opnieuw sturen zou iemand die zijn
        # telefoon in de zak heeft de hele avond blijven porren.
        already = Notification.objects.filter(
            user_id=entry.volunteer_id,
            kind=Notification.Kind.STILL_CLOCKED_IN,
            created_at__gte=entry.started_at,
        ).exists()
        if already:
            continue
        notify(
            entry.volunteer,
            kind=Notification.Kind.STILL_CLOCKED_IN,
            title="Ben je nog aan het werk?",
            body=(
                f"Je staat al {entry.duration_label} ingeklokt. Vergeet niet uit "
                "te klokken, anders wordt de registratie automatisch afgesloten "
                "en beoordeeld."
            ),
        )
        reminded += 1
    return reminded


def cleanup_read_notifications(now=None):
    """Ruim gelezen meldingen op.

    Meldingen zijn een hulpmiddel, geen administratie: de urenregistratie en
    het auditlog zijn de bron. Zonder opruiming zou deze tabel oneindig
    groeien, want het bewaarbeleid dekt haar niet.
    """
    days = settings.NOTIFICATION_RETENTION_DAYS
    if not days:
        return 0
    from .models import Notification

    cutoff = (now or timezone.now()) - timedelta(days=days)
    deleted, _ = Notification.objects.filter(
        read_at__isnull=False, read_at__lt=cutoff
    ).delete()
    # Ook nooit gelezen meldingen verlopen; anders blijft een verlaten account
    # ze eeuwig meedragen.
    stale, _ = Notification.objects.filter(
        read_at__isnull=True, created_at__lt=cutoff
    ).delete()
    return deleted + stale


def cleanup_expired_action_keys(now=None):
    """Remove short-lived retry keys without touching the resulting entries."""
    now = now or timezone.now()
    cutoff = now - timedelta(hours=24)
    deleted, _ = ActionIdempotency.objects.filter(created_at__lt=cutoff).delete()
    return deleted
