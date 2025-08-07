# import logging
# import threading
# import time
# import json
# import redis
# import math
# import pytz
# from datetime import date, datetime, time as dt_time, timedelta
# from concurrent.futures import ThreadPoolExecutor
# from django.core.management.base import BaseCommand
# from django.db import transaction, models
# from django.contrib.auth.models import User
# from trading.models import Account, AlgoTrade
# from trading.utils import get_redis_connection, get_kite
# from django.conf import settings
# from django.utils import timezone
# from kiteconnect import exceptions as kite_exceptions
# from tenacity import retry, stop_after_attempt, wait_exponential

# logger = logging.getLogger(__name__)
# redis_client = get_redis_connection()

# # --- Global state for managing all client threads ---
# running_client_threads = {}
# master_lock = threading.Lock()

# def is_trading_window_open(account):
#     """Checks if the current time is within the user-defined trading window."""
#     ist = pytz.timezone('Asia/Kolkata')
#     now = datetime.now(ist)
#     return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5

# class TradingClient:
#     """
#     Manages trading logic for a single client account with strict trade limit enforcement.
#     """
#     def __init__(self, account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.lock = threading.Lock()
#         self.is_running = True
#         self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
#         self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
#         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
#         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
#         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{date.today()}"
#         self.last_reset_date = None

#         if not redis_client:
#             logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
#             self.is_running = False
#         elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
#             logger.error(f"ALGO ({self.account.user.username}): Invalid account configuration. Disabling thread.")
#             self.is_running = False

#     def daily_reset(self):
#         """Resets all Redis state for a new trading day with a single pipeline."""
#         today = date.today()
#         if self.last_reset_date != today:
#             logger.info(f"ALGO ({self.account.user.username}): New day. Resetting state.")
#             try:
#                 pipe = redis_client.pipeline()
#                 pipe.delete(
#                     self.gainer_watchlist_key,
#                     self.loser_watchlist_key,
#                     self.exiting_trades_key,
#                     self.monitored_symbols_key,
#                     f"trade_count:{self.account.id}:{today}:BUY",
#                     f"trade_count:{self.account.id}:{today}:SELL",
#                     f"traded_symbols:{self.account.id}:{today - timedelta(days=1)}"
#                 )
#                 pipe.expire(self.gainer_watchlist_key, 35000)
#                 pipe.expire(self.loser_watchlist_key, 35000)
#                 pipe.expire(self.exiting_trades_key, 35000)
#                 pipe.expire(self.monitored_symbols_key, 35000)
#                 pipe.expire(self.traded_symbols_key, 35000)
#                 pipe.execute()
#                 self.last_reset_date = today
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
#     def check_and_increment_trade_count(self, trade_type):
#         """
#         Atomically checks and increments trade count using Redis Lua script.
#         Returns True if increment is allowed, False otherwise.
#         """
#         key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
#         max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day
#         lua_script = """
#         local key = KEYS[1]
#         local max_trades = tonumber(ARGV[1])
#         local count = redis.call('GET', key)
#         count = count and tonumber(count) or 0
#         if count < max_trades then
#             redis.call('INCR', key)
#             redis.call('EXPIRE', key, 35000)
#             return 1
#         end
#         return 0
#         """
#         try:
#             result = redis_client.eval(lua_script, 1, key, max_trades)
#             return bool(result)
#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
#             return False

#     def wait_until(self, target_time):
#         """Waits until the specified time in IST, respecting weekends and date changes."""
#         ist = pytz.timezone('Asia/Kolkata')
#         while self.is_running:
#             now = datetime.now(ist)
#             if now.weekday() >= 5 or now.date() > date.today():
#                 return False
#             if now.time() >= target_time:
#                 return True
#             time.sleep(getattr(settings, 'WAIT_CHECK_INTERVAL', 0.1))
#         return False

#     def populate_short_watchlist(self):
#         """Populates the short watchlist based on top losers."""
#         if not redis_client or not self.wait_until(self.account.short_entry_start_time):
#             return

#         while self.is_running:
#             try:
#                 if self.get_trade_count('SELL') >= self.account.max_sell_trades_per_day:
#                     redis_client.delete(self.loser_watchlist_key)
#                     time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
#                     continue

#                 top_losers_raw = redis_client.get('top_losers')
#                 losers_list = json.loads(top_losers_raw) if top_losers_raw else []
#                 loser_candidates = [l for l in losers_list if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]

#                 if self.account.use_sector_filter:
#                     bottom_sectors_raw = redis_client.get('bottom_sectors')
#                     bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
#                     top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
#                     loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]

#                 pipe = redis_client.pipeline()
#                 for loser in loser_candidates:
#                     pipe.hset(self.loser_watchlist_key, loser['symbol'], json.dumps(loser))
#                 pipe.expire(self.loser_watchlist_key, 35000)
#                 pipe.execute()
#                 time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis error in populate_short_watchlist: {e}")
#                 time.sleep(0.1)
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}")
#                 time.sleep(0.1)

