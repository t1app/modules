"""A module's content types: what an owner manages in the panel, and a program through the
API. The module describes each one
(`ContentType`: its fields, its list, what can be done) and names the functions that do it;
core builds the routes for both doors from the description, and the panel its screens. A
wrong description is a ValueError when it is made; what only a look at the whole module
shows (`to`, the capabilities, the table) is checked by `takeone_core.content.types_of`.

**The functions** (`Can.run`, `get`, `attention`). Each runs inside the website's schema,
with the actor first, and checks the capability again itself:

- view: `(actor, query: ListQuery)` -> `(items, total)`. An item here holds `id`, the title
  and every column's value (`under` too), under their keys;
- get: `(actor, id)` -> the whole item: `id` and every field;
- file: `(actor, id, file)` -> `Attachment`, one of the item's `files`, by its id there;
- add: `(actor, values)` -> `Saved`; edit: `(actor, id, changes)` -> `Saved`, its item whole;
- delete: `(actor, ids)` -> `Done`; move: `(actor, id, "up" | "down")` -> None, or a
  `Done` that has a `version`;
- an action: `(actor, ids)` -> `Done`; with `inputs`, `(actor, ids, inputs)`, where `inputs`
  has each of them by its key, checked as an added item's values are (a bulk one: the same for
  every item);
- attention: `(actor)` -> how many items wait for the owner;
- currency: `()` -> the currency of a new item's prices, "EUR".

**A function that changes the website's files** (`contracts.platform.change_site`) makes a new
version of the website. It says so with `Can(..., context=True)`: it then also gets the keyword
`context`, None by default, which it hands to the site change as it is (the AI's turn, or None
from the panel and from programs), and it answers with the `version` it made, None when nothing
changed. Only who gave a context is told the version.

**A function that changes something runs inside a transaction** of core's, which also keeps the
answer for a repeat of the same request (takeone_core.content.once): all of it is saved, or
nothing. So what must wait for the change to be stored, an
email or a job, goes on `transaction.on_commit`, and no function needs a transaction of its own
to end before it does (`atomic(durable=True)`, a call to a service outside).

**A GET never changes anything**, so `get` doesn't either. What opening an item does (a message
is read then) is one of its actions, named in `on_open`: the panel runs it once when somebody
opens an item, if they may and it fits the item.

**An id that names nothing** is refused as not found when it comes alone: core asks `get` before
a deletion or an action. In a selection such ids just don't count, so a function passes over
them.

**The values** are the API's JSON, in both directions:

- `text`, `long`: a text, `""` when empty. `number`: a whole number. `bool`: true or false.
- `money`: a plain decimal text, `"24.00"`; an item that has one, in a row too, also has
  `currency`. It may be sent as people write it (`"24,5"`); the module gets it plain.
- `choice`: a choice's value. `date`, `datetime`: ISO 8601. `link`: an https address.
- `tags`: a list of texts. `related`: an item's id, or a list of them with `many`.
- `pairs`: a list of `{label, text}`, what somebody filled in, under the names it had; only
  read.
- `files`: a list of `{id, name, size}`; only read. `file` gives one, to be saved.
- `photos`: a list of `{media, url, alt, for}`; `for` is a row's id or null, and `url` is
  only read. Without `captions`, `alt` is always empty.
- `rows`: a list of `{id, <cells>}`, with `options` when `columns_from` is given: a text for
  each of that field's tags, in their order.
- Any other empty value is null. Every id is a text.

**Added,** an item has plain lists: a new row's id starts with `new-`, and a photo may name
it in `for`. The module gets every field that isn't read-only, with its default where none was
sent or the member may not set it. A new row too, also in a change.

**Changed,** it has only what changed: rows as `{"set": [...], "remove": [ids]}`, where a row
holds its id and only its changed cells, or is new, and `"columns"` beside them with
`columns_from`; photos as `{"set": [{media, alt, for}],
"remove": [media], "order": [media]}`; any other field its new value. What these don't name
stays. A `counted` number may be `{"from": 7, "to": 9}`: the difference is added
to what is there now.

**`columns`** are the names the rows' `options` are written for: the field's tags as they are
after this same change, as who sent it knows them. It is there whenever a row in `set` has
`options`. Somebody else may have changed the names meanwhile, so the module compares them with
the item's, once its row is locked, and refuses the change at the rows field when they differ:
else the options would end up under other names.

**Core has checked** (takeone_core.content.values) kinds, `required`, lengths, `min` and `max`,
choices, and what the member may set. **What only the item as it is now can tell is the module's
to check:** `min_items` and `max_items` after a change, a counted number after its difference,
how many `options` a row needs, and that a row, a related item or a photo is there (for a photo,
`contracts.media.adopt`).

**A refusal's places** (`fields`) are a field's key, or `parts.2.price`: the field, the
position in the list that was sent (`set`, in a change), counted from 0, and the cell. A module
gets the lists in that order, and names places of its own with `Refused(code, message, fields)`."""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

