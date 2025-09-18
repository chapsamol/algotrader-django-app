# import logging
# import threading
# import time
# import json
# import redis
# import math
# import pytz
# from datetime import date, datetime, time as dt_time, timedelta
# from concurrent.futures import ThreadPoolExecutor
# import signal
# from django.core.management.base import BaseCommand
# from django.db import transaction, OperationalError
# from trading.models import Account, AlgoTrade
# from trading.utils import get_redis_connection, get_kite
# from django.conf import settings
# from django.utils import timezone
# from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# from trading.option_trading_engine import OptionsTradingClient
# from trading.retest_breakout_engine import RetestBreakoutClient # <-- Import the retest client

# # --- Logger Setup ---
# logger = logging.getLogger(__name__)
# IST = pytz.timezone('Asia/Kolkata')

# # --- Redis Client ---
# redis_client = get_redis_connection()

# # --- Global State Management ---
# running_client_threads = {}
# master_lock = threading.Lock()
# running_option_client_threads = {}
# master_option_lock = threading.Lock()
# running_retest_client_threads = {}
# master_retest_lock = threading.Lock()
# shutdown_event = threading.Event()
# def is_trading_window_open(account):
#     """
#     Checks if the current time is within the user-defined trading window.
#     """
#     now = datetime.now(IST)
#     if not account.trading_start_time or not account.trading_end_time:
#         return False
#     # Ensure all time checks are done within the correct day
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
#         self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)
#         # --- Redis Keys ---
#         today_in_india = datetime.now(IST).date()
#         self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
#         self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
#         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
#         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
#         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today_in_india}"
#         self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today_in_india}"
#         self.token_expired_key = f"token_expired:{self.account.id}"
#         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today_in_india.isoformat()}"
#         self.last_daily_check = None
#         self.open_trades = {}
#         self.last_watermark_update_time = time.time()
#         self.last_settings_refresh_time = time.time()

#         if not redis_client:
#             logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
#             self.is_running = False
#             return # Exit early
#         elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
#             logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
#             self.is_running = False
#             return # Exit early
        
#         self._load_open_trades_from_db()
#         self._sync_trade_counts_from_db()

#     def _get_redis_set(self, key):
#         """
#         Safely gets a set from Redis, correctly handling both bytes and strings to prevent crashes.
#         """
#         try:
#             raw_set = redis_client.smembers(key) or set()
#             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
#         except redis.RedisError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
#             return set()

#     def _get_redis_json(self, key, default=None):
#         """Safely gets and decodes a JSON object from Redis."""
#         try:
#             raw = redis_client.get(key)
#             return json.loads(raw) if raw else default
#         except (redis.RedisError, json.JSONDecodeError, TypeError):
#             return default

#     def _load_open_trades_from_db(self):
#         """Loads any trades marked as 'OPEN' from the DB into memory on startup."""
#         try:
#             open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status='OPEN')
#             for trade in open_trades_in_db:
#                 self.open_trades[trade.id] = trade
#             if open_trades_in_db.exists():
#                 logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open trades from DB.")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Could not load open trades from DB: {e}")

#     def _sync_trade_counts_from_db(self):
#         """Syncs the daily trade counts from the database to Redis on startup."""
#         today_in_india = datetime.now(IST).date()
#         self.account.refresh_from_db()

#         if self.account.last_trade_date != today_in_india:
#             self.account.last_trade_date = today_in_india
#             self.account.buy_trades_today = 0
#             self.account.sell_trades_today = 0
#             self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
#             redis_client.delete(self.limit_reached_key)
#             redis_client.set(self.daily_pnl_key, 0, ex=86400) # Reset P&L key
#             logger.info(f"ALGO ({self.account.user.username}): New trading day. Resetting trade counts.")
#         else:
#             start_of_day = IST.localize(datetime.combine(today_in_india, dt_time.min))
#             closed_trades = AlgoTrade.objects.filter(
#                 account=self.account, status='CLOSED', exit_time__gte=start_of_day
#             )
#             realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
#             redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
#             logger.info(f"ALGO ({self.account.user.username}): Synced today's realized P&L to Redis: {realized_pnl:.2f}")

#         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:BUY", self.account.buy_trades_today)
#         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:SELL", self.account.sell_trades_today)
#         logger.info(f"ALGO ({self.account.user.username}): Synced trade counts from DB to Redis (BUY: {self.account.buy_trades_today}, SELL: {self.account.sell_trades_today}).")

#     def daily_reset(self):
#         """Resets non-persistent Redis state for a new trading day."""
#         today_in_india = datetime.now(IST).date()
#         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

#         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
#             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
#             try:
#                 keys_to_delete = [
#                     self.gainer_watchlist_key, self.loser_watchlist_key,
#                     self.exiting_trades_key, self.monitored_symbols_key,
#                     self.token_expired_key,
#                     f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
#                     f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
#                 ]
#                 redis_client.delete(*keys_to_delete)
#                 logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
#     def check_and_increment_trade_count(self, trade_type):
#         """Atomically checks and increments trade count in Redis using a Lua script."""
#         key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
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
#             return bool(redis_client.eval(lua_script, 1, key, max_trades))
#         except redis.exceptions.ConnectionError as e:
#             logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
#             return False

#     def populate_watchlist(self):
#         """Continuously populates watchlists based on top gainers/losers."""
#         while self.is_running:
#             try:
#                 # This loop runs independently of trading hours to keep data fresh
#                 limit_flags = self._get_redis_set(self.limit_reached_key)
                
#                 # Long Watchlist Logic
#                 if 'BUY' not in limit_flags and 'TOTAL' not in limit_flags:
#                     top_gainers = self._get_redis_json('top_gainers', [])
#                     gainer_candidates = [g for g in top_gainers if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]
#                     if self.account.use_sector_filter:
#                         top_sectors = self._get_redis_json('top_sectors', [])
#                         top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                        
#                         gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]
                    
#                     pipe = redis_client.pipeline()
#                     pipe.delete(self.gainer_watchlist_key)
#                     if gainer_candidates:
#                         pipe.hset(self.gainer_watchlist_key, mapping={g['symbol']: json.dumps(g) for g in gainer_candidates})
#                         pipe.expire(self.gainer_watchlist_key, 28800)
#                     pipe.execute()

#                 # Short Watchlist Logic
#                 if 'SELL' not in limit_flags and 'TOTAL' not in limit_flags:
#                     top_losers = self._get_redis_json('top_losers', [])
#                     loser_candidates = [l for l in top_losers if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]
#                     if self.account.use_sector_filter:
#                         bottom_sectors = self._get_redis_json('bottom_sectors', [])
#                         top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
#                         loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]
                    
