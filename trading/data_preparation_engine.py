# data_prepration_engine.py
import logging
import threading
import time
import json
import pytz
import pandas as pd
from datetime import datetime, date, time as dt_time, timedelta, timezone
from django.conf import settings
from trading.models import CandleStick, Account
from trading.utils import get_redis_connection, get_kite
from kiteconnect.exceptions import KiteException
from django.db import IntegrityError, transaction
import redis

# --- Logger and Redis Client ---
dp_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()


def _parse_to_utc_datetime(ts):
    """
    Parse ts -> timezone-aware datetime (UTC).
    Accepts:
      - datetime (naive or aware)
      - int/float (epoch seconds or epoch milliseconds)
      - ISO string e.g. '2025-09-18T03:46:00+00:00' or '2025-09-18 09:16:00'
    Returns datetime (tz=UTC) or None if unparseable.
    """
    if ts is None:
        return None

    # datetime objects
    if isinstance(ts, datetime):
        dt = ts
        if dt.tzinfo is None:
            # assume naive timestamps are UTC (change this if your source provides IST naive)
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    # numeric epoch
    if isinstance(ts, (int, float)):
        try:
            # heuristics: ms if > 1e12
            if abs(ts) > 1e12:
                return datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc)
            else:
                return datetime.fromtimestamp(ts, tz=timezone.utc)
        except Exception:
            return None

    # string
    if isinstance(ts, str):
        # try ISO parse first
        try:
            dt = datetime.fromisoformat(ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            # fallback to pandas (robust)
            try:
                pdt = pd.to_datetime(ts, utc=True)
                if pdt is pd.NaT:
                    return None
                return pdt.to_pydatetime().astimezone(timezone.utc)
            except Exception:
                # optional: dateutil parser if available (very permissive)
                try:
                    from dateutil import parser as _parser  # noqa: F401
                    dt = _parser.parse(ts)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    return dt.astimezone(timezone.utc)
                except Exception:
                    return None
    return None


class CandleDataEngine:
    """
    Singleton engine that prepares and manages 3-min and 5-min candle data and EMAs for all stocks.
    Uses in-memory pandas DataFrames for speed, and a Django DB model for persistence and recovery.
    """
    _instance = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            with cls._lock:
                if not cls._instance:
                    cls._instance = super(CandleDataEngine, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        with self._lock:
            if hasattr(self, '_initialized'):
                return
            self._initialized = True

            master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
            self.kite = get_kite(master_account) if master_account else None

            # Use datetime.timezone.utc for comparisons; also keep pytz IST reference for local conversions
            self.utc = timezone.utc
            self.ist = pytz.timezone('Asia/Kolkata')
            self.stock_map = settings.STOCK_INDEX_MAPPING
            self.instrument_map = {}
            self.candles_3min = {}  # symbol -> DataFrame (columns: date [tz-aware UTC], open, high, low, close)
            self.candles_5min = {}
            self.emas = {}
            self.is_running = True
            self.initialized = False
            self.last_ohlc_timestamp = None  # keep as tz-aware datetime (UTC) or pandas.Timestamp

    def initialize_engine(self):
        """Main initialization routine."""
        if not self.kite:
            dp_logger.error("DATA_ENGINE: Kite client not available. Initialization failed.")
            return

        dp_logger.info("DATA_ENGINE: Starting initialization...")
        self.fetch_instrument_tokens()
        self._daily_cleanup()
        self._load_candles_from_db()

        if not self.candles_3min and not self.candles_5min:
            dp_logger.info("DATA_ENGINE: No recent candles in DB, fetching historical data...")
            self.fetch_historical_candles()

        self.initialized = True
        dp_logger.info("DATA_ENGINE: Initialization complete.")

    def fetch_instrument_tokens(self):
        """Fetches and maps instrument tokens for relevant stocks."""
        try:
            instruments = self.kite.instruments("NSE")
            count = 0
            for inst in instruments:
                if inst['tradingsymbol'] in self.stock_map:
                    self.instrument_map[inst['tradingsymbol']] = inst['instrument_token']
                    count += 1
            dp_logger.info(f"DATA_ENGINE: Mapped {count} instrument tokens.")
        except Exception as e:
            dp_logger.error(f"DATA_ENGINE: Failed to fetch instrument tokens: {e}", exc_info=True)

    @transaction.atomic
    def _daily_cleanup(self):
        """
        Deletes old candle data, keeping only previous day's 3 PM onwards data (computed in IST then converted to UTC).
        """
        try:
            # Determine previous trading day in IST (skip weekends)
            today_ist = datetime.now(self.ist).date()
            prev_day = today_ist - timedelta(days=1)
            while prev_day.weekday() >= 5:  # Saturday=5, Sunday=6
                prev_day -= timedelta(days=1)

            # cutoff: previous trading day's 15:00 IST
            prev_day_3pm_ist = self.ist.localize(datetime.combine(prev_day, dt_time(15, 0)))
            cutoff_time_utc = prev_day_3pm_ist.astimezone(self.utc)

            deleted_count, _ = CandleStick.objects.filter(timestamp__lt=cutoff_time_utc).delete()
            if deleted_count > 0:
                dp_logger.info(f"DATA_ENGINE: Cleaned up {deleted_count} old candle records from the database (cutoff {cutoff_time_utc.isoformat()}).")
        except Exception as e:
            dp_logger.error(f"DATA_ENGINE: Error during daily cleanup: {e}", exc_info=True)

    def _load_candles_from_db(self):
        """Loads recent candle data from the database into in-memory pandas DataFrames (UTC tz-aware)."""
        try:
            recent_candles = CandleStick.objects.all().order_by('timestamp')
            if not recent_candles.exists():
                dp_logger.info("DATA_ENGINE: No candles found in database to load.")
                return

            df = pd.DataFrame.from_records(recent_candles.values())
            if df.empty or 'timestamp' not in df.columns:
                dp_logger.info("DATA_ENGINE: Candle query returned no usable timestamp data.")
                return

            # Parse timestamps into timezone-aware UTC datetimes (pandas.Timestamp with tzinfo)
            df['timestamp'] = pd.to_datetime(df['timestamp'], utc=True)

            # Track latest timestamp (keep as pandas.Timestamp)
            self.last_ohlc_timestamp = df['timestamp'].max() if not df.empty else None

            for symbol in df['symbol'].unique():
                # 3-minute candles
                symbol_df_3min = df[(df['symbol'] == symbol) & (df['timeframe'] == 3)].copy()
                if not symbol_df_3min.empty:
                    symbol_df_3min = symbol_df_3min.rename(columns={'timestamp': 'date'}).reset_index(drop=True)
                    symbol_df_3min['date'] = pd.to_datetime(symbol_df_3min['date'], utc=True)
                    # Keep only needed columns in a consistent order
                    self.candles_3min[symbol] = symbol_df_3min[['date', 'open', 'high', 'low', 'close']].copy()
                    self._calculate_ema(symbol, 3)

                # 5-minute candles
                symbol_df_5min = df[(df['symbol'] == symbol) & (df['timeframe'] == 5)].copy()
                if not symbol_df_5min.empty:
                    symbol_df_5min = symbol_df_5min.rename(columns={'timestamp': 'date'}).reset_index(drop=True)
                    symbol_df_5min['date'] = pd.to_datetime(symbol_df_5min['date'], utc=True)
                    self.candles_5min[symbol] = symbol_df_5min[['date', 'open', 'high', 'low', 'close']].copy()
                    self._calculate_ema(symbol, 5)

            dp_logger.info(f"DATA_ENGINE: Successfully loaded candle data for {len(self.candles_5min)} symbols from database. Last timestamp={self.last_ohlc_timestamp}")
        except Exception as e:
            dp_logger.error(f"DATA_ENGINE: Error loading candles from DB: {e}", exc_info=True)

    def fetch_historical_candles(self):
        """
        Fetches previous day's candles (09:15 IST -> 15:30 IST) for 3min and 5min and saves them to DB.
        """
        if not self.instrument_map:
            dp_logger.warning("DATA_ENGINE: Instrument map not ready, skipping historical fetch.")
            return

        # Determine previous trading day (IST)
        today_ist = datetime.now(self.ist).date()
        prev_day = today_ist - timedelta(days=1)
        while prev_day.weekday() >= 5:
            prev_day -= timedelta(days=1)

        from_time_ist = self.ist.localize(datetime.combine(prev_day, dt_time(9, 15)))
        to_time_ist = self.ist.localize(datetime.combine(prev_day, dt_time(15, 30)))

        # Convert to UTC for the Kite API (Kite expects timezone-aware datetimes)
        from_time_utc = from_time_ist.astimezone(self.utc)
        to_time_utc = to_time_ist.astimezone(self.utc)

        dp_logger.info(f"DATA_ENGINE: Fetching historical candles for {prev_day.isoformat()} from {from_time_utc.isoformat()} to {to_time_utc.isoformat()} UTC")

        for symbol, token in self.instrument_map.items():
            try:
                # 5-minute
                try:
                    hist_5min = self.kite.historical_data(token, from_time_utc, to_time_utc, "5minute")
                except Exception as e:
                    dp_logger.warning(f"DATA_ENGINE: historical_data 5min failed for {symbol} token={token}: {e}")
                    hist_5min = None

                if hist_5min:
                    for candle in hist_5min:
                        try:
                            timestamp_utc = candle.get('date')
                            ts_parsed = _parse_to_utc_datetime(timestamp_utc)
                            if ts_parsed is None:
                                dp_logger.warning(f"DATA_ENGINE: unparseable timestamp for historical 5min {symbol}: {timestamp_utc}")
                                continue
                            CandleStick.objects.create(
                                symbol=symbol, timeframe=5, timestamp=ts_parsed,
                                open=candle['open'], high=candle['high'], low=candle['low'], close=candle['close']
                            )
                        except IntegrityError:
                            continue
                        except Exception as ex:
                            dp_logger.warning(f"DATA_ENGINE: failed to save historical 5min candle for {symbol}: {ex}")

                # 3-minute
                try:
                    hist_3min = self.kite.historical_data(token, from_time_utc, to_time_utc, "3minute")
                except Exception as e:
                    dp_logger.warning(f"DATA_ENGINE: historical_data 3min failed for {symbol} token={token}: {e}")
                    hist_3min = None

                if hist_3min:
                    for candle in hist_3min:
                        try:
                            timestamp_utc = candle.get('date')
                            ts_parsed = _parse_to_utc_datetime(timestamp_utc)
                            if ts_parsed is None:
                                dp_logger.warning(f"DATA_ENGINE: unparseable timestamp for historical 3min {symbol}: {timestamp_utc}")
                                continue
                            CandleStick.objects.create(
                                symbol=symbol, timeframe=3, timestamp=ts_parsed,
                                open=candle['open'], high=candle['high'], low=candle['low'], close=candle['close']
                            )
                        except IntegrityError:
                            continue
                        except Exception as ex:
                            dp_logger.warning(f"DATA_ENGINE: failed to save historical 3min candle for {symbol}: {ex}")
            except KiteException as ke:
                dp_logger.warning(f"DATA_ENGINE: KiteException fetching historical for {symbol}: {ke}")
            except Exception as e:
                dp_logger.warning(f"DATA_ENGINE: Unexpected error fetching historical for {symbol}: {e}", exc_info=True)

        dp_logger.info("DATA_ENGINE: Finished fetching and saving historical data.")
        # reload in-memory to sync
        self._load_candles_from_db()

    def update_candles(self, live_ohlc_data):
        """Updates the appropriate candle with a new tick and saves new candles to the DB."""
        for symbol, data in live_ohlc_data.items():
            try:
                raw_ts = data.get('timestamp')
                if not raw_ts:
                    dp_logger.debug(f"DATA_ENGINE: Skipping {symbol} update; no timestamp in live data.")
                    continue

                timestamp_dt = _parse_to_utc_datetime(raw_ts)
                if timestamp_dt is None:
                    dp_logger.warning(f"DATA_ENGINE: Could not parse timestamp for {symbol}: {raw_ts}")
                    continue

                # convert parsed timestamp to pandas.Timestamp for consistent comparison/storage
                timestamp_pd = pd.to_datetime(timestamp_dt, utc=True)

                # avoid processing old data
                if self.last_ohlc_timestamp is not None:
                    try:
                        # comparisons between pandas.Timestamp and pandas.Timestamp/datetime ok
                        if timestamp_pd <= self.last_ohlc_timestamp:
                            continue
                    except Exception:
                        # last_ohlc_timestamp might be a datetime; convert both to datetime for safe compare
                        last_dt = self.last_ohlc_timestamp.to_pydatetime() if hasattr(self.last_ohlc_timestamp, 'to_pydatetime') else self.last_ohlc_timestamp
                        if timestamp_dt <= last_dt:
                            continue

                if symbol not in self.stock_map:
                    dp_logger.debug(f"DATA_ENGINE: Symbol {symbol} not in stock_map; skipping.")
                    continue

                ltp = data.get('ltp', None)
                if ltp is None:
                    dp_logger.debug(f"DATA_ENGINE: LTP missing for {symbol}; skipping.")
                    continue

                # Update both timeframes (pass timezone-aware datetime to DB helper)
                self._update_single_timeframe(self.candles_3min, symbol, float(ltp), timestamp_dt, 3)
                self._update_single_timeframe(self.candles_5min, symbol, float(ltp), timestamp_dt, 5)

                # update last_ohlc_timestamp to latest seen (pandas.Timestamp)
                self.last_ohlc_timestamp = pd.to_datetime(timestamp_dt, utc=True)

            except Exception as e:
                dp_logger.error(f"DATA_ENGINE: Error in update_candles for {symbol}: {e}", exc_info=True)

    def _update_single_timeframe(self, candle_dict, symbol, ltp, timestamp, interval_minutes):
        """
        Helper to update a candle and save it to the DB when it's newly formed or updated.
        - timestamp is expected as datetime (tz-aware UTC)
        - in-memory DataFrame 'date' column uses pandas Timestamp tz-aware UTC
        """
        # ensure timestamp is tz-aware datetime
        ts_dt = timestamp
        if not isinstance(ts_dt, datetime):
            ts_dt = _parse_to_utc_datetime(timestamp)
            if ts_dt is None:
                dp_logger.warning(f"DATA_ENGINE: Could not parse timestamp for _update_single_timeframe: {timestamp}")
                return

        # compute the bar start time (UTC)
        minute_bar = ts_dt.minute - (ts_dt.minute % interval_minutes)
        candle_time_utc = ts_dt.replace(minute=minute_bar, second=0, microsecond=0, tzinfo=timezone.utc)

        try:
            candle_obj, created = CandleStick.objects.get_or_create(
                symbol=symbol,
                timeframe=interval_minutes,
                timestamp=candle_time_utc,
                defaults={
                    'open': ltp,
                    'high': ltp,
                    'low': ltp,
                    'close': ltp
                }
            )

            if created:
                # create in-memory row with UTC tz-aware pandas Timestamp
                new_candle_data = {'date': pd.to_datetime(candle_time_utc, utc=True), 'open': ltp, 'high': ltp, 'low': ltp, 'close': ltp}
                new_candle = pd.DataFrame([new_candle_data])

                if symbol in candle_dict:
                    # ensure consistent columns
                    candle_dict[symbol] = pd.concat([candle_dict[symbol], new_candle], ignore_index=True)
                else:
                    candle_dict[symbol] = new_candle

                self._calculate_ema(symbol, interval_minutes)
                dp_logger.debug(f"DATA_ENGINE: Created new {interval_minutes}min candle for {symbol} at {candle_time_utc.isoformat()}")
            else:
                is_updated = False
                if ltp > candle_obj.high:
                    candle_obj.high = ltp
                    is_updated = True
                if ltp < candle_obj.low:
                    candle_obj.low = ltp
                    is_updated = True

                # always update close
                candle_obj.close = ltp
                is_updated = True

                if is_updated:
                    candle_obj.save(update_fields=['high', 'low', 'close'])

                    # update in-memory last row safely
                    if symbol in candle_dict and not candle_dict[symbol].empty:
                        last_idx = candle_dict[symbol].index[-1]
                        candle_dict[symbol].loc[last_idx, 'high'] = candle_obj.high
                        candle_dict[symbol].loc[last_idx, 'low'] = candle_obj.low
                        candle_dict[symbol].loc[last_idx, 'close'] = candle_obj.close
                        dp_logger.debug(f"DATA_ENGINE: Updated {interval_minutes}min candle for {symbol} at {candle_time_utc.isoformat()}")
        except Exception as e:
            dp_logger.warning(f"DATA_ENGINE: Could not create/update candle in DB for {symbol} at {candle_time_utc}: {e}", exc_info=True)

    def _calculate_ema(self, symbol, timeframe):
        """Calculates and stores the 5-period EMA for a given stock and timeframe."""
        candles = self.get_candles(symbol, timeframe)
        if candles is not None and len(candles) >= 5:
            ema_key = f"{symbol}_{timeframe}"
            # 'close' might be float or numeric; ensure it's a Series
            try:
                self.emas[ema_key] = candles['close'].ewm(span=5, adjust=False).mean()
            except Exception as e:
                dp_logger.debug(f"DATA_ENGINE: Failed to calculate EMA for {symbol} {timeframe}: {e}")

    def get_candles(self, symbol, timeframe):
        """Returns the candle DataFrame for a specific stock and timeframe (date column tz-aware UTC)."""
        if timeframe == 3:
            return self.candles_3min.get(symbol)
        elif timeframe == 5:
            return self.candles_5min.get(symbol)
        return None

    def get_ema(self, symbol, timeframe):
        """Returns the latest EMA value for a specific stock and timeframe (or None)."""
        ema_key = f"{symbol}_{timeframe}"
        if ema_key in self.emas and not self.emas[ema_key].empty:
            return self.emas[ema_key].iloc[-1]
        return None

    def run(self):
        """Main loop for the data preparation engine."""
        dp_logger.info("DATA_ENGINE: Starting...")
        self.initialize_engine()

        while self.is_running:
            try:
                live_ohlc_data_raw = redis_client.get('live_ohlc_data')
                if live_ohlc_data_raw:
                    try:
                        live_ohlc_data = json.loads(live_ohlc_data_raw)
                    except Exception:
                        dp_logger.warning("DATA_ENGINE: live_ohlc_data JSON parse failed; skipping this cycle.")
                        live_ohlc_data = None

                    if live_ohlc_data:
                        self.update_candles(live_ohlc_data)

            except redis.exceptions.ConnectionError as e:
                dp_logger.error(f"DATA_ENGINE: Redis connection lost: {e}. Reconnecting in 5s...")
                time.sleep(5)
            except Exception as e:
                dp_logger.error(f"DATA_ENGINE: Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(10)

            time.sleep(1)  # Poll for new data every second

        dp_logger.info("DATA_ENGINE: Stopped.")
