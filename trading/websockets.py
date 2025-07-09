# # import logging
# # import threading
# # import time
# # import json
# # import redis
# # from kiteconnect import KiteTicker, KiteConnect
# # from django.conf import settings
# # from datetime import date
# # import ssl # Import the ssl module
# #
# # logger = logging.getLogger(__name__)
# #
# # # Connect to Redis
# # redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE)
# #
# #
# # def fetch_and_prepare_instruments(kite):
# #     logger.info("Fetching instruments and previous day data...")
# #     try:
# #         instruments = kite.instruments("NSE")
# #         stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
# #         all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
# #         relevant_instruments = [inst for inst in instruments if
# #                                 f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track]
# #         quotes = kite.quote([f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments])
# #
# #         instrument_map = {}
# #         prev_closes = {}
# #         for inst in relevant_instruments:
# #             token = inst['instrument_token']
# #             full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"
# #             instrument_map[token] = {
# #                 'symbol': inst['tradingsymbol'],
# #                 'full_symbol': full_symbol,
# #                 'is_index': full_symbol in settings.INDEX_SYMBOLS
# #             }
# #             if quotes and full_symbol in quotes and quotes[full_symbol]['ohlc']['close'] > 0:
# #                 prev_closes[token] = quotes[full_symbol]['ohlc']['close']
# #
# #         redis_client.set('instrument_map', json.dumps(instrument_map))
# #         redis_client.set('prev_closes', json.dumps(prev_closes))
# #         logger.info(f"Prepared and stored {len(instrument_map)} instruments in Redis.")
# #     except Exception as e:
# #         logger.error(f"Error in fetch_and_prepare_instruments: {e}", exc_info=True)
# #         raise
# #
# #
# # def process_data_loop():
# #     while True:
# #         try:
# #             live_data_raw = redis_client.get('live_data')
# #             instrument_map_raw = redis_client.get('instrument_map')
# #
# #             if not live_data_raw or not instrument_map_raw:
# #                 time.sleep(5)
# #                 continue
# #
# #             live_data = json.loads(live_data_raw)
# #             instrument_map = json.loads(instrument_map_raw)
# #
# #             all_stocks_data = []
# #             for token, data in live_data.items():
# #                 if not instrument_map[str(token)].get('is_index', False):
# #                     stock_data = data.copy()
# #                     stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
# #                     all_stocks_data.append(stock_data)
# #
# #             if all_stocks_data:
# #                 sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
# #                 top_gainers = sorted_stocks[:10]
# #                 top_losers = sorted([s for s in sorted_stocks if s.get('change', 0) < 0],
# #                                     key=lambda x: x.get('change', 0))[:10]
# #
# #                 redis_client.set('top_gainers', json.dumps(top_gainers))
# #                 redis_client.set('top_losers', json.dumps(top_losers))
# #                 redis_client.set('initial_data_loaded', 'true')
# #                 logger.debug(f"Updated top stocks in Redis. Gainers: {len(top_gainers)}, Losers: {len(top_losers)}")
# #         except Exception as e:
# #             logger.error(f"Error in process_data_loop: {e}")
# #
# #         time.sleep(5)
# #
# #
# # def on_ticks(ws, ticks):
# #     live_data_raw = redis_client.get('live_data')
# #     live_data = json.loads(live_data_raw) if live_data_raw else {}
# #
# #     instrument_map_raw = redis_client.get('instrument_map')
# #     instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
# #
# #     prev_closes_raw = redis_client.get('prev_closes')
# #     prev_closes = json.loads(prev_closes_raw) if prev_closes_raw else {}
# #
# #     for tick in ticks:
# #         token = str(tick['instrument_token'])
# #         ltp = tick['last_price']
# #         if token in instrument_map and token in prev_closes:
# #             prev_close = prev_closes[token]
# #             change = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
# #             live_data[token] = {
# #                 'symbol': instrument_map[token]['symbol'],
# #                 'ltp': ltp,
# #                 'change': change
# #             }
# #     redis_client.set('live_data', json.dumps(live_data))
# #
# #
# # def on_connect(ws, response):
# #     logger.info("--- WebSocket Connected Successfully ---")
# #     redis_client.set('websocket_status', 'running')
# #     instrument_map_raw = redis_client.get('instrument_map')
# #     instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
# #     tokens_to_subscribe = list(instrument_map.keys())
# #     if tokens_to_subscribe:
# #         ws.subscribe([int(t) for t in tokens_to_subscribe])
# #         ws.set_mode(ws.MODE_FULL, [int(t) for t in tokens_to_subscribe])
# #         logger.info(f"Subscribed to {len(tokens_to_subscribe)} instruments.")
# #
# #
# # def on_close(ws, code, reason):
# #     logger.info(f"WebSocket Closed: {code} - {reason}")
# #     redis_client.set('websocket_status', 'stopped')
# #
# #
# # def on_error(ws, code, reason):
# #     logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
# #     redis_client.set('websocket_status', 'error')
# #
# #
# # def start_websocket_thread(api_key, access_token):
# #     logger.info("Background WebSocket thread started.")
# #
# #     # Start the data processing loop in a separate thread
# #     processing_thread = threading.Thread(target=process_data_loop, daemon=True)
# #     processing_thread.start()
# #
# #     while True:
# #         try:
# #             logger.info("Preparing instruments for WebSocket...")
# #             kite = KiteConnect(api_key=api_key)
# #             kite.set_access_token(access_token)
# #             fetch_and_prepare_instruments(kite)
# #
# #             kws = KiteTicker(api_key, access_token)
# #             kws.on_ticks = on_ticks
# #             kws.on_connect = on_connect
# #             kws.on_close = on_close
# #             kws.on_error = on_error
# #
# #             logger.info("Connecting to Kite Ticker...")
# #             kws.connect()
# #         except Exception as e:
# #             logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")
# #             redis_client.set('websocket_status', 'error')
# #
# #         time.sleep(10)
# import logging
# import threading
# import time
# import json
# import redis
# import ssl
# from kiteconnect import KiteTicker, KiteConnect
# from django.conf import settings
# from datetime import date
#
# logger = logging.getLogger(__name__)
#
# try:
#     redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
#     redis_client.ping()
#     logger.info("Successfully connected to Redis.")
# except (redis.exceptions.ConnectionError, AttributeError) as e:
#     logger.error(f"Could not connect to Redis: {e}")
#     redis_client = None
#
#
# def fetch_and_prepare_instruments(kite):
#     if not redis_client:
#         logger.error("Redis client not available. Skipping instrument preparation.")
#         return
#
#     logger.info("Fetching instruments and initial OHLC data...")
#     try:
#         instruments = kite.instruments("NSE")
#         stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
#         all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
#         relevant_instruments = [inst for inst in instruments if
#                                 f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track]
#         quotes = kite.quote([f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments])
#
#         instrument_map = {}
#         live_data = {}
#
#         for inst in relevant_instruments:
#             token = str(inst['instrument_token'])
#             full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"
#
#             instrument_map[token] = {
#                 'symbol': inst['tradingsymbol'],
#                 'full_symbol': full_symbol,
#                 'is_index': full_symbol in settings.INDEX_SYMBOLS
#             }
#
#             if quotes and full_symbol in quotes:
#                 quote_data = quotes[full_symbol]
#                 prev_close = quote_data['ohlc']['close']
#                 ltp = quote_data['last_price']
#                 change = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
#
#                 live_data[token] = {
#                     'symbol': inst['tradingsymbol'],
#                     'ltp': ltp,
#                     'change': change,
#                     'day_high': quote_data['ohlc']['high'],
#                     'day_low': quote_data['ohlc']['low'],
#                     'prev_close': prev_close
#                 }
#
#         redis_client.set('instrument_map', json.dumps(instrument_map))
#         redis_client.set('live_data', json.dumps(live_data))
#         logger.info(f"Prepared and stored {len(instrument_map)} instruments in Redis.")
#     except Exception as e:
#         logger.error(f"Error in fetch_and_prepare_instruments: {e}", exc_info=True)
#         raise
#
#
# def process_data_loop():
#     while True:
#         time.sleep(5)
#         if not redis_client: continue
#
#         try:
#             live_data_raw = redis_client.get('live_data')
#             instrument_map_raw = redis_client.get('instrument_map')
#
#             if not live_data_raw or not instrument_map_raw: continue
#
#             live_data = json.loads(live_data_raw)
#             instrument_map = json.loads(instrument_map_raw)
#
#             all_stocks_data = []
#             sector_performance = {}
#
#             for token, data in live_data.items():
#                 instrument_info = instrument_map.get(str(token))
#                 if not instrument_info: continue
#
#                 if instrument_info.get('is_index'):
#                     sector_performance[instrument_info['full_symbol']] = data
#                 else:
#                     stock_data = data.copy()
#                     stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
#                     all_stocks_data.append(stock_data)
#
#             if all_stocks_data:
#                 sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
#                 redis_client.set('top_gainers', json.dumps(sorted_stocks[:10]))
#                 redis_client.set('top_losers', json.dumps(
#                     sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[
#                     :10]))
#
#             if sector_performance:
#                 sorted_sectors = sorted(sector_performance.items(), key=lambda item: item[1].get('change', 0),
#                                         reverse=True)
#                 top_sectors = [{'name': v['symbol'], 'change': v.get('change', 0), 'ltp': v.get('ltp'),
#                                 'day_high': v.get('day_high')} for k, v in sorted_sectors if v.get('change', 0) > 0][:10]
#                 bottom_sectors = sorted([{'name': v['symbol'], 'change': v.get('change', 0), 'ltp': v.get('ltp'),
#                                           'day_low': v.get('day_low')} for k, v in sorted_sectors if
#                                          v.get('change', 0) < 0], key=lambda x: x['change'])[:10]
#                 redis_client.set('top_sectors', json.dumps(top_sectors))
#                 redis_client.set('bottom_sectors', json.dumps(bottom_sectors))
#
#             redis_client.set('initial_data_loaded', 'true')
#         except Exception as e:
#             logger.error(f"Error in process_data_loop: {e}")
#
#
# def on_ticks(ws, ticks):
#     if not redis_client: return
#     try:
#         live_data_raw = redis_client.get('live_data')
#         live_data = json.loads(live_data_raw) if live_data_raw else {}
#
#         instrument_map_raw = redis_client.get('instrument_map')
#         instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
#
#         for tick in ticks:
#             token = str(tick['instrument_token'])
#             ltp = tick['last_price']
#
#             if token in live_data:
#                 prev_close = live_data[token]['prev_close']
#                 live_data[token]['ltp'] = ltp
#                 live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
#                 live_data[token]['day_high'] = max(live_data[token]['day_high'], ltp)
#                 live_data[token]['day_low'] = min(live_data[token]['day_low'], ltp)
#
#         redis_client.set('live_data', json.dumps(live_data))
#     except Exception as e:
#         logger.error(f"Error in on_ticks: {e}")
#
#
# def on_connect(ws, response):
#     logger.info("--- WebSocket Connected Successfully ---")
#     if not redis_client: return
#     redis_client.set('websocket_status', 'running')
#     instrument_map_raw = redis_client.get('instrument_map')
#     instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
#     tokens_to_subscribe = list(instrument_map.keys())
#     if tokens_to_subscribe:
#         ws.subscribe([int(t) for t in tokens_to_subscribe])
#         ws.set_mode(ws.MODE_FULL, [int(t) for t in tokens_to_subscribe])
#         logger.info(f"Subscribed to {len(tokens_to_subscribe)} instruments.")
#
#
# def on_close(ws, code, reason):
#     logger.info(f"WebSocket Closed: {code} - {reason}")
#     if redis_client:
#         redis_client.set('websocket_status', 'stopped')
#
#
# def on_error(ws, code, reason):
#     logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
#     if redis_client:
#         redis_client.set('websocket_status', 'error')
#
#
# def start_websocket_thread(api_key, access_token):
#     logger.info("Background WebSocket thread started.")
#
#     # Start the data processing loop in a separate thread
#     processing_thread = threading.Thread(target=process_data_loop, daemon=True)
#     processing_thread.start()
#
#     while True:
#         try:
#             logger.info("Preparing instruments for WebSocket...")
#             kite = KiteConnect(api_key=api_key)
#             kite.set_access_token(access_token)
#             fetch_and_prepare_instruments(kite)
#
#             kws = KiteTicker(api_key, access_token)
#             kws.on_ticks = on_ticks
#             kws.on_connect = on_connect
#             kws.on_close = on_close
#             kws.on_error = on_error
#
#             logger.info("Connecting to Kite Ticker...")
#             kws.connect()
#         except Exception as e:
#             logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")
#             if redis_client:
#                 redis_client.set('websocket_status', 'error')
#
#         time.sleep(5)

