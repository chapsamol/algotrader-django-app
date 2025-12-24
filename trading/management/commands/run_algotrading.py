import logging
import asyncio
import orjson
import redis.asyncio as redis
import pytz
from datetime import datetime

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from trading.models import Account, AlgoTrade
from trading.utils import get_kite

# Professional Logger Setup
logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')

# --- ATOMIC LUA SCRIPT (Optimized for 2 Trades Max, 1 at a time) ---
# KEYS[1]: monitored_symbols_set (current active trades)
# KEYS[2]: traded_counts_hash (total trades per symbol today)
# ARGV[1]: symbol
# ARGV[2]: max_trades (2)
LUA_ENTRY_LOCK = """
local monitored_key = KEYS[1]
local counts_key = KEYS[2]
local symbol = ARGV[1]
local max_allowed = tonumber(ARGV[2])

-- 1. Check if we are currently holding this stock (Only 1 at a time)
if redis.call('SISMEMBER', monitored_key, symbol) == 1 then 
    return -1 -- Already active
end

-- 2. Check how many trades we've done today for this stock
local current_count = tonumber(redis.call('HGET', counts_key, symbol) or "0")
if current_count >= max_allowed then
    return -2 -- Max trades reached
end

-- 3. If allowed, increment count and add to monitored set
redis.call('HINCRBY', counts_key, symbol, 1)
redis.call('SADD', monitored_key, symbol)
return 1 -- Success
"""

