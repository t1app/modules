"""The marketing views outside the dashboard API (views.py), at the platform host's root
(the manifest's `platform_urls`): the apps' return and their webhooks. A self-host's one
website's host mounts only the webhooks (hook_urls.py)."""

from django.urls import path

from . import hook_urls, views

urlpatterns = [
    path("app/marketing/<slug:provider>/return", views.connect_return),
    *hook_urls.urlpatterns,
]
