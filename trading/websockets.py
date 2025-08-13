# import logging
# import threading
# import time
# import json
# import redis
# import ssl
# from datetime import date, datetime
# from kiteconnect import KiteTicker, KiteConnect
# from django.conf import settings
# from trading.utils import get_redis_connection, get_kite

# # Initialize logger and Redis client
# logger = logging.getLogger(__name__)
# redis_client = get_redis_connection()

# # State for Live Scanner
# live_scanner_state = {
#     "gainers_of_the_day": [],
#     "losers_of_the_day": [],
#     "last_reset_date": None,
# }

# def json_datetime_serializer(obj):
#     """JSON serializer for objects not serializable by default json code."""
#     if isinstance(obj, (datetime, date)):
#         return obj.isoformat()
#     raise TypeError(f"Type {type(obj)} not serializable")

# def fetch_and_prepare_instruments(kite):
#     """
#     Fetch NSE instruments (equities and indices), prepare mappings, circuit limits,
#     and initial live data, then store everything in Redis.
#     """
#     instruments = kite.instruments("NSE")
#     inst_types = {"EQ", "INDICES", "INDEX"}

#     index_full_symbols = {f"NSE:{idx}" for idx in settings.INDEX_SYMBOLS}
#     stock_full_symbols = {f"NSE:{sym}" for sym in settings.STOCK_INDEX_MAPPING.keys()}
#     relevant_symbols = index_full_symbols.union(stock_full_symbols)

#     circuit_limits = {}
#     instrument_map = {}
#     live_data = {}

#     relevant_instruments = [
#         inst for inst in instruments
#         if inst.get('instrument_type') in inst_types
#            and f"{inst['exchange']}:{inst['tradingsymbol']}" in relevant_symbols
#     ]

#     full_symbol_list = [f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments]
#     quotes = {}
#     try:
#         quotes = kite.quote(full_symbol_list) or {}
#     except Exception as e:
#         logger.error(f"Error fetching quotes: {e}", exc_info=True)

#     for inst in relevant_instruments:
#         full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"
#         token = str(inst['instrument_token'])
#         is_index = full_symbol in index_full_symbols
#         instrument_map[token] = {
#             'symbol': inst['tradingsymbol'],
#             'full_symbol': full_symbol,
#             'is_index': is_index
#         }
#         circuit_limits[inst['tradingsymbol']] = {
#             'upper': inst.get('upper_circuit_limit', float('inf')),
#             'lower': inst.get('lower_circuit_limit', -float('inf'))
#         }
#         if full_symbol in quotes:
#             q = quotes[full_symbol]
#             ohlc = q.get('ohlc', {})
#             prev_close = ohlc.get('close', 0)
#             ltp = q.get('last_price', 0)
#             change = ((ltp - prev_close) / prev_close * 100) if prev_close else 0
#             live_data[token] = {
#                 'symbol': inst['tradingsymbol'],
#                 'ltp': ltp,
#                 'change': change,
#                 'day_high': ohlc.get('high', 0),
#                 'day_low': ohlc.get('low', 0),
#                 'prev_close': prev_close,
#                 'sector': inst['tradingsymbol'] if is_index else settings.STOCK_INDEX_MAPPING.get(inst['tradingsymbol'], 'N/A')
#             }
#     try:
#         redis_client.set('instrument_map', json.dumps(instrument_map))
#         redis_client.set('live_data', json.dumps(live_data))
#         redis_client.set('circuit_limits', json.dumps(circuit_limits))
#         logger.info(f"Prepared {len(instrument_map)} instruments (stocks+indices) in Redis.")
#     except Exception as e:
#         logger.error(f"Error storing instrument data in Redis: {e}", exc_info=True)

# def process_data_for_dashboard():
#     """Periodically process live data to update dashboard metrics."""
#     while True:
#         time.sleep(0.2) # Update 5 times per second
#         if not redis_client:
#             continue

#         try:
#             live_data_raw = redis_client.get('live_data')
#             instrument_map_raw = redis_client.get('instrument_map')
#             if not live_data_raw or not instrument_map_raw:
#                 continue

#             live_data = json.loads(live_data_raw)
#             instrument_map = json.loads(instrument_map_raw)

#             all_stocks_data = []
#             sector_data_list = []

