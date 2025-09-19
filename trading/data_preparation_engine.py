import logging
import threading
import time
import json
import pytz
import pandas as pd
from datetime import datetime, date, time as dt_time, timedelta
from django.conf import settings
from trading.models import CandleStick, Account
from trading.utils import get_redis_connection, get_kite
from kiteconnect.exceptions import KiteException
from django.db import IntegrityError, transaction
import redis
from tenacity import retry, stop_after_attempt, wait_exponential

# --- Logger and Redis Client ---
dp_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

class CandleDataEngine:
    """
    A singleton engine that prepares and manages 3-min and 5-min candle data and EMAs for all stocks.
    It uses a hybrid model: in-memory pandas DataFrames for speed, and a Django database model for persistence and recovery.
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

            self.utc = pytz.timezone('UTC')
            self.ist = pytz.timezone('Asia/Kolkata')
            self.stock_map = settings.STOCK_INDEX_MAPPING
            self.instrument_map = {}
            self.candles_3min = {}
            self.candles_5min = {}
            self.emas = {}
            self.is_running = True
            self.initialized = False
            self.last_ohlc_timestamp = None

    def initialize_engine(self):
        """Main initialization routine."""
        dp_logger.info("DATA_ENGINE: Starting initialization...")
        if not self.kite:
            dp_logger.error("DATA_ENGINE: Kite client not available. Initialization failed.")
            return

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
            dp_logger.info("DATA_ENGINE: Fetching all instruments from Kite...")
            nse_instruments = self.kite.instruments("NSE")
            nfo_instruments = self.kite.instruments("NFO")
            all_instruments = nse_instruments + nfo_instruments

            # --- FIX: Map all relevant stocks, not just cash stocks ---
            all_relevant_symbols = set(settings.STOCK_INDEX_MAPPING.keys()) | set(settings.INDEX_SYMBOLS) | set(settings.SIMULATION_FNO_STOCKS)
            
            for inst in all_instruments:
                if inst['tradingsymbol'] in all_relevant_symbols:
                    self.instrument_map[inst['tradingsymbol']] = inst['instrument_token']
            
            dp_logger.info(f"DATA_ENGINE: Mapped {len(self.instrument_map)} instrument tokens for relevant symbols.")
        except Exception as e:
            dp_logger.error(f"DATA_ENGINE: Failed to fetch instrument tokens: {e}", exc_info=True)

    @transaction.atomic
    def _daily_cleanup(self):
        """Deletes old candle data, keeping only yesterday's 3 PM onwards data."""
        try:
            now = datetime.now(self.utc)
            last_trading_day_start_utc = now.date() - timedelta(days=1)
            while last_trading_day_start_utc.weekday() >= 5:
                last_trading_day_start_utc -= timedelta(days=1)
            
            cutoff_time_utc = self.utc.localize(datetime.combine(last_trading_day_start_utc, dt_time(9, 0)))
            
            deleted_count, _ = CandleStick.objects.filter(timestamp__lt=cutoff_time_utc).delete()
            if deleted_count > 0:
                dp_logger.info(f"DATA_ENGINE: Cleaned up {deleted_count} old candle records from the database.")
        except Exception as e:
            dp_logger.error(f"DATA_ENGINE: Error during daily cleanup: {e}", exc_info=True)

    def _load_candles_from_db(self):
        """Loads recent candle data from the database into in-memory pandas DataFrames."""
        try:
            recent_candles = CandleStick.objects.all().order_by('timestamp')
            if not recent_candles.exists():
                dp_logger.info("DATA_ENGINE: No candles found in database to load.")
                return

            df = pd.DataFrame.from_records(recent_candles.values())
            df['timestamp'] = pd.to_datetime(df['timestamp']).dt.tz_localize(self.utc).dt.tz_convert(self.utc)
            
            self.last_ohlc_timestamp = df['timestamp'].max() if not df.empty else None

            for symbol in df['symbol'].unique():
                symbol_df_3min = df[(df['symbol'] == symbol) & (df['timeframe'] == 3)].copy()
                if not symbol_df_3min.empty:
                    self.candles_3min[symbol] = symbol_df_3min.rename(columns={'timestamp': 'date'}).reset_index(drop=True)
                    self._calculate_ema(symbol, 3)

                symbol_df_5min = df[(df['symbol'] == symbol) & (df['timeframe'] == 5)].copy()
                if not symbol_df_5min.empty:
                    self.candles_5min[symbol] = symbol_df_5min.rename(columns={'timestamp': 'date'}).reset_index(drop=True)
                    self._calculate_ema(symbol, 5)

            dp_logger.info(f"DATA_ENGINE: Successfully loaded candle data for {len(self.candles_5min)} symbols from database.")
        except Exception as e:
            dp_logger.error(f"DATA_ENGINE: Error loading candles from DB: {e}", exc_info=True)

    def fetch_historical_candles(self):
        """Fetches previous day's closing candles and saves them to the DB."""
        if not self.instrument_map:
            dp_logger.warning("DATA_ENGINE: Instrument map not ready, skipping historical fetch.")
            return
        
        dp_logger.info("DATA_ENGINE: Fetching historical data to seed candles.")
        today = date.today()
        prev_day = today - timedelta(days=1)
        while prev_day.weekday() >= 5:
            prev_day -= timedelta(days=1)

        from_time = self.ist.localize(datetime.combine(prev_day, dt_time(15, 0)))
        to_time = self.ist.localize(datetime.combine(prev_day, dt_time(15, 30)))
        
        from_time_utc = from_time.astimezone(self.utc)
        to_time_utc = to_time.astimezone(self.utc)

        for symbol, token in self.instrument_map.items():
            try:
                hist_5min = self.kite.historical_data(token, from_time_utc, to_time_utc, "5minute")
                if hist_5min:
                    dp_logger.info(f"DATA_ENGINE: Found {len(hist_5min)} 5-min historical candles for {symbol}. Saving to DB.")
                    for candle in hist_5min:
                        try:
                            timestamp_utc = candle['date']
                            CandleStick.objects.create(
                                symbol=symbol, timeframe=5, timestamp=timestamp_utc,
                                open=candle['open'], high=candle['high'], low=candle['low'], close=candle['close']
                            )
                        except IntegrityError:
                            dp_logger.warning(f"DATA_ENGINE: Duplicate candle entry for {symbol} at {timestamp_utc}. Skipping.")
                            continue
                
                hist_3min = self.kite.historical_data(token, from_time_utc, to_time_utc, "3minute")
                if hist_3min:
                    dp_logger.info(f"DATA_ENGINE: Found {len(hist_3min)} 3-min historical candles for {symbol}. Saving to DB.")
                    for candle in hist_3min:
                        try:
                            timestamp_utc = candle['date']
                            CandleStick.objects.create(
                                symbol=symbol, timeframe=3, timestamp=timestamp_utc,
                                open=candle['open'], high=candle['high'], low=candle['low'], close=candle['close']
                            )
                        except IntegrityError:
                            dp_logger.warning(f"DATA_ENGINE: Duplicate candle entry for {symbol} at {timestamp_utc}. Skipping.")
                            continue
            except KiteException as e:
                dp_logger.error(f"DATA_ENGINE: Kite API error fetching historical data for {symbol}: {e}")
            except Exception as e:
                dp_logger.error(f"DATA_ENGINE: Unhandled error fetching historical data for {symbol}: {e}", exc_info=True)
        
        dp_logger.info("DATA_ENGINE: Finished fetching and saving historical data. Reloading candles from DB.")
        self._load_candles_from_db()

    def update_candles(self, live_ohlc_data):
        """Updates the appropriate candle with a new tick and saves new candles to the DB."""
        for symbol, data in live_ohlc_data.items():
            try:
                timestamp_str = data.get('timestamp')
                if not timestamp_str:
                    continue
                
                timestamp = datetime.fromisoformat(timestamp_str).astimezone(self.utc)
                
                if self.last_ohlc_timestamp and timestamp <= self.last_ohlc_timestamp:
                    continue
                
                if symbol not in self.stock_map and symbol not in settings.SIMULATION_FNO_STOCKS:
                    continue

                ltp = data.get('ltp', None)
                if ltp is None:
                    continue

                self._update_single_timeframe(self.candles_3min, symbol, ltp, timestamp, 3)
                self._update_single_timeframe(self.candles_5min, symbol, ltp, timestamp, 5)
                
                self.last_ohlc_timestamp = timestamp
                
            except Exception as e:
                dp_logger.error(f"DATA_ENGINE: Error in update_candles for {symbol}: {e}", exc_info=True)

    def _update_single_timeframe(self, candle_dict, symbol, ltp, timestamp, interval_minutes):
        """Helper to update a candle and save it to the DB when it's newly formed or updated."""
        minute_bar = timestamp.minute - (timestamp.minute % interval_minutes)
        candle_time_utc = timestamp.replace(minute=minute_bar, second=0, microsecond=0)

        try:
            # Check if a candle already exists for this timeframe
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
                dp_logger.debug(f"DATA_ENGINE: Created new {interval_minutes}-min candle for {symbol} at {candle_time_utc}.")
                # Append to the in-memory DataFrame
                new_candle_data = {'date': candle_time_utc, 'open': ltp, 'high': ltp, 'low': ltp, 'close': ltp}
                new_candle = pd.DataFrame([new_candle_data])
                
                if symbol in candle_dict:
                    candle_dict[symbol] = pd.concat([candle_dict[symbol], new_candle], ignore_index=True)
                else:
                    candle_dict[symbol] = new_candle
                
                self._calculate_ema(symbol, interval_minutes)
            else:
                is_updated = False
                if ltp > candle_obj.high:
                    candle_obj.high = ltp
                    is_updated = True
                if ltp < candle_obj.low:
                    candle_obj.low = ltp
                    is_updated = True
                
                if ltp != candle_obj.close:
                    candle_obj.close = ltp
                    is_updated = True

                if is_updated:
                    dp_logger.debug(f"DATA_ENGINE: Updated existing {interval_minutes}-min candle for {symbol} at {candle_time_utc}.")
                    candle_obj.save(update_fields=['high', 'low', 'close'])
                    
                    last_idx = candle_dict[symbol].index[-1]
                    candle_dict[symbol].loc[last_idx, 'high'] = candle_obj.high
                    candle_dict[symbol].loc[last_idx, 'low'] = candle_obj.low
                    candle_dict[symbol].loc[last_idx, 'close'] = candle_obj.close
                    self._calculate_ema(symbol, interval_minutes)
        except Exception as e:
            dp_logger.warning(f"DATA_ENGINE: Could not create/update candle in DB for {symbol} at {candle_time_utc}: {e}")

    def _calculate_ema(self, symbol, timeframe):
        """Calculates and stores the 5-period EMA for a given stock and timeframe."""
        candles = self.get_candles(symbol, timeframe)
        if candles is not None and len(candles) >= 5:
            ema_key = f"{symbol}_{timeframe}"
            self.emas[ema_key] = candles['close'].ewm(span=5, adjust=False).mean()
            dp_logger.debug(f"DATA_ENGINE: Calculated EMA for {symbol} ({timeframe}min). Latest EMA: {self.emas[ema_key].iloc[-1]:.2f}")

    def get_candles(self, symbol, timeframe):
        """Returns the candle data for a specific stock and timeframe."""
        if timeframe == 3:
            return self.candles_3min.get(symbol)
        elif timeframe == 5:
            return self.candles_5min.get(symbol)
        return None

    def get_ema(self, symbol, timeframe):
        """Returns the latest EMA value for a specific stock and timeframe."""
        ema_key = f"{symbol}_{timeframe}"
        if ema_key in self.emas and not self.emas[ema_key].empty:
            return self.emas[ema_key].iloc[-1]
        return None

    def run(self):
        """The main loop for the data preparation engine."""
        dp_logger.info("DATA_ENGINE: Starting main run loop...")
        self.initialize_engine()
        
        while self.is_running:
            try:
                live_ohlc_data_raw = redis_client.get('live_ohlc_data')
                if live_ohlc_data_raw:
                    live_ohlc_data = json.loads(live_ohlc_data_raw)
                    self.update_candles(live_ohlc_data)
                
            except redis.exceptions.ConnectionError as e:
                dp_logger.error(f"DATA_ENGINE: Redis connection lost: {e}. Reconnecting in 5s...")
                time.sleep(5)
            except Exception as e:
                dp_logger.error(f"DATA_ENGINE: Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(10)
            
            time.sleep(1) # Poll for new data every second
        
        dp_logger.info("DATA_ENGINE: Stopped.")
