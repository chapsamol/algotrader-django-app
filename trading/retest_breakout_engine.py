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
# from trading.websockets import cache_instruments_for_day

# # --- Logger Setup ---
# logger = logging.getLogger(__name__)
# IST = pytz.timezone('Asia/Kolkata')

# # --- Redis Client (shared, persistent) ---
# redis_client = get_redis_connection()

# # --- Global State Management ---
# running_client_threads = {}
# master_lock = threading.Lock()
# shutdown_event = threading.Event()

# # --- Reconciliation Settings ---
# API_CALL_LIMIT_PER_SECOND = 10
# RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND
# RECONCILIATION_INTERVAL_SECONDS = 3

# # --- Retest Breakout Specific Constants ---
# PER_TRADE_CAPITAL = 40000
# DAILY_PROFIT_TARGET = PER_TRADE_CAPITAL * 0.04  # 4%
# RETEST_PERCENTAGE = 0.60  # 60% of volatility
# TARGET_PERCENTAGE = 0.015  # 1.5%
# TRAILING_SL_PERCENTAGE = 0.015  # 1.5%
# MAX_LONG_TRADES = 6
# MAX_SHORT_TRADES = 6
# TOP_SECTORS_N = 3
# TOP_STOCKS_PER_SECTOR = 5
# MIN_VOLUME = 2500
# TRADING_START_TIME = dt_time(10, 30, 0)  # 10:30 AM IST

# # <<< NEW: TIME & RANGE FILTERS >>>
# NO_NEW_ENTRY_AFTER = dt_time(14, 30, 0)   # 2:30 PM IST
# SQUARE_OFF_ALL_AT  = dt_time(15, 10, 0)   # 3:10 PM IST
# MAX_DAY_RANGE_PCT  = 0.05                 # 5%
# # <<< END NEW >>>

# def is_trading_window_open(account):
#     now = datetime.now(IST)
#     if now.weekday() >= 5:
#         return False
#     trading_end_time = dt_time(15, 20, 0)
#     return TRADING_START_TIME <= now.time() <= trading_end_time


# class RetestBreakoutClient:
#     def __init__(self, account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.lock = threading.Lock()
#         self.is_running = True
#         self.volatility_mapping = settings.VOLATILITY_STOCK_MAPPING

#         # --- Redis Keys ---
#         today_in_india = datetime.now(IST).date()
#         self.exiting_trades_key = f"retest_exiting_trades:{self.account.id}"
#         self.monitored_symbols_key = f"retest_monitored_symbols:{self.account.id}"
#         self.traded_symbols_key = f"retest_traded_symbols:{self.account.id}:{today_in_india}"
#         self.limit_reached_key = f"retest_trade_limit_reached:{self.account.id}:{today_in_india}"
#         self.token_expired_key = f"retest_token_expired:{self.account.id}"
#         self.daily_pnl_key = f"retest_daily_pnl:{self.account.id}:{today_in_india.isoformat()}"
#         self.last_daily_check = None
#         self.open_trades = {}
#         self.last_watermark_update_time = time.time()
#         self.last_settings_refresh_time = time.time()
#         self.last_reconcile_time = time.time()

#         if not redis_client:
#             logger.error(f"RETEST ({self.account.user.username}): Redis client unavailable. Disabling thread.")
#             self.is_running = False
#             return
#         elif not self.account.algotrading_capital:
#             logger.error(f"RETEST ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
#             self.is_running = False
#             return

#         self._load_open_trades_from_db()
#         self._sync_trade_counts_from_db()

#     # <<< NEW: HELPER METHODS >>>
#     def _now_ist(self):
#         return datetime.now(IST)

#     def _is_after_no_new_entry(self):
#         return self._now_ist().time() >= NO_NEW_ENTRY_AFTER

#     def _is_square_off_time(self):
#         return self._now_ist().time() >= SQUARE_OFF_ALL_AT

#     def _day_range_ok(self, high: float, low: float) -> bool:
#         if low <= 0:
#             return False
#         return (high - low) / low <= MAX_DAY_RANGE_PCT

#     def _get_change_data(self) -> dict:
#         """
#         Unified getter for price/change data.
#         Returns: {symbol: {'close': float|None, 'change': float|None, 'ltp': float|None}}
#         - Primary: 'live_ohlc_data' (full OHLC)
#         - Fallback: 'change' (legacy numeric %)
#         - Uses existing redis_client → NO NEW CONNECTION
#         """
#         raw = None
#         try:
#             raw = redis_client.get('live_ohlc_data')
#             if not raw:
#                 raw = redis_client.get('change')
#             if not raw:
#                 return {}

#             if isinstance(raw, bytes):
#                 raw = raw.decode('utf-8', errors='ignore')

#             data = json.loads(raw)
#             result = {}

#             for sym, item in (data.items() if isinstance(data, dict) else []):
#                 sym = str(sym)

#                 if not isinstance(item, dict):
#                     try:
#                         change_val = float(item)
#                     except Exception:
#                         change_val = None
#                     result[sym] = {'close': None, 'change': change_val, 'ltp': None}
#                     continue

#                 def to_float(x):
#                     try:
#                         return float(x) if x is not None and x != '' else None
#                     except Exception:
#                         return None

#                 close = to_float(item.get('close'))
#                 change = to_float(item.get('change'))
#                 ltp = to_float(item.get('ltp') or item.get('last_price') or item.get('lastPrice'))

#                 result[sym] = {'close': close, 'change': change, 'ltp': ltp}

#             return result

#         except Exception as e:
#             logger.debug(f"_get_change_data: failed to read/parse Redis: {e}", exc_info=True)
#             return {}
#     # <<< END NEW >>>

#     def _get_redis_set(self, key):
#         try:
#             raw_set = redis_client.smembers(key) or set()
#             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
#         except redis.RedisError as e:
#             logger.error(f"RETEST ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
#             return set()

#     def _get_redis_json(self, key, default=None):
#         try:
#             raw = redis_client.get(key)
#             return json.loads(raw) if raw else default
#         except (redis.RedisError, json.JSONDecodeError, TypeError):
#             return default

#     def _ Nouveau_open_trades_from_db(self):
#         try:
#             open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'])
#             for trade in open_trades_in_db:
#                 if hasattr(trade, 'strategy') and trade.strategy == 'RETEST_BREAKOUT':
#                     self.open_trades[trade.id] = trade
#             if open_trades_in_db.exists():
#                 logger.info(f"RETEST ({self.account.user.username}): Loaded {len(self.open_trades)} open/pending trades from DB.")
#         except Exception as e:
#             logger.error(f"RETEST ({self.account.user.username}): Could not load open trades from DB: {e}")

#     def _sync_trade_counts_from_db(self):
#         today_in_india = datetime.now(IST).date()
#         self.account.refresh_from_db()

#         if self.account.last_trade_date != today_in_india:
#             self.account.last_trade_date = today_in_india
#             self.account.buy_trades_today = 0
#             self.account.sell_trades_today = 0
#             self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
#             redis_client.delete(self.limit_reached_key)
#             redis_client.set(self.daily_pnl_key, 0, ex=86400)
#             logger.info(f"RETEST ({self.account.user.username}): New trading day. Resetting trade counts.")
#         else:
#             start_of_day = IST.localize(datetime.combine(today_in_india, dt_time.min))
#             closed_trades = AlgoTrade.objects.filter(
#                 account=self.account, status='CLOSED', exit_time__gte=start_of_day
#             )
#             realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
#             redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
#             logger.info(f"RETEST ({self.account.user.username}): Synced today's realized P&L to Redis: {realized_pnl:.2f}")

#         redis_client.set(f"retest_trade_count:{self.account.id}:{today_in_india.isoformat()}:BUY", self.account.buy_trades_today)
#         redis_client.set(f"retest_trade_count:{self.account.id}:{today_in_india.isoformat()}:SELL", self.account.sell_trades_today)
#         logger.info(f"RETEST ({self.account.user.username}): Synced trade counts from DB to Redis (BUY: {self.account.buy_trades_today}, SELL: {self.account.sell_trades_today}).")

#     def daily_reset(self):
#         today_in_india = datetime.now(IST).date()
#         reset_flag_key = f"retest_daily_reset_flag:{self.account.id}:{today_in_india}"

