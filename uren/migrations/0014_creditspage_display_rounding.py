from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0013_creditspage_calculation_rounding"),
    ]

    operations = [
        migrations.AddField(
            model_name="creditspage",
            name="display_rounding",
            field=models.CharField(
                choices=[
                    ("decimal", "Met maximaal twee decimalen"),
                    ("down", "Naar beneden op hele uren"),
                    ("up", "Naar boven op hele uren"),
                ],
                default="decimal",
                max_length=8,
            ),
        ),
    ]
