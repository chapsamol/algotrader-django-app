
# import json
# import logging
# import threading
# import time
# from datetime import time as datetime_time, datetime, timedelta

# import pytz  # Make sure to install pytz: pip install pytz
# import redis
# from kiteconnect import KiteTicker
# from tenacity import retry, stop_after_attempt, wait_exponential

# from django.conf import settings
# from trading.models import Account
# from trading.utils import get_kite, get_redis_connection, is_market_open


# # --- Logger Setup ---
# logger = logging.getLogger(__name__)

# # --- Timezone Definition ---
# # Use Indian Standard Time for all time-based operations
# IST = pytz.timezone('Asia/Kolkata')

# # --- Global Redis Client ---
# # Ensures that a single Redis connection pool is used across the module.
# redis_client = get_redis_connection()


# # --- OPTIMIZATION: Pre-Market Caching Function ---
# # This function should be run as a separate, scheduled task (e.g., a cron job or a daily management command)
# # at around 9:00 AM IST every trading day.
# def cache_instruments_for_day():
#     """
#     Fetches ALL tradable instruments (NSE and NFO), gets pre-market data,
#     and creates a unified instrument map in Redis for the WebSocket to use.
#     The OHLC values will be updated in real-time by the first tick of the day.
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
        
#         symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + settings.INDEX_SYMBOLS
#         full_instrument_symbols = [f"NSE:{s}" for s in symbols_to_fetch]

#         logger.info(f"WEBSOCKET_CACHE: Pre-fetching initial quote data for {len(full_instrument_symbols)} main symbols...")
#         initial_quotes = kite.quote(full_instrument_symbols)
        
#         instrument_map = {}
#         circuit_limits = {}

#         for inst in all_instruments:
#             token_str = str(inst['instrument_token'])
#             symbol = inst['tradingsymbol']
#             exchange = inst['exchange']
#             full_symbol = f"{exchange}:{symbol}"
            
#             instrument_data = {
#                 'symbol': symbol, 'exchange': exchange,
#                 'lot_size': inst.get('lot_size', 1), 'tick_size': inst.get('tick_size', 0.05),
#                 'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0,
#                 # --- FIX: The 'first_tick_received' flag has been removed. ---
#                 # We will now use the OHLC data from every tick directly.
#             }

#             if inst['instrument_type'] == 'EQ':
#                 circuit_limits[symbol] = {
#                     'upper': inst.get('upper_circuit_limit', float('inf')),
#                     'lower': inst.get('lower_circuit_limit', 0)
#                 }

#             if full_symbol in initial_quotes:
#                 quote = initial_quotes[full_symbol]
#                 ohlc = quote.get('ohlc', {})
#                 ltp = quote.get('last_price', 0)
#                 # This `close` is YESTERDAY'S close, which is correct for change calculation.
#                 prev_close = ohlc.get('close', 0)
                
#                 instrument_data.update({
#                     'close': prev_close,
#                     'ltp': ltp, # Pre-market price, will be updated instantly by the first tick.
#                     'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0
#                 })
            
#             instrument_map[token_str] = instrument_data

#         pipe = redis_client.pipeline()
#         pipe.set('instrument_map', json.dumps(instrument_map))
#         pipe.set('circuit_limits', json.dumps(circuit_limits))
#         pipe.execute()

#         logger.info(f"WEBSOCKET_CACHE: Successfully cached {len(instrument_map)} total instruments.")
        
#     except Exception as e:
#         logger.error(f"WEBSOCKET_CACHE: Failed to cache instruments: {e}", exc_info=True)


# class LiveTickerManager:
#     """
#     Manages the Kite Ticker WebSocket connection. It loads its initial state
#     from the pre-populated Redis cache and then updates OHLC values in real-time
#     based on the first tick of the day for each instrument.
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

