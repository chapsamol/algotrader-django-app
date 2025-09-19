


# # import json
# # import logging
# # import threading
# # import time
# # from datetime import time as datetime_time, datetime, timedelta

# # import pytz  # pip install pytz
# # from kiteconnect import KiteTicker
# # from tenacity import retry, stop_after_attempt, wait_exponential

# # from django.conf import settings
# # from trading.models import Account
# # from trading.utils import get_kite, get_redis_connection, is_market_open

# # # --- Logger Setup ---
# # logger = logging.getLogger(__name__)

# # # --- Timezone Definition ---
# # IST = pytz.timezone('Asia/Kolkata')

# # # --- Global Redis Client ---
# # redis_client = get_redis_connection()


# # def cache_instruments_for_day():
# #     """
# #     Fetches tradable instruments, seeds basic OHLC/LTP and cumulative volume (when available)
# #     and stores a JSON instrument_map and circuit_limits in Redis.
# #     """
# #     logger.info("WEBSOCKET_CACHE: Starting daily unified instrument caching process...")
# #     try:
# #         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# #         if not master_account:
# #             logger.error("WEBSOCKET_CACHE: No master account found.")
# #             return

# #         kite = get_kite(master_account)

# #         logger.info("WEBSOCKET_CACHE: Fetching NSE instruments...")
# #         nse_instruments = kite.instruments("NSE")
# #         logger.info(f"WEBSOCKET_CACHE: Fetched {len(nse_instruments)} NSE instruments.")

# #         logger.info("WEBSOCKET_CACHE: Fetching NFO instruments...")
# #         nfo_instruments = kite.instruments("NFO")
# #         logger.info(f"WEBSOCKET_CACHE: Fetched {len(nfo_instruments)} NFO instruments.")

# #         all_instruments = nse_instruments + nfo_instruments

# #         symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + list(settings.INDEX_SYMBOLS)
# #         full_instrument_symbols = [f"NSE:{s}" for s in symbols_to_fetch]

# #         logger.info(f"WEBSOCKET_CACHE: Pre-fetching initial quote data for {len(full_instrument_symbols)} main symbols...")
# #         initial_quotes = {}
# #         try:
# #             if full_instrument_symbols:
# #                 initial_quotes = kite.quote(full_instrument_symbols) or {}
# #         except Exception:
# #             logger.warning("WEBSOCKET_CACHE: kite.quote() failed for initial symbols; continuing without seeded quote volume")

# #         instrument_map = {}
# #         circuit_limits = {}

# #         for inst in all_instruments:
# #             token_str = str(inst['instrument_token'])
# #             symbol = inst['tradingsymbol']
# #             exchange = inst['exchange']
# #             full_symbol = f"{exchange}:{symbol}"

# #             instrument_data = {
# #                 'symbol': symbol,
# #                 'exchange': exchange,
# #                 'lot_size': inst.get('lot_size', 1),
# #                 'tick_size': inst.get('tick_size', 0.05),
# #                 'open': 0,
# #                 'high': 0,
# #                 'low': 0,
# #                 'close': 0,
# #                 'ltp': 0,
# #                 'change': 0,
# #                 'volume': 0  # cumulative since market open
# #             }

# #             if inst.get('instrument_type') == 'EQ':
# #                 circuit_limits[symbol] = {
# #                     'upper': inst.get('upper_circuit_limit', float('inf')),
# #                     'lower': inst.get('lower_circuit_limit', 0)
# #                 }

# #             # seed from initial quotes if present
# #             if full_symbol in initial_quotes:
# #                 quote = initial_quotes[full_symbol] or {}
# #                 ohlc = quote.get('ohlc') or {}
# #                 ltp = quote.get('last_price') or 0
# #                 prev_close = ohlc.get('close', 0)
# #                 seeded_volume = ohlc.get('volume') or quote.get('volume') or 0

# #                 instrument_data.update({
# #                     'close': prev_close,
# #                     'ltp': ltp,
# #                     'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0,
# #                     'volume': int(seeded_volume or 0)
# #                 })

# #             instrument_map[token_str] = instrument_data

# #         pipe = redis_client.pipeline()
# #         pipe.set('instrument_map', json.dumps(instrument_map))
# #         pipe.set('circuit_limits', json.dumps(circuit_limits))
# #         pipe.execute()

# #         logger.info(f"WEBSOCKET_CACHE: Successfully cached {len(instrument_map)} total instruments.")
# #     except Exception as e:
# #         logger.error(f"WEBSOCKET_CACHE: Failed to cache instruments: {e}", exc_info=True)
# #         raise


# # class LiveTickerManager:
# #     """
# #     WebSocket manager using KiteTicker. Publishes cumulative volume only (no per-tick volume).
# #     """

# #     def __init__(self, api_key, access_token):
# #         self.kws = KiteTicker(api_key, access_token)
# #         self.redis_client = get_redis_connection()
# #         self.instrument_map = {}
# #         self.subscribed_tokens = set()
# #         self.last_publish_time = 0

# #         self.kws.on_ticks = self.on_ticks
# #         self.kws.on_connect = self.on_connect
# #         self.kws.on_close = self.on_close
# #         self.kws.on_error = self.on_error
# #         self.kws.on_order_update = self.on_order_update  # optional order update handler

# #     def _load_instruments_from_cache(self):
# #         """Load instrument_map from Redis (JSON -> dict)."""
# #         try:
# #             instrument_map_json = self.redis_client.get('instrument_map')
# #             if instrument_map_json:
# #                 # Redis client may return bytes; ensure string
# #                 if isinstance(instrument_map_json, bytes):
# #                     instrument_map_json = instrument_map_json.decode('utf-8')
# #                 self.instrument_map = json.loads(instrument_map_json)
# #                 logger.info(f"WEBSOCKET: Successfully loaded {len(self.instrument_map)} instruments from Redis cache.")
# #                 return True
# #             else:
# #                 logger.error("WEBSOCKET: 'instrument_map' not found in Redis cache.")
# #                 return False
# #         except Exception as e:
# #             logger.error(f"WEBSOCKET: Failed to load instruments from Redis cache: {e}", exc_info=True)
# #             return False

# #     def on_order_update(self, ws, order):
# #         """
# #         Optional: publishes order updates to a user-specific Redis channel.
# #         Keeps minimal fields. No changes to volume handling here.
# #         """
# #         try:
# #             user_id = order.get('user_id')
# #             if not user_id:
# #                 return

# #             account = Account.objects.filter(user__username=user_id).first()
# #             if not account:
# #                 return

# #             channel = f"order_updates:{account.id}"
# #             message = json.dumps({
# #                 'order_id': order.get('order_id'),
# #                 'status': order.get('status'),
# #                 'status_message': order.get('status_message')
# #             })
# #             self.redis_client.publish(channel, message)
# #         except Exception as e:
# #             logger.error(f"WEBSOCKET_ORDER_UPDATE: Error processing order update: {e}", exc_info=True)

# #     def on_ticks(self, ws, ticks):
    
# #         for tick in ticks:
# #             token = tick.get('instrument_token') or tick.get('token') or tick.get('instrumentToken')
# #             if token is None:
# #                 continue
# #             token_str = str(token)

# #             if token_str not in self.instrument_map:
# #                 continue

# #             instrument = self.instrument_map[token_str]

# #             # --- LTP normalization & coercion ---
# #             ltp_raw = tick.get('last_price') or tick.get('last_traded_price') or tick.get('ltp') or instrument.get('ltp', 0)
# #             try:
# #                 instrument['ltp'] = float(ltp_raw)
# #             except Exception:
# #                 try:
# #                     instrument['ltp'] = float(str(ltp_raw))
# #                 except Exception:
# #                     instrument['ltp'] = float(instrument.get('ltp', 0) or 0)

# #             # --- OHLC ---
# #             if 'ohlc' in tick and isinstance(tick['ohlc'], dict):
# #                 ohlc = tick['ohlc']
# #                 instrument['open'] = ohlc.get('open', instrument.get('open', 0))
# #                 instrument['high'] = ohlc.get('high', instrument.get('high', 0))
# #                 instrument['low'] = ohlc.get('low', instrument.get('low', 0))
# #                 instrument['close'] = ohlc.get('close', instrument.get('close', 0))
# #             else:
# #                 instrument['open'] = tick.get('open', instrument.get('open', 0))
# #                 instrument['high'] = tick.get('high', instrument.get('high', 0))
# #                 instrument['low'] = tick.get('low', instrument.get('low', 0))
# #                 instrument['close'] = tick.get('close', instrument.get('close', 0))

# #             # --- ONLY cumulative 'volume' handling (defensive) ---
# #             raw_vol = tick.get('volume_traded') or tick.get('volume') or tick.get('total_traded_quantity') or tick.get('total_volume') or tick.get('qty') or None
# #             if raw_vol is not None:
# #                 try:
# #                     instrument['volume'] = int(raw_vol)
# #                 except (TypeError, ValueError):
# #                     try:
# #                         instrument['volume'] = int(float(raw_vol))
# #                     except Exception:
# #                         instrument['volume'] = int(instrument.get('volume', 0) or 0)
# #             else:
# #                 instrument['volume'] = int(instrument.get('volume', 0) or 0)

