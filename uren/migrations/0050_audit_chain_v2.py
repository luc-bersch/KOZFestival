"""Auditketen bestand tegen tijdstipwijziging en tail-truncatie (FB-003).

1. ``hash_version``: bestaande regels blijven versie 1 en worden niet
   herschreven — de keten is append-only en hun hashes moeten blijven kloppen.
   Nieuwe regels zijn versie 2, met ketenpositie en tijdstip in de hash.
2. Een verzegeling: als er regels van versie 1 zijn, komt er één gebeurtenis
   ``audit.chain_upgraded`` bij met per blok van 500 posities een SHA-256 over
   (positie, tijdstip). Zo zijn ook de tijdstippen van vóór deze migratie
   voortaan te controleren, zonder één bestaande regel aan te raken.
3. Databasewachters (alleen PostgreSQL):
   * auditregels zijn alleen nog te verwijderen via de SECURITY
     DEFINER-functie ``uren_prune_audit_prefix``; de sessievlag
     ``feestbouwers.retention_cleanup`` werkt voor deze tabel niet meer;
   * die functie snoeit uitsluitend een prefix van minstens een jaar oud en
     verzet het anker in dezelfde handeling;
   * een DELETE die geen prefix is, wordt na afloop alsnog geweigerd;
   * het anker beweegt alleen via die functie.

Veilig voor een draaiende installatie: er wordt geen bestaande auditregel
gewijzigd of verwijderd, de nieuwe kolom krijgt een vaste default (geen
herschrijving van de tabel in PostgreSQL 11+), en alles staat in één transactie.
Terugdraaien herstelt de wachters van migratie 0021 en laat de
verzegelingsgebeurtenis staan; die is gewoon een geldige schakel.
"""

import hashlib
import json
from datetime import timezone as dt_timezone

import django.utils.timezone
from django.db import migrations, models

CHUNK = 500
AUDIT_CHAIN_LOCK = 734822


