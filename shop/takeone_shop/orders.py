"""Orders: placing one, and what its payment's outcome does to it and its stock.

- **The checkout** (`checkout`, the site's door): settles how the order is paid (`online`
  or `delivery`, one the shop offers now) and places it. An order on delivery is done
  then. For one paid online it commits, then asks payments to collect it (a call out, made
  holding no lock); if that fails the order is abandoned (cancelled, its stock released).
- **Placing** (`place_order`) locks the variants in id order, takes
  the prices from the database (never from the cart), refuses lines that can't be
  bought (`ShortLines`, naming each with how many can be) and holds the tracked stock
  in `reserved` while the order awaits payment. An order on delivery asks nothing of
  payments: its stock is sold at once, under the same locks, and both emails go.
- **Limits on delivery** (`_count_on_delivery`): such an order costs its sender nothing,
  yet takes stock and emails the address they typed. So few are taken in an hour from one
  IP address and for one email; paying online is never held up by these.
- **On delivery** the owner marks the order as sent and as paid (`paid_at`; the status
  stays), in either order, or cancels it while it isn't paid: what each line took
  (`OrderLine.taken`) is put back, once. An order paid online is never put back.
- **The outcome** (`on_payment`, the declaration's, delivered by the payments module
  in the website's schema): paid sells the stock (a `sale` by checkout), expired or
  failed release it, refunds and disputes are recorded. Each is idempotent: it looks
  at the order's status first. A payment that lands after the sweep released the
  stock still counts; it takes only stock nobody else holds and is flagged
  `stock_short` for the owner, and stock never goes below zero.
- **Happenings** (contracts.happenings): an order on delivery tells `shop.order_placed` once
  it is placed, and every order `shop.order_paid` once it is paid (online, or the owner's
  `mark_paid` of one on delivery), each after the commit and once per order (its id is the
  key). Each carries the buyer, the website's language they ordered in, and the total and
  number. What they said of emails at checkout (the box: ticked `client`, unticked `stopped`,
  a checkout that didn't ask "") is kept on the order and goes with `shop.order_paid` only:
  an order on delivery that is never paid puts the buyer in the book without a word on
  emails.
- **The sweep** (`release_stale`) releases orders still awaiting payment 45 minutes after
  they were placed (the payment page lasts 30). Each order asks for it as it is placed
  (`visit_me`); an hourly round is the net.

Each line records what it reserved (`OrderLine.reserved`), and exactly that is given
back or sold, whatever its variant's tracking is by then; a line holds it only while
the order's status is `awaiting_payment`.
Locks are always taken in one order (the limits' counts on delivery, an existing order's
row, then its variants in id order, then the order-number row, then the website's visit),
so two of these never wait on each other in a circle."""

from __future__ import annotations

import logging
import secrets
from collections.abc import Collection
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max, Min, Q
from django.utils import timezone
from django.utils.crypto import salted_hmac
from takeone_core.capabilities import Actor, require
from takeone_core.contracts import happenings
from takeone_core.contracts.modules import require_enabled, values, visit_me
from takeone_core.contracts.payments import (
    Address,
    PaymentLine,
    PaymentOutcome,
    PaymentRequest,
    PaymentsUnavailable,
    collect,
)
from takeone_core.money import CURRENCIES
from takeone_core.rows import MAX_ID, PER_PAGE, page_at
from takeone_core.siteapi.limits import network, under_limit
from takeone_core.tenancy.context import current_tenant, tenant_context

from . import notify
from .capabilities import ORDERS_MANAGE, ORDERS_VIEW
from .errors import NotFound, Refused
from .models import Order, OrderLine, OrderNumber, Product, Variant
from .public import payment_methods
from .stock import buyable, put_back, release, reserve, sell

logger = logging.getLogger("takeone.shop.orders")

MAX_LINES = 50
MAX_QUANTITY = 99
FIRST_NUMBER = 1001
STALE_AFTER = timedelta(minutes=45)
RELEASE = "shop.release_stale"  # the sweep an order asks for (declaration.py)
PLACED, PAID = "order_placed", "order_paid"  # the kinds of happenings it tells (declaration.py)

