# # import logging
# # import threading
# # import time
# # import json
# # import redis
# # import ssl
# # from datetime import date, datetime
# # from kiteconnect import KiteTicker, KiteConnect
# # from django.conf import settings
# # from trading.utils import get_redis_connection, get_kite

# # # Initialize logger and Redis client
# # logger = logging.getLogger(__name__)
# # redis_client = get_redis_connection()

# # # State for Live Scanner
# # live_scanner_state = {
# #     "gainers_of_the_day": [],  # List of dictionaries for top gainers
# #     "losers_of_the_day": [],   # List of dictionaries for top losers
# #     "last_reset_date": None,   # Date of last reset
# # }

# # def json_datetime_serializer(obj):
# #     """JSON serializer for objects not serializable by default json code."""
# #     if isinstance(obj, (datetime, date)):
# #         return obj.isoformat()
# #     raise TypeError(f"Type {type(obj)} not serializable")

# # def fetch_and_prepare_instruments(kite):
# #     """
# #     Fetch NSE instruments (equities and indices), prepare mappings, circuit limits,
# #     and initial live data, then store everything in Redis.
# #     """
# #     # Fetch raw instrument list
# #     instruments = kite.instruments("NSE")
# #     # Consider both stocks (EQ) and index instruments
# #     inst_types = {"EQ", "INDICES"}

# #     # Build full-symbol sets for indices and stocks
# #     index_full_symbols = {f"NSE:{idx}" for idx in settings.INDEX_SYMBOLS}
# #     stock_full_symbols = {f"NSE:{sym}" for sym in settings.STOCK_INDEX_MAPPING.keys()}
# #     relevant_symbols = index_full_symbols.union(stock_full_symbols)

# #     circuit_limits = {}
# #     instrument_map = {}
# #     live_data = {}

# #     # Filter relevant instruments
# #     relevant_instruments = [
# #         inst for inst in instruments
# #         if inst.get('instrument_type') in inst_types
# #            and f"{inst['exchange']}:{inst['tradingsymbol']}" in relevant_symbols
# #     ]

# #     # Batch-fetch quotes for all relevant symbols
# #     full_symbol_list = [f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments]
# #     quotes = {}
# #     try:
# #         quotes = kite.quote(full_symbol_list) or {}
# #     except Exception as e:
# #         logger.error(f"Error fetching quotes: {e}", exc_info=True)

# #     for inst in relevant_instruments:
# #         full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"
# #         token = str(inst['instrument_token'])

# #         # Determine if this is an index
# #         is_index = full_symbol in index_full_symbols
# #         instrument_map[token] = {
# #             'symbol': inst['tradingsymbol'],
# #             'full_symbol': full_symbol,
# #             'is_index': is_index
# #         }

# #         # Set circuit limits by symbol
# #         circuit_limits[inst['tradingsymbol']] = {
# #             'upper': inst.get('upper_circuit_limit', float('inf')),
# #             'lower': inst.get('lower_circuit_limit', -float('inf'))
# #         }

# #         # Prepare initial live data if we have quote
# #         if full_symbol in quotes:
# #             q = quotes[full_symbol]
# #             ohlc = q.get('ohlc', {})
# #             prev_close = ohlc.get('close', 0)
# #             ltp = q.get('last_price', 0)
# #             change = ((ltp - prev_close) / prev_close * 100) if prev_close else 0

# #             live_data[token] = {
# #                 'symbol': inst['tradingsymbol'],
# #                 'ltp': ltp,
# #                 'change': change,
# #                 'day_high': ohlc.get('high', 0),
# #                 'day_low': ohlc.get('low', 0),
# #                 'prev_close': prev_close,
# #                 'sector': inst['tradingsymbol'] if is_index else settings.STOCK_INDEX_MAPPING.get(inst['tradingsymbol'], 'N/A')
# #             }

# #     # Persist to Redis
# #     try:
# #         redis_client.set('instrument_map', json.dumps(instrument_map))
# #         redis_client.set('live_data',    json.dumps(live_data))
# #         redis_client.set('circuit_limits', json.dumps(circuit_limits))
# #         logger.info(f"Prepared {len(instrument_map)} instruments (stocks+indices) in Redis.")
# #     except Exception as e:
# #         logger.error(f"Error storing instrument data in Redis: {e}", exc_info=True)
# # def process_data_for_dashboard():
# #     """Periodically process live data to update dashboard metrics."""
# #     while True:
# #         time.sleep(5)
# #         if not redis_client:
# #             continue