#     def _load_instruments_from_cache(self):
#         """Loads the instrument map from Redis. This is extremely fast."""
#         try:
#             instrument_map_json = self.redis_client.get('instrument_map')
#             if instrument_map_json:
#                 self.instrument_map = json.loads(instrument_map_json)
#                 logger.info(f"WEBSOCKET: Successfully loaded {len(self.instrument_map)} instruments from Redis cache.")
#                 return True
#             else:
#                 logger.error("WEBSOCKET: 'instrument_map' not found in Redis cache. Please run the caching task first.")
#                 return False
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Failed to load instruments from Redis cache: {e}", exc_info=True)
#             return False

#     def on_ticks(self, ws, ticks):
#         """
#         Primary tick handler. It now uses the complete OHLC data from each 'full mode'
#         tick to ensure data is always accurate, even if the script starts mid-day.
#         """
#         for tick in ticks:
#             token_str = str(tick['instrument_token'])
#             if token_str in self.instrument_map:
#                 instrument = self.instrument_map[token_str]
                
#                 # Always update the Last Traded Price
#                 ltp = tick['last_price']
#                 instrument['ltp'] = ltp
                
#                 # --- NEW LOGIC: Use the authoritative OHLC data from the WebSocket tick ---
#                 # This ensures that even if the script starts mid-day, it immediately gets
#                 # the correct, accumulated OHLC values for the entire day from the broker.
#                 if 'ohlc' in tick:
#                     ohlc_data = tick['ohlc']
#                     instrument['open'] = ohlc_data['open']
#                     instrument['high'] = ohlc_data['high']
#                     instrument['low'] = ohlc_data['low']
#                     # The 'close' from the tick is the official previous day's close.
#                     instrument['close'] = ohlc_data['close']
                
#                 # Recalculate change based on the authoritative previous day's close
#                 if instrument['close'] > 0:
#                     instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
#         # Throttle Redis publishing
#         now = time.time()
#         if now - self.last_publish_time > 0.2:
#             self.publish_to_redis()
#             self.last_publish_time = now

#     def publish_to_redis(self):
#         """Publishes consolidated live data to Redis using a pipeline."""
#         try:
#             pipe = self.redis_client.pipeline()
            
#             live_ohlc_for_engine = {
#                 data['symbol']: {
#                     'ltp': data['ltp'], 'open': data['open'], 'high': data['high'],
#                     'low': data['low'], 'close': data['close'], 'change': data['change'],
#                     'sector': settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
#                 }
#                 for data in self.instrument_map.values() if data['ltp'] > 0 and data['open'] > 0
#             }
            
#             if live_ohlc_for_engine:
#                 pipe.set('live_ohlc_data', json.dumps(live_ohlc_for_engine))

#             ticks_for_engine = [
#                 {'instrument_token': token, 'last_price': data['ltp']}
#                 for token, data in self.instrument_map.items() if data['ltp'] > 0
#             ]
#             pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
#             # --- Data for UI Dashboard ---
#             stocks_to_publish = [
#                 {
#                     'symbol': inst['symbol'], 'ltp': inst['ltp'], 'change': inst['change'],
#                     'day_open': inst['open'], 'day_high': inst['high'], 'day_low': inst['low'],
#                     'sector': settings.STOCK_INDEX_MAPPING.get(inst['symbol'], 'N/A')
#                 }
#                 for inst in self.instrument_map.values()
#                 if inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst['ltp'] > 0
#             ]
            
#             indices = [inst for inst in self.instrument_map.values() if inst['symbol'] in settings.INDEX_SYMBOLS and inst['ltp'] > 0]

#             stocks_to_publish.sort(key=lambda x: x['change'], reverse=True)
#             indices.sort(key=lambda x: x['change'], reverse=True)

#             pipe.set('top_gainers', json.dumps(stocks_to_publish[:10]))
#             pipe.set('top_losers', json.dumps(stocks_to_publish[-10:][::-1]))
#             pipe.set('top_sectors', json.dumps(indices[:10]))
#             pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
#             pipe.execute()
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

