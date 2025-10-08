# # # # import logging
# # # # import threading
# # # # import time
# # # # import json
# # # # import redis
# # # # import math
# # # # import pytz
# # # # from datetime import date, datetime, time as dt_time, timedelta
# # # # from concurrent.futures import ThreadPoolExecutor
# # # # import signal
# # # # import os
# # # # from django.core.management.base import BaseCommand
# # # # from django.db import transaction, OperationalError
# # # # from trading.models import Account, AlgoTrade
# # # # from trading.utils import get_redis_connection, get_kite
# # # # from django.conf import settings
# # # # from django.utils import timezone
# # # # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# # # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # # # from trading.option_trading_engine import OptionsTradingClient, cache_nfo_instruments_for_day
# # # # # from trading.retest_trading_engine import RetestBreakoutClient # Retest client kept commented out

# # # # # --- Logger Setup ---
# # # # logger = logging.getLogger(__name__)
# # # # IST = pytz.timezone('Asia/Kolkata')

# # # # # --- Redis Client ---
# # # # redis_client = get_redis_connection()

# # # # # --- Global State Management ---
# # # # running_client_threads = {}
# # # # master_cash_lock = threading.Lock()
# # # # running_option_client_threads = {}
# # # # master_option_lock = threading.Lock()
# # # # shutdown_event = threading.Event()
# # # # # Time to perform a low-frequency, API-based reconciliation for stuck trades
# # # # API_RECONCILIATION_INTERVAL_MINUTES = 4

# # # # def is_trading_window_open(account):
# # # #     """
# # # #     Checks if the current time is within the user-defined trading window.
# # # #     """
# # # #     now = datetime.now(IST)
# # # #     if not account.trading_start_time or not account.trading_end_time:
# # # #         return False
# # # #     return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5


# # # # class TradingClient:
# # # #     """
# # # #     Manages all CASH trading logic for a single client account.
# # # #     """
# # # #     def __init__(self, account):
# # # #         self.account = account
# # # #         self.kite = get_kite(account)
# # # #         self.lock = threading.Lock()
# # # #         self.is_running = True
# # # #         self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)
# # # #         # --- Redis Keys ---
# # # #         today_in_india = datetime.now(IST).date()
        
# # # #         # NOTE: Watchlist keys removed as logic now reads directly from global Redis lists
# # # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # # #         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
# # # #         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today_in_india}"
# # # #         self.limit_reached_key = f"trade_limit_reached:{self.account.id}"
# # # #         self.token_expired_key = f"token_expired:{self.account.id}"
# # # #         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today_in_india.isoformat()}"
# # # #         self.last_daily_check = None
# # # #         self.open_trades = {}
# # # #         self.last_watermark_update_time = time.time()
# # # #         self.last_settings_refresh_time = time.time()
# # # #         self.last_api_reconciliation_time = time.time()

# # # #         # Redis Pub/Sub for real-time order updates
# # # #         self.redis_pubsub = redis_client.pubsub()
# # # #         self.order_update_channel = f"order_updates:{self.account.id}"


# # # #         if not redis_client:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
# # # #             self.is_running = False
# # # #             return
# # # #         elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
# # # #             logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
# # # #             self.is_running = False
# # # #             return
        
# # # #         self._load_open_trades_from_db()
# # # #         self._sync_trade_counts_from_db()

# # # #     def _get_redis_set(self, key):
# # # #         """Safely gets a set from Redis."""
# # # #         try:
# # # #             raw_set = redis_client.smembers(key) or set()
# # # #             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# # # #         except redis.RedisError as e:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
# # # #             return set()

# # # #     def _get_redis_json(self, key, default=None):
# # # #         """Safely gets and decodes a JSON object from Redis."""
# # # #         try:
# # # #             raw = redis_client.get(key)
# # # #             return json.loads(raw) if raw else default
# # # #         except (redis.RedisError, json.JSONDecodeError, TypeError):
# # # #             return default

# # # #     def _load_open_trades_from_db(self):
# # # #         """Loads any trades marked as 'OPEN' from the DB into memory on startup."""
# # # #         try:
# # # #             open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status='OPEN')
# # # #             for trade in open_trades_in_db:
# # # #                 self.open_trades[trade.id] = trade
# # # #             if open_trades_in_db.exists():
# # # #                 logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open trades from DB.")
# # # #         except Exception as e:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Could not load open trades from DB: {e}")

# # # #     def _sync_trade_counts_from_db(self):
# # # #         """Syncs the daily trade counts from the database to Redis on startup."""
# # # #         today_in_india = datetime.now(IST).date()
# # # #         self.account.refresh_from_db()

# # # #         if self.account.last_trade_date != today_in_india:
# # # #             self.account.last_trade_date = today_in_india
# # # #             self.account.buy_trades_today = 0
# # # #             self.account.sell_trades_today = 0
# # # #             self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
# # # #             redis_client.delete(self.limit_reached_key)
# # # #             redis_client.set(self.daily_pnl_key, 0, ex=86400) # Reset P&L key
# # # #             logger.info(f"ALGO ({self.account.user.username}): New trading day. Resetting trade counts.")
# # # #         else:
# # # #             start_of_day = IST.localize(datetime.combine(today_in_india, dt_time.min))
# # # #             closed_trades = AlgoTrade.objects.filter(
# # # #                 account=self.account, status='CLOSED', exit_time__gte=start_of_day
# # # #             )
# # # #             realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
# # # #             redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
# # # #             logger.info(f"ALGO ({self.account.user.username}): Synced today's realized P&L to Redis: {realized_pnl:.2f}")

# # # #         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:BUY", self.account.buy_trades_today)
# # # #         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:SELL", self.account.sell_trades_today)
# # # #         logger.info(f"ALGO ({self.account.user.username}): Synced trade counts from DB to Redis (BUY: {self.account.buy_trades_today}, SELL: {self.account.sell_trades_today}).")

# # # #     def daily_reset(self):
# # # #         """Resets non-persistent Redis state for a new trading day."""
# # # #         today_in_india = datetime.now(IST).date()
# # # #         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

# # # #         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
# # # #             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
# # # #             try:
# # # #                 keys_to_delete = [
# # # #                     self.exiting_trades_key, self.monitored_symbols_key,
# # # #                     self.token_expired_key,
# # # #                     f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
# # # #                     f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
# # # #                 ]
# # # #                 redis_client.delete(*keys_to_delete)
# # # #                 logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
# # # #             except redis.exceptions.ConnectionError as e:
# # # #                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

# # # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
# # # #     def check_and_increment_trade_count(self, trade_type):
# # # #         """Atomically checks and increments trade count in Redis using a Lua script."""
# # # #         key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# # # #         max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day

# # # #         lua_script = """
# # # #         local key = KEYS[1]
# # # #         local max_trades = tonumber(ARGV[1])
# # # #         local count = redis.call('GET', key)
# # # #         count = count and tonumber(count) or 0
# # # #         if count < max_trades then
# # # #             redis.call('INCR', key)
# # # #             redis.call('EXPIRE', key, 86400)
# # # #             return 1
# # # #         end
# # # #         return 0
# # # #         """
# # # #         try:
# # # #             return bool(redis_client.eval(lua_script, 1, key, max_trades))
# # # #         except redis.exceptions.ConnectionError as e:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
# # # #             return False

# # # #     def _process_trade_signal(self, symbol, stock_data, circuit_limits, trade_type):
# # # #         """
# # # #         Internal helper to process a single trade signal and place an order.
# # # #         """
# # # #         # Common conditions and data extraction
# # # #         ltp = stock_data.get('ltp', 0)
# # # #         open_price = stock_data.get('day_open', 0) # Use 'day_open' published by websocket
# # # #         high = stock_data.get('day_high', float('-inf')) # Use 'day_high' published by websocket
# # # #         low = stock_data.get('day_low', float('inf')) # Use 'day_low' published by websocket
# # # #         volume = stock_data.get('volume', 0)
        
# # # #         # Basic data integrity checks
# # # #         if open_price <= 0 or volume <= 2500 or ltp <= 0:
# # # #             return

# # # #         is_valid_signal = False

# # # #         # Specific conditions for BUY and SELL (Standard Breakout Logic)
# # # #         if trade_type == 'BUY':
# # # #             is_breakout = ltp >= high
# # # #             open_low_diff_ok = ((open_price - low) / open_price) <= 0.0008
# # # #             meets_pct_condition = (ltp - open_price) / open_price >= 0.002
# # # #             is_valid_signal = is_breakout and (open_price == low or open_low_diff_ok) and meets_pct_condition
            
# # # #             limits = circuit_limits.get(symbol)
# # # #             if limits and ltp >= limits.get('upper', float('inf')):
# # # #                 logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
# # # #                 return

# # # #         elif trade_type == 'SELL':
# # # #             is_breakdown = ltp <= low
# # # #             open_high_diff_ok = ((high - open_price) / open_price) <= 0.0008
# # # #             meets_pct_condition = (ltp - open_price) / open_price <= -0.002
# # # #             is_valid_signal = is_breakdown and (open_price == high or open_high_diff_ok) and meets_pct_condition

# # # #             limits = circuit_limits.get(symbol)
# # # #             if limits and ltp <= limits.get('lower', -float('inf')):
# # # #                 logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
# # # #                 return
# # # #         else:
# # # #             return

# # # #         if is_valid_signal:
# # # #             logger.info(f"ALGO ({self.account.user.username}): {trade_type} signal for {symbol} triggered. "
# # # #                         f"open={open_price}, high={high}, low={low}, ltp={ltp}")
            
# # # #             if redis_client.sadd(self.monitored_symbols_key, symbol):
# # # #                 if self.check_and_increment_trade_count(trade_type):
# # # #                     self.place_algo_trade(symbol, ltp, trade_type)
# # # #                 else:
# # # #                     logger.warning(f"ALGO ({self.account.user.username}): {trade_type} trade limit reached.")
# # # #                     redis_client.sadd(self.limit_reached_key, trade_type)
# # # #                     self._check_total_limit()
# # # #                     redis_client.srem(self.monitored_symbols_key, symbol)
# # # #             else:
# # # #                 logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

# # # #     def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
# # # #         """
# # # #         Checks for breakout conditions by directly fetching data from Redis's ranked lists.
# # # #         """
# # # #         try:
# # # #             if 'TOTAL' in limit_flags:
# # # #                 return

# # # #             # Note: Live OHLC data is now published by LiveTickerManager
# # # #             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# # # #             if not live_ohlc_data:
# # # #                 return

# # # #             now_time = datetime.now(IST).time()
# # # #             currently_monitored = self._get_redis_set(self.monitored_symbols_key)

# # # #             # --- Process Buy Signals ---
# # # #             if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
# # # #                 # Use global top gainers for CASH trades
# # # #                 top_gainers = self._get_redis_json('top_gainers', [])
                
# # # #                 # Filter candidates based on user settings
# # # #                 buy_candidates = [
# # # #                     g for g in top_gainers 
# # # #                     if g.get('change', 0) < self.account.gainer_change_threshold
# # # #                 ][:self.account.top_n_candidates]

# # # #                 # Apply Sharia and Sector Filters
# # # #                 buy_candidates = self._apply_filters(buy_candidates, 'BUY')

# # # #                 for stock_data in buy_candidates:
# # # #                     symbol = stock_data.get('symbol')
# # # #                     if not symbol or symbol in today_traded_symbols or symbol in currently_monitored:
# # # #                         continue
                        
# # # #                     # Use the stock_data from the top_gainers list directly for the signal
# # # #                     self._process_trade_signal(symbol, stock_data, circuit_limits, 'BUY')

# # # #             # --- Process Sell Signals ---
# # # #             if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
# # # #                 # Use global top losers for CASH trades
# # # #                 top_losers = self._get_redis_json('top_losers', [])
                
# # # #                 # Filter candidates based on user settings
# # # #                 sell_candidates = [
# # # #                     l for l in top_losers 
# # # #                     if l.get('change', 0) > self.account.loser_change_threshold
# # # #                 ][:self.account.top_n_candidates]

# # # #                 # Apply Sharia and Sector Filters
# # # #                 sell_candidates = self._apply_filters(sell_candidates, 'SELL')
                
# # # #                 for stock_data in sell_candidates:
# # # #                     symbol = stock_data.get('symbol')
# # # #                     if not symbol or symbol in today_traded_symbols or symbol in currently_monitored:
# # # #                         continue
                        
# # # #                     # Use the stock_data from the top_losers list directly for the signal
# # # #                     self._process_trade_signal(symbol, stock_data, circuit_limits, 'SELL')
# # # #         except Exception as e:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)
            
# # # #     def _apply_filters(self, candidates, trade_type):
# # # #         """Applies Sharia and Sector filters to a list of candidates."""
# # # #         filtered = candidates
        
# # # #         if self.account.use_sharia_compliant_stocks:
# # # #             filtered = [c for c in filtered if c['symbol'] in self.sharia_stocks]

# # # #         if self.account.use_sector_filter:
# # # #             if trade_type == 'BUY':
# # # #                 top_sectors = self._get_redis_json('top_sectors', [])
# # # #                 allowed_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
# # # #             else: # SELL
# # # #                 bottom_sectors = self._get_redis_json('bottom_sectors', [])
# # # #                 allowed_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                
# # # #             filtered = [c for c in filtered if c.get('sector') in allowed_sector_names]
            
# # # #         return filtered

# # # #     def _check_total_limit(self):
# # # #         """Helper to check if the total trade limit has been breached."""
# # # #         today_str = datetime.now(IST).date().isoformat()
# # # #         buy_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:BUY") or 0)
# # # #         sell_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:SELL") or 0)
# # # #         if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
# # # #             redis_client.sadd(self.limit_reached_key, 'TOTAL')
# # # #             logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit reached.")

# # # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # # #     def place_order_with_retry(self, **kwargs):
# # # #         """Places a broker order with retry logic."""
# # # #         return self.kite.place_order(**kwargs)

# # # #     def place_algo_trade(self, symbol, ltp, transaction_type):
# # # #         """Places an algo trade order and handles all potential failure modes."""
# # # #         trade = None
# # # #         try:
# # # #             quantity = math.floor(self.account.algotrading_capital / ltp)
# # # #             if quantity == 0:
# # # #                 self._handle_failed_placement(None, transaction_type, reason="Insufficient capital")
# # # #                 return
            
# # # #             index_symbol, index_at_entry = None, None
# # # #             if self.account.use_index_exit:
# # # #                 index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
# # # #                 if index_symbol:
# # # #                     live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# # # #                     full_index_symbol = index_symbol
# # # #                     quote = live_ohlc_data.get(full_index_symbol)
# # # #                     if quote:
# # # #                         index_at_entry = quote['ltp']
# # # #                     else:
# # # #                         logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price from Redis for {index_symbol}.")
# # # #                         index_symbol, index_at_entry = None, None

# # # #             with transaction.atomic():
# # # #                 trade = AlgoTrade.objects.create(
# # # #                     account=self.account, 
# # # #                     symbol=symbol, 
# # # #                     transaction_type=transaction_type,
# # # #                     entry_price=ltp, 
# # # #                     quantity=quantity, 
# # # #                     status='PENDING_ENTRY', 
# # # #                     index_symbol=index_symbol, 
# # # #                     index_at_entry=index_at_entry
# # # #                 )
# # # #                 account_to_update = Account.objects.select_for_update().get(id=self.account.id)
# # # #                 if transaction_type == 'BUY':
# # # #                     account_to_update.buy_trades_today += 1
# # # #                 else:
# # # #                     account_to_update.sell_trades_today += 1
# # # #                 account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
# # # #                 self.account = account_to_update

# # # #             order_id = self.place_order_with_retry(
# # # #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
# # # #                 tradingsymbol=symbol, transaction_type=transaction_type,
# # # #                 quantity=quantity, product=self.kite.PRODUCT_MIS,
# # # #                 order_type=self.kite.ORDER_TYPE_MARKET,
# # # #             )
            
# # # #             with transaction.atomic():
# # # #                 trade.entry_order_id = order_id
# # # #                 trade.save(update_fields=['entry_order_id'])
            
# # # #             redis_client.sadd(self.traded_symbols_key, symbol)
# # # #             logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

# # # #         except TokenException as e:
# # # #             logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
# # # #             self.is_running = False
# # # #             self._handle_failed_placement(trade, transaction_type, reason="TokenException")
# # # #         except (GeneralException, OrderException) as e:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
# # # #             self._handle_failed_placement(trade, transaction_type, reason="BrokerException")
# # # #         except Exception as e:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
# # # #             self._handle_failed_placement(trade, transaction_type, reason="UnhandledException")

# # # #     def _handle_failed_placement(self, trade, transaction_type, reason=""):
# # # #         """Robustly rolls back state, prioritizing DB, after a failed trade placement."""
# # # #         logger.warning(f"ALGO ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")
        
# # # #         try:
# # # #             with transaction.atomic():
# # # #                 if trade and trade.id:
# # # #                     trade_to_fail = AlgoTrade.objects.get(id=trade.id)
# # # #                     trade_to_fail.status = 'FAILED'
# # # #                     trade_to_fail.save()
                
# # # #                 account_to_update = Account.objects.select_for_update().get(id=self.account.id)
# # # #                 if transaction_type == 'BUY':
# # # #                     account_to_update.buy_trades_today = max(0, account_to_update.buy_trades_today - 1)
# # # #                 else:
# # # #                     account_to_update.sell_trades_today = max(0, account_to_update.sell_trades_today - 1)
# # # #                 account_to_update.save()
# # # #                 self.account = account_to_update
            
# # # #             today_str = datetime.now(IST).date().isoformat()
# # # #             # Atomically decrement Redis counter
# # # #             redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")
# # # #             if trade and trade.symbol:
# # # #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)

# # # #         except Exception as e:
# # # #             logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# # # #     def _listen_for_order_updates(self):
# # # #         """Listens to Redis Pub/Sub for order updates and reconciles trades."""
# # # #         try:
# # # #             self.redis_pubsub.subscribe(self.order_update_channel)
# # # #             logger.info(f"PUBSUB ({self.account.user.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            
# # # #             for message in self.redis_pubsub.listen():
# # # #                 if message['type'] == 'message':
# # # #                     order_data = json.loads(message['data'])
# # # #                     order_id = order_data.get('order_id')
                    
# # # #                     trade_to_reconcile = next((t for t in self.open_trades.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    
# # # #                     if trade_to_reconcile:
# # # #                         if trade_to_reconcile.status == 'PENDING_ENTRY':
# # # #                             self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# # # #                         elif trade_to_reconcile.status == 'PENDING_EXIT':
# # # #                             self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)
# # # #         except Exception as e:
# # # #             logger.error(f"PUBSUB ({self.account.user.username}): Error in order update listener thread: {e}", exc_info=True)

# # # #     @transaction.atomic
# # # #     def _reconcile_entry_from_event(self, trade_id, order_data):
# # # #         trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # #         last_order_status = order_data.get('status')
        
# # # #         if last_order_status == 'COMPLETE':
# # # #             filled_quantity = order_data.get('filled_quantity', 0)
# # # #             if filled_quantity > 0:
# # # #                 trade.status = 'OPEN'
# # # #                 trade.entry_price = order_data['average_price']
# # # #                 if filled_quantity < trade.quantity:
# # # #                     trade.quantity = filled_quantity
# # # #                 trade.high_water_mark = trade.entry_price
# # # #                 trade.low_water_mark = trade.entry_price
# # # #                 if trade.index_at_entry:
# # # #                     trade.index_high_water_mark = trade.index_at_entry
# # # #                     trade.index_low_water_mark = trade.index_at_entry
# # # #                 trade.save()
# # # #                 self.open_trades[trade.id] = trade
# # # #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)
# # # #                 logger.info(f"ALGO ({self.account.user.username}): Reconciled entry to OPEN for {trade.symbol} from event.")
# # # #             else:
# # # #                 self._handle_failed_placement(trade, trade.transaction_type)
# # # #         elif last_order_status in ['REJECTED', 'CANCELLED']:
# # # #             self._handle_failed_placement(trade, trade.transaction_type)