# #         try:
# #             live_data_raw = redis_client.get('live_data')
# #             instrument_map_raw = redis_client.get('instrument_map')
# #             if not live_data_raw or not instrument_map_raw:
# #                 continue

# #             live_data = json.loads(live_data_raw)
# #             instrument_map = json.loads(instrument_map_raw)

# #             all_stocks_data = []
# #             sector_data_list = []

# #             for token, data in live_data.items():
# #                 instrument_info = instrument_map.get(str(token))
# #                 if not instrument_info:
# #                     continue

# #                 if instrument_info.get('is_index'):
# #                     sector_data_list.append(data)
# #                 else:
# #                     stock_data = data.copy()
# #                     stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
# #                     all_stocks_data.append(stock_data)

# #             if all_stocks_data:
# #                 sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
# #                 redis_client.set('top_gainers', json.dumps(sorted_stocks[:10]))
# #                 redis_client.set('top_losers', json.dumps(
# #                     sorted([s for s in sorted_stocks if s.get('change', 0) < 0], 
# #                            key=lambda x: x.get('change', 0))[:10]
# #                 ))

# #             if sector_data_list:
# #                 sorted_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
# #                 redis_client.set('top_sectors', json.dumps(sorted_sectors[:5]))
# #                 redis_client.set('bottom_sectors', json.dumps(
# #                     sorted([s for s in sorted_sectors if s.get('change', 0) < 0], 
# #                            key=lambda x: x.get('change', 0))[:5]
# #                 ))

# #             redis_client.set('initial_data_loaded', 'true')
# #         except Exception as e:
# #             logger.error(f"Error in process_data_for_dashboard: {e}")

# # def process_data_for_live_scanner():
# #     """Track top gainers and losers from Nifty 50 stocks daily."""
# #     while True:
# #         time.sleep(1)
# #         if not redis_client:
# #             continue

# #         try:
# #             today = date.today()
# #             if live_scanner_state["last_reset_date"] != today:
# #                 logger.info("LIVE SCANNER: New day. Resetting leaderboard.")
# #                 live_scanner_state["gainers_of_the_day"] = []
# #                 live_scanner_state["losers_of_the_day"] = []
# #                 live_scanner_state["last_reset_date"] = today

# #             live_data_raw = redis_client.get('live_data')
# #             if not live_data_raw:
# #                 continue

# #             live_data = json.loads(live_data_raw)
# #             nifty50_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY50_STOCKS]
# #             if not nifty50_live_data:
# #                 continue

# #             top_gainer = max(nifty50_live_data, key=lambda x: x.get('change', -99))
# #             top_loser = min(nifty50_live_data, key=lambda x: x.get('change', 99))
# #             now_time = datetime.now().strftime('%H:%M:%S')

# #             if not any(g['symbol'] == top_gainer['symbol'] for g in live_scanner_state["gainers_of_the_day"]):
# #                 logger.info(f"LIVE SCANNER: New top gainer found: {top_gainer['symbol']}")
# #                 live_scanner_state["gainers_of_the_day"].append({
# #                     'symbol': top_gainer['symbol'],
# #                     'change': top_gainer['change'],
# #                     'first_seen': now_time
# #                 })

# #             if not any(l['symbol'] == top_loser['symbol'] for l in live_scanner_state["losers_of_the_day"]):
# #                 logger.info(f"LIVE SCANNER: New top loser found: {top_loser['symbol']}")
# #                 live_scanner_state["losers_of_the_day"].append({
# #                     'symbol': top_loser['symbol'],
# #                     'change': top_loser['change'],
# #                     'first_seen': now_time
# #                 })

# #             for gainer in live_scanner_state["gainers_of_the_day"]:
# #                 if gainer['symbol'] == top_gainer['symbol']:
# #                     gainer['change'] = top_gainer['change']

# #             for loser in live_scanner_state["losers_of_the_day"]:
# #                 if loser['symbol'] == top_loser['symbol']:
# #                     loser['change'] = top_loser['change']

# #             result = {
# #                 'gainers': sorted(live_scanner_state["gainers_of_the_day"], key=lambda x: x['first_seen']),
# #                 'losers': sorted(live_scanner_state["losers_of_the_day"], key=lambda x: x['first_seen'])
# #             }
# #             redis_client.set('live_scanner_results', json.dumps(result))
# #         except Exception as e:
# #             logger.error(f"Error in process_data_for_live_scanner: {e}")

