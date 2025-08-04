# =============================================================================
# trading/management/commands/update_backtests.py
# =============================================================================
import logging
import time
import json
from datetime import date, timedelta, time as dt_time, datetime
import pytz
from django.core.management.base import BaseCommand
from trading.models import Account
from trading.utils import get_kite, get_redis_connection

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

def fetch_and_cache_start_prices(self, kite):
    """
    Performs the heavy lifting once per day to fetch and cache the historical
    start prices for all F&O stocks for each required duration.
    """
    self.stdout.write("Performing morning setup: Fetching historical start prices...")
    try:
        durations = [7, 15, 30, 90]
        nfo_instruments = kite.instruments("NFO")
        fno_stocks = sorted(list(set(inst['name'] for inst in nfo_instruments if inst['instrument_type'] in ['CE', 'PE'])))
        
        nse_instruments = kite.instruments("NSE")
        instrument_tokens = {inst['tradingsymbol']: inst['instrument_token'] for inst in nse_instruments if inst['tradingsymbol'] in fno_stocks}

        for duration in durations:
            start_prices = {}
            to_date = date.today()
            from_date = to_date - timedelta(days=duration)
            
            for symbol, token in instrument_tokens.items():
                try:
                    records = kite.historical_data(token, from_date, to_date, "day", oi=False)
                    if records:
                        start_prices[symbol] = records[0]['close']
                    time.sleep(0.3)
                except Exception:
                    continue
            
            # Cache the start prices in Redis
            redis_client.set(f'backtest:fno:{duration}d:start_prices', json.dumps(start_prices))
            self.stdout.write(self.style.SUCCESS(f"Cached start prices for {duration}-day period."))
    except Exception as e:
        self.stdout.write(self.style.ERROR(f"Failed to fetch start prices: {e}"))

def recalculate_with_live_data(self, kite):
    """
    Uses the cached start prices and current live prices to quickly
    re-calculate and update the backtest results in Redis.
    """
    try:
        live_data_raw = redis_client.get('live_data')
        if not live_data_raw:
            self.stdout.write(self.style.WARNING("No live data found in Redis. Skipping update."))
            return
        
        live_data = json.loads(live_data_raw)
        # Create a simple map of symbol to LTP for fast lookups
        ltp_map = {data['symbol']: data['ltp'] for data in live_data.values()}

        durations = [7, 15, 30, 90]
        for duration in durations:
            start_prices_raw = redis_client.get(f'backtest:fno:{duration}d:start_prices')
            if not start_prices_raw:
                continue
            
            start_prices = json.loads(start_prices_raw)
            results = []

            for symbol, start_price in start_prices.items():
                ltp = ltp_map.get(symbol)
                if ltp and start_price > 0:
                    percent_change = ((ltp - start_price) / start_price) * 100
                    results.append({
                        'symbol': symbol,
                        'start_price': start_price,
                        'end_price': ltp,  # The current live price
                        'percent_change': percent_change
                    })
            
            sorted_results = sorted(results, key=lambda x: x['percent_change'], reverse=True)
            top_10_gainers = sorted_results[:10]
            top_10_losers = sorted(sorted_results, key=lambda x: x['percent_change'])[:10]

            # Update the final results in Redis
            redis_client.set(f'backtest:fno:{duration}d:gainers', json.dumps(top_10_gainers))
            redis_client.set(f'backtest:fno:{duration}d:losers', json.dumps(top_10_losers))

    except Exception as e:
        self.stdout.write(self.style.ERROR(f"Failed to recalculate with live data: {e}"))

def backtester_updater_main(kite):
    """The main entry point for the rolling backtester, designed to be run in a thread."""
    logger.info("Rolling Backtester Updater thread started.")

    # --- Phase 1: Morning Setup (Run once) ---
    fetch_and_cache_start_prices(None, kite)  # Pass None for self since it's not a class method here

    # --- Phase 2: Intraday Update Loop ---
    while True:
        try:
            ist = pytz.timezone('Asia/Kolkata')
            now = datetime.now(ist)
            market_open = dt_time(9, 15)  # Using dt_time instead of datetime.strptime for clarity
            market_close = dt_time(15, 30)

            if market_open <= now.time() <= market_close and now.weekday() < 5:
                logger.info("Market is open. Re-calculating backtest results...")
                recalculate_with_live_data(None, kite)  # Pass None for self
                logger.info("Successfully updated backtest results. Sleeping for 30 minutes.")
                time.sleep(1800)  # Sleep for 30 minutes
            else:
                logger.info("Market is closed. Sleeping for 15 minutes before next check.")
                time.sleep(900)

        except Exception as e:
            logger.error(f"An error occurred in the backtester update loop: {e}")
            time.sleep(60)

class Command(BaseCommand):
    help = 'A long-running service to periodically update F&O backtest results with live data.'
    def handle(self, *args, **options):
        self.stdout.write("This command is now managed by 'run_services'.")