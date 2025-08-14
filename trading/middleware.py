# # =============================================================================
# # trading/middleware.py
# # =============================================================================
# from django.shortcuts import redirect
# from django.contrib.auth import logout
# from .models import Account
# from django.urls import reverse
# import logging
# logger = logging.getLogger(__name__)
# class OTPVerificationMiddleware:
#     def __init__(self, get_response):
#         self.get_response = get_response

#     def __call__(self, request):
#         if request.user.is_authenticated and request.user.is_superuser:
#             # If the superuser is not OTP-verified for this session
#             if not request.user.is_verified():
#                 allowed_paths = [
#                     reverse('otp_verify'),
#                     reverse('setup_2fa'),
#                     reverse('logout'),
#                     # Allow admin paths to be handled by OTPAdminSite
#                     reverse('admin:login'),
#                 ]
#                 if request.path not in allowed_paths and not request.path.startswith('/admin/'):
#                     return redirect('otp_verify')
#         return self.get_response(request)
# class AdminOTPMiddleware:
#     def __init__(self, get_response):
#         self.get_response = get_response

#     def __call__(self, request):
#         if request.path.startswith('/admin/'):
#             if not request.user.is_authenticated:
#                 logger.info("Unauthenticated user attempted to access admin, redirecting to login")
#                 return redirect(reverse('login'))
#             if not (request.user.is_superuser or request.user.is_staff):
#                 logger.info(f"Regular user {request.user.username} attempted to access admin, redirecting to dashboard")
#                 return redirect(reverse('dashboard'))
#             if not request.session.get('django_otp_verified_admin'):
#                 logger.info(f"User {request.user.username} accessing admin without OTP, redirecting to admin_login")
#                 request.session['next'] = request.path
#                 return redirect(reverse('admin_login'))
#         return self.get_response(request)       

# class SubscriptionCheckMiddleware:
#     def __init__(self, get_response):
#         self.get_response = get_response

#     def __call__(self, request):
#         path = request.path_info
        
#         # Define allowed URL prefixes directly as strings.
#         # This is more robust and avoids the NoReverseMatch error at startup.
#         allowed_prefixes = [
#             '/login/',
#             '/logout/',
#             '/signup/',
#             '/subscription/',
#             '/admin/',
#             '/callback/', # Allow the broker login callback
#             '/password_reset/', # Allows all password reset URLs
#         ]

#         # Check if the current path is the home page or starts with any of the allowed prefixes
#         if path == '/' or any(path.startswith(prefix) for prefix in allowed_prefixes):
#             return self.get_response(request)

#         # If the user is not authenticated, the @login_required decorator will handle it.
#         # We only proceed if they are authenticated.
#         if not request.user.is_authenticated:
#             return self.get_response(request)

#         # Superusers always have access
#         if request.user.is_superuser:
#             return self.get_response(request)

#         try:
#             # FIX: Use .filter().order_by('-is_master').first() instead of .get() 
#             # to handle multiple accounts and prioritize the master account for checks.
#             user_account = Account.objects.filter(user=request.user).order_by('-is_master').first()

#             if not user_account:
#                 # This is an edge case. If the user is logged in but has no account,
#                 # log them out to prevent a redirect loop.
#                 logout(request)
#                 return redirect('login')

#             if not user_account.is_subscription_active:
#                 # If their subscription is expired, send them to the subscription page.
#                 return redirect('subscription')
#         except Exception:
#             # If any other unexpected error occurs, log the user out as a safety measure.
#             logout(request)
#             return redirect('login')
        
#         return self.get_response(request)
# trading/middleware.py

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
        if request.path.startswith(reverse('admin:index')):
            # Rule 1: If user is not authenticated, redirect to the main login page.
            if not request.user.is_authenticated:
                return redirect('login')

            # Rule 2: If user is authenticated but is NOT a superuser, redirect to the dashboard.
            if not request.user.is_superuser:
                messages.error(request, "You are not authorized to access the admin panel.")
                return redirect('dashboard')
            
            # Rule 3: If user IS a superuser but lacks the specific admin session flag,
            # force them through the multi-step admin login process.
            if not request.session.get('admin_access_granted'):
                return redirect('admin_login')

            # If we reach here, the user is a fully verified superuser. Now, check for inactivity timeout.
            current_time = time.time()
            last_activity = request.session.get('admin_last_activity', current_time)
            timeout_seconds = settings.ADMIN_SESSION_TIMEOUT_MINUTES * 60

            if (current_time - last_activity) > timeout_seconds:
                auth.logout(request)
                messages.info(request, "You have been logged out from the admin panel due to inactivity.")
                return redirect('admin_login')
            
            # Update the last activity timestamp on each request to the admin panel.
            request.session['admin_last_activity'] = current_time

        response = self.get_response(request)
        return response

class SubscriptionCheckMiddleware:
    """
    Checks if a regular user has an active subscription before allowing
    access to protected pages.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        
        # List of URLs that are always accessible, even without a subscription
        allowed_prefixes = [
            '/login/', '/logout/', '/signup/', '/subscription/', '/admin/',
            '/callback/', '/password_reset/', '/setup-2fa/', '/verify-2fa/',
            '/admin_login/', '/admin_otp_verify/', '/admin/verify-phrase/'
        ]

        if path == '/' or any(path.startswith(prefix) for prefix in allowed_prefixes):
            return self.get_response(request)

        if not request.user.is_authenticated:
            return self.get_response(request)

        if request.user.is_superuser:
            return self.get_response(request)

        try:
            user_account = Account.objects.filter(user=request.user).first()

            if not user_account:
                auth.logout(request)
                return redirect('login')

            if not user_account.is_subscription_active:
                return redirect('subscription')
        except Exception:
            auth.logout(request)
            return redirect('login')
        
        return self.get_response(request)
