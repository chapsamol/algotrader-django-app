
import json
import redis
import ssl 
import logging
import math
import time
import calendar
from datetime import datetime, timedelta, date, time as dt_time
import pytz
import uuid
import csv
import os
from io import StringIO
from django.conf import settings
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.http import HttpResponse, JsonResponse
from django.core.files.storage import FileSystemStorage
from django.contrib import messages
from django.core.management import call_command
from django.contrib.staticfiles.storage import staticfiles_storage
from django.utils import timezone
from kiteconnect import KiteConnect
from django_otp.plugins.otp_totp.models import TOTPDevice
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login
from django_otp import verify_token
from django.shortcuts import redirect
import qrcode
from io import BytesIO
import  base64
from django.urls import reverse
from .utils import is_market_open
from .forms import CustomAlgoInquiryForm
from django.contrib import messages
from django.shortcuts  import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django_otp.plugins.otp_totp.models import TOTPDevice
from .forms import (
    AccountForm, TradingSettingsForm, LicenseKeyForm, AlgoTradingSettingsForm, 
    CustomSignupForm, CustomAuthenticationForm, ForgotPasswordStep1Form, ForgotPasswordSecretAnswerForm, ForgotPasswordSetPasswordForm, CustomSetPasswordForm
)
from .models import Account, Trade, SimulationTrade, LicenseKey, AlgoTrade,ClassRecording
from .utils import (
    is_market_open, get_kite, get_strike_step, send_telegram_message, 
    round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection,get_broker_client
)
from . import simulation
from django_otp import login as otp_login
logger = logging.getLogger(__name__)
order_logger = logging.getLogger('trading.views')
redis_client = get_redis_connection()
from django_otp.plugins.otp_totp.models import TOTPDevice
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.messages import get_messages
from django_ratelimit.decorators import ratelimit
from .models import ChartinkStrategy
from .forms import ChartinkStrategyForm
from .utils import send_telegram_message
from .models import Account, Course, ClassRecording
from django.utils import timezone
def is_superuser(user):
    return user.is_superuser


def home(request):
    """
    If the user is authenticated, redirect them to the dashboard.
    Otherwise, show them the new landing page.
    """
    if request.user.is_authenticated:
        return redirect('dashboard')
    return render(request, 'trading/landing_page.html')

@ratelimit(key='ip', rate='5/m', block=True) 
def login_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')

    if request.method == 'POST':
        form = CustomAuthenticationForm(request, data=request.POST)
        if form.is_valid():
            username = form.cleaned_data.get('username')
            password = form.cleaned_data.get('password')
            user = authenticate(request, username=username, password=password)

            if user is not None:
                account = Account.objects.filter(user=user).first()
                
                # Case 1: Regular user with 2FA enabled
                if not user.is_superuser and account and account.is_2fa_enabled:
                    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
                    if device:
                        request.session['pre_2fa_user_id'] = user.id
                        return redirect('otp_verify')
                
                # Case 2: Superuser (always requires OTP)
                if user.is_superuser:
                    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
                    if device:
                        request.session['pre_2fa_user_id'] = user.id
                        return redirect('otp_verify')

                # Case 3: Regular user without 2FA
                login(request, user)
                
                if not user.is_superuser:
                    if not TOTPDevice.objects.filter(user=user, confirmed=True).exists():
                         request.session['show_2fa_popup'] = True

                return redirect('dashboard')
            else:
                messages.error(request, "Invalid username or password.")
    else:
        form = CustomAuthenticationForm()
    return render(request, 'registration/login.html', {'form': form})
# --- Helper function for timezone-aware connection check ---
def is_broker_connected(account):
    if account.access_token and account.access_token_generated_at:
        ist = pytz.timezone('Asia/Kolkata')
        today_in_india = datetime.now(ist).date()
        token_date_in_india = account.access_token_generated_at.astimezone(ist).date()
        return token_date_in_india == today_in_india
    return False
def logout_view(request):
    """
    Logs the user out, clears the admin session flag, and records the event.
    """
    if request.user.is_authenticated:
        logger.info(f"User {request.user.username} logged out")
        if 'admin_access_granted' in request.session:
            del request.session['admin_access_granted']
    
    logout(request)
    return redirect('login')

def signup_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    if request.method == 'POST':
        form = CustomSignupForm(request.POST)
        if form.is_valid():
            user = form.save()
            account = Account.objects.create(
                user=user,
                # account_name=f"{user.username}-account",
                # is_master=False,
                subscription_expiry=timezone.now() + timedelta(days=1),
                secret_question=form.cleaned_data['secret_question']
            )
            account.set_secret_answer(form.cleaned_data['secret_answer'])
            account.save()
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            logger.info(f"New user {user.username} signed up and logged in")
            return redirect('dashboard')
    else:
        form = CustomSignupForm()
    return render(request, 'registration/signup.html', {'form': form})

@login_required
def setup_2fa_view(request):
    user = request.user
    if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
        messages.error(request, "2FA is already configured for your account.")
        return redirect('dashboard')

    # --- FIX: Fetch an existing unconfirmed device or create a new one ---
    device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
    if not device:
        device = TOTPDevice.objects.create(user=user, confirmed=False, name=f"{user.username}@algotrader")
    
    # This view now correctly handles the form submission from 2fa_setup.html
    if request.method == 'POST':
        token = request.POST.get('otp_token')
        # Verify the token against the fetched/created device
        if device.verify_token(token):
            device.confirmed = True
            device.save()
            if not user.is_superuser:
                account = Account.objects.get(user=user)
                account.is_2fa_enabled = True
                account.save()
            messages.success(request, "Two-Factor Authentication has been successfully enabled!")
            # --- FIX: Set a success flag and clear the prompt flag ---
            request.session['show_2fa_success_popup'] = True
            if 'show_2fa_popup' in request.session:
                del request.session['show_2fa_popup']
            return redirect('dashboard')
        else:
            messages.error(request, "Invalid OTP token. Please scan the QR code again and enter the new code.")

    otpauth_url = device.config_url
    img = qrcode.make(otpauth_url)
    buffered = BytesIO()
    img.save(buffered, format="PNG")
    img_str = base64.b64encode(buffered.getvalue()).decode('utf-8')
    qr_code_data = f"data:image/png;base64,{img_str}"

    return render(request, 'registration/2fa_setup.html', {'qr_code': qr_code_data})

# --- NEW: A simple view to clear the session flag via JavaScript ---
def clear_2fa_success_flag(request):
    if 'show_2fa_success_popup' in request.session:
        del request.session['show_2fa_success_popup']
    return JsonResponse({'status': 'ok'})
def otp_verify_view(request):
    """
    Handles OTP verification for both regular users and superusers.
    """
    user_id = request.session.get('pre_2fa_user_id')
    if not user_id:
        return redirect('login')
    
    user = User.objects.get(id=user_id)
    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()

    if not device:
        messages.error(request, "2FA is not set up correctly for your account.")
        return redirect('login')

    if request.method == 'POST':
        token = request.POST.get('otp_token')
        if device.verify_token(token):
            user.backend = 'django.contrib.auth.backends.ModelBackend'
            login(request, user)
            otp_login(request, device)
            
            # --- FIX: Safely remove the session key to prevent a KeyError ---
            # The login() function cycles the session, so the key might already be gone.
            # .pop() with a default value of None safely handles this.
            request.session.pop('pre_2fa_user_id', None)
            
            return redirect('dashboard')
        else:
            messages.error(request, "Invalid OTP token. Please try again.")
    
    return render(request, 'registration/otp_verify.html')

def admin_login(request):
    # --- SIMPLIFIED: The middleware now handles all access control. ---
    # This view is now only for processing the login form for superusers.
    if request.method == 'POST':
        form = CustomAuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            # We can be sure the user is a superuser because the middleware has already checked.
            request.session['admin_login_user_id'] = user.id
            return redirect('admin_otp_verify')
        else:
            messages.error(request, "Invalid superuser credentials.")
    else:
        form = CustomAuthenticationForm()
    return render(request, 'registration/admin_login.html', {'form': form})

def admin_otp_verify(request):
    user_id = request.session.get('admin_login_user_id')
    if not user_id:
        return redirect('admin_login')
    
    user = User.objects.get(id=user_id)
    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()

    if request.method == 'POST':
        token = request.POST.get('otp_token')
        if device and device.verify_token(token):
            # Mark OTP as verified and proceed to phrase verification
            request.session['admin_otp_verified'] = True
            return redirect('admin_phrase_verify')
        else:
            messages.error(request, "Invalid OTP token.")
    
    return render(request, 'registration/admin_otp_verify.html')
@ratelimit(key='ip', rate='5/m', block=True) 
def forgot_password_step1(request):
    if request.method == 'POST':
        form = ForgotPasswordStep1Form(request.POST)
        if form.is_valid():
            username = form.cleaned_data['username']
            try:
                user = User.objects.get(username=username)
                if user.is_superuser:
                    request.session['password_reset_user_id'] = user.id
                    return redirect('superuser_password_reset_step1')
                
                return redirect('password_reset_verify_secret', user_id=user.id)
            except User.DoesNotExist:
                form.add_error('username', 'No user found with that email address.')
    else:
        form = ForgotPasswordStep1Form()
    return render(request, 'registration/password_reset_step1.html', {'form': form})

