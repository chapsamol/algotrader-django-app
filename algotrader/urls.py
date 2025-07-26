# =============================================================================
# algotrader/urls.py (Updated)
# =============================================================================
from django.contrib import admin
from django.urls import path, include
from django.contrib.auth.models import User, Group

from trading.admin import CustomOTPAdminSite, TOTPDeviceAdmin
from trading.models import Account, AlgoTrade, LicenseKey, Trade, SimulationTrade
from django_otp.plugins.otp_totp.models import TOTPDevice

admin_site = CustomOTPAdminSite(name='CustomOTPAdmin')

admin_site.register(User)
admin_site.register(Group)
admin_site.register(Account)
admin_site.register(AlgoTrade)
admin_site.register(LicenseKey)
admin_site.register(Trade)
admin_site.register(SimulationTrade)
admin_site.register(TOTPDevice, TOTPDeviceAdmin) # Use the custom admin for devices

urlpatterns = [
    path('admin/', admin_site.urls),
    path('', include('trading.urls')),
]


# if settings.DEBUG:
#     urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)