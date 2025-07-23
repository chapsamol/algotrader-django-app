import logging
import time
import json
import redis
import pandas as pd
from datetime import datetime, date, timedelta
from io import StringIO
import csv
import pandas as pd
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

def run_fno_performance_backtest(kite, duration):
    """
    Runs the performance backtest for all F&O stocks over a given duration.
    """
    try:
        logger.info(f"BACKTESTER: Starting F&O performance scan for last {duration} days.")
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
        
        for symbol, token in instrument_tokens.items():
            try:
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
        
        sorted_results = sorted(results, key=lambda x: x['percent_change'], reverse=True)
        
        top_10_gainers = sorted_results[:10]
        top_10_losers = sorted(sorted_results, key=lambda x: x['percent_change'])[:10]

        redis_client.set('backtest_top_gainers', json.dumps(top_10_gainers))
        redis_client.set('backtest_top_losers', json.dumps(top_10_losers))
        logger.info(f"BACKTESTER: F&O performance scan complete.")

    except Exception as e:
        logger.error(f"BACKTESTER: F&O performance scan failed: {e}", exc_info=True)


def run_nifty50_intraday_backtest(kite, job_id):
    """
    Performs the heavy data lifting for the Nifty 50 intraday backtest
    using a memory-efficient, chunked approach.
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

        to_date = date.today() - timedelta(days=1)
        from_date = to_date - timedelta(days=80)

        total_stocks = len(nifty50_map)
        logger.info(f"BACKTESTER: Fetching & processing 2 months of 5-min data for {total_stocks} stocks.")
        
        # This dictionary will store the results in a memory-efficient way
        # Structure: { 'timestamp': { 'gainer': (symbol, pct), 'loser': (symbol, pct) } }
        intraday_results = {}

        for i, (symbol, token) in enumerate(nifty50_map.items()):
            try:
                progress = 5 + int((i / total_stocks) * 90) # Data processing is 90% of the job
                update_job_status(job_id, f"Processing {symbol} ({i+1}/{total_stocks})...", progress)
                
                records = kite.historical_data(token, from_date, to_date, "5minute")
                if not records: continue

                # Process one stock at a time to keep memory usage low
                df = pd.DataFrame(records)
                df['pct_change'] = df['close'].pct_change() * 100
                df.dropna(inplace=True)

                # Add this stock's performance to our main results dictionary
                for index, row in df.iterrows():
                    ts = row['date'].strftime('%Y-%m-%d %H:%M:%S')
                    pct = row['pct_change']
                    
                    if ts not in intraday_results:
                        intraday_results[ts] = {
                            'gainer': (symbol, pct),
                            'loser': (symbol, pct)
                        }
                    else:
                        # Check for new top gainer
                        if pct > intraday_results[ts]['gainer'][1]:
                            intraday_results[ts]['gainer'] = (symbol, pct)
                        # Check for new top loser
                        if pct < intraday_results[ts]['loser'][1]:
                            intraday_results[ts]['loser'] = (symbol, pct)
                
                time.sleep(0.35)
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
        
        # Sort by timestamp before writing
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
                        # run_fno_performance_backtest(kite, duration) # This can be implemented similarly
                
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"An error occurred in the worker loop: {e}"))
                time.sleep(10)