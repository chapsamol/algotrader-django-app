# # # # from django.core.management.base import BaseCommand
# # # # from trading.websockets import compute_and_store_daily_volatilities  # Adjust import path if needed

# # # # class Command(BaseCommand):
# # # #     help = 'Compute and store daily volatilities for stocks in Redis'

# # # #     def handle(self, *args, **options):
# # # #         self.stdout.write('Starting volatility computation...')
# # # #         compute_and_store_daily_volatilities()
# # # #         self.stdout.write(self.style.SUCCESS('Volatility computation complete. Check Redis with HGETALL daily_volatilities'))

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
#         default_from_date = today - timedelta(days=180)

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
import json
import re
import time
import difflib
import logging
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytz

from django.core.management.base import BaseCommand
from django.conf import settings
from django.db import transaction

# Adjust these imports to match your project utilities
from trading.models import Account
from trading.websockets import safe_int
logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")
from trading.utils import get_kite, get_redis_connection, is_market_open

redis_client = get_redis_connection()

def normalize_symbol_for_lookup(s):
    """Uppercase, strip, remove spaces/dots/underscores/dashes for looser matching."""
    if not s:
        return ""
    s = str(s).upper().strip()
    s = re.sub(r'[\s\._]+', '', s)  # remove spaces, dots, underscores
    s = s.replace('-', '')  # remove dashes
    return s


def build_tokens_by_symbol(instrument_map):
    """
    Build two mappings:
      - tokens_by_symbol_raw: {'RELIANCE': token, ...}
      - norm_to_symbol: {'RELIANCE': 'RELIANCE', 'BAJAJFINANCE': 'BAJFINANCE', ...}
    Only includes NSE EQ instruments.
    """
    tokens_by_symbol_raw = {}
    norm_to_symbol = {}

    for token_str, info in instrument_map.items():
        sym = (info.get('symbol') or "").upper().strip()
        exch = info.get('exchange')
        itype = info.get('instrument_type')
        if exch == 'NSE' and itype == 'EQ' and sym:
            token = safe_int(token_str)
            tokens_by_symbol_raw[sym] = token
            norm = normalize_symbol_for_lookup(sym)
            if norm and norm not in norm_to_symbol:
                norm_to_symbol[norm] = sym

    return tokens_by_symbol_raw, norm_to_symbol


