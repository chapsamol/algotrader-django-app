# import logging
# import threading
# import time
# from kiteconnect import KiteTicker, KiteConnect
# from django.conf import settings
# from datetime import date
#
# logger = logging.getLogger(__name__)
#
# # Global state for websocket data
# ws_state = {
#     "lock": threading.Lock(),
#     "kws": None,
#     "running": False,
#     "thread": None,
#     "instrument_map": {},  # Maps token to symbol
#     "symbol_map": {},  # Maps symbol to token
#     "live_data": {},  # Stores {token: {'ltp': x, 'change': y}}
#     "prev_closes": {},  # Stores {token: close_price}
#     "daily_opportunities": set(),  # Stores stock symbols ('INFY', 'RELIANCE') that appeared as top movers
#     "last_processed_date": None,
#     "top_gainers": [],
#     "top_losers": [],
#     "initial_data_loaded": False,  # New flag
# }
#
#
# def daily_reset_check():
#     """Resets the daily opportunities if the date has changed."""
#     today = date.today()
#     if ws_state['last_processed_date'] != today:
#         logger.info(f"New day detected. Resetting daily opportunities for {today}.")
#         ws_state['daily_opportunities'].clear()
#         ws_state['last_processed_date'] = today
#
#
# def fetch_and_prepare_instruments(kite):
#     """Fetches all instruments and prepares data for the websocket."""
#     logger.info("Fetching instruments and previous day data...")
#     try:
#         instruments = kite.instruments("NSE")
#         stock_symbols = list(settings.STOCK_INDEX_MAPPING.keys())
#         all_symbols_to_track = settings.INDEX_SYMBOLS + [f"NSE:{s}" for s in stock_symbols]
#         relevant_instruments = [inst for inst in instruments if
#                                 f"{inst['exchange']}:{inst['tradingsymbol']}" in all_symbols_to_track]
#         quotes = kite.quote([f"{inst['exchange']}:{inst['tradingsymbol']}" for inst in relevant_instruments])
#
#         with ws_state['lock']:
#             daily_reset_check()  # Perform daily reset
#             ws_state['instrument_map'].clear()
#             ws_state['symbol_map'].clear()
#             ws_state['prev_closes'].clear()
#
#             for inst in relevant_instruments:
#                 token = inst['instrument_token']
#                 full_symbol = f"{inst['exchange']}:{inst['tradingsymbol']}"
#                 ws_state['instrument_map'][token] = {
#                     'symbol': inst['tradingsymbol'],
#                     'full_symbol': full_symbol,
#                     'is_index': full_symbol in settings.INDEX_SYMBOLS
#                 }
#                 ws_state['symbol_map'][full_symbol] = token
#                 if quotes and full_symbol in quotes and quotes[full_symbol]['ohlc']['close'] > 0:
#                     ws_state['prev_closes'][token] = quotes[full_symbol]['ohlc']['close']
#
#         logger.info(f"Prepared {len(ws_state['instrument_map'])} instruments for tracking.")
#     except Exception as e:
#         logger.error(f"Error in fetch_and_prepare_instruments: {e}", exc_info=True)
#         raise  # Re-raise the exception to be caught by the caller
#
#
# def process_data_loop():
#     """A background thread loop to process tick data into meaningful insights."""
#     while ws_state.get('running', False):
#         time.sleep(5)
#         with ws_state['lock']:
#             if not ws_state['live_data']:
#                 continue
#
#             # 1. Discover new opportunities from top 3 sectors
#             sector_performance = {}
#             sector_stock_count = {}
#             for stock_symbol, index_symbol in settings.STOCK_INDEX_MAPPING.items():
#                 full_stock_symbol = f"NSE:{stock_symbol}"
#                 if full_stock_symbol in ws_state['symbol_map']:
#                     token = ws_state['symbol_map'][full_stock_symbol]
#                     if token in ws_state['live_data']:
#                         change = ws_state['live_data'][token].get('change', 0)
#                         if index_symbol not in sector_performance:
#                             sector_performance[index_symbol] = 0
#                             sector_stock_count[index_symbol] = 0
#                         sector_performance[index_symbol] += change
#                         sector_stock_count[index_symbol] += 1
#
#             sector_avg_performance = {
#                 sec: perf / sector_stock_count[sec]
#                 for sec, perf in sector_performance.items() if sector_stock_count.get(sec, 0) > 0
#             }
#
#             sorted_sectors = sorted(sector_avg_performance.items(), key=lambda item: item[1], reverse=True)
#             top_gaining_sectors = sorted_sectors[:3]
#             top_losing_sectors = sorted(sector_avg_performance.items(), key=lambda item: item[1])[:3]
#
#             def find_and_add_top_stock(index_symbol, is_gainer):
#                 stocks_in_sector = [s for s, i in settings.STOCK_INDEX_MAPPING.items() if i == index_symbol]
#                 stock_data_list = []
#                 for stock_symbol in stocks_in_sector:
#                     full_stock_symbol = f"NSE:{stock_symbol}"
#                     if full_stock_symbol in ws_state['symbol_map']:
#                         token = ws_state['symbol_map'][full_stock_symbol]
#                         if token in ws_state['live_data']:
#                             stock_data_list.append(ws_state['live_data'][token])
#
#                 if stock_data_list:
#                     valid_stocks = [s for s in stock_data_list if s.get('change') is not None]
#                     if valid_stocks:
#                         top_stock = sorted(valid_stocks, key=lambda x: x.get('change', 0), reverse=is_gainer)[0]
#                         ws_state['daily_opportunities'].add(top_stock['symbol'])
#
#             for sec, _ in top_gaining_sectors:
#                 find_and_add_top_stock(sec, True)
#             for sec, _ in top_losing_sectors:
#                 find_and_add_top_stock(sec, False)
#
#             # 2. Build the display lists from all daily opportunities
#             gainers_list = []
#             losers_list = []
#             for stock_symbol in ws_state['daily_opportunities']:
#                 full_stock_symbol = f"NSE:{stock_symbol}"
#                 if full_stock_symbol in ws_state['symbol_map']:
#                     token = ws_state['symbol_map'][full_stock_symbol]
#                     if token in ws_state['live_data']:
#                         stock_data = ws_state['live_data'][token]
#                         stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(stock_symbol, 'N/A')
#                         if stock_data.get('change', 0) > 0:
#                             gainers_list.append(stock_data)
#                         else:
#                             losers_list.append(stock_data)
#
#             # 3. Sort and update the final state
#             ws_state['top_gainers'] = sorted(gainers_list, key=lambda x: x.get('change', 0), reverse=True)
#             ws_state['top_losers'] = sorted(losers_list, key=lambda x: x.get('change', 0))
#
#             # Set flag that initial data is ready
#             if not ws_state['initial_data_loaded']:
#                 ws_state['initial_data_loaded'] = True
#                 logger.info("Initial data processing complete. Dashboard is ready.")
#
#             logger.debug(f"Daily opportunities: {len(ws_state['daily_opportunities'])}")
#
#
# def on_ticks(ws, ticks):
#     with ws_state['lock']:
#         for tick in ticks:
#             token = tick['instrument_token']
#             ltp = tick['last_price']
#             if token in ws_state['instrument_map'] and token in ws_state['prev_closes']:
#                 prev_close = ws_state['prev_closes'][token]
#                 change = ((ltp - prev_close) / prev_close) * 100 if prev_close else 0
#                 ws_state['live_data'][token] = {
#                     'symbol': ws_state['instrument_map'][token]['symbol'],
#                     'ltp': ltp,
#                     'change': change
#                 }
#
#
# def on_connect(ws, response):
#     logger.info("--- WebSocket Connected Successfully ---")
#     with ws_state['lock']:
#         ws_state['running'] = True
#         tokens_to_subscribe = list(ws_state['instrument_map'].keys())
#         if tokens_to_subscribe:
#             logger.info(f"Subscribing to {len(tokens_to_subscribe)} instruments...")
#             ws.subscribe(tokens_to_subscribe)
#             ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
#             logger.info("Subscription successful.")
#         else:
#             logger.warning("on_connect called, but no instruments to subscribe to.")
#
#         if ws_state.get('thread') is None or not ws_state['thread'].is_alive():
#             ws_state['thread'] = threading.Thread(target=process_data_loop, daemon=True)
#             ws_state['thread'].start()
#
#
# def on_close(ws, code, reason):
#     logger.info(f"WebSocket Closed: {code} - {reason}")
#     with ws_state['lock']:
#         ws_state['running'] = False
#         ws_state['thread'] = None
#
#
# def on_error(ws, code, reason):
#     logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
#     stop_websocket()
#
#
# def run_websocket_client(api_key, access_token):
#     """This function runs in a background thread."""
#     logger.info("Background thread started for WebSocket.")
#
#     while True:  # Keep trying to connect
#         with ws_state['lock']:
#             if not ws_state.get('running', True):  # Check if stop was requested
#                 break
#         try:
#             kite = KiteConnect(api_key=api_key)
#             kite.set_access_token(access_token)
#             fetch_and_prepare_instruments(kite)
#
#             kws = KiteTicker(api_key, access_token)
#             kws.on_ticks = on_ticks
#             kws.on_connect = on_connect
#             kws.on_close = on_close
#             kws.on_error = on_error
#
#             with ws_state['lock']:
#                 ws_state['kws'] = kws
#
#             logger.info("Connecting to Kite Ticker...")
#             kws.connect()
#             logger.info("Kite Ticker connection loop has ended.")
#
#         except Exception as e:
#             logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")
#             time.sleep(10)
#
#     logger.info("WebSocket client loop terminated.")
#
#
# def start_websocket(api_key, access_token):
#     logger.info("--- WebSocket start requested ---")
#     with ws_state['lock']:
#         if ws_state['running']:
#             logger.warning("WebSocket is already running.")
#             return
#
#         # Reset flags for new connection
#         ws_state['running'] = True
#         ws_state['initial_data_loaded'] = False
#
#         thread = threading.Thread(
#             target=run_websocket_client,
#             args=(api_key, access_token),
#             daemon=True
#         )
#         thread.start()
#         ws_state['thread'] = thread
#         logger.info("WebSocket background thread initiated.")
#
#
# def stop_websocket():
#     logger.info("--- WebSocket stop requested ---")
#     with ws_state['lock']:
#         if ws_state.get('kws') and ws_state.get('running'):
#             logger.info("Closing WebSocket connection...")
#             ws_state['kws'].close(1000, "User requested stop")
#
#         ws_state['running'] = False
#         ws_state['kws'] = None
#         ws_state['thread'] = None
#         ws_state['initial_data_loaded'] = False
#         logger.info("WebSocket state has been reset.")