# #             # --- recompute change% based on seeded/previous close if present ---
# #             prev_close = instrument.get('close', 0)
# #             if prev_close:
# #                 try:
# #                     instrument['change'] = ((instrument['ltp'] - prev_close) / prev_close) * 100
# #                 except Exception:
# #                     instrument['change'] = instrument.get('change', 0)

# #         # rate-limit publishes to Redis
# #         now = time.time()
# #         if now - self.last_publish_time > 0.1:
# #             self.publish_to_redis()
# #             self.last_publish_time = now

# #     def publish_to_redis(self):
# #         """
# #         Publish consolidated live data to Redis.
# #         Only cumulative 'volume' is published along with essential OHLC/LTP/change.
# #         """
# #         try:
# #             pipe = self.redis_client.pipeline()

# #             live_ohlc_for_engine = {}
# #             for data in self.instrument_map.values():
# #                 if data.get('ltp', 0) <= 0 or data.get('open', 0) <= 0:
# #                     continue

# #                 live_ohlc_for_engine[data['symbol']] = {
# #                     'ltp': data.get('ltp', 0),
# #                     'open': data.get('open', 0),
# #                     'high': data.get('high', 0),
# #                     'low': data.get('low', 0),
# #                     'close': data.get('close', 0),
# #                     'change': data.get('change', 0),
# #                     'sector': settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A'),
# #                     'volume': int(data.get('volume', 0)),  # cumulative since market open ONLY
# #                 }

# #             if live_ohlc_for_engine:
# #                 pipe.set('live_ohlc_data', json.dumps(live_ohlc_for_engine))

# #             # simplified ticks list for other consumers, include cumulative volume
# #             ticks_for_engine = [
# #                 {
# #                     'instrument_token': token,
# #                     'last_price': data.get('ltp', 0),
# #                     'volume': int(data.get('volume', 0))
# #                 }
# #                 for token, data in self.instrument_map.items() if data.get('ltp', 0) > 0
# #             ]
# #             if ticks_for_engine:
# #                 pipe.publish('ticks_channel', json.dumps(ticks_for_engine))

# #             # UI/top-lists: include volume (only) with essential fields
# #             stocks_to_publish = [
# #                 {
# #                     'symbol': inst['symbol'],
# #                     'ltp': inst['ltp'],
# #                     'change': inst['change'],
# #                     'day_open': inst['open'],
# #                     'day_high': inst['high'],
# #                     'day_low': inst['low'],
# #                     'sector': settings.STOCK_INDEX_MAPPING.get(inst['symbol'], 'N/A'),
# #                     'volume': int(inst.get('volume', 0)),
# #                 }
# #                 for inst in self.instrument_map.values()
# #                 if inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst.get('ltp', 0) > 0
# #             ]

# #             indices = [inst for inst in self.instrument_map.values() if inst['symbol'] in settings.INDEX_SYMBOLS and inst.get('ltp', 0) > 0]

# #             stocks_to_publish.sort(key=lambda x: x['change'], reverse=True)
# #             indices.sort(key=lambda x: x['change'], reverse=True)

# #             pipe.set('top_gainers', json.dumps(stocks_to_publish[:20]))
# #             pipe.set('top_losers', json.dumps(stocks_to_publish[-20:][::-1]))
# #             pipe.set('top_sectors', json.dumps(indices[:10]))
# #             pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))

# #             pipe.execute()
# #         except Exception as e:
# #             logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

# #     def on_connect(self, ws, response):
# #         """Callback for successful connection. Subscribes in FULL mode (so 'volume' is available)."""
# #         logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
# #         self.redis_client.set('websocket_status', 'connected')

# #         # subscribe to relevant tokens (stocks + indices)
# #         stock_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.STOCK_INDEX_MAPPING]
# #         index_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.INDEX_SYMBOLS]

# #         tokens_to_subscribe = list(set(stock_tokens + index_tokens))
# #         self.subscribed_tokens = set(tokens_to_subscribe)

# #         if tokens_to_subscribe:
# #             ws.subscribe(tokens_to_subscribe)
# #             ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)  # full provides cumulative volume + depth
# #             logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

# #     def on_close(self, ws, code, reason):
# #         logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
# #         self.redis_client.set('websocket_status', 'disconnected')

# #     def on_error(self, ws, code, reason):
# #         logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

# #     @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10))
# #     def start_connection(self):
# #         logger.info("WEBSOCKET: Starting Kite Ticker connection...")
# #         self.kws.connect(threaded=True)

# #     def stop_connection(self):
# #         logger.info("WEBSOCKET: Stopping Kite Ticker connection...")
# #         try:
# #             self.kws.close(1000, "Manual stop")
# #         except Exception:
# #             logger.exception("WEBSOCKET: Error while closing kws")

# #     def run(self):
# #         """
# #         Lifecycle manager: loads cache, waits for market connect time, auto-reconnects, and disconnects at day end.
# #         """
# #         if not self._load_instruments_from_cache():
# #             logger.warning("WEBSOCKET: Instrument map not found. Attempting to build it now...")
# #             try:
# #                 cache_instruments_for_day()
# #                 if not self._load_instruments_from_cache():
# #                     logger.critical("WEBSOCKET: CRITICAL FAILURE. Could not build or load instrument cache. WebSocket thread cannot start.")
# #                     return
# #             except Exception as e:
# #                 logger.critical(f"WEBSOCKET: CRITICAL FAILURE. Exception during cache rebuild: {e}. WebSocket thread cannot start.")
# #                 return

# #         while True:
# #             connect_time = datetime_time(9, 10)
# #             disconnect_time = datetime_time(15, 35)

# #             now_dt_ist = datetime.now(IST)
# #             today_ist = now_dt_ist.date()

# #             # skip weekends
# #             if today_ist.weekday() >= 5:
# #                 time.sleep(3600)
# #                 continue

# #             target_connect_dt_ist = IST.localize(datetime.combine(today_ist, connect_time))

# #             if now_dt_ist < target_connect_dt_ist:
# #                 sleep_seconds = (target_connect_dt_ist - now_dt_ist).total_seconds()
# #                 if sleep_seconds > 0:
# #                     time.sleep(sleep_seconds)

# #             if datetime.now(IST).time() < disconnect_time:
# #                 if not self.kws.is_connected():
# #                     try:
# #                         self.start_connection()
# #                     except Exception as e:
# #                         logger.error(f"WEBSOCKET: Initial connection attempt failed: {e}", exc_info=True)

# #                 while datetime.now(IST).time() < disconnect_time:
# #                     if not self.kws.is_connected():
# #                         logger.warning("WEBSOCKET: Disconnected during trading hours! Attempting to reconnect...")
# #                         try:
# #                             self.start_connection()
# #                         except Exception as e:
# #                             logger.error(f"WEBSOCKET: Reconnection attempt failed: {e}", exc_info=True)
# #                     time.sleep(30)  # health check interval

# #             # after market close, ensure socket stopped
# #             if self.kws.is_connected():
# #                 self.stop_connection()

# #             # sleep until ~1 minute before next connect time
# #             tomorrow_ist = today_ist + timedelta(days=1)
# #             next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
# #             wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
# #             sleep_until_tomorrow_seconds = (wake_up_dt - datetime.now(IST)).total_seconds()

# #             if sleep_until_tomorrow_seconds > 0:
# #                 time.sleep(sleep_until_tomorrow_seconds)


# # def start_websocket_thread(master_account):
# #     """Start LiveTickerManager in a daemon thread."""
# #     if not redis_client:
# #         logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
# #         return

# #     ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
# #     thread = threading.Thread(target=ticker_manager.run, daemon=True)
# #     thread.start()
# #     logger.info("WEBSOCKET: LiveTickerManager thread has been started.")


# import json
# import logging
# import threading
# import time
# from datetime import time as datetime_time, datetime, timedelta

# import pytz  # pip install pytz
# from kiteconnect import KiteTicker
# from tenacity import retry, stop_after_attempt, wait_exponential

# from django.conf import settings
# from trading.models import Account
# from trading.utils import get_kite, get_redis_connection, is_market_open

# # --- Logger Setup ---
# logger = logging.getLogger(__name__)

# # --- Timezone Definition ---
# IST = pytz.timezone('Asia/Kolkata')

# # --- Global Redis Client ---
# redis_client = get_redis_connection()


# def cache_instruments_for_day():
#     """
#     Fetches tradable instruments, seeds basic OHLC/LTP and cumulative volume (when available)
#     and stores a JSON instrument_map and circuit_limits in Redis.
#     """
#     logger.info("WEBSOCKET_CACHE: Starting daily unified instrument caching process...")
#     try:
#         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
#         if not master_account:
#             logger.error("WEBSOCKET_CACHE: No master account found.")
#             return

