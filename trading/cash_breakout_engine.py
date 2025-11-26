"""
CashBreakout Client (Long Buy Engine) - Commented Version

This file is a commented rewrite of the user's original CashBreakout client.
The logic is preserved; comments have been added to explain the flow,
assumptions, redis usage, trade-state transitions, and risk-management rules.

Notes:
- Risk:Reward target is hardcoded at 1:2.5 (RISK_MULTIPLIER)
- Breakeven trailing stop moves to entry at 1.25R (BREAKEVEN_TRIGGER_R)
- Each pending entry has a 6-minute expiry window (MAX_MONITORING_MINUTES)
- Entry filter uses volume * price only (volume_price check)

Keep unit tests around the DB/redis interactions — they are side-effect heavy.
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
from trading.models import Account, CashBreakoutTrade 
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# ---------------------------------------------------------------------------
# Configuration constants (kept as settings with sensible defaults)
# ---------------------------------------------------------------------------
CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)  # Buffer above high for entry trigger
STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)    # Buffer below low for initial stop loss
BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007)  # 0.7% max candle size

# --- HARDCODED RISK MANAGEMENT PARAMETERS ---
RISK_MULTIPLIER = 2.5             # Target R:R is 1:2.5
BREAKEVEN_TRIGGER_R = 1.25        # TSL moves to entry at 1.25R
MAX_MONITORING_MINUTES = 6        # Max time to wait for entry
# --------------------------------------------

RECONCILIATION_INTERVAL_SECONDS = 3
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND


# ---------------------------------------------------------------------------
# Small helper: fetch previous day high from redis (module-level helper)
# This is intentionally defined at module level and mirrors the class helper.
# It is used by the candle-processing thread before class instances may exist.
# ---------------------------------------------------------------------------
def _get_prev_day_high(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
    """Return the previous day high for `symbol` from Redis (or None).

    The value in Redis is expected to be a JSON object with a numeric 'high' key.
    Any errors are logged and result in returning None so the caller can skip.
    """
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            return None
        parsed = json.loads(raw)
        return float(parsed.get("high")) if parsed.get("high") is not None else None
    except Exception as e:
        logger.exception("_get_prev_day_high: failed to read prev day high for %s: %s", symbol, e)
        return None


# ---------------------------------------------------------------------------
# Main Client Class
# ---------------------------------------------------------------------------
class CashBreakoutClient:
    """Client that monitors 1-minute candles and executes breakout entries/exits.

    Responsibilities:
    - Subscribe to minute-candle pubsub channel (redis) and create PENDING entries.
    - Monitor pending entries for live LTP crossing entry level and place entry orders.
    - Reconcile PENDING_ENTRY and PENDING_EXIT orders against broker order_history.
    - Monitor open positions and manage SL / TSL / Target exits.
    - Enforce daily reset and global P&L-based square-off logic.

    Important data structures (in-memory):
    - open_trades: symbol -> DB trade for OPEN/PENDING_EXIT trades
    - pending_trades: symbol -> DB trade for PENDING/PENDING_ENTRY trades

    Redis sets/keys used (per account):
    - breakout_active_entries:{account_id}  -> set of symbols with PENDING state
    - breakout_exiting_trades:{account_id}  -> set of trade ids currently exiting
    - breakout_trade_count:{account_id}:{date} -> integer daily trade count (atomic)
    """

    MAX_TRADES_PER_STOCK = 2
    DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST daily reset (idempotent)
    RISK_MULTIPLIER = RISK_MULTIPLIER
    BREAKEVEN_TRIGGER_R = BREAKEVEN_TRIGGER_R
    MAX_MONITORING_MINUTES = MAX_MONITORING_MINUTES

    def __init__(self, account: Account):
        """Initialise client for a single Account model instance.

        The constructor prepares runtime Redis keys, loads any existing active DB
        trades into memory, and early-exits if Redis is unavailable.
        """
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()

        # In-memory maps of DB trade rows. Keys are instrument symbols.
        self.open_trades: Dict[str, CashBreakoutTrade] = {}
        self.pending_trades: Dict[str, CashBreakoutTrade] = {}

        # A stable string representing the trading day used in Redis key naming
        self.today_str = dt.now(IST).date().isoformat()

        # Redis key names scoped to this account + day where appropriate
        self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
        self.active_entries_set = f"breakout_active_entries:{self.account.id}"
        self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}"
        self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"
        self.daily_pnl_key = f"cb_daily_realized_pnl:{self.account.id}:{self.today_str}"

        if not redis_client:
            # Redis is essential for coordinated operation across processes.
            logger.error("CashBreakoutClient: Redis is unavailable; disabling client for account=%s", self.account)
            self.running = False
            return

        # Load DB state into in-memory structures and populate redis membership sets.
        self._load_trades_from_db()
        logger.debug("CashBreakoutClient initialized for account %s", self.account)

    # ------------------- Utility methods (Standard Engine Helpers) -------------------

    def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
        """Return a mapping symbol -> closed trades count for today.

        This helps enforce per-symbol trade limits (MAX_TRADES_PER_STOCK).
        Uses DB aggregation which is cheap relative to order placement.
        """
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        closed_qs = CashBreakoutTrade.objects.filter(
            account=self.account, status="CLOSED", created_at__gte=today_start
        ).values("symbol").annotate(count=models.Count("symbol"))
        return {item["symbol"]: item["count"] for item in closed_qs}

    def _load_trades_from_db(self) -> None:
        """Load active trades from DB into local memory and set Redis membership.

        This syncs memory state with any trades that were created by other processes
        so the current client does not re-create entries or attempt duplicate work.
        """
        try:
            active_db = CashBreakoutTrade.objects.filter(
                account=self.account,
                status__in=["OPEN", "PENDING_EXIT", "PENDING", "PENDING_ENTRY"],
            )

            self.open_trades.clear()
            self.pending_trades.clear()
            symbols_to_monitor: List[str] = []
            exiting_ids: List[int] = []

            for trade in active_db:
                symbols_to_monitor.append(trade.symbol)
                if trade.status in ("OPEN", "PENDING_EXIT"):
                    self.open_trades[trade.symbol] = trade
                if trade.status in ("PENDING", "PENDING_ENTRY"):
                    self.pending_trades[trade.symbol] = trade
                if trade.status == "PENDING_EXIT":
                    exiting_ids.append(trade.id)

            # Write membership into redis atomically
            with redis_client.pipeline() as pipe:
                pipe.delete(self.active_entries_set)
                pipe.delete(self.exiting_trades_set)
                if symbols_to_monitor:
                    pipe.sadd(self.active_entries_set, *symbols_to_monitor)
                if exiting_ids:
                    pipe.sadd(self.exiting_trades_set, *exiting_ids)
                pipe.execute()
        except Exception as e:
            logger.exception("CB(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

    def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
        """Compute allowed quantity so that worst-case loss <= per-trade SL amount.

        The account is expected to have field `breakout_per_trade_sl_amount` which
        contains the rupee amount the user is willing to lose per trade. We compute
        qty = floor(max_loss_amount / risk_per_share). If risk_per_share is tiny
        or the account value is missing we return 0 to prevent opening a position.
        """
        try:
            max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
        except Exception:
            return 0

        risk_per_share = abs(entry_price - sl_price)
        if risk_per_share <= 0.001:
            return 0

        qty = floor(max_loss_amount / risk_per_share)
        qty = max(0, int(qty))
        return qty

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
           retry=retry_if_not_exception_type(TokenException))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        """Atomically ensure the global daily trade limit is not exceeded.

        This uses a small Lua script to read+increment the redis counter atomically.
        Why Lua? Redis INCR with a check can risk a race; using a single script keeps
        the check-and-increment atomic across clients.
        """
        max_trades_total = getattr(self.account, "breakout_max_total_trades", 9999)

        lua_script = """
        local total_key = KEYS[1]
        local max_total = tonumber(ARGV[1])
        local total_count = tonumber(redis.call('GET', total_key) or 0)
        if total_count >= max_total then return 0 end
        redis.call('INCR', total_key)
        redis.call('EXPIRE', total_key, 86400)
        return 1
        """
        try:
            allowed = bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))
            return allowed
        except redis.exceptions.ConnectionError:
            # If redis is unreachable treat conservatively and disallow new trades.
            return False

    def _rollback_trade_count(self) -> None:
        """Decrement the global daily trade count in Redis after an aborted entry.

        This function is called when an earlier increment to the global daily counter
        must be undone due to a failure creating a DB row or placing an order.
        """
        try:
            if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
                redis_client.decr(self.trade_count_key)
        except Exception:
            # Silent fail: we're trying to be best-effort to keep the counter accurate.
            pass

    def _get_live_ohlc(self) -> Dict[str, Any]:
        """Fetch the cached live OHLC dictionary from Redis.

        The application expects a single JSON object keyed by symbol with fields like
        {'ltp': float, 'open': float, 'high': float, 'low': float, 'close': float}.
        If reading fails return an empty dict so callers can skip processing.
        """
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            return json.loads(raw) if raw else {}
        except Exception:
            return {}

    def _get_prev_day_high(self, redis_conn: redis.Redis, symbol: str) -> Optional[float]:
        """Class-level helper duplicating the module-level helper.

        Having the helper both at module and instance scope makes testing easier and
        mirrors what earlier versions of the code did. Behaviour: return None on error.
        """
        try:
            raw = redis_conn.hget(PREV_DAY_HASH, symbol)
            if not raw:
                return None
            parsed = json.loads(raw)
            return float(parsed.get("high")) if parsed.get("high") is not None else None
        except Exception:
            return None

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
           retry=retry_if_not_exception_type(TokenException))
    def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
        """Place an order via Kite with retries for transient failures.

        The function wraps broker order placement so callers don't need to handle
        transient network/broker errors. The core kwargs are populated for a
        market MIS order but callers may override via kwargs.
        """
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
        """Place a market SELL order to exit an open BUY position.

        Kept as a small wrapper so exit behaviour can later be extended (e.g. add
        limit or IOC semantics) without touching the monitoring loop.
        """
        return self._place_order_with_retry(trade.symbol, trade.quantity, "SELL")

    # ------------------- Candle processing & entry creation -------------------
    def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
        """Triggered when a completed 1-minute candle message is received.

        This function validates the candle against several filters (directional
        bias, previous day high, size, and a volume*price threshold). On success
        it creates a DB CashBreakoutTrade in PENDING state and registers the symbol
        in redis so other processes will not duplicate the entry.
        """
        symbol = candle_payload.get("symbol")
        if not symbol:
            return

        # If this symbol is already being processed for entry, skip
        if redis_client.sismember(self.active_entries_set, symbol):
            return

        # Respect per-symbol daily trade cap
        if self._get_closed_trades_per_symbol().get(symbol, 0) >= self.MAX_TRADES_PER_STOCK:
            return

        prev_high = self._get_prev_day_high(redis_client, symbol)
        if prev_high is None:
            # We need prev day high to compute breakout references
            return

        try:
            low = float(candle_payload.get("low") or 0.0)
            high = float(candle_payload.get("high") or 0.0)
            vol = int(candle_payload.get("volume") or 0)
            candle_open = float(candle_payload.get("open") or 0.0)
            candle_close = float(candle_payload.get("close") or 0.0)
            candle_ts = _parse_candle_ts(candle_payload.get("ts"))
        except Exception:
            # Any parse error -> skip this candle
            return

        # Reference price used for normalizing candle size and computing volume*price
        ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)

        # --- Entry Filters (Validation) ---
        # 1) Candle must be bullish (close > open)
        if not (candle_close > candle_open):
            return
        # 2) Candle must have crossed above the previous day high: low < prev_high < close
        if not (low < prev_high < candle_close):
            return
        # 3) Candle open must be below prev_high (entry implies breakout within the candle)
        if not (candle_open < prev_high):
            return

        # 4) Filter out unusually large candles which could be bad data or gaps
        size_pct = (high - low) / ref_price if ref_price else 0.0
        if size_pct > BREAKOUT_MAX_CANDLE_PCT:
            return

        # --- FIX: Only check Volume * Price Condition ---
        volume_price = vol * ref_price
        if volume_price <= getattr(self.account, "breakout_volume_price_threshold", 0):
            logger.debug(f"CB({symbol}): Volume-price below threshold (vp={volume_price:.2f}).")
            return

        # --- Prepare pending entry levels ---
        entry_level = high * (1.0 + ENTRY_OFFSET_PCT)  # slight buffer above the candle high
        stop_level = low - (low * STOP_OFFSET_PCT)     # slight buffer below candle low
        stop_distance_prelim = entry_level - stop_level
        target_level_prelim = entry_level + (self.RISK_MULTIPLIER * stop_distance_prelim)

        try:
            # Increment global trade counter atomically before creating DB record.
            if not self._check_and_increment_trade_count(symbol):
                return

            with transaction.atomic():
                rec = CashBreakoutTrade.objects.create(
                    user=self.account.user, account=self.account, symbol=symbol,
                    candle_ts=candle_ts, candle_open=candle_open, candle_high=high,
                    candle_low=low, candle_close=candle_close, candle_volume=vol,
                    prev_day_high=prev_high, entry_level=round(entry_level, 6),
                    stop_level=round(stop_level, 6), target_level=round(target_level_prelim, 6),
                    volume_price=volume_price, status="PENDING",
                )

                # Keep in-memory and mark as active in redis so parallel processes skip it
                self.pending_trades[symbol] = rec
                redis_client.sadd(self.active_entries_set, symbol)
                logger.info("CB: Registered PENDING breakout %s (entry=%.4f stop=%.4f)", symbol, entry_level, stop_level)
        except Exception as e:
            # On any failure we must rollback the earlier increment to the daily counter
            self._rollback_trade_count()
            logger.exception(f"CB: Failed to create PENDING trade for {symbol}: {e}")

    # ------------------- Execution Monitoring -------------------
    def _try_enter_pending(self) -> None:
        """Attempt to enter any PENDING trades if live LTP crosses the entry price.

        For each pending trade:
        - Acquire a short redis lock (to avoid double-entry between processes)
        - Check for 6-minute expiry (configured)
        - Check if SL was hit pre-entry
        - If LTP > entry_level, compute quantity and place a BUY order
        - Move DB row to PENDING_ENTRY and store broker order id
        """
        if not self.pending_trades:
            return
        live_ohlc = self._get_live_ohlc()
        to_remove: List[str] = []
        now = dt.now(IST)

        for symbol, trade in list(self.pending_trades.items()):
            lock_key = f"{self.entry_lock_key_prefix}:{symbol}"

            # Short-circuit if another process is handling this symbol
            if redis_client.exists(lock_key):
                continue

            ltp_data = live_ohlc.get(symbol)
            ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

            # 6-minute expiry check: if the candle has become stale mark PENDING as EXPIRED
            if trade.candle_ts:
                expiry_dt = trade.candle_ts + timedelta(minutes=self.MAX_MONITORING_MINUTES)
                if now > expiry_dt:
                    if trade.status == "PENDING":
                        trade.status = "EXPIRED"
                        trade.save()
                    redis_client.srem(self.active_entries_set, symbol)
                    self._rollback_trade_count()
                    to_remove.append(symbol)
                    continue

            # SL hit before entry -> mark expired and cleanup
            if ltp < trade.stop_level:
                if trade.status == "PENDING":
                    trade.status = "EXPIRED"
                    trade.save()
                redis_client.srem(self.active_entries_set, symbol)
                self._rollback_trade_count()
                to_remove.append(symbol)
                continue

            # Entry trigger: LTP crossed above entry_level
            if ltp > trade.entry_level:
                # Acquire a short-lived lock to prevent duplicate entry attempts
                if not redis_client.set(lock_key, "locked", nx=True, ex=5):
                    continue

                try:
                    # Calculate quantity using the live LTP and stored SL
                    quantity = self._calculate_quantity(ltp, trade.stop_level)
                    if quantity <= 0:
                        raise ValueError("Calculated quantity <= 0")

                    # Re-check global trade counter (an earlier increment might have been rolled back)
                    if not self._check_and_increment_trade_count(symbol):
                        raise Exception("Global trade limit exceeded")

                    # Place market buy order via broker
                    order_id = self._place_order_with_retry(trade.symbol, quantity, "BUY")

                    with transaction.atomic():
                        trade.status = "PENDING_ENTRY"
                        trade.quantity = quantity
                        trade.entry_order_id = order_id
                        trade.save()

                    logger.info("CB: ENTRY ORDER PLACED for %s qty=%d order_id=%s ltp=%.4f", symbol, quantity, order_id, ltp)

                except Exception as e:
                    # Attempt to rollback the daily counter and mark the DB row as failed
                    self._rollback_trade_count()
                    try:
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        redis_client.srem(self.active_entries_set, symbol)
                    except Exception:
                        pass
                finally:
                    # Release lock and schedule removal from pending map so further attempts stop
                    redis_client.delete(lock_key)
                    to_remove.append(symbol)

        # Remove pending symbols we handled/expired
        for symbol in to_remove:
            self.pending_trades.pop(symbol, None)

    # ------------------- Reconciliation -------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        """Reconcile PENDING_ENTRY and PENDING_EXIT orders with broker order history.

        This function runs periodically and ensures DB order state matches broker fills.
        For entry fills we compute the executed entry price and dynamic target (based on
        the actual risk per share). For exit fills we compute realized P&L and mark the
        trade CLOSED.
        """
        pending_qs = CashBreakoutTrade.objects.select_for_update().filter(
            account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
        )
        if not pending_qs.exists():
            return

        for trade in pending_qs:
            order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
            is_entry = trade.status == "PENDING_ENTRY"

            if not order_id:
                # If no order id is present mark as failed and cleanup redis markers
                trade.status = "FAILED_ENTRY" if is_entry else "FAILED_EXIT"
                trade.save()
                if is_entry:
                    self._rollback_trade_count()
                redis_client.srem(self.active_entries_set, trade.symbol)
                if not is_entry:
                    redis_client.srem(self.exiting_trades_set, trade.id)
                continue

            try:
                # Respect API rate limits between calls
                time.sleep(RECONCILE_SLEEP_PER_CALL)
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}

                if is_entry:
                    # Entry reconciliation
                    if last_order.get('status') == "COMPLETE" and int(last_order.get("filled_quantity", 0)) > 0:
                        executed_entry_price = float(last_order.get("average_price", 0.0))
                        quantity = int(last_order.get("filled_quantity"))
                        risk_per_share = executed_entry_price - trade.stop_level
                        dynamic_target_level = executed_entry_price + (self.RISK_MULTIPLIER * risk_per_share)

                        trade.status = "OPEN"
                        trade.entry_price = executed_entry_price
                        trade.quantity = quantity
                        trade.entry_time = timezone.now()
                        trade.target_level = dynamic_target_level
                        trade.save()

                        # Move into open trades map and remove pending markers
                        self.open_trades[trade.symbol] = trade
                        self.pending_trades.pop(trade.symbol, None)
                        redis_client.srem(self.active_entries_set, trade.symbol)

                    elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
                        # Order didn't go through - rollback counters and mark failed
                        self._rollback_trade_count()
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        self.pending_trades.pop(trade.symbol, None)
                        redis_client.srem(self.active_entries_set, trade.symbol)

                else:
                    # Exit reconciliation
                    if last_order.get('status') == "COMPLETE" and int(last_order.get("filled_quantity", 0)) > 0:
                        trade.status = "CLOSED"
                        trade.exit_price = float(last_order.get("average_price", 0.0))
                        trade.exit_time = timezone.now()
                        pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                        trade.pnl = pnl
                        trade.save()

                        # Clean up in-memory and redis state
                        self.open_trades.pop(trade.symbol, None)
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        redis_client.srem(self.active_entries_set, trade.symbol)

                    elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
                        # Exit order failed — revert status to OPEN
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_set, trade.id)

            except TokenException:
                # Broker token issue: stop running so an external watchdog may restart
                self.running = False
                break
            except Exception as e:
                logger.exception(f"CB: Error reconciling trade {trade.id}: {e}")

    # ------------------- Monitoring & Exits -------------------

    def monitor_trades(self) -> None:
        """Monitor all OPEN trades and apply SL/Target/Breakeven TSL logic.

        For each open trade we:
        - Read LTP from cached live OHLC
        - Compute unrealized P&L for global net P&L checks
        - Move SL to breakeven if the breakeven trigger is hit
        - Exit on SL/Target conditions
        """
        if not self.open_trades:
            return
        live_ohlc = self._get_live_ohlc()
        unrealized_pnl = 0.0

        now_time = dt.now(IST).time()
        square_off_time = self.account.breakout_end_time
        # If we have reached the configured square-off time, attempt to close all
        if now_time >= square_off_time:
            self.force_square_off("Breakout End Time Reached")
            return

        for symbol, trade in list(self.open_trades.items()):
            if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
                continue

            try:
                trade.refresh_from_db()
            except Exception:
                # If the DB row vanished or DB error happened, stop tracking this trade in memory
                self.open_trades.pop(symbol, None)
                continue

            ltp_data = live_ohlc.get(symbol)
            if not ltp_data:
                continue
            ltp = ltp_data.get("ltp", 0.0)

            risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0
            if trade.entry_price:
                unrealized_pnl += (ltp - trade.entry_price) * trade.quantity

            # Breakeven TSL Logic: if price has moved to 1.25R, move stop to entry price
            if trade.entry_price and risk_per_share > 0:
                breakeven_trigger_price = trade.entry_price + (self.BREAKEVEN_TRIGGER_R * risk_per_share)

                if ltp >= breakeven_trigger_price and trade.stop_level < trade.entry_price:
                    with transaction.atomic():
                        trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
                        # Update only once — guard by checking current DB stop_level
                        if trade_to_update.stop_level < trade_to_update.entry_price:
                            trade_to_update.stop_level = trade.entry_price
                            trade_to_update.save(update_fields=['stop_level', 'updated_at'])
                            trade.stop_level = trade.entry_price
                            logger.info(f"CB: Breakeven TSL hit for {symbol}. SL moved to Entry.")

            # Exit Condition 1: Hard Stop Loss or Breakeven SL Hit
            if ltp <= trade.stop_level:
                reason = "Hard Stop Loss Hit" if trade.stop_level < trade.entry_price else "Breakeven SL Hit"
                self.exit_trade(trade, ltp, reason)
                continue

            # Exit Condition 2: Target Hit (2.5R)
            if ltp >= trade.target_level:
                self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
                continue

        # After processing every open trade check if global P&L thresholds are breached
        self._check_pnl_exit_conditions(unrealized_pnl)

    def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
        """Place an exit order for an OPEN trade and mark it as PENDING_EXIT.

        This function is idempotent for the same trade: if the trade is already
        PENDING_EXIT or redis indicates the trade is being exited, it returns early.
        """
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
        except Exception as e:
            logger.exception(f"CB: Failed to place exit for {trade.symbol}: {e}")

    def force_square_off(self, reason: str) -> None:
        """Attempt to close all OPEN trades by placing exit orders.

        Used when a global condition (end-of-day, daily loss/profit) triggers a full
        account-wide square-off. The function iterates open_trades and calls exit_trade.
        """
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == "OPEN":
                try:
                    self.exit_trade(trade, None, reason)
                    time.sleep(0.1)
                except Exception:
                    pass

    def _daily_reset_trades(self) -> None:
        """Perform an idempotent daily reset after DAILY_RESET_TIME.

        Deletes DB rows for this account (matching existing behaviour) and clears
        the account-scoped redis keys. A redis "reset done" flag prevents multiple
        processes from performing the destructive delete more than once.
        """
        now_ist = dt.now(IST)
        reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME

        # Preserve the original behaviour that treats very early morning as previous day
        target_reset_date = now_ist.date()
        if now_ist.time() < dt_time(0, 30):
            target_reset_date = now_ist.date() - timedelta(days=1)

        reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

        # Use SET NX so that only the first process runs the reset
        if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
            logger.warning("CB(%s): Performing daily reset for %s", self.account.user.username, target_reset_date)
            try:
                CashBreakoutTrade.objects.filter(account=self.account).delete()
                # Clear redis keys used by this account
                with redis_client.pipeline() as pipe:
                    pipe.delete(self.trade_count_key)
                    pipe.delete(self.limit_reached_key)
                    pipe.delete(self.active_entries_set)
                    pipe.delete(self.exiting_trades_set)
                    pipe.delete(self.daily_pnl_key)
                    for key in redis_client.keys(f"{self.entry_lock_key_prefix}:*"):
                        pipe.delete(key)
                    pipe.execute()

                self.open_trades.clear()
                self.pending_trades.clear()
                logger.info("CB(%s): Daily reset complete.", self.account.user.username)
            except Exception:
                # On failure remove the reset flag so another attempt can be made.
                logger.critical("CB(%s): Daily reset failed", self.account.user.username, exc_info=True)
                redis_client.delete(reset_flag_key)

    # ------------------- Monitoring & exit triggers -------------------
    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        """Check global daily P&L thresholds and initiate square-off if triggered.

        net_pnl = realized_pnl (from redis) + unrealized_pnl passed by caller.
        If net_pnl exceeds profit target or breaches daily stop-loss, call
        `force_square_off` with a descriptive reason.
        """
        if not getattr(self.account, "breakout_pnl_exit_enabled", False):
            return

        try:
            realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        except Exception:
            realized_pnl = 0.0
            logger.exception("CB: could not read daily pnl key")

        net_pnl = realized_pnl + unrealized_pnl
        profit_target = getattr(self.account, "breakout_pnl_profit_target_amount", float("inf"))
        stop_loss = -1 * getattr(self.account, "breakout_pnl_stop_loss_amount", float("inf"))

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = (
                f"Daily Profit Target Reached (\u20B9{profit_target:.2f})"
                if net_pnl >= profit_target
                else f"Daily Stop Loss Reached (\u20B9{-stop_loss:.2f})"
            )
            logger.warning("CB: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
            redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
            self.force_square_off(reason)

    # ------------------- Run Loop -------------------
    def _subscribe_candles_thread(self) -> None:
        """Thread target that subscribes to the candle pubsub channel.

        It listens for messages and passes completed candle payloads to _process_candle.
        Only runs _process_candle during the configured trading window for the account.
        """
        if not self.running:
            return
        pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        try:
            pubsub.subscribe(CANDLE_CHANNEL)
        except Exception:
            return

        for msg in pubsub.listen():
            if not self.running:
                break
            try:
                if not msg or msg.get("type") != "message":
                    continue
                raw = msg.get("data")
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8")
                payload = json.loads(raw)
                if isinstance(payload, dict) and 'symbol' in payload:
                    now_time = dt.now(IST).time()
                    if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
                        self._process_candle(payload)
            except Exception:
                logger.exception("CB: Error processing pubsub message")

    def run(self) -> None:
        """Start the client main loop.

        The run loop performs:
        - an initial daily reset (idempotent)
        - starts the pubsub thread to receive candles
        - periodically tries to enter pending trades and reconcile orders
        - monitors open trades for SL/Target/Breakeven
        """
        if not self.running:
            return
        self._daily_reset_trades()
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

                if not getattr(self.account, "is_breakout_cash_active", True):
                    self.running = False

                time.sleep(0.1)

            except Account.DoesNotExist:
                # Account was removed -> stop the client
                self.running = False
            except Exception:
                # On unexpected errors stop the client so external watchdogs can restart it
                self.running = False

    def stop(self) -> None:
        """Externally stop the client thread safely."""
        self.running = False
