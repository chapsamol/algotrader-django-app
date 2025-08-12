import logging
import time
import json
import pytz
import ta
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, time as dt_time
from dateutil.relativedelta import relativedelta
from django.core.management.base import BaseCommand
from trading.models import Account, BannedInstrument
from trading.utils import get_kite, get_redis_connection, send_telegram_message, get_last_thursday_of_month, get_strike_step
from tenacity import retry, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)

# --- Strategy Configuration ---
EMA_PERIOD = 5
ATR_LEN = 8
AWAY_ATR_MULT = 0.6
AWAY_PRICE_PCT = 0.0025
MIN_CANDLES_WARMUP = 200
CANDLE_INTERVAL_MINUTES = 5
ADAPTIVE_PERIOD = 20
ADAPTATION_RATE = 0.02
MAX_DAILY_TRADES = 8
TARGET_PCT = 2.5
STOP_LOSS_PCT = 1.3
TRAILING_STOP_LOSS_PCT = 1.0
CAPITAL_PER_TRADE = 20000 # --- NEW: Capital for quantity calculation ---

class SimpleNeuralNetwork:
    def __init__(self, adaptation_rate=ADAPTATION_RATE):
        self.adaptation_rate = adaptation_rate
        self.weights = np.array([1.0, 4.0, 1.0, 2.0, 5.0, 4.0])
        self.bias = 1.0
        self.learning_adjustments = np.zeros(6)

    def _sigmoid(self, x):
        return 1 / (1 + np.exp(-np.clip(x, -20, 20)))

    def predict(self, features):
        adjusted_weights = self.weights + self.learning_adjustments
        neural_input = self.bias + np.dot(features, adjusted_weights)
        activation = self._sigmoid(neural_input)
        return (activation - 0.5) * 2

    def learn(self, features, actual_target):
        adjusted_weights = self.weights + self.learning_adjustments
        neural_input = self.bias + np.dot(features, adjusted_weights)
        initial_prediction = self._sigmoid(neural_input)
        prediction_gradient = initial_prediction - actual_target
        self.learning_adjustments -= self.adaptation_rate * prediction_gradient * features

class Command(BaseCommand):
    help = 'Starts the dedicated Wavelet AI crossover trading strategy worker.'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Wavelet AI Strategy Worker..."))
        while True:
            try:
                master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
                if not master_account or not master_account.access_token:
                    self.stdout.write(self.style.ERROR("Master account not connected. Waiting..."))
                    time.sleep(60)
                    continue

                kite = get_kite(master_account)
                if not kite:
                    self.stdout.write(self.style.ERROR("Failed to initialize Kite connection. Waiting..."))
                    time.sleep(60)
                    continue
                
                strategy_trader = StrategyTrader(master_account, kite)
                strategy_trader.run()

            except Exception as e:
                logger.error(f"STRATEGY_WORKER: An unhandled error occurred in the main loop: {e}", exc_info=True)
                self.stdout.write(self.style.ERROR(f"An error occurred: {e}. Restarting in 60 seconds..."))
                time.sleep(60)

