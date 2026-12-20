"""De plek van een sponsor op de website, per pakket (en per deal om af te
wijken). De bestaande pakketten krijgen een voorstel zoals de sponsorbrochure
het zegt: Brons, Zilver en Goud hun eigen categorie, vanaf 2.500 euro
Hoofdsponsor en de overige pakketten bij Goud."""

from decimal import Decimal

from django.db import migrations, models

TIERS = [
    ("nee", "Niet op de website"), ("brons", "Brons"), ("zilver", "Zilver"), ("goud", "Goud"),
    ("hoofd", "Hoofdsponsor"),
]


def propose(apps, schema_editor):
    for package in apps.get_model("sponsoring", "Package").objects.all():
        name = package.name.casefold()
        if package.price >= Decimal("2500"):
            tier = "hoofd"
        elif "brons" in name:
            tier = "brons"
        elif "zilver" in name:
            tier = "zilver"
        else:
            tier = "goud"
        package.web_tier = tier
        package.save(update_fields=["web_tier"])


class Migration(migrations.Migration):
    dependencies = [("sponsoring", "0010_logo_in_app_uit")]
    operations = [
        migrations.AddField(
            model_name="package",
            name="web_tier",
            field=models.CharField(
                choices=TIERS, default="nee", max_length=8, verbose_name="plek op de website",
                help_text="De categorie op koz-festival.nl. Een deal vanaf € 2.500 (excl. btw, zonder tickets) is Hoofdsponsor.",
            ),
        ),
        migrations.AddField(
            model_name="deal",
            name="web_tier",
            field=models.CharField(
                blank=True, choices=[("", "Volgens de pakketten"), *TIERS], default="", max_length=8,
                verbose_name="plek op de website",
                help_text="Alleen invullen om af te wijken van wat de pakketten zeggen.",
            ),
        ),
        migrations.RunPython(propose, migrations.RunPython.noop),
    ]
