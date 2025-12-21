# # # trading/middleware.py
# # import logging
# # import re
# # import time

# # from django.conf import settings
# # from django.contrib import auth, messages
# # from django.core.cache import cache
# # from django.http import HttpResponse, HttpResponseForbidden
# # from django.shortcuts import redirect
# # from django.urls import reverse
# # from django.utils import timezone
# # from django.utils.deprecation import MiddlewareMixin
# # from trading.models import Account, LicenseKey

# # logger = logging.getLogger(__name__)

# # # Default configuration (can be overridden in settings.py)
# # DEFAULT_WP_PATHS = [
# #     "/wp-admin",
# #     "/wp-login.php",
# #     "/xmlrpc.php",
# #     "/wp-admin/setup-config.php",
# #     "/wp-content",
# #     "/wp-includes",
# #     "/wp-json",
# # ]
# # DEFAULT_BLOCK_USER_AGENTS = [
# #     r"WPScan",
# #     r"WordPress",
# #     r"wp\-admin",
# #     r"python-requests",
# #     r"curl",
# #     r"Wget",
# #     r"libwww-perl",
# # ]

# # def get_client_ip(request):
# #     """
# #     Retrieves the client's IP address, accounting for proxy servers.
# #     """
# #     xff = request.META.get("HTTP_X_FORWARDED_FOR")
# #     if xff:
# #         # X-Forwarded-For may contain a list of IPs
# #         return xff.split(",")[0].strip()
# #     return request.META.get("REMOTE_ADDR", "")


# # class BlockWordpressScansMiddleware(MiddlewareMixin):
# #     """
# #     Blocks common WordPress scan paths and suspicious user-agents.
# #     Configurable via Django settings:
# #       WP_BLOCK_PATHS       -> list of path prefixes or exact paths (strings)
# #       WP_BLOCK_USER_AGENTS -> list of regex strings to match against User-Agent
# #       WP_EXCLUDE_PATHS     -> list of paths to exclude from blocking (optional)
# #     """

# #     def __init__(self, get_response=None):
# #         super().__init__(get_response)
# #         self.block_paths = getattr(settings, "WP_BLOCK_PATHS", DEFAULT_WP_PATHS)
# #         self.block_uas = getattr(settings, "WP_BLOCK_USER_AGENTS", DEFAULT_BLOCK_USER_AGENTS)
# #         # compile ua regexes
# #         self.ua_patterns = [re.compile(p, re.IGNORECASE) for p in self.block_uas]
# #         self.exclude_paths = getattr(settings, "WP_EXCLUDE_PATHS", [])
# #         # normalize paths
# #         self.block_paths = [p.rstrip("/") for p in self.block_paths]
# #         self.exclude_paths = [p.rstrip("/") for p in self.exclude_paths]

# #     def path_matches_block(self, path):
# #         # Check prefix or exact matches, but be careful not to over-match short tokens
# #         p = path.rstrip("/")
# #         for bp in self.block_paths:
# #             bp_norm = bp.rstrip("/")
# #             if p == bp_norm or p.startswith(bp_norm + "/") or p.startswith(bp_norm):
# #                 return True
# #         return False

# #     def process_request(self, request):
# #         path = request.path.rstrip("/")

# #         # allow health checks and known good endpoints
# #         for ex in self.exclude_paths:
# #             if path.startswith(ex.rstrip("/")):
# #                 return None

# #         # 1) Path based blocking
# #         if self.path_matches_block(request.path):
# #             logger.warning("Blocked suspicious path request: path=%s ip=%s ua=%s",
# #                            request.path, get_client_ip(request), request.META.get("HTTP_USER_AGENT"))
# #             return HttpResponseForbidden("Forbidden")

# #         # 2) User-Agent based blocking
# #         ua = request.META.get("HTTP_USER_AGENT", "")
# #         if ua:
# #             for pat in self.ua_patterns:
# #                 if pat.search(ua):
# #                     logger.warning("Blocked suspicious UA request: path=%s ip=%s ua=%s",
# #                                    request.path, get_client_ip(request), ua)
# #                     return HttpResponseForbidden("Forbidden")

# #         return None


