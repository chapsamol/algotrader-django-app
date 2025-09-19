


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

import json
import logging
import threading
import time
from datetime import time as datetime_time, datetime, timedelta

import pytz  # pip install pytz
from kiteconnect import KiteTicker, KiteConnect
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from django.conf import settings
from trading.models import Account
from trading.utils import get_kite, get_redis_connection, is_market_open

# --- Logger Setup ---
logger = logging.getLogger(__name__)

# --- Timezone Definition ---
IST = pytz.timezone('Asia/Kolkata')

# --- Global Redis Client ---
redis_client = get_redis_connection()

@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10), retry=retry_if_exception_type(Exception))
def _fetch_historical_data_for_day(kite, instruments):
    """
    Fetches historical day-level data to get previous day OHLC values.
    This is crucial for breakout strategies like the retest engine.
    The retry decorator handles transient network failures gracefully.
    """
    logger.info("HISTORICAL_DATA: Attempting to fetch previous day's OHLC data.")
    all_symbols = [f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in instruments]
    
    # Determine the previous trading day, handling weekends
    today = datetime.now(IST).date()
    to_date = today - timedelta(days=1)
    while to_date.weekday() >= 5: # Saturday or Sunday
        to_date -= timedelta(days=1)
    
    # We only need one day's worth of data for the 'previous day'
    from_date = to_date

    historical_data = {}
    # Use a small batch size to respect API rate limits
    batch_size = 50
    for i in range(0, len(all_symbols), batch_size):
        batch_symbols = all_symbols[i:i+batch_size]
        try:
            for symbol in batch_symbols:
                # Find the instrument token from the symbol map
                instrument_token = kite.instrument_token(symbol.split(':')[0], symbol.split(':')[1])
                if not instrument_token:
                    continue
                
                # Fetch only 'day' interval data
                data = kite.historical(
                    instrument_token=instrument_token,
                    from_date=from_date, to_date=to_date, interval='day'
                )
                if data:
                    historical_data[symbol.split(':')[1]] = data[-1] # Get the last day's data
            time.sleep(1) # Respect API rate limits
        except Exception as e:
            logger.error(f"HISTORICAL_DATA: Failed to fetch batch of historical data: {e}")
            raise # Re-raise to trigger the retry mechanism

    logger.info(f"HISTORICAL_DATA: Successfully fetched data for {len(historical_data)} symbols.")
    return historical_data


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10), retry=retry_if_exception_type(Exception))
def cache_instruments_for_day():
    """
    Fetches all tradable instruments, seeds initial data, and caches everything in Redis.
    This is the primary self-healing startup function.
    """
    logger.info("WEBSOCKET_CACHE: Starting daily unified instrument caching process...")
    
    master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
    if not master_account or not master_account.access_token:
        logger.critical("WEBSOCKET_CACHE: No master account found or token is missing. Cannot proceed.")
        raise Exception("Master account not connected.")

    kite = get_kite(master_account)

    # 1. Fetch all instruments from Kite
    logger.info("WEBSOCKET_CACHE: Fetching all NSE and NFO instruments...")
    nse_instruments = kite.instruments("NSE")
    nfo_instruments = kite.instruments("NFO")
    all_instruments = nse_instruments + nfo_instruments
    logger.info(f"WEBSOCKET_CACHE: Fetched {len(all_instruments)} total instruments.")
    
    # 2. Prepare a list of all relevant symbols for initial data fetch
    symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + list(settings.INDEX_SYMBOLS) + list(settings.SIMULATION_FNO_STOCKS)
    unique_symbols = list(set(symbols_to_fetch))
    full_instrument_symbols = [f"NSE:{s}" for s in unique_symbols]

    # 3. Fetch initial quote data and historical data
    logger.info(f"WEBSOCKET_CACHE: Pre-fetching initial quotes for {len(unique_symbols)} symbols.")
    initial_quotes = {}
    if full_instrument_symbols:
        initial_quotes = kite.quote(full_instrument_symbols) or {}

    logger.info("WEBSOCKET_CACHE: Fetching previous day historical data for retest breakout.")
    previous_day_ohlc = _fetch_historical_data_for_day(kite, all_instruments)

    instrument_map = {}
    circuit_limits = {}
    previous_day_data = {}
    
    # 4. Build the instrument map and other caches
    for inst in all_instruments:
        token_str = str(inst['instrument_token'])
        symbol = inst['tradingsymbol']
        exchange = inst['exchange']
        full_symbol = f"{exchange}:{symbol}"

        # Seed with initial quotes if available
        quote = initial_quotes.get(full_symbol, {})
        ohlc = quote.get('ohlc', {})
        ltp = quote.get('last_price', 0)
        prev_close = ohlc.get('close', 0)
        seeded_volume = ohlc.get('volume', 0)
        timestamp = quote.get('timestamp') or quote.get('last_trade_time')

        instrument_data = {
            'symbol': symbol,
            'exchange': exchange,
            'lot_size': inst.get('lot_size', 1),
            'tick_size': inst.get('tick_size', 0.05),
            'open': ohlc.get('open', 0),    # Day open
            'high': ohlc.get('high', 0),    # Day high
            'low': ohlc.get('low', 0),     # Day low
            'close': prev_close,
            'ltp': ltp,
            'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0,
            'volume': int(seeded_volume),
            'timestamp': timestamp,
        }

        # Store previous day's OHLC for retest engine
        hist_data = previous_day_ohlc.get(symbol, {})
        if hist_data:
            previous_day_data[symbol] = {
                'high': hist_data.get('high'),
                'low': hist_data.get('low'),
                'close': hist_data.get('close'),
            }

        if inst.get('instrument_type') == 'EQ':
            circuit_limits[symbol] = {
                'upper': inst.get('upper_circuit_limit', float('inf')),
                'lower': inst.get('lower_circuit_limit', 0)
            }
        instrument_map[token_str] = instrument_data
    
    pipe = redis_client.pipeline()
    # Use default=str to properly serialize datetime objects to ISO format
    pipe.set('instrument_map', json.dumps(instrument_map, default=str))
    pipe.set('circuit_limits', json.dumps(circuit_limits))
    pipe.set('previous_day_ohlc', json.dumps(previous_day_data))
    pipe.execute()

    logger.info(f"WEBSOCKET_CACHE: Successfully cached {len(instrument_map)} total instruments.")


