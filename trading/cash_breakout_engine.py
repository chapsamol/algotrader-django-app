

# """
# CashBreakout Client (Long Buy Engine)
# - Core long breakout logic utilizing previous day high (PDH) as a key reference.
# - Implements hardcoded 1:2.5 Risk:Reward Target.
# - Implements hardcoded 1:1.25 R:R Breakeven Trailing Stop Loss (TSL) logic.
# - Enforces an individual 6-minute expiry window for entry monitoring per trade.
# - NOW USES REDIS STREAMS FOR RELIABLE CANDLE CONSUMPTION.
# """

# import json
# import time
# import logging
# import threading
# from math import floor
# from datetime import datetime as dt, timedelta, date, time as dt_time
# from typing import Dict, Optional, Any, List

# import pytz
# import redis
# from django.db import transaction, models
# from django.utils import timezone
# from django.conf import settings
# from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# from kiteconnect.exceptions import TokenException

# from trading.models import Account, CashBreakoutTrade
# from trading.utils import get_redis_connection, get_kite

# logger = logging.getLogger(__name__)
# IST = pytz.timezone("Asia/Kolkata")
# redis_client = get_redis_connection()

# # ---------------------------------------------------------------------------
# # Configuration constants
# # ---------------------------------------------------------------------------
# CANDLE_STREAM_KEY = getattr(settings, "BREAKOUT_CANDLE_STREAM", "candle_1m")
# LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
# PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
# ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)  # Buffer above high for entry trigger
# STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)    # Buffer below low for initial stop loss
# BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007) # 0.7% max candle size

# # --- HARDCODED RISK MANAGEMENT PARAMETERS ---
# RISK_MULTIPLIER = 2.5                                  # Target R:R is 1:2.5
# BREAKEVEN_TRIGGER_R = 1.25                             # TSL moves to entry at 1.25R
# MAX_MONITORING_MINUTES = 6                             # Max time to wait for entry
# # --------------------------------------------

# RECONCILIATION_INTERVAL_SECONDS = 3
# API_CALL_LIMIT_PER_SECOND = 10
# RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# # ---------------------------------------------------------------------------
# # Helper functions
# # ---------------------------------------------------------------------------

# def _get_prev_day_high(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
#     """Return the previous day high for `symbol` from Redis (or None)."""
#     try:
#         raw = redis_conn.hget(PREV_DAY_HASH, symbol)
#         if not raw:
#             return None
#         # Defensive decoding for Redis bytes
#         if isinstance(raw, bytes):
#             raw = raw.decode('utf-8')

#         parsed = json.loads(raw)
#         return float(parsed.get("high")) if parsed.get("high") is not None else None
#     except Exception as e:
#         logger.exception("_get_prev_day_high: failed to read prev day high for %s: %s", symbol, e)
#         return None


# def _parse_candle_ts(ts_str: Optional[str]) -> dt:
#     """Parse ISO timestamp to timezone-aware IST datetime. If parsing fails, return now()."""
#     if not ts_str:
#         return timezone.now()
#     try:
#         dt_obj = dt.fromisoformat(ts_str)
#         if dt_obj.tzinfo is None:
#             return IST.localize(dt_obj)
#         return dt_obj.astimezone(IST)
#     except Exception:
#         logger.warning("_parse_candle_ts: failed to parse '%s', falling back to now()", ts_str)
#         return timezone.now()

# # ---------------------------------------------------------------------------
# # Main Client Class
# # ---------------------------------------------------------------------------

# class CashBreakoutClient:
#     """Client that monitors 1-minute candles and executes breakout entries/exits."""

#     MAX_TRADES_PER_STOCK = 2
#     DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST daily reset
#     RISK_MULTIPLIER = 2.5
#     BREAKEVEN_TRIGGER_R = 1.25
#     MAX_MONITORING_MINUTES = 6

#     def __init__(self, account: Account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.running = True
#         self.last_reconcile_time = time.time()
#         self.open_trades: Dict[str, CashBreakoutTrade] = {}
#         self.pending_trades: Dict[str, CashBreakoutTrade] = {}
#         self.today_str = dt.now(IST).date().isoformat()
        
#         # Redis Stream Configuration
#         self.group_name = f"CB_GROUP:{self.account.id}"
#         self.consumer_name = f"CB_CONSUMER:{threading.get_ident()}" # Unique per running thread

#         # Redis keys
#         self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
#         self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
#         self.active_entries_set = f"breakout_active_entries:{self.account.id}"
#         self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}"
#         self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"
#         self.daily_pnl_key = f"cb_daily_realized_pnl:{self.account.id}:{self.today_str}"

#         if not redis_client:
#             logger.error("CashBreakoutClient: Redis is unavailable; disabling client for account=%s", self.account)
#             self.running = False
#             return

#         # Initialize Redis Stream Consumer Group (idempotent operation)
#         try:
#             # MKSTREAM=True creates the stream if it doesn't exist. '0' reads historical/pending messages.
#             # Using $ as ID would be more common for only new messages, but '0' is safer for initial setup
#             # We will use '0' and handle pending separately
#             redis_client.xgroup_create(CANDLE_STREAM_KEY, self.group_name, id='0', mkstream=True)
#             logger.info("CB: Successfully initialized Redis Stream Group %s on %s.", self.group_name, CANDLE_STREAM_KEY)
#         except redis.exceptions.ResponseError as e:
#             if 'BUSYGROUP' not in str(e):
#                 logger.error("CB: Error initializing Redis Stream Group: %s", e)
#         except Exception:
#             logger.exception("CB: General error during Redis Stream Group initialization.")

#         # Pre-load any existing DB trades into memory/redis state
#         self._load_trades_from_db()
#         logger.debug("CashBreakoutClient initialized for account %s", self.account)

#     # ------------------- Daily housekeeping -------------------
#     def _daily_reset_trades(self) -> None:
#         """Resets DB + Redis state once per day after DAILY_RESET_TIME. Idempotent by using a redis flag."""
#         now_ist = dt.now(IST)
#         reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME

#         target_reset_date = now_ist.date()
#         if now_ist.time() < dt_time(0, 30):
#             target_reset_date = now_ist.date() - timedelta(days=1)

#         reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

#         if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
#             logger.warning("CB(%s): Performing daily reset for date=%s", self.account.user.username, target_reset_date)
#             try:
#                 CashBreakoutTrade.objects.filter(account=self.account).delete()
#                 with redis_client.pipeline() as pipe:
#                     pipe.delete(self.trade_count_key)
#                     pipe.delete(self.limit_reached_key)
#                     pipe.delete(self.active_entries_set)
#                     pipe.delete(self.exiting_trades_set)
#                     pipe.delete(self.daily_pnl_key)
#                     for key in redis_client.keys(f"{self.entry_lock_key_prefix}:*"):
#                         pipe.delete(key)
#                     pipe.execute()

#                 self.open_trades.clear()
#                 self.pending_trades.clear()
#                 logger.info("CB(%s): Daily reset complete.", self.account.user.username)
#             except Exception as e:
#                 # If we fail, clear the flag so the system can attempt again
#                 logger.critical("CB(%s): Daily reset failed: %s", self.account.user.username, e, exc_info=True)
#                 redis_client.delete(reset_flag_key)

#     # ------------------- DB/Redis loading -------------------
#     def _load_trades_from_db(self) -> None:
#         """Load active trades from DB into local memory and set Redis membership accordingly."""
#         try:
#             active_db = CashBreakoutTrade.objects.filter(
#                 account=self.account,
#                 status__in=["OPEN", "PENDING_EXIT", "PENDING", "PENDING_ENTRY"],
#             )

#             self.open_trades.clear()
#             self.pending_trades.clear()
#             symbols_to_monitor = []
#             exiting_ids = []

