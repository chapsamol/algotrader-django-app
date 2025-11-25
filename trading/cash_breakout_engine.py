# # """
# # Refactored CashBreakout client module
# # - Clearer comments and docstrings
# # - Consistent logging at key decision points and error handlers
# # - Defensive checks for Redis/Kite availability
# # - Minor structural improvements for readability

# # NOTE: This file preserves original algorithmic behaviour while improving
# # observability and maintainability. Adjust configuration constants and
# # account field names to match your models/settings if different.
# # """

# # import json
# # import time
# # import logging
# # import threading
# # from math import floor
# # from datetime import datetime as dt, timedelta, date, time as dt_time
# # from typing import Dict, Optional, Any

# # import pytz
# # from django.db import transaction, models
# # from django.utils import timezone
# # from django.conf import settings
# # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# # import redis

# # from kiteconnect.exceptions import TokenException
# # from trading.models import Account, CashBreakoutTrade
# # from trading.utils import get_redis_connection, get_kite

# # logger = logging.getLogger(__name__)
# # IST = pytz.timezone("Asia/Kolkata")
# # redis_client = get_redis_connection()

# # # ---------------------------------------------------------------------------
# # # Configuration constants (can be overridden from Django settings)
# # # ---------------------------------------------------------------------------
# # CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
# # LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
# # PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
# # ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)  # 0.1%
# # STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)    # 0.2%
# # BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007)  # 0.7%
# # RECONCILIATION_INTERVAL_SECONDS = getattr(settings, "BREAKOUT_RECON_INTERVAL", 3)
# # API_CALL_LIMIT_PER_SECOND = getattr(settings, "BREAKOUT_API_CALL_LIMIT_PER_SECOND", 10)
# # RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# # # ---------------------------------------------------------------------------
# # # Helper functions
# # # ---------------------------------------------------------------------------

# # def _get_prev_day_high(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
# #     """Return the previous day high for `symbol` from Redis (or None)."""
# #     try:
# #         raw = redis_conn.hget(PREV_DAY_HASH, symbol)
# #         if not raw:
# #             return None
# #         parsed = json.loads(raw)
# #         return float(parsed.get("high")) if parsed.get("high") is not None else None
# #     except Exception as e:
# #         logger.exception("_get_prev_day_high: failed to read prev day high for %s: %s", symbol, e)
# #         return None


# # def _parse_candle_ts(ts_str: Optional[str]) -> dt:
# #     """Parse ISO timestamp to timezone-aware IST datetime. If parsing fails, return now()."""
# #     if not ts_str:
# #         return timezone.now()
# #     try:
# #         dt_obj = dt.fromisoformat(ts_str)
# #         if dt_obj.tzinfo is None:
# #             return IST.localize(dt_obj)
# #         return dt_obj.astimezone(IST)
# #     except Exception:
# #         logger.warning("_parse_candle_ts: failed to parse '%s', falling back to now()", ts_str)
# #         return timezone.now()

# # # ---------------------------------------------------------------------------
# # # Main Client Class
# # # ---------------------------------------------------------------------------

# # class CashBreakoutClient:
# #     """Client that monitors 1-minute candles and executes breakout entries/exits.

# #     Responsibilities:
# #     - Subscribe to a Redis candle pubsub channel
# #     - Create PENDING breakout trades when entry filters are met
# #     - Attempt market entry when LTP crosses entry level
# #     - Monitor OPEN trades for SL/Target/Cost-SL and force square-off on end-of-day
# #     - Reconcile pending orders using Kite order history
# #     """

# #     MAX_TRADES_PER_STOCK = 2
# #     DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST daily reset
# #     RISK_MULTIPLIER = 2.1

# #     def __init__(self, account: Account):
# #         self.account = account
# #         self.kite = get_kite(account)
# #         self.running = True
# #         self.last_reconcile_time = time.time()
# #         self.open_trades: Dict[str, CashBreakoutTrade] = {}
# #         self.pending_trades: Dict[str, CashBreakoutTrade] = {}
# #         self.today_str = dt.now(IST).date().isoformat()

# #         # Redis keys
# #         self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
# #         self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
# #         self.active_entries_set = f"breakout_active_entries:{self.account.id}"
# #         self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}"
# #         self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"
# #         self.daily_pnl_key = f"cb_daily_realized_pnl:{self.account.id}:{self.today_str}"

# #         if not redis_client:
# #             logger.error("CashBreakoutClient: Redis is unavailable; disabling client for account=%s", self.account)
# #             self.running = False
# #             return

# #         # Pre-load any existing DB trades into memory/redis state
# #         self._load_trades_from_db()
# #         logger.debug("CashBreakoutClient initialized for account %s", self.account)

# #     # ------------------- Daily housekeeping -------------------
# #     def _daily_reset_trades(self) -> None:
# #         """Resets DB + Redis state once per day after DAILY_RESET_TIME. Idempotent by using a redis flag."""
# #         now_ist = dt.now(IST)
# #         reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME

# #         target_reset_date = now_ist.date()
# #         if now_ist.time() < dt_time(0, 30):
# #             # If shortly after midnight, attribute reset to previous day (keeps consistent daily buckets)
# #             target_reset_date = now_ist.date() - timedelta(days=1)

# #         reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

# #         if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
# #             logger.warning("CB(%s): Performing daily reset for date=%s", self.account.user.username, target_reset_date)
# #             try:
# #                 CashBreakoutTrade.objects.filter(account=self.account).delete()
# #                 with redis_client.pipeline() as pipe:
# #                     pipe.delete(self.trade_count_key)
# #                     pipe.delete(self.limit_reached_key)
# #                     pipe.delete(self.active_entries_set)
# #                     pipe.delete(self.exiting_trades_set)
# #                     pipe.delete(self.daily_pnl_key)
# #                     for key in redis_client.keys(f"{self.entry_lock_key_prefix}:*"):
# #                         pipe.delete(key)
# #                     pipe.execute()

# #                 self.open_trades.clear()
# #                 self.pending_trades.clear()
# #                 logger.info("CB(%s): Daily reset complete.", self.account.user.username)
# #             except Exception as e:
# #                 # If we fail, clear the flag so the system can attempt again
# #                 logger.critical("CB(%s): Daily reset failed: %s", self.account.user.username, e, exc_info=True)
# #                 redis_client.delete(reset_flag_key)

# #     # ------------------- DB/Redis loading -------------------
# #     def _load_trades_from_db(self) -> None:
# #         """Load active trades from DB into local memory and set Redis membership accordingly."""
# #         try:
# #             active_db = CashBreakoutTrade.objects.filter(
# #                 account=self.account,
# #                 status__in=["OPEN", "PENDING_EXIT", "PENDING", "PENDING_ENTRY"],
# #             )

# #             self.open_trades.clear()
# #             self.pending_trades.clear()
# #             symbols_to_monitor = []
# #             exiting_ids = []

# #             for trade in active_db:
# #                 symbols_to_monitor.append(trade.symbol)
# #                 if trade.status in ("OPEN", "PENDING_EXIT"):
# #                     self.open_trades[trade.symbol] = trade
# #                 if trade.status in ("PENDING", "PENDING_ENTRY"):
# #                     self.pending_trades[trade.symbol] = trade
# #                 if trade.status == "PENDING_EXIT":
# #                     exiting_ids.append(trade.id)

# #             with redis_client.pipeline() as pipe:
# #                 pipe.delete(self.active_entries_set)
# #                 pipe.delete(self.exiting_trades_set)
# #                 if symbols_to_monitor:
# #                     pipe.sadd(self.active_entries_set, *symbols_to_monitor)
# #                 if exiting_ids:
# #                     pipe.sadd(self.exiting_trades_set, *exiting_ids)
# #                 pipe.execute()

# #             logger.info("CB(%s): Loaded %d open trades and %d pending trades from DB.",
# #                         self.account.user.username, len(self.open_trades), len(self.pending_trades))
# #         except Exception as e:
# #             logger.exception("CB(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

# #     def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
# #         """Return a mapping symbol -> closed trades count for today."""
# #         today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
# #         closed_qs = CashBreakoutTrade.objects.filter(
# #             account=self.account, status="CLOSED", created_at__gte=today_start
# #         ).values("symbol").annotate(count=models.Count("symbol"))
# #         return {item["symbol"]: item["count"] for item in closed_qs}

# #     def _get_live_ohlc(self) -> Dict[str, Any]:
# #         """Fetch the cached live OHLC dictionary from Redis. Return empty dict on failure."""
# #         try:
# #             raw = redis_client.get(LIVE_OHLC_KEY)
# #             return json.loads(raw) if raw else {}
# #         except Exception:
# #             logger.exception("CB: Failed to get live OHLC from Redis")
# #             return {}

# #     def _get_sectors(self, key: str) -> list:
# #         """Get sector list from Redis (used for top-N sector filtering)."""
# #         try:
# #             raw = redis_client.get(key)
# #             return json.loads(raw) if raw else []
# #         except Exception:
# #             logger.exception("CB: Failed to load sectors for key %s", key)
# #             return []

# #     # ------------------- Redis atomic trade count check -------------------
# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
# #            retry=retry_if_not_exception_type(TokenException))
# #     def _check_and_increment_trade_count(self, symbol: str) -> bool:
# #         """Atomically ensure the global daily trade limit is not exceeded.

# #         Returns True if increment successful (trade allowed), False otherwise.
# #         """
# #         max_trades_total = getattr(self.account, "breakout_max_total_trades", 9999)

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
# #             logger.debug("CB: _check_and_increment_trade_count for %s -> %s", symbol, allowed)
# #             return allowed
# #         except redis.exceptions.ConnectionError as e:
# #             logger.error("CB: Redis connection error when checking trade count: %s", e)
# #             return False

# #     # ------------------- Quantity calculation -------------------
# #     def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
# #         """Compute allowed quantity so that worst-case loss (entry->SL) <= breakout_per_trade_sl_amount.

# #         Returns at least 1 if possible, otherwise 0 when risk per share is negligable or config missing.
# #         """
# #         try:
# #             max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
# #         except Exception:
# #             logger.exception("CB: Invalid breakout_per_trade_sl_amount configured for account %s", self.account)
# #             return 0

# #         risk_per_share = abs(entry_price - sl_price)
# #         if risk_per_share <= 0.001:
# #             logger.warning("CB: Risk per share too small (%.6f). Aborting qty calc.", risk_per_share)
# #             return 0

# #         qty = floor(max_loss_amount / risk_per_share)
# #         qty = max(0, int(qty))
# #         logger.debug("CB: Calculated qty=%d (risk_per_share=%.4f, max_loss=%.2f)", qty, risk_per_share, max_loss_amount)
# #         return qty

# #     # ------------------- Order placement helpers -------------------
# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
# #            retry=retry_if_not_exception_type(TokenException))
# #     def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
# #         """Place an order via Kite (wrapped to allow retry on transient failures)."""
# #         core_kwargs = {
# #             "tradingsymbol": symbol,
# #             "quantity": quantity,
# #             "transaction_type": transaction_type,
# #             "product": self.kite.PRODUCT_MIS,
# #             "order_type": self.kite.ORDER_TYPE_MARKET,
# #             "exchange": self.kite.EXCHANGE_NSE,
# #             "variety": self.kite.VARIETY_REGULAR,
# #         }
# #         core_kwargs.update(kwargs)
# #         logger.debug("CB: Placing %s order for %s qty=%s", transaction_type, symbol, quantity)
# #         return self.kite.place_order(**core_kwargs)

# #     def _place_exit_order(self, trade: CashBreakoutTrade) -> Any:
# #         """Place a market SELL order to exit an open BUY position."""
# #         return self._place_order_with_retry(trade.symbol, trade.quantity, "SELL")

# #     # ------------------- Candle processing & entry creation -------------------
# #     def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
# #         """Triggered when a completed 1-minute candle is received.

