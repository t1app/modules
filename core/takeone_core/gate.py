"""Pre-launch site gate: the whole site is a plain 404 except to browsers that know a key.

On while settings.TAKEONE_GATE_KEY is non-empty (off by default: requests pass
untouched). Then every host (platform and business subdomains) needs the gate cookie;
without it the answer is Django's own 404 page, so nothing hints at a gate.
`?key=<TAKEONE_GATE_KEY>` on any URL sets the cookie and redirects to the same URL
without the `key` parameter. A shot pass (`?tk_gate_pass=`, `make_pass(host)`: signed,
for one host, valid PASS_MAX_AGE seconds) sets a cookie of its own instead
(HOST_COOKIE_NAME, host-only): its value is signed for that one host and lives
HOST_COOKIE_MAX_AGE seconds, so a pass read from a log buys at most a few minutes of one
host, never the gate's cookie. The AI builder's screenshot browser opens one business's
preview with it, never the key, and can't open the other gated hosts. The gate's cookie
holds an HMAC of the key under SECRET_KEY: changing either one locks out every browser
again (a host cookie is signed under both as well). Under the base
domain the key's cookie is set for `.<base>`, so one unlock covers the platform and every
business host (and the editor's preview frame, which is same-site, so a SameSite=Lax
cookie reaches it).

Exempt: /healthz (HealthzMiddleware answers it first; this middleware runs right after
it) and a business's built assets, /assets/<path>, as long as the answer is a 200
script, stylesheet, font or raster image (anything else there, an SVG included, is the
gate's 404): a page shown
cross-site (a sandboxed, opaque-origin frame) loads them without the SameSite=Lax
cookie. They are the published (or the previous deploy's) live output only
(themes.serve), the same files every visitor gets once the gate is off.
Static files (/static/) are gated, and an exempt /static/ prefix would also expose a
business page called "static".

Public on the platform hosts (settings.TAKEONE_PLATFORM_HOSTS, multi mode only): the
paths in settings.TAKEONE_GATE_PUBLIC_PATHS (whole-path regexes: the waitlist landing
page, the legal pages, the waitlist's email links) and the static files named in
settings.TAKEONE_GATE_PUBLIC_STATIC (their stylesheets; only a 200 text/css answer gets
out). Business hosts serve none of them without the cookie,
and in single mode (no platform host) nothing of them is public.

Public on every other host (a business's, a self-host's): only the paths in
settings.TAKEONE_GATE_SITE_PUBLIC_PATHS, what must work before launch too (the link that
stops a website's emails; a module's `gate_site_public`).

While the gate is on, every response says `X-Robots-Tag: noindex, nofollow` and is made
`private` (Cache-Control): an edge cache (Cloudflare) must never keep a page fetched
with the cookie and hand it to visitors without one.
"""

import hmac
import re
from functools import lru_cache

from django.conf import settings
from django.core import signing
from django.core.exceptions import DisallowedHost
from django.http import HttpResponseNotFound, HttpResponseRedirect
from django.utils.cache import patch_cache_control
from django.utils.crypto import salted_hmac
from django.utils.encoding import escape_uri_path
from django.utils.http import escape_leading_slashes
from django.views.defaults import ERROR_PAGE_TEMPLATE

from takeone_core.tenancy.resolve import normalize_host

COOKIE_NAME = "tk_gate"
PARAM = "key"
PASS_PARAM = "tk_gate_pass"
PASS_SALT = "takeone_core.gate.pass"
PASS_MAX_AGE = 120  # seconds: a screenshot opens its page at once
HOST_COOKIE_NAME = "tk_gate_host"  # what a pass buys: this host, for a few minutes
HOST_COOKIE_SALT = "takeone_core.gate.host"
HOST_COOKIE_MAX_AGE = 5 * 60  # a screenshot loads its page within a minute or two
MAX_AGE = 30 * 24 * 60 * 60
NOINDEX = "noindex, nofollow"
HEALTHZ = "/healthz"
# A build's asset (the whole path_info, fullmatch): plain parts, no "." or ".." alone.
BUILD_ASSET = re.compile(r"/assets(?:/(?!\.\.?(?:/|\Z))[A-Za-z0-9._@~+-]+)+")
# Raster images only: an SVG can run script when opened directly, so it stays gated.
ASSET_TYPES = (
    "text/javascript",
    "text/css",
    "font/",
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "image/avif",
    "image/x-icon",
    "image/vnd.microsoft.icon",
)
_NOT_FOUND = ERROR_PAGE_TEMPLATE % {
    "title": "Not Found",
    "details": "The requested resource was not found on this server.",
}


def cookie_value(key: str) -> str:
    return salted_hmac("takeone_core.gate", key, algorithm="sha256").hexdigest()


def _matches(supplied: str, expected: str) -> bool:
    return hmac.compare_digest(supplied.encode(), expected.encode())


def _not_found():
    """The same page Django serves for an unknown URL (DEBUG off), never stored."""
    response = HttpResponseNotFound(_NOT_FOUND)
    patch_cache_control(response, no_store=True)
    return _private(response)


def _private(response):
    """Never in a shared cache, and never indexed."""
    patch_cache_control(response, private=True)
    response["X-Robots-Tag"] = NOINDEX
    return response


def _cookie_domain(request) -> str | None:
    """`.<base>` for the base domain and its subdomains (multi mode); else host-only.
    Raises DisallowedHost for a host outside ALLOWED_HOSTS."""
    host = normalize_host(request.get_host())
    if settings.TAKEONE_TENANCY != "multi":
        return None
    base = settings.TAKEONE_BASE_DOMAIN.lower().strip(".")
    if base and (host == base or host.endswith("." + base)):
        return "." + base
    return None


