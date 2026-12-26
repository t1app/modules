"""The shop's orders: looked at, and marked as sent, paid or cancelled. An order's id is its
number, which the owner and the buyer know it by."""

from collections.abc import Callable
from functools import partial

from django_countries import countries
from takeone_core.capabilities import Actor
from takeone_core.contracts.content import (
    Action,
    Can,
    Choice,
    Column,
    ContentType,
    Done,
    Field,
    Filter,
    ListQuery,
)
from takeone_core.money import format_amount

from .. import export, orders
from ..capabilities import ORDERS_MANAGE, ORDERS_VIEW
from ..errors import Refused
from ..models import Order, OrderLine
from .ids import number_of

NUMBER_MAX = 2**31 - 1  # Order.number
STOCK_SHORT = "Paid after its stock ran out: check your stock before sending."
CHECK_STOCK = "Check your stock"  # the same in the list

STATUSES = (
    Choice("awaiting_payment", "Awaiting payment", "warn"),
    Choice("placed", "To send", "info"),
    Choice("paid", "To send", "info"),  # that it is paid, `payment` says
    Choice("sent", "Sent", "good"),
    Choice("cancelled", "Cancelled"),
    Choice("expired", "Expired"),
    Choice("refunded", "Refunded"),
)
# In the filter both kinds of orders to send are one.
TO_SEND = "to_send"
FILTERED = (
    STATUSES[0],
    Choice(TO_SEND, "To send", "info"),
    *(each for each in STATUSES[1:] if each.value not in orders.TO_SEND),
)
PAYMENTS = (
    Choice("awaiting", "Not paid yet", "warn"),
    Choice("on_delivery", "Pays on delivery", "info"),
    Choice("paid", "Paid", "good"),
    Choice("partly_refunded", "Partly refunded", "warn"),
    Choice("refunded", "Refunded"),
    Choice("disputed", "Disputed", "bad"),
    Choice("none", "Not paid"),
)
METHODS = (Choice("online", "Online"), Choice("delivery", "On delivery"))


def _payment(order: Order) -> str:
    """How its payment stands. The actions go by it: an order can be cancelled while this is
    `awaiting` or `on_delivery`, and marked as paid while it is `on_delivery`."""
    if order.disputed:
        return "disputed"
    if order.status == Order.Status.REFUNDED:
        return "refunded"
    if order.refunded_minor > 0:
        return "partly_refunded"
    if order.paid_at:
        return "paid"
    if order.status == Order.Status.AWAITING_PAYMENT:
        return "awaiting"
    if order.status in (Order.Status.CANCELLED, Order.Status.EXPIRED):
        return "none"
    return "on_delivery"


def _listed(order: Order) -> dict:
    """An order in the list: of the buyer only the name."""
    return {
        "id": str(order.number),
        "currency": order.currency,
        "number": f"#{order.number}",
        "buyer": order.name,
        "status": order.status,
        "payment": _payment(order),
        "stock_warning": CHECK_STOCK if order.stock_short else "",
        "total": format_amount(order.total_minor, order.currency),
        "placed_at": order.created_at,
    }


def _line(line: OrderLine, currency: str) -> dict:
    options = f" ({', '.join(line.options)})" if line.options else ""
    sku = f" · {line.sku}" if line.sku else ""
    return {
        "id": str(line.pk),
        "item": f"{line.name}{options}{sku}",
        "price": format_amount(line.unit_minor, currency),
        "quantity": line.quantity,
        "total": format_amount(line.unit_minor * line.quantity, currency),
    }


def _address(order: Order) -> str:
    """The lines a parcel is addressed with, the buyer's phone among them."""
    parts = (
        order.name,
        order.line1,
        order.line2,
        f"{order.postal_code} {order.city}".strip(),
        order.region,
        countries.name(order.country) or order.country,
        order.phone,
    )
    return "\n".join(part for part in parts if part)


def _whole(order: Order) -> dict:
    """The order as the owner sees it. Never its `token`, the buyer's own address."""
    refunded = order.refunded_minor
    return _listed(order) | {
        "stock_warning": STOCK_SHORT if order.stock_short else "",
        "lines": [_line(line, order.currency) for line in order.lines.all()],
        "note": order.note,
        "method": order.payment_method,
        "refunded": format_amount(refunded, order.currency) if refunded else None,
        "paid_at": order.paid_at,
        "sent_at": order.sent_at,
        "email": order.email,
        "address": _address(order),
        "payment_url": order.payment_url or None,
    }


