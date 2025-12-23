

# # # # """
# # # # RACE-CONDITION PROOF TRADING ENGINE (FINAL INTEGRATED VERSION)
# # # # FILENAME: run_algotrading.py

# # # # Strategy: 9:15 Breakout with Candle Confirmation.
# # # # Architecture: Memory-First Monitoring + Redis Limit Authority.
# # # # Stream Logic: Updated to use Consumer Groups (No historical replay).
# # # # """

# # # # import json
# # # # import logging
# # # # import threading
# # # # import time
# # # # import redis
# # # # import math
# # # # import pytz
# # # # import signal
# # # # from datetime import datetime, date, time as dt_time, timedelta
# # # # from concurrent.futures import ThreadPoolExecutor
# # # # from typing import Any, Dict, Optional, List, Union

# # # # from django.core.management.base import BaseCommand
# # # # from django.db import transaction
# # # # from django.utils import timezone
# # # # from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, retry_if_not_exception_type
# # # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# # # # from trading.models import Account, AlgoTrade
# # # # from trading.utils import get_redis_connection, get_kite
# # # # from django.conf import settings

# # # # # --- STRATEGY IMPORTS ---
# # # # # Ensure these files exist in your 'trading' directory
# # # # try:
# # # #     from trading.option_trading_engine import OptionsTradingClient
# # # # except ImportError:
# # # #     OptionsTradingClient = None

# # # # try:
# # # #     from trading.retest_breakout_engine import RetestBreakoutClient
# # # # except ImportError:
# # # #     RetestBreakoutClient = None

# # # # try:
# # # #     from trading.cash_breakout_engine import CashBreakoutClient
# # # # except ImportError:
# # # #     CashBreakoutClient = None

# # # # try:
# # # #     from trading.cash_breakdown_engine import CashBreakdownClient
# # # # except ImportError:
# # # #     CashBreakdownClient = None

# # # # # Configure Logger
# # # # logger = logging.getLogger(__name__)

# # # # IST = pytz.timezone("Asia/Kolkata")
# # # # redis_client = get_redis_connection()

# # # # # --- Global Thread Management ---
# # # # running_client_threads: Dict[int, Dict[str, Any]] = {}
# # # # master_lock = threading.Lock()

# # # # # Sub-strategy tracking maps
# # # # running_option_client_threads = {}
# # # # master_option_lock = threading.Lock()

# # # # running_retest_client_threads = {}
# # # # master_retest_lock = threading.Lock()

# # # # running_breakout_cash_threads = {}
# # # # master_breakout_cash_lock = threading.Lock()

# # # # running_breakdown_cash_threads = {}
# # # # master_breakdown_cash_lock = threading.Lock()

# # # # shutdown_event = threading.Event()

# # # # # --- Strategy Constants ---
# # # # CANDLE_STREAM_KEY = "candle_1m"
# # # # RISK_REWARD_RATIO = 2.5
# # # # TSL_TRIGGER_RATIO = 1.4
# # # # SL_BUFFER_PCT = 0.0005
# # # # ENTRY_OFFSET_PCT = 0.0001
# # # # RECONCILIATION_INTERVAL_SECONDS = 1
# # # # MONEY_POWER_THRESHOLD = 20000000 # 2 Crore

# # # # # --- Helper Class for In-Memory Monitoring ---
# # # # class VirtualTrade:
# # # #     """
# # # #     Lightweight object to hold monitoring state in RAM.
# # # #     """
# # # #     def __init__(self, symbol: str, reference_level: float, sl_price: float):
# # # #         self.symbol = symbol
# # # #         self.reference_level = reference_level 
# # # #         self.status = "WAITING_FOR_CANDLE_CLOSE" 
# # # #         self.high_water_mark = 0.0 
# # # #         self.low_water_mark = sl_price       
# # # #         self.created_at = time.time()

# # # #     def __repr__(self):
# # # #         return f"<{self.symbol} | {self.status} | Ref: {self.reference_level} | Trigger: {self.high_water_mark}>"

# # # # # -------------------------- TradingClient (9:15 Strategy) ---------------------------------
# # # # class TradingClient:
# # # #     """
# # # #     Handles the 9:15 Setup Strategy using In-Memory Monitoring and Strict Limits.
# # # #     Uses Redis Consumer Groups to ensure only NEW candles are processed.
# # # #     """
# # # #     def __init__(self, account: Account):
# # # #         self.account = account
# # # #         self.username = account.user.username
# # # #         logger.info(f"[{self.username}] Initializing TradingClient (9:15 Strategy)...")
        
# # # #         try:
# # # #             self.kite = get_kite(account)
# # # #             logger.debug(f"[{self.username}] KiteConnect session established.")
# # # #         except Exception as e:
# # # #             logger.error(f"[{self.username}] Failed to establish Kite session: {e}")
# # # #             self.is_running = False
# # # #             return

# # # #         self.is_running = True
        
# # # #         # --- THREAD SAFETY LOCK ---
# # # #         self.trade_lock = threading.Lock()

# # # #         # --- MEMORY STORES ---
# # # #         self.open_trades: Dict[int, AlgoTrade] = {} 
# # # #         self.monitored_trades: Dict[str, VirtualTrade] = {} 

# # # #         # Redis Keys
# # # #         today = datetime.now(IST).date()
# # # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # # #         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today}" 
# # # #         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today.isoformat()}"
        
# # # #         # --- REDIS STREAM CONFIGURATION (CONSUMER GROUP) ---
# # # #         self.group_name = f"ALGO_GROUP:{self.account.id}"
# # # #         self.consumer_name = f"ALGO_WORKER:{threading.get_ident()}"
        
# # # #         if redis_client:
# # # #             try:
# # # #                 # mkstream=True ensures the stream exists. id='0' allows reading history if needed (but we filter below)
# # # #                 redis_client.xgroup_create(CANDLE_STREAM_KEY, self.group_name, id='0', mkstream=True)
# # # #                 logger.info(f"[{self.username}] Redis Consumer Group '{self.group_name}' initialized.")
# # # #             except redis.exceptions.ResponseError as e:
# # # #                 if 'BUSYGROUP' not in str(e):
# # # #                     logger.error(f"[{self.username}] Group Create Error: {e}")
# # # #         else:
# # # #             logger.error(f"[{self.username}] CRITICAL: Redis client unavailable.")
# # # #             self.is_running = False
# # # #             return

# # # #         self.last_settings_refresh_time = time.time()
# # # #         self.last_reconcile_time = time.time()

# # # #         # 1. Load Data
# # # #         self._load_trades_from_db()
# # # #         self._restore_monitoring_from_redis()
        
# # # #         # 2. Sync Counters
# # # #         self._sync_trade_counts_robust()
# # # #         logger.info(f"[{self.username}] Client Initialization Complete.")

# # # #     def _load_trades_from_db(self) -> None:
# # # #         """Loads active trades to prevent duplicate entries."""
# # # #         try:
# # # #             qs_active = AlgoTrade.objects.filter(
# # # #                 account=self.account, 
# # # #                 status__in=["INITIALIZING", "OPEN", "PENDING_ENTRY", "PENDING_EXIT"]
# # # #             )
# # # #             for t in qs_active:
# # # #                 self.open_trades[t.id] = t
# # # #                 redis_client.sadd(self.traded_symbols_key, t.symbol)
            
# # # #             logger.info(f"[{self.username}] Loaded {qs_active.count()} active trades from DB.")
# # # #         except Exception as exc:
# # # #             logger.error(f"[{self.username}] DB Load Error: {exc}", exc_info=True)

# # # #     def _sync_trade_counts_robust(self) -> None:
# # # #         """ROBUST SYNC: Ensures Trade Limit is NEVER reset downwards."""
# # # #         try:
# # # #             today = datetime.now(IST).date()
# # # #             self.account.refresh_from_db()

# # # #             if getattr(self.account, "last_trade_date", None) != today:
# # # #                 logger.info(f"[{self.username}] New Day Detected ({today}). Resetting limits.")
# # # #                 self.account.last_trade_date = today
# # # #                 self.account.buy_trades_today = 0
# # # #                 self.account.sell_trades_today = 0
# # # #                 self.account.save(update_fields=["last_trade_date", "buy_trades_today", "sell_trades_today"])
                
# # # #                 redis_client.delete(self.traded_symbols_key) 
# # # #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:BUY", 0)
# # # #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:SELL", 0)
# # # #             else:
# # # #                 start_of_day = IST.localize(datetime.combine(today, dt_time.min))
                
# # # #                 db_buys = AlgoTrade.objects.filter(account=self.account, transaction_type="BUY", entry_time__gte=start_of_day).count()
# # # #                 db_sells = AlgoTrade.objects.filter(account=self.account, transaction_type="SELL", entry_time__gte=start_of_day).count()
                
# # # #                 key_buy = f"trade_count:{self.account.id}:{today.isoformat()}:BUY"
# # # #                 key_sell = f"trade_count:{self.account.id}:{today.isoformat()}:SELL"
                
# # # #                 redis_buys = int(redis_client.get(key_buy) or 0)
# # # #                 redis_sells = int(redis_client.get(key_sell) or 0)
                
# # # #                 final_buys = max(redis_buys, db_buys)
# # # #                 final_sells = max(redis_sells, db_sells)
                
# # # #                 redis_client.set(key_buy, final_buys)
# # # #                 redis_client.set(key_sell, final_sells)
                
# # # #                 logger.info(f"[{self.username}] Limits Synced. Used BUY={final_buys}, SELL={final_sells}.")

# # # #         except Exception as exc:
# # # #             logger.error(f"[{self.username}] Sync Failed: {exc}", exc_info=True)

# # # #     def _restore_monitoring_from_redis(self) -> None:
# # # #         """Restores monitoring state from Redis keys on restart."""
# # # #         with self.trade_lock: 
# # # #             try:
# # # #                 keys = redis_client.keys("algo:setup_valid:*")
# # # #                 engaged_symbols = self._get_redis_set(self.traded_symbols_key)
# # # #                 restored_count = 0

# # # #                 for key in keys:
# # # #                     try:
# # # #                         key_str = key.decode() if isinstance(key, bytes) else key
# # # #                         symbol = key_str.split(":")[-1]
                        
# # # #                         if symbol in engaged_symbols: continue 

# # # #                         data = self._get_redis_json(key)
# # # #                         if not data: continue
                        
# # # #                         ref_level = float(data.get('reference_level', 0.0))
# # # #                         c1_close = float(data.get('c1_close', ref_level))
# # # #                         sl_price = round(c1_close * 0.99, 2) 

# # # #                         if ref_level > 0:
# # # #                             self.monitored_trades[symbol] = VirtualTrade(symbol, ref_level, sl_price)
# # # #                             restored_count += 1
# # # #                     except: continue

# # # #                 logger.info(f"[{self.username}] Restored {restored_count} setups.")
# # # #             except Exception as e:
# # # #                 logger.error(f"[{self.username}] Restore Failed: {e}", exc_info=True)

# # # #     def daily_reset(self):
# # # #         today = datetime.now(IST).date()
# # # #         if redis_client.set(f"daily_reset:{self.account.id}:{today}", 1, nx=True, ex=86400):
# # # #             redis_client.delete(self.exiting_trades_key)

# # # #     def _get_redis_set(self, key: str) -> set:
# # # #         try:
# # # #             return {v.decode() if isinstance(v, bytes) else v for v in redis_client.smembers(key)}
# # # #         except: return set()

# # # #     def _get_redis_json(self, key: str, default=None) -> Any:
# # # #         try:
# # # #             r = redis_client.get(key)
# # # #             return json.loads(r) if r else default
# # # #         except: return default

# # # #     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.1))
# # # #     def check_and_increment_trade_count(self, trade_type: str) -> bool:
# # # #         today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# # # #         max_trades = self.account.max_buy_trades_per_day if trade_type == "BUY" else self.account.max_sell_trades_per_day
        
# # # #         lua = """
# # # #         local current = tonumber(redis.call('GET', KEYS[1]) or 0)
# # # #         local limit = tonumber(ARGV[1])
# # # #         if current < limit then
# # # #             redis.call('INCR', KEYS[1])
# # # #             redis.call('EXPIRE', KEYS[1], 86400)
# # # #             return 1
# # # #         else
# # # #             return 0
# # # #         end
# # # #         """
# # # #         try:
# # # #             result = redis_client.eval(lua, 1, today_key, max_trades)
# # # #             if not bool(result):
# # # #                 logger.warning(f"[{self.username}] LIMIT BLOCKED: {trade_type} Limit {max_trades} reached in Redis.")
# # # #             return bool(result)
# # # #         except Exception as e: 
# # # #             logger.error(f"[{self.username}] LIMIT CHECK ERROR: {e}", exc_info=True)
# # # #             return False

# # # #     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
# # # #     def _place_market_order(self, symbol: str, quantity: int, transaction_type: str = "BUY") -> Dict[str, Any]:
# # # #         logger.info(f"[{self.username}] Placing MARKET Order: {symbol} | Qty: {quantity} | Type: {transaction_type}")
# # # #         return self.kite.place_order(
# # # #             tradingsymbol=symbol, quantity=quantity, transaction_type=transaction_type,
# # # #             product=self.kite.PRODUCT_MIS, exchange=self.kite.EXCHANGE_NSE,
# # # #             order_type=self.kite.ORDER_TYPE_MARKET, variety=self.kite.VARIETY_REGULAR
# # # #         )

# # # #     def _get_batch_order_statuses(self, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
# # # #         if not all_pending_order_ids: return {}
# # # #         try:
# # # #             all_orders = self.kite.orders()
# # # #             status_map = {}
# # # #             for order in all_orders:
# # # #                 if order and order.get('order_id'):
# # # #                     status_map[str(order['order_id'])] = order
# # # #             return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
# # # #         except Exception as e:
# # # #             return {}

# # # #     def _get_quantity_from_capital(self, entry_price: float, initial_sl_price: float) -> int:
# # # #         return 1 

# # # #     # -------------------- LOGIC 1: INGESTION (HEAVY LOGGING) -----------------
# # # #     def _process_streamed_candle(self, candle_payload: Dict[str, Any]) -> None:
# # # #         """
# # # #         Ingests candles to update monitoring state.
# # # #         Determines if a 9:15 breakout is confirmed.
# # # #         """
# # # #         try:
# # # #             symbol = candle_payload.get("symbol")
# # # #             if not symbol: return

# # # #             with self.trade_lock:
# # # #                 # 1. Check Engagement (Already Trading?)
# # # #                 if symbol in self.open_trades or redis_client.sismember(self.traded_symbols_key, symbol):
# # # #                     if symbol in self.monitored_trades: del self.monitored_trades[symbol]
# # # #                     return

# # # #                 # 2. Update Monitoring (Waiting for confirmation)
# # # #                 if symbol in self.monitored_trades:
# # # #                     v_trade = self.monitored_trades[symbol]
                    