Kind = Literal[
    "text",
    "long",
    "number",
    "money",
    "choice",
    "bool",
    "date",
    "datetime",
    "tags",
    "related",
    "photos",
    "rows",
    "link",
    "pairs",
    "files",
]
Tone = Literal["", "good", "warn", "bad", "info"]

# What an address has in place of a content type's key or an item's id.
RESERVED = frozenset({"delete", "move", "do", "photos", "export", "new"})
ITEM_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
NEW_ROW = "new-"  # how a new row's temporary id starts

_TYPE_KEY = re.compile(r"[a-z][a-z0-9-]{0,30}")  # a content type, an action: in addresses
_KEY = re.compile(r"[a-z][a-z0-9_]{0,40}")  # a field, a column, a filter: JSON keys
_ITEM_KEYS = frozenset({"id", "currency"})  # what an item has besides its fields
_QUERY = frozenset({"q", "page", "per_page"})  # what a list's query has besides its filters

# The empty value of a kind; null for the others.
_EMPTY: dict[str, Any] = {
    "text": "",
    "long": "",
    "bool": False,
    "tags": (),
    "photos": (),
    "rows": (),
    "pairs": (),
    "files": (),
}
# The kinds that are only read, whatever the field says.
READ_ONLY = frozenset({"link", "pairs", "files"})
# The options of its own that each kind has.
_OPTIONS: dict[str, frozenset[str]] = {
    "text": frozenset({"max_length", "mail"}),
    "long": frozenset({"max_length"}),
    "number": frozenset({"min", "max", "counted"}),
    "choice": frozenset({"choices"}),
    "tags": frozenset({"max_items"}),
    "related": frozenset({"to", "many"}),
    "photos": frozenset({"min_items", "max_items", "for_rows", "captions"}),
    "rows": frozenset({"fields", "one", "columns_from", "min_items", "max_items"}),
}
# What a default is, by kind; a kind that isn't here has none.
_DEFAULT_TYPES: dict[str, type | tuple[type, ...]] = {
    "text": str,
    "long": str,
    "number": int,
    "money": str,
    "choice": str,
    "bool": bool,
    "date": str,
    "datetime": str,
    "tags": tuple,
    "related": (str, tuple),
}
# The kinds an action may ask for (`Action.inputs`), and the options that make no sense there.
INPUT_KINDS = frozenset({"text", "long", "number", "choice", "bool", "date"})
_NOT_FOR_INPUTS = ("read_only", "fixed", "capability", "counted")
# The kinds of a value that only the list has: those that need no options.
_LIST_ONLY = frozenset({"text", "number", "money", "bool", "date", "datetime", "tags", "photo"})


@dataclass(frozen=True)
class ListQuery:
    """What a list is asked for. `filters`: those that are set, by key; a yes-or-no one is a
    bool, any other a text."""

    q: str = ""
    filters: Mapping[str, str | bool] = field(default_factory=dict)
    page: int = 1
    per_page: int = 50


@dataclass(frozen=True)
class Saved:
    """An item after it was added or changed, whole. `notice`: what the owner has to know
    although it went well. `version`: the number of the website's version the change made."""

    item: dict
    notice: str = ""
    version: int | None = None


@dataclass(frozen=True)
class Done:
    """How many items it was done for. `version`: as `Saved` has it."""

    count: int
    notice: str = ""
    version: int | None = None


