"""A rule's blocks (docs/specs/2026-12-26-clients-and-follow-ups-design.md, parts 3 and 4):
When, Wait, Only if and Do, as data. `check` reads what was sent and refuses it whole, naming
every wrong place by its path ("do.0.text.bg"); the rule keeps what it answers
(`Blocks.model_dump()`) in `Rule.blocks`. `switch` pauses a rule or switches it on again.

What `check` holds a rule to, besides the form: the kinds of happenings are those the installed
modules declare (takeone_core.contracts.happenings.kinds), the fields the owner's own
(FieldDef); an email has a version in the website's language; and a text's placeholders are
only those of `placeholders()`: a placeholder is a lookup, never code."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal

from django.db import connection, transaction
from django.utils import timezone
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.happenings import Kind, kinds
from takeone_core.contracts.modules import require_enabled, values
from takeone_core.contracts.platform import site_details
from takeone_core.tenancy.context import current_tenant
from takeone_core.text import is_one_line
from takeone_core.themes.models import SiteTheme

from .addresses import language_tag
from .capabilities import RULES, VIEW
from .errors import Refused
from .models import Due, FieldDef, Rule

MAX_DAYS = 1095  # three years
MAX_BEFORE = 365  # a wait before a date
MAX_KINDS = 10
MAX_ONLY_IF = 10
MAX_DO = 3
MAX_SUBJECT = 150
MAX_TEXT = 5000
MAX_TELL = 500
MAX_TAG = 40  # as a client's tag (service.MAX_TAG)
MAX_LANGUAGES = 40
MAX_VALUE = 200  # a text an Only if compares with
MAX_PART = 40  # of a place named in a refusal

# The placeholders every text may hold; the owner's fields and the happening's values add theirs.
PLACEHOLDERS = frozenset({"first name", "name", "days since", "website"})
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")

RULE_INVALID = "This rule can't be saved as it is. Each wrong place is named."
RULE_MISSING = "There's no such rule."
NEEDS_DETAILS = (
    "A rule can't be switched on while the website has no business address or no time zone: "
    "every email ends with the address, and is sent only in the daytime there. Add them in "
    "the website's details."
)
# Added when the website isn't published yet either: what is missing is told apart from that.
NOT_PUBLISHED = " The website isn't published yet either: no email goes out until it is."
WRONG = {
    "missing": "This is needed.",
    "extra_forbidden": "This block has no such part.",
    "string_type": "Write a text.",
    "string_too_short": "Write something here.",
    "int_type": "Write a whole number.",
    "bool_type": "Choose yes or no.",
    "list_type": "Write a list.",
    "dict_type": "Write a text for each language.",
    "literal_error": "Choose one of: {expected}.",
}
NOT_A_BLOCK = "Choose a kind of block this place takes."
NO_SUCH_BLOCK = "A rule has only the blocks when, wait, only if and do."
UNKNOWN_KIND = "There's no such kind of happening on this website."
UNKNOWN_FIELD = "Your clients have no such field."
NOT_A_DATE_FIELD = "Choose one of your clients' date fields."
NOT_BEFORE = "Only a rule on a date can be sent before it."
NO_HAPPENING = "A rule on a date has no happening to look at."
UNKNOWN_VALUE = "The happenings this rule starts with carry no such value."
NO_VALUE_NEEDED = "Leave the value out: this only asks whether there is one."
OP_KIND = "Below and above compare numbers and dates only."
VALUE_KIND = {
    "text": f"Write a text of at most {MAX_VALUE} characters.",
    "choice": "Choose one of the field's choices.",
    "number": "Write a whole number.",
    "date": "Write a date, like 2026-04-02.",
    "bool": "Choose yes or no.",
}
NO_WEBSITE_LANGUAGE = "Write the email in the website's language too ({language})."
SAME_LANGUAGES = "Give the subject and the text in the same languages."
NOT_A_LANGUAGE = "Each version is named by its language, like en or bg."
ONE_LINE = "Write it on one line, of at most {max} characters."
TOO_MANY_LANGUAGES = f"At most {MAX_LANGUAGES} languages."
TAG_WRONG = f"Write a tag on one line, of at most {MAX_TAG} characters."
LONE_BRACE = "Braces only go around a placeholder, like {first name}."
DAYS_BEFORE = "A wait before a date is in whole days: leave the hours out."
ONE_EMAIL = "A rule sends one email: make a second rule for another."


def _placeholder_wrong(allowed: frozenset[str]) -> str:
    named = ", ".join("{" + p + "}" for p in sorted(allowed))
    return f"Only these placeholders can be used: {named}."


# --- the blocks -------------------------------------------------------------------------------


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


Kinds = Annotated[list[str], Field(min_length=1, max_length=MAX_KINDS)]
Days = Annotated[int, Field(ge=1, le=MAX_DAYS)]
Tag = Annotated[str, Field(min_length=1, max_length=MAX_TAG)]
Op = Literal["is", "is_not", "below", "above", "set", "unset"]
Compared = str | int | bool | None


class Happened(_Block):
    """A happening of one of `kinds`."""

    type: Literal["happening"]
    kinds: Kinds


class Quiet(_Block):
    """No happening of `kinds` for `days` since the last one (it implies "no newer")."""

    type: Literal["quiet"]
    kinds: Kinds
    days: Days


class OnDate(_Block):
    """A date field of the client's: every year, or once."""

    type: Literal["date"]
    field: str
    yearly: bool


