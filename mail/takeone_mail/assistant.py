"""The mail module's tool for the chat's AI: one read-only tool that says which sender the
website's mail leaves through and where its own account stands. Connecting, checking and
disconnecting are a person's, in Settings, Mail: a key is never given to or by the AI, so it has
no tool for them and points the owner there (guide.md)."""

import json

from takeone_core.capabilities import CapabilityDenied
from takeone_core.contracts.tools import Answer, StrictIn, Tool, Turn, error, ok

from . import account

WORKING = "Looking at the website's mail…"


class NoInput(StrictIn):
    """The tool takes nothing."""


def _status(turn: Turn, data: NoInput) -> Answer:
    try:
        seen = account.overview(turn.actor)
    except CapabilityDenied as denied:
        return error(denied.message)
    # Never the key, not even its last four characters.
    cards = [
        {k: v for k, v in card.items() if k not in ("key_hint", "using")}
        for card in seen["providers"]
    ]
    return ok(json.dumps({"sending_through": seen["using"], "accounts": cards}, ensure_ascii=False))


def tools() -> list[Tool]:
    return [
        Tool(
            "mail_status",
            "Say which sender the website's emails leave through (take.one's, or the owner's own "
            "account at a mail service), and, for each service, its state (not_connected, "
            "pending, verified, failed, refused), the address it sends from and the DNS records "
            "the domain needs. Read-only: connecting an account takes its key, which only the "
            "owner types, in Settings, Mail. Free.",
            NoInput,
            run=_status,
            working=WORKING,
        ),
    ]
