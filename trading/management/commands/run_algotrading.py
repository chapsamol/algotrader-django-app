# # trading/management/commands/run_algotrading.py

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
# from django.db import transaction, OperationalError
# from trading.models import Account, AlgoTrade
# from trading.utils import get_redis_connection, get_kite
# from django.conf import settings
# from django.utils import timezone
# from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# from trading.option_trading_engine import OptionsTradingClient

# # --- Logger Setup ---
# logger = logging.getLogger(__name__)

# # --- Redis Client ---
# redis_client = get_redis_connection()

# # --- Global State Management ---
# running_client_threads = {}
# master_lock = threading.Lock()
# running_option_client_threads = {}
# master_option_lock = threading.Lock()


# def is_trading_window_open(account):
#     """
#     Checks if the current time is within the user-defined trading window.
#     """
#     ist = pytz.timezone('Asia/Kolkata')
#     now = datetime.now(ist)

#     if not account.trading_start_time or not account.trading_end_time:
#         return False

#     return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5


# class TradingClient:
#     """
#     Manages all trading logic for a single client account.
#     """
#     def __init__(self, account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.lock = threading.Lock()
#         self.is_running = True
#         self.ist = pytz.timezone('Asia/Kolkata')
        
#         # --- Redis Keys ---
#         today_in_india = datetime.now(self.ist).date()
#         self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
#         self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
#         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
#         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
#         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today_in_india}"
#         self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today_in_india}"
#         self.token_expired_key = f"token_expired:{self.account.id}"

#         self.last_daily_check = None
#         self.open_trades = {}
#         self.last_watermark_update_time = time.time()
#         self.last_settings_refresh_time = time.time()

#         if not redis_client:
#             logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
#             self.is_running = False
#         elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
#             logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
#             self.is_running = False
        
#         # --- FIX: Load existing open trades on startup ---
#         self._load_open_trades_from_db()
#         self._sync_trade_counts_from_db()

#     def _load_open_trades_from_db(self):
#         """Loads any trades marked as 'OPEN' from the DB into memory on startup."""
#         try:
#             open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status='OPEN')
#             for trade in open_trades_in_db:
#                 self.open_trades[trade.id] = trade
#             if open_trades_in_db.exists():
#                 logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open trades from DB on startup.")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Could not load open trades from DB on startup: {e}")

#     def _sync_trade_counts_from_db(self):
#         """Syncs the daily trade counts from the database to Redis on startup."""
#         today_in_india = datetime.now(self.ist).date()
#         self.account.refresh_from_db()

#         if self.account.last_trade_date != today_in_india:
#             self.account.last_trade_date = today_in_india
#             self.account.buy_trades_today = 0
#             self.account.sell_trades_today = 0
#             self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
            
#             redis_client.delete(self.limit_reached_key)
#             logger.info(f"ALGO ({self.account.user.username}): New trading day. Resetting persistent trade counts.")
        
#         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:BUY", self.account.buy_trades_today)
#         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:SELL", self.account.sell_trades_today)
#         logger.info(f"ALGO ({self.account.user.username}): Synced trade counts from DB to Redis (BUY: {self.account.buy_trades_today}, SELL: {self.account.sell_trades_today}).")

#     def daily_reset(self):
#         """
#         Resets non-persistent Redis state for a new trading day.
#         """
#         today_in_india = datetime.now(self.ist).date()
#         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

#         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
#             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
#             try:
#                 pipe = redis_client.pipeline()
#                 keys_to_delete = [
#                     self.gainer_watchlist_key,
#                     self.loser_watchlist_key,
#                     self.exiting_trades_key,
#                     self.monitored_symbols_key,
#                     self.token_expired_key, # Clear expired token flag for the new day
#                     f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
#                     f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
#                 ]
#                 pipe.delete(*keys_to_delete)
#                 pipe.execute()
#                 logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")
#         else:
#             logger.debug(f"ALGO ({self.account.user.username}): Daily reset has already been performed today. Skipping.")
    
#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
#     def check_and_increment_trade_count(self, trade_type):
#         """
#         Atomically checks and increments trade count in Redis using a Lua script.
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
#             redis.call('EXPIRE', key, 86400)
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
#         """
#         Pauses execution until a specific time is reached on a trading day.
#         """
#         ist = pytz.timezone('Asia/Kolkata')
#         while self.is_running:
#             now = datetime.now(ist)
#             if now.weekday() >= 5: # Is it Saturday or Sunday?
#                 return False
#             if now.time() >= target_time:
#                 return True
#             time.sleep(getattr(settings, 'WAIT_CHECK_INTERVAL', 0.1))
#         return False

#     def populate_short_watchlist(self):
#         """
#         Continuously populates the short-sell watchlist based on top losers from Redis.
#         """
#         if not self.wait_until(self.account.short_entry_start_time):
#             return

#         while self.is_running:
#             try:
#                 limit_flags = redis_client.smembers(self.limit_reached_key) or set()

#                 if 'SELL' in limit_flags or 'TOTAL' in limit_flags:
#                     redis_client.delete(self.loser_watchlist_key)
#                     time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 15))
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
#                 pipe.delete(self.loser_watchlist_key)
#                 if loser_candidates:
#                     pipe.hset(self.loser_watchlist_key, mapping={
#                         loser['symbol']: json.dumps(loser) for loser in loser_candidates
#                     })
#                     pipe.expire(self.loser_watchlist_key, 28800)
#                 pipe.execute()
                
#                 time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis error in populate_short_watchlist: {e}")
#                 time.sleep(1)
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}", exc_info=True)
#                 time.sleep(1)

#     def populate_long_watchlist(self):
#         """
#         Continuously populates the long-buy watchlist based on top gainers from Redis.
#         """
#         if not self.wait_until(self.account.long_entry_start_time):
#             return

#         while self.is_running:
#             try:
#                 limit_flags = redis_client.smembers(self.limit_reached_key) or set()

#                 if 'BUY' in limit_flags or 'TOTAL' in limit_flags:
#                     redis_client.delete(self.gainer_watchlist_key)
#                     time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 15))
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
#                 pipe.delete(self.gainer_watchlist_key)
#                 if gainer_candidates:
#                     pipe.hset(self.gainer_watchlist_key, mapping={
#                         gainer['symbol']: json.dumps(gainer) for gainer in gainer_candidates
#                     })
#                     pipe.expire(self.gainer_watchlist_key, 28800)
#                 pipe.execute()

#                 time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis error in populate_long_watchlist: {e}")
#                 time.sleep(1)
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}", exc_info=True)
#                 time.sleep(1)

#     def get_trade_count(self, trade_type):
#         """Gets the current trade count from Redis."""
#         try:
#             key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
#             count = redis_client.get(key)
#             return int(count) if count else 0
#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Redis error in get_trade_count: {e}")
#             return 999 

