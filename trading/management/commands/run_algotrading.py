
# # =============================================================================
# # trading/management/commands/run_algotrading.py  model 1
# # =============================================================================
# import logging
# import threading
# import time
# import json
# import redis
# import ssl
# import math
# import pytz
# from datetime import date, datetime, time as dt_time
# from django.core.management.base import BaseCommand
# from django.contrib.auth.models import User
# from trading.models import Account, AlgoTrade
# from trading.utils import get_kite
# from kiteconnect import KiteConnect
# from django.conf import settings
# from django.utils import timezone

# logger = logging.getLogger(__name__)
# # from trading.utils import get_redis_connection

# # redis_client = get_redis_connection()

# try:
#     redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
#     redis_client.ping()
#     logger.info("Algotrading: Successfully connected to Redis.")
# except Exception as e:
#     logger.error(f"Algotrading: Could not connect to Redis: {e}")
#     redis_client = None


# # --- State management for persistent breakout monitoring ---
# algo_state = {
#     "gainer_watchlist": {},  # Using a dict to store the full stock object
#     "loser_watchlist": {},
#     "daily_trades_placed": 0,
#     "last_reset_date": None
# }


# def is_algotrading_window_open():
#     """Checks if the current time is within the algotrading window (9:15 AM to 1:00 PM IST)."""
#     ist = pytz.timezone('Asia/Kolkata')
#     now = datetime.now(ist)
#     sim_open = dt_time(9, 15)
#     sim_close = dt_time(15, 15)
#     return now.weekday() < 5 and sim_open <= now.time() <= sim_close


# def daily_reset():
#     """Resets the daily trade count and watchlists."""
#     today = date.today()
#     if algo_state.get('last_reset_date') != today:
#         logger.info(f"New day for Algotrading. Resetting daily counters and watchlists.")
#         algo_state['daily_trades_placed'] = 0
#         algo_state['gainer_watchlist'] = {}
#         algo_state['loser_watchlist'] = {}
#         algo_state['last_reset_date'] = today


# def update_watchlist():
#     """Periodically fetches top stocks and adds them to the watchlists if they are new."""
#     while True:
#         try:
#             if algo_state['daily_trades_placed'] < 2:
#                 top_gainers_raw = redis_client.get('top_gainers')
#                 top_losers_raw = redis_client.get('top_losers')

#                 gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
#                 losers_list = json.loads(top_losers_raw) if top_losers_raw else []

#                 filtered_gainers = [g for g in gainers_list if g['change'] < 5.0]
#                 filtered_losers = [l for l in losers_list if l['change'] > -5.0]

#                 if filtered_gainers:
#                     gainer = filtered_gainers[0]
#                     if gainer['symbol'] not in algo_state['gainer_watchlist']:
#                         logger.info(f"Adding {gainer['symbol']} to gainer watchlist.")
#                         algo_state['gainer_watchlist'][gainer['symbol']] = gainer

#                 if filtered_losers:
#                     loser = losers_list[0]
#                     if loser['symbol'] not in algo_state['loser_watchlist']:
#                         logger.info(f"Adding {loser['symbol']} to loser watchlist.")
#                         algo_state['loser_watchlist'][loser['symbol']] = loser
#             else:
#                 if algo_state['gainer_watchlist'] or algo_state['loser_watchlist']:
#                     logger.info("Daily trade limit reached. Clearing watchlists.")
#                     algo_state['gainer_watchlist'] = {}
#                     algo_state['loser_watchlist'] = {}
#         except Exception as e:
#             logger.error(f"Error updating watchlists: {e}")

#         time.sleep(1)


# def check_for_breakouts(account, kite, ticks, instrument_map):
#     """Checks incoming ticks for breakouts on any stock in the watchlists."""
#     if algo_state['daily_trades_placed'] >= 2:
#         return

#     today_trades = AlgoTrade.objects.filter(entry_time__date=date.today())

#     for tick in ticks:
#         instrument_token = str(tick.get('instrument_token'))
#         if not instrument_token: continue

#         tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
#         if not tick_symbol: continue

#         # Check gainer watchlist
#         if tick_symbol in algo_state['gainer_watchlist'] and not today_trades.filter(transaction_type='BUY').exists():
#             stock_to_watch = algo_state['gainer_watchlist'][tick_symbol]
#             if tick['last_price'] >= stock_to_watch['day_high']:
#                 logger.info(f"BREAKOUT DETECTED for {tick_symbol}. Placing BUY order.")
#                 place_algo_trade(account, kite, stock_to_watch, 'BUY')
#                 algo_state['daily_trades_placed'] += 1
#                 del algo_state['gainer_watchlist'][tick_symbol]  # Remove from watchlist after trading

#         # Check loser watchlist
#         if tick_symbol in algo_state['loser_watchlist'] and not today_trades.filter(transaction_type='SELL').exists():
#             stock_to_watch = algo_state['loser_watchlist'][tick_symbol]
#             if tick['last_price'] <= stock_to_watch['day_low']:
#                 logger.info(f"BREAKDOWN DETECTED for {tick_symbol}. Placing SELL order.")
#                 place_algo_trade(account, kite, stock_to_watch, 'SELL')
#                 algo_state['daily_trades_placed'] += 1
#                 del algo_state['loser_watchlist'][tick_symbol]


# def place_algo_trade(account, kite, stock, transaction_type):
#     try:
#         symbol = stock['symbol']
#         ltp = stock['ltp']
#         quantity = math.floor(account.algotrading_capital / ltp)
#         if quantity == 0:
#             logger.warning(f"Insufficient capital for 1 share of {symbol}")
#             return

#         order_id = kite.place_order(
#             variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#             tradingsymbol=symbol, transaction_type=transaction_type,
#             quantity=quantity, product=kite.PRODUCT_MIS,
#             order_type=kite.ORDER_TYPE_MARKET,
#         )
#         AlgoTrade.objects.create(
#             symbol=symbol, transaction_type=transaction_type,
#             entry_price=ltp, quantity=quantity, entry_order_id=order_id,
#             status='PENDING_ENTRY'
#         )
#         logger.info(f"ALGO ENTRY PLACED for {symbol}")
#     except Exception as e:
#         logger.error(f"Failed ALGO ENTRY for {stock['symbol']}: {e}")


# def reconcile_entries(kite):
#     pending_entries = AlgoTrade.objects.filter(status='PENDING_ENTRY')
#     for trade in pending_entries:
#         try:
#             order_history = kite.order_history(trade.entry_order_id)
#             if not order_history: continue
#             last_order = order_history[-1]
#             if last_order['status'] == 'COMPLETE':
#                 trade.status = 'OPEN'
#                 trade.entry_price = last_order['average_price']
#                 trade.high_water_mark = trade.entry_price
#                 trade.low_water_mark = trade.entry_price
#                 trade.save()
#                 logger.info(f"ALGO ENTRY RECONCILED for {trade.symbol}")
#             elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                 trade.status = 'FAILED'
#                 trade.save()
#                 logger.error(f"Entry order for {trade.symbol} failed: {last_order.get('status_message', 'Unknown')}")
#         except Exception as e:
#             logger.error(f"Reconcile error for entry {trade.symbol}: {e}")


# def monitor_trades(account, kite, ticks, instrument_map):
#     open_trades = AlgoTrade.objects.filter(status='OPEN')
#     if not open_trades: return

#     for tick in ticks:
#         instrument_token = str(tick.get('instrument_token'))
#         if not instrument_token: continue

#         tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
#         if not tick_symbol: continue

#         trade = open_trades.filter(symbol=tick_symbol).first()
#         if not trade: continue

#         stock_ltp = tick['last_price']

#         if trade.transaction_type == 'BUY':
#             trade.high_water_mark = max(trade.high_water_mark, stock_ltp)
#         else:
#             trade.low_water_mark = min(trade.low_water_mark, stock_ltp)
#         trade.save()