#             for trade in active_db:
#                 symbols_to_monitor.append(trade.symbol)
#                 if trade.status in ("OPEN", "PENDING_EXIT"):
#                     self.open_trades[trade.symbol] = trade
#                 if trade.status in ("PENDING", "PENDING_ENTRY"):
#                     self.pending_trades[trade.symbol] = trade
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

#             logger.info("CB(%s): Loaded %d open trades and %d pending trades from DB.",
#                         self.account.user.username, len(self.open_trades), len(self.pending_trades))
#         except Exception as e:
#             logger.exception("CB(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

#     def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
#         """Return a mapping symbol -> closed trades count for today."""
#         today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
#         closed_qs = CashBreakoutTrade.objects.filter(
#             account=self.account, status="CLOSED", created_at__gte=today_start
#         ).values("symbol").annotate(count=models.Count("symbol"))
#         return {item["symbol"]: item["count"] for item in closed_qs}

#     def _get_live_ohlc(self) -> Dict[str, Any]:
#         """Fetch the cached live OHLC dictionary from Redis. Return empty dict on failure."""
#         try:
#             raw = redis_client.get(LIVE_OHLC_KEY)
#             # Defensive decoding
#             if isinstance(raw, bytes):
#                 raw = raw.decode('utf-8')
#             return json.loads(raw) if raw else {}
#         except Exception:
#             logger.exception("CB: Failed to get live OHLC from Redis")
#             return {}

#     # ------------------- Redis atomic trade count check -------------------
#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
#            retry=retry_if_not_exception_type(TokenException))
#     def _check_and_increment_trade_count(self, symbol: str) -> bool:
#         """Atomically ensure the global daily trade limit is not exceeded."""
#         max_trades_total = getattr(self.account, "breakout_max_total_trades", 9999)

#         lua_script = """
#         local total_key = KEYS[1]
#         local max_total = tonumber(ARGV[1])
#         local total_count = tonumber(redis.call('GET', total_key) or 0)
#         if total_count >= max_total then
#             return 0
#         end
#         redis.call('INCR', total_key)
#         redis.call('EXPIRE', total_key, 86400)
#         return 1
#         """
#         try:
#             allowed = bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))
#             logger.debug("CB: _check_and_increment_trade_count for %s -> %s", symbol, allowed)
#             return allowed
#         except redis.exceptions.ConnectionError as e:
#             logger.error("CB: Redis connection error when checking trade count: %s", e)
#             return False

#     # ------------------- Quantity calculation -------------------
#     def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
#         """Compute allowed quantity so that worst-case loss (entry->SL) <= breakout_per_trade_sl_amount."""
#         try:
#             max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
#         except Exception:
#             logger.exception("CB: Invalid breakout_per_trade_sl_amount configured for account %s", self.account)
#             return 0

#         risk_per_share = abs(entry_price - sl_price)
#         if risk_per_share <= 0.001:
#             logger.warning("CB: Risk per share too small (%.6f). Aborting qty calc.", risk_per_share)
#             return 0

#         qty = floor(max_loss_amount / risk_per_share)
#         qty = max(0, int(qty))
#         logger.debug("CB: Calculated qty=%d (risk_per_share=%.4f, max_loss=%.2f)", qty, risk_per_share, max_loss_amount)
#         return qty

#     # ------------------- Order placement helpers -------------------
#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
#            retry=retry_if_not_exception_type(TokenException))
#     def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
#         """Place an order via Kite (wrapped to allow retry on transient failures)."""
#         core_kwargs = {
#             "tradingsymbol": symbol,
#             "quantity": quantity,
#             "transaction_type": transaction_type,
#             "product": self.kite.PRODUCT_MIS,
#             "order_type": self.kite.ORDER_TYPE_MARKET,
#             "exchange": self.kite.EXCHANGE_NSE,
#             "variety": self.kite.VARIETY_REGULAR,
#         }
#         core_kwargs.update(kwargs)
#         logger.debug("CB: Placing %s order for %s qty=%s", transaction_type, symbol, quantity)
#         return self.kite.place_order(**core_kwargs)

#     def _place_exit_order(self, trade: CashBreakoutTrade) -> Any:
#         """Place a market SELL order to exit an open BUY position."""
#         return self._place_order_with_retry(trade.symbol, trade.quantity, "SELL")

#     # ------------------- Candle processing & entry creation -------------------
#     def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
#         """Triggered when a completed 1-minute candle is received."""
#         symbol = candle_payload.get("symbol")
#         if not symbol:
#             logger.debug("CB: Received candle without symbol, ignoring")
#             return

#         # Avoid concurrent duplicate registration for the same symbol
#         if redis_client.sismember(self.active_entries_set, symbol):
#             logger.debug("CB: %s is already actively monitored. Skipping candle.", symbol)
#             return

#         # Respect per-symbol daily max trades
#         closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
#         if closed_count >= self.MAX_TRADES_PER_STOCK:
#             logger.debug("CB: %s skipped - reached max closed trades for today (%d)", symbol, closed_count)
#             return

#         prev_high = _get_prev_day_high(redis_client, symbol)
#         if prev_high is None:
#             logger.debug("CB: prev day high missing for %s - skipping", symbol)
#             return

#         # Extract candle fields defensively
#         try:
#             low = float(candle_payload.get("low") or 0.0)
#             high = float(candle_payload.get("high") or 0.0)
#             vol = int(candle_payload.get("volume") or 0)
#             candle_open = float(candle_payload.get("open") or 0.0)
#             candle_close = float(candle_payload.get("close") or 0.0)
#             candle_ts = _parse_candle_ts(candle_payload.get("ts"))
#         except Exception:
#             logger.exception("CB: Invalid candle payload for %s: %s", symbol, candle_payload)
#             return

#         # Use current candle close as reference price for filters
#         ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
        
#         # --- Entry Filters (Validation) ---
#         if not (candle_close > candle_open): return
#         if not (low < prev_high < candle_close): return
#         if not (candle_open < prev_high): return

#         size_pct = (high - low) / ref_price if ref_price else 0.0
#         if size_pct > BREAKOUT_MAX_CANDLE_PCT: return

#         # --- Volume-price filter ---
#         effective_threshold = getattr(self.account, "breakout_volume_price_threshold", 0)
#         volume_price = vol * ref_price

#         if volume_price <= effective_threshold:
#             logger.debug("CB(%s): Volume-price below effective threshold (vp=%.2f, thresh=%.2f).", symbol, volume_price, effective_threshold)
#             return

#         # Compute PENDING entry / stop / tentative target
#         entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
#         stop_level = low - (low * STOP_OFFSET_PCT)
#         stop_distance_prelim = entry_level - stop_level
        
#         # Target calculated at hardcoded 2.5R
#         target_level_prelim = entry_level + (self.RISK_MULTIPLIER * stop_distance_prelim)

#         try:
#             with transaction.atomic():
#                 rec = CashBreakoutTrade.objects.create(
#                     user=self.account.user,
#                     account=self.account,
#                     symbol=symbol,
#                     candle_ts=candle_ts, # Crucial for 6-minute expiry check
#                     candle_open=candle_open,
#                     candle_high=high,
#                     candle_low=low,
#                     candle_close=candle_close,
#                     candle_volume=vol,
#                     prev_day_high=prev_high,
#                     entry_level=round(entry_level, 6),
#                     stop_level=round(stop_level, 6),
#                     target_level=round(target_level_prelim, 6),
#                     volume_price=volume_price,
#                     status="PENDING",
#                 )

#                 self.pending_trades[symbol] = rec
#                 redis_client.sadd(self.active_entries_set, symbol)
#                 logger.info("CB: Registered PENDING breakout %s (db_id=%s, entry=%.4f stop=%.4f)",
#                             symbol, rec.id, entry_level, stop_level)
#         except Exception as e:
#             logger.exception("CB: Failed to create PENDING trade for %s: %s", symbol, e)