#     def check_for_breakouts(self, live_ohlc_data, today_traded_symbols, limit_flags, circuit_limits):
#         """
#         Checks for breakout conditions using a consistent, real-time data snapshot.
#         """
#         with self.lock:
#             try:
#                 if 'TOTAL' in limit_flags:
#                     return

#                 gainer_symbols = redis_client.hkeys(self.gainer_watchlist_key)
#                 loser_symbols = redis_client.hkeys(self.loser_watchlist_key)

#                 if 'BUY' not in limit_flags:
#                     for symbol_bytes in gainer_symbols:
#                         symbol = symbol_bytes.decode('utf-8') if isinstance(symbol_bytes, bytes) else symbol_bytes
#                         if symbol in today_traded_symbols:
#                             continue
                        
#                         stock_data = live_ohlc_data.get(symbol)
#                         if not stock_data:
#                             continue

#                         is_breakout = stock_data['ltp'] >= stock_data['high']
#                         is_open_low = stock_data['open'] == stock_data['low'] and stock_data['open'] > 0

#                         if is_breakout and is_open_low:
#                             limits = circuit_limits.get(symbol)
#                             if limits and stock_data['ltp'] >= limits.get('upper', float('inf')):
#                                 logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
#                                 continue

#                             if self.check_and_increment_trade_count('BUY'):
#                                 stock_data['symbol'] = symbol 
#                                 self.place_algo_trade(stock_data, 'BUY')
#                                 redis_client.hdel(self.gainer_watchlist_key, symbol)
#                             else:
#                                 logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit of {self.account.max_buy_trades_per_day} reached.")
#                                 redis_client.sadd(self.limit_reached_key, 'BUY')
#                                 buy_count = self.get_trade_count('BUY')
#                                 sell_count = self.get_trade_count('SELL')
#                                 if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
#                                     redis_client.sadd(self.limit_reached_key, 'TOTAL')
#                                     logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit of {self.account.max_total_trades_per_day} reached.")


#                 if 'SELL' not in limit_flags:
#                     for symbol_bytes in loser_symbols:
#                         symbol = symbol_bytes.decode('utf-8') if isinstance(symbol_bytes, bytes) else symbol_bytes
#                         if symbol in today_traded_symbols:
#                             continue

#                         stock_data = live_ohlc_data.get(symbol)
#                         if not stock_data:
#                             continue

#                         is_breakdown = stock_data['ltp'] <= stock_data['low']
#                         is_open_high = stock_data['open'] == stock_data['high'] and stock_data['open'] > 0

#                         if is_breakdown and is_open_high:
#                             limits = circuit_limits.get(symbol)
#                             if limits and stock_data['ltp'] <= limits.get('lower', -float('inf')):
#                                 logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
#                                 continue

#                             if self.check_and_increment_trade_count('SELL'):
#                                 stock_data['symbol'] = symbol
#                                 self.place_algo_trade(stock_data, 'SELL')
#                                 redis_client.hdel(self.loser_watchlist_key, symbol)
#                             else:
#                                 logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit of {self.account.max_sell_trades_per_day} reached.")
#                                 redis_client.sadd(self.limit_reached_key, 'SELL')
#                                 buy_count = self.get_trade_count('BUY')
#                                 sell_count = self.get_trade_count('SELL')
#                                 if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
#                                     redis_client.sadd(self.limit_reached_key, 'TOTAL')
#                                     logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit of {self.account.max_total_trades_per_day} reached.")

#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis error in check_for_breakouts: {e}")
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)

#     @retry(
#         stop=stop_after_attempt(3), 
#         wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
#         retry=retry_if_not_exception_type(TokenException)
#     )
#     def place_order_with_retry(self, **kwargs):
#         """Places a broker order with retry logic."""
#         return self.kite.place_order(**kwargs)

#     def place_algo_trade(self, stock, transaction_type):
#         """
#         Places an algo trade order and records it in the database.
#         """
#         try:
#             symbol = stock['symbol']
#             ltp = stock['ltp']
#             quantity = math.floor(self.account.algotrading_capital / ltp)
            
#             if quantity == 0:
#                 logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}. Reverting trade count.")
#                 redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")
#                 return

#             index_symbol, index_at_entry = None, None
#             if self.account.use_index_exit:
#                 index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
#                 if index_symbol:
#                     try:
#                         full_index_symbol = f"NSE:{index_symbol}" if not index_symbol.startswith("NSE:") else index_symbol
#                         quote = self.kite.quote(full_index_symbol)
#                         index_at_entry = quote[full_index_symbol]['last_price']
#                     except TokenException:
#                         raise
#                     except Exception as e:
#                         logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Error: {e}")
#                         index_symbol, index_at_entry = None, None
#                 else:
#                     logger.warning(f"ALGO ({self.account.user.username}): No index mapping for {symbol}.")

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
                
#                 if transaction_type == 'BUY':
#                     self.account.buy_trades_today += 1
#                 else: # 'SELL'
#                     self.account.sell_trades_today += 1
                
#                 self.account.last_trade_date = date.today()
#                 self.account.save(update_fields=['buy_trades_today', 'sell_trades_today', 'last_trade_date'])
            
#             redis_client.sadd(self.traded_symbols_key, symbol)
#             redis_client.expire(self.traded_symbols_key, 86400)
#             logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

#         except TokenException as e:
#             logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED for {stock['symbol']}: {e}.")
#             logger.warning(f"ALGO ({self.account.user.username}): Deactivating trading for this user for the rest of the day.")
#             redis_client.set(self.token_expired_key, 1, ex=86400) # Set flag for monitoring
#             self.is_running = False
#             redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")
        
#         except GeneralException as e:
#             logger.warning(f"ALGO ({self.account.user.username}): Order for {stock['symbol']} failed due to: {e}")
#             redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")

#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}", exc_info=True)
#             if 'transaction_type' in locals():
#                  redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")

#     def _check_pnl_exit_conditions(self, live_data, instrument_map):
#         """
#         Checks if the total daily P&L has hit the profit or loss target.
#         """
#         if not self.account.pnl_exit_enabled:
#             return

#         today = date.today()
#         start_of_day = timezone.make_aware(datetime.combine(today, dt_time.min))
#         end_of_day = timezone.make_aware(datetime.combine(today, dt_time.max))

#         closed_trades = AlgoTrade.objects.filter(
#             account=self.account, 
#             status='CLOSED',
#             exit_time__range=(start_of_day, end_of_day)
#         )
#         realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
#         total_trades_count = closed_trades.count()

#         unrealized_pnl = 0
#         open_trades_list = list(self.open_trades.values())
#         total_trades_count += len(open_trades_list)

#         for trade in open_trades_list:
#             token = next((t for t, d in instrument_map.items() if d['symbol'] == trade.symbol), None)
#             ltp = live_data.get(token, {}).get('ltp', trade.entry_price)
            
#             if ltp and trade.entry_price:
#                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
#                 unrealized_pnl += pnl
        
#         total_brokerage = total_trades_count * self.account.brokerage_points_per_trade
#         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

#         profit_target_amount = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
#         stop_loss_amount = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)

