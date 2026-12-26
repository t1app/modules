"""The key door: the owner's programs reach a website's modules at
`/api/v1/websites/<name>/…` with `Authorization: Bearer <key>` (D16). Mounted on the
platform host (hub.urls_platform) and, on a self-host, on the one website's host
(hub.urls_tenant).

- Every route runs in takeone_core.modules.keyauth.key_door (the per-IP limit, the
  website's schema, no cookies, `Cache-Control: no-store`) and authenticates with
  KeyAuth (the key, the per-key limit). No cookie, session or CSRF token plays a part.
- Each module adds its router here with `actor_of=key_actor`, and core the one for every
  module's content (takeone_core.content.router). Making and revoking keys
  is the dashboard's only (/app/api/sites/<name>/keys).
- Errors are the site API's: {"error": {"code", "message"}} (siteapi.errors), plus
  `invalid_key` (401, the same answer for every authentication failure) and
  `forbidden` (403, the key lacks the capability). A module's refusals are answered as
  at every door (takeone_core.doors): an id naming nothing 404, an upload
  too large 413, a clash 409, any other rule 400 `refused` with the rule's message.
"""

import logging

from django.http import JsonResponse
from django.urls import URLPattern
from ninja import NinjaAPI
from ninja.errors import AuthenticationError, HttpError
from takeone_core.content import router as module_content
from takeone_core.contracts.declaration import declarations
from takeone_core.doors import Answer, answer_refusals, json_not_allowed
from takeone_core.modules.keyauth import InvalidKey, KeyAuth, key_actor, key_door
from takeone_core.siteapi.errors import (
    HTTP_CODES,
    INVALID,
    INVALID_MESSAGE,
    NOT_FOUND,
    NOT_FOUND_MESSAGE,
    REFUSED,
    REFUSED_MESSAGE,
    SERVER_ERROR,
    SERVER_ERROR_MESSAGE,
    SiteApiError,
    error_response,
    not_found_view,
)

logger = logging.getLogger("takeone.keyapi")


class KeyApi(NinjaAPI):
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
                pattern.callback = key_door(json_not_allowed(pattern.callback, _respond))
        return urls


def _respond(answer: Answer) -> JsonResponse:
    """A refusal every door knows (takeone_core.doors), in the site API's format."""
    return error_response(answer.code, answer.message, answer.status, answer.fields)


key_api = KeyApi(
    title="take.one API",
    urls_namespace="keys",
    docs_url=None,
    openapi_url=None,
    auth=KeyAuth(),
)

key_api.add_router("", module_content.build("/websites/{name}", key_actor, signed_in=KeyAuth()))

# Each module's owner door, from its declaration (docs/modules/standard.md §4).
for _decl in declarations():
    if _decl.doors.owner is not None:
        key_api.add_router("", _decl.doors.owner(f"/websites/{{name}}/{_decl.module}", key_actor))


@key_api.exception_handler(SiteApiError)
def _site_api_error(request, exc: SiteApiError):
    return exc.response()


@key_api.exception_handler(AuthenticationError)
def _invalid_key(request, exc):
    return InvalidKey().response()


answer_refusals(key_api, _respond)


@key_api.exception_handler(HttpError)
def _http_error(request, exc: HttpError):
    """Ninja's own (400: a body that isn't JSON)."""
    status = exc.status_code
    if status == 400:
        return error_response(INVALID, INVALID_MESSAGE, 400)
    if status == 401:
        return InvalidKey().response()
    if status == 404:
        return error_response(NOT_FOUND, NOT_FOUND_MESSAGE, 404)
    if 400 <= status < 500:
        return error_response(HTTP_CODES.get(status, REFUSED), REFUSED_MESSAGE, status)
    logger.error("keyapi.http_error status=%s path=%s", status, request.path)
    return error_response(SERVER_ERROR, SERVER_ERROR_MESSAGE, 500)


@key_api.exception_handler(Exception)
def _server_error(request, exc):
    logger.error("keyapi.server_error path=%s", request.path, exc_info=exc)
    return error_response(SERVER_ERROR, SERVER_ERROR_MESSAGE, 500)
