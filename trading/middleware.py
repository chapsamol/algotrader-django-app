import time
from django.conf import settings
from django.contrib import auth, messages
from django.shortcuts import redirect
from django.urls import reverse
from .models import Account

class AdminAccessMiddleware:
    """
    A single, robust middleware to handle all admin panel security.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # This middleware only applies to paths under /admin/
        if request.path.startswith('/admin/'):
            # --- FIX: Define the URLs that are part of the login process itself ---
            admin_login_urls = [
                reverse('admin_login'),
                reverse('admin_otp_verify'),
                reverse('admin_phrase_verify'),
            ]

            # Allow access to the admin login process pages without the final session flag
            if request.path in admin_login_urls:
                return self.get_response(request)

            # For all other /admin/ URLs, enforce the security checks
            if not request.user.is_authenticated:
                return redirect('login')

            if not request.user.is_superuser:
                messages.error(request, "You are not authorized to access the admin panel.")
                return redirect('dashboard')
            
            if not request.session.get('admin_access_granted'):
                # If a superuser tries to access an admin page directly without completing the flow
                return redirect('admin_login')

            # If we reach here, the user is a fully verified superuser. Now, check for inactivity timeout.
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
    Checks if a regular user has an active subscription.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        
        allowed_prefixes = [
            '/login/', '/logout/', '/signup/', '/subscription/', '/admin/',
            '/callback/', '/password_reset/', '/setup-2fa/', '/otp-verify/',
            '/admin_login/', '/admin_otp_verify/', '/admin/verify-phrase/'
        ]

        if path == '/' or any(path.startswith(prefix) for prefix in allowed_prefixes):
            return self.get_response(request)

        if not request.user.is_authenticated or request.user.is_superuser:
            return self.get_response(request)

        try:
            # user_account = Account.objects.filter(user=request.user).first()
            user_account = request.user.account
            if not user_account:
                auth.logout(request)
                return redirect('login')
            if not user_account.is_subscription_active:
                return redirect('subscription')
        except Exception:
            auth.logout(request)
            return redirect('login')
        
        return self.get_response(request)