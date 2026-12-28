from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("authentication", "0032_training_account"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="mobile_os_version",
            field=models.CharField(blank=True, default="", max_length=32, verbose_name="Android version"),
        ),
        migrations.AddField(
            model_name="user",
            name="mobile_device",
            field=models.CharField(blank=True, default="", max_length=64, verbose_name="phone"),
        ),
    ]