#         should_exit = False
#         if trade.transaction_type == 'BUY':
#             target = trade.entry_price * (1 + account.algotrading_target_percentage / 100)
#             stop_loss = trade.entry_price * (1 - account.algotrading_stoploss_percentage / 100)
#             trailing_sl = trade.high_water_mark * (1 - account.algotrading_trailing_stoploss_percentage / 100)
#             if stock_ltp >= target or stock_ltp <= stop_loss or stock_ltp <= trailing_sl:
#                 should_exit = True
#         else:
#             target = trade.entry_price * (1 - account.algotrading_target_percentage / 100)
#             stop_loss = trade.entry_price * (1 + account.algotrading_stoploss_percentage / 100)
#             trailing_sl = trade.low_water_mark * (1 + account.algotrading_trailing_stoploss_percentage / 100)
#             if stock_ltp <= target or stock_ltp >= stop_loss or stock_ltp >= trailing_sl:
#                 should_exit = True

#         if should_exit:
#             exit_trade(trade, kite)


# def exit_trade(trade, kite):
#     lock_key = f"exit_lock_{trade.id}"
#     if redis_client.set(lock_key, 'locked', nx=True, ex=60):
#         try:
#             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
#             order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                 quantity=trade.quantity, product=kite.PRODUCT_MIS,
#                 order_type=kite.ORDER_TYPE_MARKET
#             )
#             trade.status = 'PENDING_EXIT'
#             trade.exit_order_id = order_id
#             trade.save()
#             logger.info(f"ALGO EXIT PLACED for {trade.symbol}")
#         except Exception as e:
#             logger.error(f"Failed ALGO EXIT for {trade.symbol}: {e}")
#             redis_client.delete(lock_key)


# def reconcile_exits(kite):
#     pending_exits = AlgoTrade.objects.filter(status='PENDING_EXIT')
#     for trade in pending_exits:
#         try:
#             order_history = kite.order_history(trade.exit_order_id)
#             if not order_history: continue
#             last_order = order_history[-1]
#             if last_order['status'] == 'COMPLETE':
#                 trade.status = 'CLOSED'
#                 trade.exit_price = last_order['average_price']
#                 trade.exit_time = timezone.now()
#                 trade.pnl = (
#                                     trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (
#                                                                                                                                            trade.entry_price - trade.exit_price) * trade.quantity
#                 trade.save()
#                 logger.info(f"ALGO EXIT RECONCILED for {trade.symbol}")
#                 redis_client.delete(f"exit_lock_{trade.id}")
#             elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                 logger.warning(f"Exit order for {trade.symbol} failed. Reverting to OPEN.")
#                 trade.status = 'OPEN'
#                 trade.exit_order_id = None
#                 trade.save()
#                 redis_client.delete(f"exit_lock_{trade.id}")
#         except Exception as e:
#             logger.error(f"Reconcile error for {trade.symbol}: {e}")


# def tick_listener(account, kite):
#     """Listens for real-time ticks to monitor for entries and exits."""
#     if not redis_client: return
#     pubsub = redis_client.pubsub()
#     pubsub.subscribe('ticks_channel')
#     logger.info("Listening for real-time ticks for algo entries and exits...")

#     instrument_map_raw = redis_client.get('instrument_map')
#     instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

#     for message in pubsub.listen():
#         if message['type'] == 'message' and is_algotrading_window_open():
#             ticks = json.loads(message['data'])
#             check_for_breakouts(account, kite, ticks, instrument_map)
#             monitor_trades(account, kite, ticks, instrument_map)


# class Command(BaseCommand):
#     help = 'Starts the Algotrading Engine'

#     def handle(self, *args, **options):
#         self.stdout.write("Starting Algotrading Engine...")

#         superuser = User.objects.filter(is_superuser=True).first()
#         if not superuser:
#             self.stdout.write(self.style.ERROR("No superuser found."))
#             return

#         account = Account.objects.filter(user=superuser, is_master=True).first()
#         if not account or not account.access_token:
#             self.stdout.write(self.style.WARNING("Superuser master account not connected."))
#             return

#         kite = get_kite(account)

#         daily_reset()

#         watchlist_update_thread = threading.Thread(target=update_watchlist, daemon=True)
#         tick_listener_thread = threading.Thread(target=tick_listener, args=(account, kite), daemon=True)

#         watchlist_update_thread.start()
#         tick_listener_thread.start()

#         self.stdout.write(self.style.SUCCESS("Algotrading listeners are running."))

#         while True:
#             reconcile_entries(kite)
#             reconcile_exits(kite)
#             time.sleep(5)

# =============================================================================
# trading/management/commands/run_algotrading.py  Model 2 
# =============================================================================
# import logging
# import threading
# import time
# import json
# import redis
# import ssl
# import math
# import pytz
# from datetime import date, datetime, time as dt_time
# from django.core.management.base import BaseCommand
# from django.contrib.auth.models import User
# from trading.models import Account, AlgoTrade
# from trading.utils import get_kite, get_redis_connection
# from kiteconnect import KiteConnect
# from django.conf import settings
# from django.utils import timezone

# logger = logging.getLogger(__name__)
# redis_client = get_redis_connection()

# # --- State management for persistent breakout monitoring ---
# algo_state = {
#     "gainer_watchlist": {},  # Using a dict to store the full stock object
#     "loser_watchlist": {},
#     "daily_trades_placed": 0,
#     "last_reset_date": None
# }


# def is_algotrading_window_open():
#     """Checks if the current time is within the algotrading window (9:15 AM to 3:15 PM IST)."""
#     ist = pytz.timezone('Asia/Kolkata')
#     now = datetime.now(ist)
#     trade_open = dt_time(9, 15)
#     trade_close = dt_time(15, 15)
#     return now.weekday() < 5 and trade_open <= now.time() <= trade_close


# def daily_reset():
#     """Resets the daily trade count and watchlists."""
#     today = date.today()
#     if algo_state.get('last_reset_date') != today:
#         logger.info(f"ALGO: New day. Resetting daily counters and watchlists.")
#         algo_state['daily_trades_placed'] = 0
#         algo_state['gainer_watchlist'] = {}
#         algo_state['loser_watchlist'] = {}
#         algo_state['last_reset_date'] = today


# def update_watchlist():
#     """Periodically fetches top stocks from the top sectors and adds them to the watchlists."""
#     while True:
#         try:
#             if algo_state['daily_trades_placed'] < 2:
#                 # 1. Fetch Sector Data
#                 top_sectors_raw = redis_client.get('top_sectors')
#                 bottom_sectors_raw = redis_client.get('bottom_sectors')
#                 top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
#                 bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []

#                 top_gaining_sector_names = {s['symbol'] for s in top_sectors[:2]}
#                 top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:2]}

#                 if not top_gaining_sector_names and not top_falling_sector_names:
#                     time.sleep(5)
#                     continue

#                 # 2. Fetch Stock Data
#                 top_gainers_raw = redis_client.get('top_gainers')
#                 top_losers_raw = redis_client.get('top_losers')
#                 gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
#                 losers_list = json.loads(top_losers_raw) if top_losers_raw else []

#                 # 3. Filter Top 10 Gainers by Sector and Percentage Change
#                 for gainer in gainers_list[:10]:
#                     if gainer.get('sector') in top_gaining_sector_names and gainer['change'] < 5.0:
#                         if gainer['symbol'] not in algo_state['gainer_watchlist']:
#                             logger.info(f"ALGO: Adding {gainer['symbol']} to gainer watchlist.")
#                             algo_state['gainer_watchlist'][gainer['symbol']] = gainer
                
#                 # 4. Filter Top 10 Losers by Sector and Percentage Change
#                 for loser in losers_list[:10]:
#                     if loser.get('sector') in top_falling_sector_names and loser['change'] > -5.0:
#                         if loser['symbol'] not in algo_state['loser_watchlist']:
#                             logger.info(f"ALGO: Adding {loser['symbol']} to loser watchlist.")
#                             algo_state['loser_watchlist'][loser['symbol']] = loser
#             else:
#                 if algo_state['gainer_watchlist'] or algo_state['loser_watchlist']:
#                     logger.info("ALGO: Daily trade limit reached. Clearing watchlists.")
#                     algo_state['gainer_watchlist'] = {}
#                     algo_state['loser_watchlist'] = {}
#         except Exception as e:
#             logger.error(f"ALGO: Error updating watchlists: {e}")
        
#         time.sleep(15)


# def check_for_breakouts(account, kite, ticks, instrument_map):
#     """Checks incoming ticks for breakouts on any stock in the watchlists."""
#     if algo_state['daily_trades_placed'] >= 2:
#         return

