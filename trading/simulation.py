# trading/retest_breakout_engine.py
import json
import logging
import threading
import time
import math
import re
from datetime import datetime as dt, date, time as dt_time, timedelta
from collections import defaultdict

import pytz
from django.conf import settings
from django.db import transaction, OperationalError
from django.utils import timezone

from tenacity import retry, stop_after_attempt, wait_exponential

from trading.models import Account, SimulationTrade
from trading.utils import get_redis_connection, get_kite  # keep using your existing utils

logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')
redis_client = get_redis_connection()

# Configurable limits
MARKET_START_TIME = dt_time(9, 15, 30)   # start entries after 09:15:30
ENTRY_END_TIME = dt_time(14, 30, 0)       # stop new entries at 12:00
SQUARE_OFF_TIME = dt_time(15, 19, 0)     # square off all positions at 12:30

MAX_TRADES_TOTAL = 16
MAX_TRADES_PER_INDEX = 2
MIN_VOLUME = 5000

PER_TRADE_CAPITAL = getattr(settings, "PER_TRADE_CAPITAL", 40000)
MAX_PER_LOT_CAPITAL = getattr(settings, "MAX_PER_LOT_CAPITAL", 15000)

# Portfolio P&L limits (INR)
PORTFOLIO_PROFIT_TARGET = 25000
PORTFOLIO_LOSS_LIMIT = -25000

# Option trade parameters
TRADE_TARGET_PCT = 0.45
TRADE_SL_PCT = 0.40
TRADE_TSL_PCT = 0.395
STOCK_SL_PCT = 0.0175

# Redis keys (used by your LiveTickerManager)
KEY_LIVE_OHLC = "live_ohlc_data"
KEY_LIVE_NFO_OHLC = "live_nfo_ohlc_data"
KEY_FNO_GAINERS = "fno_gainers"
KEY_FNO_LOSERS = "fno_losers"
KEY_TOP_SECTORS = "top_sectors"       # published by LiveTickerManager
KEY_BOTTOM_SECTORS = "bottom_sectors" # published by LiveTickerManager
KEY_INSTRUMENT_MAP = "instrument_map"

# Simulation thread manager
simulation_thread_manager = {"lock": threading.Lock(), "bot_instance": None}


def parse_date_safe(expiry_raw):
    if not expiry_raw:
        return None
    if isinstance(expiry_raw, date):
        return expiry_raw
    if isinstance(expiry_raw, dt):
        return expiry_raw.date()
    s = str(expiry_raw).strip()
    fmts = ["%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d-%b-%Y", "%d%b%Y", "%d-%b-%y"]
    for f in fmts:
        try:
            return dt.strptime(s, f).date()
        except Exception:
            continue
    try:
        return dt.fromisoformat(s).date()
    except Exception:
        return None


def safe_int(x, default=None):
    try:
        return int(x)
    except Exception:
        try:
            return int(float(x))
        except Exception:
            return default


def calculate_total_pnl(open_trades, redis_client):
    """Unrealized P&L using live option LTPs from live_nfo_ohlc_data."""
    if not open_trades:
        return 0.0
    net = 0.0
    raw = redis_client.get(KEY_LIVE_NFO_OHLC)
    live_nfo = json.loads(raw) if raw else {}
    for t in open_trades:
        ltp = live_nfo.get(t.symbol, {}).get("ltp", 0.0)
        if ltp and t.entry_price is not None:
            net += (ltp - t.entry_price) * (t.lot_size or 0)
    return net


