import logging
import threading
import time
import json
import redis
import ssl
import pytz
from datetime import datetime, time as dt_time, date
from django.utils import timezone
from .models import SimulationTrade, Account
from .utils import get_kite, get_strike_step, round_to_tick
from django.conf import settings

sim_logger = logging.getLogger(__name__)
redis_client = redis.from_url(settings.REDIS_URL, ssl_cert_reqs=ssl.CERT_NONE, decode_responses=True)

sim_state = {
    "lock": threading.Lock(),
    "running": False,
    "thread": None,
    "user": None,
    "master_account": None,
    "daily_trade_count": 0,
    "last_processed_date": None,
}


def daily_reset_check():
    """Resets the daily trade count if the date has changed."""
    today = date.today()
    if sim_state.get('last_processed_date') != today:
        sim_logger.info(f"New day detected for simulation. Resetting daily trade count for {today}.")
        sim_state['daily_trade_count'] = 0
        sim_state['last_processed_date'] = today


def is_simulation_window_open():
    """Checks if the current time is within the simulation window (9:15 AM to 9:30 AM IST)."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    sim_open = dt_time(9, 15)
    sim_close = dt_time(9, 30)
    return now.weekday() < 5 and sim_open <= now.time() <= sim_close


def monitor_and_manage_trades():
    """Monitors open simulation trades for exit conditions."""
    open_trades = SimulationTrade.objects.filter(user=sim_state['user'], status='OPEN')
    if not open_trades:
        return

    symbols_to_check = list(open_trades.values_list('symbol', flat=True))
    if not symbols_to_check:
        return

    kite = get_kite(sim_state['master_account'])
    if not kite:
        sim_logger.error("Simulation monitor: Master account not connected.")
        return

    try:
        quotes = kite.ltp([f"NFO:{s}" for s in symbols_to_check])
    except Exception as e:
        sim_logger.error(f"Simulation monitor: Could not fetch quotes. Reason: {e}")
        return

    for trade in open_trades:
        current_ltp = quotes.get(f"NFO:{trade.symbol}", {}).get('last_price')
        if not current_ltp:
            continue

        pnl_points = current_ltp - trade.entry_price

        # Update High Water Mark for TSL
        if current_ltp > trade.high_water_mark:
            trade.high_water_mark = current_ltp
            trade.save()

        # Check Exit Conditions
        target_price = trade.entry_price * 2.0  # 100% target
        stop_loss_price = trade.entry_price * 0.8  # 20% stop loss
        trailing_stop_loss_price = trade.high_water_mark * 0.8  # 20% TSL from high

        exit_reason = None
        if current_ltp >= target_price:
            exit_reason = "Target Hit"
        elif current_ltp <= stop_loss_price:
            exit_reason = "Stop Loss Hit"
        elif current_ltp <= trailing_stop_loss_price:
            exit_reason = "Trailing SL Hit"

        if exit_reason:
            trade.exit_price = current_ltp
            trade.exit_time = timezone.now()
            trade.status = "CLOSED"
            trade.pnl = pnl_points
            trade.exit_reason = exit_reason
            trade.save()
            sim_logger.info(f"SIM EXIT [{exit_reason}]: {trade.symbol} at {current_ltp}. P&L: {pnl_points:.2f}")


def enter_new_trades():
    """Enters new simulation trades based on market opportunities from Redis."""
    with sim_state['lock']:
        if sim_state['daily_trade_count'] >= 6:
            return  # Daily trade limit reached

    try:
        top_gainers_raw = redis_client.get('top_gainers')
        top_losers_raw = redis_client.get('top_losers')

        gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
        losers = json.loads(top_losers_raw) if top_losers_raw else []

        all_opportunities = gainers + losers

        # Filter opportunities to only include stocks from the F&O list
        fno_opportunities = [s for s in all_opportunities if s['symbol'] in settings.SIMULATION_FNO_STOCKS]

        if not fno_opportunities:
            return

        open_symbols = list(
            SimulationTrade.objects.filter(user=sim_state['user'], status='OPEN').values_list('symbol', flat=True))
        kite = get_kite(sim_state['master_account'])
        if not kite:
            sim_logger.error("Simulation entry: Master account not connected.")
            return

        for stock in fno_opportunities:
            with sim_state['lock']:
                if sim_state['daily_trade_count'] >= 6:
                    break

            underlying_symbol = stock['symbol']
            option_type = 'CE' if stock['change'] > 0 else 'PE'

            try:
                ltp = stock['ltp']
                step = get_strike_step(ltp)
                percentage = sim_state['master_account'].option_strike_percentage / 100.0

                if option_type == 'CE':
                    target_price = ltp * (1 + percentage)
                else:
                    target_price = ltp * (1 - percentage)

                strike_price = round(target_price / step) * step

                instruments = kite.instruments("NFO")
                potential_options = [
                    inst for inst in instruments
                    if inst['name'] == underlying_symbol and inst['strike'] == strike_price and inst[
                        'instrument_type'] == option_type and inst['expiry'] > datetime.now().date()
                ]
                if not potential_options: continue

                potential_options.sort(key=lambda x: x['expiry'])
                option_instrument = potential_options[0]

                if option_instrument['tradingsymbol'] in open_symbols:
                    continue

                option_ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
                option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
                if option_ltp == 0: continue

                sim_trade = SimulationTrade.objects.create(
                    user=sim_state['user'],
                    symbol=option_instrument['tradingsymbol'],
                    option_type=option_type,
                    entry_price=option_ltp,
                    status='OPEN',
                    high_water_mark=option_ltp
                )
                sim_logger.info(f"SIM ENTRY: {sim_trade.symbol} at {sim_trade.entry_price}")
                with sim_state['lock']:
                    sim_state['daily_trade_count'] += 1

            except Exception as e:
                sim_logger.error(f"Error entering sim trade for {underlying_symbol}: {e}")
    except Exception as e:
        sim_logger.error(f"Error in enter_new_trades (Redis connection or JSON parsing): {e}")


def simulation_loop():
    """The main loop for the simulation thread."""
    while sim_state.get('running'):
        daily_reset_check()

        if is_simulation_window_open():
            try:
                enter_new_trades()
                monitor_and_manage_trades()
            except Exception as e:
                sim_logger.error(f"Error in simulation loop: {e}", exc_info=True)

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