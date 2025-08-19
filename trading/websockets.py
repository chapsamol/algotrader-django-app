# # trading/websocket.py

# import json
# import logging
# import threading
# import time
# from datetime import date

# import redis
# from kiteconnect import KiteTicker
# from tenacity import retry, stop_after_attempt, wait_exponential

# from django.conf import settings
# from trading.models import Account
# from trading.utils import get_kite, get_redis_connection

# # --- Logger Setup ---
# logger = logging.getLogger(__name__)

# # --- Global Redis Client ---
# # Ensures that a single Redis connection pool is used across the module.
# redis_client = get_redis_connection()

# class LiveTickerManager:
#     """
#     Manages the connection to the Kite Ticker WebSocket, processes incoming ticks,
#     and publishes consolidated market data to Redis. This class acts as the
#     single source of truth for live market data for the entire application.
#     It runs in its own dedicated background thread.
#     """

#     def __init__(self, api_key, access_token):
#         """Initializes the KiteTicker instance and sets up callbacks."""
#         self.kws = KiteTicker(api_key, access_token)
#         self.redis_client = get_redis_connection()
#         self.instrument_map = {}
#         self.subscribed_tokens = set()
#         self.last_publish_time = 0

#         # Assigning callback methods to the KiteTicker instance
#         self.kws.on_ticks = self.on_ticks
#         self.kws.on_connect = self.on_connect
#         self.kws.on_close = self.on_close
#         self.kws.on_error = self.on_error

#     def _initialize_instruments(self):
#         """
#         Fetches all tradable instruments, gets the latest quote data to pre-populate
#         OHLC values and circuit limits, then stores the result in Redis.
#         """
#         try:
#             master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
#             if not master_account:
#                 logger.error("WEBSOCKET: No master account found to fetch instruments.")
#                 return

#             kite = get_kite(master_account)
#             instruments = kite.instruments("NSE")
            
#             symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + settings.INDEX_SYMBOLS
#             full_instrument_symbols = [f"NSE:{s}" for s in symbols_to_fetch]

#             logger.info(f"WEBSOCKET: Pre-fetching initial quote data for {len(full_instrument_symbols)} symbols...")
#             initial_quotes = kite.quote(full_instrument_symbols)
            
#             # --- ADDITION: Prepare a dictionary for circuit limits ---
#             circuit_limits = {}

#             for inst in instruments:
#                 token_str = str(inst['instrument_token'])
#                 symbol = inst['tradingsymbol']
#                 full_symbol = f"NSE:{symbol}"
                
#                 # Pre-populate with default values
#                 self.instrument_map[token_str] = {
#                     'symbol': symbol, 'exchange': inst['exchange'],
#                     'lot_size': inst.get('lot_size', 1), 'tick_size': inst.get('tick_size', 0.05),
#                     'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0
#                 }

#                 # --- ADDITION: Store circuit limits for stocks only ---
#                 if inst['instrument_type'] == 'EQ':
#                     circuit_limits[symbol] = {
#                         'upper': inst.get('upper_circuit_limit', float('inf')),
#                         'lower': inst.get('lower_circuit_limit', 0)
#                     }

#                 # Overwrite with pre-fetched data if available
#                 if full_symbol in initial_quotes:
#                     quote = initial_quotes[full_symbol]
#                     ohlc = quote.get('ohlc', {})
#                     ltp = quote.get('last_price', 0)
#                     prev_close = ohlc.get('close', 0)
                    
#                     self.instrument_map[token_str].update({
#                         'open': ohlc.get('open', 0),
#                         'high': ohlc.get('high', 0),
#                         'low': ohlc.get('low', 0),
#                         'close': prev_close,
#                         'ltp': ltp,
#                         'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0
#                     })

#             # Cache all the prepared data in Redis
#             self.redis_client.set('instrument_map', json.dumps(self.instrument_map))
#             self.redis_client.set('circuit_limits', json.dumps(circuit_limits)) # <-- Save circuit limits
#             logger.info(f"WEBSOCKET: Initialized and cached {len(self.instrument_map)} instruments and {len(circuit_limits)} circuit limits.")
            
#             # Do an initial publish so the dashboard has data on load
#             self.publish_to_redis()

#         except Exception as e:
#             logger.error(f"WEBSOCKET: Failed to initialize instruments: {e}", exc_info=True)

#     def on_ticks(self, ws, ticks):
#         """
#         Primary tick handler. This method is called by the KiteTicker library
#         whenever a new batch of ticks arrives. It updates the in-memory map.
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
        
#         now = time.time()
#         if now - self.last_publish_time > 1:
#             self.publish_to_redis()
#             self.last_publish_time = now

#     def publish_to_redis(self):
#         """
#         Calculates top gainers/losers and publishes all relevant live data
#         to various Redis keys for consumption by other parts of the application.
#         """
#         try:
#             pipe = self.redis_client.pipeline()
            
#             live_data_for_redis = {token: {'ltp': data['ltp']} for token, data in self.instrument_map.items() if data['ltp'] > 0}
#             pipe.set('live_data', json.dumps(live_data_for_redis))

