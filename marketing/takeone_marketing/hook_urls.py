"""The apps' webhooks (views.py), at the root of a self-host's one website (the manifest's
`website_urls`), and of the platform's host (urls.py)."""

from django.urls import path

from . import views

urlpatterns = [
    path("hooks/marketing/<slug:provider>/", views.webhook),
]
