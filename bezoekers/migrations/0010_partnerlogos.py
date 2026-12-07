"""De eigen partnerlijst van de bezoekersapp vervalt: de logo's komen uit
Sponsoring (sponsoring.0005 heeft de bestaande partners overgenomen)."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("bezoekers", "0009_na_afloop"),
        ("sponsoring", "0005_partners_overnemen"),
    ]

    operations = [
        migrations.DeleteModel(
            name="Sponsor",
        ),
    ]
