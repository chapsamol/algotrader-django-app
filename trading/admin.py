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
class TOTPDeviceAdmin(admin.ModelAdmin):
    """
    Custom ModelAdmin for TOTP devices that saves the key in base32 and
    displays QR code/setup key on the change page after saving.
    """
    add_template_name = 'admin/otp_totp/totpdevice/add_form.html'

    def save_model(self, request, obj, form, change):
        """
        Save the TOTP device with a base32-encoded key.
        """
        if not change:  # Only for new devices
            # Generate a random hexadecimal key and convert to base32
            hex_key = TOTPDevice().generate_key()  # Generates 20-byte hex key
            binary_key = binascii.unhexlify(hex_key)
            base32_key = base64lib.b32encode(binary_key).decode('utf-8').rstrip('=')
            obj.key = hex_key  # Save hex key for django_otp compatibility
            obj.base32_key = base32_key  # Store base32 for QR code/display
        obj.save()

    def change_view(self, request, object_id, form_url='', extra_context=None):
        extra_context = extra_context or {}
        obj = self.get_object(request, object_id)
        if obj and obj.user == request.user:
            try:
                # Use the base32 key for QR code
                base32_key = base64lib.b32encode(binascii.unhexlify(obj.key)).decode('utf-8').rstrip('=')
                qr_data = f'otpauth://totp/AlgoTrader:{request.user.username}?secret={base32_key}&issuer=AlgoTrader'
                img = qrcode.make(qr_data)
                buffered = BytesIO()
                img.save(buffered, format="PNG")
                img_str = base64.b64encode(buffered.getvalue()).decode('utf-8')
                extra_context['qr_code_image'] = f'data:image/png;base64,{img_str}'
                extra_context['secret_key'] = base32_key
            except binascii.Error:
                extra_context['error'] = "Invalid TOTP key format. Please delete this device and create a new one."
        return super().change_view(request, object_id, form_url, extra_context)

    def add_view(self, request, form_url='', extra_context=None):
        extra_context = extra_context or {}
        if request.method == 'POST':
            # Save the form and redirect to the change page
            response = super().add_view(request, form_url, extra_context)
            if isinstance(response, HttpResponseRedirect):
                # Get the saved object's ID
                obj = TOTPDevice.objects.filter(user=request.user).order_by('-id').first()
                if obj:
                    return HttpResponseRedirect(
                        reverse('admin:otp_totp_totpdevice_change', args=(obj.id,))
                    )
            return response
        else:
            request.POST = request.POST.copy()
            request.POST['user'] = request.user.id
            request.POST['name'] = "Default"
            request.POST['confirmed'] = True
            return super().add_view(request, form_url, extra_context)

class CustomOTPAdminSite(OTPAdminSite):
    """
    Custom OTP admin site that allows superusers to log in without OTP
    if no TOTP device is configured.
    """
    def has_permission(self, request):
        if request.user.is_authenticated and request.user.is_superuser:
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