#         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
#             logger.info(f"RETEST ({self.account.user.username}): First run of the day. Performing daily reset.")
#             try:
#                 keys_to_delete = [
#                     self.exiting_trades_key, self.monitored_symbols_key,
#                     self.token_expired_key,
#                     f"retest_traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
#                     f"retest_trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
#                 ]
#                 redis_client.delete(*keys_to_delete)
#                 logger.info(f"RETEST ({self.account.user.username}): Daily Redis reset complete.")
#             except redis.exceptions.ConnectionError as e:
#                 logger.error(f"RETEST ({self.account.user.username}): Redis connection error during daily reset: {e}")

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
#     def check_and_increment_trade_count(self, trade_type):
#         key = f"retest_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
#         max_trades = MAX_LONG_TRADES if trade_type == 'BUY' else MAX_SHORT_TRADES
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
#             logger.error(f"RETEST ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
#             return False

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
#     def check_and_increment_index_trade_count(self, index_symbol):
#         if not index_symbol:
#             return True
#         today = datetime.now(IST).date().isoformat()
#         key = f"retest_index_trade_count:{self.account.id}:{today}:{index_symbol}"
#         max_trades = 2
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
#             logger.error(f"RETEST ({self.account.user.username}): Redis error in check_and_increment_index_trade_count: {e}")
#             return False

#     def _decrement_index_trade_count(self, index_symbol):
#         if not index_symbol:
#             return
#         today = datetime.now(IST).date().isoformat()
#         key = f"retest_index_trade_count:{self.account.id}:{today}:{index_symbol}"
#         try:
#             val = redis_client.get(key)
#             if val and int(val) > 0:
#                 redis_client.decr(key)
#         except Exception as e:
#             logger.error(f"RETEST ({self.account.user.username}): Failed to decrement index trade count for {index_symbol}: {e}")

#     def check_for_retests(self, today_traded_symbols, limit_flags, circuit_limits):
#         try:
#             if 'TOTAL' in limit_flags:
#                 return

#             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
#             if not live_ohlc_data:
#                 return

#             now_time = datetime.now(IST).time()
#             currently_monitored = self._get_redis_set(self.monitored_symbols_key)

#             # <<< NEW: GET CHANGE DATA ONCE >>>
#             change_map = self._get_change_data()
#             # <<< END NEW >>>

#             def get_sector_candidates(sector_key, stock_movers_key, is_long):
#                 sectors = self._get_redis_json(sector_key, [])[:TOP_SECTORS_N]
#                 all_movers = self._get_redis_json(stock_movers_key, [])
#                 candidates = []
#                 allowed_sectors = {s['symbol'] for s in sectors}
#                 for sector in allowed_sectors:
#                     sector_movers = sorted(
#                         [m for m in all_movers if m.get('sector') == sector],
#                         key=lambda x: x.get('change', 0),
#                         reverse=is_long
#                     )[:TOP_STOCKS_PER_SECTOR]
#                     candidates.extend(sector_movers)
#                 logger.info(f"RETEST ({self.account.user.username}): Fetched {len(candidates)} candidates from {sector_key}.")
#                 return candidates

#             # --- LONGS ---
#             if now_time >= TRADING_START_TIME and 'BUY' not in limit_flags:
#                 logger.info(f"RETEST ({self.account.user.username}): Checking for LONG retests. Time: {now_time}")
#                 long_candidates = get_sector_candidates('top_sectors', 'top_gainers', True)

#                 for stock_data in long_candidates:
#                     symbol = stock_data.get('symbol')
#                     if symbol in today_traded_symbols or symbol in currently_monitored:
#                         continue

#                     stock_data_live = live_ohlc_data.get(symbol)
#                     if not stock_data_live:
#                         continue

#                     ltp = stock_data_live.get('ltp', 0)
#                     day_high = stock_data_live.get('high', 0)
#                     day_low = stock_data_live.get('low', 0)
#                     volume = stock_data_live.get('volume', 0)

#                     if volume < MIN_VOLUME:
#                         continue

#                     # <<< NEW: 5% DAY RANGE FILTER >>>
#                     if not self._day_range_ok(day_high, day_low):
#                         logger.info(f"RETEST ({self.account.user.username}): {symbol} day-range >5% – skipped.")
#                         continue
#                     # <<< END NEW >>>

#                     # <<< NEW: % CHANGE FILTER (LONG) >>>
#                     stock_info = change_map.get(symbol, {})
#                     stock_change = stock_info.get('change', 0.0)
#                     index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
#                     index_info = change_map.get(index_symbol, {}) if index_symbol else {}
#                     index_change = index_info.get('change', 0.0)
#                     if not (stock_change > 0 and index_change > 0):
#                         logger.info(f"RETEST ({self.account.user.username}): LONG {symbol} blocked – stock Δ={stock_change:.2f}%, index Δ={index_change:.2f}%")
#                         continue
#                     # <<< END NEW >>>

#                     stock_vol = self.volatility_mapping.get(symbol, 0) / 100
#                     retest_threshold = day_high * (1 - RETEST_PERCENTAGE * stock_vol)
#                     is_retest = ltp <= retest_threshold

#                     logger.info(
#                         f"RETEST ({self.account.user.username}): Checking LONG retest for {symbol}: "
#                         f"high={day_high:.2f}, ltp={ltp:.2f}, vol={stock_vol*100:.2f}%, threshold={retest_threshold:.2f}, "
#                         f"is_retest={is_retest}, volume={volume}"
#                     )

#                     if is_retest:
#                         limits = circuit_limits.get(symbol)
#                         if limits and ltp >= limits.get('upper', float('inf')):
#                             logger.warning(f"RETEST ({self.account.user.username}): LONG for {symbol} blocked. Upper circuit.")
#                             continue

#                         if index_symbol:
#                             allowed_index = self.check_and_increment_index_trade_count(index_symbol)
#                             if not allowed_index:
#                                 logger.warning(f"RETEST ({self.account.user.username}): Index limit reached for {index_symbol}.")
#                                 redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
#                                 continue

#                         if redis_client.sadd(self.monitored_symbols_key, symbol):
#                             if self.check_and_increment_trade_count('BUY'):
#                                 try:
#                                     self.place_algo_trade(symbol, ltp, 'BUY')
#                                 except Exception:
#                                     logger.exception(f"RETEST ({self.account.user.username}): Exception after LONG checks for {symbol}")
#                             else:
#                                 logger.warning(f"RETEST ({self.account.user.username}): LONG trade limit reached.")
#                                 redis_client.sadd(self.limit_reached_key, 'BUY')
#                                 self._check_total_limit()
#                                 redis_client.srem(self.monitored_symbols_key, symbol)
#                                 if index_symbol:
#                                     self._decrement_index_trade_count(index_symbol)
#                         else:
#                             logger.info(f"RETEST ({self.account.user.username}): {symbol} already monitored.")

#             # --- SHORTS ---
#             if now_time >= TRADING_START_TIME and 'SELL' not in limit_flags:
#                 logger.info(f"RETEST ({self.account.user.username}): Checking for SHORT retests. Time: {now_time}")
#                 short_candidates = get_sector_candidates('bottom_sectors', 'top_losers', False)

#                 for stock_data in short_candidates:
#                     symbol = stock_data.get('symbol')
#                     if symbol in today_traded_symbols or symbol in currently_monitored:
#                         continue

#                     stock_data_live = live_ohlc_data.get(symbol)
#                     if not stock_data_live:
#                         continue

#                     ltp = stock_data_live.get('ltp', 0)
#                     day_low = stock_data_live.get('low', 0)
#                     day_high = stock_data_live.get('high', 0)
#                     volume = stock_data_live.get('volume', 0)

#                     if volume < MIN_VOLUME:
#                         continue

#                     # <<< NEW: 5% DAY RANGE FILTER >>>
#                     if not self._day_range_ok(day_high, day_low):
#                         logger.info(f"RETEST ({self.account.user.username}): {symbol} day-range >5% – skipped.")
#                         continue
#                     # <<< END NEW >>>

#                     # <<< NEW: % CHANGE FILTER (SHORT) >>>
#                     stock_info = change_map.get(symbol, {})
#                     stock_change = stock_info.get('change', 0.0)
#                     index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
#                     index_info = change_map.get(index_symbol, {}) if index_symbol else {}
#                     index_change = index_info.get('change', 0.0)
#                     if not (stock_change < 0 and index_change < 0):
#                         logger.info(f"RETEST ({self.account.user.username}): SHORT {symbol} blocked – stock Δ={stock_change:.2f}%, index Δ={index_change:.2f}%")
#                         continue
#                     # <<< END NEW >>>