class LiveTickerManager:
    """
    WebSocket manager using KiteTicker. Publishes consolidated live data to Redis.
    This is where we create the dedicated lists for each engine and dashboard.
    """
    def __init__(self, api_key, access_token):
        self.kws = KiteTicker(api_key, access_token)
        self.redis_client = get_redis_connection()
        self.instrument_map = {}
        self.subscribed_tokens = set()
        self.last_publish_time = 0

        self.kws.on_ticks = self.on_ticks
        self.kws.on_connect = self.on_connect
        self.kws.on_close = self.on_close
        self.kws.on_error = self.on_error
        self.kws.on_order_update = self.on_order_update

    def _load_instruments_from_cache(self):
        """Load instrument_map from Redis (JSON -> dict)."""
        try:
            instrument_map_json = self.redis_client.get('instrument_map')
            if instrument_map_json:
                if isinstance(instrument_map_json, bytes):
                    instrument_map_json = instrument_map_json.decode('utf-8')
                self.instrument_map = json.loads(instrument_map_json)
                for token, data in self.instrument_map.items():
                    if data.get('timestamp'):
                        data['timestamp'] = datetime.fromisoformat(data['timestamp'])
                logger.info(f"WEBSOCKET: Successfully loaded {len(self.instrument_map)} instruments from Redis cache.")
                return True
            else:
                logger.error("WEBSOCKET: 'instrument_map' not found in Redis cache.")
                return False
        except Exception as e:
            logger.error(f"WEBSOCKET: Failed to load instruments from Redis cache: {e}", exc_info=True)
            return False

    def on_order_update(self, ws, order):
        """
        Publishes order updates to a user-specific Redis channel.
        """
        try:
            user_id = order.get('user_id')
            if not user_id:
                return

            account = Account.objects.filter(user__username=user_id).first()
            if not account:
                return

            channel = f"order_updates:{account.id}"
            message = json.dumps({
                'order_id': order.get('order_id'),
                'status': order.get('status'),
                'status_message': order.get('status_message')
            })
            self.redis_client.publish(channel, message)
        except Exception as e:
            logger.error(f"WEBSOCKET_ORDER_UPDATE: Error processing order update: {e}", exc_info=True)

    def on_ticks(self, ws, ticks):
        for tick in ticks:
            token = tick.get('instrument_token') or tick.get('token') or tick.get('instrumentToken')
            if token is None:
                continue
            token_str = str(token)

            if token_str not in self.instrument_map:
                continue

            instrument = self.instrument_map[token_str]

            # --- Extract data points ---
            ltp = tick.get('last_price') or instrument.get('ltp', 0)
            ohlc_tick = tick.get('ohlc') or {}
            
            timestamp = tick.get('timestamp')
            
            # Update day's OHLC
            instrument['open'] = ohlc_tick.get('open', instrument.get('open', 0))
            instrument['high'] = ohlc_tick.get('high', instrument.get('high', 0))
            instrument['low'] = ohlc_tick.get('low', instrument.get('low', 0))
            instrument['close'] = ohlc_tick.get('close', instrument.get('close', 0))

            # Store the current LTP
            instrument['ltp'] = float(ltp)
            
            if timestamp:
                instrument['timestamp'] = timestamp

            prev_close = instrument.get('close', 0)
            if prev_close:
                instrument['change'] = ((instrument['ltp'] - prev_close) / prev_close) * 100
            else:
                instrument['change'] = instrument.get('change', 0)

            # Update volume
            raw_vol = tick.get('volume_traded') or tick.get('volume') or tick.get('total_traded_quantity') or tick.get('total_volume') or tick.get('qty')
            if raw_vol is not None:
                try:
                    instrument['volume'] = int(raw_vol)
                except (TypeError, ValueError):
                    instrument['volume'] = int(instrument.get('volume', 0) or 0)
            else:
                instrument['volume'] = int(instrument.get('volume', 0) or 0)

        now = time.time()
        if now - self.last_publish_time > 0.1:
            self.publish_to_redis()
            self.last_publish_time = now

    def publish_to_redis(self):
        """
        Publish consolidated live data to Redis, including both intraday and day OHLC.
        This is where we create the dedicated lists for each engine and dashboard.
        """
        try:
            pipe = self.redis_client.pipeline()
            live_ohlc_for_engine = {}
            
            # Consolidated list of all relevant symbols for all users.
            all_live_data = [
                data for data in self.instrument_map.values()
                if data.get('ltp', 0) > 0 and data.get('open', 0) > 0 and data.get('timestamp') is not None
            ]

            # Populate live_ohlc_for_engine with all data
            for data in all_live_data:
                live_ohlc_for_engine[data['symbol']] = {
                    'ltp': data.get('ltp', 0),
                    'open': data.get('open', 0),
                    'high': data.get('high', 0),
                    'low': data.get('low', 0),
                    'close': data.get('close', 0),
                    'change': data.get('change', 0),
                    'sector': settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A'),
                    'volume': int(data.get('volume', 0)),
                    'timestamp': data.get('timestamp').isoformat() if data.get('timestamp') else None,
                }

            if live_ohlc_for_engine:
                pipe.set('live_ohlc_data', json.dumps(live_ohlc_for_engine))
            
            # Filter and sort stocks for the main dashboard (Cash)
            cash_stocks = [d for d in all_live_data if d['symbol'] in settings.STOCK_INDEX_MAPPING]
            cash_stocks.sort(key=lambda x: x['change'], reverse=True)
            
            # Filter and sort stocks for the dedicated F&O Dashboard
            fno_stocks = [d for d in all_live_data if d['symbol'] in settings.SIMULATION_FNO_STOCKS]
            fno_stocks.sort(key=lambda x: x['change'], reverse=True)
            
            indices = [d for d in all_live_data if d['symbol'] in settings.INDEX_SYMBOLS]
            indices.sort(key=lambda x: x['change'], reverse=True)

            # Store the lists in Redis using dedicated keys
            pipe.set('top_gainers', json.dumps(cash_stocks[:20]))
            pipe.set('top_losers', json.dumps(cash_stocks[-20:][::-1]))
            pipe.set('top_sectors', json.dumps(indices[:10]))
            pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
            # Store the new F&O lists
            pipe.set('fno_gainers', json.dumps(fno_stocks[:10]))
            pipe.set('fno_losers', json.dumps(fno_stocks[-10:][::-1]))
            
            # Create a dedicated list of retest symbols for the retest engine to pull from
            retest_symbols = [d['symbol'] for d in all_live_data if d['symbol'] in settings.SIMULATION_FNO_STOCKS]
            pipe.set('retest_symbols', json.dumps(retest_symbols))

            pipe.execute()
        except Exception as e:
            logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

    def on_connect(self, ws, response):
        """Callback for successful connection. Subscribes in FULL mode."""
        logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
        self.redis_client.set('websocket_status', 'connected')

        # Subscribe to all relevant tokens
        stock_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.STOCK_INDEX_MAPPING]
        index_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.INDEX_SYMBOLS]
        fno_tokens = [int(token) for token, data in self.instrument_map.items() if data.get('symbol') in settings.SIMULATION_FNO_STOCKS]

        tokens_to_subscribe = list(set(stock_tokens + index_tokens + fno_tokens))
        self.subscribed_tokens = set(tokens_to_subscribe)

        if tokens_to_subscribe:
            ws.subscribe(tokens_to_subscribe)
            ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
            logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

    def on_close(self, ws, code, reason):
        logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
        self.redis_client.set('websocket_status', 'disconnected')

    def on_error(self, ws, code, reason):
        logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

    def on_reconnect(self, ws, attempts):
        logger.info(f"WEBSOCKET: Reconnecting attempt #{attempts}...")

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
        Lifecycle manager: loads cache, waits for market connect time,
        auto-reconnects, and disconnects at day end.
        """
        if not self._load_instruments_from_cache():
            logger.warning("WEBSOCKET: Instrument map not found. Attempting to build it now...")
            try:
                cache_instruments_for_day()
                if not self._load_instruments_from_cache():
                    logger.critical("WEBSOCKET: CRITICAL FAILURE. Could not build or load instrument cache.")
                    return
            except Exception as e:
                logger.critical(f"WEBSOCKET: CRITICAL FAILURE. Exception during cache rebuild: {e}.")
                return

        while True:
            connect_time = datetime_time(9, 10)
            disconnect_time = datetime_time(15, 35)

            now_dt_ist = datetime.now(IST)
            today_ist = now_dt_ist.date()

            if today_ist.weekday() >= 5: # Skip weekends
                time.sleep(3600)
                continue

            target_connect_dt_ist = IST.localize(datetime.combine(today_ist, connect_time))

            if now_dt_ist < target_connect_dt_ist:
                sleep_seconds = (target_connect_dt_ist - now_dt_ist).total_seconds()
                if sleep_seconds > 0:
                    time.sleep(sleep_seconds)

            if datetime.now(IST).time() < disconnect_time:
                if not self.kws.is_connected():
                    try:
                        self.start_connection()
                    except Exception as e:
                        logger.error(f"WEBSOCKET: Initial connection attempt failed: {e}", exc_info=True)

                while datetime.now(IST).time() < disconnect_time:
                    if not self.kws.is_connected():
                        logger.warning("WEBSOCKET: Disconnected during trading hours! Attempting to reconnect...")
                        try:
                            self.start_connection()
                        except Exception as e:
                            logger.error(f"WEBSOCKET: Reconnection attempt failed: {e}", exc_info=True)
                    time.sleep(30) # Health check interval

            if self.kws.is_connected():
                self.stop_connection()

            # Sleep until ~1 minute before next connect time
            tomorrow_ist = today_ist + timedelta(days=1)
            next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
            wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
            sleep_until_tomorrow_seconds = (wake_up_dt - datetime.now(IST)).total_seconds()

            if sleep_until_tomorrow_seconds > 0:
                time.sleep(sleep_until_tomorrow_seconds)


def start_websocket_thread(master_account):
    """Start LiveTickerManager in a daemon thread."""
    if not redis_client:
        logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
        return

    ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
    thread = threading.Thread(target=ticker_manager.run, daemon=True)
    thread.start()
    logger.info("WEBSOCKET: LiveTickerManager thread has been started.")
