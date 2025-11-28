# # """
# # CashBreakdownClient - Commented, Instrumented Short-Selling Engine

# # This file is a rewritten, heavily-commented and instrumented version of the
# # user-provided CashBreakdownClient (Short Selling Engine). Changes made:

# # - Added step-by-step comments for every function and important code path.
# # - Added verbose logging at INFO / DEBUG levels at key decision points.
# # - Defensive error handling with clear log messages for troubleshooting.
# # - Redis redundancy for PENDING_ENTRY via CB_SHORT_PENDING_HASH.
# # - High-speed reconciliation using a single kite.orders() batch fetch.
# # - Main loop tuned for low-latency monitoring (50ms sleep, 0.2s reconcile interval).

# # Notes:
# # - This file intentionally mirrors the original logic but with clearer naming,
# #   consistent JSON serialization, and richer logs that make incident debugging
# #   and post-mortem analysis easier.
# # - Drop into your Django project and adjust imports/paths as required.
# # """

# # import json
# # import time
# # import logging
# # import threading
# # from math import floor
# # from datetime import datetime as dt, timedelta, date, time as dt_time
# # from typing import Dict, Optional, Any, List

# # import pytz
# # from django.db import transaction, models
# # from django.utils import timezone
# # from django.conf import settings
# # from tenacity import retry, stop_after_attempt, wait_fixed, retry_if_not_exception_type
# # import redis

# # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # from trading.models import Account, CashBreakdownTrade
# # from trading.utils import get_redis_connection, get_kite

# # logger = logging.getLogger(__name__)
# # IST = pytz.timezone("Asia/Kolkata")
# # redis_client = get_redis_connection()

# # # ---------------------------------------------------------------------------
# # # Configuration constants (use settings override if available)
# # # ---------------------------------------------------------------------------
# # CANDLE_CHANNEL = getattr(settings, "BREAKDOWN_CANDLE_CHANNEL", "candle_1m")
# # LIVE_OHLC_KEY = getattr(settings, "BREAKDOWN_LIVE_OHLC_KEY", "live_ohlc_data")
# # PREV_DAY_HASH = getattr(settings, "BREAKDOWN_PREV_DAY_HASH", "prev_day_ohlc")
# # ENTRY_OFFSET_PCT = float(getattr(settings, "BREAKDOWN_ENTRY_OFFSET_PCT", 0.0001))  # trigger below candle low
# # STOP_OFFSET_PCT = float(getattr(settings, "BREAKDOWN_STOP_OFFSET_PCT", 0.0002))    # buffer above candle high for initial SL
# # BREAKDOWN_MAX_CANDLE_PCT = float(getattr(settings, "BREAKDOWN_MAX_CANDLE_PCT", 0.007))  # discard abnormally large candles

# # # Risk / timing constants
# # RISK_MULTIPLIER = 2.5
# # BREAKEVEN_TRIGGER_R = 1.25
# # MAX_MONITORING_MINUTES = 6
# # RECONCILIATION_INTERVAL_SECONDS = 0.2
# # ACCOUNT_REFRESH_INTERVAL_SECONDS = 60
# # MAIN_LOOP_SLEEP = 0.05

# # # ---------------------------------------------------------------------------
# # # Utility functions
# # # ---------------------------------------------------------------------------

# # @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type(TokenException))
# # def _get_batch_order_statuses(kite, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
# #     """
# #     Batch fetch broker orders once via kite.orders() and return mapping for requested IDs.

# #     Rationale: fetching the day's orders in one call and indexing by order_id
# #     is typically far faster than requesting each order individually.
# #     """
# #     logger.debug("_get_batch_order_statuses: requested %d ids", len(all_pending_order_ids))
# #     if not all_pending_order_ids:
# #         return {}

# #     try:
# #         all_orders = kite.orders()
# #     except TokenException:
# #         logger.critical("_get_batch_order_statuses: TokenException - broker credentials likely invalid")
# #         raise
# #     except Exception as e:
# #         logger.exception("_get_batch_order_statuses: failed to fetch orders: %s", e)
# #         return {}

# #     status_map: Dict[str, Dict[str, Any]] = {}
# #     for o in all_orders or []:
# #         try:
# #             oid = str(o.get('order_id'))
# #             status_map[oid] = o
# #         except Exception:
# #             logger.debug("_get_batch_order_statuses: skipping malformed order entry %s", o)

# #     # Return only entries requested
# #     result = {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
# #     logger.debug("_get_batch_order_statuses: matched %d orders", len(result))
# #     return result


# # def _get_prev_day_low(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
# #     """Read previous day's low from Redis prev_day_ohlc hash.

# #     Returns float low or None if not present or on error.
# #     """
# #     try:
# #         raw = redis_conn.hget(PREV_DAY_HASH, symbol)
# #         if not raw:
# #             logger.debug("_get_prev_day_low: no prev-day data for %s", symbol)
# #             return None
# #         parsed = json.loads(raw)
# #         low = parsed.get('low')
# #         if low is None:
# #             logger.debug("_get_prev_day_low: prev-day blob missing 'low' for %s", symbol)
# #             return None
# #         low_f = float(low)
# #         logger.debug("_get_prev_day_low: %s -> %.4f", symbol, low_f)
# #         return low_f
# #     except Exception as e:
# #         logger.exception("_get_prev_day_low: failed for %s: %s", symbol, e)
# #         return None


# # def _parse_candle_ts(ts_str: Optional[str]) -> dt:
# #     """Parse ISO timestamp string into IST timezone-aware datetime.

# #     Falls back to timezone.now() on failure. Ensures downstream code has
# #     timezone-aware datetimes consistently.
# #     """
# #     if not ts_str:
# #         return timezone.now()
# #     try:
# #         dt_obj = dt.fromisoformat(ts_str)
# #         if dt_obj.tzinfo is None:
# #             return IST.localize(dt_obj)
# #         return dt_obj.astimezone(IST)
# #     except Exception:
# #         logger.warning("_parse_candle_ts: failed to parse '%s', using now()", ts_str)
# #         return timezone.now()


# # def _default_json_serializer(obj):
# #     if isinstance(obj, (date, dt)):
# #         return obj.isoformat()
# #     return str(obj)

# # # ---------------------------------------------------------------------------
# # # Main Client
# # # ---------------------------------------------------------------------------

# # class CashBreakdownClient:
# #     """Short-selling (breakdown) client.

# #     Monitors 1-minute candles for breakdown signals below previous day low (PDL)
# #     and places SELL stop-market orders for entry. Mirrors the long-side engine
# #     but reverses comparisons and P&L math.
# #     """

# #     MAX_TRADES_PER_STOCK = 2
# #     DAILY_RESET_TIME = dt_time(20, 0, 0)
# #     RISK_MULTIPLIER = RISK_MULTIPLIER
# #     BREAKEVEN_TRIGGER_R = BREAKEVEN_TRIGGER_R
# #     MAX_MONITORING_MINUTES = MAX_MONITORING_MINUTES

# #     def __init__(self, account: Account):
# #         logger.debug("CashBreakdownClient.__init__: account=%s", getattr(account, 'id', None))
# #         self.account = account
# #         self.kite = get_kite(account)
# #         self.running = True
# #         self.last_reconcile_time = time.time()
# #         self.last_account_refresh_time = 0.0
# #         self.open_trades: Dict[str, CashBreakdownTrade] = {}
# #         self.pending_trades: Dict[str, CashBreakdownTrade] = {}
# #         self.today_str = dt.now(IST).date().isoformat()

# #         # Redis namespaced keys
# #         self.limit_reached_key = f"breakdown_limit_reached:{self.account.id}:{self.today_str}"
# #         self.trade_count_key = f"breakdown_trade_count:{self.account.id}:{self.today_str}"
# #         self.active_entries_set = f"breakdown_active_entries:{self.account.id}"
# #         self.exiting_trades_set = f"breakdown_exiting_trades:{self.account.id}"
# #         self.daily_pnl_key = f"cbd_daily_realized_pnl:{self.account.id}:{self.today_str}"
# #         self.CB_SHORT_PENDING_HASH = f"cbd_pending_trades:{self.account.id}"

# #         if not redis_client:
# #             logger.error("CashBreakdownClient: Redis unavailable; disabling client for account=%s", self.account)
# #             self.running = False
# #             return

# #         # Load DB state and guarantee Redis redundancy for PENDING_ENTRY trades
# #         self._load_trades_from_db()
# #         logger.info("CashBreakdownClient initialized for account %s user=%s", self.account.id, self.account.user.username)

# #     # -------------------- Daily housekeeping --------------------
# #     def _daily_reset_trades(self) -> None:
# #         """Idempotent daily reset of DB + Redis state after DAILY_RESET_TIME."""
# #         now_ist = dt.now(IST)
# #         reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME
# #         target_reset_date = now_ist.date()
# #         if now_ist.time() < dt_time(0, 30):
# #             target_reset_date = now_ist.date() - timedelta(days=1)

# #         reset_flag_key = f"cbd_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"
# #         if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
# #             logger.warning("CBD(%s): Performing daily reset for date=%s", self.account.user.username, target_reset_date)
# #             try:
# #                 CashBreakdownTrade.objects.filter(account=self.account).delete()
# #                 with redis_client.pipeline() as pipe:
# #                     pipe.delete(self.trade_count_key)
# #                     pipe.delete(self.limit_reached_key)
# #                     pipe.delete(self.active_entries_set)
# #                     pipe.delete(self.exiting_trades_set)
# #                     pipe.delete(self.daily_pnl_key)
# #                     pipe.delete(self.CB_SHORT_PENDING_HASH)
# #                     pipe.execute()

# #                 self.open_trades.clear(); self.pending_trades.clear()
# #                 logger.info("CBD(%s): Daily reset complete.", self.account.user.username)
# #             except Exception as e:
# #                 logger.critical("CBD(%s): Daily reset failed: %s", self.account.user.username, e, exc_info=True)
# #                 try:
# #                     redis_client.delete(reset_flag_key)
# #                 except Exception:
# #                     logger.error("CBD: Could not clear daily reset flag after failure for %s", self.account.user.username)

# #     # -------------------- Load trades from DB --------------------
# #     def _load_trades_from_db(self) -> None:
# #         """Load OPEN/PENDING trades from DB into memory and ensure Redis hash + sets are consistent."""
# #         logger.debug("_load_trades_from_db: loading for account=%s", self.account.id)
# #         try:
# #             active_db = CashBreakdownTrade.objects.filter(
# #                 account=self.account,
# #                 status__in=["OPEN", "PENDING_EXIT", "PENDING_ENTRY"],
# #             )

# #             self.open_trades.clear(); self.pending_trades.clear()
# #             symbols_to_monitor = []
# #             exiting_ids = []

# #             for t in active_db:
# #                 logger.debug("_load_trades_from_db: found trade id=%s symbol=%s status=%s", t.id, t.symbol, t.status)
# #                 symbols_to_monitor.append(t.symbol)
# #                 if t.status in ("OPEN", "PENDING_EXIT"):
# #                     self.open_trades[t.symbol] = t
# #                 if t.status == "PENDING_ENTRY":
# #                     self.pending_trades[t.symbol] = t
# #                     self._ensure_redis_pending_entry(t)
# #                 if t.status == "PENDING_EXIT":
# #                     exiting_ids.append(t.id)

# #             with redis_client.pipeline() as pipe:
# #                 pipe.delete(self.active_entries_set); pipe.delete(self.exiting_trades_set)
# #                 if symbols_to_monitor:
# #                     pipe.sadd(self.active_entries_set, *symbols_to_monitor)
# #                 if exiting_ids:
# #                     pipe.sadd(self.exiting_trades_set, *exiting_ids)
# #                 pipe.execute()

# #             logger.info("CBD(%s): Loaded %d open trades and %d pending trades from DB.", self.account.user.username, len(self.open_trades), len(self.pending_trades))
# #         except Exception as e:
# #             logger.exception("CBD(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

# #     def _ensure_redis_pending_entry(self, trade: CashBreakdownTrade) -> None:
# #         """Write minimal PENDING_ENTRY info into Redis hash for redundancy.

# #         Only writes if field missing and trade has required attributes.
# #         """
# #         if not trade.entry_order_id or not trade.candle_ts:
# #             logger.warning("CBD: Cannot create pending hash for %s - missing entry_order_id or candle_ts", getattr(trade, 'symbol', None))
# #             return
# #         if redis_client.hexists(self.CB_SHORT_PENDING_HASH, trade.symbol):
# #             logger.debug("CBD: pending hash already exists for %s", trade.symbol)
# #             return

# #         payload = {
# #             'db_id': trade.id,
# #             'order_id': trade.entry_order_id,
# #             'candle_ts': trade.candle_ts.isoformat() if hasattr(trade.candle_ts, 'isoformat') else str(trade.candle_ts),
# #             'entry_level': trade.entry_level,
# #             'stop_level': trade.stop_level,
# #         }
# #         try:
# #             redis_client.hset(self.CB_SHORT_PENDING_HASH, trade.symbol, json.dumps(payload, default=_default_json_serializer))
# #             logger.info("CBD: Re-created Redis pending entry for %s (db_id=%s)", trade.symbol, trade.id)
# #         except Exception:
# #             logger.exception("CBD: Failed to set Redis pending entry for %s.", trade.symbol)

# #     # -------------------- Atomic trade count management --------------------
# #     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type(TokenException))
# #     def _check_and_increment_trade_count(self, symbol: str) -> bool:
# #         """Atomically increments global daily counter if below account limit."""
# #         max_trades_total = int(getattr(self.account, "breakdown_max_total_trades", 9999))
# #         current_count = int(redis_client.get(self.trade_count_key) or 0)
# #         logger.info("CBD: ATOMIC CHECK: %s. Current Count: %d, Max Limit: %d", symbol, current_count, max_trades_total)

