import logging
import threading
import time
import json
import redis
from datetime import date, datetime
from kiteconnect import KiteTicker, KiteConnect
from django.conf import settings
from trading.utils import get_redis_connection, get_kite
from tenacity import retry, stop_after_attempt, wait_exponential
import pkg_resources

# Initialize logger and Redis client
logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# Check kiteconnect version
kiteconnect_version = pkg_resources.get_distribution("kiteconnect").version
logger.info(f"Using kiteconnect version {kiteconnect_version}")

# State for Live Scanner
live_scanner_state = {
    "gainers_of_the_day": [],  # List of dictionaries for top gainers
    "losers_of_the_day": [],   # List of dictionaries for top losers
    "last_reset_date": None,   # Date of last reset
}

def json_datetime_serializer(obj):
    """JSON serializer for objects not serializable by default json code."""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
def fetch_and_prepare_instruments(kite):
    """Fetch and prepare instrument data, including F&O status, storing it in Redis."""
    if not redis_client:
        logger.error("Redis client not available. Skipping instrument preparation.")
        raise Exception("Redis client not available.")

    logger.info("Fetching instruments, initial OHLC, F&O status, and circuit limits...")
    try:
        # Fetch NSE and NFO instruments
        nse_instruments = kite.instruments("NSE")
        nfo_instruments = kite.instruments("NFO")
        fno_symbols = {inst['name'] for inst in nfo_instruments if inst['instrument_type'] in ['FUT', 'CE', 'PE']}

        # Build symbol sets
        inst_types = {"EQ", "INDICES", "INDEX"}
        index_full_symbols = {f"NSE:{idx}" for idx in settings.INDEX_SYMBOLS}
        stock_full_symbols = {f"NSE:{sym}" for sym in settings.STOCK_INDEX_MAPPING.keys()}
        all_symbols_to_track = index_full_symbols.union(stock_full_symbols)

        # Filter relevant instruments
        relevant_instruments = [
            inst for inst in nse_instruments
            if inst.get('instrument_type') in inst_types
               and f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track
        ]

        # Batch-fetch quotes
        full_symbol_list = [f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments]
        quotes = {}
        try:
            quotes = kite.quote(full_symbol_list) or {}
            logger.info(f"Fetched quotes for {len(quotes)} symbols")
        except Exception as e:
            logger.error(f"Error fetching quotes: {e}", exc_info=True)

        circuit_limits = {}
        instrument_map = {}
        live_data = {}

        for inst in relevant_instruments:
            token = str(inst['instrument_token'])
            full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"
            is_index = full_symbol in index_full_symbols

            instrument_map[token] = {
                'symbol': inst['tradingsymbol'],
                'full_symbol': full_symbol,
                'is_index': is_index
            }

            if inst['instrument_type'] == 'EQ':
                circuit_limits[inst['tradingsymbol']] = {
                    'upper': inst.get('upper_circuit_limit', float('inf')),
                    'lower': inst.get('lower_circuit_limit', -float('inf'))
                }

            if full_symbol in quotes:
                quote_data = quotes[full_symbol]
                ohlc = quote_data.get('ohlc', {})
                prev_close = ohlc.get('close', 0)
                ltp = quote_data.get('last_price', 0)
                change = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0

                live_data[token] = {
                    'symbol': inst['tradingsymbol'],
                    'ltp': ltp,
                    'change': change,
                    'day_high': ohlc.get('high', 0),
                    'day_low': ohlc.get('low', 0),
                    'prev_close': prev_close,
                    'is_fno': inst['tradingsymbol'] in fno_symbols,
                    'sector': inst['tradingsymbol'] if is_index else settings.STOCK_INDEX_MAPPING.get(inst['tradingsymbol'], 'N/A'),
                    'is_index': is_index
                }

        # Store in Redis using pipeline
        pipe = redis_client.pipeline()
        pipe.set('instrument_map', json.dumps(instrument_map))
        pipe.set('live_data', json.dumps(live_data))
        pipe.set('circuit_limits', json.dumps(circuit_limits))
        pipe.execute()
        logger.info(f"Prepared and stored {len(instrument_map)} instruments in Redis (indices: {len(index_full_symbols)}, stocks: {len(stock_full_symbols)})")
        return instrument_map
    except Exception as e:
        logger.error(f"Error in fetch_and_prepare_instruments: {e}", exc_info=True)
        raise

