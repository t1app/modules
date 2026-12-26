from django.db import migrations


class Migration(migrations.Migration):
    """The column of `Product.example`, which left the model in 0003 (a release before)."""

    dependencies = [("takeone_shop", "0004_last_examples")]

    operations = [
        migrations.RunSQL(
            "ALTER TABLE takeone_shop_product DROP COLUMN example",
            "ALTER TABLE takeone_shop_product ADD COLUMN example boolean NOT NULL DEFAULT false",
        ),
    ]