#     # ------------------- Attempt entry when LTP crosses entry level -------------------
#     def _try_enter_pending(self) -> None:
#         """
#         Attempt to enter any PENDING trades if live LTP crosses the entry price.
#         Enforces the MAX_MONITORING_MINUTES limit per trade.
#         """
#         if not self.pending_trades:
#             return

#         live_ohlc = self._get_live_ohlc()
#         to_remove = []
#         now = dt.now(IST)

#         for symbol, trade in list(self.pending_trades.items()):
#             lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
#             if redis_client.exists(lock_key):
#                 logger.debug("CB: Entry lock exists for %s, skipping this loop.", symbol)
#                 continue

#             ltp_data = live_ohlc.get(symbol)
#             ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

#             # --- 6-minute expiry check ---
#             if trade.candle_ts:
#                 expiry_dt = trade.candle_ts + timedelta(minutes=self.MAX_MONITORING_MINUTES)
                
#                 if now > expiry_dt:
#                     if trade.status == "PENDING":
#                         trade.status = "EXPIRED"
#                         trade.save()
                    
#                     # CRITICAL: Remove from active_entries_set so a new candle can be registered
#                     redis_client.srem(self.active_entries_set, symbol)  
#                     logger.info("CB: Pending expired for %s (6-minute limit reached at %s).", symbol, expiry_dt)
#                     to_remove.append(symbol)
#                     continue

#             # If LTP below SL -> expire the pending trade
#             if ltp < trade.stop_level:
#                 if trade.status == "PENDING":
#                     trade.status = "EXPIRED"
#                     trade.save()
#                     redis_client.srem(self.active_entries_set, symbol)
#                     logger.info("CB: Pending expired for %s (ltp=%.3f fell below stop=%.3f)", symbol, ltp, trade.stop_level)
#                 to_remove.append(symbol)
#                 continue

#             # Entry trigger
#             if ltp > trade.entry_level:
#                 # Acquire short-lived lock to avoid duplicated entry attempts
#                 if not redis_client.set(lock_key, "locked", nx=True, ex=5):
#                     logger.debug("CB: Failed to acquire entry lock for %s", symbol)
#                     continue

#                 try:
#                     quantity = self._calculate_quantity(ltp, trade.stop_level)
#                     if quantity <= 0:
#                         raise ValueError("Calculated quantity <= 0")

#                     if not self._check_and_increment_trade_count(symbol):
#                         raise Exception("Global trade limit exceeded")

#                     order_id = self._place_order_with_retry(trade.symbol, quantity, "BUY")

#                     with transaction.atomic():
#                         trade.status = "PENDING_ENTRY"
#                         trade.quantity = quantity
#                         trade.entry_order_id = order_id
#                         trade.save()

#                     logger.info("CB: ENTRY ORDER PLACED for %s qty=%d order_id=%s ltp=%.4f",
#                                  symbol, quantity, order_id, ltp)

#                 except Exception as e:
#                     logger.exception("CB: Entry failed for %s: %s", symbol, e)
#                     # Roll back global trade counter on failure
#                     self._rollback_trade_count()
#                     try:
#                         trade.status = "FAILED_ENTRY"
#                         trade.save()
#                         redis_client.srem(self.active_entries_set, symbol)
#                     except Exception:
#                         logger.exception("CB: Could not mark trade failed or clean up for %s", symbol)

#                 finally:
#                     redis_client.delete(lock_key)
#                     to_remove.append(symbol)

#         for symbol in to_remove:
#             self.pending_trades.pop(symbol, None)

#     def _rollback_trade_count(self) -> None:
#         """Decrement the global daily trade count in Redis after an aborted entry attempt."""
#         try:
#             if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
#                 redis_client.decr(self.trade_count_key)
#                 logger.debug("CB: Rolled back trade count for account %s", self.account.id)
#         except Exception as e:
#             logger.warning("CB: Failed to rollback trade count: %s", e)

#     # ------------------- Reconciliation -------------------
#     @transaction.atomic
#     def reconcile_trades(self) -> None:
#         """Reconcile PENDING_ENTRY and PENDING_EXIT orders using Kite order history."""
#         pending_qs = CashBreakoutTrade.objects.select_for_update().filter(
#             account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
#         )
#         if not pending_qs.exists():
#             return

#         for trade in pending_qs:
#             order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
#             is_entry = trade.status == "PENDING_ENTRY"

#             if not order_id:
#                 trade.status = "FAILED_ENTRY" if is_entry else "FAILED_EXIT"
#                 trade.save()
#                 if is_entry:
#                     self._rollback_trade_count()
#                 redis_client.srem(self.active_entries_set, trade.symbol)
#                 if not is_entry:
#                     redis_client.srem(self.exiting_trades_set, trade.id)
#                 logger.warning("CB: Missing order_id for trade %s; marked failed", trade.id)
#                 continue

#             try:
#                 # Respect API rate limits between calls
#                 time.sleep(RECONCILE_SLEEP_PER_CALL)
#                 order_history = self.kite.order_history(order_id)
#                 last_order = order_history[-1] if order_history else {}

#                 if is_entry:
#                     if last_order.get('status') == "COMPLETE":
#                         filled_qty = int(last_order.get("filled_quantity", 0))
#                         if filled_qty > 0:
#                             executed_entry_price = float(last_order.get("average_price", 0.0))
#                             quantity = filled_qty
#                             risk_per_share = executed_entry_price - trade.stop_level
#                             dynamic_target_level = executed_entry_price + (self.RISK_MULTIPLIER * risk_per_share)

#                             trade.status = "OPEN"
#                             trade.entry_price = executed_entry_price
#                             trade.quantity = quantity
#                             trade.entry_time = timezone.now()
#                             trade.target_level = dynamic_target_level
#                             trade.save()

#                             self.open_trades[trade.symbol] = trade
#                             self.pending_trades.pop(trade.symbol, None)

#                             logger.info("CB: Entry reconciled for %s entry=%.4f qty=%d target=%.4f",
#                                          trade.symbol, executed_entry_price, quantity, dynamic_target_level)

#                     elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
#                         self._rollback_trade_count()
#                         trade.status = "FAILED_ENTRY"
#                         trade.save()
#                         self.pending_trades.pop(trade.symbol, None)
#                         redis_client.srem(self.active_entries_set, trade.symbol)
#                         logger.warning("CB: Entry order for %s failed with status %s", trade.symbol, last_order.get('status'))

#                 else:  # PENDING_EXIT
#                     if last_order.get('status') == "COMPLETE":
#                         filled_qty = int(last_order.get("filled_quantity", 0))
#                         if filled_qty > 0:
#                             trade.status = "CLOSED"
#                             trade.exit_price = float(last_order.get("average_price", 0.0))
#                             trade.exit_time = timezone.now()
#                             pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#                             trade.pnl = pnl
#                             trade.save()

#                             redis_client.incrbyfloat(self.daily_pnl_key, pnl)

#                             self.open_trades.pop(trade.symbol, None)
#                             redis_client.srem(self.exiting_trades_set, trade.id)
#                             redis_client.srem(self.active_entries_set, trade.symbol)

#                             logger.info("CB: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)
#                     elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
#                         trade.status = "OPEN"
#                         trade.exit_order_id = None
#                         trade.save()
#                         redis_client.srem(self.exiting_trades_set, trade.id)
#                         logger.warning("CB: Exit order for %s failed; reverting to OPEN", trade.symbol)

#             except TokenException as e:
#                 logger.critical("CB: TokenException while reconciling: %s", e)
#                 self.running = False
#                 break
#             except Exception as e:
#                 logger.exception("CB: Error reconciling trade %s: %s", trade.id, e)

#     # ------------------- Monitoring & Exits -------------------
#     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
#         """Check global daily P&L targets and enforce square-off if reached."""
#         if not getattr(self.account, "breakout_pnl_exit_enabled", False):
#             return

