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
    help = 'Backtests 1-min breakout strategy for multiple stocks: 9:15 Red Candle High Breakout with Trailing SL.'

    # The comprehensive list of target stocks
    TARGET_STOCKS = [
        'ICRA', 'LINDEINDIA', 'ATUL', 'VSTTILLERS', 'JKCEMENT', 'PGHL', 'LUMAXIND', 'BLUEDART', 
        'CERA', 'PILANIINVS', 'FOSECOIND', 'VADILALIND', 'KICL', 'PFIZER', 'SUNDARMFIN', 
        'ORISSAMINE', 'LTTS', 'SANOFICONR', 'CRISIL', 'ECLERX', 'FINEORG', 'BAYERCROP', 
        'TVSSRICHAK', 'SANOFI', 'SHILCTECH', 'BASF', 'KINGFA', 'SCHAEFFLER', 'SMLMAH', 
        'AIAENG', 'CEATLTD', 'SWARAJENG', 'GRWRHITECH', 'ESCORTS', 'BANARISUG', 'AKZOINDIA', 
        'INGERRAND', 'VHL', 'FLUOROCHEM', 'KIRLOSIND', 'KMEW', 'RADICO', 'NETWEB', 
        'THANGAMAYL', 'SHRIPISTON', 'PRIVISCL', 'TIMKEN', 'GVT&D', 'ETHOSLTD', 'TCPLPACK', 
        'WAAREEENER', 'HINDCOPPER', 'ANANDRATHI', 'NDGL', 'ENRIN', 'LALPATHLAB', 'THERMAX',
        'GODFRYPHLP', 'BBL', 'CARTRADE', 'AJANTPHARM', 'BHARATRAS', 'ENDURANCE', 'PRUDENT',
        'AIIL', 'GLAXO', 'DATAPATTNS', 'DOMS', 'RATNAMANI', 'SHAILY', 'INTERARCH', 'GRSE',
        'HONDAPOWER', 'BALKRISIND', 'MTARTECH', 'HYUNDAI', 'JUBLCPL', 'COROMANDEL', 'RPGLIFE',
        'KDDL', 'CENTUM', 'FIEMIND', 'SAFARI', 'NBIFIN', 'POWERMECH', 'INDIAMART', 'V2RETAIL',
        'STYLAMIND', 'ANUP', 'TIIL', 'MASTEK', 'E2E', 'STYRENIX', 'MPSLTD'
    ]

    # Volume & Turnover criteria defined by user
    VOL_CRITERIA = [
        {'turnover': 80000000, 'mult': 4},
        {'turnover': 70000000, 'mult': 5},
        {'turnover': 60000000, 'mult': 7},
        {'turnover': 50000000, 'mult': 8},
        {'turnover': 40000000, 'mult': 9},
        {'turnover': 30000000, 'mult': 10},
        {'turnover': 20000000, 'mult': 12},
        {'turnover': 10000000, 'mult': 14},
    ]

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=59, help='Number of days to backtest')

    def _get_trading_days(self, kite, token, days_count):
        """Fetches the last N available daily candles to get valid trading dates."""
        to_date = dt.now(IST)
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
        # Rule: Minimum volume SMA must be 1000
        if fixed_sma < 1000:
            return []

        from_dt = IST.localize(dt.combine(date, dt.min.time()))
        to_dt = IST.localize(dt.combine(date, dt.max.time()))

        try:
            candles = kite.historical_data(token, from_dt, to_dt, "minute")
        except Exception:
            return []

        if not candles:
            return []

        # 1. Identify First Candle (9:15 AM)
        first_candle = candles[0]
        if first_candle['date'].hour != 9 or first_candle['date'].minute != 15:
            return []

        # Rule: First candle must be RED (Close < Open)
        if first_candle['close'] >= first_candle['open']:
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
                    
                    # Calculate Volume Stats for the breakout candle
                    current_turnover = candle['volume'] * candle['close']
                    current_multiplier = candle['volume'] / fixed_sma if fixed_sma > 0 else 0
                    
                    # Check if any one of the volume criteria is satisfied
                    criteria_met = False
                    for rule in self.VOL_CRITERIA:
                        if current_turnover >= rule['turnover'] and current_multiplier >= rule['mult']:
                            criteria_met = True
                            break
                    
                    if not criteria_met:
                        continue # Look for next breakout candle if criteria not met

                    breakout_found = True
                    breakout_high = candle['high']
                    
                    breakout_stats = {
                        'time': candle['date'].strftime('%H:%M'),
                        'vol': candle['volume'],
                        'sma': fixed_sma,
                        'multiplier': round(current_multiplier, 2),
                        'turnover': round(current_turnover, 2)
                    }
                    continue

            # --- PHASE 2: Wait for Entry (Price breaks breakout candle high) ---
            if breakout_found and not trade_active:
                if candle['high'] > breakout_high:
                    entry_price = breakout_high + 0.05 
                    initial_risk = entry_price * 0.005 # 0.5% SL
                    stop_loss = entry_price - initial_risk
                    target_step = initial_risk * 1.5   # 1:1.5 Trailing Step
                    trade_active = True
                    continue

            # --- PHASE 3: Manage Active Trade ---
            if trade_active:
                if candle['low'] <= stop_loss:
                    exit_price = stop_loss
                    day_results.append({
                        'date': date,
                        'entry': entry_price,
                        'exit': exit_price,
                        'pnl': exit_price - entry_price,
                        'stats': breakout_stats
                    })
                    trade_active = False
                    break # One trade per stock per day

                # Stepwise Trailing
                while candle['high'] >= (entry_price + (trail_count + 1) * target_step):
                    trail_count += 1
                    stop_loss += target_step

        return day_results

    def handle(self, *args, **options):
        days_back = options['days']
        
        master_account = Account.objects.filter(is_master=True).first() or Account.objects.filter(user__is_superuser=True).first()
        if not master_account:
            self.stdout.write(self.style.ERROR("No master account found"))
            return

        kite = get_kite(master_account)
        
        try:
            instruments = kite.instruments("NSE")
            instrument_map = {i['tradingsymbol']: i['instrument_token'] for i in instruments if i['tradingsymbol'] in self.TARGET_STOCKS}
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Kite Connection Error: {e}"))
            return

        benchmark_token = list(instrument_map.values())[0]
        trading_dates = self._get_trading_days(kite, benchmark_token, days_back)
        
        if not trading_dates:
            self.stdout.write(self.style.ERROR("Could not determine trading dates."))
            return

        self.stdout.write(self.style.SUCCESS(f"Starting 59-day backtest for {len(instrument_map)} stocks..."))

        overall_pnl = 0
        total_trades = 0

        for symbol, token in instrument_map.items():
            symbol_pnl = 0
            trades_in_symbol = 0
            
            for t_date in trading_dates:
                # 5-Day Fixed SMA Calculation
                try:
                    hist_from = t_date - timedelta(days=10)
                    hist_to = t_date - timedelta(days=1)
                    daily_hist = kite.historical_data(token, hist_from, hist_to, "day")
                    valid_5_days = daily_hist[-5:]
                    total_vol = sum([d['volume'] for d in valid_5_days])
                    fixed_sma = int(total_vol / 1875)
                except:
                    fixed_sma = 0

                results = self.run_backtest_for_symbol(kite, symbol, token, t_date, fixed_sma)
                for res in results:
                    symbol_pnl += res['pnl']
                    trades_in_symbol += 1
                    
                    # Detailed output for each trade
                    s = res['stats']
                    self.stdout.write(
                        f"TRADE: {symbol} | Date: {res['date']} | Entry: {res['entry']} | PnL: {round(res['pnl'], 2)}\n"
                        f"   Breakout -> Vol: {s['vol']} | SMA: {s['sma']} | Multiplier: {s['multiplier']}x | Turnover: {s['turnover']}"
                    )
            
            overall_pnl += symbol_pnl
            total_trades += trades_in_symbol
            time.sleep(0.05)

        self.stdout.write("\n" + "="*60)
        self.stdout.write(self.style.SUCCESS(f"FINAL BACKTEST SUMMARY"))
        self.stdout.write("="*60)
        self.stdout.write(f"Total Stocks: {len(instrument_map)} | Total Trades: {total_trades}")
        self.stdout.write(self.style.SUCCESS(f"Grand Total PnL (Points): {round(overall_pnl, 2)}"))
        self.stdout.write("="*60)