# # def on_ticks(ws, ticks):
# #     """Handle incoming WebSocket ticks and update live data in Redis."""
# #     if not redis_client:
# #         return

# #     try:
# #         redis_client.publish('ticks_channel', json.dumps(ticks, default=json_datetime_serializer))
# #         live_data_raw = redis_client.get('live_data')
# #         live_data = json.loads(live_data_raw) if live_data_raw else {}

# #         for tick in ticks:
# #             token = str(tick['instrument_token'])
# #             ltp = tick['last_price']
# #             if token in live_data:
# #                 prev_close = live_data[token]['prev_close']
# #                 live_data[token]['ltp'] = ltp
# #                 live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
# #                 if 'ohlc' in tick:
# #                     live_data[token]['day_high'] = tick['ohlc']['high']
# #                     live_data[token]['day_low'] = tick['ohlc']['low']

# #         redis_client.set('live_data', json.dumps(live_data))
# #     except Exception as e:
# #         logger.error(f"Error in on_ticks: {e}")

# # def on_connect(ws, response, instruments_to_subscribe):
# #     """Handle WebSocket connection and subscribe to instruments."""
# #     logger.info("--- WebSocket Connected Successfully ---")
# #     if not redis_client:
# #         return

# #     redis_client.set('websocket_status', 'running')
# #     ws.subscribe(instruments_to_subscribe)
# #     ws.set_mode(ws.MODE_FULL, instruments_to_subscribe)
# #     logger.info(f"Subscribed to {len(instruments_to_subscribe)} instruments.")

# # def on_close(ws, code, reason):
# #     """Handle WebSocket closure."""
# #     logger.info(f"WebSocket Closed: {code} - {reason}")
# #     if redis_client:
# #         redis_client.set('websocket_status', 'stopped')

# # def on_error(ws, code, reason):
# #     """Handle WebSocket errors."""
# #     logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
# #     if redis_client:
# #         redis_client.set('websocket_status', 'error')

# # def start_websocket_thread(account):
# #     """Start WebSocket client and background processing threads."""
# #     logger.info("Background WebSocket thread started.")
    
# #     dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
# #     live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)
# #     dashboard_thread.start()
# #     live_scanner_thread.start()

# #     while True:
# #         try:
# #             logger.info("Preparing instruments for WebSocket...")
# #             kite = get_kite(account)
# #             if not kite:
# #                 raise Exception("Could not initialize KiteConnect from account object.")

# #             all_instruments = kite.instruments("NSE")
# #             stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
# #             all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
# #             instrument_tokens = [
# #                 inst['instrument_token'] for inst in all_instruments 
# #                 if f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track
# #             ]

# #             fetch_and_prepare_instruments(kite)
# #             kws = KiteTicker(account.api_key, account.access_token)
# #             kws.on_ticks = on_ticks
# #             kws.on_connect = lambda ws, response: on_connect(ws, response, instrument_tokens)
# #             kws.on_close = on_close
# #             kws.on_error = on_error

# #             logger.info("Connecting to Kite Ticker...")
# #             kws.connect(threaded=True)
# #             logger.info("KiteTicker is running in a background thread.")

# #             while True:
# #                 time.sleep(60)
# #         except Exception as e:
# #             logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")
# #             if redis_client:
# #                 redis_client.set('websocket_status', 'error')
# #             time.sleep(10)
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
#     "gainers_of_the_day": [],  # List of dictionaries for top gainers
#     "losers_of_the_day": [],   # List of dictionaries for top losers
#     "last_reset_date": None,   # Date of last reset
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
#     # Consider both stocks (EQ) and index instruments
#     # NB: KiteConnect can use either "INDEX" or "INDICES" for instrument_type
#     inst_types = {"EQ", "INDICES", "INDEX"}

#     index_full_symbols = {f"NSE:{idx}" for idx in settings.INDEX_SYMBOLS}
#     stock_full_symbols = {f"NSE:{sym}" for sym in settings.STOCK_INDEX_MAPPING.keys()}
#     relevant_symbols = index_full_symbols.union(stock_full_symbols)

#     circuit_limits = {}
#     instrument_map = {}
#     live_data = {}

#     # Filter relevant instruments
#     relevant_instruments = [
#         inst for inst in instruments
#         if inst.get('instrument_type') in inst_types
#            and f"{inst['exchange']}:{inst['tradingsymbol']}" in relevant_symbols
#     ]