@dataclass(frozen=True)
class Attachment:
    """A file of an item, to be saved: its name for people, and its content, open for reading.
    The door closes it, and lets no browser show it."""

    name: str
    content: Any


@dataclass(frozen=True)
class Can:
    """An operation the content type offers: the capability it needs and its function.
    `context`: a change whose function also takes the caller's context."""

    capability: str
    run: Callable
    context: bool = False


@dataclass(frozen=True)
class Choice:
    value: str
    label: str
    tone: Tone = ""  # the colour of its mark

    def __post_init__(self):
        if self.tone not in get_args(Tone):
            raise ValueError(f"choice {self.value}: unknown tone {self.tone!r}")


@dataclass(frozen=True, kw_only=True)
class Field:
    """One field of an item, or one cell of a row. `kind` picks the widget and says which of
    the options below `capability` it has."""

    key: str
    kind: Kind
    label: str
    help: str = ""
    required: bool = False
    read_only: bool = False
    fixed: bool = False  # set when the item is added, and not changed afterwards
    aside: bool = False  # in the narrow column
    copy: bool = False  # a button copies the value
    default: Any = None  # a new item's value (a tuple for a list); None: empty
    capability: str = ""  # needed to change it, where it isn't the item's

    max_length: int | None = None
    min: int | None = None
    max: int | None = None
    counted: bool = False  # a change may add to what is there now
    mail: bool = False  # an email address: a button begins an email to it
    choices: tuple[Choice, ...] = ()
    to: str = ""  # a content type of this module
    many: bool = False
    for_rows: str = ""  # the rows field whose rows a photo may belong to
    captions: bool = True  # each photo has a text (`alt`); False: the item describes it itself
    fields: tuple["Field", ...] = ()  # a row's cells
    one: str = ""  # what a row is called: "Add an option"
    columns_from: str = ""  # a tags field: the rows have a column for each of its tags
    min_items: int | None = None
    max_items: int | None = None

    def __post_init__(self):
        if self.kind not in get_args(Kind):
            raise self._wrong(f"unknown kind {self.kind!r}")
        if not _KEY.fullmatch(self.key):
            raise self._wrong(f"its key must match {_KEY.pattern}")
        if self.key in _ITEM_KEYS:
            raise self._wrong("this key is reserved")
        for name in sorted(_options_given(self) - _OPTIONS.get(self.kind, frozenset())):
            raise self._wrong(f"a {self.kind} field has no {name}")
        if self.kind == "related" and not self.to:
            raise self._wrong("a related field names its content type (`to`)")
        for low, high in ((self.min, self.max), (self.min_items, self.max_items)):
            if low is not None and high is not None and low > high:
                raise self._wrong("its smallest is above its largest")
        self._check_choices()
        self._check_cells()
        self._check_default()

    def _wrong(self, why: str) -> ValueError:
        return ValueError(f"field {self.key}: {why}")

    def _check_choices(self) -> None:
        if self.kind == "choice" and not self.choices:
            raise self._wrong("a choice field has choices")
        if twice := _twice(choice.value for choice in self.choices):
            raise self._wrong(f"the choice {twice} is there twice")

    def _check_cells(self) -> None:
        if self.kind != "rows":
            return
        if not self.fields:
            raise self._wrong("a rows field has fields")
        for cell in self.fields:
            if cell.kind in ("rows", "photos", "pairs", "files"):
                raise self._wrong(f"{cell.key}: a row has no {cell.kind} inside")
            if self.columns_from and cell.key == "options":
                raise self._wrong("options: with columns_from this key is reserved")
        if twice := _twice(cell.key for cell in self.fields):
            raise self._wrong(f"the key {twice} is there twice")

    def _check_default(self) -> None:
        if self.default is None:
            return
        if self.kind not in _DEFAULT_TYPES:
            raise self._wrong(f"a {self.kind} field has no default")
        fits = isinstance(self.default, _DEFAULT_TYPES[self.kind])
        if self.kind == "number":
            fits = type(self.default) is int  # not a bool
        elif self.kind == "choice":
            fits = self.default in [choice.value for choice in self.choices]
        elif self.kind == "related":
            fits = isinstance(self.default, tuple if self.many else str)
        if not fits:
            raise self._wrong("its default doesn't fit it")

    @property
    def empty(self) -> Any:
        """Its value when there is none."""
        return () if self.many else _EMPTY.get(self.kind)


