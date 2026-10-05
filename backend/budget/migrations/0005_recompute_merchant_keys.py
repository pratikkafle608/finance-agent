from django.db import migrations

from budget.services.merchant import merchant_key


def recompute_merchant_keys(apps, schema_editor):
    """Keys used to keep the city and state when a statement ran them into
    the name ('MERCADO LA FETexarkanaTX'); recompute them so visits to the
    same merchant line up again."""
    Transaction = apps.get_model("budget", "Transaction")
    for transaction in Transaction.objects.only("id", "description", "merchant_key").iterator():
        key = merchant_key(transaction.description)
        if key != transaction.merchant_key:
            Transaction.objects.filter(pk=transaction.pk).update(merchant_key=key)


class Migration(migrations.Migration):

    dependencies = [
        ("budget", "0004_transaction_category_source"),
    ]

    operations = [
        migrations.RunPython(recompute_merchant_keys, migrations.RunPython.noop),
    ]