#     def on_connect(self, ws, response):
#         """Callback for a successful connection. Subscribes to all relevant tokens."""
#         logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
#         self.redis_client.set('websocket_status', 'connected')
        
#         stock_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.STOCK_INDEX_MAPPING]
#         index_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.INDEX_SYMBOLS]
        
#         tokens_to_subscribe = list(set(stock_tokens + index_tokens))
#         self.subscribed_tokens = set(tokens_to_subscribe)
        
#         ws.subscribe(tokens_to_subscribe)
#         ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
#         logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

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
#         self.kws.close(1000, "Manual stop")

#     def run(self):
#         """
#         Manages the WebSocket connection lifecycle with precise, IST-aware scheduling.
#         """
#         if not self._load_instruments_from_cache():
#             return

#         while True:
#             connect_time = datetime_time(9, 10)
#             disconnect_time = datetime_time(15, 35)
            
#             now_dt_ist = datetime.now(IST)
#             today_ist = now_dt_ist.date()
            
#             if today_ist.weekday() >= 5: # Skip weekends
#                 logger.info("WEBSOCKET: Weekend detected in IST. Sleeping for 1 hour.")
#                 time.sleep(3600)
#                 continue

#             target_connect_dt_ist = IST.localize(datetime.combine(today_ist, connect_time))

#             if now_dt_ist < target_connect_dt_ist:
#                 sleep_seconds = (target_connect_dt_ist - now_dt_ist).total_seconds()
#                 if sleep_seconds > 0:
#                     logger.info(f"WEBSOCKET: Sleeping for {sleep_seconds:.1f}s until scheduled IST connect at {connect_time}")
#                     time.sleep(sleep_seconds)
            
#             if datetime.now(IST).time() < disconnect_time:
#                 logger.info("WEBSOCKET: Connection window is active in IST.")
#                 if not self.kws.is_connected():
#                     logger.info("Attempting to connect...")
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
#                     time.sleep(30) # Health check
            
#             logger.info("WEBSOCKET: Indian market has closed. Disconnecting if connected.")
#             if self.kws.is_connected():
#                 self.stop_connection()
            
#             tomorrow_ist = today_ist + timedelta(days=1)
#             next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
#             wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
#             sleep_until_tomorrow_seconds = (wake_up_dt - datetime.now(IST)).total_seconds()
            
#             if sleep_until_tomorrow_seconds > 0:
#                 logger.info(f"WEBSOCKET: Sleeping for {sleep_until_tomorrow_seconds / 3600:.1f} hours until the next session.")
#                 time.sleep(sleep_until_tomorrow_seconds)


# def start_websocket_thread(master_account):
#     """Main entry point to start the WebSocket manager thread."""
#     if not redis_client:
#         logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
#         return

#     ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
    
#     thread = threading.Thread(target=ticker_manager.run, daemon=True)
#     thread.start()
    
#     logger.info("WEBSOCKET: LiveTickerManager thread has been started.")

# model 2
# import json
# import logging
# import threading
# import time
# from datetime import time as datetime_time, datetime, timedelta

# import pytz  # Make sure to install pytz: pip install pytz
# import redis
# from kiteconnect import KiteTicker
# from tenacity import retry, stop_after_attempt, wait_exponential

# from django.conf import settings
# from trading.models import Account
# from trading.utils import get_kite, get_redis_connection, is_market_open


# # --- Logger Setup ---
# logger = logging.getLogger(__name__)

# # --- Timezone Definition ---
# # Use Indian Standard Time for all time-based operations
# IST = pytz.timezone('Asia/Kolkata')

# # --- Global Redis Client ---
# # Ensures that a single Redis connection pool is used across the module.
# redis_client = get_redis_connection()


# # --- OPTIMIZATION: Pre-Market Caching Function ---
# # This function should be run as a separate, scheduled task (e.g., a cron job or a daily management command)
# # at around 9:00 AM IST every trading day.
# def cache_instruments_for_day():
#     """
#     Fetches ALL tradable instruments (NSE and NFO), gets pre-market data,
#     and creates a unified instrument map in Redis for the WebSocket to use.
#     The OHLC values will be updated in real-time by the first tick of the day.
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
        
