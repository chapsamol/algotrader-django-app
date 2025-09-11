# trading/data_preparation_engine.py

import logging
import threading
import time
import json
import pytz
import pandas as pd
from datetime import datetime, date, time as dt_time, timedelta
from django.conf import settings
from trading.utils import get_redis_connection, get_kite

from trading.models import CandleStick, Account
from trading.utils import get_redis_connection, get_kite
from kiteconnect.exceptions import KiteException
from django.db import IntegrityError
import redis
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

    def __init__(self, kite=None):
        # --- FIX: Thread-safe initialization ---
        with self._lock:
            if hasattr(self, '_initialized'):
                return
            self._initialized = True
            
            # This ensures that even if a kite object isn't passed on subsequent calls,
            # the original one is used.
            if kite:
                self.kite = kite
            elif not hasattr(self, 'kite'):
                # Fallback to get a kite instance if not provided on first init
                master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
                self.kite = get_kite(master_account) if master_account else None

            self.ist = pytz.timezone('Asia/Kolkata')
            self.stock_map = settings.STOCK_INDEX_MAPPING
            self.instrument_map = {}
            self.candles_3min = {}
            self.candles_5min = {}
            self.emas = {}
            self.is_running = True
            self.initialized = False
            self.last_update_time = 0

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
            for inst in instruments:
                if inst['tradingsymbol'] in self.stock_map:
                    self.instrument_map[inst['tradingsymbol']] = inst['instrument_token']
            dp_logger.info(f"DATA_ENGINE: Mapped {len(self.instrument_map)} instrument tokens.")
        except Exception as e:
            dp_logger.error(f"DATA_ENGINE: Failed to fetch instrument tokens: {e}")


    def _daily_cleanup(self):
        """Deletes old candle data, keeping only yesterday's 3 PM onwards data."""
        try:
            today = datetime.now(self.ist).date()
            prev_day = today - timedelta(days=1)
            while prev_day.weekday() >= 5: # Find the last trading day
                prev_day -= timedelta(days=1)
            
            cutoff_time = self.ist.localize(datetime.combine(prev_day, dt_time(15, 0)))
            
            deleted_count, _ = CandleStick.objects.filter(timestamp__lt=cutoff_time).delete()
            if deleted_count > 0:
                dp_logger.info(f"DATA_ENGINE: Cleaned up {deleted_count} old candle records from the database.")
        except Exception as e:
            dp_logger.error(f"DATA_ENGINE: Error during daily cleanup: {e}")

    def _load_candles_from_db(self):
        """Loads recent candle data from the database into in-memory pandas DataFrames."""
        try:
            recent_candles = CandleStick.objects.all().order_by('timestamp')
            if not recent_candles.exists():
                dp_logger.info("DATA_ENGINE: No candles found in database to load.")
                return

            df = pd.DataFrame.from_records(recent_candles.values())
            df['timestamp'] = pd.to_datetime(df['timestamp']).dt.tz_convert(self.ist)

            for symbol in df['symbol'].unique():
                # Load 3-minute candles
                symbol_df_3min = df[(df['symbol'] == symbol) & (df['timeframe'] == 3)]
                if not symbol_df_3min.empty:
                    self.candles_3min[symbol] = symbol_df_3min.rename(columns={'timestamp': 'date'}).reset_index(drop=True)
                    self._calculate_ema(symbol, 3)

                # Load 5-minute candles
                symbol_df_5min = df[(df['symbol'] == symbol) & (df['timeframe'] == 5)]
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
            
        today = date.today()
        prev_day = today - timedelta(days=1)
        while prev_day.weekday() >= 5:
            prev_day -= timedelta(days=1)

        from_time = datetime.combine(prev_day, dt_time(15, 0))
        to_time = datetime.combine(prev_day, dt_time(15, 30))

        for symbol, token in self.instrument_map.items():
            try:
                hist_5min = self.kite.historical_data(token, from_time, to_time, "5minute")
                if hist_5min:
                    for candle in hist_5min:
                        try:
                            CandleStick.objects.create(
                                symbol=symbol, timeframe=5, timestamp=candle['date'],
                                open=candle['open'], high=candle['high'], low=candle['low'], close=candle['close']
                            )
                        except IntegrityError:
                            continue
                
                hist_3min = self.kite.historical_data(token, from_time, to_time, "3minute")
                if hist_3min:
                    for candle in hist_3min:
                        try:
                            CandleStick.objects.create(
                                symbol=symbol, timeframe=3, timestamp=candle['date'],
                                open=candle['open'], high=candle['high'], low=candle['low'], close=candle['close']
                            )
                        except IntegrityError:
                            continue
            except KiteException:
                continue
        
        dp_logger.info("DATA_ENGINE: Finished fetching and saving historical data.")
        self._load_candles_from_db() # Reload to ensure in-memory is in sync

    def _update_candles_from_ohlc(self, live_ohlc_data):
        """
        FIX: Updates in-memory candles from the live OHLC data fetched from Redis.
        This is a single update for all stocks, making it more efficient than per-tick processing.
        """
        now = datetime.now(self.ist)
        # Check if a new 3-minute candle should be formed
        is_new_3min_candle = (now.minute % 3 == 0) and (now.second < 1) and (now - timedelta(seconds=1) > self.last_update_time)
        # Check if a new 5-minute candle should be formed
        is_new_5min_candle = (now.minute % 5 == 0) and (now.second < 1) and (now - timedelta(seconds=1) > self.last_update_time)
        
        for symbol, data in live_ohlc_data.items():
            try:
                ltp = data.get('ltp')
                open_price = data.get('open')
                high = data.get('high')
                low = data.get('low')
                close = data.get('close') # This is the previous day's close

                if not all([ltp, open_price, high, low, close]):
                    continue

                # Update 5-minute candles
                self._update_single_timeframe_from_ohlc(
                    self.candles_5min, 5, symbol, ltp, open_price, high, low,
                    is_new_5min_candle
                )

                # Update 3-minute candles
                self._update_single_timeframe_from_ohlc(
                    self.candles_3min, 3, symbol, ltp, open_price, high, low,
                    is_new_3min_candle
                )

            except Exception as e:
                dp_logger.error(f"DATA_ENGINE: Error processing live OHLC for {symbol}: {e}", exc_info=True)

        if is_new_3min_candle or is_new_5min_candle:
             self.last_update_time = now

    def _update_single_timeframe_from_ohlc(self, candle_dict, timeframe, symbol, ltp, open_price, high, low, is_new_candle_time):
        """Helper to update a candle based on consolidated OHLC data."""
        if symbol not in candle_dict or is_new_candle_time:
            # New candle formation
            new_candle_data = {'date': datetime.now(self.ist), 'open': open_price, 'high': high, 'low': low, 'close': ltp}
            new_candle = pd.DataFrame([new_candle_data])
            
            if symbol in candle_dict:
                candle_dict[symbol] = pd.concat([candle_dict[symbol], new_candle], ignore_index=True)
            else:
                candle_dict[symbol] = new_candle
            
            # Persist to database
            try:
                CandleStick.objects.create(
                    symbol=symbol, timeframe=timeframe, timestamp=new_candle_data['date'],
                    open=open_price, high=high, low=low, close=ltp
                )
            except IntegrityError:
                pass # Already exists, which is fine
            
            self._calculate_ema(symbol, timeframe)
        else:
            # Update existing candle
            last_idx = candle_dict[symbol].index[-1]
            candle_dict[symbol].loc[last_idx, 'high'] = max(candle_dict[symbol].loc[last_idx, 'high'], ltp)
            candle_dict[symbol].loc[last_idx, 'low'] = min(candle_dict[symbol].loc[last_idx, 'low'], ltp)
            candle_dict[symbol].loc[last_idx, 'close'] = ltp

            # Persist updates to the database
            try:
                CandleStick.objects.filter(
                    symbol=symbol, 
                    timeframe=timeframe, 
                    timestamp=candle_dict[symbol].loc[last_idx, 'date']
                ).update(high=candle_dict[symbol].loc[last_idx, 'high'], low=candle_dict[symbol].loc[last_idx, 'low'], close=ltp)
            except Exception as e:
                dp_logger.error(f"DATA_ENGINE: Failed to update candle in DB for {symbol}: {e}")

    def _calculate_ema(self, symbol, timeframe):
        """Calculates and stores the 5-period EMA for a given stock and timeframe."""
        candles = self.get_candles(symbol, timeframe)
        if candles is not None and len(candles) >= 5:
            ema_key = f"{symbol}_{timeframe}"
            self.emas[ema_key] = candles['close'].ewm(span=5, adjust=False).mean()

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
        """
        The main loop for the data preparation engine.
        FIX: Reads pre-aggregated data from Redis instead of raw ticks.
        """
        dp_logger.info("DATA_ENGINE: Starting...")
        
        while self.is_running:
            try:
                if not self.initialized:
                    self.initialize_engine()
                    time.sleep(1)
                    continue

                live_ohlc_data_json = redis_client.get('live_ohlc_data')
                if live_ohlc_data_json:
                    live_ohlc_data = json.loads(live_ohlc_data_json)
                    self._update_candles_from_ohlc(live_ohlc_data)
                else:
                    dp_logger.debug("DATA_ENGINE: No live OHLC data in Redis. Waiting...")
                
                time.sleep(0.5) # Poll Redis every 0.5 seconds to reduce load

            except redis.exceptions.ConnectionError as e:
                dp_logger.error(f"DATA_ENGINE: Redis connection lost: {e}. Reconnecting in 5s...")
                time.sleep(5)
            except Exception as e:
                dp_logger.error(f"DATA_ENGINE: Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(10)
        
        dp_logger.info("DATA_ENGINE: Stopped.")
