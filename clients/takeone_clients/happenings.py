"""Happenings from any module (takeone_core.contracts.happenings), kept in the client book: the
implementation registered in apps.ready, and `write`, the one path every happening takes, the
owner's Came in today too (service.came_in).

A happening finds its client by email, or makes one; fills the client's name, language and
visitor only where they are empty; raises what the client said of emails, never out of
`stopped` (consent.raise_emails), and a new client whose address stopped before starts
stopped (suppression.py); is kept once for its (kind, key); moves `last_seen`; and asks
the rules when they reach the client next (schedule.schedule_for). All of it in one
transaction; after the commit, a happening kept is told to whoever listens
(contracts.happenings.recorded: a marketing app). An address is never logged: only the kind."""

import dataclasses
import functools
import json
import logging
import re
from datetime import datetime

from django.db import connection, transaction
from django.utils import timezone
from takeone_core.contracts.happenings import Happening as Told
from takeone_core.contracts.happenings import Kind, Value, recorded
from takeone_core.contracts.modules import is_enabled

from .addresses import language_tag, normalise_email
from .consent import raise_emails
from .models import Client, Happening
from .schedule import schedule_for
from .suppression import stop_if_suppressed

logger = logging.getLogger("takeone.clients")

VISIT = "clients.visit"
ADDED = "clients.added"
KINDS = (
    Kind(
        "visit",
        "A client came in",
        values=(Value("service", "text", "Service"), Value("note", "text", "Note")),
    ),
    Kind("added", "A client was added"),
)

MAX_KIND = 80  # Happening.kind
MAX_KEY = 200  # Happening.key
MAX_NAME = 200  # Client.name
MAX_VALUES = 20
MAX_VALUE_KEY = 40
MAX_VALUE_TEXT = 500
_KIND = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")
# How a word on emails is kept as proof (CONSENT_HOW), by who tells it: an API key brings what it
# was told elsewhere; a module, in its own word (MODULE_HOW).
HOW = {"owner": "owner", "module": "module", "key": "import"}
# Where each module asks, by the module the kind names: the shop at its checkout, the visitors'
# accounts at sign-up. Another module's word is kept as "module".
MODULE_HOW = {"shop": "checkout", "visitors": "sign-up"}


def how_of(told: Told, by: str) -> str:
    """How `told`'s word on emails is kept as proof."""
    if by != "module":
        return HOW[by]
    return MODULE_HOW.get(told.kind.split(".", 1)[0], HOW["module"])


def _kind(told) -> str:
    """The kind as it may be logged."""
    kind = getattr(told, "kind", "")
    return kind if isinstance(kind, str) and _KIND.fullmatch(kind[:MAX_KIND]) else "?"


class Book:
    """The `HappeningsImpl`: records nothing while the module is off, and never raises."""

    def record(self, happening: Told) -> None:
        try:
            if is_enabled("clients"):
                write(happening, by="module")
        except Exception as error:
            logger.error(
                "clients.happening_failed kind=%s error=%s", _kind(happening), type(error).__name__
            )


def _values(raw) -> dict:
    """The plain values a rule may look at: at most MAX_VALUES, texts capped; anything else
    passed over."""
    if not hasattr(raw, "items"):
        return {}
    kept = {}
    for key, value in list(raw.items())[:MAX_VALUES]:
        if not isinstance(key, str) or not key or len(key) > MAX_VALUE_KEY:
            continue
        if isinstance(value, str):
            kept[key] = value[:MAX_VALUE_TEXT]
        elif value is None or isinstance(value, bool | int | float):
            kept[key] = value
    return kept


def _well_formed(told: Told) -> bool:
    kind, key, at = told.kind, told.key, told.at
    return (
        isinstance(kind, str)
        and len(kind) <= MAX_KIND
        and bool(_KIND.fullmatch(kind))
        and isinstance(key, str)
        and 0 < len(key) <= MAX_KEY
        and isinstance(at, datetime)
        and timezone.is_aware(at)
    )


def _insert(client: Client, told: Told, by: str, values: dict) -> Happening | None:
    """The happening, kept; None when one of its kind and key is there already."""
    quote = connection.ops.quote_name
    columns = ", ".join(quote(name) for name in ("client_id", "kind", "at", "key", "by", "values"))
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {quote(Happening._meta.db_table)} ({columns}) "  # noqa: S608
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb) "
            "ON CONFLICT (kind, key) DO NOTHING RETURNING id",
            [client.pk, told.kind, told.at, told.key, by, json.dumps(values)],
        )
        found = cursor.fetchone()
    if found is None:
        return None
    return Happening(
        pk=found[0], client=client, kind=told.kind, at=told.at, key=told.key, by=by, values=values
    )


def _name(raw) -> str:
    return " ".join(raw.split())[:MAX_NAME] if isinstance(raw, str) else ""


def write(told: Told, *, by: str) -> Happening | None:
    """Keep `told` for its client, `by` being who tells it (HAPPENING_BY). The happening kept;
    None when its address isn't one or it is malformed (logged, by kind) or it was kept before
    (the same kind and key count once). Raises what the database raises."""
    email = normalise_email(told.email)
    if email is None or not _well_formed(told):
        logger.warning("clients.happening_skipped kind=%s", _kind(told))
        return None
    name, language = _name(told.name), language_tag(told.language)
    visitor = told.visitor if type(told.visitor) is int else None
    with transaction.atomic():
        client, made = Client.objects.select_for_update().get_or_create(
            email=email,
            defaults={
                "name": name,
                "language": language,
                "visitor_id": visitor,
                "first_seen": min(told.at, timezone.now()),
            },
        )
        if made:
            stop_if_suppressed(client)
        happening = _insert(client, told, by, _values(told.values))
        if happening is None:  # told before: it changes nothing again
            return None
        changed = []
        for field, value in (("name", name), ("language", language), ("visitor_id", visitor)):
            if value and not getattr(client, field):
                setattr(client, field, value)
                changed.append(field)
        raise_emails(client, told.emails, how_of(told, by))
        if client.last_seen is None or told.at > client.last_seen:
            client.last_seen = told.at
            changed.append("last_seen")
        if changed:
            client.save(update_fields=changed)
        schedule_for(client, happening)
        kept = dataclasses.replace(told, email=email, values=happening.values)
        transaction.on_commit(functools.partial(_tell, kept))
    return happening


def _tell(told: Told) -> None:
    for _receiver, answer in recorded.send_robust(sender=Book, happening=told):
        if isinstance(answer, Exception):
            logger.error(
                "clients.happening_listener_failed kind=%s error=%s",
                _kind(told),
                type(answer).__name__,
            )
