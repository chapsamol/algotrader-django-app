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
from trading.models import Account, AlgoTrade
from trading.utils import get_redis_connection, get_kite
from django.conf import settings
from django.utils import timezone
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException

# --- Logger Setup ---
logger = logging.getLogger(__name__)

# --- Redis Client ---
redis_client = get_redis_connection()

# --- Global State Management ---
running_client_threads = {}
master_lock = threading.Lock()

# --- NEW: Master function to fetch data once daily ---
def master_daily_setup():
    """
    Runs in a single background thread to fetch and cache NFO instruments
    and the F&O ban list once per day at a scheduled time.
    """
    logger.info("MASTER SETUP: Master daily setup thread started.")
    ist = pytz.timezone('Asia/Kolkata')
    setup_time = dt_time(8, 0) # 8:00 AM IST

    while True:
        try:
            now = datetime.now(ist)
            today_str = now.date().isoformat()
            
            # Wait until 8 AM
            if now.time() < setup_time:
                # Calculate sleep time until 8 AM
                today_8am = ist.localize(datetime.combine(now.date(), setup_time))
                sleep_seconds = (today_8am - now).total_seconds()
                if sleep_seconds > 0:
                    logger.info(f"MASTER SETUP: Sleeping for {sleep_seconds:.0f} seconds until 8:00 AM.")
                    time.sleep(sleep_seconds)
            
            # Check if setup has already run today
            setup_flag_key = f"master_setup_flag:{today_str}"
            if not redis_client.get(setup_flag_key):
                logger.info("MASTER SETUP: Running daily instrument fetch at 8:00 AM.")
                
                # Get a master account to initialize Kite
                master_account = Account.objects.filter(is_master=True).first()
                if not master_account:
                    logger.error("MASTER SETUP: No master account found to perform daily setup. Retrying in 5 minutes.")
                    time.sleep(300)
                    continue
                
                kite = get_kite(master_account)
                if not kite:
                    logger.error("MASTER SETUP: Master account is not connected. Cannot perform daily setup. Retrying in 5 minutes.")
                    time.sleep(300)
                    continue

                # Fetch and cache all required instrument data
                nfo_instruments = kite.instruments("NFO")
                redis_client.set("nfo_instruments", json.dumps(nfo_instruments), ex=86400)
                
                fno_symbols = {inst['name'] for inst in nfo_instruments if inst.get('name')}
                redis_client.sadd("fno_tradable_symbols", *fno_symbols)
                redis_client.expire("fno_tradable_symbols", 86400)

                # banned_queryset = BannedInstrument.objects.filter(banned_date=date.today())
                # banned_symbols = [b.symbol for b in banned_queryset]
                # if banned_symbols:
                #     redis_client.sadd(f"fno_banned_symbols:{today_str}", *banned_symbols)
                #     redis_client.expire(f"fno_banned_symbols:{today_str}", 86400)
                
                # logger.info(f"MASTER SETUP: Cached {len(fno_symbols)} F&O symbols and {len(banned_symbols)} banned instruments.")
                redis_client.set(setup_flag_key, 1, ex=86400) # Set flag to prevent re-running

            # Sleep until the next day
            tomorrow = now.date() + timedelta(days=1)
            tomorrow_8am = ist.localize(datetime.combine(tomorrow, setup_time))
            sleep_duration = (tomorrow_8am - datetime.now(ist)).total_seconds()
            logger.info(f"MASTER SETUP: Daily setup complete. Sleeping for {sleep_duration:.0f} seconds until next 8:00 AM.")
            time.sleep(sleep_duration)

        except Exception as e:
            logger.error(f"MASTER SETUP: Unhandled error in master daily setup thread: {e}", exc_info=True)
            time.sleep(300) # Wait 5 minutes before retrying on error
def is_trading_window_open(account):
    """
    Checks if the current time is within the user-defined trading window.
    """
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)

    if not account.trading_start_time or not account.trading_end_time:
        return False

    return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5