#                     stock_vol = self.volatility_mapping.get(symbol, 0) / 100
#                     retest_threshold = day_low * (1 + RETEST_PERCENTAGE * stock_vol)
#                     is_retest = ltp >= retest_threshold

#                     logger.info(
#                         f"RETEST ({self.account.user.username}): Checking SHORT retest for {symbol}: "
#                         f"low={day_low:.2f}, ltp={ltp:.2f}, vol={stock_vol*100:.2f}%, threshold={retest_threshold:.2f}, "
#                         f"is_retest={is_retest}, volume={volume}"
#                     )

#                     if is_retest:
#                         limits = circuit_limits.get(symbol)
#                         if limits and ltp <= limits.get('lower', -float('inf')):
#                             logger.warning(f"RETEST ({self.account.user.username}): SHORT for {symbol} blocked. Lower circuit.")
#                             continue

#                         if index_symbol:
#                             allowed_index = self.check_and_increment_index_trade_count(index_symbol)
#                             if not allowed_index:
#                                 logger.warning(f"RETEST ({self.account.user.username}): Index limit reached for {index_symbol}.")
#                                 redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
#                                 continue

#                         if redis_client.sadd(self.monitored_symbols_key, symbol):
#                             if self.check_and_increment_trade_count('SELL'):
#                                 try:
#                                     self.place_algo_trade(symbol, ltp, 'SELL')
#                                 except Exception:
#                                     logger.exception(f"RETEST ({self.account.user.username}): Exception after SHORT checks for {symbol}")
#                             else:
#                                 logger.warning(f"RETEST ({self.account.user.username}): SHORT trade limit reached.")
#                                 redis_client.sadd(self.limit_reached_key, 'SELL')
#                                 self._check_total_limit()
#                                 redis_client.srem(self.monitored_symbols_key, symbol)
#                                 if index_symbol:
#                                     self._decrement_index_trade_count(index_symbol)
#                         else:
#                             logger.info(f"RETEST ({self.account.user.username}): {symbol} already monitored.")

#         except Exception as e:
#             logger.error(f"RETEST ({self.account.user.username}): Error in check_for_retests: {e}", exc_info=True)

#     def _check_total_limit(self):
#         today_str = datetime.now(IST).date().isoformat()
#         buy_count = int(redis_client.get(f"retest_trade_count:{self.account.id}:{today_str}:BUY") or 0)
#         sell_count = int(redis_client.get(f"retest_trade_count:{self.account.id}:{today_str}:SELL") or 0)
#         if (buy_count + sell_count) >= (MAX_LONG_TRADES + MAX_SHORT_TRADES):
#             redis_client.sadd(self.limit_reached_key, 'TOTAL')
#             logger.warning(f"RETEST ({self.account.user.username}): TOTAL trade limit reached.")

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
#     def place_order_with_retry(self, **kwargs):
#         return self.kite.place_order(**kwargs)

#     def place_algo_trade(self, symbol, ltp, transaction_type):
#         trade = None
#         try:
#             quantity = math.floor(PER_TRADE_CAPITAL / ltp)
#             if quantity == 0:
#                 self._handle_failed_placement(None, transaction_type, reason="Insufficient capital")
#                 return

#             with transaction.atomic():
#                 trade = AlgoTrade.objects.create(
#                     account=self.account,
#                     symbol=symbol,
#                     transaction_type=transaction_type,
#                     entry_price=ltp,
#                     quantity=quantity,
#                     status='PENDING_ENTRY',
#                     strategy='RETEST_BREAKOUT'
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
#             logger.info(f"RETEST ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

#         except TokenException as e:
#             logger.critical(f"RETEST ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
#             self.is_running = False
#             self._handle_failed_placement(trade, transaction_type, reason="TokenException")
#         except (GeneralException, OrderException) as e:
#             logger.error(f"RETEST ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
#             self._handle_failed_placement(trade, transaction_type, reason="BrokerException")
#         except Exception as e:
#             logger.error(f"RETEST ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
#             self._handle_failed_placement(trade, transaction_type, reason="UnhandledException")

#     def _handle_failed_placement(self, trade, transaction_type, reason=""):
#         logger.warning(f"RETEST ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")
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
#             try:
#                 redis_client.decr(f"retest_trade_count:{self.account.id}:{today_str}:{transaction_type}")
#             except Exception:
#                 pass

#             try:
#                 idx = None
#                 if trade and getattr(trade, 'index_symbol', None):
#                     idx = trade.index_symbol
#                 if not idx and trade and trade.id:
#                     t = AlgoTrade.objects.filter(id=trade.id).first()
#                     idx = t.index_symbol if t else None
#                 if idx:
#                     self._decrement_index_trade_count(idx)
#             except Exception:
#                 pass

#             if trade and getattr(trade, 'symbol', None):
#                 redis_client.srem(self.monitored_symbols_key, trade.symbol)

#         except Exception as e:
#             logger.critical(f"RETEST ({self.account.user.username}): CRITICAL: DB rollback failed: {e}", exc_info=True)

#     @transaction.atomic
#     def reconcile_trades(self):
#         pending_trades = AlgoTrade.objects.select_for_update().filter(
#             account=self.account,
#             status__in=['PENDING_ENTRY', 'PENDING_EXIT'],
#             strategy='RETEST_BREAKOUT'
#         )

#         if not pending_trades.exists():
#             return

#         logger.info(f"RETEST ({self.account.user.username}): Starting reconciliation sweep for {pending_trades.count()} pending trades.")

#         for trade in pending_trades:
#             order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id

#             if not order_id:
#                 logger.warning(f"RETEST ({self.account.user.username}): Trade {trade.id} status={trade.status} but no order_id found. Setting to FAILED.")
#                 trade.status = 'FAILED'
#                 trade.save()
#                 continue

#             try:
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
#                             trade.save()
#                             self.open_trades[trade.id] = trade
#                             redis_client.srem(self.monitored_symbols_key, trade.symbol)
#                             logger.info(f"RETEST ({self.account.user.username}): ENTRY reconciled to OPEN for {trade.symbol}.")
#                         else:
#                             self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but filled quantity is zero.")
#                     elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
#                         self._handle_failed_placement(trade, trade.transaction_type, reason=f"Order {last_order.get('status')} on entry.")

#                 elif trade.status == 'PENDING_EXIT':
#                     if last_order.get('status') == 'COMPLETE':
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
#                             pipe.delete(f"retest_exit_lock_{trade.id}")
#                             pipe.execute()
#                             logger.info(f"RETEST ({self.account.user.username}): EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
#                         else:
#                             trade.status = 'OPEN'
#                             trade.exit_order_id = None
#                             trade.save()
#                             redis_client.srem(self.exiting_trades_key, trade.id)
#                             redis_client.delete(f"retest_exit_lock_{trade.id}")
#                             logger.warning(f"RETEST ({self.account.user.username}): EXIT order completed with 0 fill. Reverted {trade.symbol} to OPEN.")
#                     elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
#                         trade.status = 'OPEN'
#                         trade.exit_order_id = None
#                         trade.save()
#                         redis_client.srem(self.exiting_trades_key, trade.id)
#                         redis_client.delete(f"retest_exit_lock_{trade.id}")
#                         logger.warning(f"RETEST ({self.account.user.username}): EXIT order {last_order.get('status')}. Reverted {trade.symbol} to OPEN.")

#             except TokenException as e:
#                 logger.critical(f"RETEST ({self.account.user.username}): TOKEN EXPIRED during reconcile. Stopping thread. {e}")
#                 self.is_running = False
#                 break
#             except Exception as e:
#                 logger.error(f"RETEST ({self.account.user.username}): Reconcile error for trade {trade.id}: {e}", exc_info=True)

#     def monitor_trades(self):
#         try:
#             open_trades_list = list(self.open_trades.values())
#             if not open_trades_list:
#                 return

#             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
#             if not live_ohlc_data:
#                 logger.warning(f"RETEST ({self.account.user.username}): Could not fetch live_ohlc_data for monitoring.")
#                 return

#             unrealized_pnl = 0
#             exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

