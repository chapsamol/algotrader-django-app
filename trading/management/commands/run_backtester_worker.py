# trading/management/commands/run_backtester_worker.py
import logging
import time
import json
import redis
import pandas as pd
from datetime import datetime, date, timedelta, time as dt_time
from io import StringIO
import csv
import pytz
import threading
import backtrader as bt

from django.core.management.base import BaseCommand
from django.conf import settings
from trading.models import Account,HistoricalData
from trading.utils import get_kite, get_redis_connection
from trading import utils
 

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

def update_job_status(job_id, status, progress=0, result_key=None):
    """Updates the status and progress of a job in Redis."""
    status_data = {"status": status, "progress": progress}
    if result_key:
        status_data['result_key'] = result_key
    redis_client.set(f"backtest_job:{job_id}:status", json.dumps(status_data), ex=3600)

def run_pre_market_scan(kite):
    """
    Runs a one-time scan during the pre-market session (9:07 AM to 9:15 AM)
    to identify the initial top gainers and losers for the Nifty 50.
    """
    ist = pytz.timezone('Asia/Kolkata')
    while True:
        now = datetime.now(ist)
        pre_market_start = now.replace(hour=9, minute=7, second=0, microsecond=0)
        market_open = now.replace(hour=9, minute=15, second=0, microsecond=0)

        if pre_market_start <= now < market_open:
            logger.info("PRE-MARKET SCANNER: Running pre-market analysis...")
            try:
                nifty50_symbols = [f"NSE:{s}" for s in settings.NIFTY50_STOCKS]
                quotes = kite.quote(nifty50_symbols)
                
                results = []
                for symbol, data in quotes.items():
                    ohlc = data.get('ohlc', {})
                    prev_close = ohlc.get('close', 0)
                    open_price = ohlc.get('open', 0)
                    if prev_close > 0 and open_price > 0:
                        change = ((open_price - prev_close) / prev_close) * 100
                        results.append({'symbol': symbol.replace('NSE:', ''), 'change': change, 'price': open_price})

                results.sort(key=lambda x: x['change'], reverse=True)
                top_10_gainers = results[:10]
                top_10_losers = sorted(results, key=lambda x: x['change'])[:10]

                redis_client.set('nifty50_pre_market_gainers', json.dumps(top_10_gainers))
                redis_client.set('nifty50_pre_market_losers', json.dumps(top_10_losers))
                logger.info("PRE-MARKET SCANNER: Pre-market data has been cached to Redis.")
                # Scan only once per pre-market session
                time.sleep(60 * 8) 
            except Exception as e:
                logger.error(f"PRE-MARKET SCANNER: Error during pre-market scan: {e}", exc_info=True)
        time.sleep(30)


def run_live_nifty50_scan(kite):
    """
    Continuously scans the Nifty 50 stocks during market hours to track the
    top gainers and losers, recording the time they first appear.
    """
    live_tracker = { "gainers": {}, "losers": {} }
    
    while True:
        if utils.is_market_open():
            try:
                nifty50_symbols = [f"NSE:{s}" for s in settings.NIFTY50_STOCKS]
                quotes = kite.quote(nifty50_symbols)
                
                results = []
                for symbol, data in quotes.items():
                    ohlc = data.get('ohlc', {})
                    prev_close = ohlc.get('close', 0)
                    ltp = data.get('last_price', 0)
                    if prev_close > 0 and ltp > 0:
                        change = ((ltp - prev_close) / prev_close) * 100
                        results.append({'symbol': symbol.replace('NSE:', ''), 'change': change, 'price': ltp})

                results.sort(key=lambda x: x['change'], reverse=True)
                top_10_gainers = results[:10]
                top_10_losers = sorted(results, key=lambda x: x['change'])[:10]

                now_time = datetime.now(pytz.timezone('Asia/Kolkata')).strftime('%H:%M:%S')

                for gainer in top_10_gainers:
                    if gainer['symbol'] not in live_tracker['gainers']:
                        live_tracker['gainers'][gainer['symbol']] = {'first_seen': now_time, **gainer}
                
                for loser in top_10_losers:
                    if loser['symbol'] not in live_tracker['losers']:
                        live_tracker['losers'][loser['symbol']] = {'first_seen': now_time, **loser}
                
                sorted_live_gainers = sorted(live_tracker['gainers'].values(), key=lambda x: x['first_seen'])
                sorted_live_losers = sorted(live_tracker['losers'].values(), key=lambda x: x['first_seen'])

                redis_client.set('nifty50_live_gainers', json.dumps(sorted_live_gainers))
                redis_client.set('nifty50_live_losers', json.dumps(sorted_live_losers))

            except Exception as e:
                logger.error(f"LIVE NIFTY50 SCANNER: Error during live scan: {e}", exc_info=True)
        
        time.sleep(5)

