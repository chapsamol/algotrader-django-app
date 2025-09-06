# import time
# from django.conf import settings
# from django.contrib import auth, messages
# from django.shortcuts import redirect
# from django.urls import reverse
# from django.utils import timezone
# from .models import Account

# class AdminAccessMiddleware:
#     """
#     A single, robust middleware to handle all admin panel security.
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
#     Checks if a regular user has an active subscription for the specific feature
#     they are trying to access.
#     """
#     def __init__(self, get_response):
#         self.get_response = get_response

#     def __call__(self, request):
#         if not request.user.is_authenticated:
#             return self.get_response(request)

#         if request.user.is_superuser:
#             return self.get_response(request)
        
#         path = request.path_info
        
#         always_allowed_paths = [
#             '/',
#             reverse('login'), reverse('logout'), reverse('signup'),
#             reverse('subscription'), reverse('academy'),
#             reverse('custom_solutions'), reverse('submit_inquiry'),
#             reverse('terms_and_conditions'), reverse('privacy_policy'),
#             reverse('user_guide'), reverse('api_setup_guide'),
#             reverse('callback'),
#         ]
        
#         always_allowed_prefixes = [
#             '/kite/login/', 
#             '/password_reset/', 
#             '/setup-2fa/', 
#             '/otp-verify/', 
#             '/admin/',
#             '/accounts/'
#         ]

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

#         # --- START OF FIX ---
#         # We need to add the form submission URLs to this check.
#         # This ensures that if a user has access to the dashboard, they can also save their settings.
#         dashboard_related_prefixes = [
#             reverse('dashboard'),
#             reverse('backtester'),
#             reverse('volatility_scanner'),
#             reverse('volatility_dashboard'),
#             '/api/',
#             # These are the URLs from your dashboard.html forms
#              '/update_settings/',
#             '/update_user_algotrading_settings/',
#             '/update_options_trading_settings/',
#             '/place_order_cash/',  # Added for cash order placement
#             '/place_order_option/',  # Added for option order placement
#             '/place_basket_order/',  # Added for basket order placement
#             '/square_off_trade/',  # Added for trade square-off
            
#         ]

#         if any(path.startswith(prefix) for prefix in dashboard_related_prefixes):
#         # --- END OF FIX ---
#             required_feature = "Dashboard & Scanner Access"
#             if user_account.dashboard_expiry and user_account.dashboard_expiry > now:
#                 access_granted = True
        
#         elif path.startswith(reverse('chartink_scanner')):
#             required_feature = "Chartink Algo Access"
#             if user_account.chartink_algo_expiry and user_account.chartink_algo_expiry > now:
#                 access_granted = True

#         elif path.startswith(reverse('class_recordings')):
#             required_feature = "Full Course Access"
#             if user_account.full_course_expiry and user_account.full_course_expiry > now:
#                 access_granted = True

#         if not access_granted:
#             messages.error(request, f"Your subscription for '{required_feature}' has expired. Please renew your plan to continue.")
#             return redirect('subscription')
            
#         return self.get_response(request)

# import time
# from django.conf import settings
# from django.contrib import auth, messages
# from django.shortcuts import redirect
# from django.urls import reverse
# from django.utils import timezone
# from .models import Account, LicenseKey  # Import LicenseKey for trial check
# import logging

# logger = logging.getLogger(__name__)

# class AdminAccessMiddleware:
#     # No changes needed here; keeping it as is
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
#     Checks if a regular user has an active subscription for the specific feature
#     they are trying to access.
#     """
#     def __init__(self, get_response):
#         self.get_response = get_response

#     def __call__(self, request):
#         if not request.user.is_authenticated:
#             return self.get_response(request)

#         if request.user.is_superuser:
#             return self.get_response(request)
        
#         path = request.path_info
        
#         always_allowed_paths = [
#             '/',
#             reverse('login'), reverse('logout'), reverse('signup'),
#             reverse('subscription'), reverse('academy'),
#             reverse('custom_solutions'), reverse('submit_inquiry'),
#             reverse('terms_and_conditions'), reverse('privacy_policy'),
#             reverse('user_guide'), reverse('api_setup_guide'),
#             reverse('callback'),
#         ]
        
#         always_allowed_prefixes = [
#             '/kite/login/', 
#             '/password_reset/', 
#             '/setup-2fa/', 
#             '/otp-verify/', 
#             '/admin/',
#             '/accounts/'
#         ]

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

#         dashboard_related_prefixes = [
#             reverse('dashboard'),
#             reverse('backtester'),
#             reverse('volatility_scanner'),
#             reverse('volatility_dashboard'),
#             '/api/',
#             '/update_settings/',
#             '/update_user_algotrading_settings/',
#             '/update_options_trading_settings/',
#             '/place_order_cash/',  # Added for cash order placement
#             '/place_order_option/',  # Added for option order placement
#             '/place_basket_order/',  # Added for basket order placement
#             '/square_off_trade/',  # Added for trade square-off
#         ]

#         if any(path.startswith(prefix) for prefix in dashboard_related_prefixes):
#             required_feature = "Dashboard & Scanner Access"
#             if user_account.dashboard_expiry and user_account.dashboard_expiry > now:
#                 access_granted = True
#             else:
#                 # Check for trial status
#                 has_used_key = LicenseKey.objects.filter(used_by=request.user).exists()
#                 if not has_used_key and user_account.is_subscription_active:
#                     logger.info(f"Allowing trial access for {request.user.username} to dashboard features")
#                     access_granted = True
#                 else:
#                     logger.warning(f"Access denied for {request.user.username}: path={path}, dashboard_expiry={user_account.dashboard_expiry}, now={now}")

#         elif path.startswith(reverse('chartink_scanner')):
#             required_feature = "Chartink Algo Access"
#             if user_account.chartink_algo_expiry and user_account.chartink_algo_expiry > now:
#                 access_granted = True

#         elif path.startswith(reverse('class_recordings')):
#             required_feature = "Full Course Access"
#             if user_account.full_course_expiry and user_account.full_course_expiry > now:
#                 access_granted = True

#         if not access_granted:
#             messages.error(request, f"Your subscription for '{required_feature}' has expired. Please renew your plan to continue.")
#             return redirect('subscription')
            
#         return self.get_response(request)

import time
from django.conf import settings
from django.contrib import auth, messages
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from trading.models import Account
import logging

logger = logging.getLogger(__name__)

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