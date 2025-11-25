
# # # # model 4 
# # # import json
# # # import time
# # # import logging
# # # import threading
# # # from math import floor, ceil
# # # from datetime import datetime as dt, timedelta, date, time as dt_time
# # # from typing import Optional

# # # import pytz
# # # from django.db import transaction
# # # from django.db.models import Count 
# # # from django.db import models # CRITICAL FIX: Ensure models is imported
# # # from django.utils import timezone
# # # from django.conf import settings
# # # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # # import redis

# # # from trading.models import Account, CashBreakoutTrade
# # # from trading.utils import get_redis_connection, get_kite

# # # logger = logging.getLogger(__name__)
# # # IST = pytz.timezone('Asia/Kolkata')
# # # redis_client = get_redis_connection()

# # # # --- Configuration Constants (inherited from settings via models) ---
# # # CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
# # # LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
# # # PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
# # # ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)  # 0.1%
# # # STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)  # 0.2%
# # # RECONCILIATION_INTERVAL_SECONDS = 3
# # # API_CALL_LIMIT_PER_SECOND = 10
# # # RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# # # # --- Utility Helpers ---

# # # def _get_prev_day_high(redis_conn, symbol):
# # #     try:
# # #         raw = redis_conn.hget(PREV_DAY_HASH, symbol)
# # #         if not raw:
# # #             return None
# # #         parsed = json.loads(raw)
# # #         return float(parsed.get("high"))
# # #     except Exception:
# # #         return None

# # # def _parse_candle_ts(ts_str):
# # #     if not ts_str:
# # #         return timezone.now()
# # #     try:
# # #         dt_obj = dt.fromisoformat(ts_str)
# # #         if dt_obj.tzinfo is None:
# # #             return IST.localize(dt_obj)
# # #         return dt_obj.astimezone(IST)
# # #     except Exception:
# # #         return timezone.now()

# # # # --- Core Client Logic ---

# # # class CashBreakoutClient:
# # #     MAX_TRADES_PER_STOCK = 2 # Hardcoded limit for per-stock trades per day
# # #     DAILY_RESET_TIME = dt_time(8, 45, 0) # 8:00 PM IST

# # #     def __init__(self, account):
# # #         self.account = account
# # #         self.kite = get_kite(account)
# # #         self.running = True
# # #         self.last_reconcile_time = time.time()
# # #         # In-memory dictionaries tracking active/pending trades
# # #         self.open_trades = {}
# # #         self.pending_trades = {}
# # #         self.today_str = dt.now(IST).date().isoformat()
        
# # #         # --- Redis Synchronization Keys ---
# # #         self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
# # #         self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
# # #         self.active_entries_set = f"breakout_active_entries:{self.account.id}" # Symbols with OPEN/PENDING trades
# # #         self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}" # Trade IDs currently pending exit
# # #         self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}" # Lock key for order placement execution window

# # #         if not redis_client:
# # #             logger.error(f"CASH BREAKOUT ({self.account.user.username}): Redis client unavailable. Disabling thread.")
# # #             self.running = False
# # #             return

# # #         self._load_trades_from_db()

# # #     def _daily_reset_trades(self):
# # #         """
# # #         Checks if the current time is past the daily reset time (8 PM IST)
# # #         and clears all trade data (DB and Redis) if the reset hasn't run yet today.
# # #         """
# # #         now_ist = dt.now(IST)
# # #         reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME
        
# # #         # Determine if we should be checking against today's date or tomorrow's
# # #         target_reset_date = now_ist.date()
# # #         if now_ist.time() < dt_time(0, 30): # Safety buffer: if it's just past midnight, check yesterday's reset
# # #              target_reset_date = now_ist.date() - timedelta(days=1)
        
# # #         # Use a flag in Redis keyed by the target reset date to ensure it runs only once per cycle
# # #         reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

# # #         if reset_time_passed and redis_client.set(reset_flag_key, 1, nx=True, ex=86400 * 2):
# # #             logger.warning(f"CB ({self.account.user.username}): Executing daily reset. Clearing all trades and state for date {target_reset_date.isoformat()}")

# # #             try:
# # #                 # 1. Delete all existing trades for this user/account
# # #                 CashBreakoutTrade.objects.filter(account=self.account).delete()
                
# # #                 # 2. Clear Redis state specific to this account's engine
# # #                 with redis_client.pipeline() as pipe:
# # #                     pipe.delete(self.trade_count_key)
# # #                     pipe.delete(self.limit_reached_key)
# # #                     pipe.delete(self.active_entries_set)
# # #                     pipe.delete(self.exiting_trades_set)
# # #                     # Clear any lingering entry locks associated with the prefix
# # #                     for key in redis_client.keys(f"{self.entry_lock_key_prefix}:*"):
# # #                          pipe.delete(key)
# # #                     pipe.execute()

# # #                 self.open_trades.clear()
# # #                 self.pending_trades.clear()
# # #                 logger.info(f"CB ({self.account.user.username}): Trade data and Redis state successfully reset.")

# # #             except Exception as e:
# # #                 logger.critical(f"CB ({self.account.user.username}): FAILED to execute full daily reset: {e}", exc_info=True)
# # #                 # On critical failure, delete the reset flag so it tries again later
# # #                 redis_client.delete(reset_flag_key)
# # #     def _load_trades_from_db(self):
# # #         """Load OPEN/PENDING trades into memory and update Redis Sets."""
# # #         try:
# # #             active_db = CashBreakoutTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT', 'PENDING', 'PENDING_ENTRY'])
            
# # #             self.open_trades = {}
# # #             self.pending_trades = {}
# # #             symbols_to_monitor = []
# # #             exiting_ids = []
            
# # #             for trade in active_db: 
# # #                 symbols_to_monitor.append(trade.symbol)
                
# # #                 if trade.status == 'OPEN' or trade.status == 'PENDING_EXIT':
# # #                     self.open_trades[trade.symbol] = trade
# # #                 if trade.status == 'PENDING' or trade.status == 'PENDING_ENTRY':
# # #                     self.pending_trades[trade.symbol] = trade
                    
# # #                 if trade.status == 'PENDING_EXIT':
# # #                     exiting_ids.append(trade.id)

# # #             # Rebuild Redis tracking sets based on database truth
# # #             with redis_client.pipeline() as pipe:
# # #                 pipe.delete(self.active_entries_set)
# # #                 pipe.delete(self.exiting_trades_set)
# # #                 if symbols_to_monitor:
# # #                     pipe.sadd(self.active_entries_set, *symbols_to_monitor)
# # #                 if exiting_ids:
# # #                     pipe.sadd(self.exiting_trades_set, *exiting_ids)
# # #                 pipe.execute()
            
# # #             logger.info(f"CB ({self.account.user.username}): Loaded {len(self.open_trades)} monitored trades, {len(self.pending_trades)} pending execution.")
# # #         except Exception as e:
# # #             logger.error(f"CB ({self.account.user.username}): Could not load trades from DB: {e}")

# # #     def _get_closed_trades_per_symbol(self) -> dict:
# # #         """Retrieves the count of CLOSED trades per symbol for the current day."""
# # #         today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        
# # #         closed_trades = CashBreakoutTrade.objects.filter(
# # #             account=self.account,
# # #             status='CLOSED',
# # #             created_at__gte=today_start
# # #         ).values('symbol').annotate(count=models.Count('symbol')) 

# # #         return {item['symbol']: item['count'] for item in closed_trades}


# # #     def _get_live_ohlc(self) -> dict:
# # #         """Fetch all live OHLC data from Redis."""
# # #         try:
# # #             raw = redis_client.get(LIVE_OHLC_KEY)
# # #             return json.loads(raw) if raw else {}
# # #         except Exception:
# # #             return {}
            
# # #     def _get_sectors(self, key) -> list:
# # #         """Fetch top/bottom sectors list from Redis."""
# # #         try:
# # #             raw = redis_client.get(key)
# # #             return json.loads(raw) if raw else []
# # #         except Exception:
# # #             return []
            
# # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4), retry=retry_if_not_exception_type(TokenException))
# # #     def _check_and_increment_trade_count(self, symbol) -> bool:
# # #         """Atomically checks and increments the daily total trade count (Global Limit)."""
# # #         max_trades_total = self.account.breakout_max_total_trades
        
# # #         lua_script = """
# # #         local total_key = KEYS[1]
# # #         local max_total = tonumber(ARGV[1])

# # #         -- 1. Check total limit
# # #         local total_count = tonumber(redis.call('GET', total_key) or 0)
# # #         if total_count >= max_total then
# # #             return 0
# # #         end
        
# # #         -- 2. Increment total and expire
# # #         redis.call('INCR', total_key)
# # #         redis.call('EXPIRE', total_key, 86400)
# # #         return 1
# # #         """
# # #         try:
# # #             # Only checking global limit atomically here
# # #             return bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))

# # #         except redis.exceptions.ConnectionError as e:
# # #             logger.error(f"CB ({self.account.user.username}): Redis error in trade count check: {e}")
# # #             return False

# # #     def _calculate_quantity(self, entry_price, sl_price) -> int:
# # #         """Calculates maximum quantity based on per-trade stop loss amount."""
# # #         max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
# # #         risk_per_share = abs(entry_price - sl_price)
        
# # #         if risk_per_share <= 0.001: 
# # #             return 0
            
# # #         quantity = floor(max_loss_amount / risk_per_share)
# # #         return max(1, int(quantity))
        
# # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # #     def _place_order_with_retry(self, symbol, quantity, transaction_type, **kwargs):
# # #         """Place order with retry. Uses **kwargs to define product/order type/exchange."""
        
# # #         core_kwargs = {
# # #             'tradingsymbol': symbol,
# # #             'quantity': quantity,
# # #             'transaction_type': transaction_type,
# # #             'product': self.kite.PRODUCT_MIS, 
# # #             'order_type': self.kite.ORDER_TYPE_MARKET, 
# # #             'exchange': self.kite.EXCHANGE_NSE,
# # #             'variety': self.kite.VARIETY_REGULAR,
# # #         }
        
# # #         core_kwargs.update(kwargs)

# # #         return self.kite.place_order(**core_kwargs)


# # #     def _process_candle(self, candle_payload):
# # #         """
# # #         Fired when a completed 1-minute candle is received.
# # #         Creates PENDING trade if conditions are met.
# # #         """
# # #         symbol = candle_payload.get("symbol")
        
# # #         # 1. Check if symbol is already in *any* monitored state
# # #         if redis_client.sismember(self.active_entries_set, symbol):
# # #             logger.debug(f"CB: {symbol} skipped. Already in active transition or monitoring state.")
# # #             return

# # #         # 2. Per-stock trade limit check (Based on closed DB count)
# # #         closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
# # #         if closed_count >= self.MAX_TRADES_PER_STOCK:
# # #             logger.debug(f"CB: {symbol} skipped. Max closed trades ({self.MAX_TRADES_PER_STOCK}) already reached.")
# # #             return

# # #         # 3. Read filters and candle data
# # #         prev_high = _get_prev_day_high(redis_client, symbol)
# # #         if prev_high is None: return

# # #         low = float(candle_payload.get("low") or 0.0)
# # #         high = float(candle_payload.get("high") or 0.0)
# # #         vol = int(candle_payload.get("volume") or 0)
# # #         candle_open = float(candle_payload.get("open") or 0.0)
# # #         candle_close = float(candle_payload.get("close") or 0.0)

# # #         # --- Entry Filters ---
# # #         if not (candle_close > candle_open): return
# # #         if not (low < prev_high < candle_close): return
# # #         if not (candle_open< prev_high ): return
        
# # #         BREAKOUT_MAX_CANDLE_PCT = 0.007
# # #         ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
# # #         size_pct = (high - low) / ref_price if ref_price else 0.0
# # #         if size_pct > BREAKOUT_MAX_CANDLE_PCT: return

# # #         volume_price = vol * ref_price
# # #         if volume_price <= self.account.breakout_volume_price_threshold: return
        
# # #         if self.account.breakout_top_n_sectors > 0:
# # #             top_sectors = self._get_sectors('top_sectors')
# # #             allowed_sector_names = {s['symbol'] for s in top_sectors[:self.account.breakout_top_n_sectors]}
# # #             stock_sector = settings.STOCK_INDEX_MAPPING.get(symbol)
# # #             if stock_sector not in allowed_sector_names: return
# # #         # --- End Filters ---

# # #         # Build pending breakout levels
# # #         entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
# # #         sl_pct_amount = low * STOP_OFFSET_PCT
# # #         stop_level = low - sl_pct_amount
# # #         stop_distance = entry_level - stop_level
# # #         target_level = entry_level + 2.0 * stop_distance # 1:2 R:R

# # #         # CRITICAL: Place trade record in DB and Redis SET atomically 
# # #         try:
# # #             with transaction.atomic():
# # #                 rec = CashBreakoutTrade.objects.create(
# # #                     user=self.account.user, account=self.account, symbol=symbol,
# # #                     candle_ts=_parse_candle_ts(candle_payload.get("ts")),
# # #                     candle_open=candle_open, candle_high=high, candle_low=low,
# # #                     candle_close=candle_close, candle_volume=vol, prev_day_high=prev_high,
# # #                     entry_level=round(entry_level, 6), stop_level=round(stop_level, 6),
# # #                     target_level=round(target_level, 6), volume_price=volume_price,
# # #                     status="PENDING",
# # #                 )
# # #                 self.pending_trades[symbol] = rec
# # #                 redis_client.sadd(self.active_entries_set, symbol) # Flag symbol as actively monitored
# # #                 logger.info(f"CB: Registered PENDING breakout {symbol}. DB ID: {rec.id}")
# # #         except Exception:
# # #             logger.exception(f"CB: Failed to create PENDING trade for {symbol}. DB write failed.")
            
# # #     def _try_enter_pending(self):
# # #         """
# # #         Checks if LTP crosses the entry level of any PENDING trade and attempts execution.
# # #         """
# # #         if not self.pending_trades: return
            
# # #         live_ohlc = self._get_live_ohlc()
# # #         to_remove_from_pending = []

# # #         for symbol, trade in list(self.pending_trades.items()):
# # #             lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
# # #             if redis_client.exists(lock_key): continue # Skip if already executing entry

# # #             ltp_data = live_ohlc.get(symbol)
# # #             ltp = ltp_data.get('ltp', 0.0) if ltp_data else 0.0

# # #             # 1. Entry Timeout Check
# # #             now = dt.now(IST)
# # #             entry_end_dt = IST.localize(dt.combine(now.date(), self.account.breakout_entry_end_time))
            
# # #             # 2. Stop Level Before Entry Check
# # #             if ltp < trade.stop_level or now > entry_end_dt:
# # #                 if trade.status == 'PENDING':
# # #                     trade.status = 'EXPIRED'
# # #                     trade.save()
# # #                     redis_client.srem(self.active_entries_set, symbol)
# # #                     logger.info(f"CB: {symbol} expired (Time or price moved past SL level).")
# # #                 to_remove_from_pending.append(symbol)
# # #                 continue

# # #             # 3. Entry Trigger Check
# # #             if ltp > trade.entry_level:
                
# # #                 # Acquire Execution Lock
# # #                 if not redis_client.set(lock_key, 'locked', nx=True, ex=5): continue
                
# # #                 try:
# # #                     # Final Checks before order placement:
# # #                     quantity = self._calculate_quantity(ltp, trade.stop_level)
# # #                     if quantity <= 0: raise ValueError(f"Calculated quantity is 0 or less (LTP:{ltp:.2f}, SL:{trade.stop_level:.2f})")
                    
# # #                     # Consume Global Trade Limit ATOMICALLY
# # #                     if self._check_and_increment_trade_count(symbol) == False: 
# # #                         raise Exception("Global trade limit exceeded.")
                    
# # #                     # Place Market Order
# # #                     order_id = self._place_order_with_retry(trade.symbol, quantity, 'BUY')
                    
# # #                     # Update database status immediately after successful order placement
# # #                     with transaction.atomic():
# # #                         trade.status = 'PENDING_ENTRY'
# # #                         trade.quantity = quantity
# # #                         trade.entry_order_id = order_id
# # #                         trade.save()
                    
# # #                     logger.info(f"CB: ENTRY ORDER PLACED for {symbol} @ {ltp} Qty={quantity}. Order ID: {order_id}")
                    
# # #                 except (Exception, ValueError) as e:
# # #                     logger.exception(f"CB: Failed entry for {symbol} (Order/Qty failure). Rolling back counter.")
                    
# # #                     # Rollback global counter on failure
# # #                     self._rollback_trade_count() 
                    
# # #                     # Mark trade as permanent failure
# # #                     trade.status = 'FAILED_ENTRY'
# # #                     trade.save()
                    
# # #                     redis_client.srem(self.active_entries_set, symbol) # Clear active flag
                    
# # #                 finally:
# # #                     redis_client.delete(lock_key) # Release lock regardless of outcome
# # #                     to_remove_from_pending.append(symbol)


# # #         for symbol in to_remove_from_pending:
# # #             self.pending_trades.pop(symbol, None)

# # #     def _rollback_trade_count(self):
# # #         """Decrement global trade count in Redis after a failed/expired entry."""
# # #         try:
# # #             if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
# # #                 redis_client.decr(self.trade_count_key)
# # #         except Exception as e:
# # #             logger.warning(f"CB: Failed to decrement trade count on rollback: {e}")

# # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # #     def _place_order_with_retry(self, symbol, quantity, transaction_type, **kwargs):
# # #         """Place order with retry. Uses **kwargs to define product/order type/exchange."""
        
# # #         core_kwargs = {
# # #             'tradingsymbol': symbol,
# # #             'quantity': quantity,
# # #             'transaction_type': transaction_type,
# # #             'product': self.kite.PRODUCT_MIS, 
# # #             'order_type': self.kite.ORDER_TYPE_MARKET, 
# # #             'exchange': self.kite.EXCHANGE_NSE,
# # #             'variety': self.kite.VARIETY_REGULAR,
# # #         }
        
# # #         core_kwargs.update(kwargs)

# # #         return self.kite.place_order(**core_kwargs)


# # #     def _place_exit_order(self, trade):
# # #         """Place market order for exit (MIS product, always SELL since entry is BUY)."""
# # #         exit_transaction_type = 'SELL'
        
# # #         return self._place_order_with_retry(
# # #             trade.symbol, 
# # #             trade.quantity, 
# # #             exit_transaction_type, 
# # #             product=self.kite.PRODUCT_MIS,
# # #             order_type=self.kite.ORDER_TYPE_MARKET,
# # #             exchange=self.kite.EXCHANGE_NSE,
# # #         )