# # # #                     if v_trade.status == "WAITING_FOR_CANDLE_CLOSE":
# # # #                         close_price = float(candle_payload.get("close", 0.0))
                        
# # # #                         if close_price > v_trade.reference_level:
# # # #                             # GAP UP CHECK
# # # #                             open_price = float(candle_payload.get("open", 0.0))
# # # #                             if open_price >= v_trade.reference_level:
# # # #                                 logger.debug(f"[{self.username}] {symbol} Gap Up Rejected (Open {open_price} >= Ref {v_trade.reference_level}).")
# # # #                                 return
                            
# # # #                             # MONEY POWER CHECK
# # # #                             try: vol = int(candle_payload.get("volume", 0))
# # # #                             except: vol = 0
# # # #                             money_power = close_price * vol
                            
# # # #                             if money_power <= MONEY_POWER_THRESHOLD:
# # # #                                 logger.debug(f"[{self.username}] {symbol} Low Money Power: {money_power:,.0f}")
# # # #                                 return 

# # # #                             # CONFIRMED: Update trigger
# # # #                             candle_high = float(candle_payload.get("high", 0.0))
# # # #                             new_trigger = round(candle_high * (1.0 + ENTRY_OFFSET_PCT), 2)
                            
# # # #                             v_trade.high_water_mark = new_trigger
# # # #                             v_trade.status = "WAITING_FOR_ENTRY"
                            
# # # #                             logger.info(f"[{self.username}] >>> BREAKOUT CONFIRMED: {symbol} <<< Trigger: {new_trigger}")
# # # #                     return

# # # #                 # 3. Start Monitoring (Is this a valid 9:16 setup?)
# # # #                 # This key is set by websockets.py logic
# # # #                 setup_key = f"algo:setup_valid:{symbol}"
# # # #                 setup_data = self._get_redis_json(setup_key)
                
# # # #                 if not setup_data: return

# # # #                 ref_level = float(setup_data.get('reference_level', 0.0))
# # # #                 if ref_level <= 0: return

# # # #                 c1_close = float(setup_data.get('c1_close', ref_level))
# # # #                 sl_price = round(c1_close * 0.99, 2)

# # # #                 self.monitored_trades[symbol] = VirtualTrade(symbol, ref_level, sl_price)
# # # #                 logger.info(f"[{self.username}] STARTING MONITOR: {symbol}. Ref Level: {ref_level}")

# # # #         except Exception as exc:
# # # #             logger.error(f"[{self.username}] Process Candle Error: {exc}", exc_info=True)

# # # #     # -------------------- LOGIC 2: MONITORING -----------------
# # # #     def monitor_for_breakout_entry(self) -> None:
# # # #         if not self.monitored_trades: return

# # # #         live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
        
# # # #         # Check Global Limits
# # # #         try:
# # # #             count_buy = int(redis_client.get(f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:BUY") or 0)
# # # #             if count_buy >= self.account.max_buy_trades_per_day: return 
# # # #         except Exception: pass

# # # #         with self.trade_lock:
# # # #             symbols = list(self.monitored_trades.keys())

# # # #         for symbol in symbols:
# # # #             with self.trade_lock:
# # # #                 trade = self.monitored_trades.get(symbol)
# # # #                 if not trade: continue
# # # #                 if redis_client.sismember(self.traded_symbols_key, symbol):
# # # #                     del self.monitored_trades[symbol]
# # # #                     continue
            
# # # #             if trade.status != "WAITING_FOR_ENTRY": continue
            
# # # #             stock_data = live_ohlc.get(symbol)
# # # #             if not stock_data: continue
            
# # # #             ltp = float(stock_data.get("ltp", 0.0))

# # # #             if ltp > trade.high_water_mark:
# # # #                 logger.info(f"[{self.username}] !!! TRIGGER HIT !!! {symbol} @ {ltp} > {trade.high_water_mark}")
                
# # # #                 if not self.check_and_increment_trade_count("BUY"):
# # # #                     logger.warning(f"[{self.username}] ENTRY FAILED: Daily Limit Reached.")
# # # #                     with self.trade_lock: del self.monitored_trades[symbol]
# # # #                     continue 
                
# # # #                 # Mark as engaged
# # # #                 redis_client.sadd(self.traded_symbols_key, symbol)
# # # #                 with self.trade_lock:
# # # #                     if symbol in self.monitored_trades: del self.monitored_trades[symbol]

# # # #                 qty = self._get_quantity_from_capital(trade.high_water_mark, trade.low_water_mark)

# # # #                 db_trade = None
# # # #                 try:
# # # #                     with transaction.atomic():
# # # #                         db_trade = AlgoTrade.objects.create(
# # # #                             account=self.account,
# # # #                             symbol=symbol,
# # # #                             transaction_type="BUY",
# # # #                             quantity=qty,
# # # #                             entry_price=ltp,
# # # #                             status="INITIALIZING",
# # # #                             high_water_mark=trade.high_water_mark,
# # # #                             low_water_mark=trade.low_water_mark,
# # # #                             strategy="9:15_SETUP_BREAKOUT_CONFIRMED"
# # # #                         )
                    
# # # #                     try:
# # # #                         order = self._place_market_order(symbol, qty, "BUY")
# # # #                         db_trade.status = "PENDING_ENTRY"
# # # #                         db_trade.entry_order_id = order.get("order_id")
# # # #                         db_trade.save()
# # # #                         with self.trade_lock: self.open_trades[db_trade.id] = db_trade
# # # #                         logger.info(f"[{self.username}] ORDER PLACED: {symbol}")
# # # #                     except Exception as api_err:
# # # #                         logger.error(f"[{self.username}] API Order Failed: {api_err}")
# # # #                         db_trade.status = "FAILED_ENTRY"
# # # #                         db_trade.save()

# # # #                 except Exception as db_err:
# # # #                     logger.critical(f"[{self.username}] DB WRITE FAILED: {db_err}")

# # # #     # -------------------- Standard Management Functions --------------------
# # # #     def reconcile_trades(self) -> None:
# # # #         with self.trade_lock:
# # # #             pending_ids = [t.id for t in self.open_trades.values() if t.status in ["PENDING_ENTRY", "PENDING_EXIT"]]
        
# # # #         if not pending_ids: return
        
# # # #         trades = AlgoTrade.objects.filter(id__in=pending_ids)
# # # #         order_ids = [t.entry_order_id if t.status == "PENDING_ENTRY" else t.exit_order_id for t in trades if t.entry_order_id or t.exit_order_id]
        
# # # #         if not order_ids: return
        
# # # #         try: status_map = self._get_batch_order_statuses(order_ids)
# # # #         except: return

# # # #         for trade in trades:
# # # #             oid = trade.entry_order_id if trade.status == "PENDING_ENTRY" else trade.exit_order_id
# # # #             if not oid or oid not in status_map: continue
            
# # # #             order_data = status_map[oid]
# # # #             status = order_data.get('status')
            
# # # #             if trade.status == "PENDING_ENTRY":
# # # #                 if status == "COMPLETE":
# # # #                     trade.status = "OPEN"
# # # #                     trade.entry_price = order_data.get('average_price', trade.entry_price)
# # # #                     risk = trade.entry_price - trade.low_water_mark
# # # #                     trade.high_water_mark = trade.entry_price + (RISK_REWARD_RATIO * risk)
# # # #                     trade.save()
# # # #                     with self.trade_lock: self.open_trades[trade.id] = trade
# # # #                     logger.info(f"[{self.username}] Trade OPENED: {trade.symbol}")

# # # #             elif trade.status == "PENDING_EXIT":
# # # #                 if status == "COMPLETE":
# # # #                     trade.status = "CLOSED"
# # # #                     trade.exit_price = order_data.get('average_price')
# # # #                     trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
# # # #                     trade.save()
# # # #                     with self.trade_lock: self.open_trades.pop(trade.id, None)
# # # #                     redis_client.srem(self.exiting_trades_key, trade.id)
# # # #                     logger.info(f"[{self.username}] Trade CLOSED: {trade.symbol}")

# # # #     def monitor_trades(self) -> None:
# # # #         live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
# # # #         with self.trade_lock:
# # # #             active_trades = list(self.open_trades.values())

# # # #         for trade in active_trades:
# # # #             if trade.status != "OPEN": continue
# # # #             ltp = float(live_ohlc.get(trade.symbol, {}).get("ltp", 0.0))
# # # #             if ltp <= 0: continue

# # # #             # TSL / Target Logic
# # # #             risk = trade.entry_price - trade.low_water_mark
# # # #             tsl_trigger = trade.entry_price + (TSL_TRIGGER_RATIO * risk)
            
# # # #             is_armed = getattr(trade, 'index_high_water_mark', 0) == 1
# # # #             current_sl = getattr(trade, 'index_low_water_mark', trade.low_water_mark)

# # # #             if not is_armed and ltp >= tsl_trigger:
# # # #                 trade.index_high_water_mark = 1.0
# # # #                 trade.index_low_water_mark = trade.entry_price
# # # #                 trade.save()
# # # #                 with self.trade_lock: self.open_trades[trade.id] = trade
# # # #                 logger.info(f"[{self.username}] TSL Triggered {trade.symbol}")
# # # #                 current_sl = trade.entry_price

# # # #             if ltp >= trade.high_water_mark:
# # # #                 self._exit_trade(trade, "Target")
# # # #             elif ltp <= current_sl:
# # # #                 self._exit_trade(trade, "SL")

# # # #     def _exit_trade(self, trade, reason):
# # # #         lock = f"exit_{trade.id}"
# # # #         if not redis_client.set(lock, 1, nx=True, ex=60): return
# # # #         try:
# # # #             self.kite.place_order(tradingsymbol=trade.symbol, quantity=trade.quantity, transaction_type="SELL", 
# # # #                                   order_type="MARKET", product="MIS", exchange="NSE", variety="regular")
# # # #             trade.status = "PENDING_EXIT"
# # # #             trade.save()
# # # #             logger.info(f"[{self.username}] Exiting {trade.symbol}: {reason}")
# # # #         except:
# # # #             redis_client.delete(lock)

# # # #     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
# # # #         if not self.account.pnl_exit_enabled: return

# # # #         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
# # # #         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
# # # #         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
# # # #         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

# # # #         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100.0)
# # # #         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100.0)

# # # #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# # # #             reason = (f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})")
# # # #             logger.warning(f"[{self.username}] P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
# # # #             redis_client.sadd(self.limit_reached_key, "TOTAL")
# # # #             for t in list(self.open_trades.values()):
# # # #                 try: self.exit_trade(t, reason)
# # # #                 except Exception as exc: logger.error(f"[{self.username}] Failed to force exit {t.symbol}: {exc}")

# # # #     # ------------------- STREAM LISTENER (FIXED - Consumer Groups) -------------------
# # # #     def _process_stream_messages(self, stream_data: List[tuple]) -> None:
# # # #         """Process batch of messages from Consumer Group."""
# # # #         ack_ids = []
# # # #         for stream_key, messages in stream_data:
# # # #             key_str = stream_key.decode() if isinstance(stream_key, bytes) else stream_key
# # # #             if key_str != CANDLE_STREAM_KEY: continue
            
# # # #             for message_id, candle_fields in messages:
# # # #                 try:
# # # #                     raw_data = candle_fields.get(b'data') or candle_fields.get('data')
# # # #                     if raw_data:
# # # #                         if isinstance(raw_data, bytes): raw_data = raw_data.decode("utf-8")
# # # #                         self._process_streamed_candle(json.loads(raw_data))
# # # #                     ack_ids.append(message_id)
# # # #                 except Exception as e:
# # # #                     logger.error(f"[{self.username}] Stream Message Error: {e}")

# # # #         if ack_ids:
# # # #             try: redis_client.xack(CANDLE_STREAM_KEY, self.group_name, *ack_ids)
# # # #             except: pass

# # # #     def _subscribe_candles_stream(self) -> None:
# # # #         """
# # # #         NEW: Consumes from Redis Stream via Consumer Group.
# # # #         Prevents replay of history and ensures we only get NEW or PENDING candles.
# # # #         """
# # # #         logger.info(f"[{self.username}] Stream Listener Started (Group: {self.group_name})")
        
# # # #         # 1. Process Pending Messages (Crash Recovery)
# # # #         try:
# # # #             pending = redis_client.xreadgroup(self.group_name, self.consumer_name, {CANDLE_STREAM_KEY: '0'}, count=50, block=None)
# # # #             if pending:
# # # #                 logger.info(f"[{self.username}] Processing {len(pending[0][1])} pending messages from previous session.")
# # # #                 self._process_stream_messages(pending)
# # # #         except Exception: pass

# # # #         # 2. Main Loop (New Messages)
# # # #         while self.is_running:
# # # #             try:
# # # #                 # Block for 1s waiting for NEW messages ('>')
# # # #                 messages = redis_client.xreadgroup(
# # # #                     self.group_name, 
# # # #                     self.consumer_name, 
# # # #                     {CANDLE_STREAM_KEY: '>'}, 
# # # #                     count=50, 
# # # #                     block=1000
# # # #                 )
# # # #                 if messages:
# # # #                     self._process_stream_messages(messages)
# # # #             except redis.exceptions.ConnectionError:
# # # #                 time.sleep(1)
# # # #             except Exception as e:
# # # #                 logger.error(f"[{self.username}] Stream Read Error: {e}")
# # # #                 time.sleep(1)

# # # #     def run(self) -> None:
# # # #         logger.info(f"[{self.username}] ALGO STARTED.")
# # # #         threading.Thread(target=self._subscribe_candles_stream, daemon=True).start()
        
# # # #         while self.is_running:
# # # #             self.daily_reset()
# # # #             self.monitor_for_breakout_entry()
# # # #             self.monitor_trades()
            
# # # #             if time.time() - self.last_reconcile_time > 3:
# # # #                 self.reconcile_trades()
# # # #                 self.last_reconcile_time = time.time()
            
# # # #             if time.time() - self.last_settings_refresh_time > 60:
# # # #                 self._sync_trade_counts_robust()
# # # #                 self.last_settings_refresh_time = time.time()

# # # #             time.sleep(0.05)

# # # # # --------------------------- Management Command ---------------------------
# # # # class Command(BaseCommand):
# # # #     help = "Starts the Multi-Tenant, Multi-Strategy Algotrading Engine"

# # # #     def handle(self, *args, **options):
# # # #         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))
        
# # # #         # Ensure instrument cache
# # # #         if not redis_client or not redis_client.exists("nfo_instrument_cache"):
# # # #             self.stdout.write(self.style.WARNING("NFO cache missing. Attempting to build..."))
# # # #             try:
# # # #                 from trading.websockets import cache_instruments_for_day
# # # #                 cache_instruments_for_day()
# # # #             except Exception as e: 
# # # #                 logger.error(f"Startup Cache Error: {e}")

