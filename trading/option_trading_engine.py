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

# from .models import Account, AlgoTrade
# from .utils import (
#     is_market_open, get_kite, get_strike_step, send_telegram_message,
#     round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
# )

# ot_logger = logging.getLogger(__name__)
# redis_client = get_redis_connection()
# # --- Timezone ---
# IST = pytz.timezone('Asia/Kolkata')

# # --- Constants ---
# MAX_CHASES = 25 # The number of times to chase an unfilled order
# DAYS_FOR_EXPIRY_ROLLOVER = 3
# AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# ORDER_PADDING_PCT = 0.05 # 5% padding for aggressive limit orders
# # FIX: Decreased lock timeout for greater concurrency
# LOCK_TIMEOUT_SECONDS = 10
# API_RECONCILIATION_INTERVAL_MINUTES = 5

# def json_date_converter(o):
#     """Converts date objects to ISO 8601 string format for JSON serialization."""
#     if isinstance(o, date):
#         return o.isoformat()
#     raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


# def cache_nfo_instruments_for_day():
#     """Fetches all NFO instruments and caches them in Redis for fast access by trading clients."""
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
#     Refactored for stability with atomic transactions and an aggressive order chaser.
#     """
#     def __init__(self, account):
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
#         self.last_api_reconciliation_time = time.time()
#         self.api_reconciliation_interval_minutes = API_RECONCILIATION_INTERVAL_MINUTES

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
        
#         self.redis_pubsub = redis_client.pubsub()
#         self.order_update_channel = f"order_updates:{self.account.id}"
#         self.websocket_pubsub_channel = 'subscribe_tokens' # Channel used by FnoTickerManager for dynamic tokens

#         try:
#             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
#             if not redis_client:
#                 raise ConnectionError("Redis client unavailable.")
#             ot_logger.info(f"OPTIONS_INIT ({self.username}): Redis connection successful.")

#             if not all([
#                 self.account.option_wallet and self.account.option_wallet > 0,
#                 self.account.option_lots and self.account.option_lots > 0,
#                 self.account.option_max_total_trades and self.account.option_max_total_trades > 0
#             ]):
#                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
#             ot_logger.info(f"OPTIONS_INIT ({self.username}): Account configuration validated.")

#             if not self._load_nfo_instruments_from_cache():
#                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
            
#             self._sync_option_trade_and_pnl_from_db()
#             self.load_open_trades()
            
#             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

#         except Exception as e:
#             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
#             self.is_running = False

#     def _load_nfo_instruments_from_cache(self):
#         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
#         try:
#             nfo_cache_raw = redis_client.get('nfo_instrument_cache')
#             if nfo_cache_raw:
#                 if isinstance(nfo_cache_raw, bytes):
#                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
#                 self.nfo_instruments = json.loads(nfo_cache_raw)

#                 self.nfo_lookup_map = {}
#                 for underlying, contracts in self.nfo_instruments.items():
#                     for inst in contracts:
#                         tradingsymbol = inst.get('tradingsymbol')
#                         if tradingsymbol:
#                             # Store entire instrument dict, ensuring token is present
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
#         except Exception as e:
#             ot_logger.exception(f"NFO_LOAD ({self.username}): An unexpected error occurred while loading NFO instruments: {e}")
#             return False

#     def _subscribe_open_trade_token(self, symbol):
#         """
#         NEW: Publishes the token of a newly opened trade to the FnoTickerManager,
#         ensuring it is permanently subscribed and monitored.
#         """
#         inst = self.nfo_lookup_map.get(symbol)
#         token = None
#         if inst:
#             # Use safe_int to ensure token is proper integer type for WebSocket subscription
#             token = safe_int(inst.get('instrument_token') or inst.get('token'))

#         if token:
#             try:
#                 # The data must be a JSON array of tokens (as expected by FnoTickerManager)
#                 redis_client.publish(self.websocket_pubsub_channel, json.dumps([token]))
#                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
#             except Exception as e:
#                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
#         else:
#             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}. Cannot ensure monitoring.")

#     def _listen_for_order_updates(self):
#         """
#         Runs in a separate thread, listening to Redis Pub/Sub for real-time
#         order updates and triggering instant reconciliation. This is the main event-driven pipeline.
#         """
#         try:
#             self.redis_pubsub.subscribe(self.order_update_channel)
#             ot_logger.info(f"PUBSUB ({self.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            
#             for message in self.redis_pubsub.listen():
#                 if message['type'] == 'message':
#                     order_data = json.loads(message['data'])
#                     order_id = order_data.get('order_id')
#                     order_status = order_data.get('status')
                    
#                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

#                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    
#                     if trade_to_reconcile:
#                         with self.lock:
#                             if trade_to_reconcile.status == 'PENDING_ENTRY' and order_status == 'COMPLETE':
#                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
#                             elif trade_to_reconcile.status == 'PENDING_EXIT' and order_status == 'COMPLETE':
#                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)
#         except Exception as e:
#             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

#     # FIX: Lock functions now take a lock_type to create distinct keys
#     def _acquire_symbol_lock(self, symbol, lock_type):
#         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
#         return redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)

#     def _release_symbol_lock(self, symbol, lock_type):
#         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
#         redis_client.delete(lock_key)

#     @transaction.atomic
#     def _reconcile_entry_from_event(self, trade_id, order_data):
#         # FIX: Acquire the entry lock
#         if not self._acquire_symbol_lock(trade_id, 'entry'):
#             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
#             return

#         trade = None
#         try:
#             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#             last_order_status = order_data.get('status')
            
#             if last_order_status == 'COMPLETE':
#                 filled_quantity = order_data.get('filled_quantity', 0)
#                 if filled_quantity > 0:
#                     trade.status = 'OPEN'
#                     trade.entry_price = order_data['average_price']
#                     if filled_quantity < trade.quantity:
#                         trade.quantity = filled_quantity
#                     trade.high_water_mark = trade.entry_price
#                     trade.low_water_mark = trade.entry_price
#                     trade.save()
#                     self.open_trades_cache[trade.id] = trade
#                     ot_logger.info(f"OPTIONS ({self.username}): Reconciled entry to OPEN for {trade.symbol} from event. Starting live monitoring.")
#                     # CRITICAL FIX: Ensure WebSocket subscribes to this new open trade's token
#                     self._subscribe_open_trade_token(trade.symbol) 
#                 else:
#                     self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')
#             elif last_order_status in ['REJECTED', 'CANCELLED']:
#                 self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')
#         except AlgoTrade.DoesNotExist:
#             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found in DB.")
#         except Exception as e:
#             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
#         finally:
#             # FIX: Release the entry lock
#             if trade:
#                 self._release_symbol_lock(trade.id, 'entry')

#     @transaction.atomic
#     def _reconcile_exit_from_event(self, trade_id, order_data):
#         # FIX: Acquire the exit lock
#         if not self._acquire_symbol_lock(trade_id, 'exit'):
#             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
#             return

#         trade = None
#         try:
#             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#             last_order_status = order_data.get('status')

#             if last_order_status == 'COMPLETE':
#                 trade.status = 'CLOSED'
#                 trade.exit_price = order_data['average_price']
#                 trade.exit_time = timezone.now()
#                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
#                 trade.pnl = pnl
#                 trade.save()
                
#                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                
#                 self.open_trades_cache.pop(trade.id, None)
#                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol} from event.")
#                 redis_client.srem(self.exiting_trades_key, trade.id)

#             elif last_order_status in ['REJECTED', 'CANCELLED']:
#                 trade.status = 'OPEN'
#                 trade.exit_order_id = None
#                 trade.save()
#                 self.open_trades_cache[trade.id] = trade
#                 ot_logger.warning(f"OPTIONS ({self.username}): Reconciled exit attempt for {trade.symbol} to OPEN from event.")
#                 redis_client.srem(self.exiting_trades_key, trade.id)
#         except AlgoTrade.DoesNotExist:
#             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found in DB.")
#         except Exception as e:
#             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
#         finally:
#             # FIX: Release the exit lock
#             if trade:
#                 self._release_symbol_lock(trade.id, 'exit')

#     def _handle_failed_placement(self, trade, option_type, reason=""):
#         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
#         try:
#             if trade and trade.id:
#                 trade.status = 'FAILED'
#                 trade.save()
#             self._update_account_trade_count(option_type, -1) 
#         except Exception as e:
#             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

#     def auto_square_off(self):
#         """Squares off all open positions for the day."""
#         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions.")
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
#                 self.exit_trade(trade, "Auto Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)

#     def check_for_expiry_day_exit(self, live_ohlc_data):
#         """
#         Checks if any open positions are for the current month's expiry and
#         auto-squares them off if today is the expiry day.
#         """
#         today = datetime.now(IST).date()
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
#                 # Find the corresponding instrument details from the cache
#                 contract_details = self.nfo_lookup_map.get(trade.symbol)
#                 if not contract_details:
#                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): No contract details found for {trade.symbol}. Skipping.")
#                     continue

#                 expiry_date_str = contract_details.get('expiry')
#                 if not expiry_date_str:
#                     continue

#                 try:
#                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
#                 except ValueError:
#                     ot_logger.error(f"EXPIRY_CHECK ({self.username}): Invalid expiry format for {trade.symbol}: {expiry_date_str}. Skipping.")
#                     continue
                
#                 if expiry_date == today:
#                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off.")
#                     self.exit_trade(trade, "Expiry Day Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)


#     def run(self):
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
#                     time.sleep(60)
#                     continue

#                 now_ist = datetime.now(IST)
#                 is_trading_day = now_ist.weekday() < 5
                
