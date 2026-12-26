"""Clickjacking: no page may be framed unless its own policy says by whom.

Django's XFrameOptionsMiddleware (X-Frame-Options: DENY) on every response, except
those that already carry a Content-Security-Policy with frame-ancestors: that header
decides framing there (theme pages and previews on business hosts may be framed by
the platform's editor).
"""

from django.middleware.clickjacking import XFrameOptionsMiddleware


class FrameOptionsMiddleware(XFrameOptionsMiddleware):
    def process_response(self, request, response):
        if "frame-ancestors" in response.get("Content-Security-Policy", ""):
            return response
        return super().process_response(request, response)
