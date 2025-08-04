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

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# Redis Lua script for atomic trade count increment and limit check with stricter enforcement
LUA_SCRIPT = """
local trade_count_key = KEYS[1]
local total_trades_key = KEYS[2]
local max_trades = tonumber(ARGV[1])
local max_total_trades = tonumber(ARGV[2])
local trade_count = tonumber(redis.call('GET', trade_count_key) or 0)
local total_count = tonumber(redis.call('GET', total_trades_key) or 0)
if trade_count >= max_trades or total_count >= max_total_trades then
    return 0
else
    redis.call('MULTI')
    redis.call('INCR', trade_count_key)
    redis.call('INCR', total_trades_key)
    redis.call('EXPIRE', trade_count_key, 86400)
    redis.call('EXPIRE', total_trades_key, 86400)
    return redis.call('EXEC')[1]
end
"""

# Global state for managing client threads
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
    """Manages trading logic for a single client account with high-frequency optimization."""
    def __init__(self, account):
        logger.info(f"ALGO ({account.user.username}): Initializing TradingClient for account {account.id}")
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{date.today()}"
        self.circuit_limits = {}
        self.last_reset_date = None

        # Load circuit limits
        try:
            limits_raw = redis_client.get('circuit_limits')
            if limits_raw:
                self.circuit_limits = json.loads(limits_raw)
                logger.info(f"ALGO ({self.account.user.username}): Loaded circuit limits: {len(self.circuit_limits)} symbols")
            else:
                logger.warning(f"ALGO ({self.account.user.username}): No circuit limits found in Redis")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Could not load circuit limits: {e}")

        # Validate account configuration
        if not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Invalid configuration. Capital: {self.account.algotrading_capital}, Max trades: {self.account.max_total_trades_per_day}")
            self.is_running = False

    def daily_reset(self):
        """Resets Redis state for a new trading day."""
        today = date.today()
        if self.last_reset_date != today:
            logger.info(f"ALGO ({self.account.user.username}): New day. Resetting state for {today}")
            try:
                redis_client.delete(
                    self.gainer_watchlist_key,
                    self.loser_watchlist_key,
                    self.exiting_trades_key,
                    self.monitored_symbols_key,
                    self.traded_symbols_key,
                    f"trade_count:{self.account.id}:{today}:BUY",
                    f"trade_count:{self.account.id}:{today}:SELL",
                    f"total_trades:{self.account.id}:{today}"
                )
                self.last_reset_date = today
                logger.info(f"ALGO ({self.account.user.username}): Redis keys reset for {today}")
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.5))
    def get_trade_count(self, trade_type):
        """Gets the current trade count from Redis."""
        key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
        count = redis_client.get(key)
        count_value = int(count) if count else 0
        logger.info(f"ALGO ({self.account.user.username}): Retrieved trade count for {trade_type}: {count_value}")
        return count_value

    def wait_until(self, target_time):
        """Waits until the specified time in IST, respecting weekends."""
        logger.info(f"ALGO ({self.account.user.username}): Waiting until {target_time}")
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5:
                logger.info(f"ALGO ({self.account.user.username}): Weekend detected. Exiting wait_until")
                return False
            if now.time() >= target_time:
                logger.info(f"ALGO ({self.account.user.username}): Target time {target_time} reached")
                return True
            time.sleep(0.1)
        return False

    def update_watchlist(self):
        """Starts threads for populating long and short watchlists."""
        logger.info(f"ALGO ({self.account.user.username}): Starting watchlist update")
        self.daily_reset()
        short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
        short_watchlist_thread.start()
        long_watchlist_thread.start()

    def populate_short_watchlist(self):
        """Populates the short watchlist with top losers."""
        if not self.wait_until(self.account.short_entry_start_time):
            return
        while self.is_running:
            try:
                if self.get_trade_count('SELL') >= self.account.max_sell_trades_per_day:
                    logger.warning(f"ALGO ({self.account.user.username}): Max SELL trades reached: {self.account.max_sell_trades_per_day}")
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(60)
                    continue
                top_losers_raw = redis_client.get('top_losers')
                losers_list = json.loads(top_losers_raw) if top_losers_raw else []
                if not losers_list:
                    logger.warning(f"ALGO ({self.account.user.username}): No top losers data available in Redis.")
                    time.sleep(1)
                    continue
                loser_candidates = [l for l in losers_list if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]
                if not loser_candidates:
                    logger.warning(f"ALGO ({self.account.user.username}): No loser candidates after threshold filter.")
                logger.debug(f"ALGO ({self.account.user.username}): Initial loser candidates sectors: {[c.get('sector', 'N/A') for c in loser_candidates]}")
                if self.account.use_sector_filter:
                    bottom_sectors_raw = redis_client.get('bottom_sectors')
                    bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                    if not bottom_sectors:
                        logger.warning(f"ALGO ({self.account.user.username}): No bottom sectors data available.")
                    top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                    logger.debug(f"ALGO ({self.account.user.username}): Filtering losers with sectors: {top_falling_sector_names}")
                    loser_candidates = [l for l in loser_candidates if l.get('sector') and l['sector'] in top_falling_sector_names]
                    if not loser_candidates:
                        logger.warning(f"ALGO ({self.account.user.username}): No loser candidates after sector filter. Filtered sectors: {top_falling_sector_names}")
                for loser in loser_candidates:
                    redis_client.hset(self.loser_watchlist_key, loser['symbol'], json.dumps(loser))
                logger.debug(f"ALGO ({self.account.user.username}): Updated short watchlist with {len(loser_candidates)} candidates.")
                time.sleep(0.01)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}")
                time.sleep(0.01)

    def populate_long_watchlist(self):
        """Populates the long watchlist with top gainers."""
        if not self.wait_until(self.account.long_entry_start_time):
            return
        while self.is_running:
            try:
                if self.get_trade_count('BUY') >= self.account.max_buy_trades_per_day:
                    logger.warning(f"ALGO ({self.account.user.username}): Max BUY trades reached: {self.account.max_buy_trades_per_day}")
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(60)
                    continue
                top_gainers_raw = redis_client.get('top_gainers')
                gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                if not gainers_list:
                    logger.warning(f"ALGO ({self.account.user.username}): No top gainers data available in Redis.")
                    time.sleep(1)
                    continue
                gainer_candidates = [g for g in gainers_list if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]
                if not gainer_candidates:
                    logger.warning(f"ALGO ({self.account.user.username}): No gainer candidates after threshold filter.")
                logger.debug(f"ALGO ({self.account.user.username}): Initial gainer candidates sectors: {[c.get('sector', 'N/A') for c in gainer_candidates]}")
                if self.account.use_sector_filter:
                    top_sectors_raw = redis_client.get('top_sectors')
                    top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                    if not top_sectors:
                        logger.warning(f"ALGO ({self.account.user.username}): No top sectors data available.")
                    top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                    logger.debug(f"ALGO ({self.account.user.username}): Filtering gainers with sectors: {top_gaining_sector_names}")
                    gainer_candidates = [g for g in gainer_candidates if g.get('sector') and g['sector'] in top_gaining_sector_names]
                    if not gainer_candidates:
                        logger.warning(f"ALGO ({self.account.user.username}): No gainer candidates after sector filter. Filtered sectors: {top_gaining_sector_names}")
                for gainer in gainer_candidates:
                    redis_client.hset(self.gainer_watchlist_key, gainer['symbol'], json.dumps(gainer))
                logger.debug(f"ALGO ({self.account.user.username}): Updated long watchlist with {len(gainer_candidates)} candidates.")
                time.sleep(0.01)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}")
                time.sleep(0.01)

    def check_for_breakouts(self, ticks, instrument_map):
        """Checks for breakout conditions with atomic trade count checks and per-symbol locking."""
        for tick in ticks:
            tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
            if not tick_symbol:
                continue
            trade_lock_key = f"trade_lock:{self.account.id}:{tick_symbol}"
            with self.lock:  # Additional thread safety for this account
                if not redis_client.set(trade_lock_key, "locked", nx=True, ex=10):
                    continue
                try:
                    today_traded_symbols = redis_client.smembers(self.traded_symbols_key)
                    if tick_symbol in today_traded_symbols:
                        continue
                    # BUY logic
                    if self.account.max_buy_trades_per_day:
                        stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] >= stock_to_watch['day_high']:
                                limits = self.circuit_limits.get(tick_symbol)
                                if limits and tick['last_price'] >= limits['upper']:
                                    logger.warning(f"ALGO ({self.account.user.username}): SKIPPING BUY for {tick_symbol} - At upper circuit limit")
                                    redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                                    continue
                                count = redis_client.eval(LUA_SCRIPT, 2,
                                    f"trade_count:{self.account.id}:{date.today()}:BUY",
                                    f"total_trades:{self.account.id}:{date.today()}",
                                    str(self.account.max_buy_trades_per_day),
                                    str(self.account.max_total_trades_per_day)
                                )
                                if count > 0:
                                    self.place_algo_trade(stock_to_watch, 'BUY')
                                    redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                                else:
                                    logger.warning(f"ALGO ({self.account.user.username}): Trade limit exceeded for BUY on {tick_symbol}")
                    # SELL logic
                    if self.account.max_sell_trades_per_day:
                        stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] <= stock_to_watch['day_low']:
                                limits = self.circuit_limits.get(tick_symbol)
                                if limits and tick['last_price'] <= limits['lower']:
                                    logger.warning(f"ALGO ({self.account.user.username}): SKIPPING SELL for {tick_symbol} - At lower circuit limit")
                                    redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                                    continue
                                count = redis_client.eval(LUA_SCRIPT, 2,
                                    f"trade_count:{self.account.id}:{date.today()}:SELL",
                                    f"total_trades:{self.account.id}:{date.today()}",
                                    str(self.account.max_sell_trades_per_day),
                                    str(self.account.max_total_trades_per_day)
                                )
                                if count > 0:
                                    self.place_algo_trade(stock_to_watch, 'SELL')
                                    redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                                else:
                                    logger.warning(f"ALGO ({self.account.user.username}): Trade limit exceeded for SELL on {tick_symbol}")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts for {tick_symbol}: {e}")
                finally:
                    redis_client.delete(trade_lock_key)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.5), reraise=True)
    def place_order_with_retry(self, **kwargs):
        """Places an order with retry logic."""
        logger.info(f"ALGO ({self.account.user.username}): Placing order: {kwargs}")
        order_id = self.kite.place_order(**kwargs)
        logger.info(f"ALGO ({self.account.user.username}): Order placed, ID: {order_id}")
        return order_id

    def place_algo_trade(self, stock, transaction_type):
        """Places an algo trade and updates Redis state."""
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
                        logger.warning(f"ALGO ({self.account.user.username}): Failed to fetch index price for {index_symbol}: {e}")
                        index_symbol, index_at_entry = None, None
            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET
            )
            AlgoTrade.objects.create(
                account=self.account, symbol=symbol, transaction_type=transaction_type,
                entry_price=ltp, quantity=quantity, entry_order_id=order_id,
                status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry
            )
            redis_client.sadd(self.traded_symbols_key, symbol)
            redis_client.expire(self.traded_symbols_key, 86400)
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.5))
    def get_open_trades_from_db(self):
        """Fetches open trades from the database."""
        logger.info(f"ALGO ({self.account.user.username}): Fetching open trades")
        open_trades = AlgoTrade.objects.filter(account=self.account, status='OPEN')
        logger.info(f"ALGO ({self.account.user.username}): Found {open_trades.count()} open trades")
        return open_trades

    def monitor_trades(self, ticks, instrument_map):
        """Monitors open trades for exit conditions."""
        try:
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
                if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in redis_client.smembers(self.exiting_trades_key):
                    index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
                    if index_tick:
                        self.monitor_index_exit(trade, index_tick['last_price'])
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}")

    def monitor_stock_exit(self, trade, stock_ltp):
        """Checks stock-based exit conditions."""
        try:
            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
            else:
                trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
            trade.save()
            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp >= target:
                    should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp <= stop_loss:
                    should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp <= trailing_sl:
                    should_exit, exit_reason = True, "Stock Trailing SL Hit"
            else:
                target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp <= target:
                    should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp >= stop_loss:
                    should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp >= trailing_sl:
                    should_exit, exit_reason = True, "Stock Trailing SL Hit"
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol}: {exit_reason}")
                self.exit_trade(trade)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}")

    def monitor_index_exit(self, trade, index_ltp):
        """Checks index-based exit conditions."""
        try:
            if trade.transaction_type == 'BUY':
                trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
            else:
                trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
            trade.save()
            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)
                if index_ltp >= target:
                    should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp <= stop_loss:
                    should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp <= trailing_sl:
                    should_exit, exit_reason = True, "Index Trailing SL Hit"
            else:
                target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                if index_ltp <= target:
                    should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp >= stop_loss:
                    should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp >= trailing_sl:
                    should_exit, exit_reason = True, "Index Trailing SL Hit"
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol}: {exit_reason}")
                self.exit_trade(trade)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}")

    def exit_trade(self, trade):
        """Places an exit order for a trade."""
        lock_key = f"exit_lock_{trade.id}"
        redis_client.sadd(self.exiting_trades_key, trade.id)
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )
                trade.status = 'PENDING_EXIT'
                trade.exit_order_id = order_id
                trade.save()
                logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}, Order ID: {order_id}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}")
                redis_client.srem(self.exiting_trades_key, trade.id)
                redis_client.delete(lock_key)
            finally:
                redis_client.delete(lock_key)

    @transaction.atomic
    def reconcile_trades(self):
        """Reconciles pending trades and updates Redis state."""
        if not self.kite:
            return
        try:
            # Reconcile Entries
            pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
            for trade in pending_entries:
                try:
                    order_history = self.kite.order_history(trade.entry_order_id)
                    if not order_history:
                        continue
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
                        redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            redis_client.sadd(self.monitored_symbols_key, trade.index_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}: OPEN, Price: {trade.entry_price}")
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'FAILED'
                        trade.save()
                        redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{trade.transaction_type}")
                        redis_client.decr(f"total_trades:{self.account.id}:{date.today()}")
                        redis_client.srem(self.traded_symbols_key, trade.symbol)
                        logger.info(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} failed. Status: FAILED, Trade count decremented")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

            # Reconcile Exits
            pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
            for trade in pending_exits:
                try:
                    order_history = self.kite.order_history(trade.exit_order_id)
                    if not order_history:
                        continue
                    last_order = order_history[-1]
                    if last_order['status'] in ['COMPLETE', 'REJECTED', 'CANCELLED']:
                        if last_order['status'] == 'COMPLETE':
                            trade.status = 'CLOSED'
                            trade.exit_price = last_order['average_price']
                            trade.exit_time = timezone.now()
                            trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                        else:
                            trade.status = 'OPEN'
                            trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        if trade.status == 'CLOSED':
                            redis_client.srem(self.monitored_symbols_key, trade.symbol)
                            if trade.index_symbol:
                                redis_client.srem(self.monitored_symbols_key, trade.index_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol}")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}")

    def run(self):
        """Main client trading loop."""
        if not self.is_running:
            return
        logger.info(f"ALGO ({self.account.user.username}): Starting trading thread")
        watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
        watchlist_thread.start()
        while self.is_running:
            if is_trading_window_open(self.account):
                self.reconcile_trades()
            time.sleep(0.1)