def password_reset_verify_secret(request, user_id):
    user = get_object_or_404(User, id=user_id)
    account = get_object_or_404(Account, user=user)

    if request.method == 'POST':
        form = ForgotPasswordSecretAnswerForm(user, request.POST)
        if form.is_valid():
            device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
            if device:
                # --- FIX: Redirect to the new, unique URL name ---
                return redirect('custom_password_reset_confirm', user_id=user.id)
            else:
                return redirect('password_reset_setup_2fa', user_id=user.id)
    else:
        form = ForgotPasswordSecretAnswerForm(user)

    return render(request, 'registration/password_reset_step2.html', {
        'form': form,
        'secret_question': account.get_secret_question_display()
    })

def password_reset_setup_2fa(request, user_id):
    user = get_object_or_404(User, id=user_id)
    device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
    if not device:
        device = TOTPDevice.objects.create(user=user, confirmed=False, name=f"{user.username}@algotrader")

    if request.method == 'POST':
        token = request.POST.get('otp_token')
        if device.verify_token(token):
            device.confirmed = True
            device.save()
            account = Account.objects.get(user=user)
            account.is_2fa_enabled = True
            account.save()
            messages.success(request, "Two-Factor Authentication has been enabled. You can now set your new password.")
            # --- FIX: Redirect to the new, unique URL name ---
            return redirect('custom_password_reset_confirm', user_id=user.id)
        else:
            messages.error(request, "Invalid OTP token. Please try again.")

    otpauth_url = device.config_url
    img = qrcode.make(otpauth_url)
    buffered = BytesIO()
    img.save(buffered, format="PNG")
    img_str = base64.b64encode(buffered.getvalue()).decode('utf-8')
    qr_code_data = f"data:image/png;base64,{img_str}"

    return render(request, 'registration/password_reset_force_setup_2fa.html', {'qr_code': qr_code_data})

# --- FIX: Renamed view to match the new URL pattern ---
def custom_password_reset_confirm(request, user_id):
    user = get_object_or_404(User, id=user_id)
    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()

    storage = get_messages(request)
    for message in storage:
        pass
    storage.used = True

    FormClass = ForgotPasswordSetPasswordForm if device else CustomSetPasswordForm
    
    if request.method == 'POST':
        form = FormClass(user, request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Your password has been successfully reset.")
            return redirect('login')
    else:
        form = FormClass(user)

    return render(request, 'registration/custom_password_reset_confirm.html', {'form': form, 'user': user})


def superuser_password_reset_step1_totp(request):
    """Step 1 for superuser: Verify TOTP token."""
    user_id = request.session.get('password_reset_user_id')
    if not user_id:
        return redirect('password_reset')
    
    user = get_object_or_404(User, id=user_id, is_superuser=True)
    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()

    if not device:
        messages.error(request, "No 2FA device found for the superuser account. Password cannot be reset through this method.")
        return redirect('login')

    if request.method == 'POST':
        token = request.POST.get('otp_token')
        if device.verify_token(token):
            request.session['password_reset_totp_verified'] = True
            messages.success(request, "TOTP token verified successfully.")
            return redirect('superuser_password_reset_step2')
        else:
            messages.error(request, "Invalid OTP token. Please try again.")

    return render(request, 'registration/superuser_password_reset_step1.html')

def superuser_password_reset_step2_phrase(request):
    """Step 2 for superuser: Verify the 15-word secret phrase."""
    if not request.session.get('password_reset_totp_verified'):
        return redirect('password_reset')

    user_id = request.session.get('password_reset_user_id')
    user = get_object_or_404(User, id=user_id)
    account = get_object_or_404(Account, user=user)

    if request.method == 'POST':
        # Combine the 15 words from the form into a single string
        phrase_words = [request.POST.get(f'word_{i}', '') for i in range(1, 16)]
        secret_phrase = ' '.join(phrase_words).strip()
        
        if account.check_secret_phrase(secret_phrase):
            request.session['password_reset_phrase_verified'] = True
            messages.success(request, "Secret phrase verified successfully.")
            return redirect('superuser_password_reset_step3')
        else:
            messages.error(request, "The secret phrase is incorrect. Please try again.")

    return render(request, 'registration/superuser_password_reset_step2.html')

def superuser_password_reset_step3_confirm(request):
    """Step 3 for superuser: Set the new password."""
    if not request.session.get('password_reset_phrase_verified'):
        return redirect('password_reset')

    user_id = request.session.get('password_reset_user_id')
    user = get_object_or_404(User, id=user_id)

    if request.method == 'POST':
        form = SetPasswordForm(user, request.POST)
        if form.is_valid():
            form.save()
            # Clean up the session
            del request.session['password_reset_user_id']
            del request.session['password_reset_totp_verified']
            del request.session['password_reset_phrase_verified']
            messages.success(request, "Your password has been successfully reset.")
            return redirect('login')
    else:
        form = SetPasswordForm(user)
    
    return render(request, 'registration/superuser_password_reset_step3.html', {'form': form})

def admin_secret_phrase_verify_view(request):
    user_id = request.session.get('admin_login_user_id')
    otp_verified = request.session.get('admin_otp_verified')
    
    if not user_id or not otp_verified:
        return redirect('admin_login')

    user = User.objects.get(id=user_id)
    
    # --- FIX: Fetch the superuser's single account directly ---
    try:
        account = user.account
    except Account.DoesNotExist:
        messages.error(request, "Superuser account not found.")
        return redirect('admin_login')

    if request.method == 'POST':
        phrase_words = [request.POST.get(f'word_{i}', '') for i in range(1, 16)]
        secret_phrase = ' '.join(phrase_words).strip()
        
        if account and account.check_secret_phrase(secret_phrase):
            user.backend = 'django.contrib.auth.backends.ModelBackend'
            login(request, user)
            otp_login(request, TOTPDevice.objects.get(user=user, confirmed=True))
            
            request.session['admin_access_granted'] = True
            request.session['admin_last_activity'] = time.time()
            
            # Clean up temporary session keys
            request.session.pop('admin_login_user_id', None)
            request.session.pop('admin_otp_verified', None)
            
            messages.success(request, "Admin access granted.")
            return redirect('admin:index')
        else:
            messages.error(request, "The secret phrase is incorrect.")

    return render(request, 'registration/admin_phrase_verify.html')

def password_reset_done(request):
    return render(request, 'registration/password_reset_done.html')

# @login_required
# def dashboard(request):
#     if request.user.is_staff and not request.user.is_superuser and not request.session.get('django_otp_verified'):
#         logger.info(f"Admin {request.user.username} not OTP verified, redirecting")
#         return redirect('login')
    
#     # Device Detection
#     user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
#     is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    
#     # Fetch Core Data
#     accounts = Account.objects.filter(user=request.user).order_by('-is_master')
#     primary_account = accounts.first()
    
#     # Prepare User-Specific Algotrading Forms
#     account_algo_forms = {
#         account.id: AlgoTradingSettingsForm(instance=account, prefix=f"algo-{account.id}")
#         for account in accounts
#     }
    
#     # Determine Subscription Status
#     is_on_trial = False
#     has_active_subscription = False
#     if primary_account and not request.user.is_superuser:
#         has_used_key = LicenseKey.objects.filter(used_by=request.user).exists()
#         if not has_used_key and primary_account.is_subscription_active:
#             is_on_trial = True
#         elif has_used_key and primary_account.is_subscription_active:
#             has_active_subscription = True
    
#     # Assemble the Final Context Dictionary
#     context = {
#         'accounts': accounts,
#         'account_algo_forms': account_algo_forms,
#         'primary_account': primary_account,
#         'market_open': is_market_open(),
#         'is_on_trial': is_on_trial,
#         'has_active_subscription': has_active_subscription,
#     }
    
#     # Render the Correct Template
#     if is_mobile:
#         logger.info(f"Mobile device detected for user {request.user.username}. Serving mobile dashboard.")
#         return render(request, 'trading/dashboard_mobile.html', context)
#     else:
#         logger.info(f"Desktop device detected for user {request.user.username}. Serving desktop dashboard.")
#         return render(request, 'trading/dashboard.html', context)
@login_required
def dashboard(request):
    """
    Displays the main dashboard for the logged-in user, now simplified
    for a one-to-one account model.
    """
    # Device Detection
    user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
    is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    
    # --- SIMPLIFIED: Directly access the user's single account ---
    user_account = request.user.account
     # --- NEW: Timezone-aware connection check ---
    is_connected = False
    if user_account.access_token and user_account.access_token_generated_at:
        ist = pytz.timezone('Asia/Kolkata')
        today_in_india = datetime.now(ist).date()
        token_date_in_india = user_account.access_token_generated_at.astimezone(ist).date()
        if token_date_in_india == today_in_india:
            is_connected = True
    # Determine Subscription Status
    is_on_trial = False
    has_active_subscription = False
    if not request.user.is_superuser:
        has_used_key = LicenseKey.objects.filter(used_by=request.user).exists()
        if not has_used_key and user_account.is_subscription_active:
            is_on_trial = True
        elif has_used_key and user_account.is_subscription_active:
            has_active_subscription = True
    
    # Assemble the Final Context Dictionary
    context = {
        'account': user_account,
        'account_algo_form': AlgoTradingSettingsForm(instance=user_account),
        'market_open': is_market_open(),
        'is_on_trial': is_on_trial,
        'has_active_subscription': has_active_subscription,
        'is_connected': is_broker_connected(user_account),
    }
    
    # Render the Correct Template
    template_name = 'trading/dashboard_mobile.html' if is_mobile else 'trading/dashboard.html'
    logger.info(f"Serving {template_name} for user {request.user.username}.")
    return render(request, template_name, context)

@login_required
def chartink_scanner_view(request, strategy_id=None):
    """
    Handles the logic for the Chartink Scanner Algotrading page.
    - If strategy_id is provided, it handles editing an existing strategy.
    - Otherwise, it handles creating a new strategy, enforcing a 4-strategy limit.
    """
    instance = None
    if strategy_id:
        instance = get_object_or_404(ChartinkStrategy, id=strategy_id, user=request.user)

    if request.method == 'POST':
        if not instance:
            user_strategy_count = ChartinkStrategy.objects.filter(user=request.user).count()
            if user_strategy_count >= 4:
                messages.error(request, "You have reached the maximum of 4 strategies for the basic plan. Please contact 7749995311 for a custom plan.")
                return redirect('chartink_scanner')

        form = ChartinkStrategyForm(request.POST, instance=instance)
        if form.is_valid():
            strategy = form.save(commit=False)
            strategy.user = request.user
            strategy.save()
            form.save_m2m() # Important for saving ManyToManyFields

            # --- FIX: Correctly handle the list from the JSONField ---
            action = "updated" if instance else "created"
            
            alert_name = strategy.alert_name or "Not set"
            time_exit = f"{strategy.time_based_exit_minutes} mins" if strategy.time_based_exit_minutes else "Not set"
            conditions = strategy.chartink_conditions or "Not set"
            
            # The 'selected_indices' field is now a list of strings
            selected_indices = strategy.selected_indices
            indices = ", ".join(selected_indices) if selected_indices else "None"
            
            sector_filter_status = 'On' if strategy.gainer_loser_filter else 'Off'
            index_exit_status = 'On' if strategy.index_exit_enabled else 'Off'

            message = (
                f"🔔 Chartink Strategy {action.capitalize()} 🔔\n\n"
                f"User: {request.user.username}\n"
                f"Strategy: {strategy.strategy_name}\n"
                f"----------------------------------\n"
                f"Direction: {strategy.get_direction_display()}\n"
                f"Time: {strategy.start_time.strftime('%H:%M')} - {strategy.end_time.strftime('%H:%M')}\n"
                f"Capital/Trade: ₹{strategy.trade_capital}\n"
                f"Max Trades/Day: {strategy.total_trades_per_day}\n"
                f"----------------------------------\n"
                f"Target: {strategy.target_percentage}%\n"
                f"Stop Loss: {strategy.stoploss_percentage}%\n"
                f"Trailing SL: {strategy.trailing_stoploss_percentage}%\n"
                f"----------------------------------\n"
                f"Sector Filter: {sector_filter_status}\n"
                f"Selected Sectors: {indices}\n"
                f"Index-Based Exit: {index_exit_status}\n"
                f"Time-Based Exit: {time_exit}\n"
                f"----------------------------------\n"
                f"Alert Name: {alert_name}\n"
                f"Conditions: {conditions}"
            )
            send_telegram_message(message)

            messages.success(request, f"Strategy '{strategy.strategy_name}' has been saved successfully!")
            return redirect('chartink_scanner')
        else:
            messages.error(request, "Please correct the errors below.")
    else:
        form = ChartinkStrategyForm(instance=instance)

    user_strategies = ChartinkStrategy.objects.filter(user=request.user).order_by('-created_at')

    context = {
        'form': form,
        'strategies': user_strategies,
        'editing_strategy': instance
    }
    return render(request, 'trading/chartink_scanner.html', context)

@login_required
def account_settings_view(request):
    """
    Handles editing the user's single trading account.
    """
    user_account = request.user.account
    if request.method == 'POST':
        form = AccountForm(request.POST, instance=user_account)
        if form.is_valid():
            form.save()
            messages.success(request, "Your account settings have been updated.")
            return redirect('dashboard')
    else:
        form = AccountForm(instance=user_account)
    
    return render(request, 'trading/account_settings.html', {'form': form})
@login_required
def delete_chartink_strategy(request, strategy_id):
    """
    Handles the deletion of a Chartink strategy.
    """
    if request.method == 'POST':
        strategy = get_object_or_404(ChartinkStrategy, id=strategy_id, user=request.user)
        strategy_name = strategy.strategy_name
        strategy.delete()

        message = (
            f"🗑️ Chartink Strategy Deleted 🗑️\n\n"
            f"User: {request.user.username}\n"
            f"Strategy Name: {strategy_name}"
        )
        send_telegram_message(message)

        messages.success(request, f"Strategy '{strategy_name}' has been deleted.")
    return redirect('chartink_scanner')


@login_required
def toggle_strategy_status(request, strategy_id):
    """
    Handles the on/off toggle for a Chartink strategy via a fetch request.
    """
    if request.method == 'POST':
        strategy = get_object_or_404(ChartinkStrategy, id=strategy_id, user=request.user)
        strategy.is_active = not strategy.is_active
        strategy.save()

        status = "activated" if strategy.is_active else "paused"
        message = (
            f"⏯️ Chartink Strategy Status Changed ⏯️\n\n"
            f"User: {request.user.username}\n"
            f"Strategy Name: {strategy.strategy_name}\n"
            f"New Status: {status.capitalize()}"
        )
        send_telegram_message(message)

        return JsonResponse({'status': 'success', 'is_active': strategy.is_active})
    
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})
    
