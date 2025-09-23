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
# AUTO_SQUARE_OFF_TIME = dt_time(15, 10)
# ORDER_PADDING_PCT = 0.05 # 5% padding for aggressive limit orders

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
        
#         structured_instruments = {}
#         for inst in nfo_list:
#             if 'expiry' in inst and isinstance(inst['expiry'], date):
#                 inst['expiry'] = inst['expiry'].isoformat()
            
#             underlying = inst.get('name')
#             if underlying:
#                 if underlying not in structured_instruments:
#                     structured_instruments[underlying] = []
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

#         today_str = datetime.now(IST).date().isoformat()
#         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
#         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
#         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
#         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
#         self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
#         self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
#         self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
#         self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
        
#         # Redis Pub/Sub for real-time order updates
#         self.redis_pubsub = redis_client.pubsub()
#         self.order_update_channel = f"order_updates:{self.account.id}"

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
            
#             ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready.")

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
#                 self.nfo_lookup_map = {
#                     inst['tradingsymbol']: inst
#                     for V in self.nfo_instruments.values()
#                     for inst in V
#                 }
#                 ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
#                 return True
#             else:
#                 ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
#                 return False
#         except Exception as e:
#             ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
#             return False

#     def _listen_for_order_updates(self):
#         """
#         Runs in a separate thread, listening to Redis Pub/Sub for real-time
#         order updates from the WebSocket and triggering instant reconciliation.
#         """
#         try:
#             self.redis_pubsub.subscribe(self.order_update_channel)
#             ot_logger.info(f"PUBSUB ({self.username}): Subscribed to '{self.order_update_channel}' for order updates.")
#             for message in self.redis_pubsub.listen():
#                 if message['type'] == 'message':
#                     order_data = json.loads(message['data'])
#                     order_id = order_data.get('order_id')
#                     ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id}: {order_data}")
                    
#                     trade_to_reconcile = next((t for t in self.open_trades_cache.values() if t.entry_order_id == order_id or t.exit_order_id == order_id), None)
                    
#                     if trade_to_reconcile:
#                         if trade_to_reconcile.status == 'PENDING_ENTRY':
#                             self._reconcile_entry(trade_to_reconcile.id)
#                         elif trade_to_reconcile.status == 'PENDING_EXIT':
#                             self._reconcile_exit(trade_to_reconcile.id)
#         except Exception as e:
#             ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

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
#                 is_trading_time = self.account.option_trading_start_time <= now_ist.time() <= dt_time(15, 30)
#                 is_trading_day = now_ist.weekday() < 5

#                 if is_trading_day and is_trading_time:
#                     self.reconcile_all_trades()
                    
#                     live_quotes = {}
#                     open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#                     if open_trades:
#                         try:
#                             symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
#                             live_quotes = self.kite.quote(symbols_to_check)
#                         except Exception as e:
#                             ot_logger.warning(f"RUN_LOOP ({self.username}): Could not fetch batch LTP for {len(open_trades)} trades: {e}.")
#                             time.sleep(0.5)
#                             continue
                            
#                     self.check_for_expiry_day_exit()
#                     self.auto_square_off()
#                     self.check_portfolio_pnl(live_quotes)
#                     self.monitor_and_manage_trades(live_quotes)

#                     if now_ist.time() <= self.account.option_trading_end_time:
#                         live_ohlc_data = self._get_redis_json('live_ohlc_data')
#                         circuit_limits = self._get_redis_json('circuit_limits', {})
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
        
#     def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
#         # live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
#         fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
#         traded_today = self._get_redis_set(self.traded_symbols_key)
#         now_time = datetime.now(IST).time()
        
#         LONG_PCT_THRESHOLD = 0.002
#         SHORT_PCT_THRESHOLD = -0.002
#         OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008  # 0.08%

#         if now_time >= self.account.option_call_start_time:
#             gainers = self._get_redis_json('top_gainers', [])
#             logger.info(f"SCAN_SIGNALS for call option not filtered ({self.username}): Retrieved {len(gainers)} top gainers from Redis.")
#             call_candidates = self._filter_candidates(gainers, 'CE')
#             logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Found {len(call_candidates)} call candidates from top gainers.")
#             for stock in call_candidates:
#                 symbol = stock.get('symbol')
#                 if not symbol:
#                     continue

#                 if symbol in fno_stocks and symbol not in traded_today:
#                     data = live_ohlc_data.get(symbol)
#                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']):
#                         continue
                    
#                     open_price = data.get('open', 0)
#                     ltp = data.get('ltp', 0)

#                     # New condition for Call trades (must move at least LONG_PCT_THRESHOLD from open)
#                     if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD:
#                         continue

#                     # NEW: Strict open-vs-low tolerance check (open - low)/open <= OPEN_LOW_HIGH_MAX_DIFF_PCT
#                     open_low_diff_ok = False
#                     if open_price > 0:
#                         try:
#                             open_low_diff_ok = ((open_price - data.get('low', open_price)) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
#                         except Exception:
#                             open_low_diff_ok = False

#                     # Original breakout checks plus new tolerance
#                     if (data['open'] == data['low'] or open_low_diff_ok) and data['ltp'] >= data['high'] and data['volume'] > 2500:
#                         limits = circuit_limits.get(symbol, {})
#                         if data['ltp'] >= limits.get('upper', float('inf')):
#                             continue
                        
#                         data['symbol'] = symbol
#                         self.initiate_trade(data, 'CE')

#         if now_time >= self.account.option_put_start_time:
#             losers = self._get_redis_json('top_losers', [])
#             put_candidates = self._filter_candidates(losers, 'PE')
#             logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Found {len(put_candidates)} put candidates from top losers.")
#             for stock in put_candidates:
#                 symbol = stock.get('symbol')
#                 if not symbol:
#                     continue

#                 if symbol in fno_stocks and symbol not in traded_today:
#                     data = live_ohlc_data.get(symbol)
#                     if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']):
#                         continue
                    
#                     open_price = data.get('open', 0)
#                     ltp = data.get('ltp', 0)

#                     # New condition for Put trades (must move at least SHORT_PCT_THRESHOLD from open)
#                     if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD:
#                         continue

#                     # NEW: Strict open-vs-high tolerance check (high - open)/open <= OPEN_LOW_HIGH_MAX_DIFF_PCT
#                     open_high_diff_ok = False
#                     if open_price > 0:
#                         try:
#                             open_high_diff_ok = ((data.get('high', open_price) - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
#                         except Exception:
#                             open_high_diff_ok = False

#                     # Original breakdown checks plus new tolerance
#                     if (data['open'] == data['high'] or open_high_diff_ok) and data['ltp'] <= data['low'] and data['volume'] > 2500:
#                         limits = circuit_limits.get(symbol, {})
#                         if data['ltp'] <= limits.get('lower', -float('inf')):
#                             continue
                            
#                         data['symbol'] = symbol
#                         self.initiate_trade(data, 'PE')

