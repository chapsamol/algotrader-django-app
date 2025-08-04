import logging
import threading
import time
import json
import redis
import ssl
from datetime import date, datetime
from kiteconnect import KiteTicker, KiteConnect
from django.conf import settings
from trading.utils import get_redis_connection, get_kite
from tenacity import retry, stop_after_attempt, wait_exponential

# Initialize logger and Redis client
logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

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
    """Fetch and prepare instrument data, storing it in Redis."""
    if not redis_client:
        logger.error("Redis client not available. Skipping instrument preparation.")
        return

    logger.info("Fetching instruments and initial OHLC data...")
    try:
        instruments = kite.instruments("NSE")
        circuit_limits = {
            inst['tradingsymbol']: {
                'upper': inst.get('upper_circuit_limit', float('inf')),
                'lower': inst.get('lower_circuit_limit', -float('inf'))
            }
            for inst in instruments if inst['instrument_type'] == 'EQ'
        }
        stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
        all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
        relevant_instruments = [
            inst for inst in instruments 
            if f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track
        ]
        quotes = kite.quote([f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments])

        instrument_map = {}
        live_data = {}

        for inst in relevant_instruments:
            token = str(inst['instrument_token'])
            full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"

            instrument_map[token] = {
                'symbol': inst['tradingsymbol'],
                'full_symbol': full_symbol,
                'is_index': full_symbol in settings.INDEX_SYMBOLS
            }

            if quotes and full_symbol in quotes:
                quote_data = quotes[full_symbol]
                prev_close = quote_data['ohlc']['close']
                ltp = quote_data['last_price']
                change = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0

                live_data[token] = {
                    'symbol': inst['tradingsymbol'],
                    'ltp': ltp,
                    'change': change,
                    'day_high': quote_data['ohlc']['high'],
                    'day_low': quote_data['ohlc']['low'],
                    'prev_close': prev_close,
                    'sector': settings.STOCK_INDEX_MAPPING.get(inst['tradingsymbol'], 'N/A')
                }

        with redis_client.pipeline() as pipe:
            pipe.set('instrument_map', json.dumps(instrument_map))
            pipe.set('live_data', json.dumps(live_data))
            pipe.set('circuit_limits', json.dumps(circuit_limits))
            pipe.execute()
        logger.info(f"Prepared and stored {len(instrument_map)} instruments in Redis with sector data.")
    except Exception as e:
        logger.error(f"Error in fetch_and_prepare_instruments: {e}", exc_info=True)
        raise

def process_data_for_dashboard():
    """Periodically process live data to update dashboard metrics (less frequent than trading data)."""
    while True:
        time.sleep(5)
        if not redis_client:
            continue

        try:
            live_data_raw = redis_client.get('live_data')
            instrument_map_raw = redis_client.get('instrument_map')
            if not live_data_raw or not instrument_map_raw:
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
                with redis_client.pipeline() as pipe:
                    pipe.set('dashboard_top_gainers', json.dumps(sorted_stocks[:10]))
                    pipe.set('dashboard_top_losers', json.dumps(sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:10]))
                    pipe.execute()

            if sector_data_list:
                sorted_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
                with redis_client.pipeline() as pipe:
                    pipe.set('dashboard_top_sectors', json.dumps(sorted_sectors[:5]))
                    pipe.set('dashboard_bottom_sectors', json.dumps(sorted([s for s in sorted_sectors if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:5]))
                    pipe.execute()

            redis_client.set('initial_data_loaded', 'true')
            logger.debug(f"Dashboard data updated. Top gainers: {len(sorted_stocks[:10])}, Top losers: {len([s for s in sorted_stocks if s.get('change', 0) < 0][:10])}")
        except Exception as e:
            logger.error(f"Error in process_data_for_dashboard: {e}")

def process_data_for_live_scanner():
    """Track top gainers and losers from Nifty 50 stocks daily."""
    while True:
        time.sleep(1)
        if not redis_client:
            continue

        try:
            today = date.today()
            if live_scanner_state["last_reset_date"] != today:
                logger.info("LIVE SCANNER: New day. Resetting leaderboard.")
                live_scanner_state["gainers_of_the_day"] = []
                live_scanner_state["losers_of_the_day"] = []
                live_scanner_state["last_reset_date"] = today

            live_data_raw = redis_client.get('live_data')
            if not live_data_raw:
                continue

            live_data = json.loads(live_data_raw)
            nifty50_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY50_STOCKS]
            if not nifty50_live_data:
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

            if not any(l['symbol'] == top_loser['symbol'] for l in live_scanner_state["losers_of_the_day"]):
                logger.info(f"LIVE SCANNER: New top loser found: {top_loser['symbol']}")
                live_scanner_state["losers_of_the_day"].append({
                    'symbol': top_loser['symbol'],
                    'change': top_loser['change'],
                    'first_seen': now_time
                })

            for gainer in live_scanner_state["gainers_of_the_day"]:
                if gainer['symbol'] == top_gainer['symbol']:
                    gainer['change'] = top_gainer['change']

            for loser in live_scanner_state["losers_of_the_day"]:
                if loser['symbol'] == top_loser['symbol']:
                    loser['change'] = top_loser['change']

            result = {
                'gainers': sorted(live_scanner_state["gainers_of_the_day"], key=lambda x: x['first_seen']),
                'losers': sorted(live_scanner_state["losers_of_the_day"], key=lambda x: x['first_seen'])
            }
            redis_client.set('live_scanner_results', json.dumps(result))
        except Exception as e:
            logger.error(f"Error in process_data_for_live_scanner: {e}")

