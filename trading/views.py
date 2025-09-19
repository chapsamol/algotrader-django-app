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
# from django.contrib.auth import login, logout
# from django.contrib.auth.decorators import login_required, user_passes_test
# from django.contrib.auth.models import User
# from django.http import HttpResponse, JsonResponse
# from django.core.files.storage import FileSystemStorage
# from django.contrib import messages
# from django.core.management import call_command
# from django.contrib.staticfiles.storage import staticfiles_storage
# from django.utils import timezone
# from kiteconnect import KiteConnect
# from django_otp.plugins.otp_totp.models import TOTPDevice
# from django.contrib.auth.decorators import login_required
# from django.shortcuts import render, redirect
# from django.contrib.auth import authenticate, login
# from django_otp import verify_token
# from django.shortcuts import redirect
# import qrcode
# from io import BytesIO
# import  base64
# from django.views.decorators.csrf import csrf_exempt

# from django.urls import reverse
# from .utils import is_market_open
# from .forms import CustomAlgoInquiryForm
# from django.contrib import messages
# from django.shortcuts  import render, redirect
# from django.contrib.auth.decorators import login_required, user_passes_test
# from django_otp.plugins.otp_totp.models import TOTPDevice
# from .forms import (
#     AccountForm, TradingSettingsForm, LicenseKeyForm, AlgoTradingSettingsForm, 
#     CustomSignupForm, CustomAuthenticationForm, ForgotPasswordStep1Form, ForgotPasswordSecretAnswerForm, ForgotPasswordSetPasswordForm, CustomSetPasswordForm,OptionsTradingSettingsForm,RetestBreakoutSettingsForm
# )
# from .models import Account, Trade, SimulationTrade, LicenseKey, AlgoTrade,ClassRecording ,LiveTrackedTrade
# from .utils import (
#     is_market_open, get_kite, get_strike_step, send_telegram_message, 
#     round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection,get_option_ltp
# )
# from . import simulation
# from django_otp import login as otp_login
# logger = logging.getLogger(__name__)
# order_logger = logging.getLogger('trading.views')
# redis_client = get_redis_connection()
# from django_otp.plugins.otp_totp.models import TOTPDevice
# from django.contrib.auth.forms import SetPasswordForm
# from django.contrib.messages import get_messages
# from django_ratelimit.decorators import ratelimit
# from .models import ChartinkStrategy
# from .forms import ChartinkStrategyForm
# from .utils import send_telegram_message
# from .models import Account, Course, ClassRecording
# from django.utils import timezone
# from django.db import transaction
# from django.http import JsonResponse, HttpResponseBadRequest
# from django.views.decorators.http import require_POST
# from .models import Account ,UserProfile  # adjust import path if needed

# def is_superuser(user):
#     return user.is_superuser

# def home(request):
#     """
#     If the user is authenticated, redirect them to the dashboard.
#     Otherwise, show them the new landing page.
#     """
#     if request.user.is_authenticated:
#         return redirect('dashboard')
#     return render(request, 'trading/landing_page.html')

# # @ratelimit(key='ip', rate='5/m', block=True) 
# # def login_view(request):
# #     if request.user.is_authenticated:
# #         return redirect('dashboard')
# #     # --- FIX: Clear any old messages before rendering the login page ---
# #     storage = get_messages(request)
# #     for message in storage:
# #         pass
# #     storage.used = True
# #     if request.method == 'POST':
# #         form = CustomAuthenticationForm(request, data=request.POST)
# #         if form.is_valid():
# #             username = form.cleaned_data.get('username')
# #             password = form.cleaned_data.get('password')
# #             user = authenticate(request, username=username, password=password)

# #             if user is not None:
# #                 account = Account.objects.filter(user=user).first()
                
# #                 # Case 1: Regular user with 2FA enabled
# #                 if not user.is_superuser and account and account.is_2fa_enabled:
# #                     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
# #                     if device:
# #                         request.session['pre_2fa_user_id'] = user.id
# #                         return redirect('otp_verify')
                
# #                 # Case 2: Superuser (always requires OTP)
# #                 if user.is_superuser:
# #                     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
# #                     if device:
# #                         request.session['pre_2fa_user_id'] = user.id
# #                         return redirect('otp_verify')

# #                 # Case 3: Regular user without 2FA
# #                 login(request, user)
                
# #                 if not user.is_superuser:
# #                     if not TOTPDevice.objects.filter(user=user, confirmed=True).exists():
# #                         request.session['show_2fa_popup'] = True
# #                     else:
# #                         request.session.pop('show_2fa_popup', None)  # Clear if 2FA is set up

# #                 return redirect('dashboard')
# #             else:
# #                 messages.error(request, "Invalid username or password.")
# #     else:
# #         form = CustomAuthenticationForm()
# #     return render(request, 'registration/login.html', {'form': form})
# @ratelimit(key='ip', rate='5/m', block=True) 
# def login_view(request):
#     if request.user.is_authenticated:
#         return redirect('dashboard')
#     # --- FIX: Clear any old messages before rendering the login page ---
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
                
#                 # Case 1: Regular user with 2FA enabled
#                 if not user.is_superuser and account and account.is_2fa_enabled:
#                     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
#                     if device:
#                         request.session['pre_2fa_user_id'] = user.id
#                         return redirect('otp_verify')
                
#                 # Case 2: Superuser (always requires OTP)
#                 if user.is_superuser:
#                     device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
#                     if device:
#                         request.session['pre_2fa_user_id'] = user.id
#                         return redirect('otp_verify')

#                 # Case 3: Regular user without 2FA or any other case, just log them in.
#                 # The dashboard view will handle prompting for 2FA setup.
#                 login(request, user)
                
#                 return redirect('dashboard')
#             else:
#                 messages.error(request, "Invalid username or password.")
#     else:
#         form = CustomAuthenticationForm()
#     return render(request, 'registration/login.html', {'form': form})

# def logout_view(request):
#     """
#     Logs the user out, clears the admin session flag, and records the event.
#     """
#     if request.user.is_authenticated:
#         logger.info(f"User {request.user.username} logged out")
#         if 'admin_access_granted' in request.session:
#             del request.session['admin_access_granted']
    
#     logout(request)
#     return redirect('login')

# # def signup_view(request):
# #     if request.user.is_authenticated:
# #         return redirect('dashboard')
# #     if request.method == 'POST':
# #         form = CustomSignupForm(request.POST)
# #         if form.is_valid():
# #             user = form.save()
            
# #             # **BUG FIX**: Set the correct expiry dates for all trial features
# #             trial_end_date = timezone.now() + timedelta(days=2)
            
# #             account = Account.objects.create(
# #                 user=user,
# #                 account_name=f"{user.username}-account",
# #                 is_master=False,
# #                 secret_question=form.cleaned_data['secret_question'],
# #                 # Set specific expiry dates for trial access
# #                 dashboard_expiry=trial_end_date,
# #                 algotrading_expiry=trial_end_date,
# #                 chartink_algo_expiry=trial_end_date,
# #                 full_course_expiry=trial_end_date, # Grant course access for trial
# #             )
# #             account.set_secret_answer(form.cleaned_data['secret_answer'])
# #             account.save()
            
# #             login(request, user, backend='django.contrib.auth.backends.ModelBackend')
# #             logger.info(f"New user {user.username} signed up and logged in")
# #             return redirect('dashboard')
# #     else:
# #         form = CustomSignupForm()
# #     return render(request, 'registration/signup.html', {'form': form})

# def signup_view(request):
#     if request.user.is_authenticated:
#         return redirect('dashboard')
#     if request.method == 'POST':
#         form = CustomSignupForm(request.POST)
#         if form.is_valid():
#             user = form.save()
            
#             # **BUG FIX**: Set the correct expiry dates for all trial features
#             trial_end_date = timezone.now() + timedelta(days=2)
            
#             # --- FIX: Create a UserProfile object with the phone number ---
#             phone_number = form.cleaned_data.get('phone_number')
#             UserProfile.objects.create(user=user, phone_number=phone_number)
            
#             account = Account.objects.create(
#                 user=user,
#                 account_name=f"{user.username}-account",
#                 is_master=False,
#                 secret_question=form.cleaned_data['secret_question'],
#                 # Set specific expiry dates for trial access
#                 dashboard_expiry=trial_end_date,
#                 algotrading_expiry=trial_end_date,
#                 chartink_algo_expiry=trial_end_date,
#                 full_course_expiry=trial_end_date, # Grant course access for trial
#             )
#             account.set_secret_answer(form.cleaned_data['secret_answer'])
#             account.save()
            
#             login(request, user, backend='django.contrib.auth.backends.ModelBackend')
#             logger.info(f"New user {user.username} signed up and logged in")
#             return redirect('dashboard')
#     else:
#         form = CustomSignupForm()
#     return render(request, 'registration/signup.html', {'form': form})
# @login_required
# def setup_2fa_view(request):
#     user = request.user
#     if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
#         messages.error(request, "2FA is already configured for your account.")
#         return redirect('dashboard')
#     # --- FIX: Clear any old messages before rendering the 2FA page ---
#     storage = get_messages(request)
#     for message in storage:
#         pass
#     storage.used = True
#     # --- FIX: Fetch an existing unconfirmed device or create a new one ---
#     device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
#     if not device:
#         device = TOTPDevice.objects.create(user=user, confirmed=False, name=f"{user.username}@algotrader")
    
#     # This view now correctly handles the form submission from 2fa_setup.html
#     if request.method == 'POST':
#         token = request.POST.get('otp_token')
#         # Verify the token against the fetched/created device
#         if device.verify_token(token):
#             device.confirmed = True
#             device.save()
#             if not user.is_superuser:
#                 account = Account.objects.get(user=user)
#                 account.is_2fa_enabled = True
#                 account.save()
#             messages.success(request, "Two-Factor Authentication has been successfully enabled!")
#             # --- FIX: Set a success flag and clear the prompt flag ---
#             request.session['show_2fa_success_popup'] = True
#             # if 'show_2fa_popup' in request.session:
#             #     del request.session['show_2fa_popup']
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