#     def populate_long_watchlist(self):
#         """Populates the long watchlist based on top gainers."""
#         if not redis_client or not self.wait_until(self.account.long_entry_start_time):
#             return

#         while self.is_running:
#             try:
#                 if self.get_trade_count('BUY') >= self.account.max_buy_trades_per_day:
#                     redis_client.delete(self.gainer_watchlist_key)
#                     time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
#                     continue

#                 top_gainers_raw = redis_client.get('top_gainers')
#                 gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
#                 gainer_candidates = [g for g in gainers_list if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]

#                 if self.account.use_sector_filter:
#                     top_sectors_raw = redis_client.get('top_sectors')
#                     top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
#                     top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
#                     gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]

#                 pipe = redis_client.pipeline()
#                 for gainer in gainer_candidates:
#                     pipe.hset(self.gainer_watchlist_key, gainer['symbol'], json.dumps(gainer))
#                 pipe.expire(self.gainer_watchlist_key, 35000)
#                 pipe.execute()
#                 time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis error in populate_long_watchlist: {e}")
#                 time.sleep(0.1)
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}")
#                 time.sleep(0.1)

#     def get_trade_count(self, trade_type):
#         """Gets the current trade count from Redis."""
#         try:
#             key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
#             count = redis_client.get(key)
#             return int(count) if count else 0
#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Redis error in get_trade_count: {e}")
#             return 0

#     def check_for_breakouts(self, ticks, instrument_map, today_traded_symbols, trade_counts):
#         """
#         Checks for breakout conditions with strict trade limit enforcement.
#         """
#         with self.lock:
#             try:
#                 total_trades = trade_counts.get('BUY', 0) + trade_counts.get('SELL', 0)
#                 if total_trades >= self.account.max_total_trades_per_day:
#                     logger.warning(f"ALGO ({self.account.user.username}): Total trade limit reached.")
#                     return

#                 for tick in ticks:
#                     tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
#                     if not tick_symbol or tick_symbol in today_traded_symbols:
#                         continue

#                     if trade_counts.get('BUY', 0) < self.account.max_buy_trades_per_day:
#                         stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
#                         if stock_data_raw:
#                             stock_to_watch = json.loads(stock_data_raw)
#                             if tick['last_price'] >= stock_to_watch['day_high']:
#                                 if self.check_and_increment_trade_count('BUY'):
#                                     self.place_algo_trade(stock_to_watch, 'BUY')
#                                     redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
#                                 else:
#                                     logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit exceeded for {tick_symbol}")

#                     if trade_counts.get('SELL', 0) < self.account.max_sell_trades_per_day:
#                         stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
#                         if stock_data_raw:
#                             stock_to_watch = json.loads(stock_data_raw)
#                             if tick['last_price'] <= stock_to_watch['day_low']:
#                                 if self.check_and_increment_trade_count('SELL'):
#                                     self.place_algo_trade(stock_to_watch, 'SELL')
#                                     redis_client.hdel(self.loser_watchlist_key, tick_symbol)
#                                 else:
#                                     logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit exceeded for {tick_symbol}")
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis error in check_for_breakouts: {e}")
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}")

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
#     def place_order_with_retry(self, **kwargs):
#         """Places an order with retry logic."""
#         return self.kite.place_order(**kwargs)

#     def place_algo_trade(self, stock, transaction_type):
#         """Places an algo trade with strict trade limit re-validation."""
#         try:
#             total_trades = self.get_trade_count('BUY') + self.get_trade_count('SELL')
#             if total_trades >= self.account.max_total_trades_per_day:
#                 logger.warning(f"ALGO ({self.account.user.username}): Total trade limit reached in place_algo_trade.")
#                 return

#             if transaction_type == 'BUY' and self.get_trade_count('BUY') >= self.account.max_buy_trades_per_day:
#                 logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached for {stock['symbol']}")
#                 return
#             if transaction_type == 'SELL' and self.get_trade_count('SELL') >= self.account.max_sell_trades_per_day:
#                 logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached for {stock['symbol']}")
#                 return

#             symbol = stock['symbol']
#             ltp = stock['ltp']
#             quantity = math.floor(self.account.algotrading_capital / ltp)
#             if quantity == 0:
#                 logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}")
#                 return

#             index_symbol, index_at_entry = None, None
#             if self.account.use_index_exit:
#                 index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
#                 if index_symbol:
#                     try:
#                         full_index_symbol = f"NSE:{index_symbol}" if not index_symbol.startswith("NSE:") else index_symbol
#                         quote = self.kite.quote(full_index_symbol)
#                         index_at_entry = quote[full_index_symbol]['last_price']
#                     except Exception as e:
#                         logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Reverting to stock-based exit. Error: {e}")
#                         index_symbol, index_at_entry = None, None
#                 else:
#                     logger.warning(f"ALGO ({self.account.user.username}): No index mapping for {symbol}. Using stock-based exit.")

