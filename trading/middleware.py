# myapp/middleware.py
import logging
import re
import time

from django.conf import settings
from django.contrib import auth, messages
from django.core.cache import cache
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.deprecation import MiddlewareMixin
from trading.models import Account, LicenseKey

logger = logging.getLogger(__name__)

# Default configuration (can be overridden in settings.py)
DEFAULT_WP_PATHS = [
    "/wp-admin",
    "/wp-login.php",
    "/xmlrpc.php",
    "/wp-admin/setup-config.php",
    "/wp-content",
    "/wp-includes",
    "/wp-json",
]
DEFAULT_BLOCK_USER_AGENTS = [
    r"WPScan",
    r"WordPress",
    r"wp\-admin",
    r"python-requests",
    r"curl",
    r"Wget",
    r"libwww-perl",
]

# Simple helper to get client IP (works behind proxies like Cloudflare if configured)
def get_client_ip(request):
    """
    Retrieves the client's IP address, accounting for proxy servers.
    """
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        # X-Forwarded-For may contain a list of IPs
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


class BlockWordpressScansMiddleware(MiddlewareMixin):
    """
    Blocks common WordPress scan paths and suspicious user-agents.
    Configurable via Django settings:
      WP_BLOCK_PATHS       -> list of path prefixes or exact paths (strings)
      WP_BLOCK_USER_AGENTS -> list of regex strings to match against User-Agent
      WP_EXCLUDE_PATHS     -> list of paths to exclude from blocking (optional)
    """

    def __init__(self, get_response=None):
        super().__init__(get_response)
        self.block_paths = getattr(settings, "WP_BLOCK_PATHS", DEFAULT_WP_PATHS)
        self.block_uas = getattr(settings, "WP_BLOCK_USER_AGENTS", DEFAULT_BLOCK_USER_AGENTS)
        # compile ua regexes
        self.ua_patterns = [re.compile(p, re.IGNORECASE) for p in self.block_uas]
        self.exclude_paths = getattr(settings, "WP_EXCLUDE_PATHS", [])
        # normalize paths
        self.block_paths = [p.rstrip("/") for p in self.block_paths]
        self.exclude_paths = [p.rstrip("/") for p in self.exclude_paths]

    def process_request(self, request):
        path = request.path.rstrip("/")
        # allow health checks and known good endpoints
        for ex in self.exclude_paths:
            if path.startswith(ex):
                return None

        # 1) Path based blocking
        for bp in self.block_paths:
            # if block path is a prefix (like /wp-admin) or exact file path
            if path == bp or path.startswith(bp + "/") or path.startswith(bp):
                logger.warning("Blocked suspicious path request: path=%s ip=%s ua=%s",
                                 request.path, get_client_ip(request), request.META.get("HTTP_USER_AGENT"))
                return HttpResponseForbidden("Forbidden")

        # 2) User-Agent based blocking
        ua = request.META.get("HTTP_USER_AGENT", "")
        if ua:
            for pat in self.ua_patterns:
                if pat.search(ua):
                    logger.warning("Blocked suspicious UA request: path=%s ip=%s ua=%s",
                                     request.path, get_client_ip(request), ua)
                    return HttpResponseForbidden("Forbidden")

        return None


class SimpleIpRateLimitMiddleware(MiddlewareMixin):
    """
    Very lightweight rate-limiter per IP using Django cache.
    Configurable via Django settings:
      IP_RATE_LIMIT = {
          "requests": 60,       # allowed requests
          "window": 60,         # seconds
          "block_seconds": 300, # block duration after exceeding (optional)
          "cache_prefix": "rl:",# cache key prefix
      }
    IMPORTANT: For reliable cross-dyno behavior use a shared cache (Redis) as your Django cache backend.
    """

    def __init__(self, get_response=None):
        super().__init__(get_response)
        cfg = getattr(settings, "IP_RATE_LIMIT", None) or {}
        self.requests_allowed = int(cfg.get("requests", 60))
        self.window = int(cfg.get("window", 60))
        self.block_seconds = int(cfg.get("block_seconds", 300))
        self.cache_prefix = cfg.get("cache_prefix", "rl:")

    def process_request(self, request):
        ip = get_client_ip(request) or "unknown"
        key = f"{self.cache_prefix}{ip}"
        blocked_key = f"{key}:blocked"

        # if currently blocked
        if cache.get(blocked_key):
            logger.warning("Rate-limited (blocked) ip=%s path=%s ua=%s", ip, request.path, request.META.get("HTTP_USER_AGENT"))
            return HttpResponseForbidden("Too many requests")

        # value stored in cache will be a tuple (count, window_start)
        data = cache.get(key)
        now = int(time.time())
        if not data:
            cache.set(key, (1, now), timeout=self.window)
            return None

        count, window_start = data
        # if still in same window
        if now - window_start < self.window:
            count += 1
            # update
            cache.set(key, (count, window_start), timeout=self.window - (now - window_start))
            if count > self.requests_allowed:
                # mark blocked
                cache.set(blocked_key, 1, timeout=self.block_seconds)
                logger.warning("IP exceeded rate limit: ip=%s count=%s path=%s", ip, count, request.path)
                return HttpResponseForbidden("Too many requests")
        else:
            # new window
            cache.set(key, (1, now), timeout=self.window)

        return None

