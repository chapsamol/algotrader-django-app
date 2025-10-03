# # # # # import json
# # # # # import redis
# # # # # import ssl
# # # # # import logging
# # # # # import math
# # # # # import time
# # # # # import calendar
# # # # # import threading
# # # # # import uuid
# # # # # import os
# # # # # from datetime import datetime, timedelta, date, time as dt_time
# # # # # from io import StringIO
# # # # # from collections import defaultdict

# # # # # import pytz
# # # # # from django.conf import settings
# # # # # from django.db import transaction
# # # # # from django.utils import timezone
# # # # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # # # # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type

# # # # # from .models import Account, AlgoTrade
# # # # # from .utils import (
# # # # #     is_market_open, get_kite, get_strike_step, send_telegram_message,
# # # # #     round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
# # # # # )

# # # # # ot_logger = logging.getLogger(__name__)
# # # # # redis_client = get_redis_connection()
# # # # # # --- Timezone ---
# # # # # IST = pytz.timezone('Asia/Kolkata')

# # # # # # --- Constants ---
# # # # # MAX_CHASES = 25 # The number of times to chase an unfilled order
# # # # # DAYS_FOR_EXPIRY_ROLLOVER = 3
# # # # # AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# # # # # ORDER_PADDING_PCT = 0.05 # 5% padding for aggressive limit orders
# # # # # # FIX: Decreased lock timeout for greater concurrency
# # # # # LOCK_TIMEOUT_SECONDS = 10
# # # # # API_RECONCILIATION_INTERVAL_MINUTES = 5

# # # # # def json_date_converter(o):
# # # # #     """Converts date objects to ISO 8601 string format for JSON serialization."""
# # # # #     if isinstance(o, date):
# # # # #         return o.isoformat()
# # # # #     raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


# # # # # def cache_nfo_instruments_for_day():
# # # # #     """Fetches all NFO instruments and caches them in Redis for fast access by trading clients."""
# # # # #     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
# # # # #     try:
# # # # #         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# # # # #         if not master_account:
# # # # #             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
# # # # #             return

# # # # #         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
# # # # #         kite = get_kite(master_account)
# # # # #         nfo_list = kite.instruments("NFO")

# # # # #         structured_instruments = defaultdict(list)
# # # # #         for inst in nfo_list:
# # # # #             if 'expiry' in inst and isinstance(inst['expiry'], date):
# # # # #                 inst['expiry'] = inst['expiry'].isoformat()
            
# # # # #             underlying = inst.get('name')
# # # # #             if underlying:
# # # # #                 structured_instruments[underlying].append(inst)

# # # # #         if structured_instruments:
# # # # #             redis_client.set('nfo_instrument_cache', json.dumps(structured_instruments), ex=86400)
# # # # #             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
# # # # #         else:
# # # # #             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
# # # # #     except Exception as e:
# # # # #         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# # # # # class OptionsTradingClient:
# # # # #     """
# # # # #     Manages all live options trading logic for a single user account.
# # # # #     Refactored for stability with atomic transactions and an aggressive order chaser.
# # # # #     """
# # # # #     def __init__(self, account):
# # # # #         self.account = account
# # # # #         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
# # # # #         self.kite = get_kite(account)
# # # # #         self.is_running = True
# # # # #         self.lock = threading.Lock()
# # # # #         self.nfo_instruments = {}
# # # # #         self.nfo_lookup_map = {}
# # # # #         self.open_trades_cache = {}
# # # # #         self.last_settings_refresh = time.time()
# # # # #         self.last_watermark_update_time = time.time()
# # # # #         self.last_api_reconciliation_time = time.time()
# # # # #         self.api_reconciliation_interval_minutes = API_RECONCILIATION_INTERVAL_MINUTES

# # # # #         today_str = datetime.now(IST).date().isoformat()
# # # # #         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
# # # # #         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
# # # # #         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
# # # # #         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
# # # # #         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
# # # # #         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
# # # # #         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
# # # # #         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
# # # # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        
# # # # #         self.redis_pubsub = redis_client.pubsub()
# # # # #         self.order_update_channel = f"order_updates:{self.account.id}"
# # # # #         self.websocket_pubsub_channel = 'subscribe_tokens' # Channel used by FnoTickerManager for dynamic tokens

# # # # #         try:
# # # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
# # # # #             if not redis_client:
# # # # #                 raise ConnectionError("Redis client unavailable.")
# # # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Redis connection successful.")

# # # # #             if not all([
# # # # #                 self.account.option_wallet and self.account.option_wallet > 0,
# # # # #                 self.account.option_lots and self.account.option_lots > 0,
# # # # #                 self.account.option_max_total_trades and self.account.option_max_total_trades > 0
# # # # #             ]):
# # # # #                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
# # # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Account configuration validated.")

# # # # #             if not self._load_nfo_instruments_from_cache():
# # # # #                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
            
# # # # #             self._sync_option_trade_and_pnl_from_db()
# # # # #             self.load_open_trades()
            
# # # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
# # # # #             self.is_running = False

# # # # #     def _load_nfo_instruments_from_cache(self):
# # # # #         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
# # # # #         try:
# # # # #             nfo_cache_raw = redis_client.get('nfo_instrument_cache')
# # # # #             if nfo_cache_raw:
# # # # #                 if isinstance(nfo_cache_raw, bytes):
# # # # #                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
# # # # #                 self.nfo_instruments = json.loads(nfo_cache_raw)

# # # # #                 self.nfo_lookup_map = {}
# # # # #                 for underlying, contracts in self.nfo_instruments.items():
# # # # #                     for inst in contracts:
# # # # #                         tradingsymbol = inst.get('tradingsymbol')
# # # # #                         if tradingsymbol:
# # # # #                             # Store entire instrument dict, ensuring token is present
# # # # #                             if inst.get('instrument_token') or inst.get('token'):
# # # # #                                 self.nfo_lookup_map[tradingsymbol] = inst
                
# # # # #                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
# # # # #                 return True
# # # # #             else:
# # # # #                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
# # # # #                 return False
# # # # #         except (redis.RedisError, json.JSONDecodeError) as e:
# # # # #             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
# # # # #             return False
# # # # #         except Exception as e:
# # # # #             ot_logger.exception(f"NFO_LOAD ({self.username}): An unexpected error occurred while loading NFO instruments: {e}")
# # # # #             return False

# # # # #     def _subscribe_open_trade_token(self, symbol):
# # # # #         """
# # # # #         NEW: Publishes the token of a newly opened trade to the FnoTickerManager,
# # # # #         ensuring it is permanently subscribed and monitored.
# # # # #         """
# # # # #         inst = self.nfo_lookup_map.get(symbol)
# # # # #         token = None
# # # # #         if inst:
# # # # #             # Use safe_int to ensure token is proper integer type for WebSocket subscription
# # # # #             token = safe_int(inst.get('instrument_token') or inst.get('token'))

# # # # #         if token:
# # # # #             try:
# # # # #                 # The data must be a JSON array of tokens (as expected by FnoTickerManager)
# # # # #                 redis_client.publish(self.websocket_pubsub_channel, json.dumps([token]))
# # # # #                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
# # # # #             except Exception as e:
# # # # #                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
# # # # #         else:
# # # # #             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}. Cannot ensure monitoring.")

# # # # #     def _listen_for_order_updates(self):
# # # # #         """
# # # # #         Runs in a separate thread, listening to Redis Pub/Sub for real-time
# # # # #         order updates and triggering instant reconciliation. This is the main event-driven pipeline.
# # # # #         """
# # # # #         try:
# # # # #             self.redis_pubsub.subscribe(self.order_update_channel)
# # # # #             ot_logger.info(f"PUBSUB ({self.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            
# # # # #             for message in self.redis_pubsub.listen():
# # # # #                 if message['type'] == 'message':
# # # # #                     order_data = json.loads(message['data'])
# # # # #                     order_id = order_data.get('order_id')
# # # # #                     order_status = order_data.get('status')
                    
# # # # #                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

# # # # #                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    
# # # # #                     if trade_to_reconcile:
# # # # #                         with self.lock:
# # # # #                             if trade_to_reconcile.status == 'PENDING_ENTRY' and order_status == 'COMPLETE':
# # # # #                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# # # # #                             elif trade_to_reconcile.status == 'PENDING_EXIT' and order_status == 'COMPLETE':
# # # # #                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

# # # # #     # FIX: Lock functions now take a lock_type to create distinct keys
# # # # #     def _acquire_symbol_lock(self, symbol, lock_type):
# # # # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # # # #         return redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)

# # # # #     def _release_symbol_lock(self, symbol, lock_type):
# # # # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # # # #         redis_client.delete(lock_key)

# # # # #     @transaction.atomic
# # # # #     def _reconcile_entry_from_event(self, trade_id, order_data):
# # # # #         # FIX: Acquire the entry lock
# # # # #         if not self._acquire_symbol_lock(trade_id, 'entry'):
# # # # #             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # # # #             return

# # # # #         trade = None
# # # # #         try:
# # # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # # #             last_order_status = order_data.get('status')
            
# # # # #             if last_order_status == 'COMPLETE':
# # # # #                 filled_quantity = order_data.get('filled_quantity', 0)
# # # # #                 if filled_quantity > 0:
# # # # #                     trade.status = 'OPEN'
# # # # #                     trade.entry_price = order_data['average_price']
# # # # #                     if filled_quantity < trade.quantity:
# # # # #                         trade.quantity = filled_quantity
# # # # #                     trade.high_water_mark = trade.entry_price
# # # # #                     trade.low_water_mark = trade.entry_price
# # # # #                     trade.save()
# # # # #                     self.open_trades_cache[trade.id] = trade
# # # # #                     ot_logger.info(f"OPTIONS ({self.username}): Reconciled entry to OPEN for {trade.symbol} from event. Starting live monitoring.")
# # # # #                     # CRITICAL FIX: Ensure WebSocket subscribes to this new open trade's token
# # # # #                     self._subscribe_open_trade_token(trade.symbol) 
# # # # #                 else:
# # # # #                     self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')
# # # # #             elif last_order_status in ['REJECTED', 'CANCELLED']:
# # # # #                 self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')
# # # # #         except AlgoTrade.DoesNotExist:
# # # # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found in DB.")
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
# # # # #         finally:
# # # # #             # FIX: Release the entry lock
# # # # #             if trade:
# # # # #                 self._release_symbol_lock(trade.id, 'entry')

# # # # #     @transaction.atomic
# # # # #     def _reconcile_exit_from_event(self, trade_id, order_data):
# # # # #         # FIX: Acquire the exit lock
# # # # #         if not self._acquire_symbol_lock(trade_id, 'exit'):
# # # # #             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # # # #             return

# # # # #         trade = None
# # # # #         try:
# # # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # # #             last_order_status = order_data.get('status')

# # # # #             if last_order_status == 'COMPLETE':
# # # # #                 trade.status = 'CLOSED'
# # # # #                 trade.exit_price = order_data['average_price']
# # # # #                 trade.exit_time = timezone.now()
# # # # #                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# # # # #                 trade.pnl = pnl
# # # # #                 trade.save()
                
# # # # #                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                
# # # # #                 self.open_trades_cache.pop(trade.id, None)
# # # # #                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol} from event.")
# # # # #                 redis_client.srem(self.exiting_trades_key, trade.id)

# # # # #             elif last_order_status in ['REJECTED', 'CANCELLED']:
# # # # #                 trade.status = 'OPEN'
# # # # #                 trade.exit_order_id = None
# # # # #                 trade.save()
# # # # #                 self.open_trades_cache[trade.id] = trade
# # # # #                 ot_logger.warning(f"OPTIONS ({self.username}): Reconciled exit attempt for {trade.symbol} to OPEN from event.")
# # # # #                 redis_client.srem(self.exiting_trades_key, trade.id)
# # # # #         except AlgoTrade.DoesNotExist:
# # # # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found in DB.")
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
# # # # #         finally:
# # # # #             # FIX: Release the exit lock
# # # # #             if trade:
# # # # #                 self._release_symbol_lock(trade.id, 'exit')

# # # # #     def _handle_failed_placement(self, trade, option_type, reason=""):
# # # # #         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
# # # # #         try:
# # # # #             if trade and trade.id:
# # # # #                 trade.status = 'FAILED'
# # # # #                 trade.save()
# # # # #             self._update_account_trade_count(option_type, -1) 
# # # # #         except Exception as e:
# # # # #             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# # # # #     def auto_square_off(self):
# # # # #         """Squares off all open positions for the day."""
# # # # #         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions.")
# # # # #         for trade in list(self.open_trades_cache.values()):
# # # # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # # # #                 self.exit_trade(trade, "Auto Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)

# # # # #     def check_for_expiry_day_exit(self, live_ohlc_data):
# # # # #         """
# # # # #         Checks if any open positions are for the current month's expiry and
# # # # #         auto-squares them off if today is the expiry day.
# # # # #         """
# # # # #         today = datetime.now(IST).date()
# # # # #         for trade in list(self.open_trades_cache.values()):
# # # # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # # # #                 # Find the corresponding instrument details from the cache
# # # # #                 contract_details = self.nfo_lookup_map.get(trade.symbol)
# # # # #                 if not contract_details:
# # # # #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): No contract details found for {trade.symbol}. Skipping.")
# # # # #                     continue

# # # # #                 expiry_date_str = contract_details.get('expiry')
# # # # #                 if not expiry_date_str:
# # # # #                     continue

# # # # #                 try:
# # # # #                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
# # # # #                 except ValueError:
# # # # #                     ot_logger.error(f"EXPIRY_CHECK ({self.username}): Invalid expiry format for {trade.symbol}: {expiry_date_str}. Skipping.")
# # # # #                     continue
                
# # # # #                 if expiry_date == today:
# # # # #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off.")
# # # # #                     self.exit_trade(trade, "Expiry Day Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)


# # # # #     def run(self):
# # # # #         if not self.is_running:
# # # # #             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
# # # # #             return

# # # # #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# # # # #         order_listener_thread.start()

# # # # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
# # # # #         while self.is_running:
# # # # #             try:
# # # # #                 self.refresh_settings_periodically()
                
# # # # #                 if not self.account.is_option_trading_active:
# # # # #                     time.sleep(60)
# # # # #                     continue

# # # # #                 now_ist = datetime.now(IST)
# # # # #                 is_trading_day = now_ist.weekday() < 5
                
# # # # #                 if is_trading_day:
# # # # #                     if now_ist.time() >= AUTO_SQUARE_OFF_TIME:
# # # # #                         self.auto_square_off()

# # # # #                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
# # # # #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# # # # #                     if live_ohlc_data and live_nfo_ohlc_data:
# # # # #                         self.check_for_expiry_day_exit(live_ohlc_data)
# # # # #                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                        
# # # # #                     if now_ist.time() >= self.account.option_trading_start_time and now_ist.time() <= self.account.option_trading_end_time:
# # # # #                         if live_ohlc_data:
# # # # #                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

# # # # #                     self._periodic_api_reconcile()

# # # # #                 time.sleep(getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1))

# # # # #             except TokenException as e:
# # # # #                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
# # # # #                 self.is_running = False
# # # # #             except Exception as e:
# # # # #                 ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
# # # # #                 time.sleep(5)
        
# # # # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

# # # # #     @transaction.atomic
# # # # #     def _periodic_api_reconcile(self):
# # # # #         """
# # # # #         A low-frequency, API-based reconciliation check for stuck trades.
# # # # #         This is a failsafe and should not be relied upon for normal operation.
# # # # #         """
# # # # #         now = time.time()
# # # # #         if now - self.last_api_reconciliation_time < (60 * self.api_reconciliation_interval_minutes):
# # # # #             return

# # # # #         ot_logger.warning(f"OPTIONS ({self.username}): Running periodic API reconciliation for stuck trades...")
        
# # # # #         # Query the database directly to get the ground truth
# # # # #         stuck_trades_db = AlgoTrade.objects.filter(
# # # # #             account=self.account,
# # # # #             status__in=['PENDING_ENTRY', 'PENDING_EXIT'],
# # # # #             trade_type='OPTION'
# # # # #         )
        
# # # # #         if not stuck_trades_db.exists():
# # # # #             ot_logger.info(f"PERIODIC_RECONCILE ({self.username}): No stuck trades found in the database.")
# # # # #             self.last_api_reconciliation_time = now
# # # # #             return

# # # # #         for trade in stuck_trades_db:
# # # # #             # FIX: Use the specific entry/exit lock
# # # # #             lock_type = 'entry' if trade.status == 'PENDING_ENTRY' else 'exit'
# # # # #             if not self._acquire_symbol_lock(trade.id, lock_type):
# # # # #                 ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Could not acquire {lock_type} lock for trade {trade.id}. Skipping.")
# # # # #                 continue
            
# # # # #             try:
# # # # #                 # Use a small sleep to prevent overwhelming the API on multiple stuck trades
# # # # #                 time.sleep(1) 
                
# # # # #                 if trade.status == 'PENDING_ENTRY' and trade.entry_order_id:
# # # # #                     ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_ENTRY trade {trade.id} for {trade.symbol}. Reconciling via API.")
# # # # #                     order_history = self.kite.order_history(trade.entry_order_id)
# # # # #                     last_order = order_history[-1] if order_history else {}
# # # # #                     if last_order:
# # # # #                         self._reconcile_entry_from_event(trade.id, last_order)
# # # # #                     else:
# # # # #                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No order history found for entry order {trade.entry_order_id}. Marking as FAILED.")
# # # # #                         self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')

# # # # #                 elif trade.status == 'PENDING_EXIT' and trade.exit_order_id:
# # # # #                     ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_EXIT trade {trade.id} for {trade.symbol}. Reconciling via API.")
# # # # #                     order_history = self.kite.order_history(trade.exit_order_id)
# # # # #                     last_order = order_history[-1] if order_history else {}
# # # # #                     if last_order:
# # # # #                         self._reconcile_exit_from_event(trade.id, last_order)
# # # # #                     else:
# # # # #                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No order history found for exit order {trade.exit_order_id}. Re-attempting market exit.")
# # # # #                         self.exit_trade(trade, "Re-attempting stuck exit", self.kite.ORDER_TYPE_MARKET)

# # # # #             except Exception as e:
# # # # #                 ot_logger.error(f"PERIODIC_RECONCILE ({self.username}): Error during API reconciliation for trade {trade.id}: {e}")
# # # # #             finally:
# # # # #                 # FIX: Release the specific lock
# # # # #                 self._release_symbol_lock(trade.id, lock_type)

# # # # #         self.last_api_reconciliation_time = now

# # # # #     def refresh_settings_periodically(self):
# # # # #         if time.time() - self.last_settings_refresh > 60:
# # # # #             ot_logger.info(f"SETTINGS_REFRESH ({self.username}): Refreshing account settings from DB.")
# # # # #             self.account.refresh_from_db()
# # # # #             self.last_settings_refresh = time.time()

# # # # #     def _sync_option_trade_and_pnl_from_db(self):
# # # # #         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
# # # # #         today = datetime.now(IST).date()
# # # # #         self.account.refresh_from_db()

# # # # #         if self.account.option_last_trade_date != today:
# # # # #             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
# # # # #             self.account.option_last_trade_date = today
# # # # #             self.account.option_call_trades_today = 0
# # # # #             self.account.option_put_trades_today = 0
# # # # #             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
# # # # #             redis_client.delete(self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key)
# # # # #             redis_client.set(self.daily_pnl_key, 0, ex=86400)
# # # # #         else:
# # # # #             ot_logger.info(f"SYNC ({self.username}): Same trading day. Calculating realized P&L from DB.")
# # # # #             today_start = IST.localize(datetime.combine(today, dt_time.min))
# # # # #             closed_pnl = sum(t.pnl for t in AlgoTrade.objects.filter(
# # # # #                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
# # # # #             ) if t.pnl is not None)
# # # # #             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
# # # # #             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

# # # # #         pipe = redis_client.pipeline()
# # # # #         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:CE", self.account.option_call_trades_today)
# # # # #         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:PE", self.account.option_put_trades_today)
# # # # #         pipe.setnx(self.wallet_key, self.account.option_wallet)
# # # # #         pipe.expire(self.wallet_key, 86400)
# # # # #         pipe.execute()
# # # # #         ot_logger.info(f"SYNC ({self.username}): Redis state updated. CE Trades: {self.account.option_call_trades_today}, PE Trades: {self.account.option_put_trades_today}.")

# # # # #     def load_open_trades(self):
# # # # #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loading open/pending trades from DB.")
# # # # #         # FIX: Also load trades in PENDING_ENTRY status on startup
# # # # #         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
# # # # #         self.open_trades_cache = {}
# # # # #         for trade in open_trades:
# # # # #             if trade.status == 'OPEN' and not trade.high_water_mark:
# # # # #                 trade.high_water_mark = trade.entry_price
# # # # #             self.open_trades_cache[trade.id] = trade
# # # # #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

# # # # #     def _find_best_option_contract(self, stock_data, option_type):
# # # # #         underlying_symbol = stock_data['symbol']
# # # # #         ltp = stock_data['ltp']
# # # # #         ot_logger.debug(f"FIND_CONTRACT ({self.username}): For {underlying_symbol} at LTP {ltp}, type {option_type}.")
        
# # # # #         contracts = self.nfo_instruments.get(underlying_symbol, [])
        
# # # # #         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
        
# # # # #         if not contracts:
# # # # #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} of type {option_type}.")
# # # # #             return None, None

# # # # #         today = datetime.now(IST).date()
        
# # # # #         selected_expiry = None
# # # # #         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))

# # # # #         for expiry in all_expiries:
# # # # #             if expiry >= today:
# # # # #                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
# # # # #                 if contracts_at_expiry:
# # # # #                     if expiry == today and (expiry - today).days <= DAYS_FOR_EXPIRY_ROLLOVER:
# # # # #                         ot_logger.info(f"FIND_CONTRACT ({self.username}): Today is expiry day ({expiry.isoformat()}). Skipping to next available contracts.")
# # # # #                         continue
# # # # #                     selected_expiry = expiry
# # # # #                     break
        
# # # # #         if not selected_expiry:
# # # # #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No future expiries found for {underlying_symbol}.")
# # # # #             return None, None
        
# # # # #         selected_expiry_str = selected_expiry.isoformat()
# # # # #         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
# # # # #         strike_step = get_strike_step(ltp)
# # # # #         strike_pct = self.account.option_strike_percentage / 100.0
# # # # #         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
# # # # #         target_strike = round(target_price / strike_step) * strike_step
# # # # #         ot_logger.info(f"FIND_CONTRACT ({self.username}): Found nearest expiry: {selected_expiry}. Target price: {target_price:.2f}, Target strike: {target_strike:.2f}")
        
# # # # #         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
# # # # #         if best_match:
# # # # #             lot_size = best_match.get('lot_size') or 1
# # # # #             ot_logger.info(f"FIND_CONTRACT ({self.username}): Best match found: {best_match.get('tradingsymbol')} (strike {best_match.get('strike')}). Target strike {target_strike}. lot_size={lot_size}")
# # # # #             return best_match.get('tradingsymbol'), int(lot_size)
# # # # #         else:
# # # # #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} on expiry {selected_expiry}.")
# # # # #             return None, None

# # # # #     def _calculate_order_details(self, option_symbol, lot_size):
# # # # #         """
# # # # #         NEW: Uses a padded limit order to ensure an aggressive entry.
# # # # #         """
# # # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')

# # # # #         if not market_depth or not market_depth[0].get('price'):
# # # # #             raise ValueError(f"Illiquid contract: {option_symbol}")
        
# # # # #         best_ask_price = market_depth[0]['price']
# # # # #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# # # # #         limit_price = round_to_tick(padded_price)

# # # # #         required_capital = best_ask_price * lot_size * self.account.option_lots
# # # # #         ot_logger.debug(f"CALC_DETAILS ({self.username}): For {option_symbol}, Best Ask: {best_ask_price}, Padded Limit: {limit_price}, Capital: {required_capital}")
# # # # #         return limit_price, required_capital

# # # # #     def _has_sufficient_capital(self, required_capital, symbol):
# # # # #         wallet_val = float(redis_client.get(self.wallet_key) or 0)
# # # # #         has_capital = wallet_val >= required_capital
# # # # #         ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
# # # # #         if not has_capital:
# # # # #             ot_logger.warning(f"INSUFFICIENT_CAPITAL ({self.username}): For {symbol}.")
# # # # #         return has_capital

# # # # #     def _reserve_trade_slot(self, option_type, underlying_symbol):
# # # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # # #         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
# # # # #         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        
# # # # #         lua_script = """
# # # # #         local count = tonumber(redis.call('GET', KEYS[1]) or 0)
# # # # #         local res_count = redis.call('SCARD', KEYS[2])
# # # # #         if (count + res_count) < tonumber(ARGV[1]) then
# # # # #             redis.call('SADD', KEYS[2], ARGV[2])
# # # # #             redis.call('EXPIRE', KEYS[2], 300)
# # # # #             return 1
# # # # #         end; return 0
# # # # #         """
# # # # #         reservation_id = uuid.uuid4().hex
# # # # #         if bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id)):
# # # # #             ot_logger.info(f"RESERVE_SLOT ({self.username}): Reserved slot for {underlying_symbol} ({option_type}), ID: {reservation_id}")
# # # # #             return reservation_id
# # # # #         else:
# # # # #             ot_logger.warning(f"RESERVE_SLOT_FAILED ({self.username}): {option_type} trade limit reached, cannot reserve slot.")
# # # # #             return None

# # # # #     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
# # # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # # #         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
        
# # # # #         lua_script = """
# # # # #         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
# # # # #             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
# # # # #         end; return 0
# # # # #         """
# # # # #         if bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id)):
# # # # #             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

# # # # #     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
# # # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # # #         if redis_client.srem(res_key, reservation_id):
# # # # #             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

# # # # #     def _safe_decr_trade_count(self, option_type):
# # # # #         key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
# # # # #         ot_logger.debug(f"DECR_COUNT ({self.username}): Atomically decrementing Redis count for {key}.")
# # # # #         redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

# # # # #     def _update_account_trade_count(self, option_type, increment):
# # # # #         ot_logger.info(f"UPDATE_DB_COUNT ({self.username}): Updating DB trade count for {option_type} by {increment}.")
# # # # #         try:
# # # # #             with transaction.atomic():
# # # # #                 acc = Account.objects.select_for_update().get(id=self.account.id)
# # # # #                 if option_type == 'CE':
# # # # #                     acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
# # # # #                 else:
# # # # #                     acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
# # # # #                 acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
# # # # #             self.account = acc
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")
            
# # # # #     # FIX: Re-implemented exit_trade to use a limit order by default.
# # # # #     def exit_trade(self, trade, reason="", exit_order_type=None):
# # # # #         """Places an exit order for a trade."""
# # # # #         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
# # # # #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# # # # #             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
# # # # #             return

# # # # #         try:
# # # # #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            
# # # # #             with transaction.atomic():
# # # # #                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # # #                 if trade_to_update.status != 'OPEN':
# # # # #                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
# # # # #                     return
                
# # # # #                 # Use a market order only if explicitly requested (e.g., for auto-square-off)
# # # # #                 if exit_order_type == self.kite.ORDER_TYPE_MARKET:
# # # # #                     order_id = self.place_order_with_retry(
# # # # #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # # #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # # #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # # #                         order_type=self.kite.ORDER_TYPE_MARKET
# # # # #                     )
# # # # #                 else:
# # # # #                     # Default to a padded limit order for safe exits
# # # # #                     exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=True)
# # # # #                     order_id = self.place_order_with_retry(
# # # # #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # # #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # # #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # # #                         order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# # # # #                     )

# # # # #                 trade_to_update.status = 'PENDING_EXIT'
# # # # #                 trade_to_update.exit_order_id = order_id
# # # # #                 trade_to_update.save()
                
# # # # #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# # # # #                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
# # # # #         except AlgoTrade.DoesNotExist:
# # # # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
# # # # #             self.open_trades_cache.pop(trade.id, None)
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# # # # #             redis_client.srem(self.exiting_trades_key, trade.id)
# # # # #         finally:
# # # # #             self._release_symbol_lock(trade.id, 'exit')

# # # # #     def monitor_and_manage_trades(self, live_quotes):
# # # # #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # # # #         if not open_trades:
# # # # #             ot_logger.debug(f"MONITOR ({self.username}): No open trades to monitor.")
# # # # #             return

# # # # #         for trade in open_trades:
# # # # #             ltp_data = live_quotes.get(trade.symbol)
# # # # #             if ltp_data and ltp_data['ltp'] > 0:
# # # # #                 self.check_exit_conditions(trade, ltp_data)
        
# # # # #         self._batch_update_watermarks()

# # # # #     def check_exit_conditions(self, trade, ltp_data):
# # # # #         """
# # # # #         Monitors a single trade for all exit conditions and places an exit order if a condition is met.
# # # # #         """
# # # # #         ltp = ltp_data.get('ltp', trade.entry_price)
# # # # #         if ltp <= 0:
# # # # #             ot_logger.warning(f"EXIT_CHECK ({self.username}): Skipping exit check for {trade.symbol} due to zero LTP. Last price: {trade.entry_price}")
# # # # #             return

# # # # #         ot_logger.info(
# # # # #             f"EXIT_CHECK ({self.username}): Monitoring trade {trade.id} ({trade.symbol}). "
# # # # #             f"LTP: {ltp:.2f}, Entry: {trade.entry_price:.2f}, HWM: {trade.high_water_mark:.2f}, LWM: {trade.low_water_mark:.2f}"
# # # # #             )

# # # # #         exit_triggered = False
# # # # #         reason = ""

# # # # #         if trade.transaction_type == 'BUY':
# # # # #             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
# # # # #             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
# # # # #             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
# # # # #             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
            
# # # # #             ot_logger.info(
# # # # #                 f"EXIT_CHECK ({self.username}): BUY trade conditions for {trade.symbol}. "
# # # # #                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
# # # # #             )
            
# # # # #             if ltp >= target_price:
# # # # #                 exit_triggered = True
# # # # #                 reason = "Target Hit"
# # # # #             elif ltp <= stop_loss_price:
# # # # #                 exit_triggered = True
# # # # #                 reason = "Stop Loss Hit"
# # # # #             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark:
# # # # #                 exit_triggered = True
# # # # #                 reason = "Trailing SL Hit"
        
# # # # #         else: # SELL
# # # # #             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
# # # # #             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
# # # # #             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
# # # # #             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)

# # # # #             ot_logger.info(
# # # # #                 f"EXIT_CHECK ({self.username}): SELL trade conditions for {trade.symbol}. "
# # # # #                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
# # # # #             )

# # # # #             if ltp <= target_price:
# # # # #                 exit_triggered = True
# # # # #                 reason = "Target Hit"
# # # # #             elif ltp >= stop_loss_price:
# # # # #                 exit_triggered = True
# # # # #                 reason = "Stop Loss Hit"
# # # # #             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark:
# # # # #                 exit_triggered = True
# # # # #                 reason = "Trailing SL Hit"
        
# # # # #         if exit_triggered:
# # # # #             self.exit_trade(trade, reason, self.kite.ORDER_TYPE_MARKET)


# # # # #     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
# # # # #         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
# # # # #         traded_today = self._get_redis_set(self.traded_symbols_key)
# # # # #         now_time = datetime.now(IST).time()

# # # # #         call_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE"
# # # # #         put_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        
# # # # #         call_trades_today = int(redis_client.get(call_count_key) or 0)
# # # # #         put_trades_today = int(redis_client.get(put_count_key) or 0)

# # # # #         if (call_trades_today + put_trades_today) >= self.account.option_max_total_trades:
# # # # #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached. No new trades will be placed.")
# # # # #             return

# # # # #         LONG_PCT_THRESHOLD = 0.002
# # # # #         SHORT_PCT_THRESHOLD = -0.002
# # # # #         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008

# # # # #         if now_time >= self.account.option_call_start_time and call_trades_today < self.account.option_max_call_trades:
# # # # #             gainers = self._get_redis_json('fno_gainers', [])
# # # # #             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Retrieved {len(gainers)} top gainers from cash market.")
# # # # #             call_candidates = self._filter_candidates(gainers, 'CE')
# # # # #             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Found {len(call_candidates)} F&O call candidates after filtering.")
# # # # #             for stock in call_candidates:
# # # # #                 symbol = stock.get('symbol')
# # # # #                 if not symbol:
# # # # #                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
# # # # #                     continue
# # # # #                 if symbol in fno_stocks and symbol not in traded_today:
# # # # #                     data = live_ohlc_data.get(symbol)
# # # # #                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']):
# # # # #                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
# # # # #                         continue
                    
# # # # #                     open_price = data.get('open', 0)
# # # # #                     ltp = data.get('ltp', 0)
# # # # #                     high = data.get('high', 0)
# # # # #                     low = data.get('low', 0)
# # # # #                     volume = data.get('volume', 0)

# # # # #                     ot_logger.info(
# # # # #                         f"SCAN_SIGNALS ({self.username}): Checking BUY signal for {symbol} | "
# # # # #                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
# # # # #                     )

# # # # #                     if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD:
# # # # #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % > {LONG_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
# # # # #                         continue

# # # # #                     open_low_diff_ok = False
# # # # #                     if open_price > 0:
# # # # #                         try:
# # # # #                             open_low_diff_ok = ((open_price - low) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # # # #                         except Exception:
# # # # #                             open_low_diff_ok = False

# # # # #                     if (open_price == low or open_low_diff_ok) and ltp >= high and volume > 2500:
# # # # #                         limits = circuit_limits.get(symbol)
# # # # #                         if limits and ltp >= limits.get('upper', float('inf')):
# # # # #                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): BUY for {symbol} blocked. Price at upper circuit.")
# # # # #                             continue
                        
# # # # #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): All BUY conditions met for {symbol}. Initiating trade.")
# # # # #                         data['symbol'] = symbol
# # # # #                         self.initiate_trade(data, 'CE')
# # # # #                     else:
# # # # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): BUY conditions not met for {symbol}. "
# # # # #                                         f"Open==Low: {open_price==low}, "
# # # # #                                         f"LTP>=High: {ltp>=high}, "
# # # # #                                         f"Vol>2500: {volume>2500}")

# # # # #         if now_time >= self.account.option_put_start_time and put_trades_today < self.account.option_max_put_trades:
# # # # #             losers = self._get_redis_json('fno_losers', [])
# # # # #             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Retrieved {len(losers)} top losers from cash market.")
# # # # #             put_candidates = self._filter_candidates(losers, 'PE')
# # # # #             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Found {len(put_candidates)} F&O put candidates after filtering.")
# # # # #             for stock in put_candidates:
# # # # #                 symbol = stock.get('symbol')
# # # # #                 if not symbol:
# # # # #                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
# # # # #                     continue
# # # # #                 if symbol in fno_stocks and symbol not in traded_today:
# # # # #                     data = live_ohlc_data.get(symbol)
# # # # #                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']):
# # # # #                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
# # # # #                         continue
                    
# # # # #                     open_price = data.get('open', 0)
# # # # #                     ltp = data.get('ltp', 0)
# # # # #                     high = data.get('high', 0)
# # # # #                     low = data.get('low', 0)
# # # # #                     volume = data.get('volume', 0)
                    
# # # # #                     ot_logger.info(
# # # # #                         f"SCAN_SIGNALS ({self.username}): Checking SELL signal for {symbol} | "
# # # # #                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
# # # # #                     )

# # # # #                     if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD:
# # # # #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % < {SHORT_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
# # # # #                         continue

# # # # #                     open_high_diff_ok = False
# # # # #                     if open_price > 0:
# # # # #                         try:
# # # # #                             open_high_diff_ok = ((high - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # # # #                         except Exception:
# # # # #                             open_high_diff_ok = False

# # # # #                     # if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 2500:
# # # # #                     if volume > 2500 and ltp > 500:
# # # # #                         limits = circuit_limits.get(symbol)
# # # # #                         if limits and ltp <= limits.get('lower', -float('inf')):
# # # # #                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): SELL for {symbol} blocked. Price at lower circuit.")
# # # # #                             continue
# # # # #                         ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): All SELL conditions met for {symbol}. Initiating trade.")
# # # # #                         data['symbol'] = symbol
# # # # #                         self.initiate_trade(data, 'PE')
# # # # #                     else:
# # # # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): SELL conditions not met for {symbol}. "
# # # # #                                         f"Open==High: {open_price==high}, "
# # # # #                                         f"LTP<=Low: {ltp<=low}, "
# # # # #                                         f"Vol>2500: {volume>2500}")

# # # # #     def initiate_trade(self, stock_data, option_type):
# # # # #         """Places a new option trade after all conditions are met."""
# # # # #         underlying_symbol = stock_data['symbol']
# # # # #         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

# # # # #         # FIX: Use the specific entry lock
# # # # #         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
# # # # #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
# # # # #             return

# # # # #         reservation_id = None
# # # # #         trade = None

# # # # #         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
# # # # #         if not redis_client.sadd(monitored_key, underlying_symbol):
# # # # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): {underlying_symbol} is already being monitored. Skipping.")
# # # # #             self._release_symbol_lock(underlying_symbol, 'entry')
# # # # #             return

# # # # #         try:
# # # # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Reserving trade slot for {underlying_symbol}...")
# # # # #             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
# # # # #             if not reservation_id:
# # # # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Failed to reserve trade slot. Aborting trade for {underlying_symbol}.")
# # # # #                 return

# # # # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Finding best option contract for {underlying_symbol}...")
# # # # #             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
# # # # #             if not option_symbol:
# # # # #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Could not find a suitable option contract. Aborting trade.")
# # # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # # # #                 raise ValueError("Could not find a suitable option contract.")