# # #     # ------------------------------------------------------------------
# # #     # Monitoring and Exit Logic
# # #     # ------------------------------------------------------------------

# # #     @transaction.atomic
# # #     def reconcile_trades(self):
# # #         """
# # #         Reconcile PENDING_ENTRY/PENDING_EXIT orders.
# # #         This updates local memory (self.open_trades) and Redis sets.
# # #         """
# # #         all_pending_trades = CashBreakoutTrade.objects.select_for_update().filter(
# # #             account=self.account,
# # #             status__in=['PENDING_ENTRY', 'PENDING_EXIT']
# # #         )
# # #         if not all_pending_trades.exists(): return

# # #         for trade in all_pending_trades:
# # #             order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id
# # #             is_entry = trade.status == 'PENDING_ENTRY'

# # #             if not order_id:
# # #                 trade.status = 'FAILED_ENTRY' if is_entry else 'FAILED_EXIT'
# # #                 trade.save()
# # #                 if is_entry: self._rollback_trade_count()
# # #                 redis_client.srem(self.active_entries_set, trade.symbol)
# # #                 if not is_entry: redis_client.srem(self.exiting_trades_set, trade.id)
# # #                 continue
                
# # #             try:
# # #                 time.sleep(RECONCILE_SLEEP_PER_CALL)
# # #                 order_history = self.kite.order_history(order_id)
# # #                 last_order = order_history[-1] if order_history else {}
                
# # #                 if is_entry:
# # #                     if last_order.get('status') == 'COMPLETE' and last_order.get('filled_quantity', 0) > 0:
# # #                         trade.status = 'OPEN'
# # #                         trade.entry_price = last_order['average_price']
# # #                         trade.quantity = int(last_order['filled_quantity'])
# # #                         trade.entry_time = timezone.now()
# # #                         trade.save()
# # #                         self.open_trades[trade.symbol] = trade 
# # #                         self.pending_trades.pop(trade.symbol, None) 
# # #                         logger.info(f"CB: ENTRY reconciled to OPEN for {trade.symbol} @ {trade.entry_price}")
# # #                     elif last_order.get('status') in ['REJECTED', 'CANCELLED', 'FAILED']:
# # #                         self._rollback_trade_count()
# # #                         trade.status = 'FAILED_ENTRY'
# # #                         trade.save()
# # #                         self.pending_trades.pop(trade.symbol, None) 
# # #                         redis_client.srem(self.active_entries_set, trade.symbol)
                        
# # #                 elif trade.status == 'PENDING_EXIT':
# # #                     if last_order.get('status') == 'COMPLETE' and last_order.get('filled_quantity', 0) > 0:
# # #                         trade.status = 'CLOSED'
# # #                         trade.exit_price = last_order['average_price']
# # #                         trade.exit_time = timezone.now()
# # #                         pnl = (trade.exit_price - trade.entry_price) * trade.quantity
# # #                         trade.pnl = pnl
# # #                         trade.save()
                        
# # #                         self.open_trades.pop(trade.symbol, None) 
# # #                         redis_client.srem(self.exiting_trades_set, trade.id) 
# # #                         redis_client.srem(self.active_entries_set, trade.symbol) 
                        
# # #                         logger.info(f"CB: EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
# # #                     elif last_order.get('status') in ['REJECTED', 'CANCELLED', 'FAILED']:
# # #                         trade.status = 'OPEN'
# # #                         trade.exit_order_id = None
# # #                         trade.save()
# # #                         redis_client.srem(self.exiting_trades_set, trade.id)
# # #                         logger.warning(f"CB: EXIT failed ({last_order.get('status')}). Reverted {trade.symbol} to OPEN.")

# # #             except TokenException as e:
# # #                 logger.critical(f"CB: TOKEN EXPIRED during reconcile. Stopping thread. {e}")
# # #                 self.running = False
# # #                 break
# # #             except Exception as e:
# # #                 logger.error(f"CB: Reconcile error for trade {trade.id}: {e}", exc_info=True)


# # #     def monitor_trades(self):
# # #         """Monitors open trades for SL/Target/Square-off."""
# # #         if not self.open_trades: return

# # #         live_ohlc = self._get_live_ohlc()
        
# # #         # 1. Auto Square-off Check
# # #         now_time = dt.now(IST).time()
# # #         square_off_time = self.account.breakout_end_time
# # #         if now_time >= square_off_time:
# # #             self.force_square_off("Breakout End Time Reached")
# # #             return

# # #         for symbol, trade in list(self.open_trades.items()):
# # #             # Only monitor trades that are fully OPEN and not currently exiting
# # #             if trade.status != 'OPEN' or redis_client.sismember(self.exiting_trades_set, trade.id): continue
                
# # #             ltp_data = live_ohlc.get(symbol)
# # #             if not ltp_data: continue
                
# # #             ltp = ltp_data.get('ltp', 0.0)

# # #             # Exit Condition 1: Hard Stop Loss Hit
# # #             if ltp <= trade.stop_level:
# # #                 self.exit_trade(trade, ltp, "Hard Stop Loss Hit")
# # #                 continue

# # #             # Exit Condition 2: Target Hit (2R fixed)
# # #             if ltp >= trade.target_level:
# # #                 self.exit_trade(trade, ltp, "Target Hit (2R)")
# # #                 continue

# # #     def exit_trade(self, trade, ltp, reason):
# # #         """
# # #         Places the exit order and updates status to PENDING_EXIT.
# # #         Prevents duplicate exit orders using Redis Set.
# # #         """
# # #         if trade.status != 'OPEN': return
            
# # #         # CRITICAL FIX: Check if trade ID is already pending exit in Redis
# # #         if redis_client.sismember(self.exiting_trades_set, trade.id): return
            
# # #         try:
# # #             # Place Order
# # #             order_id = self._place_exit_order(trade)
            
# # #             # Update DB and Redis Set atomically
# # #             with transaction.atomic():
# # #                 trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
# # #                 trade_to_update.status = 'PENDING_EXIT'
# # #                 trade_to_update.exit_reason = reason
# # #                 trade_to_update.exit_order_id = order_id
# # #                 trade_to_update.save()
                
# # #                 # Add to Redis set to prevent future exit attempts (race condition fix)
# # #                 redis_client.sadd(self.exiting_trades_set, trade_to_update.id)
            
# # #             logger.info(f"CB: EXIT PLACED for {trade.symbol} ({reason}). Order ID: {order_id}")
            
# # #         except Exception as e:
# # #             logger.error(f"CB: Failed to place exit order for {trade.symbol}: {e}", exc_info=True)


# # #     def force_square_off(self, reason):
# # #         """Closes all remaining open positions at market close."""
# # #         for symbol, trade in list(self.open_trades.items()):
# # #             if trade.status == 'OPEN':
# # #                 try:
# # #                     # Pass None for LTP as we are forcing square off (price isn't the trigger)
# # #                     self.exit_trade(trade, None, reason) 
# # #                     time.sleep(0.1) # Respect API limits
# # #                 except Exception as e:
# # #                     logger.error(f"CB: Failed to place square-off order for {symbol}: {e}")

# # #     def _subscribe_candles_thread(self):
# # #         """Dedicated thread to listen for completed 1m candles via Redis PubSub."""
# # #         if not self.running: return
# # #         pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        
# # #         try:
# # #             pubsub.subscribe(CANDLE_CHANNEL)
# # #             logger.info(f"CB: Subscribed to candle channel {CANDLE_CHANNEL}")
# # #         except Exception:
# # #             logger.exception("CB: Failed to subscribe to candle channel")
# # #             return

# # #         for msg in pubsub.listen():
# # #             if not self.running: break
# # #             try:
# # #                 if msg is None or msg.get("type") != "message": continue
# # #                 raw = msg.get("data")
# # #                 if isinstance(raw, bytes): raw = raw.decode("utf-8")
# # #                 payload = json.loads(raw)
                
# # #                 if isinstance(payload, list) and payload: payload = payload[0]
                    
# # #                 now_time = dt.now(IST).time()
# # #                 if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
# # #                     self._process_candle(payload)
                    
# # #             except Exception:
# # #                 logger.exception("CB: Error processing candle pubsub message")


# # #     def run(self):
# # #         if not self.running: return
# # #         logger.info(f"CASH BREAKOUT: Starting client thread for user {self.account.user.username}")
        
# # #         # Start the dedicated thread for reading candles
# # #         threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_sub").start()

# # #         while self.running:
# # #             try:
# # #                 now_ts = time.time()
# # #                 self.account.refresh_from_db()

# # #                 self._try_enter_pending()

# # #                 self.monitor_trades()

# # #                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# # #                     self.reconcile_trades()
# # #                     self.last_reconcile_time = now_ts
                
# # #                 if not self.account.is_breakout_cash_active:
# # #                     logger.warning(f"CASH BREAKOUT ({self.account.user.username}): Strategy disabled via dashboard. Stopping thread.")
# # #                     self.running = False

# # #                 time.sleep(0.1) 

# # #             except Account.DoesNotExist:
# # #                 logger.error(f"CASH BREAKOUT ({self.account.user.username}): Account no longer exists. Stopping thread.")
# # #                 self.running = False
# # #             except Exception as e:
# # #                 logger.critical(f"CASH BREAKOUT ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
# # #                 self.running = False

# # #         logger.info(f"CASH BREAKOUT: Stopping client thread for user {self.account.user.username}")
        
# # #     def stop(self):
# # #         self.running = False

# # # model 2 
# # # import json
# # # import time
# # # import logging
# # # import threading
# # # from math import floor, ceil
# # # from datetime import datetime as dt, timedelta, date, time as dt_time
# # # from typing import Optional

# # # import pytz
# # # from django.db import transaction
# # # from django.db.models import Count 
# # # from django.db import models 
# # # from django.utils import timezone
# # # from django.conf import settings
# # # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # # import redis

# # # from trading.models import Account, CashBreakoutTrade
# # # from trading.utils import get_redis_connection, get_kite

# # # logger = logging.getLogger(__name__)
# # # IST = pytz.timezone('Asia/Kolkata')
# # # redis_client = get_redis_connection()

# # # # --- Configuration Constants (inherited from settings via models) ---
# # # CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
# # # LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
# # # PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
# # # ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.001)  # 0.1%
# # # STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.002)  # 0.2%
# # # RECONCILIATION_INTERVAL_SECONDS = 3
# # # API_CALL_LIMIT_PER_SECOND = 10
# # # RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# # # # --- Utility Helpers ---

# # # def _get_prev_day_high(redis_conn, symbol):
# # #     """Fetches previous day's high price for breakout reference."""
# # #     try:
# # #         raw = redis_conn.hget(PREV_DAY_HASH, symbol)
# # #         if not raw:
# # #             return None
# # #         parsed = json.loads(raw)
# # #         return float(parsed.get("high"))
# # #     except Exception:
# # #         return None

# # # def _parse_candle_ts(ts_str):
# # #     """Safely parses ISO timestamp strings to IST datetime objects."""
# # #     if not ts_str:
# # #         return timezone.now()
# # #     try:
# # #         dt_obj = dt.fromisoformat(ts_str)
# # #         if dt_obj.tzinfo is None:
# # #             return IST.localize(dt_obj)
# # #         return dt_obj.astimezone(IST)
# # #     except Exception:
# # #         return timezone.now()

# # # # --- Core Client Logic ---

# # # class CashBreakoutClient:
# # #     MAX_TRADES_PER_STOCK = 2 # Hardcoded limit for per-stock trades per day
# # #     DAILY_RESET_TIME = dt_time(20, 0, 0) # 8:00 PM IST

# # #     def __init__(self, account):
# # #         self.account = account
# # #         self.kite = get_kite(account)
# # #         self.running = True
# # #         self.last_reconcile_time = time.time()
# # #         self.open_trades = {}
# # #         self.pending_trades = {}
# # #         self.today_str = dt.now(IST).date().isoformat()
        
# # #         # --- Redis Synchronization Keys ---
# # #         self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
# # #         self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
# # #         self.active_entries_set = f"breakout_active_entries:{self.account.id}" 
# # #         self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}" 
# # #         self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"

# # #         if not redis_client:
# # #             logger.error(f"CASH BREAKOUT ({self.account.user.username}): Redis client unavailable. Disabling thread.")
# # #             self.running = False
# # #             return

# # #         self._load_trades_from_db()

# # #     def _daily_reset_trades(self):
# # #         """
# # #         Checks if the current time is past 8 PM IST and clears all trade data
# # #         (DB trades and Redis state) if the reset hasn't run yet.
# # #         """
# # #         now_ist = dt.now(IST)
# # #         reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME
        
# # #         target_reset_date = now_ist.date()
# # #         if now_ist.time() < dt_time(0, 30):
# # #              target_reset_date = now_ist.date() - timedelta(days=1)
        
# # #         reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

# # #         if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
# # #             logger.warning(f"CB ({self.account.user.username}): Executing daily reset. Clearing all trades and state for date {target_reset_date.isoformat()}")

# # #             try:
# # #                 # 1. Delete all existing trades for this user/account
# # #                 CashBreakoutTrade.objects.filter(account=self.account).delete()
                
# # #                 # 2. Clear Redis state specific to this account's engine
# # #                 with redis_client.pipeline() as pipe:
# # #                     pipe.delete(self.trade_count_key)
# # #                     pipe.delete(self.limit_reached_key)
# # #                     pipe.delete(self.active_entries_set)
# # #                     pipe.delete(self.exiting_trades_set)
# # #                     for key in redis_client.keys(f"{self.entry_lock_key_prefix}:*"):
# # #                          pipe.delete(key)
# # #                     pipe.execute()

# # #                 self.open_trades.clear()
# # #                 self.pending_trades.clear()
# # #                 logger.info(f"CB ({self.account.user.username}): Trade data and Redis state successfully reset.")

# # #             except Exception as e:
# # #                 logger.critical(f"CB ({self.account.user.username}): FAILED to execute full daily reset: {e}", exc_info=True)
# # #                 redis_client.delete(reset_flag_key)
        
# # #     def _load_trades_from_db(self):
# # #         """Load OPEN/PENDING trades into memory and update Redis Sets."""
# # #         try:
# # #             active_db = CashBreakoutTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT', 'PENDING', 'PENDING_ENTRY'])
            
# # #             self.open_trades = {}
# # #             self.pending_trades = {}
# # #             symbols_to_monitor = []
# # #             exiting_ids = []
            
# # #             for trade in active_db: 
# # #                 symbols_to_monitor.append(trade.symbol)
                
# # #                 if trade.status == 'OPEN' or trade.status == 'PENDING_EXIT':
# # #                     self.open_trades[trade.symbol] = trade
# # #                 if trade.status == 'PENDING' or trade.status == 'PENDING_ENTRY':
# # #                     self.pending_trades[trade.symbol] = trade
                    
# # #                 if trade.status == 'PENDING_EXIT':
# # #                     exiting_ids.append(trade.id)

# # #             with redis_client.pipeline() as pipe:
# # #                 pipe.delete(self.active_entries_set)
# # #                 pipe.delete(self.exiting_trades_set)
# # #                 if symbols_to_monitor:
# # #                     pipe.sadd(self.active_entries_set, *symbols_to_monitor)
# # #                 if exiting_ids:
# # #                     pipe.sadd(self.exiting_trades_set, *exiting_ids)
# # #                 pipe.execute()
            
# # #             logger.info(f"CB ({self.account.user.username}): Loaded {len(self.open_trades)} monitored trades, {len(self.pending_trades)} pending execution.")
# # #         except Exception as e:
# # #             logger.error(f"CB ({self.account.user.username}): Could not load trades from DB: {e}")

# # #     def _get_closed_trades_per_symbol(self) -> dict:
# # #         """Retrieves the count of CLOSED trades per symbol for the current day."""
# # #         today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        
# # #         closed_trades = CashBreakoutTrade.objects.filter(
# # #             account=self.account,
# # #             status='CLOSED',
# # #             created_at__gte=today_start
# # #         ).values('symbol').annotate(count=models.Count('symbol')) 

# # #         return {item['symbol']: item['count'] for item in closed_trades}


# # #     def _get_live_ohlc(self) -> dict:
# # #         """Fetch all live OHLC data from Redis."""
# # #         try:
# # #             raw = redis_client.get(LIVE_OHLC_KEY)
# # #             return json.loads(raw) if raw else {}
# # #         except Exception:
# # #             return {}
            
# # #     def _get_sectors(self, key) -> list:
# # #         """Fetch top/bottom sectors list from Redis."""
# # #         try:
# # #             raw = redis_client.get(key)
# # #             return json.loads(raw) if raw else []
# # #         except Exception:
# # #             return []
            
# # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4), retry=retry_if_not_exception_type(TokenException))
# # #     def _check_and_increment_trade_count(self, symbol) -> bool:
# # #         """Atomically checks and increments the daily total trade count (Global Limit)."""
# # #         max_trades_total = self.account.breakout_max_total_trades
        
# # #         lua_script = """
# # #         local total_key = KEYS[1]
# # #         local max_total = tonumber(ARGV[1])

# # #         -- 1. Check total limit
# # #         local total_count = tonumber(redis.call('GET', total_key) or 0)
# # #         if total_count >= max_total then
# # #             return 0
# # #         end
        
# # #         -- 2. Increment total and expire
# # #         redis.call('INCR', total_key)
# # #         redis.call('EXPIRE', total_key, 86400)
# # #         return 1
# # #         """
# # #         try:
# # #             return bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))

# # #         except redis.exceptions.ConnectionError as e:
# # #             logger.error(f"CB ({self.account.user.username}): Redis error in trade count check: {e}")
# # #             return False

# # #     def _calculate_quantity(self, entry_price, sl_price) -> int:
# # #         """Calculates maximum quantity based on per-trade stop loss amount."""
# # #         max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
# # #         risk_per_share = abs(entry_price - sl_price)
        
# # #         if risk_per_share <= 0.001: 
# # #             return 0
            
# # #         quantity = floor(max_loss_amount / risk_per_share)
# # #         return max(1, int(quantity))
        
# # #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# # #     def _place_order_with_retry(self, symbol, quantity, transaction_type, **kwargs):
# # #         """Place order with retry. Uses **kwargs to define product/order type/exchange."""
        