# # # #     @transaction.atomic
# # # #     def _reconcile_exit_from_event(self, trade_id, order_data):
# # # #         trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # #         last_order_status = order_data.get('status')
        
# # # #         if last_order_status == 'COMPLETE':
# # # #             trade.status = 'CLOSED'
# # # #             trade.exit_price = order_data['average_price']
# # # #             trade.exit_time = timezone.now()
# # # #             pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# # # #             trade.pnl = pnl
# # # #             trade.save()
# # # #             redis_client.incrbyfloat(self.daily_pnl_key, pnl)
            
# # # #             self.open_trades.pop(trade.id, None)
# # # #             pipe = redis_client.pipeline()
# # # #             pipe.srem(self.exiting_trades_key, trade.id)
# # # #             pipe.delete(f"exit_lock_{trade.id}")
# # # #             pipe.execute()
# # # #             logger.info(f"ALGO ({self.account.user.username}): Reconciled exit to CLOSED for {trade.symbol} from event.")

# # # #         elif last_order_status in ['REJECTED', 'CANCELLED']:
# # # #             trade.status = 'OPEN'
# # # #             trade.exit_order_id = None
# # # #             trade.save()
# # # #             self.open_trades[trade.id] = trade
# # # #             redis_client.srem(self.exiting_trades_key, trade.id)
# # # #             redis_client.delete(f"exit_lock_{trade.id}")
# # # #             logger.info(f"ALGO ({self.account.user.username}): Reconciled exit attempt for {trade.symbol} to OPEN from event.")

# # # #     def monitor_trades(self):
# # # #         """Monitors all open trades for exit conditions using efficient data from Redis."""
# # # #         try:
# # # #             open_trades_list = list(self.open_trades.values())
# # # #             if not open_trades_list:
# # # #                 return

# # # #             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# # # #             unrealized_pnl = 0
# # # #             exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

# # # #             for trade in open_trades_list:
# # # #                 ltp_data = live_ohlc_data.get(trade.symbol)
# # # #                 ltp = ltp_data.get('ltp') if ltp_data else trade.entry_price

# # # #                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
# # # #                 unrealized_pnl += pnl

# # # #                 if str(trade.id) in exiting_trade_ids:
# # # #                     continue

# # # #                 if ltp_data:
# # # #                     self.monitor_stock_exit(trade, ltp)

# # # #                 if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
# # # #                     index_ltp_data = live_ohlc_data.get(trade.index_symbol)
# # # #                     if index_ltp_data and index_ltp_data.get('ltp'):
# # # #                         self.monitor_index_exit(trade, index_ltp_data['ltp'])

# # # #             self._check_pnl_exit_conditions(unrealized_pnl)

# # # #         except Exception as e:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

# # # #     def _check_pnl_exit_conditions(self, unrealized_pnl):
# # # #         """Checks if the total daily P&L has hit the profit or loss target."""
# # # #         if not self.account.pnl_exit_enabled:
# # # #             return

# # # #         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        
# # # #         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
# # # #         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
# # # #         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

# # # #         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
# # # #         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)

# # # #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# # # #             reason = f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})"
# # # #             logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            
# # # #             redis_client.sadd(self.limit_reached_key, 'TOTAL')
            
# # # #             for trade in list(self.open_trades.values()):
# # # #                 self.exit_trade(trade, "Daily P&L Limit")

# # # #     def monitor_stock_exit(self, trade, stock_ltp):
# # # #         """Checks exit conditions for a single stock trade."""
# # # #         try:
# # # #             if trade.transaction_type == 'BUY':
# # # #                 trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
# # # #                 target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
# # # #                 stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
# # # #                 trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                
# # # #                 if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
# # # #                 elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
# # # #                 elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
# # # #             else: # SELL
# # # #                 trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
# # # #                 target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
# # # #                 stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
# # # #                 trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)

# # # #                 if stock_ltp <= target: self.exit_trade(trade, "Stock Target Hit")
# # # #                 elif stock_ltp >= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
# # # #                 elif stock_ltp >= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
# # # #         except Exception as e:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

# # # #     def monitor_index_exit(self, trade, index_ltp):
# # # #         """Checks index-based exit conditions."""
# # # #         try:
# # # #             if trade.transaction_type == 'BUY':
# # # #                 trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
# # # #                 target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
# # # #                 stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
# # # #                 trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)

# # # #                 if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
# # # #                 elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
# # # #                 elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
# # # #             else: # SELL
# # # #                 trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
# # # #                 target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
# # # #                 stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
# # # #                 trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                
# # # #                 if index_ltp <= target: self.exit_trade(trade, "Index Target Hit")
# # # #                 elif index_ltp >= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
# # # #                 elif index_ltp >= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
# # # #         except Exception as e:
# # # #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)

# # # #     def exit_trade(self, trade, reason=""):
# # # #         """Places an exit order for a trade."""
# # # #         lock_key = f"exit_lock_{trade.id}"
# # # #         if redis_client.set(lock_key, 'locked', nx=True, ex=60):
# # # #             try:
# # # #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# # # #                 exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                
# # # #                 with transaction.atomic():
# # # #                     trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # #                     if trade_to_update.status != 'OPEN':
# # # #                         redis_client.srem(self.exiting_trades_key, trade.id)
# # # #                         redis_client.delete(lock_key)
# # # #                         return
                    
# # # #                     order_id = self.place_order_with_retry(
# # # #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
# # # #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # #                         order_type=self.kite.ORDER_TYPE_MARKET
# # # #                     )
# # # #                     trade_to_update.status = 'PENDING_EXIT'
# # # #                     trade_to_update.exit_order_id = order_id
# # # #                     trade_to_update.save()
# # # #                     logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
# # # #             except AlgoTrade.DoesNotExist:
# # # #                 logger.error(f"ALGO ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
# # # #                 self.open_trades.pop(trade.id, None)
# # # #                 redis_client.delete(lock_key)
# # # #             except Exception as e:
# # # #                 logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# # # #                 redis_client.srem(self.exiting_trades_key, trade.id)
# # # #                 redis_client.delete(lock_key)

# # # #     def _batch_update_watermarks(self):
# # # #         """Efficiently saves all watermark updates to the database in a single batch."""
# # # #         if self.open_trades and time.time() - self.last_watermark_update_time > 3:
# # # #             try:
# # # #                 AlgoTrade.objects.bulk_update(
# # # #                     list(self.open_trades.values()), 
# # # #                     ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
# # # #                 )
# # # #                 self.last_watermark_update_time = time.time()
# # # #                 logger.debug(f"ALGO ({self.account.user.username}): Batch updated watermarks.")
# # # #             except Exception as e:
# # # #                 logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}")

# # # #     def run(self):
# # # #         """The main run loop for the client thread."""
# # # #         if not self.is_running: return
# # # #         logger.info(f"ALGO: Starting CASH trading thread for user {self.account.user.username}")
        
# # # #         # Start the listener thread for order updates
# # # #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# # # #         order_listener_thread.start()

# # # #         while self.is_running:
# # # #             try:
# # # #                 now_ts = time.time()
# # # #                 self.daily_reset()

# # # #                 if now_ts - self.last_settings_refresh_time > 60:
# # # #                     self.account.refresh_from_db()
# # # #                     self.last_settings_refresh_time = now_ts
                
# # # #                 if is_trading_window_open(self.account) and self.account.is_algotrading_active:
# # # #                     # Low-frequency API reconciliation for stuck trades
# # # #                     if now_ts - self.last_api_reconciliation_time > (1 * API_RECONCILIATION_INTERVAL_MINUTES):
# # # #                         self._periodic_api_reconcile()
# # # #                         self.last_api_reconciliation_time = now_ts

# # # #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# # # #                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
# # # #                     limit_flags = self._get_redis_set(self.limit_reached_key)

# # # #                     self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)
# # # #                     self.monitor_trades()

# # # #                     if now_ts - self.last_watermark_update_time > 3:
# # # #                         self._batch_update_watermarks()
# # # #                         self.last_watermark_update_time = now_ts
                
# # # #                 time.sleep(getattr(settings, 'ALGO_LOOP_INTERVAL', 0.1))
# # # #             except Account.DoesNotExist:
# # # #                 logger.error(f"ALGO ({self.account.user.username}): Account no longer exists. Stopping thread.")
# # # #                 self.is_running = False
# # # #             except Exception as e:
# # # #                 logger.critical(f"ALGO ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
# # # #                 self.is_running = False

# # # #         logger.info(f"ALGO: Stopping CASH trading thread for user {self.account.user.username}")

# # # #     @transaction.atomic
# # # #     def _periodic_api_reconcile(self):
# # # #         """
# # # #         A low-frequency, API-based reconciliation check for stuck trades.
# # # #         """
# # # #         logger.warning(f"ALGO ({self.account.user.username}): Running periodic API reconciliation for stuck CASH trades...")
# # # #         pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY', trade_type='CASH')
        
# # # #         if not pending_entries.exists():
# # # #              logger.info(f"ALGO ({self.account.user.username}): No pending CASH entries found.")
# # # #              return

# # # #         for trade in pending_entries:
# # # #             try:
# # # #                 # Use a small sleep to prevent overwhelming the API
# # # #                 time.sleep(1)
# # # #                 order_history = self.kite.order_history(trade.entry_order_id)
# # # #                 last_order = order_history[-1] if order_history else {}
# # # #                 if last_order:
# # # #                     self._reconcile_entry_from_event(trade.id, last_order)
# # # #             except Exception as e:
# # # #                 logger.error(f"ALGO ({self.account.user.username}): API reconcile failed for entry {trade.symbol}: {e}")

# # # #         pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT', trade_type='CASH')
# # # #         for trade in pending_exits:
# # # #             try:
# # # #                 time.sleep(1)
# # # #                 order_history = self.kite.order_history(trade.exit_order_id)
# # # #                 last_order = order_history[-1] if order_history else {}
# # # #                 if last_order:
# # # #                     self._reconcile_exit_from_event(trade.id, last_order)
# # # #             except Exception as e:
# # # #                 logger.error(f"ALGO ({self.account.user.username}): API reconcile failed for exit {trade.symbol}: {e}")


# # # # class Command(BaseCommand):
# # # #     help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

# # # #     def handle(self, *args, **options):
# # # #         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))
        
# # # #         if not redis_client.exists('nfo_instrument_cache'):
# # # #             self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
# # # #             try:
# # # #                 # Ensure the cache is ready before starting option clients
# # # #                 cache_nfo_instruments_for_day()
# # # #                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
# # # #             except Exception as e:
# # # #                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {e}"))
# # # #                 self.stdout.write(self.style.ERROR("The Options Trading Engine will not be able to start any clients."))
        
# # # #         def signal_handler(sig, frame):
# # # #             self.stdout.write(self.style.WARNING('Shutdown signal received. Stopping threads gracefully...'))
# # # #             shutdown_event.set()

# # # #         signal.signal(signal.SIGINT, signal_handler)
# # # #         signal.signal(signal.SIGTERM, signal_handler)

# # # #         with ThreadPoolExecutor(max_workers=100) as executor:
# # # #             while not shutdown_event.is_set():
# # # #                 self.stdout.write("Checking for active algo clients...")
# # # #                 try:
# # # #                     # --- Cash Algo Clients Management ---
# # # #                     with master_cash_lock:
# # # #                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# # # #                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        
# # # #                         active_account_ids = {acc.id for acc in active_accounts}

# # # #                         # Stop threads for deactivated accounts
# # # #                         for account_id, client_data in list(running_client_threads.items()):
# # # #                             if account_id not in active_account_ids or not client_data['instance'].is_running:
# # # #                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
# # # #                                 client_data['instance'].is_running = False
# # # #                                 del running_client_threads[account_id]

# # # #                         # Launch new CASH threads
# # # #                         clients_to_launch = []
# # # #                         for account in active_accounts:
# # # #                             if account.id not in running_client_threads:
# # # #                                 try:
# # # #                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
# # # #                                     client_instance = TradingClient(account)
# # # #                                     if client_instance.is_running:
# # # #                                         clients_to_launch.append(client_instance)
# # # #                                     else:
# # # #                                         self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
# # # #                                 except Exception as e:
# # # #                                     logger.error(f"Failed to initialize CASH client for account {account.id}: {e}", exc_info=True)
                        
# # # #                         for client_instance in clients_to_launch:
# # # #                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
# # # #                             future = executor.submit(client_instance.run)
# # # #                             running_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

# # # #                     # --- Options Algo Clients Management ---
# # # #                     with master_option_lock:
# # # #                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
# # # #                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                        
# # # #                         active_option_ids = {acc.id for acc in active_option_accounts}
                        
# # # #                         # Stop threads for deactivated accounts
# # # #                         for account_id, client_data in list(running_option_client_threads.items()):
# # # #                             if account_id not in active_option_ids or not client_data['instance'].is_running:
# # # #                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
# # # #                                 client_data['instance'].is_running = False
# # # #                                 del running_option_client_threads[account_id]

# # # #                         # Launch new OPTIONS threads
# # # #                         option_clients_to_launch = []
# # # #                         for account in active_option_accounts:
# # # #                             if account.id not in running_option_client_threads:
# # # #                                 try:
# # # #                                     self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
# # # #                                     client_instance = OptionsTradingClient(account)
# # # #                                     if client_instance.is_running:
# # # #                                         option_clients_to_launch.append(client_instance)
# # # #                                     else:
# # # #                                         self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
# # # #                                 except Exception as e:
# # # #                                     logger.error(f"Failed to initialize OPTIONS client for account {account.id}: {e}", exc_info=True)

# # # #                         for client_instance in option_clients_to_launch:
# # # #                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
# # # #                             future = executor.submit(client_instance.run)
# # # #                             running_option_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}
                        
# # # #                         self.stdout.write(f"Currently managing {len(running_client_threads)} cash, {len(running_option_client_threads)} option clients.")

# # # #                 except Exception as e:
# # # #                     logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
# # # #                 shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

# # # #             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
# # # #             for client_data in running_client_threads.values():
# # # #                 client_data['instance'].is_running = False
# # # #             for client_data in running_option_client_threads.values():
# # # #                 client_data['instance'].is_running = False
                
# # # #             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

# # # import logging
# # # import threading
# # # import time
# # # import json
# # # import redis
# # # import math
# # # import pytz
# # # import re
# # # from datetime import date, datetime, time as dt_time, timedelta
# # # from concurrent.futures import ThreadPoolExecutor
# # # import signal
# # # import os
# # # from django.core.management.base import BaseCommand
# # # from django.db import transaction, OperationalError
# # # from trading.models import Account, AlgoTrade
# # # from trading.utils import get_redis_connection, get_kite
# # # from django.conf import settings
# # # from django.utils import timezone
# # # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# # # # --- FIX: Import the caching function directly from the websocket module ---
# # # # Assuming websocket.py is available as trading.websocket
# # # from trading.websockets import cache_instruments_for_day
# # # # --- Only import the client from the option trading engine ---
# # # from trading.option_trading_engine import OptionsTradingClient
# # # # from trading.retest_trading_engine import RetestBreakoutClient # Retest client kept commented out

# # # # --- Logger Setup ---
# # # logger = logging.getLogger(__name__)
# # # IST = pytz.timezone('Asia/Kolkata')

# # # # --- Redis Client ---
# # # redis_client = get_redis_connection()

# # # # --- Global State Management ---
# # # running_client_threads = {}
# # # master_cash_lock = threading.Lock()
# # # running_option_client_threads = {}
# # # master_option_lock = threading.Lock()
# # # shutdown_event = threading.Event()
# # # # Time to perform a low-frequency, API-based reconciliation for stuck trades
# # # API_RECONCILIATION_INTERVAL_MINUTES = 4

# # # def is_trading_window_open(account):
# # #     """
# # #     Checks if the current time is within the user-defined trading window.
# # #     """
# # #     now = datetime.now(IST)
# # #     if not account.trading_start_time or not account.trading_end_time:
# # #         return False
# # #     return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5


# # # class TradingClient:
# # #     """
# # #     Manages all CASH trading logic for a single client account.
# # #     """
# # #     def __init__(self, account):
# # #         self.account = account
# # #         self.kite = get_kite(account)
# # #         self.lock = threading.Lock()
# # #         self.is_running = True
# # #         self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)
# # #         # --- Redis Keys ---
# # #         today_in_india = datetime.now(IST).date()
        
# # #         # NOTE: Watchlist keys removed as logic now reads directly from global Redis lists
# # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # #         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
# # #         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today_in_india}"
# # #         self.limit_reached_key = f"trade_limit_reached:{self.account.id}"
# # #         self.token_expired_key = f"token_expired:{self.account.id}"
# # #         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today_in_india.isoformat()}"
# # #         self.last_daily_check = None
# # #         self.open_trades = {}
# # #         self.last_watermark_update_time = time.time()
# # #         self.last_settings_refresh_time = time.time()
# # #         self.last_api_reconciliation_time = time.time()

# # #         # Redis Pub/Sub for real-time order updates (from LiveTickerManager in websocket.py)
# # #         self.redis_pubsub = redis_client.pubsub()
# # #         self.order_update_channel = f"order_updates:{self.account.id}"


# # #         if not redis_client:
# # #             logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
# # #             self.is_running = False
# # #             return
# # #         elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
# # #             logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
# # #             self.is_running = False
# # #             return
            
# # #         self._load_open_trades_from_db()
# # #         self._sync_trade_counts_from_db()

# # #     def _get_redis_set(self, key):
# # #         """Safely gets a set from Redis."""
# # #         try:
# # #             raw_set = redis_client.smembers(key) or set()
# # #             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# # #         except redis.RedisError as e:
# # #             logger.error(f"ALGO ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
# # #             return set()

# # #     def _get_redis_json(self, key, default=None):
# # #         """Safely gets and decodes a JSON object from Redis."""
# # #         try:
# # #             raw = redis_client.get(key)
# # #             return json.loads(raw) if raw else default
# # #         except (redis.RedisError, json.JSONDecodeError, TypeError):
# # #             return default

# # #     def _load_open_trades_from_db(self):
# # #         """Loads any trades marked as 'OPEN' from the DB into memory on startup."""
# # #         try:
# # #             open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='CASH')
# # #             for trade in open_trades_in_db:
# # #                 self.open_trades[trade.id] = trade
# # #             if open_trades_in_db.exists():
# # #                 logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open/pending CASH trades from DB.")
# # #         except Exception as e:
# # #             logger.error(f"ALGO ({self.account.user.username}): Could not load open trades from DB: {e}")

# # #     def _sync_trade_counts_from_db(self):
# # #         """Syncs the daily trade counts from the database to Redis on startup."""
# # #         today_in_india = datetime.now(IST).date()
# # #         self.account.refresh_from_db()

# # #         if self.account.last_trade_date != today_in_india:
# # #             self.account.last_trade_date = today_in_india
# # #             self.account.buy_trades_today = 0
# # #             self.account.sell_trades_today = 0
# # #             self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
# # #             redis_client.delete(self.limit_reached_key)
# # #             redis_client.set(self.daily_pnl_key, 0, ex=86400) # Reset P&L key
# # #             logger.info(f"ALGO ({self.account.user.username}): New trading day. Resetting trade counts.")
# # #         else:
# # #             start_of_day = IST.localize(datetime.combine(today_in_india, dt_time.min))
# # #             closed_trades = AlgoTrade.objects.filter(
# # #                 account=self.account, status='CLOSED', exit_time__gte=start_of_day, trade_type='CASH'
# # #             )
# # #             realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
# # #             redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
# # #             logger.info(f"ALGO ({self.account.user.username}): Synced today's realized P&L to Redis: {realized_pnl:.2f}")

