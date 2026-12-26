"""The platform's side of a module's status panels (takeone_core.contracts.screens): what in a
declaration breaks the standard (`problems`), and the panels as the app gets them (`panels_of`).
Not part of the contract: a module declares `Panel`s and never calls this."""

import re

from takeone_core.capabilities import Actor, registered
from takeone_core.contracts.declaration import ModuleDeclaration
from takeone_core.contracts.screens import Action, AskAI, Field, Panel

KEY = re.compile(r"[a-z][a-z0-9-]{0,30}")  # panels, actions
DATA_KEY = re.compile(r"[a-z][a-z0-9_]{0,40}")  # fields: JSON keys
SEGMENT_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
BAD_PATH_CHARS = re.compile(r"[\\?#\s\x00-\x1f\x7f]")


def _path_problems(module: str, where: str, path: str, allowed: set[str]) -> list[str]:
    """A path of the module's owner API: it starts with the module's own `/<module>`
    (then `/` or the end); one `/`, no `//`, `://`, `.` or `..` segment (also as `%2e`), query,
    fragment, backslash, whitespace or control character; a placeholder is a whole
    segment and names a field in `allowed`."""
    here = f"{where}: the path {path!r}"
    if not path.startswith("/") or path.startswith("//") or "://" in path:
        return [f"{here} must start with a single /"]
    if BAD_PATH_CHARS.search(path):
        return [f"{here} holds a character a path may not (? # \\ space or control)"]
    out: list[str] = []
    if path != f"/{module}" and not path.startswith(f"/{module}/"):
        out.append(f"{here} must start with the module's own /{module}")
    for segment in path.split("/")[1:]:
        if segment.lower().replace("%2e", ".") in (".", ".."):
            out.append(f"{here} has a . or .. segment")
        elif "{" in segment or "}" in segment:
            match = SEGMENT_PLACEHOLDER.fullmatch(segment)
            if not match:
                out.append(f"{here}: a placeholder must be a whole segment, like {{key}}")
            elif match[1] not in allowed:
                out.append(f"{here}: {{{match[1]}}} is not a field of the card")
    return out


def _keys(where: str, what: str, keys: list[str], pattern: re.Pattern) -> list[str]:
    twice = [k for k in sorted(set(keys)) if keys.count(k) > 1]
    return [f"{where}: the {what} {k} is declared twice" for k in twice] + [
        f"{where}: the {what} key {k!r} must match {pattern.pattern}"
        for k in keys
        if not pattern.fullmatch(k)
    ]


def _action_problems(module: str, where: str, action: Action, fields: set[str]) -> list[str]:
    here = f"{where}: the action {action.key}"
    out = []
    if action.capability not in registered():
        out.append(f"{here}: the capability {action.capability!r} is not registered")
    if action.destructive and not action.confirm:
        out.append(f"{here}: a destructive action needs a confirm")
    out += _path_problems(module, here, action.path, fields)
    for name, _values in action.shown_when:
        if name not in fields:
            out.append(f"{here}: shown_when names {name!r}, not a field of the card")
    out += _keys(here, "input", [i.key for i in action.inputs], DATA_KEY)
    if action.inputs and (action.go or action.confirm):
        out.append(f"{here}: an action with inputs has no go or confirm (its form asks)")
    return out


def _panels(decl: ModuleDeclaration) -> tuple[Panel, ...]:
    return tuple(decl.settings.panels()) if decl.settings.panels else ()


def problems(decl: ModuleDeclaration) -> list[str]:
    """What in `decl`'s status panels breaks the standard (empty when nothing): keys unique and
    well formed, every capability registered, every path well formed with whole-segment
    placeholders naming fields the card has, a destructive action with a `confirm`, an ask
    with a text."""
    panels = _panels(decl)
    out = _keys(decl.module, "panel", [p.key for p in panels], KEY)
    for panel in panels:
        where = f"{decl.module}: the panel {panel.key}"
        out += _keys(where, "field", [f.key for f in panel.fields], DATA_KEY)
        out += _keys(where, "action", [a.key for a in panel.actions], KEY)
        out += _path_problems(decl.module, where, panel.path, set())
        for action in panel.actions:
            out += _action_problems(decl.module, where, action, {f.key for f in panel.fields})
        out += _keys(where, "ask", [a.key for a in panel.asks], KEY)
        out += [f"{where}: the ask {a.key} has no text" for a in panel.asks if not a.text.strip()]
    return out


def _field(f: Field) -> dict:
    return {
        "key": f.key,
        "label": f.label,
        "kind": f.kind,
        "choices": [{"value": value, "label": label} for value, label in f.choices],
        "hidden": f.hidden,
    }


def _action(a: Action) -> dict:
    return {
        "key": a.key,
        "label": a.label,
        "path": a.path,
        "confirm": a.confirm,
        "destructive": a.destructive,
        "shown_when": [{"field": name, "values": list(values)} for name, values in a.shown_when],
        "go": a.go,
        "inputs": [
            {"key": i.key, "label": i.label, "kind": i.kind, "help": i.help} for i in a.inputs
        ],
    }


def _ask(a: AskAI) -> dict:
    return {"key": a.key, "label": a.label, "text": a.text}


def panels_of(decl: ModuleDeclaration, actor: Actor) -> list[dict]:
    """The module's panels, each with the actions `actor` may use, and every ask: an ask calls
    nothing, and whoever sees the panel is a member, who may write in the chat."""
    return [
        {
            "key": p.key,
            "title": p.title,
            "path": p.path,
            "items_key": p.items_key,
            "fields": [_field(f) for f in p.fields],
            "actions": [_action(a) for a in p.actions if a.capability in actor.capabilities],
            "notices": [{"param": a, "value": b, "text": c} for a, b, c in p.notices],
            "asks": [_ask(a) for a in p.asks],
        }
        for p in _panels(decl)
    ]
