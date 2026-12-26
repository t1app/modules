"""The client book: every rule of the business, for the panel (content.py), the AI's tools and
the API alike. Each function checks the capability first, then that the module is on.

What a client said of emails is changed only through consent.py, which keeps the proof; a
happening, Came in today among them, only through happenings.write."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.db.models import CharField, Count, F, Func, Q
from django.utils import timezone
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.happenings import Happening as Told
from takeone_core.contracts.modules import require_enabled
from takeone_core.contracts.modules import values as settings_of
from takeone_core.contracts.platform import site_details
from takeone_core.rows import PER_PAGE, page_at
from takeone_core.tenancy.context import current_tenant
from takeone_core.text import is_one_line

from . import errors
from .addresses import language_tag, normalise_email
from .capabilities import MANAGE, RULES, VIEW
from .consent import STATES, raise_emails, set_emails
from .errors import ClientMissing, Refused
from .happenings import ADDED, HOW, VISIT, write
from .models import FIELD_KINDS, MAY_EMAIL, Client, FieldDef, Footer, Happening, Rule, Sent
from .suppression import erase, remember, stop_if_suppressed

__all__ = [
    "came_in",
    "delete_clients",
    "get_client",
    "import_clients",
    "list_clients",
    "overview",
    "save_client",
    "save_fields",
    "save_footers",
    "set_emails",
]

MAX_NAME = 200
MAX_FIRST_NAME = 100
MAX_TAGS = 20
MAX_TAG = 40
MAX_NOTES = 5000
MAX_TEXT = 500  # an owner's text field
MAX_NOTE = 500  # Came in today's note
MAX_SERVICE = 100  # Came in today's service, in the panel's input too
TAGS_SHOWN = 200  # the tags the list's filter offers
QUIET_DAYS = (30, 90, 180)
HISTORY = 50  # the happenings shown with a client
# The keys of a client's own fields: an owner's field of one of these isn't shown.
BUILT_IN = frozenset(
    {"email", "name", "first_name", "language", "emails", "tags", "notes"}
    | {"first_seen", "last_seen", "history", "id", "currency"}
)


def _by(actor: Actor) -> str:
    """Who tells a happening of the owner's side (HAPPENING_BY): a person, the AI for one, or an
    API key."""
    return "key" if actor.kind == "key" else "owner"


def _module_on(actor: Actor, capability: str) -> None:
    require(actor, capability)
    require_enabled("clients")


# --- reading ----------------------------------------------------------------------------------


def owner_fields() -> list[FieldDef]:
    """The owner's own fields, in their order; those whose key is one of a client's own left
    out."""
    return [f for f in FieldDef.objects.order_by("position", "pk") if f.key not in BUILT_IN]


def tags_in_use() -> list[str]:
    """The tags the website's clients have, in alphabetical order (at most TAGS_SHOWN)."""
    tag = Func(F("tags"), function="jsonb_array_elements_text", output_field=CharField())
    found = Client.objects.annotate(tag=tag).values_list("tag", flat=True)
    return list(found.distinct().order_by("tag")[:TAGS_SHOWN])


def list_clients(
    actor: Actor,
    *,
    q: str = "",
    tag: str = "",
    emails: str = "",
    quiet: int = 0,
    page: int = 1,
    per_page: int = PER_PAGE,
) -> tuple[list[Client], int]:
    """One page of the clients, the most recently seen first, and how many there are. `q`: a
    part of an email or a name; `tag`: one of theirs; `emails`: what they said of emails;
    `quiet`: not seen for that many days (counted from when they were added, if never)."""
    require(actor, VIEW)
    found = Client.objects.all()
    if q:
        found = found.filter(Q(email__icontains=q) | Q(name__icontains=q))
    if tag:
        found = found.filter(tags__contains=[tag])
    if emails:
        found = found.filter(emails=emails)
    if quiet:
        before = timezone.now() - timedelta(days=quiet)
        found = found.filter(Q(last_seen__lt=before) | Q(last_seen=None, first_seen__lt=before))
    total = found.count()
    found = found.order_by(F("last_seen").desc(nulls_last=True), "-pk")
    return list(found[page_at(page, per_page, total=total).rows]), total


def get_client(actor: Actor, client_id: int) -> Client:
    require(actor, VIEW)
    client = Client.objects.filter(pk=client_id).first()
    if client is None:
        raise ClientMissing()
    return client


