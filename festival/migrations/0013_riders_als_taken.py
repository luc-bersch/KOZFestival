"""Riders worden taken.

Elke riderregel wordt een taak bij zijn act, in de algemene categorie Riders:
niet geregeld = open, geregeld = bezig, klaar = klaar. De hoeveelheid komt
achter de titel, de opmerking wordt de toelichting. Daarna vervalt de tabel
met riderregels.
"""

import django.db.models.deletion
from django.db import migrations, models

KINDS = [
    ("eten", "Eten en drinken"),
    ("backstage", "Kleedkamer en backstage"),
    ("techniek", "Techniek en podium"),
    ("overig", "Overig"),
]


class Migration(migrations.Migration):
    dependencies = [("festival", "0012_overstapkaartje")]

    operations = [
        migrations.AddField(
            model_name="task",
            name="act",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="tasks",
                to="festival.act",
            ),
        ),
        migrations.AddField(
            model_name="task",
            name="rider_kind",
            field=models.CharField(blank=True, choices=KINDS, editable=False, max_length=10),
        ),
    ]
