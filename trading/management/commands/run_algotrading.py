import logging
import threading
import time
import json
import redis
import math
import pytz
from datetime import date, datetime
from django.core.management.base import BaseCommand
from django.db import transaction
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection
from django.conf import settings
from django.utils import timezone
from tenacity import retry, stop_after_attempt, wait_exponential
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

# --- Global state ---
running_client_threads = {}
master_lock = threading.Lock()


def is_trading_window_open(account):
    """Return True if IST now is within account's trading window and weekday."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    open_ = (
        account.trading_start_time <= now.time() <= account.trading_end_time
        and now.weekday() < 5
    )
    logger.debug(f"[{account.user.username}] Trading window check: now={now.time()} "
                 f"start={account.trading_start_time} end={account.trading_end_time} open={open_}")
    return open_


class TradingClient:
    SETTINGS_REFRESH_INTERVAL = 120  # seconds

    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self._last_settings_refresh = 0
        self._reset_day = None

        today = date.today()
        uid = account.id

        # Redis keys
        self.gainer_watchlist_key = f"watchlist:gainer:{uid}"
        self.loser_watchlist_key  = f"watchlist:loser:{uid}"
        self.exiting_trades_key    = f"exiting_trades:{uid}"
        self.monitored_symbols_key = f"monitored_symbols:{uid}"
        self.traded_symbols_key    = f"traded_symbols:{uid}:{today}"
        self.trade_count_keys = {
            'BUY':   f"trade_count:{uid}:{today}:BUY",
            'SELL':  f"trade_count:{uid}:{today}:SELL",
            'TOTAL': f"trade_count:{uid}:{today}:TOTAL",
        }

        # Load circuit limits once
        try:
            raw = redis_client.get('circuit_limits')
            self.circuit_limits = json.loads(raw) if raw else {}
            logger.info(f"[{account.user.username}] Loaded {len(self.circuit_limits)} circuit limits")
        except Exception as e:
            logger.error(f"[{account.user.username}] Failed loading circuit limits: {e}")
            self.circuit_limits = {}

    def _refresh_settings(self):
        """Reload account settings from DB at most every SETTINGS_REFRESH_INTERVAL."""
        now = time.time()
        if now - self._last_settings_refresh > self.SETTINGS_REFRESH_INTERVAL:
            self.account.refresh_from_db()
            self._last_settings_refresh = now
            logger.debug(f"[{self.account.user.username}] Settings refreshed from DB")

    def daily_reset(self):
        """Reset all per-day Redis keys once when date changes."""
        today = date.today()
        if self._reset_day != today:
            keys = [
                self.gainer_watchlist_key,
                self.loser_watchlist_key,
                self.exiting_trades_key,
                self.monitored_symbols_key,
                self.traded_symbols_key,
                *self.trade_count_keys.values()
            ]
            redis_client.delete(*keys)
            self._reset_day = today
            logger.info(f"[{self.account.user.username}] Daily reset performed, cleared {len(keys)} keys")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential())
    def get_trade_count(self, ttype):
        raw = redis_client.get(self.trade_count_keys[ttype])
        val = int(raw) if raw else 0
        logger.debug(f"[{self.account.user.username}] get_trade_count({ttype}) = {val}")
        return val

    @retry(stop=stop_after_attempt(3), wait=wait_exponential())
    def increment_trade_count(self, ttype):
        """Atomically increment TOTAL and specific type; enforce limits."""
        pipe = redis_client.pipeline()
        pipe.incr(self.trade_count_keys['TOTAL'])
        pipe.incr(self.trade_count_keys[ttype])
        # ensure keys expire end-of-day
        for key in (self.trade_count_keys['TOTAL'], self.trade_count_keys[ttype]):
            pipe.expire(key, 86400)
        total, specific, *_ = pipe.execute()
        logger.debug(f"[{self.account.user.username}] After incr: TOTAL={total}, {ttype}={specific}")

        # enforce total limit
        if total > self.account.max_total_trades_per_day:
            redis_client.decr(self.trade_count_keys['TOTAL'])
            redis_client.decr(self.trade_count_keys[ttype])
            logger.warning(f"[{self.account.user.username}] Total trade limit exceeded; rollback")
            return False
        # enforce buy/sell limit
        if ttype == 'BUY' and specific > self.account.max_buy_trades_per_day:
            redis_client.decr(self.trade_count_keys['TOTAL'])
            redis_client.decr(self.trade_count_keys['BUY'])
            logger.warning(f"[{self.account.user.username}] Buy trade limit exceeded; rollback")
            return False
        if ttype == 'SELL' and specific > self.account.max_sell_trades_per_day:
            redis_client.decr(self.trade_count_keys['TOTAL'])
            redis_client.decr(self.trade_count_keys['SELL'])
            logger.warning(f"[{self.account.user.username}] Sell trade limit exceeded; rollback")
            return False

        return True

    def wait_until(self, target_time):
        """Block until IST hits target_time or weekend arrives."""
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5:
                logger.info(f"[{self.account.user.username}] Weekend reached, aborting wait_until")
                return False
            if now.time() >= target_time:
                logger.info(f"[{self.account.user.username}] Reached target_time={target_time}")
                return True
            time.sleep(0.1)
        return False

    def update_watchlist(self):
        """Launch both short and long watchlist updaters."""
        self.daily_reset()
        logger.info(f"[{self.account.user.username}] Starting watchlist updater threads")
        threading.Thread(target=self.populate_short_watchlist, daemon=True).start()
        threading.Thread(target=self.populate_long_watchlist, daemon=True).start()

    def populate_short_watchlist(self):
        if not self.wait_until(self.account.short_entry_start_time):
            return
        logger.info(f"[{self.account.user.username}] populate_short_watchlist started")
        while self.is_running:
            try:
                self._refresh_settings()
                if self.get_trade_count('SELL') >= self.account.max_sell_trades_per_day:
                    logger.info(f"[{self.account.user.username}] Max SELL reached; clearing watchlist")
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(60)
                    continue

                raw = redis_client.get('top_losers')
                losers = json.loads(raw or "[]")
                logger.debug(f"[{self.account.user.username}] top_losers count={len(losers)}")

                # threshold filtering
                cands = [l for l in losers if l['change'] <= self.account.loser_change_threshold][:self.account.top_n_candidates]
                logger.debug(f"[{self.account.user.username}] initial loser candidates={len(cands)}")

                if self.account.use_sector_filter:
                    sectors = json.loads(redis_client.get('bottom_sectors') or "[]")
                    falling = {s['sector'] for s in sectors[:self.account.top_n_sectors]}
                    logger.debug(f"[{self.account.user.username}] falling sectors={falling}")
                    cands = [l for l in cands if l.get('sector') in falling]
                    logger.debug(f"[{self.account.user.username}] after sector filter candidates={len(cands)}")

                pipe = redis_client.pipeline()
                for stk in cands:
                    pipe.hset(self.loser_watchlist_key, stk['symbol'], json.dumps(stk))
                pipe.execute()
                logger.info(f"[{self.account.user.username}] populated {len(cands)} losers into watchlist")
                time.sleep(15)
            except Exception as e:
                logger.error(f"[{self.account.user.username}] populate_short_watchlist error: {e}")
                time.sleep(1)

    def populate_long_watchlist(self):
        if not self.wait_until(self.account.long_entry_start_time):
            return
        logger.info(f"[{self.account.user.username}] populate_long_watchlist started")
        while self.is_running:
            try:
                self._refresh_settings()
                if self.get_trade_count('BUY') >= self.account.max_buy_trades_per_day:
                    logger.info(f"[{self.account.user.username}] Max BUY reached; clearing watchlist")
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(60)
                    continue

                raw = redis_client.get('top_gainers')
                gainers = json.loads(raw or "[]")
                logger.debug(f"[{self.account.user.username}] top_gainers count={len(gainers)}")

                cands = [g for g in gainers if g['change'] >= self.account.gainer_change_threshold][:self.account.top_n_candidates]
                logger.debug(f"[{self.account.user.username}] initial gainer candidates={len(cands)}")

                if self.account.use_sector_filter:
                    sectors = json.loads(redis_client.get('top_sectors') or "[]")
                    gaining = {s['sector'] for s in sectors[:self.account.top_n_sectors]}
                    logger.debug(f"[{self.account.user.username}] gaining sectors={gaining}")
                    cands = [g for g in cands if g.get('sector') in gaining]
                    logger.debug(f"[{self.account.user.username}] after sector filter candidates={len(cands)}")

                pipe = redis_client.pipeline()
                for stk in cands:
                    pipe.hset(self.gainer_watchlist_key, stk['symbol'], json.dumps(stk))
                pipe.execute()
                logger.info(f"[{self.account.user.username}] populated {len(cands)} gainers into watchlist")
                time.sleep(15)
            except Exception as e:
                logger.error(f"[{self.account.user.username}] populate_long_watchlist error: {e}")
                time.sleep(1)

    def check_for_breakouts(self, ticks, instrument_map, traded_today, counts):
        """Check ticks against watchlists, place entry orders on breakouts."""
        with self.lock:
            total = counts.get('BUY', 0) + counts.get('SELL', 0)
            logger.debug(f"[{self.account.user.username}] check_for_breakouts total_trades={total}")
            if total >= self.account.max_total_trades_per_day:
                logger.info(f"[{self.account.user.username}] reached total trade limit, skipping breakouts")
                return

            for t in ticks:
                sym = instrument_map.get(str(t['instrument_token']), {}).get('symbol')
                if not sym or sym in traded_today:
                    continue

                # BUY path
                if counts.get('BUY', 0) < self.account.max_buy_trades_per_day:
                    raw = redis_client.hget(self.gainer_watchlist_key, sym)
                    if raw:
                        data = json.loads(raw)
                        if t['last_price'] >= data['day_high']:
                            limits = self.circuit_limits.get(sym, {})
                            if t['last_price'] < limits.get('upper', float('inf')):
                                if self.increment_trade_count('BUY'):
                                    logger.info(f"[{self.account.user.username}] BREAKOUT BUY {sym}")
                                    self.place_algo_trade(data, 'BUY')
                                    redis_client.hdel(self.gainer_watchlist_key, sym)
                # SELL path
                if counts.get('SELL', 0) < self.account.max_sell_trades_per_day:
                    raw = redis_client.hget(self.loser_watchlist_key, sym)
                    if raw:
                        data = json.loads(raw)
                        if t['last_price'] <= data['day_low']:
                            limits = self.circuit_limits.get(sym, {})
                            if t['last_price'] > limits.get('lower', -float('inf')):
                                if self.increment_trade_count('SELL'):
                                    logger.info(f"[{self.account.user.username}] BREAKOUT SELL {sym}")
                                    self.place_algo_trade(data, 'SELL')
                                    redis_client.hdel(self.loser_watchlist_key, sym)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential())
    def place_order_with_retry(self, **kw):
        logger.debug(f"[{self.account.user.username}] place_order_with_retry args={kw}")
        return self.kite.place_order(**kw)

    def place_algo_trade(self, stock, txn_type):
        """Create AlgoTrade and place market order immediately."""
        sym = stock['symbol']
        ltp = stock['ltp']
        qty = math.floor(self.account.algotrading_capital / ltp)
        if qty <= 0:
            logger.warning(f"[{self.account.user.username}] insufficient capital for {sym}")
            return

        idx_sym, idx_price = None, None
        if self.account.use_index_exit:
            idx_sym = settings.STOCK_INDEX_MAPPING.get(sym)
            if idx_sym:
                try:
                    full = f"NSE:{idx_sym}"
                    q = self.kite.quote(full)
                    idx_price = q[full]['last_price']
                except Exception as e:
                    logger.warning(f"[{self.account.user.username}] index fetch error: {e}")
                    idx_sym = None

        oid = self.place_order_with_retry(
            variety=self.kite.VARIETY_REGULAR,
            exchange=self.kite.EXCHANGE_NSE,
            tradingsymbol=sym,
            transaction_type=txn_type,
            quantity=qty,
            product=self.kite.PRODUCT_MIS,
            order_type=self.kite.ORDER_TYPE_MARKET,
        )
        logger.info(f"[{self.account.user.username}] placed ENTRY {txn_type} {sym} qty={qty} order_id={oid}")

        AlgoTrade.objects.create(
            account=self.account,
            symbol=sym,
            transaction_type=txn_type,
            entry_price=ltp,
            quantity=qty,
            entry_order_id=oid,
            status='PENDING_ENTRY',
            index_symbol=idx_sym,
            index_at_entry=idx_price,
        )

        redis_client.sadd(self.traded_symbols_key, sym)
        redis_client.expire(self.traded_symbols_key, 86400)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential())
    def get_open_trades(self):
        return AlgoTrade.objects.filter(account=self.account, status='OPEN')

    def monitor_trades(self, ticks, instrument_map):
        """Check open trades for exit conditions (stock/index-based)."""
        open_trades = self.get_open_trades()
        exiting = set(redis_client.smembers(self.exiting_trades_key))
        for trade in open_trades:
            if str(trade.id) in exiting:
                continue

            # stock exit
            sym = trade.symbol
            stock_tick = next((t for t in ticks
                               if instrument_map.get(str(t['instrument_token']), {}).get('symbol') == sym), None)
            if stock_tick:
                self._monitor_exit(trade, stock_tick['last_price'], is_index=False)

            # index exit
            if self.account.use_index_exit and trade.index_symbol:
                idx_tick = next((t for t in ticks
                                 if instrument_map.get(str(t['instrument_token']), {}).get('symbol') == trade.index_symbol), None)
                if idx_tick:
                    self._monitor_exit(trade, idx_tick['last_price'], is_index=True)

    def _monitor_exit(self, trade, price, is_index):
        """Update watermarks and evaluate exit triggers."""
        txn = trade.transaction_type
        # update watermarks
        if txn == 'BUY':
            if is_index:
                trade.index_high_water_mark = max(trade.index_high_water_mark or price, price)
            else:
                trade.high_water_mark = max(trade.high_water_mark or price, price)
        else:  # SELL
            if is_index:
                trade.index_low_water_mark = min(trade.index_low_water_mark or price, price)
            else:
                trade.low_water_mark = min(trade.low_water_mark or price, price)
        trade.save()

        # choose percentages & entry
        if is_index:
            tp = self.account.index_target_percentage
            sl = self.account.index_stoploss_percentage
            tsl = self.account.index_trailing_stoploss_percentage
            entry = trade.index_at_entry
            hwm = trade.index_high_water_mark
            lwm = trade.index_low_water_mark
        else:
            tp = self.account.algotrading_target_percentage
            sl = self.account.algotrading_stoploss_percentage
            tsl = self.account.algotrading_trailing_stoploss_percentage
            entry = trade.entry_price
            hwm = trade.high_water_mark
            lwm = trade.low_water_mark

        reason = None
        if txn == 'BUY':
            if price >= entry * (1 + tp/100):
                reason = "Target Hit"
            elif price <= entry * (1 - sl/100):
                reason = "Stop Loss Hit"
            elif price <= hwm * (1 - tsl/100):
                reason = "Trailing SL Hit"
        else:  # SELL
            if price <= entry * (1 - tp/100):
                reason = "Target Hit"
            elif price >= entry * (1 + sl/100):
                reason = "Stop Loss Hit"
            elif price >= lwm * (1 + tsl/100):
                reason = "Trailing SL Hit"

        if reason:
            logger.info(f"[{self.account.user.username}] EXIT triggered for {trade.symbol}, reason={reason}")
            self.exit_trade(trade)

    def exit_trade(self, trade):
        """Place exit order and mark PENDING_EXIT."""
        redis_client.sadd(self.exiting_trades_key, trade.id)
        lock = f"exit_lock:{trade.id}"
        if redis_client.set(lock, "1", nx=True, ex=60):
            txn = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            oid = self.place_order_with_retry(
                variety=self.kite.VARIETY_REGULAR,
                exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=trade.symbol,
                transaction_type=txn,
                quantity=trade.quantity,
                product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET,
            )
            trade.status = 'PENDING_EXIT'
            trade.exit_order_id = oid
            trade.save()
            logger.info(f"[{self.account.user.username}] placed EXIT {txn} {trade.symbol} qty={trade.quantity} order_id={oid}")

    @transaction.atomic
    def reconcile_trades(self):
        """Reconcile PENDING_ENTRY and PENDING_EXIT trades via Kite order_history."""
        logger.debug(f"[{self.account.user.username}] reconcile_trades start")
        # Entries
        for t in AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY'):
            hist = self.kite.order_history(t.entry_order_id) or []
            if not hist:
                continue
            last = hist[-1]
            if last['status'] == 'COMPLETE':
                t.status = 'OPEN'
                t.entry_price = last['average_price']
                t.high_water_mark = t.entry_price
                t.low_water_mark  = t.entry_price
                if t.index_at_entry:
                    t.index_high_water_mark = t.index_at_entry
                    t.index_low_water_mark  = t.index_at_entry
                t.save()
                redis_client.sadd(self.monitored_symbols_key, t.symbol)
                if t.index_symbol:
                    redis_client.sadd(self.monitored_symbols_key, t.index_symbol)
                logger.info(f"[{self.account.user.username}] ENTRY RECONCILED for {t.symbol}")
            elif last['status'] in ['REJECTED', 'CANCELLED']:
                t.status = 'FAILED'
                t.save()
                logger.warning(f"[{self.account.user.username}] ENTRY FAILED for {t.symbol}")

        # Exits
        for t in AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT'):
            hist = self.kite.order_history(t.exit_order_id) or []
            if not hist:
                continue
            last = hist[-1]
            if last['status'] == 'COMPLETE':
                t.status = 'CLOSED'
                t.exit_price = last['average_price']
                t.exit_time = timezone.now()
                if t.transaction_type == 'BUY':
                    t.pnl = (t.exit_price - t.entry_price) * t.quantity
                else:
                    t.pnl = (t.entry_price - t.exit_price) * t.quantity
                t.save()
                redis_client.srem(self.exiting_trades_key, t.id)
                redis_client.srem(self.monitored_symbols_key, t.symbol)
                if t.index_symbol:
                    redis_client.srem(self.monitored_symbols_key, t.index_symbol)
                logger.info(f"[{self.account.user.username}] EXIT RECONCILED for {t.symbol}")
            elif last['status'] in ['REJECTED', 'CANCELLED']:
                t.status = 'OPEN'
                t.exit_order_id = None
                t.save()
                logger.warning(f"[{self.account.user.username}] EXIT REJECTED/CANCELLED for {t.symbol}")
        logger.debug(f"[{self.account.user.username}] reconcile_trades end")

    def run(self):
        logger.info(f"[{self.account.user.username}] TradingClient.run started")
        self.daily_reset()
        threading.Thread(target=self.update_watchlist, daemon=True).start()
        while self.is_running:
            if is_trading_window_open(self.account):
                self.reconcile_trades()
            time.sleep(1)
        logger.info(f"[{self.account.user.username}] TradingClient.run stopping")


def master_tick_listener():
    logger.info("Master tick listener starting")
    pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
    pubsub.subscribe('ticks_channel')
    instrument_map = json.loads(redis_client.get('instrument_map') or "{}")
    while True:
        msg = pubsub.get_message()
        if msg and msg['type'] == 'message':
            ticks = json.loads(msg['data'])
            with master_lock:
                clients = list(running_client_threads.values())
                pipe = redis_client.pipeline()
                today = date.today()
                for c in clients:
                    inst = c['instance']
                    pipe.hkeys(inst.gainer_watchlist_key)
                    pipe.hkeys(inst.loser_watchlist_key)
                    pipe.smembers(inst.monitored_symbols_key)
                    pipe.get(f"trade_count:{inst.account.id}:{today}:BUY")
                    pipe.get(f"trade_count:{inst.account.id}:{today}:SELL")
                    pipe.smembers(f"traded_symbols:{inst.account.id}:{today}")
                res = pipe.execute()

                for i, c in enumerate(clients):
                    inst = c['instance']
                    acc_id = inst.account.id
                    watched = set(res[i*6] + res[i*6+1] + list(res[i*6+2]))
                    counts  = {'BUY': int(res[i*6+3] or 0), 'SELL': int(res[i*6+4] or 0)}
                    traded  = set(res[i*6+5])
                    relevant = [t for t in ticks
                                if instrument_map.get(str(t['instrument_token']), {}).get('symbol') in watched]

                    if relevant and is_trading_window_open(inst.account):
                        inst.check_for_breakouts(relevant, instrument_map, traded, counts)
                        inst.monitor_trades(relevant, instrument_map)
        time.sleep(0.1)


class Command(BaseCommand):
    help = "Starts the Multi-Tenant Algotrading Engine"

    def handle(self, *args, **options):
        logger.info("Command.handle starting")
        threading.Thread(target=master_tick_listener, daemon=True).start()

        with ThreadPoolExecutor(max_workers=100) as exe:
            while True:
                with master_lock:
                    active = Account.objects.filter(
                        is_algotrading_active=True,
                        access_token__isnull=False
                    ).exclude(access_token='')
                    active_ids = {a.id for a in active}

                    # stop removed clients
                    for aid, data in list(running_client_threads.items()):
                        if aid not in active_ids:
                            data['instance'].is_running = False
                            del running_client_threads[aid]
                            logger.info(f"Stopped client thread for account {aid}")

                    # start new clients
                    for a in active:
                        if a.id not in running_client_threads:
                            client = TradingClient(a)
                            fut = exe.submit(client.run)
                            running_client_threads[a.id] = {'future': fut, 'instance': client}
                            logger.info(f"Started client thread for account {a.id}")

                time.sleep(60)
