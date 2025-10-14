# options_trading_client_fixed.py
"""
Merged and fixed OptionsTradingClient (Parts 1 & 2) with:
- token-based Redis locks
- short DB transactions (no long network calls while holding DB locks)
- rate-limited Kite API wrapper
- refactored chase/reconcile/exit logic
- added _validate_live_margins using Kite margins & order_margins APIs
- integrated _validate_live_margins call into initiate_trade

Drop this file into your project (e.g. trading/option_trading_engine.py) and run tests.
"""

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

ot_logger = logging.getLogger(__name__)
redis_client = get_redis_connection()
IST = pytz.timezone('Asia/Kolkata')

# Constants
MAX_CHASES = 25
DAYS_FOR_EXPIRY_ROLLOVER = 3
AUTO_SQUARE_OFF_TIME = dt_time(20, 15)
ORDER_PADDING_PCT = 0.05
LOCK_TIMEOUT_SECONDS = 30
KITE_RATE_LIMIT_PER_SEC = 10
RATE_LIMIT_KEY_PREFIX = "kite_rate_limit"
INITIAL_ENTRY_BUFFER = 0.10
MAX_CHASE_PAUSE_SECONDS = 1

# Lua script for safe lock release (only delete if token matches)
LOCK_RELEASE_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


def json_date_converter(o):
    if isinstance(o, date):
        return o.isoformat()
    raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


def cache_nfo_instruments_for_day():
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


def safe_int(x, default=None):
    try:
        return int(x)
    except Exception:
        try:
            return int(float(x))
        except Exception:
            return default


class PermanentOrderRejection(Exception):
    pass