# # --- NEW: A simple view to clear the session flag via JavaScript ---
# def clear_2fa_success_flag(request):
#     if 'show_2fa_success_popup' in request.session:
#         del request.session['show_2fa_success_popup']
#     return JsonResponse({'status': 'ok'})
# def otp_verify_view(request):
#     """
#     Handles OTP verification for regular users during the login process.
#     """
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
#             # --- FIX: Explicitly provide the authentication backend ---
#             user.backend = 'django.contrib.auth.backends.ModelBackend'
#             login(request, user)
            
#             otp_login(request, device)
#             del request.session['pre_2fa_user_id']
#             return redirect('dashboard')
#         else:
#             messages.error(request, "Invalid OTP token. Please try again.")
    
#     return render(request, 'registration/otp_verify.html')


# def admin_login(request):
#     # --- SIMPLIFIED: The middleware now handles all access control. ---
#     # This view is now only for processing the login form for superusers.
#     if request.method == 'POST':
#         form = CustomAuthenticationForm(request, data=request.POST)
#         if form.is_valid():
#             user = form.get_user()
#             # We can be sure the user is a superuser because the middleware has already checked.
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
#             # --- FIX: Check if a secret phrase exists before redirecting ---
#             account = Account.objects.filter(user=user, is_master=True).first()
#             if account and account.secret_phrase:
#                 # Phrase exists, proceed to verification
#                 request.session['admin_otp_verified'] = True
#                 return redirect('admin_phrase_verify')
#             else:
#                 # No phrase set, log in directly
#                 user.backend = 'django.contrib.auth.backends.ModelBackend'
#                 login(request, user)
#                 otp_login(request, device)
                
#                 request.session['admin_access_granted'] = True
#                 request.session['admin_last_activity'] = time.time()
                
#                 # Clean up temporary session keys
#                 del request.session['admin_login_user_id']
                
#                 messages.success(request, "Admin access granted.")
#                 return redirect('admin:index')
#         else:
#             messages.error(request, "Invalid OTP token.")
    
#     return render(request, 'registration/admin_otp_verify.html')
# @ratelimit(key='ip', rate='5/m', block=True) 
# def forgot_password_step1(request):
#     if request.method == 'POST':
#         form = ForgotPasswordStep1Form(request.POST)
#         if form.is_valid():
#             username = form.cleaned_data['username']
#             try:
#                 user = User.objects.get(username=username)
#                 # **SECURITY FIX**: Generate a secure token for the password reset link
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
#     # **SECURITY FIX**: Validate the token from the URL against the one in the session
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
#     else:
#         form = ForgotPasswordSecretAnswerForm(user)

#     return render(request, 'registration/password_reset_step2.html', {
#         'form': form,
#         'secret_question': account.get_secret_question_display()
#     })

# def password_reset_setup_2fa(request, token):
#     # **SECURITY FIX**: Validate the token from the URL against the one in the session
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
#             # --- FIX: Redirect to the new, unique URL name ---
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

# # --- FIX: Renamed view to match the new URL pattern ---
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
#             # On successful password reset, clear the tokens from the session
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
#     """Step 1 for superuser: Verify TOTP token."""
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
#     """Step 2 for superuser: Verify the 15-word secret phrase."""
#     if not request.session.get('password_reset_totp_verified'):
#         return redirect('password_reset')

#     user_id = request.session.get('password_reset_user_id')
#     user = get_object_or_404(User, id=user_id)
#     account = get_object_or_404(Account, user=user)

#     if request.method == 'POST':
#         # Combine the 15 words from the form into a single string
#         phrase_words = [request.POST.get(f'word_{i}', '') for i in range(1, 16)]
#         secret_phrase = ' '.join(phrase_words).strip()
        
#         if account.check_secret_phrase(secret_phrase):
#             request.session['password_reset_phrase_verified'] = True
#             messages.success(request, "Secret phrase verified successfully.")
#             return redirect('superuser_password_reset_step3')
#         else:
#             messages.error(request, "The secret phrase is incorrect. Please try again.")

#     return render(request, 'registration/superuser_password_reset_step2.html')

# def superuser_password_reset_step3_confirm(request):
#     """Step 3 for superuser: Set the new password."""
#     if not request.session.get('password_reset_phrase_verified'):
#         return redirect('password_reset')

#     user_id = request.session.get('password_reset_user_id')
#     user = get_object_or_404(User, id=user_id)

#     if request.method == 'POST':
#         form = SetPasswordForm(user, request.POST)
#         if form.is_valid():
#             form.save()
#             # Clean up the session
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
#             # --- FIX: Correctly log in the user and set the admin session flag ---
#             user.backend = 'django.contrib.auth.backends.ModelBackend'
#             login(request, user)
#             otp_login(request, TOTPDevice.objects.get(user=user, confirmed=True))
            
#             request.session['admin_access_granted'] = True
#             request.session['admin_last_activity'] = time.time()
            
#             # Clean up temporary session keys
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
    
#     # Device Detection
#     user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
#     is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    
#     # Fetch Core Data
#     accounts = Account.objects.filter(user=request.user).order_by('-is_master')
#     primary_account = accounts.first()
#     if primary_account:
#         primary_account.refresh_from_db()  # Ensure latest DB state
    
#     # Prepare User-Specific Algotrading Forms
#     account_algo_forms = {
#         account.id: AlgoTradingSettingsForm(instance=account, prefix=f"algo-{account.id}")
#         for account in accounts
#     }
#     account_options_forms = {
#         account.id: OptionsTradingSettingsForm(instance=account, prefix=f"options-{account.id}")
#         for account in accounts
#     }
#     account_retest_forms = {
#         account.id: RetestBreakoutSettingsForm(instance=account, prefix=f"retest-{account.id}")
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
    
#     show_morning_prompt = False
#     if primary_account:
#         ist = pytz.timezone('Asia/Kolkata')
#         now_ist = datetime.now(ist)
#         prompt_start_time = dt_time(7, 45)
#         prompt_end_time = dt_time(9, 0)
        
#         if now_ist.weekday() < 5 and prompt_start_time <= now_ist.time() <= prompt_end_time and not primary_account.access_token:
#             show_morning_prompt = True

#     # --- START OF FIX: Simplified and reliable 2FA Popup Logic ---
#     # The decision to show the prompt is now made here cleanly on every dashboard load.
#     # The frontend JS (sessionStorage) will handle showing it only once per browser session.
#     should_show_2fa_prompt = False
#     if not request.user.is_superuser and not TOTPDevice.objects.filter(user=request.user, confirmed=True).exists():
#         should_show_2fa_prompt = True

#     # This handles the one-time success message after 2FA is set up.
#     # .pop() reads the value and removes it from the session, ensuring it only shows once.
#     show_2fa_success_popup = request.session.pop('show_2fa_success_popup', False)
#     # --- END OF FIX ---
    
#     context = {
#         'accounts': accounts,
#         'account_algo_forms': account_algo_forms,
#         'account_options_forms': account_options_forms,
#         'account_retest_forms': account_retest_forms,
#         'show_morning_prompt': show_morning_prompt,
#         'primary_account': primary_account,
#         'market_open': is_market_open(),
#         'is_on_trial': is_on_trial,
#         'has_active_subscription': has_active_subscription,
#         # Pass the new, reliable variables to the context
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
#     """
#     Handles the logic for the Chartink Scanner Algotrading page.
#     - If strategy_id is provided, it handles editing an existing strategy.
#     - Otherwise, it handles creating a new strategy, enforcing a 4-strategy limit.
#     """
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
#             form.save_m2m() # Important for saving ManyToManyFields

#             # --- NEW: Detailed Telegram Alert ---
#             action = "updated" if instance else "created"
            
#             # Handle optional/boolean fields for clear messaging
#             alert_name = strategy.alert_name or "Not set"
#             time_exit = f"{strategy.time_based_exit_minutes} mins" if strategy.time_based_exit_minutes else "Not set"
#             conditions = strategy.chartink_conditions or "Not set"
            
#             # --- FIX: Handle JSONField (list) correctly ---
#             # The original code treated this as a ManyToManyField, which caused an error.
#             # This now correctly checks if the list is not empty and joins the strings.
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
# def chartink_scanner_view(request, strategy_id=None):
#     """
#     Handles the logic for the Chartink Scanner Algotrading page.
#     - If strategy_id is provided, it handles editing an existing strategy.
#     - Otherwise, it handles creating a new strategy, enforcing a 4-strategy limit.
#     """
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
#             form.save_m2m() # Important for saving ManyToManyFields

#             # --- NEW: Detailed Telegram Alert ---
#             action = "updated" if instance else "created"
            
#             # Handle optional/boolean fields for clear messaging
#             alert_name = strategy.alert_name or "Not set"
#             time_exit = f"{strategy.time_based_exit_minutes} mins" if strategy.time_based_exit_minutes else "Not set"
#             conditions = strategy.chartink_conditions or "Not set"
            
#             # --- FIX: Handle JSONField (list) correctly ---
#             # The original code treated this as a ManyToManyField, which caused an error.
#             # This now correctly checks if the list is not empty and joins the strings.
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
#     """
#     Handles the deletion of a Chartink strategy.
#     """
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
#     """
#     Handles the on/off toggle for a Chartink strategy via a fetch request.
#     """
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

# # New views for the legal pages
# def privacy_policy_view(request):
#     """Renders the privacy policy page."""
#     return render(request, 'trading/privacy_policy.html')

# def terms_and_conditions_view(request):
#     """Renders the terms and conditions page."""
#     return render(request, 'trading/terms_and_conditions.html')

# def get_dashboard_data(request):
#     """API endpoint to fetch all live dashboard data from Redis and the database."""
#     data = {
#         'top_gainers': [], 'top_losers': [],
#         'top_sectors': [], 'bottom_sectors': [],
#         'is_ws_running': False,
#         'grouped_trades': {},
#         'simulation_summary': {'total_pnl': 0, 'wins': 0, 'losses': 0},
#         'algotrades': [],
#         'simulation_trades': []
#     }
    
#     # --- FIX: Use the more direct 'live_ohlc_data' cache for LTP lookups ---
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