def history(client: Client) -> list[Happening]:
    """What happened with `client`, the newest first (the last HISTORY)."""
    return list(client.happenings.order_by("-at", "-pk")[:HISTORY])


def list_sent(
    actor: Actor, *, rule: int | None = None, page: int = 1, per_page: int = PER_PAGE
) -> tuple[list[Sent], int]:
    """One page of what the rules sent, the newest first; `rule`: by one rule only."""
    require(actor, VIEW)
    found = Sent.objects.select_related("client")
    if rule is not None:
        found = found.filter(rule_id=rule)
    total = found.count()
    found = found.order_by("-at", "-pk")
    return list(found[page_at(page, per_page, total=total).rows]), total


def get_sent(actor: Actor, sent_id: int) -> Sent:
    require(actor, VIEW)
    sent = Sent.objects.select_related("client").filter(pk=sent_id).first()
    if sent is None:
        raise Refused("not_found", "There's no such email.")
    return sent


# --- changing ---------------------------------------------------------------------------------


def _line(value, most: int) -> str | None:
    """`value` as one stripped line of at most `most` characters ("" for none), or None when it
    isn't one."""
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if len(value) <= most and is_one_line(value) else None


def _tags(value) -> list[str] | None:
    if value is None:
        return []
    if not isinstance(value, list | tuple) or not all(isinstance(t, str) for t in value):
        return None
    tags = list(dict.fromkeys(t.strip() for t in value if t.strip()))
    if len(tags) > MAX_TAGS or not all(len(t) <= MAX_TAG and is_one_line(t) for t in tags):
        return None
    return tags


EMPTIED = object()  # an owner's field emptied: its value goes


def field_value(field: FieldDef, value):
    """What `field` keeps of `value`: EMPTIED when it is emptied, None when it doesn't fit."""
    if value is None or value == "":
        return EMPTIED
    match field.kind:
        case "text":
            return _line(value, MAX_TEXT) or None
        case "number":
            return value if type(value) is int else None
        case "date":
            try:
                return date.fromisoformat(value).isoformat() if len(value) == 10 else None
            except (TypeError, ValueError):
                return None
        case "bool":
            return value if isinstance(value, bool) else None
        case "choice":
            words = field.choices if isinstance(field.choices, list) else []
            return value if isinstance(value, str) and value in words else None
    return None


def _given(data: dict, adding: bool) -> tuple[dict, dict, dict[str, str]]:
    """What `data` sets of a client's own fields, of the owner's fields, and why each place that
    doesn't fit doesn't."""
    if not isinstance(data, dict):
        raise Refused("invalid", errors.NOT_VALID)
    defs = {f.key: f for f in owner_fields()}
    own, theirs, wrong = {}, {}, {}
    for key, value in data.items():
        if key == "email":
            email = normalise_email(value)
            if email is None and (adding or value):
                wrong[key] = errors.EMAIL_WRONG
            own[key] = email
        elif key in ("name", "first_name"):
            most = MAX_NAME if key == "name" else MAX_FIRST_NAME
            own[key] = _line(value, most)
            if own[key] is None:
                wrong[key] = errors.NAME_WRONG.format(max=most)
        elif key == "language":
            tag = language_tag(value) if value else ""
            if value and not tag:
                wrong[key] = errors.LANGUAGE_WRONG
            own[key] = tag
        elif key == "emails":
            if value not in STATES:
                wrong[key] = errors.EMAILS_WRONG
            own[key] = value
        elif key == "tags":
            own[key] = _tags(value)
            if own[key] is None:
                wrong[key] = errors.TAGS_WRONG.format(max=MAX_TAGS, length=MAX_TAG)
        elif key == "notes":
            own[key] = "" if value is None else value
            if not isinstance(own[key], str) or len(own[key]) > MAX_NOTES:
                wrong[key] = errors.NOTES_WRONG.format(max=MAX_NOTES)
        elif key in defs:
            kept = field_value(defs[key], value)
            if kept is None:
                wrong[key] = errors.FIELD_WRONG[defs[key].kind].format(max=MAX_TEXT)
            theirs[key] = kept
        else:
            wrong[key] = errors.UNKNOWN_FIELD
    if adding and "email" not in data:
        wrong["email"] = errors.EMAIL_WRONG
    return own, theirs, wrong