# New views for the legal pages
def privacy_policy_view(request):
    """Renders the privacy policy page."""
    return render(request, 'trading/privacy_policy.html')

def terms_and_conditions_view(request):
    """Renders the terms and conditions page."""
    return render(request, 'trading/terms_and_conditions.html')


def get_dashboard_data(request):
    """API endpoint to fetch all live dashboard data from Redis and the database."""
    data = {
        'top_gainers': [], 'top_losers': [],
        'top_sectors': [], 'bottom_sectors': [],
        'is_ws_running': False,
        'grouped_trades': {},
        'simulation_summary': {'total_pnl': 0, 'wins': 0, 'losses': 0},
        'algotrades': [],
        'simulation_trades': [] # <-- NEW: Add a key for detailed sim trades
    }
    
    instrument_map = {}
    live_data = {}
    fno_symbols = set()

    if redis_client:
        try:
            data['is_ws_running'] = redis_client.get('websocket_status') == b'running'
            
            instrument_map = json.loads(redis_client.get('instrument_map') or '{}')
            live_data = json.loads(redis_client.get('live_data') or '{}')
            
            # --- FIX: Fetch F&O symbols ---
            fno_symbols = redis_client.smembers('fno_tradable_symbols')
            
            top_gainers_raw = redis_client.get('top_gainers')
            top_losers_raw = redis_client.get('top_losers')
            top_sectors_raw = redis_client.get('top_sectors')
            bottom_sectors_raw = redis_client.get('bottom_sectors')

            top_gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
            top_losers = json.loads(top_losers_raw) if top_losers_raw else []

            # --- FIX: Add is_fno flag to each stock ---
            for stock in top_gainers:
                stock['is_fno'] = stock['symbol'] in fno_symbols
            for stock in top_losers:
                stock['is_fno'] = stock['symbol'] in fno_symbols

            data['top_gainers'] = top_gainers
            data['top_losers'] = top_losers
            data['top_sectors'] = json.loads(top_sectors_raw) if top_sectors_raw else []
            data['bottom_sectors'] = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []

        except Exception as e:
            logger.error(f"API Error fetching Redis data: {e}")

    if request.user.is_authenticated:
        open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
        grouped_trades = {}
        for trade in open_trades_qs:
            group_id = trade.trade_group_id
            if group_id not in grouped_trades:
                grouped_trades[group_id] = {'trades': [], 'pnl': 0}
            
            token = next((t for t, d in instrument_map.items() if d['symbol'] == trade.symbol), None)
            ltp = live_data.get(token, {}).get('ltp', trade.entry_price)
            
            pnl = 0
            if ltp and trade.entry_price:
                if trade.transaction_type == 'BUY':
                    pnl = (ltp - trade.entry_price) * trade.quantity
                else:
                    pnl = (trade.entry_price - ltp) * trade.quantity
            
            grouped_trades[group_id]['trades'].append({
                'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type,
                'quantity': trade.quantity, 'entry_price': trade.entry_price
            })
            grouped_trades[group_id]['pnl'] += pnl

        data['grouped_trades'] = grouped_trades

        if request.user.is_superuser:
            sim_trades = SimulationTrade.objects.filter(user=request.user)
            data['simulation_summary'] = {
                'total_pnl': sum(t.pnl for t in sim_trades.filter(status='CLOSED')),
                'wins': sim_trades.filter(status='CLOSED', pnl__gt=0).count(),
                'losses': sim_trades.filter(status='CLOSED', pnl__lte=0).count()
            }
            algotrades_qs = AlgoTrade.objects.all().order_by('-entry_time')[:10]
            data['algotrades'] = list(algotrades_qs.values('symbol', 'transaction_type', 'entry_price', 'status', 'pnl'))
            # --- NEW: Fetch and serialize detailed simulation trades ---
            sim_trades_qs = SimulationTrade.objects.filter(user=request.user).order_by('-entry_time')
            data['simulation_trades'] = list(sim_trades_qs.values(
                'symbol', 'option_type', 'entry_price', 'exit_price', 'pnl', 
                'status', 'target_price', 'stop_loss_price', 'exit_reason'
            ))
    return JsonResponse(data)




@login_required
def update_user_algotrading_settings(request, account_id):
    """Handles the form submission for user-specific algo settings."""
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.method == 'POST':
        form = AlgoTradingSettingsForm(request.POST, instance=account, prefix=f"algo-{account.id}")
        if form.is_valid():
            form.save()
            messages.success(request, f"Algotrading settings for '{account.account_name}' have been updated.")
        else:
            # FIX: Log the specific errors and show them to the user
            logger.error(f"Form validation failed for user {request.user.username}, account {account_id}: {form.errors.as_json()}")
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field.replace('_', ' ').title()}: {error}")
    return redirect('dashboard')

