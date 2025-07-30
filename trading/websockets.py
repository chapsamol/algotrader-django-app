# # =============================================================================
# # trading/websockets.py
# # =============================================================================
# import logging
# import threading
# import time
# import json
# import redis
# import ssl
# from kiteconnect import KiteTicker, KiteConnect
# from django.conf import settings
# from datetime import date, datetime

# logger = logging.getLogger(__name__)
# # from .utils import get_redis_connection
# # redis_client = get_redis_connection()


# try:
#     redis_client = redis.from_url(settings.REDIS_URL,ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
#     redis_client.ping()
#     logger.info("Websockets: Successfully connected to Redis.")
# except Exception as e:
#     logger.error(f"Websockets: Could not connect to Redis: {e}")
#     redis_client = None


# def json_datetime_serializer(obj):
#     """JSON serializer for objects not serializable by default json code"""
#     if isinstance(obj, (datetime, date)):
#         return obj.isoformat()
#     raise TypeError("Type %s not serializable" % type(obj))


# def fetch_and_prepare_instruments(kite):
#     if not redis_client:
#         logger.error("Redis client not available. Skipping instrument preparation.")
#         return

#     logger.info("Fetching instruments and initial OHLC data...")
#     try:
#         instruments = kite.instruments("NSE")
#         stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
#         all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
#         relevant_instruments = [inst for inst in instruments if
#                                 f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track]
#         quotes = kite.quote([f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments])

#         instrument_map = {}
#         live_data = {}

#         for inst in relevant_instruments:
#             token = str(inst['instrument_token'])
#             full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"

#             instrument_map[token] = {
#                 'symbol': inst['tradingsymbol'],
#                 'full_symbol': full_symbol,
#                 'is_index': full_symbol in settings.INDEX_SYMBOLS
#             }

#             if quotes and full_symbol in quotes:
#                 quote_data = quotes[full_symbol]
#                 prev_close = quote_data['ohlc']['close']
#                 ltp = quote_data['last_price']
#                 change = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0

#                 live_data[token] = {
#                     'symbol': inst['tradingsymbol'],
#                     'ltp': ltp,
#                     'change': change,
#                     'day_high': quote_data['ohlc']['high'],
#                     'day_low': quote_data['ohlc']['low'],
#                     'prev_close': prev_close
#                 }

#         redis_client.set('instrument_map', json.dumps(instrument_map))
#         redis_client.set('live_data', json.dumps(live_data))
#         logger.info(f"Prepared and stored {len(instrument_map)} instruments in Redis.")
#     except Exception as e:
#         logger.error(f"Error in fetch_and_prepare_instruments: {e}", exc_info=True)
#         raise


# def process_data_for_dashboard():
#     """This loop now only processes for the dashboard display, not for the algo."""
#     while True:
#         time.sleep(5)
#         if not redis_client: continue
#         try:
#             live_data_raw = redis_client.get('live_data')
#             instrument_map_raw = redis_client.get('instrument_map')
#             if not live_data_raw or not instrument_map_raw: continue

#             live_data = json.loads(live_data_raw)
#             instrument_map = json.loads(instrument_map_raw)

#             all_stocks_data = []
#             sector_performance = {}

#             for token, data in live_data.items():
#                 instrument_info = instrument_map.get(str(token))
#                 if not instrument_info: continue

#                 if instrument_info.get('is_index'):
#                     sector_performance[instrument_info['full_symbol']] = data
#                 else:
#                     stock_data = data.copy()
#                     stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
#                     all_stocks_data.append(stock_data)

#             if all_stocks_data:
#                 sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
#                 redis_client.set('top_gainers', json.dumps(sorted_stocks[:10]))
#                 redis_client.set('top_losers', json.dumps(
#                     sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[
#                     :10]))

#             if sector_performance:
#                 sorted_sectors = sorted(sector_performance.items(), key=lambda item: item[1].get('change', 0),
#                                         reverse=True)
#                 top_sectors = [{'name': v['symbol'], 'change': v.get('change', 0), 'ltp': v.get('ltp'),
#                                 'day_high': v.get('day_high')} for k, v in sorted_sectors if v.get('change', 0) > 0][:5]
#                 bottom_sectors = sorted([{'name': v['symbol'], 'change': v.get('change', 0), 'ltp': v.get('ltp'),
#                                           'day_low': v.get('day_low')} for k, v in sorted_sectors if
#                                          v.get('change', 0) < 0], key=lambda x: x['change'])[:5]
#                 redis_client.set('top_sectors', json.dumps(top_sectors))
#                 redis_client.set('bottom_sectors', json.dumps(bottom_sectors))