@dataclass(frozen=True, kw_only=True)
class Column:
    """One column of the list. The title's opens the item."""

    key: str  # a field's key, or a value only the list has (then `label` and `kind`)
    label: str = ""  # for a field: in place of the field's own
    kind: Kind | Literal["photo"] | None = None  # "photo": a small picture, its address
    under: str = ""  # a second, quieter line in the same cell: another field's key
    minor: bool = False  # left out on a narrow screen


@dataclass(frozen=True, kw_only=True)
class Filter:
    key: str
    label: str  # "Any status": what it says when it filters nothing
    # A function where only the website's data tell them: asked inside the website.
    choices: tuple[Choice, ...] | Callable[[], tuple[Choice, ...]] = ()
    to: str = ""  # or the items of a content type of this module
    # neither: a yes-or-no filter ("Low stock")

    def offered(self) -> tuple[Choice, ...]:
        """Its choices as they are now."""
        return self.choices() if callable(self.choices) else self.choices


@dataclass(frozen=True, kw_only=True)
class Action:
    key: str
    label: str
    can: Can
    when: tuple[str, tuple[str, ...]] | None = None  # (choice field, values): the items it fits
    confirm: str = ""
    destructive: bool = False
    main: bool = False  # the item's first button
    bulk: bool = False  # also for a selection
    inputs: tuple[Field, ...] = ()  # what the panel asks for first, in a small form

    def __post_init__(self):
        if not _TYPE_KEY.fullmatch(self.key):
            raise ValueError(f"action {self.key}: its key must match {_TYPE_KEY.pattern}")
        if self.destructive and not self.confirm:
            raise ValueError(f"action {self.key}: a destructive action has a confirm")
        for each in self.inputs:
            if each.kind not in INPUT_KINDS:
                raise ValueError(f"action {self.key}: input {each.key}: it can't be {each.kind}")
            for name in _NOT_FOR_INPUTS:
                if getattr(each, name) != getattr(Field, name):
                    raise ValueError(f"action {self.key}: input {each.key}: it has no {name}")
        if twice := _twice(each.key for each in self.inputs):
            raise ValueError(f"action {self.key}: inputs: the key {twice} is there twice")


