"""The marketing module's tool for the chat's AI: one read-only tool that says which marketing
app is connected, with which list, how the keeping in step goes and who sends the follow-ups.
Connecting, choosing the list and disconnecting are a person's, in Settings, Marketing: the
app's token is never given to or by the AI, so it has no tool for them and points the owner
there (guide.md). Who sends the follow-ups is the clients' tool (`clients_follow_ups_from`).
The account's and the list's names come from the app: framed as data."""

import json

from takeone_core.capabilities import CapabilityDenied
from takeone_core.contracts.tools import Answer, StrictIn, Tool, Turn, error, ok
from takeone_core.prompt_data import framed

from . import service

WORKING = "Looking at your marketing app…"
FROM_THE_APP = ("account", "audience")  # names the owner wrote there


class NoInput(StrictIn):
    """The tool takes nothing."""


def _status(turn: Turn, data: NoInput) -> Answer:
    try:
        seen = service.overview(turn.actor)
    except CapabilityDenied as denied:
        return error(denied.message)
    cards = []
    names = []
    for card in seen["apps"]:
        cards.append({k: v for k, v in card.items() if k not in FROM_THE_APP})
        names += [(f"{card['key']}_{k}", card[k]) for k in FROM_THE_APP if card[k]]
    lists = [
        {"name_given": bool(x["name"]), "people": x["members"], "chosen": x["chosen"]}
        for x in seen["audiences"]
    ]
    answer = json.dumps({"apps": cards, "lists": lists}, ensure_ascii=False)
    if names:
        answer += "\n\n" + framed("The names the owner gave them in the app.", names)
    return ok(answer)


def tools() -> list[Tool]:
    return [
        Tool(
            "marketing_status",
            "Say which marketing app is connected (Mailchimp), its state (not_set_up, "
            "not_connected, reading, choose_list, syncing, ready, refused), the list kept in "
            "step, when it was last kept in step and how many changes went each way, what "
            "failed, and who sends the follow-ups. Read-only: connecting, choosing the list and "
            "disconnecting are the owner's, in Settings, Marketing. Free.",
            NoInput,
            run=_status,
            working=WORKING,
        ),
    ]