def process_data_for_dashboard():
    """Periodically process live data to update dashboard metrics."""
    while True:
        time.sleep(5)
        if not redis_client:
            logger.warning("Redis client not available")
            continue

        try:
            live_data_raw = redis_client.get('live_data')
            instrument_map_raw = redis_client.get('instrument_map')
            if not live_data_raw or not instrument_map_raw:
                logger.warning("Missing live_data or instrument_map in Redis")
                continue

            live_data = json.loads(live_data_raw)
            instrument_map = json.loads(instrument_map_raw)

            all_stocks_data = []
            sector_data_list = []

            for token, data in live_data.items():
                instrument_info = instrument_map.get(str(token))
                if not instrument_info:
                    continue

                if instrument_info.get('is_index'):
                    sector_data_list.append(data)
                else:
                    stock_data = data.copy()
                    stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
                    all_stocks_data.append(stock_data)

            if all_stocks_data:
                sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
                redis_client.set('top_gainers', json.dumps(sorted_stocks[:10]))
                redis_client.set('top_losers', json.dumps(
                    sorted([s for s in sorted_stocks if s.get('change', 0) < 0], 
                           key=lambda x: x.get('change', 0))[:10]
                ))

            if sector_data_list:
                sorted_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
                redis_client.set('top_sectors', json.dumps(sorted_sectors[:5]))
                redis_client.set('bottom_sectors', json.dumps(
                    sorted([s for s in sorted_sectors if s.get('change', 0) < 0], 
                           key=lambda x: x.get('change', 0))[:5]
                ))

            redis_client.set('initial_data_loaded', 'true')
            logger.debug(f"Updated dashboard data: {len(all_stocks_data)} stocks, {len(sector_data_list)} sectors")
        except Exception as e:
            logger.error(f"Error in process_data_for_dashboard: {e}", exc_info=True)