class TradingClient:
    """
    Manages all trading logic for a single client account.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True

        # --- Redis Keys ---
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{date.today()}"
        
        # --- FIX: Key for storing which trade limits have been reached ---
        self.limit_reached_key = f"trade_limit_reached:{self.account.id}:{date.today()}"

        self.last_daily_check = None
        self.open_trades = {}  # Key: trade.id, Value: AlgoTrade object
        self.last_watermark_update_time = time.time()
        self.last_settings_refresh_time = time.time()

        if not redis_client:
            logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
        elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
            self.is_running = False

    def daily_reset(self):
        """
        Resets all Redis state for a new trading day. This is an idempotent
        function that only executes its logic once per day per user.
        """
        today = date.today()
        reset_flag_key = f"daily_reset_flag:{self.account.id}:{today}"

        if redis_client.set(reset_flag_key, 1, nx=True, ex=86400):  # nx=True means "set only if it does not exist"
            logger.info(f"ALGO ({self.account.user.username}): First run of the day. Performing daily reset.")
            try:
                pipe = redis_client.pipeline()
                keys_to_delete = [
                    self.gainer_watchlist_key,
                    self.loser_watchlist_key,
                    self.exiting_trades_key,
                    self.monitored_symbols_key,
                    f"trade_count:{self.account.id}:{today}:BUY",
                    f"trade_count:{self.account.id}:{today}:SELL",
                    # --- FIX: Add the new limit flag key to the daily reset ---
                    self.limit_reached_key, 
                    # Also clear yesterday's keys just in case
                    f"traded_symbols:{self.account.id}:{today - timedelta(days=1)}",
                    f"trade_limit_reached:{self.account.id}:{today - timedelta(days=1)}"
                ]
                pipe.delete(*keys_to_delete)
                pipe.execute()
                logger.info(f"ALGO ({self.account.user.username}): Daily reset complete.")
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")
        else:
            logger.debug(f"ALGO ({self.account.user.username}): Daily reset has already been performed today. Skipping.")
    
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_trade_count(self, trade_type):
        """
        Atomically checks and increments trade count using a Redis Lua script.
        This function is the final gatekeeper before a trade is attempted.
        """
        key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day

        lua_script = """
        local key = KEYS[1]
        local max_trades = tonumber(ARGV[1])
        local count = redis.call('GET', key)
        count = count and tonumber(count) or 0
        if count < max_trades then
            redis.call('INCR', key)
            redis.call('EXPIRE', key, 86400)
            return 1
        end
        return 0
        """
        try:
            result = redis_client.eval(lua_script, 1, key, max_trades)
            return bool(result)
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
            return False

    def wait_until(self, target_time):
        """
        Pauses execution until a specific time is reached on a trading day.
        """
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5: # Is it Saturday or Sunday?
                return False
            if now.time() >= target_time:
                return True
            time.sleep(getattr(settings, 'WAIT_CHECK_INTERVAL', 1))
        return False

    def populate_short_watchlist(self):
        """
        Continuously populates the short-sell watchlist based on top losers from Redis.
        """
        if not self.wait_until(self.account.short_entry_start_time):
            return

        while self.is_running:
            try:
                # --- FIX: Primary check. If limit flag is set, clear watchlist and do nothing else. ---
                limit_flags = redis_client.smembers(self.limit_reached_key)
                if 'SELL' in limit_flags or 'TOTAL' in limit_flags:
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 15))
                    continue

                top_losers_raw = redis_client.get('top_losers')
                losers_list = json.loads(top_losers_raw) if top_losers_raw else []
                
                loser_candidates = [l for l in losers_list if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]

                if self.account.use_sector_filter:
                    bottom_sectors_raw = redis_client.get('bottom_sectors')
                    bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                    top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                    loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]

                pipe = redis_client.pipeline()
                pipe.delete(self.loser_watchlist_key)
                if loser_candidates:
                    pipe.hset(self.loser_watchlist_key, mapping={
                        loser['symbol']: json.dumps(loser) for loser in loser_candidates
                    })
                    pipe.expire(self.loser_watchlist_key, 28800)  # 8-hour expiry
                pipe.execute()
                
                time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.5))
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis error in populate_short_watchlist: {e}")
                time.sleep(5)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}", exc_info=True)
                time.sleep(5)

    def populate_long_watchlist(self):
        """
        Continuously populates the long-buy watchlist based on top gainers from Redis.
        """
        if not self.wait_until(self.account.long_entry_start_time):
            return

        while self.is_running:
            try:
                # --- FIX: Primary check. If limit flag is set, clear watchlist and do nothing else. ---
                limit_flags = redis_client.smembers(self.limit_reached_key)
                if 'BUY' in limit_flags or 'TOTAL' in limit_flags:
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 15))
                    continue

                top_gainers_raw = redis_client.get('top_gainers')
                gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                
                gainer_candidates = [g for g in gainers_list if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]

                if self.account.use_sector_filter:
                    top_sectors_raw = redis_client.get('top_sectors')
                    top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                    top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                    gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]

                pipe = redis_client.pipeline()
                pipe.delete(self.gainer_watchlist_key)
                if gainer_candidates:
                    pipe.hset(self.gainer_watchlist_key, mapping={
                        gainer['symbol']: json.dumps(gainer) for gainer in gainer_candidates
                    })
                    pipe.expire(self.gainer_watchlist_key, 28800)  # 8-hour expiry
                pipe.execute()

                time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 0.5))
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis error in populate_long_watchlist: {e}")
                time.sleep(5)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}", exc_info=True)
                time.sleep(5)

    def get_trade_count(self, trade_type):
        """Gets the current trade count from Redis."""
        try:
            key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
            count = redis_client.get(key)
            return int(count) if count else 0
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO ({self.account.user.username}): Redis error in get_trade_count: {e}")
            return 999 # Return a high number to be safe

    def check_for_breakouts(self, ticks, instrument_map, circuit_limits, today_traded_symbols, limit_flags):
        """
        Checks for breakout conditions, now governed by the limit_flags.
        This is the final checkpoint before a trade order is placed.
        """
        with self.lock:
            try:
                # --- FIX: The primary check is now against the flags. This is the hard stop for new trades. ---
                if 'TOTAL' in limit_flags:
                    return

                for tick in ticks:
                    tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
                    if not tick_symbol or tick_symbol in today_traded_symbols:
                        continue

                    # --- BUY LOGIC ---
                    if 'BUY' not in limit_flags:
                        stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] >= stock_to_watch['day_high']:
                                limits = circuit_limits.get(tick_symbol)
                                if limits and tick['last_price'] >= limits.get('upper', float('inf')):
                                    logger.warning(f"ALGO ({self.account.user.username}): BUY for {tick_symbol} blocked. Stock at upper circuit.")
                                    continue

                                # Final atomic check
                                if self.check_and_increment_trade_count('BUY'):
                                    self.place_algo_trade(stock_to_watch, 'BUY')
                                    redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                                    
                                    # --- FIX: After successful trade, check if TOTAL limit is now hit ---
                                    buy_count = self.get_trade_count('BUY')
                                    sell_count = self.get_trade_count('SELL')
                                    if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
                                        redis_client.sadd(self.limit_reached_key, 'TOTAL')
                                        logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit of {self.account.max_total_trades_per_day} reached. Halting all new trades for today.")
                                else:
                                    # --- FIX: If atomic check fails, the limit is hit. Set the flag immediately. ---
                                    logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit of {self.account.max_buy_trades_per_day} reached. Halting new BUY trades.")
                                    redis_client.sadd(self.limit_reached_key, 'BUY')

                    # --- SELL LOGIC ---
                    if 'SELL' not in limit_flags:
                        stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] <= stock_to_watch['day_low']:
                                limits = circuit_limits.get(tick_symbol)
                                if limits and tick['last_price'] <= limits.get('lower', -float('inf')):
                                    logger.warning(f"ALGO ({self.account.user.username}): SELL for {tick_symbol} blocked. Stock at lower circuit.")
                                    continue

                                # Final atomic check
                                if self.check_and_increment_trade_count('SELL'):
                                    self.place_algo_trade(stock_to_watch, 'SELL')
                                    redis_client.hdel(self.loser_watchlist_key, tick_symbol)

                                    # --- FIX: After successful trade, check if TOTAL limit is now hit ---
                                    buy_count = self.get_trade_count('BUY')
                                    sell_count = self.get_trade_count('SELL')
                                    if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
                                        redis_client.sadd(self.limit_reached_key, 'TOTAL')
                                        logger.warning(f"ALGO ({self.account.user.username}): TOTAL trade limit of {self.account.max_total_trades_per_day} reached. Halting all new trades for today.")
                                else:
                                    # --- FIX: If atomic check fails, the limit is hit. Set the flag immediately. ---
                                    logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit of {self.account.max_sell_trades_per_day} reached. Halting new SELL trades.")
                                    redis_client.sadd(self.limit_reached_key, 'SELL')

            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis error in check_for_breakouts: {e}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)

    @retry(
        stop=stop_after_attempt(3), 
        wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
        retry=retry_if_not_exception_type(TokenException)
    )
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with retry logic."""
        return self.kite.place_order(**kwargs)

    def place_algo_trade(self, stock, transaction_type):
        """
        Places an algo trade order and records it in the database.
        """
        try:
            symbol = stock['symbol']
            ltp = stock['ltp']
            quantity = math.floor(self.account.algotrading_capital / ltp)
            
            if quantity == 0:
                logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}. Reverting trade count.")
                redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")
                return

            index_symbol, index_at_entry = None, None
            if self.account.use_index_exit:
                index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                if index_symbol:
                    try:
                        full_index_symbol = f"NSE:{index_symbol}" if not index_symbol.startswith("NSE:") else index_symbol
                        quote = self.kite.quote(full_index_symbol)
                        index_at_entry = quote[full_index_symbol]['last_price']
                    except TokenException:
                        raise
                    except Exception as e:
                        logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Error: {e}")
                        index_symbol, index_at_entry = None, None
                else:
                    logger.warning(f"ALGO ({self.account.user.username}): No index mapping for {symbol}.")

            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            
            with transaction.atomic():
                AlgoTrade.objects.create(
                    account=self.account, symbol=symbol, transaction_type=transaction_type,
                    entry_price=ltp, quantity=quantity, entry_order_id=order_id,
                    status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry,
                )
            
            redis_client.sadd(self.traded_symbols_key, symbol)
            redis_client.expire(self.traded_symbols_key, 86400)
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

        except TokenException as e:
            logger.error(f"ALGO ({self.account.user.username}): TokenException for {stock['symbol']}: {e}. User's token is likely expired.")
            logger.warning(f"ALGO ({self.account.user.username}): Deactivating trading for this user for the rest of the day.")
            self.is_running = False
            redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")
        
        except GeneralException as e:
            logger.warning(f"ALGO ({self.account.user.username}): Order for {stock['symbol']} failed due to: {e}")
            redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}", exc_info=True)
            redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")

    def monitor_trades(self, ticks, instrument_map):
        """
        Monitors all open trades from the in-memory cache for exit conditions.
        This function is NOT affected by the trade limit flags.
        """
        try:
            if not self.open_trades:
                return

            open_trades_list = list(self.open_trades.values())
            exiting_trades = redis_client.smembers(self.exiting_trades_key)
            
            for trade in open_trades_list:
                if str(trade.id) in exiting_trades:
                    continue

                stock_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.symbol), None)
                if stock_tick:
                    self.monitor_stock_exit(trade, stock_tick['last_price'])

                if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trades:
                    index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
                    if index_tick:
                        self.monitor_index_exit(trade, index_tick['last_price'])
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)


    def monitor_stock_exit(self, trade, stock_ltp):
        """
        Checks exit conditions and updates the in-memory trade object.
        """
        try:
            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
            else:
                trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)

            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp >= target: should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp <= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp <= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"
            else: # SELL trade
                target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp <= target: should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp >= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp >= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"

            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
                
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

    def monitor_index_exit(self, trade, index_ltp):
        """Checks index-based exit conditions and updates the in-memory trade object."""
        try:
            if trade.transaction_type == 'BUY':
                trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
            else:
                trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)

            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)
                if index_ltp >= target: should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp <= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp <= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"
            else: # SELL trade
                target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
                if index_ltp <= target: should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp >= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp >= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"

            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)

    def exit_trade(self, trade):
        """
        Places an exit order, handling potential DB failures gracefully.
        """
        lock_key = f"exit_lock_{trade.id}"
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                trade_to_update = None
                try:
                    # Verify the trade exists in the DB before placing an order.
                    trade_to_update = AlgoTrade.objects.get(id=trade.id)
                except AlgoTrade.DoesNotExist:
                    # This is a permanent error: the trade was likely deleted manually.
                    logger.error(f"ALGO ({self.account.user.username}): Trade ID {trade.id} ({trade.symbol}) exists in memory but not in DB. Removing ghost trade.")
                    self.open_trades.pop(trade.id, None)
                    redis_client.delete(lock_key)
                    return # Stop execution for this ghost trade
                except OperationalError as e:
                    # This is a temporary DB error (e.g., connection timeout).
                    logger.warning(f"ALGO ({self.account.user.username}): Temporary DB error checking trade {trade.id}: {e}. Will retry on next tick.")
                    redis_client.delete(lock_key) # Release lock to allow retry
                    return # Stop execution, but KEEP the trade in memory to retry.

                # If we get here, the trade exists in the DB. Proceed to exit.
                redis_client.sadd(self.exiting_trades_key, trade.id)
                
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )
                
                with transaction.atomic():
                    trade_to_update.status = 'PENDING_EXIT'
                    trade_to_update.exit_order_id = order_id
                    trade_to_update.save()
                
                logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}, Order ID: {order_id}")

            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
                redis_client.srem(self.exiting_trades_key, trade.id)
                redis_client.delete(lock_key)
        else:
            logger.info(f"ALGO ({self.account.user.username}): Exit for trade {trade.id} is already in progress.")

    @transaction.atomic
    def reconcile_trades(self):
        """
        Periodically reconciles PENDING trades and syncs the in-memory cache.
        """
        if not self.kite:
            return
        try:
            # --- Reconcile PENDING_ENTRY trades ---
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
                        
                        self.open_trades[trade.id] = trade
                        
                        pipe = redis_client.pipeline()
                        pipe.sadd(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            pipe.sadd(self.monitored_symbols_key, trade.index_symbol)
                        pipe.execute()
                        logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol} to OPEN")
                        
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'FAILED'
                        trade.save()
                        redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{trade.transaction_type}")
                        logger.warning(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} FAILED. Trade count reverted.")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}", exc_info=True)

            # --- Reconcile PENDING_EXIT trades ---
            pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
            for trade in pending_exits:
                try:
                    order_history = self.kite.order_history(trade.exit_order_id)
                    if not order_history: continue

                    last_order = order_history[-1]
                    if last_order['status'] == 'COMPLETE':
                        trade.status = 'CLOSED'
                        trade.exit_price = last_order['average_price']
                        trade.exit_time = timezone.now()
                        trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                        trade.save()
                        
                        self.open_trades.pop(trade.id, None)
                        
                        pipe = redis_client.pipeline()
                        pipe.srem(self.exiting_trades_key, trade.id)
                        pipe.srem(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            pipe.srem(self.monitored_symbols_key, trade.index_symbol)
                        pipe.delete(f"exit_lock_{trade.id}")
                        pipe.execute()
                        logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol} to CLOSED. PnL: {trade.pnl:.2f}")

                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                        
                        self.open_trades[trade.id] = trade

                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.delete(f"exit_lock_{trade.id}")
                        logger.warning(f"ALGO ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}", exc_info=True)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}", exc_info=True)

    def _batch_update_watermarks(self):
        """
        Efficiently saves all watermark updates to the database in a single batch.
        """
        trades_to_update = list(self.open_trades.values())
        if trades_to_update:
            try:
                AlgoTrade.objects.bulk_update(
                    trades_to_update, 
                    ['high_water_mark', 'low_water_mark', 'index_high_water_mark', 'index_low_water_mark']
                )
                logger.debug(f"ALGO ({self.account.user.username}): Batch updated watermarks for {len(trades_to_update)} trades.")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error during batch watermark update: {e}", exc_info=True)

    def run(self):
        """
        The main run loop for the client thread.
        """
        if not self.is_running:
            return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        
        watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
        watchlist_thread.start()

        while self.is_running:
            try:
                now_ts = time.time()
                self.daily_reset()

                if now_ts - self.last_settings_refresh_time > 60: # Refresh every 60 seconds
                    try:
                        self.account.refresh_from_db()
                        self.last_settings_refresh_time = now_ts
                        logger.info(f"ALGO ({self.account.user.username}): Refreshed account settings from DB.")
                    except Account.DoesNotExist:
                        logger.error(f"ALGO ({self.account.user.username}): Account no longer exists. Stopping thread.")
                        self.is_running = False
                        continue

                if is_trading_window_open(self.account):
                    self.reconcile_trades()

                    if now_ts - self.last_watermark_update_time > 3:
                        self._batch_update_watermarks()
                        self.last_watermark_update_time = now_ts
                
                time.sleep(getattr(settings, 'RECONCILE_INTERVAL', 5))
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(5)

        logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")


    def update_watchlist(self):
        """Starts the separate threads for populating long and short watchlists."""
        short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
        short_watchlist_thread.start()
        long_watchlist_thread.start()


