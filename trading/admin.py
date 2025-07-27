from django.contrib import admin
from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade
import uuid
from django.contrib import admin
from django.contrib.auth import authenticate, login as auth_login
from django.shortcuts import redirect
from django_otp.admin import OTPAdminSite
from django_otp.plugins.otp_totp.models import TOTPDevice
from django_otp.plugins.otp_totp.admin import TOTPDeviceAdmin
from django.contrib.auth import get_user_model

User = get_user_model()

class OTPAdmin(OTPAdminSite):
    site_header = "My Project Admin (2FA Enabled)"

    def login(self, request, extra_context=None):
        # On POST with username/password, auto-login to check staff & 2FA status
        if request.method == "POST" and "username" in request.POST:
            user = authenticate(request,
                                username=request.POST["username"],
                                password=request.POST["password"])
            if user and user.is_active and user.is_staff:
                auth_login(request, user)
                # If no confirmed TOTP, send to setup
                if not TOTPDevice.objects.filter(user=user, confirmed=True).exists():
                    return redirect("admin_setup_2fa")
        # Fallback to default (password → OTP form → admin)
        return super().login(request, extra_context)

admin_site = OTPAdmin(name="OTPAdmin")
# Register built‑ins:
admin_site.register(User)
admin_site.register(TOTPDevice, TOTPDeviceAdmin)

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