#     def _check_liquidity(self, symbol, quantity_needed):
#         """
#         Performs a pre-trade check for liquidity based on spread and depth.
#         Returns True if liquid enough, False otherwise.
#         """
#         try:
#             depth = self.kite.quote(f"NFO:{symbol}")[f"NFO:{symbol}"].get('depth', {})
#             bids = depth.get('buy', [])
#             asks = depth.get('sell', [])

#             if not bids or not asks:
#                 ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. No bids or asks found.")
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

#     def initiate_trade(self, stock_data, option_type):
#         """Places a new option trade after all conditions are met."""
#         underlying_symbol = stock_data['symbol']
#         ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")
#         reservation_id = None
#         trade = None
        
#         # Atomically claim the symbol to prevent multiple threads from trading it
#         monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
#         if not redis_client.sadd(monitored_key, underlying_symbol):
#             ot_logger.info(f"INITIATE_TRADE ({self.username}): {underlying_symbol} is already being monitored. Skipping.")
#             return

#         try:
#             reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
#             if not reservation_id:
#                 return 

#             option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
#             if not option_symbol:
#                 raise ValueError("Could not find a suitable option contract.")
            
#             quantity = lot_size * self.account.option_lots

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
            
#             trade.entry_order_id = order_id
#             trade.save(update_fields=['entry_order_id'])
            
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

#     def monitor_and_manage_trades(self, live_quotes):
#         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         if not open_trades:
#             return

#         for trade in open_trades:
#             ltp_data = live_quotes.get(f"NFO:{trade.symbol}")
#             if ltp_data and ltp_data['last_price'] > 0:
#                 self.check_exit_conditions(trade, ltp_data)
        
#         self._batch_update_watermarks()

#     def exit_trade(self, trade, reason, exit_order_type):
#         """
#         Places an exit order for a trade using the specified order type.
#         """
#         ot_logger.info(f"EXIT_TRADE ({self.username}): Attempting to exit trade ID {trade.id} for {trade.symbol}. Reason: {reason}, Order Type: {exit_order_type}")
#         lock_key = f"option_exit_lock:{trade.id}"
#         if not redis_client.set(lock_key, 'locked', nx=True, ex=60):
#             ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
#             return

#         try:
#             with transaction.atomic():
#                 trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
#                 if trade_to_update.status != 'OPEN':
#                     ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
#                     redis_client.delete(lock_key)
#                     return
                
#                 price = None
#                 if exit_order_type == self.kite.ORDER_TYPE_LIMIT:
#                     price = self._get_exit_limit_price(trade.symbol, is_profit_taking=True)
#                 elif exit_order_type == self.kite.ORDER_TYPE_MARKET:
#                     pass
#                 else:
#                     price = self._get_exit_limit_price(trade.symbol, is_profit_taking=False)
#                     exit_order_type = self.kite.ORDER_TYPE_LIMIT

#                 ot_logger.info(f"EXIT_TRADE ({self.username}): Placing {exit_order_type} order for {trade.quantity} of {trade.symbol} @ {price}.")
#                 order_id = self.place_order_with_retry(
#                     exchange=self.kite.EXCHANGE_NFO,
#                     tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_SELL,
#                     quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                     order_type=exit_order_type, price=price
#                 )
                
#                 trade_to_update.status = 'PENDING_EXIT'
#                 trade_to_update.exit_order_id = order_id
#                 trade_to_update.save(update_fields=['status', 'exit_order_id'])
            
#             self.open_trades_cache[trade.id] = trade_to_update
#             ot_logger.info(f"OPTIONS_EXIT_PLACED ({self.username}): For {trade.symbol} due to {reason}. Order ID: {order_id}, Type: {exit_order_type}")
#         except (AlgoTrade.DoesNotExist, OrderException, GeneralException) as e:
#             ot_logger.error(f"EXIT_TRADE_FAILED ({self.username}): For {trade.symbol}. Reason: {e}")
#             redis_client.delete(lock_key)

#     def reconcile_all_trades(self):
#         self._reconcile_failed_placements()
        
#         pending_trades = AlgoTrade.objects.filter(
#             account=self.account, status__in=['PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION'
#         )
#         for trade in pending_trades:
#             try:
#                 if trade.status == 'PENDING_ENTRY':
#                     self._reconcile_entry(trade.id)
#                 elif trade.status == 'PENDING_EXIT':
#                     self._reconcile_exit(trade.id)
#             except Exception as e:
#                 ot_logger.error(f"RECONCILE ({self.username}): Error for trade {trade.id}: {e}")

#     @transaction.atomic
#     def _reconcile_entry(self, trade_id):
#         trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#         order_history = self.kite.order_history(trade.entry_order_id)
#         if not order_history: return

#         last_order = order_history[-1]
        
#         if last_order['status'] == 'COMPLETE':
#             filled_quantity = last_order.get('filled_quantity', 0)
#             if filled_quantity > 0:
#                 trade.status = 'OPEN'
#                 trade.entry_price = last_order['average_price']
#                 trade.high_water_mark = trade.entry_price
#                 trade.low_water_mark = trade.entry_price
                
#                 if filled_quantity < trade.quantity:
#                     unfilled = trade.quantity - filled_quantity
#                     refund = trade.entry_price * unfilled
#                     redis_client.incrbyfloat(self.wallet_key, float(refund))
#                     trade.quantity = filled_quantity
                
#                 trade.save()
#                 self.open_trades_cache[trade.id] = trade
#                 executed_capital = trade.entry_price * filled_quantity
#                 redis_client.incrbyfloat(self.wallet_key, -float(executed_capital))
#             else:
#                 trade.status = 'FAILED'
#                 trade.save()
#                 self._update_account_trade_count('CE' if 'CE' in trade.symbol else 'PE', -1)
        
#         elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#             trade.status = 'FAILED'
#             trade.save()
#             self._update_account_trade_count('CE' if 'CE' in trade.symbol else 'PE', -1)
        
#         elif last_order['status'] == 'OPEN':
#             self._chase_order(trade, 'ENTRY')

#     @transaction.atomic
#     def _reconcile_exit(self, trade_id):
#         trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
#         order_history = self.kite.order_history(trade.exit_order_id)
#         if not order_history: return

#         last_order = order_history[-1]
        
#         if last_order['status'] == 'COMPLETE':
#             trade.status = 'CLOSED'
#             trade.exit_price = last_order['average_price']
#             trade.exit_time = timezone.now()
#             pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#             trade.pnl = pnl
#             trade.save()
            
#             redis_client.incrbyfloat(self.daily_pnl_key, pnl)
            
#             self.open_trades_cache.pop(trade.id, None)
#             returned_capital = trade.exit_price * trade.quantity
#             redis_client.incrbyfloat(self.wallet_key, float(returned_capital))
#             redis_client.delete(f"option_exit_lock:{trade.id}")

#         elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#             trade.status = 'OPEN'
#             trade.exit_order_id = None
#             trade.save()
#             self.open_trades_cache[trade.id] = trade
#             redis_client.delete(f"option_exit_lock:{trade.id}")
        
#         elif last_order['status'] == 'OPEN':
#             self._chase_order(trade, 'EXIT')