# #         If the candle satisfies all entry filters, create a PENDING trade in DB and add
# #         the symbol to Redis active-entries set for further LTP monitoring.
# #         """
# #         symbol = candle_payload.get("symbol")
# #         if not symbol:
# #             logger.debug("CB: Received candle without symbol, ignoring")
# #             return

# #         # Avoid concurrent duplicate registration for the same symbol
# #         if redis_client.sismember(self.active_entries_set, symbol):
# #             logger.debug("CB: %s is already actively monitored. Skipping candle.", symbol)
# #             return

# #         # Respect per-symbol daily max trades
# #         closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
# #         if closed_count >= self.MAX_TRADES_PER_STOCK:
# #             logger.debug("CB: %s skipped - reached max closed trades for today (%d)", symbol, closed_count)
# #             return

# #         prev_high = _get_prev_day_high(redis_client, symbol)
# #         if prev_high is None:
# #             logger.debug("CB: prev day high missing for %s - skipping", symbol)
# #             return

# #         # Extract candle fields defensively
# #         try:
# #             low = float(candle_payload.get("low") or 0.0)
# #             high = float(candle_payload.get("high") or 0.0)
# #             vol = int(candle_payload.get("volume") or 0)
# #             candle_open = float(candle_payload.get("open") or 0.0)
# #             candle_close = float(candle_payload.get("close") or 0.0)
# #         except Exception:
# #             logger.exception("CB: Invalid candle payload for %s: %s", symbol, candle_payload)
# #             return

# #         # --- Entry Filters (explicit & logged) ---
# #         if not (candle_close > candle_open):
# #             logger.debug("CB(%s): Candle not bullish (open=%.2f close=%.2f).", symbol, candle_open, candle_close)
# #             return

# #         if not (low < prev_high < candle_close):
# #             logger.debug("CB(%s): prev_high=%.3f not inside (low=%.3f, close=%.3f)", symbol, prev_high, low, candle_close)
# #             return

# #         if not (candle_open < prev_high):
# #             logger.debug("CB(%s): candle opened above prev_high (open=%.3f prev_high=%.3f)", symbol, candle_open, prev_high)
# #             return

# #         ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
# #         size_pct = (high - low) / ref_price if ref_price else 0.0
# #         if size_pct > BREAKOUT_MAX_CANDLE_PCT:
# #             logger.debug("CB(%s): Candle too large (size_pct=%.4f > %.4f).", symbol, size_pct, BREAKOUT_MAX_CANDLE_PCT)
# #             return

# #         volume_price = vol * ref_price
# #         if volume_price <= getattr(self.account, "breakout_volume_price_threshold", 0):
# #             logger.debug("CB(%s): Volume-price below threshold (vp=%.2f).", symbol, volume_price)
# #             return

# #         # NOTE: Sector whitelist removed — all further sector checks have been eliminated.

# #         # Compute PENDING entry / stop / tentative target
# #         entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
# #         stop_level = low - (low * STOP_OFFSET_PCT)
# #         stop_distance_prelim = entry_level - stop_level
# #         target_level_prelim = entry_level + (self.RISK_MULTIPLIER * stop_distance_prelim)

# #         try:
# #             with transaction.atomic():
# #                 rec = CashBreakoutTrade.objects.create(
# #                     user=self.account.user,
# #                     account=self.account,
# #                     symbol=symbol,
# #                     candle_ts=_parse_candle_ts(candle_payload.get("ts")),
# #                     candle_open=candle_open,
# #                     candle_high=high,
# #                     candle_low=low,
# #                     candle_close=candle_close,
# #                     candle_volume=vol,
# #                     prev_day_high=prev_high,
# #                     entry_level=round(entry_level, 6),
# #                     stop_level=round(stop_level, 6),
# #                     target_level=round(target_level_prelim, 6),
# #                     volume_price=volume_price,
# #                     status="PENDING",
# #                 )

# #                 self.pending_trades[symbol] = rec
# #                 redis_client.sadd(self.active_entries_set, symbol)
# #                 logger.info("CB: Registered PENDING breakout %s (db_id=%s, entry=%.4f stop=%.4f)",
# #                             symbol, rec.id, entry_level, stop_level)
# #         except Exception as e:
# #             logger.exception("CB: Failed to create PENDING trade for %s: %s", symbol, e)

# #     # ------------------- Attempt entry when LTP crosses entry level -------------------
# #     def _try_enter_pending(self) -> None:
# #         """Attempt to enter any PENDING trades if live LTP crosses the entry price."""
# #         if not self.pending_trades:
# #             return

# #         live_ohlc = self._get_live_ohlc()
# #         to_remove = []

# #         for symbol, trade in list(self.pending_trades.items()):
# #             lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
# #             if redis_client.exists(lock_key):
# #                 logger.debug("CB: Entry lock exists for %s, skipping this loop.", symbol)
# #                 continue

# #             ltp_data = live_ohlc.get(symbol)
# #             ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

# #             now = dt.now(IST)
# #             entry_end_dt = IST.localize(dt.combine(now.date(), self.account.breakout_entry_end_time))

# #             # If LTP below SL OR past entry timeout -> expire the pending trade
# #             if ltp < trade.stop_level or now > entry_end_dt:
# #                 if trade.status == "PENDING":
# #                     trade.status = "EXPIRED"
# #                     trade.save()
# #                     redis_client.srem(self.active_entries_set, symbol)
# #                     logger.info("CB: Pending expired for %s (ltp=%.3f stop=%.3f now=%s)", symbol, ltp, trade.stop_level, now)
# #                 to_remove.append(symbol)
# #                 continue

# #             # Entry trigger
# #             if ltp > trade.entry_level:
# #                 # Acquire short-lived lock to avoid duplicated entry attempts
# #                 if not redis_client.set(lock_key, "locked", nx=True, ex=5):
# #                     logger.debug("CB: Failed to acquire entry lock for %s", symbol)
# #                     continue

# #                 try:
# #                     quantity = self._calculate_quantity(ltp, trade.stop_level)
# #                     if quantity <= 0:
# #                         raise ValueError("Calculated quantity <= 0")

# #                     if not self._check_and_increment_trade_count(symbol):
# #                         raise Exception("Global trade limit exceeded")

# #                     order_id = self._place_order_with_retry(trade.symbol, quantity, "BUY")

# #                     with transaction.atomic():
# #                         trade.status = "PENDING_ENTRY"
# #                         trade.quantity = quantity
# #                         trade.entry_order_id = order_id
# #                         trade.save()

# #                     logger.info("CB: ENTRY ORDER PLACED for %s qty=%d order_id=%s ltp=%.4f",
# #                                 symbol, quantity, order_id, ltp)

# #                 except Exception as e:
# #                     logger.exception("CB: Entry failed for %s: %s", symbol, e)
# #                     # Roll back global trade counter on failure
# #                     self._rollback_trade_count()
# #                     try:
# #                         trade.status = "FAILED_ENTRY"
# #                         trade.save()
# #                         redis_client.srem(self.active_entries_set, symbol)
# #                     except Exception:
# #                         logger.exception("CB: Could not mark trade failed or clean up for %s", symbol)

# #                 finally:
# #                     redis_client.delete(lock_key)
# #                     to_remove.append(symbol)

# #         for symbol in to_remove:
# #             self.pending_trades.pop(symbol, None)

# #     def _rollback_trade_count(self) -> None:
# #         """Decrement the global daily trade count in Redis after an aborted entry attempt."""
# #         try:
# #             if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
# #                 redis_client.decr(self.trade_count_key)
# #                 logger.debug("CB: Rolled back trade count for account %s", self.account.id)
# #         except Exception as e:
# #             logger.warning("CB: Failed to rollback trade count: %s", e)

# #     # ------------------- Reconciliation -------------------
# #     @transaction.atomic
# #     def reconcile_trades(self) -> None:
# #         """Reconcile PENDING_ENTRY and PENDING_EXIT orders using Kite order history.

# #         This routine will convert PENDING_ENTRY -> OPEN when entry fills and
# #         PENDING_EXIT -> CLOSED when exit fills. It also handles failure cases.
# #         """
# #         pending_qs = CashBreakoutTrade.objects.select_for_update().filter(
# #             account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
# #         )
# #         if not pending_qs.exists():
# #             return

# #         for trade in pending_qs:
# #             order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
# #             is_entry = trade.status == "PENDING_ENTRY"

# #             if not order_id:
# #                 trade.status = "FAILED_ENTRY" if is_entry else "FAILED_EXIT"
# #                 trade.save()
# #                 if is_entry:
# #                     self._rollback_trade_count()
# #                 redis_client.srem(self.active_entries_set, trade.symbol)
# #                 if not is_entry:
# #                     redis_client.srem(self.exiting_trades_set, trade.id)
# #                 logger.warning("CB: Missing order_id for trade %s; marked failed", trade.id)
# #                 continue

# #             try:
# #                 # Respect API rate limits between calls
# #                 time.sleep(RECONCILE_SLEEP_PER_CALL)
# #                 order_history = self.kite.order_history(order_id)
# #                 last_order = order_history[-1] if order_history else {}

# #                 status = last_order.get("status")
# #                 filled_qty = int(last_order.get("filled_quantity", 0))

# #                 if is_entry:
# #                     if status == "COMPLETE" and filled_qty > 0:
# #                         executed_entry_price = float(last_order.get("average_price", 0.0))
# #                         quantity = filled_qty
# #                         risk_per_share = executed_entry_price - trade.stop_level
# #                         dynamic_target_level = executed_entry_price + (self.RISK_MULTIPLIER * risk_per_share)

# #                         trade.status = "OPEN"
# #                         trade.entry_price = executed_entry_price
# #                         trade.quantity = quantity
# #                         trade.entry_time = timezone.now()
# #                         trade.target_level = dynamic_target_level
# #                         trade.save()

# #                         self.open_trades[trade.symbol] = trade
# #                         self.pending_trades.pop(trade.symbol, None)

# #                         logger.info("CB: Entry reconciled for %s entry=%.4f qty=%d target=%.4f",
# #                                     trade.symbol, executed_entry_price, quantity, dynamic_target_level)

# #                     elif status in ("REJECTED", "CANCELLED", "FAILED"):
# #                         self._rollback_trade_count()
# #                         trade.status = "FAILED_ENTRY"
# #                         trade.save()
# #                         self.pending_trades.pop(trade.symbol, None)
# #                         redis_client.srem(self.active_entries_set, trade.symbol)
# #                         logger.warning("CB: Entry order for %s failed with status %s", trade.symbol, status)

# #                 else:  # PENDING_EXIT
# #                     if status == "COMPLETE" and filled_qty > 0:
# #                         trade.status = "CLOSED"
# #                         trade.exit_price = float(last_order.get("average_price", 0.0))
# #                         trade.exit_time = timezone.now()
# #                         pnl = (trade.exit_price - trade.entry_price) * trade.quantity
# #                         trade.pnl = pnl
# #                         trade.save()

# #                         redis_client.incrbyfloat(self.daily_pnl_key, pnl)

# #                         self.open_trades.pop(trade.symbol, None)
# #                         redis_client.srem(self.exiting_trades_set, trade.id)
# #                         redis_client.srem(self.active_entries_set, trade.symbol)

# #                         logger.info("CB: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)
# #                     elif status in ("REJECTED", "CANCELLED", "FAILED"):
# #                         trade.status = "OPEN"
# #                         trade.exit_order_id = None
# #                         trade.save()
# #                         redis_client.srem(self.exiting_trades_set, trade.id)
# #                         logger.warning("CB: Exit order for %s failed; reverting to OPEN", trade.symbol)

# #             except TokenException as e:
# #                 logger.critical("CB: TokenException while reconciling: %s", e)
# #                 self.running = False
# #                 break
# #             except Exception as e:
# #                 logger.exception("CB: Error reconciling trade %s: %s", trade.id, e)

