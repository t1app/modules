"""What can be done with the content types of every module, whoever asks: every door to them (the
routes in router.py, for the panel and for programs, and one without HTTP) calls these functions
inside the website's schema. They take an actor and plain values and give the answer's plain
values (wire.py), or raise a refusal every door knows (takeone_core.doors).

For each call: may this actor view the content type, is the module on, does the type offer the
operation, may they do it, is what was sent well formed (values.py). Only then the module's
function runs, which checks the capability and every rule of the business again. What isn't
there is refused as not found: an unknown module or content type, one the actor may not view, a
module that is off, an operation the type doesn't offer.

What was sent may be any JSON: a wrong type is refused in words too.

**What a door does itself:** it says who acts, and that they belong to the website; and it moves
files, a photo (`may_send_photo` asks whether), a file of an item (`file_of` opens it) and a
download (`table_of` says of what; takeone_core.contracts.exports does the rest).

**Every change is one transaction,** and takes two more things, both optional:

- `request` names it (`once.of_http`, `once.of_call`), so that the same one sent again is done
  once, after the checks of who may do it. Of a call without HTTP the door gives only the key:
  what the call is, is said here;
- `context` is whatever the caller wants handed to the module's functions that take one
  (`Can.context`): the AI's turn. Who gives one is also told, as `version` in the answer, which
  version of the website the change made, if it made one. The HTTP doors give none, so their
  answers never have it.

A list calls the module's list function once and nothing else, whatever its length."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from django.db import transaction

from takeone_core.capabilities import Actor, CapabilityDenied, require
from takeone_core.contracts.content import (
    ITEM_ID,
    RESERVED,
    Action,
    Attachment,
    Can,
    ContentType,
    Done,
    Filter,
    ListQuery,
    Saved,
)
from takeone_core.contracts.declaration import declaration
from takeone_core.contracts.modules import require_enabled
from takeone_core.refusals import Refused
from takeone_core.rows import PER_PAGE, page_at
from takeone_core.siteapi.errors import NOT_FOUND_MESSAGE
from takeone_core.text import is_one_line

from . import once, types_of, values, viewable, wire

IDS_MAX = 100
SEARCH_MAX = 200

NOT_A_FILTER = "This list has no such filter, or not that value of it."
NOT_A_SEARCH = f"Search for one line of at most {SEARCH_MAX} characters."
NONE_CHOSEN = "Choose at least one."
TOO_MANY = f"At most {IDS_MAX} at once."
NOT_AN_ID = "One of these isn't an id."
ONE_ONLY = "This can be done for one at a time."
NOT_IDS = "Give the ids as a list of texts."
NOT_TEXT_ID = "Give the id as a text."
NOT_A_DIRECTION = "The direction is up or down."
NOT_AN_OBJECT = "Give the values as an object: each field's key and its value."
NOT_TEXTS = 'Give what the list is asked for as an object of texts, like {"page": "2"}.'


def _not_there() -> Refused:
    return Refused("not_found", NOT_FOUND_MESSAGE)


# --- what is asked about ----------------------------------------------------------------------


@dataclass(frozen=True)
class _Asked:
    """The content type a call is about, for an actor who may view it."""

    actor: Actor
    module: str
    type: ContentType
    seen: frozenset[str]  # the module's content types the actor may view

    def can(self, operation: str) -> Can:
        """The operation, for an actor who may do it."""
        can = getattr(self.type, operation)
        if can is None:
            raise _not_there()
        require(self.actor, can.capability)
        return can

    def action(self, key: str) -> Action:
        for action in self.type.actions:
            if action.key == key:
                require(self.actor, action.can.capability)
                return action
        raise _not_there()

    def there(self, ids: list[str]) -> list[str]:
        """`ids`, where a single one must name an item: else the module's `get` refuses it. Of
        several, those that name nothing just don't count."""
        if len(ids) == 1:
            self.type.get(self.actor, ids[0])
        return ids

    def item(self, item: dict) -> dict:
        return wire.item(self.type, self.seen, item)