#             for token, data in live_data.items():
#                 instrument_info = instrument_map.get(str(token))
#                 if not instrument_info:
#                     continue

#                 if instrument_info.get('is_index'):
#                     sector_data_list.append(data)
#                 else:
#                     stock_data = data.copy()
#                     stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
#                     all_stocks_data.append(stock_data)

#             if all_stocks_data:
#                 top_gainers = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
#                 redis_client.set('top_gainers', json.dumps(top_gainers[:10]))

#                 losers_only = [s for s in all_stocks_data if s.get('change', 0) < 0]
#                 top_losers = sorted(losers_only, key=lambda x: x.get('change', 0))
#                 redis_client.set('top_losers', json.dumps(top_losers[:10]))

#             if sector_data_list:
#                 top_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
#                 redis_client.set('top_sectors', json.dumps(top_sectors[:5]))

#                 falling_sectors = [s for s in sector_data_list if s.get('change', 0) < 0]
#                 bottom_sectors = sorted(falling_sectors, key=lambda x: x.get('change', 0))
#                 redis_client.set('bottom_sectors', json.dumps(bottom_sectors[:5]))

#             redis_client.set('initial_data_loaded', 'true')
#         except Exception as e:
#             logger.error(f"Error in process_data_for_dashboard: {e}")

# def process_data_for_live_scanner():
#     """Track top gainers and losers from Nifty 50 stocks daily."""
#     while True:
#         time.sleep(1)
#         if not redis_client:
#             continue
#         try:
#             today = date.today()
#             if live_scanner_state["last_reset_date"] != today:
#                 logger.info("LIVE SCANNER: New day. Resetting leaderboard.")
#                 live_scanner_state["gainers_of_the_day"] = []
#                 live_scanner_state["losers_of_the_day"] = []
#                 live_scanner_state["last_reset_date"] = today

#             live_data_raw = redis_client.get('live_data')
#             if not live_data_raw:
#                 continue

#             live_data = json.loads(live_data_raw)
#             nifty50_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY50_STOCKS]
#             if not nifty50_live_data:
#                 continue

#             top_gainer = max(nifty50_live_data, key=lambda x: x.get('change', -99))
#             top_loser = min(nifty50_live_data, key=lambda x: x.get('change', 99))
#             now_time = datetime.now().strftime('%H:%M:%S')

#             if not any(g['symbol'] == top_gainer['symbol'] for g in live_scanner_state["gainers_of_the_day"]):
#                 live_scanner_state["gainers_of_the_day"].append({
#                     'symbol': top_gainer['symbol'], 'change': top_gainer['change'], 'first_seen': now_time
#                 })
#             if not any(l['symbol'] == top_loser['symbol'] for l in live_scanner_state["losers_of_the_day"]):
#                 live_scanner_state["losers_of_the_day"].append({
#                     'symbol': top_loser['symbol'], 'change': top_loser['change'], 'first_seen': now_time
#                 })
#             for g in live_scanner_state["gainers_of_the_day"]:
#                 if g['symbol'] == top_gainer['symbol']: g['change'] = top_gainer['change']
#             for l in live_scanner_state["losers_of_the_day"]:
#                 if l['symbol'] == top_loser['symbol']: l['change'] = top_loser['change']

#             result = {
#                 'gainers': sorted(live_scanner_state["gainers_of_the_day"], key=lambda x: x['first_seen']),
#                 'losers' : sorted(live_scanner_state["losers_of_the_day"],  key=lambda x: x['first_seen'])
#             }
#             redis_client.set('live_scanner_results', json.dumps(result))
#         except Exception as e:
#             logger.error(f"Error in process_data_for_live_scanner: {e}")

# def on_ticks(ws, ticks):
#     """Handle incoming WebSocket ticks and update live data in Redis."""
#     if not redis_client:
#         return
#     try:
#         redis_client.publish('ticks_channel', json.dumps(ticks, default=json_datetime_serializer))
#         live_data_raw = redis_client.get('live_data')
#         live_data = json.loads(live_data_raw) if live_data_raw else {}

#         for tick in ticks:
#             token = str(tick['instrument_token'])
#             if token not in live_data:
#                 continue

