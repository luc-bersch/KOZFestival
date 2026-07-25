from django.db import migrations, models


def allow_guarded_retention_deletes(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        """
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
    )


def restore_strict_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        """
        CREATE OR REPLACE FUNCTION uren_prevent_immutable_change()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'append-only record cannot be changed';
        END;
        $$ LANGUAGE plpgsql;
        """
    )


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0020_attendanceroundparticipant_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="AuditChainAnchor",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(
                        default=1,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("previous_hash", models.CharField(blank=True, max_length=64)),
                ("pruned_count", models.PositiveBigIntegerField(default=0)),
                ("pruned_through_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.AddField(
            model_name="workerheartbeat",
            name="last_retention_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(
            allow_guarded_retention_deletes,
            reverse_code=restore_strict_guards,
        ),
    ]
