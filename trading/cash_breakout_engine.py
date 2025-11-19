
# model 4 
import json
import time
import logging
import threading
from math import floor, ceil
from datetime import datetime as dt, timedelta, date, time as dt_time
from typing import Optional

import pytz
from django.db import transaction
from django.db.models import Count 
from django.db import models # CRITICAL FIX: Ensure models is imported
from django.utils import timezone
from django.conf import settings
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
import redis

from trading.models import Account, CashBreakoutTrade
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')
redis_client = get_redis_connection()

# --- Configuration Constants (inherited from settings via models) ---
CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)  # 0.1%
STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)  # 0.2%
RECONCILIATION_INTERVAL_SECONDS = 3
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# --- Utility Helpers ---

def _get_prev_day_high(redis_conn, symbol):
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            return None
        parsed = json.loads(raw)
        return float(parsed.get("high"))
    except Exception:
        return None

def _parse_candle_ts(ts_str):
    if not ts_str:
        return timezone.now()
    try:
        dt_obj = dt.fromisoformat(ts_str)
        if dt_obj.tzinfo is None:
            return IST.localize(dt_obj)
        return dt_obj.astimezone(IST)
    except Exception:
        return timezone.now()

# --- Core Client Logic ---

class CashBreakoutClient:
    MAX_TRADES_PER_STOCK = 2 # Hardcoded limit for per-stock trades per day

    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()
        # In-memory dictionaries tracking active/pending trades
        self.open_trades = {}
        self.pending_trades = {}
        self.today_str = dt.now(IST).date().isoformat()
        
        # --- Redis Synchronization Keys ---
        self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
        self.active_entries_set = f"breakout_active_entries:{self.account.id}" # Symbols with OPEN/PENDING trades
        self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}" # Trade IDs currently pending exit
        self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}" # Lock key for order placement execution window

        if not redis_client:
            logger.error(f"CASH BREAKOUT ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.running = False
            return

        self._load_trades_from_db()

    def _load_trades_from_db(self):
        """Load OPEN/PENDING trades into memory and update Redis Sets."""
        try:
            active_db = CashBreakoutTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT', 'PENDING', 'PENDING_ENTRY'])
            
            self.open_trades = {}
            self.pending_trades = {}
            symbols_to_monitor = []
            exiting_ids = []
            
            for trade in active_db: 
                symbols_to_monitor.append(trade.symbol)
                
                if trade.status == 'OPEN' or trade.status == 'PENDING_EXIT':
                    self.open_trades[trade.symbol] = trade
                if trade.status == 'PENDING' or trade.status == 'PENDING_ENTRY':
                    self.pending_trades[trade.symbol] = trade
                    
                if trade.status == 'PENDING_EXIT':
                    exiting_ids.append(trade.id)

            # Rebuild Redis tracking sets based on database truth
            with redis_client.pipeline() as pipe:
                pipe.delete(self.active_entries_set)
                pipe.delete(self.exiting_trades_set)
                if symbols_to_monitor:
                    pipe.sadd(self.active_entries_set, *symbols_to_monitor)
                if exiting_ids:
                    pipe.sadd(self.exiting_trades_set, *exiting_ids)
                pipe.execute()
            
            logger.info(f"CB ({self.account.user.username}): Loaded {len(self.open_trades)} monitored trades, {len(self.pending_trades)} pending execution.")
        except Exception as e:
            logger.error(f"CB ({self.account.user.username}): Could not load trades from DB: {e}")

    def _get_closed_trades_per_symbol(self) -> dict:
        """Retrieves the count of CLOSED trades per symbol for the current day."""
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        
        closed_trades = CashBreakoutTrade.objects.filter(
            account=self.account,
            status='CLOSED',
            created_at__gte=today_start
        ).values('symbol').annotate(count=models.Count('symbol')) 

        return {item['symbol']: item['count'] for item in closed_trades}


    def _get_live_ohlc(self) -> dict:
        """Fetch all live OHLC data from Redis."""
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            return json.loads(raw) if raw else {}
        except Exception:
            return {}
            
    def _get_sectors(self, key) -> list:
        """Fetch top/bottom sectors list from Redis."""
        try:
            raw = redis_client.get(key)
            return json.loads(raw) if raw else []
        except Exception:
            return []
            
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4), retry=retry_if_not_exception_type(TokenException))
    def _check_and_increment_trade_count(self, symbol) -> bool:
        """Atomically checks and increments the daily total trade count (Global Limit)."""
        max_trades_total = self.account.breakout_max_total_trades
        
        lua_script = """
        local total_key = KEYS[1]
        local max_total = tonumber(ARGV[1])

        -- 1. Check total limit
        local total_count = tonumber(redis.call('GET', total_key) or 0)
        if total_count >= max_total then
            return 0
        end
        
        -- 2. Increment total and expire
        redis.call('INCR', total_key)
        redis.call('EXPIRE', total_key, 86400)
        return 1
        """
        try:
            # Only checking global limit atomically here
            return bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))

        except redis.exceptions.ConnectionError as e:
            logger.error(f"CB ({self.account.user.username}): Redis error in trade count check: {e}")
            return False

    def _calculate_quantity(self, entry_price, sl_price) -> int:
        """Calculates maximum quantity based on per-trade stop loss amount."""
        max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
        risk_per_share = abs(entry_price - sl_price)
        
        if risk_per_share <= 0.001: 
            return 0
            
        quantity = floor(max_loss_amount / risk_per_share)
        return max(1, int(quantity))
        
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def _place_order_with_retry(self, symbol, quantity, transaction_type, **kwargs):
        """Place order with retry. Uses **kwargs to define product/order type/exchange."""
        
        core_kwargs = {
            'tradingsymbol': symbol,
            'quantity': quantity,
            'transaction_type': transaction_type,
            'product': self.kite.PRODUCT_MIS, 
            'order_type': self.kite.ORDER_TYPE_MARKET, 
            'exchange': self.kite.EXCHANGE_NSE,
            'variety': self.kite.VARIETY_REGULAR,
        }
        
        core_kwargs.update(kwargs)

        return self.kite.place_order(**core_kwargs)


    def _process_candle(self, candle_payload):
        """
        Fired when a completed 1-minute candle is received.
        Creates PENDING trade if conditions are met.
        """
        symbol = candle_payload.get("symbol")
        
        # 1. Check if symbol is already in *any* monitored state
        if redis_client.sismember(self.active_entries_set, symbol):
            logger.debug(f"CB: {symbol} skipped. Already in active transition or monitoring state.")
            return

        # 2. Per-stock trade limit check (Based on closed DB count)
        closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
        if closed_count >= self.MAX_TRADES_PER_STOCK:
            logger.debug(f"CB: {symbol} skipped. Max closed trades ({self.MAX_TRADES_PER_STOCK}) already reached.")
            return

        # 3. Read filters and candle data
        prev_high = _get_prev_day_high(redis_client, symbol)
        if prev_high is None: return

        low = float(candle_payload.get("low") or 0.0)
        high = float(candle_payload.get("high") or 0.0)
        vol = int(candle_payload.get("volume") or 0)
        candle_open = float(candle_payload.get("open") or 0.0)
        candle_close = float(candle_payload.get("close") or 0.0)

        # --- Entry Filters ---
        if not (candle_close > candle_open): return
        if not (low < prev_high < candle_close): return
        if not (candle_open< prev_high ): return
        
        BREAKOUT_MAX_CANDLE_PCT = 0.007
        ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
        size_pct = (high - low) / ref_price if ref_price else 0.0
        if size_pct > BREAKOUT_MAX_CANDLE_PCT: return

        volume_price = vol * ref_price
        if volume_price <= self.account.breakout_volume_price_threshold: return
        
        if self.account.breakout_top_n_sectors > 0:
            top_sectors = self._get_sectors('top_sectors')
            allowed_sector_names = {s['symbol'] for s in top_sectors[:self.account.breakout_top_n_sectors]}
            stock_sector = settings.STOCK_INDEX_MAPPING.get(symbol)
            if stock_sector not in allowed_sector_names: return
        # --- End Filters ---

        # Build pending breakout levels
        entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
        sl_pct_amount = low * STOP_OFFSET_PCT
        stop_level = low - sl_pct_amount
        stop_distance = entry_level - stop_level
        target_level = entry_level + 2.0 * stop_distance # 1:2 R:R

        # CRITICAL: Place trade record in DB and Redis SET atomically 
        try:
            with transaction.atomic():
                rec = CashBreakoutTrade.objects.create(
                    user=self.account.user, account=self.account, symbol=symbol,
                    candle_ts=_parse_candle_ts(candle_payload.get("ts")),
                    candle_open=candle_open, candle_high=high, candle_low=low,
                    candle_close=candle_close, candle_volume=vol, prev_day_high=prev_high,
                    entry_level=round(entry_level, 6), stop_level=round(stop_level, 6),
                    target_level=round(target_level, 6), volume_price=volume_price,
                    status="PENDING",
                )
                self.pending_trades[symbol] = rec
                redis_client.sadd(self.active_entries_set, symbol) # Flag symbol as actively monitored
                logger.info(f"CB: Registered PENDING breakout {symbol}. DB ID: {rec.id}")
        except Exception:
            logger.exception(f"CB: Failed to create PENDING trade for {symbol}. DB write failed.")
            
    def _try_enter_pending(self):
        """
        Checks if LTP crosses the entry level of any PENDING trade and attempts execution.
        """
        if not self.pending_trades: return
            
        live_ohlc = self._get_live_ohlc()
        to_remove_from_pending = []

        for symbol, trade in list(self.pending_trades.items()):
            lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
            if redis_client.exists(lock_key): continue # Skip if already executing entry

            ltp_data = live_ohlc.get(symbol)
            ltp = ltp_data.get('ltp', 0.0) if ltp_data else 0.0

            # 1. Entry Timeout Check
            now = dt.now(IST)
            entry_end_dt = IST.localize(dt.combine(now.date(), self.account.breakout_entry_end_time))
            
            # 2. Stop Level Before Entry Check
            if ltp < trade.stop_level or now > entry_end_dt:
                if trade.status == 'PENDING':
                    trade.status = 'EXPIRED'
                    trade.save()
                    redis_client.srem(self.active_entries_set, symbol)
                    logger.info(f"CB: {symbol} expired (Time or price moved past SL level).")
                to_remove_from_pending.append(symbol)
                continue

            # 3. Entry Trigger Check
            if ltp > trade.entry_level:
                
                # Acquire Execution Lock
                if not redis_client.set(lock_key, 'locked', nx=True, ex=5): continue
                
                try:
                    # Final Checks before order placement:
                    quantity = self._calculate_quantity(ltp, trade.stop_level)
                    if quantity <= 0: raise ValueError(f"Calculated quantity is 0 or less (LTP:{ltp:.2f}, SL:{trade.stop_level:.2f})")
                    
                    # Consume Global Trade Limit ATOMICALLY
                    if self._check_and_increment_trade_count(symbol) == False: 
                        raise Exception("Global trade limit exceeded.")
                    
                    # Place Market Order
                    order_id = self._place_order_with_retry(trade.symbol, quantity, 'BUY')
                    
                    # Update database status immediately after successful order placement
                    with transaction.atomic():
                        trade.status = 'PENDING_ENTRY'
                        trade.quantity = quantity
                        trade.entry_order_id = order_id
                        trade.save()
                    
                    logger.info(f"CB: ENTRY ORDER PLACED for {symbol} @ {ltp} Qty={quantity}. Order ID: {order_id}")
                    
                except (Exception, ValueError) as e:
                    logger.exception(f"CB: Failed entry for {symbol} (Order/Qty failure). Rolling back counter.")
                    
                    # Rollback global counter on failure
                    self._rollback_trade_count() 
                    
                    # Mark trade as permanent failure
                    trade.status = 'FAILED_ENTRY'
                    trade.save()
                    
                    redis_client.srem(self.active_entries_set, symbol) # Clear active flag
                    
                finally:
                    redis_client.delete(lock_key) # Release lock regardless of outcome
                    to_remove_from_pending.append(symbol)


        for symbol in to_remove_from_pending:
            self.pending_trades.pop(symbol, None)

    def _rollback_trade_count(self):
        """Decrement global trade count in Redis after a failed/expired entry."""
        try:
            if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
                redis_client.decr(self.trade_count_key)
        except Exception as e:
            logger.warning(f"CB: Failed to decrement trade count on rollback: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def _place_order_with_retry(self, symbol, quantity, transaction_type, **kwargs):
        """Place order with retry. Uses **kwargs to define product/order type/exchange."""
        
        core_kwargs = {
            'tradingsymbol': symbol,
            'quantity': quantity,
            'transaction_type': transaction_type,
            'product': self.kite.PRODUCT_MIS, 
            'order_type': self.kite.ORDER_TYPE_MARKET, 
            'exchange': self.kite.EXCHANGE_NSE,
            'variety': self.kite.VARIETY_REGULAR,
        }
        
        core_kwargs.update(kwargs)

        return self.kite.place_order(**core_kwargs)


    def _place_exit_order(self, trade):
        """Place market order for exit (MIS product, always SELL since entry is BUY)."""
        exit_transaction_type = 'SELL'
        
        return self._place_order_with_retry(
            trade.symbol, 
            trade.quantity, 
            exit_transaction_type, 
            product=self.kite.PRODUCT_MIS,
            order_type=self.kite.ORDER_TYPE_MARKET,
            exchange=self.kite.EXCHANGE_NSE,
        )

    # ------------------------------------------------------------------
    # Monitoring and Exit Logic
    # ------------------------------------------------------------------

    @transaction.atomic
    def reconcile_trades(self):
        """
        Reconcile PENDING_ENTRY/PENDING_EXIT orders.
        This updates local memory (self.open_trades) and Redis sets.
        """
        all_pending_trades = CashBreakoutTrade.objects.select_for_update().filter(
            account=self.account,
            status__in=['PENDING_ENTRY', 'PENDING_EXIT']
        )
        if not all_pending_trades.exists(): return

        for trade in all_pending_trades:
            order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id
            is_entry = trade.status == 'PENDING_ENTRY'

            if not order_id:
                trade.status = 'FAILED_ENTRY' if is_entry else 'FAILED_EXIT'
                trade.save()
                if is_entry: self._rollback_trade_count()
                redis_client.srem(self.active_entries_set, trade.symbol)
                if not is_entry: redis_client.srem(self.exiting_trades_set, trade.id)
                continue
                
            try:
                time.sleep(RECONCILE_SLEEP_PER_CALL)
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}
                
                if is_entry:
                    if last_order.get('status') == 'COMPLETE' and last_order.get('filled_quantity', 0) > 0:
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        trade.quantity = int(last_order['filled_quantity'])
                        trade.entry_time = timezone.now()
                        trade.save()
                        self.open_trades[trade.symbol] = trade 
                        self.pending_trades.pop(trade.symbol, None) 
                        logger.info(f"CB: ENTRY reconciled to OPEN for {trade.symbol} @ {trade.entry_price}")
                    elif last_order.get('status') in ['REJECTED', 'CANCELLED', 'FAILED']:
                        self._rollback_trade_count()
                        trade.status = 'FAILED_ENTRY'
                        trade.save()
                        self.pending_trades.pop(trade.symbol, None) 
                        redis_client.srem(self.active_entries_set, trade.symbol)
                        
                elif trade.status == 'PENDING_EXIT':
                    if last_order.get('status') == 'COMPLETE' and last_order.get('filled_quantity', 0) > 0:
                        trade.status = 'CLOSED'
                        trade.exit_price = last_order['average_price']
                        trade.exit_time = timezone.now()
                        pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                        trade.pnl = pnl
                        trade.save()
                        
                        self.open_trades.pop(trade.symbol, None) 
                        redis_client.srem(self.exiting_trades_set, trade.id) 
                        redis_client.srem(self.active_entries_set, trade.symbol) 
                        
                        logger.info(f"CB: EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
                    elif last_order.get('status') in ['REJECTED', 'CANCELLED', 'FAILED']:
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        logger.warning(f"CB: EXIT failed ({last_order.get('status')}). Reverted {trade.symbol} to OPEN.")

            except TokenException as e:
                logger.critical(f"CB: TOKEN EXPIRED during reconcile. Stopping thread. {e}")
                self.running = False
                break
            except Exception as e:
                logger.error(f"CB: Reconcile error for trade {trade.id}: {e}", exc_info=True)


    def monitor_trades(self):
        """Monitors open trades for SL/Target/Square-off."""
        if not self.open_trades: return

        live_ohlc = self._get_live_ohlc()
        
        # 1. Auto Square-off Check
        now_time = dt.now(IST).time()
        square_off_time = self.account.breakout_end_time
        if now_time >= square_off_time:
            self.force_square_off("Breakout End Time Reached")
            return

        for symbol, trade in list(self.open_trades.items()):
            # Only monitor trades that are fully OPEN and not currently exiting
            if trade.status != 'OPEN' or redis_client.sismember(self.exiting_trades_set, trade.id): continue
                
            ltp_data = live_ohlc.get(symbol)
            if not ltp_data: continue
                
            ltp = ltp_data.get('ltp', 0.0)

            # Exit Condition 1: Hard Stop Loss Hit
            if ltp <= trade.stop_level:
                self.exit_trade(trade, ltp, "Hard Stop Loss Hit")
                continue

            # Exit Condition 2: Target Hit (2R fixed)
            if ltp >= trade.target_level:
                self.exit_trade(trade, ltp, "Target Hit (2R)")
                continue

    def exit_trade(self, trade, ltp, reason):
        """
        Places the exit order and updates status to PENDING_EXIT.
        Prevents duplicate exit orders using Redis Set.
        """
        if trade.status != 'OPEN': return
            
        # CRITICAL FIX: Check if trade ID is already pending exit in Redis
        if redis_client.sismember(self.exiting_trades_set, trade.id): return
            
        try:
            # Place Order
            order_id = self._place_exit_order(trade)
            
            # Update DB and Redis Set atomically
            with transaction.atomic():
                trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
                trade_to_update.status = 'PENDING_EXIT'
                trade_to_update.exit_reason = reason
                trade_to_update.exit_order_id = order_id
                trade_to_update.save()
                
                # Add to Redis set to prevent future exit attempts (race condition fix)
                redis_client.sadd(self.exiting_trades_set, trade_to_update.id)
            
            logger.info(f"CB: EXIT PLACED for {trade.symbol} ({reason}). Order ID: {order_id}")
            
        except Exception as e:
            logger.error(f"CB: Failed to place exit order for {trade.symbol}: {e}", exc_info=True)


    def force_square_off(self, reason):
        """Closes all remaining open positions at market close."""
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == 'OPEN':
                try:
                    # Pass None for LTP as we are forcing square off (price isn't the trigger)
                    self.exit_trade(trade, None, reason) 
                    time.sleep(0.1) # Respect API limits
                except Exception as e:
                    logger.error(f"CB: Failed to place square-off order for {symbol}: {e}")

    def _subscribe_candles_thread(self):
        """Dedicated thread to listen for completed 1m candles via Redis PubSub."""
        if not self.running: return
        pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        
        try:
            pubsub.subscribe(CANDLE_CHANNEL)
            logger.info(f"CB: Subscribed to candle channel {CANDLE_CHANNEL}")
        except Exception:
            logger.exception("CB: Failed to subscribe to candle channel")
            return

        for msg in pubsub.listen():
            if not self.running: break
            try:
                if msg is None or msg.get("type") != "message": continue
                raw = msg.get("data")
                if isinstance(raw, bytes): raw = raw.decode("utf-8")
                payload = json.loads(raw)
                
                if isinstance(payload, list) and payload: payload = payload[0]
                    
                now_time = dt.now(IST).time()
                if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
                    self._process_candle(payload)
                    
            except Exception:
                logger.exception("CB: Error processing candle pubsub message")


    def run(self):
        if not self.running: return
        logger.info(f"CASH BREAKOUT: Starting client thread for user {self.account.user.username}")
        
        # Start the dedicated thread for reading candles
        threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_sub").start()

        while self.running:
            try:
                now_ts = time.time()
                self.account.refresh_from_db()

                self._try_enter_pending()

                self.monitor_trades()

                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts
                
                if not self.account.is_breakout_cash_active:
                    logger.warning(f"CASH BREAKOUT ({self.account.user.username}): Strategy disabled via dashboard. Stopping thread.")
                    self.running = False

                time.sleep(0.1) 

            except Account.DoesNotExist:
                logger.error(f"CASH BREAKOUT ({self.account.user.username}): Account no longer exists. Stopping thread.")
                self.running = False
            except Exception as e:
                logger.critical(f"CASH BREAKOUT ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
                self.running = False

        logger.info(f"CASH BREAKOUT: Stopping client thread for user {self.account.user.username}")
        
    def stop(self):
        self.running = False