# # # # #             quantity = lot_size * self.account.option_lots
# # # # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Selected contract: {option_symbol}, Lot Size: {lot_size}, Total Quantity: {quantity}")

# # # # #             if not self._check_liquidity(option_symbol, quantity):
# # # # #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Trade aborted for {option_symbol} due to failed liquidity check.")
# # # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # # # #                 return

# # # # #             if self.account.option_max_lot_size_limit > 0 and lot_size > self.account.option_max_lot_size_limit:
# # # # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Trade for {underlying_symbol} IGNORED. Lot size ({lot_size}) exceeds user limit ({self.account.option_max_lot_size_limit}).")
# # # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # # # #                 return

# # # # #             limit_price, required_capital = self._calculate_order_details(option_symbol, lot_size)

# # # # #             if not self._has_sufficient_capital(required_capital, option_symbol):
# # # # #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Insufficient capital. Required: {required_capital}, Wallet: {self._get_redis_json(self.wallet_key) or 0}. Aborting trade.")
# # # # #                 raise ValueError("Insufficient capital.")

# # # # #             with transaction.atomic():
# # # # #                 trade = AlgoTrade.objects.create(
# # # # #                     account=self.account, symbol=option_symbol, transaction_type='BUY',
# # # # #                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
# # # # #                     status='PENDING_ENTRY', entry_time=timezone.now()
# # # # #                 )
# # # # #                 self._update_account_trade_count(option_type, 1)

# # # # #             order_id = self.place_order_with_retry(
# # # # #                 exchange=self.kite.EXCHANGE_NFO,
# # # # #                 tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
# # # # #                 quantity=quantity, product=self.kite.PRODUCT_MIS,
# # # # #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
# # # # #             )

# # # # #             with transaction.atomic():
# # # # #                 trade.entry_order_id = order_id
# # # # #                 trade.save(update_fields=['entry_order_id'])

# # # # #             self._commit_reservation(reservation_id, option_type, underlying_symbol)
# # # # #             reservation_id = None

# # # # #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # # # #             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}")

# # # # #         except (ValueError, OrderException, GeneralException) as e:
# # # # #             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
# # # # #             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
# # # # #             if trade and trade.id:
# # # # #                 trade.status = 'FAILED'
# # # # #                 trade.save(update_fields=['status'])
# # # # #             self._update_account_trade_count(option_type, -1)
# # # # #         finally:
# # # # #             if reservation_id:
# # # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # # # #             redis_client.srem(monitored_key, underlying_symbol)
# # # # #             # FIX: Release the entry lock
# # # # #             self._release_symbol_lock(underlying_symbol, 'entry')


# # # # #     def monitor_and_manage_trades(self, live_quotes):
# # # # #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # # # #         if not open_trades:
# # # # #             ot_logger.debug(f"MONITOR ({self.username}): No open trades to monitor.")
# # # # #             return

# # # # #         for trade in open_trades:
# # # # #             ltp_data = live_quotes.get(trade.symbol)
# # # # #             if ltp_data and ltp_data['ltp'] > 0:
# # # # #                 self.check_exit_conditions(trade, ltp_data)

# # # # #         self._batch_update_watermarks()

# # # # #     def _check_liquidity(self, symbol, quantity_needed):
# # # # #         """
# # # # #         Performs a pre-trade check for liquidity based on depth data from Redis.
# # # # #         Returns True if liquid enough, False otherwise.
# # # # #         """
# # # # #         try:
# # # # #             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #             depth = live_ohlc_data.get(symbol, {}).get('depth', {})

# # # # #             bids = depth.get('buy', [])
# # # # #             asks = depth.get('sell', [])
# # # # #             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): Checking depth for {symbol}. Bids: {len(bids)}, Asks: {len(asks)}")

# # # # #             if not bids or not asks:
# # # # #                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
# # # # #                 if ltp > 0:
# # # # #                     ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. No depth, but LTP > 0. Proceeding with caution.")
# # # # #                     return True

# # # # #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. No bids, asks, or live price found.")
# # # # #                 return False

# # # # #             best_bid = bids[0]['price']
# # # # #             best_ask = asks[0]['price']
# # # # #             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')

# # # # #             if spread > 0.05:
# # # # #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. High spread: {spread:.2%}")
# # # # #                 return False

# # # # #             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
# # # # #             if total_ask_quantity < quantity_needed:
# # # # #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. Insufficient depth: {total_ask_quantity} < {quantity_needed}")
# # # # #                 return False

# # # # #             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. Spread: {spread:.2%}, Depth: {total_ask_quantity}")
# # # # #             return True
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
# # # # #             return False

# # # # #     def _get_exit_limit_price(self, symbol, is_profit_taking):
# # # # #         """
# # # # #         NEW: Calculates a padded limit price for exits based on exit type.
# # # # #         """
# # # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')

# # # # #         if not market_depth or not market_depth[0].get('price'):
# # # # #             raise ValueError(f"Illiquid contract on exit: {symbol}")

# # # # #         best_bid_price = market_depth[0]['price']

# # # # #         if is_profit_taking:
# # # # #             padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
# # # # #         else:
# # # # #             padded_price = best_bid_price

# # # # #         price = round_to_tick(padded_price)
# # # # #         ot_logger.debug(f"GET_EXIT_PRICE ({self.username}): For {symbol}, Best Bid: {best_bid_price}, Padded Limit: {price}")
# # # # #         return price

# # # # #     def _get_entry_limit_price(self, symbol):
# # # # #         """
# # # # #         NEW: Uses a padded limit order to ensure an aggressive entry, even during a chase.
# # # # #         """
# # # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('sell')

# # # # #         if not market_depth or not market_depth[0].get('price'):
# # # # #             raise ValueError(f"Illiquid contract on entry chase: {symbol}")

# # # # #         best_ask_price = market_depth[0]['price']
# # # # #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# # # # #         price = round_to_tick(padded_price)
# # # # #         ot_logger.debug(f"GET_ENTRY_PRICE ({self.username}): For {symbol}, Best Ask: {best_ask_price}, Padded Limit: {price}")
# # # # #         return price


# # # # #     def _batch_update_watermarks(self):
# # # # #         if time.time() - self.last_watermark_update_time > 5:
# # # # #             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # # # #             if trades_to_update:
# # # # #                 ot_logger.info(f"WATERMARK_UPDATE ({self.username}): Batch updating high water marks for {len(trades_to_update)} trades.")
# # # # #                 try:
# # # # #                     AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
# # # # #                     self.last_watermark_update_time = time.time()
# # # # #                 except Exception as e:
# # # # #                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")


# # # # #     def _get_redis_json(self, key, default=None):
# # # # #         try:
# # # # #             raw = redis_client.get(key)
# # # # #             return json.loads(raw) if raw else default
# # # # #         except (redis.RedisError, json.JSONDecodeError, TypeError):
# # # # #             return default

# # # # #     def _get_redis_set(self, key):
# # # # #         try:
# # # # #             raw_set = redis_client.smembers(key) or set()
# # # # #             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# # # # #         except redis.RedisError as e:
# # # # #             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
# # # # #             return set()

# # # # #     def _filter_candidates(self, candidates, option_type):
# # # # #         if not candidates:
# # # # #             return []
# # # # #         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

# # # # #         if self.account.option_use_sector_filter:
# # # # #             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
# # # # #             sectors = self._get_redis_json(key, [])
# # # # #             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
# # # # #             original_count = len(candidates)
# # # # #             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
# # # # #             ot_logger.debug(
# # # # #                 f"FILTER ({self.username}): After sector filter ({allowed_sectors}), "
# # # # #                 f"{len(candidates)} of {original_count} remain."
# # # # #             )

# # # # #         if option_type == 'CE':
# # # # #             threshold = self.account.option_gainer_change_threshold
# # # # #             original_count = len(candidates)
# # # # #             candidates = [c for c in candidates if 'change' in c and c['change'] < threshold]
# # # # #             ot_logger.info(
# # # # #                 f"FILTER ({self.username}): After CE change % filter (<{threshold}%), "
# # # # #                 f"{len(candidates)} of {original_count} remain."
# # # # #             )
# # # # #         else:
# # # # #             threshold = self.account.option_loser_change_threshold
# # # # #             original_count = len(candidates)
# # # # #             candidates = [c for c in candidates if 'change' in c and c['change'] > threshold]
# # # # #             ot_logger.info(
# # # # #                 f"FILTER ({self.username}): After PE change % filter (>{threshold}%), "
# # # # #                 f"{len(candidates)} of {original_count} remain."
# # # # #             )

# # # # #         return candidates

# # # # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # # # #     def place_order_with_retry(self, **kwargs):
# # # # #         """Places a broker order with tenacity retry logic."""
# # # # #         log_kwargs = kwargs.copy()
# # # # #         ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
# # # # #         try:
# # # # #             order_id = self.kite.place_order(variety=self.kite.VARIETY_REGULAR, **kwargs)
# # # # #             ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
# # # # #             return order_id
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
# # # # #             raise

# # # # # # Utility function used by _subscribe_open_trade_token
# # # # # def safe_int(x, default=None):
# # # # #     """Safely converts input to an integer."""
# # # # #     try:
# # # # #         return int(x)
# # # # #     except Exception:
# # # # #         try:
# # # # #             return int(float(x))
# # # # #         except Exception:
# # # # #             return default

# # # # import json
# # # # import redis
# # # # import ssl
# # # # import logging
# # # # import math
# # # # import time
# # # # import calendar
# # # # import threading
# # # # import uuid
# # # # import os
# # # # from datetime import datetime, timedelta, date, time as dt_time
# # # # from io import StringIO
# # # # from collections import defaultdict

# # # # import pytz
# # # # from django.conf import settings
# # # # from django.db import transaction
# # # # from django.utils import timezone
# # # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # # # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type

# # # # from .models import Account, AlgoTrade
# # # # from .utils import (
# # # #     is_market_open, get_kite, get_strike_step, send_telegram_message,
# # # #     round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
# # # # )

# # # # # Initialize logger for options trading module
# # # # ot_logger = logging.getLogger(__name__)

# # # # # Global Redis client connection for caching and pub/sub
# # # # redis_client = get_redis_connection()

# # # # # --- Timezone Setup ---
# # # # # Define IST timezone for all date/time operations in Indian market context
# # # # IST = pytz.timezone('Asia/Kolkata')

# # # # # --- Constants ---
# # # # # Maximum number of chase attempts for unfilled orders to ensure timely execution
# # # # MAX_CHASES = 25
# # # # # Number of days before expiry to consider rollover for positions
# # # # DAYS_FOR_EXPIRY_ROLLOVER = 3
# # # # # Time to automatically square off all open positions to avoid overnight risks
# # # # AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# # # # # Percentage padding added to limit orders for more aggressive fills
# # # # ORDER_PADDING_PCT = 0.05  # 5% padding for aggressive limit orders
# # # # # Timeout in seconds for Redis locks to allow greater concurrency in multi-threaded environment
# # # # LOCK_TIMEOUT_SECONDS = 10
# # # # # Interval in minutes for periodic API-based reconciliation to detect stuck trades
# # # # API_RECONCILIATION_INTERVAL_MINUTES = 5


# # # # def json_date_converter(o):
# # # #     """
# # # #     Converts date objects to ISO 8601 string format for JSON serialization.
# # # #     This ensures compatibility when storing/retrieving dates in Redis or JSON dumps.
# # # #     """
# # # #     if isinstance(o, date):
# # # #         return o.isoformat()
# # # #     raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


# # # # def cache_nfo_instruments_for_day():
# # # #     """
# # # #     Fetches all NFO (Nifty Futures & Options) instruments from the broker API
# # # #     and caches them in Redis for fast access by trading clients throughout the day.
# # # #     This is typically run daily at market open to avoid repeated API calls.
# # # #     """
# # # #     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
# # # #     try:
# # # #         # Retrieve the master account for fetching instruments (assumes superuser access)
# # # #         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# # # #         if not master_account:
# # # #             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
# # # #             return

# # # #         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
# # # #         # Get Kite API instance for the master account
# # # #         kite = get_kite(master_account)
# # # #         # Fetch all NFO instruments
# # # #         nfo_list = kite.instruments("NFO")

# # # #         # Structure instruments by underlying symbol for efficient lookup
# # # #         structured_instruments = defaultdict(list)
# # # #         for inst in nfo_list:
# # # #             # Convert expiry date to ISO string for JSON serialization
# # # #             if 'expiry' in inst and isinstance(inst['expiry'], date):
# # # #                 inst['expiry'] = inst['expiry'].isoformat()
            
# # # #             underlying = inst.get('name')
# # # #             if underlying:
# # # #                 structured_instruments[underlying].append(inst)

# # # #         if structured_instruments:
# # # #             # Cache the structured data in Redis with 24-hour expiry
# # # #             redis_client.set('nfo_instrument_cache', json.dumps(structured_instruments), ex=86400)
# # # #             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
# # # #         else:
# # # #             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
# # # #     except Exception as e:
# # # #         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# # # # class OptionsTradingClient:
# # # #     """
# # # #     Manages all live options trading logic for a single user account.
# # # #     Refactored for stability with atomic transactions and an aggressive order chaser.
# # # #     This class handles entry/exit orders, monitoring, reconciliation, and risk management.
# # # #     """
# # # #     def __init__(self, account):
# # # #         """
# # # #         Initializes the trading client for the given account.
# # # #         Sets up Redis keys, caches, threads, and validates configuration.
# # # #         """
# # # #         self.account = account
# # # #         # Extract username for logging purposes
# # # #         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
# # # #         # Initialize Kite API client
# # # #         self.kite = get_kite(account)
# # # #         # Flag to control the main trading loop
# # # #         self.is_running = True
# # # #         # Threading lock for critical sections (though minimized for concurrency)
# # # #         self.lock = threading.Lock()
# # # #         # Cache for NFO instruments structured by underlying
# # # #         self.nfo_instruments = {}
# # # #         # Lookup map for quick access by tradingsymbol
# # # #         self.nfo_lookup_map = {}
# # # #         # In-memory cache of open trades for fast monitoring
# # # #         self.open_trades_cache = {}
# # # #         # Timestamp for last settings refresh from DB
# # # #         self.last_settings_refresh = time.time()
# # # #         # Timestamp for last watermark update (high/low prices)
# # # #         self.last_watermark_update_time = time.time()
# # # #         # Timestamp for last API reconciliation
# # # #         self.last_api_reconciliation_time = time.time()
# # # #         # Configurable interval for API reconciliation
# # # #         self.api_reconciliation_interval_minutes = API_RECONCILIATION_INTERVAL_MINUTES

# # # #         # Generate daily Redis keys for wallet, trades, limits, etc.
# # # #         today_str = datetime.now(IST).date().isoformat()
# # # #         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
# # # #         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
# # # #         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
# # # #         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
# # # #         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
# # # #         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
# # # #         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
# # # #         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
# # # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        
# # # #         # Setup Redis Pub/Sub for order updates
# # # #         self.redis_pubsub = redis_client.pubsub()
# # # #         self.order_update_channel = f"order_updates:{self.account.id}"
# # # #         # Channel for publishing tokens to WebSocket manager for live quotes
# # # #         self.websocket_pubsub_channel = 'subscribe_tokens'  # Channel used by FnoTickerManager for dynamic tokens

# # # #         try:
# # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
# # # #             # Validate Redis connection
# # # #             if not redis_client:
# # # #                 raise ConnectionError("Redis client unavailable.")
# # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Redis connection successful.")

# # # #             # Validate account configuration (wallet, lots, max trades must be positive)
# # # #             if not all([
# # # #                 self.account.option_wallet and self.account.option_wallet > 0,
# # # #                 self.account.option_lots and self.account.option_lots > 0,
# # # #                 self.account.option_max_total_trades and self.account.option_max_total_trades > 0
# # # #             ]):
# # # #                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
# # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Account configuration validated.")

# # # #             # Load NFO instruments from cache
# # # #             if not self._load_nfo_instruments_from_cache():
# # # #                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
            
# # # #             # Sync trade counts and P&L from DB to Redis
# # # #             self._sync_option_trade_and_pnl_from_db()
# # # #             # Load existing open trades into cache
# # # #             self.load_open_trades()
            
# # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

# # # #         except Exception as e:
# # # #             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
# # # #             self.is_running = False

# # # #     def _load_nfo_instruments_from_cache(self):
# # # #         """
# # # #         Loads pre-cached NFO instruments from Redis and builds a lookup map by tradingsymbol.
# # # #         This enables O(1) access during trade initiation and monitoring.
# # # #         """
# # # #         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
# # # #         try:
# # # #             nfo_cache_raw = redis_client.get('nfo_instrument_cache')
# # # #             if nfo_cache_raw:
# # # #                 # Handle bytes decoding if necessary
# # # #                 if isinstance(nfo_cache_raw, bytes):
# # # #                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
# # # #                 self.nfo_instruments = json.loads(nfo_cache_raw)

# # # #                 # Build lookup map for fast retrieval
# # # #                 self.nfo_lookup_map = {}
# # # #                 for underlying, contracts in self.nfo_instruments.items():
# # # #                     for inst in contracts:
# # # #                         tradingsymbol = inst.get('tradingsymbol')
# # # #                         if tradingsymbol:
# # # #                             # Ensure token is present and store full instrument dict
# # # #                             if inst.get('instrument_token') or inst.get('token'):
# # # #                                 self.nfo_lookup_map[tradingsymbol] = inst
                
# # # #                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
# # # #                 return True
# # # #             else:
# # # #                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
# # # #                 return False
# # # #         except (redis.RedisError, json.JSONDecodeError) as e:
# # # #             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
# # # #             return False
# # # #         except Exception as e:
# # # #             ot_logger.exception(f"NFO_LOAD ({self.username}): An unexpected error occurred while loading NFO instruments: {e}")
# # # #             return False

# # # #     def _subscribe_open_trade_token(self, symbol):
# # # #         """
# # # #         Publishes the instrument token of a newly opened trade to the FnoTickerManager
# # # #         via Redis Pub/Sub, ensuring continuous WebSocket monitoring for live quotes.
# # # #         This prevents gaps in price data for open positions.
# # # #         """
# # # #         inst = self.nfo_lookup_map.get(symbol)
# # # #         token = None
# # # #         if inst:
# # # #             # Safely convert token to integer for WebSocket subscription
# # # #             token = safe_int(inst.get('instrument_token') or inst.get('token'))

# # # #         if token:
# # # #             try:
# # # #                 # Publish as JSON array of tokens (expected format for FnoTickerManager)
# # # #                 redis_client.publish(self.websocket_pubsub_channel, json.dumps([token]))
# # # #                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
# # # #             except Exception as e:
# # # #                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
# # # #         else:
# # # #             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}. Cannot ensure monitoring.")

# # # #     def _listen_for_order_updates(self):
# # # #         """
# # # #         Runs in a dedicated daemon thread, subscribing to Redis Pub/Sub for real-time
# # # #         order status updates from the broker. Triggers immediate reconciliation or chasing
# # # #         on status changes (e.g., COMPLETE, REJECTED) to maintain trade state consistency.
# # # #         This is the core event-driven pipeline for low-latency order handling.
# # # #         """
# # # #         try:
# # # #             self.redis_pubsub.subscribe(self.order_update_channel)
# # # #             ot_logger.info(f"PUBSUB ({self.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            
# # # #             for message in self.redis_pubsub.listen():
# # # #                 if message['type'] == 'message':
# # # #                     order_data = json.loads(message['data'])
# # # #                     order_id = order_data.get('order_id')
# # # #                     order_status = order_data.get('status')
                    
# # # #                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

# # # #                     # Find affected trade in cache
# # # #                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    
# # # #                     if trade_to_reconcile:
# # # #                         # Handle status changes that require immediate action (reconciliation or chasing)
# # # #                         if order_status == 'COMPLETE':
# # # #                             if trade_to_reconcile.status == 'PENDING_ENTRY':
# # # #                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# # # #                             elif trade_to_reconcile.status == 'PENDING_EXIT':
# # # #                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

# # # #                         # Handle failed limit orders (entry or exit) that need chasing/rollback
# # # #                         elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
# # # #                             if trade_to_reconcile.status == 'PENDING_ENTRY':
# # # #                                 self._chase_stuck_entry(trade_to_reconcile, order_data)
# # # #                             elif trade_to_reconcile.status == 'PENDING_EXIT':
# # # #                                 # Call chase logic for failed exits
# # # #                                 self._chase_stuck_exit(trade_to_reconcile)

# # # #         except Exception as e:
# # # #             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

# # # #     # FIX: New function to chase stuck entry orders (only implemented for rejected/cancelled status for simplicity)
# # # #     @transaction.atomic
# # # #     def _chase_stuck_entry(self, trade, order_data):
# # # #         """
# # # #         Handles stuck entry orders by rolling back the trade if rejected or cancelled.
# # # #         This is a robustness measure for immediate failures post-placement.
# # # #         """
# # # #         # This should be extremely rare if initial placement failed, but good for robustness
# # # #         if order_data.get('status') in ['REJECTED', 'CANCELLED']:
# # # #             self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry rejected/cancelled by broker: {order_data.get('status_message')}")
# # # #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed immediately. Rolled back.")

# # # #     # FIX: New function to chase failed limit exits with a Market Order
# # # #     @transaction.atomic
# # # #     def _chase_stuck_exit(self, trade):
# # # #         """
# # # #         Chases a failed exit order by cancelling the original (if possible) and placing a new Market Order.
# # # #         Ensures guaranteed fill for exits to mitigate risk. Updates DB with new order ID.
# # # #         """
# # # #         # 1. Check DB for latest status under lock
# # # #         trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # #         if trade.status != 'PENDING_EXIT':
# # # #             ot_logger.info(f"CHASE_EXIT ({self.username}): Trade {trade.id} already handled.")
# # # #             return

# # # #         ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Rejected/Cancelled). Initiating Market Order chase.")

# # # #         # 2. Cancel the previous failed order (if not already cancelled by broker)
# # # #         try:
# # # #             if trade.exit_order_id:
# # # #                 self.kite.cancel_order(trade.exit_order_id)
# # # #                 ot_logger.info(f"CHASE_EXIT ({self.username}): Successfully cancelled previous order {trade.exit_order_id}.")
# # # #         except Exception as e:
# # # #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Could not cancel previous order {trade.exit_order_id}. Assuming cancelled or finalized by broker: {e}")

# # # #         # 3. Place new Market Order (guaranteed fill)
# # # #         exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# # # #         new_order_id = self.place_order_with_retry(
# # # #             variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # #             tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # #             quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # #             order_type=self.kite.ORDER_TYPE_MARKET
# # # #         )

# # # #         # 4. Update DB with new order ID
# # # #         trade.exit_order_id = new_order_id
# # # #         trade.save(update_fields=['exit_order_id'])

# # # #         ot_logger.info(f"CHASE_EXIT ({self.username}): New Market Exit placed for {trade.symbol}. Order ID: {new_order_id}")
# # # #         # Let the PUBSUB listener handle the final 'COMPLETE' reconciliation for the new Market Order

# # # #     def _acquire_symbol_lock(self, symbol, lock_type):
# # # #         """
# # # #         Acquires a Redis-based distributed lock for a symbol and lock type (entry/exit).
# # # #         Uses NX (set if not exists) and short expiry for concurrency.
# # # #         """
# # # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # # #         return redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)

# # # #     def _release_symbol_lock(self, symbol, lock_type):
# # # #         """
# # # #         Releases the Redis lock for the given symbol and lock type.
# # # #         """
# # # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # # #         redis_client.delete(lock_key)

# # # #     @transaction.atomic
# # # #     def _reconcile_entry_from_event(self, trade_id, order_data):
# # # #         """
# # # #         Reconciles an entry order upon 'COMPLETE' status via Pub/Sub event.
# # # #         Updates trade to 'OPEN', sets entry price/quantity, and subscribes to live quotes.
# # # #         Handles partial fills by adjusting quantity.
# # # #         """
# # # #         # FIX: Acquire the entry lock
# # # #         if not self._acquire_symbol_lock(trade_id, 'entry'):
# # # #             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # # #             return

# # # #         trade = None
# # # #         try:
# # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # #             last_order_status = order_data.get('status')
            
# # # #             if last_order_status == 'COMPLETE':
# # # #                 filled_quantity = order_data.get('filled_quantity', 0)
# # # #                 if filled_quantity > 0:
# # # #                     trade.status = 'OPEN'
# # # #                     trade.entry_price = order_data['average_price']
# # # #                     if filled_quantity < trade.quantity:
# # # #                         trade.quantity = filled_quantity
# # # #                     trade.high_water_mark = trade.entry_price
# # # #                     trade.low_water_mark = trade.entry_price
# # # #                     trade.save()
# # # #                     self.open_trades_cache[trade.id] = trade
# # # #                     ot_logger.info(f"OPTIONS ({self.username}): Reconciled entry to OPEN for {trade.symbol} from event. Starting live monitoring.")
# # # #                     # CRITICAL FIX: Ensure WebSocket subscribes to this new open trade's token
# # # #                     self._subscribe_open_trade_token(trade.symbol) 
# # # #                 else:
# # # #                     self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')
# # # #             # The chasing logic is now in _chase_stuck_entry, so if it's rejected/cancelled, we handle it there.
# # # #         except AlgoTrade.DoesNotExist:
# # # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found in DB.")
# # # #         except Exception as e:
# # # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
# # # #         finally:
# # # #             # FIX: Release the entry lock
# # # #             if trade:
# # # #                 self._release_symbol_lock(trade.id, 'entry')

# # # #     @transaction.atomic
# # # #     def _reconcile_exit_from_event(self, trade_id, order_data):
# # # #         """
# # # #         Reconciles an exit order upon 'COMPLETE' status via Pub/Sub event.
# # # #         Updates trade to 'CLOSED', calculates P&L, removes from cache, and updates daily P&L.
# # # #         Handles failures by triggering chase logic.
# # # #         """
# # # #         # FIX: Acquire the exit lock
# # # #         if not self._acquire_symbol_lock(trade_id, 'exit'):
# # # #             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # # #             return

# # # #         trade = None
# # # #         try:
# # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # #             last_order_status = order_data.get('status')

# # # #             if last_order_status == 'COMPLETE':
# # # #                 trade.status = 'CLOSED'
# # # #                 trade.exit_price = order_data['average_price']
# # # #                 trade.exit_time = timezone.now()
# # # #                 # Calculate P&L based on transaction type (BUY/SELL)
# # # #                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# # # #                 trade.pnl = pnl
# # # #                 trade.save()
                
# # # #                 # Update daily P&L in Redis
# # # #                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                
# # # #                 self.open_trades_cache.pop(trade.id, None)
# # # #                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol} from event.")
# # # #                 redis_client.srem(self.exiting_trades_key, trade.id)

# # # #             elif last_order_status in ['REJECTED', 'CANCELLED']:
# # # #                 # Let the _chase_stuck_exit handle the full flow, including reverting status to OPEN if chase fails
# # # #                 ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
# # # #                 # The full chasing logic is now in the PubSub listener, which will call _chase_stuck_exit
                
# # # #         except AlgoTrade.DoesNotExist:
# # # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found in DB.")
# # # #         except Exception as e:
# # # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
# # # #         finally:
# # # #             # FIX: Release the exit lock
# # # #             if trade:
# # # #                 self._release_symbol_lock(trade.id, 'exit')

# # # #     def _handle_failed_placement(self, trade, option_type, reason=""):
# # # #         """
# # # #         Rolls back a failed trade placement by marking it as 'FAILED' in DB
# # # #         and decrementing trade counts to maintain accuracy.
# # # #         """
# # # #         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
# # # #         try:
# # # #             if trade and trade.id:
# # # #                 trade.status = 'FAILED'
# # # #                 trade.save()
# # # #             self._update_account_trade_count(option_type, -1) 
# # # #         except Exception as e:
# # # #             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# # # #     def auto_square_off(self):
# # # #         """
# # # #         Squares off all open positions at the end of the trading day
# # # #         using Market Orders to ensure execution before market close.
# # # #         """
# # # #         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions.")
# # # #         for trade in list(self.open_trades_cache.values()):
# # # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # # #                 self.exit_trade(trade, "Auto Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)

# # # #     def check_for_expiry_day_exit(self, live_ohlc_data):
# # # #         """
# # # #         Checks if any open positions are expiring today (last Thursday of the month)
# # # #         and auto-squares them off using Market Orders to avoid expiry risks.
# # # #         """
# # # #         today = datetime.now(IST).date()
# # # #         for trade in list(self.open_trades_cache.values()):
# # # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # # #                 # Find the corresponding instrument details from the cache
# # # #                 contract_details = self.nfo_lookup_map.get(trade.symbol)
# # # #                 if not contract_details:
# # # #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): No contract details found for {trade.symbol}. Skipping.")
# # # #                     continue

# # # #                 expiry_date_str = contract_details.get('expiry')
# # # #                 if not expiry_date_str:
# # # #                     continue

# # # #                 try:
# # # #                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
# # # #                 except ValueError:
# # # #                     ot_logger.error(f"EXPIRY_CHECK ({self.username}): Invalid expiry format for {trade.symbol}: {expiry_date_str}. Skipping.")
# # # #                     continue
                
# # # #                 if expiry_date == today:
# # # #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off.")
# # # #                     self.exit_trade(trade, "Expiry Day Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)


# # # #     def run(self):
# # # #         """
# # # #         Main trading loop: Starts the order listener thread and continuously
# # # #         scans for signals, monitors trades, reconciles, and handles square-offs.
# # # #         Runs until token expiry or manual stop.
# # # #         """
# # # #         if not self.is_running:
# # # #             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
# # # #             return

# # # #         # Start daemon thread for real-time order updates
# # # #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# # # #         order_listener_thread.start()

# # # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
# # # #         while self.is_running:
# # # #             try:
# # # #                 self.refresh_settings_periodically()
                
# # # #                 if not self.account.is_option_trading_active:
# # # #                     time.sleep(60)
# # # #                     continue

# # # #                 now_ist = datetime.now(IST)
# # # #                 is_trading_day = now_ist.weekday() < 5
                
# # # #                 if is_trading_day:
# # # #                     if now_ist.time() >= AUTO_SQUARE_OFF_TIME:
# # # #                         self.auto_square_off()

# # # #                     # Fetch live market data from Redis
# # # #                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
# # # #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# # # #                     if live_ohlc_data and live_nfo_ohlc_data:
# # # #                         self.check_for_expiry_day_exit(live_ohlc_data)
# # # #                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
# # # #                     # Scan for new trades during active hours
# # # #                     if now_ist.time() >= self.account.option_trading_start_time and now_ist.time() <= self.account.option_trading_end_time:
# # # #                         if live_ohlc_data:
# # # #                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

# # # #                     self._periodic_api_reconcile()

# # # #                 # Sleep for configurable loop interval (default 0.1s for responsiveness)
# # # #                 time.sleep(getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1))

# # # #             except TokenException as e:
# # # #                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
# # # #                 self.is_running = False
# # # #             except Exception as e:
# # # #                 ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
# # # #                 time.sleep(5)
        
# # # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

# # # #     @transaction.atomic
# # # #     def _periodic_api_reconcile(self):
# # # #         """
# # # #         Low-frequency failsafe: Queries broker API for stuck trades (PENDING_ENTRY/EXIT)
# # # #         every N minutes. Reconciles or chases as needed to recover from rare desyncs.
# # # #         """
# # # #         now = time.time()
# # # #         if now - self.last_api_reconciliation_time < (60 * self.api_reconciliation_interval_minutes):
# # # #             return

# # # #         ot_logger.warning(f"OPTIONS ({self.username}): Running periodic API reconciliation for stuck trades...")
        
# # # #         # Query the database directly to get the ground truth
# # # #         stuck_trades_db = AlgoTrade.objects.filter(
# # # #             account=self.account,
# # # #             status__in=['PENDING_ENTRY', 'PENDING_EXIT'],
# # # #             trade_type='OPTION'
# # # #         )
        
# # # #         if not stuck_trades_db.exists():
# # # #             ot_logger.info(f"PERIODIC_RECONCILE ({self.username}): No stuck trades found in the database.")
# # # #             self.last_api_reconciliation_time = now
# # # #             return

# # # #         for trade in stuck_trades_db:
# # # #             # FIX: Use the specific entry/exit lock
# # # #             lock_type = 'entry' if trade.status == 'PENDING_ENTRY' else 'exit'
# # # #             if not self._acquire_symbol_lock(trade.id, lock_type):
# # # #                 ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Could not acquire {lock_type} lock for trade {trade.id}. Skipping.")
# # # #                 continue
            
# # # #             try:
# # # #                 # Use a small sleep to prevent overwhelming the API on multiple stuck trades
# # # #                 time.sleep(1) 
                
# # # #                 if trade.status == 'PENDING_ENTRY' and trade.entry_order_id:
# # # #                     ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_ENTRY trade {trade.id} for {trade.symbol}. Reconciling via API.")
# # # #                     order_history = self.kite.order_history(trade.entry_order_id)
# # # #                     last_order = order_history[-1] if order_history else {}
# # # #                     if last_order:
# # # #                         # Pass order to reconciliation event handler (this handles status OPEN if COMPLETED)
# # # #                         self._reconcile_entry_from_event(trade.id, last_order)
# # # #                     else:
# # # #                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No order history found for entry order {trade.entry_order_id}. Marking as FAILED.")
# # # #                         self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')

# # # #                 elif trade.status == 'PENDING_EXIT' and trade.exit_order_id:
# # # #                     ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_EXIT trade {trade.id} for {trade.symbol}. Reconciling via API.")
# # # #                     order_history = self.kite.order_history(trade.exit_order_id)
# # # #                     last_order = order_history[-1] if order_history else {}
                    
# # # #                     if last_order and last_order['status'] == 'COMPLETE':
# # # #                         self._reconcile_exit_from_event(trade.id, last_order)
# # # #                     elif last_order and last_order['status'] in ['REJECTED', 'CANCELLED', 'OPEN']:
# # # #                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Exit order is stuck or failed. Attempting Market Chase.")
# # # #                         self._chase_stuck_exit(trade)
# # # #                     else:
# # # #                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No definitive status found for exit order {trade.exit_order_id}. Re-attempting market exit.")
# # # #                         self.exit_trade(trade, "Re-attempting stuck exit", self.kite.ORDER_TYPE_MARKET)

# # # #             except Exception as e:
# # # #                 ot_logger.error(f"PERIODIC_RECONCILE ({self.username}): Error during API reconciliation for trade {trade.id}: {e}")
# # # #             finally:
# # # #                 # FIX: Release the specific lock
# # # #                 self._release_symbol_lock(trade.id, lock_type)

# # # #         self.last_api_reconciliation_time = now

# # # #     def refresh_settings_periodically(self):
# # # #         """
# # # #         Refreshes account settings from DB every 60 seconds to pick up runtime changes.
# # # #         """
# # # #         if time.time() - self.last_settings_refresh > 60:
# # # #             ot_logger.info(f"SETTINGS_REFRESH ({self.username}): Refreshing account settings from DB.")
# # # #             self.account.refresh_from_db()
# # # #             self.last_settings_refresh = time.time()

# # # #     def _sync_option_trade_and_pnl_from_db(self):
# # # #         """
# # # #         Syncs daily trade counts and realized P&L from DB to Redis on startup or day change.
# # # #         Resets counters on new trading day and calculates P&L from closed trades.
# # # #         """
# # # #         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
# # # #         today = datetime.now(IST).date()
# # # #         self.account.refresh_from_db()

# # # #         if self.account.option_last_trade_date != today:
# # # #             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
# # # #             self.account.option_last_trade_date = today
# # # #             self.account.option_call_trades_today = 0
# # # #             self.account.option_put_trades_today = 0
# # # #             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
# # # #             # Clear daily Redis keys
# # # #             redis_client.delete(self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key)
# # # #             redis_client.set(self.daily_pnl_key, 0, ex=86400)
# # # #         else:
# # # #             ot_logger.info(f"SYNC ({self.username}): Same trading day. Calculating realized P&L from DB.")
# # # #             today_start = IST.localize(datetime.combine(today, dt_time.min))
# # # #             closed_pnl = sum(t.pnl for t in AlgoTrade.objects.filter(
# # # #                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
# # # #             ) if t.pnl is not None)
# # # #             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
# # # #             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

# # # #         # Pipeline for atomic Redis updates
# # # #         pipe = redis_client.pipeline()
# # # #         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:CE", self.account.option_call_trades_today)
# # # #         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:PE", self.account.option_put_trades_today)
# # # #         pipe.setnx(self.wallet_key, self.account.option_wallet)
# # # #         pipe.expire(self.wallet_key, 86400)
# # # #         pipe.execute()
# # # #         ot_logger.info(f"SYNC ({self.username}): Redis state updated. CE Trades: {self.account.option_call_trades_today}, PE Trades: {self.account.option_put_trades_today}.")

# # # #     def load_open_trades(self):
# # # #         """
# # # #         Loads all open/pending trades from DB into the in-memory cache on startup.
# # # #         Initializes watermarks if missing for existing OPEN trades.
# # # #         """
# # # #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loading open/pending trades from DB.")
# # # #         # FIX: Also load trades in PENDING_ENTRY status on startup
# # # #         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
# # # #         self.open_trades_cache = {}
# # # #         for trade in open_trades:
# # # #             if trade.status == 'OPEN' and not trade.high_water_mark:
# # # #                 trade.high_water_mark = trade.entry_price
# # # #             self.open_trades_cache[trade.id] = trade
# # # #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