@login_required
def subscription_view(request):
    message = None
    if request.method == 'POST' and 'activate_license' in request.POST:
        license_form = LicenseKeyForm(request.POST)
        if license_form.is_valid():
            key_str = license_form.cleaned_data['license_key']
            try:
                license_key = LicenseKey.objects.get(key=key_str, is_used=False)
                user_account = Account.objects.filter(user=request.user).first()

                now = timezone.now()

                # --- NEW: Granular Subscription Logic ---
                def update_expiry(current_expiry, duration_days):
                    start_date = max(now, current_expiry) if current_expiry else now
                    return start_date + timedelta(days=duration_days)

                if license_key.dashboard_duration > 0:
                    user_account.dashboard_expiry = update_expiry(user_account.dashboard_expiry, license_key.dashboard_duration)
                if license_key.algotrading_duration > 0:
                    user_account.algotrading_expiry = update_expiry(user_account.algotrading_expiry, license_key.algotrading_duration)
                if license_key.chartink_algo_duration > 0:
                    user_account.chartink_algo_expiry = update_expiry(user_account.chartink_algo_expiry, license_key.chartink_algo_duration)

                if license_key.plan_type in ['basic', 'premium', 'one_to_one']:
                    user_account.full_course_expiry = update_expiry(user_account.full_course_expiry, 365) # 1 year access
                
                if license_key.plan_type == 'individual' and license_key.course:
                    user_account.purchased_courses.add(license_key.course)

                user_account.save()
                license_key.is_used = True
                license_key.used_by = request.user
                license_key.save()
                
                messages.success(request, "Your plan has been successfully activated!")
                return redirect('dashboard')
            except LicenseKey.DoesNotExist:
                message = "Invalid or already used license key."
    else:
        license_form = LicenseKeyForm()

    qr_code_url = None # Add your QR code logic here if needed
    return render(request, 'trading/subscription.html', {'license_form': license_form, 'message': message, 'qr_code_url': qr_code_url})


@login_required
def class_recordings(request):
    if request.method == 'POST' and request.user.is_superuser:
        # Logic for adding a new recording
        course_id = request.POST.get('course')
        title = request.POST.get('title')
        youtube_url = request.POST.get('youtube_url')

        if course_id and title and youtube_url:
            course = get_object_or_404(Course, id=course_id)
            ClassRecording.objects.create(
                course=course,
                title=title,
                youtube_url=youtube_url,
                created_by=request.user
            )
            messages.success(request, "New class recording added successfully!")
        else:
            messages.error(request, "All fields are required to add a new recording.")
        return redirect('class_recordings')

    # Logic for displaying the page (GET request)
    all_courses = Course.objects.all().prefetch_related('recordings')
    user_account = Account.objects.filter(user=request.user).first()
    
    accessible_courses = set()
    if user_account:
        if user_account.full_course_expiry and user_account.full_course_expiry > timezone.now():
            accessible_courses = {course.id for course in all_courses}
        else:
            accessible_courses = {course.id for course in user_account.purchased_courses.all()}
    
    demo_course = Course.objects.filter(is_demo_course=True).first()
    if demo_course:
        accessible_courses.add(demo_course.id)

    for course in all_courses:
        course.is_accessible = course.id in accessible_courses

    context = {
        'courses': all_courses,
        'is_superuser': request.user.is_superuser
    }
    return render(request, 'trading/class_recordings.html', context)

@login_required
def delete_recording(request, recording_id):
    """Handles the deletion of a single class recording."""
    if not request.user.is_superuser:
        return redirect('class_recordings')
    
    if request.method == 'POST':
        recording = get_object_or_404(ClassRecording, id=recording_id)
        recording.delete()
        messages.success(request, "The recording has been successfully deleted.")
    
    return redirect('class_recordings')

@login_required
def volatility_scanner(request):
    """
    Renders the correct volatility scanner template based on device.
    Data is loaded via AJAX.
    """
    user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
    is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    
    if is_mobile:
        return render(request, 'trading/volatility_scanner_mobile.html')
    else:
        return render(request, 'trading/volatility_scanner.html')

@login_required
def get_volatility_scanner_data(request):
    """API endpoint to fetch the latest pre-calculated scanner results from Redis."""
    data = {
        'unwinding_results': [],
        'top_stocks_details': [],
        'last_updated': None
    }
    try:
        if redis_client:
            scanner_data_raw = redis_client.get('volatility_scanner_data')
            if scanner_data_raw:
                data = json.loads(scanner_data_raw)
    except Exception as e:
        logger.error(f"API Error fetching volatility scanner data from Redis: {e}")

    return JsonResponse(data)
@login_required
def place_single_option_sell(request):
    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        try:
            strike = float(request.POST.get('strike'))
        except (ValueError, TypeError):
            messages.error(request, "Invalid strike price provided.")
            return redirect('volatility_scanner')
            
        option_type = request.POST.get('option_type')
        lots = int(request.POST.get('lots', 1))

        primary_account = Account.objects.filter(user=request.user, is_master=True).first()
        if not primary_account or not primary_account.access_token:
            messages.error(request, "Your primary account is not connected.")
            return redirect('volatility_scanner')

        kite = get_kite(primary_account)
        trade_group_id = uuid.uuid4().hex
        order_logger.info(f"SINGLE OPTION SELL: Initiating for {symbol} {strike} {option_type}")

        try:
            instruments = kite.instruments("NFO")
            expiry = get_last_thursday_of_month(datetime.now().year, datetime.now().month)
            
            instrument = next((inst for inst in instruments if inst['name'] == symbol and inst['strike'] == strike and inst['instrument_type'] == option_type and inst['expiry'] == expiry), None)
            if not instrument:
                raise Exception(f"Could not find {option_type} instrument for {symbol} at strike {strike}.")

            # Fetch the quote to get the bid price for a limit order
            instrument_name_for_quote = f"NFO:{instrument['tradingsymbol']}"
            quote = kite.quote(instrument_name_for_quote)
            bid_price = quote[instrument_name_for_quote]['depth']['buy'][0]['price']

            if bid_price == 0:
                raise Exception("Option is illiquid (no buyers). Cannot place order.")

            order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NFO,
                tradingsymbol=instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL,
                quantity=lots * instrument['lot_size'],
                product=kite.PRODUCT_NRML,
                order_type=kite.ORDER_TYPE_LIMIT,
                price=bid_price
            )
            order_logger.info(f"SINGLE OPTION SELL: Placed LIMIT order for {instrument['tradingsymbol']} @ {bid_price}, Order ID: {order_id}")
            Trade.objects.create(
                account=primary_account, symbol=instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL, trade_type='OPTION',
                quantity=lots * instrument['lot_size'], status='PENDING_ENTRY',
                entry_order_id=order_id, trade_group_id=trade_group_id
            )
            messages.success(request, f"Sell order for {instrument['tradingsymbol']} placed successfully!")
        except Exception as e:
            messages.error(request, f"Error placing order: {e}")
            order_logger.error(f"SINGLE OPTION SELL FAILED: {e}", exc_info=True)
            return redirect('volatility_scanner')

    return redirect('dashboard')


@login_required
def add_account(request):
    if request.method == 'POST':
        form = AccountForm(request.POST)
        if form.is_valid():
            account = form.save(commit=False)
            account.user = request.user
            if not request.user.is_superuser:
                account.is_master = False
            account.save()
            return redirect('dashboard')
    else:
        form = AccountForm()
    return render(request, 'trading/add_account.html', {'form': form})


@login_required
def edit_account(request, account_id):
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
            return redirect('dashboard')
    else:
        form = AccountForm(instance=account)
    return render(request, 'trading/edit_account.html', {'form': form, 'account': account})


# @login_required
# def delete_account(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if not account.is_master:
#         account.delete()
#     return redirect('dashboard')
@login_required
def delete_account_view(request):
    """
    Handles deleting the user's single trading account.
    """
    if request.method == 'POST':
        request.user.account.delete()
        # You might want to delete the user as well
        # request.user.delete() 
        messages.success(request, "Your account has been deleted.")
        return redirect('home')
    return render(request, 'trading/delete_account_confirm.html')


@login_required
def kite_login(request):
    """
    Initiates the Kite Connect login flow for the user's single account.
    """
    # --- MODIFIED: Fetch the account directly from the user ---
    account = request.user.account
    if not account.api_key:
        messages.error(request, "Your API Key is not configured in your account settings.")
        return redirect('dashboard')

    # Store the account ID in the session to use in the callback
    request.session['kite_login_account_id'] = account.id
    
    kite = KiteConnect(api_key=account.api_key)
    return redirect(kite.login_url())


def callback(request):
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
        
        # --- MODIFIED: Save the current timestamp ---
        account.access_token_generated_at = timezone.now()
        
        account.save()
        
        if 'kite_login_account_id' in request.session:
            del request.session['kite_login_account_id']
            
    except Exception as e:
        print(f"Error generating session for account {account_id}: {e}")

    return redirect('dashboard')

