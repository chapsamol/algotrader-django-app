



# # # trading/management/commands/run_algotrader.py
# # import logging
# # import threading
# # import time
# # import json
# # import redis
# # import math
# # import pytz
# # from datetime import date, datetime, time as dt_time, timedelta
# # from concurrent.futures import ThreadPoolExecutor
# # import signal
# # from django.core.management.base import BaseCommand
# # from django.db import transaction, OperationalError
# # from trading.models import Account, AlgoTrade
# # from trading.utils import get_redis_connection, get_kite
# # from django.conf import settings
# # from django.utils import timezone
# # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # from trading.option_trading_engine import OptionsTradingClient
# # from trading.retest_breakout_engine import RetestBreakoutClient
# # from trading.cash_breakout_engine import CashBreakoutClient 
# # from trading.cash_breakdown_engine import CashBreakdownClient # NEW: Import Short Sell Engine

# # from trading.websockets import cache_instruments_for_day
# # from trading.nifty_straddle_client import NiftyStraddleClient  # or where you placed the class

# # # --- Logger Setup ---
# # logger = logging.getLogger(__name__)
# # IST = pytz.timezone('Asia/Kolkata')

# # # --- Redis Client ---
# # redis_client = get_redis_connection()

# # # --- Global State Management ---
# # running_client_threads = {}
# # master_lock = threading.Lock()
# # running_option_client_threads = {}
# # master_option_lock = threading.Lock()
# # shutdown_event = threading.Event()
# # running_retest_client_threads = {}    # retest clients
# # master_retest_lock = threading.Lock()
# # running_breakout_cash_threads = {}
# # master_breakout_cash_lock = threading.Lock()
# # running_breakdown_cash_threads = {}    # NEW: Breakdown cash clients
# # master_breakdown_cash_lock = threading.Lock() # NEW: Breakdown lock
# # MARKET_OPEN_TIME = dt_time(9, 15)

# # # --- Reconciliation Settings ---
# # API_CALL_LIMIT_PER_SECOND = 10
# # RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND
# # RECONCILIATION_INTERVAL_SECONDS = 3


# # def is_trading_window_open(account):
# #     """
# #     Checks if the current time is within the user-defined trading window.
# #     """
# #     now = datetime.now(IST)
# #     if not account.trading_start_time or not account.trading_end_time:
# #         return False
# #     return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5


# # class TradingClient:
# #     """
# #     Manages all trading logic for a single client account.
# #     This version relies exclusively on periodic API checks for order reconciliation and
# #     uses Redis for all live market data (LTP/OHLC) lookups.
# #     """
# #     def __init__(self, account):
# #         self.account = account
# #         self.kite = get_kite(account)
# #         self.lock = threading.Lock()
# #         self.is_running = True
# #         self.sharia_stocks = set(getattr(settings, 'SHARIA_COMPLIANT_STOCKS', []))
# #         # --- Redis Keys ---
# #         today_in_india = datetime.now(IST).date()
# #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# #         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
# #         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today_in_india}"
# #         self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today_in_india}"
# #         self.token_expired_key = f"token_expired:{self.account.id}"
# #         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today_in_india.isoformat()}"
# #         self.last_daily_check = None
# #         self.open_trades = {}
# #         self.last_watermark_update_time = time.time()
# #         self.last_settings_refresh_time = time.time()
# #         self.last_reconcile_time = time.time()

# #         if not redis_client:
# #             logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
# #             self.is_running = False
# #             return
# #         elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
# #             logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
# #             self.is_running = False
# #             return

# #         self._load_open_trades_from_db()
# #         self._sync_trade_counts_from_db()

# #     def _get_redis_set(self, key):
# #         try:
# #             raw_set = redis_client.smembers(key) or set()
# #             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# #         except redis.RedisError as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
# #             return set()

# #     def _get_redis_json(self, key, default=None):
# #         try:
# #             raw = redis_client.get(key)
# #             return json.loads(raw) if raw else default
# #         except (redis.RedisError, json.JSONDecodeError, TypeError):
# #             return default

# #     def _load_open_trades_from_db(self):
# #         try:
# #             open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'])
# #             for trade in open_trades_in_db:
# #                 self.open_trades[trade.id] = trade
# #             if open_trades_in_db.exists():
# #                 logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open/pending trades from DB.")
# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Could not load open trades from DB: {e}")

# #     def _sync_trade_counts_from_db(self):
# #         today_in_india = datetime.now(IST).date()
# #         self.account.refresh_from_db()

# #         if self.account.last_trade_date != today_in_india:
# #             self.account.last_trade_date = today_in_india
# #             self.account.buy_trades_today = 0
# #             self.account.sell_trades_today = 0
# #             self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
# #             redis_client.delete(self.limit_reached_key)
# #             redis_client.set(self.daily_pnl_key, 0, ex=86400)
# #             logger.info(f"ALGO ({self.account.user.username}): New trading day. Resetting trade counts.")
# #         else:
# #             start_of_day = IST.localize(datetime.combine(today_in_india, dt_time.min))
# #             closed_trades = AlgoTrade.objects.filter(
# #                 account=self.account, status='CLOSED', exit_time__gte=start_of_day
# #             )
# #             realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
# #             redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
# #             logger.info(f"ALGO ({self.account.user.username}): Synced today's realized P&L to Redis: {realized_pnl:.2f}")

# #         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:BUY", self.account.buy_trades_today)
# #         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:SELL", self.account.sell_trades_today)
# #         logger.info(f"ALGO ({self.account.user.username}): Synced trade counts from DB to Redis (BUY: {self.account.buy_trades_today}, SELL: {self.account.sell_trades_today}).")

# #     def daily_reset(self):
# #         today_in_india = datetime.now(IST).date()
# #         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

# #         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
# #             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
# #             try:
# #                 keys_to_delete = [
# #                     self.exiting_trades_key, self.monitored_symbols_key,
# #                     self.token_expired_key,
# #                     f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
# #                     f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
# #                 ]
# #                 redis_client.delete(*keys_to_delete)
# #                 logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
# #             except redis.exceptions.ConnectionError as e:
# #                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
# #     def check_and_increment_trade_count(self, trade_type):
# #         key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# #         max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day

# #         lua_script = """
# #         local key = KEYS[1]
# #         local max_trades = tonumber(ARGV[1])
# #         local count = redis.call('GET', key)
# #         count = count and tonumber(count) or 0
# #         if count < max_trades then
# #             redis.call('INCR', key)
# #             redis.call('EXPIRE', key, 86400)
# #             return 1
# #         end
# #         return 0
# #         """
# #         try:
# #             return bool(redis_client.eval(lua_script, 1, key, max_trades))
# #         except redis.exceptions.ConnectionError as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
# #             return False

# #     # --- NEW: dynamic top_n_sectors based on time window ---
# #     def get_dynamic_top_n_sectors(self, now_time):
# #         """
# #         Returns effective top_n_sectors based on strict minute windows:
# #          - 09:15:00 <= t < 09:16:00 -> 1
# #          - 09:16:00 <= t < 09:17:00 -> 2
# #          - 09:17:00 <= t < 09:18:00 -> 3
# #         Falls back to account.top_n_sectors if outside windows.
# #         """
# #         try:
# #             if dt_time(9, 15) <= now_time < dt_time(9, 16):
# #                 return 1
# #             if dt_time(9, 16) <= now_time < dt_time(9, 17):
# #                 return 2
# #             if dt_time(9, 17) <= now_time < dt_time(9, 18):
# #                 return 3
# #         except Exception:
# #             pass
# #         return max(1, int(getattr(self.account, 'top_n_sectors', 1)))

# #     # --- NEW: atomic per-index trade count check and increment ---
# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
# #     def check_and_increment_index_trade_count(self, index_symbol):
# #         """
# #         Atomically checks and increments daily trade count for the given index (per-account).
# #         Returns True if allowed, False if limit reached.
# #         Uses account.index_trade_limit if available, else defaults to 2.
# #         """
# #         if not index_symbol:
# #             return True  # no index -> allow

# #         today = datetime.now(IST).date().isoformat()
# #         key = f"index_trade_count:{self.account.id}:{today}:{index_symbol}"
# #         # max_trades = getattr(self.account, 'index_trade_limit', None)
# #         # if max_trades is None:
# #         #     max_trades = 2  # default
# #         max_trades = 2  # default
# #         lua_script = """
# #         local key = KEYS[1]
# #         local max_trades = tonumber(ARGV[1])
# #         local count = redis.call('GET', key)
# #         count = count and tonumber(count) or 0
# #         if count < max_trades then
# #             redis.call('INCR', key)
# #             redis.call('EXPIRE', key, 86400)
# #             return 1
# #         end
# #         return 0
# #         """
# #         try:
# #             return bool(redis_client.eval(lua_script, 1, key, max_trades))
# #         except redis.exceptions.ConnectionError as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_index_trade_count: {e}")
# #             return False

# #     # --- NEW: decrement index trade count (used on failed placement rollback) ---
# #     def _decrement_index_trade_count(self, index_symbol):
# #         if not index_symbol:
# #             return
# #         today = datetime.now(IST).date().isoformat()
# #         key = f"index_trade_count:{self.account.id}:{today}:{index_symbol}"
# #         try:
# #             val = redis_client.get(key)
# #             if val and int(val) > 0:
# #                 redis_client.decr(key)
# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Failed to decrement index trade count for {index_symbol}: {e}")
# #     def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
# #         """
# #         Checks for breakout conditions by directly reading from global Redis movers list
# #         and applying all filters, including the new Volume Price Accumulation filter.
# #         """
# #         try:
# #             if 'TOTAL' in limit_flags:
# #                 return

# #             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# #             if not live_ohlc_data:
# #                 return

# #             now_dt = datetime.now(IST)
# #             now_time = now_dt.time()

# #             # --- Trade Entry End Time Check ---
# #             if self.account.trade_entry_end_time and now_time > self.account.trade_entry_end_time:
# #                 logger.info(
# #                     f"ALGO ({self.account.user.username}): Entry cutoff time "
# #                     f"({self.account.trade_entry_end_time}) reached. Skipping new entries."
# #                 )
# #                 return
# #             # -----------------------------------

# #             currently_monitored = self._get_redis_set(self.monitored_symbols_key)
# #             LONG_PCT_THRESHOLD = 0.002    # 0.2%
# #             SHORT_PCT_THRESHOLD = -0.002  # -0.2%

# #             def get_candidates(movers_key, threshold, top_n, sector_key, is_long):
# #                 raw_movers = self._get_redis_json(movers_key, [])
# #                 logger.info(
# #                     f"ALGO ({self.account.user.username}): Fetched {len(raw_movers)} raw movers "
# #                     f"from {movers_key}. Threshold: {threshold}, Top N: {top_n}"
# #                 )

# #                 # Apply change threshold filter
# #                 if is_long:
# #                     candidates = [g for g in raw_movers if g.get('change', 0) <= threshold][:top_n]
# #                 else:
# #                     candidates = [l for l in raw_movers if l.get('change', 0) >= threshold][:top_n]

# #                 logger.info(
# #                     f"ALGO ({self.account.user.username}): After change threshold filter, "
# #                     f"{len(candidates)} candidates from {movers_key}"
# #                 )

# #                 # Sharia Filter
# #                 if self.account.use_sharia_compliant_stocks:
# #                     original_count = len(candidates)
# #                     candidates = [c for c in candidates if c['symbol'] in self.sharia_stocks]
# #                     logger.info(
# #                         f"ALGO ({self.account.user.username}): After Sharia filter, "
# #                         f"{len(candidates)}/{original_count} candidates remain"
# #                     )

# #                 # Sector Filter (time-aware)
# #                 apply_sector_filter = self.account.use_sector_filter or self.account.intra_sector_filter_enabled
# #                 if apply_sector_filter:
# #                     sectors = self._get_redis_json(sector_key, [])
# #                     effective_top_n = self.get_dynamic_top_n_sectors(now_time)
# #                     configured_top_n = max(1, int(getattr(self.account, 'top_n_sectors', effective_top_n)))
# #                     effective_top_n = min(effective_top_n, configured_top_n)
# #                     allowed_sector_names = {s['symbol'] for s in sectors[:effective_top_n]}
# #                     original_count = len(candidates)
# #                     candidates = [c for c in candidates if c.get('sector') in allowed_sector_names]
# #                     logger.info(
# #                         f"ALGO ({self.account.user.username}): After sector filter "
# #                         f"(effective_top_n={effective_top_n}), {len(candidates)}/{original_count} "
# #                         f"candidates remain (allowed: {allowed_sector_names})"
# #                     )
# #                 else:
# #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping sector filter because it is disabled.")

# #                 return candidates

# #             # --- LONGS ---
# #             if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
# #                 logger.info(f"ALGO ({self.account.user.username}): Checking for LONG breakouts. Entry time: {now_time}")
# #                 buy_candidates = get_candidates(
# #                     'top_gainers', self.account.gainer_change_threshold, self.account.top_n_candidates, 'top_sectors', True
# #                 )

# #                 # NEW: Max Breakout selection (Only the single best candidate if enabled)
# #                 if self.account.max_breakout_enabled and self.account.intra_sector_filter_enabled:
# #                     buy_candidates = buy_candidates[:1]
# #                     logger.info(f"ALGO ({self.account.user.username}): Max Breakout enabled, limiting BUY candidates to 1.")

# #                 logger.info(f"ALGO ({self.account.user.username}): Evaluating {len(buy_candidates)} BUY candidates")

# #                 for stock_data in buy_candidates:
# #                     symbol = stock_data.get('symbol')
# #                     if symbol in today_traded_symbols or symbol in currently_monitored:
# #                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (already traded or monitored)")
# #                         continue

# #                     stock_data_live = live_ohlc_data.get(symbol)
# #                     if not stock_data_live:
# #                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (no live OHLC data)")
# #                         continue

# #                     ltp = stock_data_live.get('ltp', 0)
# #                     open_price = stock_data_live.get('open', 0)
# #                     low_price = stock_data_live.get('low', 0)
# #                     volume = stock_data_live.get('volume', 0)

# #                     # 1. Volume Check
# #                     meets_volume_condition = volume >= self.account.algotrading_volume

# #                     # 2. Conditional O=L Check (Tolerance band)
# #                     is_ol_required = self.account.pct_change_long_tolerance_band_enabled
# #                     is_ol_met = (open_price == low_price)
# #                     is_open_low_check_passed = is_ol_met if is_ol_required else True

# #                     # Current Day High & Previous Day High
# #                     is_cdh_break = ltp >= stock_data_live.get('high', float('inf'))
# #                     p_day_high = stock_data_live.get('p_day_high', 0.0)
# #                     is_pdh_break = ltp > p_day_high

# #                     # --- Price Breakout Logic (CDH OR PDH) ---
# #                     if self.account.pdh_break_entry_enabled:
# #                         is_breakout_price_met = is_cdh_break or is_pdh_break
# #                         breakout_type = "CDH/PDH OR Break"
# #                     else:
# #                         is_breakout_price_met = is_cdh_break
# #                         breakout_type = "Standard CDH Break"

# #                     # Final breakout definition
# #                     is_breakout = is_open_low_check_passed and is_breakout_price_met

# #                     pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
# #                     meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)

# #                     # --- NEW: Dynamic Volume Price Accumulation Check (Point 4) ---
# #                     meets_dynamic_money_power = True
# #                     if self.account.volume_price_accumulation_enabled:
# #                         # MARKET_OPEN_TIME should be a datetime.time or similar constant in your module.
# #                         market_open_dt = now_dt.replace(
# #                             hour=MARKET_OPEN_TIME.hour, minute=MARKET_OPEN_TIME.minute, second=0, microsecond=0
# #                         )

# #                         # Calculate elapsed minutes (floor)
# #                         time_diff = now_dt - market_open_dt
# #                         elapsed_minutes = max(1, int(time_diff.total_seconds() // 60))

# #                         current_money_power = volume * ltp
# #                         required_money_power = elapsed_minutes * self.account.volume_price_accumulation_multiplier

# #                         meets_dynamic_money_power = current_money_power >= required_money_power
# #                         logger.debug(
# #                             f"ALGO ({self.account.user.username}): Dynamic Money Power Check for {symbol} (Long): "
# #                             f"Elapsed={elapsed_minutes}m. Current={current_money_power:.0f}, Required={required_money_power:.0f}. "
# #                             f"Met={meets_dynamic_money_power}"
# #                         )
# #                     # -------------------------------------------------------------

# #                     # Volatility (use volatility field from live_ohlc_data)
# #                     volatility_mapping = getattr(settings, 'VOLATILITY_STOCK_MAPPING', {})
# #                     stock_volatility = stock_data_live.get('volatility', 0.0)
# #                     volatility_threshold = getattr(self.account, 'volatility_threshold', 0)
# #                     meets_volatility_condition = True
# #                     if now_time <= dt_time(15, 20):
# #                         meets_volatility_condition = stock_volatility > volatility_threshold

# #                     meets_price_range_condition = self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range

# #                     if not meets_price_range_condition:
# #                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (LTP {ltp:.2f} not in price range)")
# #                         continue

# #                     if (is_breakout and meets_volume_condition and meets_pct_condition and
# #                             meets_volatility_condition and meets_price_range_condition and
# #                             meets_dynamic_money_power):

# #                         logger.info(f"ALGO ({self.account.user.username}): BUY for {symbol} triggered.")
# #                         limits = circuit_limits.get(symbol)
# #                         if limits and ltp >= limits.get('upper', float('inf')):
# #                             logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
# #                             continue

# #                         index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
# #                         ignore_index_criteria = now_time > dt_time(15, 20)
# #                         meets_index_conditions = True

