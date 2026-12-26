from django.db import migrations, models


class Migration(migrations.Migration):
    """False for every picture that is there, and for those the release before this one adds:
    nobody noted whether a version named them, so they get the longer time (library.clean_up)."""

    dependencies = [("takeone_media", "0003_media_former_of")]

    operations = [
        migrations.AddField(
            model_name="media",
            name="never_named",
            field=models.BooleanField(db_default=False, default=False, editable=False),
        ),
    ]
