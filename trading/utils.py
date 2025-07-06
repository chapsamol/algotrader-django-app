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
from datetime import datetime, time as dt_time
from django.conf import settings
from kiteconnect import KiteConnect
from .models import Account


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