def process_data_for_live_scanner():
    """Track top gainers and losers from Nifty 50 stocks daily."""
    while True:
        time.sleep(1)
        if not redis_client:
            logger.warning("Redis client not available")
            continue

        try:
            today = date.today()
            today_str = today.isoformat()
            gainers_key = f"live_scanner:gainers:{today_str}"
            losers_key = f"live_scanner:losers:{today_str}"

            if live_scanner_state["last_reset_date"] != today:
                logger.info("LIVE SCANNER: New day. Resetting leaderboard.")
                live_scanner_state["gainers_of_the_day"] = []
                live_scanner_state["losers_of_the_day"] = []
                live_scanner_state["last_reset_date"] = today
                redis_client.delete(gainers_key, losers_key)

            live_data_raw = redis_client.get('live_data')
            if not live_data_raw:
                logger.warning("No live_data available for live scanner")
                continue

            live_data = json.loads(live_data_raw)
            nifty50_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY50_STOCKS]
            if not nifty50_live_data:
                logger.warning("No Nifty 50 data available")
                continue

            top_gainer = max(nifty50_live_data, key=lambda x: x.get('change', -99))
            top_loser = min(nifty50_live_data, key=lambda x: x.get('change', 99))
            now_time = datetime.now().strftime('%H:%M:%S')

            if not any(g['symbol'] == top_gainer['symbol'] for g in live_scanner_state["gainers_of_the_day"]):
                logger.info(f"LIVE SCANNER: New top gainer found: {top_gainer['symbol']}")
                live_scanner_state["gainers_of_the_day"].append({
                    'symbol': top_gainer['symbol'],
                    'change': top_gainer['change'],
                    'first_seen': now_time
                })
                redis_client.hset(gainers_key, top_gainer['symbol'], json.dumps({
                    'first_seen': now_time,
                    'change': top_gainer['change']
                }))

            if not any(l['symbol'] == top_loser['symbol'] for l in live_scanner_state["losers_of_the_day"]):
                logger.info(f"LIVE SCANNER: New top loser found: {top_loser['symbol']}")
                live_scanner_state["losers_of_the_day"].append({
                    'symbol': top_loser['symbol'],
                    'change': top_loser['change'],
                    'first_seen': now_time
                })
                redis_client.hset(losers_key, top_loser['symbol'], json.dumps({
                    'first_seen': now_time,
                    'change': top_loser['change']
                }))

            for g in live_scanner_state["gainers_of_the_day"]:
                if g['symbol'] == top_gainer['symbol']:
                    g['change'] = top_gainer['change']
                    redis_client.hset(gainers_key, g['symbol'], json.dumps({
                        'first_seen': g['first_seen'],
                        'change': g['change']
                    }))

            for l in live_scanner_state["losers_of_the_day"]:
                if l['symbol'] == top_loser['symbol']:
                    l['change'] = top_loser['change']
                    redis_client.hset(losers_key, l['symbol'], json.dumps({
                        'first_seen': l['first_seen'],
                        'change': l['change']
                    }))

            result = {
                'gainers': sorted(live_scanner_state["gainers_of_the_day"], key=lambda x: x['first_seen']),
                'losers': sorted(live_scanner_state["losers_of_the_day"], key=lambda x: x['first_seen'])
            }
            redis_client.set('live_scanner_results', json.dumps(result))
            logger.debug("Updated live scanner results")
        except Exception as e:
            logger.error(f"Error in process_data_for_live_scanner: {e}", exc_info=True)

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
def on_ticks(ws, ticks):
    """Handle incoming WebSocket ticks and update live data in Redis efficiently."""
    if not redis_client:
        logger.error("Redis client not available in on_ticks")
        return

    try:
        logger.info(f"Publishing {len(ticks)} ticks to ticks_channel")
        redis_client.publish('ticks_channel', json.dumps(ticks, default=json_datetime_serializer))
        
        pipe = redis_client.pipeline()
        live_data_raw = redis_client.get('live_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}

        for tick in ticks:
            token = str(tick['instrument_token'])
            if token not in live_data:
                continue

            ltp = tick['last_price']
            prev_close = live_data[token]['prev_close']
            live_data[token]['ltp'] = ltp
            live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
            if 'ohlc' in tick:
                live_data[token]['day_high'] = tick['ohlc']['high']
                live_data[token]['day_low'] = tick['ohlc']['low']

        pipe.set('live_data', json.dumps(live_data))
        pipe.execute()
        logger.debug("Updated live_data in Redis")
    except Exception as e:
        logger.error(f"Error in on_ticks: {e}", exc_info=True)

def on_connect(ws, response, instruments_to_subscribe):
    """Handle WebSocket connection and subscribe to instruments in batches."""
    logger.info("WebSocket Connected Successfully")
    redis_client.set('websocket_status', 'running')
    
    batch_size = 100
    for i in range(0, len(instruments_to_subscribe), batch_size):
        batch = instruments_to_subscribe[i:i + batch_size]
        ws.subscribe(batch)
        ws.set_mode(ws.MODE_FULL, batch)
        logger.info(f"Subscribed to {len(batch)} instruments in batch {i//batch_size + 1}")
        time.sleep(0.01)  # Delay to avoid overwhelming server
    logger.info(f"Total subscribed to {len(instruments_to_subscribe)} instruments")

def on_close(ws, code, reason):
    """Handle WebSocket closure."""
    logger.info(f"WebSocket Closed: {code} - {reason}")
    redis_client.set('websocket_status', 'stopped')

def on_error(ws, code, reason):
    """Handle WebSocket errors."""
    logger.error(f"WebSocket error: {code} - {reason}")
    redis_client.set('websocket_status', f'error: {reason}')

def fallback_data_update(account):
    """Periodically refresh live_data via REST API if WebSocket is down."""
    while True:
        time.sleep(60)
        if redis_client.get('websocket_status') != b'running':
            logger.warning("WebSocket not running, refreshing live_data via REST API")
            try:
                kite = get_kite(account)
                instrument_map_raw = redis_client.get('instrument_map')
                if not instrument_map_raw:
                    logger.warning("No instrument_map for fallback update")
                    continue
                instrument_map = json.loads(instrument_map_raw)
                full_symbol_list = [data['full_symbol'] for data in instrument_map.values()]
                
                quotes = kite.quote(full_symbol_list) or {}
                live_data_raw = redis_client.get('live_data')
                live_data = json.loads(live_data_raw) if live_data_raw else {}
                
                for token, data in instrument_map.items():
                    full_symbol = data['full_symbol']
                    if full_symbol in quotes:
                        q = quotes[full_symbol]
                        ohlc = q.get('ohlc', {})
                        prev_close = ohlc.get('close', 0)
                        ltp = q.get('last_price', 0)
                        live_data[token] = {
                            'symbol': data['symbol'],
                            'ltp': ltp,
                            'change': ((ltp - prev_close) / prev_close) * 100 if prev_close else 0,
                            'day_high': ohlc.get('high', 0),
                            'day_low': ohlc.get('low', 0),
                            'prev_close': prev_close,
                            'is_fno': live_data.get(token, {}).get('is_fno', False),
                            'sector': live_data.get(token, {}).get('sector', 'N/A'),
                            'is_index': data['is_index']
                        }
                
                redis_client.set('live_data', json.dumps(live_data))
                logger.info("Refreshed live_data via REST API")
            except Exception as e:
                logger.error(f"Error in fallback_data_update: {e}", exc_info=True)

@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=2, min=5, max=30))
def start_websocket_thread(account):
    """Start WebSocket client and background processing threads."""
    logger.info(f"Starting WebSocket for account {account.id} ({account.user.username})")
    
    dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
    live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)
    fallback_thread = threading.Thread(target=fallback_data_update, args=(account,), daemon=True)
    dashboard_thread.start()
    live_scanner_thread.start()
    fallback_thread.start()
    logger.info("Started dashboard, live scanner, and fallback threads")

    while True:
        try:
            logger.info("Preparing instruments for WebSocket...")
            kite = get_kite(account)
            if not kite:
                raise RuntimeError("Could not initialize KiteConnect")

            instrument_map = fetch_and_prepare_instruments(kite)
            if not instrument_map:
                raise RuntimeError("Failed to prepare instruments")
            
            instrument_tokens = [int(token) for token in instrument_map.keys()]
            logger.info(f"Attempting to subscribe to {len(instrument_tokens)} instrument tokens")

            kws = KiteTicker(
                api_key=account.api_key,
                access_token=account.access_token,
                reconnect=True,
                reconnect_max_tries=10,
                reconnect_max_delay=30
            )
            kws.on_ticks = on_ticks
            kws.on_connect = lambda ws, resp: on_connect(ws, resp, instrument_tokens)
            kws.on_close = on_close
            kws.on_error = on_error

            logger.info("Connecting to KiteTicker with timeout=10s...")
            kws.connect(threaded=True, timeout=10)
            logger.info("KiteTicker is running in a background thread")

            while kws.is_connected():
                time.sleep(60)
        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...", exc_info=True)
            redis_client.set('websocket_status', f'error: {str(e)}')
            time.sleep(10)