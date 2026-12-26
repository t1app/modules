"""The marketing module's owner door under a door's `prefix` (the dashboard's
`/sites/{name}/marketing`): the apps' status and the account's lists, connecting, choosing a
list, reading the lists again, connecting by the owner's key (its body read here, never
echoed), syncing now and disconnecting (service.py, which checks every
right). The door says who acts (`actor_of`); its API maps the refusals to its error format. It
works while the module is off, so that an owner can still disconnect."""

import json
from collections.abc import Callable

from django.http import HttpRequest, HttpResponse
from ninja import Router, Schema

from .. import service

MAX_BODY = 4096  # a key's JSON; never echoed


class AppOut(Schema):
    key: str
    title: str
    state: str  # service.STATES
    account: str
    audience: str
    sends: str  # who sends the follow-ups, once a list is chosen
    synced_at: str
    counts: str
    failed: str


class ListOut(Schema):
    id: str
    name: str
    members: str
    chosen: str  # yes or no


class StatusOut(Schema):
    apps: list[AppOut]
    audiences: list[ListOut]


class ConnectOut(Schema):
    url: str


def build_router(prefix: str, *, actor_of: Callable[[HttpRequest], object]) -> Router:
    router = Router(tags=["marketing"])

    @router.get(f"{prefix}/status", response=StatusOut)
    def status(request, name: str):
        return service.overview(actor_of(request))

    @router.get(f"{prefix}/lists", response=StatusOut)
    def lists(request, name: str):
        return service.overview(actor_of(request))

    @router.post(f"{prefix}/{{provider}}/connect", response=ConnectOut)
    def connect(request, name: str, provider: str):
        return {"url": service.connect_url(actor_of(request), provider)}

    @router.post(f"{prefix}/{{provider}}/key", response=StatusOut)
    def connect_key(request, name: str, provider: str):
        actor = actor_of(request)
        service.require_person(actor)  # before the body is read
        if len(request.body) > MAX_BODY:
            raise service.Refused("too_large", "That is too long.")
        try:
            given = json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            given = None
        key = given.get("key") if isinstance(given, dict) else None
        return service.connect_with_key(actor, provider, key)

    @router.post(f"{prefix}/lists/{{audience}}/choose", response=StatusOut)
    def choose(request, name: str, audience: str):
        return service.choose_list(actor_of(request), audience)

    @router.post(f"{prefix}/lists/read", response=StatusOut)
    def read(request, name: str):
        return service.read_lists(actor_of(request))

    @router.post(f"{prefix}/sync", response=StatusOut)
    def sync(request, name: str):
        return service.sync_now(actor_of(request))

    @router.post(f"{prefix}/disconnect", response={204: None})
    def disconnect(request, name: str):
        service.disconnect(actor_of(request))
        response = HttpResponse(status=204)
        response["Cache-Control"] = "no-store"
        return response

    return router
