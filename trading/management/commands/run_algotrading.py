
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
        self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today_in_india.isoformat()}"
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
            redis_client.set(self.daily_pnl_key, 0, ex=86400) # Reset P&L key
            logger.info(f"ALGO ({self.account.user.username}): New trading day. Resetting trade counts.")
        else:
            # If same day, re-calculate P&L from DB to ensure Redis is accurate on restart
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
        """Robustly rolls back state, prioritizing DB, after a failed trade placement."""
        logger.warning(f"ALGO ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")
        
        try:
            # Step 1: Attempt to roll back the database first. This is the source of truth.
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
            
            # Step 2: If DB rollback is successful, then roll back Redis.
            today_str = datetime.now(IST).date().isoformat()
            redis_client.decr(f"trade_count:{self.account.id}:{today_str}:{transaction_type}")

        except Exception as e:
            logger.critical(f"ALGO ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)
            # If the DB fails, we do NOT touch Redis, forcing a manual reconciliation.

    # --- IMPLEMENTATION: `monitor_trades` now uses efficient batching ---
    def monitor_trades(self, live_ohlc_data):
        """Monitors all open trades for exit conditions using efficient batch LTP calls."""
        try:
            open_trades_list = list(self.open_trades.values())
            if not open_trades_list:
                return

            # 1. Prepare symbols for batch requests
            stock_symbols_to_fetch = {f"NSE:{trade.symbol}" for trade in open_trades_list}
            index_symbols_to_fetch = {f"NSE:{trade.index_symbol}" for trade in open_trades_list if self.account.use_index_exit and trade.index_symbol}
            all_symbols = list(stock_symbols_to_fetch | index_symbols_to_fetch)

            # 2. Make a single, efficient network call for all required prices
            quotes = {}
            if all_symbols:
                try:
                    quotes = self.kite.ltp(all_symbols)
                except Exception as e:
                    logger.warning(f"ALGO ({self.account.user.username}): Could not fetch batch LTP for monitoring: {e}")
                    return # Exit if we can't get fresh prices

            # 3. Calculate unrealized P&L and monitor exits using fresh data
            unrealized_pnl = 0
            exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)

            for trade in open_trades_list:
                full_symbol = f"NSE:{trade.symbol}"
                ltp_data = quotes.get(full_symbol)
                ltp = ltp_data['last_price'] if ltp_data else trade.entry_price

                # Calculate unrealized P&L
                pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                unrealized_pnl += pnl

                # Monitor for individual trade exits
                if str(trade.id) in exiting_trade_ids:
                    continue

                if ltp_data:
                    self.monitor_stock_exit(trade, ltp)

                if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trade_ids:
                    full_index_symbol = f"NSE:{trade.index_symbol}"
                    index_ltp_data = quotes.get(full_index_symbol)
                    if index_ltp_data:
                        self.monitor_index_exit(trade, index_ltp_data['last_price'])

            # 4. Check overall portfolio P&L (now very fast)
            self._check_pnl_exit_conditions(unrealized_pnl)

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)
    
    def _check_pnl_exit_conditions(self, unrealized_pnl):
        """
        Checks if the total daily P&L has hit the profit or loss target.
        This function is now extremely fast as it primarily reads from Redis.
        """
        if not self.account.pnl_exit_enabled:
            return

        # 1. Get realized P&L from Redis (very fast)
        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        
        # 2. Calculate Net P&L (in-memory)
        # Note: Brokerage is simplified here. For accuracy, it should be calculated per trade.
        closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
        total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
        net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

        # 3. Check against limits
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
                    pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                    trade.pnl = pnl
                    trade.save()
                    
                    # Atomically update the daily P&L in Redis
                    redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                    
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

        def signal_handler(sig, frame):
            self.stdout.write(self.style.WARNING('Shutdown signal received. Stopping threads gracefully...'))
            shutdown_event.set()

        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

        with ThreadPoolExecutor(max_workers=100) as executor:
            while not shutdown_event.is_set():
                self.stdout.write("Checking for active algo clients...")
                try:
                    # Cash Algo Clients
                    with master_lock:
                        # --- FIX START: Changed query to avoid FieldError on encrypted field ---
                        potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
                        active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        # --- FIX END ---
                        
                        active_account_ids = {acc.id for acc in active_accounts}

                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_client_threads[account_id]

                        for account in active_accounts:
                            if account.id not in running_client_threads:
                                # --- BUG FIX START: Isolate client initialization ---
                                try:
                                    self.stdout.write(f"Submitting new thread for account {account.id} ({account.user.username})...")
                                    client_instance = TradingClient(account)
                                    if client_instance.is_running:
                                        future = executor.submit(client_instance.run)
                                        running_client_threads[account.id] = {'future': future, 'instance': client_instance}
                                    else:
                                        self.stdout.write(self.style.WARNING(f"Skipping thread for {account.user.username} due to initialization issue."))
                                except Exception as e:
                                    logger.error(f"Failed to initialize and start thread for account {account.id}: {e}", exc_info=True)
                                
                                # FIX: Stagger connections to prevent API rate-limiting at market open
                                time.sleep(0.5)
                                # --- BUG FIX END ---

                    # Options Algo Clients
                    with master_option_lock:
                        # --- FIX START: Changed query for options algo as well ---
                        potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
                        active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                        # --- FIX END ---
                        
                        active_option_ids = {acc.id for acc in active_option_accounts}

                        for account_id, client_data in list(running_option_client_threads.items()):
                            if account_id not in active_option_ids or not client_data['instance'].is_running:
                                self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_option_client_threads[account_id]

                        for account in active_option_accounts:
                            if account.id not in running_option_client_threads:
                                # --- BUG FIX START: Isolate client initialization ---
                                try:
                                    self.stdout.write(f"Submitting new OPTIONS thread for account {account.id} ({account.user.username})...")
                                    client_instance = OptionsTradingClient(account)
                                    if client_instance.is_running:
                                        future = executor.submit(client_instance.run)
                                        running_option_client_threads[account.id] = {'future': future, 'instance': client_instance}
                                    else:
                                         self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
                                except Exception as e:
                                    logger.error(f"Failed to initialize and start OPTIONS thread for account {account.id}: {e}", exc_info=True)
                                
                                # FIX: Stagger connections to prevent API rate-limiting at market open
                                time.sleep(0.5)
                                # --- BUG FIX END ---
                        
                    self.stdout.write(f"Currently managing {len(running_client_threads)} cash clients and {len(running_option_client_threads)} option clients.")

                except Exception as e:
                    logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
                shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

            self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
            for client_data in running_client_threads.values():
                client_data['instance'].is_running = False
            for client_data in running_option_client_threads.values():
                client_data['instance'].is_running = False
            
        self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))