BAD_LINES = f"An order has 1 to {MAX_LINES} lines, each of 1 to {MAX_QUANTITY}."
BAD_BUYER = "Check the email, name and delivery address."
SHORT = "Some items can't be bought in these quantities any more."
NO_ORDER = "This order doesn't exist."
NOT_TO_SEND = "Only an order that is paid, or is paid on delivery, can be marked as sent."
NOT_OPEN = "Only an order that isn't paid and hasn't ended can be cancelled."
NOT_ON_DELIVERY = "Only an open order that is paid on delivery can be marked as paid."
SENT_ALREADY = "This order is already marked as sent."
PAID_ALREADY = "This order is already marked as paid."
NOT_OFFERED = "This shop doesn't offer this way of paying any more. Please choose again."
TOO_MANY = "Too many orders to pay on delivery were sent. Please try again in an hour."
# Orders on delivery in an hour on one website: (how many, seconds).
DELIVERY_PER_IP = (5, 60 * 60)
DELIVERY_PER_EMAIL = (3, 60 * 60)

TO_SEND = (Order.Status.PAID, Order.Status.PLACED)  # an order on delivery waits for no payment
ONLINE, DELIVERY = Order.PaymentMethod.ONLINE, Order.PaymentMethod.DELIVERY


@dataclass(frozen=True)
class Buyer:
    email: str
    name: str
    phone: str
    line1: str
    line2: str
    city: str
    postal_code: str
    region: str
    country: str  # ISO 3166-1 alpha-2, upper case
    note: str
    emails_ok: bool | None = None  # the checkout's box; None when it didn't ask
    language: str = ""  # the website's language the buyer ordered in, if the page said


class ShortLines(Refused):
    """Lines that can't be bought as asked: `lines` holds `{variant_id, available}` for
    each (0 for a variant that is gone or not for sale, else how many are buyable)."""

    def __init__(self, lines: list[dict]):
        super().__init__("short_stock", SHORT)
        self.lines = lines


class NotOffered(Refused):
    """The buyer asked for a way of paying the shop doesn't offer now; `methods` are
    those it does."""

    def __init__(self, methods: list[str]):
        super().__init__("payment_not_offered", NOT_OFFERED)
        self.methods = methods


class TooManyOnDelivery(Refused):
    """Over a limit for orders on delivery (`_count_on_delivery`)."""

    def __init__(self):
        super().__init__("delivery_limit", TOO_MANY)


# --- Placing ------------------------------------------------------------------------


def _merged(lines: list[tuple[int, int]]) -> dict[int, int]:
    """Quantities per variant id (a variant named twice is summed), refused unless
    there are 1..MAX_LINES lines of 1..MAX_QUANTITY each."""
    if not 0 < len(lines) <= MAX_LINES:
        raise Refused("invalid", BAD_LINES)
    wanted: dict[int, int] = {}
    for variant_id, quantity in lines:
        if not 0 < quantity <= MAX_QUANTITY:
            raise Refused("invalid", BAD_LINES)
        wanted[variant_id] = wanted.get(variant_id, 0) + quantity
    if any(q > MAX_QUANTITY for q in wanted.values()):
        raise Refused("invalid", BAD_LINES)
    return wanted


def _locked(variant_ids) -> dict[int, Variant]:
    """The variants, row-locked in id order (no join: only their own rows lock). An id
    no row can have names nothing."""
    ids = [i for i in variant_ids if 0 < i <= MAX_ID]
    found = Variant.objects.select_for_update().filter(pk__in=ids).order_by("pk")
    return {v.pk: v for v in found}


def _next_number() -> int:
    """The largest order number + 1 (FIRST_NUMBER for the first), under the order-number
    row's lock so two orders never take the same one."""
    if not OrderNumber.objects.select_for_update().filter(pk=1).exists():
        try:
            with transaction.atomic():
                OrderNumber.objects.create(pk=1)
        except IntegrityError:  # another checkout made it first; its lock is taken below
            pass
        OrderNumber.objects.select_for_update().get(pk=1)
    last = Order.objects.aggregate(last=Max("number"))["last"]
    return FIRST_NUMBER if last is None else last + 1


