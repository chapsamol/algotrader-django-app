# =============================================================================
# algotrader/urls.py (Updated)
# =============================================================================
from django.contrib import admin
from django.urls import path, include
from django.contrib.auth.models import User, Group

# Import our new custom admin site
from trading.admin import CustomOTPAdminSite
from trading.models import Account, AlgoTrade, LicenseKey, Trade, SimulationTrade
from django_otp.plugins.otp_totp.models import TOTPDevice
# Instantiate our custom admin site
admin_site = CustomOTPAdminSite(name='CustomOTPAdmin')

# Register all necessary models with our custom admin site
admin_site.register(User)
admin_site.register(Group)
admin_site.register(Account)
admin_site.register(AlgoTrade)
admin_site.register(LicenseKey)
admin_site.register(Trade)
admin_site.register(SimulationTrade)
admin_site.register(TOTPDevice)

urlpatterns = [
    # The 'admin/' path now uses our new, smarter admin site which handles 2FA setup correctly
    path('admin/', admin_site.urls),
    
    # Include all the URLs from your main 'trading' app
    path('', include('trading.urls')),
]


# if settings.DEBUG:
#     urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)