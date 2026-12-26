"""The clients' tools for the chat's AI (takeone_core.contracts.tools): thin tools over the
module's services (service.py, rules.py), acting as the AI for the person chatting
(`turn.actor`), never with more rights. Each service checks the capability and that the module
is on again; while it is off, the platform answers so before a tool runs. Refusals come back as
error results. Its skills (skills/follow-ups/, skills/import/) say how they are used.

- The tools are free, and the module runs no AI of its own: the AI writes the rules and their
  language versions while the owner chats, never at sending.
- **No address and no notes in an answer**: clients are shown by first name and counted. Only
  a refused row of an import is named, by its number in the call and its first name.
- A rule is saved off. `clients_rule_check` shows it as sentences and whom it would reach;
  `clients_rule_switch` switches it on, and reaches back only with `reach_back`, which the AI
  sets only after the owner said yes to that count.
- What the module stores (names, texts, labels) reaches the model only framed as data
  (takeone_core.prompt_data.framed).
- Every change runs inside `turn.guarded()`.
- What reaches clients at once is live (takeone_core.contracts.tools.require_live): switching on
  a rule that emails, reaching back, and changing such a rule while it is on. While the
  website's switch over the AI's live actions is off, the AI saves the rule off and the owner
  switches it on in Settings, Clients. So is choosing who sends the follow-ups while a marketing
  app is connected (`clients_follow_ups_from`): either way, what clients get changes at once."""

from __future__ import annotations

import json
from functools import cache
from typing import Annotated, Literal

from pydantic import Field, model_validator
from takeone_core.capabilities import Actor
from takeone_core.contracts.platform import site_details
from takeone_core.contracts.tools import Answer, StrictIn, Tool, Turn, ok, require_live
from takeone_core.prompt_data import framed
from takeone_core.rows import MAX_ID
from takeone_core.tenancy.context import current_tenant

from . import rules, service
from .models import Client, Rule
from .sentences import sentences

ID = Annotated[int, Field(strict=True, ge=1, le=MAX_ID)]
WORKING = "Working on your clients…"
EXAMPLES = 5  # clients a dry run names

_In = StrictIn  # no other fields, no coercion
DOTTED = "fields."  # an owner's field as a sheet's template names it
# How the owner does it while the AI may not act live (require_live).
OWNER_SWITCHES_ON = "they switch the rule on in Settings, Clients; it then doesn't reach back."
OWNER_FOOTERS = (
    "pause the rules that email first (clients_rule_switch, on false), then save the footers; "
    "they switch them on again in Settings, Clients."
)
OWNER_FOLLOW_UPS = "they choose who sends the follow-ups in Settings, Clients."
OWNER_CHANGES_ON = (
    "pause the rule first (clients_rule_switch, on false), then save the change; they switch "
    "it on again in Settings, Clients."
)


# --- the tools' inputs ------------------------------------------------------------------------


class Nothing(_In):
    pass


class FieldIn(_In):
    key: str = Field(
        max_length=40, description="Lower-case letters, digits and _: birthday, stylist."
    )
    label: str = Field(
        max_length=80,
        description="What the owner reads, and the placeholder in emails: {preferred stylist}.",
    )
    kind: Literal["text", "number", "date", "bool", "choice"] = Field(
        description="Never changes once the field is there."
    )
    choices: list[Annotated[str, Field(max_length=80)]] = Field(
        default_factory=list, max_length=50, description="A choice field's words; else []."
    )


class SaveFields(_In):
    fields: list[FieldIn] = Field(min_length=1, max_length=20)


class AddField(FieldIn):
    """One new field: the importer's, which only adds (no list, so table_apply never saves
    through it)."""


class CheckRule(_In):
    blocks: rules.Blocks


class SaveRule(_In):
    id: ID | None = Field(default=None, description="The rule to change; null makes a new one.")
    name: str = Field(max_length=rules.MAX_NAME, description="A short name the owner knows.")
    blocks: rules.Blocks


class SwitchRule(_In):
    id: ID
    on: bool
    reach_back: bool = Field(
        default=False,
        description="True only when the owner said yes to the count clients_rule_check gave "
        "for reaching back (reaching_back): the clients whose last visit is long ago are "
        "reached at once. Never without that yes.",
    )


class RuleId(_In):
    id: ID


Text = Annotated[str, Field(max_length=200)]


