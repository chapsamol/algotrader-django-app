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

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
def process_data_for_dashboard():
    """Periodically process live data to update dashboard metrics."""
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
                instrument_info = instrument_map.get(token)
                if not instrument_info:
                    continue
                if instrument_info.get('is_index'):
                    sector_data_list.append(data)
                else:
                    stock_data = data.copy()
                    stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
                    all_stocks_data.append(stock_data)
            with redis_client.pipeline() as pipe:
                if all_stocks_data:
                    sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
                    pipe.set('dashboard_top_gainers', json.dumps(sorted_stocks[:10]))
                    pipe.set('dashboard_top_losers', json.dumps(sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:10]))
                if sector_data_list:
                    sorted_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
                    pipe.set('dashboard_top_sectors', json.dumps(sorted_sectors[:5]))
                    pipe.set('dashboard_bottom_sectors', json.dumps(sorted([s for s in sorted_sectors if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:5]))
                pipe.set('initial_data_loaded', 'true')
                pipe.execute()
            logger.debug("Dashboard data updated.")
        except Exception as e:
            logger.error(f"Error in process_data_for_dashboard: {e}")
            time.sleep(5)

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
def process_data_for_live_scanner():
    """Track top gainers and losers from Nifty 50 stocks daily."""
    scanner_state_key = "live_scanner_state"
    while True:
        time.sleep(1)
        if not redis_client:
            continue
        try:
            today = date.today()
            state_raw = redis_client.get(scanner_state_key)
            state = json.loads(state_raw) if state_raw else {"gainers_of_the_day": [], "losers_of_the_day": [], "last_reset_date": None}
            if state["last_reset_date"] != str(today):
                logger.info("LIVE SCANNER: New day. Resetting leaderboard.")
                state = {"gainers_of_the_day": [], "losers_of_the_day": [], "last_reset_date": str(today)}
            live_data_raw = redis_client.get('live_data')
            if not live_data_raw:
                continue
            live_data = json.loads(live_data_raw)
            nifty50_live_data = [data for data in live_data.values() if data['symbol'] in settings.NIFTY50_STOCKS]
            if not nifty50_live_data:
                continue
            sorted_stocks = sorted(nifty50_live_data, key=lambda x: x.get('change', 0), reverse=True)
            top_gainers = sorted_stocks[:5]  # Track top 5 gainers
            top_losers = sorted_stocks[-5:]  # Track top 5 losers
            now_time = datetime.now().strftime('%H:%M:%S')
            for gainer in top_gainers:
                if not any(g['symbol'] == gainer['symbol'] for g in state["gainers_of_the_day"]):
                    logger.info(f"LIVE SCANNER: New top gainer found: {gainer['symbol']}")
                    state["gainers_of_the_day"].append({'symbol': gainer['symbol'], 'change': gainer['change'], 'first_seen': now_time})
            for loser in top_losers:
                if not any(l['symbol'] == loser['symbol'] for l in state["losers_of_the_day"]):
                    logger.info(f"LIVE SCANNER: New top loser found: {loser['symbol']}")
                    state["losers_of_the_day"].append({'symbol': loser['symbol'], 'change': loser['change'], 'first_seen': now_time})
            state["gainers_of_the_day"] = [
                {'symbol': g['symbol'], 'change': next((x['change'] for x in top_gainers if x['symbol'] == g['symbol']), g['change']), 'first_seen': g['first_seen']}
                for g in state["gainers_of_the_day"] if g['symbol'] in [x['symbol'] for x in top_gainers]
            ]
            state["losers_of_the_day"] = [
                {'symbol': l['symbol'], 'change': next((x['change'] for x in top_losers if x['symbol'] == l['symbol']), l['change']), 'first_seen': l['first_seen']}
                for l in state["losers_of_the_day"] if l['symbol'] in [x['symbol'] for x in top_losers]
            ]
            result = {
                'gainers': sorted(state["gainers_of_the_day"], key=lambda x: x['first_seen']),
                'losers': sorted(state["losers_of_the_day"], key=lambda x: x['first_seen'])
            }
            with redis_client.pipeline() as pipe:
                pipe.set(scanner_state_key, json.dumps(state))
                pipe.set('live_scanner_results', json.dumps(result))
                pipe.execute()
        except Exception as e:
            logger.error(f"Error in process_data_for_live_scanner: {e}")
            time.sleep(1)

def on_ticks(ws, ticks, kite):
    """Handle incoming WebSocket ticks and update live data in Redis, including trading data."""
    if not redis_client:
        return

    try:
        instrument_map_raw = redis_client.get('instrument_map')
        if not instrument_map_raw:
            logger.error("Instrument map not available in Redis.")
            return
        instrument_map = json.loads(instrument_map_raw)
        live_data_raw = redis_client.get('live_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}

        # Update live_data with each tick
        for tick in ticks:
            token = str(tick['instrument_token'])
            ltp = tick['last_price']
            if token not in live_data and token in instrument_map:
                full_symbol = instrument_map[token]['full_symbol']
                try:
                    quote = kite.quote(full_symbol)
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
                except Exception as e:
                    logger.warning(f"Failed to fetch initial quote for {full_symbol}: {e}")
                    continue
            elif token in live_data:
                prev_close = live_data[token]['prev_close']
                live_data[token]['ltp'] = ltp
                live_data[token]['change'] = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
                if 'ohlc' in tick:
                    live_data[token]['day_high'] = max(live_data[token].get('day_high', ltp), tick['ohlc']['high'])
                    live_data[token]['day_low'] = min(live_data[token].get('day_low', ltp), tick['ohlc']['low'])

        # Batch update live_data and trading data
        all_stocks_data = [data for data in live_data.values() if not instrument_map.get(token, {}).get('is_index', False) for token in live_data]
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

        with redis_client.pipeline() as pipe:
            pipe.set('live_data', json.dumps(live_data))
            if all_stocks_data:
                sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)
                pipe.set('top_gainers', json.dumps(sorted_stocks[:10]))
                pipe.set('top_losers', json.dumps(sorted([s for s in sorted_stocks if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:10]))
            if sector_data_list:
                sorted_sectors = sorted(sector_data_list, key=lambda x: x.get('change', 0), reverse=True)
                pipe.set('top_sectors', json.dumps(sorted_sectors[:5]))
                pipe.set('bottom_sectors', json.dumps(sorted([s for s in sorted_sectors if s.get('change', 0) < 0], key=lambda x: x.get('change', 0))[:5]))
            pipe.publish('ticks_channel', json.dumps(ticks, default=json_datetime_serializer))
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
            kws = KiteTicker(account.api_key, account.access_token, ssl_context=ssl.create_default_context())
            kws.on_ticks = lambda ws, ticks: on_ticks(ws, ticks, kite)  # Pass kite to on_ticks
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
            time.sleep(10)
        finally:
            if 'kws' in locals():
                kws.close()  # Clean up on failure