#         should_exit_all = False
#         exit_reason = ""

#         if net_pnl >= profit_target_amount:
#             should_exit_all = True
#             exit_reason = f"Daily Profit Target of {profit_target_amount:.2f} Reached"
#         elif net_pnl <= stop_loss_amount:
#             should_exit_all = True
#             exit_reason = f"Daily Stop Loss of {stop_loss_amount:.2f} Reached"

#         if should_exit_all:
#             logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {exit_reason}. Net P&L: {net_pnl:.2f}")
            
#             redis_client.sadd(self.limit_reached_key, 'TOTAL')
            
#             for trade in open_trades_list:
#                 logger.info(f"ALGO ({self.account.user.username}): Exiting {trade.symbol} due to daily P&L limit.")
#                 self.exit_trade(trade)

#     def monitor_trades(self, ticks, instrument_map):
#         """
#         Monitors all open trades for exit conditions.
#         """
#         try:
#             limit_flags = redis_client.smembers(self.limit_reached_key) or set()

#             if 'TOTAL' not in limit_flags:
#                 live_data_raw = redis_client.get('live_data')
#                 if live_data_raw:
#                     live_data = json.loads(live_data_raw)
#                     self._check_pnl_exit_conditions(live_data, instrument_map)

#             if not self.open_trades:
#                 return

#             open_trades_list = list(self.open_trades.values())
#             exiting_trades = redis_client.smembers(self.exiting_trades_key) or set()
#             exiting_trade_ids = {t.decode('utf-8') if isinstance(t, bytes) else t for t in exiting_trades}


#             for trade in open_trades_list:
#                 if str(trade.id) in exiting_trade_ids:
#                     continue

#                 stock_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.symbol), None)
#                 if stock_tick:
#                     self.monitor_stock_exit(trade, stock_tick['last_price'])

#                 if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
#                     index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
#                     if index_tick:
#                         self.monitor_index_exit(trade, index_tick['last_price'])

#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

#     def monitor_stock_exit(self, trade, stock_ltp):
#         """
#         Checks exit conditions and updates the in-memory trade object.
#         """
#         try:
#             if trade.transaction_type == 'BUY':
#                 trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
#             else:
#                 trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)

#             should_exit, exit_reason = False, ""
#             if trade.transaction_type == 'BUY':
#                 target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
#                 stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
#                 trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
#                 if stock_ltp >= target: should_exit, exit_reason = True, "Stock Target Hit"
#                 elif stock_ltp <= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
#                 elif stock_ltp <= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"
#             else: # SELL trade
#                 target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
#                 stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
#                 trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)
#                 if stock_ltp <= target: should_exit, exit_reason = True, "Stock Target Hit"
#                 elif stock_ltp >= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
#                 elif stock_ltp >= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"

#             if should_exit:
#                 logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
#                 self.exit_trade(trade)
                
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

#     def monitor_index_exit(self, trade, index_ltp):
#         """Checks index-based exit conditions and updates the in-memory trade object."""
#         try:
#             if trade.transaction_type == 'BUY':
#                 trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
#             else:
#                 trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)

#             should_exit, exit_reason = False, ""
#             if trade.transaction_type == 'BUY':
#                 target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
#                 stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
#                 trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)
#                 if index_ltp >= target: should_exit, exit_reason = True, "Index Target Hit"
#                 elif index_ltp <= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
#                 elif index_ltp <= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"
#             else: # SELL trade
#                 target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
#                 stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
#                 trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
#                 if index_ltp <= target: should_exit, exit_reason = True, "Index Target Hit"
#                 elif index_ltp >= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
#                 elif index_ltp >= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"

#             if should_exit:
#                 logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
#                 self.exit_trade(trade)

#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)

#     def exit_trade(self, trade):
#         """
#         Places an exit order, handling potential DB failures gracefully.
#         """
#         lock_key = f"exit_lock_{trade.id}"
#         if redis_client.set(lock_key, 'locked', nx=True, ex=60):
#             try:
#                 trade_to_update = None
#                 try:
#                     trade_to_update = AlgoTrade.objects.get(id=trade.id)
#                 except AlgoTrade.DoesNotExist:
#                     logger.error(f"ALGO ({self.account.user.username}): Trade ID {trade.id} ({trade.symbol}) exists in memory but not in DB. Removing ghost trade.")
#                     self.open_trades.pop(trade.id, None)
#                     redis_client.delete(lock_key)
#                     return
#                 except OperationalError as e:
#                     logger.warning(f"ALGO ({self.account.user.username}): Temporary DB error checking trade {trade.id}: {e}. Will retry on next tick.")
#                     redis_client.delete(lock_key)
#                     return

#                 redis_client.sadd(self.exiting_trades_key, trade.id)
                
#                 exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
#                 order_id = self.place_order_with_retry(
#                     variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
#                     tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                     quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                     order_type=self.kite.ORDER_TYPE_MARKET
#                 )
                
#                 with transaction.atomic():
#                     trade_to_update.status = 'PENDING_EXIT'
#                     trade_to_update.exit_order_id = order_id
#                     trade_to_update.save()
                
#                 logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}, Order ID: {order_id}")

#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
#                 redis_client.srem(self.exiting_trades_key, trade.id)
#                 redis_client.delete(lock_key)
#         else:
#             logger.info(f"ALGO ({self.account.user.username}): Exit for trade {trade.id} is already in progress.")

#     @transaction.atomic
#     def reconcile_trades(self):
#         """
#         Periodically reconciles PENDING trades and syncs the in-memory cache.
#         """
#         if not self.kite:
#             return
#         try:
#             # Reconcile PENDING_ENTRY trades
#             pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
#             for trade in pending_entries:
#                 try:
#                     order_history = self.kite.order_history(trade.entry_order_id)
#                     if not order_history: continue
                    
#                     last_order = order_history[-1]
#                     if last_order['status'] == 'COMPLETE':
#                         filled_quantity = last_order.get('filled_quantity', 0)
                        
#                         if filled_quantity > 0:
#                             trade.status = 'OPEN'
#                             trade.entry_price = last_order['average_price']
                            
#                             # --- FIX: Handle partial fills ---
#                             if filled_quantity < trade.quantity:
#                                 logger.warning(f"ALGO ({self.account.user.username}): Partial fill for {trade.symbol}. Original: {trade.quantity}, Filled: {filled_quantity}.")
#                                 trade.quantity = filled_quantity
                            
#                             trade.high_water_mark = trade.entry_price
#                             trade.low_water_mark = trade.entry_price
#                             if trade.index_at_entry:
#                                 trade.index_high_water_mark = trade.index_at_entry
#                                 trade.index_low_water_mark = trade.index_at_entry
#                             trade.save()
                            
#                             self.open_trades[trade.id] = trade
                            
