"""The provider's webhook alone, at the host's root: what a self-host's one website's
host mounts (hub.urls_tenant, through the manifest's `website_urls`). It has
no sign-in and no app, so the provider's return (urls.py) isn't there."""

from django.urls import path

from . import views

urlpatterns = [
    path("payments/<slug:provider>/webhook", views.webhook),
]