@login_required
def update_trading_settings(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.method == 'POST':
        form = TradingSettingsForm(request.POST, instance=account)
        if form.is_valid():
            form.save()
    return redirect('dashboard')


def check_ws_status(request):
    is_running = redis_client.get('websocket_status') == b'running'
    initial_data_loaded = redis_client.get('initial_data_loaded') == b'true'
    return JsonResponse({'ready': is_running and initial_data_loaded})


# @login_required
# def place_order_cash(request):
#     if not is_market_open():
#         messages.error(request, "Market is closed.")
#         return redirect('dashboard')

#     if request.method == 'POST':
#         symbol = request.POST.get('symbol')
#         transaction_type = request.POST.get('transaction_type')

#         accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False)
#         if not accounts_to_trade:
#             messages.error(request, "No connected accounts to trade with.")
#             return redirect('dashboard')

#         trade_group_id = uuid.uuid4().hex

#         for account in accounts_to_trade:
#             kite = get_kite(account)
#             if not kite: continue

#             try:
#                 ltp_data = kite.ltp(f"NSE:{symbol}")
#                 ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
#                 if ltp == 0: raise Exception("LTP is 0")

#                 quantity = math.floor(account.trade_capital / ltp)
#                 if quantity == 0: raise Exception("Insufficient capital for 1 share")

#                 order_id = kite.place_order(
#                     variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#                     tradingsymbol=symbol, transaction_type=transaction_type,
#                     quantity=quantity, product=kite.PRODUCT_MIS,
#                     order_type=kite.ORDER_TYPE_MARKET,
#                 )
#                 order_logger.info(
#                     f"PLACED [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Order ID: {order_id}")

#                 is_reconciled = False
#                 for _ in range(5):
#                     time.sleep(1)
#                     order_history = kite.order_history(order_id)
#                     if order_history:
#                         last_order = order_history[-1]
#                         if last_order['status'] == 'COMPLETE':
#                             Trade.objects.create(
#                                 account=account, symbol=symbol, transaction_type=transaction_type,
#                                 trade_type='CASH', quantity=quantity, entry_order_id=order_id,
#                                 status='OPEN', entry_price=last_order['average_price'], trade_group_id=trade_group_id
#                             )
#                             messages.success(request, f"Trade for {symbol} executed successfully.")
#                             is_reconciled = True
#                             break
#                         elif last_order['status'] in ['REJECTED', 'CANCELLED']:
#                             messages.error(request,
#                                            f"Trade for {symbol} failed: {last_order.get('status_message', 'Unknown reason')}")
#                             is_reconciled = True
#                             break

#                 if not is_reconciled:
#                     Trade.objects.create(
#                         account=account, symbol=symbol, transaction_type=transaction_type,
#                         trade_type='CASH', quantity=quantity, entry_order_id=order_id,
#                         status='PENDING_ENTRY', trade_group_id=trade_group_id
#                     )
#                     messages.info(request, f"Trade for {symbol} placed but confirmation is pending. Please reconcile.")

#             except Exception as e:
#                 messages.error(request, f"Failed to place trade for {symbol}: {e}")
#                 order_logger.error(
#                     f"FAILED [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Reason: {e}")

#     return redirect('dashboard')

@login_required
def place_order_cash(request):
    if not is_market_open():
        messages.error(request, "Market is closed.")
        return redirect('dashboard')

    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        transaction_type = request.POST.get('transaction_type')
        try:
            user_account = request.user.account
            
            # --- NEW: Timezone-aware connection check before placing a trade ---
            is_connected = False
            if user_account.access_token and user_account.access_token_generated_at:
                ist = pytz.timezone('Asia/Kolkata')
                today_in_india = datetime.now(ist).date()
                token_date_in_india = user_account.access_token_generated_at.astimezone(ist).date()
                if token_date_in_india == today_in_india:
                    is_connected = True

            if not is_connected:
                messages.error(request, "Your broker connection has expired. Please refresh your token.")
                return redirect('dashboard')

            broker = get_broker_client(user_account)
            ltp_data = broker.get_ltp(instrument=f"NSE:{symbol}")
            ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
            if ltp == 0: raise Exception("LTP is 0")

            quantity = math.floor(user_account.trade_capital / ltp)
            if quantity == 0: raise Exception("Insufficient capital for 1 share")

            order_id = broker.place_order(
                variety='REGULAR', exchange='NSE',
                tradingsymbol=symbol, transaction_type=transaction_type,
                quantity=quantity, product='MIS',
                order_type='MARKET',
            )
            
            Trade.objects.create(
                account=user_account, symbol=symbol, transaction_type=transaction_type,
                trade_type='CASH', quantity=quantity, entry_order_id=order_id,
                status='PENDING', trade_group_id=uuid.uuid4().hex
            )
            messages.success(request, f"Order for {symbol} placed successfully.")
            order_logger.info(f"PLACED [CASH ENTRY] - User: {request.user.username}, Symbol: {symbol}, Order ID: {order_id}")
        
        except Exception as e:
            messages.error(request, f"Failed to place trade for {symbol}: {e}")
            order_logger.error(f"FAILED [CASH ENTRY] - User: {request.user.username}, Symbol: {symbol}, Reason: {e}")

    return redirect('dashboard')


# @login_required
# def place_order_option(request):
#     if not is_market_open():
#         return HttpResponse("Market is closed. Cannot place intraday orders.", status=400)

#     if request.method == 'POST':
#         symbol = request.POST.get('symbol')
#         option_type = request.POST.get('option_type')

#         accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False)
#         if not accounts_to_trade:
#             return HttpResponse("No connected accounts to trade with.", status=400)

#         trade_group_id = uuid.uuid4().hex

#         primary_account = accounts_to_trade.first()
#         kite = get_kite(primary_account)
#         if not kite:
#             return HttpResponse("Primary account is not connected.", status=400)

#         try:
#             instruments = kite.instruments("NFO")
#             if not any(inst['name'] == symbol for inst in instruments):
#                 messages.error(request, f"{symbol} is not tradable in the F&O segment.")
#                 return redirect('dashboard')

#             ltp_data = kite.ltp(f"NSE:{symbol}")
#             ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
#             step = get_strike_step(ltp)

#             percentage = primary_account.option_strike_percentage / 100.0

#             if option_type == 'CE':
#                 target_price = ltp * (1 + percentage)
#             else:
#                 target_price = ltp * (1 - percentage)

#             strike_price = round(target_price / step) * step

#             potential_options = [
#                 inst for inst in instruments
#                 if
#                 inst['name'] == symbol and inst['strike'] == strike_price and inst['instrument_type'] == option_type and
#                 inst['expiry'] > datetime.now().date()
#             ]
#             if not potential_options: raise Exception(f"No options found for {symbol} at strike {strike_price}")

#             potential_options.sort(key=lambda x: x['expiry'])
#             option_instrument = potential_options[0]

#             option_ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
#             option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
#             if option_ltp == 0: raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")

#             limit_price = round_to_tick(option_ltp * 1.05)

#         except Exception as e:
#             order_logger.error(f"FAILED [OPTION LOOKUP] - Symbol: {symbol}, Reason: {e}")
#             messages.error(request, f"Could not find a suitable option for {symbol}. Reason: {e}")
#             return redirect('dashboard')

#         for account in accounts_to_trade:
#             kite = get_kite(account)
#             if not kite: continue

#             try:
#                 lot_size = option_instrument['lot_size']
#                 quantity = account.option_lots * lot_size

#                 order_id = kite.place_order(
#                     variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NFO,
#                     tradingsymbol=option_instrument['tradingsymbol'],
#                     transaction_type=kite.TRANSACTION_TYPE_BUY,
#                     quantity=quantity, product=kite.PRODUCT_MIS,
#                     order_type=kite.ORDER_TYPE_LIMIT, price=limit_price
#                 )

#                 Trade.objects.create(
#                     account=account, symbol=option_instrument['tradingsymbol'],
#                     transaction_type=kite.TRANSACTION_TYPE_BUY,
#                     trade_type='OPTION', quantity=quantity, entry_order_id=order_id,
#                     status='PENDING_ENTRY', trade_group_id=trade_group_id
#                 )
#                 order_logger.info(
#                     f"PLACED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Order ID: {order_id}")
#             except Exception as e:
#                 order_logger.error(
#                     f"FAILED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Reason: {e}")

#     return redirect('dashboard')

@login_required
def place_order_option(request):
    if not is_market_open():
        messages.error(request, "Market is closed.")
        return redirect('dashboard')

    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        option_type = request.POST.get('option_type')
        try:
            user_account = request.user.account
            if not is_broker_connected(user_account):
                messages.error(request, "Your broker connection has expired. Please refresh your token.")
                return redirect('dashboard')

            broker = get_broker_client(user_account)
            instruments = broker.instruments("NFO")
            ltp_data = broker.get_ltp(instrument=f"NSE:{symbol}")
            ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
            step = get_strike_step(ltp)

            percentage = user_account.option_strike_percentage / 100.0
            target_price = ltp * (1 + percentage) if option_type == 'CE' else ltp * (1 - percentage)
            strike_price = round(target_price / step) * step

            potential_options = [
                inst for inst in instruments
                if inst['name'] == symbol and 
                   inst['strike'] == strike_price and 
                   inst['instrument_type'] == option_type and
                   inst['expiry'] > datetime.now().date()
            ]

            if not potential_options:
                raise Exception(f"No suitable {option_type} options found for {symbol} near strike {strike_price}.")

            potential_options.sort(key=lambda x: x['expiry'])
            option_instrument = potential_options[0]
            option_symbol = option_instrument['tradingsymbol']
            quantity = user_account.option_lots * option_instrument['lot_size']
            trade_group_id = uuid.uuid4().hex

            order_id = broker.place_order(
                variety='REGULAR', exchange='NFO',
                tradingsymbol=option_symbol, transaction_type='BUY',
                quantity=quantity, product='MIS',
                order_type='MARKET'
            )

            Trade.objects.create(
                account=user_account, symbol=option_symbol,
                transaction_type='BUY', trade_type='OPTION',
                quantity=quantity, entry_order_id=order_id,
                status='PENDING', trade_group_id=trade_group_id
            )
            messages.success(request, f"Option order for {option_symbol} placed successfully.")
            order_logger.info(f"PLACED [OPTION ENTRY] - User: {request.user.username}, Symbol: {option_symbol}, Order ID: {order_id}")

        except Exception as e:
            messages.error(request, f"Could not find a suitable option for {symbol}. Reason: {e}")
            order_logger.error(f"FAILED [OPTION LOOKUP] - User: {request.user.username}, Symbol: {symbol}, Reason: {e}")
            
    return redirect('dashboard')
@login_required
def square_off_trade(request, trade_group_id):
    user_account = request.user.account
    if not is_broker_connected(user_account):
        messages.error(request, "Your broker connection has expired. Please refresh your token.")
        return redirect('dashboard')
        
    trades_to_close = Trade.objects.filter(trade_group_id=trade_group_id, account=user_account, status='OPEN')
    if not trades_to_close:
        return redirect('dashboard')

    broker = get_broker_client(user_account)
    if not broker:
        messages.error(request, "Your trading account is not connected.")
        return redirect('dashboard')

    symbol_to_report = trades_to_close.first().symbol

    for trade in trades_to_close:
        try:
            exit_transaction_type = 'SELL' if trade.transaction_type == 'BUY' else 'BUY'
            exchange = 'NFO' if trade.trade_type == 'OPTION' else 'NSE'
            
            order_id = broker.place_order(
                variety='REGULAR', 
                exchange=exchange,
                tradingsymbol=trade.symbol, 
                transaction_type=exit_transaction_type,
                quantity=trade.quantity, 
                product='MIS',
                order_type='MARKET'
            )

            trade.status = 'PENDING_EXIT'
            trade.exit_order_id = order_id
            trade.save()
            order_logger.info(f"PLACED [SQUARE OFF] - User: {request.user.username}, Symbol: {trade.symbol}, Exit Order ID: {order_id}")
        except Exception as e:
            order_logger.error(f"FAILED [SQUARE OFF] - User: {request.user.username}, Symbol: {trade.symbol}, Reason: {e}")
            messages.error(request, f"Failed to square off {trade.symbol}: {e}")

    messages.success(request, f"Square off order(s) for {symbol_to_report} have been placed.")
    return redirect('dashboard')

@login_required
def send_telegram_view(request):
    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        trade_type = request.POST.get('trade_type')
        option_type = request.POST.get('option_type', '')
        transaction_type = request.POST.get('transaction_type', 'BUY')

        account = Account.objects.filter(user=request.user).first()
        if not account:
            messages.error(request, "No trading account found.")
            return redirect('dashboard')

        if not account.telegram_bot_token or not account.telegram_chat_id:
            if not (request.user.is_superuser and settings.TELEGRAM_BOT_TOKEN):
                messages.error(request, "Your Telegram settings are not configured.")
                return redirect('dashboard')

        kite = get_kite(account)
        if not kite:
            messages.error(request, "Your account is not connected to the broker.")
            return redirect('dashboard')

        try:
            if trade_type == 'CASH':
                ltp_data = kite.ltp(f"NSE:{symbol}")
                ltp = ltp_data[f"NSE:{symbol}"]["last_price"]

                if transaction_type == 'BUY':
                    target_price = ltp * (1 + (account.cash_target_percentage / 100.0))
                    sl_price = ltp * (1 - (account.cash_sl_percentage / 100.0))
                    action_text = "BUY"
                    target_pct_text = f"+{account.cash_target_percentage}%"
                    sl_pct_text = f"-{account.cash_sl_percentage}%"
                else:  # SELL
                    target_price = ltp * (1 - (account.cash_target_percentage / 100.0))
                    sl_price = ltp * (1 + (account.cash_sl_percentage / 100.0))
                    action_text = "SELL"
                    target_pct_text = f"-{account.cash_target_percentage}%"
                    sl_pct_text = f"+{account.cash_sl_percentage}%"

                message = (
                    f"🔔 <b>CASH TRADE IDEA</b>\n"
                    f"<b>Symbol:</b> {symbol}\n"
                    f"<b>Action:</b> {action_text}\n"
                    f"<b>Current Price:</b> ₹{ltp:.2f}\n"
                    f"<b>Target:</b> ₹{target_price:.2f} ({target_pct_text})\n"
                    f"<b>Stop Loss:</b> ₹{sl_price:.2f} ({sl_pct_text})"
                )
            else:  # Option trade
                ltp_data = kite.ltp(f"NSE:{symbol}")
                ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
                step = get_strike_step(ltp)

                percentage = account.option_strike_percentage / 100.0
                strike_price = round((ltp * (1 + percentage if option_type == 'CE' else 1 - percentage)) / step) * step

                instruments = kite.instruments("NFO")
                potential_options = [
                    inst for inst in instruments
                    if inst['name'] == symbol and inst['strike'] == strike_price and inst[
                        'instrument_type'] == option_type and inst['expiry'] > datetime.now().date()
                ]
                if not potential_options: raise Exception(f"No options found for {symbol} at strike {strike_price}")

                potential_options.sort(key=lambda x: x['expiry'])
                option_instrument = potential_options[0]

                option_ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
                option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
                if option_ltp == 0: raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")

                target_price = option_ltp * (1 + (account.option_target_percentage / 100.0))
                sl_price = option_ltp * (1 - (account.option_sl_percentage / 100.0))
                expiry_display = option_instrument['expiry'].strftime('%d-%b-%Y')

                message = (
                    f"🔔 <b>OPTION TRADE IDEA</b>\n"
                    f"<b>Symbol:</b> {option_instrument['tradingsymbol']}\n"
                    f"<b>Action:</b> BUY\n"
                    f"<b>Strike:</b> {strike_price} {option_type}\n"
                    f"<b>Expiry:</b> {expiry_display}\n"
                    f"<b>Current Price:</b> ₹{option_ltp:.2f}\n"
                    f"<b>Target:</b> ₹{target_price:.2f} ({account.option_target_percentage}%)\n"
                    f"<b>Stop Loss:</b> ₹{sl_price:.2f} (-{account.option_sl_percentage}%)"
                )

            send_telegram_message(message, bot_token=account.telegram_bot_token, chat_id=account.telegram_chat_id)
            messages.success(request, "Alert sent to your Telegram channel!")

        except Exception as e:
            messages.error(request, f"Alert generation failed: {e}")

    return redirect('dashboard')




@login_required
@user_passes_test(is_superuser)
def start_simulation_view(request):
    simulation.start_simulation(request.user)
    return redirect('dashboard')


@login_required
@user_passes_test(is_superuser)
def stop_simulation_view(request):
    simulation.stop_simulation()
    return redirect('dashboard')


@login_required
@user_passes_test(is_superuser)
def export_simulation_csv(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="simulation_trades.csv"'

    writer = csv.writer(response)
    writer.writerow(
        ['Symbol', 'Option Type', 'Entry Price', 'Exit Price', 'Entry Time', 'Exit Time', 'P&L', 'Exit Reason'])

    trades = SimulationTrade.objects.filter(user=request.user).order_by('-entry_time')
    for trade in trades:
        writer.writerow([
            trade.symbol,
            trade.option_type,
            trade.entry_price,
            trade.exit_price,
            trade.entry_time.strftime('%Y-%m-%d %H:%M:%S'),
            trade.exit_time.strftime('%Y-%m-%d %H:%M:%S') if trade.exit_time else '',
            trade.pnl,
            trade.exit_reason
        ])

    return response


@login_required
def reconcile_exit_orders(request):
    user_account = request.user.account
    if not is_broker_connected(user_account):
        messages.error(request, "Your broker connection has expired. Please refresh your token.")
        return redirect('dashboard')
        
    broker = get_broker_client(user_account)
    if not broker:
        messages.error(request, "Your trading account is not connected.")
        return redirect('dashboard')

    pending_trades = Trade.objects.filter(account=user_account, status='PENDING_EXIT')
    for trade in pending_trades:
        try:
            order_history = broker.order_history(trade.exit_order_id)
            if not order_history: continue

            last_order = order_history[-1]
            if last_order['status'] == 'COMPLETE':
                trade.status = 'CLOSED'
                trade.exit_price = last_order['average_price']
                trade.save()
                order_logger.info(f"RECONCILED [EXIT] - User: {request.user.username}, Symbol: {trade.symbol}")
            elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                trade.status = 'OPEN' # Revert to open if exit fails
                trade.exit_order_id = None
                trade.save()
                order_logger.warning(f"RECONCILED [EXIT FAILED] - User: {request.user.username}, Symbol: {trade.symbol}, Reason: {last_order.get('status_message')}")
        except Exception as e:
            order_logger.error(f"RECONCILE ERROR [EXIT] for {trade.symbol}: {e}")

    messages.success(request, "Exit reconciliation complete.")
    return redirect('dashboard')


@login_required
def reconcile_entry_orders(request):
    user_account = request.user.account
    if not is_broker_connected(user_account):
        messages.error(request, "Your broker connection has expired. Please refresh your token.")
        return redirect('dashboard')
        
    broker = get_broker_client(user_account)
    if not broker:
        messages.error(request, "Your trading account is not connected.")
        return redirect('dashboard')

    pending_trades = Trade.objects.filter(account=user_account, status='PENDING_ENTRY')
    for trade in pending_trades:
        try:
            order_history = broker.order_history(trade.entry_order_id)
            if not order_history: continue
            
            last_order = order_history[-1]
            if last_order['status'] == 'COMPLETE':
                trade.status = 'OPEN'
                trade.entry_price = last_order['average_price']
                trade.save()
                order_logger.info(f"RECONCILED [ENTRY] - User: {request.user.username}, Symbol: {trade.symbol}")
            elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                trade.status = 'FAILED'
                trade.save()
                order_logger.warning(f"RECONCILED [ENTRY FAILED] - User: {request.user.username}, Symbol: {trade.symbol}, Reason: {last_order.get('status_message')}")
        except Exception as e:
            order_logger.error(f"RECONCILE ERROR [ENTRY] for {trade.symbol}: {e}")
            
    messages.success(request, "Entry reconciliation complete.")
    return redirect('dashboard')


@login_required
def volatility_dashboard(request):
    context = {}
    try:
         # --- FIX: Fetch the superuser's single account directly ---
        superuser = User.objects.get(is_superuser=True)
        superuser_account = superuser.account
        if not superuser_account or not superuser_account.access_token:
            messages.error(request, "Superuser master account is not connected. Cannot fetch live index data.")
            return render(request, 'trading/volatility_dashboard.html', context)

        kite = get_kite(superuser_account)
        
        nfo_instruments = kite.instruments("NFO")
        quotes = kite.quote(["NSE:NIFTY 50", "NSE:NIFTY BANK", "NSE:INDIA VIX"])

        nifty_spot = quotes["NSE:NIFTY 50"]['last_price']
        banknifty_spot = quotes["NSE:NIFTY BANK"]['last_price']
        india_vix = quotes["NSE:INDIA VIX"]['last_price']

        # Use custom VIX from slider if provided, otherwise use adjusted live VIX
        custom_vix = request.GET.get('custom_vix')
        if custom_vix:
            adjusted_vix = float(custom_vix)
        else:
            adjusted_vix = max(india_vix, 16.0)

        daily_volatility_pct = adjusted_vix / math.sqrt(252)
        weekly_volatility_pct = adjusted_vix / math.sqrt(52)
        monthly_volatility_pct = adjusted_vix / math.sqrt(12)
        
        # --- Nifty calculations ---
        nifty_weekly_expiry = min(inst['expiry'] for inst in nfo_instruments if inst['name'] == 'NIFTY' and inst['expiry'] >= date.today())
        nifty_weekly_move = (nifty_spot * (weekly_volatility_pct / 100))
        
        nifty_sd1_upper = nifty_spot + nifty_weekly_move
        nifty_sd1_lower = nifty_spot - nifty_weekly_move
        nifty_sd2_upper = nifty_spot + (2 * nifty_weekly_move)
        nifty_sd2_lower = nifty_spot - (2 * nifty_weekly_move)
        nifty_sd3_upper = nifty_spot + (3 * nifty_weekly_move)
        nifty_sd3_lower = nifty_spot - (3 * nifty_weekly_move)

        nifty_call_strike_1sd = math.ceil(nifty_sd1_upper / 50) * 50
        nifty_put_strike_1sd = math.floor(nifty_sd1_lower / 50) * 50
        nifty_call_strike_2sd = math.ceil(nifty_sd2_upper / 50) * 50
        nifty_put_strike_2sd = math.floor(nifty_sd2_lower / 50) * 50

        nifty_instruments_to_fetch = [
            next((inst for inst in nfo_instruments if inst['name'] == 'NIFTY' and inst['strike'] == s and inst['instrument_type'] == t and inst['expiry'] == nifty_weekly_expiry), None)
            for s, t in [(nifty_call_strike_1sd, 'CE'), (nifty_put_strike_1sd, 'PE'), (nifty_call_strike_2sd, 'CE'), (nifty_put_strike_2sd, 'PE')]
        ]
        
        nifty_premiums = kite.ltp([f"NFO:{inst['tradingsymbol']}" for inst in nifty_instruments_to_fetch if inst])

        nifty_data = {
            'spot': nifty_spot, 'daily_vol': daily_volatility_pct,
            'weekly_vol': weekly_volatility_pct, 'monthly_vol': monthly_volatility_pct,
            'sd1_upper': nifty_sd1_upper, 'sd1_lower': nifty_sd1_lower,
            'sd2_upper': nifty_sd2_upper, 'sd2_lower': nifty_sd2_lower,
            'sd3_upper': nifty_sd3_upper, 'sd3_lower': nifty_sd3_lower,
            'sd1_call_strike': nifty_call_strike_1sd, 'sd1_put_strike': nifty_put_strike_1sd,
            'sd2_call_strike': nifty_call_strike_2sd, 'sd2_put_strike': nifty_put_strike_2sd,
            'sd1_call_ltp': nifty_premiums.get(f"NFO:{nifty_instruments_to_fetch[0]['tradingsymbol']}", {}).get('last_price', 0) if nifty_instruments_to_fetch[0] else 0,
            'sd1_put_ltp': nifty_premiums.get(f"NFO:{nifty_instruments_to_fetch[1]['tradingsymbol']}", {}).get('last_price', 0) if nifty_instruments_to_fetch[1] else 0,
            'sd2_call_ltp': nifty_premiums.get(f"NFO:{nifty_instruments_to_fetch[2]['tradingsymbol']}", {}).get('last_price', 0) if nifty_instruments_to_fetch[2] else 0,
            'sd2_put_ltp': nifty_premiums.get(f"NFO:{nifty_instruments_to_fetch[3]['tradingsymbol']}", {}).get('last_price', 0) if nifty_instruments_to_fetch[3] else 0,
        }

        # --- Bank Nifty calculations ---
        banknifty_monthly_expiry = get_last_thursday_of_month(datetime.now().year, datetime.now().month)
        banknifty_monthly_move = (banknifty_spot * (monthly_volatility_pct / 100))
        banknifty_sd1_upper = banknifty_spot + banknifty_monthly_move
        banknifty_sd1_lower = banknifty_spot - banknifty_monthly_move
        banknifty_sd2_upper = banknifty_spot + (2 * banknifty_monthly_move)
        banknifty_sd2_lower = banknifty_spot - (2 * banknifty_monthly_move)
        banknifty_sd3_upper = banknifty_spot + (3 * banknifty_monthly_move)
        banknifty_sd3_lower = banknifty_spot - (3 * banknifty_monthly_move)
        
        banknifty_call_strike_1sd = math.ceil(banknifty_sd1_upper / 100) * 100
        banknifty_put_strike_1sd = math.floor(banknifty_sd1_lower / 100) * 100
        banknifty_call_strike_2sd = math.ceil(banknifty_sd2_upper / 100) * 100
        banknifty_put_strike_2sd = math.floor(banknifty_sd2_lower / 100) * 100
        
        banknifty_instruments_to_fetch = [
            next((inst for inst in nfo_instruments if inst['name'] == 'BANKNIFTY' and inst['strike'] == s and inst['instrument_type'] == t and inst['expiry'] == banknifty_monthly_expiry), None)
            for s, t in [(banknifty_call_strike_1sd, 'CE'), (banknifty_put_strike_1sd, 'PE'), (banknifty_call_strike_2sd, 'CE'), (banknifty_put_strike_2sd, 'PE')]
        ]
        
        banknifty_premiums = {}
        if any(banknifty_instruments_to_fetch):
            banknifty_premiums = kite.ltp([f"NFO:{inst['tradingsymbol']}" for inst in banknifty_instruments_to_fetch if inst])

        banknifty_data = {
            'spot': banknifty_spot, 'daily_vol': daily_volatility_pct,
            'weekly_vol': weekly_volatility_pct, 'monthly_vol': monthly_volatility_pct,
            'sd1_upper': banknifty_sd1_upper, 'sd1_lower': banknifty_sd1_lower,
            'sd2_upper': banknifty_sd2_upper, 'sd2_lower': banknifty_sd2_lower,
            'sd3_upper': banknifty_sd3_upper, 'sd3_lower': banknifty_sd3_lower,
            'sd1_call_strike': banknifty_call_strike_1sd, 'sd1_put_strike': banknifty_put_strike_1sd,
            'sd2_call_strike': banknifty_call_strike_2sd, 'sd2_put_strike': banknifty_put_strike_2sd,
            'sd1_call_ltp': banknifty_premiums.get(f"NFO:{banknifty_instruments_to_fetch[0]['tradingsymbol']}", {}).get('last_price', 0) if banknifty_instruments_to_fetch[0] else 0,
            'sd1_put_ltp': banknifty_premiums.get(f"NFO:{banknifty_instruments_to_fetch[1]['tradingsymbol']}", {}).get('last_price', 0) if banknifty_instruments_to_fetch[1] else 0,
            'sd2_call_ltp': banknifty_premiums.get(f"NFO:{banknifty_instruments_to_fetch[2]['tradingsymbol']}", {}).get('last_price', 0) if banknifty_instruments_to_fetch[2] else 0,
            'sd2_put_ltp': banknifty_premiums.get(f"NFO:{banknifty_instruments_to_fetch[3]['tradingsymbol']}", {}).get('last_price', 0) if banknifty_instruments_to_fetch[3] else 0,
        }

        context = {
            'nifty': nifty_data,
            'banknifty': banknifty_data,
            'india_vix': india_vix,
            'adjusted_vix': adjusted_vix,
            'custom_vix': custom_vix or adjusted_vix
        }
        # Device Detection Logic
        user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
        is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
        
        template_name = 'trading/volatility_dashboard_mobile.html' if is_mobile else 'trading/volatility_dashboard.html'
        
        return render(request, template_name, context)
    except Exception as e:
        messages.error(request, f"Could not fetch volatility data: {e}")
        logger.error(f"Volatility Dashboard Error: {e}", exc_info=True)
        return render(request, 'trading/volatility_dashboard.html', context)

@login_required
def academy_view(request):
    """Renders the academy page."""
    return render(request, 'trading/academy.html')
def user_guide_view(request):
    """Renders the user guide documentation page."""
    return render(request, 'trading/documentation/user_guide.html')

def api_setup_guide_view(request):
    """Renders the API setup guide documentation page."""
    return render(request, 'trading/documentation/api_setup_guide.html')
    
@login_required
def backtester_view(request):
    """
    Renders the main "Analysis Hub" page.
    """
    if 'backtest_job_id' in request.session:
        # Clear any old job IDs to ensure a clean state
        del request.session['backtest_job_id']
        
    return render(request, 'trading/backtester.html')
@login_required
def stop_backtest_job(request, job_id):
    """
    Sets a flag in Redis to signal that a backtest job should be stopped.
    """
    if request.method == 'POST':
        try:
            redis_client.set(f"backtest_job:{job_id}:stop_flag", "1", ex=3600)
            return JsonResponse({'status': 'ok', 'message': 'Stop signal sent.'})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)})
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})


