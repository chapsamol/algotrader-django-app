# trading/websocket.py

import json
import logging
import threading
import time
from datetime import date

import redis
from asgiref.sync import async_to_sync
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.layers import get_channel_layer
from kiteconnect import KiteTicker
from tenacity import retry, stop_after_attempt, wait_exponential

from django.conf import settings
from trading.models import Account, AlgoTrade
from trading.utils import get_kite, get_redis_connection

# --- Logger Setup ---
logger = logging.getLogger(__name__)

# --- Global Redis Client ---
redis_client = get_redis_connection()


class LiveTickerManager:
    """
    Manages the connection to the Kite Ticker WebSocket, processes incoming ticks,
    and publishes consolidated market data to Redis. This class acts as the
    single source of truth for live market data for the entire application.
    """

    def __init__(self, api_key, access_token):
        self.kws = KiteTicker(api_key, access_token)
        self.redis_client = get_redis_connection()
        self.instrument_map = {}
        self.subscribed_tokens = set()
        self.last_publish_time = 0

        self.kws.on_ticks = self.on_ticks
        self.kws.on_connect = self.on_connect
        self.kws.on_close = self.on_close
        self.kws.on_error = self.on_error

    def _initialize_instruments(self):
        """
        Fetches all tradable instruments and stores them in memory and Redis.
        This is a crucial step for mapping instrument tokens to symbols.
        """
        try:
            master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
            if not master_account:
                logger.error("WEBSOCKET: No master account found to fetch instruments.")
                return

            kite = get_kite(master_account)
            instruments = kite.instruments()
            
            # Create a simplified map for token -> symbol and other details
            for inst in instruments:
                self.instrument_map[str(inst['instrument_token'])] = {
                    'symbol': inst['tradingsymbol'],
                    'exchange': inst['exchange'],
                    'lot_size': inst.get('lot_size', 1),
                    'tick_size': inst.get('tick_size', 0.05),
                    'open': 0, 'high': 0, 'low': 0, 'close': 0, 'ltp': 0, 'change': 0
                }
            
            self.redis_client.set('instrument_map', json.dumps(self.instrument_map))
            logger.info(f"WEBSOCKET: Initialized and cached {len(self.instrument_map)} instruments.")

        except Exception as e:
            logger.error(f"WEBSOCKET: Failed to initialize instruments: {e}", exc_info=True)

    def on_ticks(self, ws, ticks):
        """
        Primary tick handler. Processes a batch of ticks, updates the in-memory
        instrument data, and triggers the Redis publishing logic.
        """
        for tick in ticks:
            token_str = str(tick['instrument_token'])
            if token_str in self.instrument_map:
                instrument = self.instrument_map[token_str]
                ltp = tick['last_price']
                
                # Update OHLC and LTP
                instrument['ltp'] = ltp
                if instrument['open'] == 0: instrument['open'] = ltp
                instrument['high'] = max(instrument['high'], ltp)
                instrument['low'] = min(instrument['low'], ltp) if instrument['low'] > 0 else ltp
                
                # Update previous day's close if available
                if 'ohlc' in tick and tick['ohlc']['close'] > 0:
                    instrument['close'] = tick['ohlc']['close']
                
                # Calculate percentage change
                if instrument['close'] > 0:
                    instrument['change'] = ((ltp - instrument['close']) / instrument['close']) * 100
        
        # Throttle Redis updates to avoid overwhelming the system
        now = time.time()
        if now - self.last_publish_time > 1:
            self.publish_to_redis()
            self.last_publish_time = now

    def publish_to_redis(self):
        """
        Calculates top gainers/losers and publishes all relevant live data
        to various Redis keys for consumption by other parts of the application.
        """
        try:
            pipe = self.redis_client.pipeline()
            
            # 1. Prepare live data for P&L calculation
            live_data_for_redis = {token: {'ltp': data['ltp']} for token, data in self.instrument_map.items() if data['ltp'] > 0}
            pipe.set('live_data', json.dumps(live_data_for_redis))

            # 2. Separate stocks and indices
            all_instruments = list(self.instrument_map.values())
            stocks = [inst for inst in all_instruments if inst['exchange'] == 'NSE' and inst['symbol'] in settings.NIFTY500_STOCKS and inst['ltp'] > 0]
            indices = [inst for inst in all_instruments if inst['exchange'] == 'NFO-OPT' and inst['symbol'] in settings.INDEX_SYMBOLS and inst['ltp'] > 0]

            # 3. Calculate and publish top/bottom lists
            stocks.sort(key=lambda x: x['change'], reverse=True)
            indices.sort(key=lambda x: x['change'], reverse=True)

            pipe.set('top_gainers', json.dumps(stocks[:10]))
            pipe.set('top_losers', json.dumps(stocks[-10:][::-1]))
            pipe.set('top_sectors', json.dumps(indices[:10]))
            pipe.set('bottom_sectors', json.dumps(indices[-10:][::-1]))
            
            # 4. Publish raw ticks for the trading engine
            ticks_for_engine = [{'instrument_token': token, 'last_price': data['ltp']} for token, data in live_data_for_redis.items()]
            pipe.publish('ticks_channel', json.dumps(ticks_for_engine))
            
            pipe.execute()
        except Exception as e:
            logger.error(f"WEBSOCKET: Error publishing to Redis: {e}", exc_info=True)

    def on_connect(self, ws, response):
        """
        Handles successful connection to the Kite Ticker. Subscribes to all
        NIFTY 500 stocks and major indices.
        """
        logger.info("WEBSOCKET: Connection to Kite Ticker successful.")
        self.redis_client.set('websocket_status', 'running')
        
        stock_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.NIFTY500_STOCKS]
        index_tokens = [int(token) for token, data in self.instrument_map.items() if data['symbol'] in settings.INDEX_SYMBOLS]
        
        tokens_to_subscribe = list(set(stock_tokens + index_tokens))
        self.subscribed_tokens = set(tokens_to_subscribe)
        
        ws.subscribe(tokens_to_subscribe)
        ws.set_mode(ws.MODE_FULL, tokens_to_subscribe)
        logger.info(f"WEBSOCKET: Subscribed to {len(tokens_to_subscribe)} instrument tokens.")

    def on_close(self, ws, code, reason):
        logger.warning(f"WEBSOCKET: Connection closed - Code: {code}, Reason: {reason}")
        self.redis_client.set('websocket_status', 'closed')

    def on_error(self, ws, code, reason):
        logger.error(f"WEBSOCKET: Connection error - Code: {code}, Reason: {reason}")

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=60))
    def start(self):
        logger.info("WEBSOCKET: Initializing instruments before connecting...")
        self._initialize_instruments()
        logger.info("WEBSOCKET: Starting Kite Ticker connection...")
        self.kws.connect(threaded=True)


