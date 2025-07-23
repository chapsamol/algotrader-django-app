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
    Performs the heavy data lifting for the Nifty 50 intraday backtest,
    calculating 5-min % change based on the previous day's close.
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
        from_date = to_date - timedelta(days=80) # Fetch a bit more to ensure we get ~60 trading days

        all_5min_data = []
        all_daily_data = []
        total_stocks = len(nifty50_map)
        logger.info(f"BACKTESTER: Fetching 2 months of data for {total_stocks} stocks.")
        
        for i, (symbol, token) in enumerate(nifty50_map.items()):
            try:
                progress = 5 + int((i / total_stocks) * 80)
                update_job_status(job_id, f"Fetching data for {symbol} ({i+1}/{total_stocks})...", progress)
                
                # Fetch 5-minute data
                records_5min = kite.historical_data(token, from_date, to_date, "5minute")
                for record in records_5min:
                    record['symbol'] = symbol
                all_5min_data.extend(records_5min)
                
                # Fetch daily data
                records_daily = kite.historical_data(token, from_date, to_date, "day")
                for record in records_daily:
                    record['symbol'] = symbol
                all_daily_data.extend(records_daily)

                time.sleep(0.4) # Respect API rate limits (2 calls per stock)
            except Exception as e:
                logger.warning(f"BACKTESTER: Could not fetch data for {symbol}: {e}")
                continue
        
        if not all_5min_data or not all_daily_data:
            raise Exception("Could not fetch sufficient historical data.")

        logger.info("BACKTESTER: All data fetched. Processing with Pandas...")
        update_job_status(job_id, "Processing data...", 85)

        # Create DataFrames
        df_5min = pd.DataFrame(all_5min_data)
        df_5min['date'] = pd.to_datetime(df_5min['date']).dt.tz_localize(None) # Remove timezone
        df_5min['day'] = df_5min['date'].dt.date

        df_daily = pd.DataFrame(all_daily_data)
        df_daily['date'] = pd.to_datetime(df_daily['date']).dt.date
        df_daily['prev_close'] = df_daily.groupby('symbol')['close'].shift(1)
        df_daily = df_daily[['date', 'symbol', 'prev_close']].dropna()

        # Merge the previous day's close into the 5-minute data
        df_merged = pd.merge(df_5min, df_daily, left_on=['day', 'symbol'], right_on=['date', 'symbol'], how='left')
        df_merged.dropna(subset=['prev_close'], inplace=True)

        # Calculate percentage change from previous day's close
        df_merged['pct_change'] = ((df_merged['close'] - df_merged['prev_close']) / df_merged['prev_close']) * 100
        df_merged.set_index('date_x', inplace=True)
        
        update_job_status(job_id, "Finding top movers...", 95)
        top_gainers = df_merged.loc[df_merged.groupby(df_merged.index)['pct_change'].idxmax()]
        top_losers = df_merged.loc[df_merged.groupby(df_merged.index)['pct_change'].idxmin()]

        update_job_status(job_id, "Generating CSV...", 98)
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(['Timestamp', 'Top Gainer', 'Gainer % Change', 'Top Loser', 'Loser % Change'])
        for timestamp, gainer_row in top_gainers.iterrows():
            if timestamp in top_losers.index:
                loser_row = top_losers.loc[timestamp]
                writer.writerow([
                    timestamp.strftime('%Y-%m-%d %H:%M:%S'),
                    gainer_row['symbol'],
                    round(gainer_row['pct_change'], 2),
                    loser_row['symbol'],
                    round(loser_row['pct_change'], 2)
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