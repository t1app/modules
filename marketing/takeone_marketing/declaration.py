"""The marketing module's entry in the module catalogue. Off by default; left out, or with no
app connected, the client book works as it does alone. On, the owner connects a marketing app
in Settings, Marketing (one card an app: Mailchimp first), chooses the list to keep in step,
and the book and the list keep in step both ways in jobs (sync.py): people, their consent (a
stop either side is a stop on both) and tags, and each happening as the app's event. Whether
the app's automations send the follow-ups instead of the clients' rules is chosen in Settings,
Clients (contracts.audience). Its download is connections.csv, without the token; deleting its
data forgets the connection, and the webhook there is still taken away."""

from __future__ import annotations

from takeone_core.contracts.declaration import (
    Assistant,
    Data,
    Doors,
    ModuleDeclaration,
    Settings,
    text_beside,
)
from takeone_core.contracts.exports import Column, Export, Table, page
from takeone_core.contracts.modules import Sweep
from takeone_core.contracts.screens import Action, Field, Input, Panel

from .capabilities import MANAGE, VIEW
from .models import Connection

CONNECTION_COLUMNS = (
    Column("provider", "provider", "text"),
    Column("account", "account", "text"),
    Column("audience_name", "list", "text"),
    Column("app_sends", "app_sends_follow_ups", "bool"),
    Column("connected_at", "connected_at", "datetime"),
    Column("synced_at", "synced_at", "datetime"),
)
CONFIRM_DISCONNECT = (
    "Disconnect the app? Its access is forgotten and nothing more is kept in step: a client who "
    "stops your emails here is no longer stopped there, and the app's automations may still "
    "email them, so turn those off there. Your rules here send the follow-ups again. The people "
    "in the app stay there; clients you deleted here and not yet there are deleted there when "
    "you connect it again."
)
CONFIRM_LIST = (
    "Keep your clients in step with this list? Your clients who may be emailed are added to it, "
    "and its people come into your client book."
)
CONNECTED = "Connected. Choose the list to keep in step with your clients."
CANCELLED = "Not connected: you said no at the app."
CONNECT_FAILED = "The app couldn't be connected. Try again in a minute."


def _connections(after):
    """The connection, without its token: the app, the account and the list."""
    found, after = page(Connection.objects.all(), after, "connected_at", "pk")
    return [{c.key: getattr(x, c.key) for c in CONNECTION_COLUMNS} for x in found], after


def _export() -> Export:
    return Export(
        capability=VIEW,
        tables=(
            Table(
                "connections",
                "Marketing apps",
                CONNECTION_COLUMNS,
                _connections,
                models=("Connection",),
                unlisted="The connection is a setting: its card is in Settings, Marketing.",
            ),
        ),
        private={
            "Pending": "Happenings waiting to be told to the app: the client book has them.",
            "StopRetry": "Stops waiting to be told to the app again: the client book has them.",
            "Batch": "Which of the book's people went in a batch the app runs.",
            "Erase": "People deleted here, waiting to be deleted in the app.",
            "Farewell": "A disconnected app's sealed access, until its webhook is taken away.",
            "HookRoute": "Which website a webhook is for, on the platform's side.",
            "ConnectNonce": "The connect trips under way, on the platform's side.",
        },
    )


def _delete() -> None:
    from .service import delete_all

    delete_all()


def _owner_router(prefix, actor_of):
    from .api.owner import build_router

    return build_router(prefix, actor_of=actor_of)


def _by(key: bool) -> tuple[str, ...]:
    """The apps that connect by the owner's key, or by a trip there and back."""
    from .providers import providers
    from .service import by_key

    return tuple(name for name, app in providers().items() if by_key(app) == key)


def _key_connects() -> tuple[Action, ...]:
    """Connect on the card of each app that takes the owner's key, asking for it first."""
    from .providers import providers
    from .service import by_key

    return tuple(
        Action(
            f"connect-{name}",
            "Connect",
            f"/marketing/{name}/key",
            MANAGE,
            shown_when=(("key", (name,)), ("state", ("not_connected", "refused"))),
            inputs=(
                Input(
                    "key",
                    "API key",
                    "secret",
                    help=f"{getattr(app, 'key_help', 'An API key from your account.')} It is "
                    "kept sealed and never shown.",
                ),
            ),
        )
        for name, app in providers().items()
        if by_key(app)
    )


