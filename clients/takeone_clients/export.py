"""The module's data as tables (takeone_core.contracts.exports): the client book, with the
owner's own fields as its last columns, what happened with each client, the proof of their
consent, what was sent, the owner's fields themselves (their kind and choices), and the owner's
rules and footers. `Due` isn't in it: it is worked out
again from the rules and the happenings."""

import json

from takeone_core.contracts.exports import IN_REQUEST_MAX, Column, Export, Table, page

from .capabilities import VIEW
from .models import Client, ConsentChange, FieldDef, Footer, Happening, Rule, Sent

CLIENTS_TABLE = "clients"  # content.py's content types
SENT_TABLE = "sent"

CLIENTS = (
    Column("email", "email", "text"),
    Column("name", "name", "text"),
    Column("first_name", "first_name", "text"),
    Column("language", "language", "text"),
    Column("emails", "emails", "text"),
    Column("tags", "tags", "list"),
    Column("notes", "notes", "text"),
    Column("first_seen", "first_seen", "datetime"),
    Column("last_seen", "last_seen", "datetime"),
    Column("refusals", "refusals", "number"),
    Column("visitor", "visitor", "number"),
)
HAPPENINGS = (
    Column("email", "email", "text"),
    Column("kind", "kind", "text"),
    Column("at", "at", "datetime"),
    Column("by", "by", "text"),
    Column("values", "values", "list"),
)
CONSENT_CHANGES = (
    Column("email", "email", "text"),
    Column("at", "at", "datetime"),
    Column("before", "before", "text"),
    Column("after", "after", "text"),
    Column("how", "how", "text"),
)
SENT = (
    Column("email", "email", "text"),
    Column("rule", "rule", "text"),
    Column("at", "at", "datetime"),
    Column("language", "language", "text"),
    Column("subject", "subject", "text"),
    Column("result", "result", "text"),
)
RULES = (
    Column("name", "name", "text"),
    Column("on", "on", "bool"),
    Column("counts_from", "counts_from", "datetime"),
    Column("changed", "changed", "datetime"),
    Column("blocks", "blocks", "text"),
)
FOOTERS = (Column("language", "language", "text"), Column("text", "text", "text"))
FIELDS = (
    Column("key", "key", "text"),
    Column("label", "label", "text"),
    Column("kind", "kind", "text"),
    Column("choices", "choices", "list"),
    Column("position", "position", "number"),
)


def _field_key(key: str) -> str:
    return f"field.{key}"


def _field_columns() -> tuple[Column, ...]:
    """The owner's fields, in their order, each as text: a value kept from before a field's
    kind changed is still written as it is."""
    return tuple(
        Column(_field_key(f.key), f.label, "text")
        for f in FieldDef.objects.order_by("position", "pk")
    )


def _text(value) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _clients(after):
    found, after = page(Client.objects.all(), after, "pk")
    rows = []
    for c in found:
        row = {col.key: getattr(c, col.key) for col in CLIENTS if col.key != "visitor"}
        row["visitor"] = c.visitor_id
        for key, value in (c.fields if isinstance(c.fields, dict) else {}).items():
            row[_field_key(key)] = _text(value)
        rows.append(row)
    return rows, after


def _happenings(after):
    found, after = page(Happening.objects.select_related("client"), after, "pk")
    return [
        {
            "email": h.client.email,
            "kind": h.kind,
            "at": h.at,
            "by": h.by,
            "values": [f"{k}: {_text(v) or ''}" for k, v in sorted((h.values or {}).items())],
        }
        for h in found
    ], after


def _consent_changes(after):
    found, after = page(ConsentChange.objects.select_related("client"), after, "pk")
    return [
        {"email": c.client.email, "at": c.at, "before": c.before, "after": c.after, "how": c.how}
        for c in found
    ], after


def _sent(after):
    found, after = page(Sent.objects.select_related("client"), after, "pk")
    return [
        {
            "email": s.client.email,
            "rule": s.rule_name,
            "at": s.at,
            "language": s.language,
            "subject": s.subject,
            "result": s.result,
        }
        for s in found
    ], after


def _rules(after):
    found, after = page(Rule.objects.all(), after, "pk")
    return [
        {
            "name": r.name,
            "on": r.on,
            "counts_from": r.counts_from,
            "changed": r.changed,
            "blocks": json.dumps(r.blocks, ensure_ascii=False),
        }
        for r in found
    ], after


def _fields(after):
    found, after = page(FieldDef.objects.all(), after, "pk")
    return [
        {
            "key": f.key,
            "label": f.label,
            "kind": f.kind,
            "choices": [c for c in f.choices if isinstance(c, str)]
            if isinstance(f.choices, list)
            else [],
            "position": f.position,
        }
        for f in found
    ], after


def _footers(after):
    found, after = page(Footer.objects.all(), after, "language")
    return [{"language": f.language, "text": f.text} for f in found], after


def _large(model):
    return lambda: model.objects.count() > IN_REQUEST_MAX


def tables() -> Export:
    return Export(
        capability=VIEW,
        tables=(
            Table(
                CLIENTS_TABLE,
                "Clients",
                CLIENTS,
                _clients,
                large=_large(Client),
                models=("Client",),
                more=_field_columns,
            ),
            Table(
                "happenings",
                "Happenings",
                HAPPENINGS,
                _happenings,
                large=_large(Happening),
                models=("Happening",),
                unlisted="The history of each client: shown with the client, not a list of "
                "its own.",
            ),
            Table(
                "consent_changes",
                "Consent changes",
                CONSENT_CHANGES,
                _consent_changes,
                large=_large(ConsentChange),
                models=("ConsentChange",),
                unlisted="The proof of each client's consent: kept, never changed by hand.",
            ),
            Table(
                SENT_TABLE,
                "Sent",
                SENT,
                _sent,
                large=_large(Sent),
                models=("Sent",),
            ),
            Table(
                "rules",
                "Rules",
                RULES,
                _rules,
                large=_large(Rule),
                models=("Rule",),
                unlisted="How the module behaves: in Settings, which the AI changes.",
            ),
            Table(
                "fields",
                "Fields",
                FIELDS,
                _fields,
                large=_large(FieldDef),
                models=("FieldDef",),
                unlisted="The owner's own fields of a client, which the AI adds: each is a "
                "column of the clients.",
            ),
            Table(
                "footers",
                "Footers",
                FOOTERS,
                _footers,
                large=_large(Footer),
                models=("Footer",),
                unlisted="How the module behaves: the AI writes them.",
            ),
        ),
        private={
            "Due": "When a rule reaches a client next: worked out again from the rules.",
            "Suppression": "Digests of the addresses that stopped the emails, kept after their "
            "client was deleted: they name nobody.",
            "SuppressionSecret": "The key of those digests and of the links to stop: a secret.",
            "Erased": "Digests of the addresses whose clients were deleted: they name nobody.",
            "Switched": "When the module was last switched off and on again: the sweep's.",
        },
    )
