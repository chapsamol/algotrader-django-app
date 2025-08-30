from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from trading.models import Account
from trading.decorators import token_required  # Updated import
from trading.forms import InquiryForm  # Assuming a form for inquiry submission

@login_required
@token_required
def check_subscription(request, token):
    """Check the user's subscription status."""
    try:
        account = Account.objects.filter(user=request.user).first()
        if not account:
            return JsonResponse({'status': 'error', 'message': 'No account found for user.'}, status=400)
        data = {
            'is_on_trial': account.is_on_trial(),
            'has_active_subscription': account.is_subscription_active,
            'dashboard_expiry': account.dashboard_expiry.isoformat() if account.dashboard_expiry else None,
            'algotrading_expiry': account.algotrading_expiry.isoformat() if account.algotrading_expiry else None,
            'chartink_algo_expiry': account.chartink_algo_expiry.isoformat() if account.chartink_algo_expiry else None,
            'full_course_expiry': account.full_course_expiry.isoformat() if account.full_course_expiry else None,
        }
        return JsonResponse({'status': 'success', 'data': data})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

@login_required
@token_required
def volatility_scanner(request, token):
    """Render the volatility scanner page."""
    return render(request, 'trading/volatility_scanner.html', {'token': token})

@login_required
@token_required
def volatility_dashboard(request, token):
    """Render the volatility dashboard page."""
    return render(request, 'trading/volatility_dashboard.html', {'token': token})

def custom_solutions_view(request):
    """Render the custom solutions page."""
    return render(request, 'trading/custom_solutions.html')

@login_required
def submit_inquiry_view(request):
    """Handle submission of custom solutions inquiry."""
    if request.method == 'POST':
        form = InquiryForm(request.POST)
        if form.is_valid():
            # Save or process the inquiry (e.g., save to database or send email)
            form.save()
            messages.success(request, "Your inquiry has been submitted successfully!")
            return redirect('custom_solutions')
        else:
            messages.error(request, "Please correct the errors in the form.")
    else:
        form = InquiryForm()
    return render(request, 'trading/submit_inquiry.html', {'form': form})

@login_required
@token_required
def user_guide_view(request, token):
    """Render the user guide documentation page."""
    return render(request, 'trading/user_guide.html', {'token': token})

@login_required
@token_required
def api_setup_guide_view(request, token):
    """Render the API setup guide documentation page."""
    return render(request, 'trading/api_setup_guide.html', {'token': token})

def privacy_policy_view(request):
    """Render the Privacy Policy page."""
    return render(request, 'trading/privacy_policy.html')

def terms_and_conditions_view(request):
    """Render the Terms and Conditions page."""
    return render(request, 'trading/terms_and_conditions.html')

def about_us(request):
    """Render the About Us page."""
    return render(request, 'trading/about_us.html')