# #                         # 3. Conditional Index Direction Check (Long)
# #                         if self.account.use_index_exit and index_symbol and not ignore_index_criteria:
# #                             index_data = live_ohlc_data.get(index_symbol)
# #                             if index_data:
# #                                 index_daily_change = index_data.get('change', 0)
# #                                 index_open = index_data.get('open', 0)
# #                                 index_ltp = index_data.get('ltp', 0)
# #                                 index_intraday_pct = ((index_ltp - index_open) / index_open * 100) if index_open > 0 else 0
# #                                 if index_daily_change <= 0 or index_intraday_pct <= 0.15:
# #                                     meets_index_conditions = False
# #                                     logger.debug(
# #                                         f"ALGO ({self.account.user.username}): Skipping {symbol} due to index conditions not met "
# #                                         f"(daily_change={index_daily_change}, intraday_pct={index_intraday_pct})."
# #                                     )
# #                             else:
# #                                 logger.debug(f"ALGO ({self.account.user.username}): No index data for {index_symbol}. Proceeding without index check.")

# #                         if not meets_index_conditions:
# #                             continue

# #                         # Enforce per-index trade limit
# #                         if index_symbol:
# #                             allowed_index = self.check_and_increment_index_trade_count(index_symbol)
# #                             if not allowed_index:
# #                                 logger.warning(
# #                                     f"ALGO ({self.account.user.username}): Index trade limit reached for {index_symbol}. Blocking BUY for {symbol}."
# #                                 )
# #                                 redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
# #                                 continue

# #                         if redis_client.sadd(self.monitored_symbols_key, symbol):
# #                             if self.check_and_increment_trade_count('BUY'):
# #                                 try:
# #                                     self.place_algo_trade(symbol, ltp, 'BUY')
# #                                 except Exception:
# #                                     logger.exception(f"ALGO ({self.account.user.username}): Exception after passing checks for BUY {symbol}")
# #                             else:
# #                                 logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
# #                                 redis_client.sadd(self.limit_reached_key, 'BUY')
# #                                 self._check_total_limit()
# #                                 redis_client.srem(self.monitored_symbols_key, symbol)
# #                                 if index_symbol:
# #                                     self._decrement_index_trade_count(index_symbol)
# #                         else:
# #                             logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
# #                     else:
# #                         # Log why checks failed
# #                         if not is_breakout_price_met:
# #                             logger.debug(
# #                                 f"ALGO ({self.account.user.username}): {symbol} did not meet BUY price conditions ({breakout_type}): "
# #                                 f"CDH={is_cdh_break}, PDH={is_pdh_break}"
# #                             )
# #                         if not meets_dynamic_money_power:
# #                             logger.debug(f"ALGO ({self.account.user.username}): {symbol} failed dynamic money power check (Long).")

# #             # --- SHORTS ---
# #             if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
# #                 logger.info(f"ALGO ({self.account.user.username}): Checking for SHORT breakouts. Entry time: {now_time}")
# #                 sell_candidates = get_candidates(
# #                     'top_losers', self.account.loser_change_threshold, self.account.top_n_candidates, 'bottom_sectors', False
# #                 )

# #                 # NEW: Max Breakout/Fall selection
# #                 if self.account.max_breakout_enabled and self.account.intra_sector_filter_enabled:
# #                     sell_candidates = sell_candidates[:1]
# #                     logger.info(f"ALGO ({self.account.user.username}): Max Fall enabled, limiting SELL candidates to 1.")

# #                 logger.info(f"ALGO ({self.account.user.username}): Evaluating {len(sell_candidates)} SELL candidates")

# #                 for stock_data in sell_candidates:
# #                     symbol = stock_data.get('symbol')
# #                     if symbol in today_traded_symbols or symbol in currently_monitored:
# #                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (already traded or monitored)")
# #                         continue

# #                     stock_data_live = live_ohlc_data.get(symbol)
# #                     if not stock_data_live:
# #                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (no live OHLC data)")
# #                         continue

# #                     ltp = stock_data_live.get('ltp', 0)
# #                     open_price = stock_data_live.get('open', 0)
# #                     high_price = stock_data_live.get('high', 0)
# #                     volume = stock_data_live.get('volume', 0)

# #                     # 1. Volume Check
# #                     meets_volume_condition = volume >= self.account.algotrading_volume

# #                     # 2. Conditional O=H Check
# #                     is_oh_required = self.account.pct_change_short_tolerance_band_enabled
# #                     is_oh_met = (open_price == high_price)
# #                     is_open_high_check_passed = is_oh_met if is_oh_required else True

# #                     # Current Day Low & Previous Day Low
# #                     is_cdl_break = ltp <= stock_data_live.get('low', -float('inf'))
# #                     p_day_low = stock_data_live.get('p_day_low', float('inf'))
# #                     is_pdl_break = ltp < p_day_low

# #                     # --- Price Breakdown Logic (CDL OR PDL) ---
# #                     if self.account.pdl_break_entry_enabled:
# #                         is_breakdown_price_met = is_cdl_break or is_pdl_break
# #                         breakdown_type = "CDL/PDL OR Break"
# #                     else:
# #                         is_breakdown_price_met = is_cdl_break
# #                         breakdown_type = "Standard CDL Break"

# #                     # Final breakdown definition
# #                     is_breakdown = is_open_high_check_passed and is_breakdown_price_met

# #                     pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
# #                     meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)

# #                     # --- NEW: Dynamic Volume Price Accumulation Check (Point 4) ---
# #                     meets_dynamic_money_power = True
# #                     if self.account.volume_price_accumulation_enabled:
# #                         market_open_dt = now_dt.replace(
# #                             hour=MARKET_OPEN_TIME.hour, minute=MARKET_OPEN_TIME.minute, second=0, microsecond=0
# #                         )
# #                         time_diff = now_dt - market_open_dt
# #                         elapsed_minutes = max(1, int(time_diff.total_seconds() // 60))

# #                         current_money_power = volume * ltp
# #                         required_money_power = elapsed_minutes * self.account.volume_price_accumulation_multiplier

# #                         meets_dynamic_money_power = current_money_power >= required_money_power
# #                         logger.debug(
# #                             f"ALGO ({self.account.user.username}): Dynamic Money Power Check for {symbol} (Short): "
# #                             f"Elapsed={elapsed_minutes}m. Current={current_money_power:.0f}, Required={required_money_power:.0f}. "
# #                             f"Met={meets_dynamic_money_power}"
# #                         )
# #                     # -------------------------------------------------------------

# #                     simulation_fno_stocks = getattr(settings, 'SIMULATION_FNO_PROB_STOCKS', set())
# #                     meets_fno_condition = True
# #                     if now_time <= dt_time(9, 17):
# #                         meets_fno_condition = symbol in simulation_fno_stocks

# #                     volatility_threshold = getattr(self.account, 'volatility_threshold', 0)
# #                     stock_volatility = stock_data_live.get('volatility', 0.0)
# #                     meets_volatility_condition = True
# #                     if now_time <= dt_time(15, 20):
# #                         meets_volatility_condition = stock_volatility > volatility_threshold

# #                     meets_price_range_condition = self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range

# #                     if not meets_price_range_condition:
# #                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (LTP {ltp:.2f} not in price range)")
# #                         continue

# #                     if (is_breakdown and meets_volume_condition and meets_pct_condition and
# #                             meets_volatility_condition and meets_price_range_condition and
# #                             meets_fno_condition and meets_dynamic_money_power):

# #                         logger.info(f"ALGO ({self.account.user.username}): SELL for {symbol} triggered.")
# #                         limits = circuit_limits.get(symbol)
# #                         if limits and ltp <= limits.get('lower', -float('inf')):
# #                             logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
# #                             continue

# #                         index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
# #                         ignore_index_criteria = now_time > dt_time(15, 20)
# #                         meets_index_conditions = True

# #                         # 3. Conditional Index Direction Check (Short)
# #                         if self.account.use_index_exit and index_symbol and not ignore_index_criteria:
# #                             index_data = live_ohlc_data.get(index_symbol)
# #                             if index_data:
# #                                 index_daily_change = index_data.get('change', 0)
# #                                 index_open = index_data.get('open', 0)
# #                                 index_ltp = index_data.get('ltp', 0)
# #                                 index_intraday_pct = ((index_ltp - index_open) / index_open * 100) if index_open > 0 else 0
# #                                 if index_daily_change >= 0 or index_intraday_pct >= -0.15:
# #                                     meets_index_conditions = False
# #                                     logger.debug(
# #                                         f"ALGO ({self.account.user.username}): Skipping {symbol} due to index conditions not met "
# #                                         f"(daily_change={index_daily_change}, intraday_pct={index_intraday_pct})."
# #                                     )
# #                             else:
# #                                 logger.debug(f"ALGO ({self.account.user.username}): No index data for {index_symbol}. Proceeding without index check.")

# #                         if not meets_index_conditions:
# #                             continue

# #                         # Enforce per-index trade limit
# #                         if index_symbol:
# #                             allowed_index = self.check_and_increment_index_trade_count(index_symbol)
# #                             if not allowed_index:
# #                                 logger.warning(
# #                                     f"ALGO ({self.account.user.username}): Index trade limit reached for {index_symbol}. Blocking SELL for {symbol}."
# #                                 )
# #                                 redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
# #                                 continue

# #                         if redis_client.sadd(self.monitored_symbols_key, symbol):
# #                             if self.check_and_increment_trade_count('SELL'):
# #                                 try:
# #                                     self.place_algo_trade(symbol, ltp, 'SELL')
# #                                 except Exception:
# #                                     logger.exception(f"ALGO ({self.account.user.username}): Exception after passing checks for SELL {symbol}")
# #                             else:
# #                                 logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached.")
# #                                 redis_client.sadd(self.limit_reached_key, 'SELL')
# #                                 self._check_total_limit()
# #                                 redis_client.srem(self.monitored_symbols_key, symbol)
# #                                 if index_symbol:
# #                                     self._decrement_index_trade_count(index_symbol)
# #                         else:
# #                             logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
# #                     else:
# #                         # Log why checks failed
# #                         if not is_breakdown_price_met:
# #                             logger.debug(
# #                                 f"ALGO ({self.account.user.username}): {symbol} did not meet SELL price conditions ({breakdown_type}): "
# #                                 f"CDL={is_cdl_break}, PDL={is_pdl_break}"
# #                             )
# #                         if not meets_dynamic_money_power:
# #                             logger.debug(f"ALGO ({self.account.user.username}): {symbol} failed dynamic money power check (Short).")

# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)

    

# #     def _check_total_limit(self):
# #         today_str = datetime.now(IST).date().isoformat()
# #         buy_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:BUY") or 0)
# #         sell_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:SELL") or 0)
# #         if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
# #             redis_client.sadd(self.limit_reached_key, 'TOTAL')
# #             logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit reached.")

# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# #     def place_order_with_retry(self, **kwargs):
# #         return self.kite.place_order(**kwargs)

# #     def place_algo_trade(self, symbol, ltp, transaction_type):
# #         trade = None
# #         try:
# #             quantity = math.floor(self.account.algotrading_capital / ltp)
# #             if quantity == 0:
# #                 self._handle_failed_placement(None, transaction_type, reason="Insufficient capital")
# #                 return

# #             index_symbol, index_at_entry = None, None
# #             if self.account.use_index_exit:
# #                 index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
# #                 if index_symbol:
# #                     try:
# #                         full_index_symbol = f"NSE:{index_symbol}"
# #                         quote = self.kite.ltp(full_index_symbol)
# #                         index_at_entry = quote[full_index_symbol]['last_price']
# #                     except Exception as e:
# #                         logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Error: {e}")
# #                         index_symbol, index_at_entry = None, None

# #             with transaction.atomic():
# #                 trade = AlgoTrade.objects.create(
# #                     account=self.account,
# #                     symbol=symbol,
# #                     transaction_type=transaction_type,
# #                     entry_price=ltp,
# #                     quantity=quantity,
# #                     status='PENDING_ENTRY',
# #                     index_symbol=index_symbol,
# #                     index_at_entry=index_at_entry
# #                 )
# #                 account_to_update = Account.objects.select_for_update().get(id=self.account.id)
# #                 if transaction_type == 'BUY':
# #                     account_to_update.buy_trades_today += 1
# #                 else:
# #                     account_to_update.sell_trades_today += 1
# #                 account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
# #                 self.account = account_to_update

# #             order_id = self.place_order_with_retry(
# #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
# #                 tradingsymbol=symbol, transaction_type=transaction_type,
# #                 quantity=quantity, product=self.kite.PRODUCT_MIS,
# #                 order_type=self.kite.ORDER_TYPE_MARKET,
# #             )

# #             trade.entry_order_id = order_id
# #             trade.save(update_fields=['entry_order_id'])

# #             redis_client.sadd(self.traded_symbols_key, symbol)
# #             logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

# #         except TokenException as e:
# #             logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
# #             self.is_running = False
# #             self._handle_failed_placement(trade, transaction_type, reason="TokenException")
# #         except (GeneralException, OrderException) as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
# #             self._handle_failed_placement(trade, transaction_type, reason="BrokerException")
# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
# #             self._handle_failed_placement(trade, transaction_type, reason="UnhandledException")

# #     def _handle_failed_placement(self, trade, transaction_type, reason=""):
# #         """Robustly rolls back state, prioritizing DB, after a failed trade placement."""
# #         logger.warning(f"ALGO ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")

# #         try:
# #             with transaction.atomic():
# #                 if trade and trade.id:
# #                     trade_to_fail = AlgoTrade.objects.get(id=trade.id)
# #                     trade_to_fail.status = 'FAILED'
# #                     trade_to_fail.save()

# #                 account_to_update = Account.objects.select_for_update().get(id=self.account.id)
# #                 if transaction_type == 'BUY':
# #                     account_to_update.buy_trades_today = max(0, account_to_update.buy_trades_today - 1)
# #                 else:
# #                     account_to_update.sell_trades_today = max(0, account_to_update.sell_trades_today - 1)
# #                 account_to_update.save()
# #                 self.account = account_to_update

# #             today_str = datetime.now(IST).date().isoformat()
# #             try:
# #                 redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")
# #             except Exception:
# #                 logger.debug(f"ALGO ({self.account.user.username}): Could not decrement global trade_count key during rollback.")

# #             try:
# #                 idx = None
# #                 if trade and getattr(trade, 'index_symbol', None):
# #                     idx = trade.index_symbol
# #                 if not idx and trade and trade.id:
# #                     t = AlgoTrade.objects.filter(id=trade.id).first()
# #                     idx = t.index_symbol if t else None
# #                 if idx:
# #                     self._decrement_index_trade_count(idx)
# #             except Exception as e:
# #                 logger.debug(f"ALGO ({self.account.user.username}): Error decrementing index trade count on rollback: {e}")

# #             if trade and getattr(trade, 'symbol', None):
# #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)

# #         except Exception as e:
# #             logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# #     @transaction.atomic
# #     def reconcile_trades(self):
# #         pending_trades = AlgoTrade.objects.select_for_update().filter(
# #             account=self.account,
# #             status__in=['PENDING_ENTRY', 'PENDING_EXIT']
# #         )

# #         if not pending_trades.exists():
# #             return

# #         logger.info(f"ALGO ({self.account.user.username}): Starting reconciliation sweep for {pending_trades.count()} pending trades.")

# #         for trade in pending_trades:
# #             order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id

# #             if not order_id:
# #                 logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} status={trade.status} but no order_id found. Setting to FAILED.")
# #                 trade.status = 'FAILED'
# #                 trade.save()
# #                 continue

# #             try:
# #                 time.sleep(RECONCILE_SLEEP_PER_CALL)

# #                 order_history = self.kite.order_history(order_id)
# #                 last_order = order_history[-1] if order_history else {}

# #                 if trade.status == 'PENDING_ENTRY':
# #                     if last_order.get('status') == 'COMPLETE':
# #                         filled_quantity = last_order.get('filled_quantity', 0)
# #                         if filled_quantity > 0:
# #                             trade.status = 'OPEN'
# #                             trade.entry_price = last_order['average_price']
# #                             trade.quantity = min(trade.quantity, filled_quantity)
# #                             trade.high_water_mark = trade.entry_price
# #                             trade.low_water_mark = trade.entry_price
# #                             if trade.index_at_entry:
# #                                 trade.index_high_water_mark = trade.index_at_entry
# #                                 trade.index_low_water_mark = trade.index_at_entry
# #                             trade.save()
# #                             self.open_trades[trade.id] = trade
# #                             redis_client.srem(self.monitored_symbols_key, trade.symbol)
# #                             logger.info(f"ALGO ({self.account.user.username}): ENTRY reconciled to OPEN for {trade.symbol}.")
# #                         else:
# #                             self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but filled quantity is zero.")
# #                     elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
# #                         self._handle_failed_placement(trade, trade.transaction_type, reason=f"Order {last_order.get('status')} on entry.")

# #                 elif trade.status == 'PENDING_EXIT':
# #                     if last_order.get('status') == 'COMPLETE':
# #                         filled_quantity = last_order.get('filled_quantity', 0)
# #                         if filled_quantity > 0:
# #                             trade.status = 'CLOSED'
# #                             trade.exit_price = last_order['average_price']
# #                             trade.exit_time = timezone.now()
# #                             pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# #                             trade.pnl = pnl
# #                             trade.save()

# #                             redis_client.incrbyfloat(self.daily_pnl_key, pnl)

