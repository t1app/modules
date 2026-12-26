"""A rule in plain English, for the field `steps` of Settings (takeone_core.contracts.screens):
a sentence per block, like When "no visit for 30 days", Wait "2 hours", Only if "they have the
tag VIP", Do 'email "Time for a trim, {first name}?"'. The module writes them; the app only
draws them."""

from __future__ import annotations

from takeone_core.contracts.happenings import Kind

from .models import FieldDef, Rule
from .rules import (
    AddTag,
    Blocks,
    Email,
    FieldIs,
    Happened,
    NoNewer,
    NotWithin,
    OnDate,
    Quiet,
    RemoveTag,
    TagIs,
    TellOwner,
    ValueIs,
    kept,
    known_kinds,
    website_language,
)

OPS = {"is": "is", "is_not": "isn't", "below": "is below", "above": "is above"}
DATE_OPS = {"is": "is", "is_not": "isn't", "below": "is before", "above": "is after"}


def _count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _title(kind: str, known: dict[str, Kind]) -> str:
    """What happened, as a sentence goes on: "a client came in"."""
    found = known.get(kind)
    title = found.title if found else kind
    first = title.split(" ", 1)[0]
    return title if len(first) > 1 and first.isupper() else title[:1].lower() + title[1:]


def _noun(kind: str) -> str:
    """The kind as a thing there may be none of: "visit" of clients.visit."""
    return kind.partition(".")[2].replace("_", " ") or kind


def _either(words: list[str]) -> str:
    return " or ".join(words)


def _value(value) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _compares(subject: str, op: str, value, kind: str) -> str:
    if op == "set":
        return f"{subject} is filled in"
    if op == "unset":
        return f"{subject} is empty"
    words = DATE_OPS if kind == "date" else OPS
    return f"{subject} {words[op]} {_value(value)}"


def _when(blocks: Blocks, known: dict[str, Kind], fields: dict[str, FieldDef]) -> str:
    when = blocks.when
    if isinstance(when, Happened):
        return _either([_title(kind, known) for kind in when.kinds])
    if isinstance(when, Quiet):
        return f"no {_either([_noun(k) for k in when.kinds])} for {_count(when.days, 'day')}"
    if isinstance(when, OnDate):
        field = fields.get(when.field)
        label = field.label.lower() if field else when.field
        return f"on their {label}, every year" if when.yearly else f"on their {label}"
    return ""


def _wait(blocks: Blocks) -> str:
    """ "" when there is no wait (the block is then left out)."""
    days, hours = abs(blocks.wait.days), blocks.wait.hours
    if blocks.wait.days < 0:
        hours = 0  # a wait before a date is in whole days (rules.check)
    parts = [_count(days, "day")] if days else []
    parts += [_count(hours, "hour")] if hours else []
    time = " and ".join(parts)
    if not isinstance(blocks.when, OnDate):
        return time
    if not time:
        return "on the day"
    return f"{time} before" if blocks.wait.days < 0 else f"{time} after"


def _only_if(blocks: Blocks, known: dict[str, Kind], fields: dict[str, FieldDef]) -> list[str]:
    values = {
        value.key: value
        for kind in getattr(blocks.when, "kinds", [])
        if kind in known
        for value in known[kind].values
    }
    out = []
    for block in blocks.only_if:
        if isinstance(block, TagIs):
            has = "have" if block.has else "don't have"
            out.append(f"they {has} the tag {block.tag}")
        elif isinstance(block, FieldIs):
            field = fields.get(block.field)
            label = field.label.lower() if field else block.field
            kind = field.kind if field else "text"
            out.append(_compares(f"their {label}", block.op, block.value, kind))
        elif isinstance(block, ValueIs):
            value = values.get(block.key)
            label = value.label.lower() if value else block.key
            kind = value.kind if value else "text"
            out.append(_compares(f"the {label}", block.op, block.value, kind))
        elif isinstance(block, NoNewer):
            out.append(f"no newer {_either([_noun(k) for k in block.kinds])}")
        elif isinstance(block, NotWithin):
            out.append(f"this rule hasn't reached them in {_count(block.days, 'day')}")
    if any(isinstance(do, Email) for do in blocks.do):
        out.append("they may get emails")
    return out


def _do(blocks: Blocks, language: str) -> list[str]:
    out = []
    for block in blocks.do:
        if isinstance(block, Email):
            subject = block.subject.get(language) or next(iter(block.subject.values()))
            out.append(f'email "{subject}"')
        elif isinstance(block, AddTag):
            out.append(f"add the tag {block.add}")
        elif isinstance(block, RemoveTag):
            out.append(f"take away the tag {block.remove}")
        elif isinstance(block, TellOwner):
            out.append("tell you")
    return out


def sentences(
    rule: Rule, *, language: str | None = None, fields: list[FieldDef] | None = None
) -> list[dict]:
    """[{"block": "when", "text": "a client came in"}, …] in the order When, Wait, Only if, Do;
    [] for blocks that no longer read. `language` (the website's) and `fields` (the owner's),
    when the caller has them already, as for every rule of a list."""
    blocks = kept(rule)
    if blocks is None:
        return []
    if fields is None:
        from .service import owner_fields

        fields = owner_fields()
    known = known_kinds()
    by_key = {f.key: f for f in fields}
    language = language or website_language()
    out = [{"block": "when", "text": _when(blocks, known, by_key)}]
    if wait := _wait(blocks):
        out.append({"block": "wait", "text": wait})
    out += [{"block": "only_if", "text": text} for text in _only_if(blocks, known, by_key)]
    out += [{"block": "do", "text": text} for text in _do(blocks, language)]
    return out
