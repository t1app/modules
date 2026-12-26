from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("takeone_themes", "0003_move_files")]

    operations = [
        migrations.AddField(
            model_name="siteversion",
            name="pictures",
            field=models.JSONField(editable=False, null=True),
        ),
    ]