#              # --- FIX START: Enrich the top movers lists with OHLC data ---
#             enriched_gainers = []
#             for stock in top_gainers:
#                 symbol = stock.get('symbol')
#                 if symbol in live_ohlc_data:
#                     # Merge the simple gainer data with the full OHLC data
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
#             # --- FIX END ---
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
            
#             # --- FIX: Simplified and more reliable LTP lookup ---
#             ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
            
#             pnl = 0
#             if ltp and trade.entry_price:
#                 # Correctly calculate P&L for both BUY and SELL trades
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
#     # Fallback for non-AJAX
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
#     # Fallback for non-AJAX
#     form = AlgoTradingSettingsForm(request.POST, instance=account, prefix=f"algo-{account.id}")
#     if form.is_valid():
#         form.save()
#         messages.success(request, "Settings updated.")
#     return redirect('dashboard')
# # --- NEW: View to handle Retest Breakout settings updates via AJAX ---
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

# @login_required
# def subscription_view(request):
#     message = None
#     if request.method == 'POST' and 'activate_license' in request.POST:
#         license_form = LicenseKeyForm(request.POST)
#         if license_form.is_valid():
#             key_str = license_form.cleaned_data['license_key']
#             try:
#                 # Use a transaction to ensure data integrity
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

#                     # Simplified: Full course access is now tied to specific plans
#                     if license_key.plan_type in ['basic', 'premium', 'one_to_one']:
#                         # Assuming a 1-year access for any full course plan
#                         user_account.full_course_expiry = update_expiry(user_account.full_course_expiry, 365) 
                    
#                     # This logic is no longer needed as we removed individual course purchases
#                     # if license_key.plan_type == 'individual' and license_key.course:
#                     #     user_account.purchased_courses.add(license_key.course)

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
#     """
#     Displays the course library for subscribed users. Access is controlled by middleware.
#     Superusers can also add new recordings from this page.
#     """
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

#     # Fetch all courses with their recordings. The middleware has already verified access.
#     all_courses = Course.objects.all().prefetch_related('recordings').order_by('title')

#     context = {
#         'courses': all_courses,
#         'is_superuser': request.user.is_superuser
#     }
#     return render(request, 'trading/class_recordings.html', context)

# @login_required
# def delete_recording(request, recording_id):
#     """Handles the deletion of a single class recording."""
#     if not request.user.is_superuser:
#         return redirect('class_recordings')
    
#     if request.method == 'POST':
#         recording = get_object_or_404(ClassRecording, id=recording_id)
#         recording.delete()
#         messages.success(request, "The recording has been successfully deleted.")
    
#     return redirect('class_recordings')

# @login_required
# def volatility_scanner(request):
#     """
#     Renders the correct volatility scanner template based on device.
#     Data is loaded via AJAX.
#     """
#     user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
#     is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    
#     if is_mobile:
#         return render(request, 'trading/volatility_scanner_mobile.html')
#     else:
#         return render(request, 'trading/volatility_scanner.html')

# @login_required
# def get_volatility_scanner_data(request):
#     """API endpoint to fetch the latest pre-calculated scanner results from Redis."""
#     data = {
#         'unwinding_results': [],
#         'top_stocks_details': [],
#         'last_updated': None
#     }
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

#             # Fetch the quote to get the bid price for a limit order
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
#     # --- START OF FIX ---
#     # Allow superusers to access any account, while regular users can only access their own.
#     if request.user.is_superuser:
#         account = get_object_or_404(Account, id=account_id)
#     else:
#         account = get_object_or_404(Account, id=account_id, user=request.user)
#     # --- END OF FIX ---
    
#     if not account.api_key:
#         messages.error(request, "API Key is not set for this account. Please edit the account to add it.")
#         return redirect('dashboard')

#     request.session['kite_login_account_id'] = account_id
#     kite = KiteConnect(api_key=account.api_key)
#     return redirect(kite.login_url())


# @login_required
# def toggle_algo_status(request, account_id, engine_type):
#     """
#     Handles AJAX requests to toggle the status of a trading engine.
#     """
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


# def check_ws_status(request):
#     is_running = redis_client.get('websocket_status') == b'running'
#     initial_data_loaded = redis_client.get('initial_data_loaded') == b'true'
#     return JsonResponse({'ready': is_running and initial_data_loaded})
# # --- FIX: New View for Live Tracker Price Updates ---
# @login_required
# def get_tracked_trades_ltp(request):
#     if not request.user.is_superuser:
#         return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=403)
#     try:
#         open_live_trades = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
#         pnl_key = f"live_tracker_pnl:{request.user.id}:{datetime.now(pytz.timezone('Asia/Kolkata')).date().isoformat()}"
#         total_pnl = float(redis_client.get(pnl_key) or 0.0)
#         live_trades_data = []
#         if open_live_trades.exists():
#             # --- FIX START: Use Redis cache instead of live API call ---
#             live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#             # --- FIX END ---
#             for trade in open_live_trades:
#                 # The symbol in LiveTrackedTrade is the full instrument symbol
#                 ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
#                 pnl = (ltp - trade.entry_price) if trade.transaction_type == 'BUY' else (trade.entry_price - ltp)
#                 total_pnl += pnl
#                 live_trades_data.append({'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type, 'trade_type': trade.trade_type, 'option_type': trade.option_type, 'entry_price': trade.entry_price, 'ltp': ltp, 'pnl': pnl})
#         return JsonResponse({'trades': live_trades_data, 'total_pnl': total_pnl})
#     except Exception as e:
#         logger.error(f"Error fetching tracked LTPs for superuser: {e}")
#         return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# def place_option_order_with_retry(kite, tradingsymbol, quantity, transaction_type, product_type):
#     """
#     Places a LIMIT order for an option and retries if not filled quickly.
#     This handles rapid market moves by canceling and replacing the order at a new price.
#     """
#     max_retries = 3
#     for attempt in range(max_retries):
#         try:
#             # 1. Fetch the latest price to determine the limit price
#             api_instrument = f"NFO:{tradingsymbol}"
#             ltp_data = kite.ltp(api_instrument)
#             latest_ltp = ltp_data[api_instrument]['last_price']
#             if not latest_ltp > 0:
#                 raise Exception("Cannot place order, option price is 0 (illiquid).")

#             # 2. Calculate a competitive limit price (e.g., 2% above LTP for a BUY)
#             price_buffer = 1.02 if transaction_type == kite.TRANSACTION_TYPE_BUY else 0.98
#             limit_price = round_to_tick(latest_ltp * price_buffer)
            
#             logger.info(f"Attempt {attempt + 1}: Placing LIMIT order for {tradingsymbol} at {limit_price}")

#             # 3. Place the LIMIT order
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

#             # 4. Wait briefly for the order to fill
#             time.sleep(2) # Wait 2 seconds

#             # 5. Check order status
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
                
#                 else: # Order is still 'OPEN', 'PENDING', etc.
#                     logger.warning(f"Order {order_id} not filled on attempt {attempt + 1}. Cancelling and retrying...")
#                     kite.cancel_order(kite.VARIETY_REGULAR, order_id)
#                     # Loop will continue to the next attempt
#             else:
#                 raise Exception("Could not retrieve order history after placement.")

#         except Exception as e:
#             logger.error(f"Exception on attempt {attempt + 1} for {tradingsymbol}: {e}", exc_info=True)
#             if attempt == max_retries - 1: # If it's the last attempt, return the error
#                 return None, 'FAILED', 0, str(e)
#             time.sleep(1) # Wait before next retry
    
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
#             trade_symbol, entry_price = symbol, stock_ltp
#             if trade_type == 'OPTION':
#                 trade_symbol, _, _ = find_best_option_contract(primary_account, symbol, stock_ltp, option_type, primary_account.manual_option_strike_percentage)
#                 if not trade_symbol: raise Exception(f"No valid option contracts for '{symbol}'.")
                 
#                 # --- FIX START: Fetch required data and pass all arguments to get_option_ltp ---
#                 instrument_map = json.loads(redis_client.get('instrument_map') or '{}')
#                 entry_price = get_option_ltp(primary_account, trade_symbol, instrument_map, live_ohlc_data)
#                 # --- FIX END ---
#                 # entry_price = get_option_ltp(primary_account, trade_symbol)
#             if not entry_price or entry_price <= 0: raise Exception(f"Could not get a valid entry price for {trade_symbol}.")
#             LiveTrackedTrade.objects.create(user=user, symbol=trade_symbol, trade_type=trade_type, option_type=option_type, transaction_type=transaction_type, entry_price=entry_price, status='LIVE_TRACKING')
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
#     """
#     Squares off all trades within a specific group for the user via an AJAX request.
#     """
#     trades_to_close = Trade.objects.filter(trade_group_id=trade_group_id, account__user=request.user, status='OPEN')
#     if not trades_to_close.exists():
#         return JsonResponse({'status': 'error', 'message': 'No open trades found for this group.'}, status=404)

#     # Use a single primary account's Kite connection for fetching live data
#     primary_account = Account.objects.filter(user=request.user, is_master=True).first()
#     if not primary_account:
#         primary_account = Account.objects.filter(user=request.user).first()
    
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
#         message = f"Completed with errors. Initiated square off for {success_count} trade(s)."
#         return JsonResponse({'status': 'error', 'message': message, 'errors': error_messages}, status=207)
# # --- FIX: All settings views now handle AJAX requests correctly ---
# def _handle_ajax_form(request, form_class, account, prefix):
#     """Helper function to process AJAX form submissions."""
#     form = form_class(request.POST, instance=account, prefix=prefix)
#     if form.is_valid():
#         form.save()
#         messages.success(request, f"Settings for '{account.account_name}' updated successfully.")
#     else:
#         # Combine all form errors into a single message
#         error_str = "; ".join([f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()])
#         messages.error(request, f"Update failed: {error_str}")

#     # Prepare messages for the response header
#     storage = get_messages(request)
#     response_messages = [{'message': m.message, 'tags': m.tags} for m in storage]
#     response = JsonResponse({'status': 'ok' if form.is_valid() else 'error'})
#     response['X-Messages'] = json.dumps(response_messages)
#     return response
# @login_required
# @require_POST
# def square_off_all_trades(request):
#     """
#     Squares off all open cash and option trades for the user via AJAX.
#     """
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
#     """
#     FIX: API endpoint to calculate P&L. Reads ALL price data from Redis cache
#     to be extremely fast and avoid blocking network calls that cause H20 timeouts.
#     """
#     total_pnl = 0
#     open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
    
