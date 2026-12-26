"""The site API's CSRF check: a double-submit token (D15, D16).

`GET /_tk/api/csrf` (issue) answers a signed token and sets it as a host-only,
SameSite=Strict cookie. An unsafe request must carry the same token as `X-TK-CSRF`:
another site's JavaScript can neither read the cookie nor the token. The token is signed
for this business's schema, so a token of another site is refused, and it is refused
after MAX_AGE.

Previews (D16): once take.one is on the Public Suffix List, the preview iframe on
take.one is cross-site to the business's host and gets no cookies. With no cookie, a
request is accepted when `X-TK-Preview` is a valid preview token of this business (the
kit sends it in previews) and `X-TK-CSRF` is a valid token as above.
"""

import secrets
import time

from django.conf import settings
from django.core import signing
from django.utils.crypto import constant_time_compare

from takeone_core.tenancy.context import current_tenant
from takeone_core.themes.preview import opens_preview

from .errors import CsrfFailed

# D15: `__Host-` (only this host can set it; a cookie planted on .take.one is ignored)
# whenever cookies are Secure outside DEBUG, like the platform's cookies (hub.settings).
COOKIE = "__Host-tk_csrf" if settings.TAKEONE_HOST_COOKIES else "tk_csrf"
HEADER = "X-TK-CSRF"
PREVIEW_HEADER = "X-TK-Preview"
SALT = "tk-site-csrf"
MAX_AGE = 2 * 60 * 60  # seconds


def _schema() -> str:
    return current_tenant().schema_name


def issue(request, response) -> dict:
    """A new token for this business: set as the cookie on `response`, and returned as
    {"token", "issued"} (issued: Unix seconds) for the answer's body."""
    issued = int(time.time())
    token = signing.dumps({"s": _schema(), "n": secrets.token_urlsafe(16), "t": issued}, salt=SALT)
    response.set_cookie(
        COOKIE,
        token,
        max_age=MAX_AGE,
        path="/",
        domain=None,
        httponly=True,  # the kit reads the token from the answer, never the cookie
        samesite="Strict",
        secure=settings.SESSION_COOKIE_SECURE or request.is_secure(),
    )
    return {"token": token, "issued": issued}


def previews(request) -> bool:
    """Whether the request comes from the owner's preview of this business."""
    return opens_preview(request.headers.get(PREVIEW_HEADER, ""))


def check(request) -> int:
    """The seconds since the request's token was issued. Raises CsrfFailed unless the
    `X-TK-CSRF` token equals the cookie (or, with no cookie, `X-TK-Preview` is a valid
    preview token of this business), is signed for this business and is younger than
    MAX_AGE."""
    token = request.headers.get(HEADER, "")
    if not token:
        raise CsrfFailed()
    cookie = request.COOKIES.get(COOKIE)
    if cookie:
        if not constant_time_compare(token, cookie):
            raise CsrfFailed()
    elif not previews(request):
        raise CsrfFailed()
    try:
        data = signing.loads(token, salt=SALT, max_age=MAX_AGE)
        schema, issued = data["s"], data["t"]
    except (signing.BadSignature, KeyError, TypeError):
        raise CsrfFailed() from None
    age = int(time.time()) - issued if isinstance(issued, int) else -1
    if schema != _schema() or not 0 <= age < MAX_AGE:
        raise CsrfFailed()
    return age