def _list(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    status = query.filters.get("status")
    found, total = orders.list_orders(
        actor,
        q=query.q,
        statuses=orders.TO_SEND if status == TO_SEND else [status] if status else None,
        page=query.page,
        per_page=query.per_page,
    )
    return [_listed(order) for order in found], total


def _get(actor: Actor, item_id: str) -> dict:
    return _whole(orders.get_order(actor, number_of(item_id, NUMBER_MAX)))


def run_each(change: Callable[[Actor, int], Order]) -> Callable[[Actor, list[str]], Done]:
    """The action that makes `change` to each order, by their numbers, so that two selections
    lock the same orders in one order. Of several, those that `change` refuses are passed over.
    Only one that locks no stock may be for a selection (`bulk`): all of it is one
    transaction (takeone_core.content.once), and one that held the stock of several orders could
    wait in a circle with a checkout."""

    def run(actor: Actor, ids: list[str]) -> Done:
        done = 0
        for number in sorted(number_of(item_id, NUMBER_MAX) for item_id in ids):
            try:
                change(actor, orders.order_id(actor, number))
                done += 1
            except Refused:
                if len(ids) == 1:
                    raise
        return Done(done)

    return run


_beside = partial(Field, read_only=True, aside=True)  # in the narrow column

ORDERS = ContentType(
    key="orders",
    one="order",
    many="Orders",
    title_field="number",
    empty="No orders yet.",
    table=export.ORDERS,
    search=True,
    fields=(
        Field(
            key="lines",
            kind="rows",
            label="Items",
            one="item",
            read_only=True,
            fields=(
                Field(key="item", kind="text", label="Item"),
                Field(key="price", kind="money", label="Price"),
                Field(key="quantity", kind="number", label="Quantity"),
                Field(key="total", kind="money", label="Total"),
            ),
        ),
        Field(key="note", kind="long", label="Note from the buyer", read_only=True),
        _beside(key="number", kind="text", label="Order"),
        _beside(key="status", kind="choice", label="Status", choices=STATUSES),
        _beside(key="payment", kind="choice", label="Payment", choices=PAYMENTS),
        _beside(key="stock_warning", kind="text", label="Check before sending"),
        _beside(key="method", kind="choice", label="Way of paying", choices=METHODS),
        _beside(key="total", kind="money", label="Total"),
        _beside(key="refunded", kind="money", label="Refunded"),
        _beside(key="placed_at", kind="datetime", label="Placed"),
        _beside(key="paid_at", kind="datetime", label="Paid"),
        _beside(key="sent_at", kind="datetime", label="Sent"),
        _beside(key="buyer", kind="text", label="Buyer"),
        _beside(key="email", kind="text", label="Email", copy=True),
        _beside(key="address", kind="long", label="Address", copy=True),
        _beside(key="payment_url", kind="link", label="See the payment"),
    ),
    columns=(
        Column(key="number"),
        Column(key="buyer"),
        # The warning is here too, because orders are marked as sent from the list.
        Column(key="status", under="stock_warning"),
        Column(key="payment", minor=True),
        Column(key="total"),
        Column(key="placed_at", minor=True),
    ),
    filters=(Filter(key="status", label="Any status", choices=FILTERED),),
    view=Can(ORDERS_VIEW, _list),
    get=_get,
    actions=(
        Action(
            key="sent",
            label="Mark as sent",
            can=Can(ORDERS_MANAGE, run_each(orders.mark_sent)),
            when=("status", orders.TO_SEND),
            confirm="Mark as sent? You can't undo this.",
            main=True,
            bulk=True,
        ),
        Action(
            key="paid",
            label="Mark as paid",
            can=Can(ORDERS_MANAGE, run_each(orders.mark_paid)),
            when=("payment", ("on_delivery",)),
            confirm="Mark as paid? You can't undo this.",
        ),
        Action(
            key="cancel",
            label="Cancel order",
            can=Can(ORDERS_MANAGE, run_each(orders.cancel)),
            when=("payment", ("awaiting", "on_delivery")),
            confirm="Cancel this order? Its items go back on sale.",
            destructive=True,
        ),
    ),
    attention=orders.to_send,
)
