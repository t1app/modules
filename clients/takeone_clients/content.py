"""What the owner manages of the client book, in the panel and through the API
(takeone_core.contracts.content): the clients, with the owner's own fields and Came in today,
and what the rules sent. The rules of the business are in service.py.

The clients' content type is made at each call (`content_types`), inside the website: the
owner's fields (`FieldDef`) are its last fields, in their order. Asked outside a website, it has
none of them."""

from takeone_core.capabilities import Actor, require
from takeone_core.contracts.content import (
    Action,
    Can,
    Choice,
    Column,
    ContentType,
    Done,
    Field,
    Filter,
    ListQuery,
    Saved,
)
from takeone_core.contracts.happenings import kinds
from takeone_core.rows import row_ids
from takeone_core.tenancy.context import current_tenant

from . import export, service
from .capabilities import MANAGE, VIEW
from .errors import SUPPRESSED, ClientMissing
from .languages import NAMES, name
from .models import Client, FieldDef, Happening, Rule, Sent

CLIENT_MEANS = (
    "An existing client, who was told you may email them about similar services and can stop "
    "at any time."
)
EMAILS = (
    Choice("none", "Nothing known"),
    Choice("client", "An existing client", "info"),
    Choice("confirmed", "Said yes", "good"),
    Choice("stopped", "Stopped", "bad"),
)
QUIET = tuple(Choice(str(days), f"Not seen for {days} days") for days in service.QUIET_DAYS)
LANGUAGES = tuple(
    Choice(tag, english) for tag, english in sorted(NAMES.items(), key=lambda pair: pair[1])
)
RESULTS = (
    Choice("sent", "Sent", "good"),
    Choice("later", "To be tried again", "warn"),
    Choice("refused", "Refused by the mail server", "bad"),
    Choice("unknown", "Not known", "warn"),
    Choice("limit", "Over the day's limit", "warn"),
)
OWNER_KINDS = {"text": "text", "number": "number", "date": "date", "bool": "bool"}


def _id(item_id: str) -> int:
    """The row id an item's id writes; 0, which names none, when it writes none."""
    found = row_ids([item_id])
    return found[0] if found else 0


# --- the clients ------------------------------------------------------------------------------


def _owner_field(each: FieldDef) -> Field | None:
    """The owner's field as a field of the form; None when it can't be one (a malformed key, a
    choice without choices)."""
    try:
        if each.kind == "choice":
            words = each.choices if isinstance(each.choices, list) else []
            kept = dict.fromkeys(w for w in words if isinstance(w, str) and w)
            choices = tuple(Choice(word, word) for word in kept)
            return Field(key=each.key, kind="choice", label=each.label, choices=choices)
        if each.kind == "text":
            return Field(key=each.key, kind="text", label=each.label, max_length=service.MAX_TEXT)
        return Field(key=each.key, kind=OWNER_KINDS[each.kind], label=each.label)
    except (KeyError, ValueError):
        return None


def _owner_fields() -> tuple[tuple[FieldDef, Field], ...]:
    """The owner's fields of the current website, each with its field of the form. None on the
    platform, nor where the database may not be asked at all (tests read the descriptions while
    they are collected, before any website exists)."""
    try:
        if current_tenant() is None:
            return ()
    except RuntimeError:  # pytest-django's "Database access not allowed"
        return ()
    made = ((each, _owner_field(each)) for each in service.owner_fields())
    return tuple((each, field) for each, field in made if field is not None)


def _shown(each: FieldDef, value):
    """A value as its field shows it: one kept from before the field's kind changed shows none."""
    fits = service.field_value(each, value)
    return None if fits is service.EMPTIED else fits


def _titles() -> dict[str, str]:
    return {f"{module}.{kind.key}": kind.title for module, kind in kinds()}


def _happened(happening: Happening, titles: dict[str, str]) -> dict:
    values = happening.values if isinstance(happening.values, dict) else {}
    return {
        "id": str(happening.pk),
        "what": titles.get(happening.kind, happening.kind),
        "at": happening.at,
        "details": "; ".join(f"{v}" for v in values.values() if v not in (None, "")),
    }


