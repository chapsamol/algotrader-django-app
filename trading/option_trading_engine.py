import logging
import threading
import time
import json
import pytz
import math
import redis
from datetime import datetime, date, time as dt_time, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type

from .models import Account, AlgoTrade
from .utils import get_kite, get_redis_connection, get_strike_step, round_to_tick

# --- Logger and Redis Client ---
ot_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Timezone ---
IST = pytz.timezone('Asia/Kolkata')

# --- Constants ---
MAX_CHASES = 3
DAYS_FOR_EXPIRY_ROLLOVER = 3
AUTO_SQUARE_OFF_TIME = dt_time(15, 10)

# --- JSON serializer for date objects ---
def json_date_converter(o):
    """Converts date objects to ISO 8601 string format for JSON serialization."""
    if isinstance(o, date):
        return o.isoformat()
    raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")

# --- Pre-Market NFO Caching Function ---
def cache_nfo_instruments_for_day():
    """Fetches all NFO instruments and caches them in Redis for fast access by trading clients."""
    ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
    try:
        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account:
            ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
            return

        kite = get_kite(master_account)
        nfo_list = kite.instruments("NFO")
        
        structured_instruments = {}
        for inst in nfo_list:
            underlying = inst.get('name')
            if underlying:
                if underlying not in structured_instruments:
                    structured_instruments[underlying] = []
                structured_instruments[underlying].append(inst)

        if structured_instruments:
            # FIX: Use the explicit date converter for robustness instead of default=str
            redis_client.set('nfo_instrument_cache', json.dumps(structured_instruments, default=json_date_converter), ex=86400)
            ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
        else:
            ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
    except Exception as e:
        ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


