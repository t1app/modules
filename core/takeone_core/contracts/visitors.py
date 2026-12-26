"""Who is signed in on the website, as a profile every module may read (docs/modules/standard.md
§1: modules never import each other, so what the shop asks of visitors lives here).

The visitors module implements `VisitorsImpl` and registers it; any module calls
`signed_in_visitor(request)` and gets a `Profile` of plain values, or None. A module that
keeps something of a visitor's deletes it on `visitors_removed`. A profile is personal
data: it never goes into a log or a public answer."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from django.dispatch import Signal


@dataclass(frozen=True)
class Profile:
    id: int
    email: str | None
    name: str
    created: datetime
    last_sign_in: datetime | None
    # The language to write to them in: a lower-case primary tag ("bg", "en"); "" for the
    # website's own.
    language: str = ""


class VisitorsImpl(Protocol):
    def signed_in(self, request) -> Profile | None: ...


_impl: VisitorsImpl | None = None

# Sent inside the website by the visitors implementation, inside the transaction that
# deletes them, with `visitor_ids: tuple[int, ...]`: once for one visitor, for the owner's
# removal of several, and for deleting them all. Modules delete what they keep of them.
visitors_removed = Signal()


def register_visitors(impl: VisitorsImpl) -> None:
    global _impl
    _impl = impl


def signed_in_visitor(request) -> Profile | None:
    """The visitor signed in on `request`, or None (nobody, the visitors module off, or
    nothing registered). Asked once per request: the lookup writes the session's last use,
    so the answer is remembered on the request."""
    if _impl is None:
        return None
    if not hasattr(request, "_tk_visitor"):
        request._tk_visitor = _impl.signed_in(request)
    return request._tk_visitor
