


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
# # REMOVED: RetestBreakoutClient import
# from trading.websockets import cache_instruments_for_day
# from trading.nifty_straddle_client import NiftyStraddleClient  # or where you placed the class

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
# # REMOVED: running_retest_client_threads and master_retest_lock
# shutdown_event = threading.Event()

# # --- Reconciliation Settings ---
# # Max API calls per second for order history retrieval. 
# API_CALL_LIMIT_PER_SECOND = 10
# RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND
# # Frequency to run the full reconciliation sweep (e.g., check all pending trades every 5 seconds)
# RECONCILIATION_INTERVAL_SECONDS = 3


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
#     This version relies exclusively on periodic API checks for order reconciliation and 
#     uses Redis for all live market data (LTP/OHLC) lookups.
#     """
#     def __init__(self, account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.lock = threading.Lock()
#         self.is_running = True
#         self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)
#         # --- Redis Keys ---
#         today_in_india = datetime.now(IST).date()
#         # REMOVED client-specific watchlist keys (using global movers directly now)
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
#         # --- New Attributes for Throttling ---
#         self.last_reconcile_time = time.time()
        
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
#         """
#         Loads any trades marked as 'OPEN', 'PENDING_ENTRY', or 'PENDING_EXIT' 
#         from the DB into memory on startup for reconciliation.
#         """
#         try:
#             open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'])
#             for trade in open_trades_in_db:
#                 self.open_trades[trade.id] = trade
#             if open_trades_in_db.exists():
#                 logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open/pending trades from DB.")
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
#                     # Removed watchlist keys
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
    
   
#     def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
#         """
#         Checks for breakout conditions by directly reading from global Redis movers list
#         and applying all filters. (Simplified entry logic.)
#         """
#         try:
#             if 'TOTAL' in limit_flags:
#                 return

#             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
#             if not live_ohlc_data:
#                 return  # Exit early if no live data is available

#             now_time = datetime.now(IST).time()
#             currently_monitored = self._get_redis_set(self.monitored_symbols_key)

#             LONG_PCT_THRESHOLD = 0.002    # 0.2%
#             SHORT_PCT_THRESHOLD = -0.002  # -0.2%
            
#             # --- Helper to apply all filters and return candidates ---
#             def get_candidates(movers_key, threshold, top_n, sector_key, is_long):
#                 raw_movers = self._get_redis_json(movers_key, [])
#                 logger.info(f"ALGO ({self.account.user.username}): Fetched {len(raw_movers)} raw movers from {movers_key}. Threshold: {threshold}, Top N: {top_n}")
                
#                 # Log top 5 raw movers for debugging
#                 if raw_movers:
#                     top_raw = sorted(raw_movers, key=lambda x: x.get('change', 0), reverse=is_long)[:5]
#                     for mover in top_raw:
#                         logger.debug(f"ALGO ({self.account.user.username}): Top raw {movers_key}: {mover.get('symbol')} change={mover.get('change', 0):.4f}")
                
#                 candidates = []
                
#                 # 1. Filter by configured change threshold
#                 if is_long:
#                     candidates = [g for g in raw_movers if g.get('change', 0) <= threshold][:top_n]
#                 else:
#                     candidates = [l for l in raw_movers if l.get('change', 0) >= threshold][:top_n]
                    
#                 logger.info(f"ALGO ({self.account.user.username}): After change threshold filter, {len(candidates)} candidates from {movers_key}")
                
#                 # Log filtered candidates
#                 for cand in candidates:
#                     logger.debug(f"ALGO ({self.account.user.username}): Filtered candidate from {movers_key}: {cand.get('symbol')} change={cand.get('change', 0):.4f} sector={cand.get('sector', 'N/A')}")
                
#                 # 2. Apply Sharia Filter
#                 if self.account.use_sharia_compliant_stocks:
#                     original_count = len(candidates)
#                     candidates = [c for c in candidates if c['symbol'] in self.sharia_stocks]
#                     logger.info(f"ALGO ({self.account.user.username}): After Sharia filter, {len(candidates)}/{original_count} candidates remain")
                
#                 # 3. Apply Sector Filter (only if time <= 9:16 AM)
#                 apply_sector_filter = now_time <= dt_time(15, 30)
#                 if self.account.use_sector_filter and apply_sector_filter:
#                     sectors = self._get_redis_json(sector_key, [])
#                     allowed_sector_names = {s['symbol'] for s in sectors[:self.account.top_n_sectors]}
#                     original_count = len(candidates)
#                     candidates = [c for c in candidates if c.get('sector') in allowed_sector_names]
#                     logger.info(f"ALGO ({self.account.user.username}): After sector filter (allowed: {len(allowed_sector_names)} sectors), {len(candidates)}/{original_count} candidates remain")
#                 elif self.account.use_sector_filter and not apply_sector_filter:
#                     logger.info(f"ALGO ({self.account.user.username}): Skipping sector filter as time > 9:16 AM. Proceeding with {len(candidates)} candidates.")
                    
#                 return candidates

#             # --- Process Long Entries ---
#             if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
#                 logger.info(f"ALGO ({self.account.user.username}): Checking for LONG breakouts. Entry time: {now_time}")
#                 buy_candidates = get_candidates(
#                     'top_gainers', self.account.gainer_change_threshold, self.account.top_n_candidates, 'top_sectors', True
#                 )
                
#                 logger.info(f"ALGO ({self.account.user.username}): Evaluating {len(buy_candidates)} BUY candidates")
                
#                 for stock_data in buy_candidates:
#                     symbol = stock_data.get('symbol')
#                     if symbol in today_traded_symbols or symbol in currently_monitored:
#                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (already traded or monitored)")
#                         continue
                    
#                     stock_data_live = live_ohlc_data.get(symbol)
#                     if not stock_data_live: 
#                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (no live OHLC data)")
#                         continue

#                     ltp = stock_data_live.get('ltp', 0)
#                     open_price = stock_data_live.get('open', 0)
#                     is_breakout = ltp >= stock_data_live.get('high', float('inf')) 
#                     is_open_low = open_price > 0 and open_price == stock_data_live.get('low')
#                     volume = stock_data_live.get('volume', 0)

#                     pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
#                     meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)

#                     pct_str = f"{pct_move_from_open:.4f}" if pct_move_from_open is not None else 'N/A'

#                     logger.info(
#                         f"ALGO ({self.account.user.username}): Checking BUY breakout for {symbol}: "
#                         f"open={open_price:.2f}, high={stock_data_live.get('high', 0):.2f}, low={stock_data_live.get('low', 0):.2f}, "
#                         f"ltp={ltp:.2f}, volume={volume}, pct_from_open={pct_str}, "
#                         f"is_breakout={is_breakout}, is_open_low={is_open_low}, meets_pct={meets_pct_condition}"
#                     )

#                     # Volatility check (only before 9:20 AM)
#                     volatility_mapping = getattr(settings, 'VOLATILITY_STOCK_MAPPING', {})
#                     stock_volatility = volatility_mapping.get(symbol, 0)
#                     volatility_threshold = getattr(self.account, 'volatility_threshold', 0)
#                     meets_volatility_condition = True  # Default to True (ignore after 9:20 AM)
#                     if now_time <= dt_time(9, 17):
#                         meets_volatility_condition = stock_volatility > volatility_threshold
#                         logger.debug(f"ALGO ({self.account.user.username}): Volatility check for {symbol}: {stock_volatility} > {volatility_threshold} = {meets_volatility_condition}")

#                     # LTP price range check
#                     meets_price_condition = self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range
#                     if not meets_price_condition:
#                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}])")
#                         continue

#                     if is_breakout and is_open_low and volume > 2500 and meets_pct_condition and meets_volatility_condition and meets_price_condition:
#                         logger.info(
#                             f"ALGO ({self.account.user.username}): BUY for {symbol} triggered. "
#                             f"open={open_price}, high={stock_data_live.get('high')}, low={stock_data_live.get('low')}, ltp={ltp}, "
#                             f"volatility={stock_volatility} > threshold={volatility_threshold if now_time <= dt_time(9, 20) else 'N/A'}"
#                         )
#                         limits = circuit_limits.get(symbol)
#                         if limits and ltp >= limits.get('upper', float('inf')):
#                             logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
#                             continue
                        
#                         # Additional index checks
#                         index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
#                         ignore_index_criteria = now_time > dt_time(15, 20)
#                         meets_index_conditions = True
#                         if index_symbol and not ignore_index_criteria:
#                             index_data = live_ohlc_data.get(index_symbol)
#                             if index_data:
#                                 index_daily_change = index_data.get('change', 0)
#                                 index_open = index_data.get('open', 0)
#                                 index_ltp = index_data.get('ltp', 0)
#                                 index_intraday_pct = ((index_ltp - index_open) / index_open * 100) if index_open > 0 else 0
#                                 if index_daily_change <= 0 or index_intraday_pct < 0.15:
#                                     meets_index_conditions = False
#                                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} due to index conditions not met (daily_change={index_daily_change}, intraday_pct={index_intraday_pct}).")
#                             else:
#                                 logger.debug(f"ALGO ({self.account.user.username}): No index data for {index_symbol}. Proceeding without index check.")
                        
#                         if not meets_index_conditions:
#                             continue
                        
