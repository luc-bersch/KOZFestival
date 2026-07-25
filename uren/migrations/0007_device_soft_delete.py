from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0006_invitation_revoked_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="kiosk",
            name="deleted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="nfctag",
            name="deleted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