def find_token_for_stock(stock, tokens_by_symbol_raw, norm_to_symbol,
                         instrument_map, alias_hash='instrument_aliases',
                         suggestion_hash='instrument_alias_suggestions'):
    """
    Try (in order):
      - Redis alias (instrument_aliases hash) -> exact instrument symbol
      - exact symbol lookup
      - normalized lookup
      - substring contains / startswith
      - fuzzy close matches (difflib)
    If a very confident fuzzy match (ratio >= 0.90) is found, it will be auto-saved into alias_hash.
    If a moderate match (0.75 <= ratio < 0.90) is found, it will be written into suggestion_hash for review.
    Returns: token (int) or None
    """
    r = redis_client
    stock_key = str(stock).strip().upper()
    # 1) alias map in Redis (human-managed overrides)
    try:
        alias_sym = r.hget(alias_hash, stock_key)
    except Exception:
        alias_sym = None

    if alias_sym:
        alias_sym = alias_sym.decode() if isinstance(alias_sym, bytes) else alias_sym
        token = tokens_by_symbol_raw.get(alias_sym)
        if token:
            logger.debug(f"ALIAS: {stock_key} -> {alias_sym} (via {alias_hash})")
            return token
        # alias exists but not in current instrument_map; continue to other lookups

    # 2) direct exact lookup
    if stock_key in tokens_by_symbol_raw:
        return tokens_by_symbol_raw[stock_key]

    # 3) normalized lookup
    stock_norm = normalize_symbol_for_lookup(stock_key)
    mapped_sym = norm_to_symbol.get(stock_norm)
    if mapped_sym:
        return tokens_by_symbol_raw.get(mapped_sym)

    # 4) substring contains / startswith - prefer exact substring hits in instrument_map keys
    candidates = [sym for sym in tokens_by_symbol_raw.keys() if stock_key in sym or sym in stock_key]
    if candidates:
        # choose best candidate (shortest symbol or startswith)
        candidates_sorted = sorted(candidates, key=lambda x: (0 if x.startswith(stock_key) else 1, len(x)))
        best = candidates_sorted[0]
        return tokens_by_symbol_raw.get(best)

    # 5) fuzzy matching via difflib.get_close_matches
    symbols = list(tokens_by_symbol_raw.keys())
    close = difflib.get_close_matches(stock_key, symbols, n=3, cutoff=0.6)
    if not close:
        logger.warning(f"VOLATILITY: No NSE EQ instrument found for {stock_key}. No fuzzy matches.")
        return None

    # compute best ratio
    best = None
    best_ratio = 0.0
    for c in close:
        ratio = difflib.SequenceMatcher(None, stock_key, c).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best = c

    logger.info(f"VOLATILITY: Fuzzy best match for {stock_key} -> {best} (ratio={best_ratio:.2f})")

    # auto-accept very confident matches, suggest moderate ones
    if best_ratio >= 0.90:
        try:
            redis_client.hset(alias_hash, stock_key, best)
            logger.info(f"VOLATILITY: Auto-saved alias {stock_key} -> {best} in Redis '{alias_hash}'")
        except Exception:
            logger.exception("Could not write alias to Redis; continuing without persisting alias.")
        return tokens_by_symbol_raw.get(best)
    else:
        # store suggestion for manual review
        suggestion = {"suggested_symbol": best, "ratio": round(best_ratio, 3)}
        try:
            redis_client.hset(suggestion_hash, stock_key, json.dumps(suggestion))
            logger.info(f"VOLATILITY: Wrote suggestion for {stock_key} -> {best} (ratio={best_ratio:.2f}) into '{suggestion_hash}'")
        except Exception:
            logger.exception("Failed to write suggestion to Redis.")
        return tokens_by_symbol_raw.get(best)  # still return candidate token (might be useful)
        