def master_tick_listener():
    """
    A single, master tick listener that distributes ticks to clients.
    """
    if not redis_client:
        logger.error("ALGO: Redis client unavailable. Stopping master tick listener.")
        return

    while True:
        try:
            pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
            pubsub.subscribe('ticks_channel')
            logger.info("ALGO: Master Tick Listener subscribed to Redis channel.")

            instrument_map_raw = redis_client.get('instrument_map')
            circuit_limits_raw = redis_client.get('circuit_limits')
            
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
            circuit_limits = json.loads(circuit_limits_raw) if circuit_limits_raw else {}

            if not instrument_map or not circuit_limits:
                logger.warning("ALGO: Instrument map or circuit limits are empty. Trading logic may not work.")
                time.sleep(10)
                continue

            for message in pubsub.listen():
                ticks = json.loads(message['data'])
                
                with master_lock:
                    active_clients = list(running_client_threads.values())
                
                if not active_clients:
                    continue

                pipe = redis_client.pipeline(transaction=False)
                
                for client_data in active_clients:
                    ci = client_data['instance']
                    pipe.hkeys(ci.gainer_watchlist_key)
                    pipe.hkeys(ci.loser_watchlist_key)
                    pipe.smembers(ci.monitored_symbols_key)
                    pipe.smembers(ci.traded_symbols_key)
                    # --- FIX: Fetch the limit flags for each client ---
                    pipe.smembers(ci.limit_reached_key)

                results = pipe.execute()

                for i, client_data in enumerate(active_clients):
                    try:
                        client_instance = client_data['instance']
                        if not is_trading_window_open(client_instance.account):
                            continue

                        # --- FIX: Unpack the pipelined results correctly ---
                        idx = i * 5
                        gainer_keys = set(results[idx] or [])
                        loser_keys = set(results[idx + 1] or [])
                        monitored_symbols = set(results[idx + 2] or [])
                        today_traded_symbols = set(results[idx + 3] or [])
                        limit_flags = set(results[idx + 4] or [])

                        watched_symbols = gainer_keys | loser_keys | monitored_symbols
                        if not watched_symbols:
                            continue

                        relevant_ticks = [
                            tick for tick in ticks
                            if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in watched_symbols
                        ]

                        if relevant_ticks:
                            # Breakout checks are now self-contained and use the limit_flags
                            client_instance.check_for_breakouts(
                                relevant_ticks, 
                                instrument_map, 
                                circuit_limits, 
                                today_traded_symbols, 
                                limit_flags
                            )
                            # Exit monitoring is separate and unaffected by limits
                            client_instance.monitor_trades(relevant_ticks, instrument_map)

                    except Exception as e:
                        logger.error(f"ALGO: Error processing ticks for user {client_data['instance'].account.user.username}: {e}", exc_info=True)

        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"ALGO: An unexpected error occurred in tick listener: {e}. Restarting...", exc_info=True)
            time.sleep(5)

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        master_tick_thread.start()

        with ThreadPoolExecutor(max_workers=100) as executor:
            while True:
                self.stdout.write("Checking for active algo clients...")
                try:
                    with master_lock:
                        active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
                        active_account_ids = {acc.id for acc in active_accounts}

                        # Stop threads for deactivated accounts
                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids:
                                self.stdout.write(f"Stopping thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_client_threads[account_id]

                        # Start threads for new accounts
                        for account in active_accounts:
                            if account.id not in running_client_threads:
                                self.stdout.write(f"Submitting new thread for account {account.id} ({account.user.username})...")
                                client_instance = TradingClient(account)
                                if client_instance.is_running:
                                    future = executor.submit(client_instance.run)
                                    running_client_threads[account.id] = {
                                        'future': future,
                                        'instance': client_instance
                                    }
                                else:
                                    self.stdout.write(self.style.WARNING(f"Could not start thread for {account.user.username} due to invalid config."))

                    self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
                except Exception as e:
                    logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
                time.sleep(getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))
