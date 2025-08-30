from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django_otp import login as otp_login
from django_otp.plugins.otp_totp.models import TOTPDevice
from trading.forms import (
    CustomAuthenticationForm, CustomSignupForm, ForgotPasswordStep1Form,
    ForgotPasswordSecretAnswerForm, ForgotPasswordSetPasswordForm, CustomSetPasswordForm
)
from trading.models import Account, User
from django_ratelimit.decorators import ratelimit
import qrcode
from io import BytesIO
import base64
import uuid
import logging
from trading.decorators import token_required  # Updated import
logger = logging.getLogger(__name__)

@ratelimit(key='ip', rate='5/m', block=True)
def login_view(request):
    """Handle user login."""
    if request.user.is_authenticated:
        return redirect('dashboard', token='user_token')  # Replace with actual token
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
                if not user.is_superuser:
                    if not TOTPDevice.objects.filter(user=user, confirmed=True).exists():
                        request.session['show_2fa_popup'] = True
                    else:
                        request.session.pop('show_2fa_popup', None)
                return redirect('dashboard', token='user_token')  # Replace with actual token
            else:
                messages.error(request, "Invalid username or password.")
    else:
        form = CustomAuthenticationForm()
    return render(request, 'registration/login.html', {'form': form})

def logout_view(request):
    """Handle user logout."""
    if request.user.is_authenticated:
        logger.info(f"User {request.user.username} logged out")
        if 'admin_access_granted' in request.session:
            del request.session['admin_access_granted']
    logout(request)
    return redirect('login')

def signup_view(request):
    """Handle user signup."""
    if request.user.is_authenticated:
        return redirect('dashboard', token='user_token')  # Replace with actual token
    if request.method == 'POST':
        form = CustomSignupForm(request.POST)
        if form.is_valid():
            user = form.save()
            trial_end_date = timezone.now() + timedelta(days=2)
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
            return redirect('dashboard', token='user_token')  # Replace with actual token
    else:
        form = CustomSignupForm()
    return render(request, 'registration/signup.html', {'form': form})

@login_required
def setup_2fa_view(request):
    """Set up two-factor authentication."""
    user = request.user
    if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
        messages.error(request, "2FA is already configured for your account.")
        return redirect('dashboard', token='user_token')  # Replace with actual token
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
            return redirect('dashboard', token='user_token')  # Replace with actual token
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
    """API endpoint to clear 2FA success flag."""
    if 'show_2fa_success_popup' in request.session:
        del request.session['show_2fa_success_popup']
    return JsonResponse({'status': 'ok'})

def otp_verify_view(request):
    """Handle OTP verification for login."""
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
            return redirect('dashboard', token='user_token')  # Replace with actual token
        else:
            messages.error(request, "Invalid OTP token. Please try again.")
    
    return render(request, 'registration/otp_verify.html')

def admin_login(request):
    """Handle admin login."""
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
    """Verify OTP for admin login."""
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

def admin_secret_phrase_verify_view(request):
    """Verify secret phrase for admin login."""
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

@ratelimit(key='ip', rate='5/m', block=True)
def forgot_password_step1(request):
    """Initiate password reset process."""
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
    """Verify secret answer for password reset."""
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
        'secret_question': account.get_secret_question_display(),
        'token': token,
    })

def password_reset_setup_2fa(request, token):
    """Set up 2FA during password reset."""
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
        token_input = request.POST.get('otp_token')
        if device.verify_token(token_input):
            device.confirmed = True
            device.save()
            account = Account.objects.get(user=user)
            account.is_2fa_enabled = True
            account.save()
            messages.success(request, "Two-Factor Authentication has been enabled. You can now set your new password.")
            return redirect('custom_password_reset_confirm', token=token)
        else:
            messages.error(request, "Invalid OTP token. Please try again.")

    otpauth_url = device.config_url
    img = qrcode.make(otpauth_url)
    buffered = BytesIO()
    img.save(buffered, format="PNG")
    img_str = base64.b64encode(buffered.getvalue()).decode('utf-8')
    qr_code_data = f"data:image/png;base64,{img_str}"
    return render(request, 'registration/password_reset_force_setup_2fa.html', {'qr_code': qr_code_data, 'token': token})

def custom_password_reset_confirm(request, token):
    """Confirm new password during reset."""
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
        form = FormClass(user)
    context = {'form': form, 'user': user, 'token': token}
    return render(request, 'registration/custom_password_reset_confirm.html', context)

def superuser_password_reset_step1_totp(request):
    """Step 1 for superuser password reset: Verify TOTP."""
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
    """Step 2 for superuser password reset: Verify secret phrase."""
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
            messages.error(request, "The secret phrase is incorrect. Please try again.")
    
    return render(request, 'registration/superuser_password_reset_step2.html')

def superuser_password_reset_step3_confirm(request):
    """Step 3 for superuser password reset: Set new password."""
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
        form = SetPasswordForm(user)
    return render(request, 'registration/superuser_password_reset_step3.html', {'form': form})

def password_reset_done(request):
    """Render password reset completion page."""
    return render(request, 'registration/password_reset_done.html')