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

try:
    redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
    redis_client.ping()
    logger.info("IV Scanner Worker: Successfully connected to Redis.")
except Exception as e:
    logger.error(f"IV Scanner Worker: Could not connect to Redis: {e}")
    redis_client = None


def run_iv_scan(kite):
    """Performs a full scan for IV, Spot-Future spread, and OI, then saves results to Redis."""
    if not redis_client:
        logger.error("IV Scanner Worker: No Redis connection. Aborting scan.")
        return

    scan_start_time = time.time()
    logger.info("IV Scanner Worker: Starting full scan for IV, Spot-Future Spread, and Open Interest...")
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

        future_month_str = expiry_date.strftime('%y%b').upper()
        futures_to_quote = [f"NFO:{stock}{future_month_str}FUT" for stock in fno_stocks]
        future_quotes = {}
        if futures_to_quote:
            future_quotes = kite.quote(futures_to_quote)

        iv_results = []
        unwinding_results = []
        highest_oi_results = []
        highest_oi_change_results = []
        market_is_open = is_market_open()

        for i, stock_symbol in enumerate(fno_stocks):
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

            # --- IV and OI Calculation ---
            stock_options = [inst for inst in all_instruments if
                             inst['name'] == stock_symbol and inst['expiry'] == expiry_date and inst[
                                 'instrument_type'] in ['CE', 'PE']]
            if not stock_options: continue

            highest_iv = 0
            best_iv_option = None
            highest_oi = 0
            best_oi_option = None
            highest_oi_change = 0
            best_oi_change_option = None

            option_symbols_to_quote = [f"NFO:{opt['tradingsymbol']}" for opt in stock_options]

            all_option_quotes = {}
            batch_size = 200
            for j in range(0, len(option_symbols_to_quote), batch_size):
                batch = option_symbols_to_quote[j:j + batch_size]
                all_option_quotes.update(kite.quote(batch))
                time.sleep(0.35)

            for option in stock_options:
                try:
                    option_quote = all_option_quotes.get(f"NFO:{option['tradingsymbol']}")
                    if not option_quote: continue

                    # --- OI Calculations ---
                    current_oi = option_quote.get('oi', 0)
                    current_oi_change = option_quote.get('oi_day_change', 0)

                    if current_oi > highest_oi:
                        highest_oi = current_oi
                        best_oi_option = {'stock': stock_symbol, 'strike': option['strike'],
                                          'type': option['instrument_type'], 'oi': current_oi,
                                          'oi_change': current_oi_change}

                    if abs(current_oi_change) > abs(highest_oi_change):
                        highest_oi_change = current_oi_change
                        best_oi_change_option = {'stock': stock_symbol, 'strike': option['strike'],
                                                 'type': option['instrument_type'], 'oi': current_oi,
                                                 'oi_change': current_oi_change}

                    # --- IV Calculation ---
                    if option_quote.get('volume', 0) == 0: continue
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
                        best_iv_option = {'stock': stock_symbol, 'strike': K, 'type': option['instrument_type'],
                                          'iv': highest_iv * 100, 'ltp': market_price, 'spot': S}
                except Exception:
                    continue

            if best_iv_option: iv_results.append(best_iv_option)
            if best_oi_option: highest_oi_results.append(best_oi_option)
            if best_oi_change_option: highest_oi_change_results.append(best_oi_change_option)

        # --- Save All Results to Redis ---
        redis_client.set('iv_scanner_results', json.dumps(sorted(iv_results, key=lambda x: x['iv'], reverse=True)[:10]))
        redis_client.set('unwinding_scanner_results', json.dumps(
            sorted(unwinding_results, key=lambda x: x['abs_percentage_spread'], reverse=True)[:10]))
        redis_client.set('highest_oi_results',
                         json.dumps(sorted(highest_oi_results, key=lambda x: x['oi'], reverse=True)[:10]))
        redis_client.set('highest_oi_change_results', json.dumps(
            sorted(highest_oi_change_results, key=lambda x: abs(x['oi_change']), reverse=True)[:10]))

        scan_duration = time.time() - scan_start_time
        logger.info(f"IV, Spread & OI Scanner Worker: Scan complete in {scan_duration:.2f} seconds.")

    except Exception as e:
        logger.error(f"IV Scanner Worker: Error during scan: {e}", exc_info=True)


class Command(BaseCommand):
    help = 'Starts the background worker for calculating Implied Volatility and other metrics.'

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
