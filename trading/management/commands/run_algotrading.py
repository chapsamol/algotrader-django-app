# # # # """
# # # # Rewritten and heavily commented version of the multi-tenant, multi-strategy
# # # # algotrading engine entrypoint.

# # # # This file contains:
# # # # - A legacy TradingClient that consumes a Redis candle stream and executes
# # # #   a 9:15-9:17 AM Setup Breakout strategy using SL-M entry orders.
# # # # - A Django management command that starts and supervises multiple strategy
# # # #   clients (cash breakout, cash breakdown, retest and options clients).
# # # # """

# # # # import json
# # # # import logging
# # # # import threading
# # # # import time
# # # # import redis
# # # # import math
# # # # import pytz
# # # # import signal
# # # # from datetime import datetime, date, time as dt_time, timedelta
# # # # from concurrent.futures import ThreadPoolExecutor
# # # # from typing import Any, Dict, Optional, List

# # # # from django.core.management.base import BaseCommand
# # # # from django.db import transaction
# # # # from django.utils import timezone

# # # # # Tenacity is used for robust retry behaviour around external calls
# # # # from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, retry_if_not_exception_type

# # # # # Kite exceptions - used to avoid retrying on token expiry
# # # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# # # # # Import models and helpers from the project
# # # # from trading.models import Account, AlgoTrade
# # # # from trading.utils import get_redis_connection, get_kite
# # # # from django.conf import settings

# # # # # Strategy clients (other modules) - created/managed by the Command below
# # # # from trading.option_trading_engine import OptionsTradingClient
# # # # from trading.retest_breakout_engine import RetestBreakoutClient
# # # # from trading.cash_breakout_engine import CashBreakoutClient
# # # # from trading.cash_breakdown_engine import CashBreakdownClient

# # # # # --- Logger Setup ---
# # # # logger = logging.getLogger(__name__)
# # # # IST = pytz.timezone("Asia/Kolkata")

# # # # # --- Redis client (singleton for this process) ---
# # # # redis_client = get_redis_connection()

# # # # # --- Global runtime state ---
# # # # # Maps and locks used by the management command to track running client threads
# # # # running_client_threads: Dict[int, Dict[str, Any]] = {}
# # # # master_lock = threading.Lock()

# # # # running_option_client_threads: Dict[int, Dict[str, Any]] = {}
# # # # master_option_lock = threading.Lock()

# # # # running_retest_client_threads: Dict[int, Dict[str, Any]] = {}
# # # # master_retest_lock = threading.Lock()

# # # # running_breakout_cash_threads: Dict[int, Dict[str, Any]] = {}
# # # # master_breakout_cash_lock = threading.Lock()

# # # # running_breakdown_cash_threads: Dict[int, Dict[str, Any]] = {}
# # # # master_breakdown_cash_lock = threading.Lock()

# # # # # Graceful shutdown coordination event used by the main loop
# # # # shutdown_event = threading.Event()

# # # # # Market open reference used for early-session filters
# # # # MARKET_OPEN_TIME = dt_time(9, 15)

# # # # # --- Strategy constants ---
# # # # MIN_BREAKOUT_MONEY_FLOW = 5000000  # minimum price * volume to consider a breakout valid
# # # # RISK_REWARD_RATIO = 2.5              # target is entry + (R * risk)
# # # # TSL_TRIGGER_RATIO = 1.25             # when to move SL to break-even
# # # # SL_BUFFER_PCT = 0.0005               # tiny buffer to avoid micro-rejections
# # # # CANDLE_STREAM_KEY = "candle_1m"    # Redis stream name for 1-minute candles

# # # # # Reconciliation frequency (how often we call reconcile_trades())
# # # # RECONCILIATION_INTERVAL_SECONDS = 3


# # # # # -------------------------- Helper functions -------------------------------

# # # # def round_price_to_tick(price: float, tick_size: float = 0.05) -> float:
# # # #     """Rounds a floating point price to the nearest multiple of the tick size."""
# # # #     if tick_size <= 0:
# # # #         return price
# # # #     return round(round(price / tick_size) * tick_size, 2)


# # # # def is_trading_window_open(account: Account) -> bool:
# # # #     """Return True if the current IST time is within the user's trading window."""
# # # #     now = datetime.now(IST)
# # # #     if not getattr(account, "trading_start_time", None) or not getattr(account, "trading_end_time", None):
# # # #         return False
# # # #     return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5

# # # # @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException,)))
# # # # def _get_batch_order_statuses(kite, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
# # # #     """Fetches order statuses in a batch using kite.orders()."""
# # # #     if not all_pending_order_ids: return {}
# # # #     try:
# # # #         all_orders = kite.orders() 
# # # #         status_map = {}
# # # #         for order in all_orders:
# # # #             if order and order.get('order_id'):
# # # #                 status_map[str(order['order_id'])] = order
# # # #         return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
# # # #     except TokenException: raise
# # # #     except Exception as e: logger.error(f"ALGO: Batch order status fetch failed: {e}"); return {}

# # # # # -------------------------- TradingClient ---------------------------------
# # # # class TradingClient:
# # # #     """
# # # #     Legacy client that consumes a durable Redis candle stream and executes a
# # # #     9:15-9:17 Setup Breakout Strategy.
# # # #     """

# # # #     # Redis hash key prefix for pending candle validations (one hash per account)
# # # #     PENDING_CANDLE_VALIDATION_KEY = "algo:pending_candle_validation"

# # # #     def __init__(self, account: Account):
# # # #         self.account = account
# # # #         self.kite = get_kite(account)  # kite instance tied to the account
# # # #         self.lock = threading.Lock()
# # # #         self.is_running = True  # main loop uses this to stop

# # # #         # Small in-memory state caches used for fast decisions
# # # #         self.open_trades: Dict[int, AlgoTrade] = {}
# # # #         self.pending_entry_data: Dict[str, Any] = {}

# # # #         # Keys (namespaced by account id and date) used in Redis
# # # #         today = datetime.now(IST).date()
# # # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # # #         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
# # # #         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today}"
# # # #         self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today}"
# # # #         self.token_expired_key = f"token_expired:{self.account.id}"
# # # #         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today.isoformat()}"

# # # #         # streaming state (last processed stream id) for XREAD continuation
# # # #         self.last_stream_id = "0"

# # # #         # last refresh timestamps
# # # #         self.last_settings_refresh_time = time.time()
# # # #         self.last_reconcile_time = time.time()

# # # #         # quick set of sharia-compliant symbols if present in settings
# # # #         self.sharia_stocks = set(getattr(settings, "SHARIA_COMPLIANT_STOCKS", []))

# # # #         # Validate external dependencies
# # # #         if not redis_client:
# # # #             logger.error("ALGO (%s): Redis client unavailable. Disabling thread.", self.account.user.username)
# # # #             self.is_running = False
# # # #             return

# # # #         if not (self.account.algotrading_capital and self.account.max_total_trades_per_day is not None):
# # # #             logger.error("ALGO (%s): Account configuration invalid. Disabling thread.", self.account.user.username)
# # # #             self.is_running = False
# # # #             return

# # # #         # Load persisted state
# # # #         self.pending_entry_data = self._load_pending_entries()
# # # #         self._load_open_trades_from_db()
# # # #         self._sync_trade_counts_from_db()

# # # #     # -------------------- Redis helpers ---------------------------------
# # # #     def _load_pending_entries(self) -> Dict[str, Any]:
# # # #         """Read pending candidate entries from a Redis hash for this account."""
# # # #         try:
# # # #             key = f"{self.PENDING_CANDLE_VALIDATION_KEY}:{self.account.id}"
# # # #             raw = redis_client.hgetall(key) or {}
# # # #             return {k.decode("utf-8"): json.loads(v) for k, v in raw.items()}
# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Failed to load pending entries: %s", self.account.user.username, exc)
# # # #             return {}

# # # #     def _save_pending_entry(self, symbol: str, data: Dict[str, Any]) -> None:
# # # #         """Persist a pending candidate to Redis and local cache."""
# # # #         try:
# # # #             key = f"{self.PENDING_CANDLE_VALIDATION_KEY}:{self.account.id}"
# # # #             redis_client.hset(key, symbol, json.dumps(data))
# # # #             self.pending_entry_data[symbol] = data
# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Failed to save pending entry for %s: %s", self.account.user.username, symbol, exc)

# # # #     def _delete_pending_entry(self, symbol: str) -> None:
# # # #         """Remove a pending candidate from Redis and local cache."""
# # # #         try:
# # # #             key = f"{self.PENDING_CANDLE_VALIDATION_KEY}:{self.account.id}"
# # # #             redis_client.hdel(key, symbol)
# # # #             self.pending_entry_data.pop(symbol, None)
# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Failed to delete pending entry for %s: %s", self.account.user.username, symbol, exc)

# # # #     def _get_redis_set(self, key: str) -> set:
# # # #         """Safely read a Redis set and decode bytes to strings."""
# # # #         try:
# # # #             values = redis_client.smembers(key) or set()
# # # #             return {v.decode("utf-8") if isinstance(v, bytes) else v for v in values}
# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Failed to read Redis set %s: %s", self.account.user.username, key, exc)
# # # #             return set()

# # # #     def _get_redis_json(self, key: str, default: Optional[Any] = None) -> Any:
# # # #         """Read a JSON blob stored under a Redis key."""
# # # #         try:
# # # #             raw = redis_client.get(key)
# # # #             return json.loads(raw) if raw else default
# # # #         except Exception:
# # # #             return default

# # # #     # -------------------- Database sync helpers -------------------------
# # # #     def _load_open_trades_from_db(self) -> None:
# # # #         """Load currently open/pending trades from the DB into in-memory cache."""
# # # #         try:
# # # #             qs = AlgoTrade.objects.filter(account=self.account, status__in=["OPEN", "PENDING_ENTRY", "PENDING_EXIT"])
# # # #             for t in qs:
# # # #                 self.open_trades[t.id] = t
# # # #             if qs.exists():
# # # #                 logger.info("ALGO (%s): Loaded %d open/pending trades from DB.", self.account.user.username, qs.count())
# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Could not load open trades from DB: %s", self.account.user.username, exc)

# # # #     def _sync_trade_counts_from_db(self) -> None:
# # # #         """Synchronize daily counters from the account model into Redis."""
# # # #         try:
# # # #             today = datetime.now(IST).date()
# # # #             self.account.refresh_from_db()

# # # #             if getattr(self.account, "last_trade_date", None) != today:
# # # #                 # Reset daily counters on account and Redis
# # # #                 self.account.last_trade_date = today
# # # #                 self.account.buy_trades_today = 0
# # # #                 self.account.sell_trades_today = 0
# # # #                 self.account.save(update_fields=["last_trade_date", "buy_trades_today", "sell_trades_today"])

# # # #                 redis_client.delete(self.limit_reached_key)
# # # #                 redis_client.set(self.daily_pnl_key, 0, ex=86400)
# # # #                 logger.info("ALGO (%s): New trading day. Reset counts and daily P&L.", self.account.user.username)
# # # #             else:
# # # #                 # Sync realised P&L from DB into Redis (sum of today's closed trades)
# # # #                 start_of_day = IST.localize(datetime.combine(today, dt_time.min))
# # # #                 closed_qs = AlgoTrade.objects.filter(account=self.account, status="CLOSED", exit_time__gte=start_of_day)
# # # #                 realized_pnl = sum((t.pnl or 0.0) for t in closed_qs)
# # # #                 redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
# # # #                 logger.info("ALGO (%s): Synced realised P&L to Redis: %.2f", self.account.user.username, realized_pnl)

# # # #                 # Also set trade_count keys for both BUY and SELL (used by other parts)
# # # #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:BUY", self.account.buy_trades_today)
# # # #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:SELL", self.account.sell_trades_today)

# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Failed to sync trade counts from DB: %s", self.account.user.username, exc)
# # # #     def daily_reset(self):
# # # #         today_in_india = datetime.now(IST).date()
# # # #         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

# # # #         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
# # # #             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
# # # #             try:
# # # #                 keys_to_delete = [
# # # #                     self.exiting_trades_key, self.monitored_symbols_key,
# # # #                     self.token_expired_key,
# # # #                     f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
# # # #                     f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
# # # #                 ]
# # # #                 redis_client.delete(*keys_to_delete)
# # # #                 logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
# # # #             except redis.exceptions.ConnectionError as e:
# # # #                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

# # # #     # -------------------- Trade counting and limits ---------------------
# # # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
# # # #     def check_and_increment_trade_count(self, trade_type: str) -> bool:
# # # #         """Atomically check and increment per-account per-day trade counters using a Lua script."""
# # # #         today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# # # #         max_trades = self.account.max_buy_trades_per_day if trade_type == "BUY" else self.account.max_sell_trades_per_day

# # # #         lua = """
# # # #         local key = KEYS[1]
# # # #         local max_trades = tonumber(ARGV[1])
# # # #         local count = redis.call('GET', key)
# # # #         count = count and tonumber(count) or 0
# # # #         if count < max_trades then
# # # #             redis.call('INCR', key)
# # # #             redis.call('EXPIRE', key, 86400)
# # # #             return 1
# # # #         end
# # # #         return 0
# # # #         """
# # # #         try:
# # # #             res = redis_client.eval(lua, 1, today_key, max_trades)
# # # #             return bool(res)
# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Redis error in check_and_increment_trade_count: %s", self.account.user.username, exc)
# # # #             return False

# # # #     # -------------------- Order Placement Helpers ---------------------
# # # #     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
# # # #     def _place_entry_order(self, symbol: str, quantity: int, transaction_type: str = "BUY", trigger_price: Optional[float] = None) -> Dict[str, Any]:
# # # #         """
# # # #         Place an Entry Order.
# # # #         If trigger_price is provided, places an SL-M (Stop Loss Market) order for breakout monitoring.
# # # #         Otherwise places a MARKET order.
# # # #         """
# # # #         core_kwargs = {
# # # #             "tradingsymbol": symbol,
# # # #             "quantity": quantity,
# # # #             "transaction_type": transaction_type,
# # # #             "product": self.kite.PRODUCT_MIS,
# # # #             "exchange": self.kite.EXCHANGE_NSE,
# # # #             "variety": self.kite.VARIETY_REGULAR,
# # # #         }

# # # #         if trigger_price and trigger_price > 0:
# # # #             # Place SL-M Order for monitoring the breakout crossing
# # # #             core_kwargs["order_type"] = self.kite.ORDER_TYPE_SLM
# # # #             core_kwargs["trigger_price"] = trigger_price
# # # #         else:
# # # #             # Place Direct Market Order
# # # #             core_kwargs["order_type"] = self.kite.ORDER_TYPE_MARKET

# # # #         resp = self.kite.place_order(**core_kwargs)
# # # #         if isinstance(resp, dict) and resp.get("order_id"):
# # # #             return resp
# # # #         raise GeneralException("Order placement succeeded but order_id was not returned")

# # # #     def _get_quantity_from_capital(self, entry_price: float, initial_sl_price: float) -> int:
# # # #         """Calculates quantity based on SL distance and per-trade capital."""
# # # #         capital = self.account.algotrading_capital 
# # # #         risk_per_share = entry_price - initial_sl_price
        
# # # #         if risk_per_share <= 0:
# # # #             return 0
        
# # # #         # Use a small fraction of capital as max risk exposure for this legacy client
# # # #         # NOTE: The original logic in the file did not use capital for quantity, 
# # # #         # but used quantity=1. We'll use a calculated max quantity based on a proxy risk amount.
# # # #         MAX_RISK_PER_TRADE = capital  # Example: 2% of capital as max risk
        
# # # #         calculated_qty = math.floor(MAX_RISK_PER_TRADE / risk_per_share)
        
# # # #         return max(1, calculated_qty)
    

# # # #     # -------------------- Stream processing & entry logic -----------------
# # # #     def _process_streamed_candle(self, candle_payload: Dict[str, Any]) -> None:
# # # #         """Core logic that processes a single candle payload from the Redis stream."""
# # # #         try:
# # # #             symbol = candle_payload.get("symbol")
# # # #             ts_str = candle_payload.get("ts")
# # # #             if not symbol or not ts_str: return

# # # #             # Skip symbols already traded today, or currently monitored
# # # #             today_traded = self._get_redis_set(self.traded_symbols_key)
# # # #             monitored = self._get_redis_set(self.monitored_symbols_key)
# # # #             if symbol in today_traded or symbol in monitored: return

# # # #             # Parse candle & live snapshot
# # # #             candle_ts = datetime.fromisoformat(ts_str).astimezone(IST)
# # # #             candle_close = float(candle_payload.get("close", 0.0))
# # # #             candle_high = float(candle_payload.get("high", 0.0))
# # # #             candle_low = float(candle_payload.get("low", 0.0))
# # # #             candle_volume = int(candle_payload.get("volume", 0))

# # # #             live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
# # # #             stock_live = live_ohlc.get(symbol)
# # # #             if not stock_live: return

# # # #             ltp = float(stock_live.get("ltp", 0.0))

# # # #             # -------------- STRATEGY LOGIC CHECK --------------
# # # #             # 1. Check if the stock has formed the valid 9:15-9:17 setup (Verified in websocket.py)
# # # #             setup_data = self._get_redis_json(f"algo:setup_valid:{symbol}")
# # # #             if not setup_data: return # Pattern not found

# # # #             reference_level = float(setup_data.get('reference_level', 0.0))
# # # #             if reference_level <= 0: return

# # # #             # 2. Breakout detection: Candle Closing ABOVE Reference Level (High of 9:15 Candle)
# # # #             if candle_close <= reference_level: return

# # # #             # 3. Money flow (volume * price) threshold
# # # #             money_flow = candle_volume * candle_close
# # # #             if money_flow <= MIN_BREAKOUT_MONEY_FLOW: return

# # # #             # ---------------- ENTRY EXECUTION ----------------
# # # #             # "Entry monitoring of high of breakout candle"
# # # #             # We place an SL-M order at the High of this Breakout Candle.
# # # #             # Entry Price = Breakout Candle High (Trigger)
# # # #             # Stop Loss = Breakout Candle Low (with buffer)
            
# # # #             breakout_high = candle_high
# # # #             breakout_low = candle_low

# # # #             trigger_price = round_price_to_tick(breakout_high, 0.05)
# # # #             initial_sl_price_raw = breakout_low * (1.0 - SL_BUFFER_PCT)
# # # #             initial_sl_price = round_price_to_tick(initial_sl_price_raw, 0.05)
            
# # # #             # Determine final quantity based on calculated stop loss distance
# # # #             quantity = self._get_quantity_from_capital(trigger_price, initial_sl_price)
# # # #             if quantity <= 0: return

# # # #             transaction_type = "BUY"
            
# # # #             # Rate-limit by trade-count and atomically increment counter
# # # #             if not self.check_and_increment_trade_count(transaction_type): return

# # # #             # Place the TRIGGER ENTRY ORDER (SL-M)
# # # #             try:
# # # #                 # --- UPDATED TO USE SL-M FOR MONITORING BREAKOUT ---
# # # #                 order_resp = self._place_entry_order(
# # # #                     symbol=symbol, 
# # # #                     quantity=quantity, 
# # # #                     transaction_type=transaction_type,
# # # #                     trigger_price=trigger_price
# # # #                 )
# # # #                 order_id = order_resp.get("order_id")

# # # #                 # Create a PENDING DB record. 
# # # #                 with transaction.atomic():
# # # #                     trade = AlgoTrade.objects.create(
# # # #                         account=self.account,
# # # #                         symbol=symbol,
# # # #                         transaction_type=transaction_type,
# # # #                         quantity=quantity,
# # # #                         status="PENDING_ENTRY",
# # # #                         entry_order_id=order_id,
# # # #                         # Store unverified reference prices for monitoring/reconciliation
# # # #                         low_water_mark=initial_sl_price,  
# # # #                         high_water_mark=0.0 
# # # #                     )

# # # #                 redis_client.sadd(self.monitored_symbols_key, symbol)
# # # #                 self.open_trades[trade.id] = trade

# # # #                 logger.info("ALGO (%s): MONITORING ENTRY placed for %s (SL-M). Trigger: %.2f, SL: %.2f, order_id=%s, qty=%d",
# # # #                             self.account.user.username, symbol, trigger_price, initial_sl_price, order_id, quantity)

# # # #             except OrderException as exc:
# # # #                 # Log specific broker rejection reason
# # # #                 logger.error("ALGO (%s): BROKER REJECTION: Entry Order FAILED for %s: %s", self.account.user.username, symbol, exc)
# # # #                 self._handle_failed_placement(None, transaction_type, reason=str(exc))
# # # #             except Exception as exc:
# # # #                 # If placement failed, we must rollback the incremented counter
# # # #                 logger.exception("ALGO (%s): Failed to place entry order for %s", self.account.user.username, symbol)
# # # #                 self._handle_failed_placement(None, transaction_type, reason=str(exc))

# # # #         except Exception as exc:
# # # #             logger.exception("ALGO (%s): Unexpected error processing candle payload: %s", self.account.user.username, exc)

# # # #     def _handle_failed_placement(self, trade: Optional[AlgoTrade], trade_type: str, reason: str):
# # # #         # NOTE: Since we are in the legacy client, we assume a rollback helper exists
# # # #         # You might need to implement the actual counter rollback here if it fails outside the atomic block
# # # #         logger.warning("ALGO (%s): Trade placement failed for %s. Attempting trade count rollback. Reason: %s", self.account.user.username, trade_type, reason)
# # # #         # Assume check_and_increment_trade_count is the only thing to rollback
# # # #         try:
# # # #             count_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# # # #             redis_client.decr(count_key)
# # # #         except Exception:
# # # #             logger.error("ALGO (%s): Failed to manually rollback Redis trade count.", self.account.user.username)


# # # #     def check_for_breakouts(self, today_traded_symbols: set, limit_flags: set, circuit_limits: dict) -> None:
# # # #         """Legacy compatibility method kept as a no-op."""
# # # #         return

# # # #     # -------------------- Reconciliation loop ---------------------------
# # # #     @transaction.atomic
# # # #     def reconcile_trades(self) -> None:
# # # #         """Reconcile PENDING_ENTRY / PENDING_EXIT trades with the broker."""
# # # #         pending_trades = AlgoTrade.objects.select_for_update().filter(
# # # #             account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
# # # #         )

# # # #         if not pending_trades.exists():
# # # #             return

# # # #         # Map order_id -> trade instance for batch status check
# # # #         order_ids: List[str] = []
# # # #         for t in pending_trades:
# # # #             order_id = t.entry_order_id if t.status == "PENDING_ENTRY" else t.exit_order_id
# # # #             if order_id: order_ids.append(order_id)
        
# # # #         if not order_ids: return

# # # #         try:
# # # #             order_status_map = _get_batch_order_statuses(self.kite, order_ids)
# # # #         except TokenException:
# # # #             logger.critical("ALGO (%s): TOKEN EXPIRED during reconcile. Stopping thread.", self.account.user.username)
# # # #             self.is_running = False
# # # #             return
# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Reconcile error fetching statuses: %s", self.account.user.username, exc)
# # # #             return

# # # #         # Process each pending trade using the fetched order map
# # # #         for trade in pending_trades:
# # # #             order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
# # # #             if not order_id: continue

# # # #             last_order = order_status_map.get(order_id)
# # # #             if not last_order: continue

# # # #             status = last_order.get("status")

# # # #             # ---------------- PENDING_ENTRY handling ----------------
# # # #             if trade.status == "PENDING_ENTRY":
# # # #                 if status == "COMPLETE":
# # # #                     filled_qty = last_order.get("filled_quantity", 0)
# # # #                     if filled_qty > 0:
# # # #                         # Convert to OPEN: set entry price, adjust quantity and calculate target
# # # #                         trade.status = "OPEN"
# # # #                         trade.entry_price = last_order.get("average_price")
# # # #                         trade.quantity = filled_qty # Use filled quantity
                        