#                             pipe = redis_client.pipeline()
#                             pipe.sadd(self.monitored_symbols_key, trade.symbol)
#                             if trade.index_symbol:
#                                 pipe.sadd(self.monitored_symbols_key, trade.index_symbol)
#                             pipe.execute()
#                             logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol} to OPEN")
#                         else:
#                             # If status is COMPLETE but nothing was filled, mark as failed.
#                             trade.status = 'FAILED'
#                             trade.save()
#                             redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{trade.transaction_type}")
#                             logger.warning(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} was COMPLETE but not filled. Marked as FAILED.")

#                     elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                         trade.status = 'FAILED'
#                         trade.save()
#                         redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{trade.transaction_type}")
#                         logger.warning(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} FAILED. Trade count reverted.")
#                 except Exception as e:
#                     logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}", exc_info=True)

#             # Reconcile PENDING_EXIT trades
#             pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
#             for trade in pending_exits:
#                 try:
#                     order_history = self.kite.order_history(trade.exit_order_id)
#                     if not order_history: continue

#                     last_order = order_history[-1]
#                     if last_order['status'] == 'COMPLETE':
#                         trade.status = 'CLOSED'
#                         trade.exit_price = last_order['average_price']
#                         trade.exit_time = timezone.now()
#                         trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
#                         trade.save()
                        
#                         self.open_trades.pop(trade.id, None)
                        
#                         pipe = redis_client.pipeline()
#                         pipe.srem(self.exiting_trades_key, trade.id)
#                         pipe.srem(self.monitored_symbols_key, trade.symbol)
#                         if trade.index_symbol:
#                             pipe.srem(self.monitored_symbols_key, trade.index_symbol)
#                         pipe.delete(f"exit_lock_{trade.id}") # --- FIX: Explicitly remove lock on successful exit
#                         pipe.execute()
#                         logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol} to CLOSED. PnL: {trade.pnl:.2f}")

#                     elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                         trade.status = 'OPEN'
#                         trade.exit_order_id = None
#                         trade.save()
                        
#                         self.open_trades[trade.id] = trade

#                         redis_client.srem(self.exiting_trades_key, trade.id)
#                         redis_client.delete(f"exit_lock_{trade.id}")
#                         logger.warning(f"ALGO ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
#                 except Exception as e:
#                     logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}", exc_info=True)
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}", exc_info=True)

#     def _batch_update_watermarks(self):
#         """
#         Efficiently saves all watermark updates to the database in a single batch.
#         """
#         trades_to_update = list(self.open_trades.values())
#         if trades_to_update:
#             try:
#                 AlgoTrade.objects.bulk_update(
#                     trades_to_update, 
#                     ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
#                 )
#                 logger.debug(f"ALGO ({self.account.user.username}): Batch updated watermarks for {len(trades_to_update)} trades.")
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}", exc_info=True)

#     def run(self):
#         """
#         The main run loop for the client thread.
#         """
#         if not self.is_running:
#             return
#         logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        
#         watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
#         watchlist_thread.start()

#         while self.is_running:
#             try:
#                 now_ts = time.time()
#                 self.daily_reset()

#                 if now_ts - self.last_settings_refresh_time > 60:
#                     try:
#                         self.account.refresh_from_db()
#                         self.last_settings_refresh_time = now_ts
#                         logger.info(f"ALGO ({self.account.user.username}): Refreshed account settings from DB.")
#                     except Account.DoesNotExist:
#                         logger.error(f"ALGO ({self.account.user.username}): Account no longer exists. Stopping thread.")
#                         self.is_running = False
#                         continue

#                 if is_trading_window_open(self.account):
#                     self.reconcile_trades()

#                     if now_ts - self.last_watermark_update_time > 3:
#                         self._batch_update_watermarks()
#                         self.last_watermark_update_time = now_ts
                
#                 time.sleep(getattr(settings, 'RECONCILE_INTERVAL', 0.1))
#             # --- FIX: Catch all exceptions to prevent silent thread death ---
#             except Exception as e:
#                 logger.critical(f"ALGO ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
#                 self.is_running = False # Stop the loop on critical failure

#         logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")


#     def update_watchlist(self):
#         """Starts the separate threads for populating long and short watchlists."""
#         short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
#         long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
#         short_watchlist_thread.start()
#         long_watchlist_thread.start()

# def master_tick_listener():
#     """
#     A single, master tick listener that gets real-time data and distributes it to clients.
#     """
#     if not redis_client:
#         logger.error("ALGO: Redis client unavailable. Stopping master tick listener.")
#         return

#     while True:
#         try:
#             pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
#             pubsub.subscribe('ticks_channel')
#             logger.info("ALGO: Master Tick Listener subscribed to Redis channel.")

#             instrument_map_raw = redis_client.get('instrument_map')
#             instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
#             circuit_limits_raw = redis_client.get('circuit_limits')
#             circuit_limits = json.loads(circuit_limits_raw) if circuit_limits_raw else {}
#             if not instrument_map:
#                 logger.warning("ALGO: Instrument map is empty. Trading logic may not work.")
#                 time.sleep(1)
#                 continue

#             for message in pubsub.listen():
#                 ticks = json.loads(message['data'])
                
#                 live_ohlc_data_raw = redis_client.get('live_ohlc_data')
#                 live_ohlc_data = json.loads(live_ohlc_data_raw) if live_ohlc_data_raw else {}

#                 with master_lock:
#                     active_clients = list(running_client_threads.values())
                
#                 if not active_clients or not live_ohlc_data:
#                     continue

#                 pipe = redis_client.pipeline(transaction=False)
#                 for client_data in active_clients:
#                     ci = client_data['instance']
#                     pipe.smembers(ci.traded_symbols_key)
#                     pipe.smembers(ci.limit_reached_key)
#                     pipe.smembers(ci.monitored_symbols_key)
#                 results = pipe.execute()

#                 for i, client_data in enumerate(active_clients):
#                     try:
#                         client_instance = client_data['instance']
#                         if not is_trading_window_open(client_instance.account):
#                             continue

#                         idx = i * 3
#                         today_traded_symbols_raw = results[idx] or set()
#                         limit_flags_raw = results[idx + 1] or set()
#                         monitored_symbols_raw = results[idx + 2] or set()

#                         today_traded_symbols = {s.decode('utf-8') if isinstance(s, bytes) else str(s) for s in today_traded_symbols_raw}
#                         limit_flags = {f.decode('utf-8') if isinstance(f, bytes) else str(f) for f in limit_flags_raw}
#                         monitored_symbols = {s.decode('utf-8') if isinstance(s, bytes) else str(s) for s in monitored_symbols_raw}

#                         client_instance.check_for_breakouts(
#                             live_ohlc_data, 
#                             today_traded_symbols, 
#                             limit_flags,
#                             circuit_limits 
#                         )
                        
#                         if monitored_symbols:
#                             relevant_ticks = [
#                                 tick for tick in ticks
#                                 if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in monitored_symbols
#                             ]
#                             if relevant_ticks:
#                                 client_instance.monitor_trades(relevant_ticks, instrument_map)

