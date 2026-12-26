"""The owner's pages as entries (D17), the CMS's service: every door (the dashboard, the
AI's tools, API keys) goes through these functions.

A page is an entry of the pages.json of the newest version (every other
change starts from it too: a failed build's files aren't carried forward): its name, which
never changes, its address, menu place (`in_nav`) and menu order (its place in the list), and
a status (draft or published). Its title, search title and description are texts of
src/content.json (`site.pages.<name>.…`). What it shows is its React file, which the AI edits.

Every change makes one new version of the site's files through
takeone_core.contracts.platform.change_site (free, no AI call; an AI turn that is
running merges its own save onto it). Each change takes an opaque `context` and hands it
to the site change (the platform's AI tools pass their turn's job), then rechecks the
modules' prefix conflicts: renaming or removing the page that holds a module's address
lets that module's pages in. Published pages go live with the next Deploy, like any
version.
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Literal

from django.db import transaction
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.platform import change_site
from takeone_core.modules import prefixes
from takeone_core.modules.pages import placed
from takeone_core.refusals import Refused as CoreRefused
from takeone_core.themes.content import CONTENT_PATH, PAGE_WORDS, page_key
from takeone_core.themes.models import SiteTheme, SiteVersion
from takeone_core.themes.project import (
    OWNED_PREFIX,
    PAGE_PATH_RE,
    PAGES_JSON,
    PARAM,
    WEBSITE_FILE,
    PageSpec,
    PageWords,
    check_project,
    page_words,
    pages_json,
    prefix_problems,
    with_imports,
)

VIEW = "cms.pages.view"
EDIT = "cms.pages.edit"
PUBLISH = "cms.pages.publish"
CAPABILITIES = (VIEW, EDIT, PUBLISH)

HOME_REQUIRED = "Your home page / can't be removed, moved or made a draft."
PATH_TAKEN = "{path} is already the address of your page {title}."
PREFIX_OWNED = OWNED_PREFIX  # the project rule's message (check_project)
NO_MENU = "This page has no address of its own, so it can't be in the menu."
NO_VERSION = "There are no pages yet: the site hasn't been made."
NOT_FOUND = "There's no page at {path}."
REPEATED = "{path} is listed twice."
# A message names an address only when it is a page address of at most SHOWN_MAX
# characters; anything else a caller sent is never echoed back.
THAT_ADDRESS = "that address"
SHOWN_MAX = 80
REORDER_BY_PATHS = "To reorder the menu, list the pages' paths in their new order."
REORDER_TWICE = "Give the new order once: the selection and the reorder differ."
UNKNOWN_ACTION = "Choose publish, unpublish, remove or reorder."
# One page or several (pages.json's `structure`).
STRUCTURE_LABELS = {
    "single": "Pages: all on one page",
    "multi": "Pages: each at its own address",
}
LONG_PAGE = 8  # so many pages under each other are a long way to scroll
LONG = "That makes one long page: {count} pages stand under each other now."

# After a rename: the links in the site's files that still point to the old address.
OLD_LINKS = "{count} on your site still {verb} to {path}. Ask the assistant to update {it}."

LABEL_MAX = 200  # SiteVersion.label
Q_MAX = 200
SELECTION_MAX = 100  # paths in one bulk action or reorder (a site has at most 30 pages)

# How a label names each changed field, in this order.
FIELD_NAMES = {
    "title": "title",
    "seo_title": "search title",
    "description": "description",
    "in_nav": "menu",
}


class Refused(CoreRefused):
    """A rule said no. `code`: home_required, path_taken, prefix_owned, no_version,
    not_found or invalid; `message` is safe to show to the owner. Doors answer
    STATUS[code], else 400 (takeone_core.refusals)."""

    STATUS = {"path_taken": 409}


def _shown(path: str) -> str:
    """`path` as a message may show it: a page address, else THAT_ADDRESS."""
    return path if len(path) <= SHOWN_MAX and PAGE_PATH_RE.match(path) else THAT_ADDRESS


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


@dataclass(frozen=True)
class PageChange:
    """A change of the pages: the new version's number and, after a rename, how many links
    in the site's files still point to the old address (and the owner's notice). When nothing
    changed, no version was made (`made`), and `version` is the number of the one there is."""

    version: int
    old_links: int = 0
    notice: str = ""
    made: bool = True

    @property
    def new_version(self) -> int | None:
        return self.version if self.made else None


@dataclass(frozen=True)
class PageEntry:
    path: str
    name: str
    title: str
    seo_title: str
    description: str
    in_nav: bool
    order: int  # its place in pages.json's list: the menu order
    status: str


class PageFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str = Field(default="", max_length=Q_MAX)
    status: Literal["draft", "published"] | None = None
    in_nav: bool | None = None

    def matches(self, page: PageSpec, words: PageWords) -> bool:
        if self.status is not None and page.status != self.status:
            return False
        if self.in_nav is not None and page.in_nav != self.in_nav:
            return False
        q = self.q.strip().casefold()
        text = (page.path, words.title, words.seo_title, words.description)
        return not q or any(q in part.casefold() for part in text)


class PagePatch(BaseModel):
    """The fields to change; the ones left out (or None) keep their values."""

    model_config = ConfigDict(extra="forbid")

    path: str | None = None
    title: str | None = None
    seo_title: str | None = None
    description: str | None = None
    in_nav: bool | None = None
    status: Literal["draft", "published"] | None = None


class PageSelection(BaseModel):
    """The pages a bulk action works on: these paths, or the pages a filter matches."""

    model_config = ConfigDict(extra="forbid")

    paths: list[str] | None = Field(default=None, max_length=SELECTION_MAX)
    filter: PageFilter | None = None

    @model_validator(mode="after")
    def _one(self) -> "PageSelection":
        if (self.paths is None) == (self.filter is None):
            raise ValueError("give either paths or a filter")
        return self


class Reorder(BaseModel):
    """Put these pages in this order, in the places they hold now (the others keep
    theirs)."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["reorder"]
    paths: list[str] = Field(max_length=SELECTION_MAX)


