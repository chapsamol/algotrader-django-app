# CashBreakdownClient (Short Selling Engine) - Rewritten with comments
"""
Short-selling variant of CashBreakout "breakdown" engine.
- Mirrors the original logic but for short positions (SELL to open, BUY to close).
- Hardcoded risk parameters: Target = 1:2.5 R, Breakeven trailing SL at 1:1.25 R.
- Each PENDING entry expires after an individual 6-minute window from the candle timestamp.

This file preserves the original structure and behaviour but adds explanatory comments, small type hints
and clearer docstrings so it's easier to maintain.
"""

import json
import time
import logging
import threading
from math import floor
from datetime import datetime as dt, timedelta, date, time as dt_time
from typing import Dict, Optional, Any

import pytz
from django.db import transaction, models
from django.utils import timezone
from django.conf import settings
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
import redis

from kiteconnect.exceptions import TokenException
from trading.models import Account, CashBreakdownTrade
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# ---------------------------------------------------------------------------
# Configuration constants (read from settings where available)
# ---------------------------------------------------------------------------
CANDLE_CHANNEL = getattr(settings, "BREAKDOWN_CANDLE_CHANNEL", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "BREAKDOWN_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKDOWN_PREV_DAY_HASH", "prev_day_ohlc")
ENTRY_OFFSET_PCT = getattr(settings, "BREAKDOWN_ENTRY_OFFSET_PCT", 0.0001)  # buffer below low for trigger
STOP_OFFSET_PCT = getattr(settings, "BREAKDOWN_STOP_OFFSET_PCT", 0.0002)    # buffer above high for initial SL
BREAKDOWN_MAX_CANDLE_PCT = getattr(settings, "BREAKDOWN_MAX_CANDLE_PCT", 0.007)  # discard extremely large candles

# Hardcoded risk parameters (kept in code as requested)
RISK_MULTIPLIER = 2.5            # target = 1 : 2.5
BREAKEVEN_TRIGGER_R = 1.25      # move SL to entry when trade reaches 1.25R
MAX_MONITORING_MINUTES = 6      # pending-entry expiry window (per trade)

RECONCILIATION_INTERVAL_SECONDS = 1
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------

