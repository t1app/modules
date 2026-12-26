"""Brevo (brevo.com), its contacts on the API v3: app.py. The mail module sends through
Brevo too (takeone_mail.providers.brevo); this folder keeps the client book in step with
Brevo's contacts, and imports nothing of that one."""

from .app import Brevo

APP = Brevo()
