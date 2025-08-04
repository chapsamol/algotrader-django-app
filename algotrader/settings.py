
# algotrader/settings.py

import os
import dj_database_url
from datetime import timedelta
import logging
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SECRET_KEY = os.environ.get('SECRET_KEY', 'django-insecure-default-key-for-local-dev')

DEBUG = os.environ.get('DEBUG', 'False') == 'True'
logger = logging.getLogger(__name__)
ALLOWED_HOSTS = ['amol-algo-trader-2025-a47d0fcd03a4.herokuapp.com', 'clicktrade.live', 'www.clicktrade.live']
HEROKU_APP_NAME = os.environ.get('HEROKU_APP_NAME')
if HEROKU_APP_NAME:
    ALLOWED_HOSTS.append(f"{HEROKU_APP_NAME}.herokuapp.com")
    ALLOWED_HOSTS.append('clicktrade.live')
    ALLOWED_HOSTS.append('www.clicktrade.live')
else:
    ALLOWED_HOSTS.extend(['localhost', '127.0.0.1'])

CSRF_TRUSTED_ORIGINS = [
    f'https://{HEROKU_APP_NAME}.herokuapp.com' for HEROKU_APP_NAME in [os.environ.get('HEROKU_APP_NAME')] if HEROKU_APP_NAME
] + ['https://clicktrade.live', 'https://www.clicktrade.live']


EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django_otp',
    'django_otp.plugins.otp_totp',
    'axes',
    'trading',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django_otp.middleware.OTPMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'trading.middleware.SubscriptionCheckMiddleware',
    'trading.middleware.OTPVerificationMiddleware',
    'axes.middleware.AxesMiddleware',
    'trading.middleware.AdminOTPMiddleware',
]

AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesBackend',
    'django.contrib.auth.backends.ModelBackend',
]

# Caching Configuration
REDIS_URL = os.environ.get('REDIS_URL')
if not REDIS_URL:
    logger.error("REDIS_URL environment variable is not set")
else:
    logger.info(f"REDIS_URL configured: {REDIS_URL}")

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": os.getenv("REDIS_URL"),  # or your direct URL
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "CONNECTION_POOL_KWARGS": {
                "ssl_cert_reqs": None  # <-- this disables strict SSL validation
            }
        }
    }
}

if REDIS_URL and REDIS_URL.startswith("rediss://"):
    CACHES["default"]["OPTIONS"]["CONNECTION_KWARGS"] = {
        "ssl_cert_reqs": None
    }

SESSION_ENGINE = 'django.contrib.sessions.backends.cache'
SESSION_CACHE_ALIAS = 'default'
# --- Brute-Force Protection Settings ---
# Rule for regular users on the main site
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=15)
AXES_LOCKOUT_TEMPLATE = 'trading/registration/lockout.html'
AXES_RESET_ON_SUCCESS = True
AXES_CACHE = 'default'
AXES_ENABLED = True
AXES_FAILURE_LIMIT = 5  # Lock out after 5 failed attempts
AXES_COOLOFF_TIME = 1  # 1-hour lockout period
AXES_LOCKOUT_PARAMETERS = ["username", "ip_address"]
AXES_IPWARE_META_PRECEDENCE_ORDER = ["HTTP_X_FORWARDED_FOR", "REMOTE_ADDR"]
# Stricter, separate rules for the admin login
# AXES_META_PRECEDENCE_ORDER = ['HTTP_X_FORWARDED_FOR', 'REMOTE_ADDR']
AXES_HANDLER = 'axes.handlers.cache.AxesCacheHandler'
AXES_ADMIN_LOGIN_FAILURE_LIMIT = 3
AXES_ADMIN_LOGIN_COOLOFF_TIME = timedelta(minutes=10)

# --- Production Security Settings ---
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
OTP_TOTP_ISSUER = 'AlgoTrader'

AXES_LOCK_OUT_BY_COMBINATION_USER_AND_IP = True

# --- Production Security Settings ---
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
OTP_TOTP_ISSUER = 'Algotrader'

ROOT_URLCONF = 'algotrader.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'algotrader.wsgi.application'