def place_order(lines: list[tuple[int, int]], buyer: Buyer, payment: str = ONLINE) -> Order:
    """Place an order for `lines` ((variant id, quantity) pairs) at the database's
    prices, and hold its tracked stock, or sell it when the order is paid on delivery.
    ShortLines names every line that can't be bought as asked (gone, not live, or
    short); Refused for bad lines or details."""
    require_enabled("shop")
    wanted = _merged(lines)
    on_delivery = payment == DELIVERY
    with transaction.atomic():
        variants = _locked(wanted)
        products = Product.objects.in_bulk({v.product_id for v in variants.values()})
        short = []
        for variant_id, quantity in wanted.items():
            variant = variants.get(variant_id)
            product = products.get(variant.product_id) if variant else None
            if product is None or product.status != Product.Status.LIVE:
                short.append({"variant_id": variant_id, "available": 0})
            elif variant.track_stock and buyable(variant) < quantity:
                short.append({"variant_id": variant_id, "available": buyable(variant)})
        if short:
            raise ShortLines(short)

        order = Order(
            number=_next_number(),
            token=secrets.token_urlsafe(24),
            status=Order.Status.PLACED if on_delivery else Order.Status.AWAITING_PAYMENT,
            payment_method=payment,
            currency=values("shop")["currency"],
            total_minor=sum(variants[v].price_minor * q for v, q in wanted.items()),
            **asdict(buyer),
        )
        try:
            order.full_clean(validate_unique=False)
        except ValidationError:
            raise Refused("invalid", BAD_BUYER) from None
        order.save()
        for variant_id, quantity in wanted.items():
            variant = variants[variant_id]
            counted = quantity if variant.track_stock else 0
            OrderLine.objects.create(
                order=order,
                product_id=variant.product_id,
                variant_id=variant.pk,
                name=products[variant.product_id].name,
                options=variant.options,
                sku=variant.sku or "",
                unit_minor=variant.price_minor,
                quantity=quantity,
                reserved=0 if on_delivery else counted,
                taken=counted if on_delivery else 0,
            )
            if counted and on_delivery:  # never short: checked above, under this lock
                sell(variant, quantity, held=0, note=_note(order))
            elif counted:
                reserve(variant, quantity)
        if on_delivery:
            _email_on_commit(order)
            _tell_on_commit(order, PLACED)
        else:
            visit_me(RELEASE, order.created_at + STALE_AFTER)
    return order


def _note(order: Order) -> str:
    """The order in the stock history."""
    return f"Order {order.number}"


def _email_on_commit(order: Order) -> None:
    order_id, tenant = order.pk, current_tenant()
    transaction.on_commit(lambda: notify.email_order(tenant, order_id))


def _emails(emails_ok: bool | None) -> str:
    """What the box said, as a happening says it: never `confirmed`, since a box ticked to
    begin with is no yes of the buyer's own."""
    return "" if emails_ok is None else "client" if emails_ok else "stopped"


def _tell_on_commit(order: Order, kind: str) -> None:
    """Tell the client book (whichever module keeps it) of `kind` once this commits, in the
    website's schema (the callback may run after the request has left it). The box's answer
    goes with the payment only: placed on delivery, it says nothing of emails."""
    told = happenings.Happening(
        kind=f"shop.{kind}",
        email=order.email,
        name=order.name,
        at=order.paid_at if kind == PAID and order.paid_at else order.created_at,
        key=str(order.pk),
        language=order.language,
        emails=_emails(order.emails_ok) if kind == PAID else "",
        values={
            "total": order.total_minor / 10 ** CURRENCIES.get(order.currency, 2),
            "number": order.number,
        },
    )
    tenant = current_tenant()

    def tell():
        with tenant_context(tenant):
            happenings.record(told)

    transaction.on_commit(tell)


def _method(asked: str | None) -> str:
    """How the order is paid: as the buyer asked, when the shop offers it now
    (NotOffered). A website built before there was a choice asks nothing: online, or the
    only way there is. PaymentsUnavailable when there is none."""
    offered = payment_methods()
    if not offered:
        raise PaymentsUnavailable()
    if asked is None:
        return offered[0]
    if asked not in offered:
        raise NotOffered(offered)
    return asked


def _email_key(email: str) -> str:
    """The buyer's address as a limit's key: hashed with the server's secret, since the key
    is stored. Upper case and a `+tag` name the same mailbox, so they count as one."""
    name, _, domain = email.strip().lower().rpartition("@")
    mailbox = f"{name.split('+')[0]}@{domain}"
    return salted_hmac("takeone_shop.delivery_limit", mailbox, algorithm="sha256").hexdigest()


