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
# from kiteconnect.exceptions import TokenException, GeneralException, OrderException
# from django.db import transaction
# from django.utils import timezone

# # --- Logger and Redis Client ---
# ot_logger = logging.getLogger(__name__)
# redis_client = get_redis_connection()

# # --- Constants ---
# MAX_CHASES = 3 # Max attempts to chase an unfilled order
# CHASE_THRESHOLD_SECONDS = 5 # Time to wait before chasing an order
# DAYS_FOR_EXPIRY_ROLLOVER = 3 # Days before expiry to roll over to next contract
# AUTO_SQUARE_OFF_TIME = dt_time(15, 10) # 3:10 PM IST

# class OptionsTradingClient:
#     """
#     Manages all live options trading logic for a single user account,
#     with robust error handling, state reconciliation, and improved performance.
#     """
#     def __init__(self, account):
#         self.account = account
#         self.kite = get_kite(account)
#         self.is_running = True
#         self.lock = threading.Lock()
#         self.ist = pytz.timezone('Asia/Kolkata')
#         self.nfo_instruments = {}
#         self.open_trades_cache = {}
#         self.last_settings_refresh = time.time()
#         self.last_watermark_update_time = time.time()

#         # --- Redis Keys ---
#         today_str = datetime.now(self.ist).date().isoformat()
#         self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
#         self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
#         self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
#         self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"

#         if not redis_client:
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis client unavailable. Disabling thread.")
#             self.is_running = False
#         elif not all([
#             self.account.option_wallet and self.account.option_wallet > 0,
#             self.account.option_lots and self.account.option_lots > 0,
#             self.account.option_max_total_trades and self.account.option_max_total_trades > 0
#         ]):
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
#             self.is_running = False

#     # --- Core Lifecycle Methods ---

#     def initialize(self):
#         """Prepares the client for trading. Returns True on success."""
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Initializing engine...")
#         try:
#             # Fetch and structure NFO instruments for quick lookups
#             nfo_list = self.kite.instruments("NFO")
#             self.nfo_instruments = {inst['tradingsymbol']: inst for inst in nfo_list}
#             if not self.nfo_instruments:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to fetch NFO instruments.")
#                 return False
            
#             self._sync_option_trade_counts_from_db()
#             self.load_open_trades()
            
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Initialization complete.")
#             return True
#         except Exception as e:
#             ot_logger.exception(f"OPTIONS ({self.account.user.username}): Critical error during initialization: {e}")
#             return False

#     def run(self):
#         """Main run loop for the client."""
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Starting thread.")
        
#         if not self.initialize():
#             self.is_running = False
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Halting thread due to initialization failure.")
#             return

#         while self.is_running:
#             try:
#                 self.refresh_settings_periodically()
                
#                 now_ist = datetime.now(self.ist)
#                 if not (self.account.option_trading_start_time <= now_ist.time() <= dt_time(15, 30) and now_ist.weekday() < 5):
#                     time.sleep(10)
#                     continue

#                 # --- Core Logic Execution ---
#                 self.reconcile_all_trades()
#                 self.check_for_expiry_day_exit()
#                 self.auto_square_off()
#                 self.check_portfolio_pnl()
#                 self.monitor_and_manage_trades()

#                 if now_ist.time() <= self.account.option_trading_end_time:
#                     self.scan_for_new_trade_signals()

#             except TokenException as e:
#                 ot_logger.critical(f"OPTIONS ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
#                 self.is_running = False
#             except Exception as e:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Unhandled error in run loop: {e}", exc_info=True)
#                 time.sleep(5)
        
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Thread stopped.")

#     # --- Trade Execution and Management ---

#     def scan_for_new_trade_signals(self):
#         """Scans market data from Redis and triggers trade placement."""
#         live_ohlc_data = self._get_redis_json('live_ohlc_data')
#         if not live_ohlc_data: return

#         gainers = self._get_redis_json('top_gainers', [])
#         losers = self._get_redis_json('top_losers', [])
        
#         call_candidates = self._filter_candidates(gainers, 'CE')
#         put_candidates = self._filter_candidates(losers, 'PE')

#         fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
#         traded_today = self._get_redis_set(self.traded_symbols_key)

#         now_time = datetime.now(self.ist).time()
#         if now_time >= self.account.option_call_start_time:
#             for stock in call_candidates:
#                 symbol = stock['symbol']
#                 if symbol in fno_stocks and symbol not in traded_today:
#                     data = live_ohlc_data.get(symbol)
#                     if data and data.get('open') == data.get('low') and data.get('ltp') >= data.get('high'):
#                         ot_logger.info(f"OPTIONS ({self.account.user.username}): Found CALL candidate: {symbol}")
#                         self.initiate_trade(data, 'CE')

#         if now_time >= self.account.option_put_start_time:
#             for stock in put_candidates:
#                 symbol = stock['symbol']
#                 if symbol in fno_stocks and symbol not in traded_today:
#                     data = live_ohlc_data.get(symbol)
#                     if data and data.get('open') == data.get('high') and data.get('ltp') <= data.get('low'):
#                         ot_logger.info(f"OPTIONS ({self.account.user.username}): Found PUT candidate: {symbol}")
#                         self.initiate_trade(data, 'PE')

#     def initiate_trade(self, stock, option_type):
#         """
#         Handles the entire process of placing a new trade, from DB creation to order placement.
#         This new flow prevents orphaned orders.
#         """
#         underlying_symbol = stock['symbol']
#         lock_key = f"option_place_lock:{self.account.id}:{underlying_symbol}"
#         if not redis_client.set(lock_key, "1", nx=True, ex=10):
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Placement already in progress for {underlying_symbol}. Skipping.")
#             return

#         trade = None
#         try:
#             if not self._can_place_trade(option_type):
#                 return

#             option_symbol, lot_size = self._find_best_option_contract(stock, option_type)
#             if not option_symbol:
#                 self._safe_decr_trade_count(option_type)
#                 return

#             limit_price, required_capital = self._calculate_order_details(option_symbol, lot_size)
#             if not self._has_sufficient_capital(required_capital, option_symbol):
#                 self._safe_decr_trade_count(option_type)
#                 return

#             quantity = lot_size * self.account.option_lots
#             with transaction.atomic():
#                 trade = AlgoTrade.objects.create(
#                     account=self.account, symbol=option_symbol, transaction_type='BUY',
#                     trade_type='OPTION', quantity=quantity, entry_price=limit_price,
#                     status='PENDING_ENTRY', entry_time=timezone.now()
#                 )
#                 self._update_account_trade_count(option_type, 1)

#             order_id = self.place_order_with_retry(
#                 variety=self.kite.VARIETY_REGULAR,
#                 exchange=self.kite.EXCHANGE_NFO,
#                 tradingsymbol=option_symbol,
#                 transaction_type=self.kite.TRANSACTION_TYPE_BUY,
#                 quantity=quantity,
#                 product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_LIMIT,
#                 price=limit_price
#             )
            
#             trade.entry_order_id = order_id
#             trade.save(update_fields=['entry_order_id'])
            
#             redis_client.sadd(self.traded_symbols_key, underlying_symbol)
#             ot_logger.info(f"OPTIONS ENTRY PLACED ({self.account.user.username}): For {option_symbol}, Order ID: {order_id}")

#         except Exception as e:
#             ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to initiate trade for {underlying_symbol}: {e}")
#             if trade and trade.id:
#                 trade.status = 'FAILED'
#                 trade.save(update_fields=['status'])
#             self._safe_decr_trade_count(option_type)
#         finally:
#             redis_client.delete(lock_key)

#     def monitor_and_manage_trades(self):
#         """Monitors open positions using a more efficient batch LTP call."""
#         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         if not open_trades: return
        
#         symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
#         try:
#             quotes = self.kite.ltp(symbols_to_check)
#         except Exception:
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): Failed to fetch batch LTP for monitoring.")
#             return

