import logging
import threading
import time
import platform # Import the platform module
from kiteconnect import KiteTicker, KiteConnect
from django.conf import settings
from datetime import date

logger = logging.getLogger(__name__)

# Global state for websocket data
ws_state = {
    "lock": threading.Lock(),
    "kws": None,
    "running": False,
    "thread": None,
    "instrument_map": {}, # Maps token to symbol
    "symbol_map": {}, # Maps symbol to token
    "live_data": {}, # Stores {token: {'ltp': x, 'change': y}}
    "prev_closes": {}, # Stores {token: close_price}
    "top_gainers": [],
    "top_losers": [],
    "initial_data_loaded": False,
    "last_processed_date": None,
}

def daily_reset_check():
    """Resets the daily opportunities if the date has changed."""
    today = date.today()
    if ws_state.get('last_processed_date') != today:
        logger.info(f"New day detected. Resetting daily opportunities for {today}.")
        ws_state['last_processed_date'] = today

def fetch_and_prepare_instruments(kite):
    """Fetches all instruments and prepares data for the websocket."""
    logger.info("Fetching instruments and previous day data...")
    try:
        instruments = kite.instruments("NSE")
        stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
        all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
        relevant_instruments = [inst for inst in instruments if
                                f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track]
        quotes = kite.quote([f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments])

        with ws_state['lock']:
            daily_reset_check()
            ws_state['instrument_map'].clear()
            ws_state['symbol_map'].clear()
            ws_state['prev_closes'].clear()

            for inst in relevant_instruments:
                token = inst['instrument_token']
                full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"
                ws_state['instrument_map'][token] = {
                    'symbol': inst['tradingsymbol'],
                    'full_symbol': full_symbol,
                    'is_index': full_symbol in settings.INDEX_SYMBOLS
                }
                ws_state['symbol_map'][full_symbol] = token
                if quotes and full_symbol in quotes and quotes[full_symbol]['ohlc']['close'] > 0:
                    ws_state['prev_closes'][token] = quotes[full_symbol]['ohlc']['close']

        logger.info(f"Prepared {len(ws_state['instrument_map'])} instruments for tracking.")
    except Exception as e:
        logger.error(f"Error in fetch_and_prepare_instruments: {e}", exc_info=True)
        raise

def process_data_loop():
    """A background thread loop to process tick data and find top movers."""
    while ws_state.get('running', False):
        time.sleep(5)
        with ws_state['lock']:
            if not ws_state['live_data']:
                continue

            # Create a list of all individual stocks with their live data
            all_stocks_data = []
            for token, data in ws_state['live_data'].items():
                if not ws_state['instrument_map'][token].get('is_index', False):
                    stock_data = data.copy()
                    stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(data['symbol'], 'N/A')
                    all_stocks_data.append(stock_data)

            if not all_stocks_data:
                continue

            # Sort all stocks by their percentage change
            sorted_stocks = sorted(all_stocks_data, key=lambda x: x.get('change', 0), reverse=True)

            # Update the top gainers and losers lists directly
            ws_state['top_gainers'] = sorted_stocks[:3]
            ws_state['top_losers'] = sorted([s for s in sorted_stocks if s.get('change', 0) < 0],
                                            key=lambda x: x.get('change', 0))[:3]

            if not ws_state['initial_data_loaded']:
                ws_state['initial_data_loaded'] = True
                logger.info("Initial data processing complete. Dashboard is ready.")

            logger.debug(
                f"Updated top stocks. Gainers: {len(ws_state['top_gainers'])}, Losers: {len(ws_state['top_losers'])}")


def on_ticks(ws, ticks):
    with ws_state['lock']:
        for tick in ticks:
            token = tick['instrument_token']
            ltp = tick['last_price']
            if token in ws_state['instrument_map'] and token in ws_state['prev_closes']:
                prev_close = ws_state['prev_closes'][token]
                change = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
                ws_state['live_data'][token] = {
                    'symbol': ws_state['instrument_map'][token]['symbol'],
                    'ltp': ltp,
                    'change': change
                }


def on_connect(ws, response):
    logger.info("--- WebSocket Connected Successfully ---")
    with ws_state['lock']:
        ws_state['running'] = True
        tokens_to_subscribe = list(ws_state['instrument_map'].keys())
        if tokens_to_subscribe:
            logger.info(f"Subscribing to {len(tokens_to_subscribe)} instruments...")
            ws.subscribe(tokens_to_subscribe)
            ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
            logger.info("Subscription successful.")
        else:
            logger.warning("on_connect called, but no instruments to subscribe to.")

        if ws_state.get('thread') is None or not ws_state['thread'].is_alive():
            ws_state['thread'] = threading.Thread(target=process_data_loop, daemon=True)
            ws_state['thread'].start()


def on_close(ws, code, reason):
    logger.info(f"WebSocket Closed: {code} - {reason}")
    with ws_state['lock']:
        ws_state['kws'] = None


def on_error(ws, code, reason):
    logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
    with ws_state['lock']:
        if ws_state.get('kws'):
            ws_state['kws'].close()


def run_websocket_client(api_key, access_token):
    """This function runs in a background thread and handles reconnections."""
    logger.info("Background WebSocket thread started.")

    while True:
        with ws_state['lock']:
            if not ws_state.get('running'):
                break

        try:
            logger.info("Preparing instruments for WebSocket...")
            kite = KiteConnect(api_key=api_key)
            kite.set_access_token(access_token)
            fetch_and_prepare_instruments(kite)

            # Prepare keyword arguments for KiteTicker based on the OS
            ticker_kwargs = {}
            if platform.system() == "Windows":
                ticker_kwargs['disable_signals'] = True

            kws = KiteTicker(api_key, access_token, **ticker_kwargs)

            kws.on_ticks = on_ticks
            kws.on_connect = on_connect
            kws.on_close = on_close
            kws.on_error = on_error

            with ws_state['lock']:
                ws_state['kws'] = kws

            logger.info("Connecting to Kite Ticker...")
            kws.connect(threaded=False)

        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")

        with ws_state['lock']:
            if not ws_state.get('running'):
                break

        time.sleep(10)

    logger.info("WebSocket client loop terminated.")



def start_websocket(api_key, access_token):
    logger.info("--- WebSocket start requested ---")
    with ws_state['lock']:
        if ws_state['running']:
            logger.warning("WebSocket is already running.")
            return

        # Reset flags for new connection
        ws_state['running'] = True
        ws_state['initial_data_loaded'] = False

        thread = threading.Thread(
            target=run_websocket_client,
            args=(api_key, access_token),
            daemon=True
        )
        thread.start()
        ws_state['thread'] = thread
        logger.info("WebSocket background thread initiated.")


def stop_websocket():
    logger.info("--- WebSocket stop requested ---")
    with ws_state['lock']:
        if not ws_state.get('running'):
            logger.warning("Stop requested but WebSocket is not running.")
            return

        ws_state['running'] = False
        if ws_state.get('kws'):
            logger.info("Closing WebSocket connection...")
            ws_state['kws'].close(1000, "User requested stop")

        ws_state['kws'] = None
        ws_state['thread'] = None
        ws_state['initial_data_loaded'] = False
        logger.info("WebSocket state has been reset.")