#     today_traded_symbols = set(AlgoTrade.objects.filter(entry_time__date=date.today()).values_list('symbol', flat=True))

#     for tick in ticks:
#         if algo_state['daily_trades_placed'] >= 2: break

#         instrument_token = str(tick.get('instrument_token'))
#         if not instrument_token: continue
        
#         tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
#         if not tick_symbol: continue

#         if tick_symbol not in today_traded_symbols:
#             # Check gainer watchlist
#             if tick_symbol in algo_state['gainer_watchlist']:
#                 stock_to_watch = algo_state['gainer_watchlist'][tick_symbol]
#                 if tick['last_price'] >= stock_to_watch['day_high']:
#                     logger.info(f"ALGO: BREAKOUT DETECTED for {tick_symbol}. Placing BUY order.")
#                     place_algo_trade(account, kite, stock_to_watch, 'BUY')
#                     algo_state['daily_trades_placed'] += 1
#                     del algo_state['gainer_watchlist'][tick_symbol]

#             # Check loser watchlist
#             elif tick_symbol in algo_state['loser_watchlist']:
#                 stock_to_watch = algo_state['loser_watchlist'][tick_symbol]
#                 if tick['last_price'] <= stock_to_watch['day_low']:
#                     logger.info(f"ALGO: BREAKDOWN DETECTED for {tick_symbol}. Placing SELL order.")
#                     place_algo_trade(account, kite, stock_to_watch, 'SELL')
#                     algo_state['daily_trades_placed'] += 1
#                     del algo_state['loser_watchlist'][tick_symbol]


# def place_algo_trade(account, kite, stock, transaction_type):
#     try:
#         symbol = stock['symbol']
#         ltp = stock['ltp']
#         quantity = math.floor(account.algotrading_capital / ltp)
#         if quantity == 0:
#             logger.warning(f"ALGO: Insufficient capital for 1 share of {symbol}")
#             return

#         order_id = kite.place_order(
#             variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#             tradingsymbol=symbol, transaction_type=transaction_type,
#             quantity=quantity, product=kite.PRODUCT_MIS,
#             order_type=kite.ORDER_TYPE_MARKET,
#         )
#         AlgoTrade.objects.create(
#             symbol=symbol, transaction_type=transaction_type,
#             entry_price=ltp, quantity=quantity, entry_order_id=order_id,
#             status='PENDING_ENTRY'
#         )
#         logger.info(f"ALGO: ENTRY PLACED for {symbol}")
#     except Exception as e:
#         logger.error(f"ALGO: Failed ENTRY for {stock['symbol']}: {e}")


# def reconcile_entries(kite):
#     pending_entries = AlgoTrade.objects.filter(status='PENDING_ENTRY')
#     if pending_entries:
#         logger.info(f"ALGO: Reconciling {len(pending_entries)} pending entry orders...")
#     for trade in pending_entries:
#         try:
#             order_history = kite.order_history(trade.entry_order_id)
#             if not order_history: continue
#             last_order = order_history[-1]
#             if last_order['status'] == 'COMPLETE':
#                 trade.status = 'OPEN'
#                 trade.entry_price = last_order['average_price']
#                 trade.high_water_mark = trade.entry_price
#                 trade.low_water_mark = trade.entry_price
#                 trade.save()
#                 logger.info(f"ALGO: ENTRY RECONCILED for {trade.symbol}")
#             elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                 trade.status = 'FAILED'
#                 trade.save()
#                 logger.error(f"ALGO: Entry order for {trade.symbol} failed: {last_order.get('status_message', 'Unknown')}")
#         except Exception as e:
#             logger.error(f"ALGO: Reconcile error for entry {trade.symbol}: {e}")


# def monitor_trades(account, kite, ticks, instrument_map):
#     open_trades = AlgoTrade.objects.filter(status='OPEN')
#     if not open_trades: return

#     for tick in ticks:
#         instrument_token = str(tick.get('instrument_token'))
#         if not instrument_token: continue

#         tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
#         if not tick_symbol: continue

#         trade = open_trades.filter(symbol=tick_symbol).first()
#         if not trade: continue

#         stock_ltp = tick['last_price']
        
#         if trade.transaction_type == 'BUY':
#             trade.high_water_mark = max(trade.high_water_mark, stock_ltp)
#         else:
#             trade.low_water_mark = min(trade.low_water_mark, stock_ltp)
#         trade.save()

#         should_exit = False
#         exit_reason = ""
#         if trade.transaction_type == 'BUY':
#             target = trade.entry_price * (1 + account.algotrading_target_percentage / 100)
#             stop_loss = trade.entry_price * (1 - account.algotrading_stoploss_percentage / 100)
#             trailing_sl = trade.high_water_mark * (1 - account.algotrading_trailing_stoploss_percentage / 100)
#             if stock_ltp >= target: should_exit, exit_reason = True, "Target Hit"
#             elif stock_ltp <= stop_loss: should_exit, exit_reason = True, "Stop Loss Hit"
#             elif stock_ltp <= trailing_sl: should_exit, exit_reason = True, "Trailing SL Hit"
#         else:
#             target = trade.entry_price * (1 - account.algotrading_target_percentage / 100)
#             stop_loss = trade.entry_price * (1 + account.algotrading_stoploss_percentage / 100)
#             trailing_sl = trade.low_water_mark * (1 + account.algotrading_trailing_stoploss_percentage / 100)
#             if stock_ltp <= target: should_exit, exit_reason = True, "Target Hit"
#             elif stock_ltp >= stop_loss: should_exit, exit_reason = True, "Stop Loss Hit"
#             elif stock_ltp >= trailing_sl: should_exit, exit_reason = True, "Trailing SL Hit"
        
#         if should_exit:
#             logger.info(f"ALGO: EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
#             exit_trade(trade, kite)


# def exit_trade(trade, kite):
#     lock_key = f"exit_lock_{trade.id}"
#     if redis_client.set(lock_key, 'locked', nx=True, ex=60):
#         try:
#             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
#             order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                 quantity=trade.quantity, product=kite.PRODUCT_MIS,
#                 order_type=kite.ORDER_TYPE_MARKET
#             )
#             trade.status = 'PENDING_EXIT'
#             trade.exit_order_id = order_id
#             trade.save()
#             logger.info(f"ALGO: EXIT PLACED for {trade.symbol}")
#         except Exception as e:
#             logger.error(f"ALGO: Failed EXIT for {trade.symbol}: {e}")
#             redis_client.delete(lock_key)


# def reconcile_exits(kite):
#     pending_exits = AlgoTrade.objects.filter(status='PENDING_EXIT')
#     if pending_exits:
#         logger.info(f"ALGO: Reconciling {len(pending_exits)} pending exit orders...")
#     for trade in pending_exits:
#         try:
#             order_history = kite.order_history(trade.exit_order_id)
#             if not order_history: continue
#             last_order = order_history[-1]
#             if last_order['status'] == 'COMPLETE':
#                 trade.status = 'CLOSED'
#                 trade.exit_price = last_order['average_price']
#                 trade.exit_time = timezone.now()
#                 trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
#                 trade.save()
#                 logger.info(f"ALGO: EXIT RECONCILED for {trade.symbol}")
#                 redis_client.delete(f"exit_lock_{trade.id}")
#             elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                 logger.warning(f"ALGO: Exit order for {trade.symbol} failed. Reverting to OPEN.")
#                 trade.status = 'OPEN'
#                 trade.exit_order_id = None
#                 trade.save()
#                 redis_client.delete(f"exit_lock_{trade.id}")
#         except Exception as e:
#             logger.error(f"ALGO: Reconcile error for exit {trade.symbol}: {e}")


# def tick_listener(account, kite):
#     """Listens for real-time ticks to monitor for entries and exits."""
#     if not redis_client: return
#     pubsub = redis_client.pubsub()
#     pubsub.subscribe('ticks_channel')
#     logger.info("ALGO: Listening for real-time ticks...")

#     instrument_map_raw = redis_client.get('instrument_map')
#     instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

#     for message in pubsub.listen():
#         if message['type'] == 'message' and is_algotrading_window_open():
#             ticks = json.loads(message['data'])
#             check_for_breakouts(account, kite, ticks, instrument_map)
#             monitor_trades(account, kite, ticks, instrument_map)


# class Command(BaseCommand):
#     help = 'Starts the Algotrading Engine'