# "reorder" puts the selection's paths in that order; a Reorder carries its own paths.
BulkAction = Literal["publish", "unpublish", "remove", "reorder"] | Reorder
BULK_ACTIONS = ("publish", "unpublish", "remove", "reorder")


@dataclass
class _Site:
    """The latest version's files, its pages and its texts, as they are being changed."""

    version: SiteVersion
    files: dict[str, str]
    data: dict  # pages.json, parsed
    content: dict  # src/content.json, parsed

    @property
    def pages(self) -> list[dict]:
        """The entries as written."""
        return self.data["pages"]

    def find(self, path: str) -> int:
        for i, page in enumerate(self.pages):
            if page["path"] == path:
                return i
        raise Refused("not_found", NOT_FOUND.format(path=_shown(path)))

    def words(self, name: str) -> PageWords:
        given = {field: self.content.get(page_key(name, field)) for field in PAGE_WORDS}
        return PageWords(**{field: text for field, text in given.items() if text is not None})

    def write(self, name: str, words: PageWords) -> None:
        """The words of the page `name`; an empty one has no entry."""
        for field, text in words.model_dump().items():
            if text:
                self.content[page_key(name, field)] = text
            else:
                self.content.pop(page_key(name, field), None)


def _base(*, lock: bool = False) -> _Site:
    """The newest version: what the pages are and changes start from."""
    site = SiteTheme.current()
    if lock:
        SiteTheme.objects.select_for_update().get(pk=site.pk)  # one change at a time
    version = SiteVersion.latest(site)
    if version is None:
        raise Refused("no_version", NO_VERSION)
    files = dict(version.files)
    return _Site(version, files, json.loads(files[PAGES_JSON]), json.loads(files[CONTENT_PATH]))


def _spec(page: dict) -> PageSpec:
    return PageSpec.model_validate(page)


def _entry(order: int, page: PageSpec, words: PageWords) -> PageEntry:
    return PageEntry(
        path=page.path,
        name=page.name,
        title=words.title,
        seo_title=words.seo_title,
        description=words.description,
        in_nav=page.in_nav,
        order=order,
        status=page.status,
    )


