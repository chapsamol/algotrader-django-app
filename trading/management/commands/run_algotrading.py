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
from tenacity import retry, stop_after_attempt, wait_exponential,retry_if_exception_type
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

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
    """
    An object to manage the trading logic for a single client account.
    """
    def __init__(self, account):
        logger.info(f"ALGO ({account.user.username}): Initializing TradingClient for account {account.id}")
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.gainer_watchlist_key = f"watchlist:gainer:{self.account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{self.account.id}"
        self.last_reset_date = None
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        self.circuit_limits = {}
        try:
            limits_raw = redis_client.get('circuit_limits')
            if limits_raw:
                self.circuit_limits = json.loads(limits_raw)
                logger.info(f"ALGO ({self.account.user.username}): Loaded circuit limits from Redis: {len(self.circuit_limits)} symbols")
            else:
                logger.warning(f"ALGO ({self.account.user.username}): No circuit limits found in Redis")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Could not load circuit limits from Redis: {e}")
        if not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"ALGO ({self.account.user.username}): Invalid account configuration. Missing capital or trade limits. Capital: {self.account.algotrading_capital}, Max trades: {self.account.max_total_trades_per_day}")
            self.is_running = False
        logger.info(f"ALGO ({self.account.user.username}): TradingClient initialized. is_running: {self.is_running}, gainer_key: {self.gainer_watchlist_key}, loser_key: {self.loser_watchlist_key}")

    def daily_reset(self):
        """Resets watchlists and trade counts for a new trading day."""
        logger.info(f"ALGO ({self.account.user.username}): Entering daily_reset")
        today = date.today()
        if self.last_reset_date != today:
            logger.info(f"ALGO ({self.account.user.username}): New day detected. Resetting state for {today}")
            try:
                redis_client.delete(self.gainer_watchlist_key, self.loser_watchlist_key, self.exiting_trades_key)
                redis_client.delete(f"trade_count:{self.account.id}:{today}:BUY", f"trade_count:{self.account.id}:{today}:SELL")
                logger.info(f"ALGO ({self.account.user.username}): Deleted Redis keys: {self.gainer_watchlist_key}, {self.loser_watchlist_key}, {self.exiting_trades_key}, trade_count:{self.account.id}:{today}:BUY, trade_count:{self.account.id}:{today}:SELL")
                self.last_reset_date = today
            except redis.exceptions.ConnectionError as e:
                logger.error(f"ALGO ({self.account.user.username}): Redis connection error during daily reset: {e}")
        logger.info(f"ALGO ({self.account.user.username}): Exiting daily_reset. last_reset_date: {self.last_reset_date}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    def get_trade_count(self, trade_type):
        """Gets the current trade count for a specific type from Redis."""
        logger.info(f"ALGO ({self.account.user.username}): Entering get_trade_count for type {trade_type}")
        key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
        count = redis_client.get(key)
        count_value = int(count) if count else 0
        logger.info(f"ALGO ({self.account.user.username}): Retrieved trade count for {trade_type} from {key}: {count_value}")
        return count_value

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    def increment_trade_count(self, trade_type):
        """Atomically increments the trade count in Redis."""
        logger.info(f"ALGO ({self.account.user.username}): Entering increment_trade_count for type {trade_type}")
        key = f"trade_count:{self.account.id}:{date.today()}:{trade_type}"
        count = redis_client.incr(key)
        redis_client.expire(key, 86400)
        logger.info(f"ALGO ({self.account.user.username}): Incremented trade count for {key} to {count}, set expiry to 86400s")
        return count

    def wait_until(self, target_time):
        """Waits until the specified time in IST, respecting weekends."""
        logger.info(f"ALGO ({self.account.user.username}): Entering wait_until. Target time: {target_time}")
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5:
                logger.info(f"ALGO ({self.account.user.username}): Weekend detected (weekday: {now.weekday()}). Returning False")
                return False
            if now.time() >= target_time:
                logger.info(f"ALGO ({self.account.user.username}): Target time {target_time} reached. Current time: {now.time()}. Returning True")
                return True
            logger.debug(f"ALGO ({self.account.user.username}): Waiting. Current time: {now.time()}, Target: {target_time}")
            time.sleep(0.1)
        logger.info(f"ALGO ({self.account.user.username}): Exiting wait_until due to is_running=False")
        return False

    def update_watchlist(self):
        """Starts the separate threads for populating long and short watchlists."""
        logger.info(f"ALGO ({self.account.user.username}): Entering update_watchlist")
        self.daily_reset()
        short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
        logger.info(f"ALGO ({self.account.user.username}): Starting watchlist threads: short_watchlist_thread, long_watchlist_thread")
        short_watchlist_thread.start()
        long_watchlist_thread.start()
        logger.info(f"ALGO ({self.account.user.username}): Exiting update_watchlist. Threads started")

    def populate_short_watchlist(self):
        logger.info(f"ALGO ({self.account.user.username}): Entering populate_short_watchlist")
        if not self.wait_until(self.account.short_entry_start_time):
            logger.info(f"ALGO ({self.account.user.username}): Exiting populate_short_watchlist due to wait_until failure")
            return
        
        while self.is_running:
            try:
                logger.info(f"ALGO ({self.account.user.username}): Checking SELL trade count")
                if self.get_trade_count('SELL') >= self.account.max_sell_trades_per_day:
                    logger.warning(f"ALGO ({self.account.user.username}): Max SELL trades reached: {self.account.max_sell_trades_per_day}. Clearing {self.loser_watchlist_key}")
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(60)
                    continue

                logger.info(f"ALGO ({self.account.user.username}): Fetching top_losers from Redis")
                top_losers_raw = redis_client.get('top_losers')
                losers_list = json.loads(top_losers_raw) if top_losers_raw else []
                logger.info(f"ALGO ({self.account.user.username}): Retrieved {len(losers_list)} losers from Redis")
                
                loser_candidates = [l for l in losers_list if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]
                logger.info(f"ALGO ({self.account.user.username}): Filtered {len(loser_candidates)} loser candidates with change > {self.account.loser_change_threshold}, limited to {self.account.top_n_candidates}")
                
                if self.account.use_sector_filter:
                    logger.info(f"ALGO ({self.account.user.username}): Applying sector filter")
                    bottom_sectors_raw = redis_client.get('bottom_sectors')
                    bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                    top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                    logger.info(f"ALGO ({self.account.user.username}): Top {self.account.top_n_sectors} falling sectors: {top_falling_sector_names}")
                    loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]
                    logger.info(f"ALGO ({self.account.user.username}): After sector filter, {len(loser_candidates)} loser candidates remain")

                for loser in loser_candidates:
                    redis_client.hset(self.loser_watchlist_key, loser['symbol'], json.dumps(loser))
                    logger.info(f"ALGO ({self.account.user.username}): Added {loser['symbol']} to {self.loser_watchlist_key}")
                logger.info(f"ALGO ({self.account.user.username}): Sleeping for 15s in populate_short_watchlist")
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}")
                time.sleep(30)

    def populate_long_watchlist(self):
        logger.info(f"ALGO ({self.account.user.username}): Entering populate_long_watchlist")
        if not self.wait_until(self.account.long_entry_start_time):
            logger.info(f"ALGO ({self.account.user.username}): Exiting populate_long_watchlist due to wait_until failure")
            return

        while self.is_running:
            try:
                logger.info(f"ALGO ({self.account.user.username}): Checking BUY trade count")
                if self.get_trade_count('BUY') >= self.account.max_buy_trades_per_day:
                    logger.warning(f"ALGO ({self.account.user.username}): Max BUY trades reached: {self.account.max_buy_trades_per_day}. Clearing {self.gainer_watchlist_key}")
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(60)
                    continue

                logger.info(f"ALGO ({self.account.user.username}): Fetching top_gainers from Redis")
                top_gainers_raw = redis_client.get('top_gainers')
                gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                logger.info(f"ALGO ({self.account.user.username}): Retrieved {len(gainers_list)} gainers from Redis")
                gainer_candidates = [g for g in gainers_list if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]
                logger.info(f"ALGO ({self.account.user.username}): Filtered {len(gainer_candidates)} gainer candidates with change < {self.account.gainer_change_threshold}, limited to {self.account.top_n_candidates}")

                if self.account.use_sector_filter:
                    logger.info(f"ALGO ({self.account.user.username}): Applying sector filter")
                    top_sectors_raw = redis_client.get('top_sectors')
                    top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                    top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                    logger.info(f"ALGO ({self.account.user.username}): Top {self.account.top_n_sectors} gaining sectors: {top_gaining_sector_names}")
                    gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]
                    logger.info(f"ALGO ({self.account.user.username}): After sector filter, {len(gainer_candidates)} gainer candidates remain")

                for gainer in gainer_candidates:
                    redis_client.hset(self.gainer_watchlist_key, gainer['symbol'], json.dumps(gainer))
                    logger.info(f"ALGO ({self.account.user.username}): Added {gainer['symbol']} to {self.gainer_watchlist_key}")
                logger.info(f"ALGO ({self.account.user.username}): Sleeping for 15s in populate_long_watchlist")
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}")
                time.sleep(30)

    def check_for_breakouts(self, ticks, instrument_map):
        """Checks for breakout conditions and places trades atomically."""
        logger.info(f"ALGO ({self.account.user.username}): Entering check_for_breakouts with {len(ticks)} ticks")
        for tick in ticks:
            tick_symbol = instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol')
            logger.info(f"ALGO ({self.account.user.username}): Processing tick for symbol {tick_symbol}, last_price: {tick.get('last_price')}")
            if not tick_symbol:
                logger.warning(f"ALGO ({self.account.user.username}): No symbol found for instrument_token {tick.get('instrument_token')}")
                continue

            trade_lock_key = f"trade_lock:{self.account.id}:{tick_symbol}"
            if redis_client.set(trade_lock_key, "locked", nx=True, ex=10):
                logger.info(f"ALGO ({self.account.user.username}): Acquired trade lock for {tick_symbol}: {trade_lock_key}")
                try:
                    buy_trades_placed = self.get_trade_count('BUY')
                    sell_trades_placed = self.get_trade_count('SELL')
                    total_trades = buy_trades_placed + sell_trades_placed
                    logger.info(f"ALGO ({self.account.user.username}): Trade counts - BUY: {buy_trades_placed}, SELL: {sell_trades_placed}, Total: {total_trades}, Max allowed: {self.account.max_total_trades_per_day}")

                    if total_trades >= self.account.max_total_trades_per_day:
                        logger.warning(f"ALGO ({self.account.user.username}): Max total trades reached: {total_trades}. Skipping further checks")
                        return

                    today_traded_symbols = set(AlgoTrade.objects.filter(account=self.account, entry_time__date=date.today()).values_list('symbol', flat=True))
                    logger.info(f"ALGO ({self.account.user.username}): Today’s traded symbols: {today_traded_symbols}")
                    if tick_symbol in today_traded_symbols:
                        logger.info(f"ALGO ({self.account.user.username}): {tick_symbol} already traded today. Skipping")
                        continue

                    if buy_trades_placed < self.account.max_buy_trades_per_day:
                        stock_data_raw = redis_client.hget(self.gainer_watchlist_key, tick_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): Checking gainer watchlist for {tick_symbol}. Found: {stock_data_raw is not None}")
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            logger.info(f"ALGO ({self.account.user.username}): Gainer data for {tick_symbol}: {stock_to_watch}")
                            if tick['last_price'] >= stock_to_watch['day_high']:
                                # limits = self.circuit_limits.get(tick_symbol)
                                # logger.info(f"ALGO ({self.account.user.username}): Circuit limits for {tick_symbol}: {limits}")
                                # if limits and tick['last_price'] >= limits['upper']:
                                #     logger.warning(f"ALGO ({self.account.user.username}): SKIPPING BUY for {tick_symbol} - At upper circuit limit. Last price: {tick['last_price']}, Upper limit: {limits['upper']}")
                                #     redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                                #     continue
                                if self.increment_trade_count('BUY') <= self.account.max_buy_trades_per_day:
                                    logger.info(f"ALGO ({self.account.user.username}): Placing BUY trade for {tick_symbol}")
                                    self.place_algo_trade(stock_to_watch, 'BUY')
                                    redis_client.hdel(self.gainer_watchlist_key, tick_symbol)
                                    logger.info(f"ALGO ({self.account.user.username}): Removed {tick_symbol} from {self.gainer_watchlist_key}")
                                else:
                                    redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:BUY")
                                    logger.warning(f"ALGO ({self.account.user.username}): Reverted BUY trade count for {tick_symbol} due to exceeding max_buy_trades_per_day")

                    if sell_trades_placed < self.account.max_sell_trades_per_day:
                        stock_data_raw = redis_client.hget(self.loser_watchlist_key, tick_symbol)
                        logger.info(f"ALGO ({self.account.user.username}): Checking loser watchlist for {tick_symbol}. Found: {stock_data_raw is not None}")
                        if stock_data_raw:
                            stock_to_watch = json.loads(stock_data_raw)
                            logger.info(f"ALGO ({self.account.user.username}): Loser data for {tick_symbol}: {stock_to_watch}")
                            if tick['last_price'] <= stock_to_watch['day_low']:
                                # limits = self.circuit_limits.get(tick_symbol)
                                # logger.info(f"ALGO ({self.account.user.username}): Circuit limits for {tick_symbol}: {limits}")
                                # if limits and tick['last_price'] <= limits['lower']:
                                #     logger.warning(f"ALGO ({self.account.user.username}): SKIPPING SELL for {tick_symbol} - At lower circuit limit. Last price: {tick['last_price']}, Lower limit: {limits['lower']}")
                                #     redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                                #     continue
                                if self.increment_trade_count('SELL') <= self.account.max_sell_trades_per_day:
                                    logger.info(f"ALGO ({self.account.user.username}): Placing SELL trade for {tick_symbol}")
                                    self.place_algo_trade(stock_to_watch, 'SELL')
                                    redis_client.hdel(self.loser_watchlist_key, tick_symbol)
                                    logger.info(f"ALGO ({self.account.user.username}): Removed {tick_symbol} from {self.loser_watchlist_key}")
                                else:
                                    redis_client.decr(f"trade_count:{self.account.id}:{date.today()}:SELL")
                                    logger.warning(f"ALGO ({self.account.user.username}): Reverted SELL trade count for {tick_symbol} due to exceeding max_sell_trades_per_day")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Error in check_for_breakouts for {tick_symbol}: {e}")
                finally:
                    redis_client.delete(trade_lock_key)
                    logger.info(f"ALGO ({self.account.user.username}): Released trade lock for {tick_symbol}: {trade_lock_key}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10), reraise=True)
    def place_order_with_retry(self, **kwargs):
        """Places an order with retry logic."""
        logger.info(f"ALGO ({self.account.user.username}): Entering place_order_with_retry with kwargs: {kwargs}")
        order_id = self.kite.place_order(**kwargs)
        logger.info(f"ALGO ({self.account.user.username}): Order placed successfully. Order ID: {order_id}")
        return order_id

    def place_algo_trade(self, stock, transaction_type):
        """Places an algo trade with retry logic and index-based exits."""
        logger.info(f"ALGO ({self.account.user.username}): Entering place_algo_trade for {stock['symbol']} ({transaction_type})")
        try:
            symbol = stock['symbol']
            ltp = stock['ltp']
            quantity = math.floor(self.account.algotrading_capital / ltp)
            logger.info(f"ALGO ({self.account.user.username}): Calculated quantity for {symbol}: {quantity}, Capital: {self.account.algotrading_capital}, LTP: {ltp}")
            if quantity == 0:
                logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}")
                return

            index_symbol, index_at_entry = None, None
            if self.account.use_index_exit:
                index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
                logger.info(f"ALGO ({self.account.user.username}): Index mapping for {symbol}: {index_symbol}")
                if index_symbol:
                    try:
                        full_index_symbol = f"NSE:{index_symbol}" if not index_symbol.startswith("NSE:") else index_symbol
                        logger.info(f"ALGO ({self.account.user.username}): Fetching quote for index {full_index_symbol}")
                        quote = self.kite.quote(full_index_symbol)
                        index_at_entry = quote[full_index_symbol]['last_price']
                        logger.info(f"ALGO ({self.account.user.username}): Index price for {full_index_symbol}: {index_at_entry}")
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
            logger.info(f"ALGO ({self.account.user.username}): Creating AlgoTrade for {symbol}, Type: {transaction_type}, Quantity: {quantity}, Order ID: {order_id}")
            AlgoTrade.objects.create(
                account=self.account, symbol=symbol, transaction_type=transaction_type,
                entry_price=ltp, quantity=quantity, entry_order_id=order_id,
                status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry,
            )
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def get_open_trades_from_db(self):
        """Fetches open trades from the database with retry logic."""
        logger.info(f"ALGO ({self.account.user.username}): Entering get_open_trades_from_db")
        open_trades = AlgoTrade.objects.filter(account=self.account, status='OPEN')
        logger.info(f"ALGO ({self.account.user.username}): Retrieved {open_trades.count()} open trades")
        return open_trades

    def monitor_trades(self, ticks, instrument_map):
        """
        Monitors open trades for exit conditions, checking both stock and index
        prices simultaneously if required.
        """
        logger.info(f"ALGO ({self.account.user.username}): Entering monitor_trades with {len(ticks)} ticks")
        try:
            open_trades = self.get_open_trades_from_db()
            if not open_trades:
                logger.info(f"ALGO ({self.account.user.username}): No open trades to monitor")
                return
            
            exiting_trades = redis_client.smembers(self.exiting_trades_key)
            logger.info(f"ALGO ({self.account.user.username}): Exiting trades: {exiting_trades}")

            for trade in open_trades:
                if str(trade.id) in exiting_trades:
                    logger.info(f"ALGO ({self.account.user.username}): Skipping trade {trade.id} for {trade.symbol} (already exiting)")
                    continue

                stock_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.symbol), None)
                if stock_tick:
                    logger.info(f"ALGO ({self.account.user.username}): Found stock tick for {trade.symbol}, last_price: {stock_tick['last_price']}")
                    self.monitor_stock_exit(trade, stock_tick['last_price'])
                
                if self.account.use_index_exit and trade.index_symbol:
                    if str(trade.id) in redis_client.smembers(self.exiting_trades_key):
                        logger.info(f"ALGO ({self.account.user.username}): Trade {trade.id} for {trade.symbol} now exiting after stock check")
                        continue
                    
                    index_tick = next((t for t in ticks if instrument_map.get(str(t.get('instrument_token')), {}).get('symbol') == trade.index_symbol), None)
                    if index_tick:
                        logger.info(f"ALGO ({self.account.user.username}): Found index tick for {trade.index_symbol}, last_price: {index_tick['last_price']}")
                        self.monitor_index_exit(trade, index_tick['last_price'])
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_trades: {e}")

    def monitor_stock_exit(self, trade, stock_ltp):
        logger.info(f"ALGO ({self.account.user.username}): Entering monitor_stock_exit for {trade.symbol}, trade_id: {trade.id}, stock_ltp: {stock_ltp}")
        try:
            if trade.transaction_type == 'BUY':
                trade.high_water_mark = max(trade.high_water_mark or stock_ltp, stock_ltp)
            else:
                trade.low_water_mark = min(trade.low_water_mark or stock_ltp, stock_ltp)
            logger.info(f"ALGO ({self.account.user.username}): Updated water marks for {trade.symbol}. High: {trade.high_water_mark}, Low: {trade.low_water_mark}")
            trade.save()

            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
                logger.info(f"ALGO ({self.account.user.username}): BUY exit conditions for {trade.symbol} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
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
                logger.info(f"ALGO ({self.account.user.username}): SELL exit conditions for {trade.symbol} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
                if stock_ltp <= target:
                    should_exit, exit_reason = True, "Stock Target Hit"
                elif stock_ltp >= stop_loss:
                    should_exit, exit_reason = True, "Stock Stop Loss Hit"
                elif stock_ltp >= trailing_sl:
                    should_exit, exit_reason = True, "Stock Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}")

    def monitor_index_exit(self, trade, index_ltp):
        logger.info(f"ALGO ({self.account.user.username}): Entering monitor_index_exit for {trade.symbol}, trade_id: {trade.id}, index: {trade.index_symbol}, index_ltp: {index_ltp}")
        try:
            if trade.transaction_type == 'BUY':
                trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
            else:
                trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
            logger.info(f"ALGO ({self.account.user.username}): Updated index water marks for {trade.symbol}. Index High: {trade.index_high_water_mark}, Index Low: {trade.index_low_water_mark}")
            trade.save()

            should_exit, exit_reason = False, ""
            if trade.transaction_type == 'BUY':
                target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
                stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
                trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)
                logger.info(f"ALGO ({self.account.user.username}): BUY index exit conditions for {trade.symbol} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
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
                logger.info(f"ALGO ({self.account.user.username}): SELL index exit conditions for {trade.symbol} - Target: {target}, Stop Loss: {stop_loss}, Trailing SL: {trailing_sl}")
                if index_ltp <= target:
                    should_exit, exit_reason = True, "Index Target Hit"
                elif index_ltp >= stop_loss:
                    should_exit, exit_reason = True, "Index Stop Loss Hit"
                elif index_ltp >= trailing_sl:
                    should_exit, exit_reason = True, "Index Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error in monitor_index_exit for {trade.symbol}: {e}")

    def exit_trade(self, trade):
        logger.info(f"ALGO ({self.account.user.username}): Entering exit_trade for {trade.symbol}, trade_id: {trade.id}")
        lock_key = f"exit_lock_{trade.id}"
        redis_client.sadd(self.exiting_trades_key, trade.id)
        logger.info(f"ALGO ({self.account.user.username}): Added trade {trade.id} to {self.exiting_trades_key}")
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            logger.info(f"ALGO ({self.account.user.username}): Acquired exit lock for trade {trade.id}: {lock_key}")
            try:
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                logger.info(f"ALGO ({self.account.user.username}): Placing exit order for {trade.symbol}, Type: {exit_transaction_type}, Quantity: {trade.quantity}")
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
                logger.info(f"ALGO ({self.account.user.username}): Reverted exiting status and deleted lock for {trade.symbol}")
        else:
            logger.warning(f"ALGO ({self.account.user.username}): Failed to acquire exit lock for trade {trade.id}")

    @transaction.atomic
    def reconcile_trades(self):
        logger.info(f"ALGO ({self.account.user.username}): Entering reconcile_trades")
        if not self.kite:
            logger.warning(f"ALGO ({self.account.user.username}): No kite instance. Skipping reconcile_trades")
            return
        try:
            pending_entries = AlgoTrade.objects.filter(account=self.account, status='PENDING_ENTRY')
            logger.info(f"ALGO ({self.account.user.username}): Found {pending_entries.count()} pending entry trades")
            for trade in pending_entries:
                try:
                    logger.info(f"ALGO ({self.account.user.username}): Reconciling entry for {trade.symbol}, order_id: {trade.entry_order_id}")
                    order_history = self.kite.order_history(trade.entry_order_id)
                    if not order_history:
                        logger.warning(f"ALGO ({self.account.user.username}): No order history for {trade.symbol}, order_id: {trade.entry_order_id}")
                        continue
                    last_order = order_history[-1]
                    logger.info(f"ALGO ({self.account.user.username}): Last order status for {trade.symbol}: {last_order['status']}, Average price: {last_order.get('average_price')}")
                    if last_order['status'] == 'COMPLETE':
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        trade.high_water_mark = trade.entry_price
                        trade.low_water_mark = trade.entry_price
                        if trade.index_at_entry:
                            trade.index_high_water_mark = trade.index_at_entry
                            trade.index_low_water_mark = trade.index_at_entry
                        trade.save()
                        logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}. Status: OPEN, Entry price: {trade.entry_price}")
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'FAILED'
                        trade.save()
                        logger.info(f"ALGO ({self.account.user.username}): Entry for {trade.symbol} failed. Status: FAILED")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

            pending_exits = AlgoTrade.objects.filter(account=self.account, status='PENDING_EXIT')
            logger.info(f"ALGO ({self.account.user.username}): Found {pending_exits.count()} pending exit trades")
            for trade in pending_exits:
                try:
                    logger.info(f"ALGO ({self.account.user.username}): Reconciling exit for {trade.symbol}, order_id: {trade.exit_order_id}")
                    order_history = self.kite.order_history(trade.exit_order_id)
                    if not order_history:
                        logger.warning(f"ALGO ({self.account.user.username}): No order history for {trade.symbol}, exit_order_id: {trade.exit_order_id}")
                        continue
                    last_order = order_history[-1]
                    logger.info(f"ALGO ({self.account.user.username}): Last exit order status for {trade.symbol}: {last_order['status']}, Average price: {last_order.get('average_price')}")
                    if last_order['status'] == 'COMPLETE':
                        trade.status = 'CLOSED'
                        trade.exit_price = last_order['average_price']
                        trade.exit_time = timezone.now()
                        trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                        trade.save()
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol}. Status: CLOSED, Exit price: {trade.exit_price}, PnL: {trade.pnl}")
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                        redis_client.srem(self.exiting_trades_key, trade.id)
                        logger.warning(f"ALGO ({self.account.user.username}): Exit order for {trade.symbol} failed. Reverting to OPEN.")
                except Exception as e:
                    logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): General error in reconcile_trades: {e}")
        logger.info(f"ALGO ({self.account.user.username}): Exiting reconcile_trades")

    def run(self):
        """The main entry point for the client's trading thread."""
        logger.info(f"ALGO ({self.account.user.username}): Starting trading thread")
        self.daily_reset()

        watchlist_thread = threading.Thread(target=self.update_watchlist, daemon=True)
        logger.info(f"ALGO ({self.account.user.username}): Starting watchlist thread")
        watchlist_thread.start()

        while self.is_running:
            if is_trading_window_open(self.account):
                logger.info(f"ALGO ({self.account.user.username}): Trading window open. Calling reconcile_trades")
                self.reconcile_trades()
            else:
                logger.info(f"ALGO ({self.account.user.username}): Trading window closed. Skipping reconcile_trades")
            logger.info(f"ALGO ({self.account.user.username}): Sleeping for 10s in run loop")
            time.sleep(10)
        
        logger.info(f"ALGO ({self.account.user.username}): Stopping trading thread")

