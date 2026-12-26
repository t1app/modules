"""The payments module's tool for the chat's AI (takeone_core.contracts.tools): one read-only
tool that says where the website stands with each payment provider (Stripe). Connecting
and disconnecting are the owner's, in Settings, Payments: the AI has no tool for them and
points the owner there (guide.md).

Declared in the module's declaration (`tools`), so whoever hosts the chat lists it
while payments are on (when they are switched off meanwhile, a call answers so)."""

import json

from takeone_core.capabilities import CapabilityDenied, require
from takeone_core.contracts.tools import Answer, StrictIn, Tool, Turn, error, ok

from . import service
from .capabilities import VIEW

WORKING = "Looking at payments…"
NOT_SET_UP = "not_set_up"  # the server has no keys for the provider


class NoInput(StrictIn):
    """The tool takes nothing."""


def _status(turn: Turn, data: NoInput) -> Answer:
    """`{"stripe": state}`: not_connected, needs_details, ready, restricted, disconnected,
    or not_set_up (this server has no Stripe keys). Own-key mode counts as ready."""
    try:
        require(turn.actor, VIEW)
    except CapabilityDenied as denied:
        return error(denied.message)
    states = {
        each["key"]: each["state"] if each["configured"] else NOT_SET_UP
        for each in service.overview()
    }
    return ok(json.dumps(states))


def tools() -> list[Tool]:
    return [
        Tool(
            "payments_status",
            "Say whether the website can take payments: its Stripe account's state "
            "(not_connected, needs_details, ready, restricted, disconnected, or not_set_up "
            "when this server has no Stripe keys). Read-only; connecting is the owner's, in "
            "Settings, Payments. Free.",
            NoInput,
            run=_status,
            working=WORKING,
        ),
    ]
