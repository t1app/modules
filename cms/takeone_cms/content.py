"""What the owner manages of the website's pages, in the panel and through the API: the pages as
entries (takeone_core.contracts.content). The rules are in pages.py; a page's address and what
it says are changed in the chat."""

from collections.abc import Callable

from takeone_core.capabilities import Actor, require
from takeone_core.contracts.content import (
    RESERVED,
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
from takeone_core.rows import page_at
from takeone_core.themes.project import PARAM

from . import pages
from .pages import EDIT, PUBLISH, VIEW, PageEntry, PageFilter, PagePatch, PageSelection, Refused

NO_PAGE = "This page doesn't exist (it may have been removed)."
NONE_FITS = "This doesn't apply to what you chose."
HOME_KEPT = "Your home page stays as it is: every website needs one."

STRUCTURES = (Choice("multi", "Each page by itself"), Choice("single", "All on one page"))
STATUSES = (Choice("published", "Published", "good"), Choice("draft", "Draft"))


def page_id(path: str) -> str:
    """The page's id: its address with `_` between its parts, `_` for the home page. No two
    addresses share one: an address has small letters, digits and `-` alone, so neither a
    capital letter nor an `_` at the end is any other's."""
    name = path.strip("/").replace(PARAM, "SLUG").replace("/", "_")
    return f"{name}_" if name in RESERVED or not name else name


def _all(actor: Actor, wanted: PageFilter | None = None) -> list[PageEntry]:
    """The pages in the menu's order; none before the site is first made."""
    try:
        return pages.list_pages(actor, wanted or PageFilter())
    except Refused as refused:
        if refused.code == "no_version":
            return []
        raise


def _entry(actor: Actor, id: str) -> PageEntry:
    for page in _all(actor):
        if page_id(page.path) == id:
            return page
    raise Refused("not_found", NO_PAGE)


def _out(page: PageEntry, structure: str) -> dict:
    return {
        "id": page_id(page.path),
        "title": page.title,
        "path": page.path,
        "seo_title": page.seo_title,
        "description": page.description,
        "in_nav": page.in_nav,
        "status": page.status,
        "structure": structure,
    }


def _list(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    found = _all(actor, PageFilter(q=query.q, **query.filters))
    at = page_at(query.page, query.per_page, total=len(found))
    shown = found[at.rows]
    structure = pages.structure(actor) if shown else ""
    return [_out(page, structure) for page in shown], len(found)


def _get(actor: Actor, id: str) -> dict:
    return _out(_entry(actor, id), pages.structure(actor))


def _edit(actor: Actor, id: str, changes: dict, *, context=None) -> Saved:
    require(actor, EDIT)
    path, patch = _entry(actor, id).path, PagePatch(**changes)
    change = pages.change_page(actor, path, patch, context=context)
    return Saved(_get(actor, id), version=change.new_version)


def _move(actor: Actor, id: str, direction: str, *, context=None) -> Done:
    require(actor, EDIT)
    change = pages.move_page(actor, _entry(actor, id).path, direction, context=context)
    return Done(int(change.made), version=change.new_version)


def _shown_as(structure: str) -> Callable[..., Done]:
    """The whole website on one page, or each page at its own address: from any page."""

    def run(actor: Actor, ids: list[str], *, context=None) -> Done:
        change = pages.set_structure(actor, structure, context=context)
        return Done(int(change.made), change.notice, change.new_version)

    return run


def _all_at_once(action: str, fits: Callable[[PageEntry], bool]) -> Callable[..., Done]:
    """`action` for those of the chosen pages it fits, as one new version of the site."""

    def run(actor: Actor, ids: list[str], *, context=None) -> Done:
        require(actor, EDIT)
        if action != "remove":
            require(actor, PUBLISH)
        chosen = [page for page in _all(actor) if page_id(page.path) in ids]
        paths = [page.path for page in chosen if fits(page)]
        home_kept = any(page.path == "/" and not fits(page) for page in chosen)
        if not paths:
            if home_kept and action != "publish":
                raise Refused("home_required", pages.HOME_REQUIRED)
            raise Refused("invalid", NONE_FITS)
        change = pages.change_pages(actor, PageSelection(paths=paths), action, context=context)
        notice = HOME_KEPT if home_kept and action != "publish" else ""
        return Done(len(paths), notice, change.new_version)

    return run


PAGES = ContentType(
    key="pages",
    one="page",
    many="Pages",
    title_field="title",
    table="pages",
    note="Visitors see your changes after the next Deploy. What a page says, and its address, "
    "you change in the app.",
    empty="No pages yet. They are here once your website is made.",
    search=True,
    fields=(
        Field(key="title", kind="text", label="Name", required=True, max_length=120),
        Field(
            key="seo_title",
            kind="text",
            label="Search title",
            help="The page's name in search engines. Empty: its own name.",
            max_length=70,
        ),
        Field(
            key="description",
            kind="long",
            label="Description",
            help="Shown below the name in search engines.",
            max_length=300,
        ),
        Field(key="path", kind="text", label="Address", read_only=True, aside=True),
        Field(key="in_nav", kind="bool", label="In the menu", aside=True),
        Field(
            key="status",
            kind="choice",
            label="Status",
            choices=STATUSES,
            read_only=True,
            aside=True,
        ),
        Field(
            key="structure",
            kind="choice",
            label="The website",
            help="The same for every page.",
            choices=STRUCTURES,
            read_only=True,
            aside=True,
        ),
    ),
    columns=(
        Column(key="title"),
        Column(key="path", minor=True),
        Column(key="in_nav", minor=True),
        Column(key="status"),
    ),
    filters=(
        Filter(key="status", label="Any status", choices=STATUSES),
        Filter(key="in_nav", label="In the menu"),
    ),
    view=Can(VIEW, _list),
    get=_get,
    edit=Can(EDIT, _edit, context=True),
    delete=Can(EDIT, _all_at_once("remove", lambda page: page.path != "/"), context=True),
    move=Can(EDIT, _move, context=True),
    actions=(
        Action(
            key="publish",
            label="Publish",
            can=Can(
                PUBLISH,
                _all_at_once("publish", lambda page: page.status == "draft"),
                context=True,
            ),
            when=("status", ("draft",)),
            main=True,
            bulk=True,
        ),
        Action(
            key="unpublish",
            label="Unpublish",
            can=Can(
                PUBLISH,
                _all_at_once(
                    "unpublish", lambda page: page.status == "published" and page.path != "/"
                ),
                context=True,
            ),
            when=("status", ("published",)),
            bulk=True,
        ),
        Action(
            key="one-page",
            label="Turn the website into one page",
            can=Can(EDIT, _shown_as("single"), context=True),
            when=("structure", ("multi",)),
            confirm="The pages in your menu then stand under each other on one page, and the "
            "menu goes to each of them. Nothing is lost: you can turn it back at any time.",
        ),
        Action(
            key="several-pages",
            label="Turn the website into several pages",
            can=Can(EDIT, _shown_as("multi"), context=True),
            when=("structure", ("single",)),
            confirm="Each page in your menu then has its own address again. Nothing is lost: you "
            "can turn it back at any time.",
        ),
    ),
)