@dataclass(frozen=True)
class _Change:
    """One change of `asked`: what is run, and what every change takes besides."""

    asked: _Asked
    operation: str
    on: str  # the item's id or the action's key; "" where there is none
    sent: Any  # the values, the ids or the direction
    request: once.Request | once.Call | None
    context: Any

    def run(self, can: Can, *args) -> Saved | Done | None:
        """The module's function."""
        given = {"context": self.context} if can.context else {}
        return can.run(self.asked.actor, *args, **given)

    def saved(self, result: Saved) -> dict:
        return self._told(wire.saved(result, self.asked.item(result.item)), result.version)

    def done(self, result: Done) -> dict:
        return self._told(wire.done(result), result.version)

    def moved(self, result: Done | None) -> dict | None:
        return self._told(None, result.version if result else None)

    def _told(self, body: dict | None, version: int | None) -> dict | None:
        if self.context is None or version is None:
            return body
        return (body or {}) | {"version": version}

    def once(self, do: Callable[[], dict | None]) -> dict | None:
        """What `do` answers; for a repeat of the request, what it answered then. Whether the
        actor may do it was asked before; whether they may set the values is asked here."""
        request, asked = self.request, self.asked
        if request is None:
            with transaction.atomic():  # as with a request, which `once` keeps in one
                return do()
        if isinstance(request, once.Call):
            what = (self.operation, asked.module, asked.type.key, self.on)
            request = request.of(what, self.sent)
        once.check_key(request)
        if self.operation in ("add", "edit"):
            adding = self.operation == "add"
            values.may_set(asked.actor, asked.type, asked.seen, self.sent, adding=adding)
        body = once.once(
            request, asked.actor, asked.module, do, lambda id: asked.type.get(asked.actor, id)
        )
        if body and "item" in body:  # it may have been kept when they could see more
            return body | {"item": asked.item(body["item"])}
        return body


def _asked(actor: Actor, module: str, key: str, *, also_off: bool = False) -> _Asked:
    if not isinstance(module, str) or not isinstance(key, str):
        raise _not_there()
    try:
        decl = declaration(module)
    except KeyError:
        raise _not_there() from None
    if decl.content is None:
        raise _not_there()
    types = types_of(decl)
    seen = viewable(actor, types)
    if key not in seen:
        raise _not_there()
    if not also_off:  # said only to who may view it
        require_enabled(module)
    [each] = [each for each in types if each.key == key]
    return _Asked(actor, module, each, seen)


# --- what is sent -----------------------------------------------------------------------------


def _texts(sent: Iterable) -> bool:
    return all(isinstance(each, str) for each in sent)


