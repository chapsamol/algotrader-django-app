import logging
import threading
import time
import json
import pytz
import re
from datetime import datetime, time as dt_time, date, timedelta
from django.utils import timezone
from django.db import transaction, OperationalError
from .models import SimulationTrade, Account, User
from .utils import get_kite, get_strike_step, get_redis_connection
from django.conf import settings
from tenacity import retry, stop_after_attempt, wait_exponential

# --- Logger and Redis Client Setup ---
sim_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Global State Management for the Simulation Thread ---
simulation_thread_manager = {
    "lock": threading.Lock(),
    "bot_instance": None,
}

# --- NEW: Tolerance for open/low and open/high differences ---
OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008  # 0.08%

def is_simulation_window_open():
    """Checks if the current time is within the simulation window."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    # The full simulation window for monitoring
    sim_open = dt_time(9, 15, 5)
    sim_close = dt_time(15, 30, 0)
    return now.weekday() < 5 and sim_open <= now.time() <= sim_close

def calculate_total_pnl(open_trades, kite):
    """
    Calculates the total unrealized P&L for a list of open trades.
    """
    if not open_trades:
        sim_logger.debug("SIM_PNL: No open trades to calculate P&L for.")
        return 0
    
    net_pnl = 0
    symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
    try:
        quotes = kite.ltp(symbols_to_check)
    except Exception as e:
        sim_logger.error(f"SIM_PNL: Could not fetch quotes for P&L calculation: {e}")
        return 0

    for trade in open_trades:
        ltp_data = quotes.get(f"NFO:{trade.symbol}")
        if ltp_data:
            current_ltp = ltp_data['last_price']
            pnl = (current_ltp - trade.entry_price) * trade.lot_size
            net_pnl += pnl
    sim_logger.info(f"SIM_PNL: Calculated total unrealized P&L: {net_pnl:.2f}")
    return net_pnl

class SimulationBot:
    """
    Encapsulates all logic for running the F&O backtesting simulation for a single user.
    """
    def __init__(self, user, master_account):
        sim_logger.info(f"SIM ({user.username}): Initializing simulation bot.")
        self.user = user
        self.settings = master_account
        self.kite = get_kite(master_account)
        self.is_running = True
        self.redis_client = redis_client
        self.ist = pytz.timezone('Asia/Kolkata')
        
        # --- State and Caches ---
        self.nfo_instruments = []
        self.open_trades_cache = {}
        self.capital = 200000
        self.last_processed_date = None
        self.daily_pnl_target_hit = False

        # --- Redis Keys ---
        today_str = datetime.now(self.ist).date().isoformat()
        self.traded_symbols_key = f"user:{self.user.id}:sim_traded_symbols:{today_str}"
        self.exit_lock_key_prefix = f"user:{self.user.id}:sim_exit_lock:"
        self.trade_count_key = f"user:{self.user.id}:sim_trade_count:{today_str}"
        self.fno_symbols_key = "fno_symbols" # Key for all F&O stocks
        
        # --- NEW: Get underlying stock symbol from option symbol (e.g., 'TCS') ---
        self.symbol_regex = re.compile(r'([A-Z]+)\d{2}[A-Z]{3}\d{4}[A-Z]{2}')

        if not self.kite:
            sim_logger.error(f"SIM ({self.user.username}): Kite client is not available. Shutting down.")
            self.is_running = False
            return
        
        self.load_open_trades_to_cache()

    def daily_reset(self):
        """
        Resets the daily state for a new trading day based on IST.
        """
        now_ist = datetime.now(self.ist)
        current_ist_date = now_ist.date()
        reset_time = dt_time(20, 0) # 8 PM IST

        if self.last_processed_date != current_ist_date:
            sim_logger.info(f"SIM ({self.user.username}): New day detected ({current_ist_date}). Resetting daily state.")
            self.daily_pnl_target_hit = False
            self.last_processed_date = current_ist_date
            
            self.redis_client.set(self.trade_count_key, 0, ex=86400)
            self.redis_client.delete(self.traded_symbols_key)
            self.load_open_trades_to_cache()
            
            # Delete old simulation trades from the database for a clean start
            try:
                trades_deleted, _ = SimulationTrade.objects.filter(user=self.user, status__in=['OPEN', 'CLOSED']).delete()
                sim_logger.info(f"SIM ({self.user.username}): Deleted {trades_deleted} old simulation trades from DB.")
            except Exception as e:
                sim_logger.error(f"SIM ({self.user.username}): Error during daily DB cleanup: {e}")


    def fetch_nfo_instruments(self):
        """Fetches and caches all NFO instruments for the session."""
        try:
            self.nfo_instruments = self.kite.instruments("NFO")
            sim_logger.info(f"SIM ({self.user.username}): Fetched {len(self.nfo_instruments)} NFO instruments.")
        except Exception as e:
            sim_logger.error(f"SIM ({self.user.username}): Could not fetch NFO instruments: {e}", exc_info=True)
            self.is_running = False

    def load_open_trades_to_cache(self):
        """Loads all open trades from the database into the in-memory cache."""
        open_trades = SimulationTrade.objects.filter(user=self.user, status='OPEN')
        self.open_trades_cache = {trade.id: trade for trade in open_trades}
        sim_logger.info(f"SIM ({self.user.username}): Loaded {len(self.open_trades_cache)} open trades into cache.")

    def find_option_contract(self, underlying_symbol, ltp, option_type):
        """Finds the nearest weekly expiry option contract for a given strike."""
        contracts = [i for i in self.nfo_instruments if i['name'] == underlying_symbol and i['instrument_type'] == option_type]
        if not contracts:
            sim_logger.warning(f"SIM: No contracts found for {underlying_symbol} {option_type}.")
            return None, None

        today = date.today()
        possible_expiries = sorted([c['expiry'] for c in contracts if c['expiry'] >= today])
        if not possible_expiries:
            sim_logger.warning(f"SIM: No future expiries found for {underlying_symbol}.")
            return None, None
        expiry = possible_expiries[0]

        contracts = [c for c in contracts if c['expiry'] == expiry]
        if not contracts: return None, None

        strike_step = get_strike_step(ltp)
        target_strike = round(ltp / strike_step) * strike_step

        for c in contracts:
            if c['strike'] == target_strike:
                sim_logger.info(f"SIM: Found option contract {c['tradingsymbol']} for {underlying_symbol}.")
                return c['tradingsymbol'], c['lot_size']
        return None, None
    
    def _get_underlying_symbol(self, option_symbol):
        """Extracts the underlying symbol from an option symbol."""
        match = self.symbol_regex.match(option_symbol)
        return match.group(1) if match else None

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2))
    def get_ltp(self, symbol):
        """Fetches the LTP for a single instrument with retry logic."""
        return self.kite.ltp(symbol)

    def place_sim_trade(self, stock, option_type):
        """Places a single simulated option trade and saves its snapshot."""
        try:
            current_trades = int(self.redis_client.get(self.trade_count_key) or 0)
            if current_trades >= 20:
                sim_logger.warning(f"SIM ({self.user.username}): Daily trade limit of 20 reached. Skipping new trade for {stock['symbol']}.")
                return

            symbol, lot_size = self.find_option_contract(stock['symbol'], stock['ltp'], option_type)
            if not symbol:
                sim_logger.warning(f"SIM ({self.user.username}): Could not find a suitable option for {stock['symbol']}. Skipping.")
                return

            ltp_data = self.get_ltp(f"NFO:{symbol}")
            entry_price = ltp_data[f"NFO:{symbol}"]['last_price']
            if entry_price == 0:
                sim_logger.warning(f"SIM ({self.user.username}): Entry price for {symbol} is 0 (illiquid). Skipping.")
                return

            investment = entry_price * lot_size
            target = entry_price * 2.0  # 100% target

            with transaction.atomic():
                trade = SimulationTrade.objects.create(
                    user=self.user,
                    symbol=symbol,
                    option_type=option_type,
                    entry_price=entry_price,
                    status='OPEN',
                    lot_size=lot_size,
                    high_water_mark=entry_price,
                    investment_amount=investment,
                    target_price=target,
                )
                self.open_trades_cache[trade.id] = trade
                # Store the underlying symbol to prevent re-trading
                self.redis_client.sadd(self.traded_symbols_key, stock['symbol'])
                self.redis_client.incr(self.trade_count_key)
            
            sim_logger.info(f"SIM ENTRY ({current_trades + 1}/20): Placed CALL for {symbol} at {entry_price:.2f}.")
        except Exception as e:
            sim_logger.error(f"SIM ({self.user.username}): Error entering trade for {stock['symbol']}: {e}", exc_info=True)

    def monitor_and_manage_trades(self):
        """
        Monitors open trades for exit conditions (target and day's high/low).
        """
        if not self.open_trades_cache:
            return

        live_ohlc_data_raw = self.redis_client.get('live_ohlc_data')
        if not live_ohlc_data_raw:
            sim_logger.warning("SIM: No live OHLC data available for monitoring.")
            return
        
        live_ohlc_data = json.loads(live_ohlc_data_raw)
        
        for trade_id, trade in list(self.open_trades_cache.items()):
            underlying_symbol = self._get_underlying_symbol(trade.symbol)
            if not underlying_symbol:
                sim_logger.warning(f"SIM: Could not parse underlying symbol from {trade.symbol}. Skipping monitoring.")
                continue

            stock_live_data = live_ohlc_data.get(underlying_symbol)
            if not stock_live_data or 'ltp' not in stock_live_data or 'high' not in stock_live_data or 'low' not in stock_live_data:
                sim_logger.warning(f"SIM: Live data for underlying stock {underlying_symbol} not available. Skipping monitoring.")
                continue

            # Fetch both the option premium's LTP and the underlying stock's high/low
            option_ltp = self.get_ltp(f"NFO:{trade.symbol}")[f"NFO:{trade.symbol}"]['last_price']
            stock_ltp = stock_live_data['ltp']
            stock_day_high = stock_live_data['high']
            stock_day_low = stock_live_data['low']

            should_exit, exit_reason = False, ""
            
            # --- Check Exit Conditions ---
            if option_ltp >= trade.target_price:
                should_exit, exit_reason = True, "100% Premium Target Hit"
            # --- NEW: Check for underlying stock's day high/low breakout ---
            elif trade.option_type == 'CE' and stock_ltp <= stock_day_low:
                should_exit, exit_reason = True, "Underlying Stock Day Low Broken"
            elif trade.option_type == 'PE' and stock_ltp >= stock_day_high:
                should_exit, exit_reason = True, "Underlying Stock Day High Broken"
            
            if should_exit:
                self.exit_trade(trade, option_ltp, exit_reason)

    def exit_trade(self, trade, exit_price, reason):
        """Exits a single trade and updates the database, using a Redis lock."""
        lock_key = f"{self.exit_lock_key_prefix}{trade.id}"
        if self.redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                trade.exit_price = exit_price
                trade.pnl = (trade.exit_price - trade.entry_price) * trade.lot_size
                trade.status = "CLOSED"
                trade.exit_reason = reason
                trade.exit_time = timezone.now()
                trade.save()
                
                self.open_trades_cache.pop(trade.id, None)
                sim_logger.info(f"SIM EXIT: {trade.symbol} exited at {exit_price:.2f} due to {reason}. P&L: {trade.pnl:.2f}")
            except Exception as e:
                sim_logger.error(f"SIM ({self.user.username}): Error exiting trade {trade.symbol}: {e}", exc_info=True)
                self.redis_client.delete(lock_key)

    def check_portfolio_pnl(self):
        """Checks the total portfolio P&L against the daily limits."""
        if self.daily_pnl_target_hit:
            return
            
        open_trades = list(self.open_trades_cache.values())
        closed_trades_pnl = sum(t.pnl for t in SimulationTrade.objects.filter(user=self.user, status='CLOSED') if t.pnl is not None)
        unrealized_pnl = calculate_total_pnl(open_trades, self.kite)
        total_pnl = closed_trades_pnl + unrealized_pnl

        profit_target = self.capital * 0.20
        loss_limit = - (self.capital * 0.10)

        if total_pnl >= profit_target:
            sim_logger.warning(f"SIM ({self.user.username}): PORTFOLIO PROFIT TARGET HIT: {total_pnl:.2f}. Squaring off all positions.")
            self.exit_all_positions("Portfolio Profit Target")
            self.daily_pnl_target_hit = True
        elif total_pnl <= loss_limit:
            sim_logger.warning(f"SIM ({self.user.username}): PORTFOLIO STOP LOSS HIT: {total_pnl:.2f}. Squaring off all positions.")
            self.exit_all_positions("Portfolio Stop Loss")
            self.daily_pnl_target_hit = True

    def exit_all_positions(self, reason):
        """Exits all open simulation positions."""
        for trade in list(self.open_trades_cache.values()):
            try:
                ltp_data = self.get_ltp(f"NFO:{trade.symbol}")
                exit_price = ltp_data[f"NFO:{trade.symbol}"]['last_price'] if ltp_data else trade.entry_price
                self.exit_trade(trade, exit_price, reason)
            except Exception as e:
                sim_logger.error(f"SIM ({self.user.username}): Error exiting all positions for {trade.symbol}: {e}")

    def run(self):
        """The main loop for the simulation thread."""
        sim_logger.info(f"SIM: Starting for {self.user.username}")
        self.fetch_nfo_instruments()

        while self.is_running:
            self.daily_reset()
            now_ist = datetime.now(self.ist)

            # --- Check for forced exit time at 12:30 PM IST ---
            if now_ist.time() >= dt_time(12, 30):
                sim_logger.warning(f"SIM ({self.user.username}): 12:30 PM IST forced exit time reached. Squaring off all positions.")
                self.exit_all_positions("Time-Based Exit (12:30 PM)")
                self.is_running = False # Stop the bot after the forced exit
                continue
            
            if not is_simulation_window_open() or self.daily_pnl_target_hit:
                sim_logger.info(f"SIM ({self.user.username}): Market closed or daily P&L target hit. Sleeping.")
                time.sleep(10)
                continue

            try:
                live_ohlc_data_raw = self.redis_client.get('live_ohlc_data')
                live_ohlc_data = json.loads(live_ohlc_data_raw) if live_ohlc_data_raw else {}

                # --- NEW: Entry window from 9:15 AM to 9:30 AM IST ---
                if dt_time(9, 15) <= now_ist.time() <= dt_time(9, 30):
                    sim_logger.info("SIM: Entry window is open (9:15 AM - 9:30 AM). Checking for new trades.")
                    top_gainers_raw = self.redis_client.get('top_gainers')
                    top_losers_raw = self.redis_client.get('top_losers')
                    top_sectors_raw = self.redis_client.get('top_sectors')
                    bottom_sectors_raw = self.redis_client.get('bottom_sectors')
                    
                    gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
                    losers = json.loads(top_losers_raw) if top_losers_raw else []
                    top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                    bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []

                    top_gaining_sector_names = {s['symbol'] for s in top_sectors[:3]}
                    top_losing_sector_names = {s['symbol'] for s in bottom_sectors[:3]}

                    fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
                    traded_today_raw = self.redis_client.smembers(self.traded_symbols_key)
                    # If elements are bytes, decode; if already str, use as is
                    traded_today = {s.decode('utf-8') if isinstance(s, bytes) else s for s in traded_today_raw}
                    
                    # Call Option Entry Logic
                    for stock_candidate in gainers:
                        symbol = stock_candidate['symbol']
                        stock_sector = settings.STOCK_INDEX_MAPPING.get(symbol)
                        
                        if symbol in fno_stocks and symbol not in traded_today and stock_sector in top_gaining_sector_names:
                            real_time_stock_data = live_ohlc_data.get(symbol)
                            if not real_time_stock_data: continue
                            
                            open_price = real_time_stock_data.get('open', 0)
                            low_price = real_time_stock_data.get('low', open_price)
                            stock_volume = real_time_stock_data.get('volume', 0)

                            # Condition 1: Strict open == low OR Condition 2: Open-Low difference within tolerance
                            open_low_ok = (open_price == low_price) or \
                                          (open_price > 0 and (open_price - low_price) / open_price <= OPEN_LOW_HIGH_MAX_DIFF_PCT)

                            if open_low_ok and \
                               real_time_stock_data.get('ltp') >= real_time_stock_data.get('high') and \
                               stock_volume > 5000:
                                
                                real_time_stock_data['symbol'] = symbol
                                self.place_sim_trade(real_time_stock_data, 'CE')
                                # Break after placing one trade to prevent multiple entries in one loop cycle
                                break
                    
                    # Put Option Entry Logic
                    for stock_candidate in losers:
                        symbol = stock_candidate['symbol']
                        stock_sector = settings.STOCK_INDEX_MAPPING.get(symbol)
                        
                        if symbol in fno_stocks and symbol not in traded_today and stock_sector in top_losing_sector_names:
                            real_time_stock_data = live_ohlc_data.get(symbol)
                            if not real_time_stock_data: continue
                            
                            open_price = real_time_stock_data.get('open', 0)
                            high_price = real_time_stock_data.get('high', open_price)
                            stock_volume = real_time_stock_data.get('volume', 0)
                            
                            # Condition 1: Strict open == high OR Condition 2: High-Open difference within tolerance
                            open_high_ok = (open_price == high_price) or \
                                           (open_price > 0 and (high_price - open_price) / open_price <= OPEN_LOW_HIGH_MAX_DIFF_PCT)

                            if open_high_ok and \
                               real_time_stock_data.get('ltp') <= real_time_stock_data.get('low') and \
                               stock_volume > 5000:

                                real_time_stock_data['symbol'] = symbol
                                self.place_sim_trade(real_time_stock_data, 'PE')
                                break
                else:
                    sim_logger.info("SIM: Entry window is closed. Monitoring and managing existing positions only.")
                
                self.monitor_and_manage_trades()
                self.check_portfolio_pnl()

            except Exception as e:
                sim_logger.error(f"SIM ({self.user.username}): Unhandled error in loop: {e}", exc_info=True)

            time.sleep(5)

        sim_logger.info(f"SIM: Stopping for {self.user.username}")


def start_simulation(user):
    with simulation_thread_manager['lock']:
        if simulation_thread_manager.get('bot_instance'):
            sim_logger.warning("Simulation start requested, but it is already running.")
            return

        master_account = Account.objects.filter(user=user, is_master=True).first()
        if not master_account or not master_account.access_token:
            sim_logger.error("Cannot start simulation: Master account is not connected.")
            return

        bot = SimulationBot(user, master_account)
        simulation_thread_manager['bot_instance'] = bot
        
        thread = threading.Thread(target=bot.run, daemon=True)
        thread.start()
        sim_logger.info("--- Simulation Started ---")


def stop_simulation():
    with simulation_thread_manager['lock']:
        bot = simulation_thread_manager.get('bot_instance')
        if bot:
            sim_logger.info("--- Simulation Stop Requested ---")
            bot.is_running = False
            simulation_thread_manager['bot_instance'] = None
        else:
            sim_logger.warning("Simulation stop requested, but it was not running.")
