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

# --- Global state for managing all client threads ---
running_client_threads = {}
master_lock = threading.Lock()

# Lua script for atomic trade count increment
LUA_INCREMENT_TRADE = """
local key = KEYS[1]
local trade_type = ARGV[1]
local max_trades = tonumber(ARGV[2])
local max_total = tonumber(ARGV[3])
local expiry = tonumber(ARGV[4])

local counts = redis.call('HGETALL', key)
local buy_count = 0
local sell_count = 0
local total_count = 0

for i = 1, #counts, 2 do
    if counts[i] == 'BUY' then buy_count = tonumber(counts[i+1]) or 0
    elseif counts[i] == 'SELL' then sell_count = tonumber(counts[i+1]) or 0
    elseif counts[i] == 'TOTAL' then total_count = tonumber(counts[i+1]) or 0
end

if trade_type == 'BUY' and buy_count >= max_trades then return -1 end
if trade_type == 'SELL' and sell_count >= max_trades then return -1 end
if total_count >= max_total then return -1 end

redis.call('HINCRBY', key, trade_type, 1)
redis.call('HINCRBY', key, 'TOTAL', 1)
redis.call('EXPIRE', key, expiry)
return redis.call('HGET', key, trade_type)
"""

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
    """
    def __init__(self, account):
        logger.debug(f"ALGO ({account.user.username}): Initializing TradingClient for account {account.id}")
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
        self.open_trades_key = f"open_trades:{self.account.id}"
        if not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Invalid account configuration. Missing capital or trade limits. Capital: {self.account.algotrading_capital}, Max trades: {self.account.max_total_trades_per_day}")
            self.is_running = False
        logger.debug(f"ALGO ({self.account.user.username}): TradingClient initialized. is_running: {self.is_running}, gainer_key: {self.gainer_watchlist_key}, loser_key: {self.loser_watchlist_key}")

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
                    f"trade_counts:{self.account.id}:{today}",
                    self.open_trades_key
                )
                self.last_reset_date = today
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def increment_trade_count(self, trade_type):
        """Atomically increments trade count using Lua script."""
        logger.debug(f"ALGO ({self.account.user.username}): Entering increment_trade_count for type {trade_type}")
        key = f"trade_counts:{self.account.id}:{date.today()}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day
        count = redis_client.eval(
            LUA_INCREMENT_TRADE,
            1, key, trade_type, max_trades, self.account.max_total_trades_per_day, 30000
        )
        if count == -1:
            logger.warning(f"ALGO ({self.account.user.username}): Trade limit exceeded for {trade_type} or total trades")
            return None
        logger.debug(f"ALGO ({self.account.user.username}): Incremented trade count for {key} ({trade_type}): {count}")
        return int(count)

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
        
        while self.is_running:
            try:
                if self.increment_trade_count('SELL') is None:
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(60)
                    continue

                top_losers_raw = redis_client.get('top_losers')
                if not top_losers_raw:
                    logger.warning(f"ALGO ({self.account.user.username}): top_losers key is missing in Redis")
                    time.sleep(30)
                    continue
                try:
                    losers_list = json.loads(top_losers_raw)
                    if not isinstance(losers_list, list):
                        logger.error(f"ALGO ({self.account.user.username}): top_losers is not a list: {type(losers_list)}")
                        time.sleep(30)
                        continue
                except json.JSONDecodeError as e:
                    logger.error(f"ALGO ({self.account.user.username}): Invalid JSON in top_losers: {e}")
                    time.sleep(30)
                    continue

                logger.debug(f"ALGO ({self.account.user.username}): Retrieved {len(losers_list)} losers from Redis")
                loser_candidates = [l for l in losers_list if l['change'] < -self.account.loser_change_threshold][:self.account.top_n_candidates]
                logger.debug(f"ALGO ({self.account.user.username}): Filtered {len(loser_candidates)} loser candidates with change < -{self.account.loser_change_threshold}, limited to {self.account.top_n_candidates}")
                
                if self.account.use_sector_filter:
                    logger.debug(f"ALGO ({self.account.user.username}): Applying sector filter")
                    bottom_sectors_raw = redis_client.get('bottom_sectors')
                    if not bottom_sectors_raw:
                        logger.warning(f"ALGO ({self.account.user.username}): bottom_sectors key is missing in Redis")
                        time.sleep(30)
                        continue
                    try:
                        bottom_sectors = json.loads(bottom_sectors_raw)
                        if not isinstance(bottom_sectors, list):
                            logger.error(f"ALGO ({self.account.user.username}): bottom_sectors is not a list: {type(bottom_sectors)}")
                            time.sleep(30)
                            continue
                    except json.JSONDecodeError as e:
                        logger.error(f"ALGO ({self.account.user.username}): Invalid JSON in bottom_sectors: {e}")
                        time.sleep(30)
                        continue
                    top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                    logger.debug(f"ALGO ({self.account.user.username}): Top {self.account.top_n_sectors} falling sectors: {top_falling_sector_names}")
                    loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]
                    logger.debug(f"ALGO ({self.account.user.username}): After sector filter, {len(loser_candidates)} loser candidates remain")

                redis_client.delete(self.loser_watchlist_key)
                for loser in loser_candidates:
                    redis_client.hset(self.loser_watchlist_key, loser['symbol'], json.dumps(loser))
                    logger.debug(f"ALGO ({self.account.user.username}): Added {loser['symbol']} to {self.loser_watchlist_key}")
                time.sleep(15)
            except redis.exceptions.ResponseError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis ResponseError in populate_short_watchlist: {e}")
                time.sleep(30)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in populate_short_watchlist: {e}")
                time.sleep(30)

    def populate_long_watchlist(self):
        logger.debug(f"ALGO ({self.account.user.username}): Entering populate_long_watchlist")
        if not self.wait_until(self.account.long_entry_start_time):
            logger.debug(f"ALGO ({self.account.user.username}): Exiting populate_long_watchlist due to wait_until failure")
            return

        while self.is_running:
            try:
                if self.increment_trade_count('BUY') is None:
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(60)
                    continue

                top_gainers_raw = redis_client.get('top_gainers')
                if not top_gainers_raw:
                    logger.warning(f"ALGO ({self.account.user.username}): top_gainers key is missing in Redis")
                    time.sleep(30)
                    continue
                try:
                    gainers_list = json.loads(top_gainers_raw)
                    if not isinstance(gainers_list, list):
                        logger.error(f"ALGO ({self.account.user.username}): top_gainers is not a list: {type(gainers_list)}")
                        time.sleep(30)
                        continue
                except json.JSONDecodeError as e:
                    logger.error(f"ALGO ({self.account.user.username}): Invalid JSON in top_gainers: {e}")
                    time.sleep(30)
                    continue

                logger.debug(f"ALGO ({self.account.user.username}): Retrieved {len(gainers_list)} gainers from Redis")
                gainer_candidates = [g for g in gainers_list if g['change'] > self.account.gainer_change_threshold][:self.account.top_n_candidates]
                logger.debug(f"ALGO ({self.account.user.username}): Filtered {len(gainer_candidates)} gainer candidates with change > {self.account.gainer_change_threshold}, limited to {self.account.top_n_candidates}")

                if self.account.use_sector_filter:
                    logger.debug(f"ALGO ({self.account.user.username}): Applying sector filter")
                    top_sectors_raw = redis_client.get('top_sectors')
                    if not top_sectors_raw:
                        logger.warning(f"ALGO ({self.account.user.username}): top_sectors key is missing in Redis")
                        time.sleep(30)
                        continue
                    try:
                        top_sectors = json.loads(top_sectors_raw)
                        if not isinstance(top_sectors, list):
                            logger.error(f"ALGO ({self.account.user.username}): top_sectors is not a list: {type(top_sectors)}")
                            time.sleep(30)
                            continue
                    except json.JSONDecodeError as e:
                        logger.error(f"ALGO ({self.account.user.username}): Invalid JSON in top_sectors: {e}")
                        time.sleep(30)
                        continue
                    top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                    logger.debug(f"ALGO ({self.account.user.username}): Top {self.account.top_n_sectors} gaining sectors: {top_gaining_sector_names}")
                    gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]
                    logger.debug(f"ALGO ({self.account.user.username}): After sector filter, {len(gainer_candidates)} gainer candidates remain")

                redis_client.delete(self.gainer_watchlist_key)
                for gainer in gainer_candidates:
                    redis_client.hset(self.gainer_watchlist_key, gainer['symbol'], json.dumps(gainer))
                    logger.debug(f"ALGO ({self.account.user.username}): Added {gainer['symbol']} to {self.gainer_watchlist_key}")
                time.sleep(15)
            except redis.exceptions.ResponseError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis ResponseError in populate_long_watchlist: {e}")
                time.sleep(30)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in populate_long_watchlist: {e}")
                time.sleep(30)

    def check_for_breakouts(self, ticks, instrument_map, today_traded_symbols, trade_counts):
        """
        Checks for breakout conditions using pre-fetched data for a quick check,
        but relies on an atomic increment for the final, definitive check.
        """
        logger.info(f"ALGO ({self.account.user.username}): Checking {len(ticks)} ticks for breakouts")
        with self.lock:
            try:
                total_trades = trade_counts.get('TOTAL', 0)
                if total_trades >= self.account.max_total_trades_per_day:
                    logger.warning(f"ALGO ({self.account.user.username}): Total trade limit reached ({total_trades}/{self.account.max_total_trades_per_day})")
                    return

                for tick in ticks:
                    tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
                    if not tick_symbol or tick_symbol in today_traded_symbols:
                        continue

                    # --- BUY Logic with Final Atomic Check ---
                    stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
                    if stock_data_raw:
                        stock_to_watch = json.loads(stock_data_raw)
                        if tick['last_price'] >= stock_to_watch['day_high']:
                            if self.increment_trade_count('BUY') is not None:
                                self.place_algo_trade(stock_to_watch, 'BUY')
                                redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                            else:
                                logger.warning(f"ALGO ({self.account.user.username}): Reverting BUY trade count for {tick_symbol}")
                                redis_client.decr(f"trade_counts:{self.account.id}:{date.today()}:BUY")

                    # --- SELL Logic with Final Atomic Check ---
                    stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
                    if stock_data_raw:
                        stock_to_watch = json.loads(stock_data_raw)
                        if tick['last_price'] <= stock_to_watch['day_low']:
                            if self.increment_trade_count('SELL') is not None:
                                self.place_algo_trade(stock_to_watch, 'SELL')
                                redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                            else:
                                logger.warning(f"ALGO ({self.account.user.username}): Reverting SELL trade count for {tick_symbol}")
                                redis_client.decr(f"trade_counts:{self.account.id}:{date.today()}:SELL")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10), reraise=True)
    def place_order_with_retry(self, **kwargs):
        """Places an order with retry logic."""
        logger.debug(f"ALGO ({self.account.user.username}): Entering place_order_with_retry with kwargs: {kwargs}")
        order_id = self.kite.place_order(**kwargs)
        logger.info(f"ALGO ({self.account.user.username}): Order placed successfully. Order ID: {order_id}")
        return order_id

    def place_algo_trade(self, stock, transaction_type):
        """Places an algo trade with retry logic and index-based exits."""
        logger.debug(f"ALGO ({self.account.user.username}): Entering place_algo_trade for {stock['symbol']} ({transaction_type})")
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
            redis_client.sadd(self.traded_symbols_key, symbol)
            redis_client.sadd(self.monitored_symbols_key, symbol)
            if index_symbol:
                redis_client.sadd(self.monitored_symbols_key, index_symbol)
            redis_client.expire(self.traded_symbols_key, 30000)  # 1 day expiry
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")
            redis_client.decr(f"trade_counts:{self.account.id}:{date.today()}:{transaction_type}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def get_open_trades_from_db(self):
        """Fetches open trades from the database with retry logic."""
        return AlgoTrade.objects.filter(account=self.account, status='OPEN')

    def monitor_trades(self, ticks, instrument_map):
        """Monitors open trades for exit conditions using tick data."""
        logger.info(f"ALGO ({self.account.user.username}): Monitoring {len(ticks)} ticks for open trades")
        try:
            open_trades = self.get_open_trades_from_db()
            if not open_trades:
                logger.debug(f"ALGO ({self.account.user.username}): No open trades to monitor")
                return

            exiting_trades = redis_client.smembers(self.exiting_trades_key)

            for trade in open_trades:
                if str(trade.id) in exiting_trades:
                    logger.debug(f"ALGO ({self.account.user.username}): Skipping trade {trade.id} (already exiting)")
                    continue

                stock_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.symbol), None)
                if stock_tick:
                    logger.debug(f"ALGO ({self.account.user.username}): Found stock tick for {trade.symbol}, last_price: {stock_tick['last_price']}")
                    self.monitor_stock_exit(trade, stock_tick['last_price'])

                if self.account.use_index_exit and trade.index_symbol:
                    if str(trade.id) in redis_client.smembers(self.exiting_trades_key):
                        logger.debug(f"ALGO ({self.account.user.username}): Trade {trade.id} for {trade.symbol} now exiting after stock check")
                        continue
                    index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
                    if index_tick:
                        logger.debug(f"ALGO ({self.account.user.username}): Found index tick for {trade.index_symbol}, last_price: {index_tick['last_price']}")
                        self.monitor_index_exit(trade, index_tick['last_price'])
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}")

    def monitor_trades_periodic(self):
        """Periodically monitors open trades using Redis LTP data."""
        logger.debug(f"ALGO ({self.account.user.username}): Entering monitor_trades_periodic")
        while self.is_running and is_trading_window_open(self.account):
            try:
                open_trades = self.get_open_trades_from_db()
                if not open_trades:
                    time.sleep(10)
                    continue

                exiting_trades = redis_client.smembers(self.exiting_trades_key)
                pipe = redis_client.pipeline()
                ltp_keys = []
                for trade in open_trades:
                    ltp_keys.append(f"ltp:{trade.symbol}")
                    pipe.get(f"ltp:{trade.symbol}")
                    if self.account.use_index_exit and trade.index_symbol:
                        ltp_keys.append(f"ltp:{trade.index_symbol}")
                        pipe.get(f"ltp:{trade.index_symbol}")
                    else:
                        ltp_keys.append(None)
                ltps = pipe.execute()

                for i, trade in enumerate(open_trades):
                    if str(trade.id) in exiting_trades:
                        continue

                    stock_ltp_idx = i * 2
                    stock_ltp = float(ltps[stock_ltp_idx]) if ltps[stock_ltp_idx] else None
                    if stock_ltp:
                        self.monitor_stock_exit(trade, stock_ltp)

                    if self.account.use_index_exit and trade.index_symbol:
                        if str(trade.id) in redis_client.smembers(self.exiting_trades_key):
                            continue
                        index_ltp_idx = i * 2 + 1
                        index_ltp = float(ltps[index_ltp_idx]) if ltps[index_ltp_idx] else None
                        if index_ltp:
                            self.monitor_index_exit(trade, index_ltp)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades_periodic: {e}")
            time.sleep(10)

    def monitor_stock_exit(self, trade, stock_ltp):
        logger.debug(f"ALGO ({self.account.user.username}): Entering monitor_stock_exit for {trade.symbol}, trade_id: {trade.id}, stock_ltp: {stock_ltp}")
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
                logger.debug(f"ALGO ({self.account.user.username}): BUY exit conditions for {trade.symbol} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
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
                logger.debug(f"ALGO ({self.account.user.username}): SELL exit conditions for {trade.symbol} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
                if stock_ltp <= target:
                    should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp >= stop_loss:
                    should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp >= trailing_sl:
                    should_exit, exit_reason = True, "Stock Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except AlgoTrade.DoesNotExist:
            logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer exists for stock exit monitoring")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}")

    def monitor_index_exit(self, trade, index_ltp):
        logger.debug(f"ALGO ({self.account.user.username}): Entering monitor_index_exit for {trade.symbol}, trade_id: {trade.id}, index: {trade.index_symbol}, index_ltp: {index_ltp}")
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
                logger.debug(f"ALGO ({self.account.user.username}): BUY index exit conditions for {trade.symbol} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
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
                logger.debug(f"ALGO ({self.account.user.username}): SELL index exit conditions for {trade.symbol} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
                if index_ltp <= target:
                    should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp >= stop_loss:
                    should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp >= trailing_sl:
                    should_exit, exit_reason = True, "Index Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except AlgoTrade.DoesNotExist:
            logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer exists for index exit monitoring")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}")

    def exit_trade(self, trade):
        logger.debug(f"ALGO ({self.account.user.username}): Entering exit_trade for {trade.symbol}, trade_id: {trade.id}")
        lock_key = f"exit_lock_{trade.id}"
        redis_client.sadd(self.exiting_trades_key, trade.id)
        logger.debug(f"ALGO ({self.account.user.username}): Added trade {trade.id} to {self.exiting_trades_key}")
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            logger.debug(f"ALGO ({self.account.user.username}): Acquired exit lock for trade {trade.id}: {lock_key}")
            try:
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                logger.info(f"ALGO ({self.account.user.username}): Placing exit order for {trade.symbol}, Type: {exit_transaction_type}, Quantity: {trade.quantity}")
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
                logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}, Order ID: {order_id}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}")
                redis_client.srem(self.exiting_trades_key, trade.id)
                redis_client.delete(lock_key)
                logger.debug(f"ALGO ({self.account.user.username}): Reverted exiting status and deleted lock for {trade.symbol}")
        else:
            logger.warning(f"ALGO ({self.account.user.username}): Failed to acquire exit lock for trade {trade.id}")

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
                        redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            redis_client.sadd(self.monitored_symbols_key, trade.index_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}. Status: OPEN, Entry price: {trade.entry_price}")
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'FAILED'
                        trade.save()
                        redis_client.decr(f"trade_counts:{self.account.id}:{date.today()}:{trade.transaction_type}")
                        logger.warning(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} failed. Trade count reverted")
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
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.delete(f"exit_lock_{trade.id}")
                        logger.info(f"ALGO ({self.account.user.username}): Exit for {trade.symbol} failed, reverted to OPEN")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}")

    def run(self):
        """The main entry point for the client's trading thread."""
        logger.info(f"ALGO ({self.account.user.username}): Starting trading thread")
        self.daily_reset()

        watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
        periodic_monitor_thread = threading.Thread(target=self.monitor_trades_periodic, daemon=True)
        logger.debug(f"ALGO ({self.account.user.username}): Starting watchlist and periodic monitor threads")
        watchlist_thread.start()
        periodic_monitor_thread.start()

        while self.is_running:
            if is_trading_window_open(self.account):
                logger.debug(f"ALGO ({self.account.user.username}): Trading window open. Calling reconcile_trades")
                self.reconcile_trades()
            else:
                logger.debug(f"ALGO ({self.account.user.username}): Trading window closed. Skipping reconcile_trades")
            time.sleep(10)
        
        logger.info(f"ALGO ({self.account.user.username}): Stopping trading thread")

