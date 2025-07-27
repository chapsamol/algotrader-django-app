from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from trading.views import custom_otp_login

admin.site.login = custom_otp_login  # Override admin login

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('trading.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)