# #     # ------------------- Monitoring & Exits -------------------
# #     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
# #         """Check global daily P&L targets and enforce square-off if reached."""
# #         if not getattr(self.account, "breakout_pnl_exit_enabled", False):
# #             return

# #         try:
# #             realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
# #         except Exception:
# #             realized_pnl = 0.0
# #             logger.exception("CB: Could not read daily pnl key")

# #         net_pnl = realized_pnl + unrealized_pnl
# #         profit_target = getattr(self.account, "breakout_pnl_profit_target_amount", float("inf"))
# #         stop_loss = -1 * getattr(self.account, "breakout_pnl_stop_loss_amount", float("inf"))

# #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# #             reason = (f"Daily Profit Target Reached (\u20B9{profit_target:.2f})" if net_pnl >= profit_target
# #                       else f"Daily Stop Loss Reached (\u20B9{stop_loss:.2f})")
# #             logger.warning("CB: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
# #             redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
# #             self.force_square_off(reason)

# #     def monitor_trades(self) -> None:
# #         """Monitor all OPEN trades and apply SL/Target/Cost-SL logic."""
# #         if not self.open_trades:
# #             return

# #         live_ohlc = self._get_live_ohlc()
# #         unrealized_pnl = 0.0

# #         now_time = dt.now(IST).time()
# #         square_off_time = self.account.breakout_end_time
# #         if now_time >= square_off_time:
# #             logger.info("CB: Square-off time reached (now=%s). Triggering force square-off.", now_time)
# #             self.force_square_off("Breakout End Time Reached")
# #             return

# #         for symbol, trade in list(self.open_trades.items()):
# #             if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
# #                 continue

# #             ltp_data = live_ohlc.get(symbol)
# #             if not ltp_data:
# #                 continue

# #             ltp = ltp_data.get("ltp", 0.0)
# #             if trade.entry_price:
# #                 unrealized_pnl += (ltp - trade.entry_price) * trade.quantity

# #             risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0

# #             # Cost SL handling (move SL -> entry once trigger met)
# #             csl_exit_level = None
# #             if getattr(trade, "is_cost_sl_enabled", False) and trade.entry_price and risk_per_share > 0:
# #                 csl_multiplier_str = getattr(trade, "cost_sl_setting", "COST").replace("R", "")
# #                 if csl_multiplier_str == "COST":
# #                     csl_trigger_rr = 1.0
# #                 else:
# #                     try:
# #                         csl_trigger_rr = float(csl_multiplier_str)
# #                     except Exception:
# #                         csl_trigger_rr = 0.0

# #                 current_profit = ltp - trade.entry_price
# #                 current_rr = (current_profit / risk_per_share) if risk_per_share else 0.0

# #                 if csl_multiplier_str == "COST":
# #                     if current_rr >= 1.0:
# #                         csl_exit_level = trade.entry_price
# #                 elif current_rr >= csl_trigger_rr:
# #                     csl_exit_level = trade.entry_price

# #                 if csl_exit_level is not None and ltp <= csl_exit_level:
# #                     logger.info("CB: Cost SL hit for %s at ltp=%.4f csl_level=%.4f", symbol, ltp, csl_exit_level)
# #                     self.exit_trade(trade, ltp, f"Cost SL Lock-in Hit ({trade.cost_sl_setting})")
# #                     continue

# #             # Hard stop loss
# #             if ltp <= trade.stop_level:
# #                 logger.info("CB: Stop loss hit for %s ltp=%.4f stop=%.4f", symbol, ltp, trade.stop_level)
# #                 self.exit_trade(trade, ltp, "Hard Stop Loss Hit")
# #                 continue

# #             # Target hit
# #             if ltp >= trade.target_level:
# #                 logger.info("CB: Target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
# #                 self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
# #                 continue

# #         # After scanning all open trades, check global P&L constraints
# #         self._check_pnl_exit_conditions(unrealized_pnl)
# #     # def monitor_trades(self) -> None:
# #     #     """Monitors open trades for SL/Target/Square-off."""
# #     #     if not self.open_trades: 
# #     #         return

# #     #     live_ohlc = self._get_live_ohlc()
# #     #     unrealized_pnl = 0.0

# #     #     # 1. Auto Square-off Check (remains unchanged)
# #     #     now_time = dt.now(IST).time()
# #     #     square_off_time = self.account.breakout_end_time
# #     #     if now_time >= square_off_time:
# #     #         logger.info("CB: Square-off time reached (now=%s). Triggering force square-off.", now_time)
# #     #         self.force_square_off("Breakout End Time Reached")
# #     #         return

# #     #     for symbol, trade in list(self.open_trades.items()):
# #     #         if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id): 
# #     #             continue

# #     #         ltp_data = live_ohlc.get(symbol)
# #     #         if not ltp_data: 
# #     #             continue
                
# #     #         # --- PERMANENT FIX: RELOAD TRADE SETTINGS FROM DB ---
# #     #         # Any dashboard updates (like CSL) must be reloaded here.
# #     #         try:
# #     #             trade.refresh_from_db()
# #     #         except Account.DoesNotExist: # Defensive check
# #     #             logger.error("CB: Account disappeared during monitoring.")
# #     #             self.running = False
# #     #             return
# #     #         except Exception as e:
# #     #             logger.warning("CB: Failed to refresh trade %s from DB: %s", trade.id, e)
# #     #             continue
# #     #         # --- END FIX ---

# #     #         ltp = ltp_data.get("ltp", 0.0)
# #     #         if trade.entry_price:
# #     #             unrealized_pnl += (ltp - trade.entry_price) * trade.quantity

# #     #         risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0

# #     #         # Cost SL handling (move SL -> entry once trigger met)
# #     #         csl_exit_level = None
# #     #         if getattr(trade, "is_cost_sl_enabled", False) and trade.entry_price and risk_per_share > 0:
# #     #             csl_multiplier_str = getattr(trade, "cost_sl_setting", "COST").replace("R", "")
                
# #     #             # --- CSL Exit Logic: Check if price crosses profit threshold, then check if it falls back ---
                
# #     #             if csl_multiplier_str == "COST":
# #     #                 # Check if profit threshold (1R) has been met, then set exit to entry price
# #     #                 if (ltp - trade.entry_price) >= risk_per_share:
# #     #                     csl_exit_level = trade.entry_price # SL moves to entry price
# #     #             else:
# #     #                 try:
# #     #                     csl_trigger_rr = float(csl_multiplier_str)
# #     #                     current_profit = ltp - trade.entry_price
                        
# #     #                     # If current R:R hits the set trigger (e.g., 1.5R)
# #     #                     if current_profit >= (csl_trigger_rr * risk_per_share):
# #     #                         # If we hit the trigger, lock SL at entry price
# #     #                         csl_exit_level = trade.entry_price
                        
# #     #                 except ValueError:
# #     #                     csl_exit_level = None # Invalid CSL setting
# #     #                     logger.warning("CB: Invalid CSL setting detected for trade %s: %s", trade.id, trade.cost_sl_setting)

# #     #             if csl_exit_level is not None and ltp <= csl_exit_level:
# #     #                 logger.info("CB: Cost SL hit for %s at ltp=%.4f csl_level=%.4f", symbol, ltp, csl_exit_level)
# #     #                 self.exit_trade(trade, ltp, f"Cost SL Lock-in Hit ({trade.cost_sl_setting})")
# #     #                 continue

# #     #         # Exit Condition 1: Hard Stop Loss Hit (Normal SL)
# #     #         if ltp <= trade.stop_level:
# #     #             logger.info("CB: Stop loss hit for %s ltp=%.4f stop=%.4f", symbol, ltp, trade.stop_level)
# #     #             self.exit_trade(trade, ltp, "Hard Stop Loss Hit")
# #     #             continue

# #     #         # Exit Condition 2: Target Hit (2.1R)
# #     #         if ltp >= trade.target_level:
# #     #             logger.info("CB: Target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
# #     #             self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
# #     #             continue

# #     #     # After scanning all open trades, check global P&L constraints
# #     #     self._check_pnl_exit_conditions(unrealized_pnl)
# #     def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
# #         """Place an exit order for an OPEN trade.

# #         Uses Redis set to prevent duplicate exit orders for the same trade.
# #         """
# #         if trade.status != "OPEN":
# #             logger.debug("CB: exit_trade called for non-OPEN trade %s (status=%s)", trade.id, trade.status)
# #             return

# #         if redis_client.sismember(self.exiting_trades_set, trade.id):
# #             logger.debug("CB: exit already in progress for trade %s", trade.id)
# #             return

# #         try:
# #             order_id = self._place_exit_order(trade)
# #             with transaction.atomic():
# #                 trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
# #                 trade_to_update.status = "PENDING_EXIT"
# #                 trade_to_update.exit_reason = reason
# #                 trade_to_update.exit_order_id = order_id
# #                 trade_to_update.save()
# #                 redis_client.sadd(self.exiting_trades_set, trade_to_update.id)

# #             logger.info("CB: EXIT PLACED for %s reason=%s order_id=%s", trade.symbol, reason, order_id)
# #         except Exception as e:
# #             logger.exception("CB: Failed to place exit for %s: %s", trade.symbol, e)

# #     def force_square_off(self, reason: str) -> None:
# #         """Attempt to close all OPEN trades by placing exit orders.

# #         This will iterate over open_trades and call exit_trade().
# #         """
# #         logger.info("CB: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
# #         for symbol, trade in list(self.open_trades.items()):
# #             if trade.status == "OPEN":
# #                 try:
# #                     self.exit_trade(trade, None, reason)
# #                     time.sleep(0.1)
# #                 except Exception:
# #                     logger.exception("CB: Failed to square off %s", symbol)

# #     # ------------------- Redis PubSub listener -------------------
# #     def _subscribe_candles_thread(self) -> None:
# #         """Thread target that subscribes to candle pubsub channel and calls _process_candle."""
# #         if not self.running:
# #             return
# #         pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
# #         try:
# #             pubsub.subscribe(CANDLE_CHANNEL)
# #             logger.info("CB: Subscribed to %s", CANDLE_CHANNEL)
# #         except Exception:
# #             logger.exception("CB: Failed to subscribe to candle channel")
# #             return

# #         for msg in pubsub.listen():
# #             if not self.running:
# #                 break
# #             try:
# #                 if not msg or msg.get("type") != "message":
# #                     continue
# #                 raw = msg.get("data")
# #                 if isinstance(raw, bytes):
# #                     raw = raw.decode("utf-8")
# #                 payload = json.loads(raw)
# #                 if isinstance(payload, list) and payload:
# #                     payload = payload[0]

# #                 now_time = dt.now(IST).time()
# #                 if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
# #                     self._process_candle(payload)
# #             except Exception:
# #                 logger.exception("CB: Error processing pubsub message")

# #     # ------------------- Main run loop -------------------
# #     def run(self) -> None:
# #         """Start the client loop: daily reset, spawn pubsub thread, and run monitoring + reconciliation."""
# #         if not self.running:
# #             return

# #         logger.info("CashBreakoutClient: starting for user=%s", self.account.user.username)
# #         self._daily_reset_trades()
# #         threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_sub").start()

# #         while self.running:
# #             try:
# #                 now_ts = time.time()
# #                 self.account.refresh_from_db()

# #                 self._try_enter_pending()
# #                 self.monitor_trades()

# #                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# #                     self.reconcile_trades()
# #                     self.last_reconcile_time = now_ts

# #                 if not getattr(self.account, "is_breakout_cash_active", True):
# #                     logger.warning("CB: Strategy disabled in dashboard for %s - stopping", self.account.user.username)
# #                     self.running = False

# #                 time.sleep(0.1)

# #             except Account.DoesNotExist:
# #                 logger.error("CB: Account no longer exists - stopping thread")
# #                 self.running = False
# #             except Exception as e:
# #                 logger.critical("CB: Unhandled error in main loop: %s", e, exc_info=True)
# #                 self.running = False

