"""A module's status panels (docs/modules/standard.md §3), such as the payments account at its
provider: cards in the module's section of the app's settings, as a schema (`Settings.panels`).
What an owner manages from day to day is a content type instead (contracts.content).

Every address is a path of the module's owner API, below the website (`/notes/sync` is
`/sites/<website>/notes/sync`): one `/`, no `..`, query or fragment. A `{field}` in an action's
path is a whole segment, filled from the card and URL-encoded by the app."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Field:
    """One value of a card. `status` is labelled by `choices`; `lines` is multi-line text;
    `link` is a URL (https only) shown as a link labelled `label`; `steps` is a list of
    {"block": "when" | "wait" | "only_if" | "do", "text": sentence}, drawn as the rows When,
    Wait, Only if and Do, each with its sentences (the module writes them, the app only
    draws). One without a value is left out. A `hidden` one is only there for an action's
    `{field}` and `shown_when`."""

    key: str
    label: str
    kind: Literal["text", "status", "lines", "link", "steps"]
    choices: tuple[tuple[str, str], ...] = ()  # (value, label), for `status`
    hidden: bool = False


@dataclass(frozen=True)
class Input:
    """What a button asks for before its POST, in a small form: a line of text, or a `secret`
    (a key), typed into a password field, sent once in the POST's JSON body under `key`, and
    never shown again or kept by the app."""

    key: str
    label: str
    kind: Literal["text", "secret"] = "text"
    help: str = ""


@dataclass(frozen=True)
class Action:
    """A button: a POST to `path`. The app gets it only for a member who has `capability`; the
    server still checks every call. `shown_when` lists (field, values): shown only when the
    card's field is one of the values. `go`: the answer's `url` (https only) is where the
    browser goes next. `inputs`: asked for first, and sent as the POST's JSON body."""

    key: str
    label: str
    path: str
    capability: str
    confirm: str = ""  # asked first
    destructive: bool = False
    shown_when: tuple[tuple[str, tuple[str, ...]], ...] = ()
    go: bool = False
    inputs: tuple[Input, ...] = ()


@dataclass(frozen=True)
class AskAI:
    """A button that puts `text` into the website's chat box, opens the chat and sends
    nothing: the member may change the text and presses Send. It calls no API, so it needs no
    capability. It is the app's only: the box's draft is kept in the browser."""

    key: str
    label: str
    text: str


@dataclass(frozen=True)
class Panel:
    """One GET `path`. `items_key`: one card per item of that list of the answer, else the
    answer is the one card; `notices`: (query param, value or "*", text) shown when the owner
    returns with it; `asks`: buttons in the panel's header, not on each card."""

    key: str
    title: str
    path: str
    items_key: str = ""
    fields: tuple[Field, ...] = ()
    actions: tuple[Action, ...] = ()
    notices: tuple[tuple[str, str, str], ...] = ()
    asks: tuple[AskAI, ...] = ()