# # # #                         # Compute target using reconciled entry price and stored SL (low_water_mark)
# # # #                         risk_per_share = trade.entry_price - trade.low_water_mark
# # # #                         new_target = trade.entry_price + (RISK_REWARD_RATIO * risk_per_share)
# # # #                         trade.high_water_mark = new_target # Use high_water_mark to store target
# # # #                         trade.save(update_fields=["status", "entry_price", "quantity", "high_water_mark"])

# # # #                         # Local cache and cleanup
# # # #                         self.open_trades[trade.id] = trade
# # # #                         redis_client.sadd(self.traded_symbols_key, trade.symbol)
# # # #                         redis_client.srem(self.monitored_symbols_key, trade.symbol)
# # # #                         logger.info("ALGO (%s): ENTRY reconciled to OPEN for %s.", self.account.user.username, trade.symbol)
# # # #                     else:
# # # #                         # Zero fill -> treat as failed placement and rollback
# # # #                         self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but zero fill")
# # # #                 elif status in ["REJECTED", "CANCELLED", "FAILED"]:
# # # #                     self._handle_failed_placement(trade, trade.transaction_type, reason=f"Entry order {status}")

# # # #             # ---------------- PENDING_EXIT handling ----------------
# # # #             elif trade.status == "PENDING_EXIT":
# # # #                 if status == "COMPLETE":
# # # #                     filled_qty = last_order.get("filled_quantity", 0)
# # # #                     if filled_qty > 0:
# # # #                         # Close the trade and compute P&L
# # # #                         trade.status = "CLOSED"
# # # #                         trade.exit_price = last_order.get("average_price")
# # # #                         trade.exit_time = timezone.now()
# # # #                         if trade.transaction_type == "BUY":
# # # #                             pnl = (trade.exit_price - trade.entry_price) * trade.quantity
# # # #                         else:
# # # #                             pnl = (trade.entry_price - trade.exit_price) * trade.quantity
# # # #                         trade.pnl = pnl
# # # #                         trade.save()

# # # #                         # Update realized daily P&L in Redis and local caches
# # # #                         redis_client.incrbyfloat(self.daily_pnl_key, pnl)
# # # #                         self.open_trades.pop(trade.id, None)
# # # #                         redis_client.srem(self.exiting_trades_key, trade.id)
# # # #                         redis_client.delete(f"exit_lock_{trade.id}")
# # # #                         logger.info("ALGO (%s): EXIT reconciled to CLOSED for %s. PNL: %.2f", self.account.user.username, trade.symbol, pnl)
# # # #                     else:
# # # #                         # EXIT completed with 0 fill -> revert to OPEN
# # # #                         trade.status = "OPEN"
# # # #                         trade.exit_order_id = None
# # # #                         trade.save()
# # # #                         redis_client.srem(self.exiting_trades_key, trade.id)
# # # #                         redis_client.delete(f"exit_lock_{trade.id}")
# # # #                         logger.warning("ALGO (%s): EXIT order completed with 0 fill. Reverted %s to OPEN.", self.account.user.username, trade.symbol)
# # # #                 elif status in ["REJECTED", "CANCELLED", "FAILED"]:
# # # #                     # EXIT failed -> revert to OPEN so monitor loop can retry later
# # # #                     trade.status = "OPEN"
# # # #                     trade.exit_order_id = None
# # # #                     trade.save()
# # # #                     redis_client.srem(self.exiting_trades_key, trade.id)
# # # #                     redis_client.delete(f"exit_lock_{trade.id}")
# # # #                     logger.warning("ALGO (%s): EXIT order %s. Reverted %s to OPEN.", self.account.user.username, status, trade.symbol)

# # # #     # -------------------- Monitoring & Risk exits -----------------------
# # # #     def monitor_trades(self) -> None:
# # # #         """Runs a fast pass over open trades and triggers risk-based exits."""
# # # #         try:
# # # #             open_trades = list(self.open_trades.values())
# # # #             if not open_trades: return

# # # #             live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
# # # #             if not live_ohlc: return

# # # #             unrealized_pnl = 0.0
# # # #             exiting_ids = self._get_redis_set(self.exiting_trades_key)

# # # #             for trade in open_trades:
# # # #                 stock_snapshot = live_ohlc.get(trade.symbol)
# # # #                 ltp = stock_snapshot.get("ltp") if stock_snapshot else trade.entry_price
# # # #                 ltp = float(ltp) if ltp is not None else trade.entry_price

# # # #                 if trade.transaction_type == "BUY":
# # # #                     pnl = (ltp - trade.entry_price) * trade.quantity
# # # #                 else:
# # # #                     pnl = (trade.entry_price - ltp) * trade.quantity
# # # #                 unrealized_pnl += pnl

# # # #                 if str(trade.id) in exiting_ids: continue

# # # #                 if stock_snapshot:
# # # #                     self.monitor_risk_based_exit(trade, ltp)

# # # #             self._check_pnl_exit_conditions(unrealized_pnl)

# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Error in monitor_trades: %s", self.account.user.username, exc)

# # # #     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
# # # #         """Check account level net-P&L (realized + unrealized - broker charges)."""
# # # #         if not self.account.pnl_exit_enabled: return

# # # #         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
# # # #         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
# # # #         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
# # # #         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

# # # #         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100.0)
# # # #         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100.0)

# # # #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# # # #             reason = (f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})")
# # # #             logger.warning("ALGO (%s): P&L EXIT TRIGGERED! Reason: %s. Net P&L: %.2f", self.account.user.username, reason, net_pnl)

# # # #             redis_client.sadd(self.limit_reached_key, "TOTAL")
# # # #             # Force-exit all open trades
# # # #             for t in list(self.open_trades.values()):
# # # #                 try: self.exit_trade(t, reason)
# # # #                 except Exception as exc: logger.error("ALGO (%s): Failed to force exit %s: %s", self.account.user.username, t.symbol, exc)

# # # #     def monitor_risk_based_exit(self, trade: AlgoTrade, ltp: float) -> None:
# # # #         """Per-trade risk management logic that decides TSL arming, target and SL exits."""
# # # #         try:
# # # #             entry = trade.entry_price
# # # #             initial_sl = trade.low_water_mark
# # # #             final_target = trade.high_water_mark

# # # #             is_tsl_armed = bool(getattr(trade, "index_high_water_mark", False))
# # # #             current_sl = getattr(trade, "index_low_water_mark", initial_sl)

# # # #             if trade.transaction_type == "BUY":
# # # #                 risk_per_share = entry - initial_sl
# # # #                 tsl_trigger_price = entry + (TSL_TRIGGER_RATIO * risk_per_share)
# # # #                 is_loss = ltp <= current_sl
# # # #                 is_target = ltp >= final_target
# # # #             else:
# # # #                 risk_per_share = initial_sl - entry
# # # #                 tsl_trigger_price = entry - (TSL_TRIGGER_RATIO * risk_per_share)
# # # #                 is_loss = ltp >= current_sl
# # # #                 is_target = ltp <= final_target

# # # #             if risk_per_share <= 0:
# # # #                 self.exit_trade(trade, "Invalid Risk (Forced Exit)")
# # # #                 return

# # # #             # TSL arming: move SL to entry when the TSL trigger is met
# # # #             if not is_tsl_armed:
# # # #                 trigger_met = (trade.transaction_type == "BUY" and ltp >= tsl_trigger_price) or (
# # # #                     trade.transaction_type == "SELL" and ltp <= tsl_trigger_price)
# # # #                 if trigger_met:
# # # #                     new_sl = entry
# # # #                     with transaction.atomic():
# # # #                         tr = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # #                         tr.index_high_water_mark = True
# # # #                         tr.index_low_water_mark = new_sl
# # # #                         tr.save(update_fields=["index_high_water_mark", "index_low_water_mark"])
# # # #                         self.open_trades[trade.id] = tr
# # # #                         logger.info("ALGO (%s): TSL ARMED to cost for %s. SL -> %.2f", self.account.user.username, trade.symbol, new_sl)
# # # #                     current_sl = new_sl

# # # #             # Exit decisions
# # # #             if is_target:
# # # #                 self.exit_trade(trade, "R:R Target Hit (2.5R)")
# # # #             elif is_loss:
# # # #                 self.exit_trade(trade, "Stop Loss Hit (Risk-Based)")

# # # #         except Exception as exc:
# # # #             logger.error("ALGO (%s): Error in monitor_risk_based_exit for %s: %s", self.account.user.username, trade.symbol, exc)

# # # #     # -------------------- Execute exits --------------------------------
# # # #     def _force_square_off_all(self) -> bool:
# # # #         """If user's trading end time has passed, force square-off for the day."""
# # # #         now = datetime.now(IST)
# # # #         square_off_time = getattr(self.account, "trading_end_time", None)
# # # #         if not square_off_time or now.time() < square_off_time: return False

# # # #         # Ensure we only do this once per day
# # # #         today_key = f"square_off_done:{self.account.id}:{now.date().isoformat()}"
# # # #         if redis_client.exists(today_key): return False

# # # #         logger.warning("ALGO (%s): Trading end time reached -- forcing square-off of open positions.", self.account.user.username)
# # # #         redis_client.set(today_key, "1", ex=86400)

# # # #         open_positions = [t for t in self.open_trades.values() if t.status == "OPEN"]
# # # #         if not open_positions: return True

# # # #         for i, trade in enumerate(open_positions):
# # # #             if i > 0: time.sleep(0.1)
# # # #             try: self.exit_trade(trade, reason=f"Forced Square-Off at {square_off_time}")
# # # #             except Exception as exc: logger.error("ALGO (%s): Failed to place exit for %s: %s", self.account.user.username, trade.symbol, exc)
# # # #         return True

# # # #     def _square_off_done_today(self) -> bool:
# # # #         today = datetime.now(IST).date().isoformat()
# # # #         return bool(redis_client.exists(f"square_off_done:{self.account.id}:{today}"))

# # # #     def exit_trade(self, trade: AlgoTrade, reason: str = "") -> None:
# # # #         """Convenience wrapper to place a market exit order for a trade."""
# # # #         lock_key = f"exit_lock_{trade.id}"
# # # #         if not redis_client.set(lock_key, "locked", nx=True, ex=60):
# # # #             logger.debug("ALGO (%s): Exit lock present for %s, skipping.", self.account.user.username, trade.symbol)
# # # #             return

# # # #         try:
# # # #             redis_client.sadd(self.exiting_trades_key, trade.id)
# # # #             exit_tx = "SELL" if trade.transaction_type == "BUY" else "BUY"

# # # #             with transaction.atomic():
# # # #                 tr = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # #                 if tr.status != "OPEN":
# # # #                     logger.warning("ALGO (%s): Skipping exit for %s. Status is %s", self.account.user.username, trade.symbol, tr.status)
# # # #                     redis_client.srem(self.exiting_trades_key, trade.id)
# # # #                     redis_client.delete(lock_key)
# # # #                     return

# # # #                 # Place immediate market order to exit
# # # #                 order_resp = self._place_entry_order( # Reuse market order logic, specify transaction type
# # # #                     symbol=trade.symbol,
# # # #                     quantity=trade.quantity,
# # # #                     transaction_type=exit_tx,
# # # #                     trigger_price=None # Explicitly Market Order
# # # #                 )

# # # #                 tr.status = "PENDING_EXIT"
# # # #                 tr.exit_order_id = order_resp["order_id"]
# # # #                 tr.save()
# # # #                 logger.info("ALGO (%s): EXIT PLACED for %s (%s). Order ID: %s", self.account.user.username, trade.symbol, reason, order_resp["order_id"])

# # # #         except AlgoTrade.DoesNotExist:
# # # #             logger.error("ALGO (%s): Trade ID %s not found in DB for exit.", self.account.user.username, trade.id)
# # # #             self.open_trades.pop(trade.id, None)
# # # #             redis_client.delete(lock_key)
# # # #         except TokenException as exc:
# # # #             logger.critical("ALGO (%s): TOKEN EXPIRED while placing exit: %s", self.account.user.username, exc)
# # # #             self.is_running = False
# # # #             redis_client.delete(lock_key)
# # # #         except Exception as exc:
# # # #             logger.exception("ALGO (%s): Failed EXIT for %s: %s", self.account.user.username, trade.symbol, exc)
# # # #             redis_client.srem(self.exiting_trades_key, trade.id)
# # # #             redis_client.delete(lock_key)

# # # #     # -------------------- Stream consumer thread -----------------------
# # # #     def _subscribe_candles_stream(self) -> None:
# # # #         """Background thread that consumes the durable candle stream using XREAD."""
# # # #         if not self.is_running: return

# # # #         logger.info("ALGO: Starting Stream listener for %s from ID %s", CANDLE_STREAM_KEY, self.last_stream_id)

# # # #         while self.is_running:
# # # #             try:
# # # #                 messages = redis_client.xread({CANDLE_STREAM_KEY: self.last_stream_id}, count=100, block=200)
# # # #                 if not messages: continue

# # # #                 for stream_key, entries in messages:
# # # #                     for msg_id, data in entries:
# # # #                         self.last_stream_id = msg_id.decode() if isinstance(msg_id, bytes) else str(msg_id)
# # # #                         raw = data.get(b"data") if isinstance(data, dict) else data.get("data")
# # # #                         if not raw: continue
# # # #                         payload_json = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
# # # #                         payload = json.loads(payload_json)
# # # #                         self._process_streamed_candle(payload)

# # # #             except Exception:
# # # #                 logger.exception("ALGO: Error processing Redis Stream message for legacy client. Retrying read...")

# # # #     # -------------------- Public run loop --------------------------------
# # # #     def run(self) -> None:
# # # #         # ... rest of the run function logic (unchanged) ...
# # # #         if not self.is_running:
# # # #             return

# # # #         logger.info("ALGO: Starting trading thread for user %s", self.account.user.username)

# # # #         # Launch the stream consumer as a daemon thread
# # # #         threading.Thread(target=self._subscribe_candles_stream, daemon=True, name=f"algo_candle_stream_{self.account.id}").start()

# # # #         try:
# # # #             while self.is_running:
# # # #                 now_ts = time.time()

# # # #                 # Daily housekeeping
# # # #                 self.daily_reset()

# # # #                 # Periodically refresh account settings from DB
# # # #                 if now_ts - self.last_settings_refresh_time > 60:
# # # #                     self.account.refresh_from_db()
# # # #                     self.last_settings_refresh_time = now_ts

# # # #                 # Reconcile pending orders on interval
# # # #                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# # # #                     self.reconcile_trades()
# # # #                     self.last_reconcile_time = now_ts

# # # #                 # Only process check_for_breakouts when trading window is open
# # # #                 if is_trading_window_open(self.account):
# # # #                     circuit_limits = self._get_redis_json("circuit_limits", {})
# # # #                     today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
# # # #                     limit_flags = self._get_redis_set(self.limit_reached_key)
# # # #                     # No-op for legacy client; stream handles mains
# # # #                     self.check_for_breakouts(today_traded_symbols, limit_flags, circuit_limits)

# # # #                 # Force square-off if past user configured end time
# # # #                 self._force_square_off_all()

# # # #                 # Run monitoring logic
# # # #                 self.monitor_trades()

# # # #                 time.sleep(getattr(settings, "ALGO_LOOP_INTERVAL", 0.1))

# # # #         except Account.DoesNotExist:
# # # #             logger.error("ALGO (%s): Account no longer exists. Stopping thread.", self.account.user.username)
# # # #             self.is_running = False
# # # #         except Exception as exc:
# # # #             logger.critical("ALGO (%s): UNHANDLED CRITICAL ERROR in run loop: %s. THREAD STOPPING.", self.account.user.username, exc, exc_info=True)
# # # #             self.is_running = False

# # # #         logger.info("ALGO: Stopping trading thread for user %s", self.account.user.username)


# # # # # --------------------------- Management Command ---------------------------
# # # # class Command(BaseCommand):
# # # #     help = "Starts the Multi-Tenant, Multi-Strategy Algotrading Engine"

# # # #     def handle(self, *args, **options):
# # # #         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

# # # #         # Ensure instrument cache exists (options engine needs it)
# # # #         # ... (rest of Command logic, unchanged) ...
# # # #         if not redis_client or not redis_client.exists("nfo_instrument_cache"):
# # # #             self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
# # # #             try:
# # # #                 from trading.websockets import cache_instruments_for_day
# # # #                 cache_instruments_for_day()
# # # #                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
# # # #             except Exception as exc:
# # # #                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {exc}"))
# # # #                 self.stdout.write(self.style.ERROR("The Options Trading Engine will not be able to start any clients."))

# # # #         # Install signal handlers for graceful shutdown
# # # #         def signal_handler(sig, frame):
# # # #             self.stdout.write(self.style.WARNING("Shutdown signal received. Stopping threads gracefully..."))
# # # #             shutdown_event.set()

# # # #         signal.signal(signal.SIGINT, signal_handler)
# # # #         signal.signal(signal.SIGTERM, signal_handler)

# # # #         max_workers = getattr(settings, "CLIENT_POOL_MAX_WORKERS", 100)
# # # #         client_check_interval = getattr(settings, "CLIENT_CHECK_INTERVAL", 60)

# # # #         with ThreadPoolExecutor(max_workers=max_workers) as executor:
# # # #             while not shutdown_event.is_set():
# # # #                 self.stdout.write("Checking for active algo clients...")
# # # #                 try:
# # # #                     # -------------------- CASH legacy clients --------------------
# # # #                     with master_lock:
# # # #                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# # # #                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
# # # #                         active_account_ids = {acc.id for acc in active_accounts}

# # # #                         # Stop threads that are no longer active
# # # #                         for account_id, client_data in list(running_client_threads.items()):
# # # #                             if account_id not in active_account_ids or not client_data["instance"].is_running:
# # # #                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
# # # #                                 client_data["instance"].is_running = False
# # # #                                 del running_client_threads[account_id]

# # # #                         clients_to_launch: List[TradingClient] = []
# # # #                         for account in active_accounts:
# # # #                             if account.id not in running_client_threads:
# # # #                                 try:
# # # #                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
# # # #                                     client_instance = TradingClient(account)
# # # #                                     if client_instance.is_running:
# # # #                                         clients_to_launch.append(client_instance)
# # # #                                     else:
# # # #                                         self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
# # # #                                 except Exception as exc:
# # # #                                     logger.error("Failed to initialize CASH client for account %s: %s", account.id, exc, exc_info=True)

# # # #                         for client_instance in clients_to_launch:
# # # #                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
# # # #                             future = executor.submit(client_instance.run)
# # # #                             running_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # # #                     # -------------------- BREAKOUT CASH (long) --------------------
# # # #                     with master_breakout_cash_lock:
# # # #                         potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
# # # #                         active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
# # # #                         active_cb_ids = {acc.id for acc in active_cb_accounts}

# # # #                         for account_id, client_data in list(running_breakout_cash_threads.items()):
# # # #                             if account_id not in active_cb_ids or not client_data["instance"].running:
# # # #                                 self.stdout.write(f"Stopping BREAKOUT CASH thread for deactivated account {account_id}...")
# # # #                                 client_data["instance"].running = False
# # # #                                 del running_breakout_cash_threads[account_id]

# # # #                         cb_clients_to_launch = []
# # # #                         for account in active_cb_accounts:
# # # #                             if account.id not in running_breakout_cash_threads:
# # # #                                 try:
# # # #                                     self.stdout.write(f"Initializing BREAKOUT CASH client (Long) for {account.user.username}...")
# # # #                                     client_instance = CashBreakoutClient(account)
# # # #                                     if getattr(client_instance, "running", False):
# # # #                                         cb_clients_to_launch.append(client_instance)
# # # #                                     else:
# # # #                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKOUT CASH thread for {account.user.username} due to initialization issue."))
# # # #                                 except Exception as exc:
# # # #                                     logger.error("Failed to initialize BREAKOUT CASH client for account %s: %s", account.id, exc, exc_info=True)

# # # #                         for client_instance in cb_clients_to_launch:
# # # #                             self.stdout.write(f"Submitting BREAKOUT CASH thread for account {client_instance.account.id}...")
# # # #                             future = executor.submit(client_instance.run)
# # # #                             running_breakout_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # # #                     # -------------------- BREAKDOWN CASH (short) --------------------
# # # #                     with master_breakdown_cash_lock:
# # # #                         potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
# # # #                         active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
# # # #                         active_cbd_ids = {acc.id for acc in active_cbd_accounts}

# # # #                         for account_id, client_data in list(running_breakdown_cash_threads.items()):
# # # #                             if account_id not in active_cbd_ids or not client_data["instance"].running:
# # # #                                 self.stdout.write(f"Stopping BREAKDOWN CASH thread for deactivated account {account_id}...")
# # # #                                 client_data["instance"].running = False
# # # #                                 del running_breakdown_cash_threads[account_id]

# # # #                         cbd_clients_to_launch = []
# # # #                         for account in active_cbd_accounts:
# # # #                             if account.id not in running_breakdown_cash_threads:
# # # #                                 try:
# # # #                                     self.stdout.write(f"Initializing BREAKDOWN CASH client (Short) for {account.user.username}...")
# # # #                                     client_instance = CashBreakdownClient(account)
# # # #                                     if getattr(client_instance, "running", False):
# # # #                                         cbd_clients_to_launch.append(client_instance)
# # # #                                     else:
# # # #                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKDOWN CASH thread for {account.user.username} due to initialization issue."))
# # # #                                 except Exception as exc:
# # # #                                     logger.error("Failed to initialize BREAKDOWN CASH client for account %s: %s", account.id, exc, exc_info=True)

# # # #                         for client_instance in cbd_clients_to_launch:
# # # #                             self.stdout.write(f"Submitting BREAKDOWN CASH thread for account {client_instance.account.id}...")
# # # #                             future = executor.submit(client_instance.run)
# # # #                             running_breakdown_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # # #                     # -------------------- RETEST clients --------------------
# # # #                     with master_retest_lock:
# # # #                         potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
# # # #                         active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
# # # #                         active_retest_ids = {acc.id for acc in active_retest_accounts}

# # # #                         for account_id, client_data in list(running_retest_client_threads.items()):
# # # #                             if account_id not in active_retest_ids or not client_data["instance"].is_running:
# # # #                                 self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
# # # #                                 client_data["instance"].is_running = False
# # # #                                 del running_retest_client_threads[account_id]

# # # #                         retest_clients_to_launch = []
# # # #                         for account in active_retest_accounts:
# # # #                             if account.id not in running_retest_client_threads:
# # # #                                 try:
# # # #                                     self.stdout.write(f"Initializing RETEST client for {account.user.username}...")
# # # #                                     client_instance = RetestBreakoutClient(account)
# # # #                                     if client_instance.is_running:
# # # #                                         retest_clients_to_launch.append(client_instance)
# # # #                                     else:
# # # #                                         self.stdout.write(self.style.WARNING(f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
# # # #                                 except Exception as exc:
# # # #                                     logger.error("Failed to initialize RETEST client for account %s: %s", account.id, exc, exc_info=True)

# # # #                         for client_instance in retest_clients_to_launch:
# # # #                             self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
# # # #                             future = executor.submit(client_instance.run)
# # # #                             running_retest_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # # #                     # -------------------- OPTIONS clients --------------------
# # # #                     with master_option_lock:
# # # #                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
# # # #                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
# # # #                         active_option_ids = {acc.id for acc in active_option_accounts}

# # # #                         for account_id, client_data in list(running_option_client_threads.items()):
# # # #                             if account_id not in active_option_ids or not client_data["instance"].is_running:
# # # #                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
# # # #                                 client_data["instance"].is_running = False
# # # #                                 del running_option_client_threads[account_id]

