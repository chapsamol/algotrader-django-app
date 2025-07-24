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


def run_nifty50_intraday_backtest(kite, job_id):
    """
    Performs the heavy data lifting for the Nifty 50 intraday backtest using a
    memory-efficient, chunked approach.
    """
    try:
        logger.info(f"BACKTESTER: Starting job {job_id} for Nifty 50 intraday scan.")
        update_job_status(job_id, "Initializing...", 5)
        
        nse_instruments = kite.instruments("NSE")
        nifty50_map = {
            inst['tradingsymbol']: inst['instrument_token']
            for inst in nse_instruments
            if inst['tradingsymbol'] in settings.NIFTY50_STOCKS
        }

        to_date = date.today()
        from_date = to_date - timedelta(days=80)

        total_stocks = len(nifty50_map)
        logger.info(f"BACKTESTER: Fetching & processing 2 months of 5-min data for {total_stocks} stocks.")
        
        intraday_results = {}

        for i, (symbol, token) in enumerate(nifty50_map.items()):
            try:
                progress = 5 + int((i / total_stocks) * 90)
                update_job_status(job_id, f"Processing {symbol} ({i+1}/{total_stocks})...", progress)
                
                records_5min = kite.historical_data(token, from_date, to_date, "5minute")
                records_daily = kite.historical_data(token, from_date, to_date, "day")
                
                if not records_5min or not records_daily: continue

                df_5min = pd.DataFrame(records_5min)
                df_5min['date'] = pd.to_datetime(df_5min['date']).dt.tz_localize(None)
                df_5min['day'] = df_5min['date'].dt.date

                df_daily = pd.DataFrame(records_daily)
                df_daily['date'] = pd.to_datetime(df_daily['date']).dt.date
                df_daily['prev_close'] = df_daily['close'].shift(1)
                df_daily = df_daily[['date', 'prev_close']].dropna()

                df_merged = pd.merge(df_5min, df_daily, left_on='day', right_on='date', how='left')
                df_merged.dropna(subset=['prev_close'], inplace=True)
                df_merged['pct_change'] = ((df_merged['close'] - df_merged['prev_close']) / df_merged['prev_close']) * 100

                for index, row in df_merged.iterrows():
                    ts = row['date_x'].strftime('%Y-%m-%d %H:%M:%S')
                    pct = row['pct_change']
                    
                    if ts not in intraday_results:
                        intraday_results[ts] = {'gainer': (symbol, pct), 'loser': (symbol, pct)}
                    else:
                        if pct > intraday_results[ts]['gainer'][1]:
                            intraday_results[ts]['gainer'] = (symbol, pct)
                        if pct < intraday_results[ts]['loser'][1]:
                            intraday_results[ts]['loser'] = (symbol, pct)
                
                time.sleep(0.4)
            except Exception as e:
                logger.warning(f"BACKTESTER: Could not process data for {symbol}: {e}")
                continue
        
        if not intraday_results:
            raise Exception("Could not process any historical data.")

        logger.info("BACKTESTER: All stocks processed. Generating CSV...")
        update_job_status(job_id, "Generating CSV...", 98)

        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(['Timestamp', 'Top Gainer', 'Gainer % Change', 'Top Loser', 'Loser % Change'])
        
        for timestamp in sorted(intraday_results.keys()):
            data = intraday_results[timestamp]
            writer.writerow([
                timestamp,
                data['gainer'][0],
                round(data['gainer'][1], 2),
                data['loser'][0],
                round(data['loser'][1], 2)
            ])
        
        redis_client.set(f"backtest_result:{job_id}", output.getvalue(), ex=3600)
        update_job_status(job_id, "Complete", 100)
        logger.info(f"BACKTESTER: Job {job_id} complete. Results saved to Redis.")

    except Exception as e:
        logger.error(f"BACKTESTER: Job {job_id} failed: {e}", exc_info=True)
        update_job_status(job_id, f"Error: {e}", -1)


class Command(BaseCommand):
    help = 'Starts the Backtester Worker to process jobs from the Redis queue.'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Backtester Worker..."))
        
        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account or not master_account.access_token:
            self.stdout.write(self.style.ERROR("Master account not connected. Cannot run backtests."))
            return
            
        kite = get_kite(master_account)
        if not kite:
            self.stdout.write(self.style.ERROR("Failed to initialize Kite connection."))
            return

        self.stdout.write("Listening for backtest jobs on Redis queue 'backtest_jobs'...")
        while True:
            try:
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
                
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"An error occurred in the worker loop: {e}"))
                time.sleep(10)