# #         logger.info("CashBreakoutClient: stopped for user=%s", self.account.user.username)

# #     def stop(self) -> None:
# #         """Externally stop the client thread safely."""
# #         self.running = False

# """
# Refactored CashBreakout client module
# - Incorporates hardcoded 1:2.5 Risk:Reward Target.
# - Implements hardcoded 1:1.25 R:R Breakeven Trailing Stop Loss (TSL) logic.
# - Cost SL feature has been completely removed.
# """

# import json
# import time
# import logging
# import threading
# from math import floor
# from datetime import datetime as dt, timedelta, date, time as dt_time
# from typing import Dict, Optional, Any

# import pytz
# from django.db import transaction, models
# from django.utils import timezone
# from django.conf import settings
# from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# import redis

# from kiteconnect.exceptions import TokenException
# from trading.models import Account, CashBreakoutTrade # Assuming CashBreakoutTrade is still available
# from trading.utils import get_redis_connection, get_kite

# logger = logging.getLogger(__name__)
# IST = pytz.timezone("Asia/Kolkata")
# redis_client = get_redis_connection()

# # ---------------------------------------------------------------------------
# # Configuration constants (can be overridden from Django settings)
# # ---------------------------------------------------------------------------
# CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
# LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
# PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
# ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)  # 0.1%
# STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)    # 0.2%
# BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007)  # 0.7%
# RECONCILIATION_INTERVAL_SECONDS = getattr(settings, "BREAKOUT_RECON_INTERVAL", 3)
# API_CALL_LIMIT_PER_SECOND = getattr(settings, "BREAKOUT_API_CALL_LIMIT_PER_SECOND", 10)
# RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# # --- HARDCODED RISK MANAGEMENT PARAMETERS ---
# RISK_MULTIPLIER = 2.5                      # New Target R:R is 1:2.5
# BREAKEVEN_TRIGGER_R = 1.25                 # TSL moves to entry at 1.25R
# # --------------------------------------------

# # ---------------------------------------------------------------------------
# # Helper functions
# # ---------------------------------------------------------------------------

# def _get_prev_day_high(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
#     """Return the previous day high for `symbol` from Redis (or None)."""
#     try:
#         raw = redis_conn.hget(PREV_DAY_HASH, symbol)
#         if not raw:
#             return None
#         parsed = json.loads(raw)
#         return float(parsed.get("high")) if parsed.get("high") is not None else None
#     except Exception as e:
#         logger.exception("_get_prev_day_high: failed to read prev day high for %s: %s", symbol, e)
#         return None


# def _parse_candle_ts(ts_str: Optional[str]) -> dt:
#     """Parse ISO timestamp to timezone-aware IST datetime. If parsing fails, return now()."""
#     if not ts_str:
#         return timezone.now()
#     try:
#         dt_obj = dt.fromisoformat(ts_str)
#         if dt_obj.tzinfo is None:
#             return IST.localize(dt_obj)
#         return dt_obj.astimezone(IST)
#     except Exception:
#         logger.warning("_parse_candle_ts: failed to parse '%s', falling back to now()", ts_str)
#         return timezone.now()

# # ---------------------------------------------------------------------------
# # Main Client Class
# # ---------------------------------------------------------------------------

# class CashBreakoutClient:
#     """Client that monitors 1-minute candles and executes breakout entries/exits.

#     Responsibilities:
#     - Implements the hardcoded 1:2.5 Target and 1:1.25 Breakeven TSL logic.
#     """

#     MAX_TRADES_PER_STOCK = 2
#     DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST daily reset
#     RISK_MULTIPLIER = 2.5 # Using the hardcoded class constant
#     BREAKEVEN_TRIGGER_R = 1.25 # Using the hardcoded class constant

#     def __init__(self, account: Account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.running = True
#         self.last_reconcile_time = time.time()
#         self.open_trades: Dict[str, CashBreakoutTrade] = {}
#         self.pending_trades: Dict[str, CashBreakoutTrade] = {}
#         self.today_str = dt.now(IST).date().isoformat()

#         # Redis keys
#         self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
#         self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
#         self.active_entries_set = f"breakout_active_entries:{self.account.id}"
#         self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}"
#         self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"
#         self.daily_pnl_key = f"cb_daily_realized_pnl:{self.account.id}:{self.today_str}"

#         if not redis_client:
#             logger.error("CashBreakoutClient: Redis is unavailable; disabling client for account=%s", self.account)
#             self.running = False
#             return

#         # Pre-load any existing DB trades into memory/redis state
#         self._load_trades_from_db()
#         logger.debug("CashBreakoutClient initialized for account %s", self.account)

#     # ------------------- Daily housekeeping -------------------
#     def _daily_reset_trades(self) -> None:
#         # ... (daily_reset_trades logic remains the same) ...
#         """Resets DB + Redis state once per day after DAILY_RESET_TIME. Idempotent by using a redis flag."""
#         now_ist = dt.now(IST)
#         reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME

#         target_reset_date = now_ist.date()
#         if now_ist.time() < dt_time(0, 30):
#             # If shortly after midnight, attribute reset to previous day (keeps consistent daily buckets)
#             target_reset_date = now_ist.date() - timedelta(days=1)

#         reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

#         if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
#             logger.warning("CB(%s): Performing daily reset for date=%s", self.account.user.username, target_reset_date)
#             try:
#                 CashBreakoutTrade.objects.filter(account=self.account).delete()
#                 with redis_client.pipeline() as pipe:
#                     pipe.delete(self.trade_count_key)
#                     pipe.delete(self.limit_reached_key)
#                     pipe.delete(self.active_entries_set)
#                     pipe.delete(self.exiting_trades_set)
#                     pipe.delete(self.daily_pnl_key)
#                     for key in redis_client.keys(f"{self.entry_lock_key_prefix}:*"):
#                         pipe.delete(key)
#                     pipe.execute()

#                 self.open_trades.clear()
#                 self.pending_trades.clear()
#                 logger.info("CB(%s): Daily reset complete.", self.account.user.username)
#             except Exception as e:
#                 # If we fail, clear the flag so the system can attempt again
#                 logger.critical("CB(%s): Daily reset failed: %s", self.account.user.username, e, exc_info=True)
#                 redis_client.delete(reset_flag_key)

#     # ------------------- DB/Redis loading -------------------
#     def _load_trades_from_db(self) -> None:
#         # ... (load_trades_from_db logic remains the same) ...
#         """Load active trades from DB into local memory and set Redis membership accordingly."""
#         try:
#             active_db = CashBreakoutTrade.objects.filter(
#                 account=self.account,
#                 status__in=["OPEN", "PENDING_EXIT", "PENDING", "PENDING_ENTRY"],
#             )

#             self.open_trades.clear()
#             self.pending_trades.clear()
#             symbols_to_monitor = []
#             exiting_ids = []

#             for trade in active_db:
#                 symbols_to_monitor.append(trade.symbol)
#                 if trade.status in ("OPEN", "PENDING_EXIT"):
#                     self.open_trades[trade.symbol] = trade
#                 if trade.status in ("PENDING", "PENDING_ENTRY"):
#                     self.pending_trades[trade.symbol] = trade
#                 if trade.status == "PENDING_EXIT":
#                     exiting_ids.append(trade.id)

#             with redis_client.pipeline() as pipe:
#                 pipe.delete(self.active_entries_set)
#                 pipe.delete(self.exiting_trades_set)
#                 if symbols_to_monitor:
#                     pipe.sadd(self.active_entries_set, *symbols_to_monitor)
#                 if exiting_ids:
#                     pipe.sadd(self.exiting_trades_set, *exiting_ids)
#                 pipe.execute()

#             logger.info("CB(%s): Loaded %d open trades and %d pending trades from DB.",
#                         self.account.user.username, len(self.open_trades), len(self.pending_trades))
#         except Exception as e:
#             logger.exception("CB(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

#     def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
#         # ... (helper functions remain the same) ...
#         """Return a mapping symbol -> closed trades count for today."""
#         today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
#         closed_qs = CashBreakoutTrade.objects.filter(
#             account=self.account, status="CLOSED", created_at__gte=today_start
#         ).values("symbol").annotate(count=models.Count("symbol"))
#         return {item["symbol"]: item["count"] for item in closed_qs}

#     def _get_live_ohlc(self) -> Dict[str, Any]:
#         """Fetch the cached live OHLC dictionary from Redis. Return empty dict on failure."""
#         try:
#             raw = redis_client.get(LIVE_OHLC_KEY)
#             return json.loads(raw) if raw else {}
#         except Exception:
#             logger.exception("CB: Failed to get live OHLC from Redis")
#             return {}

#     def _get_sectors(self, key: str) -> list:
#         """Get sector list from Redis (used for top-N sector filtering)."""
#         try:
#             raw = redis_client.get(key)
#             return json.loads(raw) if raw else []
#         except Exception:
#             logger.exception("CB: Failed to load sectors for key %s", key)
#             return []

#     # ------------------- Redis atomic trade count check -------------------
#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
#            retry=retry_if_not_exception_type(TokenException))
#     def _check_and_increment_trade_count(self, symbol: str) -> bool:
#         # ... (check_and_increment_trade_count logic remains the same) ...
#         """Atomically ensure the global daily trade limit is not exceeded.

#         Returns True if increment successful (trade allowed), False otherwise.
#         """
#         max_trades_total = getattr(self.account, "breakout_max_total_trades", 9999)

#         lua_script = """
#         local total_key = KEYS[1]
#         local max_total = tonumber(ARGV[1])
#         local total_count = tonumber(redis.call('GET', total_key) or 0)
#         if total_count >= max_total then
#             return 0
#         end
#         redis.call('INCR', total_key)
#         redis.call('EXPIRE', total_key, 86400)
#         return 1
#         """
#         try:
#             allowed = bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))
#             logger.debug("CB: _check_and_increment_trade_count for %s -> %s", symbol, allowed)
#             return allowed
#         except redis.exceptions.ConnectionError as e:
#             logger.error("CB: Redis connection error when checking trade count: %s", e)
#             return False

#     # ------------------- Quantity calculation -------------------
#     def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
#         # ... (calculate_quantity logic remains the same) ...
#         """Compute allowed quantity so that worst-case loss (entry->SL) <= breakout_per_trade_sl_amount.

#         Returns at least 1 if possible, otherwise 0 when risk per share is negligable or config missing.
#         """
#         try:
#             max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
#         except Exception:
#             logger.exception("CB: Invalid breakout_per_trade_sl_amount configured for account %s", self.account)
#             return 0

#         risk_per_share = abs(entry_price - sl_price)
#         if risk_per_share <= 0.001:
#             logger.warning("CB: Risk per share too small (%.6f). Aborting qty calc.", risk_per_share)
#             return 0

#         qty = floor(max_loss_amount / risk_per_share)
#         qty = max(0, int(qty))
#         logger.debug("CB: Calculated qty=%d (risk_per_share=%.4f, max_loss=%.2f)", qty, risk_per_share, max_loss_amount)
#         return qty

#     # ------------------- Order placement helpers -------------------
#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
#            retry=retry_if_not_exception_type(TokenException))
#     def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
#         # ... (place_order_with_retry logic remains the same) ...
#         """Place an order via Kite (wrapped to allow retry on transient failures)."""
#         core_kwargs = {
#             "tradingsymbol": symbol,
#             "quantity": quantity,
#             "transaction_type": transaction_type,
#             "product": self.kite.PRODUCT_MIS,
#             "order_type": self.kite.ORDER_TYPE_MARKET,
#             "exchange": self.kite.EXCHANGE_NSE,
#             "variety": self.kite.VARIETY_REGULAR,
#         }
#         core_kwargs.update(kwargs)
#         logger.debug("CB: Placing %s order for %s qty=%s", transaction_type, symbol, quantity)
#         return self.kite.place_order(**core_kwargs)