# # # #         # Signal Handlers
# # # #         def signal_handler(sig, frame):
# # # #             self.stdout.write(self.style.WARNING("Shutdown signal received..."))
# # # #             shutdown_event.set()

# # # #         signal.signal(signal.SIGINT, signal_handler)
# # # #         signal.signal(signal.SIGTERM, signal_handler)

# # # #         max_workers = getattr(settings, "CLIENT_POOL_MAX_WORKERS", 100)
# # # #         client_check_interval = getattr(settings, "CLIENT_CHECK_INTERVAL", 60)

# # # #         with ThreadPoolExecutor(max_workers=max_workers) as executor:
# # # #             while not shutdown_event.is_set():
# # # #                 self.stdout.write("Checking for active algo clients...")
# # # #                 try:
# # # #                     # -------------------- 1. CASH (LEGACY 9:15) --------------------
# # # #                     with master_lock:
# # # #                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# # # #                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
# # # #                         active_account_ids = {acc.id for acc in active_accounts}

# # # #                         # Stop inactive
# # # #                         for account_id, client_data in list(running_client_threads.items()):
# # # #                             if account_id not in active_account_ids or not client_data["instance"].is_running:
# # # #                                 client_data["instance"].is_running = False
# # # #                                 del running_client_threads[account_id]

# # # #                         # Start new
# # # #                         for account in active_accounts:
# # # #                             if account.id not in running_client_threads:
# # # #                                 try:
# # # #                                     client_instance = TradingClient(account)
# # # #                                     if client_instance.is_running:
# # # #                                         future = executor.submit(client_instance.run)
# # # #                                         running_client_threads[account.id] = {"future": future, "instance": client_instance}
# # # #                                         self.stdout.write(f"Started Cash Strategy for {account.user.username}")
# # # #                                 except Exception as exc:
# # # #                                     logger.error(f"Failed init CASH {account.id}: {exc}")

# # # #                     # -------------------- 2. CASH BREAKOUT (LONG) --------------------
# # # #                     if CashBreakoutClient:
# # # #                         with master_breakout_cash_lock:
# # # #                             potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
# # # #                             active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
# # # #                             active_cb_ids = {acc.id for acc in active_cb_accounts}

# # # #                             for account_id, client_data in list(running_breakout_cash_threads.items()):
# # # #                                 if account_id not in active_cb_ids or not client_data["instance"].running:
# # # #                                     client_data["instance"].running = False
# # # #                                     del running_breakout_cash_threads[account_id]

# # # #                             for account in active_cb_accounts:
# # # #                                 if account.id not in running_breakout_cash_threads:
# # # #                                     try:
# # # #                                         client_instance = CashBreakoutClient(account)
# # # #                                         if getattr(client_instance, "running", False):
# # # #                                             future = executor.submit(client_instance.run)
# # # #                                             running_breakout_cash_threads[account.id] = {"future": future, "instance": client_instance}
# # # #                                             self.stdout.write(f"Started Cash Breakout for {account.user.username}")
# # # #                                     except Exception as exc: logger.error(f"Failed init CB {account.id}: {exc}")

# # # #                     # -------------------- 3. CASH BREAKDOWN (SHORT) --------------------
# # # #                     if CashBreakdownClient:
# # # #                         with master_breakdown_cash_lock:
# # # #                             potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
# # # #                             active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
# # # #                             active_cbd_ids = {acc.id for acc in active_cbd_accounts}

# # # #                             for account_id, client_data in list(running_breakdown_cash_threads.items()):
# # # #                                 if account_id not in active_cbd_ids or not client_data["instance"].running:
# # # #                                     client_data["instance"].running = False
# # # #                                     del running_breakdown_cash_threads[account_id]

# # # #                             for account in active_cbd_accounts:
# # # #                                 if account.id not in running_breakdown_cash_threads:
# # # #                                     try:
# # # #                                         client_instance = CashBreakdownClient(account)
# # # #                                         if getattr(client_instance, "running", False):
# # # #                                             future = executor.submit(client_instance.run)
# # # #                                             running_breakdown_cash_threads[account.id] = {"future": future, "instance": client_instance}
# # # #                                             self.stdout.write(f"Started Cash Breakdown for {account.user.username}")
# # # #                                     except Exception as exc: logger.error(f"Failed init CBD {account.id}: {exc}")

# # # #                     # -------------------- 4. RETEST --------------------
# # # #                     if RetestBreakoutClient:
# # # #                         with master_retest_lock:
# # # #                             potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
# # # #                             active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
# # # #                             active_retest_ids = {acc.id for acc in active_retest_accounts}

# # # #                             for account_id, client_data in list(running_retest_client_threads.items()):
# # # #                                 if account_id not in active_retest_ids or not client_data["instance"].is_running:
# # # #                                     client_data["instance"].is_running = False
# # # #                                     del running_retest_client_threads[account_id]

# # # #                             for account in active_retest_accounts:
# # # #                                 if account.id not in running_retest_client_threads:
# # # #                                     try:
# # # #                                         client_instance = RetestBreakoutClient(account)
# # # #                                         if client_instance.is_running:
# # # #                                             future = executor.submit(client_instance.run)
# # # #                                             running_retest_client_threads[account.id] = {"future": future, "instance": client_instance}
# # # #                                             self.stdout.write(f"Started Retest for {account.user.username}")
# # # #                                     except Exception as exc: logger.error(f"Failed init Retest {account.id}: {exc}")

# # # #                     # -------------------- 5. OPTIONS --------------------
# # # #                     if OptionsTradingClient:
# # # #                         with master_option_lock:
# # # #                             potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
# # # #                             active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
# # # #                             active_option_ids = {acc.id for acc in active_option_accounts}

# # # #                             for account_id, client_data in list(running_option_client_threads.items()):
# # # #                                 if account_id not in active_option_ids or not client_data["instance"].is_running:
# # # #                                     client_data["instance"].is_running = False
# # # #                                     del running_option_client_threads[account_id]

# # # #                             for account in active_option_accounts:
# # # #                                 if account.id not in running_option_client_threads:
# # # #                                     try:
# # # #                                         client_instance = OptionsTradingClient(account)
# # # #                                         if client_instance.is_running:
# # # #                                             future = executor.submit(client_instance.run)
# # # #                                             running_option_client_threads[account.id] = {"future": future, "instance": client_instance}
# # # #                                             self.stdout.write(f"Started Options for {account.user.username}")
# # # #                                     except Exception as exc: logger.error(f"Failed init Options {account.id}: {exc}")

# # # #                 except Exception as exc:
# # # #                     logger.error("ALGO: Error in main client management loop: %s", exc, exc_info=True)

# # # #                 shutdown_event.wait(timeout=client_check_interval)

# # # #             # --- Global Shutdown ---
# # # #             self.stdout.write(self.style.SUCCESS("Shutting down all clients..."))
            
# # # #             for c in running_client_threads.values(): c["instance"].is_running = False
# # # #             for c in running_breakout_cash_threads.values(): c["instance"].running = False
# # # #             for c in running_breakdown_cash_threads.values(): c["instance"].running = False
# # # #             for c in running_retest_client_threads.values(): c["instance"].is_running = False
# # # #             for c in running_option_client_threads.values(): c["instance"].is_running = False
            
# # # #             self.stdout.write(self.style.SUCCESS("Engine Stopped."))

# # # """
# # # RACE-CONDITION PROOF TRADING ENGINE (FINAL INTEGRATED VERSION)
# # # FILENAME: run_algotrading.py

# # # Strategy: 9:15 Breakout with Candle Confirmation.
# # # Architecture: Memory-First Monitoring + Redis Limit Authority.
# # # Stream Logic: Updated to use Consumer Groups (No historical replay).
# # # FIX APPLIED: Hybrid Order Management (WebSocket + Tag/Recover + Polling).
# # # """

# # # import json
# # # import logging
# # # import threading
# # # import time
# # # import redis
# # # import math
# # # import pytz
# # # import signal
# # # from datetime import datetime, date, time as dt_time, timedelta
# # # from concurrent.futures import ThreadPoolExecutor
# # # from typing import Any, Dict, Optional, List, Union

# # # from django.core.management.base import BaseCommand
# # # from django.db import transaction, close_old_connections
# # # from django.utils import timezone
# # # from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, retry_if_not_exception_type
# # # from kiteconnect import KiteTicker
# # # from kiteconnect.exceptions import TokenException, GeneralException, OrderException

# # # from trading.models import Account, AlgoTrade
# # # from trading.utils import get_redis_connection, get_kite
# # # from django.conf import settings

# # # # --- STRATEGY IMPORTS ---
# # # try:
# # #     from trading.option_trading_engine import OptionsTradingClient
# # # except ImportError:
# # #     OptionsTradingClient = None

# # # try:
# # #     from trading.retest_breakout_engine import RetestBreakoutClient
# # # except ImportError:
# # #     RetestBreakoutClient = None

# # # try:
# # #     from trading.cash_breakout_engine import CashBreakoutClient
# # # except ImportError:
# # #     CashBreakoutClient = None

# # # try:
# # #     from trading.cash_breakdown_engine import CashBreakdownClient
# # # except ImportError:
# # #     CashBreakdownClient = None

# # # # Configure Logger
# # # logger = logging.getLogger(__name__)

# # # IST = pytz.timezone("Asia/Kolkata")
# # # redis_client = get_redis_connection()

# # # # --- Global Thread Management ---
# # # running_client_threads: Dict[int, Dict[str, Any]] = {}
# # # master_lock = threading.Lock()

# # # # Sub-strategy tracking maps
# # # running_option_client_threads = {}
# # # master_option_lock = threading.Lock()

# # # running_retest_client_threads = {}
# # # master_retest_lock = threading.Lock()

# # # running_breakout_cash_threads = {}
# # # master_breakout_cash_lock = threading.Lock()

# # # running_breakdown_cash_threads = {}
# # # master_breakdown_cash_lock = threading.Lock()

# # # shutdown_event = threading.Event()

# # # # --- Strategy Constants ---
# # # CANDLE_STREAM_KEY = "candle_1m"
# # # RISK_REWARD_RATIO = 2.5
# # # TSL_TRIGGER_RATIO = 1.4
# # # SL_BUFFER_PCT = 0.0005
# # # ENTRY_OFFSET_PCT = 0.0001
# # # RECONCILIATION_INTERVAL_SECONDS = 1
# # # MONEY_POWER_THRESHOLD = 20000000 # 2 Crore

# # # # --- Helper Class for In-Memory Monitoring ---
# # # class VirtualTrade:
# # #     """
# # #     Lightweight object to hold monitoring state in RAM.
# # #     """
# # #     def __init__(self, symbol: str, reference_level: float, sl_price: float):
# # #         self.symbol = symbol
# # #         self.reference_level = reference_level 
# # #         self.status = "WAITING_FOR_CANDLE_CLOSE" 
# # #         self.high_water_mark = 0.0 
# # #         self.low_water_mark = sl_price       
# # #         self.created_at = time.time()

# # #     def __repr__(self):
# # #         return f"<{self.symbol} | {self.status} | Ref: {self.reference_level} | Trigger: {self.high_water_mark}>"

# # # # -------------------------- TradingClient (9:15 Strategy) ---------------------------------
# # # class TradingClient:
# # #     """
# # #     Handles the 9:15 Setup Strategy using In-Memory Monitoring and Strict Limits.
# # #     Uses Redis Consumer Groups to ensure only NEW candles are processed.
# # #     """
# # #     def __init__(self, account: Account):
# # #         self.account = account
# # #         self.username = account.user.username
# # #         logger.info(f"[{self.username}] Initializing TradingClient (9:15 Strategy)...")
        
# # #         try:
# # #             kite_obj = get_kite(account)
# # #             self.kite = kite_obj
# # #             # We need raw tokens for WebSocket
# # #             self.api_key = kite_obj.api_key 
# # #             self.access_token = kite_obj.access_token
# # #             logger.debug(f"[{self.username}] KiteConnect session established.")
# # #         except Exception as e:
# # #             logger.error(f"[{self.username}] Failed to establish Kite session: {e}")
# # #             self.is_running = False
# # #             return

# # #         self.is_running = True
        
# # #         # --- THREAD SAFETY LOCK ---
# # #         self.trade_lock = threading.Lock()

# # #         # --- 1. SETUP WEBSOCKET FOR ORDERS (HYBRID FIX) ---
# # #         self.kws = KiteTicker(self.api_key, self.access_token)
# # #         self.kws.on_connect = self._on_ws_connect
# # #         self.kws.on_order_update = self._on_order_update
# # #         self.kws.on_error = self._on_ws_error
# # #         self.kws.on_close = self._on_ws_close

# # #         # --- MEMORY STORES ---
# # #         self.open_trades: Dict[int, AlgoTrade] = {} 
# # #         self.monitored_trades: Dict[str, VirtualTrade] = {} 

# # #         # Redis Keys
# # #         today = datetime.now(IST).date()
# # #         self.exiting_trades_key = f"exiting_trades:{self.account.id}"
# # #         self.traded_symbols_key = f"traded_symbols:{self.account.id}:{today}" 
# # #         self.daily_pnl_key = f"daily_pnl:{self.account.id}:{today.isoformat()}"
        
# # #         # --- REDIS STREAM CONFIGURATION (CONSUMER GROUP) ---
# # #         self.group_name = f"ALGO_GROUP:{self.account.id}"
# # #         self.consumer_name = f"ALGO_WORKER:{threading.get_ident()}"
        
# # #         if redis_client:
# # #             try:
# # #                 # mkstream=True ensures the stream exists. id='0' allows reading history if needed (but we filter below)
# # #                 redis_client.xgroup_create(CANDLE_STREAM_KEY, self.group_name, id='0', mkstream=True)
# # #                 logger.info(f"[{self.username}] Redis Consumer Group '{self.group_name}' initialized.")
# # #             except redis.exceptions.ResponseError as e:
# # #                 if 'BUSYGROUP' not in str(e):
# # #                     logger.error(f"[{self.username}] Group Create Error: {e}")
# # #         else:
# # #             logger.error(f"[{self.username}] CRITICAL: Redis client unavailable.")
# # #             self.is_running = False
# # #             return

# # #         self.last_settings_refresh_time = time.time()
# # #         self.last_reconcile_time = time.time()

# # #         # 1. Load Data
# # #         self._load_trades_from_db()
# # #         self._restore_monitoring_from_redis()
        
# # #         # 2. Sync Counters
# # #         self._sync_trade_counts_robust()
# # #         logger.info(f"[{self.username}] Client Initialization Complete.")

# # #     # -------------------------------------------------------------------------
# # #     # WEBSOCKET HANDLERS (PRIMARY UPDATE MECHANISM)
# # #     # -------------------------------------------------------------------------
# # #     def _on_ws_connect(self, ws, response):
# # #         logger.info(f"[{self.username}] WS Connected. Listening for Orders.")

