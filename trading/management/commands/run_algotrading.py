import logging
import threading
import time
import json
import redis
import math
import pytz
from datetime import date, datetime, time as dt_time, timedelta
from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand
from django.db import transaction
from django.contrib.auth.models import User
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection
from django.conf import settings
from django.utils import timezone
from kiteconnect import exceptions as kite_exceptions
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Redis Lua script for atomic trade count increment and limit check ---
LUA_SCRIPT_INCR_AND_CHECK = """
local trade_count_key = KEYS[1]
local total_trades_key = KEYS[2]
local max_trades = tonumber(ARGV[1])
local max_total_trades = tonumber(ARGV[2])
local expire_at = tonumber(ARGV[3])

local trade_count = tonumber(redis.call('GET', trade_count_key) or 0)
local total_count = tonumber(redis.call('GET', total_trades_key) or 0)

if trade_count >= max_trades or total_count >= max_total_trades then
    return 0
end

redis.call('INCR', trade_count_key)
redis.call('INCR', total_trades_key)
redis.call('EXPIREAT', trade_count_key, expire_at)
redis.call('EXPIREAT', total_trades_key, expire_at)
return 1
"""
incr_and_check_script = redis_client.register_script(LUA_SCRIPT_INCR_AND_CHECK)

# --- Global state for managing all client threads ---
running_client_threads = {}
master_lock = threading.Lock()

def get_next_midnight_ist():
    """Returns the timestamp for the next midnight in IST."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    next_midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(next_midnight.timestamp())

def is_trading_window_open(account):
    """Checks if the current time is within the user-defined trading window."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    is_open = account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5
    logger.debug(f"ALGO ({account.user.username}): Trading window check - Current time: {now.time()}, Start: {account.trading_start_time}, End: {account.trading_end_time}, Weekday: {now.weekday()}, Is open: {is_open}")
    return is_open