# --- FIX: This is the corrected function ---
@login_required
def get_live_scanner_data(request):
    """
    API endpoint for the Nifty 50 leaderboard. It serves live data
    directly from the key populated by the websocket.
    """
    data = {'gainers': [], 'losers': [], 'market_status': 'closed'}
    try:
        if redis_client:
            data['market_status'] = 'open' if is_market_open() else 'closed'
            
            # Read from the single, correct key populated by websocket.py
            scanner_data_raw = redis_client.get('live_scanner_results')
            
            if scanner_data_raw:
                # The data is already in the correct format { 'gainers': [...], 'losers': [...] }
                scanner_data = json.loads(scanner_data_raw)
                data['gainers'] = scanner_data.get('gainers', [])
                data['losers'] = scanner_data.get('losers', [])

    except Exception as e:
        logger.error(f"API Error fetching live scanner data from Redis: {e}")

    return JsonResponse(data)

@login_required
def get_live_nifty50_data(request):
    """
    API endpoint for the Nifty 50 live leaderboard. It serves data
    populated by the run_live_nifty50_scan function.
    """
    data = {'gainers': [], 'losers': [], 'market_status': 'closed'}
    try:
        if redis_client:
            from .utils import is_market_open
            data['market_status'] = 'open' if is_market_open() else 'closed'
            
            gainers_raw = redis_client.get('nifty50_live_gainers')
            losers_raw = redis_client.get('nifty50_live_losers')
            
            data['gainers'] = json.loads(gainers_raw) if gainers_raw else []
            data['losers'] = json.loads(losers_raw) if losers_raw else []

    except Exception as e:
        logger.error(f"API Error fetching live Nifty 50 data from Redis: {e}")

    return JsonResponse(data)