#         try:
#             # Defensive decoding for Redis bytes
#             raw_pnl = redis_client.get(self.daily_pnl_key)
#             if isinstance(raw_pnl, bytes):
#                 raw_pnl = raw_pnl.decode('utf-8')
#             realized_pnl = float(raw_pnl or 0.0)
#         except Exception:
#             realized_pnl = 0.0
#             logger.exception("CB: Could not read daily pnl key")

#         net_pnl = realized_pnl + unrealized_pnl
#         profit_target = getattr(self.account, "breakout_pnl_profit_target_amount", float("inf"))
#         stop_loss = -1 * getattr(self.account, "breakout_pnl_stop_loss_amount", float("inf"))

#         if net_pnl >= profit_target or net_pnl <= stop_loss:
#             reason = (f"Daily Profit Target Reached (\u20B9{profit_target:.2f})" if net_pnl >= profit_target
#                       else f"Daily Stop Loss Reached (\u20B9{-stop_loss:.2f})")
#             logger.warning("CB: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
#             redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
#             self.force_square_off(reason)

#     def monitor_trades(self) -> None:
#         """Monitor all OPEN trades and apply SL/Target/Breakeven TSL logic."""
#         if not self.open_trades:
#             return

#         live_ohlc = self._get_live_ohlc()
#         unrealized_pnl = 0.0

#         now_time = dt.now(IST).time()
#         square_off_time = self.account.breakout_end_time
#         if now_time >= square_off_time:
#             logger.info("CB: Square-off time reached (now=%s). Triggering force square-off.", now_time)
#             self.force_square_off("Breakout End Time Reached")
#             return

#         for symbol, trade in list(self.open_trades.items()):
#             if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
#                 continue

#             ltp_data = live_ohlc.get(symbol)
#             if not ltp_data:
#                 continue

#             # Refresh trade from DB to ensure stop_level is up-to-date (moved to breakeven or not)
#             try:
#                 trade_latest = CashBreakoutTrade.objects.get(id=trade.id)
#                 self.open_trades[symbol] = trade_latest # Update in-memory dict
#                 trade = trade_latest  # Use the fresh object
#             except CashBreakoutTrade.DoesNotExist:
#                 logger.warning("CB: Trade %s disappeared from DB during monitoring.", trade.id)
#                 self.open_trades.pop(symbol, None)
#                 continue

#             ltp = ltp_data.get("ltp", 0.0)
            
#             if trade.entry_price:
#                 unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
#                 risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0
#             else:
#                 risk_per_share = 0.0

#             # --- Breakeven TSL (1:1.25 R:R) Logic ---
#             if trade.entry_price and risk_per_share > 0:
#                 breakeven_trigger_price = trade.entry_price + (self.BREAKEVEN_TRIGGER_R * risk_per_share)
                
#                 # Check if TSL trigger has been hit AND SL is still at the initial (lower) level
#                 if ltp >= breakeven_trigger_price and trade.stop_level < trade.entry_price:
#                     new_stop_level = trade.entry_price # Move SL to breakeven
                    
#                     with transaction.atomic():
#                         trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
#                         if trade_to_update.stop_level < trade_to_update.entry_price:
#                             trade_to_update.stop_level = new_stop_level
#                             trade_to_update.save(update_fields=['stop_level', 'updated_at'])
                            
#                             trade.stop_level = new_stop_level # Update in-memory object
#                             logger.info("CB: Breakeven Trigger (%.2fR) Hit for %s. SL moved to Entry (%.4f).", 
#                                         self.BREAKEVEN_TRIGGER_R, symbol, new_stop_level)

#             # --- Exit Condition 1: Hard Stop Loss or Trailed SL Hit ---
#             if ltp <= trade.stop_level:
#                 reason = "Hard Stop Loss Hit" if trade.stop_level < trade.entry_price else "Breakeven SL Hit"
#                 logger.info("CB: %s for %s ltp=%.4f stop=%.4f", reason, symbol, ltp, trade.stop_level)
#                 self.exit_trade(trade, ltp, reason)
#                 continue

#             # --- Exit Condition 2: Target Hit (2.5R) ---
#             if ltp >= trade.target_level:
#                 logger.info("CB: Target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
#                 self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
#                 continue

#         # After scanning all open trades, check global P&L constraints
#         self._check_pnl_exit_conditions(unrealized_pnl)

#     def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
#         """Place an exit order for an OPEN trade."""
#         if trade.status != "OPEN":
#             logger.debug("CB: exit_trade called for non-OPEN trade %s (status=%s)", trade.id, trade.status)
#             return

#         if redis_client.sismember(self.exiting_trades_set, trade.id):
#             logger.debug("CB: exit already in progress for trade %s", trade.id)
#             return

#         try:
#             order_id = self._place_exit_order(trade)
#             with transaction.atomic():
#                 trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
#                 trade_to_update.status = "PENDING_EXIT"
#                 trade_to_update.exit_reason = reason
#                 trade_to_update.exit_order_id = order_id
#                 trade_to_update.save()
#                 redis_client.sadd(self.exiting_trades_set, trade_to_update.id)

#             logger.info("CB: EXIT PLACED for %s reason=%s order_id=%s", trade.symbol, reason, order_id)
#         except Exception as e:
#             logger.exception("CB: Failed to place exit for %s: %s", trade.symbol, e)

#     def force_square_off(self, reason: str) -> None:
#         """Attempt to close all OPEN trades by placing exit orders."""
#         logger.info("CB: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
#         for symbol, trade in list(self.open_trades.items()):
#             if trade.status == "OPEN":
#                 try:
#                     self.exit_trade(trade, None, reason)
#                     time.sleep(0.1)
#                 except Exception:
#                     logger.exception("CB: Failed to square off %s", symbol)

#     # ------------------- Redis Stream listener -------------------
#     # ------------------- Redis Stream listener -------------------
#     def _process_stream_messages(self, stream_data: List[tuple]) -> None:
#         """Process a batch of messages read from the Redis Stream, acknowledging them."""
#         ack_ids = []
        
#         # Structure: [(stream_key, [(message_id, {field: value}), ...]), ...]
#         for stream_key, messages in stream_data:
#             # FIX: Check type before decoding
#             key_str = stream_key.decode() if isinstance(stream_key, bytes) else stream_key
#             if key_str != CANDLE_STREAM_KEY:
#                 continue
                
#             for message_id, candle_fields in messages:
#                 try:
#                     # FIX: Handle message_id for logging/ack
#                     msg_id_str = message_id.decode() if isinstance(message_id, bytes) else message_id

#                     # The actual candle data is a JSON string under the 'data' field
#                     raw_data = candle_fields.get(b'data') or candle_fields.get('data') # Handle bytes or string keys
#                     if not raw_data:
#                         logger.warning("CB: Stream message %s missing 'data' field.", msg_id_str)
#                         continue
                    
#                     # Defensive decoding/parsing
#                     if isinstance(raw_data, bytes):
#                         raw_data = raw_data.decode("utf-8")
                    
#                     # The payload is the dictionary representing the 1m candle
#                     candle_payload = json.loads(raw_data)
                    
#                     now_time = dt.now(IST).time()
#                     # Check trading hours before processing the candle
#                     if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
#                         self._process_candle(candle_payload)

#                     ack_ids.append(message_id)
#                 except Exception:
#                     logger.exception("CB: Error processing candle stream message %s", message_id)
        
#         # Acknowledge messages
#         if ack_ids:
#             try:
#                 # 
#                 redis_client.xack(CANDLE_STREAM_KEY, self.group_name, *ack_ids)
#                 logger.debug("CB: Acknowledged %d stream messages.", len(ack_ids))
#             except Exception:
#                 logger.exception("CB: Error acknowledging stream messages.")