# # # #     def _find_best_option_contract(self, stock_data, option_type):
# # # #         """
# # # #         Selects the best option contract (CE/PE) for the underlying based on LTP and strike percentage.
# # # #         Prefers nearest expiry (skipping today if within rollover days) and closest strike.
# # # #         Returns tradingsymbol and lot_size.
# # # #         """
# # # #         underlying_symbol = stock_data['symbol']
# # # #         ltp = stock_data['ltp']
# # # #         ot_logger.debug(f"FIND_CONTRACT ({self.username}): For {underlying_symbol} at LTP {ltp}, type {option_type}.")
        
# # # #         contracts = self.nfo_instruments.get(underlying_symbol, [])
        
# # # #         # Filter to option type with valid strikes
# # # #         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
        
# # # #         if not contracts:
# # # #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} of type {option_type}.")
# # # #             return None, None

# # # #         today = datetime.now(IST).date()
        
# # # #         selected_expiry = None
# # # #         # Extract unique expiries and sort
# # # #         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))

# # # #         for expiry in all_expiries:
# # # #             if expiry >= today:
# # # #                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
# # # #                 if contracts_at_expiry:
# # # #                     if expiry == today and (expiry - today).days <= DAYS_FOR_EXPIRY_ROLLOVER:
# # # #                         ot_logger.info(f"FIND_CONTRACT ({self.username}): Today is expiry day ({expiry.isoformat()}). Skipping to next available contracts.")
# # # #                         continue
# # # #                 selected_expiry = expiry
# # # #                 break
        
# # # #         if not selected_expiry:
# # # #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No future expiries found for {underlying_symbol}.")
# # # #             return None, None
        
# # # #         selected_expiry_str = selected_expiry.isoformat()
# # # #         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
# # # #         # Get strike step size based on LTP
# # # #         strike_step = get_strike_step(ltp)
# # # #         strike_pct = self.account.option_strike_percentage / 100.0
# # # #         # Calculate target strike based on OTM percentage
# # # #         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
# # # #         target_strike = round(target_price / strike_step) * strike_step
# # # #         ot_logger.info(f"FIND_CONTRACT ({self.username}): Found nearest expiry: {selected_expiry}. Target price: {target_price:.2f}, Target strike: {target_strike:.2f}")
        
# # # #         # Find closest strike match
# # # #         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
# # # #         if best_match:
# # # #             lot_size = best_match.get('lot_size') or 1
# # # #             ot_logger.info(f"FIND_CONTRACT ({self.username}): Best match found: {best_match.get('tradingsymbol')} (strike {best_match.get('strike')}). Target strike {target_strike}. lot_size={lot_size}")
# # # #             return best_match.get('tradingsymbol'), int(lot_size)
# # # #         else:
# # # #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} on expiry {selected_expiry}.")
# # # #             return None, None

# # # #     def _calculate_order_details(self, option_symbol, lot_size):
# # # #         """
# # # #         Calculates limit price and required capital for entry order.
# # # #         Uses padded limit based on best ask from market depth for aggressive fills.
# # # #         """
# # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')

# # # #         if not market_depth or not market_depth[0].get('price'):
# # # #             raise ValueError(f"Illiquid contract: {option_symbol}")
        
# # # #         best_ask_price = market_depth[0]['price']
# # # #         # Apply padding for better fill probability
# # # #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# # # #         limit_price = round_to_tick(padded_price)

# # # #         required_capital = best_ask_price * lot_size * self.account.option_lots
# # # #         ot_logger.debug(f"CALC_DETAILS ({self.username}): For {option_symbol}, Best Ask: {best_ask_price}, Padded Limit: {limit_price}, Capital: {required_capital}")
# # # #         return limit_price, required_capital

# # # #     def _has_sufficient_capital(self, required_capital, symbol):
# # # #         """
# # # #         Checks if available wallet balance (from Redis) meets required capital.
# # # #         Logs details for auditing.
# # # #         """
# # # #         wallet_val = float(redis_client.get(self.wallet_key) or 0)
# # # #         has_capital = wallet_val >= required_capital
# # # #         ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
# # # #         if not has_capital:
# # # #             ot_logger.warning(f"INSUFFICIENT_CAPITAL ({self.username}): For {symbol}.")
# # # #         return has_capital

# # # #     def _reserve_trade_slot(self, option_type, underlying_symbol):
# # # #         """
# # # #         Atomically reserves a trade slot using Lua script in Redis.
# # # #         Checks against max trades and pending reservations to prevent oversubscription.
# # # #         Returns reservation ID or None if limit reached.
# # # #         """
# # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # #         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
# # # #         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        
# # # #         lua_script = """
# # # #         local count = tonumber(redis.call('GET', KEYS[1]) or 0)
# # # #         local res_count = redis.call('SCARD', KEYS[2])
# # # #         if (count + res_count) < tonumber(ARGV[1]) then
# # # #             redis.call('SADD', KEYS[2], ARGV[2])
# # # #             redis.call('EXPIRE', KEYS[2], 300)
# # # #             return 1
# # # #         end; return 0
# # # #         """
# # # #         reservation_id = uuid.uuid4().hex
# # # #         if bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id)):
# # # #             ot_logger.info(f"RESERVE_SLOT ({self.username}): Reserved slot for {underlying_symbol} ({option_type}), ID: {reservation_id}")
# # # #             return reservation_id
# # # #         else:
# # # #             ot_logger.warning(f"RESERVE_SLOT_FAILED ({self.username}): {option_type} trade limit reached, cannot reserve slot.")
# # # #             return None

# # # #     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
# # # #         """
# # # #         Commits a reservation by removing from pending set and incrementing committed count.
# # # #         Uses Lua for atomicity.
# # # #         """
# # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # #         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        
# # # #         lua_script = """
# # # #         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
# # # #             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
# # # #         end; return 0
# # # #         """
# # # #         if bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id)):
# # # #             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

# # # #     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
# # # #         """
# # # #         Releases a pending reservation on failure (e.g., insufficient capital).
# # # #         """
# # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # #         if redis_client.srem(res_key, reservation_id):
# # # #             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

# # # #     def _safe_decr_trade_count(self, option_type):
# # # #         """
# # # #         Safely decrements Redis trade count only if >0, using Lua for atomicity.
# # # #         """
# # # #         key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
# # # #         ot_logger.debug(f"DECR_COUNT ({self.username}): Atomically decrementing Redis count for {key}.")
# # # #         redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

# # # #     def _update_account_trade_count(self, option_type, increment):
# # # #         """
# # # #         Updates DB trade counts atomically with select_for_update.
# # # #         Ensures counts never go negative.
# # # #         """
# # # #         ot_logger.info(f"UPDATE_DB_COUNT ({self.username}): Updating DB trade count for {option_type} by {increment}.")
# # # #         try:
# # # #             with transaction.atomic():
# # # #                 acc = Account.objects.select_for_update().get(id=self.account.id)
# # # #                 if option_type == 'CE':
# # # #                     acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
# # # #                 else:
# # # #                     acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
# # # #                 acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
# # # #             self.account = acc
# # # #         except Exception as e:
# # # #             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")
    
# # # #     # FIX: Default exit is now Padded Limit. Critical exits are Market.
# # # #     def exit_trade(self, trade, reason="", exit_order_type=None):
# # # #         """
# # # #         Places an exit order (Limit or Market) for a trade.
# # # #         Uses locks to prevent concurrent exits. Updates status to PENDING_EXIT.
# # # #         """
# # # #         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
# # # #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# # # #             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
# # # #             return

# # # #         try:
# # # #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            
# # # #             with transaction.atomic():
# # # #                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # #                 if trade_to_update.status != 'OPEN':
# # # #                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
# # # #                     return
                
# # # #                 # Critical exits (auto square off, recovery) must be Market Orders
# # # #                 if exit_order_type == self.kite.ORDER_TYPE_MARKET:
# # # #                     order_id = self.place_order_with_retry(
# # # #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # #                         order_type=self.kite.ORDER_TYPE_MARKET
# # # #                     )
# # # #                 else:
# # # #                     # Regular Target/SL hit uses Padded Limit Order
# # # #                     is_profit_taking = ("Target" in reason)
# # # #                     exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
# # # #                     order_id = self.place_order_with_retry(
# # # #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # #                         order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# # # #                     )

# # # #                 trade_to_update.status = 'PENDING_EXIT'
# # # #                 trade_to_update.exit_order_id = order_id
# # # #                 trade_to_update.save()
                
# # # #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# # # #                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
# # # #         except AlgoTrade.DoesNotExist:
# # # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
# # # #             self.open_trades_cache.pop(trade.id, None)
# # # #         except Exception as e:
# # # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# # # #             redis_client.srem(self.exiting_trades_key, trade.id)
# # # #         finally:
# # # #             self._release_symbol_lock(trade.id, 'exit')

# # # #     def monitor_and_manage_trades(self, live_quotes):
# # # #         """
# # # #         Monitors all open trades for exit conditions (Target, SL, Trailing SL)
# # # #         using live quotes. Batches watermark updates every 5s for efficiency.
# # # #         """
# # # #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # # #         if not open_trades:
# # # #             ot_logger.debug(f"MONITOR ({self.username}): No open trades to monitor.")
# # # #             return

# # # #         for trade in open_trades:
# # # #             ltp_data = live_quotes.get(trade.symbol)
# # # #             if ltp_data and ltp_data['ltp'] > 0:
# # # #                 self.check_exit_conditions(trade, ltp_data)
        
# # # #         self._batch_update_watermarks()

# # # #     def check_exit_conditions(self, trade, ltp_data):
# # # #         """
# # # #         Evaluates exit conditions for a single trade based on LTP.
# # # #         Triggers exit if Target, SL, or Trailing SL is hit.
# # # #         Updates watermarks (high/low) during checks.
# # # #         """
# # # #         ltp = ltp_data.get('ltp', trade.entry_price)
# # # #         if ltp <= 0:
# # # #             ot_logger.warning(f"EXIT_CHECK ({self.username}): Skipping exit check for {trade.symbol} due to zero LTP. Last price: {trade.entry_price}")
# # # #             return

# # # #         ot_logger.info(
# # # #             f"EXIT_CHECK ({self.username}): Monitoring trade {trade.id} ({trade.symbol}). "
# # # #             f"LTP: {ltp:.2f}, Entry: {trade.entry_price:.2f}, HWM: {trade.high_water_mark:.2f}, LWM: {trade.low_water_mark:.2f}"
# # # #         )

# # # #         exit_triggered = False
# # # #         reason = ""

# # # #         if trade.transaction_type == 'BUY':
# # # #             # Update high watermark for BUY trades
# # # #             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
# # # #             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
# # # #             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
# # # #             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
            
# # # #             ot_logger.info(
# # # #                 f"EXIT_CHECK ({self.username}): BUY trade conditions for {trade.symbol}. "
# # # #                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
# # # #             )
            
# # # #             if ltp >= target_price:
# # # #                 exit_triggered = True
# # # #                 reason = "Target Hit"
# # # #             elif ltp <= stop_loss_price:
# # # #                 exit_triggered = True
# # # #                 reason = "Stop Loss Hit"
# # # #             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark:
# # # #                 exit_triggered = True
# # # #                 reason = "Trailing SL Hit"
        
# # # #         else:  # SELL
# # # #             # Update low watermark for SELL trades
# # # #             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
# # # #             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
# # # #             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
# # # #             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)

# # # #             ot_logger.info(
# # # #                 f"EXIT_CHECK ({self.username}): SELL trade conditions for {trade.symbol}. "
# # # #                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
# # # #             )

# # # #             if ltp <= target_price:
# # # #                 exit_triggered = True
# # # #                 reason = "Target Hit"
# # # #             elif ltp >= stop_loss_price:
# # # #                 exit_triggered = True
# # # #                 reason = "Stop Loss Hit"
# # # #             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark:
# # # #                 exit_triggered = True
# # # #                 reason = "Trailing SL Hit"
        
# # # #         if exit_triggered:
# # # #             # FIX: Default back to Limit Order (no exit_order_type passed)
# # # #             self.exit_trade(trade, reason)


# # # #     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
# # # #         """
# # # #         Scans for new BUY (CE) or SELL (PE) signals based on gainers/losers,
# # # #         filters candidates, and initiates trades if conditions met (e.g., volume, price action).
# # # #         Respects trading hours, limits, and circuit breakers.
# # # #         """
# # # #         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
# # # #         traded_today = self._get_redis_set(self.traded_symbols_key)
# # # #         now_time = datetime.now(IST).time()

# # # #         call_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE"
# # # #         put_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        
# # # #         call_trades_today = int(redis_client.get(call_count_key) or 0)
# # # #         put_trades_today = int(redis_client.get(put_count_key) or 0)

# # # #         if (call_trades_today + put_trades_today) >= self.account.option_max_total_trades:
# # # #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached. No new trades will be placed.")
# # # #             return

# # # #         LONG_PCT_THRESHOLD = 0.002
# # # #         SHORT_PCT_THRESHOLD = -0.002
# # # #         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008

# # # #         # Handle CE (BUY) signals during call hours
# # # #         if now_time >= self.account.option_call_start_time and call_trades_today < self.account.option_max_call_trades:
# # # #             gainers = self._get_redis_json('fno_gainers', [])
# # # #             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Retrieved {len(gainers)} top gainers from cash market.")
# # # #             call_candidates = self._filter_candidates(gainers, 'CE')
# # # #             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Found {len(call_candidates)} F&O call candidates after filtering.")
# # # #             for stock in call_candidates:
# # # #                 symbol = stock.get('symbol')
# # # #                 if not symbol:
# # # #                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
# # # #                     continue
# # # #                 if symbol in fno_stocks and symbol not in traded_today:
# # # #                     data = live_ohlc_data.get(symbol)
# # # #                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']):
# # # #                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
# # # #                         continue
                    
# # # #                     open_price = data.get('open', 0)
# # # #                     ltp = data.get('ltp', 0)
# # # #                     high = data.get('high', 0)
# # # #                     low = data.get('low', 0)
# # # #                     volume = data.get('volume', 0)

# # # #                     ot_logger.info(
# # # #                         f"SCAN_SIGNALS ({self.username}): Checking BUY signal for {symbol} | "
# # # #                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
# # # #                     )

# # # #                     if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD:
# # # #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % > {LONG_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
# # # #                         continue

# # # #                     open_low_diff_ok = False
# # # #                     if open_price > 0:
# # # #                         try:
# # # #                             open_low_diff_ok = ((open_price - low) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # # #                         except Exception:
# # # #                             open_low_diff_ok = False

# # # #                     if (open_price == low or open_low_diff_ok) and ltp >= high and volume > 2500:
                        
# # # #                         # --- Circuit Limit Check for BUY ---
# # # #                         limits = circuit_limits.get(symbol, {})
# # # #                         upper_limit = limits.get('upper')
# # # #                         if upper_limit is None: upper_limit = float('inf')
                        
# # # #                         if ltp >= upper_limit:
# # # #                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): BUY for {symbol} blocked. Price at upper circuit.")
# # # #                             continue
                        
# # # #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): All BUY conditions met for {symbol}. Initiating trade.")
# # # #                         data['symbol'] = symbol
# # # #                         self.initiate_trade(data, 'CE')
# # # #                     else:
# # # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): BUY conditions not met for {symbol}. "
# # # #                                         f"Open==Low: {open_price==low}, "
# # # #                                         f"LTP>=High: {ltp>=high}, "
# # # #                                         f"Vol>2500: {volume>2500}")

# # # #         # Handle PE (SELL) signals during put hours
# # # #         if now_time >= self.account.option_put_start_time and put_trades_today < self.account.option_max_put_trades:
# # # #             losers = self._get_redis_json('fno_losers', [])
# # # #             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Retrieved {len(losers)} top losers from cash market.")
# # # #             put_candidates = self._filter_candidates(losers, 'PE')
# # # #             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Found {len(put_candidates)} F&O put candidates after filtering.")
# # # #             for stock in put_candidates:
# # # #                 symbol = stock.get('symbol')
# # # #                 if not symbol:
# # # #                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
# # # #                     continue
# # # #                 if symbol in fno_stocks and symbol not in traded_today:
# # # #                     data = live_ohlc_data.get(symbol)
# # # #                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']):
# # # #                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
# # # #                         continue
                    
# # # #                     open_price = data.get('open', 0)
# # # #                     ltp = data.get('ltp', 0)
# # # #                     high = data.get('high', 0)
# # # #                     low = data.get('low', 0)
# # # #                     volume = data.get('volume', 0)
                    
# # # #                     ot_logger.info(
# # # #                         f"SCAN_SIGNALS ({self.username}): Checking SELL signal for {symbol} | "
# # # #                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
# # # #                     )

# # # #                     if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD:
# # # #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % < {SHORT_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
# # # #                         continue

# # # #                     open_high_diff_ok = False
# # # #                     if open_price > 0:
# # # #                         try:
# # # #                             open_high_diff_ok = ((high - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # # #                         except Exception:
# # # #                             open_high_diff_ok = False

# # # #                     # FIX: Restored robust breakdown logic here, similar to the BUY signal, but inverted.
# # # #                     # if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 2500:
# # # #                     if  ltp >200 and volume > 2500:
                        
# # # #                         # --- Circuit Limit Check for SELL ---
# # # #                         limits = circuit_limits.get(symbol, {})
# # # #                         lower_limit = limits.get('lower')
# # # #                         if lower_limit is None: lower_limit = float('-inf')

# # # #                         if ltp <= lower_limit:
# # # #                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): SELL for {symbol} blocked. Price at lower circuit.")
# # # #                             continue
                        
# # # #                         ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): All SELL conditions met for {symbol}. Initiating trade.")
# # # #                         data['symbol'] = symbol
# # # #                         self.initiate_trade(data, 'PE')
# # # #                     else:
# # # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): SELL conditions not met for {symbol}. "
# # # #                                         f"Open==High: {open_price==high}, "
# # # #                                         f"LTP<=Low: {ltp<=low}, "
# # # #                                         f"Vol>2500: {volume>2500}")

# # # #     def initiate_trade(self, stock_data, option_type):
# # # #         """
# # # #         Full trade initiation flow: Reserves slot, finds contract, checks liquidity/capital,
# # # #         places entry order (padded limit), and commits on success.
# # # #         Rolls back on any failure.
# # # #         """
# # # #         underlying_symbol = stock_data['symbol']
# # # #         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

# # # #         # FIX: Use the specific entry lock (on underlying symbol for entry)
# # # #         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
# # # #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
# # # #             return

# # # #         reservation_id = None
# # # #         trade = None

# # # #         # Mark symbol as monitored to prevent duplicates
# # # #         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
# # # #         if not redis_client.sadd(monitored_key, underlying_symbol):
# # # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): {underlying_symbol} is already being monitored. Skipping.")
# # # #             self._release_symbol_lock(underlying_symbol, 'entry')
# # # #             return

# # # #         try:
# # # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Reserving trade slot for {underlying_symbol}...")
# # # #             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
# # # #             if not reservation_id:
# # # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Failed to reserve trade slot. Aborting trade for {underlying_symbol}.")
# # # #                 return

# # # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Finding best option contract for {underlying_symbol}...")
# # # #             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
# # # #             if not option_symbol:
# # # #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Could not find a suitable option contract. Aborting trade.")
# # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # # #                 raise ValueError("Could not find a suitable option contract.")

# # # #             quantity = lot_size * self.account.option_lots
# # # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Selected contract: {option_symbol}, Lot Size: {lot_size}, Total Quantity: {quantity}")

# # # #             if not self._check_liquidity(option_symbol, quantity):
# # # #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Trade aborted for {option_symbol} due to failed liquidity check.")
# # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # # #                 return

# # # #             if self.account.option_max_lot_size_limit > 0 and lot_size > self.account.option_max_lot_size_limit:
# # # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Trade for {underlying_symbol} IGNORED. Lot size ({lot_size}) exceeds user limit ({self.account.option_max_lot_size_limit}).")
# # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # # #                 return

# # # #             limit_price, required_capital = self._calculate_order_details(option_symbol, lot_size)

# # # #             if not self._has_sufficient_capital(required_capital, option_symbol):
# # # #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Insufficient capital. Required: {required_capital}, Wallet: {self._get_redis_json(self.wallet_key) or 0}. Aborting trade.")
# # # #                 raise ValueError("Insufficient capital.")

# # # #             # Create trade record in DB
# # # #             with transaction.atomic():
# # # #                 trade = AlgoTrade.objects.create(
# # # #                     account=self.account, symbol=option_symbol, transaction_type='BUY',
# # # #                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
# # # #                     status='PENDING_ENTRY', entry_time=timezone.now()
# # # #                 )
# # # #                 self._update_account_trade_count(option_type, 1)

# # # #             # Place the actual order
# # # #             order_id = self.place_order_with_retry(
# # # #                 exchange=self.kite.EXCHANGE_NFO,
# # # #                 tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
# # # #                 quantity=quantity, product=self.kite.PRODUCT_MIS,
# # # #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
# # # #             )

# # # #             # Update trade with order ID
# # # #             with transaction.atomic():
# # # #                 trade.entry_order_id = order_id
# # # #                 trade.save(update_fields=['entry_order_id'])

# # # #             self._commit_reservation(reservation_id, option_type, underlying_symbol)
# # # #             reservation_id = None

# # # #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # # #             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}")

# # # #         except (ValueError, OrderException, GeneralException) as e:
# # # #             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
# # # #             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
# # # #             if trade and trade.id:
# # # #                 trade.status = 'FAILED'
# # # #                 trade.save(update_fields=['status'])
# # # #             self._update_account_trade_count(option_type, -1)
# # # #         finally:
# # # #             if reservation_id:
# # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # # #             redis_client.srem(monitored_key, underlying_symbol)
# # # #             # FIX: Release the entry lock
# # # #             self._release_symbol_lock(underlying_symbol, 'entry')


# # # #     def _check_liquidity(self, symbol, quantity_needed):
# # # #         """
# # # #         Pre-trade liquidity check using market depth from Redis.
# # # #         Ensures low spread and sufficient ask quantity for the trade size.
# # # #         """
# # # #         try:
# # # #             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #             depth = live_ohlc_data.get(symbol, {}).get('depth', {})

# # # #             bids = depth.get('buy', [])
# # # #             asks = depth.get('sell', [])
# # # #             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): Checking depth for {symbol}. Bids: {len(bids)}, Asks: {len(asks)}")

# # # #             if not bids or not asks:
# # # #                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
# # # #                 if ltp > 0:
# # # #                     ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. No depth, but LTP > 0. Proceeding with caution.")
# # # #                     return True

# # # #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. No bids, asks, or live price found.")
# # # #                 return False

# # # #             best_bid = bids[0]['price']
# # # #             best_ask = asks[0]['price']
# # # #             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')

# # # #             if spread > 0.05:
# # # #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. High spread: {spread:.2%}")
# # # #                 return False

# # # #             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
# # # #             if total_ask_quantity < quantity_needed:
# # # #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. Insufficient depth: {total_ask_quantity} < {quantity_needed}")
# # # #                 return False

# # # #             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. Spread: {spread:.2%}, Depth: {total_ask_quantity}")
# # # #             return True
# # # #         except Exception as e:
# # # #             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
# # # #             return False

# # # #     def _get_exit_limit_price(self, symbol, is_profit_taking):
# # # #         """
# # # #         Calculates padded limit price for exit orders.
# # # #         Adjusts padding based on profit-taking (more aggressive) vs. SL.
# # # #         """
# # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')

# # # #         if not market_depth or not market_depth[0].get('price'):
# # # #             raise ValueError(f"Illiquid contract on exit: {symbol}")

# # # #         best_bid_price = market_depth[0]['price']

# # # #         if is_profit_taking:
# # # #             # Use padding to increase the likelihood of fill on a profit-taking exit
# # # #             padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
# # # #         else:
# # # #             # On stop loss, be slightly more aggressive towards the market price
# # # #             padded_price = best_bid_price * (1 - (ORDER_PADDING_PCT / 2)) 

# # # #         price = round_to_tick(padded_price)
# # # #         ot_logger.debug(f"GET_EXIT_PRICE ({self.username}): For {symbol}, Best Bid: {best_bid_price}, Padded Limit: {price}")
# # # #         return price

# # # #     def _get_entry_limit_price(self, symbol):
# # # #         """
# # # #         Calculates padded limit price for entry chases.
# # # #         Ensures aggressive entry even in recovery scenarios.
# # # #         """
# # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('sell')

# # # #         if not market_depth or not market_depth[0].get('price'):
# # # #             raise ValueError(f"Illiquid contract on entry chase: {symbol}")

# # # #         best_ask_price = market_depth[0]['price']
# # # #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# # # #         price = round_to_tick(padded_price)
# # # #         ot_logger.debug(f"GET_ENTRY_PRICE ({self.username}): For {symbol}, Best Ask: {best_ask_price}, Padded Limit: {price}")
# # # #         return price


# # # #     def _batch_update_watermarks(self):
# # # #         """
# # # #         Batches DB updates for high/low watermarks every 5 seconds
# # # #         to reduce DB load during high-frequency monitoring.
# # # #         """
# # # #         if time.time() - self.last_watermark_update_time > 5:
# # # #             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # # #             if trades_to_update:
# # # #                 ot_logger.info(f"WATERMARK_UPDATE ({self.username}): Batch updating high water marks for {len(trades_to_update)} trades.")
# # # #                 try:
# # # #                     AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
# # # #                     self.last_watermark_update_time = time.time()
# # # #                 except Exception as e:
# # # #                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")


# # # #     def _get_redis_json(self, key, default=None):
# # # #         """
# # # #         Safely retrieves and parses JSON from Redis, returning default on error.
# # # #         """
# # # #         try:
# # # #             raw = redis_client.get(key)
# # # #             return json.loads(raw) if raw else default
# # # #         except (redis.RedisError, json.JSONDecodeError, TypeError):
# # # #             return default

# # # #     def _get_redis_set(self, key):
# # # #         """
# # # #         Retrieves a Redis set, decoding bytes and handling errors.
# # # #         """
# # # #         try:
# # # #             raw_set = redis_client.smembers(key) or set()
# # # #             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# # # #         except redis.RedisError as e:
# # # #             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
# # # #             return set()

# # # #     def _filter_candidates(self, candidates, option_type):
# # # #         """
# # # #         Filters signal candidates by sector (if enabled) and change threshold.
# # # #         Prioritizes top sectors for better signal quality.
# # # #         """
# # # #         if not candidates:
# # # #             return []
# # # #         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

# # # #         if self.account.option_use_sector_filter:
# # # #             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
# # # #             sectors = self._get_redis_json(key, [])
# # # #             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
# # # #             original_count = len(candidates)
# # # #             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
# # # #             ot_logger.debug(
# # # #                 f"FILTER ({self.username}): After sector filter ({allowed_sectors}), "
# # # #                 f"{len(candidates)} of {original_count} remain."
# # # #             )

# # # #         if option_type == 'CE':
# # # #             threshold = self.account.option_gainer_change_threshold
# # # #             original_count = len(candidates)
# # # #             candidates = [c for c in candidates if 'change' in c and c['change'] < threshold]
# # # #             ot_logger.info(
# # # #                 f"FILTER ({self.username}): After CE change % filter (<{threshold}%), "
# # # #                 f"{len(candidates)} of {original_count} remain."
# # # #             )
# # # #         else:
# # # #             threshold = self.account.option_loser_change_threshold
# # # #             original_count = len(candidates)
# # # #             candidates = [c for c in candidates if 'change' in c and c['change'] > threshold]
# # # #             ot_logger.info(
# # # #                 f"FILTER ({self.username}): After PE change % filter (>{threshold}%), "
# # # #                 f"{len(candidates)} of {original_count} remain."
# # # #             )

# # # #         return candidates

# # # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # # #     def place_order_with_retry(self, **kwargs):
# # # #         """
# # # #         Places a broker order with retry logic (up to 3 attempts with exponential backoff).
# # # #         Logs params and results for auditing. Retries on non-TokenException errors.
# # # #         """
# # # #         log_kwargs = kwargs.copy()
# # # #         ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
# # # #         try:
# # # #             order_id = self.kite.place_order(variety=self.kite.VARIETY_REGULAR, **kwargs)
# # # #             ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
# # # #             return order_id
# # # #         except Exception as e:
# # # #             ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
# # # #             raise


# # # # # Utility function used by _subscribe_open_trade_token
# # # # def safe_int(x, default=None):
# # # #     """
# # # #     Safely converts input to an integer, handling strings/floats with fallbacks.
# # # #     Used for token conversion to ensure WebSocket compatibility.
# # # #     """
# # # #     try:
# # # #         return int(x)
# # # #     except Exception:
# # # #         try:
# # # #             return int(float(x))
# # # #         except Exception:
# # # #             return default

# # # import json
# # # import redis
# # # import ssl
# # # import logging
# # # import math
# # # import time
# # # import calendar
# # # import threading
# # # import uuid
# # # import os
# # # from datetime import datetime, timedelta, date, time as dt_time
# # # from io import StringIO
# # # from collections import defaultdict

# # # import pytz
# # # from django.conf import settings
# # # from django.db import transaction
# # # from django.utils import timezone
# # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type

# # # from .models import Account, AlgoTrade
# # # from .utils import (
# # #     is_market_open, get_kite, get_strike_step, send_telegram_message,
# # #     round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
# # # )

# # # ot_logger = logging.getLogger(__name__)
# # # redis_client = get_redis_connection()
# # # # --- Timezone ---
# # # IST = pytz.timezone('Asia/Kolkata')

# # # # --- Constants ---
# # # MAX_CHASES = 25 # The number of times to chase an unfilled order
# # # DAYS_FOR_EXPIRY_ROLLOVER = 3
# # # AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# # # ORDER_PADDING_PCT = 0.05 # 5% padding for aggressive limit orders
# # # # FIX: Decreased lock timeout for greater concurrency
# # # LOCK_TIMEOUT_SECONDS = 10
# # # API_RECONCILIATION_INTERVAL_MINUTES = 5

# # # def json_date_converter(o):
# # #     """Converts date objects to ISO 8601 string format for JSON serialization."""
# # #     if isinstance(o, date):
# # #         return o.isoformat()
# # #     raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


# # # def cache_nfo_instruments_for_day():
# # #     """Fetches all NFO instruments and caches them in Redis for fast access by trading clients."""
# # #     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
# # #     try:
# # #         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# # #         if not master_account:
# # #             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
# # #             return

# # #         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
# # #         kite = get_kite(master_account)
# # #         nfo_list = kite.instruments("NFO")

# # #         structured_instruments = defaultdict(list)
# # #         for inst in nfo_list:
# # #             if 'expiry' in inst and isinstance(inst['expiry'], date):
# # #                 inst['expiry'] = inst['expiry'].isoformat()
# # #             
# # #             underlying = inst.get('name')
# # #             if underlying:
# # #                 structured_instruments[underlying].append(inst)

# # #         if structured_instruments:
# # #             redis_client.set('nfo_instrument_cache', json.dumps(structured_instruments), ex=86400)
# # #             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
# # #         else:
# # #             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
# # #     except Exception as e:
# # #         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# # # class OptionsTradingClient:
# # #     """
# # #     Manages all live options trading logic for a single user account.
# # #     Refactored for stability with atomic transactions and an aggressive order chaser.
# # #     """
# # #     def __init__(self, account):
# # #         self.account = account
# # #         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
# # #         self.kite = get_kite(account)
# # #         self.is_running = True
# # #         self.lock = threading.Lock()
# # #         self.nfo_instruments = {}
# # #         self.nfo_lookup_map = {}
# # #         self.open_trades_cache = {}
# # #         self.last_settings_refresh = time.time()
# # #         self.last_watermark_update_time = time.time()
# # #         self.last_api_reconciliation_time = time.time()
# # #         self.api_reconciliation_interval_minutes = API_RECONCILIATION_INTERVAL_MINUTES

# # #         today_str = datetime.now(IST).date().isoformat()
# # #         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
# # #         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
# # #         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
# # #         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
# # #         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
# # #         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
# # #         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
# # #         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
# # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # #         
# # #         self.redis_pubsub = redis_client.pubsub()
# # #         self.order_update_channel = f"order_updates:{self.account.id}"
# # #         self.websocket_pubsub_channel = 'subscribe_tokens' # Channel used by FnoTickerManager for dynamic tokens

# # #         try:
# # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
# # #             if not redis_client:
# # #                 raise ConnectionError("Redis client unavailable.")
# # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Redis connection successful.")

# # #             if not all([
# # #                 self.account.option_wallet and self.account.option_wallet > 0,
# # #                 self.account.option_lots and self.account.option_lots > 0,
# # #                 self.account.option_max_total_trades and self.account.option_max_total_trades > 0
# # #             ]):
# # #                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
# # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Account configuration validated.")

# # #             if not self._load_nfo_instruments_from_cache():
# # #                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
# # #             
# # #             self._sync_option_trade_and_pnl_from_db()
# # #             self.load_open_trades()
# # #             
# # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

# # #         except Exception as e:
# # #             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
# # #             self.is_running = False

# # #     def _load_nfo_instruments_from_cache(self):
# # #         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
# # #         try:
# # #             nfo_cache_raw = redis_client.get('nfo_instrument_cache')
# # #             if nfo_cache_raw:
# # #                 if isinstance(nfo_cache_raw, bytes):
# # #                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
# # #                 self.nfo_instruments = json.loads(nfo_cache_raw)

# # #                 self.nfo_lookup_map = {}
# # #                 for underlying, contracts in self.nfo_instruments.items():
# # #                     for inst in contracts:
# # #                         tradingsymbol = inst.get('tradingsymbol')
# # #                         if tradingsymbol:
# # #                             # Store entire instrument dict, ensuring token is present
# # #                             if inst.get('instrument_token') or inst.get('token'):
# # #                                 self.nfo_lookup_map[tradingsymbol] = inst
# # #                 
# # #                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
# # #                 return True
# # #             else:
# # #                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
# # #                 return False
# # #         except (redis.RedisError, json.JSONDecodeError) as e:
# # #             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
# # #             return False
# # #         except Exception as e:
# # #             ot_logger.exception(f"NFO_LOAD ({self.username}): An unexpected error occurred while loading NFO instruments: {e}")
# # #             return False

# # #     def _subscribe_open_trade_token(self, symbol):
# # #         """
# # #         NEW: Publishes the token of a newly opened trade to the FnoTickerManager,
# # #         ensuring it is permanently subscribed and monitored.
# # #         """
# # #         inst = self.nfo_lookup_map.get(symbol)
# # #         token = None
# # #         if inst:
# # #             # Use safe_int to ensure token is proper integer type for WebSocket subscription
# # #             token = safe_int(inst.get('instrument_token') or inst.get('token'))

# # #         if token:
# # #             try:
# # #                 # The data must be a JSON array of tokens (as expected by FnoTickerManager)
# # #                 redis_client.publish(self.websocket_pubsub_channel, json.dumps([token]))
# # #                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
# # #             except Exception as e:
# # #                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
# # #         else:
# # #             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}. Cannot ensure monitoring.")

# # #     def _listen_for_order_updates(self):
# # #         """
# # #         Runs in a separate thread, listening to Redis Pub/Sub for real-time
# # #         order updates and triggering instant reconciliation. This is the main event-driven pipeline.
# # #         """
# # #         try:
# # #             self.redis_pubsub.subscribe(self.order_update_channel)
# # #             ot_logger.info(f"PUBSUB ({self.username}): Subscribed to '{self.order_update_channel}' for order updates.")
# # #             
# # #             for message in self.redis_pubsub.listen():
# # #                 if message['type'] == 'message':
# # #                     order_data = json.loads(message['data'])
# # #                     order_id = order_data.get('order_id')
# # #                     order_status = order_data.get('status')
# # #                     
# # #                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

# # #                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
# # #                     
# # #                     if trade_to_reconcile:
# # #                         # CRITICAL FIX: Removed the global self.lock here to allow instantaneous PubSub processing
# # #                         
# # #                         # Handle status changes that require immediate action (reconciliation or chasing)
# # #                         if order_status == 'COMPLETE':
# # #                             if trade_to_reconcile.status == 'PENDING_ENTRY':
# # #                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# # #                             elif trade_to_reconcile.status == 'PENDING_EXIT':
# # #                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

# # #                         # Handle failed limit orders (entry or exit) that need chasing/rollback
# # #                         elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
# # #                             if trade_to_reconcile.status == 'PENDING_ENTRY':
# # #                                 self._chase_stuck_entry(trade_to_reconcile, order_data)
# # #                             elif trade_to_reconcile.status == 'PENDING_EXIT':
# # #                                 # Call chase logic for failed exits
# # #                                 self._chase_stuck_exit(trade_to_reconcile)

# # #         except Exception as e:
# # #             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

# # #     # FIX: New function to chase stuck entry orders (only implemented for rejected/cancelled status for simplicity)
# # #     @transaction.atomic
# # #     def _chase_stuck_entry(self, trade, order_data):
# # #         # 1. Check DB for latest status under lock
# # #         trade_db = AlgoTrade.objects.select_for_update().get(id=trade.id)

# # #         order_status = order_data.get('status')

# # #         if order_status in ['REJECTED', 'CANCELLED']:
# # #             # The order failed immediately. Roll back the trade count and mark as FAILED.
# # #             self._handle_failed_placement(trade_db, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry rejected/cancelled by broker: {order_data.get('status_message')}")
# # #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed immediately. Rolled back.")
# # #             
# # #         elif order_status == 'OPEN':
# # #             # Order is still pending. We don't want to get stuck here.
# # #             # For now, we only handle explicit rejects/completes via PubSub. 
# # #             # The periodic API reconciliation will handle stuck 'OPEN' entries if they linger too long.
# # #             ot_logger.debug(f"CHASE_ENTRY ({self.username}): Entry order {trade.id} remains OPEN. Awaiting fill or API reconciliation.")


