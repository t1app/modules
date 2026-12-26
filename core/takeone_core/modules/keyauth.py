"""The key door's checks (D16): the owner's programs call `/api/v1/websites/<name>/…`
with `Authorization: Bearer tk_<prefix>_<secret>` (modules.keys). The door is the
hub's (takeone_server.key_api); this is what every one of its routes runs:

- `key_door` wraps each route: at most PER_IP requests a minute from one client IP
  (counted before any key is looked at, so guessing keys is held back too), `<name>`
  resolved to an active website, whose schema is the request's and is restored
  afterwards. Its answers are `Cache-Control: no-store` and never set a cookie.
- `KeyAuth` (Ninja's bearer auth) finds the key in that schema and counts it against
  PER_KEY; `request.api_key` is the key.
- `key_actor` is the key acting, with what its access gives in every module installed now
  and its maker still holds on the website.

Every authentication failure (no key, a malformed, unknown, wrong or revoked one,
another website's, a website that doesn't exist or isn't active, a key whose maker is
deactivated or no longer a member of the website) is one answer, byte
for byte: 401 `invalid_key`. The door reads no cookie and no session: only the
Authorization header."""

import functools
import re
import time

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest
from ninja.security import HttpBearer

from takeone_core.capabilities import Actor, key_holding
from takeone_core.siteapi.errors import NoClientIp, SiteApiError, SiteRateLimited
from takeone_core.siteapi.limits import client_ip, under_limit
from takeone_core.tenancy.context import tenant_context
from takeone_core.tenancy.models import Tenant

from . import keys
from .models import ApiKey

INVALID_KEY = "invalid_key"
INVALID_KEY_MESSAGE = "This API key isn't valid for this website."
# (hits, seconds)
PER_KEY = (300, 60)
# One client IP, over every website and key: two keys' worth.
PER_IP = (600, 60)
# A name no website can have (uppercase, a NUL byte…) is refused before the database.
POSSIBLE_NAME = re.compile(r"[a-z0-9-]{1,63}")


class InvalidKey(SiteApiError):
    """Any authentication failure: always this answer."""

    code = INVALID_KEY
    status = 401

    def __init__(self, message: str = INVALID_KEY_MESSAGE):
        super().__init__(message)

    def response(self):
        response = super().response()
        response["WWW-Authenticate"] = "Bearer"
        return response


def _seconds_left(window_s: int) -> float:
    return window_s - time.time() % window_s


def _over(key: str, limit: tuple[int, int]) -> SiteRateLimited | None:
    hits, window_s = limit
    if under_limit(key, hits, window_s):
        return None
    return SiteRateLimited(retry_after=_seconds_left(window_s))


def website(name) -> Tenant | None:
    """The active website called `name`; on a self-host, the one website if that is its
    name."""
    if not isinstance(name, str) or not POSSIBLE_NAME.fullmatch(name):
        return None
    if settings.TAKEONE_TENANCY == "single":
        tenant = Tenant.objects.first()
        if tenant is None or tenant.slug != name:
            return None
    else:
        tenant = Tenant.objects.filter(slug=name).exclude(schema_name="public").first()
    if tenant is None or tenant.status != Tenant.Status.ACTIVE:
        return None
    return tenant


def _cookie_free(response):
    """No cookie ever leaves the door, and no answer is stored."""
    response.cookies.clear()
    if response.has_header("Set-Cookie"):
        del response["Set-Cookie"]
    response["Cache-Control"] = "no-store"
    return response


def key_door(view):
    """Wrap one route of the key door (see the module's docstring)."""

    @functools.wraps(view)
    def door(request: HttpRequest, *args, **kwargs):
        try:
            ip = client_ip(request)
        except PermissionDenied:  # no client IP (the header is missing or no address)
            return _cookie_free(NoClientIp().response())
        if over := _over(f"api:key:ip:{ip}", PER_IP):
            return _cookie_free(over.response())
        tenant = website(kwargs.get("name"))
        if tenant is None:
            return _cookie_free(InvalidKey().response())
        request.key_website = tenant
        with tenant_context(tenant):
            response = view(request, *args, **kwargs)
        if response.streaming and not response.is_async:
            # A streamed body is read after this returns: read it in the website's
            # schema too (as the dashboard's ActiveWebsiteMiddleware does).
            response.streaming_content = _in_website(tenant, response.streaming_content)
        return _cookie_free(response)

    return door


def _in_website(tenant, content):
    with tenant_context(tenant):
        yield from content


class KeyAuth(HttpBearer):
    """The key of the Authorization header, in the website's schema (`key_door` entered
    it), counted against PER_KEY. None (Ninja answers 401) when it isn't a live key of
    this website or its maker holds nothing there any more."""

    def authenticate(self, request: HttpRequest, token: str) -> ApiKey | None:
        tenant = getattr(request, "key_website", None)
        if tenant is None:
            return None
        key = keys.authenticate(token)
        if key is None:
            return None
        actor = key_holding(key, tenant)
        if actor is None:
            return None
        if over := _over(f"api:key:{tenant.schema_name}:{key.id}", PER_KEY):
            raise over
        request.api_key = key
        request.key_actor = actor
        return key


def key_actor(request: HttpRequest) -> Actor:
    """The key of the request, with what it holds now (capabilities.key_holding)."""
    return request.key_actor
