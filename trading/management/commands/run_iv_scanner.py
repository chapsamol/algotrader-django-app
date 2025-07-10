# =============================================================================
# trading/management/commands/run_iv_scanner.py (New File)
# =============================================================================
import logging
import time
import json
import redis
import ssl
import math
import calendar
from datetime import datetime, date, time as dt_time, timedelta
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading.models import Account
from trading.utils import get_kite, get_last_thursday_of_month, implied_volatility, is_market_open
from kiteconnect import KiteConnect
from django.conf import settings

logger = logging.getLogger(__name__)

try:
    redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
    redis_client.ping()
    logger.info("IV Scanner Worker: Successfully connected to Redis.")
except Exception as e:
    logger.error(f"IV Scanner Worker: Could not connect to Redis: {e}")
    redis_client = None


def run_iv_scan(kite):
    """Performs a full scan and saves the results to Redis."""
    if not redis_client:
        logger.error("IV Scanner Worker: No Redis connection. Aborting scan.")
        return

    scan_start_time = time.time()
    logger.info("IV Scanner Worker: Starting full scan...")
    try:
        today = datetime.now()
        expiry_date = get_last_thursday_of_month(today.year, today.month)

        all_instruments = kite.instruments("NFO")
        logger.info(f"IV Scanner: Loaded {len(all_instruments)} F&O instruments.")

        fno_stocks = sorted(
            list(set(inst['name'] for inst in all_instruments if inst['instrument_type'] in ['CE', 'PE'])))
        logger.info(f"IV Scanner: Found {len(fno_stocks)} unique F&O stocks to scan.")

        spot_quotes = kite.quote([f"NSE:{stock}" for stock in fno_stocks])
        logger.info(f"IV Scanner: Fetched spot prices for {len(fno_stocks)} stocks.")

        iv_results = []
        market_is_open = is_market_open()

        for i, stock_symbol in enumerate(fno_stocks):
            stock_quote = spot_quotes.get(f"NSE:{stock_symbol}")
            if not stock_quote or stock_quote['last_price'] == 0:
                logger.warning(f"IV Scanner: Could not get valid spot quote for {stock_symbol}. Skipping.")
                continue

            S = stock_quote['last_price']
            logger.info(f"IV Scanner: Processing {stock_symbol} (Spot: {S})...")

            stock_options = [
                inst for inst in all_instruments
                if inst['name'] == stock_symbol and
                   inst['expiry'] == expiry_date and
                   inst['instrument_type'] in ['CE', 'PE']
            ]

            if not stock_options:
                logger.warning(f"IV Scanner: No options found for {stock_symbol} for the current expiry.")
                continue

            highest_iv = 0
            best_option = None

            option_symbols_to_quote = [f"NFO:{opt['tradingsymbol']}" for opt in stock_options]

            all_option_quotes = {}
            batch_size = 200
            for j in range(0, len(option_symbols_to_quote), batch_size):
                batch = option_symbols_to_quote[j:j + batch_size]
                logger.info(
                    f"IV Scanner: Fetching batch {j // batch_size + 1} of {len(batch)} option prices for {stock_symbol}.")
                all_option_quotes.update(kite.quote(batch))
                time.sleep(0.35)  # Pause to respect rate limits

            for option in stock_options:
                try:
                    option_quote = all_option_quotes.get(f"NFO:{option['tradingsymbol']}")
                    if not option_quote: continue

                    # FIX: Add liquidity filters for Volume and Open Interest
                    if option_quote.get('volume', 0) == 0 or option_quote.get('oi', 0) == 0:
                        continue

                    market_price = option_quote['last_price'] if market_is_open else option_quote['ohlc']['close']
                    if market_price <= 0.5: continue

                    K = option['strike']
                    flag = 'c' if option['instrument_type'] == 'CE' else 'p'

                    t = (datetime.combine(expiry_date, dt_time(15, 30)) - datetime.now()).total_seconds() / (
                                365 * 24 * 60 * 60)

                    iv = implied_volatility(market_price, S, K, t, 0.07, flag)

                    if iv and iv > highest_iv:
                        highest_iv = iv
                        best_option = {
                            'stock': stock_symbol,
                            'strike': K,
                            'type': option['instrument_type'],
                            'iv': highest_iv * 100,
                            'ltp': market_price,
                            'spot': S
                        }
                except Exception as e:
                    logger.warning(
                        f"IV calculation failed for {option.get('tradingsymbol', 'Unknown Option')}. Error: {e}. Skipping.")
                    continue

            if best_option:
                iv_results.append(best_option)

        sorted_results = sorted(iv_results, key=lambda x: x['iv'], reverse=True)[:10]
        redis_client.set('iv_scanner_results', json.dumps(sorted_results))
        scan_duration = time.time() - scan_start_time
        logger.info(f"IV Scanner Worker: Scan complete in {scan_duration:.2f} seconds. Saved top 10 results to Redis.")

    except Exception as e:
        logger.error(f"IV Scanner Worker: Error during scan: {e}", exc_info=True)


class Command(BaseCommand):
    help = 'Starts the background worker for calculating Implied Volatility.'

    def handle(self, *args, **options):
        self.stdout.write("Starting IV Scanner Worker...")

        superuser = User.objects.filter(is_superuser=True).first()
        if not superuser:
            self.stdout.write(self.style.ERROR("No superuser found."))
            return

        account = Account.objects.filter(user=superuser, is_master=True).first()
        if not account or not account.access_token:
            self.stdout.write(
                self.style.WARNING("Superuser master account not connected. IV Scanner will remain idle."))
            return

        kite = get_kite(account)

        while True:
            run_iv_scan(kite)
            logger.info("IV Scanner Worker: Sleeping for 5 minutes before next scan.")
            time.sleep(600)  # Run the scan every 5 minutes