class OptionsTradingClient:
    """
    Manages all live options trading logic for a single user account.
    Optimized to load instrument data from a pre-populated Redis cache.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.is_running = True
        self.lock = threading.Lock()
        self.nfo_instruments = {}
        self.nfo_lookup_map = {}
        self.open_trades_cache = {}
        self.last_settings_refresh = time.time()
        self.last_watermark_update_time = time.time()

        # --- Redis Keys ---
        today_str = datetime.now(IST).date().isoformat()
        self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
        self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
        self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
        self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"

        # --- MAJOR REFACTOR: Perform all initialization in the constructor for fail-fast behavior ---
        try:
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Initializing engine...")
            if not redis_client:
                raise ConnectionError("Redis client unavailable.")
            
            if not all([
                self.account.option_wallet and self.account.option_wallet > 0,
                self.account.option_lots and self.account.option_lots > 0,
                self.account.option_max_total_trades and self.account.option_max_total_trades > 0
            ]):
                raise ValueError("Account has invalid trading configuration.")

            if not self._load_nfo_instruments_from_cache():
                raise FileNotFoundError("NFO instrument cache not found in Redis.")
            
            self._sync_option_trade_and_pnl_from_db()
            self.load_open_trades()
            
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Initialization complete. Engine is ready.")

        except Exception as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=False)
            self.is_running = False # This flag now correctly reflects the client's state.

    def _load_nfo_instruments_from_cache(self):
        """Loads the structured NFO instrument data and builds a fast lookup map."""
        try:
            nfo_cache_raw = redis_client.get('nfo_instrument_cache')
            if nfo_cache_raw:
                self.nfo_instruments = json.loads(nfo_cache_raw)
                self.nfo_lookup_map = {
                    inst['tradingsymbol']: inst
                    for V in self.nfo_instruments.values()
                    for inst in V
                }
                ot_logger.info(f"OPTIONS ({self.account.user.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
                return True
            else:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): NFO instrument cache key not found in Redis.")
                return False
        except Exception as e:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to load/parse NFO instruments from cache: {e}")
            return False

    def run(self):
        """Main run loop for the client."""
        # REFACTOR: Initialization is now done in __init__. This check prevents a failed client from running.
        if not self.is_running:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Halting thread due to initialization failure during construction.")
            return

        ot_logger.info(f"OPTIONS ({self.account.user.username}): Starting thread.")
        while self.is_running:
            try:
                self.refresh_settings_periodically()
                
                if not self.account.is_option_trading_active:
                    time.sleep(60)
                    continue

                now_ist = datetime.now(IST)
                is_trading_time = self.account.option_trading_start_time <= now_ist.time() <= dt_time(15, 30)
                is_trading_day = now_ist.weekday() < 5

                if is_trading_day and is_trading_time:
                    self.reconcile_all_trades()
                    
                    live_quotes = {}
                    open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
                    if open_trades:
                        try:
                            symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
                            live_quotes = self.kite.ltp(symbols_to_check)
                        except Exception as e:
                            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Failed to fetch batch LTP: {e}")
                            
                    self.check_for_expiry_day_exit()
                    self.auto_square_off()
                    self.check_portfolio_pnl(live_quotes)
                    self.monitor_and_manage_trades(live_quotes)

                    if now_ist.time() <= self.account.option_trading_end_time:
                        # live_ohlc_data = self._get_redis_json('live_ohlc_data')
                        # if live_ohlc_data:
                        #     self.scan_for_new_trade_signals(live_ohlc_data)
                        live_ohlc_data = self._get_redis_json('live_ohlc_data')
                        # --- FIX: Fetch circuit limits to pass to the scanning function ---
                        circuit_limits = self._get_redis_json('circuit_limits', {})
                        if live_ohlc_data:
                            self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

                time.sleep(getattr(settings, 'OPTION_LOOP_INTERVAL', 0.5))

            except TokenException as e:
                ot_logger.critical(f"OPTIONS ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
                self.is_running = False
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(5)
        
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Thread stopped.")

    def scan_for_new_trade_signals(self, live_ohlc_data,circuit_limits):
        """Scans market data from Redis and triggers trade placement."""
        gainers = self._get_redis_json('top_gainers', [])
        losers = self._get_redis_json('top_losers', [])
        
        fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
        traded_today = self._get_redis_set(self.traded_symbols_key)

        now_time = datetime.now(IST).time()
        if now_time >= self.account.option_call_start_time:
            call_candidates = self._filter_candidates(gainers, 'CE')
            for stock in call_candidates:
                symbol = stock.get('symbol')
                if not symbol: continue
                
                if symbol in fno_stocks and symbol not in traded_today:
                    data = live_ohlc_data.get(symbol)
                    if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp']):
                        continue
                    
                    if data['open'] == data['low'] and data['ltp'] >= data['high']:
                         # --- FIX: Added circuit limit check for CALLS ---
                        limits = circuit_limits.get(symbol, {})
                        if data['ltp'] >= limits.get('upper', float('inf')):
                            ot_logger.warning(f"OPTIONS ({self.account.user.username}): CALL for {symbol} blocked. Underlying at upper circuit.")
                            continue # Skip this symbol
                        ot_logger.info(f"OPTIONS ({self.account.user.username}): Found CALL candidate: {symbol}")
                        # --- BUG FIX: Add the symbol to the data dictionary before passing it ---
                        data['symbol'] = symbol
                        self.initiate_trade(data, 'CE')

        if now_time >= self.account.option_put_start_time:
            put_candidates = self._filter_candidates(losers, 'PE')
            for stock in put_candidates:
                symbol = stock.get('symbol')
                if not symbol: continue

                if symbol in fno_stocks and symbol not in traded_today:
                    data = live_ohlc_data.get(symbol)
                    if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp']):
                        continue
                        
                    if data['open'] == data['high'] and data['ltp'] <= data['low']:
                         # --- FIX: Added circuit limit check for PUTS ---
                        limits = circuit_limits.get(symbol, {})
                        if data['ltp'] <= limits.get('lower', -float('inf')):
                            ot_logger.warning(f"OPTIONS ({self.account.user.username}): PUT for {symbol} blocked. Underlying at lower circuit.")
                            continue # Skip this symbol
                            
                        ot_logger.info(f"OPTIONS ({self.account.user.username}): Found PUT candidate: {symbol}")
                        # --- BUG FIX: Add the symbol to the data dictionary before passing it ---
                        data['symbol'] = symbol
                        self.initiate_trade(data, 'PE')

    def initiate_trade(self, stock_data, option_type):
        """Handles the entire process of placing a new trade, from DB creation to order placement."""
        underlying_symbol = stock_data['symbol']
        lock_key = f"option_place_lock:{self.account.id}:{underlying_symbol}"
        if not redis_client.set(lock_key, "1", nx=True, ex=10):
            return

        trade = None
        try:
            if not self._can_place_trade(option_type):
                return

            option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
            if not option_symbol:
                self._safe_decr_trade_count(option_type)
                return

            limit_price, required_capital = self._calculate_order_details(option_symbol, lot_size)
            if not self._has_sufficient_capital(required_capital, option_symbol):
                self._safe_decr_trade_count(option_type)
                return

            quantity = lot_size * self.account.option_lots
            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account, symbol=option_symbol, transaction_type='BUY',
                    trade_type='OPTION', quantity=quantity, entry_price=limit_price,
                    status='PENDING_ENTRY', entry_time=timezone.now()
                )
                self._update_account_trade_count(option_type, 1)

            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
            )
            
            trade.entry_order_id = order_id
            trade.save(update_fields=['entry_order_id'])
            
            redis_client.sadd(self.traded_symbols_key, underlying_symbol)
            ot_logger.info(f"OPTIONS ENTRY PLACED ({self.account.user.username}): For {option_symbol}, Order ID: {order_id}")

        except Exception as e:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to initiate trade for {underlying_symbol}: {e}")
            if trade and trade.id:
                trade.status = 'FAILED'
                trade.save(update_fields=['status'])
            self._safe_decr_trade_count(option_type)
        finally:
            redis_client.delete(lock_key)

    def monitor_and_manage_trades(self, live_quotes):
        """Monitors open positions using pre-fetched LTP data."""
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if not open_trades: return

        for trade in open_trades:
            ltp_data = live_quotes.get(f"NFO:{trade.symbol}")
            if ltp_data and ltp_data['last_price'] > 0:
                self.check_exit_conditions(trade, ltp_data['last_price'])
        
        self._batch_update_watermarks()

    def exit_trade(self, trade, reason, use_market_order=False):
        """Places an exit order. Can be forced to use a Market Order."""
        lock_key = f"option_exit_lock:{trade.id}"
        if not redis_client.set(lock_key, 'locked', nx=True, ex=60):
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Exit for trade {trade.id} already in progress.")
            return

        try:
            trade.refresh_from_db()
            if trade.status != 'OPEN':
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Attempted to exit trade {trade.id} which is not in OPEN state. Current status: {trade.status}")
                redis_client.delete(lock_key)
                return

            order_type = self.kite.ORDER_TYPE_MARKET if use_market_order else self.kite.ORDER_TYPE_LIMIT
            price = 0 if use_market_order else self._get_exit_limit_price(trade.symbol)

            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_SELL,
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                order_type=order_type, price=price
            )
            
            with transaction.atomic():
                trade.status = 'PENDING_EXIT'
                trade.exit_order_id = order_id
                trade.save(update_fields=['status', 'exit_order_id'])
            
            self.open_trades_cache[trade.id] = trade
            ot_logger.info(f"OPTIONS EXIT PLACED ({self.account.user.username}): For {trade.symbol} due to {reason}. Order ID: {order_id}, Type: {order_type}")
        except Exception as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}")
            redis_client.delete(lock_key)

    def reconcile_all_trades(self):
        """Reconciles all trades not in a terminal state."""
        self._reconcile_failed_placements()
        
        pending_trades = AlgoTrade.objects.filter(
            account=self.account, status__in=['PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION'
        )
        for trade in pending_trades:
            try:
                with transaction.atomic():
                    trade_to_process = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    
                    if trade_to_process.status == 'PENDING_ENTRY':
                        self._reconcile_entry(trade_to_process)
                    elif trade_to_process.status == 'PENDING_EXIT':
                        self._reconcile_exit(trade_to_process)
            except AlgoTrade.DoesNotExist:
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Trade {trade.id} disappeared during reconciliation.")
                continue
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for trade {trade.id}: {e}")

    def _reconcile_entry(self, trade):
        """Reconciles a single PENDING_ENTRY trade, handling partial fills."""
        order_history = self.kite.order_history(trade.entry_order_id)
        if not order_history: return

        last_order = order_history[-1]
        if last_order['status'] == 'COMPLETE':
            filled_quantity = last_order.get('filled_quantity', 0)
            if filled_quantity > 0:
                trade.status = 'OPEN'
                trade.entry_price = last_order['average_price']
                trade.high_water_mark = trade.entry_price
                
                if filled_quantity < trade.quantity:
                    ot_logger.warning(f"PARTIAL FILL ({self.account.user.username}): Entry for {trade.symbol}. Original: {trade.quantity}, Filled: {filled_quantity}.")
                    trade.quantity = filled_quantity
                
                trade.save()
                self.open_trades_cache[trade.id] = trade
                executed_capital = trade.entry_price * trade.quantity
                redis_client.incrbyfloat(self.wallet_key, -float(executed_capital))
                ot_logger.info(f"RECONCILED ({self.account.user.username}): {trade.symbol} to OPEN.")
            else:
                trade.status = 'FAILED'
                trade.save()
                self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')
        
        elif last_order['status'] in ['REJECTED', 'CANCELLED']:
            trade.status = 'FAILED'
            trade.save()
            self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')
            ot_logger.warning(f"RECONCILED ({self.account.user.username}): Entry for {trade.symbol} FAILED/CANCELLED.")
        
        elif last_order['status'] == 'OPEN':
            self._chase_order(trade, 'ENTRY')

    def _reconcile_exit(self, trade):
        """Reconciles a single PENDING_EXIT trade, updating P&L in Redis and handling partial fills."""
        order_history = self.kite.order_history(trade.exit_order_id)
        if not order_history: return

        last_order = order_history[-1]
        if last_order['status'] == 'COMPLETE':
            filled_quantity = last_order.get('filled_quantity', 0)
            
            if filled_quantity == trade.quantity:
                trade.status = 'CLOSED'
                trade.exit_price = last_order['average_price']
                trade.exit_time = timezone.now()
                pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                trade.pnl = pnl
                trade.save()
                
                redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                
                self.open_trades_cache.pop(trade.id, None)
                returned_capital = trade.exit_price * trade.quantity
                redis_client.incrbyfloat(self.wallet_key, float(returned_capital))
                redis_client.delete(f"option_exit_lock:{trade.id}")
                ot_logger.info(f"RECONCILED ({self.account.user.username}): {trade.symbol} to CLOSED. PnL: {pnl:.2f}")

            elif 0 < filled_quantity < trade.quantity:
                ot_logger.warning(f"PARTIAL FILL ({self.account.user.username}): Exit for {trade.symbol}. Original: {trade.quantity}, Exited: {filled_quantity}.")
                
                closed_pnl = (last_order['average_price'] - trade.entry_price) * filled_quantity
                returned_capital = last_order['average_price'] * filled_quantity

                AlgoTrade.objects.create(
                    account=self.account, symbol=trade.symbol, transaction_type='BUY',
                    trade_type='OPTION', quantity=filled_quantity, entry_price=trade.entry_price,
                    exit_price=last_order['average_price'], status='CLOSED', 
                    pnl=closed_pnl, entry_time=trade.entry_time, exit_time=timezone.now(),
                    entry_order_id=trade.entry_order_id
                )
                
                trade.quantity -= filled_quantity
                trade.status = 'OPEN'
                trade.exit_order_id = None
                trade.save()
                
                self.open_trades_cache[trade.id] = trade
                redis_client.incrbyfloat(self.daily_pnl_key, closed_pnl)
                redis_client.incrbyfloat(self.wallet_key, float(returned_capital))
                redis_client.delete(f"option_exit_lock:{trade.id}")
                
                ot_logger.info(f"RECONCILED PARTIAL ({self.account.user.username}): Closed {filled_quantity} of {trade.symbol}. Re-initiating exit for remaining {trade.quantity}.")
                self.exit_trade(trade, "Partial Fill Remainder")

        elif last_order['status'] in ['REJECTED', 'CANCELLED']:
            trade.status = 'OPEN'
            trade.exit_order_id = None
            trade.save()
            self.open_trades_cache[trade.id] = trade
            redis_client.delete(f"option_exit_lock:{trade.id}")
            ot_logger.warning(f"RECONCILED ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
        
        elif last_order['status'] == 'OPEN':
            self._chase_order(trade, 'EXIT')

    def _reconcile_failed_placements(self):
        """Finds trades in DB without an order_id and marks them as FAILED."""
        time_threshold = timezone.now() - timedelta(seconds=30)
        failed_placements = AlgoTrade.objects.filter(
            account=self.account, status='PENDING_ENTRY', trade_type='OPTION', 
            entry_order_id__isnull=True, entry_time__lt=time_threshold
        )
        for trade in failed_placements:
            ot_logger.warning(f"RECONCILED ({self.account.user.username}): Found trade {trade.id} without order_id. Marking as FAILED.")
            trade.status = 'FAILED'
            trade.save()
            self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')

    def _chase_order(self, trade, order_type):
        """Handles the logic for cancelling and replacing an unfilled order."""
        order_id = trade.entry_order_id if order_type == 'ENTRY' else trade.exit_order_id
        if not order_id: return

        try:
            history = self.kite.order_history(order_id)
            if not history or history[-1]['status'] != 'OPEN': return
        except Exception:
            return

        chase_key = f"option_chase:{order_type}:{trade.id}"
        chase_count = int(redis_client.get(chase_key) or 0)

        if chase_count >= MAX_CHASES:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Max chase attempts for {trade.symbol}.")
            with transaction.atomic():
                trade.status = 'FAILED' if order_type == 'ENTRY' else 'OPEN'
                if order_type == 'ENTRY': self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')
                else: trade.exit_order_id = None
                trade.save()
            redis_client.delete(chase_key)
            return

        try:
            self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
        except OrderException:
            return

        try:
            if order_type == 'ENTRY':
                price = self._get_entry_limit_price(trade.symbol)
                new_id = self.place_order_with_retry(
                    transaction_type=self.kite.TRANSACTION_TYPE_BUY, price=price,
                    tradingsymbol=trade.symbol, quantity=trade.quantity,
                    exchange=self.kite.EXCHANGE_NFO, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, variety=self.kite.VARIETY_REGULAR
                )
                trade.entry_order_id = new_id
            else: # EXIT
                price = self._get_exit_limit_price(trade.symbol)
                new_id = self.place_order_with_retry(
                    transaction_type=self.kite.TRANSACTION_TYPE_SELL, price=price,
                    tradingsymbol=trade.symbol, quantity=trade.quantity,
                    exchange=self.kite.EXCHANGE_NFO, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, variety=self.kite.VARIETY_REGULAR
                )
                trade.exit_order_id = new_id
            
            trade.save()
            redis_client.incr(chase_key)
            redis_client.expire(chase_key, 3600)
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Replaced order for {trade.symbol}. New ID: {new_id}")
        except Exception as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Error placing chased order for {trade.symbol}: {e}")

    def check_portfolio_pnl(self, live_quotes):
        """Checks total daily P&L using Redis and pre-fetched quotes."""
        if not self.account.option_pnl_exit_enabled or 'PNL_EXIT' in self._get_redis_set(self.limit_reached_key):
            return

        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)

        unrealized_pnl = 0
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        for trade in open_trades:
            ltp = live_quotes.get(f"NFO:{trade.symbol}", {}).get('last_price', trade.entry_price)
            unrealized_pnl += (ltp - trade.entry_price) * trade.quantity

        total_pnl = realized_pnl + unrealized_pnl
        profit_target = self.account.option_wallet * (self.account.option_pnl_profit_target / 100)
        stop_loss = -1 * self.account.option_wallet * (self.account.option_pnl_stop_loss / 100)
        
        should_exit, reason = False, ""
        if profit_target > 0 and total_pnl >= profit_target:
            should_exit, reason = True, f"Daily Profit Target Reached ({profit_target:.2f})"
        elif stop_loss < 0 and total_pnl <= stop_loss:
            should_exit, reason = True, f"Daily Stop Loss Reached ({stop_loss:.2f})"

        if should_exit:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): P&L EXIT! {reason}. P&L: {total_pnl:.2f}")
            redis_client.sadd(self.limit_reached_key, 'PNL_EXIT')
            self.exit_all_positions(reason, use_market_order=True)

    def auto_square_off(self):
        """Exits all positions after the auto square-off time."""
        if datetime.now(IST).time() >= AUTO_SQUARE_OFF_TIME and not redis_client.get(self.squared_off_key):
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Auto square-off time. Exiting all positions.")
            self.exit_all_positions("Auto Square-Off", use_market_order=True)
            redis_client.set(self.squared_off_key, "1", ex=43200)

    def check_for_expiry_day_exit(self):
        """Exits positions in contracts that expire today using a fast lookup."""
        today = datetime.now(IST).date()
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                instrument = self.nfo_lookup_map.get(trade.symbol)
                # FIX: Handle case where instrument expiry is already a date object or a string
                try:
                    expiry_date = date.fromisoformat(instrument['expiry']) if isinstance(instrument['expiry'], str) else instrument['expiry']
                    if instrument and expiry_date == today:
                        ot_logger.warning(f"EXPIRY DAY ({self.account.user.username}): Exiting {trade.symbol}.")
                        self.exit_trade(trade, "Expiry Day Exit", use_market_order=True)
                except (TypeError, KeyError, ValueError):
                    # Gracefully handle if instrument or expiry is missing/malformed
                    continue


    def check_exit_conditions(self, trade, current_ltp):
        """Checks target, stop-loss, and trailing stop-loss for a single trade."""
        trade.high_water_mark = max(trade.high_water_mark or current_ltp, current_ltp)
        
        target = trade.entry_price * (1 + self.account.option_target_percentage / 100)
        stop_loss = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
        trailing_sl = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)

        should_exit, reason = False, ""
        if current_ltp >= target: should_exit, reason = True, "Target Hit"
        elif current_ltp <= stop_loss: should_exit, reason = True, "Stop Loss Hit"
        elif current_ltp <= trailing_sl: should_exit, reason = True, "Trailing SL Hit"
        
        if should_exit:
            self.exit_trade(trade, reason)

    def exit_all_positions(self, reason, use_market_order=False):
        """Exits all open option positions."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Exiting all positions due to: {reason}")
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                self.exit_trade(trade, reason, use_market_order)

    def refresh_settings_periodically(self):
        """Refreshes account settings from the database every minute."""
        if time.time() - self.last_settings_refresh > 60:
            self.account.refresh_from_db()
            self.last_settings_refresh = time.time()

    def _sync_option_trade_and_pnl_from_db(self):
        """Syncs daily counts and realized P&L from the database to Redis on startup."""
        today = datetime.now(IST).date()
        self.account.refresh_from_db()

        if self.account.option_last_trade_date != today:
            self.account.option_last_trade_date = today
            self.account.option_call_trades_today = 0
            self.account.option_put_trades_today = 0
            self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
            redis_client.delete(self.limit_reached_key, self.squared_off_key, self.traded_symbols_key)
            redis_client.set(self.daily_pnl_key, 0, ex=86400)
        else:
            today_start = IST.localize(datetime.combine(today, dt_time.min))
            closed_pnl = sum(t.pnl for t in AlgoTrade.objects.filter(
                account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
            ) if t.pnl is not None)
            redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)

        pipe = redis_client.pipeline()
        pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:CE", self.account.option_call_trades_today)
        pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:PE", self.account.option_put_trades_today)
        pipe.setnx(self.wallet_key, self.account.option_wallet)
        pipe.expire(self.wallet_key, 86400)
        pipe.execute()


    def load_open_trades(self):
        """Loads open option trades from the DB into the cache."""
        open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='OPTION')
        self.open_trades_cache = {}
        for trade in open_trades:
            if trade.status == 'OPEN' and not trade.high_water_mark:
                trade.high_water_mark = trade.entry_price
            self.open_trades_cache[trade.id] = trade
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Loaded {len(self.open_trades_cache)} open trades.")

    def _find_best_option_contract(self, stock_data, option_type):
        """Finds the most suitable option contract based on a calculated target strike."""
        underlying_symbol = stock_data['symbol']
        ltp = stock_data['ltp']
        
        contracts = self.nfo_instruments.get(underlying_symbol, [])
        contracts = [c for c in contracts if c['instrument_type'] == option_type]
        if not contracts: return None, None

        today = datetime.now(IST).date()
        future_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if date.fromisoformat(c['expiry']) >= today])))
        if not future_expiries: return None, None

        selected_expiry = future_expiries[0]
        if (selected_expiry - today).days < DAYS_FOR_EXPIRY_ROLLOVER and len(future_expiries) > 1:
            selected_expiry = future_expiries[1]

        contracts_for_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == selected_expiry]
        strike_step = get_strike_step(ltp)
        target_price = ltp * (1 + (self.account.option_strike_percentage / 100.0) if option_type == 'CE' else 1 - (self.account.option_strike_percentage / 100.0))
        target_strike = round(target_price / strike_step) * strike_step

        best_match = min(contracts_for_expiry, key=lambda c: abs(c['strike'] - target_strike), default=None)
        return (best_match['tradingsymbol'], best_match['lot_size']) if best_match else (None, None)

    def _calculate_order_details(self, option_symbol, lot_size):
        """Fetches quote and calculates limit price and required capital."""
        quote = self.kite.quote(f"NFO:{option_symbol}")
        market_depth = quote.get(f"NFO:{option_symbol}", {}).get('depth', {}).get('sell')
        if not market_depth or not market_depth[0].get('price'):
            raise ValueError(f"Illiquid contract: {option_symbol}")
        
        ask_price = market_depth[0]['price']
        limit_price = round_to_tick(ask_price * 1.01)
        required_capital = limit_price * lot_size * self.account.option_lots
        return limit_price, required_capital

    def _has_sufficient_capital(self, required_capital, symbol):
        """Checks Redis wallet against required capital."""
        wallet_val = float(redis_client.get(self.wallet_key) or 0)
        if wallet_val < required_capital:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Insufficient wallet for {symbol}. Required: {required_capital:.2f}, available: {wallet_val:.2f}")
            return False
        return True

    def _can_place_trade(self, option_type):
        """Checks Redis for various trade limits before incrementing the count."""
        limit_flags = self._get_redis_set(self.limit_reached_key)
        if 'PNL_EXIT' in limit_flags: return False

        today_iso = datetime.now(IST).date().isoformat()
        call_count = int(redis_client.get(f"option_trade_count:{self.account.id}:{today_iso}:CE") or 0)
        put_count = int(redis_client.get(f"option_trade_count:{self.account.id}:{today_iso}:PE") or 0)
        
        if (call_count + put_count) >= self.account.option_max_total_trades > 0:
            if 'TOTAL' not in limit_flags:
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Max total trades limit reached.")
                redis_client.sadd(self.limit_reached_key, 'TOTAL')
            return False

        if option_type in limit_flags: return False
        
        if not self._check_and_increment_trade_count(option_type):
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): {option_type} trade limit reached.")
            redis_client.sadd(self.limit_reached_key, option_type)
            return False
            
        return True
    
    def _check_and_increment_trade_count(self, option_type):
        """Atomically checks and increments trade count in Redis."""
        key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
        max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        if max_trades <= 0: return False
        
        return redis_client.eval("""
            local count = redis.call('GET', KEYS[1]) or 0
            if tonumber(count) < tonumber(ARGV[1]) then
                return redis.call('INCR', KEYS[1])
            end
            return nil
        """, 1, key, max_trades)

    def _safe_decr_trade_count(self, option_type):
        """Atomically decrements trade count, ensuring it doesn't go below zero."""
        key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
        redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

    def _update_account_trade_count(self, option_type, increment):
        """Updates the trade count on the Account model instance."""
        with transaction.atomic():
            acc = Account.objects.select_for_update().get(id=self.account.id)
            if option_type == 'CE':
                acc.option_call_trades_today += increment
            else:
                acc.option_put_trades_today += increment
            acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
            self.account = acc

    def _get_exit_limit_price(self, symbol):
        """Gets a suitable limit price for an exit order."""
        quote = self.kite.quote(f"NFO:{symbol}")
        market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('buy')
        if not market_depth or not market_depth[0].get('price'): raise ValueError(f"Illiquid contract on exit: {symbol}")
        bid_price = market_depth[0]['price']
        return round_to_tick(bid_price * 0.99)

    def _get_entry_limit_price(self, symbol):
        """Gets a suitable limit price for a chased entry order."""
        quote = self.kite.quote(f"NFO:{symbol}")
        market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('sell')
        if not market_depth or not market_depth[0].get('price'): raise ValueError(f"Illiquid contract on entry chase: {symbol}")
        ask_price = market_depth[0]['price']
        return round_to_tick(ask_price * 1.01)

    def _batch_update_watermarks(self):
        """Efficiently saves all watermark updates to the database."""
        if time.time() - self.last_watermark_update_time < 5: return
            
        trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if trades_to_update:
            try:
                AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark'])
                self.last_watermark_update_time = time.time()
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Batch watermark update failed: {e}")

    def _get_redis_json(self, key, default=None):
        """Safely gets and decodes a JSON object from Redis."""
        try:
            raw = redis_client.get(key)
            return json.loads(raw) if raw else default
        except (redis.RedisError, json.JSONDecodeError, TypeError):
            return default

    def _get_redis_set(self, key):
        """Safely gets a set from Redis, correctly handling both bytes and strings."""
        try:
            raw_set = redis_client.smembers(key) or set()
            return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
        except redis.RedisError as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
            return set()

    def _filter_candidates(self, candidates, option_type):
        """Applies user-defined filters to a list of potential trade candidates."""
        if not candidates: return []

        if self.account.option_use_sector_filter:
            key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
            sectors = self._get_redis_json(key, [])
            allowed = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
            candidates = [c for c in candidates if c.get('sector') in allowed]

        threshold = self.account.option_gainer_change_threshold if option_type == 'CE' else self.account.option_loser_change_threshold
        op = float.__lt__ if option_type == 'CE' else float.__gt__
        candidates = [c for c in candidates if op(c.get('change', 0), threshold)]
        
        return candidates

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with retry logic."""
        return self.kite.place_order(**kwargs)

