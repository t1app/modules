"""The payments views outside the dashboard API (views.py), at the platform host's root
(hub.urls_platform, through the manifest's `platform_urls`): the provider's return and
its webhook. A self-host's one website's host mounts only the webhook (webhook_urls.py)."""

from django.urls import path

from . import views, webhook_urls

urlpatterns = [
    path("app/payments/<slug:provider>/return", views.connect_return),
    *webhook_urls.urlpatterns,
]
