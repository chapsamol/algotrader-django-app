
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


# STOCK_INDEX_MAPPING = {
#     'TVSMOTOR': 'NIFTY AUTO',
#     'MARUTI': 'NIFTY AUTO',
#     'M&M': 'NIFTY AUTO',
#     'TATAMOTORS': 'NIFTY AUTO',
#     'BAJAJ-AUTO': 'NIFTY AUTO',
#     'EICHERMOT': 'NIFTY AUTO',
#     'HEROMOTOCO': 'NIFTY AUTO',
#     'TIINDIA': 'NIFTY AUTO',
#     'ASHOKLEY': 'NIFTY AUTO',
#     'BHARATFORG': 'NIFTY AUTO',
#     'MRF': 'NIFTY AUTO',
#     'MOTHERSON': 'NIFTY AUTO',
#     'SONACOMS': 'NIFTY AUTO',
#     'BALKRISIND': 'NIFTY AUTO',
#     'BOSCHLTD': 'NIFTY AUTO',
#     'TCS': 'NIFTY IT',
#     'INFY': 'NIFTY IT',
#     'HCLTECH': 'NIFTY IT',
#     'WIPRO': 'NIFTY IT',
#     'TECHM': 'NIFTY IT',
#     'LTIM': 'NIFTY IT',
#     'PERSISTENT': 'NIFTY IT',
#     'MPHASIS': 'NIFTY IT',
#     'COFORGE': 'NIFTY IT',
#     'OFSS': 'NIFTY IT',
#     'ADANIENT': 'NIFTY METAL',
#     'APLAPOLLO': 'NIFTY METAL',
#     'HINDALCO': 'NIFTY METAL',
#     'HINDCOPPER': 'NIFTY METAL',
#     'HINDZINC': 'NIFTY METAL',
#     'JINDALSTEL': 'NIFTY METAL',
#     'JSL': 'NIFTY METAL',
#     'JSWSTEEL': 'NIFTY METAL',
#     'LLOYDSME': 'NIFTY METAL',
#     'NATIONALUM': 'NIFTY METAL',
#     'NMDC': 'NIFTY METAL',
#     'RATNAMANI': 'NIFTY METAL',
#     'SAIL': 'NIFTY METAL',
#     'TATASTEEL': 'NIFTY METAL',
#     'VEDL': 'NIFTY METAL',
#     'BAJFINANCE': 'NIFTY FINSEREXBNK',
#     'BAJAJFINSV': 'NIFTY FINSEREXBNK',
#     'HDFCLIFE': 'NIFTY FINSEREXBNK',
#     'ICICIPRULI': 'NIFTY FINSEREXBNK',
#     'SBILIFE': 'NIFTY FINSEREXBNK',
#     'HDFCAMC': 'NIFTY FINSEREXBNK',
#     'ICICIGI': 'NIFTY FINSEREXBNK',
#     'CHOLAFIN': 'NIFTY FINSEREXBNK',
#     'MUTHOOTFIN': 'NIFTY FINSEREXBNK',
#     'RECLTD': 'NIFTY FINSEREXBNK',
#     'PFC': 'NIFTY FINSEREXBNK',
#     'LICHSGFIN': 'NIFTY FINSEREXBNK',
#     'SHRIRAMFIN': 'NIFTY FINSEREXBNK',
#     'SUNDARMFIN': 'NIFTY FINSEREXBNK',
#     'CANFINHOME': 'NIFTY FINSEREXBNK',
#     'IIFL': 'NIFTY FINSEREXBNK',
#     'MANAPPURAM': 'NIFTY FINSEREXBNK',
#     'MOTILALOFS': 'NIFTY FINSEREXBNK',
#     'CREDITACC': 'NIFTY FINSEREXBNK',
#     'POLICYBZR': 'NIFTY MS FIN SERV',
#     'M&MFIN': 'NIFTY MS FIN SERV',
#     'MFSL': 'NIFTY MS FIN SERV',
#     'IEX': 'NIFTY MS FIN SERV',
#     'SBICARD': 'NIFTY MS FIN SERV',
#     'PAYTM': 'NIFTY MS FIN SERV',
#     'YESBANK': 'NIFTY MS FIN SERV',
#     'BANDHANBNK': 'NIFTY MS FIN SERV',
#     'MCX': 'NIFTY MS FIN SERV',
#     'ANGELONE': 'NIFTY MS FIN SERV',
#     'ABCAPITAL': 'NIFTY MS FIN SERV',
#     'RBLBANK': 'NIFTY MS FIN SERV',
#     'CDSL': 'NIFTY MS FIN SERV',
#     'LTF': 'NIFTY MS FIN SERV',
#     'UNIONBANK': 'NIFTY MS FIN SERV',
#     'POONAWALLA': 'NIFTY MS FIN SERV',
#     'BANKINDIA': 'NIFTY MS FIN SERV',
#     'INDIANB': 'NIFTY MS FIN SERV',
#     'PEL': 'NIFTY MS FIN SERV',
#     'HUDCO': 'NIFTY MS FIN SERV',
#     'CAMS': 'NIFTY MS FIN SERV',
#     'IDFCFIRSTB': 'NIFTY MS FIN SERV',
#     'FEDERALBNK': 'NIFTY MS FIN SERV',
#     'AUBANK': 'NIFTY MS FIN SERV',
#     'BSE': 'NIFTY MS FIN SERV',
#     'FORTIS': 'NIFTY HEALTHCARE',
#     'LUPIN': 'NIFTY HEALTHCARE',
#     'AUROPHARMA': 'NIFTY HEALTHCARE',
#     'SUNPHARMA': 'NIFTY HEALTHCARE',
#     'ALKEM': 'NIFTY HEALTHCARE',
#     'CIPLA': 'NIFTY HEALTHCARE',
#     'BIOCON': 'NIFTY HEALTHCARE',
#     'DRREDDY': 'NIFTY HEALTHCARE',
#     'TORNTPHARM': 'NIFTY HEALTHCARE',
#     'SYNGENE': 'NIFTY HEALTHCARE',
#     'ZYDUSLIFE': 'NIFTY HEALTHCARE',
#     'APOLLOHOSP': 'NIFTY HEALTHCARE',
#     'ABBOTINDIA': 'NIFTY HEALTHCARE',
#     'IPCALAB': 'NIFTY HEALTHCARE',
#     'GLENMARK': 'NIFTY HEALTHCARE',
#     'GRANULES': 'NIFTY HEALTHCARE',
#     'DIVISLAB': 'NIFTY HEALTHCARE',
#     'MAXHEALTH': 'NIFTY HEALTHCARE',
#     'LAURUSLABS': 'NIFTY HEALTHCARE',
#     'MANKIND': 'NIFTY HEALTHCARE',
#     'MEDANTA': 'NIFTY MIDSML HLTH',
#     'JBCHEPHARM': 'NIFTY MIDSML HLTH',
#     'RAINBOW': 'NIFTY MIDSML HLTH',
#     'GLAXO': 'NIFTY MIDSML HLTH',
#     'PFIZER': 'NIFTY MIDSML HLTH',
#     'POLYMED': 'NIFTY MIDSML HLTH',
#     'PPLPHARMA': 'NIFTY MIDSML HLTH',
#     'ASTERDM': 'NIFTY MIDSML HLTH',
#     'GLAND': 'NIFTY MIDSML HLTH',
#     'LALPATHLAB': 'NIFTY MIDSML HLTH',
#     'APLLTD': 'NIFTY MIDSML HLTH',
#     'NH': 'NIFTY MIDSML HLTH',
#     'NEULANDLAB': 'NIFTY MIDSML HLTH',
#     'AJANTPHARM': 'NIFTY MIDSML HLTH',
#     'KIMS': 'NIFTY MIDSML HLTH',
#     'NATCOPHARM': 'NIFTY MIDSML HLTH',
#     'BANKBARODA': 'NIFTY PSU BANK',
#     'MAHABANK': 'NIFTY PSU BANK',
#     'CANBK': 'NIFTY PSU BANK',
#     'PSB': 'NIFTY PSU BANK',
#     'CENTRALBK': 'NIFTY PSU BANK',
#     'IOB': 'NIFTY PSU BANK',
#     'PNB': 'NIFTY PSU BANK',
#     'SBIN': 'NIFTY PSU BANK',
#     'UCOBANK': 'NIFTY PSU BANK',
#     'CROMPTON': 'NIFTY CONSR DURBL',
#     'VGUARD': 'NIFTY CONSR DURBL',
#     'TITAN': 'NIFTY CONSR DURBL',
#     'KALYANKJIL': 'NIFTY CONSR DURBL',
#     'BATAINDIA': 'NIFTY CONSR DURBL',
#     'DIXON': 'NIFTY CONSR DURBL',
#     'HAVELLS': 'NIFTY CONSR DURBL',
#     'KAJARIACER': 'NIFTY CONSR DURBL',
#     'CERA': 'NIFTY CONSR DURBL',
#     'BLUESTARCO': 'NIFTY CONSR DURBL',
#     'PGEL': 'NIFTY CONSR DURBL',
#     'VOLTAS': 'NIFTY CONSR DURBL',
#     'WHIRLPOOL': 'NIFTY CONSR DURBL',
#     'AMBER': 'NIFTY CONSR DURBL',
#     'CENTURYPLY': 'NIFTY CONSR DURBL',
#     'UNITDSPR': 'NIFTY FMCG',
#     'HINDUNILVR': 'NIFTY FMCG',
#     'DABUR': 'NIFTY FMCG',
#     'GODREJCP': 'NIFTY FMCG',
#     'ITC': 'NIFTY FMCG',
#     'NESTLEIND': 'NIFTY FMCG',
#     'MARICO': 'NIFTY FMCG',
#     'TATACONSUM': 'NIFTY FMCG',
#     'PATANJALI': 'NIFTY FMCG',
#     'BRITANNIA': 'NIFTY FMCG',
#     'UBL': 'NIFTY FMCG',
#     'VBL': 'NIFTY FMCG',
#     'RADICO': 'NIFTY FMCG',
#     'EMAMILTD': 'NIFTY FMCG',
#     'COLPAL': 'NIFTY FMCG',
#     'HDFCBANK': 'NIFTY PVT BANK',
#     'KOTAKBANK': 'NIFTY PVT BANK',
#     'AXISBANK': 'NIFTY PVT BANK',
#     'ICICIBANK': 'NIFTY PVT BANK',
#     'INDUSINDBK': 'NIFTY PVT BANK',
#     'RELIANCE': 'NIFTY ENERGY',
#     'NTPC': 'NIFTY ENERGY',
#     'ONGC': 'NIFTY ENERGY',
#     'POWERGRID': 'NIFTY ENERGY',
#     'COALINDIA': 'NIFTY ENERGY',
#     'ADANIPOWER': 'NIFTY ENERGY',
#     'IOC': 'NIFTY ENERGY',
#     'ADANIGREEN': 'NIFTY ENERGY',
#     'BPCL': 'NIFTY ENERGY',
#     'TATAPOWER': 'NIFTY ENERGY',
#     'GAIL': 'NIFTY ENERGY',
#     'ABB': 'NIFTY ENERGY',
#     'ADANIENSOL': 'NIFTY ENERGY',
#     'SIEMENS': 'NIFTY ENERGY',
#     'PETRONET': 'NIFTY ENERGY',
#     'CESC': 'NIFTY ENERGY',
#     'IGL': 'NIFTY ENERGY',
#     'JSWENERGY': 'NIFTY ENERGY',
#     'OIL': 'NIFTY ENERGY',
#     'MGL': 'NIFTY ENERGY',
#     'POWERINDIA': 'NIFTY ENERGY',
#     'GVT&D': 'NIFTY ENERGY',
#     'AEGISLOG': 'NIFTY ENERGY',
#     'THERMAX': 'NIFTY ENERGY',
#     'CGPOWER': 'NIFTY ENERGY',
#     'BHEL': 'NIFTY ENERGY',
#     'NLCINDIA': 'NIFTY ENERGY',
#     'JPPOWER': 'NIFTY ENERGY',
#     'SUZLON': 'NIFTY ENERGY',
#     'SJVN': 'NIFTY ENERGY',
#     'GSPL': 'NIFTY ENERGY',
#     'CASTROLIND': 'NIFTY ENERGY',
#     'HINDPETRO': 'NIFTY ENERGY',
#     'INOXWIND': 'NIFTY ENERGY',
#     'GUJGASLTD': 'NIFTY ENERGY',
#     'NHPC': 'NIFTY CPSE',
#     'BEL': 'NIFTY CPSE',
#     'NBCC': 'NIFTY CPSE',
#     'COCHINSHIP': 'NIFTY CPSE',
#     'SONATSOFTW': 'NIFTY MS IT TELCM',
#     'BHARTIHEXA': 'NIFTY MS IT TELCM',
#     'LTTS': 'NIFTY MS IT TELCM',
#     'INDUSTOWER': 'NIFTY MS IT TELCM',
#     'TATACOMM': 'NIFTY MS IT TELCM',
#     'INTELLECT': 'NIFTY MS IT TELCM',
#     'TATAELXSI': 'NIFTY MS IT TELCM',
#     'TATATECH': 'NIFTY MS IT TELCM',
#     'CYIENT': 'NIFTY MS IT TELCM',
#     'IDEA': 'NIFTY MS IT TELCM',
#     'KPITTECH': 'NIFTY MS IT TELCM',
#     'BSOFT': 'NIFTY MS IT TELCM',
#     'AFFLE': 'NIFTY MS IT TELCM',
#     'HFCL': 'NIFTY MS IT TELCM',
#     'TEJASNET': 'NIFTY MS IT TELCM',
#     'ZENSARTECH': 'NIFTY MS IT TELCM',
#     'HAL': 'NIFTY IND DEFENCE',
#     'MAZDOCK': 'NIFTY IND DEFENCE',
#     'BEML': 'NIFTY IND DEFENCE',
#     'BDL': 'NIFTY IND DEFENCE',
#     'SOLARINDS': 'NIFTY IND DEFENCE',
#     'GRSE': 'NIFTY IND DEFENCE',
#     'ASTRAMICRO': 'NIFTY IND DEFENCE',
#     'UNIMECH': 'NIFTY IND DEFENCE',
#     'DYNAMATECH': 'NIFTY IND DEFENCE',
#     'DATAPATTNS': 'NIFTY IND DEFENCE',
#     'MTARTECH': 'NIFTY IND DEFENCE',
#     'CYIENTDLM': 'NIFTY IND DEFENCE',
#     'ZENTEC': 'NIFTY IND DEFENCE',
#     'MIDHANI': 'NIFTY IND DEFENCE',
#     'DCXINDIA': 'NIFTY IND DEFENCE',
#     'ZEEL': 'NIFTY MEDIA',
#     'NAZARA': 'NIFTY MEDIA',
#     'DBCORP': 'NIFTY MEDIA',
#     'TIPSMUSIC': 'NIFTY MEDIA',
#     'PVRINOX': 'NIFTY MEDIA',
#     'NETWORK18': 'NIFTY MEDIA',
#     'HATHWAY': 'NIFTY MEDIA',
#     'SUNTV': 'NIFTY MEDIA',
#     'SAREGAMA': 'NIFTY MEDIA',
#     'BHARTIARTL': 'NIFTY IND DIGITAL',
#     'INDIAMART': 'NIFTY IND DIGITAL',
#     'IRCTC': 'NIFTY IND DIGITAL',
#     'NAUKRI': 'NIFTY IND DIGITAL',
#     'NYKAA': 'NIFTY IND DIGITAL',
#     'SWIGGY': 'NIFTY IND DIGITAL',
#     'ETERNAL': 'NIFTY IND DIGITAL',
#     'JUBLFOOD': 'NIFTY IND TOURISM',
#     'DEVYANI': 'NIFTY IND TOURISM',
#     'INDHOTEL': 'NIFTY IND TOURISM',
#     'INDIGO': 'NIFTY IND TOURISM',
#     'DBREALTY': 'NIFTY IND TOURISM',
#     'SAPPHIRE': 'NIFTY IND TOURISM',
#     'TBOTEK': 'NIFTY IND TOURISM',
#     'EIHOTEL': 'NIFTY IND TOURISM',
#     'LEMONTREE': 'NIFTY IND TOURISM',
#     'GMRAIRPORT': 'NIFTY IND TOURISM',
#     'CHALET': 'NIFTY IND TOURISM',
#     'BLS': 'NIFTY IND TOURISM',
#     'WESTLIFE': 'NIFTY IND TOURISM',
#     'NAM-INDIA': 'NIFTY CAPITAL MKT',
#     '360ONE': 'NIFTY CAPITAL MKT',
#     'ANANDRATHI': 'NIFTY CAPITAL MKT',
#     'NUVAMA': 'NIFTY CAPITAL MKT',
#     'ABSLAMC': 'NIFTY CAPITAL MKT',
#     'UTIAMC': 'NIFTY CAPITAL MKT',
#     'KFINTECH': 'NIFTY CAPITAL MKT',
#     'ATGL': 'NIFTY OIL AND GAS',
#     'UPL': 'NIFTY INDIA MFG',
#     'COROMANDEL': 'NIFTY INDIA MFG',
#     'DEEPAKNTR': 'NIFTY INDIA MFG',
#     'EXIDEIND': 'NIFTY INDIA MFG',
#     'CUMMINSIND': 'NIFTY INDIA MFG',
#     'POLYCAB': 'NIFTY INDIA MFG',
#     'TATACHEM': 'NIFTY INDIA MFG',
#     'ESCORTS': 'NIFTY INDIA MFG',
#     'SRF': 'NIFTY INDIA MFG',
#     'PIIND': 'NIFTY INDIA MFG',
#     'KPRMILL': 'NIFTY INDIA MFG',
#     'KEI': 'NIFTY INDIA MFG',
#     'ASTRAL': 'NIFTY INDIA MFG',
#     'HSCL': 'NIFTY INDIA MFG',
#     'AIAENG': 'NIFTY INDIA MFG',
#     'PIDILITIND': 'NIFTY INDIA MFG',
#     'PAGEIND': 'NIFTY INDIA MFG',
#     'HONAUT': 'NIFTY INDIA MFG',
#     'ABREL': 'NIFTY INDIA MFG',
#     'KAYNES': 'NIFTY INDIA MFG',
#     'SUPREMEIND': 'NIFTY INDIA MFG',
#     'FLUOROCHEM': 'NIFTY INDIA MFG'
# }
# # NSE sector index symbols
# INDEX_SYMBOLS = [
#     'NIFTY METAL', 'NIFTY INDIA MFG', 'NIFTY FINSEREXBNK', 'NIFTY INFRA',
#     'NIFTY MS FIN SERV', 'NIFTY HEALTHCARE', 'NIFTY MIDSML HLTH', 'NIFTY PSU BANK',
#     'NIFTY CONSR DURBL', 'NIFTY FMCG', 'NIFTY PVT BANK', 'NIFTY ENERGY',
#     'NIFTY IT', 'NIFTY CPSE', 'NIFTY MS IT TELCM', 'NIFTY IND DEFENCE',
#     'NIFTY AUTO', 'NIFTY BANK', 'NIFTY MEDIA', 'NIFTY IND DIGITAL',
#     'NIFTY PHARMA', 'NIFTY IND TOURISM', 'NIFTY CAPITAL MKT', 'NIFTY OIL AND GAS'
# ]



