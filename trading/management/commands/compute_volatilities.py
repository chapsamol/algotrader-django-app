# # # from django.core.management.base import BaseCommand
# # # from trading.websockets import compute_and_store_daily_volatilities  # Adjust import path if needed

# # # class Command(BaseCommand):
# # #     help = 'Compute and store daily volatilities for stocks in Redis'

# # #     def handle(self, *args, **options):
# # #         self.stdout.write('Starting volatility computation...')
# # #         compute_and_store_daily_volatilities()
# # #         self.stdout.write(self.style.SUCCESS('Volatility computation complete. Check Redis with HGETALL daily_volatilities'))

# # trading/management/commands/compute_volatilities.py
# import json
# import re
# import time
# import difflib
# import logging
# from datetime import datetime, timedelta

# import numpy as np
# import pandas as pd
# import pytz

# from django.core.management.base import BaseCommand
# from django.conf import settings
# from django.db import transaction

# # Adjust these imports to match your project utilities
# from trading.models import Account
# from trading.websockets import safe_int
# logger = logging.getLogger(__name__)
# IST = pytz.timezone("Asia/Kolkata")
# from trading.utils import get_kite, get_redis_connection, is_market_open

# redis_client = get_redis_connection()
# def normalize_symbol_for_lookup(s):
#     """Uppercase, strip, remove spaces/dots/underscores/dashes for looser matching."""
#     if not s:
#         return ""
#     s = str(s).upper().strip()
#     s = re.sub(r'[\s\._]+', '', s)  # remove spaces, dots, underscores
#     s = s.replace('-', '')  # remove dashes
#     return s


# def build_tokens_by_symbol(instrument_map):
#     """
#     Build two mappings:
#       - tokens_by_symbol_raw: {'RELIANCE': token, ...}
#       - norm_to_symbol: {'RELIANCE': 'RELIANCE', 'BAJAJFINANCE': 'BAJFINANCE', ...}
#     Only includes NSE EQ instruments.
#     """
#     tokens_by_symbol_raw = {}
#     norm_to_symbol = {}

#     for token_str, info in instrument_map.items():
#         sym = (info.get('symbol') or "").upper().strip()
#         exch = info.get('exchange')
#         itype = info.get('instrument_type')
#         if exch == 'NSE' and itype == 'EQ' and sym:
#             token = safe_int(token_str)
#             tokens_by_symbol_raw[sym] = token
#             norm = normalize_symbol_for_lookup(sym)
#             if norm and norm not in norm_to_symbol:
#                 norm_to_symbol[norm] = sym

#     return tokens_by_symbol_raw, norm_to_symbol


# def find_token_for_stock(stock, tokens_by_symbol_raw, norm_to_symbol,
#                          instrument_map, alias_hash='instrument_aliases',
#                          suggestion_hash='instrument_alias_suggestions'):
#     """
#     Try (in order):
#       - Redis alias (instrument_aliases hash) -> exact instrument symbol
#       - exact symbol lookup
#       - normalized lookup
#       - substring contains / startswith
#       - fuzzy close matches (difflib)
#     If a very confident fuzzy match (ratio >= 0.90) is found, it will be auto-saved into alias_hash.
#     If a moderate match (0.75 <= ratio < 0.90) is found, it will be written into suggestion_hash for review.
#     Returns: token (int) or None
#     """
#     r = redis_client
#     stock_key = str(stock).strip().upper()
#     # 1) alias map in Redis (human-managed overrides)
#     try:
#         alias_sym = r.hget(alias_hash, stock_key)
#     except Exception:
#         alias_sym = None

#     if alias_sym:
#         alias_sym = alias_sym.decode() if isinstance(alias_sym, bytes) else alias_sym
#         token = tokens_by_symbol_raw.get(alias_sym)
#         if token:
#             logger.debug(f"ALIAS: {stock_key} -> {alias_sym} (via {alias_hash})")
#             return token
#         # alias exists but not in current instrument_map; continue to other lookups

#     # 2) direct exact lookup
#     if stock_key in tokens_by_symbol_raw:
#         return tokens_by_symbol_raw[stock_key]

#     # 3) normalized lookup
#     stock_norm = normalize_symbol_for_lookup(stock_key)
#     mapped_sym = norm_to_symbol.get(stock_norm)
#     if mapped_sym:
#         return tokens_by_symbol_raw.get(mapped_sym)