#                     pipe = redis_client.pipeline()
#                     pipe.delete(self.loser_watchlist_key)
#                     if loser_candidates:
#                         pipe.hset(self.loser_watchlist_key, mapping={l['symbol']: json.dumps(l) for l in loser_candidates})
#                         pipe.expire(self.loser_watchlist_key, 28800)
#                     pipe.execute()

#                 time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error populating watchlist: {e}", exc_info=True)
#                 time.sleep(5)
#     def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
#         """
#         Checks for breakout conditions using a single fresh data fetch.
#         Added: For LONG trades, ltp must be >= +0.2% of day's open.
#             For SHORT trades, ltp must be <= -0.2% of day's open.
#         """
#         try:
#             if 'TOTAL' in limit_flags:
#                 return

#             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
#             if not live_ohlc_data:
#                 return  # Exit early if no live data is available

#             now_time = datetime.now(IST).time()
#             # NEW: Fetch currently monitored symbols to prevent race conditions.
#             currently_monitored = self._get_redis_set(self.monitored_symbols_key)

#             # Define the percentage thresholds as fractions.
#             LONG_PCT_THRESHOLD = 0.002    # 0.2%
#             SHORT_PCT_THRESHOLD = -0.002  # -0.2%

#             # --- Enforce Long Entry Start Time ---
#             if now_time >= self.account.long_entry_start_time:
#                 if 'BUY' not in limit_flags:
#                     gainer_symbols_raw = redis_client.hkeys(self.gainer_watchlist_key)
#                     gainer_symbols = {s.decode('utf-8') if isinstance(s, bytes) else s for s in gainer_symbols_raw}
#                     for symbol in gainer_symbols:
#                         # FIXED: Add check for symbols already being processed by another thread.
#                         if symbol in today_traded_symbols or symbol in currently_monitored:
#                             continue

#                         # --- NEW: SHARIA COMPLIANCE CHECK ---
#                         # If the filter is on, skip any stock not in our approved list.
#                         if self.account.use_sharia_compliant_stocks and symbol not in self.sharia_stocks:
#                             continue

#                         stock_data = live_ohlc_data.get(symbol)
#                         if not stock_data:
#                             continue

#                         # Safely get values using .get() to prevent errors
#                         ltp = stock_data.get('ltp', 0)
#                         open_price = stock_data.get('open', 0)
#                         is_breakout = ltp >= stock_data.get('high', float('inf'))
#                         # REVERTED: Strict equality check for open == low (no tolerance)
#                         is_open_low = open_price > 0 and open_price == stock_data.get('low')
#                         volume = stock_data.get('volume', 0)

#                         # --- New Percentage Logic ---
#                         pct_move_from_open = None
#                         # CRITICAL: This check prevents ZeroDivisionError if open_price is 0.
#                         if open_price > 0:
#                             pct_move_from_open = (ltp - open_price) / open_price

#                         # This check is robust, handling cases where the calculation couldn't be done.
#                         meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)

#                         # All conditions, including the new one, must be met.
#                         if is_breakout and is_open_low and volume > 2500 and meets_pct_condition:
#                             logger.info(
#                                 f"ALGO ({self.account.user.username}): BUY for {symbol} triggered. "
#                                 f"open={open_price}, high={stock_data.get('high')}, low={stock_data.get('low')}, ltp={ltp}"
#                             )
#                             limits = circuit_limits.get(symbol)
#                             if limits and ltp >= limits.get('upper', float('inf')):
#                                 logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
#                                 continue
                            
#                             # FIXED: Atomically add the symbol to the monitored set to prevent a second thread from trading it.
#                             if redis_client.sadd(self.monitored_symbols_key, symbol):
#                                 if self.check_and_increment_trade_count('BUY'):
#                                     self.place_algo_trade(symbol, ltp, 'BUY')
#                                     redis_client.hdel(self.gainer_watchlist_key, symbol)
#                                 else:
#                                     logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
#                                     redis_client.sadd(self.limit_reached_key, 'BUY')
#                                     self._check_total_limit()
#                                     # Since we didn't place a trade, remove the symbol from the monitored set.
#                                     redis_client.srem(self.monitored_symbols_key, symbol)
#                             else:
#                                 logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

#             # --- Enforce Short Entry Start Time ---
#             if now_time >= self.account.short_entry_start_time:
#                 if 'SELL' not in limit_flags:
#                     loser_symbols_raw = redis_client.hkeys(self.loser_watchlist_key)
#                     loser_symbols = {s.decode('utf-8') if isinstance(s, bytes) else s for s in loser_symbols_raw}
#                     for symbol in loser_symbols:
#                         # FIXED: Add check for symbols already being processed by another thread.
#                         if symbol in today_traded_symbols or symbol in currently_monitored:
#                             continue
                        
#                         # --- NEW: SHARIA COMPLIANCE CHECK ---
#                         # Also apply the filter for short selling candidates.
#                         if self.account.use_sharia_compliant_stocks and symbol not in self.sharia_stocks:
#                             continue

#                         stock_data = live_ohlc_data.get(symbol)
#                         if not stock_data:
#                             continue

#                         ltp = stock_data.get('ltp', 0)
#                         open_price = stock_data.get('open', 0)
#                         is_breakdown = ltp <= stock_data.get('low', -float('inf'))
#                         # REVERTED: Strict equality check for open == high (no tolerance)
#                         is_open_high = open_price > 0 and open_price == stock_data.get('high')
#                         volume = stock_data.get('volume', 0)

#                         # --- New Percentage Logic ---
#                         pct_move_from_open = None
#                         if open_price > 0:
#                             pct_move_from_open = (ltp - open_price) / open_price

#                         meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)

#                         if is_breakdown and is_open_high and volume > 2500 and meets_pct_condition:
#                             limits = circuit_limits.get(symbol)
#                             if limits and ltp <= limits.get('lower', -float('inf')):
#                                 logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
#                                 continue

#                             # FIXED: Atomically add the symbol to the monitored set to prevent a second thread from trading it.
#                             if redis_client.sadd(self.monitored_symbols_key, symbol):
#                                 if self.check_and_increment_trade_count('SELL'):
#                                     self.place_algo_trade(symbol, ltp, 'SELL')
#                                     redis_client.hdel(self.loser_watchlist_key, symbol)
#                                 else:
#                                     logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached.")
#                                     redis_client.sadd(self.limit_reached_key, 'SELL')
#                                     self._check_total_limit()
#                                     # Since we didn't place a trade, remove the symbol from the monitored set.
#                                     redis_client.srem(self.monitored_symbols_key, symbol)
#                             else:
#                                 logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)