#             order_id = self.place_order_with_retry(
#                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
#                 tradingsymbol=symbol, transaction_type=transaction_type,
#                 quantity=quantity, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_MARKET,
#             )
#             with transaction.atomic():
#                 AlgoTrade.objects.create(
#                     account=self.account, symbol=symbol, transaction_type=transaction_type,
#                     entry_price=ltp, quantity=quantity, entry_order_id=order_id,
#                     status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry,
#                 )
#             redis_client.sadd(self.traded_symbols_key, symbol)
#             redis_client.expire(self.traded_symbols_key, 35000)
#             logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")
#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Redis error in place_algo_trade: {e}")
#             redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")
#             redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
#     def get_open_trades_from_db(self):
#         """Fetches open trades from the database with retry logic."""
#         return AlgoTrade.objects.filter(account=self.account, status='OPEN')

#     def monitor_trades(self, ticks, instrument_map):
#         """Monitors open trades for exit conditions."""
#         try:
#             open_trades = self.get_open_trades_from_db()
#             if not open_trades:
#                 return

#             exiting_trades = redis_client.smembers(self.exiting_trades_key)
#             for trade in open_trades:
#                 if str(trade.id) in exiting_trades:
#                     continue

#                 stock_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.symbol), None)
#                 if stock_tick:
#                     self.monitor_stock_exit(trade, stock_tick['last_price'])

#                 if self.account.use_index_exit and trade.index_symbol:
#                     index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
#                     if index_tick:
#                         self.monitor_index_exit(trade, index_tick['last_price'])
#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Redis error in monitor_trades: {e}")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}")

#     def monitor_stock_exit(self, trade, stock_ltp):
#         """Checks and acts on stock-based exit conditions with optimistic locking."""
#         try:
#             should_exit, exit_reason = False, ""
#             with transaction.atomic():
#                 trade_to_update = AlgoTrade.objects.get(id=trade.id)
#                 if trade_to_update.transaction_type == 'BUY':
#                     trade_to_update.high_water_mark = max(trade_to_update.high_water_mark or stock_ltp, stock_ltp)
#                 else:
#                     trade_to_update.low_water_mark = min(trade_to_update.low_water_mark or stock_ltp, stock_ltp)
#                 trade_to_update.save()
#                 trade.refresh_from_db()

#                 if trade.transaction_type == 'BUY':
#                     target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
#                     stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
#                     trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
#                     if stock_ltp >= target:
#                         should_exit, exit_reason = True, "Stock Target Hit"
#                     elif stock_ltp <= stop_loss:
#                         should_exit, exit_reason = True, "Stock Stop Loss Hit"
#                     elif stock_ltp <= trailing_sl:
#                         should_exit, exit_reason = True, "Stock Trailing SL Hit"
#                 else:  # SELL
#                     target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
#                     stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
#                     trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)
#                     if stock_ltp <= target:
#                         should_exit, exit_reason = True, "Stock Target Hit"
#                     elif stock_ltp >= stop_loss:
#                         should_exit, exit_reason = True, "Stock Stop Loss Hit"
#                     elif stock_ltp >= trailing_sl:
#                         should_exit, exit_reason = True, "Stock Trailing SL Hit"

#             if should_exit:
#                 logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
#                 self.exit_trade(trade)
#         except AlgoTrade.DoesNotExist:
#             logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer exists for stock exit monitoring.")
#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Redis error in monitor_stock_exit: {e}")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}")

#     def monitor_index_exit(self, trade, index_ltp):
#         """Checks and acts on index-based exit conditions with optimistic locking."""
#         try:
#             should_exit, exit_reason = False, ""
#             with transaction.atomic():
#                 trade_to_update = AlgoTrade.objects.get(id=trade.id)
#                 if trade_to_update.transaction_type == 'BUY':
#                     trade_to_update.index_high_water_mark = max(trade_to_update.index_high_water_mark or index_ltp, index_ltp)
#                 else:
#                     trade_to_update.index_low_water_mark = min(trade_to_update.index_low_water_mark or index_ltp, index_ltp)
#                 trade_to_update.save()
#                 trade.refresh_from_db()

#                 if trade.transaction_type == 'BUY':
#                     target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
#                     stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
#                     trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)
#                     if index_ltp >= target:
#                         should_exit, exit_reason = True, "Index Target Hit"
#                     elif index_ltp <= stop_loss:
#                         should_exit, exit_reason = True, "Index Stop Loss Hit"
#                     elif index_ltp <= trailing_sl:
#                         should_exit, exit_reason = True, "Index Trailing SL Hit"
#                 else:  # SELL
#                     target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
#                     stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
#                     trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
#                     if index_ltp <= target:
#                         should_exit, exit_reason = True, "Index Target Hit"
#                     elif index_ltp >= stop_loss:
#                         should_exit, exit_reason = True, "Index Stop Loss Hit"
#                     elif index_ltp >= trailing_sl:
#                         should_exit, exit_reason = True, "Index Trailing SL Hit"