#     def _place_exit_order(self, trade: CashBreakoutTrade) -> Any:
#         """Place a market SELL order to exit an open BUY position."""
#         return self._place_order_with_retry(trade.symbol, trade.quantity, "SELL")

#     # ------------------- Candle processing & entry creation -------------------
#     def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
#         """Triggered when a completed 1-minute candle is received.
#         Uses hardcoded 1:2.5 R:R for target calculation.
#         """
#         symbol = candle_payload.get("symbol")
#         if not symbol:
#             logger.debug("CB: Received candle without symbol, ignoring")
#             return

#         # Avoid concurrent duplicate registration for the same symbol
#         if redis_client.sismember(self.active_entries_set, symbol):
#             logger.debug("CB: %s is already actively monitored. Skipping candle.", symbol)
#             return

#         # Respect per-symbol daily max trades
#         closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
#         if closed_count >= self.MAX_TRADES_PER_STOCK:
#             logger.debug("CB: %s skipped - reached max closed trades for today (%d)", symbol, closed_count)
#             return

#         prev_high = _get_prev_day_high(redis_client, symbol)
#         if prev_high is None:
#             logger.debug("CB: prev day high missing for %s - skipping", symbol)
#             return

#         # Extract candle fields defensively
#         try:
#             low = float(candle_payload.get("low") or 0.0)
#             high = float(candle_payload.get("high") or 0.0)
#             vol = int(candle_payload.get("volume") or 0)
#             candle_open = float(candle_payload.get("open") or 0.0)
#             candle_close = float(candle_payload.get("close") or 0.0)
#         except Exception:
#             logger.exception("CB: Invalid candle payload for %s: %s", symbol, candle_payload)
#             return

#         # Use current candle close as reference price for filters
#         ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
#         
#         # --- Entry Filters (omitting checks for clarity/focus on new features) ---
#         if not (candle_close > candle_open):
#             logger.debug("CB(%s): Candle not bullish (open=%.2f close=%.2f).", symbol, candle_open, candle_close)
#             return

#         if not (low < prev_high < candle_close):
#             logger.debug("CB(%s): prev_high=%.3f not inside (low=%.3f, close=%.3f)", symbol, prev_high, low, candle_close)
#             return

#         if not (candle_open < prev_high):
#             logger.debug("CB(%s): candle opened above prev_high (open=%.3f prev_high=%.3f)", symbol, candle_open, prev_high)
#             return

#         size_pct = (high - low) / ref_price if ref_price else 0.0
#         if size_pct > BREAKOUT_MAX_CANDLE_PCT:
#             logger.debug("CB(%s): Candle too large (size_pct=%.4f > %.4f).", symbol, size_pct, BREAKOUT_MAX_CANDLE_PCT)
#             return

#         # --- Money Power Filter (Static + Dynamic Accumulation) ---
#         money_power_threshold = getattr(self.account, "money_power_threshold", 0)
#         money_power_enabled = getattr(self.account, "money_power_filter_enabled", False)
#         
#         dyn_vol_enabled = getattr(self.account, "volume_price_accumulation_enabled", False)
#         dyn_vol_multiplier = getattr(self.account, "volume_price_accumulation_multiplier", 10000000)

#         effective_threshold = getattr(self.account, "breakout_volume_price_threshold", 0)
#         if money_power_enabled:
#             effective_threshold = max(effective_threshold, money_power_threshold)
#             
#         if dyn_vol_enabled:
#             now_time = dt.now(IST).time()
#             start_time = self.account.trading_start_time
#             time_diff_minutes = 0
#             try:
#                 start_dt_today = dt.combine(dt.now(IST).date(), start_time)
#                 now_dt_today = dt.combine(dt.now(IST).date(), now_time)
#                 time_diff_minutes = max(1, int((now_dt_today - start_dt_today).total_seconds() / 60))
#             except Exception:
#                 logger.warning("CB: Failed to calculate minutes elapsed for dynamic volume accumulation.")

#             if time_diff_minutes > 0:
#                 dynamic_threshold = dyn_vol_multiplier * time_diff_minutes
#                 effective_threshold = max(effective_threshold, dynamic_threshold)

#         volume_price = vol * ref_price

#         if volume_price <= effective_threshold:
#             logger.debug("CB(%s): Money Power below effective threshold (vp=%.2f, thresh=%.2f).", 
#                         symbol, volume_price, effective_threshold)
#             return
#         # --- END Money Power Filter ---

#         # Compute PENDING entry / stop / tentative target
#         entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
#         stop_level = low - (low * STOP_OFFSET_PCT)
#         stop_distance_prelim = entry_level - stop_level
#         
#         # Target calculated at hardcoded 2.5R
#         target_level_prelim = entry_level + (self.RISK_MULTIPLIER * stop_distance_prelim)

#         try:
#             with transaction.atomic():
#                 rec = CashBreakoutTrade.objects.create(
#                     user=self.account.user,
#                     account=self.account,
#                     symbol=symbol,
#                     candle_ts=_parse_candle_ts(candle_payload.get("ts")),
#                     candle_open=candle_open,
#                     candle_high=high,
#                     candle_low=low,
#                     candle_close=candle_close,
#                     candle_volume=vol,
#                     prev_day_high=prev_high,
#                     entry_level=round(entry_level, 6),
#                     stop_level=round(stop_level, 6),
#                     target_level=round(target_level_prelim, 6),
#                     volume_price=volume_price,
#                     # Removed Cost SL related fields from creation
#                     status="PENDING",
#                 )

#                 self.pending_trades[symbol] = rec
#                 redis_client.sadd(self.active_entries_set, symbol)
#                 logger.info("CB: Registered PENDING breakout %s (db_id=%s, entry=%.4f stop=%.4f, target=%.4f)",
#                             symbol, rec.id, entry_level, stop_level, target_level_prelim)
#         except Exception as e:
#             logger.exception("CB: Failed to create PENDING trade for %s: %s", symbol, e)

#     # ------------------- Attempt entry when LTP crosses entry level -------------------
#     def _try_enter_pending(self) -> None:
#         # ... (try_enter_pending logic remains mostly the same, ensuring it uses the updated RISK_MULTIPLIER implicitly through reconcile_trades) ...
#         """Attempt to enter any PENDING trades if live LTP crosses the entry price."""
#         if not self.pending_trades:
#             return

#         live_ohlc = self._get_live_ohlc()
#         to_remove = []

#         for symbol, trade in list(self.pending_trades.items()):
#             lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
#             if redis_client.exists(lock_key):
#                 logger.debug("CB: Entry lock exists for %s, skipping this loop.", symbol)
#                 continue

#             ltp_data = live_ohlc.get(symbol)
#             ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

#             now = dt.now(IST)
#             entry_end_dt = IST.localize(dt.combine(now.date(), self.account.breakout_entry_end_time))

#             # If LTP below SL OR past entry timeout -> expire the pending trade
#             if ltp < trade.stop_level or now > entry_end_dt:
#                 if trade.status == "PENDING":
#                     trade.status = "EXPIRED"
#                     trade.save()
#                     redis_client.srem(self.active_entries_set, symbol)
#                     logger.info("CB: Pending expired for %s (ltp=%.3f stop=%.3f now=%s)", symbol, ltp, trade.stop_level, now)
#                 to_remove.append(symbol)
#                 continue

#             # Entry trigger
#             if ltp > trade.entry_level:
#                 # Acquire short-lived lock to avoid duplicated entry attempts
#                 if not redis_client.set(lock_key, "locked", nx=True, ex=5):
#                     logger.debug("CB: Failed to acquire entry lock for %s", symbol)
#                     continue

#                 try:
#                     # Calculate quantity based on estimated entry price (LTP) and SL level
#                     quantity = self._calculate_quantity(ltp, trade.stop_level)
#                     if quantity <= 0:
#                         raise ValueError("Calculated quantity <= 0")

#                     if not self._check_and_increment_trade_count(symbol):
#                         raise Exception("Global trade limit exceeded")

#                     order_id = self._place_order_with_retry(trade.symbol, quantity, "BUY")

#                     with transaction.atomic():
#                         trade.status = "PENDING_ENTRY"
#                         trade.quantity = quantity
#                         trade.entry_order_id = order_id
#                         trade.save()

#                     logger.info("CB: ENTRY ORDER PLACED for %s qty=%d order_id=%s ltp=%.4f",
#                                 symbol, quantity, order_id, ltp)

#                 except Exception as e:
#                     logger.exception("CB: Entry failed for %s: %s", symbol, e)
#                     # Roll back global trade counter on failure
#                     self._rollback_trade_count()
#                     try:
#                         trade.status = "FAILED_ENTRY"
#                         trade.save()
#                         redis_client.srem(self.active_entries_set, symbol)
#                     except Exception:
#                         logger.exception("CB: Could not mark trade failed or clean up for %s", symbol)

#                 finally:
#                     redis_client.delete(lock_key)
#                     to_remove.append(symbol)

#         for symbol in to_remove:
#             self.pending_trades.pop(symbol, None)

#     def _rollback_trade_count(self) -> None:
#         # ... (rollback_trade_count logic remains the same) ...
#         """Decrement the global daily trade count in Redis after an aborted entry attempt."""
#         try:
#             if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
#                 redis_client.decr(self.trade_count_key)
#                 logger.debug("CB: Rolled back trade count for account %s", self.account.id)
#         except Exception as e:
#             logger.warning("CB: Failed to rollback trade count: %s", e)

#     # ------------------- Reconciliation -------------------
#     @transaction.atomic
#     def reconcile_trades(self) -> None:
#         """Reconcile PENDING_ENTRY and PENDING_EXIT orders using Kite order history.
#         Updates target using the hardcoded 2.5R multiplier upon entry fill.
#         """
#         pending_qs = CashBreakoutTrade.objects.select_for_update().filter(
#             account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
#         )
#         if not pending_qs.exists():
#             return

#         for trade in pending_qs:
#             order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
#             is_entry = trade.status == "PENDING_ENTRY"

#             if not order_id:
#                 trade.status = "FAILED_ENTRY" if is_entry else "FAILED_EXIT"
#                 trade.save()
#                 if is_entry:
#                     self._rollback_trade_count()
#                 redis_client.srem(self.active_entries_set, trade.symbol)
#                 if not is_entry:
#                     redis_client.srem(self.exiting_trades_set, trade.id)
#                 logger.warning("CB: Missing order_id for trade %s; marked failed", trade.id)
#                 continue

#             try:
#                 # Respect API rate limits between calls
#                 time.sleep(RECONCILE_SLEEP_PER_CALL)
#                 order_history = self.kite.order_history(order_id)
#                 last_order = order_history[-1] if order_history else {}

#                 status = last_order.get("status")
#                 filled_qty = int(last_order.get("filled_quantity", 0))

#                 if is_entry:
#                     if status == "COMPLETE" and filled_qty > 0:
#                         executed_entry_price = float(last_order.get("average_price", 0.0))
#                         quantity = filled_qty
#                         # Recalculate target based on actual entry price and hardcoded 2.5R
#                         risk_per_share = executed_entry_price - trade.stop_level
#                         dynamic_target_level = executed_entry_price + (self.RISK_MULTIPLIER * risk_per_share)

#                         trade.status = "OPEN"
#                         trade.entry_price = executed_entry_price
#                         trade.quantity = quantity
#                         trade.entry_time = timezone.now()
#                         trade.target_level = dynamic_target_level # Use the new 2.5R target
#                         trade.save()

#                         self.open_trades[trade.symbol] = trade
#                         self.pending_trades.pop(trade.symbol, None)

#                         logger.info("CB: Entry reconciled for %s entry=%.4f qty=%d target=%.4f (2.5R)",
#                                     trade.symbol, executed_entry_price, quantity, dynamic_target_level)

#                     elif status in ("REJECTED", "CANCELLED", "FAILED"):
#                         self._rollback_trade_count()
#                         trade.status = "FAILED_ENTRY"
#                         trade.save()
#                         self.pending_trades.pop(trade.symbol, None)
#                         redis_client.srem(self.active_entries_set, trade.symbol)
#                         logger.warning("CB: Entry order for %s failed with status %s", trade.symbol, status)