#     if not open_trades_qs.exists():
#         return JsonResponse({'overall_pnl': 0})

#     try:
#         # --- FIX START: Fetch all price data from Redis cache ONLY ---
#         # The websocket worker is responsible for keeping this cache up-to-date.
#         # This view's only job is to read from it, which is extremely fast.
#         live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#         # --- FIX END ---

#         for trade in open_trades_qs:
#             # We look up the price in the cache, regardless of trade type.
#             # The websocket worker should be populating this cache for both cash and option symbols.
#             ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
            
#             if ltp and trade.entry_price:
#                 pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
#                 total_pnl += pnl
                
#     except Exception as e:
#         logger.error(f"Error calculating overall P&L for user {request.user.username}: {e}")
#         return JsonResponse({'error': 'Could not calculate P&L.'}, status=500)

#     return JsonResponse({'overall_pnl': total_pnl})


# @login_required
# @user_passes_test(is_superuser)
# def live_tracker_view(request):
#     """Renders the live trade tracker page."""
#     return render(request, 'trading/live_tracker.html')
    
# def find_best_option_contract(primary_account, underlying_symbol, ltp, option_type, target_percentage):
#     """
#     This function encapsulates the logic to find the best option contract.
#     It now includes a fallback to fetch the full instrument list if the
#     primary Redis cache is incomplete.
#     FIXED: Handles both string and datetime.date expiry dates robustly.
#     """
#     ist = pytz.timezone('Asia/Kolkata')
#     today = datetime.now(ist).date()

#     # --- Data Fetching: Try primary cache, then fallback to full list ---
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
#                 # Ensure expiry is a string before caching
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
#                inst.get('instrument_type') == option_type and
#                inst.get('exchange') == 'NFO' and
#                inst.get('expiry')
#         ]

#     # Filter contracts by option type and valid expiry
#     relevant_contracts = [
#         c for c in relevant_contracts
#         if c.get('instrument_type') == option_type
#     ]

#     if not relevant_contracts:
#         logger.warning(f"No contracts found for {underlying_symbol} {option_type} even after fallback.")
#         return None, None, None

#     # --- Expiry Selection Logic ---
#     # FIX: Handle both string and datetime.date expiry objects
#     all_future_expiries = sorted(list(set(
#         datetime.fromisoformat(c['expiry']).date() if isinstance(c['expiry'], str) else c['expiry']
#         for c in relevant_contracts
#         if c.get('expiry') and (datetime.fromisoformat(c['expiry']).date() if isinstance(c['expiry'], str) else c['expiry']) >= today
#     )))

#     if not all_future_expiries:
#         logger.warning(f"No future expiries found for {underlying_symbol} in the instrument map.")
#         return None, None, None
    
#     selected_expiry = all_future_expiries[0]
#     logger.info(f"Found nearest expiry for {underlying_symbol} as {selected_expiry}")

#     # --- Strike Selection Logic ---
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
# @user_passes_test(is_superuser)
# def get_live_tracker_data(request):
#     """
#     API endpoint to fetch data for the live tracker page. Now includes persistent P&L.
#     """
#     IST = pytz.timezone('Asia/Kolkata')
#     today_iso = datetime.now(IST).date().isoformat()
#     pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"

#     try:
#         # Step 1: Get realized P&L from Redis. If it doesn't exist, calculate it from DB for today.
#         realized_pnl_raw = redis_client.get(pnl_key)
#         if realized_pnl_raw is None:
#             # First time accessing today, so we calculate historical P&L for the day
#             start_of_day_ist = IST.localize(datetime.combine(datetime.now(IST).date(), dt_time.min))
#             closed_today = LiveTrackedTrade.objects.filter(
#                 user=request.user, status='CLOSED', exit_time__gte=start_of_day_ist
#             )
#             realized_pnl = sum(trade.pnl for trade in closed_today if trade.pnl is not None)
#             redis_client.set(pnl_key, realized_pnl, ex=86400) # Expire in 24 hours
#         else:
#             realized_pnl = float(realized_pnl_raw)

#         # Step 2: Calculate unrealized P&L from open positions
#         open_live_trades = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
#         unrealized_pnl = 0
#         live_trades_data = []
        
#         if open_live_trades.exists():
#             live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#             for trade in open_live_trades:
#                 ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
                
#                 if trade.transaction_type == 'BUY':
#                     pnl = (ltp - trade.entry_price)
#                 else: # SELL
#                     pnl = (trade.entry_price - ltp)
                
#                 unrealized_pnl += pnl

#                 live_trades_data.append({
#                     'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type,
#                     'trade_type': trade.trade_type, 'option_type': trade.option_type,
#                     'entry_price': trade.entry_price, 'ltp': ltp, 'pnl': pnl,
#                 })

#         # Step 3: Combine realized and unrealized P&L for the total
#         total_pnl = realized_pnl + unrealized_pnl

#         return JsonResponse({'trades': live_trades_data, 'total_pnl': total_pnl})

#     except Exception as e:
#         logger.error(f"Error fetching live tracker data: {e}")
#         return JsonResponse({'error': 'Could not fetch live data'}, status=500)


# @login_required
# @user_passes_test(is_superuser)
# @require_POST
# def square_off_tracker_trade(request, trade_id):
#     """Squares off a single tracked trade and updates the daily realized P&L in Redis."""
#     try:
#         trade = get_object_or_404(LiveTrackedTrade, id=trade_id, user=request.user, status='LIVE_TRACKING')
        
#         live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
#         ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
        
#         trade.exit_price = ltp
#         if trade.transaction_type == 'BUY':
#             trade.pnl = (trade.exit_price - trade.entry_price)
#         else: # SELL
#              trade.pnl = (trade.entry_price - trade.exit_price)

#         trade.exit_time = timezone.now()
#         trade.status = 'CLOSED'
#         trade.exit_reason = 'Manual Square Off'
#         trade.save()
        
#         # --- FIX: Atomically update the daily realized P&L in Redis ---
#         IST = pytz.timezone('Asia/Kolkata')
#         today_iso = datetime.now(IST).date().isoformat()
#         pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"
#         redis_client.incrbyfloat(pnl_key, trade.pnl)
        
#         return JsonResponse({'status': 'ok', 'message': f'{trade.symbol} squared off.'})
#     except Exception as e:
#         return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# @login_required
# @user_passes_test(is_superuser)
# @require_POST
# def square_off_all_tracker_trades(request):
#     """Squares off all tracked trades and updates the daily realized P&L in Redis for each."""
#     trades_to_close = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
#     if not trades_to_close.exists():
#         return JsonResponse({'status': 'ok', 'message': 'No live tracked trades to square off.'})
        
#     try:
#         live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
        
#         total_pnl_from_batch = 0

#         for trade in trades_to_close:
#             ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
            
#             trade.exit_price = ltp
#             if trade.transaction_type == 'BUY':
#                 trade.pnl = (trade.exit_price - trade.entry_price)
#             else: # SELL
#                 trade.pnl = (trade.entry_price - trade.exit_price)
            
#             total_pnl_from_batch += trade.pnl
            
#             trade.exit_time = timezone.now()
#             trade.status = 'CLOSED'
#             trade.exit_reason = 'Square Off All'
#             trade.save()
        
#         # --- FIX: Atomically update the daily realized P&L in Redis ---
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
#                 else:  # SELL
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
#             else:  # Option trade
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

#     return redirect('dashboard')


# @login_required
# @user_passes_test(is_superuser)
# def start_simulation_view(request):
#     simulation.start_simulation(request.user)
#     return redirect('dashboard')


# @login_required
# @user_passes_test(is_superuser)
# def stop_simulation_view(request):
#     simulation.stop_simulation()
#     return redirect('dashboard')


# @login_required
# @user_passes_test(is_superuser)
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
#                 f"RECONCILE ERROR [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {e}")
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
#                     trade.status = 'OPEN'  # Revert to open if exit fails
#                     trade.exit_order_id = None
#                     trade.save()
#                     order_logger.error(
#                         f"RECONCILED [EXIT FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {order['status_message']}")
#                     break
#         except Exception as e:
#             order_logger.error(
#                 f"RECONCILE ERROR [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {e}")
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

#         # Use custom VIX from slider if provided, otherwise use adjusted live VIX
#         custom_vix = request.GET.get('custom_vix')
#         if custom_vix:
#             adjusted_vix = float(custom_vix)
#         else:
#             adjusted_vix = max(india_vix, 16.0)

#         daily_volatility_pct = adjusted_vix / math.sqrt(252)
#         weekly_volatility_pct = adjusted_vix / math.sqrt(52)
#         monthly_volatility_pct = adjusted_vix / math.sqrt(12)
        
#         # --- Nifty calculations ---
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

#         # --- Bank Nifty calculations ---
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
#         # Device Detection Logic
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
#     """Renders the academy page."""
#     return render(request, 'trading/academy.html')

# @login_required
# def contact_view(request):
#     """Renders the contact page."""
#     # This assumes your contact.html file is located in a 'trading' app's template folder.
#     return render(request, 'trading/documentation/contact.html')

# def user_guide_view(request):
#     """Renders the user guide documentation page."""
#     return render(request, 'trading/documentation/user_guide.html')

# def api_setup_guide_view(request):
#     """Renders the API setup guide documentation page."""
#     return render(request, 'trading/documentation/api_setup_guide.html')
    
# @login_required
# def backtester_view(request):
#     """
#     Renders the main "Analysis Hub" page.
#     """
#     if 'backtest_job_id' in request.session:
#         # Clear any old job IDs to ensure a clean state
#         del request.session['backtest_job_id']
        
#     return render(request, 'trading/backtester.html')
# @login_required
# def stop_backtest_job(request, job_id):
#     """
#     Sets a flag in Redis to signal that a backtest job should be stopped.
#     """
#     if request.method == 'POST':
#         try:
#             redis_client.set(f"backtest_job:{job_id}:stop_flag", "1", ex=3600)
#             return JsonResponse({'status': 'ok', 'message': 'Stop signal sent.'})
#         except Exception as e:
#             return JsonResponse({'status': 'error', 'message': str(e)})
#     return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})


