from django.db import migrations


class Migration(migrations.Migration):
    """`SiteTheme.look` leaves the model only: the release still running reads its column,
    which the next release drops."""

    dependencies = [("takeone_themes", "0004_siteversion_pictures")]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.RemoveField(model_name="sitetheme", name="look")]
        ),
    ]
