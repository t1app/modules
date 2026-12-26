"""Module address prefixes (D15): a `prefix` setting holds one lowercase path segment
under which the module's pages live (/shop/, /products/). The owner's own pages live at
the root, so a prefix must not be a system address, another module's prefix, or the
first segment of an owner page in the latest version's pages.json.

Turning a module on never fails on a taken prefix: `service.enable` records the clash in
`ModuleState.conflicts` (`{key: {path, title[, module]}}`), the module works but owns
no page address for that key, and `recheck_conflicts` (after every prefix change and
page change) clears what was resolved and sends `prefix_conflicts_resolved(module)`."""

import re
from functools import partial

from django.db import transaction
from django.dispatch import Signal

from takeone_core.contracts.declaration import ModuleDeclaration, Setting, declaration, declarations
from takeone_core.themes.models import SiteTheme, SiteVersion
from takeone_core.themes.project import RESERVED_SEGMENTS, page_words, pages_json

from . import states
from .models import ModuleState, lock_website_modules

PREFIX_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")

PREFIX_INVALID = (
    "/{value}/ can't be an address prefix: use one word of lower-case letters, digits "
    "and dashes, like shop."
)
PREFIX_SYSTEM = "/{value}/ is a system address. Choose another prefix."
PREFIX_MODULE = "/{value}/ is used by {title}."
PREFIX_PAGE = "/{value}/ clashes with your page {title} ({path})."
CONFLICT = (
    "This address is taken by your page {title}. Choose another one, or ask the assistant "
    "to give that page another address."
)

# Sent on commit (keyword `module`) when the last conflict of an enabled module clears:
# its prepared pages can now be added (Part 5).
prefix_conflicts_resolved = Signal()


def prefix_settings(decl: ModuleDeclaration) -> list[Setting]:
    return [s for s in decl.settings.fields if s.kind == "prefix"]


def _value(state: ModuleState | None, setting: Setting):
    return state.values.get(setting.key, setting.default) if state else setting.default


def _enabled() -> dict[str, ModuleState | None]:
    """Each enabled declared module's state (None for an always-on module with no row),
    the first turned on first."""
    always = {decl.module: None for decl in declarations() if decl.always_on}
    declared = {decl.module for decl in declarations()}
    on = [s for s in states.of_website().values() if s.enabled and s.module in declared]
    on.sort(key=lambda s: (s.enabled_at is None, s.enabled_at or 0, s.pk))
    return always | {state.module: state for state in on}


def _module_holding(
    module: str, key: str, value: str, own: dict | None
) -> ModuleDeclaration | None:
    """The enabled module whose prefix is `value`, other than `module`'s own `key`. A key
    in conflict holds nothing. With `own` (`module`'s values as they would be),
    `module`'s other prefix keys hold their values there."""
    for other, state in _enabled().items():
        if other == module and own is not None:
            continue
        decl = declaration(other)
        conflicts = state.conflicts if state else {}
        for setting in prefix_settings(decl):
            if (other, setting.key) == (module, key) or setting.key in conflicts:
                continue
            if _value(state, setting) == value:
                return decl
    if own is not None:
        decl = declaration(module)
        for setting in prefix_settings(decl):
            if setting.key != key and own.get(setting.key) == value:
                return decl
    return None


def _owner_page(value: str) -> dict | None:
    """The path and title of the first owner page (not a module's) under /<value>/ in the
    pages.json of the newest version (the pages the CMS lists and changes)."""
    site = SiteTheme.objects.first()
    version = SiteVersion.latest(site) if site else None
    if version is None:
        return None
    try:
        pages, words = pages_json(version.files).pages, page_words(version.files)
    except ValueError:  # a version without a valid pages.json has no pages to clash with
        return None
    return next(
        (
            {"path": page.path, "title": words[page.name].title}
            for page in pages
            if page.module is None and page.path.split("/")[1] == value
        ),
        None,
    )


def _clash(module: str, key: str, value: str, own: dict | None = None) -> dict | None:
    """What `value` clashes with, as stored in ModuleState.conflicts, or None."""
    if holder := _module_holding(module, key, value, own):
        return {"path": f"/{value}/", "title": holder.title, "module": holder.module}
    return _owner_page(value)


def format_refusal(value) -> str | None:
    """The refusal for a value that can't be any prefix (a system address, not one
    lowercase segment), or None."""
    if value in RESERVED_SEGMENTS:
        return PREFIX_SYSTEM.format(value=value)
    if not isinstance(value, str) or not PREFIX_RE.match(value):
        return PREFIX_INVALID.format(value=value)
    return None


def check_prefix(module: str, key: str, value, own: dict | None = None) -> str | None:
    """The refusal message for setting `module`'s prefix `key` to `value`, or None.
    `own`: all of `module`'s values as they would be (a change of several keys is
    checked against itself: two keys may swap, but not share a value)."""
    if refusal := format_refusal(value):
        return refusal
    clash = _clash(module, key, value, own)
    if clash is None:
        return None
    if "module" in clash:
        return PREFIX_MODULE.format(value=value, title=clash["title"])
    return PREFIX_PAGE.format(value=value, title=clash["title"], path=clash["path"])


def conflict_message(clash: dict) -> str:
    """The message shown on a prefix field whose value is taken."""
    if "module" in clash:
        return PREFIX_MODULE.format(value=clash["path"].strip("/"), title=clash["title"])
    return CONFLICT.format(title=clash["title"])


def find_conflicts(module: str, values: dict) -> dict:
    """`module`'s prefix settings in `values` that clash: {key: clash}."""
    found = {}
    for setting in prefix_settings(declaration(module)):
        if clash := _clash(module, setting.key, values[setting.key], values):
            found[setting.key] = clash
    return found


def owned_prefixes() -> dict[str, tuple[str, str]]:
    """prefix -> (module, key), for enabled modules, leaving out conflicting keys."""
    owned = {}
    for module, state in _enabled().items():
        conflicts = state.conflicts if state else {}
        for setting in prefix_settings(declaration(module)):
            if setting.key not in conflicts:
                owned[_value(state, setting)] = (module, setting.key)
    return owned


def recheck_conflicts() -> list[str]:
    """Clear resolved conflicts of enabled modules; the modules whose conflicts all
    cleared (each also sent as prefix_conflicts_resolved, on commit).

    The first module turned on is rechecked first: when two modules in conflict want
    the same freed address, the first turned on gets it and the other stays in
    conflict, now with that module."""
    cleared = []
    with transaction.atomic():
        lock_website_modules()
        for state in ModuleState.objects.filter(enabled=True).order_by("enabled_at", "pk"):
            if not state.conflicts:
                continue
            try:
                decl = declaration(state.module)
            except KeyError:  # its code is gone
                continue
            remaining = {}
            for setting in prefix_settings(decl):
                if setting.key in state.conflicts:
                    clash = _clash(state.module, setting.key, _value(state, setting))
                    if clash:
                        remaining[setting.key] = clash
            if remaining != state.conflicts:
                state.conflicts = remaining
                state.save(update_fields=["conflicts", "updated_at"])
            if not remaining:
                cleared.append(state.module)
    for module in cleared:
        transaction.on_commit(
            partial(prefix_conflicts_resolved.send, sender=ModuleState, module=module)
        )
    return cleared