#     # 4) substring contains / startswith - prefer exact substring hits in instrument_map keys
#     candidates = [sym for sym in tokens_by_symbol_raw.keys() if stock_key in sym or sym in stock_key]
#     if candidates:
#         # choose best candidate (shortest symbol or startswith)
#         candidates_sorted = sorted(candidates, key=lambda x: (0 if x.startswith(stock_key) else 1, len(x)))
#         best = candidates_sorted[0]
#         return tokens_by_symbol_raw.get(best)

#     # 5) fuzzy matching via difflib.get_close_matches
#     symbols = list(tokens_by_symbol_raw.keys())
#     close = difflib.get_close_matches(stock_key, symbols, n=3, cutoff=0.6)
#     if not close:
#         logger.warning(f"VOLATILITY: No NSE EQ instrument found for {stock_key}. No fuzzy matches.")
#         return None

#     # compute best ratio
#     best = None
#     best_ratio = 0.0
#     for c in close:
#         ratio = difflib.SequenceMatcher(None, stock_key, c).ratio()
#         if ratio > best_ratio:
#             best_ratio = ratio
#             best = c

#     logger.info(f"VOLATILITY: Fuzzy best match for {stock_key} -> {best} (ratio={best_ratio:.2f})")

#     # auto-accept very confident matches, suggest moderate ones
#     if best_ratio >= 0.90:
#         try:
#             redis_client.hset(alias_hash, stock_key, best)
#             logger.info(f"VOLATILITY: Auto-saved alias {stock_key} -> {best} in Redis '{alias_hash}'")
#         except Exception:
#             logger.exception("Could not write alias to Redis; continuing without persisting alias.")
#         return tokens_by_symbol_raw.get(best)
#     else:
#         # store suggestion for manual review
#         suggestion = {"suggested_symbol": best, "ratio": round(best_ratio, 3)}
#         try:
#             redis_client.hset(suggestion_hash, stock_key, json.dumps(suggestion))
#             logger.info(f"VOLATILITY: Wrote suggestion for {stock_key} -> {best} (ratio={best_ratio:.2f}) into '{suggestion_hash}'")
#         except Exception:
#             logger.exception("Failed to write suggestion to Redis.")
#         return tokens_by_symbol_raw.get(best)  # still return candidate token (might be useful)
        

# class Command(BaseCommand):
#     help = 'Compute and store daily volatilities for stocks in Redis (robust lookup + aliasing)'

#     def handle(self, *args, **options):
#         self.stdout.write('Starting volatility computation (robust version)...')

#         if not redis_client:
#             logger.error("VOLATILITY: Redis client unavailable. Exiting.")
#             self.stderr.write("Redis unavailable.")
#             return

#         # Load instrument_map
#         instrument_map_json = redis_client.get('instrument_map')
#         if not instrument_map_json:
#             logger.error("VOLATILITY: instrument_map not found in Redis. Run cache_instruments_for_day() first.")
#             self.stderr.write("instrument_map not found in Redis. Run cache_instruments_for_day() first.")
#             return

#         try:
#             instrument_map = json.loads(instrument_map_json)
#         except Exception as e:
#             logger.exception("Failed to parse instrument_map JSON from Redis.")
#             self.stderr.write("Failed to parse instrument_map from Redis.")
#             return

#         # Build token indices once
#         tokens_by_symbol_raw, norm_to_symbol = build_tokens_by_symbol(instrument_map)

#         # stocks list
#         stocks = list(settings.STOCK_INDEX_MAPPING.keys())
#         self.stdout.write(f"Computing vol for {len(stocks)} stocks...")

#         # Kite master account
#         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
#         if not master_account:
#             logger.error("VOLATILITY: No master account found. Exiting.")
#             self.stderr.write("No master account found.")
#             return
#         kite = get_kite(master_account)

#         vol_daily = {}
#         vol_annual = {}
#         today = datetime.now(IST).date()
#         default_from_date = today - timedelta(days=365)

#         lam = 0.94
#         alpha = 1 - lam

#         for stock in stocks:
#             stock_key = str(stock).strip().upper()
#             token = find_token_for_stock(stock_key, tokens_by_symbol_raw, norm_to_symbol, instrument_map)

#             if not token:
#                 logger.warning(f"VOLATILITY: Skipping {stock_key} — no token found.")
#                 continue

