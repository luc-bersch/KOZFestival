from django.db import migrations

CATEGORIES = [
    "Financiën",
    "Horeca",
    "KOZ Kids",
    "Marketing",
    "Programma",
    "Sponsoring",
    "Techniek",
    "Terrein en opbouw",
    "Vergunning en veiligheid",
    "Vrijwilligers",
]


def seed(apps, schema_editor):
    """Een eerste editie en een startset categorieën, zodat de module na
    installatie direct bruikbaar is. Alles is daarna aan te passen onder
    Organisatie → Inrichting."""
    Edition = apps.get_model("festival", "Edition")
    Category = apps.get_model("festival", "Category")
    if not Edition.objects.exists():
        Edition.objects.create(name="KOZ 2027", is_current=True)
    if not Category.objects.exists():
        Category.objects.bulk_create(Category(name=name) for name in CATEGORIES)


class Migration(migrations.Migration):
    dependencies = [("festival", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
