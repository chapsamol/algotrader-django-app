
# # import json
# # import logging
# # import threading
# # import time
# # from datetime import date

# # import redis
# # from kiteconnect import KiteTicker
# # from tenacity import retry, stop_after_attempt, wait_exponential

# # from django.conf import settings
# # from trading.models import Account
# # from trading.utils import get_kite, get_redis_connection, is_market_open


# # # --- Logger Setup ---
# # logger = logging.getLogger(__name__)

# # # --- Global Redis Client ---
# # # Ensures that a single Redis connection pool is used across the module.
# # redis_client = get_redis_connection()


# # class LiveTickerManager:
# #     """
# #     Manages the connection to the Kite Ticker WebSocket, processes incoming ticks,
# #     and publishes consolidated market data to Redis. This class acts as the
# #     single source of truth for live market data for the entire application.
# #     It runs in its own dedicated background thread.
# #     """

# #     def __init__(self, api_key, access_token):
# #         """Initializes the KiteTicker instance and sets up callbacks."""
# #         self.kws = KiteTicker(api_key, access_token)
# #         self.redis_client = get_redis_connection()
# #         self.instrument_map = {}
# #         self.subscribed_tokens = set()
# #         self.last_publish_time = 0

# #         # Assigning callback methods to the KiteTicker instance
# #         self.kws.on_ticks = self.on_ticks
# #         self.kws.on_connect = self.on_connect
# #         self.kws.on_close = self.on_close
# #         self.kws.on_error = self.on_error

# #     def _initialize_instruments(self):
# #         """
# #         Fetches all tradable instruments, gets the latest quote data to pre-populate
# #         OHLC values and circuit limits, then stores the result in Redis.
# #         """
# #         try:
# #             master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# #             if not master_account:
# #                 logger.error("WEBSOCKET: No master account found to fetch instruments.")
# #                 return

# #             kite = get_kite(master_account)
# #             instruments = kite.instruments("NSE")
            
# #             symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + settings.INDEX_SYMBOLS
# #             full_instrument_symbols = [f"NSE:{s}" for s in symbols_to_fetch]

# #             logger.info(f"WEBSOCKET: Pre-fetching initial quote data for {len(full_instrument_symbols)} symbols...")
# #             initial_quotes = kite.quote(full_instrument_symbols)
            
# #             circuit_limits = {}

# #             for inst in instruments:
# #                 token_str = str(inst['instrument_token'])
# #                 symbol = inst['tradingsymbol']
# #                 full_symbol = f"NSE:{symbol}"
                
# #                 # Pre-populate with default values
# #                 self.instrument_map[token_str] = {
# #                     'symbol': symbol, 'exchange': inst['exchange'],
# #                     'lot_size': inst.get('lot_size', 1), 'tick_size': inst.get('tick_size', 0.05),
# #                     'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0
# #                 }

# #                 if inst['instrument_type'] == 'EQ':
# #                     circuit_limits[symbol] = {
# #                         'upper': inst.get('upper_circuit_limit', float('inf')),
# #                         'lower': inst.get('lower_circuit_limit', 0)
# #                     }

# #                 if full_symbol in initial_quotes:
# #                     quote = initial_quotes[full_symbol]
# #                     ohlc = quote.get('ohlc', {})
# #                     ltp = quote.get('last_price', 0)
# #                     prev_close = ohlc.get('close', 0)
                    
# #                     self.instrument_map[token_str].update({
# #                         'open': ohlc.get('open', 0),
# #                         'high': ohlc.get('high', 0),
# #                         'low': ohlc.get('low', 0),
# #                         'close': prev_close,
# #                         'ltp': ltp,
# #                         'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0
# #                     })

# #             self.redis_client.set('instrument_map', json.dumps(self.instrument_map))
# #             self.redis_client.set('circuit_limits', json.dumps(circuit_limits))
# #             logger.info(f"WEBSOCKET: Initialized and cached {len(self.instrument_map)} instruments and {len(circuit_limits)} circuit limits.")
            
# #             self.publish_to_redis()

# #         except Exception as e:
# #             logger.error(f"WEBSOCKET: Failed to initialize instruments: {e}", exc_info=True)

