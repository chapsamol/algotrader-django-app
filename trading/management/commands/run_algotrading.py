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
from django.db import transaction, models
from django.contrib.auth.models import User
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection
from django.conf import settings
from django.utils import timezone
from kiteconnect import exceptions as kite_exceptions
from tenacity import retry, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Redis Lua script for atomic trade count increment and limit check ---
# This is a brilliant, professional solution for preventing race conditions.
LUA_SCRIPT_INCR_AND_CHECK = """
local trade_count_key = KEYS[1]
local total_trades_key = KEYS[2]
local max_trades = tonumber(ARGV[1])
local max_total_trades = tonumber(ARGV[2])

local trade_count = tonumber(redis.call('GET', trade_count_key) or 0)
local total_count = tonumber(redis.call('GET', total_trades_key) or 0)

if trade_count >= max_trades or total_count >= max_total_trades then
    return 0
end

redis.call('INCR', trade_count_key)
redis.call('INCR', total_trades_key)
redis.call('EXPIRE', trade_count_key, 86400)
redis.call('EXPIRE', total_trades_key, 86400)
return 1
"""
incr_and_check_script = redis_client.register_script(LUA_SCRIPT_INCR_AND_CHECK)

# --- Global state for managing all client threads ---
running_client_threads = {}
master_lock = threading.Lock()