#     def _check_total_limit(self):
#         """Helper to check if the total trade limit has been breached."""
#         today_str = datetime.now(IST).date().isoformat()
#         buy_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:BUY") or 0)
#         sell_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:SELL") or 0)
#         if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
#             redis_client.sadd(self.limit_reached_key, 'TOTAL')
#             logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit reached.")

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
#     def place_order_with_retry(self, **kwargs):
#         """Places a broker order with retry logic."""
#         return self.kite.place_order(**kwargs)

#     def place_algo_trade(self, symbol, ltp, transaction_type):
#         """Places an algo trade order and handles all potential failure modes."""
#         trade = None
#         try:
#             quantity = math.floor(self.account.algotrading_capital / ltp)
#             if quantity == 0:
#                 self._handle_failed_placement(None, transaction_type, reason="Insufficient capital")
#                 return
            
#             index_symbol, index_at_entry = None, None
#             if self.account.use_index_exit:
#                 index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
#                 if index_symbol:
#                     try:
#                         full_index_symbol = f"NSE:{index_symbol}"
#                         quote = self.kite.quote(full_index_symbol)
#                         index_at_entry = quote[full_index_symbol]['last_price']
#                     except Exception as e:
#                         logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Error: {e}")
#                         index_symbol, index_at_entry = None, None

#             with transaction.atomic():
#                 trade = AlgoTrade.objects.create(
#                     account=self.account, 
#                     symbol=symbol, 
#                     transaction_type=transaction_type,
#                     entry_price=ltp, 
#                     quantity=quantity, 
#                     status='PENDING_ENTRY', 
#                     index_symbol=index_symbol, 
#                     index_at_entry=index_at_entry
#                 )
#                 account_to_update = Account.objects.select_for_update().get(id=self.account.id)
#                 if transaction_type == 'BUY':
#                     account_to_update.buy_trades_today += 1
#                 else:
#                     account_to_update.sell_trades_today += 1
#                 account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
#                 self.account = account_to_update

#             order_id = self.place_order_with_retry(
#                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
#                 tradingsymbol=symbol, transaction_type=transaction_type,
#                 quantity=quantity, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_MARKET,
#             )
            
#             trade.entry_order_id = order_id
#             trade.save(update_fields=['entry_order_id'])
            
#             # FIXED: We now add the symbol to the monitored symbols set at the beginning of the function
#             # and remove it upon failure. The `today_traded_symbols` key will be updated once the trade
#             # is reconciled in `reconcile_trades`.
#             redis_client.sadd(self.traded_symbols_key, symbol)
#             logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

#         except TokenException as e:
#             logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
#             self.is_running = False
#             self._handle_failed_placement(trade, transaction_type, reason="TokenException")
#         except (GeneralException, OrderException) as e:
#             logger.error(f"ALGO ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
#             self._handle_failed_placement(trade, transaction_type, reason="BrokerException")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
#             self._handle_failed_placement(trade, transaction_type, reason="UnhandledException")

#     def _handle_failed_placement(self, trade, transaction_type, reason=""):
#         """Robustly rolls back state, prioritizing DB, after a failed trade placement."""
#         logger.warning(f"ALGO ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")
        
#         try:
#             with transaction.atomic():
#                 if trade and trade.id:
#                     trade_to_fail = AlgoTrade.objects.get(id=trade.id)
#                     trade_to_fail.status = 'FAILED'
#                     trade_to_fail.save()
                
#                 account_to_update = Account.objects.select_for_update().get(id=self.account.id)
#                 if transaction_type == 'BUY':
#                     account_to_update.buy_trades_today = max(0, account_to_update.buy_trades_today - 1)
#                 else:
#                     account_to_update.sell_trades_today = max(0, account_to_update.sell_trades_today - 1)
#                 account_to_update.save()
#                 self.account = account_to_update
            
#             today_str = datetime.now(IST).date().isoformat()
#             redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")
#             # FIXED: Remove the symbol from the monitored set on failure so it can be re-evaluated.
#             if trade and trade.symbol:
#                 redis_client.srem(self.monitored_symbols_key, trade.symbol)

#         except Exception as e:
#             logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

#     def monitor_trades(self):
#         """Monitors all open trades for exit conditions using efficient batch LTP calls."""
#         try:
#             open_trades_list = list(self.open_trades.values())
#             if not open_trades_list:
#                 return

#             stock_symbols_to_fetch = {f"NSE:{trade.symbol}" for trade in open_trades_list}
#             index_symbols_to_fetch = {f"NSE:{trade.index_symbol}" for trade in open_trades_list if self.account.use_index_exit and trade.index_symbol}
#             all_symbols = list(stock_symbols_to_fetch | index_symbols_to_fetch)

#             quotes = {}
#             if all_symbols:
#                 try:
#                     quotes = self.kite.ltp(all_symbols)
#                 except Exception as e:
#                     logger.warning(f"ALGO ({self.account.user.username}): Could not fetch batch LTP for monitoring: {e}")
#                     return

#             unrealized_pnl = 0
#             exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

#             for trade in open_trades_list:
#                 full_symbol = f"NSE:{trade.symbol}"
#                 ltp_data = quotes.get(full_symbol)
#                 ltp = ltp_data['last_price'] if ltp_data else trade.entry_price

#                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
#                 unrealized_pnl += pnl

#                 if str(trade.id) in exiting_trade_ids:
#                     continue

#                 if ltp_data:
#                     self.monitor_stock_exit(trade, ltp)

#                 if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
#                     full_index_symbol = f"NSE:{trade.index_symbol}"
#                     index_ltp_data = quotes.get(full_index_symbol)
#                     if index_ltp_data:
#                         self.monitor_index_exit(trade, index_ltp_data['last_price'])

#             self._check_pnl_exit_conditions(unrealized_pnl)

#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)
    
#     def _check_pnl_exit_conditions(self, unrealized_pnl):
#         """Checks if the total daily P&L has hit the profit or loss target."""
#         if not self.account.pnl_exit_enabled:
#             return

#         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        
#         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
#         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
#         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

#         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
#         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)

#         if net_pnl >= profit_target or net_pnl <= stop_loss:
#             reason = f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})"
#             logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            
#             redis_client.sadd(self.limit_reached_key, 'TOTAL')
            
#             for trade in list(self.open_trades.values()):
#                 self.exit_trade(trade, "Daily P&L Limit")

#     def monitor_stock_exit(self, trade, stock_ltp):
#         """Checks exit conditions for a single stock trade."""
#         try:
#             if trade.transaction_type == 'BUY':
#                 trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
#                 target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
#                 stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
#                 trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                
#                 if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
#                 elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
#                 elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
#             else: # SELL
#                 trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
#                 target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
#                 stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
#                 trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)

