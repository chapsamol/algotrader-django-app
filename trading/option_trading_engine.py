# # trading/option_trading_engine.py

# import logging
# import threading
# import time
# import json
# import pytz
# import math
# from datetime import datetime, date, time as dt_time, timedelta
# from django.conf import settings
# from .models import Account, AlgoTrade
# from .utils import get_kite, get_strike_step, get_redis_connection, round_to_tick
# from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# from kiteconnect.exceptions import TokenException, GeneralException, NetworkException, OrderException
# from django.db import transaction, OperationalError
# from django.utils import timezone

# # --- Logger and Redis Client ---
# ot_logger = logging.getLogger(__name__)
# redis_client = get_redis_connection()

# # --- Constants ---
# CHASE_THRESHOLD_SECONDS = 1
# MAX_CHASES = 3
# # --- NEW: Constant for monthly expiry rollover ---
# DAYS_FOR_EXPIRY_ROLLOVER = 3
# AUTO_SQUARE_OFF_TIME = dt_time(15, 10)

# class OptionsTradingClient:
#     """
#     Manages all live options trading logic for a single user account,
#     with robust error handling, limit order management, and state reconciliation.
#     """
#     def __init__(self, account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.is_running = True
#         self.lock = threading.Lock()
#         self.ist = pytz.timezone('Asia/Kolkata')
#         self.nfo_instruments = []
#         self.open_trades_cache = {}
#         self.last_settings_refresh = time.time()
#         self.last_watermark_update_time = time.time()

#         # --- Redis Keys ---
#         today_str = datetime.now(self.ist).date().isoformat()
#         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
#         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
#         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
#         self.exiting_trades_key = f"option_exiting_trades:{self.account.id}"

#         if not redis_client:
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis client unavailable. Disabling thread.")
#             self.is_running = False
#         elif not all([
#             self.account.option_wallet and self.account.option_wallet > 0,
#             self.account.option_lots and self.account.option_lots > 0,
#             self.account.option_max_total_trades and self.account.option_max_total_trades > 0
#         ]):
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Account has invalid trading configuration (e.g., wallet or limits are zero). Disabling thread.")
#             self.is_running = False

#     # ---------- Helpers (Patched In) ----------

#     def _acquire_symbol_lock(self, symbol, ttl=5):
#         """Acquire a short Redis lock for (account, symbol). Returns True if acquired."""
#         key = f"option_place_lock:{self.account.id}:{symbol}"
#         try:
#             return bool(redis_client.set(key, "1", nx=True, ex=ttl))
#         except Exception:
#             ot_logger.exception(f"OPTIONS ({self.account.user.username}): Redis lock acquisition failed for {symbol}.")
#             return False

#     def _release_symbol_lock(self, symbol):
#         key = f"option_place_lock:{self.account.id}:{symbol}"
#         try:
#             redis_client.delete(key)
#         except Exception:
#             ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to release lock for {symbol}.")

#     def _safe_decr_trade_count(self, option_type):
#         """Atomically decrement trade count but never below 0."""
#         today_str = datetime.now(self.ist).date().isoformat()
#         key = f"option_trade_count:{self.account.id}:{today_str}:{option_type}"
#         lua = """
#         local k = KEYS[1]
#         local cur = tonumber(redis.call('GET', k) or '0')
#         if cur > 0 then
#             redis.call('DECR', k)
#             return 1
#         end
#         return 0
#         """
#         try:
#             redis_client.eval(lua, 1, key)
#         except Exception:
#             ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed safe decr for {key}.")

#     def _cancel_order_if_any(self, order_id):
#         """Best-effort cancel; log outcome. Returns True if either canceled or order likely not present."""
#         if not order_id:
#             return True
#         try:
#             self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Cancelled leftover order {order_id}.")
#             return True
#         except OrderException as oe:
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): Cancel failed for {order_id}: {oe}")
#             return False
#         except Exception:
#             ot_logger.exception(f"OPTIONS ({self.account.user.username}): Unexpected error cancelling {order_id}.")
#             return False

#     def initialize(self):
#         """Prepares the client for trading. Returns (True, "") on success, (False, reason) on failure."""
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Initializing engine...")
#         try:
#             if not self.kite:
#                 reason = "Kite client is missing or failed to initialize in get_kite()"
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): {reason}")
#                 return False, reason

#             try:
#                 self.nfo_instruments = self.kite.instruments("NFO")
#             except Exception as e:
#                 reason = f"kite.instruments('NFO') raised an exception: {e}"
#                 ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
#                 return False, reason

#             if not self.nfo_instruments:
#                 reason = "kite.instruments('NFO') returned an empty list."
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): {reason}")
#                 return False, reason
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Fetched {len(self.nfo_instruments)} NFO instruments.")

#             try:
#                 self._sync_option_trade_counts_from_db()
#             except Exception as e:
#                 reason = f"_sync_option_trade_counts_from_db failed: {e}"
#                 ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
#                 return False, reason

#             try:
#                 self.load_open_trades()
#             except Exception as e:
#                 reason = f"load_open_trades failed: {e}"
#                 ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
#                 return False, reason

#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Initialization complete.")
#             return True, ""
#         except Exception as e:
#             ot_logger.exception(f"OPTIONS ({self.account.user.username}): A critical and unexpected error occurred during initialization: {e}")
#             return False, str(e)

#     def _sync_option_trade_counts_from_db(self):
#         """Syncs daily option trade counts from the database to Redis on startup for persistence."""
#         today_in_india = datetime.now(self.ist).date()
#         self.account.refresh_from_db()

#         if self.account.option_last_trade_date != today_in_india:
#             self.account.option_last_trade_date = today_in_india
#             self.account.option_call_trades_today = 0
#             self.account.option_put_trades_today = 0
#             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
#             redis_client.delete(self.limit_reached_key)
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): New day. Resetting persistent option trade counts.")
        
#         pipe = redis_client.pipeline()
#         pipe.set(f"option_trade_count:{self.account.id}:{today_in_india.isoformat()}:CE", self.account.option_call_trades_today)
#         pipe.set(f"option_trade_count:{self.account.id}:{today_in_india.isoformat()}:PE", self.account.option_put_trades_today)
#         pipe.setnx(self.wallet_key, self.account.option_wallet)
#         pipe.expire(self.wallet_key, 86400)
#         pipe.execute()
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Synced option counts from DB (CALL: {self.account.option_call_trades_today}, PUT: {self.account.option_put_trades_today}).")

#     def load_open_trades(self):
#         """Loads open option trades from the DB into the cache."""
#         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='OPTION')
#         self.open_trades_cache = {trade.id: trade for trade in open_trades}
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Loaded {len(self.open_trades_cache)} open option trades.")

#     # --- MODIFIED: Integrated monthly contract rollover logic ---
#     def find_option_contract(self, underlying_symbol, ltp, option_type):
#         """Finds the appropriate option contract based on user settings and monthly expiry rollover."""
#         contracts = [i for i in self.nfo_instruments if i['name'] == underlying_symbol and i['instrument_type'] == option_type]
#         if not contracts: 
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): No contracts found for {underlying_symbol} type {option_type}.")
#             return None, None

#         today = datetime.now(self.ist).date()
        
#         # Get all unique future expiries and sort them
#         future_expiries = sorted(list(set(c['expiry'] for c in contracts if c['expiry'] >= today)))

#         if not future_expiries:
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): No future expiries found for {underlying_symbol}.")
#             return None, None

#         # Determine which expiry to use based on rollover logic
#         current_month_expiry = future_expiries[0]
#         days_to_current_expiry = (current_month_expiry - today).days
        
#         selected_expiry = current_month_expiry
#         # If current expiry is too close and a next month expiry exists, roll over.
#         if days_to_current_expiry < DAYS_FOR_EXPIRY_ROLLOVER and len(future_expiries) > 1:
#             selected_expiry = future_expiries[1]
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Current expiry is in {days_to_current_expiry} days. Rolling over to next month's expiry: {selected_expiry}.")
#         else:
#             ot_logger.debug(f"OPTIONS ({self.account.user.username}): Selected current month's expiry: {selected_expiry}.")