# # #     # FIX: New function to chase failed limit exits with a Market Order
# # #     @transaction.atomic
# # #     def _chase_stuck_exit(self, trade):
# # #         # 1. Check DB for latest status under lock
# # #         trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # #         if trade.status != 'PENDING_EXIT':
# # #             ot_logger.info(f"CHASE_EXIT ({self.username}): Trade {trade.id} already handled.")
# # #             return

# # #         ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Rejected/Cancelled). Initiating Market Order chase.")

# # #         # 2. Cancel the previous failed order (if not already cancelled by broker)
# # #         try:
# # #             if trade.exit_order_id:
# # #                 self.kite.cancel_order(trade.exit_order_id)
# # #                 ot_logger.info(f"CHASE_EXIT ({self.username}): Successfully cancelled previous order {trade.exit_order_id}.")
# # #         except Exception as e:
# # #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Could not cancel previous order {trade.exit_order_id}. Assuming cancelled or finalized by broker: {e}")

# # #         # 3. Place new Market Order (guaranteed fill)
# # #         exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# # #         new_order_id = self.place_order_with_retry(
# # #             variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # #             tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # #             quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # #             order_type=self.kite.ORDER_TYPE_MARKET
# # #         )

# # #         # 4. Update DB with new order ID
# # #         trade.exit_order_id = new_order_id
# # #         trade.save(update_fields=['exit_order_id'])

# # #         ot_logger.info(f"CHASE_EXIT ({self.username}): New Market Exit placed for {trade.symbol}. Order ID: {new_order_id}")
# # #         # Let the PUBSUB listener handle the final 'COMPLETE' reconciliation for the new Market Order

# # #     def _acquire_symbol_lock(self, symbol, lock_type):
# # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # #         return redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)

# # #     def _release_symbol_lock(self, symbol, lock_type):
# # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # #         redis_client.delete(lock_key)

# # #     @transaction.atomic
# # #     def _reconcile_entry_from_event(self, trade_id, order_data):
# # #         # FIX: Acquire the entry lock
# # #         if not self._acquire_symbol_lock(trade_id, 'entry'):
# # #             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # #             return

# # #         trade = None
# # #         try:
# # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # #             last_order_status = order_data.get('status')
# # #             
# # #             if last_order_status == 'COMPLETE':
# # #                 filled_quantity = order_data.get('filled_quantity', 0)
# # #                 if filled_quantity > 0:
# # #                     trade.status = 'OPEN'
# # #                     trade.entry_price = order_data['average_price']
# # #                     if filled_quantity < trade.quantity:
# # #                         trade.quantity = filled_quantity
# # #                     trade.high_water_mark = trade.entry_price
# # #                     trade.low_water_mark = trade.entry_price
# # #                     trade.save()
# # #                     self.open_trades_cache[trade.id] = trade
# # #                     ot_logger.info(f"OPTIONS ({self.username}): Reconciled entry to OPEN for {trade.symbol} from event. Starting live monitoring.")
# # #                     # CRITICAL FIX: Ensure WebSocket subscribes to this new open trade's token
# # #                     self._subscribe_open_trade_token(trade.symbol) 
# # #                 else:
# # #                     self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')
# # #             # The chasing logic is now in _chase_stuck_entry, so if it's rejected/cancelled, we handle it there.
# # #         except AlgoTrade.DoesNotExist:
# # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found in DB.")
# # #         except Exception as e:
# # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
# # #         finally:
# # #             # FIX: Release the entry lock
# # #             if trade:
# # #                 self._release_symbol_lock(trade.id, 'entry')

# # #     @transaction.atomic
# # #     def _reconcile_exit_from_event(self, trade_id, order_data):
# # #         # FIX: Acquire the exit lock
# # #         if not self._acquire_symbol_lock(trade_id, 'exit'):
# # #             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # #             return

# # #         trade = None
# # #         try:
# # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # #             last_order_status = order_data.get('status')

# # #             if last_order_status == 'COMPLETE':
# # #                 trade.status = 'CLOSED'
# # #                 trade.exit_price = order_data['average_price']
# # #                 trade.exit_time = timezone.now()
# # #                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# # #                 trade.pnl = pnl
# # #                 trade.save()
# # #                 
# # #                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
# # #                 
# # #                 self.open_trades_cache.pop(trade.id, None)
# # #                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol} from event.")
# # #                 redis_client.srem(self.exiting_trades_key, trade.id)

# # #             elif last_order_status in ['REJECTED', 'CANCELLED']:
# # #                 # Let the _chase_stuck_exit handle the full flow, including reverting status to OPEN if chase fails
# # #                 ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
# # #                 # The full chasing logic is now in the PubSub listener, which will call _chase_stuck_exit
# # #                 
# # #         except AlgoTrade.DoesNotExist:
# # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found in DB.")
# # #         except Exception as e:
# # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
# # #         finally:
# # #             # FIX: Release the exit lock
# # #             if trade:
# # #                 self._release_symbol_lock(trade.id, 'exit')

# # #     def _handle_failed_placement(self, trade, option_type, reason=""):
# # #         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
# # #         try:
# # #             if trade and trade.id:
# # #                 trade.status = 'FAILED'
# # #                 trade.save()
# # #             self._update_account_trade_count(option_type, -1) 
# # #         except Exception as e:
# # #             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# # #     def auto_square_off(self):
# # #         """Squares off all open positions for the day."""
# # #         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions.")
# # #         for trade in list(self.open_trades_cache.values()):
# # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # #                 self.exit_trade(trade, "Auto Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)

# # #     def check_for_expiry_day_exit(self, live_ohlc_data):
# # #         """
# # #         Checks if any open positions are for the current month's expiry and
# # #         auto-squares them off if today is the expiry day.
# # #         """
# # #         today = datetime.now(IST).date()
# # #         for trade in list(self.open_trades_cache.values()):
# # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # #                 # Find the corresponding instrument details from the cache
# # #                 contract_details = self.nfo_lookup_map.get(trade.symbol)
# # #                 if not contract_details:
# # #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): No contract details found for {trade.symbol}. Skipping.")
# # #                     continue

# # #                 expiry_date_str = contract_details.get('expiry')
# # #                 if not expiry_date_str:
# # #                     continue

# # #                 try:
# # #                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
# # #                 except ValueError:
# # #                     ot_logger.error(f"EXPIRY_CHECK ({self.username}): Invalid expiry format for {trade.symbol}: {expiry_date_str}. Skipping.")
# # #                     continue
# # #                 
# # #                 if expiry_date == today:
# # #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off.")
# # #                     self.exit_trade(trade, "Expiry Day Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)


# # #     def run(self):
# # #         if not self.is_running:
# # #             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
# # #             return

# # #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# # #         order_listener_thread.start()

# # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
# # #         while self.is_running:
# # #             try:
# # #                 self.refresh_settings_periodically()
# # #                 
# # #                 if not self.account.is_option_trading_active:
# # #                     time.sleep(60)
# # #                     continue

# # #                 now_ist = datetime.now(IST)
# # #                 is_trading_day = now_ist.weekday() < 5
# # #                 
# # #                 if is_trading_day:
# # #                     if now_ist.time() >= AUTO_SQUARE_OFF_TIME:
# # #                         self.auto_square_off()

# # #                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
# # #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# # #                     if live_ohlc_data and live_nfo_ohlc_data:
# # #                         self.check_for_expiry_day_exit(live_ohlc_data)
# # #                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
# # #                         
# # #                     if now_ist.time() >= self.account.option_trading_start_time and now_ist.time() <= self.account.option_trading_end_time:
# # #                         if live_ohlc_data:
# # #                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

# # #                     self._periodic_api_reconcile()

# # #                 time.sleep(getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1))

# # #             except TokenException as e:
# # #                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
# # #                 self.is_running = False
# # #             except Exception as e:
# # #                 ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
# # #                 time.sleep(5)
# # #         
# # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

# # #     @transaction.atomic
# # #     def _periodic_api_reconcile(self):
# # #         """
# # #         A low-frequency, API-based reconciliation check for stuck trades.
# # #         This is a failsafe and should not be relied upon for normal operation.
# # #         """
# # #         now = time.time()
# # #         if now - self.last_api_reconciliation_time < (60 * self.api_reconciliation_interval_minutes):
# # #             return

# # #         ot_logger.warning(f"OPTIONS ({self.username}): Running periodic API reconciliation for stuck trades...")
# # #         
# # #         # Query the database directly to get the ground truth
# # #         stuck_trades_db = AlgoTrade.objects.filter(
# # #             account=self.account,
# # #             status__in=['PENDING_ENTRY', 'PENDING_EXIT'],
# # #             trade_type='OPTION'
# # #         )
# # #         
# # #         if not stuck_trades_db.exists():
# # #             ot_logger.info(f"PERIODIC_RECONCILE ({self.username}): No stuck trades found in the database.")
# # #             self.last_api_reconciliation_time = now
# # #             return

# # #         for trade in stuck_trades_db:
# # #             # FIX: Use the specific entry/exit lock
# # #             lock_type = 'entry' if trade.status == 'PENDING_ENTRY' else 'exit'
# # #             if not self._acquire_symbol_lock(trade.id, lock_type):
# # #                 ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Could not acquire {lock_type} lock for trade {trade.id}. Skipping.")
# # #                 continue
# # #             
# # #             try:
# # #                 # Use a small sleep to prevent overwhelming the API on multiple stuck trades
# # #                 time.sleep(1) 
# # #                 
# # #                 if trade.status == 'PENDING_ENTRY' and trade.entry_order_id:
# # #                     ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_ENTRY trade {trade.id} for {trade.symbol}. Reconciling via API.")
# # #                     order_history = self.kite.order_history(trade.entry_order_id)
# # #                     last_order = order_history[-1] if order_history else {}
# # #                     if last_order:
# # #                         # Pass order to reconciliation event handler (this handles status OPEN if COMPLETED)
# # #                         self._reconcile_entry_from_event(trade.id, last_order)
# # #                     else:
# # #                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No order history found for entry order {trade.entry_order_id}. Marking as FAILED.")
# # #                         self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')

# # #                 elif trade.status == 'PENDING_EXIT' and trade.exit_order_id:
# # #                     ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_EXIT trade {trade.id} for {trade.symbol}. Reconciling via API.")
# # #                     order_history = self.kite.order_history(trade.exit_order_id)
# # #                     last_order = order_history[-1] if order_history else {}
# # #                     
# # #                     if last_order and last_order['status'] == 'COMPLETE':
# # #                         self._reconcile_exit_from_event(trade.id, last_order)
# # #                     elif last_order and last_order['status'] in ['REJECTED', 'CANCELLED', 'OPEN']:
# # #                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Exit order is stuck or failed. Attempting Market Chase.")
# # #                         self._chase_stuck_exit(trade)
# # #                     else:
# # #                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No definitive status found for exit order {trade.exit_order_id}. Re-attempting market exit.")
# # #                         self.exit_trade(trade, "Re-attempting stuck exit", self.kite.ORDER_TYPE_MARKET)

# # #             except Exception as e:
# # #                 ot_logger.error(f"PERIODIC_RECONCILE ({self.username}): Error during API reconciliation for trade {trade.id}: {e}")
# # #             finally:
# # #                 # FIX: Release the specific lock
# # #                 self._release_symbol_lock(trade.id, lock_type)

# # #         self.last_api_reconciliation_time = now

# # #     def refresh_settings_periodically(self):
# # #         if time.time() - self.last_settings_refresh > 60:
# # #             ot_logger.info(f"SETTINGS_REFRESH ({self.username}): Refreshing account settings from DB.")
# # #             self.account.refresh_from_db()
# # #             self.last_settings_refresh = time.time()

# # #     def _sync_option_trade_and_pnl_from_db(self):
# # #         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
# # #         today = datetime.now(IST).date()
# # #         self.account.refresh_from_db()

# # #         if self.account.option_last_trade_date != today:
# # #             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
# # #             self.account.option_last_trade_date = today
# # #             self.account.option_call_trades_today = 0
# # #             self.account.option_put_trades_today = 0
# # #             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
# # #             redis_client.delete(self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key)
# # #             redis_client.set(self.daily_pnl_key, 0, ex=86400)
# # #         else:
# # #             ot_logger.info(f"SYNC ({self.username}): Same trading day. Calculating realized P&L from DB.")
# # #             today_start = IST.localize(datetime.combine(today, dt_time.min))
# # #             closed_pnl = sum(t.pnl for t in AlgoTrade.objects.filter(
# # #                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
# # #             ) if t.pnl is not None)
# # #             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
# # #             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

# # #         pipe = redis_client.pipeline()
# # #         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:CE", self.account.option_call_trades_today)
# # #         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:PE", self.account.option_put_trades_today)
# # #         pipe.setnx(self.wallet_key, self.account.option_wallet)
# # #         pipe.expire(self.wallet_key, 86400)
# # #         pipe.execute()
# # #         ot_logger.info(f"SYNC ({self.username}): Redis state updated. CE Trades: {self.account.option_call_trades_today}, PE Trades: {self.account.option_put_trades_today}.")

# # #     def load_open_trades(self):
# # #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loading open/pending trades from DB.")
# # #         # FIX: Also load trades in PENDING_ENTRY status on startup
# # #         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
# # #         self.open_trades_cache = {}
# # #         for trade in open_trades:
# # #             if trade.status == 'OPEN' and not trade.high_water_mark:
# # #                 trade.high_water_mark = trade.entry_price
# # #             self.open_trades_cache[trade.id] = trade
# # #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

# # #     def _find_best_option_contract(self, stock_data, option_type):
# # #         underlying_symbol = stock_data['symbol']
# # #         ltp = stock_data['ltp']
# # #         ot_logger.debug(f"FIND_CONTRACT ({self.username}): For {underlying_symbol} at LTP {ltp}, type {option_type}.")
# # #         
# # #         contracts = self.nfo_instruments.get(underlying_symbol, [])
# # #         
# # #         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
# # #         
# # #         if not contracts:
# # #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} of type {option_type}.")
# # #             return None, None

# # #         today = datetime.now(IST).date()
# # #         
# # #         selected_expiry = None
# # #         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))

# # #         for expiry in all_expiries:
# # #             if expiry >= today:
# # #                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
# # #                 if contracts_at_expiry:
# # #     241                     if expiry == today and (expiry - today).days <= DAYS_FOR_EXPIRY_ROLLOVER:
# # #                                 ot_logger.info(f"FIND_CONTRACT ({self.username}): Today is expiry day ({expiry.isoformat()}). Skipping to next available contracts.")
# # #                                 continue
# # #                     selected_expiry = expiry
# # #                     break
# # #         
# # #         if not selected_expiry:
# # #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No future expiries found for {underlying_symbol}.")
# # #             return None, None

# # #         selected_expiry_str = selected_expiry.isoformat()
# # #         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
# # #         strike_step = get_strike_step(ltp)
# # #         strike_pct = self.account.option_strike_percentage / 100.0
# # #         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
# # #         target_strike = round(target_price / strike_step) * strike_step
# # #         ot_logger.info(f"FIND_CONTRACT ({self.username}): Found nearest expiry: {selected_expiry}. Target price: {target_price:.2f}, Target strike: {target_strike:.2f}")
# # #         
# # #         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
# # #         if best_match:
# # #             lot_size = best_match.get('lot_size') or 1
# # #             ot_logger.info(f"FIND_CONTRACT ({self.username}): Best match found: {best_match.get('tradingsymbol')} (strike {best_match.get('strike')}). Target strike {target_strike}. lot_size={lot_size}")
# # #             return best_match.get('tradingsymbol'), int(lot_size)
# # #         else:
# # #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} on expiry {selected_expiry}.")
# # #             return None, None

# # #     def _calculate_order_details(self, option_symbol, lot_size):
# # #         """
# # #         NEW: Uses a padded limit order to ensure an aggressive entry.
# # #         """
# # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')

# # #         if not market_depth or not market_depth[0].get('price'):
# # #             raise ValueError(f"Illiquid contract: {option_symbol}")
# # #         
# # #         best_ask_price = market_depth[0]['price']
# # #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# # #         limit_price = round_to_tick(padded_price)

# # #         required_capital = best_ask_price * lot_size * self.account.option_lots
# # #         ot_logger.debug(f"CALC_DETAILS ({self.username}): For {option_symbol}, Best Ask: {best_ask_price}, Padded Limit: {limit_price}, Capital: {required_capital}")
# # #         return limit_price, required_capital

# # #     def _has_sufficient_capital(self, required_capital, symbol):
# # #         wallet_val = float(redis_client.get(self.wallet_key) or 0)
# # #         has_capital = wallet_val >= required_capital
# # #         ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
# # #         if not has_capital:
# # #             ot_logger.warning(f"INSUFFICIENT_CAPITAL ({self.username}): For {symbol}.")
# # #         return has_capital

# # #     def _reserve_trade_slot(self, option_type, underlying_symbol):
# # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # #         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
# # #         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
# # #         
# # #         lua_script = """
# # #         local count = tonumber(redis.call('GET', KEYS[1]) or 0)
# # #         local res_count = redis.call('SCARD', KEYS[2])
# # #         if (count + res_count) < tonumber(ARGV[1]) then
# # #             redis.call('SADD', KEYS[2], ARGV[2])
# # #             redis.call('EXPIRE', KEYS[2], 300)
# # #             return 1
# # #         end; return 0
# # #         """
# # #         reservation_id = uuid.uuid4().hex
# # #         if bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id)):
# # #             ot_logger.info(f"RESERVE_SLOT ({self.username}): Reserved slot for {underlying_symbol} ({option_type}), ID: {reservation_id}")
# # #             return reservation_id
# # #         else:
# # #             ot_logger.warning(f"RESERVE_SLOT_FAILED ({self.username}): {option_type} trade limit reached, cannot reserve slot.")
# # #             return None

# # #     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
# # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # #         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
# # #         
# # #         lua_script = """
# # #         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
# # #             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
# # #         end; return 0
# # #         """
# # #         if bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id)):
# # #             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

# # #     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
# # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # #         if redis_client.srem(res_key, reservation_id):
# # #             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

# # #     def _safe_decr_trade_count(self, option_type):
# # #         key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
# # #         ot_logger.debug(f"DECR_COUNT ({self.username}): Atomically decrementing Redis count for {key}.")
# # #         redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

# # #     def _update_account_trade_count(self, option_type, increment):
# # #         ot_logger.info(f"UPDATE_DB_COUNT ({self.username}): Updating DB trade count for {option_type} by {increment}.")
# # #         try:
# # #             with transaction.atomic():
# # #                 acc = Account.objects.select_for_update().get(id=self.account.id)
# # #                 if option_type == 'CE':
# # #                     acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
# # #                 else:
# # #                     acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
# # #                 acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
# # #             self.account = acc
# # #         except Exception as e:
# # #             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")
# # #             
# # #     # FIX: Default exit is now Padded Limit. Critical exits are Market.
# # #     def exit_trade(self, trade, reason="", exit_order_type=None):
# # #         """Places an exit order for a trade."""
# # #         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
# # #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# # #             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
# # #             return

# # #         try:
# # #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# # #             
# # #             with transaction.atomic():
# # #                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # #                 if trade_to_update.status != 'OPEN':
# # #                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
# # #                     return
# # #                 
# # #                 # Critical exits (auto square off, recovery) must be Market Orders
# # #                 if exit_order_type == self.kite.ORDER_TYPE_MARKET:
# # #                     order_id = self.place_order_with_retry(
# # #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # #                         order_type=self.kite.ORDER_TYPE_MARKET
# # #                     )
# # #                 else:
# # #                     # Regular Target/SL hit uses Padded Limit Order
# # #                     is_profit_taking = ("Target" in reason)
# # #                     exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
# # #                     order_id = self.place_order_with_retry(
# # #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # #                         order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# # #                     )

# # #                 trade_to_update.status = 'PENDING_EXIT'
# # #                 trade_to_update.exit_order_id = order_id
# # #                 trade_to_update.save()
# # #                 
# # #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# # #                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
# # #         except AlgoTrade.DoesNotExist:
# # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
# # #             self.open_trades_cache.pop(trade.id, None)
# # #         except Exception as e:
# # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# # #             redis_client.srem(self.exiting_trades_key, trade.id)
# # #         finally:
# # #             self._release_symbol_lock(trade.id, 'exit')

# # #     def monitor_and_manage_trades(self, live_quotes):
# # #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # #         if not open_trades:
# # #             ot_logger.debug(f"MONITOR ({self.username}): No open trades to monitor.")
# # #             return

# # #         for trade in open_trades:
# # #             ltp_data = live_quotes.get(trade.symbol)
# # #             if ltp_data and ltp_data['ltp'] > 0:
# # #                 self.check_exit_conditions(trade, ltp_data)
# # #         
# # #         self._batch_update_watermarks()

# # #     def check_exit_conditions(self, trade, ltp_data):
# # #         """
# # #         Monitors a single trade for all exit conditions and places an exit order if a condition is met.
# # #         """
# # #         ltp = ltp_data.get('ltp', trade.entry_price)
# # #         if ltp <= 0:
# # #             ot_logger.warning(f"EXIT_CHECK ({self.username}): Skipping exit check for {trade.symbol} due to zero LTP. Last price: {trade.entry_price}")
# # #             return

# # #         ot_logger.info(
# # #             f"EXIT_CHECK ({self.username}): Monitoring trade {trade.id} ({trade.symbol}). "
# # #             f"LTP: {ltp:.2f}, Entry: {trade.entry_price:.2f}, HWM: {trade.high_water_mark:.2f}, LWM: {trade.low_water_mark:.2f}"
# # #             )

# # #         exit_triggered = False
# # #         reason = ""

# # #         if trade.transaction_type == 'BUY':
# # #             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
# # #             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
# # #             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
# # #             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
# # #             
# # #             ot_logger.info(
# # #                 f"EXIT_CHECK ({self.username}): BUY trade conditions for {trade.symbol}. "
# # #                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
# # #             )
# # #             
# # #             if ltp >= target_price:
# # #                 exit_triggered = True
# # #                 reason = "Target Hit"
# # #             elif ltp <= stop_loss_price:
# # #                 exit_triggered = True
# # #                 reason = "Stop Loss Hit"
# # #             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark:
# # #                 exit_triggered = True
# # #                 reason = "Trailing SL Hit"
# # #         
# # #         else: # SELL
# # #             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
# # #             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
# # #             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
# # #             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)

# # #             ot_logger.info(
# # #                 f"EXIT_CHECK ({self.username}): SELL trade conditions for {trade.symbol}. "
# # #                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
# # #             )

# # #             if ltp <= target_price:
# # #                 exit_triggered = True
# # #                 reason = "Target Hit"
# # #             elif ltp >= stop_loss_price:
# # #                 exit_triggered = True
# # #                 reason = "Stop Loss Hit"
# # #             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark:
# # #                 exit_triggered = True
# # #                 reason = "Trailing SL Hit"
# # #         
# # #         if exit_triggered:
# # #             # FIX: Default back to Limit Order (no exit_order_type passed)
# # #             self.exit_trade(trade, reason)


# # #     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
# # #         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
# # #         traded_today = self._get_redis_set(self.traded_symbols_key)
# # #         now_time = datetime.now(IST).time()

# # #         call_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE"
# # #         put_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
# # #         
# # #         call_trades_today = int(redis_client.get(call_count_key) or 0)
# # #         put_trades_today = int(redis_client.get(put_count_key) or 0)

# # #         if (call_trades_today + put_trades_today) >= self.account.option_max_total_trades:
# # #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached. No new trades will be placed.")
# # #             return

# # #         LONG_PCT_THRESHOLD = 0.002
# # #         SHORT_PCT_THRESHOLD = -0.002
# # #         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008

# # #         if now_time >= self.account.option_call_start_time and call_trades_today < self.account.option_max_call_trades:
# # #             gainers = self._get_redis_json('fno_gainers', [])
# # #             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Retrieved {len(gainers)} top gainers from cash market.")
# # #             call_candidates = self._filter_candidates(gainers, 'CE')
# # #             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Found {len(call_candidates)} F&O call candidates after filtering.")
# # #             for stock in call_candidates:
# # #                 symbol = stock.get('symbol')
# # #                 if not symbol:
# # #                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
# # #                     continue
# # #                 if symbol in fno_stocks and symbol not in traded_today:
# # #                     data = live_ohlc_data.get(symbol)
# # #                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']):
# # #                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
# # #                         continue
# # #                     
# # #                     open_price = data.get('open', 0)
# # #                     ltp = data.get('ltp', 0)
# # #                     high = data.get('high', 0)
# # #                     low = data.get('low', 0)
# # #                     volume = data.get('volume', 0)

# # #                     ot_logger.info(
# # #                         f"SCAN_SIGNALS ({self.username}): Checking BUY signal for {symbol} | "
# # #                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
# # #                     )

# # #                     if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD:
# # #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % > {LONG_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
# # #                         continue

# # #                     open_low_diff_ok = False
# # #                     if open_price > 0:
# # #                         try:
# # #                             open_low_diff_ok = ((open_price - low) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # #                         except Exception:
# # #                             open_low_diff_ok = False

# # #                     if (open_price == low or open_low_diff_ok) and ltp >= high and volume > 2500:
# # #                         
# # #                         # --- Circuit Limit Check for BUY ---
# # #                         limits = circuit_limits.get(symbol, {})
# # #                         upper_limit = limits.get('upper')
# # #                         if upper_limit is None: upper_limit = float('inf')
# # #                         
# # #                         if ltp >= upper_limit:
# # #                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): BUY for {symbol} blocked. Price at upper circuit.")
# # #                             continue
# # #                         
# # #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): All BUY conditions met for {symbol}. Initiating trade.")
# # #                         data['symbol'] = symbol
# # #                         self.initiate_trade(data, 'CE')
# # #                     else:
# # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): BUY conditions not met for {symbol}. "
# # #                                         f"Open==Low: {open_price==low}, "
# # #                                         f"LTP>=High: {ltp>=high}, "
# # #                                         f"Vol>2500: {volume>2500}")

# # #         if now_time >= self.account.option_put_start_time and put_trades_today < self.account.option_max_put_trades:
# # #             losers = self._get_redis_json('fno_losers', [])
# # #             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Retrieved {len(losers)} top losers from cash market.")
# # #             put_candidates = self._filter_candidates(losers, 'PE')
# # #             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Found {len(put_candidates)} F&O put candidates after filtering.")
# # #             for stock in put_candidates:
# # #                 symbol = stock.get('symbol')
# # #                 if not symbol:
# # #                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
# # #                     continue
# # #                 if symbol in fno_stocks and symbol not in traded_today:
# # #                     data = live_ohlc_data.get(symbol)
# # #                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']):
# # #                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
# # #                         continue
# # #                     
# # #                     open_price = data.get('open', 0)
# # #                     ltp = data.get('ltp', 0)
# # #                     high = data.get('high', 0)
# # #                     low = data.get('low', 0)
# # #                     volume = data.get('volume', 0)
# # #                     
# # #                     ot_logger.info(
# # #                         f"SCAN_SIGNALS ({self.username}): Checking SELL signal for {symbol} | "
# # #                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
# # #                     )

# # #                     if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD:
# # #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % < {SHORT_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
# # #                         continue

# # #                     open_high_diff_ok = False
# # #                     if open_price > 0:
# # #                         try:
# # #                             open_high_diff_ok = ((high - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # #                         except Exception:
# # #                             open_high_diff_ok = False

# # #                     # FIX: Restored robust breakdown logic here, similar to the BUY signal, but inverted.
# # #                     if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 2500:
# # #                         
# # #                         # --- Circuit Limit Check for SELL ---
# # #                         limits = circuit_limits.get(symbol, {})
# # #                         lower_limit = limits.get('lower')
# # #                         if lower_limit is None: lower_limit = float('-inf')

# # #                         if ltp <= lower_limit:
# # #                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): SELL for {symbol} blocked. Price at lower circuit.")
# # #                             continue
# # #                         
# # #                         ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): All SELL conditions met for {symbol}. Initiating trade.")
# # #                         data['symbol'] = symbol
# # #                         self.initiate_trade(data, 'PE')
# # #                     else:
# # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): SELL conditions not met for {symbol}. "
# # #                                         f"Open==High: {open_price==high}, "
# # #                                         f"LTP<=Low: {ltp<=low}, "
# # #                                         f"Vol>2500: {volume>2500}")

# # #     def initiate_trade(self, stock_data, option_type):
# # #         """Places a new option trade after all conditions are met."""
# # #         underlying_symbol = stock_data['symbol']
# # #         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

# # #         # FIX: Use the specific entry lock (on underlying symbol for entry)
# # #         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
# # #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
# # #             return

# # #         reservation_id = None
# # #         trade = None

# # #         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
# # #         if not redis_client.sadd(monitored_key, underlying_symbol):
# # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): {underlying_symbol} is already being monitored. Skipping.")
# # #             self._release_symbol_lock(underlying_symbol, 'entry')
# # #             return

# # #         try:
# # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Reserving trade slot for {underlying_symbol}...")
# # #             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
# # #             if not reservation_id:
# # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Failed to reserve trade slot. Aborting trade for {underlying_symbol}.")
# # #                 return

# # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Finding best option contract for {underlying_symbol}...")
# # #             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
# # #             if not option_symbol:
# # #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Could not find a suitable option contract. Aborting trade.")
# # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # #                 raise ValueError("Could not find a suitable option contract.")

# # #             quantity = lot_size * self.account.option_lots
# # #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Selected contract: {option_symbol}, Lot Size: {lot_size}, Total Quantity: {quantity}")

# # #             if not self._check_liquidity(option_symbol, quantity):
# # #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Trade aborted for {option_symbol} due to failed liquidity check.")
# # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # #                 return

# # #             if self.account.option_max_lot_size_limit > 0 and lot_size > self.account.option_max_lot_size_limit:
# # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Trade for {underlying_symbol} IGNORED. Lot size ({lot_size}) exceeds user limit ({self.account.option_max_lot_size_limit}).")
# # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # #                 return

# # #             limit_price, required_capital = self._calculate_order_details(option_symbol, lot_size)

# # #             if not self._has_sufficient_capital(required_capital, option_symbol):
# # #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Insufficient capital. Required: {required_capital}, Wallet: {self._get_redis_json(self.wallet_key) or 0}. Aborting trade.")
# # #                 raise ValueError("Insufficient capital.")

# # #             with transaction.atomic():
# # #                 trade = AlgoTrade.objects.create(
# # #                     account=self.account, symbol=option_symbol, transaction_type='BUY',
# # #                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
# # #                     status='PENDING_ENTRY', entry_time=timezone.now()
# # #                 )
# # #                 self._update_account_trade_count(option_type, 1)

# # #             order_id = self.place_order_with_retry(
# # #                 exchange=self.kite.EXCHANGE_NFO,
# # #                 tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
# # #                 quantity=quantity, product=self.kite.PRODUCT_MIS,
# # #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
# # #             )

# # #             with transaction.atomic():
# # #                 trade.entry_order_id = order_id
# # #                 trade.save(update_fields=['entry_order_id'])

# # #             self._commit_reservation(reservation_id, option_type, underlying_symbol)
# # #             reservation_id = None

# # #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # #             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}")

# # #         except (ValueError, OrderException, GeneralException) as e:
# # #             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
# # #             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
# # #             if trade and trade.id:
# # #                 trade.status = 'FAILED'
# # #                 trade.save(update_fields=['status'])
# # #             self._update_account_trade_count(option_type, -1)
# # #         finally:
# # #             if reservation_id:
# # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# # #             redis_client.srem(monitored_key, underlying_symbol)
# # #             # FIX: Release the entry lock
# # #             self._release_symbol_lock(underlying_symbol, 'entry')


# # #     def monitor_and_manage_trades(self, live_quotes):
# # #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # #         if not open_trades:
# # #             ot_logger.debug(f"MONITOR ({self.username}): No open trades to monitor.")
# # #             return

# # #         for trade in open_trades:
# # #             ltp_data = live_quotes.get(trade.symbol)
# # #             if ltp_data and ltp_data['ltp'] > 0:
# # #                 self.check_exit_conditions(trade, ltp_data)

# # #         self._batch_update_watermarks()

# # #     def _check_liquidity(self, symbol, quantity_needed):
# # #         """
# # #         Performs a pre-trade check for liquidity based on depth data from Redis.
# # #         Returns True if liquid enough, False otherwise.
# # #         """
# # #         try:
# # #             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #             depth = live_ohlc_data.get(symbol, {}).get('depth', {})

# # #             bids = depth.get('buy', [])
# # #             asks = depth.get('sell', [])
# # #             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): Checking depth for {symbol}. Bids: {len(bids)}, Asks: {len(asks)}")

# # #             if not bids or not asks:
# # #                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
# # #                 if ltp > 0:
# # #                     ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. No depth, but LTP > 0. Proceeding with caution.")
# # #                     return True

# # #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. No bids, asks, or live price found.")
# # #                 return False

# # #             best_bid = bids[0]['price']
# # #             best_ask = asks[0]['price']
# # #             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')

# # #             if spread > 0.05:
# # #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. High spread: {spread:.2%}")
# # #                 return False

# # #             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
# # #             if total_ask_quantity < quantity_needed:
# # #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. Insufficient depth: {total_ask_quantity} < {quantity_needed}")
# # #                 return False

# # #             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. Spread: {spread:.2%}, Depth: {total_ask_quantity}")
# # #             return True
# # #         except Exception as e:
# # #             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
# # #             return False

# # #     def _get_exit_limit_price(self, symbol, is_profit_taking):
# # #         """
# # #         NEW: Calculates a padded limit price for exits based on exit type.
# # #         """
# # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')

# # #         if not market_depth or not market_depth[0].get('price'):
# # #             raise ValueError(f"Illiquid contract on exit: {symbol}")

# # #         best_bid_price = market_depth[0]['price']

# # #         if is_profit_taking:
# # #             # Use padding to increase the likelihood of fill on a profit-taking exit
# # #             padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
# # #         else:
# # #             # On stop loss, be slightly more aggressive towards the market price
# # #             padded_price = best_bid_price * (1 - (ORDER_PADDING_PCT / 2)) 

# # #         price = round_to_tick(padded_price)
# # #         ot_logger.debug(f"GET_EXIT_PRICE ({self.username}): For {symbol}, Best Bid: {best_bid_price}, Padded Limit: {price}")
# # #         return price

# # #     def _get_entry_limit_price(self, symbol):
# # #         """
# # #         NEW: Uses a padded limit order to ensure an aggressive entry, even during a chase.
# # #         """
# # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('sell')

# # #         if not market_depth or not market_depth[0].get('price'):
# # #             raise ValueError(f"Illiquid contract on entry chase: {symbol}")

# # #         best_ask_price = market_depth[0]['price']
# # #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# # #         price = round_to_tick(padded_price)
# # #         ot_logger.debug(f"GET_ENTRY_PRICE ({self.username}): For {symbol}, Best Ask: {best_ask_price}, Padded Limit: {price}")
# # #         return price


# # #     def _batch_update_watermarks(self):
# # #         if time.time() - self.last_watermark_update_time > 5:
# # #             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # #             if trades_to_update:
# # #                 ot_logger.info(f"WATERMARK_UPDATE ({self.username}): Batch updating high water marks for {len(trades_to_update)} trades.")
# # #                 try:
# # #                     AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
# # #                     self.last_watermark_update_time = time.time()
# # #                 except Exception as e:
# # #                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")


# # #     def _get_redis_json(self, key, default=None):
# # #         try:
# # #             raw = redis_client.get(key)
# # #             return json.loads(raw) if raw else default
# # #         except (redis.RedisError, json.JSONDecodeError, TypeError):
# # #             return default

# # #     def _get_redis_set(self, key):
# # #         try:
# # #             raw_set = redis_client.smembers(key) or set()
# # #             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# # #         except redis.RedisError as e:
# # #             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
# # #             return set()

# # #     def _filter_candidates(self, candidates, option_type):
# # #         if not candidates:
# # #             return []
# # #         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

# # #         if self.account.option_use_sector_filter:
# # #             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
# # #             sectors = self._get_redis_json(key, [])
# # #             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
# # #             original_count = len(candidates)
# # #             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
# # #             ot_logger.debug(
# # #                 f"FILTER ({self.username}): After sector filter ({allowed_sectors}), "
# # #                 f"{len(candidates)} of {original_count} remain."
# # #             )

# # #         if option_type == 'CE':
# # #             threshold = self.account.option_gainer_change_threshold
# # #             original_count = len(candidates)
# # #             candidates = [c for c in candidates if 'change' in c and c['change'] < threshold]
# # #             ot_logger.info(
# # #                 f"FILTER ({self.username}): After CE change % filter (<{threshold}%), "
# # #                 f"{len(candidates)} of {original_count} remain."
# # #             )
# # #         else:
# # #             threshold = self.account.option_loser_change_threshold
# # #             original_count = len(candidates)
# # #             candidates = [c for c in candidates if 'change' in c and c['change'] > threshold]
# # #             ot_logger.info(
# # #                 f"FILTER ({self.username}): After PE change % filter (>{threshold}%), "
# # #                 f"{len(candidates)} of {original_count} remain."
# # #             )

# # #         return candidates

# # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # #     def place_order_with_retry(self, **kwargs):
# # #         """Places a broker order with tenacity retry logic."""
# # #         log_kwargs = kwargs.copy()
# # #         ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
# # #         try:
# # #             order_id = self.kite.place_order(variety=self.kite.VARIETY_REGULAR, **kwargs)
# # #             ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
# # #             return order_id
# # #         except Exception as e:
# # #             ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
# # #             raise

