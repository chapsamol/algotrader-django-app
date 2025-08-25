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
                reverse('admin:login'), # Use Django's default admin login URL name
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
    they are trying to access. This is the core of the new, granular access control.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Bypass checks for unauthenticated users and superusers
        if not request.user.is_authenticated or request.user.is_superuser:
            return self.get_response(request)

        path = request.path_info
        
        # Define URLs that are always accessible
        always_allowed_paths = [
            '/',
            reverse('login'), reverse('logout'), reverse('signup'),
            reverse('subscription'), reverse('academy'),
            reverse('custom_solutions'), reverse('submit_inquiry'),
            reverse('terms_and_conditions'), reverse('privacy_policy'),
            reverse('user_guide'), reverse('api_setup_guide'),
            reverse('callback'),
        ]
        
        # Define prefixes for URL groups like password reset
        always_allowed_prefixes = ['/password_reset/', '/setup-2fa/', '/otp-verify/', '/admin/']

        if path in always_allowed_paths or any(path.startswith(prefix) for prefix in always_allowed_prefixes):
            return self.get_response(request)

        # For all other paths, perform a subscription check
        try:
            user_account = Account.objects.get(user=request.user)
        except Account.DoesNotExist:
            auth.logout(request)
            messages.error(request, "Your account profile could not be found. Please log in again.")
            return redirect('login')

        now = timezone.now()
        access_granted = False
        required_feature = "a valid subscription" # Default message

        # --- Granular Access Control Logic ---
        if path.startswith(reverse('dashboard')) or path.startswith('/api/'):
            required_feature = "Dashboard Access"
            if user_account.dashboard_expiry and user_account.dashboard_expiry > now:
                access_granted = True
        
        elif path.startswith(reverse('chartink_scanner')):
            required_feature = "Chartink Algo Access"
            if user_account.chartink_algo_expiry and user_account.chartink_algo_expiry > now:
                access_granted = True

        elif path.startswith(reverse('class_recordings')):
            required_feature = "Course Access"
            # Grant access if they have a full course subscription OR have purchased any individual course
            if (user_account.full_course_expiry and user_account.full_course_expiry > now) or user_account.purchased_courses.exists():
                access_granted = True
        
        # Add other feature checks here as your app grows
        # elif path.startswith('/some-other-feature/'):
        #     required_feature = "Some Other Feature"
        #     if user_account.some_other_feature_expiry and user_account.some_other_feature_expiry > now:
        #         access_granted = True

        if not access_granted:
            messages.error(request, f"Your subscription for '{required_feature}' has expired. Please renew your plan to continue.")
            return redirect('subscription')
            
        return self.get_response(request)