#             for trade in open_trades_list:
#                 stock_data = live_ohlc_data.get(trade.symbol)
#                 ltp = stock_data.get('ltp') if stock_data else trade.entry_price

#                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
#                 unrealized_pnl += pnl

#                 if str(trade.id) in exiting_trade_ids:
#                     continue

#                 if stock_data:
#                     self.monitor_stock_exit(trade, stock_data)

#             self._check_pnl_exit_conditions(unrealized_pnl)

#         except Exception as e:
#             logger.error(f"RETEST ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

#     def _check_pnl_exit_conditions(self, unrealized_pnl):
#         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
#         net_pnl = realized_pnl + unrealized_pnl

#         if net_pnl >= DAILY_PROFIT_TARGET:
#             logger.warning(f"RETEST ({self.account.user.username}): Daily P&L target reached ({DAILY_PROFIT_TARGET:.2f}). Net P&L: {net_pnl:.2f}. Exiting all.")
#             redis_client.sadd(self.limit_reached_key, 'TOTAL')
#             for trade in list(self.open_trades.values()):
#                 self.exit_trade(trade, "Daily P&L Target")

#     def monitor_stock_exit(self, trade, stock_data):
#         try:
#             stock_ltp = stock_data.get('ltp')
#             day_high = stock_data.get('high')
#             day_low = stock_data.get('low')

#             if trade.transaction_type == 'BUY':
#                 trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
#                 target = trade.entry_price * (1 + TARGET_PERCENTAGE)
#                 trailing_sl = trade.high_water_mark * (1 - TRAILING_SL_PERCENTAGE)

#                 if stock_ltp <= day_low:
#                     self.exit_trade(trade, "Day Low Stop")
#                     return

#                 if stock_ltp >= target:
#                     self.exit_trade(trade, "Target Hit")
#                 elif stock_ltp <= trailing_sl:
#                     self.exit_trade(trade, "Trailing SL Hit")
#             else:
#                 trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
#                 target = trade.entry_price * (1 - TARGET_PERCENTAGE)
#                 trailing_sl = trade.low_water_mark * (1 + TRAILING_SL_PERCENTAGE)

#                 if stock_ltp >= day_high:
#                     self.exit_trade(trade, "Day High Stop")
#                     return

#                 if stock_ltp <= target:
#                     self.exit_trade(trade, "Target Hit")
#                 elif stock_ltp >= trailing_sl:
#                     self.exit_trade(trade, "Trailing SL Hit")
#         except Exception as e:
#             logger.error(f"RETEST ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

#     def exit_trade(self, trade, reason=""):
#         lock_key = f"retest_exit_lock_{trade.id}"
#         if redis_client.set(lock_key, 'locked', nx=True, ex=60):
#             try:
#                 redis_client.sadd(self.exiting_trades_key, trade.id)
#                 exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'

#                 with transaction.atomic():
#                     trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
#                     if trade_to_update.status != 'OPEN':
#                         logger.warning(f"RETEST ({self.account.user.username}): Skipping exit for {trade.symbol}. Status is already {trade_to_update.status}")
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
#                     logger.info(f"RETEST ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
#             except AlgoTrade.DoesNotExist:
#                 logger.error(f"RETEST ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
#                 self.open_trades.pop(trade.id, None)
#                 redis_client.delete(lock_key)
#             except Exception as e:
#                 logger.error(f"RETEST ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
#                 redis_client.srem(self.exiting_trades_key, trade.id)
#                 redis_client.delete(lock_key)

#     def _batch_update_watermarks(self):
#         if self.open_trades and time.time() - self.last_watermark_update_time > 3:
#             trades_to_update = [t for t in self.open_trades.values() if t.status == 'OPEN']
#             if not trades_to_update:
#                 return
#             try:
#                 AlgoTrade.objects.bulk_update(
#                     trades_to_update,
#                     ['high_water_mark', 'low_water_mark']
#                 )
#                 self.last_watermark_update_time = time.time()
#                 logger.debug(f"RETEST ({self.account.user.username}): Batch updated watermarks.")
#             except Exception as e:
#                 logger.error(f"RETEST ({self.account.user.username}): Error during batch watermark update: {e}")

#     def run(self):
#         if not self.is_running:
#             return
#         logger.info(f"RETEST: Starting retest breakout thread for user {self.account.user.username}")

#         while self.is_running:
#             try:
#                 now_ts = time.time()
#                 self.daily_reset()

#                 if now_ts - self.last_settings_refresh_time > 60:
#                     self.account.refresh_from_db()
#                     self.last_settings_refresh_time = now_ts

#                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
#                     self.reconcile_trades()
#                     self.last_reconcile_time = now_ts

#                 if is_trading_window_open(self.account):
#                     circuit_limits = self._get_redis_json('circuit_limits', {})
#                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
#                     limit_flags = self._get_redis_set(self.limit_reached_key)

#                     # <<< NEW: TIME-BASED ENTRY & SQUARE-OFF >>>
#                     if self._is_after_no_new_entry():
#                         logger.info(f"RETEST ({self.account.user.username}): Past 2:30 PM – new entries blocked.")
#                     else:
#                         self.check_for_retests(today_traded_symbols, limit_flags, circuit_limits)

#                     if self._is_square_off_time():
#                         sq_key = f"retest_sqoff_done:{self.account.id}:{self._now_ist().date()}"
#                         if not redis_client.get(sq_key):
#                             logger.warning(f"RETEST ({self.account.user.username}): 3:10 PM square-off triggered.")
#                             for trade in list(self.open_trades.values()):
#                                 if trade.status == 'OPEN':
#                                     self.exit_trade(trade, "EOD Square-Off")
#                             redis_client.setex(sq_key, 86400, "1")
#                     # <<< END NEW >>>

#                 self.monitor_trades()

#                 if now_ts - self.last_watermark_update_time > 3:
#                     self._batch_update_watermarks()
#                     self.last_watermark_update_time = now_ts

#                 time.sleep(getattr(settings, 'ALGO_LOOP_INTERVAL', 0.1))
#             except Account.DoesNotExist:
#                 logger.error(f"RETEST ({self.account.user.username}): Account no longer exists. Stopping thread.")
#                 self.is_running = False
#             except Exception as e:
#                 logger.critical(f"RETEST ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
#                 self.is_running = False

#         logger.info(f"RETEST: Stopping retest breakout thread for user {self.account.user.username}")


# class Command(BaseCommand):
#     help = 'Starts the Multi-Tenant Retest Breakout Algotrading Engine'

#     def handle(self, *args, **options):
#         self.stdout.write(self.style.SUCCESS("Starting Retest Breakout Algotrading Engine..."))

#         def signal_handler(sig, frame):
#             self.stdout.write(self.style.WARNING('Shutdown signal received. Stopping threads gracefully...'))
#             shutdown_event.set()

#         signal.signal(signal.SIGINT, signal_handler)
#         signal.signal(signal.SIGTERM, signal_handler)

#         with ThreadPoolExecutor(max_workers=100) as executor:
#             while not shutdown_event.is_set():
#                 self.stdout.write("Checking for active retest clients...")
#                 try:
#                     with master_lock:
#                         potential_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
#                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
#                         active_account_ids = {acc.id for acc in active_accounts}

#                         for account_id, client_data in list(running_client_threads.items()):
#                             if account_id not in active_account_ids or not client_data['instance'].is_running:
#                                 self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
#                                 client_data['instance'].is_running = False
#                                 del running_client_threads[account_id]

#                         clients_to_launch = []
#                         for account in active_accounts:
#                             if account.id not in running_client_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing RETEST client for {account.user.username}...")
#                                     client_instance = RetestBreakoutClient(account)
#                                     if client_instance.is_running:
#                                         clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
#                                 except Exception as e:
#                                     logger.error(f"Failed to initialize RETEST client for account {account.id}: {e}", exc_info=True)

#                         for client_instance in clients_to_launch:
#                             self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

#                     self.stdout.write(f"Currently managing {len(running_client_threads)} retest clients.")

#                 except Exception as e:
#                     logger.error(f"RETEST: Error in main client management loop: {e}", exc_info=True)

#                 shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

#             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
#             for client_data in running_client_threads.values():
#                 client_data['instance'].is_running = False

#             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))
import logging
import threading
import time
import json
import math
import pytz
from datetime import datetime, time as dt_time, timedelta
from django.db import transaction
from django.utils import timezone

from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, OrderException

