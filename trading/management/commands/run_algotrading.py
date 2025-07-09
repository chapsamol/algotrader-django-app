# =============================================================================
# trading/management/commands/run_algotrading.py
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
from trading.utils import get_kite
from kiteconnect import KiteConnect
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

try:
    redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
    redis_client.ping()
    logger.info("Algotrading: Successfully connected to Redis.")
except Exception as e:
    logger.error(f"Algotrading: Could not connect to Redis: {e}")
    redis_client = None


def is_algotrading_window_open():
    """Checks if the current time is within the algotrading window (9:15 AM to 1:00 PM IST)."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    sim_open = dt_time(9, 15)
    sim_close = dt_time(13, 0)  # Extended to 1:00 PM
    return now.weekday() < 5 and sim_open <= now.time() <= sim_close


def get_live_data_from_redis():
    """Fetches and decodes live data from Redis."""
    if not redis_client:
        return {}
    try:
        live_data_raw = redis_client.get('live_data')
        return json.loads(live_data_raw) if live_data_raw else {}
    except Exception as e:
        logger.error(f"Error getting live data from Redis: {e}")
        return {}


def enter_trades(account, kite):
    """Places up to four trades (two long, two short) per day."""
    today_trades = AlgoTrade.objects.filter(entry_time__date=date.today())
    if today_trades.count() >= 4:
        return

    top_gainers_raw = redis_client.get('top_gainers')
    top_losers_raw = redis_client.get('top_losers')

    top_gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
    top_losers = json.loads(top_losers_raw) if top_losers_raw else []

    # Place long trades on top 2 gainers
    for gainer in top_gainers[:2]:
        if not today_trades.filter(symbol=gainer['symbol']).exists():
            place_algo_trade(account, kite, gainer, 'BUY')
            time.sleep(1)  # Small delay between orders

    # Place short trades on top 2 losers
    for loser in top_losers[:2]:
        if not today_trades.filter(symbol=loser['symbol']).exists():
            place_algo_trade(account, kite, loser, 'SELL')
            time.sleep(1)  # Small delay between orders


def place_algo_trade(account, kite, stock, transaction_type):
    """Executes a single algorithmic trade."""
    try:
        symbol = stock['symbol']
        ltp = stock['ltp']

        quantity = math.floor(account.algotrading_capital / ltp)
        if quantity == 0:
            logger.warning(f"Insufficient capital for 1 share of {symbol}")
            return

        order_id = kite.place_order(
            variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
            tradingsymbol=symbol, transaction_type=transaction_type,
            quantity=quantity, product=kite.PRODUCT_MIS,
            order_type=kite.ORDER_TYPE_MARKET,
        )

        time.sleep(1)
        order_history = kite.order_history(order_id)

        if not order_history or order_history[-1]['status'] != 'COMPLETE':
            raise Exception("Entry order did not execute successfully.")

        entry_price = order_history[-1]['average_price']

        index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
        index_ltp = 0
        if index_symbol:
            live_data = get_live_data_from_redis()
            instrument_map_raw = redis_client.get('instrument_map')
            instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
            for token, data in instrument_map.items():
                if data['full_symbol'] == index_symbol:
                    index_ltp = live_data.get(token, {}).get('ltp', 0)
                    break

        AlgoTrade.objects.create(
            symbol=symbol,
            transaction_type=transaction_type,
            entry_price=entry_price,
            quantity=quantity,
            entry_order_id=order_id,
            status='OPEN',
            high_water_mark=entry_price,
            low_water_mark=entry_price,
            index_symbol=index_symbol,
            index_at_entry=index_ltp,
            index_high_water_mark=index_ltp,
            index_low_water_mark=index_ltp
        )
        logger.info(f"ALGO ENTRY [{transaction_type}] on {symbol} @ {entry_price}")

    except Exception as e:
        logger.error(f"Failed ALGO ENTRY for {stock['symbol']}: {e}")


def monitor_trades(account, kite, ticks):
    """Monitors open trades for exit conditions based on incoming ticks."""
    open_trades = AlgoTrade.objects.filter(status='OPEN')
    if not open_trades: return

    try:
        positions = kite.positions()['net']
        open_positions = {pos['tradingsymbol']: pos for pos in positions if pos['quantity'] != 0}
    except Exception as e:
        logger.error(f"Could not fetch positions: {e}")
        return

    instrument_map = json.loads(redis_client.get('instrument_map'))
    live_data = get_live_data_from_redis()

    for tick in ticks:
        instrument_token = str(tick.get('instrument_token'))
        if not instrument_token: continue

        instrument_info = instrument_map.get(instrument_token)
        if not instrument_info: continue

        tick_symbol = instrument_info['symbol']

        trade = open_trades.filter(symbol=tick_symbol).first()
        if not trade: continue

        if trade.symbol not in open_positions:
            logger.info(f"Position for {trade.symbol} closed manually. Updating status.")
            trade.status = 'CLOSED'
            trade.exit_time = timezone.now()
            trade.save()
            continue

        stock_ltp = tick['last_price']

        index_token = next((t for t, d in instrument_map.items() if d['full_symbol'] == trade.index_symbol), None)
        index_ltp = live_data.get(index_token, {}).get('ltp')

        if not index_ltp: continue

        if trade.transaction_type == 'BUY':
            trade.high_water_mark = max(trade.high_water_mark, stock_ltp)
            trade.index_high_water_mark = max(trade.index_high_water_mark, index_ltp)
        else:  # SELL
            trade.low_water_mark = min(trade.low_water_mark, stock_ltp)
            trade.index_low_water_mark = min(trade.index_low_water_mark, index_ltp)
        trade.save()

        should_exit = False
        if trade.transaction_type == 'BUY':
            target = trade.entry_price * (1 + account.algotrading_target_percentage / 100)
            stop_loss = trade.entry_price * (1 - account.algotrading_stoploss_percentage / 100)
            trailing_sl = trade.high_water_mark * (1 - account.algotrading_trailing_stoploss_percentage / 100)
            index_sl = trade.index_high_water_mark * 0.997
            if stock_ltp >= target or stock_ltp <= stop_loss or stock_ltp <= trailing_sl or index_ltp <= index_sl:
                should_exit = True
        else:  # SELL
            target = trade.entry_price * (1 - account.algotrading_target_percentage / 100)
            stop_loss = trade.entry_price * (1 + account.algotrading_stoploss_percentage / 100)
            trailing_sl = trade.low_water_mark * (1 + account.algotrading_trailing_stoploss_percentage / 100)
            index_sl = trade.index_low_water_mark * 1.003
            if stock_ltp <= target or stock_ltp >= stop_loss or stock_ltp >= trailing_sl or index_ltp >= index_sl:
                should_exit = True

        if should_exit:
            exit_trade(trade, kite)


def exit_trade(trade, kite):
    """Places an exit order for a trade, using a Redis lock to prevent duplicates."""
    lock_key = f"exit_lock_{trade.id}"
    if redis_client.set(lock_key, 'locked', nx=True, ex=60):
        try:
            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
                tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                quantity=trade.quantity, product=kite.PRODUCT_MIS,
                order_type=kite.ORDER_TYPE_MARKET
            )
            trade.status = 'PENDING_EXIT'
            trade.exit_order_id = order_id
            trade.save()
            logger.info(f"ALGO EXIT PLACED for {trade.symbol}")
        except Exception as e:
            logger.error(f"Failed ALGO EXIT for {trade.symbol}: {e}")
            redis_client.delete(lock_key)


def reconcile_exits(kite):
    """Verifies that exit orders have been completed."""
    pending_exits = AlgoTrade.objects.filter(status='PENDING_EXIT')
    for trade in pending_exits:
        try:
            order_history = kite.order_history(trade.exit_order_id)
            if not order_history: continue

            last_order = order_history[-1]
            if last_order['status'] == 'COMPLETE':
                trade.status = 'CLOSED'
                trade.exit_price = last_order['average_price']
                trade.exit_time = timezone.now()
                trade.pnl = (
                                        trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (
                                                                                                                                                   trade.entry_price - trade.exit_price) * trade.quantity
                trade.save()
                logger.info(f"ALGO EXIT RECONCILED for {trade.symbol}")
                redis_client.delete(f"exit_lock_{trade.id}")
            elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                logger.warning(f"Exit order for {trade.symbol} failed. Reverting to OPEN.")
                trade.status = 'OPEN'
                trade.exit_order_id = None
                trade.save()
                redis_client.delete(f"exit_lock_{trade.id}")
        except Exception as e:
            logger.error(f"Reconcile error for {trade.symbol}: {e}")


def trade_entry_listener(account, kite):
    """Listens for signals to scan for new trade entries."""
    if not redis_client: return
    pubsub = redis_client.pubsub()
    pubsub.subscribe('scanner_channel')
    logger.info("Listening for trade entry signals...")
    for message in pubsub.listen():
        if message['type'] == 'message' and is_algotrading_window_open():
            enter_trades(account, kite)


def tick_listener(account, kite):
    """Listens for real-time ticks to monitor open positions."""
    if not redis_client: return
    pubsub = redis_client.pubsub()
    pubsub.subscribe('ticks_channel')
    logger.info("Listening for real-time ticks...")
    for message in pubsub.listen():
        if message['type'] == 'message' and is_algotrading_window_open():
            ticks = json.loads(message['data'])
            monitor_trades(account, kite, ticks)


class Command(BaseCommand):
    help = 'Starts the Algotrading Engine'

    def handle(self, *args, **options):
        self.stdout.write("Starting Algotrading Engine...")

        superuser = User.objects.filter(is_superuser=True).first()
        if not superuser:
            self.stdout.write(self.style.ERROR("No superuser found."))
            return

        account = Account.objects.filter(user=superuser, is_master=True).first()
        if not account or not account.access_token:
            self.stdout.write(
                self.style.WARNING("Superuser master account not connected. Algotrading worker will remain idle."))
            return

        kite = get_kite(account)

        entry_thread = threading.Thread(target=trade_entry_listener, args=(account, kite), daemon=True)
        tick_thread = threading.Thread(target=tick_listener, args=(account, kite), daemon=True)

        entry_thread.start()
        tick_thread.start()

        self.stdout.write(self.style.SUCCESS("Algotrading listeners are running."))

        while True:
            reconcile_exits(kite)
            time.sleep(30)
