# import json
# import redis
# import ssl
# import logging
# import math
# import time
# import calendar
# from datetime import datetime, timedelta, date, time as dt_time
# import pytz
# import uuid
# import csv
# import os
# from io import StringIO
# from django.conf import settings
# from django.shortcuts import render, redirect, get_object_or_404
# from django.contrib.auth.forms import AuthenticationForm
# from django.contrib.auth import login, logout, authenticate
# from django.contrib.auth.decorators import login_required, user_passes_test
# from django.contrib.auth.models import User
# from django.http import HttpResponse, JsonResponse, HttpResponseBadRequest
# from django.core.files.storage import FileSystemStorage
# from django.contrib import messages
# from django.core.management import call_command
# from django.contrib.staticfiles.storage import staticfiles_storage
# from django.utils import timezone
# from kiteconnect import KiteConnect
# from django_otp.plugins.otp_totp.models import TOTPDevice
# from django_otp import verify_token, login as otp_login
# from django.views.decorators.csrf import csrf_exempt
# from django.urls import reverse
# from django.contrib.auth.forms import SetPasswordForm
# from django.contrib.messages import get_messages
# from django_ratelimit.decorators import ratelimit
# from django.db import transaction, OperationalError
# from django.db.models import Max
# from django.views.decorators.http import require_POST
# from .models import User, UserBatch, BTSTTrade, Account, BTSTWatchlist
# from django.views.decorators.http import require_POST, require_http_methods
# from .forms import BTSTSettingsForm
# from django.core.exceptions import ObjectDoesNotExist
# from django.shortcuts import render, get_object_or_404, redirect
# IST = pytz.timezone('Asia/Kolkata')           # <--- add if IST used in this module

# from .models import (
#     Account, User, Trade, SimulationTrade, LicenseKey, AlgoTrade, ClassRecording,
#     LiveTrackedTrade, UserBatch, BTSTTrade, CandleStick, UserProfile, ChartinkStrategy,BTSTLog,BTSTWatchlist,Course, CashBreakoutTrade
# )
# from .utils import (
#     is_market_open, get_kite, get_strike_step, send_telegram_message,
#     round_to_tick, get_last_thursday_of_month, implied_volatility,
#     get_redis_connection, get_option_ltp
# )
# from .forms import (
#     AccountForm, TradingSettingsForm, LicenseKeyForm, AlgoTradingSettingsForm,
#     CustomSignupForm, CustomAuthenticationForm, ForgotPasswordStep1Form,
#     ForgotPasswordSecretAnswerForm, ForgotPasswordSetPasswordForm,
#     CustomSetPasswordForm, OptionsTradingSettingsForm, RetestBreakoutSettingsForm,
#     BTSTSettingsForm, ChartinkStrategyForm, CustomAlgoInquiryForm ,BreakoutCashSettingsForm,CashBreakoutTradeCSLForm
# )
# from . import simulation
# import base64
# from io import BytesIO
# import qrcode
# from django.contrib.auth.models import User
# from django_otp.plugins.otp_totp.models import TOTPDevice
# from django.views.decorators.http import require_http_methods
# from django.http import JsonResponse, HttpResponse
# from .websockets import get_instrument_map_from_cache


# logger = logging.getLogger(__name__)
# order_logger = logging.getLogger('trading.views')
# redis_client = get_redis_connection()

# def is_superuser_only(user):
#     return user.is_superuser

# def home(request):
#     if request.user.is_authenticated:
#         return redirect('dashboard')
#     return render(request, 'trading/landing_page.html')

# def lockout_view(request):
#     """
#     Custom view called by @ratelimit when the limit is exceeded.
#     Renders the lockout page with a proper 429 (Too Many Requests) status code.
#     """
#     # FIX: Correct the template path to include the 'trading/' app directory prefix.
#     return render(request, 'registration/lockout.html', status=429)
    
# @ratelimit(key='ip', rate='5/m', block=lockout_view)
# def login_view(request):
#     if request.user.is_authenticated:
#         return redirect('dashboard')
#     storage = get_messages(request)
#     for message in storage:
#         pass
#     storage.used = True
#     if request.method == 'POST':
#         form = CustomAuthenticationForm(request, data=request.POST)
#         if form.is_valid():
#             username = form.cleaned_data.get('username')
#             password = form.cleaned_data.get('password')
#             user = authenticate(request, username=username, password=password)
#             if user is not None:
#                 account = Account.objects.filter(user=user).first()
#                 if not user.is_superuser and account and account.is_2fa_enabled:
#                     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
#                     if device:
#                         request.session['pre_2fa_user_id'] = user.id
#                         return redirect('otp_verify')
#                 if user.is_superuser:
#                     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
#                     if device:
#                         request.session['pre_2fa_user_id'] = user.id
#                         return redirect('otp_verify')
#                 login(request, user)
#                 return redirect('dashboard')
#             else:
#                 messages.error(request, "Invalid username or password.")
#     else:
#         form = CustomAuthenticationForm()
#     return render(request, 'registration/login.html', {'form': form})

# def logout_view(request):
#     if request.user.is_authenticated:
#         logger.info(f"User {request.user.username} logged out")
#     if 'admin_access_granted' in request.session:
#         del request.session['admin_access_granted']
#     logout(request)
#     return redirect('login')


# def signup_view(request):
#     if request.user.is_authenticated:
#         return redirect('dashboard')
#     if request.method == 'POST':
#         form = CustomSignupForm(request.POST)
#         if form.is_valid():
#             user = form.save()
#             trial_end_date = timezone.now() + timedelta(days=2)
#             phone_number = form.cleaned_data.get('phone_number')
#             UserProfile.objects.create(user=user, phone_number=phone_number)
#             account = Account.objects.create(
#                 user=user,
#                 account_name=f"{user.username}-account",
#                 is_master=False,
#                 secret_question=form.cleaned_data['secret_question'],
#                 dashboard_expiry=trial_end_date,
#                 algotrading_expiry=trial_end_date,
#                 chartink_algo_expiry=trial_end_date,
#                 full_course_expiry=trial_end_date,
#             )
#             account.set_secret_answer(form.cleaned_data['secret_answer'])
#             account.save()
#             login(request, user, backend='django.contrib.auth.backends.ModelBackend')
#             logger.info(f"New user {user.username} signed up and logged in")
#             return redirect('dashboard')
#         else:
#             form = CustomSignupForm()
#     else:
#         form = CustomSignupForm()
#     return render(request, 'registration/signup.html', {'form': form})

# @login_required
# def setup_2fa_view(request):
#     user = request.user
#     if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
#         messages.error(request, "2FA is already configured for your account.")
#         return redirect('dashboard')
#     storage = get_messages(request)
#     for message in storage:
#         pass
#     storage.used = True
#     device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
#     if not device:
#         device = TOTPDevice.objects.create(user=user, confirmed=False, name=f"{user.username}@algotrader")
#     if request.method == 'POST':
#         token = request.POST.get('otp_token')
#         if device.verify_token(token):
#             device.confirmed = True
#             device.save()
#             if not user.is_superuser:
#                 account = Account.objects.get(user=user)
#                 account.is_2fa_enabled = True
#                 account.save()
#             messages.success(request, "Two-Factor Authentication has been successfully enabled!")
#             request.session['show_2fa_success_popup'] = True
#             request.session.pop('show_2fa_popup', None)
#             return redirect('dashboard')
#         else:
#             messages.error(request, "Invalid OTP token. Please scan the QR code again and enter the new code.")
#     otpauth_url = device.config_url
#     img = qrcode.make(otpauth_url)
#     buffered = BytesIO()
#     img.save(buffered, format="PNG")
#     img_str = base64.b64encode(buffered.getvalue()).decode('utf-8')
#     qr_code_data = f"data:image/png;base64,{img_str}"
#     return render(request, 'registration/2fa_setup.html', {'qr_code': qr_code_data})


# def clear_2fa_success_flag(request):
#     if 'show_2fa_success_popup' in request.session:
#         del request.session['show_2fa_success_popup']
#     return JsonResponse({'status': 'ok'})

# def otp_verify_view(request):
#     user_id = request.session.get('pre_2fa_user_id')
#     if not user_id:
#         return redirect('login')
#     user = User.objects.get(id=user_id)
#     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
#     if not device:
#         messages.error(request, "2FA is not set up correctly for your account.")
#         return redirect('login')
#     if request.method == 'POST':
#         token = request.POST.get('otp_token')
#         if device.verify_token(token):
#             user.backend = 'django.contrib.auth.backends.ModelBackend'
#             login(request, user)
#             otp_login(request, device)
#             del request.session['pre_2fa_user_id']
#             return redirect('dashboard')
#         else:
#             messages.error(request, "Invalid OTP token. Please try again.")
#     return render(request, 'registration/otp_verify.html')

# def admin_login(request):
#     if request.method == 'POST':
#         form = CustomAuthenticationForm(request, data=request.POST)
#         if form.is_valid():
#             user = form.get_user()
#             request.session['admin_login_user_id'] = user.id
#             return redirect('admin_otp_verify')
#         else:
#             messages.error(request, "Invalid superuser credentials.")
#     else:
#         form = CustomAuthenticationForm()
#     return render(request, 'registration/admin_login.html', {'form': form})

# def admin_otp_verify(request):
#     user_id = request.session.get('admin_login_user_id')
#     if not user_id:
#         return redirect('admin_login')
#     user = User.objects.get(id=user_id)
#     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
#     if request.method == 'POST':
#         token = request.POST.get('otp_token')
#         if device and device.verify_token(token):
#             account = Account.objects.filter(user=user, is_master=True).first()
#             if account and account.secret_phrase:
#                 request.session['admin_otp_verified'] = True
#                 return redirect('admin_phrase_verify')
#             else:
#                 user.backend = 'django.contrib.auth.backends.ModelBackend'
#                 login(request, user)
#                 otp_login(request, device)
#                 request.session['admin_access_granted'] = True
#                 request.session['admin_last_activity'] = time.time()
#                 del request.session['admin_login_user_id']
#                 messages.success(request, "Admin access granted.")
#                 return redirect('admin:index')
#         else:
#             messages.error(request, "Invalid OTP token.")
#     return render(request, 'registration/admin_otp_verify.html')

# @ratelimit(key='ip', rate='5/m', block=lockout_view)
# def forgot_password_step1(request):
#     if request.method == 'POST':
#         form = ForgotPasswordStep1Form(request.POST)
#         if form.is_valid():
#             username = form.cleaned_data['username']
#             try:
#                 user = User.objects.get(username=username)
#                 token = uuid.uuid4()
#                 request.session['password_reset_token'] = str(token)
#                 request.session['password_reset_user_id'] = user.id
#                 if user.is_superuser:
#                     request.session['password_reset_user_id'] = user.id
#                     return redirect('superuser_password_reset_step1')
#                 return redirect('password_reset_verify_secret', token=token)
#             except User.DoesNotExist:
#                 form.add_error('username', 'No user found with that email address.')
#     else:
#         form = ForgotPasswordStep1Form()
#     return render(request, 'registration/password_reset_step1.html', {'form': form})

# def password_reset_verify_secret(request, token):
#     session_token = request.session.get('password_reset_token')
#     user_id = request.session.get('password_reset_user_id')
#     if not session_token or str(token) != session_token:
#         messages.error(request, "Invalid or expired password reset link.")
#         return redirect('password_reset')
#     user = get_object_or_404(User, id=user_id)
#     account = get_object_or_404(Account, user=user)
#     if request.method == 'POST':
#         form = ForgotPasswordSecretAnswerForm(user, request.POST)
#         if form.is_valid():
#             device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
#             if device:
#                 return redirect('custom_password_reset_confirm', token=token)
#             else:
#                 return redirect('password_reset_setup_2fa', token=token)
#         else:
#             # The rate limiting on the login page will now handle the lockout.
#             # No need to display error message here explicitly for secret answer failure.
#             pass
#     else:
#         form = ForgotPasswordSecretAnswerForm(user)
#     return render(request, 'registration/password_reset_step2.html', {
#         'form': form,
#         'secret_question': account.get_secret_question_display()
#     })

# def password_reset_setup_2fa(request, token):
#     session_token = request.session.get('password_reset_token')
#     user_id = request.session.get('password_reset_user_id')
#     if not session_token or str(token) != session_token:
#         messages.error(request, "Invalid or expired password reset link.")
#         return redirect('password_reset')
#     user = get_object_or_404(User, id=user_id)
#     device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
#     if not device:
#         device = TOTPDevice.objects.create(user=user, confirmed=False, name=f"{user.username}@algotrader")
#     if request.method == 'POST':
#         token = request.POST.get('otp_token')
#         if device.verify_token(token):
#             device.confirmed = True
#             device.save()
#             account = Account.objects.get(user=user)
#             account.is_2fa_enabled = True
#             account.save()
#             messages.success(request, "Two-Factor Authentication has been enabled. You can now set your new password.")
#             return redirect('custom_password_reset_confirm', user_id=user.id)
#         else:
#             messages.error(request, "Invalid OTP token. Please try again.")
#     otpauth_url = device.config_url
#     img = qrcode.make(otpauth_url)
#     buffered = BytesIO()
#     img.save(buffered, format="PNG")
#     img_str = base64.b64encode(buffered.getvalue()).decode('utf-8')
#     qr_code_data = f"data:image/png;base64,{img_str}"
#     return render(request, 'registration/password_reset_force_setup_2fa.html', {'qr_code': qr_code_data})

# def custom_password_reset_confirm(request, token):
#     storage = get_messages(request)
#     for message in storage:
#         pass
#     storage.used = True
#     session_token = request.session.get('password_reset_token')
#     user_id = request.session.get('password_reset_user_id')
#     if not session_token or str(token) != session_token:
#         messages.error(request, "Invalid or expired password reset link.")
#         return redirect('password_reset')
#     user = get_object_or_404(User, id=user_id)
#     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
#     FormClass = ForgotPasswordSetPasswordForm if device else CustomSetPasswordForm
#     if request.method == 'POST':
#         form = FormClass(user, request.POST)
#         if form.is_valid():
#             form.save()
#             if 'password_reset_token' in request.session:
#                 del request.session['password_reset_token']
#             if 'password_reset_user_id' in request.session:
#                 del request.session['password_reset_user_id']
#             messages.success(request, "Your password has been successfully reset.")
#             return redirect('login')
#     else:
#         form = FormClass(user)
#     context = {
#         'form': form,
#         'user': user,
#         'token': token
#     }
#     return render(request, 'registration/custom_password_reset_confirm.html', context)

# def superuser_password_reset_step1_totp(request):
#     user_id = request.session.get('password_reset_user_id')
#     if not user_id:
#         return redirect('password_reset')
#     user = get_object_or_404(User, id=user_id, is_superuser=True)
#     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
#     if not device:
#         messages.error(request, "No 2FA device found for the superuser account. Password cannot be reset through this method.")
#         return redirect('login')
#     if request.method == 'POST':
#         token = request.POST.get('otp_token')
#         if device.verify_token(token):
#             request.session['password_reset_totp_verified'] = True
#             messages.success(request, "TOTP token verified successfully.")
#             return redirect('superuser_password_reset_step2')
#         else:
#             messages.error(request, "Invalid OTP token. Please try again.")
#     return render(request, 'registration/superuser_password_reset_step1.html')

# def superuser_password_reset_step2_phrase(request):
#     if not request.session.get('password_reset_totp_verified'):
#         return redirect('password_reset')
#     user_id = request.session.get('password_reset_user_id')
#     user = get_object_or_404(User, id=user_id)
#     account = get_object_or_404(Account, user=user)
#     if request.method == 'POST':
#         phrase_words = [request.POST.get(f'word_{i}', '') for i in range(1, 16)]
#         secret_phrase = ' '.join(phrase_words).strip()
#         if account.check_secret_phrase(secret_phrase):
#             request.session['password_reset_phrase_verified'] = True
#             messages.success(request, "Secret phrase verified successfully.")
#             return redirect('superuser_password_reset_step3')
#         else:
#             messages.error(request, "The secret phrase is incorrect.")
#     return render(request, 'registration/superuser_password_reset_step2.html')

# def superuser_password_reset_step3_confirm(request):
#     if not request.session.get('password_reset_phrase_verified'):
#         return redirect('password_reset')
#     user_id = request.session.get('password_reset_user_id')
#     user = get_object_or_404(User, id=user_id)
#     if request.method == 'POST':
#         form = SetPasswordForm(user, request.POST)
#         if form.is_valid():
#             form.save()
#             del request.session['password_reset_user_id']
#             del request.session['password_reset_totp_verified']
#             del request.session['password_reset_phrase_verified']
#             messages.success(request, "Your password has been successfully reset.")
#             return redirect('login')
#     else:
#         form = SetPasswordForm(user)
#     return render(request, 'registration/superuser_password_reset_step3.html', {'form': form})

# def admin_secret_phrase_verify_view(request):
#     user_id = request.session.get('admin_login_user_id')
#     otp_verified = request.session.get('admin_otp_verified')
#     if not user_id or not otp_verified:
#         return redirect('admin_login')
#     user = User.objects.get(id=user_id)
#     account = Account.objects.filter(user=user, is_master=True).first()
#     if request.method == 'POST':
#         phrase_words = [request.POST.get(f'word_{i}', '') for i in range(1, 16)]
#         secret_phrase = ' '.join(phrase_words).strip()
#         if account and account.check_secret_phrase(secret_phrase):
#             user.backend = 'django.contrib.auth.backends.ModelBackend'
#             login(request, user)
#             otp_login(request, TOTPDevice.objects.get(user=user, confirmed=True))
#             request.session['admin_access_granted'] = True
#             request.session['admin_last_activity'] = time.time()
#             del request.session['admin_login_user_id']
#             del request.session['admin_otp_verified']
#             messages.success(request, "Admin access granted.")
#             return redirect('admin:index')
#         else:
#             messages.error(request, "The secret phrase is incorrect.")
#     return render(request, 'registration/admin_phrase_verify.html')

# def password_reset_done(request):
#     return render(request, 'registration/password_reset_done.html')
    
# @login_required
# def dashboard(request):
#     if request.user.is_staff and not request.user.is_superuser and not request.session.get('django_otp_verified'):
#         logger.info(f"Admin {request.user.username} not OTP verified, redirecting")
#         return redirect('login')
    
#     user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
#     is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    
#     accounts = Account.objects.filter(user=request.user).order_by('-is_master')
#     primary_account = accounts.first()
#     if primary_account:
#         primary_account.refresh_from_db()
    
#     account_algo_forms = {account.id: AlgoTradingSettingsForm(instance=account, prefix=f"algo-{account.id}") for account in accounts}
#     account_options_forms = {account.id: OptionsTradingSettingsForm(instance=account, prefix=f"options-{account.id}") for account in accounts}
#     account_retest_forms = {account.id: RetestBreakoutSettingsForm(instance=account, prefix=f"retest-{account.id}") for account in accounts}
#     account_btst_forms = {account.id: BTSTSettingsForm(instance=account, prefix=f"btst-{account.id}") for account in accounts}
#     account_breakout_cash_forms = {account.id: BreakoutCashSettingsForm(instance=account, prefix=f"breakout-{account.id}") for account in accounts}
#     is_on_trial = False
#     has_active_subscription = False
#     if primary_account and not request.user.is_superuser:
#         has_used_key = LicenseKey.objects.filter(used_by=request.user).exists()
#         if not has_used_key and primary_account.is_subscription_active:
#             is_on_trial = True
#         elif has_used_key and primary_account.is_subscription_active:
#             has_active_subscription = True
    
#     show_morning_prompt = False
#     if primary_account:
#         ist = pytz.timezone('Asia/Kolkata')
#         now_ist = datetime.now(ist)
#         prompt_start_time = dt_time(7, 45)
#         prompt_end_time = dt_time(9, 0)
        
#         if now_ist.weekday() < 5 and prompt_start_time <= now_ist.time() <= prompt_end_time and not primary_account.access_token:
#             show_morning_prompt = True

#     should_show_2fa_prompt = False
#     if not request.user.is_superuser and not TOTPDevice.objects.filter(user=request.user, confirmed=True).exists():
#         should_show_2fa_prompt = True

#     show_2fa_success_popup = request.session.pop('show_2fa_success_popup', False)
    
#     context = {
#         'accounts': accounts,
#         'account_algo_forms': account_algo_forms,
#         'account_options_forms': account_options_forms,
#         'account_retest_forms': account_retest_forms,
#         'account_btst_forms': account_btst_forms,
#         'account_breakout_cash_forms': account_breakout_cash_forms,
#         'show_morning_prompt': show_morning_prompt,
#         'primary_account': primary_account,
#         'market_open': is_market_open(),
#         'is_on_trial': is_on_trial,
#         'has_active_subscription': has_active_subscription,
#         'show_2fa_success_popup': show_2fa_success_popup,
#         'should_show_2fa_prompt': should_show_2fa_prompt,
#     }
    
#     if is_mobile:
#         logger.info(f"Mobile device detected for {request.user.username}. Serving mobile dashboard.")
#         return render(request, 'trading/dashboard_mobile.html', context)
#     else:
#         logger.info(f"Desktop device detected for {request.user.username}. Serving desktop dashboard.")
#         return render(request, 'trading/dashboard.html', context)

# @login_required
# def chartink_scanner_view(request, strategy_id=None):
#     instance = None
#     if strategy_id:
#         instance = get_object_or_404(ChartinkStrategy, id=strategy_id, user=request.user)

#     if request.method == 'POST':
#         if not instance:
#             user_strategy_count = ChartinkStrategy.objects.filter(user=request.user).count()
#             if user_strategy_count >= 4:
#                 messages.error(request, "You have reached the maximum of 4 strategies for the basic plan. Please contact 7749995311 for a custom plan.")
#                 return redirect('chartink_scanner')
#         form = ChartinkStrategyForm(request.POST, instance=instance)
#         if form.is_valid():
#             strategy = form.save(commit=False)
#             strategy.user = request.user
#             strategy.save()
#             form.save_m2m()
#             action = "updated" if instance else "created"
#             alert_name = strategy.alert_name or "Not set"
#             time_exit = f"{strategy.time_based_exit_minutes} mins" if strategy.time_based_exit_minutes else "Not set"
#             conditions = strategy.chartink_conditions or "Not set"
#             indices = ", ".join(strategy.selected_indices) if strategy.selected_indices else "None"
#             sector_filter_status = 'On' if strategy.gainer_loser_filter else 'Off'
#             index_exit_status = 'On' if strategy.index_exit_enabled else 'Off'
#             message = (
#                 f"🔔 Chartink Strategy {action.capitalize()} 🔔\n\n"
#                 f"User: {request.user.username}\n"
#                 f"Strategy: {strategy.strategy_name}\n"
#                 f"----------------------------------\n"
#                 f"Direction: {strategy.get_direction_display()}\n"
#                 f"Time: {strategy.start_time.strftime('%H:%M')} - {strategy.end_time.strftime('%H:%M')}\n"
#                 f"Capital/Trade: ₹{strategy.trade_capital}\n"
#                 f"Max Trades/Day: {strategy.total_trades_per_day}\n"
#                 f"----------------------------------\n"
#                 f"Target: {strategy.target_percentage}%\n"
#                 f"Stop Loss: {strategy.stoploss_percentage}%\n"
#                 f"Trailing SL: {strategy.trailing_stoploss_percentage}%\n"
#                 f"----------------------------------\n"
#                 f"Sector Filter: {sector_filter_status}\n"
#                 f"Selected Sectors: {indices}\n"
#                 f"Index-Based Exit: {index_exit_status}\n"
#                 f"Time-Based Exit: {time_exit}\n"
#                 f"----------------------------------\n"
#                 f"Alert Name: {alert_name}\n"
#                 f"Conditions: {conditions}"
#             )
#             send_telegram_message(message)
#             messages.success(request, f"Strategy '{strategy.strategy_name}' has been saved successfully!")
#             return redirect('chartink_scanner')
#         else:
#             messages.error(request, "Please correct the errors below.")
#     else:
#         form = ChartinkStrategyForm(instance=instance)
#     user_strategies = ChartinkStrategy.objects.filter(user=request.user).order_by('-created_at')
#     context = {
#         'form': form,
#         'strategies': user_strategies,
#         'editing_strategy': instance
#     }
#     return render(request, 'trading/chartink_scanner.html', context)


# @login_required
# def delete_chartink_strategy(request, strategy_id):
#     if not request.user.is_superuser:
#         return redirect('chartink_scanner')
#     if request.method == 'POST':
#         strategy = get_object_or_404(ChartinkStrategy, id=strategy_id, user=request.user)
#         strategy_name = strategy.strategy_name
#         strategy.delete()
#         message = (
#             f"🗑️ Chartink Strategy Deleted 🗑️\n\n"
#             f"User: {request.user.username}\n"
#             f"Strategy Name: {strategy_name}"
#         )
#         send_telegram_message(message)
#         messages.success(request, f"Strategy '{strategy_name}' has been deleted.")
#     return redirect('chartink_scanner')


# @login_required
# def toggle_strategy_status(request, strategy_id):
#     if request.method == 'POST':
#         strategy = get_object_or_404(ChartinkStrategy, id=strategy_id, user=request.user)
#         strategy.is_active = not strategy.is_active
#         strategy.save()
#         status = "activated" if strategy.is_active else "paused"
#         message = (
#             f"⏯️ Chartink Strategy Status Changed ⏯️\n\n"
#             f"User: {request.user.username}\n"
#             f"Strategy Name: {strategy.strategy_name}\n"
#             f"New Status: {status.capitalize()}"
#         )
#         send_telegram_message(message)
#         return JsonResponse({'status': 'success', 'is_active': strategy.is_active})
#     return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})


# def privacy_policy_view(request):
#     return render(request, 'trading/privacy_policy.html')

# def terms_and_conditions_view(request):
#     return render(request, 'trading/terms_and_conditions.html')

# def get_dashboard_data(request):
#     data = {
#         'top_gainers': [], 'top_losers': [],
#         'top_sectors': [], 'bottom_sectors': [],
#         'is_ws_running': False,
#         'grouped_trades': {},
#         'simulation_summary': {'total_pnl': 0, 'wins': 0, 'losses': 0},
#         'algotrades': [],
#         'simulation_trades': []
#     }
#     live_ohlc_data = {}
#     fno_symbols = set()
#     if redis_client:
#         try:
#             data['is_ws_running'] = redis_client.get('websocket_status') == b'running'
#             live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#             fno_symbols_raw = redis_client.smembers('fno_tradable_symbols')
#             fno_symbols = {s.decode('utf-8') for s in fno_symbols_raw}
#             top_gainers_raw = redis_client.get('top_gainers')
#             top_losers_raw = redis_client.get('top_losers')
#             top_sectors_raw = redis_client.get('top_sectors')
#             bottom_sectors_raw = redis_client.get('bottom_sectors')
#             top_gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
#             top_losers = json.loads(top_losers_raw) if top_losers_raw else []
#             enriched_gainers = []
#             for stock in top_gainers:
#                 symbol = stock.get('symbol')
#                 if symbol in live_ohlc_data:
#                     stock.update(live_ohlc_data[symbol])
#                     enriched_gainers.append(stock)
#             enriched_losers = []
#             for stock in top_losers:
#                 symbol = stock.get('symbol')
#                 if symbol in live_ohlc_data:
#                     stock.update(live_ohlc_data[symbol])
#                     enriched_losers.append(stock)
#             data['top_gainers'] = enriched_gainers
#             data['top_losers'] = enriched_losers
#             data['top_sectors'] = json.loads(top_sectors_raw) if top_sectors_raw else []
#             data['bottom_sectors'] = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
#         except Exception as e:
#             logger.error(f"API Error fetching Redis data: {e}")
#     if request.user.is_authenticated:
#         open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
#         grouped_trades = {}
#         for trade in open_trades_qs:
#             group_id = trade.trade_group_id
#             if group_id not in grouped_trades:
#                 grouped_trades[group_id] = {'trades': [], 'pnl': 0}
#             ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
#             pnl = 0
#             if ltp and trade.entry_price:
#                 if trade.transaction_type == 'BUY':
#                     pnl = (ltp - trade.entry_price) * trade.quantity
#                 else:
#                     pnl = (trade.entry_price - ltp) * trade.quantity
#             grouped_trades[group_id]['trades'].append({
#                 'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type,
#                 'quantity': trade.quantity, 'entry_price': trade.entry_price
#             })
#             grouped_trades[group_id]['pnl'] += pnl
#         data['grouped_trades'] = grouped_trades
#         if request.user.is_superuser:
#             sim_trades = SimulationTrade.objects.filter(user=request.user)
#             data['simulation_summary'] = {
#                 'total_pnl': sum(t.pnl for t in sim_trades.filter(status='CLOSED')),
#                 'wins': sim_trades.filter(status='CLOSED', pnl__gt=0).count(),
#                 'losses': sim_trades.filter(status='CLOSED', pnl__lte=0).count()
#             }
#             algotrades_qs = AlgoTrade.objects.all().order_by('-entry_time')[:10]
#             data['algotrades'] = list(algotrades_qs.values('symbol', 'transaction_type', 'entry_price', 'status', 'pnl'))
#             ist = pytz.timezone('Asia/Kolkata')
#             sim_trades_qs = SimulationTrade.objects.filter(user=request.user).order_by('-entry_time')
#             data['simulation_trades'] = [{
#                 'symbol': trade.symbol,
#                 'option_type': trade.option_type,
#                 'entry_price': trade.entry_price,
#                 'exit_price': trade.exit_price,
#                 'pnl': trade.pnl,
#                 'status': trade.status,
#                 'target_price': trade.target_price,
#                 'stop_loss_price': trade.stop_loss_price,
#                 'exit_reason': trade.exit_reason,
#                 'entry_time': trade.entry_time.astimezone(ist).strftime('%Y-%m-%d %H:%M:%S %Z') if trade.entry_time else None,
#                 'exit_time': trade.exit_time.astimezone(ist).strftime('%Y-%m-%d %H:%M:%S %Z') if trade.exit_time else None,
#             } for trade in sim_trades_qs]
#     return JsonResponse(data)

