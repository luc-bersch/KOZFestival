"""Append-only-regels zijn niet meer te wissen met alleen een sessievlag (S-4).

Tot nu toe liet ``uren_prevent_immutable_change`` een DELETE door zodra de
transactie ``SET LOCAL feestbouwers.retention_cleanup = 'on'`` had gezet. Die
vlag kan iedereen zetten, ook de applicatierol. Wie de credentials van de app
had, kon daarmee urencorrecties, controles en grootboekregels van gisteren
laten verdwijnen.

De vlag blijft het signaal dat een opschoning bedoeld is: een losse DELETE of
een cascade weigert de database nog steeds. Maar de vlag alleen is niet meer
genoeg. De database controleert nu per regel zelf of die weg mag:

* ``uren_timeentryrevision`` en ``uren_attendanceobservation``: de regel zelf
  is minstens 364 dagen oud, of hoort bij een oefenregistratie;
* ``uren_creditentry`` en ``uren_financialpolicyversion``: de regel zelf is
  minstens 364 dagen oud.

"Oud" gaat over het eigen tijdstip van de regel (``created_at`` of
``checked_at``). Dat tijdstip is niet te wijzigen, want UPDATE blijft
geweigerd. ``ended_at`` van een registratie kan de app wel wijzigen; daarom
telt dat hier niet. De ondergrens van 364 dagen staat in de database, net als
bij ``uren_prune_audit_prefix`` (migratie 0050).

Of een registratie een oefening is, legt ``practice`` vast bij het aanmaken.
Een nieuwe trigger houdt dat veld daarna vast, zodat niemand een echte
registratie tot oefening kan maken om haar geschiedenis te wissen.

Veilig voor een draaiende installatie: er wordt geen regel gewijzigd of
verwijderd en alles staat in één transactie. Terugdraaien zet de triggers van
migratie 0021/0045 terug.
"""

from django.db import migrations

TABLES = {
    # tabel: (trigger, functie)
    "uren_timeentryrevision": ("uren_revision_append_only", "uren_entry_history_guard"),
    "uren_attendanceobservation": ("uren_observation_append_only", "uren_entry_history_guard"),
    "uren_creditentry": ("uren_credit_append_only", "uren_ledger_guard"),
    "uren_financialpolicyversion": ("uren_policy_append_only", "uren_ledger_guard"),
}

GUARDS = """
CREATE OR REPLACE FUNCTION uren_entry_history_guard()
RETURNS trigger AS $$
DECLARE
    moment timestamptz;
BEGIN
    IF TG_OP = 'DELETE'
       AND current_setting('feestbouwers.retention_cleanup', true) = 'on'
    THEN
        IF TG_TABLE_NAME = 'uren_attendanceobservation' THEN
            moment := OLD.checked_at;
        ELSE
            moment := OLD.created_at;
        END IF;
        IF moment < clock_timestamp() - interval '364 days' THEN
            RETURN OLD;
        END IF;
        IF EXISTS (
            SELECT 1 FROM public.uren_timeentry
             WHERE id = OLD.entry_id AND practice
        ) THEN
            RETURN OLD;
        END IF;
        RAISE EXCEPTION 'append-only record is younger than a year and not part of a practice run';
    END IF;
    RAISE EXCEPTION 'append-only record cannot be changed';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION uren_ledger_guard()
RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE'
       AND current_setting('feestbouwers.retention_cleanup', true) = 'on'
    THEN
        IF OLD.created_at < clock_timestamp() - interval '364 days' THEN
            RETURN OLD;
        END IF;
        RAISE EXCEPTION 'append-only record is younger than a year';
    END IF;
    RAISE EXCEPTION 'append-only record cannot be changed';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION uren_practice_is_fixed()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'whether a registration is practice is fixed when it is created';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS uren_timeentry_practice_fixed ON uren_timeentry;
CREATE TRIGGER uren_timeentry_practice_fixed
BEFORE UPDATE ON uren_timeentry
FOR EACH ROW
WHEN (OLD.practice IS DISTINCT FROM NEW.practice)
EXECUTE FUNCTION uren_practice_is_fixed();

-- Geen tabel gebruikt de oude functie nog; maak haar weer streng, zodat ze
-- nergens per ongeluk de vlag alleen laat volstaan.
CREATE OR REPLACE FUNCTION uren_prevent_immutable_change()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'append-only record cannot be changed';
END;
$$ LANGUAGE plpgsql;
"""

OLD_FUNCTION = """
CREATE OR REPLACE FUNCTION uren_prevent_immutable_change()
RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE'
       AND current_setting('feestbouwers.retention_cleanup', true) = 'on'
    THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'append-only record cannot be changed';
END;
$$ LANGUAGE plpgsql;
"""


def _retrigger(function_for):
    statements = []
    for table, (trigger, function) in TABLES.items():
        statements.append(f"DROP TRIGGER IF EXISTS {trigger} ON {table};")
        statements.append(
            f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function_for(function)}();"
        )
    return "\n".join(statements)


def install(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(GUARDS)
    schema_editor.execute(_retrigger(lambda function: function))


def uninstall(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(OLD_FUNCTION)
    schema_editor.execute(_retrigger(lambda function: "uren_prevent_immutable_change"))
    schema_editor.execute(
        """
        DROP TRIGGER IF EXISTS uren_timeentry_practice_fixed ON uren_timeentry;
        DROP FUNCTION IF EXISTS uren_practice_is_fixed();
        DROP FUNCTION IF EXISTS uren_entry_history_guard();
        DROP FUNCTION IF EXISTS uren_ledger_guard();
        """
    )


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0058_poster_tekst"),
    ]

    operations = [
        migrations.RunPython(install, uninstall),
    ]
