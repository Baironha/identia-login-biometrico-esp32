from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from core.views import health

urlpatterns = [
    path("health/", health),
    path("api/", include("core.urls")),
]
# El admin de Django solo se expone si se habilita explícitamente (superficie de ataque mínima)
if settings.DEBUG or settings.ENABLE_DJANGO_ADMIN:
    urlpatterns.append(path("django-admin/", admin.site.urls))