#         symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + settings.INDEX_SYMBOLS
#         full_instrument_symbols = [f"NSE:{s}" for s in symbols_to_fetch]

#         logger.info(f"WEBSOCKET_CACHE: Pre-fetching initial quote data for {len(full_instrument_symbols)} main symbols...")
#         initial_quotes = kite.quote(full_instrument_symbols)
        
#         instrument_map = {}
#         circuit_limits = {}

#         for inst in all_instruments:
#             token_str = str(inst['instrument_token'])
#             symbol = inst['tradingsymbol']
#             exchange = inst['exchange']
#             full_symbol = f"{exchange}:{symbol}"
            
#             instrument_data = {
#                 'symbol': symbol, 'exchange': exchange,
#                 'lot_size': inst.get('lot_size', 1), 'tick_size': inst.get('tick_size', 0.05),
#                 'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0,
#             }

#             if inst['instrument_type'] == 'EQ':
#                 circuit_limits[symbol] = {
#                     'upper': inst.get('upper_circuit_limit', float('inf')),
#                     'lower': inst.get('lower_circuit_limit', 0)
#                 }

#             if full_symbol in initial_quotes:
#                 quote = initial_quotes[full_symbol]
#                 ohlc = quote.get('ohlc', {})
#                 ltp = quote.get('last_price', 0)
#                 prev_close = ohlc.get('close', 0)
                
#                 instrument_data.update({
#                     'close': prev_close,
#                     'ltp': ltp,
#                     'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0
#                 })
            
#             instrument_map[token_str] = instrument_data

#         pipe = redis_client.pipeline()
#         pipe.set('instrument_map', json.dumps(instrument_map))
#         pipe.set('circuit_limits', json.dumps(circuit_limits))
#         pipe.execute()

#         logger.info(f"WEBSOCKET_CACHE: Successfully cached {len(instrument_map)} total instruments.")
        
#     except Exception as e:
#         logger.error(f"WEBSOCKET_CACHE: Failed to cache instruments: {e}", exc_info=True)
#         # Re-raise the exception to notify the caller (like the self-healing logic)
#         raise e


# class LiveTickerManager:
#     """
#     Manages the Kite Ticker WebSocket connection. It loads its initial state
#     from the pre-populated Redis cache and then updates OHLC values in real-time
#     based on the first tick of the day for each instrument.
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

#     def _load_instruments_from_cache(self):
#         """Loads the instrument map from Redis. This is extremely fast."""
#         try:
#             instrument_map_json = self.redis_client.get('instrument_map')
#             if instrument_map_json:
#                 self.instrument_map = json.loads(instrument_map_json)
#                 logger.info(f"WEBSOCKET: Successfully loaded {len(self.instrument_map)} instruments from Redis cache.")
#                 return True
#             else:
#                 logger.error("WEBSOCKET: 'instrument_map' not found in Redis cache. Please run the caching task first.")
#                 return False
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Failed to load instruments from Redis cache: {e}", exc_info=True)
#             return False

#     def on_ticks(self, ws, ticks):
#         """
#         Primary tick handler. It now uses the complete OHLC data from each 'full mode'
#         tick to ensure data is always accurate, even if the script starts mid-day.
#         """
#         for tick in ticks:
#             token_str = str(tick['instrument_token'])
#             if token_str in self.instrument_map:
#                 instrument = self.instrument_map[token_str]
                
#                 ltp = tick['last_price']
#                 instrument['ltp'] = ltp
                
#                 if 'ohlc' in tick:
#                     ohlc_data = tick['ohlc']
#                     instrument['open'] = ohlc_data['open']
#                     instrument['high'] = ohlc_data['high']
#                     instrument['low'] = ohlc_data['low']
#                     instrument['close'] = ohlc_data['close']
                
