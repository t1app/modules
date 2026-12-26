from django.db import migrations, models


class Migration(migrations.Migration):
    """`SiteTheme.title` leaves the model only: the release still running writes its column, which
    the next release drops. Until then it fills itself for the rows this release makes."""

    dependencies = [("takeone_themes", "0008_one_output")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.AlterField(
                    model_name="sitetheme",
                    name="title",
                    field=models.CharField(blank=True, db_default="", max_length=200),
                )
            ],
            state_operations=[migrations.RemoveField(model_name="sitetheme", name="title")],
        ),
    ]