# #                             self.open_trades.pop(trade.id, None)
# #                             pipe = redis_client.pipeline()
# #                             pipe.srem(self.exiting_trades_key, trade.id)
# #                             pipe.delete(f"exit_lock_{trade.id}")
# #                             pipe.execute()
# #                             logger.info(f"ALGO ({self.account.user.username}): EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
# #                         else:
# #                             trade.status = 'OPEN'
# #                             trade.exit_order_id = None
# #                             trade.save()
# #                             redis_client.srem(self.exiting_trades_key, trade.id)
# #                             redis_client.delete(f"exit_lock_{trade.id}")
# #                             logger.warning(f"ALGO ({self.account.user.username}): EXIT order completed with 0 fill. Reverted {trade.symbol} to OPEN.")
# #                     elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
# #                         trade.status = 'OPEN'
# #                         trade.exit_order_id = None
# #                         trade.save()
# #                         redis_client.srem(self.exiting_trades_key, trade.id)
# #                         redis_client.delete(f"exit_lock_{trade.id}")
# #                         logger.warning(f"ALGO ({self.account.user.username}): EXIT order {last_order.get('status')}. Reverted {trade.symbol} to OPEN.")

# #             except TokenException as e:
# #                 logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED during reconcile. Stopping thread. {e}")
# #                 self.is_running = False
# #                 break
# #             except Exception as e:
# #                 logger.error(f"ALGO ({self.account.user.username}): Reconcile error for trade {trade.id}: {e}", exc_info=True)

# #     def monitor_trades(self):
# #         try:
# #             open_trades_list = list(self.open_trades.values())
# #             if not open_trades_list:
# #                 return

# #             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# #             if not live_ohlc_data:
# #                 logger.warning(f"ALGO ({self.account.user.username}): Could not fetch live_ohlc_data from Redis for monitoring.")
# #                 return

# #             unrealized_pnl = 0
# #             exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

# #             for trade in open_trades_list:
# #                 stock_data = live_ohlc_data.get(trade.symbol)
# #                 ltp = stock_data.get('ltp') if stock_data else trade.entry_price

# #                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
# #                 unrealized_pnl += pnl

# #                 if str(trade.id) in exiting_trade_ids:
# #                     continue

# #                 if stock_data:
# #                     self.monitor_stock_exit(trade, stock_data)

# #                 if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
# #                     index_data = live_ohlc_data.get(trade.index_symbol)
# #                     if index_data and index_data.get('ltp'):
# #                         self.monitor_index_exit(trade, index_data['ltp'])

# #             self._check_pnl_exit_conditions(unrealized_pnl)

# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

# #     def _check_pnl_exit_conditions(self, unrealized_pnl):
# #         if not self.account.pnl_exit_enabled:
# #             return

# #         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)

# #         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
# #         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
# #         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

# #         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
# #         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)

# #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# #             reason = f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})"
# #             logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")

# #             redis_client.sadd(self.limit_reached_key, 'TOTAL')

# #             for trade in list(self.open_trades.values()):
# #                 self.exit_trade(trade, "Daily P&L Limit")

# #     # def monitor_stock_exit(self, trade, stock_data):
# #     #     try:
# #     #         stock_ltp = stock_data.get('ltp')
# #     #         day_high = stock_data.get('high')
# #     #         day_low = stock_data.get('low')

# #     #         if trade.transaction_type == 'BUY':
# #     #             trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
# #     #             target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
# #     #             stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
# #     #             trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_long_percentage / 100)

# #     #             if stock_ltp <= day_low:
# #     #                 self.exit_trade(trade, "Day Low Break (Stock)")
# #     #                 return

# #     #             if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
# #     #             elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
# #     #             elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
# #     #         else:
# #     #             trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
# #     #             target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
# #     #             stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
# #     #             trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_short_percentage / 100)

# #     #             if stock_ltp >= day_high:
# #     #                 self.exit_trade(trade, "Day High Break (Stock)")
# #     #                 return

# #     #             if stock_ltp <= target: self.exit_trade(trade, "Stock Target Hit")
# #     #             elif stock_ltp >= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
# #     #             elif stock_ltp >= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
# #     #     except Exception as e:
# #     #         logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)
# #     def monitor_stock_exit(self, trade, stock_data):
# #         try:
# #             stock_ltp = stock_data.get('ltp')
            
# #             # --- COST SL LOGIC ---
# #             # Check if Cost SL is enabled in Account
# #             cost_sl_enabled = getattr(self.account, 'cost_sl_enabled', False)
# #             cost_sl_trigger_pct = getattr(self.account, 'cost_sl_trigger_percentage', 0.5)
            
# #             # 1. Arming Logic: Check if price moved enough to Activate Cost SL
# #             if cost_sl_enabled and not getattr(trade, 'cost_sl_armed', False):
# #                 if trade.transaction_type == 'BUY':
# #                     trigger_price = trade.entry_price * (1 + cost_sl_trigger_pct / 100)
# #                     if stock_ltp >= trigger_price:
# #                         trade.cost_sl_armed = True
# #                         trade.save(update_fields=['cost_sl_armed'])
# #                         logger.info(f"ALGO ({self.account.user.username}): Cost SL ARMED for {trade.symbol} (LTP {stock_ltp} >= Trigger {trigger_price:.2f})")
# #                 else: # SELL
# #                     trigger_price = trade.entry_price * (1 - cost_sl_trigger_pct / 100)
# #                     if stock_ltp <= trigger_price:
# #                         trade.cost_sl_armed = True
# #                         trade.save(update_fields=['cost_sl_armed'])
# #                         logger.info(f"ALGO ({self.account.user.username}): Cost SL ARMED for {trade.symbol} (LTP {stock_ltp} <= Trigger {trigger_price:.2f})")

# #             # 2. Execution Logic: If Armed, check if price hit Entry (Breakeven)
# #             if cost_sl_enabled and getattr(trade, 'cost_sl_armed', False):
# #                 if trade.transaction_type == 'BUY':
# #                     # If price reverses to (or below) entry price
# #                     if stock_ltp <= trade.entry_price:
# #                         self.exit_trade(trade, "Cost SL Hit (Breakeven)")
# #                         return
# #                 else: # SELL
# #                     # If price reverses to (or above) entry price
# #                     if stock_ltp >= trade.entry_price:
# #                         self.exit_trade(trade, "Cost SL Hit (Breakeven)")
# #                         return
# #             # --- END COST SL LOGIC ---

# #             # Standard Target/SL Logic
# #             if trade.transaction_type == 'BUY':
# #                 trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
# #                 target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
# #                 stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
# #                 trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_long_percentage / 100)
                
# #                 if stock_ltp <= stock_data.get('low'): self.exit_trade(trade, "Day Low Break")
# #                 elif stock_ltp >= target: self.exit_trade(trade, "Target Hit")
# #                 elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stop Loss Hit")
# #                 elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Trailing SL Hit")
# #             else:
# #                 trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
# #                 target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
# #                 stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
# #                 trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_short_percentage / 100)

# #                 if stock_ltp >= stock_data.get('high'): self.exit_trade(trade, "Day High Break")
# #                 elif stock_ltp <= target: self.exit_trade(trade, "Target Hit")
# #                 elif stock_ltp >= stop_loss: self.exit_trade(trade, "Stop Loss Hit")
# #                 elif stock_ltp >= trailing_sl: self.exit_trade(trade, "Trailing SL Hit")
# #         except Exception as e:
# #             logger.error(f"ALGO: Error in monitor_stock_exit: {e}")
# #     def monitor_index_exit(self, trade, index_ltp):
# #         try:
# #             if trade.transaction_type == 'BUY':
# #                 trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
# #                 target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
# #                 stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
# #                 trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_long_percentage / 100)

# #                 if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
# #                 elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
# #                 elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
# #             else:
# #                 trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
# #                 target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
# #                 stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
# #                 trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_short_percentage / 100)

# #                 if index_ltp <= target: self.exit_trade(trade, "Index Target Hit")
# #                 elif index_ltp >= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
# #                 elif index_ltp >= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)
   
# #     def _force_square_off_all(self):
# #             """
# #             Forces market exit orders for all open positions when the user's trading end time is reached.
# #             """
# #             now_ist = datetime.now(IST)
            
# #             # 4. Custom Auto Square-Off Time (using trading_end_time field)
# #             square_off_time = self.account.trading_end_time

# #             # Check if the current time is past the user's defined square-off time
# #             if now_ist.time() < square_off_time: 
# #                 return False
# #             if self._square_off_done_today():
# #                 return False

# #             logger.warning(
# #                 f"ALGO ({self.account.user.username}): User's trading end time ({square_off_time}) reached – "
# #                 "forcing square-off of ALL open positions."
# #             )

# #             today = now_ist.date().isoformat()
# #             redis_client.set(f"square_off_done:{self.account.id}:{today}", "1", ex=86400)

# #             open_trades = [t for t in self.open_trades.values() if t.status == "OPEN"]
# #             if not open_trades:
# #                 logger.info(f"ALGO ({self.account.user.username}): No open trades to square-off.")
# #                 return True

# #             logger.info(f"ALGO ({self.account.user.username}): Square-off: Placing {len(open_trades)} exit orders with 0.1s delay...")

# #             for i, trade in enumerate(open_trades):
# #                 if i > 0:
# #                     time.sleep(0.1)  # Respect 10 calls/sec limit

# #                 try:
# #                     self.exit_trade(trade, reason=f"Forced Square-Off at {square_off_time}")
# #                     logger.info(f"ALGO ({self.account.user.username}): Exit order placed for {trade.symbol} (#{i+1})")
# #                 except Exception as e:
# #                     logger.error(f"ALGO ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}", exc_info=True)

# #             return True
# #     def _square_off_done_today(self):
# #         """Return True if square-off has already been executed today."""
# #         today = datetime.now(IST).date().isoformat()
# #         return redis_client.exists(f"square_off_done:{self.account.id}:{today}")
# #     def exit_trade(self, trade, reason=""):
# #         lock_key = f"exit_lock_{trade.id}"
# #         if redis_client.set(lock_key, 'locked', nx=True, ex=60):
# #             try:
# #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# #                 exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'

# #                 with transaction.atomic():
# #                     trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# #                     if trade_to_update.status != 'OPEN':
# #                         logger.warning(f"ALGO ({self.account.user.username}): Skipping exit for {trade.symbol}. Status is already {trade_to_update.status}")
# #                         redis_client.srem(self.exiting_trades_key, trade.id)
# #                         redis_client.delete(lock_key)
# #                         return

# #                     order_id = self.place_order_with_retry(
# #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
# #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# #                         order_type=self.kite.ORDER_TYPE_MARKET
# #                     )
# #                     trade_to_update.status = 'PENDING_EXIT'
# #                     trade_to_update.exit_order_id = order_id
# #                     trade_to_update.save()
# #                     logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
# #             except AlgoTrade.DoesNotExist:
# #                 logger.error(f"ALGO ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
# #                 self.open_trades.pop(trade.id, None)
# #                 redis_client.delete(lock_key)
# #             except Exception as e:
# #                 logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# #                 redis_client.srem(self.exiting_trades_key, trade.id)
# #                 redis_client.delete(lock_key)

# #     def _batch_update_watermarks(self):
# #         if self.open_trades and time.time() - self.last_watermark_update_time > 3:
# #             trades_to_update = [t for t in self.open_trades.values() if t.status == 'OPEN']
# #             if not trades_to_update:
# #                 return

# #             try:
# #                 AlgoTrade.objects.bulk_update(
# #                     trades_to_update,
# #                     ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
# #                 )
# #                 self.last_watermark_update_time = time.time()
# #                 logger.debug(f"ALGO ({self.account.user.username}): Batch updated watermarks.")
# #             except Exception as e:
# #                 logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}")

# #     def run(self):
# #         if not self.is_running: return
# #         logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")

# #         while self.is_running:
# #             try:
# #                 now_ts = time.time()
# #                 self.daily_reset()

# #                 if now_ts - self.last_settings_refresh_time > 60:
# #                     self.account.refresh_from_db()
# #                     self.last_settings_refresh_time = now_ts

# #                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# #                     self.reconcile_trades()
# #                     self.last_reconcile_time = now_ts

# #                 if is_trading_window_open(self.account):

# #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# #                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
# #                     limit_flags = self._get_redis_set(self.limit_reached_key)

# #                     self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)

# #                 # --------------------------------------------------------------
# #                 #  12:30 PM IST SQUARE-OFF
# #                 # --------------------------------------------------------------
# #                 self._force_square_off_all()

# #                 self.monitor_trades()

# #                 if now_ts - self.last_watermark_update_time > 3:
# #                     self._batch_update_watermarks()
# #                     self.last_watermark_update_time = now_ts

# #                 time.sleep(getattr(settings, 'ALGO_LOOP_INTERVAL', 0.1))
# #             except Account.DoesNotExist:
# #                 logger.error(f"ALGO ({self.account.user.username}): Account no longer exists. Stopping thread.")
# #                 self.is_running = False
# #             except Exception as e:
# #                 logger.critical(f"ALGO ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
# #                 self.is_running = False

# #         logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")


# # class Command(BaseCommand):
# #     help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

# #     def handle(self, *args, **options):
# #         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

# #         # Ensure NFO cache exists (options engine depends on this)
# #         if not redis_client or not redis_client.exists('nfo_instrument_cache'):
# #             self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
# #             try:
# #                 # Assuming cache_instruments_for_day or similar is accessible globally
# #                 from trading.websockets import cache_instruments_for_day
# #                 cache_instruments_for_day()  
# #                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
# #             except Exception as e:
# #                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {e}"))
# #                 self.stdout.write(self.style.ERROR("The Options Trading Engine will not be able to start any clients."))

# #         def signal_handler(sig, frame):
# #             self.stdout.write(self.style.WARNING('Shutdown signal received. Stopping threads gracefully...'))
# #             shutdown_event.set()

# #         signal.signal(signal.SIGINT, signal_handler)
# #         signal.signal(signal.SIGTERM, signal_handler)

# #         max_workers = getattr(settings, 'CLIENT_POOL_MAX_WORKERS', 100)
# #         client_check_interval = getattr(settings, 'CLIENT_CHECK_INTERVAL', 60)

# #         with ThreadPoolExecutor(max_workers=max_workers) as executor:
# #             while not shutdown_event.is_set():
# #                 self.stdout.write("Checking for active algo clients...")
# #                 try:
# #                     #
# #                     # -------------------- CASH clients (Standard Algo) --------------------
# #                     #
# #                     with master_lock:
# #                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# #                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_account_ids = {acc.id for acc in active_accounts}

# #                         # stop removed/disabled cash clients
# #                         for account_id, client_data in list(running_client_threads.items()):
# #                             if account_id not in active_account_ids or not client_data['instance'].is_running:
# #                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
# #                                 client_data['instance'].is_running = False
# #                                 del running_client_threads[account_id]

# #                         clients_to_launch = []
# #                         for account in active_accounts:
# #                             if account.id not in running_client_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
# #                                     client_instance = TradingClient(account)
# #                                     if client_instance.is_running:
# #                                         clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(
# #                                             f"Skipping CASH thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as e:
# #                                     logger.error(f"Failed to initialize CASH client for account {account.id}: {e}", exc_info=True)

# #                         for client_instance in clients_to_launch:
# #                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}
                            
# #                     #
# #                     # -------------------- BREAKOUT CASH clients (Long Buy) --------------------
# #                     #
# #                     with master_breakout_cash_lock:
# #                         potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
# #                         active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_cb_ids = {acc.id for acc in active_cb_accounts}
                        
# #                         # stop removed/disabled clients
# #                         for account_id, client_data in list(running_breakout_cash_threads.items()):
# #                             if account_id not in active_cb_ids or not client_data['instance'].running:
# #                                 self.stdout.write(f"Stopping BREAKOUT CASH thread for deactivated account {account_id}...")
# #                                 client_data['instance'].running = False
# #                                 del running_breakout_cash_threads[account_id]
                                
# #                         cb_clients_to_launch = []
# #                         for account in active_cb_accounts:
# #                             if account.id not in running_breakout_cash_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing BREAKOUT CASH client (Long) for {account.user.username}...")
# #                                     client_instance = CashBreakoutClient(account)
# #                                     if client_instance.running:
# #                                         cb_clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(
# #                                             f"Skipping BREAKOUT CASH thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as e:
# #                                     logger.error(f"Failed to initialize BREAKOUT CASH client for account {account.id}: {e}", exc_info=True)

# #                         for client_instance in cb_clients_to_launch:
# #                             self.stdout.write(f"Submitting BREAKOUT CASH thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_breakout_cash_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

# #                     #
# #                     # -------------------- BREAKDOWN CASH clients (Short Sell) --------------------
# #                     #
# #                     with master_breakdown_cash_lock:
# #                         # Filter accounts using the new Short Sell engine flag
# #                         potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
# #                         active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_cbd_ids = {acc.id for acc in active_cbd_accounts}
                        
# #                         # Stop removed/disabled clients
# #                         for account_id, client_data in list(running_breakdown_cash_threads.items()):
# #                             if account_id not in active_cbd_ids or not client_data['instance'].running:
# #                                 self.stdout.write(f"Stopping BREAKDOWN CASH thread for deactivated account {account_id}...")
# #                                 client_data['instance'].running = False
# #                                 del running_breakdown_cash_threads[account_id]
                                
# #                         cbd_clients_to_launch = []
# #                         for account in active_cbd_accounts:
# #                             if account.id not in running_breakdown_cash_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing BREAKDOWN CASH client (Short) for {account.user.username}...")
# #                                     client_instance = CashBreakdownClient(account)
# #                                     if client_instance.running:
# #                                         cbd_clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(
# #                                             f"Skipping BREAKDOWN CASH thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as e:
# #                                     logger.error(f"Failed to initialize BREAKDOWN CASH client for account {account.id}: {e}", exc_info=True)

