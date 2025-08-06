import logging
import threading
import time
import json
import redis
import math
import pytz
import signal
import sys
from datetime import date, datetime, time as dt_time, timedelta
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from django.core.management.base import BaseCommand
from django.db import transaction, models, OperationalError
from django.contrib.auth.models import User
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection
from django.conf import settings
from django.utils import timezone
from kiteconnect import exceptions as kite_exceptions
from tenacity import retry, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Lua script for atomic trade count increment ---
LUA_SCRIPT_ATOMIC_INCREMENT = """
local key = KEYS[1]
local max_trades = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])

local current_count = redis.call('GET', key) or 0
current_count = tonumber(current_count)

if current_count >= max_trades then
    return {0, current_count}
end

current_count = redis.call('INCR', key)
if current_count == 1 then
    redis.call('EXPIRE', key, ttl)
end

return {1, current_count}
"""

# Register the Lua script with Redis
try:
    atomic_increment_script = redis_client.register_script(LUA_SCRIPT_ATOMIC_INCREMENT)
except redis.exceptions.ConnectionError as e:
    logger.error(f"Failed to register Lua script: {e}")
    atomic_increment_script = None

# --- Global state for managing all client threads ---
running_client_threads = {}
master_lock = threading.Lock()
shutdown_event = threading.Event()