# @login_required
# @require_POST
# def update_options_trading_settings(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if request.headers.get('x-requested-with') == 'XMLHttpRequest':
#         return _handle_ajax_form(request, OptionsTradingSettingsForm, account, f"options-{account.id}")
#     form = OptionsTradingSettingsForm(request.POST, instance=account, prefix=f"options-{account.id}")
#     if form.is_valid():
#         form.save()
#         messages.success(request, "Settings updated.")
#     return redirect('dashboard')

# @login_required
# @require_POST
# def update_user_algotrading_settings(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if request.headers.get('x-requested-with') == 'XMLHttpRequest':
#         return _handle_ajax_form(request, AlgoTradingSettingsForm, account, f"algo-{account.id}")
#     form = AlgoTradingSettingsForm(request.POST, instance=account, prefix=f"algo-{account.id}")
#     if form.is_valid():
#         form.save()
#         messages.success(request, "Settings updated.")
#     else:
#         messages.error(request, "Invalid data submitted.")
#     return redirect('dashboard')

# @login_required
# @require_POST
# def update_retest_settings(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if request.headers.get('x-requested-with') == 'XMLHttpRequest':
#         return _handle_ajax_form(request, RetestBreakoutSettingsForm, account, f"retest-{account.id}")
#     form = RetestBreakoutSettingsForm(request.POST, instance=account, prefix=f"retest-{account.id}")
#     if form.is_valid():
#         form.save()
#         messages.success(request, "Retest Breakout settings updated.")
#     return redirect('dashboard')
# # @login_required
# # @require_POST
# # def update_breakout_cash_settings(request, account_id):
# #     account = get_object_or_404(Account, id=account_id, user=request.user)
# #     if request.headers.get('x-requested-with') == 'XMLHttpRequest':
# #         return _handle_ajax_form(request, BreakoutCashSettingsForm, account, f"retest-{account.id}")
# #     form = BreakoutCashSettingsForm(request.POST, instance=account, prefix=f"retest-{account.id}")
# #     if form.is_valid():
# #         form.save()
# #         messages.success(request, "Retest Breakout settings updated.")
# #     return redirect('dashboard')

# # --- NEW VIEW: Update Breakout Cash Engine Settings ---
# # @login_required
# # @require_POST
# # def update_breakout_cash_settings(request, account_id):
# #     account = get_object_or_404(Account, id=account_id, user=request.user)
    
# #     # Simple subscription check
# #     if not request.user.is_superuser and not account.is_subscription_active:
# #         messages.error(request, "Subscription required to manage this engine.")
# #         # Return AJAX error message manually if not authenticated
# #         storage = get_messages(request)
# #         response_messages = [{'message': m.message, 'tags': m.tags} for m in storage]
# #         response = JsonResponse({'status': 'error'})
# #         response['X-Messages'] = json.dumps(response_messages)
# #         return response

# #     if request.headers.get('x-requested-with') == 'XMLHttpRequest':
# #         return _handle_ajax_form(request, BreakoutCashSettingsForm, account, f"breakout_cash-{account.id}")

# #     # Fallback (non-AJAX)
# #     form = BreakoutCashSettingsForm(request.POST, instance=account, prefix=f"breakout_cash-{account.id}")
# #     if form.is_valid():
# #         form.save()
# #         messages.success(request, "Breakout Cash settings updated.")
# #     return redirect('dashboard')
# @login_required
# @require_POST
# def update_breakout_cash_settings(request, account_id):
#     """
#     Handles AJAX submission for the Long Buy Cash Breakout settings.
#     Uses prefix matching f"breakout-{account.id}" to bind form data.
#     """
#     account = get_object_or_404(Account, id=account_id, user=request.user)
    
#     # Simple subscription check (assuming subscription_active property exists)
#     if not request.user.is_superuser and not account.is_subscription_active:
#         messages.error(request, "Subscription required to manage this engine.")
#         storage = get_messages(request)
#         response_messages = [{'message': m.message, 'tags': m.tags} for m in storage]
#         response = JsonResponse({'status': 'error'})
#         response['X-Messages'] = json.dumps(response_messages)
#         return response

#     if request.headers.get('x-requested-with') == 'XMLHttpRequest':
#         # CRITICAL FIX: Match the prefix used in dashboard() context: f"breakout-{account.id}"
#         return _handle_ajax_form(request, BreakoutCashSettingsForm, account, f"breakout-{account.id}")

#     # Fallback (non-AJAX)
#     form = BreakoutCashSettingsForm(request.POST, instance=account, prefix=f"breakout-{account.id}")
#     if form.is_valid():
#         form.save()
#         messages.success(request, "Breakout Cash settings updated.")
#     return redirect('dashboard')


# @login_required
# @require_POST
# def update_btst_settings(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if request.headers.get('x-requested-with') == 'XMLHttpRequest':
#         return _handle_ajax_form(request, BTSTSettingsForm, account, prefix=f"btst-{account.id}")
#     form = BTSTSettingsForm(request.POST, instance=account, prefix=f"btst-{account.id}")
#     if form.is_valid():
#         form.save()
#         messages.success(request, "BTST settings updated.")
#     return redirect('dashboard')

# @login_required
# def subscription_view(request):
#     message = None
#     if request.method == 'POST' and 'activate_license' in request.POST:
#         license_form = LicenseKeyForm(request.POST)
#         if license_form.is_valid():
#             key_str = license_form.cleaned_data['license_key']
#             try:
#                 with transaction.atomic():
#                     license_key = LicenseKey.objects.select_for_update().get(key=key_str, is_used=False)
#                     user_account = Account.objects.get(user=request.user)
#                     now = timezone.now()
#                     def update_expiry(current_expiry, duration_days):
#                         start_date = max(now, current_expiry) if current_expiry else now
#                         return start_date + timedelta(days=duration_days)
#                     if license_key.dashboard_duration > 0:
#                         user_account.dashboard_expiry = update_expiry(user_account.dashboard_expiry, license_key.dashboard_duration)
#                     if license_key.algotrading_duration > 0:
#                         user_account.algotrading_expiry = update_expiry(user_account.algotrading_expiry, license_key.algotrading_duration)
#                     if license_key.chartink_algo_duration > 0:
#                         user_account.chartink_algo_expiry = update_expiry(user_account.chartink_algo_expiry, license_key.chartink_algo_duration)
#                     if license_key.plan_type in ['basic', 'premium', 'one_to_one']:
#                         user_account.full_course_expiry = update_expiry(user_account.full_course_expiry, 365)
#                     user_account.save()
#                     license_key.is_used = True
#                     license_key.used_by = request.user
#                     license_key.save()
#                 messages.success(request, "Your plan has been successfully activated!")
#                 return redirect('dashboard')
#             except LicenseKey.DoesNotExist:
#                 message = "Invalid or already used license key."
#     else:
#         license_form = LicenseKeyForm()
#     return render(request, 'trading/subscription.html', {'license_form': license_form, 'message': message})


# @login_required
# def class_recordings(request):
#     if request.method == 'POST' and request.user.is_superuser:
#         course_id = request.POST.get('course')
#         title = request.POST.get('title')
#         youtube_url = request.POST.get('youtube_url')
#         if course_id and title and youtube_url:
#             course = get_object_or_404(Course, id=course_id)
#             ClassRecording.objects.create(
#                 course=course,
#                 title=title,
#                 youtube_url=youtube_url,
#                 created_by=request.user
#             )
#             messages.success(request, "New class recording added successfully!")
#         else:
#             messages.error(request, "All fields are required to add a new recording.")
#         return redirect('class_recordings')
#     all_courses = Course.objects.all().prefetch_related('recordings').order_by('title')
#     context = {
#         'courses': all_courses,
#         'is_superuser': request.user.is_superuser
#     }
#     return render(request, 'trading/class_recordings.html', context)

# @login_required
# def delete_recording(request, recording_id):
#     if not request.user.is_superuser:
#         return redirect('class_recordings')
#     if request.method == 'POST':
#         recording = get_object_or_404(ClassRecording, id=recording_id)
#         recording_name = recording.title
#         recording.delete()
#         messages.success(request, "The recording has been successfully deleted.")
#     return redirect('class_recordings')

# @login_required
# def volatility_scanner(request):
#     user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
#     is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
#     if is_mobile:
#         return render(request, 'trading/volatility_scanner_mobile.html')
#     else:
#         return render(request, 'trading/volatility_scanner.html')

# @login_required
# def get_volatility_scanner_data(request):
#     data = {'unwinding_results': [], 'top_stocks_details': [], 'last_updated': None}
#     try:
#         if redis_client:
#             scanner_data_raw = redis_client.get('volatility_scanner_data')
#             if scanner_data_raw:
#                 data = json.loads(scanner_data_raw)
#     except Exception as e:
#         logger.error(f"API Error fetching volatility scanner data from Redis: {e}")
#     return JsonResponse(data)

# @login_required
# def place_single_option_sell(request):
#     if request.method == 'POST':
#         symbol = request.POST.get('symbol')
#         try:
#             strike = float(request.POST.get('strike'))
#         except (ValueError, TypeError):
#             messages.error(request, "Invalid strike price provided.")
#             return redirect('volatility_scanner')
#         option_type = request.POST.get('option_type')
#         lots = int(request.POST.get('lots', 1))
#         primary_account = Account.objects.filter(user=request.user, is_master=True).first()
#         if not primary_account or not primary_account.access_token:
#             messages.error(request, "Your primary account is not connected.")
#             return redirect('volatility_scanner')
#         kite = get_kite(primary_account)
#         trade_group_id = uuid.uuid4().hex
#         order_logger.info(f"SINGLE OPTION SELL: Initiating for {symbol} {strike} {option_type}")
#         try:
#             instruments = kite.instruments("NFO")
#             expiry = get_last_thursday_of_month(datetime.now().year, datetime.now().month)
#             instrument = next((inst for inst in instruments if inst['name'] == symbol and inst['strike'] == strike and inst['instrument_type'] == option_type and inst['expiry'] == expiry), None)
#             if not instrument:
#                 raise Exception(f"Could not find {option_type} instrument for {symbol} at strike {strike}.")
#             instrument_name_for_quote = f"NFO:{instrument['tradingsymbol']}"
#             quote = kite.quote(instrument_name_for_quote)
#             bid_price = quote[instrument_name_for_quote]['depth']['buy'][0]['price']
#             if bid_price == 0:
#                 raise Exception("Option is illiquid (no buyers). Cannot place order.")
#             order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NFO,
#                 tradingsymbol=instrument['tradingsymbol'],
#                 transaction_type=kite.TRANSACTION_TYPE_SELL,
#                 quantity=lots * instrument['lot_size'],
#                 product=kite.PRODUCT_NRML,
#                 order_type=kite.ORDER_TYPE_LIMIT,
#                 price=bid_price
#             )
#             order_logger.info(f"SINGLE OPTION SELL: Placed LIMIT order for {instrument['tradingsymbol']} @ {bid_price}, Order ID: {order_id}")
#             Trade.objects.create(
#                 account=primary_account, symbol=instrument['tradingsymbol'],
#                 transaction_type=kite.TRANSACTION_TYPE_SELL, trade_type='OPTION',
#                 quantity=lots * instrument['lot_size'], status='PENDING_ENTRY',
#                 entry_order_id=order_id, trade_group_id=trade_group_id
#             )
#             messages.success(request, f"Sell order for {instrument['tradingsymbol']} placed successfully!")
#         except Exception as e:
#             messages.error(request, f"Error placing order: {e}")
#             order_logger.error(f"SINGLE OPTION SELL FAILED: {e}", exc_info=True)
#             return redirect('volatility_scanner')
#     return redirect('dashboard')


# @login_required
# def add_account(request):
#     if request.method == 'POST':
#         form = AccountForm(request.POST)
#         if form.is_valid():
#             account = form.save(commit=False)
#             account.user = request.user
#             if not request.user.is_superuser:
#                 account.is_master = False
#             account.save()
#             return redirect('dashboard')
#     else:
#         form = AccountForm()
#     return render(request, 'trading/add_account.html', {'form': form})


# @login_required
# def edit_account(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if request.method == 'POST':
#         original_secret = account.api_secret
#         original_key = account.api_key
#         form = AccountForm(request.POST, instance=account)
#         if form.is_valid():
#             updated_account = form.save(commit=False)
#             if not form.cleaned_data.get('api_secret'):
#                 updated_account.api_secret = original_secret
#             if updated_account.api_key != original_key or updated_account.api_secret != original_secret:
#                 updated_account.access_token = None
#             updated_account.save()
#             return redirect('dashboard')
#     else:
#         form = AccountForm(instance=account)
#     return render(request, 'trading/edit_account.html', {'form': form, 'account': account})


# @login_required
# def delete_account(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if not account.is_master:
#         account.delete()
#     return redirect('dashboard')


# @login_required
# def kite_login(request, account_id):
#     if request.user.is_superuser:
#         account = get_object_or_404(Account, id=account_id)
#     else:
#         account = get_object_or_404(Account, id=account_id, user=request.user)
#     if not account.api_key:
#         messages.error(request, "API Key is not set for this account. Please edit the account to add it.")
#         return redirect('dashboard')
#     request.session['kite_login_account_id'] = account_id
#     kite = KiteConnect(api_key=account.api_key)
#     return redirect(kite.login_url())


# @login_required
# def toggle_algo_status(request, account_id, engine_type):
#     if request.method == 'POST':
#         account = get_object_or_404(Account, id=account_id, user=request.user)
#         if engine_type == 'cash':
#             account.is_algotrading_active = not account.is_algotrading_active
#             account.save(update_fields=['is_algotrading_active'])
#             new_status = account.is_algotrading_active
#         elif engine_type == 'options':
#             account.is_option_trading_active = not account.is_option_trading_active
#             account.save(update_fields=['is_option_trading_active'])
#             new_status = account.is_option_trading_active
#         elif engine_type == 'retest':
#             account.is_retest_active = not account.is_retest_active
#             account.save(update_fields=['is_retest_active'])
#             new_status = account.is_retest_active
#         else:
#             return JsonResponse({'status': 'error', 'message': 'Invalid engine type.'}, status=400)
#         return JsonResponse({'status': 'success', 'is_active': new_status})
#     return JsonResponse({'status': 'error', 'message': 'Invalid request method.'}, status=400)

# @login_required
# def callback(request):
#     request_token = request.GET.get('request_token')
#     # We still try to get the account_id from the session as a primary method.
#     account_id = request.session.get('kite_login_account_id')

#     if not request_token:
#         messages.error(request, "Kite login failed: No request token received.")
#         return redirect('dashboard')

#     try:
#         # --- FIX START: ROBUST TOKEN GENERATION LOGIC ---
#         # This new logic makes the callback stateless and resilient to session timeouts.

#         # Step 1: Attempt to get the account using the session ID first.
#         account = None
#         if account_id:
#             try:
#                 account = Account.objects.get(id=account_id)
#             except Account.DoesNotExist:
#                 account = None # Session account_id is invalid, proceed to fallback.
        
#         # If we have a valid account, we still need its api_secret to generate the session.
#         if account:
#             kite = KiteConnect(api_key=account.api_key)
#             data = kite.generate_session(request_token, api_secret=account.api_secret)
            
#             # Security check: Ensure the logged-in user owns this account.
#             if account.user == request.user:
#                 account.access_token = data['access_token']
#                 account.save()
#                 if 'kite_login_account_id' in request.session:
#                     del request.session['kite_login_account_id']
#                 messages.success(request, f"Successfully connected account: {account.account_name}")
#                 return redirect('dashboard')
#             else:
#                 # This is an edge case, but good to handle.
#                 logger.warning(f"User {request.user.username} tried to authorize account {account_id} which they do not own.")
        
#         # Step 2: Fallback logic if session lookup fails. This is the key fix.
#         # We find the *first* account owned by the logged-in user that is missing a token.
#         # This is the most likely candidate for the token generation attempt.
#         target_account = Account.objects.filter(user=request.user, access_token__isnull=True).first()

#         if not target_account:
#             messages.error(request, "Could not find an unconnected account to link this token to. Please try logging in to Kite again.")
#             return redirect('dashboard')
            
#         kite = KiteConnect(api_key=target_account.api_key)
#         data = kite.generate_session(request_token, api_secret=target_account.api_secret)
        
#         # The data from Kite includes the actual user_id (client_id) associated with the API key.
#         # We can use this for an even more robust check if needed, but for now, this is sufficient.
#         target_account.access_token = data['access_token']
#         target_account.save()
        
#         if 'kite_login_account_id' in request.session:
#             del request.session['kite_login_account_id']
        
#         messages.success(request, f"Successfully connected account: {target_account.account_name}")
#         # --- FIX END ---

#     except Exception as e:
#         logger.error(f"Error during Kite callback for user {request.user.username}: {e}", exc_info=True)
#         messages.error(request, f"An error occurred while generating the session: {e}")

#     return redirect('dashboard')
# @login_required
# @require_POST
# def update_trading_settings(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if request.headers.get('x-requested-with') == 'XMLHttpRequest':
#         # This form doesn't use a prefix, so we pass None to the helper.
#         return _handle_ajax_form(request, TradingSettingsForm, account, prefix=None)
    
#     # Fallback for non-AJAX (though the frontend is now AJAX-only)
#     form = TradingSettingsForm(request.POST, instance=account)
#     if form.is_valid():
#         form.save()
#         messages.success(request, "Manual trade settings updated.")
#     else:
#         messages.error(request, "Invalid data submitted.")
#     return redirect('dashboard')


# @login_required
# @require_POST
# def update_trading_settings(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if request.headers.get('x-requested-with') == 'XMLHttpRequest':
#         return _handle_ajax_form(request, TradingSettingsForm, account, prefix=None)
#     form = TradingSettingsForm(request.POST, instance=account)
#     if form.is_valid():
#         form.save()
#         messages.success(request, "Manual trade settings updated.")
#     else:
#         messages.error(request, "Invalid data submitted.")
#     return redirect('dashboard')


# def check_ws_status(request):
#     is_running = redis_client.get('websocket_status') == b'running'
#     initial_data_loaded = redis_client.get('initial_data_loaded') == b'true'
#     return JsonResponse({'ready': is_running and initial_data_loaded})

# @login_required
# def get_tracked_trades_ltp(request):
#     if not request.user.is_superuser:
#         return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=403)
#     try:
#         open_live_trades = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
#         pnl_key = f"live_tracker_pnl:{request.user.id}:{datetime.now(pytz.timezone('Asia/Kolkata')).date().isoformat()}"
#         total_pnl = float(redis_client.get(pnl_key) or 0.0)
#         live_trades_data = []
#         unrealized_pnl = 0
#         if open_live_trades.exists():
#             live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#             for trade in open_live_trades:
#                 ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
                
#                 # Corrected P&L calculation using trade.quantity
#                 if trade.transaction_type == 'BUY':
#                     pnl = (ltp - trade.entry_price) * trade.quantity
#                 else:
#                     pnl = (trade.entry_price - ltp) * trade.quantity
                
#                 unrealized_pnl += pnl
#                 live_trades_data.append({
#                     'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type,
#                     'trade_type': trade.trade_type, 'option_type': trade.option_type,
#                     'entry_price': trade.entry_price, 'ltp': ltp, 'pnl': pnl,
#                     'quantity': trade.quantity
#                 })
#         total_pnl = total_pnl + unrealized_pnl if unrealized_pnl is not None else total_pnl
#         return JsonResponse({'trades': live_trades_data, 'total_pnl': total_pnl})
#     except Exception as e:
#         logger.error(f"Error fetching tracked LTPs for superuser: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# def place_option_order_with_retry(kite, tradingsymbol, quantity, transaction_type, product_type):
#     max_retries = 3
#     for attempt in range(max_retries):
#         try:
#             api_instrument = f"NFO:{tradingsymbol}"
#             ltp_data = kite.ltp(api_instrument)
#             latest_ltp = ltp_data[api_instrument]['last_price']
#             if not latest_ltp > 0:
#                 raise Exception("Cannot place order, option price is 0 (illiquid).")
#             price_buffer = 1.02 if transaction_type == kite.TRANSACTION_TYPE_BUY else 0.98
#             limit_price = round_to_tick(latest_ltp * price_buffer)
#             logger.info(f"Attempt {attempt + 1}: Placing LIMIT order for {tradingsymbol} at {limit_price}")
#             order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR,
#                 exchange=kite.EXCHANGE_NFO,
#                 tradingsymbol=tradingsymbol,
#                 transaction_type=transaction_type,
#                 quantity=quantity,
#                 product=product_type,
#                 order_type=kite.ORDER_TYPE_LIMIT,
#                 price=limit_price
#             )
#             time.sleep(2)
#             order_history = kite.order_history(order_id)
#             final_order = order_history[-1] if order_history else None
#             if final_order:
#                 if final_order['status'] == 'COMPLETE':
#                     logger.info(f"Order {order_id} COMPLETE on attempt {attempt + 1}.")
#                     return order_id, 'COMPLETE', final_order.get('average_price'), "Order executed successfully."
#                 elif final_order['status'] in ['REJECTED', 'CANCELLED']:
#                     status_message = final_order.get('status_message', 'No reason provided.')
#                     logger.error(f"Order {order_id} FAILED with status {final_order['status']}: {status_message}")
#                     return order_id, final_order['status'], 0, status_message
#                 else:
#                     logger.warning(f"Order {order_id} not filled on attempt {attempt + 1}. Cancelling and retrying...")
#                     kite.cancel_order(kite.VARIETY_REGULAR, order_id)
#             else:
#                 raise Exception("Could not retrieve order history after placement.")
#         except Exception as e:
#             logger.error(f"Exception on attempt {attempt + 1} for {tradingsymbol}: {e}", exc_info=True)
#             if attempt == max_retries - 1:
#                 return None, 'FAILED', 0, str(e)
#             time.sleep(1)
#     return None, 'FAILED', 0, "Order failed to execute after all retries."

# @login_required
# @require_POST
# @transaction.atomic
# def place_manual_trade(request):
#     try:
#         data = json.loads(request.body)
#         symbol, trade_type, option_type, transaction_type, is_tracking_mode = data.get('symbol'), data.get('trade_type'), data.get('option_type', ''), data.get('transaction_type'), data.get('is_tracking_mode', False)
#         user = request.user
#         if user.is_superuser and is_tracking_mode:
#             primary_account = Account.objects.get(user=user, is_master=True)
#             live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#             stock_live_data = live_ohlc_data.get(symbol)
#             if not stock_live_data or not stock_live_data.get('ltp'): raise Exception(f"Live LTP for '{symbol}' not found.")
#             stock_ltp = stock_live_data['ltp']
#             trade_symbol, entry_price, quantity = symbol, stock_ltp, 0
#             if trade_type == 'OPTION':
#                 trade_symbol, _, lot_size = find_best_option_contract(primary_account, symbol, stock_ltp, option_type, primary_account.manual_option_strike_percentage)
#                 if not trade_symbol: raise Exception(f"No valid option contracts for '{symbol}'.")
#                 instrument_map = json.loads(redis_client.get('instrument_map') or '{}')
#                 entry_price = get_option_ltp(primary_account, trade_symbol, instrument_map, live_ohlc_data)
#                 quantity = primary_account.manual_option_lots * lot_size
#             else:
#                 quantity = 1 # Assuming 1 unit for cash tracking
#             if not entry_price or entry_price <= 0: raise Exception(f"Could not get a valid entry price for {trade_symbol}.")
#             LiveTrackedTrade.objects.create(user=user, symbol=trade_symbol, trade_type=trade_type, option_type=option_type, transaction_type=transaction_type, entry_price=entry_price, status='LIVE_TRACKING', quantity=quantity)
#             return JsonResponse({'status': 'ok', 'message': f"Started tracking {trade_symbol}."})
#         else:
#             if not is_market_open(): return JsonResponse({'status': 'error', 'message': "Market is closed."}, status=400)
#             accounts_to_trade = [acc for acc in Account.objects.filter(user=user) if acc.access_token]
#             if not accounts_to_trade: return JsonResponse({'status': 'error', 'message': "No connected accounts found."}, status=400)
#             errors, successes, trade_group_id = [], [], uuid.uuid4().hex
#             if trade_type == 'CASH':
#                 for account in accounts_to_trade:
#                     try:
#                         kite = get_kite(account)
#                         ltp = kite.ltp(f"NSE:{symbol}")[f"NSE:{symbol}"]["last_price"]
#                         quantity = math.floor(account.trade_capital / ltp)
#                         if quantity == 0: raise Exception("Insufficient capital.")
#                         order_id = kite.place_order(variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE, tradingsymbol=symbol, transaction_type=transaction_type, quantity=quantity, product=kite.PRODUCT_MIS, order_type=kite.ORDER_TYPE_MARKET)
#                         time.sleep(1)
#                         final_order = kite.order_history(order_id)[-1]
#                         if final_order.get('status') == 'COMPLETE':
#                             Trade.objects.create(account=account, symbol=symbol, transaction_type=transaction_type, trade_type='CASH', quantity=quantity, entry_order_id=order_id, status='OPEN', entry_price=final_order['average_price'], trade_group_id=trade_group_id)
#                             successes.append(f"Trade for {symbol} EXECUTED.")
#                         else:
#                             Trade.objects.create(account=account, symbol=symbol, transaction_type=transaction_type, trade_type='CASH', quantity=quantity, entry_order_id=order_id, status='PENDING_ENTRY', trade_group_id=trade_group_id)
#                             successes.append(f"Trade for {symbol} placed, pending confirmation.")
#                     except Exception as e: errors.append(f"Failed for {account.account_name}: {e}")
#             elif trade_type == 'OPTION':
#                 primary_account = accounts_to_trade[0]
#                 stock_ltp = json.loads(redis_client.get('live_ohlc_data') or '{}').get(symbol, {}).get('ltp')
#                 if not stock_ltp: raise Exception(f"Live price for {symbol} not found.")
#                 option_symbol, _, lot_size = find_best_option_contract(primary_account, symbol, stock_ltp, option_type, primary_account.manual_option_strike_percentage)
#                 if not option_symbol: raise Exception("Could not find a suitable contract.")
#                 for account in accounts_to_trade:
#                     try:
#                         kite = get_kite(account)
#                         quantity = account.manual_option_lots * lot_size
#                         order_id, final_status, avg_price, msg = place_option_order_with_retry(kite, tradingsymbol=option_symbol, quantity=quantity, transaction_type=kite.TRANSACTION_TYPE_BUY, product_type=kite.PRODUCT_MIS)
#                         if final_status == 'COMPLETE':
#                             Trade.objects.create(account=account, symbol=option_symbol, transaction_type='BUY', trade_type='OPTION', quantity=quantity, entry_order_id=order_id, status='OPEN', entry_price=avg_price, trade_group_id=trade_group_id)
#                             successes.append(f"Trade for {option_symbol} EXECUTED for {account.account_name}.")
#                         else:
#                             raise Exception(f"Order failed: {msg}")
#                     except Exception as e: errors.append(f"Failed for {account.account_name}: {e}")
#             if not errors:
#                 return JsonResponse({'status': 'ok', 'message': "\n".join(successes)})
#             else:
#                 full_message = "Completed with issues:\n" + "\n".join(successes) + "\n".join(errors)
#                 return JsonResponse({'status': 'error', 'message': full_message}, status=400)
#     except Exception as e:
#         logger.error(f"Error in place_manual_trade: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# @login_required
# @require_POST
# def square_off_trade(request, trade_group_id):
#     trades_to_close = Trade.objects.filter(trade_group_id=trade_group_id, account__user=request.user, status='OPEN')
#     if not trades_to_close.exists():
#         return JsonResponse({'status': 'error', 'message': 'No open trades found for this group.'}, status=404)
#     primary_account = Account.objects.filter(user=request.user, is_master=True).first() or Account.objects.filter(user=request.user).first()
#     if not primary_account or not primary_account.access_token:
#         return JsonResponse({'status': 'error', 'message': 'Primary trading account not connected.'}, status=400)
#     kite_data_fetcher = get_kite(primary_account)
#     success_count = 0
#     error_messages = []
#     for trade in trades_to_close:
#         kite = get_kite(trade.account)
#         if not kite:
#             error_messages.append(f"Account '{trade.account.account_name}' for symbol {trade.symbol} is not connected.")
#             continue
#         try:
#             exit_transaction_type = kite.TRANSACTION_TYPE_SELL if trade.transaction_type == kite.TRANSACTION_TYPE_BUY else kite.TRANSACTION_TYPE_BUY
#             order_type = None
#             price = None
#             if trade.trade_type == 'CASH':
#                 exchange = kite.EXCHANGE_NSE
#                 order_type = kite.ORDER_TYPE_MARKET
#             elif trade.trade_type == 'OPTION':
#                 exchange = kite.EXCHANGE_NFO
#                 order_type = kite.ORDER_TYPE_LIMIT
#                 instrument = f"{exchange}:{trade.symbol}"
#                 quote = kite_data_fetcher.quote(instrument)
#                 market_depth = quote[instrument]['depth']
#                 if exit_transaction_type == kite.TRANSACTION_TYPE_SELL and market_depth['buy']:
#                     bid_price = market_depth['buy'][0]['price']
#                     price = round_to_tick(bid_price * 0.99)
#                 elif exit_transaction_type == kite.TRANSACTION_TYPE_BUY and market_depth['sell']:
#                     ask_price = market_depth['sell'][0]['price']
#                     price = round_to_tick(ask_price * 1.01)
#                 else:
#                     order_type = kite.ORDER_TYPE_MARKET
#                     order_logger.warning(f"SQUARE OFF: No market depth for {trade.symbol}, falling back to MARKET.")
#             order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR,
#                 exchange=exchange,
#                 tradingsymbol=trade.symbol,
#                 transaction_type=exit_transaction_type,
#                 quantity=trade.quantity,
#                 product=kite.PRODUCT_MIS,
#                 order_type=order_type,
#                 price=price if order_type == kite.ORDER_TYPE_LIMIT else None
#             )
#             trade.status = 'PENDING_EXIT'
#             trade.exit_order_id = order_id
#             trade.save()
#             order_logger.info(f"SQUARE OFF: Placed exit for {trade.symbol}, Order ID: {order_id}")
#             success_count += 1
#         except Exception as e:
#             error_msg = f"Failed to square off {trade.symbol}: {e}"
#             error_messages.append(error_msg)
#             order_logger.error(f"SQUARE OFF FAILED - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Reason: {e}")
#     if not error_messages:
#         message = f"Successfully initiated square off for {success_count} trade(s)."
#         return JsonResponse({'status': 'ok', 'message': message})
#     else:
#         message = f"Completed with errors. Initiated for {success_count} trade(s)."
#         return JsonResponse({'status': 'error', 'message': message, 'errors': error_messages}, status=207)

