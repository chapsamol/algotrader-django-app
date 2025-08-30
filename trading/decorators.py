from django.shortcuts import redirect
from django.contrib import messages
from functools import wraps
from .models import Account

def token_required(view_func):
    """
    Decorator to ensure the token in the URL is valid for the authenticated user.
    The token is expected to be a parameter in the URL and is verified against
    a stored token in the user's session or Account model.
    """
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        token = kwargs.get('token')
        if not token:
            messages.error(request, "No token provided.")
            return redirect('login')

        # Check if the user is authenticated
        if not request.user.is_authenticated:
            messages.error(request, "You must be logged in to access this page.")
            return redirect('login')

        # Example token validation logic
        # Option 1: Check token against session
        session_token = request.session.get('user_token')
        
        # Option 2: Check token against Account model (alternative approach)
        # Uncomment the following lines if token is stored in the Account model
        # try:
        #     account = Account.objects.get(user=request.user)
        #     valid_token = account.access_token == token
        # except Account.DoesNotExist:
        #     valid_token = False

        valid_token = session_token == token  # Use session-based token validation

        if not valid_token:
            messages.error(request, "Invalid or expired token.")
            return redirect('home')  # Redirect to home or login as needed

        return view_func(request, *args, **kwargs)
    return _wrapped_view