def _count_on_delivery(ip: str, email: str) -> None:
    """Count one order on delivery from `ip` for `email`; TooManyOnDelivery over a limit.
    In the order's own transaction: only an order that is placed counts."""
    schema = current_tenant().schema_name
    if not (
        under_limit(f"shop-delivery:ip:{schema}:{network(ip)}", *DELIVERY_PER_IP)
        and under_limit(f"shop-delivery:email:{schema}:{_email_key(email)}", *DELIVERY_PER_EMAIL)
    ):
        raise TooManyOnDelivery()


def checkout(
    lines: list[tuple[int, int]],
    buyer: Buyer,
    shop_url: str,
    payment: str | None = None,
    *,
    ip: str,
) -> str:
    """Place the order and start its payment; the address the buyer goes to next: where
    they pay, or the order's page when they pay on delivery. `shop_url` is the shop's own
    address on the website (`https://<host>/<index prefix>`): the buyer comes back to its
    order page, or to its cart when they cancel. `payment` is how the buyer wants to pay
    (`_method`), and `ip` the address they order from.

    place_order commits before payments is asked (a call out: no variant stays locked
    meanwhile). Should collecting fail (PaymentsUnavailable, or the provider failing)
    the order is abandoned and the error raised (NotOffered when the buyer can still pay
    on delivery)."""
    method = _method(payment)
    if method == DELIVERY:
        with transaction.atomic():
            _count_on_delivery(ip, buyer.email)
            order = place_order(lines, buyer, method)
        return _order_page(shop_url, order)
    order = place_order(lines, buyer, method)
    try:
        collection = collect(
            PaymentRequest(
                module="shop",
                ref=order.token,
                label=f"Order #{order.number}",
                currency=order.currency,
                lines=tuple(
                    PaymentLine(_line_name(line), line.quantity, line.unit_minor)
                    for line in order.lines.all()
                ),
                buyer_email=order.email,
                success_url=_order_page(shop_url, order),
                cancel_url=f"{shop_url}/cart/",
                shipping=Address(
                    name=order.name,
                    line1=order.line1,
                    line2=order.line2,
                    city=order.city,
                    postal_code=order.postal_code,
                    region=order.region,
                    country=order.country,
                    phone=order.phone,
                ),
            )
        )
    except PaymentsUnavailable:  # it stopped since `_method` asked
        abandon(order.pk)
        if left := [m for m in payment_methods() if m != ONLINE]:
            raise NotOffered(left) from None
        raise
    except Exception:
        abandon(order.pk)
        raise
    Order.objects.filter(pk=order.pk).update(payment_id=collection.payment_id)
    return collection.redirect_url


def _order_page(shop_url: str, order: Order) -> str:
    return f"{shop_url}/order/?t={order.token}"


def _line_name(line: OrderLine) -> str:
    """The product's name with its variant's options: `Shirt (M, Blue)`."""
    return f"{line.name} ({', '.join(line.options)})" if line.options else line.name


def abandon(order_id: int) -> None:
    """Cancel an order awaiting payment whose payment couldn't start, releasing its
    stock (the checkout's own undo: no person acts, so no capability is checked). Any
    other order is left as it is."""
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is not None and order.status == Order.Status.AWAITING_PAYMENT:
            _release(order, Order.Status.CANCELLED)


# --- Releasing and selling --------------------------------------------------------


def _line_variants(order: Order) -> tuple[list[OrderLine], dict[int, Variant]]:
    order_lines = list(order.lines.all())
    return order_lines, _locked({line.variant_id for line in order_lines})


def _let_go(line: OrderLine, variant: Variant | None) -> None:
    """Give back what `line` holds (none once given back or sold), whatever its
    variant's tracking is now."""
    if line.reserved and variant is not None:
        release(variant, line.reserved)
    _clear(line)


def _clear(line: OrderLine) -> None:
    if line.reserved:
        line.reserved = 0
        line.save(update_fields=["reserved"])


def _release(order: Order, status: str) -> None:
    """Give back what the order (awaiting payment, locked) held, and set `status`."""
    order_lines, variants = _line_variants(order)
    for line in order_lines:
        _let_go(line, variants.get(line.variant_id))
    order.status = status
    order.save(update_fields=["status"])