#                 if instrument['close'] > 0:
#                     instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
#         now = time.time()
#         if now - self.last_publish_time > 0.2:
#             self.publish_to_redis()
#             self.last_publish_time = now

#     def publish_to_redis(self):
#         """Publishes consolidated live data to Redis using a pipeline."""
#         try:
#             pipe = self.redis_client.pipeline()
            
#             live_ohlc_for_engine = {
#                 data['symbol']: {
#                     'ltp': data['ltp'], 'open': data['open'], 'high': data['high'],
#                     'low': data['low'], 'close': data['close'], 'change': data['change'],
#                     'sector': settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
#                 }
#                 for data in self.instrument_map.values() if data['ltp'] > 0 and data['open'] > 0
#             }
            
#             if live_ohlc_for_engine:
#                 pipe.set('live_ohlc_data', json.dumps(live_ohlc_for_engine))

#             ticks_for_engine = [
#                 {'instrument_token': token, 'last_price': data['ltp']}
#                 for token, data in self.instrument_map.items() if data['ltp'] > 0
#             ]
#             pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
#             stocks_to_publish = [
#                 {
#                     'symbol': inst['symbol'], 'ltp': inst['ltp'], 'change': inst['change'],
#                     'day_open': inst['open'], 'day_high': inst['high'], 'day_low': inst['low'],
#                     'sector': settings.STOCK_INDEX_MAPPING.get(inst['symbol'], 'N/A')
#                 }
#                 for inst in self.instrument_map.values()
#                 if inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst['ltp'] > 0
#             ]
            
#             indices = [inst for inst in self.instrument_map.values() if inst['symbol'] in settings.INDEX_SYMBOLS and inst['ltp'] > 0]

#             stocks_to_publish.sort(key=lambda x: x['change'], reverse=True)
#             indices.sort(key=lambda x: x['change'], reverse=True)

#             pipe.set('top_gainers', json.dumps(stocks_to_publish[:10]))
#             pipe.set('top_losers', json.dumps(stocks_to_publish[-10:][::-1]))
#             pipe.set('top_sectors', json.dumps(indices[:10]))
#             pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
#             pipe.execute()
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

#     def on_connect(self, ws, response):
#         """Callback for a successful connection. Subscribes to all relevant tokens."""
#         logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
#         self.redis_client.set('websocket_status', 'connected')
        
#         stock_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.STOCK_INDEX_MAPPING]
#         index_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.INDEX_SYMBOLS]
        
#         tokens_to_subscribe = list(set(stock_tokens + index_tokens))
#         self.subscribed_tokens = set(tokens_to_subscribe)
        
#         ws.subscribe(tokens_to_subscribe)
#         ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
#         logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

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
#         self.kws.close(1000, "Manual stop")

#     def run(self):
#         """
#         Manages the WebSocket connection lifecycle with precise, IST-aware scheduling.
#         Includes self-healing logic for the instrument cache.
#         """
#         # --- FIX START: Self-healing logic for the main instrument cache ---
#         if not self._load_instruments_from_cache():
#             logger.warning("WEBSOCKET: Instrument map not found. Attempting to build it now...")
#             try:
#                 # Call the global caching function to rebuild the map
#                 cache_instruments_for_day()
#                 # Try loading again after the build attempt
#                 if not self._load_instruments_from_cache():
#                     logger.critical("WEBSOCKET: CRITICAL FAILURE. Could not build or load instrument cache. WebSocket thread cannot start.")
#                     return # Exit the run method completely if it fails again
#             except Exception as e:
#                 logger.critical(f"WEBSOCKET: CRITICAL FAILURE. Exception during cache rebuild: {e}. WebSocket thread cannot start.")
#                 return
#         # --- FIX END ---

#         while True:
#             connect_time = datetime_time(9, 10)
#             disconnect_time = datetime_time(15, 35)
            
#             now_dt_ist = datetime.now(IST)
#             today_ist = now_dt_ist.date()
            