# #     def on_ticks(self, ws, ticks):
# #         """
# #         Primary tick handler. This method is called by the KiteTicker library
# #         whenever a new batch of ticks arrives. It updates the in-memory map.
# #         """
# #         for tick in ticks:
# #             token_str = str(tick['instrument_token'])
# #             if token_str in self.instrument_map:
# #                 instrument = self.instrument_map[token_str]
# #                 ltp = tick['last_price']
                
# #                 instrument['ltp'] = ltp
# #                 if instrument['open'] == 0: instrument['open'] = ltp
# #                 instrument['high'] = max(instrument['high'], ltp)
# #                 instrument['low'] = min(instrument['low'], ltp) if instrument['low'] > 0 else ltp
                
# #                 if 'ohlc' in tick and tick['ohlc']['close'] > 0:
# #                     instrument['close'] = tick['ohlc']['close']
                
# #                 if instrument['close'] > 0:
# #                     instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
# #         now = time.time()
# #         if now - self.last_publish_time > 1: # Publish updates every 1 second
# #             self.publish_to_redis()
# #             self.last_publish_time = now

# #     def publish_to_redis(self):
# #         """
# #         Calculates top gainers/losers and publishes all relevant live data
# #         to various Redis keys for consumption by other parts of the application.
# #         This now includes a new key 'live_ohlc_data' which serves as the single
# #         source of truth for the trading engine's breakout logic.
# #         """
# #         try:
# #             pipe = self.redis_client.pipeline()
            
# #             # 1. Create a comprehensive dictionary with the latest OHLC data for ALL stocks.
# #             live_ohlc_for_engine = {}
# #             for token, data in self.instrument_map.items():
# #                 # Ensure the stock has traded today to avoid including stale data
# #                 if data['ltp'] > 0 and data['open'] > 0:
# #                     symbol = data['symbol']
# #                     live_ohlc_for_engine[symbol] = {
# #                         'ltp': data['ltp'],
# #                         'open': data['open'],
# #                         'high': data['high'],
# #                         'low': data['low'],
# #                         'close': data['close'],
# #                         'change': data['change'],
# #                         'sector': settings.STOCK_INDEX_MAPPING.get(symbol, 'N/A')
# #                     }
            
# #             # 2. Save this complete, real-time data to a new Redis key.
# #             if live_ohlc_for_engine:
# #                 pipe.set('live_ohlc_data', json.dumps(live_ohlc_for_engine))

# #             # The rest of the function continues to publish data for the dashboard UI
# #             live_data_for_redis = {token: {'ltp': data['ltp']} for token, data in self.instrument_map.items() if data['ltp'] > 0}
# #             pipe.set('live_data', json.dumps(live_data_for_redis))

# #             all_instruments = list(self.instrument_map.values())
            
# #             stocks_to_publish = []
# #             for inst in all_instruments:
# #                 if inst['exchange'] == 'NSE' and inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst['ltp'] > 0:
# #                     stocks_to_publish.append({
# #                         'symbol': inst['symbol'],
# #                         'ltp': inst['ltp'],
# #                         'change': inst['change'],
# #                         'day_open': inst['open'],
# #                         'day_high': inst['high'],
# #                         'day_low': inst['low'],
# #                         'sector': settings.STOCK_INDEX_MAPPING.get(inst['symbol'], 'N/A')
# #                     })

# #             indices = [inst for inst in all_instruments if inst['symbol'] in settings.INDEX_SYMBOLS and inst['ltp'] > 0]

# #             stocks_to_publish.sort(key=lambda x: x['change'], reverse=True)
# #             indices.sort(key=lambda x: x['change'], reverse=True)

# #             pipe.set('top_gainers', json.dumps(stocks_to_publish[:10]))
# #             pipe.set('top_losers', json.dumps(stocks_to_publish[-10:][::-1]))
# #             pipe.set('top_sectors', json.dumps(indices[:10]))
# #             pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
# #             ticks_for_engine = [{'instrument_token': token, 'last_price': data['ltp']} for token, data in live_data_for_redis.items()]
# #             pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
# #             pipe.execute()
# #         except Exception as e:
# #             logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

