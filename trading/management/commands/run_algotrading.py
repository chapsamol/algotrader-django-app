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
# from trading.retest_trading_engine import RetestBreakoutClient

# --- Logger Setup ---
logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')

# --- Redis Client ---
redis_client = get_redis_connection()

# --- Global State Management ---
running_client_threads = {}
master_cash_lock = threading.Lock()
running_option_client_threads = {}
master_option_lock = threading.Lock()
# running_retest_client_threads = {}
# master_retest_lock = threading.Lock()
shutdown_event = threading.Event()
# Time to perform a low-frequency, API-based reconciliation for stuck trades
API_RECONCILIATION_INTERVAL_MINUTES = 5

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
    Refactored to be purely event-driven and avoid continuous API polling.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        # NOTE: SHARIA_COMPLIANT_STOCKS should be defined in Django settings
        self.sharia_stocks = set(getattr(settings, 'SHARIA_COMPLIANT_STOCKS', []))
        # --- Redis Keys ---
        today_in_india = datetime.now(IST).date()
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today_in_india}"
        self.limit_reached_key = f"trade_limit_reached:{self.account.id}"
        self.token_expired_key = f"token_expired:{self.account.id}"
        self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today_in_india.isoformat()}"
        self.last_daily_check = None
        self.open_trades = {}
        self.last_watermark_update_time = time.time()
        self.last_settings_refresh_time = time.time()
        self.last_api_reconciliation_time = time.time()

        # Redis Pub/Sub for real-time order updates
        self.redis_pubsub = redis_client.pubsub()
        self.order_update_channel = f"order_updates:{self.account.id}"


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
        """Loads any trades marked as 'OPEN' or 'PENDING_EXIT' from the DB into memory on startup."""
        try:
            # Load OPEN and PENDING_EXIT trades for monitoring and reconciliation
            open_trades_in_db = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'])
            for trade in open_trades_in_db:
                self.open_trades[trade.id] = trade
            if open_trades_in_db.exists():
                logger.info(f"ALGO ({self.account.user.username}): Loaded {len(self.open_trades)} open/pending trades from DB.")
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
            ).only('pnl') # Fetch only pnl for efficiency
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
                # Delete yesterday's traded symbols and limits
                yesterday = today_in_india - timedelta(days=1)
                keys_to_delete = [
                    self.gainer_watchlist_key, self.loser_watchlist_key,
                    self.exiting_trades_key, self.monitored_symbols_key,
                    self.token_expired_key,
                    f"traded_symbols:{self.account.id}:{yesterday}",
                    f"trade_limit_reached:{self.account.id}:{yesterday}"
                ]
                # Ensure the current day's limits are reset if it's the first run
                keys_to_delete.append(self.limit_reached_key) 
                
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
        """Continuously populates watchlists based on top gainers/losers, filtered by user settings."""
        while self.is_running:
            try:
                limit_flags = self._get_redis_set(self.limit_reached_key)
                
                pipe = redis_client.pipeline()

                # --- BUY Watchlist (Top Gainers) ---
                if 'BUY' not in limit_flags and 'TOTAL' not in limit_flags:
                    top_gainers = self._get_redis_json('top_gainers', [])
                    gainer_candidates = [g for g in top_gainers if g.get('change', 0) < self.account.gainer_change_threshold][:self.account.top_n_candidates]
                    
                    if self.account.use_sector_filter:
                        top_sectors = self._get_redis_json('top_sectors', [])
                        top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                        gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]

                    pipe.delete(self.gainer_watchlist_key)
                    if gainer_candidates:
                        pipe.hset(self.gainer_watchlist_key, mapping={g['symbol']: json.dumps(g) for g in gainer_candidates})
                        pipe.expire(self.gainer_watchlist_key, 28800)

                # --- SELL Watchlist (Top Losers) ---
                if 'SELL' not in limit_flags and 'TOTAL' not in limit_flags:
                    top_losers = self._get_redis_json('top_losers', [])
                    loser_candidates = [l for l in top_losers if l.get('change', 0) > self.account.loser_change_threshold][:self.account.top_n_candidates]
                    
                    if self.account.use_sector_filter:
                        bottom_sectors = self._get_redis_json('bottom_sectors', [])
                        top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                        loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]
                    
                    pipe.delete(self.loser_watchlist_key)
                    if loser_candidates:
                        pipe.hset(self.loser_watchlist_key, mapping={l['symbol']: json.dumps(l) for l in loser_candidates})
                        pipe.expire(self.loser_watchlist_key, 28800)
                    
                pipe.execute()

                time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.1))
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating watchlist: {e}", exc_info=True)
                time.sleep(5)

    def _process_trade_signal(self, symbol, stock_data, circuit_limits, trade_type):
        """
        Internal helper to process a single trade signal and place an order.
        Refactored to be reusable for both BUY and SELL.
        """
        # Common conditions and data extraction
        ltp = stock_data.get('ltp', 0)
        open_price = stock_data.get('open', 0)
        high = stock_data.get('high', float('-inf'))
        low = stock_data.get('low', float('inf'))
        volume = stock_data.get('volume', 0)
        
        # Minimum liquidity filter
        if open_price <= 0 or volume <= 2500:
            return

        is_valid_signal = False
        
        # Specific conditions for BUY
        if trade_type == 'BUY':
            # Check for breakout (LTP at or above High)
            is_breakout = ltp >= high
            # Check for low volatility at market open (Open vs Low tolerance)
            open_low_diff_ok = ((open_price - low) / open_price) <= 0.0008
            # Check minimum percentage move from open
            meets_pct_condition = (ltp - open_price) / open_price >= 0.002
            is_valid_signal = is_breakout and (open_price == low or open_low_diff_ok) and meets_pct_condition
            
            limits = circuit_limits.get(symbol)
            if limits and ltp >= limits.get('upper', float('inf')):
                logger.warning(f"ALGO ({self.account.user.username}): BUY for {symbol} blocked. Stock at upper circuit.")
                return

        # Specific conditions for SELL
        elif trade_type == 'SELL':
            # Check for breakdown (LTP at or below Low)
            is_breakdown = ltp <= low
            # Check for low volatility at market open (Open vs High tolerance)
            open_high_diff_ok = ((high - open_price) / open_price) <= 0.0008
            # Check minimum percentage move from open (negative)
            meets_pct_condition = (ltp - open_price) / open_price <= -0.002
            is_valid_signal = is_breakdown and (open_price == high or open_high_diff_ok) and meets_pct_condition

            limits = circuit_limits.get(symbol)
            if limits and ltp <= limits.get('lower', -float('inf')):
                logger.warning(f"ALGO ({self.account.user.username}): SELL for {symbol} blocked. Stock at lower circuit.")
                return
        else:
            return

        if is_valid_signal:
            logger.info(f"ALGO ({self.account.user.username}): {trade_type} signal for {symbol} triggered. "
                        f"open={open_price}, high={high}, low={low}, ltp={ltp}")
            
            # Atomically attempt to reserve the symbol for monitoring (to prevent race conditions)
            if redis_client.sadd(self.monitored_symbols_key, symbol):
                if self.check_and_increment_trade_count(trade_type):
                    self.place_algo_trade(symbol, ltp, trade_type)
                    # Remove from watchlist immediately after placing order attempt
                    watchlist_key = self.gainer_watchlist_key if trade_type == 'BUY' else self.loser_watchlist_key
                    redis_client.hdel(watchlist_key, symbol)
                else:
                    logger.warning(f"ALGO ({self.account.user.username}): {trade_type} trade limit reached.")
                    redis_client.sadd(self.limit_reached_key, trade_type)
                    self._check_total_limit()
                    # Release the monitored symbol if the trade attempt was stopped by the limit
                    redis_client.srem(self.monitored_symbols_key, symbol)
            else:
                logger.info(f"ALGO ({self.account.user.username}): {symbol} is already being monitored. Skipping.")

    def check_for_breakouts(self, today_traded_symbols, limit_flags, circuit_limits):
        """
        Checks for breakout conditions using a single fresh data fetch from Redis.
        """
        try:
            if 'TOTAL' in limit_flags:
                return

            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            if not live_ohlc_data:
                return

            now_time = datetime.now(IST).time()
            currently_monitored = self._get_redis_set(self.monitored_symbols_key)

            # --- Check for BUY signals (Gainers) ---
            if now_time >= self.account.long_entry_start_time and 'BUY' not in limit_flags:
                gainer_symbols_raw = redis_client.hkeys(self.gainer_watchlist_key)
                gainer_symbols = {s.decode('utf-8') if isinstance(s, bytes) else s for s in gainer_symbols_raw}
                
                for symbol in gainer_symbols:
                    if symbol in today_traded_symbols or symbol in currently_monitored:
                        continue
                    if self.account.use_sharia_compliant_stocks and symbol not in self.sharia_stocks:
                        continue
                    
                    stock_data = live_ohlc_data.get(symbol)
                    if stock_data:
                        self._process_trade_signal(symbol, stock_data, circuit_limits, 'BUY')

            # --- Check for SELL signals (Losers) ---
            if now_time >= self.account.short_entry_start_time and 'SELL' not in limit_flags:
                loser_symbols_raw = redis_client.hkeys(self.loser_watchlist_key)
                loser_symbols = {s.decode('utf-8') if isinstance(s, bytes) else s for s in loser_symbols_raw}
                
                for symbol in loser_symbols:
                    if symbol in today_traded_symbols or symbol in currently_monitored:
                        continue
                    if self.account.use_sharia_compliant_stocks and symbol not in self.sharia_stocks:
                        continue
                        
                    stock_data = live_ohlc_data.get(symbol)
                    if stock_data:
                        self._process_trade_signal(symbol, stock_data, circuit_limits, 'SELL')
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)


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
                self._handle_failed_placement(None, transaction_type, symbol=symbol, reason="Insufficient capital")
                return
            
            index_symbol, index_at_entry = None, None
            if self.account.use_index_exit:
                # Assuming settings.STOCK_INDEX_MAPPING maps stock symbol to its main index (e.g., 'RELIANCE' -> 'NIFTY')
                index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                if index_symbol:
                    live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
                    # The actual index symbol is stored in the cache by the websocket/data service
                    full_index_symbol = index_symbol 
                    quote = live_ohlc_data.get(full_index_symbol)
                    if quote:
                        index_at_entry = quote['ltp']
                    else:
                        logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price from Redis for {index_symbol}. Disabling index exit for this trade.")
                        index_symbol, index_at_entry = None, None

            with transaction.atomic():
                # 1. Create PENDING_ENTRY trade entry in DB
                trade = AlgoTrade.objects.create(
                    account=self.account, 
                    symbol=symbol, 
                    transaction_type=transaction_type,
                    entry_price=ltp, # This is the price *at signal*, actual price will be updated on fill
                    quantity=quantity, 
                    status='PENDING_ENTRY', 
                    trade_type='CASH',
                    entry_order_id='TEMP', # Placeholder, updated below
                    index_symbol=index_symbol, 
                    index_at_entry=index_at_entry
                )
                
                # 2. Update account trade count (before order placement)
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today += 1
                else:
                    account_to_update.sell_trades_today += 1
                account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
                self.account = account_to_update # Update in-memory account object
            
            # 3. Place Order (API Call)
            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            
            # 4. Update trade with actual order ID
            with transaction.atomic():
                trade.entry_order_id = order_id
                trade.save(update_fields=['entry_order_id'])
            
            # Add symbol to traded list for the day
            redis_client.sadd(self.traded_symbols_key, symbol)
            # Add to cache for in-memory monitoring
            self.open_trades[trade.id] = trade
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}, Trade ID: {trade.id}")

        except TokenException as e:
            logger.critical(f"ALGO ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
            self.is_running = False
            self._handle_failed_placement(trade, transaction_type, symbol=symbol, reason="TokenException")
        except (GeneralException, OrderException) as e:
            logger.error(f"ALGO ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
            self._handle_failed_placement(trade, transaction_type, symbol=symbol, reason="BrokerException")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
            self._handle_failed_placement(trade, transaction_type, symbol=symbol, reason="UnhandledException")

    def _handle_failed_placement(self, trade, transaction_type, symbol, reason=""):
        """Robustly rolls back state, prioritizing DB, after a failed trade placement."""
        logger.warning(f"ALGO ({self.account.user.username}): Rolling back failed {transaction_type} trade for {symbol}. Reason: {reason}")
        
        try:
            with transaction.atomic():
                if trade and trade.id:
                    # Mark the trade as FAILED in DB
                    trade_to_fail = AlgoTrade.objects.get(id=trade.id)
                    trade_to_fail.status = 'FAILED'
                    trade_to_fail.save(update_fields=['status'])
                    self.open_trades.pop(trade.id, None) # Remove from in-memory cache
                
                # Decrement the count in the Account model
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today = max(0, account_to_update.buy_trades_today - 1)
                else:
                    account_to_update.sell_trades_today = max(0, account_to_update.sell_trades_today - 1)
                account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
                self.account = account_to_update
            
            # Decrement the count in Redis
            today_str = datetime.now(IST).date().isoformat()
            redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")
            
            # Remove from the monitored set
            if symbol:
                redis_client.srem(self.monitored_symbols_key, symbol)
                redis_client.srem(self.traded_symbols_key, symbol)

        except Exception as e:
            logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB/Redis rollback failed for a failed placement: {e}", exc_info=True)

    def _listen_for_order_updates(self):
        """
        Listens to Redis Pub/Sub for order updates and reconciles trades.
        This is a non-API-calling reconciliation method.
        """
        try:
            self.redis_pubsub.subscribe(self.order_update_channel)
            logger.info(f"PUBSUB ({self.account.user.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            
            for message in self.redis_pubsub.listen():
                if shutdown_event.is_set() or not self.is_running:
                    break
                    
                if message['type'] == 'message':
                    order_data = json.loads(message['data'])
                    order_id = order_data.get('order_id')
                    
                    # Ensure all necessary keys are present
                    if not order_id:
                        logger.warning(f"PUBSUB ({self.account.user.username}): Received message without order_id: {order_data}")
                        continue
                        
                    logger.info(f"PUBSUB ({self.account.user.username}): Received update for order {order_id}")

                    # Find the trade in the in-memory cache
                    trade_to_reconcile = next((t for t in self.open_trades.values() if t.entry_order_id == order_id or t.exit_order_id == order_id), None)
                    
                    if trade_to_reconcile:
                        try:
                            if trade_to_reconcile.status == 'PENDING_ENTRY':
                                self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
                            elif trade_to_reconcile.status == 'PENDING_EXIT':
                                self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)
                        except AlgoTrade.DoesNotExist:
                             logger.warning(f"PUBSUB ({self.account.user.username}): Trade {trade_to_reconcile.id} already processed or removed.")
                        except Exception as e:
                             logger.error(f"PUBSUB ({self.account.user.username}): Error during reconciliation for trade {trade_to_reconcile.id}: {e}", exc_info=True)
                             
        except Exception as e:
            logger.error(f"PUBSUB ({self.account.user.username}): Error in order update listener thread: {e}", exc_info=True)

    @transaction.atomic
    def _reconcile_entry_from_event(self, trade_id, order_data):
        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
        last_order_status = order_data.get('status')
        
        if last_order_status == 'COMPLETE':
            filled_quantity = order_data.get('filled_quantity', 0)
            if filled_quantity > 0:
                trade.status = 'OPEN'
                trade.entry_price = order_data.get('average_price', trade.entry_price)
                
                # Handle partial fill: update quantity and flag non-full fill if needed
                if filled_quantity < trade.quantity:
                    logger.warning(f"ALGO ({self.account.user.username}): Partial fill for {trade.symbol}. Original: {trade.quantity}, Filled: {filled_quantity}.")
                    trade.quantity = filled_quantity
                    
                    # NOTE: If enforce_full_order is True, you might need logic to auto-square off here 
                    # for the remaining quantity, or mark the trade as complete with the partial quantity.
                    # Given the scope, we proceed with the filled quantity.
                    
                trade.high_water_mark = trade.entry_price
                trade.low_water_mark = trade.entry_price
                if trade.index_at_entry:
                    trade.index_high_water_mark = trade.index_at_entry
                    trade.index_low_water_mark = trade.index_at_entry
                trade.save()
                self.open_trades[trade.id] = trade
                redis_client.srem(self.monitored_symbols_key, trade.symbol)
                logger.info(f"ALGO ({self.account.user.username}): Reconciled entry to OPEN for {trade.symbol} from event. Price: {trade.entry_price}")
            else:
                self._handle_failed_placement(trade, trade.transaction_type, trade.symbol, reason="Zero fill on COMPLETE status")
                
        elif last_order_status in ['REJECTED', 'CANCELLED']:
            self._handle_failed_placement(trade, trade.transaction_type, trade.symbol, reason=f"Order {last_order_status}")
            
        elif last_order_status == 'OPEN':
            # Optionally implement a chase here for trades stuck in OPEN status
            logger.info(f"ALGO ({self.account.user.username}): Entry order for {trade.symbol} remains OPEN. Will be handled by next periodic API reconcile.")

    @transaction.atomic
    def _reconcile_exit_from_event(self, trade_id, order_data):
        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
        last_order_status = order_data.get('status')
        
        if last_order_status == 'COMPLETE':
            trade.status = 'CLOSED'
            trade.exit_price = order_data.get('average_price', trade.exit_price)
            trade.exit_time = timezone.now()
            pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
            trade.pnl = pnl
            trade.save()
            redis_client.incrbyfloat(self.daily_pnl_key, pnl)
            
            # Clean up state
            self.open_trades.pop(trade.id, None)
            pipe = redis_client.pipeline()
            pipe.srem(self.exiting_trades_key, trade.id)
            pipe.delete(f"exit_lock_{trade.id}")
            pipe.execute()
            logger.info(f"ALGO ({self.account.user.username}): Reconciled exit to CLOSED for {trade.symbol} from event. PnL: {pnl:.2f}")

        elif last_order_status in ['REJECTED', 'CANCELLED']:
            # Re-open the trade to attempt exit later
            trade.status = 'OPEN'
            trade.exit_order_id = None
            trade.save()
            self.open_trades[trade.id] = trade # Re-add to monitoring cache
            redis_client.srem(self.exiting_trades_key, trade.id)
            redis_client.delete(f"exit_lock_{trade.id}")
            logger.info(f"ALGO ({self.account.user.username}): Reconciled exit attempt for {trade.symbol} to OPEN from event. Exit order rejected/cancelled.")
            
        elif last_order_status == 'OPEN':
            # Exit order remains OPEN, rely on periodic API reconcile/chase logic if implemented
            logger.info(f"ALGO ({self.account.user.username}): Exit order for {trade.symbol} remains OPEN.")


    def monitor_trades(self):
        """Monitors all open trades for exit conditions using efficient data from Redis."""
        try:
            open_trades_list = [t for t in self.open_trades.values() if t.status == 'OPEN']
            if not open_trades_list:
                return

            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            unrealized_pnl = 0
            exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

            for trade in open_trades_list:
                ltp_data = live_ohlc_data.get(trade.symbol)
                ltp = ltp_data['ltp'] if ltp_data and 'ltp' in ltp_data else trade.entry_price

                pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                unrealized_pnl += pnl

                # Skip if exit is already in progress
                if str(trade.id) in exiting_trade_ids:
                    continue

                if ltp_data and 'ltp' in ltp_data:
                    self.monitor_stock_exit(trade, ltp)

                if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
                    index_ltp_data = live_ohlc_data.get(trade.index_symbol)
                    if index_ltp_data and 'ltp' in index_ltp_data:
                        self.monitor_index_exit(trade, index_ltp_data['ltp'])

            self._check_pnl_exit_conditions(unrealized_pnl)

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

    def _check_pnl_exit_conditions(self, unrealized_pnl):
        """Checks if the total daily P&L has hit the profit or loss target."""
        if not self.account.pnl_exit_enabled:
            return

        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        
        # Calculate approximate total PnL including costs
        closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
        open_trades_count = len(self.open_trades)
        # Total Trades Executed: (Total completed trades * 2 legs) + (Total open trades * 1 entry leg)
        approx_legs = (closed_trades_count * 2) + (open_trades_count * 1) 
        total_brokerage = approx_legs * self.account.brokerage_points_per_trade
        net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

        capital = self.account.algotrading_capital * (self.account.max_total_trades_per_day / 2) # Use approximate total working capital
        
        profit_target = capital * (self.account.pnl_profit_target_percentage / 100)
        stop_loss = -1 * capital * (self.account.pnl_stoploss_percentage / 100)

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})"
            logger.warning(f"ALGO ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            
            # Set total limit flag to prevent further entries
            redis_client.sadd(self.limit_reached_key, 'TOTAL')
            
            # Exit all currently open trades
            for trade in list(self.open_trades.values()):
                if trade.status == 'OPEN':
                    self.exit_trade(trade, "Daily P&L Limit")

    def monitor_stock_exit(self, trade, stock_ltp):
        """Checks exit conditions for a single stock trade."""
        try:
            # Update watermarks first (in memory only)
            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
                
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                
                if stock_ltp >= target: self.exit_trade(trade, "Stock Target Hit")
                elif stock_ltp <= stop_loss: self.exit_trade(trade, "Stock Stop Loss Hit")
                elif stock_ltp <= trailing_sl: self.exit_trade(trade, "Stock Trailing SL Hit")
            else: # SELL (Short)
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
            # Update index watermarks (in memory only)
            if trade.transaction_type == 'BUY':
                trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
                
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)

                if index_ltp >= target: self.exit_trade(trade, "Index Target Hit")
                elif index_ltp <= stop_loss: self.exit_trade(trade, "Index Stop Loss Hit")
                elif index_ltp <= trailing_sl: self.exit_trade(trade, "Index Trailing SL Hit")
            else: # SELL (Short)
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
        # Use Redis lock to prevent duplicate exit attempts
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                # Flag the trade as exiting immediately in Redis
                redis_client.sadd(self.exiting_trades_key, trade.id)
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                
                with transaction.atomic():
                    # Check DB status just before placing order
                    trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    if trade_to_update.status != 'OPEN':
                        logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} status changed to {trade_to_update.status}. Aborting exit.")
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.delete(lock_key)
                        return
                    
                    # Place the exit order (Market Order is preferred for exits)
                    order_id = self.place_order_with_retry(
                        variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                        tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                        quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                        order_type=self.kite.ORDER_TYPE_MARKET
                    )
                    
                    # Update DB status to PENDING_EXIT
                    trade_to_update.status = 'PENDING_EXIT'
                    trade_to_update.exit_order_id = order_id
                    trade_to_update.save(update_fields=['status', 'exit_order_id'])
                    
                    # Update in-memory cache
                    self.open_trades[trade.id] = trade_to_update
                    
                    logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
            except AlgoTrade.DoesNotExist:
                logger.error(f"ALGO ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
                self.open_trades.pop(trade.id, None)
                redis_client.delete(lock_key)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
                # Roll back Redis state on failure
                redis_client.srem(self.exiting_trades_key, trade.id)
                redis_client.delete(lock_key)

    def _batch_update_watermarks(self):
        """Efficiently saves all watermark updates to the database in a single batch."""
        if self.open_trades and time.time() - self.last_watermark_update_time > 3:
            # Filter for trades currently marked as OPEN and extract the list of objects
            trades_to_update = [t for t in self.open_trades.values() if t.status == 'OPEN']
            
            if not trades_to_update:
                return

            try:
                AlgoTrade.objects.bulk_update(
                    trades_to_update, 
                    ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
                )
                self.last_watermark_update_time = time.time()
                logger.debug(f"ALGO ({self.account.user.username}): Batch updated watermarks for {len(trades_to_update)} trades.")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}")

    def run(self):
        """The main run loop for the client thread."""
        if not self.is_running: return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        
        # Start helper threads
        watchlist_thread = threading.Thread(target=self.populate_watchlist, daemon=True)
        order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)

        watchlist_thread.start()
        order_listener_thread.start()

        while self.is_running and not shutdown_event.is_set():
            try:
                now_ts = time.time()
                self.daily_reset()

                # Refresh account settings every minute
                if now_ts - self.last_settings_refresh_time > 60:
                    self.account.refresh_from_db()
                    self.last_settings_refresh_time = now_ts
                
                # Main trading logic only runs during market hours
                if is_trading_window_open(self.account):
                    
                    # Periodic API reconciliation for safety (e.g. if pub/sub fails)
                    if now_ts - self.last_api_reconciliation_time > (60 * API_RECONCILIATION_INTERVAL_MINUTES):
                        self._periodic_api_reconcile()
                        self.last_api_reconciliation_time = now_ts

                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
                    limit_flags = self._get_redis_set(self.limit_reached_key)

                    self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)
                    self.monitor_trades()

                    # Batch update watermarks to DB every few seconds
                    if now_ts - self.last_watermark_update_time > 3:
                        self._batch_update_watermarks()
                        self.last_watermark_update_time = now_ts
                        
                else:
                    # Clear watchlist and monitored symbols when market is closed to ensure clean start next day
                    redis_client.delete(self.gainer_watchlist_key, self.loser_watchlist_key, self.monitored_symbols_key)
                    time.sleep(5) # Sleep longer when market is closed

                # Throttle the main loop
                time.sleep(getattr(settings, 'ALGO_LOOP_INTERVAL', 0.1))
                
            except Account.DoesNotExist:
                logger.error(f"ALGO ({self.account.user.username}): Account no longer exists. Stopping thread.")
                self.is_running = False
            except Exception as e:
                logger.critical(f"ALGO ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
                self.is_running = False

        logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")

    @transaction.atomic
    def _periodic_api_reconcile(self):
        """
        A low-frequency, API-based reconciliation check for stuck trades.
        This is a failsafe and should not be relied upon for normal operation.
        """
        logger.warning(f"ALGO ({self.account.user.username}): Running periodic API reconciliation for stuck trades...")
        
        # Check PENDING_ENTRY trades
        pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
        for trade in pending_entries:
            try:
                if not trade.entry_order_id:
                    # Should be handled by _handle_failed_placement, but safe to force fail here too
                    self._handle_failed_placement(trade, trade.transaction_type, trade.symbol, reason="No Order ID during API Reconcile")
                    continue
                    
                order_history = self.kite.order_history(trade.entry_order_id)
                last_order = order_history[-1] if order_history else None
                if last_order:
                    # Manually trigger the event-based reconciliation with the API result.
                    self._reconcile_entry_from_event(trade.id, last_order)
                else:
                    logger.warning(f"ALGO ({self.account.user.username}): No history found for PENDING_ENTRY order {trade.entry_order_id}.")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): API reconcile failed for entry {trade.symbol}: {e}")

        # Check PENDING_EXIT trades
        pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
        for trade in pending_exits:
            try:
                if not trade.exit_order_id:
                    logger.warning(f"ALGO ({self.account.user.username}): PENDING_EXIT trade {trade.id} has no exit order ID. Reverting to OPEN.")
                    trade.status = 'OPEN'
                    trade.save(update_fields=['status'])
                    self.open_trades[trade.id] = trade
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    redis_client.delete(f"exit_lock_{trade.id}")
                    continue
                    
                order_history = self.kite.order_history(trade.exit_order_id)
                last_order = order_history[-1] if order_history else None
                if last_order:
                    self._reconcile_exit_from_event(trade.id, last_order)
                else:
                    logger.warning(f"ALGO ({self.account.user.username}): No history found for PENDING_EXIT order {trade.exit_order_id}. Reverting to OPEN.")
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                    trade.save(update_fields=['status', 'exit_order_id'])
                    self.open_trades[trade.id] = trade
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    redis_client.delete(f"exit_lock_{trade.id}")
                    
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): API reconcile failed for exit {trade.symbol}: {e}")


class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))
        
        # --- NEW: Self-healing check for NFO instrument cache ---
        if not redis_client.exists('nfo_instrument_cache'):
            self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
            try:
                # Import cache_instruments_for_day from websockets to populate the NFO cache
                from trading.webscokets import cache_instruments_for_day 
                cache_instruments_for_day()
                self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {e}"))
                self.stdout.write(self.style.ERROR("The Options Trading Engine may not be able to start any clients."))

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
                    with master_cash_lock:
                        potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
                        active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        
                        active_account_ids = {acc.id for acc in active_accounts}

                        # Stop threads for deactivated accounts
                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_client_threads[account_id]

                        # --- PHASE 1: INITIALIZE ALL NEW CASH CLIENTS SAFELY ---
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
                        
                        # --- PHASE 2: LAUNCH ALL INITIALIZED CASH CLIENTS INSTANTLY ---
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
                        
                    self.stdout.write(f"Currently managing {len(running_client_threads)} cash, {len(running_option_client_threads)} option clients.")

                except Exception as e:
                    logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
                shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

            self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
            for client_data in running_client_threads.values():
                client_data['instance'].is_running = False
            for client_data in running_option_client_threads.values():
                client_data['instance'].is_running = False
                
            self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))
