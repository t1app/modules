"""A version's files are a commit of the website's Git repository (themes.files), no longer rows.
Nothing is carried over."""

from django.db import migrations, models

import takeone_core.themes.repository


def only_on_an_empty_website(apps, schema_editor):
    """Stop here instead of leaving versions without their files."""
    if apps.get_model("takeone_themes", "SiteVersion").objects.exists():
        raise RuntimeError(
            "This release carries no website over: reset the database first (deploy/SETUP.md §4e)."
        )


class Migration(migrations.Migration):
    dependencies = [("takeone_themes", "0006_drop_look")]

    operations = [
        migrations.RunPython(only_on_an_empty_website, migrations.RunPython.noop),
        migrations.AddField(
            model_name="sitetheme",
            name="repository",
            field=models.CharField(
                default=takeone_core.themes.repository.new_id, editable=False, max_length=32
            ),
        ),
        migrations.AddField(
            model_name="siteversion",
            name="commit",
            field=models.CharField(default="", editable=False, max_length=40),
        ),
        migrations.AddField(
            model_name="siteversion",
            name="named",
            field=models.JSONField(default=list, editable=False),
        ),
        migrations.RemoveField(model_name="siteversion", name="file_map"),
        migrations.RunSQL(
            "ALTER TABLE takeone_themes_siteversion DROP COLUMN files",
            "ALTER TABLE takeone_themes_siteversion ADD COLUMN files jsonb NULL",
        ),
        migrations.DeleteModel(name="SiteFile"),
    ]
