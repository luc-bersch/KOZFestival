from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("festival", "0022_zoekindex")]

    operations = [
        migrations.AddField(
            model_name="runitem",
            name="kind",
            field=models.CharField(
                choices=[
                    ("draaiboek", "Draaiboek, voor de crew"),
                    ("programma", "Programma, ook op het terrein"),
                    ("shot", "Shot of effect, voor fotografen"),
                ],
                default="draaiboek",
                max_length=12,
                verbose_name="soort",
            ),
        ),
    ]
