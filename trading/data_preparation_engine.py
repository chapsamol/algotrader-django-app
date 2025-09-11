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
from django.db import IntegrityError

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
            # FIX: Explicitly localize timestamps to UTC before converting to IST.
            df['timestamp'] = pd.to_datetime(df['timestamp']).dt.tz_localize(pytz.utc).dt.tz_convert(self.ist)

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

    def update_candles(self, tick):
        """Updates the appropriate candle with a new tick and saves new candles to the DB."""
        try:
            instrument_token = tick.get('instrument_token')
            # Find symbol from token (reverse mapping)
            symbol = next((s for s, t in self.instrument_map.items() if t == instrument_token), None)
            if not symbol:
                return

            ltp = tick['last_price']
            timestamp = tick['last_trade_time']

            self._update_single_timeframe(self.candles_3min, symbol, ltp, timestamp, 3)
            self._update_single_timeframe(self.candles_5min, symbol, ltp, timestamp, 5)
        except Exception as e:
            dp_logger.error(f"DATA_ENGINE: Error in update_candles for tick {tick}: {e}", exc_info=True)

    def _update_single_timeframe(self, candle_dict, symbol, ltp, timestamp, interval_minutes):
        """Helper to update a candle and save it to the DB when it's newly formed or updated."""
        minute_bar = timestamp.minute - (timestamp.minute % interval_minutes)
        candle_time = timestamp.replace(minute=minute_bar, second=0, microsecond=0)

        if symbol not in candle_dict or candle_dict[symbol].iloc[-1]['date'] != candle_time:
            # --- New Candle Formation ---
            new_candle_data = {'date': candle_time, 'open': ltp, 'high': ltp, 'low': ltp, 'close': ltp}
            new_candle = pd.DataFrame([new_candle_data])
            
            if symbol in candle_dict:
                candle_dict[symbol] = pd.concat([candle_dict[symbol], new_candle], ignore_index=True)
            else:
                candle_dict[symbol] = new_candle
            
            try:
                CandleStick.objects.create(
                    symbol=symbol, timeframe=interval_minutes, timestamp=candle_time,
                    open=ltp, high=ltp, low=ltp, close=ltp
                )
            except IntegrityError:
                pass # Already exists, which is fine
            
            self._calculate_ema(symbol, interval_minutes)
        else:
            # --- Update Existing Candle ---
            last_idx = candle_dict[symbol].index[-1]
            current_high = candle_dict[symbol].iloc[-1]['high']
            current_low = candle_dict[symbol].iloc[-1]['low']
            
            update_payload = {'close': ltp}
            if ltp > current_high:
                update_payload['high'] = ltp
            if ltp < current_low:
                update_payload['low'] = ltp
            
            # Update in-memory DataFrame
            for key, value in update_payload.items():
                 candle_dict[symbol].loc[last_idx, key] = value
            
            # --- FIX: Persist updates to the database ---
            try:
                CandleStick.objects.filter(
                    symbol=symbol, 
                    timeframe=interval_minutes, 
                    timestamp=candle_time
                ).update(**update_payload)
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
        """The main loop for the data preparation engine."""
        dp_logger.info("DATA_ENGINE: Starting...")
        
        while self.is_running:
            try:
                if not self.initialized:
                    self.initialize_engine()

                # --- FIX: Use efficient pubsub listener ---
                pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe('ticks_channel')
                dp_logger.info("DATA_ENGINE: Subscribed to Redis ticks_channel.")
                
                for message in pubsub.listen():
                    if not self.is_running: break
                    
                    ticks_data = message['data']
                    if isinstance(ticks_data, bytes):
                        ticks = json.loads(ticks_data.decode('utf-8'))
                        for tick in ticks:
                            self.update_candles(tick)
            
            except redis.exceptions.ConnectionError as e:
                dp_logger.error(f"DATA_ENGINE: Redis connection lost: {e}. Reconnecting in 5s...")
                time.sleep(5)
            except Exception as e:
                dp_logger.error(f"DATA_ENGINE: Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(10)
        
        dp_logger.info("DATA_ENGINE: Stopped.")