#         contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry]
#         if not contracts_for_expiry: 
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): No contracts found for selected expiry {selected_expiry}.")
#             return None, None

#         strike_step = get_strike_step(ltp)
#         percentage_move = self.account.option_strike_percentage / 100.0
#         target_price = ltp * (1 + percentage_move if option_type == 'CE' else 1 - percentage_move)
#         target_strike = round(target_price / strike_step) * strike_step

#         for c in contracts_for_expiry:
#             if c['strike'] == target_strike:
#                 return c['tradingsymbol'], c['lot_size']
        
#         ot_logger.warning(f"OPTIONS ({self.account.user.username}): Could not find exact target strike {target_strike} for {underlying_symbol}.")
#         return None, None

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
#     def place_order_with_retry(self, **kwargs):
#         """Places a broker order with retry logic."""
#         return self.kite.place_order(**kwargs)

#     def check_and_increment_trade_count(self, option_type):
#         """Atomically checks and increments trade count in Redis using a Lua script."""
#         today_str = datetime.now(self.ist).date().isoformat()
#         key = f"option_trade_count:{self.account.id}:{today_str}:{option_type}"
#         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
#         lua_script = """
#         local key = KEYS[1]
#         local max_trades = tonumber(ARGV[1])
#         local count = redis.call('GET', key)
#         count = count and tonumber(count) or 0
#         if count < max_trades then
#             redis.call('INCR', key)
#             return 1
#         end
#         return 0
#         """
#         try:
#             result = redis_client.eval(lua_script, 1, key, max_trades)
#             return bool(result)
#         except redis.exceptions.ConnectionError as e:
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis error checking trade count: {e}")
#             return False

#     def check_and_place_trade(self, stock, option_type):
#         """Safer place: per-symbol redis-lock, cancel order if DB write fails, safe counters."""
#         symbol = stock.get('symbol')
#         if not symbol:
#             return

#         if not self._acquire_symbol_lock(symbol, ttl=5):
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Placement already in progress for {symbol}. Skipping.")
#             return

#         try:
#             try:
#                 limit_flags_bytes = redis_client.smembers(self.limit_reached_key) or set()
#                 limit_flags = {flag.decode() for flag in limit_flags_bytes}
#             except Exception:
#                 limit_flags = set()

#             if 'TOTAL' in limit_flags or option_type in limit_flags or 'PNL_EXIT' in limit_flags:
#                 return

#             if not self.check_and_increment_trade_count(option_type):
#                 ot_logger.warning(f"OPTIONS ({self.account.user.username}): {option_type} trade limit reached.")
#                 redis_client.sadd(self.limit_reached_key, option_type)
#                 return

#             option_symbol, lot_size = self.find_option_contract(symbol, stock.get('ltp'), option_type)
#             if not option_symbol:
#                 self._safe_decr_trade_count(option_type)
#                 return

#             try:
#                 quote = self.kite.quote(f"NFO:{option_symbol}")
#                 market_depth = quote.get(f"NFO:{option_symbol}", {}).get('depth', {}).get('sell')
#                 if not market_depth: raise Exception("No sellers available, option is illiquid.")
#                 ask_price = market_depth[0].get('price')
#                 if not ask_price or ask_price == 0: raise Exception("Ask price is zero.")
#             except Exception as e:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Market depth fetch failed for {option_symbol}: {e}")
#                 self._safe_decr_trade_count(option_type)
#                 return

#             limit_price = round_to_tick(ask_price * 1.01)
#             required_capital = limit_price * lot_size * self.account.option_lots
#             wallet_val = float(redis_client.get(self.wallet_key) or 0)
#             if wallet_val < required_capital:
#                 self._safe_decr_trade_count(option_type)
#                 ot_logger.warning(f"OPTIONS ({self.account.user.username}): Insufficient wallet for {option_symbol}. Required: {required_capital}, available: {wallet_val}")
#                 return

#             quantity = lot_size * self.account.option_lots
#             order_id = None
#             try:
#                 order_id = self.place_order_with_retry(
#                     variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                     tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
#                     quantity=quantity, product=self.kite.PRODUCT_MIS,
#                     order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
#                 )
#             except Exception as e:
#                 ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to place order for {option_symbol}: {e}")
#                 self._safe_decr_trade_count(option_type)
#                 return

#             try:
#                 with transaction.atomic():
#                     AlgoTrade.objects.create(
#                         account=self.account, symbol=option_symbol, transaction_type='BUY',
#                         trade_type='OPTION', quantity=quantity, entry_price=limit_price,
#                         entry_order_id=order_id, status='PENDING_ENTRY', entry_time=timezone.now(),
#                         high_water_mark=limit_price
#                     )
#                     if option_type == 'CE':
#                         self.account.option_call_trades_today += 1
#                     else:
#                         self.account.option_put_trades_today += 1
#                     self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
#             except Exception as db_exc:
#                 ot_logger.exception(f"OPTIONS ({self.account.user.username}): DB create failed after placing order {order_id} for {option_symbol}: {db_exc}")
#                 self._cancel_order_if_any(order_id)
#                 self._safe_decr_trade_count(option_type)
#                 return

#             redis_client.sadd(self.traded_symbols_key, symbol)
#             ot_logger.info(f"OPTIONS ENTRY PLACED ({self.account.user.username}): For {option_symbol}, Order ID: {order_id}")

#         finally:
#             self._release_symbol_lock(symbol)

#     def monitor_open_trades(self):
#         """Monitors all open positions for exit conditions."""
#         if not self.open_trades_cache:
#             return
            
#         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         if not open_trades:
#             return
            
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Monitoring {len(open_trades)} open positions.")
#         symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
        
#         try:
#             quotes = self.kite.ltp(symbols_to_check)
#         except Exception:
#             return

#         for trade in open_trades:
#             ltp_data = quotes.get(f"NFO:{trade.symbol}")
#             if not ltp_data: continue
            
#             current_ltp = ltp_data['last_price']
#             trade.high_water_mark = max(trade.high_water_mark or current_ltp, current_ltp)
            
#             target = trade.entry_price * (1 + self.account.option_target_percentage / 100)
#             stop_loss = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
#             trailing_sl = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)

#             should_exit, reason = False, ""
#             if current_ltp >= target: should_exit, reason = True, "Target Hit"
#             elif current_ltp <= stop_loss: should_exit, reason = True, "Stop Loss Hit"
#             elif current_ltp <= trailing_sl: should_exit, reason = True, "Trailing SL Hit"
            
#             if should_exit:
#                 self.exit_trade(trade, current_ltp, reason)

#     def exit_trade(self, trade, exit_price, reason):
#         """Places a smart limit exit order and marks the trade as PENDING_EXIT."""
#         lock_key = f"option_exit_lock:{trade.id}"
#         if redis_client.set(lock_key, 'locked', nx=True, ex=60):
#             try:
#                 quote = self.kite.quote(f"NFO:{trade.symbol}")
#                 market_depth = quote[f"NFO:{trade.symbol}"]['depth']['buy']
#                 if not market_depth:
#                     raise Exception("No buyers available, option is illiquid.")
                
#                 bid_price = market_depth[0]['price']
#                 limit_price = round_to_tick(bid_price * 0.99)

#                 order_id = self.place_order_with_retry(
#                     variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                     tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_SELL,
#                     quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                     order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
#                 )
                
#                 with transaction.atomic():
#                     trade.status = 'PENDING_EXIT'
#                     trade.exit_order_id = order_id
#                     trade.save()
                
#                 self.open_trades_cache[trade.id] = trade
#                 redis_client.sadd(self.exiting_trades_key, trade.id)
#                 ot_logger.info(f"OPTIONS EXIT PLACED ({self.account.user.username}): For {trade.symbol} due to {reason}.")

#             except Exception as e:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}")
#                 redis_client.delete(lock_key)

#     @transaction.atomic
#     def reconcile_trades(self):
#         """Periodically reconciles PENDING trades, handling fills, failures, and chasing orders."""
#         self._reconcile_pending_entries()
#         self._reconcile_pending_exits()

#     def _reconcile_pending_entries(self):
#         pending_entries = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY', trade_type='OPTION')
#         for trade in pending_entries:
#             try:
#                 order_history = self.kite.order_history(trade.entry_order_id)
#                 if not order_history: continue
                