# # # # Utility function used by _subscribe_open_trade_token
# # # def safe_int(x, default=None):
# # #     """Safely converts input to an integer."""
# # #     try:
# # #         return int(x)
# # #     except Exception:
# # #         try:
# # #             return int(float(x))
# # #         except Exception:
# # #             return default
# # import json
# # import redis
# # import ssl
# # import logging
# # import math
# # import time
# # import calendar
# # import threading
# # import uuid
# # import os
# # from datetime import datetime, timedelta, date, time as dt_time
# # from io import StringIO
# # from collections import defaultdict

# # import pytz
# # from django.conf import settings
# # from django.db import transaction
# # from django.utils import timezone
# # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type

# # from .models import Account, AlgoTrade
# # from .utils import (
# #     is_market_open, get_kite, get_strike_step, send_telegram_message,
# #     round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
# # )

# # # Initialize logger for options trading module
# # ot_logger = logging.getLogger(__name__)

# # # Global Redis client connection for caching and pub/sub
# # redis_client = get_redis_connection()

# # # --- Timezone Setup ---
# # # Define IST timezone for all date/time operations in Indian market context
# # IST = pytz.timezone('Asia/Kolkata')

# # # --- Constants ---
# # # Maximum number of chase attempts for unfilled orders to ensure timely execution
# # MAX_CHASES = 25
# # # Number of days before expiry to consider rollover for positions
# # DAYS_FOR_EXPIRY_ROLLOVER = 3
# # # Time to automatically square off all open positions to avoid overnight risks
# # AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# # # Percentage padding added to limit orders for more aggressive fills
# # ORDER_PADDING_PCT = 0.05  # 5% padding for aggressive limit orders
# # # Timeout in seconds for Redis locks to allow greater concurrency in multi-threaded environment
# # LOCK_TIMEOUT_SECONDS = 10
# # # Rate limit for Kite API calls (orders, history, etc.): 10 requests per second
# # KITE_RATE_LIMIT_PER_SEC = 10
# # # Redis key prefix for rate limiting
# # RATE_LIMIT_KEY_PREFIX = "kite_rate_limit"


# # def json_date_converter(o):
# #     """
# #     Converts date objects to ISO 8601 string format for JSON serialization.
# #     This ensures compatibility when storing/retrieving dates in Redis or JSON dumps.
# #     """
# #     if isinstance(o, date):
# #         return o.isoformat()
# #     raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


# # def cache_nfo_instruments_for_day():
# #     """
# #     Fetches all NFO (Nifty Futures & Options) instruments from the broker API
# #     and caches them in Redis for fast access by trading clients throughout the day.
# #     This is typically run daily at market open to avoid repeated API calls.
# #     """
# #     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
# #     try:
# #         # Retrieve the master account for fetching instruments (assumes superuser access)
# #         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# #         if not master_account:
# #             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
# #             return

# #         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
# #         # Get Kite API instance for the master account
# #         kite = get_kite(master_account)
# #         # Fetch all NFO instruments
# #         nfo_list = kite.instruments("NFO")

# #         # Structure instruments by underlying symbol for efficient lookup
# #         structured_instruments = defaultdict(list)
# #         for inst in nfo_list:
# #             # Convert expiry date to ISO string for JSON serialization
# #             if 'expiry' in inst and isinstance(inst['expiry'], date):
# #                 inst['expiry'] = inst['expiry'].isoformat()
            
# #             underlying = inst.get('name')
# #             if underlying:
# #                 structured_instruments[underlying].append(inst)

# #         if structured_instruments:
# #             # Cache the structured data in Redis with 24-hour expiry
# #             redis_client.set('nfo_instrument_cache', json.dumps(structured_instruments), ex=86400)
# #             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
# #         else:
# #             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
# #     except Exception as e:
# #         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# # class OptionsTradingClient:
# #     """
# #     Manages all live options trading logic for a single user account.
# #     Refactored for stability with atomic transactions and an aggressive order chaser.
# #     This class handles entry/exit orders, monitoring, reconciliation, and risk management.
# #     """
# #     def __init__(self, account):
# #         """
# #         Initializes the trading client for the given account.
# #         Sets up Redis keys, caches, threads, and validates configuration.
# #         """
# #         self.account = account
# #         # Extract username for logging purposes
# #         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
# #         # Initialize Kite API client
# #         self.kite = get_kite(account)
# #         # Flag to control the main trading loop
# #         self.is_running = True
# #         # Threading lock for critical sections (though minimized for concurrency)
# #         self.lock = threading.Lock()
# #         # Cache for NFO instruments structured by underlying
# #         self.nfo_instruments = {}
# #         # Lookup map for quick access by tradingsymbol
# #         self.nfo_lookup_map = {}
# #         # In-memory cache of open trades for fast monitoring
# #         self.open_trades_cache = {}
# #         # Timestamp for last settings refresh from DB
# #         self.last_settings_refresh = time.time()
# #         # Timestamp for last watermark update (high/low prices)
# #         self.last_watermark_update_time = time.time()

# #         # Generate daily Redis keys for wallet, trades, limits, etc.
# #         today_str = datetime.now(IST).date().isoformat()
# #         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
# #         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
# #         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
# #         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
# #         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
# #         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
# #         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
# #         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
# #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        
# #         # Setup Redis Pub/Sub for order updates
# #         self.redis_pubsub = redis_client.pubsub()
# #         self.order_update_channel = f"order_updates:{self.account.id}"
# #         # Channel for publishing tokens to WebSocket manager for live quotes
# #         self.websocket_pubsub_channel = 'subscribe_tokens'  # Channel used by FnoTickerManager for dynamic tokens

# #         try:
# #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
# #             # Validate Redis connection
# #             if not redis_client:
# #                 raise ConnectionError("Redis client unavailable.")
# #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Redis connection successful.")

# #             # Validate account configuration (wallet, lots, max trades must be positive)
# #             if not all([
# #                 self.account.option_wallet and self.account.option_wallet > 0,
# #                 self.account.option_lots and self.account.option_lots > 0,
# #                 self.account.option_max_total_trades and self.account.option_max_total_trades > 0
# #             ]):
# #                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
# #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Account configuration validated.")

# #             # Load NFO instruments from cache
# #             if not self._load_nfo_instruments_from_cache():
# #                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
            
# #             # Sync trade counts and P&L from DB to Redis
# #             self._sync_option_trade_and_pnl_from_db()
# #             # Load existing open trades into cache
# #             self.load_open_trades()
            
# #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")
# #             ot_logger.info(f"Simplified: WS + 1s fallback only—no periodic polling.")

# #         except Exception as e:
# #             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
# #             self.is_running = False

# #     def _rate_limited_api_call(self, func, *args, **kwargs):
# #         """
# #         Rate limiter for Kite API calls using Redis ZSET sliding window (last 1s).
# #         Enforces 10 requests/sec for order-related endpoints (place, cancel, history).
# #         Backoffs with sleep if limit hit, then retries.
# #         """
# #         key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
# #         limit = KITE_RATE_LIMIT_PER_SEC
# #         now = time.time()
# #         window = 1.0  # 1-second window

# #         while True:
# #             pipe = redis_client.pipeline()
# #             # Count calls in last window
# #             recent_count = redis_client.zcount(key, now - window, now)
# #             if recent_count < limit:
# #                 # Add current timestamp
# #                 pipe.zadd(key, {str(now): now})
# #                 # Remove old entries outside window
# #                 pipe.zremrangebyscore(key, 0, now - window)
# #                 # Short TTL for cleanup
# #                 pipe.expire(key, int(window * 2))
# #                 pipe.execute()
# #                 break
# #             else:
# #                 # Backoff: Sleep 0.1s and retry
# #                 ot_logger.warning(f"RATE_LIMIT ({self.username}): Hit {limit}/sec for {func.__name__}. Backoff 0.1s.")
# #                 time.sleep(0.1)
# #                 now = time.time()

# #         # Execute the API call
# #         try:
# #             return func(*args, **kwargs)
# #         except Exception as e:
# #             ot_logger.error(f"RATE_LIMITED_CALL ({self.username}): {func.__name__} failed: {e}")
# #             raise

# #     def _load_nfo_instruments_from_cache(self):
# #         """
# #         Loads pre-cached NFO instruments from Redis and builds a lookup map by tradingsymbol.
# #         This enables O(1) access during trade initiation and monitoring.
# #         """
# #         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
# #         try:
# #             nfo_cache_raw = redis_client.get('nfo_instrument_cache')
# #             if nfo_cache_raw:
# #                 # Handle bytes decoding if necessary
# #                 if isinstance(nfo_cache_raw, bytes):
# #                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
# #                 self.nfo_instruments = json.loads(nfo_cache_raw)

# #                 # Build lookup map for fast retrieval
# #                 self.nfo_lookup_map = {}
# #                 for underlying, contracts in self.nfo_instruments.items():
# #                     for inst in contracts:
# #                         tradingsymbol = inst.get('tradingsymbol')
# #                         if tradingsymbol:
# #                             # Ensure token is present and store full instrument dict
# #                             if inst.get('instrument_token') or inst.get('token'):
# #                                 self.nfo_lookup_map[tradingsymbol] = inst
                
# #                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
# #                 return True
# #             else:
# #                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
# #                 return False
# #         except (redis.RedisError, json.JSONDecodeError) as e:
# #             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
# #             return False
# #         except Exception as e:
# #             ot_logger.exception(f"NFO_LOAD ({self.username}): An unexpected error occurred while loading NFO instruments: {e}")
# #             return False

# #     def _subscribe_open_trade_token(self, symbol):
# #         """
# #         Publishes the instrument token of a newly opened trade to the FnoTickerManager
# #         via Redis Pub/Sub, ensuring continuous WebSocket monitoring for live quotes.
# #         This prevents gaps in price data for open positions.
# #         """
# #         inst = self.nfo_lookup_map.get(symbol)
# #         token = None
# #         if inst:
# #             # Safely convert token to integer for WebSocket subscription
# #             token = safe_int(inst.get('instrument_token') or inst.get('token'))

# #         if token:
# #             try:
# #                 # Publish as JSON array of tokens (expected format for FnoTickerManager)
# #                 redis_client.publish(self.websocket_pubsub_channel, json.dumps([token]))
# #                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
# #             except Exception as e:
# #                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
# #         else:
# #             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}. Cannot ensure monitoring.")

# #     def _listen_for_order_updates(self):
# #         """
# #         Runs in a dedicated daemon thread, subscribing to Redis Pub/Sub for real-time
# #         order status updates from the broker. Triggers immediate reconciliation or chasing
# #         on status changes (e.g., COMPLETE, REJECTED) to maintain trade state consistency.
# #         This is the core event-driven pipeline for low-latency order handling.
# #         """
# #         try:
# #             self.redis_pubsub.subscribe(self.order_update_channel)
# #             ot_logger.info(f"PUBSUB ({self.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            
# #             for message in self.redis_pubsub.listen():
# #                 if message['type'] == 'message':
# #                     order_data = json.loads(message['data'])
# #                     order_id = order_data.get('order_id')
# #                     order_status = order_data.get('status')
                    
# #                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

# #                     # Find affected trade in cache
# #                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    
# #                     if trade_to_reconcile:
# #                         # Handle status changes that require immediate action (reconciliation or chasing)
# #                         if order_status == 'COMPLETE':
# #                             if trade_to_reconcile.status == 'PENDING_ENTRY':
# #                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# #                             elif trade_to_reconcile.status == 'PENDING_EXIT':
# #                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

# #                         # Handle failed limit orders (entry or exit) that need chasing/rollback
# #                         elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
# #                             if trade_to_reconcile.status == 'PENDING_ENTRY':
# #                                 self._chase_stuck_entry(trade_to_reconcile, order_data)
# #                             elif trade_to_reconcile.status == 'PENDING_EXIT':
# #                                 # Call chase logic for failed exits
# #                                 self._chase_stuck_exit(trade_to_reconcile)

# #         except Exception as e:
# #             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

# #     @transaction.atomic
# #     def _chase_stuck_entry(self, trade, order_data):
# #         """
# #         Handles stuck entry orders by rolling back the trade if rejected or cancelled.
# #         This is a robustness measure for immediate failures post-placement.
# #         """
# #         # This should be extremely rare if initial placement failed, but good for robustness
# #         if order_data.get('status') in ['REJECTED', 'CANCELLED']:
# #             self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry rejected/cancelled by broker: {order_data.get('status_message')}")
# #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed immediately. Rolled back.")

# #     @transaction.atomic
# #     def _chase_stuck_exit(self, trade):
# #         """
# #         Chases a failed exit order by cancelling the original (if possible) and placing a new Market Order.
# #         Ensures guaranteed fill for exits to mitigate risk. Updates DB with new order ID.
# #         Uses rate-limited API calls.
# #         """
# #         # 1. Check DB for latest status under lock
# #         trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# #         if trade.status != 'PENDING_EXIT':
# #             ot_logger.info(f"CHASE_EXIT ({self.username}): Trade {trade.id} already handled.")
# #             return

# #         ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Rejected/Cancelled). Initiating Market Order chase.")

# #         # 2. Cancel the previous failed order (if not already cancelled by broker) - rate limited
# #         try:
# #             if trade.exit_order_id:
# #                 self._rate_limited_api_call(self.kite.cancel_order, trade.exit_order_id)
# #                 ot_logger.info(f"CHASE_EXIT ({self.username}): Successfully cancelled previous order {trade.exit_order_id}.")
# #         except Exception as e:
# #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Could not cancel previous order {trade.exit_order_id}. Assuming cancelled or finalized by broker: {e}")

# #         # 3. Place new Market Order (guaranteed fill) - rate limited
# #         exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# #         new_order_id = self._rate_limited_place_order(
# #             variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# #             tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# #             quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# #             order_type=self.kite.ORDER_TYPE_MARKET
# #         )

# #         # 4. Update DB with new order ID
# #         trade.exit_order_id = new_order_id
# #         trade.save(update_fields=['exit_order_id'])

# #         ot_logger.info(f"CHASE_EXIT ({self.username}): New Market Exit placed for {trade.symbol}. Order ID: {new_order_id}")
# #         # Let the PUBSUB listener or fallback poll handle the final 'COMPLETE' reconciliation for the new Market Order

# #     def _fallback_poll_exit(self, trade_id):
# #         """
# #         Fallback polling thread for exit orders: Polls kite.order_history every 2s up to 30s.
# #         Reconciles on COMPLETE, chases on REJECTED/CANCELLED, or places Market on timeout.
# #         Uses rate-limited API calls for history queries.
# #         """
# #         for _ in range(15):
# #             time.sleep(2)
# #             try:
# #                 trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# #                 if trade.status != 'PENDING_EXIT':
# #                     return
# #                 order_id = trade.exit_order_id
# #                 if not order_id:
# #                     return
# #                 # Rate-limited order history fetch
# #                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# #                 last_order = order_history[-1] if order_history else None
# #                 if last_order:
# #                     status = last_order.get('status')
# #                     if status == 'COMPLETE':
# #                         self._reconcile_exit_from_event(trade_id, last_order)
# #                         return
# #                     elif status in ['REJECTED', 'CANCELLED']:
# #                         self._chase_stuck_exit(trade)
# #                         return
# #             except Exception as e:
# #                 ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")
# #         # Timeout fallback
# #         try:
# #             trade = AlgoTrade.objects.get(id=trade_id)
# #             if trade.status == 'PENDING_EXIT':
# #                 ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id} ({trade.symbol}). Placing Market exit.")
# #                 self.exit_trade(trade, "Fallback Timeout Market", exit_order_type=self.kite.ORDER_TYPE_MARKET)
# #         except Exception as e:
# #             ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

# #     def _acquire_symbol_lock(self, symbol, lock_type):
# #         """
# #         Acquires a Redis-based distributed lock for a symbol and lock type (entry/exit).
# #         Uses NX (set if not exists) and short expiry for concurrency.
# #         """
# #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# #         return redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)

# #     def _release_symbol_lock(self, symbol, lock_type):
# #         """
# #         Releases the Redis lock for the given symbol and lock type.
# #         """
# #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# #         redis_client.delete(lock_key)

# #     @transaction.atomic
# #     def _reconcile_entry_from_event(self, trade_id, order_data):
# #         """
# #         Reconciles an entry order upon 'COMPLETE' status via Pub/Sub event or fallback poll.
# #         Updates trade to 'OPEN' only if still PENDING_ENTRY, sets entry price/quantity, 
# #         subscribes to quotes, adds to monitored Redis set, and triggers initial exit check.
# #         Handles partial fills by adjusting quantity.
# #         """
# #         # FIX: Acquire the entry lock
# #         if not self._acquire_symbol_lock(trade_id, 'entry'):
# #             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# #             return

# #         trade = None
# #         try:
# #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# #             last_order_status = order_data.get('status')
            
# #             # Only process if still pending and order complete
# #             if last_order_status == 'COMPLETE' and trade.status == 'PENDING_ENTRY':
# #                 filled_quantity = order_data.get('filled_quantity', 0)
# #                 if filled_quantity > 0:
# #                     trade.status = 'OPEN'
# #                     trade.entry_price = order_data['average_price']
# #                     if filled_quantity < trade.quantity:
# #                         trade.quantity = filled_quantity
# #                     trade.high_water_mark = trade.entry_price
# #                     trade.low_water_mark = trade.entry_price
# #                     trade.save()
# #                     self.open_trades_cache[trade.id] = trade
# #                     # Add to monitored symbols for quick queries and duplicate prevention
# #                     redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# #                     ot_logger.info(f"OPTIONS ({self.username}): Reconciled entry to OPEN for {trade.symbol} from event. Starting live monitoring.")
# #                     # Ensure WebSocket subscribes to this new open trade's token
# #                     self._subscribe_open_trade_token(trade.symbol)
# #                     # Trigger initial exit conditions check
# #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #                     if live_nfo_ohlc_data:
# #                         ltp_data = live_nfo_ohlc_data.get(trade.symbol)
# #                         if ltp_data and ltp_data.get('ltp', 0) > 0:
# #                             self.check_exit_conditions(trade, ltp_data)
# #                             ot_logger.info(f"Initial monitoring triggered for {trade.symbol}")
# #                         else:
# #                             ot_logger.warning(f"Initial exit check skipped for {trade.symbol}: No LTP data.")
# #                 else:
# #                     self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')
# #             # The chasing logic is now in _chase_stuck_entry, so if it's rejected/cancelled, we handle it there.
# #         except AlgoTrade.DoesNotExist:
# #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found in DB.")
# #         except Exception as e:
# #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
# #         finally:
# #             # FIX: Release the entry lock
# #             if trade:
# #                 self._release_symbol_lock(trade.id, 'entry')

# #     @transaction.atomic
# #     def _reconcile_exit_from_event(self, trade_id, order_data):
# #         """
# #         Reconciles an exit order upon 'COMPLETE' status via Pub/Sub event or fallback poll.
# #         Updates trade to 'CLOSED' only if still PENDING_EXIT, calculates P&L, removes from cache, 
# #         and updates daily P&L. Handles failures by triggering chase logic.
# #         """
# #         # FIX: Acquire the exit lock
# #         if not self._acquire_symbol_lock(trade_id, 'exit'):
# #             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# #             return

# #         trade = None
# #         try:
# #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# #             last_order_status = order_data.get('status')

# #             # Only process if still pending and order complete
# #             if last_order_status == 'COMPLETE' and trade.status == 'PENDING_EXIT':
# #                 trade.status = 'CLOSED'
# #                 trade.exit_price = order_data['average_price']
# #                 trade.exit_time = timezone.now()
# #                 # Calculate P&L based on transaction type (BUY/SELL)
# #                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# #                 trade.pnl = pnl
# #                 trade.save()
                
# #                 # Update daily P&L in Redis
# #                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                
# #                 self.open_trades_cache.pop(trade.id, None)
# #                 # Remove from monitored and exiting sets
# #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)
# #                 redis_client.srem(self.exiting_trades_key, trade.id)
# #                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol} from event.")

# #             elif last_order_status in ['REJECTED', 'CANCELLED'] and trade.status == 'PENDING_EXIT':
# #                 # Let the _chase_stuck_exit handle the full flow, including reverting status to OPEN if chase fails
# #                 ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
# #                 # The full chasing logic is now in the PubSub listener, which will call _chase_stuck_exit
                
# #         except AlgoTrade.DoesNotExist:
# #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found in DB.")
# #         except Exception as e:
# #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
# #         finally:
# #             # FIX: Release the exit lock
# #             if trade:
# #                 self._release_symbol_lock(trade.id, 'exit')

# #     def _handle_failed_placement(self, trade, option_type, reason=""):
# #         """
# #         Rolls back a failed trade placement by marking it as 'FAILED' in DB
# #         and decrementing trade counts to maintain accuracy.
# #         """
# #         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
# #         try:
# #             if trade and trade.id:
# #                 trade.status = 'FAILED'
# #                 trade.save()
# #             self._update_account_trade_count(option_type, -1) 
# #         except Exception as e:
# #             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# #     def auto_square_off(self):
# #         """
# #         Squares off all open positions at the end of the trading day
# #         using Market Orders to ensure execution before market close.
# #         """
# #         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions.")
# #         for trade in list(self.open_trades_cache.values()):
# #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# #                 self.exit_trade(trade, "Auto Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)

# #     def check_for_expiry_day_exit(self, live_ohlc_data):
# #         """
# #         Checks if any open positions are expiring today (last Thursday of the month)
# #         and auto-squares them off using Market Orders to avoid expiry risks.
# #         """
# #         today = datetime.now(IST).date()
# #         for trade in list(self.open_trades_cache.values()):
# #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# #                 # Find the corresponding instrument details from the cache
# #                 contract_details = self.nfo_lookup_map.get(trade.symbol)
# #                 if not contract_details:
# #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): No contract details found for {trade.symbol}. Skipping.")
# #                     continue

# #                 expiry_date_str = contract_details.get('expiry')
# #                 if not expiry_date_str:
# #                     continue

# #                 try:
# #                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
# #                 except ValueError:
# #                     ot_logger.error(f"EXPIRY_CHECK ({self.username}): Invalid expiry format for {trade.symbol}: {expiry_date_str}. Skipping.")
# #                     continue
                
# #                 if expiry_date == today:
# #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off.")
# #                     self.exit_trade(trade, "Expiry Day Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)


# #     def run(self):
# #         """
# #         Main trading loop: Starts the order listener thread and continuously
# #         scans for signals, monitors trades, reconciles, and handles square-offs.
# #         Runs until token expiry or manual stop. Simplified: No periodic polling.
# #         """
# #         if not self.is_running:
# #             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
# #             return

# #         # Start daemon thread for real-time order updates
# #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# #         order_listener_thread.start()

# #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
# #         while self.is_running:
# #             try:
# #                 self.refresh_settings_periodically()
                
# #                 if not self.account.is_option_trading_active:
# #                     time.sleep(60)
# #                     continue

# #                 now_ist = datetime.now(IST)
# #                 is_trading_day = now_ist.weekday() < 5
                
# #                 if is_trading_day:
# #                     if now_ist.time() >= AUTO_SQUARE_OFF_TIME:
# #                         self.auto_square_off()

# #                     # Fetch live market data from Redis
# #                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
# #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# #                     if live_ohlc_data and live_nfo_ohlc_data:
# #                         self.check_for_expiry_day_exit(live_ohlc_data)
# #                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
# #                     # Scan for new trades during active hours
# #                     if now_ist.time() >= self.account.option_trading_start_time and now_ist.time() <= self.account.option_trading_end_time:
# #                         if live_ohlc_data:
# #                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

# #                 # Sleep for configurable loop interval (default 0.1s for responsiveness)
# #                 time.sleep(getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1))

# #             except TokenException as e:
# #                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
# #                 self.is_running = False
# #             except Exception as e:
# #                 ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
# #                 time.sleep(5)
        
# #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

# #     def refresh_settings_periodically(self):
# #         """
# #         Refreshes account settings from DB every 60 seconds to pick up runtime changes.
# #         """
# #         if time.time() - self.last_settings_refresh > 60:
# #             ot_logger.info(f"SETTINGS_REFRESH ({self.username}): Refreshing account settings from DB.")
# #             self.account.refresh_from_db()
# #             self.last_settings_refresh = time.time()

# #     def _sync_option_trade_and_pnl_from_db(self):
# #         """
# #         Syncs daily trade counts and realized P&L from DB to Redis on startup or day change.
# #         Resets counters on new trading day and calculates P&L from closed trades.
# #         """
# #         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
# #         today = datetime.now(IST).date()
# #         self.account.refresh_from_db()

# #         if self.account.option_last_trade_date != today:
# #             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
# #             self.account.option_last_trade_date = today
# #             self.account.option_call_trades_today = 0
# #             self.account.option_put_trades_today = 0
# #             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
# #             # Clear daily Redis keys
# #             redis_client.delete(self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key)
# #             redis_client.set(self.daily_pnl_key, 0, ex=86400)
# #         else:
# #             ot_logger.info(f"SYNC ({self.username}): Same trading day. Calculating realized P&L from DB.")
# #             today_start = IST.localize(datetime.combine(today, dt_time.min))
# #             closed_pnl = sum(t.pnl for t in AlgoTrade.objects.filter(
# #                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
# #             ) if t.pnl is not None)
# #             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
# #             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

# #         # Pipeline for atomic Redis updates
# #         pipe = redis_client.pipeline()
# #         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:CE", self.account.option_call_trades_today)
# #         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:PE", self.account.option_put_trades_today)
# #         pipe.setnx(self.wallet_key, self.account.option_wallet)
# #         pipe.expire(self.wallet_key, 86400)
# #         pipe.execute()
# #         ot_logger.info(f"SYNC ({self.username}): Redis state updated. CE Trades: {self.account.option_call_trades_today}, PE Trades: {self.account.option_put_trades_today}.")

# #     def load_open_trades(self):
# #         """
# #         Loads all open/pending trades from DB into the in-memory cache on startup.
# #         Initializes watermarks if missing for existing OPEN trades.
# #         Ensures OPEN trades are subscribed to WS and added to monitored Redis set.
# #         """
# #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loading open/pending trades from DB.")
# #         # FIX: Also load trades in PENDING_ENTRY status on startup
# #         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
# #         self.open_trades_cache = {}
# #         for trade in open_trades:
# #             if trade.status == 'OPEN' and not trade.high_water_mark:
# #                 trade.high_water_mark = trade.entry_price
# #             self.open_trades_cache[trade.id] = trade
# #         # For existing OPEN trades, ensure monitoring and subscription
# #         for trade in list(self.open_trades_cache.values()):
# #             if trade.status == 'OPEN':
# #                 redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# #                 self._subscribe_open_trade_token(trade.symbol)
# #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

# #     def _find_best_option_contract(self, stock_data, option_type):
# #         """
# #         Selects the best option contract (CE/PE) for the underlying based on LTP and strike percentage.
# #         Prefers nearest expiry (skipping today if within rollover days) and closest strike.
# #         Returns tradingsymbol and lot_size.
# #         """
# #         underlying_symbol = stock_data['symbol']
# #         ltp = stock_data['ltp']
# #         ot_logger.debug(f"FIND_CONTRACT ({self.username}): For {underlying_symbol} at LTP {ltp}, type {option_type}.")
        
# #         contracts = self.nfo_instruments.get(underlying_symbol, [])
        
# #         # Filter to option type with valid strikes
# #         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
        
# #         if not contracts:
# #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} of type {option_type}.")
# #             return None, None

# #         today = datetime.now(IST).date()
        
# #         selected_expiry = None
# #         # Extract unique expiries and sort
# #         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))

# #         for expiry in all_expiries:
# #             if expiry >= today:
# #                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
# #                 if contracts_at_expiry:
# #                     if expiry == today and (expiry - today).days <= DAYS_FOR_EXPIRY_ROLLOVER:
# #                         ot_logger.info(f"FIND_CONTRACT ({self.username}): Today is expiry day ({expiry.isoformat()}). Skipping to next available contracts.")
# #                         continue
# #                 selected_expiry = expiry
# #                 break
        
# #         if not selected_expiry:
# #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No future expiries found for {underlying_symbol}.")
# #             return None, None
        
# #         selected_expiry_str = selected_expiry.isoformat()
# #         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
# #         # Get strike step size based on LTP
# #         strike_step = get_strike_step(ltp)
# #         strike_pct = self.account.option_strike_percentage / 100.0
# #         # Calculate target strike based on OTM percentage
# #         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
# #         target_strike = round(target_price / strike_step) * strike_step
# #         ot_logger.info(f"FIND_CONTRACT ({self.username}): Found nearest expiry: {selected_expiry}. Target price: {target_price:.2f}, Target strike: {target_strike:.2f}")
        
# #         # Find closest strike match
# #         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
# #         if best_match:
# #             lot_size = best_match.get('lot_size') or 1
# #             ot_logger.info(f"FIND_CONTRACT ({self.username}): Best match found: {best_match.get('tradingsymbol')} (strike {best_match.get('strike')}). Target strike {target_strike}. lot_size={lot_size}")
# #             return best_match.get('tradingsymbol'), int(lot_size)
# #         else:
# #             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} on expiry {selected_expiry}.")
# #             return None, None

# #     def _calculate_order_details(self, option_symbol, lot_size):
# #         """
# #         Calculates limit price and required capital for entry order.
# #         Uses padded limit based on best ask from market depth for aggressive fills.
# #         """
# #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')

# #         if not market_depth or not market_depth[0].get('price'):
# #             raise ValueError(f"Illiquid contract: {option_symbol}")
        
# #         best_ask_price = market_depth[0]['price']
# #         # Apply padding for better fill probability
# #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# #         limit_price = round_to_tick(padded_price)

# #         required_capital = best_ask_price * lot_size * self.account.option_lots
# #         ot_logger.debug(f"CALC_DETAILS ({self.username}): For {option_symbol}, Best Ask: {best_ask_price}, Padded Limit: {limit_price}, Capital: {required_capital}")
# #         return limit_price, required_capital

# #     def _has_sufficient_capital(self, required_capital, symbol):
# #         """
# #         Checks if available wallet balance (from Redis) meets required capital.
# #         Logs details for auditing.
# #         """
# #         wallet_val = float(redis_client.get(self.wallet_key) or 0)
# #         has_capital = wallet_val >= required_capital
# #         ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
# #         if not has_capital:
# #             ot_logger.warning(f"INSUFFICIENT_CAPITAL ({self.username}): For {symbol}.")
# #         return has_capital

# #     def _reserve_trade_slot(self, option_type, underlying_symbol):
# #         """
# #         Atomically reserves a trade slot using Lua script in Redis.
# #         Checks against max trades and pending reservations to prevent oversubscription.
# #         Returns reservation ID or None if limit reached.
# #         """
# #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# #         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
# #         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        
# #         lua_script = """
# #         local count = tonumber(redis.call('GET', KEYS[1]) or 0)
# #         local res_count = redis.call('SCARD', KEYS[2])
# #         if (count + res_count) < tonumber(ARGV[1]) then
# #             redis.call('SADD', KEYS[2], ARGV[2])
# #             redis.call('EXPIRE', KEYS[2], 300)
# #             return 1
# #         end; return 0
# #         """
# #         reservation_id = uuid.uuid4().hex
# #         if bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id)):
# #             ot_logger.info(f"RESERVE_SLOT ({self.username}): Reserved slot for {underlying_symbol} ({option_type}), ID: {reservation_id}")
# #             return reservation_id
# #         else:
# #             ot_logger.warning(f"RESERVE_SLOT_FAILED ({self.username}): {option_type} trade limit reached, cannot reserve slot.")
# #             return None

# #     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
# #         """
# #         Commits a reservation by removing from pending set and incrementing committed count.
# #         Uses Lua for atomicity.
# #         """
# #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# #         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        
# #         lua_script = """
# #         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
# #             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
# #         end; return 0
# #         """
# #         if bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id)):
# #             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

# #     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
# #         """
# #         Releases a pending reservation on failure (e.g., insufficient capital).
# #         """
# #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# #         if redis_client.srem(res_key, reservation_id):
# #             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

# #     def _safe_decr_trade_count(self, option_type):
# #         """
# #         Safely decrements Redis trade count only if >0, using Lua for atomicity.
# #         """
# #         key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
# #         ot_logger.debug(f"DECR_COUNT ({self.username}): Atomically decrementing Redis count for {key}.")
# #         redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

# #     def _update_account_trade_count(self, option_type, increment):
# #         """
# #         Updates DB trade counts atomically with select_for_update.
# #         Ensures counts never go negative.
# #         """
# #         ot_logger.info(f"UPDATE_DB_COUNT ({self.username}): Updating DB trade count for {option_type} by {increment}.")
# #         try:
# #             with transaction.atomic():
# #                 acc = Account.objects.select_for_update().get(id=self.account.id)
# #                 if option_type == 'CE':
# #                     acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
# #                 else:
# #                     acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
# #                 acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
# #             self.account = acc
# #         except Exception as e:
# #             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")
    
# #     # FIX: Default exit is now Padded Limit. Critical exits are Market.
# #     def _rate_limited_place_order(self, **kwargs):
# #         """
# #         Rate-limited wrapper for kite.place_order with retry logic.
# #         Enforces 10/sec via _rate_limited_api_call.
# #         """
# #         @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# #         def place_with_limit(**kw):
# #             log_kwargs = kw.copy()
# #             ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
# #             try:
# #                 order_id = self._rate_limited_api_call(self.kite.place_order, variety=self.kite.VARIETY_REGULAR, **kw)
# #                 ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
# #                 return order_id
# #             except Exception as e:
# #                 ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
# #                 raise

# #         return place_with_limit(**kwargs)

# #     def exit_trade(self, trade, reason="", exit_order_type=None):
# #         """
# #         Places an exit order (Limit or Market) for a trade.
# #         Uses locks to prevent concurrent exits. Updates status to PENDING_EXIT.
# #         Starts fallback polling thread for confirmation if WS misses.
# #         Uses rate-limited placement.
# #         """
# #         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
# #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# #             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
# #             return

# #         try:
# #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            
# #             with transaction.atomic():
# #                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# #                 if trade_to_update.status != 'OPEN':
# #                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
# #                     return
                
# #                 # Critical exits (auto square off, recovery) must be Market Orders
# #                 if exit_order_type == self.kite.ORDER_TYPE_MARKET:
# #                     order_id = self._rate_limited_place_order(
# #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# #                         order_type=self.kite.ORDER_TYPE_MARKET
# #                     )
# #                 else:
# #                     # Regular Target/SL hit uses Padded Limit Order
# #                     is_profit_taking = ("Target" in reason)
# #                     exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
# #                     order_id = self._rate_limited_place_order(
# #                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# #                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# #                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# #                         order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# #                     )

# #                 trade_to_update.status = 'PENDING_EXIT'
# #                 trade_to_update.exit_order_id = order_id
# #                 trade_to_update.save()
                
# #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# #                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
            
# #             # Start fallback polling thread for exit confirmation
# #             fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_to_update.id,), daemon=True)
# #             fallback_thread.start()
# #         except AlgoTrade.DoesNotExist:
# #             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
# #             self.open_trades_cache.pop(trade.id, None)
# #         except Exception as e:
# #             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# #             redis_client.srem(self.exiting_trades_key, trade.id)
# #         finally:
# #             self._release_symbol_lock(trade.id, 'exit')

# #     def monitor_and_manage_trades(self, live_quotes):
# #         """
# #         Monitors all open trades for exit conditions (Target, SL, Trailing SL)
# #         using live quotes. Batches watermark updates every 5s for efficiency.
# #         """
# #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# #         if not open_trades:
# #             ot_logger.debug(f"MONITOR ({self.username}): No open trades to monitor.")
# #             return

# #         for trade in open_trades:
# #             ltp_data = live_quotes.get(trade.symbol)
# #             if ltp_data and ltp_data['ltp'] > 0:
# #                 self.check_exit_conditions(trade, ltp_data)
        
# #         self._batch_update_watermarks()

# #     def check_exit_conditions(self, trade, ltp_data):
# #         """
# #         Evaluates exit conditions for a single trade based on LTP.
# #         Triggers exit if Target, SL, or Trailing SL is hit.
# #         Updates watermarks (high/low) during checks.
# #         """
# #         ltp = ltp_data.get('ltp', trade.entry_price)
# #         if ltp <= 0:
# #             ot_logger.warning(f"EXIT_CHECK ({self.username}): Skipping exit check for {trade.symbol} due to zero LTP. Last price: {trade.entry_price}")
# #             return

# #         ot_logger.info(
# #             f"EXIT_CHECK ({self.username}): Monitoring trade {trade.id} ({trade.symbol}). "
# #             f"LTP: {ltp:.2f}, Entry: {trade.entry_price:.2f}, HWM: {trade.high_water_mark:.2f}, LWM: {trade.low_water_mark:.2f}"
# #         )

# #         exit_triggered = False
# #         reason = ""

# #         if trade.transaction_type == 'BUY':
# #             # Update high watermark for BUY trades
# #             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
# #             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
# #             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
# #             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
            
# #             ot_logger.info(
# #                 f"EXIT_CHECK ({self.username}): BUY trade conditions for {trade.symbol}. "
# #                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
# #             )
            
# #             if ltp >= target_price:
# #                 exit_triggered = True
# #                 reason = "Target Hit"
# #             elif ltp <= stop_loss_price:
# #                 exit_triggered = True
# #                 reason = "Stop Loss Hit"
# #             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark:
# #                 exit_triggered = True
# #                 reason = "Trailing SL Hit"
        
# #         else:  # SELL
# #             # Update low watermark for SELL trades
# #             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
# #             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
# #             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
# #             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)

# #             ot_logger.info(
# #                 f"EXIT_CHECK ({self.username}): SELL trade conditions for {trade.symbol}. "
# #                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
# #             )

