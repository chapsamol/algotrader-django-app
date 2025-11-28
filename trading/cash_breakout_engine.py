"""
CashBreakout Client (Long Buy Engine) - Rewritten & Commented
(Includes FIX: Robust Order ID retrieval fallback to prevent GeneralException.)
"""

import json
import logging
import threading
import time
from math import floor
from datetime import datetime as dt, timedelta, date, time as dt_time
from typing import Dict, Optional, Any, List

import pytz
import redis
from django.db import transaction, models
from django.utils import timezone
from django.conf import settings
from tenacity import retry, stop_after_attempt, wait_fixed, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, OrderException

from trading.models import Account, CashBreakoutTrade
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# ---------------------------------------------------------------------------
# Configuration constants (override with Django settings if required)
# ---------------------------------------------------------------------------
CANDLE_STREAM_KEY = getattr(settings, "BREAKOUT_CANDLE_STREAM_KEY", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)
STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)
BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007)
TICK_SIZE = getattr(settings, "BREAKOUT_TICK_SIZE", 0.05)

# Risk / timing defaults
RISK_MULTIPLIER = getattr(settings, "BREAKOUT_RISK_MULTIPLIER", 2.5)
BREAKEVEN_TRIGGER_R = getattr(settings, "BREAKOUT_BREAKEVEN_TRIGGER_R", 1.25)
MAX_MONITORING_MINUTES = getattr(settings, "BREAKOUT_MAX_MONITORING_MINUTES", 6)

RECONCILIATION_INTERVAL_SECONDS = getattr(settings, "BREAKOUT_RECONCILE_INTERVAL_S", 0.2)
ACCOUNT_REFRESH_INTERVAL_SECONDS = getattr(settings, "BREAKOUT_ACCOUNT_REFRESH_S", 60)
MAIN_LOOP_SLEEP = getattr(settings, "BREAKOUT_MAIN_LOOP_SLEEP_S", 0.05)

# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------

def round_price_to_tick(price: float, tick_size: float = TICK_SIZE) -> float:
    """Round price to nearest tick size with safe handling."""
    try:
        if tick_size <= 0:
            return round(price, 2)
        ticks = round(price / tick_size)
        return round(ticks * tick_size, 2)
    except Exception:
        return round(price, 2)


def _default_json_serializer(obj):
    if isinstance(obj, (date, dt)):
        return obj.isoformat()
    return str(obj)


def _parse_candle_ts(ts_str: Optional[str]) -> dt:
    """Converts ISO timestamp (or None) to IST timezone-aware datetime."""
    if not ts_str:
        return timezone.now()
    try:
        dt_obj = dt.fromisoformat(ts_str)
        if dt_obj.tzinfo is None:
            return IST.localize(dt_obj)
        return dt_obj.astimezone(IST)
    except Exception:
        return timezone.now()


@retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05),
       retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