# # #         core_kwargs = {
# # #             'tradingsymbol': symbol,
# # #             'quantity': quantity,
# # #             'transaction_type': transaction_type,
# # #             'product': self.kite.PRODUCT_MIS, 
# # #             'order_type': self.kite.ORDER_TYPE_MARKET, 
# # #             'exchange': self.kite.EXCHANGE_NSE,
# # #             'variety': self.kite.VARIETY_REGULAR,
# # #         }
        
# # #         core_kwargs.update(kwargs)

# # #         return self.kite.place_order(**core_kwargs)


# # #     def _place_exit_order(self, trade):
# # #         """Place market order for exit (MIS product, always SELL since entry is BUY)."""
# # #         exit_transaction_type = 'SELL'
        
# # #         return self._place_order_with_retry(
# # #             trade.symbol, 
# # #             trade.quantity, 
# # #             exit_transaction_type, 
# # #             product=self.kite.PRODUCT_MIS,
# # #             order_type=self.kite.ORDER_TYPE_MARKET,
# # #             exchange=self.kite.EXCHANGE_NSE,
# # #         )

# # #     def _process_candle(self, candle_payload):
# # #         """Fired when a completed 1-minute candle is received. Creates PENDING trade if conditions are met."""
# # #         symbol = candle_payload.get("symbol")
        
# # #         if redis_client.sismember(self.active_entries_set, symbol):
# # #             logger.debug(f"CB: {symbol} skipped. Already in active transition or monitoring state.")
# # #             return

# # #         closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
# # #         if closed_count >= self.MAX_TRADES_PER_STOCK:
# # #             logger.debug(f"CB: {symbol} skipped. Max closed trades ({self.MAX_TRADES_PER_STOCK}) already reached.")
# # #             return

# # #         prev_high = _get_prev_day_high(redis_client, symbol)
# # #         if prev_high is None: return

# # #         low = float(candle_payload.get("low") or 0.0)
# # #         high = float(candle_payload.get("high") or 0.0)
# # #         vol = int(candle_payload.get("volume") or 0)
# # #         candle_open = float(candle_payload.get("open") or 0.0)
# # #         candle_close = float(candle_payload.get("close") or 0.0)

# # #         # --- Entry Filters ---
# # #         if not (candle_close > candle_open): return
# # #         if not (low < prev_high < candle_close): return
# # #         if not (candle_open< prev_high ): return
        
# # #         BREAKOUT_MAX_CANDLE_PCT = 0.007
# # #         ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
# # #         size_pct = (high - low) / ref_price if ref_price else 0.0
# # #         if size_pct > BREAKOUT_MAX_CANDLE_PCT: return

# # #         volume_price = vol * ref_price
# # #         if volume_price <= self.account.breakout_volume_price_threshold: return
        
# # #         if self.account.breakout_top_n_sectors > 0:
# # #             top_sectors = self._get_sectors('top_sectors')
# # #             allowed_sector_names = {s['symbol'] for s in top_sectors[:self.account.breakout_top_n_sectors]}
# # #             stock_sector = settings.STOCK_INDEX_MAPPING.get(symbol)
# # #             if stock_sector not in allowed_sector_names: return
# # #         # --- End Filters ---

# # #         # Build pending breakout levels
# # #         entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
# # #         sl_pct_amount = low * STOP_OFFSET_PCT
# # #         stop_level = low - sl_pct_amount
        
# # #         # Calculate initial target based on PENDING levels (R:R 1:2.1)
# # #         # This will be recalculated upon reconciliation using the actual fill price.
# # #         stop_distance_prelim = entry_level - stop_level 
# # #         target_level_prelim = entry_level + 2.1 * stop_distance_prelim 

# # #         # CRITICAL: Place trade record in DB and Redis SET atomically 
# # #         try:
# # #             with transaction.atomic():
# # #                 rec = CashBreakoutTrade.objects.create(
# # #                     user=self.account.user, account=self.account, symbol=symbol,
# # #                     candle_ts=_parse_candle_ts(candle_payload.get("ts")),
# # #                     candle_open=candle_open, candle_high=high, candle_low=low,
# # #                     candle_close=candle_close, candle_volume=vol, prev_day_high=prev_high,
# # #                     entry_level=round(entry_level, 6), stop_level=round(stop_level, 6), # Stop level is final (based on candle geometry)
# # #                     target_level=round(target_level_prelim, 6), # Tentative Target
# # #                     volume_price=volume_price,
# # #                     status="PENDING",
# # #                 )
# # #                 self.pending_trades[symbol] = rec
# # #                 redis_client.sadd(self.active_entries_set, symbol) # Flag symbol as actively monitored
# # #                 logger.info(f"CB: Registered PENDING breakout {symbol}. DB ID: {rec.id}")
# # #         except Exception:
# # #             logger.exception(f"CB: Failed to create PENDING trade for {symbol}. DB write failed.")
            
# # #     def _try_enter_pending(self):
# # #         """Checks if LTP crosses the entry level of any PENDING trade and attempts execution."""
# # #         if not self.pending_trades: return
            
# # #         live_ohlc = self._get_live_ohlc()
# # #         to_remove_from_pending = []

# # #         for symbol, trade in list(self.pending_trades.items()):
# # #             lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
# # #             if redis_client.exists(lock_key): continue

# # #             ltp_data = live_ohlc.get(symbol)
# # #             ltp = ltp_data.get('ltp', 0.0) if ltp_data else 0.0

# # #             now = dt.now(IST)
# # #             entry_end_dt = IST.localize(dt.combine(now.date(), self.account.breakout_entry_end_time))
            
# # #             # 2. Stop Level Before Entry Check / Timeout Check
# # #             if ltp < trade.stop_level or now > entry_end_dt:
# # #                 if trade.status == 'PENDING':
# # #                     trade.status = 'EXPIRED'
# # #                     trade.save()
# # #                     redis_client.srem(self.active_entries_set, symbol)
# # #                     logger.info(f"CB: {symbol} expired (Time or price moved past SL level).")
# # #                 to_remove_from_pending.append(symbol)
# # #                 continue

# # #             # 3. Entry Trigger Check
# # #             if ltp > trade.entry_level:
                
# # #                 # Acquire Execution Lock
# # #                 if not redis_client.set(lock_key, 'locked', nx=True, ex=5): continue
                
# # #                 try:
# # #                     # Final Checks before order placement:
# # #                     quantity = self._calculate_quantity(ltp, trade.stop_level)
# # #                     if quantity <= 0: raise ValueError(f"Calculated quantity is 0 or less (LTP:{ltp:.2f}, SL:{trade.stop_level:.2f})")
                    
# # #                     # Consume Global Trade Limit ATOMICALLY
# # #                     if self._check_and_increment_trade_count(symbol) == False: 
# # #                         raise Exception("Global trade limit exceeded.")
                    
# # #                     # Place Market Order
# # #                     order_id = self._place_order_with_retry(trade.symbol, quantity, 'BUY')
                    
# # #                     # Update database status immediately after successful order placement
# # #                     with transaction.atomic():
# # #                         trade.status = 'PENDING_ENTRY'
# # #                         trade.quantity = quantity
# # #                         trade.entry_order_id = order_id
# # #                         trade.save()
                    
# # #                     logger.info(f"CB: ENTRY ORDER PLACED for {symbol} @ {ltp} Qty={quantity}. Order ID: {order_id}")
                    
# # #                 except (Exception, ValueError) as e:
# # #                     logger.exception(f"CB: Failed entry for {symbol} (Order/Qty failure). Rolling back counter.")
                    
# # #                     self._rollback_trade_count() 
                    
# # #                     trade.status = 'FAILED_ENTRY'
# # #                     trade.save()
                    
# # #                     redis_client.srem(self.active_entries_set, symbol) 
                    
# # #                 finally:
# # #                     redis_client.delete(lock_key)
# # #                     to_remove_from_pending.append(symbol)


# # #         for symbol in to_remove_from_pending:
# # #             self.pending_trades.pop(symbol, None)

# # #     def _rollback_trade_count(self):
# # #         """Decrement global trade count in Redis after a failed/expired entry."""
# # #         try:
# # #             if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
# # #                 redis_client.decr(self.trade_count_key)
# # #         except Exception as e:
# # #             logger.warning(f"CB: Failed to decrement trade count on rollback: {e}")

# # #     @transaction.atomic
# # #     def reconcile_trades(self):
# # #         """
# # #         Reconcile PENDING_ENTRY/PENDING_EXIT orders.
# # #         This updates local memory (self.open_trades) and Redis sets.
# # #         """
# # #         all_pending_trades = CashBreakoutTrade.objects.select_for_update().filter(
# # #             account=self.account,
# # #             status__in=['PENDING_ENTRY', 'PENDING_EXIT']
# # #         )
# # #         if not all_pending_trades.exists(): return

# # #         for trade in all_pending_trades:
# # #             order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id
# # #             is_entry = trade.status == 'PENDING_ENTRY'

# # #             if not order_id:
# # #                 trade.status = 'FAILED_ENTRY' if is_entry else 'FAILED_EXIT'
# # #                 trade.save()
# # #                 if is_entry: self._rollback_trade_count()
# # #                 redis_client.srem(self.active_entries_set, trade.symbol)
# # #                 if not is_entry: redis_client.srem(self.exiting_trades_set, trade.id)
# # #                 continue
                
# # #             try:
# # #                 time.sleep(RECONCILE_SLEEP_PER_CALL)
# # #                 order_history = self.kite.order_history(order_id)
# # #                 last_order = order_history[-1] if order_history else {}
                
# # #                 if is_entry:
# # #                     if last_order.get('status') == 'COMPLETE' and last_order.get('filled_quantity', 0) > 0:
                        
# # #                         # Fetch executed price and calculate dynamic Target/SL (R:R 1:2.1)
# # #                         executed_entry_price = last_order['average_price']
# # #                         quantity = int(last_order['filled_quantity'])
                        
# # #                         # Recalculate Risk and Target using the actual executed price
# # #                         risk_per_share = executed_entry_price - trade.stop_level # Stop level is fixed to candle geometry
                        
# # #                         # Target Calculation: Entry Price + (2.1 * Risk)
# # #                         dynamic_target_level = executed_entry_price + (2.1 * risk_per_share)
                        
# # #                         trade.status = 'OPEN'
# # #                         trade.entry_price = executed_entry_price
# # #                         trade.quantity = quantity
# # #                         trade.entry_time = timezone.now()
# # #                         trade.target_level = dynamic_target_level
# # #                         trade.save()
                        
# # #                         self.open_trades[trade.symbol] = trade 
# # #                         self.pending_trades.pop(trade.symbol, None) 
# # #                         logger.info(f"CB: ENTRY reconciled to OPEN for {trade.symbol}. Entry={executed_entry_price:.2f}, Target={dynamic_target_level:.2f}")
                        
# # #                     elif last_order.get('status') in ['REJECTED', 'CANCELLED', 'FAILED']:
# # #                         self._rollback_trade_count()
# # #                         trade.status = 'FAILED_ENTRY'
# # #                         trade.save()
# # #                         self.pending_trades.pop(trade.symbol, None) 
# # #                         redis_client.srem(self.active_entries_set, trade.symbol)
                        
# # #                 elif trade.status == 'PENDING_EXIT':
# # #                     if last_order.get('status') == 'COMPLETE' and last_order.get('filled_quantity', 0) > 0:
# # #                         trade.status = 'CLOSED'
# # #                         trade.exit_price = last_order['average_price']
# # #                         trade.exit_time = timezone.now()
# # #                         pnl = (trade.exit_price - trade.entry_price) * trade.quantity
# # #                         trade.pnl = pnl
# # #                         trade.save()
                        
# # #                         self.open_trades.pop(trade.symbol, None) 
# # #                         redis_client.srem(self.exiting_trades_set, trade.id) 
# # #                         redis_client.srem(self.active_entries_set, trade.symbol) 
                        
# # #                         logger.info(f"CB: EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
# # #                     elif last_order.get('status') in ['REJECTED', 'CANCELLED', 'FAILED']:
# # #                         trade.status = 'OPEN'
# # #                         trade.exit_order_id = None
# # #                         trade.save()
# # #                         redis_client.srem(self.exiting_trades_set, trade.id)
# # #                         logger.warning(f"CB: EXIT failed ({last_order.get('status')}). Reverted {trade.symbol} to OPEN.")

# # #             except TokenException as e:
# # #                 logger.critical(f"CB: TOKEN EXPIRED during reconcile. Stopping thread. {e}")
# # #                 self.running = False
# # #                 break
# # #             except Exception as e:
# # #                 logger.error(f"CB: Reconcile error for trade {trade.id}: {e}", exc_info=True)


# # #     def monitor_trades(self):
# # #         """Monitors open trades for SL/Target/Square-off."""
# # #         if not self.open_trades: return

# # #         live_ohlc = self._get_live_ohlc()
        
# # #         # 1. Auto Square-off Check
# # #         now_time = dt.now(IST).time()
# # #         square_off_time = self.account.breakout_end_time
# # #         if now_time >= square_off_time:
# # #             self.force_square_off("Breakout End Time Reached")
# # #             return

# # #         for symbol, trade in list(self.open_trades.items()):
# # #             if trade.status != 'OPEN' or redis_client.sismember(self.exiting_trades_set, trade.id): continue
                
# # #             ltp_data = live_ohlc.get(symbol)
# # #             if not ltp_data: continue
                
# # #             ltp = ltp_data.get('ltp', 0.0)

# # #             # Exit Condition 1: Hard Stop Loss Hit (using reconciled stop_level)
# # #             if ltp <= trade.stop_level:
# # #                 self.exit_trade(trade, ltp, "Hard Stop Loss Hit")
# # #                 continue

# # #             # Exit Condition 2: Target Hit (using reconciled target_level)
# # #             if ltp >= trade.target_level:
# # #                 self.exit_trade(trade, ltp, "Target Hit (2.1R)")
# # #                 continue

# # #     def exit_trade(self, trade, ltp, reason):
# # #         """Places the exit order and updates status to PENDING_EXIT. Prevents duplicate exit orders using Redis Set."""
# # #         if trade.status != 'OPEN': return
            
# # #         if redis_client.sismember(self.exiting_trades_set, trade.id): return
            
# # #         try:
# # #             order_id = self._place_exit_order(trade)
            
# # #             with transaction.atomic():
# # #                 trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
# # #                 trade_to_update.status = 'PENDING_EXIT'
# # #                 trade_to_update.exit_reason = reason
# # #                 trade_to_update.exit_order_id = order_id
# # #                 trade_to_update.save()
                
# # #                 redis_client.sadd(self.exiting_trades_set, trade_to_update.id)
            
# # #             logger.info(f"CB: EXIT PLACED for {trade.symbol} ({reason}). Order ID: {order_id}")
            
# # #         except Exception as e:
# # #             logger.error(f"CB: Failed to place exit order for {trade.symbol}: {e}", exc_info=True)


# # #     def force_square_off(self, reason):
# # #         """Closes all remaining open positions at market close."""
# # #         for symbol, trade in list(self.open_trades.items()):
# # #             if trade.status == 'OPEN':
# # #                 try:
# # #                     self.exit_trade(trade, None, reason) 
# # #                     time.sleep(0.1) 
# # #                 except Exception as e:
# # #                     logger.error(f"CB: Failed to place square-off order for {symbol}: {e}")

# # #     def _subscribe_candles_thread(self):
# # #         """Dedicated thread to listen for completed 1m candles via Redis PubSub."""
# # #         if not self.running: return
# # #         pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        
# # #         try:
# # #             pubsub.subscribe(CANDLE_CHANNEL)
# # #             logger.info(f"CB: Subscribed to candle channel {CANDLE_CHANNEL}")
# # #         except Exception:
# # #             logger.exception("CB: Failed to subscribe to candle channel")
# # #             return

# # #         for msg in pubsub.listen():
# # #             if not self.running: break
# # #             try:
# # #                 if msg is None or msg.get("type") != "message": continue
# # #                 raw = msg.get("data")
# # #                 if isinstance(raw, bytes): raw = raw.decode("utf-8")
# # #                 payload = json.loads(raw)
                
# # #                 if isinstance(payload, list) and payload: payload = payload[0]
                    
# # #                 now_time = dt.now(IST).time()
# # #                 if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
# # #                     self._process_candle(payload)
                    
# # #             except Exception:
# # #                 logger.exception("CB: Error processing candle pubsub message")


# # #     def run(self):
# # #         if not self.running: return
# # #         logger.info(f"CASH BREAKOUT: Starting client thread for user {self.account.user.username}")
        
# # #         self._daily_reset_trades()
        
# # #         threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_sub").start()

# # #         while self.running:
# # #             try:
# # #                 now_ts = time.time()
# # #                 self.account.refresh_from_db()

# # #                 self._try_enter_pending()

# # #                 self.monitor_trades()

# # #                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# # #                     self.reconcile_trades()
# # #                     self.last_reconcile_time = now_ts
                
# # #                 if not self.account.is_breakout_cash_active:
# # #                     logger.warning(f"CASH BREAKOUT ({self.account.user.username}): Strategy disabled via dashboard. Stopping thread.")
# # #                     self.running = False

# # #                 time.sleep(0.1) 

# # #             except Account.DoesNotExist:
# # #                 logger.error(f"CASH BREAKOUT ({self.account.user.username}): Account no longer exists. Stopping thread.")
# # #                 self.running = False
# # #             except Exception as e:
# # #                 logger.critical(f"CASH BREAKOUT ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
# # #                 self.running = False

# # #         logger.info(f"CASH BREAKOUT: Stopping client thread for user {self.account.user.username}")
        
# # #     def stop(self):
# # #         self.running = False

# # #model 3
# # import json
# # import time
# # import logging
# # import threading
# # from math import floor, ceil
# # from datetime import datetime as dt, timedelta, date, time as dt_time
# # from typing import Optional

# # import pytz
# # from django.db import transaction
# # from django.db.models import Count 
# # from django.db import models 
# # from django.utils import timezone
# # from django.conf import settings
# # from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# # from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# # import redis

# # from trading.models import Account, CashBreakoutTrade
# # from trading.utils import get_redis_connection, get_kite

# # logger = logging.getLogger(__name__)
# # IST = pytz.timezone('Asia/Kolkata')
# # redis_client = get_redis_connection()

# # # --- Configuration Constants (inherited from settings via models) ---
# # CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
# # LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
# # PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
# # ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.001)  # 0.1%
# # STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.002)  # 0.2%
# # RECONCILIATION_INTERVAL_SECONDS = 3
# # API_CALL_LIMIT_PER_SECOND = 10
# # RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# # # --- Utility Helpers ---