#     def _reconcile_failed_placements(self):
#         ot_logger.debug(f"RECONCILE_FAILED_PLACEMENTS ({self.username}): Checking for trades stuck in PENDING_ENTRY without order ID.")
#         time_threshold = timezone.now() - timedelta(seconds=30)
#         failed_placements = AlgoTrade.objects.filter(
#             account=self.account, status='PENDING_ENTRY', trade_type='OPTION', 
#             entry_order_id__isnull=True, entry_time__lt=time_threshold
#         )
#         for trade in failed_placements:
#             ot_logger.warning(f"RECONCILED_TO_FAILED ({self.username}): Found trade {trade.id} without order_id. Marking as FAILED.")
#             trade.status = 'FAILED'
#             trade.save()
#             option_type = 'CE' if 'CE' in trade.symbol else 'PE'
#             self._safe_decr_trade_count(option_type)
#             self._update_account_trade_count(option_type, -1)

#     def _chase_order(self, trade, order_type):
#         order_id = trade.entry_order_id if order_type == 'ENTRY' else trade.exit_order_id
#         if not order_id: return
#         ot_logger.info(f"CHASE ({self.username}): Chasing {order_type} order {order_id} for trade {trade.id} ({trade.symbol}).")

#         try:
#             history = self.kite.order_history(order_id)
#             if not history or history[-1]['status'] != 'OPEN':
#                 ot_logger.info(f"CHASE ({self.username}): Order {order_id} is no longer OPEN ({history[-1]['status'] if history else 'NO_HISTORY'}). Halting chase.")
#                 return
#         except Exception:
#             ot_logger.error(f"CHASE ({self.username}): Could not fetch order history for {order_id}.")
#             return

#         chase_key = f"option_chase:{order_type}:{trade.id}"
#         chase_count = int(redis_client.get(chase_key) or 0)
#         ot_logger.info(f"CHASE ({self.username}): Chase count for trade {trade.id} is {chase_count}.")

#         if chase_count >= MAX_CHASES:
#             ot_logger.error(f"CHASE_FAILED ({self.username}): Max chase attempts for {trade.symbol}. Marking trade as FAILED.")
#             if order_type == 'EXIT':
#                 ot_logger.warning(f"CHASE_FAILED ({self.username}): Exiting {trade.symbol} with a market order after max chases.")
#                 self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
#                 self.exit_trade(trade, "Forced Market Exit (Max Chases)", exit_order_type=self.kite.ORDER_TYPE_MARKET)
#             else: # ENTRY order
#                 with transaction.atomic():
#                     trade.status = 'FAILED'
#                     option_type = 'CE' if 'CE' in trade.symbol else 'PE'
#                     self._safe_decr_trade_count(option_type)
#                     self._update_account_trade_count(option_type, -1)
#                     trade.save()
#             redis_client.delete(chase_key)
#             return

#         try:
#             ot_logger.info(f"CHASE ({self.username}): Attempting to cancel order {order_id}.")
#             self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
#             time.sleep(0.5)
            
#             final_history = self.kite.order_history(order_id)
#             final_status = final_history[-1]['status'] if final_history else 'UNKNOWN'

#             if final_status == 'CANCELLED':
#                 ot_logger.info(f"CHASE ({self.username}): Confirmed cancellation for {order_id}. Replacing order.")
#                 if order_type == 'ENTRY':
#                     price = self._get_entry_limit_price(trade.symbol)
#                     new_id = self.place_order_with_retry(
#                         transaction_type=self.kite.TRANSACTION_TYPE_BUY, price=price,
#                         tradingsymbol=trade.symbol, quantity=trade.quantity,
#                         exchange=self.kite.EXCHANGE_NFO, product=self.kite.PRODUCT_MIS,
#                         order_type=self.kite.ORDER_TYPE_LIMIT
#                     )
#                     with transaction.atomic():
#                         trade.entry_order_id = new_id
#                         trade.save()
#                 else: # EXIT
#                     price = self._get_exit_limit_price(trade.symbol, is_profit_taking=False) # Use padded price for chasing a stop-loss
#                     new_id = self.place_order_with_retry(
#                         transaction_type=self.kite.TRANSACTION_TYPE_SELL, price=price,
#                         tradingsymbol=trade.symbol, quantity=trade.quantity,
#                         exchange=self.kite.EXCHANGE_NFO, product=self.kite.PRODUCT_MIS,
#                         order_type=self.kite.ORDER_TYPE_LIMIT
#                     )
#                     with transaction.atomic():
#                         trade.exit_order_id = new_id
#                         trade.save()
                
#                 redis_client.incr(chase_key)
#                 redis_client.expire(chase_key, 3600)
#                 ot_logger.info(f"CHASE_REPLACED ({self.username}): Replaced order for {trade.symbol}. New ID: {new_id}")

#             elif final_status == 'COMPLETE':
#                 ot_logger.warning(f"CHASE ({self.username}): Order {order_id} filled during chase. No replacement needed.")
#             else:
#                 ot_logger.error(f"CHASE_FAILED ({self.username}): Could not confirm cancellation for {order_id}. Status: {final_status}. Halting chase.")
        
#         except OrderException as e:
#             ot_logger.warning(f"CHASE ({self.username}): Could not cancel order {order_id} (may have already filled): {e}")
#         except Exception as e:
#             ot_logger.error(f"CHASE_ERROR ({self.username}): For {trade.symbol}: {e}")

#     def check_portfolio_pnl(self, live_quotes):
#         if not self.account.option_pnl_exit_enabled or 'PNL_EXIT' in self._get_redis_set(self.limit_reached_key):
#             return

#         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
#         unrealized_pnl = 0
#         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         for trade in open_trades:
#             ltp = live_quotes.get(f"NFO:{trade.symbol}", {}).get('last_price', trade.entry_price)
#             unrealized_pnl += (ltp - trade.entry_price) * trade.quantity

#         total_pnl = realized_pnl + unrealized_pnl
#         profit_target = self.account.option_wallet * (self.account.option_pnl_profit_target / 100)
#         stop_loss = -1 * self.account.option_wallet * (self.account.option_pnl_stop_loss / 100)
#         ot_logger.debug(f"PNL_CHECK ({self.username}): Total PnL: {total_pnl:.2f} (R: {realized_pnl:.2f}, U: {unrealized_pnl:.2f}). Target: {profit_target:.2f}, SL: {stop_loss:.2f}")
        
#         should_exit, reason = False, ""
#         if profit_target > 0 and total_pnl >= profit_target:
#             should_exit, reason = True, f"Daily Profit Target Reached ({profit_target:.2f})"
#         elif stop_loss < 0 and total_pnl <= stop_loss:
#             should_exit, reason = True, f"Daily Stop Loss Reached ({stop_loss:.2f})"

#         if should_exit:
#             ot_logger.warning(f"PNL_EXIT_TRIGGERED ({self.username}): {reason}. Total P&L: {total_pnl:.2f}")
#             redis_client.sadd(self.limit_reached_key, 'PNL_EXIT')
#             self.exit_all_positions(reason)