def _also(wrong: dict[str, str], key: str, note: str) -> None:
    """Name `note` at `key`, after what is said there already: a place refused for two reasons
    keeps both."""
    there = wrong.get(key)
    wrong[key] = note if not there or there == note else f"{there} {note}"


def save_client(
    actor: Actor,
    data: dict,
    *,
    client_id: int | None = None,
    how: str | None = None,
    record_added: bool = True,
    dates_later: list[Client] | None = None,
) -> Client:
    """Add a client, or change the one `client_id` names, with `data`: a client's fields by
    their keys, the owner's fields among them (None or "" empties one). A new client's address
    is required, and it can't be changed after. What they said of emails is the owner's word
    (consent.set_emails, how "owner", or "import" for an API key or an imported list, `how`): a
    stopped client stays stopped, and a new one whose address stopped before starts stopped
    (suppression.py). Adding one records `clients.added`, unless `record_added` is False (an
    imported list: those clients weren't added today, so no rule on "added" reaches them). Every
    place that doesn't fit is named in one refusal. A client whose dates changed (a new one with
    one too) has their date rules' Due worked out anew, or, given `dates_later`, is put there for
    the caller to do it for many at once."""
    _module_on(actor, MANAGE)
    adding = client_id is None
    with transaction.atomic():
        client = None
        if not adding:
            client = Client.objects.select_for_update().filter(pk=client_id).first()
            if client is None:
                raise ClientMissing()
        own, theirs, wrong = _given(data, adding)
        if client is not None and own.get("email", client.email) != client.email:
            _also(wrong, "email", errors.EMAIL_FIXED)
        if client is not None and client.emails == "stopped":
            if own.get("emails", "stopped") != "stopped":
                _also(wrong, "emails", errors.STOPPED)
        if wrong:
            first = next(iter(wrong.values()))
            message = first if len(wrong) == 1 else errors.NOT_VALID
            raise Refused("invalid", message, wrong)
        emails = own.pop("emails", None)
        own.pop("email", None)
        if adding:
            client = _added(data["email"], own)
            if stop_if_suppressed(client):  # they stopped before: only they can say yes
                emails = None
        else:
            for key, value in own.items():
                setattr(client, key, value)
        fields = dict(client.fields) if isinstance(client.fields, dict) else {}
        for key, value in theirs.items():
            if value is EMPTIED:
                fields.pop(key, None)
            else:
                fields[key] = value
        before = client.fields if isinstance(client.fields, dict) else {}
        dated = {f.key for f in owner_fields() if f.kind == "date"} & set(theirs)
        moved = any(fields.get(key) != before.get(key) for key in dated)
        client.fields = fields
        client.save()
        if moved and dates_later is not None:
            dates_later.append(client)
        elif moved:  # a date changed, or a new client has one: its rules' Due are worked out
            from .schedule import dates_changed

            dates_changed(client)
        if emails is not None:
            set_emails(client, emails, how or HOW[_by(actor)])
        if adding and record_added:
            write(_told(ADDED, client), by=_by(actor))
            client.refresh_from_db()
    return client


def _added(raw_email: str, own: dict) -> Client:
    email = normalise_email(raw_email)
    try:
        with transaction.atomic():
            return Client.objects.create(email=email, **own)
    except IntegrityError:
        raise Refused("invalid", errors.EMAIL_TAKEN, {"email": errors.EMAIL_TAKEN}) from None


def _told(kind: str, client: Client, values: dict | None = None) -> Told:
    """A happening of the owner's: its key is new each time, so each one counts."""
    return Told(
        kind=kind, email=client.email, at=timezone.now(), key=uuid4().hex, values=values or {}
    )


def came_in(actor: Actor, client_id: int, note: str = "", service: str = "") -> Happening:
    """The owner's Came in today: the happening `clients.visit`, with the service and a note if
    given, through the path of every happening, so `last_seen` moves and the rules count it."""
    _module_on(actor, MANAGE)
    wrong = {}
    if not isinstance(note, str) or len(note.strip()) > MAX_NOTE:
        wrong["note"] = errors.NOTE_WRONG.format(max=MAX_NOTE)
    if (service := _line(service, MAX_SERVICE)) is None:
        wrong["service"] = errors.SERVICE_WRONG.format(max=MAX_SERVICE)
    if wrong:
        raise Refused("invalid", next(iter(wrong.values())), wrong)
    values = {key: value for key, value in (("service", service), ("note", note.strip())) if value}
    with transaction.atomic():
        client = Client.objects.select_for_update().filter(pk=client_id).first()
        if client is None:
            raise ClientMissing()
        happening = write(_told(VISIT, client, values), by=_by(actor))
    if happening is None:  # a stored address and a key of its own: it can't be
        raise RuntimeError("clients.visit was not recorded")
    return happening