def run_nifty500_performance_scan(kite, job_id, duration):
    """
    Runs a performance scan for all Nifty 500 stocks over a given duration.
    """
    try:
        logger.info(f"BACKTESTER: Starting job {job_id} for Nifty 500 performance scan (last {duration} days).")
        update_job_status(job_id, f"Initializing Nifty 500 scan for last {duration} days...", 5)

        nse_instruments = kite.instruments("NSE")
        instrument_tokens = {
            inst['tradingsymbol']: inst['instrument_token'] 
            for inst in nse_instruments 
            if inst['tradingsymbol'] in settings.NIFTY500_STOCKS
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

        # --- FIX: Use the correct, duration-specific Redis keys ---
        gainers_key = f'nifty500_perf:{duration}d:gainers'
        losers_key = f'nifty500_perf:{duration}d:losers'
        redis_client.set(gainers_key, json.dumps(top_10_gainers))
        redis_client.set(losers_key, json.dumps(top_10_losers))

        update_job_status(job_id, "Complete", 100)
        logger.info(f"BACKTESTER: Job {job_id} (Nifty 500 performance) complete.")

    except Exception as e:
        logger.error(f"BACKTESTER: Job {job_id} (Nifty 500 performance) failed: {e}", exc_info=True)
        update_job_status(job_id, f"Error: {e}", -1)

class EMABreakoutStrategy(bt.Strategy):
    """
    A Backtrader strategy that implements the 5 EMA crossover and breakout logic.
    """
    params = (
        ('target_percent', 1.5),
        ('stoploss_percent', 0.6),
        ('trailing_stoploss_percent', 0.59),
    )

    def __init__(self):
        self.order = None
        self.trade_high = 0
        self.entry_price = 0
        self.trades_log = []
        self.day_high = 0

    def notify_order(self, order):
        if order.status in [order.Submitted, order.Accepted]:
            return

        if order.status in [order.Completed]:
            if order.isbuy():
                self.entry_price = order.executed.price
                self.trade_high = self.entry_price
            elif order.issell():
                pnl = (order.executed.price - self.entry_price) * order.executed.size
                self.trades_log.append({
                    'date': self.data.datetime.date(0).isoformat(),
                    'symbol': self.data._name,
                    'entry_time': self.entry_time.isoformat(),
                    'entry_price': self.entry_price,
                    'exit_time': self.data.datetime.time(0).isoformat(),
                    'exit_price': order.executed.price,
                    'pnl': pnl
                })
        
        self.order = None

    def next(self):
        current_time = self.data.datetime.time(0)
        
        if current_time >= dt_time(9, 15):
            self.day_high = max(self.day_high, self.data.high[0])

        if self.order:
            return

        if not self.position:
            if current_time > dt_time(9, 25):
                day_high_so_far = self.data.high.get(ago=-1, size=len(self.data)-1)
                if not day_high_so_far: return
                
                day_high = max(day_high_so_far)

                candle1_open = self.data.open[-2]
                candle1_close = self.data.close[-2]
                candle2_open = self.data.open[-1]
                candle2_close = self.data.close[-1]

                is_pattern_match = (candle1_close < candle1_open and candle2_close < candle2_open) or \
                                   (candle1_close > candle1_open and candle2_close < candle2_open) or \
                                   (candle1_close < candle1_open and candle2_close > candle2_open)

                if is_pattern_match and self.data.close[0] > day_high:
                    self.order = self.buy()
                    self.entry_time = current_time
        else:
            trailing_stop = self.trade_high * (1 - self.p.trailing_stoploss_percent / 100)
            target = self.entry_price * (1 + self.p.target_percent / 100)
            stoploss = self.entry_price * (1 - self.p.stoploss_percent / 100)

            if self.data.close[0] >= target or self.data.close[0] <= stoploss or self.data.close[0] <= trailing_stop:
                self.order = self.sell()
            else:
                self.trade_high = max(self.trade_high, self.data.high[0])

def run_5ema_backtest(kite, job_id):
    """
    Runs the detailed 5 EMA crossover backtest using historical data from the local database
    and stores the results in both Redis and the database.
    """
    try:
        logger.info(f"BACKTESTER: Starting job {job_id} for 5 EMA Crossover backtest.")
        update_job_status(job_id, "Initializing backtest...", 5)

        to_date = date.today()
        from_date = to_date - timedelta(days=59)
        
        update_job_status(job_id, "Loading historical data from database...", 10)
        all_symbols = list(settings.STOCK_INDEX_MAPPING.keys()) + list(set(settings.STOCK_INDEX_MAPPING.values()))
        
        query = HistoricalData.objects.filter(
            symbol__in=all_symbols,
            timestamp__date__range=(from_date, to_date)
        ).values('timestamp', 'symbol', 'open', 'high', 'low', 'close', 'volume')
        
        df = pd.DataFrame.from_records(query)
        
        # Debug: Log DataFrame columns and sample data
        logger.info(f"BACKTESTER (Job {job_id}): DataFrame columns: {list(df.columns)}")
        if not df.empty:
            logger.info(f"BACKTESTER (Job {job_id}): Sample data: {df.head().to_dict()}")
        else:
            logger.warning(f"BACKTESTER (Job {job_id}): DataFrame is empty.")

        if df.empty:
            raise ValueError("No historical data found in the database for the required period.")

        # Verify 'timestamp' column exists
        if 'timestamp' not in df.columns:
            raise KeyError("Expected 'timestamp' column not found in DataFrame. Available columns: {}".format(list(df.columns)))

        df['timestamp'] = pd.to_datetime(df['timestamp'])

        logger.info(f"BACKTESTER (Job {job_id}): Loaded {len(df)} historical data records.")
        trading_days = sorted(list(set(df['timestamp'].dt.date)))[-60:]
        all_trades = []

        for i, current_date in enumerate(trading_days):
            progress = 20 + int((i / len(trading_days)) * 75)
            update_job_status(job_id, f"Backtesting day {i+1}/{len(trading_days)}...", progress)
            logger.info(f"BACKTESTER (Job {job_id}): Processing day {current_date}...")

            previous_trading_day = trading_days[i-1] if i > 0 else None
            if not previous_trading_day: continue

            sector_performance = []
            for sector in list(set(settings.STOCK_INDEX_MAPPING.values())):
                sector_df = df[df['symbol'] == sector]
                prev_day_data = sector_df[sector_df['timestamp'].dt.date == previous_trading_day]
                curr_day_data = sector_df[sector_df['timestamp'].dt.date == current_date]
                if not prev_day_data.empty and not curr_day_data.empty:
                    prev_close = prev_day_data.iloc[-1]['close']
                    curr_open = curr_day_data.iloc[0]['open']
                    change = ((curr_open - prev_close) / prev_close) * 100
                    sector_performance.append({'sector': sector, 'change': change})
            
            if not sector_performance: continue
            top_sector = max(sector_performance, key=lambda x: x['change'])['sector']
            logger.info(f"BACKTESTER (Job {job_id}): Top sector for {current_date} is {top_sector}.")
            stocks_in_top_sector = [s for s, sec in settings.STOCK_INDEX_MAPPING.items() if sec == top_sector]

            cerebro = bt.Cerebro()
            cerebro.addstrategy(EMABreakoutStrategy)
            
            for stock_symbol in stocks_in_top_sector:
                stock_df = df[df['symbol'] == stock_symbol]
                day_data = stock_df[stock_df['timestamp'].dt.date == current_date]
                if not day_data.empty:
                    data_feed = bt.feeds.PandasData(dataname=day_data.set_index('timestamp'))
                    cerebro.adddata(data_feed, name=stock_symbol)

            cerebro.broker.setcash(100000.0)
            cerebro.addsizer(bt.sizers.FixedSize, stake=10)
            
            results = cerebro.run()
            all_trades.extend(results[0].trades_log)
            logger.info(f"BACKTESTER (Job {job_id}): Found {len(results[0].trades_log)} trades for {current_date}.")

        update_job_status(job_id, "Generating report and saving to database...", 98)
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(['Date', 'Symbol', 'Entry Time', 'Entry Price', 'Exit Time', 'Exit Price', 'P&L', 'Job ID'])
        
        # Store trades in the database
        for trade in all_trades:
            trade_timestamp = datetime.strptime(f"{trade['date']} {trade['entry_time']}", '%Y-%m-%d %H:%M:%S')
            trade_timestamp = pytz.timezone('Asia/Kolkata').localize(trade_timestamp)
            
            # Save trade data as HistoricalData (repurposing the model for trade logs)
            HistoricalData.objects.create(
                symbol=trade['symbol'],
                timestamp=trade_timestamp,
                open=trade['entry_price'],  # Using 'open' for entry price
                high=trade['exit_price'],   # Using 'high' for exit price
                low=trade['pnl'],           # Using 'low' for P&L
                close=0,                    # Not used for trades
                volume=0                    # Not used for trades
            )
            writer.writerow([
                trade['date'], 
                trade['symbol'], 
                trade['entry_time'], 
                trade['entry_price'], 
                trade['exit_time'], 
                trade['exit_price'], 
                trade['pnl'],
                job_id
            ])
        
        result_key = f"backtest_result:{job_id}"
        redis_client.set(result_key, output.getvalue(), ex=3600)
        update_job_status(job_id, "Complete", 100, result_key)
        logger.info(f"BACKTESTER: Job {job_id} (5 EMA Crossover) complete. Trades saved to database and CSV generated.")

    except Exception as e:
        logger.error(f"BACKTESTER: Job {job_id} (5 EMA Crossover) failed: {e}", exc_info=True)
        update_job_status(job_id, f"Error: {e}", -1)

def backtester_main(kite):
    """The main entry point for the backtester worker logic."""
    logger.info("Backtester Worker thread started.")
    
    pre_market_thread = threading.Thread(target=run_pre_market_scan, args=(kite,), daemon=True)
    live_scanner_thread = threading.Thread(target=run_live_nifty50_scan, args=(kite,), daemon=True)
    pre_market_thread.start()
    live_scanner_thread.start()
    
    logger.info("Listening for backtest jobs...")
    while True:
        try:
            job_data_raw = redis_client.brpop('backtest_jobs', timeout=60)
            if job_data_raw:
                job_data = json.loads(job_data_raw[1])
                job_id = job_data.get('job_id')
                job_type = job_data.get('type')

                if job_type == 'nifty500_performance':
                    duration = job_data.get('duration', 30)
                    run_nifty500_performance_scan(kite, job_id, duration)
                elif job_type == '5ema_backtest':
                    run_5ema_backtest(kite, job_id)
        except Exception as e:
            logger.error(f"An error occurred in the backtester worker loop: {e}")
            time.sleep(10)

class Command(BaseCommand):
    help = 'Starts the Backtester Worker to process jobs from the Redis queue.'
    def handle(self, *args, **options):
        self.stdout.write("This command is now managed by 'run_services'.")