# # # #                         option_clients_to_launch = []
# # # #                         for account in active_option_accounts:
# # # #                             if account.id not in running_option_client_threads:
# # # #                                 try:
# # # #                                     self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
# # # #                                     client_instance = OptionsTradingClient(account)
# # # #                                     if client_instance.is_running:
# # # #                                         option_clients_to_launch.append(client_instance)
# # # #                                     else:
# # # #                                         self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
# # # #                                 except Exception as exc:
# # # #                                     logger.error("Failed to initialize OPTIONS client for account %s: %s", account.id, exc, exc_info=True)

# # # #                         for client_instance in option_clients_to_launch:
# # # #                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
# # # #                             future = executor.submit(client_instance.run)
# # # #                             running_option_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # # #                     # Summary status
# # # #                     self.stdout.write(
# # # #                         f"Currently managing {len(running_client_threads)} cash (legacy), {len(running_breakout_cash_threads)} breakout cash, "
# # # #                         f"{len(running_breakdown_cash_threads)} breakdown cash, {len(running_retest_client_threads)} retest, {len(running_option_client_threads)} option clients."
# # # #                     )

# # # #                 except Exception as exc:
# # # #                     logger.error("ALGO: Error in main client management loop: %s", exc, exc_info=True)

# # # #                 # Wait or exit if shutdown requested
# # # #                 shutdown_event.wait(timeout=client_check_interval)

# # # #             # Shutdown flow: mark all clients to stop
# # # #             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))

# # # #             for client_data in running_client_threads.values():
# # # #                 client_data["instance"].is_running = False
# # # #             for client_data in running_breakout_cash_threads.values():
# # # #                 client_data["instance"].running = False
# # # #             for client_data in running_breakdown_cash_threads.values():
# # # #                 client_data["instance"].running = False
# # # #             for client_data in running_retest_client_threads.values():
# # # #                 client_data["instance"].is_running = False
# # # #             for client_data in running_option_client_threads.values():
# # # #                 client_data["instance"].is_running = False

# # # #             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

# # # """
# # # Rewritten and heavily commented version of the multi-tenant, multi-strategy
# # # algotrading engine entrypoint.

# # # This file contains:
# # # - A legacy TradingClient that consumes a Redis candle stream and executes
# # #   a 9:15-9:17 Setup Breakout Strategy using INTERNAL MONITORING + MARKET ORDERS.
# # # - A Django management command that starts and supervises multiple strategy
# # #   clients.
# # # """

# # # import json
# # # import logging
# # # import threading
# # # import time
# # # import redis
# # # import math
# # # import pytz
# # # import signal
# # # from datetime import datetime, date, time as dt_time, timedelta
# # # from concurrent.futures import ThreadPoolExecutor
# # # from typing import Any, Dict, Optional, List

# # # from django.core.management.base import BaseCommand
# # # from django.db import transaction
# # # from django.utils import timezone

# # # # Tenacity is used for robust retry behaviour around external calls
# # # from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, retry_if_not_exception_type

# # # # Kite exceptions - used to avoid retrying on token expiry
# # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# # # # Import models and helpers from the project
# # # from trading.models import Account, AlgoTrade
# # # from trading.utils import get_redis_connection, get_kite
# # # from django.conf import settings

# # # # Strategy clients (other modules) - created/managed by the Command below
# # # from trading.option_trading_engine import OptionsTradingClient
# # # from trading.retest_breakout_engine import RetestBreakoutClient
# # # from trading.cash_breakout_engine import CashBreakoutClient
# # # from trading.cash_breakdown_engine import CashBreakdownClient

# # # # --- Logger Setup ---
# # # logger = logging.getLogger(__name__)
# # # IST = pytz.timezone("Asia/Kolkata")

# # # # --- Redis client (singleton for this process) ---
# # # redis_client = get_redis_connection()

# # # # --- Global runtime state ---
# # # # Maps and locks used by the management command to track running client threads
# # # running_client_threads: Dict[int, Dict[str, Any]] = {}
# # # master_lock = threading.Lock()

# # # running_option_client_threads: Dict[int, Dict[str, Any]] = {}
# # # master_option_lock = threading.Lock()

# # # running_retest_client_threads: Dict[int, Dict[str, Any]] = {}
# # # master_retest_lock = threading.Lock()

# # # running_breakout_cash_threads: Dict[int, Dict[str, Any]] = {}
# # # master_breakout_cash_lock = threading.Lock()

# # # running_breakdown_cash_threads: Dict[int, Dict[str, Any]] = {}
# # # master_breakdown_cash_lock = threading.Lock()

# # # # Graceful shutdown coordination event used by the main loop
# # # shutdown_event = threading.Event()

# # # # Market open reference used for early-session filters
# # # MARKET_OPEN_TIME = dt_time(9, 15)

# # # # --- Strategy constants ---
# # # CANDLE_STREAM_KEY = "candle_1m"    # Redis stream name for 1-minute candles
# # # MIN_BREAKOUT_MONEY_FLOW = 2_000_000
# # # RISK_REWARD_RATIO = 2.5
# # # TSL_TRIGGER_RATIO = 1.25
# # # SL_BUFFER_PCT = 0.0005
# # # ENTRY_OFFSET_PCT = 0.0001
# # # # Reconciliation frequency (how often we call reconcile_trades())
# # # RECONCILIATION_INTERVAL_SECONDS = 3


# # # # -------------------------- Helper functions -------------------------------

# # # def round_price_to_tick(price: float, tick_size: float = 0.05) -> float:
# # #     """Rounds a floating point price to the nearest multiple of the tick size."""
# # #     if tick_size <= 0:
# # #         return price
# # #     return round(round(price / tick_size) * tick_size, 2)


# # # def is_trading_window_open(account: Account) -> bool:
# # #     """Return True if the current IST time is within the user's trading window."""
# # #     now = datetime.now(IST)
# # #     if not getattr(account, "trading_start_time", None) or not getattr(account, "trading_end_time", None):
# # #         return False
# # #     return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5

# # # @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException,)))
# # # def _get_batch_order_statuses(kite, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
# # #     """Fetches order statuses in a batch using kite.orders()."""
# # #     if not all_pending_order_ids: return {}
# # #     try:
# # #         all_orders = kite.orders() 
# # #         status_map = {}
# # #         for order in all_orders:
# # #             if order and order.get('order_id'):
# # #                 status_map[str(order['order_id'])] = order
# # #         return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
# # #     except TokenException: raise
# # #     except Exception as e: logger.error(f"ALGO: Batch order status fetch failed: {e}"); return {}

# # # # -------------------------- TradingClient ---------------------------------
# # # class TradingClient:
# # #     """
# # #     Legacy client that consumes a durable Redis candle stream and executes a
# # #     9:15-9:17 Setup Breakout Strategy.
    
# # #     Logic:
# # #     1.  Consume Candle.
# # #     2.  If Breakout Condition met (Close > 9:15 High), add to DB as 'MONITORING'.
# # #     3.  Loop checks live LTP.
# # #     4.  If LTP > Breakout High (Trigger) -> Place MARKET Order.
# # #     """

# # #     def __init__(self, account: Account):
# # #         self.account = account
# # #         self.kite = get_kite(account)  # kite instance tied to the account
# # #         self.lock = threading.Lock()
# # #         self.is_running = True  # main loop uses this to stop

# # #         # In-memory state caches
# # #         # open_trades: Active positions (OPEN, PENDING_ENTRY/EXIT)
# # #         self.open_trades: Dict[int, AlgoTrade] = {}
# # #         # monitored_trades: Stocks waiting for Trigger (Status=MONITORING)
# # #         self.monitored_trades: Dict[int, AlgoTrade] = {}

# # #         # Keys (namespaced by account id and date) used in Redis
# # #         today = datetime.now(IST).date()
# # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # #         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}" 
# # #         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today}" 
# # #         self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today}"
# # #         self.token_expired_key = f"token_expired:{self.account.id}"
# # #         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today.isoformat()}"

# # #         # streaming state (last processed stream id) for XREAD continuation
# # #         self.last_stream_id = "0"

# # #         # last refresh timestamps
# # #         self.last_settings_refresh_time = time.time()
# # #         self.last_reconcile_time = time.time()

# # #         # Validate external dependencies
# # #         if not redis_client:
# # #             logger.error("ALGO (%s): Redis client unavailable. Disabling thread.", self.account.user.username)
# # #             self.is_running = False
# # #             return

# # #         # Load persisted state
# # #         self._load_trades_from_db()
# # #         self._sync_trade_counts_from_db()

# # #     # -------------------- Database sync helpers -------------------------
# # #     def _load_trades_from_db(self) -> None:
# # #         """Load currently active trades (OPEN/PENDING/MONITORING) from the DB into memory."""
# # #         try:
# # #             # Load Active Positions
# # #             qs_active = AlgoTrade.objects.filter(
# # #                 account=self.account, 
# # #                 status__in=["OPEN", "PENDING_ENTRY", "PENDING_EXIT"]
# # #             )
# # #             for t in qs_active:
# # #                 self.open_trades[t.id] = t

# # #             # Load Monitoring Trades (Waiting for trigger)
# # #             qs_monitor = AlgoTrade.objects.filter(
# # #                 account=self.account,
# # #                 status="MONITORING"
# # #             )
# # #             for t in qs_monitor:
# # #                 self.monitored_trades[t.id] = t
# # #                 redis_client.sadd(self.monitored_symbols_key, t.symbol)
# # #                 # Mark as engaged so we don't re-register the same stock for monitoring
# # #                 redis_client.sadd(self.traded_symbols_key, t.symbol) 

# # #             logger.info("ALGO (%s): Loaded %d active and %d monitoring trades.", 
# # #                         self.account.user.username, qs_active.count(), qs_monitor.count())
# # #         except Exception as exc:
# # #             logger.error("ALGO (%s): Could not load trades from DB: %s", self.account.user.username, exc)

# # #     def _sync_trade_counts_from_db(self) -> None:
# # #         """Synchronize daily counters from the account model into Redis."""
# # #         try:
# # #             today = datetime.now(IST).date()
# # #             self.account.refresh_from_db()

# # #             if getattr(self.account, "last_trade_date", None) != today:
# # #                 # Reset daily counters on account and Redis
# # #                 self.account.last_trade_date = today
# # #                 self.account.buy_trades_today = 0
# # #                 self.account.sell_trades_today = 0
# # #                 self.account.save(update_fields=["last_trade_date", "buy_trades_today", "sell_trades_today"])

# # #                 redis_client.delete(self.limit_reached_key)
# # #                 redis_client.set(self.daily_pnl_key, 0, ex=86400)
# # #                 redis_client.delete(self.traded_symbols_key) 
# # #                 redis_client.delete(self.monitored_symbols_key)
# # #                 logger.info("ALGO (%s): New trading day. Reset counts and daily P&L.", self.account.user.username)
# # #             else:
# # #                 # Sync realised P&L from DB into Redis
# # #                 start_of_day = IST.localize(datetime.combine(today, dt_time.min))
# # #                 closed_qs = AlgoTrade.objects.filter(account=self.account, status="CLOSED", exit_time__gte=start_of_day)
# # #                 realized_pnl = sum((t.pnl or 0.0) for t in closed_qs)
# # #                 redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
                
# # #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:BUY", self.account.buy_trades_today)
# # #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:SELL", self.account.sell_trades_today)

# # #         except Exception as exc:
# # #             logger.error("ALGO (%s): Failed to sync trade counts from DB: %s", self.account.user.username, exc)

# # #     def daily_reset(self):
# # #         today_in_india = datetime.now(IST).date()
# # #         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

# # #         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
# # #             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
# # #             try:
# # #                 keys_to_delete = [
# # #                     self.exiting_trades_key, self.monitored_symbols_key,
# # #                     self.token_expired_key,
# # #                     f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
# # #                     f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
# # #                 ]
# # #                 redis_client.delete(*keys_to_delete)
# # #                 logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
# # #             except redis.exceptions.ConnectionError as e:
# # #                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

# # #     # -------------------- Redis Helpers ---------------------
# # #     def _get_redis_set(self, key: str) -> set:
# # #         try:
# # #             values = redis_client.smembers(key) or set()
# # #             return {v.decode("utf-8") if isinstance(v, bytes) else v for v in values}
# # #         except Exception:
# # #             return set()

# # #     def _get_redis_json(self, key: str, default: Optional[Any] = None) -> Any:
# # #         try:
# # #             raw = redis_client.get(key)
# # #             return json.loads(raw) if raw else default
# # #         except Exception:
# # #             return default

# # #     # -------------------- Trade counting and limits ---------------------
# # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
# # #     def check_and_increment_trade_count(self, trade_type: str) -> bool:
# # #         """Atomically check and increment per-account per-day trade counters."""
# # #         today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# # #         max_trades = self.account.max_buy_trades_per_day if trade_type == "BUY" else self.account.max_sell_trades_per_day

# # #         lua = """
# # #         local key = KEYS[1]
# # #         local max_trades = tonumber(ARGV[1])
# # #         local count = redis.call('GET', key)
# # #         count = count and tonumber(count) or 0
# # #         if count < max_trades then
# # #             redis.call('INCR', key)
# # #             redis.call('EXPIRE', key, 86400)
# # #             return 1
# # #         end
# # #         return 0
# # #         """
# # #         try:
# # #             res = redis_client.eval(lua, 1, today_key, max_trades)
# # #             return bool(res)
# # #         except Exception as exc:
# # #             logger.error("ALGO (%s): Redis error in check_and_increment_trade_count: %s", self.account.user.username, exc)
# # #             return False

# # #     # -------------------- MARKET ORDER Helper ---------------------
# # #     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
# # #     def _place_market_order(self, symbol: str, quantity: int, transaction_type: str = "BUY") -> Dict[str, Any]:
# # #         """
# # #         Place a direct MARKET order.
# # #         """
# # #         core_kwargs = {
# # #             "tradingsymbol": symbol,
# # #             "quantity": quantity,
# # #             "transaction_type": transaction_type,
# # #             "product": self.kite.PRODUCT_MIS,
# # #             "exchange": self.kite.EXCHANGE_NSE,
# # #             "order_type": self.kite.ORDER_TYPE_MARKET,
# # #             "variety": self.kite.VARIETY_REGULAR,
# # #         }
        
# # #         logger.debug("ALGO (%s): Placing MARKET %s for %s, Qty: %d", 
# # #                      self.account.user.username, transaction_type, symbol, quantity)

# # #         resp = self.kite.place_order(**core_kwargs)
# # #         if isinstance(resp, dict) and resp.get("order_id"):
# # #             return resp
# # #         raise GeneralException("Order placement succeeded but order_id was not returned")

# # #     def _get_quantity_from_capital(self, entry_price: float, initial_sl_price: float) -> int:
# # #         """Calculates quantity based on SL distance and per-trade capital."""
# # #         capital = self.account.algotrading_capital 
# # #         risk_per_share = entry_price - initial_sl_price
# # #         if risk_per_share <= 0: return 0
        
# # #         # Default 2% risk per trade logic (can be made configurable)
# # #         MAX_RISK_PER_TRADE = capital * 0.02 
# # #         calculated_qty = math.floor(MAX_RISK_PER_TRADE / risk_per_share)
# # #         return max(1, calculated_qty)

# # #     # -------------------- Logic: 1. Process Stream -> Start Monitoring -----------------
# # #     def _process_streamed_candle(self, candle_payload: Dict[str, Any]) -> None:
# # #         """
# # #         Analyzes candles. If conditions met, registers stock for MONITORING in DB.
# # #         Does NOT place order yet. Monitoring loop handles entry via Market Order.
# # #         """
# # #         try:
# # #             symbol = candle_payload.get("symbol")
# # #             ts_str = candle_payload.get("ts")
# # #             if not symbol or not ts_str: return

# # #             # --- Stale Data Check ---
# # #             # If candle is older than 10 minutes (backlog), ignore it to prevent stale entries.
# # #             try:
# # #                 if ts_str.endswith('Z'): ts_str = ts_str[:-1] + '+00:00'
# # #                 candle_ts = datetime.fromisoformat(ts_str)
# # #                 if candle_ts.tzinfo is None: candle_ts = IST.localize(candle_ts)
# # #                 else: candle_ts = candle_ts.astimezone(IST)

# # #                 if datetime.now(IST) - candle_ts > timedelta(minutes=10):
# # #                     return 
# # #             except Exception:
# # #                 pass 

# # #             # Skip if already engaged (Monitored or Traded today)
# # #             if redis_client.sismember(self.traded_symbols_key, symbol): return

# # #             # Parse candle
# # #             candle_close = float(candle_payload.get("close", 0.0))
# # #             candle_high = float(candle_payload.get("high", 0.0))
# # #             candle_low = float(candle_payload.get("low", 0.0))
# # #             candle_volume = int(candle_payload.get("volume", 0))

# # #             # Strategy Settings from Account
# # #             setup_money_flow = getattr(self.account, 'setup_915_money_flow_threshold', MIN_BREAKOUT_MONEY_FLOW)
# # #             sl_buffer_pct = getattr(self.account, 'setup_915_sl_buffer_pct', SL_BUFFER_PCT)

# # #             # 1. Check 9:15 Setup Validity (Flag set by websocket.py)
# # #             setup_data = self._get_redis_json(f"algo:setup_valid:{symbol}")
# # #             if not setup_data: return 

# # #             reference_level = float(setup_data.get('reference_level', 0.0))
# # #             if reference_level <= 0: return

# # #             # 2. Breakout Condition: Candle Close > 9:15 High
# # #             if candle_close <= reference_level: return

# # #             # 3. Money Flow Condition
# # #             if (candle_volume * candle_close) <= setup_money_flow: return

# # #             # --- REGISTRATION ---
# # #             # Setup met. Register for monitoring.
# # #             # Trigger Price = Breakout Candle High
# # #             # SL Price = Breakout Candle Low
# # #             trigger_price = round_price_to_tick(candle_high, 0.05)
# # #             sl_price_raw = candle_low * (1.0 - sl_buffer_pct)
# # #             sl_price = round_price_to_tick(sl_price_raw, 0.05)

# # #             logger.info("ALGO (%s): Breakout Detected for %s. Monitoring for High Break (%.2f).",
# # #                         self.account.user.username, symbol, trigger_price)

# # #             with transaction.atomic():
# # #                 trade = AlgoTrade.objects.create(
# # #                     account=self.account,
# # #                     symbol=symbol,
# # #                     transaction_type="BUY",
# # #                     quantity=1, # Placeholder, recalculated at actual entry
# # #                     status="MONITORING",
# # #                     # Using water_marks to store Trigger and SL during monitoring phase
# # #                     high_water_mark=trigger_price, # Stores Trigger Price
# # #                     low_water_mark=sl_price,       # Stores Stop Loss
# # #                     strategy="9:15_SETUP_BREAKOUT"
# # #                 )
            
# # #             # Update Local & Redis state
# # #             self.monitored_trades[trade.id] = trade
# # #             redis_client.sadd(self.monitored_symbols_key, symbol)
# # #             redis_client.sadd(self.traded_symbols_key, symbol) # Mark engaged

# # #         except Exception as exc:
# # #             logger.exception("ALGO (%s): Error processing candle: %s", self.account.user.username, exc)

# # #     # -------------------- Logic: 2. Monitor & Execute Entry (MARKET ORDER) -----------------
# # #     def monitor_for_breakout_entry(self) -> None:
# # #         """
# # #         Loops through 'MONITORING' trades. Checks if LTP > Trigger.
# # #         If yes -> Places MARKET Order & Moves to PENDING_ENTRY.
# # #         """
# # #         if not self.monitored_trades: return

# # #         live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
        
# # #         # Check Global Trade Limit (Open + Closed)
# # #         # Don't trigger new entries if limit reached
# # #         try:
# # #             count_buy = int(redis_client.get(f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:BUY") or 0)
# # #             if count_buy >= self.account.max_buy_trades_per_day:
# # #                 return 
# # #         except Exception: pass

# # #         for trade_id, trade in list(self.monitored_trades.items()):
# # #             stock_data = live_ohlc.get(trade.symbol)
# # #             if not stock_data: continue

# # #             ltp = float(stock_data.get("ltp", 0.0))
# # #             trigger_price = trade.high_water_mark # Stored trigger
# # #             stop_price = trade.low_water_mark     # Stored SL

# # #             # ENTRY CONDITION: LTP crosses Trigger (High of Breakout Candle)
# # #             if ltp > trigger_price:
                
# # #                 # Check Limit Atomically before placing
# # #                 if not self.check_and_increment_trade_count("BUY"):
# # #                     logger.warning("ALGO (%s): Global Buy Limit reached. Cannot enter %s.", self.account.user.username, trade.symbol)
# # #                     self._expire_monitoring_trade(trade, "Daily Limit Reached")
# # #                     continue

# # #                 # Calculate Quantity
# # #                 qty = self._get_quantity_from_capital(trigger_price, stop_price)
# # #                 if qty <= 0: 
# # #                      self._expire_monitoring_trade(trade, "Calculated Qty 0")
# # #                      continue

# # #                 # Place MARKET Order
# # #                 try:
# # #                     logger.info("ALGO (%s): Trigger Hit for %s (LTP %.2f > %.2f). Placing MARKET Order.", 
# # #                                 self.account.user.username, trade.symbol, ltp, trigger_price)
                    
# # #                     # Execute Market Order
# # #                     order_resp = self._place_market_order(trade.symbol, qty, "BUY")
                    
# # #                     with transaction.atomic():
# # #                         db_trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # #                         db_trade.status = "PENDING_ENTRY"
# # #                         db_trade.entry_order_id = order_resp.get("order_id")
# # #                         db_trade.quantity = qty
# # #                         db_trade.save()

# # #                         # Move to Open Trades list
# # #                         self.open_trades[db_trade.id] = db_trade
# # #                         del self.monitored_trades[trade_id]
# # #                         redis_client.srem(self.monitored_symbols_key, trade.symbol)
                
# # #                 except Exception as e:
# # #                     logger.error("ALGO (%s): Entry Failed for %s: %s", self.account.user.username, trade.symbol, e)
# # #                     # Rollback counter
# # #                     self._rollback_trade_count("BUY")

# # #     def _expire_monitoring_trade(self, trade: AlgoTrade, reason: str):
# # #         try:
# # #             trade.status = "EXPIRED"
# # #             trade.save()
# # #             del self.monitored_trades[trade.id]
# # #             redis_client.srem(self.monitored_symbols_key, trade.symbol)
# # #             logger.info("ALGO (%s): Stopped monitoring %s. Reason: %s", self.account.user.username, trade.symbol, reason)
# # #         except Exception: pass

# # #     def _rollback_trade_count(self, trade_type):
# # #         try:
# # #             key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# # #             redis_client.decr(key)
# # #         except Exception: pass

# # #     # -------------------- Reconciliation loop ---------------------------
# # #     @transaction.atomic
# # #     def reconcile_trades(self) -> None:
# # #         """Reconcile PENDING_ENTRY / PENDING_EXIT trades with the broker."""
# # #         pending_trades = AlgoTrade.objects.select_for_update().filter(
# # #             account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
# # #         )

# # #         if not pending_trades.exists(): return

# # #         order_ids = [t.entry_order_id if t.status == "PENDING_ENTRY" else t.exit_order_id for t in pending_trades if (t.entry_order_id or t.exit_order_id)]
# # #         if not order_ids: return

# # #         try:
# # #             order_status_map = _get_batch_order_statuses(self.kite, order_ids)
# # #         except TokenException:
# # #             logger.critical("ALGO (%s): TOKEN EXPIRED during reconcile.", self.account.user.username)
# # #             self.is_running = False
# # #             return
# # #         except Exception: return

