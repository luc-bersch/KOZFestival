from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0008_provisioning_pending_key"),
    ]

    operations = [
        migrations.AddField(
            model_name="attendanceround",
            name="cancelled_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