#                 if stock_ltp <= target: self.exit_trade(trade, "Stock Target Hit")
#                 elif stock_ltp >= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
#                 elif stock_ltp >= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

#     def monitor_index_exit(self, trade, index_ltp):
#         """Checks index-based exit conditions."""
#         try:
#             if trade.transaction_type == 'BUY':
#                 trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
#                 target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
#                 stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
#                 trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)

#                 if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
#                 elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
#                 elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
#             else: # SELL
#                 trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
#                 target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
#                 stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
#                 trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                
#                 if index_ltp <= target: self.exit_trade(trade, "Index Target Hit")
#                 elif index_ltp >= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
#                 elif index_ltp >= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
#         except Exception as e:
#             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)

#     def exit_trade(self, trade, reason=""):
#         """Places an exit order for a trade."""
#         lock_key = f"exit_lock_{trade.id}"
#         if redis_client.set(lock_key, 'locked', nx=True, ex=60):
#             try:
#                 redis_client.sadd(self.exiting_trades_key, trade.id)
#                 exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                
#                 with transaction.atomic():
#                     trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
#                     if trade_to_update.status != 'OPEN':
#                         redis_client.srem(self.exiting_trades_key, trade.id)
#                         redis_client.delete(lock_key)
#                         return
                    
#                     order_id = self.place_order_with_retry(
#                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
#                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                         order_type=self.kite.ORDER_TYPE_MARKET
#                     )
#                     trade_to_update.status = 'PENDING_EXIT'
#                     trade_to_update.exit_order_id = order_id
#                     trade_to_update.save()
#                     logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
#             except AlgoTrade.DoesNotExist:
#                 logger.error(f"ALGO ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
#                 self.open_trades.pop(trade.id, None)
#                 redis_client.delete(lock_key)
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
#                 redis_client.srem(self.exiting_trades_key, trade.id)
#                 redis_client.delete(lock_key)

#     @transaction.atomic
#     def reconcile_trades(self):
#         """Periodically reconciles PENDING trades."""
#         pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
#         for trade in pending_entries:
#             try:
#                 order_history = self.kite.order_history(trade.entry_order_id)
#                 last_order = order_history[-1] if order_history else {}
                
#                 if last_order.get('status') == 'COMPLETE':
#                     filled_quantity = last_order.get('filled_quantity', 0)
#                     if filled_quantity > 0:
#                         trade.status = 'OPEN'
#                         trade.entry_price = last_order['average_price']
#                         if filled_quantity < trade.quantity:
#                             trade.quantity = filled_quantity
#                         trade.high_water_mark = trade.entry_price
#                         trade.low_water_mark = trade.entry_price
#                         if trade.index_at_entry:
#                             trade.index_high_water_mark = trade.index_at_entry
#                             trade.index_low_water_mark = trade.index_at_entry
#                         trade.save()
#                         self.open_trades[trade.id] = trade
#                         # FIXED: Remove the symbol from the monitored set after a successful entry.
#                         redis_client.srem(self.monitored_symbols_key, trade.symbol)
#                     else:
#                         self._handle_failed_placement(trade, trade.transaction_type)
#                 elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
#                     self._handle_failed_placement(trade, trade.transaction_type)
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

#         pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
#         for trade in pending_exits:
#             try:
#                 order_history = self.kite.order_history(trade.exit_order_id)
#                 last_order = order_history[-1] if order_history else {}

#                 if last_order.get('status') == 'COMPLETE':
#                     trade.status = 'CLOSED'
#                     trade.exit_price = last_order['average_price']
#                     trade.exit_time = timezone.now()
#                     pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
#                     trade.pnl = pnl
#                     trade.save()
                    
#                     redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                    
#                     self.open_trades.pop(trade.id, None)
#                     pipe = redis_client.pipeline()
#                     pipe.srem(self.exiting_trades_key, trade.id)
#                     pipe.delete(f"exit_lock_{trade.id}")
#                     pipe.execute()
#                 elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
#                     trade.status = 'OPEN'
#                     trade.exit_order_id = None
#                     trade.save()
#                     redis_client.srem(self.exiting_trades_key, trade.id)
#                     redis_client.delete(f"exit_lock_{trade.id}")
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")

#     def _batch_update_watermarks(self):
#         """Efficiently saves all watermark updates to the database in a single batch."""
#         if self.open_trades:
#             try:
#                 AlgoTrade.objects.bulk_update(
#                     list(self.open_trades.values()), 
#                     ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
#                 )
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}")

#     def run(self):
#         """The main run loop for the client thread."""
#         if not self.is_running: return
#         logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        
#         watchlist_thread = threading.Thread(target=self.populate_watchlist, daemon=True)
#         watchlist_thread.start()

#         while self.is_running:
#             try:
#                 now_ts = time.time()
#                 self.daily_reset()

#                 if now_ts - self.last_settings_refresh_time > 60:
#                     self.account.refresh_from_db()
#                     self.last_settings_refresh_time = now_ts
                
#                 if is_trading_window_open(self.account):
#                     self.reconcile_trades()

#                     # <<< --- SIMPLIFIED: Fetches moved out of a conditional block --- >>>
#                     circuit_limits = self._get_redis_json('circuit_limits', {})
#                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
#                     limit_flags = self._get_redis_set(self.limit_reached_key)

#                     # <<< --- SIMPLIFIED: live_ohlc_data argument removed --- >>>
#                     self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)
#                     self.monitor_trades()

#                     if now_ts - self.last_watermark_update_time > 3:
#                         self._batch_update_watermarks()
#                         self.last_watermark_update_time = now_ts
                
#                 time.sleep(getattr(settings, 'ALGO_LOOP_INTERVAL', 0.1))
#             except Account.DoesNotExist:
#                 logger.error(f"ALGO ({self.account.user.username}): Account no longer exists. Stopping thread.")
#                 self.is_running = False
#             except Exception as e:
#                 logger.critical(f"ALGO ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
#                 self.is_running = False

#         logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")

# class Command(BaseCommand):
#     help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

#     def handle(self, *args, **options):
#         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))
#         # --- NEW: Self-healing check for NFO instrument cache ---
#         if not redis_client.exists('nfo_instrument_cache'):
#             self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
#             try:
#                 from trading.option_trading_engine import cache_nfo_instruments_for_day
#                 cache_nfo_instruments_for_day()
#                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
#             except Exception as e:
#                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {e}"))
#                 self.stdout.write(self.style.ERROR("The Options Trading Engine will not be able to start any clients."))
#         # --- NEW: Self-healing check for CandleDataEngine ---
#         # The CandleDataEngine is now assumed to be a separate, persistent service.
#         # It's no longer initialized here.
#         # You should be running it via the `run_services.py` command.
        
