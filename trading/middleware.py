# trading/middleware.py

from django.shortcuts import redirect
from django.contrib.auth import logout
from .models import Account


class SubscriptionCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info

        # Define allowed paths directly as strings. This is more robust.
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
                # If a user is logged in but has no account, log them out
                # to prevent a redirect loop.
                logout(request)
                return redirect('login')

            if not user_account.is_subscription_active:
                # If their subscription is expired, send them to the subscription page.
                return redirect('subscription')

        # If the user is not authenticated and the path is not allowed,
        # Django's @login_required decorator on the view will handle the redirect to login.
        return self.get_response(request)
