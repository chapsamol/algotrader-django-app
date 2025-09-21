import math
import pytz
import requests
from datetime import datetime, date, time as dt_time,timedelta
from django.conf import settings
from kiteconnect import KiteConnect
from .models import Account
import calendar
import ssl
import redis
import logging
import os
import json

logger = logging.getLogger(__name__)
REDIS_POOL = None

def get_redis_connection():
    """
    Establishes a connection to Redis using a shared connection pool
    for efficiency and scalability.
    """
    global REDIS_POOL
    
    # The first time this is called, the pool will be created.
    # Subsequent calls will reuse the existing pool.
    if REDIS_POOL is None:
        try:
            redis_url = os.environ.get('REDIS_URL')
            
            if not redis_url:
                redis_url = 'redis://localhost:6379'
                logger.info("Attempting to connect to local Redis...")
                REDIS_POOL = redis.ConnectionPool.from_url(redis_url, decode_responses=True)
            else:
                logger.info("Attempting to connect to Heroku Redis with SSL...")
                REDIS_POOL = redis.ConnectionPool.from_url(
                    redis_url, 
                    ssl_cert_reqs=ssl.CERT_NONE, 
                    decode_responses=True,
                    health_check_interval=30 # Keeps the connection alive
                )
            
            # Test the connection to ensure the pool is valid
            r = redis.Redis(connection_pool=REDIS_POOL)
            r.ping()
            logger.info("Successfully connected to Redis and created connection pool.")

        except redis.exceptions.ConnectionError as e:
            logger.warning(f"Could not connect to Redis. This is expected if Redis is not running locally. Error: {e}")
            return None
        except Exception as e:
            logger.error(f"An unexpected error occurred while creating Redis pool: {e}")
            return None

    if REDIS_POOL:
        return redis.Redis(connection_pool=REDIS_POOL)
    
    return None

class KiteClientMock:
    """A mock KiteConnect client for testing."""
    def __init__(self, api_key, access_token):
        self.api_key = api_key
        self.access_token = access_token
        self.VARIETY_REGULAR = 'regular'
        self.EXCHANGE_NSE = 'NSE'
        self.TRANSACTION_TYPE_BUY = 'BUY'
        self.TRANSACTION_TYPE_SELL = 'SELL'
        self.PRODUCT_CNC = 'CNC'
        self.ORDER_TYPE_MARKET = 'MARKET'
        self.mock_orders = {}
        self.order_id_counter = 1
        
    def ltp(self, instrument_token_or_list):
        if isinstance(instrument_token_or_list, list):
            return {
                inst: {'last_price': 1000} for inst in instrument_token_or_list
            }
        return {
            instrument_token_or_list: {'last_price': 1000}
        }
        
    def place_order(self, variety, exchange, tradingsymbol, transaction_type, quantity, product, order_type, price=None, validity=None, disclosed_quantity=None, trigger_price=None, squareoff=None, stoploss=None, trailing_stoploss=None, tag=None):
        order_id = str(self.order_id_counter)
        self.order_id_counter += 1
        
        self.mock_orders[order_id] = {
            'order_id': order_id,
            'status': 'COMPLETE',
            'tradingsymbol': tradingsymbol,
            'transaction_type': transaction_type,
            'quantity': quantity,
            'filled_quantity': quantity,
            'average_price': 1000,
            'exchange': exchange,
            'product': product,
            'variety': variety,
            'order_type': order_type,
            'pending_quantity': 0
        }
        return order_id
        
    def order_history(self, order_id):
        return [self.mock_orders.get(order_id)]
        
    def holdings(self):
        return [
            {'tradingsymbol': 'INFY', 'quantity': 5},
            {'tradingsymbol': 'RELIANCE', 'quantity': 10}
        ]

def get_kite(account):
    """Initializes a KiteConnect object for a given account or returns a mock client."""
    if settings.DEBUG and os.environ.get('USE_MOCK_KITE') == 'True':
        logger.warning("Using mock KiteConnect client for development.")
        return KiteClientMock(account.api_key, account.access_token)

    if not account or not account.access_token:
        return None
    try:
        kite = KiteConnect(api_key=account.api_key)
        kite.set_access_token(account.access_token)
        return kite
    except Exception as e:
        logger.error(f"Failed to initialize Kite connection for {account.account_name}: {e}")
        return None
        
def is_market_open():
    """Checks if the Indian stock market is open."""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.now(ist)
    market_open = dt_time(9, 15)
    market_close = dt_time(15, 30)
    return now.weekday() < 5 and market_open <= now.time() <= market_close


def round_to_tick(price, tick_size=0.05):
    """Rounds a price to the nearest valid tick size."""
    return round(price / tick_size) * tick_size


def get_last_thursday_of_month(year, month):
    """Calculates the date of the last Thursday of a given month and year."""
    last_day = calendar.monthrange(year, month)[1]
    last_date = date(year, month, last_day)
    offset = (last_date.weekday() - 3) % 7
    return last_date - timedelta(days=offset)