#         def signal_handler(sig, frame):
#             self.stdout.write(self.style.WARNING('Shutdown signal received. Stopping threads gracefully...'))
#             shutdown_event.set()

#         signal.signal(signal.SIGINT, signal_handler)
#         signal.signal(signal.SIGTERM, signal_handler)

#         with ThreadPoolExecutor(max_workers=100) as executor:
#             while not shutdown_event.is_set():
#                 self.stdout.write("Checking for active algo clients...")
#                 try:
#                     # --- Cash Algo Clients ---
#                     with master_lock:
#                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
#                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        
#                         active_account_ids = {acc.id for acc in active_accounts}

#                         # Stop threads for deactivated accounts
#                         for account_id, client_data in list(running_client_threads.items()):
#                             if account_id not in active_account_ids or not client_data['instance'].is_running:
#                                 self.stdout.write(f"Stopping thread for deactivated account {account_id}...")
#                                 client_data['instance'].is_running = False
#                                 del running_client_threads[account_id]

#                         # --- PHASE 1: INITIALIZE ALL NEW CLIENTS SAFELY ---
#                         clients_to_launch = []
#                         for account in active_accounts:
#                             if account.id not in running_client_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
#                                     client_instance = TradingClient(account)
#                                     if client_instance.is_running:
#                                         clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
#                                 except Exception as e:
#                                     logger.error(f"Failed to initialize CASH client for account {account.id}: {e}", exc_info=True)
                        
#                         # --- PHASE 2: LAUNCH ALL INITIALIZED CLIENTS INSTANTLY ---
#                         for client_instance in clients_to_launch:
#                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

#                     # --- Options Algo Clients ---
#                     with master_option_lock:
#                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
#                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                        
#                         active_option_ids = {acc.id for acc in active_option_accounts}
                        
#                         # Stop threads for deactivated accounts
#                         for account_id, client_data in list(running_option_client_threads.items()):
#                             if account_id not in active_option_ids or not client_data['instance'].is_running:
#                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
#                                 client_data['instance'].is_running = False
#                                 del running_option_client_threads[account_id]

#                         # --- PHASE 1: INITIALIZE ALL NEW OPTION CLIENTS SAFELY ---
#                         option_clients_to_launch = []
#                         for account in active_option_accounts:
#                             if account.id not in running_option_client_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
#                                     client_instance = OptionsTradingClient(account)
#                                     if client_instance.is_running:
#                                         option_clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
#                                 except Exception as e:
#                                     logger.error(f"Failed to initialize OPTIONS client for account {account.id}: {e}", exc_info=True)

#                         # --- PHASE 2: LAUNCH ALL INITIALIZED OPTION CLIENTS INSTANTLY ---
#                         for client_instance in option_clients_to_launch:
#                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_option_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}
                        
#                     # --- Retest Breakout Clients ---
#                     with master_retest_lock:
#                         potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
#                         active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
#                         active_retest_ids = {acc.id for acc in active_retest_accounts}

#                         # Stop threads for deactivated accounts
#                         for account_id, client_data in list(running_retest_client_threads.items()):
#                             if account_id not in active_retest_ids or not client_data['instance'].is_running:
#                                 self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
#                                 client_data['instance'].is_running = False
#                                 del running_retest_client_threads[account_id]

#                         # Launch new threads
#                         retest_clients_to_launch = []
#                         for account in active_retest_accounts:
#                             if account.id not in running_retest_client_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing RETEST client for {account.user.username}...")
#                                     # Fix: Don't pass the candle_engine instance
#                                     client_instance = RetestBreakoutClient(account)
#                                     if client_instance.is_running:
#                                         retest_clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
#                                 except Exception as e:
#                                     logger.error(f"Failed to initialize RETEST client for account {account.id}: {e}", exc_info=True)
                            
#                         for client_instance in retest_clients_to_launch:
#                             self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_retest_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

#                     self.stdout.write(f"Currently managing {len(running_client_threads)} cash, {len(running_option_client_threads)} option, and {len(running_retest_client_threads)} retest clients.")

#                 except Exception as e:
#                     logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
#                 shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

#             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
#             for client_data in running_client_threads.values():
#                 client_data['instance'].is_running = False
#             for client_data in running_option_client_threads.values():
#                 client_data['instance'].is_running = False
#             for client_data in running_retest_client_threads.values():
#                 client_data['instance'].is_running = False
                
#             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

import logging
import threading
import time
import json
import redis
import math
import pytz
from datetime import date, datetime, time as dt_time, timedelta
from concurrent.futures import ThreadPoolExecutor
import signal
from django.core.management.base import BaseCommand
from django.db import transaction, OperationalError
from trading.models import Account, AlgoTrade
from trading.utils import get_redis_connection, get_kite
from django.conf import settings
from django.utils import timezone
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
from trading.option_trading_engine import OptionsTradingClient
from trading.retest_breakout_engine import RetestBreakoutClient # <-- Import the retest client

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
running_retest_client_threads = {}
master_retest_lock = threading.Lock()
shutdown_event = threading.Event()
def is_trading_window_open(account):
    """
    Checks if the current time is within the user-defined trading window.
    """
    now = datetime.now(IST)
    if not account.trading_start_time or not account.trading_end_time:
        return False
    # Ensure all time checks are done within the correct day
    return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5


