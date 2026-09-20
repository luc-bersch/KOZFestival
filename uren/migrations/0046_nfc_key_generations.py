from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("uren", "0045_audit_fixes")]
    operations = [
        migrations.AddField(model_name="nfctag", name="key_generation", field=models.PositiveBigIntegerField(default=1)),
        migrations.AddField(model_name="volunteerbadge", name="key_generation", field=models.PositiveBigIntegerField(default=1)),
        migrations.AddField(model_name="attendanceproof", name="key_generation", field=models.PositiveBigIntegerField(default=1)),
        migrations.AddField(model_name="tagkeytransition", name="key_generation", field=models.PositiveBigIntegerField(default=2), preserve_default=False),
        migrations.RemoveConstraint(model_name="attendanceproof", name="unique_nfc_counter"),
        migrations.RemoveConstraint(model_name="attendanceproof", name="unique_badge_counter"),
        migrations.AddConstraint(model_name="attendanceproof", constraint=models.UniqueConstraint(fields=("tag", "key_generation", "counter"), condition=models.Q(source="nfc"), name="unique_nfc_counter")),
        migrations.AddConstraint(model_name="attendanceproof", constraint=models.UniqueConstraint(fields=("badge", "key_generation", "counter"), condition=models.Q(source="badge"), name="unique_badge_counter")),
    ]
