# =============================================================================
# trading/management/commands/run_data_worker.py (New File)
# =============================================================================
import logging
import threading
import time
import json
import redis
import ssl
from datetime import datetime, timedelta
from django.core.management.base import BaseCommand
from kiteconnect import KiteTicker
from trading.models import Account
from trading.utils import get_kite
from django.conf import settings

logger = logging.getLogger(__name__)
from .utils import get_redis_connection
redis_client = get_redis_connection()

# try:
#     # Establish a connection to Redis using the URL from settings
#     # This includes the SSL configuration for Heroku Redis
#     redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
#     redis_client.ping()
#     logger.info("Data Worker: Successfully connected to Redis.")
# except Exception as e:
#     logger.error(f"Data Worker: Could not connect to Redis: {e}")
#     redis_client = None
# FIX: New robust Redis connection logic
# try:
#     if settings.REDIS_URL.startswith('rediss://'):
#         redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
#     else:
#         redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
#     redis_client.ping()
#     logger.info("IV Scanner Worker: Successfully connected to Redis.")
# except Exception as e:
#     logger.error(f"IV Scanner Worker: Could not connect to Redis: {e}")
#     redis_client = None

class BarAggregator:
    """
    A class to aggregate real-time ticks into OHLCV bars for a specific time interval.
    """

    def __init__(self, interval_seconds, interval_str):
        self.interval = interval_seconds
        self.interval_str = interval_str
        self.bars = {}  # Stores the current, incomplete bar for each instrument token

    def add_tick(self, tick):
        """
        Processes a single tick. Updates the current bar and publishes it if complete.
        """
        token = str(tick['instrument_token'])
        price = tick['last_price']
        # Use 'volume_traded' for intraday volume, default to 0 if not present
        volume = tick.get('volume_traded', 0)

        # If this is the first tick for this token, initialize a new bar
        if token not in self.bars:
            self.bars[token] = {
                'o': price, 'h': price, 'l': price, 'c': price, 'v': volume,
                'start_time': time.time()
            }
            return

        bar = self.bars[token]
        # Update high, low, close, and volume
        bar['h'] = max(bar['h'], price)
        bar['l'] = min(bar['l'], price)
        bar['c'] = price
        bar['v'] += volume

        # Check if the bar's time interval has elapsed
        if time.time() - bar['start_time'] >= self.interval:
            completed_bar = bar.copy()
            # Publish the completed bar to the appropriate Redis channel
            redis_client.publish(f'bar_channel:{self.interval_str}', json.dumps({'token': token, 'bar': completed_bar}))

            # Reset the bar for the next interval
            self.bars[token] = {
                'o': price, 'h': price, 'l': price, 'c': price, 'v': volume,
                'start_time': time.time()
            }


def on_ticks(ws, ticks, aggregators):
    """
    Callback function for the KiteTicker. Called for every incoming batch of ticks.
    """
    try:
        # Pass each tick to every aggregator
        for tick in ticks:
            for aggregator in aggregators.values():
                aggregator.add_tick(tick)
    except Exception as e:
        logger.error(f"Data Worker: Error in on_ticks: {e}")


def on_connect(ws, response, instruments_to_subscribe):
    """
    Callback function for when the WebSocket connection is established.
    """
    logger.info("Data Worker: WebSocket Connected. Subscribing to instruments...")
    ws.subscribe(instruments_to_subscribe)
    ws.set_mode(ws.MODE_LTP, instruments_to_subscribe)  # We only need LTP for bar aggregation
    logger.info(f"Data Worker: Subscribed to {len(instruments_to_subscribe)} instruments.")


def on_close(ws, code, reason):
    logger.warning(f"Data Worker: WebSocket Closed: {code} - {reason}")


def on_error(ws, code, reason):
    logger.error(f"Data Worker: WebSocket error. Code: {code}, Reason: {reason}")


def data_worker_main(kite):
    """
    The main function for the data worker. Sets up and runs the WebSocket.
    """
    logger.info("Data Worker: Starting...")

    # 1. Get all NSE instruments to find tokens for our Nifty 500 list
    try:
        all_instruments = kite.instruments("NSE")
        stock_map = {inst['tradingsymbol']: inst['instrument_token'] for inst in all_instruments}

        # In a real system, you'd fetch the Nifty 500 list dynamically.
        # For now, we use the list from settings.
        nifty_500_symbols = settings.SIMULATION_FNO_STOCKS

        instruments_to_subscribe = [stock_map[symbol] for symbol in nifty_500_symbols if symbol in stock_map]
        logger.info(f"Data Worker: Identified {len(instruments_to_subscribe)} tokens to track.")

    except Exception as e:
        logger.error(f"Data Worker: Failed to fetch instruments: {e}")
        return

    # 2. Initialize aggregators for all required timeframes
    aggregators = {
        '15s': BarAggregator(15, '15s'),
        '30s': BarAggregator(30, '30s'),
        '1m': BarAggregator(60, '1m'),
        '3m': BarAggregator(180, '3m'),
    }

    # 3. Setup and start the KiteTicker WebSocket client
    kws = KiteTicker(kite.api_key, kite.access_token)
    kws.on_ticks = lambda ws, ticks: on_ticks(ws, ticks, aggregators)
    kws.on_connect = lambda ws, response: on_connect(ws, response, instruments_to_subscribe)
    kws.on_close = on_close
    kws.on_error = on_error

    kws.connect(threaded=True)

    logger.info("Data Worker: KiteTicker is running in a background thread.")
    # Keep the main thread alive
    while True:
        time.sleep(60)


class Command(BaseCommand):
    help = 'Starts the Data Worker to fetch and aggregate market data for scanning.'

    def handle(self, *args, **options):
        if not redis_client:
            self.stdout.write(self.style.ERROR("Cannot start Data Worker: Redis is not connected."))
            return

        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account or not master_account.access_token:
            self.stdout.write(self.style.ERROR("Cannot start Data Worker: Master account not connected."))
            return

        kite = get_kite(master_account)
        data_worker_main(kite)
