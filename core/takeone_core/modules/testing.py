"""Test helpers for the module registry (any app's tests may use them): a set of test
modules to declare (`declared_test_modules`) and owner pages in a new version
(`owner_pages`). Not used by the running code."""

from collections.abc import Iterator
from contextlib import contextmanager
from unittest import mock

from takeone_core.capabilities import register
from takeone_core.contracts.content import ContentType
from takeone_core.contracts.declaration import (
    Data,
    Limit,
    ModuleDeclaration,
    Setting,
    Settings,
    declare,
)
from takeone_core.contracts.exports import Export
from takeone_core.contracts.screens import Action, AskAI, Field, Panel
from takeone_core.contracts.testing import declarations_restored, registry_restored
from takeone_core.media import limits
from takeone_core.media.limits import PoolRule
from takeone_core.themes.models import SiteTheme, SiteVersion
from takeone_core.themes.testing import MINIMAL_PROJECT, with_pages

VIEW = "test.notes.view"
EDIT = "test.notes.edit"
SECRET = "test.notes.secret"  # owner only
NOTES_POOL = "notes"  # the photos the notes took over
FULL = "The notes' photos are full ({allowance})."


def _heading_not_nope(old: dict, new: dict) -> str | None:
    return "Choose another heading." if new["heading"] == "nope" else None


def _delete_notes() -> None:
    from notes_testapp.models import Entry, Label, Note  # the test-only tenant app

    for model in (Entry, Label, Note):
        model.objects.all().delete()


def _notes_content() -> tuple[ContentType, ...]:
    from notes_testapp.content import content_types

    return content_types()


def _notes_export() -> Export:
    from notes_testapp.content import export

    return export()


def _notes_panels() -> list[Panel]:
    return [
        Panel(
            key="sync",
            title="Sync",
            path="/notes/sync",
            fields=(
                Field("last", "Last sync", "text"),
                Field("rule", "Rule", "steps"),
                Field("state", "State", "status", choices=(("on", "On"), ("off", "Off"))),
            ),
            actions=(
                Action(
                    "stop",
                    "Stop",
                    "/notes/sync/stop",
                    EDIT,
                    confirm="Stop it?",
                    destructive=True,
                    shown_when=(("state", ("on",)),),
                ),
            ),
            notices=(("synced", "*", "Synced."),),
            asks=(AskAI("set-up", "Set up with AI", "Help me set up my notes"),),
        )
    ]


def _label_picks() -> tuple[tuple[str, str, int], ...]:
    return (("news", "News", 3), ("tips", "Tips", 1))


NOTES = ModuleDeclaration(
    module="notes",
    title="Notes",
    description="Short notes on your site",
    adds=("A notes page", "A menu link"),
    price="€1 a month",
    settings=Settings(
        view_capability=VIEW,
        fields=(
            Setting("shown", "bool", True, "Shown", "Show the notes.", EDIT),
            Setting("per_page", "int", 10, "Per page", "Notes per page.", EDIT, min=1, max=50),
            Setting(
                "order",
                "choice",
                "new",
                "Order",
                "Which first.",
                EDIT,
                choices=(("new", "Newest first"), ("old", "Oldest first")),
            ),
            Setting("heading", "text", "Notes", "Heading", "Above the notes.", EDIT, max_length=20),
            Setting("secret", "text", "", "Secret", "Owner only.", SECRET),
            Setting("prefix", "prefix", "notes", "Address", "Where the notes live.", EDIT),
            Setting(
                "labels", "picks", [], "Labels", "Which labels show.", EDIT, picks=_label_picks
            ),
        ),
        limits=(Limit(key="test.notes.count", label="Notes", unit="count", default=100),),
        validate=_heading_not_nope,
        panels=_notes_panels,
    ),
    content=_notes_content,
    data=Data(export=_notes_export, delete=_delete_notes),
)
BOARD = ModuleDeclaration(
    module="board",
    title="Board",
    depends_on=("notes",),
    settings=Settings(fields=(Setting("prefix", "prefix", "board", "Address", "", EDIT),)),
)
WALL = ModuleDeclaration(module="wall", title="Wall", depends_on=("board",))
# Independent of notes, wanting the same default address; only the owner may view it.
MEMO = ModuleDeclaration(
    module="memo",
    title="Memo",
    settings=Settings(
        view_capability=SECRET, fields=(Setting("prefix", "prefix", "notes", "Address", "", EDIT),)
    ),
)
# Two addresses of its own.
SHELF = ModuleDeclaration(
    module="shelf",
    title="Shelf",
    settings=Settings(
        fields=(
            Setting("index_prefix", "prefix", "shelf", "Index address", "", EDIT),
            Setting("item_prefix", "prefix", "items", "Item address", "", EDIT),
        ),
    ),
)
TEST_MODULES = (NOTES, BOARD, WALL, MEMO, SHELF)


@contextmanager
def declared_test_modules() -> Iterator[None]:
    """TEST_MODULES, their capabilities and the notes' media pool, forgotten afterwards."""
    with registry_restored(), declarations_restored():
        register([VIEW], keys="read")
        register([EDIT], keys="write")
        register([SECRET], keys="none", owner_only=True)
        for decl in TEST_MODULES:
            declare(decl)
        with mock.patch.dict(limits._pools, {NOTES_POOL: PoolRule(lambda: 10**9, False, FULL)}):
            yield


def owner_pages(*pages: tuple[str, str]) -> None:
    """A new (latest) version with the pages / and `pages` = (path, title). Runs in the
    current website."""
    listed = [{"name": "home", "path": "/", "in_nav": True, "title": "Home"}]
    for path, title in pages:
        name = path.strip("/").replace("/", "-")
        listed.append({"name": name, "path": path, "in_nav": True, "title": title})
    files = with_pages(MINIMAL_PROJECT, listed)
    SiteVersion.create_next(SiteTheme.current(), files, label="pages", created_by_action="t")
