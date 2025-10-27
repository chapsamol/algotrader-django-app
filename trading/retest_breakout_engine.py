import logging
import json
import math
import pytz
from datetime import datetime, date, timedelta, time as dt_time
from django.db import transaction
from django.utils import timezone
from trading.models import Account, AlgoTrade
from trading.utils import get_redis_connection, get_kite
from django.conf import settings
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type

logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')

class RetestBreakoutClient:
    """
    Manages 5 EMA strategy for a single client account, trading top gainers (long) and top losers (short).
    Uses Redis for OHLC, EMA, and top gainers/losers data.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self.sharia_stocks = set(settings.SHARIA_COMPLIANT_STOCKS)
        self.redis_client = get_redis_connection()
        # --- Redis Keys ---
        today_in_india = datetime.now(IST).date()
        self.exiting_trades_key = f"exiting_trades_5ema:{self.account.id}"
        self.monitored_symbols_key = f"monitored_symbols_5ema:{self.account.id}"
        self.traded_symbols_key = f"traded_symbols_5ema:{self.account.id}:{today_in_india}"
        self.limit_reached_key = f"trade_limit_reached_5ema:{self.account.id}:{today_in_india}"
        self.token_expired_key = f"token_expired_5ema:{self.account.id}"
        self.daily_pnl_key = f"daily_pnl_5ema:{self.account.id}:{today_in_india.isoformat()}"
        self.last_daily_check = None
        self.open_trades = {}  # {trade_id: AlgoTrade}
        self.last_watermark_update_time = time.time()
        self.last_settings_refresh_time = time.time()
        self.last_reconcile_time = time.time()
        self.pending_entries = {}  # {symbol: {'signal': str, 'trigger_high': float, 'trigger_low': float, 'entry_time': datetime}}

        # Strategy Parameters
        self.ema_distance_threshold = 0.001  # 0.1% below/above 5 EMA
        self.target_percentage = 1.2 / 100  # 1.2%
        self.timeframe = '5min'
        self.trading_start_time = dt_time(9, 45)  # 9:45 AM IST

        if not self.redis_client:
            logger.error(f"5EMA ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
            return
        elif not all([self.account.algotrading_capital, self.account.max_total_trades_per_day]):
            logger.error(f"5EMA ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
            self.is_running = False
            return

        self._load_open_trades_from_db()
        self._sync_trade_counts_from_db()

    def _get_redis_set(self, key):
        try:
            raw_set = self.redis_client.smembers(key) or set()
            return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
        except redis.RedisError as e:
            logger.error(f"5EMA ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
            return set()

    def _get_redis_json(self, key, default=None):
        try:
            raw = self.redis_client.get(key)
            return json.loads(raw) if raw else default
        except (redis.RedisError, json.JSONDecodeError, TypeError):
            return default

    def _load_open_trades_from_db(self):
        try:
            open_trades_in_db = AlgoTrade.objects.filter(
                account=self.account,
                strategy='5EMA',
                status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT']
            )
            for trade in open_trades_in_db:
                self.open_trades[trade.id] = trade
            if open_trades_in_db.exists():
                logger.info(f"5EMA ({self.account.user.username}): Loaded {len(self.open_trades)} open/pending trades from DB.")
        except Exception as e:
            logger.error(f"5EMA ({self.account.user.username}): Could not load open trades from DB: {e}")

    def _sync_trade_counts_from_db(self):
        today_in_india = datetime.now(IST).date()
        self.account.refresh_from_db()

        if self.account.last_trade_date != today_in_india:
            self.account.last_trade_date = today_in_india
            self.account.buy_trades_today = 0
            self.account.sell_trades_today = 0
            self.account.save(update_fields=['last_trade_date', 'buy_trades_today', 'sell_trades_today'])
            self.redis_client.delete(self.limit_reached_key)
            self.redis_client.set(self.daily_pnl_key, 0, ex=86400)
            logger.info(f"5EMA ({self.account.user.username}): New trading day. Resetting trade counts.")
        else:
            start_of_day = IST.localize(datetime.combine(today_in_india, dt_time.min))
            closed_trades = AlgoTrade.objects.filter(
                account=self.account, strategy='5EMA', status='CLOSED', exit_time__gte=start_of_day
            )
            realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)
            self.redis_client.set(self.daily_pnl_key, realized_pnl, ex=86400)
            logger.info(f"5EMA ({self.account.user.username}): Synced today's realized P&L to Redis: {realized_pnl:.2f}")

        self.redis_client.set(f"trade_count_5ema:{self.account.id}:{today_in_india.isoformat()}:BUY", self.account.buy_trades_today)
        self.redis_client.set(f"trade_count_5ema:{self.account.id}:{today_in_india.isoformat()}:SELL", self.account.sell_trades_today)
        logger.info(f"5EMA ({self.account.user.username}): Synced trade counts to Redis (BUY: {self.account.buy_trades_today}, SELL: {self.account.sell_trades_today}).")

    def daily_reset(self):
        today_in_india = datetime.now(IST).date()
        reset_flag_key = f"daily_reset_flag_5ema:{self.account.id}:{today_in_india}"
        if self.redis_client.set(reset_flag_key, 1, nx=True, ex=86400):
            logger.info(f"5EMA ({self.account.user.username}): First run of the day. Performing daily reset.")
            try:
                keys_to_delete = [
                    self.exiting_trades_key, self.monitored_symbols_key,
                    self.token_expired_key,
                    f"traded_symbols_5ema:{self.account.id}:{today_in_india - timedelta(days=1)}",
                    f"trade_limit_reached_5ema:{self.account.id}:{today_in_india - timedelta(days=1)}"
                ]
                self.redis_client.delete(*keys_to_delete)
                self.pending_entries.clear()
                logger.info(f"5EMA ({self.account.user.username}): Daily Redis reset complete.")
            except redis.RedisError as e:
                logger.error(f"5EMA ({self.account.user.username}): Redis connection error during daily reset: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4))
    def check_and_increment_trade_count(self, trade_type):
        key = f"trade_count_5ema:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
        max_trades = self.account.max_buy_trades_per_day if trade_type == 'BUY' else self.account.max_sell_trades_per_day
        lua_script = """
        local key = KEYS[1]
        local max_trades = tonumber(ARGV[1])
        local count = redis.call('GET', key)
        count = count and tonumber(count) or 0
        if count < max_trades then
            redis.call('INCR', key)
            redis.call('EXPIRE', key, 86400)
            return 1
        end
        return 0
        """
        try:
            return bool(self.redis_client.eval(lua_script, 1, key, max_trades))
        except redis.RedisError as e:
            logger.error(f"5EMA ({self.account.user.username}): Redis error in check_and_increment_trade_count: {e}")
            return False

    def check_for_signals(self, today_traded_symbols, limit_flags, circuit_limits):
        try:
            if 'TOTAL' in limit_flags:
                return

            now = datetime.now(IST)
            now_time = now.time()
            if now_time < self.trading_start_time:
                return

            ohlc_5min = self._get_redis_json('live_ohlc_5min', {})
            ema_5min = self._get_redis_json('ema_5min', {})
            top_gainers = self._get_redis_json('top_gainers', [])
            top_losers = self._get_redis_json('top_losers', [])
            currently_monitored = self._get_redis_set(self.monitored_symbols_key)
            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})

            # Align candles with current time
            current_candle_start = now.replace(second=0, microsecond=0)
            current_candle_start -= timedelta(minutes=current_candle_start.minute % 5)
            previous_candle_end = current_candle_start - timedelta(seconds=1)
            previous_candle_start = previous_candle_end - timedelta(minutes=5) + timedelta(seconds=1)

            # Process Long Trades (Top Gainers)
            for symbol in top_gainers:
                if symbol in today_traded_symbols or symbol in currently_monitored or symbol in self.open_trades.values():
                    continue

                candles = ohlc_5min.get(symbol, [])
                ema_data = ema_5min.get(symbol, [])
                if not candles or not ema_data:
                    continue

                # Find previous candle
                previous_candle = next(
                    (c for c in reversed(candles) if datetime.fromisoformat(c['time']) <= previous_candle_end and
                     datetime.fromisoformat(c['time']) >= previous_candle_start),
                    None
                )
                if not previous_candle:
                    continue

                # Find corresponding 5 EMA
                candle_time = datetime.fromisoformat(previous_candle['time'])
                ema_value = next(
                    (e['ema'] for e in reversed(ema_data) if datetime.fromisoformat(e['time']) <= candle_time),
                    None
                )
                if not ema_value:
                    continue

                # Apply filters
                stock_data = live_ohlc_data.get(symbol, {})
                ltp = stock_data.get('ltp', previous_candle['close'])
                if not self._apply_filters(symbol, ltp, now_time):
                    continue

                # Circuit check
                limits = circuit_limits.get(symbol, {})
                if limits and (ltp >= limits.get('upper', float('inf')) or ltp <= limits.get('lower', -float('inf'))):
                    logger.debug(f"5EMA ({self.account.user.username}): Skipping {symbol} (at circuit limit).")
                    continue

                # Long trade conditions
                if (previous_candle['open'] == previous_candle['low'] and
                        previous_candle['high'] <= ema_value * (1 - self.ema_distance_threshold) and
                        previous_candle['low'] < ema_value):
                    # Trigger candle identified
                    if ltp > previous_candle['high']:
                        if symbol not in self.pending_entries:
                            self.pending_entries[symbol] = {
                                'signal': 'BUY',
                                'trigger_high': previous_candle['high'],
                                'trigger_low': previous_candle['low'],
                                'entry_time': current_candle_start
                            }
                            logger.info(f"5EMA ({self.account.user.username}): Long trigger for {symbol} at {previous_candle['high']}")

            # Process Short Trades (Top Losers)
            for symbol in top_losers:
                if symbol in today_traded_symbols or symbol in currently_monitored or symbol in self.open_trades.values():
                    continue

                candles = ohlc_5min.get(symbol, [])
                ema_data = ema_5min.get(symbol, [])
                if not candles or not ema_data:
                    continue

                # Find previous candle
                previous_candle = next(
                    (c for c in reversed(candles) if datetime.fromisoformat(c['time']) <= previous_candle_end and
                     datetime.fromisoformat(c['time']) >= previous_candle_start),
                    None
                )
                if not previous_candle:
                    continue

                # Find corresponding 5 EMA
                candle_time = datetime.fromisoformat(previous_candle['time'])
                ema_value = next(
                    (e['ema'] for e in reversed(ema_data) if datetime.fromisoformat(e['time']) <= candle_time),
                    None
                )
                if not ema_value:
                    continue

                # Apply filters
                stock_data = live_ohlc_data.get(symbol, {})
                ltp = stock_data.get('ltp', previous_candle['close'])
                if not self._apply_filters(symbol, ltp, now_time):
                    continue

                # Circuit check
                limits = circuit_limits.get(symbol, {})
                if limits and (ltp >= limits.get('upper', float('inf')) or ltp <= limits.get('lower', -float('inf'))):
                    logger.debug(f"5EMA ({self.account.user.username}): Skipping {symbol} (at circuit limit).")
                    continue

                # Short trade conditions
                if (previous_candle['open'] == previous_candle['high'] and
                        previous_candle['low'] >= ema_value * (1 + self.ema_distance_threshold) and
                        previous_candle['high'] > ema_value):
                    # Trigger candle identified
                    if ltp < previous_candle['low']:
                        if symbol not in self.pending_entries:
                            self.pending_entries[symbol] = {
                                'signal': 'SELL',
                                'trigger_high': previous_candle['high'],
                                'trigger_low': previous_candle['low'],
                                'entry_time': current_candle_start
                            }
                            logger.info(f"5EMA ({self.account.user.username}): Short trigger for {symbol} at {previous_candle['low']}")

            # Process pending entries (wait for candle close)
            self.process_pending_entries(ohlc_5min, current_candle_start)

        except Exception as e:
            logger.error(f"5EMA ({self.account.user.username}): Error in check_for_signals: {e}", exc_info=True)

    def process_pending_entries(self, ohlc_5min, current_candle_start):
        """Process pending entries after the current candle closes."""
        try:
            now = datetime.now(IST)
            current_candle_end = current_candle_start + timedelta(minutes=5) - timedelta(seconds=1)
            if now < current_candle_end:
                return  # Wait for candle to close

            for symbol, entry_data in list(self.pending_entries.items()):
                candles = ohlc_5min.get(symbol, [])
                current_candle = next(
                    (c for c in reversed(candles) if datetime.fromisoformat(c['time']) == current_candle_start),
                    None
                )
                if not current_candle:
                    continue

                signal = entry_data['signal']
                volume = current_candle['volume']
                if volume < 2500:
                    logger.debug(f"5EMA ({self.account.user.username}): Skipping {symbol} (volume {volume} < 2500).")
                    del self.pending_entries[symbol]
                    continue

                ltp = current_candle['close']  # Use close of current candle for entry
                stop_loss = (min(entry_data['trigger_low'], current_candle['low']) if signal == 'BUY' else
                             max(entry_data['trigger_high'], current_candle['high']))

                self.redis_client.sadd(self.monitored_symbols_key, symbol)
                if self.check_and_increment_trade_count(signal):
                    self.place_algo_trade(symbol, ltp, signal, stop_loss)
                else:
                    logger.warning(f"5EMA ({self.account.user.username}): {signal} trade limit reached for {symbol}.")
                    self.redis_client.sadd(self.limit_reached_key, signal)
                    self._check_total_limit()
                    self.redis_client.srem(self.monitored_symbols_key, symbol)
                del self.pending_entries[symbol]

        except Exception as e:
            logger.error(f"5EMA ({self.account.user.username}): Error in process_pending_entries: {e}", exc_info=True)

    def _apply_filters(self, symbol, ltp, now_time):
        # Sharia filter
        if self.account.use_sharia_compliant_stocks and symbol not in self.sharia_stocks:
            return False

        # Volatility check
        volatility_mapping = getattr(settings, 'VOLATILITY_STOCK_MAPPING', {})
        stock_volatility = volatility_mapping.get(symbol, 0)
        volatility_threshold = getattr(self.account, 'volatility_threshold', 0)
        if stock_volatility <= volatility_threshold:
            return False

        # Price range check
        if not (self.account.stock_price_start_range <= ltp <= self.account.stock_price_end_range):
            return False

        # Index check (before 9:16 AM)
        index_symbol = settings.STOCK_INDEX_MAPPING.get(symbol)
        if index_symbol and now_time <= dt_time(9, 16):
            index_data = self._get_redis_json('live_ohlc_data', {}).get(index_symbol, {})
            if index_data:
                index_daily_change = index_data.get('change', 0)
                index_open = index_data.get('open', 0)
                index_ltp = index_data.get('ltp', 0)
                index_intraday_pct = ((index_ltp - index_open) / index_open * 100) if index_open > 0 else 0
                if index_daily_change <= 0 or index_intraday_pct < 0.1:
                    return False

        return True

    def _check_total_limit(self):
        today_str = datetime.now(IST).date().isoformat()
        buy_count = int(self.redis_client.get(f"trade_count_5ema:{self.account.id}:{today_str}:BUY") or 0)
        sell_count = int(self.redis_client.get(f"trade_count_5ema:{self.account.id}:{today_str}:SELL") or 0)
        if (buy_count + sell_count) >= self.account.max_total_trades_per_day:
            self.redis_client.sadd(self.limit_reached_key, 'TOTAL')
            logger.warning(f"5EMA ({self.account.user.username}): TOTAL trade limit reached.")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        return self.kite.place_order(**kwargs)

    def place_algo_trade(self, symbol, ltp, transaction_type, stop_loss):
        trade = None
        try:
            quantity = math.floor(self.account.algotrading_capital / ltp)
            if quantity == 0:
                self._handle_failed_placement(None, transaction_type, reason="Insufficient capital")
                return

            target = ltp * (1 + self.target_percentage) if transaction_type == 'BUY' else ltp * (1 - self.target_percentage)

            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account,
                    symbol=symbol,
                    transaction_type=transaction_type,
                    entry_price=ltp,
                    quantity=quantity,
                    status='PENDING_ENTRY',
                    strategy='5EMA',
                    target_price=target,
                    stop_loss_price=stop_loss
                )
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today += 1
                else:
                    account_to_update.sell_trades_today += 1
                account_to_update.save(update_fields=['buy_trades_today', 'sell_trades_today'])
                self.account = account_to_update

            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )

            trade.entry_order_id = order_id
            trade.save(update_fields=['entry_order_id'])
            self.redis_client.sadd(self.traded_symbols_key, symbol)
            logger.info(f"5EMA ({self.account.user.username}): ENTRY PLACED for {symbol}, Order ID: {order_id}, Target: {target:.2f}, Stop Loss: {stop_loss:.2f}")

        except TokenException as e:
            logger.critical(f"5EMA ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. {e}")
            self.is_running = False
            self._handle_failed_placement(trade, transaction_type, reason="TokenException")
        except (GeneralException, OrderException) as e:
            logger.error(f"5EMA ({self.account.user.username}): Broker error on placing order for {symbol}: {e}")
            self._handle_failed_placement(trade, transaction_type, reason="BrokerException")
        except Exception as e:
            logger.error(f"5EMA ({self.account.user.username}): Unhandled error on placing order for {symbol}: {e}", exc_info=True)
            self._handle_failed_placement(trade, transaction_type, reason="UnhandledException")

    def _handle_failed_placement(self, trade, transaction_type, reason=""):
        logger.warning(f"5EMA ({self.account.user.username}): Rolling back failed {transaction_type} trade. Reason: {reason}")
        try:
            with transaction.atomic():
                if trade and trade.id:
                    trade_to_fail = AlgoTrade.objects.get(id=trade.id)
                    trade_to_fail.status = 'FAILED'
                    trade_to_fail.save()
                account_to_update = Account.objects.select_for_update().get(id=self.account.id)
                if transaction_type == 'BUY':
                    account_to_update.buy_trades_today = max(0, account_to_update.buy_trades_today - 1)
                else:
                    account_to_update.sell_trades_today = max(0, account_to_update.sell_trades_today - 1)
                account_to_update.save()
                self.account = account_to_update

            today_str = datetime.now(IST).date().isoformat()
            self.redis_client.decr(f"trade_count_5ema:{self.account.id}:{today_str}:{transaction_type}")
            if trade and trade.symbol:
                self.redis_client.srem(self.monitored_symbols_key, trade.symbol)
                self.redis_client.srem(self.traded_symbols_key, trade.symbol)
        except Exception as e:
            logger.critical(f"5EMA ({self.account.user.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

    @transaction.atomic
    def reconcile_trades(self):
        pending_trades = AlgoTrade.objects.select_for_update().filter(
            account=self.account, strategy='5EMA', status__in=['PENDING_ENTRY', 'PENDING_EXIT']
        )
        if not pending_trades.exists():
            return
        logger.info(f"5EMA ({self.account.user.username}): Starting reconciliation sweep for {pending_trades.count()} pending trades.")
        for trade in pending_trades:
            order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id
            if not order_id:
                logger.warning(f"5EMA ({self.account.user.username}): Trade {trade.id} status={trade.status} but no order_id found. Setting to FAILED.")
                trade.status = 'FAILED'
                trade.save()
                continue
            try:
                time.sleep(2.0 / 10)  # API throttling
                order_history = self.kite.order_history(order_id)
                last_order = order_history[-1] if order_history else {}
                if trade.status == 'PENDING_ENTRY':
                    if last_order.get('status') == 'COMPLETE':
                        filled_quantity = last_order.get('filled_quantity', 0)
                        if filled_quantity > 0:
                            trade.status = 'OPEN'
                            trade.entry_price = last_order['average_price']
                            trade.quantity = min(trade.quantity, filled_quantity)
                            trade.save()
                            self.open_trades[trade.id] = trade
                            self.redis_client.srem(self.monitored_symbols_key, trade.symbol)
                            logger.info(f"5EMA ({self.account.user.username}): ENTRY reconciled to OPEN for {trade.symbol}.")
                        else:
                            self._handle_failed_placement(trade, trade.transaction_type, reason="Order COMPLETE but filled quantity is zero.")
                    elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                        self._handle_failed_placement(trade, trade.transaction_type, reason=f"Order {last_order.get('status')} on entry.")
                elif trade.status == 'PENDING_EXIT':
                    if last_order.get('status') == 'COMPLETE':
                        filled_quantity = last_order.get('filled_quantity', 0)
                        if filled_quantity > 0:
                            trade.status = 'CLOSED'
                            trade.exit_price = last_order['average_price']
                            trade.exit_time = timezone.now()
                            pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                            trade.pnl = pnl
                            trade.save()
                            self.redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                            self.open_trades.pop(trade.id, None)
                            self.redis_client.srem(self.traded_symbols_key, trade.symbol)
                            pipe = self.redis_client.pipeline()
                            pipe.srem(self.exiting_trades_key, trade.id)
                            pipe.delete(f"exit_lock_{trade.id}")
                            pipe.execute()
                            logger.info(f"5EMA ({self.account.user.username}): EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
                        else:
                            trade.status = 'OPEN'
                            trade.exit_order_id = None
                            trade.save()
                            self.redis_client.srem(self.exiting_trades_key, trade.id)
                            self.redis_client.delete(f"exit_lock_{trade.id}")
                            logger.warning(f"5EMA ({self.account.user.username}): EXIT order completed with 0 fill. Reverted {trade.symbol} to OPEN.")
                    elif last_order.get('status') in ['REJECTED', 'CANCELLED']:
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                        self.redis_client.srem(self.exiting_trades_key, trade.id)
                        self.redis_client.delete(f"exit_lock_{trade.id}")
                        logger.warning(f"5EMA ({self.account.user.username}): EXIT order {last_order.get('status')}. Reverted {trade.symbol} to OPEN.")
            except TokenException as e:
                logger.critical(f"5EMA ({self.account.user.username}): TOKEN EXPIRED during reconcile. Stopping thread. {e}")
                self.is_running = False
                break
            except Exception as e:
                logger.error(f"5EMA ({self.account.user.username}): Reconcile error for trade {trade.id}: {e}", exc_info=True)

    def monitor_trades(self):
        try:
            open_trades_list = list(self.open_trades.values())
            if not open_trades_list:
                return
            live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
            if not live_ohlc_data:
                logger.warning(f"5EMA ({self.account.user.username}): Could not fetch live_ohlc_data from Redis for monitoring.")
                return
            unrealized_pnl = 0
            exiting_trade_ids = self._get_redis_set(self.exiting_trades_key)
            for trade in open_trades_list:
                stock_data = live_ohlc_data.get(trade.symbol)
                ltp = stock_data.get('ltp') if stock_data else trade.entry_price
                pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                unrealized_pnl += pnl
                if str(trade.id) in exiting_trade_ids:
                    continue
                if stock_data:
                    self.monitor_stock_exit(trade, stock_data)
            self._check_pnl_exit_conditions(unrealized_pnl)
        except Exception as e:
            logger.error(f"5EMA ({self.account.user.username}): Error in monitor_trades: {e}", exc_info=True)

    def _check_pnl_exit_conditions(self, unrealized_pnl):
        if not self.account.pnl_exit_enabled:
            return
        realized_pnl = float(self.redis_client.get(self.daily_pnl_key) or 0.0)
        closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
        total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
        net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage
        profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100)
        stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100)
        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})"
            logger.warning(f"5EMA ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
            self.redis_client.sadd(self.limit_reached_key, 'TOTAL')
            for trade in list(self.open_trades.values()):
                self.exit_trade(trade, "Daily P&L Limit")

    def monitor_stock_exit(self, trade, stock_data):
        try:
            stock_ltp = stock_data.get('ltp')
            if trade.transaction_type == 'BUY':
                if stock_ltp >= trade.target_price:
                    self.exit_trade(trade, "Target Hit")
                elif stock_ltp <= trade.stop_loss_price:
                    self.exit_trade(trade, "Stop Loss Hit")
            else:
                if stock_ltp <= trade.target_price:
                    self.exit_trade(trade, "Target Hit")
                elif stock_ltp >= trade.stop_loss_price:
                    self.exit_trade(trade, "Stop Loss Hit")
        except Exception as e:
            logger.error(f"5EMA ({self.account.user.username}): Error in monitor_stock_exit for {trade.symbol}: {e}", exc_info=True)

    def exit_trade(self, trade, reason=""):
        lock_key = f"exit_lock_5ema_{trade.id}"
        if self.redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                self.redis_client.sadd(self.exiting_trades_key, trade.id)
                exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
                with transaction.atomic():
                    trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    if trade_to_update.status != 'OPEN':
                        logger.warning(f"5EMA ({self.account.user.username}): Skipping exit for {trade.symbol}. Status is already {trade_to_update.status}")
                        self.redis_client.srem(self.exiting_trades_key, trade.id)
                        self.redis_client.delete(lock_key)
                        return
                    order_id = self.place_order_with_retry(
                        variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                        tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                        quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                        order_type=self.kite.ORDER_TYPE_MARKET
                    )
                    trade_to_update.status = 'PENDING_EXIT'
                    trade_to_update.exit_order_id = order_id
                    trade_to_update.save()
                    logger.info(f"5EMA ({self.account.user.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
            except AlgoTrade.DoesNotExist:
                logger.error(f"5EMA ({self.account.user.username}): Trade ID {trade.id} not found in DB for exit.")
                self.open_trades.pop(trade.id, None)
                self.redis_client.delete(lock_key)
            except Exception as e:
                logger.error(f"5EMA ({self.account.user.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
                self.redis_client.srem(self.exiting_trades_key, trade.id)
                self.redis_client.delete(lock_key)

    def run(self):
        if not self.is_running:
            return
        logger.info(f"5EMA: Starting 5 EMA strategy thread for user {self.account.user.username}")
        while self.is_running:
            try:
                now_ts = time.time()
                self.daily_reset()
                if now_ts - self.last_settings_refresh_time > 60:
                    self.account.refresh_from_db()
                    self.last_settings_refresh_time = now_ts
                if now_ts - self.last_reconcile_time >= 3:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts
                if is_trading_window_open(self.account):
                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    today_traded_symbols = self._get_redis_set(self.traded_symbols_key)
                    limit_flags = self._get_redis_set(self.limit_reached_key)
                    self.check_for_signals(today_traded_symbols, limit_flags, circuit_limits)
                self.monitor_trades()
                time.sleep(getattr(settings, 'ALGO_LOOP_INTERVAL', 0.1))
            except Account.DoesNotExist:
                logger.error(f"5EMA ({self.account.user.username}): Account no longer exists. Stopping thread.")
                self.is_running = False
            except Exception as e:
                logger.critical(f"5EMA ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
                self.is_running = False
        logger.info(f"5EMA: Stopping 5 EMA strategy thread for user {self.account.user.username}")