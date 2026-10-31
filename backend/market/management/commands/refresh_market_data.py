from django.core.management.base import BaseCommand

from market.models import Symbol
from market.services.ingest import SummariesDeferred, get_or_create_symbol, ingest_symbol, summarize_pending_news


class Command(BaseCommand):
    help = "Refresh price + news for one or more Symbols via yfinance, then summarize new headlines."

    def add_arguments(self, parser):
        parser.add_argument(
            "tickers",
            nargs="*",
            help="Tickers to refresh, created if new (default: every Symbol on file)",
        )
        parser.add_argument(
            "--no-summarize",
            action="store_true",
            help="Skip the (slow) one-sentence headline summaries",
        )

    def handle(self, *args, **options):
        if options["tickers"]:
            symbols = []
            for ticker in options["tickers"]:
                symbol = get_or_create_symbol(ticker)
                if symbol is None:
                    self.stdout.write(self.style.WARNING(f"{ticker.upper()}: not recognised by Yahoo, skipped"))
                else:
                    symbols.append(symbol)
        else:
            symbols = list(Symbol.objects.all())

        if not symbols:
            self.stdout.write(self.style.WARNING("No matching symbols found."))
            return

        for symbol in symbols:
            result = ingest_symbol(symbol)
            price = result["quote"].get("price")
            self.stdout.write(
                self.style.SUCCESS(f"{symbol.ticker}: price={price} news_created={result['news_created']}")
            )

        if not options["no_summarize"]:
            self.stdout.write("Summarizing headlines (about 20s each on CPU)...")
            try:
                summarized = summarize_pending_news(limit=50)
            except SummariesDeferred as deferred:
                self.stdout.write(self.style.WARNING("A chat is running; the rest are left for the scheduled run."))
                summarized = deferred.summarized
            self.stdout.write(self.style.SUCCESS(f"Summarized {summarized} headlines."))
