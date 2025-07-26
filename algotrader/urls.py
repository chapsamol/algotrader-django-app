# =============================================================================
# algotrader/urls.py (Updated)
# =============================================================================
from django.contrib import admin
from django.urls import path, include
from django.contrib.auth.models import User, Group

from trading.admin import TOTPDeviceAdmin
from trading.models import Account, AlgoTrade, LicenseKey, Trade, SimulationTrade
from django_otp.plugins.otp_totp.models import TOTPDevice
from django_otp.admin import OTPAdminSite

# Use the default OTPAdminSite for its robust login handling
admin.site.__class__ = OTPAdminSite

# Unregister the default TOTPDevice admin and register our custom one
admin.site.unregister(TOTPDevice)
admin.site.register(TOTPDevice, TOTPDeviceAdmin)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('trading.urls')),
]

# Register all necessary models with our custom admin site
admin_site.register(User)
admin_site.register(Group)
admin_site.register(Account)
admin_site.register(AlgoTrade)
admin_site.register(LicenseKey)
admin_site.register(Trade)
admin_site.register(SimulationTrade)
# Tell the admin site to use our new custom class for managing TOTP Devices




