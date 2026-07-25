from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0012_creditspage"),
    ]

    operations = [
        migrations.AddField(
            model_name="creditspage",
            name="calculation_rounding",
            field=models.CharField(
                choices=[
                    ("exact", "Niet afronden"),
                    ("down", "Naar beneden op hele uren"),
                    ("up", "Naar boven op hele uren"),
                ],
                default="exact",
                max_length=8,
            ),
        ),
    ]