#             if today_ist.weekday() >= 5: # Skip weekends
#                 logger.info("WEBSOCKET: Weekend detected in IST. Sleeping for 1 hour.")
#                 time.sleep(3600)
#                 continue

#             target_connect_dt_ist = IST.localize(datetime.combine(today_ist, connect_time))

#             if now_dt_ist < target_connect_dt_ist:
#                 sleep_seconds = (target_connect_dt_ist - now_dt_ist).total_seconds()
#                 if sleep_seconds > 0:
#                     logger.info(f"WEBSOCKET: Sleeping for {sleep_seconds:.1f}s until scheduled IST connect at {connect_time}")
#                     time.sleep(sleep_seconds)
            
#             if datetime.now(IST).time() < disconnect_time:
#                 logger.info("WEBSOCKET: Connection window is active in IST.")
#                 if not self.kws.is_connected():
#                     logger.info("Attempting to connect...")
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
#                     time.sleep(30) # Health check
            
#             logger.info("WEBSOCKET: Indian market has closed. Disconnecting if connected.")
#             if self.kws.is_connected():
#                 self.stop_connection()
            
#             tomorrow_ist = today_ist + timedelta(days=1)
#             next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
#             wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
#             sleep_until_tomorrow_seconds = (wake_up_dt - datetime.now(IST)).total_seconds()
            
#             if sleep_until_tomorrow_seconds > 0:
#                 logger.info(f"WEBSOCKET: Sleeping for {sleep_until_tomorrow_seconds / 3600:.1f} hours until the next session.")
#                 time.sleep(sleep_until_tomorrow_seconds)


# def start_websocket_thread(master_account):
#     """Main entry point to start the WebSocket manager thread."""
#     if not redis_client:
#         logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
#         return

#     ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
    
#     thread = threading.Thread(target=ticker_manager.run, daemon=True)
#     thread.start()
    
#     logger.info("WEBSOCKET: LiveTickerManager thread has been started.")
# model 3
import json
import logging
import threading
import time
from datetime import time as datetime_time, datetime, timedelta

import pytz  # Make sure to install pytz: pip install pytz
import redis
from kiteconnect import KiteTicker
from tenacity import retry, stop_after_attempt, wait_exponential

from django.conf import settings
from trading.models import Account
from trading.utils import get_kite, get_redis_connection, is_market_open


# --- Logger Setup ---
logger = logging.getLogger(__name__)

# --- Timezone Definition ---
# Use Indian Standard Time for all time-based operations
IST = pytz.timezone('Asia/Kolkata')

# --- Global Redis Client ---
# Ensures that a single Redis connection pool is used across the module.
redis_client = get_redis_connection()


