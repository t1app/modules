"""The visitors service: profiles, identities and sessions, the same for every way to sign in
(`methods/`, each with its own rules); the doors are thin.

A finished sign-in method's Proof becomes an identity (method + subject), a visitor (by
the proof's email when it has one) and a session. A session's token is 32 random bytes
given to the browser once; only its SHA-256 is stored. Sessions last 30 days. A new visitor
with an email is told to the client book once it is made (`visitors.signed_up`,
contracts.happenings): it says nothing of emails, since signing up asks nothing of them."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterable
from datetime import timedelta
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from takeone_core.capabilities import Actor, require
from takeone_core.contracts import happenings
from takeone_core.contracts.visitors import visitors_removed
from takeone_core.rows import PER_PAGE, page_at, row_ids
from takeone_core.tenancy.context import current_tenant, tenant_context
from takeone_core.text import language_tag

from .capabilities import MANAGE, VIEW
from .errors import LANGUAGE_WRONG, NAME_TOO_LONG, Refused, VisitorMissing
from .models import Identity, Visitor, VisitorSession

if TYPE_CHECKING:
    from .methods.base import Proof

SIGNED_UP = "signed_up"  # the kind of happening it tells of (declaration.py)
SESSION_LIFETIME = timedelta(days=30)
TOUCH_EVERY = timedelta(hours=1)  # last_used is written at most this often
MAX_EMAIL = 254
MAX_TOKEN = 200  # longer than any token we give: not looked up
MAX_NAME = 100
MAX_ACCEPT = 500  # of an Accept-Language header, only so much is read
MAX_ACCEPT_PARTS = 20  # and of that, only its first languages

_validate_email = EmailValidator()


def normalise_email(raw) -> str | None:
    """`raw` stripped and lower-cased, or None when it isn't a valid email."""
    if not isinstance(raw, str):
        return None
    email = raw.strip().lower()
    if not email or len(email) > MAX_EMAIL:
        return None
    try:
        _validate_email(email)
    except ValidationError:
        return None
    return email


def sign_up_language(sent, accept_language) -> str:
    """A new visitor's language: that of the page they signed up on (`sent`, the page's
    `<html lang>`), else the first two-letter one of their browser's `Accept-Language`, else
    "". Both come from the browser, so are capped and checked (language_tag); of a long
    header, its first MAX_ACCEPT characters are read, without the language they cut."""
    if tag := language_tag(sent):
        return tag
    if not isinstance(accept_language, str):
        return ""
    if len(accept_language) > MAX_ACCEPT:
        accept_language = accept_language[:MAX_ACCEPT].rpartition(",")[0]
    for part in accept_language.split(",")[:MAX_ACCEPT_PARTS]:
        tag = language_tag(part.split(";")[0].strip())
        if len(tag) == 2:
            return tag
    return ""


def token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def sign_in(method: str, proof: Proof, *, language: str = "") -> tuple[Visitor, str]:
    """The visitor `proof` names (made on its first sign-in, with `language`, a tag of
    language_tag's) and a new session's raw token."""
    now = timezone.now()
    with transaction.atomic():
        identity = (
            Identity.objects.select_related("visitor")
            .filter(method=method, subject=proof.subject)
            .first()
        )
        made = None  # the new visitor's id, when it has an email
        if identity is not None:
            visitor = identity.visitor
        else:
            if proof.email:
                visitor, created = Visitor.objects.get_or_create(
                    email=proof.email, defaults={"language": language}
                )
                made = visitor.pk if created else None
            else:
                visitor = Visitor.objects.create(email=None, language=language)
            identity, _ = Identity.objects.get_or_create(
                method=method, subject=proof.subject, defaults={"visitor": visitor}
            )
            visitor = identity.visitor
        visitor.last_sign_in = now
        visitor.save(update_fields=["last_sign_in"])
        token = secrets.token_urlsafe(32)
        VisitorSession.objects.create(
            visitor=visitor,
            token_hash=token_hash(token),
            expires=now + SESSION_LIFETIME,
            last_used=now,
        )
        if made is not None and made == visitor.pk:
            _tell_signed_up(visitor)
    return visitor, token


def _tell_signed_up(visitor: Visitor) -> None:
    """Tell the client book of a new visitor once the sign-up commits, in the website's
    schema (the callback may run after the request has left it)."""
    told = happenings.Happening(
        kind=f"visitors.{SIGNED_UP}",
        email=visitor.email,
        name=visitor.name,
        at=visitor.created,
        key=str(visitor.pk),
        visitor=visitor.pk,
        language=visitor.language,
    )
    tenant = current_tenant()

    def tell():
        with tenant_context(tenant):
            happenings.record(told)

    transaction.on_commit(tell)