class StrategyTrader:
    def __init__(self, account, kite):
        self.account = account
        self.kite = kite
        self.redis_client = get_redis_connection()
        self.fno_symbols = []
        self.instrument_map = {}
        self.active_positions = {}
        self.ist = pytz.timezone('Asia/Kolkata')
        self.indicator_dfs = {}
        self.incomplete_candles = {}
        self.ai_models = {}
        
        today_str = date.today().isoformat()
        self.trade_count_key = f"strategy_trader:trade_count:{today_str}"
        self.limit_reached_flag_key = f"strategy_trader:limit_reached:{today_str}"

    def daily_reset(self):
        today_str = date.today().isoformat()
        reset_flag_key = f"strategy_trader:reset_flag:{today_str}"
        if self.redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
            logger.info("STRATEGY: Performing daily reset.")
            self.redis_client.delete(self.trade_count_key)
            self.redis_client.delete(self.limit_reached_flag_key)
            self.active_positions.clear()

    def check_and_increment_trade_count(self):
        if self.redis_client.get(self.limit_reached_flag_key):
            return False
        trade_count = self.redis_client.incr(self.trade_count_key)
        self.redis_client.expire(self.trade_count_key, 86400)
        if trade_count > MAX_DAILY_TRADES:
            self.redis_client.set(self.limit_reached_flag_key, 1, ex=86400)
            logger.warning(f"STRATEGY: Daily trade limit of {MAX_DAILY_TRADES} reached. Halting new trades.")
            return False
        return True

    def get_filtered_scan_list(self):
        try:
            top_sectors_raw = self.redis_client.get('top_sectors')
            bottom_sectors_raw = self.redis_client.get('bottom_sectors')
            top_gainers_raw = self.redis_client.get('top_gainers')
            top_losers_raw = self.redis_client.get('top_losers')

            top_sectors = [s['symbol'] for s in (json.loads(top_sectors_raw) if top_sectors_raw else [])[:2]]
            bottom_sectors = [s['symbol'] for s in (json.loads(bottom_sectors_raw) if bottom_sectors_raw else [])[:2]]
            top_gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
            top_losers = json.loads(top_losers_raw) if top_losers_raw else []
            
            long_candidates = []
            for sector in top_sectors:
                sector_stocks = [s['symbol'] for s in top_gainers if s.get('sector') == sector]
                long_candidates.extend(sector_stocks[:2])

            short_candidates = []
            for sector in bottom_sectors:
                sector_stocks = [s['symbol'] for s in top_losers if s.get('sector') == sector]
                short_candidates.extend(sector_stocks[:2])

            final_list = list(set([s for s in (long_candidates + short_candidates) if s in self.fno_symbols]))
            logger.info(f"STRATEGY: Filtered scan list: {final_list}")
            return final_list
        except Exception as e:
            logger.error(f"STRATEGY: Could not filter by sector, returning empty list. Error: {e}")
            return []

    def execute_trade(self, symbol, side, candle_data):
        if not self.check_and_increment_trade_count():
            return

        entry_price = candle_data['close']
        
        # --- NEW: Quantity Calculation ---
        quantity = int(CAPITAL_PER_TRADE / entry_price)
        if quantity == 0:
            logger.warning(f"STRATEGY: Insufficient capital to trade {symbol} at price {entry_price}. Skipping.")
            return

        try:
            # --- NEW: Place Live Intraday (MIS) Order ---
            order_id = self.kite.place_order(
                variety=self.kite.VARIETY_REGULAR,
                exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol,
                transaction_type=self.kite.TRANSACTION_TYPE_BUY if side == 'BUY' else self.kite.TRANSACTION_TYPE_SELL,
                quantity=quantity,
                product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET
            )
            logger.info(f"STRATEGY_ENTRY: PLACED {side} order for {quantity} {symbol}. Order ID: {order_id}")
        except Exception as e:
            logger.error(f"STRATEGY_ENTRY: FAILED to place order for {symbol}: {e}")
            send_telegram_message(f"❌ **Strategy Order FAILED**\n\n**Symbol:** `{symbol}`\n**Side:** {side}\n**Error:** `{e}`")
            # Revert trade count if order placement fails
            self.redis_client.decr(self.trade_count_key)
            return

        if side == 'BUY':
            stop_loss = entry_price * (1 - STOP_LOSS_PCT / 100)
            target = entry_price * (1 + TARGET_PCT / 100)
        else: # SELL
            stop_loss = entry_price * (1 + STOP_LOSS_PCT / 100)
            target = entry_price * (1 - TARGET_PCT / 100)
        
        message = (
            f"🔔 **Strategy Signal: {side}**\n\n"
            f"**Symbol:** `{symbol}`\n"
            f"**Entry Price:** `{entry_price:.2f}`\n"
            f"**Quantity:** `{quantity}`\n"
            f"**Target:** `{target:.2f}`\n"
            f"**Stop Loss:** `{stop_loss:.2f}`"
        )
        send_telegram_message(message)

        self.active_positions[symbol] = {
            'side': side,
            'entry_price': entry_price,
            'quantity': quantity,
            'stop_loss': stop_loss,
            'target': target,
            'high_water_mark': entry_price if side == 'BUY' else 0,
            'low_water_mark': entry_price if side == 'SELL' else float('inf'),
            'trigger_candle': None
        }

    def close_trade(self, symbol, exit_side, exit_price, reason):
        position = self.active_positions.pop(symbol, None)
        if not position: return

        try:
            # --- NEW: Place Live Intraday (MIS) Exit Order ---
            order_id = self.kite.place_order(
                variety=self.kite.VARIETY_REGULAR,
                exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol,
                transaction_type=self.kite.TRANSACTION_TYPE_SELL if exit_side == 'SELL' else self.kite.TRANSACTION_TYPE_BUY,
                quantity=position['quantity'],
                product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET
            )
            logger.info(f"STRATEGY_EXIT: PLACED {exit_side} order for {position['quantity']} {symbol}. Reason: {reason}. Order ID: {order_id}")
        except Exception as e:
            logger.error(f"STRATEGY_EXIT: FAILED to place exit order for {symbol}: {e}")
            send_telegram_message(f"❌ **Strategy EXIT FAILED**\n\n**Symbol:** `{symbol}`\n**Side:** {exit_side}\n**Error:** `{e}`")
            # If exit fails, put the position back to be re-monitored
            self.active_positions[symbol] = position
            return

        pnl = (exit_price - position['entry_price']) * position['quantity'] if position['side'] == 'BUY' else (position['entry_price'] - exit_price) * position['quantity']
        
        message = (
            f"✅ **Strategy Exit: {exit_side}**\n\n"
            f"**Symbol:** `{symbol}`\n"
            f"**Exit Price:** `{exit_price:.2f}`\n"
            f"**Reason:** {reason}\n"
            f"**PnL:** `₹{pnl:.2f}`"
        )
        send_telegram_message(message)

    def check_entry_signal(self, symbol, ai_prediction):
        df = self.indicator_dfs.get(symbol)
        if df is None: return
        
        curr = df.iloc[-1]

        if symbol not in self.active_positions:
            if ai_prediction > 0.75:
                self.execute_trade(symbol, 'BUY', curr)
            elif ai_prediction < -0.75:
                self.execute_trade(symbol, 'SELL', curr)

    def monitor_active_positions_intraday(self, ticks):
        if not self.active_positions:
            return

        for symbol, position in list(self.active_positions.items()):
            tick = next((t for t in ticks if self.instrument_map.get(str(t.get('instrument_token'))) == symbol), None)
            if not tick: continue

            ltp = tick['last_price']
            
            if position['side'] == 'BUY':
                if ltp <= position['stop_loss']:
                    self.close_trade(symbol, 'SELL', ltp, "Fixed Stop Loss Hit (Live)")
                    continue
                if ltp >= position['target']:
                    self.close_trade(symbol, 'SELL', ltp, "Target Hit (Live)")
                    continue
                position['high_water_mark'] = max(position['high_water_mark'], ltp)
                trailing_stop = position['high_water_mark'] * (1 - TRAILING_STOP_LOSS_PCT / 100)
                if ltp <= trailing_stop:
                    self.close_trade(symbol, 'SELL', ltp, "Trailing Stop Loss Hit (Live)")
                    continue
                if position.get('trigger_candle') and ltp < position['trigger_candle']['low']:
                    self.close_trade(symbol, 'SELL', ltp, "EMA Away + Break Low (Live)")
                    continue

            elif position['side'] == 'SELL':
                if ltp >= position['stop_loss']:
                    self.close_trade(symbol, 'BUY', ltp, "Fixed Stop Loss Hit (Live)")
                    continue
                if ltp <= position['target']:
                    self.close_trade(symbol, 'BUY', ltp, "Target Hit (Live)")
                    continue
                position['low_water_mark'] = min(position['low_water_mark'], ltp)
                trailing_stop = position['low_water_mark'] * (1 + TRAILING_STOP_LOSS_PCT / 100)
                if ltp >= trailing_stop:
                    self.close_trade(symbol, 'BUY', ltp, "Trailing Stop Loss Hit (Live)")
                    continue
                if position.get('trigger_candle') and ltp > position['trigger_candle']['high']:
                    self.close_trade(symbol, 'BUY', ltp, "EMA Away + Break High (Live)")
                    continue

    def run(self):
        self.daily_reset()
        self.fetch_fno_symbols_and_map()
        if not self.fno_symbols: return

        self.warm_up_indicators_and_train_ai()
        
        pubsub = self.redis_client.pubsub(ignore_subscribe_messages=True)
        pubsub.subscribe('ticks_channel')
        logger.info("STRATEGY: Subscribed to Redis ticks_channel for live data.")

        for message in pubsub.listen():
            try:
                market_is_open = dt_time(9, 15) <= datetime.now(self.ist).time() <= dt_time(15, 30)
                if not market_is_open:
                    if self.active_positions: self.active_positions.clear()
                    time.sleep(60)
                    continue

                ticks = json.loads(message['data'])
                self.monitor_active_positions_intraday(ticks)
                self.build_candles_from_ticks(ticks)

            except Exception as e:
                logger.error(f"STRATEGY: Error in main run loop: {e}", exc_info=True)
    
    def finalize_candle(self, symbol):
        if symbol not in self.incomplete_candles or symbol not in self.indicator_dfs:
            return

        completed_candle = self.incomplete_candles[symbol]
        new_row = pd.DataFrame([completed_candle], index=[pd.to_datetime(completed_candle['timestamp'])])
        
        df = pd.concat([self.indicator_dfs[symbol], new_row], ignore_index=True)
        df = self.calculate_features(df)
        self.indicator_dfs[symbol] = df
        
        if symbol in self.active_positions:
            position = self.active_positions[symbol]
            curr = df.iloc[-1]
            if position['side'] == 'BUY':
                is_away = curr['low'] > curr['ema5']
                position['trigger_candle'] = curr.to_dict() if is_away else None
            elif position['side'] == 'SELL':
                is_away = curr['high'] < curr['ema5']
                position['trigger_candle'] = curr.to_dict() if is_away else None

        feature_cols = ['feature_momentum', 'feature_volatility', 'feature_trend', 'feature_oscillation', 'feature_velocity', 'feature_resistance']
        latest_features = df.iloc[-1][feature_cols].values
        latest_target = df.iloc[-1]['market_direction']
        
        if symbol in self.ai_models:
            self.ai_models[symbol].learn(latest_features, latest_target)
            ai_prediction = self.ai_models[symbol].predict(latest_features)
            
            logger.info(f"STRATEGY: New candle for {symbol}. AI Signal: {ai_prediction:.2f}")
            self.check_entry_signal(symbol, ai_prediction)

    def build_candles_from_ticks(self, ticks):
        now = datetime.now(self.ist)
        candle_start_minute = (now.minute // CANDLE_INTERVAL_MINUTES) * CANDLE_INTERVAL_MINUTES
        candle_start_time = now.replace(minute=candle_start_minute, second=0, microsecond=0)

        if not hasattr(self, 'last_candle_time') or candle_start_time > self.last_candle_time:
            self.last_candle_time = candle_start_time
            
            symbols_to_scan = self.get_filtered_scan_list()
            
            for symbol in symbols_to_scan:
                if symbol in self.incomplete_candles:
                    self.finalize_candle(symbol)

        for tick in ticks:
            token_str = str(tick.get('instrument_token'))
            symbol = self.instrument_map.get(token_str)
            if not symbol: continue

            ltp = tick.get('last_price')
            if not ltp: continue

            if symbol not in self.incomplete_candles or self.incomplete_candles[symbol]['timestamp'] < candle_start_time:
                self.incomplete_candles[symbol] = {
                    'timestamp': candle_start_time, 'open': ltp, 'high': ltp,
                    'low': ltp, 'close': ltp, 'volume': tick.get('volume_traded', 0)
                }
            else:
                candle = self.incomplete_candles[symbol]
                candle['high'] = max(candle['high'], ltp)
                candle['low'] = min(candle['low'], ltp)
                candle['close'] = ltp
                candle['volume'] += tick.get('last_traded_quantity', 0)

    def fetch_fno_symbols_and_map(self):
        try:
            nfo_instruments = self.kite.instruments("NFO")
            self.fno_symbols = list({inst['name'] for inst in nfo_instruments if inst.get('name')})
            
            all_instruments = self.kite.instruments("NSE")
            self.instrument_map = {
                str(inst['instrument_token']): inst['tradingsymbol']
                for inst in all_instruments 
                if inst['tradingsymbol'] in self.fno_symbols
            }
            logger.info(f"STRATEGY: Loaded {len(self.fno_symbols)} F&O symbols.")
        except Exception as e:
            logger.error(f"STRATEGY: Failed to fetch F&O instruments: {e}")

    def warm_up_indicators_and_train_ai(self):
        logger.info("STRATEGY: Warming up indicators and training AI for all F&O symbols...")
        for symbol in self.fno_symbols:
            try:
                instrument_token = next(t for t, s in self.instrument_map.items() if s == symbol)
                if not instrument_token: continue

                to_date = datetime.now(self.ist)
                from_date = to_date - timedelta(days=90)
                
                records = self.kite.historical_data(instrument_token, from_date, to_date, f"{CANDLE_INTERVAL_MINUTES}minute")
                df = pd.DataFrame(records)
                if len(df) < MIN_CANDLES_WARMUP: continue

                df['date'] = pd.to_datetime(df['date'])
                df = self.calculate_features(df)
                
                self.ai_models[symbol] = SimpleNeuralNetwork()
                
                feature_cols = ['feature_momentum', 'feature_volatility', 'feature_trend', 'feature_oscillation', 'feature_velocity', 'feature_resistance']
                for i in range(1, len(df)):
                    features = df.loc[i, feature_cols].values
                    target = df.loc[i, 'market_direction']
                    self.ai_models[symbol].learn(features, target)
                
                self.indicator_dfs[symbol] = df
                time.sleep(0.5)
            except Exception as e:
                logger.error(f"STRATEGY: Could not warm up data for {symbol}: {e}")
        logger.info("STRATEGY: AI Model training/warm-up complete.")

    def standardize_data(self, series, period=ADAPTIVE_PERIOD):
        mean = series.rolling(window=period).mean()
        std = series.rolling(window=period).std()
        return (series - mean) / std.replace(0, 0.0001)

    def calculate_features(self, df):
        df['momentum_detector'] = ta.momentum.rsi(df['close'], window=14)
        df['volatility_detector'] = ta.momentum.stoch(df['high'], df['low'], df['close'], window=14)
        adx = ta.trend.ADXIndicator(df['high'], df['low'], df['close'], window=14)
        df['trend_positive'] = adx.adx_pos()
        df['trend_negative'] = adx.adx_neg()
        df.fillna(method='bfill', inplace=True)

        df['feature_momentum'] = (df['momentum_detector'] > 50).astype(int)
        df['feature_trend'] = (df['trend_positive'] > df['trend_negative']).astype(int)
        df['feature_volatility'] = 0.5 
        df['feature_oscillation'] = (df['close'] > df['close'].shift(1)).astype(int)
        df['feature_velocity'] = (df['close'].pct_change() > 0).astype(int)
        df['feature_resistance'] = 0

        standardized_close = self.standardize_data(df['close'])
        df['market_direction'] = (standardized_close > 0).astype(int)
        
        return df