#         kite = get_kite(master_account)

#         logger.info("WEBSOCKET_CACHE: Fetching NSE instruments...")
#         nse_instruments = kite.instruments("NSE")
#         logger.info(f"WEBSOCKET_CACHE: Fetched {len(nse_instruments)} NSE instruments.")

#         logger.info("WEBSOCKET_CACHE: Fetching NFO instruments...")
#         nfo_instruments = kite.instruments("NFO")
#         logger.info(f"WEBSOCKET_CACHE: Fetched {len(nfo_instruments)} NFO instruments.")

#         all_instruments = nse_instruments + nfo_instruments

#         symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + list(settings.INDEX_SYMBOLS)
#         full_instrument_symbols = [f"NSE:{s}" for s in symbols_to_fetch]

#         logger.info(f"WEBSOCKET_CACHE: Pre-fetching initial quote data for {len(full_instrument_symbols)} main symbols...")
#         initial_quotes = {}
#         try:
#             if full_instrument_symbols:
#                 initial_quotes = kite.quote(full_instrument_symbols) or {}
#         except Exception:
#             logger.warning("WEBSOCKET_CACHE: kite.quote() failed for initial symbols; continuing without seeded quote volume")

#         instrument_map = {}
#         circuit_limits = {}

#         for inst in all_instruments:
#             token_str = str(inst['instrument_token'])
#             symbol = inst['tradingsymbol']
#             exchange = inst['exchange']
#             full_symbol = f"{exchange}:{symbol}"

#             instrument_data = {
#                 'symbol': symbol,
#                 'exchange': exchange,
#                 'lot_size': inst.get('lot_size', 1),
#                 'tick_size': inst.get('tick_size', 0.05),
#                 'open': 0,
#                 'high': 0,
#                 'low': 0,
#                 'close': 0,
#                 'ltp': 0,
#                 'change': 0,
#                 'volume': 0  # cumulative since market open
#             }

#             if inst.get('instrument_type') == 'EQ':
#                 circuit_limits[symbol] = {
#                     'upper': inst.get('upper_circuit_limit', float('inf')),
#                     'lower': inst.get('lower_circuit_limit', 0)
#                 }

#             # seed from initial quotes if present
#             if full_symbol in initial_quotes:
#                 quote = initial_quotes[full_symbol] or {}
#                 ohlc = quote.get('ohlc') or {}
#                 ltp = quote.get('last_price') or 0
#                 prev_close = ohlc.get('close', 0)
#                 seeded_volume = ohlc.get('volume') or quote.get('volume') or 0

#                 instrument_data.update({
#                     'close': prev_close,
#                     'ltp': ltp,
#                     'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0,
#                     'volume': int(seeded_volume or 0)
#                 })

#             instrument_map[token_str] = instrument_data

#         pipe = redis_client.pipeline()
#         pipe.set('instrument_map', json.dumps(instrument_map))
#         pipe.set('circuit_limits', json.dumps(circuit_limits))
#         pipe.execute()

#         logger.info(f"WEBSOCKET_CACHE: Successfully cached {len(instrument_map)} total instruments.")
#     except Exception as e:
#         logger.error(f"WEBSOCKET_CACHE: Failed to cache instruments: {e}", exc_info=True)
#         raise


# class LiveTickerManager:
#     """
#     WebSocket manager using KiteTicker. Publishes cumulative volume only (no per-tick volume).
#     """

#     def __init__(self, api_key, access_token):
#         self.kws = KiteTicker(api_key, access_token)
#         self.redis_client = get_redis_connection()
#         self.instrument_map = {}
#         self.subscribed_tokens = set()
#         self.last_publish_time = 0

#         self.kws.on_ticks = self.on_ticks
#         self.kws.on_connect = self.on_connect
#         self.kws.on_close = self.on_close
#         self.kws.on_error = self.on_error
#         self.kws.on_order_update = self.on_order_update  # optional order update handler

#     def _load_instruments_from_cache(self):
#         """Load instrument_map from Redis (JSON -> dict)."""
#         try:
#             instrument_map_json = self.redis_client.get('instrument_map')
#             if instrument_map_json:
#                 # Redis client may return bytes; ensure string
#                 if isinstance(instrument_map_json, bytes):
#                     instrument_map_json = instrument_map_json.decode('utf-8')
#                 self.instrument_map = json.loads(instrument_map_json)
#                 logger.info(f"WEBSOCKET: Successfully loaded {len(self.instrument_map)} instruments from Redis cache.")
#                 return True
#             else:
#                 logger.error("WEBSOCKET: 'instrument_map' not found in Redis cache.")
#                 return False
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Failed to load instruments from Redis cache: {e}", exc_info=True)
#             return False

#     def on_order_update(self, ws, order):
#         """
#         Optional: publishes order updates to a user-specific Redis channel.
#         Keeps minimal fields. No changes to volume handling here.
#         """
#         try:
#             user_id = order.get('user_id')
#             if not user_id:
#                 return

#             account = Account.objects.filter(user__username=user_id).first()
#             if not account:
#                 return

#             channel = f"order_updates:{account.id}"
#             message = json.dumps({
#                 'order_id': order.get('order_id'),
#                 'status': order.get('status'),
#                 'status_message': order.get('status_message')
#             })
#             self.redis_client.publish(channel, message)
#         except Exception as e:
#             logger.error(f"WEBSOCKET_ORDER_UPDATE: Error processing order update: {e}", exc_info=True)

#     def on_ticks(self, ws, ticks):
    
#         for tick in ticks:
#             token = tick.get('instrument_token') or tick.get('token') or tick.get('instrumentToken')
#             if token is None:
#                 continue
#             token_str = str(token)

#             if token_str not in self.instrument_map:
#                 continue

#             instrument = self.instrument_map[token_str]

#             # --- LTP normalization & coercion ---
#             ltp_raw = tick.get('last_price') or tick.get('last_traded_price') or tick.get('ltp') or instrument.get('ltp', 0)
#             try:
#                 instrument['ltp'] = float(ltp_raw)
#             except Exception:
#                 try:
#                     instrument['ltp'] = float(str(ltp_raw))
#                 except Exception:
#                     instrument['ltp'] = float(instrument.get('ltp', 0) or 0)

#             # --- OHLC ---
#             if 'ohlc' in tick and isinstance(tick['ohlc'], dict):
#                 ohlc = tick['ohlc']
#                 instrument['open'] = ohlc.get('open', instrument.get('open', 0))
#                 instrument['high'] = ohlc.get('high', instrument.get('high', 0))
#                 instrument['low'] = ohlc.get('low', instrument.get('low', 0))
#                 instrument['close'] = ohlc.get('close', instrument.get('close', 0))
#             else:
#                 instrument['open'] = tick.get('open', instrument.get('open', 0))
#                 instrument['high'] = tick.get('high', instrument.get('high', 0))
#                 instrument['low'] = tick.get('low', instrument.get('low', 0))
#                 instrument['close'] = tick.get('close', instrument.get('close', 0))

#             # --- ONLY cumulative 'volume' handling (defensive) ---
#             raw_vol = tick.get('volume_traded') or tick.get('volume') or tick.get('total_traded_quantity') or tick.get('total_volume') or tick.get('qty') or None
#             if raw_vol is not None:
#                 try:
#                     instrument['volume'] = int(raw_vol)
#                 except (TypeError, ValueError):
#                     try:
#                         instrument['volume'] = int(float(raw_vol))
#                     except Exception:
#                         instrument['volume'] = int(instrument.get('volume', 0) or 0)
#             else:
#                 instrument['volume'] = int(instrument.get('volume', 0) or 0)

#             # --- recompute change% based on seeded/previous close if present ---
#             prev_close = instrument.get('close', 0)
#             if prev_close:
#                 try:
#                     instrument['change'] = ((instrument['ltp'] - prev_close) / prev_close) * 100
#                 except Exception:
#                     instrument['change'] = instrument.get('change', 0)

#         # rate-limit publishes to Redis
#         now = time.time()
#         if now - self.last_publish_time > 0.1:
#             self.publish_to_redis()
#             self.last_publish_time = now

#     def publish_to_redis(self):
#         """
#         Publish consolidated live data to Redis.
#         Only cumulative 'volume' is published along with essential OHLC/LTP/change.
#         """
#         try:
#             pipe = self.redis_client.pipeline()

#             live_ohlc_for_engine = {}
#             for data in self.instrument_map.values():
#                 if data.get('ltp', 0) <= 0 or data.get('open', 0) <= 0:
#                     continue

#                 live_ohlc_for_engine[data['symbol']] = {
#                     'ltp': data.get('ltp', 0),
#                     'open': data.get('open', 0),
#                     'high': data.get('high', 0),
#                     'low': data.get('low', 0),
#                     'close': data.get('close', 0),
#                     'change': data.get('change', 0),
#                     'sector': settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A'),
#                     'volume': int(data.get('volume', 0)),  # cumulative since market open ONLY
#                 }

