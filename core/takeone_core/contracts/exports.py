"""A module's data as a download. The module describes its data (`Export`: a capability and
one or more tables); core delivers it (`start`, `get`, `open_file`): the CSV, the protection
against spreadsheet formulas, the zip, a big one as a background job, the capabilities, the
private storage and deleting the file on time (takeone_core.modules.exports).

- **One export per module**, offered to the owner as one zip with a CSV per table, or one
  table of it by its name; both also while the module is off.
- **A module describes its data, never raw database tables.** A row is a dict of readable
  values; a column's `kind` says how core writes it. No secret (a token, a hash, a provider's
  connection) is ever in one.
- **Every model is accounted for**: a `Table` names the models it covers (`models`), and
  `Export.private` says why each other one isn't exported. A test checks it for every
  installed module.
- **What is exported is what the panel shows**: a content type names its table
  (contracts.content), and a table no content type names says why (`Table.unlisted`). The same
  test checks it.

What a kind takes and how it is written (None is an empty cell, whatever the kind):

- `text`: a string, escaped when a spreadsheet would read it as a formula;
- `list`: strings, joined by `|`, then escaped as text;
- `number`: a whole number, as it is (a stock change of -3 is no formula);
- `money`: minor units, written as a plain decimal in the currency the row holds under
  `currency_key` (that key needn't be a column);
- `date`, `datetime`: ISO 8601;
- `bool`: yes or no.

Any other value for a kind is a programming error (TypeError): a text in a `number` column
would reach the spreadsheet unescaped.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, get_args

from django.db.models import Q, QuerySet

from takeone_core.capabilities import Actor
from takeone_core.refusals import Refused

Kind = Literal["text", "number", "money", "date", "datetime", "bool", "list"]
Status = Literal["preparing", "ready", "failed", "expired"]

PAGE = 200  # rows of the database read at a time (`page`)
IN_REQUEST_MAX = 2000  # rows a table may have to be sent in the request (`Table.large`)

_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")


@dataclass(frozen=True)
class Column:
    """One column: `key` finds the value in a row, `label` is the file's header."""

    key: str
    label: str
    kind: Kind
    currency_key: str = ""  # for `money`: the row's key that holds its currency

    def __post_init__(self):
        if self.kind not in get_args(Kind):
            raise ValueError(f"column {self.key}: unknown kind {self.kind!r}")
        if (self.kind == "money") != bool(self.currency_key):
            raise ValueError(f"column {self.key}: money, and only money, has a currency_key")


@dataclass(frozen=True)
class Table:
    """One table of an export, the file `<name>.csv`. `rows(after)` reads one page:
    its rows, each with the key of every one of `columns` (None: an empty cell), and the
    key to continue after, None at the end; `after` is None for the first page (`page` does
    this for a queryset). Core calls it inside the website the export was asked in, so it
    returns read rows, never a queryset. `capability` is needed besides the export's own.
    `large()`: too big for the request, so a job prepares it."""

    name: str
    title: str
    columns: tuple[Column, ...]
    rows: Callable[[Any], tuple[list[dict], Any | None]]
    capability: str = ""
    large: Callable[[], bool] | None = None
    models: tuple[str, ...] = ()  # the module's models it covers, by name
    unlisted: str = ""  # why no content type names it, when none does
    # Columns after `columns` that only the website's data tell (the questions of its forms),
    # asked inside the website once for each download.
    more: Callable[[], tuple[Column, ...]] | None = None

    def __post_init__(self):
        if not _NAME.fullmatch(self.name):
            raise ValueError(f"table name must match {_NAME.pattern}: {self.name!r}")

    @property
    def file_name(self) -> str:
        return f"{self.name}.csv"


@dataclass(frozen=True)
class Export:
    """A module's data: `capability` is needed for all of it, and `private` says why each
    model no table covers isn't exported (model name -> reason)."""

    capability: str
    tables: tuple[Table, ...]
    private: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        names = [table.name for table in self.tables]
        if not names or len(set(names)) != len(names):
            raise ValueError("an export has at least one table, each with a name of its own")


@dataclass(frozen=True)
class Download:
    """A file to send. `content`: its bytes in chunks (from `start`), or the open file,
    which the caller closes (from `open_file`)."""

    file_name: str
    content_type: str
    content: Iterable[bytes]


@dataclass(frozen=True)
class Prepared:
    """A big export a job prepares, as it is now. `table` is empty for the whole module."""

    id: int
    module: str
    table: str
    status: Status
    rows: int  # data rows written (the headers not counted)
    size: int  # bytes of the complete file
    failure: str
    created_at: datetime
    expires_at: datetime | None


class ExportRefused(Refused):
    """`code`: not_found (no export offered, an unknown or expired one), not_ready or
    invalid (failed, incomplete)."""


def page(queryset: QuerySet, after: tuple | None, *keys: str) -> tuple[list, tuple | None]:
    """The next PAGE objects of `queryset` in the order of `keys` (together unique, never
    null), and the key to continue after (None at the end)."""
    if after is not None:
        later = Q()
        for n, key in enumerate(keys):
            same = dict(zip(keys[:n], after[:n], strict=True))
            later |= Q(**same, **{f"{key}__gt": after[n]})
        queryset = queryset.filter(later)
    found = list(queryset.order_by(*keys)[:PAGE])
    more = len(found) == PAGE
    return found, tuple(getattr(found[-1], key) for key in keys) if more else None


def start(actor: Actor, module: str, table: str | None = None) -> Download | Prepared:
    """The data of `module` (one zip, or the CSV of one `table`): the file now when it is
    small, else the export a job prepares. Everything is checked here, before a byte is
    sent: the export's capability and every table's in it. Raises ExportRefused and
    CapabilityDenied."""
    from takeone_core.modules import exports

    return exports.start(actor, module, table)


def get(actor: Actor, module: str, export_id: int) -> Prepared:
    """The export `export_id` of `module` as it is now, for an actor who may have its
    data. Another module's or website's id names nothing."""
    from takeone_core.modules import exports

    return exports.get(actor, module, export_id)


def open_file(actor: Actor, module: str, export_id: int) -> Download:
    """The complete file of a ready export, checked as `get` is."""
    from takeone_core.modules import exports

    return exports.open_file(actor, module, export_id)
