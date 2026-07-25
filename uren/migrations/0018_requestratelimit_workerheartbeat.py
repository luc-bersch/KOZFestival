# Generated manually for production hardening.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0017_hours_cycles"),
    ]

    operations = [
        migrations.CreateModel(
            name="RequestRateLimit",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("scope", models.CharField(max_length=48)),
                ("identity_hash", models.CharField(max_length=64)),
                ("window", models.PositiveBigIntegerField()),
                ("count", models.PositiveIntegerField(default=0)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.CreateModel(
            name="WorkerHeartbeat",
            fields=[
                ("name", models.CharField(max_length=40, primary_key=True, serialize=False)),
                ("last_seen_at", models.DateTimeField()),
                ("last_success_at", models.DateTimeField(blank=True, null=True)),
                ("last_error", models.CharField(blank=True, max_length=500)),
            ],
        ),
        migrations.AddConstraint(
            model_name="requestratelimit",
            constraint=models.UniqueConstraint(
                fields=("scope", "identity_hash", "window"),
                name="unique_request_rate_limit_window",
            ),
        ),
        migrations.AddIndex(
            model_name="requestratelimit",
            index=models.Index(
                fields=["scope", "window"],
                name="rate_limit_scope_window_idx",
            ),
        ),
    ]