#             prev_close = live_data[token]['prev_close']
#             ltp = tick['last_price']
#             live_data[token]['ltp'] = ltp
#             live_data[token]['change'] = ((ltp - prev_close) / prev_close * 100) if prev_close else 0
#             if 'ohlc' in tick:
#                 live_data[token]['day_high'] = tick['ohlc']['high']
#                 live_data[token]['day_low'] = tick['ohlc']['low']
#         redis_client.set('live_data', json.dumps(live_data))
#     except Exception as e:
#         logger.error(f"Error in on_ticks: {e}")

# def on_connect(ws, response, instruments_to_subscribe):
#     logger.info("--- WebSocket Connected Successfully ---")
#     redis_client.set('websocket_status', 'running')
#     ws.subscribe(instruments_to_subscribe)
#     ws.set_mode(ws.MODE_FULL, instruments_to_subscribe)
#     logger.info(f"Subscribed to {len(instruments_to_subscribe)} instruments.")

# def on_close(ws, code, reason):
#     logger.info(f"WebSocket Closed: {code} - {reason}")
#     redis_client.set('websocket_status', 'stopped')

# def on_error(ws, code, reason):
#     logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
#     redis_client.set('websocket_status', 'error')

# def start_websocket_thread(account):
#     logger.info("Background WebSocket thread started.")
    
#     # --- FIX: Start the dashboard processor in its own continuous loop ---
#     dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
#     live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)
#     dashboard_thread.start()
#     live_scanner_thread.start()

#     while True:
#         try:
#             logger.info("Preparing instruments for WebSocket...")
#             kite = get_kite(account)
#             if not kite:
#                 raise RuntimeError("Could not initialize KiteConnect")

#             all_instruments = kite.instruments("NSE")
#             stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
#             track_list = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
#             instrument_tokens = [
#                 inst['instrument_token']
#                 for inst in all_instruments
#                 if f"{inst['exchange']}:{inst['tradingsymbol']}" in track_list
#             ]

#             fetch_and_prepare_instruments(kite)
#             kws = KiteTicker(account.api_key, account.access_token)
#             kws.on_ticks = on_ticks
#             kws.on_connect = lambda ws, resp: on_connect(ws, resp, instrument_tokens)
#             kws.on_close = on_close
#             kws.on_error = on_error

#             logger.info("Connecting to KiteTicker…")
#             kws.connect(threaded=True)
            
#             # Keep the main thread alive while the kws thread runs in the background
#             while kws.is_connected():
#                 time.sleep(1)

#         except Exception as e:
#             logger.error(f"WebSocket connection failed: {e}. Retrying in 10s…")
#             redis_client.set('websocket_status', 'error')
#             time.sleep(10)

import logging
import threading
import time
import json
import redis
import ssl
from datetime import date, datetime
from kiteconnect import KiteTicker, KiteConnect
from django.conf import settings
from trading.utils import get_redis_connection, get_kite

# Initialize logger and Redis client
logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# State for Live Scanner
live_scanner_state = {
    "gainers_of_the_day": [],
    "losers_of_the_day": [],
    "last_reset_date": None,
}

def json_datetime_serializer(obj):
    """JSON serializer for objects not serializable by default json code."""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")