# #     def on_connect(self, ws, response):
# #         """
# #         Callback for a successful connection to the Kite Ticker. Subscribes to
# #         all stocks in the STOCK_INDEX_MAPPING and major indices defined in settings.py.
# #         """
# #         logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
# #         self.redis_client.set('websocket_status', 'running')
        
# #         stock_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.STOCK_INDEX_MAPPING]
# #         index_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.INDEX_SYMBOLS]
        
# #         tokens_to_subscribe = list(set(stock_tokens + index_tokens))
# #         self.subscribed_tokens = set(tokens_to_subscribe)
        
# #         ws.subscribe(tokens_to_subscribe)
# #         ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
# #         logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

# #     def on_close(self, ws, code, reason):
# #         """Callback for when the WebSocket connection is closed."""
# #         logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
# #         self.redis_client.set('websocket_status', 'closed')

# #     def on_error(self, ws, code, reason):
# #         """Callback for WebSocket errors."""
# #         logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

# #     @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=0.1, min=0.2, max=5))
# #     def start(self):
# #         """
# #         Starts the WebSocket connection process with retry logic.
# #         """
# #         logger.info("WEBSOCKET: Initializing instruments before connecting...")
# #         self._initialize_instruments()
# #         logger.info("WEBSOCKET: Starting Kite Ticker connection...")
# #         self.kws.connect(threaded=True)

# #     def stop(self):
# #         """Stops the WebSocket connection."""
# #         logger.info("WEBSOCKET: Stopping Kite Ticker connection...")
# #         self.kws.close(1000, "Manual stop")

# #     def run(self):
# #         """
# #         The main loop that manages the WebSocket connection lifecycle.
# #         """
# #         while True:
# #             if is_market_open():
# #                 if not self.kws.is_connected():
# #                     logger.info("WEBSOCKET: Market is open. Attempting to connect...")
# #                     self.start()
# #             else:
# #                 if self.kws.is_connected():
# #                     logger.info("WEBSOCKET: Market is closed. Disconnecting...")
# #                     self.stop()
# #             time.sleep(60) # Check every minute

# # def start_websocket_thread(master_account):
# #     """
# #     Main entry point called by the `run_services` management command.
# #     """
# #     if not redis_client:
# #         logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
# #         return

# #     ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
    
# #     # The run method contains the infinite loop, so we run it in a thread.
# #     thread = threading.Thread(target=ticker_manager.run, daemon=True)
# #     thread.start()
    
# #     logger.info("WEBSOCKET: LiveTickerManager thread has been started.")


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
# # at around 8:30 AM IST every trading day. It replaces the slow, on-the-fly initialization.

# # --- MODIFIED: Unified Caching Function ---
# def cache_instruments_for_day():
#     """
#     Fetches ALL tradable instruments (NSE and NFO) and creates a unified
#     instrument map in Redis for the WebSocket to use.
#     """
#     logger.info("WEBSOCKET_CACHE: Starting daily unified instrument caching process...")
#     try:
#         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
#         if not master_account:
#             logger.error("WEBSOCKET_CACHE: No master account found.")
#             return

#         kite = get_kite(master_account)
        
#         # --- FIX: Fetch both NSE and NFO instruments ---
#         logger.info("WEBSOCKET_CACHE: Fetching NSE instruments...")
#         nse_instruments = kite.instruments("NSE")
#         logger.info(f"WEBSOCKET_CACHE: Fetched {len(nse_instruments)} NSE instruments.")
        
#         logger.info("WEBSOCKET_CACHE: Fetching NFO instruments...")
#         nfo_instruments = kite.instruments("NFO")
#         logger.info(f"WEBSOCKET_CACHE: Fetched {len(nfo_instruments)} NFO instruments.")

#         # Combine both lists into one for processing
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
#                 'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0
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
#                     'open': ohlc.get('open', 0),
#                     'high': ohlc.get('high', 0),
#                     'low': ohlc.get('low', 0),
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


# class LiveTickerManager:
#     """
#     Manages the connection to the Kite Ticker WebSocket. This class is now much
#     lighter, as it loads its initial state from a pre-populated Redis cache
#     instead of fetching and processing instrument data itself.
#     """

#     def __init__(self, api_key, access_token):
#         """Initializes the KiteTicker instance and sets up callbacks."""
#         self.kws = KiteTicker(api_key, access_token)
#         self.redis_client = get_redis_connection()
#         self.instrument_map = {}
#         self.subscribed_tokens = set()
#         self.last_publish_time = 0