def _listed(client: Client) -> dict:
    return {
        "id": str(client.pk),
        "email": client.email,
        "name": client.name,
        "emails": client.emails,
        "last_seen": client.last_seen,
        "tags": list(client.tags) if isinstance(client.tags, list) else [],
    }


def _whole(client: Client) -> dict:
    kept = client.fields if isinstance(client.fields, dict) else {}
    titles = _titles()
    return (
        _listed(client)
        | {
            "first_name": client.first_name,
            "language": client.language or None,
            "notes": client.notes,
            "first_seen": client.first_seen,
            "history": [_happened(h, titles) for h in service.history(client)],
        }
        | {each.key: _shown(each, kept.get(each.key)) for each, _ in _owner_fields()}
    )


def _list(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    found, total = service.list_clients(
        actor,
        q=query.q,
        tag=str(query.filters.get("tag", "")),
        emails=str(query.filters.get("emails", "")),
        quiet=int(query.filters.get("quiet", 0)),
        page=query.page,
        per_page=query.per_page,
    )
    return [_listed(client) for client in found], total


def _get(actor: Actor, item_id: str) -> dict:
    return _whole(service.get_client(actor, _id(item_id)))


def _add(actor: Actor, values: dict) -> Saved:
    client = service.save_client(actor, values)
    asked = values.get("emails") if isinstance(values, dict) else None
    stopped = client.emails == "stopped" and asked != "stopped"
    return Saved(_whole(client), notice=SUPPRESSED if stopped else "")


def _delete(actor: Actor, ids: list[str]) -> Done:
    return Done(service.delete_clients(actor, row_ids(ids)))


def _edit(actor: Actor, item_id: str, changes: dict) -> Saved:
    return Saved(_whole(service.save_client(actor, changes, client_id=_id(item_id))))


def _came_in(actor: Actor, ids: list[str], inputs: dict) -> Done:
    """Came in today, with the service and a note the owner may give, for each client chosen;
    of several, one that is gone is passed over."""
    require(actor, MANAGE)
    done = 0
    for client_id in sorted(row_ids(ids)):
        try:
            service.came_in(actor, client_id, note=inputs["note"], service=inputs["service"])
            done += 1
        except ClientMissing:
            if len(ids) == 1:
                raise
    return Done(done)


# What Came in today asks for: both may stay empty.
CAME_IN = (
    Field(key="service", kind="text", label="Service", max_length=service.MAX_SERVICE,
          help="What they came for, such as a haircut. A rule can look at it."),
    Field(key="note", kind="long", label="Note", max_length=service.MAX_NOTE),
)  # fmt: skip


def _tags() -> tuple[Choice, ...]:
    return tuple(Choice(tag, tag) for tag in service.tags_in_use())


def clients() -> ContentType:
    return ContentType(
        key="clients",
        one="client",
        many="Clients",
        title_field="email",
        table=export.CLIENTS_TABLE,
        empty="No clients yet. Add one, or send your list in the chat.",
        note="Deleting a client deletes their history too, and deletes them in your marketing "
        "app (Mailchimp, connected now or the next time), which then never brings them back. "
        "Of one who stopped your emails, a mark of the address stays, so they stay stopped if "
        "they come back.",
        search=True,
        fields=(
            Field(
                key="email",
                kind="text",
                label="Email",
                required=True,
                fixed=True,
                copy=True,
                mail=True,
                max_length=254,
            ),
            Field(key="name", kind="text", label="Name", max_length=service.MAX_NAME),
            Field(
                key="first_name",
                kind="text",
                label="First name",
                help="What your emails call them.",
                max_length=service.MAX_FIRST_NAME,
            ),
            Field(
                key="language",
                kind="choice",
                label="Language",
                help="What your emails to them are written in. Empty: your website's language.",
                choices=LANGUAGES,
            ),
            Field(
                key="emails",
                kind="choice",
                label="Emails",
                help=f"{CLIENT_MEANS} Once they stop, only they can say yes again.",
                choices=EMAILS,
                default="none",
            ),
            Field(key="tags", kind="tags", label="Tags", max_items=service.MAX_TAGS),
            Field(
                key="notes",
                kind="long",
                label="Notes",
                help="Yours only: never in an email.",
                max_length=service.MAX_NOTES,
            ),
            *(field for _, field in _owner_fields()),
            Field(
                key="history",
                kind="rows",
                label="History",
                one="happening",
                read_only=True,
                fields=(
                    Field(key="what", kind="text", label="What"),
                    Field(key="at", kind="datetime", label="When"),
                    Field(key="details", kind="text", label="Details"),
                ),
            ),
            Field(key="first_seen", kind="datetime", label="Added", read_only=True, aside=True),
            Field(key="last_seen", kind="datetime", label="Last seen", read_only=True, aside=True),
        ),
        columns=(
            Column(key="email", under="name"),
            Column(key="emails"),
            Column(key="tags", minor=True),
            Column(key="last_seen"),
        ),
        filters=(
            Filter(key="tag", label="Any tag", choices=_tags),
            Filter(key="emails", label="Any emails", choices=EMAILS),
            Filter(key="quiet", label="Seen any time", choices=QUIET),
        ),
        view=Can(VIEW, _list),
        get=_get,
        add=Can(MANAGE, _add),
        edit=Can(MANAGE, _edit),
        delete=Can(MANAGE, _delete),
        actions=(
            Action(
                key="came-in",
                label="Came in today",
                can=Can(MANAGE, _came_in),
                main=True,
                inputs=CAME_IN,
            ),
        ),
    )


# --- what was sent ----------------------------------------------------------------------------


def _sent(sent: Sent) -> dict:
    return {
        "id": str(sent.pk),
        # A rule without an email (a tag, a word to the owner) has no subject: its name instead.
        "subject": sent.subject or sent.rule_name,
        "client": sent.client.email,
        "rule": sent.rule_name,
        "at": sent.at,
        "language": name(sent.language) if sent.language else "",
        "result": sent.result or None,
    }


def _list_sent(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    rule = query.filters.get("by_rule")
    found, total = service.list_sent(
        actor,
        rule=_id(rule) if isinstance(rule, str) else None,
        page=query.page,
        per_page=query.per_page,
    )
    return [_sent(sent) for sent in found], total


def _get_sent(actor: Actor, item_id: str) -> dict:
    return _sent(service.get_sent(actor, _id(item_id)))


def _rules() -> tuple[Choice, ...]:
    return tuple(Choice(str(pk), title) for pk, title in Rule.objects.values_list("pk", "name"))


SENT = ContentType(
    key="sent",
    one="email sent",
    many="Sent",
    title_field="subject",
    table=export.SENT_TABLE,
    empty="Nothing was sent yet.",
    note="What your rules emailed, to whom and when.",
    fields=(
        Field(key="subject", kind="text", label="Subject", read_only=True),
        Field(key="client", kind="text", label="To", read_only=True, copy=True),
        Field(key="rule", kind="text", label="Rule", read_only=True),
        Field(key="at", kind="datetime", label="Sent", read_only=True, aside=True),
        Field(key="language", kind="text", label="Language", read_only=True, aside=True),
        Field(
            key="result", kind="choice", label="Result", choices=RESULTS, read_only=True, aside=True
        ),
    ),
    columns=(
        Column(key="subject", under="client"),
        Column(key="rule"),
        Column(key="result", minor=True),
        Column(key="at"),
    ),
    filters=(Filter(key="by_rule", label="Every rule", choices=_rules),),
    view=Can(VIEW, _list_sent),
    get=_get_sent,
)


def content_types() -> tuple[ContentType, ...]:
    return (clients(), SENT)
