"""The door of the panel at /admin to the website's content, under /_tk/admin/api/<name>/: the
routes of every module's content, built by core (takeone_core.content.router), as the app's door
and the programs' (takeone_server.key_api) have them. Nothing else is here: no settings, no chat,
nothing of the account.

Who comes needs the session's cookie and the key of the panel's page (sessions.of_the_page), and
acts with what they may do on this website now. Everything else is one answer: 401."""

import functools
import logging

from django.http import HttpRequest, JsonResponse
from django.urls import URLPattern
from ninja import NinjaAPI
from ninja.errors import HttpError
from takeone_core.capabilities import Actor, person
from takeone_core.content import router as module_content
from takeone_core.doors import Answer, answer_refusals, json_not_allowed
from takeone_core.siteapi.errors import (
    HTTP_CODES,
    INVALID,
    INVALID_MESSAGE,
    REFUSED,
    REFUSED_MESSAGE,
    SERVER_ERROR,
    SERVER_ERROR_MESSAGE,
    error_response,
    not_found_view,
)
from takeone_core.tenancy.context import current_tenant

from . import sessions

logger = logging.getLogger("takeone.admin")

NOT_SIGNED_IN = "not_signed_in"
NOT_SIGNED_IN_MESSAGE = "You're signed out. Sign in again."


def _door(view):
    @functools.wraps(view)
    def checked(request: HttpRequest, *args, **kwargs):
        website = current_tenant()
        session = sessions.of_the_page(request)
        actor = person(session.user_id, website) if session is not None else None
        if actor is None or not actor.capabilities or kwargs.get("name") != website.slug:
            return error_response(NOT_SIGNED_IN, NOT_SIGNED_IN_MESSAGE, 401)
        request.admin_actor = actor
        return view(request, *args, **kwargs)

    return checked


class AdminApi(NinjaAPI):
    def create_response(self, request, data, *, status=None, temporal_response=None):
        response = super().create_response(
            request, data, status=status, temporal_response=temporal_response
        )
        response["Cache-Control"] = "no-store"
        return response

    def _get_urls(self):
        urls = super()._get_urls()
        for pattern in urls:
            if not isinstance(pattern, URLPattern):
                continue
            if pattern.name == "api-root":  # Ninja's index of the API: nothing to see
                pattern.callback = not_found_view
            else:
                pattern.callback = _door(json_not_allowed(pattern.callback, _respond))
        return urls


def _respond(answer: Answer) -> JsonResponse:
    return error_response(answer.code, answer.message, answer.status, answer.fields)


def _actor(request: HttpRequest) -> Actor:
    return request.admin_actor


admin_api = AdminApi(title="Admin", urls_namespace="admin", docs_url=None, openapi_url=None)
admin_api.add_router("", module_content.build("/{name}", _actor))
answer_refusals(admin_api, _respond)


@admin_api.exception_handler(HttpError)
def _http_error(request, exc: HttpError):
    """Ninja's own (400: a body that isn't JSON)."""
    status = exc.status_code
    if status == 400:
        return error_response(INVALID, INVALID_MESSAGE, 400)
    if 400 < status < 500:
        return error_response(HTTP_CODES.get(status, REFUSED), REFUSED_MESSAGE, status)
    logger.error("admin.http_error status=%s path=%s", status, request.path)
    return error_response(SERVER_ERROR, SERVER_ERROR_MESSAGE, 500)


@admin_api.exception_handler(Exception)
def _server_error(request, exc):
    logger.error("admin.server_error path=%s", request.path, exc_info=exc)
    return error_response(SERVER_ERROR, SERVER_ERROR_MESSAGE, 500)
