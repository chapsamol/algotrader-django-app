# =============================================================================
# trading/management/commands/run_backtester_worker.py
# =============================================================================
import logging
import time
import json
import redis
import pandas as pd
from datetime import datetime, date, timedelta
from io import StringIO
import csv

from django.core.management.base import BaseCommand
from django.conf import settings
from trading.models import Account
from trading.utils import get_kite, get_redis_connection

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

def update_job_status(job_id, status, progress=0):
    """Updates the status and progress of a job in Redis."""
    status_data = {"status": status, "progress": progress}
    redis_client.set(f"backtest_status:{job_id}", json.dumps(status_data), ex=3600)

def run_fno_performance_backtest(kite, job_id, duration):
    """
    Runs the performance backtest for all F&O stocks over a given duration.
    """
    try:
        logger.info(f"BACKTESTER: Starting job {job_id} for F&O performance scan (last {duration} days).")
        update_job_status(job_id, f"Initializing F&O scan for last {duration} days...", 5)

        nfo_instruments = kite.instruments("NFO")
        fno_stocks = sorted(list(set(inst['name'] for inst in nfo_instruments if inst['instrument_type'] in ['CE', 'PE'])))
        
        nse_instruments = kite.instruments("NSE")
        instrument_tokens = {
            inst['tradingsymbol']: inst['instrument_token'] 
            for inst in nse_instruments 
            if inst['tradingsymbol'] in fno_stocks
        }

        to_date = date.today()
        from_date = to_date - timedelta(days=duration)
        
        results = []
        total_stocks = len(instrument_tokens)
        
        for i, (symbol, token) in enumerate(instrument_tokens.items()):
            try:
                progress = 5 + int((i / total_stocks) * 90)
                update_job_status(job_id, f"Fetching data for {symbol} ({i+1}/{total_stocks})...", progress)

                records = kite.historical_data(token, from_date, to_date, "day")
                if len(records) > 1:
                    start_price = records[0]['close']
                    end_price = records[-1]['close']
                    
                    if start_price > 0:
                        percent_change = ((end_price - start_price) / start_price) * 100
                        results.append({
                            'symbol': symbol,
                            'start_date': records[0]['date'].strftime('%Y-%m-%d'),
                            'end_date': records[-1]['date'].strftime('%Y-%m-%d'),
                            'start_price': start_price,
                            'end_price': end_price,
                            'percent_change': percent_change
                        })
                time.sleep(0.3)
            except Exception:
                continue
        
        update_job_status(job_id, "Finalizing results...", 98)
        sorted_results = sorted(results, key=lambda x: x['percent_change'], reverse=True)
        
        top_10_gainers = sorted_results[:10]
        top_10_losers = sorted(sorted_results, key=lambda x: x['percent_change'])[:10]

        # Save results to dedicated keys for the frontend to fetch
        redis_client.set('backtest_top_gainers', json.dumps(top_10_gainers))
        redis_client.set('backtest_top_losers', json.dumps(top_10_losers))
        update_job_status(job_id, "Complete", 100)
        logger.info(f"BACKTESTER: Job {job_id} (F&O performance) complete.")

    except Exception as e:
        logger.error(f"BACKTESTER: Job {job_id} (F&O performance) failed: {e}", exc_info=True)
        update_job_status(job_id, f"Error: {e}", -1)


def backtester_main(kite):
    """The main entry point for the backtester worker logic, designed to be run in a thread."""
    logger.info("Backtester Worker thread started. Listening for jobs...")
    while True:
        try:
            # Use BRPOP for a blocking, reliable queue
            job_data_raw = redis_client.brpop('backtest_jobs', timeout=60)
            if job_data_raw:
                job_data = json.loads(job_data_raw[1])
                job_id = job_data.get('job_id')
                job_type = job_data.get('type')

                if job_type == 'nifty50_intraday':
                    run_nifty50_intraday_backtest(kite, job_id)
                elif job_type == 'fno_performance':
                    duration = job_data.get('duration', 30)
                    run_fno_performance_backtest(kite, job_id, duration)
        except redis.exceptions.ConnectionError:
            logger.error("Backtester worker lost connection to Redis. Retrying in 10 seconds...")
            time.sleep(10)
        except Exception as e:
            logger.error(f"An error occurred in the backtester worker loop: {e}")
            time.sleep(10)

class Command(BaseCommand):
    help = 'Starts the Backtester Worker to process jobs from the Redis queue.'
    def handle(self, *args, **options):
        self.stdout.write("This command is now managed by 'run_services'.")