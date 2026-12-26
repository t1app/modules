"""The mail module's entry in the module catalogue. Off by default: the website's mail leaves
through take.one's sender. On, the owner may connect an account of their own in Settings, Mail
(one card per mail service), and once its domain is verified the website's mail leaves through
it. Its data download is accounts.csv, without the key; deleting its data forgets the account."""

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
from .models import MailAccount

ACCOUNT_COLUMNS = (
    Column("provider", "provider", "text"),
    Column("from_email", "from_email", "text"),
    Column("domain", "domain", "text"),
    Column("domain_state", "domain_state", "text"),
    Column("connected_at", "connected_at", "datetime"),
    Column("checked_at", "checked_at", "datetime"),
    Column("refused_at", "refused_at", "datetime"),
)
STATES = (
    ("not_connected", "Not connected"),
    ("pending", "Waiting for the DNS records"),
    ("verified", "Verified: the website's mail leaves through it"),
    ("failed", "The DNS records weren't found"),
    ("refused", "The key was refused"),
)
CONNECTED = ("pending", "verified", "failed", "refused")
CONFIRM_DISCONNECT = (
    "Disconnect the account? Its key is forgotten, and the website's mail goes through "
    "take.one's sender again."
)


def _accounts(after):
    """The account, without its key: what it sends from and how its domain stands."""
    found, after = page(MailAccount.objects.all(), after, "connected_at", "pk")
    return [{c.key: getattr(a, c.key) for c in ACCOUNT_COLUMNS} for a in found], after


def _export() -> Export:
    return Export(
        capability=VIEW,
        tables=(
            Table(
                "accounts",
                "Mail accounts",
                ACCOUNT_COLUMNS,
                _accounts,
                models=("MailAccount",),
                unlisted="The account is a setting: its card is in Settings, Mail.",
            ),
        ),
        private={
            "MessageRoute": "Which website a message belongs to, on the platform's side.",
            "SeenEvent": "Which of a mail service's calls were taken in already.",
        },
    )


def delete_all() -> None:
    """Forget the account and its key."""
    MailAccount.objects.all().delete()


def _forget_old() -> None:
    from .senders import forget_old_routes

    forget_old_routes()


def _owner_router(prefix, actor_of):
    from .api.owner import build_router

    return build_router(prefix, actor_of=actor_of)


def _connects() -> tuple[Action, ...]:
    """Connect on each service's card, with what that service's key is (`key_help`)."""
    from .providers import providers

    return tuple(
        Action(
            f"connect-{name}",
            "Connect",
            f"/mail/{name}/connect",
            MANAGE,
            shown_when=(("key", (name,)), ("state", ("not_connected",))),
            inputs=(
                Input(
                    "key",
                    "API key",
                    "secret",
                    help=f"{found.key_help} It is kept sealed and shown only by its last four "
                    "characters.",
                ),
                Input(
                    "from_email",
                    "Send from",
                    help="An address on your own domain, like hello@yourdomain.com.",
                ),
            ),
        )
        for name, found in providers().items()
    )


def _panels() -> list[Panel]:
    """One card per mail service: its state, which sender the website uses now, the DNS records;
    Connect (asks for the key and the address), Check and Disconnect."""
    return [
        Panel(
            "account",
            "Your own mail account",
            path="/mail/status",
            items_key="providers",
            fields=(
                Field("title", "Service", "text"),
                Field("key", "Service key", "text", hidden=True),  # the actions' {key}
                Field("state", "Status", "status", choices=STATES),
                Field("using", "Sending now through", "text"),
                Field("from_email", "Sends from", "text"),
                Field("key_hint", "API key", "text"),
                Field("records", "DNS records to add at your domain", "lines"),
                Field("checked_at", "Last checked", "text"),
            ),
            actions=(
                *_connects(),
                Action("check", "Check", "/mail/check", MANAGE, shown_when=(("state", CONNECTED),)),
                Action(
                    "disconnect",
                    "Disconnect",
                    "/mail/disconnect",
                    MANAGE,
                    confirm=CONFIRM_DISCONNECT,
                    destructive=True,
                    shown_when=(("state", CONNECTED),),
                ),
            ),
        )
    ]


def _tools():
    from .assistant import tools

    return tools()


MAIL = ModuleDeclaration(
    module="mail",
    title="Mail",
    description="Send the website's emails from your own domain, through your own mail account",
    adds=("Emails to visitors and clients from your own address, through your Resend account",),
    settings=Settings(view_capability=VIEW, panels=_panels),
    doors=Doors(owner=_owner_router),
    data=Data(
        export=_export,
        delete=delete_all,
        keeps={
            "MessageRoute": "The platform's, so that a late bounce still finds the website.",
            "SeenEvent": "The platform's, and gone within ten minutes.",
        },
        stays={
            "MailAccount": "Its key is sealed with this platform's key: on a server of one's "
            "own, the owner connects the account again.",
        },
    ),
    # On a suspended website too: a route names a message sent to a person.
    sweeps=(Sweep("forget_routes", "daily", _forget_old, suspended=True),),
    assistant=Assistant(tools=_tools, guide=lambda: text_beside(__file__, "guide.md")),
)
