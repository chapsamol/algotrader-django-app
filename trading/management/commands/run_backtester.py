import logging
import time
from datetime import datetime, date, timedelta
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading.models import Account
from trading.utils import get_kite, get_redis_connection
import json

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

class Command(BaseCommand):
    help = 'Runs a backtest to find the top 10 F&O gainers and losers over the last month.'

    def handle(self, *args, **options):
        self.stdout.write("Starting Monthly Performance Backtest...")
        
        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account or not master_account.access_token:
            self.stdout.write(self.style.ERROR("Master account not connected. Cannot run backtest."))
            return
            
        kite = get_kite(master_account)
        if not kite:
            self.stdout.write(self.style.ERROR("Failed to initialize Kite connection."))
            return

        try:
            # 1. Get all F&O stock symbols
            nfo_instruments = kite.instruments("NFO")
            fno_stocks = sorted(list(set(inst['name'] for inst in nfo_instruments if inst['instrument_type'] in ['CE', 'PE'])))
            
            # Get instrument tokens for NSE segment
            nse_instruments = kite.instruments("NSE")
            instrument_tokens = {
                inst['tradingsymbol']: inst['instrument_token'] 
                for inst in nse_instruments 
                if inst['tradingsymbol'] in fno_stocks
            }

            self.stdout.write(f"Found {len(fno_stocks)} F&O stocks to analyze.")

            # 2. Define date range
            to_date = date.today()
            from_date = to_date - timedelta(days=30)
            
            results = []
            
            # 3. Fetch historical data and calculate performance for each stock
            for symbol, token in instrument_tokens.items():
                try:
                    records = kite.historical_data(token, from_date, to_date, "day")
                    if len(records) > 1:
                        start_price = records[0]['close']
                        end_price = records[-1]['close']
                        
                        if start_price > 0:
                            percent_change = ((end_price - start_price) / start_price) * 100
                            results.append({
                                'symbol': symbol,
                                'start_date': records[0]['date'].strftime('%Y-%m-%d'),
                                'end_date': records[-1]['date'].strftime('%Y-%m-%d'),
                                'start_price': start_price,
                                'end_price': end_price,
                                'percent_change': percent_change
                            })
                    time.sleep(0.3) # Respect API rate limits
                except Exception as e:
                    self.stdout.write(self.style.WARNING(f"Could not fetch data for {symbol}: {e}"))
                    continue
            
            # 4. Sort and save the results to Redis
            sorted_results = sorted(results, key=lambda x: x['percent_change'], reverse=True)
            
            top_10_gainers = sorted_results[:10]
            top_10_losers = sorted(sorted_results, key=lambda x: x['percent_change'])[:10]

            redis_client.set('backtest_top_gainers', json.dumps(top_10_gainers))
            redis_client.set('backtest_top_losers', json.dumps(top_10_losers))

            self.stdout.write(self.style.SUCCESS("Backtest complete. Results saved to Redis."))

        except Exception as e:
            self.stdout.write(self.style.ERROR(f"An error occurred during the backtest: {e}"))