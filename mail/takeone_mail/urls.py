"""The providers' webhooks (views.py), at the root of the platform's host (hub.urls_platform)
and of a self-host's one website (through the manifest)."""

from django.urls import path

from . import views

urlpatterns = [
    path("hooks/mail/<slug:provider>/", views.webhook),
]
