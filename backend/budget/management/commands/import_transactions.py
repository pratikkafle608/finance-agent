from django.core.management.base import BaseCommand, CommandError

from accounts.models import Account
from budget.services.csv_import import import_transactions_csv


class Command(BaseCommand):
    help = "Import a bank-exported CSV of transactions into an account."

    def add_arguments(self, parser):
        parser.add_argument("account_id", type=int)
        parser.add_argument("csv_path", type=str)

    def handle(self, *args, **options):
        try:
            account = Account.objects.get(id=options["account_id"])
        except Account.DoesNotExist as exc:
            raise CommandError(f"No account with id={options['account_id']}") from exc

        with open(options["csv_path"], "rb") as csv_file:
            result = import_transactions_csv(account, csv_file)

        if result.columns:
            mapping = ", ".join(f"{role} <- {header!r}" for role, header in result.columns.items())
            self.stdout.write(f"Detected columns: {mapping}")
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {result.created} transactions ({result.categorized} auto-categorized, "
                f"{result.duplicates} duplicates skipped)."
            )
        )
        for error in result.errors:
            self.stderr.write(self.style.WARNING(error))
