from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("takeone_media", "0002_media_unused_since")]

    operations = [
        migrations.AddField(
            model_name="media",
            name="former_of",
            field=models.CharField(
                blank=True, db_default="", default="", editable=False, max_length=16
            ),
        ),
    ]