class DashboardConsumer(AsyncWebsocketConsumer):
    """
    Handles WebSocket connections from the user's dashboard, pushing real-time,
    user-specific data like P&L and algo trade status.
    """
    async def connect(self):
        self.user = self.scope["user"]
        if self.user.is_anonymous:
            await self.close()
        else:
            self.user_group_name = f'dashboard_{self.user.id}'
            await self.channel_layer.group_add(
                self.user_group_name,
                self.channel_name
            )
            await self.accept()
            logger.info(f"WEBSOCKET: User {self.user.username} connected to dashboard.")

    async def disconnect(self, close_code):
        if not self.user.is_anonymous:
            await self.channel_layer.group_discard(
                self.user_group_name,
                self.channel_name
            )
            logger.info(f"WEBSOCKET: User {self.user.username} disconnected.")

    async def receive(self, text_data):
        # This consumer is for pushing data only, so we don't process incoming messages.
        pass

    async def broadcast_message(self, event):
        """Handler for messages sent to the user's group."""
        message = event['message']
        await self.send(text_data=json.dumps(message))


def data_pusher_thread():
    """
    A dedicated thread that listens for ticks from Redis, processes user-specific
    data, and pushes it to the correct user via the Channel Layer.
    """
    channel_layer = get_channel_layer()
    redis_client = get_redis_connection()
    
    if not redis_client:
        logger.error("PUSHER THREAD: Redis client unavailable. Thread cannot start.")
        return

    pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
    pubsub.subscribe('ticks_channel')
    logger.info("PUSHER THREAD: Subscribed to 'ticks_channel' for pushing updates.")

    for message in pubsub.listen():
        try:
            live_data_raw = redis_client.get('live_data')
            if not live_data_raw: continue
            
            live_data = json.loads(live_data_raw)
            instrument_map_raw = redis_client.get('instrument_map')
            if not instrument_map_raw: continue
            instrument_map = json.loads(instrument_map_raw)

            # Fetch all active accounts in one go
            active_accounts = Account.objects.filter(is_algotrading_active=True).select_related('user')
            
            for account in active_accounts:
                user = account.user
                user_group_name = f'dashboard_{user.id}'
                
                # Fetch all open AlgoTrades for this user
                open_trades = AlgoTrade.objects.filter(account=account, status='OPEN')
                
                # --- Prepare Payload ---
                algotrades_payload = []
                total_pnl = 0
                for trade in open_trades:
                    token = next((t for t, d in instrument_map.items() if d['symbol'] == trade.symbol), None)
                    ltp = live_data.get(token, {}).get('ltp', trade.entry_price)
                    
                    pnl = 0
                    if ltp and trade.entry_price:
                        pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                    
                    total_pnl += pnl
                    algotrades_payload.append({
                        'symbol': trade.symbol,
                        'transaction_type': trade.transaction_type,
                        'quantity': trade.quantity,
                        'entry_price': trade.entry_price,
                        'ltp': ltp,
                        'pnl': pnl,
                        'status': trade.status,
                    })

                # Fetch watchlist data from Redis
                gainer_watchlist_raw = redis_client.hgetall(f"watchlist:gainer:{account.id}")
                loser_watchlist_raw = redis_client.hgetall(f"watchlist:loser:{account.id}")
                
                gainer_watchlist = [json.loads(v) for v in gainer_watchlist_raw.values()]
                loser_watchlist = [json.loads(v) for v in loser_watchlist_raw.values()]

                # Fetch trade counts
                today_str = date.today().isoformat()
                buy_count = redis_client.get(f"trade_count:{account.id}:{today_str}:BUY") or 0
                sell_count = redis_client.get(f"trade_count:{account.id}:{today_str}:SELL") or 0

                # --- Send to Channel Layer ---
                async_to_sync(channel_layer.group_send)(
                    user_group_name,
                    {
                        'type': 'broadcast.message',
                        'message': {
                            'type': 'dashboard_update',
                            'algotrades': algotrades_payload,
                            'total_pnl': total_pnl,
                            'gainer_watchlist': gainer_watchlist,
                            'loser_watchlist': loser_watchlist,
                            'trade_counts': {
                                'buy': int(buy_count),
                                'sell': int(sell_count),
                                'total': int(buy_count) + int(sell_count),
                                'max_buy': account.max_buy_trades_per_day,
                                'max_sell': account.max_sell_trades_per_day,
                                'max_total': account.max_total_trades_per_day
                            }
                        }
                    }
                )
        except Exception as e:
            logger.error(f"PUSHER THREAD: Unhandled error in loop: {e}", exc_info=True)


def start_websocket_thread(master_account):
    """
    Main entry point called by the `run_services` command.
    Starts the Kite Ticker manager and the user data pusher thread.
    """
    if not redis_client:
        logger.error("WEBSOCKET: Cannot start, Redis client is not available.")
        return

    # Start the Kite Ticker connection and data processing
    ticker_manager = LiveTickerManager(master_account.api_key, master_account.access_token)
    ticker_thread = threading.Thread(target=ticker_manager.start, daemon=True)
    ticker_thread.start()
    logger.info("WEBSOCKET: LiveTickerManager thread started.")

    # Start the thread that pushes processed data to Django Channels
    pusher_thread = threading.Thread(target=data_pusher_thread, daemon=True)
    pusher_thread.start()
    logger.info("WEBSOCKET: Data pusher thread started.")
