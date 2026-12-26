"""A version's files as a map of path to hash, each text once (themes.files).
The release before this one goes on using the column `files`. It stays, and may be
empty from now on (a later release leaves it out of its inserts); the models no longer know
it, and themes.files alone fills it.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("takeone_themes", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="SiteFile",
            fields=[
                (
                    "hash",
                    models.CharField(max_length=64, primary_key=True, serialize=False),
                ),
                ("text", models.TextField()),
            ],
        ),
        migrations.AddField(
            model_name="siteversion",
            name="file_map",
            field=models.JSONField(editable=False, null=True),
        ),
        migrations.AlterField(
            model_name="siteversion",
            name="files",
            field=models.JSONField(default=dict, null=True),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.RemoveField(model_name="siteversion", name="files")],
        ),
    ]
