"""Herbereken de opgeslagen duur van registraties over een klokwissel (W-FB-01).

Tot 1.12.0 rekende een handmatig ingevoerde of gecorrigeerde registratie de
duur op wandkloktijd uit: 29 maart 2026 00:30–04:30 werd 240 minuten, terwijl
er 180 verstreken. ``stored_duration_minutes`` is een afgeleide kolom; deze
migratie zet hem gelijk aan de werkelijke duur (UTC-verschil min pauze).

Alleen rijen die afwijken worden aangeraakt. Afgesloten urenperioden rekenen
met hun vastgelegde momentopname (``FinancialPeriod.retained_inputs``) en
schuiven daardoor niet mee; wat er in een open periode verandert, telt bij de
volgende berekening gewoon mee.
"""
from django.db import migrations


def _minutes(entry):
    gross = max(0, int((entry.ended_at - entry.started_at).total_seconds() // 60))
    return max(0, gross - (entry.break_minutes or 0))


def recompute(apps, schema_editor):
    TimeEntry = apps.get_model("uren", "TimeEntry")
    rows = TimeEntry.objects.filter(ended_at__isnull=False).only(
        "pk", "started_at", "ended_at", "break_minutes", "stored_duration_minutes"
    )
    fixed = 0
    for entry in rows.iterator(chunk_size=500):
        # Uit de database komen beide tijdstippen in UTC: het verschil is
        # dus al de werkelijk verstreken tijd.
        minutes = _minutes(entry)
        if minutes != entry.stored_duration_minutes:
            TimeEntry.objects.filter(pk=entry.pk).update(stored_duration_minutes=minutes)
            fixed += 1
    if fixed:
        print(f"\n  W-FB-01: duur van {fixed} registratie(s) over een klokwissel herberekend.")


class Migration(migrations.Migration):

    dependencies = [
        ("uren", "0051_nfc_tap_freshness"),
    ]

    operations = [
        migrations.RunPython(recompute, migrations.RunPython.noop),
    ]
