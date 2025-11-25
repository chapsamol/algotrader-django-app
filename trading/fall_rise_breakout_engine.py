"""
Fall-Rise Breakout Client (Long Buy Reversal Engine)

This engine looks for a strong morning sell-off (two red candles) followed by a decisive
breakout above the high of the first candle, signaling a reversal.

Entry Logic:
1. Setup: First two completed 1m candles (C1, C2) must be RED (Close < Open).
2. Detection/Breakout Candle: Any subsequent completed 1m candle (T) whose Close is > High of the first candle (C1.High).
3. Execution Trigger: Monitor for LTP > High of the detected Breakout Candle (T).
Risk/Reward: Fixed 1:2 R:R from the executed price, SL is Low of the Breakout Candle.
4. Filters: Volume*Price > 20,000,000 INR; Max 2 trades per stock; 6-minute entry expiry.
"""

import json
import time
import logging
import threading
from math import floor
from datetime import datetime as dt, timedelta, date, time as dt_time
from typing import Dict, Optional, Any, List

import pytz
from django.db import transaction, models
from django.utils import timezone
from django.conf import settings
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
import redis

from kiteconnect.exceptions import TokenException
# Reusing CashBreakoutTrade model as it handles standard equity trade fields
from trading.models import Account, CashBreakoutTrade 
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# ---------------------------------------------------------------------------
# Configuration constants 
# ---------------------------------------------------------------------------
CANDLE_CHANNEL = getattr(settings, "FALL_RISE_CANDLE_CHANNEL", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "FALL_RISE_LIVE_OHLC_KEY", "live_ohlc_data")

ENTRY_OFFSET_PCT = 0.0001  # Buffer above high for entry trigger
STOP_OFFSET_PCT = 0.0002   # Buffer below low for initial stop loss

# --- HARDCODED RISK MANAGEMENT PARAMETERS ---
RISK_MULTIPLIER = 2.0                       # Target R:R is 1:2.0
MAX_MONITORING_MINUTES = 6                 # Max time to wait for entry
VOLUME_PRICE_THRESHOLD = 20000000.0        # 20,000,000 INR
# --------------------------------------------

RECONCILIATION_INTERVAL_SECONDS = 3
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def _get_1m_candle_history(redis_conn: redis.Redis, symbol: str) -> List[Dict[str, Any]]:
    """Return all completed 1m candles since the beginning of the day for pattern matching."""
    try:
        # LRANGE 0 -1 returns the entire list history (up to max_candles, typically 5000)
        raw_candles = redis_conn.lrange(f'candles:1m:{symbol}', 0, -1)
        return [json.loads(c) for c in raw_candles]
    except Exception as e:
        logger.warning(f"FR: Failed to retrieve full 1m history for {symbol}: {e}")
        return []

def _parse_candle_ts(ts_str: Optional[str]) -> dt:
    """Parse ISO timestamp to timezone-aware IST datetime."""
    if not ts_str:
        return timezone.now()
    try:
        dt_obj = dt.fromisoformat(ts_str)
        if dt_obj.tzinfo is None:
            return IST.localize(dt_obj)
        return dt_obj.astimezone(IST)
    except Exception:
        return timezone.now()

# ---------------------------------------------------------------------------
# Main Client Class
# ---------------------------------------------------------------------------