from trading.models import Account, AlgoTrade
from trading.utils import get_redis_connection, get_kite
from django.conf import settings

logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')

# Shared Redis client (module-level but connection is managed by trading.utils)
redis_client = get_redis_connection()

# Reconciliation / throttling constants
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND
RECONCILIATION_INTERVAL_SECONDS = 3

# Strategy constants (consider moving to settings or account-level overrides)
PER_TRADE_CAPITAL = 40000
DAILY_PROFIT_TARGET = PER_TRADE_CAPITAL * 0.04  # 4%
RETEST_PERCENTAGE = 0.60  # 60% of volatility
TARGET_PERCENTAGE = 0.015  # 1.5%
TRAILING_SL_PERCENTAGE = 0.015  # 1.5%
MAX_LONG_TRADES = 6
MAX_SHORT_TRADES = 6
TOP_SECTORS_N = 3
TOP_STOCKS_PER_SECTOR = 5
MIN_VOLUME = 2500
TRADING_START_TIME = dt_time(10, 30, 0)  # 10:30 AM IST

# Time & range filters
NO_NEW_ENTRY_AFTER = dt_time(14, 30, 0)   # 2:30 PM IST
SQUARE_OFF_ALL_AT  = dt_time(15, 10, 0)   # 3:10 PM IST
MAX_DAY_RANGE_PCT  = 0.05                 # 5%


def _now_ist():
    """
    Return a timezone-aware datetime in IST.

    Handles both aware and naive datetimes returned by django.utils.timezone.now().
    If timezone.now() is naive we assume it's UTC and localize it to UTC before converting.
    """
    now = timezone.now()
    # If naive, assume it's in UTC (common in some deployments) and make it aware
    if timezone.is_naive(now):
        try:
            now = pytz.utc.localize(now)
        except Exception:
            # fallback: construct using utcnow and localize
            now = pytz.utc.localize(datetime.utcnow())
    # Convert to IST timezone-aware datetime
    return now.astimezone(IST)



def is_trading_window_open(account):
    now = _now_ist()
    # skip weekends
    if now.weekday() >= 5:
        return False
    trading_end_time = dt_time(15, 20, 0)
    return TRADING_START_TIME <= now.time() <= trading_end_time


