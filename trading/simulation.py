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
from .utils import get_strike_step, get_redis_connection
from django.conf import settings
from tenacity import retry, stop_after_attempt, wait_exponential
import math
# --- Logger and Redis Client Setup ---
sim_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()
# --- Global State Management for the Simulation Thread ---
simulation_thread_manager = {
    "lock": threading.Lock(),
    "bot_instance": None,
}
# --- Tolerance for open/low and open/high differences (0.08%) ---
OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008 # 0.08%
# --- NEW: Minimum momentum required for entry (0.2%) ---
MIN_MOMENTUM_PCT = 0.002 # 0.2%
# --- Liquidity Check Constants ---
MAX_SPREAD_PCT = 0.05 # 5% max spread for liquidity
MIN_ASK_QUANTITY = 1000 # Minimum ask quantity for liquidity
# --- Trade Limits ---
PER_TRADE_CAPITAL = 40000
MAX_PER_LOT_CAPITAL = 15000
MAX_CE_TRADES = 5
MAX_PE_TRADES = 5
def is_simulation_window_open():
    """Checks if the current time is within the simulation window."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    # The full simulation window for monitoring
    sim_open = dt_time(9, 15, 10)
    sim_close = dt_time(15, 30, 0)
    result = now.weekday() < 5 and sim_open <= now.time() <= sim_close
    sim_logger.debug(f"SIM_WINDOW: Current time {now.time()}, window open: {result}")
    return result
def parse_date_safe(expiry_raw):
    """Try multiple common expiry formats; return a date or None."""
    if not expiry_raw:
        return None
    if isinstance(expiry_raw, date):
        return expiry_raw
    if isinstance(expiry_raw, datetime):
        return expiry_raw.date()
    s = str(expiry_raw).strip()
    # common formats: 'YYYY-MM-DD', 'YYYY-MM-DDTHH:MM:SS', 'DD-MON-YYYY' or '25SEP2025'
    fmts = ["%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d-%b-%Y", "%d%b%Y", "%d-%b-%y"]
    for f in fmts:
        try:
            return datetime.strptime(s, f).date()
        except Exception:
            continue
    # last resort: try fromisoformat
    try:
        return datetime.fromisoformat(s).date()
    except Exception:
        return None
def safe_int(x, default=None):
    """
    Safely converts input to an integer, handling strings/floats with fallbacks.
    """
    try:
        return int(x)
    except Exception:
        try:
            return int(float(x))
        except Exception:
            return default
def calculate_total_pnl(open_trades, redis_client):
    """
    Calculates the total unrealized P&L for a list of open trades using Redis data.
    """
    sim_logger.debug("SIM_PNL: Starting PNL calculation for open trades.")
    if not open_trades:
        sim_logger.debug("SIM_PNL: No open trades to calculate P&L for.")
        return 0
  
    symbols = [trade.symbol for trade in open_trades]
    sim_logger.debug(f"SIM_PNL: Fetching LTPs for {len(symbols)} open trade symbols: {symbols}")
    ltps = {}
  
    live_nfo_raw = redis_client.get('live_nfo_ohlc_data')
    if live_nfo_raw:
        try:
            live_nfo = json.loads(live_nfo_raw)
            for sym in symbols:
                ltp_val = live_nfo.get(sym, {}).get('ltp', 0.0)
                ltps[sym] = ltp_val
                sim_logger.debug(f"SIM_PNL: LTP for {sym}: {ltp_val}")
        except Exception as e:
            sim_logger.error(f"SIM_PNL: Could not parse live_nfo_ohlc_data: {e}")
    else:
        sim_logger.warning("SIM_PNL: No live_nfo_ohlc_data available. Using 0 for all LTPs.")
  
    net_pnl = 0
    for trade in open_trades:
        current_ltp = ltps.get(trade.symbol, 0.0)
        if current_ltp > 0:
            pnl = (current_ltp - trade.entry_price) * trade.lot_size
            net_pnl += pnl
            sim_logger.debug(f"SIM_PNL: Trade {trade.symbol} PNL: {pnl:.2f} (LTP: {current_ltp}, Entry: {trade.entry_price}, Lots: {trade.lot_size})")
        else:
            sim_logger.debug(f"SIM_PNL: Skipping PNL for {trade.symbol} - LTP is 0.")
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
        self.is_running = True
        self.redis_client = redis_client
        self.ist = pytz.timezone('Asia/Kolkata')
        sim_logger.debug(f"SIM ({user.username}): Initialized core attributes (user={user.id}, is_running={self.is_running}).")
      
        # --- Trade Parameters ---
        self.TRADE_TARGET_PCT = 0.45 # 45% Profit Target per trade
        self.TRADE_SL_PCT = 0.40 # 40% Fixed Stop Loss per trade
        self.TRADE_TSL_PCT = 0.395 # 39.5% Trailing Stop Loss per trade
        self.STOCK_SL_PCT = 0.0175 # 1.75% Stock SL for PE
        sim_logger.debug(f"SIM ({user.username}): Set trade parameters: Target={self.TRADE_TARGET_PCT*100}%, SL={self.TRADE_SL_PCT*100}%, TSL={self.TRADE_TSL_PCT*100}%, Stock SL={self.STOCK_SL_PCT*100}%.")
        # --- State and Caches ---
        self.nfo_instruments = {} # Structured by underlying
        self.nfo_lookup_map = {} # Symbol to instrument map
        self.open_trades_cache = {}
        self.capital = 200000
        self.last_processed_date = None
        self.daily_pnl_target_hit = False
        sim_logger.debug(f"SIM ({user.username}): Initialized state caches and variables (capital={self.capital}, pnl_target_hit={self.daily_pnl_target_hit}).")
        # --- Redis Keys ---
        today_str = datetime.now(self.ist).date().isoformat()
        self.traded_symbols_key = f"user:{self.user.id}:sim_traded_symbols:{today_str}"
        self.ce_trades_key = f"user:{self.user.id}:sim_ce_trades:{today_str}"
        self.pe_trades_key = f"user:{self.user.id}:sim_pe_trades:{today_str}"
        self.exit_lock_key_prefix = f"user:{self.user.id}:sim_exit_lock:"
        self.fno_symbols_key = "fno_symbols" # Key for all F&O stocks
        sim_logger.debug(f"SIM ({user.username}): Set Redis keys: traded_symbols={self.traded_symbols_key}, ce_trades={self.ce_trades_key}, pe_trades={self.pe_trades_key}.")
      
        # --- Get underlying stock symbol from option symbol (e.g., 'TCS') ---
        self.symbol_regex = re.compile(r'([A-Z]+)\d{2}[A-Z]{3}\d{4}[A-Z]{2}')
        sim_logger.debug(f"SIM ({user.username}): Initialized symbol regex: {self.symbol_regex.pattern}.")
        if not self.redis_client:
            sim_logger.error(f"SIM ({self.user.username}): Redis client is not available. Shutting down.")
            self.is_running = False
            return
        sim_logger.debug(f"SIM ({user.username}): Redis client available.")
      
        self.load_nfo_instruments_from_cache()
        self.load_open_trades_to_cache()
        sim_logger.info(f"SIM ({self.user.username}): Initialization complete. NFO underlyings: {len(self.nfo_instruments)}, Lookup symbols: {len(self.nfo_lookup_map)}")
    def daily_reset(self):
        """
        Resets the daily state for a new trading day based on IST.
        """
        sim_logger.debug("SIM_DAILY_RESET: Starting daily reset check.")
        now_ist = datetime.now(self.ist)
        current_ist_date = now_ist.date()
        sim_logger.debug(f"SIM_DAILY_RESET: Current IST date: {current_ist_date}, Last processed: {self.last_processed_date}.")
        if self.last_processed_date != current_ist_date:
            sim_logger.info(f"SIM ({self.user.username}): New day detected ({current_ist_date}). Resetting daily state.")
            self.daily_pnl_target_hit = False
            self.last_processed_date = current_ist_date
            sim_logger.debug(f"SIM_DAILY_RESET: Reset pnl_target_hit to {self.daily_pnl_target_hit} and last_date to {self.last_processed_date}.")
          
            self.redis_client.delete(self.traded_symbols_key)
            self.redis_client.delete(self.ce_trades_key)
            self.redis_client.delete(self.pe_trades_key)
            sim_logger.debug(f"SIM_DAILY_RESET: Deleted Redis keys: traded_symbols, ce_trades, pe_trades.")
            self.load_open_trades_to_cache()
            sim_logger.debug(f"SIM_DAILY_RESET: Reloaded open trades cache.")
          
            # Delete old simulation trades from the database for a clean start
            try:
                trades_deleted, _ = SimulationTrade.objects.filter(user=self.user, status__in=['OPEN', 'CLOSED']).delete()
                sim_logger.info(f"SIM ({self.user.username}): Deleted {trades_deleted} old simulation trades from DB.")
            except Exception as e:
                sim_logger.error(f"SIM ({self.user.username}): Error during daily DB cleanup: {e}")
        else:
            sim_logger.debug(f"SIM ({self.user.username}): No daily reset needed for {current_ist_date}.")
    def load_nfo_instruments_from_cache(self):
        """Loads structured NFO instruments from Redis cache and builds lookup map."""
        sim_logger.debug(f"SIM ({self.user.username}): Starting to load NFO instruments from cache.")
        try:
            instrument_map_json = self.redis_client.get('instrument_map')
            if instrument_map_json:
                sim_logger.debug(f"SIM ({self.user.username}): Retrieved instrument_map from Redis (size: {len(instrument_map_json)} bytes).")
                full_map = json.loads(instrument_map_json)
                self.nfo_instruments = {}
                self.nfo_lookup_map = {}
                today_date = datetime.now(self.ist).date()
                loaded_count = 0
                for k, v in full_map.items():
                    sym = (v.get('symbol') or '').upper()
                    itype = (v.get('instrument_type') or '').upper()
                    seg = (v.get('segment') or v.get('exchange') or '').upper()
                    # Heuristics: keep FUT/OPT by type OR segment contains NFO OR symbol endswith CE/PE
                    if (itype in ('FUT', 'OPT')) or ('NFO' in seg) or (sym.endswith('CE') or sym.endswith('PE') or 'FUT' in sym):
                        underlying = v.get('name', '').strip().upper()
                        if not underlying:
                            m = re.match(r'^([A-Z]+)', sym)
                            underlying = m.group(1) if m else ''
                      
                        if underlying:
                            if underlying not in self.nfo_instruments:
                                self.nfo_instruments[underlying] = []
                            self.nfo_instruments[underlying].append(v)
                            loaded_count += 1
                            # Build lookup map
                            token_str = str(safe_int(k))
                            self.nfo_lookup_map[sym] = v
                            sim_logger.debug(f"SIM_INSTR: Processed instrument {sym} (underlying: {underlying}, type: {itype}, token: {token_str}).")
                sim_logger.info(f"SIM ({self.user.username}): Loaded structured NFO instruments for {len(self.nfo_instruments)} underlyings and {len(self.nfo_lookup_map)} symbols ({loaded_count} total).")
                return
            else:
                sim_logger.warning(f"SIM ({self.user.username}): instrument_map not found in Redis. Falling back to API.")
        except Exception as e:
            sim_logger.error(f"SIM ({self.user.username}): Could not load NFO instruments from cache: {e}")
      
        # Fallback to API fetch if cache unavailable
        self.fetch_nfo_instruments_fallback()
    def fetch_nfo_instruments_fallback(self):
        """Fallback: Fetches NFO instruments via API if cache is unavailable."""
        sim_logger.warning(f"SIM ({self.user.username}): Falling back to API fetch for NFO instruments.")
        try:
            from .utils import get_kite
            kite = get_kite(self.settings)
            if kite:
                sim_logger.debug(f"SIM ({self.user.username}): Kite client ready for NFO fetch.")
                nfo_list = kite.instruments("NFO")
                sim_logger.debug(f"SIM ({self.user.username}): Fetched {len(nfo_list)} raw NFO instruments from API.")
                self.nfo_instruments = {}
                self.nfo_lookup_map = {}
                loaded_count = 0
                for inst in nfo_list:
                    expiry = inst.get('expiry')
                    if isinstance(expiry, date):
                        inst['expiry'] = expiry.isoformat()
                  
                    underlying = inst.get('name', '').strip().upper()
                    if not underlying:
                        m = re.match(r'^([A-Z]+)', inst.get('tradingsymbol', ''))
                        underlying = m.group(1) if m else ''
                  
                    if underlying:
                        if underlying not in self.nfo_instruments:
                            self.nfo_instruments[underlying] = []
                        self.nfo_instruments[underlying].append(inst)
                        loaded_count += 1
                  
                    sym = inst.get('tradingsymbol', '').upper()
                    self.nfo_lookup_map[sym] = inst
                    sim_logger.debug(f"SIM_INSTR_FALLBACK: Added {sym} (underlying: {underlying}).")
                sim_logger.info(f"SIM ({self.user.username}): Fetched and structured {len(self.nfo_instruments)} NFO underlyings via API fallback ({loaded_count} instruments).")
            else:
                sim_logger.error(f"SIM ({self.user.username}): Kite client unavailable for fallback fetch.")
                self.is_running = False
        except Exception as e:
            sim_logger.error(f"SIM ({self.user.username}): Fallback fetch failed: {e}", exc_info=True)
            self.is_running = False
    def load_open_trades_to_cache(self):
        """Loads all open trades from the database into the in-memory cache."""
        sim_logger.debug(f"SIM ({self.user.username}): Loading open trades from DB.")
        open_trades = SimulationTrade.objects.filter(user=self.user, status='OPEN')
        self.open_trades_cache = {trade.id: trade for trade in open_trades}
        sim_logger.info(f"SIM ({self.user.username}): Loaded {len(self.open_trades_cache)} open trades into cache. Sample IDs: {[tid for tid in list(self.open_trades_cache.keys())[:3]]}")
    def _find_best_option_contract(self, stock_data, option_type):
        """Selects the best ATM option contract (CE/PE) for the underlying."""
        sim_logger.debug(f"SIM CONTRACT: Starting search for {option_type} on {stock_data['symbol']}, LTP: {stock_data['ltp']}")
        underlying_symbol = stock_data['symbol'].upper()
        ltp = stock_data['ltp']
        contracts = self.nfo_instruments.get(underlying_symbol, [])
        sim_logger.debug(f"SIM CONTRACT: Found {len(contracts)} total contracts for {underlying_symbol}.")
        if not contracts:
            sim_logger.warning(f"SIM: No contracts found for {underlying_symbol} {option_type}.")
            return None, None
        contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
        sim_logger.debug(f"SIM CONTRACT: Filtered to {len(contracts)} {option_type} contracts with strikes.")
        if not contracts:
            sim_logger.warning(f"SIM: No {option_type} contracts with strikes for {underlying_symbol}.")
            return None, None
        today = date.today()
        all_expiries = sorted(list(set([parse_date_safe(c['expiry']) for c in contracts if parse_date_safe(c['expiry'])])))
        sim_logger.debug(f"SIM CONTRACT: Available expiries: {all_expiries}")
        selected_expiry = None
        for expiry in all_expiries:
            if expiry >= today:
                contracts_at_expiry = [c for c in contracts if parse_date_safe(c['expiry']) == expiry]
                if contracts_at_expiry:
                    selected_expiry = expiry
                    sim_logger.debug(f"SIM CONTRACT: Selected expiry {expiry} for {underlying_symbol} ({len(contracts_at_expiry)} contracts).")
                    break
        if not selected_expiry:
            sim_logger.warning(f"SIM: No valid expiry for {underlying_symbol} {option_type}.")
            return None, None
      
        selected_expiry_str = selected_expiry.isoformat()
        contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
        sim_logger.debug(f"SIM CONTRACT: Contracts for expiry {selected_expiry_str}: {len(contracts_for_expiry)}")
        if not contracts_for_expiry:
            sim_logger.warning(f"SIM: No contracts for selected expiry {selected_expiry} on {underlying_symbol}.")
            return None, None
        strike_step = get_strike_step(ltp)
        target_strike = round(ltp / strike_step) * strike_step # ATM strike
        sim_logger.debug(f"SIM CONTRACT: ATM target strike: {target_strike} (step: {strike_step})")
        best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
        if best_match:
            strike_diff = abs(best_match.get('strike', 0) - target_strike)
            sim_logger.info(f"SIM: Found ATM option contract {best_match['symbol']} (strike {best_match['strike']}, diff {strike_diff}) for {underlying_symbol}.")
            return best_match['symbol'], best_match['lot_size']
        sim_logger.warning(f"SIM: No ATM match found for {underlying_symbol} {option_type}.")
        return None, None
  
    def _get_underlying_symbol(self, option_symbol):
        """Extracts the underlying symbol from an option symbol."""
        sim_logger.debug(f"SIM_SYMBOL: Extracting underlying from {option_symbol}.")
        match = self.symbol_regex.match(option_symbol)
        underlying = match.group(1) if match else None
        sim_logger.debug(f"SIM_SYMBOL: Extracted underlying: {underlying}.")
        return underlying
    def _get_initial_entry_price(self, option_symbol):
        """Calculates initial entry price using Best Ask + buffer from depth."""
        sim_logger.debug(f"SIM ENTRY PRICE: Fetching for {option_symbol}")
        live_nfo_raw = self.redis_client.get('live_nfo_ohlc_data')
        if not live_nfo_raw:
            sim_logger.warning(f"SIM ENTRY PRICE: No live_nfo_ohlc_data available for {option_symbol}.")
            return 0.0
      
        try:
            live_nfo = json.loads(live_nfo_raw)
            market_depth = live_nfo.get(option_symbol, {}).get('depth', {}).get('sell', [])
            best_ask = market_depth[0]['price'] if market_depth and market_depth[0].get('price') else 0.0
            sim_logger.debug(f"SIM ENTRY PRICE: Raw best_ask from depth: {best_ask}")
            if best_ask <= 0:
                # Fallback to LTP
                best_ask = live_nfo.get(option_symbol, {}).get('ltp', 0.0)
                sim_logger.debug(f"SIM ENTRY PRICE: Fallback to LTP {best_ask} for {option_symbol}.")
                if best_ask <= 0:
                    sim_logger.warning(f"SIM ENTRY PRICE: LTP fallback failed for {option_symbol}.")
                    return 0.0
            # Add small buffer (0.10)
            entry_price = best_ask + 0.10
            sim_logger.debug(f"SIM ENTRY PRICE: For {option_symbol}, Best Ask: {best_ask}, Entry: {entry_price}")
            return entry_price
        except Exception as e:
            sim_logger.error(f"SIM ENTRY PRICE: Error for {option_symbol}: {e}")
            return 0.0
    def _check_liquidity(self, option_symbol, lot_size):
        """Pre-trade liquidity check using depth."""
        sim_logger.debug(f"SIM LIQUIDITY: Checking for {option_symbol}, needed qty: {lot_size}")
        live_nfo_raw = self.redis_client.get('live_nfo_ohlc_data')
        if not live_nfo_raw:
            sim_logger.warning(f"SIM LIQUIDITY: No live_nfo_ohlc_data for {option_symbol}.")
            return False
      
        try:
            live_nfo = json.loads(live_nfo_raw)
            depth = live_nfo.get(option_symbol, {}).get('depth', {})
            bids = depth.get('buy', [])
            asks = depth.get('sell', [])
            sim_logger.debug(f"SIM LIQUIDITY: Depth for {option_symbol} - Bids: {len(bids)}, Asks: {len(asks)}")
          
            if not bids or not asks:
                sim_logger.warning(f"SIM LIQUIDITY: No bids/asks depth for {option_symbol}.")
                return False
            best_bid = bids[0]['price']
            best_ask = asks[0]['price']
            spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')
            sim_logger.debug(f"SIM LIQUIDITY: {option_symbol} - Best Bid: {best_bid}, Ask: {best_ask}, Spread: {spread:.2%}")
            if spread > MAX_SPREAD_PCT:
                sim_logger.warning(f"SIM LIQUIDITY: Spread {spread:.2%} > {MAX_SPREAD_PCT} for {option_symbol}.")
                return False
            total_ask_quantity = sum(item['quantity'] for item in asks[:5])
            sim_logger.debug(f"SIM LIQUIDITY: {option_symbol} - Total ask qty (top 5): {total_ask_quantity}")
            if total_ask_quantity < lot_size:
                sim_logger.warning(f"SIM LIQUIDITY: Ask qty {total_ask_quantity} < needed {lot_size} for {option_symbol}.")
                return False
            sim_logger.debug(f"SIM LIQUIDITY: Passed for {option_symbol} (spread: {spread:.2%}, asks: {total_ask_quantity})")
            return True
        except Exception as e:
            sim_logger.error(f"SIM LIQUIDITY: Error for {option_symbol}: {e}")
            return False
    def get_option_ltp(self, symbol):
        """Fetches the LTP for an option symbol from Redis."""
        sim_logger.debug(f"SIM LTP: Fetching LTP for {symbol}.")
        live_nfo_raw = self.redis_client.get('live_nfo_ohlc_data')
        if live_nfo_raw:
            try:
                live_nfo = json.loads(live_nfo_raw)
                ltp = live_nfo.get(symbol, {}).get('ltp', 0.0)
                sim_logger.debug(f"SIM LTP: Fetched {ltp} for {symbol}")
                return ltp
            except Exception as e:
                sim_logger.error(f"SIM LTP: Could not parse live_nfo_ohlc_data for {symbol}: {e}")
        sim_logger.debug(f"SIM LTP: No data for {symbol}")
        return 0.0
    def _get_daily_trade_count(self, option_type):
        """Gets daily trade count for CE or PE."""
        sim_logger.debug(f"SIM TRADE COUNT: Fetching daily count for {option_type}.")
        key = self.ce_trades_key if option_type == 'CE' else self.pe_trades_key
        count = int(self.redis_client.get(key) or 0)
        sim_logger.debug(f"SIM TRADE COUNT: {option_type} trades today: {count}")
        return count
    def _increment_daily_trade_count(self, option_type):
        """Increments daily trade count for CE or PE."""
        sim_logger.debug(f"SIM TRADE COUNT: Incrementing count for {option_type}.")
        key = self.ce_trades_key if option_type == 'CE' else self.pe_trades_key
        self.redis_client.incr(key)
        self.redis_client.expire(key, 86400)
        new_count = int(self.redis_client.get(key) or 0)
        sim_logger.info(f"SIM TRADE COUNT: Incremented {option_type} to {new_count}")
    def place_sim_trade(self, stock, option_type):
        """Places a single simulated option trade with capital allocation and liquidity check."""
        sim_logger.info(f"SIM ENTRY: Attempting {option_type} trade for {stock['symbol']}.")
        underlying = stock['symbol']
        try:
            sim_logger.debug(f"SIM ENTRY: Step 1 - Finding option contract for {underlying} ({option_type}).")
            symbol, base_lot_size = self._find_best_option_contract(stock, option_type)
            if not symbol:
                sim_logger.warning(f"SIM ({self.user.username}): Could not find a suitable option for {underlying}. Skipping.")
                return
            sim_logger.debug(f"SIM ENTRY: Found contract {symbol} with base lot size {base_lot_size}.")
            # Liquidity check for base lot
            sim_logger.debug(f"SIM ENTRY: Step 2 - Checking liquidity for {symbol} (needed qty: {base_lot_size}).")
            if not self._check_liquidity(symbol, base_lot_size):
                sim_logger.warning(f"SIM ({self.user.username}): Liquidity insufficient for {symbol}. Skipping.")
                return
            sim_logger.debug(f"SIM ENTRY: Liquidity check passed.")
            sim_logger.debug(f"SIM ENTRY: Step 3 - Getting initial entry price for {symbol}.")
            entry_price = self._get_initial_entry_price(symbol)
            if entry_price == 0:
                sim_logger.warning(f"SIM ({self.user.username}): Entry price for {symbol} is 0 (illiquid). Skipping.")
                return
            sim_logger.debug(f"SIM ENTRY: Entry price determined: {entry_price}.")
            investment_per_lot = base_lot_size * entry_price
            sim_logger.debug(f"SIM CAPITAL: {underlying} - Per lot inv: {investment_per_lot:.2f}, Base lot: {base_lot_size}")
            if investment_per_lot > MAX_PER_LOT_CAPITAL:
                num_lots = 1
                sim_logger.debug(f"SIM CAPITAL: {underlying} - Per lot > 15k, using 1 lot.")
            else:
                num_lots = math.floor(PER_TRADE_CAPITAL / investment_per_lot)
                sim_logger.debug(f"SIM CAPITAL: {underlying} - Calculated {num_lots} lots with 40k capital.")
          
            total_investment = num_lots * investment_per_lot
            actual_lot_size = num_lots * base_lot_size # Total quantity
            sim_logger.debug(f"SIM CAPITAL: {underlying} - Total inv: {total_investment:.2f}, Total qty: {actual_lot_size}")
          
            # 45% target and 40% fixed SL
            target = entry_price * (1 + self.TRADE_TARGET_PCT)
            stop_loss_price = entry_price * (1 - self.TRADE_SL_PCT)
            sim_logger.debug(f"SIM ENTRY: Step 4 - Calculating targets: Target={target:.2f}, SL={stop_loss_price:.2f}.")
            sim_logger.debug(f"SIM ENTRY: Step 5 - Creating DB record for trade.")
            with transaction.atomic():
                trade = SimulationTrade.objects.create(
                    user=self.user,
                    symbol=symbol,
                    option_type=option_type,
                    entry_price=entry_price,
                    status='OPEN',
                    lot_size=actual_lot_size,
                    high_water_mark=entry_price,
                    investment_amount=total_investment,
                    target_price=target,
                    stop_loss_price=stop_loss_price,
                    stock_entry_price=stock['ltp'],
                )
                self.open_trades_cache[trade.id] = trade
                sim_logger.debug(f"SIM ENTRY: Trade created in DB with ID {trade.id}.")
                # Store the underlying symbol to prevent re-trading
                self.redis_client.sadd(self.traded_symbols_key, underlying)
                sim_logger.debug(f"SIM ENTRY: Added {underlying} to traded_symbols in Redis.")
                # Increment daily count
                self._increment_daily_trade_count(option_type)
              
            sim_logger.info(f"SIM ENTRY: Placed {option_type} for {symbol} at {entry_price:.2f} (Lots: {num_lots}, Total Qty: {actual_lot_size}, Inv: {total_investment:.2f}). Target: {target:.2f}, SL: {stop_loss_price:.2f}")
        except Exception as e:
            sim_logger.error(f"SIM ({self.user.username}): Error entering trade for {underlying}: {e}", exc_info=True)
    def monitor_and_manage_trades(self):
        """
        Monitors open trades for exit conditions (target, SL, TSL, and day's high/low).
        """
        sim_logger.debug("SIM MONITOR: Starting trade monitoring cycle.")
        if not self.open_trades_cache:
            sim_logger.debug("SIM MONITOR: No open trades to monitor.")
            return
        sim_logger.debug(f"SIM MONITOR: Monitoring {len(self.open_trades_cache)} open trades.")
        live_ohlc_data_raw = self.redis_client.get('live_ohlc_data')
        if not live_ohlc_data_raw:
            sim_logger.warning("SIM: No live OHLC data available for monitoring.")
            return
      
        try:
            live_ohlc_data = json.loads(live_ohlc_data_raw)
            sim_logger.debug(f"SIM MONITOR: Loaded live_ohlc_data with {len(live_ohlc_data)} symbols.")
        except Exception as e:
            sim_logger.error(f"SIM MONITOR: Could not parse live_ohlc_data: {e}")
            return
      
        for trade_id, trade in list(self.open_trades_cache.items()):
            sim_logger.debug(f"SIM MONITOR: Processing trade ID {trade_id} ({trade.symbol}, {trade.option_type}).")
            underlying_symbol = self._get_underlying_symbol(trade.symbol)
            if not underlying_symbol:
                sim_logger.warning(f"SIM: Could not parse underlying symbol from {trade.symbol}. Skipping monitoring.")
                continue
            sim_logger.debug(f"SIM MONITOR: Underlying symbol for {trade.symbol}: {underlying_symbol}.")
            stock_live_data = live_ohlc_data.get(underlying_symbol)
            if not stock_live_data or 'ltp' not in stock_live_data or 'high' not in stock_live_data or 'low' not in stock_live_data:
                sim_logger.debug(f"SIM MONITOR: Incomplete data for {underlying_symbol}. Skipping {trade.symbol}.")
                continue
            # Fetch the option premium's LTP from Redis
            sim_logger.debug(f"SIM MONITOR: Fetching option LTP for {trade.symbol}.")
            option_ltp = self.get_option_ltp(trade.symbol)
            if option_ltp == 0:
                sim_logger.debug(f"SIM MONITOR: Option LTP for {trade.symbol} is 0. Skipping.")
                continue
            stock_ltp = stock_live_data['ltp']
            stock_day_high = stock_live_data['high']
            stock_day_low = stock_live_data['low']
            sim_logger.debug(f"SIM MONITOR: {trade.symbol} - Stock LTP: {stock_ltp}, High: {stock_day_high}, Low: {stock_day_low}; Option LTP: {option_ltp}")
            should_exit, exit_reason = False, ""
          
            # --- 1. Update High Water Mark and Save (Crucial for TSL) ---
            sim_logger.debug(f"SIM MONITOR: Checking HWM update for {trade.symbol} (current HWM: {trade.high_water_mark}, LTP: {option_ltp}).")
            if option_ltp > trade.high_water_mark:
                old_hwm = trade.high_water_mark
                trade.high_water_mark = option_ltp
                try:
                    trade.save(update_fields=['high_water_mark'])
                    sim_logger.debug(f"SIM MONITOR: Updated HWM for {trade.symbol} from {old_hwm} to {option_ltp}")
                except OperationalError as oe:
                    sim_logger.error(f"SIM MONITOR: DB lock contention updating HWM for {trade.symbol}. Skipping save. {oe}")
                except Exception as e:
                    sim_logger.error(f"SIM MONITOR: Error saving HWM for {trade.symbol}: {e}")
            # --- Check Exit Conditions ---
            sim_logger.debug(f"SIM MONITOR: Checking exit conditions for {trade.symbol}.")
          
            # 1. Target Hit (45% Premium)
            if option_ltp >= trade.target_price:
                should_exit, exit_reason = True, f"{self.TRADE_TARGET_PCT*100:.0f}% Premium Target Hit"
                sim_logger.debug(f"SIM MONITOR: Target hit for {trade.symbol} (LTP {option_ltp} >= {trade.target_price})")
          
            # 2. Fixed Stop Loss Hit (40% from Entry)
            elif hasattr(trade, 'stop_loss_price') and option_ltp <= trade.stop_loss_price:
                should_exit, exit_reason = True, f"{self.TRADE_SL_PCT*100:.0f}% Fixed Stop Loss Hit"
                sim_logger.debug(f"SIM MONITOR: SL hit for {trade.symbol} (LTP {option_ltp} <= {trade.stop_loss_price})")
              
            # 3. Trailing Stop Loss Hit (39.5% from High Water Mark)
            elif option_ltp <= trade.high_water_mark * (1 - self.TRADE_TSL_PCT):
                tsl_price = trade.high_water_mark * (1 - self.TRADE_TSL_PCT)
                should_exit, exit_reason = True, f"{self.TRADE_TSL_PCT*100:.2f}% Trailing Stop Loss Hit"
                sim_logger.debug(f"SIM MONITOR: TSL hit for {trade.symbol} (LTP {option_ltp} <= TSL {tsl_price})")
            # 4. Underlying Stock Day Low Broken (for CE)
            elif trade.option_type == 'CE' and stock_ltp <= stock_day_low:
                should_exit, exit_reason = True, "Underlying Stock Day Low Broken"
                sim_logger.debug(f"SIM MONITOR: Day low broken for CE {trade.symbol} (stock LTP {stock_ltp} <= {stock_day_low})")
            # 5. Underlying Stock Day High Broken (for PE)
            elif trade.option_type == 'PE' and stock_ltp >= stock_day_high:
                should_exit, exit_reason = True, "Underlying Stock Day High Broken"
                sim_logger.debug(f"SIM MONITOR: Day high broken for PE {trade.symbol} (stock LTP {stock_ltp} >= {stock_day_high})")
            # 6. Stock SL Hit for PE (1.75% below stock entry price)
            elif (trade.option_type == 'PE' and 
                  trade.stock_entry_price and 
                  stock_ltp <= trade.stock_entry_price * (1 - self.STOCK_SL_PCT)):
                should_exit, exit_reason = True, f"Stock SL Hit ({self.STOCK_SL_PCT*100:.2f}%)"
                sim_logger.debug(f"SIM MONITOR: Stock SL hit for PE {trade.symbol} (stock LTP {stock_ltp} <= SL {trade.stock_entry_price * (1 - self.STOCK_SL_PCT):.2f})")
          
            if should_exit:
                sim_logger.info(f"SIM MONITOR: Exit triggered for {trade.symbol}: {exit_reason}")
                self.exit_trade(trade, option_ltp, exit_reason)
            else:
                sim_logger.debug(f"SIM MONITOR: No exit for {trade.symbol}.")
    def check_portfolio_pnl(self):
        """Checks the total portfolio P&L against the daily limits (15000 Rs profit / 15000 Rs loss)."""
        sim_logger.debug("SIM_PORTFOLIO_PNL: Starting portfolio PNL check.")
        if self.daily_pnl_target_hit:
            sim_logger.debug("SIM_PORTFOLIO_PNL: Daily PNL target already hit. Skipping.")
            return
        now_ist = datetime.now(self.ist)
        open_trades = list(self.open_trades_cache.values())
        sim_logger.debug(f"SIM_PORTFOLIO_PNL: Found {len(open_trades)} open trades for unrealized PNL.")
        # Closed trades for today only
        closed_trades_today = SimulationTrade.objects.filter(
            user=self.user, 
            status='CLOSED', 
            exit_time__date=now_ist.date()
        )
        sim_logger.debug(f"SIM_PORTFOLIO_PNL: Found {closed_trades_today.count()} closed trades today for realized PNL.")
        closed_trades_pnl = sum(t.pnl for t in closed_trades_today if t.pnl is not None)
        sim_logger.debug(f"SIM_PORTFOLIO_PNL: Realized PNL from closed trades: {closed_trades_pnl:.2f}")
        unrealized_pnl = calculate_total_pnl(open_trades, self.redis_client)
        sim_logger.debug(f"SIM_PORTFOLIO_PNL: Unrealized PNL from open trades: {unrealized_pnl:.2f}")
        total_pnl = closed_trades_pnl + unrealized_pnl
        sim_logger.info(f"SIM_PORTFOLIO_PNL: Total portfolio PNL: {total_pnl:.2f} (realized: {closed_trades_pnl:.2f}, unrealized: {unrealized_pnl:.2f})")
        # Absolute Rs targets
        profit_target = 15000
        loss_limit = -15000
        if total_pnl >= profit_target:
            sim_logger.warning(f"SIM ({self.user.username}): PORTFOLIO PROFIT TARGET HIT: {total_pnl:.2f} (15000 Rs). Squaring off all positions.")
            self.exit_all_positions("Portfolio Profit Target (15000 Rs)")
            self.daily_pnl_target_hit = True
        elif total_pnl <= loss_limit:
            sim_logger.warning(f"SIM ({self.user.username}): PORTFOLIO STOP LOSS HIT: {total_pnl:.2f} (-15000 Rs). Squaring off all positions.")
            self.exit_all_positions("Portfolio Stop Loss (-15000 Rs)")
            self.daily_pnl_target_hit = True
        else:
            sim_logger.debug(f"SIM_PORTFOLIO_PNL: PNL within limits ({total_pnl:.2f} between {loss_limit} and {profit_target}). Continuing.")
    def exit_trade(self, trade, exit_price, reason):
        """Exits a single trade and updates the database, using a Redis lock."""
        sim_logger.debug(f"SIM EXIT: Starting exit for trade ID {trade.id} ({trade.symbol}), reason: {reason}, exit_price: {exit_price}.")
        lock_key = f"{self.exit_lock_key_prefix}{trade.id}"
        sim_logger.debug(f"SIM EXIT: Acquiring lock for {trade.symbol} (key: {lock_key})")
        if self.redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                old_status = trade.status
                trade.exit_price = exit_price
                trade.pnl = (trade.exit_price - trade.entry_price) * trade.lot_size
                trade.status = "CLOSED"
                trade.exit_reason = reason
                trade.exit_time = timezone.now()
                trade.save()
                sim_logger.debug(f"SIM EXIT: Updated trade in DB: status={old_status} -> CLOSED, pnl={trade.pnl:.2f}.")
              
                self.open_trades_cache.pop(trade.id, None)
                sim_logger.info(f"SIM EXIT: {trade.symbol} ({old_status} -> CLOSED) at {exit_price:.2f} due to {reason}. P&L: {trade.pnl:.2f}")
            except Exception as e:
                sim_logger.error(f"SIM ({self.user.username}): Error exiting trade {trade.symbol}: {e}", exc_info=True)
            finally:
                self.redis_client.delete(lock_key)
                sim_logger.debug(f"SIM EXIT: Released lock for {trade.symbol}")
        else:
            sim_logger.warning(f"SIM EXIT: Lock already held for {trade.symbol}. Skipping.")
    def exit_all_positions(self, reason):
        """Exits all open simulation positions."""
        sim_logger.info(f"SIM EXIT ALL: Squaring off {len(self.open_trades_cache)} positions due to {reason}")
        for trade in list(self.open_trades_cache.values()):
            try:
                sim_logger.debug(f"SIM EXIT ALL: Exiting trade {trade.symbol}.")
                exit_price = self.get_option_ltp(trade.symbol)
                if exit_price == 0:
                    exit_price = trade.entry_price
                    sim_logger.debug(f"SIM EXIT ALL: Using entry price {exit_price} for {trade.symbol} (no LTP)")
                self.exit_trade(trade, exit_price, reason)
            except Exception as e:
                sim_logger.error(f"SIM ({self.user.username}): Error exiting all positions for {trade.symbol}: {e}")
    def run(self):
        """The main loop for the simulation thread."""
        sim_logger.info(f"SIM: Starting main loop for {self.user.username}")
        while self.is_running:
            sim_logger.debug(f"SIM LOOP: Iteration start. is_running={self.is_running}")
            self.daily_reset()
            now_ist = datetime.now(self.ist)
            sim_logger.debug(f"SIM LOOP: Current IST: {now_ist}, Running: {self.is_running}")
            # --- Check for forced exit time at 12:30 PM IST (Safety Net) ---
            if now_ist.time() >= dt_time(15, 30):
                sim_logger.warning(f"SIM ({self.user.username}): 12:30 PM IST forced exit time reached. Squaring off all positions.")
                self.exit_all_positions("Time-Based Exit (12:30 PM)")
                self.is_running = False # Stop the bot after the forced exit
                sim_logger.debug(f"SIM LOOP: Set is_running=False after forced exit.")
                continue
              
            if not is_simulation_window_open() or self.daily_pnl_target_hit:
                sim_logger.info(f"SIM ({self.user.username}): Market closed or daily P&L target hit. Sleeping.")
                time.sleep(10)
                continue
            try:
                sim_logger.debug("SIM LOOP: Fetching live_ohlc_data.")
                live_ohlc_data_raw = self.redis_client.get('live_ohlc_data')
                if live_ohlc_data_raw:
                    live_ohlc_data = json.loads(live_ohlc_data_raw)
                    sim_logger.debug(f"SIM LOOP: Loaded live_ohlc_data with {len(live_ohlc_data)} symbols.")
                else:
                    live_ohlc_data = {}
                    sim_logger.warning("SIM LOOP: No live_ohlc_data available.")
                # --- Entry window from 9:15 AM to 9:45 AM IST ---
                if dt_time(9, 15) <= now_ist.time() <= dt_time(9, 45):
                    sim_logger.info("SIM: Entry window is open (9:15 AM - 9:45 AM). Checking for new trades.")
                    sim_logger.debug(f"SIM ENTRY: Current time {now_ist.time()} in entry window.")
                    fno_gainers_raw = self.redis_client.get('fno_gainers')
                    fno_losers_raw = self.redis_client.get('fno_losers')
                  
                    gainers = json.loads(fno_gainers_raw) if fno_gainers_raw else []
                    losers = json.loads(fno_losers_raw) if fno_losers_raw else []
                    sim_logger.debug(f"SIM ENTRY: Loaded {len(gainers)} gainers, {len(losers)} losers.")
                    fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
                    sim_logger.debug(f"SIM ENTRY: FNO stocks count: {len(fno_stocks)}.")
                    traded_today_raw = self.redis_client.smembers(self.traded_symbols_key)
                    traded_today = {s.decode('utf-8') if isinstance(s, bytes) else s for s in traded_today_raw}
                    sim_logger.debug(f"SIM ENTRY: FNO stocks: {len(fno_stocks)}, Traded today: {len(traded_today)}")
                  
                    # Volatility enforcement window: 9:15 to 9:20 AM only
                    enforce_volatility = dt_time(9, 15) <= now_ist.time() <= dt_time(9, 20)
                    sim_logger.debug(f"SIM ENTRY: Enforce volatility: {enforce_volatility} (time: {now_ist.time()}).")
                  
                    # Call Option Entry Logic (Simplified)
                    ce_count = self._get_daily_trade_count('CE')
                    if ce_count < MAX_CE_TRADES:
                        sim_logger.debug(f"SIM ENTRY CE: Current count {ce_count}/{MAX_CE_TRADES}, scanning {len(gainers[:10])} gainers.")
                        for stock_candidate in gainers[:10]:
                            symbol = stock_candidate['symbol']
                            sim_logger.debug(f"SIM ENTRY CE: Scanning candidate {symbol}.")
                          
                            if symbol in fno_stocks and symbol not in traded_today:
                                sim_logger.debug(f"SIM ENTRY CE: {symbol} is FNO stock and not traded today.")
                                # Enforce volatility check only during 9:15-9:20 AM
                                if enforce_volatility:
                                    volatility = settings.VOLATILITY_STOCK_MAPPING.get(symbol, 0)
                                    sim_logger.debug(f"SIM ENTRY CE: Volatility for {symbol}: {volatility}%.")
                                    if volatility <= 2:
                                        sim_logger.debug(f"SIM ENTRY CE: {symbol} volatility {volatility} <= 2. Skipping.")
                                        continue
                                real_time_stock_data = live_ohlc_data.get(symbol)
                                if not real_time_stock_data:
                                    sim_logger.debug(f"SIM ENTRY CE: No data for {symbol}.")
                                    continue
                              
                                open_price = real_time_stock_data.get('open', 0)
                                low_price = real_time_stock_data.get('low', open_price)
                                high_price = real_time_stock_data.get('high', open_price)
                                ltp = real_time_stock_data.get('ltp', open_price)
                                sim_logger.debug(f"SIM ENTRY CE: {symbol} - Open: {open_price}, Low: {low_price}, High: {high_price}, LTP: {ltp}")
                                # Strict conditions: ltp > high and open == low
                                ltp_cross_high = ltp >= high_price
                                open_eq_low = open_price == low_price
                                sim_logger.debug(f"SIM ENTRY CE: {symbol} - LTP > High: {ltp_cross_high}, Open == Low: {open_eq_low}")
                                # if ltp_cross_high and open_eq_low:
                                if open_eq_low:

                                    real_time_stock_data['symbol'] = symbol
                                    sim_logger.debug(f"SIM ENTRY CE: Conditions met for {symbol}. Placing trade.")
                                    self.place_sim_trade(real_time_stock_data, 'CE')
                                    # Break after placing one trade to prevent multiple entries in one loop cycle
                                    break
                                else:
                                    sim_logger.debug(f"SIM ENTRY CE: {symbol} skipped - Conditions not met.")
                            else:
                                sim_logger.debug(f"SIM ENTRY CE: {symbol} skipped - not FNO or already traded.")
                    else:
                        sim_logger.info(f"SIM ENTRY CE: Max {MAX_CE_TRADES} CE trades reached.")
                  
                    # Put Option Entry Logic (Simplified)
                    pe_count = self._get_daily_trade_count('PE')
                    if pe_count < MAX_PE_TRADES:
                        sim_logger.debug(f"SIM ENTRY PE: Current count {pe_count}/{MAX_PE_TRADES}, scanning {len(losers[:10])} losers.")
                        for stock_candidate in losers[:10]:
                            symbol = stock_candidate['symbol']
                            sim_logger.debug(f"SIM ENTRY PE: Scanning candidate {symbol}.")
                          
                            if symbol in fno_stocks and symbol not in traded_today:
                                sim_logger.debug(f"SIM ENTRY PE: {symbol} is FNO stock and not traded today.")
                                # Enforce volatility check only during 9:15-9:20 AM
                                if enforce_volatility:
                                    volatility = settings.VOLATILITY_STOCK_MAPPING.get(symbol, 0)
                                    sim_logger.debug(f"SIM ENTRY PE: Volatility for {symbol}: {volatility}%.")
                                    if volatility <= 2:
                                        sim_logger.debug(f"SIM ENTRY PE: {symbol} volatility {volatility} <= 2. Skipping.")
                                        continue
                                real_time_stock_data = live_ohlc_data.get(symbol)
                                if not real_time_stock_data:
                                    sim_logger.debug(f"SIM ENTRY PE: No data for {symbol}.")
                                    continue
                              
                                open_price = real_time_stock_data.get('open', 0)
                                high_price = real_time_stock_data.get('high', open_price)
                                low_price = real_time_stock_data.get('low', open_price)
                                ltp = real_time_stock_data.get('ltp', open_price)
                                sim_logger.debug(f"SIM ENTRY PE: {symbol} - Open: {open_price}, High: {high_price}, Low: {low_price}, LTP: {ltp}")
                              
                                # Strict conditions: ltp < low and open == high
                                ltp_below_low = ltp <= low_price
                                open_eq_high = open_price == high_price
                                sim_logger.debug(f"SIM ENTRY PE: {symbol} - LTP < Low: {ltp_below_low}, Open == High: {open_eq_high}")
                                if ltp_below_low and open_eq_high:
                                    real_time_stock_data['symbol'] = symbol
                                    sim_logger.debug(f"SIM ENTRY PE: Conditions met for {symbol}. Placing trade.")
                                    self.place_sim_trade(real_time_stock_data, 'PE')
                                    break
                                else:
                                    sim_logger.debug(f"SIM ENTRY PE: {symbol} skipped - Conditions not met.")
                            else:
                                sim_logger.debug(f"SIM ENTRY PE: {symbol} skipped - not FNO or already traded.")
                    else:
                        sim_logger.info(f"SIM ENTRY PE: Max {MAX_PE_TRADES} PE trades reached.")
                      
                # Continue monitoring even if entry window is closed
                sim_logger.debug("SIM LOOP: Starting monitoring cycle.")
                self.monitor_and_manage_trades()
                # Check portfolio P&L after monitoring
                sim_logger.debug("SIM LOOP: Starting portfolio PNL check.")
                self.check_portfolio_pnl()
            except Exception as e:
                sim_logger.error(f"SIM ({self.user.username}): Unhandled error in loop: {e}", exc_info=True)
            sim_logger.debug("SIM LOOP: Sleeping for 5 seconds.")
            time.sleep(5)
        sim_logger.info(f"SIM: Stopping main loop for {self.user.username}")
def start_simulation(user):
    sim_logger.info(f"SIM START: Request to start simulation for user {user.username}.")
    with simulation_thread_manager['lock']:
        if simulation_thread_manager.get('bot_instance'):
            sim_logger.warning("Simulation start requested, but it is already running.")
            return
        master_account = Account.objects.filter(user=user, is_master=True).first()
        if not master_account:
            sim_logger.error("Cannot start simulation: Master account not found.")
            return
        sim_logger.debug(f"SIM START: Found master account {master_account.account_name} for user {user.username}.")
        bot = SimulationBot(user, master_account)
        simulation_thread_manager['bot_instance'] = bot
      
        thread = threading.Thread(target=bot.run, daemon=True)
        thread.start()
        sim_logger.info("--- Simulation Started ---")
def stop_simulation():
    sim_logger.info("SIM STOP: Request to stop simulation.")
    with simulation_thread_manager['lock']:
        bot = simulation_thread_manager.get('bot_instance')
        if bot:
            sim_logger.info("--- Simulation Stop Requested ---")
            bot.is_running = False
            simulation_thread_manager['bot_instance'] = None
        else:
            sim_logger.warning("Simulation stop requested, but it was not running.")