#         for trade in open_trades:
#             ltp_data = quotes.get(f"NFO:{trade.symbol}")
#             if not ltp_data: continue
            
#             self.check_exit_conditions(trade, ltp_data['last_price'])
        
#         self._batch_update_watermarks()

#     def exit_trade(self, trade, reason, use_market_order=False):
#         """Places an exit order. Can be forced to use a Market Order."""
#         lock_key = f"option_exit_lock:{trade.id}"
#         if not redis_client.set(lock_key, 'locked', nx=True, ex=60):
#             return

#         try:
#             order_type = self.kite.ORDER_TYPE_MARKET if use_market_order else self.kite.ORDER_TYPE_LIMIT
#             price = 0 if use_market_order else self._get_exit_limit_price(trade.symbol)

#             order_id = self.place_order_with_retry(
#                 variety=self.kite.VARIETY_REGULAR,
#                 exchange=self.kite.EXCHANGE_NFO,
#                 tradingsymbol=trade.symbol,
#                 transaction_type=self.kite.TRANSACTION_TYPE_SELL,
#                 quantity=trade.quantity,
#                 product=self.kite.PRODUCT_MIS,
#                 order_type=order_type,
#                 price=price
#             )
            
#             with transaction.atomic():
#                 trade.status = 'PENDING_EXIT'
#                 trade.exit_order_id = order_id
#                 trade.save(update_fields=['status', 'exit_order_id'])
            
#             self.open_trades_cache[trade.id] = trade
#             ot_logger.info(f"OPTIONS EXIT PLACED ({self.account.user.username}): For {trade.symbol} due to {reason}. Order Type: {order_type}")
#         except Exception as e:
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}")
#             redis_client.delete(lock_key)

#     # --- Reconciliation Logic ---

#     def reconcile_all_trades(self):
#         """Reconciles all trades not in a terminal state."""
#         self._reconcile_failed_placements()
        
#         pending_trades = AlgoTrade.objects.filter(
#             account=self.account, status__in=['PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION'
#         )
#         for trade in pending_trades:
#             try:
#                 with transaction.atomic():
#                     trade_to_process = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    
#                     if trade_to_process.status == 'PENDING_ENTRY':
#                         self._reconcile_entry(trade_to_process)
#                     elif trade_to_process.status == 'PENDING_EXIT':
#                         self._reconcile_exit(trade_to_process)
#             except AlgoTrade.DoesNotExist:
#                 continue
#             except Exception as e:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for trade {trade.id}: {e}")

#     def _reconcile_entry(self, trade):
#         """Reconciles a single PENDING_ENTRY trade, handling partial fills."""
#         order_history = self.kite.order_history(trade.entry_order_id)
#         if not order_history: return

#         last_order = order_history[-1]
#         if last_order['status'] == 'COMPLETE':
#             filled_quantity = last_order.get('filled_quantity', 0)
#             if filled_quantity > 0:
#                 trade.status = 'OPEN'
#                 trade.entry_price = last_order['average_price']
#                 trade.high_water_mark = trade.entry_price
                
#                 if filled_quantity < trade.quantity:
#                     ot_logger.warning(f"PARTIAL FILL ({self.account.user.username}): Entry for {trade.symbol}. Original: {trade.quantity}, Filled: {filled_quantity}.")
#                     trade.quantity = filled_quantity
                
#                 trade.save()
#                 self.open_trades_cache[trade.id] = trade
#                 executed_capital = trade.entry_price * trade.quantity
#                 redis_client.incrbyfloat(self.wallet_key, -float(executed_capital))
#                 ot_logger.info(f"RECONCILED ({self.account.user.username}): {trade.symbol} to OPEN.")
#             else:
#                 trade.status = 'FAILED'
#                 trade.save()
#                 self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')
        
#         elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#             trade.status = 'FAILED'
#             trade.save()
#             self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')
#             ot_logger.warning(f"RECONCILED ({self.account.user.username}): Entry for {trade.symbol} FAILED.")
        
#         elif last_order['status'] == 'OPEN':
#             self._chase_order(trade, 'ENTRY')

#     def _reconcile_exit(self, trade):
#         """Reconciles a single PENDING_EXIT trade, handling partial fills."""
#         order_history = self.kite.order_history(trade.exit_order_id)
#         if not order_history: return

#         last_order = order_history[-1]
#         if last_order['status'] == 'COMPLETE':
#             filled_quantity = last_order.get('filled_quantity', 0)
#             if filled_quantity == trade.quantity:
#                 trade.status = 'CLOSED'
#                 trade.exit_price = last_order['average_price']
#                 trade.exit_time = timezone.now()
#                 trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#                 trade.save()
                
#                 self.open_trades_cache.pop(trade.id, None)
#                 returned_capital = trade.exit_price * trade.quantity
#                 redis_client.incrbyfloat(self.wallet_key, float(returned_capital))
#                 redis_client.delete(f"option_exit_lock:{trade.id}")
#                 ot_logger.info(f"RECONCILED ({self.account.user.username}): {trade.symbol} to CLOSED.")
#             elif 0 < filled_quantity < trade.quantity:
#                  ot_logger.warning(f"PARTIAL FILL ({self.account.user.username}): Exit for {trade.symbol}. Original: {trade.quantity}, Exited: {filled_quantity}.")
#                  AlgoTrade.objects.create(
#                      account=self.account, symbol=trade.symbol, transaction_type='BUY',
#                      trade_type='OPTION', quantity=filled_quantity, entry_price=trade.entry_price,
#                      exit_price=last_order['average_price'], status='CLOSED', pnl=(last_order['average_price'] - trade.entry_price) * filled_quantity,
#                      entry_time=trade.entry_time, exit_time=timezone.now()
#                  )
#                  trade.quantity -= filled_quantity
#                  trade.status = 'OPEN'
#                  trade.exit_order_id = None
#                  trade.save()
#                  self.open_trades_cache[trade.id] = trade
#                  redis_client.delete(f"option_exit_lock:{trade.id}")

#         elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#             trade.status = 'OPEN'
#             trade.exit_order_id = None
#             trade.save()
#             self.open_trades_cache[trade.id] = trade
#             redis_client.delete(f"option_exit_lock:{trade.id}")
#             ot_logger.warning(f"RECONCILED ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
        
#         elif last_order['status'] == 'OPEN':
#             self._chase_order(trade, 'EXIT')

#     def _reconcile_failed_placements(self):
#         """Finds trades in DB without an order_id and marks them as FAILED."""
#         failed_placements = AlgoTrade.objects.filter(
#             account=self.account, status='PENDING_ENTRY', trade_type='OPTION', entry_order_id__isnull=True
#         )
#         for trade in failed_placements:
#             ot_logger.warning(f"RECONCILED ({self.account.user.username}): Found trade {trade.id} without order_id. Marking as FAILED.")
#             trade.status = 'FAILED'
#             trade.save()
#             self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')

#     def _chase_order(self, trade, order_type):
#         """Handles the logic for cancelling and replacing an unfilled order."""
#         placed_time = trade.entry_time if order_type == 'ENTRY' else (trade.updated_at or trade.entry_time)
#         if not placed_time or (timezone.now() - placed_time) < timedelta(seconds=CHASE_THRESHOLD_SECONDS):
#             return

#         ot_logger.warning(f"OPTIONS ({self.account.user.username}): {order_type} for {trade.symbol} pending. Chasing order.")
#         chase_key = f"option_chase:{order_type}:{trade.id}"
#         chase_count = int(redis_client.get(chase_key) or 0)

#         if chase_count >= MAX_CHASES:
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Max chase attempts for {trade.symbol}. Marking FAILED.")
#             with transaction.atomic():
#                 trade.status = 'FAILED'
#                 trade.save()
#             if order_type == 'ENTRY':
#                 self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')
#             return

