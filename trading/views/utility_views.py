from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from trading.models import Account
from trading.decorators import token_required
from trading.forms import CustomAlgoInquiryForm  # Updated import

@login_required
@token_required
def check_subscription(request, token):
    """Check user's subscription status."""
    account = Account.objects.filter(user=request.user).first()
    if not account or not account.is_subscription_active():
        messages.error(request, "No active subscription found.")
        return redirect('subscription', token=token)
    return render(request, 'trading/subscription.html', {'account': account, 'token': token})

@login_required
@token_required
def volatility_scanner(request, token):
    """Render the volatility scanner interface."""
    accounts = Account.objects.filter(user=request.user)
    context = {'accounts': accounts, 'token': token}
    return render(request, 'trading/volatility_scanner.html', context)

@login_required
@token_required
def volatility_dashboard(request, token):
    """Render the volatility dashboard."""
    accounts = Account.objects.filter(user=request.user)
    context = {'accounts': accounts, 'token': token}
    return render(request, 'trading/volatility_dashboard.html', context)

def custom_solutions_view(request):
    """Render the custom solutions page."""
    return render(request, 'trading/custom_solutions.html')

@login_required
def submit_inquiry_view(request):
    """Handle submission of custom algo inquiries."""
    if request.method == 'POST':
        form = CustomAlgoInquiryForm(request.POST)
        if form.is_valid():
            inquiry = form.save(commit=False)
            inquiry.user = request.user
            inquiry.save()
            messages.success(request, "Your inquiry has been submitted successfully!")
            return redirect('custom_solutions')
        else:
            messages.error(request, "Please correct the errors in the form.")
    else:
        form = CustomAlgoInquiryForm()
    return render(request, 'trading/submit_inquiry.html', {'form': form})

@login_required
@token_required
def user_guide_view(request, token):
    """Render the user guide page."""
    return render(request, 'trading/user_guide.html', {'token': token})

@login_required
@token_required
def api_setup_guide_view(request, token):
    """Render the API setup guide page."""
    return render(request, 'trading/api_setup_guide.html', {'token': token})

def privacy_policy_view(request):
    """Render the privacy policy page."""
    return render(request, 'trading/privacy_policy.html')

def terms_and_conditions_view(request):
    """Render the terms and conditions page."""
    return render(request, 'trading/terms_and_conditions.html')

def about_us(request):
    """Render the about us page."""
    return render(request, 'trading/about_us.html')