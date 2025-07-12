from django.shortcuts import redirect
from django.contrib.auth import logout
from .models import Account


class SubscriptionCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info

        # Define allowed URL prefixes directly as strings.
        # This is more robust and avoids the NoReverseMatch error at startup.
        allowed_prefixes = [
            '/accounts/',  # Allows login, logout, and all password reset pages
            '/signup/',
            '/subscription/',
            '/admin/',
            '/logout/',
        ]

        # Check if the current path starts with any of the allowed prefixes
        is_allowed = any(path.startswith(prefix) for prefix in allowed_prefixes)

        if is_allowed:
            return self.get_response(request)

        # If the user is authenticated, check their subscription status
        if request.user.is_authenticated:
            # Superusers always have access
            if request.user.is_superuser:
                return self.get_response(request)

            try:
                # For regular users, find their account
                user_account = Account.objects.get(user=request.user)
                if not user_account.is_subscription_active:
                    # If their subscription is expired, send them to the subscription page.
                    return redirect('subscription')
            except Account.DoesNotExist:
                # This is an edge case. If the user is logged in but has no account,
                # log them out to prevent a redirect loop.
                logout(request)
                return redirect('login')

        # If the user is not authenticated and the path is not allowed,
        # Django's @login_required decorator on the view will handle the redirect to login.
        return self.get_response(request)