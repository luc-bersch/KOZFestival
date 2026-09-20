from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("uren", "0046_nfc_key_generations")]
    operations = [migrations.AddField(
        model_name="financialperiod", name="credits_excluded",
        field=models.BooleanField(default=False),
    )]