#             # fetch historical data with simple retry/backoff
#             hist_data = None
#             for attempt in range(1, 3):
#                 try:
#                     hist_data = kite.historical_data(
#                         instrument_token=token,
#                         from_date=default_from_date,
#                         to_date=today,
#                         interval='day'
#                     )
#                     break
#                 except Exception as e:
#                     logger.warning(f"VOLATILITY: historical_data error for {stock_key} (attempt {attempt}): {e}")
#                     time.sleep(0.5 * attempt)
#             if not hist_data:
#                 logger.error(f"VOLATILITY: No historical_data returned for {stock_key}. Skipping.")
#                 continue

#             df = pd.DataFrame(hist_data)
#             if df.empty:
#                 logger.warning(f"VOLATILITY: Empty historical DataFrame for {stock_key}. Skipping.")
#                 continue

#             df['date'] = pd.to_datetime(df['date'])
#             df = df.sort_values('date').reset_index(drop=True)
#             df['LogReturn'] = np.log(df['close'] / df['close'].shift(1))
#             squared = df['LogReturn'].dropna().pow(2)
#             if squared.empty:
#                 logger.warning(f"VOLATILITY: Not enough price points for returns for {stock_key}.")
#                 continue

#             ewma_var = squared.ewm(alpha=alpha, adjust=False).mean()
#             last_var = ewma_var.iloc[-1] if not ewma_var.empty else None
#             if last_var is None or pd.isna(last_var) or last_var < 0:
#                 logger.warning(f"VOLATILITY: Invalid EWMA var for {stock_key}.")
#                 continue

#             daily_vol = float(np.sqrt(last_var))  # decimal
#             daily_pct = round(daily_vol * 100, 2)
#             annual_pct = round(daily_vol * (252 ** 0.5) * 100, 2)

#             vol_daily[stock_key] = daily_pct
#             vol_annual[stock_key] = annual_pct
#             logger.info(f"VOLATILITY: {stock_key} daily={daily_pct}% annual={annual_pct}%")

#             # rate-limit breathing room
#             time.sleep(0.15)

#         # Batch store in Redis
#         if vol_daily:
#             try:
#                 redis_client.hset('daily_volatilities', mapping=vol_daily)
#                 redis_client.hset('annual_volatilities', mapping=vol_annual)
#                 self.stdout.write(self.style.SUCCESS(f"Stored volatilities for {len(vol_daily)} stocks in Redis."))
#             except Exception:
#                 logger.exception("Failed to write volatilities to Redis.")
#                 self.stderr.write("Failed to write volatilities to Redis.")
#         else:
#             self.stdout.write("No volatilities computed.")

# trading/management/commands/compute_volatilities.py
"""
Compute and store daily & annual volatilities (EWMA) and VaR margins in Redis.

Usage:
  python manage.py compute_volatilities
  python manage.py compute_volatilities --lambda 0.99 --mpor 3 --lookback 365 --save-margins

Notes:
 - Uses instrument_map stored in Redis (key 'instrument_map') — run your cache_instruments_for_day() beforehand.
 - Stores hashes in Redis:
     'daily_volatilities' : {SYMBOL: "2.34"}          # percent (string) for readability
     'annual_volatilities' : {SYMBOL: "37.12"}        # percent
     'var_margins' : {SYMBOL: "6.78"}                 # percent VaR margin (with MPoR scaling)
     'volatility_metadata' : {SYMBOL: json(metadata)} # metadata about computation
 - Defaults: lambda=0.94 (RiskMetrics daily), lookback=365 days, mpor=3 days, z=3.5 sigma
"""
import json
import logging
import time
import difflib
import math
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytz

from django.core.management.base import BaseCommand
from django.conf import settings

from trading.models import Account
from trading.websockets import safe_int  # keep your existing util
from trading.utils import get_kite, get_redis_connection, is_market_open

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")

# Redis keys (make configurable if you want)
REDIS_KEY_INSTR_MAP = "instrument_map"
REDIS_KEY_DAILY_VOL = "daily_volatilities"
REDIS_KEY_ANNUAL_VOL = "annual_volatilities"
REDIS_KEY_VAR_MARGINS = "var_margins"
REDIS_KEY_METADATA = "volatility_metadata"
ALIAS_HASH = "instrument_aliases"
SUGGESTION_HASH = "instrument_alias_suggestions"


def normalize_symbol_for_lookup(s):
    if not s:
        return ""
    s = str(s).upper().strip()
    s = __import__("re").sub(r'[\s\._]+', '', s)
    s = s.replace('-', '')
    return s


