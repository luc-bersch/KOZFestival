"""De tabel met riderregels vervalt; ze zijn taken geworden (0014)."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("festival", "0014_riders_omzetten")]

    operations = [migrations.DeleteModel(name="RiderItem")]
