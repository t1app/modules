"""The mail module's owner door under a door's `prefix` (the dashboard's `/sites/{name}/mail`):
the status of the website's own account, and connecting, checking and disconnecting it
(account.py, which checks every right). The door says who acts (`actor_of`); its API maps the
refusals to its error format. The body of a connect is read here, as JSON, and never echoed:
it holds the key."""

import json
from collections.abc import Callable

from django.http import HttpRequest, HttpResponse
from ninja import Router

from .. import account

MAX_BODY = 4096


def _body(request: HttpRequest) -> dict:
    if len(request.body) > MAX_BODY:
        raise account.Refused("too_large", "That is too long.")
    try:
        found = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        found = None
    if not isinstance(found, dict):
        raise account.Refused("invalid", account.BAD_KEY)
    return found


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    return response


def build_router(prefix: str, *, actor_of: Callable[[HttpRequest], object]) -> Router:
    router = Router(tags=["mail"])

    @router.get(f"{prefix}/status")
    def status(request, name: str):
        return account.overview(actor_of(request))

    @router.post(f"{prefix}/{{provider}}/connect")
    def connect(request, name: str, provider: str):
        actor = actor_of(request)
        account.require_person(actor)  # before the body is read
        given = _body(request)
        return account.connect(actor, provider, given.get("key"), given.get("from_email"))

    @router.post(f"{prefix}/check")
    def check(request, name: str):
        return account.check(actor_of(request))

    @router.post(f"{prefix}/disconnect", response={204: None})
    def disconnect(request, name: str):
        account.disconnect(actor_of(request))
        return _no_store(HttpResponse(status=204))

    return router