# # #         for trade in pending_trades:
# # #             order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
# # #             if not order_id: continue
# # #             last_order = order_status_map.get(order_id)
# # #             if not last_order: continue
# # #             status = last_order.get("status")

# # #             if trade.status == "PENDING_ENTRY":
# # #                 if status == "COMPLETE":
# # #                     filled = last_order.get("filled_quantity", 0)
# # #                     if filled > 0:
# # #                         avg_price = last_order.get("average_price")
# # #                         trade.status = "OPEN"
# # #                         trade.entry_price = avg_price
# # #                         trade.quantity = filled
                        
# # #                         # Recalculate Target based on actual entry and stored SL (low_water_mark)
# # #                         risk = avg_price - trade.low_water_mark
# # #                         rr = getattr(self.account, 'setup_915_risk_reward', RISK_REWARD_RATIO)
# # #                         trade.high_water_mark = avg_price + (rr * risk) # Store Target
# # #                         trade.save()

# # #                         self.open_trades[trade.id] = trade
# # #                         logger.info("ALGO (%s): %s OPEN @ %.2f", self.account.user.username, trade.symbol, avg_price)
# # #                     else:
# # #                         self._handle_failed_placement(trade, "BUY", "Zero Fill")

# # #                 elif status in ["REJECTED", "CANCELLED"]:
# # #                     self._handle_failed_placement(trade, "BUY", status)

# # #             elif trade.status == "PENDING_EXIT":
# # #                 if status == "COMPLETE":
# # #                     filled = last_order.get("filled_quantity", 0)
# # #                     if filled > 0:
# # #                         trade.status = "CLOSED"
# # #                         trade.exit_price = last_order.get("average_price")
# # #                         trade.exit_time = timezone.now()
# # #                         trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
# # #                         trade.save()
# # #                         redis_client.incrbyfloat(self.daily_pnl_key, trade.pnl)
# # #                         self.open_trades.pop(trade.id, None)
# # #                         redis_client.srem(self.exiting_trades_key, trade.id)
# # #                         redis_client.delete(f"exit_lock_{trade.id}")
# # #                 elif status in ["REJECTED", "CANCELLED"]:
# # #                     trade.status = "OPEN" # Revert to open to retry
# # #                     trade.save()
# # #                     redis_client.srem(self.exiting_trades_key, trade.id)
# # #                     redis_client.delete(f"exit_lock_{trade.id}")

# # #     def _handle_failed_placement(self, trade, type, reason):
# # #         logger.warning("ALGO (%s): Order Failed %s. Rolling back count.", self.account.user.username, reason)
# # #         self._rollback_trade_count(type)
# # #         if trade:
# # #             trade.status = "FAILED_ENTRY"
# # #             trade.save()
# # #             self.open_trades.pop(trade.id, None)

# # #     # -------------------- Monitoring & Risk exits -----------------------
# # #     def monitor_trades(self) -> None:
# # #         """Runs a fast pass over open trades and triggers risk-based exits."""
# # #         try:
# # #             open_trades = list(self.open_trades.values())
# # #             if not open_trades: return

# # #             live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
# # #             unrealized_pnl = 0.0
# # #             exiting_ids = self._get_redis_set(self.exiting_trades_key)

# # #             for trade in open_trades:
# # #                 if str(trade.id) in exiting_ids: continue
                
# # #                 ltp = live_ohlc.get(trade.symbol, {}).get("ltp")
# # #                 if not ltp: continue
# # #                 ltp = float(ltp)

# # #                 pnl = (ltp - trade.entry_price) * trade.quantity
# # #                 unrealized_pnl += pnl
                
# # #                 self.monitor_risk_based_exit(trade, ltp)

# # #             self._check_pnl_exit_conditions(unrealized_pnl)

# # #         except Exception as exc:
# # #             logger.error("ALGO (%s): Error in monitor_trades: %s", self.account.user.username, exc)

    
# # #     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
# # #         """Check account level net-P&L (realized + unrealized - broker charges)."""
# # #         if not self.account.pnl_exit_enabled: return

# # #         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
# # #         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
# # #         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
# # #         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

# # #         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100.0)
# # #         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100.0)

# # #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# # #             reason = (f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})")
# # #             logger.warning("ALGO (%s): P&L EXIT TRIGGERED! Reason: %s. Net P&L: %.2f", self.account.user.username, reason, net_pnl)

# # #             redis_client.sadd(self.limit_reached_key, "TOTAL")
# # #             # Force-exit all open trades
# # #             for t in list(self.open_trades.values()):
# # #                 try: self.exit_trade(t, reason)
# # #                 except Exception as exc: logger.error("ALGO (%s): Failed to force exit %s: %s", self.account.user.username, t.symbol, exc)

# # #     def monitor_risk_based_exit(self, trade: AlgoTrade, ltp: float) -> None:
# # #         try:
# # #             entry = trade.entry_price
# # #             sl = trade.low_water_mark # SL
# # #             target = trade.high_water_mark # Target

# # #             # TSL Logic
# # #             is_tsl_armed = bool(getattr(trade, "index_high_water_mark", False)) 
# # #             current_sl = getattr(trade, "index_low_water_mark", sl)

# # #             risk = entry - sl
# # #             tsl_trigger_r = getattr(self.account, 'setup_915_breakeven_trigger', TSL_TRIGGER_RATIO)
            
# # #             # Check TSL Trigger (Move to Breakeven)
# # #             if not is_tsl_armed and ltp >= (entry + (tsl_trigger_r * risk)):
# # #                 new_sl = entry
# # #                 with transaction.atomic():
# # #                     tr = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # #                     tr.index_high_water_mark = 1.0 # Flag as True
# # #                     tr.index_low_water_mark = new_sl
# # #                     tr.save()
# # #                     self.open_trades[trade.id] = tr
# # #                 logger.info("ALGO (%s): TSL Triggered for %s. Moving SL to %.2f", self.account.user.username, trade.symbol, new_sl)
# # #                 current_sl = new_sl

# # #             if ltp >= target:
# # #                 self.exit_trade(trade, "Target Hit")
# # #             elif ltp <= current_sl:
# # #                 self.exit_trade(trade, "Stop Loss Hit")

# # #         except Exception: pass

# # #     def exit_trade(self, trade: AlgoTrade, reason: str = "") -> None:
# # #         lock = f"exit_lock_{trade.id}"
# # #         if not redis_client.set(lock, "1", nx=True, ex=60): return
        
# # #         try:
# # #             redis_client.sadd(self.exiting_trades_key, trade.id)
# # #             # Execute MARKET SELL
# # #             resp = self._place_market_order(trade.symbol, trade.quantity, "SELL")
# # #             with transaction.atomic():
# # #                 t = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # #                 t.status = "PENDING_EXIT"
# # #                 t.exit_order_id = resp.get("order_id")
# # #                 t.save()
# # #             logger.info("ALGO (%s): Exiting %s (MARKET). Reason: %s", self.account.user.username, trade.symbol, reason)
# # #         except Exception:
# # #             redis_client.delete(lock)
# # #             redis_client.srem(self.exiting_trades_key, trade.id)

# # #     # -------------------- Stream consumer thread -----------------------
# # #     def _subscribe_candles_stream(self) -> None:
# # #         if not self.is_running: return
# # #         logger.info("ALGO: Starting Stream listener for %s", CANDLE_STREAM_KEY)
        
# # #         while self.is_running:
# # #             try:
# # #                 messages = redis_client.xread({CANDLE_STREAM_KEY: self.last_stream_id}, count=100, block=1000)
# # #                 if not messages: continue

# # #                 for stream_key, entries in messages:
# # #                     for msg_id, data in entries:
# # #                         self.last_stream_id = msg_id.decode() if isinstance(msg_id, bytes) else str(msg_id)
# # #                         raw = data.get(b"data") if isinstance(data, dict) else data.get("data")
# # #                         if not raw: continue
# # #                         payload = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
# # #                         self._process_streamed_candle(payload)

# # #             except Exception: time.sleep(1)

# # #     # -------------------- Public run loop --------------------------------
# # #     def run(self) -> None:
# # #         if not self.is_running: return
# # #         logger.info("ALGO: Starting trading thread for user %s", self.account.user.username)
        
# # #         # Start stream listener
# # #         threading.Thread(target=self._subscribe_candles_stream, daemon=True, name=f"algo_stream_{self.account.id}").start()

# # #         try:
# # #             while self.is_running:
# # #                 now_ts = time.time()
# # #                 self.daily_reset()
                
# # #                 if now_ts - self.last_settings_refresh_time > 60:
# # #                     self.account.refresh_from_db()
# # #                     self.last_settings_refresh_time = now_ts

# # #                 # 1. Monitor "Waiting" trades for Breakout -> Fire Market Order if hit
# # #                 self.monitor_for_breakout_entry()
                
# # #                 # 2. Monitor "Open" trades for Exit -> Fire Market Order if hit
# # #                 self.monitor_trades()

# # #                 # 3. Reconcile
# # #                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# # #                     self.reconcile_trades()
# # #                     self.last_reconcile_time = now_ts

# # #                 time.sleep(0.1)

# # #         except Exception as exc:
# # #             logger.error("ALGO CRITICAL: %s", exc)
# # #             self.is_running = False

# # # # --------------------------- Management Command ---------------------------
# # # class Command(BaseCommand):
# # #     help = "Starts the Multi-Tenant, Multi-Strategy Algotrading Engine"

# # #     def handle(self, *args, **options):
# # #         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

# # #         # Ensure instrument cache exists (options engine needs it)
# # #         if not redis_client or not redis_client.exists("nfo_instrument_cache"):
# # #             self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
# # #             try:
# # #                 from trading.websockets import cache_instruments_for_day
# # #                 cache_instruments_for_day()
# # #                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
# # #             except Exception as exc:
# # #                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {exc}"))

# # #         # Install signal handlers for graceful shutdown
# # #         def signal_handler(sig, frame):
# # #             self.stdout.write(self.style.WARNING("Shutdown signal received. Stopping threads gracefully..."))
# # #             shutdown_event.set()

# # #         signal.signal(signal.SIGINT, signal_handler)
# # #         signal.signal(signal.SIGTERM, signal_handler)

# # #         max_workers = getattr(settings, "CLIENT_POOL_MAX_WORKERS", 100)
# # #         client_check_interval = getattr(settings, "CLIENT_CHECK_INTERVAL", 60)

# # #         with ThreadPoolExecutor(max_workers=max_workers) as executor:
# # #             while not shutdown_event.is_set():
# # #                 self.stdout.write("Checking for active algo clients...")
# # #                 try:
# # #                     # -------------------- CASH legacy clients --------------------
# # #                     with master_lock:
# # #                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# # #                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
# # #                         active_account_ids = {acc.id for acc in active_accounts}

# # #                         # Stop threads that are no longer active
# # #                         for account_id, client_data in list(running_client_threads.items()):
# # #                             if account_id not in active_account_ids or not client_data["instance"].is_running:
# # #                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
# # #                                 client_data["instance"].is_running = False
# # #                                 del running_client_threads[account_id]

# # #                         clients_to_launch: List[TradingClient] = []
# # #                         for account in active_accounts:
# # #                             if account.id not in running_client_threads:
# # #                                 try:
# # #                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
# # #                                     client_instance = TradingClient(account)
# # #                                     if client_instance.is_running:
# # #                                         clients_to_launch.append(client_instance)
# # #                                     else:
# # #                                         self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
# # #                                 except Exception as exc:
# # #                                     logger.error("Failed to initialize CASH client for account %s: %s", account.id, exc, exc_info=True)

# # #                         for client_instance in clients_to_launch:
# # #                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
# # #                             future = executor.submit(client_instance.run)
# # #                             running_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # #                     # -------------------- BREAKOUT CASH (long) --------------------
# # #                     with master_breakout_cash_lock:
# # #                         potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
# # #                         active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
# # #                         active_cb_ids = {acc.id for acc in active_cb_accounts}

# # #                         for account_id, client_data in list(running_breakout_cash_threads.items()):
# # #                             if account_id not in active_cb_ids or not client_data["instance"].running:
# # #                                 self.stdout.write(f"Stopping BREAKOUT CASH thread for deactivated account {account_id}...")
# # #                                 client_data["instance"].running = False
# # #                                 del running_breakout_cash_threads[account_id]

# # #                         cb_clients_to_launch = []
# # #                         for account in active_cb_accounts:
# # #                             if account.id not in running_breakout_cash_threads:
# # #                                 try:
# # #                                     self.stdout.write(f"Initializing BREAKOUT CASH client (Long) for {account.user.username}...")
# # #                                     client_instance = CashBreakoutClient(account)
# # #                                     if getattr(client_instance, "running", False):
# # #                                         cb_clients_to_launch.append(client_instance)
# # #                                     else:
# # #                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKOUT CASH thread for {account.user.username} due to initialization issue."))
# # #                                 except Exception as exc:
# # #                                     logger.error("Failed to initialize BREAKOUT CASH client for account %s: %s", account.id, exc, exc_info=True)

# # #                         for client_instance in cb_clients_to_launch:
# # #                             self.stdout.write(f"Submitting BREAKOUT CASH thread for account {client_instance.account.id}...")
# # #                             future = executor.submit(client_instance.run)
# # #                             running_breakout_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # #                     # -------------------- BREAKDOWN CASH (short) --------------------
# # #                     with master_breakdown_cash_lock:
# # #                         potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
# # #                         active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
# # #                         active_cbd_ids = {acc.id for acc in active_cbd_accounts}

# # #                         for account_id, client_data in list(running_breakdown_cash_threads.items()):
# # #                             if account_id not in active_cbd_ids or not client_data["instance"].running:
# # #                                 self.stdout.write(f"Stopping BREAKDOWN CASH thread for deactivated account {account_id}...")
# # #                                 client_data["instance"].running = False
# # #                                 del running_breakdown_cash_threads[account_id]

# # #                         cbd_clients_to_launch = []
# # #                         for account in active_cbd_accounts:
# # #                             if account.id not in running_breakdown_cash_threads:
# # #                                 try:
# # #                                     self.stdout.write(f"Initializing BREAKDOWN CASH client (Short) for {account.user.username}...")
# # #                                     client_instance = CashBreakdownClient(account)
# # #                                     if getattr(client_instance, "running", False):
# # #                                         cbd_clients_to_launch.append(client_instance)
# # #                                     else:
# # #                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKDOWN CASH thread for {account.user.username} due to initialization issue."))
# # #                                 except Exception as exc:
# # #                                     logger.error("Failed to initialize BREAKDOWN CASH client for account %s: %s", account.id, exc, exc_info=True)

# # #                         for client_instance in cbd_clients_to_launch:
# # #                             self.stdout.write(f"Submitting BREAKDOWN CASH thread for account {client_instance.account.id}...")
# # #                             future = executor.submit(client_instance.run)
# # #                             running_breakdown_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # #                     # -------------------- RETEST clients --------------------
# # #                     with master_retest_lock:
# # #                         potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
# # #                         active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
# # #                         active_retest_ids = {acc.id for acc in active_retest_accounts}

# # #                         for account_id, client_data in list(running_retest_client_threads.items()):
# # #                             if account_id not in active_retest_ids or not client_data["instance"].is_running:
# # #                                 self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
# # #                                 client_data["instance"].is_running = False
# # #                                 del running_retest_client_threads[account_id]

# # #                         retest_clients_to_launch = []
# # #                         for account in active_retest_accounts:
# # #                             if account.id not in running_retest_client_threads:
# # #                                 try:
# # #                                     self.stdout.write(f"Initializing RETEST client for {account.user.username}...")
# # #                                     client_instance = RetestBreakoutClient(account)
# # #                                     if client_instance.is_running:
# # #                                         retest_clients_to_launch.append(client_instance)
# # #                                     else:
# # #                                         self.stdout.write(self.style.WARNING(f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
# # #                                 except Exception as exc:
# # #                                     logger.error("Failed to initialize RETEST client for account %s: %s", account.id, exc, exc_info=True)

# # #                         for client_instance in retest_clients_to_launch:
# # #                             self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
# # #                             future = executor.submit(client_instance.run)
# # #                             running_retest_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # #                     # -------------------- OPTIONS clients --------------------
# # #                     with master_option_lock:
# # #                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
# # #                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
# # #                         active_option_ids = {acc.id for acc in active_option_accounts}

# # #                         for account_id, client_data in list(running_option_client_threads.items()):
# # #                             if account_id not in active_option_ids or not client_data["instance"].is_running:
# # #                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
# # #                                 client_data["instance"].is_running = False
# # #                                 del running_option_client_threads[account_id]

# # #                         option_clients_to_launch = []
# # #                         for account in active_option_accounts:
# # #                             if account.id not in running_option_client_threads:
# # #                                 try:
# # #                                     self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
# # #                                     client_instance = OptionsTradingClient(account)
# # #                                     if client_instance.is_running:
# # #                                         option_clients_to_launch.append(client_instance)
# # #                                     else:
# # #                                         self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
# # #                                 except Exception as exc:
# # #                                     logger.error("Failed to initialize OPTIONS client for account %s: %s", account.id, exc, exc_info=True)

# # #                         for client_instance in option_clients_to_launch:
# # #                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
# # #                             future = executor.submit(client_instance.run)
# # #                             running_option_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# # #                     # Summary status
# # #                     self.stdout.write(
# # #                         f"Currently managing {len(running_client_threads)} cash (legacy), {len(running_breakout_cash_threads)} breakout cash, "
# # #                         f"{len(running_breakdown_cash_threads)} breakdown cash, {len(running_retest_client_threads)} retest, {len(running_option_client_threads)} option clients."
# # #                     )

# # #                 except Exception as exc:
# # #                     logger.error("ALGO: Error in main client management loop: %s", exc, exc_info=True)

# # #                 # Wait or exit if shutdown requested
# # #                 shutdown_event.wait(timeout=client_check_interval)

# # #             # Shutdown flow: mark all clients to stop
# # #             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))

# # #             for client_data in running_client_threads.values():
# # #                 client_data["instance"].is_running = False
# # #             for client_data in running_breakout_cash_threads.values():
# # #                 client_data["instance"].running = False
# # #             for client_data in running_breakdown_cash_threads.values():
# # #                 client_data["instance"].running = False
# # #             for client_data in running_retest_client_threads.values():
# # #                 client_data["instance"].is_running = False
# # #             for client_data in running_option_client_threads.values():
# # #                 client_data["instance"].is_running = False

# # #             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

# # """
# # Rewritten and heavily commented version of the multi-tenant, multi-strategy
# # algotrading engine entrypoint.

# # This file contains:
# # - A legacy TradingClient that consumes a Redis candle stream and executes
# #   a 9:15-9:17 Setup Breakout Strategy using INTERNAL MONITORING + MARKET ORDERS.
# # - A Django management command that starts and supervises multiple strategy
# #   clients.
# # """

# # import json
# # import logging
# # import threading
# # import time
# # import redis
# # import math
# # import pytz
# # import signal
# # from datetime import datetime, date, time as dt_time, timedelta
# # from concurrent.futures import ThreadPoolExecutor
# # from typing import Any, Dict, Optional, List

# # from django.core.management.base import BaseCommand
# # from django.db import transaction
# # from django.utils import timezone

# # # Tenacity is used for robust retry behaviour around external calls
# # from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, retry_if_not_exception_type

# # # Kite exceptions - used to avoid retrying on token expiry
# # from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# # # Import models and helpers from the project
# # from trading.models import Account, AlgoTrade
# # from trading.utils import get_redis_connection, get_kite
# # from django.conf import settings

# # # Strategy clients (other modules) - created/managed by the Command below
# # from trading.option_trading_engine import OptionsTradingClient
# # from trading.retest_breakout_engine import RetestBreakoutClient
# # from trading.cash_breakout_engine import CashBreakoutClient
# # from trading.cash_breakdown_engine import CashBreakdownClient

# # # --- Logger Setup ---
# # logger = logging.getLogger(__name__)
# # IST = pytz.timezone("Asia/Kolkata")

# # # --- Redis client (singleton for this process) ---
# # redis_client = get_redis_connection()

# # # --- Global runtime state ---
# # # Maps and locks used by the management command to track running client threads
# # running_client_threads: Dict[int, Dict[str, Any]] = {}
# # master_lock = threading.Lock()

# # running_option_client_threads: Dict[int, Dict[str, Any]] = {}
# # master_option_lock = threading.Lock()

# # running_retest_client_threads: Dict[int, Dict[str, Any]] = {}
# # master_retest_lock = threading.Lock()

# # running_breakout_cash_threads: Dict[int, Dict[str, Any]] = {}
# # master_breakout_cash_lock = threading.Lock()

# # running_breakdown_cash_threads: Dict[int, Dict[str, Any]] = {}
# # master_breakdown_cash_lock = threading.Lock()

# # # Graceful shutdown coordination event used by the main loop
# # shutdown_event = threading.Event()

# # # Market open reference used for early-session filters
# # MARKET_OPEN_TIME = dt_time(9, 15)

# # # --- Strategy constants ---
# # CANDLE_STREAM_KEY = "candle_1m"    # Redis stream name for 1-minute candles
# # MIN_BREAKOUT_MONEY_FLOW = 20000000
# # RISK_REWARD_RATIO = 2.5
# # TSL_TRIGGER_RATIO = 1.4
# # SL_BUFFER_PCT = 0.0005
# # ENTRY_OFFSET_PCT = 0.0001 # 0.01% Entry Offset

# # # Reconciliation frequency (how often we call reconcile_trades())
# # RECONCILIATION_INTERVAL_SECONDS = 3


# # # -------------------------- Helper functions -------------------------------

# # def is_trading_window_open(account: Account) -> bool:
# #     """Return True if the current IST time is within the user's trading window."""
# #     now = datetime.now(IST)
# #     if not getattr(account, "trading_start_time", None) or not getattr(account, "trading_end_time", None):
# #         return False
# #     return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5

# # @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException,)))
# # def _get_batch_order_statuses(kite, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
# #     """Fetches order statuses in a batch using kite.orders()."""
# #     if not all_pending_order_ids: return {}
# #     try:
# #         all_orders = kite.orders() 
# #         status_map = {}
# #         for order in all_orders:
# #             if order and order.get('order_id'):
# #                 status_map[str(order['order_id'])] = order
# #         return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
# #     except TokenException: raise
# #     except Exception as e: logger.error(f"ALGO: Batch order status fetch failed: {e}"); return {}

# # # -------------------------- TradingClient ---------------------------------
# # class TradingClient:
# #     """
# #     Legacy client that consumes a durable Redis candle stream and executes a
# #     9:15-9:17 Setup Breakout Strategy.
    
# #     Logic:
# #     1.  Consume Candle.
# #     2.  If Breakout Condition met (Close > 9:15 High), add to DB as 'MONITORING'.
# #     3.  Loop checks live LTP.
# #     4.  If LTP > Breakout High + Offset -> Place MARKET Order.
# #     """

# #     def __init__(self, account: Account):
# #         self.account = account
# #         self.kite = get_kite(account)  # kite instance tied to the account
# #         self.lock = threading.Lock()
# #         self.is_running = True  # main loop uses this to stop

# #         # In-memory state caches
# #         # open_trades: Active positions (OPEN, PENDING_ENTRY/EXIT)
# #         self.open_trades: Dict[int, AlgoTrade] = {}
# #         # monitored_trades: Stocks waiting for Trigger (Status=MONITORING)
# #         self.monitored_trades: Dict[int, AlgoTrade] = {}

# #         # Keys (namespaced by account id and date) used in Redis
# #         today = datetime.now(IST).date()
# #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# #         self.monitored_symbols_key = f"monitored_symbols:{self.account.id}" 
# #         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today}" 
# #         self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{today}"
# #         self.token_expired_key = f"token_expired:{self.account.id}"
# #         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today.isoformat()}"