#             if live_ohlc_for_engine:
#                 pipe.set('live_ohlc_data', json.dumps(live_ohlc_for_engine))

#             # simplified ticks list for other consumers, include cumulative volume
#             ticks_for_engine = [
#                 {
#                     'instrument_token': token,
#                     'last_price': data.get('ltp', 0),
#                     'volume': int(data.get('volume', 0))
#                 }
#                 for token, data in self.instrument_map.items() if data.get('ltp', 0) > 0
#             ]
#             if ticks_for_engine:
#                 pipe.publish('ticks_channel', json.dumps(ticks_for_engine))

#             # UI/top-lists: include volume (only) with essential fields
#             stocks_to_publish = [
#                 {
#                     'symbol': inst['symbol'],
#                     'ltp': inst['ltp'],
#                     'change': inst['change'],
#                     'day_open': inst['open'],
#                     'day_high': inst['high'],
#                     'day_low': inst['low'],
#                     'sector': settings.STOCK_INDEX_MAPPING.get(inst['symbol'], 'N/A'),
#                     'volume': int(inst.get('volume', 0)),
#                 }
#                 for inst in self.instrument_map.values()
#                 if inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst.get('ltp', 0) > 0
#             ]

#             indices = [inst for inst in self.instrument_map.values() if inst['symbol'] in settings.INDEX_SYMBOLS and inst.get('ltp', 0) > 0]

#             stocks_to_publish.sort(key=lambda x: x['change'], reverse=True)
#             indices.sort(key=lambda x: x['change'], reverse=True)

#             pipe.set('top_gainers', json.dumps(stocks_to_publish[:20]))
#             pipe.set('top_losers', json.dumps(stocks_to_publish[-20:][::-1]))
#             pipe.set('top_sectors', json.dumps(indices[:10]))
#             pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))

#             pipe.execute()
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

#     def on_connect(self, ws, response):
#         """Callback for successful connection. Subscribes in FULL mode (so 'volume' is available)."""
#         logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
#         self.redis_client.set('websocket_status', 'connected')

#         # subscribe to relevant tokens (stocks + indices)
#         stock_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.STOCK_INDEX_MAPPING]
#         index_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.INDEX_SYMBOLS]

#         tokens_to_subscribe = list(set(stock_tokens + index_tokens))
#         self.subscribed_tokens = set(tokens_to_subscribe)

#         if tokens_to_subscribe:
#             ws.subscribe(tokens_to_subscribe)
#             ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)  # full provides cumulative volume + depth
#             logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

#     def on_close(self, ws, code, reason):
#         logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
#         self.redis_client.set('websocket_status', 'disconnected')

#     def on_error(self, ws, code, reason):
#         logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

#     @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10))
#     def start_connection(self):
#         logger.info("WEBSOCKET: Starting Kite Ticker connection...")
#         self.kws.connect(threaded=True)

#     def stop_connection(self):
#         logger.info("WEBSOCKET: Stopping Kite Ticker connection...")
#         try:
#             self.kws.close(1000, "Manual stop")
#         except Exception:
#             logger.exception("WEBSOCKET: Error while closing kws")

#     def run(self):
#         """
#         Lifecycle manager: loads cache, waits for market connect time, auto-reconnects, and disconnects at day end.
#         """
#         if not self._load_instruments_from_cache():
#             logger.warning("WEBSOCKET: Instrument map not found. Attempting to build it now...")
#             try:
#                 cache_instruments_for_day()
#                 if not self._load_instruments_from_cache():
#                     logger.critical("WEBSOCKET: CRITICAL FAILURE. Could not build or load instrument cache. WebSocket thread cannot start.")
#                     return
#             except Exception as e:
#                 logger.critical(f"WEBSOCKET: CRITICAL FAILURE. Exception during cache rebuild: {e}. WebSocket thread cannot start.")
#                 return

#         while True:
#             connect_time = datetime_time(9, 10)
#             disconnect_time = datetime_time(15, 35)

#             now_dt_ist = datetime.now(IST)
#             today_ist = now_dt_ist.date()

#             # skip weekends
#             if today_ist.weekday() >= 5:
#                 time.sleep(3600)
#                 continue

#             target_connect_dt_ist = IST.localize(datetime.combine(today_ist, connect_time))

#             if now_dt_ist < target_connect_dt_ist:
#                 sleep_seconds = (target_connect_dt_ist - now_dt_ist).total_seconds()
#                 if sleep_seconds > 0:
#                     time.sleep(sleep_seconds)

#             if datetime.now(IST).time() < disconnect_time:
#                 if not self.kws.is_connected():
#                     try:
#                         self.start_connection()
#                     except Exception as e:
#                         logger.error(f"WEBSOCKET: Initial connection attempt failed: {e}", exc_info=True)

#                 while datetime.now(IST).time() < disconnect_time:
#                     if not self.kws.is_connected():
#                         logger.warning("WEBSOCKET: Disconnected during trading hours! Attempting to reconnect...")
#                         try:
#                             self.start_connection()
#                         except Exception as e:
#                             logger.error(f"WEBSOCKET: Reconnection attempt failed: {e}", exc_info=True)
#                     time.sleep(30)  # health check interval

#             # after market close, ensure socket stopped
#             if self.kws.is_connected():
#                 self.stop_connection()

#             # sleep until ~1 minute before next connect time
#             tomorrow_ist = today_ist + timedelta(days=1)
#             next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
#             wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
#             sleep_until_tomorrow_seconds = (wake_up_dt - datetime.now(IST)).total_seconds()

#             if sleep_until_tomorrow_seconds > 0:
#                 time.sleep(sleep_until_tomorrow_seconds)


# def start_websocket_thread(master_account):
#     """Start LiveTickerManager in a daemon thread."""
#     if not redis_client:
#         logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
#         return

#     ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
#     thread = threading.Thread(target=ticker_manager.run, daemon=True)
#     thread.start()
#     logger.info("WEBSOCKET: LiveTickerManager thread has been started.")

# import json
# import logging
# import threading
# import time
# from datetime import time as datetime_time, datetime, timedelta

# import pytz  # pip install pytz
# from kiteconnect import KiteTicker
# from tenacity import retry, stop_after_attempt, wait_exponential

# from django.conf import settings
# from trading.models import Account
# from trading.utils import get_kite, get_redis_connection, is_market_open

# # --- Logger Setup ---
# logger = logging.getLogger(__name__)

# # --- Timezone Definition ---
# IST = pytz.timezone('Asia/Kolkata')

# # --- Global Redis Client ---
# redis_client = get_redis_connection()


# def cache_instruments_for_day():
#     """
#     Fetches tradable instruments, seeds basic OHLC/LTP and cumulative volume (when available)
#     and stores a JSON instrument_map and circuit_limits in Redis.
#     """
#     logger.info("WEBSOCKET_CACHE: Starting daily unified instrument caching process...")
#     try:
#         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
#         if not master_account:
#             logger.error("WEBSOCKET_CACHE: No master account found.")
#             return

#         kite = get_kite(master_account)

#         logger.info("WEBSOCKET_CACHE: Fetching NSE instruments...")
#         nse_instruments = kite.instruments("NSE")
#         logger.info(f"WEBSOCKET_CACHE: Fetched {len(nse_instruments)} NSE instruments.")

#         logger.info("WEBSOCKET_CACHE: Fetching NFO instruments...")
#         nfo_instruments = kite.instruments("NFO")
#         logger.info(f"WEBSOCKET_CACHE: Fetched {len(nfo_instruments)} NFO instruments.")

#         all_instruments = nse_instruments + nfo_instruments

#         symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + list(settings.INDEX_SYMBOLS)
#         full_instrument_symbols = [f"NSE:{s}" for s in symbols_to_fetch]

#         logger.info(f"WEBSOCKET_CACHE: Pre-fetching initial quote data for {len(full_instrument_symbols)} main symbols...")
#         initial_quotes = {}
#         try:
#             if full_instrument_symbols:
#                 initial_quotes = kite.quote(full_instrument_symbols) or {}
#         except Exception:
#             logger.warning("WEBSOCKET_CACHE: kite.quote() failed for initial symbols; continuing without seeded quote volume")

#         instrument_map = {}
#         circuit_limits = {}

#         for inst in all_instruments:
#             token_str = str(inst['instrument_token'])
#             symbol = inst['tradingsymbol']
#             exchange = inst['exchange']
#             full_symbol = f"{exchange}:{symbol}"

#             instrument_data = {
#                 'symbol': symbol,
#                 'exchange': exchange,
#                 'lot_size': inst.get('lot_size', 1),
#                 'tick_size': inst.get('tick_size', 0.05),
#                 'open': 0, # Day open
#                 'high': 0, # Day high
#                 'low': 0, # Day low
#                 'close': 0, # Day close
#                 'ltp': 0,
#                 'change': 0,
#                 'volume': 0,  # cumulative since market open
#                 'timestamp': None, # To store the latest timestamp
#             }

