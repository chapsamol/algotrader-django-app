# algotrader/trading/websockets.py
import logging
import threading
import time
import json
import pytz
from datetime import date, datetime, time as dt_time
from kiteconnect import KiteTicker
from django.conf import settings
from trading.utils import get_redis_connection, get_kite
from trading.models import Account # FIX: Import the Account model
from tenacity import retry, stop_after_attempt, wait_exponential

# --- Basic Setup ---
logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Global state to ensure only one WebSocket instance is created ---
WEBSOCKET_INSTANCE = None
WEBSOCKET_LOCK = threading.Lock()

# --- Helper Functions ---

def json_datetime_serializer(obj):
    """JSON serializer for objects not serializable by default json code."""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")

def is_market_open():
    """
    Checks if the current time is within Indian market hours (9:15 AM to 3:30 PM)
    on a weekday.
    """
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    market_open = dt_time(9, 15)
    market_close = dt_time(15, 30)
    # Monday is 0 and Sunday is 6
    return market_open <= now.time() <= market_close and now.weekday() < 5

# --- Data Preparation ---

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
def fetch_and_prepare_instruments(kite):
    """
    Fetches and prepares instrument data for stocks and indices, enriches it with
    sector and F&O info, and stores it in Redis. This is a critical startup step.
    """
    if not redis_client:
        logger.error("WEBSOCKET: Redis client not available for instrument preparation.")
        raise ConnectionError("Redis client not available.")

    logger.info("WEBSOCKET: Fetching instruments, initial OHLC, F&O status, and circuit limits...")

    # 1. Fetch all necessary instrument lists from Kite
    nse_instruments = kite.instruments("NSE")
    nfo_instruments = kite.instruments("NFO")
    # Create a set of symbols that are traded in the F&O segment for quick lookups
    fno_symbols = {inst['name'] for inst in nfo_instruments if inst['instrument_type'] in ['FUT', 'CE', 'PE']}

    # 2. Build a master list of all symbols to track from settings.py
    # This subscribes to all stocks needed by any part of the app (dashboard, scanner, algo)
    all_stock_symbols = set(settings.STOCK_INDEX_MAPPING.keys()) | set(settings.NIFTY500_STOCKS)
    all_index_symbols = set(settings.INDEX_SYMBOLS)

    # 3. Prepare data dictionaries to be populated
    instrument_map = {}
    live_data = {}
    circuit_limits = {}
    full_symbol_list_for_quote = []

    # 4. Iterate through all NSE instruments to find the ones we need
    for inst in nse_instruments:
        symbol = inst['tradingsymbol']
        # The Kite API can use 'INDICES' or 'INDEX' for the instrument type.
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

            # Only stocks have circuit limits
            if is_stock_to_track:
                circuit_limits[symbol] = {
                    'upper': inst.get('upper_circuit_limit', float('inf')),
                    'lower': inst.get('lower_circuit_limit', 0.0)
                }

    # 5. Fetch initial prices in a single batch call and enrich the data
    logger.info(f"WEBSOCKET: Fetching initial quotes for {len(full_symbol_list_for_quote)} instruments.")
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

    # 6. Save everything to Redis for other services to use
    pipe = redis_client.pipeline()
    pipe.set('instrument_map', json.dumps(instrument_map))
    pipe.set('live_data', json.dumps(live_data))
    pipe.set('circuit_limits', json.dumps(circuit_limits))
    pipe.execute()
    
    logger.info(f"WEBSOCKET: Successfully prepared and stored {len(instrument_map)} instruments in Redis.")
    return instrument_map

# --- Background Processing Threads ---