# #         # streaming state (last processed stream id) for XREAD continuation
# #         self.last_stream_id = "0"

# #         # last refresh timestamps
# #         self.last_settings_refresh_time = time.time()
# #         self.last_reconcile_time = time.time()

# #         # Validate external dependencies
# #         if not redis_client:
# #             logger.error("ALGO (%s): Redis client unavailable. Disabling thread.", self.account.user.username)
# #             self.is_running = False
# #             return

# #         # Load persisted state
# #         self._load_trades_from_db()
# #         self._sync_trade_counts_from_db()

# #     # -------------------- Database sync helpers -------------------------
# #     def _load_trades_from_db(self) -> None:
# #         """Load currently active trades (OPEN/PENDING/MONITORING) from the DB into memory."""
# #         try:
# #             # Load Active Positions
# #             qs_active = AlgoTrade.objects.filter(
# #                 account=self.account, 
# #                 status__in=["OPEN", "PENDING_ENTRY", "PENDING_EXIT"]
# #             )
# #             for t in qs_active:
# #                 self.open_trades[t.id] = t

# #             # Load Monitoring Trades (Waiting for trigger)
# #             qs_monitor = AlgoTrade.objects.filter(
# #                 account=self.account,
# #                 status="MONITORING"
# #             )
# #             for t in qs_monitor:
# #                 self.monitored_trades[t.id] = t
# #                 redis_client.sadd(self.monitored_symbols_key, t.symbol)
# #                 # Mark as engaged so we don't re-register the same stock for monitoring
# #                 redis_client.sadd(self.traded_symbols_key, t.symbol) 

# #             logger.info("ALGO (%s): Loaded %d active and %d monitoring trades.", 
# #                         self.account.user.username, qs_active.count(), qs_monitor.count())
# #         except Exception as exc:
# #             logger.error("ALGO (%s): Could not load trades from DB: %s", self.account.user.username, exc)

# #     def _sync_trade_counts_from_db(self) -> None:
# #         """Synchronize daily counters from the account model into Redis."""
# #         try:
# #             today = datetime.now(IST).date()
# #             self.account.refresh_from_db()

# #             if getattr(self.account, "last_trade_date", None) != today:
# #                 # Reset daily counters on account and Redis
# #                 self.account.last_trade_date = today
# #                 self.account.buy_trades_today = 0
# #                 self.account.sell_trades_today = 0
# #                 self.account.save(update_fields=["last_trade_date", "buy_trades_today", "sell_trades_today"])

# #                 redis_client.delete(self.limit_reached_key)
# #                 redis_client.set(self.daily_pnl_key, 0, ex=86400)
# #                 redis_client.delete(self.traded_symbols_key) 
# #                 redis_client.delete(self.monitored_symbols_key)
# #                 logger.info("ALGO (%s): New trading day. Reset counts and daily P&L.", self.account.user.username)
# #             else:
# #                 # Sync realised P&L from DB into Redis
# #                 start_of_day = IST.localize(datetime.combine(today, dt_time.min))
# #                 closed_qs = AlgoTrade.objects.filter(account=self.account, status="CLOSED", exit_time__gte=start_of_day)
# #                 realized_pnl = sum((t.pnl or 0.0) for t in closed_qs)
# #                 redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
                
# #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:BUY", self.account.buy_trades_today)
# #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:SELL", self.account.sell_trades_today)

# #         except Exception as exc:
# #             logger.error("ALGO (%s): Failed to sync trade counts from DB: %s", self.account.user.username, exc)

# #     def daily_reset(self):
# #         today_in_india = datetime.now(IST).date()
# #         reset_flag_key = f"daily_reset_flag:{self.account.id}:{today_in_india}"

# #         if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
# #             logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
# #             try:
# #                 keys_to_delete = [
# #                     self.exiting_trades_key, self.monitored_symbols_key,
# #                     self.token_expired_key,
# #                     f"traded_symbols:{self.account.id}:{today_in_india - timedelta(days=1)}",
# #                     f"trade_limit_reached:{self.account.id}:{today_in_india - timedelta(days=1)}"
# #                 ]
# #                 redis_client.delete(*keys_to_delete)
# #                 logger.info(f"ALGO ({self.account.user.username}): Daily Redis reset complete.")
# #             except redis.exceptions.ConnectionError as e:
# #                 logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

# #     # -------------------- Redis Helpers ---------------------
# #     def _get_redis_set(self, key: str) -> set:
# #         try:
# #             values = redis_client.smembers(key) or set()
# #             return {v.decode("utf-8") if isinstance(v, bytes) else v for v in values}
# #         except Exception:
# #             return set()

# #     def _get_redis_json(self, key: str, default: Optional[Any] = None) -> Any:
# #         try:
# #             raw = redis_client.get(key)
# #             return json.loads(raw) if raw else default
# #         except Exception:
# #             return default

# #     # -------------------- Trade counting and limits ---------------------
# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
# #     def check_and_increment_trade_count(self, trade_type: str) -> bool:
# #         """Atomically check and increment per-account per-day trade counters."""
# #         today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# #         max_trades = self.account.max_buy_trades_per_day if trade_type == "BUY" else self.account.max_sell_trades_per_day

# #         lua = """
# #         local key = KEYS[1]
# #         local max_trades = tonumber(ARGV[1])
# #         local count = redis.call('GET', key)
# #         count = count and tonumber(count) or 0
# #         if count < max_trades then
# #             redis.call('INCR', key)
# #             redis.call('EXPIRE', key, 86400)
# #             return 1
# #         end
# #         return 0
# #         """
# #         try:
# #             res = redis_client.eval(lua, 1, today_key, max_trades)
# #             return bool(res)
# #         except Exception as exc:
# #             logger.error("ALGO (%s): Redis error in check_and_increment_trade_count: %s", self.account.user.username, exc)
# #             return False

# #     # -------------------- MARKET ORDER Helper ---------------------
# #     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
# #     def _place_market_order(self, symbol: str, quantity: int, transaction_type: str = "BUY") -> Dict[str, Any]:
# #         """Place a direct MARKET order."""
# #         core_kwargs = {
# #             "tradingsymbol": symbol,
# #             "quantity": quantity,
# #             "transaction_type": transaction_type,
# #             "product": self.kite.PRODUCT_MIS,
# #             "exchange": self.kite.EXCHANGE_NSE,
# #             "order_type": self.kite.ORDER_TYPE_MARKET,
# #             "variety": self.kite.VARIETY_REGULAR,
# #         }
        
# #         logger.debug("ALGO (%s): Placing MARKET %s for %s, Qty: %d", 
# #                      self.account.user.username, transaction_type, symbol, quantity)

# #         resp = self.kite.place_order(**core_kwargs)
# #         if isinstance(resp, dict) and resp.get("order_id"):
# #             return resp
# #         raise GeneralException("Order placement succeeded but order_id was not returned")

# #     def _get_quantity_from_capital(self, entry_price: float, initial_sl_price: float) -> int:
# #         """Calculates quantity based on SL distance and per-trade capital."""
# #         capital = self.account.algotrading_capital 
# #         risk_per_share = entry_price - initial_sl_price
# #         if risk_per_share <= 0: return 0
        
# #         # Default 2% risk per trade logic (can be made configurable)
# #         MAX_RISK_PER_TRADE = capital
# #         calculated_qty = math.floor(MAX_RISK_PER_TRADE / risk_per_share)
# #         return max(1, calculated_qty)

# #     # -------------------- Logic: 1. Process Stream -> Start Monitoring -----------------
# #     def _process_streamed_candle(self, candle_payload: Dict[str, Any]) -> None:
# #         """
# #         Analyzes candles. If conditions met, registers stock for MONITORING in DB.
# #         Does NOT place order yet. Monitoring loop handles entry via Market Order.
# #         """
# #         try:
# #             symbol = candle_payload.get("symbol")
# #             ts_str = candle_payload.get("ts")
# #             if not symbol or not ts_str: return

# #             # --- Stale Data Check ---
# #             # If candle is older than 10 minutes (backlog), ignore it to prevent stale entries.
# #             try:
# #                 if ts_str.endswith('Z'): ts_str = ts_str[:-1] + '+00:00'
# #                 candle_ts = datetime.fromisoformat(ts_str)
# #                 if candle_ts.tzinfo is None: candle_ts = IST.localize(candle_ts)
# #                 else: candle_ts = candle_ts.astimezone(IST)

# #                 if datetime.now(IST) - candle_ts > timedelta(minutes=10):
# #                     return 
# #             except Exception:
# #                 pass 

# #             # Skip if already engaged (Monitored or Traded today)
# #             if redis_client.sismember(self.traded_symbols_key, symbol): return

# #             # Parse candle
# #             candle_close = float(candle_payload.get("close", 0.0))
# #             candle_high = float(candle_payload.get("high", 0.0))
# #             candle_low = float(candle_payload.get("low", 0.0))
# #             candle_volume = int(candle_payload.get("volume", 0))

# #             # Strategy Settings from Account
# #             # setup_money_flow = getattr(self.account, 'setup_915_money_flow_threshold', MIN_BREAKOUT_MONEY_FLOW)
# #             setup_money_flow = 20000000  # Hardcoded as per recent edit
# #             # sl_buffer_pct = getattr(self.account, 'setup_915_sl_buffer_pct', SL_BUFFER_PCT)
# #             sl_buffer_pct = 0.0005  # Hardcoded as per recent edit

# #             # 1. Check 9:15 Setup Validity (Flag set by websocket.py)
# #             setup_data = self._get_redis_json(f"algo:setup_valid:{symbol}")
# #             if not setup_data: return 

# #             reference_level = float(setup_data.get('reference_level', 0.0))
# #             if reference_level <= 0: return

# #             # 2. Breakout Condition: Candle Close > 9:15 High
# #             if candle_close <= reference_level: return

# #             # 3. Money Flow Condition
# #             if (candle_volume * candle_close) <= setup_money_flow: return

# #             # --- REGISTRATION ---
# #             # Setup met. Register for monitoring.
            
# #             # Calculate Trigger with Offset using plain float calculation
# #             # Trigger = Breakout High + 0.01%
# #             trigger_price = round(candle_high * (1.0 + ENTRY_OFFSET_PCT), 2)
# #             sl_price = round(candle_low * (1.0 - sl_buffer_pct), 2)

# #             logger.info("ALGO (%s): Breakout Detected for %s. Monitoring for High Break (%.2f).",
# #                         self.account.user.username, symbol, trigger_price)

# #             with transaction.atomic():
# #                 trade = AlgoTrade.objects.create(
# #                     account=self.account,
# #                     symbol=symbol,
# #                     transaction_type="BUY",
# #                     quantity=1, # Placeholder, recalculated at actual entry
# #                     status="MONITORING",
# #                     # Using water_marks to store Trigger and SL during monitoring phase
# #                     high_water_mark=trigger_price, # Stores Trigger Price
# #                     low_water_mark=sl_price,       # Stores Stop Loss
# #                     strategy="9:15_SETUP_BREAKOUT"
# #                 )
            
# #             # Update Local & Redis state
# #             self.monitored_trades[trade.id] = trade
# #             redis_client.sadd(self.monitored_symbols_key, symbol)
# #             redis_client.sadd(self.traded_symbols_key, symbol) # Mark engaged

# #         except Exception as exc:
# #             logger.exception("ALGO (%s): Error processing candle: %s", self.account.user.username, exc)

# #     # -------------------- Logic: 2. Monitor & Execute Entry (MARKET ORDER) -----------------
# #     def monitor_for_breakout_entry(self) -> None:
# #         """
# #         Loops through 'MONITORING' trades. Checks if LTP > Trigger.
# #         If yes -> Places MARKET Order & Moves to PENDING_ENTRY.
# #         """
# #         if not self.monitored_trades: return

# #         live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
        
# #         # Check Global Trade Limit (Open + Closed)
# #         # Don't trigger new entries if limit reached
# #         try:
# #             count_buy = int(redis_client.get(f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:BUY") or 0)
# #             if count_buy >= self.account.max_buy_trades_per_day:
# #                 return 
# #         except Exception: pass

# #         for trade_id, trade in list(self.monitored_trades.items()):
# #             stock_data = live_ohlc.get(trade.symbol)
# #             if not stock_data: continue

# #             ltp = float(stock_data.get("ltp", 0.0))
# #             trigger_price = trade.high_water_mark # Stored trigger (Includes offset)
# #             stop_price = trade.low_water_mark     # Stored SL

# #             # ENTRY CONDITION: LTP crosses Trigger (High + Offset)
# #             if ltp > trigger_price:
                
# #                 # Check Limit Atomically before placing
# #                 if not self.check_and_increment_trade_count("BUY"):
# #                     logger.warning("ALGO (%s): Global Buy Limit reached. Cannot enter %s.", self.account.user.username, trade.symbol)
# #                     self._expire_monitoring_trade(trade, "Daily Limit Reached")
# #                     continue

# #                 # Calculate Quantity
# #                 qty = self._get_quantity_from_capital(trigger_price, stop_price)
# #                 if qty <= 0: 
# #                      self._expire_monitoring_trade(trade, "Calculated Qty 0")
# #                      continue

# #                 # Place MARKET Order
# #                 try:
# #                     logger.info("ALGO (%s): Trigger Hit for %s (LTP %.2f > %.2f). Placing MARKET Order.", 
# #                                 self.account.user.username, trade.symbol, ltp, trigger_price)
                    
# #                     # Execute Market Order
# #                     order_resp = self._place_market_order(trade.symbol, qty, "BUY")
                    
# #                     with transaction.atomic():
# #                         db_trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# #                         db_trade.status = "PENDING_ENTRY"
# #                         db_trade.entry_order_id = order_resp.get("order_id")
# #                         db_trade.quantity = qty
# #                         db_trade.save()

# #                         # Move to Open Trades list
# #                         self.open_trades[db_trade.id] = db_trade
# #                         del self.monitored_trades[trade_id]
# #                         redis_client.srem(self.monitored_symbols_key, trade.symbol)
                
# #                 except Exception as e:
# #                     logger.error("ALGO (%s): Entry Failed for %s: %s", self.account.user.username, trade.symbol, e)
# #                     # Rollback counter
# #                     self._rollback_trade_count("BUY")

# #     def _expire_monitoring_trade(self, trade: AlgoTrade, reason: str):
# #         try:
# #             trade.status = "EXPIRED"
# #             trade.save()
# #             del self.monitored_trades[trade.id]
# #             redis_client.srem(self.monitored_symbols_key, trade.symbol)
# #             logger.info("ALGO (%s): Stopped monitoring %s. Reason: %s", self.account.user.username, trade.symbol, reason)
# #         except Exception: pass

# #     def _rollback_trade_count(self, trade_type):
# #         try:
# #             key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# #             redis_client.decr(key)
# #         except Exception: pass

# #     # -------------------- Reconciliation loop ---------------------------
# #     @transaction.atomic
# #     def reconcile_trades(self) -> None:
# #         """Reconcile PENDING_ENTRY / PENDING_EXIT trades with the broker."""
# #         pending_trades = AlgoTrade.objects.select_for_update().filter(
# #             account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
# #         )

# #         if not pending_trades.exists(): return

# #         order_ids = [t.entry_order_id if t.status == "PENDING_ENTRY" else t.exit_order_id for t in pending_trades if (t.entry_order_id or t.exit_order_id)]
# #         if not order_ids: return

# #         try:
# #             order_status_map = _get_batch_order_statuses(self.kite, order_ids)
# #         except TokenException:
# #             logger.critical("ALGO (%s): TOKEN EXPIRED during reconcile.", self.account.user.username)
# #             self.is_running = False
# #             return
# #         except Exception: return

# #         for trade in pending_trades:
# #             order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
# #             if not order_id: continue
# #             last_order = order_status_map.get(order_id)
# #             if not last_order: continue
# #             status = last_order.get("status")

# #             if trade.status == "PENDING_ENTRY":
# #                 if status == "COMPLETE":
# #                     filled = last_order.get("filled_quantity", 0)
# #                     if filled > 0:
# #                         avg_price = last_order.get("average_price")
# #                         trade.status = "OPEN"
# #                         trade.entry_price = avg_price
# #                         trade.quantity = filled
                        
# #                         # Recalculate Target based on actual entry and stored SL (low_water_mark)
# #                         risk = avg_price - trade.low_water_mark
# #                         # rr = getattr(self.account, 'setup_915_risk_reward', RISK_REWARD_RATIO)
# #                         rr = RISK_REWARD_RATIO  # Hardcoded as per recent edit
# #                         trade.high_water_mark = avg_price + (rr * risk) # Store Target
# #                         trade.save()

# #                         self.open_trades[trade.id] = trade
# #                         logger.info("ALGO (%s): %s OPEN @ %.2f", self.account.user.username, trade.symbol, avg_price)
# #                     else:
# #                         self._handle_failed_placement(trade, "BUY", "Zero Fill")

# #                 elif status in ["REJECTED", "CANCELLED"]:
# #                     self._handle_failed_placement(trade, "BUY", status)

# #             elif trade.status == "PENDING_EXIT":
# #                 if status == "COMPLETE":
# #                     filled = last_order.get("filled_quantity", 0)
# #                     if filled > 0:
# #                         trade.status = "CLOSED"
# #                         trade.exit_price = last_order.get("average_price")
# #                         trade.exit_time = timezone.now()
# #                         trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
# #                         trade.save()
# #                         redis_client.incrbyfloat(self.daily_pnl_key, trade.pnl)
# #                         self.open_trades.pop(trade.id, None)
# #                         redis_client.srem(self.exiting_trades_key, trade.id)
# #                         redis_client.delete(f"exit_lock_{trade.id}")
# #                 elif status in ["REJECTED", "CANCELLED"]:
# #                     trade.status = "OPEN" # Revert to open to retry
# #                     trade.save()
# #                     redis_client.srem(self.exiting_trades_key, trade.id)
# #                     redis_client.delete(f"exit_lock_{trade.id}")

# #     def _handle_failed_placement(self, trade, type, reason):
# #         logger.warning("ALGO (%s): Order Failed %s. Rolling back count.", self.account.user.username, reason)
# #         self._rollback_trade_count(type)
# #         if trade:
# #             trade.status = "FAILED_ENTRY"
# #             trade.save()
# #             self.open_trades.pop(trade.id, None)

# #     # -------------------- Monitoring & Risk exits -----------------------
# #     def monitor_trades(self) -> None:
# #         """Runs a fast pass over open trades and triggers risk-based exits."""
# #         try:
# #             open_trades = list(self.open_trades.values())
# #             if not open_trades: return

# #             live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
# #             unrealized_pnl = 0.0
# #             exiting_ids = self._get_redis_set(self.exiting_trades_key)

# #             for trade in open_trades:
# #                 if str(trade.id) in exiting_ids: continue
                
# #                 ltp = live_ohlc.get(trade.symbol, {}).get("ltp")
# #                 if not ltp: continue
# #                 ltp = float(ltp)

# #                 pnl = (ltp - trade.entry_price) * trade.quantity
# #                 unrealized_pnl += pnl
                
# #                 self.monitor_risk_based_exit(trade, ltp)

# #             self._check_pnl_exit_conditions(unrealized_pnl)

# #         except Exception as exc:
# #             logger.error("ALGO (%s): Error in monitor_trades: %s", self.account.user.username, exc)

# #     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
# #         """Check account level net-P&L (realized + unrealized - broker charges)."""
# #         if not self.account.pnl_exit_enabled: return

# #         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
# #         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
# #         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
# #         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

# #         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100.0)
# #         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100.0)

# #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# #             reason = (f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})")
# #             logger.warning("ALGO (%s): P&L EXIT TRIGGERED! Reason: %s. Net P&L: %.2f", self.account.user.username, reason, net_pnl)

# #             redis_client.sadd(self.limit_reached_key, "TOTAL")
# #             # Force-exit all open trades
# #             for t in list(self.open_trades.values()):
# #                 try: self.exit_trade(t, reason)
# #                 except Exception as exc: logger.error("ALGO (%s): Failed to force exit %s: %s", self.account.user.username, t.symbol, exc)

# #     def monitor_risk_based_exit(self, trade: AlgoTrade, ltp: float) -> None:
# #         try:
# #             entry = trade.entry_price
# #             sl = trade.low_water_mark # SL
# #             target = trade.high_water_mark # Target

# #             # TSL Logic
# #             is_tsl_armed = bool(getattr(trade, "index_high_water_mark", False)) 
# #             current_sl = getattr(trade, "index_low_water_mark", sl)

# #             risk = entry - sl
# #             # tsl_trigger_r = getattr(self.account, 'setup_915_breakeven_trigger', TSL_TRIGGER_RATIO)
# #             tsl_trigger_r = TSL_TRIGGER_RATIO
            
# #             # Check TSL Trigger (Move to Breakeven)
# #             if not is_tsl_armed and ltp >= (entry + (tsl_trigger_r * risk)):
# #                 new_sl = entry
# #                 with transaction.atomic():
# #                     tr = AlgoTrade.objects.select_for_update().get(id=trade.id)
# #                     tr.index_high_water_mark = 1.0 # Flag as True
# #                     tr.index_low_water_mark = new_sl
# #                     tr.save()
# #                     self.open_trades[trade.id] = tr
# #                 logger.info("ALGO (%s): TSL Triggered for %s. Moving SL to %.2f", self.account.user.username, trade.symbol, new_sl)
# #                 current_sl = new_sl

# #             if ltp >= target:
# #                 self.exit_trade(trade, "Target Hit")
# #             elif ltp <= current_sl:
# #                 self.exit_trade(trade, "Stop Loss Hit")

# #         except Exception: pass

# #     def exit_trade(self, trade: AlgoTrade, reason: str = "") -> None:
# #         lock = f"exit_lock_{trade.id}"
# #         if not redis_client.set(lock, "1", nx=True, ex=60): return
        
# #         try:
# #             redis_client.sadd(self.exiting_trades_key, trade.id)
# #             # Execute MARKET SELL
# #             resp = self._place_market_order(trade.symbol, trade.quantity, "SELL")
# #             with transaction.atomic():
# #                 t = AlgoTrade.objects.select_for_update().get(id=trade.id)
# #                 t.status = "PENDING_EXIT"
# #                 t.exit_order_id = resp.get("order_id")
# #                 t.save()
# #             logger.info("ALGO (%s): Exiting %s (MARKET). Reason: %s", self.account.user.username, trade.symbol, reason)
# #         except Exception:
# #             redis_client.delete(lock)
# #             redis_client.srem(self.exiting_trades_key, trade.id)

# #     # -------------------- Stream consumer thread -----------------------
# #     def _subscribe_candles_stream(self) -> None:
# #         if not self.is_running: return
# #         logger.info("ALGO: Starting Stream listener for %s", CANDLE_STREAM_KEY)
        
# #         while self.is_running:
# #             try:
# #                 messages = redis_client.xread({CANDLE_STREAM_KEY: self.last_stream_id}, count=100, block=1000)
# #                 if not messages: continue

# #                 for stream_key, entries in messages:
# #                     for msg_id, data in entries:
# #                         self.last_stream_id = msg_id.decode() if isinstance(msg_id, bytes) else str(msg_id)
# #                         raw = data.get(b"data") if isinstance(data, dict) else data.get("data")
# #                         if not raw: continue
# #                         payload = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
# #                         self._process_streamed_candle(payload)

# #             except Exception: time.sleep(1)

# #     # -------------------- Public run loop --------------------------------
# #     def run(self) -> None:
# #         if not self.is_running: return
# #         logger.info("ALGO: Starting trading thread for user %s", self.account.user.username)
        
# #         # Start stream listener
# #         threading.Thread(target=self._subscribe_candles_stream, daemon=True, name=f"algo_stream_{self.account.id}").start()