# # def _get_prev_day_high(redis_conn, symbol):
# #     """Fetches previous day's high price for breakout reference."""
# #     try:
# #         raw = redis_conn.hget(PREV_DAY_HASH, symbol)
# #         if not raw:
# #             return None
# #         parsed = json.loads(raw)
# #         return float(parsed.get("high"))
# #     except Exception:
# #         return None

# # def _parse_candle_ts(ts_str):
# #     """Safely parses ISO timestamp strings to IST datetime objects."""
# #     if not ts_str:
# #         return timezone.now()
# #     try:
# #         dt_obj = dt.fromisoformat(ts_str)
# #         if dt_obj.tzinfo is None:
# #             return IST.localize(dt_obj)
# #         return dt_obj.astimezone(IST)
# #     except Exception:
# #         return timezone.now()

# # # --- Core Client Logic ---

# # class CashBreakoutClient:
# #     MAX_TRADES_PER_STOCK = 2 # Hardcoded limit for per-stock trades per day
# #     DAILY_RESET_TIME = dt_time(20, 0, 0) # 8:00 PM IST
# #     RISK_MULTIPLIER = 2.1 # Fixed Risk-Reward target multiplier (1:2.1)

# #     def __init__(self, account):
# #         self.account = account
# #         self.kite = get_kite(account)
# #         self.running = True
# #         self.last_reconcile_time = time.time()
# #         self.open_trades = {}
# #         self.pending_trades = {}
# #         self.today_str = dt.now(IST).date().isoformat()
        
# #         # --- Redis Synchronization Keys ---
# #         self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
# #         self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
# #         self.active_entries_set = f"breakout_active_entries:{self.account.id}" 
# #         self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}" 
# #         self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"

# #         if not redis_client:
# #             logger.error(f"CASH BREAKOUT ({self.account.user.username}): Redis client unavailable. Disabling thread.")
# #             self.running = False
# #             return

# #         self._load_trades_from_db()

# #     def _daily_reset_trades(self):
# #         """Checks if the current time is past 8 PM IST and clears all trade data."""
# #         now_ist = dt.now(IST)
# #         reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME
        
# #         target_reset_date = now_ist.date()
# #         if now_ist.time() < dt_time(0, 30):
# #              target_reset_date = now_ist.date() - timedelta(days=1)
        
# #         reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

# #         if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
# #             logger.warning(f"CB ({self.account.user.username}): Executing daily reset. Clearing all trades and state for date {target_reset_date.isoformat()}")

# #             try:
# #                 CashBreakoutTrade.objects.filter(account=self.account).delete()
                
# #                 with redis_client.pipeline() as pipe:
# #                     pipe.delete(self.trade_count_key)
# #                     pipe.delete(self.limit_reached_key)
# #                     pipe.delete(self.active_entries_set)
# #                     pipe.delete(self.exiting_trades_set)
# #                     for key in redis_client.keys(f"{self.entry_lock_key_prefix}:*"):
# #                          pipe.delete(key)
# #                     pipe.execute()

# #                 self.open_trades.clear()
# #                 self.pending_trades.clear()
# #                 logger.info(f"CB ({self.account.user.username}): Trade data and Redis state successfully reset.")

# #             except Exception as e:
# #                 logger.critical(f"CB ({self.account.user.username}): FAILED to execute full daily reset: {e}", exc_info=True)
# #                 redis_client.delete(reset_flag_key)
        
# #     def _load_trades_from_db(self):
# #         """Load OPEN/PENDING trades into memory and update Redis Sets."""
# #         try:
# #             active_db = CashBreakoutTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT', 'PENDING', 'PENDING_ENTRY'])
            
# #             self.open_trades = {}
# #             self.pending_trades = {}
# #             symbols_to_monitor = []
# #             exiting_ids = []
            
# #             for trade in active_db: 
# #                 symbols_to_monitor.append(trade.symbol)
                
# #                 if trade.status == 'OPEN' or trade.status == 'PENDING_EXIT':
# #                     self.open_trades[trade.symbol] = trade
# #                 if trade.status == 'PENDING' or trade.status == 'PENDING_ENTRY':
# #                     self.pending_trades[trade.symbol] = trade
                    
# #                 if trade.status == 'PENDING_EXIT':
# #                     exiting_ids.append(trade.id)

# #             with redis_client.pipeline() as pipe:
# #                 pipe.delete(self.active_entries_set)
# #                 pipe.delete(self.exiting_trades_set)
# #                 if symbols_to_monitor:
# #                     pipe.sadd(self.active_entries_set, *symbols_to_monitor)
# #                 if exiting_ids:
# #                     pipe.sadd(self.exiting_trades_set, *exiting_ids)
# #                 pipe.execute()
            
# #             logger.info(f"CB ({self.account.user.username}): Loaded {len(self.open_trades)} monitored trades, {len(self.pending_trades)} pending execution.")
# #         except Exception as e:
# #             logger.error(f"CB ({self.account.user.username}): Could not load trades from DB: {e}")

# #     def _get_closed_trades_per_symbol(self) -> dict:
# #         """Retrieves the count of CLOSED trades per symbol for the current day."""
# #         today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        
# #         closed_trades = CashBreakoutTrade.objects.filter(
# #             account=self.account,
# #             status='CLOSED',
# #             created_at__gte=today_start
# #         ).values('symbol').annotate(count=models.Count('symbol')) 

# #         return {item['symbol']: item['count'] for item in closed_trades}


# #     def _get_live_ohlc(self) -> dict:
# #         """Fetch all live OHLC data from Redis."""
# #         try:
# #             raw = redis_client.get(LIVE_OHLC_KEY)
# #             return json.loads(raw) if raw else {}
# #         except Exception:
# #             return {}
            
# #     def _get_sectors(self, key) -> list:
# #         """Fetch top/bottom sectors list from Redis."""
# #         try:
# #             raw = redis_client.get(key)
# #             return json.loads(raw) if raw else []
# #         except Exception:
# #             return []
            
# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4), retry=retry_if_not_exception_type(TokenException))
# #     def _check_and_increment_trade_count(self, symbol) -> bool:
# #         """Atomically checks and increments the daily total trade count (Global Limit)."""
# #         max_trades_total = self.account.breakout_max_total_trades
        
# #         lua_script = """
# #         local total_key = KEYS[1]
# #         local max_total = tonumber(ARGV[1])

# #         -- 1. Check total limit
# #         local total_count = tonumber(redis.call('GET', total_key) or 0)
# #         if total_count >= max_total then
# #             return 0
# #         end
        
# #         -- 2. Increment total and expire
# #         redis.call('INCR', total_key)
# #         redis.call('EXPIRE', total_key, 86400)
# #         return 1
# #         """
# #         try:
# #             return bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))

# #         except redis.exceptions.ConnectionError as e:
# #             logger.error(f"CB ({self.account.user.username}): Redis error in trade count check: {e}")
# #             return False

# #     def _calculate_quantity(self, entry_price, sl_price) -> int:
# #         """Calculates maximum quantity based on per-trade stop loss amount."""
# #         max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
# #         risk_per_share = abs(entry_price - sl_price)
        
# #         if risk_per_share <= 0.001: 
# #             return 0
            
# #         quantity = floor(max_loss_amount / risk_per_share)
# #         return max(1, int(quantity))
        
# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# #     def _place_order_with_retry(self, symbol, quantity, transaction_type, **kwargs):
# #         """Place order with retry. Uses **kwargs to define product/order type/exchange."""
        
# #         core_kwargs = {
# #             'tradingsymbol': symbol,
# #             'quantity': quantity,
# #             'transaction_type': transaction_type,
# #             'product': self.kite.PRODUCT_MIS, 
# #             'order_type': self.kite.ORDER_TYPE_MARKET, 
# #             'exchange': self.kite.EXCHANGE_NSE,
# #             'variety': self.kite.VARIETY_REGULAR,
# #         }
        
# #         core_kwargs.update(kwargs)

# #         return self.kite.place_order(**core_kwargs)


# #     def _place_exit_order(self, trade):
# #         """Place market order for exit (MIS product, always SELL since entry is BUY)."""
# #         exit_transaction_type = 'SELL'
        
# #         return self._place_order_with_retry(
# #             trade.symbol, 
# #             trade.quantity, 
# #             exit_transaction_type, 
# #             product=self.kite.PRODUCT_MIS,
# #             order_type=self.kite.ORDER_TYPE_MARKET,
# #             exchange=self.kite.EXCHANGE_NSE,
# #         )

# #     def _process_candle(self, candle_payload):
# #         """Fired when a completed 1-minute candle is received. Creates PENDING trade if conditions are met."""
# #         symbol = candle_payload.get("symbol")
        
# #         if redis_client.sismember(self.active_entries_set, symbol):
# #             logger.debug(f"CB: {symbol} skipped. Already in active transition or monitoring state.")
# #             return

# #         closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
# #         if closed_count >= self.MAX_TRADES_PER_STOCK:
# #             logger.debug(f"CB: {symbol} skipped. Max closed trades ({self.MAX_TRADES_PER_STOCK}) already reached.")
# #             return

# #         prev_high = _get_prev_day_high(redis_client, symbol)
# #         if prev_high is None: return

# #         low = float(candle_payload.get("low") or 0.0)
# #         high = float(candle_payload.get("high") or 0.0)
# #         vol = int(candle_payload.get("volume") or 0)
# #         candle_open = float(candle_payload.get("open") or 0.0)
# #         candle_close = float(candle_payload.get("close") or 0.0)

# #         # --- Entry Filters ---
# #         if not (candle_close > candle_open): return
# #         if not (low < prev_high < candle_close): return
# #         if not (candle_open< prev_high ): return
        
# #         BREAKOUT_MAX_CANDLE_PCT = 0.007
# #         ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
# #         size_pct = (high - low) / ref_price if ref_price else 0.0
# #         if size_pct > BREAKOUT_MAX_CANDLE_PCT: return

# #         volume_price = vol * ref_price
# #         if volume_price <= self.account.breakout_volume_price_threshold: return
        
# #         if self.account.breakout_top_n_sectors > 0:
# #             top_sectors = self._get_sectors('top_sectors')
# #             allowed_sector_names = {s['symbol'] for s in top_sectors[:self.account.breakout_top_n_sectors]}
# #             stock_sector = settings.STOCK_INDEX_MAPPING.get(symbol)
# #             if stock_sector not in allowed_sector_names: return
# #         # --- End Filters ---

# #         # Build initial PENDING levels (based on candle data)
# #         entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
# #         sl_pct_amount = low * STOP_OFFSET_PCT
# #         stop_level = low - sl_pct_amount
        
# #         # Tentative Target based on PENDING levels (R:R 1:2.1)
# #         stop_distance_prelim = entry_level - stop_level 
# #         target_level_prelim = entry_level + self.RISK_MULTIPLIER * stop_distance_prelim 

# #         # CRITICAL: Place trade record in DB and Redis SET atomically 
# #         try:
# #             with transaction.atomic():
# #                 rec = CashBreakoutTrade.objects.create(
# #                     user=self.account.user, account=self.account, symbol=symbol,
# #                     candle_ts=_parse_candle_ts(candle_payload.get("ts")),
# #                     candle_open=candle_open, candle_high=high, candle_low=low,
# #                     candle_close=candle_close, candle_volume=vol, prev_day_high=prev_high,
# #                     entry_level=round(entry_level, 6), 
# #                     stop_level=round(stop_level, 6), # Fixed SL based on candle geometry
# #                     target_level=round(target_level_prelim, 6), # Tentative Target
# #                     volume_price=volume_price,
# #                     status="PENDING",
# #                 )
# #                 self.pending_trades[symbol] = rec
# #                 redis_client.sadd(self.active_entries_set, symbol) # Flag symbol as actively monitored
# #                 logger.info(f"CB: Registered PENDING breakout {symbol}. DB ID: {rec.id}")
# #         except Exception:
# #             logger.exception(f"CB: Failed to create PENDING trade for {symbol}. DB write failed.")
            
# #     def _try_enter_pending(self):
# #         """Checks if LTP crosses the entry level of any PENDING trade and attempts execution."""
# #         if not self.pending_trades: return
            
# #         live_ohlc = self._get_live_ohlc()
# #         to_remove_from_pending = []

# #         for symbol, trade in list(self.pending_trades.items()):
# #             lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
# #             if redis_client.exists(lock_key): continue

# #             ltp_data = live_ohlc.get(symbol)
# #             ltp = ltp_data.get('ltp', 0.0) if ltp_data else 0.0

# #             now = dt.now(IST)
# #             entry_end_dt = IST.localize(dt.combine(now.date(), self.account.breakout_entry_end_time))
            
# #             # 2. Stop Level Before Entry Check / Timeout Check
# #             if ltp < trade.stop_level or now > entry_end_dt:
# #                 if trade.status == 'PENDING':
# #                     trade.status = 'EXPIRED'
# #                     trade.save()
# #                     redis_client.srem(self.active_entries_set, symbol)
# #                     logger.info(f"CB: {symbol} expired (Time or price moved past SL level).")
# #                 to_remove_from_pending.append(symbol)
# #                 continue

# #             # 3. Entry Trigger Check
# #             if ltp > trade.entry_level:
                
# #                 if not redis_client.set(lock_key, 'locked', nx=True, ex=5): continue
                
# #                 try:
# #                     quantity = self._calculate_quantity(ltp, trade.stop_level)
# #                     if quantity <= 0: raise ValueError(f"Calculated quantity is 0 or less (LTP:{ltp:.2f}, SL:{trade.stop_level:.2f})")
                    
# #                     if self._check_and_increment_trade_count(symbol) == False: 
# #                         raise Exception("Global trade limit exceeded.")
                    
# #                     order_id = self._place_order_with_retry(trade.symbol, quantity, 'BUY')
                    
# #                     # Update database status immediately after successful order placement
# #                     with transaction.atomic():
# #                         trade.status = 'PENDING_ENTRY'
# #                         trade.quantity = quantity
# #                         trade.entry_order_id = order_id
# #                         trade.save()
                    
# #                     logger.info(f"CB: ENTRY ORDER PLACED for {symbol} @ {ltp} Qty={quantity}. Order ID: {order_id}")
                    
# #                 except (Exception, ValueError) as e:
# #                     logger.exception(f"CB: Failed entry for {symbol} (Order/Qty failure). Rolling back counter.")
                    
# #                     self._rollback_trade_count() 
                    
# #                     trade.status = 'FAILED_ENTRY'
# #                     trade.save()
                    
# #                     redis_client.srem(self.active_entries_set, symbol) 
                    
# #                 finally:
# #                     redis_client.delete(lock_key)
# #                     to_remove_from_pending.append(symbol)


# #         for symbol in to_remove_from_pending:
# #             self.pending_trades.pop(symbol, None)

# #     def _rollback_trade_count(self):
# #         """Decrement global trade count in Redis after a failed/expired entry."""
# #         try:
# #             if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
# #                 redis_client.decr(self.trade_count_key)
# #         except Exception as e:
# #             logger.warning(f"CB: Failed to decrement trade count on rollback: {e}")

# #     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
# #     def _place_order_with_retry(self, symbol, quantity, transaction_type, **kwargs):
# #         """Place order with retry. Uses **kwargs to define product/order type/exchange."""
        
# #         core_kwargs = {
# #             'tradingsymbol': symbol,
# #             'quantity': quantity,
# #             'transaction_type': transaction_type,
# #             'product': self.kite.PRODUCT_MIS, 
# #             'order_type': self.kite.ORDER_TYPE_MARKET, 
# #             'exchange': self.kite.EXCHANGE_NSE,
# #             'variety': self.kite.VARIETY_REGULAR,
# #         }
        
# #         core_kwargs.update(kwargs)

# #         return self.kite.place_order(**core_kwargs)


# #     def _place_exit_order(self, trade):
# #         """Place market order for exit (MIS product, always SELL since entry is BUY)."""
# #         exit_transaction_type = 'SELL'
        
# #         return self._place_order_with_retry(
# #             trade.symbol, 
# #             trade.quantity, 
# #             exit_transaction_type, 
# #             product=self.kite.PRODUCT_MIS,
# #             order_type=self.kite.ORDER_TYPE_MARKET,
# #             exchange=self.kite.EXCHANGE_NSE,
# #         )

# #     # ------------------------------------------------------------------
# #     # Monitoring and Exit Logic
# #     # ------------------------------------------------------------------

# #     @transaction.atomic
# #     def reconcile_trades(self):
# #         """
# #         Reconcile PENDING_ENTRY/PENDING_EXIT orders.
# #         This updates local memory (self.open_trades) and Redis sets.
# #         """
# #         all_pending_trades = CashBreakoutTrade.objects.select_for_update().filter(
# #             account=self.account,
# #             status__in=['PENDING_ENTRY', 'PENDING_EXIT']
# #         )
# #         if not all_pending_trades.exists(): return

# #         for trade in all_pending_trades:
# #             order_id = trade.entry_order_id if trade.status == 'PENDING_ENTRY' else trade.exit_order_id
# #             is_entry = trade.status == 'PENDING_ENTRY'

# #             if not order_id:
# #                 trade.status = 'FAILED_ENTRY' if is_entry else 'FAILED_EXIT'
# #                 trade.save()
# #                 if is_entry: self._rollback_trade_count()
# #                 redis_client.srem(self.active_entries_set, trade.symbol)
# #                 if not is_entry: redis_client.srem(self.exiting_trades_set, trade.id)
# #                 continue
                
# #             try:
# #                 time.sleep(RECONCILE_SLEEP_PER_CALL)
# #                 order_history = self.kite.order_history(order_id)
# #                 last_order = order_history[-1] if order_history else {}
                
# #                 if is_entry:
# #                     if last_order.get('status') == 'COMPLETE' and last_order.get('filled_quantity', 0) > 0:
                        
# #                         # Fetch executed price
# #                         executed_entry_price = last_order['average_price']
# #                         quantity = int(last_order['filled_quantity'])
                        
# #                         # Recalculate Risk and Target using the actual executed price (R:R 1:2.1)
# #                         risk_per_share = executed_entry_price - trade.stop_level # Stop level is fixed to candle geometry
# #                         dynamic_target_level = executed_entry_price + (self.RISK_MULTIPLIER * risk_per_share)
                        