@dataclass(frozen=True, kw_only=True)
class ContentType:
    key: str  # "products": the address segment, unique in the module
    one: str  # "product"
    many: str  # "Products"
    title_field: str  # what names an item: a text field's key
    fields: tuple[Field, ...]  # the item, in the form's order
    columns: tuple[Column, ...]
    view: Can  # the list
    get: Callable  # one item, under the same capability
    table: str  # its table in the module's export
    file: Callable | None = None  # one of an item's files, under the same capability
    filters: tuple[Filter, ...] = ()
    search: bool = False
    add: Can | None = None
    edit: Can | None = None
    delete: Can | None = None
    move: Can | None = None  # up or down among its neighbours
    actions: tuple[Action, ...] = ()
    on_open: str = ""  # the action the panel runs when somebody opens an item: "mark as read"
    attention: Callable | None = None  # how many items wait for the owner
    currency: Callable[[], str] | None = None  # a new item's; needed with `add` and a price
    note: str = ""  # one line above the list and the form
    empty: str = ""  # what the list says when there is nothing

    def __post_init__(self):
        if not _TYPE_KEY.fullmatch(self.key):
            raise self._wrong(f"its key must match {_TYPE_KEY.pattern}")
        if self.key in RESERVED:
            raise self._wrong("this key is reserved")
        for what in ("fields", "columns", "filters", "actions"):
            if twice := _twice(part.key for part in getattr(self, what)):
                raise self._wrong(f"{what}: the key {twice} is there twice")
        by_key = {each.key: each for each in self.fields}
        self._check_fields(by_key)
        for column in self.columns:
            self._check_column(column, by_key)
        priced = any(f.kind == "money" for each in self.fields for f in (each, *each.fields))
        if self.add and priced and self.currency is None:
            raise self._wrong("currency: a new item with a price needs one")
        for filter_ in self.filters:
            self._check_filter(filter_, by_key.get(filter_.key))
        for action in self.actions:
            self._check_when(action, by_key)
        self._check_on_open()

    def _wrong(self, why: str) -> ValueError:
        return ValueError(f"content type {self.key}: {why}")

    def _check_fields(self, by_key: dict[str, Field]) -> None:
        title = by_key.get(self.title_field)
        if title is None or title.kind != "text":
            raise self._wrong(f"title_field: {self.title_field!r} is no text field")
        if self.title_field not in [column.key for column in self.columns]:
            raise self._wrong(f"columns: the title, {self.title_field}, must be one")
        if self.file is None and any(each.kind == "files" for each in self.fields):
            raise self._wrong("file: a files field needs it")
        for each in self.fields:
            for option, kind in (("for_rows", "rows"), ("columns_from", "tags")):
                name = getattr(each, option)
                if name and (name not in by_key or by_key[name].kind != kind):
                    raise self._wrong(f"field {each.key}: {option}: {name!r} is no {kind} field")

    def _check_column(self, column: Column, by_key: dict[str, Field]) -> None:
        where = f"column {column.key}"
        if column.under and column.under not in by_key:
            raise self._wrong(f"{where}: under: {column.under!r} is no field")
        if shown := by_key.get(column.key):
            if column.kind is not None:
                raise self._wrong(f"{where}: the field says its kind")
            if shown.kind in ("rows", "photos", "pairs", "files"):
                raise self._wrong(f"{where}: a list shows no {shown.kind}")
            return
        if column.kind is None:
            raise self._wrong(f"{where}: neither a field nor a value with a kind of its own")
        if not _KEY.fullmatch(column.key) or column.key in _ITEM_KEYS:
            raise self._wrong(f"{where}: this key is reserved or malformed")
        if column.kind not in _LIST_ONLY:
            raise self._wrong(f"{where}: a value only the list has can't be {column.kind}")
        if not column.label and column.kind != "photo":
            raise self._wrong(f"{where}: a value only the list has needs a label")

    def _check_filter(self, filter_: Filter, filtered: Field | None) -> None:
        where = f"filter {filter_.key}"
        if not _KEY.fullmatch(filter_.key) or filter_.key in _QUERY:
            raise self._wrong(f"{where}: this key is reserved or malformed")
        if filter_.choices and filter_.to:
            raise self._wrong(f"{where}: it has choices or `to`, not both")
        if filtered is None:
            return
        match filtered.kind:
            case "choice":
                fits = bool(filter_.choices)
            case "related":
                fits = filter_.to == filtered.to
            case "bool":
                fits = not filter_.choices and not filter_.to
            case _:
                raise self._wrong(f"{where}: a {filtered.kind} field can't be a filter")
        if not fits:
            raise self._wrong(f"{where}: it doesn't fit its {filtered.kind} field")

    def _check_on_open(self) -> None:
        """Nobody asked for it, so it is one that nobody has to think about."""
        if not self.on_open:
            return
        found = [action for action in self.actions if action.key == self.on_open]
        if not found:
            raise self._wrong(f"on_open: {self.on_open!r} is no action")
        if found[0].destructive or found[0].confirm or found[0].inputs:
            raise self._wrong(f"on_open: {self.on_open} is destructive or asks first")

    def _check_when(self, action: Action, by_key: dict[str, Field]) -> None:
        if action.when is None:
            return
        name, values = action.when
        asked = by_key.get(name)
        if asked is None or asked.kind != "choice":
            raise self._wrong(f"action {action.key}: when: {name!r} is no choice field")
        if unknown := sorted(set(values) - {choice.value for choice in asked.choices}):
            raise self._wrong(f"action {action.key}: when: {unknown[0]!r} is no choice of {name}")


def _twice(keys: Iterable[str]) -> str:
    """The first key that comes a second time ("" when none does)."""
    seen = set()
    for key in keys:
        if key in seen:
            return key
        seen.add(key)
    return ""


def _options_given(each: Field) -> set[str]:
    """The options of some kinds that `each` has set."""
    names = frozenset().union(*_OPTIONS.values())
    return {name for name in names if getattr(each, name) != getattr(Field, name)}