def is_trading_window_open(account):
    """Checks if the current time is within the user-defined trading window."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5

@contextmanager
def redis_connection():
    """Context manager for Redis connection with reconnection logic."""
    try:
        yield redis_client
    except redis.exceptions.ConnectionError as e:
        logger.error(f"Redis connection error: {e}. Attempting to reconnect...")
        time.sleep(5)
        try:
            redis_client.ping()
            yield redis_client
        except redis.exceptions.ConnectionError as e:
            logger.error(f"Redis reconnection failed: {e}")
            raise

class TradingClient:
    """
    Manages trading logic for a single client account with improved resilience.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{date.today()}"
        self.last_reset_date = None
        self.health_status = {"last_heartbeat": time.time(), "errors": 0}

        if not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Invalid account configuration. Disabling thread.")
            self.is_running = False

    def daily_reset(self):
        """Resets all Redis state for a new trading day."""
        today = date.today()
        if self.last_reset_date != today:
            logger.info(f"ALGO ({self.account.user.username}): New day. Resetting state.")
            try:
                with redis_connection() as client:
                    pipe = client.pipeline()
                    pipe.delete(self.gainer_watchlist_key, self.loser_watchlist_key, self.exiting_trades_key, self.monitored_symbols_key)
                    pipe.delete(f"trade_count:{self.account.id}:{today}:BUY", f"trade_count:{self.account.id}:{today}:SELL")
                    yesterday_key = f"traded_symbols:{self.account.id}:{date.today() - timedelta(days=1)}"
                    pipe.delete(yesterday_key)
                    pipe.execute()
                self.last_reset_date = today
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")
                self.health_status["errors"] += 1

    def get_health_status(self):
        """Returns the health status of the trading client."""
        return {
            "account_id": self.account.id,
            "username": self.account.user.username,
            "is_running": self.is_running,
            "last_heartbeat": self.health_status["last_heartbeat"],
            "errors": self.health_status["errors"]
        }

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    def get_trade_count(self, trade_type):
        """Gets the current trade count for a specific type from Redis."""
        key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
        with redis_connection() as client:
            count = client.get(key)
        return int(count) if count else 0

    def increment_trade_count(self, trade_type):
        """Atomically increments the trade count using Lua script."""
        key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"  # Fixed f-string
        max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day
        try:
            with redis_connection() as client:
                if not atomic_increment_script:
                    raise redis.exceptions.ConnectionError("Lua script not registered")
                success, new_count = atomic_increment_script(keys=[key], args=[max_trades, 86400])
                if success == 1:
                    logger.info(f"ALGO ({self.account.user.username}): Incremented {trade_type} trade count to {new_count}")
                    return True, new_count
                else:
                    logger.warning(f"ALGO ({self.account.user.username}): {trade_type} trade limit reached ({new_count}/{max_trades})")
                    return False, new_count
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO ({self.account.user.username}): Redis error in increment_trade_count: {e}")
            self.health_status["errors"] += 1
            return False, self.get_trade_count(trade_type)

    def wait_until(self, target_time):
        """Waits until the specified time in IST, respecting weekends and shutdown."""
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running and not shutdown_event.is_set():
            now = datetime.now(ist)
            if now.weekday() >= 5: return False
            if now.time() >= target_time: return True
            time.sleep(1)
        return False

    def update_watchlist(self):
        """Starts separate threads for populating long and short watchlists."""
        self.daily_reset()
        short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
        short_watchlist_thread.start()
        long_watchlist_thread.start()

    def populate_short_watchlist(self):
        if not self.wait_until(self.account.short_entry_start_time): return
        
        while self.is_running and not shutdown_event.is_set():
            try:
                if self.get_trade_count('SELL') >= self.account.max_sell_trades_per_day:
                    with redis_connection() as client:
                        client.delete(self.loser_watchlist_key)
                    time.sleep(60)
                    continue

                with redis_connection() as client:
                    top_losers_raw = client.get('top_losers')
                    losers_list = json.loads(top_losers_raw) if top_losers_raw else []
                
                loser_candidates = [l for l in losers_list if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]
                
                if self.account.use_sector_filter:
                    with redis_connection() as client:
                        bottom_sectors_raw = client.get('bottom_sectors')
                        bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                    top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                    loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]

                with redis_connection() as client:
                    for loser in loser_candidates:
                        client.hset(self.loser_watchlist_key, loser['symbol'], json.dumps(loser))
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}")
                self.health_status["errors"] += 1
                time.sleep(30)

    def populate_long_watchlist(self):
        if not self.wait_until(self.account.long_entry_start_time): return

        while self.is_running and not shutdown_event.is_set():
            try:
                if self.get_trade_count('BUY') >= self.account.max_buy_trades_per_day:
                    with redis_connection() as client:
                        client.delete(self.gainer_watchlist_key)
                    time.sleep(60)
                    continue

                with redis_connection() as client:
                    top_gainers_raw = client.get('top_gainers')
                    gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                gainer_candidates = [g for g in gainers_list if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]

                if self.account.use_sector_filter:
                    with redis_connection() as client:
                        top_sectors_raw = client.get('top_sectors')
                        top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                    top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                    gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]

                with redis_connection() as client:
                    for gainer in gainer_candidates:
                        client.hset(self.gainer_watchlist_key, gainer['symbol'], json.dumps(gainer))
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}")
                self.health_status["errors"] += 1
                time.sleep(30)

    def check_for_breakouts(self, ticks, instrument_map, today_traded_symbols, trade_counts):
        """
        Checks for breakout conditions using pre-fetched data and atomic trade count increment.
        """
        with self.lock:
            try:
                buy_trades_placed = trade_counts.get('BUY', 0)
                sell_trades_placed = trade_counts.get('SELL', 0)
                total_trades = buy_trades_placed + sell_trades_placed

                if total_trades >= self.account.max_total_trades_per_day:
                    return
                
                for tick in ticks:
                    tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
                    if not tick_symbol or tick_symbol in today_traded_symbols: continue

                    if buy_trades_placed < self.account.max_buy_trades_per_day:
                        with redis_connection() as client:
                            stock_data_raw = client.hget(self.gainer_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] >= stock_to_watch['day_high']:
                                success, _ = self.increment_trade_count('BUY')
                                if success:
                                    self.place_algo_trade(stock_to_watch, 'BUY')
                                    with redis_connection() as client:
                                        client.hdel(self.gainer_watchlist_key, tick_symbol)
                                else:
                                    with redis_connection() as client:
                                        client.decr(f"trade_count:{self.account.id}:{date.today()}:BUY")

                    if sell_trades_placed < self.account.max_sell_trades_per_day:
                        with redis_connection() as client:
                            stock_data_raw = client.hget(self.loser_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] <= stock_to_watch['day_low']:
                                success, _ = self.increment_trade_count('SELL')
                                if success:
                                    self.place_algo_trade(stock_to_watch, 'SELL')
                                    with redis_connection() as client:
                                        client.hdel(self.loser_watchlist_key, tick_symbol)
                                else:
                                    with redis_connection() as client:
                                        client.decr(f"trade_count:{self.account.id}:{date.today()}:SELL")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}")
                self.health_status["errors"] += 1

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10), reraise=True)
    def place_order_with_retry(self, **kwargs):
        """Places an order with retry logic."""
        return self.kite.place_order(**kwargs)

    def place_algo_trade(self, stock, transaction_type):
        """Places an algo trade and updates all necessary Redis state."""
        try:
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
                        full_index_symbol = f"NSE:{index_symbol}" if not index_symbol.startswith("NSE:") else index_symbol
                        quote = self.kite.quote(full_index_symbol)
                        index_at_entry = quote[full_index_symbol]['last_price']
                    except Exception as e:
                        logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Reverting to stock-based exit. Error: {e}")
                        index_symbol, index_at_entry = None, None
                else:
                    logger.warning(f"ALGO ({self.account.user.username}): No index mapping for {symbol}. Using stock-based exit.")

            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            AlgoTrade.objects.create(
                account=self.account, symbol=symbol, transaction_type=transaction_type,
                entry_price=ltp, quantity=quantity, entry_order_id=order_id,
                status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry,
            )
            with redis_connection() as client:
                client.sadd(self.traded_symbols_key, symbol)
                client.expire(self.traded_symbols_key, 86400)
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")
            self.health_status["errors"] += 1

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def get_open_trades_from_db(self):
        """Fetches open trades from the database with retry logic."""
        try:
            return AlgoTrade.objects.filter(account=self.account, status='OPEN')
        except OperationalError as e:
            logger.error(f"ALGO ({self.account.user.username}): Database error in get_open_trades: {e}")
            self.health_status["errors"] += 1
            raise

    def monitor_trades(self, ticks, instrument_map):
        """Monitors open trades for exit conditions."""
        try:
            open_trades = self.get_open_trades_from_db()
            if not open_trades: return
            
            with redis_connection() as client:
                exiting_trades = client.smembers(self.exiting_trades_key)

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
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}")
            self.health_status["errors"] += 1

    def monitor_stock_exit(self, trade, stock_ltp):
        """Checks and acts on stock-based exit conditions."""
        try:
            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if trade_to_update.transaction_type == 'BUY':
                    trade_to_update.high_water_mark = max(trade_to_update.high_water_mark or stock_ltp, stock_ltp)
                else:
                    trade_to_update.low_water_mark = min(trade_to_update.low_water_mark or stock_ltp, stock_ltp)
                trade_to_update.save()
                trade.refresh_from_db()

            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp >= target: should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp <= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp <= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"
            else:
                target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp <= target: should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp >= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp >= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except AlgoTrade.DoesNotExist:
            logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer exists for stock exit monitoring.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}")
            self.health_status["errors"] += 1

    def monitor_index_exit(self, trade, index_ltp):
        """Checks and acts on index-based exit conditions."""
        try:
            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if trade_to_update.transaction_type == 'BUY':
                    trade_to_update.index_high_water_mark = max(trade_to_update.index_high_water_mark or index_ltp, index_ltp)
                else:
                    trade_to_update.index_low_water_mark = min(trade_to_update.index_low_water_mark or index_ltp, index_ltp)
                trade_to_update.save()
                trade.refresh_from_db()

            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)
                if index_ltp >= target: should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp <= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp <= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"
            else:
                target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                if index_ltp <= target: should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp >= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp >= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except AlgoTrade.DoesNotExist:
            logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer exists for index exit monitoring.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}")
            self.health_status["errors"] += 1

    def exit_trade(self, trade):
        """Places an exit order with atomic Redis flagging."""
        try:
            with redis_connection() as client:
                client.sadd(self.exiting_trades_key, trade.id)
                lock_key = f"exit_lock_{trade.id}"
                if not client.set(lock_key, 'locked', nx=True, ex=60):
                    return
            try:
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )
                with transaction.atomic():
                    trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    trade_to_update.status = 'PENDING_EXIT'
                    trade_to_update.exit_order_id = order_id
                    trade_to_update.save()
                logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}")
                with redis_connection() as client:
                    client.srem(self.exiting_trades_key, trade.id)
                    client.delete(lock_key)
                self.health_status["errors"] += 1
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO ({self.account.user.username}): Redis error in exit_trade: {e}")
            self.health_status["errors"] += 1

    @transaction.atomic
    def reconcile_trades(self):
        if not self.kite: return
        try:
            pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
            for trade in pending_entries:
                try:
                    order_history = self.kite.order_history(trade.entry_order_id)
                    if not order_history: continue
                    last_order = order_history[-1]
                    if last_order['status'] == 'COMPLETE':
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        trade.high_water_mark = trade.entry_price
                        trade.low_water_mark = trade.entry_price
                        if trade.index_at_entry:
                            trade.index_high_water_mark = trade.index_at_entry
                            trade.index_low_water_mark = trade.index_at_entry
                        trade.save()
                        with redis_connection() as client:
                            client.sadd(self.monitored_symbols_key, trade.symbol)
                            if trade.index_symbol:
                                client.sadd(self.monitored_symbols_key, trade.index_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}")
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'FAILED'
                        trade.save()
                        with redis_connection() as client:
                            client.decr(f"trade_count:{self.account.id}:{date.today()}:{trade.transaction_type}")
                        logger.warning(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} failed. Trade count reverted.")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")
                    self.health_status["errors"] += 1

            pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
            for trade in pending_exits:
                try:
                    order_history = self.kite.order_history(trade.exit_order_id)
                    if not order_history: continue
                    last_order = order_history[-1]
                    if last_order['status'] == 'COMPLETE' or last_order['status'] in ['REJECTED', 'CANCELLED']:
                        if last_order['status'] == 'COMPLETE':
                            trade.status = 'CLOSED'
                            trade.exit_price = last_order['average_price']
                            trade.exit_time = timezone.now()
                            trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                        else:
                            trade.status = 'OPEN'
                            trade.exit_order_id = None
                        trade.save()
                        with redis_connection() as client:
                            client.srem(self.exiting_trades_key, trade.id)
                            if trade.status == 'CLOSED':
                                client.srem(self.monitored_symbols_key, trade.symbol)
                                if trade.index_symbol:
                                    client.srem(self.monitored_symbols_key, trade.index_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol}")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")
                    self.health_status["errors"] += 1
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}")
            self.health_status["errors"] += 1

    def run(self):
        """Main run loop for the client thread with health monitoring."""
        if not self.is_running: return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        self.daily_reset()

        watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
        watchlist_thread.start()

        while self.is_running and not shutdown_event.is_set():
            try:
                if is_trading_window_open(self.account):
                    self.reconcile_trades()
                self.health_status["last_heartbeat"] = time.time()
                time.sleep(10)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Unhandled error in run loop: {e}")
                self.health_status["errors"] += 1
                time.sleep(30)
        
        logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")
        self.cleanup()

    def cleanup(self):
        """Cleans up resources before thread termination."""
        try:
            with redis_connection() as client:
                client.delete(self.exiting_trades_key)
            logger.info(f"ALGO ({self.account.user.username}): Cleaned up Redis state")
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO ({self.account.user.username}): Error during cleanup: {e}")
            self.health_status["errors"] += 1

