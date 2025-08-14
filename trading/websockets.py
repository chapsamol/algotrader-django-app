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
#         Fetches all tradable instruments from the broker and stores a simplified
#         map in both memory and Redis. This is crucial for mapping instrument
#         tokens from the WebSocket to human-readable symbols.
#         """
#         try:
#             # Fetches the master account to ensure we have valid API credentials.
#             master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
#             if not master_account:
#                 logger.error("WEBSOCKET: No master account found to fetch instruments.")
#                 return

#             kite = get_kite(master_account)
#             instruments = kite.instruments()
            
#             # Create a simplified map for token -> symbol and other details.
#             # This map is pre-populated with fields for OHLC data.
#             for inst in instruments:
#                 self.instrument_map[str(inst['instrument_token'])] = {
#                     'symbol': inst['tradingsymbol'],
#                     'exchange': inst['exchange'],
#                     'lot_size': inst.get('lot_size', 1),
#                     'tick_size': inst.get('tick_size', 0.05),
#                     'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0
#                 }
            
#             # Cache the complete instrument map in Redis for other services to use.
#             self.redis_client.set('instrument_map', json.dumps(self.instrument_map))
#             logger.info(f"WEBSOCKET: Initialized and cached {len(self.instrument_map)} instruments.")

#         except Exception as e:
#             logger.error(f"WEBSOCKET: Failed to initialize instruments: {e}", exc_info=True)

#     def on_ticks(self, ws, ticks):
#         """
#         Primary tick handler. This method is called by the KiteTicker library
#         whenever a new batch of ticks arrives.
#         """
#         for tick in ticks:
#             token_str = str(tick['instrument_token'])
#             if token_str in self.instrument_map:
#                 instrument = self.instrument_map[token_str]
#                 ltp = tick['last_price']
                
#                 # Update OHLC (Open, High, Low, Close) and LTP (Last Traded Price)
#                 instrument['ltp'] = ltp
#                 if instrument['open'] == 0: instrument['open'] = ltp
#                 instrument['high'] = max(instrument['high'], ltp)
#                 instrument['low'] = min(instrument['low'], ltp) if instrument['low'] > 0 else ltp
                
#                 # Update the previous day's close from the full tick data if available.
#                 if 'ohlc' in tick and tick['ohlc']['close'] > 0:
#                     instrument['close'] = tick['ohlc']['close']
                
#                 # Calculate the percentage change from the previous day's close.
#                 if instrument['close'] > 0:
#                     instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
#         # Throttle Redis updates to once per second to prevent system overload.
#         now = time.time()
#         if now - self.last_publish_time > 0.5:
#             self.publish_to_redis()
#             self.last_publish_time = now

#     def publish_to_redis(self):
#         """
#         Calculates top gainers/losers and publishes all relevant live data
#         to various Redis keys. This data is then consumed by the Django views
#         and the backend trading engine.
#         """
#         try:
#             pipe = self.redis_client.pipeline()
            
#             # 1. Publish a map of {token: ltp} for real-time P&L calculations.
#             live_data_for_redis = {token: {'ltp': data['ltp']} for token, data in self.instrument_map.items() if data['ltp'] > 0}
#             pipe.set('live_data', json.dumps(live_data_for_redis))

#             # 2. Separate stocks and indices for analysis.
#             all_instruments = list(self.instrument_map.values())
#             stocks = [inst for inst in all_instruments if inst['exchange'] == 'NSE' and inst['symbol'] in settings.STOCK_INDEX_MAPPING and inst['ltp'] > 0]
#             indices = [inst for inst in all_instruments if inst['exchange'] == 'NFO-OPT' and inst['symbol'] in settings.INDEX_SYMBOLS and inst['ltp'] > 0]

#             # --- FIX: Add the sector name to each stock object ---
#             for stock in stocks:
#                 stock['sector'] = settings.STOCK_INDEX_MAPPING.get(stock['symbol'], 'N/A')

#             # 3. Calculate and publish top/bottom 10 lists.
#             stocks.sort(key=lambda x: x['change'], reverse=True)
#             indices.sort(key=lambda x: x['change'], reverse=True)

#             pipe.set('top_gainers', json.dumps(stocks[:10]))
#             pipe.set('top_losers', json.dumps(stocks[-10:][::-1]))
#             pipe.set('top_sectors', json.dumps(indices[:10]))
#             pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
#             # 4. Publish raw ticks to a dedicated channel for the trading engine.
#             ticks_for_engine = [{'instrument_token': token, 'last_price': data['ltp']} for token, data in live_data_for_redis.items()]
#             pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
#             # Execute all Redis commands in a single atomic transaction.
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
        