# --- Database Configuration with Connection Pooling ---
if 'DATABASE_URL' in os.environ:
    # Use the new DATABASE_POOL_URL provided by the pgbouncer add-on
    DATABASES = {
        'default': dj_database_url.config(default=os.environ.get('DATABASE_POOL_URL'), conn_max_age=600, ssl_require=True)
    }
else:
    # Fallback for local development
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': os.path.join(BASE_DIR, 'db.sqlite3'),
        }
    }

# if 'DATABASE_URL' in os.environ:
#     DATABASES['default'] = dj_database_url.config(conn_max_age=600, ssl_require=True)

STATIC_URL = '/static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATICFILES_DIRS = [os.path.join(BASE_DIR, 'static')]
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'dashboard'
LOGOUT_REDIRECT_URL = 'login'

TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')
TELEGRAM_CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID', '')

STOCK_INDEX_MAPPING = {
    'TVSMOTOR': 'NSE:NIFTY AUTO',
    'MARUTI': 'NSE:NIFTY AUTO',
    'M&M': 'NSE:NIFTY AUTO',
    'TATAMOTORS': 'NSE:NIFTY AUTO',
    'BAJAJ-AUTO': 'NSE:NIFTY AUTO',
    'EICHERMOT': 'NSE:NIFTY AUTO',
    'HEROMOTOCO': 'NSE:NIFTY AUTO',
    'TIINDIA': 'NSE:NIFTY AUTO',
    'ASHOKLEY': 'NSE:NIFTY AUTO',
    'BHARATFORG': 'NSE:NIFTY AUTO',
    'MRF': 'NSE:NIFTY AUTO',
    'MOTHERSON': 'NSE:NIFTY AUTO',
    'SONACOMS': 'NSE:NIFTY AUTO',
    'BALKRISIND': 'NSE:NIFTY AUTO',
    'BOSCHLTD': 'NSE:NIFTY AUTO',
    'TCS': 'NSE:NIFTY IT',
    'INFY': 'NSE:NIFTY IT',
    'HCLTECH': 'NSE:NIFTY IT',
    'WIPRO': 'NSE:NIFTY IT',
    'TECHM': 'NSE:NIFTY IT',
    'LTIM': 'NSE:NIFTY IT',
    'PERSISTENT': 'NSE:NIFTY IT',
    'MPHASIS': 'NSE:NIFTY IT',
    'COFORGE': 'NSE:NIFTY IT',
    'OFSS': 'NSE:NIFTY IT',
    'ADANIENT': 'NSE:NIFTY METAL',
    'APLAPOLLO': 'NSE:NIFTY METAL',
    'HINDALCO': 'NSE:NIFTY METAL',
    'HINDCOPPER': 'NSE:NIFTY METAL',
    'HINDZINC': 'NSE:NIFTY METAL',
    'JINDALSTEL': 'NSE:NIFTY METAL',
    'JSL': 'NSE:NIFTY METAL',
    'JSWSTEEL': 'NSE:NIFTY METAL',
    'LLOYDSME': 'NSE:NIFTY METAL',
    'NATIONALUM': 'NSE:NIFTY METAL',
    'NMDC': 'NSE:NIFTY METAL',
    'RATNAMANI': 'NSE:NIFTY METAL',
    'SAIL': 'NSE:NIFTY METAL',
    'TATASTEEL': 'NSE:NIFTY METAL',
    'VEDL': 'NSE:NIFTY METAL',
    'BAJFINANCE': 'NSE:NIFTY FINSEREXBNK',
    'BAJAJFINSV': 'NSE:NIFTY FINSEREXBNK',
    'HDFCLIFE': 'NSE:NIFTY FINSEREXBNK',
    'ICICIPRULI': 'NSE:NIFTY FINSEREXBNK',
    'SBILIFE': 'NSE:NIFTY FINSEREXBNK',
    'HDFCAMC': 'NSE:NIFTY FINSEREXBNK',
    'ICICIGI': 'NSE:NIFTY FINSEREXBNK',
    'CHOLAFIN': 'NSE:NIFTY FINSEREXBNK',
    'MUTHOOTFIN': 'NSE:NIFTY FINSEREXBNK',
    'RECLTD': 'NSE:NIFTY FINSEREXBNK',
    'PFC': 'NSE:NIFTY FINSEREXBNK',
    'LICHSGFIN': 'NSE:NIFTY FINSEREXBNK',
    'SHRIRAMFIN': 'NSE:NIFTY FINSEREXBNK',
    'SUNDARMFIN': 'NSE:NIFTY FINSEREXBNK',
    'CANFINHOME': 'NSE:NIFTY FINSEREXBNK',
    'IIFL': 'NSE:NIFTY FINSEREXBNK',
    'MANAPPURAM': 'NSE:NIFTY FINSEREXBNK',
    'MOTILALOFS': 'NSE:NIFTY FINSEREXBNK',
    'CREDITACC': 'NSE:NIFTY FINSEREXBNK',
    'POLICYBZR': 'NSE:NIFTY MS FIN SERV',
    'M&MFIN': 'NSE:NIFTY MS FIN SERV',
    'MFSL': 'NSE:NIFTY MS FIN SERV',
    'IEX': 'NSE:NIFTY MS FIN SERV',
    'SBICARD': 'NSE:NIFTY MS FIN SERV',
    'PAYTM': 'NSE:NIFTY MS FIN SERV',
    'YESBANK': 'NSE:NIFTY MS FIN SERV',
    'BANDHANBNK': 'NSE:NIFTY MS FIN SERV',
    'MCX': 'NSE:NIFTY MS FIN SERV',
    'ANGELONE': 'NSE:NIFTY MS FIN SERV',
    'ABCAPITAL': 'NSE:NIFTY MS FIN SERV',
    'RBLBANK': 'NSE:NIFTY MS FIN SERV',
    'CDSL': 'NSE:NIFTY MS FIN SERV',
    'LTF': 'NSE:NIFTY MS FIN SERV',
    'UNIONBANK': 'NSE:NIFTY MS FIN SERV',
    'POONAWALLA': 'NSE:NIFTY MS FIN SERV',
    'BANKINDIA': 'NSE:NIFTY MS FIN SERV',
    'INDIANB': 'NSE:NIFTY MS FIN SERV',
    'PEL': 'NSE:NIFTY MS FIN SERV',
    'HUDCO': 'NSE:NIFTY MS FIN SERV',
    'CAMS': 'NSE:NIFTY MS FIN SERV',
    'IDFCFIRSTB': 'NSE:NIFTY MS FIN SERV',
    'FEDERALBNK': 'NSE:NIFTY MS FIN SERV',
    'AUBANK': 'NSE:NIFTY MS FIN SERV',
    'BSE': 'NSE:NIFTY MS FIN SERV',
    'FORTIS': 'NSE:NIFTY HEALTHCARE',
    'LUPIN': 'NSE:NIFTY HEALTHCARE',
    'AUROPHARMA': 'NSE:NIFTY HEALTHCARE',
    'SUNPHARMA': 'NSE:NIFTY HEALTHCARE',
    'ALKEM': 'NSE:NIFTY HEALTHCARE',
    'CIPLA': 'NSE:NIFTY HEALTHCARE',
    'BIOCON': 'NSE:NIFTY HEALTHCARE',
    'DRREDDY': 'NSE:NIFTY HEALTHCARE',
    'TORNTPHARM': 'NSE:NIFTY HEALTHCARE',
    'SYNGENE': 'NSE:NIFTY HEALTHCARE',
    'ZYDUSLIFE': 'NSE:NIFTY HEALTHCARE',
    'APOLLOHOSP': 'NSE:NIFTY HEALTHCARE',
    'ABBOTINDIA': 'NSE:NIFTY HEALTHCARE',
    'IPCALAB': 'NSE:NIFTY HEALTHCARE',
    'GLENMARK': 'NSE:NIFTY HEALTHCARE',
    'GRANULES': 'NSE:NIFTY HEALTHCARE',
    'DIVISLAB': 'NSE:NIFTY HEALTHCARE',
    'MAXHEALTH': 'NSE:NIFTY HEALTHCARE',
    'LAURUSLABS': 'NSE:NIFTY HEALTHCARE',
    'MANKIND': 'NSE:NIFTY HEALTHCARE',
    'MEDANTA': 'NSE:NIFTY MIDSML HLTH',
    'JBCHEPHARM': 'NSE:NIFTY MIDSML HLTH',
    'RAINBOW': 'NSE:NIFTY MIDSML HLTH',
    'GLAXO': 'NSE:NIFTY MIDSML HLTH',
    'PFIZER': 'NSE:NIFTY MIDSML HLTH',
    'POLYMED': 'NSE:NIFTY MIDSML HLTH',
    'PPLPHARMA': 'NSE:NIFTY MIDSML HLTH',
    'ASTERDM': 'NSE:NIFTY MIDSML HLTH',
    'GLAND': 'NSE:NIFTY MIDSML HLTH',
    'LALPATHLAB': 'NSE:NIFTY MIDSML HLTH',
    'APLLTD': 'NSE:NIFTY MIDSML HLTH',
    'NH': 'NSE:NIFTY MIDSML HLTH',
    'NEULANDLAB': 'NSE:NIFTY MIDSML HLTH',
    'AJANTPHARM': 'NSE:NIFTY MIDSML HLTH',
    'KIMS': 'NSE:NIFTY MIDSML HLTH',
    'NATCOPHARM': 'NSE:NIFTY MIDSML HLTH',
    'BANKBARODA': 'NSE:NIFTY PSU BANK',
    'MAHABANK': 'NSE:NIFTY PSU BANK',
    'CANBK': 'NSE:NIFTY PSU BANK',
    'PSB': 'NSE:NIFTY PSU BANK',
    'CENTRALBK': 'NSE:NIFTY PSU BANK',
    'IOB': 'NSE:NIFTY PSU BANK',
    'PNB': 'NSE:NIFTY PSU BANK',
    'SBIN': 'NSE:NIFTY PSU BANK',
    'UCOBANK': 'NSE:NIFTY PSU BANK',
    'CROMPTON': 'NSE:NIFTY CONSR DURBL',
    'VGUARD': 'NSE:NIFTY CONSR DURBL',
    'TITAN': 'NSE:NIFTY CONSR DURBL',
    'KALYANKJIL': 'NSE:NIFTY CONSR DURBL',
    'BATAINDIA': 'NSE:NIFTY CONSR DURBL',
    'DIXON': 'NSE:NIFTY CONSR DURBL',
    'HAVELLS': 'NSE:NIFTY CONSR DURBL',
    'KAJARIACER': 'NSE:NIFTY CONSR DURBL',
    'CERA': 'NSE:NIFTY CONSR DURBL',
    'BLUESTARCO': 'NSE:NIFTY CONSR DURBL',
    'PGEL': 'NSE:NIFTY CONSR DURBL',
    'VOLTAS': 'NSE:NIFTY CONSR DURBL',
    'WHIRLPOOL': 'NSE:NIFTY CONSR DURBL',
    'AMBER': 'NSE:NIFTY CONSR DURBL',
    'CENTURYPLY': 'NSE:NIFTY CONSR DURBL',
    'UNITDSPR': 'NSE:NIFTY FMCG',
    'HINDUNILVR': 'NSE:NIFTY FMCG',
    'DABUR': 'NSE:NIFTY FMCG',
    'GODREJCP': 'NSE:NIFTY FMCG',
    'ITC': 'NSE:NIFTY FMCG',
    'NESTLEIND': 'NSE:NIFTY FMCG',
    'MARICO': 'NSE:NIFTY FMCG',
    'TATACONSUM': 'NSE:NIFTY FMCG',
    'PATANJALI': 'NSE:NIFTY FMCG',
    'BRITANNIA': 'NSE:NIFTY FMCG',
    'UBL': 'NSE:NIFTY FMCG',
    'VBL': 'NSE:NIFTY FMCG',
    'RADICO': 'NSE:NIFTY FMCG',
    'EMAMILTD': 'NSE:NIFTY FMCG',
    'COLPAL': 'NSE:NIFTY FMCG',
    'HDFCBANK': 'NSE:NIFTY PVT BANK',
    'KOTAKBANK': 'NSE:NIFTY PVT BANK',
    'AXISBANK': 'NSE:NIFTY PVT BANK',
    'ICICIBANK': 'NSE:NIFTY PVT BANK',
    'INDUSINDBK': 'NSE:NIFTY PVT BANK',
    'RELIANCE': 'NSE:NIFTY ENERGY',
    'NTPC': 'NSE:NIFTY ENERGY',
    'ONGC': 'NSE:NIFTY ENERGY',
    'POWERGRID': 'NSE:NIFTY ENERGY',
    'COALINDIA': 'NSE:NIFTY ENERGY',
    'ADANIPOWER': 'NSE:NIFTY ENERGY',
    'IOC': 'NSE:NIFTY ENERGY',
    'ADANIGREEN': 'NSE:NIFTY ENERGY',
    'BPCL': 'NSE:NIFTY ENERGY',
    'TATAPOWER': 'NSE:NIFTY ENERGY',
    'GAIL': 'NSE:NIFTY ENERGY',
    'ABB': 'NSE:NIFTY ENERGY',
    'ADANIENSOL': 'NSE:NIFTY ENERGY',
    'SIEMENS': 'NSE:NIFTY ENERGY',
    'PETRONET': 'NSE:NIFTY ENERGY',
    'CESC': 'NSE:NIFTY ENERGY',
    'IGL': 'NSE:NIFTY ENERGY',
    'JSWENERGY': 'NSE:NIFTY ENERGY',
    'OIL': 'NSE:NIFTY ENERGY',
    'MGL': 'NSE:NIFTY ENERGY',
    'POWERINDIA': 'NSE:NIFTY ENERGY',
    'GVT&D': 'NSE:NIFTY ENERGY',
    'AEGISLOG': 'NSE:NIFTY ENERGY',
    'THERMAX': 'NSE:NIFTY ENERGY',
    'CGPOWER': 'NSE:NIFTY ENERGY',
    'BHEL': 'NSE:NIFTY ENERGY',
    'NLCINDIA': 'NSE:NIFTY ENERGY',
    'JPPOWER': 'NSE:NIFTY ENERGY',
    'SUZLON': 'NSE:NIFTY ENERGY',
    'SJVN': 'NSE:NIFTY ENERGY',
    'GSPL': 'NSE:NIFTY ENERGY',
    'CASTROLIND': 'NSE:NIFTY ENERGY',
    'HINDPETRO': 'NSE:NIFTY ENERGY',
    'INOXWIND': 'NSE:NIFTY ENERGY',
    'GUJGASLTD': 'NSE:NIFTY ENERGY',
    'NHPC': 'NSE:NIFTY CPSE',
    'BEL': 'NSE:NIFTY CPSE',
    'NBCC': 'NSE:NIFTY CPSE',
    'COCHINSHIP': 'NSE:NIFTY CPSE',
    'SONATSOFTW': 'NSE:NIFTY MS IT TELCM',
    'BHARTIHEXA': 'NSE:NIFTY MS IT TELCM',
    'LTTS': 'NSE:NIFTY MS IT TELCM',
    'INDUSTOWER': 'NSE:NIFTY MS IT TELCM',
    'TATACOMM': 'NSE:NIFTY MS IT TELCM',
    'INTELLECT': 'NSE:NIFTY MS IT TELCM',
    'TATAELXSI': 'NSE:NIFTY MS IT TELCM',
    'TATATECH': 'NSE:NIFTY MS IT TELCM',
    'CYIENT': 'NSE:NIFTY MS IT TELCM',
    'IDEA': 'NSE:NIFTY MS IT TELCM',
    'KPITTECH': 'NSE:NIFTY MS IT TELCM',
    'BSOFT': 'NSE:NIFTY MS IT TELCM',
    'AFFLE': 'NSE:NIFTY MS IT TELCM',
    'HFCL': 'NSE:NIFTY MS IT TELCM',
    'TEJASNET': 'NSE:NIFTY MS IT TELCM',
    'ZENSARTECH': 'NSE:NIFTY MS IT TELCM',
    'HAL': 'NSE:NIFTY IND DEFENCE',
    'MAZDOCK': 'NSE:NIFTY IND DEFENCE',
    'BEML': 'NSE:NIFTY IND DEFENCE',
    'BDL': 'NSE:NIFTY IND DEFENCE',
    'SOLARINDS': 'NSE:NIFTY IND DEFENCE',
    'GRSE': 'NSE:NIFTY IND DEFENCE',
    'ASTRAMICRO': 'NSE:NIFTY IND DEFENCE',
    'UNIMECH': 'NSE:NIFTY IND DEFENCE',
    'DYNAMATECH': 'NSE:NIFTY IND DEFENCE',
    'DATAPATTNS': 'NSE:NIFTY IND DEFENCE',
    'MTARTECH': 'NSE:NIFTY IND DEFENCE',
    'CYIENTDLM': 'NSE:NIFTY IND DEFENCE',
    'ZENTEC': 'NSE:NIFTY IND DEFENCE',
    'MIDHANI': 'NSE:NIFTY IND DEFENCE',
    'DCXINDIA': 'NSE:NIFTY IND DEFENCE',
    'ZEEL': 'NSE:NIFTY MEDIA',
    'NAZARA': 'NSE:NIFTY MEDIA',
    'DBCORP': 'NSE:NIFTY MEDIA',
    'TIPSMUSIC': 'NSE:NIFTY MEDIA',
    'PVRINOX': 'NSE:NIFTY MEDIA',
    'NETWORK18': 'NSE:NIFTY MEDIA',
    'HATHWAY': 'NSE:NIFTY MEDIA',
    'SUNTV': 'NSE:NIFTY MEDIA',
    'SAREGAMA': 'NSE:NIFTY MEDIA',
    'BHARTIARTL': 'NSE:NIFTY IND DIGITAL',
    'INDIAMART': 'NSE:NIFTY IND DIGITAL',
    'IRCTC': 'NSE:NIFTY IND DIGITAL',
    'NAUKRI': 'NSE:NIFTY IND DIGITAL',
    'NYKAA': 'NSE:NIFTY IND DIGITAL',
    'SWIGGY': 'NSE:NIFTY IND DIGITAL',
    'ETERNAL': 'NSE:NIFTY IND DIGITAL',
    'JUBLFOOD': 'NSE:NIFTY IND TOURISM',
    'DEVYANI': 'NSE:NIFTY IND TOURISM',
    'INDHOTEL': 'NSE:NIFTY IND TOURISM',
    'INDIGO': 'NSE:NIFTY IND TOURISM',
    'DBREALTY': 'NSE:NIFTY IND TOURISM',
    'SAPPHIRE': 'NSE:NIFTY IND TOURISM',
    'TBOTEK': 'NSE:NIFTY IND TOURISM',
    'EIHOTEL': 'NSE:NIFTY IND TOURISM',
    'LEMONTREE': 'NSE:NIFTY IND TOURISM',
    'GMRAIRPORT': 'NSE:NIFTY IND TOURISM',
    'CHALET': 'NSE:NIFTY IND TOURISM',
    'BLS': 'NSE:NIFTY IND TOURISM',
    'WESTLIFE': 'NSE:NIFTY IND TOURISM',
    'NAM-INDIA': 'NSE:NIFTY CAPITAL MKT',
    '360ONE': 'NSE:NIFTY CAPITAL MKT',
    'ANANDRATHI': 'NSE:NIFTY CAPITAL MKT',
    'NUVAMA': 'NSE:NIFTY CAPITAL MKT',
    'ABSLAMC': 'NSE:NIFTY CAPITAL MKT',
    'UTIAMC': 'NSE:NIFTY CAPITAL MKT',
    'KFINTECH': 'NSE:NIFTY CAPITAL MKT',
    'ATGL': 'NSE:NIFTY OIL AND GAS',
    'UPL': 'NSE:NIFTY INDIA MFG',
    'COROMANDEL': 'NSE:NIFTY INDIA MFG',
    'DEEPAKNTR': 'NSE:NIFTY INDIA MFG',
    'EXIDEIND': 'NSE:NIFTY INDIA MFG',
    'CUMMINSIND': 'NSE:NIFTY INDIA MFG',
    'POLYCAB': 'NSE:NIFTY INDIA MFG',
    'TATACHEM': 'NSE:NIFTY INDIA MFG',
    'ESCORTS': 'NSE:NIFTY INDIA MFG',
    'SRF': 'NSE:NIFTY INDIA MFG',
    'PIIND': 'NSE:NIFTY INDIA MFG',
    'KPRMILL': 'NSE:NIFTY INDIA MFG',
    'KEI': 'NSE:NIFTY INDIA MFG',
    'ASTRAL': 'NSE:NIFTY INDIA MFG',
    'LINDEINDIA': 'NSE:NIFTY INDIA MFG',
    'HSCL': 'NSE:NIFTY INDIA MFG',
    'AIAENG': 'NSE:NIFTY INDIA MFG',
    'PIDILITIND': 'NSE:NIFTY INDIA MFG',
    'PAGEIND': 'NSE:NIFTY INDIA MFG',
    'HONAUT': 'NSE:NIFTY INDIA MFG',
    'ABREL': 'NSE:NIFTY INDIA MFG',
    'KAYNES': 'NSE:NIFTY INDIA MFG',
    'SUPREMEIND': 'NSE:NIFTY INDIA MFG',
    'FLUOROCHEM': 'NSE:NIFTY INDIA MFG'
}