class Wait(_Block):
    """How long after the When; before it (negative days) only for a date."""

    days: Annotated[int, Field(ge=-MAX_BEFORE, le=MAX_DAYS)] = 0
    hours: Annotated[int, Field(ge=0, le=23)] = 0


class TagIs(_Block):
    type: Literal["tag"]
    tag: Tag
    has: bool


class FieldIs(_Block):
    """An owner's field compares to `value`."""

    type: Literal["field"]
    field: str
    op: Op
    value: Compared = None


class ValueIs(_Block):
    """A value of the happening that started the rule compares to `value`."""

    type: Literal["value"]
    key: str
    op: Op
    value: Compared = None


class NoNewer(_Block):
    """No happening of `kinds` since the one that started the rule: checked when the wait is
    over."""

    type: Literal["no_newer"]
    kinds: Kinds


class NotWithin(_Block):
    """This rule hasn't reached them in `days`."""

    type: Literal["not_within"]
    days: Days


Versions = Annotated[dict[str, str], Field(min_length=1)]


class Email(_Block):
    """A subject and a plain text, a version for each language."""

    type: Literal["email"]
    subject: Versions
    text: Versions


class AddTag(_Block):
    type: Literal["tag"]
    add: Tag


class RemoveTag(_Block):
    type: Literal["untag"]
    remove: Tag


class TellOwner(_Block):
    type: Literal["tell_owner"]
    text: Annotated[str, Field(min_length=1, max_length=MAX_TELL)]


When = Annotated[Happened | Quiet | OnDate, Field(discriminator="type")]
OnlyIf = Annotated[TagIs | FieldIs | ValueIs | NoNewer | NotWithin, Field(discriminator="type")]
Do = Annotated[Email | AddTag | RemoveTag | TellOwner, Field(discriminator="type")]


class Blocks(_Block):
    when: When
    wait: Wait = Wait()
    only_if: Annotated[list[OnlyIf], Field(max_length=MAX_ONLY_IF)] = []
    do: Annotated[list[Do], Field(min_length=1, max_length=MAX_DO)]


WHEN = {"happening": Happened, "quiet": Quiet, "date": OnDate}
ONLY_IF = {
    "tag": TagIs,
    "field": FieldIs,
    "value": ValueIs,
    "no_newer": NoNewer,
    "not_within": NotWithin,
}
DO = {"email": Email, "tag": AddTag, "untag": RemoveTag, "tell_owner": TellOwner}


# --- what a rule may name ---------------------------------------------------------------------


def known_kinds() -> dict[str, Kind]:
    """Every kind the installed modules tell of, by its full name ("clients.visit")."""
    return {f"{module}.{kind.key}": kind for module, kind in kinds()}


def website_language() -> str:
    """The website's language: the published one, else the one it is being made in."""
    tenant = current_tenant()
    published = site_details(tenant).language if tenant is not None else ""
    return published or SiteTheme.objects.values_list("default_language", flat=True).first() or "en"


