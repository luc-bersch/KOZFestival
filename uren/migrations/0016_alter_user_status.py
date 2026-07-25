from django.db import migrations, models


def deactivate_blocked_accounts(apps, schema_editor):
    User = apps.get_model("uren", "User")
    User.objects.filter(status="blocked").update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0015_platformsettings"),
    ]

    operations = [
        migrations.AlterField(
            model_name="user",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Wacht op activatie"),
                    ("active", "Actief"),
                    ("blocked", "Geblokkeerd"),
                    ("deleted", "Verwijderd"),
                ],
                default="pending",
                max_length=16,
            ),
        ),
        migrations.RunPython(
            deactivate_blocked_accounts,
            migrations.RunPython.noop,
        ),
    ]