class ClientIn(_In):
    email: str = Field(max_length=254)
    name: str | None = Field(default=None, max_length=200, description="The whole name.")
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(
        default=None, max_length=100, description="Joined to first_name when there's no name."
    )
    language: str | None = Field(default=None, max_length=35, description="A tag: bg, de, en.")
    tags: list[Annotated[str, Field(max_length=40)]] | None = Field(
        default=None, max_length=20, description="Added to the client's own."
    )
    fields: dict[str, str | int | bool | None] | None = Field(
        default=None,
        description="The owner's fields by key; dates as 2026-04-02. A sheet's template may "
        'fill one as "fields.<key>" instead.',
    )
    emails: Literal["none", "client", "confirmed", "stopped"] | None = Field(
        default=None,
        description="Only what the list says, mapped as the skill clients-import says; leave "
        "it out when the list says nothing (a new client gets none).",
    )

    @model_validator(mode="before")
    @classmethod
    def _dotted(cls, given):
        """A sheet's template is flat (table_apply): its `fields.<key>` is the owner's field
        `<key>`, put into `fields` here."""
        if not isinstance(given, dict) or not any(str(k).startswith(DOTTED) for k in given):
            return given
        out = {k: v for k, v in given.items() if not str(k).startswith(DOTTED)}
        fields = out.get("fields") or {}
        if not isinstance(fields, dict):
            return given  # the check refuses it, as it is
        fields = dict(fields)
        for key, value in given.items():
            if str(key).startswith(DOTTED):
                name = str(key).removeprefix(DOTTED)
                if not name or name in fields:
                    raise ValueError(f"{key!s:.60}: give each of the owner's fields once")
                fields[name] = value
        out["fields"] = fields
        return out


class AddClients(_In):
    """The few clients the owner names in the chat (never a sheet's: the importer has only
    clients_save)."""

    clients: list[ClientIn] = Field(min_length=1, max_length=service.CHAT_MAX)


class SaveClients(_In):
    clients: list[ClientIn] = Field(min_length=1, max_length=service.IMPORT_MAX)
    dates: Literal["day_first", "month_first"] | None = Field(
        default=None,
        description="How the sheet writes its slashed dates (04/02/1990), only when its rows "
        "show it (a number over 12 first or second) or the owner said; else leave it out, and "
        "a date that reads both ways is left out of its client.",
    )


class SaveFooters(_In):
    footers: dict[Annotated[str, Field(max_length=10)], Annotated[str, Field(max_length=500)]] = (
        Field(
            min_length=1,
            max_length=rules.MAX_LANGUAGES,
            description='By language: {"bg": "…{name}…"}. "" goes back to the default.',
        )
    )


# --- running ----------------------------------------------------------------------------------


def _data(what: str, value) -> str:
    """`value` (the website's data) as JSON, framed as data for the model."""
    return framed(what, [("data", json.dumps(value, ensure_ascii=False, indent=1, default=str))])


def _first_name(client: Client) -> str:
    """How a dry run names a client: their first name, never their address."""
    words = (client.first_name or client.name).split()
    return words[0] if words else "(no name)"


def _reach(found: tuple[int, list[Client]]) -> dict:
    count, examples = found
    return {"count": count, "examples": [_first_name(c) for c in examples[:EXAMPLES]]}


def _rule(rule: Rule, *, blocks: bool) -> dict:
    shown = {
        "id": rule.pk,
        "name": rule.name,
        "on": rule.on,
        "sentences": [f"{s['block']}: {s['text']}" for s in sentences(rule)],
    }
    if blocks:
        shown["blocks"] = rule.blocks
    return shown


def _kinds(turn: Turn, data: Nothing, actor: Actor) -> Answer:
    return ok(_data("What this website's rules can be made of.", service.overview(actor)))


def _fields(turn: Turn, data: SaveFields, actor: Actor) -> Answer:
    with turn.guarded():
        saved = service.save_fields(actor, [f.model_dump() for f in data.fields])
    shown = [{"key": f.key, "label": f.label, "kind": f.kind, "choices": f.choices} for f in saved]
    return ok(_data(f"Saved {len(saved)} field{'s' if len(saved) != 1 else ''}.", shown))


def _add_field(turn: Turn, data: AddField, actor: Actor) -> Answer:
    with turn.guarded():
        [field] = service.save_fields(actor, [data.model_dump()], add_only=True)
    shown = {"key": field.key, "label": field.label, "kind": field.kind, "choices": field.choices}
    return ok(_data("Added the field.", shown))


def _rules(turn: Turn, data: Nothing, actor: Actor) -> Answer:
    found = rules.list_rules(actor)
    head = f"{len(found)} rule{'s' if len(found) != 1 else ''}."
    return ok(_data(head, [_rule(rule, blocks=True) for rule in found]))


def _check(turn: Turn, data: CheckRule, actor: Actor) -> Answer:
    run = rules.dry_run(actor, data.blocks.model_dump())
    shown = {
        "sentences": [
            f"{s['block']}: {s['text']}" for s in sentences(Rule(blocks=run.blocks.model_dump()))
        ],
        "would_reach": _reach(run.now),
    }
    if run.back is not None:
        shown["reaching_back"] = _reach(run.back)
    head = (
        "Not saved. The rule as sentences, and whom it would reach if switched on now: "
        "would_reach without reaching back"
        + (", reaching_back if the owner says yes to reaching back." if run.back else ".")
    )
    return ok(_data(head, shown))