def master_tick_listener():
    """Master tick listener with reconnection and shutdown handling."""
    while not shutdown_event.is_set():
        try:
            with redis_connection() as client:
                pubsub = client.pubsub()
                pubsub.subscribe('ticks_channel')
                logger.info("ALGO: Master Tick Listener subscribed to Redis channel.")

                instrument_map_raw = client.get('instrument_map')
                instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

                for message in pubsub.listen():
                    if shutdown_event.is_set():
                        pubsub.unsubscribe()
                        break
                    if message['type'] == 'message':
                        ticks = json.loads(message['data'])
                        
                        with master_lock:
                            all_watched_symbols = set()
                            traded_symbols_by_account = {}
                            trade_counts_by_account = {}
                            
                            active_clients = list(running_client_threads.values())
                            
                            with redis_connection() as client:
                                pipe = client.pipeline()
                                today = date.today()
                                for client_data in active_clients:
                                    acc_id = client_data['instance'].account.id
                                    pipe.hkeys(client_data['instance'].gainer_watchlist_key)
                                    pipe.hkeys(client_data['instance'].loser_watchlist_key)
                                    pipe.smembers(client_data['instance'].monitored_symbols_key)
                                    pipe.get(f"trade_count:{acc_id}:{today}:BUY")
                                    pipe.get(f"trade_count:{acc_id}:{today}:SELL")
                                    pipe.smembers(f"traded_symbols:{acc_id}:{today}")
                                
                                results = pipe.execute()
                                
                                for i, client_data in enumerate(active_clients):
                                    acc_id = client_data['instance'].account.id
                                    all_watched_symbols.update(results[i*6])
                                    all_watched_symbols.update(results[i*6+1])
                                    all_watched_symbols.update(results[i*6+2])
                                    trade_counts_by_account[acc_id] = {
                                        'BUY': int(results[i*6+3]) if results[i*6+3] else 0,
                                        'SELL': int(results[i*6+4]) if results[i*6+4] else 0,
                                    }
                                    traded_symbols_by_account[acc_id] = results[i*6+5]

                            relevant_ticks = [
                                tick for tick in ticks 
                                if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in all_watched_symbols
                            ]

                            if relevant_ticks:
                                for client_data in active_clients:
                                    client_instance = client_data['instance']
                                    if is_trading_window_open(client_instance.account):
                                        client_instance.check_for_breakouts(
                                            relevant_ticks, 
                                            instrument_map,
                                            traded_symbols_by_account.get(client_instance.account.id, set()),
                                            trade_counts_by_account.get(client_instance.account.id, {})
                                        )
                                        client_instance.monitor_trades(relevant_ticks, instrument_map)
        
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"ALGO: Unexpected error in tick listener: {e}. Restarting...")
            time.sleep(10)