#             if should_exit:
#                 logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
#                 self.exit_trade(trade)
#         except AlgoTrade.DoesNotExist:
#             logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer exists for index exit monitoring.")
#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Redis error in monitor_index_exit: {e}")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}")

#     def exit_trade(self, trade):
#         """Places an exit order and flags the trade as exiting in Redis."""
#         try:
#             redis_client.sadd(self.exiting_trades_key, trade.id)
#             lock_key = f"exit_lock_{trade.id}"
#             if redis_client.set(lock_key, 'locked', nx=True, ex=60):
#                 try:
#                     exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
#                     order_id = self.place_order_with_retry(
#                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
#                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                         order_type=self.kite.ORDER_TYPE_MARKET
#                     )
#                     with transaction.atomic():
#                         trade_to_update = AlgoTrade.objects.get(id=trade.id)
#                         trade_to_update.status = 'PENDING_EXIT'
#                         trade_to_update.exit_order_id = order_id
#                         trade_to_update.save()
#                     logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}")
#                 except Exception as e:
#                     logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}")
#                     redis_client.srem(self.exiting_trades_key, trade.id)
#                     redis_client.delete(lock_key)
#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Redis error in exit_trade: {e}")
#             redis_client.srem(self.exiting_trades_key, trade.id)
#             redis_client.delete(lock_key)

#     @transaction.atomic
#     def reconcile_trades(self):
#         """Reconciles trade statuses and updates Redis state."""
#         if not self.kite:
#             return
#         try:
#             # Reconcile Entries
#             pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
#             for trade in pending_entries:
#                 try:
#                     order_history = self.kite.order_history(trade.entry_order_id)
#                     if not order_history:
#                         continue
#                     last_order = order_history[-1]
#                     if last_order['status'] == 'COMPLETE':
#                         trade.status = 'OPEN'
#                         trade.entry_price = last_order['average_price']
#                         trade.high_water_mark = trade.entry_price
#                         trade.low_water_mark = trade.entry_price
#                         if trade.index_at_entry:
#                             trade.index_high_water_mark = trade.index_at_entry
#                             trade.index_low_water_mark = trade.index_at_entry
#                         trade.save()
#                         redis_client.sadd(self.monitored_symbols_key, trade.symbol)
#                         if trade.index_symbol:
#                             redis_client.sadd(self.monitored_symbols_key, trade.index_symbol)
#                         logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}")
#                     elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                         trade.status = 'FAILED'
#                         trade.save()
#                         redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{trade.transaction_type}")
#                         logger.warning(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} failed. Trade count reverted.")
#                 except redis.exceptions.ConnectionError as e:
#                     logger.error(f"ALGO ({self.account.user.username}): Redis error in reconcile_trades (entry): {e}")
#                 except Exception as e:
#                     logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

#             # Reconcile Exits
#             pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
#             for trade in pending_exits:
#                 try:
#                     order_history = self.kite.order_history(trade.exit_order_id)
#                     if not order_history:
#                         continue
#                     last_order = order_history[-1]
#                     if last_order['status'] == 'COMPLETE' or last_order['status'] in ['REJECTED', 'CANCELLED']:
#                         if last_order['status'] == 'COMPLETE':
#                             trade.status = 'CLOSED'
#                             trade.exit_price = last_order['average_price']
#                             trade.exit_time = timezone.now()
#                             trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
#                         else:
#                             trade.status = 'OPEN'
#                             trade.exit_order_id = None
#                         trade.save()
#                         redis_client.srem(self.exiting_trades_key, trade.id)
#                         if trade.status == 'CLOSED':
#                             redis_client.srem(self.monitored_symbols_key, trade.symbol)
#                             if trade.index_symbol:
#                                 redis_client.srem(self.monitored_symbols_key, trade.index_symbol)
#                         logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol}")
#                 except redis.exceptions.ConnectionError as e:
#                     logger.error(f"ALGO ({self.account.user.username}): Redis error in reconcile_trades (exit): {e}")
#                 except Exception as e:
#                     logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}")

#     def run(self):
#         """Main run loop for the client thread."""
#         if not self.is_running:
#             return
#         logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
#         self.daily_reset()

#         watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
#         watchlist_thread.start()

#         while self.is_running:
#             try:
#                 if is_trading_window_open(self.account):
#                     self.reconcile_trades()
#                 time.sleep(getattr(settings, 'RECONCILE_INTERVAL', 10))
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis error in run loop: {e}")
#                 time.sleep(0.1)
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Unhandled error in run loop: {e}")
#                 time.sleep(0.1)

#         logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")

#     def update_watchlist(self):
#         """Starts threads for populating long and short watchlists."""
#         self.daily_reset()
#         short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
#         long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
#         short_watchlist_thread.start()
#         long_watchlist_thread.start()