# # class SimpleIpRateLimitMiddleware(MiddlewareMixin):
# #     """
# #     Improved IP rate-limiter:
# #       - Configurable via settings.IP_RATE_LIMIT (requests, window, block_seconds, cache_prefix)
# #       - Applies only to configured paths and methods (defaults to POST /login/)
# #       - Skips rate-limiting for authenticated users and optionally for superusers/staff
# #       - Returns HTTP 429 with Retry-After header when blocked
# #     IMPORTANT: Use a shared cache backend (Redis) on Heroku for cross-dyno correctness.
# #     """

# #     def __init__(self, get_response=None):
# #         super().__init__(get_response)
# #         cfg = getattr(settings, "IP_RATE_LIMIT", {}) or {}
# #         # Basic limits
# #         self.requests_allowed = int(cfg.get("requests", 60))
# #         self.window = int(cfg.get("window", 60))
# #         self.block_seconds = int(cfg.get("block_seconds", 300))
# #         self.cache_prefix = cfg.get("cache_prefix", "rl:")

# #         # Paths (prefix match) & methods to apply to
# #         self.paths = getattr(settings, "IP_RATE_LIMIT_PATHS", [reverse("login")])
# #         self.methods = getattr(settings, "IP_RATE_LIMIT_METHODS", ["POST"])

# #         # Skip flags
# #         self.skip_for_authenticated = getattr(settings, "IP_RATE_LIMIT_SKIP_AUTHENTICATED", True)
# #         self.skip_for_superuser = getattr(settings, "IP_RATE_LIMIT_SKIP_SUPERUSER", True)
# #         self.skip_for_staff = getattr(settings, "IP_RATE_LIMIT_SKIP_STAFF", True)

# #     def path_matches(self, path):
# #         p = path.rstrip("/")
# #         for cfg_p in self.paths:
# #             cfg_norm = cfg_p.rstrip("/")
# #             if p == cfg_norm or p.startswith(cfg_norm + "/") or p.startswith(cfg_norm):
# #                 return True
# #         return False

# #     def process_request(self, request):
# #         # Defensive: in case session/auth middleware wasn't loaded, gracefully continue.
# #         user = getattr(request, "user", None)

# #         # Skip rate-limiting for authenticated users if configured
# #         if self.skip_for_authenticated and user and getattr(user, "is_authenticated", False):
# #             return None

# #         if user and self.skip_for_superuser and getattr(user, "is_superuser", False):
# #             return None

# #         if user and self.skip_for_staff and getattr(user, "is_staff", False):
# #             return None

# #         # Only apply limiter to configured paths and methods
# #         try:
# #             path = request.path_info or request.path
# #         except Exception:
# #             path = request.path

# #         if not self.path_matches(path):
# #             return None

# #         if self.methods and request.method.upper() not in [m.upper() for m in self.methods]:
# #             return None

# #         # Use IP as key
# #         ip = get_client_ip(request) or "unknown"
# #         key = f"{self.cache_prefix}{ip}"
# #         blocked_key = f"{key}:blocked"

# #         # If currently blocked
# #         if cache.get(blocked_key):
# #             retry_after = cache.ttl(blocked_key) if hasattr(cache, "ttl") else None
# #             headers = {}
# #             if retry_after is not None:
# #                 headers["Retry-After"] = str(retry_after)
# #             logger.warning("Rate-limited (blocked) ip=%s path=%s ua=%s", ip, request.path, request.META.get("HTTP_USER_AGENT"))
# #             return HttpResponse("Too Many Requests", status=429, headers=headers)

# #         # Get or create counter
# #         data = cache.get(key)
# #         now = int(time.time())
# #         if not data:
# #             # store (count, window_start)
# #             cache.set(key, (1, now), timeout=self.window)
# #             return None

# #         count, window_start = data
# #         elapsed = now - int(window_start)
# #         if elapsed < self.window:
# #             count = int(count) + 1
# #             # update with remaining TTL
# #             remaining_timeout = max(self.window - elapsed, 1)
# #             cache.set(key, (count, window_start), timeout=remaining_timeout)
# #             if count > self.requests_allowed:
# #                 # set blocked key for block_seconds
# #                 cache.set(blocked_key, 1, timeout=self.block_seconds)
# #                 logger.warning("IP exceeded rate limit: ip=%s count=%s path=%s", ip, count, request.path)
# #                 headers = {"Retry-After": str(self.block_seconds)}
# #                 return HttpResponse("Too Many Requests", status=429, headers=headers)
# #         else:
# #             # window expired -> reset
# #             cache.set(key, (1, now), timeout=self.window)

