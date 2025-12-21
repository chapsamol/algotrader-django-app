import logging
import time
from datetime import datetime as dt, timedelta
import pytz
from django.core.management.base import BaseCommand
from django.conf import settings
from kiteconnect import KiteConnect, exceptions as kite_exceptions
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from trading.models import Account
from trading.utils import get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')

class Command(BaseCommand):
    help = 'Backtests 1-min breakout strategy for HINDCOPPER: 9:15 Red Candle High Breakout with Trailing SL.'

    def add_arguments(self, parser):
        # Updated default to 59 days as requested
        parser.add_argument('--days', type=int, default=59, help='Number of days to backtest')

    def _get_trading_days(self, kite, token, days_count):
        """Fetches the last N available daily candles to get valid trading dates."""
        to_date = dt.now(IST)
        # Increased buffer to days_count * 2 to safely cover 59 trading days including weekends/holidays
        from_date = to_date - timedelta(days=days_count * 2)
        
        try:
            candles = kite.historical_data(token, from_date, to_date, "day")
            return [c['date'].date() for c in candles[-days_count:]]
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error fetching trading days: {e}"))
            return []

    def run_backtest_for_symbol(self, kite, symbol, token, date, fixed_sma):
        """
        Backtests the strategy for a single symbol on a specific date.
        """
        from_dt = IST.localize(dt.combine(date, dt.min.time()))
        to_dt = IST.localize(dt.combine(date, dt.max.time()))

        try:
            # Kite historical data for minute time frame
            candles = kite.historical_data(token, from_dt, to_dt, "minute")
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error fetching minute data for {symbol} on {date}: {e}"))
            return []

        if not candles:
            return []

        # 1. Identify First Candle (9:15 AM)
        first_candle = candles[0]
        # Check if it is actually the 9:15 candle (Kite returns 09:15:00 for the 9:15-9:16 candle)
        if first_candle['date'].hour != 9 or first_candle['date'].minute != 15:
            return []

        # Rule: First candle must be RED (Close < Open)
        if first_candle['close'] >= first_candle['open']:
            self.stdout.write(f"[{date}] {symbol}: 9:15 candle not red. Skipping.")
            return []

        first_high = first_candle['high']
        
        trade_active = False
        breakout_found = False
        breakout_high = 0
        breakout_stats = {}
        
        entry_price = 0
        stop_loss = 0
        target_step = 0
        initial_risk = 0
        trail_count = 0
        
        day_results = []

        for i in range(1, len(candles)):
            candle = candles[i]
            
            # --- PHASE 1: Look for Breakout (Close above 9:15 high) ---
            if not breakout_found and not trade_active:
                if candle['close'] > first_high:
                    breakout_found = True
                    breakout_high = candle['high']
                    
                    # Store breakout parameters for reporting
                    breakout_stats = {
                        'time': candle['date'].strftime('%H:%M'),
                        'vol': candle['volume'],
                        'sma': fixed_sma,
                        'turnover': round(candle['volume'] * candle['close'], 2)
                    }
                    self.stdout.write(f"[{date}] Breakout confirmed at {breakout_stats['time']} | High: {breakout_high}")
                    continue

            # --- PHASE 2: Wait for Entry (Break of Breakout High) ---
            if breakout_found and not trade_active:
                if candle['high'] > breakout_high:
                    entry_price = breakout_high + 0.05 
                    initial_risk = entry_price * 0.005 # 0.5% SL
                    stop_loss = entry_price - initial_risk
                    target_step = initial_risk * 1.5   # 1:1.5 Ratio for trailing steps
                    
                    trade_active = True
                    self.stdout.write(self.style.SUCCESS(f"  -> ENTERED @ {entry_price} (SL: {round(stop_loss, 2)})"))
                    continue

            # --- PHASE 3: Manage Active Trade (Trailing SL) ---
            if trade_active:
                # Check Stop Loss
                if candle['low'] <= stop_loss:
                    exit_price = stop_loss
                    pnl = exit_price - entry_price
                    pnl_pct = (pnl / entry_price) * 100
                    
                    self.stdout.write(f"  -> EXIT @ {round(exit_price, 2)} | PnL: {round(pnl, 2)} ({round(pnl_pct, 2)}%)")
                    
                    day_results.append({
                        'date': date,
                        'entry': entry_price,
                        'exit': exit_price,
                        'pnl': pnl,
                        'stats': breakout_stats
                    })
                    trade_active = False
                    break # One trade per stock per day

                # Stepwise Trailing: 1:1.5 ratio
                # If price hits (Entry + (trail_count + 1) * target_step), move SL up by target_step
                while candle['high'] >= (entry_price + (trail_count + 1) * target_step):
                    trail_count += 1
                    stop_loss += target_step
                    self.stdout.write(f"    [TRAIL] New SL: {round(stop_loss, 2)} (Step {trail_count})")

        return day_results

    def handle(self, *args, **options):
        days_back = options['days']
        symbol = "HINDCOPPER"
        
        master_account = Account.objects.filter(is_master=True).first() or Account.objects.filter(user__is_superuser=True).first()
        if not master_account:
            self.stdout.write(self.style.ERROR("No master account found"))
            return

        kite = get_kite(master_account)
        
        # 1. Get Instrument Token
        try:
            instruments = kite.instruments("NSE")
            token = next((i['instrument_token'] for i in instruments if i['tradingsymbol'] == symbol), None)
            if not token:
                self.stdout.write(self.style.ERROR(f"Symbol {symbol} not found in NSE instruments."))
                return
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Kite Connection Error: {e}"))
            return

        # 2. Get Trading Days
        trading_dates = self._get_trading_days(kite, token, days_back)
        if not trading_dates:
            return

        self.stdout.write(self.style.SUCCESS(f"Backtesting {symbol} for {len(trading_dates)} days: {trading_dates}"))

        all_trades = []

        # 3. Process each day
        for t_date in trading_dates:
            # Calculate Fixed SMA for the symbol based on the 5 days prior to t_date
            # (Following your logic: Total Vol of last 5 days / 1875)
            try:
                hist_from = t_date - timedelta(days=10)
                hist_to = t_date - timedelta(days=1)
                daily_hist = kite.historical_data(token, hist_from, hist_to, "day")
                valid_5_days = daily_hist[-5:]
                total_vol = sum([d['volume'] for d in valid_5_days])
                fixed_sma = int(total_vol / 1875)
            except:
                fixed_sma = 0

            day_trades = self.run_backtest_for_symbol(kite, symbol, token, t_date, fixed_sma)
            all_trades.extend(day_trades)

        # 4. Final Summary Report
        self.stdout.write("\n" + "="*50)
        self.stdout.write(self.style.SUCCESS(f"BACKTEST SUMMARY: {symbol}"))
        self.stdout.write("="*50)
        
        if not all_trades:
            self.stdout.write("No trades triggered based on the criteria.")
        else:
            total_pnl = 0
            for trade in all_trades:
                total_pnl += trade['pnl']
                s = trade['stats']
                self.stdout.write(
                    f"Date: {trade['date']} | Entry: {trade['entry']} | Exit: {trade['exit']} | PnL: {round(trade['pnl'], 2)}\n"
                    f"   Breakout -> Vol: {s['vol']} | SMA: {s['sma']} | Turnover: {s['turnover']} | Time: {s['time']}"
                )
                self.stdout.write("-" * 30)
            
            self.stdout.write(self.style.SUCCESS(f"\nFinal Total PnL (Points): {round(total_pnl, 2)}"))
        self.stdout.write("="*50)