#     def auto_square_off(self):
#         if datetime.now(IST).time() >= AUTO_SQUARE_OFF_TIME and not redis_client.get(self.squared_off_key):
#             ot_logger.warning(f"AUTO_SQUARE_OFF ({self.username}): Triggering auto square-off for all positions.")
#             self.exit_all_positions("Auto Square-Off")
#             redis_client.set(self.squared_off_key, "1", ex=43200)

#     def check_for_expiry_day_exit(self):
#         today_iso = datetime.now(IST).date().isoformat()
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN':
#                 instrument = self.nfo_lookup_map.get(trade.symbol)
#                 try:
#                     if instrument and instrument.get('expiry') == today_iso:
#                         ot_logger.warning(f"EXPIRY_DAY_EXIT ({self.username}): Exiting {trade.symbol}.")
#                         self.exit_trade(trade, "Expiry Day Exit", exit_order_type=self.kite.ORDER_TYPE_MARKET)
#                 except (KeyError, TypeError):
#                     continue

#     def check_exit_conditions(self, trade, ltp_data):
#         """Checks target, stop-loss, and trailing stop-loss for a single trade."""
#         current_ltp = ltp_data.get('last_price', trade.entry_price)
        
#         trade.high_water_mark = max(trade.high_water_mark, current_ltp)
#         trade.low_water_mark = min(trade.low_water_mark, current_ltp)
        
#         target = trade.entry_price * (1 + self.account.option_target_percentage / 100)
#         stop_loss = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
#         trailing_sl = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)

#         should_exit, reason = False, ""
#         exit_type = None

#         if current_ltp >= target:
#             should_exit, reason = True, f"Target Hit (LTP: {current_ltp} >= Target: {target:.2f})"
#             exit_type = self.kite.ORDER_TYPE_LIMIT
#         elif current_ltp <= stop_loss:
#             should_exit, reason = True, f"Stop Loss Hit (LTP: {current_ltp} <= SL: {stop_loss:.2f})"
#             exit_type = self.kite.ORDER_TYPE_LIMIT
#         elif current_ltp <= trailing_sl:
#             should_exit, reason = True, f"Trailing SL Hit (LTP: {current_ltp} <= TSL: {trailing_sl:.2f})"
#             exit_type = self.kite.ORDER_TYPE_LIMIT
        
#         if should_exit:
#             ot_logger.info(f"CHECK_EXIT ({self.username}): Exit condition MET for {trade.symbol}. {reason}")
#             self.exit_trade(trade, reason, exit_order_type=exit_type)
#         else:
#             ot_logger.debug(f"CHECK_EXIT ({self.username}): No exit conditions met for {trade.symbol}.")

#     def exit_all_positions(self, reason):
#         ot_logger.info(f"EXIT_ALL ({self.username}): Exiting all positions due to: {reason}")
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN':
#                 self.exit_trade(trade, reason, exit_order_type=self.kite.ORDER_TYPE_MARKET)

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
#             redis_client.delete(self.limit_reached_key, self.squared_off_key, self.traded_symbols_key)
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
#         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='OPTION')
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
#         contracts = [c for c in contracts if c['instrument_type'] == option_type]
#         if not contracts:
#             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No {option_type} contracts found for {underlying_symbol}.")
#             return None, None

#         today = datetime.now(IST).date()
#         future_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if date.fromisoformat(c['expiry']) >= today])))
#         if not future_expiries:
#             ot_logger.warning(f"FIND_CONTRACT ({self.username}): No future expiries found for {underlying_symbol}.")
#             return None, None

#         selected_expiry = future_expiries[0]
#         if (selected_expiry - today).days < DAYS_FOR_EXPIRY_ROLLOVER and len(future_expiries) > 1:
#             selected_expiry = future_expiries[1]
#             ot_logger.debug(f"FIND_CONTRACT ({self.username}): Rolled over to next expiry: {selected_expiry.isoformat()}.")
        
#         selected_expiry_str = selected_expiry.isoformat()
#         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
#         strike_step = get_strike_step(ltp)
#         strike_pct = self.account.option_strike_percentage / 100.0
#         target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
#         target_strike = round(target_price / strike_step) * strike_step
#         ot_logger.debug(f"FIND_CONTRACT ({self.username}): Target price: {target_price:.2f}, Target strike: {target_strike:.2f}")

#         best_match = min(contracts_for_expiry, key=lambda c: abs(c['strike'] - target_strike), default=None)
#         if best_match:
#             ot_logger.info(f"FIND_CONTRACT ({self.username}): Best match found: {best_match['tradingsymbol']}")
#             return best_match['tradingsymbol'], best_match['lot_size']
#         else:
#             ot_logger.warning(f"FIND_CONTRACT ({self.username}): Could not find a best match contract.")
#             return None, None

#     def _calculate_order_details(self, option_symbol, lot_size):
#         """
#         NEW: Uses a padded limit order to ensure an aggressive entry.
#         """
#         quote = self.kite.quote(f"NFO:{option_symbol}")
#         market_depth = quote.get(f"NFO:{option_symbol}", {}).get('depth', {}).get('sell')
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

#     def _get_exit_limit_price(self, symbol, is_profit_taking):
#         """
#         NEW: Calculates a padded limit price for exits based on exit type.
#         """
#         quote = self.kite.quote(f"NFO:{symbol}")
#         market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('buy')
        
#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract on exit: {symbol}")
            
#         best_bid_price = market_depth[0]['price']

#         if is_profit_taking:
#             # For profit taking, place a limit order slightly below the best bid for an aggressive fill
#             padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
#         else: # For stop-loss or trailing stop-loss
#             # Place a limit order at the best available bid price to get an instant fill
#             padded_price = best_bid_price
            
#         price = round_to_tick(padded_price)
#         ot_logger.debug(f"GET_EXIT_PRICE ({self.username}): For {symbol}, Best Bid: {best_bid_price}, Padded Limit: {price}")
#         return price

#     def _get_entry_limit_price(self, symbol):
#         """
#         NEW: Uses a padded limit order to ensure an aggressive entry, even during a chase.
#         """
#         quote = self.kite.quote(f"NFO:{symbol}")
#         market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('sell')
        
#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract on entry chase: {symbol}")
            
#         best_ask_price = market_depth[0]['price']
#         padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
#         price = round_to_tick(padded_price)
#         ot_logger.debug(f"GET_ENTRY_PRICE ({self.username}): For {symbol}, Best Ask: {best_ask_price}, Padded Limit: {price}")
#         return price

#     def _batch_update_watermarks(self):
#         if time.time() - self.last_watermark_update_time < 5: return
        