#                 if is_trading_day:
#                     if now_ist.time() >= AUTO_SQUARE_OFF_TIME:
#                         self.auto_square_off()

#                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
#                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#                     circuit_limits = self._get_redis_json('circuit_limits', {})
#                     if live_ohlc_data and live_nfo_ohlc_data:
#                         self.check_for_expiry_day_exit(live_ohlc_data)
#                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                        
#                     if now_ist.time() >= self.account.option_trading_start_time and now_ist.time() <= self.account.option_trading_end_time:
#                         if live_ohlc_data:
#                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

#                     self._periodic_api_reconcile()

#                 time.sleep(getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1))

#             except TokenException as e:
#                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
#                 self.is_running = False
#             except Exception as e:
#                 ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
#                 time.sleep(5)
        
#         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

#     @transaction.atomic
#     def _periodic_api_reconcile(self):
#         """
#         A low-frequency, API-based reconciliation check for stuck trades.
#         This is a failsafe and should not be relied upon for normal operation.
#         """
#         now = time.time()
#         if now - self.last_api_reconciliation_time < (60 * self.api_reconciliation_interval_minutes):
#             return

#         ot_logger.warning(f"OPTIONS ({self.username}): Running periodic API reconciliation for stuck trades...")
        
#         # Query the database directly to get the ground truth
#         stuck_trades_db = AlgoTrade.objects.filter(
#             account=self.account,
#             status__in=['PENDING_ENTRY', 'PENDING_EXIT'],
#             trade_type='OPTION'
#         )
        
#         if not stuck_trades_db.exists():
#             ot_logger.info(f"PERIODIC_RECONCILE ({self.username}): No stuck trades found in the database.")
#             self.last_api_reconciliation_time = now
#             return

#         for trade in stuck_trades_db:
#             # FIX: Use the specific entry/exit lock
#             lock_type = 'entry' if trade.status == 'PENDING_ENTRY' else 'exit'
#             if not self._acquire_symbol_lock(trade.id, lock_type):
#                 ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Could not acquire {lock_type} lock for trade {trade.id}. Skipping.")
#                 continue
            
#             try:
#                 # Use a small sleep to prevent overwhelming the API on multiple stuck trades
#                 time.sleep(1) 
                
#                 if trade.status == 'PENDING_ENTRY' and trade.entry_order_id:
#                     ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_ENTRY trade {trade.id} for {trade.symbol}. Reconciling via API.")
#                     order_history = self.kite.order_history(trade.entry_order_id)
#                     last_order = order_history[-1] if order_history else {}
#                     if last_order:
#                         self._reconcile_entry_from_event(trade.id, last_order)
#                     else:
#                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No order history found for entry order {trade.entry_order_id}. Marking as FAILED.")
#                         self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')

#                 elif trade.status == 'PENDING_EXIT' and trade.exit_order_id:
#                     ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_EXIT trade {trade.id} for {trade.symbol}. Reconciling via API.")
#                     order_history = self.kite.order_history(trade.exit_order_id)
#                     last_order = order_history[-1] if order_history else {}
#                     if last_order:
#                         self._reconcile_exit_from_event(trade.id, last_order)
#                     else:
#                         ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No order history found for exit order {trade.exit_order_id}. Re-attempting market exit.")
#                         self.exit_trade(trade, "Re-attempting stuck exit", self.kite.ORDER_TYPE_MARKET)

#             except Exception as e:
#                 ot_logger.error(f"PERIODIC_RECONCILE ({self.username}): Error during API reconciliation for trade {trade.id}: {e}")
#             finally:
#                 # FIX: Release the specific lock
#                 self._release_symbol_lock(trade.id, lock_type)

#         self.last_api_reconciliation_time = now

#     def refresh_settings_periodically(self):
#         if time.time() - self.last_settings_refresh > 60:
#             ot_logger.info(f"SETTINGS_REFRESH ({self.username}): Refreshing account settings from DB.")
#             self.account.refresh_from_db()
#             self.last_settings_refresh = time.time()

#     def _sync_option_trade_and_pnl_from_db(self):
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
#             ot_logger.info(f"SYNC ({self.username}): Same trading day. Calculating realized P&L from DB.")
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
#         ot_logger.info(f"SYNC ({self.username}): Redis state updated. CE Trades: {self.account.option_call_trades_today}, PE Trades: {self.account.option_put_trades_today}.")

#     def load_open_trades(self):
#         ot_logger.info(f"LOAD_TRADES ({self.username}): Loading open/pending trades from DB.")
#         # FIX: Also load trades in PENDING_ENTRY status on startup
#         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
#         self.open_trades_cache = {}
#         for trade in open_trades:
#             if trade.status == 'OPEN' and not trade.high_water_mark:
#                 trade.high_water_mark = trade.entry_price
#             self.open_trades_cache[trade.id] = trade
#         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

#     def _find_best_option_contract(self, stock_data, option_type):
#         underlying_symbol = stock_data['symbol']
#         ltp = stock_data['ltp']
#         ot_logger.debug(f"FIND_CONTRACT ({self.username}): For {underlying_symbol} at LTP {ltp}, type {option_type}.")
        
#         contracts = self.nfo_instruments.get(underlying_symbol, [])
        
#         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
        
#         if not contracts:
#             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} of type {option_type}.")
#             return None, None

#         today = datetime.now(IST).date()
        
#         selected_expiry = None
#         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))

#         for expiry in all_expiries:
#             if expiry >= today:
#                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
#                 if contracts_at_expiry:
#                     if expiry == today and (expiry - today).days <= DAYS_FOR_EXPIRY_ROLLOVER:
#                         ot_logger.info(f"FIND_CONTRACT ({self.username}): Today is expiry day ({expiry.isoformat()}). Skipping to next available contracts.")
#                         continue
#                     selected_expiry = expiry
#                     break
        
#         if not selected_expiry:
#             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No future expiries found for {underlying_symbol}.")
#             return None, None
        
#         selected_expiry_str = selected_expiry.isoformat()
#         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
#         strike_step = get_strike_step(ltp)
#         strike_pct = self.account.option_strike_percentage / 100.0
#         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
#         target_strike = round(target_price / strike_step) * strike_step
#         ot_logger.info(f"FIND_CONTRACT ({self.username}): Found nearest expiry: {selected_expiry}. Target price: {target_price:.2f}, Target strike: {target_strike:.2f}")
        
#         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
#         if best_match:
#             lot_size = best_match.get('lot_size') or 1
#             ot_logger.info(f"FIND_CONTRACT ({self.username}): Best match found: {best_match.get('tradingsymbol')} (strike {best_match.get('strike')}). Target strike {target_strike}. lot_size={lot_size}")
#             return best_match.get('tradingsymbol'), int(lot_size)
#         else:
#             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} on expiry {selected_expiry}.")
#             return None, None

#     def _calculate_order_details(self, option_symbol, lot_size):
#         """
#         NEW: Uses a padded limit order to ensure an aggressive entry.
#         """
#         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')

#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract: {option_symbol}")
        
#         best_ask_price = market_depth[0]['price']
#         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
#         limit_price = round_to_tick(padded_price)

#         required_capital = best_ask_price * lot_size * self.account.option_lots
#         ot_logger.debug(f"CALC_DETAILS ({self.username}): For {option_symbol}, Best Ask: {best_ask_price}, Padded Limit: {limit_price}, Capital: {required_capital}")
#         return limit_price, required_capital

#     def _has_sufficient_capital(self, required_capital, symbol):
#         wallet_val = float(redis_client.get(self.wallet_key) or 0)
#         has_capital = wallet_val >= required_capital
#         ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
#         if not has_capital:
#             ot_logger.warning(f"INSUFFICIENT_CAPITAL ({self.username}): For {symbol}.")
#         return has_capital

#     def _reserve_trade_slot(self, option_type, underlying_symbol):
#         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
#         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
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
#             ot_logger.info(f"RESERVE_SLOT ({self.username}): Reserved slot for {underlying_symbol} ({option_type}), ID: {reservation_id}")
#             return reservation_id
#         else:
#             ot_logger.warning(f"RESERVE_SLOT_FAILED ({self.username}): {option_type} trade limit reached, cannot reserve slot.")
#             return None

#     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
#         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
#         count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
        
#         lua_script = """
#         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
#             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
#         end; return 0
#         """
#         if bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id)):
#             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

#     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
#         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
#         if redis_client.srem(res_key, reservation_id):
#             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

#     def _safe_decr_trade_count(self, option_type):
#         key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
#         ot_logger.debug(f"DECR_COUNT ({self.username}): Atomically decrementing Redis count for {key}.")
#         redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

#     def _update_account_trade_count(self, option_type, increment):
#         ot_logger.info(f"UPDATE_DB_COUNT ({self.username}): Updating DB trade count for {option_type} by {increment}.")
#         try:
#             with transaction.atomic():
#                 acc = Account.objects.select_for_update().get(id=self.account.id)
#                 if option_type == 'CE':
#                     acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
#                 else:
#                     acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
#                 acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
#             self.account = acc
#         except Exception as e:
#             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")
            
#     # FIX: Re-implemented exit_trade to use a limit order by default.
#     def exit_trade(self, trade, reason="", exit_order_type=None):
#         """Places an exit order for a trade."""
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
                
#                 # Use a market order only if explicitly requested (e.g., for auto-square-off)
#                 if exit_order_type == self.kite.ORDER_TYPE_MARKET:
#                     order_id = self.place_order_with_retry(
#                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                         order_type=self.kite.ORDER_TYPE_MARKET
#                     )
#                 else:
#                     # Default to a padded limit order for safe exits
#                     exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=True)
#                     order_id = self.place_order_with_retry(
#                         variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                         tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                         quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                         order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
#                     )

