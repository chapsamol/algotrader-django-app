# =============================================================================
# trading/management/commands/run_iv_scanner.py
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
from .utils import get_redis_connection
redis_client = get_redis_connection()

# try:
#     redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
#     redis_client.ping()
#     logger.info("IV Scanner Worker: Successfully connected to Redis.")
# except Exception as e:
#     logger.error(f"IV Scanner Worker: Could not connect to Redis: {e}")
#     redis_client = None
# FIX: New robust Redis connection logic
# try:
#     if settings.REDIS_URL.startswith('rediss://'):
#         redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
#     else:
#         redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
#     redis_client.ping()
#     logger.info("IV Scanner Worker: Successfully connected to Redis.")
# except Exception as e:
#     logger.error(f"IV Scanner Worker: Could not connect to Redis: {e}")
#     redis_client = None

def run_iv_scan(kite):
    """Performs a full scan for IV and Spot-Future spread, then saves results to Redis."""
    if not redis_client:
        logger.error("IV Scanner Worker: No Redis connection. Aborting scan.")
        return

    scan_start_time = time.time()
    logger.info("IV Scanner Worker: Starting full scan...")
    try:
        today = datetime.now()
        expiry_date = get_last_thursday_of_month(today.year, today.month)

        all_instruments = kite.instruments("NFO")
        fno_stocks = sorted(
            list(set(inst['name'] for inst in all_instruments if inst['instrument_type'] in ['CE', 'PE'])))

        spot_quotes = kite.quote([f"NSE:{stock}" for stock in fno_stocks])

        future_month_str = expiry_date.strftime('%y%b').upper()
        futures_to_quote = [f"NFO:{stock}{future_month_str}FUT" for stock in fno_stocks]
        future_quotes = {}
        if futures_to_quote:
            future_quotes = kite.quote(futures_to_quote)

        iv_results = []
        unwinding_results = []
        market_is_open = is_market_open()

        for i, stock_symbol in enumerate(fno_stocks):
            try:  # <-- Start of robust loop for each stock
                stock_quote = spot_quotes.get(f"NSE:{stock_symbol}")
                if not stock_quote or stock_quote['last_price'] == 0: continue

                S = stock_quote['last_price']

                # --- Spot vs Future Calculation ---
                future_instrument_name = f"NFO:{stock_symbol}{future_month_str}FUT"
                future_quote = future_quotes.get(future_instrument_name)
                if future_quote:
                    future_price = future_quote['last_price']
                    if future_price > 0 and S > 0:
                        percentage_spread = ((future_price - S) / S) * 100
                        unwinding_results.append({
                            'stock': stock_symbol,
                            'spot_price': S,
                            'future_price': future_price,
                            'percentage_spread': percentage_spread,
                            'abs_percentage_spread': abs(percentage_spread)
                        })

                # --- Implied Volatility Calculation ---
                stock_options = [inst for inst in all_instruments if
                                 inst['name'] == stock_symbol and inst['expiry'] == expiry_date and inst[
                                     'instrument_type'] in ['CE', 'PE']]
                if not stock_options: continue

                highest_iv = 0
                best_option = None

                option_symbols_to_quote = [f"NFO:{opt['tradingsymbol']}" for opt in stock_options]

                all_option_quotes = {}
                batch_size = 200
                for j in range(0, len(option_symbols_to_quote), batch_size):
                    batch = option_symbols_to_quote[j:j + batch_size]
                    all_option_quotes.update(kite.quote(batch))
                    time.sleep(0.35)

                for option in stock_options:
                    option_quote = all_option_quotes.get(f"NFO:{option['tradingsymbol']}")
                    if not option_quote or option_quote.get('volume', 0) == 0 or option_quote.get('oi',
                                                                                                  0) == 0: continue
                    market_price = option_quote['last_price'] if market_is_open else option_quote['ohlc']['close']
                    if market_price <= 2.0: continue
                    K = option['strike']
                    flag = 'c' if option['instrument_type'] == 'CE' else 'p'
                    if (flag == 'c' and K < S) or (flag == 'p' and K > S): continue
                    t = (datetime.combine(expiry_date, dt_time(15, 30)) - datetime.now()).total_seconds() / (
                                365 * 24 * 60 * 60)
                    iv = implied_volatility(market_price, S, K, t, 0.07, flag)
                    if iv and iv > highest_iv:
                        highest_iv = iv
                        best_option = {'stock': stock_symbol, 'strike': K, 'type': option['instrument_type'],
                                       'iv': highest_iv * 100, 'ltp': market_price, 'spot': S}

                if best_option:
                    iv_results.append(best_option)

            except Exception as e:
                logger.error(f"IV Scanner: Failed to process stock {stock_symbol}. Error: {e}. Skipping.")
                continue  # <-- Move to the next stock if one fails

        # --- Save All Successfully Processed Results to Redis ---
        sorted_iv = sorted(iv_results, key=lambda x: x['iv'], reverse=True)[:10]
        redis_client.set('iv_scanner_results', json.dumps(sorted_iv))

        sorted_unwinding = sorted(unwinding_results, key=lambda x: x['abs_percentage_spread'], reverse=True)[:10]
        redis_client.set('unwinding_scanner_results', json.dumps(sorted_unwinding))

        scan_duration = time.time() - scan_start_time
        logger.info(f"IV & Spread Scanner Worker: Scan complete in {scan_duration:.2f} seconds.")

    except Exception as e:
        logger.error(f"IV Scanner Worker: Critical error during main scan loop: {e}", exc_info=True)


class Command(BaseCommand):
    help = 'Starts the background worker for calculating Implied Volatility and Spot-Future spreads.'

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
            time.sleep(300)