#             all_instruments = list(self.instrument_map.values())
            
#             # --- FIX: Reformat the stock data to match what run_algotrading.py expects ---
#             stocks_to_publish = []
#             for inst in all_instruments:
#                 if inst['exchange'] == 'NSE' and inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst['ltp'] > 0:
#                     stocks_to_publish.append({
#                         'symbol': inst['symbol'],
#                         'ltp': inst['ltp'],
#                         'change': inst['change'],
#                         'day_open': inst['open'], # <-- ADDED THIS LINE
#                         'day_high': inst['high'],  # Use key 'day_high'
#                         'day_low': inst['low'],    # Use key 'day_low'
#                         'sector': settings.STOCK_INDEX_MAPPING.get(inst['symbol'], 'N/A')
#                     })

#             indices = [inst for inst in all_instruments if inst['symbol'] in settings.INDEX_SYMBOLS and inst['ltp'] > 0]

#             stocks_to_publish.sort(key=lambda x: x['change'], reverse=True)
#             indices.sort(key=lambda x: x['change'], reverse=True)

#             pipe.set('top_gainers', json.dumps(stocks_to_publish[:10]))
#             pipe.set('top_losers', json.dumps(stocks_to_publish[-10:][::-1]))
#             pipe.set('top_sectors', json.dumps(indices[:10]))
#             pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
#             ticks_for_engine = [{'instrument_token': token, 'last_price': data['ltp']} for token, data in live_data_for_redis.items()]
#             pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
#             pipe.execute()
#         except Exception as e:
#             logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

#     def on_connect(self, ws, response):
#         """
#         Callback for a successful connection to the Kite Ticker. Subscribes to
#         all stocks in the STOCK_INDEX_MAPPING and major indices defined in settings.py.
#         """
#         logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
#         self.redis_client.set('websocket_status', 'running')
        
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
#         self.redis_client.set('websocket_status', 'closed')

#     def on_error(self, ws, code, reason):
#         """Callback for WebSocket errors."""
#         logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

#     @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=0.1, min=0.2, max=5))
#     def start(self):
#         """
#         Starts the WebSocket connection process with retry logic.
#         """
#         logger.info("WEBSOCKET: Initializing instruments before connecting...")
#         self._initialize_instruments()
#         logger.info("WEBSOCKET: Starting Kite Ticker connection...")
#         self.kws.connect(threaded=True)


# def start_websocket_thread(master_account):
#     """
#     Main entry point called by the `run_services` management command.
#     """
#     if not redis_client:
#         logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
#         return

#     ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
#     ticker_manager.start()
    
#     logger.info("WEBSOCKET: LiveTickerManager thread has been started.")
# trading/websocket.py

import json
import logging
import threading
import time
from datetime import date, datetime, time as dt_time
import pytz

import redis
from kiteconnect import KiteTicker
from tenacity import retry, stop_after_attempt, wait_exponential

from django.conf import settings
from trading.models import Account
from trading.utils import get_broker_client, get_redis_connection, is_market_open

# --- Logger Setup ---
logger = logging.getLogger(__name__)

# --- Global Redis Client ---
redis_client = get_redis_connection()

