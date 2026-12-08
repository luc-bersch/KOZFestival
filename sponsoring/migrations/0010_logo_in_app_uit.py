"""Het logo in de bezoekersapp staat bij elk pakket eerst uit. Wie het wil
tonen, zet het per pakket (of per deal) bewust aan."""

from django.db import migrations


def switch_off(apps, schema_editor):
    apps.get_model("sponsoring", "Package").objects.exclude(app_logo="nee").update(app_logo="nee")


class Migration(migrations.Migration):
    dependencies = [("sponsoring", "0009_relation_phone")]
    operations = [migrations.RunPython(switch_off, migrations.RunPython.noop)]