# #         lua_script = """
# #         local total_key = KEYS[1]
# #         local max_total = tonumber(ARGV[1])
# #         local total_count = tonumber(redis.call('GET', total_key) or 0)
# #         if total_count >= max_total then
# #             return 0
# #         end
# #         redis.call('INCR', total_key)
# #         redis.call('EXPIRE', total_key, 86400)
# #         return 1
# #         """
# #         try:
# #             allowed = bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))
# #             logger.debug("CBD: ATOMIC CHECK RESULT for %s -> %s", symbol, allowed)
# #             return allowed
# #         except redis.exceptions.ConnectionError as e:
# #             logger.error("CBD: Redis connection error when checking trade count: %s", e)
# #             return False
# #         except Exception:
# #             logger.exception("CBD: Unexpected error during atomic trade count check for %s", symbol)
# #             return False

# #     def _rollback_trade_count(self) -> None:
# #         """Decrement the daily trade counter when an entry attempt is aborted."""
# #         try:
# #             current_count = int(redis_client.get(self.trade_count_key) or 0)
# #             logger.debug("CBD: _rollback_trade_count current=%d", current_count)
# #             if current_count > 0:
# #                 redis_client.decr(self.trade_count_key)
# #                 logger.info("CBD: ROLLEDBACK trade count for account %s. New count: %d", self.account.id, current_count - 1)
# #             else:
# #                 logger.warning("CBD: Attempted to rollback trade count when count was already zero/negative.")
# #         except Exception as e:
# #             logger.warning("CBD: Failed to rollback trade count: %s", e)

# #     # -------------------- Order placement helpers --------------------
# #     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type(TokenException))
# #     def _kite_place_order(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
# #         """Place order with kite client; retries on transient failures.

# #         Logs outgoing parameters at DEBUG (avoid logging secrets).
# #         """
# #         core_kwargs = {
# #             'tradingsymbol': symbol,
# #             'quantity': quantity,
# #             'transaction_type': transaction_type,
# #             'product': self.kite.PRODUCT_MIS,
# #             'exchange': self.kite.EXCHANGE_NSE,
# #             'variety': self.kite.VARIETY_REGULAR,
# #             'order_type': self.kite.ORDER_TYPE_MARKET,
# #         }
# #         core_kwargs.update(kwargs)
# #         logger.debug("CBD:_kite_place_order outbound=%s", {k: v for k, v in core_kwargs.items() if k != 'headers'})

# #         try:
# #             resp = self.kite.place_order(**core_kwargs)
# #             logger.debug("CBD:_kite_place_order broker_resp=%s", resp)
# #         except TokenException:
# #             logger.critical("CBD:_kite_place_order TokenException for %s", symbol)
# #             raise
# #         except Exception as e:
# #             logger.exception("CBD:_kite_place_order failed for %s: %s", symbol, e)
# #             raise

# #         if isinstance(resp, dict) and resp.get('order_id'):
# #             return resp
# #         if isinstance(resp, str):
# #             return {'order_id': resp}
# #         raise GeneralException('Order placement succeeded but failed to return order_id.')

# #     def _place_stop_market_entry_order(self, symbol: str, quantity: int, trigger_price: float) -> Any:
# #         """Place SELL Stop Market order to open a short when trigger_price is hit."""
# #         logger.info("CBD: _place_stop_market_entry_order symbol=%s qty=%d trigger=%.4f", symbol, quantity, trigger_price)
# #         return self._kite_place_order(
# #             symbol=symbol,
# #             quantity=quantity,
# #             transaction_type='SELL',
# #             order_type=self.kite.ORDER_TYPE_SL_M,
# #             trigger_price=round(trigger_price, 2),
# #         )

# #     def _place_exit_order(self, trade: CashBreakdownTrade) -> Any:
# #         """Place market BUY to close short position."""
# #         logger.info("CBD: _place_exit_order placing BUY for %s qty=%d", trade.symbol, trade.quantity)
# #         return self._kite_place_order(
# #             symbol=trade.symbol,
# #             quantity=trade.quantity,
# #             transaction_type='BUY',
# #             order_type=self.kite.ORDER_TYPE_MARKET,
# #         )

# #     # -------------------- Candle processing & entry creation --------------------
# #     def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
# #         """Process completed 1-minute candle and attempt to register short PENDING_ENTRY.

# #         Step-by-step:
# #         1. Basic validation and guard-rails (active set, per-symbol daily limit)
# #         2. Prev-day low must be present
# #         3. Candle-based filters for breakdown (bearish candle, low below PDL, etc.)
# #         4. Compute entry/stop/target and quantity
# #         5. Atomically increment global trade counter (Lua script)
# #         6. Place SL-M SELL order
# #         7. Persist PENDING_ENTRY to DB and Redis hash for redundancy
# #         """
# #         logger.debug("_process_candle: payload=%s", candle_payload)
# #         symbol = candle_payload.get('symbol')
# #         if not symbol:
# #             logger.debug("CBD: candle missing symbol, ignoring")
# #             return

# #         # Prevent duplicate monitoring for same symbol
# #         if redis_client.sismember(self.active_entries_set, symbol):
# #             logger.debug("CBD: %s already in active entries set, skipping", symbol)
# #             return

# #         # Respect per-symbol daily closed trade limit
# #         closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
# #         if closed_count >= self.MAX_TRADES_PER_STOCK:
# #             logger.debug("CBD: %s reached per-symbol max closed trades today (%d)", symbol, closed_count)
# #             return

# #         prev_low = _get_prev_day_low(redis_client, symbol)
# #         if prev_low is None:
# #             logger.debug("CBD: missing prev-day low for %s, skipping", symbol)
# #             return

# #         # Defensive parsing of candle fields
# #         try:
# #             low = float(candle_payload.get('low') or 0.0)
# #             high = float(candle_payload.get('high') or 0.0)
# #             vol = int(candle_payload.get('volume') or 0)
# #             candle_open = float(candle_payload.get('open') or 0.0)
# #             candle_close = float(candle_payload.get('close') or 0.0)
# #             candle_ts = _parse_candle_ts(candle_payload.get('ts'))
# #         except Exception:
# #             logger.exception("CBD: Invalid candle payload for %s: %s", symbol, candle_payload)
# #             return

# #         # Use close or low as reference price (avoid division by zero)
# #         ref_price = candle_close if candle_close > 0 else (low if low > 0 else 1.0)

# #         # --- Filters for short/breakdown ---
# #         logger.debug("CBD: candle filters -> open=%.4f close=%.4f low=%.4f prev_low=%.4f", candle_open, candle_close, low, prev_low)
# #         if not (candle_close < candle_open):
# #             logger.debug("CBD: not bearish candle for %s", symbol)
# #             return
# #         if not (candle_open > prev_low > candle_close):
# #             logger.debug("CBD: prev_low not strictly between open and close for %s", symbol)
# #             return
# #         if not (low < prev_low):
# #             logger.debug("CBD: candle low did not break below prev_low for %s", symbol)
# #             return

# #         # Candle size & volume-price check
# #         size_pct = (high - low) / ref_price if ref_price else 0.0
# #         if size_pct > BREAKDOWN_MAX_CANDLE_PCT:
# #             logger.debug("CBD: candle too large (%.6f > %.6f) for %s", size_pct, BREAKDOWN_MAX_CANDLE_PCT, symbol)
# #             return

# #         volume_price = vol * ref_price
# #         effective_threshold = float(getattr(self.account, 'breakdown_volume_price_threshold', 0))
# #         if volume_price <= effective_threshold:
# #             logger.debug("CBD: volume-price below threshold for %s (vp=%.2f thresh=%.2f)", symbol, volume_price, effective_threshold)
# #             return

# #         # Compute entry, stop, target
# #         entry_level = low * (1.0 - ENTRY_OFFSET_PCT)
# #         stop_level = high + (high * STOP_OFFSET_PCT)
# #         stop_distance_prelim = stop_level - entry_level
# #         target_level_prelim = entry_level - (self.RISK_MULTIPLIER * stop_distance_prelim)

# #         logger.debug("CBD: levels for %s -> entry=%.6f stop=%.6f target=%.6f", symbol, entry_level, stop_level, target_level_prelim)

# #         # Determine quantity based on account risk settings
# #         quantity = self._calculate_quantity(entry_level, stop_level)
# #         if quantity <= 0:
# #             logger.warning("CBD: qty calc returned 0 for %s, skipping", symbol)
# #             return

# #         # Atomically check & increment global trade count
# #         if not self._check_and_increment_trade_count(symbol):
# #             logger.warning("CBD: global trade limit exceeded for %s, skipping entry", symbol)
# #             return

# #         # Place stop-market SELL order (entry)
# #         order_id = None
# #         try:
# #             order_resp = self._place_stop_market_entry_order(symbol, quantity, entry_level)
# #             order_id = order_resp.get('order_id') if isinstance(order_resp, dict) else None
# #             logger.info("CBD: placed broker entry order for %s order_id=%s", symbol, order_id)
# #         except TokenException:
# #             logger.critical("CBD: TokenException while placing entry for %s - stopping client", symbol)
# #             self.running = False
# #             self._rollback_trade_count()
# #             return
# #         except Exception as e:
# #             logger.exception("CBD: failed to place entry for %s: %s", symbol, e)
# #             self._rollback_trade_count()
# #             return

# #         # Persist PENDING_ENTRY to DB and Redis (atomic DB transaction)
# #         try:
# #             with transaction.atomic():
# #                 rec = CashBreakdownTrade.objects.create(
# #                     user=self.account.user,
# #                     account=self.account,
# #                     symbol=symbol,
# #                     candle_ts=candle_ts,
# #                     candle_open=candle_open,
# #                     candle_high=high,
# #                     candle_low=low,
# #                     candle_close=candle_close,
# #                     candle_volume=vol,
# #                     prev_day_low=prev_low,
# #                     entry_level=round(entry_level, 6),
# #                     stop_level=round(stop_level, 6),
# #                     target_level=round(target_level_prelim, 6),
# #                     volume_price=volume_price,
# #                     status='PENDING_ENTRY',
# #                     quantity=quantity,
# #                     entry_order_id=order_id,
# #                 )

# #                 redis_payload = {
# #                     'db_id': rec.id,
# #                     'order_id': order_id,
# #                     'candle_ts': candle_ts.isoformat(),
# #                     'entry_level': entry_level,
# #                     'stop_level': stop_level,
# #                 }
# #                 redis_client.hset(self.CB_SHORT_PENDING_HASH, symbol, json.dumps(redis_payload, default=_default_json_serializer))

# #                 # Update in-memory and active set
# #                 self.pending_trades[symbol] = rec
# #                 redis_client.sadd(self.active_entries_set, symbol)
# #                 logger.info("CBD: Registered PENDING_ENTRY for %s db_id=%s trigger=%.4f qty=%d", symbol, rec.id, entry_level, quantity)
# #         except Exception as e:
# #             logger.critical("CBD: Order placed (%s) but DB/Redis save failed for %s: %s", order_id, symbol, e, exc_info=True)
# #             # Attempt rollback to ensure count consistency
# #             try:
# #                 self._rollback_trade_count()
# #             except Exception:
# #                 logger.exception("CBD: rollback failed after DB/Redis save failure for %s", symbol)

# #     # -------------------- Pending entry monitor --------------------
# #     def _try_enter_pending(self) -> None:
# #         """Monitor PENDING_ENTRY trades and expire/cancel them when invalidated.

# #         Conditions:
# #         - If the configured expiry window (6 minutes) passed -> cancel
# #         - If LTP moves above the trade stop_level -> cancel (setup invalid)
# #         """
# #         if not self.pending_trades:
# #             return

# #         live_ohlc = self._get_live_ohlc()
# #         to_remove: List[str] = []
# #         now = dt.now(IST)

# #         for symbol, trade in list(self.pending_trades.items()):
# #             logger.debug("_try_enter_pending: checking %s id=%s", symbol, trade.id)
# #             ltp_data = live_ohlc.get(symbol)
# #             ltp = ltp_data.get('ltp', 0.0) if ltp_data else 0.0

# #             cancel_reason = None
# #             # expiry check
# #             try:
# #                 if trade.candle_ts:
# #                     expiry_dt = trade.candle_ts + timedelta(minutes=self.MAX_MONITORING_MINUTES)
# #                     if now > expiry_dt:
# #                         cancel_reason = 'Expired (6-minute limit reached)'
# #                         logger.info("CBD: pending expired for %s now=%s expiry=%s", symbol, now.isoformat(), expiry_dt.isoformat())
# #             except Exception:
# #                 logger.exception("CBD: error computing expiry for %s", symbol)

# #             # ltp invalidation check (price moves against short setup)
# #             try:
# #                 if ltp and ltp > getattr(trade, 'stop_level', 0.0) and trade.status == 'PENDING_ENTRY':
# #                     cancel_reason = cancel_reason or (f"LTP rose above stop level (ltp={ltp:.3f} > stop={trade.stop_level:.3f})")
# #                     logger.info("CBD: pending invalidated for %s by ltp rise ltp=%.4f stop=%.4f", symbol, ltp, trade.stop_level)
# #             except Exception:
# #                 logger.exception("CBD: error checking ltp invalidation for %s", symbol)

# #             if cancel_reason:
# #                 if trade.entry_order_id:
# #                     try:
# #                         self.kite.cancel_order(trade.entry_order_id)
# #                         logger.warning("CBD: CANCELLATION SENT for order %s for %s (%s)", trade.entry_order_id, symbol, cancel_reason)
# #                     except Exception as e:
# #                         logger.error("CBD: Failed to cancel order %s for %s: %s", trade.entry_order_id, symbol, e)

