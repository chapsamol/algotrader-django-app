import orjson
import logging
import asyncio
import threading
import time
import numpy as np
from datetime import datetime, time as datetime_time

import pytz
import redis.asyncio as redis
from kiteconnect import KiteTicker
from django.conf import settings
from trading.utils import get_kite

# Professional Logger Setup
logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')

class AsyncLiveTickerManager:
    """
    ULTRA-LOW LATENCY (ULL) REACTIVE PARALLEL WebSocket Manager.
    
    Integrated Features:
    1. NumPy Zero-Allocation: Pre-allocated arrays for 1000 stocks (OHLC + Vol).
    2. orjson: Rust-based high-speed serialization for trade signals.
    3. Throttled Redis Flusher: Syncs prices every 100ms in a single batch.
    4. Auto Re-Entry Logic: Expired 6-min windows are reset for new breakouts.
    5. Producer-Consumer Architecture: Decouples network thread from strategy logic.
    """
    def __init__(self, api_key, access_token, kite_instance):
        self.api_key = api_key
        self.access_token = access_token
        self.kite = kite_instance
        self.kws = KiteTicker(api_key, access_token)
        
        # Async Control
        self.loop = None
        self.queue = asyncio.Queue()
        self.redis_client = None
        
        # Fast Indexing Maps (avoiding string hashing in hot loop)
        self.symbol_to_idx = {}
        self.idx_to_symbol = {}
        self.token_to_idx = {}
        
        # Pre-allocated NumPy Arrays (Columns: 0:Open, 1:High, 2:Low, 3:Close, 4:Start_Vol)
        self.candles = np.zeros((1000, 5), dtype=np.float64)
        self.vol_smas = np.zeros(1000, dtype=np.float64)
        self.l1_benchmarks = np.zeros(1000, dtype=np.float64)
        self.broker_highs = np.zeros(1000, dtype=np.float64)
        
        # State Management
        self.l2_momentum = {}           # {symbol: [high, expiry]}
        self.eligible_indices = set()    # Passed 9:16 AM Red Candle Check
        self.active_indices = set()      # Trade locks (prevent duplicate orders)
        
        self.current_minute = None
        self.ltp_flush_buffer = {}       # Throttled buffer for Redis

        # 10-Tier Volume Matrix
        self.filter_tiers = [
            {'turnover': 100000000, 'mult': 2.0,  'name': 'L10'},
            {'turnover': 90000000,  'mult': 4.0,  'name': 'L9'},
            {'turnover': 80000000,  'mult': 6.0,  'name': 'L8'},
            {'turnover': 70000000,  'mult': 7.0,  'name': 'L7'},
            {'turnover': 60000000,  'mult': 8.0,  'name': 'L6'},
            {'turnover': 50000000,  'mult': 10.0, 'name': 'L5'},
            {'turnover': 40000000,  'mult': 12.0, 'name': 'L4'},
            {'turnover': 30000000,  'mult': 14.0, 'name': 'L3'},
            {'turnover': 20000000,  'mult': 16.0, 'name': 'L2'},
            {'turnover': 10000000,  'mult': 20.0, 'name': 'L1'},
        ]

    async def _initialize_redis(self):
        """Setup async connection and recover persistent state."""
        self.redis_client = redis.Redis(host='localhost', port=6379, decode_responses=True)
        await self._sync_state_from_redis()

    async def _sync_state_from_redis(self):
        """Restore benchmarks, eligibility, and SMAs from Redis."""
        today = datetime.now(IST).strftime('%Y-%m-%d')
        
        # Benchmarks
        l1 = await self.redis_client.hgetall(f"ws_state:l1_highs:{today}")
        for sym, val in l1.items():
            if sym in self.symbol_to_idx:
                self.l1_benchmarks[self.symbol_to_idx[sym]] = float(val)
        
        # Eligibility
        elig = await self.redis_client.smembers(f"ws_state:eligible:{today}")
        for sym in elig:
            if sym in self.symbol_to_idx:
                self.eligible_indices.add(self.symbol_to_idx[sym])
        
        # Trade Locks
        act = await self.redis_client.smembers(f"ws_state:active:{today}")
        for sym in act:
            if sym in self.symbol_to_idx:
                self.active_indices.add(self.symbol_to_idx[sym])

        # Volume SMAs
        sma_data = await self.redis_client.hgetall("algo:fixed_vol_sma")
        for sym, val in sma_data.items():
            if sym in self.symbol_to_idx:
                self.vol_smas[self.symbol_to_idx[sym]] = float(val)
        
        logger.info(f"ULL ENGINE: Sync Complete. Benchmarks: {len(l1)}, Eligible: {len(self.eligible_indices)}")

    async def _redis_flush_task(self):
        """BACKGROUND: Batch updates LTP to Redis every 100ms."""
        while True:
            if self.ltp_flush_buffer:
                try:
                    to_flush = self.ltp_flush_buffer.copy()
                    self.ltp_flush_buffer.clear()
                    await self.redis_client.hset('live_ohlcltp_fast', mapping=to_flush)
                except Exception as e:
                    logger.error(f"Redis Flush Error: {e}")
            await asyncio.sleep(0.1)

    def on_ticks(self, ws, ticks):
        """PRODUCER: Handover ticks to queue instantly (Kite Thread)."""
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.queue.put_nowait, ticks)

    async def worker(self):
        """CONSUMER: Asynchronous Strategy Logic Loop."""
        logger.info("ULL ENGINE: Logic Worker Started.")
        self.loop.create_task(self._redis_flush_task())
        while True:
            ticks = await self.queue.get()
            try:
                await self.process_tick_batch(ticks)
            except Exception as e:
                logger.error(f"Worker Batch Processing Error: {e}")
            finally:
                self.queue.task_done()

    async def process_tick_batch(self, ticks):
        """Tick-by-tick breakout analysis using NumPy indexing."""
        now_ts = time.time()
        now_dt = datetime.fromtimestamp(now_ts, IST)
        now_time = now_dt.time()
        curr_min_str = now_dt.strftime("%H:%M")

        if self.current_minute != curr_min_str:
            await self._handle_minute_boundary(curr_min_str, now_ts)
            self.current_minute = curr_min_str

        for tick in ticks:
            idx = self.token_to_idx.get(tick.get('instrument_token'))
            if idx is None: continue
            
            ltp = tick.get('last_price', 0)
            total_vol = float(tick.get('volume_traded', 0))
            ohlc = tick.get('ohlc', {})
            
            if ohlc.get('high'): self.broker_highs[idx] = ohlc['high']
            
            # 1. Update In-Memory Candle (Zero Allocation)
            if self.candles[idx, 0] == 0: # Open not set
                self.candles[idx, :] = [ltp, ltp, ltp, ltp, total_vol]
            else:
                if ltp > self.candles[idx, 1]: self.candles[idx, 1] = ltp
                if ltp < self.candles[idx, 2]: self.candles[idx, 2] = ltp
                self.candles[idx, 3] = ltp # Close
            
            self.ltp_flush_buffer[self.idx_to_symbol[idx]] = ltp

            # 2. Strategy Logic Execution
            if idx in self.eligible_indices and now_time > datetime_time(9, 16):
                sym = self.idx_to_symbol[idx]
                if sym in self.l2_momentum:
                    high_val, expiry = self.l2_momentum[sym]
                    
                    # Window Expiry Logic
                    if now_ts > expiry:
                        del self.l2_momentum[sym]
                        logger.info(f"ULL ENGINE: {sym} Momentum Expired. Ready for new Breakout Candle.")
                    
                    # Breakout Logic
                    elif ltp >= high_val:
                        await self._evaluate_and_push(idx, ltp, total_vol, high_val)

    async def _handle_minute_boundary(self, time_str, now_ts):
        """Transition logic: Persistent saves and candle resets."""
        today = datetime.now(IST).strftime('%Y-%m-%d')

        if time_str == "09:16":
            for idx in range(len(self.symbol_to_idx)):
                bench = max(self.candles[idx, 1], self.broker_highs[idx])
                self.l1_benchmarks[idx] = bench
                # 9:16 Filter: SMA >= 1000 AND First Candle is RED
                if self.vol_smas[idx] >= 1000 and self.candles[idx, 3] < self.candles[idx, 0]:
                    self.eligible_indices.add(idx)
            
            # Persistent background sync
            self.loop.create_task(self._persist_916_state(today))
            logger.info(f"ULL ENGINE: 9:16 AM State Locked. Eligible: {len(self.eligible_indices)}")

        elif time_str > "09:16":
            changed = False
            for idx in self.eligible_indices:
                sym = self.idx_to_symbol[idx]
                if sym not in self.l2_momentum and idx not in self.active_indices:
                    l1 = self.l1_benchmarks[idx]
                    # Breakout Candle Detection: Open < Bench AND Close > Bench
                    if l1 > 0 and self.candles[idx, 0] < l1 and self.candles[idx, 3] > l1:
                        self.l2_momentum[sym] = [self.candles[idx, 1], now_ts + 360] # 6m Window
                        changed = True
            if changed:
                self.loop.create_task(self.redis_client.set(f"ws_state:l2_data:{today}", orjson.dumps(self.l2_momentum), ex=86400))

        # Reset candles for the new minute (Carry over volume base)
        for idx in range(len(self.symbol_to_idx)):
            last_close = self.candles[idx, 3]
            curr_vol_total = self.candles[idx, 4] # Keep track of daily total volume
            # Reset OHLC to previous close, but we must update start_vol at exact minute start if possible
            # For simplicity, we use the last known total volume from the previous minute
            self.candles[idx, :] = [last_close, last_close, last_close, last_close, curr_vol_total]

    async def _persist_916_state(self, today):
        """Background persistence of 9:16 AM benchmarks."""
        l1_map = {self.idx_to_symbol[i]: self.l1_benchmarks[i] for i in range(len(self.symbol_to_idx)) if self.l1_benchmarks[i] > 0}
        if l1_map:
            await self.redis_client.hset(f"ws_state:l1_highs:{today}", mapping=l1_map)
        if self.eligible_indices:
            elig_list = [self.idx_to_symbol[i] for i in self.eligible_indices]
            await self.redis_client.sadd(f"ws_state:eligible:{today}", *elig_list)

    async def _evaluate_and_push(self, idx, ltp, total_vol, high_val):
        """10-Tier Matrix validation and signal dispatch."""
        if idx in self.active_indices: return
        
        # Calculate 1-min Volume
        minute_vol = total_vol - self.candles[idx, 4]
        turnover = minute_vol * ltp
        sma = self.vol_smas[idx]
        
        for tier in self.filter_tiers:
            if turnover >= tier['turnover']:
                if minute_vol >= (sma * tier['mult']):
                    # SIGNAL QUALIFIED
                    self.active_indices.add(idx)
                    sym = self.idx_to_symbol[idx]
                    payload = {
                        'symbol': sym, 'ltp': ltp, 
                        'trigger_price': high_val, 'candle_low': self.candles[idx, 2], 
                        'tier': tier['name'], 'ts': time.time()
                    }
                    
                    # Parallel Async Dispatch using orjson
                    await asyncio.gather(
                        self.redis_client.xadd('qualified_breakouts', payload, maxlen=1000),
                        self.redis_client.sadd(f"ws_state:active:{datetime.now(IST).strftime('%Y-%m-%d')}", sym)
                    )
                    
                    if sym in self.l2_momentum: del self.l2_momentum[sym]
                    logger.info(f"⭐ ULL SIGNAL: {sym} triggered {tier['name']} @ {ltp}")
                    return
                break 

    def run_bridge(self):
        """Starts the Bridge between Twisted Network and Asyncio Logic."""
        self.loop = asyncio.new_event_loop()
        
        def start_kws_thread():
            self.kws.on_ticks = self.on_ticks
            self.kws.on_connect = self.on_connect
            self.kws.on_error = self.on_error
            self.kws.on_close = self.on_close
            self.kws.connect()

        # Thread for network ingestion
        threading.Thread(target=start_kws_thread, daemon=True).start()

        # Asyncio loop for strategy execution
        async def main_async():
            await self._initialize_redis()
            await self.worker()

        self.loop.run_until_complete(main_async())

    def on_connect(self, ws, response):
        """WebSocket Handshake: NumPy Map Initialization & Subscription."""
        logger.info("ULL WEBSOCKET: Connected. Initializing Universe...")
        try:
            instruments = self.kite.instruments("NSE")
            target_symbols = set(settings.STOCK_INDEX_MAPPING.keys())
            tokens = []
            current_idx = 0
            
            for inst in instruments:
                sym = inst['tradingsymbol']
                if sym in target_symbols:
                    token = inst['instrument_token']
                    self.symbol_to_idx[sym] = current_idx
                    self.idx_to_symbol[current_idx] = sym
                    self.token_to_idx[token] = current_idx
                    tokens.append(token)
                    current_idx += 1
            
            if tokens:
                ws.subscribe(tokens)
                ws.set_mode(ws.MODE_FULL, tokens)
                logger.info(f"ULL WEBSOCKET: Subscribed {len(tokens)} symbols in MODE_FULL.")
        except Exception as e:
            logger.error(f"ULL WEBSOCKET: Handshake Error: {e}")

    def on_error(self, ws, code, reason): logger.error(f"WS Error: {code} - {reason}")
    def on_close(self, ws, code, reason): logger.warning(f"WS Closed: {code} - {reason}")

def start_websocket_thread(master_account):
    kite = get_kite(master_account)
    manager = AsyncLiveTickerManager(master_account.api_key, master_account.access_token, kite)
    manager.run_bridge()