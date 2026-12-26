"""The example products of a starting look are no longer for sale, and `Product.example`
leaves the model. The old release may still read and write the column, and add such products
until it is gone: the next release turns those into drafts too, and drops the column."""

from django.db import migrations


def examples_are_drafts(apps, _schema_editor) -> None:
    """The live ones; they stay in the owner's list, and nobody can buy them."""
    Product = apps.get_model("takeone_shop", "Product")
    Product.objects.filter(example=True, status="live").update(status="draft")


class Migration(migrations.Migration):
    dependencies = [
        ("takeone_shop", "0002_pay_on_delivery"),
    ]

    operations = [
        migrations.RunPython(examples_are_drafts, migrations.RunPython.noop),
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.RemoveField(model_name="product", name="example")],
        ),
    ]
