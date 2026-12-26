"""The assistant's side of a module: the tools a module offers the chat's AI, and what
a tool gets from the chat it runs in. A module never imports the platform's assistant:
it declares its tools (`Assistant.tools` of its declaration) and its guide, and whoever hosts the
chat lists them always (while the module is off, a call
answers that it is off), checks each call's input against the tool's `input_model` and
calls `run(turn, data)`.

- A tool acts as the AI for the person chatting (`turn.actor`), never with more rights;
  every service call checks its capability as usual.
- A tool never raises for anything the owner or the model can cause: a module that is
  off, a missing capability, the module's refusals (takeone_core.refusals.Refused) and
  ToolUnavailable come back to the model as error results with their messages. Anything
  else is a bug.
- What the module stores (names, descriptions, imported text) reaches the model only
  framed as data (takeone_core.prompt_data.framed).
- A change runs inside `turn.guarded()`: a transaction that first checks the turn is
  still running, so a turn given up on changes nothing more. Site changes take
  `turn.context` as their context (takeone_core.themes: `check_running()`).
- Tools are free: a module runs no AI of its own (its skills and helper agents are the
  builder's).
- Input models are StrictIn: no other fields and no coercion, since the API doesn't
  hold the non-strict tools to their schema.
- A module never handles files (docs/modules/standard.md §1): the platform owns the files the
  owner gives the chat and the media library. A tool takes media keys and plain data; the
  platform's file tools (FILE_TOOLS) read the files and move images into the media
  library, and a module's helper agent may name them beside the module's own tools.
- A tool that changes what visitors or clients see right away, with no Deploy between (a
  product put live, an email rule switched on), says so: `Tool.live`, or `require_live` in the
  calls that do. While the website's switch (ACTS_LIVE, Settings, General) is off, the platform
  answers such a tool's call with the refusal (LiveOff) before it runs; the AI prepares instead
  and tells the owner which button to press. The AI never changes the switch.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol

from django.dispatch import Signal
from pydantic import BaseModel, ConfigDict, ValidationError

from takeone_core.capabilities import Actor

# The platform's file tools a module's helper agent may name (`Assistant.helpers`):
# the message's files summarised, a sample of images viewed (`files_view` with `sample`: a
# helper's every view is one), a spreadsheet's rows, images grouped by a sheet column's
# values (by name, in code), images into the media library (as media keys), and a sheet's
# rows mapped to items by a template and saved through one of the helper's own tools, in
# batches (`table_apply`).
FILE_TOOLS = (
    "files_list",
    "files_view",
    "read_table",
    "group_images",
    "files_to_library",
    "table_apply",
)


@dataclass(frozen=True)
class ToolSpec:
    """A tool the conversation model may call: its input is `input_model`. `strict`: the
    API holds the call to the schema (strict tool use). One request's strict schemas
    share the API's limits, so a tool whose schema has many optional (nullable) fields
    is sent without it; its input model checks the input either way."""

    name: str
    description: str
    input_model: type[BaseModel]
    strict: bool = True


@dataclass(frozen=True)
class Answer:
    """What a tool gives the model back. `version`: the site version (takeone_core.themes
    SiteVersion) a change queued, if any; `is_error` when it didn't work. `counts`: what
    a tool that takes a list of items did with them (`{"created": 3, "updated": 2}`),
    which the platform's `table_apply` adds up over its batches; the model never sees it.
    Any count beyond `created` and `updated` is passed on under its own name. `saved`: for
    such a tool, an opaque name of each item it saved, in the order given (its id), so the
    platform knows when two saves were of one item. `notes`: of the items it saved, those it
    saved only in part: (the item's place in the call, from 0, why), the why naming no word of
    the item ("birthday: left out, …"); `table_apply` reports them by their rows."""

    text: str
    is_error: bool = False
    version: Any = None
    counts: dict[str, int] | None = None
    saved: tuple[str, ...] | None = None
    notes: tuple[tuple[int, str], ...] | None = None


class Turn(Protocol):
    """The chat turn a tool runs in."""

    @property
    def actor(self) -> Actor:
        """The AI acting for the person whose message the turn answers."""
        ...

    @property
    def context(self) -> Any:
        """The turn as a site change's context (it has `check_running()`)."""
        ...

    @property
    def origin_id(self) -> int:
        """Names the turn for work it starts: a module's `module_event` for it later
        carries this id back to its chat."""
        ...

    def guarded(self) -> AbstractContextManager[None]:
        """A transaction a turn given up on can't change anything in."""
        ...


# A module telling whoever started something how it went, without knowing who that is.
#
# Work a module starts for someone else (an import the chat's AI started) carries that
# starter's `origin_id` (Turn.origin_id). When it finishes, the module sends
# `module_event` with a sentence for the owner; the platform posts it in the chat of that
# turn. Nobody listening (a self-host): nothing happens.
#
# Receivers must never fail the sender: the platform's catches and logs its own errors.
#
# kwargs: `module` (its name), `text` (for the owner), `origin_id` (the starter's id).
module_event = Signal()


@dataclass(frozen=True)
class Tool(ToolSpec):
    """A module's tool: `run(turn, data)` with `data` the checked input. `working`: what
    the chat shows while it runs ("Working on the shop…"). `currency`: for a tool whose
    input holds prices, the currency they are in on this website (a code of
    takeone_core.money.CURRENCIES), and `price_fields` the names of the input's fields that
    hold them, at any depth. A price is text that `parse_amount` reads, never minor units:
    an AI writes them wrong by a hundred times. The platform's `table_apply` fills those
    fields only with prices it read itself, as `format_amount` writes them, and reads none
    for a tool without them. `outside`: it opens a page that someone else wrote, at an address
    it is given. The platform keeps such a page and the owner's earlier files out of one reply.
    `live`: every call changes what visitors or clients see right away (no Deploy between):
    how the owner does it themselves ("they publish them in [Products](…)"), for the refusal
    the platform answers instead while the website's switch is off (`require_live`). A tool
    live in some calls only leaves it empty and calls `require_live` in those."""

    run: Callable[[Turn, Any], Answer] | None = None
    working: str = ""
    currency: Callable[[], str] | None = None
    price_fields: tuple[str, ...] = ()
    outside: bool = False
    live: str = ""

    def __post_init__(self):
        if self.run is None:
            raise ValueError(f"the tool {self.name} has no run")
        if (self.currency is None) != (not self.price_fields):
            raise ValueError(f"the tool {self.name} needs both currency and price_fields")


class StrictIn(BaseModel):
    """A tool's input: no other fields, and no coercion (a JSON true is never the number
    1, "1250" never a number): the API doesn't hold every tool to its schema."""

    model_config = ConfigDict(extra="forbid", strict=True)


class ToolUnavailable(Exception):
    """A tool can't do this; `message` is safe to show."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def ok(
    text: str,
    version: Any = None,
    counts: dict[str, int] | None = None,
    saved: tuple[str, ...] | None = None,
    notes: tuple[tuple[int, str], ...] | None = None,
) -> Answer:
    return Answer(text, version=version, counts=counts, saved=saved, notes=notes)


def error(text: str) -> Answer:
    return Answer(text, is_error=True)


def input_errors(exc: ValidationError, prefix: str = "") -> list[str]:
    """Pydantic errors as short lines for the model (without echoing input values)."""
    out = []
    for err in exc.errors(include_input=False, include_url=False):
        where = ".".join(str(p) for p in err["loc"])
        out.append(f"{prefix}{' ' + where if where else ''}: {err['msg']}")
    return out


UNKNOWN_MODULE = "There's no module called {module}."
UNKNOWN_KEY = "{module} has no setting called {key}."


def declared(module: str):
    """The declaration of `module`; ToolUnavailable when there is none."""
    from takeone_core.contracts.declaration import declaration

    try:
        return declaration(module)
    except KeyError:
        raise ToolUnavailable(UNKNOWN_MODULE.format(module=module[:40])) from None


def settings_link(module: str, key: str) -> str:
    """A markdown link to `module`'s settings in the dashboard at the declared
    setting `key` (docs/modules/standard.md §4), or only its label on a self-host;
    ToolUnavailable for any other."""
    from takeone_core.contracts.platform import dashboard_link, settings_page
    from takeone_core.tenancy.context import current_tenant

    decl = declared(module)
    setting = next((s for s in decl.settings.fields if s.key == key), None)
    if setting is None:
        raise ToolUnavailable(UNKNOWN_KEY.format(module=decl.title, key=key[:100]))
    link = dashboard_link(current_tenant(), settings_page(module, setting=key), same_host=True)
    return f"[{setting.label}]({link})" if link else setting.label


# The website's switch over the AI's live actions (Settings, General; the Tenant's column of
# that name): on, the AI may change what visitors and clients see right away, when the owner
# asks; off, it only prepares. On by default. Named ai_*: the AI never changes it.
ACTS_LIVE = "ai_acts_live"
ACTS_LIVE_LABEL = "The AI may change what visitors and clients see right away"
ACTS_LIVE_HELP = (
    "When you ask in the chat, the AI may put products live, change live ones and switch on "
    "emails to your clients. Off, it prepares them and tells you which button to press."
)
LIVE_OFF = (
    "Not done, and nothing changed: on this website the AI doesn't change what visitors and "
    "clients see right away ({setting}: off, only the owner switches it). Prepare what you can "
    "and tell the owner how to do it themselves: {owners_way}"
)


def acts_live() -> bool:
    """Whether the AI may change what visitors and clients see right away on the current
    website (ACTS_LIVE), read now: the owner may switch it while a turn runs. Outside a
    website, True."""
    from takeone_core.tenancy.context import current_tenant
    from takeone_core.tenancy.models import Tenant

    tenant = current_tenant()
    if tenant is None:
        return True
    stored = Tenant.objects.filter(pk=tenant.pk).values_list(ACTS_LIVE, flat=True).first()
    return stored is not False


def acts_live_link() -> str:
    """A markdown link to the switch in Settings, General, or only its label on a self-host."""
    from takeone_core.contracts.platform import dashboard_link, website_settings_page
    from takeone_core.tenancy.context import current_tenant

    page = website_settings_page("general", setting=ACTS_LIVE)
    link = dashboard_link(current_tenant(), page, same_host=True)
    return f"[{ACTS_LIVE_LABEL}]({link})" if link else ACTS_LIVE_LABEL


class LiveOff(Exception):
    """The AI may not change what visitors and clients see right away on this website
    (`require_live`); `message` says so, safe to show. The platform answers it as an error that
    no other input would change."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def require_live(owners_way: str) -> None:
    """LiveOff unless the AI may act live (`acts_live`): it says nothing changed, links the
    switch and passes on `owners_way`, how the owner does it themselves."""
    if not acts_live():
        raise LiveOff(LIVE_OFF.format(setting=acts_live_link(), owners_way=owners_way))