#     def handle(self, *args, **options):
#         self.stdout.write("Starting Algotrading Engine...")

#         superuser = User.objects.filter(is_superuser=True).first()
#         if not superuser:
#             self.stdout.write(self.style.ERROR("No superuser found."))
#             return

#         account = Account.objects.filter(user=superuser, is_master=True).first()
#         if not account or not account.access_token:
#             self.stdout.write(self.style.WARNING("Superuser master account not connected."))
#             return

#         kite = get_kite(account)

#         daily_reset()

#         watchlist_update_thread = threading.Thread(target=update_watchlist, daemon=True)
#         tick_listener_thread = threading.Thread(target=tick_listener, args=(account, kite), daemon=True)

#         watchlist_update_thread.start()
#         tick_listener_thread.start()

#         self.stdout.write(self.style.SUCCESS("Algotrading listeners are running."))

#         while True:
#             reconcile_entries(kite)
#             reconcile_exits(kite)
#             time.sleep(5)
# =============================================================================
# trading/management/commands/run_algotrading.py Model 3 
# =============================================================================
# import logging
# import threading
# import time
# import json
# import redis
# import ssl
# import math
# import pytz
# from datetime import date, datetime, time as dt_time
# from django.core.management.base import BaseCommand
# from django.contrib.auth.models import User
# from trading.models import Account, AlgoTrade
# from trading.utils import get_kite, get_redis_connection
# from kiteconnect import KiteConnect
# from django.conf import settings
# from django.utils import timezone

# logger = logging.getLogger(__name__)
# redis_client = get_redis_connection()

# # --- State management for persistent breakout monitoring ---
# algo_state = {
#     "lock": threading.Lock(), # A lock to prevent race conditions on trade placement
#     "gainer_watchlist": {},
#     "loser_watchlist": {},
#     "daily_trades_placed": 0,
#     "last_reset_date": None
# }

# def is_algotrading_window_open():
#     """Checks if the current time is within the algotrading window (9:15 AM to 3:15 PM IST)."""
#     ist = pytz.timezone('Asia/Kolkata')
#     now = datetime.now(ist)
#     sim_open = dt_time(9, 15)
#     sim_close = dt_time(15, 15)
#     return now.weekday() < 5 and sim_open <= now.time() <= sim_close

# def daily_reset():
#     """Resets the daily trade count and watchlists."""
#     today = date.today()
#     if algo_state.get('last_reset_date') != today:
#         logger.info(f"ALGO: New day. Resetting daily counters and watchlists.")
#         algo_state['daily_trades_placed'] = 0
#         algo_state['gainer_watchlist'] = {}
#         algo_state['loser_watchlist'] = {}
#         algo_state['last_reset_date'] = today

# def update_watchlist_staggered():
#     """
#     Runs once at the start of the day. Fetches the top 10 stocks and adds them
#     to the watchlist one by one, every 5 seconds.
#     """
#     logger.info("ALGO: Starting staggered watchlist population...")
#     try:
#         # 1. Get initial lists of all potential candidates
#         top_sectors_raw = redis_client.get('top_sectors')
#         bottom_sectors_raw = redis_client.get('bottom_sectors')
#         top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
#         bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []

#         top_gaining_sector_names = {s['symbol'] for s in top_sectors[:2]}
#         top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:2]}

#         top_gainers_raw = redis_client.get('top_gainers')
#         top_losers_raw = redis_client.get('top_losers')
#         gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
#         losers_list = json.loads(top_losers_raw) if top_losers_raw else []

#         # 2. Filter them down to a final list of candidates
#         gainer_candidates = [g for g in gainers_list if g.get('sector') in top_gaining_sector_names and g['change'] < 5.0][:20]
#         loser_candidates = [l for l in losers_list if l.get('sector') in top_falling_sector_names and l['change'] > -5.0][:20]

#         # 3. Add one candidate from each list to the watchlist every 5 seconds
#         for i in range(10):
#             if algo_state['daily_trades_placed'] >= 2:
#                 logger.info("ALGO: Trade limit reached during watchlist population. Stopping.")
#                 break

#             if i < len(gainer_candidates):
#                 gainer = gainer_candidates[i]
#                 if gainer['symbol'] not in algo_state['gainer_watchlist']:
#                     logger.info(f"ALGO: Adding {gainer['symbol']} to gainer watchlist (Rank {i+1}).")
#                     algo_state['gainer_watchlist'][gainer['symbol']] = gainer
            
#             if i < len(loser_candidates):
#                 loser = loser_candidates[i]
#                 if loser['symbol'] not in algo_state['loser_watchlist']:
#                     logger.info(f"ALGO: Adding {loser['symbol']} to loser watchlist (Rank {i+1}).")
#                     algo_state['loser_watchlist'][loser['symbol']] = loser
            
#             time.sleep(5)

#         logger.info("ALGO: Staggered watchlist population complete.")

#     except Exception as e:
#         logger.error(f"ALGO: Error during staggered watchlist update: {e}")

# def check_for_breakouts(account, kite, ticks, instrument_map):
#     """Checks incoming ticks for breakouts on any stock in the watchlists."""
#     for tick in ticks:
#         instrument_token = str(tick.get('instrument_token'))
#         if not instrument_token: continue
        
#         tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
#         if not tick_symbol: continue

#         # Check gainer watchlist
#         if tick_symbol in algo_state['gainer_watchlist']:
#             stock_to_watch = algo_state['gainer_watchlist'][tick_symbol]
#             if tick['last_price'] >= stock_to_watch['day_high']:
#                 # Use a lock to ensure thread-safe trade placement
#                 with algo_state['lock']:
#                     if algo_state['daily_trades_placed'] < 2:
#                         today_trades = AlgoTrade.objects.filter(entry_time__date=date.today())
#                         if not today_trades.filter(symbol=tick_symbol).exists():
#                             logger.info(f"ALGO: BREAKOUT DETECTED for {tick_symbol}. Placing BUY order.")
#                             place_algo_trade(account, kite, stock_to_watch, 'BUY')
#                             algo_state['daily_trades_placed'] += 1
#                             del algo_state['gainer_watchlist'][tick_symbol]

#         # Check loser watchlist
#         if tick_symbol in algo_state['loser_watchlist']:
#             stock_to_watch = algo_state['loser_watchlist'][tick_symbol]
#             if tick['last_price'] <= stock_to_watch['day_low']:
#                 with algo_state['lock']:
#                     if algo_state['daily_trades_placed'] < 2:
#                         today_trades = AlgoTrade.objects.filter(entry_time__date=date.today())
#                         if not today_trades.filter(symbol=tick_symbol).exists():
#                             logger.info(f"ALGO: BREAKDOWN DETECTED for {tick_symbol}. Placing SELL order.")
#                             place_algo_trade(account, kite, stock_to_watch, 'SELL')
#                             algo_state['daily_trades_placed'] += 1
#                             del algo_state['loser_watchlist'][tick_symbol]

# def place_algo_trade(account, kite, stock, transaction_type):
#     try:
#         symbol = stock['symbol']
#         ltp = stock['ltp']
#         quantity = math.floor(account.algotrading_capital / ltp)
#         if quantity == 0:
#             logger.warning(f"Insufficient capital for 1 share of {symbol}")
#             return

#         order_id = kite.place_order(
#             variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#             tradingsymbol=symbol, transaction_type=transaction_type,
#             quantity=quantity, product=kite.PRODUCT_MIS,
#             order_type=kite.ORDER_TYPE_MARKET,
#         )
#         AlgoTrade.objects.create(
#             symbol=symbol, transaction_type=transaction_type,
#             entry_price=ltp, quantity=quantity, entry_order_id=order_id,
#             status='PENDING_ENTRY'
#         )
#         logger.info(f"ALGO ENTRY PLACED for {symbol}")
#     except Exception as e:
#         logger.error(f"Failed ALGO ENTRY for {stock['symbol']}: {e}")