# # #     def _on_ws_error(self, ws, code, reason):
# # #         logger.error(f"[{self.username}] WS Error: {code} - {reason}")

# # #     def _on_ws_close(self, ws, code, reason):
# # #         logger.warning(f"[{self.username}] WS Closed. Library may auto-reconnect.")

# # #     def _on_order_update(self, ws, data):
# # #         """
# # #         Instant update from Zerodha via WebSocket.
# # #         """
# # #         # Close old connections to safely use DB in this thread
# # #         close_old_connections()
        
# # #         order_id = data.get('order_id')
# # #         status = data.get('status')
# # #         avg_price = float(data.get('average_price', 0.0))
        
# # #         # Look for the trade in memory
# # #         trade_to_update = None
# # #         update_type = None

# # #         with self.trade_lock:
# # #             for t in self.open_trades.values():
# # #                 if t.entry_order_id == order_id:
# # #                     trade_to_update = t
# # #                     update_type = "ENTRY"
# # #                     break
# # #                 elif t.exit_order_id == order_id:
# # #                     trade_to_update = t
# # #                     update_type = "EXIT"
# # #                     break
        
# # #         if not trade_to_update: return 

# # #         try:
# # #             if update_type == "ENTRY":
# # #                 if status == "COMPLETE":
# # #                     if trade_to_update.status != "OPEN":
# # #                         trade_to_update.status = "OPEN"
# # #                         trade_to_update.entry_price = avg_price
# # #                         # Recalc Risk/Reward
# # #                         risk = trade_to_update.entry_price - trade_to_update.low_water_mark
# # #                         trade_to_update.high_water_mark = trade_to_update.entry_price + (RISK_REWARD_RATIO * risk)
# # #                         trade_to_update.save()
# # #                         with self.trade_lock: self.open_trades[trade_to_update.id] = trade_to_update
# # #                         logger.info(f"[{self.username}] WS CONFIRMED ENTRY: {trade_to_update.symbol} @ {avg_price}")
                
# # #                 elif status in ["CANCELLED", "REJECTED"]:
# # #                     trade_to_update.status = "ENTRY_REJECTED"
# # #                     trade_to_update.save()
# # #                     with self.trade_lock: self.open_trades.pop(trade_to_update.id, None)

# # #             elif update_type == "EXIT":
# # #                 if status == "COMPLETE":
# # #                     trade_to_update.status = "CLOSED"
# # #                     trade_to_update.exit_price = avg_price
# # #                     trade_to_update.pnl = (trade_to_update.exit_price - trade_to_update.entry_price) * trade_to_update.quantity
# # #                     trade_to_update.save()
# # #                     with self.trade_lock: self.open_trades.pop(trade_to_update.id, None)
# # #                     redis_client.srem(self.exiting_trades_key, trade_to_update.id)
# # #                     logger.info(f"[{self.username}] WS CONFIRMED EXIT: {trade_to_update.symbol} PnL: {trade_to_update.pnl}")

# # #         except Exception as e:
# # #             logger.error(f"[{self.username}] WS Processing Error: {e}", exc_info=True)

# # #     # -------------------------------------------------------------------------
# # #     # REST OF THE CLASS METHODS
# # #     # -------------------------------------------------------------------------

# # #     def _load_trades_from_db(self) -> None:
# # #         """Loads active trades to prevent duplicate entries."""
# # #         try:
# # #             qs_active = AlgoTrade.objects.filter(
# # #                 account=self.account, 
# # #                 status__in=["INITIALIZING", "OPEN", "PENDING_ENTRY", "PENDING_EXIT"]
# # #             )
# # #             for t in qs_active:
# # #                 self.open_trades[t.id] = t
# # #                 redis_client.sadd(self.traded_symbols_key, t.symbol)
            
# # #             logger.info(f"[{self.username}] Loaded {qs_active.count()} active trades from DB.")
# # #         except Exception as exc:
# # #             logger.error(f"[{self.username}] DB Load Error: {exc}", exc_info=True)

# # #     def _sync_trade_counts_robust(self) -> None:
# # #         """ROBUST SYNC: Ensures Trade Limit is NEVER reset downwards."""
# # #         try:
# # #             today = datetime.now(IST).date()
# # #             self.account.refresh_from_db()

# # #             if getattr(self.account, "last_trade_date", None) != today:
# # #                 logger.info(f"[{self.username}] New Day Detected ({today}). Resetting limits.")
# # #                 self.account.last_trade_date = today
# # #                 self.account.buy_trades_today = 0
# # #                 self.account.sell_trades_today = 0
# # #                 self.account.save(update_fields=["last_trade_date", "buy_trades_today", "sell_trades_today"])
                
# # #                 redis_client.delete(self.traded_symbols_key) 
# # #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:BUY", 0)
# # #                 redis_client.set(f"trade_count:{self.account.id}:{today.isoformat()}:SELL", 0)
# # #             else:
# # #                 start_of_day = IST.localize(datetime.combine(today, dt_time.min))
                
# # #                 db_buys = AlgoTrade.objects.filter(account=self.account, transaction_type="BUY", entry_time__gte=start_of_day).count()
# # #                 db_sells = AlgoTrade.objects.filter(account=self.account, transaction_type="SELL", entry_time__gte=start_of_day).count()
                
# # #                 key_buy = f"trade_count:{self.account.id}:{today.isoformat()}:BUY"
# # #                 key_sell = f"trade_count:{self.account.id}:{today.isoformat()}:SELL"
                
# # #                 redis_buys = int(redis_client.get(key_buy) or 0)
# # #                 redis_sells = int(redis_client.get(key_sell) or 0)
                
# # #                 final_buys = max(redis_buys, db_buys)
# # #                 final_sells = max(redis_sells, db_sells)
                
# # #                 redis_client.set(key_buy, final_buys)
# # #                 redis_client.set(key_sell, final_sells)
                
# # #                 logger.info(f"[{self.username}] Limits Synced. Used BUY={final_buys}, SELL={final_sells}.")

# # #         except Exception as exc:
# # #             logger.error(f"[{self.username}] Sync Failed: {exc}", exc_info=True)

# # #     def _restore_monitoring_from_redis(self) -> None:
# # #         """Restores monitoring state from Redis keys on restart."""
# # #         with self.trade_lock: 
# # #             try:
# # #                 keys = redis_client.keys("algo:setup_valid:*")
# # #                 engaged_symbols = self._get_redis_set(self.traded_symbols_key)
# # #                 restored_count = 0

# # #                 for key in keys:
# # #                     try:
# # #                         key_str = key.decode() if isinstance(key, bytes) else key
# # #                         symbol = key_str.split(":")[-1]
                        
# # #                         if symbol in engaged_symbols: continue 

# # #                         data = self._get_redis_json(key)
# # #                         if not data: continue
                        
# # #                         ref_level = float(data.get('reference_level', 0.0))
# # #                         c1_close = float(data.get('c1_close', ref_level))
# # #                         sl_price = round(c1_close * 0.99, 2) 

# # #                         if ref_level > 0:
# # #                             self.monitored_trades[symbol] = VirtualTrade(symbol, ref_level, sl_price)
# # #                             restored_count += 1
# # #                     except: continue

# # #                 logger.info(f"[{self.username}] Restored {restored_count} setups.")
# # #             except Exception as e:
# # #                 logger.error(f"[{self.username}] Restore Failed: {e}", exc_info=True)

# # #     def daily_reset(self):
# # #         today = datetime.now(IST).date()
# # #         if redis_client.set(f"daily_reset:{self.account.id}:{today}", 1, nx=True, ex=86400):
# # #             redis_client.delete(self.exiting_trades_key)

# # #     def _get_redis_set(self, key: str) -> set:
# # #         try:
# # #             return {v.decode() if isinstance(v, bytes) else v for v in redis_client.smembers(key)}
# # #         except: return set()

# # #     def _get_redis_json(self, key: str, default=None) -> Any:
# # #         try:
# # #             r = redis_client.get(key)
# # #             return json.loads(r) if r else default
# # #         except: return default

# # #     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.1))
# # #     def check_and_increment_trade_count(self, trade_type: str) -> bool:
# # #         today_key = f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:{trade_type}"
# # #         max_trades = self.account.max_buy_trades_per_day if trade_type == "BUY" else self.account.max_sell_trades_per_day
        
# # #         lua = """
# # #         local current = tonumber(redis.call('GET', KEYS[1]) or 0)
# # #         local limit = tonumber(ARGV[1])
# # #         if current < limit then
# # #             redis.call('INCR', KEYS[1])
# # #             redis.call('EXPIRE', KEYS[1], 86400)
# # #             return 1
# # #         else
# # #             return 0
# # #         end
# # #         """
# # #         try:
# # #             result = redis_client.eval(lua, 1, today_key, max_trades)
# # #             if not bool(result):
# # #                 logger.warning(f"[{self.username}] LIMIT BLOCKED: {trade_type} Limit {max_trades} reached in Redis.")
# # #             return bool(result)
# # #         except Exception as e: 
# # #             logger.error(f"[{self.username}] LIMIT CHECK ERROR: {e}", exc_info=True)
# # #             return False

# # #     # -------------------------------------------------------------------------------------
# # #     # ROBUST PLACEMENT: TAGGING AND RECOVERY
# # #     # -------------------------------------------------------------------------------------
# # #     @retry(stop=stop_after_attempt(3), wait=wait_fixed(0.05), retry=retry_if_not_exception_type((TokenException, GeneralException, OrderException)))
# # #     def _place_market_order(self, symbol: str, quantity: int, transaction_type: str, tag: str = None) -> Dict[str, Any]:
# # #         """
# # #         Added 'tag' parameter to help recover lost orders.
# # #         """
# # #         logger.info(f"[{self.username}] Placing MARKET Order: {symbol} | Qty: {quantity} | Tag: {tag}")
# # #         return self.kite.place_order(
# # #             tradingsymbol=symbol, quantity=quantity, transaction_type=transaction_type,
# # #             product=self.kite.PRODUCT_MIS, exchange=self.kite.EXCHANGE_NSE,
# # #             order_type=self.kite.ORDER_TYPE_MARKET, variety=self.kite.VARIETY_REGULAR,
# # #             tag=tag # CRITICAL: Allows identifying this specific order later
# # #         )

# # #     def _recover_lost_order(self, tag: str) -> Optional[Dict[str, Any]]:
# # #         """
# # #         Scans the order book for an order with a specific tag.
# # #         Used when place_order throws an error but the order might have gone through.
# # #         """
# # #         try:
# # #             logger.warning(f"[{self.username}] Attempting to recover order with TAG: {tag}")
# # #             orders = self.kite.orders()
# # #             for order in orders:
# # #                 if order.get('tag') == tag:
# # #                     logger.info(f"[{self.username}] RECOVERY SUCCESSFUL! Found order {order.get('order_id')} for tag {tag}")
# # #                     return order
# # #         except Exception as e:
# # #             logger.error(f"[{self.username}] Failed to scan orderbook for recovery: {e}")
# # #         return None

# # #     def _get_batch_order_statuses(self, all_pending_order_ids: List[str]) -> Dict[str, Dict[str, Any]]:
# # #         if not all_pending_order_ids: return {}
# # #         try:
# # #             all_orders = self.kite.orders()
# # #             status_map = {}
# # #             for order in all_orders:
# # #                 if order and order.get('order_id'):
# # #                     status_map[str(order['order_id'])] = order
# # #             return {oid: status_map.get(oid) for oid in all_pending_order_ids if oid and status_map.get(oid)}
# # #         except Exception as e:
# # #             return {}

# # #     def _get_quantity_from_capital(self, entry_price: float, initial_sl_price: float) -> int:
# # #         return 1 

# # #     # -------------------- LOGIC 1: INGESTION (HEAVY LOGGING) -----------------
# # #     def _process_streamed_candle(self, candle_payload: Dict[str, Any]) -> None:
# # #         """
# # #         Ingests candles to update monitoring state.
# # #         Determines if a 9:15 breakout is confirmed.
# # #         """
# # #         try:
# # #             symbol = candle_payload.get("symbol")
# # #             if not symbol: return

# # #             with self.trade_lock:
# # #                 # 1. Check Engagement (Already Trading?)
# # #                 if symbol in self.open_trades or redis_client.sismember(self.traded_symbols_key, symbol):
# # #                     if symbol in self.monitored_trades: del self.monitored_trades[symbol]
# # #                     return

# # #                 # 2. Update Monitoring (Waiting for confirmation)
# # #                 if symbol in self.monitored_trades:
# # #                     v_trade = self.monitored_trades[symbol]
                    
# # #                     if v_trade.status == "WAITING_FOR_CANDLE_CLOSE":
# # #                         close_price = float(candle_payload.get("close", 0.0))
                        
# # #                         if close_price > v_trade.reference_level:
# # #                             # GAP UP CHECK
# # #                             open_price = float(candle_payload.get("open", 0.0))
# # #                             if open_price >= v_trade.reference_level:
# # #                                 logger.debug(f"[{self.username}] {symbol} Gap Up Rejected (Open {open_price} >= Ref {v_trade.reference_level}).")
# # #                                 return
                            
# # #                             # MONEY POWER CHECK
# # #                             try: vol = int(candle_payload.get("volume", 0))
# # #                             except: vol = 0
# # #                             money_power = close_price * vol
                            
# # #                             if money_power <= MONEY_POWER_THRESHOLD:
# # #                                 logger.debug(f"[{self.username}] {symbol} Low Money Power: {money_power:,.0f}")
# # #                                 return 

# # #                             # CONFIRMED: Update trigger
# # #                             candle_high = float(candle_payload.get("high", 0.0))
# # #                             new_trigger = round(candle_high * (1.0 + ENTRY_OFFSET_PCT), 2)
                            
# # #                             v_trade.high_water_mark = new_trigger
# # #                             v_trade.status = "WAITING_FOR_ENTRY"
                            
# # #                             logger.info(f"[{self.username}] >>> BREAKOUT CONFIRMED: {symbol} <<< Trigger: {new_trigger}")
# # #                     return

# # #                 # 3. Start Monitoring (Is this a valid 9:16 setup?)
# # #                 # This key is set by websockets.py logic
# # #                 setup_key = f"algo:setup_valid:{symbol}"
# # #                 setup_data = self._get_redis_json(setup_key)
                
# # #                 if not setup_data: return

# # #                 ref_level = float(setup_data.get('reference_level', 0.0))
# # #                 if ref_level <= 0: return

# # #                 c1_close = float(setup_data.get('c1_close', ref_level))
# # #                 sl_price = round(c1_close * 0.99, 2)

# # #                 self.monitored_trades[symbol] = VirtualTrade(symbol, ref_level, sl_price)
# # #                 logger.info(f"[{self.username}] STARTING MONITOR: {symbol}. Ref Level: {ref_level}")

