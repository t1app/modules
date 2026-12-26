"""The payments module's owner door under a door's `prefix` (the dashboard's
`/sites/{name}/payments`): the providers' status, connecting and disconnecting an
account. The payments themselves are in content.py. The door says who acts (`actor_of`);
its API maps the refusals (`service.Refused`, `CapabilityDenied`) to its error format.

It works while the module is off, so that an owner can still disconnect the account.
Customers can buy only while it is on and the account is ready.

A provider's `state` in the status answer: not_connected, needs_details, ready or
restricted (its account), and, where this server offers no Connect, not_set_up (no key) or
own_key (the server's own key): the dashboard shows no Connect or Disconnect for those."""

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse
from ninja import Router, Schema
from takeone_core.capabilities import Actor, CapabilityDenied, require

from .. import service
from ..capabilities import MANAGE, VIEW
from ..copy import YOURS


class ProviderOut(Schema):
    key: str
    title: str
    configured: bool
    own_key_mode: bool
    # not_connected, needs_details, ready, restricted, or what the card shows when the
    # server offers no Connect: not_set_up (no key), own_key (the server's own key)
    state: str
    display_name: str
    dashboard_url: str
    note: str


class StatusOut(Schema):
    can_manage: bool  # the person may connect and disconnect (payments.manage)
    providers: list[ProviderOut]


class ConnectOut(Schema):
    url: str


def _card(provider: dict) -> dict:
    """A provider as the dashboard's card shows it: where this server offers no Connect,
    the state says why."""
    if not provider["configured"]:
        state = "not_set_up"
    elif provider["own_key_mode"]:
        state = "own_key"
    else:
        state = provider["state"]
    return {**provider, "state": state, "note": YOURS}


def build_router(prefix: str, *, actor_of: Callable[[HttpRequest], Actor]) -> Router:
    router = Router(tags=["payments"])

    @router.get(f"{prefix}/status", response=StatusOut)
    def status(request, name: str):
        actor = actor_of(request)
        require(actor, VIEW)
        return {
            "can_manage": MANAGE in actor.capabilities,
            "providers": [_card(provider) for provider in service.overview()],
        }

    @router.post(f"{prefix}/{{provider}}/connect", response=ConnectOut)
    def connect(request, name: str, provider: str):
        actor = actor_of(request)
        require(actor, MANAGE)
        if actor.user_id is None:  # a key: the return needs a person signed in
            raise CapabilityDenied(MANAGE)
        return {"url": service.connect_url(provider, actor.user_id)}

    @router.post(f"{prefix}/{{provider}}/disconnect", response={204: None})
    def disconnect(request, name: str, provider: str):
        actor = actor_of(request)
        require(actor, MANAGE)
        if actor.user_id is None:  # a key: connecting and disconnecting are a person's
            raise CapabilityDenied(MANAGE)
        service.offered(provider)
        service.disconnect_account(provider)
        response = HttpResponse(status=204)  # no body, so no JSON content type
        response["Cache-Control"] = "no-store"
        return response

    return router