# #             if ltp <= target_price:
# #                 exit_triggered = True
# #                 reason = "Target Hit"
# #             elif ltp >= stop_loss_price:
# #                 exit_triggered = True
# #                 reason = "Stop Loss Hit"
# #             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark:
# #                 exit_triggered = True
# #                 reason = "Trailing SL Hit"
        
# #         if exit_triggered:
# #             # FIX: Default back to Limit Order (no exit_order_type passed)
# #             self.exit_trade(trade, reason)


# #     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
# #         """
# #         Scans for new BUY (CE) or SELL (PE) signals based on gainers/losers,
# #         filters candidates, and initiates trades if conditions met (e.g., volume, price action).
# #         Respects trading hours, limits, and circuit breakers.
# #         """
# #         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
# #         traded_today = self._get_redis_set(self.traded_symbols_key)
# #         now_time = datetime.now(IST).time()

# #         call_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE"
# #         put_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        
# #         call_trades_today = int(redis_client.get(call_count_key) or 0)
# #         put_trades_today = int(redis_client.get(put_count_key) or 0)

# #         if (call_trades_today + put_trades_today) >= self.account.option_max_total_trades:
# #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached. No new trades will be placed.")
# #             return

# #         LONG_PCT_THRESHOLD = 0.002
# #         SHORT_PCT_THRESHOLD = -0.002
# #         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008

# #         # Handle CE (BUY) signals during call hours
# #         if now_time >= self.account.option_call_start_time and call_trades_today < self.account.option_max_call_trades:
# #             gainers = self._get_redis_json('fno_gainers', [])
# #             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Retrieved {len(gainers)} top gainers from cash market.")
# #             call_candidates = self._filter_candidates(gainers, 'CE')
# #             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Found {len(call_candidates)} F&O call candidates after filtering.")
# #             for stock in call_candidates:
# #                 symbol = stock.get('symbol')
# #                 if not symbol:
# #                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
# #                     continue
# #                 if symbol in fno_stocks and symbol not in traded_today:
# #                     data = live_ohlc_data.get(symbol)
# #                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']):
# #                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
# #                         continue
                    
# #                     open_price = data.get('open', 0)
# #                     ltp = data.get('ltp', 0)
# #                     high = data.get('high', 0)
# #                     low = data.get('low', 0)
# #                     volume = data.get('volume', 0)

# #                     ot_logger.info(
# #                         f"SCAN_SIGNALS ({self.username}): Checking BUY signal for {symbol} | "
# #                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
# #                     )

# #                     if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD:
# #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % > {LONG_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
# #                         continue

# #                     open_low_diff_ok = False
# #                     if open_price > 0:
# #                         try:
# #                             open_low_diff_ok = ((open_price - low) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# #                         except Exception:
# #                             open_low_diff_ok = False

# #                     if (open_price == low or open_low_diff_ok) and ltp >= high and volume > 2500:
                        
# #                         # --- Circuit Limit Check for BUY ---
# #                         limits = circuit_limits.get(symbol, {})
# #                         upper_limit = limits.get('upper')
# #                         if upper_limit is None: upper_limit = float('inf')
                        
# #                         if ltp >= upper_limit:
# #                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): BUY for {symbol} blocked. Price at upper circuit.")
# #                             continue
                        
# #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): All BUY conditions met for {symbol}. Initiating trade.")
# #                         data['symbol'] = symbol
# #                         self.initiate_trade(data, 'CE')
# #                     else:
# #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): BUY conditions not met for {symbol}. "
# #                                         f"Open==Low: {open_price==low}, "
# #                                         f"LTP>=High: {ltp>=high}, "
# #                                         f"Vol>2500: {volume>2500}")

# #         # Handle PE (SELL) signals during put hours
# #         if now_time >= self.account.option_put_start_time and put_trades_today < self.account.option_max_put_trades:
# #             losers = self._get_redis_json('fno_losers', [])
# #             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Retrieved {len(losers)} top losers from cash market.")
# #             put_candidates = self._filter_candidates(losers, 'PE')
# #             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Found {len(put_candidates)} F&O put candidates after filtering.")
# #             for stock in put_candidates:
# #                 symbol = stock.get('symbol')
# #                 if not symbol:
# #                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
# #                     continue
# #                 if symbol in fno_stocks and symbol not in traded_today:
# #                     data = live_ohlc_data.get(symbol)
# #                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']):
# #                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
# #                         continue
                    
# #                     open_price = data.get('open', 0)
# #                     ltp = data.get('ltp', 0)
# #                     high = data.get('high', 0)
# #                     low = data.get('low', 0)
# #                     volume = data.get('volume', 0)
                    
# #                     ot_logger.info(
# #                         f"SCAN_SIGNALS ({self.username}): Checking SELL signal for {symbol} | "
# #                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
# #                     )

# #                     if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD:
# #                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % < {SHORT_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
# #                         continue

# #                     open_high_diff_ok = False
# #                     if open_price > 0:
# #                         try:
# #                             open_high_diff_ok = ((high - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# #                         except Exception:
# #                             open_high_diff_ok = False

# #                     # FIX: Restored robust breakdown logic here, similar to the BUY signal, but inverted.
# #                     if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 2500:
                        
# #                         # --- Circuit Limit Check for SELL ---
# #                         limits = circuit_limits.get(symbol, {})
# #                         lower_limit = limits.get('lower')
# #                         if lower_limit is None: lower_limit = float('-inf')

# #                         if ltp <= lower_limit:
# #                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): SELL for {symbol} blocked. Price at lower circuit.")
# #                             continue
                        
# #                         ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): All SELL conditions met for {symbol}. Initiating trade.")
# #                         data['symbol'] = symbol
# #                         self.initiate_trade(data, 'PE')
# #                     else:
# #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): SELL conditions not met for {symbol}. "
# #                                         f"Open==High: {open_price==high}, "
# #                                         f"LTP<=Low: {ltp<=low}, "
# #                                         f"Vol>2500: {volume>2500}")

# #     def initiate_trade(self, stock_data, option_type):
# #         """
# #         Full trade initiation flow: Reserves slot, finds contract, checks liquidity/capital,
# #         places entry order (padded limit), commits on success, and performs 1s fallback poll.
# #         Rolls back on any failure. Triggers reconciliation if poll confirms COMPLETE.
# #         Uses rate-limited placement.
# #         """
# #         underlying_symbol = stock_data['symbol']
# #         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

# #         # FIX: Use the specific entry lock (on underlying symbol for entry)
# #         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
# #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
# #             return

# #         reservation_id = None
# #         trade = None

# #         # Mark symbol as monitored to prevent duplicates
# #         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
# #         if not redis_client.sadd(monitored_key, underlying_symbol):
# #             ot_logger.info(f"INITIATE_TRADE ({self.username}): {underlying_symbol} is already being monitored. Skipping.")
# #             self._release_symbol_lock(underlying_symbol, 'entry')
# #             return

# #         try:
# #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Reserving trade slot for {underlying_symbol}...")
# #             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
# #             if not reservation_id:
# #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Failed to reserve trade slot. Aborting trade for {underlying_symbol}.")
# #                 return

# #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Finding best option contract for {underlying_symbol}...")
# #             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
# #             if not option_symbol:
# #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Could not find a suitable option contract. Aborting trade.")
# #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# #                 raise ValueError("Could not find a suitable option contract.")

# #             quantity = lot_size * self.account.option_lots
# #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Selected contract: {option_symbol}, Lot Size: {lot_size}, Total Quantity: {quantity}")

# #             if not self._check_liquidity(option_symbol, quantity):
# #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Trade aborted for {option_symbol} due to failed liquidity check.")
# #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# #                 return

# #             if self.account.option_max_lot_size_limit > 0 and lot_size > self.account.option_max_lot_size_limit:
# #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Trade for {underlying_symbol} IGNORED. Lot size ({lot_size}) exceeds user limit ({self.account.option_max_lot_size_limit}).")
# #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# #                 return

# #             limit_price, required_capital = self._calculate_order_details(option_symbol, lot_size)

# #             if not self._has_sufficient_capital(required_capital, option_symbol):
# #                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Insufficient capital. Required: {required_capital}, Wallet: {self._get_redis_json(self.wallet_key) or 0}. Aborting trade.")
# #                 raise ValueError("Insufficient capital.")

# #             # Create trade record in DB
# #             with transaction.atomic():
# #                 trade = AlgoTrade.objects.create(
# #                     account=self.account, symbol=option_symbol, transaction_type='BUY',
# #                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
# #                     status='PENDING_ENTRY', entry_time=timezone.now()
# #                 )
# #                 self._update_account_trade_count(option_type, 1)

# #             # Place the actual order - rate limited
# #             order_id = self._rate_limited_place_order(
# #                 exchange=self.kite.EXCHANGE_NFO,
# #                 tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
# #                 quantity=quantity, product=self.kite.PRODUCT_MIS,
# #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
# #             )

# #             # Update trade with order ID
# #             with transaction.atomic():
# #                 trade.entry_order_id = order_id
# #                 trade.save(update_fields=['entry_order_id'])

# #             self._commit_reservation(reservation_id, option_type, underlying_symbol)
# #             reservation_id = None

# #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# #             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}")

# #             # Fallback 1s poll to confirm entry COMPLETE if WS misses
# #             time.sleep(1)
# #             try:
# #                 # Rate-limited order history fetch
# #                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# #                 last_order = order_history[-1] if order_history else None
# #                 if last_order and last_order.get('status') == 'COMPLETE':
# #                     self._reconcile_entry_from_event(trade.id, last_order)
# #             except Exception as e:
# #                 ot_logger.warning(f"ENTRY_FALLBACK_POLL ({self.username}): Poll failed for {order_id}: {e}")

# #         except (ValueError, OrderException, GeneralException) as e:
# #             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
# #             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
# #             if trade and trade.id:
# #                 trade.status = 'FAILED'
# #                 trade.save(update_fields=['status'])
# #             self._update_account_trade_count(option_type, -1)
# #         finally:
# #             if reservation_id:
# #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
# #             redis_client.srem(monitored_key, underlying_symbol)
# #             # FIX: Release the entry lock
# #             self._release_symbol_lock(underlying_symbol, 'entry')


# #     def _check_liquidity(self, symbol, quantity_needed):
# #         """
# #         Pre-trade liquidity check using market depth from Redis.
# #         Ensures low spread and sufficient ask quantity for the trade size.
# #         """
# #         try:
# #             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #             depth = live_ohlc_data.get(symbol, {}).get('depth', {})

# #             bids = depth.get('buy', [])
# #             asks = depth.get('sell', [])
# #             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): Checking depth for {symbol}. Bids: {len(bids)}, Asks: {len(asks)}")

# #             if not bids or not asks:
# #                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
# #                 if ltp > 0:
# #                     ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. No depth, but LTP > 0. Proceeding with caution.")
# #                     return True

# #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. No bids, asks, or live price found.")
# #                 return False

# #             best_bid = bids[0]['price']
# #             best_ask = asks[0]['price']
# #             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')

# #             if spread > 0.05:
# #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. High spread: {spread:.2%}")
# #                 return False

# #             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
# #             if total_ask_quantity < quantity_needed:
# #                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. Insufficient depth: {total_ask_quantity} < {quantity_needed}")
# #                 return False

# #             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. Spread: {spread:.2%}, Depth: {total_ask_quantity}")
# #             return True
# #         except Exception as e:
# #             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
# #             return False

# #     def _get_exit_limit_price(self, symbol, is_profit_taking):
# #         """
# #         Calculates padded limit price for exit orders.
# #         Adjusts padding based on profit-taking (more aggressive) vs. SL.
# #         """
# #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')

# #         if not market_depth or not market_depth[0].get('price'):
# #             raise ValueError(f"Illiquid contract on exit: {symbol}")

# #         best_bid_price = market_depth[0]['price']

# #         if is_profit_taking:
# #             # Use padding to increase the likelihood of fill on a profit-taking exit
# #             padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
# #         else:
# #             # On stop loss, be slightly more aggressive towards the market price
# #             padded_price = best_bid_price * (1 - (ORDER_PADDING_PCT / 2)) 

# #         price = round_to_tick(padded_price)
# #         ot_logger.debug(f"GET_EXIT_PRICE ({self.username}): For {symbol}, Best Bid: {best_bid_price}, Padded Limit: {price}")
# #         return price

# #     def _get_entry_limit_price(self, symbol):
# #         """
# #         Calculates padded limit price for entry chases.
# #         Ensures aggressive entry even in recovery scenarios.
# #         """
# #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('sell')

# #         if not market_depth or not market_depth[0].get('price'):
# #             raise ValueError(f"Illiquid contract on entry chase: {symbol}")

# #         best_ask_price = market_depth[0]['price']
# #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# #         price = round_to_tick(padded_price)
# #         ot_logger.debug(f"GET_ENTRY_PRICE ({self.username}): For {symbol}, Best Ask: {best_ask_price}, Padded Limit: {price}")
# #         return price


# #     def _batch_update_watermarks(self):
# #         """
# #         Batches DB updates for high/low watermarks every 5 seconds
# #         to reduce DB load during high-frequency monitoring.
# #         """
# #         if time.time() - self.last_watermark_update_time > 5:
# #             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# #             if trades_to_update:
# #                 ot_logger.info(f"WATERMARK_UPDATE ({self.username}): Batch updating high water marks for {len(trades_to_update)} trades.")
# #                 try:
# #                     AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
# #                     self.last_watermark_update_time = time.time()
# #                 except Exception as e:
# #                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")


# #     def _get_redis_json(self, key, default=None):
# #         """
# #         Safely retrieves and parses JSON from Redis, returning default on error.
# #         """
# #         try:
# #             raw = redis_client.get(key)
# #             return json.loads(raw) if raw else default
# #         except (redis.RedisError, json.JSONDecodeError, TypeError):
# #             return default

# #     def _get_redis_set(self, key):
# #         """
# #         Retrieves a Redis set, decoding bytes and handling errors.
# #         """
# #         try:
# #             raw_set = redis_client.smembers(key) or set()
# #             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# #         except redis.RedisError as e:
# #             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
# #             return set()

# #     def _filter_candidates(self, candidates, option_type):
# #         """
# #         Filters signal candidates by sector (if enabled) and change threshold.
# #         Prioritizes top sectors for better signal quality.
# #         """
# #         if not candidates:
# #             return []
# #         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

# #         if self.account.option_use_sector_filter:
# #             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
# #             sectors = self._get_redis_json(key, [])
# #             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
# #             original_count = len(candidates)
# #             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
# #             ot_logger.debug(
# #                 f"FILTER ({self.username}): After sector filter ({allowed_sectors}), "
# #                 f"{len(candidates)} of {original_count} remain."
# #             )

# #         if option_type == 'CE':
# #             threshold = self.account.option_gainer_change_threshold
# #             original_count = len(candidates)
# #             candidates = [c for c in candidates if 'change' in c and c['change'] < threshold]
# #             ot_logger.info(
# #                 f"FILTER ({self.username}): After CE change % filter (<{threshold}%), "
# #                 f"{len(candidates)} of {original_count} remain."
# #             )
# #         else:
# #             threshold = self.account.option_loser_change_threshold
# #             original_count = len(candidates)
# #             candidates = [c for c in candidates if 'change' in c and c['change'] > threshold]
# #             ot_logger.info(
# #                 f"FILTER ({self.username}): After PE change % filter (>{threshold}%), "
# #                 f"{len(candidates)} of {original_count} remain."
# #             )

# #         return candidates


# # # Utility function used by _subscribe_open_trade_token
# # def safe_int(x, default=None):
# #     """
# #     Safely converts input to an integer, handling strings/floats with fallbacks.
# #     Used for token conversion to ensure WebSocket compatibility.
# #     """
# #     try:
# #         return int(x)
# #     except Exception:
# #         try:
# #             return int(float(x))
# #         except Exception:
# #             return default

# import json
# import redis
# import ssl
# import logging
# import math
# import time
# import calendar
# import threading
# import uuid
# import os
# from datetime import datetime, timedelta, date, time as dt_time
# from io import StringIO
# from collections import defaultdict

# import pytz
# from django.conf import settings
# from django.db import transaction
# from django.utils import timezone
# from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type

# # Assuming these models and utilities are available in the project structure
# from .models import Account, AlgoTrade 
# from .utils import (
#     is_market_open, get_kite, get_strike_step, send_telegram_message,
#     round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
# )

# # Initialize logger for options trading module
# ot_logger = logging.getLogger(__name__)

# # Global Redis client connection for caching and pub/sub
# redis_client = get_redis_connection()

# # --- Timezone Setup ---
# # Define IST timezone for all date/time operations in Indian market context
# IST = pytz.timezone('Asia/Kolkata')

# # --- Constants ---
# # Maximum number of chase attempts for unfilled limit orders (CRITICAL REQUIREMENT)
# MAX_CHASES = 25
# # Number of days before expiry to consider rollover for positions
# DAYS_FOR_EXPIRY_ROLLOVER = 3
# # Time to automatically square off all open positions to avoid overnight risks
# AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# # Percentage padding added to limit orders for more aggressive fills
# ORDER_PADDING_PCT = 0.05  # 5% padding for aggressive limit orders
# # Timeout in seconds for Redis locks to allow greater concurrency in multi-threaded environment
# LOCK_TIMEOUT_SECONDS = 10
# # Rate limit for Kite API calls (orders, history, etc.): 10 requests per second
# KITE_RATE_LIMIT_PER_SEC = 10
# # Redis key prefix for rate limiting
# RATE_LIMIT_KEY_PREFIX = "kite_rate_limit"
# # Initial entry price buffer (10 paisa)
# INITIAL_ENTRY_BUFFER = 0.10
# # Pause duration after max exit chases are hit (CRITICAL REQUIREMENT)
# MAX_CHASE_PAUSE_SECONDS = 5 


# def json_date_converter(o):
#     """
#     Converts date objects to ISO 8601 string format for JSON serialization.
#     This ensures compatibility when storing/retrieving dates in Redis or JSON dumps.
#     """
#     if isinstance(o, date):
#         return o.isoformat()
#     raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


# def cache_nfo_instruments_for_day():
#     """
#     Fetches all NFO (Nifty Futures & Options) instruments from the broker API
#     and caches them in Redis for fast access by trading clients throughout the day.
#     """
#     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
#     try:
#         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
#         if not master_account:
#             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
#             return

#         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
#         kite = get_kite(master_account)
#         nfo_list = kite.instruments("NFO")

#         structured_instruments = defaultdict(list)
#         for inst in nfo_list:
#             if 'expiry' in inst and isinstance(inst['expiry'], date):
#                 inst['expiry'] = inst['expiry'].isoformat()
            
#             underlying = inst.get('name')
#             if underlying:
#                 structured_instruments[underlying].append(inst)

#         if structured_instruments:
#             redis_client.set('nfo_instrument_cache', json.dumps(structured_instruments), ex=86400)
#             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
#         else:
#             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
#     except Exception as e:
#         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# class OptionsTradingClient:
#     """
#     Manages all live options trading logic for a single user account.
#     *** CRITICAL CHANGE: Only Limit Orders are used for all transactions (Entry, Exit, Chase, Square-off). ***
#     """
#     def __init__(self, account):
#         """
#         Initializes the trading client for the given account.
#         """
#         self.account = account
#         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
#         self.kite = get_kite(account)
#         self.is_running = True
#         self.lock = threading.Lock()
#         self.nfo_instruments = {}
#         self.nfo_lookup_map = {}
#         self.open_trades_cache = {}
#         self.last_settings_refresh = time.time()
#         self.last_watermark_update_time = time.time()
#         self.MAX_EXIT_CHASE_ATTEMPTS = MAX_CHASES # Now 25

#         # Generate daily Redis keys
#         today_str = datetime.now(IST).date().isoformat()
#         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
#         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
#         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
#         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
#         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
#         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
#         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
#         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
#         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        
#         # Setup Redis Pub/Sub for order updates
#         self.redis_pubsub = redis_client.pubsub()
#         self.order_update_channel = f"order_updates:{self.account.id}"
#         self.websocket_pubsub_channel = 'subscribe_tokens'

#         try:
#             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
#             if not redis_client: raise ConnectionError("Redis client unavailable.")
#             if not all([self.account.option_wallet > 0, self.account.option_lots > 0, self.account.option_max_total_trades > 0]):
#                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
#             if not self._load_nfo_instruments_from_cache():
#                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
            
#             self._sync_option_trade_and_pnl_from_db()
#             self.load_open_trades()
            
#             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

#         except Exception as e:
#             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
#             self.is_running = False

#     def _rate_limited_api_call(self, func, *args, **kwargs):
#         """ Rate limiter for Kite API calls using Redis ZSET sliding window (10 requests/sec). """
#         key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
#         limit = KITE_RATE_LIMIT_PER_SEC
#         now = time.time()
#         window = 1.0
#         while True:
#             pipe = redis_client.pipeline()
#             recent_count = redis_client.zcount(key, now - window, now)
#             if recent_count < limit:
#                 pipe.zadd(key, {str(now): now})
#                 pipe.zremrangebyscore(key, 0, now - window)
#                 pipe.expire(key, int(window * 2))
#                 pipe.execute()
#                 break
#             else:
#                 ot_logger.warning(f"RATE_LIMIT ({self.username}): Hit {limit}/sec for {func.__name__}. Backoff 0.1s.")
#                 time.sleep(0.1)
#                 now = time.time()
#         try:
#             return func(*args, **kwargs)
#         except Exception as e:
#             ot_logger.error(f"RATE_LIMITED_CALL ({self.username}): {func.__name__} failed: {e}")
#             raise

#     def _rate_limited_place_order(self, **kwargs):
#         """ Rate-limited wrapper for kite.place_order with retry logic. """
#         @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
#         def place_with_limit(**kw):
#             log_kwargs = kw.copy()
#             ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
#             try:
#                 # Ensure it's always a LIMIT order
#                 if kw.get('order_type') != self.kite.ORDER_TYPE_LIMIT:
#                     ot_logger.error(f"PLACE_ORDER ({self.username}): Attempted to place non-LIMIT order. Aborting.")
#                     raise OrderException("Only LIMIT orders are allowed.")
                
#                 # FIX: Removed the explicit 'variety' argument here to prevent TypeError
#                 # 'variety' is already present in 'kw' passed from the calling functions.
#                 order_id = self._rate_limited_api_call(self.kite.place_order, **kw)
#                 ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
#                 return order_id
#             except Exception as e:
#                 ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
#                 raise

#         return place_with_limit(**kwargs)

#     def _load_nfo_instruments_from_cache(self):
#         """ Loads pre-cached NFO instruments from Redis and builds a lookup map. """
#         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
#         try:
#             nfo_cache_raw = redis_client.get('nfo_instrument_cache')
#             if nfo_cache_raw:
#                 if isinstance(nfo_cache_raw, bytes): nfo_cache_raw = nfo_cache_raw.decode('utf-8')
#                 self.nfo_instruments = json.loads(nfo_cache_raw)
#                 self.nfo_lookup_map = {}
#                 for _, contracts in self.nfo_instruments.items():
#                     for inst in contracts:
#                         tradingsymbol = inst.get('tradingsymbol')
#                         if tradingsymbol:
#                             if inst.get('instrument_token') or inst.get('token'):
#                                 self.nfo_lookup_map[tradingsymbol] = inst
#                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
#                 return True
#             else:
#                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
#                 return False
#         except (redis.RedisError, json.JSONDecodeError) as e:
#             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
#             return False

#     def _subscribe_open_trade_token(self, symbol):
#         """ Publishes the instrument token of a newly opened trade to the FnoTickerManager via Redis Pub/Sub. """
#         inst = self.nfo_lookup_map.get(symbol)
#         token = safe_int(inst.get('instrument_token') or inst.get('token')) if inst else None
#         if token:
#             try:
#                 redis_client.publish(self.websocket_pubsub_channel, json.dumps([token]))
#                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
#             except Exception as e:
#                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
#         else:
#             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}.")

#     def _listen_for_order_updates(self):
#         """ Dedicated thread for real-time order status updates from Pub/Sub. """
#         try:
#             self.redis_pubsub.subscribe(self.order_update_channel)
#             for message in self.redis_pubsub.listen():
#                 if message['type'] == 'message':
#                     order_data = json.loads(message['data'])
#                     order_id = order_data.get('order_id')
#                     order_status = order_data.get('status')
#                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

#                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    
#                     if trade_to_reconcile:
#                         if order_status == 'COMPLETE':
#                             if trade_to_reconcile.status == 'PENDING_ENTRY':
#                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
#                             elif trade_to_reconcile.status == 'PENDING_EXIT':
#                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

#                         elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
#                             # Trigger chase logic for stuck limit orders
#                             if trade_to_reconcile.status == 'PENDING_ENTRY':
#                                 self._chase_stuck_entry(trade_to_reconcile, order_data)
#                             elif trade_to_reconcile.status == 'PENDING_EXIT':
#                                 self._chase_stuck_exit(trade_to_reconcile)

#         except Exception as e:
#             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

#     def _acquire_symbol_lock(self, symbol, lock_type):
#         """ Acquires a Redis-based distributed lock. """
#         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
#         return redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)

#     def _release_symbol_lock(self, symbol, lock_type):
#         """ Releases the Redis lock. """
#         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
#         redis_client.delete(lock_key)

#     @transaction.atomic
#     def _chase_stuck_entry(self, trade, order_data):
#         """ Handles stuck entry by placing a new Padded Limit Order if initial (10 paisa) fails. """
#         if not self._acquire_symbol_lock(trade.id, 'entry'):
#             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Could not acquire lock for trade {trade.id}. Skipping.")
#             return

#         try:
#             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)

#             if trade.status != 'PENDING_ENTRY': return
            
#             # Increment chase count on failure
#             trade.entry_chase_count = (trade.entry_chase_count or 0) + 1
#             trade.save(update_fields=['entry_chase_count'])
#             chase_count = trade.entry_chase_count

#             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
#                 self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry failed after max chases ({chase_count}).")
#                 ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed after max chases. Rolled back.")
#                 return
            
#             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Entry for {trade.symbol} failed. Initiating Padded Limit chase attempt {chase_count}.")

#             # 1. Cancel previous order (if possible)
#             try:
#                 if trade.entry_order_id:
#                     self._rate_limited_api_call(self.kite.cancel_order, trade.entry_order_id)
#             except Exception: pass

#             # 2. Calculate new Padded Limit Price
#             limit_price = self._get_padded_entry_price(trade.symbol)
            
#             # 3. Place new Padded Limit Order
#             new_order_id = self._rate_limited_place_order(
#                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                 tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
#                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
#             )

#             # 4. Update DB with new order ID
#             trade.entry_order_id = new_order_id
#             trade.save(update_fields=['entry_order_id', 'entry_chase_count'])

#             ot_logger.info(f"CHASE_ENTRY ({self.username}): New Padded Limit Entry placed. Attempt: {trade.entry_chase_count}")

#         except Exception as e:
#             ot_logger.error(f"CHASE_ENTRY ({self.username}): Error during entry chase: {e}", exc_info=True)
#             self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Chase order placement failed.")
#         finally:
#             self._release_symbol_lock(trade.id, 'entry')

#     @transaction.atomic
#     def _chase_stuck_exit(self, trade):
#         """
#         *** LIMIT ORDER ONLY CHASE WITH 25-RETRY AND 5S PAUSE ***
#         Chases a stuck exit order by cancelling the original and placing a new Padded Limit Order.
#         If max chases (25) are reached, it pauses for 5s and resets the count for a full retry cycle.
#         """
#         if not self._acquire_symbol_lock(trade.id, 'exit'):
#             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping chase.")
#             return

#         try:
#             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)

#             if trade.status != 'PENDING_EXIT': return

#             chase_count = trade.exit_chase_count or 0

#             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
#                 ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({self.MAX_EXIT_CHASE_ATTEMPTS}) reached for {trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
#                 time.sleep(MAX_CHASE_PAUSE_SECONDS)
#                 chase_count = 0
            
#             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

#             # 1. Cancel the previous failed order (if not already cancelled by broker)
#             try:
#                 if trade.exit_order_id:
#                     self._rate_limited_api_call(self.kite.cancel_order, trade.exit_order_id)
#             except Exception: pass

#             # 2. Place new Padded Limit Order (aggressive padding for exit fill)
#             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
#             exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=True)
            
#             new_order_id = self._rate_limited_place_order(
#                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
#             )

#             # 3. Update DB with new order ID and increment chase count
#             trade.exit_order_id = new_order_id
#             trade.exit_chase_count = chase_count + 1
#             trade.save(update_fields=['exit_order_id', 'exit_chase_count'])

#             ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {trade.exit_chase_count}")
        
#         except Exception as e:
#             ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
#         finally:
#             self._release_symbol_lock(trade.id, 'exit')

#     def _fallback_poll_exit(self, trade_id):
#         """ Fallback polling thread for exit orders (Limit Order Chase only). """
#         for _ in range(15):
#             time.sleep(2)
#             try:
#                 trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#                 if trade.status != 'PENDING_EXIT': return
#                 order_id = trade.exit_order_id
#                 if not order_id: return
#                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
#                 last_order = order_history[-1] if order_history else None
#                 if last_order:
#                     status = last_order.get('status')
#                     if status == 'COMPLETE':
#                         self._reconcile_exit_from_event(trade_id, last_order)
#                         return
#                     elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
#                         self._chase_stuck_exit(trade)
#                         return
#             except Exception as e:
#                 ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")
        
#         try:
#             trade = AlgoTrade.objects.get(id=trade_id)
#             if trade.status == 'PENDING_EXIT':
#                 ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
#                 self._chase_stuck_exit(trade)
#         except Exception as e:
#             ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

#     @transaction.atomic
#     def _reconcile_entry_from_event(self, trade_id, order_data):
#         """ Reconciles entry on COMPLETE, updates status/watermarks, and resets chase count. """
#         if not self._acquire_symbol_lock(trade_id, 'entry'):
#             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
#             return
#         trade = None
#         try:
#             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_ENTRY':
#                 filled_quantity = order_data.get('filled_quantity', 0)
#                 if filled_quantity > 0:
#                     trade.status = 'OPEN'
#                     trade.entry_price = order_data['average_price']
#                     trade.quantity = filled_quantity
#                     trade.high_water_mark = trade.entry_price
#                     trade.low_water_mark = trade.entry_price
#                     trade.entry_chase_count = 0 # Reset on successful fill
#                     trade.save()
#                     self.open_trades_cache[trade.id] = trade
#                     redis_client.sadd(self.monitored_symbols_key, trade.symbol)
#                     self._subscribe_open_trade_token(trade.symbol)
#                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#                     if live_nfo_ohlc_data:
#                         ltp_data = live_nfo_ohlc_data.get(trade.symbol)
#                         if ltp_data and ltp_data.get('ltp', 0) > 0:
#                             self.check_exit_conditions(trade, ltp_data)
#         except AlgoTrade.DoesNotExist: ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found.")
#         except Exception as e: ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
#         finally:
#             if trade: self._release_symbol_lock(trade.id, 'entry')

#     @transaction.atomic
#     def _reconcile_exit_from_event(self, trade_id, order_data):
#         """ Reconciles exit on COMPLETE, calculates P&L, removes from cache, and resets chase count. """
#         if not self._acquire_symbol_lock(trade_id, 'exit'):
#             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
#             return
#         trade = None
#         try:
#             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_EXIT':
#                 trade.status = 'CLOSED'
#                 trade.exit_price = order_data['average_price']
#                 trade.exit_time = timezone.now()
#                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
#                 trade.pnl = pnl
#                 trade.exit_chase_count = 0 # Reset on successful fill
#                 trade.save()
#                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
#                 self.open_trades_cache.pop(trade.id, None)
#                 redis_client.srem(self.monitored_symbols_key, trade.symbol)
#                 redis_client.srem(self.exiting_trades_key, trade.id)
#                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol}.")

#             elif order_data.get('status') in ['REJECTED', 'CANCELLED'] and trade.status == 'PENDING_EXIT':
#                 ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
#         except AlgoTrade.DoesNotExist: ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
#         except Exception as e: ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
#         finally:
#             if trade: self._release_symbol_lock(trade.id, 'exit')

#     def _handle_failed_placement(self, trade, option_type, reason=""):
#         """ Rolls back a failed trade placement. """
#         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
#         try:
#             if trade and trade.id:
#                 trade.status = 'FAILED'
#                 trade.save()
#             self._update_account_trade_count(option_type, -1)
#         except Exception as e:
#             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

#     def auto_square_off(self):
#         """ Squares off all open positions using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
#         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions with Limit Orders.")
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
#                 self.exit_trade(trade, "Auto Square-Off - LIMIT ONLY")

#     def check_for_expiry_day_exit(self, live_ohlc_data):
#         """ Checks for expiry day and auto-squares off using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
#         today = datetime.now(IST).date()
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
#                 contract_details = self.nfo_lookup_map.get(trade.symbol)
#                 if not contract_details: continue

#                 expiry_date_str = contract_details.get('expiry')
#                 if not expiry_date_str: continue

#                 try:
#                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
#                 except ValueError: continue
                
#                 if expiry_date == today:
#                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off with Limit Order.")
#                     self.exit_trade(trade, "Expiry Day Square-Off - LIMIT ONLY")

#     def run(self):
#         """ Main trading loop. """
#         if not self.is_running:
#             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
#             return

#         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
#         order_listener_thread.start()

#         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
#         while self.is_running:
#             try:
#                 self.refresh_settings_periodically()
#                 if not self.account.is_option_trading_active:
#                     time.sleep(60); continue

#                 now_ist = datetime.now(IST)
#                 is_trading_day = now_ist.weekday() < 5
                
#                 if is_trading_day:
#                     if now_ist.time() >= AUTO_SQUARE_OFF_TIME: self.auto_square_off()

#                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
#                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#                     circuit_limits = self._get_redis_json('circuit_limits', {})
#                     if live_ohlc_data and live_nfo_ohlc_data:
#                         self.check_for_expiry_day_exit(live_ohlc_data)
#                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
#                     if now_ist.time() >= self.account.option_trading_start_time and now_ist.time() <= self.account.option_trading_end_time:
#                         if live_ohlc_data:
#                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

#                 time.sleep(getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1))

#             except TokenException as e:
#                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
#                 self.is_running = False
#             except Exception as e:
#                 ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
#                 time.sleep(5)
                
#         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

#     def refresh_settings_periodically(self):
#         """ Refreshes account settings from DB every 60 seconds. """
#         if time.time() - self.last_settings_refresh > 60:
#             self.account.refresh_from_db()
#             self.last_settings_refresh = time.time()

#     def _sync_option_trade_and_pnl_from_db(self):
#         """ Syncs daily trade counts and realized P&L from DB to Redis on startup or day change. """
#         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
#         today = datetime.now(IST).date()
#         self.account.refresh_from_db()

#         if self.account.option_last_trade_date != today:
#             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
#             self.account.option_last_trade_date = today
#             self.account.option_call_trades_today = 0
#             self.account.option_put_trades_today = 0
#             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
#             redis_client.delete(self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key)
#             redis_client.set(self.daily_pnl_key, 0, ex=86400)
#         else:
#             today_start = IST.localize(datetime.combine(today, dt_time.min))
#             closed_pnl = sum(t.pnl for t in AlgoTrade.objects.filter(
#                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
#             ) if t.pnl is not None)
#             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
#             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

#         pipe = redis_client.pipeline()
#         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:CE", self.account.option_call_trades_today)
#         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:PE", self.account.option_put_trades_today)
#         pipe.setnx(self.wallet_key, self.account.option_wallet)
#         pipe.expire(self.wallet_key, 86400)
#         pipe.execute()

#     def load_open_trades(self):
#         """ Loads all open/pending trades from DB into the in-memory cache on startup. """
#         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
#         self.open_trades_cache = {}
#         for trade in open_trades:
#             if trade.status == 'OPEN' and not trade.high_water_mark:
#                 trade.high_water_mark = trade.entry_price
#             self.open_trades_cache[trade.id] = trade
        
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN':
#                 redis_client.sadd(self.monitored_symbols_key, trade.symbol)
#                 self._subscribe_open_trade_token(trade.symbol)
#         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

#     def _find_best_option_contract(self, stock_data, option_type):
#         """ Selects the best option contract (CE/PE) for the underlying. """
#         underlying_symbol = stock_data['symbol']
#         ltp = stock_data['ltp']
#         contracts = self.nfo_instruments.get(underlying_symbol, [])
#         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
#         if not contracts: return None, None

#         today = datetime.now(IST).date()
#         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))

#         selected_expiry = None
#         for expiry in all_expiries:
#             if expiry >= today:
#                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
#                 if contracts_at_expiry:
#                     if expiry == today and (expiry - today).days <= DAYS_FOR_EXPIRY_ROLLOVER:
#                         continue
#                     selected_expiry = expiry
#                     break
        
#         if not selected_expiry: return None, None
        
#         selected_expiry_str = selected_expiry.isoformat()
#         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
        
#         strike_step = get_strike_step(ltp)
#         strike_pct = self.account.option_strike_percentage / 100.0
#         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
#         target_strike = round(target_price / strike_step) * strike_step
        
#         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
#         if best_match:
#             lot_size = best_match.get('lot_size') or 1
#             return best_match.get('tradingsymbol'), int(lot_size)
#         else:
#             return None, None

#     def _get_initial_entry_price(self, option_symbol):
#         """ Calculates the initial limit price for entry: LTP + 0.10. """
#         ltp = get_option_ltp(redis_client, option_symbol)
#         if ltp <= 0:
#             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#             market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
#             best_ask_price = market_depth[0]['price'] if market_depth and market_depth[0].get('price') else 0
#             if best_ask_price > 0:
#                  price = best_ask_price + INITIAL_ENTRY_BUFFER
#             else:
#                 raise ValueError(f"Cannot determine initial entry price for {option_symbol}. LTP and depth are zero/missing.")
#         else:
#             price = ltp + INITIAL_ENTRY_BUFFER
        
