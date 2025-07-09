# trading/middleware.py

from django.utils import timezone
from django.shortcuts import redirect
from django.urls import reverse
from .models import Account
from django.contrib.auth import logout # Import the logout function


class SubscriptionCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info

        # Define allowed paths directly as strings
        # This is more robust than using reverse() during middleware initialization
        allowed_prefixes = [
            '/accounts/',  # Allows login, logout, all password reset pages
            '/signup/',
            '/subscription/',
            '/admin/'
        ]

        # Check if the current path starts with any of the allowed prefixes
        is_allowed = any(path.startswith(prefix) for prefix in allowed_prefixes)

        if is_allowed:
            return self.get_response(request)

        if request.user.is_authenticated:
            if request.user.is_superuser:
                return self.get_response(request)

            user_account = Account.objects.filter(user=request.user).first()

            if not user_account:
                logout(request)
                return redirect('login')

            if not user_account.is_subscription_active:
                return redirect('subscription')

        # If not authenticated and not an allowed path, the @login_required decorator will handle it
        return self.get_response(request)