def _invalid(error: ValidationError) -> Refused:
    messages = []
    for item in error.errors(include_url=False):
        field = ".".join(str(part) for part in item["loc"])
        message = item["msg"].removeprefix("Value error, ")
        messages.append(f"{field}: {message}" if field else message)
    return Refused("invalid", "; ".join(messages))


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _count(n: int) -> str:
    return f"{n} page" if n == 1 else f"{n} pages"


def _check_address(site: _Site, index: int, path: str) -> None:
    """Refuse `path` as the new address of the page at `index`."""
    for i, page in enumerate(site.pages):
        if i != index and page["path"] == path:
            title = site.words(page["name"]).title[:SHOWN_MAX]
            raise Refused("path_taken", PATH_TAKEN.format(path=_shown(path), title=title))


def _save(site: _Site, label: str, actor: Actor, context) -> int:
    """Hand the changed files to the site change; the new version's number."""
    for path, data in ((PAGES_JSON, site.data), (CONTENT_PATH, site.content)):
        if data != json.loads(site.files[path]):
            site.files[path] = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    site.files = placed(site.files)  # module pages under their modules' current prefixes
    owned = prefixes.owned_prefixes()
    if errors := check_project(site.files, owned_prefixes=owned):
        # A page under a module's address prefix (the project's rule) has its own code.
        try:
            misplaced = prefix_problems(pages_json(site.files).pages, owned)
        except ValueError:
            misplaced = []
        if misplaced:
            raise Refused("prefix_owned", misplaced[0][1])
        raise Refused("invalid", errors[0])
    return change_site(site.files, label[:LABEL_MAX], actor, context=context)


def _change(actor: Actor, edit: Callable[[_Site], str | None], context=None) -> PageChange:
    """Apply `edit` to the base version's pages; it returns the label, or None when
    nothing changed (no version is made: the base's number)."""
    return _change_files(actor, edit, context)[0]


def _change_files(
    actor: Actor, edit: Callable[[_Site], str | None], context=None
) -> tuple[PageChange, _Site]:
    with transaction.atomic():
        site = _base(lock=True)
        label = edit(site)
        if label is None:
            return PageChange(site.version.number, made=False), site
        number = _save(site, label, actor, context)
    prefixes.recheck_conflicts()
    return PageChange(number), site


def links_to(files: dict[str, str], path: str) -> int:
    """The links to `path` in the site's code (src/): a quoted address, with or without
    its last slash, maybe followed by ?query or #fragment."""
    bare = re.escape(path.rstrip("/"))
    link = re.compile(rf"""(["'`]){bare}/?(?:[?#][^"'`\s]*)?\1""")
    return sum(len(link.findall(text)) for name, text in files.items() if name.startswith("src/"))


def _old_links_notice(count: int, path: str) -> str:
    if not count:
        return ""
    one = count == 1
    return OLD_LINKS.format(
        count="1 link" if one else f"{count} links",
        verb="points" if one else "point",
        path=path,
        it="it" if one else "them",
    )


def list_pages(actor: Actor, f: PageFilter) -> list[PageEntry]:
    """The pages the filter matches, in pages.json's (the menu's) order."""
    require(actor, VIEW)
    files = _base().files
    words = page_words(files)
    return [
        _entry(i, page, words[page.name])
        for i, page in enumerate(pages_json(files).pages)
        if f.matches(page, words[page.name])
    ]


def structure(actor: Actor) -> str:
    """How the website shows its pages: "multi", each at its own address, or "single", those in
    the menu under each other on one page."""
    require(actor, VIEW)
    return pages_json(_base().files).structure


def set_structure(actor: Actor, wanted: Literal["multi", "single"], *, context=None) -> PageChange:
    """Show the website's pages on one page, or each at its own address. No page, text or link
    changes: the kit's frame reads the word (`<Website>`)."""
    require(actor, EDIT)

    def edit(site: _Site) -> str | None:
        if site.data.get("structure", "multi") == wanted:
            return None
        site.data["structure"] = wanted
        return STRUCTURE_LABELS[wanted]

    change, site = _change_files(actor, edit, context)
    count = 1 + len(pages_json(site.files).one_page)
    long = change.made and wanted == "single" and count > LONG_PAGE
    return replace(change, notice=LONG.format(count=count)) if long else change