# # def _handle_ajax_form(request, form_class, account, prefix):
# #     form = form_class(request.POST, instance=account, prefix=prefix)
# #     if form.is_valid():
# #         form.save()
# #         messages.success(request, f"Settings for '{account.account_name}' updated successfully.")
# #     else:
# #         error_str = "; ".join([f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()])
# #         messages.error(request, f"Update failed: {error_str}")
# #     storage = get_messages(request)
# #     response_messages = [{'message': m.message, 'tags': m.tags} for m in storage]
# #     response = JsonResponse({'status': 'ok' if form.is_valid() else 'error'})
# #     response['X-Messages'] = json.dumps(response_messages)
# #     return response
# def _handle_ajax_form(request, form_class, account, prefix):
#     """
#     Generic helper to handle AJAX form submissions (using request.POST).
#     It saves the form and returns status/messages packaged in HTTP headers.
#     """
#     form = form_class(request.POST, instance=account, prefix=prefix)
#     if form.is_valid():
#         form.save()
#         # CRITICAL: Force the object to reload its state from DB immediately after saving
#         account.refresh_from_db() 
#         messages.success(request, f"Settings for '{account.account_name}' updated successfully.")
#     else:
#         # Package detailed error message
#         error_str = "; ".join([f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()])
#         messages.error(request, f"Update failed: {error_str}")
    
#     # Package messages into response headers for frontend display
#     storage = get_messages(request)
#     response_messages = [{'message': m.message, 'tags': m.tags} for m in storage]
#     response = JsonResponse({'status': 'ok' if form.is_valid() else 'error'})
#     response['X-Messages'] = json.dumps(response_messages)
#     return response
# @login_required
# @require_POST
# def square_off_all_trades(request):
#     trades_to_close = Trade.objects.filter(account__user=request.user, status='OPEN')
#     if not trades_to_close.exists():
#         return JsonResponse({'status': 'ok', 'message': 'No open positions to square off.'})
#     primary_account = Account.objects.filter(user=request.user, is_master=True).first() or Account.objects.filter(user=request.user).first()
#     if not primary_account or not primary_account.access_token:
#         return JsonResponse({'status': 'error', 'message': 'Primary trading account not connected.'}, status=400)
#     kite_data_fetcher = get_kite(primary_account)
#     success_count = 0
#     error_messages = []
#     for trade in trades_to_close:
#         kite = get_kite(trade.account)
#         if not kite:
#             error_messages.append(f"Account '{trade.account.account_name}' for {trade.symbol} not connected.")
#             continue
#         try:
#             exit_transaction_type = kite.TRANSACTION_TYPE_SELL if trade.transaction_type == kite.TRANSACTION_TYPE_BUY else kite.TRANSACTION_TYPE_BUY
#             order_type, price, exchange = None, None, None
#             if trade.trade_type == 'CASH':
#                 exchange = kite.EXCHANGE_NSE
#                 order_type = kite.ORDER_TYPE_MARKET
#             elif trade.trade_type == 'OPTION':
#                 exchange = kite.EXCHANGE_NFO
#                 order_type = kite.ORDER_TYPE_LIMIT
#                 instrument = f"{exchange}:{trade.symbol}"
#                 quote = kite_data_fetcher.quote(instrument)
#                 market_depth = quote[instrument]['depth']
#                 if exit_transaction_type == kite.TRANSACTION_TYPE_SELL and market_depth['buy']:
#                     price = round_to_tick(market_depth['buy'][0]['price'] * 0.99)
#                 elif exit_transaction_type == kite.TRANSACTION_TYPE_BUY and market_depth['sell']:
#                     price = round_to_tick(market_depth['sell'][0]['price'] * 1.01)
#                 else:
#                     order_type = kite.ORDER_TYPE_MARKET
#                     order_logger.warning(f"SQUARE OFF ALL: No depth for {trade.symbol}, using MARKET.")
#             order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR, exchange=exchange, tradingsymbol=trade.symbol,
#                 transaction_type=exit_transaction_type, quantity=trade.quantity,
#                 product=kite.PRODUCT_MIS, order_type=order_type,
#                 price=price if order_type == kite.ORDER_TYPE_LIMIT else None
#             )
#             trade.status = 'PENDING_EXIT'
#             trade.exit_order_id = order_id
#             trade.save()
#             order_logger.info(f"SQUARE OFF ALL: Placed exit for {trade.symbol}, ID: {order_id}")
#             success_count += 1
#         except Exception as e:
#             error_msg = f"Failed for {trade.symbol}: {e}"
#             error_messages.append(error_msg)
#             order_logger.error(f"SQUARE OFF ALL FAILED: Account {trade.account.account_name}, Symbol {trade.symbol}, Reason: {e}")
#     if not error_messages:
#         return JsonResponse({'status': 'ok', 'message': f"Successfully initiated square off for all {success_count} open position(s)."})
#     else:
#         return JsonResponse({'status': 'error', 'message': f"Completed with errors. Initiated for {success_count} position(s).", 'errors': error_messages}, status=207)

# @login_required
# def get_overall_pnl(request):
#     total_pnl = 0
#     open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
#     if not open_trades_qs.exists():
#         return JsonResponse({'overall_pnl': 0})
#     try:
#         live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#         for trade in open_trades_qs:
#             ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
#             if ltp and trade.entry_price:
#                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
#                 total_pnl += pnl
#     except Exception as e:
#         logger.error(f"Error calculating overall P&L for user {request.user.username}: {e}")
#         return JsonResponse({'error': 'Could not calculate P&L.'}, status=500)
#     return JsonResponse({'overall_pnl': total_pnl})

# @login_required
# @user_passes_test(is_superuser_only)
# def live_tracker_view(request):
#     return render(request, 'trading/live_tracker.html')
    
# def find_best_option_contract(primary_account, underlying_symbol, ltp, option_type, target_percentage):
#     ist = pytz.timezone('Asia/Kolkata')
#     today = datetime.now(ist).date()
#     instrument_map_json = redis_client.get('nfo_instrument_cache')
#     instrument_map = json.loads(instrument_map_json) if instrument_map_json else {}
#     relevant_contracts = instrument_map.get(underlying_symbol, [])
#     if not relevant_contracts:
#         logger.warning(f"'{underlying_symbol}' not found in primary instrument cache. Attempting fallback.")
#         full_map_json = redis_client.get('instrument_map_full_nfo')
#         if full_map_json:
#             logger.info("Found full NFO instrument map in fallback cache.")
#             instrument_list = json.loads(full_map_json)
#         else:
#             logger.info("Fetching full NFO instrument list from API.")
#             try:
#                 kite = get_kite(primary_account)
#                 instrument_list = kite.instruments("NFO")
#                 for inst in instrument_list:
#                     if 'expiry' in inst and isinstance(inst['expiry'], date):
#                         inst['expiry'] = inst['expiry'].isoformat()
#                 now = datetime.now(ist)
#                 midnight = now.replace(hour=23, minute=59, second=59, microsecond=59)
#                 ttl = int((midnight - now).total_seconds())
#                 redis_client.set('instrument_map_full_nfo', json.dumps(instrument_list), ex=ttl)
#             except Exception as e:
#                 logger.error(f"FATAL: Could not fetch full instrument list from API: {e}")
#                 return None, None, None
#         relevant_contracts = [
#             inst for inst in instrument_list
#             if inst.get('name') == underlying_symbol and
#                 inst.get('instrument_type') == option_type and
#                 inst.get('exchange') == 'NFO' and
#                 inst.get('expiry')
#         ]
#     relevant_contracts = [c for c in relevant_contracts if c.get('instrument_type') == option_type]
#     if not relevant_contracts:
#         logger.warning(f"No contracts found for {underlying_symbol} {option_type} even after fallback.")
#         return None, None, None
#     all_future_expiries = sorted(list(set(
#         datetime.fromisoformat(c['expiry']).date() if isinstance(c['expiry'], str) else c['expiry']
#         for c in relevant_contracts
#         if c.get('expiry') and (datetime.fromisoformat(c['expiry'], ).date() if isinstance(c['expiry'], str) else c['expiry']) >= today
#     )))
#     if not all_future_expiries:
#         logger.warning(f"No future expiries found for {underlying_symbol} in the instrument map.")
#         return None, None, None
#     selected_expiry = all_future_expiries[0]
#     logger.info(f"Found nearest expiry for {underlying_symbol} as {selected_expiry}")
#     contracts_for_expiry = [
#         c for c in relevant_contracts
#         if (datetime.fromisoformat(c['expiry']).date() if isinstance(c['expiry'], str) else c['expiry']) == selected_expiry
#     ]
#     if not contracts_for_expiry:
#         logger.warning(f"No contracts found for selected expiry {selected_expiry}, though the date was identified.")
#         return None, None, None
#     strike_step = get_strike_step(ltp)
#     target_price = ltp * (1 + (target_percentage / 100.0) if option_type == 'CE' else 1 - (target_percentage / 100.0))
#     ideal_strike = round(target_price / strike_step) * strike_step
#     best_match = min(
#         contracts_for_expiry,
#         key=lambda c: abs(c.get('strike', float('inf')) - ideal_strike)
#     )
#     logger.info(f"Found best match for {underlying_symbol}: {best_match.get('tradingsymbol')} with strike {best_match.get('strike')}")
#     return best_match.get('tradingsymbol'), best_match.get('strike'), best_match.get('lot_size')

# @login_required
# @user_passes_test(is_superuser_only)
# def get_live_tracker_data(request):
#     IST = pytz.timezone('Asia/Kolkata')
#     today_iso = datetime.now(IST).date().isoformat()
#     pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"
#     try:
#         realized_pnl_raw = redis_client.get(pnl_key)
#         if realized_pnl_raw is None:
#             start_of_day_ist = IST.localize(datetime.combine(datetime.now(IST).date(), dt_time.min))
#             closed_today = LiveTrackedTrade.objects.filter(
#                 user=request.user, status='CLOSED', exit_time__gte=start_of_day_ist
#             )
#             realized_pnl = sum(trade.pnl for trade in closed_today if trade.pnl is not None)
#             redis_client.set(pnl_key, realized_pnl, ex=86400)
#         else:
#             realized_pnl = float(realized_pnl_raw)
#         open_live_trades = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
#         unrealized_pnl = 0
#         live_trades_data = []
#         if open_live_trades.exists():
#             live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#             for trade in open_live_trades:
#                 ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
                
#                 # Corrected P&L calculation for tracked trades
#                 if trade.transaction_type == 'BUY':
#                     pnl = (ltp - trade.entry_price) * trade.quantity
#                 else:
#                     pnl = (trade.entry_price - ltp) * trade.quantity
                
#                 unrealized_pnl += pnl
#                 live_trades_data.append({
#                     'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type,
#                     'trade_type': trade.trade_type, 'option_type': trade.option_type,
#                     'entry_price': trade.entry_price, 'ltp': ltp, 'pnl': pnl,
#                     'quantity': trade.quantity
#                 })
#         total_pnl = realized_pnl + unrealized_pnl
#         return JsonResponse({'trades': live_trades_data, 'total_pnl': total_pnl})
#     except Exception as e:
#         logger.error(f"Error fetching live tracker data: {e}", exc_info=True)
#         return JsonResponse({'error': 'Could not fetch live data'}, status=500)


# @login_required
# @user_passes_test(is_superuser_only)
# @require_POST
# def square_off_tracker_trade(request, trade_id):
#     try:
#         trade = get_object_or_404(LiveTrackedTrade, id=trade_id, user=request.user, status='LIVE_TRACKING')
#         live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#         ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
#         trade.exit_price = ltp
        
#         # Corrected P&L calculation
#         if trade.transaction_type == 'BUY':
#             trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#         else:
#             trade.pnl = (trade.entry_price - trade.exit_price) * trade.quantity
            
#         trade.exit_time = timezone.now()
#         trade.status = 'CLOSED'
#         trade.exit_reason = 'Manual Square Off'
#         trade.save()
#         IST = pytz.timezone('Asia/Kolkata')
#         today_iso = datetime.now(IST).date().isoformat()
#         pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"
#         redis_client.incrbyfloat(pnl_key, trade.pnl)
#         return JsonResponse({'status': 'ok', 'message': f'{trade.symbol} squared off.'})
#     except Exception as e:
#         return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# @login_required
# @user_passes_test(is_superuser_only)
# @require_POST
# def square_off_all_tracker_trades(request):
#     trades_to_close = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
#     if not trades_to_close.exists():
#         return JsonResponse({'status': 'ok', 'message': 'No live tracked trades to square off.'})
#     try:
#         live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#         total_pnl_from_batch = 0
#         for trade in trades_to_close:
#             ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
#             trade.exit_price = ltp
            
#             # Corrected P&L calculation
#             if trade.transaction_type == 'BUY':
#                 trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
#             else:
#                 trade.pnl = (trade.entry_price - trade.exit_price) * trade.quantity
                
#             total_pnl_from_batch += trade.pnl
#             trade.exit_time = timezone.now()
#             trade.status = 'CLOSED'
#             trade.exit_reason = 'Square Off All'
#             trade.save()
#         IST = pytz.timezone('Asia/Kolkata')
#         today_iso = datetime.now(IST).date().isoformat()
#         pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"
#         redis_client.incrbyfloat(pnl_key, total_pnl_from_batch)
#         return JsonResponse({'status': 'ok', 'message': f'Squared off all {len(trades_to_close)} tracked trades.'})
#     except Exception as e:
#         return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# def send_telegram_view(request):
#     if request.method == 'POST':
#         symbol = request.POST.get('symbol')
#         trade_type = request.POST.get('trade_type')
#         option_type = request.POST.get('option_type', '')
#         transaction_type = request.POST.get('transaction_type', 'BUY')
#         account = Account.objects.filter(user=request.user).first()
#         if not account:
#             messages.error(request, "No trading account found.")
#             return redirect('dashboard')
#         if not account.telegram_bot_token or not account.telegram_chat_id:
#             if not (request.user.is_superuser and settings.TELEGRAM_BOT_TOKEN):
#                 messages.error(request, "Your Telegram settings are not configured.")
#                 return redirect('dashboard')
#         kite = get_kite(account)
#         if not kite:
#             messages.error(request, "Your account is not connected to the broker.")
#             return redirect('dashboard')
#         try:
#             if trade_type == 'CASH':
#                 ltp_data = kite.ltp(f"NSE:{symbol}")
#                 ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
#                 if transaction_type == 'BUY':
#                     target_price = ltp * (1 + (account.cash_target_percentage / 100.0))
#                     sl_price = ltp * (1 - (account.cash_sl_percentage / 100.0))
#                     action_text = "BUY"
#                     target_pct_text = f"+{account.cash_target_percentage}%"
#                     sl_pct_text = f"-{account.cash_sl_percentage}%"
#                 else:
#                     target_price = ltp * (1 - (account.cash_target_percentage / 100.0))
#                     sl_price = ltp * (1 + (account.cash_sl_percentage / 100.0))
#                     action_text = "SELL"
#                     target_pct_text = f"-{account.cash_target_percentage}%"
#                     sl_pct_text = f"+{account.cash_sl_percentage}%"
#                 message = (
#                     f"🔔 <b>CASH TRADE IDEA</b>\n"
#                     f"<b>Symbol:</b> {symbol}\n"
#                     f"<b>Action:</b> {action_text}\n"
#                     f"<b>Current Price:</b> ₹{ltp:.2f}\n"
#                     f"<b>Target:</b> ₹{target_price:.2f} ({target_pct_text})\n"
#                     f"<b>Stop Loss:</b> ₹{sl_price:.2f} ({sl_pct_text})"
#                 )
#             else:
#                 ltp_data = kite.ltp(f"NSE:{symbol}")
#                 ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
#                 step = get_strike_step(ltp)
#                 percentage = account.option_strike_percentage / 100.0
#                 strike_price = round((ltp * (1 + percentage if option_type == 'CE' else 1 - percentage)) / step) * step
#                 instruments = kite.instruments("NFO")
#                 potential_options = [
#                     inst for inst in instruments
#                     if inst['name'] == symbol and inst['strike'] == strike_price and inst[
#                         'instrument_type'] == option_type and inst['expiry'] > datetime.now().date()
#                 ]
#                 if not potential_options: raise Exception(f"No options found for {symbol} at strike {strike_price}")
#                 potential_options.sort(key=lambda x: x['expiry'])
#                 option_instrument = potential_options[0]
#                 option_ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
#                 option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
#                 if option_ltp == 0: raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")
#                 target_price = option_ltp * (1 + (account.telegram_option_target_percentage / 100.0))
#                 sl_price = option_ltp * (1 - (account.telegram_option_sl_percentage / 100.0))
#                 expiry_display = option_instrument['expiry'].strftime('%d-%b-%Y')
#                 message = (
#                     f"🔔 <b>OPTION TRADE IDEA</b>\n"
#                     f"<b>Symbol:</b> {option_instrument['tradingsymbol']}\n"
#                     f"<b>Action:</b> BUY\n"
#                     f"<b>Strike:</b> {strike_price} {option_type}\n"
#                     f"<b>Expiry:</b> {expiry_display}\n"
#                     f"<b>Current Price:</b> ₹{option_ltp:.2f}\n"
#                     f"<b>Target:</b> ₹{target_price:.2f} ({account.telegram_option_target_percentage}%)\n"
#                     f"<b>Stop Loss:</b> ₹{sl_price:.2f} (-{account.telegram_option_sl_percentage}%)"
#                 )
#             send_telegram_message(message, bot_token=account.telegram_bot_token, chat_id=account.telegram_chat_id)
#             messages.success(request, "Alert sent to your Telegram channel!")
#         except Exception as e:
#             messages.error(request, f"Alert generation failed: {e}")
#             logger.error(f"Alert generation failed: {e}", exc_info=True)
#         return redirect('dashboard')


# @login_required
# @user_passes_test(is_superuser_only)
# def start_simulation_view(request):
#     simulation.start_simulation(request.user)
#     return redirect('dashboard')


# @login_required
# @user_passes_test(is_superuser_only)
# def stop_simulation_view(request):
#     simulation.stop_simulation()
#     return redirect('dashboard')


# @login_required
# @user_passes_test(is_superuser_only)
# def export_simulation_csv(request):
#     response = HttpResponse(content_type='text/csv')
#     response['Content-Disposition'] = 'attachment; filename="simulation_trades.csv"'
#     writer = csv.writer(response)
#     writer.writerow(
#         ['Symbol', 'Option Type', 'Entry Price', 'Exit Price', 'Entry Time', 'Exit Time', 'P&L', 'Exit Reason'])
#     trades = SimulationTrade.objects.filter(user=request.user).order_by('-entry_time')
#     for trade in trades:
#         writer.writerow([
#             trade.symbol,
#             trade.option_type,
#             trade.entry_price,
#             trade.exit_price,
#             trade.entry_time.strftime('%Y-%m-%d %H:%M:%S'),
#             trade.exit_time.strftime('%Y-%m-%d %H:%M:%S') if trade.exit_time else '',
#             trade.pnl,
#             trade.exit_reason
#         ])
#     return response


# @login_required
# def reconcile_entry_orders(request):
#     pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_ENTRY')
#     for trade in pending_trades:
#         kite = get_kite(trade.account)
#         if not kite: continue
#         try:
#             order_history = kite.order_history(trade.entry_order_id)
#             for order in order_history:
#                 if order['status'] == 'COMPLETE':
#                     trade.status = 'OPEN'
#                     trade.entry_price = order['average_price']
#                     trade.save()
#                     order_logger.info(
#                         f"RECONCILED [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}")
#                     break
#                 elif order['status'] in ['REJECTED', 'CANCELLED']:
#                     trade.status = 'FAILED'
#                     trade.save()
#                     order_logger.error(
#                         f"RECONCILED [ENTRY FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {order['status_message']}")
#                     break
#         except Exception as e:
#             order_logger.error(
#                 f"RECONCILED ERROR [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {e}")
#     return redirect('dashboard')


# @login_required
# def reconcile_exit_orders(request):
#     pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_EXIT')
#     for trade in pending_trades:
#         kite = get_kite(trade.account)
#         if not kite: continue
#         try:
#             order_history = kite.order_history(trade.exit_order_id)
#             for order in order_history:
#                 if order['status'] == 'COMPLETE':
#                     trade.status = 'CLOSED'
#                     trade.exit_price = order['average_price']
#                     trade.save()
#                     order_logger.info(
#                         f"RECONCILED [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}")
#                     break
#                 elif order['status'] in ['REJECTED', 'CANCELLED']:
#                     trade.status = 'OPEN'
#                     trade.exit_order_id = None
#                     trade.save()
#                     order_logger.error(
#                         f"RECONCILED [EXIT FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {order['status_message']}")
#                     break
#         except Exception as e:
#             order_logger.error(
#                 f"RECONCILED ERROR [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {e}")
#     return redirect('dashboard')


# @login_required
# def volatility_dashboard(request):
#     context = {}
#     try:
#         superuser_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
#         if not superuser_account or not superuser_account.access_token:
#             messages.error(request, "Superuser master account is not connected. Cannot fetch live index data.")
#             return render(request, 'trading/volatility_dashboard.html', context)
#         kite = get_kite(superuser_account)
#         nfo_instruments = kite.instruments("NFO")
#         quotes = kite.quote(["NSE:NIFTY 50", "NSE:NIFTY BANK", "NSE:INDIA VIX"])
#         nifty_spot = quotes["NSE:NIFTY 50"]['last_price']
#         banknifty_spot = quotes["NSE:NIFTY BANK"]['last_price']
#         india_vix = quotes["NSE:INDIA VIX"]['last_price']
#         custom_vix = request.GET.get('custom_vix')
#         if custom_vix:
#             adjusted_vix = float(custom_vix)
#         else:
#             adjusted_vix = max(india_vix, 16.0)
#         daily_volatility_pct = adjusted_vix / math.sqrt(252)
#         weekly_volatility_pct = adjusted_vix / math.sqrt(52)
#         monthly_volatility_pct = adjusted_vix / math.sqrt(12)
#         nifty_weekly_expiry = min(inst['expiry'] for inst in nfo_instruments if inst['name'] == 'NIFTY' and inst['expiry'] >= date.today())
#         nifty_weekly_move = (nifty_spot * (weekly_volatility_pct / 100))
#         nifty_sd1_upper = nifty_spot + nifty_weekly_move
#         nifty_sd1_lower = nifty_spot - nifty_weekly_move
#         nifty_sd2_upper = nifty_spot + (2 * nifty_weekly_move)
#         nifty_sd2_lower = nifty_spot - (2 * nifty_weekly_move)
#         nifty_sd3_upper = nifty_spot + (3 * nifty_weekly_move)
#         nifty_sd3_lower = nifty_spot - (3 * nifty_weekly_move)
#         nifty_call_strike_1sd = math.ceil(nifty_sd1_upper / 50) * 50
#         nifty_put_strike_1sd = math.floor(nifty_sd1_lower / 50) * 50
#         nifty_call_strike_2sd = math.ceil(nifty_sd2_upper / 50) * 50
#         nifty_put_strike_2sd = math.floor(nifty_sd2_lower / 50) * 50
#         nifty_instruments_to_fetch = [
#             next((inst for inst in nfo_instruments if inst['name'] == 'NIFTY' and inst['strike'] == s and inst['instrument_type'] == t and inst['expiry'] == nifty_weekly_expiry), None)
#             for s, t in [(nifty_call_strike_1sd, 'CE'), (nifty_put_strike_1sd, 'PE'), (nifty_call_strike_2sd, 'CE'), (nifty_put_strike_2sd, 'PE')]
#         ]
#         nifty_premiums = kite.ltp([f"NFO:{inst['tradingsymbol']}" for inst in nifty_instruments_to_fetch if inst])
#         nifty_data = {
#             'spot': nifty_spot, 'daily_vol': daily_volatility_pct,
#             'weekly_vol': weekly_volatility_pct, 'monthly_vol': monthly_volatility_pct,
#             'sd1_upper': nifty_sd1_upper, 'sd1_lower': nifty_sd1_lower,
#             'sd2_upper': nifty_sd2_upper, 'sd2_lower': nifty_sd2_lower,
#             'sd3_upper': nifty_sd3_upper, 'sd3_lower': nifty_sd3_lower,
#             'sd1_call_strike': nifty_call_strike_1sd, 'sd1_put_strike': nifty_put_strike_1sd,
#             'sd2_call_strike': nifty_call_strike_2sd, 'sd2_put_strike': nifty_put_strike_2sd,
#             'sd1_call_ltp': nifty_premiums.get(f"NFO:{nifty_instruments_to_fetch[0]['tradingsymbol']}", {}).get('last_price', 0) if nifty_instruments_to_fetch[0] else 0,
#             'sd1_put_ltp': nifty_premiums.get(f"NFO:{nifty_instruments_to_fetch[1]['tradingsymbol']}", {}).get('last_price', 0) if nifty_instruments_to_fetch[1] else 0,
#             'sd2_call_ltp': nifty_premiums.get(f"NFO:{nifty_instruments_to_fetch[2]['tradingsymbol']}", {}).get('last_price', 0) if nifty_instruments_to_fetch[2] else 0,
#             'sd2_put_ltp': nifty_premiums.get(f"NFO:{nifty_instruments_to_fetch[3]['tradingsymbol']}", {}).get('last_price', 0) if nifty_instruments_to_fetch[3] else 0,
#         }
#         banknifty_monthly_expiry = get_last_thursday_of_month(datetime.now().year, datetime.now().month)
#         banknifty_monthly_move = (banknifty_spot * (monthly_volatility_pct / 100))
#         banknifty_sd1_upper = banknifty_spot + banknifty_monthly_move
#         banknifty_sd1_lower = banknifty_spot - banknifty_monthly_move
#         banknifty_sd2_upper = banknifty_spot + (2 * banknifty_monthly_move)
#         banknifty_sd2_lower = banknifty_spot - (2 * banknifty_monthly_move)
#         banknifty_sd3_upper = banknifty_spot + (3 * banknifty_monthly_move)
#         banknifty_sd3_lower = banknifty_spot - (3 * banknifty_monthly_move)
#         banknifty_call_strike_1sd = math.ceil(banknifty_sd1_upper / 100) * 100
#         banknifty_put_strike_1sd = math.floor(banknifty_sd1_lower / 100) * 100
#         banknifty_call_strike_2sd = math.ceil(banknifty_sd2_upper / 100) * 100
#         banknifty_put_strike_2sd = math.floor(banknifty_sd2_lower / 100) * 100
#         banknifty_instruments_to_fetch = [
#             next((inst for inst in nfo_instruments if inst['name'] == 'BANKNIFTY' and inst['strike'] == s and inst['instrument_type'] == t and inst['expiry'] == banknifty_monthly_expiry), None)
#             for s, t in [(banknifty_call_strike_1sd, 'CE'), (banknifty_put_strike_1sd, 'PE'), (banknifty_call_strike_2sd, 'CE'), (banknifty_put_strike_2sd, 'PE')]
#         ]
#         banknifty_premiums = {}
#         if any(banknifty_instruments_to_fetch):
#             banknifty_premiums = kite.ltp([f"NFO:{inst['tradingsymbol']}" for inst in banknifty_instruments_to_fetch if inst])
#         banknifty_data = {
#             'spot': banknifty_spot, 'daily_vol': daily_volatility_pct,
#             'weekly_vol': weekly_volatility_pct, 'monthly_vol': monthly_volatility_pct,
#             'sd1_upper': banknifty_sd1_upper, 'sd1_lower': banknifty_sd1_lower,
#             'sd2_upper': banknifty_sd2_upper, 'sd2_lower': banknifty_sd2_lower,
#             'sd3_upper': banknifty_sd3_upper, 'sd3_lower': banknifty_sd3_lower,
#             'sd1_call_strike': banknifty_call_strike_1sd, 'sd1_put_strike': banknifty_put_strike_1sd,
#             'sd2_call_strike': banknifty_call_strike_2sd, 'sd2_put_strike': banknifty_put_strike_2sd,
#             'sd1_call_ltp': banknifty_premiums.get(f"NFO:{banknifty_instruments_to_fetch[0]['tradingsymbol']}", {}).get('last_price', 0) if banknifty_instruments_to_fetch[0] else 0,
#             'sd1_put_ltp': banknifty_premiums.get(f"NFO:{banknifty_instruments_to_fetch[1]['tradingsymbol']}", {}).get('last_price', 0) if banknifty_instruments_to_fetch[1] else 0,
#             'sd2_call_ltp': banknifty_premiums.get(f"NFO:{banknifty_instruments_to_fetch[2]['tradingsymbol']}", {}).get('last_price', 0) if banknifty_instruments_to_fetch[2] else 0,
#             'sd2_put_ltp': banknifty_premiums.get(f"NFO:{banknifty_instruments_to_fetch[3]['tradingsymbol']}", {}).get('last_price', 0) if banknifty_instruments_to_fetch[3] else 0,
#         }
#         context = {
#             'nifty': nifty_data,
#             'banknifty': banknifty_data,
#             'india_vix': india_vix,
#             'adjusted_vix': adjusted_vix,
#             'custom_vix': custom_vix or adjusted_vix
#         }
#         user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
#         is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
#         template_name = 'trading/volatility_dashboard_mobile.html' if is_mobile else 'trading/volatility_dashboard.html'
#         return render(request, template_name, context)
#     except Exception as e:
#         messages.error(request, f"Could not fetch volatility data: {e}")
#         logger.error(f"Volatility Dashboard Error: {e}", exc_info=True)
#         return render(request, 'trading/volatility_dashboard.html', context)

