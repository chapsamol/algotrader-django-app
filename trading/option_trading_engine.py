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

# # # # # # Assuming these models and utilities are available in the project structure
# # # # # from .models import Account, AlgoTrade 
# # # # # from .utils import (
# # # # #     is_market_open, get_kite, get_strike_step, send_telegram_message,
# # # # #     round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
# # # # # )

# # # # # # Initialize logger for options trading module
# # # # # ot_logger = logging.getLogger(__name__)

# # # # # # Global Redis client connection for caching and pub/sub
# # # # # redis_client = get_redis_connection()

# # # # # # --- Timezone Setup ---
# # # # # # Define IST timezone for all date/time operations in Indian market context
# # # # # IST = pytz.timezone('Asia/Kolkata')

# # # # # # --- Constants ---
# # # # # MAX_CHASES = 25
# # # # # DAYS_FOR_EXPIRY_ROLLOVER = 3
# # # # # AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# # # # # ORDER_PADDING_PCT = 0.05 
# # # # # LOCK_TIMEOUT_SECONDS = 10
# # # # # KITE_RATE_LIMIT_PER_SEC = 10
# # # # # RATE_LIMIT_KEY_PREFIX = "kite_rate_limit"
# # # # # INITIAL_ENTRY_BUFFER = 0.10
# # # # # MAX_CHASE_PAUSE_SECONDS = 5 


# # # # # def json_date_converter(o):
# # # # #     """
# # # # #     Converts date objects to ISO 8601 string format for JSON serialization.
# # # # #     This ensures compatibility when storing/retrieving dates in Redis or JSON dumps.
# # # # #     """
# # # # #     ot_logger.debug(f"JSON_DATE_CONVERTER: Input object type: {type(o)}, value: {o}")
# # # # #     if isinstance(o, date):
# # # # #         result = o.isoformat()
# # # # #         ot_logger.debug(f"JSON_DATE_CONVERTER: Converted date {o} to ISO string: {result}")
# # # # #         return result
# # # # #     else:
# # # # #         error_msg = f"Object of type {o.__class__.__name__} is not JSON serializable"
# # # # #         ot_logger.error(f"JSON_DATE_CONVERTER: TypeError raised: {error_msg}")
# # # # #         raise TypeError(error_msg)


# # # # # def cache_nfo_instruments_for_day():
# # # # #     """
# # # # #     Fetches all NFO (Nifty Futures & Options) instruments from the broker API
# # # # #     and caches them in Redis for fast access by trading clients throughout the day.
# # # # #     """
# # # # #     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
# # # # #     try:
# # # # #         ot_logger.debug("NFO_CACHE: Querying for master account...")
# # # # #         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# # # # #         ot_logger.debug(f"NFO_CACHE: Master account query result: {master_account}")
# # # # #         if not master_account:
# # # # #             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
# # # # #             return

# # # # #         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
# # # # #         kite = get_kite(master_account)
# # # # #         ot_logger.debug(f"NFO_CACHE: Kite instance obtained for account: {master_account.id}")
# # # # #         nfo_list = kite.instruments("NFO")
# # # # #         ot_logger.debug(f"NFO_CACHE: Fetched NFO instruments list length: {len(nfo_list)}")

# # # # #         structured_instruments = defaultdict(list)
# # # # #         ot_logger.debug(f"NFO_CACHE: Initial structured_instruments: {dict(structured_instruments)}")
# # # # #         for inst in nfo_list:
# # # # #             ot_logger.debug(f"NFO_CACHE: Processing instrument: {inst}")
# # # # #             if 'expiry' in inst and isinstance(inst['expiry'], date):
# # # # #                 inst['expiry'] = inst['expiry'].isoformat()
# # # # #                 ot_logger.debug(f"NFO_CACHE: Converted expiry date to ISO: {inst['expiry']}")
            
# # # # #             underlying = inst.get('name')
# # # # #             ot_logger.debug(f"NFO_CACHE: Underlying for inst: {underlying}")
# # # # #             if underlying:
# # # # #                 structured_instruments[underlying].append(inst)
# # # # #                 ot_logger.debug(f"NFO_CACHE: Added to structured_instruments[{underlying}]: {inst['tradingsymbol']}")

# # # # #         ot_logger.debug(f"NFO_CACHE: Final structured_instruments keys: {list(structured_instruments.keys())}, total entries: {sum(len(v) for v in structured_instruments.values())}")
# # # # #         if structured_instruments:
# # # # #             cache_data = json.dumps(structured_instruments)
# # # # #             ot_logger.debug(f"NFO_CACHE: JSON serialized data length: {len(cache_data)}")
# # # # #             redis_client.set('nfo_instrument_cache', cache_data, ex=86400)
# # # # #             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
# # # # #         else:
# # # # #             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
# # # # #     except Exception as e:
# # # # #         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# # # # # class OptionsTradingClient:
# # # # #     """
# # # # #     Manages all live options trading logic for a single user account.
# # # # #     *** CRITICAL CHANGE: Only Limit Orders are used for all transactions (Entry, Exit, Chase, Square-off). ***
# # # # #     """
# # # # #     def __init__(self, account):
# # # # #         """
# # # # #         Initializes the trading client for the given account.
# # # # #         """
# # # # #         ot_logger.debug(f"OPTIONS_INIT: Input account ID: {account.id}")
# # # # #         self.account = account
# # # # #         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
# # # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set username: {self.username}")
# # # # #         self.kite = get_kite(account)
# # # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Kite instance obtained")
# # # # #         self.is_running = True
# # # # #         self.lock = threading.Lock()
# # # # #         self.nfo_instruments = {}
# # # # #         self.nfo_lookup_map = {}
# # # # #         self.open_trades_cache = {}
# # # # #         self.last_settings_refresh = time.time()
# # # # #         self.last_watermark_update_time = time.time()
# # # # #         self.MAX_EXIT_CHASE_ATTEMPTS = MAX_CHASES # Now 25
# # # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set MAX_EXIT_CHASE_ATTEMPTS: {self.MAX_EXIT_CHASE_ATTEMPTS}")

# # # # #         # Generate daily Redis keys
# # # # #         today_str = datetime.now(IST).date().isoformat()
# # # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Today string: {today_str}")
# # # # #         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
# # # # #         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
# # # # #         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
# # # # #         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
# # # # #         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
# # # # #         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
# # # # #         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
# # # # #         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
# # # # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Generated Redis keys: wallet={self.wallet_key}, traded={self.traded_symbols_key}, etc.")

# # # # #         # Setup Redis Pub/Sub for order updates
# # # # #         self.redis_pubsub = redis_client.pubsub()
# # # # #         self.order_update_channel = f"order_updates:{self.account.id}"
# # # # #         self.websocket_pubsub_channel = 'subscribe_tokens'
# # # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): PubSub channel: {self.order_update_channel}")

# # # # #         try:
# # # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
# # # # #             if not redis_client: raise ConnectionError("Redis client unavailable.")
# # # # #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Redis client check: OK")
# # # # #             if not all([self.account.option_wallet > 0, self.account.option_lots > 0, self.account.option_max_total_trades > 0]):
# # # # #                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
# # # # #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Account config check: wallet={self.account.option_wallet}, lots={self.account.option_lots}, max_trades={self.account.option_max_total_trades}")
# # # # #             if not self._load_nfo_instruments_from_cache():
# # # # #                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
# # # # #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): NFO load check: OK")
            
# # # # #             self._sync_option_trade_and_pnl_from_db()
# # # # #             self.load_open_trades() # This includes the new logic to sync counts from DB
            
# # # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
# # # # #             self.is_running = False

# # # # #     def _rate_limited_api_call(self, func, *args, **kwargs):
# # # # #         """ Rate limiter for Kite API calls using Redis ZSET sliding window (10 requests/sec). """
# # # # #         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Input func: {func.__name__}, args: {args}, kwargs: {kwargs}")
# # # # #         key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
# # # # #         limit = KITE_RATE_LIMIT_PER_SEC
# # # # #         now = time.time()
# # # # #         window = 1.0
# # # # #         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Rate limit key: {key}, limit: {limit}, window: {window}, now: {now}")
# # # # #         while True:
# # # # #             pipe = redis_client.pipeline()
# # # # #             recent_count = redis_client.zcount(key, now - window, now)
# # # # #             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Recent count in window: {recent_count}")
# # # # #             if recent_count < limit:
# # # # #                 pipe.zadd(key, {str(now): now})
# # # # #                 pipe.zremrangebyscore(key, 0, now - window)
# # # # #                 pipe.expire(key, int(window * 2))
# # # # #                 pipe.execute()
# # # # #                 ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Acquired slot in rate limit window")
# # # # #                 break
# # # # #             else:
# # # # #                 ot_logger.warning(f"RATE_LIMIT ({self.username}): Hit {limit}/sec for {func.__name__}. Backoff 0.1s.")
# # # # #                 time.sleep(0.1)
# # # # #                 now = time.time()
# # # # #         try:
# # # # #             result = func(*args, **kwargs)
# # # # #             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Func {func.__name__} executed successfully, result type: {type(result)}")
# # # # #             return result
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"RATE_LIMITED_CALL ({self.username}): {func.__name__} failed: {e}")
# # # # #             raise

# # # # #     def _rate_limited_place_order(self, **kwargs):
# # # # #         """ Rate-limited wrapper for kite.place_order with retry logic. """
# # # # #         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Input kwargs: {kwargs}")
# # # # #         @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # # # #         def place_with_limit(**kw):
# # # # #             log_kwargs = kw.copy()
# # # # #             ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
# # # # #             try:
# # # # #                 # Ensure it's always a LIMIT order
# # # # #                 current_order_type = kw.get('order_type')
# # # # #                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Current order_type: {current_order_type}")
# # # # #                 if current_order_type != self.kite.ORDER_TYPE_LIMIT:
# # # # #                     error_msg = "Only LIMIT orders are allowed."
# # # # #                     ot_logger.error(f"PLACE_ORDER ({self.username}): Attempted to place non-LIMIT order. Aborting. Error: {error_msg}")
# # # # #                     raise OrderException(error_msg)
                
# # # # #                 order_id = self._rate_limited_api_call(self.kite.place_order, **kw)
# # # # #                 ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
# # # # #                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Order ID type: {type(order_id)}, value: {order_id}")
# # # # #                 return order_id
# # # # #             except Exception as e:
# # # # #                 ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
# # # # #                 raise

# # # # #         result = place_with_limit(**kwargs)
# # # # #         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Final result: {result}")
# # # # #         return result

# # # # #     def _load_nfo_instruments_from_cache(self):
# # # # #         """ Loads pre-cached NFO instruments from Redis and builds a lookup map. """
# # # # #         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
# # # # #         try:
# # # # #             cache_key = 'nfo_instrument_cache'
# # # # #             ot_logger.debug(f"NFO_LOAD ({self.username}): Fetching from Redis key: {cache_key}")
# # # # #             nfo_cache_raw = redis_client.get(cache_key)
# # # # #             ot_logger.debug(f"NFO_LOAD ({self.username}): Raw cache data type: {type(nfo_cache_raw)}, value: {nfo_cache_raw}")
# # # # #             if nfo_cache_raw:
# # # # #                 if isinstance(nfo_cache_raw, bytes): 
# # # # #                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
# # # # #                     ot_logger.debug(f"NFO_LOAD ({self.username}): Decoded bytes to string")
# # # # #                 self.nfo_instruments = json.loads(nfo_cache_raw)
# # # # #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Loaded nfo_instruments keys: {list(self.nfo_instruments.keys())}")
# # # # #                 self.nfo_lookup_map = {}
# # # # #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Initial nfo_lookup_map: {self.nfo_lookup_map}")
# # # # #                 for underlying, contracts in self.nfo_instruments.items():
# # # # #                     ot_logger.debug(f"NFO_LOAD ({self.username}): Processing underlying: {underlying}, contracts count: {len(contracts)}")
# # # # #                     for inst in contracts:
# # # # #                         tradingsymbol = inst.get('tradingsymbol')
# # # # #                         ot_logger.debug(f"NFO_LOAD ({self.username}): Processing inst tradingsymbol: {tradingsymbol}")
# # # # #                         if tradingsymbol:
# # # # #                             token = inst.get('instrument_token') or inst.get('token')
# # # # #                             ot_logger.debug(f"NFO_LOAD ({self.username}): Token for {tradingsymbol}: {token}")
# # # # #                             if token:
# # # # #                                 self.nfo_lookup_map[tradingsymbol] = inst
# # # # #                                 ot_logger.debug(f"NFO_LOAD ({self.username}): Added to lookup_map: {tradingsymbol} -> {inst['name']}")
# # # # #                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
# # # # #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Final nfo_lookup_map size: {len(self.nfo_lookup_map)}")
# # # # #                 return True
# # # # #             else:
# # # # #                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
# # # # #                 return False
# # # # #         except (redis.RedisError, json.JSONDecodeError) as e:
# # # # #             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
# # # # #             return False

# # # # #     def _subscribe_open_trade_token(self, symbol):
# # # # #         """ Publishes the instrument token of a newly opened trade to the FnoTickerManager via Redis Pub/Sub. """
# # # # #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Input symbol: {symbol}")
# # # # #         inst = self.nfo_lookup_map.get(symbol)
# # # # #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Found inst for {symbol}: {inst}")
# # # # #         token = safe_int(inst.get('instrument_token') or inst.get('token')) if inst else None
# # # # #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Extracted token: {token}")
# # # # #         if token:
# # # # #             try:
# # # # #                 pub_data = json.dumps([token])
# # # # #                 ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Publishing data: {pub_data} to channel: {self.websocket_pubsub_channel}")
# # # # #                 redis_client.publish(self.websocket_pubsub_channel, pub_data)
# # # # #                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
# # # # #             except Exception as e:
# # # # #                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
# # # # #         else:
# # # # #             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}.")

# # # # #     def _listen_for_order_updates(self):
# # # # #         """ Dedicated thread for real-time order status updates from Pub/Sub. """
# # # # #         ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Starting listener thread for channel: {self.order_update_channel}")
# # # # #         try:
# # # # #             self.redis_pubsub.subscribe(self.order_update_channel)
# # # # #             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Subscribed to channel")
# # # # #             for message in self.redis_pubsub.listen():
# # # # #                 ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Received message type: {message.get('type')}, data: {message.get('data')}")
# # # # #                 if message['type'] == 'message':
# # # # #                     order_data = json.loads(message['data'])
# # # # #                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Parsed order_data: {order_data}")
# # # # #                     order_id = order_data.get('order_id')
# # # # #                     order_status = order_data.get('status')
# # # # #                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

# # # # #                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
# # # # #                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Found trade_to_reconcile: {trade_to_reconcile.id if trade_to_reconcile else None}")
                    
# # # # #                     if trade_to_reconcile:
# # # # #                         if order_status == 'COMPLETE':
# # # # #                             current_status = trade_to_reconcile.status
# # # # #                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Trade status: {current_status}")
# # # # #                             if current_status == 'PENDING_ENTRY':
# # # # #                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# # # # #                             elif current_status == 'PENDING_EXIT':
# # # # #                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

# # # # #                         elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
# # # # #                             # Trigger chase logic for stuck limit orders
# # # # #                             current_status = trade_to_reconcile.status
# # # # #                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Handling non-complete status {order_status} for trade status {current_status}")
# # # # #                             if current_status == 'PENDING_ENTRY':
# # # # #                                 self._chase_stuck_entry(trade_to_reconcile, order_data)
# # # # #                             elif current_status == 'PENDING_EXIT':
# # # # #                                 self._chase_stuck_exit(trade_to_reconcile)

# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

# # # # #     def _acquire_symbol_lock(self, symbol, lock_type):
# # # # #         """ Acquires a Redis-based distributed lock. """
# # # # #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Attempting to acquire lock for symbol: {symbol}, type: {lock_type}")
# # # # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # # # #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Lock key: {lock_key}")
# # # # #         result = redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)
# # # # #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Set result: {result}")
# # # # #         return result

# # # # #     def _release_symbol_lock(self, symbol, lock_type):
# # # # #         """ Releases the Redis lock. """
# # # # #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Releasing lock for symbol: {symbol}, type: {lock_type}")
# # # # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # # # #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Lock key: {lock_key}")
# # # # #         deleted_count = redis_client.delete(lock_key)
# # # # #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Deleted count: {deleted_count}")

# # # # #     @transaction.atomic
# # # # #     def _chase_stuck_entry(self, trade, order_data):
# # # # #         """ Handles stuck entry by placing a new Padded Limit Order if initial (Best Ask + 0.10) fails. """
# # # # #         ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Input trade ID: {trade.id}, order_data: {order_data}")
# # # # #         if not self._acquire_symbol_lock(trade.id, 'entry'):
# # # # #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Could not acquire lock for trade {trade.id}. Skipping.")
# # # # #             return

# # # # #         try:
# # # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Fetching trade from DB with select_for_update")
# # # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Current trade status: {trade.status}")

# # # # #             if trade.status != 'PENDING_ENTRY': 
# # # # #                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Trade status changed to {trade.status}, returning")
# # # # #                 return
            
# # # # #             # Increment chase count on failure
# # # # #             trade.entry_chase_count = (trade.entry_chase_count or 0) + 1
# # # # #             trade.save(update_fields=['entry_chase_count'])
# # # # #             chase_count = trade.entry_chase_count
# # # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Incremented entry_chase_count to {chase_count}")

# # # # #             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
# # # # #                 self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry failed after max chases ({chase_count}).")
# # # # #                 ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed after max chases. Rolled back.")
# # # # #                 return
            
# # # # #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Entry for {trade.symbol} failed. Initiating Padded Limit chase attempt {chase_count}.")

# # # # #             # 1. Cancel previous order (if possible)
# # # # #             if trade.entry_order_id:
# # # # #                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Attempting to cancel previous order ID: {trade.entry_order_id}")
# # # # #                 try:
# # # # #                     self._rate_limited_api_call(self.kite.cancel_order, trade.entry_order_id)
# # # # #                     ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Cancelled previous order successfully")
# # # # #                 except Exception as cancel_e:
# # # # #                     ot_logger.warning(f"CHASE_STUCK_ENTRY ({self.username}): Failed to cancel previous order: {cancel_e}")

# # # # #             # 2. Calculate new Padded Limit Price (aggressive 5% pad)
# # # # #             limit_price = self._get_padded_entry_price(trade.symbol)
# # # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Calculated padded entry price: {limit_price}")
            
# # # # #             # 3. Place new Padded Limit Order
# # # # #             new_order_id = self._rate_limited_place_order(
# # # # #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # # #                 tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
# # # # #                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # # #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
# # # # #             )
# # # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Placed new order ID: {new_order_id}")

# # # # #             # 4. Update DB with new order ID
# # # # #             trade.entry_order_id = new_order_id
# # # # #             trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
# # # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Updated DB with new order ID and chase count")

# # # # #             ot_logger.info(f"CHASE_ENTRY ({self.username}): New Padded Limit Entry placed. Attempt: {trade.entry_chase_count}")

# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"CHASE_ENTRY ({self.username}): Error during entry chase: {e}", exc_info=True)
# # # # #             self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Chase order placement failed.")
# # # # #         finally:
# # # # #             self._release_symbol_lock(trade.id, 'entry')
# # # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Released entry lock for trade {trade.id}")

# # # # #     @transaction.atomic
# # # # #     def _chase_stuck_exit(self, trade):
# # # # #         """
# # # # #         *** LIMIT ORDER ONLY CHASE WITH 25-RETRY AND 5S PAUSE ***
# # # # #         Chases a stuck exit order by cancelling the original and placing a new Padded Limit Order.
# # # # #         If max chases (25) are reached, it pauses for 5s and resets the count for a full retry cycle.
# # # # #         """
# # # # #         ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Input trade ID: {trade.id}")
# # # # #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# # # # #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping chase.")
# # # # #             return

# # # # #         try:
# # # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Fetching trade from DB with select_for_update")
# # # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current trade status: {trade.status}")

# # # # #             if trade.status != 'PENDING_EXIT': 
# # # # #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Trade status changed to {trade.status}, returning")
# # # # #                 return

# # # # #             chase_count = trade.exit_chase_count or 0
# # # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current exit_chase_count: {chase_count}")

# # # # #             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
# # # # #                 ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({self.MAX_EXIT_CHASE_ATTEMPTS}) reached for {trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
# # # # #                 time.sleep(MAX_CHASE_PAUSE_SECONDS)
# # # # #                 chase_count = 0
# # # # #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Reset chase_count to 0 after pause")
            
# # # # #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

# # # # #             # 1. Cancel the previous failed order (if not already cancelled by broker)
# # # # #             if trade.exit_order_id:
# # # # #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Attempting to cancel previous order ID: {trade.exit_order_id}")
# # # # #                 try:
# # # # #                     self._rate_limited_api_call(self.kite.cancel_order, trade.exit_order_id)
# # # # #                     ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Cancelled previous order successfully")
# # # # #                 except Exception as cancel_e:
# # # # #                     ot_logger.warning(f"CHASE_STUCK_EXIT ({self.username}): Failed to cancel previous order: {cancel_e}")

# # # # #             # 2. Place new Padded Limit Order (aggressive padding for exit fill)
# # # # #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# # # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Exit transaction_type: {exit_transaction_type}")
# # # # #             exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=True)
# # # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Calculated exit price: {exit_price}")
            
# # # # #             new_order_id = self._rate_limited_place_order(
# # # # #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # # #                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # # #                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # # #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# # # # #             )
# # # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Placed new order ID: {new_order_id}")

# # # # #             # 3. Update DB with new order ID and increment chase count
# # # # #             trade.exit_order_id = new_order_id
# # # # #             trade.exit_chase_count = chase_count + 1
# # # # #             trade.save(update_fields=['exit_order_id', 'exit_chase_count'])
# # # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Updated DB with new order ID and chase count: {trade.exit_chase_count}")

# # # # #             ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {trade.exit_chase_count}")
            
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
# # # # #         finally:
# # # # #             self._release_symbol_lock(trade.id, 'exit')
# # # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Released exit lock for trade {trade.id}")

# # # # #     def _fallback_poll_exit(self, trade_id):
# # # # #         """ Fallback polling thread for exit orders (Limit Order Chase only). """
# # # # #         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Starting poll for trade ID: {trade_id}, max iterations: 15")
# # # # #         for iteration in range(15):
# # # # #             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Iteration {iteration + 1}")
# # # # #             time.sleep(2)
# # # # #             try:
# # # # #                 trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # # #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Fetched trade status: {trade.status}")
# # # # #                 if trade.status != 'PENDING_EXIT': 
# # # # #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Status changed to {trade.status}, returning")
# # # # #                     return
# # # # #                 order_id = trade.exit_order_id
# # # # #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order ID: {order_id}")
# # # # #                 if not order_id: 
# # # # #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): No order ID, returning")
# # # # #                     return
# # # # #                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# # # # #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order history length: {len(order_history)}")
# # # # #                 last_order = order_history[-1] if order_history else None
# # # # #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Last order: {last_order}")
# # # # #                 if last_order:
# # # # #                     status = last_order.get('status')
# # # # #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order status: {status}")
# # # # #                     if status == 'COMPLETE':
# # # # #                         self._reconcile_exit_from_event(trade_id, last_order)
# # # # #                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Reconciled COMPLETE exit")
# # # # #                         return
# # # # #                     elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
# # # # #                         self._chase_stuck_exit(trade)
# # # # #                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Triggered chase for status {status}")
# # # # #                         return
# # # # #             except Exception as e:
# # # # #                 ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")
        
# # # # #         try:
# # # # #             trade = AlgoTrade.objects.get(id=trade_id)
# # # # #             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check - trade status: {trade.status}")
# # # # #             if trade.status == 'PENDING_EXIT':
# # # # #                 ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
# # # # #                 self._chase_stuck_exit(trade)
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

# # # # #     @transaction.atomic
# # # # #     def _reconcile_entry_from_event(self, trade_id, order_data):
# # # # #         """ Reconciles entry on COMPLETE, updates status/watermarks, and resets chase count. """
# # # # #         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
# # # # #         if not self._acquire_symbol_lock(trade_id, 'entry'):
# # # # #             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # # # #             return
# # # # #         trade = None
# # # # #         try:
# # # # #             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
# # # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # # #             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
# # # # #             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_ENTRY':
# # # # #                 filled_quantity = order_data.get('filled_quantity', 0)
# # # # #                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Filled quantity: {filled_quantity}")
# # # # #                 if filled_quantity > 0:
# # # # #                     trade.status = 'OPEN'
# # # # #                     trade.entry_price = order_data['average_price']
# # # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Set entry_price: {trade.entry_price}")
# # # # #                     trade.quantity = filled_quantity
# # # # #                     trade.high_water_mark = trade.entry_price
# # # # #                     trade.low_water_mark = trade.entry_price
# # # # #                     trade.entry_chase_count = 0 # Reset on successful fill
# # # # #                     trade.save()
# # # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Saved trade updates, status: OPEN")
# # # # #                     self.open_trades_cache[trade.id] = trade
# # # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added to open_trades_cache, size now: {len(self.open_trades_cache)}")
# # # # #                     redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# # # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added symbol to monitored: {trade.symbol}")
# # # # #                     self._subscribe_open_trade_token(trade.symbol)
# # # # #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetched live_nfo_ohlc_data keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}")
# # # # #                     if live_nfo_ohlc_data:
# # # # #                         ltp_data = live_nfo_ohlc_data.get(trade.symbol)
# # # # #                         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
# # # # #                         if ltp_data and ltp_data.get('ltp', 0) > 0:
# # # # #                             self.check_exit_conditions(trade, ltp_data)
# # # # #                             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Checked exit conditions with LTP: {ltp_data.get('ltp')}")
# # # # #         except AlgoTrade.DoesNotExist: 
# # # # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found.")
# # # # #         except Exception as e: 
# # # # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
# # # # #         finally:
# # # # #             if trade: 
# # # # #                 self._release_symbol_lock(trade.id, 'entry')
# # # # #                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Released entry lock for {trade.id}")

# # # # #     @transaction.atomic
# # # # #     def _reconcile_exit_from_event(self, trade_id, order_data):
# # # # #         """ Reconciles exit on COMPLETE, calculates P&L, removes from cache, and resets chase count. """
# # # # #         ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
# # # # #         if not self._acquire_symbol_lock(trade_id, 'exit'):
# # # # #             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # # # #             return
# # # # #         trade = None
# # # # #         try:
# # # # #             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
# # # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # # #             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
# # # # #             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_EXIT':
# # # # #                 trade.status = 'CLOSED'
# # # # #                 trade.exit_price = order_data['average_price']
# # # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Set exit_price: {trade.exit_price}")
# # # # #                 trade.exit_time = timezone.now()
# # # # #                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# # # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Calculated PNL: {pnl}")
# # # # #                 trade.pnl = pnl
# # # # #                 trade.exit_chase_count = 0 # Reset on successful fill
# # # # #                 trade.save()
# # # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Saved trade updates, status: CLOSED, PNL: {pnl}")
# # # # #                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
# # # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Incremented daily PNL key by {pnl}")
# # # # #                 self.open_trades_cache.pop(trade.id, None)
# # # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from open_trades_cache, size now: {len(self.open_trades_cache)}")
# # # # #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)
# # # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed symbol from monitored: {trade.symbol}")
# # # # #                 redis_client.srem(self.exiting_trades_key, trade.id)
# # # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from exiting_trades_key")
# # # # #                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol}.")

# # # # #             elif order_data.get('status') in ['REJECTED', 'CANCELLED'] and trade.status == 'PENDING_EXIT':
# # # # #                 ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
# # # # #                 self._chase_stuck_exit(trade)
# # # # #         except AlgoTrade.DoesNotExist: 
# # # # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
# # # # #         except Exception as e: 
# # # # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
# # # # #         finally:
# # # # #             if trade: 
# # # # #                 self._release_symbol_lock(trade.id, 'exit')
# # # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Released exit lock for {trade.id}")

# # # # #     def _handle_failed_placement(self, trade, option_type, reason=""):
# # # # #         """ Rolls back a failed trade placement. """
# # # # #         ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Input trade ID: {trade.id if trade else None}, option_type: {option_type}, reason: {reason}")
# # # # #         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
# # # # #         try:
# # # # #             if trade and trade.id:
# # # # #                 trade.status = 'FAILED'
# # # # #                 trade.save()
# # # # #                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Updated trade status to FAILED in DB")
# # # # #             self._update_account_trade_count(option_type, -1)
# # # # #             ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Decremented trade count for {option_type}")
            
# # # # #             # --- Blacklist symbol immediately on any failure ---
# # # # #             if trade and trade.symbol:
# # # # #                 import re
# # # # #                 match = re.match(r'([A-Z]+)', trade.symbol)
# # # # #                 underlying_symbol = match.group(1) if match else trade.symbol
# # # # #                 redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # # # #                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Blacklisted underlying symbol {underlying_symbol} for the day.")
# # # # #             # --- END Blacklist ---

# # # # #         except Exception as e:
# # # # #             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# # # # #     def auto_square_off(self):
# # # # #         """ Squares off all open positions using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
# # # # #         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions with Limit Orders.")
# # # # #         open_trades_list = list(self.open_trades_cache.values())
# # # # #         ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Open trades count: {len(open_trades_list)}")
# # # # #         for trade in open_trades_list:
# # # # #             ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
# # # # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # # # #                 ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Triggering exit for trade {trade.id}")
# # # # #                 self.exit_trade(trade, "Auto Square-Off - LIMIT ONLY")

# # # # #     def check_for_expiry_day_exit(self, live_ohlc_data):
# # # # #         """ Checks for expiry day and auto-squares off using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
# # # # #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}")
# # # # #         today = datetime.now(IST).date()
# # # # #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Today date: {today}")
# # # # #         open_trades_list = list(self.open_trades_cache.values())
# # # # #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Open trades count: {len(open_trades_list)}")
# # # # #         for trade in open_trades_list:
# # # # #             ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
# # # # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # # # #                 contract_details = self.nfo_lookup_map.get(trade.symbol)
# # # # #                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Contract details for {trade.symbol}: {contract_details}")
# # # # #                 if not contract_details: 
# # # # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No contract details, continue")
# # # # #                     continue

# # # # #                 expiry_date_str = contract_details.get('expiry')
# # # # #                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Expiry date str: {expiry_date_str}")
# # # # #                 if not expiry_date_str: 
# # # # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No expiry str, continue")
# # # # #                     continue

# # # # #                 try:
# # # # #                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
# # # # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Parsed expiry date: {expiry_date}")
# # # # #                 except ValueError: 
# # # # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): ValueError parsing expiry, continue")
# # # # #                     continue
                
# # # # #                 if expiry_date == today:
# # # # #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off with Limit Order.")
# # # # #                     self.exit_trade(trade, "Expiry Day Square-Off - LIMIT ONLY")

# # # # #     def run(self):
# # # # #         """ Main trading loop. """
# # # # #         ot_logger.debug(f"RUN ({self.username}): Starting run loop, is_running: {self.is_running}")
# # # # #         if not self.is_running:
# # # # #             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
# # # # #             return

# # # # #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# # # # #         order_listener_thread.start()
# # # # #         ot_logger.debug(f"RUN ({self.username}): Started order listener thread")

# # # # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
# # # # #         while self.is_running:
# # # # #             try:
# # # # #                 self.refresh_settings_periodically()
# # # # #                 if not self.account.is_option_trading_active:
# # # # #                     ot_logger.debug(f"RUN ({self.username}): Trading not active, sleep 60s")
# # # # #                     time.sleep(60); continue

# # # # #                 now_ist = datetime.now(IST)
# # # # #                 ot_logger.debug(f"RUN ({self.username}): Current IST time: {now_ist}")
# # # # #                 is_trading_day = now_ist.weekday() < 5
# # # # #                 ot_logger.debug(f"RUN ({self.username}): Is trading day: {is_trading_day}")
                
# # # # #                 if is_trading_day:
# # # # #                     current_time = now_ist.time()
# # # # #                     ot_logger.debug(f"RUN ({self.username}): Current time: {current_time}")
# # # # #                     if current_time >= AUTO_SQUARE_OFF_TIME: 
# # # # #                         ot_logger.debug(f"RUN ({self.username}): Time >= square off {AUTO_SQUARE_OFF_TIME}, triggering auto square off")
# # # # #                         self.auto_square_off()

# # # # #                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
# # # # #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# # # # #                     ot_logger.debug(f"RUN ({self.username}): Fetched live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, nfo keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}, circuit keys: {list(circuit_limits.keys())}")
# # # # #                     if live_ohlc_data and live_nfo_ohlc_data:
# # # # #                         self.check_for_expiry_day_exit(live_ohlc_data)
# # # # #                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
# # # # #                     start_time = self.account.option_trading_start_time
# # # # #                     end_time = self.account.option_trading_end_time
# # # # #                     ot_logger.debug(f"RUN ({self.username}): Trading window: {start_time} to {end_time}")
# # # # #                     if current_time >= start_time and current_time <= end_time:
# # # # #                         ot_logger.debug(f"RUN ({self.username}): Within trading window, scanning for signals")
# # # # #                         if live_ohlc_data:
# # # # #                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

# # # # #                 loop_interval = getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1)
# # # # #                 ot_logger.debug(f"RUN ({self.username}): Sleeping for {loop_interval}s")
# # # # #                 time.sleep(loop_interval)

# # # # #             except TokenException as e:
# # # # #                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
# # # # #                 self.is_running = False
# # # # #             except Exception as e:
# # # # #                 # Catch the tenacity RetryError and stop the thread gracefully
# # # # #                 if "RetryError" in str(e):
# # # # #                      ot_logger.error(f"RUN_LOOP ({self.username}): CRITICAL RETRY ERROR. Stopping thread to prevent resource overuse. Error: {e}")
# # # # #                      self.is_running = False
# # # # #                 else:
# # # # #                     ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
# # # # #                     time.sleep(5)
                
# # # # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

# # # # #     def refresh_settings_periodically(self):
# # # # #         """ Refreshes account settings from DB every 60 seconds. """
# # # # #         current_time = time.time()
# # # # #         time_since_refresh = current_time - self.last_settings_refresh
# # # # #         ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Time since last refresh: {time_since_refresh}s")
# # # # #         if time_since_refresh > 60:
# # # # #             self.account.refresh_from_db()
# # # # #             ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Refreshed account from DB, new wallet: {self.account.option_wallet}")
# # # # #             self.last_settings_refresh = current_time

# # # # #     def _sync_option_trade_and_pnl_from_db(self):
# # # # #         """ Syncs daily trade counts and realized P&L from DB to Redis on startup or day change. """
# # # # #         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
# # # # #         today = datetime.now(IST).date()
# # # # #         ot_logger.debug(f"SYNC ({self.username}): Today: {today}")
# # # # #         self.account.refresh_from_db()
# # # # #         ot_logger.debug(f"SYNC ({self.username}): Refreshed account, last_trade_date: {self.account.option_last_trade_date}")

# # # # #         if self.account.option_last_trade_date != today:
# # # # #             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
# # # # #             self.account.option_last_trade_date = today
# # # # #             self.account.option_call_trades_today = 0
# # # # #             self.account.option_put_trades_today = 0
# # # # #             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
# # # # #             ot_logger.debug(f"SYNC ({self.username}): Saved DB updates for new day")
# # # # #             keys_to_delete = [self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key]
# # # # #             redis_client.delete(*keys_to_delete)
# # # # #             ot_logger.debug(f"SYNC ({self.username}): Deleted Redis keys: {keys_to_delete}")
# # # # #             redis_client.set(self.daily_pnl_key, 0, ex=86400)
# # # # #             ot_logger.debug(f"SYNC ({self.username}): Set daily_pnl_key to 0")
# # # # #         else:
# # # # #             today_start = IST.localize(datetime.combine(today, dt_time.min))
# # # # #             ot_logger.debug(f"SYNC ({self.username}): Today start: {today_start}")
            
# # # # #             # Count CLOSED trades to get realized PNL
# # # # #             closed_trades = AlgoTrade.objects.filter(
# # # # #                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
# # # # #             )
# # # # #             closed_pnl = sum(t.pnl for t in closed_trades if t.pnl is not None)
# # # # #             ot_logger.debug(f"SYNC ({self.username}): Queried closed trades count: {closed_trades.count()}, total PNL: {closed_pnl}")
# # # # #             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
# # # # #             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

# # # # #         # FIX: Ensure trade counts accurately reflect all PENDING/OPEN trades + CLOSED trades 
# # # # #         # by recalculating based on DB for the current day.
# # # # #         today_start_dt = IST.localize(datetime.combine(today, dt_time.min))
# # # # #         all_day_trades = AlgoTrade.objects.filter(account=self.account, trade_type='OPTION', entry_time__gte=today_start_dt)
        
# # # # #         call_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='CE').count()
# # # # #         put_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='PE').count()

# # # # #         pipe = redis_client.pipeline()
# # # # #         today_str = today.isoformat()
        
# # # # #         # Override Redis counter with accurate DB count
# # # # #         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:CE", call_trades_today)
# # # # #         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:PE", put_trades_today)
        
# # # # #         # Also update the Account DB fields to reflect the calculated count
# # # # #         self.account.option_call_trades_today = call_trades_today
# # # # #         self.account.option_put_trades_today = put_trades_today
# # # # #         self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
        
# # # # #         ot_logger.info(f"SYNC ({self.username}): FINAL SYNC - CE Trades: {call_trades_today}, PE Trades: {put_trades_today}")
        
# # # # #         pipe.setnx(self.wallet_key, self.account.option_wallet)
# # # # #         pipe.expire(self.wallet_key, 86400)
# # # # #         pipe.execute()
# # # # #         ot_logger.debug(f"SYNC ({self.username}): Executed pipeline for trade counts and wallet")

# # # # #     def load_open_trades(self):
# # # # #         """ Loads all open/pending trades from DB into the in-memory cache on startup. """
# # # # #         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Querying DB for open/pending trades")
# # # # #         # Only load trades that are still logically active
# # # # #         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
# # # # #         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Queried trades count: {open_trades.count()}")
# # # # #         self.open_trades_cache = {}
# # # # #         for trade in open_trades:
# # # # #             ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}, symbol: {trade.symbol}")
# # # # #             if trade.status == 'OPEN' and not trade.high_water_mark:
# # # # #                 trade.high_water_mark = trade.entry_price
# # # # #                 ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Set high_water_mark to entry_price: {trade.high_water_mark}")
# # # # #             self.open_trades_cache[trade.id] = trade
            
# # # # #             # Also add to monitored and exiting sets based on status
# # # # #             if trade.status == 'OPEN':
# # # # #                  redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# # # # #                  self._subscribe_open_trade_token(trade.symbol)
# # # # #             elif trade.status == 'PENDING_EXIT':
# # # # #                  redis_client.sadd(self.exiting_trades_key, trade.id)

# # # # #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

# # # # #     def _find_best_option_contract(self, stock_data, option_type):
# # # # #         """ Selects the best option contract (CE/PE) for the underlying. """
# # # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Input stock_data: {stock_data}, option_type: {option_type}")
# # # # #         underlying_symbol = stock_data['symbol']
# # # # #         ltp = stock_data['ltp']
# # # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Underlying: {underlying_symbol}, LTP: {ltp}")
# # # # #         contracts = self.nfo_instruments.get(underlying_symbol, [])
# # # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Available contracts for underlying: {len(contracts)}")
# # # # #         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
# # # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Filtered contracts (type={option_type}): {len(contracts)}")
# # # # #         if not contracts:  
# # # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No contracts found, returning None")
# # # # #             return None, None

# # # # #         today = datetime.now(IST).date()
# # # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Today: {today}")
# # # # #         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))
# # # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): All unique expiries: {all_expiries}")

# # # # #         selected_expiry = None
# # # # #         for expiry in all_expiries:
# # # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Checking expiry: {expiry}")
# # # # #             if expiry >= today:
# # # # #                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
# # # # #                 ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts at expiry: {len(contracts_at_expiry)}")
# # # # #                 if contracts_at_expiry:
# # # # #                     days_to_expiry = (expiry - today).days
# # # # #                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Days to expiry: {days_to_expiry}")
# # # # #                     if expiry == today and days_to_expiry <= DAYS_FOR_EXPIRY_ROLLOVER:
# # # # #                         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Skipping due to rollover days")
# # # # #                         continue
# # # # #                     selected_expiry = expiry
# # # # #                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected expiry: {selected_expiry}")
# # # # #                     break
        
# # # # #         if not selected_expiry:  
# # # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No valid expiry selected, returning None")
# # # # #             return None, None
        
# # # # #         selected_expiry_str = selected_expiry.isoformat()
# # # # #         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
# # # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts for selected expiry: {len(contracts_for_expiry)}")
        
# # # # #         strike_step = get_strike_step(ltp)
# # # # #         strike_pct = self.account.option_strike_percentage / 100.0
# # # # #         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
# # # # #         target_strike = round(target_price / strike_step) * strike_step
# # # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Strike step: {strike_step}, pct: {strike_pct}, target_price: {target_price}, target_strike: {target_strike}")
        
# # # # #         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
# # # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Best match strike diff: {abs(best_match.get('strike', float('inf')) - target_strike) if best_match else 'None'}")
# # # # #         if best_match:
# # # # #             lot_size = best_match.get('lot_size') or 1
# # # # #             tradingsymbol = best_match.get('tradingsymbol')
# # # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected tradingsymbol: {tradingsymbol}, lot_size: {lot_size}")
# # # # #             return tradingsymbol, int(lot_size)
# # # # #         else:
# # # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No best match, returning None")
# # # # #             return None, None

# # # # #     def _get_initial_entry_price(self, option_symbol):
# # # # #         """ 
# # # # #         CRITICAL FIX: Calculates the initial limit price for entry using **Best Ask Price**
# # # # #         from market depth + a small buffer (INITIAL_ENTRY_BUFFER, 0.10) to ensure the 
# # # # #         LIMIT order is immediately aggressive enough to execute at the best available price.
# # # # #         This fixes the stuck PENDING_ENTRY issue caused by using potentially stale LTP.
# # # # #         """
# # # # #         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
        
# # # # #         live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        
# # # # #         # 1. Get Best Ask Price from Depth (Sell side)
# # # # #         market_depth = live_nfo_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# # # # #         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")
# # # # #         best_ask_price = market_depth[0]['price'] if market_depth and market_depth[0].get('price') else 0

# # # # #         if best_ask_price <= 0:
# # # # #             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Best Ask Price is zero/missing. Attempting LTP fallback.")
            
# # # # #             # 2. Fallback to LTP if Best Ask is unavailable
# # # # #             ltp = get_option_ltp(
# # # # #                 self.account, 
# # # # #                 option_symbol, 
# # # # #                 self.nfo_lookup_map, 
# # # # #                 live_nfo_ohlc_data
# # # # #             )
# # # # #             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): LTP fallback price: {ltp}")

# # # # #             if ltp <= 0:
# # # # #                 error_msg = f"Cannot determine initial entry price for {option_symbol}. Best Ask, LTP, and depth are zero/missing."
# # # # #                 ot_logger.error(f"GET_INITIAL_ENTRY_PRICE ({self.username}): {error_msg}")
# # # # #                 raise ValueError(error_msg)
            
# # # # #             # If LTP is the only available price, use LTP + buffer
# # # # #             price = ltp + INITIAL_ENTRY_BUFFER
# # # # #             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Using LTP + buffer: {price} as aggressive entry (Best Ask unavailable).")
# # # # #         else:
# # # # #             # 3. Use Best Ask Price + buffer for an immediate fill
# # # # #             # Setting limit price higher than the best ask ensures immediate fill at the best ask price.
# # # # #             price = best_ask_price + INITIAL_ENTRY_BUFFER
# # # # #             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Price = Best Ask ({best_ask_price}) + buffer ({INITIAL_ENTRY_BUFFER}) = {price}")
            
# # # # #         limit_price = round_to_tick(price)
# # # # #         ot_logger.info(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Final entry Limit Price calculated: {limit_price}")
# # # # #         return limit_price

# # # # #     def _get_padded_entry_price(self, option_symbol):
# # # # #         """ 
# # # # #         Calculates padded limit price for entry chases (Best Ask + aggressive padding). 
# # # # #         The padding is aggressive (5%) to maximize fill chance on subsequent attempts.
# # # # #         """
# # # # #         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
# # # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# # # # #         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")

# # # # #         if not market_depth or not market_depth[0].get('price'):
# # # # #             error_msg = f"Illiquid contract on entry chase: {option_symbol} - no Best Ask. Falling back to LTP for aggressive padding."
# # # # #             ot_logger.error(f"GET_PADDED_ENTRY_PRICE ({self.username}): {error_msg}")
            
# # # # #             # Fallback to LTP if Best Ask is unavailable (e.g., market depth vanished)
# # # # #             ltp = live_ohlc_data.get(option_symbol, {}).get('ltp', 0)
# # # # #             if ltp > 0:
# # # # #                 best_ask_price = ltp # Use LTP as a base for aggressive calculation
# # # # #                 ot_logger.warning(f"GET_PADDED_ENTRY_PRICE ({self.username}): Using LTP {ltp} as base for 5% padding.")
# # # # #             else:
# # # # #                 raise ValueError("Cannot determine entry chase price. No Best Ask or LTP available.")
# # # # #         else:
# # # # #             best_ask_price = market_depth[0]['price']
        
# # # # #         # Aggressive padding (5%)
# # # # #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# # # # #         limit_price = round_to_tick(padded_price)
        
# # # # #         ot_logger.info(f"GET_PADDED_ENTRY_PRICE ({self.username}): Chase entry Limit Price calculated: {limit_price} (Base Price: {best_ask_price})")
# # # # #         return limit_price

# # # # #     def _calculate_order_details(self, option_symbol, lot_size):
# # # # #         """ Calculates required capital based on market price. """
# # # # #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Input option_symbol: {option_symbol}, lot_size: {lot_size}")
# # # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# # # # #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Market depth sell: {market_depth}")

# # # # #         if market_depth and market_depth[0].get('price'):
# # # # #             best_price = market_depth[0]['price']
# # # # #             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Best price from depth: {best_price}")
# # # # #         else:
# # # # #             # FIX: Pass correct arguments for API fallback
# # # # #             ltp = get_option_ltp(
# # # # #                 self.account,
# # # # #                 option_symbol,
# # # # #                 self.nfo_lookup_map,
# # # # #                 live_ohlc_data
# # # # #             )
# # # # #             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): LTP from get_option_ltp: {ltp}")
# # # # #             if ltp <= 0:
# # # # #                 error_msg = f"Illiquid contract (no depth or LTP): {option_symbol}"
# # # # #                 ot_logger.error(f"CALCULATE_ORDER_DETAILS ({self.username}): {error_msg}")
# # # # #                 raise ValueError(error_msg)
# # # # #             best_price = ltp
        
# # # # #         required_capital = best_price * lot_size * self.account.option_lots
# # # # #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Required capital: {best_price} * {lot_size} * {self.account.option_lots} = {required_capital}")
# # # # #         return best_price, required_capital

# # # # #     def _has_sufficient_capital(self, required_capital, symbol):
# # # # #         """ Checks if available wallet balance meets required capital. """
# # # # #         ot_logger.debug(f"HAS_SUFFICIENT_CAPITAL ({self.username}): Input required_capital: {required_capital}, symbol: {symbol}")
# # # # #         wallet_val = float(redis_client.get(self.wallet_key) or 0)
# # # # #         has_capital = wallet_val >= required_capital
# # # # #         ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
# # # # #         return has_capital

# # # # #     def _reserve_trade_slot(self, option_type, underlying_symbol):
# # # # #         """ Atomically reserves a trade slot using Lua script in Redis. """
# # # # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Input option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# # # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # # #         today_str = datetime.now(IST).date().isoformat()
# # # # #         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# # # # #         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
# # # # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): res_key: {res_key}, count_key: {count_key}, max_trades: {max_trades}")
        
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
# # # # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Generated reservation_id: {reservation_id}")
# # # # #         result = bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id))
# # # # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Lua eval result: {result}")
# # # # #         if result:
# # # # #             return reservation_id
# # # # #         else:
# # # # #             return None

# # # # #     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
# # # # #         """ Commits a reservation by removing from pending set and incrementing committed count. """
# # # # #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# # # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # # #         today_str = datetime.now(IST).date().isoformat()
# # # # #         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# # # # #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): res_key: {res_key}, count_key: {count_key}")
        
# # # # #         lua_script = """
# # # # #         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
# # # # #             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
# # # # #         end; return 0
# # # # #         """
# # # # #         result = bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id))
# # # # #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Lua eval result: {result}")
# # # # #         if result:
# # # # #             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

# # # # #     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
# # # # #         """ Releases a pending reservation on failure. """
# # # # #         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# # # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # # #         removed = redis_client.srem(res_key, reservation_id)
# # # # #         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): SREM result: {removed}")
# # # # #         if removed:
# # # # #             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

# # # # #     def _safe_decr_trade_count(self, option_type):
# # # # #         """ Safely decrements Redis trade count only if >0. """
# # # # #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Input option_type: {option_type}")
# # # # #         today_str = datetime.now(IST).date().isoformat()
# # # # #         key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# # # # #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Key: {key}")
# # # # #         lua_result = redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)
# # # # #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Lua result: {lua_result}")

# # # # #     @transaction.atomic
# # # # #     def _update_account_trade_count(self, option_type, increment):
# # # # #         """ Updates DB trade counts atomically with select_for_update. """
# # # # #         ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Input option_type: {option_type}, increment: {increment}")
# # # # #         try:
# # # # #             acc = Account.objects.select_for_update().get(id=self.account.id)
# # # # #             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Fetched account, current CE: {acc.option_call_trades_today}, PE: {acc.option_put_trades_today}")
# # # # #             if option_type == 'CE':
# # # # #                 acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
# # # # #                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New CE count: {acc.option_call_trades_today}")
# # # # #             else:
# # # # #                 acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
# # # # #                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New PE count: {acc.option_put_trades_today}")
# # # # #             acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
# # # # #             self.account = acc
# # # # #             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Saved updates")
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")

# # # # #     def exit_trade(self, trade, reason="", exit_order_type=None):
# # # # #         """ Places an exit order (STRICTLY LIMIT) for a trade. *** NO MARKET ORDERS *** """
# # # # #         ot_logger.debug(f"EXIT_TRADE ({self.username}): Input trade ID: {trade.id}, reason: {reason}, exit_order_type: {exit_order_type}")
# # # # #         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
# # # # #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# # # # #             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
# # # # #             return

# # # # #         try:
# # # # #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# # # # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
# # # # #             with transaction.atomic():
# # # # #                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Fetched trade status: {trade_to_update.status}")
# # # # #                 if trade_to_update.status != 'OPEN':
# # # # #                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
# # # # #                     return
                
# # # # #                 # Use Padded Limit Order for all exits (SL, Target, Auto Square-off)
# # # # #                 is_profit_taking = ("Target" in reason)
# # # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Is profit taking: {is_profit_taking}")
# # # # #                 exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
# # # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Calculated exit price: {exit_price}")
                
# # # # #                 order_id = self._rate_limited_place_order(
# # # # #                     variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # # #                     tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # # #                     quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # # #                     order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# # # # #                 )
# # # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Placed exit order ID: {order_id}")

# # # # #                 trade_to_update.status = 'PENDING_EXIT'
# # # # #                 trade_to_update.exit_order_id = order_id
# # # # #                 trade_to_update.exit_chase_count = 1 # Start chase count
# # # # #                 trade_to_update.save()
# # # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Updated DB status to PENDING_EXIT, chase count: 1")
                
# # # # #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# # # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Added to exiting_trades_key")
# # # # #                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED (LIMIT) for {trade.symbol} ({reason}), Order ID: {order_id}")
            
# # # # #             fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_to_update.id,), daemon=True)
# # # # #             fallback_thread.start()
# # # # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Started fallback poll thread")
# # # # #         except AlgoTrade.DoesNotExist:
# # # # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
# # # # #             self.open_trades_cache.pop(trade.id, None)
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# # # # #             redis_client.srem(self.exiting_trades_key, trade.id)
# # # # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Removed from exiting_trades_key on error")
# # # # #         finally:
# # # # #             self._release_symbol_lock(trade.id, 'exit')
# # # # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Released exit lock")

# # # # #     def monitor_and_manage_trades(self, live_quotes):
# # # # #         """ Monitors all open trades for exit conditions. """
# # # # #         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Input live_quotes keys: {list(live_quotes.keys()) if live_quotes else []}")
# # # # #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # # # #         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Open trades count: {len(open_trades)}")
# # # # #         if not open_trades: 
# # # # #             ot_logger.debug(f"MONITOR_TRADES ({self.username}): No open trades, returning")
# # # # #             return

# # # # #         for trade in open_trades:
# # # # #             ltp_data = live_quotes.get(trade.symbol)
# # # # #             ot_logger.debug(f"MONITOR_TRADES ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
# # # # #             if ltp_data and ltp_data['ltp'] > 0:
# # # # #                 self.check_exit_conditions(trade, ltp_data)
        
# # # # #         self._batch_update_watermarks()

# # # # #     def check_exit_conditions(self, trade, ltp_data):
# # # # #         """ Evaluates exit conditions (Target, SL, Trailing SL). """
# # # # #         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Input trade ID: {trade.id}, ltp_data: {ltp_data}")
# # # # #         ltp = ltp_data.get('ltp', trade.entry_price)
# # # # #         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP: {ltp}")
# # # # #         if ltp <= 0: 
# # # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP <= 0, returning")
# # # # #             return

# # # # #         exit_triggered = False
# # # # #         reason = ""

# # # # #         if trade.transaction_type == 'BUY':
# # # # #             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
# # # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated high_water_mark: {trade.high_water_mark}")
# # # # #             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
# # # # #             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
# # # # #             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
# # # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): BUY - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")
            
# # # # #             if ltp >= target_price: 
# # # # #                 exit_triggered = True; reason = "Target Hit"
# # # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # # # #             elif ltp <= stop_loss_price: 
# # # # #                 exit_triggered = True; reason = "Stop Loss Hit"
# # # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # # # #             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark: 
# # # # #                 exit_triggered = True; reason = "Trailing SL Hit"
# # # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
# # # # #         else: # SELL
# # # # #             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
# # # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated low_water_mark: {trade.low_water_mark}")
# # # # #             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
# # # # #             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
# # # # #             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)
# # # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): SELL - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")

# # # # #             if ltp <= target_price: 
# # # # #                 exit_triggered = True; reason = "Target Hit"
# # # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # # # #             elif ltp >= stop_loss_price: 
# # # # #                 exit_triggered = True; reason = "Stop Loss Hit"
# # # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # # # #             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark: 
# # # # #                 exit_triggered = True; reason = "Trailing SL Hit"
# # # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
# # # # #         if exit_triggered:
# # # # #             ot_logger.info(f"CHECK_EXIT_CONDITIONS ({self.username}): Exit triggered for {trade.symbol}: {reason}, LTP: {ltp}")
# # # # #             self.exit_trade(trade, reason)

# # # # #     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
# # # # #         """ Scans for new BUY (CE) or SELL (PE) signals. """
# # # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, circuit_limits keys: {list(circuit_limits.keys())}")
# # # # #         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
# # # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): FNO stocks count: {len(fno_stocks)}")
# # # # #         traded_today = self._get_redis_set(self.traded_symbols_key)
# # # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Traded today: {traded_today}")
# # # # #         now_time = datetime.now(IST).time()
# # # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Now time: {now_time}")

# # # # #         today_str = datetime.now(IST).date().isoformat()
# # # # #         call_count_key = f"option_trade_count:{self.account.id}:{today_str}:CE"
# # # # #         put_count_key = f"option_trade_count:{self.account.id}:{today_str}:PE"
        
# # # # #         call_trades_today = int(redis_client.get(call_count_key) or 0)
# # # # #         put_trades_today = int(redis_client.get(put_count_key) or 0)
# # # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE trades today: {call_trades_today}, PE: {put_trades_today}")

# # # # #         total_trades = call_trades_today + put_trades_today
# # # # #         max_total = self.account.option_max_total_trades
# # # # #         if total_trades >= max_total:
# # # # #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached ({total_trades}/{max_total}). No new trades will be placed.")
# # # # #             return

# # # # #         LONG_PCT_THRESHOLD = 0.002
# # # # #         SHORT_PCT_THRESHOLD = -0.002
# # # # #         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008
# # # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Thresholds - LONG: {LONG_PCT_THRESHOLD}, SHORT: {SHORT_PCT_THRESHOLD}, DIFF: {OPEN_LOW_HIGH_MAX_DIFF_PCT}")

# # # # #         # Handle CE (BUY) signals
# # # # #         call_start_time = self.account.option_call_start_time
# # # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE start time: {call_start_time}")
# # # # #         if now_time >= call_start_time and call_trades_today < self.account.option_max_call_trades:
# # # # #             gainers = self._get_redis_json('fno_gainers', [])
# # # # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Gainers count: {len(gainers)}")
# # # # #             call_candidates = self._filter_candidates(gainers, 'CE')
# # # # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered CE candidates: {len(call_candidates)}")
# # # # #             for stock in call_candidates:
# # # # #                 symbol = stock.get('symbol')
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing CE candidate symbol: {symbol}")
# # # # #                 if not symbol or symbol not in fno_stocks or symbol in traded_today:  
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
# # # # #                     continue
# # # # #                 data = live_ohlc_data.get(symbol)
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
# # # # #                 required_keys = ['open', 'low', 'high', 'ltp','volume']
# # # # #                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):  
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
# # # # #                     continue
                
# # # # #                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

# # # # #                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
# # # # #                 if open_price > 0 and pct_change < LONG_PCT_THRESHOLD:  
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} < threshold {LONG_PCT_THRESHOLD}, continue")
# # # # #                     continue
# # # # #                 open_low_diff = (open_price - low) / open_price if open_price > 0 else 0
# # # # #                 open_low_diff_ok = open_low_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-low diff pct: {open_low_diff}, OK: {open_low_diff_ok}")

# # # # #                 condition1 = open_price == low or open_low_diff_ok
# # # # #                 condition2 = ltp >= high
# # # # #                 condition3 = volume > 4000
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==low or diff OK: {condition1}, ltp>=high: {condition2}, vol>4000: {condition3}")
# # # # #                 if condition1 and condition2 and condition3:
# # # # #                     limits = circuit_limits.get(symbol, {})
# # # # #                     upper_limit = limits.get('upper', float('inf'))
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Upper limit for {symbol}: {upper_limit}")
# # # # #                     if ltp >= upper_limit:  
# # # # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} >= upper limit {upper_limit}, continue")
# # # # #                         continue
# # # # #                     data['symbol'] = symbol
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating CE trade")
# # # # #                     self.initiate_trade(data, 'CE')

# # # # #         # Handle PE (SELL) signals
# # # # #         put_start_time = self.account.option_put_start_time
# # # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): PE start time: {put_start_time}")
# # # # #         if now_time >= put_start_time and put_trades_today < self.account.option_max_put_trades:
# # # # #             losers = self._get_redis_json('fno_losers', [])
# # # # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Losers count: {len(losers)}")
# # # # #             put_candidates = self._filter_candidates(losers, 'PE')
# # # # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered PE candidates: {len(put_candidates)}")
# # # # #             for stock in put_candidates:
# # # # #                 symbol = stock.get('symbol')
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing PE candidate symbol: {symbol}")
# # # # #                 if not symbol or symbol not in fno_stocks or symbol in traded_today:  
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
# # # # #                     continue
# # # # #                 data = live_ohlc_data.get(symbol)
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
# # # # #                 required_keys = ['open', 'high', 'low', 'ltp', 'volume']
# # # # #                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):  
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
# # # # #                     continue
                
# # # # #                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

# # # # #                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
# # # # #                 if open_price > 0 and pct_change > SHORT_PCT_THRESHOLD:  
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} > threshold {SHORT_PCT_THRESHOLD}, continue")
# # # # #                     continue
# # # # #                 open_high_diff = (high - open_price) / open_price if open_price > 0 else 0
# # # # #                 open_high_diff_ok = open_high_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-high diff pct: {open_high_diff}, OK: {open_high_diff_ok}")

# # # # #                 # if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 3000:
# # # # #                 condition1 = open_price == high or open_high_diff_ok
# # # # #                 condition2 = volume > 3000
# # # # #                 condition3 = ltp > 300
# # # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==high or diff OK: {condition1}, vol>3000: {condition2}, ltp>300: {condition3}")
# # # # #                 if condition1 and condition2 and condition3:
# # # # #                     limits = circuit_limits.get(symbol, {})
# # # # #                     lower_limit = limits.get('lower', float('-inf'))
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Lower limit for {symbol}: {lower_limit}")
# # # # #                     if ltp <= lower_limit:  
# # # # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} <= lower limit {lower_limit}, continue")
# # # # #                         continue
# # # # #                     data['symbol'] = symbol
# # # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating PE trade")
# # # # #                     self.initiate_trade(data, 'PE')

# # # # #     def initiate_trade(self, stock_data, option_type):
# # # # #         """ 
# # # # #         Full trade initiation flow with initial (Best Ask + 0.10) LIMIT order. 
# # # # #         Ensures atomic trade creation, placement, and state management.
# # # # #         """
# # # # #         underlying_symbol = stock_data['symbol']
# # # # #         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

# # # # #         # CRITICAL CONCURRENCY CONTROL: Acquire a symbol lock immediately.
# # # # #         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
# # # # #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
# # # # #             return

# # # # #         reservation_id = None
# # # # #         trade = None
# # # # #         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
        
# # # # #         # Use Redis monitored set to prevent multiple concurrent attempts on the same underlying
# # # # #         add_result = redis_client.sadd(monitored_key, underlying_symbol)
# # # # #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Added to monitored symbols, result: {add_result}")
        
# # # # #         if not add_result:
# # # # #             self._release_symbol_lock(underlying_symbol, 'entry');  
# # # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Already monitored, releasing lock and returning")
# # # # #             return

# # # # #         try:
# # # # #             # 1. Trade Count Reservation
# # # # #             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
# # # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Reserved slot ID: {reservation_id}")
# # # # #             if not reservation_id:  
# # # # #                 raise ValueError("Failed to reserve trade slot (Max Trades Reached).")

# # # # #             # 2. Contract Selection
# # # # #             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
# # # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Found option_symbol: {option_symbol}, lot_size: {lot_size}")
# # # # #             if not option_symbol:  
# # # # #                 raise ValueError("Could not find a suitable option contract.")

# # # # #             quantity = lot_size * self.account.option_lots
# # # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Quantity: {quantity}")

# # # # #             # 3. Pre-Trade Checks (Liquidity and Max Lot)
# # # # #             if not self._check_liquidity(option_symbol, quantity):  
# # # # #                 raise ValueError("Liquidity check failed.")

# # # # #             max_lot_limit = self.account.option_max_lot_size_limit
# # # # #             if max_lot_limit > 0 and lot_size > max_lot_limit:
# # # # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Lot size ({lot_size}) exceeds user limit ({max_lot_limit}).")
# # # # #                 return

# # # # #             # 4. Price Calculation (FIX: Aggressively uses Best Ask + Buffer)
# # # # #             limit_price = self._get_initial_entry_price(option_symbol) 
# # # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Initial aggressive limit price: {limit_price}")
# # # # #             required_capital = limit_price * quantity  
# # # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Required capital: {required_capital}")
# # # # #             if not self._has_sufficient_capital(required_capital, option_symbol):  
# # # # #                 raise ValueError("Insufficient capital.")

# # # # #             # 5. Create Trade Record (DB Transaction)
# # # # #             with transaction.atomic():
# # # # #                 trade = AlgoTrade.objects.create(
# # # # #                     account=self.account, symbol=option_symbol, transaction_type='BUY',
# # # # #                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
# # # # #                     status='PENDING_ENTRY', entry_time=timezone.now(),
# # # # #                     entry_chase_count=0, exit_chase_count=0
# # # # #                 )
# # # # #                 ot_logger.info(f"INITIATE_TRADE ({self.username}): Created DB trade ID: {trade.id} as PENDING_ENTRY.")
# # # # #                 self._update_account_trade_count(option_type, 1)

# # # # #             # 6. Place Order (Broker API)
# # # # #             order_params = {
# # # # #                 'variety': self.kite.VARIETY_REGULAR,
# # # # #                 'exchange': self.kite.EXCHANGE_NFO, 'tradingsymbol': option_symbol, 
# # # # #                 'transaction_type': self.kite.TRANSACTION_TYPE_BUY, 'quantity': quantity, 
# # # # #                 'product': self.kite.PRODUCT_MIS, 'order_type': self.kite.ORDER_TYPE_LIMIT, 'price': limit_price
# # # # #             }
# # # # #             order_id = self._rate_limited_place_order(**order_params)
# # # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Placed order ID: {order_id}")

# # # # #             # 7. Update Trade & Commit Reservation
# # # # #             with transaction.atomic():
# # # # #                 trade.entry_order_id = order_id
# # # # #                 trade.entry_chase_count = 1  
# # # # #                 trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
# # # # #                 ot_logger.debug(f"INITIATE_TRADE ({self.username}): Updated DB with order ID and chase count 1")

# # # # #             self._commit_reservation(reservation_id, option_type, underlying_symbol)
# # # # #             reservation_id = None
# # # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Committed reservation")

# # # # #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # # # #             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Aggressive Limit (Best Ask + 0.10) placed.")

# # # # #             # 8. Fallback 1s poll (to catch immediate fill/rejection)
# # # # #             time.sleep(1)
# # # # #             try:
# # # # #                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# # # # #                 last_order = order_history[-1] if order_history else None
# # # # #                 ot_logger.debug(f"INITIATE_TRADE ({self.username}): Order history last status: {last_order.get('status') if last_order else None}")
# # # # #                 if last_order and last_order.get('status') == 'COMPLETE':
# # # # #                     self._reconcile_entry_from_event(trade.id, last_order)
# # # # #                 elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
# # # # #                     # If it's still 'OPEN' (stuck Limit) or immediately failed, trigger chase.
# # # # #                     self._chase_stuck_entry(trade, last_order)
# # # # #             except Exception as poll_e:
# # # # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Fallback poll failed: {poll_e}")

# # # # #         except (ValueError, OrderException, GeneralException) as e:
# # # # #             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
# # # # #             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
            
# # # # #             # Rollback: Blacklist, set status to FAILED, and decrement count.
# # # # #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # # # #             ot_logger.warning(f"INITIATE_TRADE_FAILED ({self.username}): Blacklisted {underlying_symbol} due to failure.")
            
# # # # #             if trade and trade.id:
# # # # #                 trade.status = 'FAILED'
# # # # #                 trade.save()
# # # # #             self._update_account_trade_count(option_type, -1)
            
# # # # #         finally:
# # # # #             if reservation_id:  
# # # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
            
# # # # #             # Always ensure the symbol lock is released
# # # # #             self._release_symbol_lock(underlying_symbol, 'entry')
# # # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Released entry lock and monitored status for {underlying_symbol}.")

# # # # #     def _check_liquidity(self, symbol, quantity_needed):
# # # # #         """ Pre-trade liquidity check. """
# # # # #         ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Input symbol: {symbol}, quantity_needed: {quantity_needed}")
# # # # #         try:
# # # # #             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #             depth = live_ohlc_data.get(symbol, {}).get('depth', {})
# # # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Depth for {symbol}: {depth}")

# # # # #             bids = depth.get('buy', []); asks = depth.get('sell', [])
# # # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Bids count: {len(bids)}, Asks count: {len(asks)}")
# # # # #             if not bids or not asks:
# # # # #                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
# # # # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): No bids/asks, LTP fallback: {ltp}")
# # # # #                 result = ltp > 0
# # # # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Result from LTP check: {result}")
# # # # #                 return result

# # # # #             best_bid = bids[0]['price']; best_ask = asks[0]['price']
# # # # #             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')
# # # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Best bid: {best_bid}, ask: {best_ask}, spread: {spread}")

# # # # #             if spread > 0.05: 
# # # # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Spread {spread} > 0.05, returning False")
# # # # #                 return False

# # # # #             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
# # # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Total ask qty (top 5): {total_ask_quantity}")
# # # # #             if total_ask_quantity < quantity_needed: 
# # # # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Ask qty {total_ask_quantity} < needed {quantity_needed}, returning False")
# # # # #                 return False

# # # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): All checks passed, returning True")
# # # # #             return True
# # # # #         except Exception as e:
# # # # #             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
# # # # #             return False

# # # # #     def _get_exit_limit_price(self, symbol, is_profit_taking):
# # # # #         """ Calculates padded limit price for exit orders (buy-side depth). """
# # # # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Input symbol: {symbol}, is_profit_taking: {is_profit_taking}")
# # # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # # #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')
# # # # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Buy depth: {market_depth}")

# # # # #         if not market_depth or not market_depth[0].get('price'):
# # # # #             error_msg = f"Illiquid contract on exit: {symbol}"
# # # # #             ot_logger.error(f"GET_EXIT_LIMIT_PRICE ({self.username}): {error_msg}")
# # # # #             raise ValueError(error_msg)

# # # # #         best_bid_price = market_depth[0]['price']
# # # # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Best bid: {best_bid_price}")

# # # # #         if is_profit_taking:
# # # # #             # More aggressive reduction to ensure fill
# # # # #             padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
# # # # #             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Profit taking padded: {padded_price} (padding {ORDER_PADDING_PCT})")
# # # # #         else:
# # # # #             # Slightly less aggressive reduction on stop loss (still padded)
# # # # #             padded_price = best_bid_price * (1 - (ORDER_PADDING_PCT / 2)) 
# # # # #             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): SL padded: {padded_price} (padding {ORDER_PADDING_PCT / 2})")

# # # # #         price = round_to_tick(padded_price)
# # # # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Rounded price: {price}")
# # # # #         return price

# # # # #     def _batch_update_watermarks(self):
# # # # #         """ Batches DB updates for high/low watermarks every 5 seconds. """
# # # # #         current_time = time.time()
# # # # #         time_since_update = current_time - self.last_watermark_update_time
# # # # #         ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Time since last: {time_since_update}s")
# # # # #         if time_since_update > 5:
# # # # #             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # # # #             ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Trades to update: {len(trades_to_update)}")
# # # # #             if trades_to_update:
# # # # #                 try:
# # # # #                     updated_count = AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
# # # # #                     ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Bulk update affected rows: {updated_count}")
# # # # #                     self.last_watermark_update_time = current_time
# # # # #                 except Exception as e:
# # # # #                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

# # # # #     def _get_redis_json(self, key, default=None):
# # # # #         """ Safely retrieves and parses JSON from Redis. """
# # # # #         ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Key: {key}, default: {default}")
# # # # #         try:
# # # # #             raw = redis_client.get(key)
# # # # #             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Raw value type: {type(raw)}, value: {raw}")
# # # # #             result = json.loads(raw) if raw else default
# # # # #             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Parsed result type: {type(result)}")
# # # # #             return result
# # # # #         except (redis.RedisError, json.JSONDecodeError, TypeError) as e:
# # # # #             ot_logger.warning(f"GET_REDIS_JSON ({self.username}): Error for key {key}: {e}, returning default")
# # # # #             return default

# # # # #     def _get_redis_set(self, key):
# # # # #         """ Retrieves a Redis set, decoding bytes. """
# # # # #         ot_logger.debug(f"GET_REDIS_SET ({self.username}): Key: {key}")
# # # # #         try:
# # # # #             raw_set = redis_client.smembers(key) or set()
# # # # #             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Raw set size: {len(raw_set)}")
# # # # #             result = {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# # # # #             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Decoded set: {result}")
# # # # #             return result
# # # # #         except redis.RedisError as e:
# # # # #             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
# # # # #             return set()

# # # # #     def _filter_candidates(self, candidates, option_type):
# # # # #         """
# # # # #         Filters signal candidates by sector (if enabled) and change threshold.
# # # # #         Prioritizes top sectors for better signal quality.
# # # # #         """
# # # # #         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Input candidates count: {len(candidates)}, option_type: {option_type}")
# # # # #         if not candidates:
# # # # #             ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): No candidates, returning empty list")
# # # # #             return []
# # # # #         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

# # # # #         if self.account.option_use_sector_filter:
# # # # #             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
# # # # #             sectors = self._get_redis_json(key, [])
# # # # #             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
# # # # #             ot_logger.debug(f"FILTER ({self.username}): Sector filter enabled, key: {key}, allowed sectors count: {len(allowed_sectors)}")
# # # # #             original_count = len(candidates)
# # # # #             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
# # # # #             ot_logger.info(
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

# # # # #         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Final filtered count: {len(candidates)}")
# # # # #         return candidates


# # # # # # Utility function used by _subscribe_open_trade_token
# # # # # def safe_int(x, default=None):
# # # # #     """
# # # # #     Safely converts input to an integer, handling strings/floats with fallbacks.
# # # # #     Used for token conversion to ensure WebSocket compatibility.
# # # # #     """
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

# # # # # Assuming these models and utilities are available in the project structure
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
# # # # MAX_CHASES = 25
# # # # DAYS_FOR_EXPIRY_ROLLOVER = 3
# # # # AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# # # # ORDER_PADDING_PCT = 0.02 
# # # # LOCK_TIMEOUT_SECONDS = 10
# # # # KITE_RATE_LIMIT_PER_SEC = 10
# # # # RATE_LIMIT_KEY_PREFIX = "kite_rate_limit"
# # # # INITIAL_ENTRY_BUFFER = 0.10
# # # # MAX_CHASE_PAUSE_SECONDS = 5 


# # # # def json_date_converter(o):
# # # #     """
# # # #     Converts date objects to ISO 8601 string format for JSON serialization.
# # # #     This ensures compatibility when storing/retrieving dates in Redis or JSON dumps.
# # # #     """
# # # #     ot_logger.debug(f"JSON_DATE_CONVERTER: Input object type: {type(o)}, value: {o}")
# # # #     if isinstance(o, date):
# # # #         result = o.isoformat()
# # # #         ot_logger.debug(f"JSON_DATE_CONVERTER: Converted date {o} to ISO string: {result}")
# # # #         return result
# # # #     else:
# # # #         error_msg = f"Object of type {o.__class__.__name__} is not JSON serializable"
# # # #         ot_logger.error(f"JSON_DATE_CONVERTER: TypeError raised: {error_msg}")
# # # #         raise TypeError(error_msg)


# # # # def cache_nfo_instruments_for_day():
# # # #     """
# # # #     Fetches all NFO (Nifty Futures & Options) instruments from the broker API
# # # #     and caches them in Redis for fast access by trading clients throughout the day.
# # # #     """
# # # #     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
# # # #     try:
# # # #         ot_logger.debug("NFO_CACHE: Querying for master account...")
# # # #         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# # # #         ot_logger.debug(f"NFO_CACHE: Master account query result: {master_account}")
# # # #         if not master_account:
# # # #             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
# # # #             return

# # # #         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
# # # #         kite = get_kite(master_account)
# # # #         ot_logger.debug(f"NFO_CACHE: Kite instance obtained for account: {master_account.id}")
# # # #         nfo_list = kite.instruments("NFO")
# # # #         ot_logger.debug(f"NFO_CACHE: Fetched NFO instruments list length: {len(nfo_list)}")

# # # #         structured_instruments = defaultdict(list)
# # # #         ot_logger.debug(f"NFO_CACHE: Initial structured_instruments: {dict(structured_instruments)}")
# # # #         for inst in nfo_list:
# # # #             ot_logger.debug(f"NFO_CACHE: Processing instrument: {inst}")
# # # #             if 'expiry' in inst and isinstance(inst['expiry'], date):
# # # #                 inst['expiry'] = inst['expiry'].isoformat()
# # # #                 ot_logger.debug(f"NFO_CACHE: Converted expiry date to ISO: {inst['expiry']}")
            
# # # #             underlying = inst.get('name')
# # # #             ot_logger.debug(f"NFO_CACHE: Underlying for inst: {underlying}")
# # # #             if underlying:
# # # #                 structured_instruments[underlying].append(inst)
# # # #                 ot_logger.debug(f"NFO_CACHE: Added to structured_instruments[{underlying}]: {inst['tradingsymbol']}")

# # # #         ot_logger.debug(f"NFO_CACHE: Final structured_instruments keys: {list(structured_instruments.keys())}, total entries: {sum(len(v) for v in structured_instruments.values())}")
# # # #         if structured_instruments:
# # # #             cache_data = json.dumps(structured_instruments)
# # # #             ot_logger.debug(f"NFO_CACHE: JSON serialized data length: {len(cache_data)}")
# # # #             redis_client.set('nfo_instrument_cache', cache_data, ex=86400)
# # # #             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
# # # #         else:
# # # #             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
# # # #     except Exception as e:
# # # #         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# # # # class OptionsTradingClient:
# # # #     """
# # # #     Manages all live options trading logic for a single user account.
# # # #     *** CRITICAL CHANGE: Only Limit Orders are used for all transactions (Entry, Exit, Chase, Square-off). ***
# # # #     """
# # # #     def __init__(self, account):
# # # #         """
# # # #         Initializes the trading client for the given account.
# # # #         """
# # # #         ot_logger.debug(f"OPTIONS_INIT: Input account ID: {account.id}")
# # # #         self.account = account
# # # #         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
# # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set username: {self.username}")
# # # #         self.kite = get_kite(account)
# # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Kite instance obtained")
# # # #         self.is_running = True
# # # #         self.lock = threading.Lock()
# # # #         self.nfo_instruments = {}
# # # #         self.nfo_lookup_map = {}
# # # #         self.open_trades_cache = {}
# # # #         self.last_settings_refresh = time.time()
# # # #         self.last_watermark_update_time = time.time()
# # # #         self.MAX_EXIT_CHASE_ATTEMPTS = MAX_CHASES # Now 25
# # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set MAX_EXIT_CHASE_ATTEMPTS: {self.MAX_EXIT_CHASE_ATTEMPTS}")

# # # #         # Generate daily Redis keys
# # # #         today_str = datetime.now(IST).date().isoformat()
# # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Today string: {today_str}")
# # # #         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
# # # #         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
# # # #         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
# # # #         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
# # # #         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
# # # #         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
# # # #         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
# # # #         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
# # # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Generated Redis keys: wallet={self.wallet_key}, traded={self.traded_symbols_key}, etc.")

# # # #         # Setup Redis Pub/Sub for order updates
# # # #         self.redis_pubsub = redis_client.pubsub()
# # # #         self.order_update_channel = f"order_updates:{self.account.id}"
# # # #         self.websocket_pubsub_channel = 'subscribe_tokens'
# # # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): PubSub channel: {self.order_update_channel}")

# # # #         try:
# # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
# # # #             if not redis_client: raise ConnectionError("Redis client unavailable.")
# # # #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Redis client check: OK")
# # # #             if not all([self.account.option_wallet > 0, self.account.option_lots > 0, self.account.option_max_total_trades > 0]):
# # # #                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
# # # #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Account config check: wallet={self.account.option_wallet}, lots={self.account.option_lots}, max_trades={self.account.option_max_total_trades}")
# # # #             if not self._load_nfo_instruments_from_cache():
# # # #                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
# # # #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): NFO load check: OK")
            
# # # #             self._sync_option_trade_and_pnl_from_db()
# # # #             self.load_open_trades() # This includes the new logic to sync counts from DB
            
# # # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

# # # #         except Exception as e:
# # # #             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
# # # #             self.is_running = False

# # # #     def _rate_limited_api_call(self, func, *args, **kwargs):
# # # #         """ Rate limiter for Kite API calls using Redis ZSET sliding window (10 requests/sec). """
# # # #         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Input func: {func.__name__}, args: {args}, kwargs: {kwargs}")
# # # #         key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
# # # #         limit = KITE_RATE_LIMIT_PER_SEC
# # # #         now = time.time()
# # # #         window = 1.0
# # # #         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Rate limit key: {key}, limit: {limit}, window: {window}, now: {now}")
# # # #         while True:
# # # #             pipe = redis_client.pipeline()
# # # #             recent_count = redis_client.zcount(key, now - window, now)
# # # #             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Recent count in window: {recent_count}")
# # # #             if recent_count < limit:
# # # #                 pipe.zadd(key, {str(now): now})
# # # #                 pipe.zremrangebyscore(key, 0, now - window)
# # # #                 pipe.expire(key, int(window * 2))
# # # #                 pipe.execute()
# # # #                 ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Acquired slot in rate limit window")
# # # #                 break
# # # #             else:
# # # #                 ot_logger.warning(f"RATE_LIMIT ({self.username}): Hit {limit}/sec for {func.__name__}. Backoff 0.1s.")
# # # #                 time.sleep(0.1)
# # # #                 now = time.time()
# # # #         try:
# # # #             result = func(*args, **kwargs)
# # # #             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Func {func.__name__} executed successfully, result type: {type(result)}")
# # # #             return result
# # # #         except Exception as e:
# # # #             ot_logger.error(f"RATE_LIMITED_CALL ({self.username}): {func.__name__} failed: {e}")
# # # #             raise

# # # #     def _rate_limited_place_order(self, **kwargs):
# # # #         """ Rate-limited wrapper for kite.place_order with retry logic. """
# # # #         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Input kwargs: {kwargs}")
# # # #         @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # # #         def place_with_limit(**kw):
# # # #             log_kwargs = kw.copy()
# # # #             ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
# # # #             try:
# # # #                 # Ensure it's always a LIMIT order
# # # #                 current_order_type = kw.get('order_type')
# # # #                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Current order_type: {current_order_type}")
# # # #                 if current_order_type != self.kite.ORDER_TYPE_LIMIT:
# # # #                     error_msg = "Only LIMIT orders are allowed."
# # # #                     ot_logger.error(f"PLACE_ORDER ({self.username}): Attempted to place non-LIMIT order. Aborting. Error: {error_msg}")
# # # #                     raise OrderException(error_msg)
                
# # # #                 order_id = self._rate_limited_api_call(self.kite.place_order, **kw)
# # # #                 ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
# # # #                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Order ID type: {type(order_id)}, value: {order_id}")
# # # #                 return order_id
# # # #             except Exception as e:
# # # #                 ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
# # # #                 raise

# # # #         result = place_with_limit(**kwargs)
# # # #         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Final result: {result}")
# # # #         return result

# # # #     def _load_nfo_instruments_from_cache(self):
# # # #         """ Loads pre-cached NFO instruments from Redis and builds a lookup map. """
# # # #         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
# # # #         try:
# # # #             cache_key = 'nfo_instrument_cache'
# # # #             ot_logger.debug(f"NFO_LOAD ({self.username}): Fetching from Redis key: {cache_key}")
# # # #             nfo_cache_raw = redis_client.get(cache_key)
# # # #             ot_logger.debug(f"NFO_LOAD ({self.username}): Raw cache data type: {type(nfo_cache_raw)}, value: {nfo_cache_raw}")
# # # #             if nfo_cache_raw:
# # # #                 if isinstance(nfo_cache_raw, bytes): 
# # # #                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
# # # #                     ot_logger.debug(f"NFO_LOAD ({self.username}): Decoded bytes to string")
# # # #                 self.nfo_instruments = json.loads(nfo_cache_raw)
# # # #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Loaded nfo_instruments keys: {list(self.nfo_instruments.keys())}")
# # # #                 self.nfo_lookup_map = {}
# # # #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Initial nfo_lookup_map: {self.nfo_lookup_map}")
# # # #                 for underlying, contracts in self.nfo_instruments.items():
# # # #                     ot_logger.debug(f"NFO_LOAD ({self.username}): Processing underlying: {underlying}, contracts count: {len(contracts)}")
# # # #                     for inst in contracts:
# # # #                         tradingsymbol = inst.get('tradingsymbol')
# # # #                         ot_logger.debug(f"NFO_LOAD ({self.username}): Processing inst tradingsymbol: {tradingsymbol}")
# # # #                         if tradingsymbol:
# # # #                             token = inst.get('instrument_token') or inst.get('token')
# # # #                             ot_logger.debug(f"NFO_LOAD ({self.username}): Token for {tradingsymbol}: {token}")
# # # #                             if token:
# # # #                                 self.nfo_lookup_map[tradingsymbol] = inst
# # # #                                 ot_logger.debug(f"NFO_LOAD ({self.username}): Added to lookup_map: {tradingsymbol} -> {inst['name']}")
# # # #                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
# # # #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Final nfo_lookup_map size: {len(self.nfo_lookup_map)}")
# # # #                 return True
# # # #             else:
# # # #                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
# # # #                 return False
# # # #         except (redis.RedisError, json.JSONDecodeError) as e:
# # # #             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
# # # #             return False

# # # #     def _subscribe_open_trade_token(self, symbol):
# # # #         """ Publishes the instrument token of a newly opened trade to the FnoTickerManager via Redis Pub/Sub. """
# # # #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Input symbol: {symbol}")
# # # #         inst = self.nfo_lookup_map.get(symbol)
# # # #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Found inst for {symbol}: {inst}")
# # # #         token = safe_int(inst.get('instrument_token') or inst.get('token')) if inst else None
# # # #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Extracted token: {token}")
# # # #         if token:
# # # #             try:
# # # #                 pub_data = json.dumps([token])
# # # #                 ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Publishing data: {pub_data} to channel: {self.websocket_pubsub_channel}")
# # # #                 redis_client.publish(self.websocket_pubsub_channel, pub_data)
# # # #                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
# # # #             except Exception as e:
# # # #                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
# # # #         else:
# # # #             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}.")

# # # #     def _listen_for_order_updates(self):
# # # #         """ Dedicated thread for real-time order status updates from Pub/Sub. """
# # # #         ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Starting listener thread for channel: {self.order_update_channel}")
# # # #         try:
# # # #             self.redis_pubsub.subscribe(self.order_update_channel)
# # # #             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Subscribed to channel")
# # # #             for message in self.redis_pubsub.listen():
# # # #                 ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Received message type: {message.get('type')}, data: {message.get('data')}")
# # # #                 if message['type'] == 'message':
# # # #                     order_data = json.loads(message['data'])
# # # #                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Parsed order_data: {order_data}")
# # # #                     order_id = order_data.get('order_id')
# # # #                     order_status = order_data.get('status')
# # # #                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

# # # #                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
# # # #                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Found trade_to_reconcile: {trade_to_reconcile.id if trade_to_reconcile else None}")
                    
# # # #                     if trade_to_reconcile:
# # # #                         if order_status == 'COMPLETE':
# # # #                             current_status = trade_to_reconcile.status
# # # #                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Trade status: {current_status}")
# # # #                             if current_status == 'PENDING_ENTRY':
# # # #                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# # # #                             elif current_status == 'PENDING_EXIT':
# # # #                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

# # # #                         elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
# # # #                             # Trigger chase logic for stuck limit orders
# # # #                             current_status = trade_to_reconcile.status
# # # #                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Handling non-complete status {order_status} for trade status {current_status}")
# # # #                             if current_status == 'PENDING_ENTRY':
# # # #                                 self._chase_stuck_entry(trade_to_reconcile, order_data)
# # # #                             elif current_status == 'PENDING_EXIT':
# # # #                                 self._chase_stuck_exit(trade_to_reconcile)

# # # #         except Exception as e:
# # # #             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

# # # #     def _acquire_symbol_lock(self, symbol, lock_type):
# # # #         """ Acquires a Redis-based distributed lock. """
# # # #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Attempting to acquire lock for symbol: {symbol}, type: {lock_type}")
# # # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # # #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Lock key: {lock_key}")
# # # #         result = redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)
# # # #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Set result: {result}")
# # # #         return result

# # # #     def _release_symbol_lock(self, symbol, lock_type):
# # # #         """ Releases the Redis lock. """
# # # #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Releasing lock for symbol: {symbol}, type: {lock_type}")
# # # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # # #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Lock key: {lock_key}")
# # # #         deleted_count = redis_client.delete(lock_key)
# # # #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Deleted count: {deleted_count}")

# # # #     @transaction.atomic
# # # #     def _chase_stuck_entry(self, trade, order_data):
# # # #         """ Handles stuck entry by placing a new Padded Limit Order if initial (Best Ask + 0.10) fails. """
# # # #         ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Input trade ID: {trade.id}, order_data: {order_data}")
# # # #         if not self._acquire_symbol_lock(trade.id, 'entry'):
# # # #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Could not acquire lock for trade {trade.id}. Skipping.")
# # # #             return

# # # #         try:
# # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Fetching trade from DB with select_for_update")
# # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Current trade status: {trade.status}")

# # # #             if trade.status != 'PENDING_ENTRY': 
# # # #                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Trade status changed to {trade.status}, returning")
# # # #                 return
            
# # # #             # Increment chase count on failure
# # # #             trade.entry_chase_count = (trade.entry_chase_count or 0) + 1
# # # #             trade.save(update_fields=['entry_chase_count'])
# # # #             chase_count = trade.entry_chase_count
# # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Incremented entry_chase_count to {chase_count}")

# # # #             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
# # # #                 self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry failed after max chases ({chase_count}).")
# # # #                 ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed after max chases. Rolled back.")
# # # #                 return
            
# # # #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Entry for {trade.symbol} failed. Initiating Padded Limit chase attempt {chase_count}.")

# # # #             # 1. Cancel previous order (if possible)
# # # #             if trade.entry_order_id:
# # # #                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Attempting to cancel previous order ID: {trade.entry_order_id}")
# # # #                 try:
# # # #                     self._rate_limited_api_call(self.kite.cancel_order, trade.entry_order_id)
# # # #                     ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Cancelled previous order successfully")
# # # #                 except Exception as cancel_e:
# # # #                     ot_logger.warning(f"CHASE_STUCK_ENTRY ({self.username}): Failed to cancel previous order: {cancel_e}")

# # # #             # 2. Calculate new Padded Limit Price (aggressive 5% pad)
# # # #             limit_price = self._get_padded_entry_price(trade.symbol)
# # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Calculated padded entry price: {limit_price}")
            
# # # #             # 3. Place new Padded Limit Order
# # # #             new_order_id = self._rate_limited_place_order(
# # # #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # #                 tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
# # # #                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
# # # #             )
# # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Placed new order ID: {new_order_id}")

# # # #             # 4. Update DB with new order ID
# # # #             trade.entry_order_id = new_order_id
# # # #             trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
# # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Updated DB with new order ID and chase count")

# # # #             ot_logger.info(f"CHASE_ENTRY ({self.username}): New Padded Limit Entry placed. Attempt: {trade.entry_chase_count}")

# # # #         except Exception as e:
# # # #             ot_logger.error(f"CHASE_ENTRY ({self.username}): Error during entry chase: {e}", exc_info=True)
# # # #             self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Chase order placement failed.")
# # # #         finally:
# # # #             self._release_symbol_lock(trade.id, 'entry')
# # # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Released entry lock for trade {trade.id}")

# # # #     @transaction.atomic
# # # #     def _chase_stuck_exit(self, trade):
# # # #         """
# # # #         *** LIMIT ORDER ONLY CHASE WITH 25-RETRY AND 5S PAUSE ***
# # # #         Chases a stuck exit order by cancelling the original and placing a new Padded Limit Order.
# # # #         If max chases (25) are reached, it pauses for 5s and resets the count for a full retry cycle.
# # # #         """
# # # #         ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Input trade ID: {trade.id}")
# # # #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# # # #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping chase.")
# # # #             return

# # # #         try:
# # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Fetching trade from DB with select_for_update")
# # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current trade status: {trade.status}")

# # # #             if trade.status != 'PENDING_EXIT': 
# # # #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Trade status changed to {trade.status}, returning")
# # # #                 return

# # # #             chase_count = trade.exit_chase_count or 0
# # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current exit_chase_count: {chase_count}")

# # # #             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
# # # #                 ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({self.MAX_EXIT_CHASE_ATTEMPTS}) reached for {trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
# # # #                 time.sleep(MAX_CHASE_PAUSE_SECONDS)
# # # #                 chase_count = 0
# # # #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Reset chase_count to 0 after pause")
            
# # # #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

# # # #             # 1. Cancel the previous failed order (if not already cancelled by broker)
# # # #             if trade.exit_order_id:
# # # #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Attempting to cancel previous order ID: {trade.exit_order_id}")
# # # #                 try:
# # # #                     self._rate_limited_api_call(self.kite.cancel_order, trade.exit_order_id)
# # # #                     ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Cancelled previous order successfully")
# # # #                 except Exception as cancel_e:
# # # #                     ot_logger.warning(f"CHASE_STUCK_EXIT ({self.username}): Failed to cancel previous order: {cancel_e}")

# # # #             # 2. Place new Padded Limit Order (aggressive padding for exit fill)
# # # #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
# # # #             # Always treat a chase as an urgent/loss-cut scenario for maximum aggression.
# # # #             exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=False) 
# # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Calculated aggressive exit price: {exit_price}")
            
# # # #             new_order_id = self._rate_limited_place_order(
# # # #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # #                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # #                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# # # #             )
# # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Placed new order ID: {new_order_id}")

# # # #             # 3. Update DB with new order ID and increment chase count
# # # #             trade.exit_order_id = new_order_id
# # # #             trade.exit_chase_count = chase_count + 1
# # # #             trade.save(update_fields=['exit_order_id', 'exit_chase_count'])
# # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Updated DB with new order ID and chase count: {trade.exit_chase_count}")

# # # #             ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {trade.exit_chase_count}")
            
# # # #         except Exception as e:
# # # #             ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
# # # #         finally:
# # # #             self._release_symbol_lock(trade.id, 'exit')
# # # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Released exit lock for trade {trade.id}")

# # # #     @transaction.atomic
# # # #     def _fallback_poll_exit(self, trade_id):
# # # #         """ 
# # # #         Fallbacks polling thread for exit orders (Limit Order Chase only). 
# # # #         FIX: Runs inside a transaction to prevent 'select_for_update' error.
# # # #         """
# # # #         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Starting poll for trade ID: {trade_id}, max iterations: 15")
# # # #         for iteration in range(15):
# # # #             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Iteration {iteration + 1}")
# # # #             time.sleep(2)
# # # #             try:
# # # #                 # Fetch trade with lock inside the transaction
# # # #                 trade = AlgoTrade.objects.select_for_update().get(id=trade_id) 
# # # #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Fetched trade status: {trade.status}")
                
# # # #                 if trade.status != 'PENDING_EXIT': 
# # # #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Status changed to {trade.status}, returning")
# # # #                     return
# # # #                 order_id = trade.exit_order_id
# # # #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order ID: {order_id}")
# # # #                 if not order_id: 
# # # #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): No order ID, returning")
# # # #                     return
                
# # # #                 # Check broker status
# # # #                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# # # #                 last_order = order_history[-1] if order_history else None
                
# # # #                 if last_order:
# # # #                     status = last_order.get('status')
# # # #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order status: {status}")
                    
# # # #                     if status == 'COMPLETE':
# # # #                         # Use on_commit to reconcile only after the current transaction completes successfully
# # # #                         transaction.on_commit(lambda: self._reconcile_exit_from_event(trade_id, last_order))
# # # #                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Reconciled COMPLETE exit via transaction commit hook")
# # # #                         return
# # # #                     elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
# # # #                         # The chase function is designed to handle concurrency and will cancel the old order
# # # #                         self._chase_stuck_exit(trade)
# # # #                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Triggered chase for status {status}")
# # # #                         return
# # # #             except Exception as e:
# # # #                 ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")
        
# # # #         # Final check if max iterations reached and still PENDING_EXIT
# # # #         try:
# # # #             # We must use the unlocked version here since this code executes outside the loop's implicit transaction
# # # #             trade = AlgoTrade.objects.get(id=trade_id) 
# # # #             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check - trade status: {trade.status}")
# # # #             if trade.status == 'PENDING_EXIT':
# # # #                 ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
# # # #                 # We chase using the unlocked object, _chase_stuck_exit handles the atomic lock inside its function
# # # #                 self._chase_stuck_exit(trade) 
# # # #         except Exception as e:
# # # #             ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")


# # # #     @transaction.atomic
# # # #     def _reconcile_entry_from_event(self, trade_id, order_data):
# # # #         """ Reconciles entry on COMPLETE, updates status/watermarks, and resets chase count. """
# # # #         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
# # # #         if not self._acquire_symbol_lock(trade_id, 'entry'):
# # # #             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # # #             return
# # # #         trade = None
# # # #         try:
# # # #             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
# # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # #             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
# # # #             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_ENTRY':
# # # #                 filled_quantity = order_data.get('filled_quantity', 0)
# # # #                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Filled quantity: {filled_quantity}")
# # # #                 if filled_quantity > 0:
# # # #                     trade.status = 'OPEN'
# # # #                     trade.entry_price = order_data['average_price']
# # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Set entry_price: {trade.entry_price}")
# # # #                     trade.quantity = filled_quantity
# # # #                     trade.high_water_mark = trade.entry_price
# # # #                     trade.low_water_mark = trade.entry_price
# # # #                     trade.entry_chase_count = 0 # Reset on successful fill
# # # #                     trade.save()
# # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Saved trade updates, status: OPEN")
# # # #                     self.open_trades_cache[trade.id] = trade
# # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added to open_trades_cache, size now: {len(self.open_trades_cache)}")
# # # #                     redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added symbol to monitored: {trade.symbol}")
# # # #                     self._subscribe_open_trade_token(trade.symbol)
# # # #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetched live_nfo_ohlc_data keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}")
# # # #                     if live_nfo_ohlc_data:
# # # #                         ltp_data = live_nfo_ohlc_data.get(trade.symbol)
# # # #                         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
# # # #                         if ltp_data and ltp_data.get('ltp', 0) > 0:
# # # #                             self.check_exit_conditions(trade, ltp_data)
# # # #                             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Checked exit conditions with LTP: {ltp_data.get('ltp')}")
# # # #         except AlgoTrade.DoesNotExist: 
# # # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found.")
# # # #         except Exception as e: 
# # # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
# # # #         finally:
# # # #             if trade: 
# # # #                 self._release_symbol_lock(trade.id, 'entry')
# # # #                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Released entry lock for {trade.id}")

# # # #     @transaction.atomic
# # # #     def _reconcile_exit_from_event(self, trade_id, order_data):
# # # #         """ Reconciles exit on COMPLETE, calculates P&L, removes from cache, and resets chase count. """
# # # #         ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
# # # #         if not self._acquire_symbol_lock(trade_id, 'exit'):
# # # #             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # # #             return
# # # #         trade = None
# # # #         try:
# # # #             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
# # # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # # #             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
# # # #             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_EXIT':
# # # #                 trade.status = 'CLOSED'
# # # #                 trade.exit_price = order_data['average_price']
# # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Set exit_price: {trade.exit_price}")
# # # #                 trade.exit_time = timezone.now()
# # # #                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Calculated PNL: {pnl}")
# # # #                 trade.pnl = pnl
# # # #                 trade.exit_chase_count = 0 # Reset on successful fill
# # # #                 trade.save()
# # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Saved trade updates, status: CLOSED, PNL: {pnl}")
# # # #                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
# # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Incremented daily PNL key by {pnl}")
# # # #                 self.open_trades_cache.pop(trade.id, None)
# # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from open_trades_cache, size now: {len(self.open_trades_cache)}")
# # # #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)
# # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed symbol from monitored: {trade.symbol}")
# # # #                 redis_client.srem(self.exiting_trades_key, trade.id)
# # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from exiting_trades_key")
# # # #                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol}.")

# # # #             elif order_data.get('status') in ['REJECTED', 'CANCELLED'] and trade.status == 'PENDING_EXIT':
# # # #                 ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
# # # #                 self._chase_stuck_exit(trade)
# # # #         except AlgoTrade.DoesNotExist: 
# # # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
# # # #         except Exception as e: 
# # # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
# # # #         finally:
# # # #             if trade: 
# # # #                 self._release_symbol_lock(trade.id, 'exit')
# # # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Released exit lock for {trade.id}")

# # # #     def _handle_failed_placement(self, trade, option_type, reason=""):
# # # #         """ Rolls back a failed trade placement. """
# # # #         ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Input trade ID: {trade.id if trade else None}, option_type: {option_type}, reason: {reason}")
# # # #         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
# # # #         try:
# # # #             if trade and trade.id:
# # # #                 trade.status = 'FAILED'
# # # #                 trade.save()
# # # #                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Updated trade status to FAILED in DB")
# # # #             self._update_account_trade_count(option_type, -1)
# # # #             ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Decremented trade count for {option_type}")
            
# # # #             # --- Blacklist symbol immediately on any failure ---
# # # #             if trade and trade.symbol:
# # # #                 import re
# # # #                 match = re.match(r'([A-Z]+)', trade.symbol)
# # # #                 underlying_symbol = match.group(1) if match else trade.symbol
# # # #                 redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # # #                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Blacklisted underlying symbol {underlying_symbol} for the day.")
# # # #             # --- END Blacklist ---

# # # #         except Exception as e:
# # # #             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# # # #     def auto_square_off(self):
# # # #         """ Squares off all open positions using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
# # # #         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions with Limit Orders.")
# # # #         open_trades_list = list(self.open_trades_cache.values())
# # # #         ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Open trades count: {len(open_trades_list)}")
# # # #         for trade in open_trades_list:
# # # #             ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
# # # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # # #                 ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Triggering exit for trade {trade.id}")
# # # #                 self.exit_trade(trade, "Auto Square-Off - LIMIT ONLY")

# # # #     def check_for_expiry_day_exit(self, live_ohlc_data):
# # # #         """ Checks for expiry day and auto-squares off using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
# # # #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}")
# # # #         today = datetime.now(IST).date()
# # # #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Today date: {today}")
# # # #         open_trades_list = list(self.open_trades_cache.values())
# # # #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Open trades count: {len(open_trades_list)}")
# # # #         for trade in open_trades_list:
# # # #             ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
# # # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # # #                 contract_details = self.nfo_lookup_map.get(trade.symbol)
# # # #                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Contract details for {trade.symbol}: {contract_details}")
# # # #                 if not contract_details: 
# # # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No contract details, continue")
# # # #                     continue

# # # #                 expiry_date_str = contract_details.get('expiry')
# # # #                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Expiry date str: {expiry_date_str}")
# # # #                 if not expiry_date_str: 
# # # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No expiry str, continue")
# # # #                     continue

# # # #                 try:
# # # #                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
# # # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Parsed expiry date: {expiry_date}")
# # # #                 except ValueError: 
# # # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): ValueError parsing expiry, continue")
# # # #                     continue
                
# # # #                 if expiry_date == today:
# # # #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off with Limit Order.")
# # # #                     self.exit_trade(trade, "Expiry Day Square-Off - LIMIT ONLY")

# # # #     def run(self):
# # # #         """ Main trading loop. """
# # # #         ot_logger.debug(f"RUN ({self.username}): Starting run loop, is_running: {self.is_running}")
# # # #         if not self.is_running:
# # # #             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
# # # #             return

# # # #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# # # #         order_listener_thread.start()
# # # #         ot_logger.debug(f"RUN ({self.username}): Started order listener thread")

# # # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
# # # #         while self.is_running:
# # # #             try:
# # # #                 self.refresh_settings_periodically()
# # # #                 if not self.account.is_option_trading_active:
# # # #                     ot_logger.debug(f"RUN ({self.username}): Trading not active, sleep 60s")
# # # #                     time.sleep(60); continue

# # # #                 now_ist = datetime.now(IST)
# # # #                 ot_logger.debug(f"RUN ({self.username}): Current IST time: {now_ist}")
# # # #                 is_trading_day = now_ist.weekday() < 5
# # # #                 ot_logger.debug(f"RUN ({self.username}): Is trading day: {is_trading_day}")
                
# # # #                 if is_trading_day:
# # # #                     current_time = now_ist.time()
# # # #                     ot_logger.debug(f"RUN ({self.username}): Current time: {current_time}")
# # # #                     if current_time >= AUTO_SQUARE_OFF_TIME: 
# # # #                         ot_logger.debug(f"RUN ({self.username}): Time >= square off {AUTO_SQUARE_OFF_TIME}, triggering auto square off")
# # # #                         self.auto_square_off()

# # # #                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
# # # #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# # # #                     ot_logger.debug(f"RUN ({self.username}): Fetched live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, nfo keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}, circuit keys: {list(circuit_limits.keys())}")
# # # #                     if live_ohlc_data and live_nfo_ohlc_data:
# # # #                         self.check_for_expiry_day_exit(live_ohlc_data)
# # # #                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
# # # #                     start_time = self.account.option_trading_start_time
# # # #                     end_time = self.account.option_trading_end_time
# # # #                     ot_logger.debug(f"RUN ({self.username}): Trading window: {start_time} to {end_time}")
# # # #                     if current_time >= start_time and current_time <= end_time:
# # # #                         ot_logger.debug(f"RUN ({self.username}): Within trading window, scanning for signals")
# # # #                         if live_ohlc_data:
# # # #                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

# # # #                 loop_interval = getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1)
# # # #                 ot_logger.debug(f"RUN ({self.username}): Sleeping for {loop_interval}s")
# # # #                 time.sleep(loop_interval)

# # # #             except TokenException as e:
# # # #                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
# # # #                 self.is_running = False
# # # #             except Exception as e:
# # # #                 # Catch the tenacity RetryError and stop the thread gracefully
# # # #                 if "RetryError" in str(e):
# # # #                      ot_logger.error(f"RUN_LOOP ({self.username}): CRITICAL RETRY ERROR. Stopping thread to prevent resource overuse. Error: {e}")
# # # #                      self.is_running = False
# # # #                 else:
# # # #                     ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
# # # #                     time.sleep(5)
                
# # # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

# # # #     def refresh_settings_periodically(self):
# # # #         """ Refreshes account settings from DB every 60 seconds. """
# # # #         current_time = time.time()
# # # #         time_since_refresh = current_time - self.last_settings_refresh
# # # #         ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Time since last refresh: {time_since_refresh}s")
# # # #         if time_since_refresh > 60:
# # # #             self.account.refresh_from_db()
# # # #             ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Refreshed account from DB, new wallet: {self.account.option_wallet}")
# # # #             self.last_settings_refresh = current_time

# # # #     def _sync_option_trade_and_pnl_from_db(self):
# # # #         """ Syncs daily trade counts and realized P&L from DB to Redis on startup or day change. """
# # # #         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
# # # #         today = datetime.now(IST).date()
# # # #         ot_logger.debug(f"SYNC ({self.username}): Today: {today}")
# # # #         self.account.refresh_from_db()
# # # #         ot_logger.debug(f"SYNC ({self.username}): Refreshed account, last_trade_date: {self.account.option_last_trade_date}")

# # # #         if self.account.option_last_trade_date != today:
# # # #             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
# # # #             self.account.option_last_trade_date = today
# # # #             self.account.option_call_trades_today = 0
# # # #             self.account.option_put_trades_today = 0
# # # #             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
# # # #             ot_logger.debug(f"SYNC ({self.username}): Saved DB updates for new day")
# # # #             keys_to_delete = [self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key]
# # # #             redis_client.delete(*keys_to_delete)
# # # #             ot_logger.debug(f"SYNC ({self.username}): Deleted Redis keys: {keys_to_delete}")
# # # #             redis_client.set(self.daily_pnl_key, 0, ex=86400)
# # # #             ot_logger.debug(f"SYNC ({self.username}): Set daily_pnl_key to 0")
# # # #         else:
# # # #             today_start = IST.localize(datetime.combine(today, dt_time.min))
# # # #             ot_logger.debug(f"SYNC ({self.username}): Today start: {today_start}")
            
# # # #             # Count CLOSED trades to get realized PNL
# # # #             closed_trades = AlgoTrade.objects.filter(
# # # #                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
# # # #             )
# # # #             closed_pnl = sum(t.pnl for t in closed_trades if t.pnl is not None)
# # # #             ot_logger.debug(f"SYNC ({self.username}): Queried closed trades count: {closed_trades.count()}, total PNL: {closed_pnl}")
# # # #             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
# # # #             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

# # # #         # FIX: Ensure trade counts accurately reflect all PENDING/OPEN trades + CLOSED trades 
# # # #         # by recalculating based on DB for the current day.
# # # #         today_start_dt = IST.localize(datetime.combine(today, dt_time.min))
# # # #         all_day_trades = AlgoTrade.objects.filter(account=self.account, trade_type='OPTION', entry_time__gte=today_start_dt)
        
# # # #         call_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='CE').count()
# # # #         put_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='PE').count()

# # # #         pipe = redis_client.pipeline()
# # # #         today_str = today.isoformat()
        
# # # #         # Override Redis counter with accurate DB count
# # # #         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:CE", call_trades_today)
# # # #         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:PE", put_trades_today)
        
# # # #         # Also update the Account DB fields to reflect the calculated count
# # # #         self.account.option_call_trades_today = call_trades_today
# # # #         self.account.option_put_trades_today = put_trades_today
# # # #         self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
        
# # # #         ot_logger.info(f"SYNC ({self.username}): FINAL SYNC - CE Trades: {call_trades_today}, PE Trades: {put_trades_today}")
        
# # # #         pipe.setnx(self.wallet_key, self.account.option_wallet)
# # # #         pipe.expire(self.wallet_key, 86400)
# # # #         pipe.execute()
# # # #         ot_logger.debug(f"SYNC ({self.username}): Executed pipeline for trade counts and wallet")

# # # #     def load_open_trades(self):
# # # #         """ Loads all open/pending trades from DB into the in-memory cache on startup. """
# # # #         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Querying DB for open/pending trades")
# # # #         # Only load trades that are still logically active
# # # #         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
# # # #         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Queried trades count: {open_trades.count()}")
# # # #         self.open_trades_cache = {}
# # # #         for trade in open_trades:
# # # #             ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}, symbol: {trade.symbol}")
# # # #             if trade.status == 'OPEN' and not trade.high_water_mark:
# # # #                 trade.high_water_mark = trade.entry_price
# # # #                 ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Set high_water_mark to entry_price: {trade.high_water_mark}")
# # # #             self.open_trades_cache[trade.id] = trade
            
# # # #             # Also add to monitored and exiting sets based on status
# # # #             if trade.status == 'OPEN':
# # # #                  redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# # # #                  self._subscribe_open_trade_token(trade.symbol)
# # # #             elif trade.status == 'PENDING_EXIT':
# # # #                  redis_client.sadd(self.exiting_trades_key, trade.id)

# # # #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

# # # #     def _find_best_option_contract(self, stock_data, option_type):
# # # #         """ Selects the best option contract (CE/PE) for the underlying. """
# # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Input stock_data: {stock_data}, option_type: {option_type}")
# # # #         underlying_symbol = stock_data['symbol']
# # # #         ltp = stock_data['ltp']
# # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Underlying: {underlying_symbol}, LTP: {ltp}")
# # # #         contracts = self.nfo_instruments.get(underlying_symbol, [])
# # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Available contracts for underlying: {len(contracts)}")
# # # #         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
# # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Filtered contracts (type={option_type}): {len(contracts)}")
# # # #         if not contracts:  
# # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No contracts found, returning None")
# # # #             return None, None

# # # #         today = datetime.now(IST).date()
# # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Today: {today}")
# # # #         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))
# # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): All unique expiries: {all_expiries}")

# # # #         selected_expiry = None
# # # #         for expiry in all_expiries:
# # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Checking expiry: {expiry}")
# # # #             if expiry >= today:
# # # #                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
# # # #                 ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts at expiry: {len(contracts_at_expiry)}")
# # # #                 if contracts_at_expiry:
# # # #                     days_to_expiry = (expiry - today).days
# # # #                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Days to expiry: {days_to_expiry}")
# # # #                     if expiry == today and days_to_expiry <= DAYS_FOR_EXPIRY_ROLLOVER:
# # # #                         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Skipping due to rollover days")
# # # #                         continue
# # # #                     selected_expiry = expiry
# # # #                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected expiry: {selected_expiry}")
# # # #                     break
        
# # # #         if not selected_expiry:  
# # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No valid expiry selected, returning None")
# # # #             return None, None
        
# # # #         selected_expiry_str = selected_expiry.isoformat()
# # # #         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
# # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts for selected expiry: {len(contracts_for_expiry)}")
        
# # # #         strike_step = get_strike_step(ltp)
# # # #         strike_pct = self.account.option_strike_percentage / 100.0
# # # #         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
# # # #         target_strike = round(target_price / strike_step) * strike_step
# # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Strike step: {strike_step}, pct: {strike_pct}, target_price: {target_price}, target_strike: {target_strike}")
        
# # # #         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
# # # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Best match strike diff: {abs(best_match.get('strike', float('inf')) - target_strike) if best_match else 'None'}")
# # # #         if best_match:
# # # #             lot_size = best_match.get('lot_size') or 1
# # # #             tradingsymbol = best_match.get('tradingsymbol')
# # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected tradingsymbol: {tradingsymbol}, lot_size: {lot_size}")
# # # #             return tradingsymbol, int(lot_size)
# # # #         else:
# # # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No best match, returning None")
# # # #             return None, None

# # # #     def _get_initial_entry_price(self, option_symbol):
# # # #         """ 
# # # #         CRITICAL FIX: Calculates the initial limit price for entry using **Best Ask Price**
# # # #         from market depth + a small buffer (INITIAL_ENTRY_BUFFER, 0.10) to ensure the 
# # # #         LIMIT order is immediately aggressive enough to execute at the best available price.
# # # #         This fixes the stuck PENDING_ENTRY issue caused by using potentially stale LTP.
# # # #         """
# # # #         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
        
# # # #         live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        
# # # #         # 1. Get Best Ask Price from Depth (Sell side)
# # # #         market_depth = live_nfo_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# # # #         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")
# # # #         best_ask_price = market_depth[0]['price'] if market_depth and market_depth[0].get('price') else 0

# # # #         if best_ask_price <= 0:
# # # #             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Best Ask Price is zero/missing. Attempting LTP fallback.")
            
# # # #             # 2. Fallback to LTP if Best Ask is unavailable
# # # #             ltp = get_option_ltp(
# # # #                 self.account, 
# # # #                 option_symbol, 
# # # #                 self.nfo_lookup_map, 
# # # #                 live_nfo_ohlc_data
# # # #             )
# # # #             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): LTP fallback price: {ltp}")

# # # #             if ltp <= 0:
# # # #                 error_msg = f"Cannot determine initial entry price for {option_symbol}. Best Ask, LTP, and depth are zero/missing."
# # # #                 ot_logger.error(f"GET_INITIAL_ENTRY_PRICE ({self.username}): {error_msg}")
# # # #                 raise ValueError(error_msg)
            
# # # #             # If LTP is the only available price, use LTP + buffer
# # # #             price = ltp + INITIAL_ENTRY_BUFFER
# # # #             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Using LTP + buffer: {price} as aggressive entry (Best Ask unavailable).")
# # # #         else:
# # # #             # 3. Use Best Ask Price + buffer for an immediate fill
# # # #             # Setting limit price higher than the best ask ensures immediate fill at the best ask price.
# # # #             price = best_ask_price + INITIAL_ENTRY_BUFFER
# # # #             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Price = Best Ask ({best_ask_price}) + buffer ({INITIAL_ENTRY_BUFFER}) = {price}")
            
# # # #         limit_price = round_to_tick(price)
# # # #         ot_logger.info(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Final entry Limit Price calculated: {limit_price}")
# # # #         return limit_price

# # # #     def _get_padded_entry_price(self, option_symbol):
# # # #         """ 
# # # #         Calculates padded limit price for entry chases (Best Ask + aggressive padding). 
# # # #         The padding is aggressive (5%) to maximize fill chance on subsequent attempts.
# # # #         """
# # # #         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
# # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# # # #         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")

# # # #         if not market_depth or not market_depth[0].get('price'):
# # # #             error_msg = f"Illiquid contract on entry chase: {option_symbol} - no Best Ask. Falling back to LTP for aggressive padding."
# # # #             ot_logger.error(f"GET_PADDED_ENTRY_PRICE ({self.username}): {error_msg}")
            
# # # #             # Fallback to LTP if Best Ask is unavailable (e.g., market depth vanished)
# # # #             ltp = live_ohlc_data.get(option_symbol, {}).get('ltp', 0)
# # # #             if ltp > 0:
# # # #                 best_ask_price = ltp # Use LTP as a base for aggressive calculation
# # # #                 ot_logger.warning(f"GET_PADDED_ENTRY_PRICE ({self.username}): Using LTP {ltp} as base for 5% padding.")
# # # #             else:
# # # #                 raise ValueError("Cannot determine entry chase price. No Best Ask or LTP available.")
# # # #         else:
# # # #             best_ask_price = market_depth[0]['price']
        
# # # #         # Aggressive padding (5%)
# # # #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# # # #         limit_price = round_to_tick(padded_price)
        
# # # #         ot_logger.info(f"GET_PADDED_ENTRY_PRICE ({self.username}): Chase entry Limit Price calculated: {limit_price} (Base Price: {best_ask_price})")
# # # #         return limit_price

# # # #     def _calculate_order_details(self, option_symbol, lot_size):
# # # #         """ Calculates required capital based on market price. """
# # # #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Input option_symbol: {option_symbol}, lot_size: {lot_size}")
# # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# # # #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Market depth sell: {market_depth}")

# # # #         if market_depth and market_depth[0].get('price'):
# # # #             best_price = market_depth[0]['price']
# # # #             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Best price from depth: {best_price}")
# # # #         else:
# # # #             # FIX: Pass correct arguments for API fallback
# # # #             ltp = get_option_ltp(
# # # #                 self.account,
# # # #                 option_symbol,
# # # #                 self.nfo_lookup_map,
# # # #                 live_ohlc_data
# # # #             )
# # # #             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): LTP from get_option_ltp: {ltp}")
# # # #             if ltp <= 0:
# # # #                 error_msg = f"Illiquid contract (no depth or LTP): {option_symbol}"
# # # #                 ot_logger.error(f"CALCULATE_ORDER_DETAILS ({self.username}): {error_msg}")
# # # #                 raise ValueError(error_msg)
# # # #             best_price = ltp
        
# # # #         required_capital = best_price * lot_size * self.account.option_lots
# # # #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Required capital: {best_price} * {lot_size} * {self.account.option_lots} = {required_capital}")
# # # #         return best_price, required_capital

# # # #     def _has_sufficient_capital(self, required_capital, symbol):
# # # #         """ Checks if available wallet balance meets required capital. """
# # # #         ot_logger.debug(f"HAS_SUFFICIENT_CAPITAL ({self.username}): Input required_capital: {required_capital}, symbol: {symbol}")
# # # #         wallet_val = float(redis_client.get(self.wallet_key) or 0)
# # # #         has_capital = wallet_val >= required_capital
# # # #         ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
# # # #         return has_capital

# # # #     def _reserve_trade_slot(self, option_type, underlying_symbol):
# # # #         """ Atomically reserves a trade slot using Lua script in Redis. """
# # # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Input option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # #         today_str = datetime.now(IST).date().isoformat()
# # # #         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# # # #         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
# # # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): res_key: {res_key}, count_key: {count_key}, max_trades: {max_trades}")
        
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
# # # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Generated reservation_id: {reservation_id}")
# # # #         result = bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id))
# # # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Lua eval result: {result}")
# # # #         if result:
# # # #             return reservation_id
# # # #         else:
# # # #             return None

# # # #     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
# # # #         """ Commits a reservation by removing from pending set and incrementing committed count. """
# # # #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # #         today_str = datetime.now(IST).date().isoformat()
# # # #         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# # # #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): res_key: {res_key}, count_key: {count_key}")
        
# # # #         lua_script = """
# # # #         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
# # # #             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
# # # #         end; return 0
# # # #         """
# # # #         result = bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id))
# # # #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Lua eval result: {result}")
# # # #         if result:
# # # #             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

# # # #     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
# # # #         """ Releases a pending reservation on failure. """
# # # #         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# # # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # # #         removed = redis_client.srem(res_key, reservation_id)
# # # #         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): SREM result: {removed}")
# # # #         if removed:
# # # #             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

# # # #     def _safe_decr_trade_count(self, option_type):
# # # #         """ Safely decrements Redis trade count only if >0. """
# # # #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Input option_type: {option_type}")
# # # #         today_str = datetime.now(IST).date().isoformat()
# # # #         key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# # # #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Key: {key}")
# # # #         lua_result = redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)
# # # #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Lua result: {lua_result}")

# # # #     @transaction.atomic
# # # #     def _update_account_trade_count(self, option_type, increment):
# # # #         """ Updates DB trade counts atomically with select_for_update. """
# # # #         ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Input option_type: {option_type}, increment: {increment}")
# # # #         try:
# # # #             acc = Account.objects.select_for_update().get(id=self.account.id)
# # # #             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Fetched account, current CE: {acc.option_call_trades_today}, PE: {acc.option_put_trades_today}")
# # # #             if option_type == 'CE':
# # # #                 acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
# # # #                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New CE count: {acc.option_call_trades_today}")
# # # #             else:
# # # #                 acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
# # # #                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New PE count: {acc.option_put_trades_today}")
# # # #             acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
# # # #             self.account = acc
# # # #             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Saved updates")
# # # #         except Exception as e:
# # # #             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")

# # # #     def exit_trade(self, trade, reason="", exit_order_type=None):
# # # #         """ Places an exit order (STRICTLY LIMIT) for a trade. *** NO MARKET ORDERS *** """
# # # #         ot_logger.debug(f"EXIT_TRADE ({self.username}): Input trade ID: {trade.id}, reason: {reason}, exit_order_type: {exit_order_type}")
# # # #         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
# # # #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# # # #             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
# # # #             return

# # # #         try:
# # # #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# # # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
# # # #             with transaction.atomic():
# # # #                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Fetched trade status: {trade_to_update.status}")
# # # #                 if trade_to_update.status != 'OPEN':
# # # #                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
# # # #                     return
                
# # # #                 # Use Padded Limit Order for all exits (SL, Target, Auto Square-off)
# # # #                 is_profit_taking = ("Target" in reason)
# # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Is profit taking: {is_profit_taking}")
# # # #                 exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
# # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Calculated exit price: {exit_price}")
                
# # # #                 order_id = self._rate_limited_place_order(
# # # #                     variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # # #                     tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # # #                     quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # # #                     order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# # # #                 )
# # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Placed exit order ID: {order_id}")

# # # #                 trade_to_update.status = 'PENDING_EXIT'
# # # #                 trade_to_update.exit_order_id = order_id
# # # #                 trade_to_update.exit_chase_count = 1 # Start chase count
# # # #                 trade_to_update.save()
# # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Updated DB status to PENDING_EXIT, chase count: 1")
                
# # # #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# # # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Added to exiting_trades_key")
# # # #                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED (LIMIT) for {trade.symbol} ({reason}), Order ID: {order_id}")
            
# # # #             # Start the critical thread to monitor and chase the order.
# # # #             # This is where the bug was: thread created outside a transaction, which then failed inside.
# # # #             fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_to_update.id,), daemon=True)
# # # #             fallback_thread.start()
# # # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Started fallback poll thread")
# # # #         except AlgoTrade.DoesNotExist:
# # # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
# # # #             self.open_trades_cache.pop(trade.id, None)
# # # #         except Exception as e:
# # # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# # # #             redis_client.srem(self.exiting_trades_key, trade.id)
# # # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Removed from exiting_trades_key on error")
# # # #         finally:
# # # #             self._release_symbol_lock(trade.id, 'exit')
# # # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Released exit lock")

# # # #     def monitor_and_manage_trades(self, live_quotes):
# # # #         """ Monitors all open trades for exit conditions. """
# # # #         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Input live_quotes keys: {list(live_quotes.keys()) if live_quotes else []}")
# # # #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # # #         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Open trades count: {len(open_trades)}")
# # # #         if not open_trades: 
# # # #             ot_logger.debug(f"MONITOR_TRADES ({self.username}): No open trades, returning")
# # # #             return

# # # #         for trade in open_trades:
# # # #             ltp_data = live_quotes.get(trade.symbol)
# # # #             ot_logger.debug(f"MONITOR_TRADES ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
# # # #             if ltp_data and ltp_data['ltp'] > 0:
# # # #                 self.check_exit_conditions(trade, ltp_data)
        
# # # #         self._batch_update_watermarks()

# # # #     def check_exit_conditions(self, trade, ltp_data):
# # # #         """ Evaluates exit conditions (Target, SL, Trailing SL). """
# # # #         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Input trade ID: {trade.id}, ltp_data: {ltp_data}")
# # # #         ltp = ltp_data.get('ltp', trade.entry_price)
# # # #         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP: {ltp}")
# # # #         if ltp <= 0: 
# # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP <= 0, returning")
# # # #             return

# # # #         exit_triggered = False
# # # #         reason = ""

# # # #         if trade.transaction_type == 'BUY':
# # # #             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
# # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated high_water_mark: {trade.high_water_mark}")
# # # #             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
# # # #             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
# # # #             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
# # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): BUY - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")
            
# # # #             if ltp >= target_price: 
# # # #                 exit_triggered = True; reason = "Target Hit"
# # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # # #             elif ltp <= stop_loss_price: 
# # # #                 exit_triggered = True; reason = "Stop Loss Hit"
# # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # # #             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark: 
# # # #                 exit_triggered = True; reason = "Trailing SL Hit"
# # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
# # # #         else: # SELL
# # # #             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
# # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated low_water_mark: {trade.low_water_mark}")
# # # #             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
# # # #             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
# # # #             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)
# # # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): SELL - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")

# # # #             if ltp <= target_price: 
# # # #                 exit_triggered = True; reason = "Target Hit"
# # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # # #             elif ltp >= stop_loss_price: 
# # # #                 exit_triggered = True; reason = "Stop Loss Hit"
# # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # # #             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark: 
# # # #                 exit_triggered = True; reason = "Trailing SL Hit"
# # # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
# # # #         if exit_triggered:
# # # #             ot_logger.info(f"CHECK_EXIT_CONDITIONS ({self.username}): Exit triggered for {trade.symbol}: {reason}, LTP: {ltp}")
# # # #             # Ensure we only try to exit if the trade isn't already pending exit (prevents the log spam)
# # # #             if not redis_client.sismember(self.exiting_trades_key, trade.id):
# # # #                  self.exit_trade(trade, reason)


# # # #     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
# # # #         """ Scans for new BUY (CE) or SELL (PE) signals. """
# # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, circuit_limits keys: {list(circuit_limits.keys())}")
# # # #         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
# # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): FNO stocks count: {len(fno_stocks)}")
# # # #         traded_today = self._get_redis_set(self.traded_symbols_key)
# # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Traded today: {traded_today}")
# # # #         now_time = datetime.now(IST).time()
# # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Now time: {now_time}")

# # # #         today_str = datetime.now(IST).date().isoformat()
# # # #         call_count_key = f"option_trade_count:{self.account.id}:{today_str}:CE"
# # # #         put_count_key = f"option_trade_count:{self.account.id}:{today_str}:PE"
        
# # # #         call_trades_today = int(redis_client.get(call_count_key) or 0)
# # # #         put_trades_today = int(redis_client.get(put_count_key) or 0)
# # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE trades today: {call_trades_today}, PE: {put_trades_today}")

# # # #         total_trades = call_trades_today + put_trades_today
# # # #         max_total = self.account.option_max_total_trades
# # # #         if total_trades >= max_total:
# # # #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached ({total_trades}/{max_total}). No new trades will be placed.")
# # # #             return

# # # #         LONG_PCT_THRESHOLD = 0.002
# # # #         SHORT_PCT_THRESHOLD = -0.002
# # # #         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008
# # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Thresholds - LONG: {LONG_PCT_THRESHOLD}, SHORT: {SHORT_PCT_THRESHOLD}, DIFF: {OPEN_LOW_HIGH_MAX_DIFF_PCT}")

# # # #         # Handle CE (BUY) signals
# # # #         call_start_time = self.account.option_call_start_time
# # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE start time: {call_start_time}")
# # # #         if now_time >= call_start_time and call_trades_today < self.account.option_max_call_trades:
# # # #             gainers = self._get_redis_json('fno_gainers', [])
# # # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Gainers count: {len(gainers)}")
# # # #             call_candidates = self._filter_candidates(gainers, 'CE')
# # # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered CE candidates: {len(call_candidates)}")
# # # #             for stock in call_candidates:
# # # #                 symbol = stock.get('symbol')
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing CE candidate symbol: {symbol}")
# # # #                 if not symbol or symbol not in fno_stocks or symbol in traded_today:  
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
# # # #                     continue
# # # #                 data = live_ohlc_data.get(symbol)
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
# # # #                 required_keys = ['open', 'low', 'high', 'ltp','volume']
# # # #                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):  
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
# # # #                     continue
                
# # # #                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

# # # #                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
# # # #                 if open_price > 0 and pct_change < LONG_PCT_THRESHOLD:  
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} < threshold {LONG_PCT_THRESHOLD}, continue")
# # # #                     continue
# # # #                 open_low_diff = (open_price - low) / open_price if open_price > 0 else 0
# # # #                 open_low_diff_ok = open_low_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-low diff pct: {open_low_diff}, OK: {open_low_diff_ok}")

# # # #                 condition1 = open_price == low or open_low_diff_ok
# # # #                 condition2 = ltp >= high
# # # #                 condition3 = volume > 4000
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==low or diff OK: {condition1}, ltp>=high: {condition2}, vol>4000: {condition3}")
# # # #                 if condition1 and condition2 and condition3:
# # # #                     limits = circuit_limits.get(symbol, {})
# # # #                     upper_limit = limits.get('upper', float('inf'))
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Upper limit for {symbol}: {upper_limit}")
# # # #                     if ltp >= upper_limit:  
# # # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} >= upper limit {upper_limit}, continue")
# # # #                         continue
# # # #                     data['symbol'] = symbol
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating CE trade")
# # # #                     self.initiate_trade(data, 'CE')

# # # #         # Handle PE (SELL) signals
# # # #         put_start_time = self.account.option_put_start_time
# # # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): PE start time: {put_start_time}")
# # # #         if now_time >= put_start_time and put_trades_today < self.account.option_max_put_trades:
# # # #             losers = self._get_redis_json('fno_losers', [])
# # # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Losers count: {len(losers)}")
# # # #             put_candidates = self._filter_candidates(losers, 'PE')
# # # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered PE candidates: {len(put_candidates)}")
# # # #             for stock in put_candidates:
# # # #                 symbol = stock.get('symbol')
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing PE candidate symbol: {symbol}")
# # # #                 if not symbol or symbol not in fno_stocks or symbol in traded_today:  
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
# # # #                     continue
# # # #                 data = live_ohlc_data.get(symbol)
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
# # # #                 required_keys = ['open', 'high', 'low', 'ltp', 'volume']
# # # #                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):  
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
# # # #                     continue
                
# # # #                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

# # # #                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
# # # #                 if open_price > 0 and pct_change > SHORT_PCT_THRESHOLD:  
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} > threshold {SHORT_PCT_THRESHOLD}, continue")
# # # #                     continue
# # # #                 open_high_diff = (high - open_price) / open_price if open_price > 0 else 0
# # # #                 open_high_diff_ok = open_high_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-high diff pct: {open_high_diff}, OK: {open_high_diff_ok}")

# # # #                 # if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 3000:
# # # #                 condition1 = open_price == high or open_high_diff_ok
# # # #                 condition2 = volume > 4000
# # # #                 condition3 = ltp <= low
# # # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==high or diff OK: {condition1}, vol>3000: {condition2}, ltp>300: {condition3}")
# # # #                 if condition1 and condition2 and condition3:
# # # #                     limits = circuit_limits.get(symbol, {})
# # # #                     lower_limit = limits.get('lower', float('-inf'))
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Lower limit for {symbol}: {lower_limit}")
# # # #                     if ltp <= lower_limit:  
# # # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} <= lower limit {lower_limit}, continue")
# # # #                         continue
# # # #                     data['symbol'] = symbol
# # # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating PE trade")
# # # #                     self.initiate_trade(data, 'PE')

# # # #     def initiate_trade(self, stock_data, option_type):
# # # #         """ 
# # # #         Full trade initiation flow with initial (Best Ask + 0.10) LIMIT order. 
# # # #         Ensures atomic trade creation, placement, and state management.
# # # #         """
# # # #         underlying_symbol = stock_data['symbol']
# # # #         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

# # # #         # CRITICAL CONCURRENCY CONTROL: Acquire a symbol lock immediately.
# # # #         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
# # # #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
# # # #             return

# # # #         reservation_id = None
# # # #         trade = None
# # # #         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
        
# # # #         # Use Redis monitored set to prevent multiple concurrent attempts on the same underlying
# # # #         add_result = redis_client.sadd(monitored_key, underlying_symbol)
# # # #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Added to monitored symbols, result: {add_result}")
        
# # # #         if not add_result:
# # # #             self._release_symbol_lock(underlying_symbol, 'entry');  
# # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Already monitored, releasing lock and returning")
# # # #             return

# # # #         try:
# # # #             # 1. Trade Count Reservation
# # # #             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
# # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Reserved slot ID: {reservation_id}")
# # # #             if not reservation_id:  
# # # #                 raise ValueError("Failed to reserve trade slot (Max Trades Reached).")

# # # #             # 2. Contract Selection
# # # #             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
# # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Found option_symbol: {option_symbol}, lot_size: {lot_size}")
# # # #             if not option_symbol:  
# # # #                 raise ValueError("Could not find a suitable option contract.")

# # # #             quantity = lot_size * self.account.option_lots
# # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Quantity: {quantity}")

# # # #             # 3. Pre-Trade Checks (Liquidity and Max Lot)
# # # #             if not self._check_liquidity(option_symbol, quantity):  
# # # #                 raise ValueError("Liquidity check failed.")

# # # #             max_lot_limit = self.account.option_max_lot_size_limit
# # # #             if max_lot_limit > 0 and lot_size > max_lot_limit:
# # # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Lot size ({lot_size}) exceeds user limit ({max_lot_limit}).")
# # # #                 return

# # # #             # 4. Price Calculation (FIX: Aggressively uses Best Ask + Buffer)
# # # #             limit_price = self._get_initial_entry_price(option_symbol) 
# # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Initial aggressive limit price: {limit_price}")
# # # #             required_capital = limit_price * quantity  
# # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Required capital: {required_capital}")
# # # #             if not self._has_sufficient_capital(required_capital, option_symbol):  
# # # #                 raise ValueError("Insufficient capital.")

# # # #             # 5. Create Trade Record (DB Transaction)
# # # #             with transaction.atomic():
# # # #                 trade = AlgoTrade.objects.create(
# # # #                     account=self.account, symbol=option_symbol, transaction_type='BUY',
# # # #                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
# # # #                     status='PENDING_ENTRY', entry_time=timezone.now(),
# # # #                     entry_chase_count=0, exit_chase_count=0
# # # #                 )
# # # #                 ot_logger.info(f"INITIATE_TRADE ({self.username}): Created DB trade ID: {trade.id} as PENDING_ENTRY.")
# # # #                 self._update_account_trade_count(option_type, 1)

# # # #             # 6. Place Order (Broker API)
# # # #             order_params = {
# # # #                 'variety': self.kite.VARIETY_REGULAR,
# # # #                 'exchange': self.kite.EXCHANGE_NFO, 'tradingsymbol': option_symbol, 
# # # #                 'transaction_type': self.kite.TRANSACTION_TYPE_BUY, 'quantity': quantity, 
# # # #                 'product': self.kite.PRODUCT_MIS, 'order_type': self.kite.ORDER_TYPE_LIMIT, 'price': limit_price
# # # #             }
# # # #             order_id = self._rate_limited_place_order(**order_params)
# # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Placed order ID: {order_id}")

# # # #             # 7. Update Trade & Commit Reservation
# # # #             with transaction.atomic():
# # # #                 trade.entry_order_id = order_id
# # # #                 trade.entry_chase_count = 1  
# # # #                 trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
# # # #                 ot_logger.debug(f"INITIATE_TRADE ({self.username}): Updated DB with order ID and chase count 1")

# # # #             self._commit_reservation(reservation_id, option_type, underlying_symbol)
# # # #             reservation_id = None
# # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Committed reservation")

# # # #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # # #             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Aggressive Limit (Best Ask + 0.10) placed.")

# # # #             # 8. Fallback 1s poll (to catch immediate fill/rejection)
# # # #             time.sleep(1)
# # # #             try:
# # # #                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# # # #                 last_order = order_history[-1] if order_history else None
# # # #                 ot_logger.debug(f"INITIATE_TRADE ({self.username}): Order history last status: {last_order.get('status') if last_order else None}")
# # # #                 if last_order and last_order.get('status') == 'COMPLETE':
# # # #                     self._reconcile_entry_from_event(trade.id, last_order)
# # # #                 elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
# # # #                     # If it's still 'OPEN' (stuck Limit) or immediately failed, trigger chase.
# # # #                     self._chase_stuck_entry(trade, last_order)
# # # #             except Exception as poll_e:
# # # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Fallback poll failed: {poll_e}")

# # # #         except (ValueError, OrderException, GeneralException) as e:
# # # #             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
# # # #             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
            
# # # #             # Rollback: Blacklist, set status to FAILED, and decrement count.
# # # #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # # #             ot_logger.warning(f"INITIATE_TRADE_FAILED ({self.username}): Blacklisted {underlying_symbol} due to failure.")
            
# # # #             if trade and trade.id:
# # # #                 trade.status = 'FAILED'
# # # #                 trade.save()
# # # #             self._update_account_trade_count(option_type, -1)
            
# # # #         finally:
# # # #             if reservation_id:  
# # # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
            
# # # #             # Always ensure the symbol lock is released
# # # #             self._release_symbol_lock(underlying_symbol, 'entry')
# # # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Released entry lock and monitored status for {underlying_symbol}.")

# # # #     def _check_liquidity(self, symbol, quantity_needed):
# # # #         """ Pre-trade liquidity check. """
# # # #         ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Input symbol: {symbol}, quantity_needed: {quantity_needed}")
# # # #         try:
# # # #             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #             depth = live_ohlc_data.get(symbol, {}).get('depth', {})
# # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Depth for {symbol}: {depth}")

# # # #             bids = depth.get('buy', []); asks = depth.get('sell', [])
# # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Bids count: {len(bids)}, Asks count: {len(asks)}")
# # # #             if not bids or not asks:
# # # #                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
# # # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): No bids/asks, LTP fallback: {ltp}")
# # # #                 result = ltp > 0
# # # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Result from LTP check: {result}")
# # # #                 return result

# # # #             best_bid = bids[0]['price']; best_ask = asks[0]['price']
# # # #             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')
# # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Best bid: {best_bid}, ask: {best_ask}, spread: {spread}")

# # # #             if spread > 0.05: 
# # # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Spread {spread} > 0.05, returning False")
# # # #                 return False

# # # #             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
# # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Total ask qty (top 5): {total_ask_quantity}")
# # # #             if total_ask_quantity < quantity_needed: 
# # # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Ask qty {total_ask_quantity} < needed {quantity_needed}, returning False")
# # # #                 return False

# # # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): All checks passed, returning True")
# # # #             return True
# # # #         except Exception as e:
# # # #             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
# # # #             return False

# # # #     def _get_exit_limit_price(self, symbol, is_profit_taking):
# # # #         """ 
# # # #         Calculates padded limit price for exit orders (buy-side depth).
        
# # # #         CRITICAL: The calculated price is set slightly below the Best Bid Price 
# # # #         to ensure the Limit Order is immediately aggressive enough to be filled
# # # #         at or near the Best Bid, preventing the order from getting stuck in the queue.
# # # #         """
# # # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Input symbol: {symbol}, is_profit_taking: {is_profit_taking}")
# # # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # # #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')
# # # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Buy depth: {market_depth}")

# # # #         if not market_depth or not market_depth[0].get('price') or market_depth[0].get('price') <= 0:
# # # #             error_msg = f"Illiquid contract on exit: {symbol} - No Best Bid Price available."
# # # #             ot_logger.error(f"GET_EXIT_LIMIT_PRICE ({self.username}): {error_msg}")
# # # #             raise ValueError(error_msg) # Force failure if no liquidity to avoid impossible price

# # # #         best_bid_price = market_depth[0]['price']
# # # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Best bid: {best_bid_price}")

# # # #         if is_profit_taking:
# # # #             # Use full padding (5%) for profit taking (maximizes fill speed, minor price reduction).
# # # #             padding_factor = ORDER_PADDING_PCT 
# # # #             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Profit taking padding: {padding_factor}")
# # # #         else:
# # # #             # Use reduced padding (2.5%) for stop loss/trailing SL (aggressive sell-off with slightly less price damage).
# # # #             padding_factor = ORDER_PADDING_PCT / 2 
# # # #             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Loss cut padding: {padding_factor}")


# # # #         # Calculate aggressive limit price: Best Bid * (1 - padding_factor)
# # # #         padded_price = best_bid_price * (1 - padding_factor)
        
# # # #         # Ensure the padded price is not zero or negative (a safeguard for deep OTM options)
# # # #         if padded_price <= 0.05: # Keep a minimum price floor for very cheap options
# # # #             padded_price = 0.10
# # # #             ot_logger.warning(f"GET_EXIT_LIMIT_PRICE ({self.username}): Padded price fell near zero, using minimum floor 0.10.")
        
# # # #         price = round_to_tick(padded_price)
# # # #         ot_logger.info(f"GET_EXIT_LIMIT_PRICE ({self.username}): Final Exit Limit Price: {price} (Base Bid: {best_bid_price})")
# # # #         return price

# # # #     def _batch_update_watermarks(self):
# # # #         """ Batches DB updates for high/low watermarks every 5 seconds. """
# # # #         current_time = time.time()
# # # #         time_since_update = current_time - self.last_watermark_update_time
# # # #         ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Time since last: {time_since_update}s")
# # # #         if time_since_update > 5:
# # # #             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # # #             ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Trades to update: {len(trades_to_update)}")
# # # #             if trades_to_update:
# # # #                 try:
# # # #                     updated_count = AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
# # # #                     ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Bulk update affected rows: {updated_count}")
# # # #                     self.last_watermark_update_time = current_time
# # # #                 except Exception as e:
# # # #                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

# # # #     def _get_redis_json(self, key, default=None):
# # # #         """ Safely retrieves and parses JSON from Redis. """
# # # #         ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Key: {key}, default: {default}")
# # # #         try:
# # # #             raw = redis_client.get(key)
# # # #             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Raw value type: {type(raw)}, value: {raw}")
# # # #             result = json.loads(raw) if raw else default
# # # #             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Parsed result type: {type(result)}")
# # # #             return result
# # # #         except (redis.RedisError, json.JSONDecodeError, TypeError) as e:
# # # #             ot_logger.warning(f"GET_REDIS_JSON ({self.username}): Error for key {key}: {e}, returning default")
# # # #             return default

# # # #     def _get_redis_set(self, key):
# # # #         """ Retrieves a Redis set, decoding bytes. """
# # # #         ot_logger.debug(f"GET_REDIS_SET ({self.username}): Key: {key}")
# # # #         try:
# # # #             raw_set = redis_client.smembers(key) or set()
# # # #             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Raw set size: {len(raw_set)}")
# # # #             result = {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# # # #             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Decoded set: {result}")
# # # #             return result
# # # #         except redis.RedisError as e:
# # # #             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
# # # #             return set()

# # # #     def _filter_candidates(self, candidates, option_type):
# # # #         """
# # # #         Filters signal candidates by sector (if enabled) and change threshold.
# # # #         Prioritizes top sectors for better signal quality.
# # # #         """
# # # #         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Input candidates count: {len(candidates)}, option_type: {option_type}")
# # # #         if not candidates:
# # # #             ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): No candidates, returning empty list")
# # # #             return []
# # # #         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

# # # #         if self.account.option_use_sector_filter:
# # # #             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
# # # #             sectors = self._get_redis_json(key, [])
# # # #             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
# # # #             ot_logger.debug(f"FILTER ({self.username}): Sector filter enabled, key: {key}, allowed sectors count: {len(allowed_sectors)}")
# # # #             original_count = len(candidates)
# # # #             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
# # # #             ot_logger.info(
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

# # # #         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Final filtered count: {len(candidates)}")
# # # #         return candidates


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
# # # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type, retry_if_exception_type

# # # # Assuming these models and utilities are available in the project structure
# # # from .models import Account, AlgoTrade 
# # # from .utils import (
# # #     is_market_open, get_kite, get_strike_step, send_telegram_message,
# # #     round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection, get_option_ltp
# # # )

# # # # Initialize logger for options trading module
# # # ot_logger = logging.getLogger(__name__)

# # # # Global Redis client connection for caching and pub/sub
# # # redis_client = get_redis_connection()

# # # # --- Timezone Setup ---
# # # # Define IST timezone for all date/time operations in Indian market context
# # # IST = pytz.timezone('Asia/Kolkata')

# # # # --- Constants ---
# # # MAX_CHASES = 5  # FIX: Reduced from 25 to prevent order exhaustion
# # # DAYS_FOR_EXPIRY_ROLLOVER = 3
# # # AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# # # ORDER_PADDING_PCT = 0.02 
# # # LOCK_TIMEOUT_SECONDS = 10
# # # KITE_RATE_LIMIT_PER_SEC = 10
# # # RATE_LIMIT_KEY_PREFIX = "kite_rate_limit"
# # # INITIAL_ENTRY_BUFFER = 0.10
# # # MAX_CHASE_PAUSE_SECONDS = 5 
# # # DAILY_ORDER_LIMIT = 2500  # FIX: Halt trading before hitting 3000
# # # DAILY_ORDER_KEY_PREFIX = "daily_orders"  # FIX: Global counter key prefix


# # # def json_date_converter(o):
# # #     """
# # #     Converts date objects to ISO 8601 string format for JSON serialization.
# # #     This ensures compatibility when storing/retrieving dates in Redis or JSON dumps.
# # #     """
# # #     ot_logger.debug(f"JSON_DATE_CONVERTER: Input object type: {type(o)}, value: {o}")
# # #     if isinstance(o, date):
# # #         result = o.isoformat()
# # #         ot_logger.debug(f"JSON_DATE_CONVERTER: Converted date {o} to ISO string: {result}")
# # #         return result
# # #     else:
# # #         error_msg = f"Object of type {o.__class__.__name__} is not JSON serializable"
# # #         ot_logger.error(f"JSON_DATE_CONVERTER: TypeError raised: {error_msg}")
# # #         raise TypeError(error_msg)


# # # def cache_nfo_instruments_for_day():
# # #     """
# # #     Fetches all NFO (Nifty Futures & Options) instruments from the broker API
# # #     and caches them in Redis for fast access by trading clients throughout the day.
# # #     """
# # #     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
# # #     try:
# # #         ot_logger.debug("NFO_CACHE: Querying for master account...")
# # #         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# # #         ot_logger.debug(f"NFO_CACHE: Master account query result: {master_account}")
# # #         if not master_account:
# # #             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
# # #             return

# # #         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
# # #         kite = get_kite(master_account)
# # #         ot_logger.debug(f"NFO_CACHE: Kite instance obtained for account: {master_account.id}")
# # #         nfo_list = kite.instruments("NFO")
# # #         ot_logger.debug(f"NFO_CACHE: Fetched NFO instruments list length: {len(nfo_list)}")

# # #         structured_instruments = defaultdict(list)
# # #         ot_logger.debug(f"NFO_CACHE: Initial structured_instruments: {dict(structured_instruments)}")
# # #         for inst in nfo_list:
# # #             ot_logger.debug(f"NFO_CACHE: Processing instrument: {inst}")
# # #             if 'expiry' in inst and isinstance(inst['expiry'], date):
# # #                 inst['expiry'] = inst['expiry'].isoformat()
# # #                 ot_logger.debug(f"NFO_CACHE: Converted expiry date to ISO: {inst['expiry']}")
            
# # #             underlying = inst.get('name')
# # #             ot_logger.debug(f"NFO_CACHE: Underlying for inst: {underlying}")
# # #             if underlying:
# # #                 structured_instruments[underlying].append(inst)
# # #                 ot_logger.debug(f"NFO_CACHE: Added to structured_instruments[{underlying}]: {inst['tradingsymbol']}")

# # #         ot_logger.debug(f"NFO_CACHE: Final structured_instruments keys: {list(structured_instruments.keys())}, total entries: {sum(len(v) for v in structured_instruments.values())}")
# # #         if structured_instruments:
# # #             cache_data = json.dumps(structured_instruments)
# # #             ot_logger.debug(f"NFO_CACHE: JSON serialized data length: {len(cache_data)}")
# # #             redis_client.set('nfo_instrument_cache', cache_data, ex=86400)
# # #             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
# # #         else:
# # #             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
# # #     except Exception as e:
# # #         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# # # class OptionsTradingClient:
# # #     """
# # #     Manages all live options trading logic for a single user account.
# # #     *** CRITICAL CHANGE: Only Limit Orders are used for all transactions (Entry, Exit, Chase, Square-off). ***
# # #     """
# # #     def __init__(self, account):
# # #         """
# # #         Initializes the trading client for the given account.
# # #         """
# # #         ot_logger.debug(f"OPTIONS_INIT: Input account ID: {account.id}")
# # #         self.account = account
# # #         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
# # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set username: {self.username}")
# # #         self.kite = get_kite(account)
# # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Kite instance obtained")
# # #         self.is_running = True
# # #         self.lock = threading.Lock()
# # #         self.nfo_instruments = {}
# # #         self.nfo_lookup_map = {}
# # #         self.open_trades_cache = {}
# # #         self.last_settings_refresh = time.time()
# # #         self.last_watermark_update_time = time.time()
# # #         self.MAX_EXIT_CHASE_ATTEMPTS = MAX_CHASES  # FIX: Now 5
# # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set MAX_EXIT_CHASE_ATTEMPTS: {self.MAX_EXIT_CHASE_ATTEMPTS}")

# # #         # Generate daily Redis keys
# # #         today_str = datetime.now(IST).date().isoformat()
# # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Today string: {today_str}")
# # #         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
# # #         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
# # #         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
# # #         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
# # #         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
# # #         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
# # #         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
# # #         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
# # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # #         self.daily_orders_key = f"{DAILY_ORDER_KEY_PREFIX}:{self.account.id}:{today_str}"  # FIX: New global order counter
# # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Generated Redis keys: wallet={self.wallet_key}, traded={self.traded_symbols_key}, daily_orders={self.daily_orders_key}, etc.")

# # #         # Setup Redis Pub/Sub for order updates
# # #         self.redis_pubsub = redis_client.pubsub()
# # #         self.order_update_channel = f"order_updates:{self.account.id}"
# # #         self.websocket_pubsub_channel = 'subscribe_tokens'
# # #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): PubSub channel: {self.order_update_channel}")

# # #         try:
# # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
# # #             if not redis_client: raise ConnectionError("Redis client unavailable.")
# # #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Redis client check: OK")
# # #             if not all([self.account.option_wallet > 0, self.account.option_lots > 0, self.account.option_max_total_trades > 0]):
# # #                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
# # #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Account config check: wallet={self.account.option_wallet}, lots={self.account.option_lots}, max_trades={self.account.option_max_total_trades}")
# # #             if not self._load_nfo_instruments_from_cache():
# # #                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
# # #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): NFO load check: OK")
            
# # #             self._sync_option_trade_and_pnl_from_db()
# # #             self.load_open_trades() # This includes the new logic to sync counts from DB
            
# # #             # FIX: Initialize daily order counter
# # #             redis_client.set(self.daily_orders_key, 0, ex=86400)
            
# # #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

# # #         except Exception as e:
# # #             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
# # #             self.is_running = False

# # #     def _get_daily_order_count(self):
# # #         """ FIX: Fetch current daily order count from Redis. """
# # #         count = int(redis_client.get(self.daily_orders_key) or 0)
# # #         ot_logger.debug(f"DAILY_ORDER_COUNT ({self.username}): Current count: {count}")
# # #         return count

# # #     def _increment_daily_order_count(self):
# # #         """ FIX: Increment and check if over limit. Returns True if under limit. """
# # #         pipe = redis_client.pipeline()
# # #         pipe.incr(self.daily_orders_key)
# # #         pipe.expire(self.daily_orders_key, 86400)
# # #         new_count = int(pipe.execute()[0])
# # #         ot_logger.debug(f"INCREMENT_DAILY_ORDERS ({self.username}): New count: {new_count}")
# # #         if new_count > DAILY_ORDER_LIMIT:
# # #             ot_logger.warning(f"DAILY_ORDER_LIMIT ({self.username}): Exceeded {DAILY_ORDER_LIMIT}. Halting trading.")
# # #             send_telegram_message(f"🚨 Order limit alert for {self.username}: {new_count}/{DAILY_ORDER_LIMIT + 500} reached.")  # Buffer to 3000
# # #             self.is_running = False
# # #             return False
# # #         return True

# # #     def _rate_limited_api_call(self, func, *args, **kwargs):
# # #         """ Rate limiter for Kite API calls using Redis ZSET sliding window (10 requests/sec). """
# # #         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Input func: {func.__name__}, args: {args}, kwargs: {kwargs}")
# # #         key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
# # #         limit = KITE_RATE_LIMIT_PER_SEC
# # #         now = time.time()
# # #         window = 1.0
# # #         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Rate limit key: {key}, limit: {limit}, window: {window}, now: {now}")
# # #         while True:
# # #             pipe = redis_client.pipeline()
# # #             recent_count = redis_client.zcount(key, now - window, now)
# # #             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Recent count in window: {recent_count}")
# # #             if recent_count < limit:
# # #                 pipe.zadd(key, {str(now): now})
# # #                 pipe.zremrangebyscore(key, 0, now - window)
# # #                 pipe.expire(key, int(window * 2))
# # #                 pipe.execute()
# # #                 ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Acquired slot in rate limit window")
# # #                 break
# # #             else:
# # #                 ot_logger.warning(f"RATE_LIMIT ({self.username}): Hit {limit}/sec for {func.__name__}. Backoff 0.1s.")
# # #                 time.sleep(0.1)
# # #                 now = time.time()
# # #         try:
# # #             result = func(*args, **kwargs)
# # #             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Func {func.__name__} executed successfully, result type: {type(result)}")
# # #             return result
# # #         except Exception as e:
# # #             ot_logger.error(f"RATE_LIMITED_CALL ({self.username}): {func.__name__} failed: {e}")
# # #             raise

# # #     def _rate_limited_place_order(self, **kwargs):
# # #         """ Rate-limited wrapper for kite.place_order with retry logic. """
# # #         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Input kwargs: {kwargs}")
# # #         # FIX: Exclude insufficient funds from retries to avoid burning orders
# # #         @retry(
# # #             stop=stop_after_attempt(3), 
# # #             wait=wait_exponential(multiplier=0.2, min=0.5, max=2), 
# # #             retry=retry_if_not_exception_type((TokenException, OrderException))  # FIX: Don't retry funds errors
# # #         )
# # #         def place_with_limit(**kw):
# # #             log_kwargs = kw.copy()
# # #             ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
# # #             try:
# # #                 # FIX: Check daily order limit before placing
# # #                 if not self._increment_daily_order_count():
# # #                     raise OrderException("Daily order limit exceeded.")
                
# # #                 # Ensure it's always a LIMIT order
# # #                 current_order_type = kw.get('order_type')
# # #                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Current order_type: {current_order_type}")
# # #                 if current_order_type != self.kite.ORDER_TYPE_LIMIT:
# # #                     error_msg = "Only LIMIT orders are allowed."
# # #                     ot_logger.error(f"PLACE_ORDER ({self.username}): Attempted to place non-LIMIT order. Aborting. Error: {error_msg}")
# # #                     raise OrderException(error_msg)
                
# # #                 order_id = self._rate_limited_api_call(self.kite.place_order, **kw)
# # #                 ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
# # #                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Order ID type: {type(order_id)}, value: {order_id}")
# # #                 return order_id
# # #             except OrderException as e:
# # #                 if "insufficient funds" in str(e).lower() or "margin" in str(e).lower():
# # #                     ot_logger.error(f"PLACE_ORDER ({self.username}): Insufficient funds - failing fast without retry: {e}")
# # #                     # FIX: Re-check margins and raise custom error
# # #                     self._validate_live_margins(kw.get('tradingsymbol'), kw.get('quantity'))
# # #                     raise  # Re-raise to stop retry
# # #                 ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
# # #                 raise

# # #         result = place_with_limit(**kwargs)
# # #         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Final result: {result}")
# # #         return result

# # #     # def _validate_live_margins(self, symbol, quantity):
# # #     #     """ FIX: Fetch live margins and validate before placement. """
# # #     #     try:
# # #     #         margins = self._rate_limited_api_call(self.kite.margins, segment='equity')
# # #     #         available_margin = margins.get('equity', {}).get('available', {}).get('live_balance', 0) or 0
# # #     #         ot_logger.debug(f"MARGIN_CHECK ({self.username}): Available margin for {symbol}: {available_margin}")
            
# # #     #         # Estimate required: premium (from LTP) + span/exposure (rough: 20% of notional for OTM options)
# # #     #         ltp_data = self._get_redis_json('live_nfo_ohlc_data').get(symbol, {})
# # #     #         premium = ltp_data.get('ltp', 0)
# # #     #         notional = premium * quantity
# # #     #         estimated_span = notional * 0.20  # Conservative estimate for MIS options
# # #     #         required_margin = premium * quantity + estimated_span
            
# # #     #         if available_margin < required_margin:
# # #     #             error_msg = f"Insufficient live margin for {symbol}: Required ~{required_margin:.2f}, Available {available_margin:.2f}"
# # #     #             ot_logger.error(f"MARGIN_VALIDATION ({self.username}): {error_msg}")
# # #     #             raise OrderException(error_msg)
# # #     #         ot_logger.info(f"MARGIN_VALIDATION ({self.username}): Passed for {symbol} (Req: {required_margin:.2f}, Avail: {available_margin:.2f})")
# # #     #     except Exception as e:
# # #     #         ot_logger.error(f"MARGIN_VALIDATION ({self.username}): Failed to fetch margins: {e}")
# # #     #         raise OrderException(f"Margin check failed: {e}")

# # #     def _validate_live_margins(self, symbol, quantity):
# # #         try:
# # #             margins = self._rate_limited_api_call(self.kite.margins, segment='equity')
# # #             ot_logger.debug(f"MARGIN_CHECK ({self.username}): Full margins response: {margins}")
# # #             available_margin = margins.get('equity', {}).get('available', {}).get('live_balance', 0) or 0
# # #             ot_logger.debug(f"MARGIN_CHECK ({self.username}): Extracted available_margin: {available_margin}")
            
# # #             # Log if response is empty or missing keys
# # #             if not margins or 'equity' not in margins or 'available' not in margins.get('equity', {}):
# # #                 ot_logger.warning(f"MARGIN_CHECK ({self.username}): Invalid margins response: {margins}")
# # #                 send_telegram_message(f"🚨 Invalid margins response for {self.username}: {margins}")
            
# # #             # Get LTP for order params
# # #             ltp_data = self._get_redis_json('live_nfo_ohlc_data').get(symbol, {})
# # #             ltp = ltp_data.get('ltp', 0)
# # #             ot_logger.debug(f"MARGIN_CHECK ({self.username}): LTP for {symbol}: {ltp}")
# # #             if ltp <= 0:
# # #                 raise ValueError(f"No valid LTP for {symbol}")

# # #             # Calculate exact required margin using kite.order_margins
# # #             order_params = [{
# # #                 'exchange': self.kite.EXCHANGE_NFO,
# # #                 'tradingsymbol': symbol,
# # #                 'transaction_type': self.kite.TRANSACTION_TYPE_BUY,
# # #                 'variety': self.kite.VARIETY_REGULAR,
# # #                 'product': self.kite.PRODUCT_MIS,
# # #                 'order_type': self.kite.ORDER_TYPE_LIMIT,
# # #                 'quantity': quantity,
# # #                 'price': ltp
# # #             }]
# # #             margin_req = self._rate_limited_api_call(self.kite.order_margins, order_params)[0].get('total', 0)
# # #             ot_logger.debug(f"MARGIN_CHECK ({self.username}): Required margin for {symbol}: {margin_req}")

# # #             if available_margin < margin_req:
# # #                 error_msg = f"Insufficient live margin for {symbol}: Required ~{margin_req:.2f}, Available {available_margin:.2f}"
# # #                 ot_logger.error(f"MARGIN_VALIDATION ({self.username}): {error_msg}")
# # #                 send_telegram_message(f"🚨 {error_msg} for {self.username}")
# # #                 raise OrderException(error_msg)
# # #             ot_logger.info(f"MARGIN_VALIDATION ({self.username}): Passed for {symbol} (Req: {margin_req:.2f}, Avail: {available_margin:.2f})")
# # #         except Exception as e:
# # #             ot_logger.error(f"MARGIN_VALIDATION ({self.username}): Failed to fetch margins: {e}", exc_info=True)
# # #             raise OrderException(f"Margin check failed: {e}")
# # #     def _load_nfo_instruments_from_cache(self):
# # #         """ Loads pre-cached NFO instruments from Redis and builds a lookup map. """
# # #         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
# # #         try:
# # #             cache_key = 'nfo_instrument_cache'
# # #             ot_logger.debug(f"NFO_LOAD ({self.username}): Fetching from Redis key: {cache_key}")
# # #             nfo_cache_raw = redis_client.get(cache_key)
# # #             ot_logger.debug(f"NFO_LOAD ({self.username}): Raw cache data type: {type(nfo_cache_raw)}, value: {nfo_cache_raw}")
# # #             if nfo_cache_raw:
# # #                 if isinstance(nfo_cache_raw, bytes): 
# # #                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
# # #                     ot_logger.debug(f"NFO_LOAD ({self.username}): Decoded bytes to string")
# # #                 self.nfo_instruments = json.loads(nfo_cache_raw)
# # #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Loaded nfo_instruments keys: {list(self.nfo_instruments.keys())}")
# # #                 self.nfo_lookup_map = {}
# # #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Initial nfo_lookup_map: {self.nfo_lookup_map}")
# # #                 for underlying, contracts in self.nfo_instruments.items():
# # #                     ot_logger.debug(f"NFO_LOAD ({self.username}): Processing underlying: {underlying}, contracts count: {len(contracts)}")
# # #                     for inst in contracts:
# # #                         tradingsymbol = inst.get('tradingsymbol')
# # #                         ot_logger.debug(f"NFO_LOAD ({self.username}): Processing inst tradingsymbol: {tradingsymbol}")
# # #                         if tradingsymbol:
# # #                             token = inst.get('instrument_token') or inst.get('token')
# # #                             ot_logger.debug(f"NFO_LOAD ({self.username}): Token for {tradingsymbol}: {token}")
# # #                             if token:
# # #                                 self.nfo_lookup_map[tradingsymbol] = inst
# # #                                 ot_logger.debug(f"NFO_LOAD ({self.username}): Added to lookup_map: {tradingsymbol} -> {inst['name']}")
# # #                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
# # #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Final nfo_lookup_map size: {len(self.nfo_lookup_map)}")
# # #                 return True
# # #             else:
# # #                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
# # #                 return False
# # #         except (redis.RedisError, json.JSONDecodeError) as e:
# # #             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
# # #             return False

# # #     def _subscribe_open_trade_token(self, symbol):
# # #         """ Publishes the instrument token of a newly opened trade to the FnoTickerManager via Redis Pub/Sub. """
# # #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Input symbol: {symbol}")
# # #         inst = self.nfo_lookup_map.get(symbol)
# # #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Found inst for {symbol}: {inst}")
# # #         token = safe_int(inst.get('instrument_token') or inst.get('token')) if inst else None
# # #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Extracted token: {token}")
# # #         if token:
# # #             try:
# # #                 pub_data = json.dumps([token])
# # #                 ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Publishing data: {pub_data} to channel: {self.websocket_pubsub_channel}")
# # #                 redis_client.publish(self.websocket_pubsub_channel, pub_data)
# # #                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
# # #             except Exception as e:
# # #                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
# # #         else:
# # #             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}.")

# # #     def _listen_for_order_updates(self):
# # #         """ Dedicated thread for real-time order status updates from Pub/Sub. """
# # #         ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Starting listener thread for channel: {self.order_update_channel}")
# # #         try:
# # #             self.redis_pubsub.subscribe(self.order_update_channel)
# # #             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Subscribed to channel")
# # #             for message in self.redis_pubsub.listen():
# # #                 ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Received message type: {message.get('type')}, data: {message.get('data')}")
# # #                 if message['type'] == 'message':
# # #                     order_data = json.loads(message['data'])
# # #                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Parsed order_data: {order_data}")
# # #                     order_id = order_data.get('order_id')
# # #                     order_status = order_data.get('status')
# # #                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

# # #                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
# # #                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Found trade_to_reconcile: {trade_to_reconcile.id if trade_to_reconcile else None}")
                    
# # #                     if trade_to_reconcile:
# # #                         if order_status == 'COMPLETE':
# # #                             current_status = trade_to_reconcile.status
# # #                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Trade status: {current_status}")
# # #                             if current_status == 'PENDING_ENTRY':
# # #                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# # #                             elif current_status == 'PENDING_EXIT':
# # #                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

# # #                         elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
# # #                             # Trigger chase logic for stuck limit orders
# # #                             current_status = trade_to_reconcile.status
# # #                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Handling non-complete status {order_status} for trade status {current_status}")
# # #                             if current_status == 'PENDING_ENTRY':
# # #                                 self._chase_stuck_entry(trade_to_reconcile, order_data)
# # #                             elif current_status == 'PENDING_EXIT':
# # #                                 self._chase_stuck_exit(trade_to_reconcile)

# # #         except Exception as e:
# # #             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

# # #     def _acquire_symbol_lock(self, symbol, lock_type):
# # #         """ Acquires a Redis-based distributed lock. """
# # #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Attempting to acquire lock for symbol: {symbol}, type: {lock_type}")
# # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Lock key: {lock_key}")
# # #         result = redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)
# # #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Set result: {result}")
# # #         return result

# # #     def _release_symbol_lock(self, symbol, lock_type):
# # #         """ Releases the Redis lock. """
# # #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Releasing lock for symbol: {symbol}, type: {lock_type}")
# # #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# # #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Lock key: {lock_key}")
# # #         deleted_count = redis_client.delete(lock_key)
# # #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Deleted count: {deleted_count}")

# # #     @transaction.atomic
# # #     def _chase_stuck_entry(self, trade, order_data):
# # #         """ Handles stuck entry by placing a new Padded Limit Order if initial (Best Ask + 0.10) fails. """
# # #         ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Input trade ID: {trade.id}, order_data: {order_data}")
# # #         if not self._acquire_symbol_lock(trade.id, 'entry'):
# # #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Could not acquire lock for trade {trade.id}. Skipping.")
# # #             return

# # #         try:
# # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Fetching trade from DB with select_for_update")
# # #             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Current trade status: {trade.status}")

# # #             if trade.status != 'PENDING_ENTRY': 
# # #                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Trade status changed to {trade.status}, returning")
# # #                 return
            
# # #             # Increment chase count on failure
# # #             trade.entry_chase_count = (trade.entry_chase_count or 0) + 1
# # #             trade.save(update_fields=['entry_chase_count'])
# # #             chase_count = trade.entry_chase_count
# # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Incremented entry_chase_count to {chase_count}")

# # #             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
# # #                 self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry failed after max chases ({chase_count}).")
# # #                 ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed after max chases. Rolled back.")
# # #                 return
            
# # #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Entry for {trade.symbol} failed. Initiating Padded Limit chase attempt {chase_count}.")

# # #             # FIX: 1. Cancel previous order ONLY if order_id exists
# # #             if trade.entry_order_id:
# # #                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Attempting to cancel previous order ID: {trade.entry_order_id}")
# # #                 try:
# # #                     self._rate_limited_api_call(self.kite.cancel_order, order_id=trade.entry_order_id, variety=self.kite.VARIETY_REGULAR)  # FIX: Explicit kwargs
# # #                     ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Cancelled previous order successfully")
# # #                 except Exception as cancel_e:
# # #                     ot_logger.warning(f"CHASE_STUCK_ENTRY ({self.username}): Failed to cancel previous order: {cancel_e}")
# # #             else:
# # #                 ot_logger.warning(f"CHASE_STUCK_ENTRY ({self.username}): No entry_order_id to cancel. Skipping.")

# # #             # FIX: 2. Validate live margins before new placement
# # #             self._validate_live_margins(trade.symbol, trade.quantity)

# # #             # 3. Calculate new Padded Limit Price (aggressive 5% pad)
# # #             limit_price = self._get_padded_entry_price(trade.symbol)
# # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Calculated padded entry price: {limit_price}")
            
# # #             # 4. Place new Padded Limit Order
# # #             new_order_id = self._rate_limited_place_order(
# # #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # #                 tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
# # #                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
# # #             )
# # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Placed new order ID: {new_order_id}")

# # #             # 5. Update DB with new order ID
# # #             trade.entry_order_id = new_order_id
# # #             trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
# # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Updated DB with new order ID and chase count")

# # #             ot_logger.info(f"CHASE_ENTRY ({self.username}): New Padded Limit Entry placed. Attempt: {trade.entry_chase_count}")

# # #         except Exception as e:
# # #             ot_logger.error(f"CHASE_ENTRY ({self.username}): Error during entry chase: {e}", exc_info=True)
# # #             self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Chase order placement failed.")
# # #         finally:
# # #             self._release_symbol_lock(trade.id, 'entry')
# # #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Released entry lock for trade {trade.id}")

# # #     @transaction.atomic
# # #     def _chase_stuck_exit(self, trade):
# # #         """
# # #         *** LIMIT ORDER ONLY CHASE WITH 5-RETRY AND 5S PAUSE ***
# # #         Chases a stuck exit order by cancelling the original and placing a new Padded Limit Order.
# # #         If max chases (5) are reached, it pauses for 5s and resets the count for a full retry cycle.
# # #         """
# # #         ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Input trade ID: {trade.id}")
# # #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# # #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping chase.")
# # #             return

# # #         try:
# # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Fetching trade from DB with select_for_update")
# # #             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current trade status: {trade.status}")

# # #             if trade.status != 'PENDING_EXIT': 
# # #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Trade status changed to {trade.status}, returning")
# # #                 return

# # #             chase_count = trade.exit_chase_count or 0
# # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current exit_chase_count: {chase_count}")

# # #             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
# # #                 ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({self.MAX_EXIT_CHASE_ATTEMPTS}) reached for {trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
# # #                 time.sleep(MAX_CHASE_PAUSE_SECONDS)
# # #                 chase_count = 0
# # #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Reset chase_count to 0 after pause")
            
# # #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

# # #             # FIX: 1. Cancel the previous failed order ONLY if order_id exists
# # #             if trade.exit_order_id:
# # #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Attempting to cancel previous order ID: {trade.exit_order_id}")
# # #                 try:
# # #                     self._rate_limited_api_call(self.kite.cancel_order, order_id=trade.exit_order_id, variety=self.kite.VARIETY_REGULAR)  # FIX: Explicit kwargs
# # #                     ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Cancelled previous order successfully")
# # #                 except Exception as cancel_e:
# # #                     ot_logger.warning(f"CHASE_STUCK_EXIT ({self.username}): Failed to cancel previous order: {cancel_e}")
# # #             else:
# # #                 ot_logger.warning(f"CHASE_STUCK_EXIT ({self.username}): No exit_order_id to cancel. Skipping.")

# # #             # FIX: 2. For exits, margin is usually available (selling), but validate anyway
# # #             self._validate_live_margins(trade.symbol, trade.quantity)

# # #             # 3. Place new Padded Limit Order (aggressive padding for exit fill)
# # #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
# # #             # Always treat a chase as an urgent/loss-cut scenario for maximum aggression.
# # #             exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=False) 
# # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Calculated aggressive exit price: {exit_price}")
            
# # #             new_order_id = self._rate_limited_place_order(
# # #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # #                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # #                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# # #             )
# # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Placed new order ID: {new_order_id}")

# # #             # 4. Update DB with new order ID and increment chase count
# # #             trade.exit_order_id = new_order_id
# # #             trade.exit_chase_count = chase_count + 1
# # #             trade.save(update_fields=['exit_order_id', 'exit_chase_count'])
# # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Updated DB with new order ID and chase count: {trade.exit_chase_count}")

# # #             ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {trade.exit_chase_count}")
            
# # #         except Exception as e:
# # #             ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
# # #         finally:
# # #             self._release_symbol_lock(trade.id, 'exit')
# # #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Released exit lock for trade {trade.id}")

# # #     @transaction.atomic
# # #     def _fallback_poll_exit(self, trade_id):
# # #         """ 
# # #         Fallbacks polling thread for exit orders (Limit Order Chase only). 
# # #         FIX: Reduced to 5 iterations; inside transaction to prevent 'select_for_update' error.
# # #         """
# # #         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Starting poll for trade ID: {trade_id}, max iterations: 5")  # FIX: Reduced from 15
# # #         for iteration in range(5):  # FIX: Reduced to 5
# # #             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Iteration {iteration + 1}")
# # #             time.sleep(2 + iteration * 0.5)  # FIX: Stagger sleeps to avoid bursts
# # #             try:
# # #                 # Fetch trade with lock inside the transaction
# # #                 trade = AlgoTrade.objects.select_for_update().get(id=trade_id) 
# # #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Fetched trade status: {trade.status}")
                
# # #                 if trade.status != 'PENDING_EXIT': 
# # #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Status changed to {trade.status}, returning")
# # #                     return
# # #                 order_id = trade.exit_order_id
# # #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order ID: {order_id}")
# # #                 if not order_id: 
# # #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): No order ID, returning")
# # #                     return
                
# # #                 # Check broker status
# # #                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# # #                 last_order = order_history[-1] if order_history else None
                
# # #                 if last_order:
# # #                     status = last_order.get('status')
# # #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order status: {status}")
                    
# # #                     if status == 'COMPLETE':
# # #                         # Use on_commit to reconcile only after the current transaction completes successfully
# # #                         transaction.on_commit(lambda: self._reconcile_exit_from_event(trade_id, last_order))
# # #                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Reconciled COMPLETE exit via transaction commit hook")
# # #                         return
# # #                     elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
# # #                         # The chase function is designed to handle concurrency and will cancel the old order
# # #                         self._chase_stuck_exit(trade)
# # #                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Triggered chase for status {status}")
# # #                         return
# # #             except Exception as e:
# # #                 ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")
        
# # #         # Final check if max iterations reached and still PENDING_EXIT
# # #         try:
# # #             # We must use the unlocked version here since this code executes outside the loop's implicit transaction
# # #             trade = AlgoTrade.objects.get(id=trade_id) 
# # #             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check - trade status: {trade.status}")
# # #             if trade.status == 'PENDING_EXIT':
# # #                 ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
# # #                 # We chase using the unlocked object, _chase_stuck_exit handles the atomic lock inside its function
# # #                 self._chase_stuck_exit(trade) 
# # #         except Exception as e:
# # #             ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

# # #     @transaction.atomic
# # #     def _reconcile_entry_from_event(self, trade_id, order_data):
# # #         """ Reconciles entry on COMPLETE, updates status/watermarks, and resets chase count. """
# # #         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
# # #         if not self._acquire_symbol_lock(trade_id, 'entry'):
# # #             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # #             return
# # #         trade = None
# # #         try:
# # #             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
# # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # #             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
# # #             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_ENTRY':
# # #                 filled_quantity = order_data.get('filled_quantity', 0)
# # #                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Filled quantity: {filled_quantity}")
# # #                 if filled_quantity > 0:
# # #                     trade.status = 'OPEN'
# # #                     trade.entry_price = order_data['average_price']
# # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Set entry_price: {trade.entry_price}")
# # #                     trade.quantity = filled_quantity
# # #                     trade.high_water_mark = trade.entry_price
# # #                     trade.low_water_mark = trade.entry_price
# # #                     trade.entry_chase_count = 0 # Reset on successful fill
# # #                     trade.save()
# # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Saved trade updates, status: OPEN")
# # #                     self.open_trades_cache[trade.id] = trade
# # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added to open_trades_cache, size now: {len(self.open_trades_cache)}")
# # #                     redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added symbol to monitored: {trade.symbol}")
# # #                     self._subscribe_open_trade_token(trade.symbol)
# # #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetched live_nfo_ohlc_data keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}")
# # #                     if live_nfo_ohlc_data:
# # #                         ltp_data = live_nfo_ohlc_data.get(trade.symbol)
# # #                         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
# # #                         if ltp_data and ltp_data.get('ltp', 0) > 0:
# # #                             self.check_exit_conditions(trade, ltp_data)
# # #                             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Checked exit conditions with LTP: {ltp_data.get('ltp')}")
# # #         except AlgoTrade.DoesNotExist: 
# # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found.")
# # #         except Exception as e: 
# # #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
# # #         finally:
# # #             if trade: 
# # #                 self._release_symbol_lock(trade.id, 'entry')
# # #                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Released entry lock for {trade.id}")

# # #     @transaction.atomic
# # #     def _reconcile_exit_from_event(self, trade_id, order_data):
# # #         """ Reconciles exit on COMPLETE, calculates P&L, removes from cache, and resets chase count. """
# # #         ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
# # #         if not self._acquire_symbol_lock(trade_id, 'exit'):
# # #             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# # #             return
# # #         trade = None
# # #         try:
# # #             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
# # #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# # #             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
# # #             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_EXIT':
# # #                 trade.status = 'CLOSED'
# # #                 trade.exit_price = order_data['average_price']
# # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Set exit_price: {trade.exit_price}")
# # #                 trade.exit_time = timezone.now()
# # #                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Calculated PNL: {pnl}")
# # #                 trade.pnl = pnl
# # #                 trade.exit_chase_count = 0 # Reset on successful fill
# # #                 trade.save()
# # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Saved trade updates, status: CLOSED, PNL: {pnl}")
# # #                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
# # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Incremented daily PNL key by {pnl}")
# # #                 self.open_trades_cache.pop(trade.id, None)
# # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from open_trades_cache, size now: {len(self.open_trades_cache)}")
# # #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)
# # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed symbol from monitored: {trade.symbol}")
# # #                 redis_client.srem(self.exiting_trades_key, trade.id)
# # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from exiting_trades_key")
# # #                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol}.")

# # #             elif order_data.get('status') in ['REJECTED', 'CANCELLED'] and trade.status == 'PENDING_EXIT':
# # #                 ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
# # #                 self._chase_stuck_exit(trade)
# # #         except AlgoTrade.DoesNotExist: 
# # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
# # #         except Exception as e: 
# # #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
# # #         finally:
# # #             if trade: 
# # #                 self._release_symbol_lock(trade.id, 'exit')
# # #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Released exit lock for {trade.id}")

# # #     def _handle_failed_placement(self, trade, option_type, reason=""):
# # #         """ Rolls back a failed trade placement. """
# # #         ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Input trade ID: {trade.id if trade else None}, option_type: {option_type}, reason: {reason}")
# # #         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
# # #         try:
# # #             if trade and trade.id:
# # #                 trade.status = 'FAILED'
# # #                 trade.save()
# # #                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Updated trade status to FAILED in DB")
# # #             self._update_account_trade_count(option_type, -1)
# # #             ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Decremented trade count for {option_type}")
            
# # #             # --- Blacklist symbol immediately on any failure ---
# # #             if trade and trade.symbol:
# # #                 import re
# # #                 match = re.match(r'([A-Z]+)', trade.symbol)
# # #                 underlying_symbol = match.group(1) if match else trade.symbol
# # #                 redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # #                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Blacklisted underlying symbol {underlying_symbol} for the day.")
# # #             # --- END Blacklist ---

# # #         except Exception as e:
# # #             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# # #     def auto_square_off(self):
# # #         """ Squares off all open positions using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
# # #         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions with Limit Orders.")
# # #         open_trades_list = list(self.open_trades_cache.values())
# # #         ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Open trades count: {len(open_trades_list)}")
# # #         for trade in open_trades_list:
# # #             ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
# # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # #                 ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Triggering exit for trade {trade.id}")
# # #                 self.exit_trade(trade, "Auto Square-Off - LIMIT ONLY")

# # #     def check_for_expiry_day_exit(self, live_ohlc_data):
# # #         """ Checks for expiry day and auto-squares off using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
# # #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}")
# # #         today = datetime.now(IST).date()
# # #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Today date: {today}")
# # #         open_trades_list = list(self.open_trades_cache.values())
# # #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Open trades count: {len(open_trades_list)}")
# # #         for trade in open_trades_list:
# # #             ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
# # #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# # #                 contract_details = self.nfo_lookup_map.get(trade.symbol)
# # #                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Contract details for {trade.symbol}: {contract_details}")
# # #                 if not contract_details: 
# # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No contract details, continue")
# # #                     continue

# # #                 expiry_date_str = contract_details.get('expiry')
# # #                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Expiry date str: {expiry_date_str}")
# # #                 if not expiry_date_str: 
# # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No expiry str, continue")
# # #                     continue

# # #                 try:
# # #                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
# # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Parsed expiry date: {expiry_date}")
# # #                 except ValueError: 
# # #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): ValueError parsing expiry, continue")
# # #                     continue
                
# # #                 if expiry_date == today:
# # #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off with Limit Order.")
# # #                     self.exit_trade(trade, "Expiry Day Square-Off - LIMIT ONLY")

# # #     def run(self):
# # #         """ Main trading loop. """
# # #         ot_logger.debug(f"RUN ({self.username}): Starting run loop, is_running: {self.is_running}")
# # #         if not self.is_running:
# # #             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
# # #             return

# # #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# # #         order_listener_thread.start()
# # #         ot_logger.debug(f"RUN ({self.username}): Started order listener thread")

# # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
# # #         while self.is_running:
# # #             try:
# # #                 self.refresh_settings_periodically()
# # #                 if not self.account.is_option_trading_active:
# # #                     ot_logger.debug(f"RUN ({self.username}): Trading not active, sleep 60s")
# # #                     time.sleep(60); continue

# # #                 # FIX: Check daily order limit before any activity
# # #                 if self._get_daily_order_count() > DAILY_ORDER_LIMIT:
# # #                     ot_logger.warning(f"RUN ({self.username}): Daily order limit exceeded. Sleeping 60s.")
# # #                     time.sleep(60)
# # #                     continue

# # #                 now_ist = datetime.now(IST)
# # #                 ot_logger.debug(f"RUN ({self.username}): Current IST time: {now_ist}")
# # #                 is_trading_day = now_ist.weekday() < 5
# # #                 ot_logger.debug(f"RUN ({self.username}): Is trading day: {is_trading_day}")
                
# # #                 if is_trading_day:
# # #                     current_time = now_ist.time()
# # #                     ot_logger.debug(f"RUN ({self.username}): Current time: {current_time}")
# # #                     if current_time >= AUTO_SQUARE_OFF_TIME: 
# # #                         ot_logger.debug(f"RUN ({self.username}): Time >= square off {AUTO_SQUARE_OFF_TIME}, triggering auto square off")
# # #                         self.auto_square_off()

# # #                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
# # #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# # #                     ot_logger.debug(f"RUN ({self.username}): Fetched live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, nfo keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}, circuit keys: {list(circuit_limits.keys())}")
# # #                     if live_ohlc_data and live_nfo_ohlc_data:
# # #                         self.check_for_expiry_day_exit(live_ohlc_data)
# # #                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
# # #                     start_time = self.account.option_trading_start_time
# # #                     end_time = self.account.option_trading_end_time
# # #                     ot_logger.debug(f"RUN ({self.username}): Trading window: {start_time} to {end_time}")
# # #                     if current_time >= start_time and current_time <= end_time:
# # #                         ot_logger.debug(f"RUN ({self.username}): Within trading window, scanning for signals")
# # #                         if live_ohlc_data:
# # #                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

# # #                 loop_interval = getattr(settings, 'OPTION_LOOP_INTERVAL', 1.0)  # FIX: Increased from 0.1 to 1s to reduce frequency
# # #                 ot_logger.debug(f"RUN ({self.username}): Sleeping for {loop_interval}s")
# # #                 time.sleep(loop_interval)

# # #             except TokenException as e:
# # #                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
# # #                 self.is_running = False
# # #             except Exception as e:
# # #                 # Catch the tenacity RetryError and stop the thread gracefully
# # #                 if "RetryError" in str(e):
# # #                      ot_logger.error(f"RUN_LOOP ({self.username}): CRITICAL RETRY ERROR. Stopping thread to prevent resource overuse. Error: {e}")
# # #                      self.is_running = False
# # #                 else:
# # #                     ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
# # #                     time.sleep(5)
                
# # #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

# # #     def refresh_settings_periodically(self):
# # #         """ Refreshes account settings from DB every 60 seconds. """
# # #         current_time = time.time()
# # #         time_since_refresh = current_time - self.last_settings_refresh
# # #         ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Time since last refresh: {time_since_refresh}s")
# # #         if time_since_refresh > 60:
# # #             self.account.refresh_from_db()
# # #             ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Refreshed account from DB, new wallet: {self.account.option_wallet}")
# # #             self.last_settings_refresh = current_time

# # #     def _sync_option_trade_and_pnl_from_db(self):
# # #         """ Syncs daily trade counts and realized P&L from DB to Redis on startup or day change. """
# # #         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
# # #         today = datetime.now(IST).date()
# # #         ot_logger.debug(f"SYNC ({self.username}): Today: {today}")
# # #         self.account.refresh_from_db()
# # #         ot_logger.debug(f"SYNC ({self.username}): Refreshed account, last_trade_date: {self.account.option_last_trade_date}")

# # #         if self.account.option_last_trade_date != today:
# # #             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
# # #             self.account.option_last_trade_date = today
# # #             self.account.option_call_trades_today = 0
# # #             self.account.option_put_trades_today = 0
# # #             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
# # #             ot_logger.debug(f"SYNC ({self.username}): Saved DB updates for new day")
# # #             keys_to_delete = [self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key]
# # #             redis_client.delete(*keys_to_delete)
# # #             ot_logger.debug(f"SYNC ({self.username}): Deleted Redis keys: {keys_to_delete}")
# # #             redis_client.set(self.daily_pnl_key, 0, ex=86400)
# # #             ot_logger.debug(f"SYNC ({self.username}): Set daily_pnl_key to 0")
# # #         else:
# # #             today_start = IST.localize(datetime.combine(today, dt_time.min))
# # #             ot_logger.debug(f"SYNC ({self.username}): Today start: {today_start}")
            
# # #             # Count CLOSED trades to get realized PNL
# # #             closed_trades = AlgoTrade.objects.filter(
# # #                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
# # #             )
# # #             closed_pnl = sum(t.pnl for t in closed_trades if t.pnl is not None)
# # #             ot_logger.debug(f"SYNC ({self.username}): Queried closed trades count: {closed_trades.count()}, total PNL: {closed_pnl}")
# # #             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
# # #             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

# # #         # FIX: Ensure trade counts accurately reflect all PENDING/OPEN trades + CLOSED trades 
# # #         # by recalculating based on DB for the current day.
# # #         today_start_dt = IST.localize(datetime.combine(today, dt_time.min))
# # #         all_day_trades = AlgoTrade.objects.filter(account=self.account, trade_type='OPTION', entry_time__gte=today_start_dt)
        
# # #         call_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='CE').count()
# # #         put_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='PE').count()

# # #         pipe = redis_client.pipeline()
# # #         today_str = today.isoformat()
        
# # #         # Override Redis counter with accurate DB count
# # #         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:CE", call_trades_today)
# # #         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:PE", put_trades_today)
        
# # #         # Also update the Account DB fields to reflect the calculated count
# # #         self.account.option_call_trades_today = call_trades_today
# # #         self.account.option_put_trades_today = put_trades_today
# # #         self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
        
# # #         ot_logger.info(f"SYNC ({self.username}): FINAL SYNC - CE Trades: {call_trades_today}, PE Trades: {put_trades_today}")
        
# # #         pipe.setnx(self.wallet_key, self.account.option_wallet)
# # #         pipe.expire(self.wallet_key, 86400)
# # #         pipe.execute()
# # #         ot_logger.debug(f"SYNC ({self.username}): Executed pipeline for trade counts and wallet")

# # #     def load_open_trades(self):
# # #         """ Loads all open/pending trades from DB into the in-memory cache on startup. """
# # #         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Querying DB for open/pending trades")
# # #         # Only load trades that are still logically active
# # #         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
# # #         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Queried trades count: {open_trades.count()}")
# # #         self.open_trades_cache = {}
# # #         for trade in open_trades:
# # #             ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}, symbol: {trade.symbol}")
# # #             if trade.status == 'OPEN' and not trade.high_water_mark:
# # #                 trade.high_water_mark = trade.entry_price
# # #                 ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Set high_water_mark to entry_price: {trade.high_water_mark}")
# # #             self.open_trades_cache[trade.id] = trade
            
# # #             # Also add to monitored and exiting sets based on status
# # #             if trade.status == 'OPEN':
# # #                  redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# # #                  self._subscribe_open_trade_token(trade.symbol)
# # #             elif trade.status == 'PENDING_EXIT':
# # #                  redis_client.sadd(self.exiting_trades_key, trade.id)

# # #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

# # #     def _find_best_option_contract(self, stock_data, option_type):
# # #         """ Selects the best option contract (CE/PE) for the underlying. """
# # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Input stock_data: {stock_data}, option_type: {option_type}")
# # #         underlying_symbol = stock_data['symbol']
# # #         ltp = stock_data['ltp']
# # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Underlying: {underlying_symbol}, LTP: {ltp}")
# # #         contracts = self.nfo_instruments.get(underlying_symbol, [])
# # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Available contracts for underlying: {len(contracts)}")
# # #         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
# # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Filtered contracts (type={option_type}): {len(contracts)}")
# # #         if not contracts:  
# # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No contracts found, returning None")
# # #             return None, None

# # #         today = datetime.now(IST).date()
# # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Today: {today}")
# # #         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))
# # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): All unique expiries: {all_expiries}")

# # #         selected_expiry = None
# # #         for expiry in all_expiries:
# # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Checking expiry: {expiry}")
# # #             if expiry >= today:
# # #                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
# # #                 ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts at expiry: {len(contracts_at_expiry)}")
# # #                 if contracts_at_expiry:
# # #                     days_to_expiry = (expiry - today).days
# # #                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Days to expiry: {days_to_expiry}")
# # #                     if expiry == today and days_to_expiry <= DAYS_FOR_EXPIRY_ROLLOVER:
# # #                         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Skipping due to rollover days")
# # #                         continue
# # #                     selected_expiry = expiry
# # #                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected expiry: {selected_expiry}")
# # #                     break
        
# # #         if not selected_expiry:  
# # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No valid expiry selected, returning None")
# # #             return None, None
        
# # #         selected_expiry_str = selected_expiry.isoformat()
# # #         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
# # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts for selected expiry: {len(contracts_for_expiry)}")
        
# # #         strike_step = get_strike_step(ltp)
# # #         strike_pct = self.account.option_strike_percentage / 100.0
# # #         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
# # #         target_strike = round(target_price / strike_step) * strike_step
# # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Strike step: {strike_step}, pct: {strike_pct}, target_price: {target_price}, target_strike: {target_strike}")
        
# # #         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
# # #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Best match strike diff: {abs(best_match.get('strike', float('inf')) - target_strike) if best_match else 'None'}")
# # #         if best_match:
# # #             lot_size = best_match.get('lot_size') or 1
# # #             tradingsymbol = best_match.get('tradingsymbol')
# # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected tradingsymbol: {tradingsymbol}, lot_size: {lot_size}")
# # #             return tradingsymbol, int(lot_size)
# # #         else:
# # #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No best match, returning None")
# # #             return None, None

# # #     def _get_initial_entry_price(self, option_symbol):
# # #         """ 
# # #         CRITICAL FIX: Calculates the initial limit price for entry using **Best Ask Price**
# # #         from market depth + a small buffer (INITIAL_ENTRY_BUFFER, 0.10) to ensure the 
# # #         LIMIT order is immediately aggressive enough to execute at the best available price.
# # #         This fixes the stuck PENDING_ENTRY issue caused by using potentially stale LTP.
# # #         """
# # #         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
        
# # #         live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        
# # #         # 1. Get Best Ask Price from Depth (Sell side)
# # #         market_depth = live_nfo_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# # #         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")
# # #         best_ask_price = market_depth[0]['price'] if market_depth and market_depth[0].get('price') else 0

# # #         if best_ask_price <= 0:
# # #             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Best Ask Price is zero/missing. Attempting LTP fallback.")
            
# # #             # 2. Fallback to LTP if Best Ask is unavailable
# # #             ltp = get_option_ltp(
# # #                 self.account, 
# # #                 option_symbol, 
# # #                 self.nfo_lookup_map, 
# # #                 live_nfo_ohlc_data
# # #             )
# # #             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): LTP fallback price: {ltp}")

# # #             if ltp <= 0:
# # #                 error_msg = f"Cannot determine initial entry price for {option_symbol}. Best Ask, LTP, and depth are zero/missing."
# # #                 ot_logger.error(f"GET_INITIAL_ENTRY_PRICE ({self.username}): {error_msg}")
# # #                 raise ValueError(error_msg)
            
# # #             # If LTP is the only available price, use LTP + buffer
# # #             price = ltp + INITIAL_ENTRY_BUFFER
# # #             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Using LTP + buffer: {price} as aggressive entry (Best Ask unavailable).")
# # #         else:
# # #             # 3. Use Best Ask Price + buffer for an immediate fill
# # #             # Setting limit price higher than the best ask ensures immediate fill at the best ask price.
# # #             price = best_ask_price + INITIAL_ENTRY_BUFFER
# # #             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Price = Best Ask ({best_ask_price}) + buffer ({INITIAL_ENTRY_BUFFER}) = {price}")
            
# # #         limit_price = round_to_tick(price)
# # #         ot_logger.info(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Final entry Limit Price calculated: {limit_price}")
# # #         return limit_price

# # #     def _get_padded_entry_price(self, option_symbol):
# # #         """ 
# # #         Calculates padded limit price for entry chases (Best Ask + aggressive padding). 
# # #         The padding is aggressive (5%) to maximize fill chance on subsequent attempts.
# # #         """
# # #         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
# # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# # #         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")

# # #         if not market_depth or not market_depth[0].get('price'):
# # #             error_msg = f"Illiquid contract on entry chase: {option_symbol} - no Best Ask. Falling back to LTP for aggressive padding."
# # #             ot_logger.error(f"GET_PADDED_ENTRY_PRICE ({self.username}): {error_msg}")
            
# # #             # Fallback to LTP if Best Ask is unavailable (e.g., market depth vanished)
# # #             ltp = live_ohlc_data.get(option_symbol, {}).get('ltp', 0)
# # #             if ltp > 0:
# # #                 best_ask_price = ltp # Use LTP as a base for aggressive calculation
# # #                 ot_logger.warning(f"GET_PADDED_ENTRY_PRICE ({self.username}): Using LTP {ltp} as base for 5% padding.")
# # #             else:
# # #                 raise ValueError("Cannot determine entry chase price. No Best Ask or LTP available.")
# # #         else:
# # #             best_ask_price = market_depth[0]['price']
        
# # #         # Aggressive padding (5%)
# # #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# # #         limit_price = round_to_tick(padded_price)
        
# # #         ot_logger.info(f"GET_PADDED_ENTRY_PRICE ({self.username}): Chase entry Limit Price calculated: {limit_price} (Base Price: {best_ask_price})")
# # #         return limit_price

# # #     def _calculate_order_details(self, option_symbol, lot_size):
# # #         """ Calculates required capital based on market price. """
# # #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Input option_symbol: {option_symbol}, lot_size: {lot_size}")
# # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# # #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Market depth sell: {market_depth}")

# # #         if market_depth and market_depth[0].get('price'):
# # #             best_price = market_depth[0]['price']
# # #             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Best price from depth: {best_price}")
# # #         else:
# # #             # FIX: Pass correct arguments for API fallback
# # #             ltp = get_option_ltp(
# # #                 self.account,
# # #                 option_symbol,
# # #                 self.nfo_lookup_map,
# # #                 live_ohlc_data
# # #             )
# # #             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): LTP from get_option_ltp: {ltp}")
# # #             if ltp <= 0:
# # #                 error_msg = f"Illiquid contract (no depth or LTP): {option_symbol}"
# # #                 ot_logger.error(f"CALCULATE_ORDER_DETAILS ({self.username}): {error_msg}")
# # #                 raise ValueError(error_msg)
# # #             best_price = ltp
        
# # #         required_capital = best_price * lot_size * self.account.option_lots
# # #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Required capital: {best_price} * {lot_size} * {self.account.option_lots} = {required_capital}")
# # #         return best_price, required_capital

# # #     def _has_sufficient_capital(self, required_capital, symbol):
# # #         """ Checks if available wallet balance meets required capital. """
# # #         ot_logger.debug(f"HAS_SUFFICIENT_CAPITAL ({self.username}): Input required_capital: {required_capital}, symbol: {symbol}")
# # #         # FIX: Now calls _validate_live_margins for accurate check
# # #         try:
# # #             self._validate_live_margins(symbol, self.account.option_lots * 1)  # Assume 1 lot for check
# # #             wallet_val = float(redis_client.get(self.wallet_key) or 0)
# # #             has_capital = wallet_val >= required_capital
# # #             ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
# # #             return has_capital
# # #         except OrderException:
# # #             return False  # Margin validation failed

# # #     def _reserve_trade_slot(self, option_type, underlying_symbol):
# # #         """ Atomically reserves a trade slot using Lua script in Redis. """
# # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Input option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # #         today_str = datetime.now(IST).date().isoformat()
# # #         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# # #         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
# # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): res_key: {res_key}, count_key: {count_key}, max_trades: {max_trades}")
        
# # #         lua_script = """
# # #         local count = tonumber(redis.call('GET', KEYS[1]) or 0)
# # #         local res_count = redis.call('SCARD', KEYS[2])
# # #         if (count + res_count) < tonumber(ARGV[1]) then
# # #             redis.call('SADD', KEYS[2], ARGV[2])
# # #             redis.call('EXPIRE', KEYS[2], 300)
# # #             return 1
# # #         end; return 0
# # #         """
# # #         reservation_id = uuid.uuid4().hex
# # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Generated reservation_id: {reservation_id}")
# # #         result = bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id))
# # #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Lua eval result: {result}")
# # #         if result:
# # #             return reservation_id
# # #         else:
# # #             return None

# # #     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
# # #         """ Commits a reservation by removing from pending set and incrementing committed count. """
# # #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # #         today_str = datetime.now(IST).date().isoformat()
# # #         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# # #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): res_key: {res_key}, count_key: {count_key}")
        
# # #         lua_script = """
# # #         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
# # #             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
# # #         end; return 0
# # #         """
# # #         result = bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id))
# # #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Lua eval result: {result}")
# # #         if result:
# # #             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

# # #     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
# # #         """ Releases a pending reservation on failure. """
# # #         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# # #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# # #         removed = redis_client.srem(res_key, reservation_id)
# # #         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): SREM result: {removed}")
# # #         if removed:
# # #             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

# # #     def _safe_decr_trade_count(self, option_type):
# # #         """ Safely decrements Redis trade count only if >0. """
# # #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Input option_type: {option_type}")
# # #         today_str = datetime.now(IST).date().isoformat()
# # #         key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# # #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Key: {key}")
# # #         lua_result = redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)
# # #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Lua result: {lua_result}")

# # #     @transaction.atomic
# # #     def _update_account_trade_count(self, option_type, increment):
# # #         """ Updates DB trade counts atomically with select_for_update. """
# # #         ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Input option_type: {option_type}, increment: {increment}")
# # #         try:
# # #             acc = Account.objects.select_for_update().get(id=self.account.id)
# # #             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Fetched account, current CE: {acc.option_call_trades_today}, PE: {acc.option_put_trades_today}")
# # #             if option_type == 'CE':
# # #                 acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
# # #                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New CE count: {acc.option_call_trades_today}")
# # #             else:
# # #                 acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
# # #                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New PE count: {acc.option_put_trades_today}")
# # #             acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
# # #             self.account = acc
# # #             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Saved updates")
# # #         except Exception as e:
# # #             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")

# # #     def exit_trade(self, trade, reason="", exit_order_type=None):
# # #         """ Places an exit order (STRICTLY LIMIT) for a trade. *** NO MARKET ORDERS *** """
# # #         ot_logger.debug(f"EXIT_TRADE ({self.username}): Input trade ID: {trade.id}, reason: {reason}, exit_order_type: {exit_order_type}")
# # #         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
# # #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# # #             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
# # #             return

# # #         try:
# # #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
# # #             with transaction.atomic():
# # #                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Fetched trade status: {trade_to_update.status}")
# # #                 if trade_to_update.status != 'OPEN':
# # #                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
# # #                     return
                
# # #                 # Use Padded Limit Order for all exits (SL, Target, Auto Square-off)
# # #                 is_profit_taking = ("Target" in reason)
# # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Is profit taking: {is_profit_taking}")
# # #                 exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
# # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Calculated exit price: {exit_price}")
                
# # #                 order_id = self._rate_limited_place_order(
# # #                     variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# # #                     tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# # #                     quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# # #                     order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# # #                 )
# # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Placed exit order ID: {order_id}")

# # #                 trade_to_update.status = 'PENDING_EXIT'
# # #                 trade_to_update.exit_order_id = order_id
# # #                 trade_to_update.exit_chase_count = 1 # Start chase count
# # #                 trade_to_update.save()
# # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Updated DB status to PENDING_EXIT, chase count: 1")
                
# # #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# # #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Added to exiting_trades_key")
# # #                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED (LIMIT) for {trade.symbol} ({reason}), Order ID: {order_id}")
            
# # #             # Start the critical thread to monitor and chase the order.
# # #             # This is where the bug was: thread created outside a transaction, which then failed inside.
# # #             fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_to_update.id,), daemon=True)
# # #             fallback_thread.start()
# # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Started fallback poll thread")
# # #         except AlgoTrade.DoesNotExist:
# # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
# # #             self.open_trades_cache.pop(trade.id, None)
# # #         except Exception as e:
# # #             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# # #             redis_client.srem(self.exiting_trades_key, trade.id)
# # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Removed from exiting_trades_key on error")
# # #         finally:
# # #             self._release_symbol_lock(trade.id, 'exit')
# # #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Released exit lock")

# # #     def monitor_and_manage_trades(self, live_quotes):
# # #         """ Monitors all open trades for exit conditions. """
# # #         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Input live_quotes keys: {list(live_quotes.keys()) if live_quotes else []}")
# # #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # #         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Open trades count: {len(open_trades)}")
# # #         if not open_trades: 
# # #             ot_logger.debug(f"MONITOR_TRADES ({self.username}): No open trades, returning")
# # #             return

# # #         for trade in open_trades:
# # #             ltp_data = live_quotes.get(trade.symbol)
# # #             ot_logger.debug(f"MONITOR_TRADES ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
# # #             if ltp_data and ltp_data['ltp'] > 0:
# # #                 self.check_exit_conditions(trade, ltp_data)
        
# # #         self._batch_update_watermarks()

# # #     def check_exit_conditions(self, trade, ltp_data):
# # #         """ Evaluates exit conditions (Target, SL, Trailing SL). """
# # #         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Input trade ID: {trade.id}, ltp_data: {ltp_data}")
# # #         ltp = ltp_data.get('ltp', trade.entry_price)
# # #         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP: {ltp}")
# # #         if ltp <= 0: 
# # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP <= 0, returning")
# # #             return

# # #         exit_triggered = False
# # #         reason = ""

# # #         if trade.transaction_type == 'BUY':
# # #             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
# # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated high_water_mark: {trade.high_water_mark}")
# # #             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
# # #             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
# # #             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
# # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): BUY - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")
            
# # #             if ltp >= target_price: 
# # #                 exit_triggered = True; reason = "Target Hit"
# # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # #             elif ltp <= stop_loss_price: 
# # #                 exit_triggered = True; reason = "Stop Loss Hit"
# # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # #             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark: 
# # #                 exit_triggered = True; reason = "Trailing SL Hit"
# # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
# # #         else: # SELL
# # #             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
# # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated low_water_mark: {trade.low_water_mark}")
# # #             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
# # #             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
# # #             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)
# # #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): SELL - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")

# # #             if ltp <= target_price: 
# # #                 exit_triggered = True; reason = "Target Hit"
# # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # #             elif ltp >= stop_loss_price: 
# # #                 exit_triggered = True; reason = "Stop Loss Hit"
# # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# # #             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark: 
# # #                 exit_triggered = True; reason = "Trailing SL Hit"
# # #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
# # #         if exit_triggered:
# # #             ot_logger.info(f"CHECK_EXIT_CONDITIONS ({self.username}): Exit triggered for {trade.symbol}: {reason}, LTP: {ltp}")
# # #             # Ensure we only try to exit if the trade isn't already pending exit (prevents the log spam)
# # #             if not redis_client.sismember(self.exiting_trades_key, trade.id):
# # #                  self.exit_trade(trade, reason)

# # #     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
# # #         """ Scans for new BUY (CE) or SELL (PE) signals. """
# # #         # FIX: Check daily order limit before scanning
# # #         if self._get_daily_order_count() > DAILY_ORDER_LIMIT * 0.8:  # 80% threshold to warn early
# # #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Approaching daily order limit. Skipping scan.")
# # #             send_telegram_message(f"⚠️ Approaching order limit for {self.username}: {self._get_daily_order_count()}/{DAILY_ORDER_LIMIT}")
# # #             return
# # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, circuit_limits keys: {list(circuit_limits.keys())}")
# # #         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
# # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): FNO stocks count: {len(fno_stocks)}")
# # #         traded_today = self._get_redis_set(self.traded_symbols_key)
# # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Traded today: {traded_today}")
# # #         now_time = datetime.now(IST).time()
# # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Now time: {now_time}")

# # #         today_str = datetime.now(IST).date().isoformat()
# # #         call_count_key = f"option_trade_count:{self.account.id}:{today_str}:CE"
# # #         put_count_key = f"option_trade_count:{self.account.id}:{today_str}:PE"
        
# # #         call_trades_today = int(redis_client.get(call_count_key) or 0)
# # #         put_trades_today = int(redis_client.get(put_count_key) or 0)
# # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE trades today: {call_trades_today}, PE: {put_trades_today}")

# # #         total_trades = call_trades_today + put_trades_today
# # #         max_total = self.account.option_max_total_trades
# # #         if total_trades >= max_total:
# # #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached ({total_trades}/{max_total}). No new trades will be placed.")
# # #             return

# # #         LONG_PCT_THRESHOLD = 0.002
# # #         SHORT_PCT_THRESHOLD = -0.002
# # #         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008
# # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Thresholds - LONG: {LONG_PCT_THRESHOLD}, SHORT: {SHORT_PCT_THRESHOLD}, DIFF: {OPEN_LOW_HIGH_MAX_DIFF_PCT}")

# # #         # Handle CE (BUY) signals
# # #         call_start_time = self.account.option_call_start_time
# # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE start time: {call_start_time}")
# # #         if now_time >= call_start_time and call_trades_today < self.account.option_max_call_trades:
# # #             gainers = self._get_redis_json('fno_gainers', [])
# # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Gainers count: {len(gainers)}")
# # #             call_candidates = self._filter_candidates(gainers, 'CE')
# # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered CE candidates: {len(call_candidates)}")
# # #             for stock in call_candidates:
# # #                 symbol = stock.get('symbol')
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing CE candidate symbol: {symbol}")
# # #                 if not symbol or symbol not in fno_stocks or symbol in traded_today:  
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
# # #                     continue
# # #                 data = live_ohlc_data.get(symbol)
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
# # #                 required_keys = ['open', 'low', 'high', 'ltp','volume']
# # #                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):  
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
# # #                     continue
                
# # #                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

# # #                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
# # #                 if open_price > 0 and pct_change < LONG_PCT_THRESHOLD:  
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} < threshold {LONG_PCT_THRESHOLD}, continue")
# # #                     continue
# # #                 open_low_diff = (open_price - low) / open_price if open_price > 0 else 0
# # #                 open_low_diff_ok = open_low_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-low diff pct: {open_low_diff}, OK: {open_low_diff_ok}")

# # #                 condition1 = open_price == low or open_low_diff_ok
# # #                 condition2 = ltp >= high
# # #                 condition3 = volume > 4000
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==low or diff OK: {condition1}, ltp>=high: {condition2}, vol>4000: {condition3}")
# # #                 # if condition1 and condition2 and condition3:
# # #                 if  condition3 and ltp >200:
# # #                     limits = circuit_limits.get(symbol, {})
# # #                     upper_limit = limits.get('upper', float('inf'))
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Upper limit for {symbol}: {upper_limit}")
# # #                     if ltp >= upper_limit:  
# # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} >= upper limit {upper_limit}, continue")
# # #                         continue
# # #                     data['symbol'] = symbol
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating CE trade")
# # #                     self.initiate_trade(data, 'CE')

# # #         # Handle PE (SELL) signals
# # #         put_start_time = self.account.option_put_start_time
# # #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): PE start time: {put_start_time}")
# # #         if now_time >= put_start_time and put_trades_today < self.account.option_max_put_trades:
# # #             losers = self._get_redis_json('fno_losers', [])
# # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Losers count: {len(losers)}")
# # #             put_candidates = self._filter_candidates(losers, 'PE')
# # #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered PE candidates: {len(put_candidates)}")
# # #             for stock in put_candidates:
# # #                 symbol = stock.get('symbol')
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing PE candidate symbol: {symbol}")
# # #                 if not symbol or symbol not in fno_stocks or symbol in traded_today:  
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
# # #                     continue
# # #                 data = live_ohlc_data.get(symbol)
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
# # #                 required_keys = ['open', 'high', 'low', 'ltp', 'volume']
# # #                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):  
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
# # #                     continue
                
# # #                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

# # #                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
# # #                 if open_price > 0 and pct_change > SHORT_PCT_THRESHOLD:  
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} > threshold {SHORT_PCT_THRESHOLD}, continue")
# # #                     continue
# # #                 open_high_diff = (high - open_price) / open_price if open_price > 0 else 0
# # #                 open_high_diff_ok = open_high_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-high diff pct: {open_high_diff}, OK: {open_high_diff_ok}")

# # #                 # if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 3000:
# # #                 condition1 = open_price == high or open_high_diff_ok
# # #                 condition2 = volume > 4000
# # #                 condition3 = ltp <= low
# # #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==high or diff OK: {condition1}, vol>3000: {condition2}, ltp>300: {condition3}")
# # #                 if condition1 and condition2 and condition3:
# # #                     limits = circuit_limits.get(symbol, {})
# # #                     lower_limit = limits.get('lower', float('-inf'))
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Lower limit for {symbol}: {lower_limit}")
# # #                     if ltp <= lower_limit:  
# # #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} <= lower limit {lower_limit}, continue")
# # #                         continue
# # #                     data['symbol'] = symbol
# # #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating PE trade")
# # #                     self.initiate_trade(data, 'PE')

# # #     # def initiate_trade(self, stock_data, option_type):
# # #     #     """ 
# # #     #     Full trade initiation flow with initial (Best Ask + 0.10) LIMIT order. 
# # #     #     Ensures atomic trade creation, placement, and state management.
# # #     #     """
# # #     #     underlying_symbol = stock_data['symbol']
# # #     #     ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

# # #     #     # CRITICAL CONCURRENCY CONTROL: Acquire a symbol lock immediately.
# # #     #     if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
# # #     #         ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
# # #     #         return

# # #     #     reservation_id = None
# # #     #     trade = None
# # #     #     monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
        
# # #     #     # Use Redis monitored set to prevent multiple concurrent attempts on the same underlying
# # #     #     add_result = redis_client.sadd(monitored_key, underlying_symbol)
# # #     #     ot_logger.debug(f"INITIATE_TRADE ({self.username}): Added to monitored symbols, result: {add_result}")
        
# # #     #     if not add_result:
# # #     #         self._release_symbol_lock(underlying_symbol, 'entry');  
# # #     #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Already monitored, releasing lock and returning")
# # #     #         return

# # #     #     try:
# # #     #         # 1. Trade Count Reservation
# # #     #         reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
# # #     #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Reserved slot ID: {reservation_id}")
# # #     #         if not reservation_id:  
# # #     #             raise ValueError("Failed to reserve trade slot (Max Trades Reached).")

# # #     #         # 2. Contract Selection
# # #     #         option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
# # #     #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Found option_symbol: {option_symbol}, lot_size: {lot_size}")
# # #     #         if not option_symbol:  
# # #     #             raise ValueError("Could not find a suitable option contract.")

# # #     #         quantity = lot_size * self.account.option_lots
# # #     #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Quantity: {quantity}")

# # #     #         # 3. Pre-Trade Checks (Liquidity and Max Lot)
# # #     #         if not self._check_liquidity(option_symbol, quantity):  
# # #     #             raise ValueError("Liquidity check failed.")

# # #     #         max_lot_limit = self.account.option_max_lot_size_limit
# # #     #         if max_lot_limit > 0 and lot_size > max_lot_limit:
# # #     #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Lot size ({lot_size}) exceeds user limit ({max_lot_limit}).")
# # #     #             return

# # #     #         # 4. Price Calculation (FIX: Aggressively uses Best Ask + Buffer)
# # #     #         limit_price = self._get_initial_entry_price(option_symbol) 
# # #     #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Initial aggressive limit price: {limit_price}")
# # #     #         required_capital = limit_price * quantity  
# # #     #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Required capital: {required_capital}")
# # #     #         if not self._has_sufficient_capital(required_capital, option_symbol):  
# # #     #             raise ValueError("Insufficient capital/margin.")

# # #     #         # 5. Create Trade Record (DB Transaction)
# # #     #         with transaction.atomic():
# # #     #             trade = AlgoTrade.objects.create(
# # #     #                 account=self.account, symbol=option_symbol, transaction_type='BUY',
# # #     #                 trade_type='OPTION', quantity=quantity, entry_price=limit_price,
# # #     #                 status='PENDING_ENTRY', entry_time=timezone.now(),
# # #     #                 entry_chase_count=0, exit_chase_count=0
# # #     #             )
# # #     #             ot_logger.info(f"INITIATE_TRADE ({self.username}): Created DB trade ID: {trade.id} as PENDING_ENTRY.")
# # #     #             self._update_account_trade_count(option_type, 1)

# # #     #         # 6. Place Order (Broker API)
# # #     #         order_params = {
# # #     #             'variety': self.kite.VARIETY_REGULAR,
# # #     #             'exchange': self.kite.EXCHANGE_NFO, 'tradingsymbol': option_symbol, 
# # #     #             'transaction_type': self.kite.TRANSACTION_TYPE_BUY, 'quantity': quantity, 
# # #     #             'product': self.kite.PRODUCT_MIS, 'order_type': self.kite.ORDER_TYPE_LIMIT, 'price': limit_price
# # #     #         }
# # #     #         order_id = self._rate_limited_place_order(**order_params)
# # #     #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Placed order ID: {order_id}")

# # #     #         # 7. Update Trade & Commit Reservation
# # #     #         with transaction.atomic():
# # #     #             trade.entry_order_id = order_id
# # #     #             trade.entry_chase_count = 1  
# # #     #             trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
# # #     #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Updated DB with order ID and chase count 1")

# # #     #         self._commit_reservation(reservation_id, option_type, underlying_symbol)
# # #     #         reservation_id = None
# # #     #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Committed reservation")

# # #     #         redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # #     #         ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Aggressive Limit (Best Ask + 0.10) placed.")

# # #     #         # FIX: 8. Remove fixed 1s sleep + poll; rely on Pub/Sub. Add optional delayed check after 2s if needed
# # #     #         time.sleep(2)  # Brief delay for broker processing
# # #     #         if self._get_daily_order_count() < DAILY_ORDER_LIMIT * 0.9:  # Only poll if under 90%
# # #     #             try:
# # #     #                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# # #     #                 last_order = order_history[-1] if order_history else None
# # #     #                 ot_logger.debug(f"INITIATE_TRADE ({self.username}): Order history last status: {last_order.get('status') if last_order else None}")
# # #     #                 if last_order and last_order.get('status') == 'COMPLETE':
# # #     #                     self._reconcile_entry_from_event(trade.id, last_order)
# # #     #                 elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
# # #     #                     # If it's still 'OPEN' (stuck Limit) or immediately failed, trigger chase.
# # #     #                     self._chase_stuck_entry(trade, last_order)
# # #     #             except Exception as poll_e:
# # #     #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Fallback poll failed: {poll_e}")

# # #     #     except (ValueError, OrderException, GeneralException) as e:
# # #     #         trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
# # #     #         ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
            
# # #     #         # Rollback: Blacklist, set status to FAILED, and decrement count.
# # #     #         redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # #     #         ot_logger.warning(f"INITIATE_TRADE_FAILED ({self.username}): Blacklisted {underlying_symbol} due to failure.")
            
# # #     #         if trade and trade.id:
# # #     #             trade.status = 'FAILED'
# # #     #             trade.save()
# # #     #         self._update_account_trade_count(option_type, -1)
            
# # #     #     finally:
# # #     #         if reservation_id:  
# # #     #             self._release_reservation(reservation_id, option_type, underlying_symbol)
            
# # #     #         # Always ensure the symbol lock is released
# # #     #         self._release_symbol_lock(underlying_symbol, 'entry')
# # #     #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Released entry lock and monitored status for {underlying_symbol}.")

# # #     def initiate_trade(self, stock_data, option_type):
# # #         """
# # #         Full trade initiation flow with initial (Best Ask + 0.10) LIMIT order.
# # #         Ensures atomic trade creation, placement, and state management.
# # #         """
# # #         underlying_symbol = stock_data['symbol']
# # #         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")
# # #         # CRITICAL CONCURRENCY CONTROL: Acquire a symbol lock immediately.
# # #         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
# # #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
# # #             return
# # #         reservation_id = None
# # #         trade = None
# # #         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
    
# # #         # Use Redis monitored set to prevent multiple concurrent attempts on the same underlying
# # #         add_result = redis_client.sadd(monitored_key, underlying_symbol)
# # #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Added to monitored symbols, result: {add_result}")
    
# # #         if not add_result:
# # #             self._release_symbol_lock(underlying_symbol, 'entry');
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Already monitored, releasing lock and returning")
# # #             return
# # #         try:
# # #             # 1. Trade Count Reservation
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting trade count reservation for {underlying_symbol} ({option_type})")
# # #             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Reserved slot ID: {reservation_id}")
# # #             if not reservation_id:
# # #                 raise ValueError("Failed to reserve trade slot (Max Trades Reached).")
            
# # #             # 2. Contract Selection
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting contract selection for {underlying_symbol} ({option_type})")
# # #             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Found option_symbol: {option_symbol}, lot_size: {lot_size}")
# # #             if not option_symbol:
# # #                 raise ValueError("Could not find a suitable option contract.")
# # #             quantity = lot_size * self.account.option_lots
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Calculated quantity: {quantity}")
            
# # #             # 3. Pre-Trade Checks (Liquidity and Max Lot)
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting liquidity check for {option_symbol}, quantity_needed: {quantity}")
# # #             if not self._check_liquidity(option_symbol, quantity):
# # #                 raise ValueError("Liquidity check failed.")
# # #             max_lot_limit = self.account.option_max_lot_size_limit
# # #             if max_lot_limit > 0 and lot_size > max_lot_limit:
# # #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Lot size ({lot_size}) exceeds user limit ({max_lot_limit}). Skipping.")
# # #                 raise ValueError("Lot size exceeds limit.")
            
# # #             # 4. Price Calculation (FIX: Aggressively uses Best Ask + Buffer)
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting initial entry price calculation for {option_symbol}")
# # #             limit_price = self._get_initial_entry_price(option_symbol)
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Initial aggressive limit price: {limit_price}")
# # #             required_capital = limit_price * quantity
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Required capital: {required_capital}")
            
# # #             # 5. Capital Check (includes margin validation)
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting capital/margin validation for {option_symbol}")
# # #             if not self._has_sufficient_capital(required_capital, option_symbol):
# # #                 raise ValueError("Insufficient capital/margin.")
            
# # #             # 6. Create Trade Record (DB Transaction)
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting DB trade creation")
# # #             with transaction.atomic():
# # #                 trade = AlgoTrade.objects.create(
# # #                     account=self.account, symbol=option_symbol, transaction_type='BUY',
# # #                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
# # #                     status='PENDING_ENTRY', entry_time=timezone.now(),
# # #                     entry_chase_count=0, exit_chase_count=0
# # #                 )
# # #                 ot_logger.info(f"INITIATE_TRADE ({self.username}): Created DB trade ID: {trade.id} as PENDING_ENTRY.")
# # #                 self._update_account_trade_count(option_type, 1)
            
# # #             # 7. Place Order (Broker API)
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting order placement for {option_symbol}")
# # #             order_params = {
# # #                 'variety': self.kite.VARIETY_REGULAR,
# # #                 'exchange': self.kite.EXCHANGE_NFO, 'tradingsymbol': option_symbol,
# # #                 'transaction_type': self.kite.TRANSACTION_TYPE_BUY, 'quantity': quantity,
# # #                 'product': self.kite.PRODUCT_MIS, 'order_type': self.kite.ORDER_TYPE_LIMIT, 'price': limit_price
# # #             }
# # #             order_id = self._rate_limited_place_order(**order_params)
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Placed order ID: {order_id}")
            
# # #             # 8. Update Trade & Commit Reservation
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting DB update and reservation commit")
# # #             with transaction.atomic():
# # #                 trade.entry_order_id = order_id
# # #                 trade.entry_chase_count = 1
# # #                 trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
# # #                 ot_logger.debug(f"INITIATE_TRADE ({self.username}): Updated DB with order ID and chase count 1")
# # #             self._commit_reservation(reservation_id, option_type, underlying_symbol)
# # #             reservation_id = None
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Committed reservation")
# # #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # #             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Aggressive Limit (Best Ask + 0.10) placed.")
            
# # #             # FIX: 8. Remove fixed 1s sleep + poll; rely on Pub/Sub. Add optional delayed check after 2s if needed
# # #             time.sleep(2) # Brief delay for broker processing
# # #             if self._get_daily_order_count() < DAILY_ORDER_LIMIT * 0.9: # Only poll if under 90%
# # #                 try:
# # #                     order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# # #                     last_order = order_history[-1] if order_history else None
# # #                     ot_logger.debug(f"INITIATE_TRADE ({self.username}): Order history last status: {last_order.get('status') if last_order else None}")
# # #                     if last_order and last_order.get('status') == 'COMPLETE':
# # #                         self._reconcile_entry_from_event(trade.id, last_order)
# # #                     elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
# # #                         # If it's still 'OPEN' (stuck Limit) or immediately failed, trigger chase.
# # #                         self._chase_stuck_entry(trade, last_order)
# # #                 except Exception as poll_e:
# # #                     ot_logger.warning(f"INITIATE_TRADE ({self.username}): Fallback poll failed: {poll_e}")
# # #         except (ValueError, OrderException, GeneralException) as e:
# # #             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
# # #             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
        
# # #             # Rollback: Blacklist, set status to FAILED, and decrement count.
# # #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# # #             ot_logger.warning(f"INITIATE_TRADE_FAILED ({self.username}): Blacklisted {underlying_symbol} due to failure.")
        
# # #             if trade and trade.id:
# # #                 trade.status = 'FAILED'
# # #                 trade.save()
# # #             self._update_account_trade_count(option_type, -1)
        
# # #         finally:
# # #             if reservation_id:
# # #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
        
# # #             # Always ensure the symbol lock is released
# # #             self._release_symbol_lock(underlying_symbol, 'entry')
# # #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Released entry lock and monitored status for {underlying_symbol}.")
# # #     def _check_liquidity(self, symbol, quantity_needed):
# # #         """ Pre-trade liquidity check. """
# # #         ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Input symbol: {symbol}, quantity_needed: {quantity_needed}")
# # #         try:
# # #             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #             depth = live_ohlc_data.get(symbol, {}).get('depth', {})
# # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Depth for {symbol}: {depth}")

# # #             bids = depth.get('buy', []); asks = depth.get('sell', [])
# # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Bids count: {len(bids)}, Asks count: {len(asks)}")
# # #             if not bids or not asks:
# # #                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
# # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): No bids/asks, LTP fallback: {ltp}")
# # #                 result = ltp > 0
# # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Result from LTP check: {result}")
# # #                 return result

# # #             best_bid = bids[0]['price']; best_ask = asks[0]['price']
# # #             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')
# # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Best bid: {best_bid}, ask: {best_ask}, spread: {spread}")

# # #             if spread > 0.05: 
# # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Spread {spread} > 0.05, returning False")
# # #                 return False

# # #             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
# # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Total ask qty (top 5): {total_ask_quantity}")
# # #             if total_ask_quantity < quantity_needed: 
# # #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Ask qty {total_ask_quantity} < needed {quantity_needed}, returning False")
# # #                 return False

# # #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): All checks passed, returning True")
# # #             return True
# # #         except Exception as e:
# # #             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
# # #             return False

# # #     def _get_exit_limit_price(self, symbol, is_profit_taking):
# # #         """ 
# # #         Calculates padded limit price for exit orders (buy-side depth).
        
# # #         CRITICAL: The calculated price is set slightly below the Best Bid Price 
# # #         to ensure the Limit Order is immediately aggressive enough to be filled
# # #         at or near the Best Bid, preventing the order from getting stuck in the queue.
# # #         """
# # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Input symbol: {symbol}, is_profit_taking: {is_profit_taking}")
# # #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# # #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')
# # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Buy depth: {market_depth}")

# # #         if not market_depth or not market_depth[0].get('price') or market_depth[0].get('price') <= 0:
# # #             error_msg = f"Illiquid contract on exit: {symbol} - No Best Bid Price available."
# # #             ot_logger.error(f"GET_EXIT_LIMIT_PRICE ({self.username}): {error_msg}")
# # #             raise ValueError(error_msg) # Force failure if no liquidity to avoid impossible price

# # #         best_bid_price = market_depth[0]['price']
# # #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Best bid: {best_bid_price}")

# # #         if is_profit_taking:
# # #             # Use full padding (5%) for profit taking (maximizes fill speed, minor price reduction).
# # #             padding_factor = ORDER_PADDING_PCT 
# # #             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Profit taking padding: {padding_factor}")
# # #         else:
# # #             # Use reduced padding (2.5%) for stop loss/trailing SL (aggressive sell-off with slightly less price damage).
# # #             padding_factor = ORDER_PADDING_PCT / 2 
# # #             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Loss cut padding: {padding_factor}")


# # #         # Calculate aggressive limit price: Best Bid * (1 - padding_factor)
# # #         padded_price = best_bid_price * (1 - padding_factor)
        
# # #         # Ensure the padded price is not zero or negative (a safeguard for deep OTM options)
# # #         if padded_price <= 0.05: # Keep a minimum price floor for very cheap options
# # #             padded_price = 0.10
# # #             ot_logger.warning(f"GET_EXIT_LIMIT_PRICE ({self.username}): Padded price fell near zero, using minimum floor 0.10.")
        
# # #         price = round_to_tick(padded_price)
# # #         ot_logger.info(f"GET_EXIT_LIMIT_PRICE ({self.username}): Final Exit Limit Price: {price} (Base Bid: {best_bid_price})")
# # #         return price

# # #     def _batch_update_watermarks(self):
# # #         """ Batches DB updates for high/low watermarks every 5 seconds. """
# # #         current_time = time.time()
# # #         time_since_update = current_time - self.last_watermark_update_time
# # #         ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Time since last: {time_since_update}s")
# # #         if time_since_update > 5:
# # #             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# # #             ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Trades to update: {len(trades_to_update)}")
# # #             if trades_to_update:
# # #                 try:
# # #                     updated_count = AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
# # #                     ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Bulk update affected rows: {updated_count}")
# # #                     self.last_watermark_update_time = current_time
# # #                 except Exception as e:
# # #                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

# # #     def _get_redis_json(self, key, default=None):
# # #         """ Safely retrieves and parses JSON from Redis. """
# # #         ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Key: {key}, default: {default}")
# # #         try:
# # #             raw = redis_client.get(key)
# # #             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Raw value type: {type(raw)}, value: {raw}")
# # #             result = json.loads(raw) if raw else default
# # #             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Parsed result type: {type(result)}")
# # #             return result
# # #         except (redis.RedisError, json.JSONDecodeError, TypeError) as e:
# # #             ot_logger.warning(f"GET_REDIS_JSON ({self.username}): Error for key {key}: {e}, returning default")
# # #             return default

# # #     def _get_redis_set(self, key):
# # #         """ Retrieves a Redis set, decoding bytes. """
# # #         ot_logger.debug(f"GET_REDIS_SET ({self.username}): Key: {key}")
# # #         try:
# # #             raw_set = redis_client.smembers(key) or set()
# # #             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Raw set size: {len(raw_set)}")
# # #             result = {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# # #             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Decoded set: {result}")
# # #             return result
# # #         except redis.RedisError as e:
# # #             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
# # #             return set()

# # #     def _filter_candidates(self, candidates, option_type):
# # #         """
# # #         Filters signal candidates by sector (if enabled) and change threshold.
# # #         Prioritizes top sectors for better signal quality.
# # #         """
# # #         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Input candidates count: {len(candidates)}, option_type: {option_type}")
# # #         if not candidates:
# # #             ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): No candidates, returning empty list")
# # #             return []
# # #         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

# # #         if self.account.option_use_sector_filter:
# # #             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
# # #             sectors = self._get_redis_json(key, [])
# # #             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
# # #             ot_logger.debug(f"FILTER ({self.username}): Sector filter enabled, key: {key}, allowed sectors count: {len(allowed_sectors)}")
# # #             original_count = len(candidates)
# # #             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
# # #             ot_logger.info(
# # #                 f"FILTER ({self.username}): After sector filter ({allowed_sectors}), "
# # #                 f"{len(candidates)} of {original_count} remain."
# # #             )

# # #         if option_type == 'CE':
# # #             threshold = self.account.option_gainer_change_threshold
# # #             original_count = len(candidates)
# # #             candidates = [c for c in candidates if 'change' in c and c['change'] < threshold]
# # #             ot_logger.info(
# # #                 f"FILTER ({self.username}): After CE change % filter (<{threshold}%), "
# # #                 f"{len(candidates)} of {original_count} remain."
# # #             )
# # #         else:
# # #             threshold = self.account.option_loser_change_threshold
# # #             original_count = len(candidates)
# # #             candidates = [c for c in candidates if 'change' in c and c['change'] > threshold]
# # #             ot_logger.info(
# # #                 f"FILTER ({self.username}): After PE change % filter (>{threshold}%), "
# # #                 f"{len(candidates)} of {original_count} remain."
# # #             )

# # #         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Final filtered count: {len(candidates)}")
# # #         return candidates


# # # # Utility function used by _subscribe_open_trade_token
# # # def safe_int(x, default=None):
# # #     """
# # #     Safely converts input to an integer, handling strings/floats with fallbacks.
# # #     Used for token conversion to ensure WebSocket compatibility.
# # #     """
# # #     try:
# # #         return int(x)
# # #     except Exception:
# # #         try:
# # #             return int(float(x))
# # #         except Exception:
# # #             return default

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
# # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type, retry_if_exception_type

# # # Assuming these models and utilities are available in the project structure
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
# # MAX_CHASES = 5
# # DAYS_FOR_EXPIRY_ROLLOVER = 3
# # AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# # ORDER_PADDING_PCT = 0.02
# # LOCK_TIMEOUT_SECONDS = 10
# # KITE_RATE_LIMIT_PER_SEC = 10
# # RATE_LIMIT_KEY_PREFIX = "kite_rate_limit"
# # INITIAL_ENTRY_BUFFER = 0.10
# # MAX_CHASE_PAUSE_SECONDS = 5
# # DAILY_ORDER_LIMIT = 2500
# # DAILY_ORDER_KEY_PREFIX = "daily_orders"


# # def json_date_converter(o):
# #     """
# #     Converts date objects to ISO 8601 string format for JSON serialization.
# #     """
# #     ot_logger.debug(f"JSON_DATE_CONVERTER: Input object type: {type(o)}, value: {o}")
# #     if isinstance(o, date):
# #         result = o.isoformat()
# #         ot_logger.debug(f"JSON_DATE_CONVERTER: Converted date {o} to ISO string: {result}")
# #         return result
# #     else:
# #         error_msg = f"Object of type {o.__class__.__name__} is not JSON serializable"
# #         ot_logger.error(f"JSON_DATE_CONVERTER: TypeError raised: {error_msg}")
# #         raise TypeError(error_msg)


# # def cache_nfo_instruments_for_day():
# #     """
# #     Fetches all NFO (Nifty Futures & Options) instruments from the broker API
# #     and caches them in Redis for fast access by trading clients throughout the day.
# #     """
# #     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
# #     try:
# #         ot_logger.debug("NFO_CACHE: Querying for master account...")
# #         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
# #         ot_logger.debug(f"NFO_CACHE: Master account query result: {master_account}")
# #         if not master_account:
# #             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
# #             return

# #         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
# #         kite = get_kite(master_account)
# #         ot_logger.debug(f"NFO_CACHE: Kite instance obtained for account: {master_account.id}")
# #         nfo_list = kite.instruments("NFO")
# #         ot_logger.debug(f"NFO_CACHE: Fetched NFO instruments list length: {len(nfo_list)}")

# #         structured_instruments = defaultdict(list)
# #         ot_logger.debug(f"NFO_CACHE: Initial structured_instruments: {dict(structured_instruments)}")
# #         for inst in nfo_list:
# #             ot_logger.debug(f"NFO_CACHE: Processing instrument: {inst}")
# #             if 'expiry' in inst and isinstance(inst['expiry'], date):
# #                 inst['expiry'] = inst['expiry'].isoformat()
# #                 ot_logger.debug(f"NFO_CACHE: Converted expiry date to ISO: {inst['expiry']}")
            
# #             underlying = inst.get('name')
# #             ot_logger.debug(f"NFO_CACHE: Underlying for inst: {underlying}")
# #             if underlying:
# #                 structured_instruments[underlying].append(inst)
# #                 ot_logger.debug(f"NFO_CACHE: Added to structured_instruments[{underlying}]: {inst['tradingsymbol']}")

# #         ot_logger.debug(f"NFO_CACHE: Final structured_instruments keys: {list(structured_instruments.keys())}, total entries: {sum(len(v) for v in structured_instruments.values())}")
# #         if structured_instruments:
# #             cache_data = json.dumps(structured_instruments)
# #             ot_logger.debug(f"NFO_CACHE: JSON serialized data length: {len(cache_data)}")
# #             redis_client.set('nfo_instrument_cache', cache_data, ex=86400)
# #             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
# #         else:
# #             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
# #     except Exception as e:
# #         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# # class OptionsTradingClient:
# #     """
# #     Manages all live options trading logic for a single user account.
# #     """
# #     def __init__(self, account):
# #         """
# #         Initializes the trading client for the given account.
# #         """
# #         ot_logger.debug(f"OPTIONS_INIT: Input account ID: {account.id}")
# #         self.account = account
# #         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
# #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set username: {self.username}")
# #         self.kite = get_kite(account)
# #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Kite instance obtained")
# #         self.is_running = True
# #         self.lock = threading.Lock()
# #         self.nfo_instruments = {}
# #         self.nfo_lookup_map = {}
# #         self.open_trades_cache = {}
# #         self.last_settings_refresh = time.time()
# #         self.last_watermark_update_time = time.time()
# #         self.MAX_EXIT_CHASE_ATTEMPTS = MAX_CHASES
# #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set MAX_EXIT_CHASE_ATTEMPTS: {self.MAX_EXIT_CHASE_ATTEMPTS}")

# #         # Generate daily Redis keys
# #         today_str = datetime.now(IST).date().isoformat()
# #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Today string: {today_str}")
# #         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
# #         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
# #         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
# #         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
# #         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
# #         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
# #         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
# #         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
# #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# #         self.daily_orders_key = f"{DAILY_ORDER_KEY_PREFIX}:{self.account.id}:{today_str}"
# #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Generated Redis keys: wallet={self.wallet_key}, traded={self.traded_symbols_key}, daily_orders={self.daily_orders_key}, etc.")

# #         # Setup Redis Pub/Sub for order updates
# #         self.redis_pubsub = redis_client.pubsub()
# #         self.order_update_channel = f"order_updates:{self.account.id}"
# #         self.websocket_pubsub_channel = 'subscribe_tokens'
# #         ot_logger.debug(f"OPTIONS_INIT ({self.username}): PubSub channel: {self.order_update_channel}")

# #         try:
# #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
# #             if not redis_client: raise ConnectionError("Redis client unavailable.")
# #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Redis client check: OK")
# #             if not all([self.account.option_wallet > 0, self.account.option_lots > 0, self.account.option_max_total_trades > 0]):
# #                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
# #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Account config check: wallet={self.account.option_wallet}, lots={self.account.option_lots}, max_trades={self.account.option_max_total_trades}")
# #             if not self._load_nfo_instruments_from_cache():
# #                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
# #             ot_logger.debug(f"OPTIONS_INIT ({self.username}): NFO load check: OK")
            
# #             self._sync_option_trade_and_pnl_from_db()
# #             self.load_open_trades()
            
# #             # Initialize daily order counter
# #             redis_client.set(self.daily_orders_key, 0, ex=86400)
            
# #             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

# #         except Exception as e:
# #             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
# #             self.is_running = False

# #     def _get_daily_order_count(self):
# #         """ Fetch current daily order count from Redis. """
# #         count = int(redis_client.get(self.daily_orders_key) or 0)
# #         ot_logger.debug(f"DAILY_ORDER_COUNT ({self.username}): Current count: {count}")
# #         return count

# #     def _increment_daily_order_count(self):
# #         """ Increment and check if over limit. Returns True if under limit. """
# #         pipe = redis_client.pipeline()
# #         pipe.incr(self.daily_orders_key)
# #         pipe.expire(self.daily_orders_key, 86400)
# #         new_count = int(pipe.execute()[0])
# #         ot_logger.debug(f"INCREMENT_DAILY_ORDERS ({self.username}): New count: {new_count}")
# #         if new_count > DAILY_ORDER_LIMIT:
# #             ot_logger.warning(f"DAILY_ORDER_LIMIT ({self.username}): Exceeded {DAILY_ORDER_LIMIT}. Halting trading.")
# #             send_telegram_message(f"🚨 Order limit alert for {self.username}: {new_count}/{DAILY_ORDER_LIMIT + 500} reached.")
# #             self.is_running = False
# #             return False
# #         return True

# #     def _rate_limited_api_call(self, func, *args, **kwargs):
# #         """ Rate limiter for Kite API calls using Redis ZSET sliding window (10 requests/sec). """
# #         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Input func: {func.__name__}, args: {args}, kwargs: {kwargs}")
# #         key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
# #         limit = KITE_RATE_LIMIT_PER_SEC
# #         now = time.time()
# #         window = 1.0
# #         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Rate limit key: {key}, limit: {limit}, window: {window}, now: {now}")
# #         while True:
# #             pipe = redis_client.pipeline()
# #             recent_count = redis_client.zcount(key, now - window, now)
# #             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Recent count in window: {recent_count}")
# #             if recent_count < limit:
# #                 pipe.zadd(key, {str(now): now})
# #                 pipe.zremrangebyscore(key, 0, now - window)
# #                 pipe.expire(key, int(window * 2))
# #                 pipe.execute()
# #                 ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Acquired slot in rate limit window")
# #                 break
# #             else:
# #                 ot_logger.warning(f"RATE_LIMIT ({self.username}): Hit {limit}/sec for {func.__name__}. Backoff 0.1s.")
# #                 time.sleep(0.1)
# #                 now = time.time()
# #         try:
# #             result = func(*args, **kwargs)
# #             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Func {func.__name__} executed successfully, result type: {type(result)}")
# #             return result
# #         except Exception as e:
# #             ot_logger.error(f"RATE_LIMITED_CALL ({self.username}): {func.__name__} failed: {e}")
# #             raise

# #     def _rate_limited_place_order(self, **kwargs):
# #         """ 
# #         Rate-limited wrapper for kite.place_order with retry logic.
# #         """
# #         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Input kwargs: {kwargs}")

# #         # Revert retry condition to exclude only TokenException (like Code 1)
# #         @retry(
# #             stop=stop_after_attempt(3),
# #             wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
# #             retry=retry_if_not_exception_type(TokenException) # Only TokenException is excluded from retries
# #         )
# #         def place_with_limit(**kw):
# #             log_kwargs = kw.copy()
# #             ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
# #             try:
# #                 # Check daily order limit before placing
# #                 if not self._increment_daily_order_count():
# #                     raise OrderException("Daily order limit exceeded.")
                
# #                 # Ensure it's always a LIMIT order
# #                 current_order_type = kw.get('order_type')
# #                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Current order_type: {current_order_type}")
# #                 if current_order_type != self.kite.ORDER_TYPE_LIMIT:
# #                     error_msg = "Only LIMIT orders are allowed."
# #                     ot_logger.error(f"PLACE_ORDER ({self.username}): Attempted to place non-LIMIT order. Aborting. Error: {error_msg}")
# #                     raise OrderException(error_msg)
                
# #                 order_id = self._rate_limited_api_call(self.kite.place_order, **kw)
# #                 ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
# #                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Order ID type: {type(order_id)}, value: {order_id}")
# #                 return order_id
            
# #             except OrderException as e:
# #                 # Check for fatal funding errors. If found, re-raise OrderException.
# #                 if "insufficient funds" in str(e).lower() or "margin" in str(e).lower():
# #                     ot_logger.error(f"PLACE_ORDER ({self.username}): Insufficient funds - failing fast without retry: {e}")
# #                     self._validate_live_margins(kw.get('tradingsymbol'), kw.get('quantity'))
                
# #                 # For all OrderExceptions, re-raise. Since the decorator now allows retry, 
# #                 # tenacity will handle transient OrderExceptions correctly.
# #                 ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
# #                 raise

# #             except Exception as e:
# #                 # Catch other potential non-Order/Token exceptions (like GeneralException) and retry
# #                 ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
# #                 raise

# #         result = place_with_limit(**kwargs)
# #         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Final result: {result}")
# #         return result

# #     def _validate_live_margins(self, symbol, quantity):
# #         try:
# #             margins = self._rate_limited_api_call(self.kite.margins, segment='equity')
# #             ot_logger.debug(f"MARGIN_CHECK ({self.username}): Full margins response: {margins}")
# #             available_margin = margins.get('equity', {}).get('available', {}).get('live_balance', 0) or 0
# #             ot_logger.debug(f"MARGIN_CHECK ({self.username}): Extracted available_margin: {available_margin}")
            
# #             # Log if response is empty or missing keys
# #             if not margins or 'equity' not in margins or 'available' not in margins.get('equity', {}):
# #                 ot_logger.warning(f"MARGIN_CHECK ({self.username}): Invalid margins response: {margins}")
# #                 send_telegram_message(f"🚨 Invalid margins response for {self.username}: {margins}")
            
# #             # Get LTP for order params
# #             ltp_data = self._get_redis_json('live_nfo_ohlc_data').get(symbol, {})
# #             ltp = ltp_data.get('ltp', 0)
# #             ot_logger.debug(f"MARGIN_CHECK ({self.username}): LTP for {symbol}: {ltp}")
# #             if ltp <= 0:
# #                 raise ValueError(f"No valid LTP for {symbol}")

# #             # Calculate exact required margin using kite.order_margins
# #             order_params = [{
# #                 'exchange': self.kite.EXCHANGE_NFO,
# #                 'tradingsymbol': symbol,
# #                 'transaction_type': self.kite.TRANSACTION_TYPE_BUY,
# #                 'variety': self.kite.VARIETY_REGULAR,
# #                 'product': self.kite.PRODUCT_MIS,
# #                 'order_type': self.kite.ORDER_TYPE_LIMIT,
# #                 'quantity': quantity,
# #                 'price': ltp
# #             }]
# #             margin_req = self._rate_limited_api_call(self.kite.order_margins, order_params)[0].get('total', 0)
# #             ot_logger.debug(f"MARGIN_CHECK ({self.username}): Required margin for {symbol}: {margin_req}")

# #             if available_margin < margin_req:
# #                 error_msg = f"Insufficient live margin for {symbol}: Required ~{margin_req:.2f}, Available {available_margin:.2f}"
# #                 ot_logger.error(f"MARGIN_VALIDATION ({self.username}): {error_msg}")
# #                 send_telegram_message(f"🚨 {error_msg} for {self.username}")
# #                 raise OrderException(error_msg)
# #             ot_logger.info(f"MARGIN_VALIDATION ({self.username}): Passed for {symbol} (Req: {margin_req:.2f}, Avail: {available_margin:.2f})")
# #         except Exception as e:
# #             ot_logger.error(f"MARGIN_VALIDATION ({self.username}): Failed to fetch margins: {e}", exc_info=True)
# #             raise OrderException(f"Margin check failed: {e}")

# #     def _load_nfo_instruments_from_cache(self):
# #         """ Loads pre-cached NFO instruments from Redis and builds a lookup map. """
# #         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
# #         try:
# #             cache_key = 'nfo_instrument_cache'
# #             ot_logger.debug(f"NFO_LOAD ({self.username}): Fetching from Redis key: {cache_key}")
# #             nfo_cache_raw = redis_client.get(cache_key)
# #             ot_logger.debug(f"NFO_LOAD ({self.username}): Raw cache data type: {type(nfo_cache_raw)}, value: {nfo_cache_raw}")
# #             if nfo_cache_raw:
# #                 if isinstance(nfo_cache_raw, bytes): 
# #                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
# #                     ot_logger.debug(f"NFO_LOAD ({self.username}): Decoded bytes to string")
# #                 self.nfo_instruments = json.loads(nfo_cache_raw)
# #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Loaded nfo_instruments keys: {list(self.nfo_instruments.keys())}")
# #                 self.nfo_lookup_map = {}
# #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Initial nfo_lookup_map: {self.nfo_lookup_map}")
# #                 for underlying, contracts in self.nfo_instruments.items():
# #                     ot_logger.debug(f"NFO_LOAD ({self.username}): Processing underlying: {underlying}, contracts count: {len(contracts)}")
# #                     for inst in contracts:
# #                         tradingsymbol = inst.get('tradingsymbol')
# #                         ot_logger.debug(f"NFO_LOAD ({self.username}): Processing inst tradingsymbol: {tradingsymbol}")
# #                         if tradingsymbol:
# #                             token = inst.get('instrument_token') or inst.get('token')
# #                             ot_logger.debug(f"NFO_LOAD ({self.username}): Token for {tradingsymbol}: {token}")
# #                             if token:
# #                                 self.nfo_lookup_map[tradingsymbol] = inst
# #                                 ot_logger.debug(f"NFO_LOAD ({self.username}): Added to lookup_map: {tradingsymbol} -> {inst['name']}")
# #                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
# #                 ot_logger.debug(f"NFO_LOAD ({self.username}): Final nfo_lookup_map size: {len(self.nfo_lookup_map)}")
# #                 return True
# #             else:
# #                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
# #                 return False
# #         except (redis.RedisError, json.JSONDecodeError) as e:
# #             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
# #             return False

# #     def _subscribe_open_trade_token(self, symbol):
# #         """ Publishes the instrument token of a newly opened trade to the FnoTickerManager via Redis Pub/Sub. """
# #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Input symbol: {symbol}")
# #         inst = self.nfo_lookup_map.get(symbol)
# #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Found inst for {symbol}: {inst}")
# #         token = safe_int(inst.get('instrument_token') or inst.get('token')) if inst else None
# #         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Extracted token: {token}")
# #         if token:
# #             try:
# #                 pub_data = json.dumps([token])
# #                 ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Publishing data: {pub_data} to channel: {self.websocket_pubsub_channel}")
# #                 redis_client.publish(self.websocket_pubsub_channel, pub_data)
# #                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
# #             except Exception as e:
# #                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
# #         else:
# #             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}.")

# #     def _listen_for_order_updates(self):
# #         """ Dedicated thread for real-time order status updates from Pub/Sub. """
# #         ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Starting listener thread for channel: {self.order_update_channel}")
# #         try:
# #             self.redis_pubsub.subscribe(self.order_update_channel)
# #             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Subscribed to channel")
# #             for message in self.redis_pubsub.listen():
# #                 ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Received message type: {message.get('type')}, data: {message.get('data')}")
# #                 if message['type'] == 'message':
# #                     order_data = json.loads(message['data'])
# #                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Parsed order_data: {order_data}")
# #                     order_id = order_data.get('order_id')
# #                     order_status = order_data.get('status')
# #                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

# #                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
# #                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Found trade_to_reconcile: {trade_to_reconcile.id if trade_to_reconcile else None}")
                    
# #                     if trade_to_reconcile:
# #                         if order_status == 'COMPLETE':
# #                             current_status = trade_to_reconcile.status
# #                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Trade status: {current_status}")
# #                             if current_status == 'PENDING_ENTRY':
# #                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
# #                             elif current_status == 'PENDING_EXIT':
# #                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

# #                         elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
# #                             # Trigger chase logic for stuck limit orders
# #                             current_status = trade_to_reconcile.status
# #                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Handling non-complete status {order_status} for trade status {current_status}")
# #                             if current_status == 'PENDING_ENTRY':
# #                                 self._chase_stuck_entry(trade_to_reconcile, order_data)
# #                             elif current_status == 'PENDING_EXIT':
# #                                 self._chase_stuck_exit(trade_to_reconcile)

# #         except Exception as e:
# #             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

# #     def _acquire_symbol_lock(self, symbol, lock_type):
# #         """ Acquires a Redis-based distributed lock. """
# #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Attempting to acquire lock for symbol: {symbol}, type: {lock_type}")
# #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Lock key: {lock_key}")
# #         result = redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)
# #         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Set result: {result}")
# #         return result

# #     def _release_symbol_lock(self, symbol, lock_type):
# #         """ Releases the Redis lock. """
# #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Releasing lock for symbol: {symbol}, type: {lock_type}")
# #         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
# #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Lock key: {lock_key}")
# #         deleted_count = redis_client.delete(lock_key)
# #         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Deleted count: {deleted_count}")

# #     @transaction.atomic
# #     def _chase_stuck_entry(self, trade, order_data):
# #         """ Handles stuck entry by placing a new Padded Limit Order if initial (Best Ask + 0.10) fails. """
# #         ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Input trade ID: {trade.id}, order_data: {order_data}")
# #         if not self._acquire_symbol_lock(trade.id, 'entry'):
# #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Could not acquire lock for trade {trade.id}. Skipping.")
# #             return

# #         try:
# #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Fetching trade from DB with select_for_update")
# #             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Current trade status: {trade.status}")

# #             if trade.status != 'PENDING_ENTRY':
# #                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Trade status changed to {trade.status}, returning")
# #                 return
            
# #             # Increment chase count on failure
# #             trade.entry_chase_count = (trade.entry_chase_count or 0) + 1
# #             trade.save(update_fields=['entry_chase_count'])
# #             chase_count = trade.entry_chase_count
# #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Incremented entry_chase_count to {chase_count}")

# #             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
# #                 self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry failed after max chases ({chase_count}).")
# #                 ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed after max chases. Rolled back.")
# #                 return
            
# #             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Entry for {trade.symbol} failed. Initiating Padded Limit chase attempt {chase_count}.")

# #             # 1. Cancel previous order ONLY if order_id exists
# #             if trade.entry_order_id:
# #                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Attempting to cancel previous order ID: {trade.entry_order_id}")
# #                 try:
# #                     self._rate_limited_api_call(self.kite.cancel_order, order_id=trade.entry_order_id, variety=self.kite.VARIETY_REGULAR)
# #                     ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Cancelled previous order successfully")
# #                 except Exception as cancel_e:
# #                     ot_logger.warning(f"CHASE_STUCK_ENTRY ({self.username}): Failed to cancel previous order: {cancel_e}")
# #             else:
# #                 ot_logger.warning(f"CHASE_STUCK_ENTRY ({self.username}): No entry_order_id to cancel. Skipping.")

# #             # 2. Validate live margins before new placement
# #             self._validate_live_margins(trade.symbol, trade.quantity)

# #             # 3. Calculate new Padded Limit Price (aggressive 5% pad)
# #             limit_price = self._get_padded_entry_price(trade.symbol)
# #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Calculated padded entry price: {limit_price}")
            
# #             # 4. Place new Padded Limit Order
# #             new_order_id = self._rate_limited_place_order(
# #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# #                 tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
# #                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
# #             )
# #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Placed new order ID: {new_order_id}")

# #             # 5. Update DB with new order ID
# #             trade.entry_order_id = new_order_id
# #             trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
# #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Updated DB with new order ID and chase count")

# #             ot_logger.info(f"CHASE_ENTRY ({self.username}): New Padded Limit Entry placed. Attempt: {trade.entry_chase_count}")

# #         except Exception as e:
# #             ot_logger.error(f"CHASE_ENTRY ({self.username}): Error during entry chase: {e}", exc_info=True)
# #             self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Chase order placement failed.")
# #         finally:
# #             self._release_symbol_lock(trade.id, 'entry')
# #             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Released entry lock for trade {trade.id}")

# #     @transaction.atomic
# #     def _chase_stuck_exit(self, trade):
# #         """
# #         *** LIMIT ORDER ONLY CHASE WITH 5-RETRY AND 5S PAUSE ***
# #         Chases a stuck exit order by cancelling the original and placing a new Padded Limit Order.
# #         If max chases (5) are reached, it pauses for 5s and resets the count for a full retry cycle.
# #         """
# #         ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Input trade ID: {trade.id}")
# #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping chase.")
# #             return

# #         try:
# #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Fetching trade from DB with select_for_update")
# #             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
# #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current trade status: {trade.status}")

# #             if trade.status != 'PENDING_EXIT':
# #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Trade status changed to {trade.status}, returning")
# #                 return

# #             chase_count = trade.exit_chase_count or 0
# #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current exit_chase_count: {chase_count}")

# #             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
# #                 ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({self.MAX_EXIT_CHASE_ATTEMPTS}) reached for {trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
# #                 time.sleep(MAX_CHASE_PAUSE_SECONDS)
# #                 chase_count = 0
# #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Reset chase_count to 0 after pause")
            
# #             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

# #             # 1. Cancel the previous failed order ONLY if order_id exists
# #             if trade.exit_order_id:
# #                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Attempting to cancel previous order ID: {trade.exit_order_id}")
# #                 try:
# #                     self._rate_limited_api_call(self.kite.cancel_order, order_id=trade.exit_order_id, variety=self.kite.VARIETY_REGULAR)
# #                     ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Cancelled previous order successfully")
# #                 except Exception as cancel_e:
# #                     ot_logger.warning(f"CHASE_STUCK_EXIT ({self.username}): Failed to cancel previous order: {cancel_e}")
# #             else:
# #                 ot_logger.warning(f"CHASE_STUCK_EXIT ({self.username}): No exit_order_id to cancel. Skipping.")

# #             # 2. For exits, margin is usually available (selling), but validate anyway
# #             self._validate_live_margins(trade.symbol, trade.quantity)

# #             # 3. Place new Padded Limit Order (aggressive padding for exit fill)
# #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
# #             # Always treat a chase as an urgent/loss-cut scenario for maximum aggression.
# #             exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=False)
# #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Calculated aggressive exit price: {exit_price}")
            
# #             new_order_id = self._rate_limited_place_order(
# #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# #                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# #                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# #                 order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# #             )
# #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Placed new order ID: {new_order_id}")

# #             # 4. Update DB with new order ID and increment chase count
# #             trade.exit_order_id = new_order_id
# #             trade.exit_chase_count = chase_count + 1
# #             trade.save(update_fields=['exit_order_id', 'exit_chase_count'])
# #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Updated DB with new order ID and chase count: {trade.exit_chase_count}")

# #             ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {trade.exit_chase_count}")
            
# #         except Exception as e:
# #             ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
# #         finally:
# #             self._release_symbol_lock(trade.id, 'exit')
# #             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Released exit lock for trade {trade.id}")

# #     @transaction.atomic
# #     def _fallback_poll_exit(self, trade_id):
# #         """ Fallbacks polling thread for exit orders (Limit Order Chase only). """
# #         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Starting poll for trade ID: {trade_id}, max iterations: 5")
# #         for iteration in range(5):
# #             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Iteration {iteration + 1}")
# #             time.sleep(2 + iteration * 0.5)
# #             try:
# #                 # Fetch trade with lock inside the transaction
# #                 trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Fetched trade status: {trade.status}")
                
# #                 if trade.status != 'PENDING_EXIT':
# #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Status changed to {trade.status}, returning")
# #                     return
# #                 order_id = trade.exit_order_id
# #                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order ID: {order_id}")
# #                 if not order_id:
# #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): No order ID, returning")
# #                     return
                
# #                 # Check broker status
# #                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# #                 last_order = order_history[-1] if order_history else None
                
# #                 if last_order:
# #                     status = last_order.get('status')
# #                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order status: {status}")
                    
# #                     if status == 'COMPLETE':
# #                         # Use on_commit to reconcile only after the current transaction completes successfully
# #                         transaction.on_commit(lambda: self._reconcile_exit_from_event(trade_id, last_order))
# #                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Reconciled COMPLETE exit via transaction commit hook")
# #                         return
# #                     elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
# #                         # The chase function is designed to handle concurrency and will cancel the old order
# #                         self._chase_stuck_exit(trade)
# #                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Triggered chase for status {status}")
# #                         return
# #             except Exception as e:
# #                 ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")
        
# #         # Final check if max iterations reached and still PENDING_EXIT
# #         try:
# #             # We must use the unlocked version here since this code executes outside the loop's implicit transaction
# #             trade = AlgoTrade.objects.get(id=trade_id)
# #             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check - trade status: {trade.status}")
# #             if trade.status == 'PENDING_EXIT':
# #                 ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
# #                 # We chase using the unlocked object, _chase_stuck_exit handles the atomic lock inside its function
# #                 self._chase_stuck_exit(trade)
# #         except Exception as e:
# #             ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

# #     @transaction.atomic
# #     def _reconcile_entry_from_event(self, trade_id, order_data):
# #         """ Reconciles entry on COMPLETE, updates status/watermarks, and resets chase count. """
# #         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
# #         if not self._acquire_symbol_lock(trade_id, 'entry'):
# #             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# #             return
# #         trade = None
# #         try:
# #             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
# #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# #             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
# #             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_ENTRY':
# #                 filled_quantity = order_data.get('filled_quantity', 0)
# #                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Filled quantity: {filled_quantity}")
# #                 if filled_quantity > 0:
# #                     trade.status = 'OPEN'
# #                     trade.entry_price = order_data['average_price']
# #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Set entry_price: {trade.entry_price}")
# #                     trade.quantity = filled_quantity
# #                     trade.high_water_mark = trade.entry_price
# #                     trade.low_water_mark = trade.entry_price
# #                     trade.entry_chase_count = 0 # Reset on successful fill
# #                     trade.save()
# #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Saved trade updates, status: OPEN")
# #                     self.open_trades_cache[trade.id] = trade
# #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added to open_trades_cache, size now: {len(self.open_trades_cache)}")
# #                     redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added symbol to monitored: {trade.symbol}")
# #                     self._subscribe_open_trade_token(trade.symbol)
# #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetched live_nfo_ohlc_data keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}")
# #                     if live_nfo_ohlc_data:
# #                         ltp_data = live_nfo_ohlc_data.get(trade.symbol)
# #                         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
# #                         if ltp_data and ltp_data.get('ltp', 0) > 0:
# #                             self.check_exit_conditions(trade, ltp_data)
# #                             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Checked exit conditions with LTP: {ltp_data.get('ltp')}")
# #         except AlgoTrade.DoesNotExist:
# #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found.")
# #         except Exception as e:
# #             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
# #         finally:
# #             if trade:
# #                 self._release_symbol_lock(trade.id, 'entry')
# #                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Released entry lock for {trade.id}")

# #     @transaction.atomic
# #     def _reconcile_exit_from_event(self, trade_id, order_data):
# #         """ Reconciles exit on COMPLETE, calculates P&L, removes from cache, and resets chase count. """
# #         ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
# #         if not self._acquire_symbol_lock(trade_id, 'exit'):
# #             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
# #             return
# #         trade = None
# #         try:
# #             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
# #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
# #             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
# #             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_EXIT':
# #                 trade.status = 'CLOSED'
# #                 trade.exit_price = order_data['average_price']
# #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Set exit_price: {trade.exit_price}")
# #                 trade.exit_time = timezone.now()
# #                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
# #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Calculated PNL: {pnl}")
# #                 trade.pnl = pnl
# #                 trade.exit_chase_count = 0 # Reset on successful fill
# #                 trade.save()
# #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Saved trade updates, status: CLOSED, PNL: {pnl}")
# #                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
# #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Incremented daily PNL key by {pnl}")
# #                 self.open_trades_cache.pop(trade.id, None)
# #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from open_trades_cache, size now: {len(self.open_trades_cache)}")
# #                 redis_client.srem(self.monitored_symbols_key, trade.symbol)
# #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed symbol from monitored: {trade.symbol}")
# #                 redis_client.srem(self.exiting_trades_key, trade.id)
# #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from exiting_trades_key")
# #                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol}.")

# #             elif order_data.get('status') in ['REJECTED', 'CANCELLED'] and trade.status == 'PENDING_EXIT':
# #                 ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
# #                 self._chase_stuck_exit(trade)
# #         except AlgoTrade.DoesNotExist:
# #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
# #         except Exception as e:
# #             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
# #         finally:
# #             if trade:
# #                 self._release_symbol_lock(trade.id, 'exit')
# #                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Released exit lock for {trade.id}")

# #     def _handle_failed_placement(self, trade, option_type, reason=""):
# #         """ Rolls back a failed trade placement. """
# #         ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Input trade ID: {trade.id if trade else None}, option_type: {option_type}, reason: {reason}")
# #         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
# #         try:
# #             if trade and trade.id:
# #                 trade.status = 'FAILED'
# #                 trade.save()
# #                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Updated trade status to FAILED in DB")
# #             self._update_account_trade_count(option_type, -1)
# #             ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Decremented trade count for {option_type}")
            
# #             # --- Blacklist symbol immediately on any failure ---
# #             if trade and trade.symbol:
# #                 import re
# #                 match = re.match(r'([A-Z]+)', trade.symbol)
# #                 underlying_symbol = match.group(1) if match else trade.symbol
# #                 redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# #                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Blacklisted underlying symbol {underlying_symbol} for the day.")
# #             # --- END Blacklist ---

# #         except Exception as e:
# #             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

# #     def auto_square_off(self):
# #         """ Squares off all open positions using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
# #         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions with Limit Orders.")
# #         open_trades_list = list(self.open_trades_cache.values())
# #         ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Open trades count: {len(open_trades_list)}")
# #         for trade in open_trades_list:
# #             ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
# #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# #                 ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Triggering exit for trade {trade.id}")
# #                 self.exit_trade(trade, "Auto Square-Off - LIMIT ONLY")

# #     def check_for_expiry_day_exit(self, live_ohlc_data):
# #         """ Checks for expiry day and auto-squares off using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
# #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}")
# #         today = datetime.now(IST).date()
# #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Today date: {today}")
# #         open_trades_list = list(self.open_trades_cache.values())
# #         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Open trades count: {len(open_trades_list)}")
# #         for trade in open_trades_list:
# #             ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
# #             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
# #                 contract_details = self.nfo_lookup_map.get(trade.symbol)
# #                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Contract details for {trade.symbol}: {contract_details}")
# #                 if not contract_details:
# #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No contract details, continue")
# #                     continue

# #                 expiry_date_str = contract_details.get('expiry')
# #                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Expiry date str: {expiry_date_str}")
# #                 if not expiry_date_str:
# #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No expiry str, continue")
# #                     continue

# #                 try:
# #                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
# #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Parsed expiry date: {expiry_date}")
# #                 except ValueError:
# #                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): ValueError parsing expiry, continue")
# #                     continue
                
# #                 if expiry_date == today:
# #                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off with Limit Order.")
# #                     self.exit_trade(trade, "Expiry Day Square-Off - LIMIT ONLY")

# #     def run(self):
# #         """ Main trading loop. """
# #         ot_logger.debug(f"RUN ({self.username}): Starting run loop, is_running: {self.is_running}")
# #         if not self.is_running:
# #             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
# #             return

# #         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
# #         order_listener_thread.start()
# #         ot_logger.debug(f"RUN ({self.username}): Started order listener thread")

# #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
# #         while self.is_running:
# #             try:
# #                 self.refresh_settings_periodically()
# #                 if not self.account.is_option_trading_active:
# #                     ot_logger.debug(f"RUN ({self.username}): Trading not active, sleep 60s")
# #                     time.sleep(60); continue

# #                 # Check daily order limit before any activity
# #                 if self._get_daily_order_count() > DAILY_ORDER_LIMIT:
# #                     ot_logger.warning(f"RUN ({self.username}): Daily order limit exceeded. Sleeping 60s.")
# #                     time.sleep(60)
# #                     continue

# #                 now_ist = datetime.now(IST)
# #                 ot_logger.debug(f"RUN ({self.username}): Current IST time: {now_ist}")
# #                 is_trading_day = now_ist.weekday() < 5
# #                 ot_logger.debug(f"RUN ({self.username}): Is trading day: {is_trading_day}")
                
# #                 if is_trading_day:
# #                     current_time = now_ist.time()
# #                     ot_logger.debug(f"RUN ({self.username}): Current time: {current_time}")
# #                     if current_time >= AUTO_SQUARE_OFF_TIME:
# #                         ot_logger.debug(f"RUN ({self.username}): Time >= square off {AUTO_SQUARE_OFF_TIME}, triggering auto square off")
# #                         self.auto_square_off()

# #                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
# #                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #                     circuit_limits = self._get_redis_json('circuit_limits', {})
# #                     ot_logger.debug(f"RUN ({self.username}): Fetched live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, nfo keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}, circuit keys: {list(circuit_limits.keys())}")
# #                     if live_ohlc_data and live_nfo_ohlc_data:
# #                         self.check_for_expiry_day_exit(live_ohlc_data)
# #                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
# #                     start_time = self.account.option_trading_start_time
# #                     end_time = self.account.option_trading_end_time
# #                     ot_logger.debug(f"RUN ({self.username}): Trading window: {start_time} to {end_time}")
# #                     if current_time >= start_time and current_time <= end_time:
# #                         ot_logger.debug(f"RUN ({self.username}): Within trading window, scanning for signals")
# #                         if live_ohlc_data:
# #                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

# #                 loop_interval = getattr(settings, 'OPTION_LOOP_INTERVAL', 1.0)
# #                 ot_logger.debug(f"RUN ({self.username}): Sleeping for {loop_interval}s")
# #                 time.sleep(loop_interval)

# #             except TokenException as e:
# #                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
# #                 self.is_running = False
# #             except Exception as e:
# #                 # Catch the tenacity RetryError and stop the thread gracefully
# #                 if "RetryError" in str(e):
# #                     ot_logger.error(f"RUN_LOOP ({self.username}): CRITICAL RETRY ERROR. Stopping thread to prevent resource overuse. Error: {e}")
# #                     self.is_running = False
# #                 else:
# #                     ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
# #                     time.sleep(5)
                
# #         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

# #     def refresh_settings_periodically(self):
# #         """ Refreshes account settings from DB every 60 seconds. """
# #         current_time = time.time()
# #         time_since_refresh = current_time - self.last_settings_refresh
# #         ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Time since last refresh: {time_since_refresh}s")
# #         if time_since_refresh > 60:
# #             self.account.refresh_from_db()
# #             ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Refreshed account from DB, new wallet: {self.account.option_wallet}")
# #             self.last_settings_refresh = current_time

# #     def _sync_option_trade_and_pnl_from_db(self):
# #         """ Syncs daily trade counts and realized P&L from DB to Redis on startup or day change. """
# #         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
# #         today = datetime.now(IST).date()
# #         ot_logger.debug(f"SYNC ({self.username}): Today: {today}")
# #         self.account.refresh_from_db()
# #         ot_logger.debug(f"SYNC ({self.username}): Refreshed account, last_trade_date: {self.account.option_last_trade_date}")

# #         if self.account.option_last_trade_date != today:
# #             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
# #             self.account.option_last_trade_date = today
# #             self.account.option_call_trades_today = 0
# #             self.account.option_put_trades_today = 0
# #             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
# #             ot_logger.debug(f"SYNC ({self.username}): Saved DB updates for new day")
# #             keys_to_delete = [self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key]
# #             redis_client.delete(*keys_to_delete)
# #             ot_logger.debug(f"SYNC ({self.username}): Deleted Redis keys: {keys_to_delete}")
# #             redis_client.set(self.daily_pnl_key, 0, ex=86400)
# #             ot_logger.debug(f"SYNC ({self.username}): Set daily_pnl_key to 0")
# #         else:
# #             today_start = IST.localize(datetime.combine(today, dt_time.min))
# #             ot_logger.debug(f"SYNC ({self.username}): Today start: {today_start}")
            
# #             # Count CLOSED trades to get realized PNL
# #             closed_trades = AlgoTrade.objects.filter(
# #                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
# #             )
# #             closed_pnl = sum(t.pnl for t in closed_trades if t.pnl is not None)
# #             ot_logger.debug(f"SYNC ({self.username}): Queried closed trades count: {closed_trades.count()}, total PNL: {closed_pnl}")
# #             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
# #             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

# #         # Ensure trade counts accurately reflect all PENDING/OPEN trades + CLOSED trades
# #         today_start_dt = IST.localize(datetime.combine(today, dt_time.min))
# #         all_day_trades = AlgoTrade.objects.filter(account=self.account, trade_type='OPTION', entry_time__gte=today_start_dt)
        
# #         call_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='CE').count()
# #         put_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='PE').count()

# #         pipe = redis_client.pipeline()
# #         today_str = today.isoformat()
        
# #         # Override Redis counter with accurate DB count
# #         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:CE", call_trades_today)
# #         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:PE", put_trades_today)
        
# #         # Also update the Account DB fields to reflect the calculated count
# #         self.account.option_call_trades_today = call_trades_today
# #         self.account.option_put_trades_today = put_trades_today
# #         self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
        
# #         ot_logger.info(f"SYNC ({self.username}): FINAL SYNC - CE Trades: {call_trades_today}, PE Trades: {put_trades_today}")
        
# #         pipe.setnx(self.wallet_key, self.account.option_wallet)
# #         pipe.expire(self.wallet_key, 86400)
# #         pipe.execute()
# #         ot_logger.debug(f"SYNC ({self.username}): Executed pipeline for trade counts and wallet")

# #     def load_open_trades(self):
# #         """ Loads all open/pending trades from DB into the in-memory cache on startup. """
# #         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Querying DB for open/pending trades")
# #         # Only load trades that are still logically active
# #         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
# #         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Queried trades count: {open_trades.count()}")
# #         self.open_trades_cache = {}
# #         for trade in open_trades:
# #             ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}, symbol: {trade.symbol}")
# #             if trade.status == 'OPEN' and not trade.high_water_mark:
# #                 trade.high_water_mark = trade.entry_price
# #                 ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Set high_water_mark to entry_price: {trade.high_water_mark}")
# #             self.open_trades_cache[trade.id] = trade
            
# #             # Also add to monitored and exiting sets based on status
# #             if trade.status == 'OPEN':
# #                 redis_client.sadd(self.monitored_symbols_key, trade.symbol)
# #                 self._subscribe_open_trade_token(trade.symbol)
# #             elif trade.status == 'PENDING_EXIT':
# #                 redis_client.sadd(self.exiting_trades_key, trade.id)

# #         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

# #     def _find_best_option_contract(self, stock_data, option_type):
# #         """ Selects the best option contract (CE/PE) for the underlying. """
# #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Input stock_data: {stock_data}, option_type: {option_type}")
# #         underlying_symbol = stock_data['symbol']
# #         ltp = stock_data['ltp']
# #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Underlying: {underlying_symbol}, LTP: {ltp}")
# #         contracts = self.nfo_instruments.get(underlying_symbol, [])
# #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Available contracts for underlying: {len(contracts)}")
# #         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
# #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Filtered contracts (type={option_type}): {len(contracts)}")
# #         if not contracts:
# #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No contracts found, returning None")
# #             return None, None

# #         today = datetime.now(IST).date()
# #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Today: {today}")
# #         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))
# #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): All unique expiries: {all_expiries}")

# #         selected_expiry = None
# #         for expiry in all_expiries:
# #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Checking expiry: {expiry}")
# #             if expiry >= today:
# #                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
# #                 ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts at expiry: {len(contracts_at_expiry)}")
# #                 if contracts_at_expiry:
# #                     days_to_expiry = (expiry - today).days
# #                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Days to expiry: {days_to_expiry}")
# #                     if expiry == today and days_to_expiry <= DAYS_FOR_EXPIRY_ROLLOVER:
# #                         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Skipping due to rollover days")
# #                         continue
# #                     selected_expiry = expiry
# #                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected expiry: {selected_expiry}")
# #                     break
        
# #         if not selected_expiry:
# #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No valid expiry selected, returning None")
# #             return None, None
        
# #         selected_expiry_str = selected_expiry.isoformat()
# #         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
# #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts for selected expiry: {len(contracts_for_expiry)}")
        
# #         strike_step = get_strike_step(ltp)
# #         strike_pct = self.account.option_strike_percentage / 100.0
# #         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
# #         target_strike = round(target_price / strike_step) * strike_step
# #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Strike step: {strike_step}, pct: {strike_pct}, target_price: {target_price}, target_strike: {target_strike}")
        
# #         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
# #         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Best match strike diff: {abs(best_match.get('strike', float('inf')) - target_strike) if best_match else 'None'}")
# #         if best_match:
# #             lot_size = best_match.get('lot_size') or 1
# #             tradingsymbol = best_match.get('tradingsymbol')
# #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected tradingsymbol: {tradingsymbol}, lot_size: {lot_size}")
# #             return tradingsymbol, int(lot_size)
# #         else:
# #             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No best match, returning None")
# #             return None, None

# #     def _get_initial_entry_price(self, option_symbol):
# #         """
# #         Calculates the initial limit price for entry using **Best Ask Price**
# #         from market depth + a small buffer (INITIAL_ENTRY_BUFFER, 0.10) to ensure the
# #         LIMIT order is immediately aggressive enough to execute at the best available price.
# #         """
# #         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
        
# #         live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        
# #         # 1. Get Best Ask Price from Depth (Sell side)
# #         market_depth = live_nfo_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# #         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")
# #         best_ask_price = market_depth[0]['price'] if market_depth and market_depth[0].get('price') else 0

# #         if best_ask_price <= 0:
# #             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Best Ask Price is zero/missing. Attempting LTP fallback.")
            
# #             # 2. Fallback to LTP if Best Ask is unavailable
# #             ltp = get_option_ltp(
# #                 self.account,
# #                 option_symbol,
# #                 self.nfo_lookup_map,
# #                 live_nfo_ohlc_data
# #             )
# #             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): LTP fallback price: {ltp}")

# #             if ltp <= 0:
# #                 error_msg = f"Cannot determine initial entry price for {option_symbol}. Best Ask, LTP, and depth are zero/missing."
# #                 ot_logger.error(f"GET_INITIAL_ENTRY_PRICE ({self.username}): {error_msg}")
# #                 raise ValueError(error_msg)
            
# #             # If LTP is the only available price, use LTP + buffer
# #             price = ltp + INITIAL_ENTRY_BUFFER
# #             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Using LTP + buffer: {price} as aggressive entry (Best Ask unavailable).")
# #         else:
# #             # 3. Use Best Ask Price + buffer for an immediate fill
# #             # Setting limit price higher than the best ask ensures immediate fill at the best ask price.
# #             price = best_ask_price + INITIAL_ENTRY_BUFFER
# #             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Price = Best Ask ({best_ask_price}) + buffer ({INITIAL_ENTRY_BUFFER}) = {price}")
            
# #         limit_price = round_to_tick(price)
# #         ot_logger.info(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Final entry Limit Price calculated: {limit_price}")
# #         return limit_price

# #     def _get_padded_entry_price(self, option_symbol):
# #         """
# #         Calculates padded limit price for entry chases (Best Ask + aggressive padding).
# #         The padding is aggressive (5%) to maximize fill chance on subsequent attempts.
# #         """
# #         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
# #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# #         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")

# #         if not market_depth or not market_depth[0].get('price'):
# #             error_msg = f"Illiquid contract on entry chase: {option_symbol} - no Best Ask. Falling back to LTP for aggressive padding."
# #             ot_logger.error(f"GET_PADDED_ENTRY_PRICE ({self.username}): {error_msg}")
            
# #             # Fallback to LTP if Best Ask is unavailable (e.g., market depth vanished)
# #             ltp = live_ohlc_data.get(option_symbol, {}).get('ltp', 0)
# #             if ltp > 0:
# #                 best_ask_price = ltp # Use LTP as a base for aggressive calculation
# #                 ot_logger.warning(f"GET_PADDED_ENTRY_PRICE ({self.username}): Using LTP {ltp} as base for 5% padding.")
# #             else:
# #                 raise ValueError("Cannot determine entry chase price. No Best Ask or LTP available.")
# #         else:
# #             best_ask_price = market_depth[0]['price']
        
# #         # Aggressive padding (5%)
# #         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
# #         limit_price = round_to_tick(padded_price)
        
# #         ot_logger.info(f"GET_PADDED_ENTRY_PRICE ({self.username}): Chase entry Limit Price calculated: {limit_price} (Base Price: {best_ask_price})")
# #         return limit_price

# #     def _calculate_order_details(self, option_symbol, lot_size):
# #         """ Calculates required capital based on market price. """
# #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Input option_symbol: {option_symbol}, lot_size: {lot_size}")
# #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
# #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Market depth sell: {market_depth}")

# #         if market_depth and market_depth[0].get('price'):
# #             best_price = market_depth[0]['price']
# #             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Best price from depth: {best_price}")
# #         else:
# #             # Pass correct arguments for API fallback
# #             ltp = get_option_ltp(
# #                 self.account,
# #                 option_symbol,
# #                 self.nfo_lookup_map,
# #                 live_ohlc_data
# #             )
# #             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): LTP from get_option_ltp: {ltp}")
# #             if ltp <= 0:
# #                 error_msg = f"Illiquid contract (no depth or LTP): {option_symbol}"
# #                 ot_logger.error(f"CALCULATE_ORDER_DETAILS ({self.username}): {error_msg}")
# #                 raise ValueError(error_msg)
# #             best_price = ltp
        
# #         required_capital = best_price * lot_size * self.account.option_lots
# #         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Required capital: {best_price} * {lot_size} * {self.account.option_lots} = {required_capital}")
# #         return best_price, required_capital

# #     def _has_sufficient_capital(self, required_capital, symbol):
# #         """ Checks if available wallet balance meets required capital. """
# #         ot_logger.debug(f"HAS_SUFFICIENT_CAPITAL ({self.username}): Input required_capital: {required_capital}, symbol: {symbol}")
# #         # Now calls _validate_live_margins for accurate check
# #         try:
# #             # We must use a quantity based on lot size, not fixed '1'
# #             lot_size = self._find_best_option_contract({'symbol': symbol, 'ltp': 1000}, 'CE')[1] or 1 # Mock LTP 1000 to find the lot size
# #             self._validate_live_margins(symbol, self.account.option_lots * lot_size)
            
# #             wallet_val = float(redis_client.get(self.wallet_key) or 0)
# #             has_capital = wallet_val >= required_capital
# #             ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
# #             return has_capital
# #         except OrderException:
# #             return False # Margin validation failed

# #     def _reserve_trade_slot(self, option_type, underlying_symbol):
# #         """ Atomically reserves a trade slot using Lua script in Redis. """
# #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Input option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# #         today_str = datetime.now(IST).date().isoformat()
# #         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# #         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
# #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): res_key: {res_key}, count_key: {count_key}, max_trades: {max_trades}")
        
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
# #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Generated reservation_id: {reservation_id}")
# #         result = bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id))
# #         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Lua eval result: {result}")
# #         if result:
# #             return reservation_id
# #         else:
# #             return None

# #     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
# #         """ Commits a reservation by removing from pending set and incrementing committed count. """
# #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# #         today_str = datetime.now(IST).date().isoformat()
# #         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): res_key: {res_key}, count_key: {count_key}")
        
# #         lua_script = """
# #         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
# #             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
# #         end; return 0
# #         """
# #         result = bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id))
# #         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Lua eval result: {result}")
# #         if result:
# #             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

# #     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
# #         """ Releases a pending reservation on failure. """
# #         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
# #         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
# #         removed = redis_client.srem(res_key, reservation_id)
# #         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): SREM result: {removed}")
# #         if removed:
# #             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

# #     def _safe_decr_trade_count(self, option_type):
# #         """ Safely decrements Redis trade count only if >0. """
# #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Input option_type: {option_type}")
# #         today_str = datetime.now(IST).date().isoformat()
# #         key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
# #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Key: {key}")
# #         lua_result = redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)
# #         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Lua result: {lua_result}")

# #     @transaction.atomic
# #     def _update_account_trade_count(self, option_type, increment):
# #         """ Updates DB trade counts atomically with select_for_update. """
# #         ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Input option_type: {option_type}, increment: {increment}")
# #         try:
# #             acc = Account.objects.select_for_update().get(id=self.account.id)
# #             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Fetched account, current CE: {acc.option_call_trades_today}, PE: {acc.option_put_trades_today}")
# #             if option_type == 'CE':
# #                 acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
# #                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New CE count: {acc.option_call_trades_today}")
# #             else:
# #                 acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
# #                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New PE count: {acc.option_put_trades_today}")
# #             acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
# #             self.account = acc
# #             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Saved updates")
# #         except Exception as e:
# #             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")

# #     def exit_trade(self, trade, reason="", exit_order_type=None):
# #         """ Places an exit order (STRICTLY LIMIT) for a trade. *** NO MARKET ORDERS *** """
# #         ot_logger.debug(f"EXIT_TRADE ({self.username}): Input trade ID: {trade.id}, reason: {reason}, exit_order_type: {exit_order_type}")
# #         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
# #         if not self._acquire_symbol_lock(trade.id, 'exit'):
# #             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
# #             return

# #         try:
# #             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
# #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
# #             with transaction.atomic():
# #                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
# #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Fetched trade status: {trade_to_update.status}")
# #                 if trade_to_update.status != 'OPEN':
# #                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
# #                     return
                
# #                 # Use Padded Limit Order for all exits (SL, Target, Auto Square-off)
# #                 is_profit_taking = ("Target" in reason)
# #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Is profit taking: {is_profit_taking}")
# #                 exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
# #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Calculated exit price: {exit_price}")
                
# #                 order_id = self._rate_limited_place_order(
# #                     variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
# #                     tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# #                     quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# #                     order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
# #                 )
# #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Placed exit order ID: {order_id}")

# #                 trade_to_update.status = 'PENDING_EXIT'
# #                 trade_to_update.exit_order_id = order_id
# #                 trade_to_update.exit_chase_count = 1 # Start chase count
# #                 trade_to_update.save()
# #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Updated DB status to PENDING_EXIT, chase count: 1")
                
# #                 redis_client.sadd(self.exiting_trades_key, trade.id)
# #                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Added to exiting_trades_key")
# #                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED (LIMIT) for {trade.symbol} ({reason}), Order ID: {order_id}")
            
# #             # Start the critical thread to monitor and chase the order.
# #             fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_to_update.id,), daemon=True)
# #             fallback_thread.start()
# #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Started fallback poll thread")
# #         except AlgoTrade.DoesNotExist:
# #             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
# #             self.open_trades_cache.pop(trade.id, None)
# #         except Exception as e:
# #             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
# #             redis_client.srem(self.exiting_trades_key, trade.id)
# #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Removed from exiting_trades_key on error")
# #         finally:
# #             self._release_symbol_lock(trade.id, 'exit')
# #             ot_logger.debug(f"EXIT_TRADE ({self.username}): Released exit lock")

# #     def monitor_and_manage_trades(self, live_quotes):
# #         """ Monitors all open trades for exit conditions. """
# #         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Input live_quotes keys: {list(live_quotes.keys()) if live_quotes else []}")
# #         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# #         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Open trades count: {len(open_trades)}")
# #         if not open_trades:
# #             ot_logger.debug(f"MONITOR_TRADES ({self.username}): No open trades, returning")
# #             return

# #         for trade in open_trades:
# #             ltp_data = live_quotes.get(trade.symbol)
# #             ot_logger.debug(f"MONITOR_TRADES ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
# #             if ltp_data and ltp_data['ltp'] > 0:
# #                 self.check_exit_conditions(trade, ltp_data)
        
# #         self._batch_update_watermarks()

# #     def check_exit_conditions(self, trade, ltp_data):
# #         """ Evaluates exit conditions (Target, SL, Trailing SL). """
# #         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Input trade ID: {trade.id}, ltp_data: {ltp_data}")
# #         ltp = ltp_data.get('ltp', trade.entry_price)
# #         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP: {ltp}")
# #         if ltp <= 0:
# #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP <= 0, returning")
# #             return

# #         exit_triggered = False
# #         reason = ""

# #         if trade.transaction_type == 'BUY':
# #             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
# #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated high_water_mark: {trade.high_water_mark}")
# #             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
# #             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
# #             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
# #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): BUY - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")
            
# #             if ltp >= target_price:
# #                 exit_triggered = True; reason = "Target Hit"
# #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# #             elif ltp <= stop_loss_price:
# #                 exit_triggered = True; reason = "Stop Loss Hit"
# #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# #             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark:
# #                 exit_triggered = True; reason = "Trailing SL Hit"
# #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
# #         else: # SELL
# #             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
# #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated low_water_mark: {trade.low_water_mark}")
# #             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
# #             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
# #             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)
# #             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): SELL - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")

# #             if ltp <= target_price:
# #                 exit_triggered = True; reason = "Target Hit"
# #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# #             elif ltp >= stop_loss_price:
# #                 exit_triggered = True; reason = "Stop Loss Hit"
# #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
# #             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark:
# #                 exit_triggered = True; reason = "Trailing SL Hit"
# #                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
# #         if exit_triggered:
# #             ot_logger.info(f"CHECK_EXIT_CONDITIONS ({self.username}): Exit triggered for {trade.symbol}: {reason}, LTP: {ltp}")
# #             # Ensure we only try to exit if the trade isn't already pending exit (prevents the log spam)
# #             if not redis_client.sismember(self.exiting_trades_key, trade.id):
# #                 self.exit_trade(trade, reason)

# #     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
# #         """ Scans for new BUY (CE) or SELL (PE) signals. """
# #         # Check daily order limit before scanning
# #         if self._get_daily_order_count() > DAILY_ORDER_LIMIT * 0.8:
# #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Approaching daily order limit. Skipping scan.")
# #             send_telegram_message(f"⚠️ Approaching order limit for {self.username}: {self._get_daily_order_count()}/{DAILY_ORDER_LIMIT}")
# #             return
# #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, circuit_limits keys: {list(circuit_limits.keys())}")
# #         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
# #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): FNO stocks count: {len(fno_stocks)}")
# #         traded_today = self._get_redis_set(self.traded_symbols_key)
# #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Traded today: {traded_today}")
# #         now_time = datetime.now(IST).time()
# #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Now time: {now_time}")

# #         today_str = datetime.now(IST).date().isoformat()
# #         call_count_key = f"option_trade_count:{self.account.id}:{today_str}:CE"
# #         put_count_key = f"option_trade_count:{self.account.id}:{today_str}:PE"
        
# #         call_trades_today = int(redis_client.get(call_count_key) or 0)
# #         put_trades_today = int(redis_client.get(put_count_key) or 0)
# #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE trades today: {call_trades_today}, PE: {put_trades_today}")

# #         total_trades = call_trades_today + put_trades_today
# #         max_total = self.account.option_max_total_trades
# #         if total_trades >= max_total:
# #             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached ({total_trades}/{max_total}). No new trades will be placed.")
# #             return

# #         LONG_PCT_THRESHOLD = 0.002
# #         SHORT_PCT_THRESHOLD = -0.002
# #         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008
# #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Thresholds - LONG: {LONG_PCT_THRESHOLD}, SHORT: {SHORT_PCT_THRESHOLD}, DIFF: {OPEN_LOW_HIGH_MAX_DIFF_PCT}")

# #         # Handle CE (BUY) signals
# #         call_start_time = self.account.option_call_start_time
# #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE start time: {call_start_time}")
# #         if now_time >= call_start_time and call_trades_today < self.account.option_max_call_trades:
# #             gainers = self._get_redis_json('fno_gainers', [])
# #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Gainers count: {len(gainers)}")
# #             call_candidates = self._filter_candidates(gainers, 'CE')
# #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered CE candidates: {len(call_candidates)}")
# #             for stock in call_candidates:
# #                 symbol = stock.get('symbol')
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing CE candidate symbol: {symbol}")
# #                 if not symbol or symbol not in fno_stocks or symbol in traded_today:
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
# #                     continue
# #                 data = live_ohlc_data.get(symbol)
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
# #                 required_keys = ['open', 'low', 'high', 'ltp','volume']
# #                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
# #                     continue
                
# #                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

# #                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
# #                 if open_price > 0 and pct_change < LONG_PCT_THRESHOLD:
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} < threshold {LONG_PCT_THRESHOLD}, continue")
# #                     continue
# #                 open_low_diff = (open_price - low) / open_price if open_price > 0 else 0
# #                 open_low_diff_ok = open_low_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-low diff pct: {open_low_diff}, OK: {open_low_diff_ok}")

# #                 condition3 = volume > 4000
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - vol>4000: {condition3}")
# #                 if condition3 and ltp >200:
# #                     limits = circuit_limits.get(symbol, {})
# #                     upper_limit = limits.get('upper', float('inf'))
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Upper limit for {symbol}: {upper_limit}")
# #                     if ltp >= upper_limit:
# #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} >= upper limit {upper_limit}, continue")
# #                         continue
# #                     data['symbol'] = symbol
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating CE trade")
# #                     self.initiate_trade(data, 'CE')

# #         # Handle PE (SELL) signals
# #         put_start_time = self.account.option_put_start_time
# #         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): PE start time: {put_start_time}")
# #         if now_time >= put_start_time and put_trades_today < self.account.option_max_put_trades:
# #             losers = self._get_redis_json('fno_losers', [])
# #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Losers count: {len(losers)}")
# #             put_candidates = self._filter_candidates(losers, 'PE')
# #             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered PE candidates: {len(put_candidates)}")
# #             for stock in put_candidates:
# #                 symbol = stock.get('symbol')
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing PE candidate symbol: {symbol}")
# #                 if not symbol or symbol not in fno_stocks or symbol in traded_today:
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
# #                     continue
# #                 data = live_ohlc_data.get(symbol)
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
# #                 required_keys = ['open', 'high', 'low', 'ltp', 'volume']
# #                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
# #                     continue
                
# #                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

# #                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
# #                 if open_price > 0 and pct_change > SHORT_PCT_THRESHOLD:
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} > threshold {SHORT_PCT_THRESHOLD}, continue")
# #                     continue
# #                 open_high_diff = (high - open_price) / open_price if open_price > 0 else 0
# #                 open_high_diff_ok = open_high_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-high diff pct: {open_high_diff}, OK: {open_high_diff_ok}")

# #                 condition1 = open_price == high or open_high_diff_ok
# #                 condition2 = volume > 4000
# #                 condition3 = ltp <= low
# #                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==high or diff OK: {condition1}, vol>3000: {condition2}, ltp>300: {condition3}")
# #                 if condition1 and condition2 and condition3:
# #                     limits = circuit_limits.get(symbol, {})
# #                     lower_limit = limits.get('lower', float('-inf'))
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Lower limit for {symbol}: {lower_limit}")
# #                     if ltp <= lower_limit:
# #                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} <= lower limit {lower_limit}, continue")
# #                         continue
# #                     data['symbol'] = symbol
# #                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating PE trade")
# #                     self.initiate_trade(data, 'PE')

# #     def initiate_trade(self, stock_data, option_type):
# #         """
# #         Full trade initiation flow with initial (Best Ask + 0.10) LIMIT order.
# #         Ensures atomic trade creation, placement, and state management.
# #         """
# #         underlying_symbol = stock_data['symbol']
# #         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")
# #         # CRITICAL CONCURRENCY CONTROL: Acquire a symbol lock immediately.
# #         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
# #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
# #             return
# #         reservation_id = None
# #         trade = None
# #         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
    
# #         # Use Redis monitored set to prevent multiple concurrent attempts on the same underlying
# #         add_result = redis_client.sadd(monitored_key, underlying_symbol)
# #         # FIX: Change debug to warning to ensure visibility of silent exit on already monitored symbols
# #         if not add_result:
# #             self._release_symbol_lock(underlying_symbol, 'entry');
# #             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Skipping {underlying_symbol}. Already actively monitored.")
# #             return
# #         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Added to monitored symbols, result: {add_result}")
    
# #         try:
# #             # 1. Trade Count Reservation
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting trade count reservation for {underlying_symbol} ({option_type})")
# #             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Reserved slot ID: {reservation_id}")
# #             if not reservation_id:
# #                 raise ValueError("Failed to reserve trade slot (Max Trades Reached).")
            
# #             # 2. Contract Selection
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting contract selection for {underlying_symbol} ({option_type})")
# #             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Found option_symbol: {option_symbol}, lot_size: {lot_size}")
# #             if not option_symbol:
# #                 raise ValueError("Could not find a suitable option contract.")
# #             quantity = lot_size * self.account.option_lots
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Calculated quantity: {quantity}")
            
# #             # 3. Pre-Trade Checks (Liquidity and Max Lot)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting liquidity check for {option_symbol}, quantity_needed: {quantity}")
# #             if not self._check_liquidity(option_symbol, quantity):
# #                 raise ValueError("Liquidity check failed.")
# #             max_lot_limit = self.account.option_max_lot_size_limit
# #             if max_lot_limit > 0 and lot_size > max_lot_limit:
# #                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Lot size ({lot_size}) exceeds user limit ({max_lot_limit}). Skipping.")
# #                 raise ValueError("Lot size exceeds limit.")
            
# #             # 4. Price Calculation (Aggressively uses Best Ask + Buffer)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting initial entry price calculation for {option_symbol}")
# #             limit_price = self._get_initial_entry_price(option_symbol)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Initial aggressive limit price: {limit_price}")
# #             required_capital = limit_price * quantity
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Required capital: {required_capital}")
            
# #             # 5. Capital Check (includes margin validation)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting capital/margin validation for {option_symbol}")
# #             if not self._has_sufficient_capital(required_capital, option_symbol):
# #                 raise ValueError("Insufficient capital/margin.")
            
# #             # 6. Create Trade Record (DB Transaction)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting DB trade creation")
# #             with transaction.atomic():
# #                 trade = AlgoTrade.objects.create(
# #                     account=self.account, symbol=option_symbol, transaction_type='BUY',
# #                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
# #                     status='PENDING_ENTRY', entry_time=timezone.now(),
# #                     entry_chase_count=0, exit_chase_count=0
# #                 )
# #                 ot_logger.info(f"INITIATE_TRADE ({self.username}): Created DB trade ID: {trade.id} as PENDING_ENTRY.")
# #                 self._update_account_trade_count(option_type, 1)
            
# #             # 7. Place Order (Broker API)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting order placement for {option_symbol}")
# #             order_params = {
# #                 'variety': self.kite.VARIETY_REGULAR,
# #                 'exchange': self.kite.EXCHANGE_NFO, 'tradingsymbol': option_symbol,
# #                 'transaction_type': self.kite.TRANSACTION_TYPE_BUY, 'quantity': quantity,
# #                 'product': self.kite.PRODUCT_MIS, 'order_type': self.kite.ORDER_TYPE_LIMIT, 'price': limit_price
# #             }
# #             order_id = self._rate_limited_place_order(**order_params)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Placed order ID: {order_id}")
            
# #             # 8. Update Trade & Commit Reservation
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting DB update and reservation commit")
# #             with transaction.atomic():
# #                 trade.entry_order_id = order_id
# #                 trade.entry_chase_count = 1
# #                 trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
# #                 ot_logger.debug(f"INITIATE_TRADE ({self.username}): Updated DB with order ID and chase count 1")
# #             self._commit_reservation(reservation_id, option_type, underlying_symbol)
# #             reservation_id = None
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Committed reservation")
# #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# #             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Aggressive Limit (Best Ask + 0.10) placed.")
            
# #             # Fallback check after 2s
# #             time.sleep(2)
# #             if self._get_daily_order_count() < DAILY_ORDER_LIMIT * 0.9:
# #                 try:
# #                     order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
# #                     last_order = order_history[-1] if order_history else None
# #                     ot_logger.debug(f"INITIATE_TRADE ({self.username}): Order history last status: {last_order.get('status') if last_order else None}")
# #                     if last_order and last_order.get('status') == 'COMPLETE':
# #                         self._reconcile_entry_from_event(trade.id, last_order)
# #                     elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
# #                         # If it's still 'OPEN' (stuck Limit) or immediately failed, trigger chase.
# #                         self._chase_stuck_entry(trade, last_order)
# #                 except Exception as poll_e:
# #                     ot_logger.warning(f"INITIATE_TRADE ({self.username}): Fallback poll failed: {poll_e}")
# #         except (ValueError, OrderException, GeneralException) as e:
# #             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
# #             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}", exc_info=True)
            
# #             # Rollback: Blacklist, set status to FAILED, and decrement count.
# #             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
# #             ot_logger.warning(f"INITIATE_TRADE_FAILED ({self.username}): Blacklisted {underlying_symbol} due to failure.")
            
# #             if trade and trade.id:
# #                 trade.status = 'FAILED'
# #                 trade.save()
# #             self._update_account_trade_count(option_type, -1)
            
# #         finally:
# #             if reservation_id:
# #                 self._release_reservation(reservation_id, option_type, underlying_symbol)
            
# #             # Always ensure the symbol lock is released
# #             self._release_symbol_lock(underlying_symbol, 'entry')
# #             # FIX: Remove symbol from the monitored set upon exit (success or failure)
# #             # This ensures that subsequent iterations can try again if the blacklist didn't take hold, 
# #             # or if the symbol should be available next day.
# #             redis_client.srem(monitored_key, underlying_symbol)
# #             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Released entry lock and monitored status for {underlying_symbol}.")

# #     def _check_liquidity(self, symbol, quantity_needed):
# #         """ Pre-trade liquidity check. """
# #         ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Input symbol: {symbol}, quantity_needed: {quantity_needed}")
# #         try:
# #             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #             depth = live_ohlc_data.get(symbol, {}).get('depth', {})
# #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Depth for {symbol}: {depth}")

# #             bids = depth.get('buy', []); asks = depth.get('sell', [])
# #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Bids count: {len(bids)}, Asks count: {len(asks)}")
# #             if not bids or not asks:
# #                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
# #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): No bids/asks, LTP fallback: {ltp}")
# #                 result = ltp > 0
# #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Result from LTP check: {result}")
# #                 return result

# #             best_bid = bids[0]['price']; best_ask = asks[0]['price']
# #             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')
# #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Best bid: {best_bid}, ask: {best_ask}, spread: {spread}")

# #             if spread > 0.05:
# #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Spread {spread} > 0.05, returning False")
# #                 return False

# #             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
# #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Total ask qty (top 5): {total_ask_quantity}")
# #             if total_ask_quantity < quantity_needed:
# #                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Ask qty {total_ask_quantity} < needed {quantity_needed}, returning False")
# #                 return False

# #             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): All checks passed, returning True")
# #             return True
# #         except Exception as e:
# #             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
# #             return False

# #     def _get_exit_limit_price(self, symbol, is_profit_taking):
# #         """
# #         Calculates padded limit price for exit orders (buy-side depth).
# #         """
# #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Input symbol: {symbol}, is_profit_taking: {is_profit_taking}")
# #         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
# #         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')
# #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Buy depth: {market_depth}")

# #         if not market_depth or not market_depth[0].get('price') or market_depth[0].get('price') <= 0:
# #             error_msg = f"Illiquid contract on exit: {symbol} - No Best Bid Price available."
# #             ot_logger.error(f"GET_EXIT_LIMIT_PRICE ({self.username}): {error_msg}")
# #             raise ValueError(error_msg) # Force failure if no liquidity to avoid impossible price

# #         best_bid_price = market_depth[0]['price']
# #         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Best bid: {best_bid_price}")

# #         if is_profit_taking:
# #             # Use full padding (2%) for profit taking (maximizes fill speed, minor price reduction).
# #             padding_factor = ORDER_PADDING_PCT
# #             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Profit taking padding: {padding_factor}")
# #         else:
# #             # Use reduced padding (1%) for stop loss/trailing SL (aggressive sell-off with slightly less price damage).
# #             padding_factor = ORDER_PADDING_PCT / 2
# #             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Loss cut padding: {padding_factor}")


# #         # Calculate aggressive limit price: Best Bid * (1 - padding_factor)
# #         padded_price = best_bid_price * (1 - padding_factor)
        
# #         # Ensure the padded price is not zero or negative (a safeguard for deep OTM options)
# #         if padded_price <= 0.05: # Keep a minimum price floor for very cheap options
# #             padded_price = 0.10
# #             ot_logger.warning(f"GET_EXIT_LIMIT_PRICE ({self.username}): Padded price fell near zero, using minimum floor 0.10.")
        
# #         price = round_to_tick(padded_price)
# #         ot_logger.info(f"GET_EXIT_LIMIT_PRICE ({self.username}): Final Exit Limit Price: {price} (Base Bid: {best_bid_price})")
# #         return price

# #     def _batch_update_watermarks(self):
# #         """ Batches DB updates for high/low watermarks every 5 seconds. """
# #         current_time = time.time()
# #         time_since_update = current_time - self.last_watermark_update_time
# #         ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Time since last: {time_since_update}s")
# #         if time_since_update > 5:
# #             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
# #             ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Trades to update: {len(trades_to_update)}")
# #             if trades_to_update:
# #                 try:
# #                     updated_count = AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
# #                     ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Bulk update affected rows: {updated_count}")
# #                     self.last_watermark_update_time = current_time
# #                 except Exception as e:
# #                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

# #     def _get_redis_json(self, key, default=None):
# #         """ Safely retrieves and parses JSON from Redis. """
# #         ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Key: {key}, default: {default}")
# #         try:
# #             raw = redis_client.get(key)
# #             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Raw value type: {type(raw)}, value: {raw}")
# #             result = json.loads(raw) if raw else default
# #             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Parsed result type: {type(result)}")
# #             return result
# #         except (redis.RedisError, json.JSONDecodeError, TypeError) as e:
# #             ot_logger.warning(f"GET_REDIS_JSON ({self.username}): Error for key {key}: {e}, returning default")
# #             return default

# #     def _get_redis_set(self, key):
# #         """ Retrieves a Redis set, decoding bytes. """
# #         ot_logger.debug(f"GET_REDIS_SET ({self.username}): Key: {key}")
# #         try:
# #             raw_set = redis_client.smembers(key) or set()
# #             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Raw set size: {len(raw_set)}")
# #             result = {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
# #             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Decoded set: {result}")
# #             return result
# #         except redis.RedisError as e:
# #             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
# #             return set()

# #     def _filter_candidates(self, candidates, option_type):
# #         """
# #         Filters signal candidates by sector (if enabled) and change threshold.
# #         Prioritizes top sectors for better signal quality.
# #         """
# #         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Input candidates count: {len(candidates)}, option_type: {option_type}")
# #         if not candidates:
# #             ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): No candidates, returning empty list")
# #             return []
# #         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

# #         if self.account.option_use_sector_filter:
# #             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
# #             sectors = self._get_redis_json(key, [])
# #             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
# #             ot_logger.debug(f"FILTER ({self.username}): Sector filter enabled, key: {key}, allowed sectors count: {len(allowed_sectors)}")
# #             original_count = len(candidates)
# #             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
# #             ot_logger.info(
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

# #         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Final filtered count: {len(candidates)}")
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
# from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type, retry_if_exception_type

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
# MAX_CHASES = 5
# DAYS_FOR_EXPIRY_ROLLOVER = 3
# AUTO_SQUARE_OFF_TIME = dt_time(15, 15)
# ORDER_PADDING_PCT = 0.02
# LOCK_TIMEOUT_SECONDS = 10
# KITE_RATE_LIMIT_PER_SEC = 10
# RATE_LIMIT_KEY_PREFIX = "kite_rate_limit"
# INITIAL_ENTRY_BUFFER = 0.10
# MAX_CHASE_PAUSE_SECONDS = 5
# DAILY_ORDER_LIMIT = 2500
# DAILY_ORDER_KEY_PREFIX = "daily_orders"


# def json_date_converter(o):
#     """
#     Converts date objects to ISO 8601 string format for JSON serialization.
#     """
#     ot_logger.debug(f"JSON_DATE_CONVERTER: Input object type: {type(o)}, value: {o}")
#     if isinstance(o, date):
#         result = o.isoformat()
#         ot_logger.debug(f"JSON_DATE_CONVERTER: Converted date {o} to ISO string: {result}")
#         return result
#     else:
#         error_msg = f"Object of type {o.__class__.__name__} is not JSON serializable"
#         ot_logger.error(f"JSON_DATE_CONVERTER: TypeError raised: {error_msg}")
#         raise TypeError(error_msg)


# def cache_nfo_instruments_for_day():
#     """
#     Fetches all NFO (Nifty Futures & Options) instruments from the broker API
#     and caches them in Redis for fast access by trading clients throughout the day.
#     """
#     ot_logger.info("NFO_CACHE: Starting daily NFO instrument caching process...")
#     try:
#         ot_logger.debug("NFO_CACHE: Querying for master account...")
#         master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
#         ot_logger.debug(f"NFO_CACHE: Master account query result: {master_account}")
#         if not master_account:
#             ot_logger.error("NFO_CACHE: No master account found to fetch instruments.")
#             return

#         ot_logger.info("NFO_CACHE: Master account found. Fetching instruments from broker.")
#         kite = get_kite(master_account)
#         ot_logger.debug(f"NFO_CACHE: Kite instance obtained for account: {master_account.id}")
#         nfo_list = kite.instruments("NFO")
#         ot_logger.debug(f"NFO_CACHE: Fetched NFO instruments list length: {len(nfo_list)}")

#         structured_instruments = defaultdict(list)
#         ot_logger.debug(f"NFO_CACHE: Initial structured_instruments: {dict(structured_instruments)}")
#         for inst in nfo_list:
#             ot_logger.debug(f"NFO_CACHE: Processing instrument: {inst}")
#             if 'expiry' in inst and isinstance(inst['expiry'], date):
#                 inst['expiry'] = inst['expiry'].isoformat()
#                 ot_logger.debug(f"NFO_CACHE: Converted expiry date to ISO: {inst['expiry']}")
            
#             underlying = inst.get('name')
#             ot_logger.debug(f"NFO_CACHE: Underlying for inst: {underlying}")
#             if underlying:
#                 structured_instruments[underlying].append(inst)
#                 ot_logger.debug(f"NFO_CACHE: Added to structured_instruments[{underlying}]: {inst['tradingsymbol']}")

#         ot_logger.debug(f"NFO_CACHE: Final structured_instruments keys: {list(structured_instruments.keys())}, total entries: {sum(len(v) for v in structured_instruments.values())}")
#         if structured_instruments:
#             cache_data = json.dumps(structured_instruments)
#             ot_logger.debug(f"NFO_CACHE: JSON serialized data length: {len(cache_data)}")
#             redis_client.set('nfo_instrument_cache', cache_data, ex=86400)
#             ot_logger.info(f"NFO_CACHE: Successfully cached NFO instruments for {len(structured_instruments)} underlyings.")
#         else:
#             ot_logger.error("NFO_CACHE: No NFO instruments were fetched or structured.")
#     except Exception as e:
#         ot_logger.exception(f"NFO_CACHE: Critical error during NFO instrument caching: {e}")


# class OptionsTradingClient:
#     """
#     Manages all live options trading logic for a single user account.
#     """
#     def __init__(self, account):
#         """
#         Initializes the trading client for the given account.
#         """
#         ot_logger.debug(f"OPTIONS_INIT: Input account ID: {account.id}")
#         self.account = account
#         self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
#         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set username: {self.username}")
#         self.kite = get_kite(account)
#         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Kite instance obtained")
#         self.is_running = True
#         self.lock = threading.Lock()
#         self.nfo_instruments = {}
#         self.nfo_lookup_map = {}
#         self.open_trades_cache = {}
#         self.last_settings_refresh = time.time()
#         self.last_watermark_update_time = time.time()
#         self.MAX_EXIT_CHASE_ATTEMPTS = MAX_CHASES
#         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Set MAX_EXIT_CHASE_ATTEMPTS: {self.MAX_EXIT_CHASE_ATTEMPTS}")

#         # Generate daily Redis keys
#         today_str = datetime.now(IST).date().isoformat()
#         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Today string: {today_str}")
#         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
#         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
#         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
#         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
#         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
#         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
#         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
#         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
#         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
#         self.daily_orders_key = f"{DAILY_ORDER_KEY_PREFIX}:{self.account.id}:{today_str}"
#         ot_logger.debug(f"OPTIONS_INIT ({self.username}): Generated Redis keys: wallet={self.wallet_key}, traded={self.traded_symbols_key}, daily_orders={self.daily_orders_key}, etc.")

#         # Setup Redis Pub/Sub for order updates
#         self.redis_pubsub = redis_client.pubsub()
#         self.order_update_channel = f"order_updates:{self.account.id}"
#         self.websocket_pubsub_channel = 'subscribe_tokens'
#         ot_logger.debug(f"OPTIONS_INIT ({self.username}): PubSub channel: {self.order_update_channel}")

#         try:
#             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
#             if not redis_client: raise ConnectionError("Redis client unavailable.")
#             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Redis client check: OK")
#             if not all([self.account.option_wallet > 0, self.account.option_lots > 0, self.account.option_max_total_trades > 0]):
#                 raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
#             ot_logger.debug(f"OPTIONS_INIT ({self.username}): Account config check: wallet={self.account.option_wallet}, lots={self.account.option_lots}, max_trades={self.account.option_max_total_trades}")
#             if not self._load_nfo_instruments_from_cache():
#                 raise FileNotFoundError("NFO instrument cache not found in Redis.")
#             ot_logger.debug(f"OPTIONS_INIT ({self.username}): NFO load check: OK")
            
#             self._sync_option_trade_and_pnl_from_db()
#             self.load_open_trades()
            
#             # Initialize daily order counter
#             redis_client.set(self.daily_orders_key, 0, ex=86400)
            
#             # FIXED: Set TTL on monitored_symbols_key to prevent persistence
#             redis_client.expire(self.monitored_symbols_key, 86400)
            
#             # FIXED: Clear monitored set if no open trades on init (stale cleanup)
#             if len(self.open_trades_cache) == 0:
#                 redis_client.delete(self.monitored_symbols_key)
#                 ot_logger.info(f"OPTIONS_INIT ({self.username}): Cleared monitored_symbols_key on init (no open trades).")
            
#             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

#         except Exception as e:
#             ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
#             self.is_running = False

#     def _get_daily_order_count(self):
#         """ Fetch current daily order count from Redis. """
#         count = int(redis_client.get(self.daily_orders_key) or 0)
#         ot_logger.debug(f"DAILY_ORDER_COUNT ({self.username}): Current count: {count}")
#         return count

#     def _increment_daily_order_count(self):
#         """ Increment and check if over limit. Returns True if under limit. """
#         pipe = redis_client.pipeline()
#         pipe.incr(self.daily_orders_key)
#         pipe.expire(self.daily_orders_key, 86400)
#         new_count = int(pipe.execute()[0])
#         ot_logger.debug(f"INCREMENT_DAILY_ORDERS ({self.username}): New count: {new_count}")
#         if new_count > DAILY_ORDER_LIMIT:
#             ot_logger.warning(f"DAILY_ORDER_LIMIT ({self.username}): Exceeded {DAILY_ORDER_LIMIT}. Halting trading.")
#             send_telegram_message(f"🚨 Order limit alert for {self.username}: {new_count}/{DAILY_ORDER_LIMIT + 500} reached.")
#             self.is_running = False
#             return False
#         return True

#     def _rate_limited_api_call(self, func, *args, **kwargs):
#         """ Rate limiter for Kite API calls using Redis ZSET sliding window (10 requests/sec). """
#         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Input func: {func.__name__}, args: {args}, kwargs: {kwargs}")
#         key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
#         limit = KITE_RATE_LIMIT_PER_SEC
#         now = time.time()
#         window = 1.0
#         ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Rate limit key: {key}, limit: {limit}, window: {window}, now: {now}")
#         while True:
#             pipe = redis_client.pipeline()
#             recent_count = redis_client.zcount(key, now - window, now)
#             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Recent count in window: {recent_count}")
#             if recent_count < limit:
#                 pipe.zadd(key, {str(now): now})
#                 pipe.zremrangebyscore(key, 0, now - window)
#                 pipe.expire(key, int(window * 2))
#                 pipe.execute()
#                 ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Acquired slot in rate limit window")
#                 break
#             else:
#                 ot_logger.warning(f"RATE_LIMIT ({self.username}): Hit {limit}/sec for {func.__name__}. Backoff 0.1s.")
#                 time.sleep(0.1)
#                 now = time.time()
#         try:
#             result = func(*args, **kwargs)
#             ot_logger.debug(f"RATE_LIMITED_CALL ({self.username}): Func {func.__name__} executed successfully, result type: {type(result)}")
#             return result
#         except Exception as e:
#             ot_logger.error(f"RATE_LIMITED_CALL ({self.username}): {func.__name__} failed: {e}")
#             raise

#     def _rate_limited_place_order(self, **kwargs):
#         """ 
#         Rate-limited wrapper for kite.place_order with retry logic.
#         """
#         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Input kwargs: {kwargs}")

#         # Revert retry condition to exclude only TokenException (like Code 1)
#         @retry(
#             stop=stop_after_attempt(3),
#             wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
#             retry=retry_if_not_exception_type(TokenException) # Only TokenException is excluded from retries
#         )
#         def place_with_limit(**kw):
#             log_kwargs = kw.copy()
#             ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
#             try:
#                 # Check daily order limit before placing
#                 if not self._increment_daily_order_count():
#                     raise OrderException("Daily order limit exceeded.")
                
#                 # Ensure it's always a LIMIT order
#                 current_order_type = kw.get('order_type')
#                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Current order_type: {current_order_type}")
#                 if current_order_type != self.kite.ORDER_TYPE_LIMIT:
#                     error_msg = "Only LIMIT orders are allowed."
#                     ot_logger.error(f"PLACE_ORDER ({self.username}): Attempted to place non-LIMIT order. Aborting. Error: {error_msg}")
#                     raise OrderException(error_msg)
                
#                 order_id = self._rate_limited_api_call(self.kite.place_order, **kw)
#                 ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
#                 ot_logger.debug(f"PLACE_ORDER ({self.username}): Order ID type: {type(order_id)}, value: {order_id}")
#                 return order_id
            
#             except OrderException as e:
#                 # Check for fatal funding errors. If found, re-raise OrderException.
#                 if "insufficient funds" in str(e).lower() or "margin" in str(e).lower():
#                     ot_logger.error(f"PLACE_ORDER ({self.username}): Insufficient funds - failing fast without retry: {e}")
#                     self._validate_live_margins(kw.get('tradingsymbol'), kw.get('quantity'))
                
#                 # For all OrderExceptions, re-raise. Since the decorator now allows retry, 
#                 # tenacity will handle transient OrderExceptions correctly.
#                 ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
#                 raise

#             except Exception as e:
#                 # Catch other potential non-Order/Token exceptions (like GeneralException) and retry
#                 ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
#                 raise

#         result = place_with_limit(**kwargs)
#         ot_logger.debug(f"RATE_LIMITED_PLACE_ORDER ({self.username}): Final result: {result}")
#         return result

#     def _validate_live_margins(self, symbol, quantity):
#         try:
#             margins = self._rate_limited_api_call(self.kite.margins, segment='equity')
#             ot_logger.debug(f"MARGIN_CHECK ({self.username}): Full margins response: {margins}")
#             available_margin = margins.get('equity', {}).get('available', {}).get('live_balance', 0) or 0
#             ot_logger.debug(f"MARGIN_CHECK ({self.username}): Extracted available_margin: {available_margin}")
            
#             # Log if response is empty or missing keys
#             if not margins or 'equity' not in margins or 'available' not in margins.get('equity', {}):
#                 ot_logger.warning(f"MARGIN_CHECK ({self.username}): Invalid margins response: {margins}")
#                 send_telegram_message(f"🚨 Invalid margins response for {self.username}: {margins}")
            
#             # Get LTP for order params
#             ltp_data = self._get_redis_json('live_nfo_ohlc_data').get(symbol, {})
#             ltp = ltp_data.get('ltp', 0)
#             ot_logger.debug(f"MARGIN_CHECK ({self.username}): LTP for {symbol}: {ltp}")
#             if ltp <= 0:
#                 raise ValueError(f"No valid LTP for {symbol}")

#             # Calculate exact required margin using kite.order_margins
#             order_params = [{
#                 'exchange': self.kite.EXCHANGE_NFO,
#                 'tradingsymbol': symbol,
#                 'transaction_type': self.kite.TRANSACTION_TYPE_BUY,
#                 'variety': self.kite.VARIETY_REGULAR,
#                 'product': self.kite.PRODUCT_MIS,
#                 'order_type': self.kite.ORDER_TYPE_LIMIT,
#                 'quantity': quantity,
#                 'price': ltp
#             }]
#             margin_req = self._rate_limited_api_call(self.kite.order_margins, order_params)[0].get('total', 0)
#             ot_logger.debug(f"MARGIN_CHECK ({self.username}): Required margin for {symbol}: {margin_req}")

#             if available_margin < margin_req:
#                 error_msg = f"Insufficient live margin for {symbol}: Required ~{margin_req:.2f}, Available {available_margin:.2f}"
#                 ot_logger.error(f"MARGIN_VALIDATION ({self.username}): {error_msg}")
#                 send_telegram_message(f"🚨 {error_msg} for {self.username}")
#                 raise OrderException(error_msg)
#             ot_logger.info(f"MARGIN_VALIDATION ({self.username}): Passed for {symbol} (Req: {margin_req:.2f}, Avail: {available_margin:.2f})")
#         except Exception as e:
#             ot_logger.error(f"MARGIN_VALIDATION ({self.username}): Failed to fetch margins: {e}", exc_info=True)
#             raise OrderException(f"Margin check failed: {e}")

#     def _load_nfo_instruments_from_cache(self):
#         """ Loads pre-cached NFO instruments from Redis and builds a lookup map. """
#         ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
#         try:
#             cache_key = 'nfo_instrument_cache'
#             ot_logger.debug(f"NFO_LOAD ({self.username}): Fetching from Redis key: {cache_key}")
#             nfo_cache_raw = redis_client.get(cache_key)
#             ot_logger.debug(f"NFO_LOAD ({self.username}): Raw cache data type: {type(nfo_cache_raw)}, value: {nfo_cache_raw}")
#             if nfo_cache_raw:
#                 if isinstance(nfo_cache_raw, bytes): 
#                     nfo_cache_raw = nfo_cache_raw.decode('utf-8')
#                     ot_logger.debug(f"NFO_LOAD ({self.username}): Decoded bytes to string")
#                 self.nfo_instruments = json.loads(nfo_cache_raw)
#                 ot_logger.debug(f"NFO_LOAD ({self.username}): Loaded nfo_instruments keys: {list(self.nfo_instruments.keys())}")
#                 self.nfo_lookup_map = {}
#                 ot_logger.debug(f"NFO_LOAD ({self.username}): Initial nfo_lookup_map: {self.nfo_lookup_map}")
#                 for underlying, contracts in self.nfo_instruments.items():
#                     ot_logger.debug(f"NFO_LOAD ({self.username}): Processing underlying: {underlying}, contracts count: {len(contracts)}")
#                     for inst in contracts:
#                         tradingsymbol = inst.get('tradingsymbol')
#                         ot_logger.debug(f"NFO_LOAD ({self.username}): Processing inst tradingsymbol: {tradingsymbol}")
#                         if tradingsymbol:
#                             token = inst.get('instrument_token') or inst.get('token')
#                             ot_logger.debug(f"NFO_LOAD ({self.username}): Token for {tradingsymbol}: {token}")
#                             if token:
#                                 self.nfo_lookup_map[tradingsymbol] = inst
#                                 ot_logger.debug(f"NFO_LOAD ({self.username}): Added to lookup_map: {tradingsymbol} -> {inst['name']}")
#                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
#                 ot_logger.debug(f"NFO_LOAD ({self.username}): Final nfo_lookup_map size: {len(self.nfo_lookup_map)}")
#                 return True
#             else:
#                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
#                 return False
#         except (redis.RedisError, json.JSONDecodeError) as e:
#             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
#             return False

#     def _subscribe_open_trade_token(self, symbol):
#         """ Publishes the instrument token of a newly opened trade to the FnoTickerManager via Redis Pub/Sub. """
#         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Input symbol: {symbol}")
#         inst = self.nfo_lookup_map.get(symbol)
#         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Found inst for {symbol}: {inst}")
#         token = safe_int(inst.get('instrument_token') or inst.get('token')) if inst else None
#         ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Extracted token: {token}")
#         if token:
#             try:
#                 pub_data = json.dumps([token])
#                 ot_logger.debug(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Publishing data: {pub_data} to channel: {self.websocket_pubsub_channel}")
#                 redis_client.publish(self.websocket_pubsub_channel, pub_data)
#                 ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
#             except Exception as e:
#                 ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
#         else:
#             ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}.")

#     def _listen_for_order_updates(self):
#         """ Dedicated thread for real-time order status updates from Pub/Sub. """
#         ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Starting listener thread for channel: {self.order_update_channel}")
#         try:
#             self.redis_pubsub.subscribe(self.order_update_channel)
#             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Subscribed to channel")
#             for message in self.redis_pubsub.listen():
#                 ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Received message type: {message.get('type')}, data: {message.get('data')}")
#                 if message['type'] == 'message':
#                     order_data = json.loads(message['data'])
#                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Parsed order_data: {order_data}")
#                     order_id = order_data.get('order_id')
#                     order_status = order_data.get('status')
#                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

#                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
#                     ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Found trade_to_reconcile: {trade_to_reconcile.id if trade_to_reconcile else None}")
                    
#                     if trade_to_reconcile:
#                         if order_status == 'COMPLETE':
#                             current_status = trade_to_reconcile.status
#                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Trade status: {current_status}")
#                             if current_status == 'PENDING_ENTRY':
#                                 self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
#                             elif current_status == 'PENDING_EXIT':
#                                 self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

#                         elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
#                             # Trigger chase logic for stuck limit orders
#                             current_status = trade_to_reconcile.status
#                             ot_logger.debug(f"LISTEN_ORDER_UPDATES ({self.username}): Handling non-complete status {order_status} for trade status {current_status}")
#                             if current_status == 'PENDING_ENTRY':
#                                 self._chase_stuck_entry(trade_to_reconcile, order_data)
#                             elif current_status == 'PENDING_EXIT':
#                                 self._chase_stuck_exit(trade_to_reconcile)

#         except Exception as e:
#             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

#     def _acquire_symbol_lock(self, symbol, lock_type):
#         """ Acquires a Redis-based distributed lock. """
#         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Attempting to acquire lock for symbol: {symbol}, type: {lock_type}")
#         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
#         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Lock key: {lock_key}")
#         result = redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)
#         ot_logger.debug(f"ACQUIRE_LOCK ({self.username}): Set result: {result}")
#         return result

#     def _release_symbol_lock(self, symbol, lock_type):
#         """ Releases the Redis lock. """
#         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Releasing lock for symbol: {symbol}, type: {lock_type}")
#         lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
#         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Lock key: {lock_key}")
#         deleted_count = redis_client.delete(lock_key)
#         ot_logger.debug(f"RELEASE_LOCK ({self.username}): Deleted count: {deleted_count}")

#     @transaction.atomic
#     def _chase_stuck_entry(self, trade, order_data):
#         """ Handles stuck entry by placing a new Padded Limit Order if initial (Best Ask + 0.10) fails. """
#         ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Input trade ID: {trade.id}, order_data: {order_data}")
#         if not self._acquire_symbol_lock(trade.id, 'entry'):
#             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Could not acquire lock for trade {trade.id}. Skipping.")
#             return

#         try:
#             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Fetching trade from DB with select_for_update")
#             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
#             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Current trade status: {trade.status}")

#             if trade.status != 'PENDING_ENTRY':
#                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Trade status changed to {trade.status}, returning")
#                 return
            
#             # Increment chase count on failure
#             trade.entry_chase_count = (trade.entry_chase_count or 0) + 1
#             trade.save(update_fields=['entry_chase_count'])
#             chase_count = trade.entry_chase_count
#             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Incremented entry_chase_count to {chase_count}")

#             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
#                 self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Entry failed after max chases ({chase_count}).")
#                 ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed after max chases. Rolled back.")
#                 return
            
#             ot_logger.warning(f"CHASE_ENTRY ({self.username}): Entry for {trade.symbol} failed. Initiating Padded Limit chase attempt {chase_count}.")

#             # 1. Cancel previous order ONLY if order_id exists
#             if trade.entry_order_id:
#                 ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Attempting to cancel previous order ID: {trade.entry_order_id}")
#                 try:
#                     self._rate_limited_api_call(self.kite.cancel_order, order_id=trade.entry_order_id, variety=self.kite.VARIETY_REGULAR)
#                     ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Cancelled previous order successfully")
#                 except Exception as cancel_e:
#                     ot_logger.warning(f"CHASE_STUCK_ENTRY ({self.username}): Failed to cancel previous order: {cancel_e}")
#             else:
#                 ot_logger.warning(f"CHASE_STUCK_ENTRY ({self.username}): No entry_order_id to cancel. Skipping.")

#             # 2. Validate live margins before new placement
#             self._validate_live_margins(trade.symbol, trade.quantity)

#             # 3. Calculate new Padded Limit Price (aggressive 5% pad)
#             limit_price = self._get_padded_entry_price(trade.symbol)
#             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Calculated padded entry price: {limit_price}")
            
#             # 4. Place new Padded Limit Order
#             new_order_id = self._rate_limited_place_order(
#                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                 tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
#                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
#             )
#             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Placed new order ID: {new_order_id}")

#             # 5. Update DB with new order ID
#             trade.entry_order_id = new_order_id
#             trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
#             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Updated DB with new order ID and chase count")

#             ot_logger.info(f"CHASE_ENTRY ({self.username}): New Padded Limit Entry placed. Attempt: {trade.entry_chase_count}")

#         except Exception as e:
#             ot_logger.error(f"CHASE_ENTRY ({self.username}): Error during entry chase: {e}", exc_info=True)
#             self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason=f"Chase order placement failed.")
#         finally:
#             self._release_symbol_lock(trade.id, 'entry')
#             ot_logger.debug(f"CHASE_STUCK_ENTRY ({self.username}): Released entry lock for trade {trade.id}")

#     @transaction.atomic
#     def _chase_stuck_exit(self, trade):
#         """
#         *** LIMIT ORDER ONLY CHASE WITH 5-RETRY AND 5S PAUSE ***
#         Chases a stuck exit order by cancelling the original and placing a new Padded Limit Order.
#         If max chases (5) are reached, it pauses for 5s and resets the count for a full retry cycle.
#         """
#         ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Input trade ID: {trade.id}")
#         if not self._acquire_symbol_lock(trade.id, 'exit'):
#             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping chase.")
#             return

#         try:
#             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Fetching trade from DB with select_for_update")
#             trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
#             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current trade status: {trade.status}")

#             if trade.status != 'PENDING_EXIT':
#                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Trade status changed to {trade.status}, returning")
#                 return

#             chase_count = trade.exit_chase_count or 0
#             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Current exit_chase_count: {chase_count}")

#             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
#                 ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({self.MAX_EXIT_CHASE_ATTEMPTS}) reached for {trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
#                 time.sleep(MAX_CHASE_PAUSE_SECONDS)
#                 chase_count = 0
#                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Reset chase_count to 0 after pause")
            
#             ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

#             # 1. Cancel the previous failed order ONLY if order_id exists
#             if trade.exit_order_id:
#                 ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Attempting to cancel previous order ID: {trade.exit_order_id}")
#                 try:
#                     self._rate_limited_api_call(self.kite.cancel_order, order_id=trade.exit_order_id, variety=self.kite.VARIETY_REGULAR)
#                     ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Cancelled previous order successfully")
#                 except Exception as cancel_e:
#                     ot_logger.warning(f"CHASE_STUCK_EXIT ({self.username}): Failed to cancel previous order: {cancel_e}")
#             else:
#                 ot_logger.warning(f"CHASE_STUCK_EXIT ({self.username}): No exit_order_id to cancel. Skipping.")

#             # 2. For exits, margin is usually available (selling), but validate anyway
#             self._validate_live_margins(trade.symbol, trade.quantity)

#             # 3. Place new Padded Limit Order (aggressive padding for exit fill)
#             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
#             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
#             # Always treat a chase as an urgent/loss-cut scenario for maximum aggression.
#             exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=False)
#             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Calculated aggressive exit price: {exit_price}")
            
#             new_order_id = self._rate_limited_place_order(
#                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
#             )
#             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Placed new order ID: {new_order_id}")

#             # 4. Update DB with new order ID and increment chase count
#             trade.exit_order_id = new_order_id
#             trade.exit_chase_count = chase_count + 1
#             trade.save(update_fields=['exit_order_id', 'exit_chase_count'])
#             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Updated DB with new order ID and chase count: {trade.exit_chase_count}")

#             ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {trade.exit_chase_count}")
            
#         except Exception as e:
#             ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
#         finally:
#             self._release_symbol_lock(trade.id, 'exit')
#             ot_logger.debug(f"CHASE_STUCK_EXIT ({self.username}): Released exit lock for trade {trade.id}")

#     @transaction.atomic
#     def _fallback_poll_exit(self, trade_id):
#         """ Fallbacks polling thread for exit orders (Limit Order Chase only). """
#         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Starting poll for trade ID: {trade_id}, max iterations: 5")
#         for iteration in range(5):
#             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Iteration {iteration + 1}")
#             time.sleep(2 + iteration * 0.5)
#             try:
#                 # Fetch trade with lock inside the transaction
#                 trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Fetched trade status: {trade.status}")
                
#                 if trade.status != 'PENDING_EXIT':
#                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Status changed to {trade.status}, returning")
#                     return
#                 order_id = trade.exit_order_id
#                 ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order ID: {order_id}")
#                 if not order_id:
#                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): No order ID, returning")
#                     return
                
#                 # Check broker status
#                 order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
#                 last_order = order_history[-1] if order_history else None
                
#                 if last_order:
#                     status = last_order.get('status')
#                     ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Order status: {status}")
                    
#                     if status == 'COMPLETE':
#                         # Use on_commit to reconcile only after the current transaction completes successfully
#                         transaction.on_commit(lambda: self._reconcile_exit_from_event(trade_id, last_order))
#                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Reconciled COMPLETE exit via transaction commit hook")
#                         return
#                     elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
#                         # The chase function is designed to handle concurrency and will cancel the old order
#                         self._chase_stuck_exit(trade)
#                         ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Triggered chase for status {status}")
#                         return
#             except Exception as e:
#                 ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")
        
#         # Final check if max iterations reached and still PENDING_EXIT
#         try:
#             # We must use the unlocked version here since this code executes outside the loop's implicit transaction
#             trade = AlgoTrade.objects.get(id=trade_id)
#             ot_logger.debug(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check - trade status: {trade.status}")
#             if trade.status == 'PENDING_EXIT':
#                 ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
#                 # We chase using the unlocked object, _chase_stuck_exit handles the atomic lock inside its function
#                 self._chase_stuck_exit(trade)
#         except Exception as e:
#             ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

#     @transaction.atomic
#     def _reconcile_entry_from_event(self, trade_id, order_data):
#         """ Reconciles entry on COMPLETE, updates status/watermarks, and resets chase count. """
#         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
#         if not self._acquire_symbol_lock(trade_id, 'entry'):
#             ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
#             return
#         trade = None
#         try:
#             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
#             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
#             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_ENTRY':
#                 filled_quantity = order_data.get('filled_quantity', 0)
#                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Filled quantity: {filled_quantity}")
#                 if filled_quantity > 0:
#                     trade.status = 'OPEN'
#                     trade.entry_price = order_data['average_price']
#                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Set entry_price: {trade.entry_price}")
#                     trade.quantity = filled_quantity
#                     trade.high_water_mark = trade.entry_price
#                     trade.low_water_mark = trade.entry_price
#                     trade.entry_chase_count = 0 # Reset on successful fill
#                     trade.save()
#                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Saved trade updates, status: OPEN")
#                     self.open_trades_cache[trade.id] = trade
#                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added to open_trades_cache, size now: {len(self.open_trades_cache)}")
#                     redis_client.sadd(self.monitored_symbols_key, trade.symbol)
#                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Added symbol to monitored: {trade.symbol}")
#                     self._subscribe_open_trade_token(trade.symbol)
#                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#                     ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Fetched live_nfo_ohlc_data keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}")
#                     if live_nfo_ohlc_data:
#                         ltp_data = live_nfo_ohlc_data.get(trade.symbol)
#                         ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
#                         if ltp_data and ltp_data.get('ltp', 0) > 0:
#                             self.check_exit_conditions(trade, ltp_data)
#                             ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Checked exit conditions with LTP: {ltp_data.get('ltp')}")
#         except AlgoTrade.DoesNotExist:
#             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found.")
#         except Exception as e:
#             ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
#         finally:
#             if trade:
#                 self._release_symbol_lock(trade.id, 'entry')
#                 ot_logger.debug(f"RECONCILE_ENTRY_FROM_EVENT ({self.username}): Released entry lock for {trade.id}")

#     @transaction.atomic
#     def _reconcile_exit_from_event(self, trade_id, order_data):
#         """ Reconciles exit on COMPLETE, calculates P&L, removes from cache, and resets chase count. """
#         ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Input trade_id: {trade_id}, order_data: {order_data}")
#         if not self._acquire_symbol_lock(trade_id, 'exit'):
#             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
#             return
#         trade = None
#         try:
#             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Fetching trade from DB with select_for_update")
#             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#             ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Current trade status: {trade.status}")
#             if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_EXIT':
#                 trade.status = 'CLOSED'
#                 trade.exit_price = order_data['average_price']
#                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Set exit_price: {trade.exit_price}")
#                 trade.exit_time = timezone.now()
#                 pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
#                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Calculated PNL: {pnl}")
#                 trade.pnl = pnl
#                 trade.exit_chase_count = 0 # Reset on successful fill
#                 trade.save()
#                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Saved trade updates, status: CLOSED, PNL: {pnl}")
#                 redis_client.incrbyfloat(self.daily_pnl_key, pnl)
#                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Incremented daily PNL key by {pnl}")
#                 self.open_trades_cache.pop(trade.id, None)
#                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from open_trades_cache, size now: {len(self.open_trades_cache)}")
#                 redis_client.srem(self.monitored_symbols_key, trade.symbol)
#                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed symbol from monitored: {trade.symbol}")
#                 redis_client.srem(self.exiting_trades_key, trade.id)
#                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Removed from exiting_trades_key")
#                 ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol}.")

#             elif order_data.get('status') in ['REJECTED', 'CANCELLED'] and trade.status == 'PENDING_EXIT':
#                 ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
#                 self._chase_stuck_exit(trade)
#         except AlgoTrade.DoesNotExist:
#             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
#         except Exception as e:
#             ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
#         finally:
#             if trade:
#                 self._release_symbol_lock(trade.id, 'exit')
#                 ot_logger.debug(f"RECONCILE_EXIT_FROM_EVENT ({self.username}): Released exit lock for {trade.id}")

#     def _handle_failed_placement(self, trade, option_type, reason=""):
#         """ Rolls back a failed trade placement. """
#         ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Input trade ID: {trade.id if trade else None}, option_type: {option_type}, reason: {reason}")
#         ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
#         try:
#             if trade and trade.id:
#                 trade.status = 'FAILED'
#                 trade.save()
#                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Updated trade status to FAILED in DB")
#             self._update_account_trade_count(option_type, -1)
#             ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Decremented trade count for {option_type}")
            
#             # --- Blacklist symbol immediately on any failure ---
#             if trade and trade.symbol:
#                 import re
#                 match = re.match(r'([A-Z]+)', trade.symbol)
#                 underlying_symbol = match.group(1) if match else trade.symbol
#                 redis_client.sadd(self.traded_symbols_key, underlying_symbol)
#                 ot_logger.debug(f"HANDLE_FAILED_PLACEMENT ({self.username}): Blacklisted underlying symbol {underlying_symbol} for the day.")
#             # --- END Blacklist ---

#         except Exception as e:
#             ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

#     def auto_square_off(self):
#         """ Squares off all open positions using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
#         ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions with Limit Orders.")
#         open_trades_list = list(self.open_trades_cache.values())
#         ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Open trades count: {len(open_trades_list)}")
#         for trade in open_trades_list:
#             ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
#             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
#                 ot_logger.debug(f"AUTO_SQUARE_OFF ({self.username}): Triggering exit for trade {trade.id}")
#                 self.exit_trade(trade, "Auto Square-Off - LIMIT ONLY")

#     def check_for_expiry_day_exit(self, live_ohlc_data):
#         """ Checks for expiry day and auto-squares off using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
#         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}")
#         today = datetime.now(IST).date()
#         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Today date: {today}")
#         open_trades_list = list(self.open_trades_cache.values())
#         ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Open trades count: {len(open_trades_list)}")
#         for trade in open_trades_list:
#             ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}")
#             if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
#                 contract_details = self.nfo_lookup_map.get(trade.symbol)
#                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Contract details for {trade.symbol}: {contract_details}")
#                 if not contract_details:
#                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No contract details, continue")
#                     continue

#                 expiry_date_str = contract_details.get('expiry')
#                 ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Expiry date str: {expiry_date_str}")
#                 if not expiry_date_str:
#                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): No expiry str, continue")
#                     continue

#                 try:
#                     expiry_date = datetime.fromisoformat(expiry_date_str).date()
#                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): Parsed expiry date: {expiry_date}")
#                 except ValueError:
#                     ot_logger.debug(f"CHECK_EXPIRY_EXIT ({self.username}): ValueError parsing expiry, continue")
#                     continue
                
#                 if expiry_date == today:
#                     ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off with Limit Order.")
#                     self.exit_trade(trade, "Expiry Day Square-Off - LIMIT ONLY")

#     def run(self):
#         """ Main trading loop. """
#         ot_logger.debug(f"RUN ({self.username}): Starting run loop, is_running: {self.is_running}")
#         if not self.is_running:
#             ot_logger.error(f"RUN_LOOP ({self.username}): Halting thread start due to initialization failure.")
#             return

#         order_listener_thread = threading.Thread(target=self._listen_for_order_updates, daemon=True)
#         order_listener_thread.start()
#         ot_logger.debug(f"RUN ({self.username}): Started order listener thread")

#         ot_logger.info(f"RUN_LOOP ({self.username}): Thread started. Entering main loop.")
#         while self.is_running:
#             try:
#                 self.refresh_settings_periodically()
#                 if not self.account.is_option_trading_active:
#                     ot_logger.debug(f"RUN ({self.username}): Trading not active, sleep 60s")
#                     time.sleep(60); continue

#                 # Check daily order limit before any activity
#                 if self._get_daily_order_count() > DAILY_ORDER_LIMIT:
#                     ot_logger.warning(f"RUN ({self.username}): Daily order limit exceeded. Sleeping 60s.")
#                     time.sleep(60)
#                     continue

#                 now_ist = datetime.now(IST)
#                 ot_logger.debug(f"RUN ({self.username}): Current IST time: {now_ist}")
#                 is_trading_day = now_ist.weekday() < 5
#                 ot_logger.debug(f"RUN ({self.username}): Is trading day: {is_trading_day}")
                
#                 if is_trading_day:
#                     current_time = now_ist.time()
#                     ot_logger.debug(f"RUN ({self.username}): Current time: {current_time}")
#                     if current_time >= AUTO_SQUARE_OFF_TIME:
#                         ot_logger.debug(f"RUN ({self.username}): Time >= square off {AUTO_SQUARE_OFF_TIME}, triggering auto square off")
#                         self.auto_square_off()

#                     live_ohlc_data = self._get_redis_json('live_ohlc_data')
#                     live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#                     circuit_limits = self._get_redis_json('circuit_limits', {})
#                     ot_logger.debug(f"RUN ({self.username}): Fetched live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, nfo keys: {list(live_nfo_ohlc_data.keys()) if live_nfo_ohlc_data else []}, circuit keys: {list(circuit_limits.keys())}")
#                     if live_ohlc_data and live_nfo_ohlc_data:
#                         self.check_for_expiry_day_exit(live_ohlc_data)
#                         self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
#                     start_time = self.account.option_trading_start_time
#                     end_time = self.account.option_trading_end_time
#                     ot_logger.debug(f"RUN ({self.username}): Trading window: {start_time} to {end_time}")
#                     if current_time >= start_time and current_time <= end_time:
#                         ot_logger.debug(f"RUN ({self.username}): Within trading window, scanning for signals")
#                         if live_ohlc_data:
#                             self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

#                 loop_interval = getattr(settings, 'OPTION_LOOP_INTERVAL', 1.0)
#                 ot_logger.debug(f"RUN ({self.username}): Sleeping for {loop_interval}s")
#                 time.sleep(loop_interval)

#             except TokenException as e:
#                 ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
#                 self.is_running = False
#             except Exception as e:
#                 # Catch the tenacity RetryError and stop the thread gracefully
#                 if "RetryError" in str(e):
#                     ot_logger.error(f"RUN_LOOP ({self.username}): CRITICAL RETRY ERROR. Stopping thread to prevent resource overuse. Error: {e}")
#                     self.is_running = False
#                 else:
#                     ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
#                     time.sleep(5)
                
#         ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

#     def refresh_settings_periodically(self):
#         """ Refreshes account settings from DB every 60 seconds. """
#         current_time = time.time()
#         time_since_refresh = current_time - self.last_settings_refresh
#         ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Time since last refresh: {time_since_refresh}s")
#         if time_since_refresh > 60:
#             self.account.refresh_from_db()
#             ot_logger.debug(f"REFRESH_SETTINGS ({self.username}): Refreshed account from DB, new wallet: {self.account.option_wallet}")
#             self.last_settings_refresh = current_time

#     def _sync_option_trade_and_pnl_from_db(self):
#         """ Syncs daily trade counts and realized P&L from DB to Redis on startup or day change. """
#         ot_logger.info(f"SYNC ({self.username}): Syncing daily counts and P&L from DB to Redis.")
#         today = datetime.now(IST).date()
#         ot_logger.debug(f"SYNC ({self.username}): Today: {today}")
#         self.account.refresh_from_db()
#         ot_logger.debug(f"SYNC ({self.username}): Refreshed account, last_trade_date: {self.account.option_last_trade_date}")

#         if self.account.option_last_trade_date != today:
#             ot_logger.info(f"SYNC ({self.username}): New trading day detected. Resetting daily counters.")
#             self.account.option_last_trade_date = today
#             self.account.option_call_trades_today = 0
#             self.account.option_put_trades_today = 0
#             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
#             ot_logger.debug(f"SYNC ({self.username}): Saved DB updates for new day")
#             # FIXED: Add monitored_symbols_key to keys_to_delete for daily reset
#             keys_to_delete = [self.limit_reached_key, self.squared_off_key, self.traded_symbols_key, self.exiting_trades_key, self.monitored_symbols_key]
#             redis_client.delete(*keys_to_delete)
#             ot_logger.debug(f"SYNC ({self.username}): Deleted Redis keys: {keys_to_delete}")
#             redis_client.set(self.daily_pnl_key, 0, ex=86400)
#             ot_logger.debug(f"SYNC ({self.username}): Set daily_pnl_key to 0")
#         else:
#             today_start = IST.localize(datetime.combine(today, dt_time.min))
#             ot_logger.debug(f"SYNC ({self.username}): Today start: {today_start}")
            
#             # Count CLOSED trades to get realized PNL
#             closed_trades = AlgoTrade.objects.filter(
#                 account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
#             )
#             closed_pnl = sum(t.pnl for t in closed_trades if t.pnl is not None)
#             ot_logger.debug(f"SYNC ({self.username}): Queried closed trades count: {closed_trades.count()}, total PNL: {closed_pnl}")
#             redis_client.set(self.daily_pnl_key, closed_pnl, ex=86400)
#             ot_logger.info(f"SYNC ({self.username}): Synced realized P&L: {closed_pnl:.2f}")

#         # Ensure trade counts accurately reflect all PENDING/OPEN trades + CLOSED trades
#         today_start_dt = IST.localize(datetime.combine(today, dt_time.min))
#         all_day_trades = AlgoTrade.objects.filter(account=self.account, trade_type='OPTION', entry_time__gte=today_start_dt)
        
#         call_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='CE').count()
#         put_trades_today = all_day_trades.filter(status__in=['PENDING_ENTRY', 'PENDING_EXIT', 'OPEN', 'CLOSED'], transaction_type='BUY', symbol__endswith='PE').count()

#         pipe = redis_client.pipeline()
#         today_str = today.isoformat()
        
#         # Override Redis counter with accurate DB count
#         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:CE", call_trades_today)
#         pipe.set(f"option_trade_count:{self.account.id}:{today_str}:PE", put_trades_today)
        
#         # Also update the Account DB fields to reflect the calculated count
#         self.account.option_call_trades_today = call_trades_today
#         self.account.option_put_trades_today = put_trades_today
#         self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
        
#         ot_logger.info(f"SYNC ({self.username}): FINAL SYNC - CE Trades: {call_trades_today}, PE Trades: {put_trades_today}")
        
#         pipe.setnx(self.wallet_key, self.account.option_wallet)
#         pipe.expire(self.wallet_key, 86400)
#         pipe.execute()
#         ot_logger.debug(f"SYNC ({self.username}): Executed pipeline for trade counts and wallet")

#     def load_open_trades(self):
#         """ Loads all open/pending trades from DB into the in-memory cache on startup. """
#         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Querying DB for open/pending trades")
#         # Only load trades that are still logically active
#         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
#         ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Queried trades count: {open_trades.count()}")
#         self.open_trades_cache = {}
#         for trade in open_trades:
#             ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Processing trade ID: {trade.id}, status: {trade.status}, symbol: {trade.symbol}")
#             if trade.status == 'OPEN' and not trade.high_water_mark:
#                 trade.high_water_mark = trade.entry_price
#                 ot_logger.debug(f"LOAD_OPEN_TRADES ({self.username}): Set high_water_mark to entry_price: {trade.high_water_mark}")
#             self.open_trades_cache[trade.id] = trade
            
#             # Also add to monitored and exiting sets based on status
#             if trade.status == 'OPEN':
#                 redis_client.sadd(self.monitored_symbols_key, trade.symbol)
#                 self._subscribe_open_trade_token(trade.symbol)
#             elif trade.status == 'PENDING_EXIT':
#                 redis_client.sadd(self.exiting_trades_key, trade.id)

#         ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

#     def _find_best_option_contract(self, stock_data, option_type):
#         """ Selects the best option contract (CE/PE) for the underlying. """
#         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Input stock_data: {stock_data}, option_type: {option_type}")
#         underlying_symbol = stock_data['symbol']
#         ltp = stock_data['ltp']
#         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Underlying: {underlying_symbol}, LTP: {ltp}")
#         contracts = self.nfo_instruments.get(underlying_symbol, [])
#         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Available contracts for underlying: {len(contracts)}")
#         contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
#         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Filtered contracts (type={option_type}): {len(contracts)}")
#         if not contracts:
#             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No contracts found, returning None")
#             return None, None

#         today = datetime.now(IST).date()
#         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Today: {today}")
#         all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))
#         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): All unique expiries: {all_expiries}")

#         selected_expiry = None
#         for expiry in all_expiries:
#             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Checking expiry: {expiry}")
#             if expiry >= today:
#                 contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
#                 ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts at expiry: {len(contracts_at_expiry)}")
#                 if contracts_at_expiry:
#                     days_to_expiry = (expiry - today).days
#                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Days to expiry: {days_to_expiry}")
#                     if expiry == today and days_to_expiry <= DAYS_FOR_EXPIRY_ROLLOVER:
#                         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Skipping due to rollover days")
#                         continue
#                     selected_expiry = expiry
#                     ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected expiry: {selected_expiry}")
#                     break
        
#         if not selected_expiry:
#             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No valid expiry selected, returning None")
#             return None, None
        
#         selected_expiry_str = selected_expiry.isoformat()
#         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
#         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Contracts for selected expiry: {len(contracts_for_expiry)}")
        
#         strike_step = get_strike_step(ltp)
#         strike_pct = self.account.option_strike_percentage / 100.0
#         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
#         target_strike = round(target_price / strike_step) * strike_step
#         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Strike step: {strike_step}, pct: {strike_pct}, target_price: {target_price}, target_strike: {target_strike}")
        
#         best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
#         ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Best match strike diff: {abs(best_match.get('strike', float('inf')) - target_strike) if best_match else 'None'}")
#         if best_match:
#             lot_size = best_match.get('lot_size') or 1
#             tradingsymbol = best_match.get('tradingsymbol')
#             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): Selected tradingsymbol: {tradingsymbol}, lot_size: {lot_size}")
#             return tradingsymbol, int(lot_size)
#         else:
#             ot_logger.debug(f"FIND_BEST_CONTRACT ({self.username}): No best match, returning None")
#             return None, None

#     def _get_initial_entry_price(self, option_symbol):
#         """
#         Calculates the initial limit price for entry using **Best Ask Price**
#         from market depth + a small buffer (INITIAL_ENTRY_BUFFER, 0.10) to ensure the
#         LIMIT order is immediately aggressive enough to execute at the best available price.
#         """
#         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
        
#         live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        
#         # 1. Get Best Ask Price from Depth (Sell side)
#         market_depth = live_nfo_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
#         ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")
#         best_ask_price = market_depth[0]['price'] if market_depth and market_depth[0].get('price') else 0

#         if best_ask_price <= 0:
#             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Best Ask Price is zero/missing. Attempting LTP fallback.")
            
#             # 2. Fallback to LTP if Best Ask is unavailable
#             ltp = get_option_ltp(
#                 self.account,
#                 option_symbol,
#                 self.nfo_lookup_map,
#                 live_nfo_ohlc_data
#             )
#             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): LTP fallback price: {ltp}")

#             if ltp <= 0:
#                 error_msg = f"Cannot determine initial entry price for {option_symbol}. Best Ask, LTP, and depth are zero/missing."
#                 ot_logger.error(f"GET_INITIAL_ENTRY_PRICE ({self.username}): {error_msg}")
#                 raise ValueError(error_msg)
            
#             # If LTP is the only available price, use LTP + buffer
#             price = ltp + INITIAL_ENTRY_BUFFER
#             ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Using LTP + buffer: {price} as aggressive entry (Best Ask unavailable).")
#         else:
#             # 3. Use Best Ask Price + buffer for an immediate fill
#             # Setting limit price higher than the best ask ensures immediate fill at the best ask price.
#             price = best_ask_price + INITIAL_ENTRY_BUFFER
#             ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Price = Best Ask ({best_ask_price}) + buffer ({INITIAL_ENTRY_BUFFER}) = {price}")
            
#         limit_price = round_to_tick(price)
#         ot_logger.info(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Final entry Limit Price calculated: {limit_price}")
#         return limit_price

#     def _get_padded_entry_price(self, option_symbol):
#         """
#         Calculates padded limit price for entry chases (Best Ask + aggressive padding).
#         The padding is aggressive (5%) to maximize fill chance on subsequent attempts.
#         """
#         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
#         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
#         ot_logger.debug(f"GET_PADDED_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")

#         if not market_depth or not market_depth[0].get('price'):
#             error_msg = f"Illiquid contract on entry chase: {option_symbol} - no Best Ask. Falling back to LTP for aggressive padding."
#             ot_logger.error(f"GET_PADDED_ENTRY_PRICE ({self.username}): {error_msg}")
            
#             # Fallback to LTP if Best Ask is unavailable (e.g., market depth vanished)
#             ltp = live_ohlc_data.get(option_symbol, {}).get('ltp', 0)
#             if ltp > 0:
#                 best_ask_price = ltp # Use LTP as a base for aggressive calculation
#                 ot_logger.warning(f"GET_PADDED_ENTRY_PRICE ({self.username}): Using LTP {ltp} as base for 5% padding.")
#             else:
#                 raise ValueError("Cannot determine entry chase price. No Best Ask or LTP available.")
#         else:
#             best_ask_price = market_depth[0]['price']
        
#         # Aggressive padding (5%)
#         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
#         limit_price = round_to_tick(padded_price)
        
#         ot_logger.info(f"GET_PADDED_ENTRY_PRICE ({self.username}): Chase entry Limit Price calculated: {limit_price} (Base Price: {best_ask_price})")
#         return limit_price

#     def _calculate_order_details(self, option_symbol, lot_size):
#         """ Calculates required capital based on market price. """
#         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Input option_symbol: {option_symbol}, lot_size: {lot_size}")
#         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#         market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
#         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Market depth sell: {market_depth}")

#         if market_depth and market_depth[0].get('price'):
#             best_price = market_depth[0]['price']
#             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Best price from depth: {best_price}")
#         else:
#             # Pass correct arguments for API fallback
#             ltp = get_option_ltp(
#                 self.account,
#                 option_symbol,
#                 self.nfo_lookup_map,
#                 live_ohlc_data
#             )
#             ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): LTP from get_option_ltp: {ltp}")
#             if ltp <= 0:
#                 error_msg = f"Illiquid contract (no depth or LTP): {option_symbol}"
#                 ot_logger.error(f"CALCULATE_ORDER_DETAILS ({self.username}): {error_msg}")
#                 raise ValueError(error_msg)
#             best_price = ltp
        
#         required_capital = best_price * lot_size * self.account.option_lots
#         ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Required capital: {best_price} * {lot_size} * {self.account.option_lots} = {required_capital}")
#         return best_price, required_capital

#     def _has_sufficient_capital(self, required_capital, symbol):
#         """ Checks if available wallet balance meets required capital. """
#         ot_logger.debug(f"HAS_SUFFICIENT_CAPITAL ({self.username}): Input required_capital: {required_capital}, symbol: {symbol}")
#         # Now calls _validate_live_margins for accurate check
#         try:
#             # We must use a quantity based on lot size, not fixed '1'
#             lot_size = self._find_best_option_contract({'symbol': symbol, 'ltp': 1000}, 'CE')[1] or 1 # Mock LTP 1000 to find the lot size
#             self._validate_live_margins(symbol, self.account.option_lots * lot_size)
            
#             wallet_val = float(redis_client.get(self.wallet_key) or 0)
#             has_capital = wallet_val >= required_capital
#             ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
#             return has_capital
#         except OrderException:
#             return False # Margin validation failed

#     def _reserve_trade_slot(self, option_type, underlying_symbol):
#         """ Atomically reserves a trade slot using Lua script in Redis. """
#         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Input option_type: {option_type}, underlying_symbol: {underlying_symbol}")
#         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
#         today_str = datetime.now(IST).date().isoformat()
#         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
#         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
#         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): res_key: {res_key}, count_key: {count_key}, max_trades: {max_trades}")
        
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
#         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Generated reservation_id: {reservation_id}")
#         result = bool(redis_client.eval(lua_script, 2, count_key, res_key, max_trades, reservation_id))
#         ot_logger.debug(f"RESERVE_TRADE_SLOT ({self.username}): Lua eval result: {result}")
#         if result:
#             return reservation_id
#         else:
#             return None

#     def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
#         """ Commits a reservation by removing from pending set and incrementing committed count. """
#         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
#         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
#         today_str = datetime.now(IST).date().isoformat()
#         count_key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
#         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): res_key: {res_key}, count_key: {count_key}")
        
#         lua_script = """
#         if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
#             redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
#         end; return 0
#         """
#         result = bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id))
#         ot_logger.debug(f"COMMIT_RESERVATION ({self.username}): Lua eval result: {result}")
#         if result:
#             ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

#     def _release_reservation(self, reservation_id, option_type, underlying_symbol):
#         """ Releases a pending reservation on failure. """
#         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): Input reservation_id: {reservation_id}, option_type: {option_type}, underlying_symbol: {underlying_symbol}")
#         res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
#         removed = redis_client.srem(res_key, reservation_id)
#         ot_logger.debug(f"RELEASE_RESERVATION ({self.username}): SREM result: {removed}")
#         if removed:
#             ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

#     def _safe_decr_trade_count(self, option_type):
#         """ Safely decrements Redis trade count only if >0. """
#         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Input option_type: {option_type}")
#         today_str = datetime.now(IST).date().isoformat()
#         key = f"option_trade_count:{self.account.id}:{today_str}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{today_str}:PE"
#         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Key: {key}")
#         lua_result = redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)
#         ot_logger.debug(f"SAFE_DECR_TRADE_COUNT ({self.username}): Lua result: {lua_result}")

#     @transaction.atomic
#     def _update_account_trade_count(self, option_type, increment):
#         """ Updates DB trade counts atomically with select_for_update. """
#         ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Input option_type: {option_type}, increment: {increment}")
#         try:
#             acc = Account.objects.select_for_update().get(id=self.account.id)
#             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Fetched account, current CE: {acc.option_call_trades_today}, PE: {acc.option_put_trades_today}")
#             if option_type == 'CE':
#                 acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
#                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New CE count: {acc.option_call_trades_today}")
#             else:
#                 acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
#                 ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): New PE count: {acc.option_put_trades_today}")
#             acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
#             self.account = acc
#             ot_logger.debug(f"UPDATE_ACCOUNT_TRADE_COUNT ({self.username}): Saved updates")
#         except Exception as e:
#             ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")

#     def exit_trade(self, trade, reason="", exit_order_type=None):
#         """ Places an exit order (STRICTLY LIMIT) for a trade. *** NO MARKET ORDERS *** """
#         ot_logger.debug(f"EXIT_TRADE ({self.username}): Input trade ID: {trade.id}, reason: {reason}, exit_order_type: {exit_order_type}")
#         lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
#         if not self._acquire_symbol_lock(trade.id, 'exit'):
#             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
#             return

#         try:
#             exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
#             ot_logger.debug(f"EXIT_TRADE ({self.username}): Exit transaction_type: {exit_transaction_type}")
            
#             with transaction.atomic():
#                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
#                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Fetched trade status: {trade_to_update.status}")
#                 if trade_to_update.status != 'OPEN':
#                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
#                     return
                
#                 # Use Padded Limit Order for all exits (SL, Target, Auto Square-off)
#                 is_profit_taking = ("Target" in reason)
#                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Is profit taking: {is_profit_taking}")
#                 exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
#                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Calculated exit price: {exit_price}")
                
#                 order_id = self._rate_limited_place_order(
#                     variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                     tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                     quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                     order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
#                 )
#                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Placed exit order ID: {order_id}")

#                 trade_to_update.status = 'PENDING_EXIT'
#                 trade_to_update.exit_order_id = order_id
#                 trade_to_update.exit_chase_count = 1 # Start chase count
#                 trade_to_update.save()
#                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Updated DB status to PENDING_EXIT, chase count: 1")
                
#                 redis_client.sadd(self.exiting_trades_key, trade.id)
#                 ot_logger.debug(f"EXIT_TRADE ({self.username}): Added to exiting_trades_key")
#                 ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED (LIMIT) for {trade.symbol} ({reason}), Order ID: {order_id}")
            
#             # Start the critical thread to monitor and chase the order.
#             fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_to_update.id,), daemon=True)
#             fallback_thread.start()
#             ot_logger.debug(f"EXIT_TRADE ({self.username}): Started fallback poll thread")
#         except AlgoTrade.DoesNotExist:
#             ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
#             self.open_trades_cache.pop(trade.id, None)
#         except Exception as e:
#             ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
#             redis_client.srem(self.exiting_trades_key, trade.id)
#             ot_logger.debug(f"EXIT_TRADE ({self.username}): Removed from exiting_trades_key on error")
#         finally:
#             self._release_symbol_lock(trade.id, 'exit')
#             ot_logger.debug(f"EXIT_TRADE ({self.username}): Released exit lock")

#     def monitor_and_manage_trades(self, live_quotes):
#         """ Monitors all open trades for exit conditions. """
#         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Input live_quotes keys: {list(live_quotes.keys()) if live_quotes else []}")
#         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         ot_logger.debug(f"MONITOR_TRADES ({self.username}): Open trades count: {len(open_trades)}")
#         if not open_trades:
#             ot_logger.debug(f"MONITOR_TRADES ({self.username}): No open trades, returning")
#             return

#         for trade in open_trades:
#             ltp_data = live_quotes.get(trade.symbol)
#             ot_logger.debug(f"MONITOR_TRADES ({self.username}): LTP data for {trade.symbol}: {ltp_data}")
#             if ltp_data and ltp_data['ltp'] > 0:
#                 self.check_exit_conditions(trade, ltp_data)
        
#         self._batch_update_watermarks()

#     def check_exit_conditions(self, trade, ltp_data):
#         """ Evaluates exit conditions (Target, SL, Trailing SL). """
#         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Input trade ID: {trade.id}, ltp_data: {ltp_data}")
#         ltp = ltp_data.get('ltp', trade.entry_price)
#         ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP: {ltp}")
#         if ltp <= 0:
#             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): LTP <= 0, returning")
#             return

#         exit_triggered = False
#         reason = ""

#         if trade.transaction_type == 'BUY':
#             trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
#             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated high_water_mark: {trade.high_water_mark}")
#             target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
#             stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
#             trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
#             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): BUY - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")
            
#             if ltp >= target_price:
#                 exit_triggered = True; reason = "Target Hit"
#                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
#             elif ltp <= stop_loss_price:
#                 exit_triggered = True; reason = "Stop Loss Hit"
#                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
#             elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark:
#                 exit_triggered = True; reason = "Trailing SL Hit"
#                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
#         else: # SELL
#             trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
#             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Updated low_water_mark: {trade.low_water_mark}")
#             target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
#             stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
#             trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)
#             ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): SELL - target: {target_price}, SL: {stop_loss_price}, trailing SL: {trailing_stop_loss_price}")

#             if ltp <= target_price:
#                 exit_triggered = True; reason = "Target Hit"
#                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
#             elif ltp >= stop_loss_price:
#                 exit_triggered = True; reason = "Stop Loss Hit"
#                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
#             elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark:
#                 exit_triggered = True; reason = "Trailing SL Hit"
#                 ot_logger.debug(f"CHECK_EXIT_CONDITIONS ({self.username}): Triggered {reason}")
            
#         if exit_triggered:
#             ot_logger.info(f"CHECK_EXIT_CONDITIONS ({self.username}): Exit triggered for {trade.symbol}: {reason}, LTP: {ltp}")
#             # Ensure we only try to exit if the trade isn't already pending exit (prevents the log spam)
#             if not redis_client.sismember(self.exiting_trades_key, trade.id):
#                 self.exit_trade(trade, reason)

#     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
#         """ Scans for new BUY (CE) or SELL (PE) signals. """
#         # Check daily order limit before scanning
#         if self._get_daily_order_count() > DAILY_ORDER_LIMIT * 0.8:
#             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Approaching daily order limit. Skipping scan.")
#             send_telegram_message(f"⚠️ Approaching order limit for {self.username}: {self._get_daily_order_count()}/{DAILY_ORDER_LIMIT}")
#             return
#         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Input live_ohlc_data keys: {list(live_ohlc_data.keys()) if live_ohlc_data else []}, circuit_limits keys: {list(circuit_limits.keys())}")
#         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
#         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): FNO stocks count: {len(fno_stocks)}")
#         traded_today = self._get_redis_set(self.traded_symbols_key)
#         # FIXED: Add debug log for traded_today size
#         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Traded today size: {len(traded_today)}")
#         now_time = datetime.now(IST).time()
#         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Now time: {now_time}")

#         today_str = datetime.now(IST).date().isoformat()
#         call_count_key = f"option_trade_count:{self.account.id}:{today_str}:CE"
#         put_count_key = f"option_trade_count:{self.account.id}:{today_str}:PE"
        
#         call_trades_today = int(redis_client.get(call_count_key) or 0)
#         put_trades_today = int(redis_client.get(put_count_key) or 0)
#         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE trades today: {call_trades_today}, PE: {put_trades_today}")

#         total_trades = call_trades_today + put_trades_today
#         max_total = self.account.option_max_total_trades
#         if total_trades >= max_total:
#             ot_logger.warning(f"SCAN_SIGNALS ({self.username}): Total option trade limit reached ({total_trades}/{max_total}). No new trades will be placed.")
#             return

#         LONG_PCT_THRESHOLD = 0.002
#         SHORT_PCT_THRESHOLD = -0.002
#         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008
#         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Thresholds - LONG: {LONG_PCT_THRESHOLD}, SHORT: {SHORT_PCT_THRESHOLD}, DIFF: {OPEN_LOW_HIGH_MAX_DIFF_PCT}")

#         # Handle CE (BUY) signals
#         call_start_time = self.account.option_call_start_time
#         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): CE start time: {call_start_time}")
#         if now_time >= call_start_time and call_trades_today < self.account.option_max_call_trades:
#             gainers = self._get_redis_json('fno_gainers', [])
#             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Gainers count: {len(gainers)}")
#             call_candidates = self._filter_candidates(gainers, 'CE')
#             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered CE candidates: {len(call_candidates)}")
#             for stock in call_candidates:
#                 symbol = stock.get('symbol')
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing CE candidate symbol: {symbol}")
#                 if not symbol or symbol not in fno_stocks or symbol in traded_today:
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
#                     continue
#                 data = live_ohlc_data.get(symbol)
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
#                 required_keys = ['open', 'low', 'high', 'ltp','volume']
#                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
#                     continue
                
#                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

#                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
#                 if open_price > 0 and pct_change < LONG_PCT_THRESHOLD:
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} < threshold {LONG_PCT_THRESHOLD}, continue")
#                     continue
#                 open_low_diff = (open_price - low) / open_price if open_price > 0 else 0
#                 open_low_diff_ok = open_low_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-low diff pct: {open_low_diff}, OK: {open_low_diff_ok}")

#                 condition3 = volume > 4000
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - vol>4000: {condition3}")
#                 if condition3 and ltp >200:
#                     limits = circuit_limits.get(symbol, {})
#                     upper_limit = limits.get('upper', float('inf'))
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Upper limit for {symbol}: {upper_limit}")
#                     if ltp >= upper_limit:
#                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} >= upper limit {upper_limit}, continue")
#                         continue
#                     data['symbol'] = symbol
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating CE trade")
#                     self.initiate_trade(data, 'CE')

#         # Handle PE (SELL) signals
#         put_start_time = self.account.option_put_start_time
#         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): PE start time: {put_start_time}")
#         if now_time >= put_start_time and put_trades_today < self.account.option_max_put_trades:
#             losers = self._get_redis_json('fno_losers', [])
#             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Losers count: {len(losers)}")
#             put_candidates = self._filter_candidates(losers, 'PE')
#             ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Filtered PE candidates: {len(put_candidates)}")
#             for stock in put_candidates:
#                 symbol = stock.get('symbol')
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Processing PE candidate symbol: {symbol}")
#                 if not symbol or symbol not in fno_stocks or symbol in traded_today:
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Skipping {symbol} (not FNO or traded)")
#                     continue
#                 data = live_ohlc_data.get(symbol)
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Data for {symbol}: {data}")
#                 required_keys = ['open', 'high', 'low', 'ltp', 'volume']
#                 if not data or not all(key in data and isinstance(data[key], (int, float)) for key in required_keys):
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Invalid data for {symbol}")
#                     continue
                
#                 open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): OHLCV for {symbol}: open={open_price}, ltp={ltp}, high={high}, low={low}, vol={volume}")

#                 pct_change = (ltp - open_price) / open_price if open_price > 0 else 0
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change: {pct_change}")
#                 if open_price > 0 and pct_change > SHORT_PCT_THRESHOLD:
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Pct change {pct_change} > threshold {SHORT_PCT_THRESHOLD}, continue")
#                     continue
#                 open_high_diff = (high - open_price) / open_price if open_price > 0 else 0
#                 open_high_diff_ok = open_high_diff <= OPEN_LOW_HIGH_MAX_DIFF_PCT
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Open-high diff pct: {open_high_diff}, OK: {open_high_diff_ok}")

#                 condition1 = open_price == high or open_high_diff_ok
#                 condition2 = volume > 4000
#                 condition3 = ltp <= low
#                 ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Conditions - open==high or diff OK: {condition1}, vol>3000: {condition2}, ltp>300: {condition3}")
#                 if condition1 and condition2 and condition3:
#                     limits = circuit_limits.get(symbol, {})
#                     lower_limit = limits.get('lower', float('-inf'))
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): Lower limit for {symbol}: {lower_limit}")
#                     if ltp <= lower_limit:
#                         ot_logger.debug(f"SCAN_SIGNALS ({self.username}): LTP {ltp} <= lower limit {lower_limit}, continue")
#                         continue
#                     data['symbol'] = symbol
#                     ot_logger.debug(f"SCAN_SIGNALS ({self.username}): All conditions met for {symbol}, initiating PE trade")
#                     self.initiate_trade(data, 'PE')

#     def initiate_trade(self, stock_data, option_type):
#         """
#         Full trade initiation flow with initial (Best Ask + 0.10) LIMIT order.
#         Ensures atomic trade creation, placement, and state management.
#         """
#         underlying_symbol = stock_data['symbol']
#         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")
#         # CRITICAL CONCURRENCY CONTROL: Acquire a symbol lock immediately.
#         if not self._acquire_symbol_lock(underlying_symbol, 'entry'):
#             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
#             return
#         reservation_id = None
#         trade = None
#         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
    
#         # FIXED: Add debug logs for monitored set size
#         current_size = redis_client.scard(monitored_key)
#         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Monitored set size before sadd: {current_size}")
        
#         # Use Redis monitored set to prevent multiple concurrent attempts on the same underlying
#         add_result = redis_client.sadd(monitored_key, underlying_symbol)
#         # FIXED: Set TTL after sadd to ensure daily expiration
#         redis_client.expire(monitored_key, 86400)
#         ot_logger.debug(f"INITIATE_TRADE ({self.username}): sadd result for {underlying_symbol}: {add_result}, new size: {redis_client.scard(monitored_key)}")
        
#         # FIX: Change debug to warning to ensure visibility of silent exit on already monitored symbols
#         if not add_result:
#             # FIXED: Clean up stale entry on skip (defensive)
#             redis_client.srem(monitored_key, underlying_symbol)
#             self._release_symbol_lock(underlying_symbol, 'entry')
#             ot_logger.warning(f"INITIATE_TRADE ({self.username}): Skipping {underlying_symbol}. Already actively monitored.")
#             return
#         ot_logger.debug(f"INITIATE_TRADE ({self.username}): Added to monitored symbols, result: {add_result}")
    
#         try:
#             # 1. Trade Count Reservation
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting trade count reservation for {underlying_symbol} ({option_type})")
#             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Reserved slot ID: {reservation_id}")
#             if not reservation_id:
#                 raise ValueError("Failed to reserve trade slot (Max Trades Reached).")
            
#             # 2. Contract Selection
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting contract selection for {underlying_symbol} ({option_type})")
#             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Found option_symbol: {option_symbol}, lot_size: {lot_size}")
#             if not option_symbol:
#                 raise ValueError("Could not find a suitable option contract.")
#             quantity = lot_size * self.account.option_lots
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Calculated quantity: {quantity}")
            
#             # 3. Pre-Trade Checks (Liquidity and Max Lot)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting liquidity check for {option_symbol}, quantity_needed: {quantity}")
#             if not self._check_liquidity(option_symbol, quantity):
#                 raise ValueError("Liquidity check failed.")
#             max_lot_limit = self.account.option_max_lot_size_limit
#             if max_lot_limit > 0 and lot_size > max_lot_limit:
#                 ot_logger.warning(f"INITIATE_TRADE ({self.username}): Lot size ({lot_size}) exceeds user limit ({max_lot_limit}). Skipping.")
#                 raise ValueError("Lot size exceeds limit.")
            
#             # 4. Price Calculation (Aggressively uses Best Ask + Buffer)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting initial entry price calculation for {option_symbol}")
#             limit_price = self._get_initial_entry_price(option_symbol)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Initial aggressive limit price: {limit_price}")
#             required_capital = limit_price * quantity
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Required capital: {required_capital}")
            
#             # 5. Capital Check (includes margin validation)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting capital/margin validation for {option_symbol}")
#             if not self._has_sufficient_capital(required_capital, option_symbol):
#                 raise ValueError("Insufficient capital/margin.")
            
#             # 6. Create Trade Record (DB Transaction)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting DB trade creation")
#             with transaction.atomic():
#                 trade = AlgoTrade.objects.create(
#                     account=self.account, symbol=option_symbol, transaction_type='BUY',
#                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
#                     status='PENDING_ENTRY', entry_time=timezone.now(),
#                     entry_chase_count=0, exit_chase_count=0
#                 )
#                 ot_logger.info(f"INITIATE_TRADE ({self.username}): Created DB trade ID: {trade.id} as PENDING_ENTRY.")
#                 self._update_account_trade_count(option_type, 1)
            
#             # 7. Place Order (Broker API)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting order placement for {option_symbol}")
#             order_params = {
#                 'variety': self.kite.VARIETY_REGULAR,
#                 'exchange': self.kite.EXCHANGE_NFO, 'tradingsymbol': option_symbol,
#                 'transaction_type': self.kite.TRANSACTION_TYPE_BUY, 'quantity': quantity,
#                 'product': self.kite.PRODUCT_MIS, 'order_type': self.kite.ORDER_TYPE_LIMIT, 'price': limit_price
#             }
#             order_id = self._rate_limited_place_order(**order_params)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Placed order ID: {order_id}")
            
#             # 8. Update Trade & Commit Reservation
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Starting DB update and reservation commit")
#             with transaction.atomic():
#                 trade.entry_order_id = order_id
#                 trade.entry_chase_count = 1
#                 trade.save(update_fields=['entry_order_id', 'entry_chase_count'])
#                 ot_logger.debug(f"INITIATE_TRADE ({self.username}): Updated DB with order ID and chase count 1")
#             self._commit_reservation(reservation_id, option_type, underlying_symbol)
#             reservation_id = None
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Committed reservation")
#             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
#             ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Aggressive Limit (Best Ask + 0.10) placed.")
            
#             # Fallback check after 2s
#             time.sleep(2)
#             if self._get_daily_order_count() < DAILY_ORDER_LIMIT * 0.9:
#                 try:
#                     order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
#                     last_order = order_history[-1] if order_history else None
#                     ot_logger.debug(f"INITIATE_TRADE ({self.username}): Order history last status: {last_order.get('status') if last_order else None}")
#                     if last_order and last_order.get('status') == 'COMPLETE':
#                         self._reconcile_entry_from_event(trade.id, last_order)
#                     elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
#                         # If it's still 'OPEN' (stuck Limit) or immediately failed, trigger chase.
#                         self._chase_stuck_entry(trade, last_order)
#                 except Exception as poll_e:
#                     ot_logger.warning(f"INITIATE_TRADE ({self.username}): Fallback poll failed: {poll_e}")
#         except (ValueError, OrderException, GeneralException) as e:
#             trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
#             ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}", exc_info=True)
            
#             # Rollback: Blacklist, set status to FAILED, and decrement count.
#             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
#             ot_logger.warning(f"INITIATE_TRADE_FAILED ({self.username}): Blacklisted {underlying_symbol} due to failure.")
            
#             if trade and trade.id:
#                 trade.status = 'FAILED'
#                 trade.save()
#             self._update_account_trade_count(option_type, -1)
            
#         finally:
#             if reservation_id:
#                 self._release_reservation(reservation_id, option_type, underlying_symbol)
            
#             # Always ensure the symbol lock is released
#             self._release_symbol_lock(underlying_symbol, 'entry')
#             # FIX: Remove symbol from the monitored set upon exit (success or failure)
#             # This ensures that subsequent iterations can try again if the blacklist didn't take hold, 
#             # or if the symbol should be available next day.
#             redis_client.srem(monitored_key, underlying_symbol)
#             ot_logger.debug(f"INITIATE_TRADE ({self.username}): Released entry lock and monitored status for {underlying_symbol}.")

#     def _check_liquidity(self, symbol, quantity_needed):
#         """ Pre-trade liquidity check. """
#         ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Input symbol: {symbol}, quantity_needed: {quantity_needed}")
#         try:
#             live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#             depth = live_ohlc_data.get(symbol, {}).get('depth', {})
#             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Depth for {symbol}: {depth}")

#             bids = depth.get('buy', []); asks = depth.get('sell', [])
#             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Bids count: {len(bids)}, Asks count: {len(asks)}")
#             if not bids or not asks:
#                 ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
#                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): No bids/asks, LTP fallback: {ltp}")
#                 result = ltp > 0
#                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Result from LTP check: {result}")
#                 return result

#             best_bid = bids[0]['price']; best_ask = asks[0]['price']
#             spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')
#             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Best bid: {best_bid}, ask: {best_ask}, spread: {spread}")

#             if spread > 0.05:
#                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Spread {spread} > 0.05, returning False")
#                 return False

#             total_ask_quantity = sum(item['quantity'] for item in asks[:5])
#             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Total ask qty (top 5): {total_ask_quantity}")
#             if total_ask_quantity < quantity_needed:
#                 ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): Ask qty {total_ask_quantity} < needed {quantity_needed}, returning False")
#                 return False

#             ot_logger.debug(f"CHECK_LIQUIDITY ({self.username}): All checks passed, returning True")
#             return True
#         except Exception as e:
#             ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
#             return False

#     def _get_exit_limit_price(self, symbol, is_profit_taking):
#         """
#         Calculates padded limit price for exit orders (buy-side depth).
#         """
#         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Input symbol: {symbol}, is_profit_taking: {is_profit_taking}")
#         live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
#         market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')
#         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Buy depth: {market_depth}")

#         if not market_depth or not market_depth[0].get('price') or market_depth[0].get('price') <= 0:
#             error_msg = f"Illiquid contract on exit: {symbol} - No Best Bid Price available."
#             ot_logger.error(f"GET_EXIT_LIMIT_PRICE ({self.username}): {error_msg}")
#             raise ValueError(error_msg) # Force failure if no liquidity to avoid impossible price

#         best_bid_price = market_depth[0]['price']
#         ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Best bid: {best_bid_price}")

#         if is_profit_taking:
#             # Use full padding (2%) for profit taking (maximizes fill speed, minor price reduction).
#             padding_factor = ORDER_PADDING_PCT
#             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Profit taking padding: {padding_factor}")
#         else:
#             # Use reduced padding (1%) for stop loss/trailing SL (aggressive sell-off with slightly less price damage).
#             padding_factor = ORDER_PADDING_PCT / 2
#             ot_logger.debug(f"GET_EXIT_LIMIT_PRICE ({self.username}): Loss cut padding: {padding_factor}")


#         # Calculate aggressive limit price: Best Bid * (1 - padding_factor)
#         padded_price = best_bid_price * (1 - padding_factor)
        
#         # Ensure the padded price is not zero or negative (a safeguard for deep OTM options)
#         if padded_price <= 0.05: # Keep a minimum price floor for very cheap options
#             padded_price = 0.10
#             ot_logger.warning(f"GET_EXIT_LIMIT_PRICE ({self.username}): Padded price fell near zero, using minimum floor 0.10.")
        
#         price = round_to_tick(padded_price)
#         ot_logger.info(f"GET_EXIT_LIMIT_PRICE ({self.username}): Final Exit Limit Price: {price} (Base Bid: {best_bid_price})")
#         return price

#     def _batch_update_watermarks(self):
#         """ Batches DB updates for high/low watermarks every 5 seconds. """
#         current_time = time.time()
#         time_since_update = current_time - self.last_watermark_update_time
#         ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Time since last: {time_since_update}s")
#         if time_since_update > 5:
#             trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#             ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Trades to update: {len(trades_to_update)}")
#             if trades_to_update:
#                 try:
#                     updated_count = AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
#                     ot_logger.debug(f"BATCH_UPDATE_WATERMARKS ({self.username}): Bulk update affected rows: {updated_count}")
#                     self.last_watermark_update_time = current_time
#                 except Exception as e:
#                     ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

#     def _get_redis_json(self, key, default=None):
#         """ Safely retrieves and parses JSON from Redis. """
#         ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Key: {key}, default: {default}")
#         try:
#             raw = redis_client.get(key)
#             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Raw value type: {type(raw)}, value: {raw}")
#             result = json.loads(raw) if raw else default
#             ot_logger.debug(f"GET_REDIS_JSON ({self.username}): Parsed result type: {type(result)}")
#             return result
#         except (redis.RedisError, json.JSONDecodeError, TypeError) as e:
#             ot_logger.warning(f"GET_REDIS_JSON ({self.username}): Error for key {key}: {e}, returning default")
#             return default

#     def _get_redis_set(self, key):
#         """ Retrieves a Redis set, decoding bytes. """
#         ot_logger.debug(f"GET_REDIS_SET ({self.username}): Key: {key}")
#         try:
#             raw_set = redis_client.smembers(key) or set()
#             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Raw set size: {len(raw_set)}")
#             result = {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
#             ot_logger.debug(f"GET_REDIS_SET ({self.username}): Decoded set: {result}")
#             return result
#         except redis.RedisError as e:
#             ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
#             return set()

#     def _filter_candidates(self, candidates, option_type):
#         """
#         Filters signal candidates by sector (if enabled) and change threshold.
#         Prioritizes top sectors for better signal quality.
#         """
#         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Input candidates count: {len(candidates)}, option_type: {option_type}")
#         if not candidates:
#             ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): No candidates, returning empty list")
#             return []
#         ot_logger.debug(f"FILTER ({self.username}): Initial {option_type} candidates: {len(candidates)}")

#         if self.account.option_use_sector_filter:
#             key = 'top_sectors' if option_type == 'CE' else 'bottom_sectors'
#             sectors = self._get_redis_json(key, [])
#             allowed_sectors = {s.get('symbol') for s in sectors[:self.account.option_top_n_sectors]}
#             ot_logger.debug(f"FILTER ({self.username}): Sector filter enabled, key: {key}, allowed sectors count: {len(allowed_sectors)}")
#             original_count = len(candidates)
#             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]
#             ot_logger.info(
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

#         ot_logger.debug(f"FILTER_CANDIDATES ({self.username}): Final filtered count: {len(candidates)}")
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
    if isinstance(o, date):
        return o.isoformat()
    raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


def cache_nfo_instruments_for_day():
    """
    Fetches all NFO (Nifty Futures & Options) instruments from the broker API
    and caches them in Redis for fast access by trading clients throughout the day.
    """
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

# Utility function used by _subscribe_open_trade_token
def safe_int(x, default=None):
    """
    Safely converts input to an integer, handling strings/floats with fallbacks.
    Used for token conversion to ensure WebSocket compatibility.
    """
    try:
        return int(x)
    except Exception:
        try:
            return int(float(x))
        except Exception:
            return default

class PermanentOrderRejection(Exception):
    """Raised when an order fails due to non-recoverable reasons (e.g., Insufficient funds)."""
    pass

class OptionsTradingClient:
    """
    Manages all live options trading logic for a single user account.
    *** CRITICAL CHANGE: Only Limit Orders are used for all transactions (Entry, Exit, Chase, Square-off). ***
    """
    def __init__(self, account):
        """
        Initializes the trading client for the given account.
        """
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
        self.MAX_EXIT_CHASE_ATTEMPTS = MAX_CHASES # Now 25

        # Generate daily Redis keys
        today_str = datetime.now(IST).date().isoformat()
        self.permanent_failure_key = f"option_perm_fail:{self.account.id}:{today_str}"
        self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
        self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
        self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
        self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
        self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
        self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
        self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
        self.exiting_trades_key = f"exiting_trades:{self.account.id}"
        
        # Setup Redis Pub/Sub for order updates
        self.redis_pubsub = redis_client.pubsub()
        self.order_update_channel = f"order_updates:{self.account.id}"
        self.websocket_pubsub_channel = 'subscribe_tokens'

        try:
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
            if not redis_client: raise ConnectionError("Redis client unavailable.")
            if not all([self.account.option_wallet > 0, self.account.option_lots > 0, self.account.option_max_total_trades > 0]):
                raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
            if not self._load_nfo_instruments_from_cache():
                raise FileNotFoundError("NFO instrument cache not found in Redis.")
            
            self._sync_option_trade_and_pnl_from_db()
            self.load_open_trades()
            
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

        except Exception as e:
            ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
            self.is_running = False

    def _rate_limited_api_call(self, func, *args, **kwargs):
        """ Rate limiter for Kite API calls using Redis ZSET sliding window (10 requests/sec). """
        key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
        limit = KITE_RATE_LIMIT_PER_SEC
        now = time.time()
        window = 1.0
        while True:
            pipe = redis_client.pipeline()
            recent_count = redis_client.zcount(key, now - window, now)
            if recent_count < limit:
                pipe.zadd(key, {str(now): now})
                pipe.zremrangebyscore(key, 0, now - window)
                pipe.expire(key, int(window * 2))
                pipe.execute()
                break
            else:
                ot_logger.warning(f"RATE_LIMIT ({self.username}): Hit {limit}/sec for {func.__name__}. Backoff 0.1s.")
                time.sleep(0.1)
                now = time.time()
        try:
            return func(*args, **kwargs)
        except Exception as e:
            ot_logger.error(f"RATE_LIMITED_CALL ({self.username}): {func.__name__} failed: {e}")
            raise

    def _rate_limited_place_order(self, **kwargs):
        """ 
        Rate-limited wrapper for kite.place_order with enhanced retry logic
        that excludes non-recoverable errors (like insufficient margin).
        """
        
        # CRITICAL FIX: Exclude OrderException and the custom PermanentOrderRejection 
        # from the retry mechanism. This prevents retries on margin/capital failures.
        @retry(
            stop=stop_after_attempt(3), 
            wait=wait_exponential(multiplier=0.2, min=0.5, max=2), 
            retry=retry_if_not_exception_type((TokenException, OrderException, PermanentOrderRejection))
        )
        def place_with_limit(**kw):
            log_kwargs = kw.copy()
            ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
            try:
                if kw.get('order_type') != self.kite.ORDER_TYPE_LIMIT:
                    ot_logger.error(f"PLACE_ORDER ({self.username}): Attempted to place non-LIMIT order. Aborting.")
                    raise OrderException("Only LIMIT orders are allowed.")
                
                order_id = self._rate_limited_api_call(self.kite.place_order, **kw)
                ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
                return order_id

            except OrderException as e:
                # Check for permanent, non-recoverable errors (e.g., Margin/Capital)
                error_message = str(e).lower()
                if "insufficient" in error_message or "margin" in error_message or "capital" in error_message:
                    ot_logger.critical(f"PLACE_ORDER ({self.username}): PERMANENT REJECTION (Insufficient Funds/Margin): {e}")
                    # Raise custom exception to halt the @retry loop immediately
                    raise PermanentOrderRejection(f"Insufficient funds or margin: {e}") from e
                
                # For other OrderExceptions (like circuit limit, etc.) which might be temporary, 
                # allow the initial retry mechanism (stop_after_attempt(3)) to handle it.
                ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order (OrderException). Retrying... Error: {e}")
                raise

            except Exception as e:
                ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
                raise

        return place_with_limit(**kwargs)

    def _load_nfo_instruments_from_cache(self):
        """ Loads pre-cached NFO instruments from Redis and builds a lookup map. """
        ot_logger.info(f"NFO_LOAD ({self.username}): Attempting to load NFO instruments from Redis cache.")
        try:
            nfo_cache_raw = redis_client.get('nfo_instrument_cache')
            if nfo_cache_raw:
                if isinstance(nfo_cache_raw, bytes): nfo_cache_raw = nfo_cache_raw.decode('utf-8')
                self.nfo_instruments = json.loads(nfo_cache_raw)
                self.nfo_lookup_map = {}
                for _, contracts in self.nfo_instruments.items():
                    for inst in contracts:
                        tradingsymbol = inst.get('tradingsymbol')
                        if tradingsymbol:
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

    def _subscribe_open_trade_token(self, symbol):
        """ Publishes the instrument token of a newly opened trade to the FnoTickerManager via Redis Pub/Sub. """
        inst = self.nfo_lookup_map.get(symbol)
        token = safe_int(inst.get('instrument_token') or inst.get('token')) if inst else None
        if token:
            try:
                redis_client.publish(self.websocket_pubsub_channel, json.dumps([token]))
                ot_logger.info(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Pushed token {token} for open trade {symbol} to WebSocket manager.")
            except Exception as e:
                ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Failed to publish subscription for {symbol}: {e}")
        else:
            ot_logger.error(f"SUBSCRIBE_OPEN_TRADE ({self.username}): Could not find instrument token for symbol: {symbol}.")

    def _listen_for_order_updates(self):
        """ Dedicated thread for real-time order status updates from Pub/Sub. """
        try:
            self.redis_pubsub.subscribe(self.order_update_channel)
            for message in self.redis_pubsub.listen():
                if message['type'] == 'message':
                    order_data = json.loads(message['data'])
                    order_id = order_data.get('order_id')
                    order_status = order_data.get('status')
                    
                    # CRITICAL: Check for permanent rejection status based on error text
                    status_message = order_data.get('status_message', '').lower()
                    if 'insufficient' in status_message or 'margin' in status_message:
                        # Log this immediately and trigger the rollback/cleanup
                        ot_logger.critical(f"PUBSUB ({self.username}): RECEIVED PERMANENT REJECTION EVENT for {order_id}. Message: {status_message}")
                        trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                        if trade_to_reconcile:
                             self._handle_failed_placement(trade_to_reconcile, 'CE' if 'CE' in trade_to_reconcile.symbol else 'PE', reason=f"Permanent Broker Rejection: {status_message}")
                             redis_client.sadd(self.permanent_failure_key, trade_to_reconcile.symbol)
                        continue # Skip regular chase/reconcile logic

                    ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")

                    trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(t.entry_order_id) == str(order_id) or str(t.exit_order_id) == str(order_id)), None)
                    
                    if trade_to_reconcile:
                        if order_status == 'COMPLETE':
                            if trade_to_reconcile.status == 'PENDING_ENTRY':
                                self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
                            elif trade_to_reconcile.status == 'PENDING_EXIT':
                                self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)

                        elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
                            # Trigger chase logic for stuck limit orders
                            if trade_to_reconcile.status == 'PENDING_ENTRY':
                                self._chase_stuck_entry(trade_to_reconcile, order_data)
                            elif trade_to_reconcile.status == 'PENDING_EXIT':
                                self._chase_stuck_exit(trade_to_reconcile)

        except Exception as e:
            ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

    def _acquire_symbol_lock(self, symbol, lock_type):
        """ Acquires a Redis-based distributed lock. """
        lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
        return redis_client.set(lock_key, 'locked', nx=True, ex=LOCK_TIMEOUT_SECONDS)

    def _release_symbol_lock(self, symbol, lock_type):
        """ Releases the Redis lock. """
        lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
        redis_client.delete(lock_key)

    @transaction.atomic
    def _chase_stuck_entry(self, trade, order_data):
        """ 
        Handles stuck entry by placing a new Padded Limit Order. 
        CRITICAL FIX: Checks for permanent failure before chasing.
        """
        option_type = 'CE' if 'CE' in trade.symbol else 'PE'

        # Check the permanent failure list before acquiring lock or proceeding
        if redis_client.sismember(self.permanent_failure_key, trade.symbol):
            ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} ({trade.symbol}) is on permanent failure list. Rolling back.")
            self._handle_failed_placement(trade, option_type, reason="Permanent failure (Margin/Capital)")
            return
            
        if not self._acquire_symbol_lock(trade.id, 'entry'):
            ot_logger.warning(f"CHASE_ENTRY ({self.username}): Could not acquire lock for trade {trade.id}. Skipping.")
            return

        try:
            trade = AlgoTrade.objects.select_for_update().get(id=trade.id)

            if trade.status != 'PENDING_ENTRY': return
            
            # Update and check chase count
            trade.entry_chase_count = (trade.entry_chase_count or 0) + 1
            trade.save(update_fields=['entry_chase_count'])
            chase_count = trade.entry_chase_count

            if chase_count > self.MAX_EXIT_CHASE_ATTEMPTS:
                self._handle_failed_placement(trade, option_type, reason=f"Entry failed after max chases ({chase_count}).")
                ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed after max chases. Rolled back.")
                return
            
            ot_logger.warning(f"CHASE_ENTRY ({self.username}): Entry for {trade.symbol} failed. Initiating Padded Limit chase attempt {chase_count}.")

            # 1. Cancel previous order (if possible)
            try:
                if trade.entry_order_id:
                    self._rate_limited_api_call(self.kite.cancel_order, trade.entry_order_id)
            except Exception: pass

            # 2. Calculate new Padded Limit Price
            limit_price = self._get_padded_entry_price(trade.symbol)
            
            # 3. Place new Padded Limit Order
            new_order_id = self._rate_limited_place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
            )

            # 4. Update DB with new order ID
            trade.entry_order_id = new_order_id
            # entry_chase_count is already updated at the start of the function
            trade.save(update_fields=['entry_order_id'])

            ot_logger.info(f"CHASE_ENTRY ({self.username}): New Padded Limit Entry placed. Attempt: {trade.entry_chase_count}")

        except PermanentOrderRejection as e:
            # Handle the specific case of Insufficient Funds
            ot_logger.critical(f"CHASE_ENTRY ({self.username}): Permanent failure during order placement: {e}")
            self._handle_failed_placement(trade, option_type, reason="Permanent Order Rejection (Margin)")
            # CRITICAL: Add symbol to permanent failure list for the day
            redis_client.sadd(self.permanent_failure_key, trade.symbol)

        except Exception as e:
            ot_logger.error(f"CHASE_ENTRY ({self.username}): Error during entry chase: {e}", exc_info=True)
            # If any other exception occurs, still attempt to handle failure and roll back
            self._handle_failed_placement(trade, option_type, reason=f"Chase order placement failed.")
        finally:
            self._release_symbol_lock(trade.id, 'entry')

    @transaction.atomic
    def _chase_stuck_exit(self, trade):
        """
        *** LIMIT ORDER ONLY CHASE WITH 25-RETRY AND 5S PAUSE ***
        Chases a stuck exit order by cancelling the original and placing a new Padded Limit Order.
        If max chases (25) are reached, it pauses for 5s and resets the count for a full retry cycle.
        """
        if not self._acquire_symbol_lock(trade.id, 'exit'):
            ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping chase.")
            return

        try:
            trade = AlgoTrade.objects.select_for_update().get(id=trade.id)

            if trade.status != 'PENDING_EXIT': return

            chase_count = trade.exit_chase_count or 0

            if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
                ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({self.MAX_EXIT_CHASE_ATTEMPTS}) reached for {trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
                time.sleep(MAX_CHASE_PAUSE_SECONDS)
                chase_count = 0
            
            ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

            # 1. Cancel the previous failed order (if not already cancelled by broker)
            try:
                if trade.exit_order_id:
                    self._rate_limited_api_call(self.kite.cancel_order, trade.exit_order_id)
            except Exception: pass

            # 2. Place new Padded Limit Order (aggressive padding for exit fill)
            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=True)
            
            new_order_id = self._rate_limited_place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
            )

            # 3. Update DB with new order ID and increment chase count
            trade.exit_order_id = new_order_id
            trade.exit_chase_count = chase_count + 1
            trade.save(update_fields=['exit_order_id', 'exit_chase_count'])

            ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {trade.exit_chase_count}")
        
        except Exception as e:
            ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
        finally:
            self._release_symbol_lock(trade.id, 'exit')

    def _fallback_poll_exit(self, trade_id):
        """ Fallback polling thread for exit orders (Limit Order Chase only). """
        for _ in range(15):
            time.sleep(2)
            try:
                trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                if trade.status != 'PENDING_EXIT': return
                order_id = trade.exit_order_id
                if not order_id: return
                order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
                last_order = order_history[-1] if order_history else None
                if last_order:
                    status = last_order.get('status')
                    if status == 'COMPLETE':
                        self._reconcile_exit_from_event(trade_id, last_order)
                        return
                    elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
                        self._chase_stuck_exit(trade)
                        return
            except Exception as e:
                ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")
        
        try:
            trade = AlgoTrade.objects.get(id=trade_id)
            if trade.status == 'PENDING_EXIT':
                ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
                self._chase_stuck_exit(trade)
        except Exception as e:
            ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

    @transaction.atomic
    def _reconcile_entry_from_event(self, trade_id, order_data):
        """ Reconciles entry on COMPLETE, updates status/watermarks, and resets chase count. """
        if not self._acquire_symbol_lock(trade_id, 'entry'):
            ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
            return
        trade = None
        try:
            trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
            if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_ENTRY':
                filled_quantity = order_data.get('filled_quantity', 0)
                if filled_quantity > 0:
                    trade.status = 'OPEN'
                    trade.entry_price = order_data['average_price']
                    trade.quantity = filled_quantity
                    trade.high_water_mark = trade.entry_price
                    trade.low_water_mark = trade.entry_price
                    trade.entry_chase_count = 0 # Reset on successful fill
                    trade.save()
                    self.open_trades_cache[trade.id] = trade
                    redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                    self._subscribe_open_trade_token(trade.symbol)
                    live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
                    if live_nfo_ohlc_data:
                        ltp_data = live_nfo_ohlc_data.get(trade.symbol)
                        if ltp_data and ltp_data.get('ltp', 0) > 0:
                            self.check_exit_conditions(trade, ltp_data)
        except AlgoTrade.DoesNotExist: ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found.")
        except Exception as e: ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Unhandled error: {e}", exc_info=True)
        finally:
            if trade: self._release_symbol_lock(trade.id, 'entry')

    @transaction.atomic
    def _reconcile_exit_from_event(self, trade_id, order_data):
        """ Reconciles exit on COMPLETE, calculates P&L, removes from cache, and resets chase count. """
        if not self._acquire_symbol_lock(trade_id, 'exit'):
            ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
            return
        trade = None
        try:
            trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
            if order_data.get('status') == 'COMPLETE' and trade.status == 'PENDING_EXIT':
                trade.status = 'CLOSED'
                trade.exit_price = order_data['average_price']
                trade.exit_time = timezone.now()
                pnl = (trade.exit_price - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - trade.exit_price) * trade.quantity
                trade.pnl = pnl
                trade.exit_chase_count = 0 # Reset on successful fill
                trade.save()
                redis_client.incrbyfloat(self.daily_pnl_key, pnl)
                self.open_trades_cache.pop(trade.id, None)
                redis_client.srem(self.monitored_symbols_key, trade.symbol)
                redis_client.srem(self.exiting_trades_key, trade.id)
                ot_logger.info(f"OPTIONS ({self.username}): Reconciled exit to CLOSED for {trade.symbol}.")

            elif order_data.get('status') in ['REJECTED', 'CANCELLED'] and trade.status == 'PENDING_EXIT':
                ot_logger.warning(f"OPTIONS ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
        except AlgoTrade.DoesNotExist: ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
        except Exception as e: ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
        finally:
            if trade: self._release_symbol_lock(trade.id, 'exit')

    def _handle_failed_placement(self, trade, option_type, reason=""):
        """ Rolls back a failed trade placement, including database cleanup. """
        ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
        try:
            if trade and trade.id:
                # CRITICAL FIX: The trade should be removed from cache immediately
                self.open_trades_cache.pop(trade.id, None)
                trade.status = 'FAILED'
                trade.failure_reason = reason # Added new field assumed for better tracking
                trade.save()
            
            # CRITICAL: Ensure we roll back the reserved trade count if applicable
            self._update_account_trade_count(option_type, -1)
        except Exception as e:
            ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)


    def auto_square_off(self):
        """ Squares off all open positions using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
        ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions with Limit Orders.")
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
                self.exit_trade(trade, "Auto Square-Off - LIMIT ONLY")

    def check_for_expiry_day_exit(self, live_ohlc_data):
        """ Checks for expiry day and auto-squares off using STRICT LIMIT ORDERS. *** NO MARKET ORDERS *** """
        today = datetime.now(IST).date()
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
                contract_details = self.nfo_lookup_map.get(trade.symbol)
                if not contract_details: continue

                expiry_date_str = contract_details.get('expiry')
                if not expiry_date_str: continue

                try:
                    expiry_date = datetime.fromisoformat(expiry_date_str).date()
                except ValueError: continue
                
                if expiry_date == today:
                    ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off with Limit Order.")
                    self.exit_trade(trade, "Expiry Day Square-Off - LIMIT ONLY")

    def run(self):
        """ Main trading loop. """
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
                    time.sleep(60); continue

                now_ist = datetime.now(IST)
                is_trading_day = now_ist.weekday() < 5
                
                if is_trading_day:
                    if now_ist.time() >= AUTO_SQUARE_OFF_TIME: self.auto_square_off()

                    live_ohlc_data = self._get_redis_json('live_ohlc_data')
                    live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
                    circuit_limits = self._get_redis_json('circuit_limits', {})
                    if live_ohlc_data and live_nfo_ohlc_data:
                        self.check_for_expiry_day_exit(live_ohlc_data)
                        self.monitor_and_manage_trades(live_nfo_ohlc_data)
                    
                    if now_ist.time() >= self.account.option_trading_start_time and now_ist.time() <= self.account.option_trading_end_time:
                        if live_ohlc_data:
                            self.scan_for_new_trade_signals(live_ohlc_data, circuit_limits)

                time.sleep(getattr(settings, 'OPTION_LOOP_INTERVAL', 0.1))

            except TokenException as e:
                ot_logger.critical(f"RUN_LOOP ({self.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
                self.is_running = False
            except Exception as e:
                ot_logger.error(f"RUN_LOOP ({self.username}): Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(5)
                
        ot_logger.info(f"RUN_LOOP ({self.username}): Thread stopped.")

    def refresh_settings_periodically(self):
        """ Refreshes account settings from DB every 60 seconds. """
        if time.time() - self.last_settings_refresh > 60:
            self.account.refresh_from_db()
            self.last_settings_refresh = time.time()

    def _sync_option_trade_and_pnl_from_db(self):
        """ Syncs daily trade counts and realized P&L from DB to Redis on startup or day change. """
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

    def load_open_trades(self):
        """ Loads all open/pending trades from DB into the in-memory cache on startup. """
        open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION')
        self.open_trades_cache = {}
        for trade in open_trades:
            if trade.status == 'OPEN' and not trade.high_water_mark:
                trade.high_water_mark = trade.entry_price
            self.open_trades_cache[trade.id] = trade
        
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                redis_client.sadd(self.monitored_symbols_key, trade.symbol)
                self._subscribe_open_trade_token(trade.symbol)
        ot_logger.info(f"LOAD_TRADES ({self.username}): Loaded {len(self.open_trades_cache)} trades into cache.")

    def _find_best_option_contract(self, stock_data, option_type):
        """ Selects the best option contract (CE/PE) for the underlying. """
        underlying_symbol = stock_data['symbol']
        ltp = stock_data['ltp']
        contracts = self.nfo_instruments.get(underlying_symbol, [])
        contracts = [c for c in contracts if c.get('instrument_type') == option_type and c.get('strike') is not None]
        if not contracts: return None, None

        today = datetime.now(IST).date()
        all_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if 'expiry' in c and c['expiry']])))

        selected_expiry = None
        for expiry in all_expiries:
            if expiry >= today:
                contracts_at_expiry = [c for c in contracts if date.fromisoformat(c['expiry']) == expiry]
                if contracts_at_expiry:
                    if expiry == today and (expiry - today).days <= DAYS_FOR_EXPIRY_ROLLOVER:
                        continue
                    selected_expiry = expiry
                    break
        
        if not selected_expiry: return None, None
        
        selected_expiry_str = selected_expiry.isoformat()
        contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
        
        strike_step = get_strike_step(ltp)
        strike_pct = self.account.option_strike_percentage / 100.0
        target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
        target_strike = round(target_price / strike_step) * strike_step
        
        best_match = min(contracts_for_expiry, key=lambda c: abs(c.get('strike', float('inf')) - target_strike), default=None)
        if best_match:
            lot_size = best_match.get('lot_size') or 1
            return best_match.get('tradingsymbol'), int(lot_size)
        else:
            return None, None

    def _get_initial_entry_price(self, option_symbol):
        """
        Calculates the initial limit price for entry using **Best Ask Price**
        from market depth + a small buffer (INITIAL_ENTRY_BUFFER, 0.10) to ensure the
        LIMIT order is immediately aggressive enough to execute at the best available price.
        """
        ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")
        
        live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        
        # 1. Get Best Ask Price from Depth (Sell side)
        market_depth = live_nfo_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
        ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Market depth sell: {market_depth}")
        best_ask_price = market_depth[0]['price'] if market_depth and market_depth[0].get('price') else 0

        if best_ask_price <= 0:
            ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Best Ask Price is zero/missing. Attempting LTP fallback.")
            
            # 2. Fallback to LTP if Best Ask is unavailable
            ltp = get_option_ltp(
                self.account,
                option_symbol,
                self.nfo_lookup_map,
                live_nfo_ohlc_data
            )
            ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): LTP fallback price: {ltp}")

            if ltp <= 0:
                error_msg = f"Cannot determine initial entry price for {option_symbol}. Best Ask, LTP, and depth are zero/missing."
                ot_logger.error(f"GET_INITIAL_ENTRY_PRICE ({self.username}): {error_msg}")
                raise ValueError(error_msg)
            
            # If LTP is the only available price, use LTP + buffer
            price = ltp + INITIAL_ENTRY_BUFFER
            ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Using LTP + buffer: {price} as aggressive entry (Best Ask unavailable).")
        else:
            # 3. Use Best Ask Price + buffer for an immediate fill
            # Setting limit price higher than the best ask ensures immediate fill at the best ask price.
            price = best_ask_price + INITIAL_ENTRY_BUFFER
            ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Price = Best Ask ({best_ask_price}) + buffer ({INITIAL_ENTRY_BUFFER}) = {price}")
            
        limit_price = round_to_tick(price)
        ot_logger.info(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Final entry Limit Price calculated: {limit_price}")
        return limit_price


    def _get_padded_entry_price(self, option_symbol):
        """ Calculates padded limit price for entry chases (Best Ask + 5% padding). """
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        market_depth = live_ohlc_data.get(option_symbol, {}).get('depth', {}).get('sell')
        if not market_depth or not market_depth[0].get('price'):
            raise ValueError(f"Illiquid contract on entry chase: {option_symbol}")
        
        best_ask_price = market_depth[0]['price']
        padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
        limit_price = round_to_tick(padded_price)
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
            # Pass correct arguments for API fallback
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
        wallet_val = float(redis_client.get(self.wallet_key) or 0)
        has_capital = wallet_val >= required_capital
        ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
        return has_capital

    def _reserve_trade_slot(self, option_type, underlying_symbol):
        """ Atomically reserves a trade slot using Lua script in Redis. """
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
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
            return reservation_id
        else:
            return None

    def _commit_reservation(self, reservation_id, option_type, underlying_symbol):
        """ Commits a reservation by removing from pending set and incrementing committed count. """
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        
        lua_script = """
        if redis.call('SREM', KEYS[1], ARGV[1]) == 1 then
            redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 86400); return 1
        end; return 0
        """
        if bool(redis_client.eval(lua_script, 2, res_key, count_key, reservation_id)):
            ot_logger.info(f"COMMIT_RESERVATION ({self.username}): Committed reservation {reservation_id} for {underlying_symbol}.")

    def _release_reservation(self, reservation_id, option_type, underlying_symbol):
        """ Releases a pending reservation on failure. """
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        if redis_client.srem(res_key, reservation_id):
            ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

    def _safe_decr_trade_count(self, option_type):
        """ Safely decrements Redis trade count only if >0. """
        key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

    @transaction.atomic
    def _update_account_trade_count(self, option_type, increment):
        """ Updates DB trade counts atomically with select_for_update. """
        try:
            acc = Account.objects.select_for_update().get(id=self.account.id)
            if option_type == 'CE':
                acc.option_call_trades_today = max(0, acc.option_call_trades_today + increment)
            else:
                acc.option_put_trades_today = max(0, acc.option_put_trades_today + increment)
            acc.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
            self.account = acc
        except Exception as e:
            ot_logger.error(f"UPDATE_DB_COUNT_FAILED ({self.username}): {e}")

    def exit_trade(self, trade, reason="", exit_order_type=None):
        """ Places an exit order (STRICTLY LIMIT) for a trade. *** NO MARKET ORDERS *** """
        lock_key = f"lock:option:exit:{self.account.id}:{trade.id}"
        if not self._acquire_symbol_lock(trade.id, 'exit'):
            ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
            return

        try:
            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            
            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if trade_to_update.status != 'OPEN':
                    ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
                    return
                
                # Use Padded Limit Order for all exits (SL, Target, Auto Square-off)
                is_profit_taking = ("Target" in reason)
                exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=is_profit_taking)
                
                order_id = self._rate_limited_place_order(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
                )

                trade_to_update.status = 'PENDING_EXIT'
                trade_to_update.exit_order_id = order_id
                trade_to_update.exit_chase_count = 1 # Start chase count
                trade_to_update.save()
                
                redis_client.sadd(self.exiting_trades_key, trade.id)
                ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED (LIMIT) for {trade.symbol} ({reason}), Order ID: {order_id}")
            
            fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_to_update.id,), daemon=True)
            fallback_thread.start()
        except AlgoTrade.DoesNotExist:
            ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
            self.open_trades_cache.pop(trade.id, None)
        except Exception as e:
            ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
            redis_client.srem(self.exiting_trades_key, trade.id)
        finally:
            self._release_symbol_lock(trade.id, 'exit')

    def monitor_and_manage_trades(self, live_quotes):
        """ Monitors all open trades for exit conditions. """
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if not open_trades: return

        for trade in open_trades:
            ltp_data = live_quotes.get(trade.symbol)
            if ltp_data and ltp_data['ltp'] > 0:
                self.check_exit_conditions(trade, ltp_data)
        
        self._batch_update_watermarks()

    def check_exit_conditions(self, trade, ltp_data):
        """ Evaluates exit conditions (Target, SL, Trailing SL). """
        ltp = ltp_data.get('ltp', trade.entry_price)
        if ltp <= 0: return

        exit_triggered = False
        reason = ""

        if trade.transaction_type == 'BUY':
            trade.high_water_mark = max(trade.high_water_mark or ltp, ltp)
            target_price = trade.entry_price * (1 + self.account.option_target_percentage / 100)
            stop_loss_price = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
            trailing_stop_loss_price = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)
            
            if ltp >= target_price: exit_triggered = True; reason = "Target Hit"
            elif ltp <= stop_loss_price: exit_triggered = True; reason = "Stop Loss Hit"
            elif ltp <= trailing_stop_loss_price and ltp < trade.high_water_mark: exit_triggered = True; reason = "Trailing SL Hit"
        
        else:  # SELL
            trade.low_water_mark = min(trade.low_water_mark or ltp, ltp)
            target_price = trade.entry_price * (1 - self.account.option_target_percentage / 100)
            stop_loss_price = trade.entry_price * (1 + self.account.option_sl_percentage / 100)
            trailing_stop_loss_price = trade.low_water_mark * (1 + self.account.option_trailing_sl_percentage / 100)

            if ltp <= target_price: exit_triggered = True; reason = "Target Hit"
            elif ltp >= stop_loss_price: exit_triggered = True; reason = "Stop Loss Hit"
            elif ltp >= trailing_stop_loss_price and ltp > trade.low_water_mark: exit_triggered = True; reason = "Trailing SL Hit"
            
        if exit_triggered:
            self.exit_trade(trade, reason)


    def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
        """ Scans for new BUY (CE) or SELL (PE) signals. """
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

        # Handle CE (BUY) signals
        if now_time >= self.account.option_call_start_time and call_trades_today < self.account.option_max_call_trades:
            gainers = self._get_redis_json('fno_gainers', [])
            call_candidates = self._filter_candidates(gainers, 'CE')
            for stock in call_candidates:
                symbol = stock.get('symbol')
                if not symbol or symbol not in fno_stocks or symbol in traded_today: continue
                data = live_ohlc_data.get(symbol)
                if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']): continue
                
                open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)

                if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD: continue
                open_low_diff_ok = ((open_price - low) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT if open_price > 0 else False

                # if (open_price == low or open_low_diff_ok) and ltp >= high and volume > 4000:
                if volume > 4000 and ltp>200:
                    limits = circuit_limits.get(symbol, {}); upper_limit = limits.get('upper', float('inf'))
                    if ltp >= upper_limit: continue
                    data['symbol'] = symbol
                    self.initiate_trade(data, 'CE')

        # Handle PE (SELL) signals
        if now_time >= self.account.option_put_start_time and put_trades_today < self.account.option_max_put_trades:
            losers = self._get_redis_json('fno_losers', [])
            put_candidates = self._filter_candidates(losers, 'PE')
            for stock in put_candidates:
                symbol = stock.get('symbol')
                if not symbol or symbol not in fno_stocks or symbol in traded_today: continue
                data = live_ohlc_data.get(symbol)
                if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']): continue
                
                open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)

                if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD: continue
                open_high_diff_ok = ((high - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT if open_price > 0 else False

                if (open_price == high or open_high_diff_ok) and ltp <= low and volume > 3000:
                    limits = circuit_limits.get(symbol, {}); lower_limit = limits.get('lower', float('-inf'))
                    if ltp <= lower_limit: continue
                    data['symbol'] = symbol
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
        monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
        if not redis_client.sadd(monitored_key, underlying_symbol):
            self._release_symbol_lock(underlying_symbol, 'entry'); return

        try:
            reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
            if not reservation_id: raise ValueError("Failed to reserve trade slot.")

            option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
            if not option_symbol: raise ValueError("Could not find a suitable option contract.")

            quantity = lot_size * self.account.option_lots
            if not self._check_liquidity(option_symbol, quantity): raise ValueError("Liquidity check failed.")

            if self.account.option_max_lot_size_limit > 0 and lot_size > self.account.option_max_lot_size_limit:
                ot_logger.warning(f"INITIATE_TRADE ({self.username}): Lot size ({lot_size}) exceeds user limit.")
                return

            limit_price = self._get_initial_entry_price(option_symbol) # LTP + 0.10
            required_capital = limit_price * quantity 
            if not self._has_sufficient_capital(required_capital, option_symbol): raise ValueError("Insufficient capital.")

            # Create trade record in DB (setting initial chase count to 0)
            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account, symbol=option_symbol, transaction_type='BUY',
                    trade_type='OPTION', quantity=quantity, entry_price=limit_price,
                    status='PENDING_ENTRY', entry_time=timezone.now(),
                    entry_chase_count=0, exit_chase_count=0
                )
                self._update_account_trade_count(option_type, 1)

            # Place the actual order - LIMIT only
            order_id = self._rate_limited_place_order(
                variety=self.kite.VARIETY_REGULAR,
                exchange=self.kite.EXCHANGE_NFO, tradingsymbol=option_symbol, 
                transaction_type=self.kite.TRANSACTION_TYPE_BUY, quantity=quantity, 
                product=self.kite.PRODUCT_MIS, order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
            )

            # Update trade with order ID and set chase count to 1 (first attempt)
            with transaction.atomic():
                trade.entry_order_id = order_id
                trade.entry_chase_count = 1 
                trade.save(update_fields=['entry_order_id', 'entry_chase_count'])

            self._commit_reservation(reservation_id, option_type, underlying_symbol)
            reservation_id = None

            redis_client.sadd(self.traded_symbols_key, underlying_symbol)
            ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Initial Limit (LTP+0.10) placed.")

            # Fallback 1s poll
            time.sleep(1)
            try:
                order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
                last_order = order_history[-1] if order_history else None
                if last_order and last_order.get('status') == 'COMPLETE':
                    self._reconcile_entry_from_event(trade.id, last_order)
                elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
                    self._chase_stuck_entry(trade, last_order)
            except Exception: pass

        except (ValueError, OrderException, GeneralException) as e:
            trade_id_info = f" (DB ID: {trade.id})" if trade and trade.id else ""
            ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
            if trade and trade.id:
                trade.status = 'FAILED'
                trade.save()
            self._update_account_trade_count(option_type, -1)
        finally:
            if reservation_id: self._release_reservation(reservation_id, option_type, underlying_symbol)
            redis_client.srem(monitored_key, underlying_symbol)
            self._release_symbol_lock(underlying_symbol, 'entry')


    def _check_liquidity(self, symbol, quantity_needed):
        """ Pre-trade liquidity check. """
        try:
            live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
            depth = live_ohlc_data.get(symbol, {}).get('depth', {})

            bids = depth.get('buy', []); asks = depth.get('sell', [])
            if not bids or not asks:
                ltp = live_ohlc_data.get(symbol, {}).get('ltp', 0)
                return ltp > 0

            best_bid = bids[0]['price']; best_ask = asks[0]['price']
            spread = (best_ask - best_bid) / best_bid if best_bid > 0 else float('inf')

            if spread > 0.05: return False

            total_ask_quantity = sum(item['quantity'] for item in asks[:5])
            if total_ask_quantity < quantity_needed: return False

            return True
        except Exception as e:
            ot_logger.error(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol} with error: {e}")
            return False

    def _get_exit_limit_price(self, symbol, is_profit_taking):
        """ Calculates padded limit price for exit orders (buy-side depth). """
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data')
        market_depth = live_ohlc_data.get(symbol, {}).get('depth', {}).get('buy')

        if not market_depth or not market_depth[0].get('price'):
            raise ValueError(f"Illiquid contract on exit: {symbol}")

        best_bid_price = market_depth[0]['price']

        if is_profit_taking:
            # More aggressive reduction to ensure fill
            padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
        else:
            # Slightly less aggressive reduction on stop loss (still padded)
            padded_price = best_bid_price * (1 - (ORDER_PADDING_PCT / 2)) 

        price = round_to_tick(padded_price)
        return price

    def _batch_update_watermarks(self):
        """ Batches DB updates for high/low watermarks every 5 seconds. """
        if time.time() - self.last_watermark_update_time > 5:
            trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
            if trades_to_update:
                try:
                    AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
                    self.last_watermark_update_time = time.time()
                except Exception as e:
                    ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

    def _get_redis_json(self, key, default=None):
        """ Safely retrieves and parses JSON from Redis. """
        try:
            raw = redis_client.get(key)
            return json.loads(raw) if raw else default
        except (redis.RedisError, json.JSONDecodeError, TypeError):
            return default

    def _get_redis_set(self, key):
        """ Retrieves a Redis set, decoding bytes. """
        try:
            raw_set = redis_client.smembers(key) or set()
            return {s.decode('utf-8') if isinstance(s, bytes) else s for s in raw_set}
        except redis.RedisError as e:
            ot_logger.error(f"REDIS_SET_ERROR ({self.username}): Failed to fetch set {key}: {e}")
            return set()

    def _filter_candidates(self, candidates, option_type):
        """
        Filters signal candidates by sector (if enabled) and change threshold.
        Prioritizes top sectors for better signal quality.
        """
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


# Utility function used by _subscribe_open_trade_token
def safe_int(x, default=None):
    """
    Safely converts input to an integer, handling strings/floats with fallbacks.
    Used for token conversion to ensure WebSocket compatibility.
    """
    try:
        return int(x)
    except Exception:
        try:
            return int(float(x))
        except Exception:
            return default