def delete_clients(actor: Actor, ids: list[int]) -> int:
    """Delete clients with their history, consent changes, what was sent to them and when the
    rules reach them next. Of one who stopped the emails, a digest of the address is kept
    (suppression.py), so they stay stopped if added again. How many there were; an id that
    names none is passed over."""
    _module_on(actor, MANAGE)
    with transaction.atomic():
        found = list(Client.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
        for client in found:
            if client.emails == "stopped":
                remember(client.email)
        erase([client.email for client in found])  # and in a marketing app, after the commit
        Client.objects.filter(pk__in=[client.pk for client in found]).delete()
    return len(found)


# --- an imported list -------------------------------------------------------------------------

IMPORT_MAX = 500  # clients a call
CHAT_MAX = 20  # clients named in the chat a call: a longer list is a sheet
IMPORTED = ("email", "name", "first_name", "last_name", "language", "tags", "fields", "emails")
_DOTTED = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})\.?")
_SLASHED = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
ORDERS = ("day_first", "month_first")  # how a sheet's slashed dates are written


class LeftOut(ValueError):
    """A sheet's date that can't be read one way only: the client is saved without it, and
    `why` (no word of the cell) says so."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


def sheet_date(value, order: str | None = None):
    """A date as a sheet writes it, as ISO text for field_value: ISO (a spreadsheet's date cell
    comes as 1990-04-02T00:00:00, its day kept), 02.04.1990 (day first), or a slashed date:
    in `order` (ORDERS) when the sheet's is known, else as its numbers allow (25/12/1990 day
    first, 12/25/1990 month first). LeftOut for a date that reads two ways (04/02/1990 without
    an order), one that contradicts the order, and a time with a time zone, whose day depends
    on where it is read: never guessed. Anything else is given back as it is, for field_value
    to refuse."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if len(text) > 10 and text[10] in "T ":
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return value
        if moment.tzinfo is not None:
            raise LeftOut(errors.DATE_ZONED)
        return moment.date().isoformat()
    if found := _DOTTED.fullmatch(text):
        day, month, year = map(int, found.groups())
    elif found := _SLASHED.fullmatch(text):
        first, second, year = map(int, found.groups())
        if order == "day_first" or (order is None and first > 12):
            day, month = first, second
        elif order == "month_first" or (order is None and (second > 12 or first == second)):
            month, day = first, second
        else:
            raise LeftOut(errors.DATE_UNCLEAR)
        if order and month > 12 and day <= 12:
            raise LeftOut(errors.DATE_NOT_IN_ORDER.format(order=order.replace("_", " ")))
    else:
        return text
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return value


@dataclass(frozen=True)
class Imported:
    """What an import did: how many it added and changed, the ids in the order given, and of
    those, how many may not be emailed (nothing known) and how many stopped; `notes`, the
    clients saved without a date that couldn't be read one way only: (their place, from 0,
    "<key>: why")."""

    created: int
    updated: int
    ids: tuple[int, ...]
    nothing_known: int
    stopped: int
    notes: tuple[tuple[int, str], ...] = ()


SOURCES = ("sheet", "chat")  # where the clients of a save come from


