from django.db import migrations


class Migration(migrations.Migration):
    """It moved the files that versions had then; since 0007 they aren't in the database."""

    dependencies = [("takeone_themes", "0002_site_files")]

    operations = []