#         # Assign callbacks
#         self.kws.on_ticks = self.on_ticks
#         self.kws.on_connect = self.on_connect
#         self.kws.on_close = self.on_close
#         self.kws.on_error = self.on_error

#     def _load_instruments_from_cache(self):
#         """
#         Loads the instrument map from Redis. This is extremely fast and replaces
#         the slow _initialize_instruments method.
#         """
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
#         Primary tick handler. Updates the in-memory map with live data.
#         This logic remains largely the same but is now more efficient as it
#         operates on a pre-loaded map.
#         """
#         for tick in ticks:
#             token_str = str(tick['instrument_token'])
#             if token_str in self.instrument_map:
#                 instrument = self.instrument_map[token_str]
#                 ltp = tick['last_price']
                
#                 instrument['ltp'] = ltp
#                 if instrument['open'] == 0: instrument['open'] = ltp
#                 instrument['high'] = max(instrument['high'], ltp)
#                 instrument['low'] = min(instrument['low'], ltp) if instrument['low'] > 0 else ltp
                
#                 if 'ohlc' in tick and tick['ohlc']['close'] > 0:
#                     instrument['close'] = tick['ohlc']['close']
                
#                 if instrument['close'] > 0:
#                     instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
#         # Throttle Redis publishing to avoid overwhelming the system
#         now = time.time()
#         if now - self.last_publish_time > 1: # Publish updates every 1 second
#             self.publish_to_redis()
#             self.last_publish_time = now

#     def publish_to_redis(self):
#         """
#         Publishes consolidated live data to Redis. This is optimized to use a
#         single pipeline for all writes.
#         """
#         try:
#             pipe = self.redis_client.pipeline()
            
#             # 1. Prepare a comprehensive dictionary for the trading engine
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

#             # 2. Publish a lightweight tick update for the master listener
#             ticks_for_engine = [
#                 {'instrument_token': token, 'last_price': data['ltp']}
#                 for token, data in self.instrument_map.items() if data['ltp'] > 0
#             ]
#             pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
#             # --- The following is for the UI dashboard and can be further optimized if needed ---
            
#             # 3. Prepare data for the dashboard (top gainers/losers)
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

#             pipe.set('top_gainers', json.dumps(stocks_to_publish[:20]))
#             pipe.set('top_losers', json.dumps(stocks_to_publish[-20:][::-1]))
#             pipe.set('top_sectors', json.dumps(indices[:10]))
#             pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
#             # Execute all Redis commands in one go
#             pipe.execute()
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

#     def on_connect(self, ws, response):
#         """
#         Callback for a successful connection. Subscribes to all relevant tokens.
#         """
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
#         """Callback for when the WebSocket connection is closed."""
#         logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
#         self.redis_client.set('websocket_status', 'disconnected')

#     def on_error(self, ws, code, reason):
#         """Callback for WebSocket errors."""
#         logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

#     @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10))
#     def start_connection(self):
#         """
#         Starts the WebSocket connection process. It now relies on the pre-loaded cache.
#         """
#         logger.info("WEBSOCKET: Starting Kite Ticker connection...")
#         self.kws.connect(threaded=True)

#     def stop_connection(self):
#         """Stops the WebSocket connection."""
#         logger.info("WEBSOCKET: Stopping Kite Ticker connection...")
#         self.kws.close(1000, "Manual stop")

#     def run(self):
#         """
#         Manages the WebSocket connection lifecycle with precise, deterministic scheduling,
#         respecting Indian Standard Time (IST).
#         """
#         if not self._load_instruments_from_cache():
#             return

#         while True: # Main loop for daily cycles
#             # --- 1. Wait for the precise connection time in IST ---
#             connect_time = datetime_time(9, 10)
#             disconnect_time = datetime_time(15, 35)
            
#             now_dt_ist = datetime.now(IST)
#             today_ist = now_dt_ist.date()
            
#             # Skip weekends (based on IST date)
#             if today_ist.weekday() >= 5: # 5 = Saturday, 6 = Sunday
#                 logger.info("WEBSOCKET: Weekend detected in IST. Sleeping for 1 hour.")
#                 time.sleep(3600)
#                 continue

