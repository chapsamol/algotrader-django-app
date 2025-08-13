# =============================================================================
# trading/websockets.py
# =============================================================================
import logging
import threading
import time
import json
import redis
import ssl
from datetime import date, datetime
from kiteconnect import KiteTicker
from django.conf import settings
from trading.utils import get_redis_connection, get_kite, is_market_open
from tenacity import retry, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

def json_datetime_serializer(obj):
    """JSON serializer for objects not serializable by default json code."""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
def fetch_and_prepare_instruments(kite):
    """
    Fetch and prepare instrument data, enrich it with sector and F&O info,
    and store it in Redis. This now correctly processes both stocks and indices.
    """
    if not redis_client:
        raise Exception("Redis client not available.")

    logger.info("Fetching instruments, initial OHLC, F&O status, and circuit limits...")
    
    # --- 1. Fetch All Necessary Instrument Lists ---
    nse_instruments = kite.instruments("NSE")
    nfo_instruments = kite.instruments("NFO")
    fno_symbols = {inst['name'] for inst in nfo_instruments if inst['instrument_type'] in ['FUT', 'CE', 'PE']}

    # --- 2. Build Master List of All Symbols to Track ---
    all_stock_symbols = set(settings.STOCK_INDEX_MAPPING.keys()) | set(settings.NIFTY500_STOCKS)
    all_index_symbols = set(settings.INDEX_SYMBOLS)

    # --- 3. Prepare Data Dictionaries ---
    instrument_map = {}
    live_data = {}
    circuit_limits = {}
    
    full_symbol_list_for_quote = []

    for inst in nse_instruments:
        symbol = inst['tradingsymbol']
        # The Kite API can use 'INDICES' or 'INDEX' for the instrument type.
        is_stock_to_track = inst['instrument_type'] == 'EQ' and symbol in all_stock_symbols
        is_index_to_track = inst['instrument_type'] in ['INDICES', 'INDEX'] and symbol in all_index_symbols
        
        if is_stock_to_track or is_index_to_track:
            full_symbol = f"{inst['exchange']}:{symbol}"
            full_symbol_list_for_quote.append(full_symbol)
            
            instrument_map[str(inst['instrument_token'])] = {
                'symbol': symbol,
                'full_symbol': full_symbol,
                'is_index': is_index_to_track
            }
            
            if is_stock_to_track:
                circuit_limits[symbol] = {
                    'upper': inst.get('upper_circuit_limit', float('inf')),
                    'lower': inst.get('lower_circuit_limit', 0.0)
                }

    # --- 4. Fetch Initial Prices and Enrich Data ---
    quotes = kite.quote(full_symbol_list_for_quote)

    for token, data in instrument_map.items():
        symbol = data['symbol']
        full_symbol = data['full_symbol']
        
        if quotes and full_symbol in quotes:
            quote_data = quotes[full_symbol]
            prev_close = quote_data['ohlc']['close']
            ltp = quote_data['last_price']
            change = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0

            live_data[token] = {
                'symbol': symbol,
                'ltp': ltp,
                'change': change,
                'day_high': quote_data['ohlc']['high'],
                'day_low': quote_data['ohlc']['low'],
                'prev_close': prev_close,
                'is_fno': symbol in fno_symbols,
                'sector': settings.STOCK_INDEX_MAPPING.get(symbol, 'N/A'),
                'is_index': data['is_index']
            }

    # --- 5. Save Everything to Redis ---
    redis_client.set('instrument_map', json.dumps(instrument_map))
    redis_client.set('live_data', json.dumps(live_data))
    redis_client.set('circuit_limits', json.dumps(circuit_limits))
    logger.info(f"Prepared and stored {len(instrument_map)} instruments in Redis.")
    return instrument_map