#             redis_client.set('initial_data_loaded', 'true')

#             redis_client.publish('scanner_channel', 'scan_for_trades')
#             logger.debug("Published scan signal to algotrading worker.")

#         except Exception as e:
#             logger.error(f"Error in process_data_for_dashboard: {e}")


# def on_ticks(ws, ticks):
#     if not redis_client: return
#     try:
#         # FIX: Use the custom serializer to handle datetime objects
#         redis_client.publish('ticks_channel', json.dumps(ticks, default=json_datetime_serializer))

#         live_data_raw = redis_client.get('live_data')
#         live_data = json.loads(live_data_raw) if live_data_raw else {}
#         instrument_map_raw = redis_client.get('instrument_map')
#         instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

#         for tick in ticks:
#             token = str(tick['instrument_token'])
#             ltp = tick['last_price']
#             if token in live_data:
#                 prev_close = live_data[token]['prev_close']
#                 live_data[token]['ltp'] = ltp
#                 live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
#                 # live_data[token]['day_high'] = max(live_data[token]['day_high'], ltp)
#                 # live_data[token]['day_low'] = min(live_data[token]['day_low'], ltp)
#                 # FIX: Use the OHLC data directly from the tick
#                 if 'ohlc' in tick:
#                     live_data[token]['day_high'] = tick['ohlc']['high']
#                     live_data[token]['day_low'] = tick['ohlc']['low']

#         redis_client.set('live_data', json.dumps(live_data))
#     except Exception as e:
#         logger.error(f"Error in on_ticks: {e}")


# def on_connect(ws, response):
#     logger.info("--- WebSocket Connected Successfully ---")
#     if not redis_client: return
#     redis_client.set('websocket_status', 'running')
#     instrument_map_raw = redis_client.get('instrument_map')
#     instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
#     tokens_to_subscribe = [int(t) for t in instrument_map.keys()]
#     if tokens_to_subscribe:
#         ws.subscribe(tokens_to_subscribe)
#         ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
#         logger.info(f"Subscribed to {len(tokens_to_subscribe)} instruments.")


# def on_close(ws, code, reason):
#     logger.info(f"WebSocket Closed: {code} - {reason}")
#     if redis_client:
#         redis_client.set('websocket_status', 'stopped')


# def on_error(ws, code, reason):
#     logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
#     if redis_client:
#         redis_client.set('websocket_status', 'error')


# def start_websocket_thread(api_key, access_token):
#     logger.info("Background WebSocket thread started.")

#     dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
#     dashboard_thread.start()

#     while True:
#         try:
#             logger.info("Preparing instruments for WebSocket...")
#             kite = KiteConnect(api_key=api_key)
#             kite.set_access_token(access_token)
#             fetch_and_prepare_instruments(kite)

#             kws = KiteTicker(api_key, access_token)
#             kws.on_ticks = on_ticks
#             kws.on_connect = on_connect
#             kws.on_close = on_close
#             kws.on_error = on_error

#             logger.info("Connecting to Kite Ticker...")
#             kws.connect(threaded=True)

#             logger.info("KiteTicker is running in a background thread.")
#             while True:
#                 time.sleep(60)

#         except Exception as e:
#             logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")
#             if redis_client:
#                 redis_client.set('websocket_status', 'error')

#         time.sleep(10)

import logging
import threading
import time
import json
import redis
import ssl
from kiteconnect import KiteTicker, KiteConnect
from django.conf import settings
from datetime import date, datetime

from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- State for the new Live Scanner ---
live_scanner_state = {
    "gainers_of_the_day": [], # Will store a list of dicts
    "losers_of_the_day": [],
    "last_reset_date": None,
}
def json_datetime_serializer(obj):
    """JSON serializer for objects not serializable by default json code"""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError("Type %s not serializable" % type(obj))