# #                 try:
# #                     with transaction.atomic():
# #                         trade.status = 'EXPIRED'
# #                         trade.save()
# #                         redis_client.srem(self.active_entries_set, symbol)
# #                         redis_client.hdel(self.CB_SHORT_PENDING_HASH, symbol)
# #                         self._rollback_trade_count()
# #                         logger.info("CBD: marked trade EXPIRED and cleaned up for %s", symbol)
# #                 except Exception:
# #                     logger.exception("CBD: Could not mark trade EXPIRED or clean up for %s", symbol)

# #                 to_remove.append(symbol)
# #                 continue

# #         for s in to_remove:
# #             self.pending_trades.pop(s, None)

# #     # -------------------- Reconciliation --------------------
# #     @transaction.atomic
# #     def reconcile_trades(self) -> None:
# #         """Batch reconcile pending orders with broker statuses.

# #         Uses the high-speed batch fetch pattern implemented in _get_batch_order_statuses.
# #         """
# #         logger.debug("reconcile_trades: starting reconciliation run")
# #         pending_qs = CashBreakdownTrade.objects.select_for_update().filter(
# #             account=self.account, status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'EXPIRED']
# #         )
# #         if not pending_qs.exists():
# #             logger.debug("reconcile_trades: no pending trades")
# #             return

# #         pending_order_ids: List[str] = []
# #         order_id_to_trade_map: Dict[str, CashBreakdownTrade] = {}
# #         for t in pending_qs:
# #             order_id = t.entry_order_id if t.status in ('PENDING_ENTRY', 'EXPIRED') else t.exit_order_id
# #             if order_id:
# #                 pending_order_ids.append(order_id)
# #                 order_id_to_trade_map[order_id] = t

# #         if not pending_order_ids:
# #             return

# #         try:
# #             order_status_map = _get_batch_order_statuses(self.kite, pending_order_ids)
# #         except TokenException:
# #             logger.critical("CBD: TokenException during reconciliation - stopping client")
# #             self.running = False
# #             return
# #         except Exception as e:
# #             logger.error("CBD: Error during batch reconciliation fetch: %s", e)
# #             return

# #         logger.debug("reconcile_trades: processing %d fetched orders", len(order_status_map))
# #         for order_id, last_order in order_status_map.items():
# #             try:
# #                 if not last_order:
# #                     continue
# #                 trade = order_id_to_trade_map.get(order_id)
# #                 if not trade:
# #                     logger.debug("reconcile_trades: no trade mapped for order_id=%s", order_id)
# #                     continue

# #                 broker_status = last_order.get('status')
# #                 is_entry = order_id == getattr(trade, 'entry_order_id', None)
# #                 logger.debug("reconcile_trades: order_id=%s trade_id=%s status=%s is_entry=%s", order_id, getattr(trade, 'id', None), broker_status, is_entry)

# #                 if is_entry:
# #                     # Entry reconciliation
# #                     if broker_status == 'COMPLETE':
# #                         filled_qty = int(last_order.get('filled_quantity', 0))
# #                         if filled_qty > 0:
# #                             executed_entry_price = float(last_order.get('average_price', 0.0))
# #                             quantity = filled_qty
# #                             # For shorts: risk per share = stop_level - executed_entry_price
# #                             risk_per_share = trade.stop_level - executed_entry_price
# #                             dynamic_target_level = executed_entry_price - (self.RISK_MULTIPLIER * risk_per_share)

# #                             trade.status = 'OPEN'
# #                             trade.entry_price = executed_entry_price
# #                             trade.quantity = quantity
# #                             trade.entry_time = timezone.now()
# #                             trade.target_level = dynamic_target_level
# #                             trade.save()

# #                             self.open_trades[trade.symbol] = trade
# #                             self.pending_trades.pop(trade.symbol, None)
# #                             redis_client.hdel(self.CB_SHORT_PENDING_HASH, trade.symbol)

# #                             logger.info("CBD: Entry reconciled and OPEN for %s entry=%.4f target=%.4f qty=%d", trade.symbol, executed_entry_price, dynamic_target_level, quantity)
# #                         else:
# #                             logger.warning("CBD: Entry COMPLETE but filled_qty=0 for trade %s", trade.id)

# #                     elif broker_status in ('REJECTED', 'CANCELLED', 'FAILED'):
# #                         if trade.status == 'PENDING_ENTRY':
# #                             self._rollback_trade_count()
# #                             logger.warning("CBD: Entry order %s failed/cancelled at broker. Counter rolled back.", order_id)

# #                         trade.status = 'FAILED_ENTRY'
# #                         trade.save()
# #                         self.pending_trades.pop(trade.symbol, None)
# #                         redis_client.srem(self.active_entries_set, trade.symbol)
# #                         redis_client.hdel(self.CB_SHORT_PENDING_HASH, trade.symbol)

# #                     elif broker_status == 'OPEN' and trade.status == 'EXPIRED':
# #                         # Broker still lists order as OPEN while we marked it EXPIRED locally; try cancelling
# #                         try:
# #                             self.kite.cancel_order(trade.entry_order_id)
# #                             logger.info("CBD: attempted manual re-cancel of lingering open entry order %s", trade.entry_order_id)
# #                         except Exception:
# #                             logger.debug("CBD: Failed re-cancellation attempt during reconciliation for %s", trade.symbol)

# #                 else:
# #                     # PENDING_EXIT handling
# #                     if broker_status == 'COMPLETE':
# #                         if int(last_order.get('filled_quantity', 0)) > 0:
# #                             trade.status = 'CLOSED'
# #                             trade.exit_price = float(last_order.get('average_price', 0.0))
# #                             trade.exit_time = timezone.now()
# #                             # For shorts: pnl = (entry_price - exit_price) * qty
# #                             pnl = (trade.entry_price - trade.exit_price) * trade.quantity
# #                             trade.pnl = pnl
# #                             trade.save()

# #                             redis_client.incrbyfloat(self.daily_pnl_key, pnl)

# #                             self.open_trades.pop(trade.symbol, None)
# #                             redis_client.srem(self.exiting_trades_set, trade.id)
# #                             redis_client.srem(self.active_entries_set, trade.symbol)

# #                             logger.info("CBD: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)
# #                         else:
# #                             logger.warning("CBD: Exit COMPLETE but filled_qty=0 for trade %s", trade.id)

# #                     elif broker_status in ('REJECTED', 'CANCELLED', 'FAILED'):
# #                         trade.status = 'OPEN'
# #                         trade.exit_order_id = None
# #                         trade.save()
# #                         redis_client.srem(self.exiting_trades_set, trade.id)
# #                         logger.warning("CBD: Exit order for %s failed; reverting to OPEN", trade.symbol)

# #             except TokenException as e:
# #                 logger.critical("CBD: TokenException while reconciling: %s", e)
# #                 self.running = False
# #                 break
# #             except Exception as e:
# #                 logger.exception("CBD: Error reconciling trade %s: %s", getattr(trade, 'id', 'unknown'), e)

# #     # -------------------- Monitoring & Exit rules --------------------
# #     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
# #         """Check account-level daily PnL limits and trigger force-square off if hit."""
# #         if not getattr(self.account, 'breakdown_pnl_exit_enabled', False):
# #             return
# #         try:
# #             realized = float(redis_client.get(self.daily_pnl_key) or 0.0)
# #         except Exception:
# #             realized = 0.0
# #             logger.exception("CBD: could not read daily pnl key")

# #         net_pnl = realized + unrealized_pnl
# #         profit_target = float(getattr(self.account, 'breakdown_pnl_profit_target_amount', float('inf')))
# #         stop_loss = -1 * float(getattr(self.account, 'breakdown_pnl_stop_loss_amount', float('inf')))

# #         logger.debug("CBD: PnL check realized=%.2f unrealized=%.2f net=%.2f target=%.2f stop=%.2f", realized, unrealized_pnl, net_pnl, profit_target, -stop_loss)

# #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# #             reason = (f"Daily Profit Target Reached (\u20B9{profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached (\u20B9{-stop_loss:.2f})")
# #             logger.warning("CBD: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
# #             redis_client.sadd(self.limit_reached_key, 'P&L_EXIT')
# #             self.force_square_off(reason)

# #     def monitor_trades(self) -> None:
# #         """Scan all OPEN trades and enforce SL/Target/Breakeven logic."""
# #         if not self.open_trades:
# #             return

# #         live_ohlc = self._get_live_ohlc()
# #         unrealized_pnl = 0.0

# #         now_time = dt.now(IST).time()
# #         square_off_time = getattr(self.account, 'breakdown_end_time', dt_time.max)
# #         if now_time >= square_off_time:
# #             logger.info("CBD: square-off time reached (now=%s), forcing square-off", now_time)
# #             self.force_square_off('Breakdown End Time Reached')
# #             return

# #         for symbol, trade in list(self.open_trades.items()):
# #             try:
# #                 if trade.status != 'OPEN' or redis_client.sismember(self.exiting_trades_set, trade.id):
# #                     continue

# #                 # Refresh DB snapshot of the trade to avoid stale state
# #                 try:
# #                     trade_latest = CashBreakdownTrade.objects.get(id=trade.id)
# #                     self.open_trades[symbol] = trade_latest
# #                     trade = trade_latest
# #                 except CashBreakdownTrade.DoesNotExist:
# #                     self.open_trades.pop(symbol, None)
# #                     continue

# #                 ltp_data = live_ohlc.get(symbol)
# #                 if not ltp_data:
# #                     continue
# #                 ltp = ltp_data.get('ltp', 0.0)

# #                 if trade.entry_price:
# #                     # For shorts unrealized pnl increases when price falls
# #                     unrealized_pnl += (trade.entry_price - ltp) * trade.quantity
# #                     risk_per_share = trade.stop_level - trade.entry_price
# #                 else:
# #                     risk_per_share = 0.0

# #                 # Breakeven trailing stop logic (move SL downwards to entry when profit > 1.25R)
# #                 if trade.entry_price and risk_per_share > 0:
# #                     breakeven_trigger_price = trade.entry_price - (self.BREAKEVEN_TRIGGER_R * risk_per_share)
# #                     if ltp <= breakeven_trigger_price and trade.stop_level > trade.entry_price:
# #                         new_stop_level = trade.entry_price
# #                         with transaction.atomic():
# #                             trade_to_update = CashBreakdownTrade.objects.select_for_update().get(id=trade.id)
# #                             if trade_to_update.stop_level > trade_to_update.entry_price:
# #                                 trade_to_update.stop_level = new_stop_level
# #                                 trade_to_update.save(update_fields=['stop_level', 'updated_at'])
# #                                 self.open_trades[symbol] = trade_to_update
# #                                 trade = trade_to_update
# #                                 logger.info("CBD: Breakeven Trigger (%.2fR) hit for %s - SL moved to entry (%.4f)", self.BREAKEVEN_TRIGGER_R, symbol, new_stop_level)
# #                             else:
# #                                 logger.debug("CBD: TSL trigger hit but DB update race prevented change for %s", symbol)

# #                 # Exit conditions: SL hit (LTP rises) or Target hit (LTP falls)
# #                 if ltp >= trade.stop_level:
# #                     logger.info("CBD: Short SL hit for %s ltp=%.4f stop=%.4f", symbol, ltp, trade.stop_level)
# #                     self.exit_trade(trade, ltp, 'Short SL Hit')
# #                     continue

# #                 if ltp <= trade.target_level:
# #                     logger.info("CBD: Short target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
# #                     self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
# #                     continue

# #             except Exception as e:
# #                 logger.exception("CBD: error monitoring trade %s: %s", getattr(trade, 'id', 'unknown'), e)

# #         # After scanning, check account-level P&L guards
# #         self._check_pnl_exit_conditions(unrealized_pnl)

# #     def exit_trade(self, trade: CashBreakdownTrade, ltp: Optional[float], reason: str) -> None:
# #         """Place exit BUY order for an OPEN short to close position."""
# #         if trade.status != 'OPEN':
# #             logger.debug("CBD: exit_trade called on non-OPEN trade %s status=%s", getattr(trade, 'id', None), trade.status)
# #             return
# #         if redis_client.sismember(self.exiting_trades_set, trade.id):
# #             logger.debug("CBD: exit already in progress for trade %s", trade.id)
# #             return

# #         try:
# #             order_resp = self._place_exit_order(trade)
# #             with transaction.atomic():
# #                 trade_to_update = CashBreakdownTrade.objects.select_for_update().get(id=trade.id)
# #                 trade_to_update.status = 'PENDING_EXIT'
# #                 trade_to_update.exit_reason = reason
# #                 trade_to_update.exit_order_id = order_resp.get('order_id') if isinstance(order_resp, dict) else None
# #                 trade_to_update.save()
# #                 redis_client.sadd(self.exiting_trades_set, trade_to_update.id)

# #             logger.info("CBD: EXIT PLACED for %s reason=%s order_id=%s", trade.symbol, reason, order_resp.get('order_id'))
# #         except TokenException:
# #             logger.critical("CBD: TokenException while placing exit for %s - stopping client", trade.symbol)
# #             self.running = False
# #         except Exception as e:
# #             logger.exception("CBD: Failed to place exit for %s: %s", trade.symbol, e)

# #     def force_square_off(self, reason: str) -> None:
# #         logger.info("CBD: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
# #         for symbol, trade in list(self.open_trades.items()):
# #             if trade.status == 'OPEN':
# #                 try:
# #                     self.exit_trade(trade, None, reason)
# #                     time.sleep(0.1)
# #                 except Exception:
# #                     logger.exception("CBD: Failed to square off %s", symbol)