#         limit_price = round_to_tick(price)
#         return limit_price

#     def _get_padded_entry_price(self, option_symbol):
#         """ Calculates padded limit price for entry chases (Best Ask + 5% padding). """
#         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract on entry chase: {option_symbol}")
        
#         best_ask_price = market_depth[0]['price']
#         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
#         limit_price = round_to_tick(padded_price)
#         return limit_price

#     def _calculate_order_details(self, option_symbol, lot_size):
#         """ Calculates required capital based on market price. """
#         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')

#         if market_depth and market_depth[0].get('price'):
#             best_price = market_depth[0]['price']
#         else:
#             ltp = get_option_ltp(redis_client, option_symbol)
#             if ltp <= 0:
#                 raise ValueError(f"Illiquid contract (no depth or LTP): {option_symbol}")
#             best_price = ltp
        
#         required_capital = best_price * lot_size * self.account.option_lots
#         return best_price, required_capital

#     def _has_sufficient_capital(self, required_capital, symbol):
#         """ Checks if available wallet balance meets required capital. """
#         wallet_val = float(redis_client.get(self.wallet_key) or 0)
#         has_capital = wallet_val >= required_capital
#         ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
#         return has_capital

#     def _reserve_trade_slot(self, option_type, underlying_symbol):
#         """ Atomically reserves a trade slot using Lua script in Redis. """
#         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
#         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
#         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        
#         lua_script = """
#         local count = tonumber(redis.call('GET', KEYS[1]) or 0)
#         local res_count = redis.call('SCARD', KEYS[2])
#         if (count + res_count) < tonumber(ARGV[1]) then
#             redis.call('SADD', KEYS[2], ARGV[2])
#             redis.call('EXPIRE', KEYS[2], 300)
#             return 1
#         end; return 0
#         """
#         reservation_id = uuid.uuid4().hex
#         if bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id)):
#             return reservation_id
#         else:
#             return None

#     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
#         """ Commits a reservation by removing from pending set and incrementing committed count. """
#         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
#         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        
#         lua_script = """
#         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
#             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
#         end; return 0
#         """
#         if bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id)):
#             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

#     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
#         """ Releases a pending reservation on failure. """
#         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
#         if redis_client.srem(res_key, reservation_id):
#             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

#     def _safe_decr_trade_count(self, option_type):
#         """ Safely decrements Redis trade count only if >0. """
#         key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
#         redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

#     @transaction.atomic
#     def _update_account_trade_count(self, option_type, increment):
#         """ Updates DB trade counts atomically with select_for_update. """
#         try:
#             acc = Account.objects.select_for_update().get(id=self.account.id)
#             if option_type == 'CE':
#                 acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
#             else:
#                 acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
#             acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
#             self.account = acc
#         except Exception as e:
#             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")

#     def exit_trade(self, trade, reason="", exit_order_type=None):
#         """ Places an exit order (STRICTLY LIMIT) for a trade. *** NO MARKET ORDERS *** """
#         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
#         if not self._acquire_symbol_lock(trade.id, 'exit'):
#             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
#             return

#         try:
#             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            
#             with transaction.atomic():
#                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
#                 if trade_to_update.status != 'OPEN':
#                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
#                     return
                
#                 # Use Padded Limit Order for all exits (SL, Target, Auto Square-off)
#                 is_profit_taking = ("Target" in reason)
#                 exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
                
#                 order_id = self._rate_limited_place_order(
#                     variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                     tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                     quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                     order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
#                 )

#                 trade_to_update.status = 'PENDING_EXIT'
#                 trade_to_update.exit_order_id = order_id
#                 trade_to_update.exit_chase_count = 1 # Start chase count
#                 trade_to_update.save()
                
#                 redis_client.sadd(self.exiting_trades_key, trade.id)
#                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED (LIMIT) for {trade.symbol} ({reason}), Order ID: {order_id}")
            
#             fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_to_update.id,), daemon=True)
#             fallback_thread.start()
#         except AlgoTrade.DoesNotExist:
#             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
#             self.open_trades_cache.pop(trade.id, None)
#         except Exception as e:
#             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
#             redis_client.srem(self.exiting_trades_key, trade.id)
#         finally:
#             self._release_symbol_lock(trade.id, 'exit')

#     def monitor_and_manage_trades(self, live_quotes):
#         """ Monitors all open trades for exit conditions. """
#         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         if not open_trades: return

#         for trade in open_trades:
#             ltp_data = live_quotes.get(trade.symbol)
#             if ltp_data and ltp_data['ltp'] > 0:
#                 self.check_exit_conditions(trade, ltp_data)
        
#         self._batch_update_watermarks()

#     def check_exit_conditions(self, trade, ltp_data):
#         """ Evaluates exit conditions (Target, SL, Trailing SL). """
#         ltp = ltp_data.get('ltp', trade.entry_price)
#         if ltp <= 0: return

#         exit_triggered = False
#         reason = ""

#         if trade.transaction_type == 'BUY':
#             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
#             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
#             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
#             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
            
#             if ltp >= target_price: exit_triggered = True; reason = "Target Hit"
#             elif ltp <= stop_loss_price: exit_triggered = True; reason = "Stop Loss Hit"
#             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark: exit_triggered = True; reason = "Trailing SL Hit"
        
#         else:  # SELL
#             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
#             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
#             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
#             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)

#             if ltp <= target_price: exit_triggered = True; reason = "Target Hit"
#             elif ltp >= stop_loss_price: exit_triggered = True; reason = "Stop Loss Hit"
#             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark: exit_triggered = True; reason = "Trailing SL Hit"
            
#         if exit_triggered:
#             self.exit_trade(trade, reason)


#     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
#         """ Scans for new BUY (CE) or SELL (PE) signals. """
#         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
#         traded_today = self._get_redis_set(self.traded_symbols_key)
#         now_time = datetime.now(IST).time()

#         call_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE"
#         put_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        
#         call_trades_today = int(redis_client.get(call_count_key) or 0)
#         put_trades_today = int(redis_client.get(put_count_key) or 0)

#         if (call_trades_today + put_trades_today) >= self.account.option_max_total_trades:
#             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached. No new trades will be placed.")
#             return

#         LONG_PCT_THRESHOLD = 0.002
#         SHORT_PCT_THRESHOLD = -0.002
#         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008

#         # Handle CE (BUY) signals
#         if now_time >= self.account.option_call_start_time and call_trades_today < self.account.option_max_call_trades:
#             gainers = self._get_redis_json('fno_gainers', [])
#             call_candidates = self._filter_candidates(gainers, 'CE')
#             for stock in call_candidates:
#                 symbol = stock.get('symbol')
#                 if not symbol or symbol not in fno_stocks or symbol in traded_today: continue
#                 data = live_ohlc_data.get(symbol)
#                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']): continue
                
#                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)

#                 if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD: continue
#                 open_low_diff_ok = ((open_price - low) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT if open_price > 0 else False

#                 if (open_price == low or open_low_diff_ok) and ltp >= high and volume > 4000:
#                     limits = circuit_limits.get(symbol, {}); upper_limit = limits.get('upper', float('inf'))
#                     if ltp >= upper_limit: continue
#                     data['symbol'] = symbol
#                     self.initiate_trade(data, 'CE')

#         # Handle PE (SELL) signals
#         if now_time >= self.account.option_put_start_time and put_trades_today < self.account.option_max_put_trades:
#             losers = self._get_redis_json('fno_losers', [])
#             put_candidates = self._filter_candidates(losers, 'PE')
#             for stock in put_candidates:
#                 symbol = stock.get('symbol')
#                 if not symbol or symbol not in fno_stocks or symbol in traded_today: continue
#                 data = live_ohlc_data.get(symbol)
#                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']): continue
                
#                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)

#                 if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD: continue
#                 open_high_diff_ok = ((high - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT if open_price > 0 else False

#                 # if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 3000:
#                 if (open_price == high or open_high_diff_ok) and volume > 3000 and ltp>300:
#                     limits = circuit_limits.get(symbol, {}); lower_limit = limits.get('lower', float('-inf'))
#                     if ltp <= lower_limit: continue
#                     data['symbol'] = symbol
#                     self.initiate_trade(data, 'PE')

#     def initiate_trade(self, stock_data, option_type):
#         """ Full trade initiation flow with initial (LTP + 0.10) LIMIT order. """
#         underlying_symbol = stock_data['symbol']
#         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

#         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
#             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
#             return

#         reservation_id = None
#         trade = None
#         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
#         if not redis_client.sadd(monitored_key, underlying_symbol):
#             self._release_symbol_lock(underlying_symbol, 'entry'); return

#         try:
#             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
#             if not reservation_id: raise ValueError("Failed to reserve trade slot.")

#             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
#             if not option_symbol: raise ValueError("Could not find a suitable option contract.")

#             quantity = lot_size * self.account.option_lots
#             if not self._check_liquidity(option_symbol, quantity): raise ValueError("Liquidity check failed.")

#             if self.account.option_max_lot_size_limit > 0 and lot_size > self.account.option_max_lot_size_limit:
#                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Lot size ({lot_size}) exceeds user limit.")
#                 return

#             limit_price = self._get_initial_entry_price(option_symbol) # LTP + 0.10
#             required_capital = limit_price * quantity 
#             if not self._has_sufficient_capital(required_capital, option_symbol): raise ValueError("Insufficient capital.")

#             # Create trade record in DB (setting initial chase count to 0)
#             with transaction.atomic():
#                 trade = AlgoTrade.objects.create(
#                     account=self.account, symbol=option_symbol, transaction_type='BUY',
#                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
#                     status='PENDING_ENTRY', entry_time=timezone.now(),
#                     entry_chase_count=0, exit_chase_count=0
#                 )
#                 self._update_account_trade_count(option_type, 1)

#             # Place the actual order - LIMIT only
#             order_id = self._rate_limited_place_order(
#                 exchange=self.kite.EXCHANGE_NFO, tradingsymbol=option_symbol, 
#                 transaction_type=self.kite.TRANSACTION_TYPE_BUY, quantity=quantity, 
#                 product=self.kite.PRODUCT_MIS, order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
#             )

#             # Update trade with order ID and set chase count to 1 (first attempt)
#             with transaction.atomic():
#                 trade.entry_order_id = order_id
#                 trade.entry_chase_count = 1 
#                 trade.save(update_fields=['entry_order_id', 'entry_chase_count'])

#             self._commit_reservation(reservation_id, option_type, underlying_symbol)
#             reservation_id = None

#             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
#             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Initial Limit (LTP+0.10) placed.")

#             # Fallback 1s poll
#             time.sleep(1)
#             try:
#                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
#                 last_order = order_history[-1] if order_history else None
#                 if last_order and last_order.get('status') == 'COMPLETE':
#                     self._reconcile_entry_from_event(trade.id, last_order)
#                 elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
#                     self._chase_stuck_entry(trade, last_order)
#             except Exception: pass

#         except (ValueError, OrderException, GeneralException) as e:
#             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
#             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
#             if trade and trade.id:
#                 trade.status = 'FAILED'
#                 trade.save()
#             self._update_account_trade_count(option_type, -1)
#         finally:
#             if reservation_id: self._release_reservation(reservation_id, option_type, underlying_symbol)
#             redis_client.srem(monitored_key, underlying_symbol)
#             self._release_symbol_lock(underlying_symbol, 'entry')


#     def _check_liquidity(self, symbol, quantity_needed):
#         """ Pre-trade liquidity check. """
#         try:
#             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#             depth = live_ohlc_data.get(symbol, {}).get('depth', {})

#             bids = depth.get('buy', []); asks = depth.get('sell', [])
#             if not bids or not asks:
#                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
#                 return ltp > 0

#             best_bid = bids[0]['price']; best_ask = asks[0]['price']
#             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')

#             if spread > 0.05: return False

#             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
#             if total_ask_quantity < quantity_needed: return False

#             return True
#         except Exception as e:
#             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
#             return False

#     def _get_exit_limit_price(self, symbol, is_profit_taking):
#         """ Calculates padded limit price for exit orders (buy-side depth). """
#         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')

#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract on exit: {symbol}")

#         best_bid_price = market_depth[0]['price']

#         if is_profit_taking:
#             # More aggressive reduction to ensure fill
#             padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
#         else:
#             # Slightly less aggressive reduction on stop loss (still padded)
#             padded_price = best_bid_price * (1 - (ORDER_PADDING_PCT / 2)) 

#         price = round_to_tick(padded_price)
#         return price

#     def _batch_update_watermarks(self):
#         """ Batches DB updates for high/low watermarks every 5 seconds. """
#         if time.time() - self.last_watermark_update_time > 5:
#             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#             if trades_to_update:
#                 try:
#                     AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
#                     self.last_watermark_update_time = time.time()
#                 except Exception as e:
#                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

#     def _get_redis_json(self, key, default=None):
#         """ Safely retrieves and parses JSON from Redis. """
#         try:
#             raw = redis_client.get(key)
#             return json.loads(raw) if raw else default
#         except (redis.RedisError, json.JSONDecodeError, TypeError):
#             return default

#     def _get_redis_set(self, key):
#         """ Retrieves a Redis set, decoding bytes. """
#         try:
#             raw_set = redis_client.smembers(key) or set()
#             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
#         except redis.RedisError as e:
#             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
#             return set()

#     def _filter_candidates(self, candidates, option_type):
#         """
#         Filters signal candidates by sector (if enabled) and change threshold.
#         Prioritizes top sectors for better signal quality.
#         """
#         if not candidates:
#             return []
#         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

#         if self.account.option_use_sector_filter:
#             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
#             sectors = self._get_redis_json(key, [])
#             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
#             original_count = len(candidates)
#             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
#             ot_logger.debug(
#                 f"FILTER ({self.username}): After sector filter ({allowed_sectors}), "
#                 f"{len(candidates)} of {original_count} remain."
#             )

#         if option_type == 'CE':
#             threshold = self.account.option_gainer_change_threshold
#             original_count = len(candidates)
#             candidates = [c for c in candidates if 'change' in c and c['change'] < threshold]
#             ot_logger.info(
#                 f"FILTER ({self.username}): After CE change % filter (<{threshold}%), "
#                 f"{len(candidates)} of {original_count} remain."
#             )
#         else:
#             threshold = self.account.option_loser_change_threshold
#             original_count = len(candidates)
#             candidates = [c for c in candidates if 'change' in c and c['change'] > threshold]
#             ot_logger.info(
#                 f"FILTER ({self.username}): After PE change % filter (>{threshold}%), "
#                 f"{len(candidates)} of {original_count} remain."
#             )

#         return candidates


# # Utility function used by _subscribe_open_trade_token
# def safe_int(x, default=None):
#     """
#     Safely converts input to an integer, handling strings/floats with fallbacks.
#     Used for token conversion to ensure WebSocket compatibility.
#     """
#     try:
#         return int(x)
#     except Exception:
#         try:
#             return int(float(x))
#         except Exception:
#             return default

import json
import redis
import ssl
import logging
import math
import time
import calendar
import threading
import uuid
import os
from datetime import datetime, timedelta, date, time as dt_time
from io import StringIO
from collections import defaultdict

import pytz
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type

# Assuming these models and utilities are available in the project structure
from .models import Account, AlgoTrade 
from .utils import (
    is_market_open, get_kite, get_strike_step, send_telegram_message,
    round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
)

# Initialize logger for options trading module
ot_logger = logging.getLogger(__name__)

# Global Redis client connection for caching and pub/sub
redis_client = get_redis_connection()

# --- Timezone Setup ---
# Define IST timezone for all date/time operations in Indian market context
IST = pytz.timezone('Asia/Kolkata')

# --- Constants ---
# Maximum number of chase attempts for unfilled limit orders (CRITICAL REQUIREMENT)
MAX_CHASES = 25
# Number of days before expiry to consider rollover for positions
DAYS_FOR_EXPIRY_ROLLOVER = 3
# Time to automatically square off all open positions to avoid overnight risks
AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# Percentage padding added to limit orders for more aggressive fills
ORDER_PADDING_PCT = 0.05  # 5% padding for aggressive limit orders
# Timeout in seconds for Redis locks to allow greater concurrency in multi-threaded environment
LOCK_TIMEOUT_SECONDS = 10
# Rate limit for Kite API calls (orders, history, etc.): 10 requests per second
KITE_RATE_LIMIT_PER_SEC = 10
# Redis key prefix for rate limiting
RATE_LIMIT_KEY_PREFIX = "kite_rate_limit"
# Initial entry price buffer (10 paisa)
INITIAL_ENTRY_BUFFER = 0.10
# Pause duration after max exit chases are hit (CRITICAL REQUIREMENT)
MAX_CHASE_PAUSE_SECONDS = 5 


def json_date_converter(o):
    """
    Converts date objects to ISO 8601 string format for JSON serialization.
    This ensures compatibility when storing/retrieving dates in Redis or JSON dumps.
    """
    ot_logger.debug(f"JSON_DATE_CONVERTER: Input object type: {type(o)}, value: {o}")
    if isinstance(o, date):
        result = o.isoformat()
        ot_logger.debug(f"JSON_DATE_CONVERTER: Converted date {o} to ISO string: {result}")
        return result
    else:
        error_msg = f"Object of type {o.__class__.__name__} is not JSON serializable"
        ot_logger.error(f"JSON_DATE_CONVERTER: TypeError raised: {error_msg}")
        raise TypeError(error_msg)


def cache_nfo_instruments_for_day():
    """
    Fetches all NFO (Nifty Futures & Options) instruments from the broker API
    and caches them in Redis for fast access by trading clients throughout the day.
    """
    ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
    try:
        ot_logger.debug("NFO_CACHE: Querying for master account...")
        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        ot_logger.debug(f"NFO_CACHE: Master account query result: {master_account}")
        if not master_account:
            ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
            return

        ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
        kite = get_kite(master_account)
        ot_logger.debug(f"NFO_CACHE: Kite instance obtained for account: {master_account.id}")
        nfo_list = kite.instruments("NFO")
        ot_logger.debug(f"NFO_CACHE: Fetched NFO instruments list length: {len(nfo_list)}")

        structured_instruments = defaultdict(list)
        ot_logger.debug(f"NFO_CACHE: Initial structured_instruments: {dict(structured_instruments)}")
        for inst in nfo_list:
            ot_logger.debug(f"NFO_CACHE: Processing instrument: {inst}")
            if 'expiry' in inst and isinstance(inst['expiry'], date):
                inst['expiry'] = inst['expiry'].isoformat()
                ot_logger.debug(f"NFO_CACHE: Converted expiry date to ISO: {inst['expiry']}")
            
            underlying = inst.get('name')
            ot_logger.debug(f"NFO_CACHE: Underlying for inst: {underlying}")
            if underlying:
                structured_instruments[underlying].append(inst)
                ot_logger.debug(f"NFO_CACHE: Added to structured_instruments[{underlying}]: {inst['tradingsymbol']}")

        ot_logger.debug(f"NFO_CACHE: Final structured_instruments keys: {list(structured_instruments.keys())}, total entries: {sum(len(v) for v in structured_instruments.values())}")
        if structured_instruments:
            cache_data = json.dumps(structured_instruments)
            ot_logger.debug(f"NFO_CACHE: JSON serialized data length: {len(cache_data)}")
            redis_client.set('nfo_instrument_cache', cache_data, ex=86400)
            ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
        else:
            ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
    except Exception as e:
        ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