#         # Only subscribe to stocks that are in the STOCK_INDEX_MAPPING
#         stock_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.STOCK_INDEX_MAPPING]
#         index_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.INDEX_SYMBOLS]
        
#         tokens_to_subscribe = list(set(stock_tokens + index_tokens))
#         self.subscribed_tokens = set(tokens_to_subscribe)
        
#         ws.subscribe(tokens_to_subscribe)
#         ws.set_mode(ws.MODE_FULL, tokens_to_subscribe) # Request full OHLC data
#         logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

#     def on_close(self, ws, code, reason):
#         """Callback for when the WebSocket connection is closed."""
#         logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
#         self.redis_client.set('websocket_status', 'closed')

#     def on_error(self, ws, code, reason):
#         """Callback for WebSocket errors."""
#         logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

#     @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=60))
#     def start(self):
#         """
#         Starts the WebSocket connection process with retry logic.
#         It first initializes the instrument list and then connects.
#         """
#         logger.info("WEBSOCKET: Initializing instruments before connecting...")
#         self._initialize_instruments()
#         logger.info("WEBSOCKET: Starting Kite Ticker connection...")
#         # The `connect` method with `threaded=True` runs the WebSocket in a background thread.
#         self.kws.connect(threaded=True)


# def start_websocket_thread(master_account):
#     """
#     Main entry point called by the `run_services` management command.
#     This function creates and starts the LiveTickerManager in a background thread.
#     """
#     if not redis_client:
#         logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
#         return

#     # Create an instance of the manager with the master account's credentials.
#     ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
    
#     # The `start` method handles the connection and runs in its own thread,
#     # so we just need to call it directly.
#     ticker_manager.start()
    
#     logger.info("WEBSOCKET: LiveTickerManager thread has been started.")

import logging
import threading
import time
import json
import redis
import ssl
from datetime import date, datetime
from kiteconnect import KiteTicker
from django.conf import settings
from trading.utils import get_redis_connection, get_kite, is_market_open
from tenacity import retry, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

def json_datetime_serializer(obj):
    """JSON serializer for objects not serializable by default json code."""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
def fetch_and_prepare_instruments(kite):
    """
    Fetch and prepare instrument data, enrich it with sector and F&O info,
    and store it in Redis.
    """
    if not redis_client:
        raise Exception("Redis client not available.")

    logger.info("Fetching instruments, initial OHLC, F&O status, and circuit limits...")
    
    nse_instruments = kite.instruments("NSE")
    nfo_instruments = kite.instruments("NFO")
    fno_symbols = {inst['name'] for inst in nfo_instruments if inst['instrument_type'] in ['FUT', 'CE', 'PE']}

    all_stock_symbols = set(settings.STOCK_INDEX_MAPPING.keys()) | set(settings.NIFTY500_STOCKS)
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
            
            if is_stock_to_track:
                circuit_limits[symbol] = {
                    'upper': inst.get('upper_circuit_limit', float('inf')),
                    'lower': inst.get('lower_circuit_limit', 0.0)
                }

    quotes = kite.quote(full_symbol_list_for_quote)

    for token, data in instrument_map.items():
        symbol = data['symbol']
        full_symbol = data['full_symbol']
        
        if quotes and full_symbol in quotes:
            quote_data = quotes[full_symbol]
            prev_close = quote_data['ohlc']['close']
            ltp = quote_data['last_price']
            change = ((ltp - prev_close) / prev_close * 100) if prev_close else 0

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

    redis_client.set('instrument_map', json.dumps(instrument_map))
    redis_client.set('live_data', json.dumps(live_data))
    redis_client.set('circuit_limits', json.dumps(circuit_limits))
    logger.info(f"Prepared and stored {len(instrument_map)} instruments in Redis.")
    return instrument_map