def build_tokens_by_symbol(instrument_map):
    tokens_by_symbol_raw = {}
    norm_to_symbol = {}
    for token_str, info in instrument_map.items():
        sym = (info.get("symbol") or "").upper().strip()
        exch = info.get("exchange")
        itype = info.get("instrument_type")
        # Only NSE EQ by default. You may extend for indices/futures with config.
        if exch == "NSE" and itype == "EQ" and sym:
            token = safe_int(token_str)
            tokens_by_symbol_raw[sym] = token
            norm = normalize_symbol_for_lookup(sym)
            if norm and norm not in norm_to_symbol:
                norm_to_symbol[norm] = sym
    return tokens_by_symbol_raw, norm_to_symbol


def find_token_for_stock(stock, tokens_by_symbol_raw, norm_to_symbol,
                         instrument_map, redis_client, alias_hash=ALIAS_HASH,
                         suggestion_hash=SUGGESTION_HASH):
    stock_key = str(stock).strip().upper()
    # 1) alias map in Redis (human-managed overrides)
    try:
        alias_sym = redis_client.hget(alias_hash, stock_key)
    except Exception:
        alias_sym = None

    if alias_sym:
        alias_sym = alias_sym.decode() if isinstance(alias_sym, bytes) else alias_sym
        token = tokens_by_symbol_raw.get(alias_sym)
        if token:
            logger.debug(f"ALIAS: {stock_key} -> {alias_sym} (via {alias_hash})")
            return token

    # 2) direct exact lookup
    if stock_key in tokens_by_symbol_raw:
        return tokens_by_symbol_raw[stock_key]

    # 3) normalized lookup
    stock_norm = normalize_symbol_for_lookup(stock_key)
    mapped_sym = norm_to_symbol.get(stock_norm)
    if mapped_sym:
        return tokens_by_symbol_raw.get(mapped_sym)

    # 4) substring contains / startswith
    candidates = [sym for sym in tokens_by_symbol_raw.keys() if stock_key in sym or sym in stock_key]
    if candidates:
        candidates_sorted = sorted(candidates, key=lambda x: (0 if x.startswith(stock_key) else 1, len(x)))
        best = candidates_sorted[0]
        return tokens_by_symbol_raw.get(best)

    # 5) fuzzy matching
    symbols = list(tokens_by_symbol_raw.keys())
    close = difflib.get_close_matches(stock_key, symbols, n=3, cutoff=0.6)
    if not close:
        logger.warning(f"VOLATILITY: No NSE EQ instrument found for {stock_key}.")
        return None

    best = None
    best_ratio = 0.0
    for c in close:
        ratio = difflib.SequenceMatcher(None, stock_key, c).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best = c

    logger.info(f"VOLATILITY: Fuzzy best match for {stock_key} -> {best} (ratio={best_ratio:.2f})")
    if best_ratio >= 0.90:
        try:
            redis_client.hset(alias_hash, stock_key, best)
            logger.info(f"VOLATILITY: Auto-saved alias {stock_key} -> {best} in Redis '{alias_hash}'")
        except Exception:
            logger.exception("Could not write alias to Redis; continuing without persisting alias.")
        return tokens_by_symbol_raw.get(best)
    else:
        suggestion = {"suggested_symbol": best, "ratio": round(best_ratio, 3)}
        try:
            redis_client.hset(suggestion_hash, stock_key, json.dumps(suggestion))
            logger.info(f"VOLATILITY: Wrote suggestion for {stock_key} -> {best} (ratio={best_ratio:.2f}) into '{suggestion_hash}'")
        except Exception:
            logger.exception("Failed to write suggestion to Redis.")
        return tokens_by_symbol_raw.get(best)  # still return candidate token


def compute_ewma_variance(series_squared_returns, lam):
    """
    Compute EWMA variance series (using recursive definition).
    We use pandas ewm for stable numeric implementation: alpha = 1 - lam.
    series_squared_returns: pandas Series of squared log returns (no NaNs)
    lam: lambda in (0,1)
    """
    alpha = 1.0 - float(lam)
    return series_squared_returns.ewm(alpha=alpha, adjust=False).mean()


