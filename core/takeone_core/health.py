import os

from django.conf import settings
from django.http import HttpResponse


class HealthzMiddleware:
    """Answer /healthz before anything else, on any Host.

    Must not call request.get_host(): that validates ALLOWED_HOSTS.

    While the file TAKEONE_DRAIN_FILE exists the answer is 503 "draining": a deploy
    creates it in a web container before stopping that container, so the proxy in
    front (deploy/haproxy/haproxy.cfg) stops sending it new requests first. Everything else
    is answered as usual meanwhile.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info == "/healthz":
            drain_file = getattr(settings, "TAKEONE_DRAIN_FILE", "")
            if drain_file and os.path.exists(drain_file):
                return HttpResponse(
                    "draining",
                    status=503,
                    content_type="text/plain",
                    headers={"Cache-Control": "no-store"},
                )
            return HttpResponse("ok", content_type="text/plain")
        return self.get_response(request)