# # #         except Exception as exc:
# # #             logger.error(f"[{self.username}] Process Candle Error: {exc}", exc_info=True)

# # #     # -------------------- LOGIC 2: MONITORING -----------------
# # #     def monitor_for_breakout_entry(self) -> None:
# # #         if not self.monitored_trades: return

# # #         live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
        
# # #         # Check Global Limits
# # #         try:
# # #             count_buy = int(redis_client.get(f"trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:BUY") or 0)
# # #             if count_buy >= self.account.max_buy_trades_per_day: return 
# # #         except Exception: pass

# # #         with self.trade_lock:
# # #             symbols = list(self.monitored_trades.keys())

# # #         for symbol in symbols:
# # #             with self.trade_lock:
# # #                 trade = self.monitored_trades.get(symbol)
# # #                 if not trade: continue
# # #                 if redis_client.sismember(self.traded_symbols_key, symbol):
# # #                     del self.monitored_trades[symbol]
# # #                     continue
            
# # #             if trade.status != "WAITING_FOR_ENTRY": continue
            
# # #             stock_data = live_ohlc.get(symbol)
# # #             if not stock_data: continue
            
# # #             ltp = float(stock_data.get("ltp", 0.0))

# # #             if ltp > trade.high_water_mark:
# # #                 logger.info(f"[{self.username}] !!! TRIGGER HIT !!! {symbol} @ {ltp} > {trade.high_water_mark}")
                
# # #                 if not self.check_and_increment_trade_count("BUY"):
# # #                     logger.warning(f"[{self.username}] ENTRY FAILED: Daily Limit Reached.")
# # #                     with self.trade_lock: del self.monitored_trades[symbol]
# # #                     continue 
                
# # #                 # Mark as engaged
# # #                 redis_client.sadd(self.traded_symbols_key, symbol)
# # #                 with self.trade_lock:
# # #                     if symbol in self.monitored_trades: del self.monitored_trades[symbol]

# # #                 qty = self._get_quantity_from_capital(trade.high_water_mark, trade.low_water_mark)

# # #                 db_trade = None
# # #                 try:
# # #                     with transaction.atomic():
# # #                         db_trade = AlgoTrade.objects.create(
# # #                             account=self.account,
# # #                             symbol=symbol,
# # #                             transaction_type="BUY",
# # #                             quantity=qty,
# # #                             entry_price=ltp,
# # #                             status="INITIALIZING",
# # #                             high_water_mark=trade.high_water_mark,
# # #                             low_water_mark=trade.low_water_mark,
# # #                             strategy="9:15_SETUP_BREAKOUT_CONFIRMED"
# # #                         )
                    
# # #                     # --- CRITICAL FIX: TAGGING AND RECOVERY ---
# # #                     order_tag = f"algo_{db_trade.id}" # Unique Tag
                    
# # #                     try:
# # #                         # Pass the tag to the order placement
# # #                         order = self._place_market_order(symbol, qty, "BUY", tag=order_tag)
                        
# # #                         db_trade.status = "PENDING_ENTRY"
# # #                         db_trade.entry_order_id = order.get("order_id")
# # #                         db_trade.save()
                        
# # #                         with self.trade_lock: self.open_trades[db_trade.id] = db_trade
# # #                         logger.info(f"[{self.username}] ORDER PLACED: {symbol} ID: {db_trade.entry_order_id}")

# # #                     except Exception as api_err:
# # #                         logger.error(f"[{self.username}] API Exception detected: {api_err}. Checking for Zombie Order...")
                        
# # #                         # 1. ATTEMPT RECOVERY BEFORE FAILING
# # #                         time.sleep(0.5) # Wait brief moment for Zerodha to process
# # #                         recovered_order = self._recover_lost_order(order_tag)
                        
# # #                         if recovered_order:
# # #                             logger.info(f"[{self.username}] RECOVERY SUCCESSFUL! Found lost order {recovered_order.get('order_id')}")
# # #                             db_trade.status = "PENDING_ENTRY"
# # #                             db_trade.entry_order_id = recovered_order.get('order_id')
# # #                             db_trade.save()
# # #                             with self.trade_lock: self.open_trades[db_trade.id] = db_trade
# # #                         else:
# # #                             # Genuine Failure
# # #                             logger.error(f"[{self.username}] GENUINE FAILURE. No order found with tag {order_tag}")
# # #                             db_trade.status = "FAILED_ENTRY"
# # #                             db_trade.save()

# # #                 except Exception as db_err:
# # #                     logger.critical(f"[{self.username}] DB WRITE FAILED: {db_err}")

# # #     # -------------------- Standard Management Functions --------------------
# # #     def reconcile_trades(self) -> None:
# # #         """
# # #         POLLING BACKUP: Only runs periodically to catch updates WebSocket might have missed.
# # #         """
# # #         with self.trade_lock:
# # #             # Check PENDING_ENTRY, PENDING_EXIT, and FAILED_ENTRY (only if it has an order ID)
# # #             pending_trades = [
# # #                 t for t in self.open_trades.values() 
# # #                 if t.status in ["PENDING_ENTRY", "PENDING_EXIT"] 
# # #                 or (t.status == "FAILED_ENTRY" and t.entry_order_id is not None)
# # #             ]
        
# # #         if not pending_trades: return
        
# # #         # Collect IDs to query
# # #         order_ids = []
# # #         for t in pending_trades:
# # #             if t.status in ["PENDING_ENTRY", "FAILED_ENTRY"] and t.entry_order_id:
# # #                 order_ids.append(t.entry_order_id)
# # #             elif t.status == "PENDING_EXIT" and t.exit_order_id:
# # #                 order_ids.append(t.exit_order_id)
        
# # #         if not order_ids: return
        
# # #         try: status_map = self._get_batch_order_statuses(order_ids)
# # #         except: return

# # #         for trade in pending_trades:
# # #             # Determine which Order ID to look up
# # #             oid = trade.entry_order_id if trade.status in ["PENDING_ENTRY", "FAILED_ENTRY"] else trade.exit_order_id
            
# # #             if not oid or oid not in status_map: continue
            
# # #             order_data = status_map[oid]
# # #             status = order_data.get('status')
            
# # #             # --- LOGIC FOR ENTRY (PENDING OR FAILED RECOVERY) ---
# # #             if trade.status in ["PENDING_ENTRY", "FAILED_ENTRY"]:
# # #                 if status == "COMPLETE":
# # #                     trade.status = "OPEN"
# # #                     trade.entry_price = float(order_data.get('average_price', trade.entry_price))
                    
# # #                     # Re-calculate Targets based on actual fill price
# # #                     risk = trade.entry_price - trade.low_water_mark
# # #                     trade.high_water_mark = trade.entry_price + (RISK_REWARD_RATIO * risk)
                    
# # #                     trade.save()
# # #                     with self.trade_lock: self.open_trades[trade.id] = trade
# # #                     logger.info(f"[{self.username}] POLLING RECOVERY: OPENED {trade.symbol} @ {trade.entry_price}")
                
# # #                 elif status in ["CANCELLED", "REJECTED"]:
# # #                     trade.status = "ENTRY_REJECTED"
# # #                     trade.save()
# # #                     with self.trade_lock: self.open_trades.pop(trade.id, None)

# # #             # --- LOGIC FOR EXIT ---
# # #             elif trade.status == "PENDING_EXIT":
# # #                 if status == "COMPLETE":
# # #                     trade.status = "CLOSED"
# # #                     trade.exit_price = float(order_data.get('average_price', 0.0))
# # #                     trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
# # #                     trade.save()
# # #                     with self.trade_lock: self.open_trades.pop(trade.id, None)
# # #                     redis_client.srem(self.exiting_trades_key, trade.id)
# # #                     logger.info(f"[{self.username}] POLLING RECOVERY: CLOSED {trade.symbol}")

# # #     def monitor_trades(self) -> None:
# # #         live_ohlc = self._get_redis_json("live_ohlc_data", {}) or {}
# # #         with self.trade_lock:
# # #             active_trades = list(self.open_trades.values())

# # #         for trade in active_trades:
# # #             if trade.status != "OPEN": continue
# # #             ltp = float(live_ohlc.get(trade.symbol, {}).get("ltp", 0.0))
# # #             if ltp <= 0: continue

# # #             # TSL / Target Logic
# # #             risk = trade.entry_price - trade.low_water_mark
# # #             tsl_trigger = trade.entry_price + (TSL_TRIGGER_RATIO * risk)
            
# # #             is_armed = getattr(trade, 'index_high_water_mark', 0) == 1
# # #             current_sl = getattr(trade, 'index_low_water_mark', trade.low_water_mark)

# # #             if not is_armed and ltp >= tsl_trigger:
# # #                 trade.index_high_water_mark = 1.0
# # #                 trade.index_low_water_mark = trade.entry_price
# # #                 trade.save()
# # #                 with self.trade_lock: self.open_trades[trade.id] = trade
# # #                 logger.info(f"[{self.username}] TSL Triggered {trade.symbol}")
# # #                 current_sl = trade.entry_price

# # #             if ltp >= trade.high_water_mark:
# # #                 self._exit_trade(trade, "Target")
# # #             elif ltp <= current_sl:
# # #                 self._exit_trade(trade, "SL")

# # #     def _exit_trade(self, trade, reason):
# # #         lock = f"exit_{trade.id}"
# # #         if not redis_client.set(lock, 1, nx=True, ex=60): return
# # #         try:
# # #             self.kite.place_order(tradingsymbol=trade.symbol, quantity=trade.quantity, transaction_type="SELL", 
# # #                                   order_type="MARKET", product="MIS", exchange="NSE", variety="regular")
# # #             trade.status = "PENDING_EXIT"
# # #             trade.save()
# # #             logger.info(f"[{self.username}] Exiting {trade.symbol}: {reason}")
# # #         except:
# # #             redis_client.delete(lock)

# # #     def _check_pnl_exit_conditions(self, unrealized_pnl: float) -> None:
# # #         if not self.account.pnl_exit_enabled: return

# # #         realized_pnl = float(redis_client.get(self.daily_pnl_key) or 0.0)
# # #         closed_trades_count = self.account.buy_trades_today + self.account.sell_trades_today
# # #         total_brokerage = (closed_trades_count + len(self.open_trades)) * self.account.brokerage_points_per_trade
# # #         net_pnl = (realized_pnl + unrealized_pnl) - total_brokerage

# # #         profit_target = self.account.algotrading_capital * (self.account.pnl_profit_target_percentage / 100.0)
# # #         stop_loss = -1 * self.account.algotrading_capital * (self.account.pnl_stoploss_percentage / 100.0)

# # #         if net_pnl >= profit_target or net_pnl <= stop_loss:
# # #             reason = (f"Daily Profit Target Reached ({profit_target:.2f})" if net_pnl >= profit_target else f"Daily Stop Loss Reached ({stop_loss:.2f})")
# # #             logger.warning(f"[{self.username}] P&L EXIT TRIGGERED! Reason: {reason}. Net P&L: {net_pnl:.2f}")
# # #             # redis_client.sadd(self.limit_reached_key, "TOTAL") # Ensure limit_reached_key exists if using this
# # #             for t in list(self.open_trades.values()):
# # #                 try: self._exit_trade(t, reason)
# # #                 except Exception as exc: logger.error(f"[{self.username}] Failed to force exit {t.symbol}: {exc}")

# # #     # ------------------- STREAM LISTENER (FIXED - Consumer Groups) -------------------
# # #     def _process_stream_messages(self, stream_data: List[tuple]) -> None:
# # #         """Process batch of messages from Consumer Group."""
# # #         ack_ids = []
# # #         for stream_key, messages in stream_data:
# # #             key_str = stream_key.decode() if isinstance(stream_key, bytes) else stream_key
# # #             if key_str != CANDLE_STREAM_KEY: continue
            
# # #             for message_id, candle_fields in messages:
# # #                 try:
# # #                     raw_data = candle_fields.get(b'data') or candle_fields.get('data')
# # #                     if raw_data:
# # #                         if isinstance(raw_data, bytes): raw_data = raw_data.decode("utf-8")
# # #                         self._process_streamed_candle(json.loads(raw_data))
# # #                     ack_ids.append(message_id)
# # #                 except Exception as e:
# # #                     logger.error(f"[{self.username}] Stream Message Error: {e}")

# # #         if ack_ids:
# # #             try: redis_client.xack(CANDLE_STREAM_KEY, self.group_name, *ack_ids)
# # #             except: pass

# # #     def _subscribe_candles_stream(self) -> None:
# # #         """
# # #         NEW: Consumes from Redis Stream via Consumer Group.
# # #         Prevents replay of history and ensures we only get NEW or PENDING candles.
# # #         """
# # #         logger.info(f"[{self.username}] Stream Listener Started (Group: {self.group_name})")
        
# # #         # 1. Process Pending Messages (Crash Recovery)
# # #         try:
# # #             pending = redis_client.xreadgroup(self.group_name, self.consumer_name, {CANDLE_STREAM_KEY: '0'}, count=50, block=None)
# # #             if pending:
# # #                 logger.info(f"[{self.username}] Processing {len(pending[0][1])} pending messages from previous session.")
# # #                 self._process_stream_messages(pending)
# # #         except Exception: pass

# # #         # 2. Main Loop (New Messages)
# # #         while self.is_running:
# # #             try:
# # #                 # Block for 1s waiting for NEW messages ('>')
# # #                 messages = redis_client.xreadgroup(
# # #                     self.group_name, 
# # #                     self.consumer_name, 
# # #                     {CANDLE_STREAM_KEY: '>'}, 
# # #                     count=50, 
# # #                     block=1000
# # #                 )
# # #                 if messages:
# # #                     self._process_stream_messages(messages)
# # #             except redis.exceptions.ConnectionError:
# # #                 time.sleep(1)
# # #             except Exception as e:
# # #                 logger.error(f"[{self.username}] Stream Read Error: {e}")
# # #                 time.sleep(1)

# # #     def run(self) -> None:
# # #         logger.info(f"[{self.username}] ALGO STARTED.")
        
# # #         # --- START WEBSOCKET THREAD (NON-BLOCKING) ---
# # #         if self.kws:
# # #             self.kws.connect(threaded=True)
        
# # #         threading.Thread(target=self._subscribe_candles_stream, daemon=True).start()
        
# # #         while self.is_running:
# # #             self.daily_reset()
# # #             self.monitor_for_breakout_entry()
# # #             self.monitor_trades()
            
# # #             # --- POLLING FALLBACK (SAFETY NET) ---
# # #             # Now runs every ~5-10s instead of 3s, since WS handles primary updates.
# # #             if time.time() - self.last_reconcile_time > 1.5:
# # #                 self.reconcile_trades()
# # #                 self.last_reconcile_time = time.time()
            
# # #             if time.time() - self.last_settings_refresh_time > 60:
# # #                 self._sync_trade_counts_robust()
# # #                 self.last_settings_refresh_time = time.time()