#     # Batch-fetch quotes for all relevant symbols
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
#         redis_client.set('live_data',    json.dumps(live_data))
#         redis_client.set('circuit_limits', json.dumps(circuit_limits))
#         logger.info(f"Prepared {len(instrument_map)} instruments (stocks+indices) in Redis.")
#     except Exception as e:
#         logger.error(f"Error storing instrument data in Redis: {e}", exc_info=True)

# def process_data_for_dashboard():
#     """Periodically process live data to update dashboard metrics."""
#     while True:
#         time.sleep(5)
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
#                 sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
#                 redis_client.set('top_gainers', json.dumps(sorted_stocks[:10]))
#                 redis_client.set('top_losers', json.dumps(
#                     sorted([s for s in sorted_stocks if s.get('change', 0) < 0], 
#                            key=lambda x: x.get('change', 0))[:10]
#                 ))

#             if sector_data_list:
#                 sorted_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
#                 redis_client.set('top_sectors', json.dumps(sorted_sectors[:5]))
#                 redis_client.set('bottom_sectors', json.dumps(
#                     sorted([s for s in sorted_sectors if s.get('change', 0) < 0], 
#                            key=lambda x: x.get('change', 0))[:5]
#                 ))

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
#                     'symbol': top_gainer['symbol'],
#                     'change': top_gainer['change'],
#                     'first_seen': now_time
#                 })

#             if not any(l['symbol'] == top_loser['symbol'] for l in live_scanner_state["losers_of_the_day"]):
#                 live_scanner_state["losers_of_the_day"].append({
#                     'symbol': top_loser['symbol'],
#                     'change': top_loser['change'],
#                     'first_seen': now_time
#                 })

#             for g in live_scanner_state["gainers_of_the_day"]:
#                 if g['symbol'] == top_gainer['symbol']:
#                     g['change'] = top_gainer['change']

#             for l in live_scanner_state["losers_of_the_day"]:
#                 if l['symbol'] == top_loser['symbol']:
#                     l['change'] = top_loser['change']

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
#             live_data[token]['ltp']    = ltp
#             live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0

#             if 'ohlc' in tick:
#                 live_data[token]['day_high'] = tick['ohlc']['high']
#                 live_data[token]['day_low']  = tick['ohlc']['low']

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
#     dashboard_thread     = threading.Thread(target=process_data_for_dashboard,    daemon=True)
#     live_scanner_thread  = threading.Thread(target=process_data_for_live_scanner, daemon=True)
#     dashboard_thread.start()
#     live_scanner_thread.start()

#     while True:
#         try:
#             logger.info("Preparing instruments for WebSocket...")
#             kite = get_kite(account)
#             if not kite:
#                 raise RuntimeError("Could not initialize KiteConnect")

#             all_instruments = kite.instruments("NSE")
#             stock_symbols   = list(settings.STOCK_INDEX_MAPPING.keys())
#             track_list      = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
#             instrument_tokens = [
#                 inst['instrument_token']
#                 for inst in all_instruments
#                 if f"{inst['exchange']}:{inst['tradingsymbol']}" in track_list
#             ]

#             fetch_and_prepare_instruments(kite)
#             kws = KiteTicker(account.api_key, account.access_token)
#             kws.on_ticks   = on_ticks
#             kws.on_connect = lambda ws, resp: on_connect(ws, resp, instrument_tokens)
#             kws.on_close   = on_close
#             kws.on_error   = on_error

#             logger.info("Connecting to KiteTicker…")
#             kws.connect(threaded=True)
#             while True:
#                 time.sleep(60)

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
from tenacity import retry, stop_after_attempt, wait_exponential

# Initialize logger and Redis client
logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# State for Live Scanner
live_scanner_state = {
    "gainers_of_the_day": [],  # List of dictionaries for top gainers
    "losers_of_the_day": [],   # List of dictionaries for top losers
    "last_reset_date": None,   # Date of last reset
}

def json_datetime_serializer(obj):
    """JSON serializer for objects not serializable by default json code."""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