# #                         for client_instance in cbd_clients_to_launch:
# #                             self.stdout.write(f"Submitting BREAKDOWN CASH thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_breakdown_cash_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}
                    
# #                     #
# #                     # -------------------- RETEST clients --------------------
# #                     #
# #                     with master_retest_lock:
# #                         potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
# #                         active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_retest_ids = {acc.id for acc in active_retest_accounts}

# #                         # stop removed/disabled retest clients
# #                         for account_id, client_data in list(running_retest_client_threads.items()):
# #                             if account_id not in active_retest_ids or not client_data['instance'].is_running:
# #                                 self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
# #                                 client_data['instance'].is_running = False
# #                                 del running_retest_client_threads[account_id]

# #                         retest_clients_to_launch = []
# #                         for account in active_retest_accounts:
# #                             if account.id not in running_retest_client_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing RETEST client for {account.user.username}...")
# #                                     client_instance = RetestBreakoutClient(account)
# #                                     if client_instance.is_running:
# #                                         retest_clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(
# #                                             f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as e:
# #                                     logger.error(f"Failed to initialize RETEST client for account {account.id}: {e}", exc_info=True)

# #                         for client_instance in retest_clients_to_launch:
# #                             self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_retest_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

# #                     #
# #                     # -------------------- OPTIONS clients --------------------
# #                     #
# #                     with master_option_lock:
# #                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
# #                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_option_ids = {acc.id for acc in active_option_accounts}

# #                         # stop removed/disabled options clients
# #                         for account_id, client_data in list(running_option_client_threads.items()):
# #                             if account_id not in active_option_ids or not client_data['instance'].is_running:
# #                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
# #                                 client_data['instance'].is_running = False
# #                                 del running_option_client_threads[account_id]

# #                         option_clients_to_launch = []
# #                         for account in active_option_accounts:
# #                             if account.id not in running_option_client_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
# #                                     client_instance = OptionsTradingClient(account)
# #                                     if client_instance.is_running:
# #                                         option_clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(
# #                                             f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as e:
# #                                     logger.error(f"Failed to initialize OPTIONS client for account {account.id}: {e}", exc_info=True)

# #                         for client_instance in option_clients_to_launch:
# #                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_option_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

# #                     # Summary
# #                     self.stdout.write(
# #                         f"Currently managing {len(running_client_threads)} cash, "
# #                         f"{len(running_breakout_cash_threads)} breakout cash, "
# #                         f"{len(running_breakdown_cash_threads)} breakdown cash, " # UPDATED
# #                         f"{len(running_retest_client_threads)} retest, "
# #                         f"{len(running_option_client_threads)} option clients."
# #                     )

# #                 except Exception as e:
# #                     logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)

# #                 # Wait until next poll or shutdown
# #                 shutdown_event.wait(timeout=client_check_interval)

# #             # Shutdown flow
# #             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))

# #             # Stop all thread types gracefully
# #             for client_data in running_client_threads.values():
# #                 client_data['instance'].is_running = False
# #             for client_data in running_breakout_cash_threads.values():
# #                 client_data['instance'].running = False
# #             for client_data in running_breakdown_cash_threads.values(): # ADDED shutdown for breakdown
# #                 client_data['instance'].running = False
# #             for client_data in running_retest_client_threads.values():
# #                 client_data['instance'].is_running = False
# #             for client_data in running_option_client_threads.values():
# #                 client_data['instance'].is_running = False

# #             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

# # trading/management/commands/run_algotrader.py
# # trading/management/commands/run_algotrader.py
# """
# Rewritten and heavily commented version of the multi-tenant, multi-strategy
# algotrading engine entrypoint.

# This file contains:
# - A legacy TradingClient that consumes a Redis candle stream and executes
#   a simple breakout strategy using stop-market (SL-M) entry orders.
# - A Django management command that starts and supervises multiple strategy
#   clients (cash breakout, cash breakdown, retest and options clients).

# Notes and important behaviour:
# - Redis is used heavily to coordinate state across processes (sets, hashes, keys).
# - The TradingClient does immediate stream processing and a periodic
#   reconciliation sweep that ensures DB, Redis and broker order state are synced.
# - The risk/target math is kept identical to the original code but is explained
#   in inline comments where appropriate.

# This rewrite focuses on clarity, defensive error handling and comments.
# """

# import json
# import logging
# import threading
# import time
# import redis
# import math
# import pytz
# import signal
# from datetime import datetime, date, time as dt_time, timedelta
# from concurrent.futures import ThreadPoolExecutor
# from typing import Any, Dict, Optional, List

# from django.core.management.base import BaseCommand
# from django.db import transaction
# from django.utils import timezone

# # Tenacity is used for robust retry behaviour around external calls
# from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, retry_if_not_exception_type

# # Kite exceptions - used to avoid retrying on token expiry
# from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# # Import models and helpers from the project
# from trading.models import Account, AlgoTrade
# from trading.utils import get_redis_connection, get_kite
# from django.conf import settings

# # Strategy clients (other modules) - created/managed by the Command below
# from trading.option_trading_engine import OptionsTradingClient
# from trading.retest_breakout_engine import RetestBreakoutClient
# from trading.cash_breakout_engine import CashBreakoutClient
# from trading.cash_breakdown_engine import CashBreakdownClient

# # --- Logger Setup ---
# logger = logging.getLogger(__name__)
# IST = pytz.timezone("Asia/Kolkata")

# # --- Redis client (singleton for this process) ---
# redis_client = get_redis_connection()

# # --- Global runtime state ---
# # Maps and locks used by the management command to track running client threads
# running_client_threads: Dict[int, Dict[str, Any]] = {}
# master_lock = threading.Lock()

# running_option_client_threads: Dict[int, Dict[str, Any]] = {}
# master_option_lock = threading.Lock()

# running_retest_client_threads: Dict[int, Dict[str, Any]] = {}
# master_retest_lock = threading.Lock()

# running_breakout_cash_threads: Dict[int, Dict[str, Any]] = {}
# master_breakout_cash_lock = threading.Lock()

# running_breakdown_cash_threads: Dict[int, Dict[str, Any]] = {}
# master_breakdown_cash_lock = threading.Lock()

# # Graceful shutdown coordination event used by the main loop
# shutdown_event = threading.Event()

# # Market open reference used for early-session filters
# MARKET_OPEN_TIME = dt_time(9, 15)

# # --- Strategy constants ---
# MIN_BREAKOUT_MONEY_FLOW = 2_000_000  # minimum price * volume to consider a breakout valid
# RISK_REWARD_RATIO = 2.5              # target is entry + (R * risk)
# TSL_TRIGGER_RATIO = 1.25             # when to move SL to break-even
# SL_BUFFER_PCT = 0.0005               # tiny buffer to avoid micro-rejections
# CANDLE_STREAM_KEY = "candle_1m"    # Redis stream name for 1-minute candles

# # Reconciliation frequency (how often we call reconcile_trades())
# RECONCILIATION_INTERVAL_SECONDS = 3


# # -------------------------- Helper functions -------------------------------

# def is_trading_window_open(account: Account) -> bool:
#     """Return True if the current IST time is within the user's trading window.

#     The account contains trading_start_time/trading_end_time as native time
#     objects. We also block weekends.
#     """
#     now = datetime.now(IST)
#     if not getattr(account, "trading_start_time", None) or not getattr(account, "trading_end_time", None):
#         return False
#     return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5

# @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException,)))
# def _get_batch_order_statuses(kite, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
#     """Fetches order statuses in a batch using kite.orders()."""
#     if not all_pending_order_ids: return {}
#     try:
#         all_orders = kite.orders() 
#         status_map = {}
#         for order in all_orders:
#             if order and order.get('order_id'):
#                 status_map[str(order['order_id'])] = order
#         return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
#     except TokenException: raise
#     except Exception as e: logger.error(f"CB: Batch order status fetch failed: {e}"); return {}
# # -------------------------- TradingClient ---------------------------------
# class TradingClient:
#     """
#     Legacy client that consumes a durable Redis candle stream and executes a
#     simple long-breakout strategy.

#     Responsibilities:
#     - Consume Redis stream messages (1-minute candles)
#     - Validate breakout conditions and place Stop-Market entry orders
#     - Reconcile pending orders with the broker periodically and update DB
#     - Monitor open trades for risk-based exits (TSL / target / SL)
#     """

#     # Redis hash key prefix for pending candle validations (one hash per account)
#     PENDING_CANDLE_VALIDATION_KEY = "algo:pending_candle_validation"

#     def __init__(self, account: Account):
#         self.account = account
#         self.kite = get_kite(account)  # kite instance tied to the account
#         self.lock = threading.Lock()
#         self.is_running = True  # main loop uses this to stop

#         # Small in-memory state caches used for fast decisions
#         self.open_trades: Dict[int, AlgoTrade] = {}
#         self.pending_entry_data: Dict[str, Any] = {}

#         # Keys (namespaced by account id and date) used in Redis
#         today = datetime.now(IST).date()
#         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
#         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
#         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today}"
#         self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today}"
#         self.token_expired_key = f"token_expired:{self.account.id}"
#         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today.isoformat()}"

#         # streaming state (last processed stream id) for XREAD continuation
#         self.last_stream_id = "0"

#         # last refresh timestamps
#         self.last_settings_refresh_time = time.time()
#         self.last_reconcile_time = time.time()

#         # quick set of sharia-compliant symbols if present in settings
#         self.sharia_stocks = set(getattr(settings, "SHARIA_COMPLIANT_STOCKS", []))

#         # Validate external dependencies
#         if not redis_client:
#             logger.error("ALGO (%s): Redis client unavailable. Disabling thread.", self.account.user.username)
#             self.is_running = False
#             return

#         if not (self.account.algotrading_capital and self.account.max_total_trades_per_day is not None):
#             logger.error("ALGO (%s): Account configuration invalid. Disabling thread.", self.account.user.username)
#             self.is_running = False
#             return

#         # Load persisted state
#         self.pending_entry_data = self._load_pending_entries()
#         self._load_open_trades_from_db()
#         self._sync_trade_counts_from_db()

#     # -------------------- Redis helpers ---------------------------------
#     def _load_pending_entries(self) -> Dict[str, Any]:
#         """Read pending candidate entries from a Redis hash for this account.

#         The hash stores a mapping symbol -> payload where payload is a JSON
#         serialised object describing the candidate.
#         """
#         try:
#             key = f"{self.PENDING_CANDLE_VALIDATION_KEY}:{self.account.id}"
#             raw = redis_client.hgetall(key) or {}
#             return {k.decode("utf-8"): json.loads(v) for k, v in raw.items()}
#         except Exception as exc:
#             logger.error("ALGO (%s): Failed to load pending entries: %s", self.account.user.username, exc)
#             return {}

#     def _save_pending_entry(self, symbol: str, data: Dict[str, Any]) -> None:
#         """Persist a pending candidate to Redis and local cache."""
#         try:
#             key = f"{self.PENDING_CANDLE_VALIDATION_KEY}:{self.account.id}"
#             redis_client.hset(key, symbol, json.dumps(data))
#             self.pending_entry_data[symbol] = data
#         except Exception as exc:
#             logger.error("ALGO (%s): Failed to save pending entry for %s: %s", self.account.user.username, symbol, exc)

#     def _delete_pending_entry(self, symbol: str) -> None:
#         """Remove a pending candidate from Redis and local cache."""
#         try:
#             key = f"{self.PENDING_CANDLE_VALIDATION_KEY}:{self.account.id}"
#             redis_client.hdel(key, symbol)
#             self.pending_entry_data.pop(symbol, None)
#         except Exception as exc:
#             logger.error("ALGO (%s): Failed to delete pending entry for %s: %s", self.account.user.username, symbol, exc)

#     def _get_redis_set(self, key: str) -> set:
#         """Safely read a Redis set and decode bytes to strings."""
#         try:
#             values = redis_client.smembers(key) or set()
#             return {v.decode("utf-8") if isinstance(v, bytes) else v for v in values}
#         except Exception as exc:
#             logger.error("ALGO (%s): Failed to read Redis set %s: %s", self.account.user.username, key, exc)
#             return set()

#     def _get_redis_json(self, key: str, default: Optional[Any] = None) -> Any:
#         """Read a JSON blob stored under a Redis key."""
#         try:
#             raw = redis_client.get(key)
#             return json.loads(raw) if raw else default
#         except Exception:
#             return default

#     # -------------------- Database sync helpers -------------------------
#     def _load_open_trades_from_db(self) -> None:
#         """Load currently open/pending trades from the DB into in-memory cache.

#         We only load trades with status OPEN/PENDING_ENTRY/PENDING_EXIT to allow
#         fast local monitoring without hitting DB every cycle.
#         """
#         try:
#             qs = AlgoTrade.objects.filter(account=self.account, status__in=["OPEN", "PENDING_ENTRY", "PENDING_EXIT"])
#             for t in qs:
#                 self.open_trades[t.id] = t
#             if qs.exists():
#                 logger.info("ALGO (%s): Loaded %d open/pending trades from DB.", self.account.user.username, qs.count())
#         except Exception as exc:
#             logger.error("ALGO (%s): Could not load open trades from DB: %s", self.account.user.username, exc)

#     def _sync_trade_counts_from_db(self) -> None:
#         """Synchronize daily counters from the account model into Redis.

#         If the account indicates the last_trade_date is not today we reset the
#         per-day counters (this mirrors behaviour in the original code).
#         """
#         try:
#             today = datetime.now(IST).date()
#             self.account.refresh_from_db()

#             if getattr(self.account, "last_trade_date", None) != today:
#                 # Reset daily counters on account and Redis
#                 self.account.last_trade_date = today
#                 self.account.buy_trades_today = 0
#                 self.account.sell_trades_today = 0
#                 self.account.save(update_fields=["last_trade_date", "buy_trades_today", "sell_trades_today"])

#                 redis_client.delete(self.limit_reached_key)
#                 redis_client.set(self.daily_pnl_key, 0, ex=86400)
#                 logger.info("ALGO (%s): New trading day. Reset counts and daily P&L.", self.account.user.username)
#             else:
#                 # Sync realised P&L from DB into Redis (sum of today's closed trades)
#                 start_of_day = IST.localize(datetime.combine(today, dt_time.min))
#                 closed_qs = AlgoTrade.objects.filter(account=self.account, status="CLOSED", exit_time__gte=start_of_day)
#                 realized_pnl = sum((t.pnl or 0.0) for t in closed_qs)
#                 redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
#                 logger.info("ALGO (%s): Synced realised P&L to Redis: %.2f", self.account.user.username, realized_pnl)

#             # Also set trade_count keys for both BUY and SELL (used by other parts)
#             redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:BUY", self.account.buy_trades_today)
#             redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:SELL", self.account.sell_trades_today)

#         except Exception as exc:
#             logger.error("ALGO (%s): Failed to sync trade counts from DB: %s", self.account.user.username, exc)
#     def daily_reset(self):
#         today_in_india = datetime.now(IST).date()
#         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

#         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
#             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
#             try:
#                 keys_to_delete = [
#                     self.exiting_trades_key, self.monitored_symbols_key,
#                     self.token_expired_key,
#                     f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
#                     f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
#                 ]
#                 redis_client.delete(*keys_to_delete)
#                 logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

#     # -------------------- Trade counting and limits ---------------------
#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
#     def check_and_increment_trade_count(self, trade_type: str) -> bool:
#         """Atomically check and increment per-account per-day trade counters using a Lua script.

#         This prevents race conditions when multiple processes attempt to place
#         trades simultaneously for the same account.
#         """
#         today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
#         max_trades = self.account.max_buy_trades_per_day if trade_type == "BUY" else self.account.max_sell_trades_per_day

#         lua = """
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
#             res = redis_client.eval(lua, 1, today_key, max_trades)
#             return bool(res)
#         except Exception as exc:
#             logger.error("ALGO (%s): Redis error in check_and_increment_trade_count: %s", self.account.user.username, exc)
#             return False

#     # -------------------- Stream processing & entry logic -----------------
#     def _process_streamed_candle(self, candle_payload: Dict[str, Any]) -> None:
#         """Core logic that processes a single candle payload from the Redis stream.

#         Expected payload shape (dict): {
#             'symbol': 'RELIANCE', 'ts': 'ISO8601 timestamp', 'open': float, 'high': float,
#             'low': float, 'close': float, 'volume': int
#         }

#         The function performs lightweight validations and places a stop-market
#         entry order if a breakout is detected.
#         """
#         try:
#             symbol = candle_payload.get("symbol")
#             ts_str = candle_payload.get("ts")
#             if not symbol or not ts_str:
#                 return

#             # Skip symbols already traded today, or currently monitored
#             today_traded = self._get_redis_set(self.traded_symbols_key)
#             monitored = self._get_redis_set(self.monitored_symbols_key)
#             if symbol in today_traded or symbol in monitored:
#                 return

#             # Parse candle & live snapshot
#             candle_ts = datetime.fromisoformat(ts_str).astimezone(IST)
#             candle_close = float(candle_payload.get("close", 0.0))
#             candle_open = float(candle_payload.get("open", 0.0))
#             candle_high = float(candle_payload.get("high", 0.0))
#             candle_low = float(candle_payload.get("low", 0.0))
#             candle_volume = int(candle_payload.get("volume", 0))

#             live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
#             stock_live = live_ohlc.get(symbol)
#             if not stock_live:
#                 # If we can't find a live snapshot we cannot safely trade
#                 return

#             ltp = float(stock_live.get("ltp", 0.0))
#             day_high = float(stock_live.get("high", 0.0))