# #                         trade.status = 'OPEN'
# #                         trade.entry_price = executed_entry_price
# #                         trade.quantity = quantity
# #                         trade.entry_time = timezone.now()
# #                         trade.target_level = dynamic_target_level
# #                         trade.save()
                        
# #                         self.open_trades[trade.symbol] = trade 
# #                         self.pending_trades.pop(trade.symbol, None) 
# #                         logger.info(f"CB: ENTRY reconciled to OPEN for {trade.symbol}. Entry={executed_entry_price:.2f}, Target={dynamic_target_level:.2f}")
                        
# #                     elif last_order.get('status') in ['REJECTED', 'CANCELLED', 'FAILED']:
# #                         self._rollback_trade_count()
# #                         trade.status = 'FAILED_ENTRY'
# #                         trade.save()
# #                         self.pending_trades.pop(trade.symbol, None) 
# #                         redis_client.srem(self.active_entries_set, trade.symbol)
                        
# #                 elif trade.status == 'PENDING_EXIT':
# #                     if last_order.get('status') == 'COMPLETE' and last_order.get('filled_quantity', 0) > 0:
# #                         trade.status = 'CLOSED'
# #                         trade.exit_price = last_order['average_price']
# #                         trade.exit_time = timezone.now()
# #                         pnl = (trade.exit_price - trade.entry_price) * trade.quantity
# #                         trade.pnl = pnl
# #                         trade.save()
                        
# #                         self.open_trades.pop(trade.symbol, None) 
# #                         redis_client.srem(self.exiting_trades_set, trade.id) 
# #                         redis_client.srem(self.active_entries_set, trade.symbol) 
                        
# #                         logger.info(f"CB: EXIT reconciled to CLOSED for {trade.symbol}. PNL: {pnl:.2f}")
# #                     elif last_order.get('status') in ['REJECTED', 'CANCELLED', 'FAILED']:
# #                         trade.status = 'OPEN'
# #                         trade.exit_order_id = None
# #                         trade.save()
# #                         redis_client.srem(self.exiting_trades_set, trade.id)
# #                         logger.warning(f"CB: EXIT failed ({last_order.get('status')}). Reverted {trade.symbol} to OPEN.")

# #             except TokenException as e:
# #                 logger.critical(f"CB: TOKEN EXPIRED during reconcile. Stopping thread. {e}")
# #                 self.running = False
# #                 break
# #             except Exception as e:
# #                 logger.error(f"CB: Reconcile error for trade {trade.id}: {e}", exc_info=True)


# #     def monitor_trades(self):
# #         """Monitors open trades for SL/Target/Square-off."""
# #         if not self.open_trades: return

# #         live_ohlc = self._get_live_ohlc()
        
# #         # 1. Auto Square-off Check
# #         now_time = dt.now(IST).time()
# #         square_off_time = self.account.breakout_end_time
# #         if now_time >= square_off_time:
# #             self.force_square_off("Breakout End Time Reached")
# #             return

# #         for symbol, trade in list(self.open_trades.items()):
# #             if trade.status != 'OPEN' or redis_client.sismember(self.exiting_trades_set, trade.id): continue
                
# #             ltp_data = live_ohlc.get(symbol)
# #             if not ltp_data: continue
                
# #             ltp = ltp_data.get('ltp', 0.0)
            
# #             # --- COST SL MONITORING ---
# #             if trade.is_cost_sl_enabled:
                
# #                 # Calculate the CSL Trigger Price (Entry Price + R*Multiplier)
# #                 # The fixed risk is Entry - SL_Level
# #                 risk_per_share = trade.entry_price - trade.stop_level
                
# #                 csl_multiplier_str = trade.cost_sl_setting.replace('R', '')
                
# #                 if csl_multiplier_str == 'COST':
# #                     # Option: 'COST' (Exit at entry price)
# #                     csl_exit_level = trade.entry_price
# #                 else:
# #                     # Option: 1:1.25R, 1:1.50R, 1:1.75R
# #                     try:
# #                         csl_multiplier = float(csl_multiplier_str)
# #                         # CSL Exit Level = Entry Price - (Risk * (1 - Multiplier))
# #                         # Wait until profit hits CSL Multiplier (e.g., 1.5R) then set CSL to 1R (Exit at entry + 1*risk)
# #                         # We use the current R:R to see if CSL should be active.

# #                         # Current Profit = LTP - Entry Price
# #                         current_profit = ltp - trade.entry_price
                        
# #                         # CSL Trigger Price (Profit Lock-in = Initial Risk * (Multiplier - 1))
# #                         # CSL Price = Entry Price + (Risk * (Multiplier - 1))
# #                         csl_trigger_level = trade.entry_price + (risk_per_share * (csl_multiplier - 1))
                        
# #                         # We only monitor for exit if the stock has already fallen from its high
# #                         # and is now below the CSL target but above the stop level.
                        
# #                         # CSL Exit Condition: If current price falls back to the original entry price or below, 
# #                         # but ONLY if the trade already hit 1:X R:R
# #                         if current_profit >= (csl_multiplier * risk_per_share):
# #                              # If stock hits the defined R:R, the new SL becomes the entry price
# #                              # Since we don't track high water mark here, a simplified logic: 
# #                              # If price falls back to entry, exit.
# #                              csl_exit_level = trade.entry_price
# #                         else:
# #                              # CSL is not active yet, continue monitoring normal SL
# #                              csl_exit_level = None # Defer CSL exit logic
                             
# #                     except ValueError:
# #                         csl_exit_level = None # Invalid CSL setting
                        
# #                 if csl_exit_level is not None and ltp <= csl_exit_level:
# #                     self.exit_trade(trade, ltp, f"Cost SL Hit ({trade.cost_sl_setting})")
# #                     continue
# #             # --- END COST SL MONITORING ---


# #             # Exit Condition 1: Hard Stop Loss Hit (Normal SL)
# #             if ltp <= trade.stop_level:
# #                 self.exit_trade(trade, ltp, "Hard Stop Loss Hit")
# #                 continue

# #             # Exit Condition 2: Target Hit (2.1R)
# #             if ltp >= trade.target_level:
# #                 self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
# #                 continue

# #     def exit_trade(self, trade, ltp, reason):
# #         """Places the exit order and updates status to PENDING_EXIT. Prevents duplicate exit orders using Redis Set."""
# #         if trade.status != 'OPEN': return
            
# #         if redis_client.sismember(self.exiting_trades_set, trade.id): return
            
# #         try:
# #             order_id = self._place_exit_order(trade)
            
# #             with transaction.atomic():
# #                 trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
# #                 trade_to_update.status = 'PENDING_EXIT'
# #                 trade_to_update.exit_reason = reason
# #                 trade_to_update.exit_order_id = order_id
# #                 trade_to_update.save()
                
# #                 redis_client.sadd(self.exiting_trades_set, trade_to_update.id)
            
# #             logger.info(f"CB: EXIT PLACED for {trade.symbol} ({reason}). Order ID: {order_id}")
            
# #         except Exception as e:
# #             logger.error(f"CB: Failed to place exit order for {trade.symbol}: {e}", exc_info=True)


# #     def force_square_off(self, reason):
# #         """Closes all remaining open positions at market close."""
# #         for symbol, trade in list(self.open_trades.items()):
# #             if trade.status == 'OPEN':
# #                 try:
# #                     self.exit_trade(trade, None, reason) 
# #                     time.sleep(0.1) 
# #                 except Exception as e:
# #                     logger.error(f"CB: Failed to place square-off order for {symbol}: {e}")

# #     def _subscribe_candles_thread(self):
# #         """Dedicated thread to listen for completed 1m candles via Redis PubSub."""
# #         if not self.running: return
# #         pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        
# #         try:
# #             pubsub.subscribe(CANDLE_CHANNEL)
# #             logger.info(f"CB: Subscribed to candle channel {CANDLE_CHANNEL}")
# #         except Exception:
# #             logger.exception("CB: Failed to subscribe to candle channel")
# #             return

# #         for msg in pubsub.listen():
# #             if not self.running: break
# #             try:
# #                 if msg is None or msg.get("type") != "message": continue
# #                 raw = msg.get("data")
# #                 if isinstance(raw, bytes): raw = raw.decode("utf-8")
# #                 payload = json.loads(raw)
                
# #                 if isinstance(payload, list) and payload: payload = payload[0]
                    
# #                 now_time = dt.now(IST).time()
# #                 if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
# #                     self._process_candle(payload)
                    
# #             except Exception:
# #                 logger.exception("CB: Error processing candle pubsub message")


# #     def run(self):
# #         if not self.running: return
# #         logger.info(f"CASH BREAKOUT: Starting client thread for user {self.account.user.username}")
        
# #         self._daily_reset_trades()
        
# #         threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_sub").start()

# #         while self.running:
# #             try:
# #                 now_ts = time.time()
# #                 self.account.refresh_from_db()

# #                 self._try_enter_pending()

# #                 self.monitor_trades()

# #                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
# #                     self.reconcile_trades()
# #                     self.last_reconcile_time = now_ts
                
# #                 if not self.account.is_breakout_cash_active:
# #                     logger.warning(f"CASH BREAKOUT ({self.account.user.username}): Strategy disabled via dashboard. Stopping thread.")
# #                     self.running = False

# #                 time.sleep(0.1) 

# #             except Account.DoesNotExist:
# #                 logger.error(f"CASH BREAKOUT ({self.account.user.username}): Account no longer exists. Stopping thread.")
# #                 self.running = False
# #             except Exception as e:
# #                 logger.critical(f"CASH BREAKOUT ({self.account.user.username}): UNHANDLED CRITICAL ERROR in run loop: {e}. THREAD STOPPING.", exc_info=True)
# #                 self.running = False

# #         logger.info(f"CASH BREAKOUT: Stopping client thread for user {self.account.user.username}")
        
# #     def stop(self):
# #         self.running = False

# #model 5

# """
# Refactored CashBreakout client module
# - Clearer comments and docstrings
# - Consistent logging at key decision points and error handlers
# - Defensive checks for Redis/Kite availability
# - Minor structural improvements for readability

# NOTE: This file preserves original algorithmic behaviour while improving
# observability and maintainability. Adjust configuration constants and
# account field names to match your models/settings if different.
# """

# import json
# import time
# import logging
# import threading
# from math import floor
# from datetime import datetime as dt, timedelta, date, time as dt_time
# from typing import Dict, Optional, Any

# import pytz
# from django.db import transaction, models
# from django.utils import timezone
# from django.conf import settings
# from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
# import redis

# from kiteconnect.exceptions import TokenException
# from trading.models import Account, CashBreakoutTrade
# from trading.utils import get_redis_connection, get_kite

# logger = logging.getLogger(__name__)
# IST = pytz.timezone("Asia/Kolkata")
# redis_client = get_redis_connection()

# # ---------------------------------------------------------------------------
# # Configuration constants (can be overridden from Django settings)
# # ---------------------------------------------------------------------------
# CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
# LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
# PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
# ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)  # 0.1%
# STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)    # 0.2%
# BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007)  # 0.7%
# RECONCILIATION_INTERVAL_SECONDS = getattr(settings, "BREAKOUT_RECON_INTERVAL", 3)
# API_CALL_LIMIT_PER_SECOND = getattr(settings, "BREAKOUT_API_CALL_LIMIT_PER_SECOND", 10)
# RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND

# # ---------------------------------------------------------------------------
# # Helper functions
# # ---------------------------------------------------------------------------

# def _get_prev_day_high(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
#     """Return the previous day high for `symbol` from Redis (or None)."""
#     try:
#         raw = redis_conn.hget(PREV_DAY_HASH, symbol)
#         if not raw:
#             return None
#         parsed = json.loads(raw)
#         return float(parsed.get("high")) if parsed.get("high") is not None else None
#     except Exception as e:
#         logger.exception("_get_prev_day_high: failed to read prev day high for %s: %s", symbol, e)
#         return None


# def _parse_candle_ts(ts_str: Optional[str]) -> dt:
#     """Parse ISO timestamp to timezone-aware IST datetime. If parsing fails, return now()."""
#     if not ts_str:
#         return timezone.now()
#     try:
#         dt_obj = dt.fromisoformat(ts_str)
#         if dt_obj.tzinfo is None:
#             return IST.localize(dt_obj)
#         return dt_obj.astimezone(IST)
#     except Exception:
#         logger.warning("_parse_candle_ts: failed to parse '%s', falling back to now()", ts_str)
#         return timezone.now()

# # ---------------------------------------------------------------------------
# # Main Client Class
# # ---------------------------------------------------------------------------

# class CashBreakoutClient:
#     """Client that monitors 1-minute candles and executes breakout entries/exits.

#     Responsibilities:
#     - Subscribe to a Redis candle pubsub channel
#     - Create PENDING breakout trades when entry filters are met
#     - Attempt market entry when LTP crosses entry level
#     - Monitor OPEN trades for SL/Target/Cost-SL and force square-off on end-of-day
#     - Reconcile pending orders using Kite order history
#     """

#     MAX_TRADES_PER_STOCK = 2
#     DAILY_RESET_TIME = dt_time(20, 0, 0)  # 20:00 IST daily reset
#     RISK_MULTIPLIER = 2.1

#     def __init__(self, account: Account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.running = True
#         self.last_reconcile_time = time.time()
#         self.open_trades: Dict[str, CashBreakoutTrade] = {}
#         self.pending_trades: Dict[str, CashBreakoutTrade] = {}
#         self.today_str = dt.now(IST).date().isoformat()

#         # Redis keys
#         self.limit_reached_key = f"breakout_limit_reached:{self.account.id}:{self.today_str}"
#         self.trade_count_key = f"breakout_trade_count:{self.account.id}:{self.today_str}"
#         self.active_entries_set = f"breakout_active_entries:{self.account.id}"
#         self.exiting_trades_set = f"breakout_exiting_trades:{self.account.id}"
#         self.entry_lock_key_prefix = f"cb_entry_lock:{self.account.id}"
#         self.daily_pnl_key = f"cb_daily_realized_pnl:{self.account.id}:{self.today_str}"

#         if not redis_client:
#             logger.error("CashBreakoutClient: Redis is unavailable; disabling client for account=%s", self.account)
#             self.running = False
#             return

#         # Pre-load any existing DB trades into memory/redis state
#         self._load_trades_from_db()
#         logger.debug("CashBreakoutClient initialized for account %s", self.account)

#     # ------------------- Daily housekeeping -------------------
#     def _daily_reset_trades(self) -> None:
#         """Resets DB + Redis state once per day after DAILY_RESET_TIME. Idempotent by using a redis flag."""
#         now_ist = dt.now(IST)
#         reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME

#         target_reset_date = now_ist.date()
#         if now_ist.time() < dt_time(0, 30):
#             # If shortly after midnight, attribute reset to previous day (keeps consistent daily buckets)
#             target_reset_date = now_ist.date() - timedelta(days=1)

#         reset_flag_key = f"cb_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

#         if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
#             logger.warning("CB(%s): Performing daily reset for date=%s", self.account.user.username, target_reset_date)
#             try:
#                 CashBreakoutTrade.objects.filter(account=self.account).delete()
#                 with redis_client.pipeline() as pipe:
#                     pipe.delete(self.trade_count_key)
#                     pipe.delete(self.limit_reached_key)
#                     pipe.delete(self.active_entries_set)
#                     pipe.delete(self.exiting_trades_set)
#                     pipe.delete(self.daily_pnl_key)
#                     for key in redis_client.keys(f"{self.entry_lock_key_prefix}:*"):
#                         pipe.delete(key)
#                     pipe.execute()

#                 self.open_trades.clear()
#                 self.pending_trades.clear()
#                 logger.info("CB(%s): Daily reset complete.", self.account.user.username)
#             except Exception as e:
#                 # If we fail, clear the flag so the system can attempt again
#                 logger.critical("CB(%s): Daily reset failed: %s", self.account.user.username, e, exc_info=True)
#                 redis_client.delete(reset_flag_key)

#     # ------------------- DB/Redis loading -------------------
#     def _load_trades_from_db(self) -> None:
#         """Load active trades from DB into local memory and set Redis membership accordingly."""
#         try:
#             active_db = CashBreakoutTrade.objects.filter(
#                 account=self.account,
#                 status__in=["OPEN", "PENDING_EXIT", "PENDING", "PENDING_ENTRY"],
#             )

#             self.open_trades.clear()
#             self.pending_trades.clear()
#             symbols_to_monitor = []
#             exiting_ids = []

#             for trade in active_db:
#                 symbols_to_monitor.append(trade.symbol)
#                 if trade.status in ("OPEN", "PENDING_EXIT"):
#                     self.open_trades[trade.symbol] = trade
#                 if trade.status in ("PENDING", "PENDING_ENTRY"):
#                     self.pending_trades[trade.symbol] = trade
#                 if trade.status == "PENDING_EXIT":
#                     exiting_ids.append(trade.id)

#             with redis_client.pipeline() as pipe:
#                 pipe.delete(self.active_entries_set)
#                 pipe.delete(self.exiting_trades_set)
#                 if symbols_to_monitor:
#                     pipe.sadd(self.active_entries_set, *symbols_to_monitor)
#                 if exiting_ids:
#                     pipe.sadd(self.exiting_trades_set, *exiting_ids)
#                 pipe.execute()

#             logger.info("CB(%s): Loaded %d open trades and %d pending trades from DB.",
#                         self.account.user.username, len(self.open_trades), len(self.pending_trades))
#         except Exception as e:
#             logger.exception("CB(%s): _load_trades_from_db failed: %s", self.account.user.username, e)

#     def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
#         """Return a mapping symbol -> closed trades count for today."""
#         today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
#         closed_qs = CashBreakoutTrade.objects.filter(
#             account=self.account, status="CLOSED", created_at__gte=today_start
#         ).values("symbol").annotate(count=models.Count("symbol"))
#         return {item["symbol"]: item["count"] for item in closed_qs}

#     def _get_live_ohlc(self) -> Dict[str, Any]:
#         """Fetch the cached live OHLC dictionary from Redis. Return empty dict on failure."""
#         try:
#             raw = redis_client.get(LIVE_OHLC_KEY)
#             return json.loads(raw) if raw else {}
#         except Exception:
#             logger.exception("CB: Failed to get live OHLC from Redis")
#             return {}

#     def _get_sectors(self, key: str) -> list:
#         """Get sector list from Redis (used for top-N sector filtering)."""
#         try:
#             raw = redis_client.get(key)
#             return json.loads(raw) if raw else []
#         except Exception:
#             logger.exception("CB: Failed to load sectors for key %s", key)
#             return []