# --- OPTIMIZATION: Pre-Market Caching Function ---
def cache_instruments_for_day():
    """
    Fetches ALL tradable instruments (NSE and NFO), gets pre-market data,
    and creates a unified instrument map in Redis for the WebSocket to use.
    """
    logger.info("WEBSOCKET_CACHE: Starting daily unified instrument caching process...")
    try:
        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account:
            logger.error("WEBSOCKET_CACHE: No master account found.")
            return

        kite = get_kite(master_account)
        
        logger.info("WEBSOCKET_CACHE: Fetching NSE instruments...")
        nse_instruments = kite.instruments("NSE")
        logger.info(f"WEBSOCKET_CACHE: Fetched {len(nse_instruments)} NSE instruments.")
        
        logger.info("WEBSOCKET_CACHE: Fetching NFO instruments...")
        nfo_instruments = kite.instruments("NFO")
        logger.info(f"WEBSOCKET_CACHE: Fetched {len(nfo_instruments)} NFO instruments.")

        all_instruments = nse_instruments + nfo_instruments
        
        symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + settings.INDEX_SYMBOLS
        full_instrument_symbols = [f"NSE:{s}" for s in symbols_to_fetch]

        logger.info(f"WEBSOCKET_CACHE: Pre-fetching initial quote data for {len(full_instrument_symbols)} main symbols...")
        initial_quotes = kite.quote(full_instrument_symbols)
        
        instrument_map = {}
        circuit_limits = {}

        for inst in all_instruments:
            token_str = str(inst['instrument_token'])
            symbol = inst['tradingsymbol']
            exchange = inst['exchange']
            full_symbol = f"{exchange}:{symbol}"
            
            instrument_data = {
                'symbol': symbol, 'exchange': exchange,
                'lot_size': inst.get('lot_size', 1), 'tick_size': inst.get('tick_size', 0.05),
                'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0,
            }

            if inst['instrument_type'] == 'EQ':
                circuit_limits[symbol] = {
                    'upper': inst.get('upper_circuit_limit', float('inf')),
                    'lower': inst.get('lower_circuit_limit', 0)
                }

            if full_symbol in initial_quotes:
                quote = initial_quotes[full_symbol]
                ohlc = quote.get('ohlc', {})
                ltp = quote.get('last_price', 0)
                prev_close = ohlc.get('close', 0)
                
                instrument_data.update({
                    'close': prev_close,
                    'ltp': ltp,
                    'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0
                })
            
            instrument_map[token_str] = instrument_data

        pipe = redis_client.pipeline()
        pipe.set('instrument_map', json.dumps(instrument_map))
        pipe.set('circuit_limits', json.dumps(circuit_limits))
        pipe.execute()

        logger.info(f"WEBSOCKET_CACHE: Successfully cached {len(instrument_map)} total instruments.")
        
    except Exception as e:
        logger.error(f"WEBSOCKET_CACHE: Failed to cache instruments: {e}", exc_info=True)
        raise e