class SimulationBot:
    """Simulation / retest-breakout engine implementing the requested rules."""

    # Matches instrument trading symbol that begins with underlying letters followed by digits + expiry + CE/PE (typical kite format)
    symbol_regex = re.compile(r'([A-Z]+)\d{2}[A-Z]{3}\d{4}[A-Z]{2}')

    def __init__(self, user):
        self.user = user
        self.ist = IST
        self.redis = redis_client
        self.is_running = True

        # Redis keys per-day
        today = dt.now(self.ist).date().isoformat()
        self.traded_symbols_key = f"user:{self.user.id}:sim_traded_symbols:{today}"
        self.ce_trades_key = f"user:{self.user.id}:sim_ce_trades:{today}"
        self.pe_trades_key = f"user:{self.user.id}:sim_pe_trades:{today}"
        self.total_trades_key = f"user:{self.user.id}:sim_total_trades:{today}"
        self.index_trade_count_prefix = f"user:{self.user.id}:sim_index_trades:"  # + {index}:{date}
        # record stocks for which no suitable option contract was found (per-day)
        self.no_contract_skip_key = f"user:{self.user.id}:sim_no_contract_skip:{today}"

        # load SIMULATION_FNO_STOCKS from settings (fallback to empty set)
        try:
            fno_list = getattr(settings, "SIMULATION_FNO_STOCKS", []) or []
            self.fno_stocks = {s.strip().upper() for s in fno_list if isinstance(s, str) and s.strip()}
        except Exception:
            self.fno_stocks = set()

        # state
        try:
            self.total_trades = int(self.redis.get(self.total_trades_key) or 0)
        except Exception:
            self.total_trades = 0
        self.index_trade_count = defaultdict(int)  # ephemeral, persisted after increment
        self.open_trades_cache = {}
        self.load_open_trades_to_cache()

        logger.info(f"SIM({self.user.username}): Initialized. total_trades={self.total_trades}; fno_count={len(self.fno_stocks)}")

    # ---------- helpers ----------
    def _is_fno_stock(self, symbol):
        if not symbol:
            return False
        try:
            return symbol.upper() in self.fno_stocks
        except Exception:
            return False

    def _model_has_field(self, model_class, field_name):
        """
        Return True if Django model_class has a field named field_name.
        Safe to call at runtime.
        """
        try:
            model_class._meta.get_field(field_name)
            return True
        except Exception:
            return False

    def load_open_trades_to_cache(self):
        open_trades = SimulationTrade.objects.filter(user=self.user, status="OPEN")
        self.open_trades_cache = {t.id: t for t in open_trades}
        logger.info(f"SIM({self.user.username}): Loaded {len(self.open_trades_cache)} open trades into cache.")

    def _get_top_sectors(self, top_n=4):
        """
        Reads 'top_sectors' and 'bottom_sectors' published by LiveTickerManager.
        Expects these keys to be JSON lists of index instrument objects with 'symbol' and 'change'.
        Returns (top_gainers_sector_symbols, top_losers_sector_symbols)
        """
        try:
            raw_top = self.redis.get(KEY_TOP_SECTORS)
            raw_bottom = self.redis.get(KEY_BOTTOM_SECTORS)
            if not raw_top or not raw_bottom:
                return [], []
            top_list = json.loads(raw_top)
            bottom_list = json.loads(raw_bottom)
            top_sorted = sorted(top_list, key=lambda x: x.get("change", 0), reverse=True)[:top_n]
            bottom_sorted = sorted(bottom_list, key=lambda x: x.get("change", 0))[:top_n]
            top_symbols = [x.get("symbol") for x in top_sorted if x.get("symbol")]
            bottom_symbols = [x.get("symbol") for x in bottom_sorted if x.get("symbol")]
            return top_symbols, bottom_symbols
        except Exception:
            return [], []

    def _get_index_change_from_live(self, index_symbol):
        """
        Pull index change either from live_ohlc_data (if index instrument published there)
        or from top/bottom sectors lists.
        """
        if not index_symbol:
            return 0.0
        try:
            live_raw = self.redis.get(KEY_LIVE_OHLC)
            if live_raw:
                live = json.loads(live_raw)
                if index_symbol in live:
                    return float(live[index_symbol].get("change", 0.0))
            # fallback: check top/bottom sectors arrays
            top_raw = self.redis.get(KEY_TOP_SECTORS)
            bottom_raw = self.redis.get(KEY_BOTTOM_SECTORS)
            for raw in (top_raw, bottom_raw):
                if not raw:
                    continue
                arr = json.loads(raw)
                for it in arr:
                    if it.get("symbol") == index_symbol:
                        return float(it.get("change", 0.0))
        except Exception:
            pass
        return 0.0

    def _get_stock_live(self, symbol):
        """Return dict for stock from live_ohlc_data or None."""
        try:
            raw = self.redis.get(KEY_LIVE_OHLC)
            if not raw:
                return None
            live = json.loads(raw)
            return live.get(symbol)
        except Exception:
            return None

    def _get_fno_lists(self):
        """Return gainers, losers arrays from redis (lists of {symbol, ltp, change, ...})."""
        try:
            g = self.redis.get(KEY_FNO_GAINERS)
            l = self.redis.get(KEY_FNO_LOSERS)
            gainers = json.loads(g) if g else []
            losers = json.loads(l) if l else []
            return gainers, losers
        except Exception:
            return [], []

    def _find_best_option_contract(self, stock_data, option_type):
        """
        Choose best ATM option based on instrument_map cache.
        Returns (option_tradingsymbol, lot_size) or (None, None).
        """
        try:
            instrument_map_raw = self.redis.get(KEY_INSTRUMENT_MAP)
            if not instrument_map_raw:
                return None, None
            full_map = json.loads(instrument_map_raw)
            # Build lookup: symbol -> inst
            lookup = {}
            for token, v in full_map.items():
                key_sym = (v.get("symbol") or "").upper()
                lookup[key_sym] = v

            underlying = stock_data["symbol"].upper()
            # choose by matching symbols ending with underlying + expiry + CE/PE pattern OR v['name']
            candidates = []
            for inst in lookup.values():
                sym = (inst.get("symbol") or "").upper()
                itype = (inst.get("instrument_type") or "").upper()
                if (itype in ("OPT", "FUT") or sym.endswith("CE") or sym.endswith("PE")) and inst.get("name", "").upper().startswith(underlying):
                    if option_type == "CE" and sym.endswith("CE"):
                        candidates.append(inst)
                    elif option_type == "PE" and sym.endswith("PE"):
                        candidates.append(inst)
            # filter strikes & expiries >= today
            today = dt.now(self.ist).date()
            valid = []
            for c in candidates:
                exp = parse_date_safe(c.get("expiry"))
                if exp and exp >= today:
                    if c.get("strike") is not None:
                        valid.append(c)
            if not valid:
                return None, None
            # pick expiry nearest (first) and pick strike closest to underlying LTP
            underlying_ltp = stock_data.get("ltp") or 0.0
            expiries = sorted(set(parse_date_safe(c.get("expiry")) for c in valid if parse_date_safe(c.get("expiry"))))
            chosen_expiry = expiries[0] if expiries else None
            cand_for_exp = [c for c in valid if parse_date_safe(c.get("expiry")) == chosen_expiry]
            if not cand_for_exp:
                return None, None
            best = min(cand_for_exp, key=lambda c: abs((c.get("strike") or 0) - (underlying_ltp or 0)))
            return best.get("symbol"), best.get("lot_size", 1)
        except Exception:
            return None, None

    def _get_initial_entry_price(self, option_symbol):
        """Look up best ask from live_nfo data; fallback to LTP; add small buffer."""
        try:
            raw = self.redis.get(KEY_LIVE_NFO_OHLC)
            if not raw:
                return 0.0
            live_nfo = json.loads(raw)
            od = live_nfo.get(option_symbol, {}) or {}
            depth = od.get("depth", {})
            sells = depth.get("sell", [])
            best_ask = sells[0].get("price") if sells and sells[0].get("price") else 0.0
            if not best_ask:
                best_ask = od.get("ltp", 0.0)
            if not best_ask or best_ask <= 0:
                return 0.0
            return float(best_ask) + 0.10
        except Exception:
            return 0.0

    def _check_liquidity(self, option_symbol, lot_size):
        """Check top-of-book spread and quantity."""
        try:
            raw = self.redis.get(KEY_LIVE_NFO_OHLC)
            if not raw:
                return False
            live_nfo = json.loads(raw)
            od = live_nfo.get(option_symbol, {}) or {}
            depth = od.get("depth", {})
            bids = depth.get("buy", [])
            asks = depth.get("sell", [])
            if not bids or not asks:
                return False
            best_bid = bids[0].get("price", 0.0)
            best_ask = asks[0].get("price", 0.0)
            if best_bid <= 0:
                return False
            spread = (best_ask - best_bid) / best_bid if best_bid else float("inf")
            if spread > 0.05:
                return False
            total_ask_qty = sum(item.get("quantity", 0) for item in asks[:5])
            if total_ask_qty < lot_size:
                return False
            return True
        except Exception:
            return False

    def _increment_redis_index_count(self, index_name):
        key = f"{self.index_trade_count_prefix}{index_name}:{dt.now(self.ist).date().isoformat()}"
        try:
            self.index_trade_count[index_name] += 1
            self.redis.set(key, self.index_trade_count[index_name], ex=86400)
        except Exception:
            pass

    def _increment_redis_total_trades(self):
        try:
            self.total_trades += 1
            self.redis.incr(self.total_trades_key)
            self.redis.expire(self.total_trades_key, 86400)
        except Exception:
            pass

    # ---------- core: placing trades ----------
    def place_sim_trade(self, stock_live_data, option_type):
        """
        Wraps the existing DB creation logic. Observes per-index and total caps.
        stock_live_data must include at least 'symbol', 'ltp', 'volume', 'change'.
        """
        if self.total_trades >= MAX_TRADES_TOTAL:
            logger.info(f"SIM({self.user.username}): Max total trades reached ({MAX_TRADES_TOTAL}). Skipping.")
            return

        sym = stock_live_data.get("symbol")
        if not sym:
            return

        # determine stock_index/sector using settings mapping
        stock_index = getattr(settings, "STOCK_INDEX_MAPPING", {}).get(sym)
        if stock_index and self.index_trade_count.get(stock_index, 0) >= MAX_TRADES_PER_INDEX:
            logger.info(f"SIM({self.user.username}): per-index cap reached for {stock_index}. Skipping {sym}.")
            return

        try:
            option_symbol, base_lot = self._find_best_option_contract(stock_live_data, option_type)
            if not option_symbol:
                # no suitable option contract — record skip so we don't repeatedly try this stock today
                try:
                    self.redis.sadd(self.no_contract_skip_key, sym)
                    self.redis.expire(self.no_contract_skip_key, 86400)
                except Exception:
                    logger.exception(f"SIM({self.user.username}): Failed to mark {sym} as no-contract-skip in Redis.")
                logger.warning(f"SIM({self.user.username}): Could not find a suitable option for {sym}. Marked to skip for today.")
                return

            if not self._check_liquidity(option_symbol, base_lot):
                logger.debug(f"SIM({self.user.username}): Liquidity insufficient for {option_symbol}.")
                return

            entry_price = self._get_initial_entry_price(option_symbol)
            if not entry_price or entry_price <= 0:
                logger.debug(f"SIM({self.user.username}): Entry price invalid for {option_symbol}.")
                return

            investment_per_lot = base_lot * entry_price
            if investment_per_lot > MAX_PER_LOT_CAPITAL:
                num_lots = 1
            else:
                num_lots = math.floor(PER_TRADE_CAPITAL / (investment_per_lot or 1))
                if num_lots < 1:
                    num_lots = 1

            total_investment = num_lots * investment_per_lot
            actual_lot_size = num_lots * base_lot

            target_price = entry_price * (1 + TRADE_TARGET_PCT)
            stop_loss_price = entry_price * (1 - TRADE_SL_PCT)

            # Prepare kwargs for creation (do not pass unknown model fields)
            trade_kwargs = dict(
                user=self.user,
                symbol=option_symbol,
                option_type=option_type,
                entry_price=entry_price,
                status="OPEN",
                lot_size=actual_lot_size,
                high_water_mark=entry_price,
                investment_amount=total_investment,
                target_price=target_price,
                stop_loss_price=stop_loss_price,
            )

            with transaction.atomic():
                # Create trade safely
                trade = SimulationTrade.objects.create(**trade_kwargs)

                # If model has 'stock_entry_price' field, set it and persist.
                if self._model_has_field(SimulationTrade, "stock_entry_price"):
                    try:
                        setattr(trade, "stock_entry_price", stock_live_data.get("ltp"))
                        trade.save(update_fields=["stock_entry_price"])
                    except Exception:
                        logger.exception(f"SIM({self.user.username}): Failed to set stock_entry_price for trade {trade.id}")

                # cache + redis updates + counters
                self.open_trades_cache[trade.id] = trade
                try:
                    self.redis.sadd(self.traded_symbols_key, sym)
                    self.redis.expire(self.traded_symbols_key, 86400)
                except Exception:
                    logger.exception(f"SIM({self.user.username}): Failed to update traded symbols in Redis for {sym}.")

                if stock_index:
                    self._increment_redis_index_count(stock_index)
                if option_type == "CE":
                    self.redis.incr(self.ce_trades_key)
                    self.redis.expire(self.ce_trades_key, 86400)
                else:
                    self.redis.incr(self.pe_trades_key)
                    self.redis.expire(self.pe_trades_key, 86400)
                self._increment_redis_total_trades()

            logger.info(f"SIM({self.user.username}): Placed {option_type} {option_symbol} entry {entry_price:.2f} qty {actual_lot_size} invest {total_investment:.2f}")
        except Exception as e:
            logger.exception(f"SIM({self.user.username}): Error placing sim trade for {sym}: {e}")

    # ---------- exits ----------
    def _exit_trade(self, trade, exit_price, reason):
        lock_key = f"user:{self.user.id}:sim_exit_lock:{trade.id}"
        if self.redis.set(lock_key, "locked", nx=True, ex=60):
            try:
                trade.exit_price = exit_price
                trade.pnl = (trade.exit_price - trade.entry_price) * (trade.lot_size or 0)
                trade.status = "CLOSED"
                trade.exit_reason = reason
                trade.exit_time = timezone.now()
                trade.save()
                self.open_trades_cache.pop(trade.id, None)
                logger.info(f"SIM({self.user.username}): Exited {trade.symbol} | pnl={trade.pnl:.2f} | reason={reason}")
            except Exception:
                logger.exception(f"SIM({self.user.username}): Error exiting trade {trade.symbol}")
            finally:
                self.redis.delete(lock_key)
        else:
            logger.warning(f"SIM({self.user.username}): Exit lock held for {trade.symbol}. Skipping exit attempt.")

    def exit_all_positions(self, reason):
        logger.info(f"SIM({self.user.username}): Squaring off all {len(self.open_trades_cache)} positions due to: {reason}")
        for t in list(self.open_trades_cache.values()):
            try:
                exit_price = self._fetch_option_ltp(t.symbol) or t.entry_price
                self._exit_trade(t, exit_price, reason)
            except Exception:
                logger.exception(f"SIM({self.user.username}): Error while exit_all for {t.symbol}")

    def _fetch_option_ltp(self, option_symbol):
        try:
            raw = self.redis.get(KEY_LIVE_NFO_OHLC)
            if not raw:
                return 0.0
            live = json.loads(raw)
            return float(live.get(option_symbol, {}).get("ltp", 0.0) or 0.0)
        except Exception:
            return 0.0

    # ---------- monitor and manage ----------
    def monitor_and_manage_trades(self):
        """Check open trades and fire exits based on target, SL, TSL, underlying high/low etc."""
        if not self.open_trades_cache:
            return
        try:
            raw = self.redis.get(KEY_LIVE_OHLC)
            live = json.loads(raw) if raw else {}
        except Exception:
            live = {}

        for trade_id, trade in list(self.open_trades_cache.items()):
            option_ltp = self._fetch_option_ltp(trade.symbol)
            if not option_ltp:
                continue
            underlying = None
            m = self.symbol_regex.match(trade.symbol)
            if m:
                underlying = m.group(1)
            # fallback: try parse from trade.symbol by removing numbers etc - if regex fails we'll skip some
            stock_live = live.get(underlying) if underlying else None
            if not stock_live:
                continue
            stock_ltp = stock_live.get("ltp", 0.0)
            stock_high = stock_live.get("high", stock_ltp)
            stock_low = stock_live.get("low", stock_ltp)

            # update HWM
            try:
                if option_ltp > (trade.high_water_mark or 0):
                    trade.high_water_mark = option_ltp
                    trade.save(update_fields=["high_water_mark"])
            except OperationalError:
                logger.exception(f"SIM({self.user.username}): DB operational error updating HWM for {trade.symbol}")

            should_exit = False
            reason = ""

            # 1 target
            if option_ltp >= (trade.target_price or 1e18):
                should_exit = True
                reason = "Premium target hit"
            # 2 fixed SL
            elif hasattr(trade, "stop_loss_price") and option_ltp <= (trade.stop_loss_price or -1e18):
                should_exit = True
                reason = "Fixed stop loss hit"
            # 3 trailing stop
            elif option_ltp <= (trade.high_water_mark or option_ltp) * (1 - TRADE_TSL_PCT):
                should_exit = True
                reason = "Trailing stop loss hit"
            # 4 underlying low/high
            elif trade.option_type == "CE" and stock_ltp <= stock_low:
                should_exit = True
                reason = "Underlying day low broken (CE)"
            elif trade.option_type == "PE" and stock_ltp >= stock_high:
                should_exit = True
                reason = "Underlying day high broken (PE)"
            # 5 stock SL for PE (safe getattr)
            elif trade.option_type == "PE":
                stock_entry_price = getattr(trade, "stock_entry_price", None)
                if stock_entry_price and stock_ltp <= (stock_entry_price * (1 - STOCK_SL_PCT)):
                    should_exit = True
                    reason = "Stock SL for PE hit"

            if should_exit:
                self._exit_trade(trade, option_ltp, reason)

    def check_portfolio_pnl(self):
        """Compute realized + unrealized and exit_all if beyond portfolio thresholds."""
        now = dt.now(self.ist)
        closed_today = SimulationTrade.objects.filter(user=self.user, status="CLOSED", exit_time__date=now.date())
        realized = sum((t.pnl or 0.0) for t in closed_today)
        unreal = calculate_total_pnl(list(self.open_trades_cache.values()), self.redis)
        total = realized + unreal
        logger.info(f"SIM({self.user.username}): Portfolio P&L: total={total:.2f} (realized={realized:.2f}, unreal={unreal:.2f})")
        if total >= PORTFOLIO_PROFIT_TARGET:
            self.exit_all_positions(f"Portfolio profit target reached ({PORTFOLIO_PROFIT_TARGET})")
            self.is_running = False
        elif total <= PORTFOLIO_LOSS_LIMIT:
            self.exit_all_positions(f"Portfolio loss limit reached ({PORTFOLIO_LOSS_LIMIT})")
            self.is_running = False

    # ---------- main loop ----------
    def run(self):
        logger.info(f"SIM({self.user.username}): Starting sim loop.")
        while self.is_running:
            try:
                now_ist = dt.now(self.ist)
                tnow = now_ist.time()

                # square off and stop at SQUARE_OFF_TIME
                if tnow >= SQUARE_OFF_TIME:
                    logger.info(f"SIM({self.user.username}): Square-off time reached ({SQUARE_OFF_TIME}). Squaring off and stopping.")
                    self.exit_all_positions("Time-based square-off")
                    self.is_running = False
                    break

                # only operate on weekdays
                if now_ist.weekday() >= 5:
                    time.sleep(60)
                    continue

                # Load live data
                raw_live = self.redis.get(KEY_LIVE_OHLC)
                live = json.loads(raw_live) if raw_live else {}

                # ENTRY logic between MARKET_START_TIME and ENTRY_END_TIME
                if MARKET_START_TIME <= tnow <= ENTRY_END_TIME and self.total_trades < MAX_TRADES_TOTAL:
                    gainers, losers = self._get_fno_lists()
                    top_gains_sectors, top_losses_sectors = self._get_top_sectors(top_n=4)

                    top_gainers_sectors_set = set(top_gains_sectors)
                    top_losers_sectors_set = set(top_losses_sectors)

                    # CE scanning - top F&O gainers
                    ce_count = int(self.redis.get(self.ce_trades_key) or 0)
                    if ce_count < getattr(settings, "MAX_CE_TRADES", 5):
                        for item in (gainers[:20] if gainers else []):
                            if self.total_trades >= MAX_TRADES_TOTAL:
                                break
                            symbol = item.get("symbol") if isinstance(item, dict) else item
                            if not symbol or not self._is_fno_stock(symbol):
                                continue

                            # Skip if previously marked no suitable option contract today
                            try:
                                if self.redis.sismember(self.no_contract_skip_key, symbol):
                                    logger.debug(f"SIM({self.user.username}): Skipping {symbol} — previously marked no suitable option contract.")
                                    continue
                            except Exception:
                                logger.exception(f"SIM({self.user.username}): Error checking no-contract-skip for {symbol}")

                            # Volatility check (skip low vol)
                            volatility = getattr(settings, "VOLATILITY_STOCK_MAPPING", {}).get(symbol, 0)
                            try:
                                vol_val = float(volatility or 0.0)
                            except Exception:
                                vol_val = 0.0
                            logger.debug(f"SIM ENTRY CE: Volatility for {symbol}: {vol_val}%.")
                            if vol_val <= 1.5:
                                logger.debug(f"SIM ENTRY CE: {symbol} volatility {vol_val} <= 1.5. Skipping.")
                                continue

                            # Already traded check
                            try:
                                traded_members = self.redis.smembers(self.traded_symbols_key) or set()
                                traded_set = {s.decode('utf-8') if isinstance(s, bytes) else s for s in traded_members}
                            except Exception:
                                traded_set = set()
                            if symbol in traded_set:
                                continue

                            sdata = live.get(symbol)
                            if not sdata:
                                continue
                            if int(sdata.get("volume", 0) or 0) <= MIN_VOLUME:
                                continue

                            stock_change = float(sdata.get("change", 0.0) or 0.0)
                            stock_sector = getattr(settings, "STOCK_INDEX_MAPPING", {}).get(symbol)
                            if not stock_sector:
                                continue
                            index_change = self._get_index_change_from_live(stock_sector)

                            # Day-high breakout condition
                            try:
                                ltp = float(sdata.get("ltp") or 0.0)
                                day_high = float(sdata.get("high") or 0.0)
                            except Exception:
                                ltp, day_high = 0.0, 0.0

                            if (
                                stock_change > 0
                                and index_change > 0
                                and stock_sector in top_gainers_sectors_set
                                and day_high > 0
                                and ltp >= day_high
                            ):
                                sdata["symbol"] = symbol
                                logger.debug(
                                    f"SIM({self.user.username}): CE entry — {symbol} | "
                                    f"Sector={stock_sector}, LTP={ltp}, High={day_high}, Vol={vol_val}"
                                )
                                self.place_sim_trade(sdata, "CE")
                                break

                    # PE scanning - top F&O losers
                    pe_count = int(self.redis.get(self.pe_trades_key) or 0)
                    if pe_count < getattr(settings, "MAX_PE_TRADES", 5):
                        for item in (losers[:20] if losers else []):
                            if self.total_trades >= MAX_TRADES_TOTAL:
                                break
                            symbol = item.get("symbol") if isinstance(item, dict) else item
                            if not symbol or not self._is_fno_stock(symbol):
                                continue

                            # Skip if previously marked no suitable option contract today
                            try:
                                if self.redis.sismember(self.no_contract_skip_key, symbol):
                                    logger.debug(f"SIM({self.user.username}): Skipping {symbol} — previously marked no suitable option contract.")
                                    continue
                            except Exception:
                                logger.exception(f"SIM({self.user.username}): Error checking no-contract-skip for {symbol}")

                            # Volatility check (skip low vol)
                            volatility = getattr(settings, "VOLATILITY_STOCK_MAPPING", {}).get(symbol, 0)
                            try:
                                vol_val = float(volatility or 0.0)
                            except Exception:
                                vol_val = 0.0
                            logger.debug(f"SIM ENTRY PE: Volatility for {symbol}: {vol_val}%.")
                            if vol_val <= 1.5:
                                logger.debug(f"SIM ENTRY PE: {symbol} volatility {vol_val} <= 1.5. Skipping.")
                                continue

                            # Already traded check
                            try:
                                traded_members = self.redis.smembers(self.traded_symbols_key) or set()
                                traded_set = {s.decode('utf-8') if isinstance(s, bytes) else s for s in traded_members}
                            except Exception:
                                traded_set = set()
                            if symbol in traded_set:
                                continue

                            sdata = live.get(symbol)
                            if not sdata:
                                continue
                            if int(sdata.get("volume", 0) or 0) <= MIN_VOLUME:
                                continue

                            stock_change = float(sdata.get("change", 0.0) or 0.0)
                            stock_sector = getattr(settings, "STOCK_INDEX_MAPPING", {}).get(symbol)
                            if not stock_sector:
                                continue
                            index_change = self._get_index_change_from_live(stock_sector)

                            # Day-low breakdown condition
                            try:
                                ltp = float(sdata.get("ltp") or 0.0)
                                day_low = float(sdata.get("low") or 0.0)
                            except Exception:
                                ltp, day_low = 0.0, 0.0

                            if (
                                stock_change < 0
                                and index_change < 0
                                and stock_sector in top_losers_sectors_set
                                and day_low > 0
                                and ltp <= day_low
                            ):
                                sdata["symbol"] = symbol
                                logger.debug(
                                    f"SIM({self.user.username}): PE entry — {symbol} | "
                                    f"Sector={stock_sector}, LTP={ltp}, Low={day_low}, Vol={vol_val}"
                                )
                                self.place_sim_trade(sdata, "PE")
                                break

                # Monitoring always runs during market hours
                self.monitor_and_manage_trades()
                self.check_portfolio_pnl()
            except Exception:
                logger.exception(f"SIM({self.user.username}): Unhandled exception in loop.")
            time.sleep(5)

        logger.info(f"SIM({self.user.username}): Main loop stopped.")


# Thread control functions
def start_simulation(user):
    logger.info(f"SIM: Request to start simulation for user {user.username}.")
    with simulation_thread_manager["lock"]:
        if simulation_thread_manager.get("bot_instance"):
            logger.warning("SIM: Simulation already running.")
            return
        bot = SimulationBot(user)
        simulation_thread_manager["bot_instance"] = bot
        t = threading.Thread(target=bot.run, daemon=True)
        t.start()
        logger.info("SIM: Simulation started.")


def stop_simulation():
    logger.info("SIM: Request to stop simulation.")
    with simulation_thread_manager["lock"]:
        bot = simulation_thread_manager.get("bot_instance")
        if not bot:
            logger.warning("SIM: No simulation running.")
            return
        bot.is_running = False
        simulation_thread_manager["bot_instance"] = None
        logger.info("SIM: Stop requested.")
