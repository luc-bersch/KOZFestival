from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0009_attendanceround_cancelled_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="invitation",
            name="label",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="invitation",
            name="multi_use",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="invitation",
            name="use_count",
            field=models.PositiveIntegerField(default=0),
        ),
    ]