def placeholders(when_kinds: list[Kind], fields: list[FieldDef]) -> frozenset[str]:
    """What a text may hold in braces: the usual ones, the owner's fields and the values of the
    happenings the rule starts with, by their labels in lower case."""
    own = {f.label.lower() for f in fields}
    carried = {value.label.lower() for kind in when_kinds for value in kind.values}
    return PLACEHOLDERS | own | carried


def _placeholders_fit(text: str, allowed: frozenset[str]) -> str | None:
    """Why `text`'s braces don't fit, or None."""
    if any(found not in allowed for found in _PLACEHOLDER.findall(text)):
        return _placeholder_wrong(allowed)
    if "{" in _PLACEHOLDER.sub("", text) or "}" in _PLACEHOLDER.sub("", text):
        return LONE_BRACE
    return None


# --- checking ---------------------------------------------------------------------------------


def _message(error: dict) -> str:
    kind = error["type"]
    context = error.get("ctx") or {}
    if kind in ("greater_than_equal", "greater_than"):
        return f"Write at least {context.get('ge', context.get('gt'))}."
    if kind in ("less_than_equal", "less_than"):
        return f"Write at most {context.get('le', context.get('lt'))}."
    if kind == "string_too_long":
        return f"Write at most {context['max_length']} characters."
    if kind == "too_long":
        return f"At most {context['max_length']}."
    if kind == "too_short":
        return f"At least {context['min_length']}."
    return WRONG.get(kind, "This isn't right.").format(expected=context.get("expected", ""))


def _parse(models: dict[str, type[_Block]], raw, path: str, wrong: dict[str, str]):
    """`raw` as the block its `type` names, or None, with what is wrong in `wrong`."""
    kind = raw.get("type") if isinstance(raw, dict) else None
    model = models.get(kind) if isinstance(kind, str) else None
    if model is None:
        wrong[f"{path}.type" if isinstance(raw, dict) else path] = NOT_A_BLOCK
        return None
    return _validate(model, raw, path, wrong)


def _validate(model: type[_Block], raw, path: str, wrong: dict[str, str]):
    try:
        return model.model_validate(raw)
    except ValidationError as error:
        for each in error.errors():
            where = ".".join([path, *(str(part)[:MAX_PART] for part in each["loc"])])
            wrong.setdefault(where, _message(each))
        return None


def _list(raw, path: str, most: int, least: int, wrong: dict[str, str]) -> list:
    if not isinstance(raw, list):
        wrong[path] = WRONG["list_type"]
        return []
    if not least <= len(raw) <= most:
        wrong[path] = f"At least {least}, at most {most}." if least else f"At most {most}."
        return []
    return raw


def _compared(value, kind: str, choices: list, op: str) -> str | None:
    """Why `value` doesn't fit a field or value of `kind` for `op`, or None."""
    if op in ("set", "unset"):
        return NO_VALUE_NEEDED if value is not None else None
    if op in ("below", "above") and kind not in ("number", "date"):
        return OP_KIND
    if kind == "number":
        fits = isinstance(value, int) and not isinstance(value, bool)
    elif kind == "bool":
        fits = isinstance(value, bool)
    elif kind == "date":
        fits = isinstance(value, str) and len(value) == 10 and _is_date(value)
    elif kind == "choice":
        fits = isinstance(value, str) and isinstance(choices, list) and value in choices
    else:
        fits = isinstance(value, str) and 0 < len(value) <= MAX_VALUE and is_one_line(value)
    return None if fits else VALUE_KIND.get(kind, VALUE_KIND["text"])