#             if inst.get('instrument_type') == 'EQ':
#                 circuit_limits[symbol] = {
#                     'upper': inst.get('upper_circuit_limit', float('inf')),
#                     'lower': inst.get('lower_circuit_limit', 0)
#                 }

#             # seed from initial quotes if present
#             if full_symbol in initial_quotes:
#                 quote = initial_quotes[full_symbol] or {}
#                 ohlc = quote.get('ohlc') or {}
#                 ltp = quote.get('last_price') or 0
#                 prev_close = ohlc.get('close', 0)
#                 seeded_volume = ohlc.get('volume') or quote.get('volume') or 0
                
#                 # --- FIX: Directly use the datetime object from the API response ---
#                 timestamp = quote.get('timestamp') or quote.get('last_trade_time') or None

#                 instrument_data.update({
#                     'open': ohlc.get('open', 0),
#                     'high': ohlc.get('high', 0),
#                     'low': ohlc.get('low', 0),
#                     'close': prev_close,
#                     'ltp': ltp,
#                     'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0,
#                     'volume': int(seeded_volume or 0),
#                     'timestamp': timestamp,
#                 })

#             instrument_map[token_str] = instrument_data

#         pipe = redis_client.pipeline()
#         # --- FIX: Use default=str to properly serialize datetime objects to ISO format ---
#         pipe.set('instrument_map', json.dumps(instrument_map, default=str))
#         pipe.set('circuit_limits', json.dumps(circuit_limits))
#         pipe.execute()

#         logger.info(f"WEBSOCKET_CACHE: Successfully cached {len(instrument_map)} total instruments.")
#     except Exception as e:
#         logger.error(f"WEBSOCKET_CACHE: Failed to cache instruments: {e}", exc_info=True)
#         raise


# class LiveTickerManager:
#     """
#     WebSocket manager using KiteTicker. Publishes consolidated live data to Redis.
#     """

#     def __init__(self, api_key, access_token):
#         self.kws = KiteTicker(api_key, access_token)
#         self.redis_client = get_redis_connection()
#         self.instrument_map = {}
#         self.subscribed_tokens = set()
#         self.last_publish_time = 0

#         self.kws.on_ticks = self.on_ticks
#         self.kws.on_connect = self.on_connect
#         self.kws.on_close = self.on_close
#         self.kws.on_error = self.on_error
#         self.kws.on_order_update = self.on_order_update

#     def _load_instruments_from_cache(self):
#         """Load instrument_map from Redis (JSON -> dict)."""
#         try:
#             instrument_map_json = self.redis_client.get('instrument_map')
#             if instrument_map_json:
#                 if isinstance(instrument_map_json, bytes):
#                     instrument_map_json = instrument_map_json.decode('utf-8')
#                 self.instrument_map = json.loads(instrument_map_json)
#                 for token, data in self.instrument_map.items():
#                     if data.get('timestamp'):
#                         data['timestamp'] = datetime.fromisoformat(data['timestamp'])
#                 logger.info(f"WEBSOCKET: Successfully loaded {len(self.instrument_map)} instruments from Redis cache.")
#                 return True
#             else:
#                 logger.error("WEBSOCKET: 'instrument_map' not found in Redis cache.")
#                 return False
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Failed to load instruments from Redis cache: {e}", exc_info=True)
#             return False

#     def on_order_update(self, ws, order):
#         """
#         Publishes order updates to a user-specific Redis channel.
#         """
#         try:
#             user_id = order.get('user_id')
#             if not user_id:
#                 return

#             account = Account.objects.filter(user__username=user_id).first()
#             if not account:
#                 return

#             channel = f"order_updates:{account.id}"
#             message = json.dumps({
#                 'order_id': order.get('order_id'),
#                 'status': order.get('status'),
#                 'status_message': order.get('status_message')
#             })
#             self.redis_client.publish(channel, message)
#         except Exception as e:
#             logger.error(f"WEBSOCKET_ORDER_UPDATE: Error processing order update: {e}", exc_info=True)

#     def on_ticks(self, ws, ticks):
#         for tick in ticks:
#             token = tick.get('instrument_token') or tick.get('token') or tick.get('instrumentToken')
#             if token is None:
#                 continue
#             token_str = str(token)

#             if token_str not in self.instrument_map:
#                 continue

#             instrument = self.instrument_map[token_str]

#             # --- Extract data points ---
#             ltp = tick.get('last_price') or instrument.get('ltp', 0)
#             ohlc_tick = tick.get('ohlc') or {}
            
#             # --- Capture timestamp from the tick itself ---
#             timestamp = tick.get('timestamp')
            
#             # Update day's OHLC
#             instrument['open'] = ohlc_tick.get('open', instrument.get('open', 0))
#             instrument['high'] = ohlc_tick.get('high', instrument.get('high', 0))
#             instrument['low'] = ohlc_tick.get('low', instrument.get('low', 0))
#             instrument['close'] = ohlc_tick.get('close', instrument.get('close', 0))

#             # Store the current LTP
#             instrument['ltp'] = float(ltp)
            
#             if timestamp:
#                 instrument['timestamp'] = timestamp

#             prev_close = instrument.get('close', 0)
#             if prev_close:
#                 instrument['change'] = ((instrument['ltp'] - prev_close) / prev_close) * 100
#             else:
#                 instrument['change'] = instrument.get('change', 0)

#             # Update volume
#             raw_vol = tick.get('volume_traded') or tick.get('volume') or tick.get('total_traded_quantity') or tick.get('total_volume') or tick.get('qty')
#             if raw_vol is not None:
#                 try:
#                     instrument['volume'] = int(raw_vol)
#                 except (TypeError, ValueError):
#                     instrument['volume'] = int(instrument.get('volume', 0) or 0)
#             else:
#                 instrument['volume'] = int(instrument.get('volume', 0) or 0)

#         now = time.time()
#         if now - self.last_publish_time > 0.1:
#             self.publish_to_redis()
#             self.last_publish_time = now

#     def publish_to_redis(self):
#         """
#         Publish consolidated live data to Redis, including both intraday and day OHLC.
#         """
#         try:
#             pipe = self.redis_client.pipeline()
#             live_ohlc_for_engine = {}
#             for data in self.instrument_map.values():
#                 if data.get('ltp', 0) <= 0 or data.get('open', 0) <= 0 or data.get('timestamp') is None:
#                     continue

#                 live_ohlc_for_engine[data['symbol']] = {
#                     'ltp': data.get('ltp', 0),
#                     'open': data.get('open', 0),
#                     'high': data.get('high', 0),
#                     'low': data.get('low', 0),
#                     'close': data.get('close', 0),
#                     'change': data.get('change', 0),
#                     'sector': settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A'),
#                     'volume': int(data.get('volume', 0)),
#                     'timestamp': data.get('timestamp').isoformat(),
#                 }
            
#             if live_ohlc_for_engine:
#                 pipe.set('live_ohlc_data', json.dumps(live_ohlc_for_engine))

#             stocks_to_publish = [
#                 {
#                     'symbol': inst['symbol'],
#                     'ltp': inst['ltp'],
#                     'change': inst['change'],
#                     'day_open': inst['open'],
#                     'day_high': inst['high'],
#                     'day_low': inst['low'],
#                     'sector': settings.STOCK_INDEX_MAPPING.get(inst['symbol'], 'N/A'),
#                     'volume': int(inst.get('volume', 0)),
#                     # --- FIX: Convert timestamp to ISO string before JSON serialization ---
#                     'timestamp': inst['timestamp'].isoformat() if inst.get('timestamp') else None,
#                 }
#                 for inst in self.instrument_map.values()
#                 if inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst.get('ltp', 0) > 0
#             ]

#             indices = [
#                 {
#                     'symbol': inst['symbol'],
#                     'ltp': inst['ltp'],
#                     'change': inst['change'],
#                     'day_open': inst['open'],
#                     'day_high': inst['high'],
#                     'day_low': inst['low'],
#                     # --- FIX: Convert timestamp to ISO string before JSON serialization ---
#                     'timestamp': inst['timestamp'].isoformat() if inst.get('timestamp') else None,
#                 }
#                 for inst in self.instrument_map.values() 
#                 if inst['symbol'] in settings.INDEX_SYMBOLS and inst.get('ltp', 0) > 0
#             ]

#             stocks_to_publish.sort(key=lambda x: x['change'], reverse=True)
#             indices.sort(key=lambda x: x['change'], reverse=True)

#             pipe.set('top_gainers', json.dumps(stocks_to_publish[:20]))
#             pipe.set('top_losers', json.dumps(stocks_to_publish[-20:][::-1]))
#             pipe.set('top_sectors', json.dumps(indices[:10]))
#             pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))