def import_clients(
    actor: Actor, rows: list[dict], *, source: str = "sheet", dates: str | None = None
) -> Imported:
    """Add or change clients from a list the owner brought (part 10.1 of the design), each found
    by its address: `email`, `name` (else `first_name` and `last_name`), `first_name`,
    `language`, `tags` (added to a client's own), `fields` (the owner's, by key: a date as a
    sheet writes it, its slashed ones in the order `dates` says, sheet_date) and `emails`.
    All through save_client, in one transaction: a row that doesn't fit is refused as "Client
    <n> (item <n>): why", n counting from 1, and nothing is saved. No word of the row is in
    it (table_apply reads the pattern; a cell is the sheet's text, never the model's). Nobody
    imported from a sheet (`source` "sheet") is recorded as `clients.added`: an old list, not
    clients added today. Clients the owner names in the chat (`source` "chat") are added today:
    each new one records `clients.added`, and what is said of emails is the owner's word.

    What the list says of emails is kept as proof with how "import" ("owner" from the chat). A
    new client takes it, and
    nothing said is `none`; an existing one only rises (consent.raise_emails), so a list that
    says nothing changes nothing, and `stopped` always applies. A stopped client stays stopped,
    and an address that stopped before comes back stopped (suppression.py).

    A date that can't be read one way only leaves that field out, and the client is saved
    (Imported.notes). The date rules' Due of the clients whose dates changed are worked out
    once, together, at the end (schedule.dates_changed)."""
    from .schedule import dates_changed

    _module_on(actor, MANAGE)
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}, not {source!r}")
    if dates is not None and dates not in ORDERS:
        raise ValueError(f"dates must be one of {ORDERS}, not {dates!r}")
    if not isinstance(rows, list) or len(rows) > IMPORT_MAX:
        raise Refused("invalid", errors.TOO_MANY_CLIENTS.format(max=IMPORT_MAX))
    if source == "chat" and len(rows) > CHAT_MAX:  # each is added today: a rule may greet them
        raise Refused("invalid", errors.TOO_MANY_IN_CHAT.format(max=CHAT_MAX))
    created = updated = 0
    saved: list[Client] = []
    notes: list[tuple[int, str]] = []
    moved: list[Client] = []  # whose dates changed
    dated = {f.key for f in owner_fields() if f.kind == "date"}
    with transaction.atomic():
        for n, row in enumerate(rows, start=1):
            try:
                client, new, left = _import_one(actor, row, source, dated, dates, moved)
            except Refused as refused:
                text = errors.IMPORTED_WRONG.format(n=n, why=_places(refused))
                raise Refused(refused.code, text, refused.fields) from None
            created, updated = created + new, updated + (not new)
            saved.append(client)
            notes += [(n - 1, note) for note in left]
        dates_changed(*{client.pk: client for client in moved}.values())
    return Imported(
        created,
        updated,
        tuple(client.pk for client in saved),
        sum(client.emails == "none" for client in saved),
        sum(client.emails == "stopped" for client in saved),
        tuple(notes),
    )


def _places(refused: Refused) -> str:
    """A refusal with each place by its key, never the row's text: "birthday: why"."""
    if not refused.fields:
        return refused.message
    places = "; ".join(f"{str(k)[:40]}: {v}" for k, v in refused.fields.items())
    if len(refused.fields) == 1 and next(iter(refused.fields.values())) == refused.message:
        return places
    return f"{refused.message} {places}"


def _import_one(
    actor: Actor, row, source: str, dated: set[str], dates: str | None, moved: list[Client]
) -> tuple[Client, bool, list[str]]:
    """One row saved: the client, whether it is new, and the notes of the dates left out."""
    sheet = source == "sheet"
    how = HOW["key"] if sheet else HOW["owner"]
    if not isinstance(row, dict):
        raise Refused("invalid", errors.NOT_VALID)
    if unknown := sorted(str(k) for k in set(row) - set(IMPORTED)):
        raise Refused("invalid", errors.NOT_VALID, dict.fromkeys(unknown, errors.UNKNOWN_FIELD))
    given = {k: v for k, v in row.items() if k not in ("fields", "last_name", "emails")}
    if not given.get("name") and (row.get("first_name") or row.get("last_name")):
        parts = [row.get("first_name"), row.get("last_name")]
        if all(part is None or isinstance(part, str) for part in parts):
            given["name"] = " ".join(part.strip() for part in parts if part and part.strip())
    fields = row.get("fields") or {}
    if not isinstance(fields, dict) or set(fields) & BUILT_IN:
        raise Refused("invalid", errors.UNKNOWN_FIELD, {"fields": errors.UNKNOWN_FIELD})
    left = []
    for key, value in fields.items():
        try:
            given[key] = sheet_date(value, dates) if key in dated else value
        except LeftOut as out:
            left.append(f"{str(key)[:40]}: {errors.LEFT_OUT} {out.why}")
    said = row.get("emails") or ""
    if said and said not in STATES:
        raise Refused("invalid", errors.EMAILS_WRONG, {"emails": errors.EMAILS_WRONG})
    email = normalise_email(row.get("email"))
    found = Client.objects.select_for_update().filter(email=email).first() if email else None
    if found is None:
        if said:
            given["emails"] = said
        client = save_client(actor, given, how=how, record_added=not sheet, dates_later=moved)
        return client, True, left
    given.pop("email", None)
    if isinstance(given.get("tags"), list) and isinstance(found.tags, list):
        given["tags"] = [*found.tags, *given["tags"]]
    client = save_client(actor, given, client_id=found.pk, how=how, dates_later=moved)
    if said:
        raise_emails(client, said, how)
    return client, False, left