# #     # -------------------- Redis PubSub listener --------------------
# #     def _subscribe_candles_thread(self) -> None:
# #         if not self.running:
# #             return
# #         pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
# #         try:
# #             pubsub.subscribe(CANDLE_CHANNEL)
# #             logger.info("CBD: Subscribed to %s", CANDLE_CHANNEL)
# #         except Exception:
# #             logger.exception("CBD: Failed to subscribe to candle channel")
# #             return

# #         for msg in pubsub.listen():
# #             if not self.running:
# #                 break
# #             try:
# #                 if not msg or msg.get('type') != 'message':
# #                     continue
# #                 raw = msg.get('data')
# #                 if isinstance(raw, bytes):
# #                     raw = raw.decode('utf-8')
# #                 payload = json.loads(raw)
# #                 if isinstance(payload, list) and payload:
# #                     payload = payload[0]

# #                 now_time = dt.now(IST).time()
# #                 if now_time >= getattr(self.account, 'breakdown_start_time', dt_time.min) and now_time <= getattr(self.account, 'breakdown_end_time', dt_time.max):
# #                     self._process_candle(payload)
# #             except Exception:
# #                 logger.exception("CBD: Error processing pubsub message")

# #     # -------------------- Main Run Loop --------------------
# #     def run(self) -> None:
# #         if not self.running:
# #             logger.warning("CashBreakdownClient.run called but client disabled for account=%s", getattr(self.account, 'id', None))
# #             return

# #         logger.info("CashBreakdownClient: starting for user=%s", self.account.user.username)
# #         self._daily_reset_trades()
# #         threading.Thread(target=self._subscribe_candles_thread, daemon=True, name='cbd_candle_sub').start()

# #         while self.running:
# #             try:
# #                 now_ts = time.time()
# #                 if now_ts - self.last_account_refresh_time >= ACCOUNT_REFRESH_INTERVAL_SECONDS:
# #                     self.account.refresh_from_db()
# #                     self.last_account_refresh_time = now_ts
# #                     logger.debug("CashBreakdownClient.run: refreshed account from DB")

# #                 self._try_enter_pending()
# #                 self.monitor_trades()

# #                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# #                     self.reconcile_trades()
# #                     self.last_reconcile_time = now_ts

# #                 if not getattr(self.account, 'is_breakdown_cash_active', True):
# #                     logger.warning("CBD: Strategy disabled for %s - stopping", self.account.user.username)
# #                     self.running = False

# #                 time.sleep(MAIN_LOOP_SLEEP)

# #             except Account.DoesNotExist:
# #                 logger.error("CBD: account no longer exists - stopping")
# #                 self.running = False
# #             except Exception as e:
# #                 logger.critical("CBD: Unhandled error in main loop: %s", e, exc_info=True)
# #                 self.running = False

# #         logger.info("CashBreakdownClient: stopped for user=%s", self.account.user.username)

# #     def stop(self) -> None:
# #         logger.info("CashBreakdownClient.stop called for account=%s", getattr(self.account, 'id', None))
# #         self.running = False

# #     # -------------------- Helper getters that can be mocked/tested --------------------
# #     def _get_live_ohlc(self) -> Dict[str, Any]:
# #         """Get cached live OHLC payload from Redis (or empty dict on failure)."""
# #         try:
# #             raw = redis_client.get(LIVE_OHLC_KEY)
# #             return json.loads(raw) if raw else {}
# #         except Exception:
# #             logger.exception("CBD: Failed to get live OHLC from Redis")
# #             return {}

# #     def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
# #         """Return a mapping of symbol -> number of closed trades for today (DB aggregate)."""
# #         try:
# #             today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
# #             closed_qs = CashBreakdownTrade.objects.filter(account=self.account, status='CLOSED', created_at__gte=today_start).values('symbol').annotate(count=models.Count('symbol'))
# #             return {item['symbol']: item['count'] for item in closed_qs}
# #         except Exception:
# #             logger.exception("CBD: _get_closed_trades_per_symbol failed")
# #             return {}

# """
# CashBreakdownClient (Short Selling Engine) - FINAL ROBUST VERSION (V8)
# - Data Pipeline: Consumes Redis Streams (XREAD) for guaranteed candle delivery.
# - Entry Logic: Uses broker-side Stop-Market SELL orders (ORDER_TYPE_SL_M) for instantaneous short entry.
# - State Management: Implements Redis Redundancy (CB_SHORT_PENDING_HASH) for pending trades.
# - Optimizations: High-speed monitoring (50ms) and batch reconciliation (0.2s).
# - Risk Control: Atomic global trade counter and robust rollback, with reversed logic.
# """

# import json
# import time
# import logging
# import threading
# from math import floor
# from datetime import datetime as dt, timedelta, date, time as dt_time
# from typing import Dict, Optional, Any, List

# import pytz
# from django.db import transaction, models
# from django.utils import timezone
# from django.conf import settings
# from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type, wait_fixed, RetryError
# from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# import redis

# # Assuming these models/utilities are available in your Django environment
# from trading.models import Account, CashBreakdownTrade
# from trading.utils import get_redis_connection, get_kite

# logger = logging.getLogger(__name__)
# IST = pytz.timezone("Asia/Kolkata")
# redis_client = get_redis_connection()

# # ---------------------------------------------------------------------------
# # Configuration constants
# # ---------------------------------------------------------------------------
# CANDLE_STREAM_KEY = 'candle_1m'  # The stream key used by the websocket producer
# LIVE_OHLC_KEY = getattr(settings, "BREAKDOWN_LIVE_OHLC_KEY", "live_ohlc_data")
# PREV_DAY_HASH = getattr(settings, "BREAKDOWN_PREV_DAY_HASH", "prev_day_ohlc")
# ENTRY_OFFSET_PCT = getattr(settings, "BREAKDOWN_ENTRY_OFFSET_PCT", 0.0001)
# STOP_OFFSET_PCT = getattr(settings, "BREAKDOWN_STOP_OFFSET_PCT", 0.0002)
# BREAKDOWN_MAX_CANDLE_PCT = getattr(settings, "BREAKDOWN_MAX_CANDLE_PCT", 0.007)

# # --- HARDCODED RISK MANAGEMENT PARAMETERS ---
# RISK_MULTIPLIER = 2.5
# BREAKEVEN_TRIGGER_R = 1.25
# MAX_MONITORING_MINUTES = 6

# RECONCILIATION_INTERVAL_SECONDS = 0.2
# ACCOUNT_REFRESH_INTERVAL_SECONDS = 60
# MAIN_LOOP_SLEEP = 0.05

# # ---------------------------------------------------------------------------
# # Utility Functions
# # ---------------------------------------------------------------------------

# @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05),
#        retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
# def _get_batch_order_statuses(kite, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
#     """Fetches order statuses in a batch using kite.orders()."""
#     if not all_pending_order_ids:
#         return {}
#     try:
#         all_orders = kite.orders()
#         status_map = {}
#         for order in all_orders:
#             if order and order.get('order_id'):
#                 status_map[str(order['order_id'])] = order
#         return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
#     except TokenException:
#         raise
#     except Exception as e:
#         logger.error(f"CBD: Batch order status fetch failed: {e}")
#         return {}


# def _get_prev_day_low(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
#     """Return the previous day low for `symbol` from Redis (or None)."""
#     try:
#         raw = redis_conn.hget(PREV_DAY_HASH, symbol)
#         if not raw:
#             return None
#         parsed = json.loads(raw)
#         return float(parsed.get("low")) if parsed.get("low") is not None else None
#     except Exception as e:
#         logger.exception("_get_prev_day_low: failed to read prev day low for %s: %s", symbol, e)
#         return None


# def _parse_candle_ts(ts_str: Optional[str]) -> dt:
#     """Parse ISO timestamp to timezone-aware IST datetime."""
#     if not ts_str:
#         return timezone.now()
#     try:
#         dt_obj = dt.fromisoformat(ts_str)
#         if dt_obj.tzinfo is None:
#             return IST.localize(dt_obj)
#         return dt_obj.astimezone(IST)
#     except Exception:
#         return timezone.now()


# def _default_json_serializer(obj):
#     if isinstance(obj, (date, dt)):
#         return obj.isoformat()
#     return str(obj)


# # ---------------------------------------------------------------------------
# # Main Client Class
# # ---------------------------------------------------------------------------

# class CashBreakdownClient:

#     MAX_TRADES_PER_STOCK = 2
#     DAILY_RESET_TIME = dt_time(20, 0, 0)
#     RISK_MULTIPLIER = 2.5
#     BREAKEVEN_TRIGGER_R = 1.25
#     MAX_MONITORING_MINUTES = 6

#     def __init__(self, account: Account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.running = True
#         self.last_reconcile_time = time.time()
#         self.last_account_refresh_time = 0.0
#         # State tracking
#         self.open_trades: Dict[str, CashBreakdownTrade] = {}
#         self.pending_trades: Dict[str, CashBreakdownTrade] = {}
#         self.today_str = dt.now(IST).date().isoformat()
#         # Stream management
#         self.last_stream_id = '0'

#         # Redis keys
#         self.limit_reached_key = f"breakdown_limit_reached:{self.account.id}:{self.today_str}"
#         self.trade_count_key = f"breakdown_trade_count:{self.account.id}:{self.today_str}"
#         self.active_entries_set = f"breakdown_active_entries:{self.account.id}"
#         self.exiting_trades_set = f"breakdown_exiting_trades:{self.account.id}"
#         self.daily_pnl_key = f"cbd_daily_realized_pnl:{self.account.id}:{self.today_str}"
#         # Redis Hash for PENDING_ENTRY Redundancy (Short Trades)
#         self.CB_SHORT_PENDING_HASH = f"cbd_pending_trades:{self.account.id}"

#         if not redis_client:
#             logger.error("CashBreakdownClient: Redis is unavailable; disabling client for account=%s", self.account)
#             self.running = False
#             return

#         self._load_trades_from_db()
#         logger.debug("CashBreakdownClient initialized for account %s", self.account)

#     # ------------------- Housekeeping & Data Loading -------------------

#     def _daily_reset_trades(self) -> None:
#         now_ist = dt.now(IST)
#         reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME
#         target_reset_date = now_ist.date()
#         if now_ist.time() < dt_time(0, 30):
#             target_reset_date = now_ist.date() - timedelta(days=1)
#         reset_flag_key = f"cbd_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

#         if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
#             logger.warning("CBD(%s): Performing daily reset for date=%s", self.account.user.username, target_reset_date)
#             try:
#                 CashBreakdownTrade.objects.filter(account=self.account).delete()
#                 with redis_client.pipeline() as pipe:
#                     pipe.delete(self.trade_count_key)
#                     pipe.delete(self.limit_reached_key)
#                     pipe.delete(self.active_entries_set)
#                     pipe.delete(self.exiting_trades_set)
#                     pipe.delete(self.daily_pnl_key)
#                     pipe.delete(self.CB_SHORT_PENDING_HASH)
#                     pipe.execute()
#                 self.open_trades.clear()
#                 self.pending_trades.clear()
#                 self.last_stream_id = '0'  # Reset stream pointer
#             except Exception as e:
#                 logger.critical("CBD(%s): Daily reset failed: %s", self.account.user.username, e, exc_info=True)
#                 redis_client.delete(reset_flag_key)

#     def _load_trades_from_db(self) -> None:
#         """Load active trades from DB and reconcile Redis status sets/hashes."""
#         try:
#             active_db = CashBreakdownTrade.objects.filter(
#                 account=self.account,
#                 status__in=["OPEN", "PENDING_EXIT", "PENDING_ENTRY"],
#             )
#             self.open_trades.clear()
#             self.pending_trades.clear()
#             symbols_to_monitor = []
#             exiting_ids = []

#             for trade in active_db:
#                 symbols_to_monitor.append(trade.symbol)
#                 if trade.status in ("OPEN", "PENDING_EXIT"):
#                     self.open_trades[trade.symbol] = trade
#                 if trade.status == "PENDING_ENTRY":
#                     self.pending_trades[trade.symbol] = trade
#                     self._ensure_redis_pending_entry(trade)  # Re-add to Redis hash if missing
#                 if trade.status == "PENDING_EXIT":
#                     exiting_ids.append(trade.id)

#             with redis_client.pipeline() as pipe:
#                 pipe.delete(self.active_entries_set)
#                 pipe.delete(self.exiting_trades_set)
#                 if symbols_to_monitor:
#                     pipe.sadd(self.active_entries_set, *symbols_to_monitor)
#                 if exiting_ids:
#                     pipe.sadd(self.exiting_trades_set, *exiting_ids)
#                 pipe.execute()
#         except Exception as e:
#             logger.exception("CBD(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

#     def _ensure_redis_pending_entry(self, trade: CashBreakdownTrade):
#         """Writes trade essentials to Redis Hash if they are not already there."""
#         if not trade.entry_order_id or not trade.candle_ts:
#             return
#         if redis_client.hexists(self.CB_SHORT_PENDING_HASH, trade.symbol):
#             return

#         payload = {
#             'db_id': trade.id,
#             'order_id': trade.entry_order_id,
#             'candle_ts': trade.candle_ts.isoformat() if trade.candle_ts else None,
#             'entry_level': trade.entry_level,
#             'stop_level': trade.stop_level,
#         }
#         try:
#             redis_client.hset(self.CB_SHORT_PENDING_HASH, trade.symbol, json.dumps(payload, default=_default_json_serializer))
#         except Exception:
#             logger.exception("CBD: Failed to set Redis pending entry for %s.", trade.symbol)