# #         return None


# # class AdminAccessMiddleware:
# #     """
# #     Middleware to handle security for admin panel access.
# #     (keeps behavior from your prior implementation)
# #     """
# #     def __init__(self, get_response):
# #         self.get_response = get_response

# #     def __call__(self, request):
# #         if request.path.startswith('/admin/'):
# #             admin_login_urls = [
# #                 reverse('admin:login'),
# #                 reverse('admin_login'),
# #                 reverse('admin_otp_verify'),
# #                 reverse('admin_phrase_verify'),
# #             ]

# #             if request.path in admin_login_urls:
# #                 return self.get_response(request)

# #             if not request.user.is_authenticated:
# #                 return redirect('login')

# #             if not request.user.is_superuser:
# #                 messages.error(request, "You are not authorized to access the admin panel.")
# #                 return redirect('dashboard')

# #             if not request.session.get('admin_access_granted'):
# #                 return redirect('admin_login')

# #             current_time = time.time()
# #             last_activity = request.session.get('admin_last_activity', current_time)
# #             timeout_seconds = settings.ADMIN_SESSION_TIMEOUT_MINUTES * 60

# #             if (current_time - last_activity) > timeout_seconds:
# #                 auth.logout(request)
# #                 messages.info(request, "You have been logged out from the admin panel due to inactivity.")
# #                 return redirect('admin_login')

# #             request.session['admin_last_activity'] = current_time

# #         return self.get_response(request)


# # class SubscriptionCheckMiddleware:
# #     """
# #     Middleware to check if a regular user has an active subscription for specific features.
# #     """
# #     def __init__(self, get_response):
# #         self.get_response = get_response

# #     def __call__(self, request):
# #         # If not authenticated, skip subscription checks (views like login/signup should be allowed)
# #         if not getattr(request, "user", None) or not request.user.is_authenticated:
# #             return self.get_response(request)

# #         # allow superuser always
# #         if request.user.is_superuser:
# #             return self.get_response(request)

# #         path = request.path_info

# #         always_allowed_paths = [
# #             '/',
# #             reverse('login'), reverse('logout'), reverse('signup'),
# #             reverse('subscription'), reverse('academy'),
# #             reverse('custom_solutions'), reverse('submit_inquiry'),
# #             reverse('terms_and_conditions'), reverse('privacy_policy'),
# #             reverse('user_guide'), reverse('api_setup_guide'),reverse('contact'),
# #             reverse('callback'),reverse('fo_dashboard'),reverse('btst_dashboard'),
            
# #             # CRITICAL ADDITION: Allow access to the lockout page when triggered
# #             reverse('lockout'),
# #         ]

# #         always_allowed_prefixes = [
# #             '/kite/login/',
# #             '/password_reset/',
# #             '/setup-2fa/',
# #             '/otp-verify/',
# #             '/admin/',
# #             '/accounts/',
# #         ]

# #         if path in always_allowed_paths or any(path.startswith(prefix) for prefix in always_allowed_prefixes):
# #             return self.get_response(request)

# #         try:
# #             user_account = Account.objects.get(user=request.user)
# #         except Account.DoesNotExist:
# #             auth.logout(request)
# #             messages.error(request, "Your account profile could not be found. Please log in again.")
# #             return redirect('login')

# #         now = timezone.now()
# #         access_granted = False
# #         required_feature = "a valid subscription"

# #         dashboard_related_prefixes = [
# #             reverse('dashboard'),
# #             reverse('backtester'),
# #             reverse('volatility_scanner'),
# #             reverse('volatility_dashboard'),
# #             '/api/',
# #             '/update_settings/',
# #             '/update_user_algotrading_settings/',
# #             '/update_options_trading_settings/',
# #             '/update_retest_settings/',
# #             '/update_btst_settings/',
# #             '/update_cash_breakout_settings/',
# #             '/place_order/cash/',
# #             '/place_order/option/',
# #             '/place_basket_order/',
# #             '/square_off/',
# #             '/reconcile/entry/',
# #             '/reconcile/exit/',
# #             '/place_order/single_option/',
# #             '/send_telegram/',
# #         ]

