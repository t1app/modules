"""The client book as a marketing app keeps in step with it (docs/specs/2026-12-26-clients-and-
follow-ups-design.md, part 10.3; docs/plans/2026-12-26-marketing-apps.md). Modules never import
each other: the module that keeps the book (clients) registers it (`register_book`), the one that
talks to the apps (marketing) reads and changes it only through here, and says who sends the
follow-ups (`register_follow_ups`). Without either, every function answers as if nothing were
connected: the book works as it does alone.

- `changed(after, limit)`: the people changed since a point, in the order they changed, with
  what an app needs of them. Their address is personal data: never in a log.
- `apply(said, app)`: what an app says of a person, through the book's own rules. A stop
  (`emails="stopped"`) always applies and is final; "client" and "confirmed" only raise what is
  known, never out of a stop and never for an address that stopped before; "confirmed" only
  when the app recorded the person's own yes (a confirmed double opt-in), else "client".
- `book_changed`: sent by the book after the commit when a person in it changed, so that an app
  is told within minutes (a stop above all). No arguments: the listener reads `changed`.
- `people(ids)`, `stopped(after_id, limit)`: people by id, and every stopped one page by page,
  so that an app is told a stop again (none may be lost on the way).
- `people_deleted`: sent by the book after the commit when people were deleted, with their
  `emails`, so that an app deletes them there too; `apply` then never adds them back from an
  app (the owner still may, by hand).
- `follow_ups_app()`, `app_sends()`, `choose_follow_ups(...)`: whether a connected app's
  automations send the follow-ups instead of the book's rules. Never both: while the app sends,
  the rules that email send nothing."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from django.dispatch import Signal

logger = logging.getLogger("takeone.audience")

Emails = Literal["none", "client", "confirmed", "stopped"]
Applied = Literal["added", "changed", "same", "skipped"]

# Sent by the book after the commit when a person in it changed (what they said of emails, a
# name, a tag, a happening). No arguments.
book_changed = Signal()
# Sent by the follow-ups' keeper after the commit when the app that sent the follow-ups went
# (disconnected, or replaced by another): the book's rules start again from then, as when the
# owner chooses. No arguments.
follow_ups_changed = Signal()
# Sent by the book after the commit when people were deleted, with `emails` (a tuple of their
# addresses, personal data: never logged).
people_deleted = Signal()


@dataclass(frozen=True)
class Person:
    """A person of the book as an app needs them. `changed_at` and `id` together are the point
    to read on from (`changed(after=(changed_at, id))`)."""

    id: int
    email: str
    changed_at: datetime
    emails: Emails
    name: str = ""
    first_name: str = ""
    language: str = ""  # a primary language tag ("bg"); "": the website's own
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Said:
    """What an app says of a person. `emails`: "" says nothing of consent. `at`: when the app's
    record of them last changed; the newer side's name and language win (without `at`, only
    empty ones are filled). `tags` are taken only for a person the app brings in new."""

    email: str
    emails: Literal["", "client", "confirmed", "stopped"] = ""
    name: str = ""
    first_name: str = ""
    language: str = ""
    tags: tuple[str, ...] = ()
    at: datetime | None = None


class BookImpl(Protocol):
    def changed(self, after: tuple[datetime, int] | None, limit: int) -> list[Person]: ...

    def people(self, ids: list[int]) -> list[Person]: ...

    def stopped(self, after_id: int, limit: int) -> list[Person]: ...

    def apply(self, said: Said, app: str) -> Applied: ...


class FollowUpsImpl(Protocol):
    def app(self) -> str: ...  # the connected app's title, "" for none

    def app_sends(self) -> bool: ...

    def choose(self, app_sends: bool) -> None: ...


class NoApp(Exception):
    """No marketing app is connected: the book's rules send the follow-ups."""


_book: BookImpl | None = None
_follow_ups: FollowUpsImpl | None = None


def register_book(impl: BookImpl) -> None:
    global _book
    _book = impl


def register_follow_ups(impl: FollowUpsImpl) -> None:
    global _follow_ups
    _follow_ups = impl


def changed(after: tuple[datetime, int] | None = None, limit: int = 500) -> list[Person]:
    """At most `limit` people changed after `after` ((changed_at, id), None for all), the
    earliest first; [] without a book."""
    return [] if _book is None else _book.changed(after, limit)


def people(ids: list[int]) -> list[Person]:
    """The people of `ids` still in the book, by id; [] without a book."""
    return [] if _book is None else _book.people(ids)


def stopped(after_id: int = 0, limit: int = 500) -> list[Person]:
    """At most `limit` stopped people with an id above `after_id`, by id; [] without a book."""
    return [] if _book is None else _book.stopped(after_id, limit)


def apply(said: Said, app: str) -> Applied:
    """What `app` says of a person, through the book's rules; "skipped" without a book. Raises
    what the database raises."""
    return "skipped" if _book is None else _book.apply(said, app)


def follow_ups_app() -> str:
    """The title of the connected app that may send the follow-ups, "" for none. Never raises."""
    if _follow_ups is None:
        return ""
    try:
        return _follow_ups.app()
    except Exception as error:
        logger.error("audience.app_failed error=%s", type(error).__name__)
        return ""


def app_sends() -> bool:
    """Whether the connected app's automations send the follow-ups now, so the book's rules
    that email send nothing. Never raises: on a failure the rules wait too (False would let
    both sides send)."""
    if _follow_ups is None:
        return False
    try:
        return bool(_follow_ups.app_sends())
    except Exception as error:
        logger.error("audience.app_sends_failed error=%s", type(error).__name__)
        return True


def choose_follow_ups(app_sends: bool) -> None:
    """Have the connected app's automations send the follow-ups (`app_sends`), or the book's
    rules. NoApp while none is connected. The caller checks who may."""
    if _follow_ups is None or not _follow_ups.app():
        raise NoApp()
    _follow_ups.choose(app_sends)


__all__ = [
    "Applied",
    "BookImpl",
    "Emails",
    "FollowUpsImpl",
    "NoApp",
    "Person",
    "Said",
    "apply",
    "app_sends",
    "book_changed",
    "changed",
    "people",
    "people_deleted",
    "stopped",
    "choose_follow_ups",
    "follow_ups_app",
    "follow_ups_changed",
    "register_book",
    "register_follow_ups",
]