def _get_prev_day_low(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
    """Return prev-day low stored in Redis hash for the given symbol.

    Redis stores a JSON blob per-symbol in PREV_DAY_HASH. If value is missing or
    malformed, return None. Logged errors are safe; callers should treat None
    as 'cannot evaluate entry for this symbol'.
    """
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            return None
        parsed = json.loads(raw)
        low = parsed.get("low")
        return float(low) if low is not None else None
    except Exception as e:
        logger.exception("_get_prev_day_low: failed for %s: %s", symbol, e)
        return None


def _parse_candle_ts(ts_str: Optional[str]) -> dt:
    """Parse an ISO timestamp into a timezone-aware IST datetime.

    If parsing fails or ts_str is falsy, return timezone.now() (IST-aware).
    This ensures downstream code can always perform arithmetic against candle_ts.
    """
    if not ts_str:
        return timezone.now()
    try:
        dt_obj = dt.fromisoformat(ts_str)
        if dt_obj.tzinfo is None:
            return IST.localize(dt_obj)
        return dt_obj.astimezone(IST)
    except Exception:
        logger.warning("_parse_candle_ts: failed to parse '%s', using now()", ts_str)
        return timezone.now()


# ---------------------------------------------------------------------------
# Main client
# ---------------------------------------------------------------------------
class CashBreakdownClient:
    """Monitors 1-minute candles, registers PENDING short entries and manages OPEN trades.

    Behaviour notes (short/sell):
      - Entry is placed by SELL order when LTP falls below an entry level (below candle low).
      - Stop (SL) is above entry (short position loses when price rises).
      - Target is below entry (profit realized when price falls).
      - Per-trade pending entry expires after MAX_MONITORING_MINUTES from the candle timestamp.
    """

    MAX_TRADES_PER_STOCK = 2
    DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST daily reset

    # Keep constants available on the instance as well
    RISK_MULTIPLIER = RISK_MULTIPLIER
    BREAKEVEN_TRIGGER_R = BREAKEVEN_TRIGGER_R
    MAX_MONITORING_MINUTES = MAX_MONITORING_MINUTES

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()

        # In-memory caches to avoid DB hits for every tick
        self.open_trades: Dict[str, CashBreakdownTrade] = {}
        self.pending_trades: Dict[str, CashBreakdownTrade] = {}

        self.today_str = dt.now(IST).date().isoformat()

        # Namespaced Redis keys for this account + day
        self.limit_reached_key = f"breakdown_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"breakdown_trade_count:{self.account.id}:{self.today_str}"
        self.active_entries_set = f"breakdown_active_entries:{self.account.id}"
        self.exiting_trades_set = f"breakdown_exiting_trades:{self.account.id}"
        self.entry_lock_key_prefix = f"cbd_entry_lock:{self.account.id}"
        self.daily_pnl_key = f"cbd_daily_realized_pnl:{self.account.id}:{self.today_str}"

        if not redis_client:
            logger.error("CashBreakdownClient: Redis unavailable; disabling client for account=%s", self.account)
            self.running = False
            return

        # Load any in-flight trades from DB into memory state
        self._load_trades_from_db()
        logger.debug("CashBreakdownClient initialized for account %s", self.account)

    # ------------------- Daily housekeeping -------------------
    def _daily_reset_trades(self) -> None:
        """Reset DB + Redis state once per day after DAILY_RESET_TIME.

        The reset is guarded by a Redis NX key so it runs only once per day.
        """
        now_ist = dt.now(IST)
        reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME

        # When near midnight early-morning calls may want to attribute to previous day
        target_reset_date = now_ist.date()
        if now_ist.time() < dt_time(0, 30):
            target_reset_date = now_ist.date() - timedelta(days=1)

        reset_flag_key = f"cbd_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

        if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
            logger.warning("CBD(%s): Performing daily reset for date=%s", self.account.user.username, target_reset_date)
            try:
                # Clear DB records and associated Redis keys
                CashBreakdownTrade.objects.filter(account=self.account).delete()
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
                logger.info("CBD(%s): Daily reset complete.", self.account.user.username)
            except Exception as e:
                logger.critical("CBD(%s): Daily reset failed: %s", self.account.user.username, e, exc_info=True)
                redis_client.delete(reset_flag_key)

    # ------------------- DB/Redis loading -------------------
    def _load_trades_from_db(self) -> None:
        """Load active trades into memory and reconcile Redis membership sets.

        Only trades with statuses that represent active or in-progress flows are loaded.
        """
        try:
            active_db = CashBreakdownTrade.objects.filter(
                account=self.account,
                status__in=["OPEN", "PENDING_EXIT", "PENDING", "PENDING_ENTRY"],
            )

            self.open_trades.clear()
            self.pending_trades.clear()
            symbols_to_monitor = []
            exiting_ids = []

            for trade in active_db:
                symbols_to_monitor.append(trade.symbol)
                if trade.status in ("OPEN", "PENDING_EXIT"):
                    self.open_trades[trade.symbol] = trade
                if trade.status in ("PENDING", "PENDING_ENTRY"):
                    self.pending_trades[trade.symbol] = trade
                if trade.status == "PENDING_EXIT":
                    exiting_ids.append(trade.id)

            # Ensure Redis membership matches current in-memory state
            with redis_client.pipeline() as pipe:
                pipe.delete(self.active_entries_set)
                pipe.delete(self.exiting_trades_set)
                if symbols_to_monitor:
                    pipe.sadd(self.active_entries_set, *symbols_to_monitor)
                if exiting_ids:
                    pipe.sadd(self.exiting_trades_set, *exiting_ids)
                pipe.execute()

            logger.info("CBD(%s): Loaded %d open trades and %d pending trades from DB.",
                        self.account.user.username, len(self.open_trades), len(self.pending_trades))
        except Exception as e:
            logger.exception("CBD(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

    def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
        """Return count of CLOSED trades per symbol for today (used to limit trades/stock/day)."""
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        closed_qs = CashBreakdownTrade.objects.filter(
            account=self.account, status="CLOSED", created_at__gte=today_start
        ).values("symbol").annotate(count=models.Count("symbol"))
        return {item["symbol"]: item["count"] for item in closed_qs}

    def _get_live_ohlc(self) -> Dict[str, Any]:
        """Return live OHLC dict cached in Redis (or empty dict on failure).

        Expected format in Redis: json.dumps({symbol: {"ltp":..., "open":..., "high":..., ...}})
        """
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            return json.loads(raw) if raw else {}
        except Exception:
            logger.exception("CBD: Failed to get live OHLC from Redis")
            return {}

    # ------------------- Redis atomic trade count check -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
           retry=retry_if_not_exception_type(TokenException))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        """Atomically increment the daily trade counter, ensuring account-level cap is respected.

        Uses a tiny Lua script to avoid race conditions across workers.
        Returns True when increment succeeded and trade is allowed; False otherwise.
        """
        max_trades_total = getattr(self.account, "breakdown_max_total_trades", 9999)

        lua_script = """
        local total_key = KEYS[1]
        local max_total = tonumber(ARGV[1])
        local total_count = tonumber(redis.call('GET', total_key) or 0)
        if total_count >= max_total then
            return 0
        end
        redis.call('INCR', total_key)
        redis.call('EXPIRE', total_key, 86400)
        return 1
        """
        try:
            allowed = bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))
            logger.debug("CBD: _check_and_increment_trade_count for %s -> %s", symbol, allowed)
            return allowed
        except redis.exceptions.ConnectionError as e:
            logger.error("CBD: Redis connection error when checking trade count: %s", e)
            return False

    # ------------------- Quantity calculation -------------------
    def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
        """Calculate number of shares for a short position such that max loss <= account setting.

        For short positions risk per share is (SL - Entry).
        max_loss_amount is stored on the Account as breakdown_per_trade_sl_amount.
        """
        try:
            max_loss_amount = float(self.account.breakdown_per_trade_sl_amount)
        except Exception:
            logger.exception("CBD: Invalid breakdown_per_trade_sl_amount for account %s", self.account)
            return 0

        # For short: SL is above entry price, so risk = sl_price - entry_price
        risk_per_share = abs(sl_price - entry_price)
        if risk_per_share <= 0.001:
            logger.warning("CBD: Risk per share too small (%.6f). Aborting qty calc.", risk_per_share)
            return 0

        qty = floor(max_loss_amount / risk_per_share)
        qty = max(0, int(qty))
        logger.debug("CBD: Calculated qty=%d (risk_per_share=%.6f, max_loss=%.2f)", qty, risk_per_share, max_loss_amount)
        return qty

    # ------------------- Order placement helpers -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
           retry=retry_if_not_exception_type(TokenException))
    def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
        """Wrapper around kite.place_order that retries on transient failures.

        Uses MARKET orders and MIS product by default (mirrors original behaviour).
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
        logger.debug("CBD: Placing %s order for %s qty=%s", transaction_type, symbol, quantity)
        return self.kite.place_order(**core_kwargs)

    def _place_exit_order(self, trade: CashBreakdownTrade) -> Any:
        """Place a BUY order to close a short (SELL) position.

        Separated into its own function to keep intent explicit and to allow retries via
        the wrapper above when needed.
        """
        return self._place_order_with_retry(trade.symbol, trade.quantity, "BUY")

    # ------------------- Candle processing & entry creation -------------------
    def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
        """Process an incoming 1-minute candle and register a PENDING short entry when filters pass.

        This routine is defensive: malformed payloads or missing prev-day-low cause an early return.
        If a pending trade is created it is stored in DB and the symbol is added to active_entries_set
        (so subsequent candles for the same symbol are ignored until the pending expires or completes).
        """
        symbol = candle_payload.get("symbol")
        if not symbol:
            logger.debug("CBD: Received candle without symbol, ignoring")
            return

        # If we already have this symbol actively monitored - skip registering another pending
        if redis_client.sismember(self.active_entries_set, symbol):
            logger.debug("CBD: %s is already actively monitored. Skipping candle.", symbol)
            return

        # Respect per-day per-symbol trade cap
        closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
        if closed_count >= self.MAX_TRADES_PER_STOCK:
            logger.debug("CBD: %s skipped - reached max closed trades for today (%d)", symbol, closed_count)
            return

        prev_low = _get_prev_day_low(redis_client, symbol)
        if prev_low is None:
            logger.debug("CBD: prev day low missing for %s - skipping", symbol)
            return

        # Extract candle fields defensively
        try:
            low = float(candle_payload.get("low") or 0.0)
            high = float(candle_payload.get("high") or 0.0)
            vol = int(candle_payload.get("volume") or 0)
            candle_open = float(candle_payload.get("open") or 0.0)
            candle_close = float(candle_payload.get("close") or 0.0)
            candle_ts = _parse_candle_ts(candle_payload.get("ts"))
        except Exception:
            logger.exception("CBD: Invalid candle payload for %s: %s", symbol, candle_payload)
            return

        # Reference price used for size percentage checks
        ref_price = candle_close if candle_close > 0 else (low if low > 0 else 1.0)

        # ------------------ ENTRY FILTERS (Short logic) ------------------
        # 1) Candle must be red (close < open)
        if not (candle_close < candle_open):
            return

        # 2) Candle must open above prev_low and close below prev_low (breakdown through prev low)
        if not (candle_open > prev_low > candle_close):
            return

        # 3) Candle low must be strictly below prev_low
        if not (low < prev_low):
            return

        # 4) Discard huge candles (protects against data glitches)
        size_pct = (high - low) / ref_price if ref_price else 0.0
        if size_pct > BREAKDOWN_MAX_CANDLE_PCT:
            return

        # ------------------ Volume / money power filters ------------------
        money_power_threshold = getattr(self.account, "money_power_threshold", 0)
        money_power_enabled = getattr(self.account, "money_power_filter_enabled", False)
        dyn_vol_enabled = getattr(self.account, "volume_price_accumulation_enabled", False)
        dyn_vol_multiplier = getattr(self.account, "volume_price_accumulation_multiplier", 10000000)

        effective_threshold = getattr(self.account, "breakdown_volume_price_threshold", 0)

        # Optionally grow threshold with elapsed minutes since trading start (dynamic accumulation)
        if dyn_vol_enabled:
            now_time = dt.now(IST).time()
            start_time = self.account.trading_start_time
            time_diff_minutes = 0
            try:
                start_dt_today = dt.combine(dt.now(IST).date(), start_time)
                now_dt_today = dt.combine(dt.now(IST).date(), now_time)
                time_diff_minutes = max(1, int((now_dt_today - start_dt_today).total_seconds() / 60))
            except Exception:
                # If account trading start time is malformed, ignore dynamic growth
                pass

            if time_diff_minutes > 0:
                dynamic_threshold = dyn_vol_multiplier * time_diff_minutes
                effective_threshold = max(effective_threshold, dynamic_threshold)

        if money_power_enabled:
            effective_threshold = max(effective_threshold, money_power_threshold)

        volume_price = vol * ref_price
        if volume_price <= effective_threshold:
            logger.debug("CBD(%s): Money Power below effective threshold (vp=%.2f, thresh=%.2f).", symbol, volume_price, effective_threshold)
            return

        # ------------------ Build PENDING trade parameters ------------------
        entry_level = low * (1.0 - ENTRY_OFFSET_PCT)  # enter slightly below candle low
        stop_level = high + (high * STOP_OFFSET_PCT)  # stop slightly above candle high

        # For short, risk is (SL - Entry)
        stop_distance_prelim = stop_level - entry_level
        target_level_prelim = entry_level - (self.RISK_MULTIPLIER * stop_distance_prelim)

        # Persist PENDING trade to DB and memory
        try:
            with transaction.atomic():
                rec = CashBreakdownTrade.objects.create(
                    user=self.account.user,
                    account=self.account,
                    symbol=symbol,
                    candle_ts=candle_ts,  # used later to compute per-trade expiry
                    candle_open=candle_open,
                    candle_high=high,
                    candle_low=low,
                    candle_close=candle_close,
                    candle_volume=vol,
                    prev_day_low=prev_low,
                    entry_level=round(entry_level, 6),
                    stop_level=round(stop_level, 6),
                    target_level=round(target_level_prelim, 6),
                    volume_price=volume_price,
                    status="PENDING",
                )

                self.pending_trades[symbol] = rec
                redis_client.sadd(self.active_entries_set, symbol)
                logger.info("CBD: Registered PENDING breakdown %s (id=%s, entry=%.6f stop=%.6f target=%.6f)",
                            symbol, rec.id, entry_level, stop_level, target_level_prelim)
        except Exception as e:
            logger.exception("CBD: Failed to create PENDING trade for %s: %s", symbol, e)

    # ------------------- Attempt entry when LTP crosses entry level -------------------
    def _try_enter_pending(self) -> None:
        """Loop through pending trades and attempt to execute entry when live LTP breaches entry level.

        Important: enforces a per-trade expiry window (MAX_MONITORING_MINUTES) starting from the recorded
        candle_ts. If trade expires or LTP goes above SL before entry, the PENDING is marked EXPIRED so
        new candles for the symbol can be processed.
        """
        if not self.pending_trades:
            return

        live_ohlc = self._get_live_ohlc()
        to_remove = []
        now = dt.now(IST)

        for symbol, trade in list(self.pending_trades.items()):
            lock_key = f"{self.entry_lock_key_prefix}:{symbol}"

            # If another worker/process is handling entry for this symbol, skip
            if redis_client.exists(lock_key):
                logger.debug("CBD: Entry lock exists for %s, skipping this loop.", symbol)
                continue

            ltp_data = live_ohlc.get(symbol)
            ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

            # ------------------ Expiry check (6-minute per trade) ------------------
            if trade.candle_ts:
                expiry_dt = trade.candle_ts + timedelta(minutes=self.MAX_MONITORING_MINUTES)
                if now > expiry_dt:
                    if trade.status == "PENDING":
                        trade.status = "EXPIRED"
                        trade.save()
                        # Remove symbol from active set so future candles can register
                        redis_client.srem(self.active_entries_set, symbol)
                        logger.info("CBD: Pending expired for %s (6-minute limit reached at %s).", symbol, expiry_dt)
                    to_remove.append(symbol)
                    continue

            # If LTP has already moved above stop - the setup invalidated
            if ltp > trade.stop_level:
                if trade.status == "PENDING":
                    trade.status = "EXPIRED"
                    trade.save()
                    redis_client.srem(self.active_entries_set, symbol)
                    logger.info("CBD: Pending expired for %s (ltp=%.3f rose above stop=%.3f)", symbol, ltp, trade.stop_level)
                to_remove.append(symbol)
                continue

            # If live price crosses below entry -> attempt to place SELL to open short
            if ltp < trade.entry_level:
                # Acquire ephemeral lock to avoid duplicate entry attempts from multiple processes
                if not redis_client.set(lock_key, "locked", nx=True, ex=5):
                    logger.debug("CBD: Failed to acquire entry lock for %s", symbol)
                    continue

                try:
                    quantity = self._calculate_quantity(ltp, trade.stop_level)
                    if quantity <= 0:
                        raise ValueError("Calculated quantity <= 0")

                    if not self._check_and_increment_trade_count(symbol):
                        raise Exception("Global trade limit exceeded")

                    # Place SELL order (to go short)
                    order_id = self._place_order_with_retry(trade.symbol, quantity, "SELL")

                    with transaction.atomic():
                        trade.status = "PENDING_ENTRY"
                        trade.quantity = quantity
                        trade.entry_order_id = order_id
                        trade.save()

                    logger.info("CBD: ENTRY SELL ORDER PLACED for %s qty=%d order_id=%s ltp=%.6f",
                                symbol, quantity, order_id, ltp)

                except Exception as e:
                    # Any failure should roll back the incremented trade counter and mark trade appropriately
                    logger.exception("CBD: Entry failed for %s: %s", symbol, e)
                    self._rollback_trade_count()
                    try:
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        redis_client.srem(self.active_entries_set, symbol)
                    except Exception:
                        logger.exception("CBD: Could not mark trade failed or clean up for %s", symbol)

                finally:
                    # Release ephemeral lock and remove pending from memory (DB status is authoritative)
                    redis_client.delete(lock_key)
                    to_remove.append(symbol)

        for symbol in to_remove:
            self.pending_trades.pop(symbol, None)

    def _rollback_trade_count(self) -> None:
        """Decrement the global daily trade counter in Redis when an attempted entry is aborted."""
        try:
            if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
                redis_client.decr(self.trade_count_key)
                logger.debug("CBD: Rolled back trade count for account %s", self.account.id)
        except Exception as e:
            logger.warning("CBD: Failed to rollback trade count: %s", e)

    # ------------------- Reconciliation -------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        """Reconcile PENDING_ENTRY / PENDING_EXIT orders using Kite's order history.

        Runs under a DB transaction to avoid concurrent updates. If an entry order
        completes we transition PENDING_ENTRY -> OPEN; if an exit completes -> CLOSED.
        """
        pending_qs = CashBreakdownTrade.objects.select_for_update().filter(
            account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
        )
        if not pending_qs.exists():
            return

        for trade in pending_qs:
            order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
            is_entry = trade.status == "PENDING_ENTRY"

            if not order_id:
                trade.status = "FAILED_ENTRY" if is_entry else "FAILED_EXIT"
                trade.save()
                if is_entry:
                    self._rollback_trade_count()
                redis_client.srem(self.active_entries_set, trade.symbol)
                if not is_entry:
                    redis_client.srem(self.exiting_trades_set, trade.id)
                logger.warning("CBD: Missing order_id for trade %s; marked failed", trade.id)
                continue

            try:
                # Respect API rate-limits
                time.sleep(RECONCILE_SLEEP_PER_CALL)
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}

                if is_entry:
                    # Entry flow: if completed -> set OPEN and store executed entry price
                    if last_order.get('status') == "COMPLETE":
                        filled_qty = int(last_order.get("filled_quantity", 0))
                        if filled_qty > 0:
                            executed_entry_price = float(last_order.get("average_price", 0.0))
                            quantity = filled_qty

                            # Recompute dynamic target using actual entry price and risk multiplier
                            risk_per_share = trade.stop_level - executed_entry_price
                            dynamic_target_level = executed_entry_price - (self.RISK_MULTIPLIER * risk_per_share)

                            trade.status = "OPEN"
                            trade.entry_price = executed_entry_price
                            trade.quantity = quantity
                            trade.entry_time = timezone.now()
                            trade.target_level = dynamic_target_level
                            trade.save()

                            self.open_trades[trade.symbol] = trade
                            self.pending_trades.pop(trade.symbol, None)

                            logger.info("CBD: Entry reconciled for %s entry=%.6f qty=%d target=%.6f",
                                        trade.symbol, executed_entry_price, quantity, dynamic_target_level)

                    elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
                        # Entry never executed — roll back and clear pending
                        self._rollback_trade_count()
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        self.pending_trades.pop(trade.symbol, None)
                        redis_client.srem(self.active_entries_set, trade.symbol)
                        logger.warning("CBD: Entry order for %s failed with status %s", trade.symbol, last_order.get('status'))

                else:
                    # Exit flow: if completed -> mark CLOSED and compute PnL
                    if last_order.get('status') == "COMPLETE":
                        filled_qty = int(last_order.get("filled_quantity", 0))
                        if filled_qty > 0:
                            trade.status = "CLOSED"
                            trade.exit_price = float(last_order.get("average_price", 0.0))
                            trade.exit_time = timezone.now()

                            # PnL for short: entry - exit
                            pnl = (trade.entry_price - trade.exit_price) * trade.quantity
                            trade.pnl = pnl
                            trade.save()

                            redis_client.incrbyfloat(self.daily_pnl_key, pnl)

                            self.open_trades.pop(trade.symbol, None)
                            redis_client.srem(self.exiting_trades_set, trade.id)
                            redis_client.srem(self.active_entries_set, trade.symbol)

                            logger.info("CBD: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)

                    elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
                        # Exit attempt failed: revert to OPEN so monitoring continues
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        logger.warning("CBD: Exit order for %s failed; reverting to OPEN", trade.symbol)

            except TokenException as e:
                # Token issues are fatal for the client: stop processing to allow reauth flows to occur
                logger.critical("CBD: TokenException while reconciling: %s", e)
                self.running = False
                break
            except Exception as e:
                logger.exception("CBD: Error reconciling trade %s: %s", trade.id, e)

    # ------------------- Monitoring & Exits -------------------
    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        """Check aggregate PnL (realized + unrealized) and force square-off on targets.

        Uses account-configured profit/stop amounts when breakdown_pnl_exit_enabled is True.
        """
        if not getattr(self.account, "breakdown_pnl_exit_enabled", False):
            return

        try:
            realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        except Exception:
            realized_pnl = 0.0
            logger.exception("CBD: Could not read daily pnl key")

        net_pnl = realized_pnl + unrealized_pnl
        profit_target = getattr(self.account, "breakdown_pnl_profit_target_amount", float("inf"))
        stop_loss = -1 * getattr(self.account, "breakdown_pnl_stop_loss_amount", float("inf"))

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = (f"Daily Profit Target Reached (\u20B9{profit_target:.2f})" if net_pnl >= profit_target
                      else f"Daily Stop Loss Reached (\u20B9{-stop_loss:.2f})")
            logger.warning("CBD: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
            redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
            self.force_square_off(reason)

    def monitor_trades(self) -> None:
        """Monitor all OPEN trades and enforce SL / Target / Breakeven TSL logic.

        This routine computes unrealized PnL across open trades (for aggregate PnL checks) and
        iterates through each open trade to decide exits.
        """
        if not self.open_trades:
            return

        live_ohlc = self._get_live_ohlc()
        unrealized_pnl = 0.0

        now_time = dt.now(IST).time()
        square_off_time = self.account.breakdown_end_time
        if now_time >= square_off_time:
            logger.info("CBD: Square-off time reached (now=%s). Triggering force square-off.", now_time)
            self.force_square_off("Breakdown End Time Reached")
            return

        for symbol, trade in list(self.open_trades.items()):
            if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
                continue

            ltp_data = live_ohlc.get(symbol)
            if not ltp_data:
                continue

            # Refresh DB object to pick up any external updates
            try:
                trade_latest = CashBreakdownTrade.objects.get(id=trade.id)
                self.open_trades[symbol] = trade_latest
                trade = trade_latest
            except CashBreakdownTrade.DoesNotExist:
                logger.warning("CBD: Trade %s disappeared from DB during monitoring.", trade.id)
                self.open_trades.pop(symbol, None)
                continue

            ltp = ltp_data.get("ltp", 0.0)

            if trade.entry_price:
                # Unrealized PnL for short: entry_price - LTP
                unrealized_pnl += (trade.entry_price - ltp) * trade.quantity
                risk_per_share = trade.stop_level - trade.entry_price if trade.entry_price else 0.0
            else:
                risk_per_share = 0.0

            # ------------------ Breakeven trailing SL logic ------------------
            if trade.entry_price and risk_per_share > 0:
                breakeven_trigger_price = trade.entry_price - (self.BREAKEVEN_TRIGGER_R * risk_per_share)
                # If price has fallen enough (profit >= BREAKEVEN_TRIGGER_R), move SL to entry
                if ltp <= breakeven_trigger_price and trade.stop_level > trade.entry_price:
                    new_stop_level = trade.entry_price
                    with transaction.atomic():
                        trade_to_update = CashBreakdownTrade.objects.select_for_update().get(id=trade.id)
                        if trade_to_update.stop_level > trade_to_update.entry_price:
                            trade_to_update.stop_level = new_stop_level
                            trade_to_update.save(update_fields=['stop_level', 'updated_at'])
                            trade.stop_level = new_stop_level
                            logger.info("CBD: Breakeven Trigger (%.2fR) Hit for %s. SL moved to Entry (%.6f).",
                                        self.BREAKEVEN_TRIGGER_R, symbol, new_stop_level)

            # ------------------ Exit Condition: Stop Loss Hit ------------------
            if ltp >= trade.stop_level:
                reason = "Hard Stop Loss Hit" if trade.stop_level > trade.entry_price else "Breakeven SL Hit"
                logger.info("CBD: %s for %s ltp=%.6f stop=%.6f", reason, symbol, ltp, trade.stop_level)
                self.exit_trade(trade, ltp, reason)
                continue

            # ------------------ Exit Condition: Target Hit ------------------
            if ltp <= trade.target_level:
                logger.info("CBD: Target hit for %s ltp=%.6f target=%.6f", symbol, ltp, trade.target_level)
                self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
                continue

        # After checking all trades, enforce aggregate PnL rules if configured
        self._check_pnl_exit_conditions(unrealized_pnl)

    def exit_trade(self, trade: CashBreakdownTrade, ltp: Optional[float], reason: str) -> None:
        """Initiate an exit for an OPEN short trade by placing a BUY order.

        This moves the trade to PENDING_EXIT and records the exit order id in DB.
        """
        if trade.status != "OPEN":
            logger.debug("CBD: exit_trade called for non-OPEN trade %s (status=%s)", trade.id, trade.status)
            return

        if redis_client.sismember(self.exiting_trades_set, trade.id):
            logger.debug("CBD: exit already in progress for trade %s", trade.id)
            return

        try:
            order_id = self._place_exit_order(trade)
            with transaction.atomic():
                trade_to_update = CashBreakdownTrade.objects.select_for_update().get(id=trade.id)
                trade_to_update.status = "PENDING_EXIT"
                trade_to_update.exit_reason = reason
                trade_to_update.exit_order_id = order_id
                trade_to_update.save()
                redis_client.sadd(self.exiting_trades_set, trade_to_update.id)

            logger.info("CBD: EXIT PLACED (BUY) for %s reason=%s order_id=%s", trade.symbol, reason, order_id)
        except Exception as e:
            logger.exception("CBD: Failed to place exit for %s: %s", trade.symbol, e)

    def force_square_off(self, reason: str) -> None:
        """Attempt to close all OPEN trades by placing exit BUY orders.

        This is used for daily square-off, PnL limits or strategy disable events.
        """
        logger.info("CBD: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == "OPEN":
                try:
                    self.exit_trade(trade, None, reason)
                    time.sleep(0.1)
                except Exception:
                    logger.exception("CBD: Failed to square off %s", symbol)

    # ------------------- Redis PubSub listener -------------------
    def _subscribe_candles_thread(self) -> None:
        """Background thread that listens to Redis PUB/SUB candle channel and processes messages.

        Only invokes _process_candle when current time is inside the configured trading window.
        """
        if not self.running:
            return
        pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        try:
            pubsub.subscribe(CANDLE_CHANNEL)
            logger.info("CBD: Subscribed to %s", CANDLE_CHANNEL)
        except Exception:
            logger.exception("CBD: Failed to subscribe to candle channel")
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
                if isinstance(payload, list) and payload:
                    payload = payload[0]

                now_time = dt.now(IST).time()
                if now_time >= self.account.breakdown_start_time and now_time <= self.account.breakdown_end_time:
                    self._process_candle(payload)
            except Exception:
                logger.exception("CBD: Error processing pubsub message")

    # ------------------- Main run loop -------------------
    def run(self) -> None:
        """Start the client: spawn subscription thread and run the periodic loops.

        Main responsibilities in the loop:
          - Try entering pending trades based on live LTP
          - Monitor OPEN trades for exits and breakeven TSL
          - Periodically reconcile pending orders with Kite
        """
        if not self.running:
            return

        logger.info("CashBreakdownClient: starting for user=%s", self.account.user.username)
        self._daily_reset_trades()
        threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cbd_candle_sub").start()

        while self.running:
            try:
                now_ts = time.time()
                self.account.refresh_from_db()

                self._try_enter_pending()
                self.monitor_trades()

                # Periodic reconciliation to catch order fills
                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts

                # Stop client if disabled from dashboard
                if not getattr(self.account, "is_breakdown_cash_active", True):
                    logger.warning("CBD: Strategy disabled in dashboard for %s - stopping", self.account.user.username)
                    self.running = False

                time.sleep(0.1)

            except Account.DoesNotExist:
                logger.error("CBD: Account no longer exists - stopping thread")
                self.running = False
            except Exception as e:
                logger.critical("CBD: Unhandled error in main loop: %s", e, exc_info=True)
                self.running = False

        logger.info("CashBreakdownClient: stopped for user=%s", self.account.user.username)

    def stop(self) -> None:
        """Externally stop the client thread safely."""
        self.running = False
