import django.db.models.deletion
from django.db import migrations, models


def preserve_rule_identity(apps, schema_editor):
    Notice = apps.get_model("uren", "CreditAwardNotice")
    Notice.objects.using(schema_editor.connection.alias).update(rule_identity=models.F("rule_id"))


class Migration(migrations.Migration):
    dependencies = [("uren", "0047_financial_period_exclusion")]
    operations = [
        migrations.AddField(model_name="creditawardnotice", name="rule_identity",
                            field=models.PositiveBigIntegerField(null=True)),
        migrations.RunPython(preserve_rule_identity, migrations.RunPython.noop),
        migrations.AlterField(model_name="creditawardnotice", name="rule_identity",
                              field=models.PositiveBigIntegerField()),
        migrations.AlterField(model_name="creditawardnotice", name="rule",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name="award_notices", to="uren.creditrule")),
        migrations.RemoveConstraint(model_name="creditawardnotice", name="unique_credit_award_notice"),
        migrations.AddConstraint(model_name="creditawardnotice",
            constraint=models.UniqueConstraint(fields=("user", "rule_identity", "hours_cycle"),
                                               name="unique_credit_award_notice")),
    ]