# class Command(BaseCommand):
#     help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

#     def handle(self, *args, **options):
#         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

#         def signal_handler(sig, frame):
#             self.stdout.write(self.style.WARNING('Shutdown signal received. Stopping threads gracefully...'))
#             shutdown_event.set()

#         signal.signal(signal.SIGINT, signal_handler)
#         signal.signal(signal.SIGTERM, signal_handler)

#         with ThreadPoolExecutor(max_workers=100) as executor:
#             while not shutdown_event.is_set():
#                 self.stdout.write("Checking for active algo clients...")
#                 try:
#                     # Cash Algo Clients
#                     with master_lock:
#                         # --- FIX START: Changed query to avoid FieldError on encrypted field ---
#                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
#                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
#                         # --- FIX END ---
                        
#                         active_account_ids = {acc.id for acc in active_accounts}

#                         for account_id, client_data in list(running_client_threads.items()):
#                             if account_id not in active_account_ids or not client_data['instance'].is_running:
#                                 self.stdout.write(f"Stopping thread for deactivated account {account_id}...")
#                                 client_data['instance'].is_running = False
#                                 del running_client_threads[account_id]

#                         for account in active_accounts:
#                             if account.id not in running_client_threads:
#                                 self.stdout.write(f"Submitting new thread for account {account.id} ({account.user.username})...")
#                                 client_instance = TradingClient(account)
#                                 if client_instance.is_running:
#                                     future = executor.submit(client_instance.run)
#                                     running_client_threads[account.id] = {'future': future, 'instance': client_instance}

#                     # Options Algo Clients
#                     with master_option_lock:
#                         # --- FIX START: Changed query for options algo as well ---
#                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
#                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
#                         # --- FIX END ---
                        
#                         active_option_ids = {acc.id for acc in active_option_accounts}

#                         for account_id, client_data in list(running_option_client_threads.items()):
#                             if account_id not in active_option_ids or not client_data['instance'].is_running:
#                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
#                                 client_data['instance'].is_running = False
#                                 del running_option_client_threads[account_id]

#                         for account in active_option_accounts:
#                             if account.id not in running_option_client_threads:
#                                 self.stdout.write(f"Submitting new OPTIONS thread for account {account.id} ({account.user.username})...")
#                                 client_instance = OptionsTradingClient(account)
#                                 if client_instance.is_running:
#                                     future = executor.submit(client_instance.run)
#                                     running_option_client_threads[account.id] = {'future': future, 'instance': client_instance}
                    
#                     self.stdout.write(f"Currently managing {len(running_client_threads)} cash clients and {len(running_option_client_threads)} option clients.")

#                 except Exception as e:
#                     logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
#                 shutdown_event.wait(timeout=getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

#             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))
#             for client_data in running_client_threads.values():
#                 client_data['instance'].is_running = False
#             for client_data in running_option_client_threads.values():
#                 client_data['instance'].is_running = False
            
#         self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