# =============================================================================
# trading/websockets.py
# =============================================================================
import logging
import threading
import time
import json
import redis
import ssl
from kiteconnect import KiteTicker, KiteConnect
from django.conf import settings
from datetime import date

logger = logging.getLogger(__name__)

try:
    redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
    redis_client.ping()
    logger.info("Websockets: Successfully connected to Redis.")
except Exception as e:
    logger.error(f"Websockets: Could not connect to Redis: {e}")
    redis_client = None


def fetch_and_prepare_instruments(kite):
    """Fetches all instruments and prepares data for the websocket."""
    if not redis_client:
        logger.error("Redis client not available. Skipping instrument preparation.")
        return

    logger.info("Fetching instruments and initial OHLC data...")
    try:
        instruments = kite.instruments("NSE")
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
    """This loop now only processes for the dashboard display, not for the algo."""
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
            sector_performance = {}

            for token, data in live_data.items():
                instrument_info = instrument_map.get(str(token))
                if not instrument_info: continue

                if instrument_info.get('is_index'):
                    sector_performance[instrument_info['full_symbol']] = data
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

            if sector_performance:
                sorted_sectors = sorted(sector_performance.items(), key=lambda item: item[1].get('change', 0),
                                        reverse=True)
                top_sectors = [{'name': v['symbol'], 'change': v.get('change', 0), 'ltp': v.get('ltp'),
                                'day_high': v.get('day_high')} for k, v in sorted_sectors if v.get('change', 0) > 0][:3]
                bottom_sectors = sorted([{'name': v['symbol'], 'change': v.get('change', 0), 'ltp': v.get('ltp'),
                                          'day_low': v.get('day_low')} for k, v in sorted_sectors if
                                         v.get('change', 0) < 0], key=lambda x: x['change'])[:3]
                redis_client.set('top_sectors', json.dumps(top_sectors))
                redis_client.set('bottom_sectors', json.dumps(bottom_sectors))

            redis_client.set('initial_data_loaded', 'true')

            # Publish an event for the algo worker to scan for new trades
            redis_client.publish('scanner_channel', 'scan_for_trades')
            logger.debug("Published scan signal to algotrading worker.")

        except Exception as e:
            logger.error(f"Error in process_data_for_dashboard: {e}")