#     # ------------------- Redis atomic trade count check -------------------
#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
#            retry=retry_if_not_exception_type(TokenException))
#     def _check_and_increment_trade_count(self, symbol: str) -> bool:
#         """Atomically ensure the global daily trade limit is not exceeded.

#         Returns True if increment successful (trade allowed), False otherwise.
#         """
#         max_trades_total = getattr(self.account, "breakout_max_total_trades", 9999)

#         lua_script = """
#         local total_key = KEYS[1]
#         local max_total = tonumber(ARGV[1])
#         local total_count = tonumber(redis.call('GET', total_key) or 0)
#         if total_count >= max_total then
#             return 0
#         end
#         redis.call('INCR', total_key)
#         redis.call('EXPIRE', total_key, 86400)
#         return 1
#         """
#         try:
#             allowed = bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))
#             logger.debug("CB: _check_and_increment_trade_count for %s -> %s", symbol, allowed)
#             return allowed
#         except redis.exceptions.ConnectionError as e:
#             logger.error("CB: Redis connection error when checking trade count: %s", e)
#             return False

#     # ------------------- Quantity calculation -------------------
#     def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
#         """Compute allowed quantity so that worst-case loss (entry->SL) <= breakout_per_trade_sl_amount.

#         Returns at least 1 if possible, otherwise 0 when risk per share is negligable or config missing.
#         """
#         try:
#             max_loss_amount = float(self.account.breakout_per_trade_sl_amount)
#         except Exception:
#             logger.exception("CB: Invalid breakout_per_trade_sl_amount configured for account %s", self.account)
#             return 0

#         risk_per_share = abs(entry_price - sl_price)
#         if risk_per_share <= 0.001:
#             logger.warning("CB: Risk per share too small (%.6f). Aborting qty calc.", risk_per_share)
#             return 0

#         qty = floor(max_loss_amount / risk_per_share)
#         qty = max(0, int(qty))
#         logger.debug("CB: Calculated qty=%d (risk_per_share=%.4f, max_loss=%.2f)", qty, risk_per_share, max_loss_amount)
#         return qty

#     # ------------------- Order placement helpers -------------------
#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
#            retry=retry_if_not_exception_type(TokenException))
#     def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
#         """Place an order via Kite (wrapped to allow retry on transient failures)."""
#         core_kwargs = {
#             "tradingsymbol": symbol,
#             "quantity": quantity,
#             "transaction_type": transaction_type,
#             "product": self.kite.PRODUCT_MIS,
#             "order_type": self.kite.ORDER_TYPE_MARKET,
#             "exchange": self.kite.EXCHANGE_NSE,
#             "variety": self.kite.VARIETY_REGULAR,
#         }
#         core_kwargs.update(kwargs)
#         logger.debug("CB: Placing %s order for %s qty=%s", transaction_type, symbol, quantity)
#         return self.kite.place_order(**core_kwargs)

#     def _place_exit_order(self, trade: CashBreakoutTrade) -> Any:
#         """Place a market SELL order to exit an open BUY position."""
#         return self._place_order_with_retry(trade.symbol, trade.quantity, "SELL")

#     # ------------------- Candle processing & entry creation -------------------
#     def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
#         """Triggered when a completed 1-minute candle is received.

#         If the candle satisfies all entry filters, create a PENDING trade in DB and add
#         the symbol to Redis active-entries set for further LTP monitoring.
#         """
#         symbol = candle_payload.get("symbol")
#         if not symbol:
#             logger.debug("CB: Received candle without symbol, ignoring")
#             return

#         # Avoid concurrent duplicate registration for the same symbol
#         if redis_client.sismember(self.active_entries_set, symbol):
#             logger.debug("CB: %s is already actively monitored. Skipping candle.", symbol)
#             return

#         # Respect per-symbol daily max trades
#         closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
#         if closed_count >= self.MAX_TRADES_PER_STOCK:
#             logger.debug("CB: %s skipped - reached max closed trades for today (%d)", symbol, closed_count)
#             return

#         prev_high = _get_prev_day_high(redis_client, symbol)
#         if prev_high is None:
#             logger.debug("CB: prev day high missing for %s - skipping", symbol)
#             return

#         # Extract candle fields defensively
#         try:
#             low = float(candle_payload.get("low") or 0.0)
#             high = float(candle_payload.get("high") or 0.0)
#             vol = int(candle_payload.get("volume") or 0)
#             candle_open = float(candle_payload.get("open") or 0.0)
#             candle_close = float(candle_payload.get("close") or 0.0)
#         except Exception:
#             logger.exception("CB: Invalid candle payload for %s: %s", symbol, candle_payload)
#             return

#         # --- Entry Filters (explicit & logged) ---
#         if not (candle_close > candle_open):
#             logger.debug("CB(%s): Candle not bullish (open=%.2f close=%.2f).", symbol, candle_open, candle_close)
#             return

#         if not (low < prev_high < candle_close):
#             logger.debug("CB(%s): prev_high=%.3f not inside (low=%.3f, close=%.3f)", symbol, prev_high, low, candle_close)
#             return

#         if not (candle_open < prev_high):
#             logger.debug("CB(%s): candle opened above prev_high (open=%.3f prev_high=%.3f)", symbol, candle_open, prev_high)
#             return

#         ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
#         size_pct = (high - low) / ref_price if ref_price else 0.0
#         if size_pct > BREAKOUT_MAX_CANDLE_PCT:
#             logger.debug("CB(%s): Candle too large (size_pct=%.4f > %.4f).", symbol, size_pct, BREAKOUT_MAX_CANDLE_PCT)
#             return

#         volume_price = vol * ref_price
#         if volume_price <= getattr(self.account, "breakout_volume_price_threshold", 0):
#             logger.debug("CB(%s): Volume-price below threshold (vp=%.2f).", symbol, volume_price)
#             return

#         # Optional sector whitelist
#         if getattr(self.account, "breakout_top_n_sectors", 0) > 0:
#             top_sectors = self._get_sectors("top_sectors")
#             allowed = {s.get("symbol") for s in top_sectors[: self.account.breakout_top_n_sectors]}
#             stock_sector = settings.STOCK_INDEX_MAPPING.get(symbol)
#             if stock_sector not in allowed:
#                 logger.debug("CB(%s): Sector '%s' not in allowed top sectors.", symbol, stock_sector)
#                 return

#         # Compute PENDING entry / stop / tentative target
#         entry_level = high * (1.0 + ENTRY_OFFSET_PCT)
#         stop_level = low - (low * STOP_OFFSET_PCT)
#         stop_distance_prelim = entry_level - stop_level
#         target_level_prelim = entry_level + (self.RISK_MULTIPLIER * stop_distance_prelim)

#         try:
#             with transaction.atomic():
#                 rec = CashBreakoutTrade.objects.create(
#                     user=self.account.user,
#                     account=self.account,
#                     symbol=symbol,
#                     candle_ts=_parse_candle_ts(candle_payload.get("ts")),
#                     candle_open=candle_open,
#                     candle_high=high,
#                     candle_low=low,
#                     candle_close=candle_close,
#                     candle_volume=vol,
#                     prev_day_high=prev_high,
#                     entry_level=round(entry_level, 6),
#                     stop_level=round(stop_level, 6),
#                     target_level=round(target_level_prelim, 6),
#                     volume_price=volume_price,
#                     status="PENDING",
#                 )

#                 self.pending_trades[symbol] = rec
#                 redis_client.sadd(self.active_entries_set, symbol)
#                 logger.info("CB: Registered PENDING breakout %s (db_id=%s, entry=%.4f stop=%.4f)",
#                             symbol, rec.id, entry_level, stop_level)
#         except Exception as e:
#             logger.exception("CB: Failed to create PENDING trade for %s: %s", symbol, e)

#     # ------------------- Attempt entry when LTP crosses entry level -------------------
#     def _try_enter_pending(self) -> None:
#         """Attempt to enter any PENDING trades if live LTP crosses the entry price."""
#         if not self.pending_trades:
#             return

#         live_ohlc = self._get_live_ohlc()
#         to_remove = []

#         for symbol, trade in list(self.pending_trades.items()):
#             lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
#             if redis_client.exists(lock_key):
#                 logger.debug("CB: Entry lock exists for %s, skipping this loop.", symbol)
#                 continue

#             ltp_data = live_ohlc.get(symbol)
#             ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0

#             now = dt.now(IST)
#             entry_end_dt = IST.localize(dt.combine(now.date(), self.account.breakout_entry_end_time))

#             # If LTP below SL OR past entry timeout -> expire the pending trade
#             if ltp < trade.stop_level or now > entry_end_dt:
#                 if trade.status == "PENDING":
#                     trade.status = "EXPIRED"
#                     trade.save()
#                     redis_client.srem(self.active_entries_set, symbol)
#                     logger.info("CB: Pending expired for %s (ltp=%.3f stop=%.3f now=%s)", symbol, ltp, trade.stop_level, now)
#                 to_remove.append(symbol)
#                 continue

#             # Entry trigger
#             if ltp > trade.entry_level:
#                 # Acquire short-lived lock to avoid duplicated entry attempts
#                 if not redis_client.set(lock_key, "locked", nx=True, ex=5):
#                     logger.debug("CB: Failed to acquire entry lock for %s", symbol)
#                     continue

#                 try:
#                     quantity = self._calculate_quantity(ltp, trade.stop_level)
#                     if quantity <= 0:
#                         raise ValueError("Calculated quantity <= 0")

#                     if not self._check_and_increment_trade_count(symbol):
#                         raise Exception("Global trade limit exceeded")

#                     order_id = self._place_order_with_retry(trade.symbol, quantity, "BUY")

#                     with transaction.atomic():
#                         trade.status = "PENDING_ENTRY"
#                         trade.quantity = quantity
#                         trade.entry_order_id = order_id
#                         trade.save()

#                     logger.info("CB: ENTRY ORDER PLACED for %s qty=%d order_id=%s ltp=%.4f",
#                                 symbol, quantity, order_id, ltp)

#                 except Exception as e:
#                     logger.exception("CB: Entry failed for %s: %s", symbol, e)
#                     # Roll back global trade counter on failure
#                     self._rollback_trade_count()
#                     try:
#                         trade.status = "FAILED_ENTRY"
#                         trade.save()
#                         redis_client.srem(self.active_entries_set, symbol)
#                     except Exception:
#                         logger.exception("CB: Could not mark trade failed or clean up for %s", symbol)

#                 finally:
#                     redis_client.delete(lock_key)
#                     to_remove.append(symbol)

#         for symbol in to_remove:
#             self.pending_trades.pop(symbol, None)

#     def _rollback_trade_count(self) -> None:
#         """Decrement the global daily trade count in Redis after an aborted entry attempt."""
#         try:
#             if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
#                 redis_client.decr(self.trade_count_key)
#                 logger.debug("CB: Rolled back trade count for account %s", self.account.id)
#         except Exception as e:
#             logger.warning("CB: Failed to rollback trade count: %s", e)

#     # ------------------- Reconciliation -------------------
#     @transaction.atomic
#     def reconcile_trades(self) -> None:
#         """Reconcile PENDING_ENTRY and PENDING_EXIT orders using Kite order history.

#         This routine will convert PENDING_ENTRY -> OPEN when entry fills and
#         PENDING_EXIT -> CLOSED when exit fills. It also handles failure cases.
#         """
#         pending_qs = CashBreakoutTrade.objects.select_for_update().filter(
#             account=self.account, status__in=["PENDING_ENTRY", "PENDING_EXIT"]
#         )
#         if not pending_qs.exists():
#             return

#         for trade in pending_qs:
#             order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
#             is_entry = trade.status == "PENDING_ENTRY"

#             if not order_id:
#                 trade.status = "FAILED_ENTRY" if is_entry else "FAILED_EXIT"
#                 trade.save()
#                 if is_entry:
#                     self._rollback_trade_count()
#                 redis_client.srem(self.active_entries_set, trade.symbol)
#                 if not is_entry:
#                     redis_client.srem(self.exiting_trades_set, trade.id)
#                 logger.warning("CB: Missing order_id for trade %s; marked failed", trade.id)
#                 continue

#             try:
#                 # Respect API rate limits between calls
#                 time.sleep(RECONCILE_SLEEP_PER_CALL)
#                 order_history = self.kite.order_history(order_id)
#                 last_order = order_history[-1] if order_history else {}

#                 status = last_order.get("status")
#                 filled_qty = int(last_order.get("filled_quantity", 0))

#                 if is_entry:
#                     if status == "COMPLETE" and filled_qty > 0:
#                         executed_entry_price = float(last_order.get("average_price", 0.0))
#                         quantity = filled_qty
#                         risk_per_share = executed_entry_price - trade.stop_level
#                         dynamic_target_level = executed_entry_price + (self.RISK_MULTIPLIER * risk_per_share)

#                         trade.status = "OPEN"
#                         trade.entry_price = executed_entry_price
#                         trade.quantity = quantity
#                         trade.entry_time = timezone.now()
#                         trade.target_level = dynamic_target_level
#                         trade.save()

#                         self.open_trades[trade.symbol] = trade
#                         self.pending_trades.pop(trade.symbol, None)

#                         logger.info("CB: Entry reconciled for %s entry=%.4f qty=%d target=%.4f",
#                                     trade.symbol, executed_entry_price, quantity, dynamic_target_level)

#                     elif status in ("REJECTED", "CANCELLED", "FAILED"):
#                         self._rollback_trade_count()
#                         trade.status = "FAILED_ENTRY"
#                         trade.save()
#                         self.pending_trades.pop(trade.symbol, None)
#                         redis_client.srem(self.active_entries_set, trade.symbol)
#                         logger.warning("CB: Entry order for %s failed with status %s", trade.symbol, status)

#                 else:  # PENDING_EXIT
#                     if status == "COMPLETE" and filled_qty > 0:
#                         trade.status = "CLOSED"
#                         trade.exit_price = float(last_order.get("average_price", 0.0))
#                         trade.exit_time = timezone.now()
#                         pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#                         trade.pnl = pnl
#                         trade.save()

#                         redis_client.incrbyfloat(self.daily_pnl_key, pnl)

#                         self.open_trades.pop(trade.symbol, None)
#                         redis_client.srem(self.exiting_trades_set, trade.id)
#                         redis_client.srem(self.active_entries_set, trade.symbol)

#                         logger.info("CB: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)
#                     elif status in ("REJECTED", "CANCELLED", "FAILED"):
#                         trade.status = "OPEN"
#                         trade.exit_order_id = None
#                         trade.save()
#                         redis_client.srem(self.exiting_trades_set, trade.id)
#                         logger.warning("CB: Exit order for %s failed; reverting to OPEN", trade.symbol)

#             except TokenException as e:
#                 logger.critical("CB: TokenException while reconciling: %s", e)
#                 self.running = False
#                 break
#             except Exception as e:
#                 logger.exception("CB: Error reconciling trade %s: %s", trade.id, e)

#     # ------------------- Monitoring & Exits -------------------
#     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
#         """Check global daily P&L targets and enforce square-off if reached."""
#         if not getattr(self.account, "breakout_pnl_exit_enabled", False):
#             return

#         try:
#             realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
#         except Exception:
#             realized_pnl = 0.0
#             logger.exception("CB: Could not read daily pnl key")

#         net_pnl = realized_pnl + unrealized_pnl
#         profit_target = getattr(self.account, "breakout_pnl_profit_target_amount", float("inf"))
#         stop_loss = -1 * getattr(self.account, "breakout_pnl_stop_loss_amount", float("inf"))

#         if net_pnl >= profit_target or net_pnl <= stop_loss:
#             reason = (f"Daily Profit Target Reached (\u20B9{profit_target:.2f})" if net_pnl >= profit_target
#                       else f"Daily Stop Loss Reached (\u20B9{stop_loss:.2f})")
#             logger.warning("CB: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
#             redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
#             self.force_square_off(reason)

#     def monitor_trades(self) -> None:
#         """Monitor all OPEN trades and apply SL/Target/Cost-SL logic."""
#         if not self.open_trades:
#             return

#         live_ohlc = self._get_live_ohlc()
#         unrealized_pnl = 0.0

#         now_time = dt.now(IST).time()
#         square_off_time = self.account.breakout_end_time
#         if now_time >= square_off_time:
#             logger.info("CB: Square-off time reached (now=%s). Triggering force square-off.", now_time)
#             self.force_square_off("Breakout End Time Reached")
#             return

#         for symbol, trade in list(self.open_trades.items()):
#             if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
#                 continue

#             ltp_data = live_ohlc.get(symbol)
#             if not ltp_data:
#                 continue

#             ltp = ltp_data.get("ltp", 0.0)
#             if trade.entry_price:
#                 unrealized_pnl += (ltp - trade.entry_price) * trade.quantity

#             risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0

#             # Cost SL handling (move SL -> entry once trigger met)
#             csl_exit_level = None
#             if getattr(trade, "is_cost_sl_enabled", False) and trade.entry_price and risk_per_share > 0:
#                 csl_multiplier_str = getattr(trade, "cost_sl_setting", "COST").replace("R", "")
#                 if csl_multiplier_str == "COST":
#                     csl_trigger_rr = 1.0
#                 else:
#                     try:
#                         csl_trigger_rr = float(csl_multiplier_str)
#                     except Exception:
#                         csl_trigger_rr = 0.0

#                 current_profit = ltp - trade.entry_price
#                 current_rr = (current_profit / risk_per_share) if risk_per_share else 0.0

#                 if csl_multiplier_str == "COST":
#                     if current_rr >= 1.0:
#                         csl_exit_level = trade.entry_price
#                 elif current_rr >= csl_trigger_rr:
#                     csl_exit_level = trade.entry_price

#                 if csl_exit_level is not None and ltp <= csl_exit_level:
#                     logger.info("CB: Cost SL hit for %s at ltp=%.4f csl_level=%.4f", symbol, ltp, csl_exit_level)
#                     self.exit_trade(trade, ltp, f"Cost SL Lock-in Hit ({trade.cost_sl_setting})")
#                     continue

#             # Hard stop loss
#             if ltp <= trade.stop_level:
#                 logger.info("CB: Stop loss hit for %s ltp=%.4f stop=%.4f", symbol, ltp, trade.stop_level)
#                 self.exit_trade(trade, ltp, "Hard Stop Loss Hit")
#                 continue