# #         if any(path.startswith(prefix) for prefix in dashboard_related_prefixes):
# #             required_feature = "Dashboard & Scanner Access"
# #             if user_account.dashboard_expiry and user_account.dashboard_expiry > now:
# #                 access_granted = True
# #             else:
# #                 # Check for trial access
# #                 has_used_key = LicenseKey.objects.filter(used_by=request.user).exists()
# #                 if not has_used_key and user_account.is_subscription_active:
# #                     logger.info(f"Allowing trial access for {request.user.username} to dashboard features")
# #                     access_granted = True
# #                 else:
# #                     logger.warning(f"Access denied for {request.user.username}: path={path}, dashboard_expiry={user_account.dashboard_expiry}, now={now}")

# #         elif path.startswith(reverse('chartink_scanner')) or path.startswith('/chartink-scanner/'):
# #             required_feature = "Chartink Algo Access"
# #             if user_account.chartink_algo_expiry and user_account.chartink_algo_expiry > now:
# #                 access_granted = True

# #         elif path.startswith(reverse('class_recordings')):
# #             required_feature = "Full Course Access"
# #             if user_account.full_course_expiry and user_account.full_course_expiry > now:
# #                 access_granted = True
# #             elif user_account.purchased_courses.exists():
# #                 access_granted = True

# #         if not access_granted:
# #             messages.error(request, f"Your subscription for '{required_feature}' has expired or is not active. Please renew your plan to continue.")
# #             return redirect('subscription')

# #         return self.get_response(request)

# # trading/middleware.py
# import logging
# import re
# import time

# from django.conf import settings
# from django.contrib import auth, messages
# from django.core.cache import cache
# from django.http import HttpResponse, HttpResponseForbidden
# from django.shortcuts import redirect
# from django.urls import reverse
# from django.utils import timezone
# from django.utils.deprecation import MiddlewareMixin
# from trading.models import Account, LicenseKey

# logger = logging.getLogger(__name__)

# # Default configuration (can be overridden in settings.py)
# DEFAULT_WP_PATHS = [
#     "/wp-admin",
#     "/wp-login.php",
#     "/xmlrpc.php",
#     "/wp-admin/setup-config.php",
#     "/wp-content",
#     "/wp-includes",
#     "/wp-json",
# ]
# DEFAULT_BLOCK_USER_AGENTS = [
#     r"WPScan",
#     r"WordPress",
#     r"wp\-admin",
#     r"python-requests",
#     r"curl",
#     r"Wget",
#     r"libwww-perl",
# ]

# def get_client_ip(request):
#     """
#     Retrieves the client's IP address, accounting for proxy servers.
#     """
#     xff = request.META.get("HTTP_X_FORWARDED_FOR")
#     if xff:
#         # X-Forwarded-For may contain a list of IPs
#         return xff.split(",")[0].strip()
#     return request.META.get("REMOTE_ADDR", "")


# class BlockWordpressScansMiddleware(MiddlewareMixin):
#     """
#     Blocks common WordPress scan paths and suspicious user-agents.
#     Configurable via Django settings:
#       WP_BLOCK_PATHS      -> list of path prefixes or exact paths (strings)
#       WP_BLOCK_USER_AGENTS -> list of regex strings to match against User-Agent
#       WP_EXCLUDE_PATHS    -> list of paths to exclude from blocking (optional)
#     """

#     def __init__(self, get_response=None):
#         super().__init__(get_response)
#         self.block_paths = getattr(settings, "WP_BLOCK_PATHS", DEFAULT_WP_PATHS)
#         self.block_uas = getattr(settings, "WP_BLOCK_USER_AGENTS", DEFAULT_BLOCK_USER_AGENTS)
#         # compile ua regexes
#         self.ua_patterns = [re.compile(p, re.IGNORECASE) for p in self.block_uas]
#         self.exclude_paths = getattr(settings, "WP_EXCLUDE_PATHS", [])
#         # normalize paths
#         self.block_paths = [p.rstrip("/") for p in self.block_paths]
#         self.exclude_paths = [p.rstrip("/") for p in self.exclude_paths]