#     def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
#         today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
#         closed_qs = CashBreakdownTrade.objects.filter(
#             account=self.account, status="CLOSED", created_at__gte=today_start
#         ).values("symbol").annotate(count=models.Count("symbol"))
#         return {item["symbol"]: item["count"] for item in closed_qs}

#     def _get_live_ohlc(self) -> Dict[str, Any]:
#         try:
#             raw = redis_client.get(LIVE_OHLC_KEY)
#             return json.loads(raw) if raw else {}
#         except Exception:
#             return {}

#     # ------------------- Limit Management -------------------

#     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException,)))
#     def _check_and_increment_trade_count(self, symbol: str) -> bool:
#         max_trades_total = getattr(self.account, "breakdown_max_total_trades", 9999)
#         current_count = int(redis_client.get(self.trade_count_key) or 0)
#         logger.info("CBD: ATOMIC CHECK: %s. Current Count: %d, Max Limit: %d", symbol, current_count, max_trades_total)

#         lua_script = """
#         local total_key = KEYS[1]; local max_total = tonumber(ARGV[1])
#         local total_count = tonumber(redis.call('GET', total_key) or 0)
#         if total_count >= max_total then return 0 end
#         redis.call('INCR', total_key); redis.call('EXPIRE', total_key, 86400); return 1
#         """
#         try:
#             return bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))
#         except redis.exceptions.ConnectionError:
#             return False

#     def _rollback_trade_count(self) -> None:
#         try:
#             current_count = int(redis_client.get(self.trade_count_key) or 0)
#             if current_count > 0:
#                 redis_client.decr(self.trade_count_key)
#                 logger.info("CBD: ROLLEDBACK trade count for account %s. New count: %d", self.account.id, current_count - 1)
#         except Exception as e:
#             logger.warning("CBD: Failed to rollback trade count: %s", e)

#     # ------------------- Order Placement -------------------
#     def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
#         """Calculate number of shares for a short position such that max loss <= account setting.

#         For short positions risk per share is (SL - Entry).
#         max_loss_amount is stored on the Account as breakdown_per_trade_sl_amount.
#         """
#         try:
#             max_loss_amount = float(self.account.breakdown_per_trade_sl_amount)
#         except Exception:
#             logger.exception("CBD: Invalid breakdown_per_trade_sl_amount for account %s", self.account)
#             return 0

#         # For short: SL is above entry price, so risk = sl_price - entry_price
#         risk_per_share = abs(sl_price - entry_price)
#         if risk_per_share <= 0.001:
#             logger.warning("CBD: Risk per share too small (%.6f). Aborting qty calc.", risk_per_share)
#             return 0

#         qty = floor(max_loss_amount / risk_per_share)
#         qty = max(0, int(qty))
#         logger.debug("CBD: Calculated qty=%d (risk_per_share=%.6f, max_loss=%.2f)", qty, risk_per_share, max_loss_amount)
#         return qty
#     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
#     def _kite_place_order(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
#         core_kwargs = {
#             "tradingsymbol": symbol, "quantity": quantity, "transaction_type": transaction_type,
#             "product": self.kite.PRODUCT_MIS, "order_type": self.kite.ORDER_TYPE_MARKET,
#             "exchange": self.kite.EXCHANGE_NSE, "variety": self.kite.VARIETY_REGULAR,
#         }
#         core_kwargs.update(kwargs)
#         response = self.kite.place_order(**core_kwargs)
#         if isinstance(response, dict) and response.get('order_id'):
#             return response
#         raise GeneralException("Order placement succeeded but failed to return order_id.")

#     def _place_stop_market_entry_order(self, symbol: str, quantity: int, trigger_price: float) -> Any:
#         """Place a Stop Market SELL order (SL-M) for short entry (price must fall below trigger)."""
#         return self._kite_place_order(
#             symbol=symbol, quantity=quantity, transaction_type="SELL",
#             order_type=self.kite.ORDER_TYPE_SLM, trigger_price=round(trigger_price, 2)
#         )

#     def _place_exit_order(self, trade: CashBreakdownTrade) -> Any:
#         """Place a market BUY order to close a short position."""
#         return self._kite_place_order(
#             symbol=trade.symbol, quantity=trade.quantity, transaction_type="BUY",
#             order_type=self.kite.ORDER_TYPE_MARKET
#         )

#     # ------------------- Candle processing & entry creation -------------------
#     def _cleanup_symbol_state(self, symbol: str):
#         """Removes symbol from active monitoring lists and memory."""
#         try:
#             redis_client.srem(self.active_entries_set, symbol)
#             redis_client.hdel(self.CB_SHORT_PENDING_HASH, symbol)
#         except Exception:
#             logger.exception("CBD: Failed during cleanup of Redis keys for %s", symbol)
#         self.pending_trades.pop(symbol, None)

#     def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
#         symbol = candle_payload.get("symbol")
#         if not symbol:
#             return

#         # 1. Pre-checks against active/limit state
#         try:
#             if redis_client.sismember(self.active_entries_set, symbol):
#                 return
#         except Exception:
#             return

#         if self._get_closed_trades_per_symbol().get(symbol, 0) >= self.MAX_TRADES_PER_STOCK:
#             return

#         prev_low = _get_prev_day_low(redis_client, symbol)
#         if prev_low is None:
#             return

#         try:
#             low = float(candle_payload.get("low") or 0.0)
#             high = float(candle_payload.get("high") or 0.0)
#             vol = int(candle_payload.get("volume") or 0)
#             candle_open = float(candle_payload.get("open") or 0.0)
#             candle_close = float(candle_payload.get("close") or 0.0)
#             candle_ts = _parse_candle_ts(candle_payload.get("ts"))
#         except Exception:
#             logger.exception("CBD: Invalid candle payload for %s", symbol)
#             return

#         ref_price = candle_close if candle_close > 0 else (low if low > 0 else 1.0)

#         # --- Entry Filters (Short/Breakdown logic) ---
#         if not (candle_close < candle_open):
#             return
#         if not (candle_open > prev_low > candle_close):
#             return
#         if not (low < prev_low):
#             return

#         size_pct = (high - low) / ref_price if ref_price else 0.0
#         if size_pct > BREAKDOWN_MAX_CANDLE_PCT:
#             return

#         volume_price = vol * ref_price
#         if volume_price <= getattr(self.account, "breakdown_volume_price_threshold", 0):
#             return

#         # Compute Stop-Market Entry / stop / tentative target (REVERSED LOGIC)
#         entry_level = low * (1.0 - ENTRY_OFFSET_PCT)  # Trigger below candle low
#         stop_level = high + (high * STOP_OFFSET_PCT)  # Stop above candle high
#         stop_distance_prelim = stop_level - entry_level
#         target_level_prelim = entry_level - (self.RISK_MULTIPLIER * stop_distance_prelim)

#         # 3. Calculate Quantity and Check Global Trade Count ATOMICALLY
#         quantity = self._calculate_quantity(entry_level, stop_level) if hasattr(self, '_calculate_quantity') else 0
#         if quantity <= 0:
#             return
#         if not self._check_and_increment_trade_count(symbol):
#             return  # Limit check

#         # 4. Place Stop-Market SELL Entry Order
#         order_id = None
#         try:
#             order_id_raw = self._place_stop_market_entry_order(symbol, quantity, entry_level)
#             order_id = order_id_raw['order_id']
#         except Exception as e:
#             logger.exception("CBD: CRITICAL: Entry Stop Order FAILED for %s. Rolling back trade count.", symbol)
#             self._rollback_trade_count()
#             return

#         # 5. Store PENDING_ENTRY trade to DB AND Redis ATOMICALLY (Redundancy)
#         try:
#             with transaction.atomic():
#                 rec = CashBreakdownTrade.objects.create(
#                     user=self.account.user, account=self.account, symbol=symbol,
#                     candle_ts=candle_ts, candle_open=candle_open, candle_high=high, candle_low=low,
#                     candle_close=candle_close, candle_volume=vol, prev_day_low=prev_low,
#                     entry_level=round(entry_level, 6), stop_level=round(stop_level, 6),
#                     target_level=round(target_level_prelim, 6), volume_price=volume_price,
#                     status="PENDING_ENTRY", quantity=quantity, entry_order_id=order_id,
#                 )
#                 redis_payload = {
#                     'db_id': rec.id, 'order_id': order_id,
#                     'candle_ts': candle_ts.isoformat(),
#                     'entry_level': entry_level, 'stop_level': stop_level,
#                 }
#                 redis_client.hset(self.CB_SHORT_PENDING_HASH, symbol, json.dumps(redis_payload, default=_default_json_serializer))

#                 self.pending_trades[symbol] = rec
#                 redis_client.sadd(self.active_entries_set, symbol)
#                 logger.info("CBD: Registered PENDING_ENTRY (DB + REDIS) %s (db_id=%s, trigger=%.4f)", symbol, rec.id, entry_level)
#         except Exception as e:
#             logger.critical("CBD: Order placed (%s), but DB/Redis SAVE FAILED for %s: %s. Monitoring integrity compromised. Rolling back counter.", order_id, symbol, e)
#             self._rollback_trade_count()

#     def _try_enter_pending(self) -> None:
#         """Monitor PENDING_ENTRY trades for expiry or if LTP rises above stop level."""
#         if not self.pending_trades:
#             return
#         live_ohlc = self._get_live_ohlc()
#         to_remove = []
#         now = dt.now(IST)

#         for symbol, trade in list(self.pending_trades.items()):
#             ltp_data = live_ohlc.get(symbol)
#             ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0
#             cancel_reason = None

#             # --- 6-minute expiry check ---
#             if trade.candle_ts:
#                 expiry_dt = trade.candle_ts + timedelta(minutes=self.MAX_MONITORING_MINUTES)
#                 if now > expiry_dt:
#                     cancel_reason = "Expired (6-minute limit reached)"

#             # If LTP rises above SL -> expire the pending trade (Invalid setup)
#             if cancel_reason is None and ltp > trade.stop_level and trade.status == "PENDING_ENTRY":
#                 cancel_reason = f"LTP rose above stop level (ltp={ltp:.3f} > stop={trade.stop_level:.3f})"

#             # --- Execute Cancellation ---
#             if cancel_reason:
#                 if trade.entry_order_id:
#                     try:
#                         self.kite.cancel_order(trade.entry_order_id)
#                     except Exception as e:
#                         logger.error("CBD: Failed to cancel order %s for %s: %s. Status TBD by reconciliation.", trade.entry_order_id, trade.symbol, e)

#                 try:
#                     with transaction.atomic():
#                         trade.status = "EXPIRED"
#                         trade.save()
#                         self._rollback_trade_count()
#                     self._cleanup_symbol_state(symbol)  # Use centralized cleanup function
#                 except Exception:
#                     logger.exception("CBD: Could not mark trade EXPIRED or clean up for %s", symbol)

#                 to_remove.append(symbol)
#                 continue

#         for symbol in to_remove:
#             self.pending_trades.pop(symbol, None)


#     # ------------------- Reconciliation (High Speed) -------------------
#     @transaction.atomic
#     def reconcile_trades(self) -> None:
#         pending_qs = CashBreakdownTrade.objects.select_for_update().filter(
#             account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT", "EXPIRED"]
#         )
#         if not pending_qs.exists():
#             return

#         pending_order_ids = []
#         order_id_to_trade_map = {}
#         for t in pending_qs:
#             order_id = t.entry_order_id if t.status in ("PENDING_ENTRY", "EXPIRED") else t.exit_order_id
#             if order_id:
#                 pending_order_ids.append(order_id)
#                 order_id_to_trade_map[order_id] = t
#         if not pending_order_ids:
#             return

#         try:
#             order_status_map = _get_batch_order_statuses(self.kite, pending_order_ids)
#         except TokenException:
#             logger.critical("CBD: TokenException during batch reconciliation. Stopping client.")
#             self.running = False
#             return
#         except Exception as e:
#             logger.error("CBD: Error during batch reconciliation fetch: %s", e)
#             return

#         for order_id, last_order in order_status_map.items():
#             try:
#                 if not last_order:
#                     continue
#                 trade = order_id_to_trade_map.get(order_id)
#                 if not trade:
#                     continue
#                 broker_status = last_order.get('status')
#                 is_entry = order_id == trade.entry_order_id

#                 if is_entry:
#                     # --- Entry Reconciliation ---
#                     if broker_status == "COMPLETE":
#                         filled_qty = int(last_order.get("filled_quantity", 0))
#                         if filled_qty > 0:
#                             executed_entry_price = float(last_order.get("average_price", 0.0))
#                             quantity = filled_qty
#                             risk_per_share = trade.stop_level - executed_entry_price  # Reversed SL calc (SL - Entry)
#                             dynamic_target_level = executed_entry_price - (self.RISK_MULTIPLIER * risk_per_share)  # Reversed Target calc

#                             trade.status = "OPEN"
#                             trade.entry_price = executed_entry_price
#                             trade.quantity = quantity
#                             trade.entry_time = timezone.now()
#                             trade.target_level = dynamic_target_level
#                             trade.save()

#                             self.open_trades[trade.symbol] = trade
#                             self._cleanup_symbol_state(trade.symbol)  # Final cleanup after fill
#                             logger.info("CBD: Entry reconciled and OPEN for %s entry=%.4f target=%.4f", trade.symbol, executed_entry_price, dynamic_target_level)

#                     elif broker_status in ("REJECTED", "CANCELLED", "FAILED"):
#                         if trade.status == "PENDING_ENTRY":
#                             self._rollback_trade_count()
#                         trade.status = "FAILED_ENTRY"
#                         trade.save()
#                         self._cleanup_symbol_state(trade.symbol)
#                         logger.warning("CBD: Entry order %s failed/cancelled at broker. Counter rolled back.", order_id)

