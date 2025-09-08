# trading/simulation.py

import logging
import threading
import time
import json
import pytz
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

def is_simulation_window_open():
    """Checks if the current time is within the simulation window."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    # --- FIX: Changed the simulation window to 9:15 AM - 3:30 PM ---
    sim_open = dt_time(9, 15, 5)
    sim_close = dt_time(15, 30, 0)
    return now.weekday() < 5 and sim_open <= now.time() <= sim_close

def calculate_total_pnl(open_trades, kite):
    """
    Calculates the total unrealized P&L for a list of open trades.
    """
    if not open_trades:
        return 0
    
    net_pnl = 0
    symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
    try:
        quotes = kite.ltp(symbols_to_check)
    except Exception as e:
        sim_logger.error(f"Could not fetch quotes for P&L calculation: {e}")
        return 0

    for trade in open_trades:
        ltp_data = quotes.get(f"NFO:{trade.symbol}")
        if ltp_data:
            current_ltp = ltp_data['last_price']
            pnl = (current_ltp - trade.entry_price) * trade.lot_size
            net_pnl += pnl
    return net_pnl

class SimulationBot:
    """
    Encapsulates all logic for running the F&O backtesting simulation for a single user.
    """
    def __init__(self, user, master_account):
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
        self.traded_symbols_key = f"user:{self.user.id}:sim_traded_symbols:{date.today()}"
        self.exit_lock_key_prefix = f"user:{self.user.id}:sim_exit_lock:"
        # --- FIX: Added a key to track the daily trade count ---
        self.trade_count_key = f"user:{self.user.id}:sim_trade_count:{date.today()}"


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
            # --- FIX: Reset the daily trade count at the start of a new day ---
            self.redis_client.set(self.trade_count_key, 0, ex=86400) # Expire after 24 hours
            self.load_open_trades_to_cache()

        reset_flag_key = f"sim_reset_flag:{self.user.id}:{current_ist_date}"

        if now_ist.time() >= reset_time:
            if self.redis_client.set(reset_flag_key, 1, nx=True, ex=8 * 3600):
                sim_logger.info(f"SIM ({self.user.username}): Post-market reset triggered for {current_ist_date}.")
                
                trades_deleted, _ = SimulationTrade.objects.filter(user=self.user).delete()
                sim_logger.info(f"SIM ({self.user.username}): Deleted {trades_deleted} old simulation trades.")

                self.open_trades_cache = {}
                
                self.redis_client.delete(f"user:{self.user.id}:sim_traded_symbols:{current_ist_date}")


    def fetch_nfo_instruments(self):
        """Fetches and caches all NFO instruments for the session."""
        try:
            self.nfo_instruments = self.kite.instruments("NFO")
            sim_logger.info(f"SIM ({self.user.username}): Fetched {len(self.nfo_instruments)} NFO instruments.")
        except Exception as e:
            sim_logger.error(f"SIM ({self.user.username}): Could not fetch NFO instruments: {e}")
            self.is_running = False

    def load_open_trades_to_cache(self):
        """Loads all open trades from the database into the in-memory cache."""
        open_trades = SimulationTrade.objects.filter(user=self.user, status='OPEN')
        self.open_trades_cache = {trade.id: trade for trade in open_trades}
        sim_logger.info(f"SIM ({self.user.username}): Loaded {len(self.open_trades_cache)} open trades into cache.")

    def find_option_contract(self, underlying_symbol, ltp, option_type):
        """Finds the nearest weekly expiry option contract for a given strike."""
        contracts = [i for i in self.nfo_instruments if i['name'] == underlying_symbol and i['instrument_type'] == option_type]
        if not contracts: return None, None

        today = date.today()
        possible_expiries = sorted([c['expiry'] for c in contracts if c['expiry'] >= today])
        if not possible_expiries: return None, None
        expiry = possible_expiries[0]

        contracts = [c for c in contracts if c['expiry'] == expiry]
        if not contracts: return None, None

        strike_step = get_strike_step(ltp)
        target_strike = round(ltp / strike_step) * strike_step

        for c in contracts:
            if c['strike'] == target_strike:
                return c['tradingsymbol'], c['lot_size']
        return None, None

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2))
    def get_ltp(self, symbol):
        """Fetches the LTP for a single instrument with retry logic."""
        return self.kite.ltp(symbol)

    def place_sim_trade(self, stock, option_type):
        """Places a single simulated option trade and saves its snapshot."""
        try:
            # --- FIX: Check the daily trade limit before placing a new trade ---
            current_trades = int(self.redis_client.get(self.trade_count_key) or 0)
            if current_trades >= 20:
                sim_logger.info(f"SIM ({self.user.username}): Daily trade limit of 20 reached. Skipping new trade for {stock['symbol']}.")
                return

            symbol, lot_size = self.find_option_contract(stock['symbol'], stock['ltp'], option_type)
            if not symbol:
                sim_logger.warning(f"SIM ({self.user.username}): Could not find a suitable option for {stock['symbol']}.")
                return

            ltp_data = self.get_ltp(f"NFO:{symbol}")
            entry_price = ltp_data[f"NFO:{symbol}"]['last_price']
            if entry_price == 0: return

            investment = entry_price * lot_size
            target = entry_price * 1.50
            stop_loss = entry_price * 0.89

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
                stop_loss_price=stop_loss,
            )
            self.open_trades_cache[trade.id] = trade
            self.redis_client.sadd(self.traded_symbols_key, stock['symbol'])
            # --- FIX: Increment the trade counter after successfully placing a trade ---
            self.redis_client.incr(self.trade_count_key)
            sim_logger.info(f"SIM ENTRY ({current_trades + 1}/20): {symbol} at {entry_price} for {stock['symbol']}.")
        except Exception as e:
            sim_logger.error(f"SIM ({self.user.username}): Error entering trade for {stock['symbol']}: {e}")

    def monitor_and_manage_trades(self):
        """Monitors open trades for exit conditions (target, SL, TSL)."""
        if not self.open_trades_cache:
            return

        symbols_to_check = [f"NFO:{trade.symbol}" for trade in self.open_trades_cache.values()]
        try:
            quotes = self.kite.ltp(symbols_to_check)
        except Exception as e:
            sim_logger.error(f"SIM ({self.user.username}): Could not fetch quotes for monitoring: {e}")
            return

        for trade_id, trade in list(self.open_trades_cache.items()):
            ltp_data = quotes.get(f"NFO:{trade.symbol}")
            if not ltp_data: continue
            
            current_ltp = ltp_data['last_price']
            trade.high_water_mark = max(trade.high_water_mark, current_ltp)

            trailing_sl_price = trade.high_water_mark * 0.95

            should_exit, exit_reason = False, ""
            if current_ltp >= trade.target_price: should_exit, exit_reason = True, "Target Hit"
            elif current_ltp <= trade.stop_loss_price: should_exit, exit_reason = True, "Stop Loss Hit"
            elif current_ltp <= trailing_sl_price: should_exit, exit_reason = True, "Trailing SL Hit"

            if should_exit:
                trade.trailing_stop_loss_price = trailing_sl_price
                self.exit_trade(trade, current_ltp, exit_reason)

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
                sim_logger.info(f"SIM EXIT: {trade.symbol} at {exit_price} due to {reason}. P&L: {trade.pnl:.2f}")
            except Exception as e:
                sim_logger.error(f"SIM ({self.user.username}): Error exiting trade {trade.symbol}: {e}")
                self.redis_client.delete(lock_key)

    def check_portfolio_pnl(self):
        """Checks the total portfolio P&L against the daily limits."""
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
            ltp_data = self.get_ltp(f"NFO:{trade.symbol}")
            exit_price = ltp_data[f"NFO:{trade.symbol}"]['last_price'] if ltp_data else trade.entry_price
            self.exit_trade(trade, exit_price, reason)

    def run(self):
        """The main loop for the simulation thread."""
        sim_logger.info(f"SIM: Starting for {self.user.username}")
        self.fetch_nfo_instruments()

        while self.is_running:
            self.daily_reset()

            if not is_simulation_window_open() or self.daily_pnl_target_hit:
                time.sleep(10)
                continue

            try:
                live_ohlc_data_raw = self.redis_client.get('live_ohlc_data')
                live_ohlc_data = json.loads(live_ohlc_data_raw) if live_ohlc_data_raw else {}

                top_gainers_raw = self.redis_client.get('top_gainers')
                top_losers_raw = self.redis_client.get('top_losers')
                gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
                losers = json.loads(top_losers_raw) if top_losers_raw else []

                # --- Fetch and process sector data ---
                top_sectors_raw = self.redis_client.get('top_sectors')
                bottom_sectors_raw = self.redis_client.get('bottom_sectors')
                top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                
                # --- MODIFIED: Restrict to only the top 2 sectors ---
                top_gaining_sector_names = {s['symbol'] for s in top_sectors[:2]}
                top_losing_sector_names = {s['symbol'] for s in bottom_sectors[:2]}

                fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
                traded_today_raw = self.redis_client.smembers(self.traded_symbols_key)
                traded_today = {s.decode('utf-8') for s in traded_today_raw}
                
                for stock_candidate in gainers:
                    symbol = stock_candidate['symbol']
                    stock_sector = stock_candidate.get('sector')
                    if symbol in fno_stocks and symbol not in traded_today and stock_sector in top_gaining_sector_names:
                        real_time_stock_data = live_ohlc_data.get(symbol)
                        if not real_time_stock_data:
                            continue
                        
                        stock_volume = real_time_stock_data.get('volume', 0)
                        if real_time_stock_data.get('open') == real_time_stock_data.get('low') and \
                           real_time_stock_data.get('ltp') >= real_time_stock_data.get('high') and \
                           stock_volume > 5000:
                            
                            real_time_stock_data['symbol'] = symbol
                            self.place_sim_trade(real_time_stock_data, 'CE')
                
                for stock_candidate in losers:
                    symbol = stock_candidate['symbol']
                    stock_sector = stock_candidate.get('sector')
                    if symbol in fno_stocks and symbol not in traded_today and stock_sector in top_losing_sector_names:
                        real_time_stock_data = live_ohlc_data.get(symbol)
                        if not real_time_stock_data:
                            continue
                        
                        stock_volume = real_time_stock_data.get('volume', 0)
                        if real_time_stock_data.get('open') == real_time_stock_data.get('high') and \
                           real_time_stock_data.get('ltp') <= real_time_stock_data.get('low') and \
                           stock_volume > 5000:

                            real_time_stock_data['symbol'] = symbol
                            self.place_sim_trade(real_time_stock_data, 'PE')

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