class AsyncTradingClient:
    """
    ULTRA-LOW LATENCY Trading Client.
    - Risk: ₹20 Fixed, SL: 0.5% Fixed.
    - Logic: 2 Trades per stock max, 1 at a time.
    - Trailing: Step-wise 1:1.5, 1:3, 1:6 logic.
    """
    def __init__(self, account, redis_conn):
        self.account = account
        self.acc_id = account.id
        self.username = account.user.username
        self.kite = get_kite(account)
        self.redis_client = redis_conn
        self.is_running = True
        
        # --- Hardcoded Strategy Parameters ---
        self.RISK_PER_TRADE = 20.0  
        self.STOP_LOSS_PCT = 0.005  
        self.REWARD_RATIO = 5.0     
        self.MAX_TRADES_PER_STOCK = 2
        
        # State
        self.open_trades = {}        # {symbol: trade_obj}
        self.pending_entries = {}    # {symbol: {order_id, qty}}
        self.last_stream_id = '$'
        
        # Redis Keys
        today_str = datetime.now(IST).date().isoformat()
        self.monitored_key = f"monitored_symbols:{self.acc_id}"
        self.counts_key = f"traded_counts:{self.acc_id}:{today_str}"
        self.active_meta_key = f"active_trades_meta:{self.acc_id}"

    async def initialize(self):
        """Initial sync from DB."""
        loop = asyncio.get_running_loop()
        db_trades = await loop.run_in_executor(None, self._fetch_db_trades)
        for t in db_trades:
            if t.status == 'OPEN':
                self.open_trades[t.symbol] = t
            elif t.status == 'PENDING_ENTRY':
                self.pending_entries[t.symbol] = {'order_id': t.entry_order_id, 'qty': t.quantity}
        logger.info(f"ALGO ({self.username}): Init Complete. Active: {len(self.open_trades)}")

    def _fetch_db_trades(self):
        return list(AlgoTrade.objects.filter(account=self.account, status__in=['OPEN', 'PENDING_ENTRY']))

    async def fetch_signals(self):
        """Listen to qualified breakouts from Redis Stream."""
        while self.is_running:
            try:
                streams = await self.redis_client.xread(
                    {'qualified_breakouts': self.last_stream_id}, 
                    count=10, block=500
                )
                if not streams: continue
                for _, messages in streams:
                    for mid, data in messages:
                        asyncio.create_task(self._execute_entry(data))
                        self.last_stream_id = mid
            except Exception as e:
                logger.error(f"Signal Fetch Error ({self.username}): {e}")
                await asyncio.sleep(1)

    async def _execute_entry(self, data):
        symbol = data['symbol']
        trigger_price = float(data['trigger_price'])
        
        # LUA Atomic Check: 2 trades max, 1 at a time
        res = await self.redis_client.eval(
            LUA_ENTRY_LOCK, 2, 
            self.monitored_key, self.counts_key, 
            symbol, self.MAX_TRADES_PER_STOCK
        )
        
        if res <= 0:
            return # Blocked by logic

        try:
            # Qty = 20 / (Price * 0.005)
            qty = int(self.RISK_PER_TRADE / (trigger_price * self.STOP_LOSS_PCT))
            if qty < 1: qty = 1

            loop = asyncio.get_running_loop()
            
            # 1. Place Market Order
            order_id = await loop.run_in_executor(None, lambda: self.kite.place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type='BUY',
                quantity=qty, product=self.kite.PRODUCT_MIS,
                order_type=self.kite.ORDER_TYPE_MARKET
            ))

            # 2. Update Pending State
            self.pending_entries[symbol] = {'order_id': order_id, 'qty': qty}

            # 3. Background DB Write
            asyncio.create_task(self._create_db_record(symbol, qty, order_id))
            logger.info(f"🚀 ENTRY [{symbol}]: Order {order_id} for {qty} shares placed.")

        except Exception as e:
            logger.error(f"Entry Failed ({symbol}): {e}")
            # Rollback Redis state on failure
            await self.redis_client.srem(self.monitored_key, symbol)
            await self.redis_client.hincrby(self.counts_key, symbol, -1)

    async def _create_db_record(self, symbol, qty, order_id):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: AlgoTrade.objects.create(
            account=self.account, symbol=symbol, transaction_type='BUY',
            entry_price=0, quantity=qty, status='PENDING_ENTRY', 
            entry_order_id=order_id, strategy='PRECISION_ULL_V2'
        ))

    async def monitor_exits(self):
        """High-frequency loop for trailing SL and Target exits."""
        while self.is_running:
            if not self.open_trades:
                await asyncio.sleep(0.1)
                continue
                
            try:
                symbols = list(self.open_trades.keys())
                raw_prices = await self.redis_client.hmget('live_ohlcltp_fast', symbols)
                
                for i, symbol in enumerate(symbols):
                    if not raw_prices[i]: continue
                    
                    ltp = float(raw_prices[i])
                    trade = self.open_trades[symbol]
                    
                    # 1. Exit: Target Hit (1:5)
                    if ltp >= trade.target:
                        asyncio.create_task(self._execute_exit(trade, ltp, "TARGET"))
                        continue

                    # 2. Exit: Step-wise Trailing logic
                    profit_pct = (ltp - trade.entry_price) / trade.entry_price
                    current_sl = trade.stop_loss 
                    
                    if profit_pct >= 0.030: # 3% move: SL to 1.5%
                        current_sl = trade.entry_price * 1.015
                    elif profit_pct >= 0.015: # 1.5% move: SL to 0.75%
                        current_sl = trade.entry_price * 1.0075
                    elif profit_pct >= 0.0075: # 0.75% move: SL to Cost
                        current_sl = trade.entry_price

                    if ltp <= current_sl:
                        asyncio.create_task(self._execute_exit(trade, ltp, "SL"))
                
                await asyncio.sleep(0.05) 
            except Exception as e:
                logger.error(f"Monitor Error: {e}")
                await asyncio.sleep(1)

    async def _execute_exit(self, trade, ltp, reason):
        symbol = trade.symbol
        lock_key = f"exit_lock:{self.acc_id}:{symbol}"
        if not await self.redis_client.set(lock_key, "1", nx=True, ex=10): return

        try:
            loop = asyncio.get_running_loop()
            # 1. Place Exit Order
            await loop.run_in_executor(None, lambda: self.kite.place_order(
                variety=self.kite.VARIETY_REGULAR, exchange=self.kite.EXCHANGE_NSE,
                tradingsymbol=symbol, transaction_type='SELL',
                quantity=trade.quantity, product=self.kite.PRODUCT_MIS, 
                order_type=self.kite.ORDER_TYPE_MARKET
            ))
            
            # 2. Cleanup local state
            self.open_trades.pop(symbol, None)
            
            # 3. CRITICAL: Remove from Monitored Set to allow 2nd trade
            await self.redis_client.srem(self.monitored_key, symbol)
            
            # 4. DB Update
            asyncio.create_task(self._update_db_exit(trade, ltp, reason))
            logger.info(f"🏁 EXIT [{symbol}]: Reason {reason} @ {ltp}")
        except Exception as e:
            logger.error(f"Exit Error ({symbol}): {e}")
            await self.redis_client.delete(lock_key)

    async def _update_db_exit(self, trade, ltp, reason):
        loop = asyncio.get_running_loop()
        def db_op():
            trade.status = 'CLOSED'
            trade.exit_price = ltp
            trade.exit_time = timezone.now()
            trade.pnl = (ltp - trade.entry_price) * trade.quantity
            trade.save()
        await loop.run_in_executor(None, db_op)

    async def reconcile_loop(self):
        """Syncs executed entry price and sets levels."""
        while self.is_running:
            if not self.pending_entries:
                await asyncio.sleep(1)
                continue
            
            loop = asyncio.get_running_loop()
            for symbol, data in list(self.pending_entries.items()):
                try:
                    history = await loop.run_in_executor(None, lambda: self.kite.order_history(data['order_id']))
                    last = next((o for o in reversed(history) if o['status'] == 'COMPLETE'), None)
                    
                    if last:
                        avg_p = float(last['average_price'])
                        # Precise levels based on actual execution
                        sl_price = avg_p * (1 - self.STOP_LOSS_PCT)
                        target_price = avg_p * (1 + (self.STOP_LOSS_PCT * self.REWARD_RATIO))
                        
                        trade = await loop.run_in_executor(None, self._confirm_trade_in_db, symbol, data['order_id'], avg_p, sl_price, target_price)
                        self.open_trades[symbol] = trade
                        self.pending_entries.pop(symbol)
                        logger.info(f"✅ RECONCILED [{symbol}]: Cost {avg_p} | Tgt {target_price}")
                except Exception as e:
                    logger.error(f"Reconcile Error {symbol}: {e}")
            await asyncio.sleep(0.5)

    def _confirm_trade_in_db(self, symbol, order_id, avg_p, sl, target):
        with transaction.atomic():
            trade = AlgoTrade.objects.get(entry_order_id=order_id)
            trade.entry_price = avg_p
            trade.stop_loss = sl
            trade.target = target
            trade.status = 'OPEN'
            trade.save()
            return trade

    async def start(self):
        await self.initialize()
        await asyncio.gather(
            self.fetch_signals(),
            self.monitor_exits(),
            self.reconcile_loop()
        )

class Command(BaseCommand):
    help = 'Starts the Multi-Client Async Algotrading Engine'

    def handle(self, *args, **options):
        asyncio.run(self.main())

    async def main(self):
        redis_conn = redis.Redis(host='localhost', port=6379, decode_responses=True)
        active_clients = {}
        logger.info("ENGINE: Starting Multi-Client Core...")

        while True:
            loop = asyncio.get_running_loop()
            accounts = await loop.run_in_executor(None, lambda: list(
                Account.objects.filter(is_algotrading_active=True, access_token__isnull=False)
            ))
            
            current_ids = {a.id for a in accounts}
            for acc in accounts:
                if acc.id not in active_clients:
                    client = AsyncTradingClient(acc, redis_conn)
                    task = asyncio.create_task(client.start())
                    active_clients[acc.id] = {'client': client, 'task': task}
            
            for acc_id in list(active_clients.keys()):
                if acc_id not in current_ids:
                    active_clients[acc_id]['client'].is_running = False
                    active_clients[acc_id]['task'].cancel()
                    active_clients.pop(acc_id)
            
            await asyncio.sleep(30)