# @login_required
# def academy_view(request):
#     return render(request, 'trading/academy.html')

# @login_required
# def contact_view(request):
#     return render(request, 'trading/documentation/contact.html')

# def user_guide_view(request):
#     return render(request, 'trading/documentation/user_guide.html')

# def api_setup_guide_view(request):
#     return render(request, 'trading/documentation/api_setup_guide.html')
    
# @login_required
# def backtester_view(request):
#     if 'backtest_job_id' in request.session:
#         del request.session['backtest_job_id']
#     return render(request, 'trading/backtester.html')

# @login_required
# def stop_backtest_job(request, job_id):
#     if request.method == 'POST':
#         try:
#             redis_client.set(f"backtest_job:{job_id}:stop_flag", "1", ex=3600)
#             return JsonResponse({'status': 'ok', 'message': 'Stop signal sent.'})
#         except Exception as e:
#             return JsonResponse({'status': 'error', 'message': str(e)})
#     return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})


# @login_required
# def get_live_scanner_data(request):
#     data = {'gainers': [], 'losers': [], 'market_status': 'closed'}
#     try:
#         if redis_client:
#             data['market_status'] = 'open' if is_market_open() else 'closed'
#             scanner_data_raw = redis_client.get('live_scanner_results')
#             if scanner_data_raw:
#                 scanner_data = json.loads(scanner_data_raw)
#                 data['gainers'] = scanner_data.get('gainers', [])
#                 data['losers'] = scanner_data.get('losers', [])
#     except Exception as e:
#         logger.error(f"API Error fetching live scanner data from Redis: {e}")
#     return JsonResponse(data)

# @login_required
# def get_live_nifty50_data(request):
#     data = {'gainers': [], 'losers': [], 'market_status': 'closed'}
#     try:
#         if redis_client:
#             from .utils import is_market_open
#             data['market_status'] = 'open' if is_market_open() else 'closed'
#             gainers_raw = redis_client.get('nifty50_live_gainers')
#             losers_raw = redis_client.get('nifty50_live_losers')
#             data['gainers'] = json.loads(gainers_raw) if gainers_raw else []
#             data['losers'] = json.loads(losers_raw) if losers_raw else []
#     except Exception as e:
#         logger.error(f"API Error fetching live Nifty 50 data from Redis: {e}")
#     return JsonResponse(data)

# @login_required
# def get_nifty500_performance_data(request):
#     duration = request.GET.get('duration', '30')
#     data = {'top_gainers': [], 'top_losers': []}
#     try:
#         if redis_client:
#             gainers_key = f'nifty500_perf:{duration}d:gainers'
#             losers_key = f'nifty500_perf:{duration}d:losers'
#             gainers_raw = redis_client.get(gainers_key)
#             losers_raw = redis_client.get(losers_key)
#             data['top_gainers'] = json.loads(gainers_raw) if gainers_raw else []
#             data['top_losers'] = json.loads(losers_raw) if losers_raw else []
#     except Exception as e:
#         logger.error(f"API Error fetching Nifty 500 performance data from Redis: {e}")
#     return JsonResponse(data)

# @login_required
# def run_5ema_backtest_view(request):
#     """
#     Submits a new job to the Redis queue for the 5 EMA Crossover Backtester
#     and returns the job ID to the frontend.
#     """
#     if request.method == 'POST':
#         job_id = uuid.uuid4().hex
#         job_data = {
#             'type': '5ema_backtest',
#             'job_id': job_id,
#             'user_id': request.user.id
#         }
        
#         try:
#             redis_client.lpush('backtest_jobs', json.dumps(job_data))
#             request.session['backtest_job_id'] = job_id
#             return JsonResponse({'status': 'ok', 'job_id': job_id})
#         except Exception as e:
#             return JsonResponse({'status': 'error', 'message': str(e)})
#     return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})

# @login_required
# def check_backtest_status(request, job_id):
#     status_data = {'status': 'not_found', 'progress': 0}
#     try:
#         if redis_client:
#             status_raw = redis_client.get(f"backtest_job:{job_id}:status")
#             if status_raw:
#                 status_data = json.loads(status_raw)
#     except Exception as e:
#         logger.error(f"API Error checking backtest status: {e}")
#         status_data['status'] = f"Error: {e}"
#     return JsonResponse(status_data)

# @login_required
# def download_backtest_result(request, job_id):
#     try:
#         if redis_client:
#             result_raw = redis_client.get(f"backtest_job:{job_id}:result")
#             if result_raw:
#                 response = HttpResponse(result_raw, content_type='text/csv')
#                 response['Content-Disposition'] = f'attachment; filename="nifty50_intraday_backtest_{job_id[:8]}.csv"'
#                 return response
#     except Exception as e:
#         messages.error(request, f"Could not retrieve download: {e}")
#     return redirect('backtester')

# def custom_solutions_view(request):
#     storage = get_messages(request)
#     for message in storage:
#         pass
#     storage.used = True
#     form = CustomAlgoInquiryForm()
#     return render(request, 'trading/custom_algotrading_service_page.html', {'form': form})

# def submit_inquiry_view(request):
#     storage = get_messages(request)
#     for message in storage:
#         pass
#     storage.used = True
#     if request.method == 'POST':
#         form = CustomAlgoInquiryForm(request.POST)
#         if form.is_valid():
#             form.save()
#             messages.success(request, "Thank you for your inquiry! We will get back to you shortly.")
#             return redirect('custom_solutions')
#         else:
#             messages.error(request, "There was an error with your submission. Please check the form and try again.")
#             return render(request, 'trading/custom_algotrading_service_page.html', {'form': form})
#     return redirect('custom_solutions')

# @login_required
# def place_basket_order(request):
#     if not is_market_open():
#         messages.error(request, "Market is closed. Basket orders can only be placed during market hours.")
#         return redirect('volatility_dashboard')
#     if request.method == 'POST':
#         instrument_name = request.POST.get('instrument_name')
#         lots = int(request.POST.get('lots', 1))
#         call_strike = float(request.POST.get('call_strike'))
#         put_strike = float(request.POST.get('put_strike'))
#         primary_account = Account.objects.filter(user=request.user, is_master=True).first()
#         if not primary_account or not primary_account.access_token:
#             messages.error(request, "Your primary account is not connected.")
#             return redirect('volatility_dashboard')
#         kite = get_kite(primary_account)
#         trade_group_id = uuid.uuid4().hex
#         order_logger.info(f"BASKET ORDER: Initiating for {instrument_name} with group ID {trade_group_id}")
#         try:
#             instruments = kite.instruments("NFO")
#             today = date.today()
#             if instrument_name == 'NIFTY':
#                 expiry = min(inst['expiry'] for inst in instruments if inst['name'] == 'NIFTY' and inst['expiry'] >= today)
#             elif instrument_name == 'BANKNIFTY':
#                 expiry = get_last_thursday_of_month(today.year, today.month)
#             else:
#                 raise Exception(f"Unsupported instrument for basket order: {instrument_name}")
#             order_logger.info(f"BASKET ORDER: Determined expiry for {instrument_name} as {expiry}")
#             call_instrument = next((inst for inst in instruments if inst['name'] == instrument_name and inst['strike'] == call_strike and inst['instrument_type'] == 'CE' and inst['expiry'] == expiry), None)
#             put_instrument = next((inst for inst in instruments if inst['name'] == instrument_name and inst['strike'] == put_strike and inst['instrument_type'] == 'PE' and inst['expiry'] == expiry), None)
#             if not call_instrument or not put_instrument:
#                 raise Exception("Could not find one or both instruments for the basket.")
#             call_order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR,
#                 exchange=kite.EXCHANGE_NFO,
#                 tradingsymbol=call_instrument['tradingsymbol'],
#                 transaction_type=kite.TRANSACTION_TYPE_SELL,
#                 quantity=lots * call_instrument['lot_size'],
#                 product=kite.PRODUCT_NRML,
#                 order_type=kite.ORDER_TYPE_MARKET
#             )
#             order_logger.info(f"BASKET ORDER: Placed SELL order for {call_instrument['tradingsymbol']}, Order ID: {call_order_id}")
#             Trade.objects.create(
#                 account=primary_account,
#                 symbol=call_instrument['tradingsymbol'],
#                 transaction_type=kite.TRANSACTION_TYPE_SELL,
#                 trade_type='OPTION',
#                 quantity=lots * call_instrument['lot_size'],
#                 status='PENDING_ENTRY',
#                 entry_order_id=call_order_id,
#                 trade_group_id=trade_group_id
#             )
#             put_order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR,
#                 exchange=kite.EXCHANGE_NFO,
#                 tradingsymbol=put_instrument['tradingsymbol'],
#                 transaction_type=kite.TRANSACTION_TYPE_SELL,
#                 quantity=lots * put_instrument['lot_size'],
#                 product=kite.PRODUCT_NRML,
#                 order_type=kite.ORDER_TYPE_MARKET
#             )
#             order_logger.info(f"BASKET ORDER: Placed SELL order for {put_instrument['tradingsymbol']}, Order ID: {put_order_id}")
#             Trade.objects.create(
#                 account=primary_account,
#                 symbol=put_instrument['tradingsymbol'],
#                 transaction_type=kite.TRANSACTION_TYPE_SELL,
#                 trade_type='OPTION',
#                 quantity=lots * put_instrument['lot_size'],
#                 status='PENDING_ENTRY',
#                 entry_order_id=put_order_id,
#                 trade_group_id=trade_group_id
#             )
#             messages.success(request, f"Basket order for {instrument_name} placed successfully!")
#         except Exception as e:
#             messages.error(request, f"Error placing basket order: {e}")
#             order_logger.error(f"BASKET ORDER FAILED: {e}", exc_info=True)
#             return redirect('volatility_dashboard')
#     return redirect('dashboard')

# @login_required
# def place_manual_fo_trade(request):
#     if request.method == 'POST':
#         symbol = request.POST.get('symbol')
#         trade_type = request.POST.get('trade_type')
#         option_type = request.POST.get('option_type', '')
#         user = request.user
#         if not is_market_open():
#             messages.error(request, "Market is closed. Cannot place manual trades.")
#             return redirect('fo_dashboard')
#         primary_account = Account.objects.filter(user=user, is_master=True).first()
#         if not primary_account or not primary_account.access_token:
#             messages.error(request, "Primary trading account not connected.")
#             return redirect('fo_dashboard')
#         kite = get_kite(primary_account)
#         try:
#             if trade_type == 'FUTURE':
#                 instruments = kite.instruments("NFO")
#                 today = date.today()
#                 future_instruments = [inst for inst in instruments if inst['name'] == symbol and inst['instrument_type'] == 'FUT' and inst['expiry'] >= today]
#                 if not future_instruments:
#                     raise Exception(f"No future contracts found for {symbol}.")
#                 future_instruments.sort(key=lambda x: x['expiry'])
#                 future_contract = future_instruments[0]
#                 ltp_data = kite.ltp(f"NFO:{future_contract['tradingsymbol']}")
#                 ltp = ltp_data[f"NFO:{future_contract['tradingsymbol']}"]["last_price"]
#                 quantity = future_contract['lot_size'] * primary_account.manual_option_lots
#                 order_id = kite.place_order(
#                     variety=kite.VARIETY_REGULAR,
#                     exchange=kite.EXCHANGE_NFO,
#                     tradingsymbol=future_contract['tradingsymbol'],
#                     transaction_type=request.POST.get('transaction_type'),
#                     quantity=quantity,
#                     product=kite.PRODUCT_MIS,
#                     order_type=kite.ORDER_TYPE_MARKET
#                 )
#                 AlgoTrade.objects.create(
#                     account=primary_account,
#                     symbol=future_contract['tradingsymbol'],
#                     transaction_type=request.POST.get('transaction_type'),
#                     trade_type='FUTURE',
#                     quantity=quantity,
#                     entry_order_id=order_id,
#                     status='PENDING_ENTRY',
#                     entry_price=ltp,
#                     trade_group_id=uuid.uuid4().hex
#                 )
#                 messages.success(request, f"Future {request.POST.get('transaction_type')} order for {symbol} placed successfully!")
#             elif trade_type == 'OPTION':
#                 stock_ltp_data = kite.ltp(f"NSE:{symbol}")
#                 stock_ltp = stock_ltp_data[f"NSE:{symbol}"]["last_price"]
#                 option_symbol, _, lot_size = find_best_option_contract(
#                     primary_account,
#                     symbol,
#                     stock_ltp,
#                     option_type,
#                     primary_account.manual_option_strike_percentage
#                 )
#                 if not option_symbol:
#                     raise Exception(f"Could not find a suitable option contract for {symbol} {option_type}.")
#                 option_ltp_data = kite.ltp(f"NFO:{option_symbol}")
#                 option_ltp = option_ltp_data[f"NFO:{option_symbol}"]["last_price"]
#                 if option_ltp <= 0:
#                     raise Exception(f"Option {option_symbol} is illiquid.")
#                 quantity = primary_account.manual_option_lots * lot_size
#                 transaction_type_from_form = request.POST.get('transaction_type')
#                 order_id, final_status, avg_price, msg = place_option_order_with_retry(
#                     kite,
#                     tradingsymbol=option_symbol,
#                     quantity=quantity,
#                     transaction_type=transaction_type_from_form,
#                     product_type=kite.PRODUCT_MIS
#                 )
#                 if final_status == 'COMPLETE':
#                     AlgoTrade.objects.create(
#                         account=primary_account,
#                         symbol=option_symbol,
#                         transaction_type=transaction_type_from_form,
#                         trade_type='OPTION',
#                         quantity=quantity,
#                         entry_order_id=order_id,
#                         status='OPEN',
#                         entry_price=avg_price,
#                         trade_group_id=uuid.uuid4().hex
#                     )
#                     messages.success(request, f"Option {transaction_type_from_form} order for {option_symbol} executed.")
#                 else:
#                     raise Exception(f"Order failed: {msg}")
#         except Exception as e:
#             messages.error(request, f"Error placing trade: {e}")
#             logger.error(f"Manual F&O Trade Failed: {e}", exc_info=True)
#         return redirect('fo_dashboard')


# def fo_dashboard(request, extra_path=None):
#     context = {}
#     return render(request, 'trading/fo_dashboard.html', context)

# @csrf_exempt
# def get_fo_dashboard_data(request):
#     data = {
#         'top_sectors': [],
#         'bottom_sectors': [],
#         'fno_gainers': [],
#         'fno_losers': []
#     }
    
#     # Helper to fix key names from websockets.py output (assuming it uses 'day_open'/'day_high'/'day_low' 
#     # for compatibility with other trading engines, while the frontend expects 'open'/'high'/'low').
#     def _normalize_stock_keys(stock_list):
#         """Remaps 'day_open', 'day_high', 'day_low' to 'open', 'high', 'low'."""
#         if not stock_list:
#             return []
        
#         normalized_list = []
#         for stock in stock_list:
#             normalized_stock = stock.copy()
            
#             # Use .pop() to move the value and remove the old key efficiently
#             if 'day_open' in normalized_stock:
#                 normalized_stock['open'] = normalized_stock.pop('day_open')
#             if 'day_high' in normalized_stock:
#                 normalized_stock['high'] = normalized_stock.pop('day_high')
#             if 'day_low' in normalized_stock:
#                 normalized_stock['low'] = normalized_stock.pop('day_low')
            
#             normalized_list.append(normalized_stock)
#         return normalized_list
    
#     try:
#         if redis_client:
#             top_sectors_raw = redis_client.get('top_sectors')
#             bottom_sectors_raw = redis_client.get('bottom_sectors')
#             fno_gainers_raw = redis_client.get('fno_gainers')
#             fno_losers_raw = redis_client.get('fno_losers')
            
#             if top_sectors_raw and bottom_sectors_raw and fno_gainers_raw and fno_losers_raw:
#                 data['top_sectors'] = json.loads(top_sectors_raw)
#                 data['bottom_sectors'] = json.loads(bottom_sectors_raw)
                
#                 raw_gainers = json.loads(fno_gainers_raw)
#                 raw_losers = json.loads(fno_losers_raw)

#                 # APPLY KEY NORMALIZATION HERE
#                 data['fno_gainers'] = _normalize_stock_keys(raw_gainers)
#                 data['fno_losers'] = _normalize_stock_keys(raw_losers)
                
#                 logger.info("F&O dashboard data fetched and normalized from Redis cache.")
#                 return JsonResponse(data)
                
#         logger.warning("Redis cache is empty or unavailable. Falling back to database query.")
#         latest_timestamp = CandleStick.objects.aggregate(Max('timestamp'))['timestamp__max']
#         if not latest_timestamp:
#             return JsonResponse(data)
            
#         latest_candles = CandleStick.objects.filter(timestamp=latest_timestamp)
#         all_stocks_data = []
#         for candle in latest_candles:
#             if candle.open and candle.open != 0:
#                 change_pct = ((candle.close - candle.open) / candle.open) * 100
#             else:
#                 change_pct = 0
#             # NOTE: DB data already uses the correct keys ('open', 'high', 'low')
#             stock_info = {
#                 'symbol': candle.symbol,
#                 'price': candle.close,
#                 'open': candle.open,
#                 'high': candle.high,
#                 'low': candle.low,
#                 'change': change_pct
#             }
#             all_stocks_data.append(stock_info)
            
#         fno_gainers = [
#             s for s in all_stocks_data
#             if s['symbol'] in settings.SIMULATION_FNO_STOCKS and s['change'] >= 0
#         ]
#         fno_losers = [
#             s for s in all_stocks_data
#             if s['symbol'] in settings.SIMULATION_FNO_STOCKS and s['change'] < 0
#         ]
#         fno_gainers.sort(key=lambda x: x['change'], reverse=True)
#         fno_losers.sort(key=lambda x: x['change'])
        
#         data['fno_gainers'] = fno_gainers[:10]
#         data['fno_losers'] = fno_losers[:10]
        
#         top_sectors_raw = redis_client.get('top_sectors')
#         bottom_sectors_raw = redis_client.get('bottom_sectors')
#         if top_sectors_raw:
#             data['top_sectors'] = json.loads(top_sectors_raw)
#         if bottom_sectors_raw:
#             data['bottom_sectors'] = json.loads(bottom_sectors_raw)
            
#     except Exception as e:
#         logger.error(f"Error fetching F&O dashboard data: {e}", exc_info=True)
#         return JsonResponse(data)
        
#     return JsonResponse(data)




# try:
#     # Use the BTST stock universe from settings.py
#     BTST_STOCK_UNIVERSE = settings.BTST_STOCK_UNIVERSE
# except AttributeError:
#     # Fallback list if the setting is not found
#     BTST_STOCK_UNIVERSE = [
#         'TCS', 'INFY', 'HCLTECH', 'WIPRO', 'RELIANCE', 'HDFCBANK',
#         'ICICIBANK', 'HDFC', 'BAJFINANCE', 'LT', 'ITC', 'TITAN'
#     ]

# @login_required
# @user_passes_test(is_superuser_only)
# def btst_dashboard_view(request):
#     logger.info(f"BTST: Superuser {request.user.username} is accessing the BTST dashboard.")
#     try:
#         batches = UserBatch.objects.all().prefetch_related('members__profile')
#         context = {
#             'batches': batches,
#             'all_users': User.objects.filter(is_superuser=False).select_related('profile'),
#             'stock_universe': sorted(BTST_STOCK_UNIVERSE),
#             'btst_settings_form': BTSTSettingsForm(instance=request.user.accounts.first()),
#         }
#         return render(request, 'trading/btst_dashboard.html', context)
#     except Exception as e:
#         logger.error(f"BTST: Error rendering dashboard for superuser: {e}", exc_info=True)
#         messages.error(request, "Failed to load the BTST dashboard. Please check the logs.")
#         return redirect('dashboard')


# @login_required
# @user_passes_test(is_superuser_only)
# @require_http_methods(["GET"])
# def btst_search_symbols(request):
#     query = request.GET.get('query', '').upper()
#     logger.info(f"BTST: Superuser searching for symbols with query: '{query}'.")
    
#     if len(query) < 2:
#         return JsonResponse({'symbols': []})

#     try:
#         watchlist_obj, created = BTSTWatchlist.objects.get_or_create(user=request.user)
#         current_watchlist = set(watchlist_obj.symbols)
#         matching_symbols=current_watchlist
#         instrument_map = get_instrument_map_from_cache()
        
#         all_symbols = set(BTST_STOCK_UNIVERSE)
        
#         if instrument_map:
#             for token, data in instrument_map.items():
#                 if data.get('exchange') == 'NSE' and 'symbol' in data:
#                     all_symbols.add(data['symbol'])
        
#         matching_symbols = [
#             s for s in sorted(list(all_symbols))
#             if s.startswith(query) and s not in current_watchlist
#         ]
        
#         return JsonResponse({'symbols': matching_symbols})
#     except Exception as e:
#         logger.error(f"BTST: Error searching for symbols: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'Failed to search for symbols.'}, status=500)

# @login_required
# @user_passes_test(is_superuser_only)
# @require_http_methods(["GET", "POST", "DELETE"])
# def btst_watchlist_api(request):
#     try:
#         watchlist_obj, created = BTSTWatchlist.objects.get_or_create(user=request.user)

#         if request.method == "GET":
#             return JsonResponse({'watchlist': watchlist_obj.symbols})

#         elif request.method == "POST":
#             data = json.loads(request.body)
#             symbol = data.get('symbol', '').upper().strip()
#             if not symbol:
#                 return JsonResponse({'status': 'error', 'message': 'Symbol not provided.'}, status=400)
            
#             if symbol not in BTST_STOCK_UNIVERSE:
#                 return JsonResponse({'status': 'error', 'message': f'Symbol "{symbol}" is not in the BTST universe.'}, status=400)
                
#             if symbol in watchlist_obj.symbols:
#                 return JsonResponse({'status': 'warning', 'message': f'{symbol} is already in the watchlist.'}, status=200)

#             watchlist_obj.symbols.append(symbol)
#             watchlist_obj.save()
#             logger.info(f"BTST: Superuser {request.user.username} added {symbol} to watchlist.")
#             return JsonResponse({'status': 'success', 'message': f'{symbol} added to watchlist.'}, status=201)

#         elif request.method == "DELETE":
#             data = json.loads(request.body)
#             symbol = data.get('symbol', '').upper().strip()
#             if not symbol:
#                 return JsonResponse({'status': 'error', 'message': 'Symbol not provided.'}, status=400)
            
#             if symbol in watchlist_obj.symbols:
#                 watchlist_obj.symbols.remove(symbol)
#                 watchlist_obj.save()
#                 logger.info(f"BTST: Superuser {request.user.username} removed {symbol} from watchlist.")
#                 return JsonResponse({'status': 'success', 'message': f'{symbol} removed from watchlist.'}, status=200)
#             else:
#                 return JsonResponse({'status': 'warning', 'message': f'{symbol} is not in the watchlist.'}, status=404)
    
#     except json.JSONDecodeError:
#         return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
#     except Exception as e:
#         logger.error(f"BTST: API error - {request.method} request failed: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)

# @login_required
# @user_passes_test(is_superuser_only)
# @require_http_methods(["GET", "POST", "DELETE"])
# def btst_manage_batches(request, batch_id=None):
#     if request.method == "GET":
#         try:
#             batches = UserBatch.objects.all().prefetch_related('members').values('id', 'name', 'members__username', 'members__id')
#             batches_data = {}
#             for batch in batches:
#                 batch_id = batch['id']
#                 if batch_id not in batches_data:
#                     batches_data[batch_id] = {
#                         'id': batch_id,
#                         'name': batch['name'],
#                         'members': []
#                     }
#                 if batch['members__id']:
#                     batches_data[batch_id]['members'].append({
#                         'id': batch['members__id'],
#                         'username': batch['members__username']
#                     })
#             return JsonResponse({'batches': list(batches_data.values())})
#         except Exception as e:
#             logger.error(f"BTST: Error fetching batches: {e}", exc_info=True)
#             return JsonResponse({'status': 'error', 'message': 'Failed to fetch batches.'}, status=500)

#     elif request.method == "POST":
#         try:
#             data = json.loads(request.body)
#             name = data.get('name', '').strip()
#             if not name:
#                 return JsonResponse({'status': 'error', 'message': 'Batch name cannot be empty.'}, status=400)
            
#             if UserBatch.objects.filter(name=name).exists():
#                 return JsonResponse({'status': 'error', 'message': f'A batch named "{name}" already exists.'}, status=409)

#             new_batch = UserBatch.objects.create(name=name)
#             logger.info(f"BTST: Superuser {request.user.username} created a new batch: {new_batch.name}")
#             return JsonResponse({'status': 'success', 'message': f'Batch "{name}" created successfully.', 'id': new_batch.id}, status=201)
        
#         except json.JSONDecodeError:
#             return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
#         except Exception as e:
#             logger.error(f"BTST: Error creating new batch: {e}", exc_info=True)
#             return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)
    
#     elif request.method == "DELETE":
#         try:
#             if not batch_id:
#                 return JsonResponse({'status': 'error', 'message': 'Batch ID is required for deletion.'}, status=400)
                
#             batch = get_object_or_404(UserBatch, id=batch_id)
#             batch_name = batch.name
#             batch.delete()
#             logger.info(f"BTST: Superuser {request.user.username} deleted batch: {batch_name}")
#             return JsonResponse({'status': 'success', 'message': f'Batch "{batch_name}" deleted successfully.'}, status=200)
        
#         except Exception as e:
#             logger.error(f"BTST: Error deleting batch {batch_id}: {e}", exc_info=True)
#             return JsonResponse({'status': 'error', 'message': 'An internal server error occurred during deletion.'}, status=500)

# @login_required
# @user_passes_test(is_superuser_only)
# @require_POST
# def btst_add_member_to_batch(request):
#     try:
#         data = json.loads(request.body)
#         batch_id = data.get('batch_id')
#         user_id = data.get('user_id')

#         if not batch_id or not user_id:
#             return JsonResponse({'status': 'error', 'message': 'Batch ID and User ID are required.'}, status=400)

#         batch = get_object_or_404(UserBatch, id=batch_id)
#         user = get_object_or_404(User, id=user_id)
        
#         if batch.members.filter(id=user_id).exists():
#             return JsonResponse({'status': 'warning', 'message': f'User {user.username} is already a member of this batch.'}, status=200)

#         batch.members.add(user)
#         logger.info(f"BTST: Added user {user.username} to batch {batch.name}")
#         return JsonResponse({'status': 'success', 'message': f'User {user.username} added to batch {batch.name}.'}, status=200)

#     except json.JSONDecodeError:
#         return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
#     except Exception as e:
#         logger.error(f"BTST: Error adding member to batch: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)
        
# @login_required
# @user_passes_test(is_superuser_only)
# @require_POST
# def btst_remove_member_from_batch(request):
#     try:
#         data = json.loads(request.body)
#         batch_id = data.get('batch_id')
#         user_id = data.get('user_id')
        
#         if not batch_id or not user_id:
#             return JsonResponse({'status': 'error', 'message': 'Batch ID and User ID are required.'}, status=400)
            
#         batch = get_object_or_404(UserBatch, id=batch_id)
#         user = get_object_or_404(User, id=user_id)
        
#         batch.members.remove(user)
#         logger.info(f"BTST: Removed user {user.username} from batch {batch.name}")
#         return JsonResponse({'status': 'success', 'message': f'User {user.username} removed from batch {batch.name}.'}, status=200)

#     except json.JSONDecodeError:
#         return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
#     except Exception as e:
#         logger.error(f"BTST: Error removing member from batch: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)


# @login_required
# @user_passes_test(is_superuser_only)
# @require_http_methods(["GET"])
# def get_all_regular_users(request):
#     try:
#         all_users = User.objects.filter(is_superuser=False).prefetch_related('btst_batches')
        
#         users_data = []
#         for user in all_users:
#             batches_list = [batch.name for batch in user.btst_batches.all()]
#             users_data.append({
#                 'id': user.id,
#                 'username': user.username,
#                 'batches': batches_list
#             })
            
#         return JsonResponse({'users': users_data})
#     except Exception as e:
#         logger.error(f"BTST: Error fetching regular users: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'Failed to fetch user list.'}, status=500)

# @login_required
# @user_passes_test(is_superuser_only)
# @require_POST
# def btst_deploy_trade(request):
#     data = json.loads(request.body)
#     symbol = data.get('symbol')
#     batch_id = data.get('batch_id')
    
#     if not symbol or not batch_id:
#         return JsonResponse({'status': 'error', 'message': 'Symbol and Batch ID are required.'}, status=400)
    
#     try:
#         batch = get_object_or_404(UserBatch, id=batch_id)
#         batch_members_accounts = Account.objects.filter(user__in=batch.members.all(), is_btst_active=True, access_token__isnull=False)

#         if not batch_members_accounts.exists():
#             return JsonResponse({'status': 'error', 'message': 'No active BTST users in this batch.'}, status=404)
        
#         success_list, error_list = [], []
        
#         for account in batch_members_accounts:
#             trade = None # Initialize trade variable
#             try:
#                 kite_client = get_kite(account)
                
#                 ltp_data = kite_client.ltp(f"NSE:{symbol}")
#                 ltp = ltp_data.get(f"NSE:{symbol}", {}).get('last_price')
#                 if not ltp:
#                     raise Exception("Could not fetch live price for symbol.")

#                 trade_capital = account.btst_capital or 0
#                 quantity = math.floor(trade_capital / ltp)
                
#                 if quantity == 0:
#                     raise Exception("Insufficient capital for BTST trade.")
                
