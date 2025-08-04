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
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    return (
        account.trading_start_time <= now.time() <= account.trading_end_time
        and now.weekday() < 5
    )


class TradingClient:
    SETTINGS_REFRESH_INTERVAL = 120  # seconds

    def __init__(self, account):
        self.account = account
        self.kite = get_kite(account)
        self.lock = threading.Lock()
        self.is_running = True
        self._last_settings_refresh = 0

        # redis keys
        today = date.today()
        self.gainer_watchlist_key = f"watchlist:gainer:{account.id}"
        self.loser_watchlist_key = f"watchlist:loser:{account.id}"
        self.exiting_trades_key = f"exiting_trades:{account.id}"
        self.monitored_symbols_key = f"monitored_symbols:{account.id}"
        self.traded_symbols_key = f"traded_symbols:{account.id}:{today}"
        self.trade_count_keys = {
            'BUY': f"trade_count:{account.id}:{today}:BUY",
            'SELL': f"trade_count:{account.id}:{today}:SELL",
            'TOTAL': f"trade_count:{account.id}:{today}:TOTAL",
        }

        # load circuit limits once
        try:
            raw = redis_client.get('circuit_limits')
            self.circuit_limits = json.loads(raw) if raw else {}
        except:
            self.circuit_limits = {}

    def _refresh_settings(self):
        now = time.time()
        if now - self._last_settings_refresh > self.SETTINGS_REFRESH_INTERVAL:
            self.account.refresh_from_db()
            self._last_settings_refresh = now

    def daily_reset(self):
        today = date.today()
        if getattr(self, '_reset_day', None) != today:
            keys = [
                self.gainer_watchlist_key, self.loser_watchlist_key,
                self.exiting_trades_key, self.monitored_symbols_key,
                self.traded_symbols_key
            ] + list(self.trade_count_keys.values())
            redis_client.delete(*keys)
            self._reset_day = today

    @retry(stop=stop_after_attempt(3), wait=wait_exponential())
    def get_trade_count(self, ttype):
        raw = redis_client.get(self.trade_count_keys[ttype])
        return int(raw) if raw else 0

    @retry(stop=stop_after_attempt(3), wait=wait_exponential())
    def increment_trade_count(self, ttype):
        # atomically incr total then type
        with redis_client.pipeline() as pipe:
            pipe.incr(self.trade_count_keys['TOTAL'])
            pipe.incr(self.trade_count_keys[ttype])
            pipe.expire(self.trade_count_keys['TOTAL'], 86400)
            pipe.expire(self.trade_count_keys[ttype], 86400)
            total, specific, *_ = pipe.execute()
        # enforce limits
        if total > self.account.max_total_trades_per_day:
            redis_client.decr(self.trade_count_keys['TOTAL'])
            redis_client.decr(self.trade_count_keys[ttype])
            return False
        if ttype == 'BUY' and specific > self.account.max_buy_trades_per_day:
            redis_client.decr(self.trade_count_keys['TOTAL'])
            redis_client.decr(self.trade_count_keys['BUY'])
            return False
        if ttype == 'SELL' and specific > self.account.max_sell_trades_per_day:
            redis_client.decr(self.trade_count_keys['TOTAL'])
            redis_client.decr(self.trade_count_keys['SELL'])
            return False
        return True

    def wait_until(self, target_time):
        ist = pytz.timezone('Asia/Kolkata')
        while self.is_running:
            now = datetime.now(ist)
            if now.weekday() >= 5:
                return False
            if now.time() >= target_time:
                return True
            time.sleep(0.1)
        return False

    def update_watchlist(self):
        self.daily_reset()
        threading.Thread(target=self.populate_short_watchlist, daemon=True).start()
        threading.Thread(target=self.populate_long_watchlist, daemon=True).start()

    def populate_short_watchlist(self):
        if not self.wait_until(self.account.short_entry_start_time):
            return
        while self.is_running:
            try:
                self._refresh_settings()
                if self.get_trade_count('SELL') >= self.account.max_sell_trades_per_day:
                    redis_client.delete(self.loser_watchlist_key)
                    time.sleep(60)
                    continue

                raw = redis_client.get('top_losers')
                losers = json.loads(raw) if raw else []
                logger.info(f"ALGO ({account.user.username}): loosers {losers}")
                candidates = [l for l in losers
                              if l['change'] <= self.account.loser_change_threshold][:self.account.top_n_candidates]
                logger.info(f"ALGO ({account.user.username}): candidates {candidates}")

                if self.account.use_sector_filter:
                    sectors = json.loads(redis_client.get('bottom_sectors') or '[]')
                    logger.info(f"ALGO ({account.user.username}): sectors {sectors}")
                    falling = {s['sector'] for s in sectors[:self.account.top_n_sectors]}
                    logger.info(f"ALGO ({account.user.username}): falling sectors {falling}")
                    filtered = []
                    for st in candidates:
                        if st.get('sector') in falling:
                            filtered.append(st)
                    candidates = filtered
                logger.info(f"ALGO ({account.user.username}): filtered candidates {candidates}")

                pipe = redis_client.pipeline()
                for stk in candidates:
                    pipe.hset(self.loser_watchlist_key, stk['symbol'], json.dumps(stk))
                pipe.execute()
                time.sleep(15)
            except Exception:
                time.sleep(1)

    def populate_long_watchlist(self):
        if not self.wait_until(self.account.long_entry_start_time):
            return
        while self.is_running:
            try:
                self._refresh_settings()
                if self.get_trade_count('BUY') >= self.account.max_buy_trades_per_day:
                    redis_client.delete(self.gainer_watchlist_key)
                    time.sleep(60)
                    continue

                raw = redis_client.get('top_gainers')
                gainers = json.loads(raw) if raw else []
                logger.info(f"ALGO ({self.account.user.username}): gainers {gainers}")
                candidates = [g for g in gainers
                              if g['change'] >= self.account.gainer_change_threshold][:self.account.top_n_candidates]
                logger.info(f"ALGO ({self.account.user.username}): candidates {candidates}")

                if self.account.use_sector_filter:
                    sectors = json.loads(redis_client.get('top_sectors') or '[]')
                    logger.info(f"ALGO ({self.account.user.username}): sectors {sectors}")
                    gaining = {s['sector'] for s in sectors[:self.account.top_n_sectors]}
                    logger.info(f"ALGO ({self.account.user.username}): gaining sectors {gaining}")
                    filtered = []
                    for st in candidates:
                        if st.get('sector') in gaining:
                            filtered.append(st)
                    candidates = filtered
                logger.info(f"ALGO ({self.account.user.username}): gainer filtered candidates {candidates}")
                pipe = redis_client.pipeline()
                for stk in candidates:
                    pipe.hset(self.gainer_watchlist_key, stk['symbol'], json.dumps(stk))
                pipe.execute()
                time.sleep(15)
            except Exception:
                time.sleep(1)

    def check_for_breakouts(self, ticks, instrument_map, traded_today, counts):
        with self.lock:
            total = counts.get('BUY', 0) + counts.get('SELL', 0)
            if total >= self.account.max_total_trades_per_day:
                return

            for t in ticks:
                sym = instrument_map.get(str(t['instrument_token']), {}).get('symbol')
                if not sym or sym in traded_today:
                    continue
                # BUY
                if counts.get('BUY', 0) < self.account.max_buy_trades_per_day:
                    raw = redis_client.hget(self.gainer_watchlist_key, sym)
                    if raw:
                        data = json.loads(raw)
                        if t['last_price'] >= data['day_high']:
                            limits = self.circuit_limits.get(sym, {})
                            if t['last_price'] < limits.get('upper', float('inf')):
                                if self.increment_trade_count('BUY'):
                                    self.place_algo_trade(data, 'BUY')
                                    redis_client.hdel(self.gainer_watchlist_key, sym)
                # SELL
                if counts.get('SELL', 0) < self.account.max_sell_trades_per_day:
                    raw = redis_client.hget(self.loser_watchlist_key, sym)
                    if raw:
                        data = json.loads(raw)
                        if t['last_price'] <= data['day_low']:
                            limits = self.circuit_limits.get(sym, {})
                            if t['last_price'] > limits.get('lower', -float('inf')):
                                if self.increment_trade_count('SELL'):
                                    self.place_algo_trade(data, 'SELL')
                                    redis_client.hdel(self.loser_watchlist_key, sym)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential())
    def place_order_with_retry(self, **kw):
        return self.kite.place_order(**kw)

    def place_algo_trade(self, stock, txn_type):
        symbol = stock['symbol']
        ltp = stock['ltp']
        qty = math.floor(self.account.algotrading_capital / ltp)
        if qty <= 0:
            return

        idx_sym = None
        idx_price = None
        if self.account.use_index_exit:
            idx_sym = settings.STOCK_INDEX_MAPPING.get(symbol)
            if idx_sym:
                try:
                    full = f"NSE:{idx_sym}"
                    q = self.kite.quote(full)
                    idx_price = q[full]['last_price']
                except:
                    idx_sym = None

        oid = self.place_order_with_retry(
            variety=self.kite.VARIETY_REGULAR,
            exchange=self.kite.EXCHANGE_NSE,
            tradingsymbol=symbol,
            transaction_type=txn_type,
            quantity=qty,
            product=self.kite.PRODUCT_MIS,
            order_type=self.kite.ORDER_TYPE_MARKET,
        )
        AlgoTrade.objects.create(
            account=self.account,
            symbol=symbol,
            transaction_type=txn_type,
            entry_price=ltp,
            quantity=qty,
            entry_order_id=oid,
            status='PENDING_ENTRY',
            index_symbol=idx_sym,
            index_at_entry=idx_price,
        )
        redis_client.sadd(self.traded_symbols_key, symbol)
        redis_client.expire(self.traded_symbols_key, 86400)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential())
    def get_open_trades(self):
        return AlgoTrade.objects.filter(account=self.account, status='OPEN')

    def monitor_trades(self, ticks, instrument_map):
        open_trades = self.get_open_trades()
        exiting = set(redis_client.smembers(self.exiting_trades_key))
        for trade in open_trades:
            if str(trade.id) in exiting:
                continue
            sym = trade.symbol
            tick = next((t for t in ticks if instrument_map.get(str(t['instrument_token']), {}).get('symbol') == sym), None)
            if tick:
                self._monitor_exit(trade, tick['last_price'], is_index=False)
            if self.account.use_index_exit and trade.index_symbol:
                tick = next((t for t in ticks if instrument_map.get(str(t['instrument_token']), {}).get('symbol') == trade.index_symbol), None)
                if tick:
                    self._monitor_exit(trade, tick['last_price'], is_index=True)

    def _monitor_exit(self, trade, price, is_index):
        # update watermarks & check targets/sl
        if trade.transaction_type == 'BUY':
            if is_index:
                trade.index_high_water_mark = max(trade.index_high_water_mark or price, price)
            else:
                trade.high_water_mark = max(trade.high_water_mark or price, price)
        else:
            if is_index:
                trade.index_low_water_mark = min(trade.index_low_water_mark or price, price)
            else:
                trade.low_water_mark = min(trade.low_water_mark or price, price)
        trade.save()

        tp = self.account.index_target_percentage if is_index else self.account.algotrading_target_percentage
        sl = self.account.index_stoploss_percentage if is_index else self.account.algotrading_stoploss_percentage
        tsl = self.account.index_trailing_stoploss_percentage if is_index else self.account.algotrading_trailing_stoploss_percentage
        entry = trade.index_at_entry if is_index else trade.entry_price
        hwm = trade.index_high_water_mark if is_index else trade.high_water_mark
        lwm = trade.index_low_water_mark if is_index else trade.low_water_mark

        reasons = []
        if trade.transaction_type == 'BUY':
            if price >= entry * (1 + tp/100):
                reasons.append("Target Hit")
            elif price <= entry * (1 - sl/100):
                reasons.append("Stop Loss Hit")
            elif price <= hwm * (1 - tsl/100):
                reasons.append("Trailing SL Hit")
        else:
            if price <= entry * (1 - tp/100):
                reasons.append("Target Hit")
            elif price >= entry * (1 + sl/100):
                reasons.append("Stop Loss Hit")
            elif price >= lwm * (1 + tsl/100):
                reasons.append("Trailing SL Hit")

        if reasons:
            self.exit_trade(trade)

    def exit_trade(self, trade):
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

    @transaction.atomic
    def reconcile_trades(self):
        # entries
        pe = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_ENTRY')
        for t in pe:
            hist = self.kite.order_history(t.entry_order_id) or []
            if not hist: continue
            last = hist[-1]
            if last['status'] == 'COMPLETE':
                t.status = 'OPEN'
                t.entry_price = last['average_price']
                t.high_water_mark = t.entry_price
                t.low_water_mark = t.entry_price
                if t.index_at_entry:
                    t.index_high_water_mark = t.index_at_entry
                    t.index_low_water_mark = t.index_at_entry
                t.save()
                redis_client.sadd(self.monitored_symbols_key, t.symbol)
                if t.index_symbol:
                    redis_client.sadd(self.monitored_symbols_key, t.index_symbol)
            elif last['status'] in ['REJECTED', 'CANCELLED']:
                t.status = 'FAILED'
                t.save()
        # exits
        px = AlgoTrade.objects.select_for_update().filter(account=self.account, status='PENDING_EXIT')
        for t in px:
            hist = self.kite.order_history(t.exit_order_id) or []
            if not hist: continue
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
            elif last['status'] in ['REJECTED', 'CANCELLED']:
                t.status = 'OPEN'
                t.exit_order_id = None
                t.save()

    def run(self):
        self.daily_reset()
        threading.Thread(target=self.update_watchlist, daemon=True).start()
        while self.is_running:
            if is_trading_window_open(self.account):
                self.reconcile_trades()
            time.sleep(1)