def on_ticks(ws, ticks):
    if not redis_client: return
    try:
        # Publish ticks instantly for the algotrading worker
        redis_client.publish('ticks_channel', json.dumps(ticks))

        # Also update the main live_data store for the dashboard
        live_data_raw = redis_client.get('live_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}
        instrument_map_raw = redis_client.get('instrument_map')
        instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

        for tick in ticks:
            token = str(tick['instrument_token'])
            ltp = tick['last_price']
            if token in live_data:
                prev_close = live_data[token]['prev_close']
                live_data[token]['ltp'] = ltp
                live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
                live_data[token]['day_high'] = max(live_data[token]['day_high'], ltp)
                live_data[token]['day_low'] = min(live_data[token]['day_low'], ltp)
        redis_client.set('live_data', json.dumps(live_data))
    except Exception as e:
        logger.error(f"Error in on_ticks: {e}")


def on_connect(ws, response):
    logger.info("--- WebSocket Connected Successfully ---")
    if not redis_client: return
    redis_client.set('websocket_status', 'running')
    instrument_map_raw = redis_client.get('instrument_map')
    instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
    tokens_to_subscribe = [int(t) for t in instrument_map.keys()]
    if tokens_to_subscribe:
        ws.subscribe(tokens_to_subscribe)
        ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
        logger.info(f"Subscribed to {len(tokens_to_subscribe)} instruments.")


def on_close(ws, code, reason):
    logger.info(f"WebSocket Closed: {code} - {reason}")
    if redis_client:
        redis_client.set('websocket_status', 'stopped')


def on_error(ws, code, reason):
    logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
    if redis_client:
        redis_client.set('websocket_status', 'error')


def start_websocket_thread(api_key, access_token):
    logger.info("Background WebSocket thread started.")

    dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
    dashboard_thread.start()

    while True:
        try:
            logger.info("Preparing instruments for WebSocket...")
            kite = KiteConnect(api_key=api_key)
            kite.set_access_token(access_token)
            fetch_and_prepare_instruments(kite)

            kws = KiteTicker(api_key, access_token)
            kws.on_ticks = on_ticks
            kws.on_connect = on_connect
            kws.on_close = on_close
            kws.on_error = on_error

            logger.info("Connecting to Kite Ticker...")
            kws.connect(threaded=True)

            logger.info("KiteTicker is running in a background thread.")
            # Keep the main thread alive, as the KiteTicker is now on its own thread
            while True:
                time.sleep(60)

        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")
            if redis_client:
                redis_client.set('websocket_status', 'error')

        time.sleep(10)