#     def _process_pending_stream_messages(self, count: int = 50) -> None:
#         """Read and process messages previously delivered but not ACKed (pending)."""
#         try:
#             # Read pending messages using '0' as the start ID, for the consumer itself
#             # We don't block here, just check if anything is pending from previous failures
#             pending_messages = redis_client.xreadgroup(
#                 groupname=self.group_name,
#                 consumername=self.consumer_name,
#                 streams={CANDLE_STREAM_KEY: '0'}, # Read pending entries starting from the oldest
#                 count=count,
#                 block=None 
#             )
            
#             if pending_messages and pending_messages[0][1]:
#                 logger.info("CB: Processing %d pending stream messages.", len(pending_messages[0][1]))
#                 self._process_stream_messages(pending_messages)
#         except Exception as e:
#             # Ignore common errors during initial setup or if the stream is truly empty
#             logger.debug("CB: Failed to process pending stream messages: %s", e)

#     def _listen_to_stream_thread(self) -> None:
#         """Thread target that consumes completed 1-minute candles from the Redis Stream."""
#         if not self.running:
#             return

#         logger.info("CB: Starting Redis Stream listener on %s (Group: %s, Consumer: %s)", 
#                     CANDLE_STREAM_KEY, self.group_name, self.consumer_name)

#         # 1. Attempt to read and process any pending messages from a previous session first.
#         self._process_pending_stream_messages()

#         while self.running:
#             try:
#                 # 2. Read new messages, blocking for 1 second (1000ms) if none are available.
#                 # Use '>' to read only messages never delivered to this consumer group
#                 messages = redis_client.xreadgroup(
#                     groupname=self.group_name,
#                     consumername=self.consumer_name,
#                     streams={CANDLE_STREAM_KEY: '>'},
#                     count=50,
#                     block=1000
#                 )

#                 if messages and messages[0][1]:
#                     self._process_stream_messages(messages)
                
#                 # Check for pending messages periodically (non-blocking) in case processing failed previously.
#                 if self.running and not messages:
#                     self._process_pending_stream_messages(count=25)

#             except redis.exceptions.ConnectionError:
#                 logger.warning("CB: Redis ConnectionError in stream listener. Retrying in 5s...")
#                 time.sleep(5)
#             except Exception:
#                 logger.exception("CB: Unhandled error in stream listener thread")
#                 time.sleep(1)

#         logger.info("CB: Redis Stream listener stopped.")

#     # ------------------- Main run loop -------------------
#     def run(self) -> None:
#         """Start the client loop: daily reset, spawn stream thread, and run monitoring + reconciliation."""
#         if not self.running:
#             return

#         logger.info("CashBreakoutClient: starting for user=%s", self.account.user.username)
#         self._daily_reset_trades()
#         # Changed to the stream listener thread
#         threading.Thread(target=self._listen_to_stream_thread, daemon=True, name="cb_candle_stream_sub").start()

#         while self.running:
#             try:
#                 now_ts = time.time()
#                 self.account.refresh_from_db()

#                 self._try_enter_pending()
#                 self.monitor_trades()

#                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
#                     self.reconcile_trades()
#                     self.last_reconcile_time = now_ts

#                 if not getattr(self.account, "is_breakout_cash_active", True):
#                     logger.warning("CB: Strategy disabled in dashboard for %s - stopping", self.account.user.username)
#                     self.running = False

#                 time.sleep(0.1)

#             except Account.DoesNotExist:
#                 logger.error("CB: Account no longer exists - stopping thread")
#                 self.running = False
#             except Exception as e:
#                 logger.critical("CB: Unhandled error in main loop: %s", e, exc_info=True)
#                 self.running = False

#         logger.info("CashBreakoutClient: stopped for user=%s", self.account.user.username)

#     def stop(self) -> None:
#         """Externally stop the client thread safely."""
#         self.running = False


"""
CashBreakout Client (Long Buy Engine)
- Core long breakout logic utilizing previous day high (PDH) as a key reference.
- Implements hardcoded 1:2.5 Risk:Reward Target.
- Implements hardcoded 1:1.25 R:R Breakeven Trailing Stop Loss (TSL) logic.
- Enforces an individual 6-minute expiry window for entry monitoring per trade.
- NOW USES REDIS STREAMS FOR RELIABLE CANDLE CONSUMPTION.
"""

import json
import time
import logging
import threading
from math import floor
from datetime import datetime as dt, timedelta, date, time as dt_time
from typing import Dict, Optional, Any, List

import pytz
import redis
from django.db import transaction, models
from django.utils import timezone
from django.conf import settings
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException

from trading.models import Account, CashBreakoutTrade
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# ---------------------------------------------------------------------------
# Configuration constants
# ---------------------------------------------------------------------------
CANDLE_STREAM_KEY = getattr(settings, "BREAKOUT_CANDLE_STREAM", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)  # Buffer above high for entry trigger
STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)    # Buffer below low for initial stop loss
BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007) # 0.7% max candle size

# --- HARDCODED RISK MANAGEMENT PARAMETERS ---
RISK_MULTIPLIER = 2.5                                      # Target R:R is 1:2.5
BREAKEVEN_TRIGGER_R = 1.25                                 # TSL moves to entry at 1.25R
MAX_MONITORING_MINUTES = 6                                 # Max time to wait for entry
# --------------------------------------------