def _pay(order: Order, outcome: PaymentOutcome) -> None:
    """Mark the (locked) order paid and sell its lines whose variants track stock
    (each letting go of what it reserved); the emails go once this commits."""
    if outcome.amount_minor != order.total_minor or outcome.currency != order.currency:
        logger.warning(
            "shop.order_paid_amount_differs number=%s paid=%s %s total=%s %s",
            order.number,
            outcome.amount_minor,
            outcome.currency,
            order.total_minor,
            order.currency,
        )
    order_lines, variants = _line_variants(order)
    short = False
    for line in order_lines:
        variant = variants.get(line.variant_id)
        if variant is None:  # deleted since: nothing to take, the owner checks
            short = True
        elif variant.track_stock:
            short |= sell(variant, line.quantity, held=line.reserved, note=_note(order))
        else:  # stopped tracking since: its reservation goes, nothing is counted
            _let_go(line, variant)
        _clear(line)
    order.status = Order.Status.PAID
    order.paid_at = timezone.now()
    order.payment_url = outcome.provider_url
    order.stock_short = short
    order.save(update_fields=["status", "paid_at", "payment_url", "stock_short"])
    _email_on_commit(order)
    _tell_on_commit(order, PAID)


# A payment can still land on an order that stopped waiting for it (the sweep released
# it, or the owner cancelled it while the buyer was on the payment page).
PAYABLE = (Order.Status.AWAITING_PAYMENT, Order.Status.EXPIRED, Order.Status.CANCELLED)


def on_payment(outcome: PaymentOutcome) -> None:
    """The payment's outcome for the order whose token is `outcome.ref` (the
    declaration's `on_payment`); an unknown order is logged and ignored."""
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(token=outcome.ref).first()
        if order is None:
            logger.warning("shop.order_unknown kind=%s", outcome.kind)
            return
        if order.payment_method != ONLINE:  # it never asked for a payment
            logger.warning("shop.order_not_online kind=%s", outcome.kind)
            return
        awaiting = order.status == Order.Status.AWAITING_PAYMENT
        if outcome.kind == "paid":
            if order.status in PAYABLE:
                _pay(order, outcome)
        elif outcome.kind in ("expired", "failed"):
            if awaiting:
                _release(order, Order.Status.EXPIRED)
        elif outcome.kind == "refunded":
            if awaiting:  # a refund before the payment's own news: nothing was sold
                _release(order, Order.Status.REFUNDED)
            order.status = Order.Status.REFUNDED
            order.refunded_minor = max(order.refunded_minor, outcome.amount_minor)
            order.save(update_fields=["status", "refunded_minor"])
        elif outcome.kind == "partially_refunded":
            order.refunded_minor = max(order.refunded_minor, outcome.amount_minor)
            order.save(update_fields=["refunded_minor"])
        elif outcome.kind in ("disputed", "dispute_closed"):
            order.disputed = outcome.kind == "disputed"
            order.save(update_fields=["disputed"])


def expire_stale_orders(now: datetime) -> int:
    """Release and expire the orders still awaiting payment STALE_AFTER after they
    were placed; how many. Each in its own transaction, rechecked under its lock; one
    that fails is logged (its id) and left for the next sweep, and the rest go on."""
    stale = Order.objects.filter(
        status=Order.Status.AWAITING_PAYMENT, created_at__lte=now - STALE_AFTER
    ).values_list("pk", flat=True)
    expired = 0
    for order_id in list(stale):
        try:
            with transaction.atomic():
                order = Order.objects.select_for_update().get(pk=order_id)
                if order.status == Order.Status.AWAITING_PAYMENT:
                    _release(order, Order.Status.EXPIRED)
                    expired += 1
        except Exception:
            logger.exception("shop.expire_order_failed order=%s", order_id)
    return expired


def release_stale() -> datetime | None:
    """The sweep: `expire_stale_orders`, and when the next order's time is up."""
    expire_stale_orders(timezone.now())
    awaiting = Order.objects.filter(status=Order.Status.AWAITING_PAYMENT)
    oldest = awaiting.aggregate(oldest=Min("created_at"))["oldest"]
    return oldest and oldest + STALE_AFTER


# --- The owner's actions ----------------------------------------------------------


