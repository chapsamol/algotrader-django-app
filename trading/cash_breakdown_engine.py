# """
# CashBreakdownClient (Short Selling Engine) - FINAL ROBUST VERSION (V8)
# (Includes FIX: Order ID retrieval fallback to prevent GeneralException and 
# ensures database save occurs after successful broker placement.)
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

# def round_price_to_tick(price: float, tick_size: float = 0.05) -> float:
#     """Rounds a floating point price to the nearest multiple of the tick size."""
#     if tick_size <= 0:
#         return price
#     ticks = round(price / tick_size)
#     return round(ticks * tick_size, 2)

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

#     # FIX: Added required quantity calculation
#     def _calculate_quantity(self, entry_price: float, stop_level: float) -> int:
#         """
#         Calculates the maximum quantity for SHORT SELL based on Max SL Amount and risk per share.
#         Risk Per Share = Stop Level - Entry Price.
#         """
#         max_sl_amount = getattr(self.account, "breakdown_per_trade_sl_amount", 1000)
#         risk_per_share = stop_level - entry_price
        
#         if risk_per_share <= 0:
#             logger.warning("CBD: Risk per share is zero or negative (entry=%.4f, stop=%.4f). Quantity set to 0.", entry_price, stop_level)
#             return 0

#         try:
#             calculated_qty = floor(max_sl_amount / risk_per_share)
#             return max(1, calculated_qty)
#         except Exception as e:
#             logger.error("CBD: Error calculating quantity: %s", e)
#             return 0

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
#             'candle_ts': trade.candle_ts.isoformat(),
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
    
#     # FIX: Reroute GeneralException to check broker status and locate order_id
#     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
#     def _kite_place_order(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
#         core_kwargs = {
#             "tradingsymbol": symbol, "quantity": quantity, "transaction_type": transaction_type,
#             "product": self.kite.PRODUCT_MIS, "order_type": self.kite.ORDER_TYPE_MARKET,
#             "exchange": self.kite.EXCHANGE_NSE, "variety": self.kite.VARIETY_REGULAR,
#         }
#         core_kwargs.update(kwargs)

#         logger.info("CBD: Placing %s order for %s, qty=%d, type=%s, product=%s", 
#             transaction_type, symbol, quantity, core_kwargs.get('order_type'), core_kwargs.get('product'))

#         response = None
#         try:
#             response = self.kite.place_order(**core_kwargs)
            
#             # Check 1: Standard API response (dict or string)
#             if isinstance(response, str) and response:
#                 return {'order_id': response}
#             if isinstance(response, dict) and response.get("order_id"):
#                 return response
            
#             # If placement worked but ID is missing, fall through to lookup
#             logger.warning("CBD: API response missing order_id (%s). Initiating fallback lookup.", response)
            
#         except GeneralException as e:
#             # We saw this error: "Order placement succeeded but failed to return order_id."
#             if "failed to return order_id" not in str(e) and "Tick size" not in str(e):
#                 # This is a genuine rejection, re-raise
#                 raise
#             logger.warning("CBD: GeneralException during placement (%s). Attempting fallback lookup.", e)
        
#         # --- FALLBACK LOOKUP: This executes if the standard API response failed/was missing ---
#         # Give the broker 0.5s to process the order before querying the list
#         time.sleep(0.5) 
#         all_orders = self.kite.orders()
#         matching_orders = [
#             o for o in all_orders if o.get('tradingsymbol') == symbol and 
#             o.get('transaction_type') == transaction_type and
#             o.get('quantity') == quantity
#         ]
        
#         if matching_orders:
#             # Sort by time to get the latest one
#             # NOTE: order_timestamp format needs careful parsing (split('+')[0] removes timezone info for comparison)
#             matching_orders.sort(key=lambda o: dt.fromisoformat(o['order_timestamp'].split('+')[0]).timestamp(), reverse=True)
#             retrieved_order_id = matching_orders[0].get('order_id')
#             logger.warning("CBD: Fallback successful! Retrieved Order ID: %s", retrieved_order_id)
#             return {'order_id': retrieved_order_id}
        
#         # If the order placement succeeded but we still cannot find the ID, fail the attempt
#         raise GeneralException("CBD: API response/fallback lookup failed to find a matching order ID. Order may be lost to local system.")


