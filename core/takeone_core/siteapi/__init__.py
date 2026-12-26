"""The module APIs on each business site's own host (`/_tk/api/…`, takeone_server.site_api).

Visitors' browsers call them, so every endpoint is untrusted input: pydantic validation,
rate limits per IP and per site counted in the database (limits, D14), the
double-submit CSRF token on every unsafe method (csrf; previews without cookies, D16),
and the same error shape as the app's API (errors). Cross-origin writes are refused
before any of this (takeone_core.security.fetch_metadata, D15).

A module's endpoint refuses by raising a SiteApiError subclass (errors) with its own
code, status and visitor-facing message. Ninja's HttpError also works (its status is
kept, with a generic code), but says less: prefer a SiteApiError subclass.
"""