# #         try:
# #             while self.is_running:
# #                 now_ts = time.time()
# #                 self.daily_reset()
                
# #                 if now_ts - self.last_settings_refresh_time > 60:
# #                     self.account.refresh_from_db()
# #                     self.last_settings_refresh_time = now_ts

# #                 # 1. Monitor "Waiting" trades for Breakout -> Fire Market Order if hit
# #                 self.monitor_for_breakout_entry()
                
# #                 # 2. Monitor "Open" trades for Exit -> Fire Market Order if hit
# #                 self.monitor_trades()

# #                 # 3. Reconcile
# #                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# #                     self.reconcile_trades()
# #                     self.last_reconcile_time = now_ts

# #                 time.sleep(0.1)

# #         except Exception as exc:
# #             logger.error("ALGO CRITICAL: %s", exc)
# #             self.is_running = False

# # # --------------------------- Management Command ---------------------------
# # class Command(BaseCommand):
# #     help = "Starts the Multi-Tenant, Multi-Strategy Algotrading Engine"

# #     def handle(self, *args, **options):
# #         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

# #         # Ensure instrument cache exists (options engine needs it)
# #         if not redis_client or not redis_client.exists("nfo_instrument_cache"):
# #             self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
# #             try:
# #                 from trading.websockets import cache_instruments_for_day
# #                 cache_instruments_for_day()
# #                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
# #             except Exception as exc:
# #                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {exc}"))

# #         # Install signal handlers for graceful shutdown
# #         def signal_handler(sig, frame):
# #             self.stdout.write(self.style.WARNING("Shutdown signal received. Stopping threads gracefully..."))
# #             shutdown_event.set()

# #         signal.signal(signal.SIGINT, signal_handler)
# #         signal.signal(signal.SIGTERM, signal_handler)

# #         max_workers = getattr(settings, "CLIENT_POOL_MAX_WORKERS", 100)
# #         client_check_interval = getattr(settings, "CLIENT_CHECK_INTERVAL", 60)

# #         with ThreadPoolExecutor(max_workers=max_workers) as executor:
# #             while not shutdown_event.is_set():
# #                 self.stdout.write("Checking for active algo clients...")
# #                 try:
# #                     # -------------------- CASH legacy clients --------------------
# #                     with master_lock:
# #                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# #                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_account_ids = {acc.id for acc in active_accounts}

# #                         # Stop threads that are no longer active
# #                         for account_id, client_data in list(running_client_threads.items()):
# #                             if account_id not in active_account_ids or not client_data["instance"].is_running:
# #                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
# #                                 client_data["instance"].is_running = False
# #                                 del running_client_threads[account_id]

# #                         clients_to_launch: List[TradingClient] = []
# #                         for account in active_accounts:
# #                             if account.id not in running_client_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
# #                                     client_instance = TradingClient(account)
# #                                     if client_instance.is_running:
# #                                         clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as exc:
# #                                     logger.error("Failed to initialize CASH client for account %s: %s", account.id, exc, exc_info=True)

# #                         for client_instance in clients_to_launch:
# #                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# #                     # -------------------- BREAKOUT CASH (long) --------------------
# #                     with master_breakout_cash_lock:
# #                         potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
# #                         active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_cb_ids = {acc.id for acc in active_cb_accounts}

# #                         for account_id, client_data in list(running_breakout_cash_threads.items()):
# #                             if account_id not in active_cb_ids or not client_data["instance"].running:
# #                                 self.stdout.write(f"Stopping BREAKOUT CASH thread for deactivated account {account_id}...")
# #                                 client_data["instance"].running = False
# #                                 del running_breakout_cash_threads[account_id]

# #                         cb_clients_to_launch = []
# #                         for account in active_cb_accounts:
# #                             if account.id not in running_breakout_cash_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing BREAKOUT CASH client (Long) for {account.user.username}...")
# #                                     client_instance = CashBreakoutClient(account)
# #                                     if getattr(client_instance, "running", False):
# #                                         cb_clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKOUT CASH thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as exc:
# #                                     logger.error("Failed to initialize BREAKOUT CASH client for account %s: %s", account.id, exc, exc_info=True)

# #                         for client_instance in cb_clients_to_launch:
# #                             self.stdout.write(f"Submitting BREAKOUT CASH thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_breakout_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# #                     # -------------------- BREAKDOWN CASH (short) --------------------
# #                     with master_breakdown_cash_lock:
# #                         potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
# #                         active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_cbd_ids = {acc.id for acc in active_cbd_accounts}

# #                         for account_id, client_data in list(running_breakdown_cash_threads.items()):
# #                             if account_id not in active_cbd_ids or not client_data["instance"].running:
# #                                 self.stdout.write(f"Stopping BREAKDOWN CASH thread for deactivated account {account_id}...")
# #                                 client_data["instance"].running = False
# #                                 del running_breakdown_cash_threads[account_id]

# #                         cbd_clients_to_launch = []
# #                         for account in active_cbd_accounts:
# #                             if account.id not in running_breakdown_cash_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing BREAKDOWN CASH client (Short) for {account.user.username}...")
# #                                     client_instance = CashBreakdownClient(account)
# #                                     if getattr(client_instance, "running", False):
# #                                         cbd_clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKDOWN CASH thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as exc:
# #                                     logger.error("Failed to initialize BREAKDOWN CASH client for account %s: %s", account.id, exc, exc_info=True)

# #                         for client_instance in cbd_clients_to_launch:
# #                             self.stdout.write(f"Submitting BREAKDOWN CASH thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_breakdown_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# #                     # -------------------- RETEST clients --------------------
# #                     with master_retest_lock:
# #                         potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
# #                         active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_retest_ids = {acc.id for acc in active_retest_accounts}

# #                         for account_id, client_data in list(running_retest_client_threads.items()):
# #                             if account_id not in active_retest_ids or not client_data["instance"].is_running:
# #                                 self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
# #                                 client_data["instance"].is_running = False
# #                                 del running_retest_client_threads[account_id]

# #                         retest_clients_to_launch = []
# #                         for account in active_retest_accounts:
# #                             if account.id not in running_retest_client_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing RETEST client for {account.user.username}...")
# #                                     client_instance = RetestBreakoutClient(account)
# #                                     if client_instance.is_running:
# #                                         retest_clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as exc:
# #                                     logger.error("Failed to initialize RETEST client for account %s: %s", account.id, exc, exc_info=True)

# #                         for client_instance in retest_clients_to_launch:
# #                             self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_retest_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# #                     # -------------------- OPTIONS clients --------------------
# #                     with master_option_lock:
# #                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
# #                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
# #                         active_option_ids = {acc.id for acc in active_option_accounts}

# #                         for account_id, client_data in list(running_option_client_threads.items()):
# #                             if account_id not in active_option_ids or not client_data["instance"].is_running:
# #                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
# #                                 client_data["instance"].is_running = False
# #                                 del running_option_client_threads[account_id]

# #                         option_clients_to_launch = []
# #                         for account in active_option_accounts:
# #                             if account.id not in running_option_client_threads:
# #                                 try:
# #                                     self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
# #                                     client_instance = OptionsTradingClient(account)
# #                                     if client_instance.is_running:
# #                                         option_clients_to_launch.append(client_instance)
# #                                     else:
# #                                         self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
# #                                 except Exception as exc:
# #                                     logger.error("Failed to initialize OPTIONS client for account %s: %s", account.id, exc, exc_info=True)

# #                         for client_instance in option_clients_to_launch:
# #                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
# #                             future = executor.submit(client_instance.run)
# #                             running_option_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

# #                     # Summary status
# #                     self.stdout.write(
# #                         f"Currently managing {len(running_client_threads)} cash (legacy), {len(running_breakout_cash_threads)} breakout cash, "
# #                         f"{len(running_breakdown_cash_threads)} breakdown cash, {len(running_retest_client_threads)} retest, {len(running_option_client_threads)} option clients."
# #                     )

# #                 except Exception as exc:
# #                     logger.error("ALGO: Error in main client management loop: %s", exc, exc_info=True)

# #                 # Wait or exit if shutdown requested
# #                 shutdown_event.wait(timeout=client_check_interval)

# #             # Shutdown flow: mark all clients to stop
# #             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))

# #             for client_data in running_client_threads.values():
# #                 client_data["instance"].is_running = False
# #             for client_data in running_breakout_cash_threads.values():
# #                 client_data["instance"].running = False
# #             for client_data in running_breakdown_cash_threads.values():
# #                 client_data["instance"].running = False
# #             for client_data in running_retest_client_threads.values():
# #                 client_data["instance"].is_running = False
# #             for client_data in running_option_client_threads.values():
# #                 client_data["instance"].is_running = False

# #             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))

# """
# RACE-CONDITION PROOF TRADING ENGINE (FINAL INTEGRATED VERSION)

# Strategy: 9:15 Breakout with Candle Confirmation.
# Architecture: Memory-First Monitoring + Redis Limit Authority.

# Logic Flow:
# 1.  Ingest Candle -> Check if 9:15 Setup Exists in Redis.
# 2.  If Yes -> Add to In-Memory Monitor (Status: WAITING_FOR_CANDLE_CLOSE).
# 3.  Wait for a 1-min candle to CLOSE > 9:15 High.
# 4.  If Confirmed -> Update Trigger to Breakout Candle High (Status: WAITING_FOR_ENTRY).
# 5.  Check LTP > Trigger -> Atomic Redis Limit Check.
# 6.  If Limit OK -> Create DB Record (INITIALIZING) -> Place Order -> Update DB (PENDING).
# """

# import json
# import logging
# import threading
# import time
# import redis
# import math
# import pytz
# import signal
# from datetime import datetime, date, time as dt_time, timedelta
# from concurrent.futures import ThreadPoolExecutor
# from typing import Any, Dict, Optional, List, Union

# from django.core.management.base import BaseCommand
# from django.db import transaction
# from django.utils import timezone
# from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, retry_if_not_exception_type
# from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# from trading.models import Account, AlgoTrade
# from trading.utils import get_redis_connection, get_kite
# from django.conf import settings

# # Strategy clients
# from trading.option_trading_engine import OptionsTradingClient
# from trading.retest_breakout_engine import RetestBreakoutClient
# from trading.cash_breakout_engine import CashBreakoutClient
# from trading.cash_breakdown_engine import CashBreakdownClient

# logger = logging.getLogger(__name__)
# IST = pytz.timezone("Asia/Kolkata")
# redis_client = get_redis_connection()

# # --- Global Thread Management ---
# running_client_threads: Dict[int, Dict[str, Any]] = {}
# master_lock = threading.Lock()

# # Sub-strategy tracking
# running_option_client_threads = {}
# master_option_lock = threading.Lock()
# running_retest_client_threads = {}
# master_retest_lock = threading.Lock()
# running_breakout_cash_threads = {}
# master_breakout_cash_lock = threading.Lock()
# running_breakdown_cash_threads = {}
# master_breakdown_cash_lock = threading.Lock()

# shutdown_event = threading.Event()

# # Strategy Constants
# CANDLE_STREAM_KEY = "candle_1m"
# RISK_REWARD_RATIO = 2.5
# TSL_TRIGGER_RATIO = 1.4
# SL_BUFFER_PCT = 0.0005
# ENTRY_OFFSET_PCT = 0.0001
# RECONCILIATION_INTERVAL_SECONDS = 1

# # --- Helper Class for In-Memory Monitoring ---
# class VirtualTrade:
#     """
#     Lightweight object to hold monitoring state in RAM.
#     Status Flow: WAITING_FOR_CANDLE_CLOSE -> WAITING_FOR_ENTRY -> EXECUTING
#     """
#     def __init__(self, symbol: str, reference_level: float, sl_price: float):
#         self.symbol = symbol
#         self.reference_level = reference_level # The 9:15 High
#         self.status = "WAITING_FOR_CANDLE_CLOSE" 
#         self.high_water_mark = 0.0 # Will be updated to Breakout Candle High
#         self.low_water_mark = sl_price       
#         self.created_at = time.time()

# # -------------------------- TradingClient ---------------------------------
# class TradingClient:
#     """
#     Handles the 9:15 Setup Strategy using In-Memory Monitoring and Strict Limits.
#     """
#     def __init__(self, account: Account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.is_running = True
        
#         # --- THREAD SAFETY LOCK ---
#         # Guards access to shared memory (open_trades, monitored_trades)
#         self.trade_lock = threading.Lock()

#         # --- MEMORY STORES ---
#         self.open_trades: Dict[int, AlgoTrade] = {} 
#         self.monitored_trades: Dict[str, VirtualTrade] = {} 

#         # Redis Keys
#         today = datetime.now(IST).date()
#         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
#         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today}" 
#         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today.isoformat()}"
#         self.token_expired_key = f"token_expired:{self.account.id}"

#         self.last_stream_id = "0"
#         self.last_settings_refresh_time = time.time()
#         self.last_reconcile_time = time.time()

#         if not redis_client:
#             logger.error("ALGO (%s): Redis client unavailable.", self.account.user.username)
#             self.is_running = False
#             return

#         # 1. Load Data
#         self._load_trades_from_db()
#         self._restore_monitoring_from_redis()
        
#         # 2. Sync Counters (The "Max" Logic for Safety)
#         self._sync_trade_counts_robust()

#     def _load_trades_from_db(self) -> None:
#         """Loads active trades to prevent duplicate entries for the same symbol."""
#         try:
#             # Load ALL active statuses including INITIALIZING
#             qs_active = AlgoTrade.objects.filter(
#                 account=self.account, 
#                 status__in=["INITIALIZING", "OPEN", "PENDING_ENTRY", "PENDING_EXIT"]
#             )
#             for t in qs_active:
#                 self.open_trades[t.id] = t
#                 redis_client.sadd(self.traded_symbols_key, t.symbol)
#             logger.info("ALGO (%s): Loaded %d active trades.", self.account.user.username, qs_active.count())
#         except Exception as exc:
#             logger.error("ALGO (%s): DB Load Error: %s", self.account.user.username, exc)

#     def _sync_trade_counts_robust(self) -> None:
#         """
#         ROBUST SYNC: Ensures Trade Limit is NEVER reset downwards.
#         Uses MAX(Redis_Value, DB_Value) to handle cases where DB writes failed.
#         """
#         try:
#             today = datetime.now(IST).date()
#             self.account.refresh_from_db()

#             if getattr(self.account, "last_trade_date", None) != today:
#                 # New Day: Reset everything
#                 self.account.last_trade_date = today
#                 self.account.buy_trades_today = 0
#                 self.account.sell_trades_today = 0
#                 self.account.save(update_fields=["last_trade_date", "buy_trades_today", "sell_trades_today"])
                
#                 redis_client.delete(self.traded_symbols_key) 
#                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:BUY", 0)
#                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:SELL", 0)
#                 logger.info("ALGO (%s): New day reset performed.", self.account.user.username)
#             else:
#                 start_of_day = IST.localize(datetime.combine(today, dt_time.min))
                
#                 # 1. Get DB Count (Confirmed Trades)
#                 db_buys = AlgoTrade.objects.filter(account=self.account, transaction_type="BUY", entry_time__gte=start_of_day).count()
#                 db_sells = AlgoTrade.objects.filter(account=self.account, transaction_type="SELL", entry_time__gte=start_of_day).count()
                
#                 # 2. Get Redis Count (Attempted Trades)
#                 key_buy = f"trade_count:{self.account.id}:{today.isoformat()}:BUY"
#                 key_sell = f"trade_count:{self.account.id}:{today.isoformat()}:SELL"
                
#                 redis_buys = int(redis_client.get(key_buy) or 0)
#                 redis_sells = int(redis_client.get(key_sell) or 0)
                
#                 # 3. Authority Logic: Take the HIGHER value to prevent accidental reset
#                 final_buys = max(redis_buys, db_buys)
#                 final_sells = max(redis_sells, db_sells)
                
#                 redis_client.set(key_buy, final_buys)
#                 redis_client.set(key_sell, final_sells)
                
#                 # 4. Sync PnL
#                 closed_qs = AlgoTrade.objects.filter(account=self.account, status="CLOSED", exit_time__gte=start_of_day)
#                 realized_pnl = sum((t.pnl or 0.0) for t in closed_qs)
#                 redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
                
#                 logger.info(
#                     "ALGO (%s): Limits Synced. DB_Buys=%d, Redis_Buys=%d -> FINAL_LIMIT_USED=%d.", 
#                     self.account.user.username, db_buys, redis_buys, final_buys
#                 )

#         except Exception as exc:
#             logger.error("ALGO (%s): Sync Failed: %s", self.account.user.username, exc)

#     def _restore_monitoring_from_redis(self) -> None:
#         """Restores monitoring state from Redis keys on restart."""
#         with self.trade_lock: # Protect Memory
#             try:
#                 keys = redis_client.keys("algo:setup_valid:*")
#                 engaged_symbols = self._get_redis_set(self.traded_symbols_key)
#                 restored_count = 0

#                 for key in keys:
#                     try:
#                         key_str = key.decode() if isinstance(key, bytes) else key
#                         symbol = key_str.split(":")[-1]
#                         if symbol in engaged_symbols: continue 

#                         data = self._get_redis_json(key)
#                         if not data: continue
                        
#                         ref_level = float(data.get('reference_level', 0.0))
#                         c1_close = float(data.get('c1_close', ref_level))
#                         sl_price = round(c1_close * 0.99, 2) 

#                         if ref_level > 0:
#                             # Restore in initial state. If breakout happened while offline, 
#                             # the next candle close will trigger the state change.
#                             self.monitored_trades[symbol] = VirtualTrade(symbol, ref_level, sl_price)
#                             restored_count += 1
#                     except: continue
#                 logger.info("ALGO (%s): Restored %d setups from Redis.", self.account.user.username, restored_count)
#             except Exception as e:
#                 logger.error("ALGO (%s): Restore Failed: %s", self.account.user.username, e)

#     def daily_reset(self):
#         today = datetime.now(IST).date()
#         # Atomic lock for daily reset
#         if redis_client.set(f"daily_reset:{self.account.id}:{today}", 1, nx=True, ex=86400):
#             redis_client.delete(self.exiting_trades_key)

#     def _get_redis_set(self, key: str) -> set:
#         try:
#             return {v.decode() if isinstance(v, bytes) else v for v in redis_client.smembers(key)}
#         except: return set()

#     def _get_redis_json(self, key: str, default=None) -> Any:
#         try:
#             r = redis_client.get(key)
#             return json.loads(r) if r else default
#         except: return default

#     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.1))
#     def check_and_increment_trade_count(self, trade_type: str) -> bool:
#         """
#         ATOMIC LIMIT CHECK (REDIS AUTHORITY).
#         This executes in Redis engine. It ignores DB state.
#         This prevents race conditions and ensures limit is strict.
#         """
#         today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
#         max_trades = self.account.max_buy_trades_per_day if trade_type == "BUY" else self.account.max_sell_trades_per_day
        
#         lua = """
#         local current = tonumber(redis.call('GET', KEYS[1]) or 0)
#         local limit = tonumber(ARGV[1])
#         if current < limit then
#             redis.call('INCR', KEYS[1])
#             redis.call('EXPIRE', KEYS[1], 86400)
#             return 1
#         else
#             return 0
#         end
#         """
#         try:
#             result = redis_client.eval(lua, 1, today_key, max_trades)
#             if not bool(result):
#                 logger.warning(f"LIMIT BLOCKED: {trade_type} Limit {max_trades} reached in Redis.")
#             return bool(result)
#         except Exception as e: 
#             logger.error(f"LIMIT CHECK ERROR: {e}")
#             return False

#     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
#     def _place_market_order(self, symbol: str, quantity: int, transaction_type: str = "BUY") -> Dict[str, Any]:
#         return self.kite.place_order(
#             tradingsymbol=symbol, quantity=quantity, transaction_type=transaction_type,
#             product=self.kite.PRODUCT_MIS, exchange=self.kite.EXCHANGE_NSE,
#             order_type=self.kite.ORDER_TYPE_MARKET, variety=self.kite.VARIETY_REGULAR
#         )

#     def _get_batch_order_statuses(self, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
#         if not all_pending_order_ids: return {}
#         try:
#             all_orders = self.kite.orders()
#             status_map = {}
#             for order in all_orders:
#                 if order and order.get('order_id'):
#                     status_map[str(order['order_id'])] = order
#             return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
#         except Exception: return {}

#     def _get_quantity_from_capital(self, entry_price: float, initial_sl_price: float) -> int:
#         """Hardcoded to 1 for testing purposes as requested."""
#         return 1 

#     # -------------------- LOGIC 1: INGESTION (Thread Safe) -----------------
#     def _process_streamed_candle(self, candle_payload: Dict[str, Any]) -> None:
#         """
#         Ingests candles to update monitoring state.
#         Includes Money Power check on Breakout Candle.
#         """
#         try:
#             symbol = candle_payload.get("symbol")
#             if not symbol: return

#             with self.trade_lock:
#                 # 1. Check if we are already handling this symbol (Engaged)
#                 if symbol in self.open_trades or redis_client.sismember(self.traded_symbols_key, symbol):
#                     if symbol in self.monitored_trades: del self.monitored_trades[symbol]
#                     return

#                 # 2. Update existing monitoring state (Confirm Breakout Candle)
#                 if symbol in self.monitored_trades:
#                     v_trade = self.monitored_trades[symbol]
                    
#                     if v_trade.status == "WAITING_FOR_CANDLE_CLOSE":
#                         close_price = float(candle_payload.get("close", 0.0))
                        
#                         # LOGIC: If Candle Closes ABOVE 9:15 High
#                         if close_price > v_trade.reference_level:
#                             # --- CRITERIA 1: Open must be BELOW reference level (No Gaps) ---
#                             open_price = float(candle_payload.get("open", 0.0))
#                             if open_price >= v_trade.reference_level:
#                                 logger.debug(f"ALGO (%s): Breakout on %s ignored. Gap Up Open (%.2f >= %.2f).", 
#                                              self.account.user.username, symbol, open_price, v_trade.reference_level)
#                                 return
#                             # --- MONEY POWER CHECK ---
#                             # Only confirm breakout if volume * price > 2 Crore
#                             candle_volume = int(candle_payload.get("volume", 0))
#                             money_power = close_price * candle_volume
                            
#                             if money_power <= 20000000:  # 2 Crore
#                                 # Log but don't delete. Maybe next candle breaks out with volume.
#                                 # Or simply ignore this specific candle as valid breakout signal.
#                                 logger.debug(f"ALGO (%s): Breakout on %s ignored. Money Power %.2f < 2Cr.", 
#                                              self.account.user.username, symbol, money_power)
#                                 return 

#                             # --- CONFIRMED ---
#                             candle_high = float(candle_payload.get("high", 0.0))
                            
#                             # Set NEW Trigger: High of the breakout candle + offset
#                             new_trigger = round(candle_high * (1.0 + ENTRY_OFFSET_PCT), 2)
                            
#                             v_trade.high_water_mark = new_trigger
#                             v_trade.status = "WAITING_FOR_ENTRY"
                            
#                             logger.info("ALGO (%s): Breakout Confirmed %s. MP: %.2f. New Trigger: %.2f", 
#                                         self.account.user.username, symbol, money_power, new_trigger)
#                     return

#                 # 3. If not monitored, check if it's a valid setup to START monitoring
#                 setup_key = f"algo:setup_valid:{symbol}"
#                 setup_data = self._get_redis_json(setup_key)
#                 if not setup_data: return

#                 ref_level = float(setup_data.get('reference_level', 0.0))
#                 if ref_level <= 0: return

#                 c1_close = float(setup_data.get('c1_close', ref_level))
#                 sl_price = round(c1_close * 0.99, 2)

