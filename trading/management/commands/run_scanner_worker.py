# =============================================================================
# trading/management/commands/run_scanner_worker.py (New File)
# =============================================================================
import logging
import threading
import time
import json
import redis
from django.core.management.base import BaseCommand
from django.conf import settings
import ssl
logger = logging.getLogger(__name__)
from .utils import get_redis_connection
redis_client = get_redis_connection()

# try:
#     redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
#     redis_client.ping()
#     logger.info("Scanner Worker: Successfully connected to Redis.")
# except Exception as e:
#     logger.error(f"Scanner Worker: Could not connect to Redis: {e}")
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

def is_approx_marubozu(bar, type='bullish'):
    """Checks for an approximate Marubozu candle."""
    body = abs(bar['c'] - bar['o'])
    total_range = bar['h'] - bar['l']
    if total_range == 0: return False

    is_strong_body = (body / total_range) >= 0.95

    if type == 'bullish':
        return bar['c'] > bar['o'] and is_strong_body
    else:  # bearish
        return bar['c'] < bar['o'] and is_strong_body


def run_scanners(interval, bar_data):
    """Runs all scanning logic for a given completed bar."""
    token = bar_data['token']
    bar = bar_data['bar']

    # --- Marubozu Scans ---
    if is_approx_marubozu(bar, 'bullish'):
        result = {'token': token, 'ltp': bar['c'], 'message': f"Bullish Marubozu ({interval})"}
        redis_client.hset(f"scan_results:marubozu_bullish_{interval}", token, json.dumps(result))

    if is_approx_marubozu(bar, 'bearish'):
        result = {'token': token, 'ltp': bar['c'], 'message': f"Bearish Marubozu ({interval})"}
        redis_client.hset(f"scan_results:marubozu_bearish_{interval}", token, json.dumps(result))

    # --- Retest Breakout Scans (3-min only) ---
    if interval == '3m':
        history_key = f"history:3m:{token}"
        bar_history_raw = redis_client.lrange(history_key, 0, 0)
        redis_client.lpush(history_key, json.dumps(bar))
        redis_client.ltrim(history_key, 0, 1)  # Keep only the last 2 bars

        if bar_history_raw:
            prev_bar = json.loads(bar_history_raw[0])

            # 1) first 3 min red, 2nd 3 min candle green
            if prev_bar['c'] < prev_bar['o'] and bar['c'] > bar['o']:
                result = {'token': token, 'ltp': bar['c'], 'message': "Retest Breakout (Red -> Green)"}
                redis_client.hset("scan_results:retest_rg", token, json.dumps(result))

            # 2) first 3 min green, 2nd 3 min candle red
            elif prev_bar['c'] > prev_bar['o'] and bar['c'] < bar['o']:
                result = {'token': token, 'ltp': bar['c'], 'message': "Retest Breakdown (Green -> Red)"}
                redis_client.hset("scan_results:retest_gr", token, json.dumps(result))

            # 3) first 3 min red, 2nd 3 min candle red
            elif prev_bar['c'] < prev_bar['o'] and bar['c'] < bar['o']:
                result = {'token': token, 'ltp': bar['c'], 'message': "Continuation Breakdown (Red -> Red)"}
                redis_client.hset("scan_results:retest_rr", token, json.dumps(result))


def bar_listener(interval):
    if not redis_client: return
    pubsub = redis_client.pubsub()
    pubsub.subscribe(f'bar_channel:{interval}')
    logger.info(f"Scanner Worker: Listening for {interval} bars...")
    for message in pubsub.listen():
        if message['type'] == 'message':
            bar_data = json.loads(message['data'])
            run_scanners(interval, bar_data)


class Command(BaseCommand):
    help = 'Starts the Scanner Worker to process completed bars.'

    def handle(self, *args, **options):
        self.stdout.write("Starting Scanner Worker...")

        if not redis_client:
            self.stdout.write(self.style.ERROR("Cannot start Scanner Worker: Redis is not connected."))
            return

        intervals = ['15s', '30s', '1m', '3m']
        threads = []
        for interval in intervals:
            thread = threading.Thread(target=bar_listener, args=(interval,), daemon=True)
            threads.append(thread)
            thread.start()

        self.stdout.write(self.style.SUCCESS(f"Scanner listeners started for {intervals}"))

        for thread in threads:
            thread.join()