def master_tick_listener():
    """Distributes ticks to client threads efficiently."""
    if not redis_client:
        return
    while True:
        try:
            pubsub = redis_client.pubsub()
            pubsub.subscribe('ticks_channel')
            logger.info("ALGO: Master Tick Listener subscribed")
            instrument_map_raw = redis_client.get('instrument_map')
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
            for message in pubsub.listen():
                if message['type'] == 'message':
                    ticks = json.loads(message['data'])
                    with master_lock:
                        all_watched_symbols = set()
                        pipe = redis_client.pipeline()
                        for client_data in running_client_threads.values():
                            pipe.hkeys(client_data['instance'].gainer_watchlist_key)
                            pipe.hkeys(client_data['instance'].loser_watchlist_key)
                            pipe.smembers(client_data['instance'].monitored_symbols_key)
                        watchlist_results = pipe.execute()
                        for i in range(len(running_client_threads)):
                            all_watched_symbols.update(watchlist_results[i*3])
                            all_watched_symbols.update(watchlist_results[i*3+1])
                            all_watched_symbols.update(watchlist_results[i*3+2])
                        relevant_ticks = [
                            tick for tick in ticks
                            if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in all_watched_symbols
                        ]
                        if relevant_ticks:
                            for client_data in running_client_threads.values():
                                client_instance = client_data['instance']
                                if is_trading_window_open(client_instance.account):
                                    client_instance.check_for_breakouts(relevant_ticks, instrument_map)
                                    client_instance.monitor_trades(relevant_ticks, instrument_map)
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}")
            time.sleep(0.1)
        except Exception as e:
            logger.error(f"ALGO: Unexpected error in tick listener: {e}")
            time.sleep(0.1)

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        logger.info("ALGO: Starting Algotrading Engine")
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))
        # Wait until 09:14:45 IST to start logging
        ist = pytz.timezone('Asia/Kolkata')
        target_time = ist.localize(datetime.combine(datetime.now(ist).date(), dt_time(9, 14, 45)))
        now = datetime.now(ist)
        if now.time() < dt_time(9, 14, 45):
            wait_seconds = (target_time - now).total_seconds()
            logger.info(f"ALGO: Waiting {wait_seconds} seconds until 09:14:45 IST to start logging")
            time.sleep(wait_seconds)
        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        master_tick_thread.start()
        with ThreadPoolExecutor(max_workers=100) as executor:
            while True:
                logger.info("ALGO: Checking active clients")
                self.stdout.write("Checking for active algo clients...")
                with master_lock:
                    active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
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
                self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads")
                time.sleep(60)