# # #         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:BUY", self.account.buy_trades_today)
# # #         redis_client.set(f"trade_count:{self.account.id}:{today_in_india.isoformat()}:SELL", self.account.sell_trades_today)
# # #         logger.info(f"ALGO ({self.account.user.username}): Synced trade counts from DB to Redis (BUY: {self.account.buy_trades_today}, SELL: {self.account.sell_trades_today}).")

# # #     def daily_reset(self):
# # #         """Resets non-persistent Redis state for a new trading day."""
# # #         today_in_india = datetime.now(IST).date()
# # #         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

# # #         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
# # #             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
# # #             try:
# # #                 keys_to_delete = [
# # #                     self.exiting_trades_key, self.monitored_symbols_key,
# # #                     self.token_expired_key,
# # #                     f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
# # #                     f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
# # #                 ]
# # #                 redis_client.delete(*keys_to_delete)
# # #                 logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
# # #             except redis.exceptions.ConnectionError as e:
# # #                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

# # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
# # #     def check_and_increment_trade_count(self, trade_type):
# # #         """Atomically checks and increments trade count in Redis using a Lua script."""
# # #         key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# # #         max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day

# # #         lua_script = """
# # #         local key = KEYS[1]
# # #         local max_trades = tonumber(ARGV[1])
# # #         local count = redis.call('GET', key)
# # #         count = count and tonumber(count) or 0
# # #         if count < max_trades then
# # #             redis.call('INCR', key)
# # #             redis.call('EXPIRE', key, 86400)
# # #             return 1
# # #         end
# # #         return 0
# # #         """
# # #         try:
# # #             return bool(redis_client.eval(lua_script, 1, key, max_trades))
# # #         except redis.exceptions.ConnectionError as e:
# # #             logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
# # #             return False

# # #     def _process_trade_signal(self, symbol, stock_data, circuit_limits, trade_type):
# # #         """
# # #         Internal helper to process a single trade signal and place an order.
# # #         """
# # #         # Common conditions and data extraction
# # #         ltp = stock_data.get('ltp', 0)
# # #         open_price = stock_data.get('day_open', 0) # Use 'day_open' published by websocket
# # #         high = stock_data.get('day_high', float('-inf')) # Use 'day_high' published by websocket
# # #         low = stock_data.get('day_low', float('inf')) # Use 'day_low' published by websocket
# # #         volume = stock_data.get('volume', 0)
        
# # #         # Basic data integrity checks
# # #         if open_price <= 0 or volume <= 2500 or ltp <= 0:
# # #             return

# # #         is_valid_signal = False

# # #         # Specific conditions for BUY and SELL (Standard Breakout Logic)
# # #         if trade_type == 'BUY':
# # #             is_breakout = ltp >= high
# # #             open_low_diff_ok = ((open_price - low) / open_price) <= 0.0008
# # #             meets_pct_condition = (ltp - open_price) / open_price >= 0.002
# # #             is_valid_signal = is_breakout and (open_price == low or open_low_diff_ok) and meets_pct_condition
            
# # #             limits = circuit_limits.get(symbol)
# # #             if limits and ltp >= limits.get('upper', float('inf')):
# # #                 logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
# # #                 return

# # #         elif trade_type == 'SELL':
# # #             is_breakdown = ltp <= low
# # #             open_high_diff_ok = ((high - open_price) / open_price) <= 0.0008
# # #             meets_pct_condition = (ltp - open_price) / open_price <= -0.002
# # #             is_valid_signal = is_breakdown and (open_price == high or open_high_diff_ok) and meets_pct_condition

# # #             limits = circuit_limits.get(symbol)
# # #             if limits and ltp <= limits.get('lower', -float('inf')):
# # #                 logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
# # #                 return
# # #         else:
# # #             return

# # #         if is_valid_signal:
# # #             logger.info(f"ALGO ({self.account.user.username}): {trade_type} signal for {symbol} triggered. "
# # #                         f"open={open_price}, high={high}, low={low}, ltp={ltp}")
            
# # #             if redis_client.sadd(self.monitored_symbols_key, symbol):
# # #                 if self.check_and_increment_trade_count(trade_type):
# # #                     self.place_algo_trade(symbol, ltp, trade_type)
# # #                 else:
# # #                     logger.warning(f"ALGO ({self.account.user.username}): {trade_type} trade limit reached.")
# # #                     redis_client.sadd(self.limit_reached_key, trade_type)
# # #                     self._check_total_limit()
# # #                     redis_client.srem(self.monitored_symbols_key, symbol)
# # #             else:
# # #                 logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

# # #     def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
# # #         """
# # #         Checks for breakout conditions by directly fetching data from Redis's ranked lists.
# # #         """
# # #         try:
# # #             if 'TOTAL' in limit_flags:
# # #                 return

# # #             # Note: Live OHLC data is now published by LiveTickerManager
# # #             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# # #             if not live_ohlc_data:
# # #                 return

# # #             now_time = datetime.now(IST).time()
# # #             currently_monitored = self._get_redis_set(self.monitored_symbols_key)

# # #             # --- Process Buy Signals ---
# # #             if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
# # #                 # Use global top gainers for CASH trades
# # #                 top_gainers = self._get_redis_json('top_gainers', [])
                
# # #                 # Filter candidates based on user settings
# # #                 buy_candidates = [
# # #                     g for g in top_gainers 
# # #                     if g.get('change', 0) < self.account.gainer_change_threshold
# # #                 ][:self.account.top_n_candidates]

# # #                 # Apply Sharia and Sector Filters
# # #                 buy_candidates = self._apply_filters(buy_candidates, 'BUY')

# # #                 for stock_data in buy_candidates:
# # #                     symbol = stock_data.get('symbol')
# # #                     if not symbol or symbol in today_traded_symbols or symbol in currently_monitored:
# # #                         continue
                        
# # #                     # Use the stock_data from the top_gainers list directly for the signal
# # #                     self._process_trade_signal(symbol, stock_data, circuit_limits, 'BUY')

# # #             # --- Process Sell Signals ---
# # #             if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
# # #                 # Use global top losers for CASH trades
# # #                 top_losers = self._get_redis_json('top_losers', [])
                
# # #                 # Filter candidates based on user settings
# # #                 sell_candidates = [
# # #                     l for l in top_losers 
# # #                     if l.get('change', 0) > self.account.loser_change_threshold
# # #                 ][:self.account.top_n_candidates]

# # #                 # Apply Sharia and Sector Filters
# # #                 sell_candidates = self._apply_filters(sell_candidates, 'SELL')
                
# # #                 for stock_data in sell_candidates:
# # #                     symbol = stock_data.get('symbol')
# # #                     if not symbol or symbol in today_traded_symbols or symbol in currently_monitored:
# # #                         continue
                        
# # #                     # Use the stock_data from the top_losers list directly for the signal
# # #                     self._process_trade_signal(symbol, stock_data, circuit_limits, 'SELL')
# # #         except Exception as e:
# # #             logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)
            
# # #     def _apply_filters(self, candidates, trade_type):
# # #         """Applies Sharia and Sector filters to a list of candidates."""
# # #         filtered = candidates
        
# # #         if self.account.use_sharia_compliant_stocks:
# # #             filtered = [c for c in filtered if c['symbol'] in self.sharia_stocks]

# # #         if self.account.use_sector_filter:
# # #             if trade_type == 'BUY':
# # #                 top_sectors = self._get_redis_json('top_sectors', [])
# # #                 allowed_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
# # #             else: # SELL
# # #                 bottom_sectors = self._get_redis_json('bottom_sectors', [])
# # #                 allowed_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                
# # #             filtered = [c for c in filtered if c.get('sector') in allowed_sector_names]
            
# # #         return filtered

# # #     def _check_total_limit(self):
# # #         """Helper to check if the total trade limit has been breached."""
# # #         today_str = datetime.now(IST).date().isoformat()
# # #         buy_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:BUY") or 0)
# # #         sell_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:SELL") or 0)
# # #         if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
# # #             redis_client.sadd(self.limit_reached_key, 'TOTAL')
# # #             logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit reached.")

# # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # #     def place_order_with_retry(self, **kwargs):
# # #         """Places a broker order with retry logic."""
# # #         return self.kite.place_order(**kwargs)

# # #     def place_algo_trade(self, symbol, ltp, transaction_type):
# # #         """Places an algo trade order and handles all potential failure modes."""
# # #         trade = None
# # #         try:
# # #             quantity = math.floor(self.account.algotrading_capital / ltp)
# # #             if quantity == 0:
# # #                 self._handle_failed_placement(None, transaction_type, reason="Insufficient capital")
# # #                 return
            
# # #             index_symbol, index_at_entry = None, None
# # #             if self.account.use_index_exit:
# # #                 index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
# # #                 if index_symbol:
# # #                     live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# # #                     full_index_symbol = index_symbol
# # #                     quote = live_ohlc_data.get(full_index_symbol)
# # #                     if quote:
# # #                         index_at_entry = quote['ltp']
# # #                     else:
# # #                         logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price from Redis for {index_symbol}.")
# # #                         index_symbol, index_at_entry = None, None

# # #             with transaction.atomic():
# # #                 trade = AlgoTrade.objects.create(
# # #                     account=self.account, 
# # #                     symbol=symbol, 
# # #                     transaction_type=transaction_type,
# # #                     trade_type='CASH', # Explicitly set trade type
# # #                     entry_price=ltp, 
# # #                     quantity=quantity, 
# # #                     status='PENDING_ENTRY', 
# # #                     index_symbol=index_symbol, 
# # #                     index_at_entry=index_at_entry
# # #                 )
# # #                 account_to_update = Account.objects.select_for_update().get(id=self.account.id)
# # #                 if transaction_type == 'BUY':
# # #                     account_to_update.buy_trades_today += 1
# # #                 else:
# # #                     account_to_update.sell_trades_today += 1
# # #                 account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
# # #                 self.account = account_to_update

# # #             order_id = self.place_order_with_retry(
# # #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
# # #                 tradingsymbol=symbol, transaction_type=transaction_type,
# # #                 quantity=quantity, product=self.kite.PRODUCT_MIS,
# # #                 order_type=self.kite.ORDER_TYPE_MARKET,
# # #             )
            
# # #             with transaction.atomic():
# # #                 trade.entry_order_id = order_id
# # #                 trade.save(update_fields=['entry_order_id'])
            
# # #             redis_client.sadd(self.traded_symbols_key, symbol)
# # #             logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

# # #         except TokenException as e:
# # #             logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
# # #             self.is_running = False
# # #             self._handle_failed_placement(trade, transaction_type, reason="TokenException")
# # #         except (GeneralException, OrderException) as e:
# # #             logger.error(f"ALGO ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
# # #             self._handle_failed_placement(trade, transaction_type, reason="BrokerException")
# # #         except Exception as e:
# # #             logger.error(f"ALGO ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
# # #             self._handle_failed_placement(trade, transaction_type, reason="UnhandledException")

# # #     def _handle_failed_placement(self, trade, transaction_type, reason=""):
# # #         """Robustly rolls back state, prioritizing DB, after a failed trade placement."""
# # #         logger.warning(f"ALGO ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")
        
# # #         try:
# # #             with transaction.atomic():
# # #                 if trade and trade.id:
# # #                     trade_to_fail = AlgoTrade.objects.get(id=trade.id)
# # #                     trade_to_fail.status = 'FAILED'
# # #                     trade_to_fail.save()
                
# # #                 account_to_update = Account.objects.select_for_update().get(id=self.account.id)
# # #                 if transaction_type == 'BUY':
# # #                     account_to_update.buy_trades_today = max(0, account_to_update.buy_trades_today - 1)
# # #                 else:
# # #                     account_to_update.sell_trades_today = max(0, account_to_update.sell_trades_today - 1)
# # #                 account_to_update.save()
# # #                 self.account = account_to_update
            
# # #             today_str = datetime.now(IST).date().isoformat()
# # #             # Atomically decrement Redis counter
# # #             redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")
# # #             if trade and trade.symbol:
# # #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)

# # #         except Exception as e:
# # #             logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# # #     def _listen_for_order_updates(self):
# # #         """Listens to Redis Pub/Sub for order updates and reconciles trades."""
# # #         try:
# # #             self.redis_pubsub.subscribe(self.order_update_channel)
# # #             logger.info(f"PUBSUB ({self.account.user.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            
# # #             for message in self.redis_pubsub.listen():
# # #                 if message['type'] == 'message':
# # #                     order_data = json.loads(message['data'])
# # #                     order_id = order_data.get('order_id')
                    
# # #                     trade_to_reconcile = next((t for t in self.open_trades.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    
# # #                     if trade_to_reconcile and trade_to_reconcile.trade_type == 'CASH':
# # #                         if trade_to_reconcile.status == 'PENDING_ENTRY':
# # #                             self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# # #                         elif trade_to_reconcile.status == 'PENDING_EXIT':
# # #                             self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)
# # #         except Exception as e:
# # #             logger.error(f"PUBSUB ({self.account.user.username}): Error in order update listener thread: {e}", exc_info=True)

# # #     @transaction.atomic
# # #     def _reconcile_entry_from_event(self, trade_id, order_data):
# # #         trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # #         last_order_status = order_data.get('status')
        
# # #         if last_order_status == 'COMPLETE':
# # #             filled_quantity = order_data.get('filled_quantity', 0)
# # #             if filled_quantity > 0:
# # #                 trade.status = 'OPEN'
# # #                 trade.entry_price = order_data['average_price']
# # #                 if filled_quantity < trade.quantity:
# # #                     trade.quantity = filled_quantity
# # #                 trade.high_water_mark = trade.entry_price
# # #                 trade.low_water_mark = trade.entry_price
# # #                 if trade.index_at_entry:
# # #                     trade.index_high_water_mark = trade.index_at_entry
# # #                     trade.index_low_water_mark = trade.index_at_entry
# # #                 trade.save()
# # #                 self.open_trades[trade.id] = trade
# # #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)
# # #                 logger.info(f"ALGO ({self.account.user.username}): Reconciled entry to OPEN for {trade.symbol} from event.")
# # #             else:
# # #                 self._handle_failed_placement(trade, trade.transaction_type)
# # #         elif last_order_status in ['REJECTED', 'CANCELLED']:
# # #             self._handle_failed_placement(trade, trade.transaction_type)

# # #     @transaction.atomic
# # #     def _reconcile_exit_from_event(self, trade_id, order_data):
# # #         trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # #         last_order_status = order_data.get('status')
        
# # #         if last_order_status == 'COMPLETE':
# # #             trade.status = 'CLOSED'
# # #             trade.exit_price = order_data['average_price']
# # #             trade.exit_time = timezone.now()
# # #             pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# # #             trade.pnl = pnl
# # #             trade.save()
# # #             redis_client.incrbyfloat(self.daily_pnl_key, pnl)
            
# # #             self.open_trades.pop(trade.id, None)
# # #             pipe = redis_client.pipeline()
# # #             pipe.srem(self.exiting_trades_key, trade.id)
# # #             pipe.delete(f"exit_lock_{trade.id}")
# # #             pipe.execute()
# # #             logger.info(f"ALGO ({self.account.user.username}): Reconciled exit to CLOSED for {trade.symbol} from event.")

# # #         elif last_order_status in ['REJECTED', 'CANCELLED']:
# # #             trade.status = 'OPEN'
# # #             trade.exit_order_id = None
# # #             trade.save()
# # #             self.open_trades[trade.id] = trade
# # #             redis_client.srem(self.exiting_trades_key, trade.id)
# # #             redis_client.delete(f"exit_lock_{trade.id}")
# # #             logger.info(f"ALGO ({self.account.user.username}): Reconciled exit attempt for {trade.symbol} to OPEN from event.")

# # #     def monitor_trades(self):
# # #         """Monitors all open trades for exit conditions using efficient data from Redis."""
# # #         try:
# # #             open_trades_list = list(self.open_trades.values())
# # #             if not open_trades_list:
# # #                 return

# # #             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# # #             unrealized_pnl = 0
# # #             exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

# # #             for trade in open_trades_list:
# # #                 # Only monitor CASH trades here, Options are monitored by their own listener in OptionsTradingClient
# # #                 if trade.trade_type != 'CASH':
# # #                     continue

# # #                 ltp_data = live_ohlc_data.get(trade.symbol)
# # #                 ltp = ltp_data.get('ltp') if ltp_data else trade.entry_price

# # #                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
# # #                 unrealized_pnl += pnl

# # #                 if str(trade.id) in exiting_trade_ids:
# # #                     continue

# # #                 if ltp_data:
# # #                     self.monitor_stock_exit(trade, ltp)

# # #                 if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
# # #                     index_ltp_data = live_ohlc_data.get(trade.index_symbol)
# # #                     if index_ltp_data and index_ltp_data.get('ltp'):
# # #                         self.monitor_index_exit(trade, index_ltp_data['ltp'])

# # #             self._check_pnl_exit_conditions(unrealized_pnl)

# # #         except Exception as e:
# # #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

# # #     def _check_pnl_exit_conditions(self, unrealized_pnl):
# # #         """Checks if the total daily P&L has hit the profit or loss target."""
# # #         if not self.account.pnl_exit_enabled:
# # #             return

# # #         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        
# # #         # Only count CASH trades for cash PNL
# # #         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
# # #         total_brokerage = (closed_trades_count + len([t for t in self.open_trades.values() if t.trade_type == 'CASH'])) * self.account.brokerage_points_per_trade
# # #         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

# # #         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
# # #         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)

# # #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# # #             reason = f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})"
# # #             logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            
# # #             redis_client.sadd(self.limit_reached_key, 'TOTAL')
            
# # #             for trade in list(self.open_trades.values()):
# # #                 if trade.trade_type == 'CASH':
# # #                     self.exit_trade(trade, "Daily P&L Limit")

# # #     def monitor_stock_exit(self, trade, stock_ltp):
# # #         """Checks exit conditions for a single stock trade."""
# # #         try:
# # #             if trade.transaction_type == 'BUY':
# # #                 trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
# # #                 target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
# # #                 stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
# # #                 trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                
# # #                 if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
# # #                 elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
# # #                 elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
# # #             else: # SELL
# # #                 trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
# # #                 target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
# # #                 stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
# # #                 trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)

# # #                 if stock_ltp <= target: self.exit_trade(trade, "Stock Target Hit")
# # #                 elif stock_ltp >= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
# # #                 elif stock_ltp >= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
# # #         except Exception as e:
# # #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

# # #     def monitor_index_exit(self, trade, index_ltp):
# # #         """Checks index-based exit conditions."""
# # #         try:
# # #             if trade.transaction_type == 'BUY':
# # #                 trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
# # #                 target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
# # #                 stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
# # #                 trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)

# # #                 if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
# # #                 elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
# # #                 elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
# # #             else: # SELL
# # #                 trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
# # #                 target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
# # #                 stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
# # #                 trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                
# # #                 if index_ltp <= target: self.exit_trade(trade, "Index Target Hit")
# # #                 elif index_ltp >= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
# # #                 elif index_ltp >= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
# # #         except Exception as e:
# # #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)

# # #     def exit_trade(self, trade, reason=""):
# # #         """Places an exit order for a trade."""
# # #         lock_key = f"exit_lock_{trade.id}"
# # #         if redis_client.set(lock_key, 'locked', nx=True, ex=60):
# # #             try:
# # #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# # #                 exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                
# # #                 with transaction.atomic():
# # #                     trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # #                     if trade_to_update.status != 'OPEN':
# # #                         redis_client.srem(self.exiting_trades_key, trade.id)
# # #                         redis_client.delete(lock_key)
# # #                         return
                    