def list_orders(
    actor: Actor,
    *,
    q: str = "",
    statuses: Collection[str] | None = None,
    page: int = 1,
    per_page: int = PER_PAGE,
) -> tuple[list[Order], int]:
    """The website's orders, newest first, `per_page` to a page (the last one when there is
    no such page); optionally only those with one of `statuses`, or with `q` in their number, or in
    the buyer's name or email. Also how many there are."""
    require_enabled("shop")
    require(actor, ORDERS_VIEW)
    found = Order.objects.order_by("-number")
    if statuses is not None:
        found = found.filter(status__in=statuses)
    if q:
        wanted = Q(name__icontains=q) | Q(email__icontains=q)
        number = q.removeprefix("#")
        if number.isdigit():
            wanted |= Q(number__contains=number)
        found = found.filter(wanted)
    total = found.count()
    return list(found[page_at(page, per_page, total=total).rows]), total


def to_send(actor: Actor) -> int:
    """How many orders wait to be sent."""
    require_enabled("shop")
    require(actor, ORDERS_VIEW)
    return Order.objects.filter(status__in=TO_SEND).count()


def get_order(actor: Actor, number: int) -> Order:
    """The order with this number (what the owner and the API know it by)."""
    require_enabled("shop")
    require(actor, ORDERS_VIEW)
    order = Order.objects.filter(number=number).prefetch_related("lines").first()
    if order is None:
        raise NotFound(NO_ORDER)
    return order


def order_id(actor: Actor, number: int) -> int:
    """The id of the order with this number, for those who may manage orders."""
    require_enabled("shop")
    require(actor, ORDERS_MANAGE)
    found = Order.objects.filter(number=number).values_list("pk", flat=True).first()
    if found is None:
        raise NotFound(NO_ORDER)
    return found


def _locked_order(actor: Actor, order_id: int) -> Order:
    require_enabled("shop")
    require(actor, ORDERS_MANAGE)
    order = Order.objects.select_for_update().filter(pk=order_id).first()
    if order is None:
        raise NotFound(NO_ORDER)
    return order


def mark_sent(actor: Actor, order_id: int) -> Order:
    """The owner sent a paid order, or one on delivery."""
    with transaction.atomic():
        order = _locked_order(actor, order_id)
        if order.status == Order.Status.SENT:
            raise Refused("order_state", SENT_ALREADY)
        if order.status not in TO_SEND:
            raise Refused("order_state", NOT_TO_SEND)
        order.status = Order.Status.SENT
        order.sent_at = timezone.now()
        order.save(update_fields=["status", "sent_at"])
    return order


def _open_on_delivery(order: Order) -> bool:
    """Whether the (locked) order is one on delivery, sent or not, that isn't cancelled."""
    return order.payment_method == DELIVERY and order.status in (
        Order.Status.PLACED,
        Order.Status.SENT,
    )


def mark_paid(actor: Actor, order_id: int) -> Order:
    """The owner got the money of an order on delivery: `paid_at`, and the status stays. The
    client book hears `shop.order_paid`, with the box's answer."""
    with transaction.atomic():
        order = _locked_order(actor, order_id)
        if not _open_on_delivery(order):
            raise Refused("order_state", NOT_ON_DELIVERY)
        if order.paid_at is not None:
            raise Refused("order_state", PAID_ALREADY)
        order.paid_at = timezone.now()
        order.save(update_fields=["paid_at"])
        _tell_on_commit(order, PAID)
    return order


def cancel(actor: Actor, order_id: int) -> Order:
    """The owner cancels an order nobody has paid: one awaiting payment releases its
    stock, one on delivery (sent too: it came back) puts back what it took."""
    with transaction.atomic():
        order = _locked_order(actor, order_id)
        if order.status == Order.Status.AWAITING_PAYMENT:
            _release(order, Order.Status.CANCELLED)
        elif _open_on_delivery(order) and order.paid_at is None:
            _put_back(order, actor)
        else:
            raise Refused("order_state", NOT_OPEN)
    return order


def _put_back(order: Order, actor: Actor) -> None:
    """Cancel the (locked) order on delivery. Each line gives back what it took, unless its
    variant is gone or its stock isn't counted any more."""
    order_lines, variants = _line_variants(order)
    for line in order_lines:
        variant = variants.get(line.variant_id)
        if line.taken and variant is not None and variant.track_stock:
            put_back(variant, line.taken, actor=actor, note=_note(order))
        if line.taken:
            line.taken = 0
            line.save(update_fields=["taken"])
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])