def health_check():
    """Periodically checks the health of all client threads."""
    while not shutdown_event.is_set():
        try:
            with master_lock:
                for account_id, client_data in list(running_client_threads.items()):
                    client_instance = client_data['instance']
                    health = client_instance.get_health_status()
                    if health["errors"] > 10 or (time.time() - health["last_heartbeat"]) > 300:
                        logger.error(f"ALGO: Unhealthy client {account_id} ({health['username']}). Stopping thread.")
                        client_instance.is_running = False
                        del running_client_threads[account_id]
                    else:
                        logger.info(f"ALGO: Health check for {health['username']}: {health}")
            time.sleep(60)
        except Exception as e:
            logger.error(f"ALGO: Error in health check: {e}")
            time.sleep(60)

def signal_handler(sig, frame):
    """Handles shutdown signals for graceful termination."""
    logger.info("ALGO: Received shutdown signal. Initiating graceful shutdown...")
    shutdown_event.set()
    with master_lock:
        for client_data in running_client_threads.values():
            client_data['instance'].is_running = False
    time.sleep(5)  # Allow threads to clean up
    sys.exit(0)

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

        # Register signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        master_tick_thread.start()

        health_check_thread = threading.Thread(target=health_check, daemon=True)
        health_check_thread.start()

        with ThreadPoolExecutor(max_workers=100) as executor:
            while not shutdown_event.is_set():
                try:
                    self.stdout.write("Checking for active algo clients...")
                    
                    with master_lock:
                        active_accounts = Account.objects.filter(
                            is_algotrading_active=True, 
                            access_token__isnull=False
                        ).exclude(access_token__exact='')
                        active_account_ids = {acc.id for acc in active_accounts}

                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids:
                                self.stdout.write(f"Stopping thread for account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_client_threads[account_id]

                        for account in active_accounts:
                            if account.id not in running_client_threads:
                                self.stdout.write(f"Submitting new thread for account {account.id} ({account.user.username})...")
                                client_instance = TradingClient(account)
                                future = executor.submit(client_instance.run)
                                running_client_threads[account.id] = {
                                    'future': future,
                                    'instance': client_instance
                                }

                    self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
                    time.sleep(60)
                except Exception as e:
                    logger.error(f"ALGO: Error in main loop: {e}")
                    time.sleep(60)