import logging
import threading
import time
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
    "instrument_map": {},  # Maps token to symbol
    "symbol_map": {},  # Maps symbol to token
    "live_data": {},  # Stores {token: {'ltp': x, 'change': y}}
    "prev_closes": {},  # Stores {token: close_price}
    "daily_opportunities": set(),  # Stores stock symbols ('INFY', 'RELIANCE') that appeared as top movers
    "last_processed_date": None,
    "top_gainers": [],
    "top_losers": [],
    "initial_data_loaded": False,  # New flag
}


def daily_reset_check():
    """Resets the daily opportunities if the date has changed."""
    today = date.today()
    if ws_state['last_processed_date'] != today:
        logger.info(f"New day detected. Resetting daily opportunities for {today}.")
        ws_state['daily_opportunities'].clear()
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
            daily_reset_check()  # Perform daily reset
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
        raise  # Re-raise the exception to be caught by the caller


def process_data_loop():
    """A background thread loop to process tick data into meaningful insights."""
    while ws_state.get('running', False):
        time.sleep(5)
        with ws_state['lock']:
            if not ws_state['live_data']:
                continue

            # 1. Discover new opportunities from top 3 sectors
            sector_performance = {}
            sector_stock_count = {}
            for stock_symbol, index_symbol in settings.STOCK_INDEX_MAPPING.items():
                full_stock_symbol = f"NSE:{stock_symbol}"
                if full_stock_symbol in ws_state['symbol_map']:
                    token = ws_state['symbol_map'][full_stock_symbol]
                    if token in ws_state['live_data']:
                        change = ws_state['live_data'][token].get('change', 0)
                        if index_symbol not in sector_performance:
                            sector_performance[index_symbol] = 0
                            sector_stock_count[index_symbol] = 0
                        sector_performance[index_symbol] += change
                        sector_stock_count[index_symbol] += 1

            sector_avg_performance = {
                sec: perf / sector_stock_count[sec]
                for sec, perf in sector_performance.items() if sector_stock_count.get(sec, 0) > 0
            }

            sorted_sectors = sorted(sector_avg_performance.items(), key=lambda item: item[1], reverse=True)
            top_gaining_sectors = sorted_sectors[:3]
            top_losing_sectors = sorted(sector_avg_performance.items(), key=lambda item: item[1])[:3]

            def find_and_add_top_stock(index_symbol, is_gainer):
                stocks_in_sector = [s for s, i in settings.STOCK_INDEX_MAPPING.items() if i == index_symbol]
                stock_data_list = []
                for stock_symbol in stocks_in_sector:
                    full_stock_symbol = f"NSE:{stock_symbol}"
                    if full_stock_symbol in ws_state['symbol_map']:
                        token = ws_state['symbol_map'][full_stock_symbol]
                        if token in ws_state['live_data']:
                            stock_data_list.append(ws_state['live_data'][token])

                if stock_data_list:
                    valid_stocks = [s for s in stock_data_list if s.get('change') is not None]
                    if valid_stocks:
                        top_stock = sorted(valid_stocks, key=lambda x: x.get('change', 0), reverse=is_gainer)[0]
                        ws_state['daily_opportunities'].add(top_stock['symbol'])

            for sec, _ in top_gaining_sectors:
                find_and_add_top_stock(sec, True)
            for sec, _ in top_losing_sectors:
                find_and_add_top_stock(sec, False)

            # 2. Build the display lists from all daily opportunities
            gainers_list = []
            losers_list = []
            for stock_symbol in ws_state['daily_opportunities']:
                full_stock_symbol = f"NSE:{stock_symbol}"
                if full_stock_symbol in ws_state['symbol_map']:
                    token = ws_state['symbol_map'][full_stock_symbol]
                    if token in ws_state['live_data']:
                        stock_data = ws_state['live_data'][token]
                        stock_data['sector'] = settings.STOCK_INDEX_MAPPING.get(stock_symbol, 'N/A')
                        if stock_data.get('change', 0) > 0:
                            gainers_list.append(stock_data)
                        else:
                            losers_list.append(stock_data)

            # 3. Sort and update the final state
            ws_state['top_gainers'] = sorted(gainers_list, key=lambda x: x.get('change', 0), reverse=True)
            ws_state['top_losers'] = sorted(losers_list, key=lambda x: x.get('change', 0))

            # Set flag that initial data is ready
            if not ws_state['initial_data_loaded']:
                ws_state['initial_data_loaded'] = True
                logger.info("Initial data processing complete. Dashboard is ready.")

            logger.debug(f"Daily opportunities: {len(ws_state['daily_opportunities'])}")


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
        ws_state['kws'] = None  # The instance is now closed