class TradingClient:
    """
    An object to manage the trading logic for a single client account.
    Ensure Redis is configured with `notify-keyspace-events K$` for keyspace notifications
    to enable watchlist updates via pubsub.
    """
    SETTINGS_REFRESH_INTERVAL = 120  # seconds

    def __init__(self, account):
        logger.debug(f"ALGO ({account.user.username}): Initializing TradingClient for account {account.id}")
        self._last_settings_refresh = time.time()
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{date.today()}"
        self.open_trades_key = f"open_trades:{self.account.id}"
        self.circuit_limits = {}
        self.circuit_limits_key = 'circuit_limits'
        self.last_reset_date = None
        try:
            # Check Redis keyspace notification configuration
            config = redis_client.config_get('notify-keyspace-events')
            if 'K$' not in config.get('notify-keyspace-events', ''):
                logger.warning(f"ALGO ({self.account.user.username}): Redis keyspace notifications not enabled (notify-keyspace-events: {config.get('notify-keyspace-events')}). Set 'notify-keyspace-events K$' in Redis config.")
            limits_raw = redis_client.get(self.circuit_limits_key)
            if limits_raw:
                self.circuit_limits = json.loads(limits_raw)
                logger.debug(f"ALGO ({self.account.user.username}): Loaded circuit limits from Redis: {len(self.circuit_limits)} symbols")
            else:
                logger.warning(f"ALGO ({self.account.user.username}): No circuit limits found in Redis")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Could not load circuit limits or check Redis config: {e}")
        if not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Invalid account configuration. Missing capital or trade limits. Capital: {self.account.algotrading_capital}, Max trades: {self.account.max_total_trades_per_day}")
            self.is_running = False
        self.reconcile_redis_with_db()  # Sync Redis with DB on startup
        logger.debug(f"ALGO ({self.account.user.username}): TradingClient initialized. is_running: {self.is_running}, gainer_key: {self.gainer_watchlist_key}, loser_key: {self.loser_watchlist_key}")

    def _maybe_refresh_settings(self):
        """Periodically refreshes the account settings from the database."""
        now = time.time()
        if now - self._last_settings_refresh >= self.SETTINGS_REFRESH_INTERVAL:
            self.account.refresh_from_db()
            self._last_settings_refresh = now
            logger.debug(f"ALGO ({self.account.user.username}): Refreshed account settings from DB")

    def refresh_circuit_limits(self):
        """Refreshes circuit limits from Redis."""
        try:
            limits_raw = redis_client.get(self.circuit_limits_key)
            if limits_raw:
                self.circuit_limits = json.loads(limits_raw)
                logger.debug(f"ALGO ({self.account.user.username}): Refreshed circuit limits: {len(self.circuit_limits)} symbols")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed to refresh circuit limits: {e}")

    def daily_reset(self):
        """Resets all Redis state for a new trading day."""
        today = date.today()
        if self.last_reset_date != today:
            logger.debug(f"ALGO ({self.account.user.username}): New day. Resetting state.")
            try:
                redis_client.delete(
                    self.gainer_watchlist_key,
                    self.loser_watchlist_key,
                    self.exiting_trades_key,
                    self.monitored_symbols_key,
                    self.traded_symbols_key,
                    f"trade_count:{self.account.id}:{today}:BUY",
                    f"trade_count:{self.account.id}:{today}:SELL",
                    f"total_trades:{self.account.id}:{today}",
                    self.open_trades_key
                )
                self.last_reset_date = today
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

    def wait_until(self, target_time):
        """Waits until the specified time in IST, respecting weekends."""
        logger.debug(f"ALGO ({self.account.user.username}): Entering wait_until. Target time: {target_time}")
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5:
                logger.debug(f"ALGO ({self.account.user.username}): Weekend detected (weekday: {now.weekday()}). Returning False")
                return False
            if now.time() >= target_time:
                logger.debug(f"ALGO ({self.account.user.username}): Target time {target_time} reached. Current time: {now.time()}. Returning True")
                return True
            time.sleep(1)
        logger.debug(f"ALGO ({self.account.user.username}): Exiting wait_until due to is_running=False")
        return False

    def update_watchlist(self):
        """Starts the separate threads for populating long and short watchlists."""
        logger.debug(f"ALGO ({self.account.user.username}): Entering update_watchlist")
        self.daily_reset()
        short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
        logger.debug(f"ALGO ({self.account.user.username}): Starting watchlist threads: short_watchlist_thread, long_watchlist_thread")
        short_watchlist_thread.start()
        long_watchlist_thread.start()
        logger.debug(f"ALGO ({self.account.user.username}): Exiting update_watchlist. Threads started")

    def populate_short_watchlist(self):
        logger.debug(f"ALGO ({self.account.user.username}): Entering populate_short_watchlist")
        if not self.wait_until(self.account.short_entry_start_time):
            logger.debug(f"ALGO ({self.account.user.username}): Exiting populate_short_watchlist due to wait_until failure")
            return
        
        pubsub = redis_client.pubsub()
        pubsub.subscribe('__keyspace@0__:top_losers')
        
        while self.is_running:
            try:
                self._maybe_refresh_settings()  # Refresh settings
                message = pubsub.get_message(timeout=60)
                if message and message['type'] == 'message':
                    logger.debug(f"ALGO ({self.account.user.username}): Received top_losers update")
                    top_losers_raw = redis_client.get('top_losers')
                    losers_list = json.loads(top_losers_raw) if top_losers_raw else []
                    logger.debug(f"ALGO ({self.account.user.username}): Retrieved {len(losers_list)} losers from Redis")
                    
                    loser_candidates = [l for l in losers_list if l['change'] < -self.account.loser_change_threshold][:self.account.top_n_candidates]
                    logger.debug(f"ALGO ({self.account.user.username}): Filtered {len(loser_candidates)} loser candidates with change < -{self.account.loser_change_threshold}, limited to {self.account.top_n_candidates}")
                    
                    if self.account.use_sector_filter:
                        logger.debug(f"ALGO ({self.account.user.username}): Applying sector filter")
                        bottom_sectors_raw = redis_client.get('bottom_sectors')
                        bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                        top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                        logger.debug(f"ALGO ({self.account.user.username}): Top {self.account.top_n_sectors} falling sectors: {top_falling_sector_names}")
                        loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]
                        logger.debug(f"ALGO ({self.account.user.username}): After sector filter, {len(loser_candidates)} loser candidates remain")

                    redis_client.delete(self.loser_watchlist_key)
                    for loser in loser_candidates:
                        redis_client.hset(self.loser_watchlist_key, loser['symbol'], json.dumps(loser))
                        logger.debug(f"ALGO ({self.account.user.username}): Added {loser['symbol']} to {self.loser_watchlist_key}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}")
            if not self.is_running:
                pubsub.unsubscribe()
                logger.debug(f"ALGO ({self.account.user.username}): Unsubscribed from top_losers pubsub")
                break
            time.sleep(1)

    def populate_long_watchlist(self):
        logger.debug(f"ALGO ({self.account.user.username}): Entering populate_long_watchlist")
        if not self.wait_until(self.account.long_entry_start_time):
            logger.debug(f"ALGO ({self.account.user.username}): Exiting populate_long_watchlist due to wait_until failure")
            return

        pubsub = redis_client.pubsub()
        pubsub.subscribe('__keyspace@0__:top_gainers')
        
        while self.is_running:
            try:
                self._maybe_refresh_settings()  # Refresh settings
                message = pubsub.get_message(timeout=60)
                if message and message['type'] == 'message':
                    logger.debug(f"ALGO ({self.account.user.username}): Received top_gainers update")
                    top_gainers_raw = redis_client.get('top_gainers')
                    gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                    logger.debug(f"ALGO ({self.account.user.username}): Retrieved {len(gainers_list)} gainers from Redis")
                    gainer_candidates = [g for g in gainers_list if g['change'] > self.account.gainer_change_threshold][:self.account.top_n_candidates]
                    logger.debug(f"ALGO ({self.account.user.username}): Filtered {len(gainer_candidates)} gainer candidates with change > {self.account.gainer_change_threshold}, limited to {self.account.top_n_candidates}")

                    if self.account.use_sector_filter:
                        logger.debug(f"ALGO ({self.account.user.username}): Applying sector filter")
                        top_sectors_raw = redis_client.get('top_sectors')
                        top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                        top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                        logger.debug(f"ALGO ({self.account.user.username}): Top {self.account.top_n_sectors} gaining sectors: {top_gaining_sector_names}")
                        gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]
                        logger.debug(f"ALGO ({self.account.user.username}): After sector filter, {len(gainer_candidates)} gainer candidates remain")

                    redis_client.delete(self.gainer_watchlist_key)
                    for gainer in gainer_candidates:
                        redis_client.hset(self.gainer_watchlist_key, gainer['symbol'], json.dumps(gainer))
                        logger.debug(f"ALGO ({self.account.user.username}): Added {gainer['symbol']} to {self.gainer_watchlist_key}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}")
            if not self.is_running:
                pubsub.unsubscribe()
                logger.debug(f"ALGO ({self.account.user.username}): Unsubscribed from top_gainers pubsub")
                break
            time.sleep(1)

    def check_for_breakouts(self, ticks, instrument_map):
        """Checks for breakout conditions and places trades atomically."""
        self._maybe_refresh_settings()  # Refresh settings before processing
        for tick in ticks:
            tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
            if not tick_symbol:
                continue

            trade_lock_key = f"trade_lock:{self.account.id}:{tick_symbol}"
            if redis_client.set(trade_lock_key, "locked", nx=True, ex=10):
                try:
                    today_traded = redis_client.sismember(self.traded_symbols_key, tick_symbol)
                    if today_traded:
                        continue

                    self.refresh_circuit_limits()
                    limits = self.circuit_limits.get(tick_symbol)

                    # --- BUY Logic with Atomic Check ---
                    stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
                    if stock_data_raw:
                        stock_to_watch = json.loads(stock_data_raw)
                        if tick['last_price'] >= stock_to_watch['day_high']:
                            if limits and tick['last_price'] >= limits['upper']:
                                logger.warning(f"ALGO ({self.account.user.username}): SKIPPING BUY for {tick_symbol} - At upper circuit limit. Last price: {tick['last_price']}, Upper limit: {limits['upper']}")
                                redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                                continue
                            if self.atomic_check_and_increment('BUY'):
                                self.place_algo_trade(stock_to_watch, 'BUY')
                                redis_client.hdel(self.gainer_watchlist_key, tick_symbol)

                    # --- SELL Logic with Atomic Check ---
                    stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
                    if stock_data_raw:
                        stock_to_watch = json.loads(stock_data_raw)
                        if tick['last_price'] <= stock_to_watch['day_low']:
                            if limits and tick['last_price'] <= limits['lower']:
                                logger.warning(f"ALGO ({self.account.user.username}): SKIPPING SELL for {tick_symbol} - At lower circuit limit. Last price: {tick['last_price']}, Lower limit: {limits['lower']}")
                                redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                                continue
                            if self.atomic_check_and_increment('SELL'):
                                self.place_algo_trade(stock_to_watch, 'SELL')
                                redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts for {tick_symbol}: {e}")
                finally:
                    redis_client.delete(trade_lock_key)

    def atomic_check_and_increment(self, trade_type):
        """Uses a Lua script for a fully atomic check-and-increment operation."""
        today = date.today()
        trade_count_key = f"trade_count:{self.account.id}:{today}:{trade_type}"
        total_trades_key = f"total_trades:{self.account.id}:{today}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day
        
        try:
            result = incr_and_check_script(keys=[trade_count_key, total_trades_key], args=[max_trades, self.account.max_total_trades_per_day, get_next_midnight_ist()])
            if result == 0:
                logger.warning(f"ALGO ({self.account.user.username}): Trade limit exceeded for {trade_type} or total trades")
            return result == 1
        except redis.exceptions.ResponseError as e:
            logger.error(f"ALGO ({self.account.user.username}): Lua script error: {e}")
            return False

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10), reraise=True)
    def place_order_with_retry(self, **kwargs):
        """Places an order with retry logic."""
        logger.debug(f"ALGO ({self.account.user.username}): Entering place_order_with_retry with kwargs: {kwargs}")
        order_id = self.kite.place_order(**kwargs)
        logger.info(f"ALGO ({self.account.user.username}): Order placed successfully. Order ID: {order_id}")
        return order_id

    def place_algo_trade(self, stock, transaction_type):
        """Places an algo trade and updates all necessary Redis state."""
        try:
            symbol = stock['symbol']
            ltp = stock['ltp']
            quantity = math.floor(self.account.algotrading_capital / ltp)
            logger.debug(f"ALGO ({self.account.user.username}): Calculated quantity for {symbol}: {quantity}, Capital: {self.account.algotrading_capital}, LTP: {ltp}")
            if quantity == 0:
                logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}")
                return

            index_symbol, index_at_entry = None, None
            if self.account.use_index_exit:
                index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                logger.debug(f"ALGO ({self.account.user.username}): Index mapping for {symbol}: {index_symbol}")
                if index_symbol:
                    try:
                        full_index_symbol = f"NSE:{index_symbol}" if not index_symbol.startswith("NSE:") else index_symbol
                        logger.debug(f"ALGO ({self.account.user.username}): Fetching quote for index {full_index_symbol}")
                        quote = self.kite.quote(full_index_symbol)
                        index_at_entry = quote[full_index_symbol]['last_price']
                        logger.debug(f"ALGO ({self.account.user.username}): Index price for {full_index_symbol}: {index_at_entry}")
                    except Exception as e:
                        logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Reverting to stock-based exit. Error: {e}")
                        index_symbol, index_at_entry = None, None

            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            logger.info(f"ALGO ({self.account.user.username}): Creating AlgoTrade for {symbol}, Type: {transaction_type}, Quantity: {quantity}, Order ID: {order_id}")
            trade = AlgoTrade.objects.create(
                account=self.account, symbol=symbol, transaction_type=transaction_type,
                entry_price=ltp, quantity=quantity, entry_order_id=order_id,
                status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry,
            )
            redis_client.hset(self.open_trades_key, trade.id, json.dumps({
                'status': 'PENDING_ENTRY',
                'entry_price': ltp,
                'high_water_mark': ltp,
                'low_water_mark': ltp,
                'index_symbol': index_symbol,
                'index_at_entry': index_at_entry,
                'index_high_water_mark': index_at_entry,
                'index_low_water_mark': index_at_entry,
                'symbol': symbol,
                'transaction_type': transaction_type,
                'quantity': quantity,
                'entry_order_id': order_id
            }))
            redis_client.sadd(self.traded_symbols_key, symbol)
            redis_client.sadd(self.monitored_symbols_key, symbol)
            if index_symbol:
                redis_client.sadd(self.monitored_symbols_key, index_symbol)
            redis_client.expireat(self.traded_symbols_key, get_next_midnight_ist())
            redis_client.expireat(self.monitored_symbols_key, get_next_midnight_ist())
            redis_client.expireat(self.open_trades_key, get_next_midnight_ist())
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")
            # Revert trade counts on failure
            redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")
            redis_client.decr(f"total_trades:{self.account.id}:{date.today()}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def get_open_trades_from_db(self):
        """Fetches open trades from the database with retry logic."""
        return AlgoTrade.objects.filter(account=self.account, status='OPEN')

    def monitor_trades(self, ticks, instrument_map):
        """Monitors open trades for exit conditions."""
        try:
            self._maybe_refresh_settings()  # Refresh settings periodically
            open_trades = self.get_open_trades_from_db()
            if not open_trades:
                logger.debug(f"ALGO ({self.account.user.username}): No open trades to monitor")
                return
            
            exiting_trades = redis_client.smembers(self.exiting_trades_key)
            tick_map = {instrument_map.get(str(t.get('instrument_token')), {}).get('symbol'): t['last_price'] for t in ticks}

            for trade in open_trades:
                if str(trade.id) in exiting_trades:
                    logger.debug(f"ALGO ({self.account.user.username}): Skipping trade {trade.id} (already exiting)")
                    continue
                trade_data = json.loads(redis_client.hget(self.open_trades_key, trade.id) or '{}')
                if trade_data.get('status') != 'OPEN':
                    continue

                stock_ltp = tick_map.get(trade_data['symbol'])
                if stock_ltp:
                    logger.debug(f"ALGO ({self.account.user.username}): Found stock tick for {trade_data['symbol']}, last_price: {stock_ltp}")
                    self.monitor_stock_exit(trade.id, trade_data, stock_ltp)

                if self.account.use_index_exit and trade_data['index_symbol']:
                    if str(trade.id) in redis_client.smembers(self.exiting_trades_key):
                        logger.debug(f"ALGO ({self.account.user.username}): Trade {trade.id} for {trade_data['symbol']} now exiting after stock check")
                        continue
                    index_ltp = tick_map.get(trade_data['index_symbol'])
                    if index_ltp:
                        logger.debug(f"ALGO ({self.account.user.username}): Found index tick for {trade_data['index_symbol']}, last_price: {index_ltp}")
                        self.monitor_index_exit(trade.id, trade_data, index_ltp)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}")

    def monitor_trades_periodic(self):
        """Periodically monitors open trades using Redis LTP data."""
        logger.debug(f"ALGO ({self.account.user.username}): Entering monitor_trades_periodic")
        while self.is_running and is_trading_window_open(self.account):
            try:
                self._maybe_refresh_settings()  # Refresh settings
                open_trade_ids = redis_client.hkeys(self.open_trades_key)
                if not open_trade_ids:
                    time.sleep(1)
                    continue

                self.refresh_circuit_limits()
                exiting_trades = redis_client.smembers(self.exiting_trades_key)
                pipe = redis_client.pipeline()
                for trade_id in open_trade_ids:
                    trade_data = json.loads(redis_client.hget(self.open_trades_key, trade_id))
                    pipe.get(f"ltp:{trade_data['symbol']}")
                    if trade_data['index_symbol']:
                        pipe.get(f"ltp:{trade_data['index_symbol']}")
                ltps = pipe.execute()

                for i, trade_id in enumerate(open_trade_ids):
                    if trade_id in exiting_trades:
                        continue
                    trade_data = json.loads(redis_client.hget(self.open_trades_key, trade_id))
                    if trade_data['status'] != 'OPEN':
                        continue

                    try:
                        stock_ltp = float(ltps[i * 2]) if ltps[i * 2] else None
                        if stock_ltp:
                            self.monitor_stock_exit(trade_id, trade_data, stock_ltp)

                        if self.account.use_index_exit and trade_data['index_symbol']:
                            if trade_id in redis_client.smembers(self.exiting_trades_key):
                                continue
                            index_ltp = float(ltps[i * 2 + 1]) if ltps[i * 2 + 1] else None
                            if index_ltp:
                                self.monitor_index_exit(trade_id, trade_data, index_ltp)
                    except Exception as e:
                        logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades_periodic for trade {trade_id} ({trade_data['symbol']}): {e}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): General error in monitor_trades_periodic: {e}")
            time.sleep(1)

    def monitor_stock_exit(self, trade_id, trade_data, stock_ltp):
        logger.debug(f"ALGO ({self.account.user.username}): Entering monitor_stock_exit for {trade_data['symbol']}, trade_id: {trade_id}, stock_ltp: {stock_ltp}")
        try:
            if trade_data['transaction_type'] == 'BUY':
                trade_data['high_water_mark'] = max(trade_data['high_water_mark'] or stock_ltp, stock_ltp)
            else:
                trade_data['low_water_mark'] = min(trade_data['low_water_mark'] or stock_ltp, stock_ltp)
            redis_client.hset(self.open_trades_key, trade_id, json.dumps(trade_data))
            logger.debug(f"ALGO ({self.account.user.username}): Updated water marks for {trade_data['symbol']}. High: {trade_data['high_water_mark']}, Low: {trade_data['low_water_mark']}")

            should_exit, exit_reason = False, ""
            if trade_data['transaction_type'] == 'BUY':
                target = trade_data['entry_price'] * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade_data['entry_price'] * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade_data['high_water_mark'] * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                logger.debug(f"ALGO ({self.account.user.username}): BUY exit conditions for {trade_data['symbol']} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
                if stock_ltp >= target:
                    should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp <= stop_loss:
                    should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp <= trailing_sl:
                    should_exit, exit_reason = True, "Stock Trailing SL Hit"
            else:
                target = trade_data['entry_price'] * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade_data['entry_price'] * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade_data['low_water_mark'] * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)
                logger.debug(f"ALGO ({self.account.user.username}): SELL exit conditions for {trade_data['symbol']} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
                if stock_ltp <= target:
                    should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp >= stop_loss:
                    should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp >= trailing_sl:
                    should_exit, exit_reason = True, "Stock Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade_data['symbol']} due to: {exit_reason}")
                self.exit_trade(trade_id, trade_data)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for trade {trade_id} ({trade_data['symbol']}): {e}")

    def monitor_index_exit(self, trade_id, trade_data, index_ltp):
        logger.debug(f"ALGO ({self.account.user.username}): Entering monitor_index_exit for {trade_data['symbol']}, trade_id: {trade_id}, index: {trade_data['index_symbol']}, index_ltp: {index_ltp}")
        try:
            if trade_data['transaction_type'] == 'BUY':
                trade_data['index_high_water_mark'] = max(trade_data['index_high_water_mark'] or index_ltp, index_ltp)
            else:
                trade_data['index_low_water_mark'] = min(trade_data['index_low_water_mark'] or index_ltp, index_ltp)
            redis_client.hset(self.open_trades_key, trade_id, json.dumps(trade_data))
            logger.debug(f"ALGO ({self.account.user.username}): Updated index water marks for {trade_data['symbol']}. Index High: {trade_data['index_high_water_mark']}, Index Low: {trade_data['index_low_water_mark']}")

            should_exit, exit_reason = False, ""
            if trade_data['transaction_type'] == 'BUY':
                target = trade_data['index_at_entry'] * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade_data['index_at_entry'] * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade_data['index_high_water_mark'] * (1 - self.account.index_trailing_stoploss_percentage / 100)
                logger.debug(f"ALGO ({self.account.user.username}): BUY index exit conditions for {trade_data['symbol']} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
                if index_ltp >= target:
                    should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp <= stop_loss:
                    should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp <= trailing_sl:
                    should_exit, exit_reason = True, "Index Trailing SL Hit"
            else:
                target = trade_data['index_at_entry'] * (1 - self.account.index_target_percentage / 100)
                stop_loss = trade_data['index_at_entry'] * (1 + self.account.index_stoploss_percentage / 100)
                trailing_sl = trade_data['index_low_water_mark'] * (1 + self.account.index_trailing_stoploss_percentage / 100)
                logger.debug(f"ALGO ({self.account.user.username}): SELL index exit conditions for {trade_data['symbol']} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
                if index_ltp <= target:
                    should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp >= stop_loss:
                    should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp >= trailing_sl:
                    should_exit, exit_reason = True, "Index Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade_data['symbol']} due to: {exit_reason}")
                self.exit_trade(trade_id, trade_data)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for trade {trade_id} ({trade_data['symbol']}): {e}")

    def exit_trade(self, trade_id, trade_data):
        logger.debug(f"ALGO ({self.account.user.username}): Entering exit_trade for {trade_data['symbol']}, trade_id: {trade_id}")
        lock_key = f"exit_lock_{trade_id}"
        redis_client.sadd(self.exiting_trades_key, trade_id)
        logger.debug(f"ALGO ({self.account.user.username}): Added trade {trade_id} to {self.exiting_trades_key}")
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            logger.debug(f"ALGO ({self.account.user.username}): Acquired exit lock for trade {trade_id}: {lock_key}")
            try:
                exit_transaction_type = 'SELL' if trade_data['transaction_type'] == 'BUY' else 'BUY'
                logger.info(f"ALGO ({self.account.user.username}): Placing exit order for {trade_data['symbol']}, Type: {exit_transaction_type}, Quantity: {trade_data['quantity']}")
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade_data['symbol'], transaction_type=exit_transaction_type,
                    quantity=trade_data['quantity'], product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )
                trade_data['status'] = 'PENDING_EXIT'
                trade_data['exit_order_id'] = order_id
                redis_client.hset(self.open_trades_key, trade_id, json.dumps(trade_data))
                logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade_data['symbol']}, Order ID: {order_id}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade_data['symbol']}: {e}")
                redis_client.srem(self.exiting_trades_key, trade_id)
                redis_client.delete(lock_key)
                logger.debug(f"ALGO ({self.account.user.username}): Reverted exiting status and deleted lock for {trade_data['symbol']}")
        else:
            logger.warning(f"ALGO ({self.account.user.username}): Failed to acquire exit lock for trade {trade_id}")

    @transaction.atomic
    def reconcile_trades(self):
        """Reconciles pending trades and updates Redis and DB."""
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
                        redis_client.hset(self.open_trades_key, trade.id, json.dumps({
                            'status': 'OPEN',
                            'entry_price': trade.entry_price,
                            'high_water_mark': trade.high_water_mark,
                            'low_water_mark': trade.low_water_mark,
                            'index_symbol': trade.index_symbol,
                            'index_at_entry': trade.index_at_entry,
                            'index_high_water_mark': trade.index_high_water_mark,
                            'index_low_water_mark': trade.index_low_water_mark,
                            'symbol': trade.symbol,
                            'transaction_type': trade.transaction_type,
                            'quantity': trade.quantity,
                            'entry_order_id': trade.entry_order_id
                        }))
                        redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            redis_client.sadd(self.monitored_symbols_key, trade.index_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}. Status: OPEN, Entry price: {trade.entry_price}")
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'FAILED'
                        trade.save()
                        redis_client.hdel(self.open_trades_key, trade.id)
                        logger.info(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} failed. Status: FAILED")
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
                    if last_order['status'] == 'COMPLETE':
                        trade.status = 'CLOSED'
                        trade.exit_price = last_order['average_price']
                        trade.exit_time = timezone.now()
                        trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                        trade.save()
                        redis_client.hdel(self.open_trades_key, trade.id)
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.srem(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            redis_client.srem(self.monitored_symbols_key, trade.index_symbol)
                        redis_client.delete(f"exit_lock_{trade.id}")
                        logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol}, PnL: {trade.pnl}")
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                        trade_data = json.loads(redis_client.hget(self.open_trades_key, trade.id))
                        trade_data['status'] = 'OPEN'
                        trade_data['exit_order_id'] = None
                        redis_client.hset(self.open_trades_key, trade.id, json.dumps(trade_data))
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.delete(f"exit_lock_{trade.id}")
                        logger.info(f"ALGO ({self.account.user.username}): Exit for {trade.symbol} failed, reverted to OPEN")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}")

    def reconcile_redis_with_db(self):
        """Syncs Redis open_trades with DB on startup."""
        logger.debug(f"ALGO ({self.account.user.username}): Reconciling Redis with DB on startup")
        try:
            with transaction.atomic():
                db_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'])
                redis_trade_ids = set(redis_client.hkeys(self.open_trades_key))
                
                # Remove stale Redis trades not in DB
                db_trade_ids = {str(trade.id) for trade in db_trades}
                for redis_trade_id in redis_trade_ids:
                    if redis_trade_id not in db_trade_ids:
                        redis_client.hdel(self.open_trades_key, redis_trade_id)
                        redis_client.srem(self.exiting_trades_key, redis_trade_id)
                        logger.debug(f"ALGO ({self.account.user.username}): Removed stale Redis trade {redis_trade_id}")

                # Sync DB trades to Redis
                for trade in db_trades:
                    trade_data = {
                        'status': trade.status,
                        'entry_price': float(trade.entry_price or 0),
                        'high_water_mark': float(trade.high_water_mark or trade.entry_price or 0),
                        'low_water_mark': float(trade.low_water_mark or trade.entry_price or 0),
                        'index_symbol': trade.index_symbol,
                        'index_at_entry': float(trade.index_at_entry or 0),
                        'index_high_water_mark': float(trade.index_high_water_mark or trade.index_at_entry or 0),
                        'index_low_water_mark': float(trade.index_low_water_mark or trade.index_at_entry or 0),
                        'symbol': trade.symbol,
                        'transaction_type': trade.transaction_type,
                        'quantity': trade.quantity,
                        'entry_order_id': trade.entry_order_id,
                        'exit_order_id': trade.exit_order_id
                    }
                    redis_client.hset(self.open_trades_key, trade.id, json.dumps(trade_data))
                    redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                    if trade.index_symbol:
                        redis_client.sadd(self.monitored_symbols_key, trade.index_symbol)
                    if trade.status == 'PENDING_EXIT':
                        redis_client.sadd(self.exiting_trades_key, trade.id)
                    logger.debug(f"ALGO ({self.account.user.username}): Synced trade {trade.id} ({trade.symbol}) to Redis")
                redis_client.expireat(self.open_trades_key, get_next_midnight_ist())
                redis_client.expireat(self.monitored_symbols_key, get_next_midnight_ist())
                logger.info(f"ALGO ({self.account.user.username}): Redis-DB reconciliation complete. Synced {len(db_trades)} trades")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed Redis-DB reconciliation: {e}")

    def cleanup(self):
        """Cleans up resources on shutdown."""
        logger.debug(f"ALGO ({self.account.user.username}): Cleaning up resources")
        self.is_running = False
        try:
            redis_client.delete(
                self.gainer_watchlist_key,
                self.loser_watchlist_key,
                self.exiting_trades_key,
                self.monitored_symbols_key,
                self.traded_symbols_key,
                f"trade_count:{self.account.id}:{date.today()}:BUY",
                f"trade_count:{self.account.id}:{date.today()}:SELL",
                f"total_trades:{self.account.id}:{date.today()}",
                self.open_trades_key
            )
            logger.debug(f"ALGO ({self.account.user.username}): Cleared Redis keys")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error during cleanup: {e}")

    def run(self):
        """The main run loop for the client thread."""
        if not self.is_running:
            logger.info(f"ALGO ({self.account.user.username}): Trading thread disabled due to invalid configuration")
            return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        self.daily_reset()

        watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
        periodic_monitor_thread = threading.Thread(target=self.monitor_trades_periodic, daemon=True)
        logger.debug(f"ALGO ({self.account.user.username}): Starting watchlist and periodic monitor threads")
        watchlist_thread.start()
        periodic_monitor_thread.start()

        try:
            while self.is_running:
                if is_trading_window_open(self.account):
                    logger.debug(f"ALGO ({self.account.user.username}): Trading window open. Calling reconcile_trades")
                    self.reconcile_trades()
                    time.sleep(10)
                else:
                    logger.debug(f"ALGO ({self.account.user.username}): Trading window closed. Sleeping longer")
                    time.sleep(60)  # Sleep longer when market is closed
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Unhandled error in run loop: {e}")
            time.sleep(30)
        finally:
            self.cleanup()
            logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")