class RetestBreakoutClient:
    """
    Per-account retest-breakout client.

    Usage:
        client = RetestBreakoutClient(account, client_registry=registry_dict)
        executor.submit(client.run)

    If `client_registry` is provided, the client will attempt to remove itself from
    the registry on clean stop.
    """

    def __init__(self, account: Account, client_registry: dict = None):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.volatility_mapping = getattr(settings, 'VOLATILITY_STOCK_MAPPING', {})

        # optional registry reference for automatic unregister on stop
        self.client_registry = client_registry

        # Redis keys (date-scoped)
        today_in_india = _now_ist().date()
        self.exiting_trades_key = f"retest_exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"retest_monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"retest_traded_symbols:{self.account.id}:{today_in_india}"
        self.limit_reached_key = f"retest_trade_limit_reached:{self.account.id}:{today_in_india}"
        self.token_expired_key = f"retest_token_expired:{self.account.id}"
        self.daily_pnl_key = f"retest_daily_pnl:{self.account.id}:{today_in_india.isoformat()}"

        # runtime state
        self.last_daily_check = None
        self.open_trades = {}  # trade.id -> AlgoTrade instance
        self.last_watermark_update_time = time.time()
        self.last_settings_refresh_time = time.time()
        self.last_reconcile_time = time.time()

        # sanity checks
        if not redis_client:
            logger.error(f"RETEST ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
            return

        if not getattr(self.account, 'algotrading_capital', None):
            logger.error(f"RETEST ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
            self.is_running = False
            return

        # Load DB state
        self._load_open_trades_from_db()
        self._sync_trade_counts_from_db()

    # ---------------------
    # Redis helpers
    # ---------------------
    def _get_redis_set(self, key):
        try:
            raw_set = redis_client.smembers(key) or set()
            return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
            return set()

    def _get_redis_json(self, key, default=None):
        try:
            raw = redis_client.get(key)
            if not raw:
                return default
            if isinstance(raw, bytes):
                raw = raw.decode('utf-8', errors='ignore')
            return json.loads(raw)
        except Exception:
            return default

    def _get_change_data(self) -> dict:
        """
        Return a mapping of symbol -> {'close','change','ltp'}.
        Tries 'live_ohlc_data' first, falls back to 'change' key if necessary.
        """
        try:
            data = self._get_redis_json('live_ohlc_data', None)
            if data is None:
                # fallback to legacy 'change' key which may be just numeric changes per symbol
                raw = redis_client.get('change')
                if not raw:
                    return {}
                if isinstance(raw, bytes):
                    try:
                        data = json.loads(raw.decode('utf-8'))
                    except Exception:
                        return {}
                elif isinstance(raw, str):
                    try:
                        data = json.loads(raw)
                    except Exception:
                        return {}
                else:
                    return {}

            if not isinstance(data, dict):
                return {}

            def to_float(x):
                try:
                    return float(x) if x is not None and x != '' else None
                except Exception:
                    return None

            result = {}
            for sym, item in data.items():
                sym = str(sym)
                if not isinstance(item, dict):
                    # treat item as numeric change
                    change_val = to_float(item)
                    result[sym] = {'close': None, 'change': change_val, 'ltp': None}
                    continue

                close = to_float(item.get('close'))
                change = to_float(item.get('change'))
                ltp = to_float(item.get('ltp') or item.get('last_price') or item.get('lastPrice'))
                result[sym] = {'close': close, 'change': change, 'ltp': ltp}
            return result
        except Exception as e:
            logger.debug(f"RETEST ({self.account.user.username}): _get_change_data error: {e}", exc_info=True)
            return {}

    # ---------------------
    # DB sync / init
    # ---------------------
    def _load_open_trades_from_db(self):
        """Load OPEN/PENDING trades for this account into memory."""
        try:
            open_trades_in_db = AlgoTrade.objects.filter(
                account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], strategy='RETEST_BREAKOUT'
            )
            for trade in open_trades_in_db:
                self.open_trades[trade.id] = trade
            if open_trades_in_db.exists():
                logger.info(f"RETEST ({self.account.user.username}): Loaded {len(self.open_trades)} open/pending trades from DB.")
        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Could not load open trades from DB: {e}", exc_info=True)

    def _sync_trade_counts_from_db(self):
        today_in_india = _now_ist().date()
        try:
            self.account.refresh_from_db()
        except Exception:
            pass

        if getattr(self.account, 'last_trade_date', None) != today_in_india:
            # new trading day for account
            try:
                self.account.last_trade_date = today_in_india
                self.account.buy_trades_today = 0
                self.account.sell_trades_today = 0
                self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
                redis_client.delete(self.limit_reached_key)
                redis_client.set(self.daily_pnl_key, 0, ex=86400)
                logger.info(f"RETEST ({self.account.user.username}): New trading day. Resetting trade counts.")
            except Exception as e:
                logger.error(f"RETEST ({self.account.user.username}): Failed to reset trade counts: {e}", exc_info=True)
        else:
            start_of_day = timezone.make_aware(datetime.combine(today_in_india, dt_time.min), IST)
            closed_trades = AlgoTrade.objects.filter(account=self.account, status='CLOSED', exit_time__gte=start_of_day)
            realized_pnl = sum((trade.pnl or 0) for trade in closed_trades)
            try:
                redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
                logger.info(f"RETEST ({self.account.user.username}): Synced today's realized P&L to Redis: {realized_pnl:.2f}")
            except Exception:
                pass

        try:
            redis_client.set(f"retest_trade_count:{self.account.id}:{today_in_india.isoformat()}:BUY", getattr(self.account, 'buy_trades_today', 0))
            redis_client.set(f"retest_trade_count:{self.account.id}:{today_in_india.isoformat()}:SELL", getattr(self.account, 'sell_trades_today', 0))
            logger.info(f"RETEST ({self.account.user.username}): Synced trade counts from DB to Redis.")
        except Exception:
            pass

    def daily_reset(self):
        today_in_india = _now_ist().date()
        reset_flag_key = f"retest_daily_reset_flag:{self.account.id}:{today_in_india}"
        try:
            if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
                logger.info(f"RETEST ({self.account.user.username}): First run of the day. Performing daily reset.")
                keys_to_delete = [
                    self.exiting_trades_key, self.monitored_symbols_key,
                    self.token_expired_key,
                    f"retest_traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
                    f"retest_trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
                ]
                redis_client.delete(*keys_to_delete)
                logger.info(f"RETEST ({self.account.user.username}): Daily Redis reset complete.")
        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Redis connection error during daily reset: {e}", exc_info=True)

    # ---------------------
    # Trade count helpers
    # ---------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_trade_count(self, trade_type):
        key = f"retest_trade_count:{self.account.id}:{_now_ist().date().isoformat()}:{trade_type}"
        max_trades = MAX_LONG_TRADES if trade_type == 'BUY' else MAX_SHORT_TRADES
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
        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
            return False

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_index_trade_count(self, index_symbol):
        if not index_symbol:
            return True
        today = _now_ist().date().isoformat()
        key = f"retest_index_trade_count:{self.account.id}:{today}:{index_symbol}"
        max_trades = 2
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
        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Redis error in check_and_increment_index_trade_count: {e}")
            return False

    def _decrement_index_trade_count(self, index_symbol):
        if not index_symbol:
            return
        today = _now_ist().date().isoformat()
        key = f"retest_index_trade_count:{self.account.id}:{today}:{index_symbol}"
        try:
            val = redis_client.get(key)
            if val and int(val) > 0:
                redis_client.decr(key)
        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Failed to decrement index trade count for {index_symbol}: {e}")

    # ---------------------
    # Main strategy checks (retests)
    # ---------------------
    def check_for_retests(self, today_traded_symbols, limit_flags, circuit_limits):
        try:
            if 'TOTAL' in limit_flags:
                return

            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            if not live_ohlc_data:
                return

            now_time = _now_ist().time()
            currently_monitored = self._get_redis_set(self.monitored_symbols_key)
            change_map = self._get_change_data()

            def get_sector_candidates(sector_key, stock_movers_key, is_long):
                sectors = self._get_redis_json(sector_key, [])[:TOP_SECTORS_N]
                all_movers = self._get_redis_json(stock_movers_key, [])
                candidates = []
                allowed_sectors = {s['symbol'] for s in sectors if isinstance(s, dict) and 'symbol' in s}
                for sector in allowed_sectors:
                    sector_movers = sorted(
                        [m for m in all_movers if m.get('sector') == sector],
                        key=lambda x: x.get('change', 0),
                        reverse=is_long
                    )[:TOP_STOCKS_PER_SECTOR]
                    candidates.extend(sector_movers)
                logger.info(f"RETEST ({self.account.user.username}): Fetched {len(candidates)} candidates from {sector_key}.")
                return candidates

            # LONGS
            if now_time >= TRADING_START_TIME and 'BUY' not in limit_flags:
                logger.info(f"RETEST ({self.account.user.username}): Checking for LONG retests. Time: {now_time}")
                long_candidates = get_sector_candidates('top_sectors', 'top_gainers', True)

                for stock_data in long_candidates:
                    symbol = stock_data.get('symbol')
                    if not symbol:
                        continue
                    if symbol in today_traded_symbols or symbol in currently_monitored:
                        continue

                    stock_data_live = live_ohlc_data.get(symbol)
                    if not stock_data_live:
                        continue

                    ltp = stock_data_live.get('ltp') or 0
                    day_high = stock_data_live.get('high') or 0
                    day_low = stock_data_live.get('low') or 0
                    volume = stock_data_live.get('volume') or 0

                    if volume < MIN_VOLUME:
                        continue

                    if not self._day_range_ok(day_high, day_low):
                        logger.info(f"RETEST ({self.account.user.username}): {symbol} day-range >{MAX_DAY_RANGE_PCT*100}% – skipped.")
                        continue

                    stock_info = change_map.get(symbol, {})
                    stock_change = stock_info.get('change', 0.0) or 0.0
                    index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                    index_info = change_map.get(index_symbol, {}) if index_symbol else {}
                    index_change = index_info.get('change', 0.0) or 0.0
                    if not (stock_change > 0 and index_change > 0):
                        logger.info(f"RETEST ({self.account.user.username}): LONG {symbol} blocked – stock Δ={stock_change:.2f}%, index Δ={index_change:.2f}%")
                        continue

                    stock_vol = (self.volatility_mapping.get(symbol, 0) or 0) / 100.0
                    retest_threshold = day_high * (1 - RETEST_PERCENTAGE * stock_vol)
                    is_retest = (ltp or 0) <= retest_threshold

                    logger.info(
                        f"RETEST ({self.account.user.username}): Checking LONG retest for {symbol}: "
                        f"high={day_high:.2f}, ltp={ltp:.2f}, vol={stock_vol*100:.2f}%, threshold={retest_threshold:.2f}, is_retest={is_retest}, volume={volume}"
                    )

                    if is_retest:
                        limits = circuit_limits.get(symbol, {})
                        if limits and ltp >= limits.get('upper', float('inf')):
                            logger.warning(f"RETEST ({self.account.user.username}): LONG for {symbol} blocked. Upper circuit.")
                            continue

                        if index_symbol:
                            allowed_index = self.check_and_increment_index_trade_count(index_symbol)
                            if not allowed_index:
                                logger.warning(f"RETEST ({self.account.user.username}): Index limit reached for {index_symbol}.")
                                redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
                                continue

                        if redis_client.sadd(self.monitored_symbols_key, symbol):
                            if self.check_and_increment_trade_count('BUY'):
                                try:
                                    self.place_algo_trade(symbol, ltp, 'BUY')
                                except Exception:
                                    logger.exception(f"RETEST ({self.account.user.username}): Exception after LONG checks for {symbol}")
                            else:
                                logger.warning(f"RETEST ({self.account.user.username}): LONG trade limit reached.")
                                redis_client.sadd(self.limit_reached_key, 'BUY')
                                self._check_total_limit()
                                redis_client.srem(self.monitored_symbols_key, symbol)
                                if index_symbol:
                                    self._decrement_index_trade_count(index_symbol)
                        else:
                            logger.info(f"RETEST ({self.account.user.username}): {symbol} already monitored.")

            # SHORTS
            if now_time >= TRADING_START_TIME and 'SELL' not in limit_flags:
                logger.info(f"RETEST ({self.account.user.username}): Checking for SHORT retests. Time: {now_time}")
                short_candidates = get_sector_candidates('bottom_sectors', 'top_losers', False)

                for stock_data in short_candidates:
                    symbol = stock_data.get('symbol')
                    if not symbol:
                        continue
                    if symbol in today_traded_symbols or symbol in currently_monitored:
                        continue

                    stock_data_live = live_ohlc_data.get(symbol)
                    if not stock_data_live:
                        continue

                    ltp = stock_data_live.get('ltp') or 0
                    day_low = stock_data_live.get('low') or 0
                    day_high = stock_data_live.get('high') or 0
                    volume = stock_data_live.get('volume') or 0

                    if volume < MIN_VOLUME:
                        continue

                    if not self._day_range_ok(day_high, day_low):
                        logger.info(f"RETEST ({self.account.user.username}): {symbol} day-range >{MAX_DAY_RANGE_PCT*100}% – skipped.")
                        continue

                    stock_info = change_map.get(symbol, {})
                    stock_change = stock_info.get('change', 0.0) or 0.0
                    index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                    index_info = change_map.get(index_symbol, {}) if index_symbol else {}
                    index_change = index_info.get('change', 0.0) or 0.0
                    if not (stock_change < 0 and index_change < 0):
                        logger.info(f"RETEST ({self.account.user.username}): SHORT {symbol} blocked – stock Δ={stock_change:.2f}%, index Δ={index_change:.2f}%")
                        continue

                    stock_vol = (self.volatility_mapping.get(symbol, 0) or 0) / 100.0
                    retest_threshold = day_low * (1 + RETEST_PERCENTAGE * stock_vol)
                    is_retest = (ltp or 0) >= retest_threshold

                    logger.info(
                        f"RETEST ({self.account.user.username}): Checking SHORT retest for {symbol}: "
                        f"low={day_low:.2f}, ltp={ltp:.2f}, vol={stock_vol*100:.2f}%, threshold={retest_threshold:.2f}, is_retest={is_retest}, volume={volume}"
                    )

                    if is_retest:
                        limits = circuit_limits.get(symbol, {})
                        if limits and ltp <= limits.get('lower', -float('inf')):
                            logger.warning(f"RETEST ({self.account.user.username}): SHORT for {symbol} blocked. Lower circuit.")
                            continue

                        if index_symbol:
                            allowed_index = self.check_and_increment_index_trade_count(index_symbol)
                            if not allowed_index:
                                logger.warning(f"RETEST ({self.account.user.username}): Index limit reached for {index_symbol}.")
                                redis_client.sadd(self.limit_reached_key, f"INDEX:{index_symbol}")
                                continue

                        if redis_client.sadd(self.monitored_symbols_key, symbol):
                            if self.check_and_increment_trade_count('SELL'):
                                try:
                                    self.place_algo_trade(symbol, ltp, 'SELL')
                                except Exception:
                                    logger.exception(f"RETEST ({self.account.user.username}): Exception after SHORT checks for {symbol}")
                            else:
                                logger.warning(f"RETEST ({self.account.user.username}): SHORT trade limit reached.")
                                redis_client.sadd(self.limit_reached_key, 'SELL')
                                self._check_total_limit()
                                redis_client.srem(self.monitored_symbols_key, symbol)
                                if index_symbol:
                                    self._decrement_index_trade_count(index_symbol)
                        else:
                            logger.info(f"RETEST ({self.account.user.username}): {symbol} already monitored.")

        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Error in check_for_retests: {e}", exc_info=True)

    def _check_total_limit(self):
        today_str = _now_ist().date().isoformat()
        try:
            buy_count = int(redis_client.get(f"retest_trade_count:{self.account.id}:{today_str}:BUY") or 0)
            sell_count = int(redis_client.get(f"retest_trade_count:{self.account.id}:{today_str}:SELL") or 0)
            if (buy_count + sell_count) >= (MAX_LONG_TRADES + MAX_SHORT_TRADES):
                redis_client.sadd(self.limit_reached_key, 'TOTAL')
                logger.warning(f"RETEST ({self.account.user.username}): TOTAL trade limit reached.")
        except Exception:
            pass

    # ---------------------
    # Order placement / reconciliation / exit
    # ---------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        return self.kite.place_order(**kwargs)

    def _normalize_order_id(self, order_resp):
        """Normalize broker order response to a string order id for DB storage."""
        if order_resp is None:
            return None
        if isinstance(order_resp, dict):
            # common keys used by various brokers
            return str(order_resp.get('order_id') or order_resp.get('id') or order_resp)
        return str(order_resp)

    def place_algo_trade(self, symbol, ltp, transaction_type):
        trade = None
        try:
            if not ltp or ltp <= 0:
                self._handle_failed_placement(None, transaction_type, reason="Invalid LTP")
                return

            quantity = math.floor(PER_TRADE_CAPITAL / ltp)
            if quantity == 0:
                self._handle_failed_placement(None, transaction_type, reason="Insufficient capital")
                return

            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account,
                    symbol=symbol,
                    transaction_type=transaction_type,
                    entry_price=ltp,
                    quantity=quantity,
                    status='PENDING_ENTRY',
                    strategy='RETEST_BREAKOUT'
                )
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today += 1
                else:
                    account_to_update.sell_trades_today += 1
                account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
                self.account = account_to_update

            order_resp = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )

            order_id = self._normalize_order_id(order_resp)
            trade.entry_order_id = order_id
            trade.save(update_fields=['entry_order_id'])

            try:
                redis_client.sadd(self.traded_symbols_key, symbol)
            except Exception:
                pass

            logger.info(f"RETEST ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

        except TokenException as e:
            logger.critical(f"RETEST ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
            self.is_running = False
            self._handle_failed_placement(trade, transaction_type, reason="TokenException")
        except (GeneralException, OrderException) as e:
            logger.error(f"RETEST ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
            self._handle_failed_placement(trade, transaction_type, reason="BrokerException")
        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
            self._handle_failed_placement(trade, transaction_type, reason="UnhandledException")

    def _handle_failed_placement(self, trade, transaction_type, reason=""):
        logger.warning(f"RETEST ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")
        try:
            with transaction.atomic():
                if trade and getattr(trade, 'id', None):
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

            today_str = _now_ist().date().isoformat()
            try:
                redis_client.decr(f"retest_trade_count:{self.account.id}:{today_str}:{transaction_type}")
            except Exception:
                pass

            try:
                idx = None
                if trade and getattr(trade, 'index_symbol', None):
                    idx = trade.index_symbol
                if not idx and trade and getattr(trade, 'id', None):
                    t = AlgoTrade.objects.filter(id=trade.id).first()
                    idx = t.index_symbol if t else None
                if idx:
                    self._decrement_index_trade_count(idx)
            except Exception:
                pass

            if trade and getattr(trade, 'symbol', None):
                try:
                    redis_client.srem(self.monitored_symbols_key, trade.symbol)
                except Exception:
                    pass

        except Exception as e:
            logger.critical(f"RETEST ({self.account.user.username}): CRITICAL: DB rollback failed: {e}", exc_info=True)

    @transaction.atomic
    def reconcile_trades(self):
        pending_trades = AlgoTrade.objects.select_for_update().filter(
            account=self.account,
            status__in=['PENDING_ENTRY', 'PENDING_EXIT'],
            strategy='RETEST_BREAKOUT'
        )

        if not pending_trades.exists():
            return

        logger.info(f"RETEST ({self.account.user.username}): Starting reconciliation sweep for {pending_trades.count()} pending trades.")

        for trade in pending_trades:
            order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id
            if not order_id:
                logger.warning(f"RETEST ({self.account.user.username}): Trade {trade.id} status={trade.status} but no order_id found. Setting to FAILED.")
                trade.status = 'FAILED'
                trade.save()
                continue

            try:
                time.sleep(RECONCILE_SLEEP_PER_CALL)
                # broker's order_history expects the order id that was returned earlier
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}

                if trade.status == 'PENDING_ENTRY':
                    if last_order.get('status') == 'COMPLETE':
                        filled_quantity = last_order.get('filled_quantity', 0)
                        if filled_quantity > 0:
                            trade.status = 'OPEN'
                            trade.entry_price = last_order.get('average_price') or trade.entry_price
                            trade.quantity = min(trade.quantity, filled_quantity)
                            trade.high_water_mark = trade.entry_price
                            trade.low_water_mark = trade.entry_price
                            trade.save()
                            self.open_trades[trade.id] = trade
                            try:
                                redis_client.srem(self.monitored_symbols_key, trade.symbol)
                            except Exception:
                                pass
                            logger.info(f"RETEST ({self.account.user.username}): ENTRY reconciled to OPEN for {trade.symbol}.")
                        else:
                            self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but filled quantity is zero.")
                    elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                        self._handle_failed_placement(trade, trade.transaction_type, reason=f"Order {last_order.get('status')} on entry.")

                elif trade.status == 'PENDING_EXIT':
                    if last_order.get('status') == 'COMPLETE':
                        filled_quantity = last_order.get('filled_quantity', 0)
                        if filled_quantity > 0:
                            trade.status = 'CLOSED'
                            trade.exit_price = last_order.get('average_price') or trade.exit_price
                            trade.exit_time = timezone.now()
                            pnl = ((trade.exit_price - trade.entry_price) * trade.quantity) if trade.transaction_type == 'BUY' else ((trade.entry_price - trade.exit_price) * trade.quantity)
                            trade.pnl = pnl
                            trade.save()

                            try:
                                redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                            except Exception:
                                pass

                            self.open_trades.pop(trade.id, None)
                            try:
                                pipe = redis_client.pipeline()
                                pipe.srem(self.exiting_trades_key, trade.id)
                                pipe.delete(f"retest_exit_lock_{trade.id}")
                                pipe.execute()
                            except Exception:
                                pass

                            logger.info(f"RETEST ({self.account.user.username}): EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
                        else:
                            trade.status = 'OPEN'
                            trade.exit_order_id = None
                            trade.save()
                            try:
                                redis_client.srem(self.exiting_trades_key, trade.id)
                                redis_client.delete(f"retest_exit_lock_{trade.id}")
                            except Exception:
                                pass
                            logger.warning(f"RETEST ({self.account.user.username}): EXIT order completed with 0 fill. Reverted {trade.symbol} to OPEN.")
                    elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                        try:
                            redis_client.srem(self.exiting_trades_key, trade.id)
                            redis_client.delete(f"retest_exit_lock_{trade.id}")
                        except Exception:
                            pass
                        logger.warning(f"RETEST ({self.account.user.username}): EXIT order {last_order.get('status')}. Reverted {trade.symbol} to OPEN.")

            except TokenException as e:
                logger.critical(f"RETEST ({self.account.user.username}): TOKEN EXPIRED during reconcile. Stopping thread. {e}")
                self.is_running = False
                break
            except Exception as e:
                logger.error(f"RETEST ({self.account.user.username}): Reconcile error for trade {trade.id}: {e}", exc_info=True)

    def monitor_trades(self):
        try:
            open_trades_list = list(self.open_trades.values())
            if not open_trades_list:
                return

            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            if not live_ohlc_data:
                logger.warning(f"RETEST ({self.account.user.username}): Could not fetch live_ohlc_data for monitoring.")
                return

            unrealized_pnl = 0
            exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

            for trade in open_trades_list:
                stock_data = live_ohlc_data.get(trade.symbol)
                ltp = stock_data.get('ltp') if stock_data else trade.entry_price

                pnl = ((ltp - trade.entry_price) * trade.quantity) if trade.transaction_type == 'BUY' else ((trade.entry_price - ltp) * trade.quantity)
                unrealized_pnl += pnl

                if str(trade.id) in exiting_trade_ids:
                    continue

                if stock_data:
                    self.monitor_stock_exit(trade, stock_data)

            self._check_pnl_exit_conditions(unrealized_pnl)

        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

    def _check_pnl_exit_conditions(self, unrealized_pnl):
        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        net_pnl = realized_pnl + unrealized_pnl

        if net_pnl >= DAILY_PROFIT_TARGET:
            logger.warning(f"RETEST ({self.account.user.username}): Daily P&L target reached ({DAILY_PROFIT_TARGET:.2f}). Net P&L: {net_pnl:.2f}. Exiting all.")
            try:
                redis_client.sadd(self.limit_reached_key, 'TOTAL')
            except Exception:
                pass
            for trade in list(self.open_trades.values()):
                self.exit_trade(trade, "Daily P&L Target")

    def monitor_stock_exit(self, trade, stock_data):
        try:
            stock_ltp = stock_data.get('ltp')
            day_high = stock_data.get('high')
            day_low = stock_data.get('low')

            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
                target = trade.entry_price * (1 + TARGET_PERCENTAGE)
                trailing_sl = trade.high_water_mark * (1 - TRAILING_SL_PERCENTAGE)

                if stock_ltp <= day_low:
                    self.exit_trade(trade, "Day Low Stop")
                    return

                if stock_ltp >= target:
                    self.exit_trade(trade, "Target Hit")
                elif stock_ltp <= trailing_sl:
                    self.exit_trade(trade, "Trailing SL Hit")
            else:
                trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
                target = trade.entry_price * (1 - TARGET_PERCENTAGE)
                trailing_sl = trade.low_water_mark * (1 + TRAILING_SL_PERCENTAGE)

                if stock_ltp >= day_high:
                    self.exit_trade(trade, "Day High Stop")
                    return

                if stock_ltp <= target:
                    self.exit_trade(trade, "Target Hit")
                elif stock_ltp >= trailing_sl:
                    self.exit_trade(trade, "Trailing SL Hit")
        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

    def exit_trade(self, trade, reason=""):
        lock_key = f"retest_exit_lock_{trade.id}"
        # simple locking via redis
        try:
            if not redis_client.set(lock_key, 'locked', nx=True, ex=60):
                return
        except Exception:
            # if redis unavailable, fallback to local exit attempt (best-effort)
            pass

        try:
            try:
                redis_client.sadd(self.exiting_trades_key, trade.id)
            except Exception:
                pass

            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'

            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if trade_to_update.status != 'OPEN':
                    logger.warning(f"RETEST ({self.account.user.username}): Skipping exit for {trade.symbol}. Status is already {trade_to_update.status}")
                    try:
                        redis_client.srem(self.exiting_trades_key, trade.id)
                    except Exception:
                        pass
                    try:
                        redis_client.delete(lock_key)
                    except Exception:
                        pass
                    return

                order_resp = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )

                order_id = self._normalize_order_id(order_resp)
                trade_to_update.status = 'PENDING_EXIT'
                trade_to_update.exit_order_id = order_id
                trade_to_update.save()
                logger.info(f"RETEST ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
        except AlgoTrade.DoesNotExist:
            logger.error(f"RETEST ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
            self.open_trades.pop(trade.id, None)
            try:
                redis_client.delete(lock_key)
            except Exception:
                pass
        except TokenException as e:
            logger.critical(f"RETEST ({self.account.user.username}): TOKEN EXPIRED during exit. Stopping thread. {e}")
            self.is_running = False
            try:
                redis_client.srem(self.exiting_trades_key, trade.id)
            except Exception:
                pass
            try:
                redis_client.delete(lock_key)
            except Exception:
                pass
        except Exception as e:
            logger.error(f"RETEST ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
            try:
                redis_client.srem(self.exiting_trades_key, trade.id)
                redis_client.delete(lock_key)
            except Exception:
                pass

    def _batch_update_watermarks(self):
        if self.open_trades and time.time() - self.last_watermark_update_time > 3:
            trades_to_update = [t for t in self.open_trades.values() if t.status == 'OPEN']
            if not trades_to_update:
                return
            try:
                AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
                self.last_watermark_update_time = time.time()
                logger.debug(f"RETEST ({self.account.user.username}): Batch updated watermarks.")
            except Exception as e:
                logger.error(f"RETEST ({self.account.user.username}): Error during batch watermark update: {e}", exc_info=True)

    # ---------------------
    # run loop
    # ---------------------
    def run(self):
        if not self.is_running:
            return
        logger.info(f"RETEST: Starting retest breakout thread for user {self.account.user.username}")

        try:
            while self.is_running:
                now_ts = time.time()
                # daily / housekeeping
                self.daily_reset()

                if now_ts - self.last_settings_refresh_time > 60:
                    try:
                        self.account.refresh_from_db()
                    except Exception:
                        pass
                    self.last_settings_refresh_time = now_ts

                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts

                if is_trading_window_open(self.account):
                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
                    limit_flags = self._get_redis_set(self.limit_reached_key)

                    # Time-based entry blocking / square-off
                    if _now_ist().time() >= NO_NEW_ENTRY_AFTER:
                        logger.info(f"RETEST ({self.account.user.username}): Past {NO_NEW_ENTRY_AFTER} – new entries blocked.")
                    else:
                        self.check_for_retests(today_traded_symbols, limit_flags, circuit_limits)

                    if _now_ist().time() >= SQUARE_OFF_ALL_AT:
                        sq_key = f"retest_sqoff_done:{self.account.id}:{_now_ist().date()}"
                        if not redis_client.get(sq_key):
                            logger.warning(f"RETEST ({self.account.user.username}): {SQUARE_OFF_ALL_AT} square-off triggered.")
                            for trade in list(self.open_trades.values()):
                                if getattr(trade, 'status', None) == 'OPEN':
                                    self.exit_trade(trade, "EOD Square-Off")
                            try:
                                redis_client.setex(sq_key, 86400, "1")
                            except Exception:
                                pass

                # monitor & exits
                self.monitor_trades()

                # batch update DB watermarks periodically
                if now_ts - self.last_watermark_update_time > 3:
                    self._batch_update_watermarks()
                    self.last_watermark_update_time = now_ts

                time.sleep(getattr(settings, 'ALGO_LOOP_INTERVAL', 0.1))
        except Account.DoesNotExist:
            logger.error(f"RETEST ({self.account.user.username}): Account no longer exists. Stopping thread.")
            self.is_running = False
        except Exception as e:
            logger.critical(f"RETEST ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
            self.is_running = False
        finally:
            # unregister from registry if provided (best-effort)
            if self.client_registry is not None:
                try:
                    self.client_registry.pop(self.account.id, None)
                except Exception:
                    logger.exception(f"RETEST ({self.account.user.username}): Failed to unregister from client registry.")
            logger.info(f"RETEST: Stopping retest breakout thread for user {self.account.user.username}")

    def stop(self):
        """Stop the client loop (can be called from outside)."""
        self.is_running = False


# module exports
__all__ = ["RetestBreakoutClient"]