def _refuse_off():
    from .service import refuse_off

    return refuse_off()


def _panels() -> list[Panel]:
    from .service import CONNECTED as ON
    from .service import STATES

    return [
        Panel(
            "apps",
            "Your marketing app",
            path="/marketing/status",
            items_key="apps",
            fields=(
                Field("title", "App", "text"),
                Field("key", "App key", "text", hidden=True),  # the actions' {key}
                Field("state", "Status", "status", choices=STATES),
                Field("account", "Account", "text"),
                Field("audience", "Kept in step with the list", "text"),
                Field("sends", "Follow-ups come from (Settings, Clients)", "text"),
                Field("synced_at", "Last kept in step", "text"),
                Field("counts", "So far", "lines"),
                Field("failed", "What failed", "text"),
            ),
            actions=(
                Action(
                    "connect",
                    "Connect",
                    "/marketing/{key}/connect",
                    MANAGE,
                    go=True,
                    shown_when=(("key", _by(False)), ("state", ("not_connected", "refused"))),
                ),
                *_key_connects(),
                Action(
                    "read-lists",
                    "Read my lists again",
                    "/marketing/lists/read",
                    MANAGE,
                    shown_when=(("state", ("choose_list", "syncing", "ready")),),
                ),
                Action(
                    "sync",
                    "Keep in step now",
                    "/marketing/sync",
                    MANAGE,
                    shown_when=(("state", ("syncing", "ready")),),
                ),
                Action(
                    "disconnect",
                    "Disconnect",
                    "/marketing/disconnect",
                    MANAGE,
                    confirm=CONFIRM_DISCONNECT,
                    destructive=True,
                    shown_when=(("state", ON),),
                ),
            ),
            notices=(
                ("connected", "1", CONNECTED),
                ("error", "cancelled", CANCELLED),
                ("error", "*", CONNECT_FAILED),
            ),
        ),
        Panel(
            "lists",
            "Your lists there",
            path="/marketing/lists",
            items_key="audiences",
            fields=(
                Field("id", "List id", "text", hidden=True),  # the action's {id}
                Field("name", "List", "text"),
                Field("members", "People", "text"),
                Field("chosen", "Kept in step", "status", choices=(("yes", "Yes"), ("no", "No"))),
            ),
            actions=(
                Action(
                    "choose",
                    "Keep in step with this list",
                    "/marketing/lists/{id}/choose",
                    MANAGE,
                    confirm=CONFIRM_LIST,
                    shown_when=(("chosen", ("no",)),),
                ),
            ),
        ),
    ]


def _sync():
    from .sync import run_sync

    return run_sync()


def _farewell():
    from .sync import run_farewell

    return run_farewell()


def _tools():
    from .assistant import tools

    return tools()


MARKETING = ModuleDeclaration(
    module="marketing",
    title="Marketing",
    description="Keep your client book in step with your marketing app, such as Mailchimp",
    adds=(
        "Your clients, their consent and tags kept in step with your Mailchimp list",
        "Each happening as a Mailchimp event, so your automations there keep working",
    ),
    depends_on=("clients",),
    refuse_off=_refuse_off,  # not while an app is connected: disconnect first
    settings=Settings(view_capability=VIEW, panels=_panels),
    doors=Doors(owner=_owner_router),
    data=Data(
        export=_export,
        delete=_delete,
        keeps={
            "Farewell": "Until the app's webhook is taken away there, within the hour.",
            "Erase": "Addresses deleted here, to delete in the app when it is connected again.",
            "HookRoute": "The platform's: gone with the connection.",
            "ConnectNonce": "The platform's, and gone within minutes.",
        },
        stays={
            "Connection": "Its token is this platform's OAuth app's: on a server of one's own, "
            "the owner connects the app again.",
            "Farewell": "A sealed token of this platform's OAuth app.",
            "Pending": "Happenings waiting for this platform's connection.",
            "StopRetry": "Stops waiting for this platform's connection.",
            "Batch": "Batches of this platform's connection.",
            "Erase": "Deletes waiting for this platform's connection.",
        },
    ),
    sweeps=(
        Sweep("sync", "hourly", _sync, while_off=False),
        Sweep("farewell", "daily", _farewell),
    ),
    assistant=Assistant(tools=_tools, guide=lambda: text_beside(__file__, "guide.md")),
)