def fetch_and_prepare_instruments(kite):
    """
    Fetch NSE instruments, prepare mappings, circuit limits,
    and initial live data, then store everything in Redis.
    """
    instruments = kite.instruments("NSE")
    inst_types = {"EQ", "INDICES", "INDEX"}

    index_full_symbols = {f"NSE:{idx}" for idx in settings.INDEX_SYMBOLS}
    stock_full_symbols = {f"NSE:{sym}" for sym in settings.STOCK_INDEX_MAPPING.keys()}
    relevant_symbols = index_full_symbols.union(stock_full_symbols)

    circuit_limits = {}
    instrument_map = {}
    live_data = {}

    relevant_instruments = [
        inst for inst in instruments
        if inst.get('instrument_type') in inst_types
           and f"{inst['exchange']}:{inst['tradingsymbol']}" in relevant_symbols
    ]

    full_symbol_list = [f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments]
    quotes = {}
    try:
        quotes = kite.quote(full_symbol_list) or {}
    except Exception as e:
        logger.error(f"Error fetching quotes: {e}", exc_info=True)

    for inst in relevant_instruments:
        full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"
        token = str(inst['instrument_token'])
        is_index = full_symbol in index_full_symbols
        instrument_map[token] = {
            'symbol': inst['tradingsymbol'],
            'full_symbol': full_symbol,
            'is_index': is_index
        }
        circuit_limits[inst['tradingsymbol']] = {
            'upper': inst.get('upper_circuit_limit', float('inf')),
            'lower': inst.get('lower_circuit_limit', -float('inf'))
        }
        if full_symbol in quotes:
            q = quotes[full_symbol]
            ohlc = q.get('ohlc', {})
            prev_close = ohlc.get('close', 0)
            ltp = q.get('last_price', 0)
            change = ((ltp - prev_close) / prev_close * 100) if prev_close else 0
            live_data[token] = {
                'symbol': inst['tradingsymbol'],
                'ltp': ltp,
                'change': change,
                'day_high': ohlc.get('high', 0),
                'day_low': ohlc.get('low', 0),
                'prev_close': prev_close,
                'sector': inst['tradingsymbol'] if is_index else settings.STOCK_INDEX_MAPPING.get(inst['tradingsymbol'], 'N/A')
            }
    try:
        redis_client.set('instrument_map', json.dumps(instrument_map))
        redis_client.set('live_data', json.dumps(live_data))
        redis_client.set('circuit_limits', json.dumps(circuit_limits))
        logger.info(f"Prepared {len(instrument_map)} instruments (stocks+indices) in Redis.")
    except Exception as e:
        logger.error(f"Error storing instrument data in Redis: {e}", exc_info=True)

def process_data_for_dashboard():
    """Periodically process live data to update dashboard metrics."""
    while True:
        time.sleep(0.2) # Update 5 times per second
        if not redis_client:
            continue
        # ... (rest of the function is correct)

def process_data_for_live_scanner():
    """Track top gainers and losers from Nifty 50 stocks daily."""
    # ... (This function is correct)

def on_ticks(ws, ticks):
    """Handle incoming WebSocket ticks and update live data in Redis."""
    # ... (This function is correct)

def on_connect(ws, response, instruments_to_subscribe):
    logger.info("--- WebSocket Connected Successfully ---")
    redis_client.set('websocket_status', 'running')
    ws.subscribe(instruments_to_subscribe)
    ws.set_mode(ws.MODE_FULL, instruments_to_subscribe)
    logger.info(f"Subscribed to {len(instruments_to_subscribe)} instruments.")

def on_close(ws, code, reason):
    logger.info(f"WebSocket Closed: {code} - {reason}")
    redis_client.set('websocket_status', 'stopped')

def on_error(ws, code, reason):
    logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
    redis_client.set('websocket_status', 'error')

def start_websocket_thread(account):
    logger.info("Background WebSocket thread started.")
    
    dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
    live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)
    dashboard_thread.start()
    live_scanner_thread.start()

    # --- FIX: Exponential Backoff Logic ---
    retry_delay = 2  # Start with a 2-second delay
    max_delay = 60 # Cap the delay at 60 seconds

    while True:
        try:
            logger.info("Preparing instruments for WebSocket...")
            kite = get_kite(account)
            if not kite:
                raise RuntimeError("Could not initialize KiteConnect")

            all_instruments = kite.instruments("NSE")
            stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
            track_list = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
            instrument_tokens = [
                inst['instrument_token']
                for inst in all_instruments
                if f"{inst['exchange']}:{inst['tradingsymbol']}" in track_list
            ]

            fetch_and_prepare_instruments(kite)
            kws = KiteTicker(account.api_key, account.access_token)
            kws.on_ticks = on_ticks
            kws.on_connect = lambda ws, resp: on_connect(ws, resp, instrument_tokens)
            kws.on_close = on_close
            kws.on_error = on_error

            logger.info("Connecting to KiteTicker…")
            kws.connect(threaded=True)
            
            # If connection is successful, reset the retry delay
            retry_delay = 2 
            
            while kws.is_connected():
                time.sleep(1)

        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in {retry_delay}s…")
            redis_client.set('websocket_status', 'error')
            time.sleep(retry_delay)
            # Double the delay for the next attempt, up to the max delay
            retry_delay = min(retry_delay * 2, max_delay)