#         try:
#             current_order_id = trade.entry_order_id if order_type == 'ENTRY' else trade.exit_order_id
#             self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=current_order_id)
#         except OrderException:
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): Cancel failed for {current_order_id}, may be filled.")
#             return

#         try:
#             if order_type == 'ENTRY':
#                 new_price = self._get_entry_limit_price(trade.symbol)
#                 new_order_id = self.place_order_with_retry(
#                     variety=self.kite.VARIETY_REGULAR,
#                     exchange=self.kite.EXCHANGE_NFO,
#                     tradingsymbol=trade.symbol,
#                     transaction_type=self.kite.TRANSACTION_TYPE_BUY,
#                     quantity=trade.quantity,
#                     product=self.kite.PRODUCT_MIS,
#                     order_type=self.kite.ORDER_TYPE_LIMIT,
#                     price=new_price
#                 )
#                 trade.entry_order_id = new_order_id
#                 trade.entry_time = timezone.now()
#             else: # EXIT
#                 new_price = self._get_exit_limit_price(trade.symbol)
#                 new_order_id = self.place_order_with_retry(
#                     variety=self.kite.VARIETY_REGULAR,
#                     exchange=self.kite.EXCHANGE_NFO,
#                     tradingsymbol=trade.symbol,
#                     transaction_type=self.kite.TRANSACTION_TYPE_SELL,
#                     quantity=trade.quantity,
#                     product=self.kite.PRODUCT_MIS,
#                     order_type=self.kite.ORDER_TYPE_LIMIT,
#                     price=new_price
#                 )
#                 trade.exit_order_id = new_order_id
            
#             trade.save()
#             redis_client.incr(chase_key)
#             redis_client.expire(chase_key, 3600)
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Replaced order for {trade.symbol}. New ID: {new_order_id}")

#         except Exception as e:
#             ot_logger.error(f"OPTIONS ({self.account.user.username}): Error while chasing order for {trade.symbol}: {e}", exc_info=True)

#     # --- Risk Management and Safety Checks ---

#     def check_portfolio_pnl(self):
#         """Checks total daily P&L and exits all positions if limits are breached."""
#         if not self.account.option_pnl_exit_enabled: return

#         today_start = timezone.make_aware(datetime.combine(date.today(), dt_time.min))
#         closed_trades = AlgoTrade.objects.filter(
#             account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
#         )
#         realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)

#         open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         unrealized_pnl = 0
#         if open_trades:
#             symbols = [f"NFO:{t.symbol}" for t in open_trades]
#             try:
#                 quotes = self.kite.ltp(symbols)
#                 for trade in open_trades:
#                     ltp = quotes.get(f"NFO:{trade.symbol}", {}).get('last_price', trade.entry_price)
#                     unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
#             except Exception:
#                 return

#         total_pnl = realized_pnl + unrealized_pnl
#         profit_target = self.account.option_wallet * (self.account.option_pnl_profit_target / 100)
#         stop_loss = -1 * self.account.option_wallet * (self.account.option_pnl_stop_loss / 100)
        
#         should_exit, reason = False, ""
#         if total_pnl >= profit_target:
#             should_exit, reason = True, f"Daily Profit Target Reached ({profit_target:.2f})"
#         elif total_pnl <= stop_loss:
#             should_exit, reason = True, f"Daily Stop Loss Reached ({stop_loss:.2f})"

#         if should_exit:
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. P&L: {total_pnl:.2f}")
#             redis_client.sadd(self.limit_reached_key, 'PNL_EXIT')
#             self.exit_all_positions(reason)

#     def auto_square_off(self):
#         """Exits all positions after the auto square-off time."""
#         if datetime.now(self.ist).time() >= AUTO_SQUARE_OFF_TIME:
#             if not redis_client.get(self.squared_off_key):
#                 ot_logger.warning(f"OPTIONS ({self.account.user.username}): Auto square-off time reached. Exiting all positions.")
#                 self.exit_all_positions("Auto Square-Off", use_market_order=True)
#                 redis_client.set(self.squared_off_key, "1", ex=43200)

#     def check_for_expiry_day_exit(self):
#         """Explicitly exits positions in contracts that expire today."""
#         today = datetime.now(self.ist).date()
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN':
#                 instrument = self.nfo_instruments.get(trade.symbol)
#                 if instrument and instrument['expiry'].date() == today:
#                     ot_logger.warning(f"EXPIRY DAY ({self.account.user.username}): Exiting {trade.symbol}.")
#                     self.exit_trade(trade, "Expiry Day Exit", use_market_order=True)

#     def check_exit_conditions(self, trade, current_ltp):
#         """Checks target, stop-loss, and trailing stop-loss for a single trade."""
#         trade.high_water_mark = max(trade.high_water_mark or current_ltp, current_ltp)
        
#         target = trade.entry_price * (1 + self.account.option_target_percentage / 100)
#         stop_loss = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
#         trailing_sl = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)

#         should_exit, reason = False, ""
#         if current_ltp >= target: should_exit, reason = True, "Target Hit"
#         elif current_ltp <= stop_loss: should_exit, reason = True, "Stop Loss Hit"
#         elif current_ltp <= trailing_sl: should_exit, reason = True, "Trailing SL Hit"
        
#         if should_exit:
#             ot_logger.info(f"OPTIONS ({self.account.user.username}): Exit condition for {trade.symbol}: {reason}.")
#             self.exit_trade(trade, reason)

#     def exit_all_positions(self, reason, use_market_order=False):
#         """Exits all open option positions."""
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Exiting all positions due to: {reason}")
#         for trade in list(self.open_trades_cache.values()):
#             if trade.status == 'OPEN':
#                 self.exit_trade(trade, reason, use_market_order)

#     # --- Helper & Utility Methods ---

#     def refresh_settings_periodically(self):
#         """Refreshes account settings from the database every minute."""
#         if time.time() - self.last_settings_refresh > 60:
#             self.account.refresh_from_db()
#             self.last_settings_refresh = time.time()

#     def _sync_option_trade_counts_from_db(self):
#         """Syncs daily option trade counts from the database to Redis on startup."""
#         today = datetime.now(self.ist).date()
#         self.account.refresh_from_db()

#         if self.account.option_last_trade_date != today:
#             self.account.option_last_trade_date = today
#             self.account.option_call_trades_today = 0
#             self.account.option_put_trades_today = 0
#             self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
#             redis_client.delete(self.limit_reached_key, self.squared_off_key)
        
#         pipe = redis_client.pipeline()
#         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:CE", self.account.option_call_trades_today)
#         pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:PE", self.account.option_put_trades_today)
#         pipe.setnx(self.wallet_key, self.account.option_wallet)
#         pipe.expire(self.wallet_key, 86400)
#         pipe.execute()

#     def load_open_trades(self):
#         """Loads open option trades from the DB into the cache."""
#         open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='OPTION')
#         self.open_trades_cache = {trade.id: trade for trade in open_trades}
#         ot_logger.info(f"OPTIONS ({self.account.user.username}): Loaded {len(self.open_trades_cache)} open trades.")

#     def _find_best_option_contract(self, stock, option_type):
#         """Finds the most suitable option contract based on a calculated target strike."""
#         underlying_symbol, ltp = stock['symbol'], stock['ltp']
#         all_contracts = list(self.nfo_instruments.values())
#         contracts = [i for i in all_contracts if i['name'] == underlying_symbol and i['instrument_type'] == option_type]
#         if not contracts: return None, None

#         today = datetime.now(self.ist).date()
#         future_expiries = sorted(list(set([c['expiry'].date() for c in contracts if c['expiry'].date() >= today])))
#         if not future_expiries: return None, None

