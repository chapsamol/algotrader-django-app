import logging
import threading
import time
import json
import redis
import math
import pytz
from datetime import date, datetime, time as dt_time
from django.core.management.base import BaseCommand
from django.db import transaction
from django.contrib.auth.models import User
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection
from django.conf import settings
from django.utils import timezone
from kiteconnect import exceptions as kite_exceptions
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from concurrent.futures import ThreadPoolExecutor
import asyncio

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # Default to INFO, adjustable via settings
logging.getLogger('').handlers = []  # Clear default handlers for rotation
logging.basicConfig(filename='algotrading.log', level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', filemode='a')

redis_client = get_redis_connection()
if not redis_client:
    logger.critical("Failed to initialize Redis connection. Exiting.")
    exit(1)

# --- Global state for managing all client threads ---
running_client_threads = {}
master_lock = threading.Lock()

def is_trading_window_open(account):
    """Checks if the current time is within the user-defined trading window."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    is_open = account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5
    logger.info(f"ALGO ({account.user.username}): Trading window check - Current time: {now.time()}, Start: {account.trading_start_time}, End: {account.trading_end_time}, Weekday: {now.weekday()}, Is open: {is_open}")
    return is_open

class TradingClient:
    SETTINGS_REFRESH_INTERVAL = 120  # seconds
    CIRCUIT_LIMITS_REFRESH_INTERVAL = 300  # 5 minutes

    def __init__(self, account):
        logger.info(f"ALGO ({account.user.username}): Initializing TradingClient for account {account.id}")
        self._last_settings_refresh = time.time()
        self._last_circuit_limits_refresh = time.time()
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.last_reset_date = None
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{date.today()}"
        self.total_trades_key = f"total_trades:{self.account.id}:{date.today()}"
        self.circuit_limits = {}
        self._load_circuit_limits()
        if not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Invalid account configuration. Missing capital or trade limits.")
            self.is_running = False
        if (self.account.max_buy_trades_per_day + self.account.max_sell_trades_per_day > self.account.max_total_trades_per_day):
            logger.warning(f"ALGO ({self.account.user.username}): Inconsistent trade limits. Buy + Sell ({self.account.max_buy_trades_per_day} + {self.account.max_sell_trades_per_day}) exceeds total ({self.account.max_total_trades_per_day}).")
        logger.info(f"ALGO ({self.account.user.username}): TradingClient initialized. is_running: {self.is_running}")

    def _maybe_refresh_settings(self):
        now = time.time()
        if now - self._last_settings_refresh >= self.SETTINGS_REFRESH_INTERVAL:
            self.account.refresh_from_db()
            self._last_settings_refresh = now
        if now - self._last_circuit_limits_refresh >= self.CIRCUIT_LIMITS_REFRESH_INTERVAL:
            self._load_circuit_limits()
            self._last_circuit_limits_refresh = now

    def _load_circuit_limits(self):
        try:
            limits_raw = redis_client.get('circuit_limits')
            self.circuit_limits = json.loads(limits_raw) if limits_raw else {}
            logger.info(f"ALGO ({self.account.user.username}): Loaded circuit limits from Redis: {len(self.circuit_limits)} symbols")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Could not load circuit limits from Redis: {e}")

    def daily_reset(self):
        today = date.today()
        if self.last_reset_date != today:
            logger.info(f"ALGO ({self.account.user.username}): New day. Resetting state.")
            try:
                with redis_client.pipeline() as pipe:
                    pipe.delete(
                        self.gainer_watchlist_key, self.loser_watchlist_key, self.exiting_trades_key,
                        self.monitored_symbols_key, self.traded_symbols_key,
                        f"trade_count:{self.account.id}:{today}:BUY",
                        f"trade_count:{self.account.id}:{today}:SELL",
                        self.total_trades_key
                    )
                    pipe.execute()
                self.last_reset_date = today
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=0.1, min=0.2, max=1.0))
    def get_trade_counts(self):
        today = date.today()
        buy_key = f"trade_count:{self.account.id}:{today}:BUY"
        sell_key = f"trade_count:{self.account.id}:{today}:SELL"
        total_key = self.total_trades_key
        with redis_client.pipeline() as pipe:
            pipe.get(buy_key)
            pipe.get(sell_key)
            pipe.get(total_key)
            buy_count, sell_count, total_count = pipe.execute()
        counts = {
            'BUY': int(buy_count) if buy_count else 0,
            'SELL': int(sell_count) if sell_count else 0,
            'TOTAL': int(total_count) if total_count else 0
        }
        logger.info(f"ALGO ({self.account.user.username}): Retrieved trade counts - BUY: {counts['BUY']}, SELL: {counts['SELL']}, TOTAL: {counts['TOTAL']}")
        return counts

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=0.1, min=0.2, max=1.0))
    def increment_trade_count(self, trade_type):
        lock_key = f"trade_lock:{self.account.id}:{date.today()}"
        today = date.today()
        trade_key = f"trade_count:{self.account.id}:{today}:{trade_type}"
        total_key = self.total_trades_key
        lock = redis_client.lock(lock_key, timeout=30)

        try:
            with lock:
                counts = self.get_trade_counts()
                if counts['TOTAL'] >= self.account.max_total_trades_per_day:
                    logger.warning(f"ALGO ({self.account.user.username}): Total trade limit reached ({counts['TOTAL']}/{self.account.max_total_trades_per_day})")
                    return False
                if trade_type == 'BUY' and counts['BUY'] >= self.account.max_buy_trades_per_day:
                    logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit reached ({counts['BUY']}/{self.account.max_buy_trades_per_day})")
                    return False
                if trade_type == 'SELL' and counts['SELL'] >= self.account.max_sell_trades_per_day:
                    logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit reached ({counts['SELL']}/{self.account.max_sell_trades_per_day})")
                    return False

                with redis_client.pipeline() as pipe:
                    pipe.incr(trade_key)
                    pipe.incr(total_key)
                    pipe.expire(trade_key, 86400)
                    pipe.expire(total_key, 86400)
                    new_trade_count, new_total_count, *_ = pipe.execute()
                logger.info(f"ALGO ({self.account.user.username}): Incremented {trade_type} count to {new_trade_count}, total to {new_total_count}")
                return True
        except redis.exceptions.LockError as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed to acquire lock for trade count increment: {e}")
            return False

    def wait_until(self, target_time):
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5:
                return False
            if now.time() >= target_time:
                return True
            time.sleep(0.1)
        return False

    def update_watchlist(self):
        self.daily_reset()
        threading.Thread(target=self.populate_short_watchlist, daemon=True).start()
        threading.Thread(target=self.populate_long_watchlist, daemon=True).start()

    def populate_short_watchlist(self):
        if not self.wait_until(self.account.short_entry_start_time):
            return
        while self.is_running:
            try:
                self._maybe_refresh_settings()
                counts = self.get_trade_counts()
                if counts['SELL'] >= self.account.max_sell_trades_per_day or counts['TOTAL'] >= self.account.max_total_trades_per_day:
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(60)
                    continue
                top_losers_raw = redis_client.get('top_losers')
                losers_list = json.loads(top_losers_raw) if top_losers_raw else []
                loser_candidates = [l for l in losers_list if l['change'] >= self.account.loser_change_threshold][:self.account.top_n_candidates]
                logger.info(f"ALGO ({self.account.user.username}): Top falling stocks before filtration : {loser_candidates}")
                if self.account.use_sector_filter:
                    bottom_sectors_raw = redis_client.get('bottom_sectors')
                    bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                    top_falling_sector_names = {s['sector'] for s in bottom_sectors[:self.account.top_n_sectors]}
                    loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]
                    if not loser_candidates:
                        redis_client.delete(self.loser_watchlist_key)
                        logger.warning(f"ALGO ({self.account.user.username}): No loser candidates after sector filter. Filtered sectors: {top_falling_sector_names}")
                with redis_client.pipeline() as pipe:
                    for loser in loser_candidates:
                        pipe.hset(self.loser_watchlist_key, loser['symbol'], json.dumps(loser))
                    pipe.execute()
                time.sleep(0.1)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in populate_short_watchlist: {e}")
                redis_client.delete(self.loser_watchlist_key)
                time.sleep(0.1)

    def populate_long_watchlist(self):
        if not self.wait_until(self.account.long_entry_start_time):
            return
        while self.is_running:
            try:
                self._maybe_refresh_settings()
                counts = self.get_trade_counts()
                if counts['BUY'] >= self.account.max_buy_trades_per_day or counts['TOTAL'] >= self.account.max_total_trades_per_day:
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(60)
                    continue
                top_gainers_raw = redis_client.get('top_gainers')
                gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                gainer_candidates = [g for g in gainers_list if g['change'] <= self.account.gainer_change_threshold][:self.account.top_n_candidates]
                logger.info(f"ALGO ({self.account.user.username}): Top gaining stocks before filtration : {gainer_candidates}")
                if self.account.use_sector_filter:
                    top_sectors_raw = redis_client.get('top_sectors')
                    top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                    top_gaining_sector_names = {s['sector'] for s in top_sectors[:self.account.top_n_sectors]}
                    filtered_gainers = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]
                    if not filtered_gainers:
                        redis_client.delete(self.gainer_watchlist_key)
                        logger.warning(f"ALGO ({self.account.user.username}): No gainer candidates after sector filter. Filtered sectors: {top_gaining_sector_names}")
                    gainer_candidates = filtered_gainers
                with redis_client.pipeline() as pipe:
                    for gainer in gainer_candidates:
                        pipe.hset(self.gainer_watchlist_key, gainer['symbol'], json.dumps(gainer))
                    pipe.execute()
                time.sleep(0.1)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in populate_long_watchlist: {e}")
                redis_client.delete(self.gainer_watchlist_key)
                time.sleep(0.1)

    def check_for_breakouts(self, ticks, instrument_map, today_traded_symbols, trade_counts):
        with self.lock:
            try:
                if trade_counts['TOTAL'] >= self.account.max_total_trades_per_day:
                    logger.warning(f"ALGO ({self.account.user.username}): Total trade limit reached ({trade_counts['TOTAL']}/{self.account.max_total_trades_per_day})")
                    return
                for tick in ticks:
                    tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
                    if not tick_symbol or tick_symbol in today_traded_symbols:
                        continue
                    symbol_lock_key = f"symbol_lock:{tick_symbol}"
                    lock = redis_client.lock(symbol_lock_key, timeout=10)
                    try:
                        with lock:
                            # BUY Logic
                            if trade_counts['BUY'] < self.account.max_buy_trades_per_day:
                                stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
                                if stock_data_raw and tick['last_price'] >= json.loads(stock_data_raw)['day_high']:
                                    limits = self.circuit_limits.get(tick_symbol)
                                    if limits and tick['last_price'] >= limits['upper']:
                                        logger.warning(f"ALGO ({self.account.user.username}): SKIPPING BUY for {tick_symbol} - Upper circuit")
                                        redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                                        continue
                                    if self.increment_trade_count('BUY'):
                                        self.place_algo_trade(json.loads(stock_data_raw), 'BUY')
                                        redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                            # SELL Logic
                            if trade_counts['SELL'] < self.account.max_sell_trades_per_day:
                                stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
                                if stock_data_raw and tick['last_price'] <= json.loads(stock_data_raw)['day_low']:
                                    limits = self.circuit_limits.get(tick_symbol)
                                    if limits and tick['last_price'] <= limits['lower']:
                                        logger.warning(f"ALGO ({self.account.user.username}): SKIPPING SELL for {tick_symbol} - Lower circuit")
                                        redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                                        continue
                                    if self.increment_trade_count('SELL'):
                                        self.place_algo_trade(json.loads(stock_data_raw), 'SELL')
                                        redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                    except redis.exceptions.LockError as e:
                        logger.warning(f"ALGO ({self.account.user.username}): Failed to acquire symbol lock for {tick_symbol}: {e}")
                    finally:
                        lock.release()
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.5), reraise=True)
    def place_order_with_retry(self, **kwargs):
        order_id = self.kite.place_order(**kwargs)
        logger.info(f"ALGO ({self.account.user.username}): Order placed. Order ID: {order_id}")
        return order_id

    def place_algo_trade(self, stock, transaction_type):
        symbol = stock['symbol']
        ltp = stock['ltp']
        quantity = math.floor(self.account.algotrading_capital / ltp)
        if quantity == 0:
            logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}")
            return
        index_symbol, index_at_entry = None, None
        if self.account.use_index_exit:
            index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
            if index_symbol:
                try:
                    full_index_symbol = index_symbol if index_symbol.startswith("NSE:") else f"NSE:{index_symbol}"
                    quote = self.kite.quote(full_index_symbol)
                    index_at_entry = quote[full_index_symbol]['last_price']
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Failed to fetch index for {symbol}: {e}")
                    index_symbol, index_at_entry = None, None
        order_id = self.place_order_with_retry(
            variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
            tradingsymbol=symbol, transaction_type=transaction_type,
            quantity=quantity, product=self.kite.PRODUCT_MIS, order_type=self.kite.ORDER_TYPE_MARKET
        )
        AlgoTrade.objects.create(
            account=self.account, symbol=symbol, transaction_type=transaction_type,
            entry_price=ltp, quantity=quantity, entry_order_id=order_id,
            status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry
        )
        redis_client.sadd(self.traded_symbols_key, symbol)
        redis_client.expire(self.traded_symbols_key, 86400)
        logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.5))
    def get_open_trades_from_db(self):
        open_trades = AlgoTrade.objects.filter(account=self.account, status='OPEN')
        logger.info(f"ALGO ({self.account.user.username}): Retrieved {open_trades.count()} open trades")
        return open_trades

    def monitor_trades(self, ticks, instrument_map):
        open_trades = self.get_open_trades_from_db()
        if not open_trades:
            return
        exiting_trades = redis_client.smembers(self.exiting_trades_key)
        for trade in open_trades:
            if str(trade.id) in exiting_trades:
                continue
            stock_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.symbol), None)
            if stock_tick:
                self.monitor_stock_exit(trade, stock_tick['last_price'])
            if self.account.use_index_exit and trade.index_symbol:
                if str(trade.id) in exiting_trades:
                    continue
                index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
                if index_tick:
                    self.monitor_index_exit(trade, index_tick['last_price'])

    def monitor_stock_exit(self, trade, stock_ltp):
        try:
            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
            else:
                trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
            trade.save()
            should_exit, exit_reason = self._evaluate_exit_conditions(trade, stock_ltp, is_index=False)
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit: {e}")

    def monitor_index_exit(self, trade, index_ltp):
        try:
            if trade.transaction_type == 'BUY':
                trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
            else:
                trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
            trade.save()
            should_exit, exit_reason = self._evaluate_exit_conditions(trade, index_ltp, is_index=True)
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit: {e}")

    def _evaluate_exit_conditions(self, trade, ltp, is_index):
        if trade.transaction_type == 'BUY':
            target = trade.entry_price * (1 + (self.account.algotrading_target_percentage if not is_index else self.account.index_target_percentage) / 100)
            stop_loss = trade.entry_price * (1 - (self.account.algotrading_stoploss_percentage if not is_index else self.account.index_stoploss_percentage) / 100)
            trailing_sl = (trade.high_water_mark if not is_index else trade.index_high_water_mark) * (1 - (self.account.algotrading_trailing_stoploss_percentage if not is_index else self.account.index_trailing_stoploss_percentage) / 100)
            if ltp >= target:
                return True, f"{'Index' if is_index else 'Stock'} Target Hit"
            elif ltp <= stop_loss:
                return True, f"{'Index' if is_index else 'Stock'} Stop Loss Hit"
            elif ltp <= trailing_sl:
                return True, f"{'Index' if is_index else 'Stock'} Trailing SL Hit"
        else:
            target = trade.entry_price * (1 - (self.account.algotrading_target_percentage if not is_index else self.account.index_target_percentage) / 100)
            stop_loss = trade.entry_price * (1 + (self.account.algotrading_stoploss_percentage if not is_index else self.account.index_stoploss_percentage) / 100)
            trailing_sl = (trade.low_water_mark if not is_index else trade.index_low_water_mark) * (1 + (self.account.algotrading_trailing_stoploss_percentage if not is_index else self.account.index_trailing_stoploss_percentage) / 100)
            if ltp <= target:
                return True, f"{'Index' if is_index else 'Stock'} Target Hit"
            elif ltp >= stop_loss:
                return True, f"{'Index' if is_index else 'Stock'} Stop Loss Hit"
            elif ltp >= trailing_sl:
                return True, f"{'Index' if is_index else 'Stock'} Trailing SL Hit"
        return False, ""

    def exit_trade(self, trade):
        lock_key = f"exit_lock_{trade.id}"
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                redis_client.sadd(self.exiting_trades_key, trade.id)
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS, order_type=self.kite.ORDER_TYPE_MARKET
                )
                trade.status = 'PENDING_EXIT'
                trade.exit_order_id = order_id
                trade.save()
                logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}")
            finally:
                redis_client.srem(self.exiting_trades_key, trade.id)
                redis_client.delete(lock_key)
        else:
            logger.warning(f"ALGO ({self.account.user.username}): Failed to acquire exit lock for trade {trade.id}")

    @transaction.atomic
    def reconcile_trades(self):
        if not self.kite:
            return
        pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
        for trade in pending_entries:
            try:
                order_history = self.kite.order_history(trade.entry_order_id)
                if order_history and order_history[-1]['status'] == 'COMPLETE':
                    trade.status = 'OPEN'
                    trade.entry_price = order_history[-1]['average_price']
                    trade.high_water_mark = trade.entry_price
                    trade.low_water_mark = trade.entry_price
                    if trade.index_at_entry:
                        trade.index_high_water_mark = trade.index_at_entry
                        trade.index_low_water_mark = trade.index_at_entry
                    trade.save()
                    redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                    if trade.index_symbol:
                        redis_client.sadd(self.monitored_symbols_key, trade.index_symbol)
                    logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}")
                elif order_history and order_history[-1]['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'FAILED'
                    trade.save()
                    logger.info(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} failed")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")
        pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
        for trade in pending_exits:
            try:
                order_history = self.kite.order_history(trade.exit_order_id)
                if order_history and order_history[-1]['status'] == 'COMPLETE':
                    trade.status = 'CLOSED'
                    trade.exit_price = order_history[-1]['average_price']
                    trade.exit_time = timezone.now()
                    trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                elif order_history and order_history[-1]['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                if trade.status in ['CLOSED', 'OPEN']:
                    trade.save()
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    if trade.status == 'CLOSED':
                        redis_client.srem(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            redis_client.srem(self.monitored_symbols_key, trade.index_symbol)
                    logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")

    def run(self):
        logger.info(f"ALGO ({self.account.user.username}): Starting trading thread")
        self.daily_reset()
        threading.Thread(target=self.update_watchlist, daemon=True).start()
        while self.is_running:
            if is_trading_window_open(self.account):
                self.reconcile_trades()
            time.sleep(0.1)

async def process_client_ticks(client_instance, ticks, instrument_map, today_traded_symbols, trade_counts):
    with client_instance.lock:
        await asyncio.to_thread(client_instance.check_for_breakouts, ticks, instrument_map, today_traded_symbols, trade_counts)
        await asyncio.to_thread(client_instance.monitor_trades, ticks, instrument_map)

async def master_tick_listener():
    if not redis_client:
        return
    pubsub = redis_client.pubsub()
    pubsub.subscribe(f'ticks_channel')
    logger.info("ALGO: Master Tick Listener subscribed to Redis channel.")
    instrument_map_raw = redis_client.get('instrument_map')
    instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
    while True:
        try:
            with master_lock:
                message = await asyncio.to_thread(pubsub.get_message, timeout=1.0)
                if message and message['type'] == 'message':
                    ticks = json.loads(message['data'])
                    active_clients = list(running_client_threads.values())
                    if not active_clients:
                        continue
                    pipe = redis_client.pipeline()
                    today = date.today()
                    for client_data in active_clients:
                        acc_id = client_data['instance'].account.id
                        pipe.smembers(f"watchlist:gainer:{acc_id}")
                        pipe.smembers(f"watchlist:loser:{acc_id}")
                        pipe.smembers(f"monitored_symbols:{acc_id}")
                        pipe.get(f"trade_count:{acc_id}:{today}:BUY")
                        pipe.get(f"trade_count:{acc_id}:{today}:SELL")
                        pipe.get(f"total_trades:{acc_id}:{today}")
                        pipe.smembers(f"traded_symbols:{acc_id}:{today}")
                    results = pipe.execute()
                    all_watched_symbols = set()
                    traded_symbols_by_account = {}
                    trade_counts_by_account = {}
                    for i, client_data in enumerate(active_clients):
                        acc_id = client_data['instance'].account.id
                        all_watched_symbols.update(results[i*7])
                        all_watched_symbols.update(results[i*7+1])
                        all_watched_symbols.update(results[i*7+2])
                        trade_counts_by_account[acc_id] = {
                            'BUY': int(results[i*7+3]) if results[i*7+3] else 0,
                            'SELL': int(results[i*7+4]) if results[i*7+4] else 0,
                            'TOTAL': int(results[i*7+5]) if results[i*7+5] else 0,
                        }
                        traded_symbols_by_account[acc_id] = results[i*7+6]
                    relevant_ticks = [tick for tick in ticks if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in all_watched_symbols]
                    if relevant_ticks:
                        tasks = []
                        for client_data in active_clients:
                            client_instance = client_data['instance']
                            if is_trading_window_open(client_instance.account):
                                tasks.append(process_client_ticks(client_instance, relevant_ticks, instrument_map, traded_symbols_by_account.get(client_instance.account.id, set()), trade_counts_by_account.get(client_instance.account.id, {})))
                        await asyncio.gather(*tasks)
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
            await asyncio.sleep(1)
            pubsub.close()
            pubsub = redis_client.pubsub()
            pubsub.subscribe(f'ticks_channel')
        except Exception as e:
            logger.error(f"ALGO: Unexpected error in tick listener: {e}. Restarting...")
            await asyncio.sleep(1)
            pubsub.close()
            pubsub = redis_client.pubsub()
            pubsub.subscribe(f'ticks_channel')

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        logger.info("ALGO: Starting Command.handle")
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))
        asyncio.run(master_tick_listener())
        with ThreadPoolExecutor(max_workers=100) as executor:
            while True:
                with master_lock:
                    active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
                    active_account_ids = {acc.id for acc in active_accounts}
                    for account_id, client_data in list(running_client_threads.items()):
                        if account_id not in active_account_ids:
                            client_data['instance'].is_running = False
                            del running_client_threads[account_id]
                    for account in active_accounts:
                        if account.id not in running_client_threads:
                            client_instance = TradingClient(account)
                            future = executor.submit(client_instance.run)
                            running_client_threads[account.id] = {'future': future, 'instance': client_instance}
                self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
                time.sleep(60)