@login_required
def get_nifty500_performance_data(request):
    """
    API endpoint to fetch the pre-calculated Nifty 500 performance results.
    """
    duration = request.GET.get('duration', '30')
    data = {'top_gainers': [], 'top_losers': []}
    try:
        if redis_client:
            # This key should be populated by a periodic background job
            gainers_key = f'nifty500_perf:{duration}d:gainers'
            losers_key = f'nifty500_perf:{duration}d:losers'
            
            gainers_raw = redis_client.get(gainers_key)
            losers_raw = redis_client.get(losers_key)
            
            data['top_gainers'] = json.loads(gainers_raw) if gainers_raw else []
            data['top_losers'] = json.loads(losers_raw) if losers_raw else []
    except Exception as e:
        logger.error(f"API Error fetching Nifty 500 performance data from Redis: {e}")

    return JsonResponse(data)
@login_required
def run_5ema_backtest_view(request):
    """
    Submits a new job to the Redis queue for the 5 EMA Crossover Backtester
    and returns the job ID to the frontend.
    """
    if request.method == 'POST':
        job_id = uuid.uuid4().hex
        job_data = {
            'type': '5ema_backtest',
            'job_id': job_id,
            'user_id': request.user.id
        }
        
        try:
            redis_client.lpush('backtest_jobs', json.dumps(job_data))
            request.session['backtest_job_id'] = job_id
            return JsonResponse({'status': 'ok', 'job_id': job_id})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)})
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})