def on_ticks(ws, ticks):
    """Handle incoming WebSocket ticks and update live data in Redis, including trading data."""
    global instrument_map
    if not redis_client:
        return

    try:
        instrument_map_raw = redis_client.get('instrument_map')
        instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

        redis_client.publish('ticks_channel', json.dumps(ticks, default=json_datetime_serializer))
        live_data_raw = redis_client.get('live_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}

        # Update live_data with each tick
        for tick in ticks:
            token = str(tick['instrument_token'])
            ltp = tick['last_price']
            if token not in live_data and instrument_map.get(token):
                # Initialize with initial data if not present
                full_symbol = instrument_map[token]['full_symbol']
                quote = kite.quote(full_symbol) if 'kite' in globals() else {}
                if full_symbol in quote:
                    prev_close = quote[full_symbol]['ohlc']['close']
                    live_data[token] = {
                        'symbol': instrument_map[token]['symbol'],
                        'ltp': ltp,
                        'change': ((ltp - prev_close) / prev_close) * 100 if prev_close else 0,
                        'day_high': quote[full_symbol]['ohlc']['high'],
                        'day_low': quote[full_symbol]['ohlc']['low'],
                        'prev_close': prev_close,
                        'sector': settings.STOCK_INDEX_MAPPING.get(instrument_map[token]['symbol'], 'N/A')
                    }
            elif token in live_data:
                logger.debug(f"Token {token} - Symbol: {live_data[token]['symbol']}, Sector: {live_data[token]['sector']}")
                prev_close = live_data[token]['prev_close']
                live_data[token]['ltp'] = ltp
                live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
                if 'ohlc' in tick:
                    live_data[token]['day_high'] = max(live_data[token].get('day_high', ltp), tick['ohlc']['high'])
                    live_data[token]['day_low'] = min(live_data[token].get('day_low', ltp), tick['ohlc']['low'])

        # Batch update live_data
        if live_data:
            with redis_client.pipeline() as pipe:
                pipe.set('live_data', json.dumps(live_data))
                pipe.execute()

            def on_ticks(ws, ticks):
    # ... existing code ...
    # Real-time trading data updates
    all_stocks_data = [data for data in live_data.values() if not instrument_map.get(str(token), {}).get('is_index', False)]
    if all_stocks_data:
        sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
        with redis_client.pipeline() as pipe:
            pipe.set('top_gainers', json.dumps(sorted_stocks[:10]))
            pipe.set('top_losers', json.dumps(sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:10]))
            pipe.execute()

    # Sector data (for trading filters) - Use only index sectors or aggregated stock sectors
    sector_data_list = []
    sector_aggregation = {}
    for data in live_data.values():
        if data.get('sector') and data.get('sector') != 'N/A':
            sector = data['sector']
            if sector not in sector_aggregation:
                sector_aggregation[sector] = {'sector': sector, 'change': 0, 'count': 0}
            sector_aggregation[sector]['change'] += data.get('change', 0)
            sector_aggregation[sector]['count'] += 1
    sector_data_list = [{'sector': s, 'change': d['change'] / d['count']} for s, d in sector_aggregation.items()]
    
    if sector_data_list:
        sorted_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
        with redis_client.pipeline() as pipe:
            pipe.set('top_sectors', json.dumps(sorted_sectors[:5]))
            pipe.set('bottom_sectors', json.dumps(sorted([s for s in sorted_sectors if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:5]))
            pipe.execute()

    logger.debug(f"Processed {len(ticks)} ticks, updated live_data and trading data with {len(live_data)} entries.")
    except Exception as e:
        logger.error(f"Error in on_ticks: {e}")

def on_connect(ws, response, instruments_to_subscribe):
    """Handle WebSocket connection and subscribe to instruments."""
    logger.info("--- WebSocket Connected Successfully ---")
    if not redis_client:
        return

    redis_client.set('websocket_status', 'running')
    ws.subscribe(instruments_to_subscribe)
    ws.set_mode(ws.MODE_FULL, instruments_to_subscribe)
    logger.info(f"Subscribed to {len(instruments_to_subscribe)} instruments.")

def on_close(ws, code, reason):
    """Handle WebSocket closure."""
    logger.info(f"WebSocket Closed: {code} - {reason}")
    if redis_client:
        redis_client.set('websocket_status', 'stopped')

def on_error(ws, code, reason):
    """Handle WebSocket errors."""
    logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
    if redis_client:
        redis_client.set('websocket_status', 'error')

@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=10))
def start_websocket_thread(account):
    """Start WebSocket client and background processing threads."""
    logger.info("Background WebSocket thread started.")
    
    dashboard_thread = threading.Thread(target=process_data_for_dashboard, daemon=True)
    live_scanner_thread = threading.Thread(target=process_data_for_live_scanner, daemon=True)
    dashboard_thread.start()
    live_scanner_thread.start()

    while True:
        try:
            logger.info("Preparing instruments for WebSocket...")
            kite = get_kite(account)
            if not kite:
                raise Exception("Could not initialize KiteConnect from account object.")

            all_instruments = kite.instruments("NSE")
            stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
            all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
            instrument_tokens = [
                inst['instrument_token'] for inst in all_instruments 
                if f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track
            ]

            fetch_and_prepare_instruments(kite)
            global instrument_map
            instrument_map_raw = redis_client.get('instrument_map')
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
            kws = KiteTicker(account.api_key, account.access_token)
            kws.on_ticks = on_ticks
            kws.on_connect = lambda ws, response: on_connect(ws, response, instrument_tokens)
            kws.on_close = on_close
            kws.on_error = on_error

            logger.info("Connecting to Kite Ticker...")
            kws.connect(threaded=True)
            logger.info("KiteTicker is running in a background thread.")

            while kws.is_connected():
                time.sleep(60)
        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying...")
            if redis_client:
                redis_client.set('websocket_status', 'error')
            time.sleep(10)  # Backoff after retries

