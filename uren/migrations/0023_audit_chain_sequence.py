from django.db import migrations, models


def backfill_sequence(apps, schema_editor):
    """Assign a monotonic chain sequence to any pre-existing audit events.

    Ordering follows the original ``(occurred_at, id)`` reconstruction order so
    an already recorded chain keeps verifying. The append-only PostgreSQL
    trigger is briefly disabled for this one-off backfill; SQLite has no such
    trigger.
    """

    connection = schema_editor.connection
    is_postgresql = connection.vendor == "postgresql"
    with connection.cursor() as cursor:
        if is_postgresql:
            cursor.execute(
                "ALTER TABLE uren_auditevent DISABLE TRIGGER uren_audit_append_only"
            )
        try:
            cursor.execute(
                """
                UPDATE uren_auditevent AS target
                SET sequence = ordered.rownum
                FROM (
                    SELECT id, ROW_NUMBER() OVER (ORDER BY occurred_at, id)
                        AS rownum
                    FROM uren_auditevent
                ) AS ordered
                WHERE target.id = ordered.id
                """
            )
        finally:
            if is_postgresql:
                cursor.execute(
                    "ALTER TABLE uren_auditevent ENABLE TRIGGER uren_audit_append_only"
                )


def noop_reverse(apps, schema_editor):
    return None


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0022_passkey_policy"),
    ]

    operations = [
        migrations.AddField(
            model_name="auditevent",
            name="sequence",
            field=models.BigIntegerField(default=0, editable=False, db_index=True),
        ),
        migrations.AddField(
            model_name="auditchainanchor",
            name="last_sequence",
            field=models.BigIntegerField(default=0),
        ),
        migrations.RunPython(backfill_sequence, reverse_code=noop_reverse),
    ]
