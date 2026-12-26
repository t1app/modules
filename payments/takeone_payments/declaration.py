"""The payments module's entry in the module catalogue. Off by default; it declares no
settings, and its section in Settings shows the Stripe card. Its data download is
payments.csv and accounts.csv; deleting its data keeps a still connected account."""

from __future__ import annotations

from django.db import transaction
from takeone_core.contracts.declaration import (
    Assistant,
    Data,
    Doors,
    ModuleDeclaration,
    Settings,
    text_beside,
)
from takeone_core.contracts.exports import IN_REQUEST_MAX, Column, Export, Table, page
from takeone_core.contracts.screens import Action, Field, Panel

from .capabilities import MANAGE, VIEW
from .copy import (
    ACCOUNT_STATES,
    CANCELLED,
    CONFIRM_DISCONNECT,
    CONNECT_FAILED,
    CONNECTED,
)
from .models import Payment, PaymentEvent, ProviderAccount

PAYMENT_COLUMNS = (
    Column("id", "id", "text"),
    Column("provider", "provider", "text"),
    Column("module", "module", "text"),
    Column("ref", "ref", "text"),
    Column("amount_minor", "amount", "money", currency_key="currency"),
    Column("currency", "currency", "text"),
    Column("state", "state", "text"),
    Column("refunded_minor", "refunded", "money", currency_key="currency"),
    Column("disputed", "disputed", "bool"),
    Column("provider_ref", "provider_ref", "text"),
    Column("provider_payment_ref", "provider_payment_ref", "text"),
    Column("created_at", "created_at", "datetime"),
    Column("updated_at", "updated_at", "datetime"),
)
ACCOUNT_COLUMNS = (
    Column("provider", "provider", "text"),
    Column("account_id", "account_id", "text"),
    Column("display_name", "display_name", "text"),
    Column("state", "state", "text"),
    Column("connected_at", "connected_at", "datetime"),
    Column("disconnected_at", "disconnected_at", "datetime"),
)


def _payments(after):
    """The payments, oldest first."""
    found, after = page(Payment.objects.all(), after, "created_at", "pk")
    return [{c.key: getattr(p, c.key) for c in PAYMENT_COLUMNS} for p in found], after


def _accounts(after):
    """The provider accounts, connected or not, in the order they were connected."""
    found, after = page(ProviderAccount.objects.all(), after, "connected_at", "pk")
    return [{c.key: getattr(a, c.key) for c in ACCOUNT_COLUMNS} for a in found], after


def _export() -> Export:
    return Export(
        capability=VIEW,
        tables=(
            Table(
                "payments",
                "Payments",
                PAYMENT_COLUMNS,
                _payments,
                large=lambda: Payment.objects.count() > IN_REQUEST_MAX,
                models=("Payment",),
            ),
            Table(
                "accounts",
                "Accounts",
                ACCOUNT_COLUMNS,
                _accounts,
                models=("ProviderAccount",),
                unlisted="The account is a setting: its card is in Settings, Payments.",
            ),
        ),
        private={
            "PaymentEvent": "Which of the provider's messages were handled already.",
            "AccountRoute": "Which website a provider account belongs to, on the platform's side.",
            "ConnectNonce": "A one-time secret of an account being connected.",
        },
    )


def delete_all() -> None:
    """Delete the payments and the events seen, and the disconnected accounts. A still
    connected account stays: the owner disconnects it in Settings, Payments."""
    with transaction.atomic():
        Payment.objects.all().delete()
        PaymentEvent.objects.all().delete()
        ProviderAccount.objects.filter(state=ProviderAccount.State.DISCONNECTED).delete()


def _owner_router(prefix, actor_of):
    from .api.dashboard import build_router

    return build_router(prefix, actor_of=actor_of)


def _panels() -> list[Panel]:
    """The Stripe card: its state, Connect (to Stripe's page and back with `?connected=1`
    or `?error=…`) and Disconnect (asked once more)."""
    return [
        Panel(
            "account",
            "Card payments",
            path="/payments/status",
            items_key="providers",
            fields=(
                Field("title", "Provider", "text"),
                Field("key", "Provider key", "text", hidden=True),  # the actions' {key}
                Field("state", "Status", "status", choices=ACCOUNT_STATES),
                Field("display_name", "Account", "text"),
                Field("dashboard_url", "Open Stripe dashboard", "link"),
                Field("note", "Good to know", "lines"),
            ),
            actions=(
                Action(
                    "connect",
                    "Connect",
                    "/payments/{key}/connect",
                    MANAGE,
                    go=True,
                    shown_when=(("state", ("not_connected", "needs_details")),),
                ),
                Action(
                    "disconnect",
                    "Disconnect",
                    "/payments/{key}/disconnect",
                    MANAGE,
                    confirm=CONFIRM_DISCONNECT,
                    destructive=True,
                    shown_when=(("state", ("needs_details", "ready", "restricted")),),
                ),
            ),
            notices=(
                ("connected", "1", CONNECTED),
                ("error", "cancelled", CANCELLED),
                ("error", "*", CONNECT_FAILED),
            ),
        )
    ]


def _content():
    from .content import PAYMENTS as payments

    return (payments,)


def _tools():
    from .assistant import tools

    return tools()


PAYMENTS = ModuleDeclaration(
    module="payments",
    title="Payments",
    description="Take payments for your shop through Stripe",
    adds=("Payments by card and the other methods your Stripe account offers",),
    settings=Settings(view_capability=VIEW, panels=_panels),
    doors=Doors(owner=_owner_router),
    content=_content,
    data=Data(
        export=_export,
        delete=delete_all,
        keeps={
            "ProviderAccount": "A connected account stays until the owner disconnects it.",
            "AccountRoute": "The platform's, so that a late refund still finds the website.",
            "ConnectNonce": "The platform's, and gone within minutes.",
        },
        stays={
            "ProviderAccount": "It is connected to this platform; there, one's own key collects.",
        },
    ),
    assistant=Assistant(tools=_tools, guide=lambda: text_beside(__file__, "guide.md")),
)