#                     except Exception as e:
#                         logger.error(f"ALGO: Error processing ticks for user {client_instance.account.user.username}: {e}", exc_info=True)

#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
#             time.sleep(5)
#         except Exception as e:
#             logger.error(f"ALGO: An unexpected error occurred in tick listener: {e}. Restarting...", exc_info=True)
#             time.sleep(5)

# class Command(BaseCommand):
#     help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

#     def handle(self, *args, **options):
#         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

#         master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
#         master_tick_thread.start()

#         with ThreadPoolExecutor(max_workers=100) as executor:
#             while True:
#                 self.stdout.write("Checking for active algo clients...")
#                 try:
#                     with master_lock:
#                         active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
#                         active_account_ids = {acc.id for acc in active_accounts}

#                         for account_id, client_data in list(running_client_threads.items()):
#                             if account_id not in active_account_ids or not client_data['instance'].is_running:
#                                 self.stdout.write(f"Stopping thread for deactivated/stopped account {account_id}...")
#                                 client_data['instance'].is_running = False
#                                 del running_client_threads[account_id]

#                         for account in active_accounts:
#                             if account.id not in running_client_threads:
#                                 self.stdout.write(f"Submitting new thread for account {account.id} ({account.user.username})...")
#                                 client_instance = TradingClient(account)
#                                 if client_instance.is_running:
#                                     future = executor.submit(client_instance.run)
#                                     running_client_threads[account.id] = {
#                                         'future': future,
#                                         'instance': client_instance
#                                     }
#                                 else:
#                                     self.stdout.write(self.style.WARNING(f"Could not start thread for {account.user.username} due to invalid config."))
                    
#                     with master_option_lock:
#                         active_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False).exclude(access_token__exact='')
#                         active_option_ids = {acc.id for acc in active_option_accounts}

#                         for account_id, client_data in list(running_option_client_threads.items()):
#                             if account_id not in active_option_ids:
#                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
#                                 client_data['instance'].is_running = False
#                                 del running_option_client_threads[account_id]

#                         for account in active_option_accounts:
#                             if account.id not in running_option_client_threads:
#                                 self.stdout.write(f"Submitting new OPTIONS thread for account {account.id} ({account.user.username})...")
#                                 client_instance = OptionsTradingClient(account)
                                
#                                 if client_instance.is_running:
#                                     future = executor.submit(client_instance.run)
#                                     running_option_client_threads[account.id] = {
#                                         'future': future,
#                                         'instance': client_instance
#                                     }
#                                 else:
#                                     self.stdout.write(self.style.WARNING(f"Could not start OPTIONS thread for {account.user.username} due to invalid config."))
                    
#                     self.stdout.write(f"Currently managing {len(running_client_threads)} cash clients and {len(running_option_client_threads)} option clients.")

#                 except Exception as e:
#                     logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
#                 time.sleep(getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

# trading/management/commands/run_algotrading.py

# trading/management/commands/run_algotrading.py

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
from django.db import transaction, OperationalError
from trading.models import Account, AlgoTrade
from trading.utils import get_redis_connection, get_kite
from django.conf import settings
from django.utils import timezone
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
from trading.option_trading_engine import OptionsTradingClient

# --- Logger Setup ---
logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')

# --- Redis Client ---
redis_client = get_redis_connection()

# --- Global State Management ---
running_client_threads = {}
master_lock = threading.Lock()
running_option_client_threads = {}
master_option_lock = threading.Lock()


def is_trading_window_open(account):
    """
    Checks if the current time is within the user-defined trading window.
    """
    now = datetime.now(IST)
    if not account.trading_start_time or not account.trading_end_time:
        return False
    return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5


