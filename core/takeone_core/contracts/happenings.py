"""Happenings: what a module says happened to one of the website's clients (an order paid, a
visit booked), so that another module may keep a book of them and act on it (docs/specs/
2026-12-26-clients-and-follow-ups-design.md, part 2). Modules never import each other: the
one that tells calls `record`, the one that keeps them registers the implementation
(`register_happenings`). Others may hear each happening it kept (`recorded`): a marketing app
that gets each one as its event.

A module declares the kinds it tells of (`ModuleDeclaration.happenings`), each by a key of its
own: `order_paid` of the shop is the kind `shop.order_paid`. A happening carries a person's
email and name: personal data, never in a log or a public answer."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from django.dispatch import Signal

logger = logging.getLogger("takeone.happenings")


@dataclass(frozen=True)
class Value:
    """A value a kind of happening carries, which the owner may use (a total, a date)."""

    key: str
    kind: Literal["text", "number", "date", "bool"]
    label: str


@dataclass(frozen=True)
class Kind:
    """A kind of happening a module tells of: `key` like `order_paid` (one lowercase word, the
    module's name goes before it), `title` what the owner reads."""

    key: str
    title: str
    values: tuple[Value, ...] = ()


@dataclass(frozen=True)
class Happening:
    kind: str  # "<module>.<key>", like "shop.order_paid"
    email: str
    at: datetime
    key: str  # unique per kind: a happening recorded twice counts once
    name: str = ""
    visitor: int | None = None  # the signed-in visitor's id (contracts.visitors), if any
    language: str = ""
    # What the person said of emails: "" says nothing of consent (docs/specs/…, part 6).
    emails: Literal["", "client", "confirmed", "stopped"] = ""
    values: Mapping[str, str | int | float | bool | None] = field(default_factory=dict)


class HappeningsImpl(Protocol):
    def record(self, happening: Happening) -> None: ...


_impl: HappeningsImpl | None = None

# Sent by the module that keeps the happenings, after the commit, once for each happening it
# kept (one told twice, by its kind and key, is sent once), with `happening`, a `Happening`:
# the owner's own (Came in today) too. Any number of modules may listen; a receiver never
# raises into the sender (`send_robust`), and logs no address.
recorded = Signal()


def register_happenings(impl: HappeningsImpl) -> None:
    global _impl
    _impl = impl


def record(happening: Happening) -> None:
    """Tell the module that keeps happenings, if one is registered. Call it after the commit
    (`transaction.on_commit`). It never raises: a failure is logged with the kind only."""
    if _impl is None:
        return
    try:
        _impl.record(happening)
    except Exception as error:
        logger.error("happenings.failed kind=%s error=%s", happening.kind, type(error).__name__)


def kinds() -> list[tuple[str, Kind]]:
    """`(module, kind)` of every kind the declared modules tell of, in declaration order."""
    from .declaration import declarations

    return [(decl.module, kind) for decl in declarations() for kind in decl.happenings]