def visitor_for_token(raw: str | None) -> Visitor | None:
    """The visitor signed in by the token `raw`, or None (none, unknown or expired)."""
    if not isinstance(raw, str) or not raw or len(raw) > MAX_TOKEN:
        return None
    now = timezone.now()
    session = (
        VisitorSession.objects.select_related("visitor")
        .filter(token_hash=token_hash(raw), expires__gt=now)
        .first()
    )
    if session is None:
        return None
    if session.last_used < now - TOUCH_EVERY:
        VisitorSession.objects.filter(pk=session.pk).update(last_used=now)
    return session.visitor


def sign_out(raw: str | None) -> None:
    """End the session of the token `raw` (nothing if there is none)."""
    if isinstance(raw, str) and raw and len(raw) <= MAX_TOKEN:
        VisitorSession.objects.filter(token_hash=token_hash(raw)).delete()


def end_other_sessions(visitor: Visitor, token: str) -> None:
    """Sign the visitor out everywhere but in the browser that has `token`."""
    visitor.sessions.exclude(token_hash=token_hash(token)).delete()


def delete_visitor(visitor: Visitor) -> None:
    """The visitor's own "delete my profile": it, its identities and its sessions."""
    with transaction.atomic():
        Visitor.objects.filter(pk=visitor.pk).delete()
        visitors_removed.send(sender=Visitor, visitor_ids=(visitor.pk,))


def update_name(visitor: Visitor, name) -> Visitor:
    """Set the visitor's name (stripped; "" clears it; over 100 characters is refused)."""
    name = name.strip() if isinstance(name, str) else ""
    if len(name) > MAX_NAME:
        raise Refused("name_too_long", NAME_TOO_LONG)
    visitor.name = name
    visitor.save(update_fields=["name"])
    return visitor


def update_language(visitor: Visitor, raw) -> Visitor:
    """Set the visitor's language: a language tag, kept as its primary language; "" clears it
    (the website's own), and anything else is refused."""
    language = language_tag(raw)
    if raw != "" and not language:
        raise Refused("language_wrong", LANGUAGE_WRONG)
    visitor.language = language
    visitor.save(update_fields=["language"])
    return visitor


def change_language(actor: Actor, visitor_id: str, language: str | None) -> Visitor:
    """The owner changes a visitor's language (None or "" clears it)."""
    require(actor, MANAGE)
    visitor = Visitor.objects.filter(pk__in=row_ids([visitor_id])).select_for_update().first()
    if visitor is None:
        raise VisitorMissing()
    return update_language(visitor, language or "")


def list_visitors(
    actor: Actor, *, q: str = "", page: int = 1, per_page: int = PER_PAGE
) -> tuple[list[Visitor], int]:
    """One page of the website's visitors, the newest first, and how many there are; `q`: a part
    of an email or a name."""
    require(actor, VIEW)
    found = Visitor.objects.order_by("-created", "-pk")
    if q:
        found = found.filter(Q(email__icontains=q) | Q(name__icontains=q))
    total = found.count()
    return list(found[page_at(page, per_page, total=total).rows]), total


def get_visitor(actor: Actor, visitor_id: str) -> Visitor:
    require(actor, VIEW)
    visitor = Visitor.objects.filter(pk__in=row_ids([visitor_id])).first()
    if visitor is None:
        raise VisitorMissing()
    return visitor


def remove_visitors(actor: Actor, ids: Iterable[str]) -> int:
    """The owner deletes visitors: their identities and sessions go with them. How many there
    were; an id that names none is passed over."""
    require(actor, MANAGE)
    with transaction.atomic():
        found = Visitor.objects.filter(pk__in=row_ids(ids)).select_for_update()
        visitor_ids = tuple(found.values_list("pk", flat=True))
        Visitor.objects.filter(pk__in=visitor_ids).delete()
        if visitor_ids:
            visitors_removed.send(sender=Visitor, visitor_ids=visitor_ids)
    return len(visitor_ids)


def sweep() -> int:
    """Delete the current website's expired sessions; how many."""
    sessions, _ = VisitorSession.objects.filter(expires__lte=timezone.now()).delete()
    return sessions
