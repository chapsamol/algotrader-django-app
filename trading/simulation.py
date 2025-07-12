# =============================================================================
# trading/simulation.py
# =============================================================================
import logging
import threading
import time
import json
import redis
import pytz
import ssl
from datetime import datetime, time as dt_time, date
from django.utils import timezone
from .models import SimulationTrade, Account
from .utils import get_kite, get_strike_step, round_to_tick
from django.conf import settings
sim_logger = logging.getLogger(__name__)

# try:
#     redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
#     redis_client.ping()
# except Exception as e:
#     sim_logger.error(f"Simulation: Could not connect to Redis: {e}")
#     redis_client = None

# FIX: New robust Redis connection logic
try:
    if settings.REDIS_URL.startswith('rediss://'):
        redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)
    else:
        redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    redis_client.ping()
    logger.info("IV Scanner Worker: Successfully connected to Redis.")
except Exception as e:
    logger.error(f"IV Scanner Worker: Could not connect to Redis: {e}")
    redis_client = None
sim_state = {
    "lock": threading.Lock(),
    "running": False,
    "thread": None,
    "user": None,
    "master_account": None,
    "tier": 1,
    "daily_profit_target_hit": False,
    "last_processed_date": None,
    "fno_instruments": [],
    "monitored_gainer": None,
    "monitored_loser": None,
}


def daily_reset():
    """Resets the daily state for the simulation."""
    today = date.today()
    if sim_state.get('last_processed_date') != today:
        sim_logger.info(f"New day for simulation. Resetting daily state for {today}.")
        with sim_state['lock']:
            sim_state['tier'] = 1
            sim_state['daily_profit_target_hit'] = False
            sim_state['monitored_gainer'] = None
            sim_state['monitored_loser'] = None
            sim_state['last_processed_date'] = today
            sim_state['fno_instruments'] = []