class LiveTickerManager:
    """
    Manages the connection to the Kite Ticker WebSocket, processes incoming ticks,
    and publishes consolidated market data to Redis.
    """

    def __init__(self, master_account):
        self.master_account = master_account
        self.broker = get_broker_client(master_account)
        self.kws = KiteTicker(master_account.api_key, master_account.access_token)
        self.redis_client = redis_client
        self.instrument_map = {}
        self.subscribed_tokens = set()
        self.last_publish_time = 0
        self.is_connected = False

        self.kws.on_ticks = self.on_ticks
        self.kws.on_connect = self.on_connect
        self.kws.on_close = self.on_close
        self.kws.on_error = self.on_error

    def _initialize_instruments(self):
        """
        Fetches all tradable instruments and pre-populates OHLC values.
        """
        try:
            instruments = self.broker.instruments("NSE")
            symbols_to_fetch = list(settings.STOCK_INDEX_MAPPING.keys()) + settings.INDEX_SYMBOLS
            full_instrument_symbols = [f"NSE:{s}" for s in symbols_to_fetch]

            logger.info(f"WEBSOCKET: Pre-fetching initial quote data...")
            initial_quotes = self.broker.quote(full_instrument_symbols)
            
            circuit_limits = {}
            for inst in instruments:
                token_str = str(inst['instrument_token'])
                symbol = inst['tradingsymbol']
                full_symbol = f"NSE:{symbol}"
                
                self.instrument_map[token_str] = {
                    'symbol': symbol, 'exchange': inst['exchange'],
                    'lot_size': inst.get('lot_size', 1), 'tick_size': inst.get('tick_size', 0.05),
                    'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0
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
                    
                    self.instrument_map[token_str].update({
                        'open': ohlc.get('open', 0),
                        'high': ohlc.get('high', 0),
                        'low': ohlc.get('low', 0),
                        'close': prev_close,
                        'ltp': ltp,
                        'change': ((ltp - prev_close) / prev_close * 100) if prev_close else 0
                    })

            self.redis_client.set('instrument_map', json.dumps(self.instrument_map))
            self.redis_client.set('circuit_limits', json.dumps(circuit_limits))
            logger.info(f"WEBSOCKET: Initialized and cached {len(self.instrument_map)} instruments.")
            self.publish_to_redis()

        except Exception as e:
            logger.error(f"WEBSOCKET: Failed to initialize instruments: {e}", exc_info=True)

    def on_ticks(self, ws, ticks):
        """Primary tick handler."""
        for tick in ticks:
            token_str = str(tick['instrument_token'])
            if token_str in self.instrument_map:
                instrument = self.instrument_map[token_str]
                ltp = tick['last_price']
                
                instrument['ltp'] = ltp
                if instrument['open'] == 0: instrument['open'] = ltp
                instrument['high'] = max(instrument['high'], ltp)
                instrument['low'] = min(instrument['low'], ltp) if instrument['low'] > 0 else ltp
                
                if 'ohlc' in tick and tick['ohlc']['close'] > 0:
                    instrument['close'] = tick['ohlc']['close']
                
                if instrument['close'] > 0:
                    instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
        now = time.time()
        if now - self.last_publish_time > 1:
            self.publish_to_redis()
            self.last_publish_time = now

    def publish_to_redis(self):
        """Calculates and publishes live data to Redis."""
        try:
            pipe = self.redis_client.pipeline()
            
            live_data_for_redis = {token: {'ltp': data['ltp']} for token, data in self.instrument_map.items() if data['ltp'] > 0}
            pipe.set('live_data', json.dumps(live_data_for_redis))

            all_instruments = list(self.instrument_map.values())
            
            stocks_to_publish = []
            for inst in all_instruments:
                if inst['exchange'] == 'NSE' and inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst['ltp'] > 0:
                    stocks_to_publish.append({
                        'symbol': inst['symbol'], 'ltp': inst['ltp'],
                        'change': inst['change'], 'day_open': inst['open'],
                        'day_high': inst['high'], 'day_low': inst['low'],
                        'sector': settings.STOCK_INDEX_MAPPING.get(inst['symbol'], 'N/A')
                    })

            indices = [inst for inst in all_instruments if inst['symbol'] in settings.INDEX_SYMBOLS and inst['ltp'] > 0]

            stocks_to_publish.sort(key=lambda x: x['change'], reverse=True)
            indices.sort(key=lambda x: x['change'], reverse=True)

            pipe.set('top_gainers', json.dumps(stocks_to_publish[:10]))
            pipe.set('top_losers', json.dumps(stocks_to_publish[-10:][::-1]))
            pipe.set('top_sectors', json.dumps(indices[:10]))
            pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
            ticks_for_engine = [{'instrument_token': token, 'last_price': data['ltp']} for token, data in live_data_for_redis.items()]
            pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
            pipe.execute()
        except Exception as e:
            logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

    def on_connect(self, ws, response):
        """Callback for a successful connection."""
        logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
        self.redis_client.set('websocket_status', 'running')
        self.is_connected = True
        
        stock_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.STOCK_INDEX_MAPPING]
        index_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.INDEX_SYMBOLS]
        
        tokens_to_subscribe = list(set(stock_tokens + index_tokens))
        self.subscribed_tokens = set(tokens_to_subscribe)
        
        ws.subscribe(tokens_to_subscribe)
        ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
        logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

    def on_close(self, ws, code, reason):
        """Callback for when the connection is closed."""
        logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
        self.redis_client.set('websocket_status', 'closed')
        self.is_connected = False

    def on_error(self, ws, code, reason):
        """Callback for WebSocket errors."""
        logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

    def start(self):
        """Starts the WebSocket connection process."""
        logger.info("WEBSOCKET: Initializing instruments before connecting...")
        self._initialize_instruments()
        logger.info("WEBSOCKET: Starting Kite Ticker connection...")
        self.kws.connect(threaded=True)

    def stop(self):
        """Stops the WebSocket connection."""
        logger.info("WEBSOCKET: Stopping Kite Ticker connection...")
        self.kws.close(1000, "Manual stop")

    def run(self):
        """
        The main loop that manages the WebSocket connection lifecycle.
        """
        while True:
            if is_market_open():
                if not self.is_connected:
                    logger.info("WEBSOCKET: Market is open. Attempting to connect...")
                    self.start()
            else:
                if self.is_connected:
                    logger.info("WEBSOCKET: Market is closed. Disconnecting...")
                    self.stop()
            
            time.sleep(0.5) # Check every minute


def start_websocket_thread(master_account):
    """
    Main entry point called by the `run_services` management command.
    """
    if not redis_client:
        logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
        return

    ticker_manager = LiveTickerManager(master_account)
    
    # Run the main loop in a separate thread
    thread = threading.Thread(target=ticker_manager.run, daemon=True)
    thread.start()
    
    logger.info("WEBSOCKET: LiveTickerManager thread has been started.")
