# =============================================================================
# trading/management/commands/run_algotrading.py
# =============================================================================
import logging
import threading
import time
import json
import redis
import math
import pytz
from datetime import date, datetime, time as dt_time
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Global state for managing all client threads ---
running_client_threads = {}
master_lock = threading.Lock()

def is_algotrading_window_open(account):
    """Checks if the current time is within the user-defined trading window."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist).time()
    return account.trading_start_time <= now <= account.trading_end_time and datetime.now(ist).weekday() < 5

class TradingClient:
    """
    An object to manage the trading logic for a single client account.
    Each instance of this class will run in its own thread.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.gainer_watchlist = {}
        self.loser_watchlist = {}
        self.last_reset_date = None
        self.is_running = True

    def daily_reset(self):
        today = date.today()
        if self.last_reset_date != today:
            logger.info(f"ALGO ({self.account.user.username}): New day. Resetting watchlists.")
            self.gainer_watchlist = {}
            self.loser_watchlist = {}
            self.last_reset_date = today
    
    def wait_until(self, target_time):
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5: return False
            if now.time() >= target_time: return True
            time.sleep(1)
        return False

    def populate_short_watchlist(self):
        if not self.wait_until(self.account.short_entry_start_time): return
        
        while self.is_running:
            try:
                today_trades = AlgoTrade.objects.filter(account=self.account, entry_time__date=date.today())
                sell_trades_placed = today_trades.filter(transaction_type='SELL').count()
                if sell_trades_placed >= self.account.max_sell_trades_per_day:
                    self.loser_watchlist = {}
                    time.sleep(60)
                    continue

                top_losers_raw = redis_client.get('top_losers')
                losers_list = json.loads(top_losers_raw) if top_losers_raw else []
                
                loser_candidates = [l for l in losers_list if l['change'] > self.account.loser_change_threshold][:self.account.top_n_candidates]
                
                if self.account.use_sector_filter:
                    bottom_sectors_raw = redis_client.get('bottom_sectors')
                    bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                    top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.top_n_sectors]}
                    loser_candidates = [l for l in loser_candidates if l.get('sector') in top_falling_sector_names]

                for loser in loser_candidates:
                    if loser['symbol'] not in self.loser_watchlist:
                        self.loser_watchlist[loser['symbol']] = loser
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}")
                time.sleep(30)

    def populate_long_watchlist(self):
        if not self.wait_until(self.account.long_entry_start_time): return

        while self.is_running:
            try:
                today_trades = AlgoTrade.objects.filter(account=self.account, entry_time__date=date.today())
                buy_trades_placed = today_trades.filter(transaction_type='BUY').count()
                if buy_trades_placed >= self.account.max_buy_trades_per_day:
                    self.gainer_watchlist = {}
                    time.sleep(60)
                    continue

                top_gainers_raw = redis_client.get('top_gainers')
                gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                gainer_candidates = [g for g in gainers_list if g['change'] < self.account.gainer_change_threshold][:self.account.top_n_candidates]

                if self.account.use_sector_filter:
                    top_sectors_raw = redis_client.get('top_sectors')
                    top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                    top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.top_n_sectors]}
                    gainer_candidates = [g for g in gainer_candidates if g.get('sector') in top_gaining_sector_names]

                for gainer in gainer_candidates:
                    if gainer['symbol'] not in self.gainer_watchlist:
                        self.gainer_watchlist[gainer['symbol']] = gainer
                time.sleep(15)
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}")
                time.sleep(30)

    def check_for_breakouts(self, ticks, instrument_map):
        for tick in ticks:
            instrument_token = str(tick.get('instrument_token'))
            if not instrument_token: continue
            
            tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
            if not tick_symbol: continue

            with self.lock:
                today_trades = AlgoTrade.objects.filter(account=self.account, entry_time__date=date.today())
                buy_trades_placed = today_trades.filter(transaction_type='BUY').count()
                sell_trades_placed = today_trades.filter(transaction_type='SELL').count()

                if (buy_trades_placed + sell_trades_placed) >= self.account.max_total_trades_per_day:
                    return

                today_traded_symbols = {trade.symbol for trade in today_trades}
                
                if tick_symbol in self.gainer_watchlist and buy_trades_placed < self.account.max_buy_trades_per_day and tick_symbol not in today_traded_symbols:
                    stock_to_watch = self.gainer_watchlist[tick_symbol]
                    if tick['last_price'] >= stock_to_watch['day_high']:
                        self.place_algo_trade(stock_to_watch, 'BUY')
                        del self.gainer_watchlist[tick_symbol]

                if tick_symbol in self.loser_watchlist and sell_trades_placed < self.account.max_sell_trades_per_day and tick_symbol not in today_traded_symbols:
                    stock_to_watch = self.loser_watchlist[tick_symbol]
                    if tick['last_price'] <= stock_to_watch['day_low']:
                        self.place_algo_trade(stock_to_watch, 'SELL')
                        del self.loser_watchlist[tick_symbol]

    # def place_algo_trade(self, stock, transaction_type):
    #     try:
    #         symbol = stock['symbol']
    #         ltp = stock['ltp']
    #         quantity = math.floor(self.account.algotrading_capital / ltp)
    #         if quantity == 0:
    #             logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}")
    #             return

    #         index_symbol = None
    #         index_at_entry = None
    #         if self.account.use_index_exit:
    #             index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
    #             if index_symbol:
    #                 full_index_symbol = f"NSE:{index_symbol}"
    #                 quote = self.kite.quote(full_index_symbol)
    #                 index_at_entry = quote[full_index_symbol]['last_price']
    #                 logger.info(f"ALGO ({self.account.user.username}): Storing entry index {index_symbol} at {index_at_entry} for {symbol} trade.")

    #         order_id = self.kite.place_order(
    #             variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
    #             tradingsymbol=symbol, transaction_type=transaction_type,
    #             quantity=quantity, product=self.kite.PRODUCT_MIS,
    #             order_type=self.kite.ORDER_TYPE_MARKET,
    #         )
    #         AlgoTrade.objects.create(
    #             account=self.account, symbol=symbol, transaction_type=transaction_type,
    #             entry_price=ltp, quantity=quantity, entry_order_id=order_id,
    #             status='PENDING_ENTRY', index_symbol=index_symbol, index_at_entry=index_at_entry,
    #         )
    #         logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")
    #     except Exception as e:
    #         logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")
    def place_algo_trade(self, stock, transaction_type):
        """Places an algo trade for the specific client account."""
        try:
            symbol = stock['symbol']
            ltp = stock['ltp']
            quantity = math.floor(self.account.algotrading_capital / ltp)
            if quantity == 0:
                logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for {symbol}")
                return

            index_symbol = None
            index_at_entry = None
            
            # --- FIX: New, more resilient logic for index-based exits ---
            if self.account.use_index_exit:
                index_symbol = settings.STOCK_INDEX_MAPPINGS.get(symbol)
                if index_symbol:
                    try:
                        full_index_symbol = f"NSE:{index_symbol}"
                        quote = self.kite.quote(full_index_symbol)
                        index_at_entry = quote[full_index_symbol]['last_price']
                        logger.info(f"ALGO ({self.account.user.username}): Storing entry index {index_symbol} at {index_at_entry} for {symbol} trade.")
                    except Exception as e:
                        # If the index fetch fails, log a warning but proceed with the trade
                        logger.warning(f"ALGO ({self.account.user.username}): Could not fetch index price for {index_symbol}. Proceeding with stock-based exit. Error: {e}")
                        index_symbol = None
                        index_at_entry = None
                else:
                    logger.warning(f"ALGO ({self.account.user.username}): No index mapping found for {symbol}. Using stock-based exit.")

            order_id = self.kite.place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            AlgoTrade.objects.create(
                account=self.account,
                symbol=symbol, transaction_type=transaction_type,
                entry_price=ltp, quantity=quantity, entry_order_id=order_id,
                status='PENDING_ENTRY',
                index_symbol=index_symbol,
                index_at_entry=index_at_entry,
            )
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")


    def monitor_trades(self, ticks, instrument_map):
        open_trades = AlgoTrade.objects.filter(account=self.account, status='OPEN')
        if not open_trades: return

        for tick in ticks:
            instrument_token = str(tick.get('instrument_token'))
            if not instrument_token: continue
            
            tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
            if not tick_symbol: continue

            if self.account.use_index_exit:
                trade_to_monitor = open_trades.filter(index_symbol=tick_symbol).first()
                if trade_to_monitor:
                    self.monitor_index_exit(trade_to_monitor, tick['last_price'])
            else:
                trade_to_monitor = open_trades.filter(symbol=tick_symbol).first()
                if trade_to_monitor:
                    self.monitor_stock_exit(trade_to_monitor, tick['last_price'])

    def monitor_stock_exit(self, trade, stock_ltp):
        if trade.transaction_type == 'BUY':
            trade.high_water_mark = max(trade.high_water_mark, stock_ltp)
        else:
            trade.low_water_mark = min(trade.low_water_mark, stock_ltp)
        trade.save()

        should_exit = False
        exit_reason = ""
        if trade.transaction_type == 'BUY':
            target = trade.entry_price * (1 + self.account.algotrading_target_percentage / 100)
            stop_loss = trade.entry_price * (1 - self.account.algotrading_stoploss_percentage / 100)
            trailing_sl = trade.high_water_mark * (1 - self.account.algotrading_trailing_stoploss_percentage / 100)
            if stock_ltp >= target: should_exit, exit_reason = True, "Stock Target Hit"
            elif stock_ltp <= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
            elif stock_ltp <= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"
        else: # SELL
            target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
            stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
            trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)
            if stock_ltp <= target: should_exit, exit_reason = True, "Stock Target Hit"
            elif stock_ltp >= stop_loss: should_exit, exit_reason = True, "Stock Stop Loss Hit"
            elif stock_ltp >= trailing_sl: should_exit, exit_reason = True, "Stock Trailing SL Hit"
        
        if should_exit:
            logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
            self.exit_trade(trade)

    def monitor_index_exit(self, trade, index_ltp):
        if trade.transaction_type == 'BUY':
            trade.index_high_water_mark = max(trade.index_high_water_mark or index_ltp, index_ltp)
        else:
            trade.index_low_water_mark = min(trade.index_low_water_mark or index_ltp, index_ltp)
        trade.save()

        should_exit = False
        exit_reason = ""
        if trade.transaction_type == 'BUY':
            target = trade.index_at_entry * (1 + self.account.index_target_percentage / 100)
            stop_loss = trade.index_at_entry * (1 - self.account.index_stoploss_percentage / 100)
            trailing_sl = trade.index_high_water_mark * (1 - self.account.index_trailing_stoploss_percentage / 100)
            if index_ltp >= target: should_exit, exit_reason = True, "Index Target Hit"
            elif index_ltp <= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
            elif index_ltp <= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"
        else: # SELL
            target = trade.index_at_entry * (1 - self.account.index_target_percentage / 100)
            stop_loss = trade.index_at_entry * (1 + self.account.index_stoploss_percentage / 100)
            trailing_sl = trade.index_low_water_mark * (1 + self.account.index_trailing_stoploss_percentage / 100)
            if index_ltp <= target: should_exit, exit_reason = True, "Index Target Hit"
            elif index_ltp >= stop_loss: should_exit, exit_reason = True, "Index Stop Loss Hit"
            elif index_ltp >= trailing_sl: should_exit, exit_reason = True, "Index Trailing SL Hit"
        
        if should_exit:
            logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
            self.exit_trade(trade)

    def exit_trade(self, trade):
        lock_key = f"exit_lock_{trade.id}"
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                order_id = self.kite.place_order(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_MARKET
                )
                trade.status = 'PENDING_EXIT'
                trade.exit_order_id = order_id
                trade.save()
                logger.info(f"ALGO ({self.account.user.username}): EXIT PLACED for {trade.symbol}")
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}")
                redis_client.delete(lock_key)

    def reconcile_trades(self):
        if not self.kite: return
        # Reconcile Entries
        pending_entries = AlgoTrade.objects.filter(account=self.account, status='PENDING_ENTRY')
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
                    logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}")
                elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'FAILED'
                    trade.save()
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

        # Reconcile Exits
        pending_exits = AlgoTrade.objects.filter(account=self.account, status='PENDING_EXIT')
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
                    logger.info(f"ALGO ({self.account.user.username}): EXIT RECONCILED for {trade.symbol}")
                elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                    trade.save()
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")

    def run(self):
        """The main entry point for the client's trading thread."""
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        self.daily_reset()
        
        short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
        short_watchlist_thread.start()
        long_watchlist_thread.start()
        
        while self.is_running:
            self.reconcile_trades()
            time.sleep(10)
        