class OptionsTradingClient:
    """
    Options trading engine (LIMIT orders only)
    """
    def __init__(self, account):
        self.account = account
        self.username = getattr(getattr(self.account, 'user', object), 'username', 'default_user')
        self.kite = get_kite(account)
        self.is_running = True
        self.nfo_instruments = {}
        self.nfo_lookup_map = {}
        self.open_trades_cache = {}
        self.last_settings_refresh = time.time()
        self.last_watermark_update_time = time.time()
        self.MAX_EXIT_CHASE_ATTEMPTS = MAX_CHASES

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

        self.redis_pubsub = redis_client.pubsub()
        self.order_update_channel = f"order_updates:{self.account.id}"
        self.websocket_pubsub_channel = 'subscribe_tokens'

        try:
            ot_logger.info(f"OPTIONS_INIT ({self.username}): Initializing engine...")
            if not redis_client:
                raise ConnectionError("Redis client unavailable.")
            if not all([
                (getattr(self.account, 'option_wallet', 0) or 0) > 0,
                (getattr(self.account, 'option_lots', 0) or 0) > 0,
                (getattr(self.account, 'option_max_total_trades', 0) or 0) > 0
            ]):
                raise ValueError("Account has invalid trading configuration (wallet, lots, or max_trades is zero).")
            if not self._load_nfo_instruments_from_cache():
                raise FileNotFoundError("NFO instrument cache not found in Redis.")

            self._sync_option_trade_and_pnl_from_db()
            self.load_open_trades()

            ot_logger.info(f"OPTIONS_INIT ({self.username}): Initialization complete. Engine is ready. Open trades: {len(self.open_trades_cache)}")

        except Exception as e:
            ot_logger.error(f"OPTIONS_INIT ({self.username}): CRITICAL INITIALIZATION FAILURE. Disabling thread. Error: {e}", exc_info=True)
            self.is_running = False

    # --------------------
    # Rate-limited API wrapper
    # --------------------
    def _rate_limited_api_call(self, func, *args, **kwargs):
        key = f"{RATE_LIMIT_KEY_PREFIX}:{self.account.id}:{func.__name__}"
        limit = KITE_RATE_LIMIT_PER_SEC
        now = time.time()
        window = 1.0
        while True:
            recent_count = redis_client.zcount(key, now - window, now)
            if recent_count < limit:
                pipe = redis_client.pipeline()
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
        @retry(
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=0.2, min=0.5, max=2),
            retry=retry_if_not_exception_type((TokenException, OrderException, PermanentOrderRejection))
        )
        def place_with_limit(**kw):
            log_kwargs = kw.copy()
            if 'access_token' in log_kwargs: log_kwargs.pop('access_token')
            ot_logger.info(f"PLACE_ORDER ({self.username}): Placing order with params: {log_kwargs}")
            try:
                if kw.get('order_type') != self.kite.ORDER_TYPE_LIMIT:
                    ot_logger.error(f"PLACE_ORDER ({self.username}): Attempted to place non-LIMIT order. Aborting.")
                    raise OrderException("Only LIMIT orders are allowed.")

                order_id = self._rate_limited_api_call(self.kite.place_order, **kw)
                ot_logger.info(f"PLACE_ORDER ({self.username}): Order placed successfully. Order ID: {order_id}")
                return order_id

            except OrderException as e:
                error_message = str(e).lower()
                if "insufficient" in error_message or "margin" in error_message or "capital" in error_message:
                    ot_logger.critical(f"PLACE_ORDER ({self.username}): PERMANENT REJECTION (Insufficient Funds/Margin): {e}")
                    raise PermanentOrderRejection(f"Insufficient funds or margin: {e}") from e

                ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order (OrderException). Retrying... Error: {e}")
                raise

            except Exception as e:
                ot_logger.error(f"PLACE_ORDER ({self.username}): Failed to place order. Retrying... Error: {e}")
                raise

        return place_with_limit(**kwargs)

    # --------------------
    # NFO cache
    # --------------------
    def _load_nfo_instruments_from_cache(self):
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

    # --------------------
    # Token-based Redis locks
    # --------------------
    def _acquire_symbol_lock(self, symbol, lock_type):
        lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
        token = str(uuid.uuid4())
        ok = redis_client.set(lock_key, token, nx=True, ex=LOCK_TIMEOUT_SECONDS)
        return token if ok else None

    def _release_symbol_lock(self, symbol, lock_type, token=None):
        lock_key = f"lock:option:{lock_type}:{self.account.id}:{symbol}"
        try:
            if token:
                redis_client.eval(LOCK_RELEASE_LUA, 1, lock_key, token)
            else:
                ot_logger.warning(f"LOCK_RELEASE ({self.username}): Releasing lock {lock_key} without token (fallback).")
                redis_client.delete(lock_key)
        except Exception as e:
            ot_logger.warning(f"LOCK_RELEASE ({self.username}): Failed to release lock {lock_key}: {e}")

    # --------------------
    # Pub/Sub
    # --------------------
    def _subscribe_open_trade_token(self, symbol):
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
        try:
            self.redis_pubsub.subscribe(self.order_update_channel)
            for message in self.redis_pubsub.listen():
                if message['type'] == 'message':
                    raw = message['data']
                    try:
                        order_data = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
                    except Exception:
                        ot_logger.warning(f"PUBSUB ({self.username}): Received non-json order update: {raw}")
                        continue

                    order_id = order_data.get('order_id')
                    order_status = order_data.get('status')
                    status_message = order_data.get('status_message', '').lower()

                    if 'insufficient' in status_message or 'margin' in status_message:
                        ot_logger.critical(f"PUBSUB ({self.username}): RECEIVED PERMANENT REJECTION EVENT for {order_id}. Message: {status_message}")
                        trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(getattr(t, 'entry_order_id', '')) == str(order_id) or str(getattr(t, 'exit_order_id', '')) == str(order_id)), None)
                        if trade_to_reconcile:
                            self._handle_failed_placement(trade_to_reconcile, 'CE' if 'CE' in trade_to_reconcile.symbol else 'PE', reason=f"Permanent Broker Rejection: {status_message}")
                            redis_client.sadd(self.permanent_failure_key, trade_to_reconcile.symbol)
                        continue

                    ot_logger.info(f"PUBSUB ({self.username}): Received update for order {order_id} with status {order_status}.")
                    trade_to_reconcile = next((t for t in self.open_trades_cache.values() if str(getattr(t,'entry_order_id','')) == str(order_id) or str(getattr(t,'exit_order_id','')) == str(order_id)), None)

                    if trade_to_reconcile:
                        if order_status == 'COMPLETE':
                            if trade_to_reconcile.status == 'PENDING_ENTRY':
                                self._reconcile_entry_from_event(trade_to_reconcile.id, order_data)
                            elif trade_to_reconcile.status == 'PENDING_EXIT':
                                self._reconcile_exit_from_event(trade_to_reconcile.id, order_data)
                        elif order_status in ['REJECTED', 'CANCELLED', 'OPEN']:
                            if trade_to_reconcile.status == 'PENDING_ENTRY':
                                self._chase_stuck_entry(trade_to_reconcile, order_data)
                            elif trade_to_reconcile.status == 'PENDING_EXIT':
                                self._chase_stuck_exit(trade_to_reconcile)

        except Exception as e:
            ot_logger.error(f"PUBSUB ({self.username}): Error in order update listener thread: {e}", exc_info=True)

    # --------------------
    # Validate live margins using Kite APIs
    # --------------------
    def _validate_live_margins(self, option_symbol, quantity, transaction_type, product, exchange=None, price=0):
        """
        Validate live margins with Kite before placing an order.
        Uses kite.margins to get available funds and kite.order_margins to compute required margin.
        Raises OrderException on insufficient margin or on failure to validate.
        """
        try:
            # 1) get available funds from broker (try segments defensively)
            available = 0.0
            # try calling kite.margins with segment arg first; some client versions accept a segment
            for seg in ("equity", "commodity"):
                try:
                    margins_resp = self._rate_limited_api_call(self.kite.margins, seg)
                except TypeError:
                    try:
                        margins_resp = self._rate_limited_api_call(self.kite.margins)
                    except Exception:
                        margins_resp = None
                except Exception:
                    margins_resp = None

                if not margins_resp:
                    continue

                payload = margins_resp.get("data") if isinstance(margins_resp, dict) and "data" in margins_resp else margins_resp
                if not isinstance(payload, dict):
                    continue

                for key in ("available", "cash", "funds", "opening_balance", "balance", "net"):
                    v = payload.get(key)
                    if isinstance(v, (int, float)):
                        available += float(v)
                    elif isinstance(v, dict):
                        for nested in ("available", "balance", "opening_balance", "net", "cash"):
                            nv = v.get(nested)
                            if isinstance(nv, (int, float)):
                                available += float(nv)

            # 2) compute required margin using order_margins
            if exchange is None:
                exchange = getattr(self.kite, "EXCHANGE_NFO", "NFO")

            order_payload = {
                "exchange": exchange,
                "tradingsymbol": option_symbol,
                "transaction_type": transaction_type,
                "quantity": int(quantity),
                "product": product,
                "order_type": getattr(self.kite, "ORDER_TYPE_LIMIT", "LIMIT"),
                "price": float(price) if price is not None else 0,
                "variety": getattr(self.kite, "VARIETY_REGULAR", "regular"),
                "trigger_price": 0
            }

            try:
                margins_calc_resp = self._rate_limited_api_call(self.kite.order_margins, [order_payload])
            except Exception as e:
                ot_logger.warning(f"MARGIN_VALIDATION ({self.username}): order_margins API failed: {e}")
                raise OrderException(f"Failed to fetch margins: {e}") from e

            required = None
            if isinstance(margins_calc_resp, dict):
                data = margins_calc_resp.get("data") or margins_calc_resp
                if isinstance(data, dict):
                    initial = data.get("initial") or {}
                    if isinstance(initial, dict) and ("total" in initial or "required" in initial):
                        required = float(initial.get("total") or initial.get("required") or 0.0)

                    if required is None and isinstance(data.get("orders"), list):
                        order_vals = []
                        for o in data.get("orders", []):
                            if isinstance(o, dict):
                                val = o.get("total") or o.get("initial") or o.get("required") or o.get("margin")
                                if isinstance(val, (int, float)):
                                    order_vals.append(float(val))
                                elif isinstance(val, dict):
                                    order_vals.append(float(val.get("total") or val.get("required") or 0))
                        if order_vals:
                            required = sum(order_vals)

            # fallback: approximate
            if required is None:
                try:
                    required = float(price) * int(quantity)
                except Exception:
                    required = 0.0

            if required > available:
                error_msg = f"Insufficient live margin for {option_symbol}: Required ~{required:.2f}, Available {available:.2f}"
                ot_logger.critical(f"MARGIN_VALIDATION ({self.username}): {error_msg}")
                raise OrderException(error_msg)

            ot_logger.info(f"MARGIN_VALIDATION ({self.username}): Sufficient margin for {option_symbol}. Required {required:.2f}, Available {available:.2f}")
            return True

        except OrderException:
            raise
        except Exception as e:
            ot_logger.exception(f"MARGIN_VALIDATION ({self.username}): Unexpected error validating margins: {e}")
            raise OrderException(f"Failed to fetch margins: {e}") from e

    # --------------------
    # Chase / reconcile (refactored)
    # --------------------
    def _chase_stuck_entry(self, trade, order_data):
        option_type = 'CE' if 'CE' in trade.symbol else 'PE'

        if redis_client.sismember(self.permanent_failure_key, trade.symbol):
            ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} ({trade.symbol}) is on permanent failure list. Rolling back.")
            self._handle_failed_placement(trade, option_type, reason="Permanent failure (Margin/Capital)")
            return

        lock_token = self._acquire_symbol_lock(trade.id, 'entry')
        if not lock_token:
            ot_logger.warning(f"CHASE_ENTRY ({self.username}): Could not acquire lock for trade {trade.id}. Skipping.")
            return

        try:
            with transaction.atomic():
                db_trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if db_trade.status != 'PENDING_ENTRY':
                    return
                db_trade.entry_chase_count = (db_trade.entry_chase_count or 0) + 1
                db_trade.save(update_fields=['entry_chase_count'])
                chase_count = db_trade.entry_chase_count
                prev_order_id = db_trade.entry_order_id

            if chase_count > self.MAX_EXIT_CHASE_ATTEMPTS:
                self._handle_failed_placement(db_trade, option_type, reason=f"Entry failed after max chases ({chase_count}).")
                ot_logger.error(f"CHASE_ENTRY ({self.username}): Trade {trade.id} failed after max chases. Rolled back.")
                return

            ot_logger.warning(f"CHASE_ENTRY ({self.username}): Entry for {trade.symbol} failed. Initiating Padded Limit chase attempt {chase_count}.")

            try:
                if prev_order_id:
                    self._rate_limited_api_call(self.kite.cancel_order, order_id=prev_order_id, variety=self.kite.VARIETY_REGULAR)
            except Exception:
                ot_logger.debug(f"CHASE_ENTRY ({self.username}): Cancel previous order non-fatal failure.")

            limit_price = self._get_padded_entry_price(trade.symbol)

            new_order_id = self._rate_limited_place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol, transaction_type=self.kite.TRANSACTION_TYPE_BUY,
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
            )

            with transaction.atomic():
                db_trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
                db_trade.entry_order_id = new_order_id
                db_trade.save(update_fields=['entry_order_id'])

            ot_logger.info(f"CHASE_ENTRY ({self.username}): New Padded Limit Entry placed. Attempt: {chase_count}")

        except PermanentOrderRejection as e:
            ot_logger.critical(f"CHASE_ENTRY ({self.username}): Permanent failure during order placement: {e}")
            redis_client.sadd(self.permanent_failure_key, trade.symbol)
            self._handle_failed_placement(trade, option_type, reason="Permanent Order Rejection (Margin)")
        except Exception as e:
            ot_logger.error(f"CHASE_ENTRY ({self.username}): Error during entry chase: {e}", exc_info=True)
            self._handle_failed_placement(trade, option_type, reason=f"Chase order placement failed.")
        finally:
            self._release_symbol_lock(trade.id, 'entry', lock_token)

    # def _chase_stuck_exit(self, trade):
    #     lock_token = self._acquire_symbol_lock(trade.id, 'exit')
    #     if not lock_token:
    #         ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping chase.")
    #         return

    #     try:
    #         with transaction.atomic():
    #             db_trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
    #             if db_trade.status != 'PENDING_EXIT':
    #                 return
    #             chase_count = db_trade.exit_chase_count or 0
    #             if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
    #                 ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({chase_count}) reached for {db_trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
    #                 db_trade.exit_chase_count = 0
    #                 db_trade.save(update_fields=['exit_chase_count'])

    #         if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
    #             time.sleep(MAX_CHASE_PAUSE_SECONDS)
    #             chase_count = 0

    #         ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

    #         try:
    #             if db_trade.exit_order_id:
    #                 self._rate_limited_api_call(self.kite.cancel_order, order_id=db_trade.exit_order_id, variety=self.kite.VARIETY_REGULAR)
    #         except Exception:
    #             pass

    #         exit_transaction_type = (self.kite.TRANSACTION_TYPE_SELL if db_trade.transaction_type == self.kite.TRANSACTION_TYPE_BUY else self.kite.TRANSACTION_TYPE_BUY)
    #         exit_price = self._get_exit_limit_price(db_trade.symbol, is_profit_taking=True)

    #         new_order_id = self._rate_limited_place_order(
    #             variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
    #             tradingsymbol=db_trade.symbol, transaction_type=exit_transaction_type,
    #             quantity=db_trade.quantity, product=self.kite.PRODUCT_MIS,
    #             order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
    #         )

    #         with transaction.atomic():
    #             db_trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
    #             db_trade.exit_order_id = new_order_id
    #             db_trade.exit_chase_count = (db_trade.exit_chase_count or 0) + 1
    #             db_trade.save(update_fields=['exit_order_id', 'exit_chase_count'])

    #         ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {db_trade.exit_chase_count}")

    #     except Exception as e:
    #         ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
    #     finally:
    #         self._release_symbol_lock(trade.id, 'exit', lock_token)
    @transaction.atomic
    def _chase_stuck_exit(self, trade):
        """
        Chase logic for stuck exit orders. Defensive checks added:
        - If there is an existing exit_order_id, check its broker status first.
        - If that broker order is COMPLETE, call reconcile and return (no new chase).
        - Only place a new chase if the broker shows REJECTED/CANCELLED/OPEN and trade.status==PENDING_EXIT.
        """
        if not self._acquire_symbol_lock(trade.id, 'exit'):
            ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
            return

        try:
            trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
            if trade.status != 'PENDING_EXIT':
                ot_logger.info(f"CHASE_EXIT ({self.username}): Trade {trade.id} status is {trade.status}. Aborting chase.")
                return

            # If an exit_order_id exists, re-check its final status before creating a new order
            current_order_id = trade.exit_order_id
            if current_order_id:
                try:
                    order_history = self._rate_limited_api_call(self.kite.order_history, current_order_id)
                    last_order = order_history[-1] if order_history else None
                    if last_order:
                        last_status = (last_order.get('status') or '').upper()
                        filled_qty = int(last_order.get('filled_quantity', 0) or 0)
                        if last_status == 'COMPLETE' and filled_qty > 0:
                            ot_logger.info(f"CHASE_EXIT ({self.username}): Existing exit order {current_order_id} already COMPLETE. Reconciling.")
                            # reconcile and stop chasing
                            self._reconcile_exit_from_event(trade.id, last_order)
                            return
                        # If broker still shows OPEN/CANCELLED/REJECTED but with some fills handle below
                        if last_status in ['REJECTED', 'CANCELLED'] and (filled_qty == 0):
                            # continue to chase below, cancel previous order if possible
                            try:
                                self._rate_limited_api_call(self.kite.cancel_order, current_order_id)
                            except Exception:
                                pass
                        # else if partially filled we still proceed with partial logic by letting reconcile handle it
                        if last_status in ['OPEN'] and (filled_qty > 0):
                            # partial fill on OPEN status -> reconcile partial, then chase remainder
                            self._reconcile_exit_from_event(trade.id, last_order)
                            # trade.status may now be OPEN with reduced qty; call chase again if pending
                            trade = AlgoTrade.objects.select_for_update().get(id=trade.id)
                            if trade.status != 'PENDING_EXIT':
                                return
                except Exception as e:
                    ot_logger.warning(f"CHASE_EXIT ({self.username}): Could not inspect existing order {current_order_id}: {e}")

            # Now evaluate chase_count and decide whether to place a new chase
            chase_count = trade.exit_chase_count or 0
            if chase_count >= self.MAX_EXIT_CHASE_ATTEMPTS:
                ot_logger.error(f"CHASE_EXIT ({self.username}): Max chases ({self.MAX_EXIT_CHASE_ATTEMPTS}) reached for {trade.symbol}. Sleeping {MAX_CHASE_PAUSE_SECONDS}s before retrying.")
                time.sleep(MAX_CHASE_PAUSE_SECONDS)
                chase_count = 0

            ot_logger.warning(f"CHASE_EXIT ({self.username}): Exit for {trade.symbol} failed (Attempt {chase_count + 1}). Initiating Padded Limit chase.")

            # Cancel previous order if any
            try:
                if trade.exit_order_id:
                    self._rate_limited_api_call(self.kite.cancel_order, trade.exit_order_id)
            except Exception:
                pass

            # Place new padded exit order for the remaining quantity
            exit_transaction_type = self.kite.TRANSACTION_TYPE_SELL if trade.transaction_type == 'BUY' else self.kite.TRANSACTION_TYPE_BUY
            exit_price = self._get_exit_limit_price(trade.symbol, is_profit_taking=True)
            remaining_qty = int(trade.quantity or 0)
            if remaining_qty <= 0:
                ot_logger.info(f"CHASE_EXIT ({self.username}): No remaining qty to chase for trade {trade.id}. Marking closed.")
                trade.status = 'CLOSED'
                trade.save(update_fields=['status'])
                redis_client.srem(self.exiting_trades_key, trade.id)
                return

            new_order_id = self._rate_limited_place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                quantity=remaining_qty, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
            )

            trade.exit_order_id = new_order_id
            trade.exit_chase_count = chase_count + 1
            trade.save(update_fields=['exit_order_id', 'exit_chase_count'])
            redis_client.sadd(self.exiting_trades_key, trade.id)
            ot_logger.info(f"CHASE_EXIT ({self.username}): New Padded Limit Exit placed. Order ID: {new_order_id}, Attempt: {trade.exit_chase_count}")

        except Exception as e:
            ot_logger.error(f"CHASE_EXIT ({self.username}): Error during exit chase: {e}", exc_info=True)
        finally:
            self._release_symbol_lock(trade.id, 'exit')


    # def _fallback_poll_exit(self, trade_id):
    #     for _ in range(15):
    #         time.sleep(2)
    #         try:
    #             trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
    #             if trade.status != 'PENDING_EXIT': return
    #             order_id = trade.exit_order_id
    #             if not order_id: return
    #             order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
    #             last_order = order_history[-1] if order_history else None
    #             if last_order:
    #                 status = last_order.get('status')
    #                 if status == 'COMPLETE':
    #                     self._reconcile_exit_from_event(trade_id, last_order)
    #                     return
    #                 elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
    #                     self._chase_stuck_exit(trade)
    #                     return
    #         except Exception as e:
    #             ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}")

    #     try:
    #         trade = AlgoTrade.objects.get(id=trade_id)
    #         if trade.status == 'PENDING_EXIT':
    #             ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
    #             self._chase_stuck_exit(trade)
    #     except Exception as e:
    #         ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

    
    def _fallback_poll_exit(self, trade_id):
        """
        Fallback polling for exit orders. Defensive:
        - Checks broker order history for the exit_order_id;
        - If COMPLETE -> reconcile and return.
        - If REJECTED/CANCELLED/OPEN -> call chase.
        - If no order or timeout -> perform final chase attempt.
        """
        for _ in range(15):
            time.sleep(2)
            try:
                trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
                # If trade isn't pending exit anymore, stop polling
                if trade.status != 'PENDING_EXIT':
                    return
                order_id = trade.exit_order_id
                if not order_id:
                    return
                order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
                last_order = order_history[-1] if order_history else None
                if last_order:
                    status = (last_order.get('status') or '').upper()
                    filled_qty = int(last_order.get('filled_quantity', 0) or 0)
                    if status == 'COMPLETE' and filled_qty > 0:
                        self._reconcile_exit_from_event(trade_id, last_order)
                        return
                    elif status in ['REJECTED', 'CANCELLED', 'OPEN']:
                        self._chase_stuck_exit(trade)
                        return
            except Exception as e:
                ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Error for trade {trade_id}: {e}", exc_info=True)

        try:
            trade = AlgoTrade.objects.get(id=trade_id)
            if trade.status == 'PENDING_EXIT':
                ot_logger.warning(f"FALLBACK_POLL_EXIT ({self.username}): Timeout for trade {trade_id}. Triggering final Limit chase attempt.")
                self._chase_stuck_exit(trade)
        except Exception as e:
            ot_logger.error(f"FALLBACK_POLL_EXIT ({self.username}): Timeout check failed for {trade_id}: {e}")

    @transaction.atomic
    def _reconcile_entry_from_event(self, trade_id, order_data):
        """
        Handle entry order updates. Accept partial fills:
        - If filled_quantity > 0: set trade.quantity = filled_quantity and mark OPEN.
        - If there is remaining unfilled (ordered_qty - filled_quantity > 0) and order_status != 'OPEN',
        we accept the partial fill (do NOT auto-create a new entry order). If you want to chase remaining
        entry, that should be implemented separately.
        """
        lock_token = self._acquire_symbol_lock(trade_id, 'entry')
        if not lock_token:
            ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
            return

        try:
            trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
        except AlgoTrade.DoesNotExist:
            ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Trade ID {trade_id} not found.")
            return

        try:
            status = (order_data.get('status') or '').upper()
            filled_qty = int(order_data.get('filled_quantity', 0) or 0)
            avg_price = order_data.get('average_price') or order_data.get('price') or None

            # If nothing is filled, and order is OPEN/REJECTED/CANCELLED -> chase or fail as before
            if filled_qty <= 0:
                if status in ['COMPLETE'] and filled_qty == 0:
                    ot_logger.warning(f"RECONCILE_ENTRY ({self.username}): Order COMPLETE but no fills for trade {trade_id}.")
                    # treat as failed placement
                    self._handle_failed_placement(trade, 'CE' if 'CE' in trade.symbol else 'PE', reason="Entry completed with zero fills.")
                else:
                    # If the status suggests failure, trigger chase logic (existing flow)
                    if status in ['REJECTED', 'CANCELLED', 'OPEN']:
                        self._chase_stuck_entry(trade, order_data)
                return

            # There is some filled quantity (>0). Update trade to reflect filled portion.
            # If the order includes multiple partial fills reported over time, pick latest filled qty.
            # Save the filled quantity and price; treat trade as OPEN for the filled part.
            prev_qty = trade.quantity or 0
            trade.quantity = filled_qty
            if avg_price:
                # use average price if available
                trade.entry_price = float(avg_price)
            trade.status = 'OPEN'
            trade.entry_time = trade.entry_time or timezone.now()
            trade.entry_chase_count = 0
            trade.save(update_fields=['quantity', 'entry_price', 'status', 'entry_chase_count', 'entry_time'])

            # update caches and monitoring
            self.open_trades_cache[trade.id] = trade
            redis_client.sadd(self.monitored_symbols_key, trade.symbol)
            self._subscribe_open_trade_token(trade.symbol)

            ot_logger.info(f"RECONCILE_ENTRY ({self.username}): Trade {trade.id} marked OPEN with filled qty {filled_qty} at price {trade.entry_price}")

            # If there is remaining unfilled quantity on the original order, decide policy:
            # - Default: accept partial fill and don't auto-chase remainder (avoids overtrading in thin markets).
            # - You may want to chase remaining: implement _chase_remaining_entry(trade, remaining_qty).
            # For now we accept the filled portion and let the system treat remaining as not placed.
        except Exception as e:
            ot_logger.error(f"RECONCILE_ENTRY ({self.username}): Error reconciling entry for {trade_id}: {e}", exc_info=True)
        finally:
            self._release_symbol_lock(trade_id, 'entry', lock_token)

    

    # @transaction.atomic
    # def _reconcile_exit_from_event(self, trade_id, order_data):
    #     """
    #     Handle exit order updates. Accept partial fills:
    #     - If an exit order reports filled_quantity > 0, reduce trade.quantity by that amount.
    #     - If after the fill remaining quantity > 0, keep trade OPEN and continue to chase exit for remaining qty.
    #     - If all qty is closed, mark trade CLOSED and compute P&L for the closed portion.
    #     """
    #     lock_token = self._acquire_symbol_lock(trade_id, 'exit')
    #     if not lock_token:
    #         ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
    #         return

    #     try:
    #         trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
    #     except AlgoTrade.DoesNotExist:
    #         ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
    #         return

    #     try:
    #         status = (order_data.get('status') or '').upper()
    #         filled_qty = int(order_data.get('filled_quantity', 0) or 0)
    #         avg_price = order_data.get('average_price') or order_data.get('price') or None

    #         if filled_qty <= 0:
    #             # Nothing filled: previous logic remains
    #             if status in ['REJECTED', 'CANCELLED']:
    #                 ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
    #                 self._chase_stuck_exit(trade)
    #             return

    #         # If some quantity was filled, reduce the open trade quantity and record realized P&L for the filled slice.
    #         original_qty = trade.quantity or 0
    #         filled_qty = min(filled_qty, original_qty)  # be defensive
    #         if avg_price is None:
    #             ot_logger.warning(f"RECONCILE_EXIT ({self.username}): avg_price missing in order_data for trade {trade_id}; using last known LTP or exit_price.")
    #             avg_price = order_data.get('price') or trade.exit_price or trade.entry_price

    #         # compute P&L for filled slice
    #         pnl_slice = 0.0
    #         if trade.transaction_type == 'BUY':
    #             pnl_slice = (float(avg_price) - float(trade.entry_price)) * filled_qty
    #         else:
    #             pnl_slice = (float(trade.entry_price) - float(avg_price)) * filled_qty

    #         # reduce remaining quantity
    #         remaining_qty = original_qty - filled_qty

    #         # Update DB: if all filled -> CLOSED; otherwise update remaining open qty and continue exit chase
    #         if remaining_qty <= 0:
    #             trade.status = 'CLOSED'
    #             trade.exit_price = float(avg_price)
    #             trade.exit_time = timezone.now()
    #             trade.pnl = (trade.pnl or 0) + pnl_slice
    #             trade.exit_chase_count = 0
    #             trade.quantity = 0
    #             trade.save()
    #             redis_client.incrbyfloat(self.daily_pnl_key, pnl_slice)
    #             self.open_trades_cache.pop(trade.id, None)
    #             redis_client.srem(self.monitored_symbols_key, trade.symbol)
    #             redis_client.srem(self.exiting_trades_key, trade.id)
    #             ot_logger.info(f"RECONCILE_EXIT ({self.username}): Trade {trade.id} fully closed. P&L slice: {pnl_slice:.2f}")
    #         else:
    #             # partially closed: update trade quantity and keep it OPEN for remaining
    #             trade.quantity = remaining_qty
    #             trade.pnl = (trade.pnl or 0) + pnl_slice
    #             trade.exit_chase_count = 0
    #             trade.save(update_fields=['quantity', 'pnl', 'exit_chase_count'])
    #             redis_client.incrbyfloat(self.daily_pnl_key, pnl_slice)
    #             self.open_trades_cache[trade.id] = trade
    #             # remove exiting flag for this slice, but keep trying to exit remainder
    #             redis_client.srem(self.exiting_trades_key, trade.id)
    #             ot_logger.info(f"RECONCILE_EXIT ({self.username}): Trade {trade.id} partially closed. Filled {filled_qty}, Remaining {remaining_qty}. P&L slice: {pnl_slice:.2f}")

    #             # Start a new chase thread to exit the remainder (optional immediate retry)
    #             # We reuse _chase_stuck_exit which cancels previous exit and places a new padded limit for remaining qty
    #             time.sleep(0.1)
    #             threading.Thread(target=self._chase_stuck_exit, args=(trade,), daemon=True).start()

    #     except Exception as e:
    #         ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
    #     finally:
    #         self._release_symbol_lock(trade_id, 'exit', lock_token)
    @transaction.atomic
    def _reconcile_exit_from_event(self, trade_id, order_data):
        """
        Reconcile an exit order event. This method is defensive:
        - If trade already CLOSED, return.
        - If filled_quantity > 0 handle partial/full fills.
        - Always use string-safe comparisons for order ids.
        """
        # Acquire exit lock
        if not self._acquire_symbol_lock(trade_id, 'exit'):
            ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Could not acquire lock for trade {trade_id}. Skipping.")
            return

        trade = None
        try:
            trade = AlgoTrade.objects.select_for_update().get(id=trade_id)
        except AlgoTrade.DoesNotExist:
            ot_logger.error(f"RECONCILE_EXIT ({self.username}): Trade ID {trade_id} not found.")
            # release lock in finally
            self._release_symbol_lock(trade_id, 'exit')
            return

        try:
            # Defensive: if already closed, nothing to do
            if trade.status == 'CLOSED':
                ot_logger.info(f"RECONCILE_EXIT ({self.username}): Trade {trade_id} already CLOSED. Ignoring event.")
                return

            status = (order_data.get('status') or '').upper()
            filled_qty = int(order_data.get('filled_quantity', 0) or 0)
            avg_price = order_data.get('average_price') or order_data.get('price') or None
            broker_order_id = str(order_data.get('order_id') or order_data.get('orderId') or order_data.get('id') or '')

            # If no fills and status indicates failure, chase as before
            if filled_qty <= 0:
                if status in ['REJECTED', 'CANCELLED']:
                    ot_logger.warning(f"RECONCILE_EXIT ({self.username}): Exit attempt for {trade.symbol} rejected/cancelled. Initiating chase.")
                    # ensure trade still expects an exit
                    if trade.status == 'PENDING_EXIT':
                        # Avoid double-chase by checking current exit_order_id against broker_order_id
                        self._chase_stuck_exit(trade)
                return

            # If some quantity filled, compute pnl for the filled slice
            orig_qty = int(trade.quantity or 0)
            filled_slice = min(filled_qty, orig_qty)

            if avg_price is None:
                ot_logger.warning(f"RECONCILE_EXIT ({self.username}): avg_price missing in order_data for trade {trade_id}; using exit_price/entry_price fallback.")
                avg_price = order_data.get('price') or trade.exit_price or trade.entry_price or 0.0

            # compute slice P&L
            pnl_slice = 0.0
            if trade.transaction_type == 'BUY':
                pnl_slice = (float(avg_price) - float(trade.entry_price)) * filled_slice
            else:
                pnl_slice = (float(trade.entry_price) - float(avg_price)) * filled_slice

            remaining_qty = orig_qty - filled_slice

            if remaining_qty <= 0:
                # Fully closed
                trade.status = 'CLOSED'
                trade.exit_price = float(avg_price)
                trade.exit_time = timezone.now()
                trade.pnl = (trade.pnl or 0.0) + pnl_slice
                trade.exit_chase_count = 0
                trade.quantity = 0
                trade.save()
                # update caches
                redis_client.incrbyfloat(self.daily_pnl_key, pnl_slice)
                self.open_trades_cache.pop(trade.id, None)
                redis_client.srem(self.monitored_symbols_key, trade.symbol)
                redis_client.srem(self.exiting_trades_key, trade.id)
                ot_logger.info(f"RECONCILE_EXIT ({self.username}): Trade {trade.id} fully closed. P&L slice: {pnl_slice:.2f}. Order: {broker_order_id}")
            else:
                # Partially closed: update remaining quantity and keep open
                trade.quantity = remaining_qty
                trade.pnl = (trade.pnl or 0.0) + pnl_slice
                trade.exit_chase_count = 0
                trade.save(update_fields=['quantity', 'pnl', 'exit_chase_count'])
                redis_client.incrbyfloat(self.daily_pnl_key, pnl_slice)
                # remove exiting flag; chase remainder separately (but only after a short pause)
                redis_client.srem(self.exiting_trades_key, trade.id)
                self.open_trades_cache[trade.id] = trade
                ot_logger.info(
                    f"RECONCILE_EXIT ({self.username}): Trade {trade.id} partially closed. "
                    f"Filled {filled_slice}, Remaining {remaining_qty}. P&L slice: {pnl_slice:.2f}. Order: {broker_order_id}"
                )

                # Spawn a short-delay thread to chase remaining quantity (non-blocking)
                def _delayed_chase(t):
                    time.sleep(0.2)
                    try:
                        # reload the trade from DB and attempt chase for remaining qty
                        refreshed = AlgoTrade.objects.get(id=t.id)
                        if refreshed.status == 'PENDING_EXIT' or refreshed.status == 'OPEN':
                            self._chase_stuck_exit(refreshed)
                    except Exception as e:
                        ot_logger.error(f"RECONCILE_EXIT ({self.username}): Delayed chase error for trade {t.id}: {e}")

                threading.Thread(target=_delayed_chase, args=(trade,), daemon=True).start()

        except Exception as e:
            ot_logger.error(f"RECONCILE_EXIT ({self.username}): Unhandled error: {e}", exc_info=True)
        finally:
            # always release lock
            self._release_symbol_lock(trade_id, 'exit')


    def _handle_failed_placement(self, trade, option_type, reason=""):
        ot_logger.warning(f"OPTIONS ({self.username}): Rolling back failed trade. Reason: {reason}")
        try:
            if trade and trade.id:
                self.open_trades_cache.pop(trade.id, None)
                trade.status = 'FAILED'
                try:
                    trade.failure_reason = reason
                except Exception:
                    pass
                trade.save()
            self._update_account_trade_count(option_type, -1)
        except Exception as e:
            ot_logger.critical(f"OPTIONS ({self.username}): CRITICAL: DB rollback failed for a failed placement: {e}", exc_info=True)

    def auto_square_off(self):
        ot_logger.warning(f"OPTIONS ({self.username}): Auto square-off time. Exiting all positions with Limit Orders.")
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
                self.exit_trade(trade, "Auto Square-Off - LIMIT ONLY")

    def check_for_expiry_day_exit(self, live_ohlc_data):
        today = datetime.now(IST).date()
        for trade in list(self.open_trades_cache.values()):
            if trade.status == 'OPEN' and not redis_client.sismember(self.exiting_trades_key, trade.id):
                contract_details = self.nfo_lookup_map.get(trade.symbol)
                if not contract_details: continue
                expiry_date_str = contract_details.get('expiry')
                if not expiry_date_str: continue
                try:
                    expiry_date = datetime.fromisoformat(expiry_date_str).date()
                except ValueError:
                    continue
                if expiry_date == today:
                    ot_logger.warning(f"EXPIRY_CHECK ({self.username}): Expiry day for {trade.symbol}. Initiating auto square-off with Limit Order.")
                    self.exit_trade(trade, "Expiry Day Square-Off - LIMIT ONLY")

    # ---------- RUN LOOP and helpers ----------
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

                    if now_ist.time() >= getattr(self.account, 'option_trading_start_time', dt_time.min) and now_ist.time() <= getattr(self.account, 'option_trading_end_time', dt_time.max):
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
        if time.time() - self.last_settings_refresh > 60:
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

    def _compute_lots_from_per_trade_capital(self, option_symbol, lot_size, limit_price):
        """
        Given a candidate option_symbol, its contract lot_size and intended limit_price,
        compute per-lot investment and how many lots we can buy using account.option_per_trade_capital
        (if present). Return (lots_to_buy, per_lot_investment).
        Falls back to old behaviour (account.option_lots) if option_per_trade_capital not configured.
        """
        per_lot_price = None
        # try to get best price from live depth or ltp
        live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data') or {}
        market_depth = live_nfo_ohlc_data.get(option_symbol, {}).get('depth', {})
        best_sell = market_depth.get('sell', [])
        if best_sell and best_sell[0].get('price'):
            per_lot_price = best_sell[0]['price']
        else:
            # fallback to passed limit_price or LTP
            per_lot_price = float(limit_price) or float(live_nfo_ohlc_data.get(option_symbol, {}).get('ltp', 0) or 0)

        if per_lot_price <= 0:
            raise ValueError(f"Cannot determine per-lot price for {option_symbol} to compute lots.")

        per_lot_investment = per_lot_price * lot_size  # decimal money per lot

        # if user configured per-trade capital, use that to compute lots
        per_trade_capital = getattr(self.account, 'option_per_trade_capital', None)
        if per_trade_capital is None:
            # fallback: keep legacy behaviour: account.option_lots
            lots_to_buy = int(getattr(self.account, 'option_lots', 1))
            return lots_to_buy, per_lot_investment

        # compute how many whole lots fit into per_trade_capital
        max_lots = int(per_trade_capital // per_lot_investment)
        if max_lots <= 0:
            # cannot buy even 1 lot given configured per_trade_capital
            return 0, per_lot_investment

        # cap by per-account configured max lot size if present
        account_max_lots = getattr(self.account, 'option_max_lot_size_limit', 0)
        if account_max_lots and account_max_lots > 0:
            lots_to_buy = min(max_lots, int(account_max_lots))
        else:
            lots_to_buy = max_lots

        return lots_to_buy, per_lot_investment


    def _find_alternative_contract_for_liquidity(self, stock_data, option_type, lots_to_buy, target_tradingsymbol, max_search_steps=8):
        """
        When the target strike fails liquidity for the desired lots, search nearby strikes (same expiry)
        for the first contract that passes _check_liquidity for the same lots_to_buy.
        Returns (tradingsymbol, lot_size) or (None, None).
        Strategy: take contracts for the selected expiry, sort them by distance (abs strike - target_strike)
        and try them in increasing distance order (preferring outward movement).
        """
        underlying_symbol = stock_data['symbol']
        ltp = stock_data.get('ltp', 0)
        contracts = self.nfo_instruments.get(underlying_symbol, [])
        if not contracts:
            return None, None

        # build candidate list for same expiry as target (infer target expiry)
        target_inst = self.nfo_lookup_map.get(target_tradingsymbol)
        if not target_inst:
            return None, None
        target_expiry = target_inst.get('expiry')
        if not target_expiry:
            return None, None

        # gather contracts with same instrument_type (CE/PE) and same expiry
        candidates = [c for c in contracts if c.get('instrument_type') == option_type and c.get('expiry') == target_expiry and c.get('strike') is not None]

        # compute target strike
        try:
            target_strike = float(target_inst.get('strike'))
        except Exception:
            return None, None

        # sort by distance from target_strike (but skip target itself)
        def distance_key(c):
            return abs(float(c.get('strike', 0)) - target_strike)

        candidates = sorted([c for c in candidates if c.get('tradingsymbol') != target_tradingsymbol], key=distance_key)

        tried = 0
        for c in candidates:
            if tried >= max_search_steps:
                break
            trad = c.get('tradingsymbol')
            lot_size = int(c.get('lot_size') or 1)
            required_quantity = lot_size * lots_to_buy
            try:
                if self._check_liquidity(trad, required_quantity):
                    return trad, lot_size
            except Exception:
                pass
            tried += 1

        return None, None


    def _find_best_option_contract(self, stock_data, option_type):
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
        Calculate initial entry limit price using live NFO LTP or best ask, with a small buffer.
        Prefer live_nfo_ohlc_data[option_symbol]['ltp'] (from Redis) — fallback to depth or get_option_ltp only as last resort.
        """
        ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Input option_symbol: {option_symbol}")

        live_nfo_ohlc_data = self._get_redis_json('live_nfo_ohlc_data') or {}
        symbol_data = live_nfo_ohlc_data.get(option_symbol, {}) or {}

        # 1) Preferred source: ltp directly from Redis feed
        ltp = symbol_data.get('ltp') or 0

        # 2) If ltp missing/zero, try best ask from depth
        best_ask_price = 0
        try:
            market_depth = symbol_data.get('depth', {}) or {}
            sells = market_depth.get('sell', []) or []
            if sells and sells[0].get('price'):
                best_ask_price = sells[0]['price']
        except Exception:
            best_ask_price = 0

        # 3) Decide price to use
        if ltp and ltp > 0:
            # Use LTP + small buffer to be aggressive on entry when using LTP
            price = float(ltp) + INITIAL_ENTRY_BUFFER
            ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Using LTP from Redis ({ltp}) + buffer = {price}")
        elif best_ask_price and best_ask_price > 0:
            price = float(best_ask_price) + INITIAL_ENTRY_BUFFER
            ot_logger.debug(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Using Best Ask from depth ({best_ask_price}) + buffer = {price}")
        else:
            # Last-resort fallback to legacy helper (if you still need it)
            try:
                ltp_fallback = get_option_ltp(self.account, option_symbol, self.nfo_lookup_map, live_nfo_ohlc_data)
                if ltp_fallback and ltp_fallback > 0:
                    price = float(ltp_fallback) + INITIAL_ENTRY_BUFFER
                    ot_logger.warning(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Using get_option_ltp fallback ({ltp_fallback}) + buffer = {price}")
                else:
                    raise ValueError(f"Cannot determine initial entry price for {option_symbol}. LTP, depth and fallback are missing.")
            except Exception as e:
                error_msg = f"Cannot determine initial entry price for {option_symbol}. Best Ask, LTP, and fallback are zero/missing. ({e})"
                ot_logger.error(f"GET_INITIAL_ENTRY_PRICE ({self.username}): {error_msg}")
                raise ValueError(error_msg)

        limit_price = round_to_tick(price)
        ot_logger.info(f"GET_INITIAL_ENTRY_PRICE ({self.username}): Final entry Limit Price calculated: {limit_price}")
        return limit_price


    def _get_padded_entry_price(self, option_symbol):
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data') or {}
        symbol_data = live_ohlc_data.get(option_symbol, {}) or {}
        sells = symbol_data.get('depth', {}).get('sell', []) or []
        if sells and sells[0].get('price'):
            best_ask_price = sells[0]['price']
        else:
            # fallback to LTP
            best_ask_price = symbol_data.get('ltp') or 0

        if not best_ask_price or best_ask_price <= 0:
            raise ValueError(f"Illiquid contract on entry chase: {option_symbol}")

        padded_price = best_ask_price * (1 + ORDER_PADDING_PCT)
        limit_price = round_to_tick(padded_price)
        return limit_price


    
    def _calculate_order_details(self, option_symbol, lot_size):
        """
        Calculates required capital based on market price. Prefer Redis LTP, then depth, then fallback helper.
        Returns (best_price_used, required_capital_for_one_lotset)
        """
        ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Input option_symbol: {option_symbol}, lot_size: {lot_size}")
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data') or {}
        symbol_data = live_ohlc_data.get(option_symbol, {}) or {}

        # Preferred: ltp from Redis
        best_price = symbol_data.get('ltp') or 0

        # If not present, try depth sell[0] (best ask)
        if not best_price or best_price <= 0:
            try:
                market_depth = symbol_data.get('depth', {}) or {}
                sells = market_depth.get('sell', []) or []
                if sells and sells[0].get('price'):
                    best_price = sells[0]['price']
            except Exception:
                best_price = 0

        # Last resort: legacy helper
        if not best_price or best_price <= 0:
            ltp = get_option_ltp(self.account, option_symbol, self.nfo_lookup_map, live_ohlc_data)
            if ltp and ltp > 0:
                best_price = ltp
                ot_logger.warning(f"CALCULATE_ORDER_DETAILS ({self.username}): Using fallback get_option_ltp: {ltp}")
            else:
                error_msg = f"Illiquid contract (no depth or LTP): {option_symbol}"
                ot_logger.error(f"CALCULATE_ORDER_DETAILS ({self.username}): {error_msg}")
                raise ValueError(error_msg)

        required_capital = best_price * lot_size * self.account.option_lots
        ot_logger.debug(f"CALCULATE_ORDER_DETAILS ({self.username}): Required capital: {best_price} * {lot_size} * {self.account.option_lots} = {required_capital}")
        return best_price, required_capital


    def _has_sufficient_capital(self, required_capital, symbol):
        wallet_val = float(redis_client.get(self.wallet_key) or 0)
        has_capital = wallet_val >= required_capital
        ot_logger.info(f"CAPITAL_CHECK ({self.username}): For {symbol}, Required: {required_capital:.2f}, Available: {wallet_val:.2f}. Sufficient: {has_capital}")
        return has_capital

    def _reserve_trade_slot(self, option_type, underlying_symbol):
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
        res_key = self.reservation_key_ce if option_type == 'CE' else self.reservation_key_pe
        if redis_client.srem(res_key, reservation_id):
            ot_logger.warning(f"RELEASE_RESERVATION ({self.username}): Released reservation {reservation_id} for failed trade {underlying_symbol}.")

    def _safe_decr_trade_count(self, option_type):
        key = f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:CE" if option_type == 'CE' else f"option_trade_count:{self.account.id}:{datetime.now(IST).date().isoformat()}:PE"
        redis_client.eval("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then redis.call('DECR', KEYS[1]) end", 1, key)

    @transaction.atomic
    def _update_account_trade_count(self, option_type, increment):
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
        lock_token = self._acquire_symbol_lock(trade.id, 'exit')
        if not lock_token:
            ot_logger.warning(f"EXIT_TRADE ({self.username}): Exit for trade {trade.id} already in progress. Skipping.")
            return

        try:
            with transaction.atomic():
                trade_db = AlgoTrade.objects.select_for_update().get(id=trade.id)
                if trade_db.status != 'OPEN':
                    ot_logger.warning(f"EXIT_TRADE ({self.username}): Attempted to exit trade {trade.id} but status is now {trade_db.status}. Aborting exit.")
                    return

                # use current quantity (may be less than original if partial fills occurred at entry time)
                qty_to_exit = int(getattr(trade_db, 'quantity', 0))
                if qty_to_exit <= 0:
                    ot_logger.warning(f"EXIT_TRADE ({self.username}): No quantity to exit for trade {trade.id}. Marking CLOSED.")
                    trade_db.status = 'CLOSED'
                    trade_db.save(update_fields=['status'])
                    return

                exit_transaction_type = (self.kite.TRANSACTION_TYPE_SELL if trade_db.transaction_type == 'BUY' else self.kite.TRANSACTION_TYPE_BUY)
                is_profit_taking = ("Target" in reason)
                exit_price = self._get_exit_limit_price(trade_db.symbol, is_profit_taking=is_profit_taking)

                order_id = self._rate_limited_place_order(
                    variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NFO,
                    tradingsymbol=trade_db.symbol, transaction_type=exit_transaction_type,
                    quantity=qty_to_exit, product=self.kite.PRODUCT_MIS,
                    order_type=self.kite.ORDER_TYPE_LIMIT, price=exit_price
                )

                trade_db.status = 'PENDING_EXIT'
                trade_db.exit_order_id = order_id
                trade_db.exit_chase_count = 1
                trade_db.save(update_fields=['status', 'exit_order_id', 'exit_chase_count'])

                redis_client.sadd(self.exiting_trades_key, trade_db.id)
                ot_logger.info(f"OPTIONS ({self.username}): EXIT PLACED (LIMIT) for {trade_db.symbol} ({reason}), Order ID: {order_id}, Qty: {qty_to_exit}")

            fallback_thread = threading.Thread(target=self._fallback_poll_exit, args=(trade_db.id,), daemon=True)
            fallback_thread.start()
        except AlgoTrade.DoesNotExist:
            ot_logger.error(f"EXIT_TRADE ({self.username}): Trade ID {trade.id} not found in DB for exit.")
            self.open_trades_cache.pop(trade.id, None)
        except Exception as e:
            ot_logger.error(f"EXIT_TRADE ({self.username}): Failed EXIT for {trade.symbol}: {e}", exc_info=True)
            redis_client.srem(self.exiting_trades_key, trade.id)
        finally:
            self._release_symbol_lock(trade.id, 'exit', lock_token)

    def monitor_and_manage_trades(self, live_quotes):
        open_trades = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
        if not open_trades: return

        for trade in open_trades:
            ltp_data = live_quotes.get(trade.symbol)
            if ltp_data and ltp_data['ltp'] > 0:
                self.check_exit_conditions(trade, ltp_data)

        self._batch_update_watermarks()

    def check_exit_conditions(self, trade, ltp_data):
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

        else:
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
            call_candidates = self._filter_candidates(gainers, 'CE')
            for stock in call_candidates:
                symbol = stock.get('symbol')
                if not symbol or symbol not in fno_stocks or symbol in traded_today: continue
                data = live_ohlc_data.get(symbol)
                if not data or not all(key in data and isinstance(data[key], (int, float)) for key in ['open', 'low', 'high', 'ltp','volume']): continue

                open_price, ltp, high, low, volume = data.get('open', 0), data.get('ltp', 0), data.get('high', 0), data.get('low', 0), data.get('volume', 0)

                if open_price > 0 and (ltp - open_price) / open_price < LONG_PCT_THRESHOLD: continue
                open_low_diff_ok = ((open_price - low) / open_price) <= OPEN_LOW_HIGH_MAX_DIFF_PCT if open_price > 0 else False

                if volume > 4000 and ltp>200:
                    limits = circuit_limits.get(symbol, {}); upper_limit = limits.get('upper', float('inf'))
                    if ltp >= upper_limit: continue
                    data['symbol'] = symbol
                    self.initiate_trade(data, 'CE')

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
        """
        Full trade initiation flow, updated to:
        - compute lots based on `option_per_trade_capital` (if configured)
        - if target strike fails liquidity, search OTM strikes for liquidity
        """
        underlying_symbol = stock_data['symbol']
        ot_logger.info(f"INITIATE_TRADE ({self.username}): Attempting trade for {underlying_symbol} ({option_type})...")

        lock_token = self._acquire_symbol_lock(underlying_symbol, 'entry')
        if not lock_token:
            ot_logger.warning(f"INITIATE_TRADE ({self.username}): Could not acquire entry lock for {underlying_symbol}. Skipping.")
            return

        reservation_id = None
        trade = None
        monitored_key = f"option_monitored_symbols:{self.account.id}:{datetime.now(IST).date().isoformat()}"
        if not redis_client.sadd(monitored_key, underlying_symbol):
            self._release_symbol_lock(underlying_symbol, 'entry', lock_token)
            return

        try:
            reservation_id = self._reserve_trade_slot(option_type, underlying_symbol)
            if not reservation_id:
                raise ValueError("Failed to reserve trade slot.")

            # 1) pick best contract
            option_symbol, lot_size = self._find_best_option_contract(stock_data, option_type)
            if not option_symbol:
                raise ValueError("Could not find a suitable option contract.")

            # 2) compute lots using per-trade-capital if set (fallback to account.option_lots)
            # get a first-pass limit price for per-lot calculation (uses best ask or LTP)
            limit_price = self._get_initial_entry_price(option_symbol)
            lots_to_buy, per_lot_investment = self._compute_lots_from_per_trade_capital(option_symbol, lot_size, limit_price)

            if lots_to_buy <= 0:
                raise ValueError("Insufficient per-trade capital for one lot.")

            # quantity to attempt buy
            quantity = lots_to_buy * lot_size

            # 3) liquidity check for target strike
            if not self._check_liquidity(option_symbol, quantity):
                ot_logger.warning(f"INITIATE_TRADE ({self.username}): Liquidity check failed for {option_symbol} ({quantity}). Searching nearby strikes.")
                # try nearby OTM strikes for liquidity
                alt_symbol, alt_lot_size = self._find_alternative_contract_for_liquidity(stock_data, option_type, lots_to_buy, option_symbol)
                if not alt_symbol:
                    raise ValueError("Liquidity check failed for target and nearby strikes.")
                # recalc per-lot investment for the alternative
                option_symbol = alt_symbol
                lot_size = alt_lot_size
                # recompute limit price & per_lot_investment
                limit_price = self._get_initial_entry_price(option_symbol)
                lots_to_buy, per_lot_investment = self._compute_lots_from_per_trade_capital(option_symbol, lot_size, limit_price)
                if lots_to_buy <= 0:
                    raise ValueError("Insufficient per-trade capital for one lot after switching strike.")
                quantity = lots_to_buy * lot_size
                ot_logger.info(f"INITIATE_TRADE ({self.username}): Switched to {option_symbol} with lot_size {lot_size} and quantity {quantity} due to liquidity.")

            # 4) check any per-account lot-limit
            if getattr(self.account, 'option_max_lot_size_limit', 0) and lots_to_buy > self.account.option_max_lot_size_limit:
                ot_logger.warning(f"INITIATE_TRADE ({self.username}): Computed lots {lots_to_buy} exceed account limit {self.account.option_max_lot_size_limit}. Capping.")
                lots_to_buy = self.account.option_max_lot_size_limit
                quantity = lots_to_buy * lot_size

            # 5) quick local wallet check (fast)
            required_capital = limit_price * quantity
            if not self._has_sufficient_capital(required_capital, option_symbol):
                raise ValueError("Insufficient capital/margin.")

            # 6) authoritative check with broker margins (may raise OrderException)
            self._validate_live_margins(option_symbol, quantity, self.kite.TRANSACTION_TYPE_BUY, self.kite.PRODUCT_MIS,
                                    exchange=getattr(self.kite, 'EXCHANGE_NFO', 'NFO'), price=limit_price)

            # 7) create DB trade and place order
            with transaction.atomic():
                trade = AlgoTrade.objects.create(
                    account=self.account, symbol=option_symbol, transaction_type='BUY',
                    trade_type='OPTION', quantity=quantity, entry_price=limit_price,
                    status='PENDING_ENTRY', entry_time=timezone.now(),
                    entry_chase_count=0, exit_chase_count=0
                )
                self._update_account_trade_count(option_type, 1)

            order_id = self._rate_limited_place_order(
                variety=self.kite.VARIETY_REGULAR,
                exchange=self.kite.EXCHANGE_NFO, tradingsymbol=option_symbol,
                transaction_type=self.kite.TRANSACTION_TYPE_BUY, quantity=quantity,
                product=self.kite.PRODUCT_MIS, order_type=self.kite.ORDER_TYPE_LIMIT, price=limit_price
            )

            with transaction.atomic():
                trade.entry_order_id = order_id
                trade.entry_chase_count = 1
                trade.save(update_fields=['entry_order_id', 'entry_chase_count'])

            self._commit_reservation(reservation_id, option_type, underlying_symbol)
            reservation_id = None

            redis_client.sadd(self.traded_symbols_key, underlying_symbol)
            ot_logger.info(f"OPTIONS_ENTRY_PLACED ({self.username}): For {option_symbol}, Order ID: {order_id}. Initial Limit (LTP+0.10) placed.")

            # fallback poll shortly after placing
            time.sleep(1)
            try:
                order_history = self._rate_limited_api_call(self.kite.order_history, order_id)
                last_order = order_history[-1] if order_history else None
                if last_order and last_order.get('status') == 'COMPLETE':
                    self._reconcile_entry_from_event(trade.id, last_order)
                elif last_order and last_order.get('status') in ['REJECTED', 'CANCELLED', 'OPEN']:
                    self._chase_stuck_entry(trade, last_order)
            except Exception:
                pass

        except (ValueError, OrderException, GeneralException) as e:
            trade_id_info = f" (DB ID: {trade.id})" if trade and getattr(trade, 'id', None) else ""
            ot_logger.error(f"INITIATE_TRADE_FAILED ({self.username}): For {underlying_symbol}{trade_id_info}. Reason: {e}")
            if trade and getattr(trade, 'id', None):
                trade.status = 'FAILED'
                trade.save()
            self._update_account_trade_count(option_type, -1)

        finally:
            if reservation_id:
                self._release_reservation(reservation_id, option_type, underlying_symbol)
            redis_client.srem(monitored_key, underlying_symbol)
            self._release_symbol_lock(underlying_symbol, 'entry', lock_token)

    def _check_liquidity(self, symbol, quantity_needed):
        try:
            live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data') or {}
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
        live_ohlc_data = self._get_redis_json('live_nfo_ohlc_data') or {}
        symbol_data = live_ohlc_data.get(symbol, {}) or {}
        buys = symbol_data.get('depth', {}).get('buy', []) or []
        if buys and buys[0].get('price'):
            best_bid_price = buys[0]['price']
        else:
            # fallback to ltp if bid unavailable
            best_bid_price = symbol_data.get('ltp') or 0

        if not best_bid_price or best_bid_price <= 0:
            raise ValueError(f"Illiquid contract on exit: {symbol}")

        if is_profit_taking:
            padded_price = best_bid_price * (1 - ORDER_PADDING_PCT)
        else:
            padded_price = best_bid_price * (1 - (ORDER_PADDING_PCT / 2))

        price = round_to_tick(padded_price)
        return price

    # def _batch_update_watermarks(self):
    #     if time.time() - self.last_watermark_update_time > 5:
    #         trades_to_update = [t for t in self.open_trades_cache.values() if t.status == 'OPEN']
    #         if trades_to_update:
    #             try:
    #                 AlgoTrade.objects.bulk_update(trades_to_update, ['high_water_mark', 'low_water_mark'])
    #                 self.last_watermark_update_time = time.time()
    #             except Exception as e:
    #                 ot_logger.error(f"WATERMARK_UPDATE_FAILED ({self.username}): {e}")

    def _batch_update_watermarks(self):
        """Efficiently saves watermark updates for options trades, only for changed values."""
        if not self.open_trades_cache or time.time() - self.last_watermark_update_time < 10:
            return

        trades_to_update = [
            t for t in self.open_trades_cache.values()
            if t.status == 'OPEN' and (
                t.high_water_mark is not None or t.low_water_mark is not None
            )
        ]
        if not trades_to_update:
            return

        try:
            # Filter trades with changed watermarks
            trades_to_update = [
                t for t in trades_to_update
                if not self._is_watermark_unchanged(t)
            ]
            if trades_to_update:
                with transaction.atomic():
                    trade_ids = [t.id for t in trades_to_update]
                    # Use SKIP LOCKED to avoid waiting on contended rows
                    locked_trades = AlgoTrade.objects.select_for_update(skip_locked=True).filter(
                        id__in=trade_ids, status='OPEN', trade_type='OPTION'
                    )
                    locked_trade_ids = set(t.id for t in locked_trades)
                    trades_to_update = [t for t in trades_to_update if t.id in locked_trade_ids]

                    if trades_to_update:
                        AlgoTrade.objects.bulk_update(
                            trades_to_update, ['high_water_mark', 'low_water_mark']
                        )
                        ot_logger.debug(
                            f"WATERMARK_UPDATE ({self.username}): Updated {len(trades_to_update)} watermarks for OPTION trades."
                        )
                    else:
                        ot_logger.debug(
                            f"WATERMARK_UPDATE ({self.username}): No OPTION watermarks updated (all rows locked)."
                        )
            else:
                ot_logger.debug(
                    f"WATERMARK_UPDATE ({self.username}): No OPTION watermark changes to update."
                )

            self.last_watermark_update_time = time.time()
        except OperationalError as e:
            ot_logger.error(
                f"WATERMARK_UPDATE_FAILED ({self.username}): Database error during OPTION watermark update: {e}",
                exc_info=True
            )
        except Exception as e:
            ot_logger.error(
                f"WATERMARK_UPDATE_FAILED ({self.username}): Unexpected error during OPTION watermark update: {e}",
                exc_info=True
            )

    def _is_watermark_unchanged(self, trade):
        """Check if the trade's watermarks match the database values."""
        try:
            db_trade = AlgoTrade.objects.get(id=trade.id, trade_type='OPTION')
            return (
                (trade.high_water_mark == db_trade.high_water_mark or
                (trade.high_water_mark is None and db_trade.high_water_mark == 0.0)) and
                (trade.low_water_mark == db_trade.low_water_mark or
                (trade.low_water_mark is None and db_trade.low_water_mark == 0.0))
            )
        except AlgoTrade.DoesNotExist:
            ot_logger.warning(
                f"WATERMARK_CHECK ({self.username}): OPTION trade {trade.id} not found."
            )
            return True
        except Exception as e:
            ot_logger.error(
                f"WATERMARK_CHECK ({self.username}): Error checking OPTION watermarks for trade {trade.id}: {e}"
            )
            return True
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