def fetch_and_prepare_instruments(kite):
    if not redis_client:
        logger.error("Redis client not available. Skipping instrument preparation.")
        return

    logger.info("Fetching instruments and initial OHLC data...")
    try:
        instruments = kite.instruments("NSE")
        circuit_limits = {
            inst['tradingsymbol']: {
                'upper': inst['upper_circuit_limit'],
                'lower': inst['lower_circuit_limit']
            }
            for inst in instruments if inst['instrument_type'] == 'EQ'
        }
        stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
        all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
        relevant_instruments = [inst for inst in instruments if
                                f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track]
        quotes = kite.quote([f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments])

        instrument_map = {}
        live_data = {}

        for inst in relevant_instruments:
            token = str(inst['instrument_token'])
            full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"

            instrument_map[token] = {
                'symbol': inst['tradingsymbol'],
                'full_symbol': full_symbol,
                'is_index': full_symbol in settings.INDEX_SYMBOLS
            }

            if quotes and full_symbol in quotes:
                quote_data = quotes[full_symbol]
                prev_close = quote_data['ohlc']['close']
                ltp = quote_data['last_price']
                change = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0

                live_data[token] = {
                    'symbol': inst['tradingsymbol'],
                    'ltp': ltp,
                    'change': change,
                    'day_high': quote_data['ohlc']['high'],
                    'day_low': quote_data['ohlc']['low'],
                    'prev_close': prev_close
                }

        redis_client.set('instrument_map', json.dumps(instrument_map))
        redis_client.set('live_data', json.dumps(live_data))
        logger.info(f"Prepared and stored {len(instrument_map)} instruments in Redis.")
    except Exception as e:
        logger.error(f"Error in fetch_and_prepare_instruments: {e}", exc_info=True)
        raise


def process_data_for_dashboard():
    """Periodically processes live data to find top movers for the dashboard."""
    while True:
        time.sleep(5)
        if not redis_client: continue
        try:
            live_data_raw = redis_client.get('live_data')
            instrument_map_raw = redis_client.get('instrument_map')
            if not live_data_raw or not instrument_map_raw: continue

            live_data = json.loads(live_data_raw)
            instrument_map = json.loads(instrument_map_raw)

            all_stocks_data = []
            sector_data_list = []

            for token, data in live_data.items():
                instrument_info = instrument_map.get(str(token))
                if not instrument_info: continue

                if instrument_info.get('is_index'):
                    sector_data_list.append(data)
                else:
                    stock_data = data.copy()
                    stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
                    all_stocks_data.append(stock_data)

            if all_stocks_data:
                sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
                redis_client.set('top_gainers', json.dumps(sorted_stocks[:10]))
                redis_client.set('top_losers', json.dumps(
                    sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[
                    :10]))

            if sector_data_list:
                sorted_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
                redis_client.set('top_sectors', json.dumps(sorted_sectors[:5]))
                redis_client.set('bottom_sectors', json.dumps(
                    sorted([s for s in sorted_sectors if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:5]))

            redis_client.set('initial_data_loaded', 'true')

        except Exception as e:
            logger.error(f"Error in process_data_for_dashboard: {e}")

def process_data_for_live_scanner():
    """
    Finds the top gainer/loser from Nifty 50 stocks and adds them to a persistent daily list.
    """
    while True:
        time.sleep(1)
        if not redis_client: continue
        try:
            # Daily reset logic
            today = date.today()
            if live_scanner_state["last_reset_date"] != today:
                logger.info("LIVE SCANNER: New day. Resetting leaderboard.")
                live_scanner_state["gainers_of_the_day"] = []
                live_scanner_state["losers_of_the_day"] = []
                live_scanner_state["last_reset_date"] = today

            live_data_raw = redis_client.get('live_data')
            if not live_data_raw: continue

            live_data = json.loads(live_data_raw)
            
            nifty50_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY50_STOCKS]
            if not nifty50_live_data: continue

            top_gainer = max(nifty50_live_data, key=lambda x: x.get('change', -99))
            top_loser = min(nifty50_live_data, key=lambda x: x.get('change', 99))
            
            now_time = datetime.now().strftime('%H:%M:%S')

            # Check if the current top gainer is already on our daily list
            if not any(g['symbol'] == top_gainer['symbol'] for g in live_scanner_state["gainers_of_the_day"]):
                logger.info(f"LIVE SCANNER: New top gainer found: {top_gainer['symbol']}")
                live_scanner_state["gainers_of_the_day"].append({
                    'symbol': top_gainer['symbol'],
                    'change': top_gainer['change'],
                    'first_seen': now_time
                })
            
            # Check if the current top loser is already on our daily list
            if not any(l['symbol'] == top_loser['symbol'] for l in live_scanner_state["losers_of_the_day"]):
                logger.info(f"LIVE SCANNER: New top loser found: {top_loser['symbol']}")
                live_scanner_state["losers_of_the_day"].append({
                    'symbol': top_loser['symbol'],
                    'change': top_loser['change'],
                    'first_seen': now_time
                })

            # Update the live data for existing entries
            for gainer in live_scanner_state["gainers_of_the_day"]:
                if gainer['symbol'] == top_gainer['symbol']:
                    gainer['change'] = top_gainer['change']
            
            for loser in live_scanner_state["losers_of_the_day"]:
                 if loser['symbol'] == top_loser['symbol']:
                    loser['change'] = top_loser['change']

            # Prepare the final data packet for the frontend
            result = {
                'gainers': sorted(live_scanner_state["gainers_of_the_day"], key=lambda x: x['first_seen']),
                'losers': sorted(live_scanner_state["losers_of_the_day"], key=lambda x: x['first_seen'])
            }
            redis_client.set('live_scanner_results', json.dumps(result))

        except Exception as e:
            logger.error(f"Error in process_data_for_live_scanner: {e}")