#             # Target hit
#             if ltp >= trade.target_level:
#                 logger.info("CB: Target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
#                 self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
#                 continue

#         # After scanning all open trades, check global P&L constraints
#         self._check_pnl_exit_conditions(unrealized_pnl)
#     # def monitor_trades(self) -> None:
#     #     """Monitors open trades for SL/Target/Square-off."""
#     #     if not self.open_trades: 
#     #         return

#     #     live_ohlc = self._get_live_ohlc()
#     #     unrealized_pnl = 0.0

#     #     # 1. Auto Square-off Check (remains unchanged)
#     #     now_time = dt.now(IST).time()
#     #     square_off_time = self.account.breakout_end_time
#     #     if now_time >= square_off_time:
#     #         logger.info("CB: Square-off time reached (now=%s). Triggering force square-off.", now_time)
#     #         self.force_square_off("Breakout End Time Reached")
#     #         return

#     #     for symbol, trade in list(self.open_trades.items()):
#     #         if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id): 
#     #             continue

#     #         ltp_data = live_ohlc.get(symbol)
#     #         if not ltp_data: 
#     #             continue
                
#     #         # --- PERMANENT FIX: RELOAD TRADE SETTINGS FROM DB ---
#     #         # Any dashboard updates (like CSL) must be reloaded here.
#     #         try:
#     #             trade.refresh_from_db()
#     #         except Account.DoesNotExist: # Defensive check
#     #             logger.error("CB: Account disappeared during monitoring.")
#     #             self.running = False
#     #             return
#     #         except Exception as e:
#     #             logger.warning("CB: Failed to refresh trade %s from DB: %s", trade.id, e)
#     #             continue
#     #         # --- END FIX ---

#     #         ltp = ltp_data.get("ltp", 0.0)
#     #         if trade.entry_price:
#     #             unrealized_pnl += (ltp - trade.entry_price) * trade.quantity

#     #         risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0

#     #         # Cost SL handling (move SL -> entry once trigger met)
#     #         csl_exit_level = None
#     #         if getattr(trade, "is_cost_sl_enabled", False) and trade.entry_price and risk_per_share > 0:
#     #             csl_multiplier_str = getattr(trade, "cost_sl_setting", "COST").replace("R", "")
                
#     #             # --- CSL Exit Logic: Check if price crosses profit threshold, then check if it falls back ---
                
#     #             if csl_multiplier_str == "COST":
#     #                 # Check if profit threshold (1R) has been met, then set exit to entry price
#     #                 if (ltp - trade.entry_price) >= risk_per_share:
#     #                     csl_exit_level = trade.entry_price # SL moves to entry price
#     #             else:
#     #                 try:
#     #                     csl_trigger_rr = float(csl_multiplier_str)
#     #                     current_profit = ltp - trade.entry_price
                        
#     #                     # If current R:R hits the set trigger (e.g., 1.5R)
#     #                     if current_profit >= (csl_trigger_rr * risk_per_share):
#     #                         # If we hit the trigger, lock SL at entry price
#     #                         csl_exit_level = trade.entry_price
                        
#     #                 except ValueError:
#     #                     csl_exit_level = None # Invalid CSL setting
#     #                     logger.warning("CB: Invalid CSL setting detected for trade %s: %s", trade.id, trade.cost_sl_setting)

#     #             if csl_exit_level is not None and ltp <= csl_exit_level:
#     #                 logger.info("CB: Cost SL hit for %s at ltp=%.4f csl_level=%.4f", symbol, ltp, csl_exit_level)
#     #                 self.exit_trade(trade, ltp, f"Cost SL Lock-in Hit ({trade.cost_sl_setting})")
#     #                 continue

#     #         # Exit Condition 1: Hard Stop Loss Hit (Normal SL)
#     #         if ltp <= trade.stop_level:
#     #             logger.info("CB: Stop loss hit for %s ltp=%.4f stop=%.4f", symbol, ltp, trade.stop_level)
#     #             self.exit_trade(trade, ltp, "Hard Stop Loss Hit")
#     #             continue

#     #         # Exit Condition 2: Target Hit (2.1R)
#     #         if ltp >= trade.target_level:
#     #             logger.info("CB: Target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
#     #             self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
#     #             continue

#     #     # After scanning all open trades, check global P&L constraints
#     #     self._check_pnl_exit_conditions(unrealized_pnl)
#     def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
#         """Place an exit order for an OPEN trade.

#         Uses Redis set to prevent duplicate exit orders for the same trade.
#         """
#         if trade.status != "OPEN":
#             logger.debug("CB: exit_trade called for non-OPEN trade %s (status=%s)", trade.id, trade.status)
#             return

#         if redis_client.sismember(self.exiting_trades_set, trade.id):
#             logger.debug("CB: exit already in progress for trade %s", trade.id)
#             return

#         try:
#             order_id = self._place_exit_order(trade)
#             with transaction.atomic():
#                 trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
#                 trade_to_update.status = "PENDING_EXIT"
#                 trade_to_update.exit_reason = reason
#                 trade_to_update.exit_order_id = order_id
#                 trade_to_update.save()
#                 redis_client.sadd(self.exiting_trades_set, trade_to_update.id)

#             logger.info("CB: EXIT PLACED for %s reason=%s order_id=%s", trade.symbol, reason, order_id)
#         except Exception as e:
#             logger.exception("CB: Failed to place exit for %s: %s", trade.symbol, e)

#     def force_square_off(self, reason: str) -> None:
#         """Attempt to close all OPEN trades by placing exit orders.

#         This will iterate over open_trades and call exit_trade().
#         """
#         logger.info("CB: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
#         for symbol, trade in list(self.open_trades.items()):
#             if trade.status == "OPEN":
#                 try:
#                     self.exit_trade(trade, None, reason)
#                     time.sleep(0.1)
#                 except Exception:
#                     logger.exception("CB: Failed to square off %s", symbol)

#     # ------------------- Redis PubSub listener -------------------
#     def _subscribe_candles_thread(self) -> None:
#         """Thread target that subscribes to candle pubsub channel and calls _process_candle."""
#         if not self.running:
#             return
#         pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
#         try:
#             pubsub.subscribe(CANDLE_CHANNEL)
#             logger.info("CB: Subscribed to %s", CANDLE_CHANNEL)
#         except Exception:
#             logger.exception("CB: Failed to subscribe to candle channel")
#             return

#         for msg in pubsub.listen():
#             if not self.running:
#                 break
#             try:
#                 if not msg or msg.get("type") != "message":
#                     continue
#                 raw = msg.get("data")
#                 if isinstance(raw, bytes):
#                     raw = raw.decode("utf-8")
#                 payload = json.loads(raw)
#                 if isinstance(payload, list) and payload:
#                     payload = payload[0]

#                 now_time = dt.now(IST).time()
#                 if now_time >= self.account.breakout_start_time and now_time <= self.account.breakout_end_time:
#                     self._process_candle(payload)
#             except Exception:
#                 logger.exception("CB: Error processing pubsub message")

#     # ------------------- Main run loop -------------------
#     def run(self) -> None:
#         """Start the client loop: daily reset, spawn pubsub thread, and run monitoring + reconciliation."""
#         if not self.running:
#             return

#         logger.info("CashBreakoutClient: starting for user=%s", self.account.user.username)
#         self._daily_reset_trades()
#         threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_candle_sub").start()

#         while self.running:
#             try:
#                 now_ts = time.time()
#                 self.account.refresh_from_db()

#                 self._try_enter_pending()
#                 self.monitor_trades()

#                 if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
#                     self.reconcile_trades()
#                     self.last_reconcile_time = now_ts

#                 if not getattr(self.account, "is_breakout_cash_active", True):
#                     logger.warning("CB: Strategy disabled in dashboard for %s - stopping", self.account.user.username)
#                     self.running = False

#                 time.sleep(0.1)

#             except Account.DoesNotExist:
#                 logger.error("CB: Account no longer exists - stopping thread")
#                 self.running = False
#             except Exception as e:
#                 logger.critical("CB: Unhandled error in main loop: %s", e, exc_info=True)
#                 self.running = False

#         logger.info("CashBreakoutClient: stopped for user=%s", self.account.user.username)

#     def stop(self) -> None:
#         """Externally stop the client thread safely."""
#         self.running = False

import json
import time
import logging
import threading
from math import floor, ceil
from datetime import datetime as dt, timedelta, date, time as dt_time
from typing import Optional, Dict, Any

import pytz
from django.db import transaction
from django.db.models import Count 
from django.db import models 
from django.utils import timezone
from django.conf import settings
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_not_exception_type
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
import redis

from trading.models import Account, CashBreakoutTrade
from trading.utils import get_redis_connection, get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')
redis_client = get_redis_connection()

# --- Configuration Constants (inherited from settings via models) ---
CANDLE_CHANNEL = getattr(settings, "BREAKOUT_CANDLE_CHANNEL", "candle_1m")
LIVE_OHLC_KEY = getattr(settings, "BREAKOUT_LIVE_OHLC_KEY", "live_ohlc_data")
PREV_DAY_HASH = getattr(settings, "BREAKOUT_PREV_DAY_HASH", "prev_day_ohlc")
# Note: Using Long offsets as the breakdown strategy is mirror-image symmetrical
ENTRY_OFFSET_PCT = getattr(settings, "BREAKOUT_ENTRY_OFFSET_PCT", 0.0001)  # 0.1% buffer
STOP_OFFSET_PCT = getattr(settings, "BREAKOUT_STOP_OFFSET_PCT", 0.0002)  # 0.2% buffer
RECONCILIATION_INTERVAL_SECONDS = 3
API_CALL_LIMIT_PER_SECOND = 10
RECONCILE_SLEEP_PER_CALL = 2.0 / API_CALL_LIMIT_PER_SECOND
BREAKOUT_MAX_CANDLE_PCT = getattr(settings, "BREAKOUT_MAX_CANDLE_PCT", 0.007) # Re-define the constant

# --- Utility Helpers ---

def _get_prev_day_low(redis_conn: redis.Redis, symbol: str) -> Optional[float]:
    """Return the previous day low for `symbol` from Redis (or None)."""
    try:
        raw = redis_conn.hget(PREV_DAY_HASH, symbol)
        if not raw:
            return None
        parsed = json.loads(raw)
        # Assuming the PREV_DAY_HASH stores 'low'
        return float(parsed.get("low")) if parsed.get("low") is not None else None
    except Exception as e:
        logger.exception("_get_prev_day_low: failed to read prev day low for %s: %s", symbol, e)
        return None


def _parse_candle_ts(ts_str: Optional[str]) -> dt:
    """Parse ISO timestamp to timezone-aware IST datetime. If parsing fails, return now()."""
    if not ts_str:
        return timezone.now()
    try:
        dt_obj = dt.fromisoformat(ts_str)
        if dt_obj.tzinfo is None:
            return IST.localize(dt_obj)
        return dt_obj.astimezone(IST)
    except Exception:
        logger.warning("_parse_candle_ts: failed to parse '%s', falling back to now()", ts_str)
        return timezone.now()

# --- Core Client Logic ---

class CashBreakdownClient:
    """Client that monitors 1-minute candles and executes breakdown (Short Sell) entries/exits."""
    MAX_TRADES_PER_STOCK = 2 
    DAILY_RESET_TIME = dt_time(20, 0, 0)
    RISK_MULTIPLIER = 2.1 # Fixed R:R 1:2.1

    def __init__(self, account: Account):
        self.account = account
        self.kite = get_kite(account)
        self.running = True
        self.last_reconcile_time = time.time()
        self.open_trades: Dict[str, CashBreakoutTrade] = {}
        self.pending_trades: Dict[str, CashBreakoutTrade] = {}
        self.today_str = dt.now(IST).date().isoformat()
        
        # --- Redis Synchronization Keys (Breakdown specific) ---
        self.limit_reached_key = f"breakdown_limit_reached:{self.account.id}:{self.today_str}"
        self.trade_count_key = f"breakdown_trade_count:{self.account.id}:{self.today_str}"
        self.active_entries_set = f"breakdown_active_entries:{self.account.id}" 
        self.exiting_trades_set = f"breakdown_exiting_trades:{self.account.id}" 
        self.entry_lock_key_prefix = f"cb_breakdown_lock:{self.account.id}"
        self.daily_pnl_key = f"cb_breakdown_daily_realized_pnl:{self.account.id}:{self.today_str}" # Separate PNL key

        if not redis_client:
            logger.error("CASH BREAKDOWN (%s): Redis unavailable; disabling client.", self.account.user.username)
            self.running = False
            return

        self._load_trades_from_db()

    # ------------------- Housekeeping and Loading -------------------
    def _daily_reset_trades(self) -> None:
        """Resets DB + Redis state once per day after DAILY_RESET_TIME."""
        now_ist = dt.now(IST)
        reset_time_passed = now_ist.time() >= self.DAILY_RESET_TIME
        
        target_reset_date = now_ist.date()
        if now_ist.time() < dt_time(0, 30):
             target_reset_date = now_ist.date() - timedelta(days=1)
        
        reset_flag_key = f"cb_breakdown_daily_reset_done:{self.account.id}:{target_reset_date.isoformat()}"

        if reset_time_passed and redis_client.set(reset_flag_key, "1", nx=True, ex=86400 * 2):
            logger.warning("CB Breakdown (%s): Performing daily reset.", self.account.user.username)
            try:
                # IMPORTANT: Delete trades related to the Breakdown engine only (transaction_type='SELL')
                CashBreakoutTrade.objects.filter(account=self.account, transaction_type='SELL').delete()
                
                with redis_client.pipeline() as pipe:
                    pipe.delete(self.trade_count_key)
                    pipe.delete(self.limit_reached_key)
                    pipe.delete(self.active_entries_set)
                    pipe.delete(self.exiting_trades_set)
                    pipe.delete(self.daily_pnl_key) 
                    for key in redis_client.keys(f"{self.entry_lock_key_prefix}:*"):
                         pipe.delete(key)
                    pipe.execute()

                self.open_trades.clear()
                self.pending_trades.clear()
                logger.info("CB Breakdown (%s): Trade data and Redis state successfully reset.", self.account.user.username)

            except Exception as e:
                logger.critical("CB Breakdown (%s): FAILED to execute full daily reset: %s", self.account.user.username, e, exc_info=True)
                redis_client.delete(reset_flag_key)
        
    def _load_trades_from_db(self) -> None:
        """Load active SELL trades from DB into local memory and set Redis membership."""
        try:
            # Filter specifically for SELL trades managed by this breakdown client
            active_db = CashBreakoutTrade.objects.filter(
                account=self.account, 
                transaction_type='SELL',
                status__in=["OPEN", "PENDING_EXIT", "PENDING", "PENDING_ENTRY"],
            )
            
            self.open_trades.clear()
            self.pending_trades.clear()
            symbols_to_monitor = []
            exiting_ids = []
            
            for trade in active_db: 
                symbols_to_monitor.append(trade.symbol)
                
                if trade.status in ('OPEN', 'PENDING_EXIT'): self.open_trades[trade.symbol] = trade
                if trade.status in ('PENDING', 'PENDING_ENTRY'): self.pending_trades[trade.symbol] = trade
                    
                if trade.status == 'PENDING_EXIT': exiting_ids.append(trade.id)

            with redis_client.pipeline() as pipe:
                pipe.delete(self.active_entries_set)
                pipe.delete(self.exiting_trades_set)
                if symbols_to_monitor: pipe.sadd(self.active_entries_set, *symbols_to_monitor)
                if exiting_ids: pipe.sadd(self.exiting_trades_set, *exiting_ids)
                pipe.execute()
            
            logger.info("CB Breakdown (%s): Loaded %d SELL trades.", self.account.user.username, len(active_db))
        except Exception as e:
            logger.error("CB Breakdown (%s): _load_trades_from_db failed: %s", self.account.user.username, e)

    def _get_closed_trades_per_symbol(self) -> Dict[str, int]:
        """Return a mapping symbol -> closed SELL trades count for today."""
        today_start = IST.localize(dt.combine(dt.now(IST).date(), dt_time.min))
        
        closed_qs = CashBreakoutTrade.objects.filter(
            account=self.account,
            transaction_type='SELL', # Check only closed SELL trades
            status='CLOSED',
            created_at__gte=today_start
        ).values("symbol").annotate(count=models.Count("symbol")) 

        return {item["symbol"]: item["count"] for item in closed_qs}

    # ------------------- Data Access -------------------

    def _get_live_ohlc(self) -> Dict[str, Any]:
        """Fetch the cached live OHLC dictionary from Redis."""
        try:
            raw = redis_client.get(LIVE_OHLC_KEY)
            return json.loads(raw) if raw else {}
        except Exception:
            logger.exception("CB Breakdown: Failed to get live OHLC from Redis")
            return {}

    # ------------------- Atomic Limits & Execution -------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.1, min=0.2, max=0.4),
           retry=retry_if_not_exception_type(TokenException))
    def _check_and_increment_trade_count(self, symbol: str) -> bool:
        """Atomically ensure the global daily trade limit is not exceeded."""
        max_trades_total = getattr(self.account, "breakdown_max_total_trades", 9999) # Use breakdown limit
        
        lua_script = """
        local total_key = KEYS[1]
        local max_total = tonumber(ARGV[1])
        local total_count = tonumber(redis.call('GET', total_key) or 0)
        if total_count >= max_total then
            return 0
        end
        redis.call('INCR', total_key)
        redis.call('EXPIRE', total_key, 86400)
        return 1
        """
        try:
            allowed = bool(redis_client.eval(lua_script, 1, self.trade_count_key, max_trades_total))
            logger.debug("CB Breakdown: Trade count check for %s -> %s", symbol, allowed)
            return allowed
        except redis.exceptions.ConnectionError as e:
            logger.error("CB Breakdown: Redis connection error when checking trade count: %s", e)
            return False

    def _calculate_quantity(self, entry_price: float, sl_price: float) -> int:
        """Compute allowed quantity based on max loss amount (SL is ABOVE entry price for shorts)."""
        try:
            max_loss_amount = float(self.account.breakdown_per_trade_sl_amount) # Use breakdown SL setting
        except Exception:
            logger.exception("CB Breakdown: Invalid breakdown_per_trade_sl_amount configured.")
            return 0

        risk_per_share = abs(sl_price - entry_price) # Risk is SL - Entry Price
        if risk_per_share <= 0.001:
            return 0

        qty = floor(max_loss_amount / risk_per_share)
        qty = max(0, int(qty))
        return qty

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
           retry=retry_if_not_exception_type(TokenException))
    def _place_order_with_retry(self, symbol: str, quantity: int, transaction_type: str, **kwargs) -> Any:
        """Place an order (Market MIS order assumed)."""
        core_kwargs = {
            "tradingsymbol": symbol, "quantity": quantity, "transaction_type": transaction_type,
            "product": self.kite.PRODUCT_MIS, "order_type": self.kite.ORDER_TYPE_MARKET,
            "exchange": self.kite.EXCHANGE_NSE, "variety": self.kite.VARIETY_REGULAR,
        }
        core_kwargs.update(kwargs)
        logger.debug("CB Breakdown: Placing %s order for %s qty=%d", transaction_type, symbol, quantity)
        return self.kite.place_order(**core_kwargs)

    def _place_exit_order(self, trade: CashBreakoutTrade) -> Any:
        """Place market BUY order to exit the Short (SELL) position."""
        return self._place_order_with_retry(trade.symbol, trade.quantity, "BUY")


    # ------------------- Candle processing & entry creation -------------------
    def _process_candle(self, candle_payload: Dict[str, Any]) -> None:
        """Identifies breakdown candles and creates PENDING SELL trades."""
        symbol = candle_payload.get("symbol")
        if not symbol: return

        if redis_client.sismember(self.active_entries_set, symbol): return

        closed_count = self._get_closed_trades_per_symbol().get(symbol, 0)
        if closed_count >= self.MAX_TRADES_PER_STOCK: return

        prev_low = _get_prev_day_low(redis_client, symbol)
        if prev_low is None: return # Need previous day low

        try:
            low = float(candle_payload.get("low") or 0.0)
            high = float(candle_payload.get("high") or 0.0)
            vol = int(candle_payload.get("volume") or 0)
            candle_open = float(candle_payload.get("open") or 0.0)
            candle_close = float(candle_payload.get("close") or 0.0)
            ref_price = candle_close if candle_close > 0 else (high if high > 0 else 1.0)
        except Exception: return

        # --- Entry Filters (INVERTED LOGIC) ---
        if ref_price < 50.00: return # Filter low priced stocks
        if not (candle_close < candle_open): return # Must be a RED candle
        if not (high > prev_low > candle_close): return # PDL must be between candle high and close
        if not (candle_open > prev_low): return # Candle must have opened above PDL

        size_pct = (high - low) / ref_price if ref_price else 0.0
        if size_pct > BREAKOUT_MAX_CANDLE_PCT: return

        volume_price = vol * ref_price
        if volume_price <= getattr(self.account, "breakdown_volume_price_threshold", 0): return

        # --- End Filters ---

        # Compute PENDING entry / stop / tentative target (INVERTED LEVELS)
        entry_level = low * (1.0 - ENTRY_OFFSET_PCT) # 0.1% below candle low (SELL trigger)
        stop_level = high * (1.0 + STOP_OFFSET_PCT) # 0.2% above candle high (SL)
        risk_prelim = stop_level - entry_level
        target_level_prelim = entry_level - (self.RISK_MULTIPLIER * risk_prelim) # Target is below entry (R:R 1:2.1)

        try:
            with transaction.atomic():
                rec = CashBreakoutTrade.objects.create(
                    user=self.account.user, account=self.account, symbol=symbol,
                    transaction_type='SELL', # CRITICAL: Identify as SELL trade
                    candle_ts=_parse_candle_ts(candle_payload.get("ts")),
                    candle_open=candle_open, candle_high=high, candle_low=low, candle_close=candle_close,
                    candle_volume=vol,
                    prev_day_high=prev_low, # Storing PDL here for context
                    entry_level=round(entry_level, 6), stop_level=round(stop_level, 6),
                    target_level=round(target_level_prelim, 6), volume_price=volume_price,
                    status="PENDING",
                )
                self.pending_trades[symbol] = rec
                redis_client.sadd(self.active_entries_set, symbol) 
                logger.info("CB Breakdown: Registered PENDING SELL %s (db_id=%s)", symbol, rec.id)
        except Exception:
            logger.exception("CB Breakdown: Failed to create PENDING trade for %s", symbol)