#                         if redis_client.sadd(self.monitored_symbols_key, symbol):
#                             if self.check_and_increment_trade_count('BUY'):
#                                 self.place_algo_trade(symbol, ltp, 'BUY')
#                             else:
#                                 logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
#                                 redis_client.sadd(self.limit_reached_key, 'BUY')
#                                 self._check_total_limit()
#                                 redis_client.srem(self.monitored_symbols_key, symbol)
#                             # Do not remove from traded_symbols_key on failure here, only inside the rollback
#                         else:
#                             logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
#                     else:
#                         volatility_msg = f"volatility={stock_volatility} <= threshold={volatility_threshold}" if not meets_volatility_condition and now_time <= dt_time(9, 20) else ""
#                         price_msg = f"LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}]" if not meets_price_condition else ""
#                         logger.debug(f"ALGO ({self.account.user.username}): {symbol} did not meet BUY breakout conditions {volatility_msg} {price_msg}")

#             # --- Process Short Entries ---
#             if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
#                 logger.info(f"ALGO ({self.account.user.username}): Checking for SHORT breakouts. Entry time: {now_time}")
#                 sell_candidates = get_candidates(
#                     'top_losers', self.account.loser_change_threshold, self.account.top_n_candidates, 'bottom_sectors', False
#                 )

#                 logger.info(f"ALGO ({self.account.user.username}): Evaluating {len(sell_candidates)} SELL candidates")

#                 for stock_data in sell_candidates:
#                     symbol = stock_data.get('symbol')
#                     if symbol in today_traded_symbols or symbol in currently_monitored:
#                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (already traded or monitored)")
#                         continue
                    
#                     stock_data_live = live_ohlc_data.get(symbol)
#                     if not stock_data_live: 
#                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (no live OHLC data)")
#                         continue

#                     ltp = stock_data_live.get('ltp', 0)
#                     open_price = stock_data_live.get('open', 0)
#                     is_breakdown = ltp <= stock_data_live.get('low', -float('inf'))
#                     is_open_high = open_price > 0 and open_price == stock_data_live.get('high')
#                     volume = stock_data_live.get('volume', 0)

#                     pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
#                     meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)

#                     pct_str = f"{pct_move_from_open:.4f}" if pct_move_from_open is not None else 'N/A'

#                     logger.info(
#                         f"ALGO ({self.account.user.username}): Checking SELL breakdown for {symbol}: "
#                         f"open={open_price:.2f}, high={stock_data_live.get('high', 0):.2f}, low={stock_data_live.get('low', 0):.2f}, "
#                         f"ltp={ltp:.2f}, volume={volume}, pct_from_open={pct_str}, "
#                         f"is_breakdown={is_breakdown}, is_open_high={is_open_high}, meets_pct={meets_pct_condition}"
#                     )

#                     # FNO stock check for short trades (only before 9:20 AM)
#                     simulation_fno_stocks = getattr(settings, 'SIMULATION_FNO_PROB_STOCKS', set())
#                     meets_fno_condition = True  # Default to True (ignore after 9:20 AM)
#                     if now_time <= dt_time(9, 17):
#                         meets_fno_condition = symbol in simulation_fno_stocks
#                         logger.debug(f"ALGO ({self.account.user.username}): FNO check for {symbol}: {'In FNO list' if meets_fno_condition else 'Not in FNO list'}")

#                     # Volatility check (only before 9:20 AM)
#                     volatility_mapping = getattr(settings, 'VOLATILITY_STOCK_MAPPING', {})
#                     stock_volatility = volatility_mapping.get(symbol, 0)
#                     volatility_threshold = getattr(self.account, 'volatility_threshold', 0)
#                     meets_volatility_condition = True  # Default to True (ignore after 9:20 AM)
#                     if now_time <= dt_time(9, 17):
#                         meets_volatility_condition = stock_volatility > volatility_threshold
#                         logger.debug(f"ALGO ({self.account.user.username}): Volatility check for {symbol}: {stock_volatility} > {volatility_threshold} = {meets_volatility_condition}")

#                     # LTP price range check
#                     meets_price_condition = self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range
#                     if not meets_price_condition:
#                         logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}])")
#                         continue

#                     if is_breakdown and is_open_high and volume > 2500 and meets_pct_condition and meets_volatility_condition and meets_price_condition and meets_fno_condition:
#                         limits = circuit_limits.get(symbol)
#                         if limits and ltp <= limits.get('lower', -float('inf')):
#                             logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
#                             continue

#                         # Additional index checks
#                         index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
#                         ignore_index_criteria = now_time > dt_time(15, 20)
#                         meets_index_conditions = True
#                         if index_symbol and not ignore_index_criteria:
#                             index_data = live_ohlc_data.get(index_symbol)
#                             if index_data:
#                                 index_daily_change = index_data.get('change', 0)
#                                 index_open = index_data.get('open', 0)
#                                 index_ltp = index_data.get('ltp', 0)
#                                 index_intraday_pct = ((index_ltp - index_open) / index_open * 100) if index_open > 0 else 0
#                                 if index_daily_change >= 0 or index_intraday_pct > -0.15:
#                                     meets_index_conditions = False
#                                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} due to index conditions not met (daily_change={index_daily_change}, intraday_pct={index_intraday_pct}).")
#                             else:
#                                 logger.debug(f"ALGO ({self.account.user.username}): No index data for {index_symbol}. Proceeding without index check.")
                        
#                         if not meets_index_conditions:
#                             continue
                        
#                         if redis_client.sadd(self.monitored_symbols_key, symbol):
#                             if self.check_and_increment_trade_count('SELL'):
#                                 self.place_algo_trade(symbol, ltp, 'SELL')
#                             else:
#                                 logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached.")
#                                 redis_client.sadd(self.limit_reached_key, 'SELL')
#                                 self._check_total_limit()
#                                 redis_client.srem(self.monitored_symbols_key, symbol)
#                         else:
#                             logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
#                     else:
#                         fno_msg = f"Not in SIMULATION_FNO_STOCKS" if not meets_fno_condition and now_time <= dt_time(9, 20) else ""
#                         volatility_msg = f"volatility={stock_volatility} <= threshold={volatility_threshold}" if not meets_volatility_condition and now_time <= dt_time(9, 20) else ""
#                         price_msg = f"LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}]" if not meets_price_condition else ""
#                         logger.debug(f"ALGO ({self.account.user.username}): {symbol} did not meet SELL breakdown conditions {fno_msg} {volatility_msg} {price_msg}")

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
#                         # Using LTP to fetch the index price at the moment of entry
#                         # NOTE: This is one of the remaining acceptable API calls (kite.ltp for entry index price)
#                         quote = self.kite.ltp(full_index_symbol) 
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
#                     # Use get() in case the trade was created but not yet in memory cache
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
#             # Remove the symbol from the monitored set on failure so it can be re-evaluated.
#             if trade and trade.symbol:
#                 redis_client.srem(self.monitored_symbols_key, trade.symbol)

#         except Exception as e:
#             logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

#     @transaction.atomic
#     def reconcile_trades(self):
#         """
#         Periodically reconciles PENDING trades using kite.order_history with a strict
#         rate limit of 10 API calls per second.
#         """
#         pending_trades = AlgoTrade.objects.select_for_update().filter(
#             account=self.account, 
#             status__in=['PENDING_ENTRY', 'PENDING_EXIT']
#         )
        
#         if not pending_trades.exists():
#             return
            
#         logger.info(f"ALGO ({self.account.user.username}): Starting reconciliation sweep for {pending_trades.count()} pending trades.")

#         for trade in pending_trades:
#             order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id
            
#             if not order_id:
#                 logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} status={trade.status} but no order_id found. Setting to FAILED.")
#                 trade.status = 'FAILED'
#                 trade.save()
#                 continue
            
#             try:
#                 # CRITICAL: API Throttling enforced here (0.1s sleep per call).
#                 time.sleep(RECONCILE_SLEEP_PER_CALL) 
                
#                 order_history = self.kite.order_history(order_id)
#                 last_order = order_history[-1] if order_history else {}
                
#                 if trade.status == 'PENDING_ENTRY':
#                     if last_order.get('status') == 'COMPLETE':
#                         filled_quantity = last_order.get('filled_quantity', 0)
#                         if filled_quantity > 0:
#                             trade.status = 'OPEN'
#                             trade.entry_price = last_order['average_price']
#                             trade.quantity = min(trade.quantity, filled_quantity)
#                             trade.high_water_mark = trade.entry_price
#                             trade.low_water_mark = trade.entry_price
#                             if trade.index_at_entry:
#                                 trade.index_high_water_mark = trade.index_at_entry
#                                 trade.index_low_water_mark = trade.index_at_entry
#                             trade.save()
#                             self.open_trades[trade.id] = trade
#                             redis_client.srem(self.monitored_symbols_key, trade.symbol)
#                             logger.info(f"ALGO ({self.account.user.username}): ENTRY reconciled to OPEN for {trade.symbol}.")
#                         else:
#                             self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but filled quantity is zero.")
#                     elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
#                         self._handle_failed_placement(trade, trade.transaction_type, reason=f"Order {last_order.get('status')} on entry.")
                        
