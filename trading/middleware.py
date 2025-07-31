# =============================================================================
# trading/middleware.py
# =============================================================================
from django.shortcuts import redirect
from django.contrib.auth import logout
from .models import Account
from django.urls import reverse
import logging
logger = logging.getLogger(__name__)
class OTPVerificationMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and request.user.is_superuser:
            # If the superuser is not OTP-verified for this session
            if not request.user.is_verified():
                allowed_paths = [
                    reverse('otp_verify'),
                    reverse('setup_2fa'),
                    reverse('logout'),
                    # Allow admin paths to be handled by OTPAdminSite
                    reverse('admin:login'),
                ]
                if request.path not in allowed_paths and not request.path.startswith('/admin/'):
                    return redirect('otp_verify')
        return self.get_response(request)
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
class ThreeFactorAdminMiddleware:
    """
    The final gatekeeper for the admin panel. Enforces all 3 factors.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith('/admin/'):
            return self.get_response(request)

        # Allow access to the login and logout pages
        if request.path in [reverse('admin:login'), reverse('admin:logout')]:
            return self.get_response(request)

        # 1. Block unauthenticated users
        if not request.user.is_authenticated:
            return redirect('login')

        # 2. Block regular users
        if not request.user.is_staff:
            messages.error(request, "You are not authorized to access this page.")
            return redirect('dashboard')

        # 3. Handle the 3FA flow for superusers
        if request.user.is_superuser:
            # Check if the user has passed the first two factors (password + OTP)
            if request.user.is_verified():
                # Now, check for the third factor (secret phrase)
                if not request.session.get('admin_3fa_verified'):
                    # If they haven't verified the phrase yet, redirect them to the phrase page
                    if request.path != reverse('admin_phrase_verify'):
                        return redirect('admin_phrase_verify')
            else:
                # If they are not even OTP-verified, send them back to the admin login
                return redirect('admin:login')

        return self.get_response(request) 
class SubscriptionCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        
        # Define allowed URL prefixes directly as strings.
        # This is more robust and avoids the NoReverseMatch error at startup.
        allowed_prefixes = [
            '/login/',
            '/logout/',
            '/signup/',
            '/subscription/',
            '/admin/',
            '/callback/', # Allow the broker login callback
            '/password_reset/', # Allows all password reset URLs
        ]

        # Check if the current path is the home page or starts with any of the allowed prefixes
        if path == '/' or any(path.startswith(prefix) for prefix in allowed_prefixes):
            return self.get_response(request)

        # If the user is not authenticated, the @login_required decorator will handle it.
        # We only proceed if they are authenticated.
        if not request.user.is_authenticated:
            return self.get_response(request)

        # Superusers always have access
        if request.user.is_superuser:
            return self.get_response(request)

        try:
            # FIX: Use .filter().order_by('-is_master').first() instead of .get() 
            # to handle multiple accounts and prioritize the master account for checks.
            user_account = Account.objects.filter(user=request.user).order_by('-is_master').first()

            if not user_account:
                # This is an edge case. If the user is logged in but has no account,
                # log them out to prevent a redirect loop.
                logout(request)
                return redirect('login')

            if not user_account.is_subscription_active:
                # If their subscription is expired, send them to the subscription page.
                return redirect('subscription')
        except Exception:
            # If any other unexpected error occurs, log the user out as a safety measure.
            logout(request)
            return redirect('login')
        
        return self.get_response(request)
