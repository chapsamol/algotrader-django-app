
import math
import pytz
import requests
from datetime import datetime, date, time as dt_time,timedelta
from django.conf import settings
from kiteconnect import KiteConnect
from .models import Account
from .brokers import KiteBroker, DhanBroker

import calendar
import ssl
import redis
import logging
import os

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
                # This block runs ONLY on your local machine.
                # It will connect to your local Redis instance.
                redis_url = 'redis://localhost:6379'
                logger.info("Attempting to connect to local Redis...")
                REDIS_POOL = redis.ConnectionPool.from_url(redis_url, decode_responses=True)
            else:
                # This block runs ONLY on Heroku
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
            # This error is EXPECTED on your local machine if Redis is not installed.
            # We log it as a warning and return None, which allows commands like
            # 'makemigrations' to run successfully without crashing.
            logger.warning(f"Could not connect to Redis. This is expected if Redis is not running locally. Error: {e}")
            return None
        except Exception as e:
            # Catch any other unexpected errors.
            logger.error(f"An unexpected error occurred while creating Redis pool: {e}")
            return None

    # If the pool was successfully created, return a new client from the pool.
    if REDIS_POOL:
        return redis.Redis(connection_pool=REDIS_POOL)
    
    return None
# def get_kite(account):
#     """Initializes a KiteConnect object for a given account."""
#     if not account or not account.access_token:
#         return None
#     try:
#         kite = KiteConnect(api_key=account.api_key)
#         kite.set_access_token(account.access_token)
#         return kite
#     except Exception as e:
#         logger.error(f"Failed to initialize Kite connection for {account.account_name}: {e}")
#         return None
def mark_account_disconnected(account):
    # clear token, record timestamp, so UI will show "Reconnect"
    account.access_token = ""
    account.access_token_generated_at = None
    account.is_algotrading_active = False  # optional
    account.save(update_fields=['access_token', 'access_token_generated_at', 'is_algotrading_active'])

def get_broker_client(account):
    """
    Returns an initialized broker client instance based on the account's broker type.
    This is the central function for all broker interactions.
    """
    if account.broker == 'zerodha':
        if not account.api_key or not account.access_token:
            return None
        return KiteBroker(account)
    elif account.broker == 'dhan':
        if not account.dhan_client_id or not account.access_token:
            return None
        return DhanBroker(account)
    else:
        logger.error(f"Unsupported broker type specified for account: {account.id}")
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
import pytz
from datetime import datetime

def is_broker_connected(account):
    """
    Checks if the broker's access token was generated today in the Indian timezone.
    """
    # Check if the account has both a token and a generation timestamp
    if account.access_token and account.access_token_generated_at:
        
        # Define the Indian Standard Time (IST) timezone
        ist = pytz.timezone('Asia/Kolkata')
        
        # Get the current date in India
        today_in_india = datetime.now(ist).date()
        
        # Convert the token's generation timestamp (which is stored in UTC) to the IST timezone
        token_datetime_in_ist = account.access_token_generated_at.astimezone(ist)
        
        # Extract just the date part from the converted timestamp
        token_date_in_india = token_datetime_in_ist.date()
        
        # Return True if the token's generation date matches today's date
        return token_date_in_india == today_in_india
        
    # If there's no token or timestamp, the account is not connected
    return False

def get_last_thursday_of_month(year, month):
    """Calculates the date of the last Thursday of a given month and year."""
    last_day = calendar.monthrange(year, month)[1]
    last_date = date(year, month, last_day)
    offset = (last_date.weekday() - 3) % 7  # 3 is Thursday
    return last_date - timedelta(days=offset)


# --- Black-Scholes Implementation ---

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


# def get_kite(account):
#     if not account or not account.access_token:
#         return None
#     kite = KiteConnect(api_key=account.api_key)
#     kite.set_access_token(account.access_token)
#     return kite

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
