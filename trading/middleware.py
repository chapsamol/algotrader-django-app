from django.utils import timezone
from django.shortcuts import redirect
from django.urls import reverse
from .models import Account


class SubscriptionCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Allow access to login, logout, signup, and subscription pages
        if request.path_info in [reverse('login'), reverse('logout'), reverse('signup'),
                                 reverse('subscription')] or request.path_info.startswith('/admin/'):
            return self.get_response(request)

        if request.user.is_authenticated:
            # Superusers should always have access
            if request.user.is_superuser:
                return self.get_response(request)

            try:
                master_account = Account.objects.get(user=request.user, is_master=True)
                if not master_account.is_subscription_active:
                    return redirect('subscription')
            except Account.DoesNotExist:
                # This case might happen if the master account was deleted, handle gracefully
                return redirect('login')

        response = self.get_response(request)
        return response