def _get_batch_order_statuses(kite, order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Fetch all orders once and map by order_id for the requested list."""
    if not order_ids:
        return {}

    all_orders = {}
    try:
        fetched = kite.orders()
        for o in fetched:
            if o and o.get("order_id"):
                all_orders[str(o["order_id"])] = o
        return {oid: all_orders.get(oid) for oid in order_ids if oid and all_orders.get(oid)}
    except TokenException:
        raise
    except Exception as e:
        logger.exception("CB: failed to fetch orders batch: %s", e)
        return {}


def _get_prev_day_high(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
    """Read previous day OHLC from Redis and return the high."""
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            return None
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        parsed = json.loads(raw)
        return float(parsed.get("high")) if parsed.get("high") is not None else None
    except Exception:
        logger.exception("CB: _get_prev_day_high failed for %s", symbol)
        return None


# ---------------------------------------------------------------------------
# CashBreakoutClient
# ---------------------------------------------------------------------------
class CashBreakoutClient:
    """Long breakout client that listens to 1m candle stream and manages trades."""

    MAX_TRADES_PER_STOCK = getattr(settings, "BREAKOUT_MAX_TRADES_PER_STOCK", 2)
    DAILY_RESET_TIME = dt_time(20, 0, 0)

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()
        self.last_account_refresh_time = 0.0

        # in-memory state
        self.open_trades: Dict[str, CashBreakoutTrade] = {}
        self.pending_trades: Dict[str, CashBreakoutTrade] = {}
        self.today_str = dt.now(IST).date().isoformat()
        self.last_stream_id = "0"

        # Redis keys scoped by account and date
        self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
        self.active_entries_set = f"breakout_active_entries:{self.account.id}"
        self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}"
        self.CB_PENDING_HASH = f"cb_pending_trades:{self.account.id}"

        if not redis_client:
            logger.error("CB(%s): Redis unavailable; client disabled", getattr(self.account, "id", "unknown"))
            self.running = False
            return

        # load active trades from DB into memory and reconcile redis state
        self._load_trades_from_db()
        logger.debug("CB: initialized for account=%s user=%s", self.account.id, self.account.user.username)

    # ------------------- Quantity calculation -------------------
    def _calculate_quantity(self, entry_price: float, stop_level: float) -> int:
        """Calculate quantity so that the per-trade max SL amount is not exceeded."""
        max_sl_amount = getattr(self.account, "breakout_per_trade_sl_amount", 1000)
        risk_per_share = entry_price - stop_level
        if risk_per_share <= 0:
            logger.warning("CB: invalid risk_per_share entry=%.4f stop=%.4f", entry_price, stop_level)
            return 0
        try:
            qty = floor(max_sl_amount / risk_per_share)
            return max(0, int(qty))
        except Exception:
            logger.exception("CB: quantity calculation error")
            return 0

    # ------------------- Housekeeping & DB/Redis Loading -------------------
    def _daily_reset_trades(self) -> None:
        """Performs daily cleanup at DAILY_RESET_TIME (idempotent using a redis flag)."""
        now_ist = dt.now(IST)
        reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME
        target_reset_date = now_ist.date()
        if now_ist.time() < dt_time(0, 30):
            target_reset_date = now_ist.date() - timedelta(days=1)

        reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"
        try:
            if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
                logger.warning("CB(%s): performing daily reset for %s", self.account.user.username, target_reset_date)
                CashBreakoutTrade.objects.filter(account=self.account).delete()
                with redis_client.pipeline() as pipe:
                    pipe.delete(self.trade_count_key)
                    pipe.delete(self.limit_reached_key)
                    pipe.delete(self.active_entries_set)
                    pipe.delete(self.exiting_trades_set)
                    pipe.delete(self.daily_pnl_key)
                    pipe.delete(self.CB_PENDING_HASH)
                    pipe.execute()
                self.open_trades.clear()
                self.pending_trades.clear()
                self.last_stream_id = "0"
        except Exception:
            logger.exception("CB: daily reset failed; undoing reset flag")
            try:
                redis_client.delete(reset_flag_key)
            except Exception:
                pass

    def _load_trades_from_db(self) -> None:
        """Load ACTIVE trades from DB and restore redis sets/hashes for monitoring."""
        try:
            active_qs = CashBreakoutTrade.objects.filter(
                account=self.account, status__in=("OPEN", "PENDING_ENTRY", "PENDING_EXIT")
            )
            self.open_trades.clear()
            self.pending_trades.clear()
            symbols = []
            exiting_ids: List[int] = []

            for t in active_qs:
                if t.status in ("OPEN", "PENDING_EXIT"):
                    self.open_trades[t.symbol] = t
                if t.status == "PENDING_ENTRY":
                    self.pending_trades[t.symbol] = t
                    self._ensure_redis_pending_entry(t)
                if t.status == "PENDING_EXIT":
                    exiting_ids.append(t.id)
                symbols.append(t.symbol)

            # Rebuild redis sets (best-effort)
            with redis_client.pipeline() as pipe:
                if symbols:
                    pipe.delete(self.active_entries_set)
                    pipe.sadd(self.active_entries_set, *symbols)
                if exiting_ids:
                    pipe.delete(self.exiting_trades_set)
                    pipe.sadd(self.exiting_trades_set, *exiting_ids)
                pipe.execute()
        except Exception:
            logger.exception("CB: _load_trades_from_db failed")

    def _ensure_redis_pending_entry(self, trade: CashBreakoutTrade) -> None:
        """Ensure that a PENDING_ENTRY is represented inside the redis pending hash for redundancy."""
        if not trade.entry_order_id or not trade.candle_ts:
            return
        try:
            exists = redis_client.hexists(self.CB_PENDING_HASH, trade.symbol)
            if exists:
                return
        except Exception:
            pass

        payload = {
            "db_id": trade.id,
            "order_id": trade.entry_order_id,
            "candle_ts": trade.candle_ts.isoformat(),
            "entry_level": trade.entry_level,
            "stop_level": trade.stop_level,
        }
        try:
            redis_client.hset(self.CB_PENDING_HASH, trade.symbol, json.dumps(payload, default=_default_json_serializer))
        except Exception:
            logger.exception("CB: failed to write pending entry to redis for %s", trade.symbol)

    def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
        """Return counts of closed trades today per symbol to enforce per-symbol limits."""
        try:
            today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
            closed_qs = CashBreakoutTrade.objects.filter(
                account=self.account, status="CLOSED", created_at__gte=today_start
            ).values("symbol").annotate(count=models.Count("symbol"))
            return {item["symbol"]: item["count"] for item in closed_qs}
        except Exception:
            logger.exception("CB: failed to get closed trades per symbol")
            return {}

    def _get_live_ohlc(self) -> Dict[str, Any]:
        """Read latest live OHLC dict from Redis (best-effort)."""
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            if not raw:
                return {}
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode("utf-8")
            return json.loads(raw)
        except Exception:
            logger.exception("CB: failed to read live ohlc")
            return {}

    # ------------------- Limit Management (atomic counter) -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException,)))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        """Atomically check and increment per-account trade counter using Lua to avoid races."""
        max_trades_total = getattr(self.account, "breakout_max_total_trades", 9999)
        try:
            current = int(redis_client.get(self.trade_count_key) or 0)
        except Exception:
            current = 0

        logger.debug("CB: atomic trade check %s current=%d max=%d", symbol, current, max_trades_total)

        lua = """
        local key = KEYS[1]
        local max_total = tonumber(ARGV[1])
        local cur = tonumber(redis.call('GET', key) or 0)
        if cur >= max_total then return 0 end
        redis.call('INCR', key)
        redis.call('EXPIRE', key, 86400)
        return 1
        """
        try:
            result = redis_client.eval(lua, 1, self.trade_count_key, max_trades_total)
            return bool(result)
        except redis.exceptions.ConnectionError:
            logger.warning("CB: redis connection error during trade count increment")
            return False
        except Exception:
            logger.exception("CB: error running lua atomic increment")
            return False

    def _rollback_trade_count(self) -> None:
        """Decrement the global daily trade count in Redis after an aborted entry attempt."""
        try:
            if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
                redis_client.decr(self.trade_count_key)
                logger.info("CB: rolled back trade counter to %d", int(redis_client.get(self.trade_count_key) or 0))
        except Exception:
            logger.exception("CB: rollback trade count failed")

    # ------------------- Broker order placement wrappers -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
    def _kite_place_order(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Dict[str, str]:
        """
        Places an order and uses a robust fallback to retrieve order_id if the direct response fails.
        """
        core = {
            "tradingsymbol": symbol,
            "quantity": quantity,
            "transaction_type": transaction_type,
            "product": getattr(self.kite, "PRODUCT_MIS", None),
            "order_type": getattr(self.kite, "ORDER_TYPE_MARKET", None),
            "exchange": getattr(self.kite, "EXCHANGE_NSE", None),
            "variety": getattr(self.kite, "VARIETY_REGULAR", None),
        }
        core.update(kwargs)
        logger.info("CB: placing order %s %s qty=%s", transaction_type, symbol, quantity)
        
        resp = None
        try:
            resp = self.kite.place_order(**core)
            
            # Check if a dictionary with order_id or a raw string order_id was returned
            if isinstance(resp, str) and resp:
                return {'order_id': resp}
            if isinstance(resp, dict) and resp.get("order_id"):
                return resp
            
            # If we reach here, placement worked but the response was malformed/missing the ID.
            logger.warning("CB: API response missing order_id (%s). Initiating fallback lookup.", resp)
            
        except GeneralException as e:
            if "failed to return order_id" not in str(e) and "Tick size" not in str(e):
                # This is a genuine broker rejection (e.g. margin/circuit limit), re-raise immediately
                raise

        # --- FALLBACK LOOKUP ---
        time.sleep(0.5) 
        all_orders = self.kite.orders()
        matching_orders = [
            o for o in all_orders if o.get('tradingsymbol') == symbol and 
            o.get('transaction_type') == transaction_type and
            o.get('quantity') == quantity
        ]
        
        if matching_orders:
            # Find the most recent order (parse and sort by timestamp)
            matching_orders.sort(key=lambda o: dt.fromisoformat(o['order_timestamp'].split('+')[0]).timestamp(), reverse=True)
            retrieved_order_id = matching_orders[0].get('order_id')
            logger.warning("CB: Fallback successful! Retrieved Order ID: %s", retrieved_order_id)
            return {'order_id': retrieved_order_id}
        
        # If the order placement succeeded but we still cannot find the ID, something is wrong.
        raise GeneralException("CB: API response/fallback lookup failed to find a matching order ID.")

    def _place_market_entry_order(self, symbol: str, quantity: int) -> Any:
        """Place MARKET BUY order to open a long position."""
        return self._kite_place_order(symbol, quantity, "BUY", order_type=getattr(self.kite, "ORDER_TYPE_MARKET", None))

    def _place_exit_order(self, trade: CashBreakoutTrade) -> Any:
        """Place MARKET SELL order to exit a long position."""
        return self._kite_place_order(trade.symbol, int(trade.quantity), "SELL", order_type=getattr(self.kite, "ORDER_TYPE_MARKET", None))

    # ------------------- Candle Processing and Entry Creation -------------------
    def _cleanup_symbol_state(self, symbol: str) -> None:
        """Remove symbol from redis monitoring sets and in-memory pending list."""
        try:
            redis_client.srem(self.active_entries_set, symbol)
            redis_client.hdel(self.CB_PENDING_HASH, symbol)
        except Exception:
            logger.exception("CB: failed cleanup redis keys for %s", symbol)
        self.pending_trades.pop(symbol, None)

    def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
        """Evaluate a single 1m candle and create a new PENDING_ENTRY if criteria match."""
        symbol = candle_payload.get("symbol")
        if not symbol:
            return

        # Skip if already actively monitoring
        try:
            if redis_client.sismember(self.active_entries_set, symbol):
                return
        except Exception:
            logger.debug("CB: redis unreadable when checking active_entries_set for %s", symbol)
            return

        # Per-symbol daily limit
        closed_counts = self._get_closed_trades_per_symbol()
        if closed_counts.get(symbol, 0) >= self.MAX_TRADES_PER_STOCK:
            return

        prev_high = _get_prev_day_high(redis_client, symbol)
        if prev_high is None:
            return

        # Safely extract candle data
        try:
            low = float(candle_payload.get("low") or 0.0)
            high = float(candle_payload.get("high") or 0.0)
            vol = int(candle_payload.get("volume") or 0)
            candle_open = float(candle_payload.get("open") or 0.0)
            candle_close = float(candle_payload.get("close") or 0.0)
            candle_ts = _parse_candle_ts(candle_payload.get("ts"))
        except Exception:
            logger.exception("CB: invalid candle payload for %s", symbol)
            return

        # Basic breakout filters
        if not (candle_close > candle_open):
            return
        if not (low < prev_high < candle_close):
            return
        if not (candle_open < prev_high):
            return

        ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
        size_pct = (high - low) / ref_price if ref_price else 0.0
        if size_pct > BREAKOUT_MAX_CANDLE_PCT:
            return

        volume_price = vol * ref_price
        if volume_price <= getattr(self.account, "breakout_volume_price_threshold", 0):
            return

        # Compute entry/stop/target using breakout candle as reference
        entry_level_proxy = high
        stop_level = low - (low * STOP_OFFSET_PCT)
        stop_distance_prelim = entry_level_proxy - stop_level
        target_level_prelim = entry_level_proxy + (RISK_MULTIPLIER * stop_distance_prelim)

        # Quantity and rounding
        quantity = self._calculate_quantity(entry_level_proxy, stop_level)
        entry_level_proxy = round_price_to_tick(entry_level_proxy, TICK_SIZE)
        stop_level = round_price_to_tick(stop_level, TICK_SIZE)

        if quantity <= 0:
            logger.info("CB: quantity zero for %s (entry=%.2f stop=%.2f)", symbol, entry_level_proxy, stop_level)
            return

        # Atomic per-account limit check
        if not self._check_and_increment_trade_count(symbol):
            logger.debug("CB: trade count limit reached for %s; skipping", symbol)
            return

        # Place market entry
        order_resp = None
        try:
            order_resp = self._place_market_entry_order(symbol, quantity)
            order_id = order_resp.get("order_id")
        except OrderException as e:
            logger.error("CB: broker rejected market entry for %s: %s", symbol, e)
            self._rollback_trade_count()
            return
        except TokenException:
            logger.critical("CB: token exception when placing market entry for %s; stopping client", symbol)
            self._rollback_trade_count()
            self.running = False
            return
        except Exception:
            logger.exception("CB: unexpected error placing market entry for %s", symbol)
            self._rollback_trade_count()
            return

        # Persist PENDING_ENTRY record + redis redundancy
        try:
            with transaction.atomic():
                rec = CashBreakoutTrade.objects.create(
                    user=self.account.user,
                    account=self.account,
                    symbol=symbol,
                    candle_ts=candle_ts,
                    candle_open=candle_open,
                    candle_high=high,
                    candle_low=low,
                    candle_close=candle_close,
                    prev_day_high=prev_high,
                    entry_level=entry_level_proxy,
                    stop_level=stop_level,
                    target_level=round(target_level_prelim, 6),
                    volume_price=volume_price,
                    status="PENDING_ENTRY",
                    quantity=quantity,
                    entry_order_id=order_id,
                )

                redis_payload = {
                    "db_id": rec.id,
                    "order_id": order_id,
                    "candle_ts": candle_ts.isoformat(),
                    "entry_level": entry_level_proxy,
                    "stop_level": stop_level,
                }
                try:
                    redis_client.hset(self.CB_PENDING_HASH, symbol, json.dumps(redis_payload, default=_default_json_serializer))
                    redis_client.sadd(self.active_entries_set, symbol)
                except Exception:
                    logger.exception("CB: failed to write pending entry to redis for %s", symbol)

                self.pending_trades[symbol] = rec
                logger.info("CB: created PENDING_ENTRY %s db=%s order=%s qty=%d", symbol, rec.id, order_id, quantity)
        except Exception:
            logger.exception("CB: DB/Redis write failed after order placed for %s; rolling back count", symbol)
            self._rollback_trade_count()

    # ------------------- Pending entry monitoring (safety/timeouts) -------------------
    def _try_enter_pending(self) -> None:
        """Monitor pending entries for expiry or abnormal LTP behavior."""
        if not self.pending_trades:
            return

        live_ohlc = self._get_live_ohlc()
        to_remove: List[str] = []
        now = dt.now(IST)

        for symbol, trade in list(self.pending_trades.items()):
            ltp_data = live_ohlc.get(symbol)
            ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0
            cancel_reason = None

            # expiry check
            if trade.candle_ts:
                expiry_dt = trade.candle_ts + timedelta(minutes=MAX_MONITORING_MINUTES)
                if now > expiry_dt:
                    cancel_reason = "Expired (6-minute market order limit reached)"

            # extra safety: if ltp drops below configured stop
            if cancel_reason is None and ltp and ltp < trade.stop_level and trade.status == "PENDING_ENTRY":
                cancel_reason = f"LTP fell below safety stop (ltp={ltp} < stop={trade.stop_level})"

            if cancel_reason:
                logger.info("CB: pending entry cancel for %s reason=%s", symbol, cancel_reason)
                if trade.entry_order_id:
                    try:
                        self.kite.cancel_order(trade.entry_order_id)
                    except Exception:
                        logger.debug("CB: failed to cancel remote order %s for %s (may have been filled)", trade.entry_order_id, symbol)

                try:
                    with transaction.atomic():
                        trade.status = "EXPIRED"
                        trade.save()
                        self._rollback_trade_count()
                    self._cleanup_symbol_state(symbol)
                except Exception:
                    logger.exception("CB: failed to mark pending trade expired for %s", symbol)
                to_remove.append(symbol)

        for s in to_remove:
            self.pending_trades.pop(s, None)

    # ------------------- Reconciliation (high-frequency) -------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        """Reconcile PENDING_ENTRY / PENDING_EXIT trades using Kite order history."""
        pending_qs = CashBreakoutTrade.objects.select_for_update().filter(
            account=self.account, status__in=("PENDING_ENTRY", "PENDING_EXIT", "EXPIRED")
        )
        if not pending_qs.exists():
            return

        pending_ids: List[str] = []
        order_to_trade: Dict[str, CashBreakoutTrade] = {}
        for t in pending_qs:
            order_id = t.entry_order_id if t.status in ("PENDING_ENTRY", "EXPIRED") else t.exit_order_id
            if order_id:
                pending_ids.append(order_id)
                order_to_trade[str(order_id)] = t

        if not pending_ids:
            return

        try:
            order_status_map = _get_batch_order_statuses(self.kite, pending_ids)
        except TokenException:
            logger.critical("CB: token error during reconciliation; stopping client")
            self.running = False
            return
        except Exception:
            logger.exception("CB: unexpected error fetching order statuses")
            return

        for oid, order_info in order_status_map.items():
            try:
                if not order_info:
                    continue
                trade = order_to_trade.get(oid)
                if not trade:
                    continue

                broker_status = order_info.get("status")
                is_entry = oid == str(trade.entry_order_id)

                if is_entry:
                    # Entry handling
                    if broker_status == "COMPLETE":
                        filled_qty = int(order_info.get("filled_quantity", 0))
                        if filled_qty > 0:
                            executed_entry_price = float(order_info.get("average_price", 0.0))
                            quantity = filled_qty
                            risk_per_share = executed_entry_price - trade.stop_level
                            dynamic_target_level = executed_entry_price + (RISK_MULTIPLIER * risk_per_share)

                            trade.status = "OPEN"
                            trade.entry_price = executed_entry_price
                            trade.quantity = quantity
                            trade.entry_time = timezone.now()
                            trade.target_level = dynamic_target_level
                            trade.save()

                            self.open_trades[trade.symbol] = trade
                            self.pending_trades.pop(trade.symbol, None)

                            logger.info("CB: entry reconciled OPEN %s entry=%.4f target=%.4f", trade.symbol, executed_entry_price, dynamic_target_level)

                    elif broker_status in ("REJECTED", "CANCELLED", "FAILED"):
                        if trade.status == "PENDING_ENTRY":
                            self._rollback_trade_count()
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        self.pending_trades.pop(trade.symbol, None)
                        self._cleanup_symbol_state(trade.symbol)
                        logger.warning("CB: entry order %s failed/cancelled; rolled back", oid)

                    elif broker_status == "OPEN" and trade.status == "EXPIRED":
                        # remote order still OPEN while local marked EXPIRED -> attempt remote cancellation
                        try:
                            self.kite.cancel_order(trade.entry_order_id)
                        except Exception:
                            logger.debug("CB: failed to cancel order still OPEN at broker during reconciliation")

                else:
                    # Exit handling
                    if broker_status == "COMPLETE":
                        if int(order_info.get("filled_quantity", 0)) > 0:
                            trade.status = "CLOSED"
                            trade.exit_price = float(order_info.get("average_price", 0.0))
                            trade.exit_time = timezone.now()
                            pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                            trade.pnl = pnl
                            trade.save()
                            try:
                                redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                            except Exception:
                                logger.exception("CB: failed to update daily pnl in redis")

                            self.open_trades.pop(trade.symbol, None)
                            try:
                                redis_client.srem(self.exiting_trades_set, trade.id)
                                redis_client.srem(self.active_entries_set, trade.symbol)
                            except Exception:
                                pass
                            logger.info("CB: exit reconciled for %s pnl=%.2f", trade.symbol, pnl)

                    elif broker_status in ("REJECTED", "CANCELLED", "FAILED"):
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        try:
                            redis_client.srem(self.exiting_trades_set, trade.id)
                        except Exception:
                            pass
                        logger.warning("CB: exit order for %s failed; reverted to OPEN", trade.symbol)

            except TokenException:
                logger.critical("CB: token exception while reconciling; stopping client")
                self.running = False
                break
            except Exception:
                logger.exception("CB: error reconciling trade %s", getattr(trade, "id", "unknown"))

    # ------------------- Monitoring & Exits -------------------
    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        """Check account-level pnl exit triggers and force square-off if hit."""
        if not getattr(self.account, "breakout_pnl_exit_enabled", False):
            return
        try:
            realized = float(redis_client.get(self.daily_pnl_key) or 0.0)
        except Exception:
            realized = 0.0
        net = realized + unrealized_pnl
        profit_target = getattr(self.account, "breakout_pnl_profit_target_amount", float("inf"))
        stop_loss = -1 * getattr(self.account, "breakout_pnl_stop_loss_amount", float("inf"))

        if net >= profit_target or net <= stop_loss:
            reason = (f"Daily Profit Target Reached (₹{profit_target:.2f})" if net >= profit_target else f"Daily Stop Loss Reached (₹{-stop_loss:.2f})")
            logger.warning("CB: P&L EXIT TRIGGERED %s net=%.2f", reason, net)
            try:
                redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
            except Exception:
                pass
            self.force_square_off(reason)

    def monitor_trades(self) -> None:
        """Iterate open trades and apply exit logic: hard SL, target, breakeven TSL and account pnl checks."""
        if not self.open_trades:
            return

        live_ohlc = self._get_live_ohlc()
        unrealized_pnl = 0.0
        now_time = dt.now(IST).time()
        square_off_time = getattr(self.account, "breakout_end_time", dt_time(15, 30))
        if now_time >= square_off_time:
            self.force_square_off("Breakout End Time Reached")
            return

        for symbol, trade in list(self.open_trades.items()):
            if trade.status != "OPEN":
                continue

            try:
                if redis_client.sismember(self.exiting_trades_set, trade.id):
                    continue
            except Exception:
                pass

            # Refresh the trade from DB (best-effort)
            try:
                trade_latest = CashBreakoutTrade.objects.get(id=trade.id)
                self.open_trades[symbol] = trade_latest
                trade = trade_latest
            except CashBreakoutTrade.DoesNotExist:
                logger.warning("CB: Trade %s disappeared from DB during monitoring.", trade.id)
                self.open_trades.pop(symbol, None)
                continue

            ltp_data = live_ohlc.get(symbol)
            if not ltp_data:
                continue
            ltp = ltp_data.get("ltp", 0.0)

            if trade.entry_price:
                unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
                risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0
            else:
                risk_per_share = 0.0

            # Breakeven trailing stop: move SL up to entry when >= BREAKEVEN_TRIGGER_R
            if trade.entry_price and risk_per_share > 0:
                breakeven_trigger_price = trade.entry_price + (BREAKEVEN_TRIGGER_R * risk_per_share)
                if ltp >= breakeven_trigger_price and trade.stop_level < trade.entry_price:
                    new_stop = trade.entry_price
                    try:
                        with transaction.atomic():
                            t_upd = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
                            if t_upd.stop_level < t_upd.entry_price:
                                t_upd.stop_level = new_stop
                                t_upd.save(update_fields=["stop_level", "updated_at"])
                                self.open_trades[symbol] = t_upd
                                logger.info("CB: breakeven triggered for %s; SL moved to entry %.4f", symbol, new_stop)
                    except Exception:
                        logger.exception("CB: failed to apply breakeven SL for %s", symbol)

            # Hard stop loss
            if ltp <= trade.stop_level:
                self.exit_trade(trade, ltp, "Hard SL Hit")
                continue

            # Target hit
            if ltp >= trade.target_level:
                self.exit_trade(trade, ltp, f"Target Hit ({RISK_MULTIPLIER}R)")
                continue

        self._check_pnl_exit_conditions(unrealized_pnl)

    def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
        """Place exit market order and mark trade PENDING_EXIT (idempotent-safe)."""
        if trade.status != "OPEN":
            return
        try:
            if redis_client.sismember(self.exiting_trades_set, trade.id):
                return
        except Exception:
            pass

        try:
            order_resp = self._place_exit_order(trade)
            with transaction.atomic():
                t_upd = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
                t_upd.status = "PENDING_EXIT"
                t_upd.exit_reason = reason
                t_upd.exit_order_id = order_resp.get("order_id")
                t_upd.save()
                try:
                    redis_client.sadd(self.exiting_trades_set, t_upd.id)
                except Exception:
                    pass
            logger.info("CB: exit placed %s reason=%s order=%s", trade.symbol, reason, order_resp.get("order_id"))
        except Exception:
            logger.exception("CB: failed to place exit for %s", trade.symbol)

    def force_square_off(self, reason: str) -> None:
        """Force exit for all open trades with a small pause between exits to reduce broker strain."""
        logger.info("CB: force_square_off reason=%s open_count=%d", reason, len(self.open_trades))
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == "OPEN":
                try:
                    self.exit_trade(trade, None, reason)
                    time.sleep(0.1)
                except Exception:
                    logger.exception("CB: failed to square off %s", symbol)

    # ------------------- Redis PubSub listener -------------------
    def _subscribe_candles_thread(self) -> None:
        """Background reader for Redis stream of 1m candles using XREAD."""
        if not self.running:
            return
        logger.info("CB: starting candle stream listener from id=%s", self.last_stream_id)

        while self.running:
            try:
                messages = redis_client.xread({CANDLE_STREAM_KEY: self.last_stream_id}, count=100, block=200)
                if not messages:
                    continue
                for stream, entries in messages:
                    for msg_id, data in entries:
                        try:
                            self.last_stream_id = msg_id.decode("utf-8") if isinstance(msg_id, (bytes, bytearray)) else str(msg_id)
                        except Exception:
                            self.last_stream_id = str(msg_id)

                        raw_payload = None
                        try:
                            if isinstance(data, dict) and b"data" in data:
                                raw_payload = data[b"data"].decode("utf-8")
                            elif isinstance(data, dict) and "data" in data:
                                raw_payload = data["data"]

                            if not raw_payload:
                                continue

                            payload = json.loads(raw_payload)
                            now_time = dt.now(IST).time()
                            start_time = getattr(self.account, "breakout_start_time", dt_time(9, 15))
                            end_time = getattr(self.account, "breakout_end_time", dt_time(15, 30))

                            if start_time <= now_time <= end_time:
                                self._process_candle(payload)

                        except Exception:
                            logger.exception("CB: failed to decode/process stream entry")
            except Exception:
                logger.exception("CB: error reading redis stream; retrying")

    # ------------------- Main loop -------------------
    def run(self) -> None:
        if not self.running:
            return
        logger.info("CashBreakoutClient: starting for user=%s", self.account.user.username)
        self._daily_reset_trades()

        # start background thread for stream consumption
        threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_stream").start()

        while self.running:
            try:
                now_ts = time.time()
                if now_ts - self.last_account_refresh_time >= ACCOUNT_REFRESH_INTERVAL_SECONDS:
                    self.account.refresh_from_db()
                    self.last_account_refresh_time = now_ts

                self._try_enter_pending()
                self.monitor_trades()

                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts

                if not getattr(self.account, "is_breakout_cash_active", True):
                    logger.info("CB: account deactivated; stopping")
                    self.running = False

                time.sleep(MAIN_LOOP_SLEEP)

            except Account.DoesNotExist:
                logger.error("CB: account no longer exists; stopping")
                self.running = False
            except Exception:
                logger.critical("CB: unhandled error in main loop; stopping", exc_info=True)
                self.running = False

        logger.info("CashBreakoutClient: stopped for user=%s", self.account.user.username)

    def stop(self) -> None:
        self.running = False