#                 last_order = order_history[-1]
#                 if last_order['status'] == 'COMPLETE':
#                     trade.status = 'OPEN'
#                     trade.entry_price = last_order['average_price']
#                     trade.high_water_mark = trade.entry_price
#                     trade.save()
#                     self.open_trades_cache[trade.id] = trade
#                     executed_capital = trade.entry_price * trade.quantity
#                     redis_client.incrbyfloat(self.wallet_key, -float(executed_capital))
#                     ot_logger.info(f"OPTIONS RECONCILED ({self.account.user.username}): {trade.symbol} to OPEN.")
#                 elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                     trade.status = 'FAILED'
#                     trade.save()
#                     trade_type_flag = 'CE' if 'CE' in trade.symbol else 'PE'
#                     self._safe_decr_trade_count(trade_type_flag)
#                     ot_logger.warning(f"OPTIONS RECONCILED ({self.account.user.username}): Entry for {trade.symbol} FAILED.")
#                 elif last_order['status'] == 'OPEN':
#                     self._chase_order(trade, 'ENTRY')
#             except Exception as e:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for entry {trade.symbol}: {e}")

#     def _reconcile_pending_exits(self):
#         pending_exits = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT', trade_type='OPTION')
#         for trade in pending_exits:
#             try:
#                 order_history = self.kite.order_history(trade.exit_order_id)
#                 if not order_history: continue

#                 last_order = order_history[-1]
#                 if last_order['status'] == 'COMPLETE':
#                     trade.status = 'CLOSED'
#                     trade.exit_price = last_order['average_price']
#                     trade.exit_time = timezone.now()
#                     trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#                     trade.save()
                    
#                     self.open_trades_cache.pop(trade.id, None)
#                     redis_client.srem(self.exiting_trades_key, trade.id)
#                     redis_client.delete(f"option_exit_lock:{trade.id}")
#                     ot_logger.info(f"OPTIONS RECONCILED ({self.account.user.username}): Exit for {trade.symbol} to CLOSED. PnL: {trade.pnl:.2f}")
#                 elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                     trade.status = 'OPEN'
#                     trade.exit_order_id = None
#                     trade.save()
#                     self.open_trades_cache[trade.id] = trade
#                     redis_client.srem(self.exiting_trades_key, trade.id)
#                     redis_client.delete(f"option_exit_lock:{trade.id}")
#                     ot_logger.warning(f"OPTIONS RECONCILED ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
#                 elif last_order['status'] == 'OPEN':
#                         self._chase_order(trade, 'EXIT')
#             except Exception as e:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for exit {trade.symbol}: {e}")

#     def _chase_order(self, trade, order_type):
#         """Handles the logic for cancelling and replacing a pending order."""
#         placed_time = trade.entry_time if order_type == 'ENTRY' else (trade.updated_at or trade.entry_time)
#         if not placed_time:
#             return
#         time_since_placed = timezone.now() - placed_time
#         if time_since_placed < timedelta(seconds=CHASE_THRESHOLD_SECONDS):
#             return

#         ot_logger.warning(f"OPTIONS ({self.account.user.username}): {order_type} for {trade.symbol} pending >{CHASE_THRESHOLD_SECONDS}s. Chasing order.")
#         chase_key = f"option_chase:{order_type}:{trade.id}"
#         chase_count = int(redis_client.get(chase_key) or 0)

#         if chase_count >= MAX_CHASES:
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Max chase attempts reached for {trade.symbol}. Marking as FAILED.")
#             trade.status = 'FAILED'
#             trade.save()
#             if order_type == 'ENTRY':
#                 trade_type_flag = 'CE' if 'CE' in trade.symbol else 'PE'
#                 self._safe_decr_trade_count(trade_type_flag)
#             return

#         try:
#             current_order_id = trade.entry_order_id if order_type == 'ENTRY' else trade.exit_order_id
#             try:
#                 self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=current_order_id)
#                 ot_logger.info(f"OPTIONS ({self.account.user.username}): Cancelled order {current_order_id} for {trade.symbol}.")
#             except OrderException as oe:
#                 ot_logger.warning(f"OPTIONS ({self.account.user.username}): Cancel failed for {current_order_id}, may be filled: {oe}")
#                 return

#             quote = self.kite.quote(f"NFO:{trade.symbol}")
#             if order_type == 'ENTRY':
#                 market_depth = quote[f"NFO:{trade.symbol}"]['depth']['sell']
#                 if not market_depth: raise Exception("No sellers for replacement.")
#                 new_limit_price = round_to_tick(market_depth[0]['price'] * 1.01)
#                 transaction_type = self.kite.TRANSACTION_TYPE_BUY
#             else: # EXIT
#                 market_depth = quote[f"NFO:{trade.symbol}"]['depth']['buy']
#                 if not market_depth: raise Exception("No buyers for replacement.")
#                 new_limit_price = round_to_tick(market_depth[0]['price'] * 0.99)
#                 transaction_type = self.kite.TRANSACTION_TYPE_SELL

#             new_order_id = self.place_order_with_retry(
#                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
#                 tradingsymbol=trade.symbol, transaction_type=transaction_type,
#                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_LIMIT, price=new_limit_price
#             )

#             with transaction.atomic():
#                 if order_type == 'ENTRY':
#                     trade.entry_order_id = new_order_id
#                     trade.entry_time = timezone.now()
#                 else:
#                     trade.exit_order_id = new_order_id
#                 trade.save()

#             redis_client.incr(chase_key)
#             redis_client.expire(chase_key, 3600)
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Replaced order for {trade.symbol}. New ID: {new_order_id}")

#         except Exception as e:
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Error while chasing order for {trade.symbol}: {e}", exc_info=True)

#     def _batch_update_watermarks(self):
#         """Efficiently saves all watermark updates to the database in a single batch."""
#         trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         if trades_to_update:
#             try:
#                 AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark'])
#             except Exception as e:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Error during batch watermark update: {e}")

#     def _check_portfolio_pnl(self):
#         """Checks total daily P&L against user-defined profit/loss targets."""
#         if not self.account.option_pnl_exit_enabled:
#             return

#         today_start = timezone.make_aware(datetime.combine(date.today(), dt_time.min))
#         closed_trades = AlgoTrade.objects.filter(
#             account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
#         )
#         realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)

#         open_trades_list = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         unrealized_pnl = 0
#         if open_trades_list:
#             symbols = [f"NFO:{t.symbol}" for t in open_trades_list]
#             try:
#                 quotes = self.kite.ltp(symbols)
#                 for trade in open_trades_list:
#                     ltp = quotes.get(f"NFO:{trade.symbol}", {}).get('last_price', trade.entry_price)
#                     unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
#             except Exception:
#                 return

#         total_pnl = realized_pnl + unrealized_pnl
        
#         profit_target = self.account.option_wallet * (self.account.option_pnl_profit_target / 100)
#         stop_loss = -1 * self.account.option_wallet * (self.account.option_pnl_stop_loss / 100)
        
#         should_exit_all, reason = False, ""
#         if total_pnl >= profit_target:
#             should_exit_all, reason = True, f"Daily Profit Target of {profit_target:.2f} Reached"
#         elif total_pnl <= stop_loss:
#             should_exit_all, reason = True, f"Daily Stop Loss of {stop_loss:.2f} Reached"

#         if should_exit_all:
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {total_pnl:.2f}")
#             redis_client.sadd(self.limit_reached_key, 'PNL_EXIT')
#             self._exit_all_positions(reason)

#     def _exit_all_positions(self, reason):
#         """Exits all open option positions."""
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Exiting all positions due to: {reason}")
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN':
#                 self.exit_trade(trade, 0, reason)

#     def _auto_square_off(self):
#         """
#         Checks if it's past the square-off time and exits all open positions
#         if they haven't been squared off already for the day.
#         """
#         now_ist_time = datetime.now(self.ist).time()

#         if now_ist_time >= AUTO_SQUARE_OFF_TIME:
#             if redis_client.get(self.squared_off_key):
#                 return

#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): Auto square-off time reached. Exiting all open positions.")
            