def master_tick_listener():
    """A single, master tick listener that efficiently distributes ticks."""
    if not redis_client:
        return
    
    pubsub = None
    try:
        pubsub = redis_client.pubsub()
        pubsub.subscribe('ticks_channel')
        logger.debug("ALGO: Master Tick Listener subscribed to Redis channel.")

        instrument_map_raw = redis_client.get('instrument_map')
        instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

        for message in pubsub.listen():
            if message['type'] == 'message':
                ticks = json.loads(message['data'])
                
                client_payloads = {}
                with master_lock:
                    active_clients = list(running_client_threads.values())
                    pipe = redis_client.pipeline()
                    today = date.today()
                    for client_data in active_clients:
                        acc_id = client_data['instance'].account.id
                        pipe.hkeys(client_data['instance'].gainer_watchlist_key)
                        pipe.hkeys(client_data['instance'].loser_watchlist_key)
                        pipe.smembers(client_data['instance'].monitored_symbols_key)
                        pipe.hgetall(f"trade_count:{acc_id}:{today}:BUY")
                        pipe.hgetall(f"trade_count:{acc_id}:{today}:SELL")
                        pipe.hgetall(f"total_trades:{acc_id}:{today}")
                        pipe.smembers(f"traded_symbols:{acc_id}:{today}")
                    
                    results = pipe.execute()
                    
                    for i, client_data in enumerate(active_clients):
                        acc_id = client_data['instance'].account.id
                        all_watched_symbols = set()
                        all_watched_symbols.update(results[i*7])  # gainer watchlist keys
                        all_watched_symbols.update(results[i*7+1])  # loser watchlist keys
                        all_watched_symbols.update(results[i*7+2])  # monitored symbols
                        trade_counts = {
                            'BUY': int(results[i*7+3].get(b'value', b'0').decode()) if results[i*7+3] else 0,
                            'SELL': int(results[i*7+4].get(b'value', b'0').decode()) if results[i*7+4] else 0,
                            'TOTAL': int(results[i*7+5].get(b'value', b'0').decode()) if results[i*7+5] else 0
                        }
                        traded_symbols = results[i*7+6]
                        relevant_ticks = [tick for tick in ticks if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in all_watched_symbols]
                        client_payloads[acc_id] = {
                            'ticks': relevant_ticks,
                            'instrument_map': instrument_map,
                            'traded_symbols': traded_symbols,
                            'trade_counts': trade_counts
                        }

                for client_data in active_clients:
                    acc_id = client_data['instance'].account.id
                    payload = client_payloads.get(acc_id, {})
                    if payload['ticks'] and is_trading_window_open(client_data['instance'].account):
                        client_data['instance'].check_for_breakouts(
                            payload['ticks'],
                            payload['instrument_map']
                        )
                        client_data['instance'].monitor_trades(
                            payload['ticks'],
                            payload['instrument_map']
                        )
    
    except redis.exceptions.ConnectionError as e:
        logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
        time.sleep(5)
    except Exception as e:
        logger.error(f"ALGO: An unexpected error occurred in tick listener: {e}. Ticks: {ticks}, Results length: {len(results) if 'results' in locals() else 'N/A'}")
        time.sleep(10)
    finally:
        if pubsub:
            pubsub.unsubscribe()
            logger.debug("ALGO: Master Tick Listener unsubscribed from Redis channel")

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        logger.debug("ALGO: Starting master_tick_listener thread")
        master_tick_thread.start()

        with ThreadPoolExecutor(max_workers=100) as executor:
            try:
                while True:
                    logger.debug("ALGO: Checking for active algo clients")
                    self.stdout.write("Checking for active algo clients...")
                    
                    with master_lock:
                        active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
                        active_account_ids = {acc.id for acc in active_accounts}
                        logger.debug(f"ALGO: Active account IDs: {active_account_ids}")

                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids:
                                logger.debug(f"ALGO: Stopping thread for account {account_id}")
                                self.stdout.write(f"Stopping thread for account {account_id}...")
                                client_data['instance'].cleanup()
                                del running_client_threads[account_id]
                                logger.debug(f"ALGO: Removed thread for account {account_id} from running_client_threads")

                        for account in active_accounts:
                            if account.id not in running_client_threads:
                                logger.debug(f"ALGO: Submitting new thread for account {account.id} ({account.user.username})")
                                self.stdout.write(f"Stopping thread for account {account.id} ({account.user.username})...")
                                client_instance = TradingClient(account)
                                future = executor.submit(client_instance.run)
                                running_client_threads[account.id] = {
                                    'future': future,
                                    'instance': client_instance
                                }
                                logger.debug(f"ALGO: Added thread for account {account.id} to running_client_threads")

                    self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
                    logger.debug(f"ALGO: Currently managing {len(running_client_threads)} active client threads")
                    time.sleep(60)
            except KeyboardInterrupt:
                logger.debug("ALGO: Shutting down Command.handle")
                with master_lock:
                    for account_id, client_data in list(running_client_threads.items()):
                        client_data['instance'].cleanup()
                        del running_client_threads[account_id]
                        logger.debug(f"ALGO: Cleaned up thread for account {account_id}")
                self.stdout.write(self.style.SUCCESS("Algotrading Engine shut down."))