#         trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         if trades_to_update:
#             ot_logger.info(f"WATERMARK_UPDATE ({self.username}): Batch updating high water marks for {len(trades_to_update)} trades.")
#             try:
#                 AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
#                 self.last_watermark_update_time = time.time()
#             except Exception as e:
#                 ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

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
#         """Applies user-defined filters to a list of potential trade candidates."""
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
AUTO_SQUARE_OFF_TIME = dt_time(15, 10)
ORDER_PADDING_PCT = 0.05 # 5% padding for aggressive limit orders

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
        
        structured_instruments = {}
        for inst in nfo_list:
            if 'expiry' in inst and isinstance(inst['expiry'], date):
                inst['expiry'] = inst['expiry'].isoformat()
            
            underlying = inst.get('name')
            if underlying:
                if underlying not in structured_instruments:
                    structured_instruments[underlying] = []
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

        today_str = datetime.now(IST).date().isoformat()
        self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
        self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
        self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
        self.daily_pnl_key = f"option_pnl:{self.account.id}:{today_str}"
        self.reservation_key_ce = f"option_reserved_trades:{self.account.id}:{today_str}:CE"
        self.reservation_key_pe = f"option_reserved_trades:{self.account.id}:{today_str}:PE"
        self.monitored_symbols_key = f"option_monitored_symbols:{self.account.id}:{today_str}"
        
        # Redis Pub/Sub for real-time order updates
        self.redis_pubsub = redis_client.pubsub()
        self.order_update_channel = f"order_updates:{self.account.id}"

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
            
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready.")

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
                self.nfo_lookup_map = {
                    inst['tradingsymbol']: inst
                    for V in self.nfo_instruments.values()
                    for inst in V
                }
                ot_logger.info(f"NFO_LOAD ({self.username}): Successfully loaded and mapped {len(self.nfo_lookup_map)} NFO instruments from cache.")
                return True
            else:
                ot_logger.error(f"NFO_LOAD ({self.username}): NFO instrument cache key 'nfo_instrument_cache' not found in Redis.")
                return False
        except Exception as e:
            ot_logger.exception(f"NFO_LOAD ({self.username}): Failed to load/parse NFO instruments from cache: {e}")
            return False

    def _listen_for_order_updates(self):
        """
        Runs in a separate thread, listening to Redis Pub/Sub for real-time
        order updates from the WebSocket and triggering instant reconciliation.
        """
        try:
            self.redis_pubsub.subscribe(self.order_update_channel)
            ot_logger.info(f"PUBSUB ({self.username}): Subscribed to '{self.order_update_channel}' for order updates.")
            for message in self.redis_pubsub.listen():
                if message['type'] == 'message':
                    order_data = json.loads(message['data'])
                    order_id = order_data.get('order_id')
                    ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id}: {order_data}")
                    
                    trade_to_reconcile = next((t for t in self.open_trades_cache.values() if t.entry_order_id == order_id or t.exit_order_id == order_id), None)
                    
                    if trade_to_reconcile:
                        if trade_to_reconcile.status == 'PENDING_ENTRY':
                            self._reconcile_entry(trade_to_reconcile.id)
                        elif trade_to_reconcile.status == 'PENDING_EXIT':
                            self._reconcile_exit(trade_to_reconcile.id)
        except Exception as e:
            ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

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
                is_trading_time = self.account.option_trading_start_time <= now_ist.time() <= dt_time(15, 30)
                is_trading_day = now_ist.weekday() < 5

                if is_trading_day and is_trading_time:
                    self.reconcile_all_trades()
                    
                    live_quotes = {}
                    open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
                    if open_trades:
                        try:
                            symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
                            live_quotes = self.kite.quote(symbols_to_check)
                        except Exception as e:
                            ot_logger.warning(f"RUN_LOOP ({self.username}): Could not fetch batch LTP for {len(open_trades)} trades: {e}.")
                            time.sleep(0.5)
                            continue
                            
                    self.check_for_expiry_day_exit()
                    self.auto_square_off()
                    self.check_portfolio_pnl(live_quotes)
                    self.monitor_and_manage_trades(live_quotes)

                    if now_ist.time() <= self.account.option_trading_end_time:
                        live_ohlc_data = self._get_redis_json('live_ohlc_data')
                        circuit_limits = self._get_redis_json('circuit_limits', {})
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
        
    def scan_for_new_trade_signals(self, live_ohlc_data, circuit_limits):
        # live_ohlc_data = self._get_redis_json('live_ohlc_data', {})
        fno_stocks = set(getattr(settings, 'SIMULATION_FNO_STOCKS', []))
        traded_today = self._get_redis_set(self.traded_symbols_key)
        now_time = datetime.now(IST).time()
        
        LONG_PCT_THRESHOLD = 0.002
        SHORT_PCT_THRESHOLD = -0.002
        OPEN_LOW_HIGH_MAX_DIFF_PCT = 0.0008  # 0.08%

        if now_time >= self.account.option_call_start_time:
            gainers = self._get_redis_json('top_gainers', [])
            ot_logger.info(f"SCAN_SIGNALS for call option not filtered ({self.username}): Retrieved {len(gainers)} top gainers from Redis.")
            call_candidates = self._filter_candidates(gainers, 'CE')
            ot_logger.info(f"SCAN_SIGNALS for call option trading ({self.username}): Found {len(call_candidates)} call candidates from top gainers.")
            for stock in call_candidates:
                symbol = stock.get('symbol')
                if not symbol:
                    continue

                if symbol in fno_stocks and symbol not in traded_today:
                    data = live_ohlc_data.get(symbol)
                    if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']):
                        continue
                    
                    open_price = data.get('open', 0)
                    ltp = data.get('ltp', 0)

                    # New condition for Call trades (must move at least LONG_PCT_THRESHOLD from open)
                    if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD:
                        continue

                    # NEW: Strict open-vs-low tolerance check (open - low)/open <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                    open_low_diff_ok = False
                    if open_price > 0:
                        try:
                            open_low_diff_ok = ((open_price - data.get('low', open_price)) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                        except Exception:
                            open_low_diff_ok = False

                    # Original breakout checks plus new tolerance
                    if (data['open'] == data['low'] or open_low_diff_ok) and data['ltp'] >= data['high'] and data['volume'] > 2500:
                        limits = circuit_limits.get(symbol, {})
                        if data['ltp'] >= limits.get('upper', float('inf')):
                            continue
                        
                        data['symbol'] = symbol
                        self.initiate_trade(data, 'CE')

        if now_time >= self.account.option_put_start_time:
            losers = self._get_redis_json('top_losers', [])
            put_candidates = self._filter_candidates(losers, 'PE')
            ot_logger.info(f"SCAN_SIGNALS for put option trading ({self.username}): Found {len(put_candidates)} put candidates from top losers.")
            for stock in put_candidates:
                symbol = stock.get('symbol')
                if not symbol:
                    continue

                if symbol in fno_stocks and symbol not in traded_today:
                    data = live_ohlc_data.get(symbol)
                    if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'high', 'low', 'ltp', 'volume']):
                        continue
                    
                    open_price = data.get('open', 0)
                    ltp = data.get('ltp', 0)

                    # New condition for Put trades (must move at least SHORT_PCT_THRESHOLD from open)
                    if open_price > 0 and (ltp - open_price) / open_price > SHORT_PCT_THRESHOLD:
                        continue

                    # NEW: Strict open-vs-high tolerance check (high - open)/open <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                    open_high_diff_ok = False
                    if open_price > 0:
                        try:
                            open_high_diff_ok = ((data.get('high', open_price) - open_price) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT
                        except Exception:
                            open_high_diff_ok = False

                    # Original breakdown checks plus new tolerance
                    if (data['open'] == data['high'] or open_high_diff_ok) and data['ltp'] <= data['low'] and data['volume'] > 2500:
                        limits = circuit_limits.get(symbol, {})
                        if data['ltp'] <= limits.get('lower', -float('inf')):
                            continue
                            
                        data['symbol'] = symbol
                        self.initiate_trade(data, 'PE')

    def _check_liquidity(self, symbol, quantity_needed):
        """
        Performs a pre-trade check for liquidity based on spread and depth.
        Returns True if liquid enough, False otherwise.
        """
        try:
            depth = self.kite.quote(f"NFO:{symbol}")[f"NFO:{symbol}"].get('depth', {})
            bids = depth.get('buy', [])
            asks = depth.get('sell', [])

            if not bids or not asks:
                ot_logger.warning(f"LIQUIDITY_CHECK ({self.username}): FAILED for {symbol}. No bids or asks found.")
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

    def initiate_trade(self, stock_data, option_type):
        """Places a new option trade after all conditions are met."""
        underlying_symbol = stock_data['symbol']
        ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")
        reservation_id = None
        trade = None
        
        # Atomically claim the symbol to prevent multiple threads from trading it
        monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
        if not redis_client.sadd(monitored_key, underlying_symbol):
            ot_logger.info(f"INITIATE_TRADE ({self.username}): {underlying_symbol} is already being monitored. Skipping.")
            return

        try:
            reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
            if not reservation_id:
                return 

            option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
            if not option_symbol:
                raise ValueError("Could not find a suitable option contract.")
            
            quantity = lot_size * self.account.option_lots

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
            
            trade.entry_order_id = order_id
            trade.save(update_fields=['entry_order_id'])
            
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

    def monitor_and_manage_trades(self, live_quotes):
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if not open_trades:
            return

        for trade in open_trades:
            ltp_data = live_quotes.get(f"NFO:{trade.symbol}")
            if ltp_data and ltp_data['last_price'] > 0:
                self.check_exit_conditions(trade, ltp_data)
        
        self._batch_update_watermarks()

    def exit_trade(self, trade, reason, exit_order_type):
        """
        Places an exit order for a trade using the specified order type.
        """
        ot_logger.info(f"EXIT_TRADE ({self.username}): Attempting to exit trade ID {trade.id} for {trade.symbol}. Reason: {reason}, Order Type: {exit_order_type}")
        lock_key = f"option_exit_lock:{trade.id}"
        if not redis_client.set(lock_key, 'locked', nx=True, ex=60):
            ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
            return

        try:
            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if trade_to_update.status != 'OPEN':
                    ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_to_update.status}. Aborting exit.")
                    redis_client.delete(lock_key)
                    return
                
                price = None
                if exit_order_type == self.kite.ORDER_TYPE_LIMIT:
                    price = self._get_exit_limit_price(trade.symbol, is_profit_taking=True)
                elif exit_order_type == self.kite.ORDER_TYPE_MARKET:
                    pass
                else:
                    price = self._get_exit_limit_price(trade.symbol, is_profit_taking=False)
                    exit_order_type = self.kite.ORDER_TYPE_LIMIT

                ot_logger.info(f"EXIT_TRADE ({self.username}): Placing {exit_order_type} order for {trade.quantity} of {trade.symbol} @ {price}.")
                order_id = self.place_order_with_retry(
                    exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_SELL,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=exit_order_type, price=price
                )
                
                trade_to_update.status = 'PENDING_EXIT'
                trade_to_update.exit_order_id = order_id
                trade_to_update.save(update_fields=['status', 'exit_order_id'])
            
            self.open_trades_cache[trade.id] = trade_to_update
            ot_logger.info(f"OPTIONS_EXIT_PLACED ({self.username}): For {trade.symbol} due to {reason}. Order ID: {order_id}, Type: {exit_order_type}")
        except (AlgoTrade.DoesNotExist, OrderException, GeneralException) as e:
            ot_logger.error(f"EXIT_TRADE_FAILED ({self.username}): For {trade.symbol}. Reason: {e}")
            redis_client.delete(lock_key)

    def reconcile_all_trades(self):
        self._reconcile_failed_placements()
        
        pending_trades = AlgoTrade.objects.filter(
            account=self.account, status__in=['PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION'
        )
        for trade in pending_trades:
            try:
                if trade.status == 'PENDING_ENTRY':
                    self._reconcile_entry(trade.id)
                elif trade.status == 'PENDING_EXIT':
                    self._reconcile_exit(trade.id)
            except Exception as e:
                ot_logger.error(f"RECONCILE ({self.username}): Error for trade {trade.id}: {e}")

    @transaction.atomic
    def _reconcile_entry(self, trade_id):
        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
        order_history = self.kite.order_history(trade.entry_order_id)
        if not order_history: return

        last_order = order_history[-1]
        
        if last_order['status'] == 'COMPLETE':
            filled_quantity = last_order.get('filled_quantity', 0)
            if filled_quantity > 0:
                trade.status = 'OPEN'
                trade.entry_price = last_order['average_price']
                trade.high_water_mark = trade.entry_price
                trade.low_water_mark = trade.entry_price
                
                if filled_quantity < trade.quantity:
                    unfilled = trade.quantity - filled_quantity
                    refund = trade.entry_price * unfilled
                    redis_client.incrbyfloat(self.wallet_key, float(refund))
                    trade.quantity = filled_quantity
                
                trade.save()
                self.open_trades_cache[trade.id] = trade
                executed_capital = trade.entry_price * filled_quantity
                redis_client.incrbyfloat(self.wallet_key, -float(executed_capital))
            else:
                trade.status = 'FAILED'
                trade.save()
                self._update_account_trade_count('CE' if 'CE' in trade.symbol else 'PE', -1)
        
        elif last_order['status'] in ['REJECTED', 'CANCELLED']:
            trade.status = 'FAILED'
            trade.save()
            self._update_account_trade_count('CE' if 'CE' in trade.symbol else 'PE', -1)
        
        elif last_order['status'] == 'OPEN':
            self._chase_order(trade, 'ENTRY')

    @transaction.atomic
    def _reconcile_exit(self, trade_id):
        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
        order_history = self.kite.order_history(trade.exit_order_id)
        if not order_history: return

        last_order = order_history[-1]
        
        if last_order['status'] == 'COMPLETE':
            trade.status = 'CLOSED'
            trade.exit_price = last_order['average_price']
            trade.exit_time = timezone.now()
            pnl = (trade.exit_price - trade.entry_price) * trade.quantity
            trade.pnl = pnl
            trade.save()
            
            redis_client.incrbyfloat(self.daily_pnl_key, pnl)
            
            self.open_trades_cache.pop(trade.id, None)
            returned_capital = trade.exit_price * trade.quantity
            redis_client.incrbyfloat(self.wallet_key, float(returned_capital))
            redis_client.delete(f"option_exit_lock:{trade.id}")

        elif last_order['status'] in ['REJECTED', 'CANCELLED']:
            trade.status = 'OPEN'
            trade.exit_order_id = None
            trade.save()
            self.open_trades_cache[trade.id] = trade
            redis_client.delete(f"option_exit_lock:{trade.id}")
        
        elif last_order['status'] == 'OPEN':
            self._chase_order(trade, 'EXIT')

    def _reconcile_failed_placements(self):
        ot_logger.debug(f"RECONCILE_FAILED_PLACEMENTS ({self.username}): Checking for trades stuck in PENDING_ENTRY without order ID.")
        time_threshold = timezone.now() - timedelta(seconds=30)
        failed_placements = AlgoTrade.objects.filter(
            account=self.account, status='PENDING_ENTRY', trade_type='OPTION', 
            entry_order_id__isnull=True, entry_time__lt=time_threshold
        )
        for trade in failed_placements:
            ot_logger.warning(f"RECONCILED_TO_FAILED ({self.username}): Found trade {trade.id} without order_id. Marking as FAILED.")
            trade.status = 'FAILED'
            trade.save()
            option_type = 'CE' if 'CE' in trade.symbol else 'PE'
            self._safe_decr_trade_count(option_type)
            self._update_account_trade_count(option_type, -1)

    def _chase_order(self, trade, order_type):
        order_id = trade.entry_order_id if order_type == 'ENTRY' else trade.exit_order_id
        if not order_id: return
        ot_logger.info(f"CHASE ({self.username}): Chasing {order_type} order {order_id} for trade {trade.id} ({trade.symbol}).")

        try:
            history = self.kite.order_history(order_id)
            if not history or history[-1]['status'] != 'OPEN':
                ot_logger.info(f"CHASE ({self.username}): Order {order_id} is no longer OPEN ({history[-1]['status'] if history else 'NO_HISTORY'}). Halting chase.")
                return
        except Exception:
            ot_logger.error(f"CHASE ({self.username}): Could not fetch order history for {order_id}.")
            return

        chase_key = f"option_chase:{order_type}:{trade.id}"
        chase_count = int(redis_client.get(chase_key) or 0)
        ot_logger.info(f"CHASE ({self.username}): Chase count for trade {trade.id} is {chase_count}.")

        if chase_count >= MAX_CHASES:
            ot_logger.error(f"CHASE_FAILED ({self.username}): Max chase attempts for {trade.symbol}. Marking trade as FAILED.")
            if order_type == 'EXIT':
                ot_logger.warning(f"CHASE_FAILED ({self.username}): Exiting {trade.symbol} with a market order after max chases.")
                self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
                self.exit_trade(trade, "Forced Market Exit (Max Chases)", exit_order_type=self.kite.ORDER_TYPE_MARKET)
            else: # ENTRY order
                with transaction.atomic():
                    trade.status = 'FAILED'
                    option_type = 'CE' if 'CE' in trade.symbol else 'PE'
                    self._safe_decr_trade_count(option_type)
                    self._update_account_trade_count(option_type, -1)
                    trade.save()
            redis_client.delete(chase_key)
            return

        try:
            ot_logger.info(f"CHASE ({self.username}): Attempting to cancel order {order_id}.")
            self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
            time.sleep(0.5)
            
            final_history = self.kite.order_history(order_id)
            final_status = final_history[-1]['status'] if final_history else 'UNKNOWN'

            if final_status == 'CANCELLED':
                ot_logger.info(f"CHASE ({self.username}): Confirmed cancellation for {order_id}. Replacing order.")
                if order_type == 'ENTRY':
                    price = self._get_entry_limit_price(trade.symbol)
                    new_id = self.place_order_with_retry(
                        transaction_type=self.kite.TRANSACTION_TYPE_BUY, price=price,
                        tradingsymbol=trade.symbol, quantity=trade.quantity,
                        exchange=self.kite.EXCHANGE_NFO, product=self.kite.PRODUCT_MIS,
                        order_type=self.kite.ORDER_TYPE_LIMIT
                    )
                    with transaction.atomic():
                        trade.entry_order_id = new_id
                        trade.save()
                else: # EXIT
                    price = self._get_exit_limit_price(trade.symbol, is_profit_taking=False) # Use padded price for chasing a stop-loss
                    new_id = self.place_order_with_retry(
                        transaction_type=self.kite.TRANSACTION_TYPE_SELL, price=price,
                        tradingsymbol=trade.symbol, quantity=trade.quantity,
                        exchange=self.kite.EXCHANGE_NFO, product=self.kite.PRODUCT_MIS,
                        order_type=self.kite.ORDER_TYPE_LIMIT
                    )
                    with transaction.atomic():
                        trade.exit_order_id = new_id
                        trade.save()
                
                redis_client.incr(chase_key)
                redis_client.expire(chase_key, 3600)
                ot_logger.info(f"CHASE_REPLACED ({self.username}): Replaced order for {trade.symbol}. New ID: {new_id}")

            elif final_status == 'COMPLETE':
                ot_logger.warning(f"CHASE ({self.username}): Order {order_id} filled during chase. No replacement needed.")
            else:
                ot_logger.error(f"CHASE_FAILED ({self.username}): Could not confirm cancellation for {order_id}. Status: {final_status}. Halting chase.")
        
        except OrderException as e:
            ot_logger.warning(f"CHASE ({self.username}): Could not cancel order {order_id} (may have already filled): {e}")
        except Exception as e:
            ot_logger.error(f"CHASE_ERROR ({self.username}): For {trade.symbol}: {e}")

    def check_portfolio_pnl(self, live_quotes):
        if not self.account.option_pnl_exit_enabled or 'PNL_EXIT' in self._get_redis_set(self.limit_reached_key):
            return

        realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        unrealized_pnl = 0
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        for trade in open_trades:
            ltp = live_quotes.get(f"NFO:{trade.symbol}", {}).get('last_price', trade.entry_price)
            unrealized_pnl += (ltp - trade.entry_price) * trade.quantity

        total_pnl = realized_pnl + unrealized_pnl
        profit_target = self.account.option_wallet * (self.account.option_pnl_profit_target / 100)
        stop_loss = -1 * self.account.option_wallet * (self.account.option_pnl_stop_loss / 100)
        ot_logger.debug(f"PNL_CHECK ({self.username}): Total PnL: {total_pnl:.2f} (R: {realized_pnl:.2f}, U: {unrealized_pnl:.2f}). Target: {profit_target:.2f}, SL: {stop_loss:.2f}")
        
        should_exit, reason = False, ""
        if profit_target > 0 and total_pnl >= profit_target:
            should_exit, reason = True, f"Daily Profit Target Reached ({profit_target:.2f})"
        elif stop_loss < 0 and total_pnl <= stop_loss:
            should_exit, reason = True, f"Daily Stop Loss Reached ({stop_loss:.2f})"

        if should_exit:
            ot_logger.warning(f"PNL_EXIT_TRIGGERED ({self.username}): {reason}. Total P&L: {total_pnl:.2f}")
            redis_client.sadd(self.limit_reached_key, 'PNL_EXIT')
            self.exit_all_positions(reason)

    def auto_square_off(self):
        if datetime.now(IST).time() >= AUTO_SQUARE_OFF_TIME and not redis_client.get(self.squared_off_key):
            ot_logger.warning(f"AUTO_SQUARE_OFF ({self.username}): Triggering auto square-off for all positions.")
            self.exit_all_positions("Auto Square-Off")
            redis_client.set(self.squared_off_key, "1", ex=43200)

    def check_for_expiry_day_exit(self):
        today_iso = datetime.now(IST).date().isoformat()
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                instrument = self.nfo_lookup_map.get(trade.symbol)
                try:
                    if instrument and instrument.get('expiry') == today_iso:
                        ot_logger.warning(f"EXPIRY_DAY_EXIT ({self.username}): Exiting {trade.symbol}.")
                        self.exit_trade(trade, "Expiry Day Exit", exit_order_type=self.kite.ORDER_TYPE_MARKET)
                except (KeyError, TypeError):
                    continue

    def check_exit_conditions(self, trade, ltp_data):
        """Checks target, stop-loss, and trailing stop-loss for a single trade."""
        current_ltp = ltp_data.get('last_price', trade.entry_price)
        
        trade.high_water_mark = max(trade.high_water_mark, current_ltp)
        trade.low_water_mark = min(trade.low_water_mark, current_ltp)
        
        target = trade.entry_price * (1 + self.account.option_target_percentage / 100)
        stop_loss = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
        trailing_sl = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)

        should_exit, reason = False, ""
        exit_type = None

        if current_ltp >= target:
            should_exit, reason = True, f"Target Hit (LTP: {current_ltp} >= Target: {target:.2f})"
            exit_type = self.kite.ORDER_TYPE_LIMIT
        elif current_ltp <= stop_loss:
            should_exit, reason = True, f"Stop Loss Hit (LTP: {current_ltp} <= SL: {stop_loss:.2f})"
            exit_type = self.kite.ORDER_TYPE_LIMIT
        elif current_ltp <= trailing_sl:
            should_exit, reason = True, f"Trailing SL Hit (LTP: {current_ltp} <= TSL: {trailing_sl:.2f})"
            exit_type = self.kite.ORDER_TYPE_LIMIT
        
        if should_exit:
            ot_logger.info(f"CHECK_EXIT ({self.username}): Exit condition MET for {trade.symbol}. {reason}")
            self.exit_trade(trade, reason, exit_order_type=exit_type)
        else:
            ot_logger.debug(f"CHECK_EXIT ({self.username}): No exit conditions met for {trade.symbol}.")

    def exit_all_positions(self, reason):
        ot_logger.info(f"EXIT_ALL ({self.username}): Exiting all positions due to: {reason}")
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                self.exit_trade(trade, reason, exit_order_type=self.kite.ORDER_TYPE_MARKET)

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
            redis_client.delete(self.limit_reached_key, self.squared_off_key, self.traded_symbols_key)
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
        open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='OPTION')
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
        contracts = [c for c in contracts if c['instrument_type'] == option_type]
        if not contracts:
            ot_logger.warning(f"FIND_CONTRACT ({self.username}): No {option_type} contracts found for {underlying_symbol}.")
            return None, None

        today = datetime.now(IST).date()
        future_expiries = sorted(list(set([date.fromisoformat(c['expiry']) for c in contracts if date.fromisoformat(c['expiry']) >= today])))
        if not future_expiries:
            ot_logger.warning(f"FIND_CONTRACT ({self.username}): No future expiries found for {underlying_symbol}.")
            return None, None

        selected_expiry = future_expiries[0]
        if (selected_expiry - today).days < DAYS_FOR_EXPIRY_ROLLOVER and len(future_expiries) > 1:
            selected_expiry = future_expiries[1]
            ot_logger.debug(f"FIND_CONTRACT ({self.username}): Rolled over to next expiry: {selected_expiry.isoformat()}.")
        
        selected_expiry_str = selected_expiry.isoformat()
        contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry_str]
        strike_step = get_strike_step(ltp)
        strike_pct = self.account.option_strike_percentage / 100.0
        target_price = ltp * (1 + strike_pct if option_type == 'CE' else 1 - strike_pct)
        target_strike = round(target_price / strike_step) * strike_step
        ot_logger.debug(f"FIND_CONTRACT ({self.username}): Target price: {target_price:.2f}, Target strike: {target_strike:.2f}")

        best_match = min(contracts_for_expiry, key=lambda c: abs(c['strike'] - target_strike), default=None)
        if best_match:
            ot_logger.info(f"FIND_CONTRACT ({self.username}): Best match found: {best_match['tradingsymbol']}")
            return best_match['tradingsymbol'], best_match['lot_size']
        else:
            ot_logger.warning(f"FIND_CONTRACT ({self.username}): Could not find a best match contract.")
            return None, None

    def _calculate_order_details(self, option_symbol, lot_size):
        """
        NEW: Uses a padded limit order to ensure an aggressive entry.
        """
        quote = self.kite.quote(f"NFO:{option_symbol}")
        market_depth = quote.get(f"NFO:{option_symbol}", {}).get('depth', {}).get('sell')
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
        count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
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
        count_key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
        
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
        key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{option_type}"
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

    def _get_exit_limit_price(self, symbol, is_profit_taking):
        """
        NEW: Calculates a padded limit price for exits based on exit type.
        """
        quote = self.kite.quote(f"NFO:{symbol}")
        market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('buy')
        
        if not market_depth or not market_depth[0].get('price'):
            raise ValueError(f"Illiquid contract on exit: {symbol}")
            
        best_bid_price = market_depth[0]['price']

        if is_profit_taking:
            # For profit taking, place a limit order slightly below the best bid for an aggressive fill
            padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
        else: # For stop-loss or trailing stop-loss
            # Place a limit order at the best available bid price to get an instant fill
            padded_price = best_bid_price
            
        price = round_to_tick(padded_price)
        ot_logger.debug(f"GET_EXIT_PRICE ({self.username}): For {symbol}, Best Bid: {best_bid_price}, Padded Limit: {price}")
        return price

    def _get_entry_limit_price(self, symbol):
        """
        NEW: Uses a padded limit order to ensure an aggressive entry, even during a chase.
        """
        quote = self.kite.quote(f"NFO:{symbol}")
        market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('sell')
        
        if not market_depth or not market_depth[0].get('price'):
            raise ValueError(f"Illiquid contract on entry chase: {symbol}")
            
        best_ask_price = market_depth[0]['price']
        padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
        price = round_to_tick(padded_price)
        ot_logger.debug(f"GET_ENTRY_PRICE ({self.username}): For {symbol}, Best Ask: {best_ask_price}, Padded Limit: {price}")
        return price

    def _batch_update_watermarks(self):
        if time.time() - self.last_watermark_update_time < 5: return
        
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
        """Applies user-defined filters to a list of potential trade candidates."""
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