# def master_tick_listener():
#     """Master tick listener that efficiently distributes ticks to clients."""
#     if not redis_client:
#         logger.error("ALGO: Redis client unavailable. Stopping master tick listener.")
#         return

#     while True:
#         try:
#             pubsub = redis_client.pubsub()
#             pubsub.subscribe('ticks_channel')
#             logger.info("ALGO: Master Tick Listener subscribed to Redis channel.")

#             instrument_map_raw = redis_client.get('instrument_map')
#             instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

#             for message in pubsub.listen():
#                 if message['type'] != 'message':
#                     continue

#                 ticks = json.loads(message['data'])
#                 with master_lock:
#                     active_clients = list(running_client_threads.values())
#                     if not active_clients:
#                         continue

#                     pipe = redis_client.pipeline()
#                     today = date.today()
#                     client_data_map = {}
#                     for client_data in active_clients:
#                         acc_id = client_data['instance'].account.id
#                         if not is_trading_window_open(client_data['instance'].account):
#                             continue
#                         client_data_map[acc_id] = {
#                             'gainer_keys': pipe.hkeys(client_data['instance'].gainer_watchlist_key),
#                             'loser_keys': pipe.hkeys(client_data['instance'].loser_watchlist_key),
#                             'monitored_symbols': pipe.smembers(client_data['instance'].monitored_symbols_key),
#                             'buy_count': pipe.get(f"trade_count:{acc_id}:{today}:BUY"),
#                             'sell_count': pipe.get(f"trade_count:{acc_id}:{today}:SELL"),
#                             'traded_symbols': pipe.smembers(f"traded_symbols:{acc_id}:{today}")
#                         }
#                     results = pipe.execute()

#                     for acc_id, data in client_data_map.items():
#                         client_data = next(c for c in active_clients if c['instance'].account.id == acc_id)
#                         client_instance = client_data['instance']
#                         idx = list(client_data_map.keys()).index(acc_id) * 6
#                         # Convert all results to lists and combine into a set
#                         gainer_keys = results[idx] or []  # hkeys returns list
#                         loser_keys = results[idx + 1] or []  # hkeys returns list
#                         monitored_symbols = list(results[idx + 2] or [])  # smembers returns set, convert to list
#                         watched_symbols = set(gainer_keys + loser_keys + monitored_symbols)
#                         relevant_ticks = [
#                             tick for tick in ticks
#                             if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in watched_symbols
#                         ]
#                         if relevant_ticks:
#                             trade_counts = {
#                                 'BUY': int(results[idx + 3]) if results[idx + 3] else 0,
#                                 'SELL': int(results[idx + 4]) if results[idx + 4] else 0,
#                             }
#                             client_instance.check_for_breakouts(
#                                 relevant_ticks,
#                                 instrument_map,
#                                 set(results[idx + 5] or []),
#                                 trade_counts
#                             )
#                             client_instance.monitor_trades(relevant_ticks, instrument_map)

#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
#             time.sleep(getattr(settings, 'TICK_LISTENER_RECONNECT_INTERVAL', 0.5))
#         except Exception as e:
#             logger.error(f"ALGO: An unexpected error occurred in tick listener: {e}. Restarting...")
#             time.sleep(getattr(settings, 'TICK_LISTENER_RECONNECT_INTERVAL', 1))

# class Command(BaseCommand):
#     help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

#     def handle(self, *args, **options):
#         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

#         master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
#         master_tick_thread.start()

#         with ThreadPoolExecutor(max_workers=100) as executor:
#             while True:
#                 self.stdout.write("Checking for active algo clients...")
#                 with master_lock:
#                     active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
#                     active_account_ids = {acc.id for acc in active_accounts}

#                     for account_id, client_data in list(running_client_threads.items()):
#                         if account_id not in active_account_ids:
#                             self.stdout.write(f"Stopping thread for account {account_id}...")
#                             client_data['instance'].is_running = False
#                             del running_client_threads[account_id]

#                     for account in active_accounts:
#                         if account.id not in running_client_threads:
#                             self.stdout.write(f"Submitting new thread for account {account.id} ({account.user.username})...")
#                             client_instance = TradingClient(account)
#                             future = executor.submit(client_instance.run)
#                             running_client_threads[account.id] = {
#                                 'future': future,
#                                 'instance': client_instance
#                             }

#                 self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
#                 time.sleep(getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))
# =============================================================================
# trading/management/commands/run_algotrading.py
# =============================================================================
import logging
import threading
import time
import json
import redis
import math
import pytz
from datetime import date, datetime, time as dt_time, timedelta
from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand
from django.db import transaction, models
from django.contrib.auth.models import User
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection
from django.conf import settings
from django.utils import timezone
from kiteconnect import exceptions as kite_exceptions
from tenacity import retry, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Global state for managing all client threads ---
running_client_threads = {}
master_lock = threading.Lock()

