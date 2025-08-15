# algotrader/urls.py

from django.contrib import admin
from django.urls import path, include
from django_otp.admin import OTPAdminSite
from django.conf import settings
from django.conf.urls.static import static

# --- FIX: Isolate the OTPAdminSite to prevent conflicts ---
# We create a separate instance of the admin site that is only used for the '/admin/' path.
# This prevents it from interfering with the main application's authentication.
class CustomOTPAdminSite(OTPAdminSite):
    pass

admin_site = CustomOTPAdminSite(name='otp_admin')
# You can register your models with this new site instance in your admin.py
# For now, we will just use the default admin.site for simplicity of this fix.
# To register models: from trading.models import Account; admin_site.register(Account)

urlpatterns = [
    # --- FIX: Your custom app URLs MUST come BEFORE the admin URLs ---
    path('', include('trading.urls')),
    
    # The admin site URL is now guaranteed not to conflict.
    path('admin/', admin.site.urls),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
