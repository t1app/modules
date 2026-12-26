"""The CMS's page tools for the chat's AI (takeone_core.contracts.tools): the owner's pages as
entries (takeone_cms.pages), acting as the AI for the person chatting (`turn.actor`),
never with more rights. Declared in the CMS's declaration (`tools`, `guide`): the CMS is
always on, so they are always offered. A missing capability and the CMS's refusals come
back as error results with their messages.

A change (a rename, a new title, a page in or out of the menu, publishing, removing,
reordering) makes one new version of the site's files, queued for its build: free, with
no AI call (the build posts "v<n>: <label>" in the chat once it is built). The turn goes
with it as the site change's context (`turn.context`); the platform refuses the tools of a
turn it gave up on before they run. The pages' titles and descriptions reach the model
framed as data.
"""

import json
from functools import cache
from typing import Literal

from pydantic import Field
from takeone_core.contracts.tools import Answer, StrictIn, Tool, Turn, ok
from takeone_core.prompt_data import framed
from takeone_core.themes.models import SiteTheme, SiteVersion

from . import pages
from .pages import PageFilter, PagePatch, PageSelection

WORKING = "Working on the pages…"

PATH_MAX = 200


_In = StrictIn  # no other fields, no coercion


class PageChange(_In):
    """The fields to change (`path` renames the page); null fields stay as they are."""

    path: str | None = Field(default=None, max_length=PATH_MAX)
    title: str | None = None
    seo_title: str | None = None
    description: str | None = None
    in_nav: bool | None = None
    status: Literal["draft", "published"] | None = None


class ListPages(_In):
    q: str = Field(max_length=pages.Q_MAX, description="Words in an address, title or description.")
    status: Literal["draft", "published"] | None = None


class UpdatePage(_In):
    path: str = Field(max_length=PATH_MAX, description="The page's address now, like /about/.")
    patch: PageChange


class RemovePage(_In):
    path: str = Field(max_length=PATH_MAX)


class BulkPages(_In):
    paths: list[str] = Field(
        max_length=pages.SELECTION_MAX,
        description="The pages; for reorder, the pages to put in this order (their places "
        "in the menu are kept; the others stay).",
    )
    action: Literal["publish", "unpublish", "remove", "reorder"]


def _made(number: int, before: int | None, note: str = "") -> Answer:
    """The result of a change: the version it made, or that nothing changed."""
    if number == before:
        return ok("Nothing changed.")
    version = SiteVersion.objects.get(site=SiteTheme.current(), number=number)
    text = f"Saved. v{version.number}: {version.label} (free)."
    return ok(f"{text} {note}".strip(), version)


def _base_number() -> int | None:
    base = SiteVersion.latest(SiteTheme.current())
    return base.number if base is not None else None


def _list(turn: Turn, data: ListPages) -> Answer:
    found = pages.list_pages(turn.actor, PageFilter(q=data.q, status=data.status))
    listed = [
        {
            "path": p.path,
            "title": p.title,
            "seo_title": p.seo_title,
            "description": p.description,
            "in_nav": p.in_nav,
            "order": p.order,
            "status": p.status,
        }
        for p in found
    ]
    head = f"{len(listed)} page{'s' if len(listed) != 1 else ''}."
    return ok(framed(head, [("pages", json.dumps(listed, ensure_ascii=False, indent=1))]))


def _update(turn: Turn, data: UpdatePage) -> Answer:
    before = _base_number()
    patch = PagePatch(**data.patch.model_dump(exclude_none=True))
    change = pages.change_page(turn.actor, data.path, patch, context=turn.context)
    return _made(change.version, before, change.notice)


def _remove(turn: Turn, data: RemovePage) -> Answer:
    before = _base_number()
    return _made(pages.remove_page(turn.actor, data.path, context=turn.context), before)


def _bulk(turn: Turn, data: BulkPages) -> Answer:
    before = _base_number()
    selection = PageSelection(paths=data.paths)
    return _made(pages.bulk_pages(turn.actor, selection, data.action, context=turn.context), before)


@cache
def tools() -> list[Tool]:
    """The CMS's page tools, in a fixed order."""
    return [
        Tool(
            "cms_list_pages",
            "List the site's pages (address, title, search title, description, in the menu, "
            "menu order, draft or published), by words (q) and status. Free.",
            ListPages,
            run=_list,
            working=WORKING,
        ),
        Tool(
            "cms_update_page",
            "Rename a page (a new address), change its title, search title or description, "
            "put it in or out of the menu, or publish or unpublish it, as a new version. "
            "Free, no rebuild of its content: to change what a page says, edit its file.",
            UpdatePage,
            strict=False,
            run=_update,
            working=WORKING,
        ),
        Tool(
            "cms_remove_page",
            "Remove a page (its entry and its file) as a new version. Home can't be removed. Free.",
            RemovePage,
            run=_remove,
            working=WORKING,
        ),
        Tool(
            "cms_bulk_pages",
            "Publish, unpublish or remove several pages, or reorder the menu, as one new "
            "version. Free.",
            BulkPages,
            run=_bulk,
            working=WORKING,
        ),
    ]
