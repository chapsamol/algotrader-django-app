from django.contrib import admin
from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade
import uuid
from django_otp.admin import OTPAdminSite
from django.contrib.auth.models import User
import qrcode
import base64
from io import BytesIO
from django_otp.plugins.otp_totp.models import TOTPDevice

class TOTPDeviceAdmin(admin.ModelAdmin):
    """
    A custom ModelAdmin for TOTP devices that generates and displays the
    QR code directly on the 'add' page for a seamless setup experience.
    """
    # This tells Django to use our custom template for the 'add' page
    add_template_name = 'admin/otp_totp/totpdevice/add_form.html'

    def add_view(self, request, form_url='', extra_context=None):
        """
        This method is called when the 'add' page is requested. We override it
        to inject the QR code data into the page's context.
        """
        extra_context = extra_context or {}
        
        # Generate a new, secure secret key for the QR code
        key = TOTPDevice().key
        
        # Create the QR code image using the standard OTP format
        img = qrcode.make(f'otpauth://totp/AlgoTrader:{request.user.username}?secret={key}&issuer=AlgoTrader')
        
        # Convert the image to a base64 string so it can be embedded directly in the HTML
        buffered = BytesIO()
        img.save(buffered, format="PNG")
        img_str = base64.b64encode(buffered.getvalue()).decode('utf-8')
        
        # Add the image data and the raw key to the context for the template
        extra_context['qr_code_image'] = f'data:image/png;base64,{img_str}'
        extra_context['secret_key'] = key

        # Pre-populate the hidden 'key' field in the form with our new secret key
        # This ensures that when the user clicks "Save", the correct key is saved.
        if request.method == 'GET':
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
        # Allow superusers to access the admin to set up their first device.
        if request.user.is_superuser and not request.user.is_verified():
            # Check if the superuser has any OTP devices registered
            if not TOTPDevice.objects.filter(user=request.user).exists():
                return True # Allow access for initial setup
        
        # Fall back to the standard, strict permission check for all other cases
        return super().has_permission(request)

# We need to import the TOTPDevice model here for the check to work
from django_otp.plugins.otp_totp.models import TOTPDevice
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