# def reconcile_entries(kite):
#     pending_entries = AlgoTrade.objects.filter(status='PENDING_ENTRY')
#     for trade in pending_entries:
#         try:
#             order_history = kite.order_history(trade.entry_order_id)
#             if not order_history: continue
#             last_order = order_history[-1]
#             if last_order['status'] == 'COMPLETE':
#                 trade.status = 'OPEN'
#                 trade.entry_price = last_order['average_price']
#                 trade.high_water_mark = trade.entry_price
#                 trade.low_water_mark = trade.entry_price
#                 trade.save()
#                 logger.info(f"ALGO ENTRY RECONCILED for {trade.symbol}")
#             elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                 trade.status = 'FAILED'
#                 trade.save()
#                 logger.error(f"Entry order for {trade.symbol} failed: {last_order.get('status_message', 'Unknown')}")
#         except Exception as e:
#             logger.error(f"Reconcile error for entry {trade.symbol}: {e}")


# def monitor_trades(account, kite, ticks, instrument_map):
#     open_trades = AlgoTrade.objects.filter(status='OPEN')
#     if not open_trades: return

#     for tick in ticks:
#         instrument_token = str(tick.get('instrument_token'))
#         if not instrument_token: continue

#         tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
#         if not tick_symbol: continue

#         trade = open_trades.filter(symbol=tick_symbol).first()
#         if not trade: continue

#         stock_ltp = tick['last_price']

#         if trade.transaction_type == 'BUY':
#             trade.high_water_mark = max(trade.high_water_mark, stock_ltp)
#         else:
#             trade.low_water_mark = min(trade.low_water_mark, stock_ltp)
#         trade.save()

#         should_exit = False
#         if trade.transaction_type == 'BUY':
#             target = trade.entry_price * (1 + account.algotrading_target_percentage / 100)
#             stop_loss = trade.entry_price * (1 - account.algotrading_stoploss_percentage / 100)
#             trailing_sl = trade.high_water_mark * (1 - account.algotrading_trailing_stoploss_percentage / 100)
#             if stock_ltp >= target or stock_ltp <= stop_loss or stock_ltp <= trailing_sl:
#                 should_exit = True
#         else:
#             target = trade.entry_price * (1 - account.algotrading_target_percentage / 100)
#             stop_loss = trade.entry_price * (1 + account.algotrading_stoploss_percentage / 100)
#             trailing_sl = trade.low_water_mark * (1 + account.algotrading_trailing_stoploss_percentage / 100)
#             if stock_ltp <= target or stock_ltp >= stop_loss or stock_ltp >= trailing_sl:
#                 should_exit = True

#         if should_exit:
#             exit_trade(trade, kite)


# def exit_trade(trade, kite):
#     lock_key = f"exit_lock_{trade.id}"
#     if redis_client.set(lock_key, 'locked', nx=True, ex=60):
#         try:
#             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
#             order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                 quantity=trade.quantity, product=kite.PRODUCT_MIS,
#                 order_type=kite.ORDER_TYPE_MARKET
#             )
#             trade.status = 'PENDING_EXIT'
#             trade.exit_order_id = order_id
#             trade.save()
#             logger.info(f"ALGO EXIT PLACED for {trade.symbol}")
#         except Exception as e:
#             logger.error(f"Failed ALGO EXIT for {trade.symbol}: {e}")
#             redis_client.delete(lock_key)


# def reconcile_exits(kite):
#     pending_exits = AlgoTrade.objects.filter(status='PENDING_EXIT')
#     for trade in pending_exits:
#         try:
#             order_history = kite.order_history(trade.exit_order_id)
#             if not order_history: continue
#             last_order = order_history[-1]
#             if last_order['status'] == 'COMPLETE':
#                 trade.status = 'CLOSED'
#                 trade.exit_price = last_order['average_price']
#                 trade.exit_time = timezone.now()
#                 trade.pnl = (
#                                     trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (
#                                                                                                                                            trade.entry_price - trade.exit_price) * trade.quantity
#                 trade.save()
#                 logger.info(f"ALGO EXIT RECONCILED for {trade.symbol}")
#                 redis_client.delete(f"exit_lock_{trade.id}")
#             elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                 logger.warning(f"Exit order for {trade.symbol} failed. Reverting to OPEN.")
#                 trade.status = 'OPEN'
#                 trade.exit_order_id = None
#                 trade.save()
#                 redis_client.delete(f"exit_lock_{trade.id}")
#         except Exception as e:
#             logger.error(f"Reconcile error for {trade.symbol}: {e}")


# def tick_listener(account, kite):
#     """Listens for real-time ticks to monitor for entries and exits."""
#     if not redis_client: return
#     pubsub = redis_client.pubsub()
#     pubsub.subscribe('ticks_channel')
#     logger.info("Listening for real-time ticks for algo entries and exits...")

#     instrument_map_raw = redis_client.get('instrument_map')
#     instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

#     for message in pubsub.listen():
#         if message['type'] == 'message' and is_algotrading_window_open():
#             ticks = json.loads(message['data'])
#             check_for_breakouts(account, kite, ticks, instrument_map)
#             monitor_trades(account, kite, ticks, instrument_map)


# class Command(BaseCommand):
#     help = 'Starts the Algotrading Engine'

#     def handle(self, *args, **options):
#         self.stdout.write("Starting Algotrading Engine...")

#         superuser = User.objects.filter(is_superuser=True).first()
#         if not superuser:
#             self.stdout.write(self.style.ERROR("No superuser found."))
#             return

#         account = Account.objects.filter(user=superuser, is_master=True).first()
#         if not account or not account.access_token:
#             self.stdout.write(self.style.WARNING("Superuser master account not connected."))
#             return

#         kite = get_kite(account)

#         daily_reset()

#         # The watchlist update is now a one-time, staggered process at the start
#         watchlist_update_thread = threading.Thread(target=update_watchlist_staggered, daemon=True)
#         tick_listener_thread = threading.Thread(target=tick_listener, args=(account, kite), daemon=True)

#         watchlist_update_thread.start()
#         tick_listener_thread.start()

#         self.stdout.write(self.style.SUCCESS("Algotrading listeners are running."))

#         while True:
#             reconcile_entries(kite)
#             reconcile_exits(kite)
#             time.sleep(5)
# =============================================================================
# trading/management/commands/run_algotrading.py Model 4
# =============================================================================
# =============================================================================
# trading/management/commands/run_algotrading.py
# =============================================================================
import logging
import threading
import time
import json
import redis
import ssl
import math
import pytz
from datetime import date, datetime, time as dt_time
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection
from kiteconnect import KiteConnect
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- State management with separate buy/sell counters ---
algo_state = {
    "lock": threading.Lock(),
    "gainer_watchlist": {},
    "loser_watchlist": {},
    "buy_trades_placed": 0,
    "sell_trades_placed": 0,
    "last_reset_date": None
}