def master_tick_listener():
    if not redis_client: return
    
    while True:
        try:
            pubsub = redis_client.pubsub()
            pubsub.subscribe('ticks_channel')
            logger.info("ALGO: Master Tick Listener subscribed to Redis channel.")

            instrument_map_raw = redis_client.get('instrument_map')
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

            for message in pubsub.listen():
                if message['type'] == 'message':
                    ticks = json.loads(message['data'])
                    
                    with master_lock:
                        for account_id, client_data in list(running_client_threads.items()):
                            client_instance = client_data['instance']
                            if is_algotrading_window_open(client_instance.account):
                                client_instance.check_for_breakouts(ticks, instrument_map)
                                client_instance.monitor_trades(ticks, instrument_map)
        
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"ALGO: An unexpected error occurred in tick listener: {e}. Restarting...")
            time.sleep(10)

class Command(BaseCommand):
    help = 'Starts the Multi-Tenant Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Tenant Algotrading Engine..."))

        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        master_tick_thread.start()

        while True:
            self.stdout.write("Checking for active algo clients...")
            
            with master_lock:
                active_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
                active_account_ids = {acc.id for acc in active_accounts}

                for account_id, client_data in list(running_client_threads.items()):
                    if account_id not in active_account_ids:
                        self.stdout.write(f"Stopping thread for account {account_id}...")
                        client_data['instance'].is_running = False
                        client_data['thread'].join(timeout=5)
                        del running_client_threads[account_id]

                for account in active_accounts:
                    if account.id not in running_client_threads:
                        self.stdout.write(f"Starting new thread for account {account.id} ({account.user.username})...")
                        client_instance = TradingClient(account)
                        client_thread = threading.Thread(target=client_instance.run, daemon=True)
                        running_client_threads[account.id] = {
                            'thread': client_thread,
                            'instance': client_instance
                        }
                        client_thread.start()

            self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
            time.sleep(60)
