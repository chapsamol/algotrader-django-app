from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from trading.decorators import token_required  # Ensure 'token_required' exists in 'trading/decorators.py'
from trading.forms import AccountForm, TradingSettingsForm, AlgoTradingSettingsForm, OptionsTradingSettingsForm  # Ensure these forms exist in 'trading/forms.py'
from trading.models import Account  # Use absolute import for clarity and to avoid ImportError
from kiteconnect import KiteConnect
from django.http import JsonResponse

@login_required
@token_required
def add_account(request, token):
    """Add a new trading account."""
    if request.method == 'POST':
        form = AccountForm(request.POST)
        if form.is_valid():
            account = form.save(commit=False)
            account.user = request.user
            if not request.user.is_superuser:
                account.is_master = False
            account.save()
            messages.success(request, f"Account '{account.account_name}' added successfully.")
            return redirect('dashboard', token=token)
    else:
        form = AccountForm()
    return render(request, 'trading/add_account.html', {'form': form, 'token': token})

@login_required
@token_required
def edit_account(request, account_id, token):
    """Edit an existing trading account."""
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.method == 'POST':
        original_secret = account.api_secret
        original_key = account.api_key
        form = AccountForm(request.POST, instance=account)
        if form.is_valid():
            updated_account = form.save(commit=False)
            if not form.cleaned_data.get('api_secret'):
                updated_account.api_secret = original_secret
            if updated_account.api_key != original_key or updated_account.api_secret != original_secret:
                updated_account.access_token = None
            updated_account.save()
            messages.success(request, f"Account '{account.account_name}' updated successfully.")
            return redirect('dashboard', token=token)
    else:
        form = AccountForm(instance=account)
    return render(request, 'trading/edit_account.html', {'form': form, 'account': account, 'token': token})

@login_required
@token_required
def delete_account(request, account_id, token):
    """Delete a trading account."""
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if not account.is_master:
        account.delete()
        messages.success(request, f"Account '{account.account_name}' deleted successfully.")
    else:
        messages.error(request, "Cannot delete master account.")
    return redirect('dashboard', token=token)

@login_required
@token_required
def kite_login(request, account_id, token):
    """Initiate Kite login for an account."""
    if request.user.is_superuser:
        account = get_object_or_404(Account, id=account_id)
    else:
        account = get_object_or_404(Account, id=account_id, user=request.user)
    
    if not account.api_key:
        messages.error(request, "API Key is not set for this account. Please edit the account to add it.")
        return redirect('dashboard', token=token)

    request.session['kite_login_account_id'] = account_id
    kite = KiteConnect(api_key=account.api_key)
    return redirect(kite.login_url())

def callback(request):
    """Handle Kite callback after authentication."""
    request_token = request.GET.get('request_token')
    account_id = request.session.get('kite_login_account_id')
    if not request_token or not account_id:
        return redirect('login')
    
    try:
        account = Account.objects.get(id=account_id)
    except Account.DoesNotExist:
        return redirect('login')

    kite = KiteConnect(api_key=account.api_key)
    try:
        data = kite.generate_session(request_token, api_secret=account.api_secret)
        account.access_token = data['access_token']
        account.save()
        if 'kite_login_account_id' in request.session:
            del request.session['kite_login_account_id']
        messages.success(request, "Kite account connected successfully.")
    except Exception as e:
        messages.error(request, f"Error generating session: {e}")
    return redirect('dashboard', token='user_token')  # Replace with actual token

@login_required
@token_required
def update_trading_settings(request, account_id, token):
    """Update trading settings for an account."""
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.method == 'POST':
        form = TradingSettingsForm(request.POST, instance=account)
        if form.is_valid():
            form.save()
            messages.success(request, f"Trading settings for '{account.account_name}' updated.")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field.replace('_', ' ').title()}: {error}")
    return redirect('dashboard', token=token)

@login_required
@token_required
def update_user_algotrading_settings(request, account_id, token):
    """Update algo trading settings for an account."""
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.method == 'POST':
        form = AlgoTradingSettingsForm(request.POST, instance=account, prefix=f"algo-{account.id}")
        if form.is_valid():
            form.save()
            messages.success(request, f"Algotrading settings for '{account.account_name}' updated.")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field.replace('_', ' ').title()}: {error}")
    return redirect('dashboard', token=token)

@login_required
def update_options_trading_settings(request, account_id):
    """Update options trading settings for an account."""
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.method == 'POST':
        form = OptionsTradingSettingsForm(request.POST, instance=account, prefix=f"options-{account.id}")
        if form.is_valid():
            form.save()
            messages.success(request, f"Options trading settings for '{account.account_name}' updated.")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field.replace('_', ' ').title()}: {error}")
    return redirect('dashboard', token='user_token')  # Replace with actual token

@login_required
def toggle_algo_status(request, account_id, engine_type):
    """Toggle algo trading status for an account."""
    if request.method == 'POST':
        account = get_object_or_404(Account, id=account_id, user=request.user)
        if engine_type == 'cash':
            account.is_algotrading_active = not account.is_algotrading_active
            account.save(update_fields=['is_algotrading_active'])
            new_status = account.is_algotrading_active
        elif engine_type == 'options':
            account.is_option_trading_active = not account.is_option_trading_active
            account.save(update_fields=['is_option_trading_active'])
            new_status = account.is_option_trading_active
        else:
            return JsonResponse({'status': 'error', 'message': 'Invalid engine type.'}, status=400)
        return JsonResponse({'status': 'success', 'is_active': new_status})
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'}, status=400)