def _object(sent: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(sent, dict) or not _texts(sent):
        raise Refused("invalid", NOT_AN_OBJECT)
    return sent


def _list_of_ids(sent: list[str]) -> list[str]:
    """What `_ids` may look at."""
    if not isinstance(sent, list) or not _texts(sent):
        raise Refused("invalid", NOT_IDS)
    return sent


def _item_id(value: str) -> str:
    if not isinstance(value, str):
        raise Refused("invalid", NOT_TEXT_ID)
    if value in RESERVED or not ITEM_ID.fullmatch(value):
        raise _not_there()
    return value


def _ids(sent: list[str]) -> list[str]:
    ids = list(dict.fromkeys(sent))
    if not ids:
        raise Refused("invalid", NONE_CHOSEN)
    if len(ids) > IDS_MAX:
        raise Refused("invalid", TOO_MANY)
    if any(each in RESERVED or not ITEM_ID.fullmatch(each) for each in ids):
        raise Refused("invalid", NOT_AN_ID)
    return ids


def _filter_value(filter_: Filter, text: str) -> str | bool:
    if filter_.choices:
        if text in [choice.value for choice in filter_.offered()]:
            return text
    elif filter_.to:
        if ITEM_ID.fullmatch(text):
            return text
    elif text in ("true", "false"):
        return text == "true"
    raise Refused("invalid", NOT_A_FILTER)


def _number(text: str | None, default: int) -> int:
    """A page or its size: anything that is none is the default, as is one no list has."""
    return int(text) if text and text.isascii() and text.isdigit() and len(text) < 10 else default


def _query(asked: _Asked, sent: Mapping[str, str]) -> ListQuery:
    """What a list is asked for. An unknown filter is refused: ignored, a program would take
    every item for the ones it meant."""
    if not isinstance(sent, Mapping) or not _texts(sent) or not _texts(sent.values()):
        raise Refused("invalid", NOT_TEXTS)
    given = {key: text for key, text in sent.items() if text}
    page = page_at(
        _number(given.pop("page", None), 1), _number(given.pop("per_page", None), PER_PAGE)
    )
    q = given.pop("q", "").strip()
    if q and (not asked.type.search or len(q) > SEARCH_MAX or not is_one_line(q)):
        raise Refused("invalid", NOT_A_SEARCH if asked.type.search else NOT_A_FILTER)
    offered = {f.key: f for f in asked.type.filters if not f.to or f.to in asked.seen}
    if given.keys() - offered.keys():
        raise Refused("invalid", NOT_A_FILTER)
    filters = {key: _filter_value(offered[key], text) for key, text in given.items()}
    return ListQuery(q=q, filters=filters, page=page.number, per_page=page.size)


# --- reading ----------------------------------------------------------------------------------


def describe(actor: Actor) -> dict:
    """The modules that are on and their content types, as far as `actor` may use them."""
    return wire.description(actor)


def list_(actor: Actor, module: str, type: str, sent: Mapping[str, str]) -> dict:
    """One page of the list. `sent`: `q`, `page`, `per_page` and the type's filters, as texts
    (a yes-or-no filter is "true" or "false"); an empty one counts as not sent."""
    asked = _asked(actor, module, type)
    query = _query(asked, sent)
    items, total = asked.type.view.run(actor, query)
    page = page_at(query.page, query.per_page, total=total)
    return wire.listed([asked.item(item) for item in items], total, page)


def get(actor: Actor, module: str, type: str, id: str) -> dict:
    """One item, whole."""
    asked = _asked(actor, module, type)
    return asked.item(asked.type.get(actor, _item_id(id)))


# --- changing ---------------------------------------------------------------------------------


def add(
    actor: Actor,
    module: str,
    type: str,
    sent: dict[str, Any],
    *,
    request: once.Request | once.Call | None = None,
    context: Any = None,
) -> dict:
    asked = _asked(actor, module, type)
    can, sent = asked.can("add"), _object(sent)
    change = _Change(asked, "add", "", sent, request, context)

    def do() -> dict:
        item = values.added(actor, asked.type, asked.seen, sent)
        return change.saved(change.run(can, item))

    return change.once(do)


def edit(
    actor: Actor,
    module: str,
    type: str,
    id: str,
    sent: dict[str, Any],
    *,
    request: once.Request | once.Call | None = None,
    context: Any = None,
) -> dict:
    asked = _asked(actor, module, type)
    can, id, sent = asked.can("edit"), _item_id(id), _object(sent)
    change = _Change(asked, "edit", id, sent, request, context)

    def currency() -> str:
        return asked.type.get(actor, id)["currency"]

    def do() -> dict:
        changes = values.changed(actor, asked.type, asked.seen, sent, currency)
        return change.saved(change.run(can, id, changes))

    return change.once(do)


def delete(
    actor: Actor,
    module: str,
    type: str,
    ids: list[str],
    *,
    request: once.Request | once.Call | None = None,
    context: Any = None,
) -> dict:
    asked = _asked(actor, module, type)
    can, ids = asked.can("delete"), _list_of_ids(ids)
    change = _Change(asked, "delete", "", ids, request, context)
    return change.once(lambda: change.done(change.run(can, asked.there(_ids(ids)))))


def move(
    actor: Actor,
    module: str,
    type: str,
    id: str,
    direction: Literal["up", "down"],
    *,
    request: once.Request | once.Call | None = None,
    context: Any = None,
) -> dict | None:
    """One place up or down among its neighbours: nothing to say, but the version there may be."""
    asked = _asked(actor, module, type)
    can, id = asked.can("move"), _item_id(id)
    if direction not in ("up", "down"):
        raise Refused("invalid", NOT_A_DIRECTION)
    change = _Change(asked, "move", id, direction, request, context)
    return change.once(lambda: change.moved(change.run(can, id, direction)))


def do(
    actor: Actor,
    module: str,
    type: str,
    action: str,
    ids: list[str],
    inputs: dict[str, Any] | None = None,
    *,
    request: once.Request | once.Call | None = None,
    context: Any = None,
) -> dict:
    """One of the type's own actions. `inputs`: what it asks for (`Action.inputs`), the same
    for every item; its function gets them only when it asks for some."""
    asked = _asked(actor, module, type)
    found, ids = asked.action(action), _list_of_ids(ids)
    sent = _object({} if inputs is None else inputs)
    change = _Change(asked, "do", found.key, {"ids": ids, "inputs": sent}, request, context)
    ids = _ids(ids)
    if len(ids) > 1 and not found.bulk:
        raise Refused("invalid", ONE_ONLY)

    def do() -> dict:
        there = asked.there(ids)  # an id that names nothing is told before a wrong input
        given = values.inputs(actor, asked.type, found, sent)
        return change.done(change.run(found.can, there, *([given] if found.inputs else [])))

    return change.once(do)


# --- files, which the door moves --------------------------------------------------------------


def _require_one(actor: Actor, capabilities: list[str]) -> None:
    if actor.capabilities.isdisjoint(capabilities):
        raise CapabilityDenied(capabilities[0])


def may_send_photo(actor: Actor, module: str, type: str) -> None:
    """Refuses who may not send a photo for an item that isn't saved yet: it takes the right to
    add or to edit one, and to set a field with photos."""
    asked = _asked(actor, module, type)
    shown = [f for f in asked.type.fields if f.kind == "photos" and not f.read_only]
    savers = [can.capability for can in (asked.type.add, asked.type.edit) if can]
    if not shown or not savers:
        raise _not_there()
    _require_one(actor, savers)
    if all(field.capability for field in shown):
        _require_one(actor, [field.capability for field in shown])


def file_of(actor: Actor, module: str, type: str, id: str, file: str) -> Attachment:
    """One of an item's files, for who may view the item."""
    asked = _asked(actor, module, type)
    if asked.type.file is None:
        raise _not_there()
    return asked.type.file(actor, _item_id(id), _item_id(file))


def table_of(actor: Actor, module: str, type: str) -> str:
    """The table of the module's export that has the content type's items. Also while the module
    is off: an owner needs the data before deleting it."""
    return _asked(actor, module, type, also_off=True).type.table