# # #             time.sleep(0.05)
        
# # #         # Cleanup
# # #         if self.kws:
# # #             self.kws.close()

# # # # --------------------------- Management Command ---------------------------
# # # class Command(BaseCommand):
# # #     help = "Starts the Multi-Tenant, Multi-Strategy Algotrading Engine"

# # #     def handle(self, *args, **options):
# # #         self.stdout.write(self.style.SUCCESS("Starting Multi-Strategy Algotrading Engine..."))
        
# # #         # Ensure instrument cache
# # #         if not redis_client or not redis_client.exists("nfo_instrument_cache"):
# # #             self.stdout.write(self.style.WARNING("NFO cache missing. Attempting to build..."))
# # #             try:
# # #                 from trading.websockets import cache_instruments_for_day
# # #                 cache_instruments_for_day()
# # #             except Exception as e: 
# # #                 logger.error(f"Startup Cache Error: {e}")

# # #         # Signal Handlers
# # #         def signal_handler(sig, frame):
# # #             self.stdout.write(self.style.WARNING("Shutdown signal received..."))
# # #             shutdown_event.set()

# # #         signal.signal(signal.SIGINT, signal_handler)
# # #         signal.signal(signal.SIGTERM, signal_handler)

# # #         max_workers = getattr(settings, "CLIENT_POOL_MAX_WORKERS", 100)
# # #         client_check_interval = getattr(settings, "CLIENT_CHECK_INTERVAL", 60)

# # #         with ThreadPoolExecutor(max_workers=max_workers) as executor:
# # #             while not shutdown_event.is_set():
# # #                 self.stdout.write("Checking for active algo clients...")
# # #                 try:
# # #                     # -------------------- 1. CASH (LEGACY 9:15) --------------------
# # #                     with master_lock:
# # #                         potential_accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# # #                         active_accounts = [acc for acc in potential_accounts if acc.access_token and acc.access_token.strip()]
# # #                         active_account_ids = {acc.id for acc in active_accounts}

# # #                         # Stop inactive
# # #                         for account_id, client_data in list(running_client_threads.items()):
# # #                             if account_id not in active_account_ids or not client_data["instance"].is_running:
# # #                                 client_data["instance"].is_running = False
# # #                                 del running_client_threads[account_id]

# # #                         # Start new
# # #                         for account in active_accounts:
# # #                             if account.id not in running_client_threads:
# # #                                 try:
# # #                                     client_instance = TradingClient(account)
# # #                                     if client_instance.is_running:
# # #                                         future = executor.submit(client_instance.run)
# # #                                         running_client_threads[account.id] = {"future": future, "instance": client_instance}
# # #                                         self.stdout.write(f"Started Cash Strategy for {account.user.username}")
# # #                                 except Exception as exc:
# # #                                     logger.error(f"Failed init CASH {account.id}: {exc}")

# # #                     # -------------------- 2. CASH BREAKOUT (LONG) --------------------
# # #                     if CashBreakoutClient:
# # #                         with master_breakout_cash_lock:
# # #                             potential_cb_accounts = Account.objects.filter(is_breakout_cash_active=True, access_token__isnull=False)
# # #                             active_cb_accounts = [acc for acc in potential_cb_accounts if acc.access_token and acc.access_token.strip()]
# # #                             active_cb_ids = {acc.id for acc in active_cb_accounts}

# # #                             for account_id, client_data in list(running_breakout_cash_threads.items()):
# # #                                 if account_id not in active_cb_ids or not client_data["instance"].running:
# # #                                     client_data["instance"].running = False
# # #                                     del running_breakout_cash_threads[account_id]

# # #                             for account in active_cb_accounts:
# # #                                 if account.id not in running_breakout_cash_threads:
# # #                                     try:
# # #                                         client_instance = CashBreakoutClient(account)
# # #                                         if getattr(client_instance, "running", False):
# # #                                             future = executor.submit(client_instance.run)
# # #                                             running_breakout_cash_threads[account.id] = {"future": future, "instance": client_instance}
# # #                                             self.stdout.write(f"Started Cash Breakout for {account.user.username}")
# # #                                     except Exception as exc: logger.error(f"Failed init CB {account.id}: {exc}")

# # #                     # -------------------- 3. CASH BREAKDOWN (SHORT) --------------------
# # #                     if CashBreakdownClient:
# # #                         with master_breakdown_cash_lock:
# # #                             potential_cbd_accounts = Account.objects.filter(is_breakdown_cash_active=True, access_token__isnull=False)
# # #                             active_cbd_accounts = [acc for acc in potential_cbd_accounts if acc.access_token and acc.access_token.strip()]
# # #                             active_cbd_ids = {acc.id for acc in active_cbd_accounts}

# # #                             for account_id, client_data in list(running_breakdown_cash_threads.items()):
# # #                                 if account_id not in active_cbd_ids or not client_data["instance"].running:
# # #                                     client_data["instance"].running = False
# # #                                     del running_breakdown_cash_threads[account_id]

# # #                             for account in active_cbd_accounts:
# # #                                 if account.id not in running_breakdown_cash_threads:
# # #                                     try:
# # #                                         client_instance = CashBreakdownClient(account)
# # #                                         if getattr(client_instance, "running", False):
# # #                                             future = executor.submit(client_instance.run)
# # #                                             running_breakdown_cash_threads[account.id] = {"future": future, "instance": client_instance}
# # #                                             self.stdout.write(f"Started Cash Breakdown for {account.user.username}")
# # #                                     except Exception as exc: logger.error(f"Failed init CBD {account.id}: {exc}")

# # #                     # -------------------- 4. RETEST --------------------
# # #                     if RetestBreakoutClient:
# # #                         with master_retest_lock:
# # #                             potential_retest_accounts = Account.objects.filter(is_retest_active=True, access_token__isnull=False)
# # #                             active_retest_accounts = [acc for acc in potential_retest_accounts if acc.access_token and acc.access_token.strip()]
# # #                             active_retest_ids = {acc.id for acc in active_retest_accounts}

# # #                             for account_id, client_data in list(running_retest_client_threads.items()):
# # #                                 if account_id not in active_retest_ids or not client_data["instance"].is_running:
# # #                                     client_data["instance"].is_running = False
# # #                                     del running_retest_client_threads[account_id]

# # #                             for account in active_retest_accounts:
# # #                                 if account.id not in running_retest_client_threads:
# # #                                     try:
# # #                                         client_instance = RetestBreakoutClient(account)
# # #                                         if client_instance.is_running:
# # #                                             future = executor.submit(client_instance.run)
# # #                                             running_retest_client_threads[account.id] = {"future": future, "instance": client_instance}
# # #                                             self.stdout.write(f"Started Retest for {account.user.username}")
# # #                                     except Exception as exc: logger.error(f"Failed init Retest {account.id}: {exc}")

# # #                     # -------------------- 5. OPTIONS --------------------
# # #                     if OptionsTradingClient:
# # #                         with master_option_lock:
# # #                             potential_option_accounts = Account.objects.filter(is_option_trading_active=True, access_token__isnull=False)
# # #                             active_option_accounts = [acc for acc in potential_option_accounts if acc.access_token and acc.access_token.strip()]
# # #                             active_option_ids = {acc.id for acc in active_option_accounts}

# # #                             for account_id, client_data in list(running_option_client_threads.items()):
# # #                                 if account_id not in active_option_ids or not client_data["instance"].is_running:
# # #                                     client_data["instance"].is_running = False
# # #                                     del running_option_client_threads[account_id]

# # #                             for account in active_option_accounts:
# # #                                 if account.id not in running_option_client_threads:
# # #                                     try:
# # #                                         client_instance = OptionsTradingClient(account)
# # #                                         if client_instance.is_running:
# # #                                             future = executor.submit(client_instance.run)
# # #                                             running_option_client_threads[account.id] = {"future": future, "instance": client_instance}
# # #                                             self.stdout.write(f"Started Options for {account.user.username}")
# # #                                     except Exception as exc: logger.error(f"Failed init Options {account.id}: {exc}")

# # #                 except Exception as exc:
# # #                     logger.error("ALGO: Error in main client management loop: %s", exc, exc_info=True)

# # #                 shutdown_event.wait(timeout=client_check_interval)

# # #             # --- Global Shutdown ---
# # #             self.stdout.write(self.style.SUCCESS("Shutting down all clients..."))
            
# # #             for c in running_client_threads.values(): c["instance"].is_running = False
# # #             for c in running_breakout_cash_threads.values(): c["instance"].running = False
# # #             for c in running_breakdown_cash_threads.values(): c["instance"].running = False
# # #             for c in running_retest_client_threads.values(): c["instance"].is_running = False
# # #             for c in running_option_client_threads.values(): c["instance"].is_running = False
            
# # #             self.stdout.write(self.style.SUCCESS("Engine Stopped."))

# # import logging
# # import threading
# # import time
# # import json
# # import redis
# # import math
# # import pytz
# # import signal
# # from datetime import datetime
# # from concurrent.futures import ThreadPoolExecutor

# # from django.core.management.base import BaseCommand
# # from django.db import transaction
# # from django.utils import timezone
# # from django.conf import settings

# # from trading.models import Account, AlgoTrade
# # from trading.utils import get_redis_connection, get_kite

# # # Logger Setup
# # logger = logging.getLogger(__name__)
# # IST = pytz.timezone('Asia/Kolkata')
# # redis_client = get_redis_connection()

# # # --- ATOMIC LUA SCRIPTS (Race Condition Proof) ---
# # # LUA_ENTRY_LOCK: Checks if symbol is already in trade/monitor for this user. 
# # # If not, adds to monitored_symbols atomically.
# # LUA_ENTRY_LOCK = """
# # local monitored_key = KEYS[1]
# # local traded_key = KEYS[2]
# # local symbol = ARGV[1]

# # if redis.call('SISMEMBER', monitored_key, symbol) == 1 then return 0 end
# # if redis.call('SISMEMBER', traded_key, symbol) == 1 then return 0 end

# # redis.call('SADD', monitored_key, symbol)
# # return 1
# # """

# # # LUA_EXIT_LOCK: Ensures only one exit order is ever fired for a specific trade ID.
# # LUA_EXIT_LOCK = """
# # local lock_key = KEYS[1]
# # if redis.call('EXISTS', lock_key) == 1 then return 0 end
# # redis.call('SET', lock_key, '1', 'EX', 60)
# # return 1
# # """

# # class TradingClient:
# #     """
# #     Manages high-speed trading for a single client account.
# #     Integrates Redis Streams (Entry) and Redis Hashes (Monitoring).
# #     """
# #     def __init__(self, account):
# #         self.account = account
# #         self.acc_id = account.id
# #         self.username = account.user.username
# #         self.kite = get_kite(account)
# #         self.is_running = True
        
# #         # Hardcoded Risk Management
# #         self.RISK_PER_TRADE = 20.0  # Fixed ₹500 Risk
# #         self.REWARD_RATIO = 5.0      # 1:5 Target
# #         self.STEP_RATIO = 1.5        # 1:1.5 Trailing Step (Risk * 1.5)
        
# #         # Internal Tracking
# #         self.open_trades = {}        # Symbol -> Trade Object
# #         self.pending_entries = {}    # Symbol -> {'order_id', 'candle_low'}
# #         self.last_stream_id = '0-0'  # Stream pointer for breakouts
        
# #         # Redis Keys
# #         today_str = datetime.now(IST).date().isoformat()
# #         self.monitored_key = f"monitored_symbols:{self.acc_id}"
# #         self.traded_key = f"traded_symbols:{self.acc_id}:{today_str}"
# #         self.daily_pnl_key = f"daily_pnl:{self.acc_id}:{today_str}"
        
# #         self._sync_state_from_db()

# #     def _sync_state_from_db(self):
# #         """Initial load of active trades to prevent duplicate entries on restart."""
# #         trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY'])
# #         for t in trades:
# #             if t.status == 'OPEN':
# #                 self.open_trades[t.symbol] = t
# #             else:
# #                 self.pending_entries[t.symbol] = {'order_id': t.entry_order_id, 'candle_low': t.stop_loss}
# #         logger.info(f"ALGO ({self.username}): Synced {len(trades)} active trades.")

# #     def fetch_signals_from_stream(self):
# #         """Processes 'qualified_breakouts' from Redis Stream."""
# #         try:
# #             # Read 10 messages at a time, block for 100ms
# #             streams = redis_client.xread({'qualified_breakouts': self.last_stream_id}, count=10, block=100)
# #             if not streams: return

# #             for _, messages in streams:
# #                 for message_id, data in messages:
# #                     # Decode data and handle entry
# #                     signal_data = {k.decode(): v.decode() for k, v in data.items()}
# #                     self._handle_entry_signal(signal_data)
# #                     self.last_stream_id = message_id
# #         except Exception as e:
# #             logger.error(f"ALGO ({self.username}): Stream Error: {e}")

# #     def _handle_entry_signal(self, data):
# #         """Atomic entry logic with 0.1% buffer and ₹500 risk quantity."""
# #         symbol = data['symbol']
# #         trigger_price = float(data['trigger_price'])
# #         candle_low = float(data.get('candle_low', trigger_price * 0.995))
        
# #         # 1. ATOMIC LOCK CHECK (Race Condition Protection)
# #         if not bool(redis_client.eval(LUA_ENTRY_LOCK, 2, self.monitored_key, self.traded_key, symbol)):
# #             return

# #         try:
# #             # 2. Risk Calculation: Quantity = 500 / (Entry - SL)
# #             risk_per_share = trigger_price - candle_low
# #             if risk_per_share <= 0:
# #                 logger.warning(f"ALGO ({self.username}): Invalid Risk for {symbol}. Entry < Low.")
# #                 redis_client.srem(self.monitored_key, symbol)
# #                 return

# #             qty = math.floor(self.RISK_PER_TRADE / risk_per_share)
# #             if qty <= 0:
# #                 logger.warning(f"ALGO ({self.username}): Risk too high or capital too low for {symbol}.")
# #                 redis_client.srem(self.monitored_key, symbol)
# #                 return

# #             # 3. Place Order
# #             order_id = self.kite.place_order(
# #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
# #                 tradingsymbol=symbol, transaction_type='BUY',
# #                 quantity=qty, product=self.kite.PRODUCT_MIS,
# #                 order_type=self.kite.ORDER_TYPE_MARKET
# #             )

# #             with transaction.atomic():
# #                 AlgoTrade.objects.create(
# #                     account=self.account, symbol=symbol, transaction_type='BUY',
# #                     entry_price=0, # Filled by reconcile
# #                     quantity=qty, status='PENDING_ENTRY', 
# #                     entry_order_id=order_id, stop_loss=candle_low
# #                 )
            
# #             self.pending_entries[symbol] = {'order_id': order_id, 'candle_low': candle_low}
# #             logger.info(f"ALGO ({self.username}): Entry Order for {symbol} | Qty: {qty} | Risk: ₹500")