#     def path_matches_block(self, path):
#         # Check prefix or exact matches, but be careful not to over-match short tokens
#         p = path.rstrip("/")
#         for bp in self.block_paths:
#             bp_norm = bp.rstrip("/")
#             if p == bp_norm or p.startswith(bp_norm + "/") or p.startswith(bp_norm):
#                 return True
#         return False

#     def process_request(self, request):
#         path = request.path.rstrip("/")

#         # allow health checks and known good endpoints
#         for ex in self.exclude_paths:
#             if path.startswith(ex.rstrip("/")):
#                 return None

#         # 1) Path based blocking
#         if self.path_matches_block(request.path):
#             logger.warning("Blocked suspicious path request: path=%s ip=%s ua=%s",
#                             request.path, get_client_ip(request), request.META.get("HTTP_USER_AGENT"))
#             return HttpResponseForbidden("Forbidden")

#         # 2) User-Agent based blocking
#         ua = request.META.get("HTTP_USER_AGENT", "")
#         if ua:
#             for pat in self.ua_patterns:
#                 if pat.search(ua):
#                     logger.warning("Blocked suspicious UA request: path=%s ip=%s ua=%s",
#                                    request.path, get_client_ip(request), ua)
#                     return HttpResponseForbidden("Forbidden")

#         return None


# class SimpleIpRateLimitMiddleware(MiddlewareMixin):
#     """
#     Improved IP rate-limiter:
#     - Configurable via settings.IP_RATE_LIMIT (requests, window, block_seconds, cache_prefix)
#     - Applies only to configured paths and methods (defaults to POST /login/)
#     - Skips rate-limiting for authenticated users and optionally for superusers/staff
#     - Returns HTTP 429 with Retry-After header when blocked
#     IMPORTANT: Use a shared cache backend (Redis) on Heroku for cross-dyno correctness.
#     """

#     def __init__(self, get_response=None):
#         super().__init__(get_response)
#         cfg = getattr(settings, "IP_RATE_LIMIT", {}) or {}
#         # Basic limits
#         self.requests_allowed = int(cfg.get("requests", 60))
#         self.window = int(cfg.get("window", 60))
#         self.block_seconds = int(cfg.get("block_seconds", 300))
#         self.cache_prefix = cfg.get("cache_prefix", "rl:")

#         # Paths (prefix match) & methods to apply to
#         self.paths = getattr(settings, "IP_RATE_LIMIT_PATHS", [reverse("login")])
#         self.methods = getattr(settings, "IP_RATE_LIMIT_METHODS", ["POST"])

#         # Skip flags
#         self.skip_for_authenticated = getattr(settings, "IP_RATE_LIMIT_SKIP_AUTHENTICATED", True)
#         self.skip_for_superuser = getattr(settings, "IP_RATE_LIMIT_SKIP_SUPERUSER", True)
#         self.skip_for_staff = getattr(settings, "IP_RATE_LIMIT_SKIP_STAFF", True)

#     def path_matches(self, path):
#         p = path.rstrip("/")
#         for cfg_p in self.paths:
#             cfg_norm = cfg_p.rstrip("/")
#             if p == cfg_norm or p.startswith(cfg_norm + "/") or p.startswith(cfg_norm):
#                 return True
#         return False

#     def process_request(self, request):
#         # Defensive: in case session/auth middleware wasn't loaded, gracefully continue.
#         user = getattr(request, "user", None)

#         # Skip rate-limiting for authenticated users if configured
#         if self.skip_for_authenticated and user and getattr(user, "is_authenticated", False):
#             return None

#         if user and self.skip_for_superuser and getattr(user, "is_superuser", False):
#             return None

#         if user and self.skip_for_staff and getattr(user, "is_staff", False):
#             return None

#         # Only apply limiter to configured paths and methods
#         try:
#             path = request.path_info or request.path
#         except Exception:
#             path = request.path

#         if not self.path_matches(path):
#             return None

#         if self.methods and request.method.upper() not in [m.upper() for m in self.methods]:
#             return None

