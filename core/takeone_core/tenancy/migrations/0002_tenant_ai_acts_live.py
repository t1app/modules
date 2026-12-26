from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("takeone_tenancy", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="ai_acts_live",
            field=models.BooleanField(db_default=True, default=True),
        ),
    ]