def on_ticks(ws, ticks):
    if not redis_client: return
    try:
        redis_client.publish('ticks_channel', json.dumps(ticks, default=json_datetime_serializer))

        live_data_raw = redis_client.get('live_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}
        
        for tick in ticks:
            token = str(tick['instrument_token'])
            ltp = tick['last_price']
            if token in live_data:
                prev_close = live_data[token]['prev_close']
                live_data[token]['ltp'] = ltp
                live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
                if 'ohlc' in tick:
                    live_data[token]['day_high'] = tick['ohlc']['high']
                    live_data[token]['day_low'] = tick['ohlc']['low']

        redis_client.set('live_data', json.dumps(live_data))
    except Exception as e:
        logger.error(f"Error in on_ticks: {e}")


def on_connect(ws, response, instruments_to_subscribe):
    logger.info("--- WebSocket Connected Successfully ---")
    if not redis_client: return
    redis_client.set('websocket_status', 'running')
    ws.subscribe(instruments_to_subscribe)
    ws.set_mode(ws.MODE_FULL, instruments_to_subscribe)
    logger.info(f"Subscribed to {len(instruments_to_subscribe)} instruments.")


def on_close(ws, code, reason):
    logger.info(f"WebSocket Closed: {code} - {reason}")
    if redis_client:
        redis_client.set('websocket_status', 'stopped')


def on_error(ws, code, reason):
    logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
    if redis_client:
        redis_client.set('websocket_status', 'error')


def start_websocket_thread(account):
    """
    Starts the WebSocket client in a background thread.
    FIX: This function now accepts the entire account object.
    """
    logger.info("Background WebSocket thread started.")

    dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
    live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)

    dashboard_thread.start()
    live_scanner_thread.start()
    while True:
        try:
            logger.info("Preparing instruments for WebSocket...")
            # Use the account object to get the KiteConnect instance
            kite = get_kite(account)
            if not kite:
                raise Exception("Could not initialize KiteConnect from account object.")

            all_instruments = kite.instruments("NSE")
            stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
            all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
            instrument_tokens = [inst['instrument_token'] for inst in all_instruments if f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track]

            fetch_and_prepare_instruments(kite)

            # Use the api_key and access_token from the account object
            kws = KiteTicker(account.api_key, account.access_token)
            kws.on_ticks = on_ticks
            kws.on_connect = lambda ws, response: on_connect(ws, response, instrument_tokens)
            kws.on_close = on_close
            kws.on_error = on_error

            logger.info("Connecting to Kite Ticker...")
            kws.connect(threaded=True)

            logger.info("KiteTicker is running in a background thread.")
            while True:
                time.sleep(60)

        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")
            if redis_client:
                redis_client.set('websocket_status', 'error')

        time.sleep(10)