@login_required
def check_backtest_status(request, job_id):
    """API endpoint for the JavaScript to poll for the status of a backtest job."""
    status_data = {'status': 'not_found', 'progress': 0}
    try:
        if redis_client:
            status_raw = redis_client.get(f"backtest_job:{job_id}:status")
            if status_raw:
                status_data = json.loads(status_raw)
    except Exception as e:
        logger.error(f"API Error checking backtest status: {e}")
        status_data['status'] = f"Error: {e}"

    return JsonResponse(status_data)

@login_required
def download_backtest_result(request, job_id):
    """Serves the generated CSV file for a completed backtest job."""
    try:
        if redis_client:
            result_raw = redis_client.get(f"backtest_job:{job_id}:result")
            if result_raw:
                response = HttpResponse(result_raw, content_type='text/csv')
                response['Content-Disposition'] = f'attachment; filename="nifty50_intraday_backtest_{job_id[:8]}.csv"'
                return response
    except Exception as e:
        messages.error(request, f"Could not retrieve download: {e}")
    
    return redirect('backtester')
def custom_solutions_view(request):
    """Renders the custom algo solutions page with a blank inquiry form."""
    form = CustomAlgoInquiryForm()
    return render(request, 'trading/custom_algotrading_service_page.html', {'form': form})

def submit_inquiry_view(request):
    """Handles the submission of the custom algo inquiry form."""
    if request.method == 'POST':
        form = CustomAlgoInquiryForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Thank you for your inquiry! We will get back to you shortly.")
            return redirect('custom_solutions')
        else:
            # If the form is invalid, re-render the page with the errors
            messages.error(request, "There was an error with your submission. Please check the form and try again.")
            return render(request, 'trading/custom_algotrading_service_page.html', {'form': form})
    
    # Redirect GET requests back to the main page
    return redirect('custom_solutions')
@login_required
def place_basket_order(request):
    # 1. Check if the market is open before proceeding
    if not is_market_open():
        messages.error(request, "Market is closed. Basket orders can only be placed during market hours.")
        return redirect('volatility_dashboard')

    if request.method == 'POST':
        instrument_name = request.POST.get('instrument_name')
        lots = int(request.POST.get('lots', 1))
        call_strike = float(request.POST.get('call_strike'))
        put_strike = float(request.POST.get('put_strike'))

        primary_account = Account.objects.filter(user=request.user, is_master=True).first()
        if not primary_account or not primary_account.access_token:
            messages.error(request, "Your primary account is not connected.")
            return redirect('volatility_dashboard')

        kite = get_kite(primary_account)
        trade_group_id = uuid.uuid4().hex
        order_logger.info(f"BASKET ORDER: Initiating for {instrument_name} with group ID {trade_group_id}")

        try:
            instruments = kite.instruments("NFO")
            today = date.today()

            # 2. Use correct expiry logic for each index
            if instrument_name == 'NIFTY':
                expiry = min(inst['expiry'] for inst in instruments if inst['name'] == 'NIFTY' and inst['expiry'] >= today)
            elif instrument_name == 'BANKNIFTY':
                expiry = get_last_thursday_of_month(today.year, today.month)
            else:
                raise Exception(f"Unsupported instrument for basket order: {instrument_name}")
            
            order_logger.info(f"BASKET ORDER: Determined expiry for {instrument_name} as {expiry}")

            call_instrument = next((inst for inst in instruments if inst['name'] == instrument_name and inst['strike'] == call_strike and inst['instrument_type'] == 'CE' and inst['expiry'] == expiry), None)
            put_instrument = next((inst for inst in instruments if inst['name'] == instrument_name and inst['strike'] == put_strike and inst['instrument_type'] == 'PE' and inst['expiry'] == expiry), None)
            
            if not call_instrument or not put_instrument:
                raise Exception("Could not find one or both instruments for the basket.")

            # 3. Place Call Order as NRML
            call_order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR, 
                exchange=kite.EXCHANGE_NFO,
                tradingsymbol=call_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL,
                quantity=lots * call_instrument['lot_size'], 
                product=kite.PRODUCT_NRML, # Use NRML for overnight positions
                order_type=kite.ORDER_TYPE_MARKET
            )
            order_logger.info(f"BASKET ORDER: Placed SELL order for {call_instrument['tradingsymbol']}, Order ID: {call_order_id}")
            Trade.objects.create(
                account=primary_account, 
                symbol=call_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL, 
                trade_type='OPTION',
                quantity=lots * call_instrument['lot_size'], 
                status='PENDING_ENTRY',
                entry_order_id=call_order_id, 
                trade_group_id=trade_group_id
            )

            # 4. Place Put Order as NRML
            put_order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR, 
                exchange=kite.EXCHANGE_NFO,
                tradingsymbol=put_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL,
                quantity=lots * put_instrument['lot_size'], 
                product=kite.PRODUCT_NRML, # Use NRML for overnight positions
                order_type=kite.ORDER_TYPE_MARKET
            )
            order_logger.info(f"BASKET ORDER: Placed SELL order for {put_instrument['tradingsymbol']}, Order ID: {put_order_id}")
            Trade.objects.create(
                account=primary_account, 
                symbol=put_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL, 
                trade_type='OPTION',
                quantity=lots * put_instrument['lot_size'], 
                status='PENDING_ENTRY',
                entry_order_id=put_order_id, 
                trade_group_id=trade_group_id
            )

            messages.success(request, f"Basket order for {instrument_name} placed successfully!")
        except Exception as e:
            messages.error(request, f"Error placing basket order: {e}")
            order_logger.error(f"BASKET ORDER FAILED: {e}", exc_info=True)
            return redirect('volatility_dashboard')

    return redirect('dashboard')