def fetch_and_prepare_instruments(kite):
    """
    Fetch and prepare instrument data, enrich with sector and F&O info,
    and store in Redis. Handles both stocks and indices.
    """
    if not redis_client:
        logger.error("Redis client not available.")
        raise Exception("Redis client not available.")

    logger.info("Fetching instruments, initial OHLC, F&O status, and circuit limits...")
    
    # Fetch NSE and NFO instruments
    nse_instruments = kite.instruments("NSE")
    nfo_instruments = kite.instruments("NFO")
    fno_symbols = {inst['name'] for inst in nfo_instruments if inst['instrument_type'] in ['FUT', 'CE', 'PE']}

    # Build master list of symbols to track
    all_stock_symbols = set(settings.STOCK_INDEX_MAPPING.keys()) | set(settings.NIFTY50_STOCKS)
    all_index_symbols = set(settings.INDEX_SYMBOLS)
    
    instrument_map = {}
    live_data = {}
    circuit_limits = {}
    full_symbol_list_for_quote = []

    for inst in nse_instruments:
        symbol = inst['tradingsymbol']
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
            
            circuit_limits[symbol] = {
                'upper': inst.get('upper_circuit_limit', float('inf')),
                'lower': inst.get('lower_circuit_limit', -float('inf'))
            }

    # Fetch initial prices and enrich data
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

    # Save to Redis
    redis_client.set('instrument_map', json.dumps(instrument_map))
    redis_client.set('live_data', json.dumps(live_data))
    redis_client.set('circuit_limits', json.dumps(circuit_limits))
    logger.info(f"Prepared and stored {len(instrument_map)} instruments in Redis.")
    return instrument_map

def process_data_for_dashboard():
    """
    Continuously processes live data to find top gainers/losers and sectors,
    then saves them to Redis for the dashboard.
    """
    sleep_interval = getattr(settings, 'DASHBOARD_UPDATE_INTERVAL', 2)  # Configurable sleep interval
    while True:
        time.sleep(sleep_interval)
        if not redis_client:
            continue
        try:
            live_data_raw = redis_client.get('live_data')
            instrument_map_raw = redis_client.get('instrument_map')
            if not live_data_raw or not instrument_map_raw:
                continue

            live_data = json.loads(live_data_raw)
            instrument_map = json.loads(instrument_map_raw)
            
            all_stocks = [data for data in live_data.values() if not data.get('is_index')]
            all_sectors = [data for data in live_data.values() if data.get('is_index')]

            sorted_stocks = sorted(all_stocks, key=lambda x: x.get('change', 0), reverse=True)
            sorted_sectors = sorted(all_sectors, key=lambda x: x.get('change', 0), reverse=True)

            top_gainers = sorted_stocks[:10]
            top_losers = sorted(sorted_stocks, key=lambda x: x.get('change', 0))[:10]
            top_gaining_sectors = sorted_sectors[:5]
            top_falling_sectors = sorted(sorted_sectors, key=lambda x: x.get('change', 0))[:5]
            
            redis_client.set('top_gainers', json.dumps(top_gainers))
            redis_client.set('top_losers', json.dumps(top_losers))
            redis_client.set('top_sectors', json.dumps(top_gaining_sectors))
            redis_client.set('bottom_sectors', json.dumps(top_falling_sectors))
            redis_client.set('initial_data_loaded', 'true')

        except Exception as e:
            logger.error(f"Error in process_data_for_dashboard: {e}", exc_info=True)