#     def _place_market_entry_order(self, symbol: str, quantity: int) -> Any:
#         """Place a Market SELL order for short entry."""
#         return self._kite_place_order(
#             symbol=symbol, quantity=quantity, transaction_type="SELL",
#             order_type=self.kite.ORDER_TYPE_MARKET,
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

#         # Compute Market Entry / stop / tentative target (REVERSED LOGIC)
#         entry_level_proxy = low  # Use the low of the breakdown candle as the reference
#         stop_level = high + (high * STOP_OFFSET_PCT)  # Stop above candle high
#         stop_distance_prelim = stop_level - entry_level_proxy
#         target_level_prelim = entry_level_proxy - (self.RISK_MULTIPLIER * stop_distance_prelim)

#         # 3. Calculate Quantity and Check Global Trade Count ATOMICALLY
#         quantity = self._calculate_quantity(entry_level_proxy, stop_level)
        
#         # FIX: Round levels based on tick size for database storage and monitoring
#         entry_level_proxy = round_price_to_tick(entry_level_proxy, 0.05)
#         stop_level = round_price_to_tick(stop_level, 0.05)
        
#         if quantity <= 0:
#             logger.warning("CBD: Skipping entry for %s due to zero or negative quantity (Risk/Share too low or Max SL too small).", symbol)
#             return
        
#         if not self._check_and_increment_trade_count(symbol):
#             return  # Limit check

#         # 4. Place Market SELL Entry Order
#         order_id = None
#         try:
#             # USE MARKET ORDER
#             order_id_raw = self._place_market_entry_order(symbol, quantity)
#             order_id = order_id_raw['order_id']
#         except GeneralException:
#             # The fallback lookup failed, and the exception was re-raised. Rollback and return.
#             self._rollback_trade_count()
#             return
#         except Exception as e:
#             logger.exception("CBD: CRITICAL: Entry Market Order FAILED for %s (Unknown Error). Rolling back trade count.", symbol)
#             self._rollback_trade_count()
#             return

#         # 5. Store PENDING_ENTRY trade to DB AND Redis ATOMICALLY (Redundancy)
#         try:
#             with transaction.atomic():
#                 rec = CashBreakdownTrade.objects.create(
#                     user=self.account.user, account=self.account, symbol=symbol,
#                     candle_ts=candle_ts, candle_open=candle_open, candle_high=high, candle_low=low,
#                     candle_close=candle_close, candle_volume=vol, prev_day_low=prev_low,
#                     entry_level=entry_level_proxy, stop_level=stop_level,
#                     target_level=round(target_level_prelim, 6), volume_price=volume_price,
#                     status="PENDING_ENTRY", quantity=quantity, entry_order_id=order_id,
#                 )
#                 redis_payload = {
#                     'db_id': rec.id, 'order_id': order_id,
#                     'candle_ts': candle_ts.isoformat(),
#                     'entry_level': entry_level_proxy, 'stop_level': stop_level,
#                 }
#                 redis_client.hset(self.CB_SHORT_PENDING_HASH, symbol, json.dumps(redis_payload, default=_default_json_serializer))

#                 self.pending_trades[symbol] = rec
#                 redis_client.sadd(self.active_entries_set, symbol)
#                 logger.info("CBD: Registered PENDING_ENTRY (DB + REDIS) %s (db_id=%s, type=MARKET, qty=%d)", symbol, rec.id, quantity)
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
#                 expiry_dt = trade.candle_ts + timedelta(minutes=MAX_MONITORING_MINUTES)
#                 if now > expiry_dt:
#                     cancel_reason = "Expired (6-minute market order limit reached)"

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
#                             dynamic_target_level = executed_entry_price - (RISK_MULTIPLIER * risk_per_share)  # Reversed Target calc

#                             trade.status = "OPEN"
#                             trade.entry_price = executed_entry_price
#                             trade.quantity = quantity
#                             trade.entry_time = timezone.now()
#                             trade.target_level = dynamic_target_level
#                             trade.save()