def _is_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _versions(email: Email, path: str, language: str, allowed, wrong: dict[str, str]) -> None:
    if set(email.subject) != set(email.text):
        wrong[f"{path}.text"] = SAME_LANGUAGES
    if len(email.subject) > MAX_LANGUAGES or len(email.text) > MAX_LANGUAGES:
        wrong[f"{path}.subject"] = TOO_MANY_LANGUAGES
    elif language not in email.subject:
        wrong[f"{path}.subject"] = NO_WEBSITE_LANGUAGE.format(language=language)
    for part, most in (("subject", MAX_SUBJECT), ("text", MAX_TEXT)):
        for tag, text in list(getattr(email, part).items())[:MAX_LANGUAGES]:
            here = f"{path}.{part}.{tag[:MAX_PART]}"
            if language_tag(tag) != tag:
                wrong[here] = NOT_A_LANGUAGE
            elif not text.strip() or len(text) > most:
                wrong[here] = f"Write a text of at most {most} characters."
            elif part == "subject" and not is_one_line(text):
                wrong[here] = ONE_LINE.format(max=most)
            elif why := _placeholders_fit(text, allowed):
                wrong[here] = why


def check(blocks) -> Blocks:
    """`blocks` as a rule keeps them, or Refused("rule_invalid") naming every wrong place: an
    unknown kind or field, a placeholder that isn't one, an email without the website's
    language, and anything out of form."""
    wrong: dict[str, str] = {}
    if not isinstance(blocks, dict):
        raise Refused("rule_invalid", RULE_INVALID, {"when": WRONG["missing"]})
    for extra in sorted(set(blocks) - {"when", "wait", "only_if", "do"})[:MAX_KINDS]:
        wrong[str(extra)[:MAX_PART]] = NO_SUCH_BLOCK
    when = _parse(WHEN, blocks.get("when"), "when", wrong)
    wait = _validate(Wait, blocks.get("wait", {}), "wait", wrong)
    only_if = [
        _parse(ONLY_IF, raw, f"only_if.{i}", wrong)
        for i, raw in enumerate(_list(blocks.get("only_if", []), "only_if", MAX_ONLY_IF, 0, wrong))
    ]
    do = [
        _parse(DO, raw, f"do.{i}", wrong)
        for i, raw in enumerate(_list(blocks.get("do"), "do", MAX_DO, 1, wrong))
    ]

    known = known_kinds()
    fields = {f.key: f for f in _owner_fields()}
    when_kinds: list[Kind] = []
    if isinstance(when, Happened | Quiet):
        for i, kind in enumerate(when.kinds):
            if kind in known:
                when_kinds.append(known[kind])
            else:
                wrong[f"when.kinds.{i}"] = UNKNOWN_KIND
    elif isinstance(when, OnDate):
        field = fields.get(when.field)
        if field is None or field.kind != "date":
            wrong["when.field"] = NOT_A_DATE_FIELD
    if wait is not None and wait.days < 0 and when is not None and not isinstance(when, OnDate):
        wrong["wait.days"] = NOT_BEFORE
    elif wait is not None and wait.days < 0 and wait.hours:
        wrong["wait.hours"] = DAYS_BEFORE

    values = {value.key: value for kind in when_kinds for value in kind.values}
    for i, block in enumerate(only_if):
        here = f"only_if.{i}"
        if isinstance(block, TagIs):
            if (tag := _tag(block.tag)) is None:
                wrong[f"{here}.tag"] = TAG_WRONG
            else:
                only_if[i] = block.model_copy(update={"tag": tag})
        elif isinstance(block, FieldIs):
            field = fields.get(block.field)
            if field is None:
                wrong[f"{here}.field"] = UNKNOWN_FIELD
            elif why := _compared(block.value, field.kind, field.choices, block.op):
                wrong[f"{here}.value" if why != OP_KIND else f"{here}.op"] = why
        elif isinstance(block, ValueIs):
            value = values.get(block.key)
            if isinstance(when, OnDate):
                wrong[f"{here}.key"] = NO_HAPPENING
            elif value is None:
                wrong[f"{here}.key"] = UNKNOWN_VALUE
            elif why := _compared(block.value, value.kind, [], block.op):
                wrong[f"{here}.value" if why != OP_KIND else f"{here}.op"] = why
        elif isinstance(block, NoNewer):
            for j, kind in enumerate(block.kinds):
                if kind not in known:
                    wrong[f"{here}.kinds.{j}"] = UNKNOWN_KIND

    allowed = placeholders(when_kinds, list(fields.values()))
    language = website_language()
    emails = 0
    for i, block in enumerate(do):
        here = f"do.{i}"
        if isinstance(block, Email):
            emails += 1
            if emails > 1:
                wrong[here] = ONE_EMAIL
            _versions(block, here, language, allowed, wrong)
        elif isinstance(block, AddTag | RemoveTag):
            part = "add" if isinstance(block, AddTag) else "remove"
            if (tag := _tag(getattr(block, part))) is None:
                wrong[f"{here}.{part}"] = TAG_WRONG
            else:
                do[i] = block.model_copy(update={part: tag})
        elif isinstance(block, TellOwner) and (why := _placeholders_fit(block.text, allowed)):
            wrong[f"{here}.text"] = why

    if wrong:
        raise Refused("rule_invalid", RULE_INVALID, wrong)
    return Blocks(when=when, wait=wait, only_if=only_if, do=do)


