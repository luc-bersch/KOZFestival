from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("uren", "0016_alter_user_status"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="current_hours_cycle",
            field=models.PositiveIntegerField(default=1, editable=False),
        ),
        migrations.AddField(
            model_name="user",
            name="hours_cycle_started_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="timeentry",
            name="hours_cycle",
            field=models.PositiveIntegerField(
                db_index=True,
                default=1,
                editable=False,
            ),
        ),
    ]
