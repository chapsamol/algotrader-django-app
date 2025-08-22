# trading/option_trading_engine.py

import logging
import threading
import time
import json
import pytz
import math
from datetime import datetime, date, time as dt_time, timedelta, datetime as dt_datetime
from django.conf import settings
from .models import Account, AlgoTrade
from .utils import get_kite, get_strike_step, get_redis_connection, round_to_tick
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, NetworkException, OrderException
from django.db import transaction, OperationalError
from django.utils import timezone

# --- Logger and Redis Client ---
ot_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Constants ---
CHASE_THRESHOLD_SECONDS = 15
MAX_CHASES = 3


class OptionsTradingClient:
    """
    Manages all live options trading logic for a single user account,
    with robust error handling, limit order management, and state reconciliation.
    """

    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.is_running = True
        self.lock = threading.Lock()
        self.ist = pytz.timezone('Asia/Kolkata')
        self.nfo_instruments = []
        self.open_trades_cache = {}
        self.last_settings_refresh = time.time()
        self.last_watermark_update_time = time.time()

        # --- Redis Keys ---
        today_str = datetime.now(self.ist).date().isoformat()
        self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
        self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
        self.exiting_trades_key = f"option_exiting_trades:{self.account.id}"

        # instance reference to redis to simplify testing
        self.redis = redis_client

        # basic validations
        if not self.redis:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
        elif not all([
            getattr(self.account, 'option_wallet', 0) and self.account.option_wallet > 0,
            getattr(self.account, 'option_lots', 0) and self.account.option_lots > 0,
            getattr(self.account, 'option_max_total_trades', 0) and self.account.option_max_total_trades > 0
        ]):
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Account has invalid trading configuration (e.g., wallet or limits are zero). Disabling thread.")
            self.is_running = False

    def initialize(self):
        """
        Prepares the client for trading. ALWAYS returns (True, "") on success,
        or (False, "<reason>") on failure. Never returns None.
        """
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Initializing engine...")
        try:
            # Basic kite presence check
            if not self.kite:
                reason = "Kite client missing (get_kite returned falsy)"
                ot_logger.error(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            # Fetch instruments (guard token/network errors)
            try:
                self.nfo_instruments = self.kite.instruments("NFO")
            except Exception as e:
                reason = f"kite.instruments() raised: {type(e).__name__}: {e}"
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            if not self.nfo_instruments:
                reason = "kite.instruments('NFO') returned empty"
                ot_logger.error(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            ot_logger.info(f"OPTIONS ({self.account.user.username}): Fetched {len(self.nfo_instruments)} NFO instruments.")

            # DB/Redis sync
            try:
                self._sync_option_trade_counts_from_db()
            except Exception as e:
                reason = f"_sync_option_trade_counts_from_db failed: {type(e).__name__}: {e}"
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            try:
                self.load_open_trades()
            except Exception as e:
                reason = f"load_open_trades failed: {type(e).__name__}: {e}"
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            ot_logger.info(f"OPTIONS ({self.account.user.username}): Initialization complete.")
            return True, ""

        except Exception as e:
            # Final catch-all: always return tuple
            reason = f"Unexpected initialization error: {type(e).__name__}: {e}"
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
            return False, reason

    def _sync_option_trade_counts_from_db(self):
        """Syncs daily option trade counts from the database to Redis on startup for persistence."""
        today_in_india = datetime.now(self.ist).date()
        self.account.refresh_from_db()

        if self.account.option_last_trade_date != today_in_india:
            self.account.option_last_trade_date = today_in_india
            self.account.option_call_trades_today = 0
            self.account.option_put_trades_today = 0
            self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
            try:
                self.redis.delete(self.limit_reached_key)
            except Exception:
                ot_logger.exception("OPTIONS: Failed to delete limit_reached_key in redis during sync.")
            ot_logger.info(f"OPTIONS ({self.account.user.username}): New day. Resetting persistent option trade counts.")

        pipe = self.redis.pipeline()
        pipe.set(f"option_trade_count:{self.account.id}:{today_in_india.isoformat()}:CE", self.account.option_call_trades_today)
        pipe.set(f"option_trade_count:{self.account.id}:{today_in_india.isoformat()}:PE", self.account.option_put_trades_today)
        pipe.setnx(self.wallet_key, self.account.option_wallet)
        pipe.expire(self.wallet_key, 86400)
        pipe.execute()
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Synced option counts from DB (CALL: {self.account.option_call_trades_today}, PUT: {self.account.option_put_trades_today}).")

    def load_open_trades(self):
        """Loads open option trades from the DB into the cache."""
        open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='OPTION')
        self.open_trades_cache = {trade.id: trade for trade in open_trades}
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Loaded {len(self.open_trades_cache)} open option trades.")

    def find_option_contract(self, underlying_symbol, ltp, option_type):
        """Finds the appropriate option contract based on user settings."""
        contracts = [i for i in self.nfo_instruments if i.get('name') == underlying_symbol and i.get('instrument_type') == option_type]
        if not contracts:
            return None, None
        today = date.today()
        possible_expiries = sorted([c['expiry'] for c in contracts if c['expiry'] >= today])
        if not possible_expiries:
            return None, None
        expiry = possible_expiries[0]
        contracts_for_expiry = [c for c in contracts if c['expiry'] == expiry]
        if not contracts_for_expiry:
            return None, None
        strike_step = get_strike_step(ltp)
        percentage_move = self.account.option_strike_percentage / 100.0
        target_price = ltp * (1 + percentage_move if option_type == 'CE' else 1 - percentage_move)
        target_strike = round(target_price / strike_step) * strike_step
        for c in contracts_for_expiry:
            if c.get('strike') == target_strike:
                return c.get('tradingsymbol'), c.get('lot_size')
        return None, None

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with retry logic."""
        return self.kite.place_order(**kwargs)

    def _safe_decr_trade_count(self, option_type):
        key = f"option_trade_count:{self.account.id}:{date.today().isoformat()}:{option_type}"
        try:
            # Redis DECR is integer-only; guard against missing key
            if self.redis.exists(key):
                self.redis.decr(key)
            else:
                self.redis.set(key, 0)
        except Exception:
            ot_logger.exception("OPTIONS: Failed to safely decr trade count in redis.")

    def _safe_decrement_wallet(self, amount):
        try:
            cur = float(self.redis.get(self.wallet_key) or 0)
            new = max(0.0, cur - float(amount))
            self.redis.set(self.wallet_key, new)
        except Exception:
            ot_logger.exception("OPTIONS: Failed to safely decrement wallet in redis.")

    def check_and_increment_trade_count(self, option_type):
        """Atomically checks and increments trade count in Redis using a Lua script."""
        today_str = datetime.now(self.ist).date().isoformat()
        key = f"option_trade_count:{self.account.id}:{today_str}:{option_type}"
        max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        lua_script = """
        local key = KEYS[1]
        local max_trades = tonumber(ARGV[1])
        local count = redis.call('GET', key)
        count = count and tonumber(count) or 0
        if count < max_trades then
            redis.call('INCR', key)
            return 1
        end
        return 0
        """
        try:
            result = self.redis.eval(lua_script, 1, key, max_trades)
            return bool(result)
        except Exception as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis error checking trade count: {e}")
            return False

    def check_and_place_trade(self, stock, option_type):
        """Checks all conditions and executes a trade using a smart limit order."""
        with self.lock:
            try:
                limit_flags = self.redis.smembers(self.limit_reached_key) or set()
            except Exception:
                limit_flags = set()

            if 'TOTAL' in limit_flags or option_type in limit_flags or 'PNL_EXIT' in limit_flags:
                return

            if not self.check_and_increment_trade_count(option_type):
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): {option_type} trade limit reached.")
                try:
                    self.redis.sadd(self.limit_reached_key, option_type)
                except Exception:
                    ot_logger.exception("OPTIONS: Failed to add limit flag to redis.")
                return

            option_symbol, lot_size = self.find_option_contract(stock.get('symbol'), stock.get('ltp'), option_type)
            if not option_symbol:
                self._safe_decr_trade_count(option_type)
                return

            try:
                quote = self.kite.quote(f"NFO:{option_symbol}")
                market_depth = quote.get(f"NFO:{option_symbol}", {}).get('depth', {}).get('sell')
                if not market_depth:
                    raise Exception("No sellers available, option is illiquid.")

                ask_price = market_depth[0].get('price')
                if not ask_price or ask_price == 0:
                    raise Exception("Ask price is zero.")

                limit_price = round_to_tick(ask_price * 1.01)

                required_capital = limit_price * lot_size * self.account.option_lots
                if float(self.redis.get(self.wallet_key) or 0) < required_capital:
                    self._safe_decr_trade_count(option_type)
                    ot_logger.warning(f"OPTIONS ({self.account.user.username}): Insufficient wallet for {option_symbol}.")
                    return

                quantity = lot_size * self.account.option_lots
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                    quantity=quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
                )

                with transaction.atomic():
                    AlgoTrade.objects.create(
                        account=self.account, symbol=option_symbol, transaction_type='BUY',
                        trade_type='OPTION', quantity=quantity,
                        entry_order_id=order_id, status='PENDING_ENTRY'
                    )
                    if option_type == 'CE':
                        self.account.option_call_trades_today += 1
                    else:
                        self.account.option_put_trades_today += 1
                    self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])

                try:
                    self.redis.sadd(self.traded_symbols_key, stock.get('symbol'))
                except Exception:
                    ot_logger.exception("OPTIONS: Failed to add traded symbol to redis.")

                ot_logger.info(f"OPTIONS ENTRY PLACED ({self.account.user.username}): For {option_symbol}, Order ID: {order_id}")

            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Error during trade placement for {option_symbol}: {e}", exc_info=True)
                self._safe_decr_trade_count(option_type)

    def monitor_open_trades(self):
        """Monitors all open positions for exit conditions."""
        if not self.open_trades_cache:
            return

        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if not open_trades:
            return

        ot_logger.info(f"OPTIONS ({self.account.user.username}): Monitoring {len(open_trades)} open positions.")
        symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]

        try:
            quotes = self.kite.ltp(symbols_to_check)
        except Exception:
            return

        for trade in open_trades:
            ltp_data = quotes.get(f"NFO:{trade.symbol}")
            if not ltp_data:
                continue

            current_ltp = ltp_data.get('last_price', trade.entry_price)
            trade.high_water_mark = max(trade.high_water_mark or current_ltp, current_ltp)

            target = trade.entry_price * (1 + self.account.option_target_percentage / 100)
            stop_loss = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
            trailing_sl = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)

            should_exit, reason = False, ""
            if current_ltp >= target:
                should_exit, reason = True, "Target Hit"
            elif current_ltp <= stop_loss:
                should_exit, reason = True, "Stop Loss Hit"
            elif current_ltp <= trailing_sl:
                should_exit, reason = True, "Trailing SL Hit"

            if should_exit:
                self.exit_trade(trade, current_ltp, reason)

    def exit_trade(self, trade, exit_price, reason):
        """Places a smart limit exit order and marks the trade as PENDING_EXIT."""
        lock_key = f"option_exit_lock:{trade.id}"
        if self.redis.set(lock_key, 'locked', nx=True, ex=60):
            try:
                quote = self.kite.quote(f"NFO:{trade.symbol}")
                market_depth = quote.get(f"NFO:{trade.symbol}", {}).get('depth', {}).get('buy')
                if not market_depth:
                    raise Exception("No buyers available, option is illiquid.")

                bid_price = market_depth[0].get('price')
                limit_price = round_to_tick(bid_price * 0.99)

                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_SELL,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
                )

                with transaction.atomic():
                    trade.status = 'PENDING_EXIT'
                    trade.exit_order_id = order_id
                    trade.save()

                self.open_trades_cache[trade.id] = trade
                try:
                    self.redis.sadd(self.exiting_trades_key, trade.id)
                except Exception:
                    ot_logger.exception("OPTIONS: Failed to add exiting trade to redis.")

                ot_logger.info(f"OPTIONS EXIT PLACED ({self.account.user.username}): For {trade.symbol} due to {reason}.")

            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}")
                self.redis.delete(lock_key)

    @transaction.atomic
    def reconcile_trades(self):
        """Periodically reconciles PENDING trades, handling fills, failures, and chasing orders."""
        self._reconcile_pending_entries()
        self._reconcile_pending_exits()

    def _reconcile_pending_entries(self):
        pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY', trade_type='OPTION')
        for trade in pending_entries:
            try:
                order_history = self.kite.order_history(trade.entry_order_id)
                if not order_history:
                    continue

                last_order = order_history[-1]
                if last_order.get('status') == 'COMPLETE':
                    trade.status = 'OPEN'
                    trade.entry_price = last_order.get('average_price')
                    trade.high_water_mark = trade.entry_price
                    trade.save()
                    self.open_trades_cache[trade.id] = trade
                    executed_capital = trade.entry_price * trade.quantity
                    self._safe_decrement_wallet(executed_capital)
                    ot_logger.info(f"OPTIONS RECONCILED ({self.account.user.username}): {trade.symbol} to OPEN.")
                elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                    trade.status = 'FAILED'
                    trade.save()
                    trade_type_flag = 'CE' if 'CE' in trade.symbol else 'PE'
                    self._safe_decr_trade_count(trade_type_flag)
                    ot_logger.warning(f"OPTIONS RECONCILED ({self.account.user.username}): Entry for {trade.symbol} FAILED.")
                elif last_order.get('status') == 'OPEN':
                    self._chase_order(trade, 'ENTRY')
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}", exc_info=True)

    def _reconcile_pending_exits(self):
        pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT', trade_type='OPTION')
        for trade in pending_exits:
            try:
                order_history = self.kite.order_history(trade.exit_order_id)
                if not order_history:
                    continue

                last_order = order_history[-1]
                if last_order.get('status') == 'COMPLETE':
                    trade.status = 'CLOSED'
                    trade.exit_price = last_order.get('average_price')
                    trade.exit_time = timezone.now()
                    trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                    trade.save()

                    self.open_trades_cache.pop(trade.id, None)
                    try:
                        self.redis.srem(self.exiting_trades_key, trade.id)
                    except Exception:
                        ot_logger.exception("OPTIONS: Failed to remove exiting trade from redis.")
                    self.redis.delete(f"option_exit_lock:{trade.id}")
                    ot_logger.info(f"OPTIONS RECONCILED ({self.account.user.username}): Exit for {trade.symbol} to CLOSED. PnL: {trade.pnl:.2f}")
                elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                    trade.save()
                    self.open_trades_cache[trade.id] = trade
                    try:
                        self.redis.srem(self.exiting_trades_key, trade.id)
                    except Exception:
                        ot_logger.exception("OPTIONS: Failed to remove exiting trade from redis.")
                    self.redis.delete(f"option_exit_lock:{trade.id}")
                    ot_logger.warning(f"OPTIONS RECONCILED ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
                elif last_order.get('status') == 'OPEN':
                    self._chase_order(trade, 'EXIT')
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}", exc_info=True)

    def _chase_order(self, trade, order_type):
        """Handles the logic for cancelling and replacing a pending order."""
        time_ref = trade.entry_time if order_type == 'ENTRY' else getattr(trade, 'updated_at', trade.entry_time)
        time_since_placed = timezone.now() - time_ref
        if time_since_placed < timedelta(seconds=CHASE_THRESHOLD_SECONDS):
            return

        ot_logger.warning(f"OPTIONS ({self.account.user.username}): {order_type} for {trade.symbol} pending >{CHASE_THRESHOLD_SECONDS}s. Chasing order.")
        chase_key = f"option_chase:{order_type}:{trade.id}"
        try:
            chase_count = int(self.redis.get(chase_key) or 0)
        except Exception:
            chase_count = 0

        if chase_count >= MAX_CHASES:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Max chase attempts reached for {trade.symbol}. Marking as FAILED.")
            trade.status = 'FAILED'
            trade.save()
            if order_type == 'ENTRY':
                trade_type_flag = 'CE' if 'CE' in trade.symbol else 'PE'
                self._safe_decr_trade_count(trade_type_flag)
            return

        try:
            current_order_id = trade.entry_order_id if order_type == 'ENTRY' else trade.exit_order_id
            try:
                self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=current_order_id)
                ot_logger.info(f"OPTIONS ({self.account.user.username}): Cancelled order {current_order_id} for {trade.symbol}.")
            except OrderException as oe:
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Cancel failed for {current_order_id}, may be filled: {oe}")
                return

            quote = self.kite.quote(f"NFO:{trade.symbol}")
            if order_type == 'ENTRY':
                market_depth = quote.get(f"NFO:{trade.symbol}", {}).get('depth', {}).get('sell')
                if not market_depth:
                    raise Exception("No sellers for replacement.")
                new_limit_price = round_to_tick(market_depth[0].get('price') * 1.01)
                transaction_type = self.kite.TRANSACTION_TYPE_BUY
            else:  # EXIT
                market_depth = quote.get(f"NFO:{trade.symbol}", {}).get('depth', {}).get('buy')
                if not market_depth:
                    raise Exception("No buyers for replacement.")
                new_limit_price = round_to_tick(market_depth[0].get('price') * 0.99)
                transaction_type = self.kite.TRANSACTION_TYPE_SELL

            new_order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol, transaction_type=transaction_type,
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=new_limit_price
            )

            with transaction.atomic():
                if order_type == 'ENTRY':
                    trade.entry_order_id = new_order_id
                    trade.entry_time = timezone.now()
                else:
                    trade.exit_order_id = new_order_id
                trade.save()

            try:
                self.redis.incr(chase_key)
                self.redis.expire(chase_key, 3600)
            except Exception:
                ot_logger.exception("OPTIONS: Failed to update chase counter in Redis.")

            ot_logger.info(f"OPTIONS ({self.account.user.username}): Replaced order for {trade.symbol}. New ID: {new_order_id}")

        except Exception as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Error while chasing order for {trade.symbol}: {e}", exc_info=True)

    def _batch_update_watermarks(self):
        """Efficiently saves all watermark updates to the database in a single batch."""
        trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if trades_to_update:
            try:
                AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark'])
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Error during batch watermark update: {e}")

    def _check_portfolio_pnl(self):
        """NEW: Checks total daily P&L against user-defined profit/loss targets."""
        if not self.account.option_pnl_exit_enabled:
            return

        # Calculate realized P&L from today's closed trades
        today_start = timezone.make_aware(datetime.combine(date.today(), dt_time.min))
        closed_trades = AlgoTrade.objects.filter(
            account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
        )
        realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)

        # Calculate unrealized P&L from open trades
        open_trades_list = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        unrealized_pnl = 0
        if open_trades_list:
            symbols = [f"NFO:{t.symbol}" for t in open_trades_list]
            try:
                quotes = self.kite.ltp(symbols)
                for trade in open_trades_list:
                    ltp = quotes.get(f"NFO:{trade.symbol}", {}).get('last_price', trade.entry_price)
                    unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
            except Exception:
                return  # Can't calculate, try again on next tick

        total_pnl = realized_pnl + unrealized_pnl

        # Check against thresholds
        profit_target = self.account.option_wallet * (self.account.option_pnl_profit_target / 100)
        stop_loss = -1 * self.account.option_wallet * (self.account.option_pnl_stop_loss / 100)

        should_exit_all, reason = False, ""
        if total_pnl >= profit_target:
            should_exit_all, reason = True, f"Daily Profit Target of {profit_target:.2f} Reached"
        elif total_pnl <= stop_loss:
            should_exit_all, reason = True, f"Daily Stop Loss of {stop_loss:.2f} Reached"

        if should_exit_all:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {total_pnl:.2f}")
            try:
                self.redis.sadd(self.limit_reached_key, 'PNL_EXIT')
            except Exception:
                ot_logger.exception("OPTIONS: Failed to mark PNL_EXIT in redis.")
            self._exit_all_positions(reason)

    def _exit_all_positions(self, reason):
        """Exits all open option positions."""
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                self.exit_trade(trade, 0, reason)  # Price will be determined by smart limit logic

    def run(self):
        """Main run loop for the client. Defensively handles initialize() return values."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Starting trading thread.")

        initialized = False
        while self.is_running:
            try:
                if not initialized:
                    result = self.initialize()

                    # Defensive interpretation of result
                    if isinstance(result, tuple) and len(result) == 2:
                        initialized, reason = result
                    elif isinstance(result, bool):
                        initialized, reason = result, ("" if result else "initialize() returned False")
                    else:
                        # Covers None or any unexpected return value
                        initialized, reason = False, f"initialize() returned unexpected value: {result!r}"
                        ot_logger.error(f"OPTIONS ({self.account.user.username}): {reason}")

                    if not initialized:
                        ot_logger.error(f"OPTIONS ({self.account.user.username}): Initialization failed: {reason}. Retrying in 60 seconds.")
                        time.sleep(60)
                        continue

                if time.time() - self.last_settings_refresh > 60:
                    self.account.refresh_from_db()
                    self.last_settings_refresh = time.time()
                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Refreshed settings from DB.")

                now_ist_time = datetime.now(self.ist).time()
                if not (self.account.option_trading_start_time <= now_ist_time <= dt_time(15, 30)):
                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Outside trading window. Pausing.")
                    time.sleep(10)
                    continue

                self.reconcile_trades()
                self._check_portfolio_pnl()

                if now_ist_time <= self.account.option_trading_end_time:
                    top_gainers_raw = self.redis.get('top_gainers')
                    top_losers_raw = self.redis.get('top_losers')
                    gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
                    losers = json.loads(top_losers_raw) if top_losers_raw else []

                    fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
                    traded_today = self.redis.smembers(self.traded_symbols_key) or set()

                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Scanning {len(gainers)} gainers and {len(losers)} losers.")

                    if now_ist_time >= self.account.option_call_start_time:
                        for stock in gainers:
                            if stock.get('symbol') in fno_stocks and stock.get('symbol') not in traded_today:
                                # if stock.get('day_open') == stock.get('day_low') and stock.get('ltp') >= stock.get('day_high'):
                                if stock.get('day_open') == stock.get('day_low') :
                                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Found CALL candidate: {stock.get('symbol')}")
                                    self.check_and_place_trade(stock, 'CE')

                    if now_ist_time >= self.account.option_put_start_time:
                        for stock in losers:
                            if stock.get('symbol') in fno_stocks and stock.get('symbol') not in traded_today:
                                # if stock.get('day_open') == stock.get('day_high') and stock.get('ltp') <= stock.get('day_low'):
                                if stock.get('day_open') == stock.get('day_high') :
                                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Found PUT candidate: {stock.get('symbol')}")
                                    self.check_and_place_trade(stock, 'PE')

                self.monitor_open_trades()

                if time.time() - self.last_watermark_update_time > 3:
                    self._batch_update_watermarks()
                    self.last_watermark_update_time = time.time()

            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Unhandled error in run loop: {type(e).__name__}: {e}", exc_info=True)

            time.sleep(5)

        ot_logger.info(f"OPTIONS ({self.account.user.username}): Thread stopped.")
