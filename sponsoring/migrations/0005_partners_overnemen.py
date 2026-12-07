"""De partners van de bezoekersapp verhuizen naar de relaties van Sponsoring,
en de pakketten krijgen een eerste keuze voor het logo in de app.

Los van 0004: PostgreSQL staat geen wijziging van de tabel toe in dezelfde
transactie als rijen die nog op een trigger wachten."""

from django.db import migrations


def forwards(apps, schema_editor):
    Relation = apps.get_model("sponsoring", "Relation")
    RelationLogo = apps.get_model("sponsoring", "RelationLogo")
    Package = apps.get_model("sponsoring", "Package")
    Sponsor = apps.get_model("bezoekers", "Sponsor")

    for sponsor in Sponsor.objects.order_by("pk"):
        matches = list(Relation.objects.filter(name__iexact=sponsor.name.strip())[:2])
        if len(matches) == 1:
            relation = matches[0]
        else:
            relation = Relation(name=sponsor.name.strip()[:160], note="Overgenomen uit Partners van de bezoekersapp.")
        if not relation.website:
            relation.website = sponsor.url
        logo = None
        if not relation.logo_hash and sponsor.logo_hash:
            logo, relation.logo_hash = bytes(sponsor.logo), sponsor.logo_hash
        relation.save()
        if logo:
            RelationLogo.objects.update_or_create(relation=relation, defaults={"data": logo})

    # Een begin, in Pakketten aan te passen: hoofdsponsors groot, pakketten
    # die een logo beloven gewoon.
    for package in Package.objects.all():
        if package.group.strip().casefold() == "hoofdsponsor":
            package.app_logo = "groot"
        elif "logo" in package.benefits.casefold():
            package.app_logo = "normaal"
        else:
            continue
        package.save(update_fields=["app_logo"])


class Migration(migrations.Migration):
    dependencies = [
        ("sponsoring", "0004_partnerlogos"),
        ("bezoekers", "0009_na_afloop"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