def is_trading_window_open(account):
    """Checks if the current time is within the user-defined trading window."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5

class TradingClient:
    """
    An object to manage the trading logic for a single client account.
    This class is designed to be stateless and resilient.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{date.today()}"
        self.last_reset_date = None

        if not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Invalid account configuration. Disabling thread.")
            self.is_running = False

    def daily_reset(self):
        """Resets all Redis state for a new trading day."""
        today = date.today()
        if self.last_reset_date != today:
            logger.info(f"ALGO ({self.account.user.username}): New day. Resetting state.")
            try:
                pipe = redis_client.pipeline()
                pipe.delete(self.gainer_watchlist_key, self.loser_watchlist_key, self.exiting_trades_key, self.monitored_symbols_key)
                pipe.delete(f"trade_count:{self.account.id}:{today}:BUY", f"trade_count:{self.account.id}:{today}:SELL")
                yesterday_key = f"traded_symbols:{self.account.id}:{date.today() - timedelta(days=1)}"
                pipe.delete(yesterday_key)
                pipe.execute()
                self.last_reset_date = today
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    def get_trade_count(self, trade_type):
        """Gets the current trade count for a specific type from Redis, with retry logic."""
        key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
        count = redis_client.get(key)
        return int(count) if count else 0

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    def increment_trade_count(self, trade_type):
        """Atomically increments the trade count in Redis, with retry logic."""
        key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
        count = redis_client.incr(key)
        redis_client.expire(key, 86400)
        return count

    def wait_until(self, target_time):
        """Waits until the specified time in IST, respecting weekends."""
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5: return False
            if now.time() >= target_time: return True
            time.sleep(1)
        return False

    def update_watchlist(self):
        """Starts the separate threads for populating long and short watchlists."""
        self.daily_reset()
        short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
        short_watchlist_thread.start()
        long_watchlist_thread.start()

    def populate_short_watchlist(self):
        if not self.wait_until(self.account.short_entry_start_time): return
        
        while self.is_running:
            try:
                if self.get_trade_count('SELL') >= self.account.max_sell_trades_per_day:
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(60)
                    continue

                top_losers_raw = redis_client.get('top_losers')
                losers_list = json.loads(top_losers_raw) if top_losers_raw else []
                
                loser_candidates = [l for l in losers_list if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]
                
                if self.account.use_sector_filter:
                    bottom_sectors_raw = redis_client.get('bottom_sectors')
                    bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                    top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                    loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]

                for loser in loser_candidates:
                    redis_client.hset(self.loser_watchlist_key, loser['symbol'], json.dumps(loser))
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}")
                time.sleep(30)

    def populate_long_watchlist(self):
        if not self.wait_until(self.account.long_entry_start_time): return

        while self.is_running:
            try:
                if self.get_trade_count('BUY') >= self.account.max_buy_trades_per_day:
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(60)
                    continue

                top_gainers_raw = redis_client.get('top_gainers')
                gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                gainer_candidates = [g for g in gainers_list if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]

                if self.account.use_sector_filter:
                    top_sectors_raw = redis_client.get('top_sectors')
                    top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                    top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                    gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]

                for gainer in gainer_candidates:
                    redis_client.hset(self.gainer_watchlist_key, gainer['symbol'], json.dumps(gainer))
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}")
                time.sleep(30)

    def check_for_breakouts(self, ticks, instrument_map, today_traded_symbols, trade_counts):
        """
        Checks for breakout conditions using pre-fetched data and an atomic increment for the final check.
        """
        with self.lock:
            try:
                buy_trades_placed = trade_counts.get('BUY', 0)
                sell_trades_placed = trade_counts.get('SELL', 0)
                total_trades = buy_trades_placed + sell_trades_placed

                if total_trades >= self.account.max_total_trades_per_day:
                    return
                
                for tick in ticks:
                    tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
                    if not tick_symbol or tick_symbol in today_traded_symbols: continue

                    if buy_trades_placed < self.account.max_buy_trades_per_day:
                        stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] >= stock_to_watch['day_high']:
                                if self.increment_trade_count('BUY') <= self.account.max_buy_trades_per_day:
                                    self.place_algo_trade(stock_to_watch, 'BUY')
                                    redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                                else:
                                    redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:BUY")

                    if sell_trades_placed < self.account.max_sell_trades_per_day:
                        stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] <= stock_to_watch['day_low']:
                                if self.increment_trade_count('SELL') <= self.account.max_sell_trades_per_day:
                                    self.place_algo_trade(stock_to_watch, 'SELL')
                                    redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                                else:
                                    redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:SELL")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10), reraise=True)
    def place_order_with_retry(self, **kwargs):
        """Places an order with retry logic."""
        return self.kite.place_order(**kwargs)

    def place_algo_trade(self, stock, transaction_type):
        """Places an algo trade and updates all necessary Redis state."""
        try:
            symbol = stock['symbol']
            ltp = stock['ltp']
            quantity = math.floor(self.account.algotrading_capital / ltp)
            if quantity == 0:
                logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}")
                return

            index_symbol, index_at_entry = None, None
            if self.account.use_index_exit:
                index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                if index_symbol:
                    try:
                        full_index_symbol = f"NSE:{index_symbol}" if not index_symbol.startswith("NSE:") else index_symbol
                        quote = self.kite.quote(full_index_symbol)
                        index_at_entry = quote[full_index_symbol]['last_price']
                    except Exception as e:
                        logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Reverting to stock-based exit. Error: {e}")
                        index_symbol, index_at_entry = None, None
                else:
                    logger.warning(f"ALGO ({self.account.user.username}): No index mapping for {symbol}. Using stock-based exit.")

            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            AlgoTrade.objects.create(
                account=self.account, symbol=symbol, transaction_type=transaction_type,
                entry_price=ltp, quantity=quantity, entry_order_id=order_id,
                status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry,
            )
            redis_client.sadd(self.traded_symbols_key, symbol)
            redis_client.expire(self.traded_symbols_key, 86400)
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def get_open_trades_from_db(self):
        """Fetches open trades from the database with retry logic."""
        return AlgoTrade.objects.filter(account=self.account, status='OPEN')

    def monitor_trades(self, ticks, instrument_map):
        """Monitors open trades for exit conditions."""
        try:
            open_trades = self.get_open_trades_from_db()
            if not open_trades: return
            
            exiting_trades = redis_client.smembers(self.exiting_trades_key)

            for trade in open_trades:
                if str(trade.id) in exiting_trades:
                    continue

                stock_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.symbol), None)
                if stock_tick:
                    self.monitor_stock_exit(trade, stock_tick['last_price'])
                
                if self.account.use_index_exit and trade.index_symbol:
                    if str(trade.id) in redis_client.smembers(self.exiting_trades_key):
                        continue
                    
                    index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
                    if index_tick:
                        self.monitor_index_exit(trade, index_tick['last_price'])
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}")

    def monitor_stock_exit(self, trade, stock_ltp):
        """Checks and acts on stock-based exit conditions (target, stop loss, trailing SL)."""
        try:
            # Atomically update the watermark in the database
            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if trade_to_update.transaction_type == 'BUY':
                    trade_to_update.high_water_mark = max(trade_to_update.high_water_mark or stock_ltp, stock_ltp)
                else:
                    trade_to_update.low_water_mark = min(trade_to_update.low_water_mark or stock_ltp, stock_ltp)
                trade_to_update.save()
                # Refresh the local trade object with the new watermark
                trade.refresh_from_db()

            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp >= target: should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp <= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp <= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"
            else:  # SELL
                target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp <= target: should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp >= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp >= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except AlgoTrade.DoesNotExist:
            logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer exists for stock exit monitoring.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}")

    def monitor_index_exit(self, trade, index_ltp):
        """Checks and acts on index-based exit conditions."""
        try:
            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if trade_to_update.transaction_type == 'BUY':
                    trade_to_update.index_high_water_mark = max(trade_to_update.index_high_water_mark or index_ltp, index_ltp)
                else:
                    trade_to_update.index_low_water_mark = min(trade_to_update.index_low_water_mark or index_ltp, index_ltp)
                trade_to_update.save()
                trade.refresh_from_db()

            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)
                if index_ltp >= target: should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp <= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp <= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"
            else:  # SELL
                target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                if index_ltp <= target: should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp >= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp >= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except AlgoTrade.DoesNotExist:
            logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer exists for index exit monitoring.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}")
    
    def exit_trade(self, trade):
        """Places an exit order and immediately flags the trade as exiting in Redis."""
        redis_client.sadd(self.exiting_trades_key, trade.id)
        lock_key = f"exit_lock_{trade.id}"
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )
                with transaction.atomic():
                    trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    trade_to_update.status = 'PENDING_EXIT'
                    trade_to_update.exit_order_id = order_id
                    trade_to_update.save()
                logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}")
                redis_client.srem(self.exiting_trades_key, trade.id) # Revert the flag if order placement fails
                redis_client.delete(lock_key)

    @transaction.atomic
    def reconcile_trades(self):
        if not self.kite: return
        try:
            # Reconcile Entries
            pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
            for trade in pending_entries:
                try:
                    order_history = self.kite.order_history(trade.entry_order_id)
                    if not order_history: continue
                    last_order = order_history[-1]
                    if last_order['status'] == 'COMPLETE':
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        trade.high_water_mark = trade.entry_price
                        trade.low_water_mark = trade.entry_price
                        if trade.index_at_entry:
                            trade.index_high_water_mark = trade.index_at_entry
                            trade.index_low_water_mark = trade.index_at_entry
                        trade.save()
                        redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            redis_client.sadd(self.monitored_symbols_key, trade.index_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}")
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'FAILED'
                        trade.save()
                        redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{trade.transaction_type}")
                        logger.warning(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} failed. Trade count reverted.")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

            # Reconcile Exits
            pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
            for trade in pending_exits:
                try:
                    order_history = self.kite.order_history(trade.exit_order_id)
                    if not order_history: continue
                    last_order = order_history[-1]
                    if last_order['status'] == 'COMPLETE' or last_order['status'] in ['REJECTED', 'CANCELLED']:
                        if last_order['status'] == 'COMPLETE':
                            trade.status = 'CLOSED'
                            trade.exit_price = last_order['average_price']
                            trade.exit_time = timezone.now()
                            trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                        else:
                            trade.status = 'OPEN'
                            trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        if trade.status == 'CLOSED':
                            redis_client.srem(self.monitored_symbols_key, trade.symbol)
                            if trade.index_symbol:
                                redis_client.srem(self.monitored_symbols_key, trade.index_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol}")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}")

    def run(self):
        """The main run loop for the client thread."""
        if not self.is_running: return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        self.daily_reset()

        watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
        watchlist_thread.start()

        while self.is_running:
            try:
                if is_trading_window_open(self.account):
                    self.reconcile_trades()
                time.sleep(10)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Unhandled error in run loop: {e}")
                time.sleep(30)
        
        logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")