def _moment(value):
    return value.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def seal_version_one(apps, schema_editor):
    Event = apps.get_model("uren", "AuditEvent")
    Anchor = apps.get_model("uren", "AuditChainAnchor")
    connection = schema_editor.connection
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [AUDIT_CHAIN_LOCK])
    rows = list(
        Event.objects.filter(hash_version=1)
        .order_by("sequence")
        .values_list("sequence", "occurred_at")
    )
    if not rows:
        return
    first, last = rows[0][0], rows[-1][0]
    digests = []
    for row_sequence, occurred_at in rows:
        index = (row_sequence - first) // CHUNK
        while len(digests) <= index:
            digests.append(hashlib.sha256())
        digests[index].update(f"{row_sequence}|{_moment(occurred_at)}\n".encode())
    details = {
        "reason": "Hashversie 2 neemt ketenpositie en tijdstip op; deze regel verzegelt de tijdstippen van de bestaande regels.",
        "v1_first_sequence": first,
        "v1_last_sequence": last,
        "v1_count": len(rows),
        "chunk_size": CHUNK,
        "chunk_digests": [digest.hexdigest() for digest in digests],
    }
    head = Event.objects.order_by("-sequence").first()
    if head is not None:
        previous, sequence = head.event_hash, head.sequence + 1
    else:  # pragma: no cover - er zijn hierboven regels gevonden
        anchor = Anchor.objects.filter(pk=1).first()
        previous = anchor.previous_hash if anchor else ""
        sequence = (anchor.last_sequence if anchor else 0) + 1
    occurred_at = django.utils.timezone.now()
    body = json.dumps(
        {
            "v": 2,
            "previous": previous,
            "sequence": sequence,
            "occurred_at": _moment(occurred_at),
            "action": "audit.chain_upgraded",
            "actor": None,
            "target_type": "",
            "target_id": "",
            "details": details,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    Event.objects.create(
        action="audit.chain_upgraded",
        details=details,
        event_hash=hashlib.sha256(body.encode()).hexdigest(),
        previous_hash=previous,
        sequence=sequence,
        occurred_at=occurred_at,
        hash_version=2,
    )


GUARDS = """
CREATE OR REPLACE FUNCTION uren_audit_guard()
RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE'
       AND current_setting('feestbouwers.audit_prune', true) = 'on'
    THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'audit events are append-only; retention prunes through uren_prune_audit_prefix';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS uren_audit_append_only ON uren_auditevent;
CREATE TRIGGER uren_audit_append_only
BEFORE UPDATE OR DELETE ON uren_auditevent
FOR EACH ROW EXECUTE FUNCTION uren_audit_guard();

CREATE OR REPLACE FUNCTION uren_audit_prefix_only()
RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM removed
        WHERE removed.sequence > (SELECT min(sequence) FROM uren_auditevent)
    ) THEN
        RAISE EXCEPTION 'only a prefix of the audit chain can be removed';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER uren_audit_prefix_only
AFTER DELETE ON uren_auditevent
REFERENCING OLD TABLE AS removed
FOR EACH STATEMENT EXECUTE FUNCTION uren_audit_prefix_only();

CREATE OR REPLACE FUNCTION uren_audit_anchor_guard()
RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'DELETE'
       AND current_setting('feestbouwers.audit_prune', true) = 'on'
    THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'the audit chain anchor only moves through uren_prune_audit_prefix';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER uren_audit_anchor_guard
BEFORE INSERT OR UPDATE OR DELETE ON uren_auditchainanchor
FOR EACH ROW EXECUTE FUNCTION uren_audit_anchor_guard();

CREATE OR REPLACE FUNCTION uren_prune_audit_prefix(p_cutoff timestamptz)
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    last_seq bigint;
    last_hash text;
    last_at timestamptz;
    removed_count bigint;
BEGIN
    -- De ondergrens staat in de database en niet in de app: wie alleen de
    -- rechten van de applicatie heeft, kan hiermee niets recents wissen.
    IF p_cutoff IS NULL OR p_cutoff > clock_timestamp() - interval '364 days' THEN
        RAISE EXCEPTION 'audit retention cutoff must lie at least a year in the past';
    END IF;
    PERFORM pg_advisory_xact_lock(734822);
    SELECT sequence, event_hash, occurred_at
      INTO last_seq, last_hash, last_at
      FROM public.uren_auditevent
     WHERE occurred_at < p_cutoff
     ORDER BY sequence DESC
     LIMIT 1;
    IF last_seq IS NULL THEN
        RETURN 0;
    END IF;
    PERFORM set_config('feestbouwers.audit_prune', 'on', true);
    DELETE FROM public.uren_auditevent WHERE sequence <= last_seq;
    GET DIAGNOSTICS removed_count = ROW_COUNT;
    INSERT INTO public.uren_auditchainanchor
        (id, previous_hash, pruned_count, pruned_through_at, last_sequence, updated_at)
    VALUES (1, last_hash, removed_count, last_at, last_seq, now())
    ON CONFLICT (id) DO UPDATE SET
        previous_hash = EXCLUDED.previous_hash,
        pruned_count = public.uren_auditchainanchor.pruned_count + EXCLUDED.pruned_count,
        pruned_through_at = EXCLUDED.pruned_through_at,
        last_sequence = EXCLUDED.last_sequence,
        updated_at = EXCLUDED.updated_at;
    PERFORM set_config('feestbouwers.audit_prune', 'off', true);
    RETURN removed_count;
END;
$$;

REVOKE ALL ON FUNCTION uren_prune_audit_prefix(timestamptz) FROM PUBLIC;
"""

UNGUARD = """
DROP FUNCTION IF EXISTS uren_prune_audit_prefix(timestamptz);
DROP TRIGGER IF EXISTS uren_audit_anchor_guard ON uren_auditchainanchor;
DROP FUNCTION IF EXISTS uren_audit_anchor_guard();
DROP TRIGGER IF EXISTS uren_audit_prefix_only ON uren_auditevent;
DROP FUNCTION IF EXISTS uren_audit_prefix_only();
DROP TRIGGER IF EXISTS uren_audit_append_only ON uren_auditevent;
CREATE TRIGGER uren_audit_append_only
BEFORE UPDATE OR DELETE ON uren_auditevent
FOR EACH ROW EXECUTE FUNCTION uren_prevent_immutable_change();
DROP FUNCTION IF EXISTS uren_audit_guard();
"""


def install_guards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(GUARDS)


def remove_guards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(UNGUARD)


class Migration(migrations.Migration):

    dependencies = [
        ("uren", "0049_payout_file_download"),
    ]

    operations = [
        # Eerst met default 1, zodat elke bestaande regel als versie 1 telt.
        migrations.AddField(
            model_name="auditevent",
            name="hash_version",
            field=models.PositiveSmallIntegerField(default=1, editable=False),
        ),
        migrations.AlterField(
            model_name="auditevent",
            name="hash_version",
            field=models.PositiveSmallIntegerField(default=2, editable=False),
        ),
        migrations.AlterField(
            model_name="auditevent",
            name="occurred_at",
            field=models.DateTimeField(db_index=True, default=django.utils.timezone.now),
        ),
        migrations.AddField(
            model_name="workerheartbeat",
            name="last_audit_check_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="workerheartbeat",
            name="audit_error",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.RunPython(seal_version_one, migrations.RunPython.noop),
        migrations.RunPython(install_guards, remove_guards),
    ]
