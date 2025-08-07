import logging
import threading
import time
import json
import redis
from datetime import date, datetime
from kiteconnect import KiteTicker
from django.conf import settings
from trading.utils import get_redis_connection, get_kite

# --- Logger and Redis Client Initialization ---
logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- In-Memory State for Live Scanner ---
# Note: This state is specific to this process. If you run multiple instances
# of this script, each will have its own independent live scanner state.
# For a shared state, this would need to be moved into Redis.
live_scanner_state = {
    "gainers_of_the_day": [],
    "losers_of_the_day": [],
    "last_reset_date": None,
}

def json_datetime_serializer(obj):
    """JSON serializer for datetime objects."""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")

def fetch_and_prepare_instruments(kite):
    """
    Fetches all relevant NSE instruments, gets their initial quote data,
    and stores the prepared maps and live data into Redis for consumption
    by the trading engine.
    """
    try:
        logger.info("Fetching and preparing instruments...")
        instruments = kite.instruments("NSE")
        
        # Define the symbols we care about from settings
        index_symbols_set = set(settings.INDEX_SYMBOLS)
        stock_symbols_set = set(settings.STOCK_INDEX_MAPPING.keys())
        
        instrument_map = {}
        live_data = {}
        instrument_tokens_to_subscribe = []

        # Filter for relevant instruments (stocks and indices)
        for inst in instruments:
            is_stock = inst['tradingsymbol'] in stock_symbols_set and inst['segment'] == 'NSE'
            is_index = inst['tradingsymbol'] in index_symbols_set and inst['segment'] == 'NSE'

            if is_stock or is_index:
                token = inst['instrument_token']
                full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"
                
                instrument_map[str(token)] = {
                    'symbol': inst['tradingsymbol'],
                    'full_symbol': full_symbol,
                    'is_index': is_index
                }
                instrument_tokens_to_subscribe.append(token)

        # Batch-fetch initial quotes for all relevant symbols
        logger.info(f"Fetching initial quotes for {len(instrument_map)} instruments...")
        full_symbol_list = [v['full_symbol'] for v in instrument_map.values()]
        quotes = kite.quote(full_symbol_list) or {}

        # Populate the initial live_data structure
        for token, instrument_details in instrument_map.items():
            full_symbol = instrument_details['full_symbol']
            if full_symbol in quotes:
                q = quotes[full_symbol]
                ohlc = q.get('ohlc', {})
                prev_close = ohlc.get('close', 0)
                ltp = q.get('last_price', 0)
                change = ((ltp - prev_close) / prev_close * 100) if prev_close else 0

                live_data[token] = {
                    'symbol': instrument_details['symbol'],
                    'ltp': ltp,
                    'change': change,
                    'day_high': ohlc.get('high', 0),
                    'day_low': ohlc.get('low', 0),
                    'prev_close': prev_close,
                    'sector': instrument_details['symbol'] if instrument_details['is_index'] else settings.STOCK_INDEX_MAPPING.get(instrument_details['symbol'], 'N/A')
                }

        # Store the prepared data in Redis
        pipe = redis_client.pipeline()
        pipe.set('instrument_map', json.dumps(instrument_map))
        pipe.set('live_data', json.dumps(live_data))
        pipe.execute()
        
        logger.info(f"Successfully prepared {len(instrument_map)} instruments in Redis.")
        return instrument_tokens_to_subscribe

    except Exception as e:
        logger.error(f"Error in fetch_and_prepare_instruments: {e}", exc_info=True)
        return []

def process_data_for_dashboard():
    """
    Periodically reads the main `live_data` from Redis, processes it to
    generate ranked lists (top gainers, losers, sectors), and stores them
    back into Redis for the trading engine.
    """
    while True:
        try:
            live_data_raw = redis_client.get('live_data')
            instrument_map_raw = redis_client.get('instrument_map')
            if not live_data_raw or not instrument_map_raw:
                time.sleep(1) # Wait if data isn't ready
                continue

            live_data = json.loads(live_data_raw)
            instrument_map = json.loads(instrument_map_raw)

            all_stocks_data = []
            sector_data_list = []

            # Separate stocks from indices using the instrument_map
            for token, data in live_data.items():
                instrument_info = instrument_map.get(str(token))
                if not instrument_info:
                    continue

                if instrument_info.get('is_index'):
                    sector_data_list.append(data)
                else:
                    all_stocks_data.append(data)

            pipe = redis_client.pipeline()

            # Process and store top/bottom stocks
            if all_stocks_data:
                sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
                pipe.set('top_gainers', json.dumps(sorted_stocks[:20])) # Store top 20 for more options
                pipe.set('top_losers', json.dumps(sorted_stocks[-20:][::-1])) # Store bottom 20 losers

            # Process and store top/bottom sectors
            if sector_data_list:
                sorted_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
                pipe.set('top_sectors', json.dumps(sorted_sectors[:5]))
                pipe.set('bottom_sectors', json.dumps(sorted_sectors[-5:][::-1]))

            pipe.set('initial_data_loaded', 'true')
            pipe.execute()

        except Exception as e:
            logger.error(f"Error in process_data_for_dashboard: {e}", exc_info=True)
        
        time.sleep(0.5) # Update dashboard data every half second

