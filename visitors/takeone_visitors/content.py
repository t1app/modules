"""What the owner manages of the visitors, in the panel and through the API: who has signed in,
and the language each is written to in, the one thing the owner changes of them
(takeone_core.contracts.content). What is done with them is in service.py."""

from takeone_core.capabilities import Actor, require
from takeone_core.contracts.content import (
    Can,
    Choice,
    Column,
    ContentType,
    Done,
    Field,
    ListQuery,
    Saved,
)

from . import service
from .capabilities import MANAGE, VIEW
from .languages import LANGUAGES
from .models import Visitor


def _out(visitor: Visitor) -> dict:
    return {
        "id": str(visitor.pk),
        "email": visitor.email or "",
        "name": visitor.name,
        "language": visitor.language or None,
        "created": visitor.created,
        "last_sign_in": visitor.last_sign_in,
    }


def _list(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    found, total = service.list_visitors(actor, q=query.q, page=query.page, per_page=query.per_page)
    return [_out(visitor) for visitor in found], total


def _get(actor: Actor, visitor_id: str) -> dict:
    return _out(service.get_visitor(actor, visitor_id))


def _edit(actor: Actor, visitor_id: str, changes: dict) -> Saved:
    require(actor, MANAGE)
    if "language" in changes:
        return Saved(_out(service.change_language(actor, visitor_id, changes["language"])))
    return Saved(_out(service.get_visitor(actor, visitor_id)))


def _delete(actor: Actor, ids: list[str]) -> Done:
    return Done(service.remove_visitors(actor, ids))


VISITORS = ContentType(
    key="visitors",
    one="visitor",
    many="Visitors",
    title_field="email",
    table="visitors",
    note="Whoever you delete is signed out, and their profile is gone. They can sign in again.",
    empty="No one has signed in yet.",
    search=True,
    fields=(
        Field(key="email", kind="text", label="Email", copy=True, read_only=True),
        Field(key="name", kind="text", label="Name", read_only=True),
        Field(
            key="language",
            kind="choice",
            label="Language",
            help="What your emails to them are written in. Empty: your website's language.",
            choices=tuple(Choice(tag, english) for tag, english in LANGUAGES),
        ),
        Field(key="created", kind="datetime", label="Joined", read_only=True),
        Field(key="last_sign_in", kind="datetime", label="Last signed in", read_only=True),
    ),
    columns=(
        Column(key="email", under="name"),
        Column(key="created", minor=True),
        Column(key="last_sign_in"),
    ),
    view=Can(VIEW, _list),
    get=_get,
    edit=Can(MANAGE, _edit),
    delete=Can(MANAGE, _delete),
)
