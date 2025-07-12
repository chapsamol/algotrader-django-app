# import math
# import pytz
# import requests
# from datetime import datetime, time as dt_time
# from django.conf import settings
# from kiteconnect import KiteConnect
# from .models import Account
#
# def is_market_open():
#     """Checks if the Indian stock market is open."""
#     ist = pytz.timezone('Asia/Kolkata')
#     now = datetime.now(ist)
#     market_open = dt_time(9, 15)
#     market_close = dt_time(15, 30)
#     return now.weekday() < 5 and market_open <= now.time() <= market_close
#
# def round_to_tick(price, tick_size=0.05):
#     """Rounds a price to the nearest valid tick size."""
#     return round(price / tick_size) * tick_size
#
# def get_strike_step(ltp):
#     """Determines the strike price step based on the LTP."""
#     if ltp < 100: return 2.5
#     elif ltp < 250: return 5
#     elif ltp < 500: return 10
#     elif ltp < 1000: return 20
#     elif ltp < 2000: return 50
#     else: return 100
#
# def get_kite(account):
#     if not account or not account.access_token:
#         return None
#     kite = KiteConnect(api_key=account.api_key)
#     kite.set_access_token(account.access_token)
#     return kite
#
# def send_telegram_message(message):
#     token = settings.TELEGRAM_BOT_TOKEN
#     chat_id = settings.TELEGRAM_CHAT_ID
#     url = f"https://api.telegram.org/bot{token}/sendMessage"
#     payload = {'chat_id': chat_id, 'text': message, 'parse_mode': 'HTML'}
#     try:
#         requests.post(url, json=payload, timeout=5)
#     except Exception as e:
#         print(f"Error sending Telegram message: {e}")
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
def get_redis_connection():
    """
    Establishes a connection to Redis, handling SSL for Heroku.
    This is the single source of truth for Redis connections.
    """
    try:
        if settings.REDIS_URL.startswith('rediss://'):
            # Use an explicit SSL context for Heroku Redis
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE

            # The from_url method in modern redis-py can take an ssl_context
            # but a more compatible way is to pass connection_kwargs.
            # Let's try the most robust way by parsing the URL and adding the context.
            pool = redis.ConnectionPool.from_url(settings.REDIS_URL, ssl_context=context, decode_responses=True)
            return redis.Redis(connection_pool=pool)
        else:
            # For local development (redis://)
            return redis.from_url(settings.REDIS_URL, decode_responses=True)
    except Exception as e:
        # Log the error but return None so the app can handle the failed connection
        logging.error(f"Failed to create Redis connection: {e}")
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


def get_kite(account):
    if not account or not account.access_token:
        return None
    kite = KiteConnect(api_key=account.api_key)
    kite.set_access_token(account.access_token)
    return kite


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
