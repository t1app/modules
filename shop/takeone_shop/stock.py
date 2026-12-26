"""Stock: the one way stock changes, its history, and what the public sees.

`adjust` ("+5") and `set_stock` ("now 12") lock the variant row, refuse to go below
zero or above MAX_STOCK, and write the change to the append-only log in the same
transaction, then purge the shop's cache on commit. Both may run inside an outer
transaction (a bulk save applies many changes at once).

`reserve`, `release` and `sell` are checkout's own (orders.py, which locks the rows):
an order awaiting payment holds its tracked stock in `reserved`, and what a buyer can
buy is `stock - reserved` (`buyable`). `put_back` is a cancelled order's on delivery."""

from dataclasses import dataclass
from typing import Literal

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Coalesce
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.modules import require_enabled, values

from .capabilities import STOCK
from .errors import NotFound, Refused
from .models import StockMovement, Variant
from .purge import purge_shop

Reason = Literal["manual", "api", "correction", "sale"]
MAX_STOCK = 1_000_000

NEGATIVE = "Stock can't go below zero."
TOO_LARGE = f"Stock can be at most {MAX_STOCK:,}."
NO_CHANGE = "Enter a change other than zero."
NO_VARIANT = "This variant doesn't exist (it may have been removed)."
NOTE_MAX = 500  # StockMovement.note


def _change(actor: Actor, variant_id: int, *, to, reason: Reason, note: str):
    """Lock the variant, compute its new count with `to(current)`, and record it. None
    when the count stays the same."""
    require_enabled("shop")
    require(actor, STOCK)
    with transaction.atomic():
        try:
            variant = Variant.objects.select_for_update().get(pk=variant_id)
        except Variant.DoesNotExist:
            raise NotFound(NO_VARIANT) from None
        after = to(variant.stock)
        if after < 0:
            raise Refused("stock_negative", NEGATIVE)
        if after > MAX_STOCK:
            raise Refused("stock_too_large", TOO_LARGE)
        change = after - variant.stock
        if change == 0:
            return None
        variant.stock = after
        variant.save(update_fields=["stock"])
        movement = StockMovement.objects.create(
            variant=variant,
            change=change,
            stock_after=after,
            reason=reason,
            actor_kind=actor.kind,
            actor_user_id=actor.user_id,
            actor_key_id=actor.key_id,
            note=note,
        )
        purge_shop()
    return movement


def adjust(
    actor: Actor, variant_id: int, change: int, *, reason: Reason, note: str = ""
) -> StockMovement:
    """Add `change` (negative to take away) to the variant's stock; 0 is refused."""
    movement = _change(
        actor, variant_id, to=lambda current: current + change, reason=reason, note=note
    )
    if movement is None:  # nothing changed: there is nothing to record
        raise Refused("stock_no_change", NO_CHANGE)
    return movement


def set_stock(
    actor: Actor, variant_id: int, count: int, *, reason: Reason, note: str = ""
) -> StockMovement | None:
    """Make the variant's stock `count`, recorded as the change it makes; None when the
    count is already `count`."""
    return _change(actor, variant_id, to=lambda current: count, reason=reason, note=note)


def low_stock_variants(variants=None):
    """The tracked variants at or under their low-stock line (their own, else the
    shop's): what a buyer could still buy is `stock - reserved`."""
    line = values("shop")["low_stock_line"]
    found = Variant.objects.all() if variants is None else variants
    return found.annotate(left=F("stock") - F("reserved")).filter(
        track_stock=True, left__lte=Coalesce(F("low_stock_line"), line)
    )


# --- Checkout's own (orders.py) -------------------------------------------------------
# The caller holds the variant's row lock (select_for_update, variants in id order).


def buyable(variant: Variant) -> int:
    """How many a buyer can buy now: the stock less what orders awaiting payment hold
    (never below zero, even when the owner lowered the stock under it)."""
    return max(variant.stock - variant.reserved, 0)


def reserve(variant: Variant, quantity: int) -> None:
    """Hold `quantity` of a tracked variant for an order awaiting payment (the caller
    checked it is buyable)."""
    variant.reserved += quantity
    variant.save(update_fields=["reserved"])
    purge_shop()


def release(variant: Variant, quantity: int) -> None:
    """Give back what an order held (it expired, failed or was cancelled)."""
    variant.reserved = max(variant.reserved - quantity, 0)
    variant.save(update_fields=["reserved"])
    purge_shop()


def sell(variant: Variant, quantity: int, *, held: int, note: str) -> bool:
    """A paid order, or one on delivery, takes `quantity`, recorded as a sale by checkout;
    True when the stock was short of it. The `held` units it reserved are let go first;
    then it takes only stock no other order holds (all it asks, when its reservation was
    still held and the stock wasn't lowered under the reservations). Never below
    zero."""
    variant.reserved = max(variant.reserved - held, 0)
    taken = min(quantity, buyable(variant))
    variant.stock -= taken
    variant.save(update_fields=["stock", "reserved"])
    if taken:
        StockMovement.objects.create(
            variant=variant,
            change=-taken,
            stock_after=variant.stock,
            reason=StockMovement.Reason.SALE,
            actor_kind=StockMovement.ActorKind.CHECKOUT,
            note=note,
        )
    purge_shop()
    return taken < quantity


def put_back(variant: Variant, quantity: int, *, actor: Actor, note: str) -> None:
    """A cancelled order on delivery gives back the `quantity` it took (never above
    MAX_STOCK), recorded with its own reason as `actor`'s change. The caller checked that
    the actor may manage orders."""
    added = min(quantity, MAX_STOCK - variant.stock)
    if added <= 0:
        return
    variant.stock += added
    variant.save(update_fields=["stock"])
    StockMovement.objects.create(
        variant=variant,
        change=added,
        stock_after=variant.stock,
        reason=StockMovement.Reason.CANCELLED,
        actor_kind=actor.kind,
        actor_user_id=actor.user_id,
        actor_key_id=actor.key_id,
        note=note,
    )
    purge_shop()


@dataclass(frozen=True)
class Availability:
    """What the public sees: `left` is the count only when stock is low."""

    state: Literal["in_stock", "low", "sold_out"]
    left: int | None


def availability(variant: Variant, shop_line: int) -> Availability:
    """In stock (untracked, or above the line), low ("3 left", at or under the variant's
    own line, else the shop's) or sold out (tracked, none buyable), counting what is
    `buyable` (the stock less what orders awaiting payment hold)."""
    if not variant.track_stock:
        return Availability("in_stock", None)
    left = buyable(variant)
    if left <= 0:
        return Availability("sold_out", None)
    line = variant.low_stock_line if variant.low_stock_line is not None else shop_line
    if left <= line:
        return Availability("low", left)
    return Availability("in_stock", None)
