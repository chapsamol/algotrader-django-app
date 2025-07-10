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
    # Correctly initialize Redis client using the URL from settings
    redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    redis_client.ping()
    logger.info("Algotrading: Successfully connected to Redis.")
except Exception as e:
    logger.error(f"Algotrading: Could not connect to Redis: {e}")
    redis_client = None

# --- State management for breakout monitoring ---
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
algo_state = {
    "monitored_gainer": None,
    "monitored_loser": None,
    "daily_trades_placed": 0,
    "last_reset_date": None
}


def is_algotrading_window_open():
    """Checks if the current time is within the algotrading window (9:15 AM to 1:00 PM IST)."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    sim_open = dt_time(9, 15)
    sim_close = dt_time(13, 0)
    return now.weekday() < 5 and sim_open <= now.time() <= sim_close


def daily_reset():
    """Resets the daily trade count and monitored stocks."""
    today = date.today()
    if algo_state.get('last_reset_date') != today:
        logger.info(f"New day for Algotrading. Resetting daily counters.")
        algo_state['daily_trades_placed'] = 0
        algo_state['monitored_gainer'] = None
        algo_state['monitored_loser'] = None
        algo_state['last_reset_date'] = today


def update_monitored_stocks():
    """Periodically fetches the top gainer/loser from Redis to monitor for breakouts."""
    while True:
        try:
            if algo_state['daily_trades_placed'] < 2:
                top_gainers_raw = redis_client.get('top_gainers')
                top_losers_raw = redis_client.get('top_losers')

                gainers_list = json.loads(top_gainers_raw) if top_gainers_raw else []
                losers_list = json.loads(top_losers_raw) if top_losers_raw else []

                if gainers_list:
                    algo_state['monitored_gainer'] = gainers_list[0]
                if losers_list:
                    algo_state['monitored_loser'] = losers_list[0]
            else:
                algo_state['monitored_gainer'] = None
                algo_state['monitored_loser'] = None
        except Exception as e:
            logger.error(f"Error updating monitored stocks: {e}")

        time.sleep(15)


def check_for_breakouts(account, kite, ticks, instrument_map):
    """Checks incoming ticks for day high/low breakouts to trigger trades."""
    if algo_state['daily_trades_placed'] >= 2:
        return

    today_trades = AlgoTrade.objects.filter(entry_time__date=date.today())

    for tick in ticks:
        instrument_token = str(tick.get('instrument_token'))
        if not instrument_token: continue

        tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
        if not tick_symbol: continue

        gainer = algo_state.get('monitored_gainer')
        if gainer and gainer['symbol'] == tick_symbol and not today_trades.filter(transaction_type='BUY').exists():
            if tick['last_price'] >= gainer['day_high']:
                logger.info(f"BREAKOUT DETECTED for {gainer['symbol']}. Placing BUY order.")
                place_algo_trade(account, kite, gainer, 'BUY')
                algo_state['daily_trades_placed'] += 1
                algo_state['monitored_gainer'] = None

        loser = algo_state.get('monitored_loser')
        if loser and loser['symbol'] == tick_symbol and not today_trades.filter(transaction_type='SELL').exists():
            if tick['last_price'] <= loser['day_low']:
                logger.info(f"BREAKDOWN DETECTED for {loser['symbol']}. Placing SELL order.")
                place_algo_trade(account, kite, loser, 'SELL')
                algo_state['daily_trades_placed'] += 1
                algo_state['monitored_loser'] = None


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

        AlgoTrade.objects.create(
            symbol=symbol,
            transaction_type=transaction_type,
            entry_price=ltp,
            quantity=quantity,
            entry_order_id=order_id,
            status='PENDING_ENTRY'
        )
        logger.info(f"ALGO ENTRY PLACED for {symbol}")

    except Exception as e:
        logger.error(f"Failed ALGO ENTRY for {stock['symbol']}: {e}")


def reconcile_entries(kite):
    """Verifies that entry orders have been completed."""
    pending_entries = AlgoTrade.objects.filter(status='PENDING_ENTRY')
    for trade in pending_entries:
        try:
            order_history = kite.order_history(trade.entry_order_id)
            if not order_history: continue

            last_order = order_history[-1]
            if last_order['status'] == 'COMPLETE':
                trade.status = 'OPEN'
                trade.entry_price = last_order['average_price']
                trade.high_water_mark = trade.entry_price
                trade.low_water_mark = trade.entry_price

                index_symbol = settings.STOCK_INDEX_MAPPING.get(trade.symbol)
                index_ltp = 0
                if index_symbol:
                    live_data = get_live_data_from_redis()
                    instrument_map_raw = redis_client.get('instrument_map')
                    instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}
                    for token, data in instrument_map.items():
                        if data['full_symbol'] == index_symbol:
                            index_ltp = live_data.get(token, {}).get('ltp', 0)
                            break
                trade.index_symbol = index_symbol
                trade.index_at_entry = index_ltp
                trade.index_high_water_mark = index_ltp
                trade.index_low_water_mark = index_ltp

                trade.save()
                logger.info(f"ALGO ENTRY RECONCILED for {trade.symbol}")
            elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                trade.status = 'FAILED'
                trade.save()
                logger.error(f"Entry order for {trade.symbol} failed: {last_order.get('status_message', 'Unknown')}")
        except Exception as e:
            logger.error(f"Reconcile error for entry {trade.symbol}: {e}")


def monitor_trades(account, kite, ticks, instrument_map):
    """Monitors open trades for exit conditions based on incoming ticks."""
    open_trades = AlgoTrade.objects.filter(status='OPEN')
    if not open_trades: return

    try:
        positions = kite.positions()['net']
        open_positions = {pos['tradingsymbol']: pos for pos in positions if pos['quantity'] != 0}
    except Exception as e:
        logger.error(f"Could not fetch positions: {e}")
        return

    live_data = get_live_data_from_redis()

    for tick in ticks:
        instrument_token = str(tick.get('instrument_token'))
        if not instrument_token: continue

        tick_symbol = instrument_map.get(instrument_token, {}).get('symbol')
        if not tick_symbol: continue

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
        else:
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
        else:
            target = trade.entry_price * (1 - account.algotrading_target_percentage / 100)
            stop_loss = trade.entry_price * (1 + account.algotrading_stoploss_percentage / 100)
            trailing_sl = trade.low_water_mark * (1 + account.algotrading_trailing_stoploss_percentage / 100)
            index_sl = trade.index_low_water_mark * 1.003
            if stock_ltp <= target or stock_ltp >= stop_loss or stock_ltp >= trailing_sl or index_ltp >= index_sl:
                should_exit = True

        if should_exit:
            exit_trade(trade, kite)


def exit_trade(trade, kite):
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

            time.sleep(1)
            reconcile_exits(kite, specific_trade_id=trade.id)
        except Exception as e:
            logger.error(f"Failed ALGO EXIT for {trade.symbol}: {e}")
            redis_client.delete(lock_key)


def reconcile_exits(kite, specific_trade_id=None):
    if specific_trade_id:
        pending_exits = AlgoTrade.objects.filter(id=specific_trade_id, status='PENDING_EXIT')
    else:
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


def tick_listener(account, kite):
    """Listens for real-time ticks to monitor for entries and exits."""
    if not redis_client: return
    pubsub = redis_client.pubsub()
    pubsub.subscribe('ticks_channel')
    logger.info("Listening for real-time ticks for algo entries and exits...")

    instrument_map_raw = redis_client.get('instrument_map')
    instrument_map = json.loads(instrument_map_raw) if instrument_map_raw else {}

    for message in pubsub.listen():
        if message['type'] == 'message' and is_algotrading_window_open():
            ticks = json.loads(message['data'])
            check_for_breakouts(account, kite, ticks, instrument_map)
            monitor_trades(account, kite, ticks, instrument_map)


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

        daily_reset()

        monitoring_update_thread = threading.Thread(target=update_monitored_stocks, daemon=True)
        monitoring_update_thread.start()

        tick_listener_thread = threading.Thread(target=tick_listener, args=(account, kite), daemon=True)
        tick_listener_thread.start()

        self.stdout.write(self.style.SUCCESS("Algotrading listeners are running."))

        while True:
            reconcile_entries(kite)
            reconcile_exits(kite)
            time.sleep(5)