#             # Early-session simple red-candle proxy check:
#             # Original code had a "two red candles" requirement around 9:15/9:16.
#             # Here we log a failure marker for further offline diagnosis if the
#             # first candle of the period is not red. This keeps the logic
#             # lightweight inside the stream loop.
#             if candle_ts.time() <= dt_time(9, 16):
#                 if candle_open < candle_close:
#                     redis_client.sadd(f"initial_filter_fail:{self.account.id}", symbol)

#             # -------------- Basic filters --------------
#             # 1) Price range configured by user
#             if not (self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range):
#                 return

#             # 2) Breakout detection: candle closing above day high
#             if candle_close <= day_high:
#                 return

#             # 3) Money flow (volume * price) threshold
#             money_flow = candle_volume * candle_close
#             if money_flow <= MIN_BREAKOUT_MONEY_FLOW:
#                 logger.debug("ALGO (%s): %s failed money_flow check: %d", self.account.user.username, symbol, money_flow)
#                 return

#             # If all checks pass we attempt to open a BUY via Stop-Market order
#             transaction_type = "BUY"
#             initial_sl_price = candle_low * (1.0 - SL_BUFFER_PCT)

#             # Rate-limit by trade-count and atomically increment counter
#             if not self.check_and_increment_trade_count(transaction_type):
#                 logger.info("ALGO (%s): Trade limit reached for %s; skipping entry.", self.account.user.username, symbol)
#                 return

#             # Place the stop-market order with a small buffer above candle high
#             entry_trigger_price = candle_high * (1.0 + SL_BUFFER_PCT)

#             try:
#                 order_resp = self._place_stop_market_entry_order(symbol=symbol, quantity=1, trigger_price=entry_trigger_price)
#                 order_id = order_resp.get("order_id")

#                 # Create a PENDING DB record. Quantity & target will be reconciled
#                 # properly once the order is filled (reconcile_trades()).
#                 with transaction.atomic():
#                     trade = AlgoTrade.objects.create(
#                         account=self.account,
#                         symbol=symbol,
#                         transaction_type=transaction_type,
#                         quantity=1,
#                         status="PENDING_ENTRY",
#                         entry_order_id=order_id,
#                         low_water_mark=initial_sl_price,  # store SL here for later
#                         high_water_mark=0.0  # will be calculated on fill
#                     )

#                 redis_client.sadd(self.monitored_symbols_key, symbol)
#                 self.open_trades[trade.id] = trade

#                 logger.info("ALGO (%s): PENDING ENTRY placed for %s (SL-M @ %.2f), initial SL: %.4f, order_id=%s",
#                             self.account.user.username, symbol, entry_trigger_price, initial_sl_price, order_id)

#             except Exception as exc:
#                 # If placement failed, we must rollback the incremented counter
#                 logger.exception("ALGO (%s): Failed to place entry order for %s", self.account.user.username, symbol)
#                 self._handle_failed_placement(None, transaction_type, reason=str(exc))

#         except Exception as exc:
#             logger.exception("ALGO (%s): Unexpected error processing candle payload: %s", self.account.user.username, exc)

#     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type(TokenException))
#     def _place_stop_market_entry_order(self, symbol: str, quantity: int, trigger_price: float) -> Dict[str, Any]:
#         """Place a Stop-Market (SL-M) BUY order using the kite instance.

#         This is retried a few times using tenacity; certain kite exceptions
#         (like TokenException) will abort retries so the calling code can stop.
#         """
#         core_kwargs = {
#             "tradingsymbol": symbol,
#             "quantity": quantity,
#             "transaction_type": "BUY",
#             "product": self.kite.PRODUCT_MIS,
#             "exchange": self.kite.EXCHANGE_NSE,
#             "order_type": self.kite.ORDER_TYPE_SLM,
#             "trigger_price": round(trigger_price, 2),
#             "variety": self.kite.VARIETY_REGULAR,
#         }
#         resp = self.kite.place_order(**core_kwargs)
#         # The kite client returns a dict containing order_id on success
#         if isinstance(resp, dict) and resp.get("order_id"):
#             return resp
#         raise GeneralException("Order placement succeeded but order_id was not returned")

#     # The original check_for_breakouts flow was replaced by stream-driven processing.
#     def check_for_breakouts(self, today_traded_symbols: set, limit_flags: set, circuit_limits: dict) -> None:
#         """Legacy compatibility method kept as a no-op.

#         The real breakout logic now lives in `_process_streamed_candle` which is
#         executed by the Redis stream consumer thread.
#         """
#         return

#     # -------------------- Reconciliation loop ---------------------------
#     @transaction.atomic
#     def reconcile_trades(self) -> None:
#         """Reconcile PENDING_ENTRY / PENDING_EXIT trades with the broker.

#         This function will:
#          - Query broker order statuses in a batch
#          - Convert filled PENDING_ENTRY -> OPEN (and compute target)
#          - Convert filled PENDING_EXIT -> CLOSED and compute P&L
#          - Handle rejected/cancelled orders and rollback counters

#         This uses DB select_for_update and an optimistic ordering to avoid
#         double-processing.
#         """
#         pending_trades = AlgoTrade.objects.select_for_update().filter(
#             account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
#         )

#         if not pending_trades.exists():
#             return

#         logger.info("ALGO (%s): Starting reconciliation sweep for %d pending trades.", self.account.user.username, pending_trades.count())

#         # Map order_id -> trade instance so we can update them after fetching statuses
#         order_ids: List[str] = []
#         order_id_to_trade: Dict[str, AlgoTrade] = {}
#         for t in pending_trades:
#             order_id = t.entry_order_id if t.status == "PENDING_ENTRY" else t.exit_order_id
#             if order_id:
#                 order_ids.append(order_id)
#                 order_id_to_trade[order_id] = t

#         if not order_ids:
#             return

#         try:
#             # Attempt to fetch order statuses in a batch; if token expired we stop.
#             order_status_map = _get_batch_order_statuses(self.kite, order_ids)
#         except TokenException as exc:
#             logger.critical("ALGO (%s): TOKEN EXPIRED during reconcile. Stopping thread. %s", self.account.user.username, exc)
#             self.is_running = False
#             return
#         except Exception as exc:
#             logger.error("ALGO (%s): Reconcile error fetching statuses: %s", self.account.user.username, exc)
#             return

#         # Process each pending trade using the fetched order map
#         for trade in pending_trades:
#             order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
#             if not order_id:
#                 continue

#             last_order = order_status_map.get(order_id)
#             if not last_order:
#                 continue

#             status = last_order.get("status")

#             # ---------------- PENDING_ENTRY handling ----------------
#             if trade.status == "PENDING_ENTRY":
#                 if status == "COMPLETE":
#                     filled_qty = last_order.get("filled_quantity", 0)
#                     if filled_qty > 0:
#                         # Convert to OPEN: set entry price, adjust quantity and calculate target
#                         trade.status = "OPEN"
#                         trade.entry_price = last_order.get("average_price")
#                         trade.quantity = min(trade.quantity, filled_qty)

#                         # Compute risk and target: target = entry + (R * risk)
#                         risk_per_share = trade.entry_price - trade.low_water_mark
#                         new_target = trade.entry_price + (RISK_REWARD_RATIO * risk_per_share)
#                         trade.high_water_mark = new_target
#                         trade.save(update_fields=["status", "entry_price", "quantity", "high_water_mark"])

#                         # Local cache and cleanup
#                         self.open_trades[trade.id] = trade
#                         redis_client.srem(self.monitored_symbols_key, trade.symbol)
#                         logger.info("ALGO (%s): ENTRY reconciled to OPEN for %s.", self.account.user.username, trade.symbol)
#                     else:
#                         # Zero fill -> treat as failed placement and rollback
#                         self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but zero fill")
#                 elif status in ["REJECTED", "CANCELLED", "FAILED"]:
#                     self._handle_failed_placement(trade, trade.transaction_type, reason=f"Entry order {status}")

#             # ---------------- PENDING_EXIT handling ----------------
#             elif trade.status == "PENDING_EXIT":
#                 if status == "COMPLETE":
#                     filled_qty = last_order.get("filled_quantity", 0)
#                     if filled_qty > 0:
#                         # Close the trade and compute P&L
#                         trade.status = "CLOSED"
#                         trade.exit_price = last_order.get("average_price")
#                         trade.exit_time = timezone.now()
#                         if trade.transaction_type == "BUY":
#                             pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#                         else:
#                             pnl = (trade.entry_price - trade.exit_price) * trade.quantity
#                         trade.pnl = pnl
#                         trade.save()

#                         # Update realized daily P&L in Redis and local caches
#                         redis_client.incrbyfloat(self.daily_pnl_key, pnl)
#                         self.open_trades.pop(trade.id, None)
#                         redis_client.srem(self.exiting_trades_key, trade.id)
#                         redis_client.delete(f"exit_lock_{trade.id}")
#                         logger.info("ALGO (%s): EXIT reconciled to CLOSED for %s. PNL: %.2f", self.account.user.username, trade.symbol, pnl)
#                     else:
#                         # EXIT completed with 0 fill -> revert to OPEN
#                         trade.status = "OPEN"
#                         trade.exit_order_id = None
#                         trade.save()
#                         redis_client.srem(self.exiting_trades_key, trade.id)
#                         redis_client.delete(f"exit_lock_{trade.id}")
#                         logger.warning("ALGO (%s): EXIT order completed with 0 fill. Reverted %s to OPEN.", self.account.user.username, trade.symbol)
#                 elif status in ["REJECTED", "CANCELLED", "FAILED"]:
#                     # EXIT failed -> revert to OPEN so monitor loop can retry later
#                     trade.status = "OPEN"
#                     trade.exit_order_id = None
#                     trade.save()
#                     redis_client.srem(self.exiting_trades_key, trade.id)
#                     redis_client.delete(f"exit_lock_{trade.id}")
#                     logger.warning("ALGO (%s): EXIT order %s. Reverted %s to OPEN.", self.account.user.username, status, trade.symbol)

#     # -------------------- Monitoring & Risk exits -----------------------
#     def monitor_trades(self) -> None:
#         """Runs a fast pass over open trades and triggers risk-based exits.

#         This function reads LTP from a Redis "live_ohlc_data" JSON snapshot and
#         computes unrealized P&L across the book. It calls monitor_risk_based_exit
#         for each open trade which may place an exit order if conditions meet.
#         """
#         try:
#             open_trades = list(self.open_trades.values())
#             if not open_trades:
#                 return

#             live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
#             if not live_ohlc:
#                 return

#             unrealized_pnl = 0.0
#             exiting_ids = self._get_redis_set(self.exiting_trades_key)

#             for trade in open_trades:
#                 stock_snapshot = live_ohlc.get(trade.symbol)
#                 ltp = stock_snapshot.get("ltp") if stock_snapshot else trade.entry_price
#                 ltp = float(ltp) if ltp is not None else trade.entry_price

#                 if trade.transaction_type == "BUY":
#                     pnl = (ltp - trade.entry_price) * trade.quantity
#                 else:
#                     pnl = (trade.entry_price - ltp) * trade.quantity
#                 unrealized_pnl += pnl

#                 # If trade already has an exit in-flight, skip
#                 if str(trade.id) in exiting_ids:
#                     continue

#                 if stock_snapshot:
#                     self.monitor_risk_based_exit(trade, ltp)

#             # Evaluate overall daily P&L exit conditions
#             self._check_pnl_exit_conditions(unrealized_pnl)

#         except Exception as exc:
#             logger.error("ALGO (%s): Error in monitor_trades: %s", self.account.user.username, exc)

#     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
#         """Check account level net-P&L (realized + unrealized - broker charges)
#         and trigger a forced exit of all positions if daily targets/stoploss is hit.
#         """
#         if not self.account.pnl_exit_enabled:
#             return

#         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
#         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
#         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
#         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

#         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100.0)
#         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100.0)

#         if net_pnl >= profit_target or net_pnl <= stop_loss:
#             reason = (f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})")
#             logger.warning("ALGO (%s): P&L EXIT TRIGGERED! Reason: %s. Net P&L: %.2f", self.account.user.username, reason, net_pnl)

#             redis_client.sadd(self.limit_reached_key, "TOTAL")
#             # Force-exit all open trades
#             for t in list(self.open_trades.values()):
#                 try:
#                     self.exit_trade(t, reason)
#                 except Exception as exc:
#                     logger.error("ALGO (%s): Failed to force exit %s: %s", self.account.user.username, t.symbol, exc)

#     def monitor_risk_based_exit(self, trade: AlgoTrade, ltp: float) -> None:
#         """Per-trade risk management logic that decides TSL arming, target and SL exits.

#         Behaviour summary (BUY case):
#          - risk_per_share = entry_price - initial_sl
#          - when price reaches entry + 1.25 * risk_per_share -> move SL to entry (break-even)
#          - if price reaches high_water_mark (target) -> exit
#          - if price reaches current SL -> exit

#         For SELL trades the logic is symmetrical.
#         """
#         try:
#             entry = trade.entry_price
#             initial_sl = trade.low_water_mark
#             final_target = trade.high_water_mark

#             # index_high_water_mark is used like a boolean to mark TSL armed
#             is_tsl_armed = bool(getattr(trade, "index_high_water_mark", False))
#             current_sl = getattr(trade, "index_low_water_mark", initial_sl)

#             if trade.transaction_type == "BUY":
#                 risk_per_share = entry - initial_sl
#                 tsl_trigger_price = entry + (TSL_TRIGGER_RATIO * risk_per_share)
#                 is_loss = ltp <= current_sl
#                 is_target = ltp >= final_target
#             else:
#                 risk_per_share = initial_sl - entry
#                 tsl_trigger_price = entry - (TSL_TRIGGER_RATIO * risk_per_share)
#                 is_loss = ltp >= current_sl
#                 is_target = ltp <= final_target

#             if risk_per_share <= 0:
#                 # Invalid risk; force exit to be safe
#                 self.exit_trade(trade, "Invalid Risk (Forced Exit)")
#                 return

#             # TSL arming: move SL to entry when the TSL trigger is met
#             if not is_tsl_armed:
#                 trigger_met = (trade.transaction_type == "BUY" and ltp >= tsl_trigger_price) or (
#                     trade.transaction_type == "SELL" and ltp <= tsl_trigger_price)
#                 if trigger_met:
#                     new_sl = entry
#                     with transaction.atomic():
#                         tr = AlgoTrade.objects.select_for_update().get(id=trade.id)
#                         tr.index_high_water_mark = True
#                         tr.index_low_water_mark = new_sl
#                         tr.save(update_fields=["index_high_water_mark", "index_low_water_mark"])
#                         # update local cache reference
#                         self.open_trades[trade.id] = tr
#                         logger.info("ALGO (%s): TSL ARMED to cost for %s. SL -> %.2f", self.account.user.username, trade.symbol, new_sl)
#                     current_sl = new_sl

#             # Exit decisions
#             if is_target:
#                 self.exit_trade(trade, "R:R Target Hit (2.5R)")
#             elif is_loss:
#                 self.exit_trade(trade, "Stop Loss Hit (Risk-Based)")

#         except Exception as exc:
#             logger.error("ALGO (%s): Error in monitor_risk_based_exit for %s: %s", self.account.user.username, trade.symbol, exc)

#     # -------------------- Execute exits --------------------------------
#     def _force_square_off_all(self) -> bool:
#         """If user's trading end time has passed, force square-off for the day.

#         Returns True if we attempted/finished the square-off, False otherwise.
#         """
#         now = datetime.now(IST)
#         square_off_time = getattr(self.account, "trading_end_time", None)
#         if not square_off_time or now.time() < square_off_time:
#             return False

#         # Ensure we only do this once per day
#         today_key = f"square_off_done:{self.account.id}:{now.date().isoformat()}"
#         if redis_client.exists(today_key):
#             return False

#         logger.warning("ALGO (%s): Trading end time reached -- forcing square-off of open positions.", self.account.user.username)
#         redis_client.set(today_key, "1", ex=86400)

#         open_positions = [t for t in self.open_trades.values() if t.status == "OPEN"]
#         if not open_positions:
#             return True

#         for i, trade in enumerate(open_positions):
#             if i > 0:
#                 # simple throttling between orders
#                 time.sleep(0.1)
#             try:
#                 self.exit_trade(trade, reason=f"Forced Square-Off at {square_off_time}")
#             except Exception as exc:
#                 logger.error("ALGO (%s): Failed to place exit for %s: %s", self.account.user.username, trade.symbol, exc)
#         return True

#     def _square_off_done_today(self) -> bool:
#         today = datetime.now(IST).date().isoformat()
#         return bool(redis_client.exists(f"square_off_done:{self.account.id}:{today}"))

#     def exit_trade(self, trade: AlgoTrade, reason: str = "") -> None:
#         """Convenience wrapper to place a market exit order for a trade.

#         We use a Redis-based lock (exit_lock_{trade.id}) to make sure multiple
#         callers do not try to exit the same trade concurrently.
#         """
#         lock_key = f"exit_lock_{trade.id}"
#         if not redis_client.set(lock_key, "locked", nx=True, ex=60):
#             # Someone else is already handling exit
#             logger.debug("ALGO (%s): Exit lock present for %s, skipping.", self.account.user.username, trade.symbol)
#             return

#         try:
#             redis_client.sadd(self.exiting_trades_key, trade.id)
#             exit_tx = "SELL" if trade.transaction_type == "BUY" else "BUY"

#             with transaction.atomic():
#                 tr = AlgoTrade.objects.select_for_update().get(id=trade.id)
#                 if tr.status != "OPEN":
#                     logger.warning("ALGO (%s): Skipping exit for %s. Status is %s", self.account.user.username, trade.symbol, tr.status)
#                     redis_client.srem(self.exiting_trades_key, trade.id)
#                     redis_client.delete(lock_key)
#                     return

