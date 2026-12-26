from django.db import migrations, models


class Migration(migrations.Migration):
    """What a key was made for. The release that runs meanwhile makes keys
    without it, and the database fills in "" (takeone_core.capabilities.access_of)."""

    dependencies = [("takeone_modules", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="apikey",
            name="access",
            field=models.CharField(db_default="", default="", max_length=10),
        ),
    ]