#         selected_expiry = future_expiries[0]
#         if (selected_expiry - today).days < DAYS_FOR_EXPIRY_ROLLOVER and len(future_expiries) > 1:
#             selected_expiry = future_expiries[1]

#         contracts_for_expiry = [c for c in contracts if c['expiry'].date() == selected_expiry]
#         strike_step = get_strike_step(ltp)
#         percentage_move = self.account.option_strike_percentage / 100.0
#         target_price = ltp * (1 + percentage_move if option_type == 'CE' else 1 - percentage_move)
#         target_strike = round(target_price / strike_step) * strike_step

#         best_match = min(contracts_for_expiry, key=lambda c: abs(c['strike'] - target_strike), default=None)
#         if best_match:
#             return best_match['tradingsymbol'], best_match['lot_size']
#         return None, None

#     def _calculate_order_details(self, option_symbol, lot_size):
#         """Fetches quote and calculates limit price and required capital."""
#         quote = self.kite.quote(f"NFO:{option_symbol}")
#         market_depth = quote.get(f"NFO:{option_symbol}", {}).get('depth', {}).get('sell')
#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract: {option_symbol}")
        
#         ask_price = market_depth[0]['price']
#         limit_price = round_to_tick(ask_price * 1.01)
#         required_capital = limit_price * lot_size * self.account.option_lots
#         return limit_price, required_capital

#     def _has_sufficient_capital(self, required_capital, symbol):
#         """Checks Redis wallet against required capital."""
#         wallet_val = float(redis_client.get(self.wallet_key) or 0)
#         if wallet_val < required_capital:
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): Insufficient wallet for {symbol}. Required: {required_capital}, available: {wallet_val}")
#             return False
#         return True

#     def _can_place_trade(self, option_type):
#         """Checks Redis for various trade limits."""
#         limit_flags = self._get_redis_set(self.limit_reached_key)
#         if 'TOTAL' in limit_flags or option_type in limit_flags or 'PNL_EXIT' in limit_flags:
#             return False
        
#         if not self._check_and_increment_trade_count(option_type):
#             ot_logger.warning(f"OPTIONS ({self.account.user.username}): {option_type} trade limit reached.")
#             redis_client.sadd(self.limit_reached_key, option_type)
#             return False
#         return True
    
#     def _check_and_increment_trade_count(self, option_type):
#         """Atomically checks and increments trade count in Redis."""
#         key = f"option_trade_count:{self.account.id}:{date.today().isoformat()}:{option_type}"
#         max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
#         return redis_client.eval("""
#             local count = redis.call('GET', KEYS[1]) or 0
#             if tonumber(count) < tonumber(ARGV[1]) then
#                 return redis.call('INCR', KEYS[1])
#             end
#             return nil
#         """, 1, key, max_trades)

#     def _safe_decr_trade_count(self, option_type):
#         """Atomically decrements trade count, ensuring it doesn't go below zero."""
#         key = f"option_trade_count:{self.account.id}:{date.today().isoformat()}:{option_type}"
#         redis_client.eval("""
#             local count = tonumber(redis.call('GET', KEYS[1]) or '0')
#             if count > 0 then
#                 redis.call('DECR', KEYS[1])
#             end
#         """, 1, key)

#     def _update_account_trade_count(self, option_type, increment):
#         """Updates the trade count on the Account model instance."""
#         if option_type == 'CE':
#             self.account.option_call_trades_today += increment
#         else:
#             self.account.option_put_trades_today += increment
#         self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])

#     def _get_exit_limit_price(self, symbol):
#         """Gets a suitable limit price for an exit order."""
#         quote = self.kite.quote(f"NFO:{symbol}")
#         market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('buy')
#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract on exit: {symbol}")
#         bid_price = market_depth[0]['price']
#         return round_to_tick(bid_price * 0.99)

#     def _get_entry_limit_price(self, symbol):
#         """Gets a suitable limit price for a chased entry order."""
#         quote = self.kite.quote(f"NFO:{symbol}")
#         market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('sell')
#         if not market_depth or not market_depth[0].get('price'):
#             raise ValueError(f"Illiquid contract on entry chase: {symbol}")
#         ask_price = market_depth[0]['price']
#         return round_to_tick(ask_price * 1.01)

#     def _batch_update_watermarks(self):
#         """Efficiently saves all watermark updates to the database."""
#         trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
#         if trades_to_update:
#             try:
#                 AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark'])
#             except Exception as e:
#                 ot_logger.error(f"OPTIONS ({self.account.user.username}): Batch watermark update failed: {e}")

#     def _get_redis_json(self, key, default=None):
#         """Safely gets and decodes a JSON object from Redis."""
#         try:
#             raw = redis_client.get(key)
#             return json.loads(raw) if raw else default
#         except (redis.RedisError, json.JSONDecodeError):
#             return default

#     def _get_redis_set(self, key):
#         """Safely gets and decodes a set from Redis."""
#         try:
#             raw_set = redis_client.smembers(key)
#             return {s.decode() for s in raw_set}
#         except redis.RedisError:
#             return set()

#     def _filter_candidates(self, candidates, option_type):
#         """Applies user-defined filters to a list of potential trade candidates."""
#         if self.account.option_use_sector_filter:
#             if option_type == 'CE':
#                 top_sectors = self._get_redis_json('top_sectors', [])
#                 allowed_sectors = {s['symbol'] for s in top_sectors[:self.account.option_top_n_sectors]}
#             else: # PE
#                 bottom_sectors = self._get_redis_json('bottom_sectors', [])
#                 allowed_sectors = {s['symbol'] for s in bottom_sectors[:self.account.option_top_n_sectors]}
#             candidates = [c for c in candidates if c.get('sector') in allowed_sectors]

#         if option_type == 'CE':
#             candidates = [c for c in candidates if c['change'] < self.account.option_gainer_change_threshold]
#         else: # PE
#             candidates = [c for c in candidates if c['change'] > self.account.option_loser_change_threshold]
        
#         return candidates

#     @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
#     def place_order_with_retry(self, **kwargs):
#         """Places a broker order with retry logic."""
#         return self.kite.place_order(**kwargs)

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
from kiteconnect.exceptions import TokenException, GeneralException, OrderException
from django.db import transaction
from django.utils import timezone

# --- Logger and Redis Client ---
ot_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Constants ---
MAX_CHASES = 3  # Max attempts to chase an unfilled order
CHASE_THRESHOLD_SECONDS = 5  # Time to wait before chasing an order
DAYS_FOR_EXPIRY_ROLLOVER = 3  # Days before expiry to roll over to next contract
AUTO_SQUARE_OFF_TIME = dt_time(15, 10)  # 3:10 PM IST