#                 trade_to_update.status = 'PENDING_EXIT'
#                 trade_to_update.exit_order_id = order_id
#                 trade_to_update.save()
                
#                 redis_client.sadd(self.exiting_trades_key, trade.id)
#                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED for {trade.symbol} ({reason}), Order ID: {order_id}")
#         except AlgoTrade.DoesNotExist:
#             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
#             self.open_trades_cache.pop(trade.id, None)
#         except Exception as e:
#             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
#             redis_client.srem(self.exiting_trades_key, trade.id)
#         finally:
#             self._release_symbol_lock(trade.id, 'exit')

#     def monitor_and_manage_trades(self, live_quotes):
#         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         if not open_trades:
#             ot_logger.debug(f"MONITOR ({self.username}): No open trades to monitor.")
#             return

#         for trade in open_trades:
#             ltp_data = live_quotes.get(trade.symbol)
#             if ltp_data and ltp_data['ltp'] > 0:
#                 self.check_exit_conditions(trade, ltp_data)
        
#         self._batch_update_watermarks()

#     def check_exit_conditions(self, trade, ltp_data):
#         """
#         Monitors a single trade for all exit conditions and places an exit order if a condition is met.
#         """
#         ltp = ltp_data.get('ltp', trade.entry_price)
#         if ltp <= 0:
#             ot_logger.warning(f"EXIT_CHECK ({self.username}): Skipping exit check for {trade.symbol} due to zero LTP. Last price: {trade.entry_price}")
#             return

#         ot_logger.info(
#             f"EXIT_CHECK ({self.username}): Monitoring trade {trade.id} ({trade.symbol}). "
#             f"LTP: {ltp:.2f}, Entry: {trade.entry_price:.2f}, HWM: {trade.high_water_mark:.2f}, LWM: {trade.low_water_mark:.2f}"
#             )

#         exit_triggered = False
#         reason = ""

#         if trade.transaction_type == 'BUY':
#             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
#             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
#             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
#             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
            
#             ot_logger.info(
#                 f"EXIT_CHECK ({self.username}): BUY trade conditions for {trade.symbol}. "
#                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
#             )
            
#             if ltp >= target_price:
#                 exit_triggered = True
#                 reason = "Target Hit"
#             elif ltp <= stop_loss_price:
#                 exit_triggered = True
#                 reason = "Stop Loss Hit"
#             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark:
#                 exit_triggered = True
#                 reason = "Trailing SL Hit"
        
#         else: # SELL
#             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
#             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
#             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
#             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)

#             ot_logger.info(
#                 f"EXIT_CHECK ({self.username}): SELL trade conditions for {trade.symbol}. "
#                 f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
#             )

#             if ltp <= target_price:
#                 exit_triggered = True
#                 reason = "Target Hit"
#             elif ltp >= stop_loss_price:
#                 exit_triggered = True
#                 reason = "Stop Loss Hit"
#             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark:
#                 exit_triggered = True
#                 reason = "Trailing SL Hit"
        
#         if exit_triggered:
#             self.exit_trade(trade, reason, self.kite.ORDER_TYPE_MARKET)


#     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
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

#         if now_time >= self.account.option_call_start_time and call_trades_today < self.account.option_max_call_trades:
#             gainers = self._get_redis_json('fno_gainers', [])
#             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Retrieved {len(gainers)} top gainers from cash market.")
#             call_candidates = self._filter_candidates(gainers, 'CE')
#             ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Found {len(call_candidates)} F&O call candidates after filtering.")
#             for stock in call_candidates:
#                 symbol = stock.get('symbol')
#                 if not symbol:
#                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
#                     continue
#                 if symbol in fno_stocks and symbol not in traded_today:
#                     data = live_ohlc_data.get(symbol)
#                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']):
#                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
#                         continue
                    
#                     open_price = data.get('open', 0)
#                     ltp = data.get('ltp', 0)
#                     high = data.get('high', 0)
#                     low = data.get('low', 0)
#                     volume = data.get('volume', 0)

#                     ot_logger.info(
#                         f"SCAN_SIGNALS ({self.username}): Checking BUY signal for {symbol} | "
#                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
#                     )

#                     if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD:
#                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % > {LONG_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
#                         continue

#                     open_low_diff_ok = False
#                     if open_price > 0:
#                         try:
#                             open_low_diff_ok = ((open_price - low) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
#                         except Exception:
#                             open_low_diff_ok = False

#                     if (open_price == low or open_low_diff_ok) and ltp >= high and volume > 2500:
#                         limits = circuit_limits.get(symbol)
#                         if limits and ltp >= limits.get('upper', float('inf')):
#                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): BUY for {symbol} blocked. Price at upper circuit.")
#                             continue
                        
#                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): All BUY conditions met for {symbol}. Initiating trade.")
#                         data['symbol'] = symbol
#                         self.initiate_trade(data, 'CE')
#                     else:
#                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): BUY conditions not met for {symbol}. "
#                                         f"Open==Low: {open_price==low}, "
#                                         f"LTP>=High: {ltp>=high}, "
#                                         f"Vol>2500: {volume>2500}")

#         if now_time >= self.account.option_put_start_time and put_trades_today < self.account.option_max_put_trades:
#             losers = self._get_redis_json('fno_losers', [])
#             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Retrieved {len(losers)} top losers from cash market.")
#             put_candidates = self._filter_candidates(losers, 'PE')
#             ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Found {len(put_candidates)} F&O put candidates after filtering.")
#             for stock in put_candidates:
#                 symbol = stock.get('symbol')
#                 if not symbol:
#                     ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
#                     continue
#                 if symbol in fno_stocks and symbol not in traded_today:
#                     data = live_ohlc_data.get(symbol)
#                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']):
#                         ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
#                         continue
                    
#                     open_price = data.get('open', 0)
#                     ltp = data.get('ltp', 0)
#                     high = data.get('high', 0)
#                     low = data.get('low', 0)
#                     volume = data.get('volume', 0)
                    
#                     ot_logger.info(
#                         f"SCAN_SIGNALS ({self.username}): Checking SELL signal for {symbol} | "
#                         f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
#                     )

#                     if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD:
#                         ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % < {SHORT_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
#                         continue

#                     open_high_diff_ok = False
#                     if open_price > 0:
#                         try:
#                             open_high_diff_ok = ((high - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
#                         except Exception:
#                             open_high_diff_ok = False

#                     # if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 2500:
#                     if volume > 2500 and ltp > 500:
#                         limits = circuit_limits.get(symbol)
#                         if limits and ltp <= limits.get('lower', -float('inf')):
#                             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): SELL for {symbol} blocked. Price at lower circuit.")
#                             continue
#                         ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): All SELL conditions met for {symbol}. Initiating trade.")
#                         data['symbol'] = symbol
#                         self.initiate_trade(data, 'PE')
#                     else:
#                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): SELL conditions not met for {symbol}. "
#                                         f"Open==High: {open_price==high}, "
#                                         f"LTP<=Low: {ltp<=low}, "
#                                         f"Vol>2500: {volume>2500}")

#     def initiate_trade(self, stock_data, option_type):
#         """Places a new option trade after all conditions are met."""
#         underlying_symbol = stock_data['symbol']
#         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

#         # FIX: Use the specific entry lock
#         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
#             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
#             return

#         reservation_id = None
#         trade = None

#         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
#         if not redis_client.sadd(monitored_key, underlying_symbol):
#             ot_logger.info(f"INITIATE_TRADE ({self.username}): {underlying_symbol} is already being monitored. Skipping.")
#             self._release_symbol_lock(underlying_symbol, 'entry')
#             return

#         try:
#             ot_logger.info(f"INITIATE_TRADE ({self.username}): Reserving trade slot for {underlying_symbol}...")
#             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
#             if not reservation_id:
#                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Failed to reserve trade slot. Aborting trade for {underlying_symbol}.")
#                 return

#             ot_logger.info(f"INITIATE_TRADE ({self.username}): Finding best option contract for {underlying_symbol}...")
#             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
#             if not option_symbol:
#                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Could not find a suitable option contract. Aborting trade.")
#                 self._release_reservation(reservation_id, option_type, underlying_symbol)
#                 raise ValueError("Could not find a suitable option contract.")

#             quantity = lot_size * self.account.option_lots
#             ot_logger.info(f"INITIATE_TRADE ({self.username}): Selected contract: {option_symbol}, Lot Size: {lot_size}, Total Quantity: {quantity}")

#             if not self._check_liquidity(option_symbol, quantity):
#                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Trade aborted for {option_symbol} due to failed liquidity check.")
#                 self._release_reservation(reservation_id, option_type, underlying_symbol)
#                 return

#             if self.account.option_max_lot_size_limit > 0 and lot_size > self.account.option_max_lot_size_limit:
#                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Trade for {underlying_symbol} IGNORED. Lot size ({lot_size}) exceeds user limit ({self.account.option_max_lot_size_limit}).")
#                 self._release_reservation(reservation_id, option_type, underlying_symbol)
#                 return

#             limit_price, required_capital = self._calculate_order_details(option_symbol, lot_size)

#             if not self._has_sufficient_capital(required_capital, option_symbol):
#                 ot_logger.error(f"INITIATE_TRADE ({self.username}): Insufficient capital. Required: {required_capital}, Wallet: {self._get_redis_json(self.wallet_key) or 0}. Aborting trade.")
#                 raise ValueError("Insufficient capital.")