# # --- FIX: This is the corrected function ---
# @login_required
# def get_live_scanner_data(request):
#     """
#     API endpoint for the Nifty 50 leaderboard. It serves live data
#     directly from the key populated by the websocket.
#     """
#     data = {'gainers': [], 'losers': [], 'market_status': 'closed'}
#     try:
#         if redis_client:
#             data['market_status'] = 'open' if is_market_open() else 'closed'
            
#             # Read from the single, correct key populated by websocket.py
#             scanner_data_raw = redis_client.get('live_scanner_results')
            
#             if scanner_data_raw:
#                 # The data is already in the correct format { 'gainers': [...], 'losers': [...] }
#                 scanner_data = json.loads(scanner_data_raw)
#                 data['gainers'] = scanner_data.get('gainers', [])
#                 data['losers'] = scanner_data.get('losers', [])

#     except Exception as e:
#         logger.error(f"API Error fetching live scanner data from Redis: {e}")

#     return JsonResponse(data)

# @login_required
# def get_live_nifty50_data(request):
#     """
#     API endpoint for the Nifty 50 live leaderboard. It serves data
#     populated by the run_live_nifty50_scan function.
#     """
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
#     """
#     API endpoint to fetch the pre-calculated Nifty 500 performance results.
#     """
#     duration = request.GET.get('duration', '30')
#     data = {'top_gainers': [], 'top_losers': []}
#     try:
#         if redis_client:
#             # This key should be populated by a periodic background job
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
#     """API endpoint for the JavaScript to poll for the status of a backtest job."""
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
#     """Serves the generated CSV file for a completed backtest job."""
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
#     """Renders the custom algo solutions page with a blank inquiry form."""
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
#     """Handles the submission of the custom algo inquiry form."""
#     if request.method == 'POST':
#         form = CustomAlgoInquiryForm(request.POST)
#         if form.is_valid():
#             form.save()
#             messages.success(request, "Thank you for your inquiry! We will get back to you shortly.")
#             return redirect('custom_solutions')
#         else:
#             # If the form is invalid, re-render the page with the errors
#             messages.error(request, "There was an error with your submission. Please check the form and try again.")
#             return render(request, 'trading/custom_algotrading_service_page.html', {'form': form})
    
#     # Redirect GET requests back to the main page
#     return redirect('custom_solutions')
# @login_required
# def place_basket_order(request):
#     # 1. Check if the market is open before proceeding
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

#             # 2. Use correct expiry logic for each index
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

#             # 3. Place Call Order as NRML
#             call_order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR, 
#                 exchange=kite.EXCHANGE_NFO,
#                 tradingsymbol=call_instrument['tradingsymbol'],
#                 transaction_type=kite.TRANSACTION_TYPE_SELL,
#                 quantity=lots * call_instrument['lot_size'], 
#                 product=kite.PRODUCT_NRML, # Use NRML for overnight positions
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

#             # 4. Place Put Order as NRML
#             put_order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR, 
#                 exchange=kite.EXCHANGE_NFO,
#                 tradingsymbol=put_instrument['tradingsymbol'],
#                 transaction_type=kite.TRANSACTION_TYPE_SELL,
#                 quantity=lots * put_instrument['lot_size'], 
#                 product=kite.PRODUCT_NRML, # Use NRML for overnight positions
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
#     """Handles manual F&O trades from the F&O dashboard."""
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
            
#     return redirect('fo_dashboard')

# def fo_dashboard(request, extra_path=None):
#     """Renders the dedicated F&O dashboard page."""
#     context = {}
#     return render(request, 'trading/fo_dashboard.html', context)

# @csrf_exempt
# def get_fo_dashboard_data(request):
#     """
#     API endpoint to get the F&O dashboard data.
#     This function now prioritizes fetching data from Redis and falls back to
#     the database if the Redis cache is not available or empty.
#     """
#     data = {
#         'top_sectors': [],
#         'bottom_sectors': [],
#         'fno_gainers': [],
#         'fno_losers': []
#     }
    
#     try:
#         # First, attempt to fetch from Redis cache for quick retrieval
#         if redis_client:
#             top_sectors_raw = redis_client.get('top_sectors')
#             bottom_sectors_raw = redis_client.get('bottom_sectors')
#             fno_gainers_raw = redis_client.get('fno_gainers')
#             fno_losers_raw = redis_client.get('fno_losers')

#             if top_sectors_raw and bottom_sectors_raw and fno_gainers_raw and fno_losers_raw:
#                 data['top_sectors'] = json.loads(top_sectors_raw)
#                 data['bottom_sectors'] = json.loads(bottom_sectors_raw)
#                 data['fno_gainers'] = json.loads(fno_gainers_raw)
#                 data['fno_losers'] = json.loads(fno_losers_raw)
#                 logger.info("F&O dashboard data fetched from Redis cache.")
#                 return JsonResponse(data)

#         # If cache is empty or not available, fall back to the database
#         logger.warning("Redis cache is empty or unavailable. Falling back to database query.")
        
#         # Fetch the latest timestamp available in the CandleStick data
#         latest_timestamp = CandleStick.objects.aggregate(Max('timestamp'))['timestamp__max']
        
#         if not latest_timestamp:
#             return JsonResponse(data)
            
#         # Get all candles for the latest timestamp
#         latest_candles = CandleStick.objects.filter(timestamp=latest_timestamp)
        
#         # Build lists of gainers and losers
#         all_stocks_data = []
#         for candle in latest_candles:
#             if candle.open and candle.open != 0:
#                 change_pct = ((candle.close - candle.open) / candle.open) * 100
#             else:
#                 change_pct = 0

#             stock_info = {
#                 'symbol': candle.symbol,
#                 'price': candle.close,
#                 'open': candle.open,
#                 'high': candle.high,
#                 'low': candle.low,
#                 'change': change_pct
#             }
#             all_stocks_data.append(stock_info)

#         # Filter for F&O stocks and categorize
#         fno_gainers = [
#             s for s in all_stocks_data 
#             if s['symbol'] in settings.SIMULATION_FNO_STOCKS and s['change'] >= 0
#         ]
#         fno_losers = [
#             s for s in all_stocks_data 
#             if s['symbol'] in settings.SIMULATION_FNO_STOCKS and s['change'] < 0
#         ]

#         # Sort and limit the lists
#         fno_gainers.sort(key=lambda x: x['change'], reverse=True)
#         fno_losers.sort(key=lambda x: x['change'])

#         data['fno_gainers'] = fno_gainers[:10]
#         data['fno_losers'] = fno_losers[:10]
        
#         # For sectors, since there is no database model, use the mock client as a last resort
#         top_sectors_raw = redis_client.get('top_sectors')
#         bottom_sectors_raw = redis_client.get('bottom_sectors')
#         if top_sectors_raw:
#             data['top_sectors'] = json.loads(top_sectors_raw)
#         if bottom_sectors_raw:
#             data['bottom_sectors'] = json.loads(bottom_sectors_raw)
            
#     except Exception as e:
#         logger.error(f"Error fetching F&O dashboard data: {e}", exc_info=True)
#         # Return an empty but valid JSON response so the client doesn't crash
#         return JsonResponse(data)

#     return JsonResponse(data)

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
from django.views.decorators.csrf import csrf_exempt