# # #                     order_id = self.place_order_with_retry(
# # #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
# # #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # #                         order_type=self.kite.ORDER_TYPE_MARKET
# # #                     )
# # #                     trade_to_update.status = 'PENDING_EXIT'
# # #                     trade_to_update.exit_order_id = order_id
# # #                     trade_to_update.save()
# # #                     logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
# # #             except AlgoTrade.DoesNotExist:
# # #                 logger.error(f"ALGO ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
# # #                 self.open_trades.pop(trade.id, None)
# # #                 redis_client.delete(lock_key)
# # #             except Exception as e:
# # #                 logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# # #                 redis_client.srem(self.exiting_trades_key, trade.id)
# # #                 redis_client.delete(lock_key)

# # #     def _batch_update_watermarks(self):
# # #         """Efficiently saves all watermark updates to the database in a single batch."""
# # #         if self.open_trades and time.time() - self.last_watermark_update_time > 3:
# # #             # Filter for trades that actually need watermarking (OPEN status)
# # #             trades_to_update = [t for t in self.open_trades.values() if t.status == 'OPEN']
# # #             if not trades_to_update:
# # #                 return

# # #             try:
# # #                 AlgoTrade.objects.bulk_update(
# # #                     trades_to_update, 
# # #                     ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
# # #                 )
# # #                 self.last_watermark_update_time = time.time()
# # #                 logger.debug(f"ALGO ({self.account.user.username}): Batch updated watermarks.")
# # #             except Exception as e:
# # #                 logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}")

# # #     def run(self):
# # #         """The main run loop for the client thread."""
# # #         if not self.is_running: return
# # #         logger.info(f"ALGO: Starting CASH trading thread for user {self.account.user.username}")
        
# # #         # Start the listener thread for order updates
# # #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# # #         order_listener_thread.start()

# # #         while self.is_running:
# # #             try:
# # #                 now_ts = time.time()
# # #                 self.daily_reset()

# # #                 if now_ts - self.last_settings_refresh_time > 60:
# # #                     self.account.refresh_from_db()
# # #                     self.last_settings_refresh_time = now_ts
                
# # #                 if is_trading_window_open(self.account) and self.account.is_algotrading_active:
# # #                     # Corrected time check: seconds must be compared to seconds
# # #                     if now_ts - self.last_api_reconciliation_time > (API_RECONCILIATION_INTERVAL_MINUTES * 60):
# # #                         self._periodic_api_reconcile()
# # #                         self.last_api_reconciliation_time = now_ts

# # #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# # #                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
# # #                     limit_flags = self._get_redis_set(self.limit_reached_key)

# # #                     self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)
# # #                     self.monitor_trades()

# # #                     if now_ts - self.last_watermark_update_time > 3:
# # #                         self._batch_update_watermarks()
# # #                         self.last_watermark_update_time = now_ts
                        
# # #                 time.sleep(getattr(settings, 'ALGO_LOOP_INTERVAL', 0.1))
# # #             except Account.DoesNotExist:
# # #                 logger.error(f"ALGO ({self.account.user.username}): Account no longer exists. Stopping thread.")
# # #                 self.is_running = False
# # #             except Exception as e:
# # #                 logger.critical(f"ALGO ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
# # #                 self.is_running = False

# # #         logger.info(f"ALGO: Stopping CASH trading thread for user {self.account.user.username}")

# # #     @transaction.atomic
# # #     def _periodic_api_reconcile(self):
# # #         """
# # #         A low-frequency, API-based reconciliation check for stuck trades.
# # #         """
# # #         logger.warning(f"ALGO ({self.account.user.username}): Running periodic API reconciliation for stuck CASH trades...")
# # #         pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY', trade_type='CASH')
        
# # #         if not pending_entries.exists():
# # #              logger.info(f"ALGO ({self.account.user.username}): No pending CASH entries found.")
# # #              return

# # #         for trade in pending_entries:
# # #             try:
# # #                 # Use a small sleep to prevent overwhelming the API
# # #                 time.sleep(1)
# # #                 order_history = self.kite.order_history(trade.entry_order_id)
# # #                 last_order = order_history[-1] if order_history else {}
# # #                 if last_order:
# # #                     self._reconcile_entry_from_event(trade.id, last_order)
# # #             except Exception as e:
# # #                 logger.error(f"ALGO ({self.account.user.username}): API reconcile failed for entry {trade.symbol}: {e}")

# # #         pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT', trade_type='CASH')
# # #         for trade in pending_exits:
# # #             try:
# # #                 time.sleep(1)
# # #                 order_history = self.kite.order_history(trade.exit_order_id)
# # #                 last_order = order_history[-1] if order_history else {}
# # #                 if last_order:
# # #                     self._reconcile_exit_from_event(trade.id, last_order)
# # #             except Exception as e:
# # #                 logger.error(f"ALGO ({self.account.user.username}): API reconcile failed for exit {trade.symbol}: {e}")


# # # class Command(BaseCommand):
# # #     help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

# # #     def handle(self, *args, **options):
# # #         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))
        
# # #         # CRITICAL: Call the function name as it exists in websocket.py
# # #         if not redis_client.exists('instrument_map'):
# # #             self.stdout.write(self.style.WARNING("Unified instrument map not found in Redis. Attempting to build it now..."))
# # #             try:
# # #                 # Correctly calling the function name from websocket.py
# # #                 cache_instruments_for_day()
# # #                 self.stdout.write(self.style.SUCCESS("Successfully built the unified instrument cache."))
# # #             except Exception as e:
# # #                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build instrument cache on startup: {e}"))
# # #                 self.stdout.write(self.style.ERROR("The Options Trading Engine may not be able to start any clients."))
        
# # #         def signal_handler(sig, frame):
# # #             self.stdout.write(self.style.WARNING('Shutdown signal received. Stopping threads gracefully...'))
# # #             shutdown_event.set()

# # #         signal.signal(signal.SIGINT, signal_handler)
# # #         signal.signal(signal.SIGTERM, signal_handler)

# # #         with ThreadPoolExecutor(max_workers=100) as executor:
# # #             while not shutdown_event.is_set():
# # #                 self.stdout.write("Checking for active algo clients...")
# # #                 try:
# # #                     # --- Cash Algo Clients Management ---
# # #                     with master_cash_lock:
# # #                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# # #                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        
# # #                         active_account_ids = {acc.id for acc in active_accounts}

# # #                         # Stop threads for deactivated accounts
# # #                         for account_id, client_data in list(running_client_threads.items()):
# # #                             if account_id not in active_account_ids or not client_data['instance'].is_running:
# # #                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
# # #                                 client_data['instance'].is_running = False
# # #                                 del running_client_threads[account_id]

# # #                         # Launch new CASH threads
# # #                         clients_to_launch = []
# # #                         for account in active_accounts:
# # #                             if account.id not in running_client_threads:
# # #                                 try:
# # #                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
# # #                                     client_instance = TradingClient(account)
# # #                                     if client_instance.is_running:
# # #                                         clients_to_launch.append(client_instance)
# # #                                     else:
# # #                                         self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
# # #                                 except Exception as e:
# # #                                     logger.error(f"Failed to initialize CASH client for account {account.id}: {e}", exc_info=True)
                        
# # #                         for client_instance in clients_to_launch:
# # #                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
# # #                             future = executor.submit(client_instance.run)
# # #                             running_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

# # #                     # --- Options Algo Clients Management ---
# # #                     with master_option_lock:
# # #                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
# # #                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                        
# # #                         active_option_ids = {acc.id for acc in active_option_accounts}
                        
# # #                         # Stop threads for deactivated accounts
# # #                         for account_id, client_data in list(running_option_client_threads.items()):
# # #                             if account_id not in active_option_ids or not client_data['instance'].is_running:
# # #                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
# # #                                 client_data['instance'].is_running = False
# # #                                 del running_option_client_threads[account_id]

# # #                         # Launch new OPTIONS threads
# # #                         option_clients_to_launch = []
# # #                         for account in active_option_accounts:
# # #                             if account.id not in running_option_client_threads:
# # #                                 try:
# # #                                     self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
# # #                                     client_instance = OptionsTradingClient(account)
# # #                                     if client_instance.is_running:
# # #                                         option_clients_to_launch.append(client_instance)
# # #                                     else:
# # #                                         self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
# # #                                 except Exception as e:
# # #                                     logger.error(f"Failed to initialize OPTIONS client for account {account.id}: {e}", exc_info=True)

# # #                         for client_instance in option_clients_to_launch:
# # #                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
# # #                             future = executor.submit(client_instance.run)
# # #                             running_option_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}
                        
# # #                         self.stdout.write(f"Currently managing {len(running_client_threads)} cash, {len(running_option_client_threads)} option clients.")

# # #                 except Exception as e:
# # #                     logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
# # #                 shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

# # #             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
# # #             for client_data in running_client_threads.values():
# # #                 client_data['instance'].is_running = False
# # #             for client_data in running_option_client_threads.values():
# # #                 client_data['instance'].is_running = False
                
# # #             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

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
# # # REMOVED: RetestBreakoutClient import
# # from trading.websockets import cache_instruments_for_day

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
# # # REMOVED: running_retest_client_threads and master_retest_lock
# # shutdown_event = threading.Event()

# # # --- Reconciliation Settings ---
# # # Max API calls per second for order history retrieval. 
# # API_CALL_LIMIT_PER_SECOND = 10
# # RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND
# # # Frequency to run the full reconciliation sweep (e.g., check all pending trades every 5 seconds)
# # RECONCILIATION_INTERVAL_SECONDS = 3


# # def is_trading_window_open(account):
# #     """
# #     Checks if the current time is within the user-defined trading window.
# #     """
# #     now = datetime.now(IST)
# #     if not account.trading_start_time or not account.trading_end_time:
# #         return False
# #     # Ensure all time checks are done within the correct day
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
# #         self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)
# #         # --- Redis Keys ---
# #         today_in_india = datetime.now(IST).date()
# #         # REMOVED client-specific watchlist keys (using global movers directly now)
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
# #         # --- New Attributes for Throttling ---
# #         self.last_reconcile_time = time.time()
        
# #         if not redis_client:
# #             logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
# #             self.is_running = False
# #             return # Exit early
# #         elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
# #             logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
# #             self.is_running = False
# #             return # Exit early
        
# #         self._load_open_trades_from_db()
# #         self._sync_trade_counts_from_db()

# #     def _get_redis_set(self, key):
# #         """
# #         Safely gets a set from Redis, correctly handling both bytes and strings to prevent crashes.
# #         """
# #         try:
# #             raw_set = redis_client.smembers(key) or set()
# #             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# #         except redis.RedisError as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
# #             return set()

# #     def _get_redis_json(self, key, default=None):
# #         """Safely gets and decodes a JSON object from Redis."""
# #         try:
# #             raw = redis_client.get(key)
# #             return json.loads(raw) if raw else default
# #         except (redis.RedisError, json.JSONDecodeError, TypeError):
# #             return default

# #     def _load_open_trades_from_db(self):
# #         """
# #         Loads any trades marked as 'OPEN', 'PENDING_ENTRY', or 'PENDING_EXIT' 
# #         from the DB into memory on startup for reconciliation.
# #         """
# #         try:
# #             open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'])
# #             for trade in open_trades_in_db:
# #                 self.open_trades[trade.id] = trade
# #             if open_trades_in_db.exists():
# #                 logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open/pending trades from DB.")
# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Could not load open trades from DB: {e}")

# #     def _sync_trade_counts_from_db(self):
# #         """Syncs the daily trade counts from the database to Redis on startup."""
# #         today_in_india = datetime.now(IST).date()
# #         self.account.refresh_from_db()

# #         if self.account.last_trade_date != today_in_india:
# #             self.account.last_trade_date = today_in_india
# #             self.account.buy_trades_today = 0
# #             self.account.sell_trades_today = 0
# #             self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
# #             redis_client.delete(self.limit_reached_key)
# #             redis_client.set(self.daily_pnl_key, 0, ex=86400) # Reset P&L key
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
# #         """Resets non-persistent Redis state for a new trading day."""
# #         today_in_india = datetime.now(IST).date()
# #         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

# #         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
# #             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
# #             try:
# #                 keys_to_delete = [
# #                     # Removed watchlist keys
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
# #         """Atomically checks and increments trade count in Redis using a Lua script."""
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
    
# #     # REMOVED: populate_watchlist function as it's no longer necessary.

# #     def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
# #         """
# #         Checks for breakout conditions by directly reading from global Redis movers list
# #         and applying all filters. (Simplified entry logic.)
# #         """
# #         try:
# #             if 'TOTAL' in limit_flags:
# #                 return

# #             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# #             if not live_ohlc_data:
# #                 return  # Exit early if no live data is available

# #             now_time = datetime.now(IST).time()
# #             currently_monitored = self._get_redis_set(self.monitored_symbols_key)

# #             LONG_PCT_THRESHOLD = 0.002    # 0.2%
# #             SHORT_PCT_THRESHOLD = -0.002  # -0.2%
            
# #             # --- Helper to apply all filters and return candidates ---
# #             def get_candidates(movers_key, threshold, top_n, sector_key, is_long):
# #                 raw_movers = self._get_redis_json(movers_key, [])
# #                 candidates = []
                
# #                 # 1. Filter by configured change threshold
# #                 if is_long:
# #                     candidates = [g for g in raw_movers if g.get('change', 0) < threshold][:top_n]
# #                 else:
# #                     candidates = [l for l in raw_movers if l.get('change', 0) > threshold][:top_n]
                    
# #                 # 2. Apply Sharia Filter
# #                 if self.account.use_sharia_compliant_stocks:
# #                     candidates = [c for c in candidates if c['symbol'] in self.sharia_stocks]
                
# #                 # 3. Apply Sector Filter
# #                 if self.account.use_sector_filter:
# #                     sectors = self._get_redis_json(sector_key, [])
# #                     allowed_sector_names = {s['symbol'] for s in sectors[:self.account.top_n_sectors]}
# #                     candidates = [c for c in candidates if c.get('sector') in allowed_sector_names]
                    
# #                 return candidates

# #             # --- Process Long Entries ---
# #             if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
# #                 buy_candidates = get_candidates(
# #                     'top_gainers', self.account.gainer_change_threshold, self.account.top_n_candidates, 'top_sectors', True
# #                 )
                
# #                 for stock_data in buy_candidates:
# #                     symbol = stock_data.get('symbol')
# #                     if symbol in today_traded_symbols or symbol in currently_monitored:
# #                         continue
                    
# #                     stock_data_live = live_ohlc_data.get(symbol)
# #                     if not stock_data_live: continue

# #                     ltp = stock_data_live.get('ltp', 0)
# #                     open_price = stock_data_live.get('open', 0)
# #                     # Note: We rely on the live_ohlc_data having accurate high/low
# #                     is_breakout = ltp >= stock_data_live.get('high', float('inf')) 
# #                     is_open_low = open_price > 0 and open_price == stock_data_live.get('low')
# #                     volume = stock_data_live.get('volume', 0)

# #                     pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
# #                     meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)

# #                     if is_breakout and is_open_low and volume > 2500 and meets_pct_condition:
# #                         logger.info(
# #                             f"ALGO ({self.account.user.username}): BUY for {symbol} triggered. "
# #                             f"open={open_price}, high={stock_data_live.get('high')}, low={stock_data_live.get('low')}, ltp={ltp}"
# #                         )
# #                         limits = circuit_limits.get(symbol)
# #                         if limits and ltp >= limits.get('upper', float('inf')):
# #                             logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
# #                             continue
                        
# #                         if redis_client.sadd(self.monitored_symbols_key, symbol):
# #                             if self.check_and_increment_trade_count('BUY'):
# #                                 self.place_algo_trade(symbol, ltp, 'BUY')
# #                             else:
# #                                 logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
# #                                 redis_client.sadd(self.limit_reached_key, 'BUY')
# #                                 self._check_total_limit()
# #                                 redis_client.srem(self.monitored_symbols_key, symbol)
# #                         else:
# #                             logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

# #             # --- Process Short Entries ---
# #             if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
# #                 sell_candidates = get_candidates(
# #                     'top_losers', self.account.loser_change_threshold, self.account.top_n_candidates, 'bottom_sectors', False
# #                 )

# #                 for stock_data in sell_candidates:
# #                     symbol = stock_data.get('symbol')
# #                     if symbol in today_traded_symbols or symbol in currently_monitored:
# #                         continue
                    
# #                     stock_data_live = live_ohlc_data.get(symbol)
# #                     if not stock_data_live: continue

# #                     ltp = stock_data_live.get('ltp', 0)
# #                     open_price = stock_data_live.get('open', 0)
# #                     is_breakdown = ltp <= stock_data_live.get('low', -float('inf'))
# #                     is_open_high = open_price > 0 and open_price == stock_data_live.get('high')
# #                     volume = stock_data_live.get('volume', 0)

# #                     pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
# #                     meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)

# #                     if is_breakdown and is_open_high and volume > 2500 and meets_pct_condition:
# #                         limits = circuit_limits.get(symbol)
# #                         if limits and ltp <= limits.get('lower', -float('inf')):
# #                             logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
# #                             continue

# #                         if redis_client.sadd(self.monitored_symbols_key, symbol):
# #                             if self.check_and_increment_trade_count('SELL'):
# #                                 self.place_algo_trade(symbol, ltp, 'SELL')
# #                             else:
# #                                 logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached.")
# #                                 redis_client.sadd(self.limit_reached_key, 'SELL')
# #                                 self._check_total_limit()
# #                                 redis_client.srem(self.monitored_symbols_key, symbol)
# #                         else:
# #                             logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)

# #     def _check_total_limit(self):
# #         """Helper to check if the total trade limit has been breached."""
# #         today_str = datetime.now(IST).date().isoformat()
# #         buy_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:BUY") or 0)
# #         sell_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:SELL") or 0)
# #         if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
# #             redis_client.sadd(self.limit_reached_key, 'TOTAL')
# #             logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit reached.")

# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# #     def place_order_with_retry(self, **kwargs):
# #         """Places a broker order with retry logic."""
# #         return self.kite.place_order(**kwargs)

# #     def place_algo_trade(self, symbol, ltp, transaction_type):
# #         """Places an algo trade order and handles all potential failure modes."""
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
# #                         # Using LTP to fetch the index price at the moment of entry
# #                         # NOTE: This is one of the remaining acceptable API calls (kite.ltp for entry index price)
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
# #                     # Use get() in case the trade was created but not yet in memory cache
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
# #             redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")
# #             # Remove the symbol from the monitored set on failure so it can be re-evaluated.
# #             if trade and trade.symbol:
# #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)

# #         except Exception as e:
# #             logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# #     @transaction.atomic
# #     def reconcile_trades(self):
# #         """
# #         Periodically reconciles PENDING trades using kite.order_history with a strict
# #         rate limit of 10 API calls per second.
# #         """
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
# #                 # CRITICAL: API Throttling enforced here (0.1s sleep per call).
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
# #                         # Check filled quantity, treat 0 fill as failed exit (revert to OPEN)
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
# #                             # Revert to OPEN since the exit failed/filled zero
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
# #         """Monitors all open trades for exit conditions using efficient Redis data only. 
# #            (API calls for LTP are removed here to use only live_ohlc_data)."""
# #         try:
# #             open_trades_list = list(self.open_trades.values())
# #             if not open_trades_list:
# #                 return

# #             # --- MODIFIED: Fetch live LTP/OHLC data from Redis ---
# #             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
# #             if not live_ohlc_data:
# #                 logger.warning(f"ALGO ({self.account.user.username}): Could not fetch live_ohlc_data from Redis for monitoring.")
# #                 return