def is_trading_window_open(account):
    """Checks if the current time is within the user-defined trading window."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5

class TradingClient:
    """
    An object to manage the trading logic for a single client account.
    This class is designed to be stateless and resilient.
    """
    SETTINGS_REFRESH_INTERVAL = 120  # seconds

    def __init__(self, account):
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
        self.last_reset_date = None

        if not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Invalid account configuration. Disabling thread.")
            self.is_running = False

    def _maybe_refresh_settings(self):
        """Periodically refreshes the account settings from the database."""
        now = time.time()
        if now - self._last_settings_refresh >= self.SETTINGS_REFRESH_INTERVAL:
            self.account.refresh_from_db()
            self._last_settings_refresh = now

    def daily_reset(self):
        today = date.today()
        if self.last_reset_date != today:
            logger.info(f"ALGO ({self.account.user.username}): New day. Resetting state.")
            try:
                with redis_client.pipeline() as pipe:
                    pipe.delete(self.gainer_watchlist_key, self.loser_watchlist_key, self.exiting_trades_key,
                                self.monitored_symbols_key, self.traded_symbols_key,
                                f"trade_count:{self.account.id}:{today}:BUY",
                                f"trade_count:{self.account.id}:{today}:SELL",
                                f"total_trades:{self.account.id}:{today}")
                    pipe.execute()
                self.last_reset_date = today
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

    def update_watchlist(self):
        self.daily_reset()
        threading.Thread(target=self.populate_short_watchlist, daemon=True).start()
        threading.Thread(target=self.populate_long_watchlist, daemon=True).start()

    def populate_short_watchlist(self):
        while self.is_running:
            try:
                self._maybe_refresh_settings()
                today = date.today()
                trade_counts = {
                    'BUY': int(redis_client.get(f"trade_count:{self.account.id}:{today}:BUY") or 0),
                    'SELL': int(redis_client.get(f"trade_count:{self.account.id}:{today}:SELL") or 0),
                    'TOTAL': int(redis_client.get(f"total_trades:{self.account.id}:{today}") or 0)
                }
                if trade_counts['SELL'] >= self.account.max_sell_trades_per_day or trade_counts['TOTAL'] >= self.account.max_total_trades_per_day:
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(60)
                    continue
                top_losers = redis_client.get('top_losers')
                if top_losers:
                    losers_list = json.loads(top_losers)
                    loser_candidates = [l for l in losers_list if l['change'] >= self.account.loser_change_threshold][:self.account.top_n_candidates]
                    if self.account.use_sector_filter:
                        bottom_sectors = redis_client.get('bottom_sectors')
                        if bottom_sectors:
                            bottom_sectors_list = json.loads(bottom_sectors)
                            top_falling_sector_names = {s['sector'] for s in bottom_sectors_list[:self.account.top_n_sectors]}
                            loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]
                    with redis_client.pipeline() as pipe:
                        for loser in loser_candidates:
                            pipe.hset(self.loser_watchlist_key, loser['symbol'], json.dumps(loser))
                        pipe.execute()
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in populate_short_watchlist: {e}")
                redis_client.delete(self.loser_watchlist_key)
                time.sleep(1)

    def populate_long_watchlist(self):
        while self.is_running:
            try:
                self._maybe_refresh_settings()
                today = date.today()
                trade_counts = {
                    'BUY': int(redis_client.get(f"trade_count:{self.account.id}:{today}:BUY") or 0),
                    'SELL': int(redis_client.get(f"trade_count:{self.account.id}:{today}:SELL") or 0),
                    'TOTAL': int(redis_client.get(f"total_trades:{self.account.id}:{today}") or 0)
                }
                if trade_counts['BUY'] >= self.account.max_buy_trades_per_day or trade_counts['TOTAL'] >= self.account.max_total_trades_per_day:
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(60)
                    continue
                top_gainers = redis_client.get('top_gainers')
                if top_gainers:
                    gainers_list = json.loads(top_gainers)
                    gainer_candidates = [g for g in gainers_list if g['change'] <= self.account.gainer_change_threshold][:self.account.top_n_candidates]
                    if self.account.use_sector_filter:
                        top_sectors = redis_client.get('top_sectors')
                        if top_sectors:
                            top_sectors_list = json.loads(top_sectors)
                            top_gaining_sector_names = {s['sector'] for s in top_sectors_list[:self.account.top_n_sectors]}
                            gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]
                    with redis_client.pipeline() as pipe:
                        for gainer in gainer_candidates:
                            pipe.hset(self.gainer_watchlist_key, gainer['symbol'], json.dumps(gainer))
                        pipe.execute()
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in populate_long_watchlist: {e}")
                redis_client.delete(self.gainer_watchlist_key)
                time.sleep(1)

    def check_for_breakouts(self, ticks, instrument_map):
        """Checks for breakout conditions and places trades atomically."""
        for tick in ticks:
            tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
            if not tick_symbol: continue

            trade_lock_key = f"trade_lock:{self.account.id}:{tick_symbol}"
            if redis_client.set(trade_lock_key, "locked", nx=True, ex=10):
                try:
                    today_traded = redis_client.sismember(self.traded_symbols_key, tick_symbol)
                    if today_traded: continue

                    # --- BUY Logic with Atomic Check ---
                    stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
                    if stock_data_raw:
                        stock_to_watch = json.loads(stock_data_raw)
                        if tick['last_price'] >= stock_to_watch['day_high']:
                            if self.atomic_check_and_increment('BUY'):
                                self.place_algo_trade(stock_to_watch, 'BUY')
                                redis_client.hdel(self.gainer_watchlist_key, tick_symbol)

                    # --- SELL Logic with Atomic Check ---
                    stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
                    if stock_data_raw:
                        stock_to_watch = json.loads(stock_data_raw)
                        if tick['last_price'] <= stock_to_watch['day_low']:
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
            result = incr_and_check_script(keys=[trade_count_key, total_trades_key], args=[max_trades, self.account.max_total_trades_per_day])
            return result == 1
        except redis.exceptions.ResponseError as e:
            logger.error(f"ALGO ({self.account.user.username}): Lua script error: {e}")
            return False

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
            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR,
                exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol,
                transaction_type=transaction_type,
                quantity=quantity,
                product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET
            )
            AlgoTrade.objects.create(
                account=self.account,
                symbol=symbol,
                transaction_type=transaction_type,
                entry_price=ltp,
                quantity=quantity,
                entry_order_id=order_id,
                status='PENDING_ENTRY'
            )
            redis_client.sadd(self.traded_symbols_key, stock['symbol'])
            redis_client.expire(self.traded_symbols_key, 86400)
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {stock['symbol']}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")
            # If trade placement fails, we must revert the trade count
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
            if not open_trades: return
            
            exiting_trades = redis_client.smembers(self.exiting_trades_key)

            for trade in open_trades:
                if str(trade.id) in exiting_trades:
                    continue
                stock_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.symbol), None)
                if stock_tick:
                    if trade.transaction_type == 'BUY':
                        trade.high_water_mark = max(trade.high_water_mark or stock_tick['last_price'], stock_tick['last_price'])
                    else:
                        trade.low_water_mark = min(trade.low_water_mark or stock_tick['last_price'], stock_tick['last_price'])
                    trade.save()
                    # Stock-based exit
                    if trade.transaction_type == 'BUY':
                        if stock_tick['last_price'] <= trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100):
                            self.exit_trade(trade)
                        elif stock_tick['last_price'] >= trade.entry_price * (1 + self.account.algotrading_target_percentage / 100):
                            self.exit_trade(trade)
                        elif trade.high_water_mark and stock_tick['last_price'] <= trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100):
                            self.exit_trade(trade)
                    else:
                        if stock_tick['last_price'] >= trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100):
                            self.exit_trade(trade)
                        elif stock_tick['last_price'] <= trade.entry_price * (1 - self.account.algotrading_target_percentage / 100):
                            self.exit_trade(trade)
                        elif trade.low_water_mark and stock_tick['last_price'] >= trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100):
                            self.exit_trade(trade)
                # Index-based exit
                if self.account.use_index_exit and trade.index_symbol:
                    index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
                    if index_tick:
                        if trade.transaction_type == 'BUY':
                            trade.index_high_water_mark = max(trade.index_high_water_mark or index_tick['last_price'], index_tick['last_price'])
                        else:
                            trade.index_low_water_mark = min(trade.index_low_water_mark or index_tick['last_price'], index_tick['last_price'])
                        trade.save()
                        if trade.transaction_type == 'BUY':
                            if index_tick['last_price'] <= trade.entry_price * (1 - self.account.index_stoploss_percentage / 100):
                                self.exit_trade(trade)
                            elif index_tick['last_price'] >= trade.entry_price * (1 + self.account.index_target_percentage / 100):
                                self.exit_trade(trade)
                            elif trade.index_high_water_mark and index_tick['last_price'] <= trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100):
                                self.exit_trade(trade)
                        else:
                            if index_tick['last_price'] >= trade.entry_price * (1 + self.account.index_stoploss_percentage / 100):
                                self.exit_trade(trade)
                            elif index_tick['last_price'] <= trade.entry_price * (1 - self.account.index_target_percentage / 100):
                                self.exit_trade(trade)
                            elif trade.index_low_water_mark and index_tick['last_price'] >= trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100):
                                self.exit_trade(trade)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}")
    
    def exit_trade(self, trade):
        redis_client.sadd(self.exiting_trades_key, trade.id)
        try:
            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR,
                exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=trade.symbol,
                transaction_type=exit_transaction_type,
                quantity=trade.quantity,
                product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET
            )
            trade.status = 'PENDING_EXIT'
            trade.exit_order_id = order_id
            trade.save()
            logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}")
        finally:
            redis_client.srem(self.exiting_trades_key, trade.id)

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
                    trade.save()
                    redis_client.sadd(self.monitored_symbols_key, trade.symbol)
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
                    trade.save()
                    redis_client.srem(self.exiting_trades_key, trade.id)
                    logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol}")
                elif order_history and order_history[-1]['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                    trade.save()
                    logger.info(f"ALGO ({self.account.user.username}): Exit for {trade.symbol} failed")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")

    def run(self):
        """The main run loop for the client thread."""
        if not self.is_running: return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        self.daily_reset()

        watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
        watchlist_thread.start()

        while self.is_running:
            try:
                if is_trading_window_open(self.account):
                    self.reconcile_trades()
                time.sleep(10)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Unhandled error in run loop: {e}")
                time.sleep(30)
        
        logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")

def master_tick_listener():
    """A single, master tick listener that efficiently distributes ticks."""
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
                        relevant_ticks = [tick for tick in ticks if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in all_watched_symbols]
                        if relevant_ticks:
                            for client_data in running_client_threads.values():
                                client = client_data['instance']
                                if is_trading_window_open(client.account):
                                    client.check_for_breakouts(relevant_ticks, instrument_map)
                                    client.monitor_trades(relevant_ticks, instrument_map)
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}")
            time.sleep(1)
        except Exception as e:
            logger.error(f"ALGO: Unexpected error in tick listener: {e}")
            time.sleep(1)

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

        # FIX: Start the master_tick_listener in a standard thread, not with asyncio.run
        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        master_tick_thread.start()

        with ThreadPoolExecutor(max_workers=100) as executor:
            while True:
                self.stdout.write("Checking for active algo clients...")
                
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