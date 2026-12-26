"""The module APIs on every business site's own host: `<name>.take.one/_tk/api/…`
(hub.urls_tenant; takeone_core.siteapi has the pattern).

- `GET /_tk/api/csrf` issues the double-submit token (siteapi.csrf);
- every unsafe method is checked by siteapi.csrf.check before its endpoint runs (the
  seconds since the token was issued are on `request.tk_csrf_age`), and refused while the
  website is offline, but for its owner's preview. A route whose every unsafe method marks
  itself `@cross_origin_exempt` carries an authority of its own (a signed token: the clients'
  one-press unsubscribe, which a mail program sends): it needs no CSRF token, stays open while
  the website is offline, and other origins may write to it;
- each module's public routers are mounted here, from its declaration; while the module is off
  their routes are 404, before anything else of the module runs;
- errors are {"error": {"code", "message"}} (siteapi.errors), as under /app/api/;
  Ninja's 422 is 400 `invalid`, and a module's refusal it didn't answer itself has the
  status and code of every door, but none of its words (takeone_core.doors);
- answers are `Cache-Control: no-store` unless the endpoint says otherwise.
"""

import functools
import logging

from django.http import HttpResponse, JsonResponse
from django.urls import URLPattern
from ninja import NinjaAPI
from ninja.errors import HttpError
from takeone_core.contracts.declaration import declarations
from takeone_core.contracts.modules import is_enabled
from takeone_core.contracts.platform import is_online
from takeone_core.doors import Answer, answer_refusals, json_not_allowed, logged_route
from takeone_core.siteapi import csrf
from takeone_core.siteapi.errors import (
    HTTP_CODES,
    INVALID,
    INVALID_MESSAGE,
    METHOD_NOT_ALLOWED,
    METHOD_NOT_ALLOWED_MESSAGE,
    NOT_FOUND,
    NOT_FOUND_MESSAGE,
    REFUSED,
    REFUSED_MESSAGE,
    SERVER_ERROR,
    SERVER_ERROR_MESSAGE,
    Offline,
    SiteApiError,
    error_response,
    not_found_view,
)
from takeone_core.siteapi.limits import limit
from takeone_core.tenancy.context import current_tenant

logger = logging.getLogger("takeone.siteapi")

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class SiteApi(NinjaAPI):
    def create_response(self, request, data, *, status=None, temporal_response=None):
        response = super().create_response(
            request, data, status=status, temporal_response=temporal_response
        )
        if not response.has_header("Cache-Control"):
            response["Cache-Control"] = "no-store"
        return response

    def _get_urls(self):
        urls = super()._get_urls()
        exempt = self._exempt_routes()
        for pattern in urls:
            if isinstance(pattern, URLPattern):
                view = json_not_allowed(pattern.callback, _respond)
                marked = exempt.get(str(pattern.pattern))
                pattern.callback = _exempt(view, marked) if marked else _checked(view)
        return urls

    def _exempt_routes(self) -> dict:
        """Route -> the function that marked it: the routes whose every unsafe operation is
        marked `@cross_origin_exempt`. An unmarked POST beside a marked one keeps the route
        checked."""
        found = {}
        for bound in self._get_bound_routers():
            # urls_paths makes one pattern for each operation, in this order.
            views = [view for view in bound.path_operations.values() for _ in view.operations]
            for pattern, view in zip(bound.urls_paths(bound.prefix), views, strict=True):
                unsafe = [op for op in view.operations if set(op.methods) - set(SAFE_METHODS)]
                if unsafe and all(
                    getattr(op.view_func, "cross_origin_exempt", False) is True for op in unsafe
                ):
                    found[str(pattern.pattern)] = unsafe[0].view_func
        return found


def _exempt(view, marked):
    """A route that carries an authority of its own: no CSRF check, open while the website is
    offline, and marked for SameOriginWritesMiddleware, under the name of the function that
    marked itself (platform/tests/test_cross_origin_exempt.py names each)."""

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        return view(request, *args, **kwargs)

    wrapped.__module__ = marked.__module__
    wrapped.__name__ = marked.__name__
    wrapped.__qualname__ = marked.__qualname__
    wrapped.cross_origin_exempt = True
    return wrapped


def _checked(view):
    """Every route: on unsafe methods the CSRF check first, and whether the website is online."""

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.method not in SAFE_METHODS:
            try:
                request.tk_csrf_age = csrf.check(request)
                if not is_online(current_tenant()) and not csrf.previews(request):
                    raise Offline()
            except SiteApiError as exc:
                return exc.response()
        return view(request, *args, **kwargs)

    return wrapped


def _respond(answer: Answer) -> JsonResponse:
    """A refusal every door knows (takeone_core.doors), in the site API's format."""
    return error_response(answer.code, answer.message, answer.status)


site_api = SiteApi(
    title="take.one site API",
    urls_namespace="siteapi",
    docs_url=None,
    openapi_url=None,
    # No `csrf=False`: Ninja 1.x has no such argument; with no auth it checks no CSRF,
    # and _checked runs the site's own check (siteapi.csrf) instead.
)


@site_api.get("/csrf")
@limit("csrf", per_ip=(60, 60), per_site=(6000, 60))
def csrf_token(request, response: HttpResponse):
    """A new CSRF token (and its cookie)."""
    return csrf.issue(request, response)


def _while_on(module: str):
    """The module's routes are there while it is on, for its owner's preview too; but for an
    endpoint marked `@open_while_off` (takeone_core.siteapi.marks): what must always work."""

    def decorator(run):
        operation = getattr(run, "__self__", None)  # Ninja decorates the operation's run
        if getattr(getattr(operation, "view_func", None), "open_while_off", False) is True:
            return run

        @functools.wraps(run)
        def wrapped(request, *args, **kwargs):
            if not is_enabled(module):
                return not_found_view(request)
            return run(request, *args, **kwargs)

        return wrapped

    return decorator


# Each module's public routers, from its declaration.
for _decl in declarations():
    for _router in _decl.doors.site() if _decl.doors.site is not None else ():
        _router.add_decorator(_while_on(_decl.module), mode="view")
        site_api.add_router("", _router)


@site_api.exception_handler(SiteApiError)
def _site_api_error(request, exc: SiteApiError):
    return exc.response()


answer_refusals(site_api, _respond, visitors=logger)


@site_api.exception_handler(HttpError)
def _http_error(request, exc: HttpError):
    """Ninja's own (400: a body that isn't JSON) or an endpoint's. A 4xx keeps its
    status, with HTTP_CODES' code (else "refused"); modules should rather raise a
    SiteApiError subclass with their own code and message."""
    status = exc.status_code
    if status == 400:
        return error_response(INVALID, INVALID_MESSAGE, 400)
    if status == 404:
        return error_response(NOT_FOUND, NOT_FOUND_MESSAGE, 404)
    if status == 405:
        return error_response(METHOD_NOT_ALLOWED, METHOD_NOT_ALLOWED_MESSAGE, 405)
    if 400 <= status < 500:
        return error_response(HTTP_CODES.get(status, REFUSED), REFUSED_MESSAGE, status)
    logger.error("siteapi.http_error status=%s route=%s", exc.status_code, logged_route(request))
    return error_response(SERVER_ERROR, SERVER_ERROR_MESSAGE, 500)


@site_api.exception_handler(Exception)
def _server_error(request, exc):
    logger.error("siteapi.server_error route=%s", logged_route(request), exc_info=exc)
    return error_response(SERVER_ERROR, SERVER_ERROR_MESSAGE, 500)
