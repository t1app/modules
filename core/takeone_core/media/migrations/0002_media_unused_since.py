from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("takeone_media", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="media",
            name="unused_since",
            field=models.DateTimeField(editable=False, null=True),
        ),
    ]