def process_data_for_dashboard():
    """
    Continuously processes the live data to find the top 10 gainers/losers
    and top/bottom sectors, then saves them to Redis for the dashboard.
    """
    while True:
        time.sleep(2)
        if not redis_client:
            continue
        try:
            live_data_raw = redis_client.get('live_data')
            if not live_data_raw:
                continue

            live_data = json.loads(live_data_raw)
            
            all_stocks = [data for data in live_data.values() if not data.get('is_index')]
            all_sectors = [data for data in live_data.values() if data.get('is_index')]

            sorted_stocks = sorted(all_stocks, key=lambda x: x.get('change', 0), reverse=True)
            sorted_sectors = sorted(all_sectors, key=lambda x: x.get('change', 0), reverse=True)

            top_gainers = [s for s in sorted_stocks if s.get('change', 0) > 0][:10]
            top_losers = sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:10]

            top_gaining_sectors = [s for s in sorted_sectors if s.get('change', 0) > 0][:5]
            top_falling_sectors = sorted([s for s in sorted_sectors if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:5]
            
            redis_client.set('top_gainers', json.dumps(top_gainers))
            redis_client.set('top_losers', json.dumps(top_losers))
            redis_client.set('top_sectors', json.dumps(top_gaining_sectors))
            redis_client.set('bottom_sectors', json.dumps(top_falling_sectors))

        except Exception as e:
            logger.error(f"Error in process_data_for_dashboard: {e}")

def process_data_for_live_scanner():
    """Tracks top gainers and losers from Nifty 500 stocks daily using Redis for state."""
    eod_calculation_done_today = False
    while True:
        time.sleep(1)
        if not redis_client:
            continue
        try:
            today_str = date.today().isoformat()
            gainers_key = f"live_scanner:gainers:{today_str}"
            losers_key = f"live_scanner:losers:{today_str}"
            eod_gainers_key = f"eod_scanner:gainers:{today_str}"
            eod_losers_key = f"eod_scanner:losers:{today_str}"

            if is_market_open():
                eod_calculation_done_today = False
                live_data_raw = redis_client.get('live_data')
                if not live_data_raw: continue

                live_data = json.loads(live_data_raw)
                nifty500_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY500_STOCKS]
                if not nifty500_live_data: continue

                top_gainer = max(nifty500_live_data, key=lambda x: x.get('change', -99))
                top_loser = min(nifty500_live_data, key=lambda x: x.get('change', 99))
                now_time = datetime.now().strftime('%H:%M:%S')

                if not redis_client.hexists(gainers_key, top_gainer['symbol']):
                    logger.info(f"LIVE SCANNER: New top gainer found: {top_gainer['symbol']}")
                    redis_client.hset(gainers_key, top_gainer['symbol'], json.dumps({'first_seen': now_time, 'change': top_gainer['change']}))
                
                if not redis_client.hexists(losers_key, top_loser['symbol']):
                    logger.info(f"LIVE SCANNER: New top loser found: {top_loser['symbol']}")
                    redis_client.hset(losers_key, top_loser['symbol'], json.dumps({'first_seen': now_time, 'change': top_loser['change']}))

            elif not eod_calculation_done_today:
                logger.info("Market is closed. Running End-of-Day Nifty 500 performance calculation...")
                live_data_raw = redis_client.get('live_data')
                if not live_data_raw: continue
                
                live_data = json.loads(live_data_raw)
                nifty500_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY500_STOCKS]
                
                sorted_stocks = sorted(nifty500_live_data, key=lambda x: x.get('change', 0), reverse=True)
                
                final_top_10_gainers = sorted_stocks[:10]
                final_top_10_losers = sorted(sorted_stocks, key=lambda x: x.get('change', 0))[:10]

                redis_client.set(eod_gainers_key, json.dumps(final_top_10_gainers))
                redis_client.set(eod_losers_key, json.dumps(final_top_10_losers))
                redis_client.expire(eod_gainers_key, 86400)
                redis_client.expire(eod_losers_key, 86400)
                
                eod_calculation_done_today = True
                logger.info("Successfully calculated and cached EOD Nifty 500 performance.")

        except Exception as e:
            logger.error(f"Error in process_data_for_live_scanner: {e}")

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
def on_ticks(ws, ticks):
    """Handle incoming WebSocket ticks and update live data in Redis efficiently."""
    if not redis_client: return

    try:
        # --- FIX: Added the custom serializer to the publish call ---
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
        logger.error(f"Error in on_ticks: {e}")

def on_connect(ws, response, instruments_to_subscribe):
    logger.info("--- WebSocket Connected Successfully ---")
    redis_client.set('websocket_status', 'running')
    ws.subscribe(instruments_to_subscribe)
    ws.set_mode(ws.MODE_FULL, instruments_to_subscribe)
    logger.info(f"Subscribed to {len(instruments_to_subscribe)} instruments.")

def on_close(ws, code, reason):
    logger.info(f"WebSocket Closed: {code} - {reason}")
    redis_client.set('websocket_status', 'stopped')

def start_websocket_thread(account):
    """Start WebSocket client and background processing threads."""
    logger.info("Background WebSocket thread started.")
    
    dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
    live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)
    dashboard_thread.start()
    live_scanner_thread.start()

    retry_delay = 2
    max_delay = 60
    kws = None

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
            
            logger.info("Connecting to Kite Ticker...")
            kws.connect(threaded=False)
            
            retry_delay = 2

        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in {retry_delay} seconds...")
            if kws:
                kws.close(code=1000, reason='reconnecting')
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, max_delay)