def is_simulation_window_open():
    """Checks if the current time is within the simulation window (9:15 AM to 1:00 PM IST)."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    sim_open = dt_time(9, 15)
    sim_close = dt_time(13, 0)
    return now.weekday() < 5 and sim_open <= now.time() <= sim_close


def get_live_data_from_redis():
    """Fetches and decodes live data from Redis."""
    if not redis_client:
        return {}
    try:
        live_data_raw = redis_client.get('live_data')
        return json.loads(live_data_raw) if live_data_raw else {}
    except Exception as e:
        sim_logger.error(f"Error getting live data from Redis: {e}")
        return {}


def calculate_current_pnl_and_capital(open_trades, kite):
    if not open_trades:
        return 0, 0
    net_pnl = 0
    deployed_capital = 0
    symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
    try:
        quotes = kite.ltp(symbols_to_check)
    except Exception as e:
        sim_logger.error(f"Could not fetch quotes for P&L calculation: {e}")
        return 0, 0
    for trade in open_trades:
        deployed_capital += trade.entry_price * trade.lot_size
        ltp_data = quotes.get(f"NFO:{trade.symbol}")
        if ltp_data:
            current_ltp = ltp_data['last_price']
            net_pnl += (current_ltp - trade.entry_price) * trade.lot_size
    sim_logger.info(f"Calculated P&L: {net_pnl:.2f}, Deployed Capital: {deployed_capital:.2f}")
    return net_pnl, deployed_capital


def exit_all_positions():
    open_trades = SimulationTrade.objects.filter(user=sim_state['user'], status='OPEN')
    sim_logger.info(f"Exiting all {len(open_trades)} open simulation positions due to profit target.")
    for trade in open_trades:
        trade.status = "CLOSED"
        trade.exit_reason = "Portfolio Profit Target Hit"
        trade.exit_time = timezone.now()
        trade.save()
    sim_logger.info("All open simulation positions have been marked as closed.")


def place_sim_trade(account, kite, stock, option_type, instruments):
    try:
        underlying_symbol = stock['symbol']
        open_symbols = list(
            SimulationTrade.objects.filter(user=sim_state['user'], status='OPEN').values_list('symbol', flat=True))
        ltp = stock['ltp']
        step = get_strike_step(ltp)
        percentage = account.option_strike_percentage / 100.0
        target_price = ltp * (1 + percentage) if option_type == 'CE' else ltp * (1 - percentage)
        strike_price = round(target_price / step) * step

        potential_options = [
            inst for inst in instruments
            if inst['name'] == underlying_symbol and inst['strike'] == strike_price and inst[
                'instrument_type'] == option_type and inst['expiry'] > datetime.now().date()
        ]
        if not potential_options: return

        potential_options.sort(key=lambda x: x['expiry'])
        option_instrument = potential_options[0]

        if option_instrument['tradingsymbol'] in open_symbols: return

        option_ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
        option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
        if option_ltp == 0: return

        SimulationTrade.objects.create(
            user=sim_state['user'],
            symbol=option_instrument['tradingsymbol'],
            option_type=option_type,
            entry_price=option_ltp,
            status='OPEN',
            lot_size=option_instrument['lot_size']
        )
        sim_logger.info(
            f"SIM ENTRY: Placed {option_type} trade for {underlying_symbol} -> {option_instrument['tradingsymbol']} at {option_ltp}")
    except Exception as e:
        sim_logger.error(f"Error entering sim trade for {stock['symbol']}: {e}")


def update_monitored_stocks():
    """Periodically fetches the top stocks from Redis based on the current tier."""
    while True:
        try:
            with sim_state['lock']:
                current_tier = sim_state['tier']

            top_gainers_raw = redis_client.get('top_gainers')
            top_losers_raw = redis_client.get('top_losers')

            gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
            losers = json.loads(top_losers_raw) if top_losers_raw else []

            fno_gainers = [s for s in gainers if s['symbol'] in settings.SIMULATION_FNO_STOCKS]
            fno_losers = [s for s in losers if s['symbol'] in settings.SIMULATION_FNO_STOCKS]

            with sim_state['lock']:
                gainer_to_monitor = fno_gainers[current_tier - 1] if len(fno_gainers) >= current_tier else None
                loser_to_monitor = fno_losers[current_tier - 1] if len(fno_losers) >= current_tier else None

                if gainer_to_monitor and (
                        not sim_state['monitored_gainer'] or sim_state['monitored_gainer']['symbol'] !=
                        gainer_to_monitor['symbol']):
                    sim_logger.info(
                        f"Tier {current_tier}: Now monitoring GAINER {gainer_to_monitor['symbol']} for breakout.")
                    sim_state['monitored_gainer'] = gainer_to_monitor

                if loser_to_monitor and (
                        not sim_state['monitored_loser'] or sim_state['monitored_loser']['symbol'] != loser_to_monitor[
                    'symbol']):
                    sim_logger.info(
                        f"Tier {current_tier}: Now monitoring LOSER {loser_to_monitor['symbol']} for breakdown.")
                    sim_state['monitored_loser'] = loser_to_monitor

        except Exception as e:
            sim_logger.error(f"Error updating monitored stocks: {e}")
        time.sleep(10)


def check_for_sim_breakouts(account, kite, live_data, instruments):
    """Checks live data for day high/low breakouts to trigger sim trades."""
    if sim_state.get('daily_profit_target_hit'): return

    with sim_state['lock']:
        gainer = sim_state.get('monitored_gainer')
        loser = sim_state.get('monitored_loser')

    today_trades = SimulationTrade.objects.filter(entry_time__date=date.today())

    if gainer and not today_trades.filter(symbol__contains=gainer['symbol']).exists():
        if gainer['ltp'] >= gainer['day_high']:
            sim_logger.info(f"SIM BREAKOUT: {gainer['symbol']} broke day high. Placing CE trade.")
            place_sim_trade(account, kite, gainer, 'CE', instruments)

    if loser and not today_trades.filter(symbol__contains=loser['symbol']).exists():
        if loser['ltp'] <= loser['day_low']:
            sim_logger.info(f"SIM BREAKDOWN: {loser['symbol']} broke day low. Placing PE trade.")
            place_sim_trade(account, kite, loser, 'PE', instruments)


def simulation_loop():
    """The main loop for the simulation thread."""
    kite = get_kite(sim_state['master_account'])
    if not kite:
        sim_logger.error("Simulation cannot start: Master account not connected.")
        return

    monitoring_thread = threading.Thread(target=update_monitored_stocks, daemon=True)
    monitoring_thread.start()

    while sim_state.get('running'):
        daily_reset()

        if not is_simulation_window_open() or sim_state['daily_profit_target_hit']:
            time.sleep(10)
            continue

        if not sim_state['fno_instruments']:
            sim_logger.info("Fetching F&O instruments for the day...")
            sim_state['fno_instruments'] = kite.instruments("NFO")

        try:
            live_data = get_live_data_from_redis()
            if not live_data:
                time.sleep(2)
                continue

            check_for_sim_breakouts(sim_state['master_account'], kite, live_data, sim_state['fno_instruments'])

            open_trades = SimulationTrade.objects.filter(user=sim_state['user'], status='OPEN')
            if not open_trades:
                time.sleep(10)
                continue

            net_pnl, deployed_capital = calculate_current_pnl_and_capital(open_trades, kite)

            if deployed_capital > 0 and (net_pnl / deployed_capital) >= 0.50:
                sim_logger.info(f"Daily profit target of 50% hit. Exiting all positions.")
                exit_all_positions()
                sim_state['daily_profit_target_hit'] = True
                continue

            if deployed_capital > 0:
                loss_percentage = abs(net_pnl / deployed_capital) if net_pnl < 0 else 0
                with sim_state['lock']:
                    if sim_state['tier'] == 1 and loss_percentage >= 0.20:
                        sim_logger.info(f"Net loss >= 20%. Advancing to Tier 2 monitoring.")
                        sim_state['tier'] = 2
                    elif sim_state['tier'] == 2 and loss_percentage >= 0.40:
                        sim_logger.info(f"Net loss >= 40%. Advancing to Tier 3 monitoring.")
                        sim_state['tier'] = 3

        except Exception as e:
            sim_logger.error(f"Error in main simulation loop: {e}", exc_info=True)

        time.sleep(10)

    sim_logger.info("Simulation loop has stopped.")


def start_simulation(user):
    with sim_state['lock']:
        if sim_state['running']:
            sim_logger.warning("Simulation start requested, but it is already running.")
            return

        master_account = Account.objects.filter(user=user, is_master=True).first()
        if not master_account or not master_account.access_token:
            sim_logger.error("Cannot start simulation: Master account is not connected.")
            return

        sim_state['user'] = user
        sim_state['master_account'] = master_account
        sim_state['running'] = True
        sim_state['last_processed_date'] = None

        thread = threading.Thread(target=simulation_loop, daemon=True)
        thread.start()
        sim_state['thread'] = thread
        sim_logger.info("--- Simulation Started ---")


def stop_simulation():
    with sim_state['lock']:
        if sim_state['running']:
            sim_logger.info("--- Simulation Stop Requested ---")
            sim_state['running'] = False
            sim_state['thread'] = None
        else:
            sim_logger.warning("Simulation stop requested, but it was not running.")