def process_data_for_live_scanner():
    """
    Tracks the daily top gainer and loser from the Nifty 50 stocks
    and stores the historical leaderboard in Redis.
    """
    while True:
        try:
            today = date.today()
            if live_scanner_state.get("last_reset_date") != today:
                logger.info("LIVE SCANNER: New day detected. Resetting leaderboard.")
                live_scanner_state["gainers_of_the_day"] = []
                live_scanner_state["losers_of_the_day"] = []
                live_scanner_state["last_reset_date"] = today

            live_data_raw = redis_client.get('live_data')
            if not live_data_raw:
                time.sleep(1)
                continue

            live_data = json.loads(live_data_raw)
            nifty50_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY50_STOCKS]
            if not nifty50_live_data:
                time.sleep(1)
                continue

            # Find the current top gainer and loser
            top_gainer = max(nifty50_live_data, key=lambda x: x.get('change', -999))
            top_loser = min(nifty50_live_data, key=lambda x: x.get('change', 999))
            now_time = datetime.now().strftime('%H:%M:%S')

            # Update gainer leaderboard
            gainer_found = False
            for g in live_scanner_state["gainers_of_the_day"]:
                if g['symbol'] == top_gainer['symbol']:
                    g['change'] = top_gainer['change'] # Update existing entry
                    gainer_found = True
                    break
            if not gainer_found: # Add new gainer
                live_scanner_state["gainers_of_the_day"].append({
                    'symbol': top_gainer['symbol'], 'change': top_gainer['change'], 'first_seen': now_time
                })

            # Update loser leaderboard
            loser_found = False
            for l in live_scanner_state["losers_of_the_day"]:
                if l['symbol'] == top_loser['symbol']:
                    l['change'] = top_loser['change'] # Update existing entry
                    loser_found = True
                    break
            if not loser_found: # Add new loser
                live_scanner_state["losers_of_the_day"].append({
                    'symbol': top_loser['symbol'], 'change': top_loser['change'], 'first_seen': now_time
                })

            # Store the results in Redis
            result = {
                'gainers': sorted(live_scanner_state["gainers_of_the_day"], key=lambda x: x['first_seen']),
                'losers' : sorted(live_scanner_state["losers_of_the_day"],  key=lambda x: x['first_seen'])
            }
            redis_client.set('live_scanner_results', json.dumps(result))

        except Exception as e:
            logger.error(f"Error in process_data_for_live_scanner: {e}", exc_info=True)
        
        time.sleep(1) # Update scanner data every second

def on_ticks(ws, ticks):
    """
    Callback function to handle incoming WebSocket ticks.
    It publishes ticks to a Redis channel and updates the main `live_data` key.
    """
    try:
        # Publish ticks to the channel for the real-time trading engine
        redis_client.publish('ticks_channel', json.dumps(ticks, default=json_datetime_serializer))
        
        # Update the main live_data store
        live_data_raw = redis_client.get('live_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}
        if not live_data: return

        for tick in ticks:
            token = str(tick['instrument_token'])
            if token in live_data:
                prev_close = live_data[token]['prev_close']
                ltp = tick['last_price']
                live_data[token]['ltp'] = ltp
                live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0

                if 'ohlc' in tick:
                    live_data[token]['day_high'] = tick['ohlc']['high']
                    live_data[token]['day_low']  = tick['ohlc']['low']

        redis_client.set('live_data', json.dumps(live_data))
    except Exception as e:
        logger.error(f"Error in on_ticks: {e}", exc_info=True)

def on_connect(ws, response, instruments_to_subscribe):
    """Callback on successful WebSocket connection."""
    logger.info("--- WebSocket Connected Successfully ---")
    redis_client.set('websocket_status', 'running')
    ws.subscribe(instruments_to_subscribe)
    ws.set_mode(ws.MODE_FULL, instruments_to_subscribe)
    logger.info(f"Subscribed to {len(instruments_to_subscribe)} instruments.")

def on_close(ws, code, reason):
    """Callback on WebSocket connection close."""
    logger.warning(f"WebSocket Closed: {code} - {reason}")
    redis_client.set('websocket_status', 'stopped')

def on_error(ws, code, reason):
    """Callback on WebSocket error."""
    logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
    redis_client.set('websocket_status', 'error')

def start_websocket_thread(account):
    """
    Main function to start the WebSocket and background processing threads.
    This function will run in a loop to ensure reconnection on failure.
    """
    logger.info("Initializing background WebSocket thread...")
    
    # Start the data processing threads
    dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
    live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)
    dashboard_thread.start()
    live_scanner_thread.start()

    while True:
        try:
            kite = get_kite(account)
            if not kite:
                raise RuntimeError("Could not initialize KiteConnect. Check API credentials and connection.")

            # Fetch instruments and get the list of tokens to subscribe to
            instrument_tokens = fetch_and_prepare_instruments(kite)
            if not instrument_tokens:
                logger.warning("No instruments found to subscribe. Retrying in 10s...")
                time.sleep(10)
                continue

            # Initialize KiteTicker with the primary account's credentials
            kws = KiteTicker(account.api_key, account.access_token)
            
            # Assign callbacks
            kws.on_ticks = on_ticks
            kws.on_connect = lambda ws, resp: on_connect(ws, resp, instrument_tokens)
            kws.on_close = on_close
            kws.on_error = on_error

            logger.info("Connecting to KiteTicker WebSocket...")
            kws.connect(threaded=True)
            
            # Keep the main thread alive while the WebSocket runs in the background.
            # The on_close callback will handle the state change, and the outer
            # loop will attempt to reconnect.
            while kws.is_connected():
                time.sleep(1)

        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in 10s…", exc_info=True)
            redis_client.set('websocket_status', 'error')
            time.sleep(10)