#             with transaction.atomic():
#                 trade = AlgoTrade.objects.create(
#                     account=self.account, symbol=option_symbol, transaction_type='BUY',
#                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
#                     status='PENDING_ENTRY', entry_time=timezone.now()
#                 )
#                 self._update_account_trade_count(option_type, 1)

#             order_id = self.place_order_with_retry(
#                 exchange=self.kite.EXCHANGE_NFO,
#                 tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
#                 quantity=quantity, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
#             )

#             with transaction.atomic():
#                 trade.entry_order_id = order_id
#                 trade.save(update_fields=['entry_order_id'])

#             self._commit_reservation(reservation_id, option_type, underlying_symbol)
#             reservation_id = None

#             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
#             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}")

#         except (ValueError, OrderException, GeneralException) as e:
#             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
#             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
#             if trade and trade.id:
#                 trade.status = 'FAILED'
#                 trade.save(update_fields=['status'])
#             self._update_account_trade_count(option_type, -1)
#         finally:
#             if reservation_id:
#                 self._release_reservation(reservation_id, option_type, underlying_symbol)
#             redis_client.srem(monitored_key, underlying_symbol)
#             # FIX: Release the entry lock
#             self._release_symbol_lock(underlying_symbol, 'entry')


#     def monitor_and_manage_trades(self, live_quotes):
#         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         if not open_trades:
#             ot_logger.debug(f"MONITOR ({self.username}): No open trades to monitor.")
#             return

#         for trade in open_trades:
#             ltp_data = live_quotes.get(trade.symbol)
#             if ltp_data and ltp_data['ltp'] > 0:
#                 self.check_exit_conditions(trade, ltp_data)

#         self._batch_update_watermarks()

#     def _check_liquidity(self, symbol, quantity_needed):
#         """
#         Performs a pre-trade check for liquidity based on depth data from Redis.
#         Returns True if liquid enough, False otherwise.
#         """
#         try:
#             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#             depth = live_ohlc_data.get(symbol, {}).get('depth', {})

#             bids = depth.get('buy', [])
#             asks = depth.get('sell', [])
#             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): Checking depth for {symbol}. Bids: {len(bids)}, Asks: {len(asks)}")

#             if not bids or not asks:
#                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
#                 if ltp > 0:
#                     ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. No depth, but LTP > 0. Proceeding with caution.")
#                     return True

#                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. No bids, asks, or live price found.")
#                 return False

#             best_bid = bids[0]['price']
#             best_ask = asks[0]['price']
#             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')

#             if spread > 0.05:
#                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. High spread: {spread:.2%}")
#                 return False

#             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
#             if total_ask_quantity < quantity_needed:
#                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. Insufficient depth: {total_ask_quantity} < {quantity_needed}")
#                 return False

#             ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. Spread: {spread:.2%}, Depth: {total_ask_quantity}")
#             return True
#         except Exception as e:
#             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
#             return False

#     def _get_exit_limit_price(self, symbol, is_profit_taking):
#         """
#         NEW: Calculates a padded limit price for exits based on exit type.
#         """
#         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')

#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract on exit: {symbol}")

#         best_bid_price = market_depth[0]['price']

#         if is_profit_taking:
#             padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
#         else:
#             padded_price = best_bid_price

#         price = round_to_tick(padded_price)
#         ot_logger.debug(f"GET_EXIT_PRICE ({self.username}): For {symbol}, Best Bid: {best_bid_price}, Padded Limit: {price}")
#         return price

#     def _get_entry_limit_price(self, symbol):
#         """
#         NEW: Uses a padded limit order to ensure an aggressive entry, even during a chase.
#         """
#         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('sell')

#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract on entry chase: {symbol}")

#         best_ask_price = market_depth[0]['price']
#         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
#         price = round_to_tick(padded_price)
#         ot_logger.debug(f"GET_ENTRY_PRICE ({self.username}): For {symbol}, Best Ask: {best_ask_price}, Padded Limit: {price}")
#         return price


#     def _batch_update_watermarks(self):
#         if time.time() - self.last_watermark_update_time > 5:
#             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#             if trades_to_update:
#                 ot_logger.info(f"WATERMARK_UPDATE ({self.username}): Batch updating high water marks for {len(trades_to_update)} trades.")
#                 try:
#                     AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
#                     self.last_watermark_update_time = time.time()
#                 except Exception as e:
#                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")


#     def _get_redis_json(self, key, default=None):
#         try:
#             raw = redis_client.get(key)
#             return json.loads(raw) if raw else default
#         except (redis.RedisError, json.JSONDecodeError, TypeError):
#             return default

#     def _get_redis_set(self, key):
#         try:
#             raw_set = redis_client.smembers(key) or set()
#             return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
#         except redis.RedisError as e:
#             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
#             return set()

#     def _filter_candidates(self, candidates, option_type):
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

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
#     def place_order_with_retry(self, **kwargs):
#         """Places a broker order with tenacity retry logic."""
#         log_kwargs = kwargs.copy()
#         ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
#         try:
#             order_id = self.kite.place_order(variety=self.kite.VARIETY_REGULAR, **kwargs)
#             ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
#             return order_id
#         except Exception as e:
#             ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
#             raise

# # Utility function used by _subscribe_open_trade_token
# def safe_int(x, default=None):
#     """Safely converts input to an integer."""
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

from .models import Account, AlgoTrade
from .utils import (
    is_market_open, get_kite, get_strike_step, send_telegram_message,
    round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
)

ot_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()
# --- Timezone ---
IST = pytz.timezone('Asia/Kolkata')

# --- Constants ---
MAX_CHASES = 25 # The number of times to chase an unfilled order
DAYS_FOR_EXPIRY_ROLLOVER = 3
AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
ORDER_PADDING_PCT = 0.05 # 5% padding for aggressive limit orders
# FIX: Decreased lock timeout for greater concurrency
LOCK_TIMEOUT_SECONDS = 10
# FIX: Faster reconciliation for quicker monitoring start
API_RECONCILIATION_INTERVAL_MINUTES = 2

def json_date_converter(o):
    """Converts date objects to ISO 8601 string format for JSON serialization."""
    if isinstance(o, date):
        return o.isoformat()
    raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


def cache_nfo_instruments_for_day():
    """Fetches all NFO instruments and caches them in Redis for fast access by trading clients."""
    ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
    try:
        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account:
            ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
            return

        ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
        kite = get_kite(master_account)
        nfo_list = kite.instruments("NFO")

        structured_instruments = defaultdict(list)
        for inst in nfo_list:
            if 'expiry' in inst and isinstance(inst['expiry'], date):
                inst['expiry'] = inst['expiry'].isoformat()
            
            underlying = inst.get('name')
            if underlying:
                structured_instruments[underlying].append(inst)

        if structured_instruments:
            redis_client.set('nfo_instrument_cache', json.dumps(structured_instruments), ex=86400)
            ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
        else:
            ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
    except Exception as e:
        ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


