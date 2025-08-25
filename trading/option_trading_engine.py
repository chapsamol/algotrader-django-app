# trading/option_trading_engine.py

import logging
import threading
import time
import json
import pytz
import math
from datetime import datetime, date, time as dt_time, timedelta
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
CHASE_THRESHOLD_SECONDS = 1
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

        if not redis_client:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
        elif not all([
            self.account.option_wallet and self.account.option_wallet > 0,
            self.account.option_lots and self.account.option_lots > 0,
            self.account.option_max_total_trades and self.account.option_max_total_trades > 0
        ]):
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Account has invalid trading configuration (e.g., wallet or limits are zero). Disabling thread.")
            self.is_running = False

    def _acquire_symbol_lock(self, symbol, ttl=5):
        """Acquire a short Redis lock for (account, symbol). Returns True if acquired."""
        key = f"option_place_lock:{self.account.id}:{symbol}"
        try:
            return bool(redis_client.set(key, "1", nx=True, ex=ttl))
        except Exception:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Redis lock acquisition failed for {symbol}.")
            return False

    def _release_symbol_lock(self, symbol):
        key = f"option_place_lock:{self.account.id}:{symbol}"
        try:
            redis_client.delete(key)
        except Exception:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to release lock for {symbol}.")

    def _safe_decr_trade_count(self, option_type):
        """Atomically decrement trade count but never below 0."""
        today_str = datetime.now(self.ist).date().isoformat()
        key = f"option_trade_count:{self.account.id}:{today_str}:{option_type}"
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
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed safe decr for {key}.")

    def _cancel_order_if_any(self, order_id):
        """Best-effort cancel; log outcome. Returns True if either canceled or order likely not present."""
        if not order_id:
            return True
        try:
            self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Cancelled leftover order {order_id}.")
            return True
        except OrderException as oe:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Cancel failed for {order_id}: {oe}")
            return False
        except Exception:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Unexpected error cancelling {order_id}.")
            return False

    def initialize(self):
        """Prepares the client for trading. Returns (True, "") on success, (False, reason) on failure."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Initializing engine...")
        try:
            if not self.kite:
                reason = "Kite client is missing or failed to initialize in get_kite()"
                ot_logger.error(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            try:
                self.nfo_instruments = self.kite.instruments("NFO")
            except Exception as e:
                reason = f"kite.instruments('NFO') raised an exception: {e}"
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            if not self.nfo_instruments:
                reason = "kite.instruments('NFO') returned an empty list."
                ot_logger.error(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Fetched {len(self.nfo_instruments)} NFO instruments.")

            try:
                self._sync_option_trade_counts_from_db()
            except Exception as e:
                reason = f"_sync_option_trade_counts_from_db failed: {e}"
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            try:
                self.load_open_trades()
            except Exception as e:
                reason = f"load_open_trades failed: {e}"
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            ot_logger.info(f"OPTIONS ({self.account.user.username}): Initialization complete.")
            return True, ""
        except Exception as e:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): A critical and unexpected error occurred during initialization: {e}")
            return False, str(e)

    def _sync_option_trade_counts_from_db(self):
        """Syncs daily option trade counts from the database to Redis on startup for persistence."""
        today_in_india = datetime.now(self.ist).date()
        self.account.refresh_from_db()

        if self.account.option_last_trade_date != today_in_india:
            self.account.option_last_trade_date = today_in_india
            self.account.option_call_trades_today = 0
            self.account.option_put_trades_today = 0
            self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
            redis_client.delete(self.limit_reached_key)
            ot_logger.info(f"OPTIONS ({self.account.user.username}): New day. Resetting persistent option trade counts.")
        
        pipe = redis_client.pipeline()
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
        contracts = [i for i in self.nfo_instruments if i['name'] == underlying_symbol and i['instrument_type'] == option_type]
        if not contracts: return None, None
        today = date.today()
        possible_expiries = sorted([c['expiry'] for c in contracts if c['expiry'] >= today])
        if not possible_expiries: return None, None
        expiry = possible_expiries[0]
        contracts_for_expiry = [c for c in contracts if c['expiry'] == expiry]
        if not contracts_for_expiry: return None, None
        strike_step = get_strike_step(ltp)
        percentage_move = self.account.option_strike_percentage / 100.0
        target_price = ltp * (1 + percentage_move if option_type == 'CE' else 1 - percentage_move)
        target_strike = round(target_price / strike_step) * strike_step
        for c in contracts_for_expiry:
            if c['strike'] == target_strike:
                return c['tradingsymbol'], c['lot_size']
        return None, None

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with retry logic."""
        return self.kite.place_order(**kwargs)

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
            result = redis_client.eval(lua_script, 1, key, max_trades)
            return bool(result)
        except redis.exceptions.ConnectionError as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis error checking trade count: {e}")
            return False

    def check_and_place_trade(self, stock, option_type):
        """Safer place: per-symbol redis-lock, cancel order if DB write fails, safe counters."""
        symbol = stock.get('symbol')
        if not symbol:
            return

        if not self._acquire_symbol_lock(symbol, ttl=5):
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Placement already in progress for {symbol}. Skipping.")
            return

        try:
            try:
                limit_flags_bytes = redis_client.smembers(self.limit_reached_key) or set()
                limit_flags = {flag.decode() for flag in limit_flags_bytes}
            except Exception:
                limit_flags = set()

            if 'TOTAL' in limit_flags or option_type in limit_flags or 'PNL_EXIT' in limit_flags:
                return

            if not self.check_and_increment_trade_count(option_type):
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): {option_type} trade limit reached.")
                redis_client.sadd(self.limit_reached_key, option_type)
                return

            option_symbol, lot_size = self.find_option_contract(symbol, stock.get('ltp'), option_type)
            if not option_symbol:
                self._safe_decr_trade_count(option_type)
                return

            try:
                quote = self.kite.quote(f"NFO:{option_symbol}")
                market_depth = quote.get(f"NFO:{option_symbol}", {}).get('depth', {}).get('sell')
                if not market_depth: raise Exception("No sellers available, option is illiquid.")
                ask_price = market_depth[0].get('price')
                if not ask_price or ask_price == 0: raise Exception("Ask price is zero.")
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Market depth fetch failed for {option_symbol}: {e}")
                self._safe_decr_trade_count(option_type)
                return

            limit_price = round_to_tick(ask_price * 1.01)
            required_capital = limit_price * lot_size * self.account.option_lots
            wallet_val = float(redis_client.get(self.wallet_key) or 0)
            if wallet_val < required_capital:
                self._safe_decr_trade_count(option_type)
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Insufficient wallet for {option_symbol}. Required: {required_capital}, available: {wallet_val}")
                return

            quantity = lot_size * self.account.option_lots
            order_id = None
            try:
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                    quantity=quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
                )
            except Exception as e:
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to place order for {option_symbol}: {e}")
                self._safe_decr_trade_count(option_type)
                return

            try:
                with transaction.atomic():
                    AlgoTrade.objects.create(
                        account=self.account, symbol=option_symbol, transaction_type='BUY',
                        trade_type='OPTION', quantity=quantity, entry_price=limit_price,
                        entry_order_id=order_id, status='PENDING_ENTRY', entry_time=timezone.now(),
                        high_water_mark=limit_price
                    )
                    if option_type == 'CE':
                        self.account.option_call_trades_today += 1
                    else:
                        self.account.option_put_trades_today += 1
                    self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
            except Exception as db_exc:
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): DB create failed after placing order {order_id} for {option_symbol}: {db_exc}")
                self._cancel_order_if_any(order_id)
                self._safe_decr_trade_count(option_type)
                return

            redis_client.sadd(self.traded_symbols_key, symbol)
            ot_logger.info(f"OPTIONS ENTRY PLACED ({self.account.user.username}): For {option_symbol}, Order ID: {order_id}")

        finally:
            self._release_symbol_lock(symbol)
    
    # ... (monitor_open_trades, exit_trade, reconcile_trades, _chase_order, _batch_update_watermarks, _check_portfolio_pnl, _exit_all_positions) ...
    # These functions do not need changes as they operate on already open trades or use direct Kite API calls.
    # The fix is only needed for the initial trade entry logic.
    def monitor_open_trades(self):
        """Monitors all open positions for exit conditions."""
        if not self.open_trades_cache:
            return
            
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if not open_trades:
            return
            
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Monitoring {len(open_trades)} open positions.")
        symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
        
        try:
            quotes = self.kite.ltp(symbols_to_check)
        except Exception:
            return

        for trade in open_trades:
            ltp_data = quotes.get(f"NFO:{trade.symbol}")
            if not ltp_data: continue
            
            current_ltp = ltp_data['last_price']
            trade.high_water_mark = max(trade.high_water_mark or current_ltp, current_ltp)
            
            target = trade.entry_price * (1 + self.account.option_target_percentage / 100)
            stop_loss = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
            trailing_sl = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)

            should_exit, reason = False, ""
            if current_ltp >= target: should_exit, reason = True, "Target Hit"
            elif current_ltp <= stop_loss: should_exit, reason = True, "Stop Loss Hit"
            elif current_ltp <= trailing_sl: should_exit, reason = True, "Trailing SL Hit"
            
            if should_exit:
                self.exit_trade(trade, current_ltp, reason)

    def exit_trade(self, trade, exit_price, reason):
        """Places a smart limit exit order and marks the trade as PENDING_EXIT."""
        lock_key = f"option_exit_lock:{trade.id}"
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                quote = self.kite.quote(f"NFO:{trade.symbol}")
                market_depth = quote[f"NFO:{trade.symbol}"]['depth']['buy']
                if not market_depth:
                    raise Exception("No buyers available, option is illiquid.")
                
                bid_price = market_depth[0]['price']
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
                redis_client.sadd(self.exiting_trades_key, trade.id)
                ot_logger.info(f"OPTIONS EXIT PLACED ({self.account.user.username}): For {trade.symbol} due to {reason}.")

            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}")
                redis_client.delete(lock_key)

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
                if not order_history: continue
                
                last_order = order_history[-1]
                if last_order['status'] == 'COMPLETE':
                    trade.status = 'OPEN'
                    trade.entry_price = last_order['average_price']
                    trade.high_water_mark = trade.entry_price
                    trade.save()
                    self.open_trades_cache[trade.id] = trade
                    executed_capital = trade.entry_price * trade.quantity
                    redis_client.incrbyfloat(self.wallet_key, -float(executed_capital))
                    ot_logger.info(f"OPTIONS RECONCILED ({self.account.user.username}): {trade.symbol} to OPEN.")
                elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'FAILED'
                    trade.save()
                    trade_type_flag = 'CE' if 'CE' in trade.symbol else 'PE'
                    self._safe_decr_trade_count(trade_type_flag)
                    ot_logger.warning(f"OPTIONS RECONCILED ({self.account.user.username}): Entry for {trade.symbol} FAILED.")
                elif last_order['status'] == 'OPEN':
                    self._chase_order(trade, 'ENTRY')
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

    def _reconcile_pending_exits(self):
        pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT', trade_type='OPTION')
        for trade in pending_exits:
            try:
                order_history = self.kite.order_history(trade.exit_order_id)
                if not order_history: continue

                last_order = order_history[-1]
                if last_order['status'] == 'COMPLETE':
                    trade.status = 'CLOSED'
                    trade.exit_price = last_order['average_price']
                    trade.exit_time = timezone.now()
                    trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                    trade.save()
                    
                    self.open_trades_cache.pop(trade.id, None)
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    redis_client.delete(f"option_exit_lock:{trade.id}")
                    ot_logger.info(f"OPTIONS RECONCILED ({self.account.user.username}): Exit for {trade.symbol} to CLOSED. PnL: {trade.pnl:.2f}")
                elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                    trade.save()
                    self.open_trades_cache[trade.id] = trade
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    redis_client.delete(f"option_exit_lock:{trade.id}")
                    ot_logger.warning(f"OPTIONS RECONCILED ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
                elif last_order['status'] == 'OPEN':
                        self._chase_order(trade, 'EXIT')
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")

    def _chase_order(self, trade, order_type):
        """Handles the logic for cancelling and replacing a pending order."""
        placed_time = trade.entry_time if order_type == 'ENTRY' else (trade.updated_at or trade.entry_time)
        if not placed_time:
            return
        time_since_placed = timezone.now() - placed_time
        if time_since_placed < timedelta(seconds=CHASE_THRESHOLD_SECONDS):
            return

        ot_logger.warning(f"OPTIONS ({self.account.user.username}): {order_type} for {trade.symbol} pending >{CHASE_THRESHOLD_SECONDS}s. Chasing order.")
        chase_key = f"option_chase:{order_type}:{trade.id}"
        chase_count = int(redis_client.get(chase_key) or 0)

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
                market_depth = quote[f"NFO:{trade.symbol}"]['depth']['sell']
                if not market_depth: raise Exception("No sellers for replacement.")
                new_limit_price = round_to_tick(market_depth[0]['price'] * 1.01)
                transaction_type = self.kite.TRANSACTION_TYPE_BUY
            else: # EXIT
                market_depth = quote[f"NFO:{trade.symbol}"]['depth']['buy']
                if not market_depth: raise Exception("No buyers for replacement.")
                new_limit_price = round_to_tick(market_depth[0]['price'] * 0.99)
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

            redis_client.incr(chase_key)
            redis_client.expire(chase_key, 3600)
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
        """Checks total daily P&L against user-defined profit/loss targets."""
        if not self.account.option_pnl_exit_enabled:
            return

        today_start = timezone.make_aware(datetime.combine(date.today(), dt_time.min))
        closed_trades = AlgoTrade.objects.filter(
            account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
        )
        realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)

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
                return

        total_pnl = realized_pnl + unrealized_pnl
        
        profit_target = self.account.option_wallet * (self.account.option_pnl_profit_target / 100)
        stop_loss = -1 * self.account.option_wallet * (self.account.option_pnl_stop_loss / 100)
        
        should_exit_all, reason = False, ""
        if total_pnl >= profit_target:
            should_exit_all, reason = True, f"Daily Profit Target of {profit_target:.2f} Reached"
        elif total_pnl <= stop_loss:
            should_exit_all, reason = True, f"Daily Stop Loss of {stop_loss:.2f} Reached"

        if should_exit_all:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {total_pnl:.2f}")
            redis_client.sadd(self.limit_reached_key, 'PNL_EXIT')
            self._exit_all_positions(reason)

    def _exit_all_positions(self, reason):
        """Exits all open option positions."""
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                self.exit_trade(trade, 0, reason)

    # =============================================================================
    # --- FIXED: The run loop now uses the real-time OHLC data for checks ---
    # =============================================================================
    def run(self):
        """Main run loop for the client."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Starting thread.")
        
        initialized = False
        while self.is_running:
            try:
                if not initialized:
                    initialized, reason = self.initialize()
                    if not initialized:
                        ot_logger.error(f"OPTIONS ({self.account.user.username}): Initialization failed: {reason}. Retrying in 60 seconds.")
                        time.sleep(1)
                        continue
                
                if time.time() - self.last_settings_refresh > 60:
                    self.account.refresh_from_db()
                    self.last_settings_refresh = time.time()
                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Refreshed settings from DB.")

                now_ist_time = datetime.now(self.ist).time()
                if not (self.account.option_trading_start_time <= now_ist_time <= dt_time(15, 30)):
                    ot_logger.debug(f"OPTIONS ({self.account.user.username}): Outside trading window. Pausing.")
                    time.sleep(10)
                    continue

                self.reconcile_trades()
                self._check_portfolio_pnl()

                if now_ist_time <= self.account.option_trading_end_time:
                    # --- START OF FIX ---
                    # 1. Fetch the single source of real-time data
                    live_ohlc_data_raw = redis_client.get('live_ohlc_data')
                    live_ohlc_data = json.loads(live_ohlc_data_raw) if live_ohlc_data_raw else {}

                    # 2. Fetch the candidate lists (gainers/losers)
                    top_gainers_raw = redis_client.get('top_gainers')
                    top_losers_raw = redis_client.get('top_losers')
                    gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
                    losers = json.loads(top_losers_raw) if top_losers_raw else []

                    fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
                    traded_today_bytes = redis_client.smembers(self.traded_symbols_key) or set()
                    traded_today = {s.decode() if isinstance(s, bytes) else s for s in traded_today_bytes}
                    
                    ot_logger.debug(f"OPTIONS ({self.account.user.username}): Scanning {len(gainers)} gainers and {len(losers)} losers.")

                    # 3. Check CALL candidates against real-time data
                    if now_ist_time >= self.account.option_call_start_time:
                        for stock_candidate in gainers:
                            symbol = stock_candidate['symbol']
                            if symbol in fno_stocks and symbol not in traded_today:
                                # Get the real-time data for this candidate
                                real_time_stock_data = live_ohlc_data.get(symbol)
                                if not real_time_stock_data:
                                    continue
                                
                                # Perform the check using the consistent, real-time data
                                if real_time_stock_data.get('open') == real_time_stock_data.get('low') and real_time_stock_data.get('ltp') >= real_time_stock_data.get('high'):
                                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Found CALL candidate: {symbol}")
                                    # Pass the real-time data to the placement function
                                    self.check_and_place_trade(real_time_stock_data, 'CE')

                    # 4. Check PUT candidates against real-time data
                    if now_ist_time >= self.account.option_put_start_time:
                        for stock_candidate in losers:
                            symbol = stock_candidate['symbol']
                            if symbol in fno_stocks and symbol not in traded_today:
                                # Get the real-time data for this candidate
                                real_time_stock_data = live_ohlc_data.get(symbol)
                                if not real_time_stock_data:
                                    continue
                                
                                # Perform the check using the consistent, real-time data
                                if real_time_stock_data.get('open') == real_time_stock_data.get('high') and real_time_stock_data.get('ltp') <= real_time_stock_data.get('low'):
                                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Found PUT candidate: {symbol}")
                                    # Pass the real-time data to the placement function
                                    self.check_and_place_trade(real_time_stock_data, 'PE')
                    # --- END OF FIX ---
                
                self.monitor_open_trades()

                if time.time() - self.last_watermark_update_time > 3:
                    self._batch_update_watermarks()
                    self.last_watermark_update_time = time.time()

            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Unhandled error in run loop: {e}", exc_info=True)
            
            time.sleep(1)
        
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Thread stopped.")
