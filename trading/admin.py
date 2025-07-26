from django.contrib import admin
from django_otp.admin import OTPAdminSite
from django_otp.plugins.otp_totp.models import TOTPDevice
import qrcode
import base64
from io import BytesIO
from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade
from django.contrib.auth.models import User
import base64 as base64lib
import binascii
from django.http import HttpResponseRedirect
from django.urls import reverse
from .models import Account, AlgoTrade, LicenseKey, Trade, SimulationTrade
from django.contrib import admin
from django_otp.plugins.otp_totp.models import TOTPDevice
import qrcode
import base64
from io import BytesIO
import binascii

class TOTPDeviceAdmin(admin.ModelAdmin):
    """
    A custom ModelAdmin for TOTP devices that generates and displays a
    Google Authenticator-compatible QR code on the 'add' page.
    """
    add_template_name = 'admin/otp_totp/totpdevice/add_form.html'
    
    # Define which fields to display in the admin list
    list_display = ('user', 'name', 'confirmed')

    def add_view(self, request, form_url='', extra_context=None):
        extra_context = extra_context or {}
        
        # Generate a new device to get a random secret key
        device = TOTPDevice()
        
        # FIX: Convert the hexadecimal key to a Base32 string for compatibility
        try:
            # The key is stored as hex, so we unhexlify it to get the raw bytes
            raw_key = binascii.unhexlify(device.key)
            # Then, encode the raw bytes into a Base32 string
            base32_key = base64.b32encode(raw_key).decode('utf-8')
        except Exception as e:
            # Fallback in case of an error
            base32_key = "ERROR_GENERATING_KEY"
            print(f"Error converting key to Base32: {e}")

        # Create the standard URI for the QR code
        otpauth_url = f'otpauth://totp/AlgoTrader:{request.user.username}?secret={base32_key}&issuer=AlgoTrader'
        img = qrcode.make(otpauth_url)
        
        # Convert the image to a base64 string to embed in the HTML
        buffered = BytesIO()
        img.save(buffered, format="PNG")
        img_str = base64.b64encode(buffered.getvalue()).decode('utf-8')
        
        # Add the image data and the key to the context for the template
        extra_context['qr_code_image'] = f'data:image/png;base64,{img_str}'
        extra_context['secret_key'] = base32_key

        # Pre-populate the form with the original hexadecimal key
        if request.method == 'GET':
            request.POST = request.POST.copy()
            request.POST['user'] = request.user.id
            request.POST['name'] = "Default"
            request.POST['key'] = device.key # Save the original hex key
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