#                 else:  # PENDING_EXIT
#                     if status == "COMPLETE" and filled_qty > 0:
#                         trade.status = "CLOSED"
#                         trade.exit_price = float(last_order.get("average_price", 0.0))
#                         trade.exit_time = timezone.now()
#                         pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#                         trade.pnl = pnl
#                         trade.save()

#                         redis_client.incrbyfloat(self.daily_pnl_key, pnl)

#                         self.open_trades.pop(trade.symbol, None)
#                         redis_client.srem(self.exiting_trades_set, trade.id)
#                         redis_client.srem(self.active_entries_set, trade.symbol)

#                         logger.info("CB: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)
#                     elif status in ("REJECTED", "CANCELLED", "FAILED"):
#                         trade.status = "OPEN"
#                         trade.exit_order_id = None
#                         trade.save()
#                         redis_client.srem(self.exiting_trades_set, trade.id)
#                         logger.warning("CB: Exit order for %s failed; reverting to OPEN", trade.symbol)

#             except TokenException as e:
#                 logger.critical("CB: TokenException while reconciling: %s", e)
#                 self.running = False
#                 break
#             except Exception as e:
#                 logger.exception("CB: Error reconciling trade %s: %s", trade.id, e)

#     # ------------------- Monitoring & Exits -------------------
#     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
#         # ... (P&L exit logic remains the same) ...
#         """Check global daily P&L targets and enforce square-off if reached."""
#         if not getattr(self.account, "breakout_pnl_exit_enabled", False):
#             return

#         try:
#             realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
#         except Exception:
#             realized_pnl = 0.0
#             logger.exception("CB: Could not read daily pnl key")

#         net_pnl = realized_pnl + unrealized_pnl
#         profit_target = getattr(self.account, "breakout_pnl_profit_target_amount", float("inf"))
#         stop_loss = -1 * getattr(self.account, "breakout_pnl_stop_loss_amount", float("inf"))

#         if net_pnl >= profit_target or net_pnl <= stop_loss:
#             reason = (f"Daily Profit Target Reached (\u20B9{profit_target:.2f})" if net_pnl >= profit_target
#                       else f"Daily Stop Loss Reached (\u20B9{-stop_loss:.2f})") # Show positive SL amount in log
#             logger.warning("CB: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
#             redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
#             self.force_square_off(reason)


#     def monitor_trades(self) -> None:
#         """Monitor all OPEN trades and apply SL/Target/Breakeven TSL logic."""
#         if not self.open_trades:
#             return

#         live_ohlc = self._get_live_ohlc()
#         unrealized_pnl = 0.0

#         now_time = dt.now(IST).time()
#         square_off_time = self.account.breakout_end_time
#         if now_time >= square_off_time:
#             logger.info("CB: Square-off time reached (now=%s). Triggering force square-off.", now_time)
#             self.force_square_off("Breakout End Time Reached")
#             return

#         for symbol, trade in list(self.open_trades.items()):
#             if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
#                 continue

#             ltp_data = live_ohlc.get(symbol)
#             if not ltp_data:
#                 continue

#             # Refresh trade from DB to ensure stop_level is up-to-date (moved to breakeven or not)
#             try:
#                 trade_latest = CashBreakoutTrade.objects.get(id=trade.id)
#                 self.open_trades[symbol] = trade_latest # Update in-memory dict
#                 trade = trade_latest  # Use the fresh object
#             except CashBreakoutTrade.DoesNotExist:
#                 logger.warning("CB: Trade %s disappeared from DB during monitoring.", trade.id)
#                 self.open_trades.pop(symbol, None)
#                 continue

#             ltp = ltp_data.get("ltp", 0.0)
#             
#             if trade.entry_price:
#                 unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
#                 risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0
#             else:
#                 risk_per_share = 0.0

#             # --- NEW: Breakeven TSL (1:1.25 R:R) Logic ---
#             # Check if TSL trigger has been hit AND SL is still at the initial level
#             if trade.entry_price and risk_per_share > 0:
#                 breakeven_trigger_price = trade.entry_price + (self.BREAKEVEN_TRIGGER_R * risk_per_share)
#                 
#                 if ltp >= breakeven_trigger_price and trade.stop_level < trade.entry_price:
#                     new_stop_level = trade.entry_price # Move SL to breakeven
#                     
#                     with transaction.atomic():
#                         # Only update if a genuine move is needed (less than the entry price)
#                         trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
#                         if trade_to_update.stop_level < trade_to_update.entry_price:
#                             trade_to_update.stop_level = new_stop_level
#                             trade_to_update.save(update_fields=['stop_level', 'updated_at'])
#                             
#                             # Update the in-memory copy for immediate use
#                             trade.stop_level = new_stop_level
#                             logger.info("CB: Breakeven Trigger (%.2fR) Hit for %s. SL moved to Entry (%.4f).", 
#                                         self.BREAKEVEN_TRIGGER_R, symbol, new_stop_level)

#             # --- Exit Condition 1: Hard Stop Loss or Trailed SL Hit ---
#             if ltp <= trade.stop_level:
#                 reason = "Hard Stop Loss Hit" if trade.stop_level < trade.entry_level else "Breakeven SL Hit"
#                 logger.info("CB: %s for %s ltp=%.4f stop=%.4f", reason, symbol, ltp, trade.stop_level)
#                 self.exit_trade(trade, ltp, reason)
#                 continue

#             # --- Exit Condition 2: Target Hit (2.5R) ---
#             if ltp >= trade.target_level:
#                 logger.info("CB: Target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
#                 self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
#                 continue

#         # After scanning all open trades, check global P&L constraints
#         self._check_pnl_exit_conditions(unrealized_pnl)

#     def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
#         # ... (exit_trade logic remains the same) ...
#         """Place an exit order for an OPEN trade.

#         Uses Redis set to prevent duplicate exit orders for the same trade.
#         """
#         if trade.status != "OPEN":
#             logger.debug("CB: exit_trade called for non-OPEN trade %s (status=%s)", trade.id, trade.status)
#             return

#         if redis_client.sismember(self.exiting_trades_set, trade.id):
#             logger.debug("CB: exit already in progress for trade %s", trade.id)
#             return

#         try:
#             order_id = self._place_exit_order(trade)
#             with transaction.atomic():
#                 trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
#                 trade_to_update.status = "PENDING_EXIT"
#                 trade_to_update.exit_reason = reason
#                 trade_to_update.exit_order_id = order_id
#                 trade_to_update.save()
#                 redis_client.sadd(self.exiting_trades_set, trade_to_update.id)

#             logger.info("CB: EXIT PLACED for %s reason=%s order_id=%s", trade.symbol, reason, order_id)
#         except Exception as e:
#             logger.exception("CB: Failed to place exit for %s: %s", trade.symbol, e)

#     def force_square_off(self, reason: str) -> None:
#         # ... (force_square_off logic remains the same) ...
#         """Attempt to close all OPEN trades by placing exit orders.

#         This will iterate over open_trades and call exit_trade().
#         """
#         logger.info("CB: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
#         for symbol, trade in list(self.open_trades.items()):
#             if trade.status == "OPEN":
#                 try:
#                     self.exit_trade(trade, None, reason)
#                     time.sleep(0.1)
#                 except Exception:
#                     logger.exception("CB: Failed to square off %s", symbol)

#     # ------------------- Redis PubSub listener -------------------
#     def _subscribe_candles_thread(self) -> None:
#         # ... (_subscribe_candles_thread logic remains the same) ...
#         """Thread target that subscribes to candle pubsub channel and calls _process_candle."""
#         if not self.running:
#             return
#         pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
#         try:
#             pubsub.subscribe(CANDLE_CHANNEL)
#             logger.info("CB: Subscribed to %s", CANDLE_CHANNEL)
#         except Exception:
#             logger.exception("CB: Failed to subscribe to candle channel")
#             return

#         for msg in pubsub.listen():
#             if not self.running:
#                 break
#             try:
#                 if not msg or msg.get("type") != "message":
#                     continue
#                 raw = msg.get("data")
#                 if isinstance(raw, bytes):
#                     raw = raw.decode("utf-8")
#                 payload = json.loads(raw)
#                 if isinstance(payload, list) and payload:
#                     payload = payload[0]

#                 now_time = dt.now(IST).time()
#                 if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
#                     self._process_candle(payload)
#             except Exception:
#                 logger.exception("CB: Error processing pubsub message")

#     # ------------------- Main run loop -------------------
#     def run(self) -> None:
#         # ... (run logic remains the same) ...
#         """Start the client loop: daily reset, spawn pubsub thread, and run monitoring + reconciliation."""
#         if not self.running:
#             return

#         logger.info("CashBreakoutClient: starting for user=%s", self.account.user.username)
#         self._daily_reset_trades()
#         threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_sub").start()

#         while self.running:
#             try:
#                 now_ts = time.time()
#                 self.account.refresh_from_db()

#                 self._try_enter_pending()
#                 self.monitor_trades()

#                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
#                     self.reconcile_trades()
#                     self.last_reconcile_time = now_ts

#                 if not getattr(self.account, "is_breakout_cash_active", True):
#                     logger.warning("CB: Strategy disabled in dashboard for %s - stopping", self.account.user.username)
#                     self.running = False

#                 time.sleep(0.1)

#             except Account.DoesNotExist:
#                 logger.error("CB: Account no longer exists - stopping thread")
#                 self.running = False
#             except Exception as e:
#                 logger.critical("CB: Unhandled error in main loop: %s", e, exc_info=True)
#                 self.running = False

#         logger.info("CashBreakoutClient: stopped for user=%s", self.account.user.username)

#     def stop(self) -> None:
#         """Externally stop the client thread safely."""
#         self.running = False

"""
Refactored CashBreakout client module

Features:
- Hardcoded Risk:Reward target of 1:2.5
- Hardcoded Breakeven Trailing Stop Loss (TSL) move to entry at 1:1.25R
- Cost-SL feature removed
- Robust logging at debug/info/warning/error/critical levels
- Defensive checks for Redis/Kite/DB failures

Notes:
- This file expects Django models `Account` and `CashBreakoutTrade` and helper utils
  `get_redis_connection` and `get_kite` to be available in the project.
- Configuration constants are overridable from Django settings where appropriate.

"""

import json
import time
import logging
import threading
from math import floor
from datetime import datetime as dt, timedelta, date, time as dt_time
from typing import Dict, Optional, Any

import pytz
import redis
from django.conf import settings
from django.db import transaction, models
from django.utils import timezone
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException

from trading.models import Account, CashBreakoutTrade
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# ---------------------------------------------------------------------------
# Configurable constants (can override in Django settings)
# ---------------------------------------------------------------------------
CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)   # 0.01%
STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)     # 0.02%
BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007)  # 0.7%
RECONCILIATION_INTERVAL_SECONDS = getattr(settings, "BREAKOUT_RECON_INTERVAL", 3)
API_CALL_LIMIT_PER_SECOND = getattr(settings, "BREAKOUT_API_CALL_LIMIT_PER_SECOND", 10)
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# Hardcoded risk-management constants
RISK_MULTIPLIER = 2.5           # Target: 1 : 2.5
BREAKEVEN_TRIGGER_R = 1.25      # Move SL to entry once price hits 1.25R

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def _get_prev_day_high(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
    """Read previous day high from Redis hash.

    Returns float(high) or None on missing/parse error.
    """
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            logger.debug("_get_prev_day_high: no prev high for %s", symbol)
            return None
        parsed = json.loads(raw)
        high = parsed.get("high")
        return float(high) if high is not None else None
    except Exception as exc:
        logger.exception("_get_prev_day_high: failed for %s: %s", symbol, exc)
        return None


def _parse_candle_ts(ts_str: Optional[str]) -> dt:
    """Parse an ISO timestamp and return timezone-aware IST datetime.

    If parsing fails, fallback to timezone.now().
    """
    if not ts_str:
        return timezone.now()
    try:
        dt_obj = dt.fromisoformat(ts_str)
        if dt_obj.tzinfo is None:
            return IST.localize(dt_obj)
        return dt_obj.astimezone(IST)
    except Exception:
        logger.warning("_parse_candle_ts: failed to parse '%s', falling back to now()", ts_str)
        return timezone.now()


# ---------------------------------------------------------------------------
# Main client
# ---------------------------------------------------------------------------
class CashBreakoutClient:
    """Client to monitor 1-minute candles and execute breakout trades.

    - Registers PENDING trades on breakout candles
    - Attempts market entries when LTP crosses entry level
    - Reconciles order fills with Kite and updates DB
    - Monitors OPEN trades and applies breakeven and target exits
    """

    MAX_TRADES_PER_STOCK = 2
    DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST

    # Keep class-level constants for clarity (mirrors module-level ones)
    RISK_MULTIPLIER = RISK_MULTIPLIER
    BREAKEVEN_TRIGGER_R = BREAKEVEN_TRIGGER_R

    def __init__(self, account: Account):
        self.account = account
        self.kite = None
        try:
            self.kite = get_kite(account)
        except Exception:
            logger.exception("CB: Failed to initialize Kite for account=%s", account)

        # Runtime state
        self.running = True
        self.last_reconcile_time = time.time()
        self.open_trades: Dict[str, CashBreakoutTrade] = {}
        self.pending_trades: Dict[str, CashBreakoutTrade] = {}
        self.today_str = dt.now(IST).date().isoformat()

        # Redis keys (scoped to account + date where appropriate)
        self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
        self.active_entries_set = f"breakout_active_entries:{self.account.id}"
        self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}"
        self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"
        self.daily_pnl_key = f"cb_daily_realized_pnl:{self.account.id}:{self.today_str}"

        if not redis_client:
            logger.error("CB: Redis client unavailable. Disabling client for account=%s", self.account)
            self.running = False
            return

        # Load state from DB/Redis
        self._load_trades_from_db()
        logger.debug("CB: Initialized for account=%s user=%s", self.account.id, self.account.user.username)

    # ------------------- Daily housekeeping -------------------
    def _daily_reset_trades(self) -> None:
        """Reset DB + Redis state once daily after DAILY_RESET_TIME.

        Uses a redis NX flag to ensure idempotence across multiple processes.
        """
        now_ist = dt.now(IST)
        reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME

        target_reset_date = now_ist.date()
        if now_ist.time() < dt_time(0, 30):
            # Attribute early-morning time to previous day
            target_reset_date = now_ist.date() - timedelta(days=1)

        reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

        if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
            logger.warning("CB(%s): Performing daily reset for date=%s", self.account.user.username, target_reset_date)
            try:
                CashBreakoutTrade.objects.filter(account=self.account).delete()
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
            except Exception as exc:
                logger.critical("CB(%s): Daily reset failed: %s", self.account.user.username, exc, exc_info=True)
                # Remove the flag so another attempt can be made later
                try:
                    redis_client.delete(reset_flag_key)
                except Exception:
                    logger.exception("CB: Failed to clear reset flag %s", reset_flag_key)

    # ------------------- DB/Redis loading -------------------
    def _load_trades_from_db(self) -> None:
        """Load active trades from DB into in-memory dicts and reflect Redis sets."""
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

            logger.info("CB(%s): Loaded %d open trades and %d pending trades from DB.",
                        self.account.user.username, len(self.open_trades), len(self.pending_trades))
        except Exception as exc:
            logger.exception("CB(%s): _load_trades_from_db failed: %s", self.account.user.username, exc)

    def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
        """Return mapping symbol -> closed trades count for today."""
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        closed_qs = CashBreakoutTrade.objects.filter(
            account=self.account, status="CLOSED", created_at__gte=today_start
        ).values("symbol").annotate(count=models.Count("symbol"))
        return {item["symbol"]: item["count"] for item in closed_qs}

    def _get_live_ohlc(self) -> Dict[str, Any]:
        """Retrieve cached live OHLC map from Redis; return empty dict on failure."""
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            return json.loads(raw) if raw else {}
        except Exception:
            logger.exception("CB: Failed to load live OHLC from Redis")
            return {}

    def _get_sectors(self, key: str) -> list:
        """Load sector list JSON from Redis for top-N filters."""
        try:
            raw = redis_client.get(key)
            return json.loads(raw) if raw else []
        except Exception:
            logger.exception("CB: Failed to load sectors for key %s", key)
            return []

    # ------------------- Redis atomic trade count check -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
           retry=retry_if_not_exception_type(TokenException))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        """Atomically ensure the global daily trade limit is not exceeded.

        Returns True if increment successful (trade allowed), False otherwise.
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
        except redis.exceptions.ConnectionError as exc:
            logger.error("CB: Redis connection error checking trade count: %s", exc)
            return False
        except Exception:
            logger.exception("CB: Unexpected error while checking trade count for %s", symbol)
            return False

    # ------------------- Quantity calculation -------------------
    def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
        """Compute allowed quantity such that worst-case loss <= breakout_per_trade_sl_amount.

        Returns integer quantity (>=0)."""
        try:
            max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
        except Exception:
            logger.exception("CB: Invalid breakout_per_trade_sl_amount for account %s", self.account)
            return 0

        risk_per_share = abs(entry_price - sl_price)
        if risk_per_share <= 0.001:
            logger.warning("CB: Risk per share too small (%.6f) for symbol; refusing to calc qty.", risk_per_share)
            return 0

        qty = floor(max_loss_amount / risk_per_share)
        qty = max(0, int(qty))
        logger.debug("CB: _calculate_quantity entry=%.4f sl=%.4f risk_per_share=%.4f qty=%d",
                     entry_price, sl_price, risk_per_share, qty)
        return qty

    # ------------------- Order placement helpers -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
           retry=retry_if_not_exception_type(TokenException))
    def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
        """Place an order via Kite with retries.

        Returns the order id or raises on persistent failure.
        """
        if not self.kite:
            raise RuntimeError("Kite client not initialized")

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
        logger.debug("CB: Placing %s order for %s qty=%s kwargs=%s", transaction_type, symbol, quantity, kwargs)
        return self.kite.place_order(**core_kwargs)

    def _place_exit_order(self, trade: CashBreakoutTrade) -> Any:
        """Place a market SELL order to exit a long position."""
        return self._place_order_with_retry(trade.symbol, trade.quantity, "SELL")

    # ------------------- Candle processing & entry creation -------------------
    def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
        """Handle completed 1-minute candle messages and register PENDING trades when filters pass.

        Calculates entry/stop/target using hardcoded R:R values.
        """
        symbol = candle_payload.get("symbol")
        if not symbol:
            logger.debug("CB: Ignoring candle without symbol")
            return

        # Prevent duplicate active monitoring
        if redis_client.sismember(self.active_entries_set, symbol):
            logger.debug("CB: %s already monitored, skipping candle", symbol)
            return

        # Per-symbol daily limit
        closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
        if closed_count >= self.MAX_TRADES_PER_STOCK:
            logger.debug("CB: %s skipped - reached daily max closed trades (%d)", symbol, closed_count)
            return

        prev_high = _get_prev_day_high(redis_client, symbol)
        if prev_high is None:
            logger.debug("CB: prev day high missing for %s - skipping", symbol)
            return

        # Defensive parsing of candle fields
        try:
            low = float(candle_payload.get("low") or 0.0)
            high = float(candle_payload.get("high") or 0.0)
            vol = int(candle_payload.get("volume") or 0)
            candle_open = float(candle_payload.get("open") or 0.0)
            candle_close = float(candle_payload.get("close") or 0.0)
        except Exception:
            logger.exception("CB: Invalid candle payload for %s: %s", symbol, candle_payload)
            return

        # Reference price for size/volume calculations
        ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)

        # Basic entry filters (bull candle, prev_high inside range, candle opened below prev_high)
        if not (candle_close > candle_open):
            logger.debug("CB(%s): candle not bullish open=%.4f close=%.4f", symbol, candle_open, candle_close)
            return

        if not (low < prev_high < candle_close):
            logger.debug("CB(%s): prev_high=%.4f not in (low=%.4f, close=%.4f)", symbol, prev_high, low, candle_close)
            return

        if not (candle_open < prev_high):
            logger.debug("CB(%s): candle opened at/above prev_high open=%.4f prev_high=%.4f", symbol, candle_open, prev_high)
            return

        size_pct = (high - low) / ref_price if ref_price else 0.0
        if size_pct > BREAKOUT_MAX_CANDLE_PCT:
            logger.debug("CB(%s): candle too large size_pct=%.4f > %.4f", symbol, size_pct, BREAKOUT_MAX_CANDLE_PCT)
            return

        # --- Money power / volume-price accumulation filters ---
        money_power_enabled = getattr(self.account, "money_power_filter_enabled", False)
        money_power_threshold = getattr(self.account, "money_power_threshold", 0)
        dyn_vol_enabled = getattr(self.account, "volume_price_accumulation_enabled", False)
        dyn_vol_multiplier = getattr(self.account, "volume_price_accumulation_multiplier", 10000000)
        effective_threshold = getattr(self.account, "breakout_volume_price_threshold", 0)

        if money_power_enabled:
            effective_threshold = max(effective_threshold, money_power_threshold)

        if dyn_vol_enabled:
            # approximate minutes elapsed since trading_start_time
            try:
                now_time = dt.now(IST).time()
                start_time = self.account.trading_start_time
                start_dt_today = dt.combine(dt.now(IST).date(), start_time)
                now_dt_today = dt.combine(dt.now(IST).date(), now_time)
                time_diff_minutes = max(1, int((now_dt_today - start_dt_today).total_seconds() / 60))
                dynamic_threshold = dyn_vol_multiplier * time_diff_minutes
                effective_threshold = max(effective_threshold, dynamic_threshold)
            except Exception:
                logger.warning("CB: Failed to compute dynamic accumulation threshold for %s", symbol)

        volume_price = vol * ref_price
        if volume_price <= effective_threshold:
            logger.debug("CB(%s): volume_price %.2f below effective_threshold %.2f", symbol, volume_price, effective_threshold)
            return

        # Compute entry/stop/target levels
        entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
        stop_level = low - (low * STOP_OFFSET_PCT)
        stop_distance_prelim = entry_level - stop_level
        target_level_prelim = entry_level + (self.RISK_MULTIPLIER * stop_distance_prelim)

        try:
            with transaction.atomic():
                rec = CashBreakoutTrade.objects.create(
                    user=self.account.user,
                    account=self.account,
                    symbol=symbol,
                    candle_ts=_parse_candle_ts(candle_payload.get("ts")),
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

                self.pending_trades[symbol] = rec
                redis_client.sadd(self.active_entries_set, symbol)
                logger.info("CB: Registered PENDING trade %s id=%s entry=%.4f stop=%.4f target=%.4f",
                            symbol, rec.id, entry_level, stop_level, target_level_prelim)
        except Exception as exc:
            logger.exception("CB: Failed to create PENDING trade for %s: %s", symbol, exc)

    # ------------------- Attempt entry when LTP crosses entry level -------------------
    def _try_enter_pending(self) -> None:
        """Try to enter any PENDING trades when live LTP crosses the entry level."""
        if not self.pending_trades:
            return

        live_ohlc = self._get_live_ohlc()
        to_remove = []

        for symbol, trade in list(self.pending_trades.items()):
            lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
            if redis_client.exists(lock_key):
                logger.debug("CB: Entry lock exists for %s; skipping", symbol)
                continue

            ltp_data = live_ohlc.get(symbol)
            ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

            now = dt.now(IST)
            try:
                entry_end_dt = IST.localize(dt.combine(now.date(), self.account.breakout_entry_end_time))
            except Exception:
                logger.warning("CB: Invalid breakout_entry_end_time configured for account %s", self.account)
                entry_end_dt = now + timedelta(minutes=1)

            # Expire pending if LTP below SL or past entry window
            if ltp < trade.stop_level or now > entry_end_dt:
                if trade.status == "PENDING":
                    trade.status = "EXPIRED"
                    trade.save()
                    redis_client.srem(self.active_entries_set, symbol)
                    logger.info("CB: Pending expired for %s ltp=%.4f stop=%.4f now=%s", symbol, ltp, trade.stop_level, now)
                to_remove.append(symbol)
                continue

            # Entry trigger
            if ltp > trade.entry_level:
                # Acquire short-lived lock to avoid duplicate entries
                if not redis_client.set(lock_key, "locked", nx=True, ex=5):
                    logger.debug("CB: Failed to acquire entry lock for %s", symbol)
                    continue

                try:
                    quantity = self._calculate_quantity(ltp, trade.stop_level)
                    if quantity <= 0:
                        raise ValueError("Calculated quantity <= 0")

                    if not self._check_and_increment_trade_count(symbol):
                        raise Exception("Global trade limit exceeded")

                    order_id = self._place_order_with_retry(trade.symbol, quantity, "BUY")

                    with transaction.atomic():
                        trade.status = "PENDING_ENTRY"
                        trade.quantity = quantity
                        trade.entry_order_id = order_id
                        trade.save()

                    logger.info("CB: ENTRY ORDER PLACED for %s qty=%d order_id=%s ltp=%.4f",
                                symbol, quantity, order_id, ltp)
                except Exception as exc:
                    logger.exception("CB: Entry failed for %s: %s", symbol, exc)
                    # Roll back the trade counter and mark as failed
                    self._rollback_trade_count()
                    try:
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        redis_client.srem(self.active_entries_set, symbol)
                    except Exception:
                        logger.exception("CB: Could not mark trade failed or cleanup for %s", symbol)
                finally:
                    try:
                        redis_client.delete(lock_key)
                    except Exception:
                        logger.exception("CB: Failed to delete entry lock %s", lock_key)
                    to_remove.append(symbol)

        for symbol in to_remove:
            self.pending_trades.pop(symbol, None)

    def _rollback_trade_count(self) -> None:
        """Decrement global daily trade count after an aborted entry attempt."""
        try:
            if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
                redis_client.decr(self.trade_count_key)
                logger.debug("CB: Rolled back trade count for account=%s", self.account.id)
        except Exception as exc:
            logger.warning("CB: Failed to rollback trade count: %s", exc)

    # ------------------- Reconciliation -------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        """Reconcile PENDING_ENTRY and PENDING_EXIT with Kite order history.

        On successful entry fill: update entry_price, quantity, target computed using hardcoded 2.5R.
        On exit fills: mark CLOSED and accumulate realized pnl in Redis.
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
                # Rate-limit API calls
                time.sleep(RECONCILE_SLEEP_PER_CALL)
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}

                status = last_order.get("status")
                filled_qty = int(last_order.get("filled_quantity", 0))

                if is_entry:
                    if status == "COMPLETE" and filled_qty > 0:
                        executed_entry_price = float(last_order.get("average_price", 0.0))
                        quantity = filled_qty
                        # Recompute dynamic target using actual entry price
                        risk_per_share = executed_entry_price - trade.stop_level
                        dynamic_target_level = executed_entry_price + (self.RISK_MULTIPLIER * risk_per_share)

                        trade.status = "OPEN"
                        trade.entry_price = executed_entry_price
                        trade.quantity = quantity
                        trade.entry_time = timezone.now()
                        trade.target_level = dynamic_target_level
                        trade.save()

                        self.open_trades[trade.symbol] = trade
                        self.pending_trades.pop(trade.symbol, None)

                        logger.info("CB: Entry reconciled for %s entry=%.4f qty=%d target=%.4f",
                                    trade.symbol, executed_entry_price, quantity, dynamic_target_level)

                    elif status in ("REJECTED", "CANCELLED", "FAILED"):
                        self._rollback_trade_count()
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        self.pending_trades.pop(trade.symbol, None)
                        redis_client.srem(self.active_entries_set, trade.symbol)
                        logger.warning("CB: Entry order for %s failed status %s", trade.symbol, status)

                else:  # PENDING_EXIT
                    if status == "COMPLETE" and filled_qty > 0:
                        trade.status = "CLOSED"
                        trade.exit_price = float(last_order.get("average_price", 0.0))
                        trade.exit_time = timezone.now()
                        pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                        trade.pnl = pnl
                        trade.save()

                        try:
                            redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                        except Exception:
                            logger.exception("CB: Failed to update daily pnl in Redis for trade %s", trade.id)

                        self.open_trades.pop(trade.symbol, None)
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        redis_client.srem(self.active_entries_set, trade.symbol)

                        logger.info("CB: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)

                    elif status in ("REJECTED", "CANCELLED", "FAILED"):
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        logger.warning("CB: Exit order for %s failed; reverted to OPEN", trade.symbol)

            except TokenException as exc:
                logger.critical("CB: TokenException while reconciling: %s", exc)
                # Stop processing further — Kite token likely invalid
                self.running = False
                break
            except Exception as exc:
                logger.exception("CB: Error reconciling trade %s: %s", getattr(trade, 'id', 'N/A'), exc)

    # ------------------- Monitoring & Exits -------------------
    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        """Check global daily P&L constraints and trigger square-off if thresholds breached."""
        if not getattr(self.account, "breakout_pnl_exit_enabled", False):
            return

        try:
            realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        except Exception:
            realized_pnl = 0.0
            logger.exception("CB: Could not read daily pnl key from Redis")

        net_pnl = realized_pnl + unrealized_pnl
        profit_target = getattr(self.account, "breakout_pnl_profit_target_amount", float("inf"))
        stop_loss = -1 * getattr(self.account, "breakout_pnl_stop_loss_amount", float("inf"))

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = (f"Daily Profit Target Reached (\u20B9{profit_target:.2f})" if net_pnl >= profit_target
                      else f"Daily Stop Loss Reached (\u20B9{-stop_loss:.2f})")
            logger.warning("CB: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
            try:
                redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
            except Exception:
                logger.exception("CB: Failed to mark limit reached in Redis")
            self.force_square_off(reason)

    def monitor_trades(self) -> None:
        """Monitor all OPEN trades and apply SL/Target/Breakeven logic."""
        if not self.open_trades:
            return

        live_ohlc = self._get_live_ohlc()
        unrealized_pnl = 0.0

        now_time = dt.now(IST).time()
        square_off_time = self.account.breakout_end_time
        if now_time >= square_off_time:
            logger.info("CB: Square-off time reached (now=%s). Triggering force square-off.", now_time)
            self.force_square_off("Breakout End Time Reached")
            return

        for symbol, trade in list(self.open_trades.items()):
            # Skip if already in exit flow
            if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
                continue

            ltp_data = live_ohlc.get(symbol)
            if not ltp_data:
                continue

            # Refresh trade from DB to pick up stop changes
            try:
                trade_latest = CashBreakoutTrade.objects.get(id=trade.id)
                self.open_trades[symbol] = trade_latest
                trade = trade_latest
            except CashBreakoutTrade.DoesNotExist:
                logger.warning("CB: Trade %s missing in DB during monitor, removing from memory.", trade.id)
                self.open_trades.pop(symbol, None)
                continue

            ltp = ltp_data.get("ltp", 0.0)

            if trade.entry_price:
                unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
                risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0
            else:
                risk_per_share = 0.0

            # Breakeven TSL logic: when price reaches entry + 1.25R, move SL to entry
            if trade.entry_price and risk_per_share > 0:
                breakeven_trigger_price = trade.entry_price + (self.BREAKEVEN_TRIGGER_R * risk_per_share)
                if ltp >= breakeven_trigger_price and trade.stop_level < trade.entry_price:
                    new_stop_level = trade.entry_price
                    try:
                        with transaction.atomic():
                            trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
                            if trade_to_update.stop_level < trade_to_update.entry_price:
                                trade_to_update.stop_level = new_stop_level
                                trade_to_update.save(update_fields=["stop_level", "updated_at"])
                                # Update in-memory object
                                trade.stop_level = new_stop_level
                                logger.info("CB: Breakeven triggered for %s; SL moved to entry %.4f", symbol, new_stop_level)
                    except Exception:
                        logger.exception("CB: Failed to update breakeven SL for trade %s", trade.id)

            # Exit: SL hit
            if ltp <= trade.stop_level:
                reason = "Hard Stop Loss Hit" if trade.stop_level < trade.entry_level else "Breakeven SL Hit"
                logger.info("CB: %s for %s ltp=%.4f stop=%.4f", reason, symbol, ltp, trade.stop_level)
                self.exit_trade(trade, ltp, reason)
                continue

            # Exit: Target hit
            if ltp >= trade.target_level:
                logger.info("CB: Target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
                self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
                continue

        # After scanning trades evaluate global P&L
        self._check_pnl_exit_conditions(unrealized_pnl)

    def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
        """Place an exit order for an OPEN trade and mark it PENDING_EXIT.

        Prevents duplicate exit placement using a Redis set.
        """
        if trade.status != "OPEN":
            logger.debug("CB: exit_trade called for non-OPEN trade %s status=%s", trade.id, trade.status)
            return

        if redis_client.sismember(self.exiting_trades_set, trade.id):
            logger.debug("CB: Exit already in progress for trade %s", trade.id)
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
        except Exception as exc:
            logger.exception("CB: Failed to place exit for %s: %s", trade.symbol, exc)

    def force_square_off(self, reason: str) -> None:
        """Attempt to close all OPEN trades by placing exit orders."""
        logger.info("CB: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == "OPEN":
                try:
                    self.exit_trade(trade, None, reason)
                    time.sleep(0.1)
                except Exception:
                    logger.exception("CB: Failed to square off %s", symbol)

    # ------------------- Redis PubSub listener -------------------
    def _subscribe_candles_thread(self) -> None:
        """Thread target that subscribes to Redis candle channel and invokes _process_candle."""
        if not self.running:
            return
        pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        try:
            pubsub.subscribe(CANDLE_CHANNEL)
            logger.info("CB: Subscribed to %s", CANDLE_CHANNEL)
        except Exception:
            logger.exception("CB: Failed to subscribe to candle channel %s", CANDLE_CHANNEL)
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
                if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
                    self._process_candle(payload)
            except Exception:
                logger.exception("CB: Error processing pubsub message")

    # ------------------- Main run loop -------------------
    def run(self) -> None:
        """Start the client: spawn pubsub thread and run reconcile/monitor/entry loops."""
        if not self.running:
            return

        logger.info("CashBreakoutClient: starting for user=%s", self.account.user.username)
        # Ensure a daily reset check on start
        self._daily_reset_trades()
        threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_sub").start()

        while self.running:
            try:
                now_ts = time.time()
                # Refresh account (pick up dashboard toggles)
                self.account.refresh_from_db()

                # Attempt entries and monitor existing positions
                self._try_enter_pending()
                self.monitor_trades()

                # Periodic reconciliation
                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts

                # Stop if strategy disabled from dashboard
                if not getattr(self.account, "is_breakout_cash_active", True):
                    logger.warning("CB: Strategy disabled for %s - stopping", self.account.user.username)
                    self.running = False

                time.sleep(0.1)

            except Account.DoesNotExist:
                logger.error("CB: Account no longer exists - stopping thread")
                self.running = False
            except Exception as exc:
                logger.critical("CB: Unhandled error in main loop: %s", exc, exc_info=True)
                self.running = False

        logger.info("CashBreakoutClient: stopped for user=%s", self.account.user.username)

    def stop(self) -> None:
        """Externally stop the client loop safely."""
        self.running = False
