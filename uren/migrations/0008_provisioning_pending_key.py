from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("uren", "0007_device_soft_delete"),
    ]

    operations = [
        migrations.AddField(
            model_name="tagprovisioningtoken",
            name="claimed_uid",
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.AddField(
            model_name="tagprovisioningtoken",
            name="encrypted_new_key",
            field=models.BinaryField(blank=True, default=bytes),
        ),
    ]
