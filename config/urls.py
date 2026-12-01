from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path

from warehouse.views import health


def root(request):
    return JsonResponse({"service": "warehouse-api", "health": "/health/", "api": "/api/"})


urlpatterns = [
    path("", root),
    path("health/", health, name="health"),
    path("admin/", admin.site.urls),
    path("api/", include("accounts.urls")),
    path("api/", include("warehouse.urls")),
]
