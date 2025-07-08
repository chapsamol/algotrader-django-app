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
        # Allow access to pages that don't require a subscription check
        allowed_paths = [reverse('login'), reverse('logout'), reverse('signup'), reverse('subscription')]
        if request.path_info in allowed_paths or request.path_info.startswith('/admin/'):
            return self.get_response(request)

        if request.user.is_authenticated:
            # Superusers always have access
            if request.user.is_superuser:
                return self.get_response(request)

            # For regular users, find their primary account
            user_account = Account.objects.filter(user=request.user).first()

            if not user_account:
                # This is the edge case causing the loop.
                # The user is logged in but has no account. Log them out and send to login.
                logout(request)
                return redirect('login')

            if not user_account.is_subscription_active:
                # If their subscription is expired, send them to the subscription page.
                return redirect('subscription')

        # If the user is not authenticated at all, the @login_required decorator on the views will handle it.
        return self.get_response(request)
