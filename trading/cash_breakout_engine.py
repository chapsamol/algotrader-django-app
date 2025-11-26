"""
CashBreakout Client (Long Buy Engine)

This module contains an improved, well-commented version of the CashBreakout
client used to detect long breakouts based on previous-day-high (PDH) and
manage entries/exits with hard-coded risk-management rules:
  - Target: 1 : 2.5 R
  - Breakeven Trailing Stop Trigger: 1 : 1.25 R (moves stop to entry)
  - Entry monitoring window per detected breakout: 6 minutes

Keep configuration values in Django `settings` and per-account fields when
applicable. The code intentionally mirrors the original behaviour while making
flows and assumptions explicit via docstrings and inline comments.

Notes:
  - Redis is used for short-lived coordination (locks, sets, counters).
  - Database model `CashBreakoutTrade` holds trade lifecycle and reconciliation
    fields (entry/exit order ids, prices, timestamps, statuses).
  - Kite client is obtained via `get_kite(account)` and is wrapped with retries
    for transient failures.

This file is meant to be dropped into the codebase as a 1:1 replacement and
serves as a clearer, documented reference for the same runtime behaviour.
"""

import json
import logging
import threading
import time
from datetime import datetime as dt, timedelta, date, time as dt_time
from math import floor
from typing import Any, Dict, Optional

import pytz
import redis
from django.conf import settings
from django.db import transaction, models
from django.utils import timezone
from kiteconnect.exceptions import TokenException
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_not_exception_type,
)

from trading.models import Account, CashBreakoutTrade
from trading.utils import get_kite, get_redis_connection

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# ---------------------------------------------------------------------------
# Constants / Configuration
# ---------------------------------------------------------------------------
# Redis channels / keys used by the client
CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")

# Entry/stop offsets applied to detected breakout candle extremes. These are
# small percentage buffers to avoid exact-equality edge-cases when comparing
# LTPs against levels.
ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)
STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)

# Maximum allowed candle size (as fraction of price) to avoid using unusually
# large candles for entries.
BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007)

# Hard-coded risk-management parameters for this strategy (by design)
RISK_MULTIPLIER = 2.5  # target = entry + RISK_MULTIPLIER * (entry - stop)
BREAKEVEN_TRIGGER_R = 1.25  # when unrealized reaches 1.25*R, move SL to breakeven
MAX_MONITORING_MINUTES = 6  # expiry window for pending entries

