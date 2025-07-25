# =============================================================================
# trading/management/commands/run_algotrading.py (New Multi-Tenant Version)
# =============================================================================
import logging
import threading
import time
import json
import redis
import ssl
import math
import pytz
from datetime import date, datetime, time as dt_time
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection
from kiteconnect import KiteConnect
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Global state for managing all client threads ---
running_client_threads = {}

def is_algotrading_window_open():
    """Checks if the current time is within the algotrading window (9:15 AM to 3:15 PM IST)."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    trade_open = dt_time(9, 15)
    trade_close = dt_time(15, 15)
    return now.weekday() < 5 and trade_open <= now.time() <= trade_close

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
        self.buy_trades_placed = 0
        self.sell_trades_placed = 0
        self.last_reset_date = None
        self.is_running = True

    def daily_reset(self):
        today = date.today()
        if self.last_reset_date != today:
            logger.info(f"ALGO ({self.account.user.username}): New day. Resetting counters.")
            self.buy_trades_placed = 0
            self.sell_trades_placed = 0
            self.gainer_watchlist = {}
            self.loser_watchlist = {}
            self.last_reset_date = today
    
    def wait_until(self, target_time):
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5:
                logger.info(f"ALGO ({self.account.user.username}): Weekend detected. Exiting watchlist thread.")
                return False
            if now.time() >= target_time:
                return True
        return False

    def populate_short_watchlist(self):
        if not self.wait_until(dt_time(9, 15, 0)): return
        
        while not redis_client.get('top_losers'):
            time.sleep(1)
            if not self.is_running: return
            
        try:
            top_losers_raw = redis_client.get('top_losers')
            losers_list = json.loads(top_losers_raw) if top_losers_raw else []
            loser_candidates = [l for l in losers_list if l['change'] > -5.0][:10]
            
            for loser in loser_candidates:
                if loser['symbol'] not in self.loser_watchlist:
                    self.loser_watchlist[loser['symbol']] = loser
            logger.info(f"ALGO ({self.account.user.username}): Short watchlist populated with {len(self.loser_watchlist)} stocks.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error populating short watchlist: {e}")

    def populate_long_watchlist(self):
        if not self.wait_until(dt_time(9, 15, 10)): return

        while not redis_client.get('top_gainers'):
            time.sleep(1)
            if not self.is_running: return

        try:
            top_gainers_raw = redis_client.get('top_gainers')
            gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
            gainer_candidates = [g for g in gainers_list if g['change'] < 5.0][:10]

            for gainer in gainer_candidates:
                if gainer['symbol'] not in self.gainer_watchlist:
                    self.gainer_watchlist[gainer['symbol']] = gainer
            logger.info(f"ALGO ({self.account.user.username}): Long watchlist populated with {len(self.gainer_watchlist)} stocks.")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Error populating long watchlist: {e}")

    def check_for_breakouts(self, ticks, instrument_map):
        for tick in ticks:
            instrument_token = str(tick.get('instrument_token'))
            if not instrument_token: continue
            
            tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
            if not tick_symbol: continue

            with self.lock:
                total_trades = self.buy_trades_placed + self.sell_trades_placed
                if total_trades >= 4:
                    return

                today_traded_symbols = set(AlgoTrade.objects.filter(account=self.account, entry_time__date=date.today()).values_list('symbol', flat=True))
                
                if tick_symbol in self.gainer_watchlist and self.buy_trades_placed < 2 and tick_symbol not in today_traded_symbols:
                    stock_to_watch = self.gainer_watchlist[tick_symbol]
                    if tick['last_price'] >= stock_to_watch['day_high']:
                        self.place_algo_trade(stock_to_watch, 'BUY')
                        self.buy_trades_placed += 1
                        del self.gainer_watchlist[tick_symbol]

                if tick_symbol in self.loser_watchlist and self.sell_trades_placed < 2 and tick_symbol not in today_traded_symbols:
                    stock_to_watch = self.loser_watchlist[tick_symbol]
                    if tick['last_price'] <= stock_to_watch['day_low']:
                        self.place_algo_trade(stock_to_watch, 'SELL')
                        self.sell_trades_placed += 1
                        del self.loser_watchlist[tick_symbol]

    def place_algo_trade(self, stock, transaction_type):
        """Places an algo trade for the specific client account."""
        try:
            symbol = stock['symbol']
            ltp = stock['ltp']
            quantity = math.floor(self.account.algotrading_capital / ltp)
            if quantity == 0:
                logger.warning(f"ALGO ({self.account.user.username}): Insufficient capital for 1 share of {symbol}")
                return

            order_id = self.kite.place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            AlgoTrade.objects.create(
                account=self.account, # Link the trade to the specific user account
                symbol=symbol, transaction_type=transaction_type,
                entry_price=ltp, quantity=quantity, entry_order_id=order_id,
                status='PENDING_ENTRY'
            )
            logger.info(f"ALGO ({self.account.user.username}): ENTRY PLACED for {symbol}")
        except Exception as e:
            logger.error(f"ALGO ({self.account.user.username}): Failed ENTRY for {stock['symbol']}: {e}")
    def monitor_trades(self, ticks, instrument_map):
        """Monitors open trades for this specific client."""
        open_trades = AlgoTrade.objects.filter(account=self.account, status='OPEN')
        if not open_trades: return

        for tick in ticks:
            instrument_token = str(tick.get('instrument_token'))
            if not instrument_token: continue
            
            tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
            if not tick_symbol: continue

            trade = open_trades.filter(symbol=tick_symbol).first()
            if not trade: continue

            stock_ltp = tick['last_price']
            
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
                if stock_ltp >= target: should_exit, exit_reason = True, "Target Hit"
                elif stock_ltp <= stop_loss: should_exit, exit_reason = True, "Stop Loss Hit"
                elif stock_ltp <= trailing_sl: should_exit, exit_reason = True, "Trailing SL Hit"
            else:
                target = trade.entry_price * (1 - self.account.algotrading_target_percentage / 100)
                stop_loss = trade.entry_price * (1 + self.account.algotrading_stoploss_percentage / 100)
                trailing_sl = trade.low_water_mark * (1 + self.account.algotrading_trailing_stoploss_percentage / 100)
                if stock_ltp <= target: should_exit, exit_reason = True, "Target Hit"
                elif stock_ltp >= stop_loss: should_exit, exit_reason = True, "Stop Loss Hit"
                elif stock_ltp >= trailing_sl: should_exit, exit_reason = True, "Trailing SL Hit"
            
            if should_exit:
                logger.info(f"ALGO ({self.account.user.username}): EXIT TRIGGERED for {trade.symbol} due to: {exit_reason}")
                self.exit_trade(trade)

    def exit_trade(self, trade):
        """Exits a trade for this specific client."""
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
    def run(self):
        logger.info(f"ALGO: Starting trading thread for user {self.account.user.username}")
        self.daily_reset()
        
        short_watchlist_thread = threading.Thread(target=self.populate_short_watchlist, daemon=True)
        long_watchlist_thread = threading.Thread(target=self.populate_long_watchlist, daemon=True)
        short_watchlist_thread.start()
        long_watchlist_thread.start()
        
        while self.is_running:
            self.reconcile_trades()
            time.sleep(10) # Reconcile every 10 seconds
        logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")
        
        logger.info(f"ALGO: Stopping trading thread for user {self.account.user.username}")
    def reconcile_trades(self):
        """Reconciles all pending trades for this specific client."""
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
                    trade.save()
                    logger.info(f"ALGO ({self.account.user.username}): ENTRY RECONCILED for {trade.symbol}")
                elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'FAILED'
                    trade.save()
                    logger.error(f"ALGO ({self.account.user.username}): Entry order for {trade.symbol} failed: {last_order.get('status_message', 'Unknown')}")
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
                    logger.warning(f"ALGO ({self.account.user.username}): Exit order for {trade.symbol} failed. Reverting to OPEN.")
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                    trade.save()
            except Exception as e:
                logger.error(f"ALGO ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")


def master_tick_listener():
    """A single, master tick listener that distributes ticks to all active clients."""
    if not redis_client: return
    
    while True: # Main reconnect loop
        try:
            pubsub = redis_client.pubsub()
            pubsub.subscribe('ticks_channel')
            logger.info("ALGO: Master Tick Listener subscribed to Redis channel.")

            instrument_map_raw = redis_client.get('instrument_map')
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

            for message in pubsub.listen():
                if message['type'] == 'message' and is_algotrading_window_open():
                    ticks = json.loads(message['data'])
                    
                    for account_id, client_data in list(running_client_threads.items()):
                        client_instance = client_data['instance']
                        client_instance.check_for_breakouts(ticks, instrument_map)
                        client_instance.monitor_trades(ticks, instrument_map)
        
        except redis.exceptions.ConnectionError as e:
            logger.error(f"ALGO: Redis connection lost in tick listener: {e}. Reconnecting in 5 seconds...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"ALGO: An unexpected error occurred in tick listener: {e}. Restarting in 10 seconds...")
            time.sleep(10)
class Command(BaseCommand):
    help = 'Starts the Multi-Tenant Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Multi-Tenant Algotrading Engine..."))

        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account or not master_account.access_token:
            self.stdout.write(self.style.ERROR("Master account not connected. Cannot run services."))
            return
        kite = get_kite(master_account)

        master_tick_thread = threading.Thread(target=master_tick_listener, daemon=True)
        master_tick_thread.start()

        while True:
            self.stdout.write("Checking for active algo clients...")
            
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

            # reconcile_all_trades(kite)

            self.stdout.write(f"Currently managing {len(running_client_threads)} active client threads.")
            time.sleep(60)