#             self._exit_all_positions("Auto Square-Off")
            
#             redis_client.set(self.squared_off_key, "1", ex=43200)


#     def run(self):
#         """Main run loop for the client."""
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Starting thread.")
        
#         initialized = False
#         while self.is_running:
#             try:
#                 if not initialized:
#                     initialized, reason = self.initialize()
#                     if not initialized:
#                         ot_logger.error(f"OPTIONS ({self.account.user.username}): Initialization failed: {reason}. Retrying in 60 seconds.")
#                         time.sleep(60)
#                         continue
                
#                 if time.time() - self.last_settings_refresh > 60:
#                     self.account.refresh_from_db()
#                     self.last_settings_refresh = time.time()
#                     ot_logger.debug(f"OPTIONS ({self.account.user.username}): Refreshed settings from DB.")

#                 now_ist_time = datetime.now(self.ist).time()
#                 if not (self.account.option_trading_start_time <= now_ist_time <= dt_time(15, 30)):
#                     ot_logger.debug(f"OPTIONS ({self.account.user.username}): Outside trading window. Pausing.")
#                     time.sleep(10)
#                     continue

#                 self._auto_square_off()

#                 self.reconcile_trades()
#                 self._check_portfolio_pnl()

#                 if now_ist_time <= self.account.option_trading_end_time:
#                     live_ohlc_data_raw = redis_client.get('live_ohlc_data')
#                     live_ohlc_data = json.loads(live_ohlc_data_raw) if live_ohlc_data_raw else {}

#                     top_gainers_raw = redis_client.get('top_gainers')
#                     top_losers_raw = redis_client.get('top_losers')
#                     gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
#                     losers = json.loads(top_losers_raw) if top_losers_raw else []

#                     fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
#                     traded_today_bytes = redis_client.smembers(self.traded_symbols_key) or set()
#                     traded_today = {s.decode() if isinstance(s, bytes) else s for s in traded_today_bytes}
                    
#                     ot_logger.debug(f"OPTIONS ({self.account.user.username}): Scanning {len(gainers)} gainers and {len(losers)} losers.")

#                     # --- NEW: Apply advanced filters to gainers and losers before checking breakouts ---
#                     if self.account.option_use_sector_filter:
#                         top_sectors_raw = redis_client.get('top_sectors')
#                         top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
#                         top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.option_top_n_sectors]}
#                         gainers = [g for g in gainers if g.get('sector') in top_gaining_sector_names]

#                         bottom_sectors_raw = redis_client.get('bottom_sectors')
#                         bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
#                         top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.option_top_n_sectors]}
#                         losers = [l for l in losers if l.get('sector') in top_falling_sector_names]

#                     gainers = [g for g in gainers if g['change'] < self.account.option_gainer_change_threshold]
#                     losers = [l for l in losers if l['change'] > self.account.option_loser_change_threshold]


#                     if now_ist_time >= self.account.option_call_start_time:
#                         for stock_candidate in gainers:
#                             symbol = stock_candidate['symbol']
#                             if symbol in fno_stocks and symbol not in traded_today:
#                                 real_time_stock_data = live_ohlc_data.get(symbol)
#                                 if not real_time_stock_data:
#                                     continue
                                
#                                 if real_time_stock_data.get('open') == real_time_stock_data.get('low') and real_time_stock_data.get('ltp') >= real_time_stock_data.get('high'):
#                                     ot_logger.info(f"OPTIONS ({self.account.user.username}): Found CALL candidate: {symbol}")
#                                     self.check_and_place_trade(real_time_stock_data, 'CE')

#                     if now_ist_time >= self.account.option_put_start_time:
#                         for stock_candidate in losers:
#                             symbol = stock_candidate['symbol']
#                             if symbol in fno_stocks and symbol not in traded_today:
#                                 real_time_stock_data = live_ohlc_data.get(symbol)
#                                 if not real_time_stock_data:
#                                     continue
                                
#                                 if real_time_stock_data.get('open') == real_time_stock_data.get('high') and real_time_stock_data.get('ltp') <= real_time_stock_data.get('low'):
#                                     ot_logger.info(f"OPTIONS ({self.account.user.username}): Found PUT candidate: {symbol}")
#                                     self.check_and_place_trade(real_time_stock_data, 'PE')
                
#                 self.monitor_open_trades()

#                 if time.time() - self.last_watermark_update_time > 3:
#                     self._batch_update_watermarks()
#                     self.last_watermark_update_time = time.time()

#             except Exception as e:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Unhandled error in run loop: {e}", exc_info=True)
            
#             time.sleep(1)
        
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Thread stopped.")
# trading/option_trading_engine.py

# trading/option_trading_engine.py

import logging
import threading
import time
import json
import pytz
import math
from datetime import datetime, date, time as dt_time, timedelta
from django.conf import settings
from .models import Account, AlgoTrade
from .utils import get_kite, get_strike_step, get_redis_connection, round_to_tick
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, NetworkException, OrderException
from kiteconnect import KiteTicker
from django.db import transaction, OperationalError
from django.utils import timezone

# --- Logger and Redis Client ---
ot_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Constants ---
CHASE_THRESHOLD_SECONDS = 1
MAX_CHASES = 3
LIQUIDITY_CHECK_TIMEOUT_SECONDS = 1.0
MIN_VOLUME_THRESHOLD = 10
DAYS_FOR_EXPIRY_ROLLOVER = 3
AUTO_SQUARE_OFF_TIME = dt_time(15, 10)