def master_tick_listener():
    """A single, master tick listener that efficiently pre-fetches data and distributes ticks."""
    logger.info("ALGO: Starting master_tick_listener")
    if not redis_client:
        logger.error("ALGO: Redis client not available")
        return
    
    while True:
        pubsub = None
        try:
            pubsub = redis_client.pubsub()
            pubsub.subscribe('ticks_channel')
            logger.info("ALGO: Master Tick Listener subscribed to Redis channel")

            instrument_map_raw = redis_client.get('instrument_map')
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
            logger.debug(f"ALGO: Loaded instrument_map with {len(instrument_map)} instruments")

            for message in pubsub.listen():
                if message['type'] == 'message':
                    logger.info(f"ALGO: Received {len(json.loads(message['data']))} ticks from ticks_channel")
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
                            pipe.hgetall(f"trade_counts:{acc_id}:{today}")
                            pipe.smembers(f"traded_symbols:{acc_id}:{today}")
                        
                        results = pipe.execute()
                        
                        for i, client_data in enumerate(active_clients):
                            acc_id = client_data['instance'].account.id
                            all_watched_symbols = set()
                            all_watched_symbols.update(results[i*5])
                            all_watched_symbols.update(results[i*5+1])
                            all_watched_symbols.update(results[i*5+2])
                            trade_counts = {k.decode(): int(v.decode()) for k, v in results[i*5+3].items()} if results[i*5+3] else {}
                            traded_symbols = results[i*5+4]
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
                            logger.info(f"ALGO ({client_data['instance'].account.user.username}): Distributing {len(payload['ticks'])} ticks")
                            client_data['instance'].check_for_breakouts(
                                payload['ticks'],
                                payload['instrument_map'],
                                payload['traded_symbols'],
                                payload['trade_counts']
                            )
                            client_data['instance'].monitor_trades(
                                payload['ticks'],
                                payload['instrument_map']
                            )
        
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"ALGO: An unexpected error occurred in tick listener: {e}. Restarting...")
            time.sleep(10)
        finally:
            if pubsub:
                pubsub.unsubscribe()
                logger.info("ALGO: Master Tick Listener unsubscribed from Redis channel")

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        logger.info("ALGO: Starting Command.handle")
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        logger.info("ALGO: Starting master_tick_listener thread")
        master_tick_thread.start()

        while True:
            logger.info("ALGO: Checking for active algo clients")
            self.stdout.write("Checking for active algo clients...")
            
            with master_lock:
                active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
                active_account_ids = {acc.id for acc in active_accounts}
                logger.info(f"ALGO: Active account IDs: {active_account_ids}")

                for account_id, client_data in list(running_client_threads.items()):
                    if account_id not in active_account_ids:
                        logger.info(f"ALGO: Stopping thread for account {account_id}")
                        self.stdout.write(f"Stopping thread for account {account_id}...")
                        client_data['instance'].is_running = False
                        del running_client_threads[account_id]
                        logger.info(f"ALGO: Removed thread for account {account_id} from running_client_threads")

                max_workers = min(len(active_accounts) + 1, 10)  # Dynamic worker count
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    for account in active_accounts:
                        if account.id not in running_client_threads:
                            logger.info(f"ALGO: Submitting new thread for account {account.id} ({account.user.username})")
                            self.stdout.write(f"Submitting new thread for account {account.id} ({account.user.username})...")
                            client_instance = TradingClient(account)
                            future = executor.submit(client_instance.run)
                            running_client_threads[account.id] = {
                                'future': future,
                                'instance': client_instance
                            }
                            logger.info(f"ALGO: Added thread for account {account.id} to running_client_threads")

            self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
            logger.info(f"ALGO: Currently managing {len(running_client_threads)} active client threads")
            time.sleep(60)