# --- the owner's fields, and the footers ------------------------------------------------------

FIELD_KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")
MAX_FIELDS = 50
MAX_LABEL = 80  # FieldDef.label
MAX_CHOICES = 50
MAX_CHOICE = 80
MAX_FOOTER = 500  # Footer.text
FOOTER_PLACEHOLDERS = frozenset({"name"})


def save_fields(actor: Actor, fields: list[dict], *, add_only: bool = False) -> list[FieldDef]:
    """Add the owner's own fields of a client, or change one's label and choices: each `key`,
    `label`, `kind` and `choices` (a choice field's words). A field's kind never changes, so
    the values kept stay readable, and no label is a placeholder the emails have already. New
    ones go after the others. Every wrong place is named, at `fields.<i>.<part>`. With
    `add_only` (the importer's), a key there is already is refused: it only adds."""
    from .rules import PLACEHOLDERS, known_kinds

    require(actor, RULES)
    require_enabled("clients")
    kinds = {value for value, _ in FIELD_KINDS}
    taken = set(PLACEHOLDERS) | {
        value.label.lower() for kind in known_kinds().values() for value in kind.values
    }
    with transaction.atomic():
        existing = {f.key: f for f in FieldDef.objects.select_for_update().order_by("pk")}
        labels = {f.label.lower(): f.key for f in existing.values()}
        wrong: dict[str, str] = {}
        clean = []
        for i, given in enumerate(fields if isinstance(fields, list) else [None]):
            here = f"fields.{i}"
            given = given if isinstance(given, dict) else {}
            key, kind = given.get("key"), given.get("kind")
            label = _line(given.get("label"), MAX_LABEL)
            choices = given.get("choices") or []
            if not isinstance(key, str) or not FIELD_KEY.fullmatch(key) or key in BUILT_IN:
                wrong[f"{here}.key"] = errors.FIELD_KEY_WRONG
                key = None
            elif add_only and key in existing:
                wrong[f"{here}.key"] = errors.FIELD_THERE
            if not label:
                wrong[f"{here}.label"] = errors.FIELD_LABEL_WRONG.format(max=MAX_LABEL)
            elif label.lower() in taken or labels.get(label.lower(), key) != key:
                wrong[f"{here}.label"] = errors.FIELD_LABEL_TAKEN
            else:
                labels[label.lower()] = key
            if kind not in kinds:
                wrong[f"{here}.kind"] = errors.FIELD_KIND_WRONG
            elif key in existing and existing[key].kind != kind:
                wrong[f"{here}.kind"] = errors.FIELD_KIND_FIXED
            if kind == "choice" and not _choices(choices):
                wrong[f"{here}.choices"] = errors.FIELD_CHOICES_WRONG.format(
                    max=MAX_CHOICES, length=MAX_CHOICE
                )
            elif kind != "choice" and choices:
                wrong[f"{here}.choices"] = errors.FIELD_NO_CHOICES
            clean.append((key, label, kind, choices))
        if len(existing) + len({key for key, *_ in clean if key not in existing}) > MAX_FIELDS:
            wrong["fields"] = errors.TOO_MANY_FIELDS.format(max=MAX_FIELDS)
        if wrong:
            raise Refused("invalid", errors.FIELDS_INVALID, wrong)
        position = max((f.position for f in existing.values()), default=-1) + 1
        saved = []
        for key, label, kind, choices in clean:
            field = existing.get(key)
            if field is None:
                field = existing[key] = FieldDef(key=key, kind=kind, position=position)
                position += 1
            field.label = label
            field.choices = [_line(c, MAX_CHOICE) for c in choices]
            field.save()
            saved.append(field)
    return saved


