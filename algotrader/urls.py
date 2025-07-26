
# =============================================================================
# algotrader/urls.py (Updated)
# =============================================================================
from django.contrib import admin
from django.urls import path, include

# This single line is all that's needed to enable the 2FA admin login.
# We do not need a custom admin site.
from django_otp.admin import OTPAdminSite
admin.site.__class__ = OTPAdminSite

urlpatterns = [
    # The 'admin/' path now correctly uses the default OTP-aware login
    path('admin/', admin.site.urls),
    
    # Include all the URLs from your main 'trading' app
    path('', include('trading.urls')),
]



# if settings.DEBUG:
#     urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)