RECONCILIATION_INTERVAL_SECONDS = 3
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def _get_prev_day_high(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
    """Return the previous day high for `symbol` from Redis (or None)."""
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            return None
        # Defensive decoding for Redis bytes
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8')

        parsed = json.loads(raw)
        return float(parsed.get("high")) if parsed.get("high") is not None else None
    except Exception as e:
        logger.exception("_get_prev_day_high: failed to read prev day high for %s: %s", symbol, e)
        return None


def _parse_candle_ts(ts_str: Optional[str]) -> dt:
    """Parse ISO timestamp to timezone-aware IST datetime. If parsing fails, return now()."""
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
# Main Client Class
# ---------------------------------------------------------------------------

class CashBreakoutClient:
    """Client that monitors 1-minute candles and executes breakout entries/exits."""

    MAX_TRADES_PER_STOCK = 2
    DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST daily reset
    RISK_MULTIPLIER = 2.5
    BREAKEVEN_TRIGGER_R = 1.25
    MAX_MONITORING_MINUTES = 6

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()
        self.open_trades: Dict[str, CashBreakoutTrade] = {}
        self.pending_trades: Dict[str, CashBreakoutTrade] = {}
        self.today_str = dt.now(IST).date().isoformat()
        
        # Redis Stream Configuration
        self.group_name = f"CB_GROUP:{self.account.id}"
        self.consumer_name = f"CB_CONSUMER:{threading.get_ident()}" # Unique per running thread

        # Redis keys
        self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
        self.active_entries_set = f"breakout_active_entries:{self.account.id}"
        self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}"
        self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"
        self.daily_pnl_key = f"cb_daily_realized_pnl:{self.account.id}:{self.today_str}"

        if not redis_client:
            logger.error("CashBreakoutClient: Redis is unavailable; disabling client for account=%s", self.account)
            self.running = False
            return

        # Initialize Redis Stream Consumer Group (idempotent operation)
        try:
            # MKSTREAM=True creates the stream if it doesn't exist. '0' reads historical/pending messages.
            # Using $ as ID would be more common for only new messages, but '0' is safer for initial setup
            # We will use '0' and handle pending separately
            redis_client.xgroup_create(CANDLE_STREAM_KEY, self.group_name, id='0', mkstream=True)
            logger.info("CB: Successfully initialized Redis Stream Group %s on %s.", self.group_name, CANDLE_STREAM_KEY)
        except redis.exceptions.ResponseError as e:
            if 'BUSYGROUP' not in str(e):
                logger.error("CB: Error initializing Redis Stream Group: %s", e)
        except Exception:
            logger.exception("CB: General error during Redis Stream Group initialization.")

        # Pre-load any existing DB trades into memory/redis state
        self._load_trades_from_db()
        logger.debug("CashBreakoutClient initialized for account %s", self.account)

    # ------------------- Daily housekeeping -------------------
    def _daily_reset_trades(self) -> None:
        """Resets DB + Redis state once per day after DAILY_RESET_TIME. Idempotent by using a redis flag."""
        now_ist = dt.now(IST)
        reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME

        target_reset_date = now_ist.date()
        if now_ist.time() < dt_time(0, 30):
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
            except Exception as e:
                # If we fail, clear the flag so the system can attempt again
                logger.critical("CB(%s): Daily reset failed: %s", self.account.user.username, e, exc_info=True)
                redis_client.delete(reset_flag_key)

    # ------------------- DB/Redis loading & Synchronization -------------------
    def _sync_state_from_db(self) -> None:
        """
        CRITICAL FIX: Synchronize the Redis global trade counter with the Database.
        Counts only Active/Committed trades (NOT 'PENDING' monitoring trades).
        """
        try:
            today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
            
            # Count ONLY trades that have proceeded past monitoring.
            daily_count = CashBreakoutTrade.objects.filter(
                account=self.account,
                created_at__gte=today_start,
                status__in=['PENDING_ENTRY', 'OPEN', 'PENDING_EXIT', 'CLOSED']
            ).count()

            # Force set the Redis key to the DB count
            redis_client.set(self.trade_count_key, daily_count)
            redis_client.expire(self.trade_count_key, 86400)
            
            logger.info("CB(%s): SYNCED Trade Count from DB. Committed Trades Today: %d", self.account.user.username, daily_count)
            
        except Exception as e:
            logger.exception("CB: Failed to sync trade count from DB: %s", e)

    def _load_trades_from_db(self) -> None:
        """Load active trades from DB into local memory and set Redis membership accordingly."""
        try:
            # 1. Load active objects into memory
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
                
                # Only load PENDING triggers into memory for entry logic
                if trade.status == "PENDING":
                    self.pending_trades[trade.symbol] = trade
                
                if trade.status == "PENDING_EXIT":
                    exiting_ids.append(trade.id)

            # 2. Update Redis sets
            with redis_client.pipeline() as pipe:
                pipe.delete(self.active_entries_set)
                pipe.delete(self.exiting_trades_set)
                if symbols_to_monitor:
                    pipe.sadd(self.active_entries_set, *symbols_to_monitor)
                if exiting_ids:
                    pipe.sadd(self.exiting_trades_set, *exiting_ids)
                pipe.execute()

            # 3. CRITICAL: Sync the global counter from DB to ensure limits persist across restarts
            self._sync_state_from_db()

            logger.info("CB(%s): Loaded %d open trades and %d pending trades from DB.",
                        self.account.user.username, len(self.open_trades), len(self.pending_trades))
        except Exception as e:
            logger.exception("CB(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

    def _get_todays_symbol_counts(self) -> Dict[str, int]:
        """
        Return a mapping symbol -> TOTAL Active/Committed trades for today.
        Counts: OPEN, CLOSED, PENDING_ENTRY, PENDING_EXIT.
        Does NOT count: PENDING (monitoring).
        """
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        
        # We want to count how many times we have committed to this symbol today.
        qs = CashBreakoutTrade.objects.filter(
            account=self.account, 
            created_at__gte=today_start,
            status__in=['PENDING_ENTRY', 'OPEN', 'PENDING_EXIT', 'CLOSED']
        )
        
        counts = qs.values("symbol").annotate(count=models.Count("symbol"))
        return {item["symbol"]: item["count"] for item in counts}

    def _get_live_ohlc(self) -> Dict[str, Any]:
        """Fetch the cached live OHLC dictionary from Redis. Return empty dict on failure."""
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            # Defensive decoding
            if isinstance(raw, bytes):
                raw = raw.decode('utf-8')
            return json.loads(raw) if raw else {}
        except Exception:
            logger.exception("CB: Failed to get live OHLC from Redis")
            return {}

    # ------------------- Redis atomic trade count check -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
           retry=retry_if_not_exception_type(TokenException))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        """Atomically ensure the global daily trade limit is not exceeded."""
        max_trades_total = getattr(self.account, "breakout_max_total_trades", 9999)

        # Lua script ensures atomicity. 
        # Since we synced the key on startup, 'GET' will return the correct DB count.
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
            logger.debug("CB: _check_and_increment_trade_count for %s -> %s (Limit: %s)", symbol, allowed, max_trades_total)
            return allowed
        except redis.exceptions.ConnectionError as e:
            logger.error("CB: Redis connection error when checking trade count: %s", e)
            return False

    # ------------------- Quantity calculation -------------------
    def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
        """Compute allowed quantity so that worst-case loss (entry->SL) <= breakout_per_trade_sl_amount."""
        try:
            max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
        except Exception:
            logger.exception("CB: Invalid breakout_per_trade_sl_amount configured for account %s", self.account)
            return 0

        risk_per_share = abs(entry_price - sl_price)
        if risk_per_share <= 0.001:
            logger.warning("CB: Risk per share too small (%.6f). Aborting qty calc.", risk_per_share)
            return 0

        qty = floor(max_loss_amount / risk_per_share)
        qty = max(0, int(qty))
        logger.debug("CB: Calculated qty=%d (risk_per_share=%.4f, max_loss=%.2f)", qty, risk_per_share, max_loss_amount)
        return qty

    # ------------------- Order placement helpers -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
           retry=retry_if_not_exception_type(TokenException))
    def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
        """Place an order via Kite (wrapped to allow retry on transient failures)."""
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
        """Place a market SELL order to exit an open BUY position."""
        return self._place_order_with_retry(trade.symbol, trade.quantity, "SELL")

    # ------------------- Candle processing & entry creation -------------------
    def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
        """Triggered when a completed 1-minute candle is received."""
        symbol = candle_payload.get("symbol")
        if not symbol:
            logger.debug("CB: Received candle without symbol, ignoring")
            return

        # Avoid concurrent duplicate registration for the same symbol
        if redis_client.sismember(self.active_entries_set, symbol):
            logger.debug("CB: %s is already actively monitored. Skipping candle.", symbol)
            return

        # FIX: Check TOTAL COMMITTED trades for this symbol today
        symbol_counts = self._get_todays_symbol_counts()
        current_symbol_count = symbol_counts.get(symbol, 0)
        
        if current_symbol_count >= self.MAX_TRADES_PER_STOCK:
            logger.debug("CB: %s skipped - reached max trades per stock limit (%d/%d)", 
                         symbol, current_symbol_count, self.MAX_TRADES_PER_STOCK)
            return

        prev_high = _get_prev_day_high(redis_client, symbol)
        if prev_high is None:
            logger.debug("CB: prev day high missing for %s - skipping", symbol)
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
            logger.exception("CB: Invalid candle payload for %s: %s", symbol, candle_payload)
            return

        # Use current candle close as reference price for filters
        ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
        
        # --- Entry Filters (Validation) ---
        if not (candle_close > candle_open): return
        if not (low < prev_high < candle_close): return
        if not (candle_open < prev_high): return

        size_pct = (high - low) / ref_price if ref_price else 0.0
        if size_pct > BREAKOUT_MAX_CANDLE_PCT: return

        # --- Volume-price filter ---
        effective_threshold = getattr(self.account, "breakout_volume_price_threshold", 0)
        volume_price = vol * ref_price

        if volume_price <= effective_threshold:
            logger.debug("CB(%s): Volume-price below effective threshold (vp=%.2f, thresh=%.2f).", symbol, volume_price, effective_threshold)
            return

        # Compute PENDING entry / stop / tentative target
        entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
        stop_level = low - (low * STOP_OFFSET_PCT)
        stop_distance_prelim = entry_level - stop_level
        
        # Target calculated at hardcoded 2.5R
        target_level_prelim = entry_level + (self.RISK_MULTIPLIER * stop_distance_prelim)

        try:
            with transaction.atomic():
                rec = CashBreakoutTrade.objects.create(
                    user=self.account.user,
                    account=self.account,
                    symbol=symbol,
                    candle_ts=candle_ts, # Crucial for 6-minute expiry check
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
                logger.info("CB: Registered PENDING breakout %s (db_id=%s, entry=%.4f stop=%.4f)",
                            symbol, rec.id, entry_level, stop_level)
        except Exception as e:
            logger.exception("CB: Failed to create PENDING trade for %s: %s", symbol, e)

    # ------------------- Attempt entry when LTP crosses entry level -------------------
    def _try_enter_pending(self) -> None:
        """
        Attempt to enter any PENDING trades if live LTP crosses the entry price.
        Enforces Global Trade Limit: Stops monitoring if limit is reached.
        """
        if not self.pending_trades:
            return

        # CRITICAL FIX: Check Global Trade Limit proactively
        # If the limit (Open+Closed) is reached, we must expire all monitoring trades immediately.
        try:
            current_total_trades = int(redis_client.get(self.trade_count_key) or 0)
            max_trades = getattr(self.account, "breakout_max_total_trades", 9999)
            
            if current_total_trades >= max_trades:
                logger.warning("CB: Global trade limit reached (%d/%d). Stopping monitoring for %d stocks.", 
                               current_total_trades, max_trades, len(self.pending_trades))
                
                to_expire = list(self.pending_trades.keys())
                for symbol in to_expire:
                    trade = self.pending_trades.pop(symbol, None)
                    if trade:
                        trade.status = "EXPIRED"
                        trade.exit_reason = "Global Trade Limit Reached"
                        trade.save()
                        redis_client.srem(self.active_entries_set, symbol)
                return  # Exit function, no entries allowed
        except Exception as e:
            logger.error("CB: Error checking global limits in _try_enter_pending: %s", e)

        live_ohlc = self._get_live_ohlc()
        to_remove = []
        now = dt.now(IST)

        for symbol, trade in list(self.pending_trades.items()):
            lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
            if redis_client.exists(lock_key):
                logger.debug("CB: Entry lock exists for %s, skipping this loop.", symbol)
                continue

            ltp_data = live_ohlc.get(symbol)
            ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

            # --- 6-minute expiry check ---
            if trade.candle_ts:
                expiry_dt = trade.candle_ts + timedelta(minutes=self.MAX_MONITORING_MINUTES)
                
                if now > expiry_dt:
                    if trade.status == "PENDING":
                        trade.status = "EXPIRED"
                        trade.save()
                    
                    # CRITICAL: Remove from active_entries_set so a new candle can be registered
                    redis_client.srem(self.active_entries_set, symbol)  
                    logger.info("CB: Pending expired for %s (6-minute limit reached at %s).", symbol, expiry_dt)
                    to_remove.append(symbol)
                    continue

            # If LTP below SL -> expire the pending trade
            if ltp < trade.stop_level:
                if trade.status == "PENDING":
                    trade.status = "EXPIRED"
                    trade.save()
                    redis_client.srem(self.active_entries_set, symbol)
                    logger.info("CB: Pending expired for %s (ltp=%.3f fell below stop=%.3f)", symbol, ltp, trade.stop_level)
                to_remove.append(symbol)
                continue

            # Entry trigger
            if ltp > trade.entry_level:
                # Acquire short-lived lock to avoid duplicated entry attempts
                if not redis_client.set(lock_key, "locked", nx=True, ex=5):
                    logger.debug("CB: Failed to acquire entry lock for %s", symbol)
                    continue

                try:
                    quantity = self._calculate_quantity(ltp, trade.stop_level)
                    if quantity <= 0:
                        raise ValueError("Calculated quantity <= 0")

                    # Check global trade limit again (Atomically) just to be safe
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

                except Exception as e:
                    logger.exception("CB: Entry failed for %s: %s", symbol, e)
                    # Roll back global trade counter on failure
                    self._rollback_trade_count()
                    try:
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        redis_client.srem(self.active_entries_set, symbol)
                    except Exception:
                        logger.exception("CB: Could not mark trade failed or clean up for %s", symbol)

                finally:
                    redis_client.delete(lock_key)
                    to_remove.append(symbol)

        for symbol in to_remove:
            self.pending_trades.pop(symbol, None)

    def _rollback_trade_count(self) -> None:
        """Decrement the global daily trade count in Redis after an aborted entry attempt."""
        try:
            if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
                redis_client.decr(self.trade_count_key)
                logger.debug("CB: Rolled back trade count for account %s", self.account.id)
        except Exception as e:
            logger.warning("CB: Failed to rollback trade count: %s", e)

    # ------------------- Reconciliation -------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        """Reconcile PENDING_ENTRY and PENDING_EXIT orders using Kite order history."""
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
                # Respect API rate limits between calls
                time.sleep(RECONCILE_SLEEP_PER_CALL)
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}

                if is_entry:
                    if last_order.get('status') == "COMPLETE":
                        filled_qty = int(last_order.get("filled_quantity", 0))
                        if filled_qty > 0:
                            executed_entry_price = float(last_order.get("average_price", 0.0))
                            quantity = filled_qty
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

                    elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
                        self._rollback_trade_count()
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        self.pending_trades.pop(trade.symbol, None)
                        redis_client.srem(self.active_entries_set, trade.symbol)
                        logger.warning("CB: Entry order for %s failed with status %s", trade.symbol, last_order.get('status'))

                else:  # PENDING_EXIT
                    if last_order.get('status') == "COMPLETE":
                        filled_qty = int(last_order.get("filled_quantity", 0))
                        if filled_qty > 0:
                            trade.status = "CLOSED"
                            trade.exit_price = float(last_order.get("average_price", 0.0))
                            trade.exit_time = timezone.now()
                            pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                            trade.pnl = pnl
                            trade.save()

                            redis_client.incrbyfloat(self.daily_pnl_key, pnl)

                            self.open_trades.pop(trade.symbol, None)
                            redis_client.srem(self.exiting_trades_set, trade.id)
                            redis_client.srem(self.active_entries_set, trade.symbol)

                            logger.info("CB: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)
                    elif last_order.get('status') in ("REJECTED", "CANCELLED", "FAILED"):
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        logger.warning("CB: Exit order for %s failed; reverting to OPEN", trade.symbol)

            except TokenException as e:
                logger.critical("CB: TokenException while reconciling: %s", e)
                self.running = False
                break
            except Exception as e:
                logger.exception("CB: Error reconciling trade %s: %s", trade.id, e)

    # ------------------- Monitoring & Exits -------------------
    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        """Check global daily P&L targets and enforce square-off if reached."""
        if not getattr(self.account, "breakout_pnl_exit_enabled", False):
            return

        try:
            # Defensive decoding for Redis bytes
            raw_pnl = redis_client.get(self.daily_pnl_key)
            if isinstance(raw_pnl, bytes):
                raw_pnl = raw_pnl.decode('utf-8')
            realized_pnl = float(raw_pnl or 0.0)
        except Exception:
            realized_pnl = 0.0
            logger.exception("CB: Could not read daily pnl key")

        net_pnl = realized_pnl + unrealized_pnl
        profit_target = getattr(self.account, "breakout_pnl_profit_target_amount", float("inf"))
        stop_loss = -1 * getattr(self.account, "breakout_pnl_stop_loss_amount", float("inf"))

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = (f"Daily Profit Target Reached (\u20B9{profit_target:.2f})" if net_pnl >= profit_target
                      else f"Daily Stop Loss Reached (\u20B9{-stop_loss:.2f})")
            logger.warning("CB: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
            redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
            self.force_square_off(reason)

    def monitor_trades(self) -> None:
        """Monitor all OPEN trades and apply SL/Target/Breakeven TSL logic."""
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
            if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
                continue

            ltp_data = live_ohlc.get(symbol)
            if not ltp_data:
                continue

            # Refresh trade from DB to ensure stop_level is up-to-date (moved to breakeven or not)
            try:
                trade_latest = CashBreakoutTrade.objects.get(id=trade.id)
                self.open_trades[symbol] = trade_latest # Update in-memory dict
                trade = trade_latest  # Use the fresh object
            except CashBreakoutTrade.DoesNotExist:
                logger.warning("CB: Trade %s disappeared from DB during monitoring.", trade.id)
                self.open_trades.pop(symbol, None)
                continue

            ltp = ltp_data.get("ltp", 0.0)
            
            if trade.entry_price:
                unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
                risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0
            else:
                risk_per_share = 0.0

            # --- Breakeven TSL (1:1.25 R:R) Logic ---
            if trade.entry_price and risk_per_share > 0:
                breakeven_trigger_price = trade.entry_price + (self.BREAKEVEN_TRIGGER_R * risk_per_share)
                
                # Check if TSL trigger has been hit AND SL is still at the initial (lower) level
                if ltp >= breakeven_trigger_price and trade.stop_level < trade.entry_price:
                    new_stop_level = trade.entry_price # Move SL to breakeven
                    
                    with transaction.atomic():
                        trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
                        if trade_to_update.stop_level < trade_to_update.entry_price:
                            trade_to_update.stop_level = new_stop_level
                            trade_to_update.save(update_fields=['stop_level', 'updated_at'])
                            
                            trade.stop_level = new_stop_level # Update in-memory object
                            logger.info("CB: Breakeven Trigger (%.2fR) Hit for %s. SL moved to Entry (%.4f).", 
                                        self.BREAKEVEN_TRIGGER_R, symbol, new_stop_level)

            # --- Exit Condition 1: Hard Stop Loss or Trailed SL Hit ---
            if ltp <= trade.stop_level:
                reason = "Hard Stop Loss Hit" if trade.stop_level < trade.entry_price else "Breakeven SL Hit"
                logger.info("CB: %s for %s ltp=%.4f stop=%.4f", reason, symbol, ltp, trade.stop_level)
                self.exit_trade(trade, ltp, reason)
                continue

            # --- Exit Condition 2: Target Hit (2.5R) ---
            if ltp >= trade.target_level:
                logger.info("CB: Target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
                self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
                continue

        # After scanning all open trades, check global P&L constraints
        self._check_pnl_exit_conditions(unrealized_pnl)

    def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
        """Place an exit order for an OPEN trade."""
        if trade.status != "OPEN":
            logger.debug("CB: exit_trade called for non-OPEN trade %s (status=%s)", trade.id, trade.status)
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
        except Exception as e:
            logger.exception("CB: Failed to place exit for %s: %s", trade.symbol, e)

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

    # ------------------- Redis Stream listener -------------------
    def _process_stream_messages(self, stream_data: List[tuple]) -> None:
        """Process a batch of messages read from the Redis Stream, acknowledging them."""
        ack_ids = []
        
        # Structure: [(stream_key, [(message_id, {field: value}), ...]), ...]
        for stream_key, messages in stream_data:
            # FIX: Check type before decoding
            key_str = stream_key.decode() if isinstance(stream_key, bytes) else stream_key
            if key_str != CANDLE_STREAM_KEY:
                continue
                
            for message_id, candle_fields in messages:
                try:
                    # FIX: Handle message_id for logging/ack
                    msg_id_str = message_id.decode() if isinstance(message_id, bytes) else message_id

                    # The actual candle data is a JSON string under the 'data' field
                    raw_data = candle_fields.get(b'data') or candle_fields.get('data') # Handle bytes or string keys
                    if not raw_data:
                        logger.warning("CB: Stream message %s missing 'data' field.", msg_id_str)
                        continue
                    
                    # Defensive decoding/parsing
                    if isinstance(raw_data, bytes):
                        raw_data = raw_data.decode("utf-8")
                    
                    # The payload is the dictionary representing the 1m candle
                    candle_payload = json.loads(raw_data)
                    
                    now_time = dt.now(IST).time()
                    # Check trading hours before processing the candle
                    if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
                        self._process_candle(candle_payload)

                    ack_ids.append(message_id)
                except Exception:
                    logger.exception("CB: Error processing candle stream message %s", message_id)
        
        # Acknowledge messages
        if ack_ids:
            try:
                # 
                redis_client.xack(CANDLE_STREAM_KEY, self.group_name, *ack_ids)
                logger.debug("CB: Acknowledged %d stream messages.", len(ack_ids))
            except Exception:
                logger.exception("CB: Error acknowledging stream messages.")

    def _process_pending_stream_messages(self, count: int = 50) -> None:
        """Read and process messages previously delivered but not ACKed (pending)."""
        try:
            # Read pending messages using '0' as the start ID, for the consumer itself
            # We don't block here, just check if anything is pending from previous failures
            pending_messages = redis_client.xreadgroup(
                groupname=self.group_name,
                consumername=self.consumer_name,
                streams={CANDLE_STREAM_KEY: '0'}, # Read pending entries starting from the oldest
                count=count,
                block=None 
            )
            
            if pending_messages and pending_messages[0][1]:
                logger.info("CB: Processing %d pending stream messages.", len(pending_messages[0][1]))
                self._process_stream_messages(pending_messages)
        except Exception as e:
            # Ignore common errors during initial setup or if the stream is truly empty
            logger.debug("CB: Failed to process pending stream messages: %s", e)

    def _listen_to_stream_thread(self) -> None:
        """Thread target that consumes completed 1-minute candles from the Redis Stream."""
        if not self.running:
            return

        logger.info("CB: Starting Redis Stream listener on %s (Group: %s, Consumer: %s)", 
                    CANDLE_STREAM_KEY, self.group_name, self.consumer_name)

        # 1. Attempt to read and process any pending messages from a previous session first.
        self._process_pending_stream_messages()

        while self.running:
            try:
                # 2. Read new messages, blocking for 1 second (1000ms) if none are available.
                # Use '>' to read only messages never delivered to this consumer group
                messages = redis_client.xreadgroup(
                    groupname=self.group_name,
                    consumername=self.consumer_name,
                    streams={CANDLE_STREAM_KEY: '>'},
                    count=50,
                    block=1000
                )

                if messages and messages[0][1]:
                    self._process_stream_messages(messages)
                
                # Check for pending messages periodically (non-blocking) in case processing failed previously.
                if self.running and not messages:
                    self._process_pending_stream_messages(count=25)

            except redis.exceptions.ConnectionError:
                logger.warning("CB: Redis ConnectionError in stream listener. Retrying in 5s...")
                time.sleep(5)
            except Exception:
                logger.exception("CB: Unhandled error in stream listener thread")
                time.sleep(1)

        logger.info("CB: Redis Stream listener stopped.")

    # ------------------- Main run loop -------------------
    def run(self) -> None:
        """Start the client loop: daily reset, spawn stream thread, and run monitoring + reconciliation."""
        if not self.running:
            return

        logger.info("CashBreakoutClient: starting for user=%s", self.account.user.username)
        self._daily_reset_trades()
        # Changed to the stream listener thread
        threading.Thread(target=self._listen_to_stream_thread, daemon=True, name="cb_candle_stream_sub").start()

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
                    logger.warning("CB: Strategy disabled in dashboard for %s - stopping", self.account.user.username)
                    self.running = False

                time.sleep(0.1)

            except Account.DoesNotExist:
                logger.error("CB: Account no longer exists - stopping thread")
                self.running = False
            except Exception as e:
                logger.critical("CB: Unhandled error in main loop: %s", e, exc_info=True)
                self.running = False

        logger.info("CashBreakoutClient: stopped for user=%s", self.account.user.username)

    def stop(self) -> None:
        """Externally stop the client thread safely."""
        self.running = False