#                 # Step 1: Create a database record with a PENDING_ORDER status
#                 with transaction.atomic():
#                     trade = BTSTTrade.objects.create(
#                         account=account,
#                         symbol=symbol,
#                         transaction_type='BUY',
#                         quantity=quantity,
#                         status='PENDING_ORDER',
#                         batch=batch
#                     )
#                     logger.info(f"BTST: Placing order for {account.user.username} qty={quantity} symbol={symbol} (trade_id={trade.id})")

#                     # Step 2: Place the external order
#                     order_id = kite_client.place_order(
#                         variety=kite_client.VARIETY_REGULAR,
#                         exchange=kite_client.EXCHANGE_NSE,
#                         tradingsymbol=symbol,
#                         transaction_type=kite_client.TRANSACTION_TYPE_BUY,
#                         quantity=quantity,
#                         product=kite_client.PRODUCT_CNC,
#                         order_type=kite_client.ORDER_TYPE_MARKET
#                     )

#                     # Step 3: Update the trade record with the order ID and new status
#                     trade.entry_order_id = order_id
#                     trade.status = 'PENDING_ENTRY'
#                     trade.save(update_fields=['entry_order_id', 'status'])
                
#                 logger.info(f"BTST: Order placed for {account.user.username}. order_id={order_id}, trade_id={trade.id}")
#                 success_list.append(f"Trade for {account.user.username} placed. Order ID: {order_id}")

#             except Exception as e:
#                 # If an error occurs, try to update the trade status to FAILED
#                 try:
#                     if trade and trade.id:
#                         trade.status = 'FAILED'
#                         trade.save(update_fields=['status'])
#                 except Exception:
#                     logger.exception("Failed to update trade status to FAILED")

#                 error_list.append(f"Failed for {account.user.username}: {e}")
#                 logger.exception(f"BTST: Error while placing trade for {account.user.username}: {e}")
        
#         message = f"BTST Deploy for {symbol} to batch {batch.name} complete. Successes: {len(success_list)}, Failures: {len(error_list)}."
#         logger.info(f"BTST: {message}")
        
#         if error_list:
#             return JsonResponse({'status': 'partial_success', 'message': message, 'errors': error_list}, status=207)
#         return JsonResponse({'status': 'ok', 'message': message})

#     except Exception as e:
#         logger.error(f"BTST: Critical error during trade deployment: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'Internal server error during trade deployment.'}, status=500)


# @login_required
# @user_passes_test(is_superuser_only)
# @require_POST
# def btst_square_off_trade(request):
#     data = json.loads(request.body)
#     trade_id = data.get('trade_id')

#     if not trade_id:
#         return JsonResponse({'status': 'error', 'message': 'Trade ID is required.'}, status=400)
    
#     try:
#         trade = get_object_or_404(BTSTTrade, id=trade_id)
        
#         if trade.status != 'OPEN':
#              return JsonResponse({'status': 'warning', 'message': f'Trade {trade.id} is not open and cannot be squared off.'}, status=200)

#         kite_client = get_kite(trade.account)
#         if not kite_client:
#             raise Exception(f"Account for {trade.account.user.username} not connected.")

#         order_id = kite_client.place_order(
#             variety=kite_client.VARIETY_REGULAR,
#             exchange=kite_client.EXCHANGE_NSE,
#             tradingsymbol=trade.symbol,
#             transaction_type=kite_client.TRANSACTION_TYPE_SELL,
#             quantity=trade.filled_quantity,
#             product=kite_client.PRODUCT_CNC,
#             order_type=kite_client.ORDER_TYPE_MARKET
#         )
        
#         with transaction.atomic():
#             trade.status = 'PENDING_EXIT'
#             trade.exit_order_id = order_id
#             trade.save()
        
#         message = f"Square off order for trade {trade.id} placed successfully. Order ID: {order_id}."
#         logger.info(f"BTST: {message}")
#         return JsonResponse({'status': 'ok', 'message': message})

#     except Exception as e:
#         logger.error(f"BTST: Critical error during individual square off: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'Internal server error during square off.'}, status=500)


# @login_required
# @user_passes_test(is_superuser_only)
# @require_POST
# def btst_square_off_all_symbol_trades(request):
#     data = json.loads(request.body)
#     symbol = data.get('symbol')

#     if not symbol:
#         return JsonResponse({'status': 'error', 'message': 'Symbol is required.'}, status=400)
    
#     try:
#         trades_to_close = BTSTTrade.objects.filter(symbol=symbol, status='OPEN')
        
#         if not trades_to_close.exists():
#             return JsonResponse({'status': 'ok', 'message': f'No open BTST positions for {symbol}.'})

#         success_count, error_list = 0, []
        
#         for trade in trades_to_close:
#             try:
#                 kite_client = get_kite(trade.account)
#                 if not kite_client:
#                     raise Exception(f"Account for {trade.account.user.username} not connected.")

#                 order_id = kite_client.place_order(
#                     variety=kite_client.VARIETY_REGULAR,
#                     exchange=kite_client.EXCHANGE_NSE,
#                     tradingsymbol=trade.symbol,
#                     transaction_type=kite_client.TRANSACTION_TYPE_SELL,
#                     quantity=trade.filled_quantity,
#                     product=kite_client.PRODUCT_CNC,
#                     order_type=kite_client.ORDER_TYPE_MARKET
#                 )
                
#                 with transaction.atomic():
#                     trade.status = 'PENDING_EXIT'
#                     trade.exit_order_id = order_id
#                     trade.save()
                
#                 success_count += 1
#             except Exception as e:
#                 error_list.append(f"Failed for user {trade.account.user.username}, trade {trade.id}: {e}")
        
#         message = f"Bulk square off for {symbol} complete. Successes: {success_count}, Failures: {len(error_list)}."
#         logger.info(f"BTST: {message}")

#         if error_list:
#             return JsonResponse({'status': 'partial_success', 'message': message, 'errors': error_list}, status=207)
#         return JsonResponse({'status': 'ok', 'message': message})

#     except Exception as e:
#         logger.error(f"BTST: Critical error during bulk square off: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'Internal server error during bulk square off.'}, status=500)


# @login_required
# @user_passes_test(is_superuser_only)
# @require_http_methods(["GET"])
# def btst_get_open_positions(request):
#     try:
#         # Fetch trades that are either pending entry or open
#         open_positions = BTSTTrade.objects.filter(status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT']).values(
#             'id', 'symbol', 'quantity', 'filled_quantity', 'entry_price', 'status', 'batch_id', 'batch__name', 'entry_time'
#         )
#         return JsonResponse({'trades': list(open_positions)})
#     except Exception as e:
#         logger.error(f"BTST: Error fetching open positions: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'Failed to fetch open positions.'}, status=500)

# def reconcile_btst_trades_command():
#     logger.info("Starting BTST trade reconciliation...")

#     # Reconciliation for Pending Entries
#     pending_entries = BTSTTrade.objects.filter(status='PENDING_ENTRY')
#     for trade in pending_entries:
#         kite_client = None # Initialize client outside try block
#         try:
#             kite_client = get_kite(trade.account)
#             if not kite_client:
#                 logger.error(f"Kite client not initialized for user {trade.account.user.username}. Skipping entry reconciliation.")
#                 continue
            
#             trade_reconciled = False
            
#             # Use a retry loop to handle API latency
#             for i in range(3): # Attempt up to 3 times
#                 try:
#                     positions_data = kite_client.positions()
#                     intraday_positions = positions_data.get('day', [])
#                     net_positions = positions_data.get('net', [])

#                     all_positions = intraday_positions + net_positions
                    
#                     logger.info(f"Attempt {i+1} for trade {trade.id}: Checking for symbol {trade.symbol} in positions and holdings...")
                    
#                     for position in all_positions:
#                         if (position.get('tradingsymbol') == trade.symbol and 
#                             position.get('quantity') == trade.quantity):
                            
#                             trade.status = 'OPEN'
#                             trade.filled_quantity = position.get('quantity')
#                             trade.entry_price = position.get('average_price')
#                             trade.entry_time = timezone.now()
#                             trade.save()
#                             logger.info(f"SUCCESS: Trade {trade.id} reconciled. Found in positions. Status updated to OPEN.")
#                             trade_reconciled = True
#                             break # Exit inner position loop
                    
#                     if trade_reconciled:
#                         break # Exit retry loop
#                 except Exception as e:
#                     logger.warning(f"Reconciliation attempt {i+1} failed for trade {trade.id}: {e}. Retrying in 5 seconds...")
#                     time.sleep(5)
            
#             if trade_reconciled:
#                 continue

#             # Fallback: Check order history for a 'COMPLETE' status
#             try:
#                 order_data = kite_client.order_history(order_id=trade.entry_order_id)
#                 # Check if the last entry in the order history list is "COMPLETE"
#                 if order_data and order_data[-1].get('status') == 'COMPLETE':
#                     trade.status = 'OPEN'
#                     trade.filled_quantity = order_data[-1].get('filled_quantity')
#                     trade.entry_price = order_data[-1].get('average_price')
#                     trade.entry_time = timezone.now()
#                     trade.save()
#                     logger.info(f"SUCCESS: Trade {trade.id} reconciled via order history. Status updated to OPEN.")
#             except Exception as e:
#                  logger.error(f"Error checking order history for trade {trade.id}: {e}", exc_info=True)
                
#         except Exception as e:
#             logger.error(f"Critical error during reconciliation of entry trade {trade.id}: {e}", exc_info=True)

#     # Reconciliation for Pending Exits
#     pending_exits = BTSTTrade.objects.filter(status='PENDING_EXIT')
#     for trade in pending_exits:
#         try:
#             kite_client = get_kite(trade.account)
#             if not kite_client:
#                 logger.error(f"Kite client not initialized for user {trade.account.user.username}. Skipping exit reconciliation.")
#                 continue

#             order_data = kite_client.order_history(order_id=trade.exit_order_id)
            
#             if not order_data:
#                 logger.warning(f"Exit Order ID {trade.exit_order_id} not found for user {trade.account.user.username}. Skipping.")
#                 continue

#             order_status = order_data[-1].get('status')
#             if order_status == 'COMPLETE':
#                 trade.status = 'CLOSED'
#                 trade.exit_price = order_data[-1].get('average_price')
#                 trade.exit_time = timezone.now()
#                 trade.save()
#                 logger.info(f"SUCCESS: Trade {trade.id} for {trade.symbol} successfully squared off and closed.")
#             elif order_status == 'REJECTED':
#                 trade.status = 'OPEN'
#                 trade.exit_order_id = None
#                 trade.save()
#                 logger.warning(f"WARNING: Exit order for trade {trade.id} was rejected. Status reverted to OPEN.")
#         except Exception as e:
#             logger.error(f"Error during reconciliation of exit trade {trade.id}: {e}", exc_info=True)

#     logger.info("BTST trade reconciliation complete.")
# @login_required
# def get_cb_trades_data(request):
#     """
#     Returns live data for open/pending CashBreakoutTrade positions, including P&L and R:R status.
#     Uses the raw database status code ('OPEN') for accurate frontend control checks.
#     """
#     data = {'open_trades': [], 'total_net_pnl': 0.0, 'total_realized_pnl': 0.0}
#     live_ohlc_data = {}
#     total_unrealized_pnl = 0.0

#     # 1. Safely retrieve the primary account ID for P&L key construction
#     primary_account = request.user.accounts.first()
#     if not primary_account:
#         return JsonResponse(data)

#     # 2. Fetch live LTP data from Redis
#     try:
#         if redis_client:
#             live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
            
#             today_str = datetime.now(IST).date().isoformat()
#             daily_pnl_key = f"cb_daily_realized_pnl:{primary_account.id}:{today_str}"
#             data['total_realized_pnl'] = float(redis_client.get(daily_pnl_key) or 0.0)

#     except Exception as e:
#         logger.error(f"CB API: Failed to load live OHLC or realized P&L data: {e}")
#         # Processing continues even if Redis fails

#     # 3. Fetch active trades for the user
#     trades_qs = CashBreakoutTrade.objects.filter(
#         user=request.user, 
#         status__in=['PENDING_ENTRY', 'OPEN', 'PENDING_EXIT']
#     ).order_by('-entry_time')

#     # 4. Process each trade for current status, P&L, and R:R
#     for trade in trades_qs:
#         symbol = trade.symbol
#         # Ensure default values are used if fields are Null (e.g., if trade hasn't entered yet)
#         entry_price_val = trade.entry_price or 0.0
#         stop_level_val = trade.stop_level or 0.0

#         ltp = live_ohlc_data.get(symbol, {}).get('ltp', entry_price_val)
#         pnl = 0.0
#         current_rr = 0.0
        
#         # P&L Calculation is only valid if trade is OPEN and has an executed price/stop
#         if trade.status == 'OPEN' and entry_price_val and trade.quantity and stop_level_val:
#             pnl = (ltp - entry_price_val) * trade.quantity
#             total_unrealized_pnl += pnl

#             # R:R Calculation (Risk is Entry Price - Fixed Stop Level)
#             risk_per_share = entry_price_val - stop_level_val
#             if risk_per_share > 0:
#                 current_profit_per_share = ltp - entry_price_val
#                 current_rr = current_profit_per_share / risk_per_share
        
#         # Determine current R:R threshold state for notification
#         rr_status = ""
#         if current_rr >= 1.5:
#             rr_status = "1.50R"
#         elif current_rr >= 1.25:
#             rr_status = "1.25R"

#         data['open_trades'].append({
#             'id': trade.id,
#             'symbol': symbol,
#             'status': trade.status, # CRITICAL FIX: Use RAW status code ('OPEN', 'PENDING')
#             'status_display': trade.get_status_display(), # Use verbose status for display only
#             'quantity': trade.quantity,
#             'entry_price': trade.entry_price,
#             'stop_level': trade.stop_level,
#             'target_level': trade.target_level,
#             'ltp': ltp,
#             'pnl': round(pnl, 2),
#             'entry_time': trade.entry_time.astimezone(IST).strftime('%H:%M:%S') if trade.entry_time else 'N/A',
#             'current_rr': round(current_rr, 2),
#             'rr_status': rr_status, 
            
#             # CSL Settings
#             'is_cost_sl_enabled': trade.is_cost_sl_enabled,
#             'cost_sl_setting': trade.cost_sl_setting,
#             'csl_choices': CashBreakoutTrade.CSL_CHOICES,
#         })

#     data['total_net_pnl'] = round(data['total_realized_pnl'] + total_unrealized_pnl, 2)
#     return JsonResponse(data)


# @login_required
# @require_POST
# @transaction.atomic
# def square_off_cb_trade(request, trade_id):
#     """Initiates a market exit for a specific CashBreakoutTrade."""
#     try:
#         trade = get_object_or_404(CashBreakoutTrade, id=trade_id, user=request.user, status='OPEN')
        
#         # Check if the trade is already exiting via the monitor loop
#         if redis_client.sismember(CashBreakoutTrade.exiting_trades_set, trade.id):
#              return JsonResponse({'status': 'warning', 'message': 'Exit already in progress.'})

#         primary_account = trade.account
#         kite = get_kite(primary_account)

#         if not kite:
#             raise Exception("Account not connected.")

#         # This will call CashBreakoutClient.exit_trade indirectly (or need to replicate logic)
#         # Assuming the engine is running and managing state, we place the order directly.
        
#         exit_transaction_type = kite.TRANSACTION_TYPE_SELL 
        
#         order_id = kite.place_order(
#             variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#             tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#             quantity=trade.quantity, product=kite.PRODUCT_MIS,
#             order_type=kite.ORDER_TYPE_MARKET
#         )

#         trade.status = 'PENDING_EXIT'
#         trade.exit_order_id = order_id
#         trade.exit_reason = 'Manual Dashboard Exit'
#         trade.save()
        
#         # Update Redis set to ensure monitor/reconcile loops know this trade is pending exit
#         redis_client.sadd(CashBreakoutTrade.exiting_trades_set, trade.id)

#         logger.info(f"CB API: Manual EXIT placed for {trade.symbol}, ID: {trade.id}, Order: {order_id}")
        
#         return JsonResponse({'status': 'ok', 'message': f"Exit order placed for {trade.symbol}."})

#     except ObjectDoesNotExist:
#         return JsonResponse({'status': 'error', 'message': 'Trade not found or not open.'}, status=404)
#     except Exception as e:
#         logger.error(f"CB API: Manual square off failed for trade {trade_id}: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# @login_required
# @user_passes_test(is_superuser_only)
# @require_http_methods(["GET", "POST"])
# def btst_log_api(request):
#     if request.method == "POST":
#         try:
#             data = json.loads(request.body)
#             message = data.get('message')
#             status = data.get('status', 'info')
#             if message:
#                 BTSTLog.objects.create(message=message, status=status)
#                 return JsonResponse({'status': 'ok', 'message': 'Log saved successfully.'}, status=201)
#             return JsonResponse({'status': 'error', 'message': 'Message is required.'}, status=400)
#         except json.JSONDecodeError:
#             return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
#         except Exception as e:
#             logger.error(f"BTST: Failed to save log: {e}", exc_info=True)
#             return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)
            
#     elif request.method == "GET":
#         try:
#             logs = list(BTSTLog.objects.all().values('message', 'status', 'timestamp'))
#             # Format timestamp for better readability on the frontend
#             for log in logs:
#                 log['timestamp'] = log['timestamp'].isoformat()
#             return JsonResponse({'logs': logs})
#         except Exception as e:
#             logger.error(f"BTST: Failed to fetch logs: {e}", exc_info=True)
#             return JsonResponse({'status': 'error', 'message': 'Failed to fetch logs.'}, status=500)

# @login_required
# @require_POST
# def update_csl_settings(request, trade_id):
#     """
#     Updates the Cost SL settings for a specific CashBreakoutTrade.
#     Includes logging and detailed error messages for client-side diagnosis.
#     """
#     try:
#         # 1. Parse JSON data from the request body
#         try:
#             data = json.loads(request.body)
#         except json.JSONDecodeError:
#             logger.error("CB API: Invalid JSON received in CSL update request.")
#             return JsonResponse({'status': 'error', 'message': 'Invalid data format (Expected JSON).'}, status=400)

#         # 2. Retrieve the trade object using model .get to allow proper DoesNotExist handling
#         try:
#             trade = CashBreakoutTrade.objects.get(id=trade_id, user=request.user)
#         except CashBreakoutTrade.DoesNotExist:
#             error_msg = f'Trade {trade_id} not found for user {request.user.username}.'
#             logger.warning(f"CB API: {error_msg}")
#             return JsonResponse({'status': 'error', 'message': error_msg}, status=404)

#         # 3. Block if trade is not OPEN
#         if trade.status != 'OPEN':
#             message = f"CSL can only be managed for OPEN trades (Current Status: {trade.status})."
#             logger.warning("CB API: CSL attempted on non-OPEN trade %s. Status: %s", trade_id, trade.status)
#             return JsonResponse({'status': 'error', 'message': message}, status=400)
        
#         # 4. Initialize form with JSON data and instance
#         form = CashBreakoutTradeCSLForm(data, instance=trade)

#         if form.is_valid():
#             form.save()
            
#             # Log success to server
#             logger.info(
#                 "CB API SUCCESS: CSL updated for Trade %s. Enabled: %s, Setting: %s",
#                 trade_id, trade.is_cost_sl_enabled, trade.cost_sl_setting
#             )
            
#             return JsonResponse({
#                 'status': 'ok',
#                 'message': f'CSL updated to {trade.cost_sl_setting} (Enabled: {trade.is_cost_sl_enabled}).',
#                 'is_enabled': trade.is_cost_sl_enabled,
#                 'setting': trade.cost_sl_setting
#             })
#         else:
#             # Validation failed: Extract field errors for the client
#             error_messages = [f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()]
#             error_str = "Validation failed: " + "; ".join(error_messages)

#             logger.error("CB API FAILURE: CSL validation failed for trade %s. Errors: %s", trade_id, error_str)
#             return JsonResponse({'status': 'error', 'message': error_str, 'errors': dict(form.errors)}, status=400)

#     except Exception as e:
#         error_msg = f'Internal server error: {type(e).__name__} - {e}'
#         logger.critical(f"CB API: {error_msg}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': error_msg}, status=500)
# @login_required
# @user_passes_test(is_superuser_only)
# @require_http_methods(["POST"])
# def btst_run_reconciliation(request):
#     try:
#         reconcile_btst_trades_command()
#         return JsonResponse({'status': 'success', 'message': 'Reconciliation task triggered.'})
#     except Exception as e:
#         logger.error(f"BTST: Error manually running reconciliation: {e}", exc_info=True)
#         return JsonResponse({'status': 'error', 'message': 'Failed to trigger reconciliation.'}, status=500)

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
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.http import HttpResponse, JsonResponse, HttpResponseBadRequest
from django.core.files.storage import FileSystemStorage
from django.contrib import messages
from django.core.management import call_command
from django.contrib.staticfiles.storage import staticfiles_storage
from django.utils import timezone
from kiteconnect import KiteConnect
from django_otp.plugins.otp_totp.models import TOTPDevice
from django_otp import verify_token, login as otp_login
from django.views.decorators.csrf import csrf_exempt
from django.urls import reverse
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.messages import get_messages
from django_ratelimit.decorators import ratelimit
from django.db import transaction, OperationalError
from django.db.models import Max
from django.views.decorators.http import require_POST
from .models import User, UserBatch, BTSTTrade, Account, BTSTWatchlist
from django.views.decorators.http import require_POST, require_http_methods
from .forms import BTSTSettingsForm
from django.core.exceptions import ObjectDoesNotExist
from django.shortcuts import render, get_object_or_404, redirect
IST = pytz.timezone('Asia/Kolkata') # <--- add if IST used in this module

from .models import (
    Account, User, Trade, SimulationTrade, LicenseKey, AlgoTrade, ClassRecording,
    LiveTrackedTrade, UserBatch, BTSTTrade, CandleStick, UserProfile, ChartinkStrategy,BTSTLog,BTSTWatchlist,Course, CashBreakoutTrade, CashBreakdownTrade # ADDED CashBreakdownTrade
)
from .utils import (
    is_market_open, get_kite, get_strike_step, send_telegram_message,
    round_to_tick, get_last_thursday_of_month, implied_volatility,
    get_redis_connection, get_option_ltp
)
from .forms import (
    AccountForm, TradingSettingsForm, LicenseKeyForm, AlgoTradingSettingsForm,
    CustomSignupForm, CustomAuthenticationForm, ForgotPasswordStep1Form,
    ForgotPasswordSecretAnswerForm, ForgotPasswordSetPasswordForm,
    CustomSetPasswordForm, OptionsTradingSettingsForm, RetestBreakoutSettingsForm,
    BTSTSettingsForm, ChartinkStrategyForm, CustomAlgoInquiryForm ,BreakoutCashSettingsForm, BreakdownCashSettingsForm # ADDED BreakdownCashSettingsForm, REMOVED CashBreakoutTradeCSLForm
)
from . import simulation
import base64
from io import BytesIO
import qrcode
from django.contrib.auth.models import User
from django_otp.plugins.otp_totp.models import TOTPDevice
from django.views.decorators.http import require_http_methods
from django.http import JsonResponse, HttpResponse
from .websockets import get_instrument_map_from_cache


logger = logging.getLogger(__name__)
order_logger = logging.getLogger('trading.views')
redis_client = get_redis_connection()

def is_superuser_only(user):
    return user.is_superuser