# NSE sector index symbols
INDEX_SYMBOLS = [
    'NSE:NIFTY METAL', 'NSE:NIFTY INDIA MFG', 'NSE:NIFTY FINSEREXBNK', 'NSE:NIFTY INFRA',
    'NSE:NIFTY MS FIN SERV', 'NSE:NIFTY HEALTHCARE', 'NSE:NIFTY MIDSML HLTH', 'NSE:NIFTY PSU BANK',
    'NSE:NIFTY CONSR DURBL', 'NSE:NIFTY FMCG', 'NSE:NIFTY PVT BANK', 'NSE:NIFTY ENERGY','NSE:NIFTY IT','NSE:NIFTY CPSE','NSE:NIFTY MS IT TELCM', 'NSE:NIFTY IND DEFENCE','NSE:NIFTY AUTO', 'NSE:NIFTY BANK', 'NSE:NIFTY MEDIA',
    'NSE:NIFTY IND DIGITAL', 'NSE:NIFTY PHARMA', 'NSE:NIFTY IND TOURISM', 'NSE:NIFTY CAPITAL MKT','NSE:NIFTY OIL AND GAS'
]
# New list of F&O stocks specifically for simulation
SIMULATION_FNO_STOCKS = [
    'RELIANCE', 'HDFCBANK', 'ICICIBANK', 'INFY', 'TCS', 'HINDUNILVR',
    'ITC', 'KOTAKBANK', 'SBIN', 'BHARTIARTL', 'LT', 'AXISBANK',
    'BAJFINANCE', 'MARUTI', 'ASIANPAINT', 'HCLTECH', 'TITAN', 'TATAMOTORS',
    'SUNPHARMA', 'ADANIENT'
]
NIFTY50_STOCKS = [
    "ADANIENT", "ADANIPORTS", "ASIANPAINT", "AXISBANK", "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV",
    "BPCL", "BHARTIARTL", "BRITANNIA", "CIPLA", "COALINDIA", "DIVISLAB", "DRREDDY", "EICHERMOT",
    "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HEROMOTOCO", "HINDALCO", "HINDUNILVR", "ICICIBANK",
    "ITC", "INDUSINDBK", "INFY", "JSWSTEEL", "KOTAKBANK", "LT", "M&M", "MARUTI", "NTPC", "NESTLEIND",
    "ONGC", "POWERGRID", "RELIANCE", "SBILIFE", "SBIN", "SUNPHARMA", "TCS", "TATACONSUM", "TATAMOTORS",
    "TATASTEEL", "TECHM", "TITAN", "UPL", "ULTRACEMCO", "WIPRO"
]
# Logging Configuration
# Logging Configuration
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {message}',
            'style': '{',
        },
        'order_format': {
            'format': '{asctime} - {message}',
            'style': '{',
        }
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'order_file': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': os.path.join(BASE_DIR, 'orders.log'),
            'formatter': 'order_format',
        },
        'simulation_file': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': os.path.join(BASE_DIR, 'simulation.log'),
            'formatter': 'order_format',
        },
    },
    'loggers': {
        'trading.views': {
            'handlers': ['order_file'],
            'level': 'INFO',
            'propagate': True,
        },
        'trading.simulation': {
            'handlers': ['simulation_file'],
            'level': 'INFO',
            'propagate': True,
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
}