#                 elif trade.status == 'PENDING_EXIT':
#                     if last_order.get('status') == 'COMPLETE':
#                         # Check filled quantity, treat 0 fill as failed exit (revert to OPEN)
#                         filled_quantity = last_order.get('filled_quantity', 0)
#                         if filled_quantity > 0:
#                             trade.status = 'CLOSED'
#                             trade.exit_price = last_order['average_price']
#                             trade.exit_time = timezone.now()
#                             pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
#                             trade.pnl = pnl
#                             trade.save()
                            
#                             redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                            
#                             self.open_trades.pop(trade.id, None)
#                             pipe = redis_client.pipeline()
#                             pipe.srem(self.exiting_trades_key, trade.id)
#                             pipe.delete(f"exit_lock_{trade.id}")
#                             pipe.execute()
#                             logger.info(f"ALGO ({self.account.user.username}): EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
#                         else:
#                             # Revert to OPEN since the exit failed/filled zero
#                             trade.status = 'OPEN'
#                             trade.exit_order_id = None
#                             trade.save()
#                             redis_client.srem(self.exiting_trades_key, trade.id)
#                             redis_client.delete(f"exit_lock_{trade.id}")
#                             logger.warning(f"ALGO ({self.account.user.username}): EXIT order completed with 0 fill. Reverted {trade.symbol} to OPEN.")

#                     elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
#                         trade.status = 'OPEN'
#                         trade.exit_order_id = None
#                         trade.save()
#                         redis_client.srem(self.exiting_trades_key, trade.id)
#                         redis_client.delete(f"exit_lock_{trade.id}")
#                         logger.warning(f"ALGO ({self.account.user.username}): EXIT order {last_order.get('status')}. Reverted {trade.symbol} to OPEN.")
                        
#             except TokenException as e:
#                 logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED during reconcile. Stopping thread. {e}")
#                 self.is_running = False
#                 break
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Reconcile error for trade {trade.id}: {e}", exc_info=True)


#     def monitor_trades(self):
#         """Monitors all open trades for exit conditions using efficient Redis data only. 
#             (API calls for LTP are removed here to use only live_ohlc_data)."""
#         try:
#             open_trades_list = list(self.open_trades.values())
#             if not open_trades_list:
#                 return

#             # --- MODIFIED: Fetch live LTP/OHLC data from Redis ---
#             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
#             if not live_ohlc_data:
#                 logger.warning(f"ALGO ({self.account.user.username}): Could not fetch live_ohlc_data from Redis for monitoring.")
#                 return

#             unrealized_pnl = 0
#             exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

#             for trade in open_trades_list:
#                 # 1. Get OHLC and LTP for the stock
#                 stock_data = live_ohlc_data.get(trade.symbol)
#                 ltp = stock_data.get('ltp') if stock_data else trade.entry_price

#                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
#                 unrealized_pnl += pnl

#                 if str(trade.id) in exiting_trade_ids:
#                     continue

#                 if stock_data: # If we have data for the stock, check stock-based exit
#                     # PASSING THE FULL STOCK_DATA DICTIONARY
#                     self.monitor_stock_exit(trade, stock_data)

#                 # 2. Get LTP for the index
#                 if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
#                     index_data = live_ohlc_data.get(trade.index_symbol)
#                     if index_data and index_data.get('ltp'):
#                         self.monitor_index_exit(trade, index_data['ltp'])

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

#     def monitor_stock_exit(self, trade, stock_data):
#         """Checks exit conditions for a single stock trade."""
#         try:
#             stock_ltp = stock_data.get('ltp')
#             day_high = stock_data.get('high')
#             day_low = stock_data.get('low')

#             if trade.transaction_type == 'BUY':
#                 trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
#                 target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
#                 stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
#                 trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_long_percentage / 100)
                
#                 # --- NEW EXIT CONDITION: Day Low Break (for Long Trade) ---
#                 if stock_ltp <= day_low:
#                     self.exit_trade(trade, "Day Low Break (Stock)")
#                     return

#                 if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
#                 elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
#                 elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
#             else: # SELL
#                 trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
#                 target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
#                 stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
#                 trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_short_percentage / 100)

#                 # --- NEW EXIT CONDITION: Day High Break (for Short Trade) ---
#                 if stock_ltp >= day_high:
#                     self.exit_trade(trade, "Day High Break (Stock)")
#                     return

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
#                 trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_long_percentage / 100)

#                 if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
#                 elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
#                 elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
#             else: # SELL
#                 trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
#                 target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
#                 stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
#                 trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_short_percentage / 100)
                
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
#                         logger.warning(f"ALGO ({self.account.user.username}): Skipping exit for {trade.symbol}. Status is already {trade_to_update.status}")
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

#     def _batch_update_watermarks(self):
#         """Efficiently saves all watermark updates to the database in a single batch."""
#         if self.open_trades and time.time() - self.last_watermark_update_time > 3:
#             trades_to_update = [t for t in self.open_trades.values() if t.status == 'OPEN']
#             if not trades_to_update:
#                 return
            
#             try:
#                 AlgoTrade.objects.bulk_update(
#                     trades_to_update, 
#                     ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
#                 )
#                 self.last_watermark_update_time = time.time()
#                 logger.debug(f"ALGO ({self.account.user.username}): Batch updated watermarks.")
#             except Exception as e:
#                 logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}")

#     def run(self):
#         """The main run loop for the client thread."""
#         if not self.is_running: return
#         logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        
#         # Removed: watchlist_thread = threading.Thread(target=self.populate_watchlist, daemon=True)
#         # Removed: watchlist_thread.start()

#         while self.is_running:
#             try:
#                 now_ts = time.time()
#                 self.daily_reset()

#                 if now_ts - self.last_settings_refresh_time > 60:
#                     self.account.refresh_from_db()
#                     self.last_settings_refresh_time = now_ts
                
#                 # --- Throttled API Reconciliation Check (moved outside trading window) ---
#                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
#                     self.reconcile_trades()
#                     self.last_reconcile_time = now_ts

#                 if is_trading_window_open(self.account):
                    
#                     circuit_limits = self._get_redis_json('circuit_limits', {})
#                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
#                     limit_flags = self._get_redis_set(self.limit_reached_key)

#                     self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)

#                 # --- Monitoring and Watermark Updates (moved outside trading window) ---
#                 self.monitor_trades()

#                 if now_ts - self.last_watermark_update_time > 3:
#                     self._batch_update_watermarks()
#                     self.last_watermark_update_time = now_ts
                    
#                 # Small sleep to keep the monitoring loop responsive without burning CPU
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
#                 # Assuming this utility is available in the option engine file
#                 from trading.option_trading_engine import cache_nfo_instruments_for_day
#                 cache_nfo_instruments_for_day()
#                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
#             except Exception as e:
#                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {e}"))
#                 self.stdout.write(self.style.ERROR("The Options Trading Engine will not be able to start any clients."))
        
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
#                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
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
                        
#                     # REMOVED: Retest Breakout Clients management block

#                     self.stdout.write(f"Currently managing {len(running_client_threads)} cash, {len(running_option_client_threads)} option clients.")

#                 except Exception as e:
#                     logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
#                 shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

#             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
#             for client_data in running_client_threads.values():
#                 client_data['instance'].is_running = False
#             for client_data in running_option_client_threads.values():
#                 client_data['instance'].is_running = False
#             # REMOVED: Retest client shutdown loop
                
#             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

# trading/management/commands/run_algotrader.py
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
from trading.retest_breakout_engine import RetestBreakoutClient

from trading.websockets import cache_instruments_for_day
from trading.nifty_straddle_client import NiftyStraddleClient  # or where you placed the class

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
shutdown_event = threading.Event()
running_retest_client_threads = {}    # retest clients
master_retest_lock = threading.Lock()

