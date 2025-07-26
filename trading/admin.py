from django_otp.admin import OTPAdminSite
from django.contrib.auth.models import User
from django_otp.plugins.otp_totp.models import TOTPDevice
from django.contrib import admin
import qrcode
import base64
from io import BytesIO
# FIX: Import all the models that will be registered with the admin site
from .models import Account, AlgoTrade, LicenseKey, Trade, SimulationTrade

class TOTPDeviceAdmin(admin.ModelAdmin):
    """
    A custom ModelAdmin for TOTP devices that shows the QR code on the add page.
    """
    add_template_name = 'admin/otp_totp/totpdevice/change_form.html'

    def add_view(self, request, form_url='', extra_context=None):
        extra_context = extra_context or {}
        
        # Generate a new secret key for the QR code
        key = TOTPDevice().key
        
        # Create the QR code image
        img = qrcode.make(f'otpauth://totp/AlgoTrader:{request.user.username}?secret={key}&issuer=AlgoTrader')
        
        # Convert image to a base64 string to embed in HTML
        buffered = BytesIO()
        img.save(buffered, format="PNG")
        img_str = base64.b64encode(buffered.getvalue()).decode('utf-8')
        
        extra_context['qr_code_image'] = f'data:image/png;base64,{img_str}'
        extra_context['secret_key'] = key

        # Pre-populate the form with the new key
        request.POST = request.POST.copy()
        request.POST['user'] = request.user.id
        request.POST['name'] = "Default" # Give it a default name
        request.POST['key'] = key
        request.POST['confirmed'] = True
        
        return super().add_view(request, form_url, extra_context=extra_context)

class CustomOTPAdminSite(OTPAdminSite):
    """
    A custom OTP admin site that allows a superuser to log in without an OTP
    token if and only if they have not yet registered a 2FA device.
    """
    def has_permission(self, request):
        if request.user.is_superuser and not request.user.is_verified():
            if not TOTPDevice.objects.filter(user=request.user).exists():
                return True
        return super().has_permission(request)

@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ('user', 'account_name', 'is_master', 'subscription_expiry', 'access_token')
    list_filter = ('is_master',)
    search_fields = ('user__username', 'account_name')


@admin.register(Trade)
class TradeAdmin(admin.ModelAdmin):
    list_display = ('account', 'symbol', 'trade_type', 'status', 'entry_price', 'exit_price', 'timestamp')
    list_filter = ('status', 'trade_type')
    search_fields = ('symbol', 'account__account_name')


@admin.register(LicenseKey)
class LicenseKeyAdmin(admin.ModelAdmin):
    list_display = ('key', 'duration_days', 'is_used', 'used_by', 'created_at')
    list_filter = ('is_used', 'duration_days')
    search_fields = ('key', 'used_by__username')

    def save_model(self, request, obj, form, change):
        if not obj.key:
            obj.key = uuid.uuid4().hex
        super().save_model(request, obj, form, change)


@admin.register(SimulationTrade)
class SimulationTradeAdmin(admin.ModelAdmin):
    list_display = ('user', 'symbol', 'status', 'entry_price', 'exit_price', 'pnl', 'exit_reason', 'entry_time')
    list_filter = ('status', 'exit_reason')
    search_fields = ('symbol', 'user__username')


@admin.register(AlgoTrade)
class AlgoTradeAdmin(admin.ModelAdmin):
    list_display = (
    'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time', 'exit_time')
    list_filter = ('status', 'transaction_type')
    search_fields = ('symbol',)