class OptionsTradingClient:
    """
    Manages all live options trading logic for a single user account,
    with robust error handling, limit order management, and state reconciliation.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.is_running = True
        self.lock = threading.Lock()
        self.ist = pytz.timezone('Asia/Kolkata')
        self.nfo_instruments = []
        self.open_trades_cache = {}
        self.last_settings_refresh = time.time()
        self.last_watermark_update_time = time.time()

        # --- Attributes for dedicated liquidity check websocket ---
        self.kws = None
        self.liquidity_data = {}
        self.liquidity_check_complete = threading.Event()

        # --- Redis Keys ---
        today_str = datetime.now(self.ist).date().isoformat()
        self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
        self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
        self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Client initialized with Redis keys for date {today_str}.")

        if not redis_client:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
        elif not all([
            self.account.option_wallet and self.account.option_wallet > 0,
            self.account.option_lots and self.account.option_lots > 0,
            self.account.option_max_total_trades and self.account.option_max_total_trades > 0
        ]):
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Account has invalid trading configuration (e.g., wallet or limits are zero). Disabling thread.")
            self.is_running = False

    # --- Websocket callbacks for liquidity check ---
    def _on_liquidity_ticks(self, ws, ticks):
        """Callback to process ticks for liquidity analysis."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Received {len(ticks)} liquidity ticks.")
        for tick in ticks:
            token = tick['instrument_token']
            depth = tick.get('depth', {})
            best_bid = depth.get('buy', [{}])[0].get('price', 0)
            best_ask = depth.get('sell', [{}])[0].get('price', 0)
            
            if token not in self.liquidity_data:
                self.liquidity_data[token] = {'volume': 0, 'spread': float('inf')}

            self.liquidity_data[token]['volume'] = tick.get('volume_traded', 0)
            if best_bid > 0 and best_ask > 0:
                self.liquidity_data[token]['spread'] = best_ask - best_bid
        
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Updated liquidity data: {self.liquidity_data}")
        if not self.liquidity_check_complete.is_set():
            ot_logger.debug(f"OPTIONS ({self.account.user.username}): Setting liquidity check complete event.")
            self.liquidity_check_complete.set()

    def _on_liquidity_connect(self, ws, response):
        """Callback for successful websocket connection."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Liquidity check websocket connected.")
        tokens_to_sub = list(self.liquidity_data.keys())
        ws.subscribe(tokens_to_sub)
        ws.set_mode(ws.MODE_FULL, tokens_to_sub)
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Subscribed to {len(tokens_to_sub)} tokens for liquidity check.")

    def _on_liquidity_close(self, ws, code, reason):
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Liquidity check websocket closed: {reason}")

    def _on_liquidity_error(self, ws, code, reason):
        ot_logger.error(f"OPTIONS ({self.account.user.username}): Liquidity check websocket error: {code} - {reason}")
        self.liquidity_check_complete.set()

    def _start_liquidity_check(self, tokens):
        """Initializes and starts a dedicated websocket for liquidity."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Starting liquidity check for {len(tokens)} tokens.")
        self.kws = KiteTicker(self.account.api_key, self.account.access_token)
        self.kws.on_ticks = self._on_liquidity_ticks
        self.kws.on_connect = self._on_liquidity_connect
        self.kws.on_close = self._on_liquidity_close
        self.kws.on_error = self._on_liquidity_error
        
        self.liquidity_data = {token: {'volume': 0, 'spread': float('inf')} for token in tokens}
        self.liquidity_check_complete.clear()
        
        self.kws.connect(threaded=True)
        time.sleep(0.5)

    def _stop_liquidity_check(self):
        """Stops the dedicated liquidity websocket."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Stopping liquidity check websocket.")
        if self.kws and self.kws.is_connected():
            self.kws.unsubscribe(list(self.liquidity_data.keys()))
            self.kws.close()
        self.kws = None
        self.liquidity_data = {}

    def _acquire_symbol_lock(self, symbol, ttl=10):
        """Acquire a short Redis lock for (account, symbol). Returns True if acquired."""
        key = f"option_place_lock:{self.account.id}:{symbol}"
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Attempting to acquire lock for {symbol}.")
        try:
            is_acquired = bool(redis_client.set(key, "1", nx=True, ex=ttl))
            if is_acquired:
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Lock acquired for {symbol}.")
            return is_acquired
        except Exception:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Redis lock acquisition failed for {symbol}.")
            return False

    def _release_symbol_lock(self, symbol):
        key = f"option_place_lock:{self.account.id}:{symbol}"
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Releasing lock for {symbol}.")
        try:
            redis_client.delete(key)
        except Exception:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to release lock for {symbol}.")

    def _safe_decr_trade_count(self, option_type):
        """Atomically decrement trade count but never below 0."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Safely decrementing trade count for {option_type}.")
        today_str = datetime.now(self.ist).date().isoformat()
        key = f"option_trade_count:{self.account.id}:{today_str}:{option_type}"
        lua = """
        local k = KEYS[1]
        local cur = tonumber(redis.call('GET', k) or '0')
        if cur > 0 then
            redis.call('DECR', k)
            return 1
        end
        return 0
        """
        try:
            redis_client.eval(lua, 1, key)
        except Exception:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed safe decr for {key}.")

    def _cancel_order_if_any(self, order_id):
        """Best-effort cancel; log outcome. Returns True if order is confirmed not open."""
        if not order_id:
            return True
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Attempting to cancel order {order_id}.")
        try:
            self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Cancelled leftover order {order_id}.")
            return True
        except OrderException as oe:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Cancel failed for {order_id} (may already be filled/closed): {oe}")
            return True
        except Exception:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Unexpected error cancelling {order_id}.")
            return False

    def initialize(self):
        """Prepares the client for trading. Returns (True, "") on success, (False, reason) on failure."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Initializing engine...")
        try:
            if not self.kite:
                reason = "Kite client is missing or failed to initialize in get_kite()"
                ot_logger.error(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            try:
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Fetching NFO instruments list...")
                nfo_instruments_list = self.kite.instruments("NFO")
                self.nfo_instruments = {inst['tradingsymbol']: inst for inst in nfo_instruments_list}
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): NFO instruments loaded.")
            except Exception as e:
                reason = f"kite.instruments('NFO') raised an exception: {e}"
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            if not self.nfo_instruments:
                reason = "kite.instruments('NFO') returned an empty list."
                ot_logger.error(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Fetched {len(self.nfo_instruments)} NFO instruments.")

            try:
                self._sync_option_trade_counts_from_db()
            except Exception as e:
                reason = f"_sync_option_trade_counts_from_db failed: {e}"
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            try:
                self.load_open_trades()
            except Exception as e:
                reason = f"load_open_trades failed: {e}"
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): {reason}")
                return False, reason

            ot_logger.info(f"OPTIONS ({self.account.user.username}): Initialization complete.")
            return True, ""
        except Exception as e:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): A critical and unexpected error occurred during initialization: {e}")
            return False, str(e)

    def _sync_option_trade_counts_from_db(self):
        """Syncs daily option trade counts from the database to Redis on startup for persistence."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Syncing trade counts from DB to Redis.")
        today_in_india = datetime.now(self.ist).date()
        self.account.refresh_from_db()

        if self.account.option_last_trade_date != today_in_india:
            self.account.option_last_trade_date = today_in_india
            self.account.option_call_trades_today = 0
            self.account.option_put_trades_today = 0
            self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
            redis_client.delete(self.limit_reached_key)
            redis_client.delete(self.squared_off_key)
            ot_logger.info(f"OPTIONS ({self.account.user.username}): New day. Resetting persistent option trade counts and square-off flag.")
        
        pipe = redis_client.pipeline()
        pipe.set(f"option_trade_count:{self.account.id}:{today_in_india.isoformat()}:CE", self.account.option_call_trades_today)
        pipe.set(f"option_trade_count:{self.account.id}:{today_in_india.isoformat()}:PE", self.account.option_put_trades_today)
        pipe.setnx(self.wallet_key, self.account.option_wallet)
        pipe.expire(self.wallet_key, 86400)
        pipe.execute()
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Synced option counts from DB (CALL: {self.account.option_call_trades_today}, PUT: {self.account.option_put_trades_today}).")

    def load_open_trades(self):
        """Loads open option trades from the DB into the cache."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Loading open trades from database.")
        open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='OPTION')
        self.open_trades_cache = {trade.id: trade for trade in open_trades}
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Loaded {len(self.open_trades_cache)} open option trades.")

    def find_best_option_contract(self, stock, option_type):
        """
        Tries to find the best option contract first by liquidity, then falls back
        to a mathematical calculation if the liquidity check fails.
        """
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Finding best contract for {stock['symbol']} using primary (liquidity) method.")
        best_contract = self._find_option_by_liquidity(stock, option_type)
        if best_contract:
            return best_contract['tradingsymbol'], best_contract['lot_size']

        ot_logger.warning(f"OPTIONS ({self.account.user.username}): Liquidity check failed. Falling back to mathematical strike calculation for {stock['symbol']}.")
        return self._find_option_by_strike_step(stock['symbol'], stock['ltp'], option_type)

    def _find_option_by_liquidity(self, stock, option_type):
        """
        Finds the most liquid option contract by analyzing live websocket data.
        """
        symbol = stock.get('symbol')
        candidates = self._find_option_candidates(symbol, stock.get('ltp'), option_type)
        if not candidates:
            return None

        candidate_tokens = [c['instrument_token'] for c in candidates]
        self._start_liquidity_check(candidate_tokens)
        
        if not self.liquidity_check_complete.wait(timeout=LIQUIDITY_CHECK_TIMEOUT_SECONDS):
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Liquidity check for {symbol} timed out.")
        
        best_contract = None
        best_spread = float('inf')

        for candidate in candidates:
            token = candidate['instrument_token']
            data = self.liquidity_data.get(token)
            if data and data['spread'] < best_spread and data['volume'] >= MIN_VOLUME_THRESHOLD:
                best_spread = data['spread']
                best_contract = candidate
        
        self._stop_liquidity_check()
        return best_contract

    def _find_option_by_strike_step(self, underlying_symbol, ltp, option_type):
        """
        Finds an option contract by calculating the exact strike price based on a step.
        """
        all_contracts = list(self.nfo_instruments.values())
        contracts = [i for i in all_contracts if i['name'] == underlying_symbol and i['instrument_type'] == option_type]
        if not contracts: return None, None

        today = datetime.now(self.ist).date()
        future_expiries = sorted(list(set(c['expiry'] for c in contracts if c['expiry'] >= today)))
        if not future_expiries: return None, None

        current_month_expiry = future_expiries[0]
        days_to_current_expiry = (current_month_expiry - today).days
        
        selected_expiry = current_month_expiry
        if days_to_current_expiry < DAYS_FOR_EXPIRY_ROLLOVER and len(future_expiries) > 1:
            selected_expiry = future_expiries[1]

        contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry]
        if not contracts_for_expiry: return None, None

        strike_step = get_strike_step(ltp)
        percentage_move = self.account.option_strike_percentage / 100.0
        target_price = ltp * (1 + percentage_move if option_type == 'CE' else 1 - percentage_move)
        target_strike = round(target_price / strike_step) * strike_step

        for c in contracts_for_expiry:
            if c['strike'] == target_strike:
                return c['tradingsymbol'], c['lot_size']
        
        return None, None

    def _find_option_candidates(self, underlying_symbol, ltp, option_type, num_candidates=5):
        """Finds a few of the closest option contracts, handling monthly expiry rollover."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Finding option candidates for {underlying_symbol} at LTP {ltp}.")
        all_contracts = list(self.nfo_instruments.values())
        contracts = [i for i in all_contracts if i['name'] == underlying_symbol and i['instrument_type'] == option_type]
        if not contracts: 
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): No contracts found for underlying {underlying_symbol} and type {option_type}.")
            return []

        today = datetime.now(self.ist).date()
        
        future_expiries = sorted(list(set(c['expiry'] for c in contracts if c['expiry'] >= today)))

        if not future_expiries:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): No future expiries found for {underlying_symbol}.")
            return []

        current_month_expiry = future_expiries[0]
        days_to_current_expiry = (current_month_expiry - today).days
        
        selected_expiry = current_month_expiry
        if days_to_current_expiry < DAYS_FOR_EXPIRY_ROLLOVER and len(future_expiries) > 1:
            selected_expiry = future_expiries[1]
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Current expiry is in {days_to_current_expiry} days. Rolling over to next month's expiry: {selected_expiry}.")
        else:
            ot_logger.debug(f"OPTIONS ({self.account.user.username}): Selected current month's expiry: {selected_expiry}.")

        contracts_for_expiry = [c for c in contracts if c['expiry'] == selected_expiry]
        if not contracts_for_expiry: return []

        percentage_move = self.account.option_strike_percentage / 100.0
        target_price = ltp * (1 + percentage_move if option_type == 'CE' else 1 - percentage_move)
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Calculated target strike price: {target_price:.2f}.")

        contracts_for_expiry.sort(key=lambda c: abs(c['strike'] - target_price))
        
        candidates = contracts_for_expiry[:num_candidates]
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Found {len(candidates)} candidates: {[c['tradingsymbol'] for c in candidates]}.")
        return candidates

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with retry logic."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Placing order with retry: {kwargs}")
        return self.kite.place_order(**kwargs)

    def check_and_increment_trade_count(self, option_type):
        """Atomically checks and increments trade count in Redis using a Lua script."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Checking and incrementing trade count for {option_type}.")
        today_str = datetime.now(self.ist).date().isoformat()
        key = f"option_trade_count:{self.account.id}:{today_str}:{option_type}"
        max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        lua_script = """
        local key = KEYS[1]
        local max_trades = tonumber(ARGV[1])
        local count = redis.call('GET', key)
        count = count and tonumber(count) or 0
        if count < max_trades then
            redis.call('INCR', key)
            return 1
        end
        return 0
        """
        try:
            result = redis_client.eval(lua_script, 1, key, max_trades)
            ot_logger.debug(f"OPTIONS ({self.account.user.username}): Trade count check result for {option_type}: {bool(result)}.")
            return bool(result)
        except redis.exceptions.ConnectionError as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis error checking trade count: {e}")
            return False

    def check_and_place_trade(self, stock, option_type, circuit_limits):
        """
        Finds candidate options, checks their live liquidity via websocket,
        selects the best one, and places the trade.
        """
        symbol = stock.get('symbol')
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Entering check_and_place_trade for {symbol}, type {option_type}.")
        if not symbol:
            return

        if not self._acquire_symbol_lock(symbol):
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Placement already in progress for {symbol}. Skipping.")
            return

        try:
            # --- NEW: Circuit Limit Check ---
            limits = circuit_limits.get(symbol)
            if limits:
                if option_type == 'CE' and stock['ltp'] >= limits.get('upper', float('inf')):
                    ot_logger.warning(f"OPTIONS ({self.account.user.username}): CALL for {symbol} blocked. Stock at upper circuit.")
                    return
                if option_type == 'PE' and stock['ltp'] <= limits.get('lower', -float('inf')):
                    ot_logger.warning(f"OPTIONS ({self.account.user.username}): PUT for {symbol} blocked. Stock at lower circuit.")
                    return

            ot_logger.debug(f"OPTIONS ({self.account.user.username}): Checking trade limits for {symbol}.")
            limit_flags_bytes = redis_client.smembers(self.limit_reached_key) or set()
            limit_flags = {flag.decode() for flag in limit_flags_bytes}
            if 'TOTAL' in limit_flags or option_type in limit_flags or 'PNL_EXIT' in limit_flags:
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Trade limit reached, skipping. Flags: {limit_flags}.")
                return

            if not self.check_and_increment_trade_count(option_type):
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): {option_type} trade limit reached.")
                redis_client.sadd(self.limit_reached_key, option_type)
                return

            option_symbol, lot_size = self.find_best_option_contract(stock, option_type)

            if not option_symbol:
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Could not find any suitable option contract for {symbol} after all checks.")
                self._safe_decr_trade_count(option_type)
                return
            
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Selected contract {option_symbol} for {symbol}.")

            try:
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Fetching final quote for {option_symbol}.")
                quote = self.kite.quote(f"NFO:{option_symbol}")
                market_depth = quote.get(f"NFO:{option_symbol}", {}).get('depth', {}).get('sell')
                if not market_depth: raise Exception("No sellers available, option is illiquid.")
                ask_price = market_depth[0].get('price')
                if not ask_price or ask_price == 0: raise Exception("Ask price is zero.")
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Final market depth fetch failed for {option_symbol}: {e}")
                self._safe_decr_trade_count(option_type)
                return

            limit_price = round_to_tick(ask_price * 1.01)
            required_capital = limit_price * lot_size * self.account.option_lots
            wallet_val = float(redis_client.get(self.wallet_key) or 0)
            ot_logger.debug(f"OPTIONS ({self.account.user.username}): Wallet check for {option_symbol}. Required: {required_capital}, Available: {wallet_val}")
            if wallet_val < required_capital:
                self._safe_decr_trade_count(option_type)
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Insufficient wallet for {option_symbol}. Required: {required_capital}, available: {wallet_val}")
                return

            quantity = lot_size * self.account.option_lots
            order_id = None
            try:
                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=option_symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                    quantity=quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
                )
            except Exception as e:
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to place order for {option_symbol}: {e}")
                self._safe_decr_trade_count(option_type)
                return

            try:
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Creating DB record for order {order_id}.")
                with transaction.atomic():
                    AlgoTrade.objects.create(
                        account=self.account, symbol=option_symbol, transaction_type='BUY',
                        trade_type='OPTION', quantity=quantity, entry_price=limit_price,
                        entry_order_id=order_id, status='PENDING_ENTRY', entry_time=timezone.now(),
                        high_water_mark=limit_price
                    )
                    if option_type == 'CE':
                        self.account.option_call_trades_today += 1
                    else:
                        self.account.option_put_trades_today += 1
                    self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])
            except Exception as db_exc:
                ot_logger.exception(f"OPTIONS ({self.account.user.username}): DB create failed after placing order {order_id} for {option_symbol}: {db_exc}")
                self._cancel_order_if_any(order_id)
                self._safe_decr_trade_count(option_type)
                return

            redis_client.sadd(self.traded_symbols_key, symbol)
            ot_logger.info(f"OPTIONS ENTRY PLACED ({self.account.user.username}): For {option_symbol}, Order ID: {order_id}")

        finally:
            self._stop_liquidity_check()
            self._release_symbol_lock(symbol)

    def monitor_open_trades(self):
        """Monitors all open positions for exit conditions."""
        if not self.open_trades_cache:
            return
            
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if not open_trades:
            return
            
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Monitoring {len(open_trades)} open positions.")
        symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
        
        try:
            quotes = self.kite.ltp(symbols_to_check)
        except Exception:
            return

        for trade in open_trades:
            ltp_data = quotes.get(f"NFO:{trade.symbol}")
            if not ltp_data: continue
            
            current_ltp = ltp_data['last_price']
            trade.high_water_mark = max(trade.high_water_mark or current_ltp, current_ltp)
            
            target = trade.entry_price * (1 + self.account.option_target_percentage / 100)
            stop_loss = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
            trailing_sl = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)

            should_exit, reason = False, ""
            if current_ltp >= target: should_exit, reason = True, "Target Hit"
            elif current_ltp <= stop_loss: should_exit, reason = True, "Stop Loss Hit"
            elif current_ltp <= trailing_sl: should_exit, reason = True, "Trailing SL Hit"
            
            if should_exit:
                ot_logger.info(f"OPTIONS ({self.account.user.username}): Exit condition met for {trade.symbol}. Reason: {reason}. LTP: {current_ltp}")
                self.exit_trade(trade, current_ltp, reason)

    def exit_trade(self, trade, exit_price, reason):
        """Places a smart limit exit order and marks the trade as PENDING_EXIT."""
        lock_key = f"option_exit_lock:{trade.id}"
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Attempting to exit trade for {trade.symbol}.")
        if redis_client.set(lock_key, 'locked', nx=True, ex=60):
            try:
                quote = self.kite.quote(f"NFO:{trade.symbol}")
                market_depth = quote[f"NFO:{trade.symbol}"]['depth']['buy']
                if not market_depth:
                    raise Exception("No buyers available, option is illiquid.")
                
                bid_price = market_depth[0]['price']
                limit_price = round_to_tick(bid_price * 0.99)
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Placing exit order for {trade.symbol} at limit price {limit_price}.")

                order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_SELL,
                    quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
                )
                
                with transaction.atomic():
                    trade.status = 'PENDING_EXIT'
                    trade.exit_order_id = order_id
                    trade.save(update_fields=['status', 'exit_order_id'])
                
                self.open_trades_cache[trade.id] = trade
                ot_logger.info(f"OPTIONS EXIT PLACED ({self.account.user.username}): For {trade.symbol} due to {reason}.")

            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}")
                redis_client.delete(lock_key)

    def reconcile_trades(self):
        """Periodically reconciles PENDING trades, handling fills, failures, and chasing orders."""
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Starting trade reconciliation.")
        self._reconcile_pending_entries()
        self._reconcile_pending_exits()
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Trade reconciliation finished.")

    def _reconcile_pending_entries(self):
        pending_entry_ids = list(AlgoTrade.objects.filter(
            account=self.account, status='PENDING_ENTRY', trade_type='OPTION'
        ).values_list('id', flat=True))
        if not pending_entry_ids: return
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Reconciling {len(pending_entry_ids)} pending entries.")

        for trade_id in pending_entry_ids:
            try:
                trade = AlgoTrade.objects.get(id=trade_id)
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Checking order history for entry {trade.entry_order_id}.")
                order_history = self.kite.order_history(trade.entry_order_id)
                if not order_history: continue
                
                last_order = order_history[-1]
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Order {trade.entry_order_id} status is {last_order['status']}.")

                if last_order['status'] == 'COMPLETE':
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_ENTRY': continue
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        trade.high_water_mark = trade.entry_price
                        trade.save()
                    
                    self.open_trades_cache[trade.id] = trade
                    executed_capital = trade.entry_price * trade.quantity
                    redis_client.incrbyfloat(self.wallet_key, -float(executed_capital))
                    ot_logger.info(f"OPTIONS RECONCILED ({self.account.user.username}): {trade.symbol} to OPEN.")

                elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_ENTRY': continue
                        trade.status = 'FAILED'
                        trade.save()
                    
                    trade_type_flag = 'CE' if 'CE' in trade.symbol else 'PE'
                    self._safe_decr_trade_count(trade_type_flag)
                    ot_logger.warning(f"OPTIONS RECONCILED ({self.account.user.username}): Entry for {trade.symbol} FAILED.")

                elif last_order['status'] == 'OPEN':
                    self._chase_order(trade, 'ENTRY')
            
            except AlgoTrade.DoesNotExist:
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Trade ID {trade_id} not found during entry reconciliation.")
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for entry trade ID {trade_id}: {e}")

    def _reconcile_pending_exits(self):
        pending_exit_ids = list(AlgoTrade.objects.filter(
            account=self.account, status='PENDING_EXIT', trade_type='OPTION'
        ).values_list('id', flat=True))
        if not pending_exit_ids: return
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Reconciling {len(pending_exit_ids)} pending exits.")

        for trade_id in pending_exit_ids:
            try:
                trade = AlgoTrade.objects.get(id=trade_id)
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Checking order history for exit {trade.exit_order_id}.")
                order_history = self.kite.order_history(trade.exit_order_id)
                if not order_history: continue

                last_order = order_history[-1]
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Order {trade.exit_order_id} status is {last_order['status']}.")
                if last_order['status'] == 'COMPLETE':
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_EXIT': continue
                        trade.status = 'CLOSED'
                        trade.exit_price = last_order['average_price']
                        trade.exit_time = timezone.now()
                        trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                        trade.save()
                    
                    returned_capital = trade.exit_price * trade.quantity
                    redis_client.incrbyfloat(self.wallet_key, float(returned_capital))

                    self.open_trades_cache.pop(trade.id, None)
                    redis_client.delete(f"option_exit_lock:{trade.id}")
                    ot_logger.info(f"OPTIONS RECONCILED ({self.account.user.username}): Exit for {trade.symbol} to CLOSED. PnL: {trade.pnl:.2f}")

                elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                    with transaction.atomic():
                        trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                        if trade.status != 'PENDING_EXIT': continue
                        trade.status = 'OPEN'
                        trade.exit_order_id = None
                        trade.save()
                    
                    self.open_trades_cache[trade.id] = trade
                    redis_client.delete(f"option_exit_lock:{trade.id}")
                    ot_logger.warning(f"OPTIONS RECONCILED ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
                
                elif last_order['status'] == 'OPEN':
                    self._chase_order(trade, 'EXIT')

            except AlgoTrade.DoesNotExist:
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Trade ID {trade_id} not found during exit reconciliation.")
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for exit trade ID {trade_id}: {e}")


    def _chase_order(self, trade, order_type):
        """Handles the logic for cancelling and replacing a pending order."""
        placed_time = trade.entry_time if order_type == 'ENTRY' else (trade.updated_at or trade.entry_time)
        if not placed_time:
            return
        time_since_placed = timezone.now() - placed_time
        if time_since_placed < timedelta(seconds=CHASE_THRESHOLD_SECONDS):
            return

        ot_logger.warning(f"OPTIONS ({self.account.user.username}): {order_type} for {trade.symbol} pending >{CHASE_THRESHOLD_SECONDS}s. Chasing order.")
        chase_key = f"option_chase:{order_type}:{trade.id}"
        chase_count = int(redis_client.get(chase_key) or 0)

        if chase_count >= MAX_CHASES:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Max chase attempts reached for {trade.symbol}. Marking as FAILED.")
            with transaction.atomic():
                trade.status = 'FAILED'
                trade.save()
            if order_type == 'ENTRY':
                trade_type_flag = 'CE' if 'CE' in trade.symbol else 'PE'
                self._safe_decr_trade_count(trade_type_flag)
            return

        try:
            current_order_id = trade.entry_order_id if order_type == 'ENTRY' else trade.exit_order_id
            if not self._cancel_order_if_any(current_order_id):
                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Could not cancel order {current_order_id} definitively. Aborting chase.")
                 return

            quote = self.kite.quote(f"NFO:{trade.symbol}")
            if order_type == 'ENTRY':
                market_depth = quote[f"NFO:{trade.symbol}"]['depth']['sell']
                if not market_depth: raise Exception("No sellers for replacement.")
                new_limit_price = round_to_tick(market_depth[0]['price'] * 1.01)
                transaction_type = self.kite.TRANSACTION_TYPE_BUY
            else: # EXIT
                market_depth = quote[f"NFO:{trade.symbol}"]['depth']['buy']
                if not market_depth: raise Exception("No buyers for replacement.")
                new_limit_price = round_to_tick(market_depth[0]['price'] * 0.99)
                transaction_type = self.kite.TRANSACTION_TYPE_SELL
            
            ot_logger.debug(f"OPTIONS ({self.account.user.username}): Placing new chased {order_type} order at {new_limit_price}.")

            new_order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol, transaction_type=transaction_type,
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=new_limit_price
            )

            with transaction.atomic():
                trade_to_update = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if order_type == 'ENTRY':
                    trade_to_update.entry_order_id = new_order_id
                    trade_to_update.entry_time = timezone.now()
                else:
                    trade_to_update.exit_order_id = new_order_id
                trade_to_update.save()

            redis_client.incr(chase_key)
            redis_client.expire(chase_key, 3600)
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Replaced order for {trade.symbol}. New ID: {new_order_id}")

        except Exception as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Error while chasing order for {trade.symbol}: {e}", exc_info=True)

    def _batch_update_watermarks(self):
        """Efficiently saves all watermark updates to the database in a single batch."""
        trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if trades_to_update:
            ot_logger.debug(f"OPTIONS ({self.account.user.username}): Batch updating {len(trades_to_update)} watermarks.")
            try:
                AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark'])
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Error during batch watermark update: {e}")

    def _check_portfolio_pnl(self):
        """Checks total daily P&L against user-defined profit/loss targets."""
        if not self.account.option_pnl_exit_enabled:
            return

        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Checking portfolio P&L.")
        today_start = timezone.make_aware(datetime.combine(date.today(), dt_time.min))
        closed_trades = AlgoTrade.objects.filter(
            account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
        )
        realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)

        open_trades_list = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        unrealized_pnl = 0
        if open_trades_list:
            symbols = [f"NFO:{t.symbol}" for t in open_trades_list]
            try:
                quotes = self.kite.ltp(symbols)
                for trade in open_trades_list:
                    ltp = quotes.get(f"NFO:{trade.symbol}", {}).get('last_price', trade.entry_price)
                    unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
            except Exception:
                return

        total_pnl = realized_pnl + unrealized_pnl
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Total PnL: {total_pnl:.2f} (Realized: {realized_pnl:.2f}, Unrealized: {unrealized_pnl:.2f})")
        
        profit_target = self.account.option_wallet * (self.account.option_pnl_profit_target / 100)
        stop_loss = -1 * self.account.option_wallet * (self.account.option_pnl_stop_loss / 100)
        
        should_exit_all, reason = False, ""
        if total_pnl >= profit_target:
            should_exit_all, reason = True, f"Daily Profit Target of {profit_target:.2f} Reached"
        elif total_pnl <= stop_loss:
            should_exit_all, reason = True, f"Daily Stop Loss of {stop_loss:.2f} Reached"

        if should_exit_all:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {total_pnl:.2f}")
            redis_client.sadd(self.limit_reached_key, 'PNL_EXIT')
            self._exit_all_positions(reason)

    def _exit_all_positions(self, reason):
        """Exits all open option positions."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Exiting all positions due to: {reason}")
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                self.exit_trade(trade, 0, reason)

    def _auto_square_off(self):
        """
        Checks if it's past the square-off time and exits all open positions
        if they haven't been squared off already for the day.
        """
        now_ist_time = datetime.now(self.ist).time()

        if now_ist_time >= AUTO_SQUARE_OFF_TIME:
            if redis_client.get(self.squared_off_key):
                return

            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Auto square-off time reached. Exiting all open positions.")
            
            self._exit_all_positions("Auto Square-Off")
            
            redis_client.set(self.squared_off_key, "1", ex=43200)


    def run(self):
        """Main run loop for the client."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Starting thread.")
        
        initialized = False
        while self.is_running:
            try:
                if not initialized:
                    initialized, reason = self.initialize()
                    if not initialized:
                        ot_logger.error(f"OPTIONS ({self.account.user.username}): Initialization failed: {reason}. Retrying in 60 seconds.")
                        time.sleep(60)
                        continue
                
                if time.time() - self.last_settings_refresh > 60:
                    self.account.refresh_from_db()
                    self.last_settings_refresh = time.time()
                    ot_logger.debug(f"OPTIONS ({self.account.user.username}): Refreshed settings from DB.")

                now_ist_time = datetime.now(self.ist).time()
                if not (self.account.option_trading_start_time <= now_ist_time <= dt_time(15, 30)):
                    ot_logger.debug(f"OPTIONS ({self.account.user.username}): Outside trading window. Pausing.")
                    time.sleep(10)
                    continue

                self._auto_square_off()
                self.reconcile_trades()
                self._check_portfolio_pnl()

                if now_ist_time <= self.account.option_trading_end_time:
                    # --- NEW: Load circuit limits at the start of the loop ---
                    circuit_limits_raw = redis_client.get('circuit_limits')
                    circuit_limits = json.loads(circuit_limits_raw) if circuit_limits_raw else {}

                    live_ohlc_data_raw = redis_client.get('live_ohlc_data')
                    live_ohlc_data = json.loads(live_ohlc_data_raw) if live_ohlc_data_raw else {}

                    top_gainers_raw = redis_client.get('top_gainers')
                    top_losers_raw = redis_client.get('top_losers')
                    gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
                    losers = json.loads(top_losers_raw) if top_losers_raw else []

                    fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
                    traded_today_bytes = redis_client.smembers(self.traded_symbols_key) or set()
                    traded_today = {s.decode() if isinstance(s, bytes) else s for s in traded_today_bytes}
                    
                    ot_logger.debug(f"OPTIONS ({self.account.user.username}): Scanning {len(gainers)} gainers and {len(losers)} losers.")

                    if self.account.option_use_sector_filter:
                        top_sectors_raw = redis_client.get('top_sectors')
                        top_sectors = json.loads(top_sectors_raw) if top_sectors_raw else []
                        top_gaining_sector_names = {s['symbol'] for s in top_sectors[:self.account.option_top_n_sectors]}
                        gainers = [g for g in gainers if g.get('sector') in top_gaining_sector_names]

                        bottom_sectors_raw = redis_client.get('bottom_sectors')
                        bottom_sectors = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
                        top_falling_sector_names = {s['symbol'] for s in bottom_sectors[:self.account.option_top_n_sectors]}
                        losers = [l for l in losers if l.get('sector') in top_falling_sector_names]

                    gainers = [g for g in gainers if g['change'] < self.account.option_gainer_change_threshold]
                    losers = [l for l in losers if l['change'] > self.account.option_loser_change_threshold]


                    if now_ist_time >= self.account.option_call_start_time:
                        for stock_candidate in gainers:
                            symbol = stock_candidate['symbol']
                            if symbol in fno_stocks and symbol not in traded_today:
                                real_time_stock_data = live_ohlc_data.get(symbol)
                                if not real_time_stock_data:
                                    continue
                                
                                if real_time_stock_data.get('open') == real_time_stock_data.get('low') and real_time_stock_data.get('ltp') >= real_time_stock_data.get('high'):
                                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Found CALL candidate: {symbol}")
                                    self.check_and_place_trade(real_time_stock_data, 'CE', circuit_limits)

                    if now_ist_time >= self.account.option_put_start_time:
                        for stock_candidate in losers:
                            symbol = stock_candidate['symbol']
                            if symbol in fno_stocks and symbol not in traded_today:
                                real_time_stock_data = live_ohlc_data.get(symbol)
                                if not real_time_stock_data:
                                    continue
                                
                                if real_time_stock_data.get('open') == real_time_stock_data.get('high') and real_time_stock_data.get('ltp') <= real_time_stock_data.get('low'):
                                    ot_logger.info(f"OPTIONS ({self.account.user.username}): Found PUT candidate: {symbol}")
                                    self.check_and_place_trade(real_time_stock_data, 'PE', circuit_limits)
                
                self.monitor_open_trades()

                if time.time() - self.last_watermark_update_time > 3:
                    self._batch_update_watermarks()
                    self.last_watermark_update_time = time.time()

            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Unhandled error in run loop: {e}", exc_info=True)
            
            time.sleep(1)
        
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Thread stopped.")