class Command(BaseCommand):
    help = "Compute and store daily volatilities and VaR margins for stocks in Redis (EWMA)"

    def add_arguments(self, parser):
        parser.add_argument("--lambda", dest="lam", type=float, default=0.94,
                            help="EWMA lambda decay factor (0 < lambda < 1). Default 0.94")
        parser.add_argument("--lookback", dest="lookback", type=int, default=365,
                            help="Number of days historic data to fetch (default 365)")
        parser.add_argument("--mpor", dest="mpor", type=int, default=3,
                            help="Margin Period of Risk in days (default 3). Will scale sigma by sqrt(mpor).")
        parser.add_argument("--z", dest="z", type=float, default=3.5,
                            help="Z-score / sigma multiple for VaR (default 3.5)")
        parser.add_argument("--save-margins", dest="save_margins", action="store_true",
                            help="Save VaR margins into Redis ('var_margins')")
        parser.add_argument("--rate-delay", dest="rate_delay", type=float, default=0.12,
                            help="Seconds sleep between API calls to avoid rate limits (default 0.12)")
        parser.add_argument("--stocks", dest="stocks", type=str, default="",
                            help="Comma-separated list of stock symbols to limit computation (defaults to settings.STOCK_INDEX_MAPPING keys)")

    def handle(self, *args, **options):
        lam = float(options.get("lam", 0.94))
        lookback = int(options.get("lookback", 365))
        mpor = int(options.get("mpor", 3))
        z = float(options.get("z", 3.5))
        save_margins = bool(options.get("save_margins", False))
        rate_delay = float(options.get("rate_delay", 0.12))
        stocks_option = options.get("stocks", "") or ""

        self.stdout.write(f"Starting volatility computation: lambda={lam}, lookback={lookback}d, mpor={mpor}, z={z}, save_margins={save_margins}")

        redis_client = get_redis_connection()
        if not redis_client:
            logger.error("VOLATILITY: Redis client unavailable. Exiting.")
            self.stderr.write("Redis unavailable.")
            return

        # Load instrument_map
        instrument_map_json = redis_client.get(REDIS_KEY_INSTR_MAP)
        if not instrument_map_json:
            logger.error(f"VOLATILITY: {REDIS_KEY_INSTR_MAP} not found in Redis. Run cache_instruments_for_day() first.")
            self.stderr.write(f"{REDIS_KEY_INSTR_MAP} not found in Redis. Run cache_instruments_for_day() first.")
            return

        try:
            instrument_map = json.loads(instrument_map_json)
        except Exception:
            logger.exception("Failed to parse instrument_map JSON from Redis.")
            self.stderr.write("Failed to parse instrument_map from Redis.")
            return

        tokens_by_symbol_raw, norm_to_symbol = build_tokens_by_symbol(instrument_map)

        # Determine stock list
        if stocks_option:
            stocks = [s.strip().upper() for s in stocks_option.split(",") if s.strip()]
        else:
            # Expect settings.STOCK_INDEX_MAPPING to exist (user provided)
            stocks = list(getattr(settings, "STOCK_INDEX_MAPPING", {}).keys())
            if not stocks:
                self.stderr.write("No stocks found in settings.STOCK_INDEX_MAPPING and --stocks not provided.")
                return

        self.stdout.write(f"Computing vol for {len(stocks)} stocks...")

        # Kite master account
        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account:
            logger.error("VOLATILITY: No master account found. Exiting.")
            self.stderr.write("No master account found.")
            return
        kite = get_kite(master_account)

        vol_daily = {}
        vol_annual = {}
        var_margins = {}
        metadata_map = {}

        today = datetime.now(IST).date()
        from_date = today - timedelta(days=lookback)

        # prepare z and mpor scaling
        sqrt_mpor = math.sqrt(max(1, mpor))
        # Safety: ensure valid lambda
        if not (0.0 < lam < 1.0):
            self.stderr.write("Invalid lambda. Must be 0 < lambda < 1")
            return

        for stock in stocks:
            stock_key = str(stock).strip().upper()
            token = find_token_for_stock(stock_key, tokens_by_symbol_raw, norm_to_symbol, instrument_map, redis_client)
            if not token:
                logger.warning(f"VOLATILITY: Skipping {stock_key} — no token found.")
                continue

            hist_data = None
            # Simple retry/backoff for kite.historical_data
            for attempt in range(1, 5):
                try:
                    hist_data = kite.historical_data(
                        instrument_token=token,
                        from_date=from_date,
                        to_date=today,
                        interval="day"
                    )
                    break
                except Exception as e:
                    wait = 0.5 * attempt
                    logger.warning(f"VOLATILITY: historical_data error for {stock_key} (attempt {attempt}): {e}; sleeping {wait}s")
                    time.sleep(wait)
            if not hist_data:
                logger.error(f"VOLATILITY: No historical_data returned for {stock_key}. Skipping.")
                continue

            df = pd.DataFrame(hist_data)
            if df.empty or "close" not in df.columns:
                logger.warning(f"VOLATILITY: Empty or invalid historical DataFrame for {stock_key}. Skipping.")
                continue

            # Ensure timeseries is sorted ascending
            df["date"] = pd.to_datetime(df["date"])
            df = df.sort_values("date").reset_index(drop=True)

            # Log returns
            df["LogReturn"] = np.log(df["close"] / df["close"].shift(1))
            squared = df["LogReturn"].dropna().pow(2)
            if squared.empty or len(squared) < 5:
                logger.warning(f"VOLATILITY: Not enough returns for {stock_key} (n={len(squared)}). Skipping.")
                continue

            # Compute EWMA variance series
            try:
                ewma_var_series = compute_ewma_variance(squared, lam)
            except Exception:
                logger.exception(f"VOLATILITY: EWMA computation failed for {stock_key}. Skipping.")
                continue

            last_var = ewma_var_series.iloc[-1] if not ewma_var_series.empty else None
            if last_var is None or pd.isna(last_var) or last_var < 0:
                logger.warning(f"VOLATILITY: Invalid EWMA var for {stock_key}. Skipping.")
                continue

            daily_sigma = float(math.sqrt(float(last_var)))  # decimal
            annual_sigma = daily_sigma * math.sqrt(252)

            # Format percentage strings (two decimals)
            daily_pct = round(daily_sigma * 100, 4)
            annual_pct = round(annual_sigma * 100, 4)

            vol_daily[stock_key] = str(daily_pct)
            vol_annual[stock_key] = str(annual_pct)

            # VaR margin (scale sigma by sqrt(mpor), then z, then convert to percent via exp)
            scaled_sigma = daily_sigma * sqrt_mpor
            var_margin_pct = 100.0 * (math.exp(z * scaled_sigma) - 1.0)
            var_margin_pct_rounded = round(var_margin_pct, 4)
            var_margins[stock_key] = str(var_margin_pct_rounded)  # string to store in Redis hash

            # metadata for traceability
            metadata = {
                "computed_at": datetime.now(IST).isoformat(),
                "lambda": lam,
                "lookback_days": lookback,
                "mpor_days": mpor,
                "z": z,
                "n_returns": int(len(squared)),
                "daily_sigma": daily_sigma,
                "annual_sigma": annual_sigma,
                "scaled_sigma": scaled_sigma,
                "var_margin_pct": var_margin_pct_rounded,
            }
            metadata_map[stock_key] = json.dumps(metadata)

            logger.info(f"VOLATILITY: {stock_key} daily={daily_pct}% annual={annual_pct}% var_margin={var_margin_pct_rounded}% (n={len(squared)})")

            # friendly rate-limit
            time.sleep(rate_delay)

        # Store into Redis (batch writes)
        if vol_daily:
            try:
                redis_client.hset(REDIS_KEY_DAILY_VOL, mapping=vol_daily)
                redis_client.hset(REDIS_KEY_ANNUAL_VOL, mapping=vol_annual)
                redis_client.hset(REDIS_KEY_METADATA, mapping=metadata_map)
                self.stdout.write(self.style.SUCCESS(f"Stored volatilities for {len(vol_daily)} stocks in Redis ({REDIS_KEY_DAILY_VOL}/{REDIS_KEY_ANNUAL_VOL})."))
            except Exception:
                logger.exception("Failed to write volatilities to Redis.")
                self.stderr.write("Failed to write volatilities to Redis.")
        else:
            self.stdout.write("No volatilities computed.")

        if save_margins and var_margins:
            try:
                redis_client.hset(REDIS_KEY_VAR_MARGINS, mapping=var_margins)
                self.stdout.write(self.style.SUCCESS(f"Stored VaR margins for {len(var_margins)} stocks in Redis ({REDIS_KEY_VAR_MARGINS})."))
            except Exception:
                logger.exception("Failed to write var margins to Redis.")
                self.stderr.write("Failed to write var margins to Redis.")
        elif save_margins:
            self.stdout.write("No VaR margins computed to store.")