# #             unrealized_pnl = 0
# #             exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

# #             for trade in open_trades_list:
# #                 # 1. Get LTP for the stock
# #                 stock_data = live_ohlc_data.get(trade.symbol)
# #                 ltp = stock_data.get('ltp') if stock_data else trade.entry_price

# #                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
# #                 unrealized_pnl += pnl

# #                 if str(trade.id) in exiting_trade_ids:
# #                     continue

# #                 if stock_data: # If we have data for the stock, check stock-based exit
# #                     self.monitor_stock_exit(trade, ltp)

# #                 # 2. Get LTP for the index
# #                 if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
# #                     index_data = live_ohlc_data.get(trade.index_symbol)
# #                     if index_data and index_data.get('ltp'):
# #                         self.monitor_index_exit(trade, index_data['ltp'])

# #             self._check_pnl_exit_conditions(unrealized_pnl)

# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)
    
# #     def _check_pnl_exit_conditions(self, unrealized_pnl):
# #         """Checks if the total daily P&L has hit the profit or loss target."""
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

# #     def monitor_stock_exit(self, trade, stock_ltp):
# #         """Checks exit conditions for a single stock trade."""
# #         try:
# #             if trade.transaction_type == 'BUY':
# #                 trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
# #                 target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
# #                 stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
# #                 trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                
# #                 if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
# #                 elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
# #                 elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
# #             else: # SELL
# #                 trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
# #                 target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
# #                 stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
# #                 trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)

# #                 if stock_ltp <= target: self.exit_trade(trade, "Stock Target Hit")
# #                 elif stock_ltp >= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
# #                 elif stock_ltp >= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

# #     def monitor_index_exit(self, trade, index_ltp):
# #         """Checks index-based exit conditions."""
# #         try:
# #             if trade.transaction_type == 'BUY':
# #                 trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
# #                 target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
# #                 stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
# #                 trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)

# #                 if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
# #                 elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
# #                 elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
# #             else: # SELL
# #                 trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
# #                 target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
# #                 stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
# #                 trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                
# #                 if index_ltp <= target: self.exit_trade(trade, "Index Target Hit")
# #                 elif index_ltp >= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
# #                 elif index_ltp >= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
# #         except Exception as e:
# #             logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)

# #     def exit_trade(self, trade, reason=""):
# #         """Places an exit order for a trade."""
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
# #         """Efficiently saves all watermark updates to the database in a single batch."""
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
# #         """The main run loop for the client thread."""
# #         if not self.is_running: return
# #         logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        
# #         # Removed: watchlist_thread = threading.Thread(target=self.populate_watchlist, daemon=True)
# #         # Removed: watchlist_thread.start()

# #         while self.is_running:
# #             try:
# #                 now_ts = time.time()
# #                 self.daily_reset()

# #                 if now_ts - self.last_settings_refresh_time > 60:
# #                     self.account.refresh_from_db()
# #                     self.last_settings_refresh_time = now_ts
                
# #                 if is_trading_window_open(self.account):
                    
# #                     # --- Throttled API Reconciliation Check ---
# #                     if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# #                         self.reconcile_trades()
# #                         self.last_reconcile_time = now_ts

# #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# #                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
# #                     limit_flags = self._get_redis_set(self.limit_reached_key)

# #                     self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)
# #                     self.monitor_trades()

# #                     if now_ts - self.last_watermark_update_time > 3:
# #                         self._batch_update_watermarks()
# #                         self.last_watermark_update_time = now_ts
                        
# #                 # Small sleep to keep the monitoring loop responsive without burning CPU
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
# #         # --- NEW: Self-healing check for NFO instrument cache ---
# #         if not redis_client.exists('nfo_instrument_cache'):
# #             self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
# #             try:
# #                 # Assuming this utility is available in the option engine file
# #                 from trading.option_trading_engine import cache_nfo_instruments_for_day
# #                 cache_nfo_instruments_for_day()
# #                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
# #             except Exception as e:
# #                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {e}"))
# #                 self.stdout.write(self.style.ERROR("The Options Trading Engine will not be able to start any clients."))
        
# #         def signal_handler(sig, frame):
# #             self.stdout.write(self.style.WARNING('Shutdown signal received. Stopping threads gracefully...'))
# #             shutdown_event.set()

# #         signal.signal(signal.SIGINT, signal_handler)
# #         signal.signal(signal.SIGTERM, signal_handler)

# #         with ThreadPoolExecutor(max_workers=100) as executor:
# #             while not shutdown_event.is_set():
# #                 self.stdout.write("Checking for active algo clients...")
# #                 try:
# #                     # --- Cash Algo Clients ---
# #                     with master_lock:
# #                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# #                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        
# #                         active_account_ids = {acc.id for acc in active_accounts}

# #                         # Stop threads for deactivated accounts
# #                         for account_id, client_data in list(running_client_threads.items()):
# #                             if account_id not in active_account_ids or not client_data['instance'].is_running:
# #                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
# #                                 client_data['instance'].is_running = False
# #                                 del running_client_threads[account_id]

# #                         # --- PHASE 1: INITIALIZE ALL NEW CLIENTS SAFELY ---
# #                         clients_to_launch = []
# #                         for account in active_accounts:
# #                             if account.id not in running_client_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
# #                                     client_instance = TradingClient(account)
# #                                     if client_instance.is_running:
# #                                         clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as e:
# #                                     logger.error(f"Failed to initialize CASH client for account {account.id}: {e}", exc_info=True)
                        
# #                         # --- PHASE 2: LAUNCH ALL INITIALIZED CLIENTS INSTANTLY ---
# #                         for client_instance in clients_to_launch:
# #                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

# #                     # --- Options Algo Clients ---
# #                     with master_option_lock:
# #                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
# #                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                        
# #                         active_option_ids = {acc.id for acc in active_option_accounts}
                        
# #                         # Stop threads for deactivated accounts
# #                         for account_id, client_data in list(running_option_client_threads.items()):
# #                             if account_id not in active_option_ids or not client_data['instance'].is_running:
# #                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
# #                                 client_data['instance'].is_running = False
# #                                 del running_option_client_threads[account_id]

# #                         # --- PHASE 1: INITIALIZE ALL NEW OPTION CLIENTS SAFELY ---
# #                         option_clients_to_launch = []
# #                         for account in active_option_accounts:
# #                             if account.id not in running_option_client_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
# #                                     client_instance = OptionsTradingClient(account)
# #                                     if client_instance.is_running:
# #                                         option_clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as e:
# #                                     logger.error(f"Failed to initialize OPTIONS client for account {account.id}: {e}", exc_info=True)

# #                         # --- PHASE 2: LAUNCH ALL INITIALIZED OPTION CLIENTS INSTANTLY ---
# #                         for client_instance in option_clients_to_launch:
# #                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_option_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}
                        
# #                     # REMOVED: Retest Breakout Clients management block

# #                     self.stdout.write(f"Currently managing {len(running_client_threads)} cash, {len(running_option_client_threads)} option clients.")

# #                 except Exception as e:
# #                     logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
# #                 shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

# #             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
# #             for client_data in running_client_threads.values():
# #                 client_data['instance'].is_running = False
# #             for client_data in running_option_client_threads.values():
# #                 client_data['instance'].is_running = False
# #             # REMOVED: Retest client shutdown loop
                
# #             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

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
#         self.stock_index_map = settings.STOCK_INDEX_MAPPING # Cache mapping for fast lookup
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
    
#     # --- New Utility Function to get initial stock candidates based on settings ---
#     def _get_trade_candidates(self, is_long, live_ohlc_data):
#         """
#         Generates the list of stocks to check for breakouts, based on the intra-sector filter setting.
#         Returns a list of dictionaries: [{'symbol': 'TCS', 'change': 5.2, 'sector': 'NIFTY IT'}, ...]
#         """
#         candidates = []
        
#         # 1. Determine the relevant sector list (Top or Bottom sectors)
#         sector_key = 'top_sectors' if is_long else 'bottom_sectors'
#         movers_key = 'top_gainers' if is_long else 'top_losers'
#         threshold = self.account.gainer_change_threshold if is_long else self.account.loser_change_threshold
#         top_n_sectors = self.account.top_n_sectors
        
#         sectors = self._get_redis_json(sector_key, [])
#         allowed_sector_names = {s['symbol'] for s in sectors[:top_n_sectors]}
        
#         if self.account.intra_sector_filter_enabled:
#             # --- Mode 1: Intra-Sector Filter (Bypass overall movers, check all stocks in top N sectors) ---
#             potential_symbols = {
#                 symbol for symbol, index in self.stock_index_map.items() 
#                 if index in allowed_sector_names
#             }
            
#             for symbol in potential_symbols:
#                 stock_data = live_ohlc_data.get(symbol)
#                 if stock_data:
#                     # Note: 'change' here is the % change from yesterday's close (assumed to be stored in Redis)
#                     change = stock_data.get('change', 0)
#                     sector = self.stock_index_map.get(symbol)
                    
#                     # Apply percentage change filter (0 < change < threshold for long, threshold < change < 0 for short)
#                     if (is_long and 0 < change < threshold) or (not is_long and threshold < change < 0):
#                         candidates.append({'symbol': symbol, 'change': change, 'sector': sector})

#         else:
#             # --- Mode 2: Standard Filter (Use overall top movers, then apply optional sector filter) ---
#             raw_movers = self._get_redis_json(movers_key, [])
#             top_n_candidates = self.account.top_n_candidates
            
#             # 1. Apply Top N and Price Change Threshold
#             if is_long:
#                 candidates = [g for g in raw_movers if g.get('change', 0) < threshold][:top_n_candidates]
#             else:
#                 candidates = [l for l in raw_movers if l.get('change', 0) > threshold][:top_n_candidates]

#             # 2. Apply optional Sector Filter to the top candidates list
#             # This is the original `use_sector_filter` setting
#             if self.account.use_sector_filter:
#                 candidates = [c for c in candidates if c.get('sector') in allowed_sector_names]
        
#         # 3. Apply Sharia Filter to the final candidate list, regardless of mode
#         if self.account.use_sharia_compliant_stocks:
#             candidates = [c for c in candidates if c['symbol'] in self.sharia_stocks]
            
#         return candidates

#     def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
#         """
#         Checks for breakout conditions by directly reading from global Redis movers list
#         and applying all filters, respecting the intra-sector mode.
#         """
#         try:
#             if 'TOTAL' in limit_flags:
#                 return

#             live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
#             if not live_ohlc_data:
#                 return  # Exit early if no live data is available

#             now_time = datetime.now(IST).time()
#             currently_monitored = self._get_redis_set(self.monitored_symbols_key)

#             LONG_PCT_THRESHOLD = 0.002    # 0.2% price move from open
#             SHORT_PCT_THRESHOLD = -0.002  # -0.2% price move from open
#             PCT_TOLERANCE = 0.0008 # 0.08% Tolerance for open==high/low condition
            
#             # Get the minimum volume filter set by the user
#             min_volume = self.account.algotrading_volume
            
#             # --- Process Long Entries (BUY) ---
#             if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
#                 # Get candidates based on current mode (Top movers OR Intra-sector stocks)
#                 buy_candidates = self._get_trade_candidates(is_long=True, live_ohlc_data=live_ohlc_data)
                
#                 for stock_data in buy_candidates:
#                     symbol = stock_data.get('symbol')
#                     if symbol in today_traded_symbols or symbol in currently_monitored:
#                         continue
                    
#                     stock_data_live = live_ohlc_data.get(symbol)
#                     if not stock_data_live: continue

#                     ltp = stock_data_live.get('ltp', 0)
#                     open_price = stock_data_live.get('open', 0)
#                     low_price = stock_data_live.get('low', float('inf'))
                    
#                     # Entry Conditions
#                     is_breakout = ltp >= stock_data_live.get('high', float('inf')) 
#                     volume = stock_data_live.get('volume', 0)
#                     meets_volume_condition = volume >= min_volume # Using the new user-defined volume filter

#                     pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
#                     meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)
                    
#                     is_open_low_check = False
#                     if open_price > 0:
#                         if getattr(self.account, 'pct_change_long_tolerance_band_enabled', False):
#                             # New tolerance check: |Open - Low| <= 0.08% of Open
#                             tolerance = open_price * PCT_TOLERANCE
#                             if abs(open_price - low_price) <= tolerance:
#                                 is_open_low_check = True
#                         else:
#                             # Original strict open == low check
#                             is_open_low_check = open_price == low_price

#                     if is_breakout and is_open_low_check and meets_volume_condition and meets_pct_condition:
#                         logger.info(
#                             f"ALGO ({self.account.user.username}): BUY for {symbol} triggered. "
#                             f"Open={open_price}, High={stock_data_live.get('high')}, Low={low_price}, LTP={ltp}, Volume={volume}"
#                         )
#                         limits = circuit_limits.get(symbol)
#                         if limits and ltp >= limits.get('upper', float('inf')):
#                             logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
#                             continue
                        
#                         if redis_client.sadd(self.monitored_symbols_key, symbol):
#                             if self.check_and_increment_trade_count('BUY'):
#                                 self.place_algo_trade(symbol, ltp, 'BUY')
#                             else:
#                                 logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
#                                 redis_client.sadd(self.limit_reached_key, 'BUY')
#                                 self._check_total_limit()
#                                 redis_client.srem(self.monitored_symbols_key, symbol)
#                         else:
#                             logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

#             # --- Process Short Entries (SELL) ---
#             if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
#                 # Get candidates based on current mode (Top movers OR Intra-sector stocks)
#                 sell_candidates = self._get_trade_candidates(is_long=False, live_ohlc_data=live_ohlc_data)

#                 for stock_data in sell_candidates:
#                     symbol = stock_data.get('symbol')
#                     if symbol in today_traded_symbols or symbol in currently_monitored:
#                         continue
                    
#                     stock_data_live = live_ohlc_data.get(symbol)
#                     if not stock_data_live: continue

#                     ltp = stock_data_live.get('ltp', 0)
#                     open_price = stock_data_live.get('open', 0)
#                     high_price = stock_data_live.get('high', 0)
                    
#                     # Entry Conditions
#                     is_breakdown = ltp <= stock_data_live.get('low', -float('inf'))
#                     volume = stock_data_live.get('volume', 0)
#                     meets_volume_condition = volume >= min_volume # Using the new user-defined volume filter

#                     pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
#                     meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)
                    
#                     is_open_high_check = False
#                     if open_price > 0:
#                         if getattr(self.account, 'pct_change_short_tolerance_band_enabled', False):
#                             # New tolerance check: |Open - High| <= 0.08% of Open
#                             tolerance = open_price * PCT_TOLERANCE
#                             if abs(open_price - high_price) <= tolerance:
#                                 is_open_high_check = True
#                         else:
#                             # Original strict open == high check
#                             is_open_high_check = open_price == high_price

#                     if is_breakdown and is_open_high_check and meets_volume_condition and meets_pct_condition:
#                         logger.info(
#                             f"ALGO ({self.account.user.username}): SELL for {symbol} triggered. "
#                             f"Open={open_price}, High={high_price}, Low={stock_data_live.get('low')}, LTP={ltp}, Volume={volume}"
#                         )
#                         limits = circuit_limits.get(symbol)
#                         if limits and ltp <= limits.get('lower', -float('inf')):
#                             logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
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
#             # Redis DECRBY is safe even if key doesn't exist or is 0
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
#                             # Calculate PnL based on the actual average exit price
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
#                 # 1. Get LTP for the stock
#                 stock_data = live_ohlc_data.get(trade.symbol)
#                 ltp = stock_data.get('ltp') if stock_data else trade.entry_price

#                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
#                 unrealized_pnl += pnl

#                 if str(trade.id) in exiting_trade_ids:
#                     continue

#                 if stock_data: # If we have data for the stock, check stock-based exit
#                     self.monitor_stock_exit(trade, ltp)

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
#         # The number of open trades is len(self.open_trades)
#         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
#         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

#         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
#         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)

#         if net_pnl >= profit_target or net_pnl <= stop_loss:
#             reason = f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})"
#             logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            
#             # This flag prevents any new trades for the rest of the day
#             redis_client.sadd(self.limit_reached_key, 'TOTAL')
            
#             for trade in list(self.open_trades.values()):
#                 self.exit_trade(trade, "Daily P&L Limit")

#     def monitor_stock_exit(self, trade, stock_ltp):
#         """Checks exit conditions for a single stock trade."""
#         try:
#             # Save the new watermarks before checking exit conditions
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
#             # Save the new index watermarks before checking exit conditions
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
#         # Update is now triggered by run() on a timer, so we only need to check if there are open trades.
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
                
#                 if is_trading_window_open(self.account):
                    
#                     # --- Throttled API Reconciliation Check ---
#                     if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
#                         self.reconcile_trades()
#                         self.last_reconcile_time = now_ts

#                     circuit_limits = self._get_redis_json('circuit_limits', {})
#                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
#                     limit_flags = self._get_redis_set(self.limit_reached_key)

#                     self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)
#                     self.monitor_trades()

#                     if now_ts - self.last_watermark_update_time > 3:
#                         self._batch_update_watermarks()
#                         self.last_watermark_update_time = now_ts
                        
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
# REMOVED: RetestBreakoutClient import
from trading.websockets import cache_instruments_for_day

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
# REMOVED: running_retest_client_threads and master_retest_lock
shutdown_event = threading.Event()

