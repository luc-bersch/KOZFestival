"""Eén-tik-klokken keurt vanzelf goed, met uitzonderingen.

Nieuwe installaties beginnen met de instelling uit (alles naar beoordeling,
zoals altijd). De bestaande KOZ-installatie zet hem aan: daar is de grote
klokknop op Start de gewone manier van klokken geworden.
"""

from django.db import migrations, models


def zet_aan(apps, schema_editor):
    PlatformSettings = apps.get_model("uren", "PlatformSettings")
    PlatformSettings.objects.update(auto_approve_manual_clock=True)


class Migration(migrations.Migration):

    dependencies = [
        ("uren", "0062_passkey_adres_melding"),
    ]

    operations = [
        migrations.AddField(
            model_name="platformsettings",
            name="auto_approve_manual_clock",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text=(
                    "Met de grote klokknop in- en uitgeklokt. Uitzonderingen blijven "
                    "staan voor beoordeling: veel meer uren dan de rest van de crew, "
                    "een te lange dienst, of eerder afgewezen uren."
                ),
                verbose_name="handmatig geklokte uren automatisch goedkeuren",
            ),
        ),
        migrations.RunPython(zet_aan, migrations.RunPython.noop),
    ]
