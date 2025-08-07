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
from tenacity import retry, stop_after_attempt, wait_exponential

# --- Logger Setup ---
# It's good practice to configure the logger at the top level if not already done in Django settings.
# This ensures logs are captured effectively.
logger = logging.getLogger(__name__)

# --- Redis Client ---
# Initialize the Redis client. Using decode_responses=True is highly recommended
# to avoid manual decoding of every response from Redis. If your get_redis_connection
# function doesn't support this, the manual .decode('utf-8') calls are essential.
redis_client = get_redis_connection() 

# --- Global State Management ---
# These variables manage the state of all running client threads.
# The master_lock ensures that adding/removing clients is a thread-safe operation.
running_client_threads = {}
master_lock = threading.Lock()


def is_trading_window_open(account):
    """
    Checks if the current time is within the user-defined trading window.
    Also checks that the account has valid start/end times.
    """
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    
    # Gracefully handle cases where trading times might be None in the database.
    if not account.trading_start_time or not account.trading_end_time:
        return False
        
    # The core logic: check if current time is between start and end on a weekday.
    return account.trading_start_time <= now.time() <= account.trading_end_time and now.weekday() < 5


class TradingClient:
    """
    Manages all trading logic for a single client account.
    This class enforces trade limits, manages watchlists, places orders,
    and monitors open positions for exit conditions.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock() # Per-client lock for instance-specific operations.
        self.is_running = True
        
        # Define all Redis keys specific to this account instance.
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols:{self.account.id}:{date.today()}"
        
        self.last_reset_date = None

        # --- Initial Sanity Checks ---
        if not redis_client:
            logger.error(f"ALGO ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
        elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
            self.is_running = False

    def daily_reset(self):
        """
        Resets all Redis state for a new trading day using a single, efficient pipeline.
        This runs once per day for each client.
        """
        today = date.today()
        if self.last_reset_date != today:
            logger.info(f"ALGO ({self.account.user.username}): New day detected. Resetting Redis state.")
            try:
                pipe = redis_client.pipeline()
                # Define all keys that need to be cleared for the new day.
                keys_to_delete = [
                    self.gainer_watchlist_key,
                    self.loser_watchlist_key,
                    self.exiting_trades_key,
                    self.monitored_symbols_key,
                    f"trade_count:{self.account.id}:{today}:BUY",
                    f"trade_count:{self.account.id}:{today}:SELL",
                    # Also clear yesterday's traded symbols key.
                    f"traded_symbols:{self.account.id}:{today - timedelta(days=1)}" 
                ]
                pipe.delete(*keys_to_delete)
                pipe.execute()
                self.last_reset_date = today
                logger.info(f"ALGO ({self.account.user.username}): Daily reset complete.")
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_trade_count(self, trade_type):
        """
        Atomically checks if a trade is allowed and increments the count using a Redis Lua script.
        This is the safest way to prevent race conditions on trade limits.
        Returns True if the trade is allowed and count was incremented, False otherwise.
        """
        key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day
        
        # This Lua script ensures the GET and INCR operations are atomic.
        lua_script = """
        local key = KEYS[1]
        local max_trades = tonumber(ARGV[1])
        local count = redis.call('GET', key)
        count = count and tonumber(count) or 0
        if count < max_trades then
            redis.call('INCR', key)
            redis.call('EXPIRE', key, 86400) -- Set expiry for 24 hours
            return 1
        end
        return 0
        """
        try:
            result = redis_client.eval(lua_script, 1, key, max_trades)
            return bool(result)
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
            return False # Fail safely

    def wait_until(self, target_time):
        """
        Pauses execution until a specific time is reached on a trading day.
        """
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            # Stop waiting if it's a weekend.
            if now.weekday() >= 5:
                return False
            # Return True if the target time has passed.
            if now.time() >= target_time:
                return True
            # Sleep to prevent high CPU usage.
            time.sleep(getattr(settings, 'WAIT_CHECK_INTERVAL', 1))
        return False

    def populate_short_watchlist(self):
        """
        Continuously populates the short-sell watchlist based on top losers from Redis.
        Runs in its own thread.
        """
        if not self.wait_until(self.account.short_entry_start_time):
            return

        while self.is_running:
            try:
                # If the trade limit is reached, clear the watchlist and wait.
                if self.get_trade_count('SELL') >= self.account.max_sell_trades_per_day:
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 15))
                    continue

                # Fetch and filter candidates
                top_losers_raw = redis_client.get('top_losers')
                losers_list = json.loads(top_losers_raw) if top_losers_raw else []
                loser_candidates = [l for l in losers_list if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]

                # Apply sector filter if enabled
                if self.account.use_sector_filter:
                    bottom_sectors_raw = redis_client.get('bottom_sectors')
                    bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                    top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                    loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]

                # Update Redis with the new watchlist
                pipe = redis_client.pipeline()
                pipe.delete(self.loser_watchlist_key) # Clear old watchlist first
                if loser_candidates:
                    pipe.hset(self.loser_watchlist_key, mapping={
                        loser['symbol']: json.dumps(loser) for loser in loser_candidates
                    })
                    pipe.expire(self.loser_watchlist_key, 3600) # Expire key after 1 hour
                pipe.execute()
                
                time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 15))
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis error in populate_short_watchlist: {e}")
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}", exc_info=True)
                time.sleep(15)

    def populate_long_watchlist(self):
        """
        Continuously populates the long-buy watchlist based on top gainers from Redis.
        Runs in its own thread.
        """
        if not self.wait_until(self.account.long_entry_start_time):
            return

        while self.is_running:
            try:
                # If the trade limit is reached, clear the watchlist and wait.
                if self.get_trade_count('BUY') >= self.account.max_buy_trades_per_day:
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 15))
                    continue

                # Fetch and filter candidates
                top_gainers_raw = redis_client.get('top_gainers')
                gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                gainer_candidates = [g for g in gainers_list if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]

                # Apply sector filter if enabled
                if self.account.use_sector_filter:
                    top_sectors_raw = redis_client.get('top_sectors')
                    top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                    top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                    gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]

                # Update Redis with the new watchlist
                pipe = redis_client.pipeline()
                pipe.delete(self.gainer_watchlist_key) # Clear old watchlist first
                if gainer_candidates:
                    pipe.hset(self.gainer_watchlist_key, mapping={
                        gainer['symbol']: json.dumps(gainer) for gainer in gainer_candidates
                    })
                    pipe.expire(self.gainer_watchlist_key, 3600) # Expire key after 1 hour
                pipe.execute()

                time.sleep(getattr(settings, 'WATCHLIST_UPDATE_INTERVAL', 15))
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis error in populate_long_watchlist: {e}")
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}", exc_info=True)
                time.sleep(15)

    def get_trade_count(self, trade_type):
        """Gets the current trade count from Redis."""
        try:
            key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
            count = redis_client.get(key)
            return int(count) if count else 0
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO ({self.account.user.username}): Redis error in get_trade_count: {e}")
            return 999 # Return a high number to prevent trading on Redis error

    def check_for_breakouts(self, ticks, instrument_map, today_traded_symbols, trade_counts):
        """
        Checks for breakout conditions based on incoming ticks.
        This is called by the master_tick_listener.
        """
        with self.lock:
            try:
                total_trades = trade_counts.get('BUY', 0) + trade_counts.get('SELL', 0)
                if total_trades >= self.account.max_total_trades_per_day:
                    return

                for tick in ticks:
                    tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
                    if not tick_symbol or tick_symbol in today_traded_symbols:
                        continue

                    # --- Check for Long (BUY) Breakout ---
                    if trade_counts.get('BUY', 0) < self.account.max_buy_trades_per_day:
                        stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] >= stock_to_watch['day_high']:
                                # Atomically check and increment before placing trade
                                if self.check_and_increment_trade_count('BUY'):
                                    self.place_algo_trade(stock_to_watch, 'BUY')
                                    # Remove from watchlist to prevent immediate re-entry
                                    redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                                else:
                                    logger.warning(f"ALGO ({self.account.user.username}): BUY trade limit check failed for {tick_symbol}")

                    # --- Check for Short (SELL) Breakout ---
                    if trade_counts.get('SELL', 0) < self.account.max_sell_trades_per_day:
                        stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            if tick['last_price'] <= stock_to_watch['day_low']:
                                # Atomically check and increment before placing trade
                                if self.check_and_increment_trade_count('SELL'):
                                    self.place_algo_trade(stock_to_watch, 'SELL')
                                    # Remove from watchlist to prevent immediate re-entry
                                    redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                                else:
                                    logger.warning(f"ALGO ({self.account.user.username}): SELL trade limit check failed for {tick_symbol}")

            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis error in check_for_breakouts: {e}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts: {e}", exc_info=True)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2))
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with exponential backoff retry logic."""
        return self.kite.place_order(**kwargs)

    def place_algo_trade(self, stock, transaction_type):
        """
        Places an algo trade order and records it in the database.
        The trade limit has already been checked and incremented atomically.
        """
        try:
            symbol = stock['symbol']
            ltp = stock['ltp']
            quantity = math.floor(self.account.algotrading_capital / ltp)
            
            if quantity == 0:
                logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}. Reverting trade count.")
                # Since the trade can't be placed, we must decrement the count we just incremented.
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
            
            with transaction.atomic():
                AlgoTrade.objects.create(
                    account=self.account, symbol=symbol, transaction_type=transaction_type,
                    entry_price=ltp, quantity=quantity, entry_order_id=order_id,
                    status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry,
                )
            
            redis_client.sadd(self.traded_symbols_key, symbol)
            redis_client.expire(self.traded_symbols_key, 86400) # 24-hour expiry
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}")

        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}", exc_info=True)
            # Revert the trade count if any part of the placement fails.
            redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:{transaction_type}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def get_open_trades_from_db(self):
        """Fetches open trades from the database with retry logic."""
        return AlgoTrade.objects.filter(account=self.account, status='OPEN')

    def monitor_trades(self, ticks, instrument_map):
        """
        Monitors all open trades for this client for exit conditions.
        This is called by the master_tick_listener.
        """
        try:
            open_trades = self.get_open_trades_from_db()
            if not open_trades:
                return

            exiting_trades = {t.decode('utf-8') for t in redis_client.smembers(self.exiting_trades_key)}
            
            for trade in open_trades:
                if str(trade.id) in exiting_trades:
                    continue

                # Check for stock-based exit
                stock_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.symbol), None)
                if stock_tick:
                    self.monitor_stock_exit(trade, stock_tick['last_price'])

                # Check for index-based exit if applicable and not already exiting
                if self.account.use_index_exit and trade.index_symbol and str(trade.id) not in exiting_trades:
                    index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
                    if index_tick:
                        self.monitor_index_exit(trade, index_tick['last_price'])
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

    def monitor_stock_exit(self, trade, stock_ltp):
        """Checks and acts on stock-based exit conditions (target, stop loss, trailing SL)."""
        try:
            should_exit, exit_reason = False, ""
            
            with transaction.atomic():
                # Use select_for_update to lock the row during the transaction
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id, status='OPEN')
                
                # Update high/low water marks
                if trade_to_update.transaction_type == 'BUY':
                    trade_to_update.high_water_mark = max(trade_to_update.high_water_mark or stock_ltp, stock_ltp)
                else: # SELL
                    trade_to_update.low_water_mark = min(trade_to_update.low_water_mark or stock_ltp, stock_ltp)
                trade_to_update.save()
                
                # Refresh the local object to get the latest water mark
                trade.refresh_from_db()

            # Determine if an exit condition is met
            if trade.transaction_type == 'BUY':
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp >= target: should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp <= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp <= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"
            else:  # SELL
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
            # This can happen if another thread/process already exited the trade. It's not an error.
            logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer 'OPEN' for stock exit monitoring.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

    def monitor_index_exit(self, trade, index_ltp):
        """Checks and acts on index-based exit conditions."""
        try:
            should_exit, exit_reason = False, ""
            
            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id, status='OPEN')
                if trade_to_update.transaction_type == 'BUY':
                    trade_to_update.index_high_water_mark = max(trade_to_update.index_high_water_mark or index_ltp, index_ltp)
                else:
                    trade_to_update.index_low_water_mark = min(trade_to_update.index_low_water_mark or index_ltp, index_ltp)
                trade_to_update.save()
                trade.refresh_from_db()

            if trade.transaction_type == 'BUY':
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)
                if index_ltp >= target: should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp <= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp <= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"
            else:  # SELL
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
            logger.warning(f"ALGO ({self.account.user.username}): Trade {trade.id} no longer 'OPEN' for index exit monitoring.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}", exc_info=True)

    def exit_trade(self, trade):
        """
        Places an exit order and uses a Redis lock to prevent duplicate exit orders.
        """
        lock_key = f"exit_lock_{trade.id}"
        # Try to acquire a lock that expires after 60 seconds.
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                # Add to a set of exiting trades to prevent monitoring loops from re-triggering.
                redis_client.sadd(self.exiting_trades_key, trade.id)
                
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )
                
                with transaction.atomic():
                    trade_to_update = AlgoTrade.objects.get(id=trade.id)
                    trade_to_update.status = 'PENDING_EXIT'
                    trade_to_update.exit_order_id = order_id
                    trade_to_update.save()
                
                logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}, Order ID: {order_id}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
                # If placing the order fails, remove the flags to allow another attempt.
                redis_client.srem(self.exiting_trades_key, trade.id)
                redis_client.delete(lock_key)
        else:
            logger.info(f"ALGO ({self.account.user.username}): Exit for trade {trade.id} is already in progress.")

    @transaction.atomic
    def reconcile_trades(self):
        """
        Periodically reconciles PENDING trades with the broker's order book
        to confirm their status (OPEN, FAILED, CLOSED).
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
                        
                        # Add symbols to be monitored by the tick listener
                        pipe = redis_client.pipeline()
                        pipe.sadd(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            pipe.sadd(self.monitored_symbols_key, trade.index_symbol)
                        pipe.execute()
                        logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol} to OPEN")
                        
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'FAILED'
                        trade.save()
                        # Revert trade count as the entry failed.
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
                        
                        # Clean up Redis state for the closed trade
                        pipe = redis_client.pipeline()
                        pipe.srem(self.exiting_trades_key, trade.id)
                        pipe.srem(self.monitored_symbols_key, trade.symbol)
                        if trade.index_symbol:
                            pipe.srem(self.monitored_symbols_key, trade.index_symbol)
                        pipe.delete(f"exit_lock_{trade.id}")
                        pipe.execute()
                        logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol} to CLOSED. PnL: {trade.pnl:.2f}")

                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        # If exit was rejected, move it back to OPEN to be re-evaluated
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                        # Remove the exit flags so monitoring can trigger a new exit
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        redis_client.delete(f"exit_lock_{trade.id}")
                        logger.warning(f"ALGO ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}", exc_info=True)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}", exc_info=True)

    def run(self):
        """
        The main run loop for the client thread. Its primary jobs are now
        to run the daily reset, start the watchlist threads, and periodically reconcile trades.
        The core trading logic is offloaded to the master_tick_listener.
        """
        if not self.is_running:
            return
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        self.daily_reset()

        # Start the watchlist population threads.
        watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
        watchlist_thread.start()

        while self.is_running:
            try:
                if is_trading_window_open(self.account):
                    self.reconcile_trades()
                
                # Reconciliation doesn't need to run in a tight loop.
                time.sleep(getattr(settings, 'RECONCILE_INTERVAL', 15))
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(15)

        logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")

    def update_watchlist(self):
        """Starts the separate threads for populating long and short watchlists."""
        short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
        short_watchlist_thread.start()
        long_watchlist_thread.start()


def master_tick_listener():
    """
    A single, master tick listener that subscribes to Redis ticks, fetches all
    necessary client data in a batch, and distributes relevant ticks to each client instance.
    This is the performance-critical part of the application.
    """
    if not redis_client:
        logger.error("ALGO: Redis client unavailable. Stopping master tick listener.")
        return

    while True:
        try:
            # Use ignore_subscribe_messages to simplify the loop
            pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
            pubsub.subscribe('ticks_channel')
            logger.info("ALGO: Master Tick Listener subscribed to Redis channel.")

            instrument_map_raw = redis_client.get('instrument_map')
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
            if not instrument_map:
                logger.warning("ALGO: Instrument map is empty. Trading logic will not work until it's populated.")
                time.sleep(10)
                continue

            for message in pubsub.listen():
                ticks = json.loads(message['data'])
                
                with master_lock:
                    active_clients = list(running_client_threads.values())
                
                if not active_clients:
                    continue

                pipe = redis_client.pipeline(transaction=False)
                today = date.today()
                
                # 1. Queue commands to fetch all data for all clients in one Redis round-trip.
                for client_data in active_clients:
                    ci = client_data['instance'] # Short alias for client_instance
                    pipe.hkeys(ci.gainer_watchlist_key)
                    pipe.hkeys(ci.loser_watchlist_key)
                    pipe.smembers(ci.monitored_symbols_key)
                    pipe.get(f"trade_count:{ci.account.id}:{today}:BUY")
                    pipe.get(f"trade_count:{ci.account.id}:{today}:SELL")
                    pipe.smembers(ci.traded_symbols_key)

                # 2. Execute the pipeline.
                results = pipe.execute()

                # 3. Process the results for each client.
                for i, client_data in enumerate(active_clients):
                    try:
                        client_instance = client_data['instance']
                        if not is_trading_window_open(client_instance.account):
                            continue

                        # Calculate the starting index for this client's data in the flat `results` list.
                        idx = i * 6

                        # --- FIX: Decode all results from bytes to strings for comparison ---
                        gainer_keys = {s.decode('utf-8') for s in (results[idx] or set())}
                        loser_keys = {s.decode('utf-8') for s in (results[idx + 1] or set())}
                        monitored_symbols = {s.decode('utf-8') for s in (results[idx + 2] or set())}
                        
                        # Combine all symbols this client is interested in.
                        watched_symbols = gainer_keys | loser_keys | monitored_symbols
                        if not watched_symbols:
                            continue

                        # Filter the master tick list down to only ticks relevant to this client.
                        relevant_ticks = [
                            tick for tick in ticks
                            if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in watched_symbols
                        ]

                        if relevant_ticks:
                            # Decode the remaining data for this client.
                            buy_count_raw = results[idx + 3]
                            sell_count_raw = results[idx + 4]
                            traded_symbols_bytes = results[idx + 5] or set()
                            
                            trade_counts = {
                                'BUY': int(buy_count_raw) if buy_count_raw else 0,
                                'SELL': int(sell_count_raw) if sell_count_raw else 0,
                            }
                            today_traded_symbols = {s.decode('utf-8') for s in traded_symbols_bytes}

                            # 4. Trigger this client's logic with the pre-fetched, relevant data.
                            client_instance.check_for_breakouts(relevant_ticks, instrument_map, today_traded_symbols, trade_counts)
                            client_instance.monitor_trades(relevant_ticks, instrument_map)

                    except Exception as e:
                        # Log error for a single client without crashing the whole listener.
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

        # Start the master tick listener in a separate daemon thread.
        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        master_tick_thread.start()

        # Use a ThreadPoolExecutor to manage the lifecycle of client threads.
        with ThreadPoolExecutor(max_workers=100) as executor:
            while True:
                self.stdout.write("Checking for active algo clients...")
                try:
                    with master_lock:
                        # Get all accounts that should be active from the database.
                        active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')
                        active_account_ids = {acc.id for acc in active_accounts}

                        # --- Stop threads for deactivated accounts ---
                        for account_id, client_data in list(running_client_threads.items()):
                            if account_id not in active_account_ids:
                                self.stdout.write(f"Stopping thread for deactivated account {account_id}...")
                                client_data['instance'].is_running = False
                                del running_client_threads[account_id]

                        # --- Start threads for new active accounts ---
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
                                    self.stdout.write(self.style.WARNING(f"Could not start thread for {account.user.username} due to invalid config or Redis issue."))

                    self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
                except Exception as e:
                    logger.error(f"ALGO: Error in main client management loop: {e}", exc_info=True)
                
                # This loop checks for new/deactivated clients periodically.
                time.sleep(getattr(settings, 'CLIENT_CHECK_INTERVAL', 60))