class OptionsTradingClient:
    """
    Manages all live options trading logic for a single user account.
    Refactored for stability with atomic transactions and an aggressive order chaser.
    """
    def __init__(self, account):
        self.account = account
        self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
        self.kite = get_kite(account)
        self.is_running = True
        self.lock = threading.Lock()
        self.nfo_instruments = {}
        self.nfo_lookup_map = {}
        self.open_trades_cache = {}
        self.last_settings_refresh = time.time()
        self.last_watermark_update_time = time.time()
        self.last_api_reconciliation_time = time.time()
        self.api_reconciliation_interval_minutes = API_RECONCILIATION_INTERVAL_MINUTES

        today_str = datetime.now(IST).date().isoformat()
        self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
        self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
        self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
        self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
        self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
        self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
        self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        
        self.redis_pubsub = redis_client.pubsub()
        self.order_update_channel = f"order_updates:{self.account.id}"
        self.websocket_pubsub_channel = 'subscribe_tokens' # Channel used by FnoTickerManager for dynamic tokens

        try:
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
            if not redis_client:
                raise ConnectionError("Redis client unavailable.")
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Redis connection successful.")

            if not all([
                self.account.option_wallet and self.account.option_wallet > 0,
                self.account.option_lots and self.account.option_lots > 0,
                self.account.option_max_total_trades and self.account.option_max_total_trades > 0
            ]):
                raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Account configuration validated.")

            if not self._load_nfo_instruments_from_cache():
                raise FileNotFoundError("NFO instrument cache not found in Redis.")
            
            self._sync_option_trade_and_pnl_from_db()
            self.load_open_trades()
            
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

        except Exception as e:
            ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
            self.is_running = False

    def _load_nfo_instruments_from_cache(self):
        ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
        try:
            nfo_cache_raw = redis_client.get('nfo_instrument_cache')
            if nfo_cache_raw:
                if isinstance(nfo_cache_raw, bytes):
                    nfo_cache_raw = nfo_cache_raw.decode('utf-8')
                self.nfo_instruments = json.loads(nfo_cache_raw)

                self.nfo_lookup_map = {}
                for underlying, contracts in self.nfo_instruments.items():
                    for inst in contracts:
                        tradingsymbol = inst.get('tradingsymbol')
                        if tradingsymbol:
                            # Store entire instrument dict, ensuring token is present
                            if inst.get('instrument_token') or inst.get('token'):
                                self.nfo_lookup_map[tradingsymbol] = inst
                
                ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
                return True
            else:
                ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
                return False
        except (redis.RedisError, json.JSONDecodeError) as e:
            ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
            return False
        except Exception as e:
            ot_logger.exception(f"NFO_LOAD ({self.username}): An unexpected error occurred while loading NFO instruments: {e}")
            return False

    def _subscribe_open_trade_token(self, symbol):
        """
        Publishes the token of a newly opened trade to the FnoTickerManager,
        ensuring it is permanently subscribed and monitored.
        """
        inst = self.nfo_lookup_map.get(symbol)
        token = None
        if inst:
            # Use safe_int to ensure token is proper integer type for WebSocket subscription
            token = safe_int(inst.get('instrument_token') or inst.get('token'))

        if token:
            try:
                # The data must be a JSON array of tokens (as expected by FnoTickerManager)
                redis_client.publish(self.websocket_pubsub_channel, json.dumps([token]))
                ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
            except Exception as e:
                ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
        else:
            ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}. Cannot ensure monitoring.")

    def _listen_for_order_updates(self):
        """
        Runs in a separate thread, listening to Redis Pub/Sub for real-time
        order updates and triggering instant reconciliation. This is the main event-driven pipeline.
        """
        try:
            self.redis_pubsub.subscribe(self.order_update_channel)
            ot_logger.info(f"PUBSUB ({self.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            
            for message in self.redis_pubsub.listen():
                if message['type'] == 'message':
                    order_data = json.loads(message['data'])
                    order_id = order_data.get('order_id')
                    order_status = order_data.get('status')
                    
                    ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

                    # FIX: First try cache lookup
                    trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    
                    # FIX: Fallback DB query if not in cache (e.g., new pending trade)
                    if not trade_to_reconcile:
                        try:
                            # Check if entry order
                            trade_to_reconcile = AlgoTrade.objects.select_for_update().get(entry_order_id=order_id, account=self.account)
                            ot_logger.debug(f"PUBSUB ({self.username}): Found trade {trade_to_reconcile.id} via DB entry_order_id query.")
                        except AlgoTrade.DoesNotExist:
                            try:
                                # Check if exit order
                                trade_to_reconcile = AlgoTrade.objects.select_for_update().get(exit_order_id=order_id, account=self.account)
                                ot_logger.debug(f"PUBSUB ({self.username}): Found trade {trade_to_reconcile.id} via DB exit_order_id query.")
                            except AlgoTrade.DoesNotExist:
                                ot_logger.warning(f"PUBSUB ({self.username}): No trade found for order {order_id} in cache or DB. Skipping.")
                                continue
                        
                        # Add to cache if found via DB
                        self.open_trades_cache[trade_to_reconcile.id] = trade_to_reconcile
                        ot_logger.info(f"PUBSUB ({self.username}): Added trade {trade_to_reconcile.id} to cache from DB fallback.")
                    
                    with self.lock:
                        if trade_to_reconcile.status == 'PENDING_ENTRY' and order_status == 'COMPLETE':
                            self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
                        elif trade_to_reconcile.status == 'PENDING_EXIT' and order_status == 'COMPLETE':
                            self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)
                        elif order_status in ['REJECTED', 'CANCELLED']:
                            # FIX: Handle rejects even for pending entry/exit
                            option_type = 'CE' if 'CE' in trade_to_reconcile.symbol else 'PE'
                            self._handle_failed_placement(trade_to_reconcile, option_type, f"WS Update: {order_status}")
        except Exception as e:
            ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

    # FIX: Lock functions now take a lock_type to create distinct keys; use symbol consistently
    def _acquire_symbol_lock(self, symbol, lock_type):
        lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
        return redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)

    def _release_symbol_lock(self, symbol, lock_type):
        lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
        redis_client.delete(lock_key)

    @transaction.atomic
    def _reconcile_entry_from_event(self, trade_id, order_data):
        # FIX: Use trade.symbol for lock (fetch trade first)
        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
        symbol = trade.symbol
        if not self._acquire_symbol_lock(symbol, 'entry'):
            ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id} ({symbol}). Skipping.")
            return

        try:
            last_order_status = order_data.get('status')
            
            if last_order_status == 'COMPLETE':
                filled_quantity = order_data.get('filled_quantity', 0)
                if filled_quantity > 0:
                    trade.status = 'OPEN'
                    trade.entry_price = order_data['average_price']
                    if filled_quantity < trade.quantity:
                        trade.quantity = filled_quantity
                    trade.high_water_mark = trade.entry_price
                    trade.low_water_mark = trade.entry_price
                    trade.save(update_fields=['status', 'entry_price', 'quantity', 'high_water_mark', 'low_water_mark'])
                    
                    # CRITICAL FIX: Add to cache atomically
                    self.open_trades_cache[trade.id] = trade
                    ot_logger.info(f"RECONCILE_ENTRY ({self.username}): Added trade {trade_id} ({symbol}) to cache. Cache size: {len(self.open_trades_cache)}")
                    
                    # Ensure WS monitoring
                    self._subscribe_open_trade_token(symbol)
                    
                    # FIX: Trigger immediate exit check to start monitoring without loop wait
                    live_nfo = self._get_redis_json('live_nfo_ohlc_data', {})
                    ltp_data = live_nfo.get(symbol, {})
                    if ltp_data.get('ltp', 0) > 0:
                        self.check_exit_conditions(trade, ltp_data)
                        ot_logger.info(f"RECONCILE_ENTRY ({self.username}): Immediate exit check triggered for {symbol}.")
                    else:
                        ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): No LTP yet for {symbol}; next monitor cycle will handle.")
                    
                    ot_logger.info(f"OPTIONS ({self.username}): Reconciled entry to OPEN for {symbol} from event. Monitoring started.")
                else:
                    self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')
            elif last_order_status in ['REJECTED', 'CANCELLED']:
                self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')
        except Exception as e:
            ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
        finally:
            self._release_symbol_lock(symbol, 'entry')

    @transaction.atomic
    def _reconcile_exit_from_event(self, trade_id, order_data):
        # FIX: Use trade.symbol for lock
        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
        symbol = trade.symbol
        if not self._acquire_symbol_lock(symbol, 'exit'):
            ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id} ({symbol}). Skipping.")
            return

        try:
            last_order_status = order_data.get('status')

            if last_order_status == 'COMPLETE':
                trade.status = 'CLOSED'
                trade.exit_price = order_data['average_price']
                trade.exit_time = timezone.now()
                pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                trade.pnl = pnl
                trade.save(update_fields=['status', 'exit_price', 'exit_time', 'pnl'])
                
                redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                
                self.open_trades_cache.pop(trade.id, None)
                ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {symbol} from event.")
                redis_client.srem(self.exiting_trades_key, trade.id)

            elif last_order_status in ['REJECTED', 'CANCELLED']:
                trade.status = 'OPEN'
                trade.exit_order_id = None
                trade.save(update_fields=['status', 'exit_order_id'])
                self.open_trades_cache[trade.id] = trade
                ot_logger.warning(f"OPTIONS ({self.username}): Reconciled exit attempt for {symbol} to OPEN from event.")
                redis_client.srem(self.exiting_trades_key, trade.id)
        except Exception as e:
            ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
        finally:
            self._release_symbol_lock(symbol, 'exit')

    def _handle_failed_placement(self, trade, option_type, reason=""):
        ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
        try:
            if trade and trade.id:
                trade.status = 'FAILED'
                trade.save(update_fields=['status'])
            self._update_account_trade_count(option_type, -1) 
        except Exception as e:
            ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

    def auto_square_off(self):
        """Squares off all open positions for the day."""
        ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions.")
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
                self.exit_trade(trade, "Auto Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)

    def check_for_expiry_day_exit(self, live_ohlc_data):
        """
        Checks if any open positions are for the current month's expiry and
        auto-squares them off if today is the expiry day.
        """
        today = datetime.now(IST).date()
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
                # Find the corresponding instrument details from the cache
                contract_details = self.nfo_lookup_map.get(trade.symbol)
                if not contract_details:
                    ot_logger.warning(f"EXPIRY_CHECK ({self.username}): No contract details found for {trade.symbol}. Skipping.")
                    continue

                expiry_date_str = contract_details.get('expiry')
                if not expiry_date_str:
                    continue

                try:
                    expiry_date = datetime.fromisoformat(expiry_date_str).date()
                except ValueError:
                    ot_logger.error(f"EXPIRY_CHECK ({self.username}): Invalid expiry format for {trade.symbol}: {expiry_date_str}. Skipping.")
                    continue
                
                if expiry_date == today:
                    ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off.")
                    self.exit_trade(trade, "Expiry Day Square-Off", exit_order_type=self.kite.ORDER_TYPE_MARKET)


    def run(self):
        if not self.is_running:
            ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
            return

        order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
        order_listener_thread.start()

        ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
        while self.is_running:
            try:
                self.refresh_settings_periodically()
                
                if not self.account.is_option_trading_active:
                    time.sleep(60)
                    continue

                now_ist = datetime.now(IST)
                is_trading_day = now_ist.weekday() < 5
                
                if is_trading_day:
                    if now_ist.time() >= AUTO_SQUARE_OFF_TIME:
                        self.auto_square_off()

                    live_ohlc_data = self._get_redis_json('live_ohlc_data')
                    live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    if live_ohlc_data and live_nfo_ohlc_data:
                        self.check_for_expiry_day_exit(live_ohlc_data)
                        self.monitor_and_manage_trades(live_nfo_ohlc_data)
                        
                    if now_ist.time() >= self.account.option_trading_start_time and now_ist.time() <= self.account.option_trading_end_time:
                        if live_ohlc_data:
                            self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

                    self._periodic_api_reconcile()

                time.sleep(getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1))

            except TokenException as e:
                ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
                self.is_running = False
            except Exception as e:
                ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(5)
        
        ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

    @transaction.atomic
    def _periodic_api_reconcile(self):
        """
        A low-frequency, API-based reconciliation check for stuck trades.
        This is a failsafe and should not be relied upon for normal operation.
        """
        now = time.time()
        if now - self.last_api_reconciliation_time < (60 * self.api_reconciliation_interval_minutes):
            return

        ot_logger.warning(f"OPTIONS ({self.username}): Running periodic API reconciliation for stuck trades...")
        
        # Query the database directly to get the ground truth
        stuck_trades_db = AlgoTrade.objects.filter(
            account=self.account,
            status__in=['PENDING_ENTRY', 'PENDING_EXIT'],
            trade_type='OPTION'
        )
        
        if not stuck_trades_db.exists():
            ot_logger.info(f"PERIODIC_RECONCILE ({self.username}): No stuck trades found in the database.")
            self.last_api_reconciliation_time = now
            return

        for trade in stuck_trades_db:
            # FIX: Use symbol for lock
            symbol = trade.symbol
            lock_type = 'entry' if trade.status == 'PENDING_ENTRY' else 'exit'
            if not self._acquire_symbol_lock(symbol, lock_type):
                ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Could not acquire {lock_type} lock for trade {trade.id} ({symbol}). Skipping.")
                continue
            
            try:
                # Use a small sleep to prevent overwhelming the API on multiple stuck trades
                time.sleep(1) 
                
                if trade.status == 'PENDING_ENTRY' and trade.entry_order_id:
                    ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_ENTRY trade {trade.id} ({symbol}). Reconciling via API.")
                    order_history = self.kite.order_history(trade.entry_order_id)
                    last_order = order_history[-1] if order_history else {}
                    if last_order:
                        self._reconcile_entry_from_event(trade.id, last_order)
                    else:
                        ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No order history found for entry order {trade.entry_order_id}. Marking as FAILED.")
                        self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE')

                elif trade.status == 'PENDING_EXIT' and trade.exit_order_id:
                    ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): Found PENDING_EXIT trade {trade.id} ({symbol}). Reconciling via API.")
                    order_history = self.kite.order_history(trade.exit_order_id)
                    last_order = order_history[-1] if order_history else {}
                    if last_order:
                        self._reconcile_exit_from_event(trade.id, last_order)
                    else:
                        # FIX: Retry padded LIMIT instead of immediate MARKET
                        ot_logger.warning(f"PERIODIC_RECONCILE ({self.username}): No order history for exit {trade.exit_order_id}. Retrying padded LIMIT.")
                        self.exit_trade(trade, "Retry Stuck Exit", exit_order_type=None)  # Triggers padded retry

            except Exception as e:
                ot_logger.error(f"PERIODIC_RECONCILE ({self.username}): Error during API reconciliation for trade {trade.id} ({symbol}): {e}")
            finally:
                # FIX: Release using symbol
                self._release_symbol_lock(symbol, lock_type)

        self.last_api_reconciliation_time = now

    def refresh_settings_periodically(self):
        if time.time() - self.last_settings_refresh > 60:
            ot_logger.info(f"SETTINGS_REFRESH ({self.username}): Refreshing account settings from DB.")
            self.account.refresh_from_db()
            self.last_settings_refresh = time.time()

    def _sync_option_trade_and_pnl_from_db(self):
        ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
        today = datetime.now(IST).date()
        self.account.refresh_from_db()

        if self.account.option_last_trade_date != today:
            ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
            self.account.option_last_trade_date = today
            self.account.option_call_trades_today = 0
            self.account.option_put_trades_today = 0
            self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
            redis_client.delete(self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key)
            redis_client.set(self.daily_pnl_key, 0, ex=86400)
        else:
            ot_logger.info(f"SYNC ({self.username}): Same trading day. Calculating realized P&L from DB.")
            today_start = IST.localize(datetime.combine(today, dt_time.min))
            closed_pnl = sum(t.pnl for t in AlgoTrade.objects.filter(
                account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
            ) if t.pnl is not None)
            redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
            ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

        pipe = redis_client.pipeline()
        pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:CE", self.account.option_call_trades_today)
        pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:PE", self.account.option_put_trades_today)
        pipe.setnx(self.wallet_key, self.account.option_wallet)
        pipe.expire(self.wallet_key, 86400)
        pipe.execute()
        ot_logger.info(f"SYNC ({self.username}): Redis state updated. CE Trades: {self.account.option_call_trades_today}, PE Trades: {self.account.option_put_trades_today}.")

    def load_open_trades(self):
        ot_logger.info(f"LOAD_TRADES ({self.username}): Loading open/pending trades from DB.")
        # FIX: Also load trades in PENDING_ENTRY status on startup
        open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
        self.open_trades_cache = {}
        for trade in open_trades:
            if trade.status == 'OPEN' and not trade.high_water_mark:
                trade.high_water_mark = trade.entry_price
            self.open_trades_cache[trade.id] = trade
        ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

    def _find_best_option_contract(self, stock_data, option_type):
        underlying_symbol = stock_data['symbol']
        ltp = stock_data['ltp']
        ot_logger.debug(f"FIND_CONTRACT ({self.username}): For {underlying_symbol} at LTP {ltp}, type {option_type}.")
        
        contracts = self.nfo_instruments.get(underlying_symbol, [])
        
        contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
        
        if not contracts:
            ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} of type {option_type}.")
            return None, None

        today = datetime.now(IST).date()
        
        selected_expiry = None
        all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))

        for expiry in all_expiries:
            if expiry >= today:
                contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
                if contracts_at_expiry:
                    if expiry == today and (expiry - today).days <= DAYS_FOR_EXPIRY_ROLLOVER:
                        ot_logger.info(f"FIND_CONTRACT ({self.username}): Today is expiry day ({expiry.isoformat()}). Skipping to next available contracts.")
                        continue
                    selected_expiry = expiry
                    break
        
        if not selected_expiry:
            ot_logger.warning(f"FIND_CONTRACT ({self.username}): No future expiries found for {underlying_symbol}.")
            return None, None
        
        selected_expiry_str = selected_expiry.isoformat()
        contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
        strike_step = get_strike_step(ltp)
        strike_pct = self.account.option_strike_percentage / 100.0
        target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
        target_strike = round(target_price / strike_step) * strike_step
        ot_logger.info(f"FIND_CONTRACT ({self.username}): Found nearest expiry: {selected_expiry}. Target price: {target_price:.2f}, Target strike: {target_strike:.2f}")
        
        best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
        if best_match:
            lot_size = best_match.get('lot_size') or 1
            ot_logger.info(f"FIND_CONTRACT ({self.username}): Best match found: {best_match.get('tradingsymbol')} (strike {best_match.get('strike')}). Target strike {target_strike}. lot_size={lot_size}")
            return best_match.get('tradingsymbol'), int(lot_size)
        else:
            ot_logger.warning(f"FIND_CONTRACT ({self.username}): No contracts with strike found for {underlying_symbol} on expiry {selected_expiry}.")
            return None, None

    def _calculate_order_details(self, option_symbol, lot_size):
        """
        Uses a padded limit order to ensure an aggressive entry.
        """
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')

        if not market_depth or not market_depth[0].get('price'):
            raise ValueError(f"Illiquid contract: {option_symbol}")
        
        best_ask_price = market_depth[0]['price']
        padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
        limit_price = round_to_tick(padded_price)

        required_capital = best_ask_price * lot_size * self.account.option_lots
        ot_logger.debug(f"CALC_DETAILS ({self.username}): For {option_symbol}, Best Ask: {best_ask_price}, Padded Limit: {limit_price}, Capital: {required_capital}")
        return limit_price, required_capital

    def _has_sufficient_capital(self, required_capital, symbol):
        wallet_val = float(redis_client.get(self.wallet_key) or 0)
        has_capital = wallet_val >= required_capital
        ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
        if not has_capital:
            ot_logger.warning(f"INSUFFICIENT_CAPITAL ({self.username}): For {symbol}.")
        return has_capital

    def _reserve_trade_slot(self, option_type, underlying_symbol):
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}: {option_type}"
        max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        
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
        if bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id)):
            ot_logger.info(f"RESERVE_SLOT ({self.username}): Reserved slot for {underlying_symbol} ({option_type}), ID: {reservation_id}")
            return reservation_id
        else:
            ot_logger.warning(f"RESERVE_SLOT_FAILED ({self.username}): {option_type} trade limit reached, cannot reserve slot.")
            return None

    def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}: {option_type}"
        
        lua_script = """
        if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
            redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
        end; return 0
        """
        if bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id)):
            ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

    def _release_reservation(self, reservation_id, option_type, underlying_symbol):
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        if redis_client.srem(res_key, reservation_id):
            ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

    def _safe_decr_trade_count(self, option_type):
        key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}: {option_type}"
        ot_logger.debug(f"DECR_COUNT ({self.username}): Atomically decrementing Redis count for {key}.")
        redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

    def _update_account_trade_count(self, option_type, increment):
        ot_logger.info(f"UPDATE_DB_COUNT ({self.username}): Updating DB trade count for {option_type} by {increment}.")
        try:
            with transaction.atomic():
                acc = Account.objects.select_for_update().get(id=self.account.id)
                if option_type == 'CE':
                    acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
                else:
                    acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
                acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
            self.account = acc
        except Exception as e:
            ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")
            
    # FIX: Enhanced to always prefer padded LIMIT with retries; MARKET only on final fallback or explicit
    def exit_trade(self, trade, reason="", exit_order_type=None):
        """Places an exit order for a trade with padded LIMIT retries."""
        symbol = trade.symbol
        if not self._acquire_symbol_lock(symbol, 'exit'):
            ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} ({symbol}) already in progress. Skipping.")
            return

        try:
            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            is_profit_taking = "Target" in reason or "Trailing" in reason  # Less padding for profit, more for SL
            
            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if trade_to_update.status != 'OPEN':
                    ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
                    return
                
                # Use MARKET only if explicit (e.g., square-off)
                if exit_order_type == self.kite.ORDER_TYPE_MARKET:
                    order_id = self.place_order_with_retry(
                        variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                        tradingsymbol=symbol, transaction_type=exit_transaction_type,
                        quantity=trade_to_update.quantity, product=self.kite.PRODUCT_MIS,
                        order_type=self.kite.ORDER_TYPE_MARKET
                    )
                else:
                    # FIX: Padded LIMIT with retries
                    order_id = self._place_padded_exit_order_with_retries(trade_to_update, exit_transaction_type, is_profit_taking, reason)

                trade_to_update.status = 'PENDING_EXIT'
                trade_to_update.exit_order_id = order_id
                trade_to_update.save(update_fields=['status', 'exit_order_id'])
                
                redis_client.sadd(self.exiting_trades_key, trade.id)
                ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED for {symbol} ({reason}), Order ID: {order_id}")
        except AlgoTrade.DoesNotExist:
            ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
            self.open_trades_cache.pop(trade.id, None)
        except Exception as e:
            ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {symbol}: {e}", exc_info=True)
            redis_client.srem(self.exiting_trades_key, trade.id)
        finally:
            self._release_symbol_lock(symbol, 'exit')

    def _place_padded_exit_order_with_retries(self, trade, transaction_type, is_profit_taking, reason, max_retries=3):
        """Places padded LIMIT exit with retries on non-fill."""
        symbol = trade.symbol
        quantity = trade.quantity
        padding_multiplier = 1.0 if is_profit_taking else 1.5  # More aggressive padding for SL/TSL
        base_padding = ORDER_PADDING_PCT * padding_multiplier
        
        for retry in range(max_retries):
            try:
                # Get padded price (higher for SELL/profit, lower for BUY/loss)
                exit_price = self._get_exit_limit_price(symbol, is_profit_taking)
                if transaction_type == 'SELL':
                    padded_price = exit_price + (base_padding * retry * exit_price)  # Pad higher
                else:
                    padded_price = exit_price - (base_padding * retry * exit_price)  # Pad lower
                
                padded_price = round_to_tick(padded_price)
                
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=symbol, transaction_type=transaction_type,
                    quantity=quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, price=padded_price
                )
                ot_logger.info(f"EXIT_RETRY ({self.username}): Retry {retry+1}/{max_retries} for {symbol} at {padded_price} ({reason})")
                
                # Poll for fill (30s timeout)
                start_time = time.time()
                while time.time() - start_time < 30:
                    history = self.kite.order_history(order_id)
                    if history:
                        latest = history[0]
                        if latest['status'] == 'COMPLETE':
                            return order_id
                        elif latest['status'] in ['REJECTED', 'CANCELLED']:
                            break
                    time.sleep(2)
                
                # Cancel and retry if not filled
                self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
                time.sleep(1)  # Rate limit
                
            except Exception as e:
                ot_logger.error(f"EXIT_RETRY ({self.username}): Attempt {retry+1} failed for {symbol}: {e}")
        
        # Fallback to MARKET after retries
        ot_logger.warning(f"EXIT_FALLBACK ({self.username}): All LIMIT retries failed for {symbol}. Using MARKET.")
        return self.place_order_with_retry(
            variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
            tradingsymbol=symbol, transaction_type=transaction_type,
            quantity=quantity, product=self.kite.PRODUCT_MIS,
            order_type=self.kite.ORDER_TYPE_MARKET
        )

    def monitor_and_manage_trades(self, live_quotes):
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if not open_trades:
            ot_logger.debug(f"MONITOR ({self.username}): No open trades to monitor.")
            return

        for trade in open_trades:
            ltp_data = live_quotes.get(trade.symbol)
            if ltp_data and ltp_data['ltp'] > 0:
                self.check_exit_conditions(trade, ltp_data)
        
        self._batch_update_watermarks()

    # FIX: Default to LIMIT (None) for padded exits
    def check_exit_conditions(self, trade, ltp_data):
        """
        Monitors a single trade for all exit conditions and places an exit order if a condition is met.
        """
        ltp = ltp_data.get('ltp', trade.entry_price)
        if ltp <= 0:
            ot_logger.warning(f"EXIT_CHECK ({self.username}): Skipping exit check for {trade.symbol} due to zero LTP. Last price: {trade.entry_price}")
            return

        ot_logger.info(
            f"EXIT_CHECK ({self.username}): Monitoring trade {trade.id} ({trade.symbol}). "
            f"LTP: {ltp:.2f}, Entry: {trade.entry_price:.2f}, HWM: {trade.high_water_mark:.2f}, LWM: {trade.low_water_mark:.2f}"
            )

        exit_triggered = False
        reason = ""

        if trade.transaction_type == 'BUY':
            trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
            target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
            stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
            trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
            
            ot_logger.info(
                f"EXIT_CHECK ({self.username}): BUY trade conditions for {trade.symbol}. "
                f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
            )
            
            if ltp >= target_price:
                exit_triggered = True
                reason = "Target Hit"
            elif ltp <= stop_loss_price:
                exit_triggered = True
                reason = "Stop Loss Hit"
            elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark:
                exit_triggered = True
                reason = "Trailing SL Hit"
        
        else: # SELL
            trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
            target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
            stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
            trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)

            ot_logger.info(
                f"EXIT_CHECK ({self.username}): SELL trade conditions for {trade.symbol}. "
                f"Target: {target_price:.2f}, SL: {stop_loss_price:.2f}, TSL: {trailing_stop_loss_price:.2f}"
            )

            if ltp <= target_price:
                exit_triggered = True
                reason = "Target Hit"
            elif ltp >= stop_loss_price:
                exit_triggered = True
                reason = "Stop Loss Hit"
            elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark:
                exit_triggered = True
                reason = "Trailing SL Hit"
        
        if exit_triggered:
            # FIX: Use LIMIT with padding/retries by default
            self.exit_trade(trade, reason)


    def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
        fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
        traded_today = self._get_redis_set(self.traded_symbols_key)
        now_time = datetime.now(IST).time()

        call_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE"
        put_count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        
        call_trades_today = int(redis_client.get(call_count_key) or 0)
        put_trades_today = int(redis_client.get(put_count_key) or 0)

        if (call_trades_today + put_trades_today) >= self.account.option_max_total_trades:
            ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached. No new trades will be placed.")
            return

        LONG_PCT_THRESHOLD = 0.002
        SHORT_PCT_THRESHOLD = -0.002
        OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008

        if now_time >= self.account.option_call_start_time and call_trades_today < self.account.option_max_call_trades:
            gainers = self._get_redis_json('fno_gainers', [])
            ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Retrieved {len(gainers)} top gainers from cash market.")
            call_candidates = self._filter_candidates(gainers, 'CE')
            ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Found {len(call_candidates)} F&O call candidates after filtering.")
            for stock in call_candidates:
                symbol = stock.get('symbol')
                if not symbol:
                    ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
                    continue
                if symbol in fno_stocks and symbol not in traded_today:
                    data = live_ohlc_data.get(symbol)
                    if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']):
                        ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
                        continue
                    
                    open_price = data.get('open', 0)
                    ltp = data.get('ltp', 0)
                    high = data.get('high', 0)
                    low = data.get('low', 0)
                    volume = data.get('volume', 0)

                    ot_logger.info(
                        f"SCAN_SIGNALS ({self.username}): Checking BUY signal for {symbol} | "
                        f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
                    )

                    if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD:
                        ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % > {LONG_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
                        continue

                    open_low_diff_ok = False
                    if open_price > 0:
                        try:
                            open_low_diff_ok = ((open_price - low) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                        except Exception:
                            open_low_diff_ok = False

                    if (open_price == low or open_low_diff_ok) and ltp >= high and volume > 2500:
                        limits = circuit_limits.get(symbol)
                        if limits and ltp >= limits.get('upper', float('inf')):
                            ot_logger.warning(f"SCAN_SIGNALS ({self.username}): BUY for {symbol} blocked. Price at upper circuit.")
                            continue
                        
                        ot_logger.info(f"SCAN_SIGNALS ({self.username}): All BUY conditions met for {symbol}. Initiating trade.")
                        data['symbol'] = symbol
                        self.initiate_trade(data, 'CE')
                    else:
                        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): BUY conditions not met for {symbol}. "
                                        f"Open==Low: {open_price==low}, "
                                        f"LTP>=High: {ltp>=high}, "
                                        f"Vol>2500: {volume>2500}")

        if now_time >= self.account.option_put_start_time and put_trades_today < self.account.option_max_put_trades:
            losers = self._get_redis_json('fno_losers', [])
            ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Retrieved {len(losers)} top losers from cash market.")
            put_candidates = self._filter_candidates(losers, 'PE')
            ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Found {len(put_candidates)} F&O put candidates after filtering.")
            for stock in put_candidates:
                symbol = stock.get('symbol')
                if not symbol:
                    ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping candidate with missing symbol data.")
                    continue
                if symbol in fno_stocks and symbol not in traded_today:
                    data = live_ohlc_data.get(symbol)
                    if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']):
                        ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Skipping trade for {symbol}. Live data is incomplete or missing. Data: {data}")
                        continue
                    
                    open_price = data.get('open', 0)
                    ltp = data.get('ltp', 0)
                    high = data.get('high', 0)
                    low = data.get('low', 0)
                    volume = data.get('volume', 0)
                    
                    ot_logger.info(
                        f"SCAN_SIGNALS ({self.username}): Checking SELL signal for {symbol} | "
                        f"LTP: {ltp:.2f}, Open: {open_price:.2f}, High: {high:.2f}, Low: {low:.2f}, Volume: {volume}"
                    )

                    if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD:
                        ot_logger.info(f"SCAN_SIGNALS ({self.username}): Condition 1 (Change % < {SHORT_PCT_THRESHOLD*100:.2f}%) not met for {symbol}. Actual: {(ltp - open_price) / open_price * 100:.2f}%")
                        continue

                    open_high_diff_ok = False
                    if open_price > 0:
                        try:
                            open_high_diff_ok = ((high - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                        except Exception:
                            open_high_diff_ok = False

                    # if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 2500:
                    if volume > 2500 and ltp > 500:
                        limits = circuit_limits.get(symbol)
                        if limits and ltp <= limits.get('lower', -float('inf')):
                            ot_logger.warning(f"SCAN_SIGNALS ({self.username}): SELL for {symbol} blocked. Price at lower circuit.")
                            continue
                        ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): All SELL conditions met for {symbol}. Initiating trade.")
                        data['symbol'] = symbol
                        self.initiate_trade(data, 'PE')
                    else:
                        ot_logger.debug(f"SCAN_SIGNALS ({self.username}): SELL conditions not met for {symbol}. "
                                        f"Open==High: {open_price==high}, "
                                        f"LTP<=Low: {ltp<=low}, "
                                        f"Vol>2500: {volume>2500}")

    def initiate_trade(self, stock_data, option_type):
        """Places a new option trade after all conditions are met."""
        underlying_symbol = stock_data['symbol']
        ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

        # FIX: Use the specific entry lock
        if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
            ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
            return

        reservation_id = None
        trade = None

        monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
        if not redis_client.sadd(monitored_key, underlying_symbol):
            ot_logger.info(f"INITIATE_TRADE ({self.username}): {underlying_symbol} is already being monitored. Skipping.")
            self._release_symbol_lock(underlying_symbol, 'entry')
            return

        try:
            ot_logger.info(f"INITIATE_TRADE ({self.username}): Reserving trade slot for {underlying_symbol}...")
            reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
            if not reservation_id:
                ot_logger.warning(f"INITIATE_TRADE ({self.username}): Failed to reserve trade slot. Aborting trade for {underlying_symbol}.")
                return

            ot_logger.info(f"INITIATE_TRADE ({self.username}): Finding best option contract for {underlying_symbol}...")
            option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
            if not option_symbol:
                ot_logger.error(f"INITIATE_TRADE ({self.username}): Could not find a suitable option contract. Aborting trade.")
                self._release_reservation(reservation_id, option_type, underlying_symbol)
                raise ValueError("Could not find a suitable option contract.")

            quantity = lot_size * self.account.option_lots
            ot_logger.info(f"INITIATE_TRADE ({self.username}): Selected contract: {option_symbol}, Lot Size: {lot_size}, Total Quantity: {quantity}")

            if not self._check_liquidity(option_symbol, quantity):
                ot_logger.error(f"INITIATE_TRADE ({self.username}): Trade aborted for {option_symbol} due to failed liquidity check.")
                self._release_reservation(reservation_id, option_type, underlying_symbol)
                return

            if self.account.option_max_lot_size_limit > 0 and lot_size > self.account.option_max_lot_size_limit:
                ot_logger.warning(f"INITIATE_TRADE ({self.username}): Trade for {underlying_symbol} IGNORED. Lot size ({lot_size}) exceeds user limit ({self.account.option_max_lot_size_limit}).")
                self._release_reservation(reservation_id, option_type, underlying_symbol)
                return

            limit_price, required_capital = self._calculate_order_details(option_symbol, lot_size)

            if not self._has_sufficient_capital(required_capital, option_symbol):
                ot_logger.error(f"INITIATE_TRADE ({self.username}): Insufficient capital. Required: {required_capital}, Wallet: {self._get_redis_json(self.wallet_key) or 0}. Aborting trade.")
                raise ValueError("Insufficient capital.")

            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account, symbol=option_symbol, transaction_type='BUY',
                    trade_type='OPTION', quantity=quantity, entry_price=limit_price,
                    status='PENDING_ENTRY', entry_time=timezone.now()
                )
                self._update_account_trade_count(option_type, 1)

            order_id = self.place_order_with_retry(
                exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                quantity=quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
            )

            with transaction.atomic():
                trade.entry_order_id = order_id
                trade.save(update_fields=['entry_order_id'])

            # FIX: CRITICAL - Add pending trade to cache immediately for WS listener to match
            self.open_trades_cache[trade.id] = trade
            ot_logger.info(f"INITIATE_TRADE ({self.username}): Added pending trade {trade.id} ({option_symbol}) to cache. Cache size: {len(self.open_trades_cache)}")

            self._commit_reservation(reservation_id, option_type, underlying_symbol)
            reservation_id = None

            redis_client.sadd(self.traded_symbols_key, underlying_symbol)
            ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}")

        except (ValueError, OrderException, GeneralException) as e:
            trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
            ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
            if trade and trade.id:
                trade.status = 'FAILED'
                trade.save(update_fields=['status'])
            self._update_account_trade_count(option_type, -1)
        finally:
            if reservation_id:
                self._release_reservation(reservation_id, option_type, underlying_symbol)
            redis_client.srem(monitored_key, underlying_symbol)
            # FIX: Release the entry lock
            self._release_symbol_lock(underlying_symbol, 'entry')


    def _check_liquidity(self, symbol, quantity_needed):
        """
        Performs a pre-trade check for liquidity based on depth data from Redis.
        Returns True if liquid enough, False otherwise.
        """
        try:
            live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
            depth = live_ohlc_data.get(symbol, {}).get('depth', {})

            bids = depth.get('buy', [])
            asks = depth.get('sell', [])
            ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): Checking depth for {symbol}. Bids: {len(bids)}, Asks: {len(asks)}")

            if not bids or not asks:
                ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
                if ltp > 0:
                    ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. No depth, but LTP > 0. Proceeding with caution.")
                    return True

                ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. No bids, asks, or live price found.")
                return False

            best_bid = bids[0]['price']
            best_ask = asks[0]['price']
            spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')

            if spread > 0.05:
                ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. High spread: {spread:.2%}")
                return False

            total_ask_quantity = sum(item['quantity'] for item in asks[:5])
            if total_ask_quantity < quantity_needed:
                ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. Insufficient depth: {total_ask_quantity} < {quantity_needed}")
                return False

            ot_logger.info(f"LIQUIDITY_CHECK ({self.username}): PASSED for {symbol}. Spread: {spread:.2%}, Depth: {total_ask_quantity}")
            return True
        except Exception as e:
            ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
            return False

    def _get_exit_limit_price(self, symbol, is_profit_taking):
        """
        Calculates a padded limit price for exits based on exit type.
        """
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')

        if not market_depth or not market_depth[0].get('price'):
            raise ValueError(f"Illiquid contract on exit: {symbol}")

        best_bid_price = market_depth[0]['price']

        if is_profit_taking:
            padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
        else:
            padded_price = best_bid_price

        price = round_to_tick(padded_price)
        ot_logger.debug(f"GET_EXIT_PRICE ({self.username}): For {symbol}, Best Bid: {best_bid_price}, Padded Limit: {price}")
        return price

    def _get_entry_limit_price(self, symbol):
        """
        Uses a padded limit order to ensure an aggressive entry, even during a chase.
        """
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('sell')

        if not market_depth or not market_depth[0].get('price'):
            raise ValueError(f"Illiquid contract on entry chase: {symbol}")

        best_ask_price = market_depth[0]['price']
        padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
        price = round_to_tick(padded_price)
        ot_logger.debug(f"GET_ENTRY_PRICE ({self.username}): For {symbol}, Best Ask: {best_ask_price}, Padded Limit: {price}")
        return price


    def _batch_update_watermarks(self):
        if time.time() - self.last_watermark_update_time > 5:
            trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
            if trades_to_update:
                ot_logger.info(f"WATERMARK_UPDATE ({self.username}): Batch updating high water marks for {len(trades_to_update)} trades.")
                try:
                    AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
                    self.last_watermark_update_time = time.time()
                except Exception as e:
                    ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")


    def _get_redis_json(self, key, default=None):
        try:
            raw = redis_client.get(key)
            return json.loads(raw) if raw else default
        except (redis.RedisError, json.JSONDecodeError, TypeError):
            return default

    def _get_redis_set(self, key):
        try:
            raw_set = redis_client.smembers(key) or set()
            return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
        except redis.RedisError as e:
            ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
            return set()

    def _filter_candidates(self, candidates, option_type):
        if not candidates:
            return []
        ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

        if self.account.option_use_sector_filter:
            key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
            sectors = self._get_redis_json(key, [])
            allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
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

        return candidates

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with tenacity retry logic."""
        log_kwargs = kwargs.copy()
        ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
        try:
            order_id = self.kite.place_order(variety=self.kite.VARIETY_REGULAR, **kwargs)
            ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
            return order_id
        except Exception as e:
            ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
            raise

# Utility function used by _subscribe_open_trade_token
def safe_int(x, default=None):
    """Safely converts input to an integer."""
    try:
        return int(x)
    except Exception:
        try:
            return int(float(x))
        except Exception:
            return default