#                     elif broker_status == "OPEN" and trade.status == "EXPIRED":
#                         try:
#                             self.kite.cancel_order(trade.entry_order_id)
#                         except Exception:
#                             logger.debug("CBD: Failed re-cancellation attempt during reconciliation.")

#                 else:  # PENDING_EXIT handling
#                     if broker_status == "COMPLETE":
#                         if int(last_order.get("filled_quantity", 0)) > 0:
#                             trade.status = "CLOSED"
#                             trade.exit_price = float(last_order.get("average_price", 0.0))
#                             trade.exit_time = timezone.now()
#                             pnl = (trade.entry_price - trade.exit_price) * trade.quantity  # Reversed PnL calc (Entry - Exit)
#                             trade.pnl = pnl
#                             trade.save()
#                             try:
#                                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
#                             except Exception:
#                                 logger.exception("CBD: failed to increment daily pnl in redis")
#                             self.open_trades.pop(trade.symbol, None)
#                             try:
#                                 redis_client.srem(self.exiting_trades_set, trade.id)
#                                 redis_client.srem(self.active_entries_set, trade.symbol)
#                             except Exception:
#                                 pass
#                             logger.info("CBD: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)

#                     elif broker_status in ("REJECTED", "CANCELLED", "FAILED"):
#                         trade.status = "OPEN"
#                         trade.exit_order_id = None
#                         trade.save()
#                         try:
#                             redis_client.srem(self.exiting_trades_set, trade.id)
#                         except Exception:
#                             pass
#                         logger.warning("CBD: Exit order for %s failed; reverting to OPEN", trade.symbol)

#             except TokenException as e:
#                 logger.critical("CBD: TokenException while reconciling: %s", e)
#                 self.running = False
#                 break
#             except Exception as e:
#                 logger.exception("CBD: Error reconciling trade %s: %s", getattr(trade, 'id', 'unknown'), e)

#     # ------------------- Monitoring & Exits -------------------
#     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
#         if not getattr(self.account, "breakdown_pnl_exit_enabled", False):
#             return
#         try:
#             realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
#         except Exception:
#             realized_pnl = 0.0
#         net_pnl = realized_pnl + unrealized_pnl
#         profit_target = getattr(self.account, "breakdown_pnl_profit_target_amount", float("inf"))
#         stop_loss = -1 * getattr(self.account, "breakdown_pnl_stop_loss_amount", float("inf"))

#         if net_pnl >= profit_target or net_pnl <= stop_loss:
#             reason = (f"Daily Profit Target Reached (\u20B9{profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached (\u20B9{-stop_loss:.2f})")
#             logger.warning("CBD: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
#             try:
#                 redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
#             except Exception:
#                 pass
#             self.force_square_off(reason)

#     def monitor_trades(self) -> None:
#         if not self.open_trades:
#             return
#         live_ohlc = self._get_live_ohlc()
#         unrealized_pnl = 0.0
#         now_time = dt.now(IST).time()
#         square_off_time = getattr(self.account, 'breakdown_end_time', dt_time(15, 30))
#         if now_time >= square_off_time:
#             self.force_square_off("Breakdown End Time Reached")
#             return

#         for symbol, trade in list(self.open_trades.items()):
#             if trade.status != "OPEN":
#                 continue
#             try:
#                 if redis_client.sismember(self.exiting_trades_set, trade.id):
#                     continue
#             except Exception:
#                 pass

#             try:
#                 trade_latest = CashBreakdownTrade.objects.get(id=trade.id)
#                 self.open_trades[symbol] = trade_latest
#                 trade = trade_latest
#             except CashBreakdownTrade.DoesNotExist:
#                 self.open_trades.pop(symbol, None)
#                 continue

#             ltp_data = live_ohlc.get(symbol)
#             if not ltp_data:
#                 continue
#             ltp = ltp_data.get("ltp", 0.0)

#             if trade.entry_price:
#                 unrealized_pnl += (trade.entry_price - ltp) * trade.quantity  # Reversed PnL calc
#                 risk_per_share = trade.stop_level - trade.entry_price
#             else:
#                 risk_per_share = 0.0

#             # --- Breakeven TSL (1:1.25 R:R) Logic (Move SL DOWN to entry level) ---
#             if trade.entry_price and risk_per_share > 0:
#                 breakeven_trigger_price = trade.entry_price - (self.BREAKEVEN_TRIGGER_R * risk_per_share)

#                 if ltp <= breakeven_trigger_price and trade.stop_level > trade.entry_price:  # Price fell, move SL
#                     new_stop_level = trade.entry_price
#                     with transaction.atomic():
#                         trade_to_update = CashBreakdownTrade.objects.select_for_update().get(id=trade.id)
#                         if trade_to_update.stop_level > trade_to_update.entry_price:
#                             trade_to_update.stop_level = new_stop_level
#                             trade_to_update.save(update_fields=['stop_level', 'updated_at'])
#                             self.open_trades[symbol] = trade_to_update
#                             trade = trade_to_update
#                             logger.info("CBD: Breakeven Trigger (%.2fR) Hit for %s. SL moved to Entry (%.4f).", self.BREAKEVEN_TRIGGER_R, symbol, new_stop_level)

#             # Exit Condition 1: Stop Loss Hit (LTP Rises)
#             if ltp >= trade.stop_level:
#                 self.exit_trade(trade, ltp, "Short SL Hit")
#                 continue

#             # Exit Condition 2: Target Hit (LTP Falls)
#             if ltp <= trade.target_level:
#                 self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
#                 continue

#         self._check_pnl_exit_conditions(unrealized_pnl)

#     def exit_trade(self, trade: CashBreakdownTrade, ltp: Optional[float], reason: str) -> None:
#         if trade.status != "OPEN":
#             return
#         try:
#             if redis_client.sismember(self.exiting_trades_set, trade.id):
#                 return
#         except Exception:
#             pass

#         try:
#             order_id_raw = self._place_exit_order(trade)
#             with transaction.atomic():
#                 trade_to_update = CashBreakdownTrade.objects.select_for_update().get(id=trade.id)
#                 trade_to_update.status = "PENDING_EXIT"
#                 trade_to_update.exit_reason = reason
#                 trade_to_update.exit_order_id = order_id_raw['order_id']
#                 trade_to_update.save()
#                 try:
#                     redis_client.sadd(self.exiting_trades_set, trade_to_update.id)
#                 except Exception:
#                     pass
#             logger.info("CBD: EXIT PLACED for %s reason=%s order_id=%s", trade.symbol, reason, order_id_raw['order_id'])
#         except Exception as e:
#             logger.exception("CBD: Failed to place exit for %s: %s", trade.symbol, e)

#     def force_square_off(self, reason: str) -> None:
#         logger.info("CBD: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
#         for symbol, trade in list(self.open_trades.items()):
#             if trade.status == "OPEN":
#                 try:
#                     self.exit_trade(trade, None, reason)
#                     time.sleep(0.1)
#                 except Exception:
#                     logger.exception("CBD: Failed to square off %s", symbol)

#     # ------------------- Redis Stream Listener -------------------
#     def _subscribe_candles_stream(self) -> None:
#         """Background thread that uses XREAD to consume the durable candle stream."""
#         if not self.running:
#             return

#         logger.info("CBD: Starting Stream listener on %s from ID %s", CANDLE_STREAM_KEY, self.last_stream_id)

#         while self.running:
#             try:
#                 # XREAD blocks until new messages arrive or timeout (200ms)
#                 messages = redis_client.xread(
#                     {CANDLE_STREAM_KEY: self.last_stream_id},
#                     count=100, block=200
#                 )

#                 if not messages:
#                     continue

#                 for stream, entries in messages:
#                     for msg_id, data in entries:
#                         # msg_id (bytes) may be like b'158254...-0'
#                         if isinstance(msg_id, (bytes, bytearray)):
#                             try:
#                                 self.last_stream_id = msg_id.decode('utf-8')
#                             except Exception:
#                                 self.last_stream_id = str(msg_id)
#                         else:
#                             self.last_stream_id = str(msg_id)

#                         # Candle data is nested inside the 'data' field as a JSON string
#                         try:
#                             raw_payload = None
#                             if isinstance(data, dict) and b'data' in data:
#                                 raw_payload = data[b'data'].decode('utf-8')
#                             elif isinstance(data, dict) and 'data' in data:
#                                 raw_payload = data['data']

#                             if raw_payload:
#                                 payload = json.loads(raw_payload)

#                                 now_time = dt.now(IST).time()
#                                 start_time = getattr(self.account, 'breakdown_start_time', dt_time(9, 15))
#                                 end_time = getattr(self.account, 'breakdown_end_time', dt_time(15, 30))

#                                 if now_time >= start_time and now_time <= end_time:
#                                     self._process_candle(payload)
#                         except Exception:
#                             logger.exception("CBD: Failed to decode/process one stream entry. Continuing...")

#             except Exception:
#                 logger.exception("CBD: Error processing Redis Stream message. Retrying read...")

#     def run(self) -> None:
#         if not self.running:
#             return
#         logger.info("CashBreakdownClient: starting for user=%s", self.account.user.username)
#         self._daily_reset_trades()
#         # Start the stream consumer thread
#         threading.Thread(target=self._subscribe_candles_stream, daemon=True, name="cbd_candle_stream").start()

#         while self.running:
#             try:
#                 now_ts = time.time()

#                 if now_ts - self.last_account_refresh_time >= ACCOUNT_REFRESH_INTERVAL_SECONDS:
#                     self.account.refresh_from_db()
#                     self.last_account_refresh_time = now_ts

#                 self._try_enter_pending()
#                 self.monitor_trades()

#                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
#                     self.reconcile_trades()
#                     self.last_reconcile_time = now_ts

#                 if not getattr(self.account, "is_breakdown_cash_active", True):
#                     self.running = False

#                 time.sleep(MAIN_LOOP_SLEEP)

#             except Account.DoesNotExist:
#                 logger.error("CBD: Account no longer exists - stopping thread")
#                 self.running = False
#             except Exception as e:
#                 logger.critical("CBD: Unhandled error in main loop: %s", e, exc_info=True)
#                 self.running = False

#         logger.info("CashBreakdownClient: stopped for user=%s", self.account.user.username)

#     def stop(self) -> None:
#         self.running = False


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
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type, wait_fixed, RetryError
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
import redis

from trading.models import Account, CashBreakdownTrade
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# ---------------------------------------------------------------------------
# Configuration constants
# ---------------------------------------------------------------------------
CANDLE_STREAM_KEY = 'candle_1m'  # The stream key used by the websocket producer
LIVE_OHLC_KEY = getattr(settings, "BREAKDOWN_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKDOWN_PREV_DAY_HASH", "prev_day_ohlc")
ENTRY_OFFSET_PCT = getattr(settings, "BREAKDOWN_ENTRY_OFFSET_PCT", 0.0001)
STOP_OFFSET_PCT = getattr(settings, "BREAKDOWN_STOP_OFFSET_PCT", 0.0002)
BREAKDOWN_MAX_CANDLE_PCT = getattr(settings, "BREAKDOWN_MAX_CANDLE_PCT", 0.007)

# --- HARDCODED RISK MANAGEMENT PARAMETERS ---
RISK_MULTIPLIER = 2.5
BREAKEVEN_TRIGGER_R = 1.25
MAX_MONITORING_MINUTES = 6

RECONCILIATION_INTERVAL_SECONDS = 0.2
ACCOUNT_REFRESH_INTERVAL_SECONDS = 60
MAIN_LOOP_SLEEP = 0.05

# ---------------------------------------------------------------------------
# Utility Functions
# ---------------------------------------------------------------------------

def round_price_to_tick(price: float, tick_size: float = 0.05) -> float:
    """Rounds a floating point price to the nearest multiple of the tick size."""
    if tick_size <= 0:
        return price
    return round(round(price / tick_size) * tick_size, 2)

@retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05),
        retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
