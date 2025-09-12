# trading/retest_breakout_engine.py
import redis 
import logging
import threading
import time
import json
import pytz
import pandas as pd
from datetime import datetime, date, time as dt_time, timedelta
from django.conf import settings
from .models import Account, AlgoTrade, CandleStick
from .utils import get_kite, get_redis_connection
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
from django.db import transaction, OperationalError
from django.utils import timezone
from .data_preparation_engine import CandleDataEngine

# --- Logger and Redis Client ---
rb_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

class RetestBreakoutClient:
    """
    Manages the Retest Breakout trading logic for a single user by consuming
    data from the centralized CandleDataEngine and applying robust, production-safe
    execution and state management. This engine only places long trades.
    """
    def __init__(self, account):
        # FIX: The constructor no longer accepts the candle_engine argument
        self.account = account
        self.kite = get_kite(account)
        self.candle_engine = CandleDataEngine() # <-- FIX: Get the singleton instance directly
        self.is_running = True
        self.lock = threading.Lock()
        self.ist = pytz.timezone('Asia/Kolkata')
        self.open_trades = {}
        self.last_settings_refresh = time.time()
        self.last_watermark_update_time = time.time()
        self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)


        # --- Redis Keys ---
        today_str = datetime.now(self.ist).date().isoformat()
        self.traded_symbols_key = f"retest_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"retest_limit_reached:{self.account.id}:{today_str}"
        self.daily_pnl_key = f"retest_daily_pnl:{self.account.id}:{today_str}"
        
        if not redis_client:
            rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
            return
        elif not all([self.account.retest_capital, self.account.retest_max_total_trades, self.account.retest_max_buy_trades]):
            rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Account has invalid configuration. Disabling thread.")
            self.is_running = False
            return
        
        self.load_open_trades()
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
    def daily_reset(self):
        """
        Resets non-persistent Redis state and database counters for a new trading day
        and ensures proper timezone synchronization.
        """
        today_in_india = datetime.now(self.ist).date()
        self.account.refresh_from_db()

        if self.account.retest_last_trade_date != today_in_india:
            rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): New trading day detected. Performing full reset.")
            with transaction.atomic():
                self.account.retest_last_trade_date = today_in_india
                self.account.retest_trades_today = 0
                self.account.save(update_fields=['retest_last_trade_date', 'retest_trades_today'])
            
            # Reset Redis keys for the new day
            redis_client.delete(self.limit_reached_key)
            redis_client.set(self.daily_pnl_key, 0, ex=86400) # Reset P&L key
            redis_client.set(f"retest_trade_count:{self.account.id}:{today_in_india.isoformat()}", 0)
            redis_client.set(self.traded_symbols_key, json.dumps([]))
            self.load_open_trades() # Reload in-memory cache to be safe
        else:
            # Sync Redis from DB if it's the same day but the process restarted
            redis_client.setnx(self.daily_pnl_key, 0)
            redis_client.expire(self.daily_pnl_key, 86400)
            redis_client.set(f"retest_trade_count:{self.account.id}:{today_in_india.isoformat()}", self.account.retest_trades_today)

    # --- Helper methods for safe, atomic operations ---
    def _acquire_symbol_lock(self, symbol, ttl=5):
        key = f"retest_place_lock:{self.account.id}:{symbol}"
        return bool(redis_client.set(key, "1", nx=True, ex=ttl))

    def _release_symbol_lock(self, symbol):
        redis_client.delete(f"retest_place_lock:{self.account.id}:{symbol}")

    def _safe_decr_trade_count(self):
        """Atomically decrement trade count but never below 0."""
        today_str = datetime.now(self.ist).date().isoformat()
        key = f"retest_trade_count:{self.account.id}:{today_str}"
        lua = """
        local k = KEYS[1]
        local cur = tonumber(redis.call('GET', k) or '0')
        if cur > 0 then
            redis.call('DECR', k)
            return 1
        end
        return 0
        """
        try:
            redis_client.eval(lua, 1, key)
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed safe decr for {key}.")

    def load_open_trades(self):
        """Loads open Retest Breakout trades from the DB into the cache."""
        open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='RETEST_BREAKOUT')
        self.open_trades = {trade.id: trade for trade in open_trades}
        rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Loaded {len(self.open_trades)} open trades.")

    def check_and_increment_trade_count(self):
        """Atomically checks and increments the total buy trade count for this engine."""
        today_str = datetime.now(self.ist).date().isoformat()
        key = f"retest_trade_count:{self.account.id}:{today_str}"
        
        current_total = int(redis_client.get(key) or 0)
        
        # Check against both total and buy limits
        if current_total >= self.account.retest_max_total_trades or current_total >= self.account.retest_max_buy_trades:
            rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): Trade limit reached. Total: {current_total}/{self.account.retest_max_total_trades}, Buy: {current_total}/{self.account.retest_max_buy_trades}.")
            return False

        # Atomically increment the count if limits are not reached
        lua_script = """
        local key = KEYS[1]
        local current_count = tonumber(redis.call('GET', key) or '0')
        local max_total = tonumber(ARGV[1])
        local max_buy = tonumber(ARGV[2])

        if current_count < max_total and current_count < max_buy then
            redis.call('INCR', key)
            redis.call('EXPIRE', key, 86400)
            return 1
        end
        return 0
        """
        try:
            return bool(redis_client.eval(lua_script, 1, key, self.account.retest_max_total_trades, self.account.retest_max_buy_trades))
        except redis.exceptions.ConnectionError as e:
            rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Redis error checking trade count: {e}")
            return False


    def place_trade(self, stock_symbol, ltp):
        """Full trade placement logic with all safety checks."""
        if not self._acquire_symbol_lock(stock_symbol):
            return

        try:
            if not self.check_and_increment_trade_count():
                redis_client.sadd(self.limit_reached_key, "TOTAL")
                return

            quantity = math.floor(self.account.retest_capital / ltp)
            if quantity == 0:
                self._safe_decr_trade_count()
                return
            
            order_id = None
            try:
                order_id = self.kite.place_order(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=stock_symbol, transaction_type='BUY',
                    quantity=quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )
            except Exception as e:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Order placement failed for {stock_symbol}: {e}")
                self._safe_decr_trade_count()
                return

            try:
                with transaction.atomic():
                    AlgoTrade.objects.create(
                        account=self.account, symbol=stock_symbol, transaction_type='BUY',
                        quantity=quantity, entry_price=ltp, entry_order_id=order_id,
                        status='PENDING_ENTRY', trade_type='RETEST_BREAKOUT'
                    )
                    self.account.retest_trades_today += 1
                    self.account.save(update_fields=['retest_trades_today'])
            except Exception as db_exc:
                rb_logger.critical(f"RETEST_BREAKOUT ({self.account.user.username}): DB write failed for {stock_symbol} after placing order {order_id}. Attempting to cancel.", exc_info=True)
                self._cancel_order_if_any(order_id)
                self._safe_decr_trade_count()
                return
            
            redis_client.sadd(self.traded_symbols_key, stock_symbol)
            rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Placed trade for {stock_symbol}.")

        finally:
            self._release_symbol_lock(stock_symbol)

    def _cancel_order_if_any(self, order_id):
        if not order_id: return
        try:
            self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
            rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Cancelled leftover order {order_id}.")
        except Exception as e:
            rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): CRITICAL - Could not cancel order {order_id}: {e}")

    def exit_trade(self, trade, reason):
        """Places an exit order using the actual filled_quantity."""
        lock_key = f"retest_exit_lock_{trade.id}"
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                if trade.filled_quantity == 0:
                    trade.status = 'CLOSED'
                    trade.save()
                    self.open_trades.pop(trade.id, None)
                    return

                order_id = self.kite.place_order(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol, transaction_type='SELL',
                    quantity=trade.filled_quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )
                
                trade.status = 'PENDING_EXIT'
                trade.exit_order_id = order_id
                trade.save()
                self.open_trades[trade.id] = trade
                rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): EXIT PLACED for {trade.symbol} due to {reason}, Order ID: {order_id}")
            except Exception as e:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
                redis_client.delete(lock_key)

    def reconcile_trades(self):
        """Handles reconciliation for PENDING_ENTRY and PENDING_EXIT trades."""
        self._reconcile_pending_entries()
        self._reconcile_pending_exits()

    def _reconcile_pending_entries(self):
        pending_entry_ids = list(AlgoTrade.objects.filter(
            account=self.account, status='PENDING_ENTRY', trade_type='RETEST_BREAKOUT'
        ).values_list('id', flat=True))

        for trade_id in pending_entry_ids:
            try:
                trade = AlgoTrade.objects.get(id=trade_id)
                order_history = self.kite.order_history(trade.entry_order_id)
                if not order_history: continue
                
                last_order = order_history[-1]
                if last_order['status'] == 'COMPLETE':
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_ENTRY': continue
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        trade.filled_quantity = last_order['filled_quantity']
                        trade.high_water_mark = trade.entry_price
                        trade.low_water_mark = trade.entry_price
                        trade.save()
                    
                    self.open_trades[trade.id] = trade
                    rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Reconciled entry for {trade.symbol} to OPEN.")
                elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_ENTRY': continue
                        trade.status = 'FAILED'
                        trade.save()
                    self._safe_decr_trade_count()
                    rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): Reconciled entry for {trade.symbol} to FAILED.")
            except Exception as e:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Reconcile error for entry trade ID {trade_id}: {e}")

    def _reconcile_pending_exits(self):
        pending_exit_ids = list(AlgoTrade.objects.filter(
            account=self.account, status='PENDING_EXIT', trade_type='RETEST_BREAKOUT'
        ).values_list('id', flat=True))

        for trade_id in pending_exit_ids:
            try:
                trade = AlgoTrade.objects.get(id=trade_id)
                order_history = self.kite.order_history(trade.exit_order_id)
                if not order_history: continue

                last_order = order_history[-1]
                if last_order['status'] == 'COMPLETE':
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_EXIT': continue
                        trade.status = 'CLOSED'
                        trade.exit_price = last_order['average_price']
                        trade.exit_time = timezone.now()
                        trade.pnl = (trade.exit_price - trade.entry_price) * trade.filled_quantity
                        trade.save()
                    
                    # FIX: Update the daily P&L total in Redis
                    redis_client.incrbyfloat(self.daily_pnl_key, trade.pnl)
                    
                    self.open_trades.pop(trade.id, None)
                    redis_client.delete(f"retest_exit_lock_{trade.id}")
                    rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Reconciled exit for {trade.symbol} to CLOSED. PnL: {trade.pnl:.2f}")
                elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_EXIT': continue
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                    self.open_trades[trade.id] = trade
                    redis_client.delete(f"retest_exit_lock_{trade.id}")
                    rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): Reconciled exit for {trade.symbol} FAILED. Reverting to OPEN.")
            except Exception as e:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Reconcile error for exit trade ID {trade_id}: {e}")

    def monitor_open_trades(self):
        """Monitors open positions for both standard and EMA-based exit strategies."""
        if not self.open_trades:
            return

        live_data_raw = redis_client.get('live_ohlc_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}

        for trade_id, trade in list(self.open_trades.items()):
            stock_live_data = live_data.get(trade.symbol)
            if not stock_live_data:
                continue

            current_ltp = stock_live_data.get('ltp')
            if not current_ltp:
                continue

            # 1. Standard TSL / SL / Target Check (for BUY trades only)
            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark, current_ltp)
                trailing_sl = trade.high_water_mark * (1 - self.account.retest_tsl_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.retest_sl_percentage / 100)
                target = trade.entry_price * (1 + self.account.retest_target_percentage / 100)

                should_exit, reason = False, ""
                if current_ltp <= trailing_sl: should_exit, reason = True, "Trailing SL Hit"
                elif current_ltp <= stop_loss: should_exit, reason = True, "Stop Loss Hit"
                elif current_ltp >= target: should_exit, reason = True, "Target Hit"

                if should_exit:
                    rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Standard exit for {trade.symbol}. Reason: {reason}")
                    self.exit_trade(trade, reason)
                    continue

            # 2. EMA-based Exit Check (only if standard exits are not met)
            candles_df = self.candle_engine.get_candles(trade.symbol, self.account.retest_timeframe)
            ema_value = self.candle_engine.get_ema(trade.symbol, self.account.retest_timeframe)

            if candles_df is None or ema_value is None or len(candles_df) < 2:
                continue
            
            last_candle = candles_df.iloc[-1]
            prev_candle = candles_df.iloc[-2]

            is_prev_bullish = prev_candle['close'] > prev_candle['open']
            is_prev_above_ema = prev_candle['close'] > ema_value
            is_current_ltp_below_prev_low = current_ltp < prev_candle['low']

            if is_prev_bullish and is_prev_above_ema and is_current_ltp_below_prev_low:
                rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): EMA-based exit signal for {trade.symbol}. Exiting position.")
                self.exit_trade(trade, "EMA Crossover Exit")
                continue


        self._check_pnl_exit_conditions()
        self._batch_update_watermarks()

    def _check_pnl_exit_conditions(self):
        """Checks if the total daily P&L has hit the profit or loss target."""
        if not self.account.retest_pnl_exit_enabled:
            return

        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)

        unrealized_pnl = 0
        open_trades_list = list(self.open_trades.values())
        
        live_data_raw = redis_client.get('live_ohlc_data')
        live_data = json.loads(live_data_raw) if live_data_raw else {}

        for trade in open_trades_list:
            stock_live_data = live_data.get(trade.symbol)
            ltp = stock_live_data.get('ltp', trade.entry_price) if stock_live_data else trade.entry_price
            if ltp and trade.entry_price:
                pnl = (ltp - trade.entry_price) * trade.filled_quantity
                unrealized_pnl += pnl
        
        net_pnl = realized_pnl + unrealized_pnl
        profit_target = self.account.retest_capital * (self.account.retest_pnl_profit_target / 100)
        stop_loss = -1 * self.account.retest_capital * (self.account.retest_pnl_stop_loss / 100)

        should_exit_all, reason = False, ""
        if net_pnl >= profit_target:
            should_exit_all, reason = True, f"Daily Profit Target of {profit_target:.2f} Reached"
        elif net_pnl <= stop_loss:
            should_exit_all, reason = True, f"Daily Stop Loss of {stop_loss:.2f} Reached"

        if should_exit_all:
            rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            redis_client.sadd(self.limit_reached_key, 'TOTAL')
            for trade in open_trades_list:
                self.exit_trade(trade, reason)

    def run(self):
        """Main run loop for this client."""
        rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Starting thread.")
        self.load_open_trades()
        
        while self.is_running:
            try:
                now_ist_time = datetime.now(self.ist).time()
                self.daily_reset()
                
                if not (self.account.retest_start_time <= now_ist_time <= self.account.retest_end_time):
                    time.sleep(10)
                    continue

                self.reconcile_trades()
                self.monitor_open_trades()

                top_gainers_raw = redis_client.get('top_gainers')
                top_gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
                if not top_gainers:
                    time.sleep(5)
                    continue
                
                filtered_candidates = self._filter_candidates(top_gainers)
                if not filtered_candidates:
                    time.sleep(5)
                    continue

                traded_today = self._get_redis_set(self.traded_symbols_key)
                live_ohlc_data_raw = redis_client.get('live_ohlc_data')
                live_ohlc_data = json.loads(live_ohlc_data_raw) if live_ohlc_data_raw else {}


                for stock in filtered_candidates:
                    stock_symbol = stock['symbol']
                    if stock_symbol in traded_today:
                        continue
                        
                    stock_live_data = live_ohlc_data.get(stock_symbol)
                    if not stock_live_data:
                        continue

                    current_ltp = stock_live_data.get('ltp')
                    day_high = stock_live_data.get('high')
                    volume = stock_live_data.get('volume')
                    
                    if not all([current_ltp, day_high, volume]):
                        continue

                    if volume < 2500:
                         continue

                    candles = self.candle_engine.get_candles(stock_symbol, self.account.retest_timeframe)
                    if candles is None or len(candles) < 2:
                        continue
                    
                    prev_candle = candles.iloc[-2]
                    last_candle = candles.iloc[-1]
                    
                    is_bullish_retest = last_candle['low'] > prev_candle['low'] and last_candle['high'] > prev_candle['high']
                    
                    if is_bullish_retest and current_ltp > day_high:
                        rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Found valid signal AND breakout for {stock_symbol}")
                        self.place_trade(stock_symbol, current_ltp)

                self._batch_update_watermarks()
                time.sleep(5)
            except Account.DoesNotExist:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Account no longer exists. Stopping thread.")
                self.is_running = False
            except Exception as e:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(10)

        rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Thread stopped.")

    def _filter_candidates(self, candidates):
        """Applies user-defined filters to a list of potential trade candidates."""
        if not candidates: return []
        
        # 1. Sector filter (if enabled)
        if self.account.retest_use_sector_filter:
            sectors_raw = redis_client.get('top_sectors')
            sectors = json.loads(sectors_raw) if sectors_raw else []
            allowed_sectors = {s.get('symbol') for s in sectors[:self.account.retest_top_n_sectors]}
            candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
            
        # 2. Percentage change filter
        threshold = self.account.retest_gainer_change_threshold
        candidates = [c for c in candidates if 'change' in c and c['change'] <= threshold]
        
        # 3. Sharia-compliant filter
        if self.account.retest_use_sharia_compliant_stocks:
            candidates = [c for c in candidates if c.get('symbol') in self.sharia_stocks]

        return candidates
    
    def _batch_update_watermarks(self):
        """Efficiently saves all watermark updates to the database in a single batch."""
        if self.open_trades:
            try:
                AlgoTrade.objects.bulk_update(
                    list(self.open_trades.values()), 
                    ['high_water_mark', 'low_water_mark']
                )
            except Exception as e:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Error during batch watermark update: {e}")