#             pipe.execute()
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

#     def on_connect(self, ws, response):
#         """Callback for successful connection. Subscribes in FULL mode."""
#         logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
#         self.redis_client.set('websocket_status', 'connected')

#         stock_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.STOCK_INDEX_MAPPING]
#         index_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.INDEX_SYMBOLS]

#         tokens_to_subscribe = list(set(stock_tokens + index_tokens))
#         self.subscribed_tokens = set(tokens_to_subscribe)

#         if tokens_to_subscribe:
#             ws.subscribe(tokens_to_subscribe)
#             ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
#             logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

#     def on_close(self, ws, code, reason):
#         logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
#         self.redis_client.set('websocket_status', 'disconnected')

#     def on_error(self, ws, code, reason):
#         logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

#     @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10))
#     def start_connection(self):
#         logger.info("WEBSOCKET: Starting Kite Ticker connection...")
#         self.kws.connect(threaded=True)

#     def stop_connection(self):
#         logger.info("WEBSOCKET: Stopping Kite Ticker connection...")
#         try:
#             self.kws.close(1000, "Manual stop")
#         except Exception:
#             logger.exception("WEBSOCKET: Error while closing kws")

#     def run(self):
#         """
#         Lifecycle manager: loads cache, waits for market connect time, auto-reconnects, and disconnects at day end.
#         """
#         if not self._load_instruments_from_cache():
#             logger.warning("WEBSOCKET: Instrument map not found. Attempting to build it now...")
#             try:
#                 cache_instruments_for_day()
#                 if not self._load_instruments_from_cache():
#                     logger.critical("WEBSOCKET: CRITICAL FAILURE. Could not build or load instrument cache. WebSocket thread cannot start.")
#                     return
#             except Exception as e:
#                 logger.critical(f"WEBSOCKET: CRITICAL FAILURE. Exception during cache rebuild: {e}. WebSocket thread cannot start.")
#                 return

#         while True:
#             connect_time = datetime_time(9, 10)
#             disconnect_time = datetime_time(15, 35)

#             now_dt_ist = datetime.now(IST)
#             today_ist = now_dt_ist.date()

#             # skip weekends
#             if today_ist.weekday() >= 5:
#                 time.sleep(3600)
#                 continue

#             target_connect_dt_ist = IST.localize(datetime.combine(today_ist, connect_time))

#             if now_dt_ist < target_connect_dt_ist:
#                 sleep_seconds = (target_connect_dt_ist - now_dt_ist).total_seconds()
#                 if sleep_seconds > 0:
#                     time.sleep(sleep_seconds)

#             if datetime.now(IST).time() < disconnect_time:
#                 if not self.kws.is_connected():
#                     try:
#                         self.start_connection()
#                     except Exception as e:
#                         logger.error(f"WEBSOCKET: Initial connection attempt failed: {e}", exc_info=True)

#                 while datetime.now(IST).time() < disconnect_time:
#                     if not self.kws.is_connected():
#                         logger.warning("WEBSOCKET: Disconnected during trading hours! Attempting to reconnect...")
#                         try:
#                             self.start_connection()
#                         except Exception as e:
#                             logger.error(f"WEBSOCKET: Reconnection attempt failed: {e}", exc_info=True)
#                     time.sleep(30)  # health check interval

#             if self.kws.is_connected():
#                 self.stop_connection()

#             tomorrow_ist = today_ist + timedelta(days=1)
#             next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
#             wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
#             sleep_until_tomorrow_seconds = (wake_up_dt - datetime.now(IST)).total_seconds()

#             if sleep_until_tomorrow_seconds > 0:
#                 time.sleep(sleep_until_tomorrow_seconds)

# def start_websocket_thread(master_account):
#     """Start LiveTickerManager in a daemon thread."""
#     if not redis_client:
#         logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
#         return

#     ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
#     thread = threading.Thread(target=ticker_manager.run, daemon=True)
#     thread.start()
#     logger.info("WEBSOCKET: LiveTickerManager thread has been started.")

# trading/websockets.py
import json
import logging
import threading
import time
from datetime import datetime, timezone, time as datetime_time, timedelta

import pytz
from kiteconnect import KiteTicker
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from django.conf import settings
from trading.models import Account
from trading.utils import get_kite, get_redis_connection, is_market_open

logger = logging.getLogger(__name__)

# Timezones
IST = pytz.timezone('Asia/Kolkata')

# Global redis client
redis_client = get_redis_connection()


# -----------------------
# Utilities: timestamp parsing & JSON sanitization
# -----------------------
def _normalize_timestamp_to_dt(ts):
    """
    Convert ts (datetime | str ISO | int/float epoch s|ms) -> timezone-aware UTC datetime.
    Returns None if cannot parse.
    """
    if ts is None:
        return None

    # already datetime
    if isinstance(ts, datetime):
        dt = ts
        if dt.tzinfo is None:
            # assume naive timestamps are UTC (adjust if your source uses IST-naive)
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    # numeric epoch
    if isinstance(ts, (int, float)):
        try:
            # treat >1e12 as ms
            if abs(ts) > 1e12:
                return datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc)
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except Exception:
            return None

    # string: try ISO -> dateutil -> pandas fallback
    if isinstance(ts, str):
        try:
            dt = datetime.fromisoformat(ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            try:
                from dateutil import parser as _parser
                dt = _parser.parse(ts)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc)
            except Exception:
                try:
                    import pandas as _pd
                    pdt = _pd.to_datetime(ts, utc=True)
                    if pdt is _pd.NaT:
                        return None
                    return pdt.to_pydatetime().astimezone(timezone.utc)
                except Exception:
                    return None
    return None


def _normalize_timestamp_to_iso(ts):
    """Return ISO string in UTC or None."""
    dt = _normalize_timestamp_to_dt(ts)
    return dt.isoformat() if dt is not None else None


def _sanitize_for_json(obj):
    """
    Recursively convert python objects to JSON-friendly types:
      - datetime -> ISO string
      - bytes -> decoded string
      - set -> list
      - other mapping/list handled recursively
    """
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_for_json(v) for v in obj]
    if isinstance(obj, set):
        return [_sanitize_for_json(v) for v in obj]
    if isinstance(obj, bytes):
        try:
            return obj.decode('utf-8')
        except Exception:
            return obj.decode('latin1', errors='ignore')
    if isinstance(obj, datetime):
        try:
            return obj.isoformat()
        except Exception:
            return str(obj)
    # common numeric/nice types are JSON serializable; fallback to str for unknown objects
    try:
        json.dumps(obj)
        return obj
    except Exception:
        return str(obj)


# -----------------------
# Historical helper for previous trading day OHLC
# -----------------------
def _fetch_historical_data_for_day(kite, instruments):
    """
    Build a mapping: {symbol: {'open':, 'high':, 'low':, 'close':, 'timestamp': ISO}}
    using 5-minute historical candles across previous trading day (09:15 IST -> 15:30 IST).
    This helper is called at cache time and may be rate/time intensive.
    """
    result = {}
    try:
        today_ist = datetime.now(IST).date()
        prev_day = today_ist - timedelta(days=1)
        while prev_day.weekday() >= 5:
            prev_day -= timedelta(days=1)

        from_time_ist = IST.localize(datetime.combine(prev_day, datetime_time(9, 15)))
        to_time_ist = IST.localize(datetime.combine(prev_day, datetime_time(15, 30)))
        from_time_utc = from_time_ist.astimezone(timezone.utc)
        to_time_utc = to_time_ist.astimezone(timezone.utc)

        logger.info(f"WEBSOCKET_CACHE: Fetching prev-day candles for {prev_day.isoformat()} ({from_time_utc.isoformat()} -> {to_time_utc.isoformat()})")

        symbol_to_token = {inst['tradingsymbol']: inst['instrument_token'] for inst in instruments}

        for symbol, token in symbol_to_token.items():
            try:
                # Try to fetch 5min candles; if fails skip that symbol
                candles = []
                try:
                    candles = kite.historical_data(token, from_time_utc, to_time_utc, "5minute") or []
                except Exception as e:
                    logger.debug(f"WEBSOCKET_CACHE: historical_data(5min) failed for {symbol}: {e}")

                if not candles:
                    continue

                day_open = candles[0].get('open')
                day_close = candles[-1].get('close')
                highs = [c.get('high') for c in candles if 'high' in c]
                lows = [c.get('low') for c in candles if 'low' in c]
                day_high = max(highs) if highs else None
                day_low = min(lows) if lows else None
                raw_ts = candles[-1].get('date') if isinstance(candles[-1], dict) else None
                iso_ts = _normalize_timestamp_to_iso(raw_ts)

                result[symbol] = {
                    'open': day_open,
                    'high': day_high,
                    'low': day_low,
                    'close': day_close,
                    'timestamp': iso_ts,
                }
            except Exception as e:
                logger.debug(f"WEBSOCKET_CACHE: skipped {symbol} due to: {e}")
    except Exception:
        logger.exception("WEBSOCKET_CACHE: Failed fetching historical day data.")
    return result