class OptionsTradingClient:
    """
    Manages all live options trading logic for a single user account,
    with robust error handling, state reconciliation, and improved performance.
    """
    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.is_running = True
        self.lock = threading.Lock()
        self.ist = pytz.timezone('Asia/Kolkata')
        self.nfo_instruments = {}
        self.open_trades_cache = {}
        self.last_settings_refresh = time.time()
        self.last_watermark_update_time = time.time()

        # --- Redis Keys ---
        today_str = datetime.now(self.ist).date().isoformat()
        self.wallet_key = f"option_wallet:{self.account.id}:{today_str}"
        self.traded_symbols_key = f"option_traded_symbols:{self.account.id}:{today_str}"
        self.limit_reached_key = f"option_limit_reached:{self.account.id}:{today_str}"
        self.squared_off_key = f"option_squared_off:{self.account.id}:{today_str}"

        if not redis_client:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Redis client unavailable. Disabling thread.")
            self.is_running = False
        elif not all([
            self.account.option_wallet and self.account.option_wallet > 0,
            self.account.option_lots and self.account.option_lots > 0,
            self.account.option_max_total_trades and self.account.option_max_total_trades > 0
        ]):
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Account has invalid trading configuration. Disabling thread.")
            self.is_running = False

    # --- Core Lifecycle Methods ---

    def initialize(self):
        """Prepares the client for trading. Returns True on success."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Initializing engine...")
        try:
            # Fetch and structure NFO instruments for quick lookups
            nfo_list = self.kite.instruments("NFO")
            self.nfo_instruments = {inst['tradingsymbol']: inst for inst in nfo_list}
            if not self.nfo_instruments:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to fetch NFO instruments.")
                return False
            
            self._sync_option_trade_counts_from_db()
            self.load_open_trades()
            
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Initialization complete.")
            return True
        except Exception as e:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Critical error during initialization: {e}")
            return False

    def run(self):
        """Main run loop for the client."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Starting thread.")
        
        if not self.initialize():
            self.is_running = False
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Halting thread due to initialization failure.")
            return

        while self.is_running:
            try:
                self.refresh_settings_periodically()
                
                now_ist = datetime.now(self.ist)
                if not (self.account.option_trading_start_time <= now_ist.time() <= dt_time(15, 30) and now_ist.weekday() < 5):
                    time.sleep(10)
                    continue

                # --- Core Logic Execution ---
                self.reconcile_all_trades()
                self.check_for_expiry_day_exit()
                self.auto_square_off()
                self.check_portfolio_pnl()
                self.monitor_and_manage_trades()

                if now_ist.time() <= self.account.option_trading_end_time:
                    self.scan_for_new_trade_signals()

            except TokenException as e:
                ot_logger.critical(f"OPTIONS ({self.account.user.username}): TOKEN EXPIRED. Stopping thread. Error: {e}")
                self.is_running = False
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Unhandled error in run loop: {e}", exc_info=True)
                time.sleep(5)
        
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Thread stopped.")

    # --- Trade Execution and Management ---

    def scan_for_new_trade_signals(self):
        """Scans market data from Redis and triggers trade placement."""
        live_ohlc_data = self._get_redis_json('live_ohlc_data')
        if not live_ohlc_data:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): No live_ohlc_data available in Redis. Attempting Kite API fallback.")
            live_ohlc_data = self._fetch_kite_ohlc()
            if not live_ohlc_data:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to fetch OHLC data from Kite API.")
                return

        gainers = self._get_redis_json('top_gainers', [])
        losers = self._get_redis_json('top_losers', [])
        
        # Log the structure of gainers, losers, and live_ohlc_data for debugging
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Gainers: {gainers[:5]}, Losers: {losers[:5]}")
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Live OHLC data sample: {dict(list(live_ohlc_data.items())[:5])}")

        call_candidates = self._filter_candidates(gainers, 'CE')
        put_candidates = self._filter_candidates(losers, 'PE')

        fno_stocks = set(settings.SIMULATION_FNO_STOCKS)
        traded_today = self._get_redis_set(self.traded_symbols_key)

        now_time = datetime.now(self.ist).time()
        if now_time >= self.account.option_call_start_time:
            for stock in call_candidates:
                symbol = stock.get('symbol')
                if not symbol:
                    ot_logger.warning(f"OPTIONS ({self.account.user.username}): Skipping CALL candidate with missing symbol: {stock}")
                    continue
                if symbol in fno_stocks and symbol not in traded_today:
                    data = live_ohlc_data.get(symbol)
                    if not data:
                        ot_logger.warning(f"OPTIONS ({self.account.user.username}): No OHLC data for CALL candidate {symbol}")
                        continue
                    if not all(key in data for key in ['open', 'low', 'high', 'ltp']):
                        ot_logger.warning(f"OPTIONS ({self.account.user.username}): Incomplete OHLC data for {symbol}: {data}")
                        continue
                    # Ensure data has a 'symbol' key; if not, add it from the candidate
                    if 'symbol' not in data:
                        data['symbol'] = symbol
                        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Added missing 'symbol' key for {symbol}: {data}")
                    if data.get('open') == data.get('low') and data.get('ltp') >= data.get('high'):
                        ot_logger.info(f"OPTIONS ({self.account.user.username}): Found CALL candidate: {symbol}")
                        self.initiate_trade(data, 'CE')

        if now_time >= self.account.option_put_start_time:
            for stock in put_candidates:
                symbol = stock.get('symbol')
                if not symbol:
                    ot_logger.warning(f"OPTIONS ({self.account.user.username}): Skipping PUT candidate with missing symbol: {stock}")
                    continue
                if symbol in fno_stocks and symbol not in traded_today:
                    data = live_ohlc_data.get(symbol)
                    if not data:
                        ot_logger.warning(f"OPTIONS ({self.account.user.username}): No OHLC data for PUT candidate {symbol}")
                        continue
                    if not all(key in data for key in ['open', 'high', 'ltp']):
                        ot_logger.warning(f"OPTIONS ({self.account.user.username}): Incomplete OHLC data for {symbol}: {data}")
                        continue
                    # Ensure data has a 'symbol' key; if not, add it from the candidate
                    if 'symbol' not in data:
                        data['symbol'] = symbol
                        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Added missing 'symbol' key for {symbol}: {data}")
                    if data.get('open') == data.get('high') and data.get('ltp') <= data.get('low'):
                        ot_logger.info(f"OPTIONS ({self.account.user.username}): Found PUT candidate: {symbol}")
                        self.initiate_trade(data, 'PE')

    def initiate_trade(self, stock, option_type):
        """
        Handles the entire process of placing a new trade, from DB creation to order placement.
        This new flow prevents orphaned orders.
        """
        if not isinstance(stock, dict) or 'symbol' not in stock:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Invalid stock data for {option_type} trade: {stock}")
            return

        underlying_symbol = stock['symbol']
        lock_key = f"option_place_lock:{self.account.id}:{underlying_symbol}"
        if not redis_client.set(lock_key, "1", nx=True, ex=10):
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Placement already in progress for {underlying_symbol}. Skipping.")
            return

        trade = None
        try:
            if not self._can_place_trade(option_type):
                return

            option_symbol, lot_size = self._find_best_option_contract(stock, option_type)
            if not option_symbol:
                self._safe_decr_trade_count(option_type)
                return

            limit_price, required_capital = self._calculate_order_details(option_symbol, lot_size)
            if not self._has_sufficient_capital(required_capital, option_symbol):
                self._safe_decr_trade_count(option_type)
                return

            quantity = lot_size * self.account.option_lots
            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account, symbol=option_symbol, transaction_type='BUY',
                    trade_type='OPTION', quantity=quantity, entry_price=limit_price,
                    status='PENDING_ENTRY', entry_time=timezone.now()
                )
                self._update_account_trade_count(option_type, 1)

            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR,
                exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=option_symbol,
                transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                quantity=quantity,
                product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT,
                price=limit_price
            )
            
            trade.entry_order_id = order_id
            trade.save(update_fields=['entry_order_id'])
            
            redis_client.sadd(self.traded_symbols_key, underlying_symbol)
            ot_logger.info(f"OPTIONS ENTRY PLACED ({self.account.user.username}): For {option_symbol}, Order ID: {order_id}")

        except Exception as e:
            ot_logger.exception(f"OPTIONS ({self.account.user.username}): Failed to initiate trade for {underlying_symbol}: {e}")
            if trade and trade.id:
                trade.status = 'FAILED'
                trade.save(update_fields=['status'])
            self._safe_decr_trade_count(option_type)
        finally:
            redis_client.delete(lock_key)

    def _fetch_kite_ohlc(self):
        """Fetches OHLC data from Kite API as a fallback if Redis data is unavailable."""
        try:
            symbols = settings.SIMULATION_FNO_STOCKS
            quotes = self.kite.quote([f"NSE:{symbol}" for symbol in symbols])
            ohlc_data = {}
            for symbol in symbols:
                quote = quotes.get(f"NSE:{symbol}", {})
                if quote:
                    ohlc_data[symbol] = {
                        'symbol': symbol,
                        'open': quote.get('ohlc', {}).get('open', 0),
                        'high': quote.get('ohlc', {}).get('high', 0),
                        'low': quote.get('ohlc', {}).get('low', 0),
                        'ltp': quote.get('last_price', 0),
                        'close': quote.get('ohlc', {}).get('close', 0)
                    }
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Fetched OHLC data from Kite API for {len(ohlc_data)} symbols.")
            return ohlc_data
        except Exception as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to fetch OHLC from Kite API: {e}")
            return {}

    def monitor_and_manage_trades(self):
        """Monitors open positions using a more efficient batch LTP call."""
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if not open_trades: return
        
        symbols_to_check = [f"NFO:{trade.symbol}" for trade in open_trades]
        try:
            quotes = self.kite.ltp(symbols_to_check)
        except Exception:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Failed to fetch batch LTP for monitoring.")
            return

        for trade in open_trades:
            ltp_data = quotes.get(f"NFO:{trade.symbol}")
            if not ltp_data: continue
            
            self.check_exit_conditions(trade, ltp_data['last_price'])
        
        self._batch_update_watermarks()

    def exit_trade(self, trade, reason, use_market_order=False):
        """Places an exit order. Can be forced to use a Market Order."""
        lock_key = f"option_exit_lock:{trade.id}"
        if not redis_client.set(lock_key, 'locked', nx=True, ex=60):
            return

        try:
            order_type = self.kite.ORDER_TYPE_MARKET if use_market_order else self.kite.ORDER_TYPE_LIMIT
            price = 0 if use_market_order else self._get_exit_limit_price(trade.symbol)

            order_id = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR,
                exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol,
                transaction_type=self.kite.TRANSACTION_TYPE_SELL,
                quantity=trade.quantity,
                product=self.kite.PRODUCT_MIS,
                order_type=order_type,
                price=price
            )
            
            with transaction.atomic():
                trade.status = 'PENDING_EXIT'
                trade.exit_order_id = order_id
                trade.save(update_fields=['status', 'exit_order_id'])
            
            self.open_trades_cache[trade.id] = trade
            ot_logger.info(f"OPTIONS EXIT PLACED ({self.account.user.username}): For {trade.symbol} due to {reason}. Order Type: {order_type}")
        except Exception as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to place exit for {trade.symbol}: {e}")
            redis_client.delete(lock_key)

    # --- Reconciliation Logic ---

    def reconcile_all_trades(self):
        """Reconciles all trades not in a terminal state."""
        self._reconcile_failed_placements()
        
        pending_trades = AlgoTrade.objects.filter(
            account=self.account, status__in=['PENDING_ENTRY', 'PENDING_EXIT'], trade_type='OPTION'
        )
        for trade in pending_trades:
            try:
                with transaction.atomic():
                    trade_to_process = AlgoTrade.objects.select_for_update().get(id=trade.id)
                    
                    if trade_to_process.status == 'PENDING_ENTRY':
                        self._reconcile_entry(trade_to_process)
                    elif trade_to_process.status == 'PENDING_EXIT':
                        self._reconcile_exit(trade_to_process)
            except AlgoTrade.DoesNotExist:
                continue
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Reconcile error for trade {trade.id}: {e}")

    def _reconcile_entry(self, trade):
        """Reconciles a single PENDING_ENTRY trade, handling partial fills."""
        order_history = self.kite.order_history(trade.entry_order_id)
        if not order_history: return

        last_order = order_history[-1]
        if last_order['status'] == 'COMPLETE':
            filled_quantity = last_order.get('filled_quantity', 0)
            if filled_quantity > 0:
                trade.status = 'OPEN'
                trade.entry_price = last_order['average_price']
                trade.high_water_mark = trade.entry_price
                
                if filled_quantity < trade.quantity:
                    ot_logger.warning(f"PARTIAL FILL ({self.account.user.username}): Entry for {trade.symbol}. Original: {trade.quantity}, Filled: {filled_quantity}.")
                    trade.quantity = filled_quantity
                
                trade.save()
                self.open_trades_cache[trade.id] = trade
                executed_capital = trade.entry_price * trade.quantity
                redis_client.incrbyfloat(self.wallet_key, -float(executed_capital))
                ot_logger.info(f"RECONCILED ({self.account.user.username}): {trade.symbol} to OPEN.")
            else:
                trade.status = 'FAILED'
                trade.save()
                self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')
        
        elif last_order['status'] in ['REJECTED', 'CANCELLED']:
            trade.status = 'FAILED'
            trade.save()
            self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')
            ot_logger.warning(f"RECONCILED ({self.account.user.username}): Entry for {trade.symbol} FAILED.")
        
        elif last_order['status'] == 'OPEN':
            self._chase_order(trade, 'ENTRY')

    def _reconcile_exit(self, trade):
        """Reconciles a single PENDING_EXIT trade, handling partial fills."""
        order_history = self.kite.order_history(trade.exit_order_id)
        if not order_history: return

        last_order = order_history[-1]
        if last_order['status'] == 'COMPLETE':
            filled_quantity = last_order.get('filled_quantity', 0)
            if filled_quantity == trade.quantity:
                trade.status = 'CLOSED'
                trade.exit_price = last_order['average_price']
                trade.exit_time = timezone.now()
                trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                trade.save()
                
                self.open_trades_cache.pop(trade.id, None)
                returned_capital = trade.exit_price * trade.quantity
                redis_client.incrbyfloat(self.wallet_key, float(returned_capital))
                redis_client.delete(f"option_exit_lock:{trade.id}")
                ot_logger.info(f"RECONCILED ({self.account.user.username}): {trade.symbol} to CLOSED.")
            elif 0 < filled_quantity < trade.quantity:
                ot_logger.warning(f"PARTIAL FILL ({self.account.user.username}): Exit for {trade.symbol}. Original: {trade.quantity}, Exited: {filled_quantity}.")
                AlgoTrade.objects.create(
                    account=self.account, symbol=trade.symbol, transaction_type='BUY',
                    trade_type='OPTION', quantity=filled_quantity, entry_price=trade.entry_price,
                    exit_price=last_order['average_price'], status='CLOSED', 
                    pnl=(last_order['average_price'] - trade.entry_price) * filled_quantity,
                    entry_time=trade.entry_time, exit_time=timezone.now()
                )
                trade.quantity -= filled_quantity
                trade.status = 'OPEN'
                trade.exit_order_id = None
                trade.save()
                self.open_trades_cache[trade.id] = trade
                redis_client.delete(f"option_exit_lock:{trade.id}")

        elif last_order['status'] in ['REJECTED', 'CANCELLED']:
            trade.status = 'OPEN'
            trade.exit_order_id = None
            trade.save()
            self.open_trades_cache[trade.id] = trade
            redis_client.delete(f"option_exit_lock:{trade.id}")
            ot_logger.warning(f"RECONCILED ({self.account.user.username}): Exit for {trade.symbol} FAILED. Reverting to OPEN.")
        
        elif last_order['status'] == 'OPEN':
            self._chase_order(trade, 'EXIT')

    def _reconcile_failed_placements(self):
        """Finds trades in DB without an order_id and marks them as FAILED."""
        failed_placements = AlgoTrade.objects.filter(
            account=self.account, status='PENDING_ENTRY', trade_type='OPTION', entry_order_id__isnull=True
        )
        for trade in failed_placements:
            ot_logger.warning(f"RECONCILED ({self.account.user.username}): Found trade {trade.id} without order_id. Marking as FAILED.")
            trade.status = 'FAILED'
            trade.save()
            self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')

    def _chase_order(self, trade, order_type):
        """Handles the logic for cancelling and replacing an unfilled order."""
        placed_time = trade.entry_time if order_type == 'ENTRY' else (trade.updated_at or trade.entry_time)
        if not placed_time or (timezone.now() - placed_time) < timedelta(seconds=CHASE_THRESHOLD_SECONDS):
            return

        ot_logger.warning(f"OPTIONS ({self.account.user.username}): {order_type} for {trade.symbol} pending. Chasing order.")
        chase_key = f"option_chase:{order_type}:{trade.id}"
        chase_count = int(redis_client.get(chase_key) or 0)

        if chase_count >= MAX_CHASES:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Max chase attempts for {trade.symbol}. Marking FAILED.")
            with transaction.atomic():
                trade.status = 'FAILED'
                trade.save()
            if order_type == 'ENTRY':
                self._safe_decr_trade_count('CE' if 'CE' in trade.symbol else 'PE')
            return

        try:
            current_order_id = trade.entry_order_id if order_type == 'ENTRY' else trade.exit_order_id
            self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=current_order_id)
        except OrderException:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Cancel failed for {current_order_id}, may be filled.")
            return

        try:
            if order_type == 'ENTRY':
                new_price = self._get_entry_limit_price(trade.symbol)
                new_order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR,
                    exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=trade.symbol,
                    transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                    quantity=trade.quantity,
                    product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT,
                    price=new_price
                )
                trade.entry_order_id = new_order_id
                trade.entry_time = timezone.now()
            else:  # EXIT
                new_price = self._get_exit_limit_price(trade.symbol)
                new_order_id = self.place_order_with_retry(
                    variety=self.kite.VARIETY_REGULAR,
                    exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=trade.symbol,
                    transaction_type=self.kite.TRANSACTION_TYPE_SELL,
                    quantity=trade.quantity,
                    product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT,
                    price=new_price
                )
                trade.exit_order_id = new_order_id
            
            trade.save()
            redis_client.incr(chase_key)
            redis_client.expire(chase_key, 3600)
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Replaced order for {trade.symbol}. New ID: {new_order_id}")
        except Exception as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Error while chasing order for {trade.symbol}: {e}", exc_info=True)

    # --- Risk Management and Safety Checks ---

    def check_portfolio_pnl(self):
        """Checks total daily P&L and exits all positions if limits are breached."""
        if not self.account.option_pnl_exit_enabled: return

        today_start = timezone.make_aware(datetime.combine(date.today(), dt_time.min))
        closed_trades = AlgoTrade.objects.filter(
            account=self.account, status='CLOSED', trade_type='OPTION', exit_time__gte=today_start
        )
        realized_pnl = sum(trade.pnl for trade in closed_trades if trade.pnl is not None)

        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        unrealized_pnl = 0
        if open_trades:
            symbols = [f"NFO:{t.symbol}" for t in open_trades]
            try:
                quotes = self.kite.ltp(symbols)
                for trade in open_trades:
                    ltp = quotes.get(f"NFO:{trade.symbol}", {}).get('last_price', trade.entry_price)
                    unrealized_pnl += (ltp - trade.entry_price) * trade.quantity
            except Exception:
                return

        total_pnl = realized_pnl + unrealized_pnl
        profit_target = self.account.option_wallet * (self.account.option_pnl_profit_target / 100)
        stop_loss = -1 * self.account.option_wallet * (self.account.option_pnl_stop_loss / 100)
        
        should_exit, reason = False, ""
        if total_pnl >= profit_target:
            should_exit, reason = True, f"Daily Profit Target Reached ({profit_target:.2f})"
        elif total_pnl <= stop_loss:
            should_exit, reason = True, f"Daily Stop Loss Reached ({stop_loss:.2f})"

        if should_exit:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): P&L EXIT TRIGGERED! Reason: {reason}. P&L: {total_pnl:.2f}")
            redis_client.sadd(self.limit_reached_key, 'PNL_EXIT')
            self.exit_all_positions(reason)

    def auto_square_off(self):
        """Exits all positions after the auto square-off time."""
        if datetime.now(self.ist).time() >= AUTO_SQUARE_OFF_TIME:
            if not redis_client.get(self.squared_off_key):
                ot_logger.warning(f"OPTIONS ({self.account.user.username}): Auto square-off time reached. Exiting all positions.")
                self.exit_all_positions("Auto Square-Off", use_market_order=True)
                redis_client.set(self.squared_off_key, "1", ex=43200)

    def check_for_expiry_day_exit(self):
        """Explicitly exits positions in contracts that expire today."""
        today = datetime.now(self.ist).date()
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                instrument = self.nfo_instruments.get(trade.symbol)
                if instrument and instrument['expiry'].date() == today:
                    ot_logger.warning(f"EXPIRY DAY ({self.account.user.username}): Exiting {trade.symbol}.")
                    self.exit_trade(trade, "Expiry Day Exit", use_market_order=True)

    def check_exit_conditions(self, trade, current_ltp):
        """Checks target, stop-loss, and trailing stop-loss for a single trade."""
        trade.high_water_mark = max(trade.high_water_mark or current_ltp, current_ltp)
        
        target = trade.entry_price * (1 + self.account.option_target_percentage / 100)
        stop_loss = trade.entry_price * (1 - self.account.option_sl_percentage / 100)
        trailing_sl = trade.high_water_mark * (1 - self.account.option_trailing_sl_percentage / 100)

        should_exit, reason = False, ""
        if current_ltp >= target: 
            should_exit, reason = True, "Target Hit"
        elif current_ltp <= stop_loss: 
            should_exit, reason = True, "Stop Loss Hit"
        elif current_ltp <= trailing_sl: 
            should_exit, reason = True, "Trailing SL Hit"
        
        if should_exit:
            ot_logger.info(f"OPTIONS ({self.account.user.username}): Exit condition for {trade.symbol}: {reason}.")
            self.exit_trade(trade, reason)

    def exit_all_positions(self, reason, use_market_order=False):
        """Exits all open option positions."""
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Exiting all positions due to: {reason}")
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN':
                self.exit_trade(trade, reason, use_market_order)

    # --- Helper & Utility Methods ---

    def refresh_settings_periodically(self):
        """Refreshes account settings from the database every minute."""
        if time.time() - self.last_settings_refresh > 60:
            self.account.refresh_from_db()
            self.last_settings_refresh = time.time()

    def _sync_option_trade_counts_from_db(self):
        """Syncs daily option trade counts from the database to Redis on startup."""
        today = datetime.now(self.ist).date()
        self.account.refresh_from_db()

        if self.account.option_last_trade_date != today:
            self.account.option_last_trade_date = today
            self.account.option_call_trades_today = 0
            self.account.option_put_trades_today = 0
            self.account.save(update_fields=['option_last_trade_date', 'option_call_trades_today', 'option_put_trades_today'])
            redis_client.delete(self.limit_reached_key, self.squared_off_key)
        
        pipe = redis_client.pipeline()
        pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:CE", self.account.option_call_trades_today)
        pipe.set(f"option_trade_count:{self.account.id}:{today.isoformat()}:PE", self.account.option_put_trades_today)
        pipe.setnx(self.wallet_key, self.account.option_wallet)
        pipe.expire(self.wallet_key, 86400)
        pipe.execute()

    def load_open_trades(self):
        """Loads open option trades from the DB into the cache."""
        open_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_EXIT'], trade_type='OPTION')
        self.open_trades_cache = {trade.id: trade for trade in open_trades}
        ot_logger.info(f"OPTIONS ({self.account.user.username}): Loaded {len(self.open_trades_cache)} open trades.")

    def _find_best_option_contract(self, stock, option_type):
        """Finds the most suitable option contract based on a calculated target strike."""
        underlying_symbol = stock['symbol']
        ltp = stock['ltp']
        all_contracts = list(self.nfo_instruments.values())
        contracts = [i for i in all_contracts if i['name'] == underlying_symbol and i['instrument_type'] == option_type]
        if not contracts: 
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): No option contracts found for {underlying_symbol}, {option_type}")
            return None, None

        today = datetime.now(self.ist).date()
        future_expiries = sorted(list(set(c['expiry'].date() for c in contracts if c['expiry'].date() >= today)))
        if not future_expiries: 
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): No valid expiries for {underlying_symbol}, {option_type}")
            return None, None

        selected_expiry = future_expiries[0]
        if (selected_expiry - today).days < DAYS_FOR_EXPIRY_ROLLOVER and len(future_expiries) > 1:
            selected_expiry = future_expiries[1]

        contracts_for_expiry = [c for c in contracts if c['expiry'].date() == selected_expiry]
        strike_step = get_strike_step(ltp)
        percentage_move = self.account.option_strike_percentage / 100.0
        target_price = ltp * (1 + percentage_move if option_type == 'CE' else 1 - percentage_move)
        target_strike = round(target_price / strike_step) * strike_step

        best_match = min(contracts_for_expiry, key=lambda c: abs(c['strike'] - target_strike), default=None)
        if best_match:
            return best_match['tradingsymbol'], best_match['lot_size']
        ot_logger.warning(f"OPTIONS ({self.account.user.username}): No matching option contract for {underlying_symbol}, {option_type}")
        return None, None

    def _calculate_order_details(self, option_symbol, lot_size):
        """Fetches quote and calculates limit price and required capital."""
        quote = self.kite.quote(f"NFO:{option_symbol}")
        market_depth = quote.get(f"NFO:{option_symbol}", {}).get('depth', {}).get('sell')
        if not market_depth or not market_depth[0].get('price'):
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Illiquid contract: {option_symbol}")
            raise ValueError(f"Illiquid contract: {option_symbol}")
        
        ask_price = market_depth[0]['price']
        limit_price = round_to_tick(ask_price * 1.01)
        required_capital = limit_price * lot_size * self.account.option_lots
        return limit_price, required_capital

    def _has_sufficient_capital(self, required_capital, symbol):
        """Checks Redis wallet against required capital."""
        wallet_val = float(redis_client.get(self.wallet_key) or 0)
        if wallet_val < required_capital:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Insufficient wallet for {symbol}. Required: {required_capital}, available: {wallet_val}")
            return False
        return True

    def _can_place_trade(self, option_type):
        """Checks Redis for various trade limits."""
        limit_flags = self._get_redis_set(self.limit_reached_key)
        if 'TOTAL' in limit_flags or option_type in limit_flags or 'PNL_EXIT' in limit_flags:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Trade limit reached for {option_type}")
            return False
        
        if not self._check_and_increment_trade_count(option_type):
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): {option_type} trade limit reached.")
            redis_client.sadd(self.limit_reached_key, option_type)
            return False
        return True
    
    def _check_and_increment_trade_count(self, option_type):
        """Atomically checks and increments trade count in Redis."""
        key = f"option_trade_count:{self.account.id}:{date.today().isoformat()}:{option_type}"
        max_trades = self.account.option_max_call_trades if option_type == 'CE' else self.account.option_max_put_trades
        return redis_client.eval("""
            local count = redis.call('GET', KEYS[1]) or 0
            if tonumber(count) < tonumber(ARGV[1]) then
                return redis.call('INCR', KEYS[1])
            end
            return nil
        """, 1, key, max_trades)

    def _safe_decr_trade_count(self, option_type):
        """Atomically decrements trade count, ensuring it doesn't go below zero."""
        key = f"option_trade_count:{self.account.id}:{date.today().isoformat()}:{option_type}"
        redis_client.eval("""
            local count = tonumber(redis.call('GET', KEYS[1]) or '0')
            if count > 0 then
                redis.call('DECR', KEYS[1])
            end
        """, 1, key)

    def _update_account_trade_count(self, option_type, increment):
        """Updates the trade count on the Account model instance."""
        if option_type == 'CE':
            self.account.option_call_trades_today += increment
        else:
            self.account.option_put_trades_today += increment
        self.account.save(update_fields=['option_call_trades_today', 'option_put_trades_today'])

    def _get_exit_limit_price(self, symbol):
        """Gets a suitable limit price for an exit order."""
        quote = self.kite.quote(f"NFO:{symbol}")
        market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('buy')
        if not market_depth or not market_depth[0].get('price'):
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Illiquid contract on exit: {symbol}")
            raise ValueError(f"Illiquid contract on exit: {symbol}")
        bid_price = market_depth[0]['price']
        return round_to_tick(bid_price * 0.99)

    def _get_entry_limit_price(self, symbol):
        """Gets a suitable limit price for a chased entry order."""
        quote = self.kite.quote(f"NFO:{symbol}")
        market_depth = quote.get(f"NFO:{symbol}", {}).get('depth', {}).get('sell')
        if not market_depth or not market_depth[0].get('price'):
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Illiquid contract on entry chase: {symbol}")
            raise ValueError(f"Illiquid contract on entry chase: {symbol}")
        ask_price = market_depth[0]['price']
        return round_to_tick(ask_price * 1.01)

    def _batch_update_watermarks(self):
        """Efficiently saves all watermark updates to the database."""
        trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if trades_to_update:
            try:
                AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark'])
            except Exception as e:
                ot_logger.error(f"OPTIONS ({self.account.user.username}): Batch watermark update failed: {e}")

    def _get_redis_json(self, key, default=None):
        """Safely gets and decodes a JSON object from Redis."""
        try:
            raw = redis_client.get(key)
            if raw:
                decoded = json.loads(raw)
                ot_logger.debug(f"OPTIONS ({self.account.user.username}): Fetched Redis key {key}: {decoded}")
                return decoded
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): Redis key {key} is empty")
            return default
        except (redis.RedisError, json.JSONDecodeError) as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to fetch or decode Redis key {key}: {e}")
            return default

    def _get_redis_set(self, key):
        """Safely gets and decodes a set from Redis."""
        try:
            raw_set = redis_client.smembers(key)
            decoded_set = {s.decode() for s in raw_set}
            ot_logger.debug(f"OPTIONS ({self.account.user.username}): Fetched Redis set {key}: {decoded_set}")
            return decoded_set
        except redis.RedisError as e:
            ot_logger.error(f"OPTIONS ({self.account.user.username}): Failed to fetch Redis set {key}: {e}")
            return set()

    def _filter_candidates(self, candidates, option_type):
        """Applies user-defined filters to a list of potential trade candidates."""
        if not candidates:
            ot_logger.warning(f"OPTIONS ({self.account.user.username}): No {option_type} candidates provided.")
            return []

        if self.account.option_use_sector_filter:
            if option_type == 'CE':
                top_sectors = self._get_redis_json('top_sectors', [])
                allowed_sectors = {s.get('symbol', '') for s in top_sectors[:self.account.option_top_n_sectors] if 'symbol' in s}
            else:  # PE
                bottom_sectors = self._get_redis_json('bottom_sectors', [])
                allowed_sectors = {s.get('symbol', '') for s in bottom_sectors[:self.account.option_top_n_sectors] if 'symbol' in s}
            candidates = [c for c in candidates if c.get('sector') in allowed_sectors]

        if option_type == 'CE':
            candidates = [c for c in candidates if c.get('change', 0) < self.account.option_gainer_change_threshold]
        else:  # PE
            candidates = [c for c in candidates if c.get('change', 0) > self.account.option_loser_change_threshold]
        
        ot_logger.debug(f"OPTIONS ({self.account.user.username}): Filtered {option_type} candidates: {candidates[:5]}")
        return candidates

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.2, min=0.5, max=2), retry=retry_if_not_exception_type(TokenException))
    def place_order_with_retry(self, **kwargs):
        """Places a broker order with retry logic."""
        return self.kite.place_order(**kwargs)