STOCK_INDEX_MAPPING = {
    'TVSMOTOR': 'NIFTYAUTO', 'MARUTI': 'NIFTYAUTO', 'M&M': 'NIFTYAUTO', 'TATAMOTORS': 'NIFTYAUTO',
    'BAJAJ-AUTO': 'NIFTYAUTO', 'EICHERMOT': 'NIFTYAUTO', 'HEROMOTOCO': 'NIFTYAUTO', 'TIINDIA': 'NIFTYAUTO',
    'ASHOKLEY': 'NIFTYAUTO', 'BHARATFORG': 'NIFTYAUTO', 'MRF': 'NIFTYAUTO', 'MOTHERSON': 'NIFTYAUTO',
    'SONACOMS': 'NIFTYAUTO', 'BALKRISIND': 'NIFTYAUTO', 'BOSCHLTD': 'NIFTYAUTO',
    'TCS': 'NIFTYIT', 'INFY': 'NIFTYIT', 'HCLTECH': 'NIFTYIT', 'WIPRO': 'NIFTYIT', 'TECHM': 'NIFTYIT',
    'LTIM': 'NIFTYIT', 'PERSISTENT': 'NIFTYIT', 'MPHASIS': 'NIFTYIT', 'COFORGE': 'NIFTYIT', 'OFSS': 'NIFTYIT',
    'ADANIENT': 'NIFTYMETAL', 'APLAPOLLO': 'NIFTYMETAL', 'HINDALCO': 'NIFTYMETAL', 'HINDCOPPER': 'NIFTYMETAL',
    'HINDZINC': 'NIFTYMETAL', 'JINDALSTEL': 'NIFTYMETAL', 'JSL': 'NIFTYMETAL', 'JSWSTEEL': 'NIFTYMETAL',
    'LLOYDSME': 'NIFTYMETAL', 'NATIONALUM': 'NIFTYMETAL', 'NMDC': 'NIFTYMETAL', 'RATNAMANI': 'NIFTYMETAL',
    'SAIL': 'NIFTYMETAL', 'TATASTEEL': 'NIFTYMETAL', 'VEDL': 'NIFTYMETAL',
    'HDFCBANK': 'NIFTYBANK', 'KOTAKBANK': 'NIFTYBANK', 'AXISBANK': 'NIFTYBANK', 'ICICIBANK': 'NIFTYBANK',
    'INDUSINDBK': 'NIFTYBANK', 'SBIN': 'NIFTYBANK', 'BANKBARODA': 'NIFTYBANK', 'PNB': 'NIFTYBANK',
    'CANBK': 'NIFTYBANK',
    'RELIANCE': 'NIFTYENERGY', 'NTPC': 'NIFTYENERGY', 'ONGC': 'NIFTYENERGY', 'POWERGRID': 'NIFTYENERGY',
    'COALINDIA': 'NIFTYENERGY', 'ADANIPOWER': 'NIFTYENERGY', 'IOC': 'NIFTYENERGY', 'ADANIGREEN': 'NIFTYENERGY',
    'BPCL': 'NIFTYENERGY', 'TATAPOWER': 'NIFTYENERGY', 'GAIL': 'NIFTYENERGY', 'JSWENERGY': 'NIFTYENERGY',
    'OIL': 'NIFTYENERGY', 'SUZLON': 'NIFTYENERGY', 'SJVN': 'NIFTYENERGY', 'GUJGASLTD': 'NIFTYENERGY',
    'HINDUNILVR': 'NIFTYFMCG', 'DABUR': 'NIFTYFMCG', 'GODREJCP': 'NIFTYFMCG', 'ITC': 'NIFTYFMCG',
    'NESTLEIND': 'NIFTYFMCG', 'MARICO': 'NIFTYFMCG', 'TATACONSUM': 'NIFTYFMCG', 'BRITANNIA': 'NIFTYFMCG',
    'UBL': 'NIFTYFMCG', 'VBL': 'NIFTYFMCG', 'EMAMILTD': 'NIFTYFMCG', 'COLPAL': 'NIFTYFMCG',
    'FORTIS': 'NIFTYHEALTHCARE', 'LUPIN': 'NIFTYHEALTHCARE', 'AUROPHARMA': 'NIFTYHEALTHCARE',
    'SUNPHARMA': 'NIFTYHEALTHCARE', 'ALKEM': 'NIFTYHEALTHCARE', 'CIPLA': 'NIFTYHEALTHCARE',
    'BIOCON': 'NIFTYHEALTHCARE', 'DRREDDY': 'NIFTYHEALTHCARE', 'TORNTPHARM': 'NIFTYHEALTHCARE',
    'SYNGENE': 'NIFTYHEALTHCARE', 'ZYDUSLIFE': 'NIFTYHEALTHCARE', 'APOLLOHOSP': 'NIFTYHEALTHCARE',
    'ABBOTINDIA': 'NIFTYHEALTHCARE', 'IPCALAB': 'NIFTYHEALTHCARE', 'GLENMARK': 'NIFTYHEALTHCARE',
    'DIVISLAB': 'NIFTYHEALTHCARE', 'MAXHEALTH': 'NIFTYHEALTHCARE', 'LAURUSLABS': 'NIFTYHEALTHCARE',
    'MANKIND': 'NIFTYHEALTHCARE',
    'BHARTIARTL': 'NIFTYINDDIGITAL', 'INDIAMART': 'NIFTYINDDIGITAL', 'IRCTC': 'NIFTYINDDIGITAL',
    'NAUKRI': 'NIFTYINDDIGITAL', 'NYKAA': 'NIFTYINDDIGITAL',
    'ZEEL': 'NIFTYMEDIA', 'NAZARA': 'NIFTYMEDIA', 'PVRINOX': 'NIFTYMEDIA', 'NETWORK18': 'NIFTYMEDIA',
    'SUNTV': 'NIFTYMEDIA',
    'UPL': 'NIFTYINDIAMFG', 'COROMANDEL': 'NIFTYINDIAMFG', 'EXIDEIND': 'NIFTYINDIAMFG',
    'POLYCAB': 'NIFTYINDIAMFG', 'SRF': 'NIFTYINDIAMFG', 'PIIND': 'NIFTYINDIAMFG',
    'ASTRAL': 'NIFTYINDIAMFG', 'PIDILITIND': 'NIFTYINDIAMFG', 'KAYNES': 'NIFTYINDIAMFG',
    'SUPREMEIND': 'NIFTYINDIAMFG',
}