from django.urls import reverse
from .utils import is_market_open
from .forms import CustomAlgoInquiryForm
from django.contrib import messages
from django.shortcuts  import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django_otp.plugins.otp_totp.models import TOTPDevice
from .forms import (
    AccountForm, TradingSettingsForm, LicenseKeyForm, AlgoTradingSettingsForm, 
    CustomSignupForm, CustomAuthenticationForm, ForgotPasswordStep1Form, ForgotPasswordSecretAnswerForm, ForgotPasswordSetPasswordForm, CustomSetPasswordForm,OptionsTradingSettingsForm,RetestBreakoutSettingsForm
)
from .models import Account, Trade, SimulationTrade, LicenseKey, AlgoTrade,ClassRecording ,LiveTrackedTrade
from .utils import (
    is_market_open, get_kite, get_strike_step, send_telegram_message, 
    round_to_tick, get_last_thursday_of_month, implied_volatility, get_redis_connection,get_option_ltp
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
from django.db import transaction
from django.http import JsonResponse, HttpResponseBadRequest
from django.views.decorators.http import require_POST
from .models import Account ,UserProfile  # adjust import path if needed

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
    # --- FIX: Clear any old messages before rendering the login page ---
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

                # Case 3: Regular user without 2FA or any other case, just log them in.
                # The dashboard view will handle prompting for 2FA setup.
                login(request, user)
                
                return redirect('dashboard')
            else:
                messages.error(request, "Invalid username or password.")
    else:
        form = CustomAuthenticationForm()
    return render(request, 'registration/login.html', {'form': form})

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
            
            # **BUG FIX**: Set the correct expiry dates for all trial features
            trial_end_date = timezone.now() + timedelta(days=2)
            
            # --- FIX: Create a UserProfile object with the phone number ---
            phone_number = form.cleaned_data.get('phone_number')
            UserProfile.objects.create(user=user, phone_number=phone_number)
            
            account = Account.objects.create(
                user=user,
                account_name=f"{user.username}-account",
                is_master=False,
                secret_question=form.cleaned_data['secret_question'],
                # Set specific expiry dates for trial access
                dashboard_expiry=trial_end_date,
                algotrading_expiry=trial_end_date,
                chartink_algo_expiry=trial_end_date,
                full_course_expiry=trial_end_date, # Grant course access for trial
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
    # --- FIX: Clear any old messages before rendering the 2FA page ---
    storage = get_messages(request)
    for message in storage:
        pass
    storage.used = True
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
            # if 'show_2fa_popup' in request.session:
            #     del request.session['show_2fa_popup']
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

# --- NEW: A simple view to clear the session flag via JavaScript ---
def clear_2fa_success_flag(request):
    if 'show_2fa_success_popup' in request.session:
        del request.session['show_2fa_success_popup']
    return JsonResponse({'status': 'ok'})
def otp_verify_view(request):
    """
    Handles OTP verification for regular users during the login process.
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
            # --- FIX: Explicitly provide the authentication backend ---
            user.backend = 'django.contrib.auth.backends.ModelBackend'
            login(request, user)
            
            otp_login(request, device)
            del request.session['pre_2fa_user_id']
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
            # --- FIX: Check if a secret phrase exists before redirecting ---
            account = Account.objects.filter(user=user, is_master=True).first()
            if account and account.secret_phrase:
                # Phrase exists, proceed to verification
                request.session['admin_otp_verified'] = True
                return redirect('admin_phrase_verify')
            else:
                # No phrase set, log in directly
                user.backend = 'django.contrib.auth.backends.ModelBackend'
                login(request, user)
                otp_login(request, device)
                
                request.session['admin_access_granted'] = True
                request.session['admin_last_activity'] = time.time()
                
                # Clean up temporary session keys
                del request.session['admin_login_user_id']
                
                messages.success(request, "Admin access granted.")
                return redirect('admin:index')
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
                # **SECURITY FIX**: Generate a secure token for the password reset link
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
    # **SECURITY FIX**: Validate the token from the URL against the one in the session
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
        form = ForgotPasswordSecretAnswerForm(user)

    return render(request, 'registration/password_reset_step2.html', {
        'form': form,
        'secret_question': account.get_secret_question_display()
    })

def password_reset_setup_2fa(request, token):
    # **SECURITY FIX**: Validate the token from the URL against the one in the session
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
            # On successful password reset, clear the tokens from the session
            if 'password_reset_token' in request.session:
                del request.session['password_reset_token']
            if 'password_reset_user_id' in request.session:
                del request.session['password_reset_user_id']
            messages.success(request, "Your password has been successfully reset.")
            return redirect('login')
    else:
        form = FormClass(user)
    context = {
        'form': form,
        'user': user,
        'token': token 
    }
    return render(request, 'registration/custom_password_reset_confirm.html', context)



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
    account = Account.objects.filter(user=user, is_master=True).first()

    if request.method == 'POST':
        phrase_words = [request.POST.get(f'word_{i}', '') for i in range(1, 16)]
        secret_phrase = ' '.join(phrase_words).strip()
        
        if account and account.check_secret_phrase(secret_phrase):
            # --- FIX: Correctly log in the user and set the admin session flag ---
            user.backend = 'django.contrib.auth.backends.ModelBackend'
            login(request, user)
            otp_login(request, TOTPDevice.objects.get(user=user, confirmed=True))
            
            request.session['admin_access_granted'] = True
            request.session['admin_last_activity'] = time.time()
            
            # Clean up temporary session keys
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
    
    # Device Detection
    user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
    is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    
    # Fetch Core Data
    accounts = Account.objects.filter(user=request.user).order_by('-is_master')
    primary_account = accounts.first()
    if primary_account:
        primary_account.refresh_from_db()  # Ensure latest DB state
    
    # Prepare User-Specific Algotrading Forms
    account_algo_forms = {
        account.id: AlgoTradingSettingsForm(instance=account, prefix=f"algo-{account.id}")
        for account in accounts
    }
    account_options_forms = {
        account.id: OptionsTradingSettingsForm(instance=account, prefix=f"options-{account.id}")
        for account in accounts
    }
    account_retest_forms = {
        account.id: RetestBreakoutSettingsForm(instance=account, prefix=f"retest-{account.id}")
        for account in accounts
    }
    
    # Determine Subscription Status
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

    # --- START OF FIX: Simplified and reliable 2FA Popup Logic ---
    # The decision to show the prompt is now made here cleanly on every dashboard load.
    # The frontend JS (sessionStorage) will handle showing it only once per browser session.
    should_show_2fa_prompt = False
    if not request.user.is_superuser and not TOTPDevice.objects.filter(user=request.user, confirmed=True).exists():
        should_show_2fa_prompt = True

    # This handles the one-time success message after 2FA is set up.
    # .pop() reads the value and removes it from the session, ensuring it only shows once.
    show_2fa_success_popup = request.session.pop('show_2fa_success_popup', False)
    # --- END OF FIX ---
    
    context = {
        'accounts': accounts,
        'account_algo_forms': account_algo_forms,
        'account_options_forms': account_options_forms,
        'account_retest_forms': account_retest_forms,
        'show_morning_prompt': show_morning_prompt,
        'primary_account': primary_account,
        'market_open': is_market_open(),
        'is_on_trial': is_on_trial,
        'has_active_subscription': has_active_subscription,
        # Pass the new, reliable variables to the context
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

            # --- NEW: Detailed Telegram Alert ---
            action = "updated" if instance else "created"
            
            # Handle optional/boolean fields for clear messaging
            alert_name = strategy.alert_name or "Not set"
            time_exit = f"{strategy.time_based_exit_minutes} mins" if strategy.time_based_exit_minutes else "Not set"
            conditions = strategy.chartink_conditions or "Not set"
            
            # --- FIX: Handle JSONField (list) correctly ---
            # The original code treated this as a ManyToManyField, which caused an error.
            # This now correctly checks if the list is not empty and joins the strings.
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
        'simulation_trades': []
    }
    
    # --- FIX: Use the more direct 'live_ohlc_data' cache for LTP lookups ---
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

             # --- FIX START: Enrich the top movers lists with OHLC data ---
            enriched_gainers = []
            for stock in top_gainers:
                symbol = stock.get('symbol')
                if symbol in live_ohlc_data:
                    # Merge the simple gainer data with the full OHLC data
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
            # --- FIX END ---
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
            
            # --- FIX: Simplified and more reliable LTP lookup ---
            ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
            
            pnl = 0
            if ltp and trade.entry_price:
                # Correctly calculate P&L for both BUY and SELL trades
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
    # Fallback for non-AJAX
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
    # Fallback for non-AJAX
    form = AlgoTradingSettingsForm(request.POST, instance=account, prefix=f"algo-{account.id}")
    if form.is_valid():
        form.save()
        messages.success(request, "Settings updated.")
    return redirect('dashboard')
# --- NEW: View to handle Retest Breakout settings updates via AJAX ---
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
def subscription_view(request):
    message = None
    if request.method == 'POST' and 'activate_license' in request.POST:
        license_form = LicenseKeyForm(request.POST)
        if license_form.is_valid():
            key_str = license_form.cleaned_data['license_key']
            try:
                # Use a transaction to ensure data integrity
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

                    # Simplified: Full course access is now tied to specific plans
                    if license_key.plan_type in ['basic', 'premium', 'one_to_one', 'elite']:
                        # Assuming a 1-year access for any full course plan
                        user_account.full_course_expiry = update_expiry(user_account.full_course_expiry, 365) 
                    
                    # This logic is no longer needed as we removed individual course purchases
                    # if license_key.plan_type == 'individual' and license_key.course:
                    #     user_account.purchased_courses.add(license_key.course)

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
    """
    Displays the course library for subscribed users. Access is controlled by middleware.
    Superusers can also add new recordings from this page.
    """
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

    # Fetch all courses with their recordings. The middleware has already verified access.
    all_courses = Course.objects.all().prefetch_related('recordings').order_by('title')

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
def place_single_option_sell_sell(request):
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


@login_required
def delete_account(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if not account.is_master:
        account.delete()
    return redirect('dashboard')


@login_required
def kite_login(request, account_id):
    # --- START OF FIX ---
    # Allow superusers to access any account, while regular users can only access their own.
    if request.user.is_superuser:
        account = get_object_or_404(Account, id=account_id)
    else:
        account = get_object_or_404(Account, id=account_id, user=request.user)
    # --- END OF FIX ---
    
    if not account.api_key:
        messages.error(request, "API Key is not set for this account. Please edit the account to add it.")
        return redirect('dashboard')

    request.session['kite_login_account_id'] = account_id
    kite = KiteConnect(api_key=account.api_key)
    return redirect(kite.login_url())


@login_required
def toggle_algo_status(request, account_id, engine_type):
    """
    Handles AJAX requests to toggle the status of a trading engine.
    """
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
        # This new logic makes the callback stateless and resilient to session timeouts.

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
        # This is the most likely candidate for the token generation attempt.
        target_account = Account.objects.filter(user=request.user, access_token__isnull=True).first()

        if not target_account:
            messages.error(request, "Could not find an unconnected account to link this token to. Please try logging in to Kite again.")
            return redirect('dashboard')
            
        kite = KiteConnect(api_key=target_account.api_key)
        data = kite.generate_session(request_token, api_secret=target_account.api_secret)
        
        # The data from Kite includes the actual user_id (client_id) associated with the API key.
        # We can use this for an even more robust check if needed, but for now, this is sufficient.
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
        # This form doesn't use a prefix, so we pass None to the helper.
        return _handle_ajax_form(request, TradingSettingsForm, account, prefix=None)
    
    # Fallback for non-AJAX (though the frontend is now AJAX-only)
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
# --- FIX: New View for Live Tracker Price Updates ---
@login_required
def get_tracked_trades_ltp(request):
    if not request.user.is_superuser:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=403)
    try:
        open_live_trades = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
        pnl_key = f"live_tracker_pnl:{request.user.id}:{datetime.now(pytz.timezone('Asia/Kolkata')).date().isoformat()}"
        total_pnl = float(redis_client.get(pnl_key) or 0.0)
        live_trades_data = []
        if open_live_trades.exists():
            # --- FIX START: Use Redis cache instead of live API call ---
            live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
            # --- FIX END ---
            for trade in open_live_trades:
                ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
                pnl = (ltp - trade.entry_price) if trade.transaction_type == 'BUY' else (trade.entry_price - ltp)
                total_pnl += pnl
                live_trades_data.append({'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type, 'trade_type': trade.trade_type, 'option_type': trade.option_type, 'entry_price': trade.entry_price, 'ltp': ltp, 'pnl': pnl})
        return JsonResponse({'trades': live_trades_data, 'total_pnl': total_pnl})
    except Exception as e:
        logger.error(f"Error fetching tracked LTPs for superuser: {e}")
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


def place_option_order_with_retry(kite, tradingsymbol, quantity, transaction_type, product_type):
    """
    Places a LIMIT order for an option and retries if not filled quickly.
    This handles rapid market moves by canceling and replacing the order at a new price.
    """
    max_retries = 3
    for attempt in range(max_retries):
        try:
            # 1. Fetch the latest price to determine the limit price
            api_instrument = f"NFO:{tradingsymbol}"
            ltp_data = kite.ltp(api_instrument)
            latest_ltp = ltp_data[api_instrument]['last_price']
            if not latest_ltp > 0:
                raise Exception("Cannot place order, option price is 0 (illiquid).")

            # 2. Calculate a competitive limit price (e.g., 2% above LTP for a BUY)
            price_buffer = 1.02 if transaction_type == kite.TRANSACTION_TYPE_BUY else 0.98
            limit_price = round_to_tick(latest_ltp * price_buffer)
            
            logger.info(f"Attempt {attempt + 1}: Placing LIMIT order for {tradingsymbol} at {limit_price}")

            # 3. Place the LIMIT order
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

            # 4. Wait briefly for the order to fill
            time.sleep(2) # Wait 2 seconds

            # 5. Check order status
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
                
                else: # Order is still 'OPEN', 'PENDING', etc.
                    logger.warning(f"Order {order_id} not filled on attempt {attempt + 1}. Cancelling and retrying...")
                    kite.cancel_order(kite.VARIETY_REGULAR, order_id)
                    # Loop will continue to the next attempt
            else:
                raise Exception("Could not retrieve order history after placement.")

        except Exception as e:
            logger.error(f"Exception on attempt {attempt + 1} for {tradingsymbol}: {e}", exc_info=True)
            if attempt == max_retries - 1: # If it's the last attempt, return the error
                return None, 'FAILED', 0, str(e)
            time.sleep(1) # Wait before next retry
    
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
            trade_symbol, entry_price = symbol, stock_ltp
            if trade_type == 'OPTION':
                trade_symbol, _, _ = find_best_option_contract(primary_account, symbol, stock_ltp, option_type, primary_account.manual_option_strike_percentage)
                if not trade_symbol: raise Exception(f"No valid option contracts for '{symbol}'.")
                 
                # --- FIX START: Fetch required data and pass all arguments to get_option_ltp ---
                instrument_map = json.loads(redis_client.get('instrument_map') or '{}')
                entry_price = get_option_ltp(primary_account, trade_symbol, instrument_map, live_ohlc_data)
                # --- FIX END ---
                # entry_price = get_option_ltp(primary_account, trade_symbol)
            if not entry_price or entry_price <= 0: raise Exception(f"Could not get a valid entry price for {trade_symbol}.")
            LiveTrackedTrade.objects.create(user=user, symbol=trade_symbol, trade_type=trade_type, option_type=option_type, transaction_type=transaction_type, entry_price=entry_price, status='LIVE_TRACKING')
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
    """
    Squares off all trades within a specific group for the user via an AJAX request.
    """
    trades_to_close = Trade.objects.filter(trade_group_id=trade_group_id, account__user=request.user, status='OPEN')
    if not trades_to_close.exists():
        return JsonResponse({'status': 'error', 'message': 'No open trades found for this group.'}, status=404)

    # Use a single primary account's Kite connection for fetching live data
    primary_account = Account.objects.filter(user=request.user, is_master=True).first()
    if not primary_account:
        primary_account = Account.objects.filter(user=request.user).first()
    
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
        message = f"Completed with errors. Initiated square off for {success_count} trade(s)."
        return JsonResponse({'status': 'error', 'message': message, 'errors': error_messages}, status=207)
# --- FIX: All settings views now handle AJAX requests correctly ---
def _handle_ajax_form(request, form_class, account, prefix):
    """Helper function to process AJAX form submissions."""
    form = form_class(request.POST, instance=account, prefix=prefix)
    if form.is_valid():
        form.save()
        messages.success(request, f"Settings for '{account.account_name}' updated successfully.")
    else:
        # Combine all form errors into a single message
        error_str = "; ".join([f"{field}: {', '.join(errors)}" for field, errors in form.errors.items()])
        messages.error(request, f"Update failed: {error_str}")

    # Prepare messages for the response header
    storage = get_messages(request)
    response_messages = [{'message': m.message, 'tags': m.tags} for m in storage]
    response = JsonResponse({'status': 'ok' if form.is_valid() else 'error'})
    response['X-Messages'] = json.dumps(response_messages)
    return response
@login_required
@require_POST
def square_off_all_trades(request):
    """
    Squares off all open cash and option trades for the user via AJAX.
    """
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
    """
    FIX: API endpoint to calculate P&L. Reads ALL price data from Redis cache
    to be extremely fast and avoid blocking network calls that cause H20 timeouts.
    """
    total_pnl = 0
    open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
    
    if not open_trades_qs.exists():
        return JsonResponse({'overall_pnl': 0})

    try:
        # --- FIX START: Fetch all price data from Redis cache ONLY ---
        # The websocket worker is responsible for keeping this cache up-to-date.
        # This view's only job is to read from it, which is extremely fast.
        live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
        # --- FIX END ---

        for trade in open_trades_qs:
            # We look up the price in the cache, regardless of trade type.
            # The websocket worker should be populating this cache for both cash and option symbols.
            ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
            
            if ltp and trade.entry_price:
                pnl = (ltp - trade.entry_price) * trade.quantity if trade.transaction_type == 'BUY' else (trade.entry_price - ltp) * trade.quantity
                total_pnl += pnl
                
    except Exception as e:
        logger.error(f"Error calculating overall P&L for user {request.user.username}: {e}")
        return JsonResponse({'error': 'Could not calculate P&L.'}, status=500)

    return JsonResponse({'overall_pnl': total_pnl})


@login_required
@user_passes_test(is_superuser)
def live_tracker_view(request):
    """Renders the live trade tracker page."""
    return render(request, 'trading/live_tracker.html')
    
def find_best_option_contract(primary_account, underlying_symbol, ltp, option_type, target_percentage):
    """
    This function encapsulates the logic to find the best option contract.
    It now includes a fallback to fetch the full instrument list if the
    primary Redis cache is incomplete.
    FIXED: Handles both string and datetime.date expiry dates robustly.
    """
    ist = pytz.timezone('Asia/Kolkata')
    today = datetime.now(ist).date()

    # --- Data Fetching: Try primary cache, then fallback to full list ---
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
                # Ensure expiry is a string before caching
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

    # Filter contracts by option type and valid expiry
    relevant_contracts = [
        c for c in relevant_contracts
        if c.get('instrument_type') == option_type
    ]

    if not relevant_contracts:
        logger.warning(f"No contracts found for {underlying_symbol} {option_type} even after fallback.")
        return None, None, None

    # --- Expiry Selection Logic ---
    # FIX: Handle both string and datetime.date expiry objects
    all_future_expiries = sorted(list(set(
        datetime.fromisoformat(c['expiry']).date() if isinstance(c['expiry'], str) else c['expiry']
        for c in relevant_contracts
        if c.get('expiry') and (datetime.fromisoformat(c['expiry']).date() if isinstance(c['expiry'], str) else c['expiry']) >= today
    )))

    if not all_future_expiries:
        logger.warning(f"No future expiries found for {underlying_symbol} in the instrument map.")
        return None, None, None
    
    selected_expiry = all_future_expiries[0]
    logger.info(f"Found nearest expiry for {underlying_symbol} as {selected_expiry}")

    # --- Strike Selection Logic ---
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
        key=lambda c: abs(c['strike'] - ideal_strike)
    )

    logger.info(f"Found best match for {underlying_symbol}: {best_match['tradingsymbol']} with strike {best_match['strike']}")
    return best_match['tradingsymbol'], best_match['strike'], best_match['lot_size']

@login_required
@user_passes_test(is_superuser)
def get_live_tracker_data(request):
    """
    API endpoint to fetch data for the live tracker page. Now includes persistent P&L.
    """
    IST = pytz.timezone('Asia/Kolkata')
    today_iso = datetime.now(IST).date().isoformat()
    pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"

    try:
        # Step 1: Get realized P&L from Redis. If it doesn't exist, calculate it from DB for today.
        realized_pnl_raw = redis_client.get(pnl_key)
        if realized_pnl_raw is None:
            # First time accessing today, so we calculate historical P&L for the day
            start_of_day_ist = IST.localize(datetime.combine(datetime.now(IST).date(), dt_time.min))
            closed_today = LiveTrackedTrade.objects.filter(
                user=request.user, status='CLOSED', exit_time__gte=start_of_day_ist
            )
            realized_pnl = sum(trade.pnl for trade in closed_today if trade.pnl is not None)
            redis_client.set(pnl_key, realized_pnl, ex=86400) # Expire in 24 hours
        else:
            realized_pnl = float(realized_pnl_raw)

        # Step 2: Calculate unrealized P&L from open positions
        open_live_trades = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
        unrealized_pnl = 0
        live_trades_data = []
        
        if open_live_trades.exists():
            live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
            for trade in open_live_trades:
                ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
                
                if trade.transaction_type == 'BUY':
                    pnl = (ltp - trade.entry_price)
                else: # SELL
                    pnl = (trade.entry_price - ltp)
                
                unrealized_pnl += pnl

                live_trades_data.append({
                    'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type,
                    'trade_type': trade.trade_type, 'option_type': trade.option_type,
                    'entry_price': trade.entry_price, 'ltp': ltp, 'pnl': pnl,
                })

        # Step 3: Combine realized and unrealized P&L for the total
        total_pnl = realized_pnl + unrealized_pnl

        return JsonResponse({'trades': live_trades_data, 'total_pnl': total_pnl})

    except Exception as e:
        logger.error(f"Error fetching live tracker data: {e}")
        return JsonResponse({'error': 'Could not fetch live data'}, status=500)


@login_required
@user_passes_test(is_superuser)
@require_POST
def square_off_tracker_trade(request, trade_id):
    """Squares off a single tracked trade and updates the daily realized P&L in Redis."""
    try:
        trade = get_object_or_404(LiveTrackedTrade, id=trade_id, user=request.user, status='LIVE_TRACKING')
        
        live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
        ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
        
        trade.exit_price = ltp
        if trade.transaction_type == 'BUY':
            trade.pnl = (trade.exit_price - trade.entry_price)
        else: # SELL
             trade.pnl = (trade.entry_price - trade.exit_price)

        trade.exit_time = timezone.now()
        trade.status = 'CLOSED'
        trade.exit_reason = 'Manual Square Off'
        trade.save()
        
        # --- FIX: Atomically update the daily realized P&L in Redis ---
        IST = pytz.timezone('Asia/Kolkata')
        today_iso = datetime.now(IST).date().isoformat()
        pnl_key = f"live_tracker_pnl:{request.user.id}:{today_iso}"
        redis_client.incrbyfloat(pnl_key, trade.pnl)
        
        return JsonResponse({'status': 'ok', 'message': f'{trade.symbol} squared off.'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@user_passes_test(is_superuser)
@require_POST
def square_off_all_tracker_trades(request):
    """Squares off all tracked trades and updates the daily realized P&L in Redis for each."""
    trades_to_close = LiveTrackedTrade.objects.filter(user=request.user, status='LIVE_TRACKING')
    if not trades_to_close.exists():
        return JsonResponse({'status': 'ok', 'message': 'No live tracked trades to square off.'})
        
    try:
        live_ohlc_data = json.loads(redis_client.get('live_ohlc_data') or '{}')
        
        total_pnl_from_batch = 0

        for trade in trades_to_close:
            ltp = live_ohlc_data.get(trade.symbol, {}).get('ltp', trade.entry_price)
            
            trade.exit_price = ltp
            if trade.transaction_type == 'BUY':
                trade.pnl = (trade.exit_price - trade.entry_price)
            else: # SELL
                trade.pnl = (trade.entry_price - trade.exit_price)
            
            total_pnl_from_batch += trade.pnl
            
            trade.exit_time = timezone.now()
            trade.status = 'CLOSED'
            trade.exit_reason = 'Square Off All'
            trade.save()
        
        # --- FIX: Atomically update the daily realized P&L in Redis ---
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
                    if inst['name'] == symbol and inst['strike'] == strike_price and inst['instrument_type'] == option_type and inst['expiry'] > datetime.now().date()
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
                f"RECONCILE ERROR [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {e}")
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
                    trade.status = 'OPEN'  # Revert to open if exit fails
                    trade.exit_order_id = None
                    trade.save()
                    order_logger.error(
                        f"RECONCILED [EXIT FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {order['status_message']}")
                    break
        except Exception as e:
            order_logger.error(
                f"RECONCILE ERROR [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {e}")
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

@login_required
def contact_view(request):
    """Renders the contact page."""
    # This assumes your contact.html file is located in a 'trading' app's template folder.
    return render(request, 'trading/documentation/contact.html')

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
    return JsonResponse({'status': 'error', 'message': 'Invalid request method method.'})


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
    API endpoint to fetch live Nifty 50 data.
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
@login_required
def place_manual_fo_trade(request):
    """Handles manual F&O trades from the F&O dashboard."""
    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        trade_type = request.POST.get('trade_type')
        option_type = request.POST.get('option_type')
        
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
                    variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NFO,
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
                
                option_symbol, _, lot_size = find_best_option_contract(primary_account, symbol, stock_ltp, option_type, primary_account.manual_option_strike_percentage)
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
    """Renders the dedicated F&O dashboard page."""
    context = {}
    return render(request, 'trading/fo_dashboard.html', context)

@csrf_exempt
def get_fo_dashboard_data(request):
    """
    API endpoint to get the F&O dashboard data.
    This function now prioritizes fetching data from Redis and falls back to
    the database if the Redis cache is not available or empty.
    """
    data = {
        'top_sectors': [],
        'bottom_sectors': [],
        'fno_gainers': [],
        'fno_losers': []
    }
    
    try:
        # First, attempt to fetch from Redis cache for quick retrieval
        if redis_client:
            top_sectors_raw = redis_client.get('top_sectors')
            bottom_sectors_raw = redis_client.get('bottom_sectors')
            fno_gainers_raw = redis_client.get('fno_gainers')
            fno_losers_raw = redis_client.get('fno_losers')

            if top_sectors_raw and bottom_sectors_raw and fno_gainers_raw and fno_losers_raw:
                data['top_sectors'] = json.loads(top_sectors_raw)
                data['bottom_sectors'] = json.loads(bottom_sectors_raw)
                data['fno_gainers'] = json.loads(fno_gainers_raw)
                data['fno_losers'] = json.loads(fno_losers_raw)
                logger.info("F&O dashboard data fetched from Redis cache cache.")
                return JsonResponse(data)

        # If cache is empty or not available, fall back to the database
        logger.warning("Redis cache is empty or unavailable. Falling back to database query.")
        
        # Fetch the latest timestamp available in the CandleStick data
        latest_timestamp = CandleStick.objects.aggregate(Max('timestamp'))['timestamp__max']
        
        if not latest_timestamp:
            return JsonResponse(data)
            
        # Get all candles for the latest timestamp
        latest_candles = CandleStick.objects.filter(timestamp=latest_timestamp)
        
        # Build lists of gainers and losers
        all_stocks_data = []
        for candle in latest_candles:
            if candle.open and candle.open != 0:
                change_pct = ((candle.close - candle.open) / candle.open) * 100
            else:
                change_pct = 0

            stock_info = {
                'symbol': candle.symbol,
                'price': candle.close,
                'open': candle.open,
                'high': candle.high,
                'low': candle.low,
                'change': change_pct
            }
            all_stocks_data.append(stock_info)

        # Filter for F&O stocks and categorize
        fno_gainers = [
            s for s in all_stocks_data 
            if s['symbol'] in settings.SIMULATION_FNO_STOCKS and s['change'] >= 0
        ]
        fno_losers = [
            s for s in all_stocks_data 
            if s['symbol'] in settings.SIMULATION_FNO_STOCKS and s['change'] < 0
        ]

        # Sort and limit the lists
        fno_gainers.sort(key=lambda x: x['change'], reverse=True)
        fno_losers.sort(key=lambda x: x['change'])

        data['fno_gainers'] = fno_gainers[:10]
        data['fno_losers'] = fno_losers[:10]
        
        # For sectors, since there is no database model, use the mock client as a last resort
        top_sectors_raw = redis_client.get('top_sectors')
        bottom_sectors_raw = redis_client.get('bottom_sectors')
        if top_sectors_raw:
            data['top_sectors'] = json.loads(top_sectors_raw)
        if bottom_sectors_raw:
            data['bottom_sectors'] = json.loads(bottom_sectors_raw)
            
    except Exception as e:
        logger.error(f"Error fetching F&O dashboard data: {e}", exc_info=True)
        # Return an empty but valid JSON response so the client doesn't crash
        return JsonResponse(data)

    return JsonResponse(data)
@login_required
@csrf_exempt
def place_manual_fo_trade(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Invalid request method'}, status=400)

    try:
        data = json.loads(request.body)
        symbol = data.get('symbol')
        trade_type = data.get('trade_type')  # 'OPTION' or 'FUTURE'
        option_type = data.get('option_type')  # 'CE' or 'PE' (for options)
        transaction_type = data.get('transaction_type')  # 'BUY' or 'SELL'
        quantity = int(data.get('quantity', 0))

        if not all([symbol, trade_type, transaction_type, quantity > 0]):
            return JsonResponse({'status': 'error', 'message': 'Missing or invalid parameters'}, status=400)

        account = request.user.account
        trading_client = OptionsTradingClient(account)  # Reuse existing client logic

        # Validate market conditions
        if not is_market_open():
            return JsonResponse({'status': 'error', 'message': 'Market is closed'}, status=403)

        # For options, find the best contract; for futures, validate symbol
        if trade_type == 'OPTION':
            if not option_type in ['CE', 'PE']:
                return JsonResponse({'status': 'error', 'message': 'Invalid option type'}, status=400)
            option_symbol, lot_size = trading_client._find_best_option_contract(
                {'symbol': symbol, 'ltp': get_option_ltp(symbol)}, option_type
            )
            if not option_symbol:
                return JsonResponse({'status': 'error', 'message': 'No suitable contract found'}, status=400)
            symbol = option_symbol
            quantity = lot_size * (quantity // lot_size)  # Adjust to lot size
        else:  # FUTURE
            # Validate futures contract (ensure it exists in nfo_instruments)
            if symbol not in trading_client.nfo_lookup_map:
                return JsonResponse({'status': 'error', 'message': 'Invalid futures contract'}, status=400)

        # Liquidity and capital check
        if not trading_client._check_liquidity(symbol, quantity):
            return JsonResponse({'status': 'error', 'message': 'Insufficient liquidity'}, status=400)

        limit_price, required_capital = trading_client._calculate_order_details(symbol, quantity)
        if not trading_client._has_sufficient_capital(required_capital, symbol):
            return JsonResponse({'status': 'error', 'message': 'Insufficient capital'}, status=400)

        # Place order
        with transaction.atomic():
            trade = AlgoTrade.objects.create(
                account=account,
                symbol=symbol,
                transaction_type=transaction_type,
                trade_type=trade_type,
                quantity=quantity,
                entry_price=limit_price,
                status='PENDING_ENTRY',
                entry_time=timezone.now()
            )
            order_id = trading_client.place_order_with_retry(
                exchange=trading_client.kite.EXCHANGE_NFO,
                tradingsymbol=symbol,
                transaction_type=transaction_type,
                quantity=quantity,
                product=trading_client.kite.PRODUCT_MIS,
                order_type=trading_client.kite.ORDER_TYPE_LIMIT,
                price=limit_price
            )
            trade.entry_order_id = order_id
            trade.save(update_fields=['entry_order_id'])

        # Notify user
        send_telegram_message(
            f"Manual {trade_type} order placed for {symbol} ({transaction_type}, Qty: {quantity}, Order ID: {order_id})"
        )

        return JsonResponse({
            'status': 'success',
            'message': 'Order placed successfully',
            'order_id': order_id,
            'trade_id': trade.id
        })

    except Exception as e:
        ot_logger.error(f"MANUAL_TRADE_FAILED ({request.user.username}): {str(e)}")
        return JsonResponse({'status': 'error', 'message': f'Failed to place order: {str(e)}'}, status=500)