# Reconciliation / Kite API rate control
RECONCILIATION_INTERVAL_SECONDS = 1
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 1.0 / API_CALL_LIMIT_PER_SECOND

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def _get_prev_day_high(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
    """Return previous-day high for `symbol` stored in Redis hash `PREV_DAY_HASH`.

    The data is expected to be a JSON-encoded dict with a numeric "high" key.
    Returns None if the key does not exist or parsing fails.
    """
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            return None
        parsed = json.loads(raw)
        high = parsed.get("high")
        return float(high) if high is not None else None
    except Exception:
        logger.exception("_get_prev_day_high: failed for %s", symbol)
        return None


def _parse_candle_ts(ts_str: Optional[str]) -> dt:
    """Parse ISO-format timestamp (string) into an aware IST datetime.

    If parsing fails or input is falsy, fall back to timezone.now().
    Stored times are always converted to the IST timezone to match trading
    session boundaries and comparisons.
    """
    if not ts_str:
        return timezone.now()

    try:
        parsed = dt.fromisoformat(ts_str)
        if parsed.tzinfo is None:
            return IST.localize(parsed)
        return parsed.astimezone(IST)
    except Exception:
        logger.warning("_parse_candle_ts: cannot parse %r, using now()", ts_str)
        return timezone.now()


# ---------------------------------------------------------------------------
# Main client class
# ---------------------------------------------------------------------------

class CashBreakoutClient:
    """Monitors 1-minute candles and manages breakout trades for a single
    account.

    Responsibilities:
      - Register PENDING trades when a valid breakout candle appears.
      - Monitor live LTP to convert PENDING -> PENDING_ENTRY by placing entry
        orders if LTP crosses the calculated entry level.
      - Reconcile PENDING_ENTRY and PENDING_EXIT order states with Kite.
      - Monitor OPEN trades for breakeven TSL and target/stop exits.

    The class keeps light in-memory mappings (`open_trades`, `pending_trades`)
    for quick iteration and uses Redis sets/keys for short-lived coordination
    across potential multiple process instances.
    """

    # per-account limits and defaults
    MAX_TRADES_PER_STOCK = 2
    DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST daily reset

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()

        # In-memory maps keyed by symbol
        self.open_trades: Dict[str, CashBreakoutTrade] = {}
        self.pending_trades: Dict[str, CashBreakoutTrade] = {}

        # Today's iso-date string is used to construct per-day redis keys
        self.today_str = dt.now(IST).date().isoformat()

        # Redis coordination keys/namespaces for this account
        self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
        self.active_entries_set = f"breakout_active_entries:{self.account.id}"
        self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}"
        self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"
        self.daily_pnl_key = f"cb_daily_realized_pnl:{self.account.id}:{self.today_str}"

        if not redis_client:
            logger.error("CB: Redis unavailable; disabling for account=%s", self.account)
            self.running = False
            return

        # Load any existing DB rows into memory and sync Redis state
        self._load_trades_from_db()
        logger.debug("CB: Initialized client for account=%s", self.account)

    # ------------------- Daily housekeeping -------------------
    def _daily_reset_trades(self) -> None:
        """Perform an idempotent daily reset after DAILY_RESET_TIME.

        Deleting DB rows is destructive but matches the previous implementation.
        A redis flag is used to ensure reset happens only once per target date.
        """
        now_ist = dt.now(IST)
        reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME

        # Some deployments treat early-morning as previous business day; keep
        # the original behaviour by shifting the target date if within the
        # small midnight window.
        target_reset_date = now_ist.date()
        if now_ist.time() < dt_time(0, 30):
            target_reset_date = now_ist.date() - timedelta(days=1)

        reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

        # Use SET NX to ensure only the first process runs the reset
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
                # On failure, remove the reset flag so another attempt can be made.
                logger.critical("CB(%s): Daily reset failed", self.account.user.username, exc_info=True)
                redis_client.delete(reset_flag_key)

    # ------------------- DB/Redis loading -------------------
    def _load_trades_from_db(self) -> None:
        """Load active trades from DB into memory and populate Redis sets.

        Any trade with status in OPEN/PENDING/PENDING_ENTRY/PENDING_EXIT is
        mirrored to in-memory dicts so the runtime loop can operate quickly.
        """
        try:
            active_db = CashBreakoutTrade.objects.filter(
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

            with redis_client.pipeline() as pipe:
                pipe.delete(self.active_entries_set)
                pipe.delete(self.exiting_trades_set)
                if symbols_to_monitor:
                    pipe.sadd(self.active_entries_set, *symbols_to_monitor)
                if exiting_ids:
                    pipe.sadd(self.exiting_trades_set, *exiting_ids)
                pipe.execute()

            logger.info(
                "CB(%s): Loaded %d open trades and %d pending trades from DB.",
                self.account.user.username,
                len(self.open_trades),
                len(self.pending_trades),
            )
        except Exception:
            logger.exception("CB: _load_trades_from_db failed for account %s", self.account)

    def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
        """Return a dict mapping symbol -> number of CLOSED trades for today.

        This is used to enforce a per-symbol daily maximum number of closed
        trades (MAX_TRADES_PER_STOCK).
        """
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        closed_qs = (
            CashBreakoutTrade.objects.filter(account=self.account, status="CLOSED", created_at__gte=today_start)
            .values("symbol")
            .annotate(count=models.Count("symbol"))
        )
        return {item["symbol"]: item["count"] for item in closed_qs}

    def _get_live_ohlc(self) -> Dict[str, Any]:
        """Fetch cached live OHLC dict from Redis. Return empty dict on error.

        The cached structure is expected to be a JSON mapping: symbol -> {ltp, open, high, low, close, ...}
        """
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            return json.loads(raw) if raw else {}
        except Exception:
            logger.exception("CB: Failed to load live OHLC from Redis")
            return {}

    def _get_sectors(self, key: str) -> list:
        """Helper to load sector lists from Redis. Kept defensive to avoid raising.
        """
        try:
            raw = redis_client.get(key)
            return json.loads(raw) if raw else []
        except Exception:
            logger.exception("CB: Failed to load sectors for key %s", key)
            return []

    # ------------------- Redis atomic trade counter -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
           retry=retry_if_not_exception_type(TokenException))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        """Atomically increment the account's daily trade counter in Redis.

        Returns True if increment succeeded (count still <= configured max),
        otherwise False. A Lua script is used to avoid race conditions.
        """
        max_trades_total = getattr(self.account, "breakout_max_total_trades", 9999)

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
            logger.debug("CB: _check_and_increment_trade_count(%s) -> %s", symbol, allowed)
            return allowed
        except redis.exceptions.ConnectionError:
            logger.error("CB: Redis connection error while checking trade count")
            return False

    # ------------------- Quantity calculation -------------------
    def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
        """Calculate a conservative integer quantity such that the worst-case
        loss (entry_price -> sl_price) does not exceed configured per-trade SL amount.
        """
        try:
            max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
        except Exception:
            logger.exception("CB: Invalid breakout_per_trade_sl_amount for account %s", self.account)
            return 0

        risk_per_share = abs(entry_price - sl_price)
        if risk_per_share <= 0.001:
            logger.warning("CB: risk_per_share too small (%.6f), abort qty calc", risk_per_share)
            return 0

        qty = floor(max_loss_amount / risk_per_share)
        qty = max(0, int(qty))
        logger.debug("CB: qty=%d (risk_per_share=%.4f max_loss=%.2f)", qty, risk_per_share, max_loss_amount)
        return qty

    # ------------------- Order placement wrappers -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
           retry=retry_if_not_exception_type(TokenException))
    def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
        """Place an order through kite client with a retry wrapper for transient failures.

        The core defaults match the original client (MIS product, MARKET order).
        Additional kite parameters can be provided via kwargs.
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
        logger.debug("CB: Placing %s order for %s qty=%s", transaction_type, symbol, quantity)
        return self.kite.place_order(**core_kwargs)

    def _place_exit_order(self, trade: CashBreakoutTrade) -> Any:
        """Place a market SELL order to exit a long position represented by `trade`.

        This method intentionally keeps the exit simple and market-based to
        prioritise fast execution at square-off / stop conditions.
        """
        return self._place_order_with_retry(trade.symbol, trade.quantity, "SELL")

    # ------------------- Candle ingestion and PENDING creation -------------------
    def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
        """Process a single completed 1-minute candle payload and register a
        PENDING breakout trade if it passes validation filters.

        Expected payload keys: symbol, open, high, low, close, volume, ts

        The function performs multiple defensive checks to avoid noisy or
        invalid entries (missing PDH, oversized candle, insufficient volume,
        a close that is not higher than open, etc.). When a PENDING trade is
        created it is inserted into the DB and the `active_entries_set` in Redis
        so duplicate monitoring for the same symbol is avoided.
        """
        symbol = candle_payload.get("symbol")
        if not symbol:
            logger.debug("CB: candle missing symbol, skipping")
            return

        # If some other process/thread is already monitoring this symbol, skip
        if redis_client.sismember(self.active_entries_set, symbol):
            logger.debug("CB: %s is already monitored, skipping", symbol)
            return

        # Enforce per-symbol daily closed trade limit
        closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
        if closed_count >= self.MAX_TRADES_PER_STOCK:
            logger.debug("CB: %s skipped - reached max closed trades today (%d)", symbol, closed_count)
            return

        prev_high = _get_prev_day_high(redis_client, symbol)
        if prev_high is None:
            logger.debug("CB: prev day high missing for %s - skipping", symbol)
            return

        # Extract candle fields safely
        try:
            low = float(candle_payload.get("low") or 0.0)
            high = float(candle_payload.get("high") or 0.0)
            vol = int(candle_payload.get("volume") or 0)
            candle_open = float(candle_payload.get("open") or 0.0)
            candle_close = float(candle_payload.get("close") or 0.0)
            candle_ts = _parse_candle_ts(candle_payload.get("ts"))
        except Exception:
            logger.exception("CB: invalid candle payload for %s: %s", symbol, candle_payload)
            return

        # Reference price used for size% and volume*price calculations
        ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)

        # ----------------- Entry validation filters -----------------
        # 1) Bullish candle (close > open)
        if not (candle_close > candle_open):
            return

        # 2) Prev day high must lie between candle low and candle close and
        #    candle_open must be below prev_high (ensures breakout move)
        if not (low < prev_high < candle_close):
            return
        if not (candle_open < prev_high):
            return

        # 3) Candle size must be within allowed bounds to avoid abnormal candles
        size_pct = (high - low) / ref_price if ref_price else 0.0
        if size_pct > BREAKOUT_MAX_CANDLE_PCT:
            return

        # ----------------- Volume / money-power filters -----------------
        money_power_threshold = getattr(self.account, "money_power_threshold", 0)
        money_power_enabled = getattr(self.account, "money_power_filter_enabled", False)
        dyn_vol_enabled = getattr(self.account, "volume_price_accumulation_enabled", False)
        dyn_vol_multiplier = getattr(self.account, "volume_price_accumulation_multiplier", 10000000)

        effective_threshold = getattr(self.account, "breakout_volume_price_threshold", 0)
        if money_power_enabled:
            effective_threshold = max(effective_threshold, money_power_threshold)

        # If dynamic accumulation based on time-of-day is enabled, increase
        # the effective threshold proportionally to the number of minutes
        # elapsed since the configured trading start time.
        if dyn_vol_enabled:
            try:
                now_time = dt.now(IST).time()
                start_time = self.account.trading_start_time
                start_dt_today = dt.combine(dt.now(IST).date(), start_time)
                now_dt_today = dt.combine(dt.now(IST).date(), now_time)
                time_diff_minutes = max(1, int((now_dt_today - start_dt_today).total_seconds() / 60))
                dynamic_threshold = dyn_vol_multiplier * time_diff_minutes
                effective_threshold = max(effective_threshold, dynamic_threshold)
            except Exception:
                # If anything goes wrong with time arithmetic, skip dynamic boost
                logger.debug("CB: dynamic volume threshold calculation failed for %s", symbol)

        volume_price = vol * ref_price
        if volume_price <= effective_threshold:
            logger.debug(
                "CB(%s): Money Power below threshold (vp=%.2f thresh=%.2f)",
                symbol,
                volume_price,
                effective_threshold,
            )
            return

        # ----------------- Compute levels and create PENDING trade --------------
        entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
        stop_level = low - (low * STOP_OFFSET_PCT)
        stop_distance_prelim = entry_level - stop_level
        target_level_prelim = entry_level + (RISK_MULTIPLIER * stop_distance_prelim)

        try:
            with transaction.atomic():
                rec = CashBreakoutTrade.objects.create(
                    user=self.account.user,
                    account=self.account,
                    symbol=symbol,
                    candle_ts=candle_ts,  # used for 6-minute expiry
                    candle_open=candle_open,
                    candle_high=high,
                    candle_low=low,
                    candle_close=candle_close,
                    candle_volume=vol,
                    prev_day_high=prev_high,
                    entry_level=round(entry_level, 6),
                    stop_level=round(stop_level, 6),
                    target_level=round(target_level_prelim, 6),
                    volume_price=volume_price,
                    status="PENDING",
                )

                # Mirror to in-memory map and mark as actively monitored in Redis
                self.pending_trades[symbol] = rec
                redis_client.sadd(self.active_entries_set, symbol)

                logger.info(
                    "CB: Registered PENDING breakout %s (db_id=%s entry=%.4f stop=%.4f)",
                    symbol,
                    rec.id,
                    entry_level,
                    stop_level,
                )
        except Exception:
            logger.exception("CB: Failed to create PENDING trade for %s", symbol)

    # ------------------- Convert pending -> entry when LTP crosses entry ------
    def _try_enter_pending(self) -> None:
        """Attempt to enter any pending trades if live LTP crosses the entry level.

        Each pending trade is monitored for up to MAX_MONITORING_MINUTES (6 by
        default). If expired or LTP falls below the stop level, the pending
        trade is marked EXPIRED and removed from monitoring.
        """
        if not self.pending_trades:
            return

        live_ohlc = self._get_live_ohlc()
        to_remove = []
        now = dt.now(IST)

        for symbol, trade in list(self.pending_trades.items()):
            lock_key = f"{self.entry_lock_key_prefix}:{symbol}"

            # If another process holds the entry lock, skip this symbol for now
            if redis_client.exists(lock_key):
                logger.debug("CB: entry lock exists for %s", symbol)
                continue

            ltp_data = live_ohlc.get(symbol)
            ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

            # 1) 6-minute expiry check based on stored candle timestamp
            if trade.candle_ts:
                expiry_dt = trade.candle_ts + timedelta(minutes=MAX_MONITORING_MINUTES)
                if now > expiry_dt:
                    if trade.status == "PENDING":
                        trade.status = "EXPIRED"
                        trade.save()
                        # remove from the active entries set so new candles can be
                        # registered for the symbol
                        redis_client.srem(self.active_entries_set, symbol)
                        logger.info("CB: Pending expired for %s (expiry=%s)", symbol, expiry_dt)
                    to_remove.append(symbol)
                    continue

            # 2) If LTP falls below SL before entry, expire the pending trade
            if ltp < trade.stop_level:
                if trade.status == "PENDING":
                    trade.status = "EXPIRED"
                    trade.save()
                    redis_client.srem(self.active_entries_set, symbol)
                    logger.info("CB: Pending expired for %s (ltp=%.3f < stop=%.3f)", symbol, ltp, trade.stop_level)
                to_remove.append(symbol)
                continue

            # 3) Entry trigger: LTP crosses above entry level
            if ltp > trade.entry_level:
                # Acquire a very short-lived Redis lock to avoid duplicate entries
                if not redis_client.set(lock_key, "locked", nx=True, ex=5):
                    logger.debug("CB: failed to acquire entry lock for %s", symbol)
                    continue

                try:
                    quantity = self._calculate_quantity(ltp, trade.stop_level)
                    if quantity <= 0:
                        raise ValueError("calculated quantity <= 0")

                    if not self._check_and_increment_trade_count(symbol):
                        raise Exception("global trade limit exceeded")

                    order_id = self._place_order_with_retry(trade.symbol, quantity, "BUY")

                    with transaction.atomic():
                        trade.status = "PENDING_ENTRY"
                        trade.quantity = quantity
                        trade.entry_order_id = order_id
                        trade.save()

                    logger.info("CB: ENTRY ORDER placed for %s qty=%d order_id=%s ltp=%.4f", symbol, quantity, order_id, ltp)

                except Exception:
                    logger.exception("CB: Entry failed for %s", symbol)
                    # Ensure the global counter is rolled back when entry fails
                    self._rollback_trade_count()
                    try:
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        redis_client.srem(self.active_entries_set, symbol)
                    except Exception:
                        logger.exception("CB: cleanup after failed entry for %s", symbol)

                finally:
                    # Release lock and ensure the pending map is updated by removing
                    # the symbol: reconciliation will pick up the PENDING_ENTRY later
                    redis_client.delete(lock_key)
                    to_remove.append(symbol)

        # Remove all processed/expired symbols from pending_trades map
        for symbol in to_remove:
            self.pending_trades.pop(symbol, None)

    def _rollback_trade_count(self) -> None:
        """Decrement the global daily trade count in Redis on aborted entry.

        Best-effort: failure to roll back is logged but not fatal.
        """
        try:
            if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
                redis_client.decr(self.trade_count_key)
                logger.debug("CB: Rolled back trade count for account %s", self.account.id)
        except Exception:
            logger.warning("CB: Failed to rollback trade count", exc_info=True)

    # ------------------- Reconciliation -------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        """Reconcile trades in PENDING_ENTRY or PENDING_EXIT with Kite order history.

        For PENDING_ENTRY: when an entry order completes we update the DB row to
        OPEN and compute the dynamic target based on actual executed entry price.

        For PENDING_EXIT: when an exit order completes we mark trade CLOSED and
        record realized P&L in Redis for daily aggregation.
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
                # Missing order id -> mark as failed and clean up bookkeeping
                trade.status = "FAILED_ENTRY" if is_entry else "FAILED_EXIT"
                trade.save()
                if is_entry:
                    self._rollback_trade_count()
                redis_client.srem(self.active_entries_set, trade.symbol)
                if not is_entry:
                    redis_client.srem(self.exiting_trades_set, trade.id)
                logger.warning("CB: Missing order_id for trade %s; marked failed", trade.id)
                continue

            try:
                # Respect kite API rate limits
                time.sleep(RECONCILE_SLEEP_PER_CALL)
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}

                # ------------------- PENDING_ENTRY handling -------------------
                if is_entry:
                    if last_order.get("status") == "COMPLETE":
                        filled_qty = int(last_order.get("filled_quantity", 0))
                        if filled_qty > 0:
                            executed_entry_price = float(last_order.get("average_price", 0.0))
                            quantity = filled_qty
                            risk_per_share = executed_entry_price - trade.stop_level
                            dynamic_target_level = executed_entry_price + (RISK_MULTIPLIER * risk_per_share)

                            # Transition to OPEN with executed values
                            trade.status = "OPEN"
                            trade.entry_price = executed_entry_price
                            trade.quantity = quantity
                            trade.entry_time = timezone.now()
                            trade.target_level = dynamic_target_level
                            trade.save()

                            # Mirror to in-memory dict for monitoring loop
                            self.open_trades[trade.symbol] = trade
                            self.pending_trades.pop(trade.symbol, None)

                            logger.info("CB: Entry reconciled for %s entry=%.4f qty=%d target=%.4f", trade.symbol, executed_entry_price, quantity, dynamic_target_level)

                    elif last_order.get("status") in ("REJECTED", "CANCELLED", "FAILED"):
                        # Entry failed: rollback counter and mark failed
                        self._rollback_trade_count()
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        self.pending_trades.pop(trade.symbol, None)
                        redis_client.srem(self.active_entries_set, trade.symbol)
                        logger.warning("CB: Entry order for %s failed with status %s", trade.symbol, last_order.get("status"))

                # ------------------- PENDING_EXIT handling -------------------
                else:
                    if last_order.get("status") == "COMPLETE":
                        filled_qty = int(last_order.get("filled_quantity", 0))
                        if filled_qty > 0:
                            trade.status = "CLOSED"
                            trade.exit_price = float(last_order.get("average_price", 0.0))
                            trade.exit_time = timezone.now()
                            pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                            trade.pnl = pnl
                            trade.save()

                            # Add realized pnl to redis aggregate and cleanup
                            redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                            self.open_trades.pop(trade.symbol, None)
                            redis_client.srem(self.exiting_trades_set, trade.id)
                            redis_client.srem(self.active_entries_set, trade.symbol)

                            logger.info("CB: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)

                    elif last_order.get("status") in ("REJECTED", "CANCELLED", "FAILED"):
                        # Exit failed -> revert to OPEN and remove exiting marker
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        logger.warning("CB: Exit order for %s failed; reverting to OPEN", trade.symbol)

            except TokenException:
                # Authentication problem: escalate and stop client so an external
                # process can refresh credentials.
                logger.critical("CB: TokenException while reconciling; stopping client")
                self.running = False
                break
            except Exception:
                logger.exception("CB: Error reconciling trade %s", getattr(trade, "id", "<unknown>"))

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

    def monitor_trades(self) -> None:
        """Monitor all OPEN trades and apply breakeven TSL / target / stop exits.

        The method computes unrealized P&L across open trades and enforces the
        account's configured square-off time. When a trade hits either the
        (moved) stop or target, `exit_trade` is invoked to place an exit order.
        """
        if not self.open_trades:
            return

        live_ohlc = self._get_live_ohlc()
        unrealized_pnl = 0.0

        now_time = dt.now(IST).time()
        square_off_time = self.account.breakout_end_time
        if now_time >= square_off_time:
            logger.info("CB: square-off time reached (now=%s). Forcing square-off.", now_time)
            self.force_square_off("Breakout End Time Reached")
            return

        for symbol, trade in list(self.open_trades.items()):
            # Skip trades that are not OPEN or already have an exit in flight
            if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
                continue

            ltp_data = live_ohlc.get(symbol)
            if not ltp_data:
                continue

            # Refresh DB object so we have the latest stop_level (it may have
            # been moved to breakeven in another process).
            try:
                trade_latest = CashBreakoutTrade.objects.get(id=trade.id)
                self.open_trades[symbol] = trade_latest
                trade = trade_latest
            except CashBreakoutTrade.DoesNotExist:
                logger.warning("CB: trade %s missing from DB during monitor", trade.id)
                self.open_trades.pop(symbol, None)
                continue

            ltp = ltp_data.get("ltp", 0.0)

            if trade.entry_price:
                unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
                risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0
            else:
                risk_per_share = 0.0

            # Breakeven TSL: if price has moved favorably to BREAKEVEN_TRIGGER_R
            # and the stop is still below entry, update the stop to entry price.
            if trade.entry_price and risk_per_share > 0:
                breakeven_trigger_price = trade.entry_price + (BREAKEVEN_TRIGGER_R * risk_per_share)
                if ltp >= breakeven_trigger_price and trade.stop_level < trade.entry_price:
                    new_stop_level = trade.entry_price
                    try:
                        with transaction.atomic():
                            trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
                            if trade_to_update.stop_level < trade_to_update.entry_price:
                                trade_to_update.stop_level = new_stop_level
                                trade_to_update.save(update_fields=["stop_level", "updated_at"]) 
                                # Update in-memory copy for immediate monitoring
                                trade.stop_level = new_stop_level
                                logger.info(
                                    "CB: breakeven triggered for %s; SL moved to entry=%.4f",
                                    symbol,
                                    new_stop_level,
                                )
                    except Exception:
                        logger.exception("CB: failed to move SL to breakeven for %s", symbol)

            # Exit if price touches stop (hard SL or moved breakeven SL)
            if ltp <= trade.stop_level:
                reason = "Hard Stop Loss Hit" if trade.stop_level < trade.entry_price else "Breakeven SL Hit"
                logger.info("CB: %s for %s ltp=%.4f stop=%.4f", reason, symbol, ltp, trade.stop_level)
                self.exit_trade(trade, ltp, reason)
                continue

            # Exit if target is hit
            if ltp >= trade.target_level:
                logger.info("CB: target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
                self.exit_trade(trade, ltp, f"Target Hit ({RISK_MULTIPLIER}R)")
                continue

        # After iterating all open trades, evaluate global P&L constraints
        self._check_pnl_exit_conditions(unrealized_pnl)

    def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
        """Place an exit order for an OPEN trade and mark it PENDING_EXIT.

        This method idempotently checks if an exit is already in progress and
        pushes the exit order via Kite. The DB row is updated transactionally
        and the trade id is added to the `exiting_trades_set` so other
        processes/threads ignore it while the exit is being reconciled.
        """
        if trade.status != "OPEN":
            logger.debug("CB: exit_trade called for non-OPEN trade %s status=%s", trade.id, trade.status)
            return

        if redis_client.sismember(self.exiting_trades_set, trade.id):
            logger.debug("CB: exit already in progress for trade %s", trade.id)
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

            logger.info("CB: EXIT PLACED for %s reason=%s order_id=%s", trade.symbol, reason, order_id)
        except Exception:
            logger.exception("CB: Failed to place exit for %s", trade.symbol)

    def force_square_off(self, reason: str) -> None:
        """Attempt to close all OPEN trades (best-effort)."""
        logger.info("CB: force_square_off invoked reason=%s open_count=%d", reason, len(self.open_trades))
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == "OPEN":
                try:
                    self.exit_trade(trade, None, reason)
                    # small delay to avoid hitting exchange too quickly
                    time.sleep(0.1)
                except Exception:
                    logger.exception("CB: Failed to square-off %s", symbol)

    # ------------------- Redis PubSub listener -------------------
    def _subscribe_candles_thread(self) -> None:
        """Background thread target: subscribes to candle Redis channel and
        dispatches completed candle payloads to _process_candle.

        The pubsub listens continuously while `self.running` is True. Incoming
        messages are expected to be JSON payloads; if they are lists the first
        element is used (compatibility with older producers).
        """
        if not self.running:
            return

        pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        try:
            pubsub.subscribe(CANDLE_CHANNEL)
            logger.info("CB: subscribed to %s", CANDLE_CHANNEL)
        except Exception:
            logger.exception("CB: failed to subscribe to candle channel")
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
                # Only process candles during configured trading window
                if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
                    self._process_candle(payload)
            except Exception:
                logger.exception("CB: error processing pubsub message")

    # ------------------- Main run loop -------------------
    def run(self) -> None:
        """Start the client main loop: daily reset, spawn pubsub thread and loop.

        The loop periodically attempts to convert pending trades, monitor open
        trades and reconcile order states. The loop terminates when
        `self.running` becomes False (external stop or fatal error).
        """
        if not self.running:
            return

        logger.info("CashBreakoutClient: starting for user=%s", self.account.user.username)
        self._daily_reset_trades()
        threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_sub").start()

        while self.running:
            try:
                now_ts = time.time()
                # Reload account fields (dashboard toggles, thresholds, times)
                self.account.refresh_from_db()

                # Attempt entry for pending breakouts
                self._try_enter_pending()
                # Monitor already-open trades for exit conditions
                self.monitor_trades()

                # Periodic reconciliation of pending orders with Kite
                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts

                # If strategy is disabled in dashboard, stop the loop gracefully
                if not getattr(self.account, "is_breakout_cash_active", True):
                    logger.warning("CB: strategy disabled for %s - stopping client", self.account.user.username)
                    self.running = False

                # short sleep to avoid busy-looping
                time.sleep(0.1)

            except Account.DoesNotExist:
                logger.error("CB: Account no longer exists - stopping")
                self.running = False
            except Exception:
                logger.critical("CB: unhandled error in main loop; stopping client", exc_info=True)
                self.running = False

        logger.info("CashBreakoutClient: stopped for user=%s", self.account.user.username)

    def stop(self) -> None:
        """External API to request the client to stop gracefully."""
        self.running = False