# -----------------------
# Cache builder (retry-protected)
# -----------------------
@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10), retry=retry_if_exception_type(Exception))
def cache_instruments_for_day():
    """
    Fetches instruments and seeds the Redis caches:
      - instrument_map
      - circuit_limits
      - previous_day_ohlc
    """
    logger.info("WEBSOCKET_CACHE: Starting daily unified instrument caching process...")

    master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
    if not master_account or not getattr(master_account, 'access_token', None):
        logger.critical("WEBSOCKET_CACHE: No master account found or token missing.")
        raise Exception("Master account not connected.")

    kite = get_kite(master_account)

    # Fetch instruments
    try:
        nse_instruments = kite.instruments("NSE") or []
    except Exception as e:
        logger.exception(f"WEBSOCKET_CACHE: kite.instruments('NSE') failed: {e}")
        nse_instruments = []

    try:
        nfo_instruments = kite.instruments("NFO") or []
    except Exception as e:
        logger.exception(f"WEBSOCKET_CACHE: kite.instruments('NFO') failed: {e}")
        nfo_instruments = []

    all_instruments = nse_instruments + nfo_instruments
    logger.info(f"WEBSOCKET_CACHE: Fetched {len(all_instruments)} instruments.")

    # Symbols to prefetch
    symbols_to_fetch = list(getattr(settings, "STOCK_INDEX_MAPPING", {}).keys()) + list(getattr(settings, "INDEX_SYMBOLS", [])) + list(getattr(settings, "SIMULATION_FNO_STOCKS", []))
    unique_symbols = list(set(symbols_to_fetch))
    full_instrument_symbols = [f"NSE:{s}" for s in unique_symbols]

    initial_quotes = {}
    if full_instrument_symbols:
        try:
            initial_quotes = kite.quote(full_instrument_symbols) or {}
        except Exception as e:
            logger.warning(f"WEBSOCKET_CACHE: kite.quote() failed: {e}")

    previous_day_ohlc = _fetch_historical_data_for_day(kite, all_instruments)

    instrument_map = {}
    circuit_limits = {}
    previous_day_data = previous_day_ohlc or {}

    for inst in all_instruments:
        try:
            token_str = str(inst.get('instrument_token'))
            symbol = inst.get('tradingsymbol')
            exchange = inst.get('exchange')
            full_symbol = f"{exchange}:{symbol}"

            quote = (initial_quotes.get(full_symbol) or {}) if isinstance(initial_quotes, dict) else {}
            ohlc = quote.get('ohlc') or {}
            ltp = quote.get('last_price') or 0
            prev_close = ohlc.get('close', 0)
            seeded_volume = ohlc.get('volume') or 0
            timestamp = quote.get('timestamp') or quote.get('last_trade_time') or None
            iso_ts = _normalize_timestamp_to_iso(timestamp) if timestamp else None

            instrument_data = {
                'symbol': symbol,
                'exchange': exchange,
                'lot_size': inst.get('lot_size', 1),
                'tick_size': inst.get('tick_size', 0.05),
                'open': ohlc.get('open', 0),
                'high': ohlc.get('high', 0),
                'low': ohlc.get('low', 0),
                'close': prev_close,
                'ltp': float(ltp) if ltp is not None else 0.0,
                'change': ((float(ltp) - prev_close) / prev_close * 100) if prev_close else 0,
                'volume': int(seeded_volume),
                'timestamp': iso_ts,
            }

            if inst.get('instrument_type') == 'EQ':
                circuit_limits[symbol] = {
                    'upper': inst.get('upper_circuit_limit', float('inf')),
                    'lower': inst.get('lower_circuit_limit', 0)
                }

            instrument_map[token_str] = instrument_data
        except Exception as e:
            logger.debug(f"WEBSOCKET_CACHE: skipped instrument due to error: {e}")

    try:
        pipe = redis_client.pipeline()
        pipe.set('instrument_map', json.dumps(instrument_map, default=str))
        pipe.set('circuit_limits', json.dumps(circuit_limits, default=str))
        pipe.set('previous_day_ohlc', json.dumps(previous_day_data, default=str))
        pipe.execute()
        logger.info(f"WEBSOCKET_CACHE: Cached {len(instrument_map)} instruments.")
    except Exception:
        logger.exception("WEBSOCKET_CACHE: Failed to write caches to Redis.")
        raise