def process_data_for_dashboard():
    """
    Continuously processes the live data to find the top 10 gainers/losers
    and top/bottom sectors, then saves them to Redis for the dashboard.
    """
    while True:
        time.sleep(2)
        if not redis_client:
            continue
        try:
            live_data_raw = redis_client.get('live_data')
            if not live_data_raw:
                continue

            live_data = json.loads(live_data_raw)
            
            all_stocks = [data for data in live_data.values() if not data.get('is_index')]
            all_sectors = [data for data in live_data.values() if data.get('is_index')]

            sorted_stocks = sorted(all_stocks, key=lambda x: x.get('change', 0), reverse=True)
            sorted_sectors = sorted(all_sectors, key=lambda x: x.get('change', 0), reverse=True)

            top_gainers = [s for s in sorted_stocks if s.get('change', 0) > 0][:10]
            top_losers = sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:10]

            top_gaining_sectors = [s for s in sorted_sectors if s.get('change', 0) > 0][:5]
            top_falling_sectors = sorted([s for s in sorted_sectors if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:5]
            
            redis_client.set('top_gainers', json.dumps(top_gainers))
            redis_client.set('top_losers', json.dumps(top_losers))
            redis_client.set('top_sectors', json.dumps(top_gaining_sectors))
            redis_client.set('bottom_sectors', json.dumps(top_falling_sectors))

        except Exception as e:
            logger.error(f"Error in process_data_for_dashboard: {e}")

def process_data_for_live_scanner():
    """Tracks top gainers and losers from Nifty 500 stocks daily using Redis for state."""
    eod_calculation_done_today = False
    while True:
        time.sleep(1)
        if not redis_client:
            continue

        try:
            today_str = date.today().isoformat()
            gainers_key = f"live_scanner:gainers:{today_str}"
            losers_key = f"live_scanner:losers:{today_str}"
            eod_gainers_key = f"eod_scanner:gainers:{today_str}"
            eod_losers_key = f"eod_scanner:losers:{today_str}"

            if is_market_open():
                eod_calculation_done_today = False
                live_data_raw = redis_client.get('live_data')
                if not live_data_raw: continue

                live_data = json.loads(live_data_raw)
                nifty500_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY500_STOCKS]
                if not nifty500_live_data: continue

                top_gainer = max(nifty500_live_data, key=lambda x: x.get('change', -99))
                top_loser = min(nifty500_live_data, key=lambda x: x.get('change', 99))
                now_time = datetime.now().strftime('%H:%M:%S')

                if not redis_client.hexists(gainers_key, top_gainer['symbol']):
                    logger.info(f"LIVE SCANNER: New top gainer found: {top_gainer['symbol']}")
                    redis_client.hset(gainers_key, top_gainer['symbol'], json.dumps({'first_seen': now_time, 'change': top_gainer['change']}))
                
                if not redis_client.hexists(losers_key, top_loser['symbol']):
                    logger.info(f"LIVE SCANNER: New top loser found: {top_loser['symbol']}")
                    redis_client.hset(losers_key, top_loser['symbol'], json.dumps({'first_seen': now_time, 'change': top_loser['change']}))

            elif not eod_calculation_done_today:
                logger.info("Market is closed. Running End-of-Day Nifty 500 performance calculation...")
                live_data_raw = redis_client.get('live_data')
                if not live_data_raw: continue
                
                live_data = json.loads(live_data_raw)
                nifty500_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY500_STOCKS]
                
                sorted_stocks = sorted(nifty500_live_data, key=lambda x: x.get('change', 0), reverse=True)
                
                final_top_10_gainers = sorted_stocks[:10]
                final_top_10_losers = sorted(sorted_stocks, key=lambda x: x.get('change', 0))[:10]

                redis_client.set(eod_gainers_key, json.dumps(final_top_10_gainers))
                redis_client.set(eod_losers_key, json.dumps(final_top_10_losers))
                redis_client.expire(eod_gainers_key, 86400)
                redis_client.expire(eod_losers_key, 86400)
                
                eod_calculation_done_today = True
                logger.info("Successfully calculated and cached EOD Nifty 500 performance.")

        except Exception as e:
            logger.error(f"Error in process_data_for_live_scanner: {e}")

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
def on_ticks(ws, ticks):
    """Handle incoming WebSocket ticks and update live data in Redis efficiently."""
    if not redis_client: return

    try:
        redis_client.publish('ticks_channel', json.dumps(ticks))

        pipe = redis_client.pipeline()
        live_data_raw = redis_client.get('live_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}

        for tick in ticks:
            token = str(tick['instrument_token'])
            if token in live_data:
                # Ensure day_high and day_low exist to avoid KeyErrors
                if 'day_high' not in live_data[token] or 'day_low' not in live_data[token]:
                    continue

                ltp = tick['last_price']
                prev_close = live_data[token]['prev_close']
                
                # Update core values
                live_data[token]['ltp'] = ltp
                live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0

                # --- FIX APPLIED HERE ---
                # Manually update day's high and low
                live_data[token]['day_high'] = max(live_data[token]['day_high'], ltp)
                live_data[token]['day_low']  = min(live_data[token]['day_low'], ltp)

                # You can still use the ohlc packet if it arrives, as it might be more accurate
                if 'ohlc' in tick:
                    live_data[token]['day_high'] = tick['ohlc']['high']
                    live_data[token]['day_low']  = tick['ohlc']['low']
        
        pipe.set('live_data', json.dumps(live_data))
        pipe.execute()
    except Exception as e:
        logger.error(f"Error in on_ticks: {e}")

def on_connect(ws, response, instruments_to_subscribe):
    logger.info("--- WebSocket Connected Successfully ---")
    redis_client.set('websocket_status', 'running')
    ws.subscribe(instruments_to_subscribe)
    ws.set_mode(ws.MODE_FULL, instruments_to_subscribe)
    logger.info(f"Subscribed to {len(instruments_to_subscribe)} instruments.")

def on_close(ws, code, reason):
    logger.info(f"WebSocket Closed: {code} - {reason}")
    redis_client.set('websocket_status', 'stopped')

def start_websocket_thread(account):
    """Start WebSocket client and background processing threads."""
    logger.info("Background WebSocket thread started.")
    
    dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
    live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)
    dashboard_thread.start()
    live_scanner_thread.start()

    kws = None
    while True:
        try:
            kite = get_kite(account)
            if not kite:
                raise Exception("Could not initialize KiteConnect.")

            instrument_map = fetch_and_prepare_instruments(kite)
            if not instrument_map:
                raise Exception("Failed to prepare instruments.")
                
            instruments_to_subscribe = [int(token) for token in instrument_map.keys()]

            kws = KiteTicker(account.api_key, account.access_token)
            kws.on_ticks = on_ticks
            kws.on_connect = lambda ws, response: on_connect(ws, response, instruments_to_subscribe)
            kws.on_close = on_close
            
            logger.info("Connecting to Kite Ticker...")
            kws.connect(threaded=True)
            
            while kws.is_connected():
                time.sleep(10)

        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")
            if kws:
                kws.close(code=1000, reason='reconnecting')
            time.sleep(10)
