# trading/websocket.py

import json
import logging
import threading
import time
from datetime import date

import redis
from kiteconnect import KiteTicker
from tenacity import retry, stop_after_attempt, wait_exponential

from django.conf import settings
from trading.models import Account
from trading.utils import get_kite, get_redis_connection

# --- Logger Setup ---
logger = logging.getLogger(__name__)

# --- Global Redis Client ---
# Ensures that a single Redis connection pool is used across the module.
redis_client = get_redis_connection()


class LiveTickerManager:
    """
    Manages the connection to the Kite Ticker WebSocket, processes incoming ticks,
    and publishes consolidated market data to Redis. This class acts as the
    single source of truth for live market data for the entire application.
    It runs in its own dedicated background thread.
    """

    def __init__(self, api_key, access_token):
        """Initializes the KiteTicker instance and sets up callbacks."""
        self.kws = KiteTicker(api_key, access_token)
        self.redis_client = get_redis_connection()
        self.instrument_map = {}
        self.subscribed_tokens = set()
        self.last_publish_time = 0

        # Assigning callback methods to the KiteTicker instance
        self.kws.on_ticks = self.on_ticks
        self.kws.on_connect = self.on_connect
        self.kws.on_close = self.on_close
        self.kws.on_error = self.on_error

    def _initialize_instruments(self):
        """
        Fetches all tradable instruments from the broker and stores a simplified
        map in both memory and Redis. This is crucial for mapping instrument
        tokens from the WebSocket to human-readable symbols.
        """
        try:
            # Fetches the master account to ensure we have valid API credentials.
            master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
            if not master_account:
                logger.error("WEBSOCKET: No master account found to fetch instruments.")
                return

            kite = get_kite(master_account)
            instruments = kite.instruments()
            
            # Create a simplified map for token -> symbol and other details.
            # This map is pre-populated with fields for OHLC data.
            for inst in instruments:
                self.instrument_map[str(inst['instrument_token'])] = {
                    'symbol': inst['tradingsymbol'],
                    'exchange': inst['exchange'],
                    'lot_size': inst.get('lot_size', 1),
                    'tick_size': inst.get('tick_size', 0.05),
                    'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0
                }
            
            # Cache the complete instrument map in Redis for other services to use.
            self.redis_client.set('instrument_map', json.dumps(self.instrument_map))
            logger.info(f"WEBSOCKET: Initialized and cached {len(self.instrument_map)} instruments.")

        except Exception as e:
            logger.error(f"WEBSOCKET: Failed to initialize instruments: {e}", exc_info=True)

    def on_ticks(self, ws, ticks):
        """
        Primary tick handler. This method is called by the KiteTicker library
        whenever a new batch of ticks arrives.
        """
        for tick in ticks:
            token_str = str(tick['instrument_token'])
            if token_str in self.instrument_map:
                instrument = self.instrument_map[token_str]
                ltp = tick['last_price']
                
                # Update OHLC (Open, High, Low, Close) and LTP (Last Traded Price)
                instrument['ltp'] = ltp
                if instrument['open'] == 0: instrument['open'] = ltp
                instrument['high'] = max(instrument['high'], ltp)
                instrument['low'] = min(instrument['low'], ltp) if instrument['low'] > 0 else ltp
                
                # Update the previous day's close from the full tick data if available.
                if 'ohlc' in tick and tick['ohlc']['close'] > 0:
                    instrument['close'] = tick['ohlc']['close']
                
                # Calculate the percentage change from the previous day's close.
                if instrument['close'] > 0:
                    instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
        # Throttle Redis updates to once per second to prevent system overload.
        now = time.time()
        if now - self.last_publish_time > 0.5:
            self.publish_to_redis()
            self.last_publish_time = now

    def publish_to_redis(self):
        """
        Calculates top gainers/losers and publishes all relevant live data
        to various Redis keys. This data is then consumed by the Django views
        and the backend trading engine.
        """
        try:
            pipe = self.redis_client.pipeline()
            
            # 1. Publish a map of {token: ltp} for real-time P&L calculations.
            live_data_for_redis = {token: {'ltp': data['ltp']} for token, data in self.instrument_map.items() if data['ltp'] > 0}
            pipe.set('live_data', json.dumps(live_data_for_redis))

            # 2. Separate stocks and indices for analysis.
            all_instruments = list(self.instrument_map.values())
            stocks = [inst for inst in all_instruments if inst['exchange'] == 'NSE' and inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst['ltp'] > 0]
            indices = [inst for inst in all_instruments if inst['exchange'] == 'NFO-OPT' and inst['symbol'] in settings.INDEX_SYMBOLS and inst['ltp'] > 0]

            # --- FIX: Add the sector name to each stock object ---
            for stock in stocks:
                stock['sector'] = settings.STOCK_INDEX_MAPPING.get(stock['symbol'], 'N/A')

            # 3. Calculate and publish top/bottom 10 lists.
            stocks.sort(key=lambda x: x['change'], reverse=True)
            indices.sort(key=lambda x: x['change'], reverse=True)

            pipe.set('top_gainers', json.dumps(stocks[:10]))
            pipe.set('top_losers', json.dumps(stocks[-10:][::-1]))
            pipe.set('top_sectors', json.dumps(indices[:10]))
            pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
            # 4. Publish raw ticks to a dedicated channel for the trading engine.
            ticks_for_engine = [{'instrument_token': token, 'last_price': data['ltp']} for token, data in live_data_for_redis.items()]
            pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
            # Execute all Redis commands in a single atomic transaction.
            pipe.execute()
        except Exception as e:
            logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

    def on_connect(self, ws, response):
        """
        Callback for a successful connection to the Kite Ticker. Subscribes to
        all stocks in the STOCK_INDEX_MAPPING and major indices defined in settings.py.
        """
        logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
        self.redis_client.set('websocket_status', 'running')
        
        # Only subscribe to stocks that are in the STOCK_INDEX_MAPPING
        stock_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.STOCK_INDEX_MAPPING]
        index_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.INDEX_SYMBOLS]
        
        tokens_to_subscribe = list(set(stock_tokens + index_tokens))
        self.subscribed_tokens = set(tokens_to_subscribe)
        
        ws.subscribe(tokens_to_subscribe)
        ws.set_mode(ws.MODE_FULL, tokens_to_subscribe) # Request full OHLC data
        logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

    def on_close(self, ws, code, reason):
        """Callback for when the WebSocket connection is closed."""
        logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
        self.redis_client.set('websocket_status', 'closed')

    def on_error(self, ws, code, reason):
        """Callback for WebSocket errors."""
        logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=60))
    def start(self):
        """
        Starts the WebSocket connection process with retry logic.
        It first initializes the instrument list and then connects.
        """
        logger.info("WEBSOCKET: Initializing instruments before connecting...")
        self._initialize_instruments()
        logger.info("WEBSOCKET: Starting Kite Ticker connection...")
        # The `connect` method with `threaded=True` runs the WebSocket in a background thread.
        self.kws.connect(threaded=True)


def start_websocket_thread(master_account):
    """
    Main entry point called by the `run_services` management command.
    This function creates and starts the LiveTickerManager in a background thread.
    """
    if not redis_client:
        logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
        return

    # Create an instance of the manager with the master account's credentials.
    ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
    
    # The `start` method handles the connection and runs in its own thread,
    # so we just need to call it directly.
    ticker_manager.start()
    
    logger.info("WEBSOCKET: LiveTickerManager thread has been started.")
