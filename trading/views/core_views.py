from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from trading.decorators import token_required  # Updated import
from trading.forms import LicenseKeyForm, AlgoTradingSettingsForm, OptionsTradingSettingsForm
from trading.models import Account, Course, ClassRecording, LicenseKey
from trading.utils import is_market_open
import pytz
from datetime import datetime, time as dt_time
import logging
import uuid

logger = logging.getLogger(__name__)

def home(request):
    """Render the homepage."""
    if request.user.is_authenticated:
        return redirect('dashboard', token='user_token')  # Replace with actual token logic
    return render(request, 'trading/landing_page.html')

@login_required
@token_required
def dashboard(request, token):
    """Render the user dashboard."""
    if request.user.is_staff and not request.user.is_superuser and not request.session.get('django_otp_verified'):
        logger.info(f"Admin {request.user.username} not OTP verified, redirecting")
        return redirect('login')
    
    user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
    is_mobile = 'mobile' in user_agent or 'android' in user_agent or 'iphone' in user_agent
    
    accounts = Account.objects.filter(user=request.user).order_by('-is_master')
    primary_account = accounts.first()
    if primary_account:
        primary_account.refresh_from_db()
    
    account_algo_forms = {
        account.id: AlgoTradingSettingsForm(instance=account, prefix=f"algo-{account.id}")
        for account in accounts
    }
    account_options_forms = {
        account.id: OptionsTradingSettingsForm(instance=account, prefix=f"options-{account.id}")
        for account in accounts
    }
    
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
    
    show_2fa_popup = False
    show_2fa_success_popup = request.session.get('show_2fa_success_popup', False)
    
    if not request.user.is_superuser and not TOTPDevice.objects.filter(user=request.user, confirmed=True).exists():
        show_2fa_popup = True
        request.session['show_2fa_popup'] = True
    
    if show_2fa_success_popup:
        request.session.pop('show_2fa_success_popup', None)
    
    context = {
        'accounts': accounts,
        'account_algo_forms': account_algo_forms,
        'account_options_forms': account_options_forms,
        'show_morning_prompt': show_morning_prompt,
        'primary_account': primary_account,
        'market_open': is_market_open(),
        'is_on_trial': is_on_trial,
        'has_active_subscription': has_active_subscription,
        'show_2fa_success_popup': show_2fa_success_popup,
        'show_2fa_popup': show_2fa_popup,
        'token': token,
    }
    
    template_name = 'trading/dashboard_mobile.html' if is_mobile else 'trading/dashboard.html'
    logger.info(f"{'Mobile' if is_mobile else 'Desktop'} device detected for {request.user.username}. Serving {template_name}.")
    return render(request, template_name, context)

@login_required
@token_required
def generate_link_view(request, token):
    """Generate a unique link for user actions."""
    if request.method == 'POST':
        generated_token = str(uuid.uuid4())
        # Save the token in the session or database as needed
        request.session['generated_link_token'] = generated_token
        messages.success(request, "Link generated successfully!")
        return redirect('dashboard', token=token)
    return render(request, 'trading/generate_link.html', {'token': token})

@login_required
@token_required
def subscription_view(request, token):
    """Handle subscription activation."""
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
                return redirect('dashboard', token=token)
            except LicenseKey.DoesNotExist:
                message = "Invalid or already used license key."
    else:
        license_form = LicenseKeyForm()

    return render(request, 'trading/subscription.html', {'license_form': license_form, 'message': message, 'token': token})

@login_required
@token_required
def class_recordings(request, token):
    """Display course library for subscribed users."""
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
        return redirect('class_recordings', token=token)

    all_courses = Course.objects.all().prefetch_related('recordings').order_by('title')
    context = {
        'courses': all_courses,
        'is_superuser': request.user.is_superuser,
        'token': token,
    }
    return render(request, 'trading/class_recordings.html', context)

@login_required
@token_required
def delete_recording(request, recording_id, token):
    """Delete a class recording (superuser only)."""
    if not request.user.is_superuser:
        return redirect('class_recordings', token=token)
    
    if request.method == 'POST':
        recording = get_object_or_404(ClassRecording, id=recording_id)
        recording.delete()
        messages.success(request, "The recording has been successfully deleted.")
    
    return redirect('class_recordings', token=token)

@login_required
@token_required
def academy_view(request, token):
    """Render the academy page."""
    return render(request, 'trading/academy.html', {'token': token})