def _choices(choices) -> bool:
    if not isinstance(choices, list) or not 1 <= len(choices) <= MAX_CHOICES:
        return False
    words = [_line(c, MAX_CHOICE) for c in choices]
    return all(words) and len(set(words)) == len(words)


def save_footers(actor: Actor, footers: dict[str, str]) -> list[str]:
    """The words before the link to stop, by language (`bg`), each one line with only the
    placeholder {name}; an empty one goes back to the default. The languages that have their
    own afterwards. Every wrong place is named, by its language."""
    from .rules import MAX_PART, _placeholders_fit

    require(actor, RULES)
    require_enabled("clients")
    wrong: dict[str, str] = {}
    clean = {}
    for language, text in (footers if isinstance(footers, dict) else {}).items():
        here = str(language)[:MAX_PART]
        if not isinstance(language, str) or language_tag(language) != language:
            wrong[here] = errors.FOOTER_LANGUAGE
        elif (words := _line(text, MAX_FOOTER)) is None:
            wrong[here] = errors.FOOTER_WRONG.format(max=MAX_FOOTER)
        elif _placeholders_fit(words, FOOTER_PLACEHOLDERS):
            wrong[here] = errors.FOOTER_PLACEHOLDER
        else:
            clean[language] = words
    if wrong:
        raise Refused("invalid", next(iter(wrong.values())), wrong)
    with transaction.atomic():
        for language, words in clean.items():
            if words:
                Footer.objects.update_or_create(language=language, defaults={"text": words})
            else:
                Footer.objects.filter(language=language).delete()
    return sorted(Footer.objects.values_list("language", flat=True))


# --- what the AI sets up from -----------------------------------------------------------------


def overview(actor: Actor) -> dict:
    """What a rule can be made of on this website, for the AI: the kinds of happenings with
    their values, the owner's fields, the placeholders, the clients' languages with how many
    speak each, the settings of languages, whether the website can send, and how many clients
    there are by what they said of emails. No client's address or notes."""
    from .languages import clients_languages
    from .rules import PLACEHOLDERS, known_kinds, website_language
    from .schedule import zone_of

    _module_on(actor, VIEW)
    tenant = current_tenant()
    # The working site's address and time zone (its newest saved version), which a rule needs
    # to be switched on; `published` apart: until then nothing is sent.
    details = site_details(tenant, newest=True) if tenant is not None else None
    live = site_details(tenant) if tenant is not None else None
    chosen = settings_of("clients")
    by_state = dict(
        Client.objects.values("emails").annotate(n=Count("pk")).values_list("emails", "n")
    )
    return {
        "kinds": [
            {
                "kind": name,
                "title": kind.title,
                "values": [{"key": v.key, "kind": v.kind, "label": v.label} for v in kind.values],
            }
            for name, kind in known_kinds().items()
        ],
        "fields": [
            {"key": f.key, "label": f.label, "kind": f.kind, "choices": list(f.choices or [])}
            for f in owner_fields()
        ],
        "placeholders": sorted(PLACEHOLDERS),
        "website": {
            "language": website_language(),
            "published": bool(details and details.published),
            "address": bool(details and details.address),
            "time_zone": bool(details and zone_of(details.time_zone)),
            # Published with both: what the sweep needs to send.
            "sends": bool(live and live.published and live.address and zone_of(live.time_zone)),
        },
        "translate": bool(chosen.get("translate")),
        "ticked_languages": list(chosen.get("languages") or []),
        "spoken": [
            {"language": tag, "name": label, "clients": n} for tag, label, n in clients_languages()
        ],
        "own_footers": sorted(Footer.objects.values_list("language", flat=True)),
        "clients": {
            "all": sum(by_state.values()),
            "may_be_emailed": sum(by_state.get(state, 0) for state in MAY_EMAIL),
            "nothing_known": by_state.get("none", 0),
            "stopped": by_state.get("stopped", 0),
        },
        "rules": Rule.objects.count(),
        # Who sends the follow-ups: "rules", or the title of the marketing app whose
        # automations do (the rules that email then send nothing); "" without an app.
        "follow_ups_from": _follow_ups_from(),
    }


def _follow_ups_from() -> str:
    from takeone_core.contracts import audience

    app = audience.follow_ups_app()
    if not app:
        return ""
    return app if audience.app_sends() else "rules"