#                 # Place immediate market order to exit
#                 order_resp = self.place_order_with_retry(
#                     variety=self.kite.VARIETY_REGULAR,
#                     exchange=self.kite.EXCHANGE_NSE,
#                     tradingsymbol=trade.symbol,
#                     transaction_type=exit_tx,
#                     quantity=trade.quantity,
#                     product=self.kite.PRODUCT_MIS,
#                     order_type=self.kite.ORDER_TYPE_MARKET
#                 )

#                 tr.status = "PENDING_EXIT"
#                 tr.exit_order_id = order_resp["order_id"]
#                 tr.save()
#                 logger.info("ALGO (%s): EXIT PLACED for %s (%s). Order ID: %s", self.account.user.username, trade.symbol, reason, order_resp["order_id"])

#         except AlgoTrade.DoesNotExist:
#             logger.error("ALGO (%s): Trade ID %s not found in DB for exit.", self.account.user.username, trade.id)
#             self.open_trades.pop(trade.id, None)
#             redis_client.delete(lock_key)
#         except TokenException as exc:
#             # Token problems: mark thread as stopped and surface the error
#             logger.critical("ALGO (%s): TOKEN EXPIRED while placing exit: %s", self.account.user.username, exc)
#             self.is_running = False
#             redis_client.delete(lock_key)
#         except Exception as exc:
#             logger.exception("ALGO (%s): Failed EXIT for %s: %s", self.account.user.username, trade.symbol, exc)
#             redis_client.srem(self.exiting_trades_key, trade.id)
#             redis_client.delete(lock_key)

#     # -------------------- Stream consumer thread -----------------------
#     def _subscribe_candles_stream(self) -> None:
#         """Background thread that consumes the durable candle stream using XREAD.

#         This thread blocks waiting for new messages and calls _process_streamed_candle
#         for each incoming candle payload.
#         """
#         if not self.is_running:
#             return

#         logger.info("ALGO: Starting Stream listener for %s from ID %s", CANDLE_STREAM_KEY, self.last_stream_id)

#         while self.is_running:
#             try:
#                 # XREAD with a small block to be responsive while not burning CPU
#                 messages = redis_client.xread({CANDLE_STREAM_KEY: self.last_stream_id}, count=100, block=200)
#                 if not messages:
#                     continue

#                 for stream_key, entries in messages:
#                     for msg_id, data in entries:
#                         # Keep track of last processed ID so we resume correctly
#                         self.last_stream_id = msg_id.decode() if isinstance(msg_id, bytes) else str(msg_id)
#                         raw = data.get(b"data") if isinstance(data, dict) else data.get("data")
#                         if not raw:
#                             continue
#                         payload_json = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
#                         payload = json.loads(payload_json)
#                         # Process the candle synchronously here (fast, non-blocking)
#                         self._process_streamed_candle(payload)

#             except Exception:
#                 logger.exception("ALGO: Error processing Redis Stream message for legacy client. Retrying read...")

#     # -------------------- Public run loop --------------------------------
#     def run(self) -> None:
#         """Main thread entrypoint for the client. This launches the stream
#         consumer thread and runs a periodic loop that refreshes settings,
#         reconciles pending orders and monitors open trades.
#         """
#         if not self.is_running:
#             return

#         logger.info("ALGO: Starting trading thread for user %s", self.account.user.username)

#         # Launch the stream consumer as a daemon thread
#         threading.Thread(target=self._subscribe_candles_stream, daemon=True, name=f"algo_candle_stream_{self.account.id}").start()

#         try:
#             while self.is_running:
#                 now_ts = time.time()

#                 # Daily housekeeping
#                 self.daily_reset()

#                 # Periodically refresh account settings from DB
#                 if now_ts - self.last_settings_refresh_time > 60:
#                     self.account.refresh_from_db()
#                     self.last_settings_refresh_time = now_ts

#                 # Reconcile pending orders on interval
#                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
#                     self.reconcile_trades()
#                     self.last_reconcile_time = now_ts

#                 # Only process check_for_breakouts when trading window is open
#                 if is_trading_window_open(self.account):
#                     circuit_limits = self._get_redis_json("circuit_limits", {})
#                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
#                     limit_flags = self._get_redis_set(self.limit_reached_key)
#                     # No-op for legacy client; stream handles mains
#                     self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)

#                 # Force square-off if past user configured end time
#                 self._force_square_off_all()

#                 # Run monitoring logic
#                 self.monitor_trades()

#                 time.sleep(getattr(settings, "ALGO_LOOP_INTERVAL", 0.1))

#         except Account.DoesNotExist:
#             logger.error("ALGO (%s): Account no longer exists. Stopping thread.", self.account.user.username)
#             self.is_running = False
#         except Exception as exc:
#             logger.critical("ALGO (%s): UNHANDLED CRITICAL ERROR in run loop: %s. THREAD STOPPING.", self.account.user.username, exc, exc_info=True)
#             self.is_running = False

#         logger.info("ALGO: Stopping trading thread for user %s", self.account.user.username)


# # --------------------------- Management Command ---------------------------
# class Command(BaseCommand):
#     help = "Starts the Multi-Tenant, Multi-Strategy Algotrading Engine"

#     def handle(self, *args, **options):
#         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

#         # Ensure instrument cache exists (options engine needs it)
#         if not redis_client or not redis_client.exists("nfo_instrument_cache"):
#             self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
#             try:
#                 from trading.websockets import cache_instruments_for_day
#                 cache_instruments_for_day()
#                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
#             except Exception as exc:
#                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {exc}"))
#                 self.stdout.write(self.style.ERROR("The Options Trading Engine will not be able to start any clients."))

#         # Install signal handlers for graceful shutdown
#         def signal_handler(sig, frame):
#             self.stdout.write(self.style.WARNING("Shutdown signal received. Stopping threads gracefully..."))
#             shutdown_event.set()

#         signal.signal(signal.SIGINT, signal_handler)
#         signal.signal(signal.SIGTERM, signal_handler)

#         max_workers = getattr(settings, "CLIENT_POOL_MAX_WORKERS", 100)
#         client_check_interval = getattr(settings, "CLIENT_CHECK_INTERVAL", 60)

#         with ThreadPoolExecutor(max_workers=max_workers) as executor:
#             while not shutdown_event.is_set():
#                 self.stdout.write("Checking for active algo clients...")
#                 try:
#                     # -------------------- CASH legacy clients --------------------
#                     with master_lock:
#                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
#                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
#                         active_account_ids = {acc.id for acc in active_accounts}

#                         # Stop threads that are no longer active
#                         for account_id, client_data in list(running_client_threads.items()):
#                             if account_id not in active_account_ids or not client_data["instance"].is_running:
#                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
#                                 client_data["instance"].is_running = False
#                                 del running_client_threads[account_id]

#                         clients_to_launch: List[TradingClient] = []
#                         for account in active_accounts:
#                             if account.id not in running_client_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
#                                     client_instance = TradingClient(account)
#                                     if client_instance.is_running:
#                                         clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize CASH client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in clients_to_launch:
#                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # -------------------- BREAKOUT CASH (long) --------------------
#                     with master_breakout_cash_lock:
#                         potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
#                         active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
#                         active_cb_ids = {acc.id for acc in active_cb_accounts}

#                         for account_id, client_data in list(running_breakout_cash_threads.items()):
#                             if account_id not in active_cb_ids or not client_data["instance"].running:
#                                 self.stdout.write(f"Stopping BREAKOUT CASH thread for deactivated account {account_id}...")
#                                 client_data["instance"].running = False
#                                 del running_breakout_cash_threads[account_id]

#                         cb_clients_to_launch = []
#                         for account in active_cb_accounts:
#                             if account.id not in running_breakout_cash_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing BREAKOUT CASH client (Long) for {account.user.username}...")
#                                     client_instance = CashBreakoutClient(account)
#                                     if getattr(client_instance, "running", False):
#                                         cb_clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKOUT CASH thread for {account.user.username} due to initialization issue."))
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize BREAKOUT CASH client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in cb_clients_to_launch:
#                             self.stdout.write(f"Submitting BREAKOUT CASH thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_breakout_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # -------------------- BREAKDOWN CASH (short) --------------------
#                     with master_breakdown_cash_lock:
#                         potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
#                         active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
#                         active_cbd_ids = {acc.id for acc in active_cbd_accounts}

#                         for account_id, client_data in list(running_breakdown_cash_threads.items()):
#                             if account_id not in active_cbd_ids or not client_data["instance"].running:
#                                 self.stdout.write(f"Stopping BREAKDOWN CASH thread for deactivated account {account_id}...")
#                                 client_data["instance"].running = False
#                                 del running_breakdown_cash_threads[account_id]

#                         cbd_clients_to_launch = []
#                         for account in active_cbd_accounts:
#                             if account.id not in running_breakdown_cash_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing BREAKDOWN CASH client (Short) for {account.user.username}...")
#                                     client_instance = CashBreakdownClient(account)
#                                     if getattr(client_instance, "running", False):
#                                         cbd_clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKDOWN CASH thread for {account.user.username} due to initialization issue."))
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize BREAKDOWN CASH client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in cbd_clients_to_launch:
#                             self.stdout.write(f"Submitting BREAKDOWN CASH thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_breakdown_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # -------------------- RETEST clients --------------------
#                     with master_retest_lock:
#                         potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
#                         active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
#                         active_retest_ids = {acc.id for acc in active_retest_accounts}

#                         for account_id, client_data in list(running_retest_client_threads.items()):
#                             if account_id not in active_retest_ids or not client_data["instance"].is_running:
#                                 self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
#                                 client_data["instance"].is_running = False
#                                 del running_retest_client_threads[account_id]

#                         retest_clients_to_launch = []
#                         for account in active_retest_accounts:
#                             if account.id not in running_retest_client_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing RETEST client for {account.user.username}...")
#                                     client_instance = RetestBreakoutClient(account)
#                                     if client_instance.is_running:
#                                         retest_clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize RETEST client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in retest_clients_to_launch:
#                             self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_retest_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # -------------------- OPTIONS clients --------------------
#                     with master_option_lock:
#                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
#                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
#                         active_option_ids = {acc.id for acc in active_option_accounts}

#                         for account_id, client_data in list(running_option_client_threads.items()):
#                             if account_id not in active_option_ids or not client_data["instance"].is_running:
#                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
#                                 client_data["instance"].is_running = False
#                                 del running_option_client_threads[account_id]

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
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize OPTIONS client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in option_clients_to_launch:
#                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_option_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # Summary status
#                     self.stdout.write(
#                         f"Currently managing {len(running_client_threads)} cash (legacy), {len(running_breakout_cash_threads)} breakout cash, "
#                         f"{len(running_breakdown_cash_threads)} breakdown cash, {len(running_retest_client_threads)} retest, {len(running_option_client_threads)} option clients."
#                     )

#                 except Exception as exc:
#                     logger.error("ALGO: Error in main client management loop: %s", exc, exc_info=True)

#                 # Wait or exit if shutdown requested
#                 shutdown_event.wait(timeout=client_check_interval)

#             # Shutdown flow: mark all clients to stop
#             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))

#             for client_data in running_client_threads.values():
#                 client_data["instance"].is_running = False
#             for client_data in running_breakout_cash_threads.values():
#                 client_data["instance"].running = False
#             for client_data in running_breakdown_cash_threads.values():
#                 client_data["instance"].running = False
#             for client_data in running_retest_client_threads.values():
#                 client_data["instance"].is_running = False
#             for client_data in running_option_client_threads.values():
#                 client_data["instance"].is_running = False

#             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

"""
Rewritten and heavily commented version of the multi-tenant, multi-strategy
algotrading engine entrypoint.

This file contains:
- A legacy TradingClient that consumes a Redis candle stream and executes
  a simple breakout strategy using MARKET entry orders (updated from SL-M).
- A Django management command that starts and supervises multiple strategy
  clients (cash breakout, cash breakdown, retest and options clients).

Notes and important behaviour:
- Redis is used heavily to coordinate state across processes (sets, hashes, keys).
- The TradingClient does immediate stream processing and a periodic
  reconciliation sweep that ensures DB, Redis and broker order state are synced.
- The risk/target math is kept identical to the original code but is explained
  in inline comments where appropriate.

This rewrite focuses on clarity, defensive error handling and comments.
"""

import json
import logging
import threading
import time
import redis
import math
import pytz
import signal
from datetime import datetime, date, time as dt_time, timedelta
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional, List

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

# Tenacity is used for robust retry behaviour around external calls
from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, retry_if_not_exception_type

# Kite exceptions - used to avoid retrying on token expiry
from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# Import models and helpers from the project
from trading.models import Account, AlgoTrade
from trading.utils import get_redis_connection, get_kite
from django.conf import settings

# Strategy clients (other modules) - created/managed by the Command below
from trading.option_trading_engine import OptionsTradingClient
from trading.retest_breakout_engine import RetestBreakoutClient
from trading.cash_breakout_engine import CashBreakoutClient
from trading.cash_breakdown_engine import CashBreakdownClient

# --- Logger Setup ---
logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")

# --- Redis client (singleton for this process) ---
redis_client = get_redis_connection()

# --- Global runtime state ---
# Maps and locks used by the management command to track running client threads
running_client_threads: Dict[int, Dict[str, Any]] = {}
master_lock = threading.Lock()

running_option_client_threads: Dict[int, Dict[str, Any]] = {}
master_option_lock = threading.Lock()

running_retest_client_threads: Dict[int, Dict[str, Any]] = {}
master_retest_lock = threading.Lock()

running_breakout_cash_threads: Dict[int, Dict[str, Any]] = {}
master_breakout_cash_lock = threading.Lock()

running_breakdown_cash_threads: Dict[int, Dict[str, Any]] = {}
master_breakdown_cash_lock = threading.Lock()

# Graceful shutdown coordination event used by the main loop
shutdown_event = threading.Event()

# Market open reference used for early-session filters
MARKET_OPEN_TIME = dt_time(9, 15)

# --- Strategy constants ---
MIN_BREAKOUT_MONEY_FLOW = 2_000_000  # minimum price * volume to consider a breakout valid
RISK_REWARD_RATIO = 2.5              # target is entry + (R * risk)
TSL_TRIGGER_RATIO = 1.25             # when to move SL to break-even
SL_BUFFER_PCT = 0.0005               # tiny buffer to avoid micro-rejections
CANDLE_STREAM_KEY = "candle_1m"      # Redis stream name for 1-minute candles

# Reconciliation frequency (how often we call reconcile_trades())
RECONCILIATION_INTERVAL_SECONDS = 3


# -------------------------- Helper functions -------------------------------

def is_trading_window_open(account: Account) -> bool:
    """Return True if the current IST time is within the user's trading window.

    The account contains trading_start_time/trading_end_time as native time
    objects. We also block weekends.
    """
    now = datetime.now(IST)
    if not getattr(account, "trading_start_time", None) or not getattr(account, "trading_end_time", None):
        return False
    return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5

@retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException,)))
def _get_batch_order_statuses(kite, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Fetches order statuses in a batch using kite.orders()."""
    if not all_pending_order_ids: return {}
    try:
        all_orders = kite.orders() 
        status_map = {}
        for order in all_orders:
            if order and order.get('order_id'):
                status_map[str(order['order_id'])] = order
        return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
    except TokenException: raise
    except Exception as e: logger.error(f"CB: Batch order status fetch failed: {e}"); return {}
# -------------------------- TradingClient ---------------------------------
class TradingClient:
    """
    Legacy client that consumes a durable Redis candle stream and executes a
    simple long-breakout strategy.

    Responsibilities:
    - Consume Redis stream messages (1-minute candles)
    - Validate breakout conditions and place Market entry orders (updated from SL-M)
    - Reconcile pending orders with the broker periodically and update DB
    - Monitor open trades for risk-based exits (TSL / target / SL)
    """

    # Redis hash key prefix for pending candle validations (one hash per account)
    PENDING_CANDLE_VALIDATION_KEY = "algo:pending_candle_validation"

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)  # kite instance tied to the account
        self.lock = threading.Lock()
        self.is_running = True  # main loop uses this to stop

        # Small in-memory state caches used for fast decisions
        self.open_trades: Dict[int, AlgoTrade] = {}
        self.pending_entry_data: Dict[str, Any] = {}

        # Keys (namespaced by account id and date) used in Redis
        today = datetime.now(IST).date()
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today}"
        self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today}"
        self.token_expired_key = f"token_expired:{self.account.id}"
        self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today.isoformat()}"

        # streaming state (last processed stream id) for XREAD continuation
        self.last_stream_id = "0"

        # last refresh timestamps
        self.last_settings_refresh_time = time.time()
        self.last_reconcile_time = time.time()

        # quick set of sharia-compliant symbols if present in settings
        self.sharia_stocks = set(getattr(settings, "SHARIA_COMPLIANT_STOCKS", []))

        # Validate external dependencies
        if not redis_client:
            logger.error("ALGO (%s): Redis client unavailable. Disabling thread.", self.account.user.username)
            self.is_running = False
            return

        if not (self.account.algotrading_capital and self.account.max_total_trades_per_day is not None):
            logger.error("ALGO (%s): Account configuration invalid. Disabling thread.", self.account.user.username)
            self.is_running = False
            return

        # Load persisted state
        self.pending_entry_data = self._load_pending_entries()
        self._load_open_trades_from_db()
        self._sync_trade_counts_from_db()

    # -------------------- Redis helpers ---------------------------------
    def _load_pending_entries(self) -> Dict[str, Any]:
        """Read pending candidate entries from a Redis hash for this account.

        The hash stores a mapping symbol -> payload where payload is a JSON
        serialised object describing the candidate.
        """
        try:
            key = f"{self.PENDING_CANDLE_VALIDATION_KEY}:{self.account.id}"
            raw = redis_client.hgetall(key) or {}
            return {k.decode("utf-8"): json.loads(v) for k, v in raw.items()}
        except Exception as exc:
            logger.error("ALGO (%s): Failed to load pending entries: %s", self.account.user.username, exc)
            return {}

    def _save_pending_entry(self, symbol: str, data: Dict[str, Any]) -> None:
        """Persist a pending candidate to Redis and local cache."""
        try:
            key = f"{self.PENDING_CANDLE_VALIDATION_KEY}:{self.account.id}"
            redis_client.hset(key, symbol, json.dumps(data))
            self.pending_entry_data[symbol] = data
        except Exception as exc:
            logger.error("ALGO (%s): Failed to save pending entry for %s: %s", self.account.user.username, symbol, exc)

    def _delete_pending_entry(self, symbol: str) -> None:
        """Remove a pending candidate from Redis and local cache."""
        try:
            key = f"{self.PENDING_CANDLE_VALIDATION_KEY}:{self.account.id}"
            redis_client.hdel(key, symbol)
            self.pending_entry_data.pop(symbol, None)
        except Exception as exc:
            logger.error("ALGO (%s): Failed to delete pending entry for %s: %s", self.account.user.username, symbol, exc)

    def _get_redis_set(self, key: str) -> set:
        """Safely read a Redis set and decode bytes to strings."""
        try:
            values = redis_client.smembers(key) or set()
            return {v.decode("utf-8") if isinstance(v, bytes) else v for v in values}
        except Exception as exc:
            logger.error("ALGO (%s): Failed to read Redis set %s: %s", self.account.user.username, key, exc)
            return set()

    def _get_redis_json(self, key: str, default: Optional[Any] = None) -> Any:
        """Read a JSON blob stored under a Redis key."""
        try:
            raw = redis_client.get(key)
            return json.loads(raw) if raw else default
        except Exception:
            return default

    # -------------------- Database sync helpers -------------------------
    def _load_open_trades_from_db(self) -> None:
        """Load currently open/pending trades from the DB into in-memory cache.

        We only load trades with status OPEN/PENDING_ENTRY/PENDING_EXIT to allow
        fast local monitoring without hitting DB every cycle.
        """
        try:
            qs = AlgoTrade.objects.filter(account=self.account, status__in=["OPEN", "PENDING_ENTRY", "PENDING_EXIT"])
            for t in qs:
                self.open_trades[t.id] = t
            if qs.exists():
                logger.info("ALGO (%s): Loaded %d open/pending trades from DB.", self.account.user.username, qs.count())
        except Exception as exc:
            logger.error("ALGO (%s): Could not load open trades from DB: %s", self.account.user.username, exc)

    def _sync_trade_counts_from_db(self) -> None:
        """Synchronize daily counters from the account model into Redis.

        If the account indicates the last_trade_date is not today we reset the
        per-day counters (this mirrors behaviour in the original code).
        """
        try:
            today = datetime.now(IST).date()
            self.account.refresh_from_db()

            if getattr(self.account, "last_trade_date", None) != today:
                # Reset daily counters on account and Redis
                self.account.last_trade_date = today
                self.account.buy_trades_today = 0
                self.account.sell_trades_today = 0
                self.account.save(update_fields=["last_trade_date", "buy_trades_today", "sell_trades_today"])

                redis_client.delete(self.limit_reached_key)
                redis_client.set(self.daily_pnl_key, 0, ex=86400)
                logger.info("ALGO (%s): New trading day. Reset counts and daily P&L.", self.account.user.username)
            else:
                # Sync realised P&L from DB into Redis (sum of today's closed trades)
                start_of_day = IST.localize(datetime.combine(today, dt_time.min))
                closed_qs = AlgoTrade.objects.filter(account=self.account, status="CLOSED", exit_time__gte=start_of_day)
                realized_pnl = sum((t.pnl or 0.0) for t in closed_qs)
                redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
                logger.info("ALGO (%s): Synced realised P&L to Redis: %.2f", self.account.user.username, realized_pnl)

            # Also set trade_count keys for both BUY and SELL (used by other parts)
            redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:BUY", self.account.buy_trades_today)
            redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:SELL", self.account.sell_trades_today)

        except Exception as exc:
            logger.error("ALGO (%s): Failed to sync trade counts from DB: %s", self.account.user.username, exc)
    def daily_reset(self):
        today_in_india = datetime.now(IST).date()
        reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

        if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
            logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
            try:
                keys_to_delete = [
                    self.exiting_trades_key, self.monitored_symbols_key,
                    self.token_expired_key,
                    f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
                    f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
                ]
                redis_client.delete(*keys_to_delete)
                logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

    # -------------------- Trade counting and limits ---------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_trade_count(self, trade_type: str) -> bool:
        """Atomically check and increment per-account per-day trade counters using a Lua script.

        This prevents race conditions when multiple processes attempt to place
        trades simultaneously for the same account.
        """
        today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == "BUY" else self.account.max_sell_trades_per_day

        lua = """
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
            res = redis_client.eval(lua, 1, today_key, max_trades)
            return bool(res)
        except Exception as exc:
            logger.error("ALGO (%s): Redis error in check_and_increment_trade_count: %s", self.account.user.username, exc)
            return False

    # -------------------- Stream processing & entry logic -----------------
    def _process_streamed_candle(self, candle_payload: Dict[str, Any]) -> None:
        """Core logic that processes a single candle payload from the Redis stream.

        Expected payload shape (dict): {
            'symbol': 'RELIANCE', 'ts': 'ISO8601 timestamp', 'open': float, 'high': float,
            'low': float, 'close': float, 'volume': int
        }

        The function performs lightweight validations and places a MARKET entry 
        order if a breakout is detected.
        """
        try:
            symbol = candle_payload.get("symbol")
            ts_str = candle_payload.get("ts")
            if not symbol or not ts_str:
                return

            # Skip symbols already traded today, or currently monitored
            today_traded = self._get_redis_set(self.traded_symbols_key)
            monitored = self._get_redis_set(self.monitored_symbols_key)
            if symbol in today_traded or symbol in monitored:
                return

            # Parse candle & live snapshot
            candle_ts = datetime.fromisoformat(ts_str).astimezone(IST)
            candle_close = float(candle_payload.get("close", 0.0))
            candle_open = float(candle_payload.get("open", 0.0))
            candle_high = float(candle_payload.get("high", 0.0))
            candle_low = float(candle_payload.get("low", 0.0))
            candle_volume = int(candle_payload.get("volume", 0))

            live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
            stock_live = live_ohlc.get(symbol)
            if not stock_live:
                # If we can't find a live snapshot we cannot safely trade
                return

            ltp = float(stock_live.get("ltp", 0.0))
            day_high = float(stock_live.get("high", 0.0))

            # Early-session simple red-candle proxy check:
            # Original code had a "two red candles" requirement around 9:15/9:16.
            # Here we log a failure marker for further offline diagnosis if the
            # first candle of the period is not red. This keeps the logic
            # lightweight inside the stream loop.
            if candle_ts.time() <= dt_time(9, 16):
                if candle_open < candle_close:
                    redis_client.sadd(f"initial_filter_fail:{self.account.id}", symbol)

            # -------------- Basic filters --------------
            # 1) Price range configured by user
            if not (self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range):
                return

            # 2) Breakout detection: candle closing above day high
            if candle_close <= day_high:
                return

            # 3) Money flow (volume * price) threshold
            money_flow = candle_volume * candle_close
            if money_flow <= MIN_BREAKOUT_MONEY_FLOW:
                logger.debug("ALGO (%s): %s failed money_flow check: %d", self.account.user.username, symbol, money_flow)
                return

            # If all checks pass we attempt to open a BUY via MARKET order
            transaction_type = "BUY"
            # The initial SL is still based on the candle low, but we no longer
            # need a trigger price for the MARKET order.
            initial_sl_price = candle_low * (1.0 - SL_BUFFER_PCT) 

            # Rate-limit by trade-count and atomically increment counter
            if not self.check_and_increment_trade_count(transaction_type):
                logger.info("ALGO (%s): Trade limit reached for %s; skipping entry.", self.account.user.username, symbol)
                return

            # Place the MARKET order (no trigger price needed)
            try:
                order_resp = self._place_market_entry_order(symbol=symbol, quantity=1)
                order_id = order_resp.get("order_id")

                # Create a PENDING DB record. Quantity & target will be reconciled
                # properly once the order is filled (reconcile_trades()).
                with transaction.atomic():
                    trade = AlgoTrade.objects.create(
                        account=self.account,
                        symbol=symbol,
                        transaction_type=transaction_type,
                        quantity=1,
                        status="PENDING_ENTRY",
                        entry_order_id=order_id,
                        low_water_mark=initial_sl_price,  # store SL here for later
                        high_water_mark=0.0  # will be calculated on fill
                    )

                redis_client.sadd(self.monitored_symbols_key, symbol)
                self.open_trades[trade.id] = trade

                logger.info("ALGO (%s): PENDING ENTRY placed for %s (MARKET), initial SL: %.4f, order_id=%s",
                            self.account.user.username, symbol, initial_sl_price, order_id)

            except Exception as exc:
                # If placement failed, we must rollback the incremented counter
                logger.exception("ALGO (%s): Failed to place entry order for %s", self.account.user.username, symbol)
                self._handle_failed_placement(None, transaction_type, reason=str(exc))

        except Exception as exc:
            logger.exception("ALGO (%s): Unexpected error processing candle payload: %s", self.account.user.username, exc)

    @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type(TokenException))
    def _place_market_entry_order(self, symbol: str, quantity: int) -> Dict[str, Any]:
        """Place a MARKET BUY order using the kite instance.

        This function has been updated to use ORDER_TYPE_MARKET instead of SL-M.
        """
        core_kwargs = {
            "tradingsymbol": symbol,
            "quantity": quantity,
            "transaction_type": "BUY",
            "product": self.kite.PRODUCT_MIS,
            "exchange": self.kite.EXCHANGE_NSE,
            "order_type": self.kite.ORDER_TYPE_MARKET,  # <-- CHANGED TO MARKET ORDER
            "variety": self.kite.VARIETY_REGULAR,
        }
        resp = self.kite.place_order(**core_kwargs)
        # The kite client returns a dict containing order_id on success
        if isinstance(resp, dict) and resp.get("order_id"):
            return resp
        raise GeneralException("Order placement succeeded but order_id was not returned")

    def _handle_failed_placement(self, trade: Optional[AlgoTrade], trade_type: str, reason: str):
        """Helper to log failure and roll back trade counts atomically."""
        try:
            today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
            redis_client.decr(today_key)
            if trade:
                trade.status = "FAILED_ENTRY"
                trade.save()
            logger.warning("ALGO (%s): Rolled back counter for %s due to failed placement: %s",
                           self.account.user.username, trade.symbol if trade else trade_type, reason)
        except Exception as exc:
            logger.error("ALGO (%s): Secondary error during rollback: %s", self.account.user.username, exc)


    # The original check_for_breakouts flow was replaced by stream-driven processing.
    def check_for_breakouts(self, today_traded_symbols: set, limit_flags: set, circuit_limits: dict) -> None:
        """Legacy compatibility method kept as a no-op.

        The real breakout logic now lives in `_process_streamed_candle` which is
        executed by the Redis stream consumer thread.
        """
        return

    # -------------------- Reconciliation loop ---------------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        """Reconcile PENDING_ENTRY / PENDING_EXIT trades with the broker.

        This function will:
          - Query broker order statuses in a batch
          - Convert filled PENDING_ENTRY -> OPEN (and compute target)
          - Convert filled PENDING_EXIT -> CLOSED and compute P&L
          - Handle rejected/cancelled orders and rollback counters

        This uses DB select_for_update and an optimistic ordering to avoid
        double-processing.
        """
        pending_trades = AlgoTrade.objects.select_for_update().filter(
            account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
        )

        if not pending_trades.exists():
            return

        logger.info("ALGO (%s): Starting reconciliation sweep for %d pending trades.", self.account.user.username, pending_trades.count())

        # Map order_id -> trade instance so we can update them after fetching statuses
        order_ids: List[str] = []
        order_id_to_trade: Dict[str, AlgoTrade] = {}
        for t in pending_trades:
            order_id = t.entry_order_id if t.status == "PENDING_ENTRY" else t.exit_order_id
            if order_id:
                order_ids.append(order_id)
                order_id_to_trade[order_id] = t

        if not order_ids:
            return

        try:
            # Attempt to fetch order statuses in a batch; if token expired we stop.
            order_status_map = _get_batch_order_statuses(self.kite, order_ids)
        except TokenException as exc:
            logger.critical("ALGO (%s): TOKEN EXPIRED during reconcile. Stopping thread. %s", self.account.user.username, exc)
            self.is_running = False
            return
        except Exception as exc:
            logger.error("ALGO (%s): Reconcile error fetching statuses: %s", self.account.user.username, exc)
            return

        # Process each pending trade using the fetched order map
        for trade in pending_trades:
            order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
            if not order_id:
                continue

            last_order = order_status_map.get(order_id)
            if not last_order:
                continue

            status = last_order.get("status")

            # ---------------- PENDING_ENTRY handling ----------------
            if trade.status == "PENDING_ENTRY":
                if status == "COMPLETE":
                    filled_qty = last_order.get("filled_quantity", 0)
                    if filled_qty > 0:
                        # Convert to OPEN: set entry price, adjust quantity and calculate target
                        trade.status = "OPEN"
                        trade.entry_price = last_order.get("average_price")
                        trade.quantity = min(trade.quantity, filled_qty)

                        # Compute risk and target: target = entry + (R * risk)
                        risk_per_share = trade.entry_price - trade.low_water_mark
                        new_target = trade.entry_price + (RISK_REWARD_RATIO * risk_per_share)
                        trade.high_water_mark = new_target
                        trade.save(update_fields=["status", "entry_price", "quantity", "high_water_mark"])

                        # Local cache and cleanup
                        self.open_trades[trade.id] = trade
                        redis_client.srem(self.monitored_symbols_key, trade.symbol)
                        logger.info("ALGO (%s): ENTRY reconciled to OPEN for %s.", self.account.user.username, trade.symbol)
                    else:
                        # Zero fill -> treat as failed placement and rollback
                        self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but zero fill")
                elif status in ["REJECTED", "CANCELLED", "FAILED"]:
                    self._handle_failed_placement(trade, trade.transaction_type, reason=f"Entry order {status}")

            # ---------------- PENDING_EXIT handling ----------------
            elif trade.status == "PENDING_EXIT":
                if status == "COMPLETE":
                    filled_qty = last_order.get("filled_quantity", 0)
                    if filled_qty > 0:
                        # Close the trade and compute P&L
                        trade.status = "CLOSED"
                        trade.exit_price = last_order.get("average_price")
                        trade.exit_time = timezone.now()
                        if trade.transaction_type == "BUY":
                            pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                        else:
                            pnl = (trade.entry_price - trade.exit_price) * trade.quantity
                        trade.pnl = pnl
                        trade.save()

                        # Update realized daily P&L in Redis and local caches
                        redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                        self.open_trades.pop(trade.id, None)
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.delete(f"exit_lock_{trade.id}")
                        logger.info("ALGO (%s): EXIT reconciled to CLOSED for %s. PNL: %.2f", self.account.user.username, trade.symbol, pnl)
                    else:
                        # EXIT completed with 0 fill -> revert to OPEN
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.delete(f"exit_lock_{trade.id}")
                        logger.warning("ALGO (%s): EXIT order completed with 0 fill. Reverted %s to OPEN.", self.account.user.username, trade.symbol)
                elif status in ["REJECTED", "CANCELLED", "FAILED"]:
                    # EXIT failed -> revert to OPEN so monitor loop can retry later
                    trade.status = "OPEN"
                    trade.exit_order_id = None
                    trade.save()
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    redis_client.delete(f"exit_lock_{trade.id}")
                    logger.warning("ALGO (%s): EXIT order %s. Reverted %s to OPEN.", self.account.user.username, status, trade.symbol)

    # -------------------- Monitoring & Risk exits -----------------------
    def monitor_trades(self) -> None:
        """Runs a fast pass over open trades and triggers risk-based exits.

        This function reads LTP from a Redis "live_ohlc_data" JSON snapshot and
        computes unrealized P&L across the book. It calls monitor_risk_based_exit
        for each open trade which may place an exit order if conditions meet.
        """
        try:
            open_trades = list(self.open_trades.values())
            if not open_trades:
                return

            live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
            if not live_ohlc:
                return

            unrealized_pnl = 0.0
            exiting_ids = self._get_redis_set(self.exiting_trades_key)

            for trade in open_trades:
                stock_snapshot = live_ohlc.get(trade.symbol)
                ltp = stock_snapshot.get("ltp") if stock_snapshot else trade.entry_price
                ltp = float(ltp) if ltp is not None else trade.entry_price

                if trade.transaction_type == "BUY":
                    pnl = (ltp - trade.entry_price) * trade.quantity
                else:
                    pnl = (trade.entry_price - ltp) * trade.quantity
                unrealized_pnl += pnl

                # If trade already has an exit in-flight, skip
                if str(trade.id) in exiting_ids:
                    continue

                if stock_snapshot:
                    self.monitor_risk_based_exit(trade, ltp)

            # Evaluate overall daily P&L exit conditions
            self._check_pnl_exit_conditions(unrealized_pnl)

        except Exception as exc:
            logger.error("ALGO (%s): Error in monitor_trades: %s", self.account.user.username, exc)

    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        """Check account level net-P&L (realized + unrealized - broker charges)
        and trigger a forced exit of all positions if daily targets/stoploss is hit.
        """
        if not self.account.pnl_exit_enabled:
            return

        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
        total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
        net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

        profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100.0)
        stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100.0)

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = (f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})")
            logger.warning("ALGO (%s): P&L EXIT TRIGGERED! Reason: %s. Net P&L: %.2f", self.account.user.username, reason, net_pnl)

            redis_client.sadd(self.limit_reached_key, "TOTAL")
            # Force-exit all open trades
            for t in list(self.open_trades.values()):
                try:
                    self.exit_trade(t, reason)
                except Exception as exc:
                    logger.error("ALGO (%s): Failed to force exit %s: %s", self.account.user.username, t.symbol, exc)

    def monitor_risk_based_exit(self, trade: AlgoTrade, ltp: float) -> None:
        """Per-trade risk management logic that decides TSL arming, target and SL exits.

        Behaviour summary (BUY case):
          - risk_per_share = entry_price - initial_sl
          - when price reaches entry + 1.25 * risk_per_share -> move SL to entry (break-even)
          - if price reaches high_water_mark (target) -> exit
          - if price reaches current SL -> exit

        For SELL trades the logic is symmetrical.
        """
        try:
            entry = trade.entry_price
            initial_sl = trade.low_water_mark
            final_target = trade.high_water_mark

            # index_high_water_mark is used like a boolean to mark TSL armed
            is_tsl_armed = bool(getattr(trade, "index_high_water_mark", False))
            current_sl = getattr(trade, "index_low_water_mark", initial_sl)

            if trade.transaction_type == "BUY":
                risk_per_share = entry - initial_sl
                tsl_trigger_price = entry + (TSL_TRIGGER_RATIO * risk_per_share)
                is_loss = ltp <= current_sl
                is_target = ltp >= final_target
            else:
                risk_per_share = initial_sl - entry
                tsl_trigger_price = entry - (TSL_TRIGGER_RATIO * risk_per_share)
                is_loss = ltp >= current_sl
                is_target = ltp <= final_target

            if risk_per_share <= 0:
                # Invalid risk; force exit to be safe
                self.exit_trade(trade, "Invalid Risk (Forced Exit)")
                return

            # TSL arming: move SL to entry when the TSL trigger is met
            if not is_tsl_armed:
                trigger_met = (trade.transaction_type == "BUY" and ltp >= tsl_trigger_price) or (
                    trade.transaction_type == "SELL" and ltp <= tsl_trigger_price)
                if trigger_met:
                    new_sl = entry
                    with transaction.atomic():
                        tr = AlgoTrade.objects.select_for_update().get(id=trade.id)
                        tr.index_high_water_mark = True
                        tr.index_low_water_mark = new_sl
                        tr.save(update_fields=["index_high_water_mark", "index_low_water_mark"])
                        # update local cache reference
                        self.open_trades[trade.id] = tr
                        logger.info("ALGO (%s): TSL ARMED to cost for %s. SL -> %.2f", self.account.user.username, trade.symbol, new_sl)
                    current_sl = new_sl

            # Exit decisions
            if is_target:
                self.exit_trade(trade, "R:R Target Hit (2.5R)")
            elif is_loss:
                self.exit_trade(trade, "Stop Loss Hit (Risk-Based)")

        except Exception as exc:
            logger.error("ALGO (%s): Error in monitor_risk_based_exit for %s: %s", self.account.user.username, trade.symbol, exc)

    # -------------------- Execute exits --------------------------------
    def _force_square_off_all(self) -> bool:
        """If user's trading end time has passed, force square-off for the day.

        Returns True if we attempted/finished the square-off, False otherwise.
        """
        now = datetime.now(IST)
        square_off_time = getattr(self.account, "trading_end_time", None)
        if not square_off_time or now.time() < square_off_time:
            return False

        # Ensure we only do this once per day
        today_key = f"square_off_done:{self.account.id}:{now.date().isoformat()}"
        if redis_client.exists(today_key):
            return False

        logger.warning("ALGO (%s): Trading end time reached -- forcing square-off of open positions.", self.account.user.username)
        redis_client.set(today_key, "1", ex=86400)

        open_positions = [t for t in self.open_trades.values() if t.status == "OPEN"]
        if not open_positions:
            return True

        for i, trade in enumerate(open_positions):
            if i > 0:
                # simple throttling between orders
                time.sleep(0.1)
            try:
                self.exit_trade(trade, reason=f"Forced Square-Off at {square_off_time}")
            except Exception as exc:
                logger.error("ALGO (%s): Failed to place exit for %s: %s", self.account.user.username, trade.symbol, exc)
        return True

    def _square_off_done_today(self) -> bool:
        today = datetime.now(IST).date().isoformat()
        return bool(redis_client.exists(f"square_off_done:{self.account.id}:{today}"))

    def exit_trade(self, trade: AlgoTrade, reason: str = "") -> None:
        """Convenience wrapper to place a market exit order for a trade.

        We use a Redis-based lock (exit_lock_{trade.id}) to make sure multiple
        callers do not try to exit the same trade concurrently.
        """
        lock_key = f"exit_lock_{trade.id}"
        if not redis_client.set(lock_key, "locked", nx=True, ex=60):
            # Someone else is already handling exit
            logger.debug("ALGO (%s): Exit lock present for %s, skipping.", self.account.user.username, trade.symbol)
            return

        try:
            redis_client.sadd(self.exiting_trades_key, trade.id)
            exit_tx = "SELL" if trade.transaction_type == "BUY" else "BUY"

            with transaction.atomic():
                tr = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if tr.status != "OPEN":
                    logger.warning("ALGO (%s): Skipping exit for %s. Status is %s", self.account.user.username, trade.symbol, tr.status)
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    redis_client.delete(lock_key)
                    return

                # Place immediate market order to exit
                order_resp = self._place_market_entry_order( # Use market order place function
                    tradingsymbol=trade.symbol,
                    quantity=trade.quantity,
                    transaction_type=exit_tx,
                    order_type=self.kite.ORDER_TYPE_MARKET,
                    exchange=self.kite.EXCHANGE_NSE,
                    variety=self.kite.VARIETY_REGULAR,
                    product=self.kite.PRODUCT_MIS,
                )

                tr.status = "PENDING_EXIT"
                tr.exit_order_id = order_resp["order_id"]
                tr.save()
                logger.info("ALGO (%s): EXIT PLACED for %s (%s). Order ID: %s", self.account.user.username, trade.symbol, reason, order_resp["order_id"])

        except AlgoTrade.DoesNotExist:
            logger.error("ALGO (%s): Trade ID %s not found in DB for exit.", self.account.user.username, trade.id)
            self.open_trades.pop(trade.id, None)
            redis_client.delete(lock_key)
        except TokenException as exc:
            # Token problems: mark thread as stopped and surface the error
            logger.critical("ALGO (%s): TOKEN EXPIRED while placing exit: %s", self.account.user.username, exc)
            self.is_running = False
            redis_client.delete(lock_key)
        except Exception as exc:
            logger.exception("ALGO (%s): Failed EXIT for %s: %s", self.account.user.username, trade.symbol, exc)
            redis_client.srem(self.exiting_trades_key, trade.id)
            redis_client.delete(lock_key)

    @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs) -> Dict[str, Any]:
        """A generic retry wrapper for kite.place_order for exit logic."""
        # Note: This is a utility function not directly related to the SL-M removal,
        # but needed by exit_trade. It is kept as a generic market/limit order
        # placement helper, but for consistency in this flow, MARKET is used.
        resp = self.kite.place_order(**kwargs)
        if isinstance(resp, dict) and resp.get("order_id"):
            return resp
        raise GeneralException("Order placement succeeded but order_id was not returned")

    # -------------------- Stream consumer thread -----------------------
    def _subscribe_candles_stream(self) -> None:
        """Background thread that consumes the durable candle stream using XREAD.

        This thread blocks waiting for new messages and calls _process_streamed_candle
        for each incoming candle payload.
        """
        if not self.is_running:
            return

        logger.info("ALGO: Starting Stream listener for %s from ID %s", CANDLE_STREAM_KEY, self.last_stream_id)

        while self.is_running:
            try:
                # XREAD with a small block to be responsive while not burning CPU
                messages = redis_client.xread({CANDLE_STREAM_KEY: self.last_stream_id}, count=100, block=200)
                if not messages:
                    continue

                for stream_key, entries in messages:
                    for msg_id, data in entries:
                        # Keep track of last processed ID so we resume correctly
                        self.last_stream_id = msg_id.decode() if isinstance(msg_id, bytes) else str(msg_id)
                        raw = data.get(b"data") if isinstance(data, dict) else data.get("data")
                        if not raw:
                            continue
                        payload_json = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
                        payload = json.loads(payload_json)
                        # Process the candle synchronously here (fast, non-blocking)
                        self._process_streamed_candle(payload)

            except Exception:
                logger.exception("ALGO: Error processing Redis Stream message for legacy client. Retrying read...")

    # -------------------- Public run loop --------------------------------
    def run(self) -> None:
        """Main thread entrypoint for the client. This launches the stream
        consumer thread and runs a periodic loop that refreshes settings,
        reconciles pending orders and monitors open trades.
        """
        if not self.is_running:
            return

        logger.info("ALGO: Starting trading thread for user %s", self.account.user.username)

        # Launch the stream consumer as a daemon thread
        threading.Thread(target=self._subscribe_candles_stream, daemon=True, name=f"algo_candle_stream_{self.account.id}").start()

        try:
            while self.is_running:
                now_ts = time.time()

                # Daily housekeeping
                self.daily_reset()

                # Periodically refresh account settings from DB
                if now_ts - self.last_settings_refresh_time > 60:
                    self.account.refresh_from_db()
                    self.last_settings_refresh_time = now_ts

                # Reconcile pending orders on interval
                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts

                # Only process check_for_breakouts when trading window is open
                if is_trading_window_open(self.account):
                    circuit_limits = self._get_redis_json("circuit_limits", {})
                    today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
                    limit_flags = self._get_redis_set(self.limit_reached_key)
                    # No-op for legacy client; stream handles mains
                    self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)

                # Force square-off if past user configured end time
                self._force_square_off_all()

                # Run monitoring logic
                self.monitor_trades()

                time.sleep(getattr(settings, "ALGO_LOOP_INTERVAL", 0.1))

            except Account.DoesNotExist:
                logger.error("ALGO (%s): Account no longer exists. Stopping thread.", self.account.user.username)
                self.is_running = False
            except Exception as exc:
                logger.critical("ALGO (%s): UNHANDLED CRITICAL ERROR in run loop: %s. THREAD STOPPING.", self.account.user.username, exc, exc_info=True)
                self.is_running = False

        logger.info("ALGO: Stopping trading thread for user %s", self.account.user.username)


# --------------------------- Management Command ---------------------------
class Command(BaseCommand):
    help = "Starts the Multi-Tenant, Multi-Strategy Algotrading Engine"

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

        # Ensure instrument cache exists (options engine needs it)
        if not redis_client or not redis_client.exists("nfo_instrument_cache"):
            self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
            try:
                from trading.websockets import cache_instruments_for_day
                cache_instruments_for_day()
                self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
            except Exception as exc:
                self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {exc}"))
                self.stdout.write(self.style.ERROR("The Options Trading Engine will not be able to start any clients."))

        # Install signal handlers for graceful shutdown
        def signal_handler(sig, frame):
            self.stdout.write(self.style.WARNING("Shutdown signal received. Stopping threads gracefully..."))
            shutdown_event.set()

        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

        max_workers = getattr(settings, "CLIENT_POOL_MAX_WORKERS", 100)
        client_check_interval = getattr(settings, "CLIENT_CHECK_INTERVAL", 60)

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            while not shutdown_event.is_set():
                self.stdout.write("Checking for active algo clients...")
                try:
                    # -------------------- CASH legacy clients --------------------
                    with master_lock:
                        potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
                        active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        active_account_ids = {acc.id for acc in active_accounts}

                        # Stop threads that are no longer active
                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids or not client_data["instance"].is_running:
                                self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
                                client_data["instance"].is_running = False
                                del running_client_threads[account_id]

                        clients_to_launch: List[TradingClient] = []
                        for account in active_accounts:
                            if account.id not in running_client_threads:
                                try:
                                    self.stdout.write(f"Initializing CASH client for {account.user.username}...")
                                    client_instance = TradingClient(account)
                                    if client_instance.is_running:
                                        clients_to_launch.append(client_instance)
                                    else:
                                        self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
                                except Exception as exc:
                                    logger.error("Failed to initialize CASH client for account %s: %s", account.id, exc, exc_info=True)

                        for client_instance in clients_to_launch:
                            self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

                    # -------------------- BREAKOUT CASH (long) --------------------
                    with master_breakout_cash_lock:
                        potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
                        active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
                        active_cb_ids = {acc.id for acc in active_cb_accounts}

                        for account_id, client_data in list(running_breakout_cash_threads.items()):
                            if account_id not in active_cb_ids or not client_data["instance"].running:
                                self.stdout.write(f"Stopping BREAKOUT CASH thread for deactivated account {account_id}...")
                                client_data["instance"].running = False
                                del running_breakout_cash_threads[account_id]

                        cb_clients_to_launch = []
                        for account in active_cb_accounts:
                            if account.id not in running_breakout_cash_threads:
                                try:
                                    self.stdout.write(f"Initializing BREAKOUT CASH client (Long) for {account.user.username}...")
                                    client_instance = CashBreakoutClient(account)
                                    if getattr(client_instance, "running", False):
                                        cb_clients_to_launch.append(client_instance)
                                    else:
                                        self.stdout.write(self.style.WARNING(f"Skipping BREAKOUT CASH thread for {account.user.username} due to initialization issue."))
                                except Exception as exc:
                                    logger.error("Failed to initialize BREAKOUT CASH client for account %s: %s", account.id, exc, exc_info=True)

                        for client_instance in cb_clients_to_launch:
                            self.stdout.write(f"Submitting BREAKOUT CASH thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_breakout_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

                    # -------------------- BREAKDOWN CASH (short) --------------------
                    with master_breakdown_cash_lock:
                        potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
                        active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
                        active_cbd_ids = {acc.id for acc in active_cbd_accounts}

                        for account_id, client_data in list(running_breakdown_cash_threads.items()):
                            if account_id not in active_cbd_ids or not client_data["instance"].running:
                                self.stdout.write(f"Stopping BREAKDOWN CASH thread for deactivated account {account_id}...")
                                client_data["instance"].running = False
                                del running_breakdown_cash_threads[account_id]

                        cbd_clients_to_launch = []
                        for account in active_cbd_accounts:
                            if account.id not in running_breakdown_cash_threads:
                                try:
                                    self.stdout.write(f"Initializing BREAKDOWN CASH client (Short) for {account.user.username}...")
                                    client_instance = CashBreakdownClient(account)
                                    if getattr(client_instance, "running", False):
                                        cbd_clients_to_launch.append(client_instance)
                                    else:
                                        self.stdout.write(self.style.WARNING(f"Skipping BREAKDOWN CASH thread for {account.user.username} due to initialization issue."))
                                except Exception as exc:
                                    logger.error("Failed to initialize BREAKDOWN CASH client for account %s: %s", account.id, exc, exc_info=True)

                        for client_instance in cbd_clients_to_launch:
                            self.stdout.write(f"Submitting BREAKDOWN CASH thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_breakdown_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

                    # -------------------- RETEST clients --------------------
                    with master_retest_lock:
                        potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
                        active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
                        active_retest_ids = {acc.id for acc in active_retest_accounts}

                        for account_id, client_data in list(running_retest_client_threads.items()):
                            if account_id not in active_retest_ids or not client_data["instance"].is_running:
                                self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
                                client_data["instance"].is_running = False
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
                                except Exception as exc:
                                    logger.error("Failed to initialize RETEST client for account %s: %s", account.id, exc, exc_info=True)

                        for client_instance in retest_clients_to_launch:
                            self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_retest_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

                    # -------------------- OPTIONS clients --------------------
                    with master_option_lock:
                        potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
                        active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                        active_option_ids = {acc.id for acc in active_option_accounts}

                        for account_id, client_data in list(running_option_client_threads.items()):
                            if account_id not in active_option_ids or not client_data["instance"].is_running:
                                self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
                                client_data["instance"].is_running = False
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
                                except Exception as exc:
                                    logger.error("Failed to initialize OPTIONS client for account %s: %s", account.id, exc, exc_info=True)

                        for client_instance in option_clients_to_launch:
                            self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_option_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

                    # Summary status
                    self.stdout.write(
                        f"Currently managing {len(running_client_threads)} cash (legacy), {len(running_breakout_cash_threads)} breakout cash, "
                        f"{len(running_breakdown_cash_threads)} breakdown cash, {len(running_retest_client_threads)} retest, {len(running_option_client_threads)} option clients."
                    )

                except Exception as exc:
                    logger.error("ALGO: Error in main client management loop: %s", exc, exc_info=True)

                # Wait or exit if shutdown requested
                shutdown_event.wait(timeout=client_check_interval)

            # Shutdown flow: mark all clients to stop
            self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))

            for client_data in running_client_threads.values():
                client_data["instance"].is_running = False
            for client_data in running_breakout_cash_threads.values():
                client_data["instance"].running = False
            for client_data in running_breakdown_cash_threads.values():
                client_data["instance"].running = False
            for client_data in running_retest_client_threads.values():
                client_data["instance"].is_running = False
            for client_data in running_option_client_threads.values():
                client_data["instance"].is_running = False

            self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

