"""The app version a page was served with, so an open page can tell that take.one was
updated meanwhile (deploy/README.md, "A new version is ready").

settings.TAKEONE_VERSION comes from the environment (the image tag, set by
deploy/release.sh through compose; "dev" on a developer's computer). Platform pages
carry it in `<meta name="tk-version">` (the context processor), and every answer under
/app/ on a platform host in the `X-TK-Version` header (the middleware; a business site
may have a page called "app", which gets none): the pages' polls compare the two
(control/static/control/version.js) and offer a reload, never forcing one.
"""

from django.conf import settings
from django.core.exceptions import DisallowedHost

from takeone_core.tenancy.resolve import normalize_host

HEADER = "X-TK-Version"
# The owner's pages and their polls (the workspace and its chat poll); not business sites.
PATH_PREFIX = "/app/"


def version() -> str:
    return getattr(settings, "TAKEONE_VERSION", "") or "dev"


def context(request) -> dict:
    """Template context processor: {{ tk_version }}."""
    return {"tk_version": version()}


def _on_platform(request) -> bool:
    """take.one itself: a TAKEONE_PLATFORM_HOSTS host in multi mode; single mode has
    one host, where /app/ is always the platform's (its URLs come before the pages')."""
    if getattr(settings, "TAKEONE_TENANCY", "multi") != "multi":
        return True
    try:
        host = normalize_host(request.get_host())
    except DisallowedHost:
        return False
    return host in {h.lower().strip(".") for h in settings.TAKEONE_PLATFORM_HOSTS}


class VersionHeaderMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path_info.startswith(PATH_PREFIX) and _on_platform(request):
            response[HEADER] = version()
        return response