def on_error(ws, code, reason):
    logger.error(f"WebSocket error. Code: {code}, Reason: {reason}")
    # The run_websocket_client loop will handle this
    with ws_state['lock']:
        if ws_state.get('kws'):
            ws_state['kws'].close()  # Ensure it's closed before retry


def run_websocket_client(api_key, access_token):
    """This function runs in a background thread and handles reconnections."""
    logger.info("Background WebSocket thread started.")

    while True:
        with ws_state['lock']:
            if not ws_state.get('running'):
                break  # Exit if stop was requested

        try:
            logger.info("Preparing instruments for WebSocket...")
            kite = KiteConnect(api_key=api_key)
            kite.set_access_token(access_token)
            fetch_and_prepare_instruments(kite)

            kws = KiteTicker(api_key, access_token, disable_signals=True)
            kws.on_ticks = on_ticks
            kws.on_connect = on_connect
            kws.on_close = on_close
            kws.on_error = on_error

            with ws_state['lock']:
                ws_state['kws'] = kws

            logger.info("Connecting to Kite Ticker...")
            kws.connect(threaded=False)  # Blocking call

        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}. Retrying in 10 seconds...")

        with ws_state['lock']:
            if not ws_state.get('running'):
                break  # Check again before sleeping

        time.sleep(10)  # Wait before retrying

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

        ws_state['running'] = False  # Signal the loop to stop
        if ws_state.get('kws'):
            logger.info("Closing WebSocket connection...")
            ws_state['kws'].close(1000, "User requested stop")

        ws_state['kws'] = None
        ws_state['thread'] = None
        ws_state['initial_data_loaded'] = False
        logger.info("WebSocket state has been reset.")