# ------------------- Execution Loop -------------------
    def _try_enter_pending(self) -> None:
        """Attempt to enter any PENDING trades if live LTP crosses the entry level (SELL trigger)."""
        if not self.pending_trades: return
        live_ohlc = self._get_live_ohlc()
        to_remove = []

        for symbol, trade in list(self.pending_trades.items()):
            lock_key = f"{self.entry_lock_key_prefix}:{symbol}"
            if redis_client.exists(lock_key): continue

            ltp_data = live_ohlc.get(symbol); ltp = ltp_data.get("ltp", 0.0) if ltp_data else 0.0
            now = dt.now(IST); entry_end_dt = IST.localize(dt.combine(now.date(), self.account.breakdown_entry_end_time))

            # Expiration/SL Before Entry Check (INVERTED LOGIC)
            if ltp > trade.stop_level or now > entry_end_dt:
                if trade.status == "PENDING":
                    trade.status = "EXPIRED"; trade.save()
                    redis_client.srem(self.active_entries_set, symbol)
                    logger.info("CB Breakdown: Pending expired for %s (LTP=%.4f crossed SL=%.4f or timeout)", symbol, ltp, trade.stop_level)
                to_remove.append(symbol)
                continue

            # Entry trigger (LTP must be BELOW entry level for short sell)
            if ltp < trade.entry_level:
                if not redis_client.set(lock_key, "locked", nx=True, ex=5): continue

                try:
                    quantity = self._calculate_quantity(trade.entry_level, trade.stop_level) 
                    if quantity <= 0: raise ValueError("Calculated quantity <= 0")

                    if not self._check_and_increment_trade_count(symbol):
                        raise Exception("Global trade limit exceeded")

                    order_id = self._place_entry_order(trade, quantity) # Place SELL order

                    with transaction.atomic():
                        trade.status = "PENDING_ENTRY"; trade.quantity = quantity
                        trade.entry_order_id = order_id; trade.save()

                    logger.info("CB Breakdown: SELL ORDER PLACED for %s qty=%d order_id=%s ltp=%.4f", trade.symbol, quantity, order_id, ltp)

                except Exception as e:
                    logger.exception("CB Breakdown: Entry failed for %s: %s", symbol, e)
                    self._rollback_trade_count()
                    try: trade.status = "FAILED_ENTRY"; trade.save(); redis_client.srem(self.active_entries_set, symbol)
                    except Exception: logger.exception("CB Breakdown: Could not mark trade failed")

                finally:
                    redis_client.delete(lock_key); to_remove.append(symbol)

        for symbol in to_remove:
            self.pending_trades.pop(symbol, None)

    def _rollback_trade_count(self) -> None:
        """Decrement the global daily trade count in Redis after an aborted entry attempt."""
        try:
            if redis_client.exists(self.trade_count_key) and int(redis_client.get(self.trade_count_key) or 0) > 0:
                redis_client.decr(self.trade_count_key)
                logger.debug("CB Breakdown: Rolled back trade count for account %s", self.account.id)
        except Exception as e:
            logger.warning("CB Breakdown: Failed to rollback trade count: %s", e)

    # ------------------- Reconciliation and Monitoring -------------------
    @transaction.atomic
    def reconcile_trades(self) -> None:
        """Reconcile PENDING_ENTRY and PENDING_EXIT orders."""
        pending_qs = CashBreakoutTrade.objects.select_for_update().filter(
            account=self.account, transaction_type='SELL', # Only reconcile our SELL trades
            status__in=["PENDING_ENTRY", "PENDING_EXIT"]
        )
        if not pending_qs.exists(): return

        for trade in pending_qs:
            order_id = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
            is_entry = trade.status == "PENDING_ENTRY"

            if not order_id:
                trade.status = "FAILED_ENTRY" if is_entry else "FAILED_EXIT"; trade.save()
                if is_entry: self._rollback_trade_count()
                redis_client.srem(self.active_entries_set, trade.symbol)
                if not is_entry: redis_client.srem(self.exiting_trades_set, trade.id)
                continue

            try:
                time.sleep(RECONCILE_SLEEP_PER_CALL)
                order_history = self.kite.order_history(order_id); last_order = order_history[-1] if order_history else {}
                status = last_order.get("status"); filled_qty = int(last_order.get("filled_quantity", 0))

                if is_entry:
                    if status == "COMPLETE" and filled_qty > 0:
                        executed_entry_price = float(last_order.get("average_price", 0.0)); quantity = filled_qty
                        
                        # Target Calculation (INVERTED: Risk is Stop - Entry)
                        risk_per_share = trade.stop_level - executed_entry_price
                        dynamic_target_level = executed_entry_price - (self.RISK_MULTIPLIER * risk_per_share) # Target is LOWER
                        
                        trade.status = "OPEN"; trade.entry_price = executed_entry_price; trade.quantity = quantity
                        trade.entry_time = timezone.now(); trade.target_level = dynamic_target_level
                        trade.save()

                        self.open_trades[trade.symbol] = trade; self.pending_trades.pop(trade.symbol, None)
                        logger.info("CB Breakdown: Entry reconciled for %s entry=%.4f target=%.4f", trade.symbol, executed_entry_price, dynamic_target_level)
                    elif status in ("REJECTED", "CANCELLED", "FAILED"):
                        self._rollback_trade_count(); trade.status = "FAILED_ENTRY"; trade.save()
                        self.pending_trades.pop(trade.symbol, None); redis_client.srem(self.active_entries_set, trade.symbol)

                else: # PENDING_EXIT
                    if status == "COMPLETE" and filled_qty > 0:
                        trade.status = "CLOSED"; trade.exit_price = float(last_order.get("average_price", 0.0))
                        trade.exit_time = timezone.now()
                        pnl = (trade.entry_price - trade.exit_price) * trade.quantity # PNL for short: Entry - Exit
                        trade.pnl = pnl; trade.save()

                        redis_client.incrbyfloat(self.daily_pnl_key, pnl) # Update Realized P&L
                        self.open_trades.pop(trade.symbol, None); redis_client.srem(self.exiting_trades_set, trade.id)
                        redis_client.srem(self.active_entries_set, trade.symbol)
                        logger.info("CB Breakdown: Exit reconciled for %s pnl=%.2f", trade.symbol, pnl)
                    elif status in ("REJECTED", "CANCELLED", "FAILED"):
                        trade.status = "OPEN"; trade.exit_order_id = None; trade.save()
                        redis_client.srem(self.exiting_trades_set, trade.id)
                        logger.warning("CB Breakdown: Exit order for %s failed; reverting to OPEN", trade.symbol)

            except TokenException as e:
                logger.critical("CB Breakdown: TokenException while reconciling: %s", e); self.running = False; break
            except Exception as e:
                logger.exception("CB Breakdown: Error reconciling trade %s: %s", trade.id, e)

    def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
        """Check global daily P&L targets (in Rupees) and enforce square-off if reached."""
        if not getattr(self.account, "breakout_pnl_exit_enabled", False): return

        try: realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
        except Exception: realized_pnl = 0.0; logger.exception("CB Breakdown: Could not read daily pnl key")

        net_pnl = realized_pnl + unrealized_pnl
        profit_target = getattr(self.account, "breakout_pnl_profit_target_amount", float("inf"))
        stop_loss = -1 * getattr(self.account, "breakout_pnl_stop_loss_amount", float("inf"))

        if net_pnl >= profit_target or net_pnl <= stop_loss:
            reason = (f"Daily Profit Target Reached (₹{profit_target:.2f})" if net_pnl >= profit_target
                      else f"Daily Stop Loss Reached (₹{stop_loss:.2f})")
            logger.warning("CB Breakdown: P&L EXIT TRIGGERED: %s net_pnl=%.2f", reason, net_pnl)
            redis_client.sadd(self.limit_reached_key, "P&L_EXIT")
            self.force_square_off(reason)

   def monitor_trades(self) -> None:
        """Monitor all OPEN trades and apply SL/Target/Cost-SL logic."""
        if not self.open_trades:
            return

        live_ohlc = self._get_live_ohlc()
        unrealized_pnl = 0.0

        now_time = dt.now(IST).time()
        square_off_time = self.account.breakout_end_time
        if now_time >= square_off_time:
            logger.info("CB: Square-off time reached (now=%s). Triggering force square-off.", now_time)
            self.force_square_off("Breakout End Time Reached")
            return

        for symbol, trade in list(self.open_trades.items()):
            if trade.status != "OPEN" or redis_client.sismember(self.exiting_trades_set, trade.id):
                continue

            ltp_data = live_ohlc.get(symbol)
            if not ltp_data:
                continue

            ltp = ltp_data.get("ltp", 0.0)
            if trade.entry_price:
                unrealized_pnl += (ltp - trade.entry_price) * trade.quantity

            risk_per_share = trade.entry_price - trade.stop_level if trade.entry_price else 0.0

            # Cost SL handling (move SL -> entry once trigger met)
            csl_exit_level = None
            if getattr(trade, "is_cost_sl_enabled", False) and trade.entry_price and risk_per_share > 0:
                csl_multiplier_str = getattr(trade, "cost_sl_setting", "COST").replace("R", "")
                if csl_multiplier_str == "COST":
                    csl_trigger_rr = 1.0
                else:
                    try:
                        csl_trigger_rr = float(csl_multiplier_str)
                    except Exception:
                        csl_trigger_rr = 0.0

                current_profit = ltp - trade.entry_price
                current_rr = (current_profit / risk_per_share) if risk_per_share else 0.0

                if csl_multiplier_str == "COST":
                    if current_rr >= 1.0:
                        csl_exit_level = trade.entry_price
                elif current_rr >= csl_trigger_rr:
                    csl_exit_level = trade.entry_price

                if csl_exit_level is not None and ltp <= csl_exit_level:
                    logger.info("CB: Cost SL hit for %s at ltp=%.4f csl_level=%.4f", symbol, ltp, csl_exit_level)
                    self.exit_trade(trade, ltp, f"Cost SL Lock-in Hit ({trade.cost_sl_setting})")
                    continue

            # Hard stop loss
            if ltp <= trade.stop_level:
                logger.info("CB: Stop loss hit for %s ltp=%.4f stop=%.4f", symbol, ltp, trade.stop_level)
                self.exit_trade(trade, ltp, "Hard Stop Loss Hit")
                continue

            # Target hit
            if ltp >= trade.target_level:
                logger.info("CB: Target hit for %s ltp=%.4f target=%.4f", symbol, ltp, trade.target_level)
                self.exit_trade(trade, ltp, f"Target Hit ({self.RISK_MULTIPLIER}R)")
                continue

        # After scanning all open trades, check global P&L constraints
        self._check_pnl_exit_conditions(unrealized_pnl)
        
    def exit_trade(self, trade: CashBreakoutTrade, ltp: Optional[float], reason: str) -> None:
        """Place an exit order for an OPEN trade."""
        if trade.status != "OPEN": return
            
        if redis_client.sismember(self.exiting_trades_set, trade.id): return
            
        try:
            order_id = self._place_exit_order(trade)
            
            with transaction.atomic():
                trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade.id)
                trade_to_update.status = "PENDING_EXIT"
                trade_to_update.exit_reason = reason
                trade_to_update.exit_order_id = order_id
                trade_to_update.save()
                
                redis_client.sadd(self.exiting_trades_set, trade_to_update.id)
            
            logger.info("CB Breakdown: EXIT PLACED for %s reason=%s order_id=%s", trade.symbol, reason, order_id)
            
        except Exception as e:
            logger.exception("CB Breakdown: Failed to place exit for %s: %s", trade.symbol, e)


    def force_square_off(self, reason: str) -> None:
        """Attempt to close all OPEN trades by placing exit orders."""
        logger.info("CB Breakdown: force_square_off called reason=%s open_count=%d", reason, len(self.open_trades))
        for symbol, trade in list(self.open_trades.items()):
            if trade.status == "OPEN":
                try:
                    self.exit_trade(trade, None, reason)
                    time.sleep(0.1)
                except Exception:
                    logger.exception("CB Breakdown: Failed to square off %s", symbol)

    def _subscribe_candles_thread(self) -> None:
        """Thread target that subscribes to candle pubsub channel and calls _process_candle."""
        if not self.running: return
        pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        
        try:
            pubsub.subscribe(CANDLE_CHANNEL)
            logger.info("CB Breakdown: Subscribed to %s", CANDLE_CHANNEL)
        except Exception:
            logger.exception("CB Breakdown: Failed to subscribe to candle channel")
            return

        for msg in pubsub.listen():
            if not self.running: break
            try:
                if not msg or msg.get("type") != "message": continue
                raw = msg.get("data")
                if isinstance(raw, bytes): raw = raw.decode("utf-8")
                payload = json.loads(raw)
                
                if isinstance(payload, list) and payload: payload = payload[0]
                    
                now_time = dt.now(IST).time()
                if now_time >= self.account.breakdown_start_time and now_time <= self.account.breakdown_end_time:
                    self._process_candle(payload)
                    
            except Exception:
                logger.exception("CB Breakdown: Error processing pubsub message")

    def run(self) -> None:
        """Start the client loop: daily reset, spawn pubsub thread, and run monitoring + reconciliation."""
        if not self.running: return
        logger.info("CashBreakdownClient: starting for user=%s", self.account.user.username)
        
        self._daily_reset_trades()
        
        threading.Thread(target=self._subscribe_candles_thread, daemon=True, name="cb_breakdown_candle_sub").start()

        while self.running:
            try:
                now_ts = time.time()
                self.account.refresh_from_db()

                self._try_enter_pending()

                self.monitor_trades()

                if now_ts - self.last_reconcile_time >= RECONCILIATION_INTERVAL_SECONDS:
                    self.reconcile_trades()
                    self.last_reconcile_time = now_ts
                
                if not getattr(self.account, "is_breakdown_cash_active", True):
                    logger.warning("CB Breakdown: Strategy disabled in dashboard for %s - stopping", self.account.user.username)
                    self.running = False

                time.sleep(0.1) 

            except Account.DoesNotExist:
                logger.error("CB Breakdown: Account no longer exists - stopping thread")
                self.running = False
            except Exception as e:
                logger.critical("CB Breakdown: Unhandled error in main loop: %s", e, exc_info=True)
                self.running = False

        logger.info("CashBreakdownClient: stopped for user=%s", self.account.user.username)
        
    def stop(self) -> None:
        """Externally stop the client thread safely."""
        self.running = False
