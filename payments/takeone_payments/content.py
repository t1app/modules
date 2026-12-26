"""What the owner sees of the payments, in the panel and through the API: the payments
(takeone_core.contracts.content), only to look at. A refund is made at the provider; the account
there is a card in the module's settings (declaration.py)."""

from takeone_core.capabilities import Actor
from takeone_core.contracts.content import (
    Can,
    Choice,
    Column,
    ContentType,
    Field,
    Filter,
    ListQuery,
)
from takeone_core.contracts.declaration import declaration
from takeone_core.money import format_amount

from . import service
from .capabilities import VIEW
from .models import Payment
from .providers import provider

# A payment's states, and an open dispute, which matters more than any of them.
STATUSES = (
    Choice("open", "Waiting for payment", "warn"),
    Choice("paid", "Paid", "good"),
    Choice("failed", "Failed"),
    Choice("expired", "Expired"),
    Choice("partially_refunded", "Partly refunded", "warn"),
    Choice("refunded", "Refunded"),
    Choice(service.DISPUTED, "Disputed", "bad"),
)


def _asker(module: str) -> str:
    """The title of the module that asked for the payment; its name when it is gone."""
    try:
        return declaration(module).title
    except KeyError:
        return module


def _provider(key: str) -> str:
    try:
        return provider(key).title
    except KeyError:
        return key


def _listed(payment: Payment) -> dict:
    return {
        "id": payment.id,
        "currency": payment.currency,
        "about": payment.label or f"{_asker(payment.module)} {payment.ref}",
        "status": service.DISPUTED if payment.disputed else payment.state,
        "amount": format_amount(payment.amount_minor, payment.currency),
        "created_at": payment.created_at,
    }


def _list(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    found, total = service.list_payments(
        actor, status=query.filters.get("status"), page=query.page, per_page=query.per_page
    )
    return [_listed(payment) for payment in found], total


def _get(actor: Actor, payment_id: str) -> dict:
    payment = service.get_payment(actor, payment_id)
    refunded = payment.refunded_minor
    return _listed(payment) | {
        "refunded": format_amount(refunded, payment.currency) if refunded else None,
        "provider": _provider(payment.provider),
        "url": payment.provider_url or None,
    }


PAYMENTS = ContentType(
    key="payments",
    one="payment",
    many="Payments",
    title_field="about",
    table="payments",
    note="Refund a payment where it was made: open it, then “See the payment”.",
    empty="No payments yet.",
    fields=(
        Field(key="about", kind="text", label="For", read_only=True),
        Field(key="status", kind="choice", label="Status", choices=STATUSES, read_only=True),
        Field(key="amount", kind="money", label="Amount", read_only=True),
        Field(key="refunded", kind="money", label="Refunded", read_only=True),
        Field(key="created_at", kind="datetime", label="Date", read_only=True),
        Field(key="provider", kind="text", label="Paid through", read_only=True),
        Field(key="url", kind="link", label="See the payment"),
    ),
    columns=(
        Column(key="about"),
        Column(key="status"),
        Column(key="amount"),
        Column(key="created_at", minor=True),
    ),
    filters=(Filter(key="status", label="Any status", choices=STATUSES),),
    view=Can(VIEW, _list),
    get=_get,
)