def make_pass(host: str) -> str:
    """A shot pass for `host` (a business's own host), valid PASS_MAX_AGE seconds."""
    return signing.dumps({"h": normalize_host(host)}, salt=PASS_SALT)


def _pass_ok(request) -> bool:
    """Whether the request's `tk_gate_pass` is a live pass for the request's own host."""
    try:
        data = signing.loads(request.GET.get(PASS_PARAM, ""), salt=PASS_SALT, max_age=PASS_MAX_AGE)
        host = normalize_host(request.get_host())
    except (signing.BadSignature, DisallowedHost):
        return False
    return isinstance(data, dict) and bool(host) and data.get("h") == host


def _host_salt(key: str) -> str:
    return f"{HOST_COOKIE_SALT}|{cookie_value(key)}"  # a new key voids every host cookie


def _host_cookie_ok(request, key: str) -> bool:
    """Whether the request holds a live host cookie for its own host."""
    value = request.COOKIES.get(HOST_COOKIE_NAME)
    if not value:
        return False
    try:
        data = signing.loads(value, salt=_host_salt(key), max_age=HOST_COOKIE_MAX_AGE)
        host = normalize_host(request.get_host())
    except (signing.BadSignature, DisallowedHost):
        return False
    return isinstance(data, dict) and bool(host) and data.get("h") == host


def _open(request, key: str, *, param: str = PARAM, host_only: bool = False):
    """Set the gate's cookie for the base domain (or this host, outside it), or for a
    pass (`host_only`) a host cookie; redirect to the same URL without `param`."""
    try:
        domain = None if host_only else _cookie_domain(request)
        host = normalize_host(request.get_host())  # DisallowedHost outside ALLOWED_HOSTS
    except DisallowedHost:
        return _not_found()
    query = request.GET.copy()
    query.pop(param, None)
    # Not "//evil.example/" (a scheme-relative URL to another site): "/%2Fevil.example/".
    location = escape_leading_slashes(escape_uri_path(request.path))
    if query:
        location += "?" + query.urlencode()
    response = HttpResponseRedirect(location)
    if host_only:
        name = HOST_COOKIE_NAME
        value = signing.dumps({"h": host}, salt=_host_salt(key))
        max_age = HOST_COOKIE_MAX_AGE
    else:
        name, value, max_age = COOKIE_NAME, cookie_value(key), MAX_AGE
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        domain=domain,
        secure=request.is_secure(),
        httponly=True,
        samesite="Lax",
    )
    patch_cache_control(response, no_store=True)
    return _private(response)


def _on_platform_host(request) -> bool:
    if getattr(settings, "TAKEONE_TENANCY", "multi") != "multi":
        return False
    try:
        host = normalize_host(request.get_host())
    except DisallowedHost:
        return False
    return host in {h.lower().strip(".") for h in settings.TAKEONE_PLATFORM_HOSTS}


@lru_cache(maxsize=8)
def _public_paths(patterns: tuple[str, ...]) -> list[re.Pattern]:
    return [re.compile(p) for p in patterns]


def _public_static() -> set[str]:
    prefix = settings.STATIC_URL
    names = getattr(settings, "TAKEONE_GATE_PUBLIC_STATIC", ())
    return {prefix + name for name in names} if prefix.startswith("/") else set()


class SiteGateMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        key = settings.TAKEONE_GATE_KEY
        if not key:
            return self.get_response(request)
        if request.path_info == HEALTHZ:
            return _private(self.get_response(request))
        if BUILD_ASSET.fullmatch(request.path_info):
            return self._only(request, ASSET_TYPES)
        if _matches(request.GET.get(PARAM, ""), key):
            return _open(request, key)
        if PASS_PARAM in request.GET:
            if _pass_ok(request):
                return _open(request, key, param=PASS_PARAM, host_only=True)
            return _not_found()
        if not _matches(
            request.COOKIES.get(COOKIE_NAME, ""), cookie_value(key)
        ) and not _host_cookie_ok(request, key):
            return self._public_or_not_found(request)
        return _private(self.get_response(request))

    def _public_or_not_found(self, request):
        """A locked visitor: the platform's public pages, or the gate's 404."""
        path = request.path_info
        if not _on_platform_host(request):
            site_paths = tuple(getattr(settings, "TAKEONE_GATE_SITE_PUBLIC_PATHS", ()))
            if any(p.fullmatch(path) for p in _public_paths(site_paths)):
                return _private(self.get_response(request))
            return _not_found()
        if path in _public_static():
            return self._only(request, ("text/css",))
        patterns = tuple(getattr(settings, "TAKEONE_GATE_PUBLIC_PATHS", ()))
        if any(p.fullmatch(path) for p in _public_paths(patterns)):
            return _private(self.get_response(request))
        return _not_found()

    def _only(self, request, types: tuple[str, ...]):
        """An exempt path shows a 200 of one of `types` (a type, or a prefix ending in
        "/") or the gate's 404, never a "Coming soon" page or the site's own 404 (which
        would tell a business exists)."""
        response = self.get_response(request)
        content_type = response.get("Content-Type", "").split(";")[0].strip().lower()
        allowed = any(
            content_type.startswith(t) if t.endswith("/") else content_type == t for t in types
        )
        if response.status_code != 200 or not allowed:
            return _not_found()
        return _private(response)