class LiveTickerManager:
    """
    Manages the Kite Ticker WebSocket connection, including live ticks and order updates.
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
        # --- NEW: Assign the on_order_update callback ---
        self.kws.on_order_update = self.on_order_update

    def _load_instruments_from_cache(self):
        """Loads the instrument map from Redis."""
        try:
            instrument_map_json = self.redis_client.get('instrument_map')
            if instrument_map_json:
                self.instrument_map = json.loads(instrument_map_json)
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
        NEW: Handles real-time order updates pushed from the broker.
        It publishes these updates to a user-specific Redis channel.
        """
        try:
            user_id = order.get('user_id')
            if not user_id:
                return

            # Find the account associated with this order's user ID
            # This is a simplification; a more robust system might map order tags to accounts
            account = Account.objects.filter(user__username=user_id).first()
            if not account:
                return
            
            channel = f"order_updates:{account.id}"
            message = json.dumps({
                'order_id': order.get('order_id'),
                'status': order.get('status'),
                'status_message': order.get('status_message')
            })

            logger.info(f"WEBSOCKET_ORDER_UPDATE: Publishing to channel '{channel}': {message}")
            self.redis_client.publish(channel, message)
            
        except Exception as e:
            logger.error(f"WEBSOCKET_ORDER_UPDATE: Error processing order update: {e}", exc_info=True)

    def on_ticks(self, ws, ticks):
        """Primary tick handler for price updates."""
        for tick in ticks:
            token_str = str(tick['instrument_token'])
            if token_str in self.instrument_map:
                instrument = self.instrument_map[token_str]
                
                ltp = tick['last_price']
                instrument['ltp'] = ltp
                
                if 'ohlc' in tick:
                    ohlc_data = tick['ohlc']
                    instrument['open'] = ohlc_data['open']
                    instrument['high'] = ohlc_data['high']
                    instrument['low'] = ohlc_data['low']
                    instrument['close'] = ohlc_data['close']
                
                if instrument['close'] > 0:
                    instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
        now = time.time()
        if now - self.last_publish_time > 0.1:
            self.publish_to_redis()
            self.last_publish_time = now

    def publish_to_redis(self):
        """Publishes consolidated live data to Redis."""
        try:
            pipe = self.redis_client.pipeline()
            
            live_ohlc_for_engine = {
                data['symbol']: {
                    'ltp': data['ltp'], 'open': data['open'], 'high': data['high'],
                    'low': data['low'], 'close': data['close'], 'change': data['change'],
                    'sector': settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
                }
                for data in self.instrument_map.values() if data['ltp'] > 0 and data['open'] > 0
            }
            
            if live_ohlc_for_engine:
                pipe.set('live_ohlc_data', json.dumps(live_ohlc_for_engine))

            # ... (rest of the publishing logic for UI is unchanged) ...
            ticks_for_engine = [
                {'instrument_token': token, 'last_price': data['ltp']}
                for token, data in self.instrument_map.items() if data['ltp'] > 0
            ]
            pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
            stocks_to_publish = [
                {
                    'symbol': inst['symbol'], 'ltp': inst['ltp'], 'change': inst['change'],
                    'day_open': inst['open'], 'day_high': inst['high'], 'day_low': inst['low'],
                    'sector': settings.STOCK_INDEX_MAPPING.get(inst['symbol'], 'N/A')
                }
                for inst in self.instrument_map.values()
                if inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst['ltp'] > 0
            ]
            
            indices = [inst for inst in self.instrument_map.values() if inst['symbol'] in settings.INDEX_SYMBOLS and inst['ltp'] > 0]

            stocks_to_publish.sort(key=lambda x: x['change'], reverse=True)
            indices.sort(key=lambda x: x['change'], reverse=True)

            pipe.set('top_gainers', json.dumps(stocks_to_publish[:10]))
            pipe.set('top_losers', json.dumps(stocks_to_publish[-10:][::-1]))
            pipe.set('top_sectors', json.dumps(indices[:10]))
            pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
            pipe.execute()
        except Exception as e:
            logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

    def on_connect(self, ws, response):
        """Callback for a successful connection."""
        logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
        self.redis_client.set('websocket_status', 'connected')
        
        stock_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.STOCK_INDEX_MAPPING]
        index_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.INDEX_SYMBOLS]
        
        tokens_to_subscribe = list(set(stock_tokens + index_tokens))
        self.subscribed_tokens = set(tokens_to_subscribe)
        
        ws.subscribe(tokens_to_subscribe)
        ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
        logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

    def on_close(self, ws, code, reason):
        logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
        self.redis_client.set('websocket_status', 'disconnected')

    def on_error(self, ws, code, reason):
        logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10))
    def start_connection(self):
        logger.info("WEBSOCKET: Starting Kite Ticker connection...")
        self.kws.connect(threaded=True)

    def stop_connection(self):
        logger.info("WEBSOCKET: Stopping Kite Ticker connection...")
        self.kws.close(1000, "Manual stop")

    def run(self):
        """
        Manages the WebSocket connection lifecycle with self-healing logic.
        """
        if not self._load_instruments_from_cache():
            logger.warning("WEBSOCKET: Instrument map not found. Attempting to build it now...")
            try:
                cache_instruments_for_day()
                if not self._load_instruments_from_cache():
                    logger.critical("WEBSOCKET: CRITICAL FAILURE. Could not build or load instrument cache. WebSocket thread cannot start.")
                    return
            except Exception as e:
                logger.critical(f"WEBSOCKET: CRITICAL FAILURE. Exception during cache rebuild: {e}. WebSocket thread cannot start.")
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
                    time.sleep(30) # Health check
            
            if self.kws.is_connected():
                self.stop_connection()
            
            tomorrow_ist = today_ist + timedelta(days=1)
            next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
            wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
            sleep_until_tomorrow_seconds = (wake_up_dt - datetime.now(IST)).total_seconds()
            
            if sleep_until_tomorrow_seconds > 0:
                time.sleep(sleep_until_tomorrow_seconds)


def start_websocket_thread(master_account):
    """Main entry point to start the WebSocket manager thread."""
    if not redis_client:
        logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
        return

    ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
    
    thread = threading.Thread(target=ticker_manager.run, daemon=True)
    thread.start()
    
    logger.info("WEBSOCKET: LiveTickerManager thread has been started.")