class OptionsTradingClient:
    """
    Manages all live options trading logic for a single user account.
    *** CRITICAL CHANGE: Only Limit Orders are used for all transactions (Entry, Exit, Chase, Square-off). ***
    """
    def __init__(self, account):
        """
        Initializes the trading client for the given account.
        """
        ot_logger.debug(f"OPTIONS_INIT: Input account ID: {account.id}")
        self.account = account
        self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
        ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set username: {self.username}")
        self.kite = get_kite(account)
        ot_logger.debug(f"OPTIONS_INIT ({self.username}): Kite instance obtained")
        self.is_running = True
        self.lock = threading.Lock()
        self.nfo_instruments = {}
        self.nfo_lookup_map = {}
        self.open_trades_cache = {}
        self.last_settings_refresh = time.time()
        self.last_watermark_update_time = time.time()
        self.MAX_EXIT_CHASE_ATTEMPTS = MAX_CHASES # Now 25
        ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set MAX_EXIT_CHASE_ATTEMPTS: {self.MAX_EXIT_CHASE_ATTEMPTS}")

        # Generate daily Redis keys
        today_str = datetime.now(IST).date().isoformat()
        ot_logger.debug(f"OPTIONS_INIT ({self.username}): Today string: {today_str}")
        self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
        self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
        self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
        self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
        self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
        self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
        self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        ot_logger.debug(f"OPTIONS_INIT ({self.username}): Generated Redis keys: wallet={self.wallet_key}, traded={self.traded_symbols_key}, etc.")

        # Setup Redis Pub/Sub for order updates
        self.redis_pubsub = redis_client.pubsub()
        self.order_update_channel = f"order_updates:{self.account.id}"
        self.websocket_pubsub_channel = 'subscribe_tokens'
        ot_logger.debug(f"OPTIONS_INIT ({self.username}): PubSub channel: {self.order_update_channel}")

        try:
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
            if not redis_client: raise ConnectionError("Redis client unavailable.")
            ot_logger.debug(f"OPTIONS_INIT ({self.username}): Redis client check: OK")
            if not all([self.account.option_wallet > 0, self.account.option_lots > 0, self.account.option_max_total_trades > 0]):
                raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
            ot_logger.debug(f"OPTIONS_INIT ({self.username}): Account config check: wallet={self.account.option_wallet}, lots={self.account.option_lots}, max_trades={self.account.option_max_total_trades}")
            if not self._load_nfo_instruments_from_cache():
                raise FileNotFoundError("NFO instrument cache not found in Redis.")
            ot_logger.debug(f"OPTIONS_INIT ({self.username}): NFO load check: OK")
            
            self._sync_option_trade_and_pnl_from_db()
            self.load_open_trades()
            
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

        except Exception as e:
            ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
            self.is_running = False

    def _rate_limited_api_call(self, func, *args, **kwargs):
        """ Rate limiter for Kite API calls using Redis ZSET sliding window (10 requests/sec). """
        ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Input func: {func.__name__}, args: {args}, kwargs: {kwargs}")
        key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
        limit = KITE_RATE_LIMIT_PER_SEC
        now = time.time()
        window = 1.0
        ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Rate limit key: {key}, limit: {limit}, window: {window}, now: {now}")
        while True:
            pipe = redis_client.pipeline()
            recent_count = redis_client.zcount(key, now - window, now)
            ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Recent count in window: {recent_count}")
            if recent_count < limit:
                pipe.zadd(key, {str(now): now})
                pipe.zremrangebyscore(key, 0, now - window)
                pipe.expire(key, int(window * 2))
                pipe.execute()
                ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Acquired slot in rate limit window")
                break
            else:
                ot_logger.warning(f"RATE_LIMIT ({self.username}): Hit {limit}/sec for {func.__name__}. Backoff 0.1s.")
                time.sleep(0.1)
                now = time.time()
        try:
            result = func(*args, **kwargs)
            ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Func {func.__name__} executed successfully, result type: {type(result)}")
            return result
        except Exception as e:
            ot_logger.error(f"RATE_LIMITED_CALL ({self.username}): {func.__name__} failed: {e}")
            raise

    def _rate_limited_place_order(self, **kwargs):
        """ Rate-limited wrapper for kite.place_order with retry logic. """
        ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Input kwargs: {kwargs}")
        @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
        def place_with_limit(**kw):
            log_kwargs = kw.copy()
            ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
            try:
                # Ensure it's always a LIMIT order
                current_order_type = kw.get('order_type')
                ot_logger.debug(f"PLACE_ORDER ({self.username}): Current order_type: {current_order_type}")
                if current_order_type != self.kite.ORDER_TYPE_LIMIT:
                    error_msg = "Only LIMIT orders are allowed."
                    ot_logger.error(f"PLACE_ORDER ({self.username}): Attempted to place non-LIMIT order. Aborting. Error: {error_msg}")
                    raise OrderException(error_msg)
                
                # FIX: Removed the explicit 'variety' argument here to prevent TypeError
                # 'variety' is already present in 'kw' passed from the calling functions.
                order_id = self._rate_limited_api_call(self.kite.place_order, **kw)
                ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
                ot_logger.debug(f"PLACE_ORDER ({self.username}): Order ID type: {type(order_id)}, value: {order_id}")
                return order_id
            except Exception as e:
                ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
                raise

        result = place_with_limit(**kwargs)
        ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Final result: {result}")
        return result

    def _load_nfo_instruments_from_cache(self):
        """ Loads pre-cached NFO instruments from Redis and builds a lookup map. """
        ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
        try:
            cache_key = 'nfo_instrument_cache'
            ot_logger.debug(f"NFO_LOAD ({self.username}): Fetching from Redis key: {cache_key}")
            nfo_cache_raw = redis_client.get(cache_key)
            ot_logger.debug(f"NFO_LOAD ({self.username}): Raw cache data type: {type(nfo_cache_raw)}, value: {nfo_cache_raw}")
            if nfo_cache_raw:
                if isinstance(nfo_cache_raw, bytes): 
                    nfo_cache_raw = nfo_cache_raw.decode('utf-8')
                    ot_logger.debug(f"NFO_LOAD ({self.username}): Decoded bytes to string")
                self.nfo_instruments = json.loads(nfo_cache_raw)
                ot_logger.debug(f"NFO_LOAD ({self.username}): Loaded nfo_instruments keys: {list(self.nfo_instruments.keys())}")
                self.nfo_lookup_map = {}
                ot_logger.debug(f"NFO_LOAD ({self.username}): Initial nfo_lookup_map: {self.nfo_lookup_map}")
                for underlying, contracts in self.nfo_instruments.items():
                    ot_logger.debug(f"NFO_LOAD ({self.username}): Processing underlying: {underlying}, contracts count: {len(contracts)}")
                    for inst in contracts:
                        tradingsymbol = inst.get('tradingsymbol')
                        ot_logger.debug(f"NFO_LOAD ({self.username}): Processing inst tradingsymbol: {tradingsymbol}")
                        if tradingsymbol:
                            token = inst.get('instrument_token') or inst.get('token')
                            ot_logger.debug(f"NFO_LOAD ({self.username}): Token for {tradingsymbol}: {token}")
                            if token:
                                self.nfo_lookup_map[tradingsymbol] = inst
                                ot_logger.debug(f"NFO_LOAD ({self.username}): Added to lookup_map: {tradingsymbol} -> {inst['name']}")
                ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
                ot_logger.debug(f"NFO_LOAD ({self.username}): Final nfo_lookup_map size: {len(self.nfo_lookup_map)}")
                return True
            else:
                ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
                return False
        except (redis.RedisError, json.JSONDecodeError) as e:
            ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
            return False

    def _subscribe_open_trade_token(self, symbol):
        """ Publishes the instrument token of a newly opened trade to the FnoTickerManager via Redis Pub/Sub. """
        ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Input symbol: {symbol}")
        inst = self.nfo_lookup_map.get(symbol)
        ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Found inst for {symbol}: {inst}")
        token = safe_int(inst.get('instrument_token') or inst.get('token')) if inst else None
        ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Extracted token: {token}")
        if token:
            try:
                pub_data = json.dumps([token])
                ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Publishing data: {pub_data} to channel: {self.websocket_pubsub_channel}")
                redis_client.publish(self.websocket_pubsub_channel, pub_data)
                ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
            except Exception as e:
                ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
        else:
            ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}.")

    def _listen_for_order_updates(self):
        """ Dedicated thread for real-time order status updates from Pub/Sub. """
        ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Starting listener thread for channel: {self.order_update_channel}")
        try:
            self.redis_pubsub.subscribe(self.order_update_channel)
            ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Subscribed to channel")
            for message in self.redis_pubsub.listen():
                ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Received message type: {message.get('type')}, data: {message.get('data')}")
                if message['type'] == 'message':
                    order_data = json.loads(message['data'])
                    ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Parsed order_data: {order_data}")
                    order_id = order_data.get('order_id')
                    order_status = order_data.get('status')
                    ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

                    trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Found trade_to_reconcile: {trade_to_reconcile.id if trade_to_reconcile else None}")
                    
                    if trade_to_reconcile:
                        if order_status == 'COMPLETE':
                            current_status = trade_to_reconcile.status
                            ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Trade status: {current_status}")
                            if current_status == 'PENDING_ENTRY':
                                self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
                            elif current_status == 'PENDING_EXIT':
                                self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

                        elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
                            # Trigger chase logic for stuck limit orders
                            current_status = trade_to_reconcile.status
                            ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Handling non-complete status {order_status} for trade status {current_status}")
                            if current_status == 'PENDING_ENTRY':
                                self._chase_stuck_entry(trade_to_reconcile, order_data)
                            elif current_status == 'PENDING_EXIT':
                                self._chase_stuck_exit(trade_to_reconcile)

        except Exception as e:
            ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

    def _acquire_symbol_lock(self, symbol, lock_type):
        """ Acquires a Redis-based distributed lock. """
        ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Attempting to acquire lock for symbol: {symbol}, type: {lock_type}")
        lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
        ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Lock key: {lock_key}")
        result = redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)
        ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Set result: {result}")
        return result

    def _release_symbol_lock(self, symbol, lock_type):
        """ Releases the Redis lock. """
        ot_logger.debug(f"RELEASE_LOCK ({self.username}): Releasing lock for symbol: {symbol}, type: {lock_type}")
        lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
        ot_logger.debug(f"RELEASE_LOCK ({self.username}): Lock key: {lock_key}")
        deleted_count = redis_client.delete(lock_key)
        ot_logger.debug(f"RELEASE_LOCK ({self.username}): Deleted count: {deleted_count}")

    @transaction.atomic
    def _chase_stuck_entry(self, trade, order_data):
        """ Handles stuck entry by placing a new Padded Limit Order if initial (10 paisa) fails. """
        ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Input trade ID: {trade.id}, order_data: {order_data}")
        if not self._acquire_symbol_lock(trade.id, 'entry'):
            ot_logger.warning(f"CHASE_ENTRY ({self.username}): Could not acquire lock for trade {trade.id}. Skipping.")
            return

        try:
            ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Fetching trade from DB with select_for_update")
            trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
            ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Current trade status: {trade.status}")

            if trade.status != 'PENDING_ENTRY': 
                ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Trade status changed to {trade.status}, returning")
                return
            
            # Increment chase count on failure
            trade.entry_chase_count = (trade.entry_chase_count or 0) + 1
            trade.save(update_fields=['entry_chase_count'])
            chase_count = trade.entry_chase_count
            ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Incremented entry_chase_count to {chase_count}")

            if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
                self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry failed after max chases ({chase_count}).")
                ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed after max chases. Rolled back.")
                return
            
            ot_logger.warning(f"CHASE_ENTRY ({self.username}): Entry for {trade.symbol} failed. Initiating Padded Limit chase attempt {chase_count}.")

            # 1. Cancel previous order (if possible)
            if trade.entry_order_id:
                ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Attempting to cancel previous order ID: {trade.entry_order_id}")
                try:
                    self._rate_limited_api_call(self.kite.cancel_order, trade.entry_order_id)
                    ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Cancelled previous order successfully")
                except Exception as cancel_e:
                    ot_logger.warning(f"CHASE_STUCK_ENTRY ({self.username}): Failed to cancel previous order: {cancel_e}")

            # 2. Calculate new Padded Limit Price
            limit_price = self._get_padded_entry_price(trade.symbol)
            ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Calculated padded entry price: {limit_price}")
            
            # 3. Place new Padded Limit Order
            new_order_id = self._rate_limited_place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
            )
            ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Placed new order ID: {new_order_id}")

            # 4. Update DB with new order ID
            trade.entry_order_id = new_order_id
            trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
            ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Updated DB with new order ID and chase count")

            ot_logger.info(f"CHASE_ENTRY ({self.username}): New Padded Limit Entry placed. Attempt: {trade.entry_chase_count}")

        except Exception as e:
            ot_logger.error(f"CHASE_ENTRY ({self.username}): Error during entry chase: {e}", exc_info=True)
            self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Chase order placement failed.")
        finally:
            self._release_symbol_lock(trade.id, 'entry')
            ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Released entry lock for trade {trade.id}")

    @transaction.atomic
    def _chase_stuck_exit(self, trade):
        """
        *** LIMIT ORDER ONLY CHASE WITH 25-RETRY AND 5S PAUSE ***
        Chases a stuck exit order by cancelling the original and placing a new Padded Limit Order.
        If max chases (25) are reached, it pauses for 5s and resets the count for a full retry cycle.
        """
        ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Input trade ID: {trade.id}")
        if not self._acquire_symbol_lock(trade.id, 'exit'):
            ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping chase.")
            return

        try:
            ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Fetching trade from DB with select_for_update")
            trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
            ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current trade status: {trade.status}")

            if trade.status != 'PENDING_EXIT': 
                ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Trade status changed to {trade.status}, returning")
                return

            chase_count = trade.exit_chase_count or 0
            ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current exit_chase_count: {chase_count}")

            if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
                ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({self.MAX_EXIT_CHASE_ATTEMPTS}) reached for {trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
                time.sleep(MAX_CHASE_PAUSE_SECONDS)
                chase_count = 0
                ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Reset chase_count to 0 after pause")
            
            ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

            # 1. Cancel the previous failed order (if not already cancelled by broker)
            if trade.exit_order_id:
                ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Attempting to cancel previous order ID: {trade.exit_order_id}")
                try:
                    self._rate_limited_api_call(self.kite.cancel_order, trade.exit_order_id)
                    ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Cancelled previous order successfully")
                except Exception as cancel_e:
                    ot_logger.warning(f"CHASE_STUCK_EXIT ({self.username}): Failed to cancel previous order: {cancel_e}")

            # 2. Place new Padded Limit Order (aggressive padding for exit fill)
            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Exit transaction_type: {exit_transaction_type}")
            exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=True)
            ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Calculated exit price: {exit_price}")
            
            new_order_id = self._rate_limited_place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
            )
            ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Placed new order ID: {new_order_id}")

            # 3. Update DB with new order ID and increment chase count
            trade.exit_order_id = new_order_id
            trade.exit_chase_count = chase_count + 1
            trade.save(update_fields=['exit_order_id', 'exit_chase_count'])
            ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Updated DB with new order ID and chase count: {trade.exit_chase_count}")

            ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {trade.exit_chase_count}")
        
        except Exception as e:
            ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
        finally:
            self._release_symbol_lock(trade.id, 'exit')
            ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Released exit lock for trade {trade.id}")

    def _fallback_poll_exit(self, trade_id):
        """ Fallback polling thread for exit orders (Limit Order Chase only). """
        ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Starting poll for trade ID: {trade_id}, max iterations: 15")
        for iteration in range(15):
            ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Iteration {iteration + 1}")
            time.sleep(2)
            try:
                trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Fetched trade status: {trade.status}")
                if trade.status != 'PENDING_EXIT': 
                    ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Status changed to {trade.status}, returning")
                    return
                order_id = trade.exit_order_id
                ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order ID: {order_id}")
                if not order_id: 
                    ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): No order ID, returning")
                    return
                order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
                ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order history length: {len(order_history)}")
                last_order = order_history[-1] if order_history else None
                ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Last order: {last_order}")
                if last_order:
                    status = last_order.get('status')
                    ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order status: {status}")
                    if status == 'COMPLETE':
                        self._reconcile_exit_from_event(trade_id, last_order)
                        ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Reconciled COMPLETE exit")
                        return
                    elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
                        self._chase_stuck_exit(trade)
                        ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Triggered chase for status {status}")
                        return
            except Exception as e:
                ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")
        
        try:
            trade = AlgoTrade.objects.get(id=trade_id)
            ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check - trade status: {trade.status}")
            if trade.status == 'PENDING_EXIT':
                ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
                self._chase_stuck_exit(trade)
        except Exception as e:
            ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

    @transaction.atomic
    def _reconcile_entry_from_event(self, trade_id, order_data):
        """ Reconciles entry on COMPLETE, updates status/watermarks, and resets chase count. """
        ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
        if not self._acquire_symbol_lock(trade_id, 'entry'):
            ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
            return
        trade = None
        try:
            ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
            trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
            ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
            if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_ENTRY':
                filled_quantity = order_data.get('filled_quantity', 0)
                ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Filled quantity: {filled_quantity}")
                if filled_quantity > 0:
                    trade.status = 'OPEN'
                    trade.entry_price = order_data['average_price']
                    ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Set entry_price: {trade.entry_price}")
                    trade.quantity = filled_quantity
                    trade.high_water_mark = trade.entry_price
                    trade.low_water_mark = trade.entry_price
                    trade.entry_chase_count = 0 # Reset on successful fill
                    trade.save()
                    ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Saved trade updates, status: OPEN")
                    self.open_trades_cache[trade.id] = trade
                    ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added to open_trades_cache, size now: {len(self.open_trades_cache)}")
                    redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                    ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added symbol to monitored: {trade.symbol}")
                    self._subscribe_open_trade_token(trade.symbol)
                    live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
                    ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetched live_nfo_ohlc_data keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}")
                    if live_nfo_ohlc_data:
                        ltp_data = live_nfo_ohlc_data.get(trade.symbol)
                        ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
                        if ltp_data and ltp_data.get('ltp', 0) > 0:
                            self.check_exit_conditions(trade, ltp_data)
                            ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Checked exit conditions with LTP: {ltp_data.get('ltp')}")
        except AlgoTrade.DoesNotExist: 
            ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found.")
        except Exception as e: 
            ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
        finally:
            if trade: 
                self._release_symbol_lock(trade.id, 'entry')
                ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Released entry lock for {trade.id}")

    @transaction.atomic
    def _reconcile_exit_from_event(self, trade_id, order_data):
        """ Reconciles exit on COMPLETE, calculates P&L, removes from cache, and resets chase count. """
        ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
        if not self._acquire_symbol_lock(trade_id, 'exit'):
            ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
            return
        trade = None
        try:
            ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
            trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
            ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
            if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_EXIT':
                trade.status = 'CLOSED'
                trade.exit_price = order_data['average_price']
                ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Set exit_price: {trade.exit_price}")
                trade.exit_time = timezone.now()
                pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Calculated PNL: {pnl}")
                trade.pnl = pnl
                trade.exit_chase_count = 0 # Reset on successful fill
                trade.save()
                ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Saved trade updates, status: CLOSED, PNL: {pnl}")
                redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Incremented daily PNL key by {pnl}")
                self.open_trades_cache.pop(trade.id, None)
                ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from open_trades_cache, size now: {len(self.open_trades_cache)}")
                redis_client.srem(self.monitored_symbols_key, trade.symbol)
                ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed symbol from monitored: {trade.symbol}")
                redis_client.srem(self.exiting_trades_key, trade.id)
                ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from exiting_trades_key")
                ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol}.")

            elif order_data.get('status') in ['REJECTED', 'CANCELLED'] and trade.status == 'PENDING_EXIT':
                ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
                self._chase_stuck_exit(trade)
        except AlgoTrade.DoesNotExist: 
            ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
        except Exception as e: 
            ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
        finally:
            if trade: 
                self._release_symbol_lock(trade.id, 'exit')
                ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Released exit lock for {trade.id}")

    def _handle_failed_placement(self, trade, option_type, reason=""):
        """ Rolls back a failed trade placement. """
        ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Input trade ID: {trade.id if trade else None}, option_type: {option_type}, reason: {reason}")
        ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
        try:
            if trade and trade.id:
                trade.status = 'FAILED'
                trade.save()
                ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Updated trade status to FAILED in DB")
            self._update_account_trade_count(option_type, -1)
            ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Decremented trade count for {option_type}")
        except Exception as e:
            ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

    def auto_square_off(self):
        """ Squares off all open positions using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
        ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions with Limit Orders.")
        open_trades_list = list(self.open_trades_cache.values())
        ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Open trades count: {len(open_trades_list)}")
        for trade in open_trades_list:
            ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
            if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
                ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Triggering exit for trade {trade.id}")
                self.exit_trade(trade, "Auto Square-Off - LIMIT ONLY")

    def check_for_expiry_day_exit(self, live_ohlc_data):
        """ Checks for expiry day and auto-squares off using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
        ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}")
        today = datetime.now(IST).date()
        ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Today date: {today}")
        open_trades_list = list(self.open_trades_cache.values())
        ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Open trades count: {len(open_trades_list)}")
        for trade in open_trades_list:
            ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
            if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
                contract_details = self.nfo_lookup_map.get(trade.symbol)
                ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Contract details for {trade.symbol}: {contract_details}")
                if not contract_details: 
                    ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No contract details, continue")
                    continue

                expiry_date_str = contract_details.get('expiry')
                ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Expiry date str: {expiry_date_str}")
                if not expiry_date_str: 
                    ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No expiry str, continue")
                    continue

                try:
                    expiry_date = datetime.fromisoformat(expiry_date_str).date()
                    ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Parsed expiry date: {expiry_date}")
                except ValueError: 
                    ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): ValueError parsing expiry, continue")
                    continue
                
                if expiry_date == today:
                    ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off with Limit Order.")
                    self.exit_trade(trade, "Expiry Day Square-Off - LIMIT ONLY")

    def run(self):
        """ Main trading loop. """
        ot_logger.debug(f"RUN ({self.username}): Starting run loop, is_running: {self.is_running}")
        if not self.is_running:
            ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
            return

        order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
        order_listener_thread.start()
        ot_logger.debug(f"RUN ({self.username}): Started order listener thread")

        ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
        while self.is_running:
            try:
                self.refresh_settings_periodically()
                if not self.account.is_option_trading_active:
                    ot_logger.debug(f"RUN ({self.username}): Trading not active, sleep 60s")
                    time.sleep(60); continue

                now_ist = datetime.now(IST)
                ot_logger.debug(f"RUN ({self.username}): Current IST time: {now_ist}")
                is_trading_day = now_ist.weekday() < 5
                ot_logger.debug(f"RUN ({self.username}): Is trading day: {is_trading_day}")
                
                if is_trading_day:
                    current_time = now_ist.time()
                    ot_logger.debug(f"RUN ({self.username}): Current time: {current_time}")
                    if current_time >= AUTO_SQUARE_OFF_TIME: 
                        ot_logger.debug(f"RUN ({self.username}): Time >= square off {AUTO_SQUARE_OFF_TIME}, triggering auto square off")
                        self.auto_square_off()

                    live_ohlc_data = self._get_redis_json('live_ohlc_data')
                    live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    ot_logger.debug(f"RUN ({self.username}): Fetched live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, nfo keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}, circuit keys: {list(circuit_limits.keys())}")
                    if live_ohlc_data and live_nfo_ohlc_data:
                        self.check_for_expiry_day_exit(live_ohlc_data)
                        self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
                    start_time = self.account.option_trading_start_time
                    end_time = self.account.option_trading_end_time
                    ot_logger.debug(f"RUN ({self.username}): Trading window: {start_time} to {end_time}")
                    if current_time >= start_time and current_time <= end_time:
                        ot_logger.debug(f"RUN ({self.username}): Within trading window, scanning for signals")
                        if live_ohlc_data:
                            self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

                loop_interval = getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1)
                ot_logger.debug(f"RUN ({self.username}): Sleeping for {loop_interval}s")
                time.sleep(loop_interval)

            except TokenException as e:
                ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
                self.is_running = False
            except Exception as e:
                ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(5)
                
        ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

    def refresh_settings_periodically(self):
        """ Refreshes account settings from DB every 60 seconds. """
        current_time = time.time()
        time_since_refresh = current_time - self.last_settings_refresh
        ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Time since last refresh: {time_since_refresh}s")
        if time_since_refresh > 60:
            self.account.refresh_from_db()
            ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Refreshed account from DB, new wallet: {self.account.option_wallet}")
            self.last_settings_refresh = current_time

    def _sync_option_trade_and_pnl_from_db(self):
        """ Syncs daily trade counts and realized P&L from DB to Redis on startup or day change. """
        ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
        today = datetime.now(IST).date()
        ot_logger.debug(f"SYNC ({self.username}): Today: {today}")
        self.account.refresh_from_db()
        ot_logger.debug(f"SYNC ({self.username}): Refreshed account, last_trade_date: {self.account.option_last_trade_date}")

        if self.account.option_last_trade_date != today:
            ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
            self.account.option_last_trade_date = today
            self.account.option_call_trades_today = 0
            self.account.option_put_trades_today = 0
            self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
            ot_logger.debug(f"SYNC ({self.username}): Saved DB updates for new day")
            keys_to_delete = [self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key]
            redis_client.delete(*keys_to_delete)
            ot_logger.debug(f"SYNC ({self.username}): Deleted Redis keys: {keys_to_delete}")
            redis_client.set(self.daily_pnl_key, 0, ex=86400)
            ot_logger.debug(f"SYNC ({self.username}): Set daily_pnl_key to 0")
        else:
            today_start = IST.localize(datetime.combine(today, dt_time.min))
            ot_logger.debug(f"SYNC ({self.username}): Today start: {today_start}")
            closed_trades = AlgoTrade.objects.filter(
                account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
            )
            closed_pnl = sum(t.pnl for t in closed_trades if t.pnl is not None)
            ot_logger.debug(f"SYNC ({self.username}): Queried closed trades count: {closed_trades.count()}, total PNL: {closed_pnl}")
            redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
            ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

        pipe = redis_client.pipeline()
        today_str = today.isoformat()
        pipe.set(f"option_trade_count:{self.account.id}:{today_str}:CE", self.account.option_call_trades_today)
        pipe.set(f"option_trade_count:{self.account.id}:{today_str}:PE", self.account.option_put_trades_today)
        pipe.setnx(self.wallet_key, self.account.option_wallet)
        pipe.expire(self.wallet_key, 86400)
        pipe.execute()
        ot_logger.debug(f"SYNC ({self.username}): Executed pipeline for trade counts and wallet")

    def load_open_trades(self):
        """ Loads all open/pending trades from DB into the in-memory cache on startup. """
        ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Querying DB for open/pending trades")
        open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
        ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Queried trades count: {open_trades.count()}")
        self.open_trades_cache = {}
        for trade in open_trades:
            ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}, symbol: {trade.symbol}")
            if trade.status == 'OPEN' and not trade.high_water_mark:
                trade.high_water_mark = trade.entry_price
                ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Set high_water_mark to entry_price: {trade.high_water_mark}")
            self.open_trades_cache[trade.id] = trade
        
        open_trades_list = list(self.open_trades_cache.values())
        for trade in open_trades_list:
            if trade.status == 'OPEN':
                redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Added to monitored symbols: {trade.symbol}")
                self._subscribe_open_trade_token(trade.symbol)
        ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

    def _find_best_option_contract(self, stock_data, option_type):
        """ Selects the best option contract (CE/PE) for the underlying. """
        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Input stock_data: {stock_data}, option_type: {option_type}")
        underlying_symbol = stock_data['symbol']
        ltp = stock_data['ltp']
        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Underlying: {underlying_symbol}, LTP: {ltp}")
        contracts = self.nfo_instruments.get(underlying_symbol, [])
        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Available contracts for underlying: {len(contracts)}")
        contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Filtered contracts (type={option_type}): {len(contracts)}")
        if not contracts: 
            ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No contracts found, returning None")
            return None, None

        today = datetime.now(IST).date()
        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Today: {today}")
        all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))
        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): All unique expiries: {all_expiries}")

        selected_expiry = None
        for expiry in all_expiries:
            ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Checking expiry: {expiry}")
            if expiry >= today:
                contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
                ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts at expiry: {len(contracts_at_expiry)}")
                if contracts_at_expiry:
                    days_to_expiry = (expiry - today).days
                    ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Days to expiry: {days_to_expiry}")
                    if expiry == today and days_to_expiry <= DAYS_FOR_EXPIRY_ROLLOVER:
                        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Skipping due to rollover days")
                        continue
                    selected_expiry = expiry
                    ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected expiry: {selected_expiry}")
                    break
        
        if not selected_expiry: 
            ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No valid expiry selected, returning None")
            return None, None
        
        selected_expiry_str = selected_expiry.isoformat()
        contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts for selected expiry: {len(contracts_for_expiry)}")
        
        strike_step = get_strike_step(ltp)
        strike_pct = self.account.option_strike_percentage / 100.0
        target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
        target_strike = round(target_price / strike_step) * strike_step
        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Strike step: {strike_step}, pct: {strike_pct}, target_price: {target_price}, target_strike: {target_strike}")
        
        best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
        ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Best match strike diff: {abs(best_match.get('strike', float('inf')) - target_strike) if best_match else 'None'}")
        if best_match:
            lot_size = best_match.get('lot_size') or 1
            tradingsymbol = best_match.get('tradingsymbol')
            ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected tradingsymbol: {tradingsymbol}, lot_size: {lot_size}")
            return tradingsymbol, int(lot_size)
        else:
            ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No best match, returning None")
            return None, None

    def _get_initial_entry_price(self, option_symbol):
        """ Calculates the initial limit price for entry: LTP + 0.10. """
        ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
        
        live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        
        # FIX: Pass correct arguments for API fallback (self.account, map, and data)
        ltp = get_option_ltp(
            self.account, 
            option_symbol, 
            self.nfo_lookup_map, 
            live_nfo_ohlc_data
        )
        
        ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): LTP from get_option_ltp: {ltp}")
        
        if ltp <= 0:
            # Fallback to Best Ask Price from Depth if LTP is still zero after cache/API check
            market_depth = live_nfo_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
            ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")
            best_ask_price = market_depth[0]['price'] if market_depth and market_depth[0].get('price') else 0
            ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Best ask price: {best_ask_price}")
            
            if best_ask_price > 0:
                # Use Best Ask + Buffer if LTP is unavailable
                price = best_ask_price + INITIAL_ENTRY_BUFFER
            else:
                error_msg = f"Cannot determine initial entry price for {option_symbol}. LTP and depth are zero/missing."
                ot_logger.error(f"GET_INITIAL_ENTRY_PRICE ({self.username}): {error_msg}")
                raise ValueError(error_msg)
        else:
            # Use LTP + Buffer if LTP is found
            price = ltp + INITIAL_ENTRY_BUFFER
            ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Price = LTP + buffer: {price}")
            
        limit_price = round_to_tick(price)
        ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Rounded to tick: {limit_price}")
        return limit_price


    def _get_padded_entry_price(self, option_symbol):
        """ Calculates padded limit price for entry chases (Best Ask + 5% padding). """
        ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
        ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")
        if not market_depth or not market_depth[0].get('price'):
            error_msg = f"Illiquid contract on entry chase: {option_symbol}"
            ot_logger.error(f"GET_PADDED_ENTRY_PRICE ({self.username}): {error_msg}")
            raise ValueError(error_msg)
        
        best_ask_price = market_depth[0]['price']
        padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
        limit_price = round_to_tick(padded_price)
        ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Best ask: {best_ask_price}, padded: {padded_price}, rounded: {limit_price}")
        return limit_price

    def _calculate_order_details(self, option_symbol, lot_size):
        """ Calculates required capital based on market price. """
        ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Input option_symbol: {option_symbol}, lot_size: {lot_size}")
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
        ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Market depth sell: {market_depth}")

        if market_depth and market_depth[0].get('price'):
            best_price = market_depth[0]['price']
            ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Best price from depth: {best_price}")
        else:
            # FIX: Pass correct arguments for API fallback
            ltp = get_option_ltp(
                self.account,
                option_symbol,
                self.nfo_lookup_map,
                live_ohlc_data
            )
            ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): LTP from get_option_ltp: {ltp}")
            if ltp <= 0:
                error_msg = f"Illiquid contract (no depth or LTP): {option_symbol}"
                ot_logger.error(f"CALCULATE_ORDER_DETAILS ({self.username}): {error_msg}")
                raise ValueError(error_msg)
            best_price = ltp
        
        required_capital = best_price * lot_size * self.account.option_lots
        ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Required capital: {best_price} * {lot_size} * {self.account.option_lots} = {required_capital}")
        return best_price, required_capital

    def _has_sufficient_capital(self, required_capital, symbol):
        """ Checks if available wallet balance meets required capital. """
        ot_logger.debug(f"HAS_SUFFICIENT_CAPITAL ({self.username}): Input required_capital: {required_capital}, symbol: {symbol}")
        wallet_val = float(redis_client.get(self.wallet_key) or 0)
        has_capital = wallet_val >= required_capital
        ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
        return has_capital

    def _reserve_trade_slot(self, option_type, underlying_symbol):
        """ Atomically reserves a trade slot using Lua script in Redis. """
        ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Input option_type: {option_type}, underlying_symbol: {underlying_symbol}")
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        today_str = datetime.now(IST).date().isoformat()
        count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
        max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): res_key: {res_key}, count_key: {count_key}, max_trades: {max_trades}")
        
        lua_script = """
        local count = tonumber(redis.call('GET', KEYS[1]) or 0)
        local res_count = redis.call('SCARD', KEYS[2])
        if (count + res_count) < tonumber(ARGV[1]) then
            redis.call('SADD', KEYS[2], ARGV[2])
            redis.call('EXPIRE', KEYS[2], 300)
            return 1
        end; return 0
        """
        reservation_id = uuid.uuid4().hex
        ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Generated reservation_id: {reservation_id}")
        result = bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id))
        ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Lua eval result: {result}")
        if result:
            return reservation_id
        else:
            return None

    def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
        """ Commits a reservation by removing from pending set and incrementing committed count. """
        ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        today_str = datetime.now(IST).date().isoformat()
        count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
        ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): res_key: {res_key}, count_key: {count_key}")
        
        lua_script = """
        if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
            redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
        end; return 0
        """
        result = bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id))
        ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Lua eval result: {result}")
        if result:
            ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

    def _release_reservation(self, reservation_id, option_type, underlying_symbol):
        """ Releases a pending reservation on failure. """
        ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        removed = redis_client.srem(res_key, reservation_id)
        ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): SREM result: {removed}")
        if removed:
            ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

    def _safe_decr_trade_count(self, option_type):
        """ Safely decrements Redis trade count only if >0. """
        ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Input option_type: {option_type}")
        today_str = datetime.now(IST).date().isoformat()
        key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
        ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Key: {key}")
        lua_result = redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)
        ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Lua result: {lua_result}")

    @transaction.atomic
    def _update_account_trade_count(self, option_type, increment):
        """ Updates DB trade counts atomically with select_for_update. """
        ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Input option_type: {option_type}, increment: {increment}")
        try:
            acc = Account.objects.select_for_update().get(id=self.account.id)
            ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Fetched account, current CE: {acc.option_call_trades_today}, PE: {acc.option_put_trades_today}")
            if option_type == 'CE':
                acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
                ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New CE count: {acc.option_call_trades_today}")
            else:
                acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
                ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New PE count: {acc.option_put_trades_today}")
            acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
            self.account = acc
            ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Saved updates")
        except Exception as e:
            ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")

    def exit_trade(self, trade, reason="", exit_order_type=None):
        """ Places an exit order (STRICTLY LIMIT) for a trade. *** NO MARKET ORDERS *** """
        ot_logger.debug(f"EXIT_TRADE ({self.username}): Input trade ID: {trade.id}, reason: {reason}, exit_order_type: {exit_order_type}")
        lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
        if not self._acquire_symbol_lock(trade.id, 'exit'):
            ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
            return

        try:
            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            ot_logger.debug(f"EXIT_TRADE ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                ot_logger.debug(f"EXIT_TRADE ({self.username}): Fetched trade status: {trade_to_update.status}")
                if trade_to_update.status != 'OPEN':
                    ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
                    return
                
                # Use Padded Limit Order for all exits (SL, Target, Auto Square-off)
                is_profit_taking = ("Target" in reason)
                ot_logger.debug(f"EXIT_TRADE ({self.username}): Is profit taking: {is_profit_taking}")
                exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
                ot_logger.debug(f"EXIT_TRADE ({self.username}): Calculated exit price: {exit_price}")
                
                order_id = self._rate_limited_place_order(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
                )
                ot_logger.debug(f"EXIT_TRADE ({self.username}): Placed exit order ID: {order_id}")

                trade_to_update.status = 'PENDING_EXIT'
                trade_to_update.exit_order_id = order_id
                trade_to_update.exit_chase_count = 1 # Start chase count
                trade_to_update.save()
                ot_logger.debug(f"EXIT_TRADE ({self.username}): Updated DB status to PENDING_EXIT, chase count: 1")
                
                redis_client.sadd(self.exiting_trades_key, trade.id)
                ot_logger.debug(f"EXIT_TRADE ({self.username}): Added to exiting_trades_key")
                ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED (LIMIT) for {trade.symbol} ({reason}), Order ID: {order_id}")
            
            fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_to_update.id,), daemon=True)
            fallback_thread.start()
            ot_logger.debug(f"EXIT_TRADE ({self.username}): Started fallback poll thread")
        except AlgoTrade.DoesNotExist:
            ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
            self.open_trades_cache.pop(trade.id, None)
        except Exception as e:
            ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
            redis_client.srem(self.exiting_trades_key, trade.id)
            ot_logger.debug(f"EXIT_TRADE ({self.username}): Removed from exiting_trades_key on error")
        finally:
            self._release_symbol_lock(trade.id, 'exit')
            ot_logger.debug(f"EXIT_TRADE ({self.username}): Released exit lock")

    def monitor_and_manage_trades(self, live_quotes):
        """ Monitors all open trades for exit conditions. """
        ot_logger.debug(f"MONITOR_TRADES ({self.username}): Input live_quotes keys: {list(live_quotes.keys()) if live_quotes else []}")
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        ot_logger.debug(f"MONITOR_TRADES ({self.username}): Open trades count: {len(open_trades)}")
        if not open_trades: 
            ot_logger.debug(f"MONITOR_TRADES ({self.username}): No open trades, returning")
            return

        for trade in open_trades:
            ltp_data = live_quotes.get(trade.symbol)
            ot_logger.debug(f"MONITOR_TRADES ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
            if ltp_data and ltp_data['ltp'] > 0:
                self.check_exit_conditions(trade, ltp_data)
        
        self._batch_update_watermarks()

    def check_exit_conditions(self, trade, ltp_data):
        """ Evaluates exit conditions (Target, SL, Trailing SL). """
        ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Input trade ID: {trade.id}, ltp_data: {ltp_data}")
        ltp = ltp_data.get('ltp', trade.entry_price)
        ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP: {ltp}")
        if ltp <= 0: 
            ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP <= 0, returning")
            return

        exit_triggered = False
        reason = ""

        if trade.transaction_type == 'BUY':
            trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
            ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated high_water_mark: {trade.high_water_mark}")
            target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
            stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
            trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
            ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): BUY - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")
            
            if ltp >= target_price: 
                exit_triggered = True; reason = "Target Hit"
                ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            elif ltp <= stop_loss_price: 
                exit_triggered = True; reason = "Stop Loss Hit"
                ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark: 
                exit_triggered = True; reason = "Trailing SL Hit"
                ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
        
        else:  # SELL
            trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
            ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated low_water_mark: {trade.low_water_mark}")
            target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
            stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
            trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)
            ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): SELL - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")

            if ltp <= target_price: 
                exit_triggered = True; reason = "Target Hit"
                ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            elif ltp >= stop_loss_price: 
                exit_triggered = True; reason = "Stop Loss Hit"
                ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark: 
                exit_triggered = True; reason = "Trailing SL Hit"
                ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
        if exit_triggered:
            ot_logger.info(f"CHECK_EXIT_CONDITIONS ({self.username}): Exit triggered for {trade.symbol}: {reason}, LTP: {ltp}")
            self.exit_trade(trade, reason)

    def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
        """ Scans for new BUY (CE) or SELL (PE) signals. """
        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, circuit_limits keys: {list(circuit_limits.keys())}")
        fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): FNO stocks count: {len(fno_stocks)}")
        traded_today = self._get_redis_set(self.traded_symbols_key)
        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Traded today: {traded_today}")
        now_time = datetime.now(IST).time()
        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Now time: {now_time}")

        today_str = datetime.now(IST).date().isoformat()
        call_count_key = f"option_trade_count:{self.account.id}:{today_str}:CE"
        put_count_key = f"option_trade_count:{self.account.id}:{today_str}:PE"
        
        call_trades_today = int(redis_client.get(call_count_key) or 0)
        put_trades_today = int(redis_client.get(put_count_key) or 0)
        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE trades today: {call_trades_today}, PE: {put_trades_today}")

        total_trades = call_trades_today + put_trades_today
        max_total = self.account.option_max_total_trades
        if total_trades >= max_total:
            ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached ({total_trades}/{max_total}). No new trades will be placed.")
            return

        LONG_PCT_THRESHOLD = 0.002
        SHORT_PCT_THRESHOLD = -0.002
        OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008
        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Thresholds - LONG: {LONG_PCT_THRESHOLD}, SHORT: {SHORT_PCT_THRESHOLD}, DIFF: {OPEN_LOW_HIGH_MAX_DIFF_PCT}")

        # Handle CE (BUY) signals
        call_start_time = self.account.option_call_start_time
        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE start time: {call_start_time}")
        if now_time >= call_start_time and call_trades_today < self.account.option_max_call_trades:
            gainers = self._get_redis_json('fno_gainers', [])
            ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Gainers count: {len(gainers)}")
            call_candidates = self._filter_candidates(gainers, 'CE')
            ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered CE candidates: {len(call_candidates)}")
            for stock in call_candidates:
                symbol = stock.get('symbol')
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing CE candidate symbol: {symbol}")
                if not symbol or symbol not in fno_stocks or symbol in traded_today: 
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
                    continue
                data = live_ohlc_data.get(symbol)
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
                required_keys = ['open', 'low', 'high', 'ltp','volume']
                if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys): 
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
                    continue
                
                open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

                pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
                if open_price > 0 and pct_change < LONG_PCT_THRESHOLD: 
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} < threshold {LONG_PCT_THRESHOLD}, continue")
                    continue
                open_low_diff = (open_price - low) / open_price if open_price > 0 else 0
                open_low_diff_ok = open_low_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-low diff pct: {open_low_diff}, OK: {open_low_diff_ok}")

                condition1 = open_price == low or open_low_diff_ok
                condition2 = ltp >= high
                condition3 = volume > 4000
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==low or diff OK: {condition1}, ltp>=high: {condition2}, vol>4000: {condition3}")
                if condition1 and condition2 and condition3:
                    limits = circuit_limits.get(symbol, {})
                    upper_limit = limits.get('upper', float('inf'))
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Upper limit for {symbol}: {upper_limit}")
                    if ltp >= upper_limit: 
                        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} >= upper limit {upper_limit}, continue")
                        continue
                    data['symbol'] = symbol
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating CE trade")
                    self.initiate_trade(data, 'CE')

        # Handle PE (SELL) signals
        put_start_time = self.account.option_put_start_time
        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): PE start time: {put_start_time}")
        if now_time >= put_start_time and put_trades_today < self.account.option_max_put_trades:
            losers = self._get_redis_json('fno_losers', [])
            ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Losers count: {len(losers)}")
            put_candidates = self._filter_candidates(losers, 'PE')
            ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered PE candidates: {len(put_candidates)}")
            for stock in put_candidates:
                symbol = stock.get('symbol')
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing PE candidate symbol: {symbol}")
                if not symbol or symbol not in fno_stocks or symbol in traded_today: 
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
                    continue
                data = live_ohlc_data.get(symbol)
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
                required_keys = ['open', 'high', 'low', 'ltp', 'volume']
                if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys): 
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
                    continue
                
                open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

                pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
                if open_price > 0 and pct_change > SHORT_PCT_THRESHOLD: 
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} > threshold {SHORT_PCT_THRESHOLD}, continue")
                    continue
                open_high_diff = (high - open_price) / open_price if open_price > 0 else 0
                open_high_diff_ok = open_high_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-high diff pct: {open_high_diff}, OK: {open_high_diff_ok}")

                # if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 3000:
                condition1 = open_price == high or open_high_diff_ok
                condition2 = volume > 3000
                condition3 = ltp > 300
                ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==high or diff OK: {condition1}, vol>3000: {condition2}, ltp>300: {condition3}")
                if condition1 and condition2 and condition3:
                    limits = circuit_limits.get(symbol, {})
                    lower_limit = limits.get('lower', float('-inf'))
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Lower limit for {symbol}: {lower_limit}")
                    if ltp <= lower_limit: 
                        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} <= lower limit {lower_limit}, continue")
                        continue
                    data['symbol'] = symbol
                    ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating PE trade")
                    self.initiate_trade(data, 'PE')

    def initiate_trade(self, stock_data, option_type):
        """ Full trade initiation flow with initial (LTP + 0.10) LIMIT order. """
        underlying_symbol = stock_data['symbol']
        ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

        if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
            ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
            return

        reservation_id = None
        trade = None
        today_str = datetime.now(IST).date().isoformat()
        monitored_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
        add_result = redis_client.sadd(monitored_key, underlying_symbol)
        ot_logger.debug(f"INITIATE_TRADE ({self.username}): Added to monitored symbols, result: {add_result}")
        if not add_result:
            self._release_symbol_lock(underlying_symbol, 'entry'); 
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Already monitored, releasing lock and returning")
            return

        try:
            reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Reserved slot ID: {reservation_id}")
            if not reservation_id: 
                raise ValueError("Failed to reserve trade slot.")

            option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Found option_symbol: {option_symbol}, lot_size: {lot_size}")
            if not option_symbol: 
                raise ValueError("Could not find a suitable option contract.")

            quantity = lot_size * self.account.option_lots
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Quantity: {lot_size} * {self.account.option_lots} = {quantity}")
            if not self._check_liquidity(option_symbol, quantity): 
                raise ValueError("Liquidity check failed.")

            max_lot_limit = self.account.option_max_lot_size_limit
            if max_lot_limit > 0 and lot_size > max_lot_limit:
                ot_logger.warning(f"INITIATE_TRADE ({self.username}): Lot size ({lot_size}) exceeds user limit ({max_lot_limit}).")
                return

            limit_price = self._get_initial_entry_price(option_symbol) # LTP + 0.10
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Initial limit price: {limit_price}")
            required_capital = limit_price * quantity 
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Required capital: {limit_price} * {quantity} = {required_capital}")
            if not self._has_sufficient_capital(required_capital, option_symbol): 
                raise ValueError("Insufficient capital.")

            # Create trade record in DB (setting initial chase count to 0)
            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account, symbol=option_symbol, transaction_type='BUY',
                    trade_type='OPTION', quantity=quantity, entry_price=limit_price,
                    status='PENDING_ENTRY', entry_time=timezone.now(),
                    entry_chase_count=0, exit_chase_count=0
                )
                ot_logger.debug(f"INITIATE_TRADE ({self.username}): Created DB trade ID: {trade.id}")
                self._update_account_trade_count(option_type, 1)

            # Place the actual order - LIMIT only
            order_params = {
                 'variety': self.kite.VARIETY_REGULAR,
                'exchange': self.kite.EXCHANGE_NFO, 'tradingsymbol': option_symbol, 
                'transaction_type': self.kite.TRANSACTION_TYPE_BUY, 'quantity': quantity, 
                'product': self.kite.PRODUCT_MIS, 'order_type': self.kite.ORDER_TYPE_LIMIT, 'price': limit_price
            }
            order_id = self._rate_limited_place_order(**order_params)
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Placed order ID: {order_id}")

            # Update trade with order ID and set chase count to 1 (first attempt)
            with transaction.atomic():
                trade.entry_order_id = order_id
                trade.entry_chase_count = 1 
                trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
                ot_logger.debug(f"INITIATE_TRADE ({self.username}): Updated DB with order ID and chase count 1")

            self._commit_reservation(reservation_id, option_type, underlying_symbol)
            reservation_id = None
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Committed reservation")

            redis_client.sadd(self.traded_symbols_key, underlying_symbol)
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Added to traded symbols")
            ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Initial Limit (LTP+0.10) placed.")

            # Fallback 1s poll
            time.sleep(1)
            try:
                order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
                last_order = order_history[-1] if order_history else None
                ot_logger.debug(f"INITIATE_TRADE ({self.username}): Order history last status: {last_order.get('status') if last_order else None}")
                if last_order and last_order.get('status') == 'COMPLETE':
                    self._reconcile_entry_from_event(trade.id, last_order)
                elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
                    self._chase_stuck_entry(trade, last_order)
            except Exception as poll_e:
                ot_logger.warning(f"INITIATE_TRADE ({self.username}): Fallback poll failed: {poll_e}")

        except (ValueError, OrderException, GeneralException) as e:
            trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
            ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
            if trade and trade.id:
                trade.status = 'FAILED'
                trade.save()
                ot_logger.debug(f"INITIATE_TRADE ({self.username}): Set trade status to FAILED")
            self._update_account_trade_count(option_type, -1)
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Decremented trade count")
        finally:
            if reservation_id: 
                self._release_reservation(reservation_id, option_type, underlying_symbol)
                ot_logger.debug(f"INITIATE_TRADE ({self.username}): Released reservation")
            redis_client.srem(monitored_key, underlying_symbol)
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Removed from monitored")
            self._release_symbol_lock(underlying_symbol, 'entry')
            ot_logger.debug(f"INITIATE_TRADE ({self.username}): Released entry lock")

    def _check_liquidity(self, symbol, quantity_needed):
        """ Pre-trade liquidity check. """
        ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Input symbol: {symbol}, quantity_needed: {quantity_needed}")
        try:
            live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
            depth = live_ohlc_data.get(symbol, {}).get('depth', {})
            ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Depth for {symbol}: {depth}")

            bids = depth.get('buy', []); asks = depth.get('sell', [])
            ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Bids count: {len(bids)}, Asks count: {len(asks)}")
            if not bids or not asks:
                ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
                ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): No bids/asks, LTP fallback: {ltp}")
                result = ltp > 0
                ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Result from LTP check: {result}")
                return result

            best_bid = bids[0]['price']; best_ask = asks[0]['price']
            spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')
            ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Best bid: {best_bid}, ask: {best_ask}, spread: {spread}")

            if spread > 0.05: 
                ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Spread {spread} > 0.05, returning False")
                return False

            total_ask_quantity = sum(item['quantity'] for item in asks[:5])
            ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Total ask qty (top 5): {total_ask_quantity}")
            if total_ask_quantity < quantity_needed: 
                ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Ask qty {total_ask_quantity} < needed {quantity_needed}, returning False")
                return False

            ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): All checks passed, returning True")
            return True
        except Exception as e:
            ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
            return False

    def _get_exit_limit_price(self, symbol, is_profit_taking):
        """ Calculates padded limit price for exit orders (buy-side depth). """
        ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Input symbol: {symbol}, is_profit_taking: {is_profit_taking}")
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')
        ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Buy depth: {market_depth}")

        if not market_depth or not market_depth[0].get('price'):
            error_msg = f"Illiquid contract on exit: {symbol}"
            ot_logger.error(f"GET_EXIT_LIMIT_PRICE ({self.username}): {error_msg}")
            raise ValueError(error_msg)

        best_bid_price = market_depth[0]['price']
        ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Best bid: {best_bid_price}")

        if is_profit_taking:
            # More aggressive reduction to ensure fill
            padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
            ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Profit taking padded: {padded_price} (padding {ORDER_PADDING_PCT})")
        else:
            # Slightly less aggressive reduction on stop loss (still padded)
            padded_price = best_bid_price * (1 - (ORDER_PADDING_PCT / 2)) 
            ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): SL padded: {padded_price} (padding {ORDER_PADDING_PCT / 2})")

        price = round_to_tick(padded_price)
        ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Rounded price: {price}")
        return price

    def _batch_update_watermarks(self):
        """ Batches DB updates for high/low watermarks every 5 seconds. """
        current_time = time.time()
        time_since_update = current_time - self.last_watermark_update_time
        ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Time since last: {time_since_update}s")
        if time_since_update > 5:
            trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
            ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Trades to update: {len(trades_to_update)}")
            if trades_to_update:
                try:
                    updated_count = AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
                    ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Bulk update affected rows: {updated_count}")
                    self.last_watermark_update_time = current_time
                except Exception as e:
                    ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

    def _get_redis_json(self, key, default=None):
        """ Safely retrieves and parses JSON from Redis. """
        ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Key: {key}, default: {default}")
        try:
            raw = redis_client.get(key)
            ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Raw value type: {type(raw)}, value: {raw}")
            result = json.loads(raw) if raw else default
            ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Parsed result type: {type(result)}")
            return result
        except (redis.RedisError, json.JSONDecodeError, TypeError) as e:
            ot_logger.warning(f"GET_REDIS_JSON ({self.username}): Error for key {key}: {e}, returning default")
            return default

    def _get_redis_set(self, key):
        """ Retrieves a Redis set, decoding bytes. """
        ot_logger.debug(f"GET_REDIS_SET ({self.username}): Key: {key}")
        try:
            raw_set = redis_client.smembers(key) or set()
            ot_logger.debug(f"GET_REDIS_SET ({self.username}): Raw set size: {len(raw_set)}")
            result = {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
            ot_logger.debug(f"GET_REDIS_SET ({self.username}): Decoded set: {result}")
            return result
        except redis.RedisError as e:
            ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
            return set()

    def _filter_candidates(self, candidates, option_type):
        """
        Filters signal candidates by sector (if enabled) and change threshold.
        Prioritizes top sectors for better signal quality.
        """
        ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Input candidates count: {len(candidates)}, option_type: {option_type}")
        if not candidates:
            ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): No candidates, returning empty list")
            return []
        ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

        if self.account.option_use_sector_filter:
            key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
            sectors = self._get_redis_json(key, [])
            allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
            ot_logger.debug(f"FILTER ({self.username}): Sector filter enabled, key: {key}, allowed sectors count: {len(allowed_sectors)}")
            original_count = len(candidates)
            candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
            ot_logger.debug(
                f"FILTER ({self.username}): After sector filter ({allowed_sectors}), "
                f"{len(candidates)} of {original_count} remain."
            )

        if option_type == 'CE':
            threshold = self.account.option_gainer_change_threshold
            original_count = len(candidates)
            candidates = [c for c in candidates if 'change' in c and c['change'] < threshold]
            ot_logger.info(
                f"FILTER ({self.username}): After CE change % filter (<{threshold}%), "
                f"{len(candidates)} of {original_count} remain."
            )
        else:
            threshold = self.account.option_loser_change_threshold
            original_count = len(candidates)
            candidates = [c for c in candidates if 'change' in c and c['change'] > threshold]
            ot_logger.info(
                f"FILTER ({self.username}): After PE change % filter (>{threshold}%), "
                f"{len(candidates)} of {original_count} remain."
            )

        ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Final filtered count: {len(candidates)}")
        return candidates


# Utility function used by _subscribe_open_trade_token
def safe_int(x, default=None):
    """
    Safely converts input to an integer, handling strings/floats with fallbacks.
    Used for token conversion to ensure WebSocket compatibility.
    """
    ot_logger.debug(f"SAFE_INT: Input x: {x}, default: {default}")
    try:
        result = int(x)
        ot_logger.debug(f"SAFE_INT: Direct int conversion successful: {result}")
        return result
    except Exception as e1:
        ot_logger.debug(f"SAFE_INT: Direct int failed: {e1}, trying float")
        try:
            result = int(float(x))
            ot_logger.debug(f"SAFE_INT: Float to int successful: {result}")
            return result
        except Exception as e2:
            ot_logger.debug(f"SAFE_INT: Float to int failed: {e2}, returning default {default}")
            return default