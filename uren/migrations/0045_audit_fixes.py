import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


def legacy_periods(apps, schema_editor):
    from django.db.models import Sum
    Entry = apps.get_model("uren", "CreditEntry")
    Period = apps.get_model("uren", "FinancialPeriod")
    totals = {}
    for row in Entry.objects.using(schema_editor.connection.alias).filter(kind="frozen").values(
        "user_id", "hours_cycle", "credit_type_id",
    ).annotate(total=Sum("amount")):
        key = (row["user_id"], row["hours_cycle"])
        totals.setdefault(key, {})[str(row["credit_type_id"])] = str(row["total"])
    for (user_id, cycle), earned in totals.items():
        Period.objects.using(schema_editor.connection.alias).create(
            user_id=user_id, hours_cycle=cycle, earned=earned,
            closed_at=django.utils.timezone.now(), policy=None,
        )


def guards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            CREATE TRIGGER uren_credit_append_only BEFORE UPDATE OR DELETE ON uren_creditentry
            FOR EACH ROW EXECUTE FUNCTION uren_prevent_immutable_change();
            CREATE TRIGGER uren_policy_append_only BEFORE UPDATE OR DELETE ON uren_financialpolicyversion
            FOR EACH ROW EXECUTE FUNCTION uren_prevent_immutable_change();
        """)


def unguard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            DROP TRIGGER IF EXISTS uren_credit_append_only ON uren_creditentry;
            DROP TRIGGER IF EXISTS uren_policy_append_only ON uren_financialpolicyversion;
        """)


class Migration(migrations.Migration):
    dependencies = [("uren", "0044_payout_self_declared")]
    operations = [
        migrations.AddField(model_name="creditentry", name="operation_id", field=models.UUIDField(blank=True, null=True, unique=True)),
        migrations.AddField(model_name="creditpayoutbatch", name="settled_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AlterField(model_name="creditpayoutbatch", name="status", field=models.CharField(choices=[("final", "Definitief"), ("reversed", "Teruggedraaid"), ("settled", "Door de bank uitgevoerd")], default="final", max_length=10)),
        migrations.CreateModel(name="FinancialPolicyVersion", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("digest", models.CharField(max_length=64, unique=True)),
            ("terms", models.JSONField()),
            ("created_at", models.DateTimeField(auto_now_add=True)),
        ]),
        migrations.CreateModel(name="FinancialPolicyCreditType", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("policy", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="uren.financialpolicyversion")),
            ("credit_type", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="uren.credittype")),
        ], options={"constraints": [models.UniqueConstraint(fields=("policy", "credit_type"), name="unique_policy_credit_type")]}),
        migrations.CreateModel(name="FinancialPeriod", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("hours_cycle", models.PositiveIntegerField()),
            ("earned", models.JSONField(default=dict)),
            ("retained_inputs", models.JSONField(default=dict)),
            ("closed_at", models.DateTimeField(null=True)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ("policy", models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to="uren.financialpolicyversion")),
        ], options={"constraints": [models.UniqueConstraint(fields=("user", "hours_cycle"), name="unique_financial_period")]}),
        migrations.CreateModel(name="PushDelivery", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("generation", models.PositiveIntegerField(default=1)),
            ("attempts", models.PositiveSmallIntegerField(default=0)),
            ("next_attempt_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
            ("lease_until", models.DateTimeField(null=True)),
            ("subscription", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, to="uren.pushsubscription")),
        ]),
        migrations.CreateModel(name="TagKeyTransition", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("uid", models.CharField(max_length=14)),
            ("encrypted_old_key", models.BinaryField()),
            ("encrypted_new_key", models.BinaryField()),
            ("factory_keys", models.BooleanField()),
            ("key_version", models.PositiveSmallIntegerField()),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("completed_at", models.DateTimeField(null=True)),
            ("validated_counter", models.PositiveBigIntegerField(null=True)),
            ("tag", models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to="uren.nfctag")),
            ("badge", models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to="uren.volunteerbadge")),
        ], options={"constraints": [
            models.CheckConstraint(condition=(models.Q(tag__isnull=False, badge__isnull=True) | models.Q(tag__isnull=True, badge__isnull=False)), name="transition_one_chip"),
            models.UniqueConstraint(fields=("tag",), condition=models.Q(completed_at__isnull=True), name="one_pending_tag_transition"),
            models.UniqueConstraint(fields=("badge",), condition=models.Q(completed_at__isnull=True), name="one_pending_badge_transition"),
            models.UniqueConstraint(fields=("uid",), condition=models.Q(completed_at__isnull=True), name="one_pending_physical_transition"),
        ]}),
        migrations.AddField(model_name="tagprovisioningtoken", name="transition", field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="uren.tagkeytransition")),
        migrations.RunPython(legacy_periods, migrations.RunPython.noop),
        migrations.RunPython(guards, unguard),
    ]