def _get_batch_order_statuses(kite, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Fetches order statuses in a batch using kite.orders()."""
    if not all_pending_order_ids:
        return {}
    try:
        all_orders = kite.orders()
        status_map = {}
        for order in all_orders:
            if order and order.get('order_id'):
                status_map[str(order['order_id'])] = order
        return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
    except TokenException:
        raise
    except Exception as e:
        logger.error(f"CBD: Batch order status fetch failed: {e}")
        return {}


def _get_prev_day_low(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
    """Return the previous day low for `symbol` from Redis (or None)."""
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            return None
        parsed = json.loads(raw)
        return float(parsed.get("low")) if parsed.get("low") is not None else None
    except Exception as e:
        logger.exception("_get_prev_day_low: failed to read prev day low for %s: %s", symbol, e)
        return None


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


def _default_json_serializer(obj):
    if isinstance(obj, (date, dt)):
        return obj.isoformat()
    return str(obj)


# ---------------------------------------------------------------------------
# Main Client Class
# ---------------------------------------------------------------------------

class CashBreakdownClient:

    MAX_TRADES_PER_STOCK = 2
    DAILY_RESET_TIME = dt_time(20, 0, 0)
    RISK_MULTIPLIER = 2.5
    BREAKEVEN_TRIGGER_R = 1.25
    MAX_MONITORING_MINUTES = 6

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()
        self.last_account_refresh_time = 0.0
        # State tracking
        self.open_trades: Dict[str, CashBreakdownTrade] = {}
        self.pending_trades: Dict[str, CashBreakdownTrade] = {}
        self.today_str = dt.now(IST).date().isoformat()
        # Stream management
        self.last_stream_id = '0'

        # Redis keys
        self.limit_reached_key = f"breakdown_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"breakdown_trade_count:{self.account.id}:{self.today_str}"
        self.active_entries_set = f"breakdown_active_entries:{self.account.id}"
        self.exiting_trades_set = f"breakdown_exiting_trades:{self.account.id}"
        self.daily_pnl_key = f"cbd_daily_realized_pnl:{self.account.id}:{self.today_str}"
        # Redis Hash for PENDING_ENTRY Redundancy (Short Trades)
        self.CB_SHORT_PENDING_HASH = f"cbd_pending_trades:{self.account.id}"

        if not redis_client:
            logger.error("CashBreakdownClient: Redis is unavailable; disabling client for account=%s", self.account)
            self.running = False
            return

        self._load_trades_from_db()
        logger.debug("CashBreakdownClient initialized for account %s", self.account)

    # FIX: Added required quantity calculation
    def _calculate_quantity(self, entry_price: float, stop_level: float) -> int:
        """
        Calculates the maximum quantity for SHORT SELL based on Max SL Amount and risk per share.
        Risk Per Share = Stop Level - Entry Price.
        """
        max_sl_amount = getattr(self.account, "breakdown_per_trade_sl_amount", 1000)
        risk_per_share = stop_level - entry_price
        
        if risk_per_share <= 0:
            logger.warning("CBD: Risk per share is zero or negative (entry=%.4f, stop=%.4f). Quantity set to 0.", entry_price, stop_level)
            return 0

        try:
            calculated_qty = floor(max_sl_amount / risk_per_share)
            return max(1, calculated_qty)
        except Exception as e:
            logger.error("CBD: Error calculating quantity: %s", e)
            return 0

    # ------------------- Housekeeping & Data Loading -------------------

    def _daily_reset_trades(self) -> None:
        now_ist = dt.now(IST)
        reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME
        target_reset_date = now_ist.date()
        if now_ist.time() < dt_time(0, 30):
            target_reset_date = now_ist.date() - timedelta(days=1)
        reset_flag_key = f"cbd_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

        if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
            logger.warning("CBD(%s): Performing daily reset for date=%s", self.account.user.username, target_reset_date)
            try:
                CashBreakdownTrade.objects.filter(account=self.account).delete()
                with redis_client.pipeline() as pipe:
                    pipe.delete(self.trade_count_key)
                    pipe.delete(self.limit_reached_key)
                    pipe.delete(self.active_entries_set)
                    pipe.delete(self.exiting_trades_set)
                    pipe.delete(self.daily_pnl_key)
                    pipe.delete(self.CB_SHORT_PENDING_HASH)
                    pipe.execute()
                self.open_trades.clear()
                self.pending_trades.clear()
                self.last_stream_id = '0'  # Reset stream pointer
            except Exception as e:
                logger.critical("CBD(%s): Daily reset failed: %s", self.account.user.username, e, exc_info=True)
                redis_client.delete(reset_flag_key)

    def _load_trades_from_db(self) -> None:
        """Load active trades from DB and reconcile Redis status sets/hashes."""
        try:
            active_db = CashBreakdownTrade.objects.filter(
                account=self.account,
                status__in=["OPEN", "PENDING_EXIT", "PENDING_ENTRY"],
            )
            self.open_trades.clear()
            self.pending_trades.clear()
            symbols_to_monitor = []
            exiting_ids = []

            for trade in active_db:
                symbols_to_monitor.append(trade.symbol)
                if trade.status in ("OPEN", "PENDING_EXIT"):
                    self.open_trades[trade.symbol] = trade
                if trade.status == "PENDING_ENTRY":
                    self.pending_trades[trade.symbol] = trade
                    self._ensure_redis_pending_entry(trade)  # Re-add to Redis hash if missing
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
        except Exception as e:
            logger.exception("CBD(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

    def _ensure_redis_pending_entry(self, trade: CashBreakdownTrade):
        """Writes trade essentials to Redis Hash if they are not already there."""
        if not trade.entry_order_id or not trade.candle_ts:
            return
        if redis_client.hexists(self.CB_SHORT_PENDING_HASH, trade.symbol):
            return

        payload = {
            'db_id': trade.id,
            'order_id': trade.entry_order_id,
            'candle_ts': trade.candle_ts.isoformat(),
            'entry_level': trade.entry_level,
            'stop_level': trade.stop_level,
        }
        try:
            redis_client.hset(self.CB_SHORT_PENDING_HASH, trade.symbol, json.dumps(payload, default=_default_json_serializer))
        except Exception:
            logger.exception("CBD: Failed to set Redis pending entry for %s.", trade.symbol)

    def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        closed_qs = CashBreakdownTrade.objects.filter(
            account=self.account, status="CLOSED", created_at__gte=today_start
        ).values("symbol").annotate(count=models.Count("symbol"))
        return {item["symbol"]: item["count"] for item in closed_qs}

    def _get_live_ohlc(self) -> Dict[str, Any]:
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            return json.loads(raw) if raw else {}
        except Exception:
            return {}

    # ------------------- Limit Management -------------------

    @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException,)))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        max_trades_total = getattr(self.account, "breakdown_max_total_trades", 9999)
        current_count = int(redis_client.get(self.trade_count_key) or 0)
        logger.info("CBD: ATOMIC CHECK: %s. Current Count: %d, Max Limit: %d", symbol, current_count, max_trades_total)

        lua_script = """
        local total_key = KEYS[1]; local max_total = tonumber(ARGV[1])
        local total_count = tonumber(redis.call('GET', total_key) or 0)
        if total_count >= max_total then return 0 end
        redis.call('INCR', total_key); redis.call('EXPIRE', total_key, 86400); return 1
        """
        try:
            return bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))
        except redis.exceptions.ConnectionError:
            return False

    def _rollback_trade_count(self) -> None:
        try:
            current_count = int(redis_client.get(self.trade_count_key) or 0)
            if current_count > 0:
                redis_client.decr(self.trade_count_key)
                logger.info("CBD: ROLLEDBACK trade count for account %s. New count: %d", self.account.id, current_count - 1)
        except Exception as e:
            logger.warning("CBD: Failed to rollback trade count: %s", e)

    # ------------------- Order Placement -------------------

    # @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
    # def _kite_place_order(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
    #     core_kwargs = {
    #         "tradingsymbol": symbol, "quantity": quantity, "transaction_type": transaction_type,
    #         "product": self.kite.PRODUCT_MIS, "order_type": self.kite.ORDER_TYPE_MARKET,
    #         "exchange": self.kite.EXCHANGE_NSE, "variety": self.kite.VARIETY_REGULAR,
    #     }
    #     core_kwargs.update(kwargs)

    #     logger.info("CBD: Placing %s order for %s, qty=%d, type=%s, product=%s", 
    #         transaction_type, symbol, quantity, core_kwargs.get('order_type'), core_kwargs.get('product'))

    #     response = self.kite.place_order(**core_kwargs)
    #     if isinstance(response, dict) and response.get('order_id'):
    #         return response
    #     raise GeneralException("Order placement succeeded but failed to return order_id.")

    # RENAME/REPLACE: Old Stop Market Entry replaced with direct Market Entry
    @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
    def _kite_place_order(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Dict[str, str]:
        """
        FIX: Updated to correctly handle cases where the Kite API returns the order ID 
        as a raw string instead of a dictionary.
        """
        core_kwargs = {
            "tradingsymbol": symbol, "quantity": quantity, "transaction_type": transaction_type,
            "product": self.kite.PRODUCT_MIS, "order_type": self.kite.ORDER_TYPE_MARKET,
            "exchange": self.kite.EXCHANGE_NSE, "variety": self.kite.VARIETY_REGULAR,
        }
        core_kwargs.update(kwargs)

        logger.info("CBD: Placing %s order for %s, qty=%d, type=%s, product=%s", 
            transaction_type, symbol, quantity, core_kwargs.get('order_type'), core_kwargs.get('product'))

        response = self.kite.place_order(**core_kwargs)
        
        # FIX 1: If response is a string, assume it's the order_id and wrap it in a dict.
        if isinstance(response, str) and response:
            return {'order_id': response}
            
        # FIX 2: If response is a dict and contains order_id, return it.
        if isinstance(response, dict) and response.get('order_id'):
            return response
            
        raise GeneralException("Order placement succeeded but failed to return order_id.")


    def _place_market_entry_order(self, symbol: str, quantity: int) -> Any:
        """Place a Market SELL order for short entry."""
        return self._kite_place_order(
            symbol=symbol, quantity=quantity, transaction_type="SELL",
            order_type=self.kite.ORDER_TYPE_MARKET,
        )

    def _place_exit_order(self, trade: CashBreakdownTrade) -> Any:
        """Place a market BUY order to close a short position."""
        return self._kite_place_order(
            symbol=trade.symbol, quantity=trade.quantity, transaction_type="BUY",
            order_type=self.kite.ORDER_TYPE_MARKET
        )

    # ------------------- Candle processing & entry creation -------------------
    def _cleanup_symbol_state(self, symbol: str):
        """Removes symbol from active monitoring lists and memory."""
        try:
            redis_client.srem(self.active_entries_set, symbol)
            redis_client.hdel(self.CB_SHORT_PENDING_HASH, symbol)
        except Exception:
            logger.exception("CBD: Failed during cleanup of Redis keys for %s", symbol)
        self.pending_trades.pop(symbol, None)

    def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
        symbol = candle_payload.get("symbol")
        if not symbol:
            return

        # 1. Pre-checks against active/limit state
        try:
            if redis_client.sismember(self.active_entries_set, symbol):
                return
        except Exception:
            return

        if self._get_closed_trades_per_symbol().get(symbol, 0) >= self.MAX_TRADES_PER_STOCK:
            return

        prev_low = _get_prev_day_low(redis_client, symbol)
        if prev_low is None:
            return

        try:
            low = float(candle_payload.get("low") or 0.0)
            high = float(candle_payload.get("high") or 0.0)
            vol = int(candle_payload.get("volume") or 0)
            candle_open = float(candle_payload.get("open") or 0.0)
            candle_close = float(candle_payload.get("close") or 0.0)
            candle_ts = _parse_candle_ts(candle_payload.get("ts"))
        except Exception:
            logger.exception("CBD: Invalid candle payload for %s", symbol)
            return

        ref_price = candle_close if candle_close > 0 else (low if low > 0 else 1.0)

        # --- Entry Filters (Short/Breakdown logic) ---
        if not (candle_close < candle_open):
            return
        if not (candle_open > prev_low > candle_close):
            return
        if not (low < prev_low):
            return

        size_pct = (high - low) / ref_price if ref_price else 0.0
        if size_pct > BREAKDOWN_MAX_CANDLE_PCT:
            return

        volume_price = vol * ref_price
        if volume_price <= getattr(self.account, "breakdown_volume_price_threshold", 0):
            return

        # Compute Stop-Market Entry / stop / tentative target (REVERSED LOGIC)
        entry_level_proxy = low  # Use the low of the breakdown candle as the reference
        stop_level = high + (high * STOP_OFFSET_PCT)  # Stop above candle high
        stop_distance_prelim = stop_level - entry_level_proxy
        target_level_prelim = entry_level_proxy - (self.RISK_MULTIPLIER * stop_distance_prelim)

        # 3. Calculate Quantity and Check Global Trade Count ATOMICALLY
        quantity = self._calculate_quantity(entry_level_proxy, stop_level)
        
        # FIX: Round levels based on tick size for database storage and monitoring
        entry_level_proxy = round_price_to_tick(entry_level_proxy, 0.05)
        stop_level = round_price_to_tick(stop_level, 0.05)
        
        if quantity <= 0:
            logger.warning("CBD: Skipping entry for %s due to zero or negative quantity (Risk/Share too low or Max SL too small).", symbol)
            return
        
        if not self._check_and_increment_trade_count(symbol):
            return  # Limit check

        # 4. Place Market SELL Entry Order
        order_id = None
        try:
            # USE MARKET ORDER
            order_id_raw = self._place_market_entry_order(symbol, quantity)
            order_id = order_id_raw['order_id']
        except OrderException as e:
            # Log specific broker rejection reason
            logger.error("CBD: BROKER REJECTION: Entry Market Order FAILED for %s: %s. Rolling back trade count.", symbol, e)
            self._rollback_trade_count()
            return
        except Exception as e:
            logger.exception("CBD: CRITICAL: Entry Market Order FAILED for %s (General Error). Rolling back trade count.", symbol)
            self._rollback_trade_count()
            return

        # 5. Store PENDING_ENTRY trade to DB AND Redis ATOMICALLY (Redundancy)
        try:
            with transaction.atomic():
                rec = CashBreakdownTrade.objects.create(
                    user=self.account.user, account=self.account, symbol=symbol,
                    candle_ts=candle_ts, candle_open=candle_open, candle_high=high, candle_low=low,
                    candle_close=candle_close, candle_volume=vol, prev_day_low=prev_low,
                    entry_level=entry_level_proxy, stop_level=stop_level,
                    target_level=round(target_level_prelim, 6), volume_price=volume_price,
                    status="PENDING_ENTRY", quantity=quantity, entry_order_id=order_id,
                )
                redis_payload = {
                    'db_id': rec.id, 'order_id': order_id,
                    'candle_ts': candle_ts.isoformat(),
                    'entry_level': entry_level_proxy, 'stop_level': stop_level,
                }
                redis_client.hset(self.CB_SHORT_PENDING_HASH, symbol, json.dumps(payload, default=_default_json_serializer))

                self.pending_trades[symbol] = rec
                redis_client.sadd(self.active_entries_set, symbol)
                logger.info("CBD: Registered PENDING_ENTRY (DB + REDIS) %s (db_id=%s, type=MARKET, qty=%d)", symbol, rec.id, quantity)
        except Exception as e:
            logger.critical("CBD: Order placed (%s), but DB/Redis SAVE FAILED for %s: %s. Monitoring integrity compromised. Rolling back counter.", order_id, symbol, e)
            self._rollback_trade_count()

    def _try_enter_pending(self) -> None:
        """Monitor PENDING_ENTRY trades for expiry or if LTP rises above stop level."""
        if not self.pending_trades:
            return
        live_ohlc = self._get_live_ohlc()
        to_remove = []
        now = dt.now(IST)

        for symbol, trade in list(self.pending_trades.items()):
            ltp_data = live_ohlc.get(symbol)
            ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0
            cancel_reason = None

            # --- 6-minute expiry check ---
            if trade.candle_ts:
                expiry_dt = trade.candle_ts + timedelta(minutes=self.MAX_MONITORING_MINUTES)
                if now > expiry_dt:
                    cancel_reason = "Expired (6-minute market order limit reached)"

            # If LTP rises above SL -> expire the pending trade (Invalid setup)
            if cancel_reason is None and ltp > trade.stop_level and trade.status == "PENDING_ENTRY":
                cancel_reason = f"LTP rose above stop level (ltp={ltp:.3f} > stop={trade.stop_level:.3f})"

            # --- Execute Cancellation ---
            if cancel_reason:
                if trade.entry_order_id:
                    try:
                        self.kite.cancel_order(trade.entry_order_id)
                    except Exception as e:
                        logger.error("CBD: Failed to cancel order %s for %s: %s. Status TBD by reconciliation.", trade.entry_order_id, trade.symbol, e)

                try:
                    with transaction.atomic():
                        trade.status = "EXPIRED"
                        trade.save()
                        self._rollback_trade_count()
                    self._cleanup_symbol_state(symbol)  # Use centralized cleanup function
                except Exception:
                    logger.exception("CBD: Could not mark trade EXPIRED or clean up for %s", symbol)

                to_remove.append(symbol)
                continue

        for symbol in to_remove:
            self.pending_trades.pop(symbol, None)


    # ------------------- Reconciliation (High Speed) -------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        pending_qs = CashBreakdownTrade.objects.select_for_update().filter(
            account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT", "EXPIRED"]
        )
        if not pending_qs.exists():
            return

        pending_order_ids = []
        order_id_to_trade_map = {}
        for t in pending_qs:
            order_id = t.entry_order_id if t.status in ("PENDING_ENTRY", "EXPIRED") else t.exit_order_id
            if order_id:
                pending_order_ids.append(order_id)
                order_id_to_trade_map[order_id] = t
        if not pending_order_ids:
            return

        try:
            order_status_map = _get_batch_order_statuses(self.kite, pending_order_ids)
        except TokenException:
            logger.critical("CBD: TokenException during batch reconciliation. Stopping client.")
            self.running = False
            return
        except Exception as e:
            logger.error("CBD: Error during batch reconciliation fetch: %s", e)
            return

        for order_id, last_order in order_status_map.items():
            try:
                if not last_order:
                    continue
                trade = order_id_to_trade_map.get(order_id)
                if not trade:
                    continue
                broker_status = last_order.get('status')
                is_entry = order_id == trade.entry_order_id

                if is_entry:
                    # --- Entry Reconciliation ---
                    if broker_status == "COMPLETE":
                        filled_qty = int(last_order.get("filled_quantity", 0))
                        if filled_qty > 0:
                            executed_entry_price = float(last_order.get("average_price", 0.0))
                            quantity = filled_qty
                            risk_per_share = trade.stop_level - executed_entry_price  # Reversed SL calc (SL - Entry)
                            dynamic_target_level = executed_entry_price - (self.RISK_MULTIPLIER * risk_per_share)  # Reversed Target calc

                            trade.status = "OPEN"
                            trade.entry_price = executed_entry_price
                            trade.quantity = quantity
                            trade.entry_time = timezone.now()
                            trade.target_level = dynamic_target_level
                            trade.save()

                            self.open_trades[trade.symbol] = trade
                            self._cleanup_symbol_state(trade.symbol)  # Final cleanup after fill
                            logger.info("CBD: Entry reconciled and OPEN for %s entry=%.4f target=%.4f", trade.symbol, executed_entry_price, dynamic_target_level)

                    elif broker_status in ("REJECTED", "CANCELLED", "FAILED"):
                        if trade.status == "PENDING_ENTRY":
                            self._rollback_trade_count()
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        self._cleanup_symbol_state(trade.symbol)
                        logger.warning("CBD: Entry order %s failed/cancelled at broker. Counter rolled back.", order_id)

                    elif broker_status == "OPEN" and trade.status == "EXPIRED":
                        try:
                            self.kite.cancel_order(trade.entry_order_id)
                        except Exception:
                            logger.debug("CBD: Failed re-cancellation attempt during reconciliation.")

                else:  # PENDING_EXIT handling
                    if broker_status == "COMPLETE":
                        if int(last_order.get("filled_quantity", 0)) > 0:
                            trade.status = "CLOSED"
                            trade.exit_price = float(last_order.get("average_price", 0.0))
                            trade.exit_time = timezone.now()
                            pnl = (trade.entry_price - trade.exit_price) * trade.quantity  # Reversed PnL calc (Entry - Exit)
                            trade.pnl = pnl
                            trade.save()
                            try:
                                redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                            except Exception:
                                logger.exception("CBD: failed to increment daily pnl in redis")
                            self.open_trades.pop(trade.symbol, None)
                            try:
                                redis_client.srem(self.exiting_trades_set, trade.id)
                                redis_client.srem(self.active_entries_set, trade.symbol)
                            except Exception:
                                pass
                            logger.info("CBD: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)

                    elif broker_status in ("REJECTED", "CANCELLED", "FAILED"):
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        try:
                            redis_client.srem(self.exiting_trades_set, trade.id)
                        except Exception:
                            pass
                        logger.warning("CBD: Exit order for %s failed; reverting to OPEN", trade.symbol)

            except TokenException as e:
                logger.critical("CBD: TokenException while reconciling: %s", e)
                self.running = False
                break
            except Exception as e:
                logger.exception("CBD: Error reconciling trade %s: %s", getattr(trade, 'id', 'unknown'), e)

    # ------------------- Monitoring & Exits -------------------
    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        if not getattr(self.account, "breakdown_pnl_exit_enabled", False):
            return
        try:
            realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        except Exception:
            realized_pnl = 0.0
        net_pnl = realized_pnl + unrealized_pnl
        profit_target = getattr(self.account, "breakdown_pnl_profit_target_amount", float("inf"))
        stop_loss = -1 * getattr(self.account, "breakdown_pnl_stop_loss_amount", float("inf"))

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = (f"Daily Profit Target Reached (₹{profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached (₹{-stop_loss:.2f})")
            logger.warning("CBD: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
            try:
                redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
            except Exception:
                pass
            self.force_square_off(reason)

    def monitor_trades(self) -> None:
        if not self.open_trades:
            return
        live_ohlc = self._get_live_ohlc()
        unrealized_pnl = 0.0
        now_time = dt.now(IST).time()
        square_off_time = getattr(self.account, 'breakdown_end_time', dt_time(15, 30))
        if now_time >= square_off_time:
            self.force_square_off("Breakdown End Time Reached")
            return

        for symbol, trade in list(self.open_trades.items()):
            if trade.status != "OPEN":
                continue
            try:
                if redis_client.sismember(self.exiting_trades_set, trade.id):
                    continue
            except Exception:
                pass

            try:
                trade_latest = CashBreakdownTrade.objects.get(id=trade.id)
                self.open_trades[symbol] = trade_latest
                trade = trade_latest
            except CashBreakdownTrade.DoesNotExist:
                self.open_trades.pop(symbol, None)
                continue

            ltp_data = live_ohlc.get(symbol)
            if not ltp_data:
                continue
            ltp = ltp_data.get("ltp", 0.0)

            if trade.entry_price:
                unrealized_pnl += (trade.entry_price - ltp) * trade.quantity  # Reversed PnL calc
                risk_per_share = trade.stop_level - trade.entry_price
            else:
                risk_per_share = 0.0

            # --- Breakeven TSL (1:1.25 R:R) Logic (Move SL DOWN to entry level) ---
            if trade.entry_price and risk_per_share > 0:
                breakeven_trigger_price = trade.entry_price - (self.BREAKEVEN_TRIGGER_R * risk_per_share)

                if ltp <= breakeven_trigger_price and trade.stop_level > trade.entry_price:  # Price fell, move SL
                    new_stop_level = trade.entry_price
                    with transaction.atomic():
                        trade_to_update = CashBreakdownTrade.objects.select_for_update().get(id=trade.id)
                        if trade_to_update.stop_level > trade_to_update.entry_price:
                            trade_to_update.stop_level = new_stop_level
                            trade_to_update.save(update_fields=['stop_level', 'updated_at'])
                            self.open_trades[symbol] = trade_to_update
                            trade = trade_to_update
                            logger.info("CBD: Breakeven Trigger (%.2fR) Hit for %s. SL moved to Entry (%.4f).", self.BREAKEVEN_TRIGGER_R, symbol, new_stop_level)

            # Exit Condition 1: Stop Loss Hit (LTP Rises)
            if ltp >= trade.stop_level:
                self.exit_trade(trade, ltp, "Short SL Hit")
                continue

            # Exit Condition 2: Target Hit (LTP Falls)
            if ltp <= trade.target_level:
                self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
                continue

        self._check_pnl_exit_conditions(unrealized_pnl)

    def exit_trade(self, trade: CashBreakdownTrade, ltp: Optional[float], reason: str) -> None:
        if trade.status != "OPEN":
            return
        try:
            if redis_client.sismember(self.exiting_trades_set, trade.id):
                return
        except Exception:
            pass

        try:
            order_id_raw = self._place_exit_order(trade)
            with transaction.atomic():
                trade_to_update = CashBreakdownTrade.objects.select_for_update().get(id=trade.id)
                trade_to_update.status = "PENDING_EXIT"
                trade_to_update.exit_reason = reason
                trade_to_update.exit_order_id = order_id_raw['order_id']
                trade_to_update.save()
                try:
                    redis_client.sadd(self.exiting_trades_set, trade_to_update.id)
                except Exception:
                    pass
                logger.info("CBD: EXIT PLACED for %s reason=%s order_id=%s", trade.symbol, reason, order_id_raw['order_id'])
        except Exception as e:
            logger.exception("CBD: Failed to place exit for %s: %s", trade.symbol, e)

    def force_square_off(self, reason: str) -> None:
        logger.info("CBD: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == "OPEN":
                try:
                    self.exit_trade(trade, None, reason)
                    time.sleep(0.1)
                except Exception:
                    logger.exception("CBD: Failed to square off %s", symbol)

    # ------------------- Redis Stream Listener -------------------
    def _subscribe_candles_stream(self) -> None:
        """Background thread that uses XREAD to consume the durable candle stream."""
        if not self.running:
            return

        logger.info("CBD: Starting Stream listener on %s from ID %s", CANDLE_STREAM_KEY, self.last_stream_id)

        while self.running:
            try:
                # XREAD blocks until new messages arrive or timeout (200ms)
                messages = redis_client.xread(
                    {CANDLE_STREAM_KEY: self.last_stream_id},
                    count=100, block=200
                )

                if not messages:
                    continue

                for stream, entries in messages:
                    for msg_id, data in entries:
                        # msg_id (bytes) may be like b'158254...-0'
                        if isinstance(msg_id, (bytes, bytearray)):
                            try:
                                self.last_stream_id = msg_id.decode('utf-8')
                            except Exception:
                                self.last_stream_id = str(msg_id)
                        else:
                            self.last_stream_id = str(msg_id)

                        # Candle data is nested inside the 'data' field as a JSON string
                        try:
                            raw_payload = None
                            if isinstance(data, dict) and b'data' in data:
                                raw_payload = data[b'data'].decode('utf-8')
                            elif isinstance(data, dict) and 'data' in data:
                                raw_payload = data['data']

                            if raw_payload:
                                payload = json.loads(raw_payload)

                                now_time = dt.now(IST).time()
                                start_time = getattr(self.account, 'breakdown_start_time', dt_time(9, 15))
                                end_time = getattr(self.account, 'breakdown_end_time', dt_time(15, 30))

                                if now_time >= start_time and now_time <= end_time:
                                    self._process_candle(payload)
                        except Exception:
                            logger.exception("CBD: Failed to decode/process one stream entry. Continuing...")

            except Exception:
                logger.exception("CBD: Error processing Redis Stream message. Retrying read...")

    def run(self) -> None:
        if not self.running:
            return
        logger.info("CashBreakdownClient: starting for user=%s", self.account.user.username)
        self._daily_reset_trades()
        # Start the stream consumer thread
        threading.Thread(target=self._subscribe_candles_stream, daemon=True, name="cbd_candle_stream").start()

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

                if not getattr(self.account, "is_breakdown_cash_active", True):
                    self.running = False

                time.sleep(MAIN_LOOP_SLEEP)

            except Account.DoesNotExist:
                logger.error("CBD: Account no longer exists - stopping thread")
                self.running = False
            except Exception as e:
                logger.critical("CBD: Unhandled error in main loop: %s", e, exc_info=True)
                self.running = False

        logger.info("CashBreakdownClient: stopped for user=%s", self.account.user.username)

    def stop(self) -> None:
        self.running = False