#             # Create a timezone-aware target connection datetime for today
#             target_connect_dt_ist = IST.localize(datetime.combine(today_ist, connect_time))

#             # If it's before the scheduled connection time, sleep until that exact moment
#             if now_dt_ist < target_connect_dt_ist:
#                 sleep_seconds = (target_connect_dt_ist - now_dt_ist).total_seconds()
#                 if sleep_seconds > 0:
#                     logger.info(f"WEBSOCKET: Sleeping for {sleep_seconds:.1f}s until scheduled IST connect at {connect_time}")
#                     time.sleep(sleep_seconds)
            
#             # --- 2. Attempt Connection and Run Health Checks (using IST) ---
#             # This block will execute either after the sleep, or immediately if the script starts after connect_time
            
#             if datetime.now(IST).time() < disconnect_time:
#                 logger.info("WEBSOCKET: Connection window is active in IST.")
#                 if not self.kws.is_connected():
#                     logger.info("Attempting to connect...")
#                     try:
#                         self.start_connection()
#                     except Exception as e:
#                         logger.error(f"WEBSOCKET: Initial connection attempt failed: {e}", exc_info=True)

#                 # Health check loop until market close in IST
#                 while datetime.now(IST).time() < disconnect_time:
#                     if not self.kws.is_connected():
#                         logger.warning("WEBSOCKET: Disconnected during IST trading hours! Attempting to reconnect...")
#                         try:
#                             self.start_connection()
#                         except Exception as e:
#                             logger.error(f"WEBSOCKET: Reconnection attempt failed: {e}", exc_info=True)
#                     time.sleep(30) # Health check every 30 seconds
            
#             # --- 3. Disconnect After Market Hours (IST) ---
#             logger.info("WEBSOCKET: Indian market has closed. Disconnecting if connected.")
#             if self.kws.is_connected():
#                 self.stop_connection()
            
#             # --- 4. Sleep until the next day (IST) ---
#             # Calculate how long to sleep to wake up just before the next day's connect time
#             tomorrow_ist = today_ist + timedelta(days=1)
#             next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
#             # Wake up a minute early to be safe
#             wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
            
#             sleep_until_tomorrow_seconds = (wake_up_dt - datetime.now(IST)).total_seconds()
            
#             if sleep_until_tomorrow_seconds > 0:
#                 logger.info(f"WEBSOCKET: Sleeping for {sleep_until_tomorrow_seconds / 3600:.1f} hours until the next session.")
#                 time.sleep(sleep_until_tomorrow_seconds)