def _tag(raw: str) -> str | None:
    """A tag as a client keeps it (service._tags): stripped, on one line, not empty."""
    tag = raw.strip()
    return tag if tag and len(tag) <= MAX_TAG and is_one_line(tag) else None


def _owner_fields() -> list[FieldDef]:
    from .service import owner_fields

    return owner_fields()


def kept(rule: Rule) -> Blocks | None:
    """The blocks a rule keeps, or None when they no longer read (a rule saved before a change
    of the form)."""
    try:
        return Blocks.model_validate(rule.blocks)
    except ValidationError:
        return None


# --- switching --------------------------------------------------------------------------------


def switch(actor: Actor, rule_id: int, on: bool, *, reach_back: bool = False) -> Rule:
    """Pause a rule, or switch it on (again): only while the module is on and the website has a
    business address and a time zone (the footer needs the one, the sending hours the other),
    in its newest saved version: a website not published yet can have rules on,
    and the sweep sends nothing until it is published.

    Its blocks must read as `check` reads them today. Switched on, it counts from now,
    so it doesn't reach back: what fell due while it was paused goes, what is due later
    stays, and the date rules' next days are made due (schedule.rebuild). Only `reach_back`,
    after the owner said yes to the count of `dry_run`, sets its start back, also for a rule
    that is on already. A pause keeps its Due rows; the sweep passes them over."""
    from .schedule import rebuild, zone_of

    require(actor, RULES)
    with transaction.atomic():
        rule = Rule.objects.select_for_update().filter(pk=rule_id).first()
        if rule is None:
            raise Refused("not_found", RULE_MISSING)
        switched_on = on and not rule.on
        if switched_on:
            require_enabled("clients")
            tenant = current_tenant()
            details = site_details(tenant, newest=True) if tenant is not None else None
            if details is None or not details.address or zone_of(details.time_zone) is None:
                # a zone it knows, not any text
                missing = NEEDS_DETAILS + ("" if details and details.published else NOT_PUBLISHED)
                raise Refused("needs_details", missing)
            check(rule.blocks)  # a rule paused because it no longer read says why
            rule.counts_from = timezone.now()
            Due.objects.filter(rule=rule, due_at__lte=rule.counts_from).delete()
            rule.paused_because = ""  # the sweep's reason, kept until it is on again
        rule.on = on
        rule.save(update_fields=["on", "counts_from", "paused_because", "changed"])
        if switched_on or (on and reach_back):
            if not switched_on:
                require_enabled("clients")
            rebuild(rule, reach_back=reach_back)
    return rule


# --- the AI's and the API's -------------------------------------------------------------------

MAX_NAME = 120  # Rule.name
MAX_RULES = 200
NAME_WRONG = f"Write the rule's name on one line, of at most {MAX_NAME} characters."
TOO_MANY_RULES = f"A website has at most {MAX_RULES} rules."
NEW_RULE_LOCK = "takeone.clients.new_rule:"  # apart from the other advisory keys


def list_rules(actor: Actor) -> list[Rule]:
    """The website's rules, by name."""
    require(actor, VIEW)
    require_enabled("clients")
    return list(Rule.objects.order_by("name", "pk")[:MAX_RULES])