def home(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    return render(request, 'trading/landing_page.html')

def lockout_view(request):
    """
    Custom view called by @ratelimit when the limit is exceeded.
    Renders the lockout page with a proper 429 (Too Many Requests) status code.
    """
    # FIX: Correct the template path to include the 'trading/' app directory prefix.
    return render(request, 'registration/lockout.html', status=429)
    
@ratelimit(key='ip', rate='5/m', block=lockout_view)
def login_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    storage = get_messages(request)
    for message in storage:
        pass
    storage.used = True
    if request.method == 'POST':
        form = CustomAuthenticationForm(request, data=request.POST)
        if form.is_valid():
            username = form.cleaned_data.get('username')
            password = form.cleaned_data.get('password')
            user = authenticate(request, username=username, password=password)
            if user is not None:
                account = Account.objects.filter(user=user).first()
                if not user.is_superuser and account and account.is_2fa_enabled:
                    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
                    if device:
                        request.session['pre_2fa_user_id'] = user.id
                        return redirect('otp_verify')
                if user.is_superuser:
                    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
                    if device:
                        request.session['pre_2fa_user_id'] = user.id
                        return redirect('otp_verify')
                login(request, user)
                return redirect('dashboard')
            else:
                messages.error(request, "Invalid username or password.")
    else:
        form = CustomAuthenticationForm()
    return render(request, 'registration/login.html', {'form': form})

def logout_view(request):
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
            trial_end_date = timezone.now() + timedelta(days=2)
            phone_number = form.cleaned_data.get('phone_number')
            UserProfile.objects.create(user=user, phone_number=phone_number)
            account = Account.objects.create(
                user=user,
                account_name=f"{user.username}-account",
                is_master=False,
                secret_question=form.cleaned_data['secret_question'],
                dashboard_expiry=trial_end_date,
                algotrading_expiry=trial_end_date,
                chartink_algo_expiry=trial_end_date,
                full_course_expiry=trial_end_date,
            )
            account.set_secret_answer(form.cleaned_data['secret_answer'])
            account.save()
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            logger.info(f"New user {user.username} signed up and logged in")
            return redirect('dashboard')
        else:
            form = CustomSignupForm()
    else:
        form = CustomSignupForm()
    return render(request, 'registration/signup.html', {'form': form})

@login_required
def setup_2fa_view(request):
    user = request.user
    if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
        messages.error(request, "2FA is already configured for your account.")
        return redirect('dashboard')
    storage = get_messages(request)
    for message in storage:
        pass
    storage.used = True
    device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
    if not device:
        device = TOTPDevice.objects.create(user=user, confirmed=False, name=f"{user.username}@algotrader")
    if request.method == 'POST':
        token = request.POST.get('otp_token')
        if device.verify_token(token):
            device.confirmed = True
            device.save()
            if not user.is_superuser:
                account = Account.objects.get(user=user)
                account.is_2fa_enabled = True
                account.save()
            messages.success(request, "Two-Factor Authentication has been successfully enabled!")
            request.session['show_2fa_success_popup'] = True
            request.session.pop('show_2fa_popup', None)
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


def clear_2fa_success_flag(request):
    if 'show_2fa_success_popup' in request.session:
        del request.session['show_2fa_success_popup']
    return JsonResponse({'status': 'ok'})

def otp_verify_view(request):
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
            del request.session['pre_2fa_user_id']
            return redirect('dashboard')
        else:
            messages.error(request, "Invalid OTP token. Please try again.")
    return render(request, 'registration/otp_verify.html')

def admin_login(request):
    if request.method == 'POST':
        form = CustomAuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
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
            account = Account.objects.filter(user=user, is_master=True).first()
            if account and account.secret_phrase:
                request.session['admin_otp_verified'] = True
                return redirect('admin_phrase_verify')
            else:
                user.backend = 'django.contrib.auth.backends.ModelBackend'
                login(request, user)
                otp_login(request, device)
                request.session['admin_access_granted'] = True
                request.session['admin_last_activity'] = time.time()
                del request.session['admin_login_user_id']
                messages.success(request, "Admin access granted.")
                return redirect('admin:index')
        else:
            messages.error(request, "Invalid OTP token.")
    return render(request, 'registration/admin_otp_verify.html')

@ratelimit(key='ip', rate='5/m', block=lockout_view)
def forgot_password_step1(request):
    if request.method == 'POST':
        form = ForgotPasswordStep1Form(request.POST)
        if form.is_valid():
            username = form.cleaned_data['username']
            try:
                user = User.objects.get(username=username)
                token = uuid.uuid4()
                request.session['password_reset_token'] = str(token)
                request.session['password_reset_user_id'] = user.id
                if user.is_superuser:
                    request.session['password_reset_user_id'] = user.id
                    return redirect('superuser_password_reset_step1')
                return redirect('password_reset_verify_secret', token=token)
            except User.DoesNotExist:
                form.add_error('username', 'No user found with that email address.')
    else:
        form = ForgotPasswordStep1Form()
    return render(request, 'registration/password_reset_step1.html', {'form': form})

def password_reset_verify_secret(request, token):
    session_token = request.session.get('password_reset_token')
    user_id = request.session.get('password_reset_user_id')
    if not session_token or str(token) != session_token:
        messages.error(request, "Invalid or expired password reset link.")
        return redirect('password_reset')
    user = get_object_or_404(User, id=user_id)
    account = get_object_or_404(Account, user=user)
    if request.method == 'POST':
        form = ForgotPasswordSecretAnswerForm(user, request.POST)
        if form.is_valid():
            device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
            if device:
                return redirect('custom_password_reset_confirm', token=token)
            else:
                return redirect('password_reset_setup_2fa', token=token)
        else:
            # The rate limiting on the login page will now handle the lockout.
            # No need to display error message here explicitly for secret answer failure.
            pass
    else:
        form = ForgotPasswordSecretAnswerForm(user)
    return render(request, 'registration/password_reset_step2.html', {
        'form': form,
        'secret_question': account.get_secret_question_display()
    })

def password_reset_setup_2fa(request, token):
    session_token = request.session.get('password_reset_token')
    user_id = request.session.get('password_reset_user_id')
    if not session_token or str(token) != session_token:
        messages.error(request, "Invalid or expired password reset link.")
        return redirect('password_reset')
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

def custom_password_reset_confirm(request, token):
    storage = get_messages(request)
    for message in storage:
        pass
    storage.used = True
    session_token = request.session.get('password_reset_token')
    user_id = request.session.get('password_reset_user_id')
    if not session_token or str(token) != session_token:
        messages.error(request, "Invalid or expired password reset link.")
        return redirect('password_reset')
    user = get_object_or_404(User, id=user_id)
    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
    FormClass = ForgotPasswordSetPasswordForm if device else CustomSetPasswordForm
    if request.method == 'POST':
        form = FormClass(user, request.POST)
        if form.is_valid():
            form.save()
            if 'password_reset_token' in request.session:
                del request.session['password_reset_token']
            if 'password_reset_user_id' in request.session:
                del request.session['password_reset_user_id']
            messages.success(request, "Your password has been successfully reset.")
            return redirect('login')
        else:
            messages.error(request, "The passwords do not match or are too weak.")
    else:
        form = FormClass(user)
    context = {
        'form': form,
        'user': user,
        'token': token
    }
    return render(request, 'registration/custom_password_reset_confirm.html', context)

def superuser_password_reset_step1_totp(request):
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
    if not request.session.get('password_reset_totp_verified'):
        return redirect('password_reset')
    user_id = request.session.get('password_reset_user_id')
    user = get_object_or_404(User, id=user_id)
    account = get_object_or_404(Account, user=user)
    if request.method == 'POST':
        phrase_words = [request.POST.get(f'word_{i}', '') for i in range(1, 16)]
        secret_phrase = ' '.join(phrase_words).strip()
        if account.check_secret_phrase(secret_phrase):
            request.session['password_reset_phrase_verified'] = True
            messages.success(request, "Secret phrase verified successfully.")
            return redirect('superuser_password_reset_step3')
        else:
            messages.error(request, "The secret phrase is incorrect.")
    return render(request, 'registration/superuser_password_reset_step2.html')

def superuser_password_reset_step3_confirm(request):
    if not request.session.get('password_reset_phrase_verified'):
        return redirect('password_reset')
    user_id = request.session.get('password_reset_user_id')
    user = get_object_or_404(User, id=user_id)
    if request.method == 'POST':
        form = SetPasswordForm(user, request.POST)
        if form.is_valid():
            form.save()
            del request.session['password_reset_user_id']
            del request.session['password_reset_totp_verified']
            del request.session['password_reset_phrase_verified']
            messages.success(request, "Your password has been successfully reset.")
            return redirect('login')
        else:
            messages.error(request, "The passwords do not match or are too weak.")
    else:
        form = SetPasswordForm(user)
    return render(request, 'registration/superuser_password_reset_step3.html', {'form': form})

def admin_secret_phrase_verify_view(request):
    user_id = request.session.get('admin_login_user_id')
    otp_verified = request.session.get('admin_otp_verified')
    if not user_id or not otp_verified:
        return redirect('admin_login')
    user = User.objects.get(id=user_id)
    account = Account.objects.filter(user=user, is_master=True).first()
    if request.method == 'POST':
        phrase_words = [request.POST.get(f'word_{i}', '') for i in range(1, 16)]
        secret_phrase = ' '.join(phrase_words).strip()
        if account and account.check_secret_phrase(secret_phrase):
            user.backend = 'django.contrib.auth.backends.ModelBackend'
            login(request, user)
            otp_login(request, TOTPDevice.objects.get(user=user, confirmed=True))
            request.session['admin_access_granted'] = True
            request.session['admin_last_activity'] = time.time()
            del request.session['admin_login_user_id']
            del request.session['admin_otp_verified']
            messages.success(request, "Admin access granted.")
            return redirect('admin:index')
        else:
            messages.error(request, "The secret phrase is incorrect.")
    return render(request, 'registration/admin_phrase_verify.html')

def password_reset_done(request):
    return render(request, 'registration/password_reset_done.html')
    
@login_required
def dashboard(request):
    if request.user.is_staff and not request.user.is_superuser and not request.session.get('django_otp_verified'):
        logger.info(f"Admin {request.user.username} not OTP verified, redirecting")
        return redirect('login')
    
    user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
    is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    
    accounts = Account.objects.filter(user=request.user).order_by('-is_master')
    primary_account = accounts.first()
    if primary_account:
        primary_account.refresh_from_db()
    
    account_algo_forms = {account.id: AlgoTradingSettingsForm(instance=account, prefix=f"algo-{account.id}") for account in accounts}
    account_options_forms = {account.id: OptionsTradingSettingsForm(instance=account, prefix=f"options-{account.id}") for account in accounts}
    account_retest_forms = {account.id: RetestBreakoutSettingsForm(instance=account, prefix=f"retest-{account.id}") for account in accounts}
    account_btst_forms = {account.id: BTSTSettingsForm(instance=account, prefix=f"btst-{account.id}") for account in accounts}
    account_breakout_cash_forms = {account.id: BreakoutCashSettingsForm(instance=account, prefix=f"breakout-{account.id}") for account in accounts}
    # NEW: Breakdown Cash Forms
    account_breakdown_cash_forms = {account.id: BreakdownCashSettingsForm(instance=account, prefix=f"breakdown-{account.id}") for account in accounts}
    
    is_on_trial = False
    has_active_subscription = False
    if primary_account and not request.user.is_superuser:
        has_used_key = LicenseKey.objects.filter(used_by=request.user).exists()
        if not has_used_key and primary_account.is_subscription_active:
            is_on_trial = True
        elif has_used_key and primary_account.is_subscription_active:
            has_active_subscription = True
    
    show_morning_prompt = False
    if primary_account:
        ist = pytz.timezone('Asia/Kolkata')
        now_ist = datetime.now(ist)
        prompt_start_time = dt_time(7, 45)
        prompt_end_time = dt_time(9, 0)
        
        if now_ist.weekday() < 5 and prompt_start_time <= now_ist.time() <= prompt_end_time and not primary_account.access_token:
            show_morning_prompt = True

    should_show_2fa_prompt = False
    if not request.user.is_superuser and not TOTPDevice.objects.filter(user=request.user, confirmed=True).exists():
        should_show_2fa_prompt = True

    show_2fa_success_popup = request.session.pop('show_2fa_success_popup', False)
    
    context = {
        'accounts': accounts,
        'account_algo_forms': account_algo_forms,
        'account_options_forms': account_options_forms,
        'account_retest_forms': account_retest_forms,
        'account_btst_forms': account_btst_forms,
        'account_breakout_cash_forms': account_breakout_cash_forms,
        'account_breakdown_cash_forms': account_breakdown_cash_forms, # ADDED
        'show_morning_prompt': show_morning_prompt,
        'primary_account': primary_account,
        'market_open': is_market_open(),
        'is_on_trial': is_on_trial,
        'has_active_subscription': has_active_subscription,
        'show_2fa_success_popup': show_2fa_success_popup,
        'should_show_2fa_prompt': should_show_2fa_prompt,
    }
    
    if is_mobile:
        logger.info(f"Mobile device detected for {request.user.username}. Serving mobile dashboard.")
        return render(request, 'trading/dashboard_mobile.html', context)
    else:
        logger.info(f"Desktop device detected for {request.user.username}. Serving desktop dashboard.")
        return render(request, 'trading/dashboard.html', context)

@login_required
def chartink_scanner_view(request, strategy_id=None):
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
            form.save_m2m()
            action = "updated" if instance else "created"
            alert_name = strategy.alert_name or "Not set"
            time_exit = f"{strategy.time_based_exit_minutes} mins" if strategy.time_based_exit_minutes else "Not set"
            conditions = strategy.chartink_conditions or "Not set"
            indices = ", ".join(strategy.selected_indices) if strategy.selected_indices else "None"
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
def delete_chartink_strategy(request, strategy_id):
    if not request.user.is_superuser:
        return redirect('chartink_scanner')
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


def privacy_policy_view(request):
    return render(request, 'trading/privacy_policy.html')

def terms_and_conditions_view(request):
    return render(request, 'trading/terms_and_conditions.html')

def get_dashboard_data(request):
    data = {
        'top_gainers': [], 'top_losers': [],
        'top_sectors': [], 'bottom_sectors': [],
        'is_ws_running': False,
        'grouped_trades': {},
        'simulation_summary': {'total_pnl': 0, 'wins': 0, 'losses': 0},
        'algotrades': [],
        'simulation_trades': []
    }
    live_ohlc_data = {}
    fno_symbols = set()
    if redis_client:
        try:
            data['is_ws_running'] = redis_client.get('websocket_status') == b'running'
            live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
            fno_symbols_raw = redis_client.smembers('fno_tradable_symbols')
            fno_symbols = {s.decode('utf-8') for s in fno_symbols_raw}
            top_gainers_raw = redis_client.get('top_gainers')
            top_losers_raw = redis_client.get('top_losers')
            top_sectors_raw = redis_client.get('top_sectors')
            bottom_sectors_raw = redis_client.get('bottom_sectors')
            top_gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
            top_losers = json.loads(top_losers_raw) if top_losers_raw else []
            enriched_gainers = []
            for stock in top_gainers:
                symbol = stock.get('symbol')
                if symbol in live_ohlc_data:
                    stock.update(live_ohlc_data[symbol])
                    enriched_gainers.append(stock)
            enriched_losers = []
            for stock in top_losers:
                symbol = stock.get('symbol')
                if symbol in live_ohlc_data:
                    stock.update(live_ohlc_data[symbol])
                    enriched_losers.append(stock)
            data['top_gainers'] = enriched_gainers
            data['top_losers'] = enriched_losers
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
            ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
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
            ist = pytz.timezone('Asia/Kolkata')
            sim_trades_qs = SimulationTrade.objects.filter(user=request.user).order_by('-entry_time')
            data['simulation_trades'] = [{
                'symbol': trade.symbol,
                'option_type': trade.option_type,
                'entry_price': trade.entry_price,
                'exit_price': trade.exit_price,
                'pnl': trade.pnl,
                'status': trade.status,
                'target_price': trade.target_price,
                'stop_loss_price': trade.stop_loss_price,
                'exit_reason': trade.exit_reason,
                'entry_time': trade.entry_time.astimezone(ist).strftime('%Y-%m-%d %H:%M:%S %Z') if trade.entry_time else None,
                'exit_time': trade.exit_time.astimezone(ist).strftime('%Y-%m-%d %H:%M:%S %Z') if trade.exit_time else None,
            } for trade in sim_trades_qs]
    return JsonResponse(data)

@login_required
@require_POST
def update_options_trading_settings(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return _handle_ajax_form(request, OptionsTradingSettingsForm, account, f"options-{account.id}")
    form = OptionsTradingSettingsForm(request.POST, instance=account, prefix=f"options-{account.id}")
    if form.is_valid():
        form.save()
        messages.success(request, "Settings updated.")
    return redirect('dashboard')

@login_required
@require_POST
def update_user_algotrading_settings(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return _handle_ajax_form(request, AlgoTradingSettingsForm, account, f"algo-{account.id}")
    form = AlgoTradingSettingsForm(request.POST, instance=account, prefix=f"algo-{account.id}")
    if form.is_valid():
        form.save()
        messages.success(request, "Settings updated.")
    else:
        messages.error(request, "Invalid data submitted.")
    return redirect('dashboard')

@login_required
@require_POST
def update_retest_settings(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return _handle_ajax_form(request, RetestBreakoutSettingsForm, account, f"retest-{account.id}")
    form = RetestBreakoutSettingsForm(request.POST, instance=account, prefix=f"retest-{account.id}")
    if form.is_valid():
        form.save()
        messages.success(request, "Retest Breakout settings updated.")
    return redirect('dashboard')

@login_required
@require_POST
def update_breakout_cash_settings(request, account_id):
    """
    Handles AJAX submission for the Long Buy Cash Breakout settings.
    Uses prefix matching f"breakout-{account.id}" to bind form data.
    """
    account = get_object_or_404(Account, id=account_id, user=request.user)
    
    # Simple subscription check (assuming subscription_active property exists)
    if not request.user.is_superuser and not account.is_subscription_active:
        messages.error(request, "Subscription required to manage this engine.")
        storage = get_messages(request)
        response_messages = [{'message': m.message, 'tags': m.tags} for m in storage]
        response = JsonResponse({'status': 'error'})
        response['X-Messages'] = json.dumps(response_messages)
        return response

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        # CRITICAL FIX: Match the prefix used in dashboard() context: f"breakout-{account.id}"
        return _handle_ajax_form(request, BreakoutCashSettingsForm, account, f"breakout-{account.id}")

    # Fallback (non-AJAX)
    form = BreakoutCashSettingsForm(request.POST, instance=account, prefix=f"breakout-{account.id}")
    if form.is_valid():
        form.save()
        messages.success(request, "Breakout Cash settings updated.")
    return redirect('dashboard')

# --- NEW VIEW: Update Breakdown Cash Engine Settings (Short) ---
@login_required
@require_POST
def update_breakdown_cash_settings(request, account_id):
    """
    Handles AJAX submission for the Short Sell Cash Breakdown settings.
    Uses prefix matching f"breakdown-{account.id}" to bind form data.
    """
    account = get_object_or_404(Account, id=account_id, user=request.user)
    
    if not request.user.is_superuser and not account.is_subscription_active:
        messages.error(request, "Subscription required to manage this engine.")
        storage = get_messages(request)
        response_messages = [{'message': m.message, 'tags': m.tags} for m in storage]
        response = JsonResponse({'status': 'error'})
        response['X-Messages'] = json.dumps(response_messages)
        return response

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return _handle_ajax_form(request, BreakdownCashSettingsForm, account, f"breakdown-{account.id}")

    # Fallback (non-AJAX)
    form = BreakdownCashSettingsForm(request.POST, instance=account, prefix=f"breakdown-{account.id}")
    if form.is_valid():
        form.save()
        messages.success(request, "Breakdown Cash settings updated.")
    return redirect('dashboard')


@login_required
@require_POST
def update_btst_settings(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return _handle_ajax_form(request, BTSTSettingsForm, account, prefix=f"btst-{account.id}")
    form = BTSTSettingsForm(request.POST, instance=account, prefix=f"btst-{account.id}")
    if form.is_valid():
        form.save()
        messages.success(request, "BTST settings updated.")
    return redirect('dashboard')

@login_required
def subscription_view(request):
    message = None
    if request.method == 'POST' and 'activate_license' in request.POST:
        license_form = LicenseKeyForm(request.POST)
        if license_form.is_valid():
            key_str = license_form.cleaned_data['license_key']
            try:
                with transaction.atomic():
                    license_key = LicenseKey.objects.select_for_update().get(key=key_str, is_used=False)
                    user_account = Account.objects.get(user=request.user)
                    now = timezone.now()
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
                        user_account.full_course_expiry = update_expiry(user_account.full_course_expiry, 365)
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
    return render(request, 'trading/subscription.html', {'license_form': license_form, 'message': message})


@login_required
def class_recordings(request):
    if request.method == 'POST' and request.user.is_superuser:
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
    all_courses = Course.objects.all().prefetch_related('recordings').order_by('title')
    context = {
        'courses': all_courses,
        'is_superuser': request.user.is_superuser
    }
    return render(request, 'trading/class_recordings.html', context)

@login_required
def delete_recording(request, recording_id):
    if not request.user.is_superuser:
        return redirect('class_recordings')
    if request.method == 'POST':
        recording = get_object_or_404(ClassRecording, id=recording_id)
        recording_name = recording.title
        recording.delete()
        messages.success(request, "The recording has been successfully deleted.")
    return redirect('class_recordings')

@login_required
def volatility_scanner(request):
    user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
    is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    if is_mobile:
        return render(request, 'trading/volatility_scanner_mobile.html')
    else:
        return render(request, 'trading/volatility_scanner.html')

@login_required
def get_volatility_scanner_data(request):
    data = {'unwinding_results': [], 'top_stocks_details': [], 'last_updated': None}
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


@login_required
def delete_account(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if not account.is_master:
        account.delete()
    return redirect('dashboard')


@login_required
def kite_login(request, account_id):
    if request.user.is_superuser:
        account = get_object_or_404(Account, id=account_id)
    else:
        account = get_object_or_404(Account, id=account_id, user=request.user)
    if not account.api_key:
        messages.error(request, "API Key is not set for this account. Please edit the account to add it.")
    return redirect(KiteConnect(api_key=account.api_key).login_url())


@login_required
def toggle_algo_status(request, account_id, engine_type):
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
        elif engine_type == 'retest':
            account.is_retest_active = not account.is_retest_active
            account.save(update_fields=['is_retest_active'])
            new_status = account.is_retest_active
        else:
            return JsonResponse({'status': 'error', 'message': 'Invalid engine type.'}, status=400)
        return JsonResponse({'status': 'success', 'is_active': new_status})
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'}, status=400)

@login_required
def callback(request):
    request_token = request.GET.get('request_token')
    # We still try to get the account_id from the session as a primary method.
    account_id = request.session.get('kite_login_account_id')

    if not request_token:
        messages.error(request, "Kite login failed: No request token received.")
        return redirect('dashboard')

    try:
        # --- FIX START: ROBUST TOKEN GENERATION LOGIC ---
        # Step 1: Attempt to get the account using the session ID first.
        account = None
        if account_id:
            try:
                account = Account.objects.get(id=account_id)
            except Account.DoesNotExist:
                account = None # Session account_id is invalid, proceed to fallback.
        
        # If we have a valid account, we still need its api_secret to generate the session.
        if account:
            kite = KiteConnect(api_key=account.api_key)
            data = kite.generate_session(request_token, api_secret=account.api_secret)
            
            # Security check: Ensure the logged-in user owns this account.
            if account.user == request.user:
                account.access_token = data['access_token']
                account.save()
                if 'kite_login_account_id' in request.session:
                    del request.session['kite_login_account_id']
                messages.success(request, f"Successfully connected account: {account.account_name}")
                return redirect('dashboard')
            else:
                # This is an edge case, but good to handle.
                logger.warning(f"User {request.user.username} tried to authorize account {account_id} which they do not own.")
        
        # Step 2: Fallback logic if session lookup fails. This is the key fix.
        # We find the *first* account owned by the logged-in user that is missing a token.
        target_account = Account.objects.filter(user=request.user, access_token__isnull=True).first()

        if not target_account:
            messages.error(request, "Could not find an unconnected account to link this token to. Please try logging in to Kite again.")
            return redirect('dashboard')
            
        kite = KiteConnect(api_key=target_account.api_key)
        data = kite.generate_session(request_token, api_secret=target_account.api_secret)
        
        target_account.access_token = data['access_token']
        target_account.save()
        
        if 'kite_login_account_id' in request.session:
            del request.session['kite_login_account_id']
        
        messages.success(request, f"Successfully connected account: {target_account.account_name}")
        # --- FIX END ---

    except Exception as e:
        logger.error(f"Error during Kite callback for user {request.user.username}: {e}", exc_info=True)
        messages.error(request, f"An error occurred while generating the session: {e}")

    return redirect('dashboard')
@login_required
@require_POST
def update_trading_settings(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return _handle_ajax_form(request, TradingSettingsForm, account, prefix=None)
    form = TradingSettingsForm(request.POST, instance=account)
    if form.is_valid():
        form.save()
        messages.success(request, "Manual trade settings updated.")
    else:
        messages.error(request, "Invalid data submitted.")
    return redirect('dashboard')


@login_required
@require_POST
def update_trading_settings(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return _handle_ajax_form(request, TradingSettingsForm, account, prefix=None)
    form = TradingSettingsForm(request.POST, instance=account)
    if form.is_valid():
        form.save()
        messages.success(request, "Manual trade settings updated.")
    else:
        messages.error(request, "Invalid data submitted.")
    return redirect('dashboard')


def check_ws_status(request):
    is_running = redis_client.get('websocket_status') == b'running'
    initial_data_loaded = redis_client.get('initial_data_loaded') == b'true'
    return JsonResponse({'ready': is_running and initial_data_loaded})

@login_required
def get_tracked_trades_ltp(request):
    if not request.user.is_superuser:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=403)
    try:
        open_live_trades = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
        pnl_key = f"live_tracker_pnl:{request.user.id}:{datetime.now(pytz.timezone('Asia/Kolkata')).date().isoformat()}"
        total_pnl = float(redis_client.get(pnl_key) or 0.0)
        live_trades_data = []
        unrealized_pnl = 0
        if open_live_trades.exists():
            live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
            for trade in open_live_trades:
                ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
                
                # Corrected P&L calculation using trade.quantity
                if trade.transaction_type == 'BUY':
                    pnl = (ltp - trade.entry_price) * trade.quantity
                else:
                    pnl = (trade.entry_price - ltp) * trade.quantity
                
                unrealized_pnl += pnl
                live_trades_data.append({
                    'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type,
                    'trade_type': trade.trade_type, 'option_type': trade.option_type,
                    'entry_price': trade.entry_price, 'ltp': ltp, 'pnl': pnl,
                    'quantity': trade.quantity
                })
        total_pnl = total_pnl + unrealized_pnl if unrealized_pnl is not None else total_pnl
        return JsonResponse({'trades': live_trades_data, 'total_pnl': total_pnl})
    except Exception as e:
        logger.error(f"Error fetching tracked LTPs for superuser: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


def place_option_order_with_retry(kite, tradingsymbol, quantity, transaction_type, product_type):
    max_retries = 3
    for attempt in range(max_retries):
        try:
            api_instrument = f"NFO:{tradingsymbol}"
            ltp_data = kite.ltp(api_instrument)
            latest_ltp = ltp_data[api_instrument]['last_price']
            if not latest_ltp > 0:
                raise Exception("Cannot place order, option price is 0 (illiquid).")
            price_buffer = 1.02 if transaction_type == kite.TRANSACTION_TYPE_BUY else 0.98
            limit_price = round_to_tick(latest_ltp * price_buffer)
            logger.info(f"Attempt {attempt + 1}: Placing LIMIT order for {tradingsymbol} at {limit_price}")
            order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR,
                exchange=kite.EXCHANGE_NFO,
                tradingsymbol=tradingsymbol,
                transaction_type=transaction_type,
                quantity=quantity,
                product=product_type,
                order_type=kite.ORDER_TYPE_LIMIT,
                price=limit_price
            )
            time.sleep(2)
            order_history = kite.order_history(order_id)
            final_order = order_history[-1] if order_history else None
            if final_order:
                if final_order['status'] == 'COMPLETE':
                    logger.info(f"Order {order_id} COMPLETE on attempt {attempt + 1}.")
                    return order_id, 'COMPLETE', final_order.get('average_price'), "Order executed successfully."
                elif final_order['status'] in ['REJECTED', 'CANCELLED']:
                    status_message = final_order.get('status_message', 'No reason provided.')
                    logger.error(f"Order {order_id} FAILED with status {final_order['status']}: {status_message}")
                    return order_id, final_order['status'], 0, status_message
                else:
                    logger.warning(f"Order {order_id} not filled on attempt {attempt + 1}. Cancelling and retrying...")
                    kite.cancel_order(kite.VARIETY_REGULAR, order_id)
            else:
                raise Exception("Could not retrieve order history after placement.")
        except Exception as e:
            logger.error(f"Exception on attempt {attempt + 1} for {tradingsymbol}: {e}", exc_info=True)
            if attempt == max_retries - 1:
                return None, 'FAILED', 0, str(e)
            time.sleep(1)
    return None, 'FAILED', 0, "Order failed to execute after all retries."

@login_required
@require_POST
@transaction.atomic
def place_manual_trade(request):
    try:
        data = json.loads(request.body)
        symbol, trade_type, option_type, transaction_type, is_tracking_mode = data.get('symbol'), data.get('trade_type'), data.get('option_type', ''), data.get('transaction_type'), data.get('is_tracking_mode', False)
        user = request.user
        if user.is_superuser and is_tracking_mode:
            primary_account = Account.objects.get(user=user, is_master=True)
            live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
            stock_live_data = live_ohlc_data.get(symbol)
            if not stock_live_data or not stock_live_data.get('ltp'): raise Exception(f"Live LTP for '{symbol}' not found.")
            stock_ltp = stock_live_data['ltp']
            trade_symbol, entry_price, quantity = symbol, stock_ltp, 0
            if trade_type == 'OPTION':
                trade_symbol, _, lot_size = find_best_option_contract(primary_account, symbol, stock_ltp, option_type, primary_account.manual_option_strike_percentage)
                if not trade_symbol: raise Exception(f"No valid option contracts for '{symbol}'.")
                instrument_map = json.loads(redis_client.get('instrument_map') or '{}')
                entry_price = get_option_ltp(primary_account, trade_symbol, instrument_map, live_ohlc_data)
                quantity = primary_account.manual_option_lots * lot_size
            else:
                quantity = 1 # Assuming 1 unit for cash tracking
            if not entry_price or entry_price <= 0: raise Exception(f"Could not get a valid entry price for {trade_symbol}.")
            LiveTrackedTrade.objects.create(user=user, symbol=trade_symbol, trade_type=trade_type, option_type=option_type, transaction_type=transaction_type, entry_price=entry_price, status='LIVE_TRACKING', quantity=quantity)
            return JsonResponse({'status': 'ok', 'message': f"Started tracking {trade_symbol}."})
        else:
            if not is_market_open(): return JsonResponse({'status': 'error', 'message': "Market is closed."}, status=400)
            accounts_to_trade = [acc for acc in Account.objects.filter(user=user) if acc.access_token]
            if not accounts_to_trade: return JsonResponse({'status': 'error', 'message': "No connected accounts found."}, status=400)
            errors, successes, trade_group_id = [], [], uuid.uuid4().hex
            if trade_type == 'CASH':
                for account in accounts_to_trade:
                    try:
                        kite = get_kite(account)
                        ltp = kite.ltp(f"NSE:{symbol}")[f"NSE:{symbol}"]["last_price"]
                        quantity = math.floor(account.trade_capital / ltp)
                        if quantity == 0: raise Exception("Insufficient capital.")
                        order_id = kite.place_order(variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE, tradingsymbol=symbol, transaction_type=transaction_type, quantity=quantity, product=kite.PRODUCT_MIS, order_type=kite.ORDER_TYPE_MARKET)
                        time.sleep(1)
                        final_order = kite.order_history(order_id)[-1]
                        if final_order.get('status') == 'COMPLETE':
                            Trade.objects.create(account=account, symbol=symbol, transaction_type=transaction_type, trade_type='CASH', quantity=quantity, entry_order_id=order_id, status='OPEN', entry_price=final_order['average_price'], trade_group_id=trade_group_id)
                            successes.append(f"Trade for {symbol} EXECUTED.")
                        else:
                            Trade.objects.create(account=account, symbol=symbol, transaction_type=transaction_type, trade_type='CASH', quantity=quantity, entry_order_id=order_id, status='PENDING_ENTRY', trade_group_id=trade_group_id)
                            successes.append(f"Trade for {symbol} placed, pending confirmation.")
                    except Exception as e: errors.append(f"Failed for {account.account_name}: {e}")
            elif trade_type == 'OPTION':
                primary_account = accounts_to_trade[0]
                stock_ltp = json.loads(redis_client.get('live_ohlc_data') or '{}').get(symbol, {}).get('ltp')
                if not stock_ltp: raise Exception(f"Live price for {symbol} not found.")
                option_symbol, _, lot_size = find_best_option_contract(primary_account, symbol, stock_ltp, option_type, primary_account.manual_option_strike_percentage)
                if not option_symbol: raise Exception("Could not find a suitable contract.")
                for account in accounts_to_trade:
                    try:
                        kite = get_kite(account)
                        quantity = account.manual_option_lots * lot_size
                        order_id, final_status, avg_price, msg = place_option_order_with_retry(kite, tradingsymbol=option_symbol, quantity=quantity, transaction_type=kite.TRANSACTION_TYPE_BUY, product_type=kite.PRODUCT_MIS)
                        if final_status == 'COMPLETE':
                            Trade.objects.create(account=account, symbol=option_symbol, transaction_type='BUY', trade_type='OPTION', quantity=quantity, entry_order_id=order_id, status='OPEN', entry_price=avg_price, trade_group_id=trade_group_id)
                            successes.append(f"Trade for {option_symbol} EXECUTED for {account.account_name}.")
                        else:
                            raise Exception(f"Order failed: {msg}")
                    except Exception as e: errors.append(f"Failed for {account.account_name}: {e}")
            if not errors:
                return JsonResponse({'status': 'ok', 'message': "\n".join(successes)})
            else:
                full_message = "Completed with issues:\n" + "\n".join(successes) + "\n".join(errors)
                return JsonResponse({'status': 'error', 'message': full_message}, status=400)
    except Exception as e:
        logger.error(f"Error in place_manual_trade: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@require_POST
def square_off_trade(request, trade_group_id):
    trades_to_close = Trade.objects.filter(trade_group_id=trade_group_id, account__user=request.user, status='OPEN')
    if not trades_to_close.exists():
        return JsonResponse({'status': 'error', 'message': 'No open trades found for this group.'}, status=404)
    primary_account = Account.objects.filter(user=request.user, is_master=True).first() or Account.objects.filter(user=request.user).first()
    if not primary_account or not primary_account.access_token:
        return JsonResponse({'status': 'error', 'message': 'Primary trading account not connected.'}, status=400)
    kite_data_fetcher = get_kite(primary_account)
    success_count = 0
    error_messages = []
    for trade in trades_to_close:
        kite = get_kite(trade.account)
        if not kite:
            error_messages.append(f"Account '{trade.account.account_name}' for symbol {trade.symbol} is not connected.")
            continue
        try:
            exit_transaction_type = kite.TRANSACTION_TYPE_SELL if trade.transaction_type == kite.TRANSACTION_TYPE_BUY else kite.TRANSACTION_TYPE_BUY
            order_type = None
            price = None
            if trade.trade_type == 'CASH':
                exchange = kite.EXCHANGE_NSE
                order_type = kite.ORDER_TYPE_MARKET
            elif trade.trade_type == 'OPTION':
                exchange = kite.EXCHANGE_NFO
                order_type = kite.ORDER_TYPE_LIMIT
                instrument = f"{exchange}:{trade.symbol}"
                quote = kite_data_fetcher.quote(instrument)
                market_depth = quote[instrument]['depth']
                if exit_transaction_type == kite.TRANSACTION_TYPE_SELL and market_depth['buy']:
                    bid_price = market_depth['buy'][0]['price']
                    price = round_to_tick(bid_price * 0.99)
                elif exit_transaction_type == kite.TRANSACTION_TYPE_BUY and market_depth['sell']:
                    ask_price = market_depth['sell'][0]['price']
                    price = round_to_tick(ask_price * 1.01)
                else:
                    order_type = kite.ORDER_TYPE_MARKET
                    order_logger.warning(f"SQUARE OFF: No market depth for {trade.symbol}, falling back to MARKET.")
            order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR,
                exchange=exchange,
                tradingsymbol=trade.symbol,
                transaction_type=exit_transaction_type,
                quantity=trade.quantity,
                product=kite.PRODUCT_MIS,
                order_type=order_type,
                price=price if order_type == kite.ORDER_TYPE_LIMIT else None
            )
            trade.status = 'PENDING_EXIT'
            trade.exit_order_id = order_id
            trade.save()
            order_logger.info(f"SQUARE OFF: Placed exit for {trade.symbol}, Order ID: {order_id}")
            success_count += 1
        except Exception as e:
            error_msg = f"Failed to square off {trade.symbol}: {e}"
            error_messages.append(error_msg)
            order_logger.error(f"SQUARE OFF FAILED - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Reason: {e}")
    if not error_messages:
        message = f"Successfully initiated square off for {success_count} trade(s)."
        return JsonResponse({'status': 'ok', 'message': message})
    else:
        message = f"Completed with errors. Initiated for {success_count} trade(s)."
        return JsonResponse({'status': 'error', 'message': message, 'errors': error_messages}, status=207)

def _handle_ajax_form(request, form_class, account, prefix):
    """
    Generic helper to handle AJAX form submissions (using request.POST).
    It saves the form and returns status/messages packaged in HTTP headers.
    """
    form = form_class(request.POST, instance=account, prefix=prefix)
    if form.is_valid():
        form.save()
        # CRITICAL: Force the object to reload its state from DB immediately after saving
        account.refresh_from_db() 
        messages.success(request, f"Settings for '{account.account_name}' updated successfully.")
    else:
        # Package detailed error message
        error_str = "; ".join([f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()])
        messages.error(request, f"Update failed: {error_str}")
    
    # Package messages into response headers for frontend display
    storage = get_messages(request)
    response_messages = [{'message': m.message, 'tags': m.tags} for m in storage]
    response = JsonResponse({'status': 'ok' if form.is_valid() else 'error'})
    response['X-Messages'] = json.dumps(response_messages)
    return response
@login_required
@require_POST
def square_off_all_trades(request):
    trades_to_close = Trade.objects.filter(account__user=request.user, status='OPEN')
    if not trades_to_close.exists():
        return JsonResponse({'status': 'ok', 'message': 'No open positions to square off.'})
    primary_account = Account.objects.filter(user=request.user, is_master=True).first() or Account.objects.filter(user=request.user).first()
    if not primary_account or not primary_account.access_token:
        return JsonResponse({'status': 'error', 'message': 'Primary trading account not connected.'}, status=400)
    kite_data_fetcher = get_kite(primary_account)
    success_count = 0
    error_messages = []
    for trade in trades_to_close:
        kite = get_kite(trade.account)
        if not kite:
            error_messages.append(f"Account '{trade.account.account_name}' for {trade.symbol} not connected.")
            continue
        try:
            exit_transaction_type = kite.TRANSACTION_TYPE_SELL if trade.transaction_type == kite.TRANSACTION_TYPE_BUY else kite.TRANSACTION_TYPE_BUY
            order_type, price, exchange = None, None, None
            if trade.trade_type == 'CASH':
                exchange = kite.EXCHANGE_NSE
                order_type = kite.ORDER_TYPE_MARKET
            elif trade.trade_type == 'OPTION':
                exchange = kite.EXCHANGE_NFO
                order_type = kite.ORDER_TYPE_LIMIT
                instrument = f"{exchange}:{trade.symbol}"
                quote = kite_data_fetcher.quote(instrument)
                market_depth = quote[instrument]['depth']
                if exit_transaction_type == kite.TRANSACTION_TYPE_SELL and market_depth['buy']:
                    price = round_to_tick(market_depth['buy'][0]['price'] * 0.99)
                elif exit_transaction_type == kite.TRANSACTION_TYPE_BUY and market_depth['sell']:
                    price = round_to_tick(market_depth['sell'][0]['price'] * 1.01)
                else:
                    order_type = kite.ORDER_TYPE_MARKET
                    order_logger.warning(f"SQUARE OFF ALL: No depth for {trade.symbol}, using MARKET.")
            order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR, exchange=exchange, tradingsymbol=trade.symbol,
                transaction_type=exit_transaction_type, quantity=trade.quantity,
                product=kite.PRODUCT_MIS, order_type=order_type,
                price=price if order_type == kite.ORDER_TYPE_LIMIT else None
            )
            trade.status = 'PENDING_EXIT'
            trade.exit_order_id = order_id
            trade.save()
            order_logger.info(f"SQUARE OFF ALL: Placed exit for {trade.symbol}, ID: {order_id}")
            success_count += 1
        except Exception as e:
            error_msg = f"Failed for {trade.symbol}: {e}"
            error_messages.append(error_msg)
            order_logger.error(f"SQUARE OFF ALL FAILED: Account {trade.account.account_name}, Symbol {trade.symbol}, Reason: {e}")
    if not error_messages:
        return JsonResponse({'status': 'ok', 'message': f"Successfully initiated square off for all {success_count} open position(s)."})
    else:
        return JsonResponse({'status': 'error', 'message': f"Completed with errors. Initiated for {success_count} position(s).", 'errors': error_messages}, status=207)

@login_required
def get_overall_pnl(request):
    total_pnl = 0
    open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
    if not open_trades_qs.exists():
        return JsonResponse({'overall_pnl': 0})
    try:
        live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
        for trade in open_trades_qs:
            ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
            if ltp and trade.entry_price:
                pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                total_pnl += pnl
    except Exception as e:
        logger.error(f"Error calculating overall P&L for user {request.user.username}: {e}")
        return JsonResponse({'error': 'Could not calculate P&L.'}, status=500)
    return JsonResponse({'overall_pnl': total_pnl})

@login_required
@user_passes_test(is_superuser_only)
def live_tracker_view(request):
    return render(request, 'trading/live_tracker.html')
    
def find_best_option_contract(primary_account, underlying_symbol, ltp, option_type, target_percentage):
    ist = pytz.timezone('Asia/Kolkata')
    today = datetime.now(ist).date()
    instrument_map_json = redis_client.get('nfo_instrument_cache')
    instrument_map = json.loads(instrument_map_json) if instrument_map_json else {}
    relevant_contracts = instrument_map.get(underlying_symbol, [])
    if not relevant_contracts:
        logger.warning(f"'{underlying_symbol}' not found in primary instrument cache. Attempting fallback.")
        full_map_json = redis_client.get('instrument_map_full_nfo')
        if full_map_json:
            logger.info("Found full NFO instrument map in fallback cache.")
            instrument_list = json.loads(full_map_json)
        else:
            logger.info("Fetching full NFO instrument list from API.")
            try:
                kite = get_kite(primary_account)
                instrument_list = kite.instruments("NFO")
                for inst in instrument_list:
                    if 'expiry' in inst and isinstance(inst['expiry'], date):
                        inst['expiry'] = inst['expiry'].isoformat()
                now = datetime.now(ist)
                midnight = now.replace(hour=23, minute=59, second=59, microsecond=59)
                ttl = int((midnight - now).total_seconds())
                redis_client.set('instrument_map_full_nfo', json.dumps(instrument_list), ex=ttl)
            except Exception as e:
                logger.error(f"FATAL: Could not fetch full instrument list from API: {e}")
                return None, None, None
        relevant_contracts = [
            inst for inst in instrument_list
            if inst.get('name') == underlying_symbol and
                inst.get('instrument_type') == option_type and
                inst.get('exchange') == 'NFO' and
                inst.get('expiry')
        ]
    relevant_contracts = [c for c in relevant_contracts if c.get('instrument_type') == option_type]
    if not relevant_contracts:
        logger.warning(f"No contracts found for {underlying_symbol} {option_type} even after fallback.")
        return None, None, None
    all_future_expiries = sorted(list(set(
        datetime.fromisoformat(c['expiry']).date() if isinstance(c['expiry'], str) else c['expiry']
        for c in relevant_contracts
        if c.get('expiry') and (datetime.fromisoformat(c['expiry'], ).date() if isinstance(c['expiry'], str) else c['expiry']) >= today
    )))
    if not all_future_expiries:
        logger.warning(f"No future expiries found for {underlying_symbol} in the instrument map.")
        return None, None, None
    selected_expiry = all_future_expiries[0]
    logger.info(f"Found nearest expiry for {underlying_symbol} as {selected_expiry}")
    contracts_for_expiry = [
        c for c in relevant_contracts
        if (datetime.fromisoformat(c['expiry']).date() if isinstance(c['expiry'], str) else c['expiry']) == selected_expiry
    ]
    if not contracts_for_expiry:
        logger.warning(f"No contracts found for selected expiry {selected_expiry}, though the date was identified.")
        return None, None, None
    strike_step = get_strike_step(ltp)
    target_price = ltp * (1 + (target_percentage / 100.0) if option_type == 'CE' else 1 - (target_percentage / 100.0))
    ideal_strike = round(target_price / strike_step) * strike_step
    best_match = min(
        contracts_for_expiry,
        key=lambda c: abs(c.get('strike', float('inf')) - ideal_strike)
    )
    logger.info(f"Found best match for {underlying_symbol}: {best_match.get('tradingsymbol')} with strike {best_match.get('strike')}")
    return best_match.get('tradingsymbol'), best_match.get('strike'), best_match.get('lot_size')

@login_required
@user_passes_test(is_superuser_only)
def get_live_tracker_data(request):
    IST = pytz.timezone('Asia/Kolkata')
    today_iso = datetime.now(IST).date().isoformat()
    pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"
    try:
        realized_pnl_raw = redis_client.get(pnl_key)
        if realized_pnl_raw is None:
            start_of_day_ist = IST.localize(datetime.combine(datetime.now(IST).date(), dt_time.min))
            closed_today = LiveTrackedTrade.objects.filter(
                user=request.user, status='CLOSED', exit_time__gte=start_of_day_ist
            )
            realized_pnl = sum(trade.pnl for trade in closed_today if trade.pnl is not None)
            redis_client.set(pnl_key, realized_pnl, ex=86400)
        else:
            realized_pnl = float(realized_pnl_raw)
        open_live_trades = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
        unrealized_pnl = 0
        live_trades_data = []
        if open_live_trades.exists():
            live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
            for trade in open_live_trades:
                ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
                
                # Corrected P&L calculation for tracked trades
                if trade.transaction_type == 'BUY':
                    pnl = (ltp - trade.entry_price) * trade.quantity
                else:
                    pnl = (trade.entry_price - ltp) * trade.quantity
                
                unrealized_pnl += pnl
                live_trades_data.append({
                    'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type,
                    'trade_type': trade.trade_type, 'option_type': trade.option_type,
                    'entry_price': trade.entry_price, 'ltp': ltp, 'pnl': pnl,
                    'quantity': trade.quantity
                })
        total_pnl = realized_pnl + unrealized_pnl
        return JsonResponse({'trades': live_trades_data, 'total_pnl': total_pnl})
    except Exception as e:
        logger.error(f"Error fetching live tracker data: {e}", exc_info=True)
        return JsonResponse({'error': 'Could not fetch live data'}, status=500)


@login_required
@user_passes_test(is_superuser_only)
@require_POST
def square_off_tracker_trade(request, trade_id):
    try:
        trade = get_object_or_404(LiveTrackedTrade, id=trade_id, user=request.user, status='LIVE_TRACKING')
        live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
        ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
        trade.exit_price = ltp
        
        # Corrected P&L calculation
        if trade.transaction_type == 'BUY':
            trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
        else:
            trade.pnl = (trade.entry_price - trade.exit_price) * trade.quantity
            
        trade.exit_time = timezone.now()
        trade.status = 'CLOSED'
        trade.exit_reason = 'Manual Square Off'
        trade.save()
        IST = pytz.timezone('Asia/Kolkata')
        today_iso = datetime.now(IST).date().isoformat()
        pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"
        redis_client.incrbyfloat(pnl_key, trade.pnl)
        return JsonResponse({'status': 'ok', 'message': f'{trade.symbol} squared off.'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@user_passes_test(is_superuser_only)
@require_POST
def square_off_all_tracker_trades(request):
    trades_to_close = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
    if not trades_to_close.exists():
        return JsonResponse({'status': 'ok', 'message': 'No live tracked trades to square off.'})
    try:
        live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
        total_pnl_from_batch = 0
        for trade in trades_to_close:
            ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
            trade.exit_price = ltp
            
            # Corrected P&L calculation
            if trade.transaction_type == 'BUY':
                trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
            else:
                trade.pnl = (trade.entry_price - trade.exit_price) * trade.quantity
                
            total_pnl_from_batch += trade.pnl
            trade.exit_time = timezone.now()
            trade.status = 'CLOSED'
            trade.exit_reason = 'Square Off All'
            trade.save()
        IST = pytz.timezone('Asia/Kolkata')
        today_iso = datetime.now(IST).date().isoformat()
        pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"
        redis_client.incrbyfloat(pnl_key, total_pnl_from_batch)
        return JsonResponse({'status': 'ok', 'message': f'Squared off all {len(trades_to_close)} tracked trades.'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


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
                else:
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
            else:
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
                target_price = option_ltp * (1 + (account.telegram_option_target_percentage / 100.0))
                sl_price = option_ltp * (1 - (account.telegram_option_sl_percentage / 100.0))
                expiry_display = option_instrument['expiry'].strftime('%d-%b-%Y')
                message = (
                    f"🔔 <b>OPTION TRADE IDEA</b>\n"
                    f"<b>Symbol:</b> {option_instrument['tradingsymbol']}\n"
                    f"<b>Action:</b> BUY\n"
                    f"<b>Strike:</b> {strike_price} {option_type}\n"
                    f"<b>Expiry:</b> {expiry_display}\n"
                    f"<b>Current Price:</b> ₹{option_ltp:.2f}\n"
                    f"<b>Target:</b> ₹{target_price:.2f} ({account.telegram_option_target_percentage}%)\n"
                    f"<b>Stop Loss:</b> ₹{sl_price:.2f} (-{account.telegram_option_sl_percentage}%)"
                )
            send_telegram_message(message, bot_token=account.telegram_bot_token, chat_id=account.telegram_chat_id)
            messages.success(request, "Alert sent to your Telegram channel!")
        except Exception as e:
            messages.error(request, f"Alert generation failed: {e}")
            logger.error(f"Alert generation failed: {e}", exc_info=True)
        return redirect('dashboard')


@login_required
@user_passes_test(is_superuser_only)
def start_simulation_view(request):
    simulation.start_simulation(request.user)
    return redirect('dashboard')


@login_required
@user_passes_test(is_superuser_only)
def stop_simulation_view(request):
    simulation.stop_simulation()
    return redirect('dashboard')


@login_required
@user_passes_test(is_superuser_only)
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
def reconcile_entry_orders(request):
    pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_ENTRY')
    for trade in pending_trades:
        kite = get_kite(trade.account)
        if not kite: continue
        try:
            order_history = kite.order_history(trade.entry_order_id)
            for order in order_history:
                if order['status'] == 'COMPLETE':
                    trade.status = 'OPEN'
                    trade.entry_price = order['average_price']
                    trade.save()
                    order_logger.info(
                        f"RECONCILED [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}")
                    break
                elif order['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'FAILED'
                    trade.save()
                    order_logger.error(
                        f"RECONCILED [ENTRY FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {order['status_message']}")
                    break
        except Exception as e:
            order_logger.error(
                f"RECONCILED ERROR [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {e}")
    return redirect('dashboard')


@login_required
def reconcile_exit_orders(request):
    pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_EXIT')
    for trade in pending_trades:
        kite = get_kite(trade.account)
        if not kite: continue
        try:
            order_history = kite.order_history(trade.exit_order_id)
            for order in order_history:
                if order['status'] == 'COMPLETE':
                    trade.status = 'CLOSED'
                    trade.exit_price = order['average_price']
                    trade.save()
                    order_logger.info(
                        f"RECONCILED [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}")
                    break
                elif order['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                    trade.save()
                    order_logger.error(
                        f"RECONCILED [EXIT FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {order['status_message']}")
                    break
        except Exception as e:
            order_logger.error(
                f"RECONCILED ERROR [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {e}")
    return redirect('dashboard')


@login_required
def volatility_dashboard(request):
    context = {}
    try:
        superuser_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not superuser_account or not superuser_account.access_token:
            messages.error(request, "Superuser master account is not connected. Cannot fetch live index data.")
            return render(request, 'trading/volatility_dashboard.html', context)
        kite = get_kite(superuser_account)
        nfo_instruments = kite.instruments("NFO")
        quotes = kite.quote(["NSE:NIFTY 50", "NSE:NIFTY BANK", "NSE:INDIA VIX"])
        nifty_spot = quotes["NSE:NIFTY 50"]['last_price']
        banknifty_spot = quotes["NSE:NIFTY BANK"]['last_price']
        india_vix = quotes["NSE:INDIA VIX"]['last_price']
        custom_vix = request.GET.get('custom_vix')
        if custom_vix:
            adjusted_vix = float(custom_vix)
        else:
            adjusted_vix = max(india_vix, 16.0)
        daily_volatility_pct = adjusted_vix / math.sqrt(252)
        weekly_volatility_pct = adjusted_vix / math.sqrt(52)
        monthly_volatility_pct = adjusted_vix / math.sqrt(12)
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
    return render(request, 'trading/academy.html')

@login_required
def contact_view(request):
    return render(request, 'trading/documentation/contact.html')

def user_guide_view(request):
    return render(request, 'trading/documentation/user_guide.html')

def api_setup_guide_view(request):
    return render(request, 'trading/documentation/api_setup_guide.html')
    
@login_required
def backtester_view(request):
    if 'backtest_job_id' in request.session:
        del request.session['backtest_job_id']
    return render(request, 'trading/backtester.html')

@login_required
def stop_backtest_job(request, job_id):
    if request.method == 'POST':
        try:
            redis_client.set(f"backtest_job:{job_id}:stop_flag", "1", ex=3600)
            return JsonResponse({'status': 'ok', 'message': 'Stop signal sent.'})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)})
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})


@login_required
def get_live_scanner_data(request):
    data = {'gainers': [], 'losers': [], 'market_status': 'closed'}
    try:
        if redis_client:
            data['market_status'] = 'open' if is_market_open() else 'closed'
            scanner_data_raw = redis_client.get('live_scanner_results')
            if scanner_data_raw:
                scanner_data = json.loads(scanner_data_raw)
                data['gainers'] = scanner_data.get('gainers', [])
                data['losers'] = scanner_data.get('losers', [])
    except Exception as e:
        logger.error(f"API Error fetching live scanner data from Redis: {e}")
    return JsonResponse(data)

@login_required
def get_live_nifty50_data(request):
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
    duration = request.GET.get('duration', '30')
    data = {'top_gainers': [], 'top_losers': []}
    try:
        if redis_client:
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
    storage = get_messages(request)
    for message in storage:
        pass
    storage.used = True
    form = CustomAlgoInquiryForm()
    return render(request, 'trading/custom_algotrading_service_page.html', {'form': form})

def submit_inquiry_view(request):
    storage = get_messages(request)
    for message in storage:
        pass
    storage.used = True
    if request.method == 'POST':
        form = CustomAlgoInquiryForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Thank you for your inquiry! We will get back to you shortly.")
            return redirect('custom_solutions')
        else:
            messages.error(request, "There was an error with your submission. Please check the form and try again.")
            return render(request, 'trading/custom_algotrading_service_page.html', {'form': form})
    return redirect('custom_solutions')

@login_required
def place_basket_order(request):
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
            call_order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR,
                exchange=kite.EXCHANGE_NFO,
                tradingsymbol=call_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL,
                quantity=lots * call_instrument['lot_size'],
                product=kite.PRODUCT_NRML,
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
            put_order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR,
                exchange=kite.EXCHANGE_NFO,
                tradingsymbol=put_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL,
                quantity=lots * put_instrument['lot_size'],
                product=kite.PRODUCT_NRML,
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

@login_required
def place_manual_fo_trade(request):
    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        trade_type = request.POST.get('trade_type')
        option_type = request.POST.get('option_type', '')
        user = request.user
        if not is_market_open():
            messages.error(request, "Market is closed. Cannot place manual trades.")
            return redirect('fo_dashboard')
        primary_account = Account.objects.filter(user=user, is_master=True).first()
        if not primary_account or not primary_account.access_token:
            messages.error(request, "Primary trading account not connected.")
            return redirect('fo_dashboard')
        kite = get_kite(primary_account)
        try:
            if trade_type == 'FUTURE':
                instruments = kite.instruments("NFO")
                today = date.today()
                future_instruments = [inst for inst in instruments if inst['name'] == symbol and inst['instrument_type'] == 'FUT' and inst['expiry'] >= today]
                if not future_instruments:
                    raise Exception(f"No future contracts found for {symbol}.")
                future_instruments.sort(key=lambda x: x['expiry'])
                future_contract = future_instruments[0]
                ltp_data = kite.ltp(f"NFO:{future_contract['tradingsymbol']}")
                ltp = ltp_data[f"NFO:{future_contract['tradingsymbol']}"]["last_price"]
                quantity = future_contract['lot_size'] * primary_account.manual_option_lots
                order_id = kite.place_order(
                    variety=kite.VARIETY_REGULAR,
                    exchange=kite.EXCHANGE_NFO,
                    tradingsymbol=future_contract['tradingsymbol'],
                    transaction_type=request.POST.get('transaction_type'),
                    quantity=quantity,
                    product=kite.PRODUCT_MIS,
                    order_type=kite.ORDER_TYPE_MARKET
                )
                AlgoTrade.objects.create(
                    account=primary_account,
                    symbol=future_contract['tradingsymbol'],
                    transaction_type=request.POST.get('transaction_type'),
                    trade_type='FUTURE',
                    quantity=quantity,
                    entry_order_id=order_id,
                    status='PENDING_ENTRY',
                    entry_price=ltp,
                    trade_group_id=uuid.uuid4().hex
                )
                messages.success(request, f"Future {request.POST.get('transaction_type')} order for {symbol} placed successfully!")
            elif trade_type == 'OPTION':
                stock_ltp_data = kite.ltp(f"NSE:{symbol}")
                stock_ltp = stock_ltp_data[f"NSE:{symbol}"]["last_price"]
                option_symbol, _, lot_size = find_best_option_contract(
                    primary_account,
                    symbol,
                    stock_ltp,
                    option_type,
                    primary_account.manual_option_strike_percentage
                )
                if not option_symbol:
                    raise Exception(f"Could not find a suitable option contract for {symbol} {option_type}.")
                option_ltp_data = kite.ltp(f"NFO:{option_symbol}")
                option_ltp = option_ltp_data[f"NFO:{option_symbol}"]["last_price"]
                if option_ltp <= 0:
                    raise Exception(f"Option {option_symbol} is illiquid.")
                quantity = primary_account.manual_option_lots * lot_size
                transaction_type_from_form = request.POST.get('transaction_type')
                order_id, final_status, avg_price, msg = place_option_order_with_retry(
                    kite,
                    tradingsymbol=option_symbol,
                    quantity=quantity,
                    transaction_type=transaction_type_from_form,
                    product_type=kite.PRODUCT_MIS
                )
                if final_status == 'COMPLETE':
                    AlgoTrade.objects.create(
                        account=primary_account,
                        symbol=option_symbol,
                        transaction_type=transaction_type_from_form,
                        trade_type='OPTION',
                        quantity=quantity,
                        entry_order_id=order_id,
                        status='OPEN',
                        entry_price=avg_price,
                        trade_group_id=uuid.uuid4().hex
                    )
                    messages.success(request, f"Option {transaction_type_from_form} order for {option_symbol} executed.")
                else:
                    raise Exception(f"Order failed: {msg}")
        except Exception as e:
            messages.error(request, f"Error placing trade: {e}")
            logger.error(f"Manual F&O Trade Failed: {e}", exc_info=True)
        return redirect('fo_dashboard')


def fo_dashboard(request, extra_path=None):
    context = {}
    return render(request, 'trading/fo_dashboard.html', context)

@csrf_exempt
def get_fo_dashboard_data(request):
    data = {
        'top_sectors': [],
        'bottom_sectors': [],
        'fno_gainers': [],
        'fno_losers': []
    }
    
    # Helper to fix key names from websockets.py output (assuming it uses 'day_open'/'day_high'/'day_low' 
    # for compatibility with other trading engines, while the frontend expects 'open'/'high'/'low').
    def _normalize_stock_keys(stock_list):
        """Remaps 'day_open', 'day_high', 'day_low' to 'open', 'high', 'low'."""
        if not stock_list:
            return []
        
        normalized_list = []
        for stock in stock_list:
            normalized_stock = stock.copy()
            
            # Use .pop() to move the value and remove the old key efficiently
            if 'day_open' in normalized_stock:
                normalized_stock['open'] = normalized_stock.pop('day_open')
            if 'day_high' in normalized_stock:
                normalized_stock['high'] = normalized_stock.pop('day_high')
            if 'day_low' in normalized_stock:
                normalized_stock['low'] = normalized_stock.pop('day_low')
            
            normalized_list.append(normalized_stock)
        return normalized_list
    
    try:
        if redis_client:
            top_sectors_raw = redis_client.get('top_sectors')
            bottom_sectors_raw = redis_client.get('bottom_sectors')
            fno_gainers_raw = redis_client.get('fno_gainers')
            fno_losers_raw = redis_client.get('fno_losers')
            
            if top_sectors_raw and bottom_sectors_raw and fno_gainers_raw and fno_losers_raw:
                data['top_sectors'] = json.loads(top_sectors_raw)
                data['bottom_sectors'] = json.loads(bottom_sectors_raw)
                
                raw_gainers = json.loads(fno_gainers_raw)
                raw_losers = json.loads(fno_losers_raw)

                # APPLY KEY NORMALIZATION HERE
                data['fno_gainers'] = _normalize_stock_keys(raw_gainers)
                data['fno_losers'] = _normalize_stock_keys(raw_losers)
                
                logger.info("F&O dashboard data fetched and normalized from Redis cache.")
                return JsonResponse(data)
                
            logger.warning("Redis cache is empty or unavailable. Falling back to database query.")
        latest_timestamp = CandleStick.objects.aggregate(Max('timestamp'))['timestamp__max']
        if not latest_timestamp:
            return JsonResponse(data)
            
        latest_candles = CandleStick.objects.filter(timestamp=latest_timestamp)
        all_stocks_data = []
        for candle in latest_candles:
            if candle.open and candle.open != 0:
                change_pct = ((candle.close - candle.open) / candle.open) * 100
            else:
                change_pct = 0
            # NOTE: DB data already uses the correct keys ('open', 'high', 'low')
            stock_info = {
                'symbol': candle.symbol,
                'price': candle.close,
                'open': candle.open,
                'high': candle.high,
                'low': candle.low,
                'change': change_pct
            }
            all_stocks_data.append(stock_info)
            
        fno_gainers = [
            s for s in all_stocks_data
            if s['symbol'] in settings.SIMULATION_FNO_STOCKS and s['change'] >= 0
        ]
        fno_losers = [
            s for s in all_stocks_data
            if s['symbol'] in settings.SIMULATION_FNO_STOCKS and s['change'] < 0
        ]
        fno_gainers.sort(key=lambda x: x['change'], reverse=True)
        fno_losers.sort(key=lambda x: x['change'])
        
        data['fno_gainers'] = fno_gainers[:10]
        data['fno_losers'] = fno_losers[:10]
        
        top_sectors_raw = redis_client.get('top_sectors')
        bottom_sectors_raw = redis_client.get('bottom_sectors')
        if top_sectors_raw:
            data['top_sectors'] = json.loads(top_sectors_raw)
        if bottom_sectors_raw:
            data['bottom_sectors'] = json.loads(bottom_sectors_raw)
            
    except Exception as e:
        logger.error(f"Error fetching F&O dashboard data: {e}", exc_info=True)
        return JsonResponse(data)
        
    return JsonResponse(data)




try:
    # Use the BTST stock universe from settings.py
    BTST_STOCK_UNIVERSE = settings.BTST_STOCK_UNIVERSE
except AttributeError:
    # Fallback list if the setting is not found
    BTST_STOCK_UNIVERSE = [
        'TCS', 'INFY', 'HCLTECH', 'WIPRO', 'RELIANCE', 'HDFCBANK',
        'ICICIBANK', 'HDFC', 'BAJFINANCE', 'LT', 'ITC', 'TITAN'
    ]

@login_required
@user_passes_test(is_superuser_only)
def btst_dashboard_view(request):
    logger.info(f"BTST: Superuser {request.user.username} is accessing the BTST dashboard.")
    try:
        batches = UserBatch.objects.all().prefetch_related('members__profile')
        context = {
            'batches': batches,
            'all_users': User.objects.filter(is_superuser=False).select_related('profile'),
            'stock_universe': sorted(BTST_STOCK_UNIVERSE),
            'btst_settings_form': BTSTSettingsForm(instance=request.user.accounts.first()),
        }
        return render(request, 'trading/btst_dashboard.html', context)
    except Exception as e:
        logger.error(f"BTST: Error rendering dashboard for superuser: {e}", exc_info=True)
        messages.error(request, "Failed to load the BTST dashboard. Please check the logs.")
        return redirect('dashboard')


@login_required
@user_passes_test(is_superuser_only)
@require_http_methods(["GET"])
def btst_search_symbols(request):
    query = request.GET.get('query', '').upper()
    logger.info(f"BTST: Superuser searching for symbols with query: '{query}'.")
    
    if len(query) < 2:
        return JsonResponse({'symbols': []})

    try:
        watchlist_obj, created = BTSTWatchlist.objects.get_or_create(user=request.user)
        current_watchlist = set(watchlist_obj.symbols)
        matching_symbols=current_watchlist
        instrument_map = get_instrument_map_from_cache()
        
        all_symbols = set(BTST_STOCK_UNIVERSE)
        
        if instrument_map:
            for token, data in instrument_map.items():
                if data.get('exchange') == 'NSE' and 'symbol' in data:
                    all_symbols.add(data['symbol'])
        
        matching_symbols = [
            s for s in sorted(list(all_symbols))
            if s.startswith(query) and s not in current_watchlist
        ]
        
        return JsonResponse({'symbols': matching_symbols})
    except Exception as e:
        logger.error(f"BTST: Error searching for symbols: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'Failed to search for symbols.'}, status=500)

@login_required
@user_passes_test(is_superuser_only)
@require_http_methods(["GET", "POST", "DELETE"])
def btst_watchlist_api(request):
    try:
        watchlist_obj, created = BTSTWatchlist.objects.get_or_create(user=request.user)

        if request.method == "GET":
            return JsonResponse({'watchlist': watchlist_obj.symbols})

        elif request.method == "POST":
            data = json.loads(request.body)
            symbol = data.get('symbol', '').upper().strip()
            if not symbol:
                return JsonResponse({'status': 'error', 'message': 'Symbol not provided.'}, status=400)
            
            if symbol not in BTST_STOCK_UNIVERSE:
                return JsonResponse({'status': 'error', 'message': f'Symbol "{symbol}" is not in the BTST universe.'}, status=400)
                
            if symbol in watchlist_obj.symbols:
                return JsonResponse({'status': 'warning', 'message': f'{symbol} is already in the watchlist.'}, status=200)

            watchlist_obj.symbols.append(symbol)
            watchlist_obj.save()
            logger.info(f"BTST: Superuser {request.user.username} added {symbol} to watchlist.")
            return JsonResponse({'status': 'success', 'message': f'{symbol} added to watchlist.'}, status=201)

        elif request.method == "DELETE":
            data = json.loads(request.body)
            symbol = data.get('symbol', '').upper().strip()
            if not symbol:
                return JsonResponse({'status': 'error', 'message': 'Symbol not provided.'}, status=400)
            
            if symbol in watchlist_obj.symbols:
                watchlist_obj.symbols.remove(symbol)
                watchlist_obj.save()
                logger.info(f"BTST: Superuser {request.user.username} removed {symbol} from watchlist.")
                return JsonResponse({'status': 'success', 'message': f'{symbol} removed from watchlist.'}, status=200)
            else:
                return JsonResponse({'status': 'warning', 'message': f'{symbol} is not in the watchlist.'}, status=404)
    
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
    except Exception as e:
        logger.error(f"BTST: API error - {request.method} request failed: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)

@login_required
@user_passes_test(is_superuser_only)
@require_http_methods(["GET", "POST", "DELETE"])
def btst_manage_batches(request, batch_id=None):
    if request.method == "GET":
        try:
            batches = UserBatch.objects.all().prefetch_related('members').values('id', 'name', 'members__username', 'members__id')
            batches_data = {}
            for batch in batches:
                batch_id = batch['id']
                if batch_id not in batches_data:
                    batches_data[batch_id] = {
                        'id': batch_id,
                        'name': batch['name'],
                        'members': []
                    }
                if batch['members__id']:
                    batches_data[batch_id]['members'].append({
                        'id': batch['members__id'],
                        'username': batch['members__username']
                    })
            return JsonResponse({'batches': list(batches_data.values())})
        except Exception as e:
            logger.error(f"BTST: Error fetching batches: {e}", exc_info=True)
            return JsonResponse({'status': 'error', 'message': 'Failed to fetch batches.'}, status=500)

    elif request.method == "POST":
        try:
            data = json.loads(request.body)
            name = data.get('name', '').strip()
            if not name:
                return JsonResponse({'status': 'error', 'message': 'Batch name cannot be empty.'}, status=400)
            
            if UserBatch.objects.filter(name=name).exists():
                return JsonResponse({'status': 'error', 'message': f'A batch named "{name}" already exists.'}, status=409)

            new_batch = UserBatch.objects.create(name=name)
            logger.info(f"BTST: Superuser {request.user.username} created a new batch: {new_batch.name}")
            return JsonResponse({'status': 'success', 'message': f'Batch "{name}" created successfully.', 'id': new_batch.id}, status=201)
        
        except json.JSONDecodeError:
            return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
        except Exception as e:
            logger.error(f"BTST: Error creating new batch: {e}", exc_info=True)
            return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)
    
    elif request.method == "DELETE":
        try:
            if not batch_id:
                return JsonResponse({'status': 'error', 'message': 'Batch ID is required for deletion.'}, status=400)
                
            batch = get_object_or_404(UserBatch, id=batch_id)
            batch_name = batch.name
            batch.delete()
            logger.info(f"BTST: Superuser {request.user.username} deleted batch: {batch_name}")
            return JsonResponse({'status': 'success', 'message': f'Batch "{batch_name}" deleted successfully.'}, status=200)
        
        except Exception as e:
            logger.error(f"BTST: Error deleting batch {batch_id}: {e}", exc_info=True)
            return JsonResponse({'status': 'error', 'message': 'An internal server error occurred during deletion.'}, status=500)

@login_required
@user_passes_test(is_superuser_only)
@require_POST
def btst_add_member_to_batch(request):
    try:
        data = json.loads(request.body)
        batch_id = data.get('batch_id')
        user_id = data.get('user_id')

        if not batch_id or not user_id:
            return JsonResponse({'status': 'error', 'message': 'Batch ID and User ID are required.'}, status=400)

        batch = get_object_or_404(UserBatch, id=batch_id)
        user = get_object_or_404(User, id=user_id)
        
        if batch.members.filter(id=user_id).exists():
            return JsonResponse({'status': 'warning', 'message': f'User {user.username} is already a member of this batch.'}, status=200)

        batch.members.add(user)
        logger.info(f"BTST: Added user {user.username} to batch {batch.name}")
        return JsonResponse({'status': 'success', 'message': f'User {user.username} added to batch {batch.name}.'}, status=200)

    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
    except Exception as e:
        logger.error(f"BTST: Error adding member to batch: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)
        
@login_required
@user_passes_test(is_superuser_only)
@require_POST
def btst_remove_member_from_batch(request):
    try:
        data = json.loads(request.body)
        batch_id = data.get('batch_id')
        user_id = data.get('user_id')
        
        if not batch_id or not user_id:
            return JsonResponse({'status': 'error', 'message': 'Batch ID and User ID are required.'}, status=400)
            
        batch = get_object_or_404(UserBatch, id=batch_id)
        user = get_object_or_404(User, id=user_id)
        
        batch.members.remove(user)
        logger.info(f"BTST: Removed user {user.username} from batch {batch.name}")
        return JsonResponse({'status': 'success', 'message': f'User {user.username} removed from batch {batch.name}.'}, status=200)

    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
    except Exception as e:
        logger.error(f"BTST: Error removing member from batch: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)


@login_required
@user_passes_test(is_superuser_only)
@require_http_methods(["GET"])
def get_all_regular_users(request):
    try:
        all_users = User.objects.filter(is_superuser=False).prefetch_related('btst_batches')
        
        users_data = []
        for user in all_users:
            batches_list = [batch.name for batch in user.btst_batches.all()]
            users_data.append({
                'id': user.id,
                'username': user.username,
                'batches': batches_list
            })
            
        return JsonResponse({'users': users_data})
    except Exception as e:
        logger.error(f"BTST: Error fetching regular users: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'Failed to fetch user list.'}, status=500)

@login_required
@user_passes_test(is_superuser_only)
@require_POST
def btst_deploy_trade(request):
    data = json.loads(request.body)
    symbol = data.get('symbol')
    batch_id = data.get('batch_id')
    
    if not symbol or not batch_id:
        return JsonResponse({'status': 'error', 'message': 'Symbol and Batch ID are required.'}, status=400)
    
    try:
        batch = get_object_or_404(UserBatch, id=batch_id)
        batch_members_accounts = Account.objects.filter(user__in=batch.members.all(), is_btst_active=True, access_token__isnull=False)

        if not batch_members_accounts.exists():
            return JsonResponse({'status': 'error', 'message': 'No active BTST users in this batch.'}, status=404)
        
        success_list, error_list = [], []
        
        for account in batch_members_accounts:
            trade = None # Initialize trade variable
            try:
                kite_client = get_kite(account)
                
                ltp_data = kite_client.ltp(f"NSE:{symbol}")
                ltp = ltp_data.get(f"NSE:{symbol}", {}).get('last_price')
                if not ltp:
                    raise Exception("Could not fetch live price for symbol.")

                trade_capital = account.btst_capital or 0
                quantity = math.floor(trade_capital / ltp)
                
                if quantity == 0:
                    raise Exception("Insufficient capital for BTST trade.")
                
                # Step 1: Create a database record with a PENDING_ORDER status
                with transaction.atomic():
                    trade = BTSTTrade.objects.create(
                        account=account,
                        symbol=symbol,
                        transaction_type='BUY',
                        quantity=quantity,
                        status='PENDING_ORDER',
                        batch=batch
                    )
                    logger.info(f"BTST: Placing order for {account.user.username} qty={quantity} symbol={symbol} (trade_id={trade.id})")

                    # Step 2: Place the external order
                    order_id = kite_client.place_order(
                        variety=kite_client.VARIETY_REGULAR,
                        exchange=kite_client.EXCHANGE_NSE,
                        tradingsymbol=symbol,
                        transaction_type=kite_client.TRANSACTION_TYPE_BUY,
                        quantity=quantity,
                        product=kite_client.PRODUCT_CNC,
                        order_type=kite_client.ORDER_TYPE_MARKET
                    )

                    # Step 3: Update the trade record with the order ID and new status
                    trade.entry_order_id = order_id
                    trade.status = 'PENDING_ENTRY'
                    trade.save(update_fields=['entry_order_id', 'status'])
                
                logger.info(f"BTST: Order placed for {account.user.username}. order_id={order_id}, trade_id={trade.id}")
                success_list.append(f"Trade for {account.user.username} placed. Order ID: {order_id}")

            except Exception as e:
                # If an error occurs, try to update the trade status to FAILED
                try:
                    if trade and trade.id:
                        trade.status = 'FAILED'
                        trade.save(update_fields=['status'])
                except Exception:
                    logger.exception("Failed to update trade status to FAILED")

                error_list.append(f"Failed for {account.user.username}: {e}")
                logger.exception(f"BTST: Error while placing trade for {account.user.username}: {e}")
        
        message = f"BTST Deploy for {symbol} to batch {batch.name} complete. Successes: {len(success_list)}, Failures: {len(error_list)}."
        logger.info(f"BTST: {message}")
        
        if error_list:
            return JsonResponse({'status': 'partial_success', 'message': message, 'errors': error_list}, status=207)
        return JsonResponse({'status': 'ok', 'message': message})

    except Exception as e:
        logger.error(f"BTST: Critical error during trade deployment: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'Internal server error during trade deployment.'}, status=500)


@login_required
@user_passes_test(is_superuser_only)
@require_POST
def btst_square_off_trade(request):
    data = json.loads(request.body)
    trade_id = data.get('trade_id')

    if not trade_id:
        return JsonResponse({'status': 'error', 'message': 'Trade ID is required.'}, status=400)
    
    try:
        trade = get_object_or_404(BTSTTrade, id=trade_id)
        
        if trade.status != 'OPEN':
             return JsonResponse({'status': 'warning', 'message': f'Trade {trade.id} is not open and cannot be squared off.'}, status=200)

        kite_client = get_kite(trade.account)
        if not kite_client:
            raise Exception(f"Account for {trade.account.user.username} not connected.")

        order_id = kite_client.place_order(
            variety=kite_client.VARIETY_REGULAR,
            exchange=kite_client.EXCHANGE_NSE,
            tradingsymbol=trade.symbol,
            transaction_type=kite_client.TRANSACTION_TYPE_SELL,
            quantity=trade.filled_quantity,
            product=kite_client.PRODUCT_CNC,
            order_type=kite_client.ORDER_TYPE_MARKET
        )
        
        with transaction.atomic():
            trade.status = 'PENDING_EXIT'
            trade.exit_order_id = order_id
            trade.save()
        
        message = f"Square off order for trade {trade.id} placed successfully. Order ID: {order_id}."
        logger.info(f"BTST: {message}")
        return JsonResponse({'status': 'ok', 'message': message})

    except Exception as e:
        logger.error(f"BTST: Critical error during individual square off: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'Internal server error during square off.'}, status=500)


@login_required
@user_passes_test(is_superuser_only)
@require_POST
def btst_square_off_all_symbol_trades(request):
    data = json.loads(request.body)
    symbol = data.get('symbol')

    if not symbol:
        return JsonResponse({'status': 'error', 'message': 'Symbol is required.'}, status=400)
    
    try:
        trades_to_close = BTSTTrade.objects.filter(symbol=symbol, status='OPEN')
        
        if not trades_to_close.exists():
            return JsonResponse({'status': 'ok', 'message': f'No open BTST positions for {symbol}.'})

        success_count, error_list = 0, []
        
        for trade in trades_to_close:
            try:
                kite_client = get_kite(trade.account)
                if not kite_client:
                    raise Exception(f"Account for {trade.account.user.username} not connected.")

                order_id = kite_client.place_order(
                    variety=kite_client.VARIETY_REGULAR,
                    exchange=kite_client.EXCHANGE_NSE,
                    tradingsymbol=trade.symbol,
                    transaction_type=kite_client.TRANSACTION_TYPE_SELL,
                    quantity=trade.filled_quantity,
                    product=kite_client.PRODUCT_CNC,
                    order_type=kite_client.ORDER_TYPE_MARKET
                )
                
                with transaction.atomic():
                    trade.status = 'PENDING_EXIT'
                    trade.exit_order_id = order_id
                    trade.save()
                
                success_count += 1
            except Exception as e:
                error_list.append(f"Failed for user {trade.account.user.username}, trade {trade.id}: {e}")
        
        message = f"Bulk square off for {symbol} complete. Successes: {success_count}, Failures: {len(error_list)}."
        logger.info(f"BTST: {message}")

        if error_list:
            return JsonResponse({'status': 'partial_success', 'message': message, 'errors': error_list}, status=207)
        return JsonResponse({'status': 'ok', 'message': message})

    except Exception as e:
        logger.error(f"BTST: Critical error during bulk square off: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'Internal server error during bulk square off.'}, status=500)


@login_required
@user_passes_test(is_superuser_only)
@require_http_methods(["GET"])
def btst_get_open_positions(request):
    try:
        # Fetch trades that are either pending entry or open
        open_positions = BTSTTrade.objects.filter(status__in=['OPEN', 'PENDING_ENTRY', 'PENDING_EXIT']).values(
            'id', 'symbol', 'quantity', 'filled_quantity', 'entry_price', 'status', 'batch_id', 'batch__name', 'entry_time'
        )
        return JsonResponse({'trades': list(open_positions)})
    except Exception as e:
        logger.error(f"BTST: Error fetching open positions: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'Failed to fetch open positions.'}, status=500)

def reconcile_btst_trades_command():
    logger.info("Starting BTST trade reconciliation...")

    # Reconciliation for Pending Entries
    pending_entries = BTSTTrade.objects.filter(status='PENDING_ENTRY')
    for trade in pending_entries:
        kite_client = None # Initialize client outside try block
        try:
            kite_client = get_kite(trade.account)
            if not kite_client:
                logger.error(f"Kite client not initialized for user {trade.account.user.username}. Skipping entry reconciliation.")
                continue
            
            trade_reconciled = False
            
            # Use a retry loop to handle API latency
            for i in range(3): # Attempt up to 3 times
                try:
                    positions_data = kite_client.positions()
                    intraday_positions = positions_data.get('day', [])
                    net_positions = positions_data.get('net', [])

                    all_positions = intraday_positions + net_positions
                    
                    logger.info(f"Attempt {i+1} for trade {trade.id}: Checking for symbol {trade.symbol} in positions and holdings...")
                    
                    for position in all_positions:
                        if (position.get('tradingsymbol') == trade.symbol and 
                            position.get('quantity') == trade.quantity):
                            
                            trade.status = 'OPEN'
                            trade.filled_quantity = position.get('quantity')
                            trade.entry_price = position.get('average_price')
                            trade.entry_time = timezone.now()
                            trade.save()
                            logger.info(f"SUCCESS: Trade {trade.id} reconciled. Found in positions. Status updated to OPEN.")
                            trade_reconciled = True
                            break # Exit inner position loop
                    
                    if trade_reconciled:
                        break # Exit retry loop
                except Exception as e:
                    logger.warning(f"Reconciliation attempt {i+1} failed for trade {trade.id}: {e}. Retrying in 5 seconds...")
                    time.sleep(5)
            
            if trade_reconciled:
                continue

            # Fallback: Check order history for a 'COMPLETE' status
            try:
                order_data = kite_client.order_history(order_id=trade.entry_order_id)
                # Check if the last entry in the order history list is "COMPLETE"
                if order_data and order_data[-1].get('status') == 'COMPLETE':
                    trade.status = 'OPEN'
                    trade.filled_quantity = order_data[-1].get('filled_quantity')
                    trade.entry_price = order_data[-1].get('average_price')
                    trade.entry_time = timezone.now()
                    trade.save()
                    logger.info(f"SUCCESS: Trade {trade.id} reconciled via order history. Status updated to OPEN.")
            except Exception as e:
                 logger.error(f"Error checking order history for trade {trade.id}: {e}", exc_info=True)
                
        except Exception as e:
            logger.error(f"Critical error during reconciliation of entry trade {trade.id}: {e}", exc_info=True)

    # Reconciliation for Pending Exits
    pending_exits = BTSTTrade.objects.filter(status='PENDING_EXIT')
    for trade in pending_exits:
        try:
            kite_client = get_kite(trade.account)
            if not kite_client:
                logger.error(f"Kite client not initialized for user {trade.account.user.username}. Skipping exit reconciliation.")
                continue

            order_data = kite_client.order_history(order_id=trade.exit_order_id)
            
            if not order_data:
                logger.warning(f"Exit Order ID {trade.exit_order_id} not found for user {trade.account.user.username}. Skipping.")
                continue

            order_status = order_data[-1].get('status')
            if order_status == 'COMPLETE':
                trade.status = 'CLOSED'
                trade.exit_price = order_data[-1].get('average_price')
                trade.exit_time = timezone.now()
                trade.save()
                logger.info(f"SUCCESS: Trade {trade.id} for {trade.symbol} successfully squared off and closed.")
            elif order_status == 'REJECTED':
                trade.status = 'OPEN'
                trade.exit_order_id = None
                trade.save()
                logger.warning(f"WARNING: Exit order for trade {trade.id} was rejected. Status reverted to OPEN.")
        except Exception as e:
            logger.error(f"Error during reconciliation of exit trade {trade.id}: {e}", exc_info=True)

    logger.info("BTST trade reconciliation complete.")
@login_required
def get_cb_trades_data(request):
    """
    Returns live data for open/pending CashBreakoutTrade positions (Long Buy), 
    including P&L and R:R status (CSL-free version).
    """
    data = {'open_trades': [], 'total_net_pnl': 0.0, 'total_realized_pnl': 0.0}
    live_ohlc_data = {}
    total_unrealized_pnl = 0.0

    primary_account = request.user.accounts.first()
    if not primary_account:
        return JsonResponse(data)

    try:
        if redis_client:
            live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
            
            today_str = datetime.now(IST).date().isoformat()
            daily_pnl_key = f"cb_daily_realized_pnl:{primary_account.id}:{today_str}"
            data['total_realized_pnl'] = float(redis_client.get(daily_pnl_key) or 0.0)

    except Exception as e:
        logger.error(f"CB API: Failed to load live OHLC or realized P&L data: {e}")

    trades_qs = CashBreakoutTrade.objects.filter(
        user=request.user, 
        status__in=['PENDING_ENTRY', 'OPEN', 'PENDING_EXIT']
    ).order_by('-entry_time')

    for trade in trades_qs:
        symbol = trade.symbol
        entry_price_val = trade.entry_price or 0.0
        stop_level_val = trade.stop_level or 0.0

        ltp = live_ohlc_data.get(symbol, {}).get('ltp', entry_price_val)
        pnl = 0.0
        current_rr = 0.0
        
        # P&L Calculation (Long)
        if trade.status == 'OPEN' and entry_price_val and trade.quantity and stop_level_val:
            pnl = (ltp - entry_price_val) * trade.quantity
            total_unrealized_pnl += pnl

            # R:R Calculation (Risk is Entry Price - Fixed Stop Level)
            risk_per_share = entry_price_val - stop_level_val
            if risk_per_share > 0:
                current_profit_per_share = ltp - entry_price_val
                current_rr = current_profit_per_share / risk_per_share
        
        # Determine current R:R threshold state for UI notification
        rr_status = ""
        if current_rr >= 1.5:
            rr_status = "1.50R"
        elif current_rr >= 1.25:
            rr_status = "1.25R"

        data['open_trades'].append({
            'id': trade.id,
            'symbol': symbol,
            'status': trade.status,
            'status_display': trade.get_status_display(),
            'quantity': trade.quantity,
            'entry_price': trade.entry_price,
            'stop_level': trade.stop_level,
            'target_level': trade.target_level,
            'ltp': ltp,
            'pnl': round(pnl, 2),
            'entry_time': trade.entry_time.astimezone(IST).strftime('%H:%M:%S') if trade.entry_time else 'N/A',
            'current_rr': round(current_rr, 2),
            'rr_status': rr_status, 
            # CSL Fields removed completely
        })

    data['total_net_pnl'] = round(data['total_realized_pnl'] + total_unrealized_pnl, 2)
    return JsonResponse(data)

# --- NEW VIEW: Get Breakdown Trades Data ---
@login_required
def get_cbd_trades_data(request):
    """
    Returns live data for open/pending CashBreakdownTrade positions (Short Sell), 
    including P&L and R:R status.
    """
    data = {'open_trades': [], 'total_net_pnl': 0.0, 'total_realized_pnl': 0.0}
    live_ohlc_data = {}
    total_unrealized_pnl = 0.0

    primary_account = request.user.accounts.first()
    if not primary_account:
        return JsonResponse(data)

    try:
        if redis_client:
            live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
            
            today_str = datetime.now(IST).date().isoformat()
            # Use the Breakdown engine's specific P&L key
            daily_pnl_key = f"cbd_daily_realized_pnl:{primary_account.id}:{today_str}"
            data['total_realized_pnl'] = float(redis_client.get(daily_pnl_key) or 0.0)

    except Exception as e:
        logger.error(f"CBD API: Failed to load live OHLC or realized P&L data: {e}")

    # Fetch active trades for the user
    trades_qs = CashBreakdownTrade.objects.filter(
        user=request.user, 
        status__in=['PENDING_ENTRY', 'OPEN', 'PENDING_EXIT']
    ).order_by('-entry_time')

    for trade in trades_qs:
        symbol = trade.symbol
        entry_price_val = trade.entry_price or 0.0
        stop_level_val = trade.stop_level or 0.0

        ltp = live_ohlc_data.get(symbol, {}).get('ltp', entry_price_val)
        pnl = 0.0
        current_rr = 0.0
        
        # P&L Calculation (Short Sell: Entry - LTP)
        if trade.status == 'OPEN' and entry_price_val and trade.quantity and stop_level_val:
            pnl = (entry_price_val - ltp) * trade.quantity
            total_unrealized_pnl += pnl

            # R:R Calculation (Risk is Stop Level - Entry Price)
            risk_per_share = stop_level_val - entry_price_val
            if risk_per_share > 0:
                current_profit_per_share = entry_price_val - ltp
                current_rr = current_profit_per_share / risk_per_share
        
        # Determine current R:R threshold state for UI notification
        rr_status = ""
        if current_rr >= 1.5:
            rr_status = "1.50R"
        elif current_rr >= 1.25:
            rr_status = "1.25R"

        data['open_trades'].append({
            'id': trade.id,
            'symbol': symbol,
            'status': trade.status,
            'status_display': trade.get_status_display(),
            'quantity': trade.quantity,
            'entry_price': trade.entry_price,
            'stop_level': trade.stop_level,
            'target_level': trade.target_level,
            'ltp': ltp,
            'pnl': round(pnl, 2),
            'entry_time': trade.entry_time.astimezone(IST).strftime('%H:%M:%S') if trade.entry_time else 'N/A',
            'current_rr': round(current_rr, 2),
            'rr_status': rr_status, 
        })

    data['total_net_pnl'] = round(data['total_realized_pnl'] + total_unrealized_pnl, 2)
    return JsonResponse(data)


@login_required
@require_POST
@transaction.atomic
def square_off_cb_trade(request, trade_id):
    """
    FIXED: Initiates a market exit for a specific CashBreakoutTrade (Long Buy, exit SELL).
    Ensures the PENDING_EXIT status and Redis set update are atomic, guaranteeing
    the engine's reconciliation picks up the order quickly.
    """
    try:
        trade = get_object_or_404(CashBreakoutTrade, id=trade_id, user=request.user, status='OPEN')
        
        # 1. Check if the trade is already exiting
        if redis_client.sismember(CashBreakoutTrade.exiting_trades_set, trade.id):
             return JsonResponse({'status': 'warning', 'message': 'Exit already in progress.'})

        primary_account = trade.account
        kite = get_kite(primary_account)

        if not kite:
            raise Exception("Account not connected.")

        exit_transaction_type = kite.TRANSACTION_TYPE_SELL 
        
        # 2. Place the order
        order_id = kite.place_order(
            variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
            tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
            quantity=trade.quantity, product=kite.PRODUCT_MIS,
            order_type=kite.ORDER_TYPE_MARKET
        )

        # 3. Update DB and Redis atomically 
        with transaction.atomic():
            trade_to_update = CashBreakoutTrade.objects.select_for_update().get(id=trade_id)
            trade_to_update.status = 'PENDING_EXIT'
            trade_to_update.exit_order_id = order_id
            trade_to_update.exit_reason = 'Manual Dashboard Exit'
            trade_to_update.save()
            
            # Critical step: Add to the exiting set for the engine to monitor
            redis_client.sadd(CashBreakoutTrade.exiting_trades_set, trade_to_update.id)

        logger.info(f"CB API: Manual EXIT placed for {trade.symbol}, ID: {trade_id}, Order: {order_id}. Status set to PENDING_EXIT.")
        
        # The engine will now handle the final transition from PENDING_EXIT to CLOSED.
        return JsonResponse({'status': 'ok', 'message': f"Exit order placed for {trade.symbol}. Status: PENDING_EXIT."})

    except ObjectDoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Trade not found or not open.'}, status=404)
    except Exception as e:
        logger.error(f"CB API: Manual square off failed for trade {trade_id}: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

# --- NEW VIEW: Square Off Breakdown Trade ---
@login_required
@require_POST
@transaction.atomic
def square_off_cbd_trade(request, trade_id):
    """Initiates a market exit for a specific CashBreakdownTrade (Short Sell, exit BUY)."""
    try:
        # Use CashBreakdownTrade model
        trade = get_object_or_404(CashBreakdownTrade, id=trade_id, user=request.user, status='OPEN')
        
        # Check if the trade is already exiting
        if redis_client.sismember(CashBreakdownTrade.exiting_trades_set, trade.id):
             return JsonResponse({'status': 'warning', 'message': 'Exit already in progress.'})

        primary_account = trade.account
        kite = get_kite(primary_account)

        if not kite:
            raise Exception("Account not connected.")

        # Place BUY order to close the SELL position
        exit_transaction_type = kite.TRANSACTION_TYPE_BUY 
        
        order_id = kite.place_order(
            variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
            tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
            quantity=trade.quantity, product=kite.PRODUCT_MIS,
            order_type=kite.ORDER_TYPE_MARKET
        )

        trade.status = 'PENDING_EXIT'
        trade.exit_order_id = order_id
        trade.exit_reason = 'Manual Dashboard Exit'
        trade.save()
        
        # Update Redis set to ensure monitor/reconcile loops know this trade is pending exit
        redis_client.sadd(CashBreakdownTrade.exiting_trades_set, trade.id)

        logger.info(f"CBD API: Manual EXIT placed for {trade.symbol}, ID: {trade.id}, Order: {order_id}")
        
        return JsonResponse({'status': 'ok', 'message': f"Exit order placed for {trade.symbol} (Short)."})

    except ObjectDoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Trade not found or not open.'}, status=404)
    except Exception as e:
        logger.error(f"CBD API: Manual square off failed for trade {trade_id}: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@user_passes_test(is_superuser_only)
@require_http_methods(["POST"])
def btst_log_api(request):
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            message = data.get('message')
            status = data.get('status', 'info')
            if message:
                BTSTLog.objects.create(message=message, status=status)
                return JsonResponse({'status': 'ok', 'message': 'Log saved successfully.'}, status=201)
            return JsonResponse({'status': 'error', 'message': 'Message is required.'}, status=400)
        except json.JSONDecodeError:
            return JsonResponse({'status': 'error', 'message': 'Invalid JSON in request body.'}, status=400)
        except Exception as e:
            logger.error(f"BTST: Failed to save log: {e}", exc_info=True)
            return JsonResponse({'status': 'error', 'message': 'An internal server error occurred.'}, status=500)
            
    elif request.method == "GET":
        try:
            logs = list(BTSTLog.objects.all().values('message', 'status', 'timestamp'))
            # Format timestamp for better readability on the frontend
            for log in logs:
                log['timestamp'] = log['timestamp'].isoformat()
            return JsonResponse({'logs': logs})
        except Exception as e:
            logger.error(f"BTST: Failed to fetch logs: {e}", exc_info=True)
            return JsonResponse({'status': 'error', 'message': 'Failed to fetch logs.'}, status=500)

# Removed the redundant update_csl_settings view as per user request.

@login_required
@user_passes_test(is_superuser_only)
@require_http_methods(["POST"])
def btst_run_reconciliation(request):
    try:
        reconcile_btst_trades_command()
        return JsonResponse({'status': 'success', 'message': 'Reconciliation task triggered.'})
    except Exception as e:
        logger.error(f"BTST: Error manually running reconciliation: {e}", exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'Failed to trigger reconciliation.'}, status=500)