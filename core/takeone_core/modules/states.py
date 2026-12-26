"""The current website's module states (each module's switch, settings and conflicts), read
once per request or job: `of_website` asks the database the first time and remembers the
answer until the `read_once` around it ends. Outside one, every call asks.

What is remembered is never another website's, nor older than a change made here:

- It is kept by the website's schema, so a request that visits several websites reads each.
- Every write of a ModuleState drops it (`changed`). Until that transaction commits nothing
  is remembered, since it may still be rolled back, all of it or to a savepoint.
- Taking the website's lock drops it (`forget`): what another request changed before it let
  go of the lock is seen by the checks made under it.

A change made elsewhere meanwhile is seen by the next request. So a job that waits long for
something outside (a model, another site, the build service) is no single `read_once`: it is a
`tenant_task(waits=True)` and opens one for each step that reads much."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
from typing import TYPE_CHECKING

from django.db import connection, transaction

if TYPE_CHECKING:
    from .models import ModuleState


class _Reads:
    def __init__(self, outer: _Reads | None):
        self.outer = outer
        self.kept: dict[str, dict[str, ModuleState]] = {}  # by schema, then by module
        self.changing: set[str] = set()  # schemas with a change that isn't committed


_reads: ContextVar[_Reads | None] = ContextVar("module_states", default=None)


@contextmanager
def read_once() -> Iterator[None]:
    """Remember the states read inside the block. One inside another starts afresh."""
    token = _reads.set(_Reads(_reads.get()))
    try:
        yield
    finally:
        _reads.reset(token)


class ReadOnceMiddleware:
    """Each request reads them once. (A streamed body is sent after it: that asks anew.)"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with read_once():
            return self.get_response(request)


def of_website() -> dict[str, ModuleState]:
    """The current website's states, by module; one never switched on has none. They are
    shared: a caller that changes one reads its own (`ModuleState.objects`)."""
    reads, schema = _reads.get(), _schema()
    if reads is None or schema in reads.changing:
        return _read()
    if schema not in reads.kept:
        reads.kept[schema] = _read()
    return reads.kept[schema]


def forget() -> None:
    """Ask again next time, for the current website."""
    for reads in _open():
        reads.kept.pop(_schema(), None)


def changed(**_signal) -> None:
    """A ModuleState of the current website was written."""
    forget()
    schema, opened = _schema(), _open()
    for reads in opened:
        reads.changing.add(schema)
    # Never called when it is rolled back: then every read goes on asking.
    transaction.on_commit(partial(_settled, schema, opened))


def _settled(schema: str, opened: list[_Reads]) -> None:
    for reads in opened:
        reads.changing.discard(schema)


def _open() -> list[_Reads]:
    found, reads = [], _reads.get()
    while reads is not None:
        found.append(reads)
        reads = reads.outer
    return found


def _schema() -> str:
    return getattr(connection, "schema_name", "")  # one website in single mode


def _read() -> dict[str, ModuleState]:
    from .models import ModuleState

    return {state.module: state for state in ModuleState.objects.all()}