def update_page(actor: Actor, path: str, patch: PagePatch, *, context=None) -> int:
    """change_page's version number."""
    return change_page(actor, path, patch, context=context).version


def change_page(actor: Actor, path: str, patch: PagePatch, *, context=None) -> PageChange:
    """Rename, retitle, move in or out of the menu, publish or unpublish the page at
    `path`. A status change also needs cms.pages.publish. After a rename, it counts
    the links in the site's files that still point to the old address (it doesn't
    change them: the owner asks the assistant to)."""
    require(actor, EDIT)
    renamed: list[str] = []
    changes = patch.model_dump(exclude_none=True)

    def edit(site: _Site) -> str | None:
        index = site.find(path)
        old = site.pages[index]
        before, words = _spec(old), site.words(old["name"])
        if changes.get("status", before.status) != before.status:
            require(actor, PUBLISH)
        if path == "/" and (changes.get("path", "/") != "/" or changes.get("status") == "draft"):
            raise Refused("home_required", HOME_REQUIRED)
        if changes.get("in_nav") and PARAM in old["path"]:
            raise Refused("invalid", NO_MENU, {"in_nav": NO_MENU})
        said = {field: text for field, text in changes.items() if field in PAGE_WORDS}
        new = {**old, **{key: value for key, value in changes.items() if key not in said}}
        try:
            after, new_words = _spec(new), PageWords(**{**words.model_dump(), **said})
        except ValidationError as error:
            raise _invalid(error) from None
        if after.path != before.path:
            _check_address(site, index, after.path)
        if (after, new_words) == (before, words):
            return None
        site.pages[index] = new
        if new_words != words:
            site.write(after.name, new_words)
        was = {**before.model_dump(), **words.model_dump()}
        now = {**after.model_dump(), **new_words.model_dump()}
        parts = []
        if after.path != before.path:
            renamed.append(before.path)
            parts.append(f"renamed {before.path} to {after.path}")
        if after.status != before.status:
            verb = "published" if after.status == "published" else "unpublished"
            parts.append(f"{verb} {after.path}")
        fields = [name for field, name in FIELD_NAMES.items() if now[field] != was[field]]
        if fields:
            parts.append(f"changed the {_names(fields)} of {after.path}")
        return "Pages: " + "; ".join(parts)

    change, site = _change_files(actor, edit, context)
    if not renamed:
        return change
    count = links_to(site.files, renamed[0])
    return replace(change, old_links=count, notice=_old_links_notice(count, renamed[0]))


def _remove(site: _Site, paths: list[str]) -> None:
    if "/" in paths:
        raise Refused("home_required", HOME_REQUIRED)
    gone = [_spec(site.pages.pop(site.find(path))) for path in paths]
    theirs = {file for page in gone for file in with_imports(site.files, page.file)}
    for page in gone:
        site.files.pop(page.file, None)
    kept = {
        file
        for start in site.files
        if start.startswith("src/pages/") or start == WEBSITE_FILE
        for file in with_imports(site.files, start)
    }
    for file in theirs - kept:
        site.files.pop(file, None)
    for page in gone:
        _drop_texts(site, page.name)


def _drop_texts(site: _Site, name: str) -> None:
    """The texts of the removed page `name`: what it is called, `<name>.…`, which no other
    page reads, and `blog.<name>.…`, the post that it was. One of the page's that the code left on
    the site still names stays all the same: it is a module's that is called like the page
    (`contact`), or the build's checks missed it."""
    for field in PAGE_WORDS:
        site.content.pop(page_key(name, field), None)
    for key in [key for key in site.content if key.startswith(f"blog.{name}.")]:
        del site.content[key]
    if name == "blog":
        return  # the other posts' texts, `blog.<page>.…`, stay with their pages
    code = "\n".join(text for path, text in site.files.items() if path != CONTENT_PATH)
    named = re.findall(rf"""["'`]({re.escape(name)}\.[a-z0-9.-]*)""", code)
    for key in [key for key in site.content if key.startswith(f"{name}.")]:
        if not any(f"{key}.".startswith(one) or one.startswith(f"{key}.") for one in named):
            del site.content[key]