# --- FIX: Removed spaces from all index names ---
INDEX_SYMBOLS = [
    'NIFTYMETAL', 'NIFTYINDIAMFG', 'NIFTYFINSEREXBNK', 'NIFTYINFRA',
    'NIFTYMSFINSERV', 'NIFTYHEALTHCARE', 'NIFTYMIDSMLHLTH', 'NIFTYPSUBANK',
    'NIFTYCONSRDURBL', 'NIFTYFMCG', 'NIFTYPVTBANK', 'NIFTYENERGY',
    'NIFTYIT', 'NIFTYCPSE', 'NIFTYMSITTELCM', 'NIFTYINDDEFENCE',
    'NIFTYAUTO', 'NIFTYBANK', 'NIFTYMEDIA', 'NIFTYINDDIGITAL',
    'NIFTYPHARMA', 'NIFTYINDTOURISM', 'NIFTYCAPITALMKT', 'NIFTYOILANDGAS'
]
# New list of F&O stocks specifically for simulation
SIMULATION_FNO_STOCKS = [
    'RELIANCE', 'HDFCBANK', 'ICICIBANK', 'INFY', 'TCS', 'HINDUNILVR',
    'ITC', 'KOTAKBANK', 'SBIN', 'BHARTIARTL', 'LT', 'AXISBANK',
    'BAJFINANCE', 'MARUTI', 'ASIANPAINT', 'HCLTECH', 'TITAN', 'TATAMOTORS',
    'SUNPHARMA', 'ADANIENT'
]
NIFTY500_STOCKS=['ACMESOLAR', 'LAURUSLABS', 'VIJAYA', 'CHENNPETRO', 'ECLERX', 'AADHARHFC', 
'ADANIGREEN', 'MPHASIS', 'SHRIRAMFIN', 'AMBER', 'CIPLA', 'SYRMA', 'DABUR', 
'PAYTM', 'MEDANTA', 'RAMCOCEM', 'COFORGE', 'AFFLE', 'GLAND', 'INTELLECT', 
'JPPOWER', 'MOTHERSON', 'SBFC', 'IGL', 'VBL', 'ABSLAMC', 'ANANDRATHI', 'TIMKEN',
 'POLYCAB', 'HEROMOTOCO', 'POONAWALLA', 'NTPCGREEN', 'SYNGENE', 'KEI', 'NAVINFLUOR',
  'PEL', 'KIMS', 'ASTRAZEN', 'PPLPHARMA', 'RHIM', 'ASIANPAINT', 'CAPLIPOINT', 'BOSCHLTD', 
  'HINDUNILVR', 'TORNTPOWER', 'TATAPOWER', 'SAPPHIRE', 'JSL', 'TVSMOTOR', 'CROMPTON', 'SBILIFE',
   'KALYANKJIL', 'TATACONSUM', 'UPL', 'ICICIBANK', 'ASHOKLEY', 'ALKEM', 'TORNTPHARM', 'SIEMENS',
    'JUBLINGREA', 'DRREDDY', 'NEWGEN', 'HONASA', 'MAPMYINDIA', 'SRF', 'DELHIVERY', 'SCHAEFFLER',
     'MARICO', 'LUPIN', 'APLLTD', 'JSWHL', 'CESC', 'EXIDEIND', 'EIDPARRY', 'POLICYBZR', 'GRASIM',
      'HFCL', 'BRITANNIA', 'HEG', 'ZENSARTECH', 'PNBHOUSING', 'PAGEIND', 'KAJARIACER', 'NEULANDLAB', 
      'BERGEPAINT', 'PTCIL', 'VOLTAS', 'DIXON', 'JSWSTEEL', 'SUPREMEIND', 'ADANIPOWER', 'NHPC', 'ATUL',
       'BALKRISIND', 'UNITDSPR', 'HDFCBANK', 'OFSS', 'LINDEINDIA', 'BPCL', 'IOC', 'EIHOTEL', 'LICI', 
       'HINDPETRO', 'GODIGIT', 'AUROPHARMA', 'JSWENERGY', 'ZYDUSLIFE', 'JBCHEPHARM', 'JUSTDIAL', 'WOCKPHARMA',
        'POWERGRID', 'CUMMINSIND', 'JUBLPHARMA', 'FORTIS', 'ALIVUS', 'ITC', 'ADANIENSOL', 'KEC', 'HDFCAMC', 
        'MAHABANK', 'ESCORTS', 'MGL', 'TBOTEK', 'OLAELEC', 'SUNPHARMA', 'IDFCFIRSTB', 'BAJAJ-AUTO', 'ATGL',
         'INFY', 'TATACOMM', 'NH', 'USHAMART', 'ULTRACEMCO', 'METROPOLIS', 'PETRONET', 'TATAINVEST', 'NTPC',
          'HDFCLIFE', 'PIIND', 'INDHOTEL', 'BSE', 'GODREJCP', 'MFSL', 'CCL', 'KARURVYSYA', 'INDIAMART', 'CANBK', 
          'ONGC', 'GPIL', 'SWIGGY', 'PERSISTENT', 'KPRMILL', 'GMRAIRPORT', 'CENTRALBK', 'JKCEMENT', 'UCOBANK', 
          'RELIANCE', 'COLPAL', 'CLEAN', 'AARTIIND', 'BALRAMCHIN', 'EMCURE', 'BATAINDIA', 'GLENMARK', 'LTTS', 
          'SOLARINDS', 'GRAPHITE', 'SONACOMS', 'TATAMOTORS', 'BAJAJFINSV', 'MUTHOOTFIN', 'BAYERCROP', 'DIVISLAB', 
          'BAJAJHLDNG', 'GILLETTE', 'MINDACORP', 'MARUTI', 'RITES', 'INDIACEM', 'TATAELXSI', 'THERMAX', 'AEGISLOG',
           'AKUMS', 'CRAFTSMAN', 'LT', 'JUBLFOOD', 'SJVN', 'NBCC', 'TRITURBINE', 'CYIENT', 'SUMICHEM', 'PIDILITIND',
            'DCMSHRIRAM', 'CENTURYPLY', 'IDEA', 'RBLBANK', 'IRFC', 'BLUESTARCO', 'ABFRL', 'GODREJAGRO', 'CGPOWER', '360ONE',
             'COALINDIA', 'TATACHEM', 'TECHM', 'ICICIPRULI', 'AMBUJACEM', 'INDIGO', 'STARHEALTH', 'TRENT', 'CHOLAFIN', 'ADANIENT',
              'ASAHIINDIA', 'GRANULES', 'GSPL', 'IFCI', 'DALBHARAT', 'BLS', 'APOLLOTYRE', 'FINCABLES', 'ICICIGI', 'FIRSTCRY', 'MASTEK',
               'ACE', 'EICHERMOT', 'NMDC', 'GICRE', 'LTIM', 'ASTERDM', 'LATENTVIEW', 'FEDERALBNK', 'HAL', 'INOXWIND', 'RAINBOW', 'BEL',
                'LEMONTREE', 'HINDALCO', 'AIAENG', 'AXISBANK', 'NYKAA', 'NIVABUPA', 'M&M', 'ETERNAL', 'BANKBARODA', 'AUBANK', 'MRF',
                '3MINDIA', 'CERA', 'AJANTPHARM', 'BHARATFORG', 'SONATSOFTW', 'FINPIPE', 'JIOFIN', 'SHYAMMETL', 'IGIL', 'MSUMI', 'DMART',
                 'PHOENIXLTD', 'SBIN', 'UTIAMC', 'SARDAEN', 'BBTC', 'PNB', 'PCBL', 'TARIL', 'TATASTEEL', 'SHREECEM', 'IDBI', 'YESBANK', 'ACC', 
                 'ERIS', 'KPIL', 'COROMANDEL', 'VEDL', 'WHIRLPOOL', 'GODFRYPHLP', 'NCC', 'RADICO', 'DEVYANI', 'CANFINHOME', 'CONCORDBIO', 'ENDURANCE',
                  'BAJAJHFL', 'IKS', 'APOLLOHOSP', 'ADANIPORTS', 'CONCOR', 'HAVELLS', 'TATATECH', 'CEATLTD', 'BHARTIHEXA', 'HCLTECH', 'GODREJIND', 'NAUKRI',
                   'INDIANB', 'CASTROLIND', 'PRAJIND', 'BANDHANBNK', 'SWANENERGY', 'M&MFIN', 'BANKINDIA', 'BIOCON', 'UBL', 'JYOTHYLAB', 'SAMMAANCAP', 'LTF', 
                   'DEEPAKFERT', 'RTNINDIA', 'WIPRO', 'AWL', 'DEEPAKNTR', 'ALKYLAMINE', 'TCS', 'PGEL', 'INDGN', 'CUB', 'RAYMONDLSL', 'FSL', 'GNFC', 'SUNTV', 
                   'KANSAINER', 'FLUOROCHEM', 'BHEL', 'HINDZINC', 'TTML', 'NESTLEIND', 'NUVAMA', 'CGCL', 'MAXHEALTH', 'KIRLOSENG', 'PATANJALI', 'SWSOLAR', 'JKTYRE',
                    'ABB', 'LTFOODS', 'SKFINDIA', 'TRIVENI', 'GUJGASLTD', 'NSLNISP', 'CHAMBLFERT', 'UNOMINDA', 'SOBHA', 'MOTILALOFS', 'ALOKINDS', 'COHANCE', 
                    'KFINTECH', 'SAILIFE', 'SUNDRMFAST', 'LALPATHLAB', 'PNCINFRA', 'RRKABEL', 'NAVA', 'IRB', 'TECHNOE', 'IPCALAB', 'ANANTRAJ', 'OIL', 'ELECON',
                     'SIGNATURE', 'PFIZER', 'GAIL', 'JYOTICNC', 'NLCINDIA', 'WELSPUNLIV', 'IOB', 'AAVAS', 'UNIONBANK', 'IREDA', 'GLAXO', 'DOMS', 'KNRCON', 'HUDCO',
                      'RCF', 'GVT&D', 'RECLTD', 'PVRINOX', 'ASTRAL', 'ROUTE', 'HAPPSTMNDS', 'LLOYDSME', 'CHALET', 'SCI', 'TITAN', 'CAMPUS', 'ARE&M', 'IRCTC',
                       'FIVESTAR', 'KPITTECH', 'HYUNDAI', 'RKFORGE', 'ZFCVINDIA', 'SCHNEIDER', 'EMAMILTD', 'SUNDARMFIN', 'WELCORP', 'TITAGARH', 'NAM-INDIA', 'AIIL',
                        'POWERINDIA', 'JINDALSTEL', 'PFC', 'TRIDENT', 'BHARTIARTL', 'TIINDIA', 'BDL', 'MANKIND', 'MAHSEAMLES', 'BSOFT', 'NETWORK18', 'CREDITACC',
                         'INDUSTOWER', 'APLAPOLLO', 'RAYMOND', 'MANAPPURAM', 'LICHSGFIN', 'BIKAJI', 'GPPL', 'ABCAPITAL', 'RENUKA', 'JBMA', 'KIRLOSBROS', 'SAREGAMA',
                          'HBLENGINE', 'REDINGTON', 'ABREL', 'APTUS', 'IRCON', 'ABBOTINDIA', 'INDUSINDBK', 'WESTLIFE', 'NATCOPHARM', 'JSWINFRA', 'VTL', 'CARBORUNIV',
                           'JWL', 'FACT', 'COCHINSHIP', 'RVNL', 'INOXINDIA', 'OLECTRA', 'GESHIP', 'DBREALTY', 'WAAREEENER', 'APARINDS', 'JINDALSAW', 'ITI', 'MAZDOCK', 
                           'CRISIL', 'GRSE', 'HSCL', 'NATIONALUM', 'BLUEDART', 'KAYNES', 'JMFINANCIL', 'AFCONS', 'NIACL', 'SAIL', 'BASF', 'MMTC', 'GRAVITA', 'PREMIERENE', 'IIFL', 
                           'PRESTIGE', 'BAJFINANCE', 'BEML', 'CAMS', 'MANYAVAR', 'MCX', 'HINDCOPPER', 'DATAPATTNS', 'VGUARD', 'ZEEL',
                            'HONAUT', 'RAILTEL', 'OBEROIRLTY', 'SUZLON', 'TEJASNET', 'ANGELONE', 'IEX', 'DLF', 'POLYMED', 'J&KBANK', 'BRIGADE', 'MRPL', 'ELGIEQUIP', 'CHOLAHLDNG',
                             'RPOWER', 'ZENTEC', 'VMM', 'GODREJPROP', 'SAGILITY', 'CDSL', 'ENGINERSIN', 'NETWEB', 'TANLA', 'GMDCLTD', 'SBICARD', 'LODHA', 'KOTAKBANK', 'HOMEFIRST']

NIFTY50_STOCKS  = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
    "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV", "BEL", "BHARTIARTL",
    "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "ETERNAL",
    "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HEROMOTOCO",
    "HINDALCO", "HINDUNILVR", "ICICIBANK", "INDUSINDBK", "INFY",
    "ITC", "JIOFIN", "JSWSTEEL", "KOTAKBANK", "LT", "M&M",
    "MARUTI", "NESTLEIND", "NTPC", "ONGC", "POWERGRID",
    "RELIANCE", "SBILIFE", "SHRIRAMFIN", "SBIN", "SUNPHARMA",
    "TCS", "TATACONSUM", "TATAMOTORS", "TATASTEEL", "TECHM",
    "TITAN", "TRENT", "ULTRACEMCO", "WIPRO"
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