def master_tick_listener():
    """A single, master tick listener that efficiently distributes ticks."""
    logger.info("ALGO: Entering master_tick_listener")
    if not redis_client:
        logger.error("ALGO: No Redis client. Exiting master_tick_listener")
        return
    
    while True:
        try:
            pubsub = redis_client.pubsub()
            pubsub.subscribe('ticks_channel')
            logger.info("ALGO: Master Tick Listener subscribed to Redis channel: ticks_channel")

            instrument_map_raw = redis_client.get('instrument_map')
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
            logger.info(f"ALGO: Loaded instrument_map from Redis with {len(instrument_map)} entries")

            for message in pubsub.listen():
                if message['type'] == 'message':
                    ticks = json.loads(message['data'])
                    logger.info(f"ALGO: Received {len(ticks)} ticks from ticks_channel")
                    
                    with master_lock:
                        all_watched_symbols = set()
                        for client_data in running_client_threads.values():
                            gainer_keys = redis_client.hkeys(client_data['instance'].gainer_watchlist_key)
                            loser_keys = redis_client.hkeys(client_data['instance'].loser_watchlist_key)
                            all_watched_symbols.update(gainer_keys)
                            all_watched_symbols.update(loser_keys)
                        logger.info(f"ALGO: Collected {len(all_watched_symbols)} watched symbols across all clients")
                        
                        relevant_ticks = [
                            tick for tick in ticks 
                            if instrument_map.get(str(tick.get('instrument_token')), {}).get('symbol') in all_watched_symbols
                        ]
                        logger.info(f"ALGO: Filtered {len(relevant_ticks)} relevant ticks for watched symbols")

                        if relevant_ticks:
                            for client_data in running_client_threads.values():
                                client_instance = client_data['instance']
                                if is_trading_window_open(client_instance.account):
                                    logger.info(f"ALGO ({client_instance.account.user.username}): Processing {len(relevant_ticks)} ticks for check_for_breakouts and monitor_trades")
                                    client_instance.check_for_breakouts(relevant_ticks, instrument_map)
                                    client_instance.monitor_trades(relevant_ticks, instrument_map)
                                else:
                                    logger.info(f"ALGO ({client_instance.account.user.username}): Trading window closed. Skipping tick processing")
        
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"ALGO: An unexpected error occurred in tick listener: {e}. Restarting...")
            time.sleep(10)

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant, Multi-Strategy Algotrading Engine'

    def handle(self, *args, **options):
        logger.info("ALGO: Starting Command.handle")
        self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))

        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        logger.info("ALGO: Starting master_tick_listener thread")
        master_tick_thread.start()

        with ThreadPoolExecutor(max_workers=100) as executor:
            while True:
                logger.info("ALGO: Checking for active algo clients")
                self.stdout.write("Checking for active algo clients...")
                
                with master_lock:
                    active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False).exclude(access_token__exact='')

                    logger.info(f"ALGO: Found {len(active_accounts)} active accounts")
                    active_account_ids = {acc.id for acc in active_accounts}
                    logger.info(f"ALGO: Active account IDs: {active_account_ids}")

                    for account_id, client_data in list(running_client_threads.items()):
                        if account_id not in active_account_ids:
                            logger.info(f"ALGO: Stopping thread for account {account_id}")
                            self.stdout.write(f"Stopping thread for account {account_id}...")
                            client_data['instance'].is_running = False
                            del running_client_threads[account_id]
                            logger.info(f"ALGO: Removed thread for account {account_id} from running_client_threads")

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
                logger.info("ALGO: Sleeping for 60s in Command.handle loop")