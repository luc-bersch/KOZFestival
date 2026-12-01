import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("bezoekers", "0006_liedboek"),
        ("festival", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="visitormessage",
            name="feedback_day",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to="festival.eventday",
            ),
        ),
        migrations.AddConstraint(
            model_name="visitormessage",
            constraint=models.UniqueConstraint(
                condition=models.Q(feedback_day__isnull=False),
                fields=("feedback_day",),
                name="bezoekers_one_feedback_question_per_day",
            ),
        ),
        migrations.CreateModel(
            name="Feedback",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "score",
                    models.PositiveSmallIntegerField(
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(10),
                        ],
                        verbose_name="cijfer",
                    ),
                ),
                ("good", models.CharField(blank=True, max_length=500, verbose_name="wat was vet")),
                ("better", models.CharField(blank=True, max_length=500, verbose_name="wat kan beter")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "day",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="+", to="festival.eventday"
                    ),
                ),
                (
                    "edition",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="visitor_feedback",
                        to="festival.edition",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-pk"],
                "indexes": [models.Index(fields=["day", "created_at"], name="bezoekers_feedback_day_idx")],
            },
        ),
    ]