#                 # Add to memory
#                 self.monitored_trades[symbol] = VirtualTrade(symbol, ref_level, sl_price)
#                 logger.info("ALGO (%s): Added %s to Monitor. Ref: %.2f", self.account.user.username, symbol, ref_level)

#         except Exception as exc:
#             logger.error(f"ALGO Process Error: {exc}")

#     # -------------------- LOGIC 2: MONITORING (Strict Order) -----------------
#     def monitor_for_breakout_entry(self) -> None:
#         """
#         Iterates over In-Memory trades.
#         Only checks LTP for trades that are in "WAITING_FOR_ENTRY" status.
#         Uses Atomic Limit Check -> DB Record Creation -> API Order.
#         """
#         if not self.monitored_trades: return

#         live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
        
#         # Check Global Limits FIRST to save CPU/Processing
#         try:
#             count_buy = int(redis_client.get(f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:BUY") or 0)
#             if count_buy >= self.account.max_buy_trades_per_day:
#                 return 
#         except Exception: pass

#         # Copy keys safely to avoid iteration errors
#         with self.trade_lock:
#             symbols = list(self.monitored_trades.keys())

#         for symbol in symbols:
#             # 1. Fetch State (Thread Safe)
#             with self.trade_lock:
#                 trade = self.monitored_trades.get(symbol)
#                 if not trade: continue
#                 # Double check engagement (Race Guard)
#                 if redis_client.sismember(self.traded_symbols_key, symbol):
#                     del self.monitored_trades[symbol]
#                     continue
            
#             # 2. Logic Check: Only execute if Breakout Candle is confirmed
#             if trade.status != "WAITING_FOR_ENTRY": continue
            
#             stock_data = live_ohlc.get(symbol)
#             if not stock_data: continue
            
#             ltp = float(stock_data.get("ltp", 0.0))

#             # --- ENTRY TRIGGER ---
#             if ltp > trade.high_water_mark:
#                 logger.info("ALGO (%s): Trigger Hit %s @ %.2f", self.account.user.username, symbol, ltp)
                
#                 # --- ATOMIC LIMIT CHECK (REDIS AUTHORITY) ---
#                 # This executes in Redis. If DB failed before, this will still be accurate.
#                 if not self.check_and_increment_trade_count("BUY"):
#                     logger.warning("ALGO (%s): Limit Reached (Redis Authority). Ignoring %s", self.account.user.username, symbol)
#                     with self.trade_lock:
#                         del self.monitored_trades[symbol]
#                     continue 
                
#                 # Mark engaged immediately so other threads don't pick it up
#                 redis_client.sadd(self.traded_symbols_key, symbol)
#                 with self.trade_lock:
#                     if symbol in self.monitored_trades:
#                         del self.monitored_trades[symbol]

#                 qty = self._get_quantity_from_capital(trade.high_water_mark, trade.low_water_mark)

#                 # --- TRANSACTION SAFE EXECUTION ---
#                 db_trade = None
#                 try:
#                     # 1. Create DB Record FIRST (Status: INITIALIZING)
#                     # If this crashes, we have used a limit slot, but no order placed. Safer.
#                     with transaction.atomic():
#                         db_trade = AlgoTrade.objects.create(
#                             account=self.account,
#                             symbol=symbol,
#                             transaction_type="BUY",
#                             quantity=qty,
#                             entry_price=ltp,
#                             status="INITIALIZING",
#                             high_water_mark=trade.high_water_mark,
#                             low_water_mark=trade.low_water_mark,
#                             strategy="9:15_SETUP_BREAKOUT_CONFIRMED"
#                         )
                    
#                     # 2. Place API Order
#                     try:
#                         order = self._place_market_order(symbol, qty, "BUY")
                        
#                         # 3. Update DB to PENDING
#                         db_trade.status = "PENDING_ENTRY"
#                         db_trade.entry_order_id = order.get("order_id")
#                         db_trade.save()
                        
#                         with self.trade_lock:
#                             self.open_trades[db_trade.id] = db_trade
                            
#                         logger.info("ALGO: Order Placed for %s", symbol)

#                     except Exception as api_err:
#                         logger.error("ALGO: API Failed %s: %s", symbol, api_err)
#                         db_trade.status = "FAILED_ENTRY"
#                         db_trade.save()
#                         # We do NOT decrement Redis limit. Failed attempt counts as usage to prevent loops.

#                 except Exception as db_err:
#                     # DB Write Failed completely. Limit consumed in Redis.
#                     logger.critical("ALGO: DB WRITE FAILED %s. Trade aborted. Limit consumed.", symbol)

#     # -------------------- Standard Management Functions --------------------
#     def reconcile_trades(self) -> None:
#         with self.trade_lock:
#             pending_ids = [t.id for t in self.open_trades.values() if t.status in ["PENDING_ENTRY", "PENDING_EXIT"]]
        
#         if not pending_ids: return
        
#         trades = AlgoTrade.objects.filter(id__in=pending_ids)
#         order_ids = [t.entry_order_id if t.status == "PENDING_ENTRY" else t.exit_order_id for t in trades if t.entry_order_id or t.exit_order_id]
        
#         if not order_ids: return
        
#         try:
#             status_map = self._get_batch_order_statuses(order_ids)
#         except: return

#         for trade in trades:
#             oid = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
#             if not oid or oid not in status_map: continue
            
#             order_data = status_map[oid]
#             status = order_data.get('status')
            
#             if trade.status == "PENDING_ENTRY":
#                 if status == "COMPLETE":
#                     trade.status = "OPEN"
#                     trade.entry_price = order_data.get('average_price', trade.entry_price)
#                     risk = trade.entry_price - trade.low_water_mark
#                     trade.high_water_mark = trade.entry_price + (RISK_REWARD_RATIO * risk)
#                     trade.save()
#                     with self.trade_lock:
#                         self.open_trades[trade.id] = trade
#             elif trade.status == "PENDING_EXIT":
#                 if status == "COMPLETE":
#                     trade.status = "CLOSED"
#                     trade.exit_price = order_data.get('average_price')
#                     trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#                     trade.save()
#                     with self.trade_lock:
#                         self.open_trades.pop(trade.id, None)
#                     redis_client.srem(self.exiting_trades_key, trade.id)

#     def monitor_trades(self) -> None:
#         live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
#         with self.trade_lock:
#             active_trades = list(self.open_trades.values())

#         for trade in active_trades:
#             if trade.status != "OPEN": continue
#             ltp = float(live_ohlc.get(trade.symbol, {}).get("ltp", 0.0))
#             if ltp <= 0: continue

#             # TSL / Target Logic
#             risk = trade.entry_price - trade.low_water_mark
#             tsl_trigger = trade.entry_price + (TSL_TRIGGER_RATIO * risk)
            
#             is_armed = getattr(trade, 'index_high_water_mark', 0) == 1
#             current_sl = getattr(trade, 'index_low_water_mark', trade.low_water_mark)

#             if not is_armed and ltp >= tsl_trigger:
#                 trade.index_high_water_mark = 1.0
#                 trade.index_low_water_mark = trade.entry_price
#                 trade.save()
#                 with self.trade_lock: self.open_trades[trade.id] = trade
#                 logger.info("TSL Triggered %s", trade.symbol)
#                 current_sl = trade.entry_price

#             if ltp >= trade.high_water_mark:
#                 self._exit_trade(trade, "Target")
#             elif ltp <= current_sl:
#                 self._exit_trade(trade, "SL")

#     def _exit_trade(self, trade, reason):
#         lock = f"exit_{trade.id}"
#         if not redis_client.set(lock, 1, nx=True, ex=60): return
#         try:
#             self.kite.place_order(tradingsymbol=trade.symbol, quantity=trade.quantity, transaction_type="SELL", 
#                                   order_type="MARKET", product="MIS", exchange="NSE", variety="regular")
#             trade.status = "PENDING_EXIT"
#             trade.save()
#             logger.info("Exit %s: %s", trade.symbol, reason)
#         except:
#             redis_client.delete(lock)

#     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
#         """Check account level net-P&L (realized + unrealized - broker charges)."""
#         if not self.account.pnl_exit_enabled: return

#         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
#         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
#         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
#         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

#         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100.0)
#         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100.0)

#         if net_pnl >= profit_target or net_pnl <= stop_loss:
#             reason = (f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})")
#             logger.warning("ALGO (%s): P&L EXIT TRIGGERED! Reason: %s. Net P&L: %.2f", self.account.user.username, reason, net_pnl)
#             redis_client.sadd(self.limit_reached_key, "TOTAL")
#             # Force-exit all open trades
#             for t in list(self.open_trades.values()):
#                 try: self.exit_trade(t, reason)
#                 except Exception as exc: logger.error("ALGO (%s): Failed to force exit %s: %s", self.account.user.username, t.symbol, exc)


#     def _subscribe_candles_stream(self) -> None:
#         while self.is_running:
#             try:
#                 data = redis_client.xread({CANDLE_STREAM_KEY: self.last_stream_id}, count=50, block=1000)
#                 if not data: continue
#                 for _, msgs in data:
#                     for mid, payload in msgs:
#                         self.last_stream_id = mid.decode()
#                         self._process_streamed_candle(json.loads(payload[b'data']))
#             except: time.sleep(0.1)

#     def run(self) -> None:
#         logger.info("ALGO: Started for %s", self.account.user.username)
#         threading.Thread(target=self._subscribe_candles_stream, daemon=True).start()
        
#         while self.is_running:
#             self.daily_reset()
#             self.monitor_for_breakout_entry()
#             self.monitor_trades()
            
#             if time.time() - self.last_reconcile_time > 3:
#                 self.reconcile_trades()
#                 self.last_reconcile_time = time.time()
            
#             if time.time() - self.last_settings_refresh_time > 60:
#                 self._sync_trade_counts_robust()
#                 self.last_settings_refresh_time = time.time()

#             time.sleep(0.05)

# # --------------------------- Management Command ---------------------------
# class Command(BaseCommand):
#     help = "Starts the Multi-Tenant, Multi-Strategy Algotrading Engine"

#     def handle(self, *args, **options):
#         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

#         # Ensure instrument cache exists (options engine needs it)
#         if not redis_client or not redis_client.exists("nfo_instrument_cache"):
#             self.stdout.write(self.style.WARNING("NFO instrument cache not found in Redis. Attempting to build it now..."))
#             try:
#                 from trading.websockets import cache_instruments_for_day
#                 cache_instruments_for_day()
#                 self.stdout.write(self.style.SUCCESS("Successfully built the NFO instrument cache."))
#             except Exception as exc:
#                 self.stdout.write(self.style.ERROR(f"CRITICAL: Failed to build NFO instrument cache on startup: {exc}"))

#         # Install signal handlers for graceful shutdown
#         def signal_handler(sig, frame):
#             self.stdout.write(self.style.WARNING("Shutdown signal received. Stopping threads gracefully..."))
#             shutdown_event.set()

#         signal.signal(signal.SIGINT, signal_handler)
#         signal.signal(signal.SIGTERM, signal_handler)

#         max_workers = getattr(settings, "CLIENT_POOL_MAX_WORKERS", 100)
#         client_check_interval = getattr(settings, "CLIENT_CHECK_INTERVAL", 60)

#         with ThreadPoolExecutor(max_workers=max_workers) as executor:
#             while not shutdown_event.is_set():
#                 self.stdout.write("Checking for active algo clients...")
#                 try:
#                     # -------------------- CASH legacy clients --------------------
#                     with master_lock:
#                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
#                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
#                         active_account_ids = {acc.id for acc in active_accounts}

#                         # Stop threads that are no longer active
#                         for account_id, client_data in list(running_client_threads.items()):
#                             if account_id not in active_account_ids or not client_data["instance"].is_running:
#                                 self.stdout.write(f"Stopping CASH thread for deactivated account {account_id}...")
#                                 client_data["instance"].is_running = False
#                                 del running_client_threads[account_id]

#                         clients_to_launch: List[TradingClient] = []
#                         for account in active_accounts:
#                             if account.id not in running_client_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing CASH client for {account.user.username}...")
#                                     client_instance = TradingClient(account)
#                                     if client_instance.is_running:
#                                         clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping CASH thread for {account.user.username} due to initialization issue."))
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize CASH client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in clients_to_launch:
#                             self.stdout.write(f"Submitting CASH thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # -------------------- BREAKOUT CASH (long) --------------------
#                     with master_breakout_cash_lock:
#                         potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
#                         active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
#                         active_cb_ids = {acc.id for acc in active_cb_accounts}

#                         for account_id, client_data in list(running_breakout_cash_threads.items()):
#                             if account_id not in active_cb_ids or not client_data["instance"].running:
#                                 self.stdout.write(f"Stopping BREAKOUT CASH thread for deactivated account {account_id}...")
#                                 client_data["instance"].running = False
#                                 del running_breakout_cash_threads[account_id]

#                         cb_clients_to_launch = []
#                         for account in active_cb_accounts:
#                             if account.id not in running_breakout_cash_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing BREAKOUT CASH client (Long) for {account.user.username}...")
#                                     client_instance = CashBreakoutClient(account)
#                                     if getattr(client_instance, "running", False):
#                                         cb_clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKOUT CASH thread for {account.user.username} due to initialization issue."))
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize BREAKOUT CASH client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in cb_clients_to_launch:
#                             self.stdout.write(f"Submitting BREAKOUT CASH thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_breakout_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # -------------------- BREAKDOWN CASH (short) --------------------
#                     with master_breakdown_cash_lock:
#                         potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
#                         active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
#                         active_cbd_ids = {acc.id for acc in active_cbd_accounts}

#                         for account_id, client_data in list(running_breakdown_cash_threads.items()):
#                             if account_id not in active_cbd_ids or not client_data["instance"].running:
#                                 self.stdout.write(f"Stopping BREAKDOWN CASH thread for deactivated account {account_id}...")
#                                 client_data["instance"].running = False
#                                 del running_breakdown_cash_threads[account_id]

#                         cbd_clients_to_launch = []
#                         for account in active_cbd_accounts:
#                             if account.id not in running_breakdown_cash_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing BREAKDOWN CASH client (Short) for {account.user.username}...")
#                                     client_instance = CashBreakdownClient(account)
#                                     if getattr(client_instance, "running", False):
#                                         cbd_clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping BREAKDOWN CASH thread for {account.user.username} due to initialization issue."))
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize BREAKDOWN CASH client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in cbd_clients_to_launch:
#                             self.stdout.write(f"Submitting BREAKDOWN CASH thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_breakdown_cash_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # -------------------- RETEST clients --------------------
#                     with master_retest_lock:
#                         potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
#                         active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
#                         active_retest_ids = {acc.id for acc in active_retest_accounts}

#                         for account_id, client_data in list(running_retest_client_threads.items()):
#                             if account_id not in active_retest_ids or not client_data["instance"].is_running:
#                                 self.stdout.write(f"Stopping RETEST thread for deactivated account {account_id}...")
#                                 client_data["instance"].is_running = False
#                                 del running_retest_client_threads[account_id]

#                         retest_clients_to_launch = []
#                         for account in active_retest_accounts:
#                             if account.id not in running_retest_client_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing RETEST client for {account.user.username}...")
#                                     client_instance = RetestBreakoutClient(account)
#                                     if client_instance.is_running:
#                                         retest_clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping RETEST thread for {account.user.username} due to initialization issue."))
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize RETEST client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in retest_clients_to_launch:
#                             self.stdout.write(f"Submitting RETEST thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_retest_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # -------------------- OPTIONS clients --------------------
#                     with master_option_lock:
#                         potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
#                         active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
#                         active_option_ids = {acc.id for acc in active_option_accounts}

#                         for account_id, client_data in list(running_option_client_threads.items()):
#                             if account_id not in active_option_ids or not client_data["instance"].is_running:
#                                 self.stdout.write(f"Stopping OPTIONS thread for deactivated account {account_id}...")
#                                 client_data["instance"].is_running = False
#                                 del running_option_client_threads[account_id]

#                         option_clients_to_launch = []
#                         for account in active_option_accounts:
#                             if account.id not in running_option_client_threads:
#                                 try:
#                                     self.stdout.write(f"Initializing OPTIONS client for {account.user.username}...")
#                                     client_instance = OptionsTradingClient(account)
#                                     if client_instance.is_running:
#                                         option_clients_to_launch.append(client_instance)
#                                     else:
#                                         self.stdout.write(self.style.WARNING(f"Skipping OPTIONS thread for {account.user.username} due to initialization issue."))
#                                 except Exception as exc:
#                                     logger.error("Failed to initialize OPTIONS client for account %s: %s", account.id, exc, exc_info=True)

#                         for client_instance in option_clients_to_launch:
#                             self.stdout.write(f"Submitting OPTIONS thread for account {client_instance.account.id}...")
#                             future = executor.submit(client_instance.run)
#                             running_option_client_threads[client_instance.account.id] = {"future": future, "instance": client_instance}

#                     # Summary status
#                     self.stdout.write(
#                         f"Currently managing {len(running_client_threads)} cash (legacy), {len(running_breakout_cash_threads)} breakout cash, "
#                         f"{len(running_breakdown_cash_threads)} breakdown cash, {len(running_retest_client_threads)} retest, {len(running_option_client_threads)} option clients."
#                     )

#                 except Exception as exc:
#                     logger.error("ALGO: Error in main client management loop: %s", exc, exc_info=True)

#                 # Wait or exit if shutdown requested
#                 shutdown_event.wait(timeout=client_check_interval)

#             # Shutdown flow: mark all clients to stop
#             self.stdout.write(self.style.SUCCESS("Main loop exited. Shutting down all client threads..."))

#             for client_data in running_client_threads.values():
#                 client_data["instance"].is_running = False
#             for client_data in running_breakout_cash_threads.values():
#                 client_data["instance"].running = False
#             for client_data in running_breakdown_cash_threads.values():
#                 client_data["instance"].running = False
#             for client_data in running_retest_client_threads.values():
#                 client_data["instance"].is_running = False
#             for client_data in running_option_client_threads.values():
#                 client_data["instance"].is_running = False

#             self.stdout.write(self.style.SUCCESS("All threads have been shut down. Exiting."))
"""
RACE-CONDITION PROOF TRADING ENGINE (FINAL INTEGRATED VERSION)
FILENAME: run_algotrading.py

Strategy: 9:15 Breakout with Candle Confirmation.
Architecture: Memory-First Monitoring + Redis Limit Authority.
Stream Logic: Updated to use Consumer Groups (No historical replay).
"""

import json
import logging
import threading
import time
import redis
import math
import pytz
import signal
from datetime import datetime, date, time as dt_time, timedelta
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional, List, Union

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, OrderException

from trading.models import Account, AlgoTrade
from trading.utils import get_redis_connection, get_kite
from django.conf import settings

# --- STRATEGY IMPORTS ---
# Ensure these files exist in your 'trading' directory
try:
    from trading.option_trading_engine import OptionsTradingClient
except ImportError:
    OptionsTradingClient = None

try:
    from trading.retest_breakout_engine import RetestBreakoutClient
except ImportError:
    RetestBreakoutClient = None

try:
    from trading.cash_breakout_engine import CashBreakoutClient
except ImportError:
    CashBreakoutClient = None

try:
    from trading.cash_breakdown_engine import CashBreakdownClient
except ImportError:
    CashBreakdownClient = None

# Configure Logger
logger = logging.getLogger(__name__)

IST = pytz.timezone("Asia/Kolkata")
redis_client = get_redis_connection()

# --- Global Thread Management ---
running_client_threads: Dict[int, Dict[str, Any]] = {}
master_lock = threading.Lock()

# Sub-strategy tracking maps
running_option_client_threads = {}
master_option_lock = threading.Lock()

running_retest_client_threads = {}
master_retest_lock = threading.Lock()

running_breakout_cash_threads = {}
master_breakout_cash_lock = threading.Lock()

running_breakdown_cash_threads = {}
master_breakdown_cash_lock = threading.Lock()

shutdown_event = threading.Event()

# --- Strategy Constants ---
CANDLE_STREAM_KEY = "candle_1m"
RISK_REWARD_RATIO = 2.5
TSL_TRIGGER_RATIO = 1.4
SL_BUFFER_PCT = 0.0005
ENTRY_OFFSET_PCT = 0.0001
RECONCILIATION_INTERVAL_SECONDS = 1
MONEY_POWER_THRESHOLD = 20000000 # 2 Crore

# --- Helper Class for In-Memory Monitoring ---
class VirtualTrade:
    """
    Lightweight object to hold monitoring state in RAM.
    """
    def __init__(self, symbol: str, reference_level: float, sl_price: float):
        self.symbol = symbol
        self.reference_level = reference_level 
        self.status = "WAITING_FOR_CANDLE_CLOSE" 
        self.high_water_mark = 0.0 
        self.low_water_mark = sl_price       
        self.created_at = time.time()

    def __repr__(self):
        return f"<{self.symbol} | {self.status} | Ref: {self.reference_level} | Trigger: {self.high_water_mark}>"

