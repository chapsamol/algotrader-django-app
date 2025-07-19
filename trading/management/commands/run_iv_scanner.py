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
from trading.utils import get_kite, get_last_thursday_of_month, implied_volatility, is_market_open, get_redis_connection, get_strike_step
from kiteconnect import KiteConnect
from django.conf import settings

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

def run_iv_scan(kite):
    if not redis_client:
        logger.error("IV Scanner Worker: No Redis connection. Aborting scan.")
        return

    scan_start_time = time.time()
    logger.info("IV Scanner Worker: Starting full scan...")
    try:
        today = datetime.now()
        expiry_date = get_last_thursday_of_month(today.year, today.month)
        
        all_instruments = kite.instruments("NFO")
        fno_stocks = sorted(list(set(inst['name'] for inst in all_instruments if inst['instrument_type'] in ['CE', 'PE'])))
        
        spot_quotes = kite.quote([f"NSE:{stock}" for stock in fno_stocks])
        
        future_month_str = expiry_date.strftime('%y%b').upper()
        futures_to_quote = [f"NFO:{stock}{future_month_str}FUT" for stock in fno_stocks]
        future_quotes = kite.quote(futures_to_quote) if futures_to_quote else {}

        unwinding_results = []
        market_is_open = is_market_open()
        
        # --- Stage 1: Get all Spot vs Future Spreads ---
        for stock_symbol in fno_stocks:
            stock_quote = spot_quotes.get(f"NSE:{stock_symbol}")
            if not stock_quote: continue
            
            S = stock_quote['last_price'] if market_is_open else stock_quote['ohlc']['close']
            if S == 0: continue
            
            future_instrument_name = f"NFO:{stock_symbol}{future_month_str}FUT"
            future_quote = future_quotes.get(future_instrument_name)
            if future_quote:
                future_price = future_quote['last_price'] if market_is_open else future_quote['ohlc']['close']
                if future_price > 0:
                    percentage_spread = ((future_price - S) / S) * 100
                    unwinding_results.append({
                        'stock': stock_symbol, 'spot_price': S, 'future_price': future_price,
                        'percentage_spread': percentage_spread, 'abs_percentage_spread': abs(percentage_spread)
                    })
        
        sorted_unwinding = sorted(unwinding_results, key=lambda x: x['abs_percentage_spread'], reverse=True)
        
        # --- Stage 2: Deep Analysis on Top 2 Stocks ---
        top_2_stocks_details = []
        for result in sorted_unwinding[:2]:
            try:
                stock_symbol = result['stock']
                S = result['spot_price']
                
                strike_list = sorted([inst['strike'] for inst in all_instruments if inst['name'] == stock_symbol and inst['expiry'] == expiry_date and inst['instrument_type'] == 'CE'])
                if not strike_list: continue
                
                atm_strike = min(strike_list, key=lambda x:abs(x-S))

                atm_call_instrument = next((inst for inst in all_instruments if inst['name'] == stock_symbol and inst['strike'] == atm_strike and inst['instrument_type'] == 'CE' and inst['expiry'] == expiry_date), None)
                atm_put_instrument = next((inst for inst in all_instruments if inst['name'] == stock_symbol and inst['strike'] == atm_strike and inst['instrument_type'] == 'PE' and inst['expiry'] == expiry_date), None)

                if not atm_call_instrument or not atm_put_instrument: continue
                
                atm_quotes = kite.quote([f"NFO:{atm_call_instrument['tradingsymbol']}", f"NFO:{atm_put_instrument['tradingsymbol']}"])
                
                call_quote = atm_quotes.get(f"NFO:{atm_call_instrument['tradingsymbol']}")
                put_quote = atm_quotes.get(f"NFO:{atm_put_instrument['tradingsymbol']}")

                if not call_quote or not put_quote: continue
                
                call_price = call_quote['last_price'] if market_is_open else call_quote['ohlc']['close']
                put_price = put_quote['last_price'] if market_is_open else put_quote['ohlc']['close']

                if call_price == 0 or put_price == 0: continue

                t = (datetime.combine(expiry_date, dt_time(15, 30)) - datetime.now()).total_seconds() / (365 * 24 * 60 * 60)
                
                iv_call = implied_volatility(call_price, S, atm_strike, t, 0.07, 'c')
                iv_put = implied_volatility(put_price, S, atm_strike, t, 0.07, 'p')

                if not iv_call or not iv_put: continue
                
                avg_iv = (iv_call + iv_put) / 2
                monthly_move = (S * (avg_iv * math.sqrt(30/365)))
                
                sd1_upper = S + monthly_move
                sd1_lower = S - monthly_move
                sd2_upper = S + (2 * monthly_move)
                sd2_lower = S - (2 * monthly_move)
                sd3_upper = S + (3 * monthly_move)
                sd3_lower = S - (3 * monthly_move)

                step = get_strike_step(S)

                top_2_stocks_details.append({
                    'stock': stock_symbol, 'spot': S, 'atm_iv': avg_iv * 100, 'monthly_move': monthly_move,
                    'sd1_upper': sd1_upper, 'sd1_lower': sd1_lower,
                    'sd2_upper': sd2_upper, 'sd2_lower': sd2_lower,
                    'sd3_upper': sd3_upper, 'sd3_lower': sd3_lower,
                    'sd1_call_strike': math.ceil(sd1_upper / step) * step,
                    'sd1_put_strike': math.floor(sd1_lower / step) * step,
                    'sd2_call_strike': math.ceil(sd2_upper / step) * step,
                    'sd2_put_strike': math.floor(sd2_lower / step) * step,
                })
                time.sleep(0.3)
            except Exception as e:
                logger.error(f"IV Scanner: Failed deep analysis for {result.get('stock', 'Unknown')}. Error: {e}")
                continue
        
        final_data = {
            'unwinding_results': sorted_unwinding[:10],
            'top_stocks_details': top_2_stocks_details,
            'last_updated': datetime.now().isoformat()
        }
        redis_client.set('volatility_scanner_data', json.dumps(final_data))
        
        logger.info(f"IV & Spread Scanner Worker: Scan complete in {time.time() - scan_start_time:.2f} seconds.")

    except Exception as e:
        logger.error(f"IV Scanner Worker: Error during scan: {e}", exc_info=True)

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