def norm_cdf(x):
    """Standard normal cumulative distribution function."""
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(S, K, t, r, sigma, flag):
    """Black-Scholes price for a call or put option."""
    if t <= 0:
        return max(0.0, (S - K) if flag == 'c' else (K - S))
    if sigma <= 0:
        return max(0.0, (S - K) if flag == 'c' else (K - S))

    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * t) / (sigma * math.sqrt(t))
    d2 = d1 - sigma * math.sqrt(t)

    if flag == 'c':
        return S * norm_cdf(d1) - K * math.exp(-r * t) * norm_cdf(d2)
    else:
        return K * math.exp(-r * t) * norm_cdf(-d2) - S * norm_cdf(-d1)


def bs_vega(S, K, t, r, sigma):
    """Vega of an option in Black-Scholes model."""
    if t <= 0 or sigma <= 0:
        return 0.0
    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * t) / (sigma * math.sqrt(t))
    return S * math.sqrt(t) * (1 / math.sqrt(2 * math.pi)) * math.exp(-0.5 * d1 ** 2)


def implied_volatility(market_price, S, K, t, r, flag, tol=1e-6, max_iter=100):
    """Calculates implied volatility using Newton-Raphson method."""
    sigma = 0.5
    for i in range(max_iter):
        price = bs_price(S, K, t, r, sigma, flag)
        vega = bs_vega(S, K, t, r, sigma)

        if vega < 1e-8:
            return None

        diff = price - market_price
        if abs(diff) < tol:
            return sigma

        sigma -= diff / vega

        if sigma <= 0:
            sigma = 0.001

    return sigma


def get_strike_step(ltp):
    """Determines the strike price step based on the LTP."""
    if ltp < 100:
        return 2.5
    elif ltp < 250:
        return 5
    elif ltp < 500:
        return 10
    elif ltp < 1000:
        return 20
    elif ltp < 2000:
        return 50
    else:
        return 100


def send_telegram_message(message, bot_token=None, chat_id=None):
    """
    Sends a message to a Telegram channel.
    Uses user-specific credentials if provided, otherwise falls back to superuser defaults.
    """
    token = bot_token or settings.TELEGRAM_BOT_TOKEN
    chat_id = chat_id or settings.TELEGRAM_CHAT_ID

    if not token or not chat_id:
        print("Telegram credentials are not configured.")
        return

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {'chat_id': chat_id, 'text': message, 'parse_mode': 'HTML'}
    try:
        requests.post(url, json=payload, timeout=5)
    except Exception as e:
        print(f"Error sending Telegram message: {e}")

def get_option_ltp(primary_account, trade_symbol, instrument_map, live_ohlc_data):
    """
    Fetches the Last Traded Price (LTP) for a given option symbol.

    This function follows a cache-first, then API-fallback strategy:
    1.  Checks the `live_ohlc_data` Redis cache for the LTP.
    2.  If not found in the cache, it makes a live API call to the broker.
    3.  After a successful API call, it finds the instrument token and publishes
        it to a Redis channel to instruct the websocket to subscribe to this
        instrument for future real-time updates.

    Args:
        primary_account (Account): The user's master account object.
        trade_symbol (str): The trading symbol of the option contract (e.g., 'NIFTY25SEP17500CE').
        instrument_map (dict): A dictionary mapping instrument tokens to instrument data.
        live_ohlc_data (dict): The current snapshot of live price data from Redis.

    Returns:
        float: The last traded price of the instrument, or 0 if not found.
    """
    ltp = 0
    option_live_data = live_ohlc_data.get(trade_symbol)

    if option_live_data and option_live_data.get('ltp'):
        ltp = option_live_data['ltp']
        logger.info(f"Found LTP for {trade_symbol} in cache: {ltp}")
    else:
        logger.warning(f"LTP for {trade_symbol} not in cache. Fetching from API.")
        try:
            kite = get_kite(primary_account)
            api_instrument = f"NFO:{trade_symbol}"
            
            ltp_data = kite.ltp(api_instrument)
            
            if ltp_data and ltp_data.get(api_instrument):
                ltp = ltp_data[api_instrument]['last_price']
                logger.info(f"Fetched LTP for {trade_symbol} from API: {ltp}")

                instrument_token = None
                for token, inst_data in instrument_map.items():
                    if inst_data.get('tradingsymbol') == trade_symbol:
                        instrument_token = token
                        break
                
                if instrument_token:
                    logger.info(f"Publishing subscribe request for token: {instrument_token}")
                    redis_client.publish('subscribe_tokens', json.dumps([int(instrument_token)]))
                else:
                    logger.warning(f"Could not find instrument token for {trade_symbol} to subscribe.")
            else:
                 logger.error(f"API did not return LTP data for {trade_symbol}")

        except Exception as e:
            logger.error(f"Error fetching LTP from API for {trade_symbol}: {e}", exc_info=True)
            return 0 # Return 0 to indicate failure

    return ltp