def process_data_for_live_scanner():
    """
    Tracks top gainers and losers from Nifty 50 stocks daily, using both in-memory state
    and Redis for persistence.
    """
    sleep_interval = getattr(settings, 'SCANNER_UPDATE_INTERVAL', 1)  # Configurable sleep interval
    while True:
        time.sleep(sleep_interval)
        if not redis_client:
            continue

        try:
            today = date.today()
            if live_scanner_state["last_reset_date"] != today:
                logger.info("LIVE SCANNER: New day. Resetting leaderboard.")
                live_scanner_state["gainers_of_the_day"] = []
                live_scanner_state["losers_of_the_day"] = []
                live_scanner_state["last_reset_date"] = today
                redis_client.delete(f"live_scanner:gainers:{today.isoformat()}")
                redis_client.delete(f"live_scanner:losers:{today.isoformat()}")

            live_data_raw = redis_client.get('live_data')
            if not live_data_raw:
                continue

            live_data = json.loads(live_data_raw)
            nifty50_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY50_STOCKS]
            if not nifty50_live_data:
                continue

            top_gainer = max(nifty50_live_data, key=lambda x: x.get('change', -99))
            top_loser = min(nifty50_live_data, key=lambda x: x.get('change', 99))
            now_time = datetime.now().strftime('%H:%M:%S')
            today_str = today.isoformat()
            gainers_key = f"live_scanner:gainers:{today_str}"
            losers_key = f"live_scanner:losers:{today_str}"

            # Update in-memory state
            if not any(g['symbol'] == top_gainer['symbol'] for g in live_scanner_state["gainers_of_the_day"]):
                logger.info(f"LIVE SCANNER: New top gainer found: {top_gainer['symbol']}")
                live_scanner_state["gainers_of_the_day"].append({
                    'symbol': top_gainer['symbol'],
                    'change': top_gainer['change'],
                    'first_seen': now_time
                })
                redis_client.hset(gainers_key, top_gainer['symbol'], json.dumps({
                    'first_seen': now_time,
                    'change': top_gainer['change']
                }))

            if not any(l['symbol'] == top_loser['symbol'] for l in live_scanner_state["losers_of_the_day"]):
                logger.info(f"LIVE SCANNER: New top loser found: {top_loser['symbol']}")
                live_scanner_state["losers_of_the_day"].append({
                    'symbol': top_loser['symbol'],
                    'change': top_loser['change'],
                    'first_seen': now_time
                })
                redis_client.hset(losers_key, top_loser['symbol'], json.dumps({
                    'first_seen': now_time,
                    'change': top_loser['change']
                }))

            # Update existing entries
            for gainer in live_scanner_state["gainers_of_the_day"]:
                if gainer['symbol'] == top_gainer['symbol']:
                    gainer['change'] = top_gainer['change']
                    redis_client.hset(gainers_key, gainer['symbol'], json.dumps({
                        'first_seen': gainer['first_seen'],
                        'change': gainer['change']
                    }))

            for loser in live_scanner_state["losers_of_the_day"]:
                if loser['symbol'] == top_loser['symbol']:
                    loser['change'] = top_loser['change']
                    redis_client.hset(losers_key, loser['symbol'], json.dumps({
                        'first_seen': loser['first_seen'],
                        'change': loser['change']
                    }))

            result = {
                'gainers': sorted(live_scanner_state["gainers_of_the_day"], key=lambda x: x['first_seen']),
                'losers': sorted(live_scanner_state["losers_of_the_day"], key=lambda x: x['first_seen'])
            }
            redis_client.set('live_scanner_results', json.dumps(result))

        except Exception as e:
            logger.error(f"Error in process_data_for_live_scanner: {e}", exc_info=True)

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
def on_ticks(ws, ticks):
    """Handle incoming WebSocket ticks and update live data in Redis efficiently."""
    if not redis_client:
        return

    try:
        redis_client.publish('ticks_channel', json.dumps(ticks, default=json_datetime_serializer))
        pipe = redis_client.pipeline()
        live_data_raw = redis_client.get('live_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}

        for tick in ticks:
            token = str(tick['instrument_token'])
            if token in live_data:
                ltp = tick['last_price']
                prev_close = live_data[token]['prev_close']
                live_data[token]['ltp'] = ltp
                live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
                if 'ohlc' in tick:
                    live_data[token]['day_high'] = tick['ohlc']['high']
                    live_data[token]['day_low'] = tick['ohlc']['low']
        
        pipe.set('live_data', json.dumps(live_data))
        pipe.execute()
    except Exception as e:
        logger.error(f"Error in on_ticks: {e}", exc_info=True)

def on_connect(ws, response, instruments_to_subscribe):
    """Handle WebSocket connection and subscribe to instruments."""
    logger.info("--- WebSocket Connected Successfully ---")
    if not redis_client:
        return

    redis_client.set('websocket_status', 'running')
    ws.subscribe(instruments_to_subscribe)
    ws.set_mode(ws.MODE_FULL, instruments_to_subscribe)
    logger.info(f"Subscribed to {len(instruments_to_subscribe)} instruments.")

def on_close(ws, code, reason):
    """Handle WebSocket closure."""
    logger.info(f"WebSocket Closed: {code} - {reason}")
    if redis_client:
        redis_client.set('websocket_status', 'stopped')

def on_error(ws, code, reason):
    """Handle WebSocket errors."""
    logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
    if redis_client:
        redis_client.set('websocket_status', 'error')

def start_websocket_thread(account):
    """Start WebSocket client and background processing threads."""
    logger.info("Background WebSocket thread started.")
    
    dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
    live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)
    dashboard_thread.start()
    live_scanner_thread.start()

    reconnect_interval = getattr(settings, 'WEBSOCKET_RECONNECT_INTERVAL', 10)  # Configurable reconnect interval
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
            kws.on_error = on_error
            
            logger.info("Connecting to Kite Ticker...")
            kws.connect(threaded=True)
            
            while kws.is_connected():
                time.sleep(10)

        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in {reconnect_interval} seconds...", exc_info=True)
            if kws:
                kws.close(code=1000, reason='reconnecting')
            time.sleep(reconnect_interval)