# #         except Exception as e:
# #             logger.error(f"ALGO ({self.username}): Execution Error for {symbol}: {e}")
# #             redis_client.srem(self.monitored_key, symbol)

# #     def reconcile_pending_entries(self):
# #         """Checks broker for execution price and confirms trade activation."""
# #         if not self.pending_entries: return
        
# #         for symbol, data in list(self.pending_entries.items()):
# #             try:
# #                 history = self.kite.order_history(data['order_id'])
# #                 last = history[-1] if history else {}
                
# #                 if last.get('status') == 'COMPLETE':
# #                     avg_p = last['average_price']
# #                     candle_low = data['candle_low']
                    
# #                     # Target Calculation (1:5)
# #                     risk_value = avg_p - candle_low
# #                     target_price = avg_p + (risk_value * self.REWARD_RATIO)
                    
# #                     with transaction.atomic():
# #                         trade = AlgoTrade.objects.get(entry_order_id=data['order_id'])
# #                         trade.entry_price = avg_p
# #                         trade.target = target_price
# #                         trade.high_water_mark = avg_p
# #                         trade.status = 'OPEN'
# #                         trade.save()
                    
# #                     self.open_trades[symbol] = trade
# #                     self.pending_entries.pop(symbol)
# #                     redis_client.sadd(self.traded_key, symbol)
# #                     logger.info(f"ALGO ({self.username}): Confirmed {symbol} @ {avg_p} | Target: {target_price:.2f}")

# #                 elif last.get('status') in ['REJECTED', 'CANCELLED']:
# #                     AlgoTrade.objects.filter(entry_order_id=data['order_id']).update(status='FAILED')
# #                     self.pending_entries.pop(symbol)
# #                     redis_client.srem(self.monitored_key, symbol)
# #             except Exception as e:
# #                 logger.error(f"ALGO ({self.username}): Reconcile error {symbol}: {e}")

# #     def monitor_active_exits(self):
# #         """Monitors SL, Target, and Step-wise Trailing using Redis Hashes."""
# #         if not self.open_trades: return

# #         # Batch Fetch LTP for only our open trades
# #         symbols = list(self.open_trades.keys())
# #         raw_prices = redis_client.hmget('live_ohlc_hash', symbols)
        
# #         for i, symbol in enumerate(symbols):
# #             if not raw_prices[i]: continue
            
# #             ltp = json.loads(raw_prices[i])['ltp']
# #             trade = self.open_trades[symbol]
            
# #             # Update High Water Mark
# #             if ltp > trade.high_water_mark:
# #                 trade.high_water_mark = ltp

# #             entry = trade.entry_price
# #             unit_risk = entry - trade.stop_loss
            
# #             # Stepwise Trailing Logic: 1:1.5 Ratio
# #             # For every 1.5x Risk move up, we trail SL by 1.5x Risk (starts with trail to cost)
# #             price_move = ltp - entry
# #             step_size = unit_risk * self.STEP_RATIO
# #             steps_completed = int(price_move / step_size)
            
# #             current_sl = trade.stop_loss
# #             if steps_completed == 1:
# #                 current_sl = entry # 1.5x move -> Trail to Cost
# #             elif steps_completed >= 2:
# #                 # Every step after the first moves SL by one full step
# #                 current_sl = entry + ((steps_completed - 1) * step_size)

# #             # Exit Conditions
# #             reason = None
# #             if ltp >= trade.target:
# #                 reason = "1:5 Target Hit"
# #             elif ltp <= current_sl:
# #                 reason = f"Step SL Hit (@ {current_sl:.2f})"

# #             if reason:
# #                 self._execute_exit(trade, ltp, reason)

# #     def _execute_exit(self, trade, ltp, reason):
# #         """Ensures single exit via LUA lock."""
# #         lock_key = f"exit_lock:{trade.id}"
# #         if not bool(redis_client.eval(LUA_EXIT_LOCK, 1, lock_key)):
# #             return

# #         try:
# #             self.kite.place_order(
# #                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
# #                 tradingsymbol=trade.symbol, transaction_type='SELL',
# #                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
# #                 order_type=self.kite.ORDER_TYPE_MARKET
# #             )
            
# #             pnl = (ltp - trade.entry_price) * trade.quantity
# #             with transaction.atomic():
# #                 trade.status = 'CLOSED'
# #                 trade.exit_price = ltp
# #                 trade.exit_time = timezone.now()
# #                 trade.pnl = pnl
# #                 trade.save()
            
# #             redis_client.incrbyfloat(self.daily_pnl_key, pnl)
# #             redis_client.srem(self.monitored_key, trade.symbol)
# #             self.open_trades.pop(trade.symbol, None)
# #             logger.info(f"ALGO ({self.username}): EXIT {trade.symbol} | {reason} | PnL: {pnl:.2f}")
# #         except Exception as e:
# #             logger.error(f"ALGO ({self.username}): Exit failed for {trade.symbol}: {e}")
# #             redis_client.delete(lock_key)

# #     def main_loop(self):
# #         """Continuous operation cycle."""
# #         logger.info(f"ALGO: Client loop started for {self.username}")
# #         while self.is_running:
# #             try:
# #                 self.fetch_signals_from_stream()
# #                 self.reconcile_pending_entries()
# #                 self.monitor_active_exits()
# #                 time.sleep(0.1) # 100ms cycle
# #             except Exception as e:
# #                 logger.error(f"ALGO ({self.username}): Loop Crash: {e}")
# #                 time.sleep(1)

# # class Command(BaseCommand):
# #     help = 'Starts the integrated hardcoded Multi-Client Algotrading Engine'

# #     def handle(self, *args, **options):
# #         active_clients = {}
# #         shutdown_event = threading.Event()

# #         def stop_engine(signum, frame):
# #             self.stdout.write("Shutting down engine...")
# #             shutdown_event.set()
# #             for c in active_clients.values(): c.is_running = False

# #         signal.signal(signal.SIGINT, stop_engine)
# #         signal.signal(signal.SIGTERM, stop_engine)

# #         with ThreadPoolExecutor(max_workers=100) as executor:
# #             while not shutdown_event.is_set():
# #                 # 1. Fetch accounts from DB
# #                 accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
# #                 active_account_ids = {a.id for a in accounts}

# #                 # 2. Launch new clients
# #                 for acc in accounts:
# #                     if acc.id not in active_clients:
# #                         client = TradingClient(acc)
# #                         executor.submit(client.main_loop)
# #                         active_clients[acc.id] = client

# #                 # 3. Cleanup deactivated clients
# #                 for acc_id in list(active_clients.keys()):
# #                     if acc_id not in active_account_ids:
# #                         active_clients[acc_id].is_running = False
# #                         active_clients.pop(acc_id)

# #                 time.sleep(30) # Refresh client list every 30s

# import logging
# import threading
# import time
# import json
# import redis
# import math
# import pytz
# import signal
# from datetime import datetime
# from concurrent.futures import ThreadPoolExecutor

# from django.core.management.base import BaseCommand
# from django.db import transaction
# from django.utils import timezone
# from django.conf import settings

# from trading.models import Account, AlgoTrade
# from trading.utils import get_redis_connection, get_kite

# # Logger Setup
# logger = logging.getLogger(__name__)
# IST = pytz.timezone('Asia/Kolkata')
# redis_client = get_redis_connection()

# # --- ATOMIC LUA SCRIPTS (Race Condition Proof) ---
# # LUA_ENTRY_LOCK: Checks if symbol is already in trade/monitor for this user.
# LUA_ENTRY_LOCK = """
# local monitored_key = KEYS[1]
# local traded_key = KEYS[2]
# local symbol = ARGV[1]

# if redis.call('SISMEMBER', monitored_key, symbol) == 1 then return 0 end
# if redis.call('SISMEMBER', traded_key, symbol) == 1 then return 0 end

# redis.call('SADD', monitored_key, symbol)
# return 1
# """

# # LUA_EXIT_LOCK: Ensures only one exit order is ever fired for a specific trade ID.
# LUA_EXIT_LOCK = """
# local lock_key = KEYS[1]
# if redis.call('EXISTS', lock_key) == 1 then return 0 end
# redis.call('SET', lock_key, '1', 'EX', 60)
# return 1
# """

# class TradingClient:
#     """
#     High-speed Trading Client.
#     - Risk: ₹500 Fixed.
#     - Exit: 1:5 Target / 1:1.5 Step Trailing SL.
#     - Data: Reads from Redis Streams (Signals) and Hashes (LTP).
#     - Type-Safe: Handles Redis bytes/str polymorphism.
#     """
#     def __init__(self, account):
#         self.account = account
#         self.acc_id = account.id
#         self.username = account.user.username
#         self.kite = get_kite(account)
#         self.is_running = True
        
#         # HARDCODED RISK SETTINGS
#         self.RISK_PER_TRADE = 20.0  # ₹500 risk per trade
#         self.REWARD_RATIO = 5.0      # 1:5 Target
#         self.STEP_RATIO = 1.5        # 1:1.5 Trailing Step
        
#         # Internal State
#         self.open_trades = {}        # symbol -> AlgoTrade object
#         self.pending_entries = {}    # symbol -> {order_id, candle_low}
#         self.last_stream_id = '0-0'  # Stream offset
        
#         # Redis Persistence Keys
#         today_str = datetime.now(IST).date().isoformat()
#         self.monitored_key = f"monitored_symbols:{self.acc_id}"
#         self.traded_key = f"traded_symbols:{self.acc_id}:{today_str}"
        
#         self._sync_state_from_db()

#     def _safe_decode(self, data):
#         """FIX: Prevents 'str' object has no attribute 'decode' crash."""
#         if isinstance(data, bytes):
#             return data.decode()
#         return str(data)

#     def _sync_state_from_db(self):
#         """Initial recovery of active trades from DB."""
#         trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY'])
#         for t in trades:
#             if t.status == 'OPEN':
#                 self.open_trades[t.symbol] = t
#             else:
#                 self.pending_entries[t.symbol] = {'order_id': t.entry_order_id, 'candle_low': t.stop_loss}
#         logger.info(f"ALGO ({self.username}): Synced {len(trades)} active trades.")

#     def fetch_signals_from_stream(self):
#         """Reads signals from Redis Stream pushed by WebSocket."""
#         try:
#             streams = redis_client.xread({'qualified_breakouts': self.last_stream_id}, count=10, block=100)
#             if not streams: return

#             for _, messages in streams:
#                 for message_id, data in messages:
#                     # SAFE DECODING applied to dictionary keys and values
#                     signal_data = {self._safe_decode(k): self._safe_decode(v) for k, v in data.items()}
#                     self._handle_entry_signal(signal_data)
#                     self.last_stream_id = message_id
#         except Exception as e:
#             logger.error(f"ALGO ({self.username}): Stream Processing Error: {e}")

#     def _handle_entry_signal(self, data):
#         """Calculates quantity for ₹500 risk and places Market order."""
#         symbol = data['symbol']
#         trigger_price = float(data['trigger_price'])
#         candle_low = float(data['candle_low'])
        
#         # 1. Atomic Membership Check
#         if not bool(redis_client.eval(LUA_ENTRY_LOCK, 2, self.monitored_key, self.traded_key, symbol)):
#             return

#         try:
#             # 2. Risk Calculation: Qty = 500 / (Entry - SL)
#             risk_per_share = trigger_price - candle_low
#             if risk_per_share <= 0:
#                 redis_client.srem(self.monitored_key, symbol)
#                 return

#             qty = math.floor(self.RISK_PER_TRADE / risk_per_share)
#             if qty <= 0:
#                 logger.warning(f"ALGO ({self.username}): {symbol} risk too high for ₹500 allocation.")
#                 redis_client.srem(self.monitored_key, symbol)
#                 return

#             # 3. Execution
#             order_id = self.kite.place_order(
#                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
#                 tradingsymbol=symbol, transaction_type='BUY',
#                 quantity=qty, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_MARKET
#             )

#             with transaction.atomic():
#                 AlgoTrade.objects.create(
#                     account=self.account, symbol=symbol, transaction_type='BUY',
#                     entry_price=0, # Updated in reconcile
#                     quantity=qty, status='PENDING_ENTRY', 
#                     entry_order_id=order_id, stop_loss=candle_low,
#                     strategy='PRECISION_BREAKOUT'
#                 )
            
#             self.pending_entries[symbol] = {'order_id': order_id, 'candle_low': candle_low}
#             logger.info(f"ALGO ({self.username}): BUY {symbol} | Qty: {qty} | Risk: ₹500")

#         except Exception as e:
#             logger.error(f"ALGO ({self.username}): Entry Error {symbol}: {e}")
#             redis_client.srem(self.monitored_key, symbol)

#     def reconcile_pending_entries(self):
#         """Confirms broker execution and calculates 1:5 Target."""
#         if not self.pending_entries: return
        
#         for symbol, data in list(self.pending_entries.items()):
#             try:
#                 history = self.kite.order_history(data['order_id'])
#                 last = history[-1] if history else {}
                
#                 if last.get('status') == 'COMPLETE':
#                     avg_p = last['average_price']
#                     sl = data['candle_low']
                    
#                     # 1:5 Target Calculation
#                     unit_risk = avg_p - sl
#                     target_price = avg_p + (unit_risk * self.REWARD_RATIO)
                    
#                     with transaction.atomic():
#                         trade = AlgoTrade.objects.get(entry_order_id=data['order_id'])
#                         trade.entry_price = avg_p
#                         trade.target = target_price
#                         trade.high_water_mark = avg_p
#                         trade.status = 'OPEN'
#                         trade.save()
                    
#                     self.open_trades[symbol] = trade
#                     self.pending_entries.pop(symbol)
#                     redis_client.sadd(self.traded_key, symbol)
#                     logger.info(f"ALGO ({self.username}): {symbol} OPEN @ {avg_p} | Target: {target_price:.2f}")

#                 elif last.get('status') in ['REJECTED', 'CANCELLED']:
#                     AlgoTrade.objects.filter(entry_order_id=data['order_id']).update(status='FAILED')
#                     self.pending_entries.pop(symbol)
#                     redis_client.srem(self.monitored_key, symbol)
#             except Exception as e:
#                 logger.error(f"ALGO ({self.username}): Reconcile error {symbol}: {e}")

#     def monitor_active_exits(self):
#         """Monitors 1:5 Target and 1:1.5 Step Trailing SL via Redis LTP Hash."""
#         if not self.open_trades: return

#         symbols = list(self.open_trades.keys())
#         # Bulk read LTPs from the WebSocket price feed
#         raw_prices = redis_client.hmget('live_ohlc_hash', symbols)
        
#         for i, symbol in enumerate(symbols):
#             if not raw_prices[i]: continue
            