# --- Reconciliation Settings ---
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND
RECONCILIATION_INTERVAL_SECONDS = 3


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
    This version relies exclusively on periodic API checks for order reconciliation and
    uses Redis for all live market data (LTP/OHLC) lookups.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)
        # --- Redis Keys ---
        today_in_india = datetime.now(IST).date()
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
        self.last_reconcile_time = time.time()

        if not redis_client:
            logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
            return
        elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
            self.is_running = False
            return

        self._load_open_trades_from_db()
        self._sync_trade_counts_from_db()

    def _get_redis_set(self, key):
        try:
            raw_set = redis_client.smembers(key) or set()
            return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
        except redis.RedisError as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
            return set()

    def _get_redis_json(self, key, default=None):
        try:
            raw = redis_client.get(key)
            return json.loads(raw) if raw else default
        except (redis.RedisError, json.JSONDecodeError, TypeError):
            return default

    def _load_open_trades_from_db(self):
        try:
            open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'])
            for trade in open_trades_in_db:
                self.open_trades[trade.id] = trade
            if open_trades_in_db.exists():
                logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open/pending trades from DB.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Could not load open trades from DB: {e}")

    def _sync_trade_counts_from_db(self):
        today_in_india = datetime.now(IST).date()
        self.account.refresh_from_db()

        if self.account.last_trade_date != today_in_india:
            self.account.last_trade_date = today_in_india
            self.account.buy_trades_today = 0
            self.account.sell_trades_today = 0
            self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
            redis_client.delete(self.limit_reached_key)
            redis_client.set(self.daily_pnl_key, 0, ex=86400)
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

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_trade_count(self, trade_type):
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

    # --- NEW: dynamic top_n_sectors based on time window ---
    def get_dynamic_top_n_sectors(self, now_time):
        """
        Returns effective top_n_sectors based on strict minute windows:
         - 09:15:00 <= t < 09:16:00 -> 1
         - 09:16:00 <= t < 09:17:00 -> 2
         - 09:17:00 <= t < 09:18:00 -> 3
        Falls back to account.top_n_sectors if outside windows.
        """
        try:
            if dt_time(9, 15) <= now_time < dt_time(9, 16):
                return 1
            if dt_time(9, 16) <= now_time < dt_time(9, 17):
                return 2
            if dt_time(9, 17) <= now_time < dt_time(9, 18):
                return 3
        except Exception:
            pass
        return max(1, int(getattr(self.account, 'top_n_sectors', 1)))

    # --- NEW: atomic per-index trade count check and increment ---
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_index_trade_count(self, index_symbol):
        """
        Atomically checks and increments daily trade count for the given index (per-account).
        Returns True if allowed, False if limit reached.
        Uses account.index_trade_limit if available, else defaults to 2.
        """
        if not index_symbol:
            return True  # no index -> allow

        today = datetime.now(IST).date().isoformat()
        key = f"index_trade_count:{self.account.id}:{today}:{index_symbol}"
        # max_trades = getattr(self.account, 'index_trade_limit', None)
        # if max_trades is None:
        #     max_trades = 2  # default
        max_trades = 2  # default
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
            logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_index_trade_count: {e}")
            return False

    # --- NEW: decrement index trade count (used on failed placement rollback) ---
    def _decrement_index_trade_count(self, index_symbol):
        if not index_symbol:
            return
        today = datetime.now(IST).date().isoformat()
        key = f"index_trade_count:{self.account.id}:{today}:{index_symbol}"
        try:
            val = redis_client.get(key)
            if val and int(val) > 0:
                redis_client.decr(key)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed to decrement index trade count for {index_symbol}: {e}")

    # def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
    #     """
    #     Checks for breakout conditions by directly reading from global Redis movers list
    #     and applying all filters. (REMOVED open==low for long, open==high for short)
    #     """
    #     try:
    #         if 'TOTAL' in limit_flags:
    #             return
    #         live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
    #         if not live_ohlc_data:
    #             return
    #         now_time = datetime.now(IST).time()
    #         currently_monitored = self._get_redis_set(self.monitored_symbols_key)
    #         LONG_PCT_THRESHOLD = 0.002  # 0.2%
    #         SHORT_PCT_THRESHOLD = -0.002  # -0.2%

    #         def get_candidates(movers_key, threshold, top_n, sector_key, is_long):
    #             raw_movers = self._get_redis_json(movers_key, [])
    #             logger.info(f"ALGO ({self.account.user.username}): Fetched {len(raw_movers)} raw movers from {movers_key}. Threshold: {threshold}, Top N: {top_n}")
    #             if raw_movers:
    #                 top_raw = sorted(raw_movers, key=lambda x: x.get('change', 0), reverse=is_long)[:5]
    #                 for mover in top_raw:
    #                     logger.debug(f"ALGO ({self.account.user.username}): Top raw {movers_key}: {mover.get('symbol')} change={mover.get('change', 0):.4f}")
    #             candidates = []
    #             if is_long:
    #                 candidates = [g for g in raw_movers if g.get('change', 0) <= threshold][:top_n]
    #             else:
    #                 candidates = [l for l in raw_movers if l.get('change', 0) >= threshold][:top_n]
    #             logger.info(f"ALGO ({self.account.user.username}): After change threshold filter, {len(candidates)} candidates from {movers_key}")
    #             for cand in candidates:
    #                 logger.debug(f"ALGO ({self.account.user.username}): Filtered candidate from {movers_key}: {cand.get('symbol')} change={cand.get('change', 0):.4f} sector={cand.get('sector', 'N/A')}")

    #             # Sharia Filter
    #             if self.account.use_sharia_compliant_stocks:
    #                 original_count = len(candidates)
    #                 candidates = [c for c in candidates if c['symbol'] in self.sharia_stocks]
    #                 logger.info(f"ALGO ({self.account.user.username}): After Sharia filter, {len(candidates)}/{original_count} candidates remain")

    #             # Sector Filter (time-aware)
    #             apply_sector_filter = self.account.use_sector_filter
    #             if apply_sector_filter:
    #                 sectors = self._get_redis_json(sector_key, [])
    #                 effective_top_n = self.get_dynamic_top_n_sectors(now_time)
    #                 configured_top_n = max(1, int(getattr(self.account, 'top_n_sectors', effective_top_n)))
    #                 effective_top_n = min(effective_top_n, configured_top_n)
    #                 allowed_sector_names = {s['symbol'] for s in sectors[:effective_top_n]}
    #                 original_count = len(candidates)
    #                 candidates = [c for c in candidates if c.get('sector') in allowed_sector_names]
    #                 logger.info(f"ALGO ({self.account.user.username}): After sector filter (effective_top_n={effective_top_n}), {len(candidates)}/{original_count} candidates remain (allowed: {allowed_sector_names})")
    #             else:
    #                 logger.debug(f"ALGO ({self.account.user.username}): Skipping sector filter because account.use_sector_filter is False.")

    #             return candidates

    #         # --- LONGS ---
    #         if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
    #             logger.info(f"ALGO ({self.account.user.username}): Checking for LONG breakouts. Entry time: {now_time}")
    #             buy_candidates = get_candidates(
    #                 'top_gainers', self.account.gainer_change_threshold, self.account.top_n_candidates, 'top_sectors', True
    #             )
    #             logger.info(f"ALGO ({self.account.user.username}): Evaluating {len(buy_candidates)} BUY candidates")

    #             for stock_data in buy_candidates:
    #                 symbol = stock_data.get('symbol')
    #                 if symbol in today_traded_symbols or symbol in currently_monitored:
    #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (already traded or monitored)")
    #                     continue
    #                 stock_data_live = live_ohlc_data.get(symbol)
    #                 if not stock_data_live:
    #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (no live OHLC data)")
    #                     continue

    #                 ltp = stock_data_live.get('ltp', 0)
    #                 open_price = stock_data_live.get('open', 0)
    #                 is_breakout = ltp >= stock_data_live.get('high', float('inf'))
    #                 volume = stock_data_live.get('volume', 0)
    #                 pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
    #                 meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)
    #                 pct_str = f"{pct_move_from_open:.4f}" if pct_move_from_open is not None else 'N/A'

    #                 logger.info(
    #                     f"ALGO ({self.account.user.username}): Checking BUY breakout for {symbol}: "
    #                     f"open={open_price:.2f}, high={stock_data_live.get('high', 0):.2f}, low={stock_data_live.get('low', 0):.2f}, "
    #                     f"ltp={ltp:.2f}, volume={volume}, pct_from_open={pct_str}, "
    #                     f"is_breakout={is_breakout}, meets_pct={meets_pct_condition}"
    #                 )

    #                 volatility_mapping = getattr(settings, 'VOLATILITY_STOCK_MAPPING', {})
    #                 stock_volatility = volatility_mapping.get(symbol, 0)
    #                 volatility_threshold = getattr(self.account, 'volatility_threshold', 0)
    #                 meets_volatility_condition = True
    #                 if now_time <= dt_time(9, 17):
    #                     meets_volatility_condition = stock_volatility > volatility_threshold
    #                     logger.debug(f"ALGO ({self.account.user.username}): Volatility check for {symbol}: {stock_volatility} > {volatility_threshold} = {meets_volatility_condition}")

    #                 meets_price_condition = self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range
    #                 if not meets_price_condition:
    #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}])")
    #                     continue

    #                 if is_breakout and volume > 2500 and meets_pct_condition and meets_volatility_condition and meets_price_condition:
    #                     logger.info(f"ALGO ({self.account.user.username}): BUY for {symbol} triggered.")
    #                     limits = circuit_limits.get(symbol)
    #                     if limits and ltp >= limits.get('upper', float('inf')):
    #                         logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
    #                         continue

    #                     index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
    #                     ignore_index_criteria = now_time > dt_time(15, 20)
    #                     meets_index_conditions = True
    #                     if index_symbol and not ignore_index_criteria:
    #                         index_data = live_ohlc_data.get(index_symbol)
    #                         if index_data:
    #                             index_daily_change = index_data.get('change', 0)
    #                             index_open = index_data.get('open', 0)
    #                             index_ltp = index_data.get('ltp', 0)
    #                             index_intraday_pct = ((index_ltp - index_open) / index_open * 100) if index_open > 0 else 0
    #                             if index_daily_change <= 0 or index_intraday_pct < 0.15:
    #                                 meets_index_conditions = False
    #                                 logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} due to index conditions not met (daily_change={index_daily_change}, intraday_pct={index_intraday_pct}).")
    #                         else:
    #                             logger.debug(f"ALGO ({self.account.user.username}): No index data for {index_symbol}. Proceeding without index check.")
    #                     if not meets_index_conditions:
    #                         continue

    #                     # Enforce per-index trade limit
    #                     if index_symbol:
    #                         allowed_index = self.check_and_increment_index_trade_count(index_symbol)
    #                         if not allowed_index:
    #                             logger.warning(f"ALGO ({self.account.user.username}): Index trade limit reached for {index_symbol}. Blocking BUY for {symbol}.")
    #                             redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
    #                             continue

    #                     if redis_client.sadd(self.monitored_symbols_key, symbol):
    #                         if self.check_and_increment_trade_count('BUY'):
    #                             try:
    #                                 self.place_algo_trade(symbol, ltp, 'BUY')
    #                             except Exception:
    #                                 logger.exception(f"ALGO ({self.account.user.username}): Exception after passing checks for BUY {symbol}")
    #                         else:
    #                             logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
    #                             redis_client.sadd(self.limit_reached_key, 'BUY')
    #                             self._check_total_limit()
    #                             redis_client.srem(self.monitored_symbols_key, symbol)
    #                             if index_symbol:
    #                                 self._decrement_index_trade_count(index_symbol)
    #                     else:
    #                         logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
    #                 else:
    #                     volatility_msg = f"volatility={stock_volatility} <= threshold={volatility_threshold}" if not meets_volatility_condition and now_time <= dt_time(9, 17) else ""
    #                     price_msg = f"LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}]" if not meets_price_condition else ""
    #                     logger.debug(f"ALGO ({self.account.user.username}): {symbol} did not meet BUY breakout conditions {volatility_msg} {price_msg}")

    #         # --- SHORTS ---
    #         if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
    #             logger.info(f"ALGO ({self.account.user.username}): Checking for SHORT breakouts. Entry time: {now_time}")
    #             sell_candidates = get_candidates(
    #                 'top_losers', self.account.loser_change_threshold, self.account.top_n_candidates, 'bottom_sectors', False
    #             )
    #             logger.info(f"ALGO ({self.account.user.username}): Evaluating {len(sell_candidates)} SELL candidates")

    #             for stock_data in sell_candidates:
    #                 symbol = stock_data.get('symbol')
    #                 if symbol in today_traded_symbols or symbol in currently_monitored:
    #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (already traded or monitored)")
    #                     continue
    #                 stock_data_live = live_ohlc_data.get(symbol)
    #                 if not stock_data_live:
    #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (no live OHLC data)")
    #                     continue

    #                 ltp = stock_data_live.get('ltp', 0)
    #                 open_price = stock_data_live.get('open', 0)
    #                 is_breakdown = ltp <= stock_data_live.get('low', -float('inf'))
    #                 volume = stock_data_live.get('volume', 0)
    #                 pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
    #                 meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)
    #                 pct_str = f"{pct_move_from_open:.4f}" if pct_move_from_open is not None else 'N/A'

    #                 logger.info(
    #                     f"ALGO ({self.account.user.username}): Checking SELL breakdown for {symbol}: "
    #                     f"open={open_price:.2f}, high={stock_data_live.get('high', 0):.2f}, low={stock_data_live.get('low', 0):.2f}, "
    #                     f"ltp={ltp:.2f}, volume={volume}, pct_from_open={pct_str}, "
    #                     f"is_breakdown={is_breakdown}, meets_pct={meets_pct_condition}"
    #                 )

    #                 simulation_fno_stocks = getattr(settings, 'SIMULATION_FNO_PROB_STOCKS', set())
    #                 meets_fno_condition = True
    #                 if now_time <= dt_time(9, 17):
    #                     meets_fno_condition = symbol in simulation_fno_stocks
    #                     logger.debug(f"ALGO ({self.account.user.username}): FNO check for {symbol}: {'In FNO list' if meets_fno_condition else 'Not in FNO list'}")

    #                 volatility_mapping = getattr(settings, 'VOLATILITY_STOCK_MAPPING', {})
    #                 stock_volatility = volatility_mapping.get(symbol, 0)
    #                 volatility_threshold = getattr(self.account, 'volatility_threshold', 0)
    #                 meets_volatility_condition = True
    #                 if now_time <= dt_time(9, 17):
    #                     meets_volatility_condition = stock_volatility > volatility_threshold
    #                     logger.debug(f"ALGO ({self.account.user.username}): Volatility check for {symbol}: {stock_volatility} > {volatility_threshold} = {meets_volatility_condition}")

    #                 meets_price_condition = self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range
    #                 if not meets_price_condition:
    #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}])")
    #                     continue

    #                 if is_breakdown and volume > 2500 and meets_pct_condition and meets_volatility_condition and meets_price_condition and meets_fno_condition:
    #                     logger.info(f"ALGO ({self.account.user.username}): SELL for {symbol} triggered.")
    #                     limits = circuit_limits.get(symbol)
    #                     if limits and ltp <= limits.get('lower', -float('inf')):
    #                         logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
    #                         continue

    #                     index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
    #                     ignore_index_criteria = now_time > dt_time(15, 20)
    #                     meets_index_conditions = True
    #                     if index_symbol and not ignore_index_criteria:
    #                         index_data = live_ohlc_data.get(index_symbol)
    #                         if index_data:
    #                             index_daily_change = index_data.get('change', 0)
    #                             index_open = index_data.get('open', 0)
    #                             index_ltp = index_data.get('ltp', 0)
    #                             index_intraday_pct = ((index_ltp - index_open) / index_open * 100) if index_open > 0 else 0
    #                             if index_daily_change >= 0 or index_intraday_pct > -0.15:
    #                                 meets_index_conditions = False
    #                                 logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} due to index conditions not met (daily_change={index_daily_change}, intraday_pct={index_intraday_pct}).")
    #                         else:
    #                             logger.debug(f"ALGO ({self.account.user.username}): No index data for {index_symbol}. Proceeding without index check.")
    #                     if not meets_index_conditions:
    #                         continue

    #                     # Enforce per-index trade limit
    #                     if index_symbol:
    #                         allowed_index = self.check_and_increment_index_trade_count(index_symbol)
    #                         if not allowed_index:
    #                             logger.warning(f"ALGO ({self.account.user.username}): Index trade limit reached for {index_symbol}. Blocking SELL for {symbol}.")
    #                             redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
    #                             continue

    #                     if redis_client.sadd(self.monitored_symbols_key, symbol):
    #                         if self.check_and_increment_trade_count('SELL'):
    #                             try:
    #                                 self.place_algo_trade(symbol, ltp, 'SELL')
    #                             except Exception:
    #                                 logger.exception(f"ALGO ({self.account.user.username}): Exception after passing checks for SELL {symbol}")
    #                         else:
    #                             logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached.")
    #                             redis_client.sadd(self.limit_reached_key, 'SELL')
    #                             self._check_total_limit()
    #                             redis_client.srem(self.monitored_symbols_key, symbol)
    #                             if index_symbol:
    #                                 self._decrement_index_trade_count(index_symbol)
    #                     else:
    #                         logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
    #                 else:
    #                     fno_msg = f"Not in SIMULATION_FNO_STOCKS" if not meets_fno_condition and now_time <= dt_time(9, 17) else ""
    #                     volatility_msg = f"volatility={stock_volatility} <= threshold={volatility_threshold}" if not meets_volatility_condition and now_time <= dt_time(9, 17) else ""
    #                     price_msg = f"LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}]" if not meets_price_condition else ""
    #                     logger.debug(f"ALGO ({self.account.user.username}): {symbol} did not meet SELL breakdown conditions {fno_msg} {volatility_msg} {price_msg}")

    #     except Exception as e:
    #         logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)
    def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
        """
        Checks for breakout conditions by directly reading from global Redis movers list
        and applying all filters. Includes conditional O=L/O=H checks and index direction checks.
        """
        try:
            if 'TOTAL' in limit_flags:
                return
            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            if not live_ohlc_data:
                return
            now_time = datetime.now(IST).time()
            currently_monitored = self._get_redis_set(self.monitored_symbols_key)
            LONG_PCT_THRESHOLD = 0.002  # 0.2%
            SHORT_PCT_THRESHOLD = -0.002  # -0.2%

            def get_candidates(movers_key, threshold, top_n, sector_key, is_long):
                raw_movers = self._get_redis_json(movers_key, [])
                logger.info(f"ALGO ({self.account.user.username}): Fetched {len(raw_movers)} raw movers from {movers_key}. Threshold: {threshold}, Top N: {top_n}")
                if raw_movers:
                    top_raw = sorted(raw_movers, key=lambda x: x.get('change', 0), reverse=is_long)[:5]
                    for mover in top_raw:
                        logger.debug(f"ALGO ({self.account.user.username}): Top raw {movers_key}: {mover.get('symbol')} change={mover.get('change', 0):.4f}")
                
                # Apply change threshold filter
                if is_long:
                    candidates = [g for g in raw_movers if g.get('change', 0) <= threshold][:top_n]
                else:
                    candidates = [l for l in raw_movers if l.get('change', 0) >= threshold][:top_n]
                logger.info(f"ALGO ({self.account.user.username}): After change threshold filter, {len(candidates)} candidates from {movers_key}")
                for cand in candidates:
                    logger.debug(f"ALGO ({self.account.user.username}): Filtered candidate from {movers_key}: {cand.get('symbol')} change={cand.get('change', 0):.4f} sector={cand.get('sector', 'N/A')}")

                # Sharia Filter
                if self.account.use_sharia_compliant_stocks:
                    original_count = len(candidates)
                    candidates = [c for c in candidates if c['symbol'] in self.sharia_stocks]
                    logger.info(f"ALGO ({self.account.user.username}): After Sharia filter, {len(candidates)}/{original_count} candidates remain")

                # Sector Filter (time-aware)
                apply_sector_filter = self.account.use_sector_filter or self.account.intra_sector_filter_enabled
                if apply_sector_filter:
                    sectors = self._get_redis_json(sector_key, [])
                    effective_top_n = self.get_dynamic_top_n_sectors(now_time)
                    configured_top_n = max(1, int(getattr(self.account, 'top_n_sectors', effective_top_n)))
                    effective_top_n = min(effective_top_n, configured_top_n)
                    allowed_sector_names = {s['symbol'] for s in sectors[:effective_top_n]}
                    original_count = len(candidates)
                    candidates = [c for c in candidates if c.get('sector') in allowed_sector_names]
                    logger.info(f"ALGO ({self.account.user.username}): After sector filter (effective_top_n={effective_top_n}), {len(candidates)}/{original_count} candidates remain (allowed: {allowed_sector_names})")
                else:
                    logger.debug(f"ALGO ({self.account.user.username}): Skipping sector filter because it is disabled.")

                return candidates

            # --- LONGS ---
            if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
                logger.info(f"ALGO ({self.account.user.username}): Checking for LONG breakouts. Entry time: {now_time}")
                buy_candidates = get_candidates(
                    'top_gainers', self.account.gainer_change_threshold, self.account.top_n_candidates, 'top_sectors', True
                )
                
                # NEW: Max Breakout/Fall selection (Only the single best candidate if enabled)
                if self.account.max_breakout_enabled and self.account.intra_sector_filter_enabled:
                    buy_candidates = buy_candidates[:1]
                    logger.info(f"ALGO ({self.account.user.username}): Max Breakout enabled, limiting BUY candidates to 1.")

                logger.info(f"ALGO ({self.account.user.username}): Evaluating {len(buy_candidates)} BUY candidates")

                for stock_data in buy_candidates:
                    symbol = stock_data.get('symbol')
                    if symbol in today_traded_symbols or symbol in currently_monitored:
                        logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (already traded or monitored)")
                        continue
                    stock_data_live = live_ohlc_data.get(symbol)
                    if not stock_data_live:
                        logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (no live OHLC data)")
                        continue

                    ltp = stock_data_live.get('ltp', 0)
                    open_price = stock_data_live.get('open', 0)
                    low_price = stock_data_live.get('low', 0)
                    volume = stock_data_live.get('volume', 0)
                    
                    # 1. Volume Check (Customized)
                    meets_volume_condition = volume >= self.account.algotrading_volume
                    
                    # 2. Conditional O=L Check
                    # Check if O=L is required (using the tolerance band flag as the user specified)
                    is_ol_required = self.account.pct_change_long_tolerance_band_enabled
                    is_ol_met = (open_price == low_price) # Strict O=L check (using <= for safety)
                    is_open_low_check_passed = is_ol_met if is_ol_required else True
                    
                    # Final breakout definition
                    is_breakout = is_open_low_check_passed and ltp >= stock_data_live.get('high', float('inf'))
                    
                    pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
                    meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)
                    pct_str = f"{pct_move_from_open:.4f}" if pct_move_from_open is not None else 'N/A'
                    
                    logger.info(
                        f"ALGO ({self.account.user.username}): Checking BUY breakout for {symbol}: "
                        f"open={open_price:.2f}, low={low_price:.2f}, ltp={ltp:.2f}, volume={volume}, "
                        f"O=L Required={is_ol_required}, O=L Met={is_ol_met}, is_breakout={is_breakout}, meets_pct={meets_pct_condition}, meets_vol={meets_volume_condition}"
                    )
                    
                    volatility_mapping = getattr(settings, 'VOLATILITY_STOCK_MAPPING', {})
                    stock_volatility = volatility_mapping.get(symbol, 0)
                    volatility_threshold = getattr(self.account, 'volatility_threshold', 0)
                    meets_volatility_condition = True
                    if now_time <= dt_time(15, 20):
                        meets_volatility_condition = stock_volatility > volatility_threshold
                        logger.debug(f"ALGO ({self.account.user.username}): Volatility check for {symbol}: {stock_volatility} > {volatility_threshold} = {meets_volatility_condition}")

                    meets_price_condition = self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range
                    if not meets_price_condition:
                        logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}])")
                        continue

                    if is_breakout and meets_volume_condition and meets_pct_condition and meets_volatility_condition and meets_price_condition:
                        logger.info(f"ALGO ({self.account.user.username}): BUY for {symbol} triggered.")
                        limits = circuit_limits.get(symbol)
                        if limits and ltp >= limits.get('upper', float('inf')):
                            logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
                            continue

                        index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                        ignore_index_criteria = now_time > dt_time(15, 20)
                        meets_index_conditions = True
                        
                        # 3. Conditional Index Direction Check (Long)
                        if self.account.use_index_exit and index_symbol and not ignore_index_criteria:
                            index_data = live_ohlc_data.get(index_symbol)
                            if index_data:
                                index_daily_change = index_data.get('change', 0)
                                index_open = index_data.get('open', 0)
                                index_ltp = index_data.get('ltp', 0)
                                index_intraday_pct = ((index_ltp - index_open) / index_open * 100) if index_open > 0 else 0
                                if index_daily_change <= 0 or index_intraday_pct <= 0.15:
                                    meets_index_conditions = False
                                    logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} due to index conditions not met (daily_change={index_daily_change}, intraday_pct={index_intraday_pct}).")
                            else:
                                logger.debug(f"ALGO ({self.account.user.username}): No index data for {index_symbol}. Proceeding without index check.")
                        
                        if not meets_index_conditions:
                            continue

                        # Enforce per-index trade limit
                        if index_symbol:
                            allowed_index = self.check_and_increment_index_trade_count(index_symbol)
                            if not allowed_index:
                                logger.warning(f"ALGO ({self.account.user.username}): Index trade limit reached for {index_symbol}. Blocking BUY for {symbol}.")
                                redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
                                continue

                        if redis_client.sadd(self.monitored_symbols_key, symbol):
                            if self.check_and_increment_trade_count('BUY'):
                                try:
                                    self.place_algo_trade(symbol, ltp, 'BUY')
                                except Exception:
                                    logger.exception(f"ALGO ({self.account.user.username}): Exception after passing checks for BUY {symbol}")
                            else:
                                logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
                                redis_client.sadd(self.limit_reached_key, 'BUY')
                                self._check_total_limit()
                                redis_client.srem(self.monitored_symbols_key, symbol)
                                if index_symbol:
                                    self._decrement_index_trade_count(index_symbol)
                        else:
                            logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
                    else:
                        volatility_msg = f"volatility={stock_volatility} <= threshold={volatility_threshold}" if not meets_volatility_condition and now_time <= dt_time(9, 17) else ""
                        price_msg = f"LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}]" if not meets_price_condition else ""
                        volume_msg = f"Volume {volume} < {self.account.algotrading_volume}" if not meets_volume_condition else ""
                        logger.debug(f"ALGO ({self.account.user.username}): {symbol} did not meet BUY breakout conditions {volatility_msg} {price_msg} {volume_msg}")

            # --- SHORTS ---
            if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
                logger.info(f"ALGO ({self.account.user.username}): Checking for SHORT breakouts. Entry time: {now_time}")
                sell_candidates = get_candidates(
                    'top_losers', self.account.loser_change_threshold, self.account.top_n_candidates, 'bottom_sectors', False
                )
                
                # NEW: Max Breakout/Fall selection
                if self.account.max_breakout_enabled and self.account.intra_sector_filter_enabled:
                    sell_candidates = sell_candidates[:1]
                    logger.info(f"ALGO ({self.account.user.username}): Max Fall enabled, limiting SELL candidates to 1.")

                logger.info(f"ALGO ({self.account.user.username}): Evaluating {len(sell_candidates)} SELL candidates")

                for stock_data in sell_candidates:
                    symbol = stock_data.get('symbol')
                    if symbol in today_traded_symbols or symbol in currently_monitored:
                        logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (already traded or monitored)")
                        continue
                    stock_data_live = live_ohlc_data.get(symbol)
                    if not stock_data_live:
                        logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (no live OHLC data)")
                        continue

                    ltp = stock_data_live.get('ltp', 0)
                    open_price = stock_data_live.get('open', 0)
                    high_price = stock_data_live.get('high', 0)
                    volume = stock_data_live.get('volume', 0)
                    
                    # 1. Volume Check (Customized)
                    meets_volume_condition = volume >= self.account.algotrading_volume
                    
                    # 2. Conditional O=H Check
                    # Check if O=H is required (using the tolerance band flag as the user specified)
                    is_oh_required = self.account.pct_change_short_tolerance_band_enabled
                    is_oh_met = (open_price == high_price) # Strict O=H check (using >= for safety)
                    is_open_high_check_passed = is_oh_met if is_oh_required else True
                    
                    # Final breakdown definition
                    is_breakdown = is_open_high_check_passed and ltp <= stock_data_live.get('low', -float('inf'))

                    pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
                    meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)
                    pct_str = f"{pct_move_from_open:.4f}" if pct_move_from_open is not None else 'N/A'

                    logger.info(
                        f"ALGO ({self.account.user.username}): Checking SELL breakdown for {symbol}: "
                        f"open={open_price:.2f}, high={high_price:.2f}, ltp={ltp:.2f}, volume={volume}, "
                        f"O=H Required={is_oh_required}, O=H Met={is_oh_met}, is_breakdown={is_breakdown}, meets_pct={meets_pct_condition}, meets_vol={meets_volume_condition}"
                    )

                    simulation_fno_stocks = getattr(settings, 'SIMULATION_FNO_PROB_STOCKS', set())
                    meets_fno_condition = True
                    if now_time <= dt_time(9, 17):
                        meets_fno_condition = symbol in simulation_fno_stocks
                        logger.debug(f"ALGO ({self.account.user.username}): FNO check for {symbol}: {'In FNO list' if meets_fno_condition else 'Not in FNO list'}")

                    volatility_mapping = getattr(settings, 'VOLATILITY_STOCK_MAPPING', {})
                    stock_volatility = volatility_mapping.get(symbol, 0)
                    volatility_threshold = getattr(self.account, 'volatility_threshold', 0)
                    meets_volatility_condition = True
                    if now_time <= dt_time(15, 20):
                        meets_volatility_condition = stock_volatility > volatility_threshold
                        logger.debug(f"ALGO ({self.account.user.username}): Volatility check for {symbol}: {stock_volatility} > {volatility_threshold} = {meets_volatility_condition}")

                    meets_price_condition = self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range
                    if not meets_price_condition:
                        logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} (LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}])")
                        continue

                    if is_breakdown and meets_volume_condition and meets_pct_condition and meets_volatility_condition and meets_price_condition and meets_fno_condition:
                        logger.info(f"ALGO ({self.account.user.username}): SELL for {symbol} triggered.")
                        limits = circuit_limits.get(symbol)
                        if limits and ltp <= limits.get('lower', -float('inf')):
                            logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
                            continue

                        index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                        ignore_index_criteria = now_time > dt_time(15, 20)
                        meets_index_conditions = True
                        
                        # 3. Conditional Index Direction Check (Short)
                        if self.account.use_index_exit and index_symbol and not ignore_index_criteria:
                            index_data = live_ohlc_data.get(index_symbol)
                            if index_data:
                                index_daily_change = index_data.get('change', 0)
                                index_open = index_data.get('open', 0)
                                index_ltp = index_data.get('ltp', 0)
                                index_intraday_pct = ((index_ltp - index_open) / index_open * 100) if index_open > 0 else 0
                                if index_daily_change >= 0 or index_intraday_pct >= -0.15:
                                    meets_index_conditions = False
                                    logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} due to index conditions not met (daily_change={index_daily_change}, intraday_pct={index_intraday_pct}).")
                            else:
                                logger.debug(f"ALGO ({self.account.user.username}): No index data for {index_symbol}. Proceeding without index check.")
                        
                        if not meets_index_conditions:
                            continue

                        # Enforce per-index trade limit
                        if index_symbol:
                            allowed_index = self.check_and_increment_index_trade_count(index_symbol)
                            if not allowed_index:
                                logger.warning(f"ALGO ({self.account.user.username}): Index trade limit reached for {index_symbol}. Blocking SELL for {symbol}.")
                                redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
                                continue

                        if redis_client.sadd(self.monitored_symbols_key, symbol):
                            if self.check_and_increment_trade_count('SELL'):
                                try:
                                    self.place_algo_trade(symbol, ltp, 'SELL')
                                except Exception:
                                    logger.exception(f"ALGO ({self.account.user.username}): Exception after passing checks for SELL {symbol}")
                            else:
                                logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached.")
                                redis_client.sadd(self.limit_reached_key, 'SELL')
                                self._check_total_limit()
                                redis_client.srem(self.monitored_symbols_key, symbol)
                                if index_symbol:
                                    self._decrement_index_trade_count(index_symbol)
                        else:
                            logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
                    else:
                        fno_msg = f"Not in SIMULATION_FNO_STOCKS" if not meets_fno_condition and now_time <= dt_time(9, 17) else ""
                        volatility_msg = f"volatility={stock_volatility} <= threshold={volatility_threshold}" if not meets_volatility_condition and now_time <= dt_time(9, 17) else ""
                        price_msg = f"LTP {ltp:.2f} not in range [{self.account.stock_price_start_range}, {self.account.stock_price_end_range}]" if not meets_price_condition else ""
                        volume_msg = f"Volume {volume} < {self.account.algotrading_volume}" if not meets_volume_condition else ""
                        logger.debug(f"ALGO ({self.account.user.username}): {symbol} did not meet SELL breakdown conditions {fno_msg} {volatility_msg} {price_msg} {volume_msg}")

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)
    def _check_total_limit(self):
        today_str = datetime.now(IST).date().isoformat()
        buy_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:BUY") or 0)
        sell_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:SELL") or 0)
        if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
            redis_client.sadd(self.limit_reached_key, 'TOTAL')
            logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit reached.")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        return self.kite.place_order(**kwargs)

    def place_algo_trade(self, symbol, ltp, transaction_type):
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
                        quote = self.kite.ltp(full_index_symbol)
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
        """Robustly rolls back state, prioritizing DB, after a failed trade placement."""
        logger.warning(f"ALGO ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")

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
            try:
                redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")
            except Exception:
                logger.debug(f"ALGO ({self.account.user.username}): Could not decrement global trade_count key during rollback.")

            try:
                idx = None
                if trade and getattr(trade, 'index_symbol', None):
                    idx = trade.index_symbol
                if not idx and trade and trade.id:
                    t = AlgoTrade.objects.filter(id=trade.id).first()
                    idx = t.index_symbol if t else None
                if idx:
                    self._decrement_index_trade_count(idx)
            except Exception as e:
                logger.debug(f"ALGO ({self.account.user.username}): Error decrementing index trade count on rollback: {e}")

            if trade and getattr(trade, 'symbol', None):
                redis_client.srem(self.monitored_symbols_key, trade.symbol)

        except Exception as e:
            logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

    @transaction.atomic
    def reconcile_trades(self):
        pending_trades = AlgoTrade.objects.select_for_update().filter(
            account=self.account,
            status__in=['PENDING_ENTRY', 'PENDING_EXIT']
        )

        if not pending_trades.exists():
            return

        logger.info(f"ALGO ({self.account.user.username}): Starting reconciliation sweep for {pending_trades.count()} pending trades.")

        for trade in pending_trades:
            order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id

            if not order_id:
                logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} status={trade.status} but no order_id found. Setting to FAILED.")
                trade.status = 'FAILED'
                trade.save()
                continue

            try:
                time.sleep(RECONCILE_SLEEP_PER_CALL)

                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}

                if trade.status == 'PENDING_ENTRY':
                    if last_order.get('status') == 'COMPLETE':
                        filled_quantity = last_order.get('filled_quantity', 0)
                        if filled_quantity > 0:
                            trade.status = 'OPEN'
                            trade.entry_price = last_order['average_price']
                            trade.quantity = min(trade.quantity, filled_quantity)
                            trade.high_water_mark = trade.entry_price
                            trade.low_water_mark = trade.entry_price
                            if trade.index_at_entry:
                                trade.index_high_water_mark = trade.index_at_entry
                                trade.index_low_water_mark = trade.index_at_entry
                            trade.save()
                            self.open_trades[trade.id] = trade
                            redis_client.srem(self.monitored_symbols_key, trade.symbol)
                            logger.info(f"ALGO ({self.account.user.username}): ENTRY reconciled to OPEN for {trade.symbol}.")
                        else:
                            self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but filled quantity is zero.")
                    elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                        self._handle_failed_placement(trade, trade.transaction_type, reason=f"Order {last_order.get('status')} on entry.")

                elif trade.status == 'PENDING_EXIT':
                    if last_order.get('status') == 'COMPLETE':
                        filled_quantity = last_order.get('filled_quantity', 0)
                        if filled_quantity > 0:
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
                            logger.info(f"ALGO ({self.account.user.username}): EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
                        else:
                            trade.status = 'OPEN'
                            trade.exit_order_id = None
                            trade.save()
                            redis_client.srem(self.exiting_trades_key, trade.id)
                            redis_client.delete(f"exit_lock_{trade.id}")
                            logger.warning(f"ALGO ({self.account.user.username}): EXIT order completed with 0 fill. Reverted {trade.symbol} to OPEN.")
                    elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.delete(f"exit_lock_{trade.id}")
                        logger.warning(f"ALGO ({self.account.user.username}): EXIT order {last_order.get('status')}. Reverted {trade.symbol} to OPEN.")

            except TokenException as e:
                logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED during reconcile. Stopping thread. {e}")
                self.is_running = False
                break
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for trade {trade.id}: {e}", exc_info=True)

    def monitor_trades(self):
        try:
            open_trades_list = list(self.open_trades.values())
            if not open_trades_list:
                return

            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            if not live_ohlc_data:
                logger.warning(f"ALGO ({self.account.user.username}): Could not fetch live_ohlc_data from Redis for monitoring.")
                return

            unrealized_pnl = 0
            exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

            for trade in open_trades_list:
                stock_data = live_ohlc_data.get(trade.symbol)
                ltp = stock_data.get('ltp') if stock_data else trade.entry_price

                pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                unrealized_pnl += pnl

                if str(trade.id) in exiting_trade_ids:
                    continue

                if stock_data:
                    self.monitor_stock_exit(trade, stock_data)

                if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
                    index_data = live_ohlc_data.get(trade.index_symbol)
                    if index_data and index_data.get('ltp'):
                        self.monitor_index_exit(trade, index_data['ltp'])

            self._check_pnl_exit_conditions(unrealized_pnl)

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

    def _check_pnl_exit_conditions(self, unrealized_pnl):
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

    def monitor_stock_exit(self, trade, stock_data):
        try:
            stock_ltp = stock_data.get('ltp')
            day_high = stock_data.get('high')
            day_low = stock_data.get('low')

            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_long_percentage / 100)

                if stock_ltp <= day_low:
                    self.exit_trade(trade, "Day Low Break (Stock)")
                    return

                if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
                elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
                elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
            else:
                trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
                target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_short_percentage / 100)

                if stock_ltp >= day_high:
                    self.exit_trade(trade, "Day High Break (Stock)")
                    return

                if stock_ltp <= target: self.exit_trade(trade, "Stock Target Hit")
                elif stock_ltp >= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
                elif stock_ltp >= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

    def monitor_index_exit(self, trade, index_ltp):
        try:
            if trade.transaction_type == 'BUY':
                trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_long_percentage / 100)

                if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
                elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
                elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
            else:
                trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
                target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_short_percentage / 100)

                if index_ltp <= target: self.exit_trade(trade, "Index Target Hit")
                elif index_ltp >= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
                elif index_ltp >= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)
    # def _force_square_off_all(self):
    #     """
    #     Called once a day when IST >= 12:30 PM.
    #     Places market exit orders for every OPEN trade with 0.1 sec delay between orders.
    #     """
    #     now_ist = datetime.now(IST)
    #     if now_ist.time() < dt_time(14, 30):
    #         return False
    #     if self._square_off_done_today():
    #         return False

    #     logger.warning(
    #         f"ALGO ({self.account.user.username}): 12:30 PM IST reached – "
    #         "forcing square-off of ALL open positions."
    #     )

    #     today = now_ist.date().isoformat()
    #     redis_client.set(f"square_off_done:{self.account.id}:{today}", "1", ex=86400)

    #     open_trades = [t for t in self.open_trades.values() if t.status == "OPEN"]
    #     if not open_trades:
    #         logger.info(f"ALGO ({self.account.user.username}): No open trades to square-off.")
    #         return True

    #     logger.info(f"ALGO ({self.account.user.username}): Square-off: Placing {len(open_trades)} exit orders with 0.1s delay...")

    #     for i, trade in enumerate(open_trades):
    #         if i > 0:
    #             time.sleep(0.1)  # Respect 10 calls/sec limit

    #         try:
    #             self.exit_trade(trade, reason="12:30 PM IST Square-Off")
    #             logger.info(f"ALGO ({self.account.user.username}): Exit order placed for {trade.symbol} (#{i+1})")
    #         except Exception as e:
    #             logger.error(f"ALGO ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}", exc_info=True)

    #     return True
    def _force_square_off_all(self):
            """
            Forces market exit orders for all open positions when the user's trading end time is reached.
            """
            now_ist = datetime.now(IST)
            
            # 4. Custom Auto Square-Off Time (using trading_end_time field)
            square_off_time = self.account.trading_end_time

            # Check if the current time is past the user's defined square-off time
            if now_ist.time() < square_off_time: 
                return False
            if self._square_off_done_today():
                return False

            logger.warning(
                f"ALGO ({self.account.user.username}): User's trading end time ({square_off_time}) reached – "
                "forcing square-off of ALL open positions."
            )

            today = now_ist.date().isoformat()
            redis_client.set(f"square_off_done:{self.account.id}:{today}", "1", ex=86400)

            open_trades = [t for t in self.open_trades.values() if t.status == "OPEN"]
            if not open_trades:
                logger.info(f"ALGO ({self.account.user.username}): No open trades to square-off.")
                return True

            logger.info(f"ALGO ({self.account.user.username}): Square-off: Placing {len(open_trades)} exit orders with 0.1s delay...")

            for i, trade in enumerate(open_trades):
                if i > 0:
                    time.sleep(0.1)  # Respect 10 calls/sec limit

                try:
                    self.exit_trade(trade, reason=f"Forced Square-Off at {square_off_time}")
                    logger.info(f"ALGO ({self.account.user.username}): Exit order placed for {trade.symbol} (#{i+1})")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}", exc_info=True)

            return True
    def _square_off_done_today(self):
        """Return True if square-off has already been executed today."""
        today = datetime.now(IST).date().isoformat()
        return redis_client.exists(f"square_off_done:{self.account.id}:{today}")
    def exit_trade(self, trade, reason=""):
        lock_key = f"exit_lock_{trade.id}"
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                redis_client.sadd(self.exiting_trades_key, trade.id)
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'

                with transaction.atomic():
                    trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    if trade_to_update.status != 'OPEN':
                        logger.warning(f"ALGO ({self.account.user.username}): Skipping exit for {trade.symbol}. Status is already {trade_to_update.status}")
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

    def _batch_update_watermarks(self):
        if self.open_trades and time.time() - self.last_watermark_update_time > 3:
            trades_to_update = [t for t in self.open_trades.values() if t.status == 'OPEN']
            if not trades_to_update:
                return

            try:
                AlgoTrade.objects.bulk_update(
                    trades_to_update,
                    ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
                )
                self.last_watermark_update_time = time.time()
                logger.debug(f"ALGO ({self.account.user.username}): Batch updated watermarks.")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}")

    def run(self):
        if not self.is_running: return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")

        while self.is_running:
            try:
                now_ts = time.time()
                self.daily_reset()

                if now_ts - self.last_settings_refresh_time > 60:
                    self.account.refresh_from_db()
                    self.last_settings_refresh_time = now_ts

                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts

                if is_trading_window_open(self.account):

                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
                    limit_flags = self._get_redis_set(self.limit_reached_key)

                    self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)

                # --------------------------------------------------------------
                #  12:30 PM IST SQUARE-OFF
                # --------------------------------------------------------------
                self._force_square_off_all()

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

        # Ensure NFO cache exists (options engine depends on this)
        if not redis_client or not redis_client.exists('nfo_instrument_cache'):
            self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
            try:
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

        max_workers = getattr(settings, 'CLIENT_POOL_MAX_WORKERS', 100)
        client_check_interval = getattr(settings, 'CLIENT_CHECK_INTERVAL', 60)

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            while not shutdown_event.is_set():
                self.stdout.write("Checking for active algo clients...")
                try:
                    #
                    # -------------------- CASH clients --------------------
                    #
                    with master_lock:
                        potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
                        active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        active_account_ids = {acc.id for acc in active_accounts}

                        # stop removed/disabled cash clients
                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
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
                                        self.stdout.write(self.style.WARNING(
                                            f"Skipping CASH thread for {account.user.username} due to initialization issue."))
                                except Exception as e:
                                    logger.error(f"Failed to initialize CASH client for account {account.id}: {e}", exc_info=True)

                        for client_instance in clients_to_launch:
                            self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

                    #
                    # -------------------- RETEST clients --------------------
                    #
                    with master_retest_lock:
                        potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
                        active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
                        active_retest_ids = {acc.id for acc in active_retest_accounts}

                        # stop removed/disabled retest clients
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
                                        self.stdout.write(self.style.WARNING(
                                            f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
                                except Exception as e:
                                    logger.error(f"Failed to initialize RETEST client for account {account.id}: {e}", exc_info=True)

                        for client_instance in retest_clients_to_launch:
                            self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_retest_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

                    #
                    # -------------------- OPTIONS clients --------------------
                    #
                    with master_option_lock:
                        potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
                        active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                        active_option_ids = {acc.id for acc in active_option_accounts}

                        # stop removed/disabled options clients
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
                                        self.stdout.write(self.style.WARNING(
                                            f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
                                except Exception as e:
                                    logger.error(f"Failed to initialize OPTIONS client for account {account.id}: {e}", exc_info=True)

                        for client_instance in option_clients_to_launch:
                            self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_option_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

                    # Summary
                    self.stdout.write(
                        f"Currently managing {len(running_client_threads)} cash, "
                        f"{len(running_retest_client_threads)} retest, "
                        f"{len(running_option_client_threads)} option clients."
                    )

                except Exception as e:
                    logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)

                # Wait until next poll or shutdown
                shutdown_event.wait(timeout=client_check_interval)

            # Shutdown flow
            self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))

            for client_data in running_client_threads.values():
                client_data['instance'].is_running = False
            for client_data in running_retest_client_threads.values():
                client_data['instance'].is_running = False
            for client_data in running_option_client_threads.values():
                client_data['instance'].is_running = False

            self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))