def is_algotrading_window_open():
    """Checks if the current time is within the algotrading window (9:15 AM to 3:15 PM IST)."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    sim_open = dt_time(9, 15)
    sim_close = dt_time(15, 15)
    return now.weekday() < 5 and sim_open <= now.time() <= sim_close

def daily_reset():
    """Resets the daily trade count and watchlists."""
    today = date.today()
    if algo_state.get('last_reset_date') != today:
        logger.info(f"ALGO: New day. Resetting daily counters and watchlists.")
        algo_state['buy_trades_placed'] = 0
        algo_state['sell_trades_placed'] = 0
        algo_state['gainer_watchlist'] = {}
        algo_state['loser_watchlist'] = {}
        algo_state['last_reset_date'] = today

def wait_until(target_time):
    """Waits until a specific time of the day."""
    ist = pytz.timezone('Asia/Kolkata')
    while True:
        now = datetime.now(ist)
        if now.weekday() >= 5: # It's weekend, stop the thread
            logger.info(f"ALGO: Weekend detected. Watchlist thread for {target_time} exiting.")
            return False
        if now.time() >= target_time:
            logger.info(f"ALGO: Reached target time {target_time}. Proceeding.")
            return True
        time.sleep(1)

def populate_short_watchlist():
    """Waits for market open, then populates the loser watchlist."""
    if not wait_until(dt_time(9, 15, 0)): return
    
    while not redis_client.get('top_losers'):
        logger.info("ALGO: Waiting for initial top losers data...")
        time.sleep(1)
        
    try:
        top_losers_raw = redis_client.get('top_losers')
        losers_list = json.loads(top_losers_raw) if top_losers_raw else []
        loser_candidates = [l for l in losers_list if l['change'] > -5.0][:10]
        
        for loser in loser_candidates:
            if loser['symbol'] not in algo_state['loser_watchlist']:
                logger.info(f"ALGO: Adding {loser['symbol']} to loser watchlist at market open.")
                algo_state['loser_watchlist'][loser['symbol']] = loser
        logger.info("ALGO: Short watchlist populated.")
    except Exception as e:
        logger.error(f"ALGO: Error populating short watchlist: {e}")

def populate_long_watchlist():
    """Waits until 9:15:13, then populates the gainer watchlist."""
    if not wait_until(dt_time(9, 15, 13)): return

    while not redis_client.get('top_gainers'):
        logger.info("ALGO: Waiting for initial top gainers data...")
        time.sleep(1)

    try:
        top_gainers_raw = redis_client.get('top_gainers')
        gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
        gainer_candidates = [g for g in gainers_list if g['change'] < 5.0][:10]

        for gainer in gainer_candidates:
            if gainer['symbol'] not in algo_state['gainer_watchlist']:
                logger.info(f"ALGO: Adding {gainer['symbol']} to gainer watchlist at 9:15:13.")
                algo_state['gainer_watchlist'][gainer['symbol']] = gainer
        logger.info("ALGO: Long watchlist populated.")
    except Exception as e:
        logger.error(f"ALGO: Error populating long watchlist: {e}")


def check_for_breakouts(account, kite, ticks, instrument_map):
    """Checks incoming ticks for breakouts on any stock in the watchlists."""
    for tick in ticks:
        instrument_token = str(tick.get('instrument_token'))
        if not instrument_token: continue
        
        tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
        if not tick_symbol: continue

        with algo_state['lock']:
            total_trades = algo_state['buy_trades_placed'] + algo_state['sell_trades_placed']
            if total_trades >= 4:
                return

            today_traded_symbols = set(AlgoTrade.objects.filter(entry_time__date=date.today()).values_list('symbol', flat=True))
            
            # Check gainer watchlist for a BUY trade
            if tick_symbol in algo_state['gainer_watchlist'] and algo_state['buy_trades_placed'] < 2 and tick_symbol not in today_traded_symbols:
                stock_to_watch = algo_state['gainer_watchlist'][tick_symbol]
                if tick['last_price'] >= stock_to_watch['day_high']:
                    logger.info(f"ALGO: BREAKOUT DETECTED for {tick_symbol}. Placing BUY order.")
                    place_algo_trade(account, kite, stock_to_watch, 'BUY')
                    algo_state['buy_trades_placed'] += 1
                    del algo_state['gainer_watchlist'][tick_symbol]

            # Check loser watchlist for a SELL trade
            if tick_symbol in algo_state['loser_watchlist'] and algo_state['sell_trades_placed'] < 2 and tick_symbol not in today_traded_symbols:
                stock_to_watch = algo_state['loser_watchlist'][tick_symbol]
                if tick['last_price'] <= stock_to_watch['day_low']:
                    logger.info(f"ALGO: BREAKDOWN DETECTED for {tick_symbol}. Placing SELL order.")
                    place_algo_trade(account, kite, stock_to_watch, 'SELL')
                    algo_state['sell_trades_placed'] += 1
                    del algo_state['loser_watchlist'][tick_symbol]
def place_algo_trade(account, kite, stock, transaction_type):
    try:
        symbol = stock['symbol']
        ltp = stock['ltp']
        quantity = math.floor(account.algotrading_capital / ltp)
        if quantity == 0:
            logger.warning(f"ALGO: Insufficient capital for 1 share of {symbol}")
            return

        order_id = kite.place_order(
            variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
            tradingsymbol=symbol, transaction_type=transaction_type,
            quantity=quantity, product=kite.PRODUCT_MIS,
            order_type=kite.ORDER_TYPE_MARKET,
        )
        AlgoTrade.objects.create(
            symbol=symbol, transaction_type=transaction_type,
            entry_price=ltp, quantity=quantity, entry_order_id=order_id,
            status='PENDING_ENTRY'
        )
        logger.info(f"ALGO: ENTRY PLACED for {symbol}")
    except Exception as e:
        logger.error(f"ALGO: Failed ENTRY for {stock['symbol']}: {e}")


def reconcile_entries(kite):
    pending_entries = AlgoTrade.objects.filter(status='PENDING_ENTRY')
    for trade in pending_entries:
        try:
            order_history = kite.order_history(trade.entry_order_id)
            if not order_history: continue
            last_order = order_history[-1]
            if last_order['status'] == 'COMPLETE':
                trade.status = 'OPEN'
                trade.entry_price = last_order['average_price']
                trade.high_water_mark = trade.entry_price
                trade.low_water_mark = trade.entry_price
                trade.save()
                logger.info(f"ALGO: ENTRY RECONCILED for {trade.symbol}")
            elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                trade.status = 'FAILED'
                trade.save()
                logger.error(f"ALGO: Entry order for {trade.symbol} failed: {last_order.get('status_message', 'Unknown')}")
        except Exception as e:
            logger.error(f"ALGO: Reconcile error for entry {trade.symbol}: {e}")


def monitor_trades(account, kite, ticks, instrument_map):
    open_trades = AlgoTrade.objects.filter(status='OPEN')
    if not open_trades: return

    for tick in ticks:
        instrument_token = str(tick.get('instrument_token'))
        if not instrument_token: continue

        tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
        if not tick_symbol: continue

        trade = open_trades.filter(symbol=tick_symbol).first()
        if not trade: continue

        stock_ltp = tick['last_price']

        if trade.transaction_type == 'BUY':
            trade.high_water_mark = max(trade.high_water_mark, stock_ltp)
        else:
            trade.low_water_mark = min(trade.low_water_mark, stock_ltp)
        trade.save()

        should_exit = False
        if trade.transaction_type == 'BUY':
            target = trade.entry_price * (1 + account.algotrading_target_percentage / 100)
            stop_loss = trade.entry_price * (1 - account.algotrading_stoploss_percentage / 100)
            trailing_sl = trade.high_water_mark * (1 - account.algotrading_trailing_stoploss_percentage / 100)
            if stock_ltp >= target or stock_ltp <= stop_loss or stock_ltp <= trailing_sl:
                should_exit = True
        else:
            target = trade.entry_price * (1 - account.algotrading_target_percentage / 100)
            stop_loss = trade.entry_price * (1 + account.algotrading_stoploss_percentage / 100)
            trailing_sl = trade.low_water_mark * (1 + account.algotrading_trailing_stoploss_percentage / 100)
            if stock_ltp <= target or stock_ltp >= stop_loss or stock_ltp >= trailing_sl:
                should_exit = True

        if should_exit:
            exit_trade(trade, kite)


def exit_trade(trade, kite):
    lock_key = f"exit_lock_{trade.id}"
    if redis_client.set(lock_key, 'locked', nx=True, ex=60):
        try:
            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
                tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                quantity=trade.quantity, product=kite.PRODUCT_MIS,
                order_type=kite.ORDER_TYPE_MARKET
            )
            trade.status = 'PENDING_EXIT'
            trade.exit_order_id = order_id
            trade.save()
            logger.info(f"ALGO: EXIT PLACED for {trade.symbol}")
        except Exception as e:
            logger.error(f"ALGO: Failed EXIT for {trade.symbol}: {e}")
            redis_client.delete(lock_key)


def reconcile_exits(kite):
    pending_exits = AlgoTrade.objects.filter(status='PENDING_EXIT')
    for trade in pending_exits:
        try:
            order_history = kite.order_history(trade.exit_order_id)
            if not order_history: continue
            last_order = order_history[-1]
            if last_order['status'] == 'COMPLETE':
                trade.status = 'CLOSED'
                trade.exit_price = last_order['average_price']
                trade.exit_time = timezone.now()
                trade.pnl = (
                                    trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (
                                                                                                                                           trade.entry_price - trade.exit_price) * trade.quantity
                trade.save()
                logger.info(f"ALGO: EXIT RECONCILED for {trade.symbol}")
                redis_client.delete(f"exit_lock_{trade.id}")
            elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                logger.warning(f"ALGO: Exit order for {trade.symbol} failed. Reverting to OPEN.")
                trade.status = 'OPEN'
                trade.exit_order_id = None
                trade.save()
                redis_client.delete(f"exit_lock_{trade.id}")
        except Exception as e:
            logger.error(f"ALGO: Reconcile error for exit {trade.symbol}: {e}")


def tick_listener(account, kite):
    """Listens for real-time ticks to monitor for entries and exits."""
    if not redis_client: return
    pubsub = redis_client.pubsub()
    pubsub.subscribe('ticks_channel')
    logger.info("ALGO: Listening for real-time ticks...")

    instrument_map_raw = redis_client.get('instrument_map')
    instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

    for message in pubsub.listen():
        if message['type'] == 'message' and is_algotrading_window_open():
            ticks = json.loads(message['data'])
            check_for_breakouts(account, kite, ticks, instrument_map)
            monitor_trades(account, kite, ticks, instrument_map)


class Command(BaseCommand):
    help = 'Starts the Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write("Starting Algotrading Engine...")

        superuser = User.objects.filter(is_superuser=True).first()
        if not superuser:
            self.stdout.write(self.style.ERROR("No superuser found."))
            return

        account = Account.objects.filter(user=superuser, is_master=True).first()
        if not account or not account.access_token:
            self.stdout.write(self.style.WARNING("Superuser master account not connected."))
            return

        kite = get_kite(account)

        daily_reset()

        # Start the new time-based watchlist threads
        short_watchlist_thread = threading.Thread(target=populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=populate_long_watchlist, daemon=True)
        tick_listener_thread = threading.Thread(target=tick_listener, args=(account, kite), daemon=True)

        short_watchlist_thread.start()
        long_watchlist_thread.start()
        tick_listener_thread.start()

        self.stdout.write(self.style.SUCCESS("Algotrading listeners are running."))

        while True:
            reconcile_entries(kite)
            reconcile_exits(kite)
            time.sleep(5)
# =============================================================================
# trading/management/commands/run_algotrading.py Model 5
# =============================================================================
# import logging
# import threading
# import time
# import json
# import redis
# import ssl
# import math
# import pytz
# from datetime import date, datetime, time as dt_time
# from django.core.management.base import BaseCommand
# from django.contrib.auth.models import User
# from trading.models import Account, AlgoTrade
# from trading.utils import get_kite, get_redis_connection
# from kiteconnect import KiteConnect
# from django.conf import settings
# from django.utils import timezone

# logger = logging.getLogger(__name__)
# redis_client = get_redis_connection()

# # --- State management for persistent breakout monitoring ---
# algo_state = {
#     "lock": threading.Lock(), # A lock to prevent race conditions on trade placement
#     "final_watchlist": {}, # Will store {'symbol': {'breakout_level': float, 'breakdown_level': float, 'stock_data': {}}}
#     "daily_trades_placed": 0,
#     "last_reset_date": None
# }

# def is_algotrading_window_open():
#     """Checks if the current time is within the algotrading window (9:15 AM to 3:15 PM IST)."""
#     ist = pytz.timezone('Asia/Kolkata')
#     now = datetime.now(ist)
#     sim_open = dt_time(9, 15)
#     sim_close = dt_time(15, 15)
#     return now.weekday() < 5 and sim_open <= now.time() <= sim_close

# def daily_reset():
#     """Resets the daily trade count and watchlists."""
#     today = date.today()
#     if algo_state.get('last_reset_date') != today:
#         logger.info(f"ALGO: New day. Resetting daily counters and watchlists.")
#         algo_state['daily_trades_placed'] = 0
#         algo_state['final_watchlist'] = {}
#         algo_state['last_reset_date'] = today

# def is_approx_marubozu(bar, type='bullish'):
#     """Checks for an approximate Marubozu candle."""
#     body = abs(bar['c'] - bar['o'])
#     total_range = bar['h'] - bar['l']
#     if total_range < 0.01: return False
#     is_strong_body = (body / total_range) >= 0.95
#     if type == 'bullish':
#         return bar['c'] > bar['o'] and is_strong_body
#     else:
#         return bar['c'] < bar['o'] and is_strong_body

# def execute_opening_range_strategy(account, kite, instrument_map):
#     """The main, self-contained strategy engine."""
#     # 1. Wait for market open and initial data
#     while datetime.now(pytz.timezone('Asia/Kolkata')).time() < dt_time(9, 15):
#         time.sleep(1)
    
#     while not redis_client.get('top_gainers'):
#         logger.info("ALGO: Waiting for initial top gainers data...")
#         time.sleep(1)
    
#     logger.info("ALGO: Market open. Fetching initial candidates.")
    
#     # 2. Get Top 5 Candidates
#     top_gainers_raw = redis_client.get('top_gainers')
#     top_losers_raw = redis_client.get('top_losers')
#     gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
#     losers_list = json.loads(top_losers_raw) if top_losers_raw else []

#     gainer_candidates = {g['symbol']: g for g in gainers_list[:5]}
#     loser_candidates = {l['symbol']: l for l in losers_list[:5]}
#     all_candidates = {**gainer_candidates, **loser_candidates}
#     candidate_tokens = {str(instrument_map[s]['instrument_token']) for s in all_candidates.keys() if s in instrument_map}

#     # 3. Aggregate the first 10-second candle
#     logger.info(f"ALGO: Monitoring {len(candidate_tokens)} candidates for first 10s candle.")
#     opening_candles = {}
#     pubsub = redis_client.pubsub()
#     pubsub.subscribe('ticks_channel')
#     start_time = time.time()

#     for message in pubsub.listen():
#         if time.time() - start_time > 10:
#             break
#         if message['type'] == 'message':
#             ticks = json.loads(message['data'])
#             for tick in ticks:
#                 token = str(tick['instrument_token'])
#                 if token in candidate_tokens:
#                     price = tick['last_price']
#                     if token not in opening_candles:
#                         opening_candles[token] = {'o': price, 'h': price, 'l': price, 'c': price}
#                     else:
#                         opening_candles[token]['h'] = max(opening_candles[token]['h'], price)
#                         opening_candles[token]['l'] = min(opening_candles[token]['l'], price)
#                         opening_candles[token]['c'] = price
    
#     # 4. Analyze candles and build final watchlist
#     logger.info("ALGO: Analyzing 10s candles for Marubozu patterns...")
#     token_map = {str(v['instrument_token']): k for k, v in instrument_map.items()}
#     for token, candle in opening_candles.items():
#         symbol = token_map.get(token)
#         if not symbol: continue

#         if symbol in gainer_candidates and is_approx_marubozu(candle, 'bullish'):
#             logger.info(f"ALGO: {symbol} is a Bullish Marubozu. Adding to final watchlist.")
#             algo_state['final_watchlist'][symbol] = {'breakout_level': candle['h'], 'stock_data': gainer_candidates[symbol]}
        
#         if symbol in loser_candidates and is_approx_marubozu(candle, 'bearish'):
#             logger.info(f"ALGO: {symbol} is a Bearish Marubozu. Adding to final watchlist.")
#             algo_state['final_watchlist'][symbol] = {'breakdown_level': candle['l'], 'stock_data': loser_candidates[symbol]}

#     # 5. Continuously monitor for breakouts for the rest of the day
#     logger.info(f"ALGO: Monitoring {len(algo_state['final_watchlist'])} stocks for breakouts...")
#     for message in pubsub.listen():
#         if not is_algotrading_window_open():
#             logger.info("ALGO: Market closed. Stopping breakout monitor.")
#             break
#         if message['type'] == 'message':
#             ticks = json.loads(message['data'])
#             check_for_breakouts(account, kite, ticks, instrument_map)


# def check_for_breakouts(account, kite, ticks, instrument_map):
#     """Checks incoming ticks for breakouts on any stock in the final watchlist."""
#     for tick in ticks:
#         instrument_token = str(tick.get('instrument_token'))
#         if not instrument_token: continue
        
#         tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
#         if not tick_symbol: continue

#         if tick_symbol in algo_state['final_watchlist']:
#             with algo_state['lock']:
#                 if algo_state['daily_trades_placed'] >= 2:
#                     # Clear watchlist once limit is hit
#                     if algo_state['final_watchlist']:
#                         logger.info("ALGO: Trade limit reached. Clearing final watchlist.")
#                         algo_state['final_watchlist'] = {}
#                     return

#                 today_trades = AlgoTrade.objects.filter(entry_time__date=date.today())
#                 if not today_trades.filter(symbol=tick_symbol).exists():
#                     watch_data = algo_state['final_watchlist'][tick_symbol]
                    
#                     # Check for breakout (BUY)
#                     if 'breakout_level' in watch_data and tick['last_price'] >= watch_data['breakout_level']:
#                         logger.info(f"ALGO: BREAKOUT DETECTED for {tick_symbol}. Placing BUY order.")
#                         place_algo_trade(account, kite, watch_data['stock_data'], 'BUY')
#                         algo_state['daily_trades_placed'] += 1
#                         del algo_state['final_watchlist'][tick_symbol]

#                     # Check for breakdown (SELL)
#                     elif 'breakdown_level' in watch_data and tick['last_price'] <= watch_data['breakdown_level']:
#                         logger.info(f"ALGO: BREAKDOWN DETECTED for {tick_symbol}. Placing SELL order.")
#                         place_algo_trade(account, kite, watch_data['stock_data'], 'SELL')
#                         algo_state['daily_trades_placed'] += 1
#                         del algo_state['final_watchlist'][tick_symbol]
# def place_algo_trade(account, kite, stock, transaction_type):
#     try:
#         symbol = stock['symbol']
#         ltp = stock['ltp']
#         quantity = math.floor(account.algotrading_capital / ltp)
#         if quantity == 0:
#             logger.warning(f"ALGO: Insufficient capital for 1 share of {symbol}")
#             return

#         order_id = kite.place_order(
#             variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#             tradingsymbol=symbol, transaction_type=transaction_type,
#             quantity=quantity, product=kite.PRODUCT_MIS,
#             order_type=kite.ORDER_TYPE_MARKET,
#         )
#         AlgoTrade.objects.create(
#             symbol=symbol, transaction_type=transaction_type,
#             entry_price=ltp, quantity=quantity, entry_order_id=order_id,
#             status='PENDING_ENTRY'
#         )
#         logger.info(f"ALGO: ENTRY PLACED for {symbol}")
#     except Exception as e:
#         logger.error(f"ALGO: Failed ENTRY for {stock['symbol']}: {e}")


# def reconcile_entries(kite):
#     pending_entries = AlgoTrade.objects.filter(status='PENDING_ENTRY')
#     for trade in pending_entries:
#         try:
#             order_history = kite.order_history(trade.entry_order_id)
#             if not order_history: continue
#             last_order = order_history[-1]
#             if last_order['status'] == 'COMPLETE':
#                 trade.status = 'OPEN'
#                 trade.entry_price = last_order['average_price']
#                 trade.high_water_mark = trade.entry_price
#                 trade.low_water_mark = trade.entry_price
#                 trade.save()
#                 logger.info(f"ALGO: ENTRY RECONCILED for {trade.symbol}")
#             elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                 trade.status = 'FAILED'
#                 trade.save()
#                 logger.error(f"ALGO: Entry order for {trade.symbol} failed: {last_order.get('status_message', 'Unknown')}")
#         except Exception as e:
#             logger.error(f"ALGO: Reconcile error for entry {trade.symbol}: {e}")


# def monitor_trades(account, kite, ticks, instrument_map):
#     open_trades = AlgoTrade.objects.filter(status='OPEN')
#     if not open_trades: return

#     for tick in ticks:
#         instrument_token = str(tick.get('instrument_token'))
#         if not instrument_token: continue

#         tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
#         if not tick_symbol: continue

#         trade = open_trades.filter(symbol=tick_symbol).first()
#         if not trade: continue

#         stock_ltp = tick['last_price']

#         if trade.transaction_type == 'BUY':
#             trade.high_water_mark = max(trade.high_water_mark, stock_ltp)
#         else:
#             trade.low_water_mark = min(trade.low_water_mark, stock_ltp)
#         trade.save()

#         should_exit = False
#         if trade.transaction_type == 'BUY':
#             target = trade.entry_price * (1 + account.algotrading_target_percentage / 100)
#             stop_loss = trade.entry_price * (1 - account.algotrading_stoploss_percentage / 100)
#             trailing_sl = trade.high_water_mark * (1 - account.algotrading_trailing_stoploss_percentage / 100)
#             if stock_ltp >= target or stock_ltp <= stop_loss or stock_ltp <= trailing_sl:
#                 should_exit = True
#         else:
#             target = trade.entry_price * (1 - account.algotrading_target_percentage / 100)
#             stop_loss = trade.entry_price * (1 + account.algotrading_stoploss_percentage / 100)
#             trailing_sl = trade.low_water_mark * (1 + account.algotrading_trailing_stoploss_percentage / 100)
#             if stock_ltp <= target or stock_ltp >= stop_loss or stock_ltp >= trailing_sl:
#                 should_exit = True

#         if should_exit:
#             exit_trade(trade, kite)


# def exit_trade(trade, kite):
#     lock_key = f"exit_lock_{trade.id}"
#     if redis_client.set(lock_key, 'locked', nx=True, ex=60):
#         try:
#             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
#             order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                 quantity=trade.quantity, product=kite.PRODUCT_MIS,
#                 order_type=kite.ORDER_TYPE_MARKET
#             )
#             trade.status = 'PENDING_EXIT'
#             trade.exit_order_id = order_id
#             trade.save()
#             logger.info(f"ALGO: EXIT PLACED for {trade.symbol}")
#         except Exception as e:
#             logger.error(f"ALGO: Failed EXIT for {trade.symbol}: {e}")
#             redis_client.delete(lock_key)


# def reconcile_exits(kite):
#     pending_exits = AlgoTrade.objects.filter(status='PENDING_EXIT')
#     for trade in pending_exits:
#         try:
#             order_history = kite.order_history(trade.exit_order_id)
#             if not order_history: continue
#             last_order = order_history[-1]
#             if last_order['status'] == 'COMPLETE':
#                 trade.status = 'CLOSED'
#                 trade.exit_price = last_order['average_price']
#                 trade.exit_time = timezone.now()
#                 trade.pnl = (
#                                     trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (
#                                                                                                                                            trade.entry_price - trade.exit_price) * trade.quantity
#                 trade.save()
#                 logger.info(f"ALGO: EXIT RECONCILED for {trade.symbol}")
#                 redis_client.delete(f"exit_lock_{trade.id}")
#             elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                 logger.warning(f"ALGO: Exit order for {trade.symbol} failed. Reverting to OPEN.")
#                 trade.status = 'OPEN'
#                 trade.exit_order_id = None
#                 trade.save()
#                 redis_client.delete(f"exit_lock_{trade.id}")
#         except Exception as e:
#             logger.error(f"ALGO: Reconcile error for exit {trade.symbol}: {e}")


# def tick_listener(account, kite):
#     """Listens for real-time ticks to monitor for entries and exits."""
#     if not redis_client: return
#     pubsub = redis_client.pubsub()
#     pubsub.subscribe('ticks_channel')
#     logger.info("ALGO: Listening for real-time ticks...")

#     instrument_map_raw = redis_client.get('instrument_map')
#     instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

#     for message in pubsub.listen():
#         if message['type'] == 'message' and is_algotrading_window_open():
#             ticks = json.loads(message['data'])
#             check_for_breakouts(account, kite, ticks, instrument_map)
#             monitor_trades(account, kite, ticks, instrument_map)
# class Command(BaseCommand):
#     help = 'Starts the Algotrading Engine'

#     def handle(self, *args, **options):
#         self.stdout.write("Starting Algotrading Engine...")

#         superuser = User.objects.filter(is_superuser=True).first()
#         if not superuser:
#             self.stdout.write(self.style.ERROR("No superuser found."))
#             return

#         account = Account.objects.filter(user=superuser, is_master=True).first()
#         if not account or not account.access_token:
#             self.stdout.write(self.style.WARNING("Superuser master account not connected."))
#             return

#         kite = get_kite(account)
        
#         # Build the instrument map once at the start
#         instrument_map_raw = redis_client.get('instrument_map')
#         instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
        
#         daily_reset()

#         # Start the main strategy engine in a background thread
#         strategy_thread = threading.Thread(target=execute_opening_range_strategy, args=(account, kite, instrument_map), daemon=True)
#         strategy_thread.start()

#         self.stdout.write(self.style.SUCCESS("Algotrading engine is running."))

#         while True:
#             reconcile_entries(kite)
#             reconcile_exits(kite)
#             time.sleep(5)