# -------------------------- TradingClient (9:15 Strategy) ---------------------------------
class TradingClient:
    """
    Handles the 9:15 Setup Strategy using In-Memory Monitoring and Strict Limits.
    Uses Redis Consumer Groups to ensure only NEW candles are processed.
    """
    def __init__(self, account: Account):
        self.account = account
        self.username = account.user.username
        logger.info(f"[{self.username}] Initializing TradingClient (9:15 Strategy)...")
        
        try:
            self.kite = get_kite(account)
            logger.debug(f"[{self.username}] KiteConnect session established.")
        except Exception as e:
            logger.error(f"[{self.username}] Failed to establish Kite session: {e}")
            self.is_running = False
            return

        self.is_running = True
        
        # --- THREAD SAFETY LOCK ---
        self.trade_lock = threading.Lock()

        # --- MEMORY STORES ---
        self.open_trades: Dict[int, AlgoTrade] = {} 
        self.monitored_trades: Dict[str, VirtualTrade] = {} 

        # Redis Keys
        today = datetime.now(IST).date()
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today}" 
        self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today.isoformat()}"
        
        # --- REDIS STREAM CONFIGURATION (CONSUMER GROUP) ---
        self.group_name = f"ALGO_GROUP:{self.account.id}"
        self.consumer_name = f"ALGO_WORKER:{threading.get_ident()}"
        
        if redis_client:
            try:
                # mkstream=True ensures the stream exists. id='0' allows reading history if needed (but we filter below)
                redis_client.xgroup_create(CANDLE_STREAM_KEY, self.group_name, id='0', mkstream=True)
                logger.info(f"[{self.username}] Redis Consumer Group '{self.group_name}' initialized.")
            except redis.exceptions.ResponseError as e:
                if 'BUSYGROUP' not in str(e):
                    logger.error(f"[{self.username}] Group Create Error: {e}")
        else:
            logger.error(f"[{self.username}] CRITICAL: Redis client unavailable.")
            self.is_running = False
            return

        self.last_settings_refresh_time = time.time()
        self.last_reconcile_time = time.time()

        # 1. Load Data
        self._load_trades_from_db()
        self._restore_monitoring_from_redis()
        
        # 2. Sync Counters
        self._sync_trade_counts_robust()
        logger.info(f"[{self.username}] Client Initialization Complete.")

    def _load_trades_from_db(self) -> None:
        """Loads active trades to prevent duplicate entries."""
        try:
            qs_active = AlgoTrade.objects.filter(
                account=self.account, 
                status__in=["INITIALIZING", "OPEN", "PENDING_ENTRY", "PENDING_EXIT"]
            )
            for t in qs_active:
                self.open_trades[t.id] = t
                redis_client.sadd(self.traded_symbols_key, t.symbol)
            
            logger.info(f"[{self.username}] Loaded {qs_active.count()} active trades from DB.")
        except Exception as exc:
            logger.error(f"[{self.username}] DB Load Error: {exc}", exc_info=True)

    def _sync_trade_counts_robust(self) -> None:
        """ROBUST SYNC: Ensures Trade Limit is NEVER reset downwards."""
        try:
            today = datetime.now(IST).date()
            self.account.refresh_from_db()

            if getattr(self.account, "last_trade_date", None) != today:
                logger.info(f"[{self.username}] New Day Detected ({today}). Resetting limits.")
                self.account.last_trade_date = today
                self.account.buy_trades_today = 0
                self.account.sell_trades_today = 0
                self.account.save(update_fields=["last_trade_date", "buy_trades_today", "sell_trades_today"])
                
                redis_client.delete(self.traded_symbols_key) 
                redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:BUY", 0)
                redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:SELL", 0)
            else:
                start_of_day = IST.localize(datetime.combine(today, dt_time.min))
                
                db_buys = AlgoTrade.objects.filter(account=self.account, transaction_type="BUY", entry_time__gte=start_of_day).count()
                db_sells = AlgoTrade.objects.filter(account=self.account, transaction_type="SELL", entry_time__gte=start_of_day).count()
                
                key_buy = f"trade_count:{self.account.id}:{today.isoformat()}:BUY"
                key_sell = f"trade_count:{self.account.id}:{today.isoformat()}:SELL"
                
                redis_buys = int(redis_client.get(key_buy) or 0)
                redis_sells = int(redis_client.get(key_sell) or 0)
                
                final_buys = max(redis_buys, db_buys)
                final_sells = max(redis_sells, db_sells)
                
                redis_client.set(key_buy, final_buys)
                redis_client.set(key_sell, final_sells)
                
                logger.info(f"[{self.username}] Limits Synced. Used BUY={final_buys}, SELL={final_sells}.")

        except Exception as exc:
            logger.error(f"[{self.username}] Sync Failed: {exc}", exc_info=True)

    def _restore_monitoring_from_redis(self) -> None:
        """Restores monitoring state from Redis keys on restart."""
        with self.trade_lock: 
            try:
                keys = redis_client.keys("algo:setup_valid:*")
                engaged_symbols = self._get_redis_set(self.traded_symbols_key)
                restored_count = 0

                for key in keys:
                    try:
                        key_str = key.decode() if isinstance(key, bytes) else key
                        symbol = key_str.split(":")[-1]
                        
                        if symbol in engaged_symbols: continue 

                        data = self._get_redis_json(key)
                        if not data: continue
                        
                        ref_level = float(data.get('reference_level', 0.0))
                        c1_close = float(data.get('c1_close', ref_level))
                        sl_price = round(c1_close * 0.99, 2) 

                        if ref_level > 0:
                            self.monitored_trades[symbol] = VirtualTrade(symbol, ref_level, sl_price)
                            restored_count += 1
                    except: continue

                logger.info(f"[{self.username}] Restored {restored_count} setups.")
            except Exception as e:
                logger.error(f"[{self.username}] Restore Failed: {e}", exc_info=True)

    def daily_reset(self):
        today = datetime.now(IST).date()
        if redis_client.set(f"daily_reset:{self.account.id}:{today}", 1, nx=True, ex=86400):
            redis_client.delete(self.exiting_trades_key)

    def _get_redis_set(self, key: str) -> set:
        try:
            return {v.decode() if isinstance(v, bytes) else v for v in redis_client.smembers(key)}
        except: return set()

    def _get_redis_json(self, key: str, default=None) -> Any:
        try:
            r = redis_client.get(key)
            return json.loads(r) if r else default
        except: return default

    @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.1))
    def check_and_increment_trade_count(self, trade_type: str) -> bool:
        today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == "BUY" else self.account.max_sell_trades_per_day
        
        lua = """
        local current = tonumber(redis.call('GET', KEYS[1]) or 0)
        local limit = tonumber(ARGV[1])
        if current < limit then
            redis.call('INCR', KEYS[1])
            redis.call('EXPIRE', KEYS[1], 86400)
            return 1
        else
            return 0
        end
        """
        try:
            result = redis_client.eval(lua, 1, today_key, max_trades)
            if not bool(result):
                logger.warning(f"[{self.username}] LIMIT BLOCKED: {trade_type} Limit {max_trades} reached in Redis.")
            return bool(result)
        except Exception as e: 
            logger.error(f"[{self.username}] LIMIT CHECK ERROR: {e}", exc_info=True)
            return False

    @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
    def _place_market_order(self, symbol: str, quantity: int, transaction_type: str = "BUY") -> Dict[str, Any]:
        logger.info(f"[{self.username}] Placing MARKET Order: {symbol} | Qty: {quantity} | Type: {transaction_type}")
        return self.kite.place_order(
            tradingsymbol=symbol, quantity=quantity, transaction_type=transaction_type,
            product=self.kite.PRODUCT_MIS, exchange=self.kite.EXCHANGE_NSE,
            order_type=self.kite.ORDER_TYPE_MARKET, variety=self.kite.VARIETY_REGULAR
        )

    def _get_batch_order_statuses(self, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        if not all_pending_order_ids: return {}
        try:
            all_orders = self.kite.orders()
            status_map = {}
            for order in all_orders:
                if order and order.get('order_id'):
                    status_map[str(order['order_id'])] = order
            return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
        except Exception as e:
            return {}

    def _get_quantity_from_capital(self, entry_price: float, initial_sl_price: float) -> int:
        return 1 

    # -------------------- LOGIC 1: INGESTION (HEAVY LOGGING) -----------------
    def _process_streamed_candle(self, candle_payload: Dict[str, Any]) -> None:
        """
        Ingests candles to update monitoring state.
        Determines if a 9:15 breakout is confirmed.
        """
        try:
            symbol = candle_payload.get("symbol")
            if not symbol: return

            with self.trade_lock:
                # 1. Check Engagement (Already Trading?)
                if symbol in self.open_trades or redis_client.sismember(self.traded_symbols_key, symbol):
                    if symbol in self.monitored_trades: del self.monitored_trades[symbol]
                    return

                # 2. Update Monitoring (Waiting for confirmation)
                if symbol in self.monitored_trades:
                    v_trade = self.monitored_trades[symbol]
                    
                    if v_trade.status == "WAITING_FOR_CANDLE_CLOSE":
                        close_price = float(candle_payload.get("close", 0.0))
                        
                        if close_price > v_trade.reference_level:
                            # GAP UP CHECK
                            open_price = float(candle_payload.get("open", 0.0))
                            if open_price >= v_trade.reference_level:
                                logger.debug(f"[{self.username}] {symbol} Gap Up Rejected (Open {open_price} >= Ref {v_trade.reference_level}).")
                                return
                            
                            # MONEY POWER CHECK
                            try: vol = int(candle_payload.get("volume", 0))
                            except: vol = 0
                            money_power = close_price * vol
                            
                            if money_power <= MONEY_POWER_THRESHOLD:
                                logger.debug(f"[{self.username}] {symbol} Low Money Power: {money_power:,.0f}")
                                return 

                            # CONFIRMED: Update trigger
                            candle_high = float(candle_payload.get("high", 0.0))
                            new_trigger = round(candle_high * (1.0 + ENTRY_OFFSET_PCT), 2)
                            
                            v_trade.high_water_mark = new_trigger
                            v_trade.status = "WAITING_FOR_ENTRY"
                            
                            logger.info(f"[{self.username}] >>> BREAKOUT CONFIRMED: {symbol} <<< Trigger: {new_trigger}")
                    return

                # 3. Start Monitoring (Is this a valid 9:16 setup?)
                # This key is set by websockets.py logic
                setup_key = f"algo:setup_valid:{symbol}"
                setup_data = self._get_redis_json(setup_key)
                
                if not setup_data: return

                ref_level = float(setup_data.get('reference_level', 0.0))
                if ref_level <= 0: return

                c1_close = float(setup_data.get('c1_close', ref_level))
                sl_price = round(c1_close * 0.99, 2)

                self.monitored_trades[symbol] = VirtualTrade(symbol, ref_level, sl_price)
                logger.info(f"[{self.username}] STARTING MONITOR: {symbol}. Ref Level: {ref_level}")

        except Exception as exc:
            logger.error(f"[{self.username}] Process Candle Error: {exc}", exc_info=True)

    # -------------------- LOGIC 2: MONITORING -----------------
    def monitor_for_breakout_entry(self) -> None:
        if not self.monitored_trades: return

        live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
        
        # Check Global Limits
        try:
            count_buy = int(redis_client.get(f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:BUY") or 0)
            if count_buy >= self.account.max_buy_trades_per_day: return 
        except Exception: pass

        with self.trade_lock:
            symbols = list(self.monitored_trades.keys())

        for symbol in symbols:
            with self.trade_lock:
                trade = self.monitored_trades.get(symbol)
                if not trade: continue
                if redis_client.sismember(self.traded_symbols_key, symbol):
                    del self.monitored_trades[symbol]
                    continue
            
            if trade.status != "WAITING_FOR_ENTRY": continue
            
            stock_data = live_ohlc.get(symbol)
            if not stock_data: continue
            
            ltp = float(stock_data.get("ltp", 0.0))

            if ltp > trade.high_water_mark:
                logger.info(f"[{self.username}] !!! TRIGGER HIT !!! {symbol} @ {ltp} > {trade.high_water_mark}")
                
                if not self.check_and_increment_trade_count("BUY"):
                    logger.warning(f"[{self.username}] ENTRY FAILED: Daily Limit Reached.")
                    with self.trade_lock: del self.monitored_trades[symbol]
                    continue 
                
                # Mark as engaged
                redis_client.sadd(self.traded_symbols_key, symbol)
                with self.trade_lock:
                    if symbol in self.monitored_trades: del self.monitored_trades[symbol]

                qty = self._get_quantity_from_capital(trade.high_water_mark, trade.low_water_mark)

                db_trade = None
                try:
                    with transaction.atomic():
                        db_trade = AlgoTrade.objects.create(
                            account=self.account,
                            symbol=symbol,
                            transaction_type="BUY",
                            quantity=qty,
                            entry_price=ltp,
                            status="INITIALIZING",
                            high_water_mark=trade.high_water_mark,
                            low_water_mark=trade.low_water_mark,
                            strategy="9:15_SETUP_BREAKOUT_CONFIRMED"
                        )
                    
                    try:
                        order = self._place_market_order(symbol, qty, "BUY")
                        db_trade.status = "PENDING_ENTRY"
                        db_trade.entry_order_id = order.get("order_id")
                        db_trade.save()
                        with self.trade_lock: self.open_trades[db_trade.id] = db_trade
                        logger.info(f"[{self.username}] ORDER PLACED: {symbol}")
                    except Exception as api_err:
                        logger.error(f"[{self.username}] API Order Failed: {api_err}")
                        db_trade.status = "FAILED_ENTRY"
                        db_trade.save()

                except Exception as db_err:
                    logger.critical(f"[{self.username}] DB WRITE FAILED: {db_err}")

    # -------------------- Standard Management Functions --------------------
    def reconcile_trades(self) -> None:
        with self.trade_lock:
            pending_ids = [t.id for t in self.open_trades.values() if t.status in ["PENDING_ENTRY", "PENDING_EXIT"]]
        
        if not pending_ids: return
        
        trades = AlgoTrade.objects.filter(id__in=pending_ids)
        order_ids = [t.entry_order_id if t.status == "PENDING_ENTRY" else t.exit_order_id for t in trades if t.entry_order_id or t.exit_order_id]
        
        if not order_ids: return
        
        try: status_map = self._get_batch_order_statuses(order_ids)
        except: return

        for trade in trades:
            oid = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
            if not oid or oid not in status_map: continue
            
            order_data = status_map[oid]
            status = order_data.get('status')
            
            if trade.status == "PENDING_ENTRY":
                if status == "COMPLETE":
                    trade.status = "OPEN"
                    trade.entry_price = order_data.get('average_price', trade.entry_price)
                    risk = trade.entry_price - trade.low_water_mark
                    trade.high_water_mark = trade.entry_price + (RISK_REWARD_RATIO * risk)
                    trade.save()
                    with self.trade_lock: self.open_trades[trade.id] = trade
                    logger.info(f"[{self.username}] Trade OPENED: {trade.symbol}")

            elif trade.status == "PENDING_EXIT":
                if status == "COMPLETE":
                    trade.status = "CLOSED"
                    trade.exit_price = order_data.get('average_price')
                    trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                    trade.save()
                    with self.trade_lock: self.open_trades.pop(trade.id, None)
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    logger.info(f"[{self.username}] Trade CLOSED: {trade.symbol}")

    def monitor_trades(self) -> None:
        live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
        with self.trade_lock:
            active_trades = list(self.open_trades.values())

        for trade in active_trades:
            if trade.status != "OPEN": continue
            ltp = float(live_ohlc.get(trade.symbol, {}).get("ltp", 0.0))
            if ltp <= 0: continue

            # TSL / Target Logic
            risk = trade.entry_price - trade.low_water_mark
            tsl_trigger = trade.entry_price + (TSL_TRIGGER_RATIO * risk)
            
            is_armed = getattr(trade, 'index_high_water_mark', 0) == 1
            current_sl = getattr(trade, 'index_low_water_mark', trade.low_water_mark)

            if not is_armed and ltp >= tsl_trigger:
                trade.index_high_water_mark = 1.0
                trade.index_low_water_mark = trade.entry_price
                trade.save()
                with self.trade_lock: self.open_trades[trade.id] = trade
                logger.info(f"[{self.username}] TSL Triggered {trade.symbol}")
                current_sl = trade.entry_price

            if ltp >= trade.high_water_mark:
                self._exit_trade(trade, "Target")
            elif ltp <= current_sl:
                self._exit_trade(trade, "SL")

    def _exit_trade(self, trade, reason):
        lock = f"exit_{trade.id}"
        if not redis_client.set(lock, 1, nx=True, ex=60): return
        try:
            self.kite.place_order(tradingsymbol=trade.symbol, quantity=trade.quantity, transaction_type="SELL", 
                                  order_type="MARKET", product="MIS", exchange="NSE", variety="regular")
            trade.status = "PENDING_EXIT"
            trade.save()
            logger.info(f"[{self.username}] Exiting {trade.symbol}: {reason}")
        except:
            redis_client.delete(lock)

    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        if not self.account.pnl_exit_enabled: return

        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
        total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
        net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

        profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100.0)
        stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100.0)

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = (f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})")
            logger.warning(f"[{self.username}] P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            redis_client.sadd(self.limit_reached_key, "TOTAL")
            for t in list(self.open_trades.values()):
                try: self.exit_trade(t, reason)
                except Exception as exc: logger.error(f"[{self.username}] Failed to force exit {t.symbol}: {exc}")

    # ------------------- STREAM LISTENER (FIXED - Consumer Groups) -------------------
    def _process_stream_messages(self, stream_data: List[tuple]) -> None:
        """Process batch of messages from Consumer Group."""
        ack_ids = []
        for stream_key, messages in stream_data:
            key_str = stream_key.decode() if isinstance(stream_key, bytes) else stream_key
            if key_str != CANDLE_STREAM_KEY: continue
            
            for message_id, candle_fields in messages:
                try:
                    raw_data = candle_fields.get(b'data') or candle_fields.get('data')
                    if raw_data:
                        if isinstance(raw_data, bytes): raw_data = raw_data.decode("utf-8")
                        self._process_streamed_candle(json.loads(raw_data))
                    ack_ids.append(message_id)
                except Exception as e:
                    logger.error(f"[{self.username}] Stream Message Error: {e}")

        if ack_ids:
            try: redis_client.xack(CANDLE_STREAM_KEY, self.group_name, *ack_ids)
            except: pass

    def _subscribe_candles_stream(self) -> None:
        """
        NEW: Consumes from Redis Stream via Consumer Group.
        Prevents replay of history and ensures we only get NEW or PENDING candles.
        """
        logger.info(f"[{self.username}] Stream Listener Started (Group: {self.group_name})")
        
        # 1. Process Pending Messages (Crash Recovery)
        try:
            pending = redis_client.xreadgroup(self.group_name, self.consumer_name, {CANDLE_STREAM_KEY: '0'}, count=50, block=None)
            if pending:
                logger.info(f"[{self.username}] Processing {len(pending[0][1])} pending messages from previous session.")
                self._process_stream_messages(pending)
        except Exception: pass

        # 2. Main Loop (New Messages)
        while self.is_running:
            try:
                # Block for 1s waiting for NEW messages ('>')
                messages = redis_client.xreadgroup(
                    self.group_name, 
                    self.consumer_name, 
                    {CANDLE_STREAM_KEY: '>'}, 
                    count=50, 
                    block=1000
                )
                if messages:
                    self._process_stream_messages(messages)
            except redis.exceptions.ConnectionError:
                time.sleep(1)
            except Exception as e:
                logger.error(f"[{self.username}] Stream Read Error: {e}")
                time.sleep(1)

    def run(self) -> None:
        logger.info(f"[{self.username}] ALGO STARTED.")
        threading.Thread(target=self._subscribe_candles_stream, daemon=True).start()
        
        while self.is_running:
            self.daily_reset()
            self.monitor_for_breakout_entry()
            self.monitor_trades()
            
            if time.time() - self.last_reconcile_time > 3:
                self.reconcile_trades()
                self.last_reconcile_time = time.time()
            
            if time.time() - self.last_settings_refresh_time > 60:
                self._sync_trade_counts_robust()
                self.last_settings_refresh_time = time.time()

            time.sleep(0.05)

# --------------------------- Management Command ---------------------------
class Command(BaseCommand):
    help = "Starts the Multi-Tenant, Multi-Strategy Algotrading Engine"

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))
        
        # Ensure instrument cache
        if not redis_client or not redis_client.exists("nfo_instrument_cache"):
            self.stdout.write(self.style.WARNING("NFO cache missing. Attempting to build..."))
            try:
                from trading.websockets import cache_instruments_for_day
                cache_instruments_for_day()
            except Exception as e: 
                logger.error(f"Startup Cache Error: {e}")

        # Signal Handlers
        def signal_handler(sig, frame):
            self.stdout.write(self.style.WARNING("Shutdown signal received..."))
            shutdown_event.set()

        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

        max_workers = getattr(settings, "CLIENT_POOL_MAX_WORKERS", 100)
        client_check_interval = getattr(settings, "CLIENT_CHECK_INTERVAL", 60)

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            while not shutdown_event.is_set():
                self.stdout.write("Checking for active algo clients...")
                try:
                    # -------------------- 1. CASH (LEGACY 9:15) --------------------
                    with master_lock:
                        potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
                        active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
                        active_account_ids = {acc.id for acc in active_accounts}

                        # Stop inactive
                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids or not client_data["instance"].is_running:
                                client_data["instance"].is_running = False
                                del running_client_threads[account_id]

                        # Start new
                        for account in active_accounts:
                            if account.id not in running_client_threads:
                                try:
                                    client_instance = TradingClient(account)
                                    if client_instance.is_running:
                                        future = executor.submit(client_instance.run)
                                        running_client_threads[account.id] = {"future": future, "instance": client_instance}
                                        self.stdout.write(f"Started Cash Strategy for {account.user.username}")
                                except Exception as exc:
                                    logger.error(f"Failed init CASH {account.id}: {exc}")

                    # -------------------- 2. CASH BREAKOUT (LONG) --------------------
                    if CashBreakoutClient:
                        with master_breakout_cash_lock:
                            potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
                            active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
                            active_cb_ids = {acc.id for acc in active_cb_accounts}

                            for account_id, client_data in list(running_breakout_cash_threads.items()):
                                if account_id not in active_cb_ids or not client_data["instance"].running:
                                    client_data["instance"].running = False
                                    del running_breakout_cash_threads[account_id]

                            for account in active_cb_accounts:
                                if account.id not in running_breakout_cash_threads:
                                    try:
                                        client_instance = CashBreakoutClient(account)
                                        if getattr(client_instance, "running", False):
                                            future = executor.submit(client_instance.run)
                                            running_breakout_cash_threads[account.id] = {"future": future, "instance": client_instance}
                                            self.stdout.write(f"Started Cash Breakout for {account.user.username}")
                                    except Exception as exc: logger.error(f"Failed init CB {account.id}: {exc}")

                    # -------------------- 3. CASH BREAKDOWN (SHORT) --------------------
                    if CashBreakdownClient:
                        with master_breakdown_cash_lock:
                            potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
                            active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
                            active_cbd_ids = {acc.id for acc in active_cbd_accounts}

                            for account_id, client_data in list(running_breakdown_cash_threads.items()):
                                if account_id not in active_cbd_ids or not client_data["instance"].running:
                                    client_data["instance"].running = False
                                    del running_breakdown_cash_threads[account_id]

                            for account in active_cbd_accounts:
                                if account.id not in running_breakdown_cash_threads:
                                    try:
                                        client_instance = CashBreakdownClient(account)
                                        if getattr(client_instance, "running", False):
                                            future = executor.submit(client_instance.run)
                                            running_breakdown_cash_threads[account.id] = {"future": future, "instance": client_instance}
                                            self.stdout.write(f"Started Cash Breakdown for {account.user.username}")
                                    except Exception as exc: logger.error(f"Failed init CBD {account.id}: {exc}")

                    # -------------------- 4. RETEST --------------------
                    if RetestBreakoutClient:
                        with master_retest_lock:
                            potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
                            active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
                            active_retest_ids = {acc.id for acc in active_retest_accounts}

                            for account_id, client_data in list(running_retest_client_threads.items()):
                                if account_id not in active_retest_ids or not client_data["instance"].is_running:
                                    client_data["instance"].is_running = False
                                    del running_retest_client_threads[account_id]

                            for account in active_retest_accounts:
                                if account.id not in running_retest_client_threads:
                                    try:
                                        client_instance = RetestBreakoutClient(account)
                                        if client_instance.is_running:
                                            future = executor.submit(client_instance.run)
                                            running_retest_client_threads[account.id] = {"future": future, "instance": client_instance}
                                            self.stdout.write(f"Started Retest for {account.user.username}")
                                    except Exception as exc: logger.error(f"Failed init Retest {account.id}: {exc}")

                    # -------------------- 5. OPTIONS --------------------
                    if OptionsTradingClient:
                        with master_option_lock:
                            potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
                            active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
                            active_option_ids = {acc.id for acc in active_option_accounts}

                            for account_id, client_data in list(running_option_client_threads.items()):
                                if account_id not in active_option_ids or not client_data["instance"].is_running:
                                    client_data["instance"].is_running = False
                                    del running_option_client_threads[account_id]

                            for account in active_option_accounts:
                                if account.id not in running_option_client_threads:
                                    try:
                                        client_instance = OptionsTradingClient(account)
                                        if client_instance.is_running:
                                            future = executor.submit(client_instance.run)
                                            running_option_client_threads[account.id] = {"future": future, "instance": client_instance}
                                            self.stdout.write(f"Started Options for {account.user.username}")
                                    except Exception as exc: logger.error(f"Failed init Options {account.id}: {exc}")

                except Exception as exc:
                    logger.error("ALGO: Error in main client management loop: %s", exc, exc_info=True)

                shutdown_event.wait(timeout=client_check_interval)

            # --- Global Shutdown ---
            self.stdout.write(self.style.SUCCESS("Shutting down all clients..."))
            
            for c in running_client_threads.values(): c["instance"].is_running = False
            for c in running_breakout_cash_threads.values(): c["instance"].running = False
            for c in running_breakdown_cash_threads.values(): c["instance"].running = False
            for c in running_retest_client_threads.values(): c["instance"].is_running = False
            for c in running_option_client_threads.values(): c["instance"].is_running = False
            
            self.stdout.write(self.style.SUCCESS("Engine Stopped."))