def _emails(blocks) -> bool:
    """Whether a rule's blocks (as stored, or as given) send its clients an email."""
    do = blocks.get("do") if isinstance(blocks, dict) else None
    return any(isinstance(d, dict) and d.get("type") == "email" for d in do or ())


def _save(turn: Turn, data: SaveRule, actor: Actor) -> Answer:
    if data.id is not None:
        now = Rule.objects.filter(pk=data.id).first()
        if (
            now is not None
            and now.on
            and (_emails(now.blocks) or _emails(data.blocks.model_dump()))
        ):
            require_live(OWNER_CHANGES_ON)
    with turn.guarded():
        rule = rules.save_rule(actor, data.name, data.blocks.model_dump(), rule_id=data.id)
    shown = _rule(rule, blocks=False)
    missing = rules.missing_versions(rules.Blocks.model_validate(rule.blocks))
    if missing:
        shown["missing_languages"] = ", ".join(missing)
    head = "Saved" + (
        ", and still on." if rule.on else ", off: switch it on after the owner's yes."
    )
    if missing:
        head += " Its email has no version yet in the ticked languages of missing_languages."
    return ok(_data(head, shown))


def _switch(turn: Turn, data: SwitchRule, actor: Actor) -> Answer:
    if data.on:
        now = Rule.objects.filter(pk=data.id).first()
        if now is not None and _emails(now.blocks) and (not now.on or data.reach_back):
            require_live(OWNER_SWITCHES_ON)
    with turn.guarded():
        rule = rules.switch(actor, data.id, data.on, reach_back=data.reach_back)
    shown = {"id": rule.pk, "name": rule.name, "on": rule.on}
    if not rule.on:
        return ok(_data("Paused: what it would send waits until it is on again.", shown))
    shown["clients_due"] = due = rules.reached(rule)
    head = (
        f"On. {due} client{'s are' if due != 1 else ' is'} due for it now (clients_due), "
        "counted as clients_rule_check counts: for an email only those who may be emailed, "
        "and only those its Only if says yes to now; each is asked again when it is time."
    )
    tenant = current_tenant()
    if tenant is not None and not site_details(tenant).published:
        head += " The website isn't published yet: nothing is sent until it is."
    return ok(_data(head, shown))


class FollowUpsFrom(_In):
    sends: Literal["rules", "app"] = Field(
        description="rules: the rules here send the follow-ups; app: the connected marketing "
        "app's automations do, and the rules here that email are paused."
    )


def _follow_ups(turn: Turn, data: FollowUpsFrom, actor: Actor) -> Answer:
    from .settings_panels import choose_follow_ups

    require_live(OWNER_FOLLOW_UPS)
    with turn.guarded():
        sends = choose_follow_ups(actor, app_sends=data.sends == "app")
    if sends == "app":
        return ok(
            "Done: the marketing app's automations send the follow-ups now, and the rules "
            "here that email send nothing until the owner chooses the rules again."
        )
    return ok("Done: the rules here send the follow-ups again. The app's automations must be off.")


def _delete(turn: Turn, data: RuleId, actor: Actor) -> Answer:
    with turn.guarded():
        rules.delete_rule(actor, data.id)
    return ok("Deleted. What it sent stays in Sent.")


def _clients(turn: Turn, data: SaveClients, actor: Actor) -> Answer:
    return _saved(actor, turn, data.clients, "sheet", data.dates)


def _add(turn: Turn, data: AddClients, actor: Actor) -> Answer:
    return _saved(actor, turn, data.clients, "chat", None)


def _saved(actor: Actor, turn: Turn, clients: list, source: str, dates: str | None) -> Answer:
    rows = [c.model_dump(exclude_none=True) for c in clients]
    with turn.guarded():
        done = service.import_clients(actor, rows, source=source, dates=dates)
    text = (
        f"Saved: {done.created} new, {done.updated} changed. Of them, {done.nothing_known} may "
        f"not be emailed (nothing known of emails) and {done.stopped} stopped."
    )
    if done.notes:
        text += " Saved in part: " + "; ".join(f"Client {n + 1}: {why}" for n, why in done.notes)
    return ok(
        text,
        counts={
            "created": done.created,
            "updated": done.updated,
            "nothing_known": done.nothing_known,
            "stopped": done.stopped,
        },
        saved=tuple(str(pk) for pk in done.ids),
        notes=done.notes or None,
    )