def process_data_for_dashboard():
    """
    Continuously processes live data for the dashboard and algotrader watchlist.
    This runs in a separate thread and ONLY considers stocks from STOCK_INDEX_MAPPING.
    """
    while True:
        time.sleep(2)  # Update dashboard data every 2 seconds
        if not redis_client:
            continue
        
        try:
            if is_market_open():
                live_data_raw = redis_client.get('live_data')
                if not live_data_raw:
                    continue

                live_data = json.loads(live_data_raw)
                
                # Filter stocks to only include those with an index mapping for the dashboard/algotrader
                mapped_symbols = set(settings.STOCK_INDEX_MAPPING.keys())
                dashboard_stocks = [
                    data for data in live_data.values() 
                    if not data.get('is_index') and data['symbol'] in mapped_symbols
                ]
                all_sectors = [data for data in live_data.values() if data.get('is_index')]

                sorted_stocks = sorted(dashboard_stocks, key=lambda x: x.get('change', 0), reverse=True)
                sorted_sectors = sorted(all_sectors, key=lambda x: x.get('change', 0), reverse=True)

                top_gainers = [s for s in sorted_stocks if s.get('change', 0) > 0][:10]
                top_losers = sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:10]

                top_gaining_sectors = [s for s in sorted_sectors if s.get('change', 0) > 0][:5]
                top_falling_sectors = sorted([s for s in sorted_sectors if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:5]
                
                pipe = redis_client.pipeline()
                
                if top_gainers:
                    pipe.set('top_gainers', json.dumps(top_gainers))
                if top_losers:
                    pipe.set('top_losers', json.dumps(top_losers))
                if top_gaining_sectors:
                    pipe.set('top_sectors', json.dumps(top_gaining_sectors))
                if top_falling_sectors:
                    pipe.set('bottom_sectors', json.dumps(top_falling_sectors))
                
                if len(pipe):
                    pipe.execute()

        except Exception as e:
            logger.error(f"WEBSOCKET: Error in process_data_for_dashboard: {e}", exc_info=True)

def process_data_for_live_scanner():
    """
    Tracks top gainers and losers from Nifty 500 stocks daily using Redis for state.
    Also calculates final end-of-day performance. This runs in a separate thread.
    """
    eod_calculation_done_today = False
    while True:
        time.sleep(1) # Check every second
        if not redis_client:
            continue

        try:
            today_str = date.today().isoformat()
            gainers_key = f"live_scanner:gainers:{today_str}"
            losers_key = f"live_scanner:losers:{today_str}"
            eod_gainers_key = f"eod_scanner:gainers:{today_str}"
            eod_losers_key = f"eod_scanner:losers:{today_str}"

            if is_market_open():
                eod_calculation_done_today = False # Reset EOD flag when market opens
                live_data_raw = redis_client.get('live_data')
                if not live_data_raw: continue

                live_data = json.loads(live_data_raw)
                # FIX: Use NIFTY500_STOCKS for the live scanner
                scanner_stocks = [
                    data for data in live_data.values() 
                    if not data.get('is_index') and data['symbol'] in settings.NIFTY500_STOCKS
                ]
                if not scanner_stocks: continue

                top_gainer = max(scanner_stocks, key=lambda x: x.get('change', -999))
                top_loser = min(scanner_stocks, key=lambda x: x.get('change', 999))
                now_time = datetime.now().strftime('%H:%M:%S')

                if not redis_client.hexists(gainers_key, top_gainer['symbol']):
                    logger.info(f"LIVE SCANNER: New top gainer found: {top_gainer['symbol']}")
                    redis_client.hset(gainers_key, top_gainer['symbol'], json.dumps({'first_seen': now_time, 'change': top_gainer['change']}))
                
                if not redis_client.hexists(losers_key, top_loser['symbol']):
                    logger.info(f"LIVE SCANNER: New top loser found: {top_loser['symbol']}")
                    redis_client.hset(losers_key, top_loser['symbol'], json.dumps({'first_seen': now_time, 'change': top_loser['change']}))

            elif not eod_calculation_done_today:
                logger.info("WEBSOCKET: Market is closed. Running End-of-Day performance calculation...")
                live_data_raw = redis_client.get('live_data')
                if not live_data_raw: continue
                
                live_data = json.loads(live_data_raw)
                scanner_stocks = [
                    data for data in live_data.values() 
                    if not data.get('is_index') and data['symbol'] in settings.NIFTY500_STOCKS
                ]
                
                sorted_stocks = sorted(scanner_stocks, key=lambda x: x.get('change', 0), reverse=True)
                
                final_top_10_gainers = sorted_stocks[:10]
                final_top_10_losers = sorted(sorted_stocks, key=lambda x: x.get('change', 0))[:10]

                pipe = redis_client.pipeline()
                pipe.set(eod_gainers_key, json.dumps(final_top_10_gainers), ex=86400)
                pipe.set(eod_losers_key, json.dumps(final_top_10_losers), ex=86400)
                pipe.execute()
                
                eod_calculation_done_today = True
                logger.info("WEBSOCKET: Successfully calculated and cached EOD performance.")

        except Exception as e:
            logger.error(f"WEBSOCKET: Error in process_data_for_live_scanner: {e}", exc_info=True)

# --- Kite Ticker Callbacks ---

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.5, min=1, max=5))
def on_ticks(ws, ticks):
    """
    Handles incoming WebSocket ticks, publishes them to a Redis channel for the
    trading bot, and updates the main live_data object in Redis.
    """
    if not redis_client: return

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
        logger.error(f"WEBSOCKET: Error in on_ticks: {e}", exc_info=True)
        raise

def on_connect(ws, response, instruments_to_subscribe):
    """Callback on successful WebSocket connection."""
    logger.info("--- WebSocket Connected Successfully ---")
    redis_client.set('websocket_status', 'running')

    batch_size = 400
    for i in range(0, len(instruments_to_subscribe), batch_size):
        batch = instruments_to_subscribe[i:i + batch_size]
        ws.subscribe(batch)
        ws.set_mode(ws.MODE_FULL, batch)
        logger.info(f"WEBSOCKET: Subscribed to batch {i//batch_size + 1} with {len(batch)} instruments.")
        time.sleep(0.5)

