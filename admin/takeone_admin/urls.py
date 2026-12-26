"""On a website's host, before its pages (hub.urls_tenant)."""

from django.urls import path, re_path
from takeone_core.siteapi.errors import not_found_view

from . import views
from .api import admin_api

urlpatterns = [
    re_path(r"^admin(?:/(?P<path>.*))?\Z", views.panel, name="tk-panel"),
    re_path(r"^_tk/admin/enter\Z", views.enter, name="tk-panel-enter"),
    path("_tk/admin/api/", admin_api.urls),
    re_path(r"^_tk/admin/api/", not_found_view),
]
