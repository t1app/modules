"""What the content API answers, as JSON: the description of the content types (`GET
/content`), a list, and what follows a change. `modules/admin/ui/fixtures/wire.json` shows each one,
and every body that is sent; the panel is built against that file.

The description says what this member or key may do, never by which capability, and nothing
of how a module does it: no function, no table."""

from collections.abc import Container

from takeone_core.capabilities import Actor
from takeone_core.contracts.content import (
    READ_ONLY,
    Action,
    Can,
    Choice,
    Column,
    ContentType,
    Done,
    Field,
    Filter,
    Saved,
)
from takeone_core.contracts.declaration import ModuleDeclaration, declarations
from takeone_core.contracts.modules import is_enabled
from takeone_core.rows import Page

from . import types_of, viewable

OPERATIONS = ("add", "edit", "delete", "move")


def description(actor: Actor) -> dict:
    """The body of `GET /content`: the modules that are on in the current website and their
    content types, as far as `actor` may view them."""
    found = [_module(actor, decl) for decl in declarations() if decl.content]
    return {"modules": [module for module in found if module]}


def listed(items: list[dict], total: int, page: Page) -> dict:
    """A list's answer."""
    return {"items": items, "total": total, "page": page.number, "per_page": page.size}


def item(each: ContentType, seen: Container[str], found: dict) -> dict:
    """An item, whole or as a list has it, without the fields that lead to a content type the
    actor may not view (`seen`: those they may), as the description leaves them out."""

    def shown(fields: tuple[Field, ...], values: dict) -> dict:
        hidden = {field.key for field in fields if field.to and field.to not in seen}
        return {key: value for key, value in values.items() if key not in hidden}

    out = shown(each.fields, found)
    for field in each.fields:
        if field.kind == "rows" and field.key in out:
            out[field.key] = [shown(field.fields, row) for row in out[field.key]]
    return out


def saved(result: Saved, shown: dict) -> dict:
    """The answer to an item added or changed, which is `shown` (`item`). Viewing one answers
    the item alone."""
    return {"item": shown, "notice": result.notice}


def done(result: Done) -> dict:
    """The answer to a deletion or an action."""
    return {"count": result.count, "notice": result.notice}


def _may(actor: Actor, can: Can | None) -> bool:
    return can is not None and can.capability in actor.capabilities


def _module(actor: Actor, decl: ModuleDeclaration) -> dict | None:
    if not is_enabled(decl.module):
        return None
    types = types_of(decl)
    seen = viewable(actor, types)
    if not seen:
        return None
    tables = _downloads(actor, decl)
    return {
        "key": decl.module,
        "title": decl.title,
        "description": decl.description,
        "export": all(tables.values()),  # all of it or nothing (contracts.exports.start)
        "types": [
            _type(actor, each, seen, tables[each.table]) for each in types if each.key in seen
        ],
    }


def _downloads(actor: Actor, decl: ModuleDeclaration) -> dict[str, bool]:
    """Whether `actor` may download each table of the module's export (`types_of`: a module
    with content types has one)."""
    export = decl.data.export()
    may = export.capability in actor.capabilities
    return {
        table.name: may and (not table.capability or table.capability in actor.capabilities)
        for table in export.tables
    }


def _note_is_for(actor: Actor, each: ContentType) -> bool:
    """A note says what a change does, so who can only look at what others may change has none."""
    changes = [getattr(each, name) for name in OPERATIONS]
    changes = [can for can in [*changes, *(action.can for action in each.actions)] if can]
    return not changes or any(_may(actor, can) for can in changes)


def _type(actor: Actor, each: ContentType, seen: Container[str], export: bool) -> dict:
    """`seen`: the content types `actor` may view. What leads to any other (a field, its
    column, a filter) is left out: neither its items nor their names could be shown."""
    fields = {f.key: f for f in each.fields if not f.to or f.to in seen}
    opens = any(a.key == each.on_open and _may(actor, a.can) for a in each.actions)
    hidden = {f.key for f in each.fields} - fields.keys()
    return {
        "key": each.key,
        "one": each.one,
        "many": each.many,
        "title_field": each.title_field,
        "note": each.note if _note_is_for(actor, each) else "",
        "empty": each.empty,
        "search": each.search,
        "attention": each.attention(actor) if each.attention else 0,
        "export": export,
        "currency": each.currency() if each.currency else "",
        "can": {name: _may(actor, getattr(each, name)) for name in OPERATIONS},
        "fields": [_field(actor, field, seen) for field in fields.values()],
        "columns": [_column(c, fields) for c in each.columns if c.key not in hidden],
        "filters": [_filter(f) for f in each.filters if not f.to or f.to in seen],
        "actions": [_action(actor, action) for action in each.actions],
        "on_open": each.on_open if opens else "",
    }


def _choices(choices: tuple[Choice, ...]) -> list[dict]:
    return [{"value": c.value, "label": c.label, "tone": c.tone} for c in choices]


def _field(actor: Actor, field: Field, seen: Container[str]) -> dict:
    """What every kind has, then the options of its own kind."""
    denied = bool(field.capability) and field.capability not in actor.capabilities
    default = field.empty if field.default is None else field.default
    out = {
        "key": field.key,
        "kind": field.kind,
        "label": field.label,
        "help": field.help,
        "required": field.required,
        "read_only": field.read_only or field.kind in READ_ONLY or denied,
        "fixed": field.fixed,
        "aside": field.aside,
        "copy": field.copy,
        "default": list(default) if isinstance(default, tuple) else default,
    }
    match field.kind:
        case "text":
            # "mailto", not the field's name: the panel names no module, and `mail` is one
            out |= {"max_length": field.max_length, "mailto": field.mail}
        case "long":
            out |= {"max_length": field.max_length}
        case "number":
            out |= {"min": field.min, "max": field.max, "counted": field.counted}
        case "choice":
            out |= {"choices": _choices(field.choices)}
        case "tags":
            out |= {"max_items": field.max_items}
        case "related":
            out |= {"to": field.to, "many": field.many}
        case "photos":
            out |= {
                "min_items": field.min_items,
                "max_items": field.max_items,
                "for_rows": field.for_rows,
                "captions": field.captions,
            }
        case "rows":
            cells = [cell for cell in field.fields if not cell.to or cell.to in seen]
            out |= {
                "one": field.one,
                "fields": [_field(actor, cell, seen) for cell in cells],
                "columns_from": field.columns_from,
                "min_items": field.min_items,
                "max_items": field.max_items,
            }
    return out


def _column(column: Column, fields: dict[str, Field]) -> dict:
    """With its field's label and kind (`fields`: those that are shown). A choice's labels and
    tones, and what a related one leads to, are the field's."""
    field = fields.get(column.key)
    return {
        "key": column.key,
        "label": column.label or (field.label if field else ""),
        "kind": field.kind if field else column.kind,
        "under": column.under if column.under in fields else "",
        "minor": column.minor,
    }


def _filter(each: Filter) -> dict:
    return {
        "key": each.key,
        "label": each.label,
        "kind": "choice" if each.choices else "related" if each.to else "bool",
        "choices": _choices(each.offered()),
        "to": each.to,
    }


def _action(actor: Actor, action: Action) -> dict:
    when = action.when and {"field": action.when[0], "values": list(action.when[1])}
    return {
        "key": action.key,
        "label": action.label,
        "allowed": _may(actor, action.can),
        "when": when,
        "confirm": action.confirm,
        "destructive": action.destructive,
        "main": action.main,
        "bulk": action.bulk,
        "inputs": [_field(actor, each, ()) for each in action.inputs],
    }