class TradingClient:
    """
    Manages all trading logic for a single client account.
    """
    # --- Lua Script for Atomic Check/Increment (Fix for double-entry) ---
    # This script checks if the symbol is already monitored and if the trade limit
    # has been reached, all in a single, atomic operation to prevent race conditions.
    ATOMIC_CHECK_SCRIPT = """
    local monitored_key = KEYS[1]
    local count_key = KEYS[2]
    local symbol = ARGV[1]
    local max_trades = tonumber(ARGV[2])

    if redis.call('sismember', monitored_key, symbol) == 1 then
        return 0 -- Already monitored
    end

    local count = redis.call('GET', count_key)
    count = count and tonumber(count) or 0
    if count >= max_trades then
        return 0 -- Trade limit reached
    end

    redis.call('SADD', monitored_key, symbol)
    redis.call('INCR', count_key)
    redis.call('EXPIRE', count_key, 86400)
    return 1 -- Success
    """
    
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)
        # --- Redis Keys ---
        today_in_india = datetime.now(IST).date()
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today_in_india}"
        self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today_in_india}"
        self.token_expired_key = f"token_expired:{self.account.id}"
        self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today_in_india.isoformat()}"
        self.last_daily_check = None
        self.open_trades = {}
        self.last_watermark_update_time = time.time()
        self.last_settings_refresh_time = time.time()

        if not redis_client:
            logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
            return # Exit early
        elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
            self.is_running = False
            return # Exit early
        
        self._load_open_trades_from_db()
        self._sync_trade_counts_from_db()

    def _get_redis_set(self, key):
        """
        Safely gets a set from Redis, correctly handling both bytes and strings to prevent crashes.
        """
        try:
            raw_set = redis_client.smembers(key) or set()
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
            redis_client.set(self.daily_pnl_key, 0, ex=86400) # Reset P&L key
            logger.info(f"ALGO ({self.account.user.username}): New trading day. Resetting trade counts.")
        else:
            start_of_day = IST.localize(datetime.combine(today_in_india, dt_time.min))
            closed_trades = AlgoTrade.objects.filter(
                account=self.account, status='CLOSED', exit_time__gte=start_of_day
            )
            realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
            redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
            logger.info(f"ALGO ({self.account.user.username}): Synced today's realized P&L to Redis: {realized_pnl:.2f}")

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
        """Continuously populates watchlists based on top gainers/losers, applying sector filter correctly."""
        while self.is_running:
            try:
                limit_flags = self._get_redis_set(self.limit_reached_key)

                # Fetch all stocks' data to enable comprehensive filtering
                all_stock_data = self._get_redis_json('live_ohlc_data', {})
                if not all_stock_data:
                    time.sleep(1)
                    continue
                
                # Long Watchlist Logic
                if 'BUY' not in limit_flags and 'TOTAL' not in limit_flags:
                    if self.account.use_sector_filter:
                        top_sectors = self._get_redis_json('top_sectors', [])
                        top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                        
                        # Filter all stocks to only those in the top gaining sectors
                        all_gainer_candidates = [
                            {'symbol': s, 'change': (all_stock_data[s].get('ltp', 0) - all_stock_data[s].get('open', 0)) / all_stock_data[s].get('open', 1)}
                            for s in all_stock_data
                            if all_stock_data[s].get('open') != 0 and settings.STOCK_INDEX_MAPPING.get(s) in top_gaining_sector_names
                        ]
                        
                        # Sort by change descending and take top N
                        all_gainer_candidates.sort(key=lambda x: x['change'], reverse=True)
                        gainer_candidates = all_gainer_candidates[:self.account.top_n_candidates]
                        logger.info(f"ALGO ({self.account.user.username}): Populated gainer watchlist with Sectorial flow flow of stocks {len(gainer_candidates)} stocks: {[g['symbol'] for g in gainer_candidates]}")

                    else:
                        # Original logic: rely on pre-computed top gainers from a global list
                        top_gainers = self._get_redis_json('top_gainers', [])
                        gainer_candidates = [g for g in top_gainers if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]
                        logger.info(f"ALGO ({self.account.user.username}): Populated gainer watchlist with noraml flow of stocks {len(gainer_candidates)} stocks: {[g['symbol'] for g in gainer_candidates]}")

                    pipe = redis_client.pipeline()
                    pipe.delete(self.gainer_watchlist_key)
                    if gainer_candidates:
                        pipe.hset(self.gainer_watchlist_key, mapping={g['symbol']: json.dumps(g) for g in gainer_candidates})
                        pipe.expire(self.gainer_watchlist_key, 28800)
                        logger.info(f"ALGO ({self.account.user.username}): Populated gainer watchlist with {len(gainer_candidates)} stocks: {[g['symbol'] for g in gainer_candidates]}")
                    pipe.execute()

                # Short Watchlist Logic
                if 'SELL' not in limit_flags and 'TOTAL' not in limit_flags:
                    if self.account.use_sector_filter:
                        bottom_sectors = self._get_redis_json('bottom_sectors', [])
                        top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                        
                        # Filter all stocks to only those in the top losing sectors
                        all_loser_candidates = [
                            {'symbol': s, 'change': (all_stock_data[s].get('ltp', 0) - all_stock_data[s].get('open', 0)) / all_stock_data[s].get('open', 1)}
                            for s in all_stock_data
                            if all_stock_data[s].get('open') != 0 and settings.STOCK_INDEX_MAPPING.get(s) in top_falling_sector_names
                        ]
                        
                        # Sort by change ascending and take top N
                        all_loser_candidates.sort(key=lambda x: x['change'])
                        loser_candidates = all_loser_candidates[:self.account.top_n_candidates]
                    else:
                        # Original logic: rely on pre-computed top losers from a global list
                        top_losers = self._get_redis_json('top_losers', [])
                        loser_candidates = [l for l in top_losers if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]
                    
                    pipe = redis_client.pipeline()
                    pipe.delete(self.loser_watchlist_key)
                    if loser_candidates:
                        pipe.hset(self.loser_watchlist_key, mapping={l['symbol']: json.dumps(l) for l in loser_candidates})
                        pipe.expire(self.loser_watchlist_key, 28800)
                        logger.info(f"ALGO ({self.account.user.username}): Populated loser watchlist with {len(loser_candidates)} stocks: {[l['symbol'] for l in loser_candidates]}")
                    pipe.execute()
                
                time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating watchlist: {e}", exc_info=True)
                time.sleep(5)

    def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
        """
        Checks for breakout conditions using a single fresh data fetch.
        """
        try:
            if 'TOTAL' in limit_flags:
                return

            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            if not live_ohlc_data:
                return

            now_time = datetime.now(IST).time()
            
            gainer_watchlist_raw = redis_client.hgetall(self.gainer_watchlist_key) or {}
            gainer_watchlist = {
                (k.decode('utf-8') if isinstance(k, bytes) else k):
                json.loads(v.decode('utf-8') if isinstance(v, bytes) else v)
                for k, v in gainer_watchlist_raw.items()
            }

            loser_watchlist_raw = redis_client.hgetall(self.loser_watchlist_key) or {}
            loser_watchlist = {
                (k.decode('utf-8') if isinstance(k, bytes) else k):
                json.loads(v.decode('utf-8') if isinstance(v, bytes) else v)
                for k, v in loser_watchlist_raw.items()
            }
            
            # Two-pass logic for Long trades
            if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
                # Pass 1: Strict condition (Open == Low)
                found_strict_trade = self._check_and_trade_pass(
                    list(gainer_watchlist.keys()),
                    live_ohlc_data,
                    circuit_limits,
                    'BUY',
                    lambda data: data['open'] == data['low']
                )

                if not found_strict_trade:
                    # Pass 2: Tolerant condition
                    self._check_and_trade_pass(
                        list(gainer_watchlist.keys()),
                        live_ohlc_data,
                        circuit_limits,
                        'BUY',
                        lambda data: abs((data['ltp'] - data['low']) / data['low']) <= 0.0008 # 0.08% Tolerance
                    )

            # Two-pass logic for Short trades
            if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
                # Pass 1: Strict condition (Open == High)
                found_strict_trade = self._check_and_trade_pass(
                    list(loser_watchlist.keys()),
                    live_ohlc_data,
                    circuit_limits,
                    'SELL',
                    lambda data: data['open'] == data['high']
                )

                if not found_strict_trade:
                    # Pass 2: Tolerant condition
                    self._check_and_trade_pass(
                        list(loser_watchlist.keys()),
                        live_ohlc_data,
                        circuit_limits,
                        'SELL',
                        lambda data: abs((data['ltp'] - data['high']) / data['high']) <= 0.0008 # 0.08% Tolerance
                    )

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)


    def _check_and_trade_pass(self, symbols_to_check, live_ohlc_data, circuit_limits, trade_type, condition_func):
        """Helper to run a single pass of the breakout check and place a trade."""
        today_str = datetime.now(IST).date().isoformat()
        trade_count_key = f"trade_count:{self.account.id}:{today_str}:{trade_type}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day

        for symbol in symbols_to_check:
            # Check for total trade limit before trying to place an order
            if 'TOTAL' in self._get_redis_set(self.limit_reached_key):
                return False

            if self.account.use_sharia_compliant_stocks and symbol not in self.sharia_stocks:
                continue

            stock_data = live_ohlc_data.get(symbol)
            if not stock_data or not all(key in stock_data for key in ['open', 'high', 'low', 'ltp', 'volume']):
                continue

            ltp = stock_data['ltp']
            open_price = stock_data['open']

            if open_price == 0:
                continue
            
            is_breakout = False
            is_valid_move = False
            limits = circuit_limits.get(symbol, {})

            if trade_type == 'BUY':
                is_breakout = ltp >= stock_data['high']
                is_valid_move = ((ltp - open_price) / open_price) >= 0.002
                if ltp >= limits.get('upper', float('inf')):
                    continue
            else: # SELL
                is_breakout = ltp <= stock_data['low']
                is_valid_move = ((ltp - open_price) / open_price) <= -0.002
                if ltp <= limits.get('lower', -float('inf')):
                    continue
            
            is_open_condition_met = condition_func(stock_data)
            
            if is_breakout and is_open_condition_met and stock_data['volume'] > 2500 and is_valid_move:
                # FIXED: Use the atomic script to prevent race conditions
                if redis_client.eval(self.ATOMIC_CHECK_SCRIPT, 2, self.monitored_symbols_key, trade_count_key, symbol, max_trades):
                    self.place_algo_trade(symbol, ltp, trade_type)
                    # The symbol is removed from the watchlist in place_algo_trade's success path
                    return True # Trade placed, exit this pass
        return False

    def _check_total_limit(self):
        """Helper to check if the total trade limit has been breached."""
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
                self._handle_failed_placement(None, symbol, transaction_type, reason="Insufficient capital")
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
            
            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            
            trade.entry_order_id = order_id
            trade.save(update_fields=['entry_order_id'])
            
            redis_client.sadd(self.traded_symbols_key, symbol)
            
            # Remove from watchlist after successful placement
            if transaction_type == 'BUY':
                redis_client.hdel(self.gainer_watchlist_key, symbol)
            else:
                redis_client.hdel(self.loser_watchlist_key, symbol)

            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

        except TokenException as e:
            logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
            self.is_running = False
            self._handle_failed_placement(trade, symbol, transaction_type, reason="TokenException")
        except (GeneralException, OrderException) as e:
            logger.error(f"ALGO ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
            self._handle_failed_placement(trade, symbol, transaction_type, reason="BrokerException")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
            self._handle_failed_placement(trade, symbol, transaction_type, reason="UnhandledException")

    def _handle_failed_placement(self, trade, symbol, transaction_type, reason=""):
        """Robustly rolls back state, prioritizing DB, after a failed trade placement."""
        logger.warning(f"ALGO ({self.account.user.username}): Rolling back failed {transaction_type} trade for {symbol}. Reason: {reason}")
        
        try:
            with transaction.atomic():
                if trade and trade.id:
                    trade_to_fail = AlgoTrade.objects.get(id=trade.id)
                    trade_to_fail.status = 'FAILED'
                    trade_to_fail.save()
                
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today = max(0, account_to_update.buy_trades_today - 1)
                else:
                    account_to_update.sell_trades_today = max(0, account_to_update.sell_trades_today - 1)
                account_to_update.save()
                self.account = account_to_update
            
            today_str = datetime.now(IST).date().isoformat()
            redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")
            redis_client.srem(self.monitored_symbols_key, symbol)

        except Exception as e:
            logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

    def monitor_trades(self):
        """Monitors all open trades for exit conditions using efficient batch LTP calls."""
        try:
            open_trades_list = list(self.open_trades.values())
            if not open_trades_list:
                return

            stock_symbols_to_fetch = {f"NSE:{trade.symbol}" for trade in open_trades_list}
            index_symbols_to_fetch = {f"NSE:{trade.index_symbol}" for trade in open_trades_list if self.account.use_index_exit and trade.index_symbol}
            all_symbols = list(stock_symbols_to_fetch | index_symbols_to_fetch)

            quotes = {}
            if all_symbols:
                try:
                    quotes = self.kite.ltp(all_symbols)
                except Exception as e:
                    logger.warning(f"ALGO ({self.account.user.username}): Could not fetch batch LTP for monitoring: {e}")
                    return

            unrealized_pnl = 0
            exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

            for trade in open_trades_list:
                full_symbol = f"NSE:{trade.symbol}"
                ltp_data = quotes.get(full_symbol)
                ltp = ltp_data['last_price'] if ltp_data else trade.entry_price

                pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                unrealized_pnl += pnl

                if str(trade.id) in exiting_trade_ids:
                    continue

                if ltp_data:
                    self.monitor_stock_exit(trade, ltp)

                if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
                    full_index_symbol = f"NSE:{trade.index_symbol}"
                    index_ltp_data = quotes.get(full_index_symbol)
                    if index_ltp_data:
                        self.monitor_index_exit(trade, index_ltp_data['last_price'])

            self._check_pnl_exit_conditions(unrealized_pnl)

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)
    
    def _check_pnl_exit_conditions(self, unrealized_pnl):
        """Checks if the total daily P&L has hit the profit or loss target."""
        if not self.account.pnl_exit_enabled:
            return

        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        
        closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
        total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
        net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

        profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
        stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})"
            logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            
            redis_client.sadd(self.limit_reached_key, 'TOTAL')
            
            for trade in list(self.open_trades.values()):
                self.exit_trade(trade, "Daily P&L Limit")

    def monitor_stock_exit(self, trade, stock_ltp):
        """Checks exit conditions for a single stock trade."""
        try:
            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                
                if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
                elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
                elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
            else: # SELL
                trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
                target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)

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

                if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
                elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
                elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
            else: # SELL
                trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
                target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                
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
                redis_client.sadd(self.exiting_trades_key, trade.id)
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                
                with transaction.atomic():
                    trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    if trade_to_update.status != 'OPEN':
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
                self.open_trades.pop(trade.id, None)
                redis_client.delete(lock_key)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
                redis_client.srem(self.exiting_trades_key, trade.id)
                redis_client.delete(lock_key)

    @transaction.atomic
    def reconcile_trades(self):
        """Periodically reconciles PENDING trades."""
        pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
        for trade in pending_entries:
            try:
                order_history = self.kite.order_history(trade.entry_order_id)
                last_order = order_history[-1] if order_history else {}
                
                if last_order.get('status') == 'COMPLETE':
                    filled_quantity = last_order.get('filled_quantity', 0)
                    if filled_quantity > 0:
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        if filled_quantity < trade.quantity:
                            trade.quantity = filled_quantity
                        trade.high_water_mark = trade.entry_price
                        trade.low_water_mark = trade.entry_price
                        if trade.index_at_entry:
                            trade.index_high_water_mark = trade.index_at_entry
                            trade.index_low_water_mark = trade.index_at_entry
                        trade.save()
                        self.open_trades[trade.id] = trade
                    else:
                        self._handle_failed_placement(trade, trade.symbol, trade.transaction_type)
                elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                    self._handle_failed_placement(trade, trade.symbol, trade.transaction_type)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

        pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
        for trade in pending_exits:
            try:
                order_history = self.kite.order_history(trade.exit_order_id)
                last_order = order_history[-1] if order_history else {}

                if last_order.get('status') == 'COMPLETE':
                    trade.status = 'CLOSED'
                    trade.exit_price = last_order['average_price']
                    trade.exit_time = timezone.now()
                    pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                    trade.pnl = pnl
                    trade.save()
                    
                    redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                    
                    self.open_trades.pop(trade.id, None)
                    pipe = redis_client.pipeline()
                    pipe.srem(self.exiting_trades_key, trade.id)
                    pipe.delete(f"exit_lock_{trade.id}")
                    pipe.execute()
                elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                    trade.save()
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    redis_client.delete(f"exit_lock_{trade.id}")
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
                    self.account.refresh_from_db()
                    self.last_settings_refresh_time = now_ts
                
                if is_trading_window_open(self.account):
                    self.reconcile_trades()

                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
                    limit_flags = self._get_redis_set(self.limit_reached_key)

                    self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)
                    self.monitor_trades()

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
        if not redis_client.exists('nfo_instrument_cache'):
            self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
            try:
                from trading.option_trading_engine import cache_nfo_instruments_for_day
                cache_nfo_instruments_for_day()
                self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {e}"))
                self.stdout.write(self.style.ERROR("The Options Trading Engine will not be able to start any clients."))
        
        def signal_handler(sig, frame):
            self.stdout.write(self.style.WARNING('Shutdown signal received. Stopping threads gracefully...'))
            shutdown_event.set()

        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

        with ThreadPoolExecutor(max_workers=100) as executor:
            while not shutdown_event.is_set():
                self.stdout.write("Checking for active algo clients...")
                try:
                    with master_lock:
                        potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
                        active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        
                        active_account_ids = {acc.id for acc in active_accounts}

                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_client_threads[account_id]

                        clients_to_launch = []
                        for account in active_accounts:
                            if account.id not in running_client_threads:
                                try:
                                    self.stdout.write(f"Initializing CASH client for {account.user.username}...")
                                    client_instance = TradingClient(account)
                                    if client_instance.is_running:
                                        clients_to_launch.append(client_instance)
                                    else:
                                        self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
                                except Exception as e:
                                    logger.error(f"Failed to initialize CASH client for account {account.id}: {e}", exc_info=True)
                        
                        for client_instance in clients_to_launch:
                            self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

                    with master_option_lock:
                        potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
                        active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                        
                        active_option_ids = {acc.id for acc in active_option_accounts}
                        
                        for account_id, client_data in list(running_option_client_threads.items()):
                            if account_id not in active_option_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_option_client_threads[account_id]

                        option_clients_to_launch = []
                        for account in active_option_accounts:
                            if account.id not in running_option_client_threads:
                                try:
                                    self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
                                    client_instance = OptionsTradingClient(account)
                                    if client_instance.is_running:
                                        option_clients_to_launch.append(client_instance)
                                    else:
                                        self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
                                except Exception as e:
                                    logger.error(f"Failed to initialize OPTIONS client for account {account.id}: {e}", exc_info=True)

                        for client_instance in option_clients_to_launch:
                            self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_option_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}
                        
                    with master_retest_lock:
                        potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
                        active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
                        active_retest_ids = {acc.id for acc in active_retest_accounts}

                        for account_id, client_data in list(running_retest_client_threads.items()):
                            if account_id not in active_retest_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_retest_client_threads[account_id]

                        retest_clients_to_launch = []
                        for account in active_retest_accounts:
                            if account.id not in running_retest_client_threads:
                                try:
                                    self.stdout.write(f"Initializing RETEST client for {account.user.username}...")
                                    client_instance = RetestBreakoutClient(account)
                                    if client_instance.is_running:
                                        retest_clients_to_launch.append(client_instance)
                                    else:
                                        self.stdout.write(self.style.WARNING(f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
                                except Exception as e:
                                    logger.error(f"Failed to initialize RETEST client for account {account.id}: {e}", exc_info=True)
                            
                        for client_instance in retest_clients_to_launch:
                            self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_retest_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

                    self.stdout.write(f"Currently managing {len(running_client_threads)} cash, {len(running_option_client_threads)} option, and {len(running_retest_client_threads)} retest clients.")

                except Exception as e:
                    logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
                shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

            self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
            for client_data in running_client_threads.values():
                client_data['instance'].is_running = False
            for client_data in running_option_client_threads.values():
                client_data['instance'].is_running = False
            for client_data in running_retest_client_threads.values():
                client_data['instance'].is_running = False
                
            self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))