#         # Use IP as key
#         ip = get_client_ip(request) or "unknown"
#         key = f"{self.cache_prefix}{ip}"
#         blocked_key = f"{key}:blocked"

#         # If currently blocked
#         if cache.get(blocked_key):
#             retry_after = cache.ttl(blocked_key) if hasattr(cache, "ttl") else None
#             headers = {}
#             if retry_after is not None:
#                 headers["Retry-After"] = str(retry_after)
#             logger.warning("Rate-limited (blocked) ip=%s path=%s ua=%s", ip, request.path, request.META.get("HTTP_USER_AGENT"))
#             return HttpResponse("Too Many Requests", status=429, headers=headers)

#         # Get or create counter
#         data = cache.get(key)
#         now = int(time.time())
#         if not data:
#             # store (count, window_start)
#             cache.set(key, (1, now), timeout=self.window)
#             return None

#         count, window_start = data
#         elapsed = now - int(window_start)
#         if elapsed < self.window:
#             count = int(count) + 1
#             # update with remaining TTL
#             remaining_timeout = max(self.window - elapsed, 1)
#             cache.set(key, (count, window_start), timeout=remaining_timeout)
#             if count > self.requests_allowed:
#                 # set blocked key for block_seconds
#                 cache.set(blocked_key, 1, timeout=self.block_seconds)
#                 logger.warning("IP exceeded rate limit: ip=%s count=%s path=%s", ip, count, request.path)
#                 headers = {"Retry-After": str(self.block_seconds)}
#                 return HttpResponse("Too Many Requests", status=429, headers=headers)
#         else:
#             # window expired -> reset
#             cache.set(key, (1, now), timeout=self.window)

#         return None


# class AdminAccessMiddleware:
#     """
#     Middleware to handle security for admin panel access.
#     (keeps behavior from your prior implementation)
#     """
#     def __init__(self, get_response):
#         self.get_response = get_response

#     def __call__(self, request):
#         if request.path.startswith('/admin/'):
#             admin_login_urls = [
#                 reverse('admin:login'),
#                 reverse('admin_login'),
#                 reverse('admin_otp_verify'),
#                 reverse('admin_phrase_verify'),
#             ]

#             if request.path in admin_login_urls:
#                 return self.get_response(request)

#             if not request.user.is_authenticated:
#                 return redirect('login')

#             if not request.user.is_superuser:
#                 messages.error(request, "You are not authorized to access the admin panel.")
#                 return redirect('dashboard')

#             if not request.session.get('admin_access_granted'):
#                 return redirect('admin_login')

#             current_time = time.time()
#             last_activity = request.session.get('admin_last_activity', current_time)
#             timeout_seconds = settings.ADMIN_SESSION_TIMEOUT_MINUTES * 60

#             if (current_time - last_activity) > timeout_seconds:
#                 auth.logout(request)
#                 messages.info(request, "You have been logged out from the admin panel due to inactivity.")
#                 return redirect('admin_login')

#             request.session['admin_last_activity'] = current_time

#         return self.get_response(request)


# class SubscriptionCheckMiddleware:
#     """
#     Middleware to check if a regular user has an active subscription for specific features.
#     """
#     def __init__(self, get_response):
#         self.get_response = get_response

#     def __call__(self, request):
#         # If not authenticated, skip subscription checks (views like login/signup should be allowed)
#         if not getattr(request, "user", None) or not request.user.is_authenticated:
#             return self.get_response(request)

#         # allow superuser always
#         if request.user.is_superuser:
#             return self.get_response(request)

#         path = request.path_info

#         always_allowed_paths = [
#             '/',
#             reverse('login'), reverse('logout'), reverse('signup'),
#             reverse('subscription'), reverse('academy'),
#             reverse('custom_solutions'), reverse('submit_inquiry'),
#             reverse('terms_and_conditions'), reverse('privacy_policy'),
#             reverse('user_guide'), reverse('api_setup_guide'),reverse('contact'),
#             reverse('callback'),reverse('fo_dashboard'),reverse('btst_dashboard'),
            
#             # CRITICAL ADDITION: Allow access to the lockout page when triggered
#             reverse('lockout'),
#         ]

