from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("bezoekers", "0005_live_faq_paklijst"),
    ]

    operations = [
        migrations.AlterField(
            model_name="infoblock",
            name="kind",
            field=models.CharField(
                choices=[
                    ("info", "Praktische info"),
                    ("vraag", "Veelgestelde vragen"),
                    ("paklijst", "Paklijst"),
                    ("liedboek", "Liedboek"),
                    ("nood", "Hulp en nood"),
                ],
                default="info",
                max_length=8,
                verbose_name="soort",
            ),
        ),
    ]