def remove_page(actor: Actor, path: str, *, context=None) -> int:
    """Remove the page at `path`: its entry, its texts, its file and what only that uses."""
    require(actor, EDIT)

    def edit(site: _Site) -> str:
        _remove(site, [path])
        return f"Pages: removed {path}"

    return _change(actor, edit, context).version


def _selected(site: _Site, selection: PageSelection) -> list[str]:
    if selection.paths is not None:
        paths = list(dict.fromkeys(selection.paths))
        for path in paths:
            site.find(path)
        return paths
    return [
        page["path"]
        for page in site.pages
        if selection.filter.matches(_spec(page), site.words(page["name"]))
    ]


def _reorder(site: _Site, paths: list[str]) -> str | None:
    if len(set(paths)) != len(paths):
        repeated = _shown(next(path for path in paths if paths.count(path) > 1))
        raise Refused("invalid", _sentence(REPEATED.format(path=repeated)))
    places = sorted(site.find(path) for path in paths)
    moved = [site.pages[site.find(path)] for path in paths]
    if [site.pages[i] for i in places] == moved:
        return None
    for place, page in zip(places, moved, strict=True):
        site.pages[place] = page
    return "Pages: reordered the menu"


def move_page(
    actor: Actor, path: str, direction: Literal["up", "down"], *, context=None
) -> PageChange:
    """The page at `path` trades places in the menu's order with the one before or after it;
    the first one can't go up, nor the last one down, and the home page is always the first on
    the website: nothing changes then."""
    require(actor, EDIT)

    def edit(site: _Site) -> str | None:
        index = site.find(path)
        other = index - 1 if direction == "up" else index + 1
        if not 0 <= other < len(site.pages):
            return None
        paths = [site.pages[i]["path"] for i in sorted((index, other), reverse=True)]
        return None if "/" in paths else _reorder(site, paths)

    return _change(actor, edit, context)


def _order(selection: PageSelection, action: str | Reorder) -> list[str]:
    """The paths a reorder puts in order: the selection's, or the Reorder's (whose
    selection, if it lists paths, must list the same)."""
    if selection.paths is None:
        raise Refused("invalid", REORDER_BY_PATHS)
    if isinstance(action, Reorder):
        if selection.paths and selection.paths != action.paths:
            raise Refused("invalid", REORDER_TWICE)
        return action.paths
    return selection.paths


def bulk_pages(actor: Actor, selection: PageSelection, action: BulkAction, *, context=None) -> int:
    """change_pages' version number."""
    return change_pages(actor, selection, action, context=context).version


def change_pages(
    actor: Actor, selection: PageSelection, action: BulkAction, *, context=None
) -> PageChange:
    """Publish, unpublish or remove the selected pages, or reorder the menu ("reorder":
    the selection's paths, in their new order), as one new version. A
    mapping (a tool's arguments) is read as a Reorder."""
    require(actor, EDIT)
    if isinstance(action, Mapping):
        try:
            action = Reorder.model_validate(action)
        except ValidationError as error:
            raise _invalid(error) from None
    elif not isinstance(action, Reorder) and action not in BULK_ACTIONS:
        raise Refused("invalid", UNKNOWN_ACTION)
    if action in ("publish", "unpublish"):
        require(actor, PUBLISH)

    def edit(site: _Site) -> str | None:
        if isinstance(action, Reorder) or action == "reorder":
            return _reorder(site, _order(selection, action))
        paths = _selected(site, selection)
        if action == "remove":
            if not paths:
                return None
            _remove(site, paths)
            return f"Pages: removed {_count(len(paths))}"
        status = "published" if action == "publish" else "draft"
        if status == "draft" and "/" in paths:
            raise Refused("home_required", HOME_REQUIRED)
        changed = 0
        for path in paths:
            page = site.pages[site.find(path)]
            if _spec(page).status != status:
                page["status"] = status
                changed += 1
        if not changed:
            return None
        return f"Pages: {action}ed {_count(changed)}"

    return _change(actor, edit, context)