class Command(BaseCommand):
    help = 'Compute and store daily volatilities for stocks in Redis (NSE-aligned: 6-month EWMA w/ calendar annual)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--calendar_annual',
            action='store_true',
            help='Use √365 for annualization (NSE display match); default √252 (trading days)',
        )

    def handle(self, *args, **options):
        self.stdout.write('Starting NSE-aligned volatility computation...')

        if not redis_client:
            logger.error("VOLATILITY: Redis client unavailable. Exiting.")
            self.stderr.write("Redis unavailable.")
            return

        # Load instrument_map
        instrument_map_json = redis_client.get('instrument_map')
        if not instrument_map_json:
            logger.error("VOLATILITY: instrument_map not found in Redis. Run cache_instruments_for_day() first.")
            self.stderr.write("instrument_map not found in Redis. Run cache_instruments_for_day() first.")
            return

        try:
            instrument_map = json.loads(instrument_map_json)
        except Exception as e:
            logger.exception("Failed to parse instrument_map JSON from Redis.")
            self.stderr.write("Failed to parse instrument_map from Redis.")
            return

        # Build token indices once
        tokens_by_symbol_raw, norm_to_symbol = build_tokens_by_symbol(instrument_map)

        # stocks list
        stocks = list(settings.STOCK_INDEX_MAPPING.keys())
        self.stdout.write(f"Computing NSE-aligned vol for {len(stocks)} stocks...")

        # Kite master account
        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account:
            logger.error("VOLATILITY: No master account found. Exiting.")
            self.stderr.write("No master account found.")
            return
        kite = get_kite(master_account)

        vol_daily = {}
        vol_annual = {}
        today = datetime.now(IST).date()
        # NSE-aligned lookback: ~182 calendar days for ~125 trading days
        default_from_date = today - timedelta(days=182)

        # NSE params: lambda=0.94 (alpha=0.06), log returns on adjusted closes
        lam = 0.94
        alpha = 1 - lam
        # NSE min data: ~80% of 6-month trading days (~100 obs)
        MIN_OBS = 100
        # Annualization: NSE display uses calendar days
        use_calendar_annual = options.get('calendar_annual', True)
        annual_factor = np.sqrt(365) if use_calendar_annual else np.sqrt(252)
        annual_label = "calendar" if use_calendar_annual else "trading"

        for stock in stocks:
            stock_key = str(stock).strip().upper()
            token = find_token_for_stock(stock_key, tokens_by_symbol_raw, norm_to_symbol, instrument_map)

            if not token:
                logger.warning(f"VOLATILITY: Skipping {stock_key} — no token found.")
                continue

            # fetch historical data with simple retry/backoff
            hist_data = None
            for attempt in range(1, 3):
                try:
                    hist_data = kite.historical_data(
                        instrument_token=token,
                        from_date=default_from_date,
                        to_date=today,
                        interval='day'
                    )
                    break
                except Exception as e:
                    logger.warning(f"VOLATILITY: historical_data error for {stock_key} (attempt {attempt}): {e}")
                    time.sleep(0.5 * attempt)
            if not hist_data:
                logger.error(f"VOLATILITY: No historical_data returned for {stock_key}. Skipping.")
                continue

            df = pd.DataFrame(hist_data)
            if df.empty:
                logger.warning(f"VOLATILITY: Empty historical DataFrame for {stock_key}. Skipping.")
                continue

            # NSE: Use adjusted closes (Kite provides adjusted data)
            df['date'] = pd.to_datetime(df['date'])
            df = df.sort_values('date').reset_index(drop=True)
            
            # NSE-aligned: Log returns on closes (zero-mean for vol est)
            df['LogReturn'] = np.log(df['close'] / df['close'].shift(1))
            squared = df['LogReturn'].dropna().pow(2)
            
            # NSE min data check
            if len(squared) < MIN_OBS:
                logger.warning(f"VOLATILITY: Insufficient data for {stock_key} (n={len(squared)} < {MIN_OBS}). Skipping.")
                continue

            if squared.empty:
                logger.warning(f"VOLATILITY: Not enough price points for returns for {stock_key}.")
                continue

            ewma_var = squared.ewm(alpha=alpha, adjust=False).mean()
            last_var = ewma_var.iloc[-1] if not ewma_var.empty else None
            if last_var is None or pd.isna(last_var) or last_var < 0:
                logger.warning(f"VOLATILITY: Invalid EWMA var for {stock_key}.")
                continue

            daily_vol = float(np.sqrt(last_var))  # decimal
            daily_pct = round(daily_vol * 100, 2)
            # NSE annual display: √365 (calendar)
            annual_pct = round(daily_vol * annual_factor * 100, 2)

            vol_daily[stock_key] = daily_pct
            vol_annual[stock_key] = annual_pct
            logger.info(f"VOLATILITY: {stock_key} daily={daily_pct}% annual({annual_label})={annual_pct}% (n={len(squared)})")

            # Data diff warning (e.g., if >20% off known NSE, manual check)
            if daily_pct > 3.0 or daily_pct < 0.5:  # Threshold for HUDCO-like stocks
                logger.warning(f"VOLATILITY: Potential data diff for {stock_key} (daily={daily_pct}%). Verify vs NSE CSV.")

            # rate-limit breathing room
            time.sleep(0.15)

        # Batch store in Redis
        if vol_daily:
            try:
                redis_client.hset('daily_volatilities', mapping=vol_daily)
                redis_client.hset('annual_volatilities', mapping=vol_annual)
                ann_type = "calendar" if use_calendar_annual else "trading"
                self.stdout.write(self.style.SUCCESS(f"Stored NSE-aligned volatilities ({ann_type} annual) for {len(vol_daily)} stocks in Redis."))
            except Exception:
                logger.exception("Failed to write volatilities to Redis.")
                self.stderr.write("Failed to write volatilities to Redis.")
        else:
            self.stdout.write("No volatilities computed.")