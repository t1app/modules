from django.db import migrations


class Migration(migrations.Migration):
    """The column of `SiteTheme.look`, which left the model in 0005 (a release before)."""

    dependencies = [("takeone_themes", "0005_no_look")]

    operations = [
        migrations.RunSQL(
            "ALTER TABLE takeone_themes_sitetheme DROP COLUMN look",
            "ALTER TABLE takeone_themes_sitetheme ADD COLUMN look jsonb NULL",
        ),
    ]