# --- Reconciliation Settings ---
# Max API calls per second for order history retrieval. 
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND
# Frequency to run the full reconciliation sweep (e.g., check all pending trades every 5 seconds)
RECONCILIATION_INTERVAL_SECONDS = 3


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
    This version relies exclusively on periodic API checks for order reconciliation and 
    uses Redis for all live market data (LTP/OHLC) lookups.
    """
    def __init__(self, account):
        logger.info(f"ALGO ({account.user.username}): Initializing TradingClient.")
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)
        self.stock_index_map = settings.STOCK_INDEX_MAPPING # Cache mapping for fast lookup
        # --- Redis Keys ---
        today_in_india = datetime.now(IST).date()
        # REMOVED client-specific watchlist keys (using global movers directly now)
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
        # --- New Attributes for Throttling ---
        self.last_reconcile_time = time.time()
        
        if not redis_client:
            logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
            return # Exit early
        elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
            self.is_running = False
            return # Exit early
        
        logger.info(f"ALGO ({self.account.user.username}): Redis and config checks passed. Loading open trades and syncing counts.")
        self._load_open_trades_from_db()
        self._sync_trade_counts_from_db()
        logger.info(f"ALGO ({self.account.user.username}): Initialization complete. is_running={self.is_running}")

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
        """
        Loads any trades marked as 'OPEN', 'PENDING_ENTRY', or 'PENDING_EXIT' 
        from the DB into memory on startup for reconciliation.
        """
        logger.info(f"ALGO ({self.account.user.username}): Loading open/pending trades from DB.")
        try:
            open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'])
            for trade in open_trades_in_db:
                self.open_trades[trade.id] = trade
            num_loaded = len(self.open_trades)
            if open_trades_in_db.exists():
                logger.info(f"ALGO ({self.account.user.username}): Loaded {num_loaded} open/pending trades from DB. Trade IDs: {list(self.open_trades.keys())}")
            else:
                logger.info(f"ALGO ({self.account.user.username}): No open/pending trades found in DB.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Could not load open trades from DB: {e}")

    def _sync_trade_counts_from_db(self):
        """Syncs the daily trade counts from the database to Redis on startup."""
        logger.info(f"ALGO ({self.account.user.username}): Syncing trade counts and P&L from DB to Redis.")
        today_in_india = datetime.now(IST).date()
        self.account.refresh_from_db()

        if self.account.last_trade_date != today_in_india:
            logger.info(f"ALGO ({self.account.user.username}): New trading day detected. Resetting trade counts and P&L.")
            self.account.last_trade_date = today_in_india
            self.account.buy_trades_today = 0
            self.account.sell_trades_today = 0
            self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
            redis_client.delete(self.limit_reached_key)
            redis_client.set(self.daily_pnl_key, 0, ex=86400) # Reset P&L key
            logger.info(f"ALGO ({self.account.user.username}): New trading day. Resetting trade counts complete.")
        else:
            start_of_day = IST.localize(datetime.combine(today_in_india, dt_time.min))
            closed_trades = AlgoTrade.objects.filter(
                account=self.account, status='CLOSED', exit_time__gte=start_of_day
            )
            realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
            redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
            logger.info(f"ALGO ({self.account.user.username}): Synced today's realized P&L to Redis: {realized_pnl:.2f}. Closed trades count: {closed_trades.count()}")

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
                    # Removed watchlist keys
                    self.exiting_trades_key, self.monitored_symbols_key,
                    self.token_expired_key,
                    f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
                    f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
                ]
                num_deleted = redis_client.delete(*keys_to_delete)
                logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete. Deleted {num_deleted} keys.")
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")
        else:
            logger.debug(f"ALGO ({self.account.user.username}): Daily reset already performed today.")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_trade_count(self, trade_type):
        """Atomically checks and increments trade count in Redis using a Lua script."""
        key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day
        logger.debug(f"ALGO ({self.account.user.username}): Checking trade count for {trade_type}. Max: {max_trades}, Key: {key}")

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
            result = bool(redis_client.eval(lua_script, 1, key, max_trades))
            current_count = int(redis_client.get(key) or 0)
            logger.debug(f"ALGO ({self.account.user.username}): {trade_type} trade count check result: {result}. Current count: {current_count}/{max_trades}")
            return result
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
            return False
    
    # # # --- New Utility Function to get initial stock candidates based on settings ---
    # # def _get_trade_candidates(self, is_long, live_ohlc_data):
    # #     """
    # #     Generates the list of stocks to check for breakouts, based on the intra-sector filter setting.
    # #     Returns a list of dictionaries: [{'symbol': 'TCS', 'change': 5.2, 'sector': 'NIFTY IT'}, ...]
    # #     """
    # #     logger.info(f"ALGO ({self.account.user.username}): Generating trade candidates for {'LONG' if is_long else 'SHORT'}. Intra-sector filter: {self.account.intra_sector_filter_enabled}, Sector filter: {self.account.use_sector_filter}, Sharia: {self.account.use_sharia_compliant_stocks}")
        
    # #     candidates = []
        
    # #     # 1. Determine the relevant sector list (Top or Bottom sectors)
    # #     sector_key = 'top_sectors' if is_long else 'bottom_sectors'
    # #     movers_key = 'top_gainers' if is_long else 'top_losers'
    # #     threshold = self.account.gainer_change_threshold if is_long else self.account.loser_change_threshold
    # #     top_n_sectors = self.account.top_n_sectors
        
    # #     sectors = self._get_redis_json(sector_key, [])
    # #     allowed_sector_names = {s['symbol'] for s in sectors[:top_n_sectors]}
    # #     logger.debug(f"ALGO ({self.account.user.username}): Allowed sectors: {allowed_sector_names}. Threshold: {threshold}%, Top N sectors: {top_n_sectors}")
        
    # #     if self.account.intra_sector_filter_enabled:
    # #         # --- Mode 1: Intra-Sector Filter (Bypass overall movers, check all stocks in top N sectors) ---
    # #         logger.info(f"ALGO ({self.account.user.username}): Using Intra-Sector mode. Scanning all stocks in top {top_n_sectors} sectors.")
    # #         potential_symbols = {
    # #             symbol for symbol, index in self.stock_index_map.items() 
    # #             if index in allowed_sector_names
    # #         }
    # #         logger.debug(f"ALGO ({self.account.user.username}): Potential symbols from sectors: {len(potential_symbols)} symbols.")
            
    # #         for symbol in potential_symbols:
    # #             stock_data = live_ohlc_data.get(symbol)
    # #             if stock_data:
    # #                 # Note: 'change' here is the % change from yesterday's close (assumed to be stored in Redis)
    # #                 change = stock_data.get('change', 0)
    # #                 sector = self.stock_index_map.get(symbol)
                    
    # #                 # Apply percentage change filter (0 < change < threshold for long, threshold < change < 0 for short)
    # #                 change_condition = (is_long and 0 < change < threshold) or (not is_long and threshold < change < 0)
    # #                 if change_condition:
    # #                     candidates.append({'symbol': symbol, 'change': change, 'sector': sector})
    # #                     logger.debug(f"ALGO ({self.account.user.username}): Candidate added in intra-sector mode: {symbol}, change={change}%, sector={sector}")

    # #     else:
    # #         # --- Mode 2: Standard Filter (Use overall top movers, then apply optional sector filter) ---
    # #         logger.info(f"ALGO ({self.account.user.username}): Using Standard mode with top movers. Top N candidates: {self.account.top_n_candidates}")
    # #         raw_movers = self._get_redis_json(movers_key, [])
    # #         logger.debug(f"ALGO ({self.account.user.username}): Raw movers fetched: {len(raw_movers)} items.")
            
    # #         # 1. Apply Top N and Price Change Threshold
    # #         if is_long:
    # #             candidates = [g for g in raw_movers if g.get('change', 0) < threshold][:self.account.top_n_candidates]
    # #         else:
    # #             candidates = [l for l in raw_movers if l.get('change', 0) > threshold][:self.account.top_n_candidates]
    # #         logger.debug(f"ALGO ({self.account.user.username}): After threshold filter: {len(candidates)} candidates. Examples: {candidates[:3] if candidates else 'None'}")

    # #         # 2. Apply optional Sector Filter to the top candidates list
    # #         # This is the original `use_sector_filter` setting
    # #         if self.account.use_sector_filter:
    # #             initial_count = len(candidates)
    # #             candidates = [c for c in candidates if c.get('sector') in allowed_sector_names]
    # #             logger.debug(f"ALGO ({self.account.user.username}): After sector filter: {len(candidates)}/{initial_count} candidates retained.")
        
    # #     # 3. Apply Sharia Filter to the final candidate list, regardless of mode
    # #     if self.account.use_sharia_compliant_stocks:
    # #         initial_count = len(candidates)
    # #         candidates = [c for c in candidates if c['symbol'] in self.sharia_stocks]
    # #         logger.debug(f"ALGO ({self.account.user.username}): After Sharia filter: {len(candidates)}/{initial_count} candidates retained.")
            
    # #     logger.info(f"ALGO ({self.account.user.username}): Final candidates for {'LONG' if is_long else 'SHORT'}: {len(candidates)} symbols. Examples: {[c['symbol'] for c in candidates[:5]]}")
    # #     return candidates

    # # def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
    # #     """
    # #     Checks for breakout conditions by directly reading from global Redis movers list
    # #     and applying all filters, respecting the intra-sector mode.
    # #     """
    # #     logger.info(f"ALGO ({self.account.user.username}): Starting breakout check. Traded today: {len(today_traded_symbols)}, Monitored: {len(self._get_redis_set(self.monitored_symbols_key))}, Limits: {limit_flags}, Circuit limits available: {bool(circuit_limits)}")
    # #     try:
    # #         if 'TOTAL' in limit_flags:
    # #             logger.warning(f"ALGO ({self.account.user.username}): TOTAL limit reached. Skipping breakout check.")
    # #             return

    # #         live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
    # #         if not live_ohlc_data:
    # #             logger.warning(f"ALGO ({self.account.user.username}): No live OHLC data in Redis. Skipping breakout check.")
    # #             return  # Exit early if no live data is available

    # #         logger.debug(f"ALGO ({self.account.user.username}): Live OHLC data keys: {len(live_ohlc_data)} symbols.")

    # #         now_time = datetime.now(IST).time()
    # #         currently_monitored = self._get_redis_set(self.monitored_symbols_key)

    # #         LONG_PCT_THRESHOLD = 0.002    # 0.2% price move from open
    # #         SHORT_PCT_THRESHOLD = -0.002  # -0.2% price move from open
    # #         PCT_TOLERANCE = 0.0008 # 0.08% Tolerance for open==high/low condition
            
    # #         # Get the minimum volume filter set by the user
    # #         min_volume = self.account.algotrading_volume
    # #         logger.info(f"ALGO ({self.account.user.username}): Breakout params - Min volume: {min_volume}, Long threshold: {LONG_PCT_THRESHOLD*100}%, Short threshold: {SHORT_PCT_THRESHOLD*100}%, Tolerance: {PCT_TOLERANCE*100}%")

    # #         # --- Process Long Entries (BUY) ---
    # #         if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
    # #             logger.info(f"ALGO ({self.account.user.username}): Checking BUY breakouts. Current time: {now_time}, Entry start: {self.account.long_entry_start_time}")
    # #             # Get candidates based on current mode (Top movers OR Intra-sector stocks)
    # #             buy_candidates = self._get_trade_candidates(is_long=True, live_ohlc_data=live_ohlc_data)
                
    # #             for stock_data in buy_candidates:
    # #                 symbol = stock_data.get('symbol')
    # #                 if symbol in today_traded_symbols:
    # #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} - already traded today.")
    # #                     continue
    # #                 if symbol in currently_monitored:
    # #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} - already monitored.")
    # #                     continue
                    
    # #                 stock_data_live = live_ohlc_data.get(symbol)
    # #                 if not stock_data_live:
    # #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} - no live data.")
    # #                     continue

    # #                 ltp = stock_data_live.get('ltp', 0)
    # #                 open_price = stock_data_live.get('open', 0)
    # #                 low_price = stock_data_live.get('low', float('inf'))
    # #                 high_price = stock_data_live.get('high', float('inf'))  # Added for logging
                    
    # #                 # Entry Conditions
    # #                 is_breakout = ltp >= high_price 
    # #                 volume = stock_data_live.get('volume', 0)
    # #                 meets_volume_condition = volume >= min_volume # Using the new user-defined volume filter

    # #                 pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
    # #                 meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)
                    
    # #                 is_open_low_check = False
    # #                 if open_price > 0:
    # #                     if getattr(self.account, 'pct_change_long_tolerance_band_enabled', False):
    # #                         # New tolerance check: |Open - Low| <= 0.08% of Open
    # #                         tolerance = open_price * PCT_TOLERANCE
    # #                         is_open_low_check = abs(open_price - low_price) <= tolerance
    # #                         logger.debug(f"ALGO ({self.account.user.username}): {symbol} tolerance check: |{open_price}-{low_price}|={abs(open_price - low_price):.2f} <= {tolerance:.2f} -> {is_open_low_check}")
    # #                     else:
    # #                         # Original strict open == low check
    # #                         is_open_low_check = open_price == low_price
    # #                         logger.debug(f"ALGO ({self.account.user.username}): {symbol} strict open==low check: {open_price} == {low_price} -> {is_open_low_check}")

    # #                 logger.debug(f"ALGO ({self.account.user.username}): {symbol} BUY conditions - Breakout: {is_breakout} (LTP={ltp} >= High={high_price}), OpenLow: {is_open_low_check}, Volume: {volume} >= {min_volume} -> {meets_volume_condition}, PctMove: {pct_move_from_open*100 if pct_move_from_open else None}% >= {LONG_PCT_THRESHOLD*100}% -> {meets_pct_condition}")

    # #                 if is_breakout and is_open_low_check and meets_volume_condition and meets_pct_condition:
    # #                     logger.info(
    # #                         f"ALGO ({self.account.user.username}): BUY for {symbol} triggered. "
    # #                         f"Open={open_price}, High={high_price}, Low={low_price}, LTP={ltp}, Volume={volume}, PctMove={pct_move_from_open*100:.2f}%"
    # #                     )
    # #                     limits = circuit_limits.get(symbol)
    # #                     if limits and ltp >= limits.get('upper', float('inf')):
    # #                         logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit: {limits}")
    # #                         continue
                        
    # #                     if redis_client.sadd(self.monitored_symbols_key, symbol):
    # #                         logger.info(f"ALGO ({self.account.user.username}): Added {symbol} to monitored symbols.")
    # #                         if self.check_and_increment_trade_count('BUY'):
    # #                             logger.info(f"ALGO ({self.account.user.username}): BUY limit check passed. Placing trade for {symbol}.")
    # #                             self.place_algo_trade(symbol, ltp, 'BUY')
    # #                         else:
    # #                             logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached for {symbol}.")
    # #                             redis_client.sadd(self.limit_reached_key, 'BUY')
    # #                             self._check_total_limit()
    # #                             redis_client.srem(self.monitored_symbols_key, symbol)
    # #                             logger.info(f"ALGO ({self.account.user.username}): Removed {symbol} from monitored due to limit.")
    # #                     else:
    # #                         logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
    # #                 else:
    # #                     logger.debug(f"ALGO ({self.account.user.username}): {symbol} BUY not triggered - missing conditions.")

    # #         # --- Process Short Entries (SELL) ---
    # #         if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
    # #             logger.info(f"ALGO ({self.account.user.username}): Checking SELL breakdowns. Current time: {now_time}, Entry start: {self.account.short_entry_start_time}")
    # #             # Get candidates based on current mode (Top movers OR Intra-sector stocks)
    # #             sell_candidates = self._get_trade_candidates(is_long=False, live_ohlc_data=live_ohlc_data)

    # #             for stock_data in sell_candidates:
    # #                 symbol = stock_data.get('symbol')
    # #                 if symbol in today_traded_symbols:
    # #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} - already traded today.")
    # #                     continue
    # #                 if symbol in currently_monitored:
    # #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} - already monitored.")
    # #                     continue
                    
    # #                 stock_data_live = live_ohlc_data.get(symbol)
    # #                 if not stock_data_live:
    # #                     logger.debug(f"ALGO ({self.account.user.username}): Skipping {symbol} - no live data.")
    # #                     continue

    # #                 ltp = stock_data_live.get('ltp', 0)
    # #                 open_price = stock_data_live.get('open', 0)
    # #                 high_price = stock_data_live.get('high', 0)
    # #                 low_price = stock_data_live.get('low', -float('inf'))  # Added for logging
                    
    # #                 # Entry Conditions
    # #                 is_breakdown = ltp <= low_price
    # #                 volume = stock_data_live.get('volume', 0)
    # #                 meets_volume_condition = volume >= min_volume # Using the new user-defined volume filter

    # #                 pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
    # #                 meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)
                    
    # #                 is_open_high_check = False
    # #                 if open_price > 0:
    # #                     if getattr(self.account, 'pct_change_short_tolerance_band_enabled', False):
    # #                         # New tolerance check: |Open - High| <= 0.08% of Open
    # #                         tolerance = open_price * PCT_TOLERANCE
    # #                         is_open_high_check = abs(open_price - high_price) <= tolerance
    # #                         logger.debug(f"ALGO ({self.account.user.username}): {symbol} tolerance check: |{open_price}-{high_price}|={abs(open_price - high_price):.2f} <= {tolerance:.2f} -> {is_open_high_check}")
    # #                     else:
    # #                         # Original strict open == high check
    # #                         is_open_high_check = open_price == high_price
    # #                         logger.debug(f"ALGO ({self.account.user.username}): {symbol} strict open==high check: {open_price} == {high_price} -> {is_open_high_check}")

    # #                 logger.debug(f"ALGO ({self.account.user.username}): {symbol} SELL conditions - Breakdown: {is_breakdown} (LTP={ltp} <= Low={low_price}), OpenHigh: {is_open_high_check}, Volume: {volume} >= {min_volume} -> {meets_volume_condition}, PctMove: {pct_move_from_open*100 if pct_move_from_open else None}% <= {SHORT_PCT_THRESHOLD*100}% -> {meets_pct_condition}")

    # #                 if is_breakdown and is_open_high_check and meets_volume_condition and meets_pct_condition:
    # #                     logger.info(
    # #                         f"ALGO ({self.account.user.username}): SELL for {symbol} triggered. "
    # #                         f"Open={open_price}, High={high_price}, Low={low_price}, LTP={ltp}, Volume={volume}, PctMove={pct_move_from_open*100:.2f}%"
    # #                     )
    # #                     limits = circuit_limits.get(symbol)
    # #                     if limits and ltp <= limits.get('lower', -float('inf')):
    # #                         logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit: {limits}")
    # #                         continue

    # #                     if redis_client.sadd(self.monitored_symbols_key, symbol):
    # #                         logger.info(f"ALGO ({self.account.user.username}): Added {symbol} to monitored symbols.")
    # #                         if self.check_and_increment_trade_count('SELL'):
    # #                             logger.info(f"ALGO ({self.account.user.username}): SELL limit check passed. Placing trade for {symbol}.")
    # #                             self.place_algo_trade(symbol, ltp, 'SELL')
    # #                         else:
    # #                             logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached for {symbol}.")
    # #                             redis_client.sadd(self.limit_reached_key, 'SELL')
    # #                             self._check_total_limit()
    # #                             redis_client.srem(self.monitored_symbols_key, symbol)
    # #                             logger.info(f"ALGO ({self.account.user.username}): Removed {symbol} from monitored due to limit.")
    # #                     else:
    # #                         logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")
    # #                 else:
    # #                     logger.debug(f"ALGO ({self.account.user.username}): {symbol} SELL not triggered - missing conditions.")

    # #         logger.info(f"ALGO ({self.account.user.username}): Breakout check complete.")

    # #     except Exception as e:
    # #         logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)
    # def _get_is_open_high_low_bypass(self, stock_data, trade_type):
    #     """
    #     Determines if the Open=High/Low (or Tolerance) check should be bypassed
    #     based on the Max Breakout setting and the stock's percentage change.
        
    #     Note: The 'change' field must be populated (e.g., from top_gainers/losers list).
    #     """
    #     is_max_breakout_enabled = getattr(self.account, 'max_breakout_enabled', False)
    #     is_intra_sector_enabled = getattr(self.account, 'intra_sector_filter_enabled', False)
        
    #     # Bypass only applies when both are active (Max Breakout PER SECTOR mode is implicitly running)
    #     if not (is_max_breakout_enabled and is_intra_sector_enabled):
    #         return False

    #     # Get the overall change percentage (e.g., 4.5 for 4.5%)
    #     pct_change = stock_data.get('change', 0.0)
    #     THRESHOLD = 4.0 

    #     if trade_type == 'BUY': # Long entry
    #         # Bypass condition: if change is positive AND less than 4%
    #         is_bypass = pct_change < THRESHOLD and pct_change > 0
    #         return is_bypass
        
    #     elif trade_type == 'SELL': # Short entry
    #         # Bypass condition: if change is negative AND greater than -4% (i.e., less severe loss)
    #         is_bypass = pct_change > -THRESHOLD and pct_change < 0
    #         return is_bypass
            
    #     return False

    # def _get_max_per_sector_candidates(self, is_long, live_ohlc_data):
    #     """
    #     Finds the single best performing stock (Max Gainer/Loser) from each of the Top N sectors.
    #     This function handles the specific logic when `intra_sector_filter_enabled` AND 
    #     `max_breakout_enabled` are both true.
    #     """
    #     candidates = []
        
    #     sector_key = 'top_sectors' if is_long else 'bottom_sectors'
    #     threshold = self.account.gainer_change_threshold if is_long else self.account.loser_change_threshold
    #     top_n_sectors = self.account.top_n_sectors
        
    #     sectors = self._get_redis_json(sector_key, [])
    #     allowed_sector_names = {s['symbol'] for s in sectors[:top_n_sectors]}
        
    #     # 1. Group and find the best performer PER SECTOR
    #     stocks_by_sector = {name: [] for name in allowed_sector_names}
        
    #     # Iterate over all available live data to map stocks to sectors
    #     for symbol, stock_data_live in live_ohlc_data.items():
    #         sector = self.stock_index_map.get(symbol)
    #         if sector in allowed_sector_names:
    #             # We need the 'change' data which is usually stored in the global mover lists (but may be duplicated here)
    #             # For safety, fetch the overall market change from the global list, if possible, 
    #             # but for simplicity, we rely on the live_ohlc_data if 'change' is pre-calculated/present.
    #             # Assuming 'change' (daily % change from previous close) is available in live_ohlc_data for comparison.
    #             change = stock_data_live.get('change', 0.0)
                
    #             # Apply the market change threshold (e.g., 0 < change < 5% for long)
    #             change_condition = (is_long and 0 < change < threshold) or (not is_long and threshold < change < 0)
                
    #             if change_condition:
    #                 stocks_by_sector[sector].append(
    #                     {'symbol': symbol, 'change': change, 'sector': sector, **stock_data_live}
    #                 )

    #     # 2. Select the single best stock from each populated sector
    #     for sector_name, stock_list in stocks_by_sector.items():
    #         if stock_list:
    #             # Sort by change: descending for long (max gainer), ascending for short (max loser)
    #             if is_long:
    #                 best_stock = max(stock_list, key=lambda x: x['change'])
    #             else:
    #                 best_stock = min(stock_list, key=lambda x: x['change'])
                
    #             candidates.append(best_stock)
        
    #     # 3. Apply Sharia Filter to the resulting list
    #     if self.account.use_sharia_compliant_stocks:
    #         candidates = [c for c in candidates if c['symbol'] in self.sharia_stocks]
        
    #     return candidates # Returns up to N stocks (one per sector)

    # def _get_standard_candidates(self, is_long):
    #     """
    #     Returns candidates based on Standard mode filters (Top N movers -> Sector Filter -> Sharia Filter).
    #     This is used when the Max Breakout PER SECTOR override is OFF.
    #     """
    #     sector_key = 'top_sectors' if is_long else 'bottom_sectors'
    #     movers_key = 'top_gainers' if is_long else 'top_losers'
    #     threshold = self.account.gainer_change_threshold if is_long else self.account.loser_change_threshold
    #     top_n_candidates = self.account.top_n_candidates
    #     top_n_sectors = self.account.top_n_sectors
        
    #     raw_movers = self._get_redis_json(movers_key, [])
        
    #     # 1. Apply Top N and Price Change Threshold
    #     if is_long:
    #         candidates = [g for g in raw_movers if g.get('change', 0) < threshold][:top_n_candidates]
    #     else:
    #         candidates = [l for l in raw_movers if l.get('change', 0) > threshold][:top_n_candidates]

    #     # 2. Apply optional Sector Filter to the top candidates list
    #     if self.account.use_sector_filter:
    #         sectors = self._get_redis_json(sector_key, [])
    #         allowed_sector_names = {s['symbol'] for s in sectors[:top_n_sectors]}
    #         candidates = [c for c in candidates if c.get('sector') in allowed_sector_names]
            
    #     # 3. Apply Sharia Filter
    #     if self.account.use_sharia_compliant_stocks:
    #         candidates = [c for c in candidates if c['symbol'] in self.sharia_stocks]
            
    #     # 4. If Max Breakout is ON in standard mode, pick only the absolute best (original logic)
    #     if getattr(self.account, 'max_breakout_enabled', False) and candidates:
    #          candidates = [candidates[0]]

    #     return candidates

    # def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
    #     """
    #     Checks for breakout conditions, using the per-sector logic if enabled.
    #     """
    #     try:
    #         if 'TOTAL' in limit_flags:
    #             return

    #         live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
    #         if not live_ohlc_data:
    #             return 

    #         now_time = datetime.now(IST).time()
    #         currently_monitored = self._get_redis_set(self.monitored_symbols_key)

    #         LONG_PCT_THRESHOLD = 0.002    # 0.2% price move from open
    #         SHORT_PCT_THRESHOLD = -0.002  # -0.2% price move from open
    #         PCT_TOLERANCE = 0.0008 # 0.08% Tolerance for open==high/low condition
    #         min_volume = self.account.algotrading_volume
            
    #         # Check Max Breakout Per Sector override
    #         is_max_per_sector_mode = (
    #             getattr(self.account, 'intra_sector_filter_enabled', False) and 
    #             getattr(self.account, 'max_breakout_enabled', False)
    #         )

    #         # --- Process Long Entries (BUY) ---
    #         if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
                
    #             if is_max_per_sector_mode:
    #                 # New Logic: Get ONE best stock per sector, filtered and sorted by the helper
    #                 buy_candidates = self._get_max_per_sector_candidates(is_long=True, live_ohlc_data=live_ohlc_data)
    #             else:
    #                 # Standard Logic: Get N candidates using the normal filter chain
    #                 buy_candidates = self._get_standard_candidates(is_long=True)

    #             for stock_data in buy_candidates:
    #                 symbol = stock_data.get('symbol')
    #                 if symbol in today_traded_symbols or symbol in currently_monitored:
    #                     continue
                    
    #                 # Use the richer live data, merging in case it wasn't the main source (e.g., if using standard movers)
    #                 stock_data_live = live_ohlc_data.get(symbol)
    #                 if not stock_data_live: continue

    #                 ltp = stock_data_live.get('ltp', 0)
    #                 open_price = stock_data_live.get('open', 0)
    #                 low_price = stock_data_live.get('low', float('inf'))
    #                 high_price = stock_data_live.get('high', float('inf')) 
    #                 volume = stock_data_live.get('volume', 0)

    #                 # 1. Open/Low Check (Conditional Bypass Logic)
    #                 is_open_low_check = False
                    
    #                 if open_price > 0:
    #                     if self._get_is_open_high_low_bypass(stock_data, 'BUY'):
    #                         is_open_low_check = True 
    #                     elif getattr(self.account, 'pct_change_long_tolerance_band_enabled', False):
    #                         # Tolerance check: |Open - Low| <= 0.08% of Open
    #                         tolerance = open_price * PCT_TOLERANCE
    #                         is_open_low_check = abs(open_price - low_price) <= tolerance
    #                     else:
    #                         # Original strict open == low check
    #                         is_open_low_check = open_price == low_price

    #                 # 2. Breakout
    #                 is_breakout = ltp >= high_price 
                    
    #                 # 3. Volume Check
    #                 meets_volume_condition = volume >= min_volume

    #                 # 4. Minimum Pct Move Check
    #                 pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
    #                 meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)

    #                 if is_breakout and is_open_low_check and meets_volume_condition and meets_pct_condition:
    #                     limits = circuit_limits.get(symbol)
    #                     if limits and ltp >= limits.get('upper', float('inf')):
    #                         logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
    #                         continue
                        
    #                     if redis_client.sadd(self.monitored_symbols_key, symbol):
    #                         if self.check_and_increment_trade_count('BUY'):
    #                             self.place_algo_trade(symbol, ltp, 'BUY')
    #                         else:
    #                             logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
    #                             redis_client.sadd(self.limit_reached_key, 'BUY')
    #                             self._check_total_limit()
    #                             redis_client.srem(self.monitored_symbols_key, symbol)
    #                     else:
    #                         logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

    #         # --- Process Short Entries (SELL) ---
    #         if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
                
    #             if is_max_per_sector_mode:
    #                 # New Logic: Get ONE best stock per sector, filtered and sorted by the helper
    #                 sell_candidates = self._get_max_per_sector_candidates(is_long=False, live_ohlc_data=live_ohlc_data)
    #             else:
    #                 # Standard Logic: Get N candidates using the normal filter chain
    #                 sell_candidates = self._get_standard_candidates(is_long=False)

    #             for stock_data in sell_candidates:
    #                 symbol = stock_data.get('symbol')
    #                 if symbol in today_traded_symbols or symbol in currently_monitored:
    #                     continue
                    
    #                 stock_data_live = live_ohlc_data.get(symbol)
    #                 if not stock_data_live: continue

    #                 ltp = stock_data_live.get('ltp', 0)
    #                 open_price = stock_data_live.get('open', 0)
    #                 high_price = stock_data_live.get('high', 0)
    #                 low_price = stock_data_live.get('low', -float('inf'))
    #                 volume = stock_data_live.get('volume', 0)

    #                 # 1. Open/High Check (Conditional Bypass Logic)
    #                 is_open_high_check = False
                    
    #                 if open_price > 0:
    #                     if self._get_is_open_high_low_bypass(stock_data, 'SELL'):
    #                         is_open_high_check = True
    #                     elif getattr(self.account, 'pct_change_short_tolerance_band_enabled', False):
    #                         # Tolerance check: |Open - High| <= 0.08% of Open
    #                         tolerance = open_price * PCT_TOLERANCE
    #                         is_open_high_check = abs(open_price - high_price) <= tolerance
    #                     else:
    #                         # Original strict open == high check
    #                         is_open_high_check = open_price == high_price

    #                 # 2. Breakdown
    #                 is_breakdown = ltp <= low_price

    #                 # 3. Volume Check
    #                 meets_volume_condition = volume >= min_volume

    #                 # 4. Minimum Pct Move Check
    #                 pct_move_from_open = (ltp - open_price) / open_price if open_price > 0 else None
    #                 meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)

    #                 if is_breakdown and is_open_high_check and meets_volume_condition and meets_pct_condition:
    #                     limits = circuit_limits.get(symbol)
    #                     if limits and ltp <= limits.get('lower', -float('inf')):
    #                         logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
    #                         continue

    #                     if redis_client.sadd(self.monitored_symbols_key, symbol):
    #                         if self.check_and_increment_trade_count('SELL'):
    #                             self.place_algo_trade(symbol, ltp, 'SELL')
    #                         else:
    #                             logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached.")
    #                             redis_client.sadd(self.limit_reached_key, 'SELL')
    #                             self._check_total_limit()
    #                             redis_client.srem(self.monitored_symbols_key, symbol)
    #                     else:
    #                         logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

    #     except Exception as e:
    #         logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)
    def populate_watchlist(self):
            """Continuously populates watchlists based on top gainers/losers."""
            while self.is_running:
                try:
                    # This loop runs independently of trading hours to keep data fresh
                    limit_flags = self._get_redis_set(self.limit_reached_key)
                    
                    # Long Watchlist Logic
                    if 'BUY' not in limit_flags and 'TOTAL' not in limit_flags:
                        top_gainers = self._get_redis_json('top_gainers', [])
                        gainer_candidates = [g for g in top_gainers if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]
                        if self.account.use_sector_filter:
                            top_sectors = self._get_redis_json('top_sectors', [])
                            top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                            
                            gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]

                        pipe = redis_client.pipeline()
                        pipe.delete(self.gainer_watchlist_key)
                        if gainer_candidates:
                            pipe.hset(self.gainer_watchlist_key, mapping={g['symbol']: json.dumps(g) for g in gainer_candidates})
                            pipe.expire(self.gainer_watchlist_key, 28800)
                        pipe.execute()

                    # Short Watchlist Logic
                    if 'SELL' not in limit_flags and 'TOTAL' not in limit_flags:
                        top_losers = self._get_redis_json('top_losers', [])
                        loser_candidates = [l for l in top_losers if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]
                        if self.account.use_sector_filter:
                            bottom_sectors = self._get_redis_json('bottom_sectors', [])
                            top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                            loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]
                        
                        pipe = redis_client.pipeline()
                        pipe.delete(self.loser_watchlist_key)
                        if loser_candidates:
                            pipe.hset(self.loser_watchlist_key, mapping={l['symbol']: json.dumps(l) for l in loser_candidates})
                            pipe.expire(self.loser_watchlist_key, 28800)
                        pipe.execute()

                    time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Error populating watchlist: {e}", exc_info=True)
                    time.sleep(5)
    def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
        """
        Checks for breakout conditions using a single fresh data fetch for the list,
        but then *strictly* verifies each candidate with the latest per-symbol data
        from Redis before placing a trade.

        Added checks:
        - LONG: (open - low) / open must be <= 0.0008 (0.08%)
        - SHORT: (high - open) / open must be <= 0.0008 (0.08%)
        """
        try:
            if 'TOTAL' in limit_flags:
                return

            # initial bulk fetch (keeps behavior same as before)
            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            if not live_ohlc_data:
                return  # Exit early if no live data is available

            now_time = datetime.now(IST).time()
            currently_monitored = self._get_redis_set(self.monitored_symbols_key)

            # Percentage thresholds
            LONG_PCT_THRESHOLD = 0.002    # 0.2%
            SHORT_PCT_THRESHOLD = -0.002  # -0.2%
            # Strict open-vs-low/high tolerance (0.08%)
            OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008

            # --- Enforce Long Entry Start Time ---
            if now_time >= self.account.long_entry_start_time:
                if 'BUY' not in limit_flags:
                    gainer_symbols_raw = redis_client.hkeys(self.gainer_watchlist_key)
                    gainer_symbols = {s.decode('utf-8') if isinstance(s, bytes) else s for s in gainer_symbols_raw}
                    for symbol in gainer_symbols:
                        if symbol in today_traded_symbols or symbol in currently_monitored:
                            continue

                        if self.account.use_sharia_compliant_stocks and symbol not in self.sharia_stocks:
                            continue

                        # Use bulk data only as a quick check; we will re-fetch latest per-symbol below
                        stock_data = live_ohlc_data.get(symbol)
                        if not stock_data:
                            continue

                        # Use latest_stock values from Redis for strict checks
                        ltp = stock_data.get('ltp', 0)
                        open_price = stock_data.get('open', 0)
                        high = stock_data.get('high', float('-inf'))
                        low = stock_data.get('low', float('inf'))
                        volume = stock_data.get('volume', 0)

                        is_breakout = ltp >= high
                        # keep your strict equality check for open == low
                        is_open_low = open_price > 0 and open_price == low

                        # pct move from open (guard divide-by-zero)
                        pct_move_from_open = None
                        if open_price > 0:
                            pct_move_from_open = (ltp - open_price) / open_price
                        meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open >= LONG_PCT_THRESHOLD)

                        # NEW: Strict open-low tolerance check (open - low)/open <= 0.0008
                        open_low_diff_ok = False
                        if open_price > 0:
                            try:
                                open_low_diff = (open_price - low) / open_price
                                open_low_diff_ok = open_low_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                            except Exception:
                                open_low_diff_ok = False

                        # Final LONG decision
                        if is_breakout and (is_open_low or open_low_diff_ok) and volume > 2500 and meets_pct_condition:
                            logger.info(
                                f"ALGO ({self.account.user.username}): BUY for {symbol} triggered. "
                                f"open={open_price}, high={high}, low={low}, ltp={ltp}, open_low_diff_pct={(open_price-low)/open_price if open_price>0 else None}"
                            )
                            limits = circuit_limits.get(symbol)
                            if limits and ltp >= limits.get('upper', float('inf')):
                                logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
                                continue

                            if redis_client.sadd(self.monitored_symbols_key, symbol):
                                if self.check_and_increment_trade_count('BUY'):
                                    self.place_algo_trade(symbol, ltp, 'BUY')
                                    redis_client.hdel(self.gainer_watchlist_key, symbol)
                                else:
                                    logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached.")
                                    redis_client.sadd(self.limit_reached_key, 'BUY')
                                    self._check_total_limit()
                                    redis_client.srem(self.monitored_symbols_key, symbol)
                            else:
                                logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

            # --- Enforce Short Entry Start Time ---
            if now_time >= self.account.short_entry_start_time:
                if 'SELL' not in limit_flags:
                    loser_symbols_raw = redis_client.hkeys(self.loser_watchlist_key)
                    loser_symbols = {s.decode('utf-8') if isinstance(s, bytes) else s for s in loser_symbols_raw}
                    for symbol in loser_symbols:
                        if symbol in today_traded_symbols or symbol in currently_monitored:
                            continue

                        if self.account.use_sharia_compliant_stocks and symbol not in self.sharia_stocks:
                            continue

                        stock_data = live_ohlc_data.get(symbol)
                        if not stock_data:
                            continue


                        # Use latest_stock values from Redis for strict checks
                        ltp = stock_data.get('ltp', 0)
                        open_price = stock_data.get('open', 0)
                        high = stock_data.get('high', float('-inf'))
                        low = stock_data.get('low', float('inf'))
                        volume = stock_data.get('volume', 0)

                        is_breakdown = ltp <= low
                        is_open_high = open_price > 0 and open_price == high

                        pct_move_from_open = None
                        if open_price > 0:
                            pct_move_from_open = (ltp - open_price) / open_price
                        meets_pct_condition = (pct_move_from_open is not None and pct_move_from_open <= SHORT_PCT_THRESHOLD)

                        # NEW: Strict open-high tolerance check (high - open)/open <= 0.0008
                        open_high_diff_ok = False
                        if open_price > 0:
                            try:
                                open_high_diff = (high - open_price) / open_price
                                open_high_diff_ok = open_high_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                            except Exception:
                                open_high_diff_ok = False

                        # Final SHORT decision
                        if is_breakdown and (is_open_high or open_high_diff_ok) and volume > 2500 and meets_pct_condition:
                            limits = circuit_limits.get(symbol)
                            if limits and ltp <= limits.get('lower', -float('inf')):
                                logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
                                continue

                            if redis_client.sadd(self.monitored_symbols_key, symbol):
                                if self.check_and_increment_trade_count('SELL'):
                                    self.place_algo_trade(symbol, ltp, 'SELL')
                                    redis_client.hdel(self.loser_watchlist_key, symbol)
                                else:
                                    logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached.")
                                    redis_client.sadd(self.limit_reached_key, 'SELL')
                                    self._check_total_limit()
                                    redis_client.srem(self.monitored_symbols_key, symbol)
                            else:
                                logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)

    def _check_total_limit(self):
        """Helper to check if the total trade limit has been breached."""
        today_str = datetime.now(IST).date().isoformat()
        buy_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:BUY") or 0)
        sell_count = int(redis_client.get(f"trade_count:{self.account.id}:{today_str}:SELL") or 0)
        total = buy_count + sell_count
        max_total = self.account.max_total_trades_per_day
        logger.debug(f"ALGO ({self.account.user.username}): Total limit check - BUY: {buy_count}, SELL: {sell_count}, Total: {total}/{max_total}")
        if total >= max_total:
            redis_client.sadd(self.limit_reached_key, 'TOTAL')
            logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit reached ({total}/{max_total}).")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with retry logic."""
        logger.debug(f"ALGO ({self.account.user.username}): Placing order with kwargs: {kwargs}")
        return self.kite.place_order(**kwargs)

    def place_algo_trade(self, symbol, ltp, transaction_type):
        """Places an algo trade order and handles all potential failure modes."""
        logger.info(f"ALGO ({self.account.user.username}): Starting place_algo_trade for {symbol}, {transaction_type}, LTP={ltp}")
        trade = None
        try:
            quantity = math.floor(self.account.algotrading_capital / ltp)
            logger.info(f"ALGO ({self.account.user.username}): Calculated quantity for {symbol}: {quantity} (Capital: {self.account.algotrading_capital} / LTP: {ltp})")
            if quantity == 0:
                self._handle_failed_placement(None, transaction_type, reason="Insufficient capital")
                return
            
            index_symbol, index_at_entry = None, None
            if self.account.use_index_exit:
                index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                if index_symbol:
                    try:
                        full_index_symbol = f"NSE:{index_symbol}"
                        # Using LTP to fetch the index price at the moment of entry
                        # NOTE: This is one of the remaining acceptable API calls (kite.ltp for entry index price)
                        quote = self.kite.ltp(full_index_symbol) 
                        index_at_entry = quote[full_index_symbol]['last_price']
                        logger.info(f"ALGO ({self.account.user.username}): Fetched index {index_symbol} at entry: {index_at_entry}")
                    except Exception as e:
                        logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Error: {e}")
                        index_symbol, index_at_entry = None, None
                else:
                    logger.debug(f"ALGO ({self.account.user.username}): No index mapping for {symbol}.")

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
                logger.info(f"ALGO ({self.account.user.username}): Created DB trade record ID={trade.id} for {symbol}, status=PENDING_ENTRY")
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today += 1
                else:
                    account_to_update.sell_trades_today += 1
                account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
                self.account = account_to_update
                logger.debug(f"ALGO ({self.account.user.username}): Updated account trade counts: BUY={self.account.buy_trades_today}, SELL={self.account.sell_trades_today}")
                
            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            
            trade.entry_order_id = order_id
            trade.save(update_fields=['entry_order_id'])
            
            redis_client.sadd(self.traded_symbols_key, symbol)
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}. Trade ID: {trade.id}")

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
        logger.warning(f"ALGO ({self.account.user.username}): Handling failed {transaction_type} placement. Reason: {reason}. Trade ID: {trade.id if trade else 'None'}")
        
        try:
            with transaction.atomic():
                if trade and trade.id:
                    # Use get() in case the trade was created but not yet in memory cache
                    trade_to_fail = AlgoTrade.objects.get(id=trade.id)
                    trade_to_fail.status = 'FAILED'
                    trade_to_fail.save()
                    logger.info(f"ALGO ({self.account.user.username}): Marked trade {trade.id} as FAILED in DB.")
                
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today = max(0, account_to_update.buy_trades_today - 1)
                else:
                    account_to_update.sell_trades_today = max(0, account_to_update.sell_trades_today - 1)
                account_to_update.save()
                self.account = account_to_update
                logger.info(f"ALGO ({self.account.user.username}): Rolled back account count for {transaction_type}. New: BUY={self.account.buy_trades_today}, SELL={self.account.sell_trades_today}")
            
            today_str = datetime.now(IST).date().isoformat()
            # Redis DECRBY is safe even if key doesn't exist or is 0
            redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}") 
            logger.debug(f"ALGO ({self.account.user.username}): Decremented Redis count for {transaction_type}.")
            # Remove the symbol from the monitored set on failure so it can be re-evaluated.
            if trade and trade.symbol:
                redis_client.srem(self.monitored_symbols_key, trade.symbol)
                logger.info(f"ALGO ({self.account.user.username}): Removed {trade.symbol} from monitored symbols.")

        except Exception as e:
            logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

    @transaction.atomic
    def reconcile_trades(self):
        """
        Periodically reconciles PENDING trades using kite.order_history with a strict
        rate limit of 10 API calls per second.
        """
        logger.info(f"ALGO ({self.account.user.username}): Starting reconcile_trades. Sleep per call: {RECONCILE_SLEEP_PER_CALL}s")
        pending_trades = AlgoTrade.objects.select_for_update().filter(
            account=self.account, 
            status__in=['PENDING_ENTRY', 'PENDING_EXIT']
        )
        
        if not pending_trades.exists():
            logger.debug(f"ALGO ({self.account.user.username}): No pending trades to reconcile.")
            return
            
        num_pending = pending_trades.count()
        logger.info(f"ALGO ({self.account.user.username}): Starting reconciliation sweep for {num_pending} pending trades. IDs: {[t.id for t in pending_trades]}")

        for trade in pending_trades:
            order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id
            
            if not order_id:
                logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} status={trade.status} but no order_id found. Setting to FAILED.")
                trade.status = 'FAILED'
                trade.save()
                continue
            
            try:
                # CRITICAL: API Throttling enforced here (0.1s sleep per call).
                time.sleep(RECONCILE_SLEEP_PER_CALL) 
                logger.debug(f"ALGO ({self.account.user.username}): API call delay applied for trade {trade.id}")
                
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}
                logger.debug(f"ALGO ({self.account.user.username}): Fetched order history for {order_id}. Last status: {last_order.get('status')}, Filled qty: {last_order.get('filled_quantity')}")
                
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
                            logger.info(f"ALGO ({self.account.user.username}): ENTRY reconciled to OPEN for {trade.symbol}. New entry price: {trade.entry_price}, Qty: {trade.quantity}")
                        else:
                            self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but filled quantity is zero.")
                    elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                        self._handle_failed_placement(trade, trade.transaction_type, reason=f"Order {last_order.get('status')} on entry.")
                        
                elif trade.status == 'PENDING_EXIT':
                    if last_order.get('status') == 'COMPLETE':
                        # Check filled quantity, treat 0 fill as failed exit (revert to OPEN)
                        filled_quantity = last_order.get('filled_quantity', 0)
                        if filled_quantity > 0:
                            trade.status = 'CLOSED'
                            trade.exit_price = last_order['average_price']
                            trade.exit_time = timezone.now()
                            # Calculate PnL based on the actual average exit price
                            pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                            trade.pnl = pnl
                            trade.save()
                            
                            redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                            
                            self.open_trades.pop(trade.id, None)
                            pipe = redis_client.pipeline()
                            pipe.srem(self.exiting_trades_key, trade.id)
                            pipe.delete(f"exit_lock_{trade.id}")
                            pipe.execute()
                            logger.info(f"ALGO ({self.account.user.username}): EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}, Exit price: {trade.exit_price}")
                        else:
                            # Revert to OPEN since the exit failed/filled zero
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

        logger.info(f"ALGO ({self.account.user.username}): Reconciliation sweep complete for {num_pending} trades.")

    def monitor_trades(self):
        """Monitors all open trades for exit conditions using efficient Redis data only. 
            (API calls for LTP are removed here to use only live_ohlc_data)."""
        logger.info(f"ALGO ({self.account.user.username}): Starting monitor_trades for {len(self.open_trades)} open trades.")
        try:
            open_trades_list = list(self.open_trades.values())
            if not open_trades_list:
                logger.debug(f"ALGO ({self.account.user.username}): No open trades to monitor.")
                return

            # --- MODIFIED: Fetch live LTP/OHLC data from Redis ---
            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            if not live_ohlc_data:
                logger.warning(f"ALGO ({self.account.user.username}): Could not fetch live_ohlc_data from Redis for monitoring.")
                return

            unrealized_pnl = 0
            exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

            for trade in open_trades_list:
                # 1. Get LTP for the stock
                stock_data = live_ohlc_data.get(trade.symbol)
                ltp = stock_data.get('ltp') if stock_data else trade.entry_price
                logger.debug(f"ALGO ({self.account.user.username}): Monitoring {trade.symbol} (ID={trade.id}, Type={trade.transaction_type}). LTP={ltp}, Entry={trade.entry_price}")

                pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                unrealized_pnl += pnl
                logger.debug(f"ALGO ({self.account.user.username}): {trade.symbol} unrealized PnL: {pnl:.2f}. Cumulative unrealized: {unrealized_pnl:.2f}")

                if str(trade.id) in exiting_trade_ids:
                    logger.debug(f"ALGO ({self.account.user.username}): {trade.symbol} is already exiting. Skipping checks.")
                    continue

                if stock_data: # If we have data for the stock, check stock-based exit
                    self.monitor_stock_exit(trade, ltp)

                # 2. Get LTP for the index
                if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
                    index_data = live_ohlc_data.get(trade.index_symbol)
                    if index_data and index_data.get('ltp'):
                        logger.debug(f"ALGO ({self.account.user.username}): Checking index exit for {trade.symbol}. Index: {trade.index_symbol}, LTP={index_data['ltp']}, Entry={trade.index_at_entry}")
                        self.monitor_index_exit(trade, index_data['ltp'])
                    else:
                        logger.debug(f"ALGO ({self.account.user.username}): No index data for {trade.index_symbol}. Skipping index exit check.")

            self._check_pnl_exit_conditions(unrealized_pnl)
            logger.info(f"ALGO ({self.account.user.username}): monitor_trades complete. Total unrealized PnL: {unrealized_pnl:.2f}")

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)
    
    def _check_pnl_exit_conditions(self, unrealized_pnl):
        """Checks if the total daily P&L has hit the profit or loss target."""
        if not self.account.pnl_exit_enabled:
            logger.debug(f"ALGO ({self.account.user.username}): P&L exit disabled. Skipping check.")
            return

        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        logger.debug(f"ALGO ({self.account.user.username}): P&L check - Realized: {realized_pnl:.2f}, Unrealized: {unrealized_pnl:.2f}")
        
        closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
        # The number of open trades is len(self.open_trades)
        total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
        net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage
        logger.debug(f"ALGO ({self.account.user.username}): P&L calc - Closed: {closed_trades_count}, Open: {len(self.open_trades)}, Brokerage: {total_brokerage:.2f}, Net: {net_pnl:.2f}")

        profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
        stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)
        logger.debug(f"ALGO ({self.account.user.username}): P&L targets - Profit: {profit_target:.2f} ({self.account.pnl_profit_target_percentage}%), SL: {stop_loss:.2f} ({self.account.pnl_stoploss_percentage}%)")

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})"
            logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            
            # This flag prevents any new trades for the rest of the day
            redis_client.sadd(self.limit_reached_key, 'TOTAL')
            
            for trade in list(self.open_trades.values()):
                logger.info(f"ALGO ({self.account.user.username}): Exiting {trade.symbol} due to P&L limit.")
                self.exit_trade(trade, "Daily P&L Limit")
        else:
            logger.debug(f"ALGO ({self.account.user.username}): P&L limits not hit. Net: {net_pnl:.2f} (Target: {profit_target:.2f}, SL: {stop_loss:.2f})")

    def monitor_stock_exit(self, trade, stock_ltp):
        """Checks exit conditions for a single stock trade."""
        try:
            logger.debug(f"ALGO ({self.account.user.username}): Stock exit check for {trade.symbol}. LTP={stock_ltp}")
            # Save the new watermarks before checking exit conditions
            if trade.transaction_type == 'BUY':
                old_hwm = trade.high_water_mark
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
                if trade.high_water_mark != old_hwm:
                    logger.debug(f"ALGO ({self.account.user.username}): Updated HWM for {trade.symbol}: {old_hwm} -> {trade.high_water_mark}")
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                
                logger.debug(f"ALGO ({self.account.user.username}): {trade.symbol} BUY exits - Target: {target:.2f}, SL: {stop_loss:.2f}, Trail SL: {trailing_sl:.2f}, LTP: {stock_ltp}")
                if stock_ltp >= target: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Stock Target Hit: {stock_ltp} >= {target}")
                    self.exit_trade(trade, "Stock Target Hit")
                elif stock_ltp <= stop_loss: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Stock Stop Loss Hit: {stock_ltp} <= {stop_loss}")
                    self.exit_trade(trade, "Stock Stop Loss Hit")
                elif stock_ltp <= trailing_sl: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Stock Trailing SL Hit: {stock_ltp} <= {trailing_sl}")
                    self.exit_trade(trade, "Stock Trailing SL Hit")
            else: # SELL
                old_lwm = trade.low_water_mark
                trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
                if trade.low_water_mark != old_lwm:
                    logger.debug(f"ALGO ({self.account.user.username}): Updated LWM for {trade.symbol}: {old_lwm} -> {trade.low_water_mark}")
                target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)

                logger.debug(f"ALGO ({self.account.user.username}): {trade.symbol} SELL exits - Target: {target:.2f}, SL: {stop_loss:.2f}, Trail SL: {trailing_sl:.2f}, LTP: {stock_ltp}")
                if stock_ltp <= target: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Stock Target Hit: {stock_ltp} <= {target}")
                    self.exit_trade(trade, "Stock Target Hit")
                elif stock_ltp >= stop_loss: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Stock Stop Loss Hit: {stock_ltp} >= {stop_loss}")
                    self.exit_trade(trade, "Stock Stop Loss Hit")
                elif stock_ltp >= trailing_sl: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Stock Trailing SL Hit: {stock_ltp} >= {trailing_sl}")
                    self.exit_trade(trade, "Stock Trailing SL Hit")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

    def monitor_index_exit(self, trade, index_ltp):
        """Checks index-based exit conditions."""
        try:
            logger.debug(f"ALGO ({self.account.user.username}): Index exit check for {trade.symbol}. Index LTP={index_ltp}")
            # Save the new index watermarks before checking exit conditions
            if trade.transaction_type == 'BUY':
                old_hwm = trade.index_high_water_mark
                trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
                if trade.index_high_water_mark != old_hwm:
                    logger.debug(f"ALGO ({self.account.user.username}): Updated index HWM for {trade.symbol}: {old_hwm} -> {trade.index_high_water_mark}")
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)

                logger.debug(f"ALGO ({self.account.user.username}): {trade.symbol} BUY index exits - Target: {target:.2f}, SL: {stop_loss:.2f}, Trail SL: {trailing_sl:.2f}, LTP: {index_ltp}")
                if index_ltp >= target: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Index Target Hit: {index_ltp} >= {target}")
                    self.exit_trade(trade, "Index Target Hit")
                elif index_ltp <= stop_loss: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Index Stop Loss Hit: {index_ltp} <= {stop_loss}")
                    self.exit_trade(trade, "Index Stop Loss Hit")
                elif index_ltp <= trailing_sl: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Index Trailing SL Hit: {index_ltp} <= {trailing_sl}")
                    self.exit_trade(trade, "Index Trailing SL Hit")
            else: # SELL
                old_lwm = trade.index_low_water_mark
                trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
                if trade.index_low_water_mark != old_lwm:
                    logger.debug(f"ALGO ({self.account.user.username}): Updated index LWM for {trade.symbol}: {old_lwm} -> {trade.index_low_water_mark}")
                target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                
                logger.debug(f"ALGO ({self.account.user.username}): {trade.symbol} SELL index exits - Target: {target:.2f}, SL: {stop_loss:.2f}, Trail SL: {trailing_sl:.2f}, LTP: {index_ltp}")
                if index_ltp <= target: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Index Target Hit: {index_ltp} <= {target}")
                    self.exit_trade(trade, "Index Target Hit")
                elif index_ltp >= stop_loss: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Index Stop Loss Hit: {index_ltp} >= {stop_loss}")
                    self.exit_trade(trade, "Index Stop Loss Hit")
                elif index_ltp >= trailing_sl: 
                    logger.info(f"ALGO ({self.account.user.username}): {trade.symbol} Index Trailing SL Hit: {index_ltp} >= {trailing_sl}")
                    self.exit_trade(trade, "Index Trailing SL Hit")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)

    def exit_trade(self, trade, reason=""):
        """Places an exit order for a trade."""
        lock_key = f"exit_lock_{trade.id}"
        logger.info(f"ALGO ({self.account.user.username}): Attempting to exit {trade.symbol} (ID={trade.id}) for reason: {reason}. Acquiring lock {lock_key}.")
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                logger.info(f"ALGO ({self.account.user.username}): Lock acquired for {trade.symbol}. Added to exiting trades.")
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
                    logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}. Status: PENDING_EXIT")
            except AlgoTrade.DoesNotExist:
                logger.error(f"ALGO ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
                self.open_trades.pop(trade.id, None)
                redis_client.delete(lock_key)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
                redis_client.srem(self.exiting_trades_key, trade.id)
                redis_client.delete(lock_key)
        else:
            logger.warning(f"ALGO ({self.account.user.username}): Exit lock already held for {trade.symbol}. Skipping.")

    def _batch_update_watermarks(self):
        """Efficiently saves all watermark updates to the database in a single batch."""
        # Update is now triggered by run() on a timer, so we only need to check if there are open trades.
        if self.open_trades and time.time() - self.last_watermark_update_time > 3:
            trades_to_update = [t for t in self.open_trades.values() if t.status == 'OPEN']
            if not trades_to_update:
                return
            
            logger.debug(f"ALGO ({self.account.user.username}): Batch updating watermarks for {len(trades_to_update)} trades.")
            try:
                AlgoTrade.objects.bulk_update(
                    trades_to_update, 
                    ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
                )
                self.last_watermark_update_time = time.time()
                logger.info(f"ALGO ({self.account.user.username}): Batch updated watermarks for {len(trades_to_update)} trades.")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}")

    def run(self):
        """The main run loop for the client thread."""
        if not self.is_running: 
            logger.warning(f"ALGO ({self.account.user.username}): run() called but is_running=False. Exiting.")
            return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        
        # Removed: watchlist_thread = threading.Thread(target=self.populate_watchlist, daemon=True)
        # Removed: watchlist_thread.start()

        while self.is_running:
            try:
                now_ts = time.time()
                logger.debug(f"ALGO ({self.account.user.username}): Run loop iteration at {now_ts}. is_running={self.is_running}")
                self.daily_reset()

                if now_ts - self.last_settings_refresh_time > 60:
                    self.account.refresh_from_db()
                    self.last_settings_refresh_time = now_ts
                    logger.debug(f"ALGO ({self.account.user.username}): Refreshed account settings from DB.")
                
                if is_trading_window_open(self.account):
                    logger.debug(f"ALGO ({self.account.user.username}): Trading window open.")
                    
                    # --- Throttled API Reconciliation Check ---
                    if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                        logger.info(f"ALGO ({self.account.user.username}): Reconciliation interval hit. Triggering reconcile_trades.")
                        self.reconcile_trades()
                        self.last_reconcile_time = now_ts

                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
                    limit_flags = self._get_redis_set(self.limit_reached_key)
                    logger.debug(f"ALGO ({self.account.user.username}): Fetched state - Traded: {len(today_traded_symbols)}, Limits: {limit_flags}, Circuits: {len(circuit_limits)}")

                    self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)
                    self.monitor_trades()

                    if now_ts - self.last_watermark_update_time > 3:
                        self._batch_update_watermarks()
                        self.last_watermark_update_time = now_ts
                        
                else:
                    logger.debug(f"ALGO ({self.account.user.username}): Outside trading window.")
                        
                # Small sleep to keep the monitoring loop responsive without burning CPU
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
        # --- NEW: Self-healing check for NFO instrument cache ---
        if not redis_client.exists('nfo_instrument_cache'):
            self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
            try:
                # Assuming this utility is available in the option engine file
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
                    # --- Cash Algo Clients ---
                    with master_lock:
                        potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
                        active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        
                        active_account_ids = {acc.id for acc in active_accounts}

                        # Stop threads for deactivated accounts
                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_client_threads[account_id]

                        # --- PHASE 1: INITIALIZE ALL NEW CLIENTS SAFELY ---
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
                        
                        # --- PHASE 2: LAUNCH ALL INITIALIZED CLIENTS INSTANTLY ---
                        for client_instance in clients_to_launch:
                            self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}

                    # --- Options Algo Clients ---
                    with master_option_lock:
                        potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
                        active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                        
                        active_option_ids = {acc.id for acc in active_option_accounts}
                        
                        # Stop threads for deactivated accounts
                        for account_id, client_data in list(running_option_client_threads.items()):
                            if account_id not in active_option_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_option_client_threads[account_id]

                        # --- PHASE 1: INITIALIZE ALL NEW OPTION CLIENTS SAFELY ---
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

                        # --- PHASE 2: LAUNCH ALL INITIALIZED OPTION CLIENTS INSTANTLY ---
                        for client_instance in option_clients_to_launch:
                            self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
                            future = executor.submit(client_instance.run)
                            running_option_client_threads[client_instance.account.id] = {'future': future, 'instance': client_instance}
                        
                    # REMOVED: Retest Breakout Clients management block

                    self.stdout.write(f"Currently managing {len(running_client_threads)} cash, {len(running_option_client_threads)} option clients.")

                except Exception as e:
                    logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
                shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

            self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
            for client_data in running_client_threads.values():
                client_data['instance'].is_running = False
            for client_data in running_option_client_threads.values():
                client_data['instance'].is_running = False
            # REMOVED: Retest client shutdown loop
                
            self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))