#             price_data = json.loads(self._safe_decode(raw_prices[i]))
#             ltp = float(price_data['ltp'])
#             trade = self.open_trades[symbol]
            
#             # Update local High Water Mark
#             if ltp > trade.high_water_mark:
#                 trade.high_water_mark = ltp

#             entry = trade.entry_price
#             unit_risk = entry - trade.stop_loss
            
#             # STEPWISE TRAILING: 1:1.5 Ratio
#             # Every 1.5x Risk move up, trail SL by 1.5x Risk
#             price_move = ltp - entry
#             step_size = unit_risk * self.STEP_RATIO
#             steps_completed = int(price_move / step_size)
            
#             current_sl = trade.stop_loss
#             if steps_completed == 1:
#                 current_sl = entry # Trail to Cost
#             elif steps_completed >= 2:
#                 current_sl = entry + ((steps_completed - 1) * step_size)

#             # Check Exit Conditions
#             reason = None
#             if ltp >= trade.target:
#                 reason = "1:5 Target Hit"
#             elif ltp <= current_sl:
#                 reason = f"Step SL Triggered (@ {current_sl:.2f})"

#             if reason:
#                 self._execute_exit(trade, ltp, reason)

#     def _execute_exit(self, trade, ltp, reason):
#         """Places Market Sell order and locks trade to prevent double-firing."""
#         lock_key = f"exit_lock:{trade.id}"
#         if not bool(redis_client.eval(LUA_EXIT_LOCK, 1, lock_key)):
#             return

#         try:
#             self.kite.place_order(
#                 variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
#                 tradingsymbol=trade.symbol, transaction_type='SELL',
#                 quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
#                 order_type=self.kite.ORDER_TYPE_MARKET
#             )
            
#             pnl = (ltp - trade.entry_price) * trade.quantity
#             with transaction.atomic():
#                 trade.status = 'CLOSED'
#                 trade.exit_price = ltp
#                 trade.exit_time = timezone.now()
#                 trade.pnl = pnl
#                 trade.save()
            
#             redis_client.srem(self.monitored_key, trade.symbol)
#             self.open_trades.pop(trade.symbol, None)
#             logger.info(f"ALGO ({self.username}): EXIT {trade.symbol} | {reason} | PnL: {pnl:.2f}")
#         except Exception as e:
#             logger.error(f"ALGO ({self.username}): Exit failed {trade.symbol}: {e}")
#             redis_client.delete(lock_key)

#     def main_loop(self):
#         """Continuous sub-second processing cycle."""
#         while self.is_running:
#             try:
#                 self.fetch_signals_from_stream()
#                 self.reconcile_pending_entries()
#                 self.monitor_active_exits()
#                 time.sleep(0.1) # 100ms cycle
#             except Exception as e:
#                 logger.error(f"ALGO ({self.username}): Loop Error: {e}")
#                 time.sleep(1)

# class Command(BaseCommand):
#     help = 'Starts the Hardcoded Risk Algotrading Engine'

#     def handle(self, *args, **options):
#         active_clients = {}
#         shutdown_event = threading.Event()

#         def stop_engine(signum, frame):
#             shutdown_event.set()
#             for c in active_clients.values(): c.is_running = False

#         signal.signal(signal.SIGINT, stop_engine)
#         signal.signal(signal.SIGTERM, stop_engine)

#         with ThreadPoolExecutor(max_workers=50) as executor:
#             while not shutdown_event.is_set():
#                 # Fetch accounts that have active algotrading and a token
#                 accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
#                 active_account_ids = {a.id for a in accounts}

#                 for acc in accounts:
#                     if acc.id not in active_clients:
#                         client = TradingClient(acc)
#                         executor.submit(client.main_loop)
#                         active_clients[acc.id] = client

#                 # Stop clients that were deactivated from Dashboard
#                 for acc_id in list(active_clients.keys()):
#                     if acc_id not in active_account_ids:
#                         active_clients[acc_id].is_running = False
#                         active_clients.pop(acc_id)

#                 time.sleep(20) # Check for new/disabled accounts every 20s

import logging
import threading
import time
import json
import redis
import math
import pytz
import signal
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.conf import settings

from trading.models import Account, AlgoTrade
from trading.utils import get_redis_connection, get_kite

# Professional Logger Setup
logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')
redis_client = get_redis_connection()

# --- ATOMIC LUA SCRIPTS (Race Condition Proof) ---
LUA_ENTRY_LOCK = """
local monitored_key = KEYS[1]
local traded_key = KEYS[2]
local symbol = ARGV[1]
if redis.call('SISMEMBER', monitored_key, symbol) == 1 then return 0 end
if redis.call('SISMEMBER', traded_key, symbol) == 1 then return 0 end
redis.call('SADD', monitored_key, symbol)
return 1
"""

LUA_EXIT_LOCK = """
local lock_key = KEYS[1]
if redis.call('EXISTS', lock_key) == 1 then return 0 end
redis.call('SET', lock_key, '1', 'EX', 60)
return 1
"""

class TradingClient:
    """
    ULTRA-ROBUST Trading Client.
    - DB-First Entry: Database record order se pehle banta hai.
    - Testing Mode: Hardcoded Quantity = 1.
    - Triple Layer: Memory, Redis Meta, aur DB ka integrated sync.
    - Logic: 1:5 Target / 1:1.5 Step Trailing SL.
    """
    def __init__(self, account):
        self.account = account
        self.acc_id = account.id
        self.username = account.user.username
        self.kite = get_kite(account)
        self.is_running = True
        
        # --- TESTING & RISK SETTINGS ---
        self.HARDCODED_QTY = 1      # TESTING: Only 1 share per trade
        self.REWARD_RATIO = 5.0     # 1:5 Target
        self.STEP_RATIO = 1.5       # 1:1.5 Trailing Step
        
        # Internal State
        self.open_trades = {}        
        self.pending_entries = {}    
        self.last_stream_id = '0-0'
        
        # Redis Persistence Keys
        today_str = datetime.now(IST).date().isoformat()
        self.monitored_key = f"monitored_symbols:{self.acc_id}"
        self.traded_key = f"traded_symbols:{self.acc_id}:{today_str}"
        self.active_meta_key = f"active_trades_meta:{self.acc_id}" # Triple Layer Store
        
        self._sync_all_layers()

    def _safe_decode(self, data):
        """Type-safe Redis parsing fix."""
        if isinstance(data, bytes): return data.decode()
        return str(data)

    def _sync_all_layers(self):
        """
        Integrated Sync: Database se trades load karta hai aur Redis Meta ke 
        saath cross-verify karta hai crash recovery ke liye.
        """
        self.open_trades = {}
        self.pending_entries = {}

        # 1. Database se active trades uthayein
        db_trades = AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY'])
        for t in db_trades:
            if t.status == 'OPEN':
                self.open_trades[t.symbol] = t
            else:
                self.pending_entries[t.symbol] = {'order_id': t.entry_order_id, 'candle_low': t.stop_loss}

        # 2. Redis Meta check karein (Agar DB slow hai toh Redis backup data use karega)
        redis_meta = redis_client.hgetall(self.active_meta_key)
        for sym_bytes, data_json in redis_meta.items():
            sym = self._safe_decode(sym_bytes)
            if sym not in self.open_trades and sym not in self.pending_entries:
                logger.warning(f"ALGO: {sym} found in Redis but missing in Memory Sync. Integrity check required.")
        
        logger.info(f"ALGO ({self.username}): Triple-Layer Sync complete. Active: {len(self.open_trades)}")

    def fetch_signals_from_stream(self):
        """Reads signals from Redis Stream pushed by WebSocket."""
        try:
            streams = redis_client.xread({'qualified_breakouts': self.last_stream_id}, count=50, block=100)
            if not streams: return
            for _, messages in streams:
                for mid, data in messages:
                    # Type-safe signal parsing
                    signal_data = {self._safe_decode(k): self._safe_decode(v) for k, v in data.items()}
                    self._handle_entry_signal(signal_data)
                    self.last_stream_id = mid
        except Exception as e:
            logger.error(f"ALGO: Stream Error: {e}")

    def _handle_entry_signal(self, data):
        """FIX: Create DB Record first, then Redis Meta, then place Broker Order."""
        symbol = data['symbol']
        trigger_price = float(data['trigger_price'])
        candle_low = float(data['candle_low'])
        
        if not bool(redis_client.eval(LUA_ENTRY_LOCK, 2, self.monitored_key, self.traded_key, symbol)):
            return

        try:
            # LAYER 1: Database Record Creation (Crucial Fix)
            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account, symbol=symbol, transaction_type='BUY',
                    entry_price=0, quantity=self.HARDCODED_QTY, status='PENDING_ENTRY', 
                    stop_loss=candle_low, strategy='PRECISION_TEST'
                )

            # LAYER 2: Redis Meta for crash resistance
            meta = {'sl': candle_low, 'qty': self.HARDCODED_QTY, 'db_id': trade.id, 'status': 'PLACING'}
            redis_client.hset(self.active_meta_key, symbol, json.dumps(meta))

            # LAYER 3: Broker Execution
            order_id = self.kite.place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type='BUY',
                quantity=self.HARDCODED_QTY, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET
            )

            # Update ID back to Layer 1 & 2
            trade.entry_order_id = order_id
            trade.save()
            
            self.pending_entries[symbol] = {'order_id': order_id, 'candle_low': candle_low}
            logger.info(f"ALGO ({self.username}): Trade Initialized for {symbol} (Qty: 1)")

        except Exception as e:
            logger.error(f"ALGO: Entry Failed for {symbol}: {e}")
            redis_client.srem(self.monitored_key, symbol)
            redis_client.hdel(self.active_meta_key, symbol)

    def reconcile_pending_entries(self):
        """Execution confirm karein aur SL/Target set karein."""
        if not self.pending_entries: return
        for symbol, data in list(self.pending_entries.items()):
            try:
                history = self.kite.order_history(data['order_id'])
                last = history[-1] if history else {}
                
                if last.get('status') == 'COMPLETE':
                    avg_p = last['average_price']
                    # Target Calculation (1:5)
                    target = avg_p + ((avg_p - data['candle_low']) * self.REWARD_RATIO)
                    
                    with transaction.atomic():
                        trade = AlgoTrade.objects.get(entry_order_id=data['order_id'])
                        trade.entry_price = avg_p
                        trade.target = target
                        trade.high_water_mark = avg_p
                        trade.status = 'OPEN'
                        trade.save()
                    
                    # Update Redis Meta Layer
                    meta = {'sl': data['candle_low'], 'target': target, 'entry': avg_p, 'qty': self.HARDCODED_QTY}
                    redis_client.hset(self.active_meta_key, symbol, json.dumps(meta))
                    
                    self.open_trades[symbol] = trade
                    self.pending_entries.pop(symbol)
                    redis_client.sadd(self.traded_key, symbol)
                    logger.info(f"ALGO: {symbol} confirmed at {avg_p}. Target: {target:.2f}")

                elif last.get('status') in ['REJECTED', 'CANCELLED']:
                    self.pending_entries.pop(symbol)
                    redis_client.hdel(self.active_meta_key, symbol)
                    redis_client.srem(self.monitored_key, symbol)
            except Exception: pass

    def monitor_active_exits(self):
        """LTP based monitoring with Step-Trailing SL."""
        if not self.open_trades: return
        symbols = list(self.open_trades.keys())
        raw_prices = redis_client.hmget('live_ohlc_hash', symbols)
        
        for i, symbol in enumerate(symbols):
            if not raw_prices[i]: continue
            
            # LTP Type-safe parsing
            price_data = json.loads(self._safe_decode(raw_prices[i]))
            ltp = float(price_data['ltp'])
            trade = self.open_trades[symbol]
            
            # Step Trailing Logic
            unit_risk = trade.entry_price - trade.stop_loss
            step_size = unit_risk * self.STEP_RATIO
            steps = int((ltp - trade.entry_price) / step_size)
            
            current_sl = trade.stop_loss
            if steps == 1: 
                current_sl = trade.entry_price # Trail to Cost
            elif steps >= 2: 
                current_sl = trade.entry_price + ((steps - 1) * step_size)

            reason = None
            if ltp >= trade.target: reason = "Target Hit"
            elif ltp <= current_sl: reason = f"Trailing SL Hit (@ {current_sl:.2f})"
            
            if reason: 
                self._execute_exit(trade, ltp, reason)

    def _execute_exit(self, trade, ltp, reason):
        """Atomic Exit: Prevents double order via LUA lock."""
        lock_key = f"exit_lock:{trade.id}"
        if not redis_client.set(lock_key, "1", nx=True, ex=60): return

        try:
            self.kite.place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=trade.symbol, transaction_type='SELL',
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS, 
                order_type=self.kite.ORDER_TYPE_MARKET
            )
            
            # 1. Update Redis First (Stop monitoring ASAP)
            redis_client.hdel(self.active_meta_key, trade.symbol)
            self.open_trades.pop(trade.symbol, None)
            
            # 2. Update DB Second (Final Record)
            with transaction.atomic():
                trade.status = 'CLOSED'
                trade.exit_price = ltp
                trade.exit_time = timezone.now()
                trade.pnl = (ltp - trade.entry_price) * trade.quantity
                trade.save()
            
            logger.info(f"ALGO ({self.username}): EXIT {trade.symbol} | {reason} | PnL: {trade.pnl:.2f}")
        except Exception as e:
            logger.error(f"ALGO: Exit Failed for {trade.symbol}: {e}")
            redis_client.delete(lock_key)

    def main_loop(self):
        """Integrated loop cycle."""
        while self.is_running:
            try:
                self.fetch_signals_from_stream()
                self.reconcile_pending_entries()
                self.monitor_active_exits()
                time.sleep(0.1) # Ultra-fast sub-second cycle
            except Exception as e:
                logger.error(f"ALGO: Main Loop Error: {e}")
                time.sleep(1)

class Command(BaseCommand):
    help = 'Starts the Integrated 3-Layer Optimized Algotrading Engine'

    def handle(self, *args, **options):
        active_clients = {}
        shutdown_event = threading.Event()

        def stop_engine(signum, frame):
            shutdown_event.set()
            for c in active_clients.values(): c.is_running = False

        signal.signal(signal.SIGINT, stop_engine)
        signal.signal(signal.SIGTERM, stop_engine)

        with ThreadPoolExecutor(max_workers=50) as executor:
            while not shutdown_event.is_set():
                # Dashboard se active accounts fetch karein
                accounts = Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
                active_account_ids = {a.id for a in accounts}

                for acc in accounts:
                    if acc.id not in active_clients:
                        client = TradingClient(acc)
                        executor.submit(client.main_loop)
                        active_clients[acc.id] = client

                # Deactivated accounts cleanup
                for acc_id in list(active_clients.keys()):
                    if acc_id not in active_account_ids:
                        active_clients[acc_id].is_running = False
                        active_clients.pop(acc_id)

                time.sleep(20)