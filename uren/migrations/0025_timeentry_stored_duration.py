from django.db import migrations, models


def backfill_stored_duration(apps, schema_editor):
    """Vul de opgeslagen duur met exact dezelfde afronding als de oude
    Python-berekening: hele minuten naar beneden, per registratie."""

    TimeEntry = apps.get_model("uren", "TimeEntry")
    batch = []
    queryset = TimeEntry.objects.filter(ended_at__isnull=False).only(
        "pk", "started_at", "ended_at"
    )
    for entry in queryset.iterator(chunk_size=2000):
        minutes = max(
            0, int((entry.ended_at - entry.started_at).total_seconds() // 60)
        )
        if minutes:
            entry.stored_duration_minutes = minutes
            batch.append(entry)
        if len(batch) >= 2000:
            TimeEntry.objects.bulk_update(batch, ["stored_duration_minutes"])
            batch.clear()
    if batch:
        TimeEntry.objects.bulk_update(batch, ["stored_duration_minutes"])


def noop_reverse(apps, schema_editor):
    return None


class Migration(migrations.Migration):

    dependencies = [
        ("uren", "0024_alter_auditevent_options"),
    ]

    operations = [
        migrations.AddField(
            model_name="timeentry",
            name="stored_duration_minutes",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.RunPython(backfill_stored_duration, reverse_code=noop_reverse),
    ]
