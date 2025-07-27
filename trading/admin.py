from django.contrib import admin
from django_otp.admin import OTPAdminSite
from django_otp.plugins.otp_totp.models import TOTPDevice
from django.shortcuts import redirect
from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade
import uuid
import logging

logger = logging.getLogger(__name__)

class OTPAdmin(OTPAdminSite):
    login_template = 'registration/admin_login.html'
    otp_template = 'registration/otp_verify.html'

    def has_permission(self, request):
        if request.user.is_authenticated and (request.user.is_superuser or request.user.is_staff):
            device = TOTPDevice.objects.filter(user=request.user, confirmed=True).first()
            return device is not None and request.user.is_otp_verified()
        return False

    def login(self, request, extra_context=None):
        if request.user.is_authenticated and not (request.user.is_superuser or request.user.is_staff):
            logger.info(f"Non-staff user {request.user.username} attempted to access admin, redirecting to home")
            return redirect('home')
        return super().login(request, extra_context)

# Initialize custom admin site
admin_site = OTPAdmin(name='otp-admin')

# Delay import of custom_otp_login to avoid circular import
from .views import custom_otp_login
admin_site.login = custom_otp_login

# Define model admin classes
class AccountAdmin(admin.ModelAdmin):
    list_display = ('user', 'account_name', 'is_master', 'subscription_expiry', 'access_token')
    list_filter = ('is_master',)
    search_fields = ('user__username', 'account_name')

class TradeAdmin(admin.ModelAdmin):
    list_display = ('account', 'symbol', 'trade_type', 'status', 'entry_price', 'exit_price', 'timestamp')
    list_filter = ('status', 'trade_type')
    search_fields = ('symbol', 'account__account_name')

class LicenseKeyAdmin(admin.ModelAdmin):
    list_display = ('key', 'duration_days', 'is_used', 'used_by', 'created_at')
    list_filter = ('is_used', 'duration_days')
    search_fields = ('key', 'used_by__username')

    def save_model(self, request, obj, form, change):
        if not obj.key:
            obj.key = uuid.uuid4().hex
        super().save_model(request, obj, form, change)

class SimulationTradeAdmin(admin.ModelAdmin):
    list_display = ('user', 'symbol', 'status', 'entry_price', 'exit_price', 'pnl', 'exit_reason', 'entry_time')
    list_filter = ('status', 'exit_reason')
    search_fields = ('symbol', 'user__username')

class AlgoTradeAdmin(admin.ModelAdmin):
    list_display = ('symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time', 'exit_time')
    list_filter = ('status', 'transaction_type')
    search_fields = ('symbol',)

# Register models with custom admin site
admin_site.register(Account, AccountAdmin)
admin_site.register(Trade, TradeAdmin)
admin_site.register(LicenseKey, LicenseKeyAdmin)
admin_site.register(SimulationTrade, SimulationTradeAdmin)
admin_site.register(AlgoTrade, AlgoTradeAdmin)