#         always_allowed_prefixes = [
#             '/kite/login/',
#             '/password_reset/',
#             '/setup-2fa/',
#             '/otp-verify/',
#             '/admin/',
#             '/accounts/',
#         ]
        
#         # Check for paths and prefixes that allow access regardless of subscription status
#         if path in always_allowed_paths or any(path.startswith(prefix) for prefix in always_allowed_prefixes):
#             return self.get_response(request)

#         try:
#             user_account = Account.objects.get(user=request.user)
#         except Account.DoesNotExist:
#             auth.logout(request)
#             messages.error(request, "Your account profile could not be found. Please log in again.")
#             return redirect('login')

#         now = timezone.now()
#         access_granted = False
#         required_feature = "a valid subscription"

#         # List of URL prefixes associated with the core dashboard features (governed by dashboard_expiry)
#         dashboard_related_prefixes = [
#             reverse('dashboard'),
#             reverse('backtester'),
#             reverse('volatility_scanner'),
#             reverse('volatility_dashboard'),
#             '/api/',
#             '/update_settings/',
#             '/update_user_algotrading_settings/',
#             '/update_options_trading_settings/',
#             '/update_retest_settings/',
#             '/update_btst_settings/',
#             '/update_breakout_cash_settings/',
#             '/update_breakdown_cash_settings/', # ADDED Breakdown settings URL
#             '/place_order/cash/',
#             '/place_order/option/',
#             '/place_basket_order/',
#             '/square_off/',
#             '/reconcile/entry/',
#             '/reconcile/exit/',
#             '/place_order/single_option/',
#             '/send_telegram/',
#         ]

#         if any(path.startswith(prefix) for prefix in dashboard_related_prefixes):
#             required_feature = "Dashboard & Scanner Access"
#             if user_account.dashboard_expiry and user_account.dashboard_expiry > now:
#                 access_granted = True
#             else:
#                 # Check for trial access
#                 has_used_key = LicenseKey.objects.filter(used_by=request.user).exists()
#                 if not has_used_key and user_account.is_subscription_active:
#                     logger.info(f"Allowing trial access for {request.user.username} to dashboard features")
#                     access_granted = True
#                 else:
#                     logger.warning(f"Access denied for {request.user.username}: path={path}, dashboard_expiry={user_account.dashboard_expiry}, now={now}")

#         elif path.startswith(reverse('chartink_scanner')) or path.startswith('/chartink-scanner/'):
#             required_feature = "Chartink Algo Access"
#             if user_account.chartink_algo_expiry and user_account.chartink_algo_expiry > now:
#                 access_granted = True

#         elif path.startswith(reverse('class_recordings')):
#             required_feature = "Full Course Access"
#             if user_account.full_course_expiry and user_account.full_course_expiry > now:
#                 access_granted = True
#             elif user_account.purchased_courses.exists():
#                 access_granted = True

#         if not access_granted:
#             messages.error(request, f"Your subscription for '{required_feature}' has expired or is not active. Please renew your plan to continue.")
#             return redirect('subscription')

#         return self.get_response(request)

# trading/middleware.py
import logging
import re
import time

