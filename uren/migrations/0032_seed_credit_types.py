from django.db import migrations


# De startset. Een verse installatie heeft hiermee meteen iets bruikbaars
# staan; wie ze niet gebruikt zet ze op inactief of verwijdert ze, wat mag
# zolang er nog geen regels of boekingen aan hangen.
STARTSET = (
    # key, naam, eenheid, enkelvoud, meervoud, decimalen, uitbetaalbaar, volgorde
    ("weekendticket", "Weekendticket", "ticket", "ticket", "tickets", 0, False, 10),
    ("donderdagticket", "Donderdagticket", "ticket", "ticket", "tickets", 0, False, 20),
    ("vrijdagticket", "Vrijdagticket", "ticket", "ticket", "tickets", 0, False, 30),
    ("zaterdagticket", "Zaterdagticket", "ticket", "ticket", "tickets", 0, False, 40),
    ("munten", "Munten", "token", "munt", "munten", 0, False, 50),
    ("uitbetaling", "Uitbetaling", "money", "euro", "euro", 2, True, 60),
)


def seed(apps, schema_editor):
    CreditType = apps.get_model("uren", "CreditType")
    for key, name, unit, singular, plural, decimals, payable, order in STARTSET:
        CreditType.objects.get_or_create(
            key=key,
            defaults={
                "name": name,
                "unit": unit,
                "unit_singular": singular,
                "unit_plural": plural,
                "decimals": decimals,
                "payable": payable,
                "sort_order": order,
            },
        )


def unseed(apps, schema_editor):
    # Alleen de ongebruikte startset opruimen. Een soort waar al aan gerekend
    # is hoort niet stilletjes te verdwijnen bij het terugdraaien van een
    # migratie; die botst dan bewust op de PROTECT-relaties.
    CreditType = apps.get_model("uren", "CreditType")
    CreditType.objects.filter(key__in=[row[0] for row in STARTSET]).delete()


class Migration(migrations.Migration):
    dependencies = [("uren", "0031_credit_types_and_special_days")]
    operations = [migrations.RunPython(seed, unseed)]
