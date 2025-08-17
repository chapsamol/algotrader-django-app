# trading/management/commands/update_historical_data.py

import logging
import time
from datetime import date, timedelta
import pandas as pd

from django.core.management.base import BaseCommand
from django.conf import settings
from trading.models import HistoricalData, Account
from trading.utils import get_kite

logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Fetches and updates the last 60 trading days of 5-minute historical data.'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting historical data update process..."))

        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account:
            self.stdout.write(self.style.ERROR("Master account not found. Cannot fetch data."))
            return

        kite = get_kite(master_account)
        if not kite:
            self.stdout.write(self.style.ERROR("Could not initialize Kite connection."))
            return

        # 1. Get the list of all symbols to track
        all_symbols = list(settings.STOCK_INDEX_MAPPING.keys()) + list(set(settings.STOCK_INDEX_MAPPING.values()))
        
        try:
            nse_instruments = kite.instruments("NSE")
            instrument_map = {inst['tradingsymbol']: inst['instrument_token'] for inst in nse_instruments}
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Failed to fetch instruments from Kite: {e}"))
            return

        to_date = date.today()
        from_date = to_date - timedelta(days=90) # Fetch a wider range to ensure we get 60 trading days

        # 2. Fetch historical data for all symbols
        all_records = []
        total_symbols = len(all_symbols)
        for i, symbol in enumerate(all_symbols):
            token = instrument_map.get(symbol)
            if not token:
                self.stdout.write(self.style.WARNING(f"No token found for symbol: {symbol}. Skipping."))
                continue

            try:
                self.stdout.write(f"Fetching data for {symbol} ({i+1}/{total_symbols})...")
                records = kite.historical_data(token, from_date, to_date, "5minute")
                for record in records:
                    all_records.append(
                        HistoricalData(
                            symbol=symbol,
                            timestamp=record['date'],
                            open=record['open'],
                            high=record['high'],
                            low=record['low'],
                            close=record['close'],
                            volume=record['volume']
                        )
                    )
                time.sleep(0.35)  # Respect API rate limits
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"Could not fetch data for {symbol}: {e}"))
                continue

        if not all_records:
            self.stdout.write(self.style.WARNING("No new historical data was fetched."))
            return

        # 3. Clean out old data
        self.stdout.write("Cleaning old data from the database...")
        cutoff_date = date.today() - timedelta(days=60)
        deleted_count, _ = HistoricalData.objects.filter(timestamp__date__lt=cutoff_date).delete()
        self.stdout.write(f"Deleted {deleted_count} old records.")

        # 4. Bulk insert new data
        self.stdout.write(f"Inserting {len(all_records)} new records into the database...")
        HistoricalData.objects.bulk_create(all_records, ignore_conflicts=True)

        self.stdout.write(self.style.SUCCESS("Historical data update process complete."))
