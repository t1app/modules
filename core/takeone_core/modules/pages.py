"""Module pages in the site's files (spec 8956e8e): a module's prepared
pages (`Website.prepared_pages`) for its current settings, and `placed(files)`,
which moves every module page left under an old prefix to its module's current one.

`placed` runs before every check of a version's files (the builder's builds, typed text,
the CMS's page changes), so a prefix change never leaves a build refused because the
module's pages haven't moved yet. A page is moved only to an address its module owns
now (a prefix in conflict owns nothing), next to the prepared page of the same `module`
(`shop.product` follows `/<products_prefix>/:slug/`)."""

import json

from takeone_core.contracts.declaration import PreparedPages, declaration, declarations
from takeone_core.contracts.modules import values
from takeone_core.themes.project import PAGES_JSON

from . import states
from .prefixes import owned_prefixes


def prepared(module: str) -> PreparedPages | None:
    """`module`'s prepared pages for its current settings; None when it has none, is off,
    or has a prefix conflict (its pages wait)."""
    try:
        decl = declaration(module)
    except KeyError:
        return None
    if decl.website.prepared_pages is None:
        return None
    state = states.of_website().get(module)
    if not decl.always_on and (state is None or not state.enabled):
        return None
    if state is not None and state.conflicts:
        return None
    return decl.website.prepared_pages(values(module))


def enabled_prepared() -> dict[str, PreparedPages]:
    """Every enabled module's prepared pages, by module."""
    found = {}
    for decl in declarations():
        if (pages := prepared(decl.module)) is not None:
            found[decl.module] = pages
    return found


def placed(files: dict[str, str]) -> dict[str, str]:
    """`files` with each module page outside its module's current prefixes moved there
    (only the first segment changes); `files` itself when nothing moves or pages.json
    can't be read (the checks say so)."""
    return placed_with_moves(files)[0]


def placed_with_moves(files: dict[str, str]) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """placed(), and the moves made: (module, new first segment)."""
    try:
        data = json.loads(files[PAGES_JSON])
        pages = data["pages"]
        if not isinstance(pages, list):
            return files, []
    except (KeyError, ValueError, TypeError, RecursionError):
        return files, []
    owners = owned_prefixes()
    targets: dict[str, str] = {}  # page module value -> the prefix its page belongs under
    for module, pages_of in enabled_prepared().items():
        for page in pages_of.pages:
            first = page.path.split("/")[1]
            if page.module and owners.get(first, ("",))[0] == module:
                targets[page.module] = first
    moves = []
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("path"), str):
            continue
        target = targets.get(page.get("module"))
        segments = page["path"].split("/")
        if target is None or len(segments) < 3 or segments[1] == target:
            continue
        own = {
            prefix
            for prefix, (module, _key) in owners.items()
            if module == page["module"].split(".")[0]
        }
        if segments[1] in own:
            continue  # already under one of its module's prefixes
        page["path"] = "/".join(["", target, *segments[2:]])
        moves.append((page["module"].split(".")[0], target))
    if not moves:
        return files, []
    return {**files, PAGES_JSON: json.dumps(data, indent=2, ensure_ascii=False) + "\n"}, moves