class TradingClient:
    """
    Manages all trading logic for a single client account.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        
        # --- Redis Keys ---
        today_in_india = datetime.now(IST).date()
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today_in_india}"
        self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today_in_india}"
        self.token_expired_key = f"token_expired:{self.account.id}"

        self.last_daily_check = None
        self.open_trades = {}
        self.last_watermark_update_time = time.time()
        self.last_settings_refresh_time = time.time()

        if not redis_client:
            logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
        elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
            self.is_running = False
        
        self._load_open_trades_from_db()
        self._sync_trade_counts_from_db()

    # --- FIX: New helper method to safely read sets from Redis ---
    def _get_redis_set(self, key):
        """
        Safely gets a set from Redis, correctly handling both bytes and strings to prevent crashes.
        """
        try:
            raw_set = redis_client.smembers(key) or set()
            # The redis client might return bytes or strings. This handles both cases.
            return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
        except redis.RedisError as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
            return set()

    def _get_redis_json(self, key, default=None):
        """Safely gets and decodes a JSON object from Redis."""
        try:
            raw = redis_client.get(key)
            return json.loads(raw) if raw else default
        except (redis.RedisError, json.JSONDecodeError, TypeError):
            return default

    def _load_open_trades_from_db(self):
        """Loads any trades marked as 'OPEN' from the DB into memory on startup."""
        try:
            open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status='OPEN')
            for trade in open_trades_in_db:
                self.open_trades[trade.id] = trade
            if open_trades_in_db.exists():
                logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open trades from DB.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Could not load open trades from DB: {e}")

    def _sync_trade_counts_from_db(self):
        """Syncs the daily trade counts from the database to Redis on startup."""
        today_in_india = datetime.now(IST).date()
        self.account.refresh_from_db()

        if self.account.last_trade_date != today_in_india:
            self.account.last_trade_date = today_in_india
            self.account.buy_trades_today = 0
            self.account.sell_trades_today = 0
            self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
            redis_client.delete(self.limit_reached_key)
            logger.info(f"ALGO ({self.account.user.username}): New trading day. Resetting trade counts.")
        
        redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:BUY", self.account.buy_trades_today)
        redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:SELL", self.account.sell_trades_today)
        logger.info(f"ALGO ({self.account.user.username}): Synced trade counts from DB to Redis (BUY: {self.account.buy_trades_today}, SELL: {self.account.sell_trades_today}).")

    def daily_reset(self):
        """Resets non-persistent Redis state for a new trading day."""
        today_in_india = datetime.now(IST).date()
        reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

        if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
            logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
            try:
                keys_to_delete = [
                    self.gainer_watchlist_key, self.loser_watchlist_key,
                    self.exiting_trades_key, self.monitored_symbols_key,
                    self.token_expired_key,
                    f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
                    f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
                ]
                redis_client.delete(*keys_to_delete)
                logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_trade_count(self, trade_type):
        """Atomically checks and increments trade count in Redis using a Lua script."""
        # FIX: Use timezone-aware date
        key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day

        lua_script = """
        local key = KEYS[1]
        local max_trades = tonumber(ARGV[1])
        local count = redis.call('GET', key)
        count = count and tonumber(count) or 0
        if count < max_trades then
            redis.call('INCR', key)
            redis.call('EXPIRE', key, 86400)
            return 1
        end
        return 0
        """
        try:
            return bool(redis_client.eval(lua_script, 1, key, max_trades))
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
            return False

    def populate_watchlist(self):
        """Continuously populates watchlists based on top gainers/losers."""
        while self.is_running:
            try:
                limit_flags = self._get_redis_set(self.limit_reached_key)
                logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] Current limit flags: {limit_flags}")

                # Long Watchlist Logic
                if 'BUY' not in limit_flags and 'TOTAL' not in limit_flags:
                    top_gainers = self._get_redis_json('top_gainers', [])
                    logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] Fetched {len(top_gainers)} gainers from Redis.")
                    
                    gainer_candidates = [g for g in top_gainers if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]
                    logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] {len(gainer_candidates)} gainers remain after initial filtering.")

                    if self.account.use_sector_filter:
                        top_sectors = self._get_redis_json('top_sectors', [])
                        top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                        logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] Applying sector filter with top sectors: {top_gaining_sector_names}")
                        gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]
                        logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] {len(gainer_candidates)} gainers remain after sector filtering.")
                    
                    pipe = redis_client.pipeline()
                    pipe.delete(self.gainer_watchlist_key)
                    if gainer_candidates:
                        pipe.hset(self.gainer_watchlist_key, mapping={g['symbol']: json.dumps(g) for g in gainer_candidates})
                        pipe.expire(self.gainer_watchlist_key, 28800)
                    pipe.execute()
                    logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] Updated gainer watchlist with {len(gainer_candidates)} symbols.")


                # Short Watchlist Logic
                if 'SELL' not in limit_flags and 'TOTAL' not in limit_flags:
                    top_losers = self._get_redis_json('top_losers', [])
                    logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] Fetched {len(top_losers)} losers from Redis.")

                    loser_candidates = [l for l in top_losers if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]
                    logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] {len(loser_candidates)} losers remain after initial filtering.")

                    if self.account.use_sector_filter:
                        bottom_sectors = self._get_redis_json('bottom_sectors', [])
                        top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                        logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] Applying sector filter with bottom sectors: {top_falling_sector_names}")
                        loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]
                        logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] {len(loser_candidates)} losers remain after sector filtering.")
                    
                    pipe = redis_client.pipeline()
                    pipe.delete(self.loser_watchlist_key)
                    if loser_candidates:
                        pipe.hset(self.loser_watchlist_key, mapping={l['symbol']: json.dumps(l) for l in loser_candidates})
                        pipe.expire(self.loser_watchlist_key, 28800)
                    pipe.execute()
                    logger.debug(f"ALGO ({self.account.user.username}): [Watchlist] Updated loser watchlist with {len(loser_candidates)} symbols.")

                time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 2))
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating watchlist: {e}", exc_info=True)
                time.sleep(5)

    def check_for_breakouts(self, live_ohlc_data, today_traded_symbols, limit_flags, circuit_limits):
        """Checks for breakout conditions using a consistent, real-time data snapshot."""
        try:
            if 'TOTAL' in limit_flags:
                return

            # Long Breakouts
            if 'BUY' not in limit_flags:
                gainer_symbols_raw = redis_client.hkeys(self.gainer_watchlist_key)
                gainer_symbols = {s.decode('utf-8') if isinstance(s, bytes) else s for s in gainer_symbols_raw}
                for symbol in gainer_symbols:
                    if symbol in today_traded_symbols: continue
                    stock_data = live_ohlc_data.get(symbol)
                    if not stock_data: continue

                    logger.debug(f"ALGO ({self.account.user.username}): [Breakout Check] BUY for {symbol} | LTP: {stock_data['ltp']}, High: {stock_data['high']}, Open: {stock_data['open']}, Low: {stock_data['low']}")
                    
                    is_breakout = stock_data['ltp'] >= stock_data['high']
                    is_open_low = stock_data['open'] == stock_data['low'] and stock_data['open'] > 0
                    
                    if is_breakout and is_open_low:
                        logger.info(f"ALGO ({self.account.user.username}): [Breakout Condition MET] BUY for {symbol}")
                        limits = circuit_limits.get(symbol)
                        if limits and stock_data['ltp'] >= limits.get('upper', float('inf')):
                            logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
                            continue
                        
                        if self.check_and_increment_trade_count('BUY'):
                            self.place_algo_trade(symbol, stock_data['ltp'], 'BUY')
                            redis_client.hdel(self.gainer_watchlist_key, symbol)
                        else:
                            logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
                            redis_client.sadd(self.limit_reached_key, 'BUY')
                            self._check_total_limit()

            # Short Breakdowns
            if 'SELL' not in limit_flags:
                loser_symbols_raw = redis_client.hkeys(self.loser_watchlist_key)
                loser_symbols = {s.decode('utf-8') if isinstance(s, bytes) else s for s in loser_symbols_raw}
                for symbol in loser_symbols:
                    if symbol in today_traded_symbols: continue
                    stock_data = live_ohlc_data.get(symbol)
                    if not stock_data: continue
                    
                    logger.debug(f"ALGO ({self.account.user.username}): [Breakout Check] SELL for {symbol} | LTP: {stock_data['ltp']}, Low: {stock_data['low']}, Open: {stock_data['open']}, High: {stock_data['high']}")

                    is_breakdown = stock_data['ltp'] <= stock_data['low']
                    is_open_high = stock_data['open'] == stock_data['high'] and stock_data['open'] > 0

                    if is_breakdown and is_open_high:
                        logger.info(f"ALGO ({self.account.user.username}): [Breakout Condition MET] SELL for {symbol}")
                        limits = circuit_limits.get(symbol)
                        if limits and stock_data['ltp'] <= limits.get('lower', -float('inf')):
                            logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
                            continue

                        if self.check_and_increment_trade_count('SELL'):
                            self.place_algo_trade(symbol, stock_data['ltp'], 'SELL')
                            redis_client.hdel(self.loser_watchlist_key, symbol)
                        else:
                            logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached.")
                            redis_client.sadd(self.limit_reached_key, 'SELL')
                            self._check_total_limit()

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)

    def _check_total_limit(self):
        """Helper to check if the total trade limit has been breached."""
        # FIX: Use timezone-aware date
        today_str = datetime.now(IST).date().isoformat()
        buy_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:BUY") or 0)
        sell_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:SELL") or 0)
        if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
            redis_client.sadd(self.limit_reached_key, 'TOTAL')
            logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit reached.")


    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with retry logic."""
        return self.kite.place_order(**kwargs)

    def place_algo_trade(self, symbol, ltp, transaction_type):
        """Places an algo trade order and handles all potential failure modes."""
        trade = None
        try:
            quantity = math.floor(self.account.algotrading_capital / ltp)
            if quantity == 0:
                self._handle_failed_placement(None, transaction_type, reason="Insufficient capital")
                return
            
            index_symbol, index_at_entry = None, None
            if self.account.use_index_exit:
                index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                if index_symbol:
                    try:
                        full_index_symbol = f"NSE:{index_symbol}"
                        quote = self.kite.quote(full_index_symbol)
                        index_at_entry = quote[full_index_symbol]['last_price']
                    except Exception as e:
                        logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Error: {e}")
                        index_symbol, index_at_entry = None, None

            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account, 
                    symbol=symbol, 
                    transaction_type=transaction_type,
                    entry_price=ltp, 
                    quantity=quantity, 
                    status='PENDING_ENTRY', 
                    index_symbol=index_symbol, 
                    index_at_entry=index_at_entry
                )
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today += 1
                else:
                    account_to_update.sell_trades_today += 1
                account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
                self.account = account_to_update


            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            
            trade.entry_order_id = order_id
            trade.save(update_fields=['entry_order_id'])
            
            redis_client.sadd(self.traded_symbols_key, symbol)
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

        except TokenException as e:
            logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
            self.is_running = False
            self._handle_failed_placement(trade, transaction_type, reason="TokenException")
        except (GeneralException, OrderException) as e:
             logger.error(f"ALGO ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
             self._handle_failed_placement(trade, transaction_type, reason="BrokerException")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
            self._handle_failed_placement(trade, transaction_type, reason="UnhandledException")

    def _handle_failed_placement(self, trade, transaction_type, reason=""):
        """Robustly rolls back state after a failed trade placement."""
        logger.warning(f"ALGO ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")
        
        # FIX: Use timezone-aware date
        today_str = datetime.now(IST).date().isoformat()
        redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")

        try:
            with transaction.atomic():
                if trade and trade.id:
                    trade_to_fail = AlgoTrade.objects.get(id=trade.id)
                    trade_to_fail.status = 'FAILED'
                    trade_to_fail.save()
                
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today -= 1
                else:
                    account_to_update.sell_trades_today -= 1
                account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
                self.account = account_to_update
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): CRITICAL: Failed to rollback DB state after failed placement: {e}", exc_info=True)


    def monitor_trades(self, live_ohlc_data):
        """Monitors all open trades for exit conditions."""
        try:
            self._check_pnl_exit_conditions(live_ohlc_data)
            
            open_trades_list = list(self.open_trades.values())
            if not open_trades_list:
                return

            exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

            for trade in open_trades_list:
                if str(trade.id) in exiting_trade_ids:
                    continue

                stock_data = live_ohlc_data.get(trade.symbol)
                if stock_data:
                    self.monitor_stock_exit(trade, stock_data['ltp'])

                if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
                    index_data = live_ohlc_data.get(trade.index_symbol)
                    if index_data:
                        self.monitor_index_exit(trade, index_data['ltp'])
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

    def _check_pnl_exit_conditions(self, live_ohlc_data):
        """
        Checks if the total daily P&L has hit the profit or loss target.
        """
        if not self.account.pnl_exit_enabled:
            return
        today_str = datetime.now(IST).date().isoformat()
        # today = date.today()
        start_of_day = timezone.make_aware(datetime.combine(today_str, dt_time.min))
        end_of_day = timezone.make_aware(datetime.combine(today_str, dt_time.max))

        closed_trades = AlgoTrade.objects.filter(
            account=self.account, 
            status='CLOSED',
            exit_time__range=(start_of_day, end_of_day)
        )
        realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
        total_trades_count = closed_trades.count()

        unrealized_pnl = 0
        open_trades_list = list(self.open_trades.values())
        total_trades_count += len(open_trades_list)

        for trade in open_trades_list:
            stock_data = live_ohlc_data.get(trade.symbol)
            ltp = stock_data.get('ltp', trade.entry_price) if stock_data else trade.entry_price
            
            if ltp and trade.entry_price:
                pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                unrealized_pnl += pnl
        
        total_brokerage = total_trades_count * self.account.brokerage_points_per_trade
        net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

        profit_target_amount = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
        stop_loss_amount = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)

        should_exit_all = False
        exit_reason = ""

        if net_pnl >= profit_target_amount:
            should_exit_all = True
            exit_reason = f"Daily Profit Target of {profit_target_amount:.2f} Reached"
        elif net_pnl <= stop_loss_amount:
            should_exit_all = True
            exit_reason = f"Daily Stop Loss of {stop_loss_amount:.2f} Reached"

        if should_exit_all:
            logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {exit_reason}. Net P&L: {net_pnl:.2f}")
            
            redis_client.sadd(self.limit_reached_key, 'TOTAL')
            
            for trade in open_trades_list:
                logger.info(f"ALGO ({self.account.user.username}): Exiting {trade.symbol} due to daily P&L limit.")
                self.exit_trade(trade)

    def monitor_stock_exit(self, trade, stock_ltp):
        """Checks exit conditions for a single stock trade."""
        try:
            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                
                logger.debug(f"ALGO ({self.account.user.username}): [Monitor BUY {trade.symbol}] LTP: {stock_ltp:.2f}, Target: {target:.2f}, SL: {stop_loss:.2f}, TrailSL: {trailing_sl:.2f}")

                if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
                elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
                elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
            else: # SELL
                trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
                target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)

                logger.debug(f"ALGO ({self.account.user.username}): [Monitor SELL {trade.symbol}] LTP: {stock_ltp:.2f}, Target: {target:.2f}, SL: {stop_loss:.2f}, TrailSL: {trailing_sl:.2f}")

                if stock_ltp <= target: self.exit_trade(trade, "Stock Target Hit")
                elif stock_ltp >= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
                elif stock_ltp >= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

    def monitor_index_exit(self, trade, index_ltp):
        """Checks index-based exit conditions."""
        try:
            if trade.transaction_type == 'BUY':
                trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)

                logger.debug(f"ALGO ({self.account.user.username}): [Monitor Index BUY {trade.symbol}] Index LTP: {index_ltp:.2f}, Target: {target:.2f}, SL: {stop_loss:.2f}, TrailSL: {trailing_sl:.2f}")

                if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
                elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
                elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
            else: # SELL
                trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
                target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                
                logger.debug(f"ALGO ({self.account.user.username}): [Monitor Index SELL {trade.symbol}] Index LTP: {index_ltp:.2f}, Target: {target:.2f}, SL: {stop_loss:.2f}, TrailSL: {trailing_sl:.2f}")

                if index_ltp <= target: self.exit_trade(trade, "Index Target Hit")
                elif index_ltp >= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
                elif index_ltp >= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)

    def exit_trade(self, trade, reason=""):
        """Places an exit order for a trade."""
        lock_key = f"exit_lock_{trade.id}"
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                logger.debug(f"ALGO ({self.account.user.username}): [Exit Trade] Acquired lock to exit {trade.symbol} for reason: {reason}")
                redis_client.sadd(self.exiting_trades_key, trade.id)
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                
                with transaction.atomic():
                    trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    if trade_to_update.status != 'OPEN':
                        logger.warning(f"ALGO ({self.account.user.username}): Attempted to exit trade {trade.id} not in OPEN state.")
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.delete(lock_key)
                        return
                    
                    order_id = self.place_order_with_retry(
                        variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                        tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                        quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                        order_type=self.kite.ORDER_TYPE_MARKET
                    )
                    trade_to_update.status = 'PENDING_EXIT'
                    trade_to_update.exit_order_id = order_id
                    trade_to_update.save()
                    logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
            except AlgoTrade.DoesNotExist:
                 logger.error(f"ALGO ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
                 self.open_trades.pop(trade.id, None) # Remove ghost trade
                 redis_client.delete(lock_key)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
                redis_client.srem(self.exiting_trades_key, trade.id) # Rollback Redis state
                redis_client.delete(lock_key)

    @transaction.atomic
    def reconcile_trades(self):
        """Periodically reconciles PENDING trades."""
        # Reconcile PENDING_ENTRY trades
        pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
        for trade in pending_entries:
            try:
                order_history = self.kite.order_history(trade.entry_order_id)
                last_order = order_history[-1] if order_history else {}
                logger.debug(f"ALGO ({self.account.user.username}): [Reconcile Entry] For {trade.symbol}, order status from broker: {last_order.get('status')}")
                
                if last_order.get('status') == 'COMPLETE':
                    filled_quantity = last_order.get('filled_quantity', 0)
                    if filled_quantity > 0:
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        if filled_quantity < trade.quantity:
                            logger.warning(f"ALGO ({self.account.user.username}): [Reconcile Entry] Partial Fill for {trade.symbol}. Original: {trade.quantity}, Filled: {filled_quantity}")
                            trade.quantity = filled_quantity
                        trade.high_water_mark = trade.entry_price
                        trade.low_water_mark = trade.entry_price
                        if trade.index_at_entry:
                            trade.index_high_water_mark = trade.index_at_entry
                            trade.index_low_water_mark = trade.index_at_entry
                        trade.save()
                        self.open_trades[trade.id] = trade
                        logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol} to OPEN")
                    else: # COMPLETE but not filled
                        logger.warning(f"ALGO ({self.account.user.username}): [Reconcile Entry] Order {trade.entry_order_id} for {trade.symbol} was COMPLETE but not filled.")
                        self._handle_failed_placement(trade, trade.transaction_type)
                elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                    self._handle_failed_placement(trade, trade.transaction_type)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

        # Reconcile PENDING_EXIT trades
        pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
        for trade in pending_exits:
            try:
                order_history = self.kite.order_history(trade.exit_order_id)
                last_order = order_history[-1] if order_history else {}
                logger.debug(f"ALGO ({self.account.user.username}): [Reconcile Exit] For {trade.symbol}, order status from broker: {last_order.get('status')}")

                if last_order.get('status') == 'COMPLETE':
                    trade.status = 'CLOSED'
                    trade.exit_price = last_order['average_price']
                    trade.exit_time = timezone.now()
                    trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                    trade.save()
                    
                    self.open_trades.pop(trade.id, None)
                    pipe = redis_client.pipeline()
                    pipe.srem(self.exiting_trades_key, trade.id)
                    pipe.delete(f"exit_lock_{trade.id}")
                    pipe.execute()
                    logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol} to CLOSED. PnL: {trade.pnl:.2f}")
                elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                    trade.status = 'OPEN' # Revert to OPEN
                    trade.exit_order_id = None
                    trade.save()
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    redis_client.delete(f"exit_lock_{trade.id}")
                    logger.warning(f"ALGO ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")

    def _batch_update_watermarks(self):
        """Efficiently saves all watermark updates to the database in a single batch."""
        if self.open_trades:
            try:
                AlgoTrade.objects.bulk_update(
                    list(self.open_trades.values()), 
                    ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
                )
                logger.debug(f"ALGO ({self.account.user.username}): Batch updated watermarks for {len(self.open_trades)} trades.")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}")

    def run(self):
        """The main run loop for the client thread."""
        if not self.is_running: return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        
        watchlist_thread = threading.Thread(target=self.populate_watchlist, daemon=True)
        watchlist_thread.start()

        while self.is_running:
            try:
                now_ts = time.time()
                self.daily_reset()

                if now_ts - self.last_settings_refresh_time > 60:
                    logger.debug(f"ALGO ({self.account.user.username}): Refreshing account settings from DB.")
                    self.account.refresh_from_db()
                    self.last_settings_refresh_time = now_ts
                
                if is_trading_window_open(self.account):
                    self.reconcile_trades()

                    live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    
                    if live_ohlc_data:
                        logger.debug(f"ALGO ({self.account.user.username}): [Main Loop] Fetched live data for {len(live_ohlc_data)} symbols.")
                        # Use helper to prevent crashes
                        today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
                        limit_flags = self._get_redis_set(self.limit_reached_key)

                        self.check_for_breakouts(live_ohlc_data, today_traded_symbols, limit_flags, circuit_limits)
                        self.monitor_trades(live_ohlc_data)

                    if now_ts - self.last_watermark_update_time > 3:
                        self._batch_update_watermarks()
                        self.last_watermark_update_time = now_ts
                
                time.sleep(getattr(settings, 'ALGO_LOOP_INTERVAL', 0.1))
            except Account.DoesNotExist:
                logger.error(f"ALGO ({self.account.user.username}): Account no longer exists. Stopping thread.")
                self.is_running = False
            except Exception as e:
                logger.critical(f"ALGO ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
                self.is_running = False

        logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")


class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

        with ThreadPoolExecutor(max_workers=100) as executor:
            while True:
                self.stdout.write("Checking for active algo clients...")
                try:
                    # Cash Algo Clients
                    with master_lock:
                        active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
                        active_account_ids = {acc.id for acc in active_accounts}

                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_client_threads[account_id]

                        for account in active_accounts:
                            if account.id not in running_client_threads:
                                self.stdout.write(f"Submitting new thread for account {account.id} ({account.user.username})...")
                                client_instance = TradingClient(account)
                                if client_instance.is_running:
                                    future = executor.submit(client_instance.run)
                                    running_client_threads[account.id] = {'future': future, 'instance': client_instance}

                    # Options Algo Clients
                    with master_option_lock:
                        active_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False).exclude(access_token__exact='')
                        active_option_ids = {acc.id for acc in active_option_accounts}

                        for account_id, client_data in list(running_option_client_threads.items()):
                            if account_id not in active_option_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_option_client_threads[account_id]

                        for account in active_option_accounts:
                            if account.id not in running_option_client_threads:
                                self.stdout.write(f"Submitting new OPTIONS thread for account {account.id} ({account.user.username})...")
                                client_instance = OptionsTradingClient(account)
                                if client_instance.is_running:
                                    future = executor.submit(client_instance.run)
                                    running_option_client_threads[account.id] = {'future': future, 'instance': client_instance}
                    
                    self.stdout.write(f"Currently managing {len(running_client_threads)} cash clients and {len(running_option_client_threads)} option clients.")

                except Exception as e:
                    logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
                time.sleep(getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))