def master_tick_listener():
    """A single, master tick listener that efficiently pre-fetches data and distributes ticks."""
    if not redis_client: return
    
    while True:
        try:
            pubsub = redis_client.pubsub()
            pubsub.subscribe('ticks_channel')
            logger.info("ALGO: Master Tick Listener subscribed to Redis channel.")

            instrument_map_raw = redis_client.get('instrument_map')
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

            for message in pubsub.listen():
                if message['type'] == 'message':
                    ticks = json.loads(message['data'])
                    
                    with master_lock:
                        all_watched_symbols = set()
                        traded_symbols_by_account = {}
                        trade_counts_by_account = {}
                        
                        active_clients = list(running_client_threads.values())
                        
                        pipe = redis_client.pipeline()
                        today = date.today()
                        for client_data in active_clients:
                            acc_id = client_data['instance'].account.id
                            pipe.hkeys(client_data['instance'].gainer_watchlist_key)
                            pipe.hkeys(client_data['instance'].loser_watchlist_key)
                            pipe.smembers(client_data['instance'].monitored_symbols_key)
                            pipe.get(f"trade_count:{acc_id}:{today}:BUY")
                            pipe.get(f"trade_count:{acc_id}:{today}:SELL")
                            pipe.smembers(f"traded_symbols:{acc_id}:{today}")
                        
                        results = pipe.execute()
                        
                        for i, client_data in enumerate(active_clients):
                            acc_id = client_data['instance'].account.id
                            all_watched_symbols.update(results[i*6])
                            all_watched_symbols.update(results[i*6+1])
                            all_watched_symbols.update(results[i*6+2])
                            trade_counts_by_account[acc_id] = {
                                'BUY': int(results[i*6+3]) if results[i*6+3] else 0,
                                'SELL': int(results[i*6+4]) if results[i*6+4] else 0,
                            }
                            traded_symbols_by_account[acc_id] = results[i*6+5]

                        relevant_ticks = [
                            tick for tick in ticks 
                            if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in all_watched_symbols
                        ]

                        if relevant_ticks:
                            for client_data in active_clients:
                                client_instance = client_data['instance']
                                if is_trading_window_open(client_instance.account):
                                    client_instance.check_for_breakouts(
                                        relevant_ticks, 
                                        instrument_map,
                                        traded_symbols_by_account.get(client_instance.account.id, set()),
                                        trade_counts_by_account.get(client_instance.account.id, {})
                                    )
                                    client_instance.monitor_trades(relevant_ticks, instrument_map)
        
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"ALGO: An unexpected error occurred in tick listener: {e}. Restarting...")
            time.sleep(10)

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        master_tick_thread.start()

        with ThreadPoolExecutor(max_workers=100) as executor:
            while True:
                self.stdout.write("Checking for active algo clients...")
                
                with master_lock:
                    active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
                    active_account_ids = {acc.id for acc in active_accounts}

                    for account_id, client_data in list(running_client_threads.items()):
                        if account_id not in active_account_ids:
                            self.stdout.write(f"Stopping thread for account {account_id}...")
                            client_data['instance'].is_running = False
                            del running_client_threads[account_id]

                    for account in active_accounts:
                        if account.id not in running_client_threads:
                            self.stdout.write(f"Submitting new thread for account {account.id} ({account.user.username})...")
                            client_instance = TradingClient(account)
                            future = executor.submit(client_instance.run)
                            running_client_threads[account.id] = {
                                'future': future,
                                'instance': client_instance
                            }

                self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
                time.sleep(60)
