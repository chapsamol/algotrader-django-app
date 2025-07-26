from django.contrib import admin
from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade
import uuid
from django_otp.admin import OTPAdminSite
from django.contrib.auth.models import User

class CustomOTPAdminSite(OTPAdminSite):
    """
    A custom OTP admin site that allows a superuser to log in without an OTP
    token if and only if they have not yet registered a 2FA device. This is
    the necessary "escape hatch" for the initial setup.
    """
    def has_permission(self, request):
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
