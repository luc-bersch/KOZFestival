from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("uren", "0005_passwordresetgrant"),
    ]

    operations = [
        migrations.AddField(
            model_name="invitation",
            name="revoked_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