def _lock_new_rules() -> None:
    """The website's lock of making a rule, until the transaction ends: an advisory lock of
    this text and the schema (each website its own)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s || current_schema(), 0))",
            [NEW_RULE_LOCK],
        )


def _named(name) -> str:
    words = name.strip() if isinstance(name, str) else ""
    if not words or len(words) > MAX_NAME or not is_one_line(words):
        raise Refused("invalid", NAME_WRONG, {"name": NAME_WRONG})
    return words


def save_rule(actor: Actor, name: str, blocks, *, rule_id: int | None = None) -> Rule:
    """Make a rule of `blocks` (`check`ed whole), off, or change the one `rule_id` names. A rule
    that is on stays on, and when it reaches its clients is worked out again (schedule.rebuild,
    without reaching back). When its When changed, it counts from now again, as if just
    switched on: a yes to reaching back was a yes to the old When."""
    from .schedule import rebuild

    require(actor, RULES)
    require_enabled("clients")
    words = _named(name)
    checked = check(blocks).model_dump()
    with transaction.atomic():
        if rule_id is None:
            _lock_new_rules()  # two saves at once count one after the other
            if Rule.objects.count() >= MAX_RULES:
                raise Refused("invalid", TOO_MANY_RULES)
            return Rule.objects.create(name=words, blocks=checked, on=False)
        rule = Rule.objects.select_for_update().filter(pk=rule_id).first()
        if rule is None:
            raise Refused("not_found", RULE_MISSING)
        when_changed = (
            not isinstance(rule.blocks, dict) or rule.blocks.get("when") != checked["when"]
        )
        rule.name, rule.blocks = words, checked
        rule.paused_because = ""  # what the sweep found is changed: it reads again (`check`)
        if rule.on and when_changed:  # a new count: the owner's yes was to the old one
            rule.counts_from = timezone.now()
            Due.objects.filter(rule=rule).delete()
        rule.save(update_fields=["name", "blocks", "counts_from", "paused_because", "changed"])
        if rule.on:
            rebuild(rule, reach_back=False)
    return rule


def delete_rule(actor: Actor, rule_id: int) -> None:
    """Delete a rule and when it reaches its clients next; what it sent stays, with its name."""
    require(actor, RULES)
    require_enabled("clients")
    with transaction.atomic():
        rule = Rule.objects.select_for_update().filter(pk=rule_id).first()
        if rule is None:
            raise Refused("not_found", RULE_MISSING)
        rule.delete()


def reached(rule: Rule) -> int:
    """How many clients the rule's Due rows reach now, counted as the dry run counts
    (schedule.reaching): for a rule with an email only those who may be emailed, and only
    those whose Only if says yes. The others are asked again when it is time, and passed
    over."""
    from .schedule import reaching

    blocks = kept(rule)
    if blocks is None:
        return 0
    want = {
        (client_id, occurrence): due_at
        for client_id, occurrence, due_at in Due.objects.filter(rule=rule).values_list(
            "client_id", "occurrence", "due_at"
        )
    }
    return len(reaching(blocks, want, timezone.now(), rule.pk))


def missing_versions(blocks: Blocks) -> list[str]:
    """The ticked languages (setting `languages`, while `translate` is on) that the rule's email
    has no version in, but the website's own."""
    chosen = values("clients")
    if not chosen.get("translate"):
        return []
    website = website_language()
    emails = [do for do in blocks.do if isinstance(do, Email)]
    return [
        tag
        for tag in chosen.get("languages") or []
        if tag != website and any(tag not in email.subject for email in emails)
    ]


@dataclass(frozen=True)
class DryRun:
    """A rule as it would be, unsaved: its blocks as `check` keeps them, and whom it would reach
    if switched on now (schedule.who_would): without reaching back, and, for a quiet rule, with
    it (the count the owner says yes to)."""

    blocks: Blocks
    now: tuple[int, list]
    back: tuple[int, list] | None


def dry_run(actor: Actor, blocks) -> DryRun:
    """`blocks` checked, and whom they would reach, without saving or sending anything."""
    from .schedule import who_would

    require(actor, VIEW)
    require_enabled("clients")
    checked = check(blocks)
    back = who_would(checked, True) if isinstance(checked.when, Quiet) else None
    return DryRun(checked, who_would(checked, False), back)
