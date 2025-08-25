import time
from django.conf import settings
from django.contrib import auth, messages
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from .models import Account

class AdminAccessMiddleware:
    """
    A single, robust middleware to handle all admin panel security.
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
    Checks if a regular user has an active subscription for the specific feature
    they are trying to access.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # --- START OF FIX ---
        # The logic has been restructured for clarity and correctness.

        # 1. Bypass all checks immediately if the user is not authenticated.
        if not request.user.is_authenticated:
            return self.get_response(request)

        # 2. Bypass all checks if the user is a superuser. This is the critical fix.
        #    As the app owner, the superuser should have unrestricted access to all pages.
        if request.user.is_superuser:
            return self.get_response(request)
        
        # --- From this point on, we know the user is a regular, authenticated user. ---

        path = request.path_info
        
        # 3. Define pages that even regular users can access without a subscription.
        always_allowed_paths = [
            '/',
            reverse('login'), reverse('logout'), reverse('signup'),
            reverse('subscription'), reverse('academy'),
            reverse('custom_solutions'), reverse('submit_inquiry'),
            reverse('terms_and_conditions'), reverse('privacy_policy'),
            reverse('user_guide'), reverse('api_setup_guide'),
            reverse('callback'),
        ]
        
        always_allowed_prefixes = [
            '/kite/login/', 
            '/password_reset/', 
            '/setup-2fa/', 
            '/otp-verify/', 
            '/admin/'
        ]

        # If the path is in the public list, grant access and stop further checks.
        if path in always_allowed_paths or any(path.startswith(prefix) for prefix in always_allowed_prefixes):
            return self.get_response(request)

        # --- If we reach here, the user is trying to access a protected page. ---

        # 4. Perform the subscription check for the specific feature.
        try:
            user_account = Account.objects.get(user=request.user)
        except Account.DoesNotExist:
            auth.logout(request)
            messages.error(request, "Your account profile could not be found. Please log in again.")
            return redirect('login')

        now = timezone.now()
        access_granted = False
        required_feature = "a valid subscription"

        if (path.startswith(reverse('dashboard')) or
            path.startswith(reverse('backtester')) or
            path.startswith(reverse('volatility_scanner')) or
            path.startswith(reverse('volatility_dashboard')) or
            path.startswith('/api/')):
            required_feature = "Dashboard & Scanner Access"
            if user_account.dashboard_expiry and user_account.dashboard_expiry > now:
                access_granted = True
        
        elif path.startswith(reverse('chartink_scanner')):
            required_feature = "Chartink Algo Access"
            if user_account.chartink_algo_expiry and user_account.chartink_algo_expiry > now:
                access_granted = True

        elif path.startswith(reverse('class_recordings')):
            required_feature = "Full Course Access"
            if user_account.full_course_expiry and user_account.full_course_expiry > now:
                access_granted = True

        # 5. If access is not granted for the required feature, redirect to the subscription page.
        if not access_granted:
            messages.error(request, f"Your subscription for '{required_feature}' has expired. Please renew your plan to continue.")
            return redirect('subscription')
            
        return self.get_response(request)