class AdminAccessMiddleware:
    """
    Middleware to handle security for admin panel access.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith('/admin/'):
            admin_login_urls = [
                reverse('admin:login'),
                reverse('admin_login'),
                reverse('admin_otp_verify'),
                reverse('admin_phrase_verify'),
            ]

            if request.path in admin_login_urls:
                return self.get_response(request)

            if not request.user.is_authenticated:
                return redirect('login')

            if not request.user.is_superuser:
                messages.error(request, "You are not authorized to access the admin panel.")
                return redirect('dashboard')

            if not request.session.get('admin_access_granted'):
                return redirect('admin_login')

            current_time = time.time()
            last_activity = request.session.get('admin_last_activity', current_time)
            timeout_seconds = settings.ADMIN_SESSION_TIMEOUT_MINUTES * 60

            if (current_time - last_activity) > timeout_seconds:
                auth.logout(request)
                messages.info(request, "You have been logged out from the admin panel due to inactivity.")
                return redirect('admin_login')

            request.session['admin_last_activity'] = current_time

        return self.get_response(request)

class SubscriptionCheckMiddleware:
    """
    Middleware to check if a regular user has an active subscription for specific features.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.user.is_authenticated:
            return self.get_response(request)

        if request.user.is_superuser:
            return self.get_response(request)

        path = request.path_info

        always_allowed_paths = [
            '/',
            reverse('login'), reverse('logout'), reverse('signup'),
            reverse('subscription'), reverse('academy'),
            reverse('custom_solutions'), reverse('submit_inquiry'),
            reverse('terms_and_conditions'), reverse('privacy_policy'),
            reverse('user_guide'), reverse('api_setup_guide'),reverse('contact'),
            reverse('callback'),
        ]

        always_allowed_prefixes = [
            '/kite/login/',
            '/password_reset/',
            '/setup-2fa/',
            '/otp-verify/',
            '/admin/',
            '/accounts/',
        ]

        if path in always_allowed_paths or any(path.startswith(prefix) for prefix in always_allowed_prefixes):
            return self.get_response(request)

        try:
            user_account = Account.objects.get(user=request.user)
        except Account.DoesNotExist:
            auth.logout(request)
            messages.error(request, "Your account profile could not be found. Please log in again.")
            return redirect('login')

        now = timezone.now()
        access_granted = False
        required_feature = "a valid subscription"

        dashboard_related_prefixes = [
            reverse('dashboard'),
            reverse('backtester'),
            reverse('volatility_scanner'),
            reverse('volatility_dashboard'),
            '/api/',
            '/update_settings/',
            '/update_user_algotrading_settings/',
            '/update_options_trading_settings/',
            '/place_order/cash/',
            '/place_order/option/',
            '/place_basket_order/',
            '/square_off/',
            '/reconcile/entry/',
            '/reconcile/exit/',
            '/place_order/single_option/',
            '/send_telegram/',
        ]

        if any(path.startswith(prefix) for prefix in dashboard_related_prefixes):
            required_feature = "Dashboard & Scanner Access"
            if user_account.dashboard_expiry and user_account.dashboard_expiry > now:
                access_granted = True
            else:
                # Check for trial access
                has_used_key = LicenseKey.objects.filter(used_by=request.user).exists()
                if not has_used_key and user_account.is_subscription_active:
                    logger.info(f"Allowing trial access for {request.user.username} to dashboard features")
                    access_granted = True
                else:
                    logger.warning(f"Access denied for {request.user.username}: path={path}, dashboard_expiry={user_account.dashboard_expiry}, now={now}")

        elif path.startswith(reverse('chartink_scanner')) or path.startswith('/chartink-scanner/'):
            required_feature = "Chartink Algo Access"
            if user_account.chartink_algo_expiry and user_account.chartink_algo_expiry > now:
                access_granted = True

        elif path.startswith(reverse('class_recordings')):
            required_feature = "Full Course Access"
            if user_account.full_course_expiry and user_account.full_course_expiry > now:
                access_granted = True
            elif user_account.purchased_courses.exists():
                access_granted = True

        if not access_granted:
            messages.error(request, f"Your subscription for '{required_feature}' has expired or is not active. Please renew your plan to continue.")
            return redirect('subscription')

        return self.get_response(request)