def _footers(turn: Turn, data: SaveFooters, actor: Actor) -> Answer:
    # A footer is in every email of a rule that is on: changing it reaches clients at once.
    if any(_emails(rule.blocks) for rule in Rule.objects.filter(on=True)):
        require_live(OWNER_FOOTERS)
    with turn.guarded():
        own = service.save_footers(actor, data.footers)
    return ok(f"Saved. Languages with their own footer: {', '.join(own) or 'none'}.")


def _as_actor(run):
    """A runner `(turn, data, actor)` as a Tool's `run(turn, data)`."""
    return lambda turn, data: run(turn, data, turn.actor)


BLOCKS = (
    "blocks: when (happening of kinds; quiet: no happening of kinds for days; date: an owner's "
    "date field, yearly or once), wait (days, hours; negative days before a date), only_if, do "
    "(email: subject and text by language, the website's always; tag add; untag remove; "
    "tell_owner), as the skill clients-follow-ups says."
)


@cache
def tools() -> list[Tool]:
    """The clients' tools, in a fixed order (the prompt cache holds for each on/off state)."""
    return [
        Tool(
            "clients_kinds",
            "What rules can be made of here: the kinds of happenings with their values, the "
            "owner's fields, the placeholders, the website's language and whether it can send "
            "(published, address, time zone, sends), the clients' languages with how many speak "
            "each, the language settings, and how many clients may be emailed. Free.",
            Nothing,
            run=_as_actor(_kinds),
            working=WORKING,
        ),
        Tool(
            "clients_fields_save",
            "Add the owner's own fields of a client (a birthday, a preferred stylist), or change "
            "a field's label or choices; up to 20 a call. Free.",
            SaveFields,
            strict=False,
            run=_as_actor(_fields),
            working=WORKING,
        ),
        Tool(
            "clients_field_add",
            "Add one new field of the owner's for a sheet's column; a field there already is "
            "refused (fill that one). Free.",
            AddField,
            strict=False,
            run=_as_actor(_add_field),
            working=WORKING,
        ),
        Tool(
            "clients_rules",
            "The rules, with their ids, whether each is on, their sentences and their blocks. "
            "Free.",
            Nothing,
            run=_as_actor(_rules),
            working=WORKING,
        ),
        Tool(
            "clients_rule_check",
            "Check a rule without saving it: its sentences, and how many clients it would reach "
            f"if switched on now, with up to {EXAMPLES} first names (would_reach), and for a "
            "quiet rule how many if it reached back (reaching_back). Sends nothing. "
            + BLOCKS
            + " Free.",
            CheckRule,
            strict=False,
            run=_as_actor(_check),
            working=WORKING,
        ),
        Tool(
            "clients_rule_save",
            "Make a rule (saved off) or change the one `id` names, after the owner said yes to "
            "its sentences and count. Answers its sentences. " + BLOCKS + " Free.",
            SaveRule,
            strict=False,
            run=_as_actor(_save),
            working=WORKING,
        ),
        Tool(
            "clients_rule_switch",
            "Switch a rule on or off. On, it counts what happens from now: it doesn't reach "
            "back, unless reach_back, which only the owner's yes to the count allows. Answers how "
            "many clients are due. Free.",
            SwitchRule,
            run=_as_actor(_switch),
            working=WORKING,
        ),
        Tool(
            "clients_rule_delete",
            "Delete a rule the owner named; what it sent stays. Free.",
            RuleId,
            run=_as_actor(_delete),
            working=WORKING,
        ),
        Tool(
            "clients_add",
            f"Add or change the few clients (at most {service.CHAT_MAX}) the owner names in the "
            "chat, found by email: they are added today, so a rule on a client added reaches "
            "them, and what is said of emails is the owner's word. A longer list is a sheet, for "
            "the importer. All or none, a refused one named as Client n. A stopped client stays "
            "stopped. Free.",
            AddClients,
            strict=False,
            run=_as_actor(_add),
            working=WORKING,
        ),
        Tool(
            "clients_save",
            f"Save an imported list's clients, found by email, up to {service.IMPORT_MAX} a "
            "call: nobody is recorded as added today. All or none, a refused one named as "
            "Client n. What the list says of emails only rises, and a stopped client stays "
            "stopped. Free.",
            SaveClients,
            strict=False,
            run=_as_actor(_clients),
            working=WORKING,
        ),
        Tool(
            "clients_follow_ups_from",
            "While a marketing app is connected (clients_kinds: follow_ups_from), choose who "
            "sends the follow-ups: the rules here, or the app's automations. Never both: with "
            "the app, the rules that email are paused. Only on the owner's clear word. Free.",
            FollowUpsFrom,
            run=_as_actor(_follow_ups),
            working=WORKING,
        ),
        Tool(
            "clients_footer_save",
            "The words before the link to stop, in each language the emails are written in; "
            "{name} is the business's name. Free.",
            SaveFooters,
            strict=False,
            run=_as_actor(_footers),
            working=WORKING,
        ),
    ]
