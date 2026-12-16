"""Het hash-gekoppelde auditlog: schrijven, controleren en verankeren.

Elke gebeurtenis bevat de hash van haar voorganger. Dat maakt een losse
wijziging zichtbaar, maar twee dingen kon de keten op zichzelf niet zien
(FB-003, audit van 8 oktober 2026):

* een gewijzigd tijdstip: tot hashversie 2 zaten ``occurred_at`` en
  ``sequence`` niet in de hash;
* het weghalen van de laatste gebeurtenissen: wat overblijft is nog steeds een
  geldige keten. Daarvoor is een ankerpunt buiten de database nodig — het
  ketenhoofd dat de worker na elke geslaagde controle in een los bestand
  vastlegt (``AUDIT_CHECKPOINT_PATH``). Een latere controle die een korter of
  ander hoofd vindt, slaat alarm.
"""

import hashlib
import logging
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from .locking import serialised
from .middleware import current_request, request_ip
from .models import AuditChainAnchor, AuditEvent

logger = logging.getLogger(__name__)

AUDIT_CHAIN_LOCK = 734822
CURRENT_HASH_VERSION = 2


class AuditChainError(Exception):
    """De keten of haar ankerpunt klopt niet."""


def canonical_moment(value):
    """Een tijdstip zoals het in de hash staat: UTC, altijd met microseconden."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def event_hash_for(
    *,
    version,
    previous,
    action,
    actor_id,
    target_type,
    target_id,
    details,
    sequence=None,
    occurred_at=None,
):
    body = {
        "previous": previous,
        "action": action,
        "actor": actor_id,
        "target_type": target_type,
        "target_id": target_id,
        "details": details,
    }
    if version >= 2:
        # Versie 2 dekt ook de ketenpositie en het tijdstip. Een verschoven
        # tijdstip viel in versie 1 niet op.
        body["v"] = 2
        body["sequence"] = sequence
        body["occurred_at"] = canonical_moment(occurred_at)
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def expected_hash(event, previous):
    return event_hash_for(
        version=event.hash_version,
        previous=previous,
        action=event.action,
        actor_id=event.actor_id,
        target_type=event.target_type,
        target_id=event.target_id,
        details=event.details,
        sequence=event.sequence,
        occurred_at=event.occurred_at,
    )


@serialised
def record_event(action, *, actor=None, target=None, details=None, system=False):
    """Leg een gebeurtenis vast in de keten.

    ``system=True`` markeert een gebeurtenis die de app zelf veroorzaakt, zoals
    een automatische goedkeuring: er is dan geen actor, ook niet wanneer de
    gebeurtenis binnen het verzoek van een gebruiker ontstaat.
    """
    request = current_request.get()
    if system:
        actor = None
    elif actor is None and request is not None:
        request_user = getattr(request, "user", None)
        actor = request_user if getattr(request_user, "is_authenticated", False) else None
    ip_address = None
    user_agent = ""
    if request is not None:
        if settings.AUDIT_STORE_IP:
            ip_address = request_ip(request)
        if settings.AUDIT_STORE_USER_AGENT:
            user_agent = request.META.get("HTTP_USER_AGENT", "")[:300]
    target_type = target._meta.label_lower if target is not None else ""
    target_id = str(target.pk) if target is not None else ""
    payload = details or {}
    with transaction.atomic():
        if connection.vendor == "postgresql":
            # Serialise the hash-chain head, including the empty-table case.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [AUDIT_CHAIN_LOCK])
        # Geen SELECT ... FOR UPDATE: dat vraagt UPDATE-rechten op de tabel, en
        # die heeft de applicatierol bewust niet. De advisory lock hierboven
        # serialiseert het ketenhoofd al.
        previous = AuditEvent.objects.order_by("-sequence").first()
        if previous:
            previous_hash = previous.event_hash
            sequence = previous.sequence + 1
        else:
            anchor = AuditChainAnchor.objects.filter(pk=1).first()
            previous_hash = anchor.previous_hash if anchor else ""
            sequence = (anchor.last_sequence if anchor else 0) + 1
        # Het tijdstip wordt hier gezet en niet door de database, want het
        # hoort in de hash. Via JSON-serialisatie en terug uit PostgreSQL komt
        # exact dezelfde microseconde terug.
        occurred_at = timezone.now()
        event_hash = event_hash_for(
            version=CURRENT_HASH_VERSION,
            previous=previous_hash,
            action=action,
            actor_id=getattr(actor, "pk", None),
            target_type=target_type,
            target_id=target_id,
            details=payload,
            sequence=sequence,
            occurred_at=occurred_at,
        )
        return AuditEvent.objects.create(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            ip_address=ip_address,
            user_agent=user_agent,
            details=payload,
            event_hash=event_hash,
            previous_hash=previous_hash,
            sequence=sequence,
            occurred_at=occurred_at,
            hash_version=CURRENT_HASH_VERSION,
        )


@dataclass
class ChainHead:
    sequence: int
    event_hash: str
    stored: int
    pruned: int
    unsealed_v1: int = 0


def _v1_seal_digest(events):
    digest = hashlib.sha256()
    for sequence, occurred_at in events:
        digest.update(f"{sequence}|{canonical_moment(occurred_at)}\n".encode())
    return digest.hexdigest()


def _check_v1_seal(seal_event, v1_moments):
    """Controleer de tijdstippen van regels van vóór hashversie 2.

    Die regels kunnen niet worden herschreven — de keten is append-only — dus
    de migratie naar versie 2 heeft hun ketenpositie en tijdstip per blok in
    één verzegelende gebeurtenis vastgelegd. Een blok dat de bewaartermijn deels
    heeft weggesnoeid is niet meer na te rekenen; dat telt als onverzegeld.
    """
    details = seal_event.details or {}
    first = int(details.get("v1_first_sequence", 0))
    size = int(details.get("chunk_size", 0)) or 1
    digests = list(details.get("chunk_digests", []))
    unchecked = 0
    by_chunk = {}
    for sequence, occurred_at in v1_moments:
        by_chunk.setdefault((sequence - first) // size, []).append((sequence, occurred_at))
    for index, rows in by_chunk.items():
        start = first + index * size
        end = min(start + size - 1, int(details.get("v1_last_sequence", start + size - 1)))
        complete = len(rows) == end - start + 1 and rows[0][0] == start
        if not complete or index >= len(digests):
            unchecked += len(rows)
            continue
        if _v1_seal_digest(rows) != digests[index]:
            raise AuditChainError(
                f"Tijdstip van een gebeurtenis tussen positie {start} en {end} is gewijzigd."
            )
    return unchecked


def verify_chain():
    """Loop de keten na vanaf het anker; geef het ketenhoofd terug.

    Controleert per gebeurtenis de hash (inclusief tijdstip en positie vanaf
    versie 2), de koppeling met de voorganger en dat de posities aaneensluiten.
    Een regel van versie 1 ná een regel van versie 2 is een downgrade en dus
    een breuk.
    """
    anchor = AuditChainAnchor.objects.filter(pk=1).first()
    previous = anchor.previous_hash if anchor else ""
    expected_sequence = (anchor.last_sequence if anchor else 0) + 1
    pruned = anchor.pruned_count if anchor else 0
    head_sequence = expected_sequence - 1
    head_hash = previous
    count = 0
    seen_v2 = False
    v1_moments = []
    unsealed = 0
    for event in AuditEvent.objects.order_by("sequence").iterator(chunk_size=2000):
        if event.sequence != expected_sequence:
            raise AuditChainError(
                f"Auditketen ongeldig: positie {expected_sequence} ontbreekt "
                f"(gevonden {event.sequence}, gebeurtenis {event.pk})."
            )
        if event.hash_version < 2 and seen_v2:
            raise AuditChainError(
                f"Auditketen ongeldig bij gebeurtenis {event.pk}: oude hashversie na versie 2."
            )
        if event.previous_hash != previous or event.event_hash != expected_hash(event, previous):
            raise AuditChainError(f"Auditketen ongeldig bij gebeurtenis {event.pk}.")
        if event.hash_version < 2:
            v1_moments.append((event.sequence, event.occurred_at))
        else:
            if not seen_v2 and v1_moments:
                if event.action != "audit.chain_upgraded":
                    raise AuditChainError(
                        "Auditketen ongeldig: de overgang naar hashversie 2 is niet verzegeld."
                    )
                unsealed = _check_v1_seal(event, v1_moments)
            seen_v2 = True
        previous = event.event_hash
        head_sequence = event.sequence
        head_hash = event.event_hash
        expected_sequence += 1
        count += 1
    if v1_moments and not seen_v2:
        unsealed = len(v1_moments)
    return ChainHead(
        sequence=head_sequence,
        event_hash=head_hash,
        stored=count,
        pruned=pruned,
        unsealed_v1=unsealed,
    )


# --- Het externe ankerpunt ----------------------------------------------------


# ``AUDIT_CHECKPOINT_PATH=bucket:audit/checkpoint.json`` legt het ankerpunt in
# de bucket van de foto's (Railway): een bestand in /tmp overleeft geen
# herstart, en de database zelf is precies wat het anker moet controleren.
BUCKET_PREFIX = "bucket:"


@dataclass(frozen=True)
class BucketCheckpoint:
    key: str

    def __str__(self):
        return f"{BUCKET_PREFIX}{self.key}"


def checkpoint_path(value=None):
    value = getattr(settings, "AUDIT_CHECKPOINT_PATH", "") if value is None else value
    if not value:
        return None
    if value.startswith(BUCKET_PREFIX):
        return BucketCheckpoint(value[len(BUCKET_PREFIX):])
    return Path(value)


def _bucket_errors():
    from botocore.exceptions import BotoCoreError, ClientError

    return (BotoCoreError, ClientError)


def _read_checkpoint(path):
    if isinstance(path, BucketCheckpoint):
        from . import media_store

        try:
            raw = media_store.read_bytes(path.key)
        except _bucket_errors() as exc:
            # De bucket is even niet bereikbaar: dat is geen breuk in de
            # keten. Deze ronde zonder anker; de volgende probeert het weer.
            logger.warning("Ankerpunt in de bucket niet bereikbaar: %s", exc.__class__.__name__)
            return None
        return None if raw is None else raw.decode("utf-8")
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8")


def load_checkpoint(path=None):
    path = path or checkpoint_path()
    if path is None:
        return None
    text = _read_checkpoint(path)
    if text is None:
        return None
    try:
        data = json.loads(text)
        return {"sequence": int(data["sequence"]), "hash": str(data["hash"])}
    except (ValueError, KeyError, TypeError) as exc:
        raise AuditChainError(f"Het ankerpunt in {path} is onleesbaar: {exc}") from exc


def compare_with_checkpoint(head, checkpoint):
    """Het hoofd van nu tegenover het hoofd dat eerder is vastgelegd.

    Het hoofd mag alleen groeien. Staat de vastgelegde positie er nog, dan moet
    haar hash gelijk zijn; is zij volgens de bewaartermijn weggesnoeid, dan moet
    het anker minstens zo ver staan.
    """
    if checkpoint is None:
        return
    if head.sequence < checkpoint["sequence"]:
        newer = AuditEvent.objects.filter(sequence=checkpoint["sequence"]).first()
        if newer is not None and newer.event_hash == checkpoint["hash"]:
            # Een andere worker (tijdens een uitrol) zag al een nieuwer hoofd;
            # die positie staat er gewoon, dus er is niets ingekort.
            return
        raise AuditChainError(
            f"Auditketen ingekort: het vastgelegde hoofd stond op positie "
            f"{checkpoint['sequence']}, nu op {head.sequence}."
        )
    event = AuditEvent.objects.filter(sequence=checkpoint["sequence"]).first()
    if event is not None:
        if event.event_hash != checkpoint["hash"]:
            raise AuditChainError(
                f"Auditketen herschreven: positie {checkpoint['sequence']} heeft een "
                "andere hash dan bij de vorige controle."
            )
        return
    anchor = AuditChainAnchor.objects.filter(pk=1).first()
    if anchor is None or anchor.last_sequence < checkpoint["sequence"]:
        raise AuditChainError(
            f"Auditketen ingekort: positie {checkpoint['sequence']} ontbreekt zonder "
            "dat de bewaartermijn haar heeft gesnoeid."
        )
    if anchor.last_sequence == checkpoint["sequence"] and anchor.previous_hash != checkpoint["hash"]:
        raise AuditChainError("Auditketen herschreven: het anker past niet bij het vastgelegde hoofd.")


def write_checkpoint(head, path=None):
    path = path or checkpoint_path()
    if path is None:
        return False
    payload = {
        "sequence": head.sequence,
        "hash": head.event_hash,
        "stored": head.stored,
        "pruned": head.pruned,
        "verified_at": timezone.now().isoformat(),
    }
    if isinstance(path, BucketCheckpoint):
        from . import media_store

        # Twee workers tegelijk (tijdens een uitrol): het anker gaat nooit
        # terug naar een ouder hoofd.
        current = load_checkpoint(path)
        if current is not None and current["sequence"] > head.sequence:
            return False
        try:
            # Eén PUT vervangt het object in zijn geheel; half geschreven kan niet.
            media_store.write_bytes(path.key, json.dumps(payload, sort_keys=True).encode())
        except _bucket_errors() as exc:
            logger.warning("Ankerpunt in de bucket niet bij te werken: %s", exc.__class__.__name__)
            return False
        return True
    # Atomair vervangen: een half geschreven ankerpunt zou de volgende
    # controle laten falen op iets wat geen manipulatie is.
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".checkpoint-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return True


def database_role_is_privileged():
    """Verbindt de app als superuser of als eigenaar van de audittabel?

    Dan beschermen de triggers niets: die rol kan ze uitschakelen.
    """
    if connection.vendor != "postgresql":
        return False
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT r.rolsuper OR pg_has_role(current_user, c.relowner, 'USAGE') "
            "FROM pg_roles r, pg_class c "
            "WHERE r.rolname = current_user AND c.relname = 'uren_auditevent'"
        )
        row = cursor.fetchone()
    return bool(row and row[0])