#                             self.open_trades[trade.symbol] = trade
#                             self.pending_trades.pop(trade.symbol, None)
#                             self._cleanup_symbol_state(trade.symbol)  # Final cleanup after fill
#                             logger.info("CBD: Entry reconciled and OPEN for %s entry=%.4f target=%.4f", trade.symbol, executed_entry_price, dynamic_target_level)

#                     elif broker_status in ("REJECTED", "CANCELLED", "FAILED"):
#                         if trade.status == "PENDING_ENTRY":
#                             self._rollback_trade_count()
#                         trade.status = "FAILED_ENTRY"
#                         trade.save()
#                         self.pending_trades.pop(trade.symbol, None)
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
#             reason = (f"Daily Profit Target Reached (₹{profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached (₹{-stop_loss:.2f})")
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

#                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
#                     self.reconcile_trades()
#                     self.last_reconcile_time = now_ts

#                 if now_ts - self.last_account_refresh_time >= ACCOUNT_REFRESH_INTERVAL_SECONDS:
#                     self.account.refresh_from_db()
#                     self.last_account_refresh_time = now_ts

#                 self._try_enter_pending()
#                 self.monitor_trades()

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

"""
Cash Breakdown Engine (Short Selling)
- Mirrors the original logic but for short positions (SELL to open, BUY to close).
- Hardcoded risk parameters: Target = 1:2.5 R, Breakeven trailing SL at 1:1.25 R.
- Each PENDING entry expires after an individual 6-minute window from the candle timestamp.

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

from trading.models import Account, CashBreakdownTrade
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# ---------------------------------------------------------------------------
# Configuration constants
# ---------------------------------------------------------------------------
# Key used for Redis Stream (matches the producer in websockets.py)
CANDLE_STREAM_KEY = getattr(settings, "BREAKDOWN_CANDLE_STREAM", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "BREAKDOWN_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKDOWN_PREV_DAY_HASH", "prev_day_ohlc")
ENTRY_OFFSET_PCT = getattr(settings, "BREAKDOWN_ENTRY_OFFSET_PCT", 0.0001)  # buffer below low for trigger
STOP_OFFSET_PCT = getattr(settings, "BREAKDOWN_STOP_OFFSET_PCT", 0.0002)    # buffer above high for initial SL
BREAKDOWN_MAX_CANDLE_PCT = getattr(settings, "BREAKDOWN_MAX_CANDLE_PCT", 0.007)  # discard extremely large candles

# Hardcoded risk parameters
RISK_MULTIPLIER = 2.5                               # target = 1 : 2.5
BREAKEVEN_TRIGGER_R = 1.25                          # move SL to entry when trade reaches 1.25R
MAX_MONITORING_MINUTES = 6                          # pending-entry expiry window (per trade)

RECONCILIATION_INTERVAL_SECONDS = 1
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------

def _get_prev_day_low(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
    """Return prev-day low stored in Redis hash for the given symbol."""
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            return None
        # Defensive decoding for Redis bytes
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8')

        parsed = json.loads(raw)
        low = parsed.get("low")
        return float(low) if low is not None else None
    except Exception as e:
        logger.exception("_get_prev_day_low: failed for %s: %s", symbol, e)
        return None


def _parse_candle_ts(ts_str: Optional[str]) -> dt:
    """Parse an ISO timestamp into a timezone-aware IST datetime."""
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

    Now uses Redis Streams with Consumer Groups for reliable, loss-proof message processing.
    """

    MAX_TRADES_PER_STOCK = 2
    DAILY_RESET_TIME = dt_time(20, 0, 0)

    RISK_MULTIPLIER = RISK_MULTIPLIER
    BREAKEVEN_TRIGGER_R = BREAKEVEN_TRIGGER_R
    MAX_MONITORING_MINUTES = MAX_MONITORING_MINUTES

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()

        self.open_trades: Dict[str, CashBreakdownTrade] = {}
        self.pending_trades: Dict[str, CashBreakdownTrade] = {}

        self.today_str = dt.now(IST).date().isoformat()

        # Redis Stream Configuration
        self.group_name = f"CBD_GROUP:{self.account.id}"
        self.consumer_name = f"CBD_CONSUMER:{threading.get_ident()}" # Unique per running thread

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

        # Initialize Redis Stream Consumer Group (idempotent operation)
        try:
            # MKSTREAM=True creates the stream if it doesn't exist. '0' reads historical messages.
            redis_client.xgroup_create(CANDLE_STREAM_KEY, self.group_name, id='0', mkstream=True)
            logger.info("CBD: Successfully initialized Redis Stream Group %s on %s.", self.group_name, CANDLE_STREAM_KEY)
        except redis.exceptions.ResponseError as e:
            if 'BUSYGROUP' not in str(e):
                logger.error("CBD: Error initializing Redis Stream Group: %s", e)
        except Exception:
            logger.exception("CBD: General error during Redis Stream Group initialization.")

        self._load_trades_from_db()
        logger.debug("CashBreakdownClient initialized for account %s", self.account)

    # ------------------- Daily housekeeping -------------------
    def _daily_reset_trades(self) -> None:
        """Reset DB + Redis state once per day after DAILY_RESET_TIME."""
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
        """Load active trades into memory and reconcile Redis membership sets."""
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
        """Return count of CLOSED trades per symbol for today."""
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        closed_qs = CashBreakdownTrade.objects.filter(
            account=self.account, status="CLOSED", created_at__gte=today_start
        ).values("symbol").annotate(count=models.Count("symbol"))
        return {item["symbol"]: item["count"] for item in closed_qs}

    def _get_live_ohlc(self) -> Dict[str, Any]:
        """Return live OHLC dict cached in Redis (or empty dict on failure)."""
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            # Defensive decoding for Redis bytes
            if isinstance(raw, bytes):
                raw = raw.decode('utf-8')
            return json.loads(raw) if raw else {}
        except Exception:
            logger.exception("CBD: Failed to get live OHLC from Redis")
            return {}

    # ------------------- Redis atomic trade count check -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
           retry=retry_if_not_exception_type(TokenException))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        """Atomically increment the daily trade counter, ensuring account-level cap is respected."""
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
        """Calculate number of shares for a short position such that max loss <= account setting."""
        try:
            max_loss_amount = float(self.account.breakdown_per_trade_sl_amount)
        except Exception:
            logger.exception("CBD: Invalid breakdown_per_trade_sl_amount for account %s", self.account)
            return 0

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
        """Wrapper around kite.place_order that retries on transient failures."""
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
        """Place a BUY order to close a short (SELL) position."""
        return self._place_order_with_retry(trade.symbol, trade.quantity, "BUY")

    # ------------------- Candle processing & entry creation -------------------
    def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
        """Process an incoming 1-minute candle and register a PENDING short entry when filters pass."""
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

        ref_price = candle_close if candle_close > 0 else (low if low > 0 else 1.0)

        # ------------------ ENTRY FILTERS (Short logic) ------------------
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
        if volume_price <= self.account.breakdown_volume_price_threshold: return

        # ------------------ Build PENDING trade parameters ------------------
        entry_level = low * (1.0 - ENTRY_OFFSET_PCT)  # enter slightly below candle low
        stop_level = high + (high * STOP_OFFSET_PCT)  # stop slightly above candle high

        # For short: risk is (SL - Entry)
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
        """Loop through pending trades and attempt to execute entry when live LTP breaches entry level."""
        if not self.pending_trades:
            return

        live_ohlc = self._get_live_ohlc()
        to_remove = []
        now = dt.now(IST)

        for symbol, trade in list(self.pending_trades.items()):
            lock_key = f"{self.entry_lock_key_prefix}:{symbol}"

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
                    logger.exception("CBD: Entry failed for %s: %s", symbol, e)
                    self._rollback_trade_count()
                    try:
                        trade.status = "FAILED_ENTRY"
                        trade.save()
                        redis_client.srem(self.active_entries_set, symbol)
                    except Exception:
                        logger.exception("CBD: Could not mark trade failed or clean up for %s", symbol)

                finally:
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
        """Reconcile PENDING_ENTRY / PENDING_EXIT orders using Kite's order history."""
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
                        trade.status = "OPEN"
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        logger.warning("CBD: Exit order for %s failed; reverting to OPEN", trade.symbol)

            except TokenException as e:
                logger.critical("CBD: TokenException while reconciling: %s", e)
                self.running = False
                break
            except Exception as e:
                logger.exception("CBD: Error reconciling trade %s: %s", trade.id, e)

    # ------------------- Monitoring & Exits -------------------
    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        """Check aggregate PnL (realized + unrealized) and force square-off on targets."""
        if not getattr(self.account, "breakdown_pnl_exit_enabled", False):
            return

        try:
            # Defensive decoding for Redis bytes
            raw_pnl = redis_client.get(self.daily_pnl_key)
            if isinstance(raw_pnl, bytes):
                raw_pnl = raw_pnl.decode('utf-8')
            realized_pnl = float(raw_pnl or 0.0)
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
        """Monitor all OPEN trades and enforce SL / Target / Breakeven TSL logic."""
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

            # Refresh DB object to pick up any external updates (e.g., SL trail)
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
                unrealized_pnl += (trade.entry_price - ltp) * trade.quantity
                risk_per_share = trade.stop_level - trade.entry_price if trade.entry_price else 0.0
            else:
                risk_per_share = 0.0

            # ------------------ Breakeven trailing SL logic ------------------
            if trade.entry_price and risk_per_share > 0:
                breakeven_trigger_price = trade.entry_price - (self.BREAKEVEN_TRIGGER_R * risk_per_share)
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
        """Initiate an exit for an OPEN short trade by placing a BUY order."""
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
        """Attempt to close all OPEN trades by placing exit BUY orders."""
        logger.info("CBD: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == "OPEN":
                try:
                    self.exit_trade(trade, None, reason)
                    time.sleep(0.1)
                except Exception:
                    logger.exception("CBD: Failed to square off %s", symbol)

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
                    # FIX: Handle bytes or string keys
                    raw_data = candle_fields.get(b'data') or candle_fields.get('data') 
                    if not raw_data:
                        logger.warning("CBD: Stream message %s missing 'data' field.", msg_id_str)
                        continue
                    
                    # Defensive decoding/parsing
                    if isinstance(raw_data, bytes):
                        raw_data = raw_data.decode("utf-8")
                    
                    # The payload is the dictionary representing the 1m candle
                    candle_payload = json.loads(raw_data)
                    
                    now_time = dt.now(IST).time()
                    # Check trading hours before processing the candle
                    if now_time >= self.account.breakdown_start_time and now_time <= self.account.breakdown_end_time:
                        self._process_candle(candle_payload)

                    ack_ids.append(message_id)
                except Exception:
                    logger.exception("CBD: Error processing candle stream message %s", message_id)
        
        # Acknowledge messages
        if ack_ids:
            try:
                # Acknowledge processed messages (removes them from the Consumer Group's PEL)
                redis_client.xack(CANDLE_STREAM_KEY, self.group_name, *ack_ids)
                logger.debug("CBD: Acknowledged %d stream messages.", len(ack_ids))
            except Exception:
                logger.exception("CBD: Error acknowledging stream messages.")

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
                logger.info("CBD: Processing %d pending stream messages.", len(pending_messages[0][1]))
                self._process_stream_messages(pending_messages)
        except Exception as e:
            logger.debug("CBD: Failed to process pending stream messages: %s", e)

    def _listen_to_stream_thread(self) -> None:
        """Thread target that consumes completed 1-minute candles from the Redis Stream."""
        if not self.running:
            return

        logger.info("CBD: Starting Redis Stream listener on %s (Group: %s, Consumer: %s)", 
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
                logger.warning("CBD: Redis ConnectionError in stream listener. Retrying in 5s...")
                time.sleep(5)
            except Exception:
                logger.exception("CBD: Unhandled error in stream listener thread")
                time.sleep(1)

        logger.info("CBD: Redis Stream listener stopped.")

    # ------------------- Main run loop -------------------
    def run(self) -> None:
        """Start the client loop: daily reset, spawn stream thread, and run monitoring + reconciliation."""
        if not self.running:
            return

        logger.info("CashBreakdownClient: starting for user=%s", self.account.user.username)
        self._daily_reset_trades()
        # Thread target changed from Pub/Sub to Stream listener
        threading.Thread(target=self._listen_to_stream_thread, daemon=True, name="cbd_candle_stream_sub").start()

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