def master_tick_listener():
    pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
    pubsub.subscribe('ticks_channel')
    instrument_map = json.loads(redis_client.get('instrument_map') or '{}')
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
                    acc = inst.account.id
                    watched = set(res[i*6] + res[i*6+1] + list(res[i*6+2]))
                    counts = {
                        'BUY': int(res[i*6+3] or 0),
                        'SELL': int(res[i*6+4] or 0),
                    }
                    traded = set(res[i*6+5])
                    relevant = [t for t in ticks
                                if instrument_map.get(str(t['instrument_token']), {}).get('symbol') in watched]
                    if relevant and is_trading_window_open(inst.account):
                        inst.check_for_breakouts(relevant, instrument_map, traded, counts)
                        inst.monitor_trades(relevant, instrument_map)
        time.sleep(0.1)


class Command(BaseCommand):
    help = "Starts the Multi-Tenant Algotrading Engine"

    def handle(self, *args, **options):
        threading.Thread(target=master_tick_listener, daemon=True).start()
        with ThreadPoolExecutor(max_workers=100) as exe:
            while True:
                with master_lock:
                    active = Account.objects.filter(
                        is_algotrading_active=True,
                        access_token__isnull=False
                    ).exclude(access_token='')
                    active_ids = {a.id for a in active}
                    # stop removed
                    for aid, data in list(running_client_threads.items()):
                        if aid not in active_ids:
                            data['instance'].is_running = False
                            del running_client_threads[aid]
                    # start new
                    for a in active:
                        if a.id not in running_client_threads:
                            client = TradingClient(a)
                            fut = exe.submit(client.run)
                            running_client_threads[a.id] = {'future': fut, 'instance': client}
                time.sleep(60)