class FallRiseBreakoutClient:
    """Client that monitors candles for the specific 2-candle bearish setup 
    followed by a reversal breakout.
    """

    MAX_TRADES_PER_STOCK = 2
    DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST daily reset
    RISK_MULTIPLIER = 2.0
    MAX_MONITORING_MINUTES = 6 

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()
        self.open_trades: Dict[str, CashBreakoutTrade] = {}
        self.pending_trades: Dict[str, CashBreakoutTrade] = {}
        self.today_str = dt.now(IST).date().isoformat()
        
        # Redis keys (unique prefix for F/R engine)
        self.limit_reached_key = f"fr_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"fr_trade_count:{self.account.id}:{self.today_str}" 
        self.active_entries_set = f"fr_active_entries:{self.account.id}"
        self.exiting_trades_set = f"fr_exiting_trades:{self.account.id}"
        self.entry_lock_key_prefix = f"fr_entry_lock:{self.account.id}"
        self.daily_pnl_key = f"fr_daily_realized_pnl:{self.account.id}:{self.today_str}"
        
        if not redis_client:
            logger.error("FallRiseClient: Redis is unavailable; disabling client for account=%s", self.account)
            self.running = False
            return
        
        self._load_trades_from_db()
        logger.debug("FallRiseBreakoutClient initialized for account %s", self.account)

    # ------------------- Utility methods (Standard Engine Helpers) -------------------
    
    def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
        """Return a mapping symbol -> closed trades count for today."""
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        # Assuming we track closed trades specifically for this engine via a unique field or model
        closed_qs = CashBreakoutTrade.objects.filter(
            account=self.account, status="CLOSED", entry_time__gte=today_start
        ).values("symbol").annotate(count=models.Count("symbol"))
        return {item["symbol"]: item["count"] for item in closed_qs}
        
    def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
        """Compute allowed quantity based on per-trade max loss setting."""
        try:
            max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
        except Exception:
            logger.exception("FR: Invalid breakout_per_trade_sl_amount configured.")
            return 0

        risk_per_share = abs(entry_price - sl_price) 
        if risk_per_share <= 0.001: return 0

        qty = floor(max_loss_amount / risk_per_share)
        qty = max(1, int(qty)) # Minimum 1 quantity
        return qty
        
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
            retry=retry_if_not_exception_type(TokenException))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        """Atomically ensure the global daily trade limit is not exceeded (max 2 per symbol)."""
        today_trade_hash_key = f"fr_sym_trades:{self.account.id}:{self.today_str}"
        max_trades_total = self.MAX_TRADES_PER_STOCK
        
        lua_script = """
        local total_key = KEYS[1]
        local sym_key = ARGV[1]
        local max_total = tonumber(ARGV[2])
        local sym_count = tonumber(redis.call('HGET', total_key, sym_key) or 0)
        
        if sym_count >= max_total then return 0 end
        
        redis.call('HINCRBY', total_key, sym_key, 1)
        redis.call('EXPIRE', total_key, 86400)
        return 1
        """
        try:
            allowed = bool(redis_client.eval(lua_script, 1, today_trade_hash_key, symbol, max_trades_total))
            return allowed
        except redis.exceptions.ConnectionError:
            return False

    def _rollback_trade_count(self, symbol: str) -> None:
        """Decrement the per-symbol trade count in Redis after an aborted entry attempt."""
        today_trade_hash_key = f"fr_sym_trades:{self.account.id}:{self.today_str}"
        try:
            redis_client.hincrby(today_trade_hash_key, symbol, -1)
        except Exception:
            pass
    
    def _get_live_ohlc(self) -> Dict[str, Any]:
        """Fetch the cached live OHLC dictionary from Redis."""
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            return json.loads(raw) if raw else {}
        except Exception:
            return {}
            
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
           retry=retry_if_not_exception_type(TokenException))
    def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
        """Place an order via Kite."""
        core_kwargs = {
            "tradingsymbol": symbol,
            "quantity": quantity,
            "transaction_type": transaction_type,
            "product": self.kite.PRODUCT_MIS,
            "order_type": self.kite.ORDER_TYPE_MARKET,
            "exchange": self.kite.EXCHANGE_NSE,
            "variety": self.kite.VARIETY_REGULAR,
        }
        core_kwargs.update(kwargs)
        return self.kite.place_order(**core_kwargs)

    def _place_exit_order(self, trade: CashBreakoutTrade) -> Any:
        """Place a market SELL order to exit an open BUY position."""
        return self._place_order_with_retry(trade.symbol, trade.quantity, "SELL")

    def _load_trades_from_db(self) -> None:
        """Loads open/pending trades from the DB into internal memory maps."""
        try:
            active_db = CashBreakoutTrade.objects.filter(
                account=self.account,
                status__in=["OPEN", "PENDING_EXIT", "PENDING", "PENDING_ENTRY"]
            )
            self.open_trades.clear()
            self.pending_trades.clear()
            for trade in active_db:
                if trade.status in ("OPEN", "PENDING_EXIT"):
                    self.open_trades[trade.symbol] = trade
                if trade.status in ("PENDING", "PENDING_ENTRY"):
                    self.pending_trades[trade.symbol] = trade
        except Exception as e:
            logger.exception(f"FR: Failed to load trades from DB: {e}")
    
    def _daily_reset_trades(self) -> None:
        """Performs daily housekeeping."""
        # [NOTE: Full daily reset logic omitted for brevity, assumes standard implementation]
        pass
    
    # ------------------- CORE DETECTION LOGIC --------------------------------------------
    
    def _process_candle(self, current_candle: Dict[str, Any]) -> None:
        """
        Runs the core detection logic on every completed 1-minute candle (T).
        Checks for Setup (C1, C2) and Breakout (C > C1.High).
        """
        symbol = current_candle.get("symbol")
        if not symbol: return

        # 1. Skip if already monitored OR max trades reached
        if redis_client.sismember(self.active_entries_set, symbol) or self._get_closed_trades_per_symbol().get(symbol, 0) >= self.MAX_TRADES_PER_STOCK:
            return

        # 2. Fetch full historical data (we need all completed candles since 9:15 AM)
        all_completed_candles = _get_1m_candle_history(redis_client, symbol)
        
        # We need at least two previous candles to check the initial setup
        if len(all_completed_candles) < 3: # Need C1, C2, and Current Candle to be in history
            return

        # 3. Identify C1 (9:15-9:16) and C2 (9:16-9:17)
        C1 = all_completed_candles[0] 
        C2 = all_completed_candles[1]
        
        # --- Pattern Check (2-Red Setup) ---
        is_c1_red = C1['close'] < C1['open']
        is_c2_red = C2['close'] < C2['open']

        if not (is_c1_red and is_c2_red):
            logger.debug(f"FR({symbol}): Failed 2-Red candle setup on C1/C2.")
            return
        
        # 4. Check Breakout on Current Candle (T)
        C_Breakout = current_candle 
        C1_high = C1['high'] # The high of the 9:15-9:16 candle (the breakout level)
        
        # Breakout Condition: Breakout Candle Close > C1 High
        if C_Breakout['close'] <= C1_high:
            logger.debug(f"FR({symbol}): Waiting for close > C1 High ({C1_high:.2f}). Current Close: {C_Breakout['close']:.2f}.")
            return

        # 5. Filter Check (Volume * Price)
        ref_price = C_Breakout['close']
        volume_price = C_Breakout['volume'] * ref_price

        if volume_price <= self.VOLUME_PRICE_THRESHOLD:
            logger.debug(f"FR({symbol}): Failed Volume*Price check ({volume_price:.0f} <= {self.VOLUME_PRICE_THRESHOLD:.0f}).")
            return
            
        # 6. Entry Parameter Calculation 
        
        # SL is Low of the Breakout Candle (C_Breakout) - buffer
        stop_level_raw = C_Breakout['low']
        stop_level = stop_level_raw - (stop_level_raw * STOP_OFFSET_PCT)
        
        # Entry level is High of the Breakout Candle (C_Breakout) + buffer (This is the trigger)
        entry_level_raw = C_Breakout['high']
        entry_level = entry_level_raw + (entry_level_raw * ENTRY_OFFSET_PCT)
        
        # Tentative Target (based on entry_level before execution)
        risk_per_share_prelim = entry_level - stop_level
        target_level_prelim = entry_level + (self.RISK_MULTIPLIER * risk_per_share_prelim) # 2x Risk

        # 7. Create PENDING Trade (Registration) 
        try:
            if not self._check_and_increment_trade_count(symbol):
                return

            with transaction.atomic():
                rec = CashBreakoutTrade.objects.create( 
                    user=self.account.user,
                    account=self.account,
                    symbol=symbol,
                    candle_ts=_parse_candle_ts(C_Breakout.get("ts")),
                    candle_open=C_Breakout['open'],
                    candle_high=C_Breakout['high'],
                    candle_low=C_Breakout['low'],
                    candle_close=C_Breakout['close'],
                    candle_volume=C_Breakout['volume'],
                    entry_level=round(entry_level, 6), # High of C_Breakout + Buffer (The trigger price)
                    stop_level=round(stop_level, 6), # Low of C_Breakout - Buffer
                    target_level=round(target_level_prelim, 6), # Tentative 2R Target
                    volume_price=volume_price,
                    status="PENDING",
                    entry_price=entry_level_raw # Placeholder: Will be updated to Executed Price upon reconcile
                )

                self.pending_trades[symbol] = rec
                redis_client.sadd(self.active_entries_set, symbol) # Lock symbol for entry monitoring
                logger.info(
                    f"FR: REGISTERED PENDING Fall-Rise for {symbol}. Entry Trigger={entry_level:.4f}, SL={stop_level:.4f}."
                )
        except Exception as e:
            self._rollback_trade_count(symbol)
            logger.exception(f"FR: Failed to create PENDING trade for {symbol}: {e}")


    # ------------------- Execution Monitoring -------------------
    
    def _try_enter_pending(self) -> None:
        """Monitors PENDING trades for execution trigger or expiry."""
        if not self.pending_trades: return

        live_ohlc = self._get_live_ohlc()
        to_remove = []
        now = dt.now(IST)

        for symbol, trade in list(self.pending_trades.items()):
            lock_key = f"fr_entry_lock:{symbol}"
            if redis_client.exists(lock_key): continue

            ltp_data = live_ohlc.get(symbol)
            ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

            # 1. --- 6-minute expiry check ---
            if trade.candle_ts:
                expiry_dt = trade.candle_ts + timedelta(minutes=self.MAX_MONITORING_MINUTES)
                if now > expiry_dt:
                    if trade.status == "PENDING":
                        trade.status = "EXPIRED"
                        trade.save()
                        redis_client.srem(self.active_entries_set, symbol) 
                        self._rollback_trade_count(symbol) 
                        logger.info(f"FR: Pending expired for {symbol} (6-minute limit reached).")
                    to_remove.append(symbol)
                    continue

            # 2. Hard Stop / Failure Check (if LTP falls below calculated SL level)
            if ltp < trade.stop_level:
                if trade.status == "PENDING":
                    trade.status = "EXPIRED" 
                    trade.save()
                    redis_client.srem(self.active_entries_set, symbol)
                    self._rollback_trade_count(symbol) 
                    logger.info(f"FR: Pending expired for {symbol} (SL hit before entry).")
                to_remove.append(symbol)
                continue

            # 3. Execution trigger (LTP must break above entry level)
            if ltp > trade.entry_level:
                if not redis_client.set(lock_key, "locked", nx=True, ex=5): continue

                try:
                    quantity = self._calculate_quantity(ltp, trade.stop_level)
                    if quantity <= 0: raise ValueError("Calculated quantity <= 0")

                    order_id = self._place_order_with_retry(trade.symbol, quantity, "BUY")

                    with transaction.atomic():
                        trade.status = "PENDING_ENTRY"
                        trade.quantity = quantity
                        trade.entry_order_id = order_id
                        trade.save()

                    logger.info(f"FR: ENTRY ORDER PLACED (BUY) for {symbol} qty={quantity} order_id={order_id} ltp={ltp:.4f}")

                except Exception as e:
                    logger.exception(f"FR: Entry failed for {symbol}: {e}")
                    self._rollback_trade_count(symbol) 
                    try:
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        redis_client.srem(self.active_entries_set, symbol)
                    except Exception: logger.exception("FR: Could not mark trade failed or clean up.")
                finally:
                    redis_client.delete(lock_key)
                    to_remove.append(symbol)

        for symbol in to_remove:
            self.pending_trades.pop(symbol, None)


    # ------------------- Reconciliation (Updated Target Calculation) -------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        """
        Reconcile PENDING_ENTRY and PENDING_EXIT orders. 
        Crucially, calculates final 1:2 R:R target using the executed entry price (avg_price).
        """
        pending_qs = CashBreakoutTrade.objects.select_for_update().filter(
            account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
        )
        if not pending_qs.exists(): return

        for trade in pending_qs:
            order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
            is_entry = trade.status == "PENDING_ENTRY"

            if not order_id:
                trade.status = "FAILED_ENTRY" if is_entry else "FAILED_EXIT"
                trade.save()
                if is_entry: self._rollback_trade_count(trade.symbol)
                redis_client.srem(self.active_entries_set, trade.symbol)
                if not is_entry: redis_client.srem(self.exiting_trades_set, trade.id)
                logger.warning(f"FR: Missing order_id for trade {trade.id}; marked failed")
                continue

            try:
                time.sleep(RECONCILE_SLEEP_PER_CALL)
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}

                if is_entry:
                    if last_order.get('status') == "COMPLETE" and int(last_order.get("filled_quantity", 0)) > 0:
                        executed_entry_price = float(last_order.get("average_price", 0.0))
                        quantity = int(last_order.get("filled_quantity"))
                        
                        # Calculate NEW target based on EXECUTED PRICE - Stop Level (Low of Breakout Candle)
                        risk_per_share = executed_entry_price - trade.stop_level 
                        dynamic_target_level = executed_entry_price + (self.RISK_MULTIPLIER * risk_per_share)

                        trade.status = "OPEN"
                        trade.entry_price = executed_entry_price # Store final executed price
                        trade.quantity = quantity
                        trade.entry_time = timezone.now()
                        trade.target_level = dynamic_target_level # Store final calculated 2R Target
                        trade.save()

                        self.open_trades[trade.symbol] = trade
                        self.pending_trades.pop(trade.symbol, None)
                        logger.info(f"FR: Entry reconciled to OPEN. Executed @ {executed_entry_price:.4f}. New Tgt: {dynamic_target_level:.4f} (2R)")

                    elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
                        self._rollback_trade_count(trade.symbol)
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        self.pending_trades.pop(trade.symbol, None)
                        redis_client.srem(self.active_entries_set, trade.symbol)

                else:  # PENDING_EXIT
                    if last_order.get('status') == "COMPLETE" and int(last_order.get("filled_quantity", 0)) > 0:
                        trade.status = "CLOSED"
                        trade.exit_price = float(last_order.get("average_price", 0.0))
                        trade.exit_time = timezone.now()
                        pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                        trade.pnl = pnl
                        trade.save()

                        # Update P&L is assumed handled by calling thread or periodic job
                        self.open_trades.pop(trade.symbol, None)
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        redis_client.srem(self.active_entries_set, trade.symbol)

                    elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_set, trade.id)

            except TokenException as e:
                logger.critical(f"FR: TokenException while reconciling: {e}")
                self.running = False
                break
            except Exception as e:
                logger.exception(f"FR: Error reconciling trade {trade.id}: {e}")

    # ------------------- Monitoring & Exits -------------------
    
    def monitor_trades(self) -> None:
        """Monitor all OPEN trades against SL/Target levels."""
        if not self.open_trades: return

        live_ohlc = self._get_live_ohlc()
        now_time = dt.now(IST).time()
        square_off_time = self.account.breakout_end_time 

        if now_time >= square_off_time:
            self.force_square_off("Fall-Rise End Time Reached")
            return

        for symbol, trade in list(self.open_trades.items()):
            if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
                continue
                
            ltp_data = live_ohlc.get(symbol)
            if not ltp_data: continue

            ltp = ltp_data.get("ltp", 0.0)

            # --- Exit Condition 1: Stop Loss Hit (Low of Breakout Candle) ---
            if ltp <= trade.stop_level:
                logger.info(f"FR: Stop loss hit for {symbol} ltp={ltp:.4f} stop={trade.stop_level:.4f}")
                self.exit_trade(trade, ltp, "Breakout Candle Low Hit (1R)")
                continue

            # --- Exit Condition 2: Target Hit (2R from Executed Price) ---
            if ltp >= trade.target_level:
                logger.info(f"FR: Target hit for {symbol} ltp={ltp:.4f} target={trade.target_level:.4f}")
                self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
                continue

    def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
        """Place a market SELL order to exit an open BUY position."""
        if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
            return

        try:
            order_id = self._place_exit_order(trade)
            with transaction.atomic():
                trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
                trade_to_update.status = "PENDING_EXIT"
                trade_to_update.exit_reason = reason
                trade_to_update.exit_order_id = order_id
                trade_to_update.save()
                redis_client.sadd(self.exiting_trades_set, trade_to_update.id)

            logger.info(f"FR: EXIT PLACED for {trade.symbol} reason={reason}, Order ID={order_id}")
        except Exception as e:
            logger.exception(f"FR: Failed to place exit for {trade.symbol}: {e}")

    def force_square_off(self, reason: str) -> None:
        """Attempt to close all OPEN trades."""
        logger.info(f"FR: force_square_off called reason={reason} open_count={len(self.open_trades)}")
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == "OPEN":
                try:
                    self.exit_trade(trade, None, reason)
                    time.sleep(0.1)
                except Exception:
                    logger.exception(f"FR: Failed to square off {symbol}")
        
    # ------------------- Run Loop -------------------
    
    def _subscribe_candles_thread(self) -> None:
        """Thread target that subscribes to candle pubsub channel and calls _process_candle."""
        if not self.running: return
        pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        try:
            pubsub.subscribe(CANDLE_CHANNEL)
            logger.info("FR: Subscribed to %s", CANDLE_CHANNEL)
        except Exception:
            logger.exception("FR: Failed to subscribe to candle channel")
            return

        for msg in pubsub.listen():
            if not self.running: break
            try:
                if not msg or msg.get("type") != "message": continue
                
                raw = msg.get("data")
                if isinstance(raw, bytes): raw = raw.decode("utf-8")
                payload = json.loads(raw)
                
                if isinstance(payload, dict) and 'symbol' in payload:
                    now_time = dt.now(IST).time()
                    if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
                        self._process_candle(payload)
            except Exception:
                logger.exception("FR: Error processing pubsub message")

    def run(self) -> None:
        """Start the client loop."""
        if not self.running: return

        logger.info("FallRiseBreakoutClient: starting for user=%s", self.account.user.username)
        # Assuming Daily reset and DB load occurred in __init__
        threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="fr_candle_sub").start()

        while self.running:
            try:
                now_ts = time.time()
                self.account.refresh_from_db()

                self._try_enter_pending()
                self.monitor_trades()

                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts

                # Note: Assuming the dashboard toggle for the Cash Breakout engine controls this engine too
                if not getattr(self.account, "is_fall_rise_active", True): 
                    logger.warning("FR: Strategy disabled in dashboard. Stopping.")
                    self.running = False

                time.sleep(0.1)

            except Account.DoesNotExist:
                logger.error("FR: Account no longer exists - stopping thread")
                self.running = False
            except Exception as e:
                logger.critical(f"FR: Unhandled error in main loop: {e}", exc_info=True)
                self.running = False

        logger.info("FallRiseBreakoutClient: stopped for user=%s", self.account.user.username)

    def stop(self) -> None:
        """Externally stop the client thread safely."""
        self.running = False