"""What every address of the visitors' API is behind, and how one is signed in. The module's own
addresses (site.py) and each sign-in method's (`methods/<name>/site.py`) are made with it.

- A method's addresses are 404 while the owner hasn't switched it on.
- Every answer is `Cache-Control: private, no-store`.
- Unsafe requests carry the website's CSRF token (takeone_server.site_api checks it before any of
  this runs).
- The visitor is read from the cookie on each request; a token that signs no one in (unknown,
  expired, the visitor removed) clears the cookie."""

import functools

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from takeone_core.siteapi.errors import (
    NOT_FOUND,
    NOT_FOUND_MESSAGE,
    SiteApiError,
    error_response,
)

from .. import methods, service
from ..errors import Refused
from ..methods.base import Proof
from ..models import Visitor

COOKIE_AGE = int(service.SESSION_LIFETIME.total_seconds())
PRIVATE = "private, no-store"


def cookie_name() -> str:
    """A `__Host-` cookie (only this very host can set it) whenever cookies are Secure
    outside DEBUG, like the site's CSRF cookie (takeone_core.siteapi.csrf)."""
    return "__Host-tk_visitor" if settings.TAKEONE_HOST_COOKIES else "tk_visitor"


def token_of(request: HttpRequest) -> str | None:
    """The token of the session that the request's cookie names."""
    return request.COOKIES.get(cookie_name())


def door(view):
    """The module's refusals and the site API's errors are answered here."""

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        kwargs["response"]["Cache-Control"] = PRIVATE
        try:
            answer = view(request, *args, **kwargs)
        except Http404:
            answer = error_response(NOT_FOUND, NOT_FOUND_MESSAGE, 404)
        except SiteApiError as error:
            answer = error.response()
        except Refused as refused:
            answer = error_response(refused.code, refused.message, refused.status)
        if isinstance(answer, HttpResponse):  # Ninja drops the temporal response then
            answer["Cache-Control"] = PRIVATE
            for name, morsel in kwargs["response"].cookies.items():
                answer.cookies.setdefault(name, morsel)
        return answer

    return wrapped


def method_door(name: str):
    """`door`, for an address of the sign-in method `name`."""

    def decorator(view):
        @door
        @functools.wraps(view)
        def wrapped(request, *args, **kwargs):
            if not methods.is_offered(name):
                raise Http404
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


def visitor_of(request: HttpRequest, response: HttpResponse) -> Visitor | None:
    """The visitor the cookie signs in, or None; a cookie that signs no one in is
    cleared on `response`."""
    token = token_of(request)
    visitor = service.visitor_for_token(token)
    if token is not None and visitor is None:
        clear(response)
    return visitor


def clear(response: HttpResponse) -> None:
    response.delete_cookie(cookie_name(), path="/", samesite="Lax")


def shown(visitor: Visitor | None) -> dict | None:
    if visitor is None:
        return None
    return {"email": visitor.email, "name": visitor.name, "language": visitor.language}


def language_of(request: HttpRequest, lang: str) -> str:
    """The language of who signs up with `request`: `lang`, the page's that the kit sent,
    else their browser's (service.sign_up_language)."""
    return service.sign_up_language(lang, request.headers.get("Accept-Language"))


def let_in(
    request: HttpRequest, response: HttpResponse, method: str, proof: Proof, lang: str = ""
) -> dict:
    """Sign in whom the method `method` has proved: the answer with the visitor, and the
    session's cookie on `response`. `lang`: the language of the page they signed in on, for a
    visitor who is new."""
    visitor, token = service.sign_in(method, proof, language=language_of(request, lang))
    return signed_in(request, response, visitor, token)


def signed_in(request: HttpRequest, response: HttpResponse, visitor: Visitor, token: str) -> dict:
    """The answer for a session that is there already; the one it replaces ends."""
    service.sign_out(token_of(request))
    response.set_cookie(
        cookie_name(),
        token,
        max_age=COOKIE_AGE,
        path="/",
        domain=None,
        httponly=True,
        samesite="Lax",
        secure=settings.SESSION_COOKIE_SECURE or request.is_secure(),
    )
    return {"visitor": shown(visitor)}