def on_close(ws, code, reason):
    """Callback on WebSocket closure."""
    global WEBSOCKET_INSTANCE
    logger.warning(f"WebSocket Closed: {code} - {reason}")
    redis_client.set('websocket_status', 'stopped')
    # FIX: Reset the global instance on close to allow reconnection
    with WEBSOCKET_LOCK:
        WEBSOCKET_INSTANCE = None

def on_error(ws, code, reason):
    """Callback on WebSocket error."""
    logger.error(f"WebSocket Error: {code} - {reason}")
    redis_client.set('websocket_status', 'error')

# --- Main Orchestration ---

def start_websocket_thread(account):
    """
    Starts and manages a SINGLE, SHARED WebSocket client.
    Uses a lock to prevent multiple connections from being created.
    The 'account' parameter is only used to start the process, but the
    connection itself will use a dedicated master account.
    """
    global WEBSOCKET_INSTANCE
    with WEBSOCKET_LOCK:
        if WEBSOCKET_INSTANCE is not None and WEBSOCKET_INSTANCE.is_connected():
            logger.info("WEBSOCKET: A shared connection is already running. Skipping new instance creation.")
            return

        logger.info("WEBSOCKET: No active connection found. Attempting to start a new shared instance.")
        
        # Start background data processors only once
        if not any(t.name == 'dashboard_processor' for t in threading.enumerate()):
            dashboard_thread = threading.Thread(target=process_data_for_dashboard, name='dashboard_processor', daemon=True)
            dashboard_thread.start()
            logger.info("WEBSOCKET: Started dashboard processing thread.")

        if not any(t.name == 'scanner_processor' for t in threading.enumerate()):
            live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, name='scanner_processor', daemon=True)
            live_scanner_thread.start()
            logger.info("WEBSOCKET: Started live scanner processing thread.")

    # Main reconnection loop is now managed in a separate thread to not block
    def connection_manager():
        global WEBSOCKET_INSTANCE
        while True:
            try:
                with WEBSOCKET_LOCK:
                    # Check again inside the loop in case another thread started it
                    if WEBSOCKET_INSTANCE is not None and WEBSOCKET_INSTANCE.is_connected():
                        time.sleep(10) # Connection is fine, check again in 10s
                        continue

                if not is_market_open():
                    logger.info("WEBSOCKET: Market is closed. Waiting for market to open...")
                    redis_client.set('websocket_status', 'market_closed')
                    time.sleep(60)
                    continue
                
                # FIX: Fetch the master/superuser account directly to ensure a valid token is used.
                master_account = None
                try:
                    master_account = Account.objects.filter(
                        user__is_superuser=True, 
                        access_token__isnull=False
                    ).exclude(access_token__exact='').first()
                    
                    if not master_account:
                        logger.error("WEBSOCKET: No active superuser account found with a valid access token. Cannot start WebSocket. Waiting...")
                        time.sleep(60)
                        continue
                except Exception as e:
                    logger.error(f"WEBSOCKET: Error fetching master account from DB: {e}. Retrying...")
                    time.sleep(15)
                    continue

                kite = get_kite(master_account)
                if not kite:
                    raise ConnectionError("Could not initialize KiteConnect client for WebSocket using master account.")

                instrument_map = fetch_and_prepare_instruments(kite)
                if not instrument_map:
                    raise ValueError("Failed to prepare instruments, cannot subscribe.")
                    
                instruments_to_subscribe = [int(token) for token in instrument_map.keys()]
                
                kws = KiteTicker(master_account.api_key, master_account.access_token)
                kws.on_ticks = on_ticks
                kws.on_connect = lambda ws, response: on_connect(ws, response, instruments_to_subscribe)
                kws.on_close = on_close
                kws.on_error = on_error
                
                with WEBSOCKET_LOCK:
                    WEBSOCKET_INSTANCE = kws
                
                logger.info(f"WEBSOCKET: Connecting to Kite Ticker using master account: {master_account.user.username}...")
                kws.connect(threaded=True)
                redis_client.set('websocket_status', 'connecting')
                
                while kws.is_connected():
                    if not is_market_open():
                        logger.info("WEBSOCKET: Market has closed. Disconnecting.")
                        kws.close(code=1000, reason='Market Closed')
                        break
                    time.sleep(10)

                logger.warning("WEBSOCKET: Detected disconnection.")

            except Exception as e:
                logger.error(f"WEBSOCKET: Connection manager failed: {e}. Retrying in 15 seconds...")
                with WEBSOCKET_LOCK:
                    if WEBSOCKET_INSTANCE:
                        WEBSOCKET_INSTANCE.close(code=1000, reason='reconnecting')
                    WEBSOCKET_INSTANCE = None
                redis_client.set('websocket_status', 'error')
                time.sleep(15)

    # Start the connection manager only once
    if not any(t.name == 'connection_manager' for t in threading.enumerate()):
        manager_thread = threading.Thread(target=connection_manager, name='connection_manager', daemon=True)
        manager_thread.start()
        logger.info("WEBSOCKET: Started the master connection manager thread.")