# def start_websocket_thread(master_account):
#     """
#     Main entry point to start the WebSocket manager thread.
#     """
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
# This function should be run as a separate, scheduled task (e.g., a cron job or a daily management command)
# at around 9:00 AM IST every trading day.
def cache_instruments_for_day():
    """
    Fetches ALL tradable instruments (NSE and NFO), gets pre-market data,
    and creates a unified instrument map in Redis for the WebSocket to use.
    The OHLC values will be updated in real-time by the first tick of the day.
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
                # --- FIX: Add a flag to identify the first tick of the day ---
                # This is the key change to solve the stale data problem.
                'first_tick_received': False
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
                # This `close` is YESTERDAY'S close, which is correct for change calculation.
                prev_close = ohlc.get('close', 0)
                
                instrument_data.update({
                    'close': prev_close,
                    'ltp': ltp, # Pre-market price, will be updated instantly by the first tick.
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


class LiveTickerManager:
    """
    Manages the Kite Ticker WebSocket connection. It loads its initial state
    from the pre-populated Redis cache and then updates OHLC values in real-time
    based on the first tick of the day for each instrument.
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

    def _load_instruments_from_cache(self):
        """Loads the instrument map from Redis. This is extremely fast."""
        try:
            instrument_map_json = self.redis_client.get('instrument_map')
            if instrument_map_json:
                self.instrument_map = json.loads(instrument_map_json)
                logger.info(f"WEBSOCKET: Successfully loaded {len(self.instrument_map)} instruments from Redis cache.")
                return True
            else:
                logger.error("WEBSOCKET: 'instrument_map' not found in Redis cache. Please run the caching task first.")
                return False
        except Exception as e:
            logger.error(f"WEBSOCKET: Failed to load instruments from Redis cache: {e}", exc_info=True)
            return False

    def on_ticks(self, ws, ticks):
        """
        Primary tick handler. Updates the in-memory map with live data, with
        special logic to handle the first tick of the day correctly.
        """
        for tick in ticks:
            token_str = str(tick['instrument_token'])
            if token_str in self.instrument_map:
                instrument = self.instrument_map[token_str]
                ltp = tick['last_price']
                
                # --- FIX: Logic to correctly set OHLC on the first tick of the day ---
                # This logic is borrowed from Code 2 and integrated here.
                if not instrument.get('first_tick_received', False):
                    # This is the first price update for this stock today.
                    # Set the day's Open, High, and Low to this first price.
                    instrument['open'] = ltp
                    instrument['high'] = ltp
                    instrument['low'] = ltp
                    instrument['first_tick_received'] = True # Set the flag for subsequent ticks
                else:
                    # For all other ticks, update high and low normally.
                    instrument['high'] = max(instrument['high'], ltp)
                    instrument['low'] = min(instrument['low'], ltp)
                
                # Update LTP and change percentage on every tick
                instrument['ltp'] = ltp
                
                # 'close' is the previous day's close from the cache, which is what we need.
                if instrument['close'] > 0:
                    instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
        # Throttle Redis publishing
        now = time.time()
        if now - self.last_publish_time > 1:
            self.publish_to_redis()
            self.last_publish_time = now

    def publish_to_redis(self):
        """Publishes consolidated live data to Redis using a pipeline."""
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

            ticks_for_engine = [
                {'instrument_token': token, 'last_price': data['ltp']}
                for token, data in self.instrument_map.items() if data['ltp'] > 0
            ]
            pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
            # --- Data for UI Dashboard ---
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

            pipe.set('top_gainers', json.dumps(stocks_to_publish[:20]))
            pipe.set('top_losers', json.dumps(stocks_to_publish[-20:][::-1]))
            pipe.set('top_sectors', json.dumps(indices[:10]))
            pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
            pipe.execute()
        except Exception as e:
            logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

    def on_connect(self, ws, response):
        """Callback for a successful connection. Subscribes to all relevant tokens."""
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
        Manages the WebSocket connection lifecycle with precise, IST-aware scheduling.
        """
        if not self._load_instruments_from_cache():
            return

        while True:
            connect_time = datetime_time(9, 10)
            disconnect_time = datetime_time(15, 35)
            
            now_dt_ist = datetime.now(IST)
            today_ist = now_dt_ist.date()
            
            if today_ist.weekday() >= 5: # Skip weekends
                logger.info("WEBSOCKET: Weekend detected in IST. Sleeping for 1 hour.")
                time.sleep(3600)
                continue

            target_connect_dt_ist = IST.localize(datetime.combine(today_ist, connect_time))

            if now_dt_ist < target_connect_dt_ist:
                sleep_seconds = (target_connect_dt_ist - now_dt_ist).total_seconds()
                if sleep_seconds > 0:
                    logger.info(f"WEBSOCKET: Sleeping for {sleep_seconds:.1f}s until scheduled IST connect at {connect_time}")
                    time.sleep(sleep_seconds)
            
            if datetime.now(IST).time() < disconnect_time:
                logger.info("WEBSOCKET: Connection window is active in IST.")
                if not self.kws.is_connected():
                    logger.info("Attempting to connect...")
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
            
            logger.info("WEBSOCKET: Indian market has closed. Disconnecting if connected.")
            if self.kws.is_connected():
                self.stop_connection()
            
            tomorrow_ist = today_ist + timedelta(days=1)
            next_target_connect_dt = IST.localize(datetime.combine(tomorrow_ist, connect_time))
            wake_up_dt = next_target_connect_dt - timedelta(minutes=1)
            sleep_until_tomorrow_seconds = (wake_up_dt - datetime.now(IST)).total_seconds()
            
            if sleep_until_tomorrow_seconds > 0:
                logger.info(f"WEBSOCKET: Sleeping for {sleep_until_tomorrow_seconds / 3600:.1f} hours until the next session.")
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