from django.conf import settings
from django.contrib import auth, messages
from django.core.cache import cache
from django.http import HttpResponse, HttpResponseForbidden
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

    def path_matches_block(self, path):
        # Check prefix or exact matches, but be careful not to over-match short tokens
        p = path.rstrip("/")
        for bp in self.block_paths:
            bp_norm = bp.rstrip("/")
            if p == bp_norm or p.startswith(bp_norm + "/") or p.startswith(bp_norm):
                return True
        return False

    def process_request(self, request):
        path = request.path.rstrip("/")

        # allow health checks and known good endpoints
        for ex in self.exclude_paths:
            if path.startswith(ex.rstrip("/")):
                return None

        # 1) Path based blocking
        if self.path_matches_block(request.path):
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
    Improved IP rate-limiter:
     - Configurable via settings.IP_RATE_LIMIT (requests, window, block_seconds, cache_prefix)
     - Applies only to configured paths and methods (defaults to POST /login/)
     - Skips rate-limiting for authenticated users and optionally for superusers/staff
     - Returns HTTP 429 with Retry-After header when blocked
    IMPORTANT: Use a shared cache backend (Redis) on Heroku for cross-dyno correctness.
    """

    def __init__(self, get_response=None):
        super().__init__(get_response)
        cfg = getattr(settings, "IP_RATE_LIMIT", {}) or {}
        # Basic limits
        self.requests_allowed = int(cfg.get("requests", 60))
        self.window = int(cfg.get("window", 60))
        self.block_seconds = int(cfg.get("block_seconds", 300))
        self.cache_prefix = cfg.get("cache_prefix", "rl:")

        # Paths (prefix match) & methods to apply to
        self.paths = getattr(settings, "IP_RATE_LIMIT_PATHS", [reverse("login")])
        self.methods = getattr(settings, "IP_RATE_LIMIT_METHODS", ["POST"])

        # Skip flags
        self.skip_for_authenticated = getattr(settings, "IP_RATE_LIMIT_SKIP_AUTHENTICATED", True)
        self.skip_for_superuser = getattr(settings, "IP_RATE_LIMIT_SKIP_SUPERUSER", True)
        self.skip_for_staff = getattr(settings, "IP_RATE_LIMIT_SKIP_STAFF", True)

    def path_matches(self, path):
        p = path.rstrip("/")
        for cfg_p in self.paths:
            cfg_norm = cfg_p.rstrip("/")
            if p == cfg_norm or p.startswith(cfg_norm + "/") or p.startswith(cfg_norm):
                return True
        return False

    def process_request(self, request):
        # Defensive: in case session/auth middleware wasn't loaded, gracefully continue.
        user = getattr(request, "user", None)

        # Skip rate-limiting for authenticated users if configured
        if self.skip_for_authenticated and user and getattr(user, "is_authenticated", False):
            return None

        if user and self.skip_for_superuser and getattr(user, "is_superuser", False):
            return None

        if user and self.skip_for_staff and getattr(user, "is_staff", False):
            return None

        # Only apply limiter to configured paths and methods
        try:
            path = request.path_info or request.path
        except Exception:
            path = request.path

        if not self.path_matches(path):
            return None

        if self.methods and request.method.upper() not in [m.upper() for m in self.methods]:
            return None

        # Use IP as key
        ip = get_client_ip(request) or "unknown"
        key = f"{self.cache_prefix}{ip}"
        blocked_key = f"{key}:blocked"

        # If currently blocked
        if cache.get(blocked_key):
            retry_after = cache.ttl(blocked_key) if hasattr(cache, "ttl") else None
            headers = {}
            if retry_after is not None:
                headers["Retry-After"] = str(retry_after)
            logger.warning("Rate-limited (blocked) ip=%s path=%s ua=%s", ip, request.path, request.META.get("HTTP_USER_AGENT"))
            return HttpResponse("Too Many Requests", status=429, headers=headers)

        # Get or create counter
        data = cache.get(key)
        now = int(time.time())
        if not data:
            # store (count, window_start)
            cache.set(key, (1, now), timeout=self.window)
            return None

        count, window_start = data
        elapsed = now - int(window_start)
        if elapsed < self.window:
            count = int(count) + 1
            # update with remaining TTL
            remaining_timeout = max(self.window - elapsed, 1)
            cache.set(key, (count, window_start), timeout=remaining_timeout)
            if count > self.requests_allowed:
                # set blocked key for block_seconds
                cache.set(blocked_key, 1, timeout=self.block_seconds)
                logger.warning("IP exceeded rate limit: ip=%s count=%s path=%s", ip, count, request.path)
                headers = {"Retry-After": str(self.block_seconds)}
                return HttpResponse("Too Many Requests", status=429, headers=headers)
        else:
            # window expired -> reset
            cache.set(key, (1, now), timeout=self.window)

        return None


class AdminAccessMiddleware:
    """
    Middleware to handle security for admin panel access.
    (keeps behavior from your prior implementation)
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
        # If not authenticated, skip subscription checks (views like login/signup should be allowed)
        if not getattr(request, "user", None) or not request.user.is_authenticated:
            return self.get_response(request)

        # allow superuser always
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
            reverse('callback'),reverse('fo_dashboard'),reverse('btst_dashboard'),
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
            '/update_retest_settings/',
            '/update_btst_settings/',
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