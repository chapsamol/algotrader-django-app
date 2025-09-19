# retest_breakout_engine.py
import json
import logging
import threading
import time
import math
from datetime import datetime, date, time as dt_time, timedelta
from typing import Optional

import pytz
import redis
import pandas as pd
from django.conf import settings
from django.db import transaction, OperationalError
from django.utils import timezone
from trading.models import Account, AlgoTrade, CandleStick
from .utils import get_kite, get_redis_connection
# Models (assumes same package layout; adjust import path if necessary)
try:
    # when running as part of Django app package
    from .data_preparation_engine import CandleDataEngine  # corrected filename
except Exception:
    # fallback (module name variations)
    from trading.models import Account, AlgoTrade, CandleStick
    from trading.data_preparation_engine import CandleDataEngine

from .utils import get_kite, get_redis_connection
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# --- Logger and Redis Client ---
rb_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()  # raise or return None depending on your util

# timezone
IST = pytz.timezone("Asia/Kolkata")


class RetestBreakoutClient:
    """
    Manages the Retest Breakout trading logic for a single user by consuming
    data from CandleDataEngine and executing safe, logged trades.
    """

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)
        # Singleton data engine
        self.candle_engine = CandleDataEngine()
        self.is_running = True
        self.lock = threading.Lock()
        self.ist = IST
        self.open_trades = {}  # id -> AlgoTrade
        self.last_settings_refresh = time.time()
        self.last_watermark_update_time = time.time()
        self.sharia_stocks = set(getattr(settings, "SHARIA_COMPLIANT_STOCKS", []))

        # Redis keys (date in IST)
        today_str = datetime.now(self.ist).date().isoformat()
        self.traded_symbols_key = f"retest_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"retest_limit_reached:{self.account.id}:{today_str}"
        self.daily_pnl_key = f"retest_daily_pnl:{self.account.id}:{today_str}"

        # Pubsub for order updates
        self.redis_pubsub = None
        try:
            if redis_client:
                self.redis_pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        except Exception as e:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to init redis pubsub: {e}")
            self.redis_pubsub = None

        self.order_update_channel = f"order_updates:{self.account.id}"

        # Validate critical config early
        if not redis_client:
            rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
            return

        if not all([
            getattr(self.account, "retest_capital", None) is not None,
            getattr(self.account, "retest_max_total_trades", None) is not None,
            getattr(self.account, "retest_max_buy_trades", None) is not None,
        ]):
            rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Account has invalid configuration. Disabling thread.")
            self.is_running = False
            return

        # Load currently open trades
        self.load_open_trades()

    # -------------------------
    # Redis helpers & locks
    # -------------------------
    def _acquire_symbol_lock(self, symbol: str, ttl: int = 5) -> bool:
        key = f"retest_place_lock:{self.account.id}:{symbol}"
        try:
            return bool(redis_client.set(key, "1", nx=True, ex=ttl))
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to set lock {key}")
            return False

    def _release_symbol_lock(self, symbol: str):
        try:
            redis_client.delete(f"retest_place_lock:{self.account.id}:{symbol}")
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to release lock for {symbol}")

    def _get_redis_set(self, key: str) -> set:
        """Safely return a Python set from Redis stored set values (handles bytes)."""
        try:
            rb_logger.debug(f"RETEST_BREAKOUT ({self.account.user.username}): Fetching Redis set {key}")
            if not redis_client.exists(key):
                return set()
            key_type = redis_client.type(key)
            # redis-py may return bytes or str depending on client
            if isinstance(key_type, bytes):
                key_type = key_type.decode('utf-8')
            if key_type != "set":
                rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): Key {key} is {key_type}, expected set. Deleting key.")
                redis_client.delete(key)
                return set()
            raw = redis_client.smembers(key) or set()
            decoded = {x.decode('utf-8') if isinstance(x, bytes) else x for x in raw}
            return decoded
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to fetch Redis set {key}")
            return set()

    def _safe_decr_trade_count(self):
        """Atomically decrement trade count but never below 0."""
        today_str = datetime.now(self.ist).date().isoformat()
        key = f"retest_trade_count:{self.account.id}:{today_str}"
        lua = """
        local k = KEYS[1]
        local cur = tonumber(redis.call('GET', k) or '0')
        if cur > 0 then
            redis.call('DECR', k)
            return 1
        end
        return 0
        """
        try:
            redis_client.eval(lua, 1, key)
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed safe decr for {key}.")

    # -------------------------
    # Load / state helpers
    # -------------------------
    def load_open_trades(self):
        """Load open trades from DB into memory cache."""
        try:
            open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='RETEST_BREAKOUT')
            self.open_trades = {trade.id: trade for trade in open_trades}
            rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Loaded {len(self.open_trades)} open trades.")
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to load open trades.")

    # -------------------------
    # Trade count and limits
    # -------------------------
    def check_and_increment_trade_count(self) -> bool:
        """
        Atomically check and increment trade count using Lua.
        Uses a single counter for total buys. If you need separate counters, adjust.
        """
        today_str = datetime.now(self.ist).date().isoformat()
        key = f"retest_trade_count:{self.account.id}:{today_str}"

        try:
            current_total = int(redis_client.get(key) or 0)
        except Exception:
            current_total = 0

        if current_total >= self.account.retest_max_total_trades or current_total >= self.account.retest_max_buy_trades:
            rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): Trade limit reached. Total: {current_total}/{self.account.retest_max_total_trades}, Buy: {current_total}/{self.account.retest_max_buy_trades}.")
            return False

        lua_script = """
        local key = KEYS[1]
        local current_count = tonumber(redis.call('GET', key) or '0')
        local max_total = tonumber(ARGV[1])
        local max_buy = tonumber(ARGV[2])

        if current_count < max_total and current_count < max_buy then
            redis.call('INCR', key)
            redis.call('EXPIRE', key, 86400)
            return 1
        end
        return 0
        """
        try:
            res = redis_client.eval(lua_script, 1, key, self.account.retest_max_total_trades, self.account.retest_max_buy_trades)
            return bool(res)
        except redis.exceptions.ConnectionError as e:
            rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Redis error checking trade count: {e}")
            return False
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Error running lua trade count script")
            return False

    # -------------------------
    # Order update listener (pubsub)
    # -------------------------
    def _listen_for_order_updates(self):
        """Listener thread for order updates published by WebSocket manager into Redis channels."""
        if not self.redis_pubsub:
            rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): Redis pubsub unavailable, skipping order listener.")
            return

        try:
            self.redis_pubsub.subscribe(self.order_update_channel)
            rb_logger.info(f"PUBSUB ({self.account.user.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            for message in self.redis_pubsub.listen():
                try:
                    if not message:
                        continue
                    # message['data'] may be bytes
                    raw = message.get('data')
                    if isinstance(raw, bytes):
                        try:
                            raw = raw.decode('utf-8')
                        except Exception:
                            raw = raw.decode('latin1', errors='ignore')

                    if not raw:
                        continue
                    order_data = json.loads(raw) if isinstance(raw, str) else order_data
                    order_id = order_data.get('order_id')
                    rb_logger.info(f"PUBSUB ({self.account.user.username}): Received update for order {order_id}: {order_data}")

                    # reconcile corresponding trade if any
                    trade_to_reconcile = next((t for t in self.open_trades.values() if getattr(t, "entry_order_id", None) == order_id or getattr(t, "exit_order_id", None) == order_id), None)

                    if trade_to_reconcile:
                        if trade_to_reconcile.status == 'PENDING_ENTRY':
                            # best-effort non-blocking reconcile
                            try:
                                self._reconcile_pending_entry(trade_to_reconcile.id)
                            except Exception:
                                rb_logger.exception(f"PUBSUB ({self.account.user.username}): Error reconciling pending entry for trade {trade_to_reconcile.id}")
                        elif trade_to_reconcile.status == 'PENDING_EXIT':
                            try:
                                self._reconcile_pending_exit(trade_to_reconcile.id)
                            except Exception:
                                rb_logger.exception(f"PUBSUB ({self.account.user.username}): Error reconciling pending exit for trade {trade_to_reconcile.id}")
                except Exception:
                    rb_logger.exception(f"PUBSUB ({self.account.user.username}): Error processing pubsub message: {message}")
        except Exception:
            rb_logger.exception(f"PUBSUB ({self.account.user.username}): Listener thread died unexpectedly.")

    # -------------------------
    # Trading primitives
    # -------------------------
    def place_trade(self, stock_symbol: str, ltp: float):
        """Full trade placement logic with safety checks and atomic DB updates."""
        if not self._acquire_symbol_lock(stock_symbol):
            rb_logger.debug(f"RETEST_BREAKOUT ({self.account.user.username}): Could not acquire lock for {stock_symbol}. Skipping.")
            return

        try:
            if not self.check_and_increment_trade_count():
                try:
                    redis_client.sadd(self.limit_reached_key, "TOTAL")
                except Exception:
                    pass
                return

            # Validate inputs and kite client
            if not self.kite:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Kite client not available. Cannot place trade for {stock_symbol}.")
                self._safe_decr_trade_count()
                return

            try:
                ltp_val = float(ltp)
            except Exception:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Invalid LTP for {stock_symbol}: {ltp}")
                self._safe_decr_trade_count()
                return

            try:
                quantity = math.floor(self.account.retest_capital / ltp_val) if ltp_val > 0 else 0
            except Exception as e:
                rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to compute quantity for {stock_symbol}: {e}")
                self._safe_decr_trade_count()
                return

            if quantity <= 0:
                rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Computed quantity 0 for {stock_symbol} with ltp {ltp_val} and capital {self.account.retest_capital}. Skipping.")
                self._safe_decr_trade_count()
                return

            order_id = None
            trade = None

            try:
                # Create DB record + place order inside transaction where appropriate
                with transaction.atomic():
                    trade = AlgoTrade.objects.create(
                        account=self.account,
                        symbol=stock_symbol,
                        transaction_type='BUY',
                        quantity=quantity,
                        entry_price=ltp_val,
                        status='PENDING_ENTRY',
                        trade_type='RETEST_BREAKOUT'
                    )

                    # increment DB counter
                    self.account.retest_trades_today = getattr(self.account, "retest_trades_today", 0) + 1
                    self.account.save(update_fields=['retest_trades_today'])

                    # Place the order (safely pull constants from kite if they exist)
                    try:
                        variety = getattr(self.kite, "VARIETY_REGULAR", None) or getattr(self.kite, "VARIETY_", "regular")
                        exchange = getattr(self.kite, "EXCHANGE_NSE", None) or "NSE"
                        product = getattr(self.kite, "PRODUCT_MIS", None) or "MIS"
                        order_type = getattr(self.kite, "ORDER_TYPE_MARKET", None) or "MARKET"
                        # place order call
                        order_id = self.kite.place_order(
                            variety=variety,
                            exchange=exchange,
                            tradingsymbol=stock_symbol,
                            transaction_type='BUY',
                            quantity=quantity,
                            product=product,
                            order_type=order_type
                        )
                        # Some clients return an int, some string - store as string
                        trade.entry_order_id = str(order_id)
                        trade.save(update_fields=['entry_order_id'])
                    except Exception as e:
                        # Fail the DB entry to avoid orphan PENDING_ENTRY with no order
                        rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Kite place_order failed for {stock_symbol}: {e}")
                        # Mark trade as FAILED
                        trade.status = 'FAILED'
                        trade.save(update_fields=['status'])
                        self._safe_decr_trade_count()
                        return

            except Exception as e:
                rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Error creating DB record or placing order for {stock_symbol}: {e}")
                self._safe_decr_trade_count()
                return

            try:
                # Mark traded symbol in redis
                redis_client.sadd(self.traded_symbols_key, stock_symbol)
            except Exception:
                rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to add {stock_symbol} to traded set.")

            # Log success and keep in-memory mapping for reconciliation later (PENDING_ENTRY until reconciled)
            if trade:
                self.open_trades[trade.id] = trade
            rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Placed trade for {stock_symbol}, order_id={order_id}, trade_id={getattr(trade,'id',None)}")

        finally:
            self._release_symbol_lock(stock_symbol)

    def _cancel_order_if_any(self, order_id):
        if not order_id:
            return
        try:
            self.kite.cancel_order(variety=getattr(self.kite, 'VARIETY_REGULAR', 'regular'), order_id=order_id)
            rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Cancelled leftover order {order_id}.")
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to cancel order {order_id}.")

    def exit_trade(self, trade: AlgoTrade, reason: str):
        """Place an exit (market) for an open trade using filled_quantity; handle quick closes if unfilled."""
        lock_key = f"retest_exit_lock_{trade.id}"
        try:
            got = redis_client.set(lock_key, 'locked', nx=True, ex=60)
        except Exception:
            got = False
        if not got:
            rb_logger.debug(f"RETEST_BREAKOUT ({self.account.user.username}): Could not acquire exit lock for trade {trade.id}")
            return

        try:
            if getattr(trade, "filled_quantity", 0) == 0:
                # nothing filled: mark closed
                trade.status = 'CLOSED'
                trade.save(update_fields=['status'])
                self.open_trades.pop(trade.id, None)
                rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Trade {trade.id} had no fills, marked CLOSED.")
                return

            # place market sell for filled quantity
            try:
                order_id = self.kite.place_order(
                    variety=getattr(self.kite, 'VARIETY_REGULAR', 'regular'),
                    exchange=getattr(self.kite, 'EXCHANGE_NSE', 'NSE'),
                    tradingsymbol=trade.symbol,
                    transaction_type='SELL',
                    quantity=trade.filled_quantity,
                    product=getattr(self.kite, 'PRODUCT_MIS', 'MIS'),
                    order_type=getattr(self.kite, 'ORDER_TYPE_MARKET', 'MARKET')
                )
                trade.status = 'PENDING_EXIT'
                trade.exit_order_id = str(order_id)
                trade.save(update_fields=['status', 'exit_order_id'])
                self.open_trades[trade.id] = trade
                rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): EXIT PLACED for {trade.symbol} due to {reason}, Order ID: {order_id}")
            except Exception:
                rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to place exit for trade {trade.id}. Releasing lock.")
                redis_client.delete(lock_key)
        finally:
            # do not delete lock yet; _reconcile_pending_exits will delete when exit confirmed
            pass

    # -------------------------
    # Reconciliation logic
    # -------------------------
    def reconcile_trades(self):
        """Public reconciliation entrypoint"""
        self._reconcile_pending_entries()
        self._reconcile_pending_exits()

    def _reconcile_pending_entries(self):
        """Check pending entry orders for fills / rejections and update DB/ in-memory state."""
        pending_entry_ids = list(AlgoTrade.objects.filter(account=self.account, status='PENDING_ENTRY', trade_type='RETEST_BREAKOUT').values_list('id', flat=True))
        for trade_id in pending_entry_ids:
            try:
                trade = AlgoTrade.objects.get(id=trade_id)
                if not trade.entry_order_id:
                    continue
                try:
                    order_history = self.kite.order_history(trade.entry_order_id)
                except Exception:
                    rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): kite.order_history failed for entry_order_id {trade.entry_order_id}")
                    continue

                if not order_history:
                    continue
                last_order = order_history[-1]
                status = last_order.get('status')
                if status == 'COMPLETE':
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_ENTRY':
                            continue
                        trade.status = 'OPEN'
                        trade.entry_price = last_order.get('average_price') or trade.entry_price
                        trade.filled_quantity = last_order.get('filled_quantity') or trade.filled_quantity
                        trade.high_water_mark = trade.entry_price
                        trade.low_water_mark = trade.entry_price
                        trade.save()
                    self.open_trades[trade.id] = trade
                    rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Reconciled entry for trade {trade.id} -> OPEN.")
                elif status in ['REJECTED', 'CANCELLED', 'FAILED']:
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_ENTRY':
                            continue
                        trade.status = 'FAILED'
                        trade.save()
                    self._safe_decr_trade_count()
                    rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): Entry order for trade {trade.id} -> FAILED.")
            except Exception:
                rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Error reconciling entry trade id {trade_id}")

    def _reconcile_pending_exits(self):
        pending_exit_ids = list(AlgoTrade.objects.filter(account=self.account, status='PENDING_EXIT', trade_type='RETEST_BREAKOUT').values_list('id', flat=True))
        for trade_id in pending_exit_ids:
            try:
                trade = AlgoTrade.objects.get(id=trade_id)
                if not trade.exit_order_id:
                    continue
                try:
                    order_history = self.kite.order_history(trade.exit_order_id)
                except Exception:
                    rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): kite.order_history failed for exit_order_id {trade.exit_order_id}")
                    continue

                if not order_history:
                    continue
                last_order = order_history[-1]
                status = last_order.get('status')
                if status == 'COMPLETE':
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_EXIT':
                            continue
                        trade.status = 'CLOSED'
                        trade.exit_price = last_order.get('average_price') or trade.exit_price
                        trade.exit_time = timezone.now()
                        trade.pnl = (trade.exit_price - trade.entry_price) * (trade.filled_quantity or 0)
                        trade.save()
                    self.open_trades.pop(trade.id, None)
                    try:
                        redis_client.delete(f"retest_exit_lock_{trade.id}")
                    except Exception:
                        pass
                    rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Reconciled exit for trade {trade.id} -> CLOSED. PnL: {trade.pnl:.2f}")
                elif status in ['REJECTED', 'CANCELLED', 'FAILED']:
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_EXIT':
                            continue
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                    self.open_trades[trade.id] = trade
                    try:
                        redis_client.delete(f"retest_exit_lock_{trade.id}")
                    except Exception:
                        pass
                    rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): Exit for trade {trade.id} failed; reverted to OPEN.")
            except Exception:
                rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Error reconciling exit trade id {trade_id}")

    # -------------------------
    # Monitoring and exit checks
    # -------------------------
    def monitor_open_trades(self):
        """Checks open trades for TSL / SL / Target and EMA-based exit signals."""
        if not self.open_trades:
            return

        live_data_raw = redis_client.get('live_ohlc_data')
        live_data = {}
        try:
            if live_data_raw:
                if isinstance(live_data_raw, bytes):
                    live_data_raw = live_data_raw.decode('utf-8')
                live_data = json.loads(live_data_raw) if live_data_raw else {}
        except Exception:
            rb_logger.exception("RETEST_BREAKOUT: Failed to parse live_ohlc_data for monitor_open_trades; skipping.")

        for trade_id, trade in list(self.open_trades.items()):
            stock_live_data = live_data.get(trade.symbol, {})
            if not stock_live_data:
                continue
            current_ltp = stock_live_data.get('ltp')
            if current_ltp is None:
                continue

            # standard TSL/SL/Target logic
            if trade.transaction_type == 'BUY':
                try:
                    trade.high_water_mark = max(getattr(trade, 'high_water_mark', trade.entry_price or 0), current_ltp)
                except Exception:
                    trade.high_water_mark = current_ltp

                trailing_sl = (trade.high_water_mark or trade.entry_price) * (1 - (self.account.retest_tsl_percentage or 0) / 100)
                stop_loss = (trade.entry_price or 0) * (1 - (self.account.retest_sl_percentage or 0) / 100)
                target = (trade.entry_price or 0) * (1 + (self.account.retest_target_percentage or 0) / 100)

                should_exit, reason = False, ""
                if current_ltp <= trailing_sl:
                    should_exit, reason = True, "Trailing SL Hit"
                elif current_ltp <= stop_loss:
                    should_exit, reason = True, "Stop Loss Hit"
                elif current_ltp >= target:
                    should_exit, reason = True, "Target Hit"

                if should_exit:
                    rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Standard exit for {trade.symbol}. Reason: {reason}")
                    self.exit_trade(trade, reason)
                    continue

            # EMA-based exit
            candles_df = self.candle_engine.get_candles(trade.symbol, self.account.retest_timeframe)
            ema_value = self.candle_engine.get_ema(trade.symbol, self.account.retest_timeframe)

            if candles_df is None or ema_value is None or len(candles_df) < 2:
                continue

            try:
                last_candle = candles_df.iloc[-1]
                prev_candle = candles_df.iloc[-2]
                is_prev_bullish = float(prev_candle['close']) > float(prev_candle['open'])
                is_prev_above_ema = float(prev_candle['close']) > float(ema_value)
                is_current_ltp_below_prev_low = float(current_ltp) < float(prev_candle['low'])
            except Exception:
                continue

            if is_prev_bullish and is_prev_above_ema and is_current_ltp_below_prev_low:
                rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): EMA-based exit for {trade.symbol}. Exiting position.")
                self.exit_trade(trade, "EMA Crossover Exit")
                continue

        self._check_pnl_exit_conditions()
        self._batch_update_watermarks()

    def _check_pnl_exit_conditions(self):
        """Check daily PnL targets and exit all if reached."""
        if not getattr(self.account, "retest_pnl_exit_enabled", False):
            return

        today = date.today()
        start_of_day = timezone.make_aware(datetime.combine(today, dt_time.min))
        closed_trades = AlgoTrade.objects.filter(
            account=self.account,
            status='CLOSED',
            trade_type='RETEST_BREAKOUT',
            exit_time__gte=start_of_day
        )
        realized_pnl = sum((t.pnl or 0) for t in closed_trades)

        unrealized_pnl = 0
        open_trades_list = list(self.open_trades.values())

        live_data_raw = redis_client.get('live_ohlc_data')
        try:
            if live_data_raw:
                if isinstance(live_data_raw, bytes):
                    live_data_raw = live_data_raw.decode('utf-8')
                live_data = json.loads(live_data_raw)
            else:
                live_data = {}
        except Exception:
            live_data = {}

        for trade in open_trades_list:
            stock_live_data = live_data.get(trade.symbol, {})
            ltp = stock_live_data.get('ltp', trade.entry_price)
            if ltp is not None and trade.entry_price is not None:
                try:
                    pnl = (float(ltp) - float(trade.entry_price)) * (trade.filled_quantity or 0)
                except Exception:
                    pnl = 0
                unrealized_pnl += pnl

        net_pnl = realized_pnl + unrealized_pnl
        profit_target = (self.account.retest_capital or 0) * (self.account.retest_pnl_profit_target or 0) / 100.0
        stop_loss = -1 * (self.account.retest_capital or 0) * (self.account.retest_pnl_stop_loss or 0) / 100.0

        should_exit_all, reason = False, ""
        if profit_target > 0 and net_pnl >= profit_target:
            should_exit_all, reason = True, f"Daily Profit Target of {profit_target:.2f} Reached"
        elif stop_loss < 0 and net_pnl <= stop_loss:
            should_exit_all, reason = True, f"Daily Stop Loss of {stop_loss:.2f} Reached"

        if should_exit_all:
            rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            try:
                redis_client.sadd(self.limit_reached_key, 'TOTAL')
            except Exception:
                pass
            for trade in open_trades_list:
                try:
                    self.exit_trade(trade, reason)
                except Exception:
                    rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to exit trade {trade.id} during bulk exit")

    def _batch_update_watermarks(self):
        """Optional: periodically persist watermarks to DB to avoid data loss on restart."""
        now_ts = time.time()
        if now_ts - self.last_watermark_update_time < 30:
            return
        try:
            for trade in list(self.open_trades.values()):
                try:
                    # persist high/low watermarks for open trades to DB
                    trade.refresh_from_db()
                    trade.high_water_mark = getattr(trade, "high_water_mark", trade.entry_price)
                    trade.low_water_mark = getattr(trade, "low_water_mark", trade.entry_price)
                    trade.save(update_fields=['high_water_mark', 'low_water_mark'])
                except Exception:
                    rb_logger.debug(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to persist watermark for trade {trade.id}")
            self.last_watermark_update_time = now_ts
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Error in _batch_update_watermarks")

    # -------------------------
    # Candidates/filtering
    # -------------------------
    def _filter_candidates(self, candidates: list) -> list:
        """Apply filters to candidate list from Redis (top_gainers or dedicated key)."""
        if not candidates:
            return []

        # Sector filter
        if getattr(self.account, "retest_use_sector_filter", False):
            sectors_raw = redis_client.get('top_sectors')
            try:
                sectors = json.loads(sectors_raw) if sectors_raw else []
            except Exception:
                sectors = []
            allowed_sectors = {s.get('symbol') for s in sectors[:self.account.retest_top_n_sectors]}
            candidates = [c for c in candidates if c.get('sector') in allowed_sectors]

        # Percentage change minimum threshold (keep gainers)
        threshold = getattr(self.account, "retest_gainer_change_threshold", 0)
        candidates = [c for c in candidates if 'change' in c and c['change'] >= threshold]

        # Sharia filter
        if getattr(self.account, "retest_use_sharia_compliant_stocks", False):
            candidates = [c for c in candidates if c.get('symbol') in self.sharia_stocks]

        rb_logger.debug(f"RETEST_BREAKOUT ({self.account.user.username}): Candidates after filtering: {len(candidates)}")
        return candidates

    # -------------------------
    # Main run loop
    # -------------------------
    def daily_reset(self):
        """
        Reset Redis/day counters if a new trading day detected.
        """
        today_in_india = datetime.now(self.ist).date()
        try:
            self.account.refresh_from_db()
            if getattr(self.account, "retest_last_trade_date", None) != today_in_india:
                rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): New trading day detected; performing reset.")
                with transaction.atomic():
                    self.account.retest_last_trade_date = today_in_india
                    self.account.retest_trades_today = 0
                    self.account.save(update_fields=['retest_last_trade_date', 'retest_trades_today'])

                # Reset redis keys for the new day
                try:
                    redis_client.delete(self.limit_reached_key)
                    redis_client.set(self.daily_pnl_key, 0, ex=86400)
                    redis_client.set(f"retest_trade_count:{self.account.id}:{today_in_india.isoformat()}", 0)
                    redis_client.delete(self.traded_symbols_key)
                    # initialize set with transient value to ensure the key exists as a set
                    redis_client.sadd(self.traded_symbols_key, "init")
                    redis_client.srem(self.traded_symbols_key, "init")
                    redis_client.expire(self.traded_symbols_key, 86400)
                except Exception:
                    rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to reset Redis keys for new day.")

                self.load_open_trades()
            else:
                # sync redis if process restarted
                try:
                    redis_client.setnx(self.daily_pnl_key, 0)
                    redis_client.expire(self.daily_pnl_key, 86400)
                    redis_client.set(f"retest_trade_count:{self.account.id}:{today_in_india.isoformat()}", self.account.retest_trades_today)
                except Exception:
                    rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Failed to sync redis keys during daily_reset.")
        except Exception:
            rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): daily_reset failed.")

    def run(self):
        """Main client run loop. Starts order listener, checks websocket status, finds candidates and places trades."""
        rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Starting thread.")
        # start pubsub listener thread
        if self.redis_pubsub:
            order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
            order_listener_thread.start()

        while self.is_running:
            try:
                self.daily_reset()
                now_ist_time = datetime.now(self.ist).time()

                websocket_status = redis_client.get('websocket_status')
                status_str = websocket_status.decode('utf-8') if isinstance(websocket_status, bytes) else websocket_status
                rb_logger.debug(f"RETEST_BREAKOUT ({self.account.user.username}): websocket_status raw={websocket_status} decoded={status_str}")
                if not status_str or status_str != 'connected':
                    rb_logger.warning(f"RETEST_BREAKOUT ({self.account.user.username}): Central WebSocket not connected. Waiting...")
                    time.sleep(5)
                    continue

                # check trading window (account has start/end times as time objects)
                if not (getattr(self.account, "retest_start_time", dt_time(9, 15)) <= now_ist_time <= getattr(self.account, "retest_end_time", dt_time(15, 30))):
                    time.sleep(10)
                    continue

                # reconcile pending orders
                self.reconcile_trades()
                self._check_pnl_exit_conditions()

                top_gainers_raw = redis_client.get('top_gainers')
                try:
                    top_gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
                except Exception:
                    top_gainers = []
                if not top_gainers:
                    rb_logger.debug(f"RETEST_BREAKOUT ({self.account.user.username}): No top_gainers available; sleeping.")
                    time.sleep(5)
                    continue

                # filter candidates
                filtered_candidates = self._filter_candidates(top_gainers)
                if not filtered_candidates:
                    time.sleep(5)
                    continue

                traded_today = self._get_redis_set(self.traded_symbols_key)

                for stock in filtered_candidates:
                    stock_symbol = stock.get('symbol')
                    if not stock_symbol:
                        continue
                    if stock_symbol in traded_today:
                        continue

                    candles = self.candle_engine.get_candles(stock_symbol, getattr(self.account, "retest_timeframe", 5))
                    if candles is None or len(candles) < 2:
                        continue

                    live_ohlc_data = redis_client.get('live_ohlc_data')
                    stock_live_data = {}
                    try:
                        if live_ohlc_data:
                            if isinstance(live_ohlc_data, bytes):
                                live_ohlc_data = live_ohlc_data.decode('utf-8')
                            live_ohlc_data_json = json.loads(live_ohlc_data)
                            stock_live_data = live_ohlc_data_json.get(stock_symbol, {}) if live_ohlc_data_json else {}
                    except Exception:
                        rb_logger.debug(f"RETEST_BREAKOUT ({self.account.user.username}): Could not parse live_ohlc_data when evaluating {stock_symbol}")
                        continue

                    current_ltp = stock_live_data.get('ltp')
                    day_high = stock_live_data.get('high')

                    if current_ltp is None or day_high is None:
                        continue

                    prev_candle = candles.iloc[-2]
                    last_candle = candles.iloc[-1]

                    try:
                        is_bullish_retest = float(last_candle['low']) > float(prev_candle['low']) and float(last_candle['high']) > float(prev_candle['high'])
                    except Exception:
                        continue

                    # signal requires bullish retest AND breakout above day_high
                    if is_bullish_retest and float(current_ltp) > float(day_high):
                        rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Found valid signal & breakout for {stock_symbol}. Placing trade.")
                        # place trade (will check limits, quantities, locks)
                        self.place_trade(stock_symbol, current_ltp)

                # monitor / manage open trades
                self.monitor_open_trades()
                time.sleep(5)

            except Account.DoesNotExist:
                rb_logger.error(f"RETEST_BREAKOUT ({self.account.user.username}): Account no longer exists. Stopping thread.")
                self.is_running = False
            except Exception:
                rb_logger.exception(f"RETEST_BREAKOUT ({self.account.user.username}): Unhandled error in run loop. Sleeping then continuing.")
                time.sleep(10)

        rb_logger.info(f"RETEST_BREAKOUT ({self.account.user.username}): Thread stopped.")