# -----------------------
# LiveTickerManager class
# -----------------------
class LiveTickerManager:
    """
    WebSocket manager using KiteTicker. Publishes consolidated live data to Redis.
    """
    def __init__(self, api_key, access_token):
        self.kws = KiteTicker(api_key, access_token)
        self.redis_client = get_redis_connection()
        self.instrument_map = {}
        self.subscribed_tokens = set()
        self.last_publish_time = 0

        # attach callbacks
        self.kws.on_ticks = self.on_ticks
        self.kws.on_connect = self.on_connect
        self.kws.on_close = self.on_close
        self.kws.on_error = self.on_error
        try:
            self.kws.on_order_update = self.on_order_update
        except Exception:
            pass

    def _load_instruments_from_cache(self):
        """Load instrument_map from Redis (JSON -> dict) and normalize timestamps to datetime in-memory."""
        try:
            instrument_map_json = self.redis_client.get('instrument_map')
            if instrument_map_json:
                if isinstance(instrument_map_json, bytes):
                    instrument_map_json = instrument_map_json.decode('utf-8')
                self.instrument_map = json.loads(instrument_map_json)
                for token, data in self.instrument_map.items():
                    ts = data.get('timestamp')
                    if ts:
                        parsed = _normalize_timestamp_to_dt(ts)
                        data['timestamp'] = parsed
                    else:
                        data['timestamp'] = None
                logger.info(f"WEBSOCKET: Loaded {len(self.instrument_map)} instruments from Redis.")
                return True
            logger.error("WEBSOCKET: 'instrument_map' not found in Redis.")
            return False
        except Exception:
            logger.exception("WEBSOCKET: Failed to load instruments from cache.")
            return False

    def on_order_update(self, ws, order):
        """Publish order update to per-account Redis channel."""
        try:
            user_id = order.get('user_id')
            if not user_id:
                return
            account = Account.objects.filter(user__username=user_id).first()
            if not account:
                return
            channel = f"order_updates:{account.id}"
            message = json.dumps({'order_id': order.get('order_id'), 'status': order.get('status'), 'status_message': order.get('status_message'), 'raw': order}, default=str)
            self.redis_client.publish(channel, message)
        except Exception:
            logger.exception("WEBSOCKET_ORDER_UPDATE: Error processing order update.")

    def on_ticks(self, ws, ticks):
        """Handle incoming tick list from KiteTicker and update in-memory instrument_map."""
        for tick in ticks:
            token = tick.get('instrument_token') or tick.get('token') or tick.get('instrumentToken')
            if token is None:
                continue
            token_str = str(token)
            if token_str not in self.instrument_map:
                continue
            instrument = self.instrument_map[token_str]

            # LTP normalization
            ltp_raw = tick.get('last_price') or tick.get('last_traded_price') or tick.get('ltp') or instrument.get('ltp', 0)
            try:
                instrument['ltp'] = float(ltp_raw)
            except Exception:
                try:
                    instrument['ltp'] = float(str(ltp_raw))
                except Exception:
                    instrument['ltp'] = float(instrument.get('ltp', 0) or 0)

            # OHLC update
            if 'ohlc' in tick and isinstance(tick['ohlc'], dict):
                ohlc = tick['ohlc']
                instrument['open'] = ohlc.get('open', instrument.get('open', 0))
                instrument['high'] = ohlc.get('high', instrument.get('high', 0))
                instrument['low'] = ohlc.get('low', instrument.get('low', 0))
                instrument['close'] = ohlc.get('close', instrument.get('close', 0))
            else:
                instrument['open'] = tick.get('open', instrument.get('open', 0))
                instrument['high'] = tick.get('high', instrument.get('high', 0))
                instrument['low'] = tick.get('low', instrument.get('low', 0))
                instrument['close'] = tick.get('close', instrument.get('close', 0))

            # timestamp
            raw_ts = tick.get('timestamp') or tick.get('last_trade_time') or None
            parsed_ts = _normalize_timestamp_to_dt(raw_ts) if raw_ts else datetime.now(timezone.utc)
            instrument['timestamp'] = parsed_ts

            # change %
            prev_close = instrument.get('close', 0)
            if prev_close:
                try:
                    instrument['change'] = ((instrument.get('ltp', 0) - prev_close) / prev_close) * 100
                except Exception:
                    instrument['change'] = instrument.get('change', 0)
            else:
                instrument['change'] = instrument.get('change', 0)

            # volume (cumulative)
            raw_vol = tick.get('volume_traded') or tick.get('volume') or tick.get('total_traded_quantity') or tick.get('total_volume') or tick.get('qty') or None
            if raw_vol is not None:
                try:
                    instrument['volume'] = int(raw_vol)
                except (TypeError, ValueError):
                    try:
                        instrument['volume'] = int(float(raw_vol))
                    except Exception:
                        instrument['volume'] = int(instrument.get('volume', 0) or 0)
            else:
                instrument['volume'] = int(instrument.get('volume', 0) or 0)

        # Rate-limit publish calls
        now = time.time()
        if now - self.last_publish_time > 0.1:
            self.publish_to_redis()
            self.last_publish_time = now

    def publish_to_redis(self):
        """
        Publish live data and derived lists to Redis.
        Converts any datetimes to ISO strings and sanitizes data for JSON.
        """
        try:
            pipe = self.redis_client.pipeline()
            live_ohlc_for_engine = {}
            published = 0
            skipped = 0

            # Build a consistent value dict for each symbol (include 'symbol' field)
            for token, data in self.instrument_map.items():
                try:
                    if data.get('ltp', 0) <= 0 or data.get('open', 0) <= 0 or not data.get('timestamp'):
                        skipped += 1
                        continue

                    iso_ts = _normalize_timestamp_to_iso(data.get('timestamp'))
                    payload = {
                        'symbol': data.get('symbol'),
                        'ltp': data.get('ltp', 0),
                        'open': data.get('open', 0),
                        'high': data.get('high', 0),
                        'low': data.get('low', 0),
                        'close': data.get('close', 0),
                        'change': data.get('change', 0),
                        'sector': settings.STOCK_INDEX_MAPPING.get(data.get('symbol'), 'N/A'),
                        'volume': int(data.get('volume', 0)),
                        'timestamp': iso_ts,
                    }
                    live_ohlc_for_engine[data.get('symbol')] = payload
                    published += 1
                except Exception:
                    logger.debug("WEBSOCKET: Skipping one instrument during publish due to exception.", exc_info=True)
                    skipped += 1
                    continue

            if live_ohlc_for_engine:
                pipe.set('live_ohlc_data', json.dumps(_sanitize_for_json(live_ohlc_for_engine)))
            else:
                logger.debug(f"WEBSOCKET: Nothing to publish (published={published}, skipped={skipped})")

            # Build UI lists from live_ohlc_for_engine values
            values = list(live_ohlc_for_engine.values())

            cash_stocks = [v for v in values if v.get('symbol') in settings.STOCK_INDEX_MAPPING]
            fno_stocks = [v for v in values if v.get('symbol') in getattr(settings, 'SIMULATION_FNO_STOCKS', [])]
            indices = [v for v in values if v.get('symbol') in getattr(settings, 'INDEX_SYMBOLS', [])]

            cash_stocks.sort(key=lambda x: x.get('change', 0), reverse=True)
            fno_stocks.sort(key=lambda x: x.get('change', 0), reverse=True)
            indices.sort(key=lambda x: x.get('change', 0), reverse=True)

            pipe.set('top_gainers', json.dumps(_sanitize_for_json(cash_stocks[:20])))
            pipe.set('top_losers', json.dumps(_sanitize_for_json(cash_stocks[-20:][::-1])))
            pipe.set('top_sectors', json.dumps(_sanitize_for_json(indices[:10])))
            pipe.set('bottom_sectors', json.dumps(_sanitize_for_json(indices[-10:][::-1])))

            pipe.set('fno_gainers', json.dumps(_sanitize_for_json(fno_stocks[:10])))
            pipe.set('fno_losers', json.dumps(_sanitize_for_json(fno_stocks[-10:][::-1])))

            retest_symbols = [v.get('symbol') for v in fno_stocks]
            pipe.set('retest_symbols', json.dumps(_sanitize_for_json(retest_symbols)))

            # publish simplified tick list for engines
            ticks_for_engine = [
                {'instrument_token': token, 'last_price': data.get('ltp', 0), 'volume': int(data.get('volume', 0))}
                for token, data in self.instrument_map.items() if data.get('ltp', 0) > 0
            ]
            if ticks_for_engine:
                pipe.publish('ticks_channel', json.dumps(_sanitize_for_json(ticks_for_engine)))

            pipe.execute()
            logger.debug(f"WEBSOCKET: Published live data for {published} symbols (skipped {skipped}).")
        except Exception:
            logger.exception("WEBSOCKET: Error publishing to Redis")

    def on_connect(self, ws, response):
        logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
        try:
            self.redis_client.set('websocket_status', 'connected')
        except Exception:
            logger.exception("WEBSOCKET: Could not set websocket_status in Redis on connect.")

        try:
            stock_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.STOCK_INDEX_MAPPING]
            index_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in getattr(settings, 'INDEX_SYMBOLS', [])]
            fno_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in getattr(settings, 'SIMULATION_FNO_STOCKS', [])]
        except Exception:
            stock_tokens = index_tokens = fno_tokens = []

        tokens_to_subscribe = list(set(stock_tokens + index_tokens + fno_tokens))
        self.subscribed_tokens = set(tokens_to_subscribe)

        if tokens_to_subscribe:
            try:
                ws.subscribe(tokens_to_subscribe)
                ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
                logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} tokens.")
            except Exception:
                logger.exception("WEBSOCKET: Failed to subscribe to tokens during on_connect.")

    def on_close(self, ws, code, reason):
        logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
        try:
            self.redis_client.set('websocket_status', 'disconnected')
        except Exception:
            logger.exception("WEBSOCKET: Could not set websocket_status in Redis on close.")

    def on_error(self, ws, code, reason):
        logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

    def on_reconnect(self, ws, attempts):
        logger.info(f"WEBSOCKET: Reconnect attempt #{attempts}")

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10))
    def start_connection(self):
        logger.info("WEBSOCKET: Starting Kite Ticker connection...")
        self.kws.connect(threaded=True)

    def stop_connection(self):
        logger.info("WEBSOCKET: Stopping Kite Ticker connection...")
        try:
            self.kws.close(1000, "Manual stop")
        except Exception:
            logger.exception("WEBSOCKET: Error while closing kws")

    def run(self):
        """
        Lifecycle manager: loads cache, waits for market connect time, auto-reconnects and disconnects at day end.
        """
        if not self._load_instruments_from_cache():
            logger.warning("WEBSOCKET: Instrument map not found. Attempting to build it now...")
            try:
                cache_instruments_for_day()
                if not self._load_instruments_from_cache():
                    logger.critical("WEBSOCKET: CRITICAL FAILURE. Could not build or load instrument cache.")
                    return
            except Exception:
                logger.exception("WEBSOCKET: CRITICAL FAILURE during cache rebuild.")
                return

        while True:
            connect_time = datetime_time(9, 10)
            disconnect_time = datetime_time(15, 35)

            now_dt_ist = datetime.now(IST)
            today_ist = now_dt_ist.date()

            # Skip weekends
            if today_ist.weekday() >= 5:
                time.sleep(3600)
                continue

            target_connect_dt_ist = IST.localize(datetime.combine(today_ist, connect_time))

            if now_dt_ist < target_connect_dt_ist:
                sleep_seconds = (target_connect_dt_ist - now_dt_ist).total_seconds()
                if sleep_seconds > 0:
                    time.sleep(sleep_seconds)

            if datetime.now(IST).time() < disconnect_time:
                try:
                    is_conn = getattr(self.kws, "is_connected", lambda: False)()
                except Exception:
                    is_conn = False

                if not is_conn:
                    try:
                        self.start_connection()
                    except Exception:
                        logger.exception("WEBSOCKET: Initial connection attempt failed.")

                while datetime.now(IST).time() < disconnect_time:
                    try:
                        is_conn = getattr(self.kws, "is_connected", lambda: False)()
                    except Exception:
                        is_conn = False

                    if not is_conn:
                        logger.warning("WEBSOCKET: Disconnected during trading hours! Attempting to reconnect...")
                        try:
                            self.start_connection()
                        except Exception:
                            logger.exception("WEBSOCKET: Reconnection attempt failed.")
                    time.sleep(30)

            # After market close, ensure socket stopped
            try:
                is_conn = getattr(self.kws, "is_connected", lambda: False)()
                if is_conn:
                    self.stop_connection()
            except Exception:
                pass

            # Sleep until ~1 minute before next connect time
            tomorrow_ist = today_ist + timedelta(days=1)
            next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
            wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
            sleep_until = (wake_up_dt - datetime.now(IST)).total_seconds()
            if sleep_until > 0:
                time.sleep(sleep_until)


def start_websocket_thread(master_account):
    """Start LiveTickerManager in a daemon thread."""
    if not redis_client:
        logger.error("WEBSOCKET: Cannot start, Redis client not available.")
        return
    ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
    thread = threading.Thread(target=ticker_manager.run, daemon=True)
    thread.start()
    logger.info("WEBSOCKET: LiveTickerManager thread started.")
