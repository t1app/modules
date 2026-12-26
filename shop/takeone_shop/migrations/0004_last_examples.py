from django.db import migrations


class Migration(migrations.Migration):
    """The example products the old release's worker could still add while 0003 was being
    deployed: not for sale either. The column goes in a migration of its own (0005): Postgres
    won't change a table in the transaction that has just updated its rows."""

    dependencies = [("takeone_shop", "0003_examples_are_drafts")]

    operations = [
        migrations.RunSQL(
            "UPDATE takeone_shop_product SET status = 'draft' WHERE example AND status = 'live'",
            migrations.RunSQL.noop,
        ),
    ]
