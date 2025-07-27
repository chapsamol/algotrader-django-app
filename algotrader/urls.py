# urls.py

from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth.models import User

from django_otp.admin import OTPAdminSite
from django_otp.plugins.otp_totp.models import TOTPDevice
from django_otp.plugins.otp_totp.admin import TOTPDeviceAdmin
from django.urls import path, include
from trading.admin import admin_site
from trading.views import setup_2fa

urlpatterns = [
    # Admin login → setup → protected admin
    path("admin/login/", admin_site.login, name="admin_login"),
    path("admin/setup-2fa/", setup_2fa, name="admin_setup_2fa"),
    path("admin/", admin_site.urls),

    # Your app’s regular URLs
    path("", include("trading.urls", namespace="trading")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
