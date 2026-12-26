"""The payments contract modules share (docs/modules/standard.md §1: modules never import each
other, so what the shop asks of payments lives here).

The payments module implements `PaymentsImpl` and registers it; the shop (or any module)
calls `collect()` to start a payment and gets its answer back through `deliver()`, which
calls the `on_payment` the asking module declared. Money is in minor units."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal, Protocol

from django.dispatch import Signal

from takeone_core.money import CURRENCIES
from takeone_core.refusals import Refused

logger = logging.getLogger("takeone.payments")

LABEL_MAX = 100  # PaymentRequest.label

OutcomeKind = Literal[
    "paid", "failed", "expired", "refunded", "partially_refunded", "disputed", "dispute_closed"
]


class PaymentsUnavailable(Refused):
    """Payments aren't set up (or not ready) on this website."""

    def __init__(self, message: str = "This website isn't taking payments yet."):
        super().__init__("payments_unavailable", message)


class PaymentNotStarted(Refused):
    """The provider couldn't start the payment (it failed, or refused it: a total under
    its minimum, a 0-priced line). Nothing is owed; the caller undoes what it placed."""

    STATUS = {"payment_not_started": 502}

    def __init__(self, message: str = "We couldn't start the payment. Please try again later."):
        super().__init__("payment_not_started", message)


@dataclass(frozen=True)
class PaymentLine:
    name: str
    quantity: int
    unit_minor: int


@dataclass(frozen=True)
class Address:
    name: str
    line1: str
    line2: str
    city: str
    postal_code: str
    region: str
    country: str
    phone: str


@dataclass(frozen=True)
class PaymentRequest:
    module: str  # the declared module the outcome is delivered to
    ref: str  # the module's own reference (an order id)
    currency: str  # one of takeone_core.money.CURRENCIES
    lines: tuple[PaymentLine, ...]
    buyer_email: str
    success_url: str
    cancel_url: str
    expires_minutes: int = 30
    shipping: Address | None = None
    label: str = ""  # what it is for, as the owner knows it: "Order #1002"

    def __post_init__(self) -> None:
        if self.currency not in CURRENCIES:
            raise ValueError("currency must be one of takeone_core.money.CURRENCIES")
        if len(self.label) > LABEL_MAX:
            raise ValueError(f"a label has at most {LABEL_MAX} characters")
        if not self.lines:
            raise ValueError("a payment needs at least one line")
        for line in self.lines:
            if line.quantity < 1:
                raise ValueError("a line's quantity must be at least 1")
            if line.unit_minor < 0:
                raise ValueError("a line's price can't be negative")


@dataclass(frozen=True)
class Collection:
    payment_id: str
    redirect_url: str


@dataclass(frozen=True)
class PaymentOutcome:
    module: str
    ref: str
    kind: OutcomeKind
    amount_minor: int
    currency: str
    provider_url: str = ""


class PaymentsImpl(Protocol):
    def ready(self) -> bool: ...

    def collect(self, request: PaymentRequest) -> Collection: ...


_impl: PaymentsImpl | None = None

# Sent inside the website, by the payments implementation, when whether it can take
# payments may have changed (an account connected or disconnected, or its state moving
# into or out of ready); switching payments on or off is `module_switched`. Modules
# whose public answers show it (the shop's `can_buy`) purge them on it.
readiness_changed = Signal()


def register_payments(impl: PaymentsImpl) -> None:
    global _impl
    _impl = impl


def payments_ready() -> bool:
    return _impl is not None and _impl.ready()


def collect(request: PaymentRequest) -> Collection:
    """Start a payment: the buyer is sent to `redirect_url`. PaymentsUnavailable when
    nothing is registered or it isn't ready; PaymentNotStarted when the provider failed."""
    if _impl is None or not _impl.ready():
        raise PaymentsUnavailable()
    return _impl.collect(request)


def deliver(outcome: PaymentOutcome) -> None:
    """Give an outcome to the module it belongs to (its declaration's `on_payment`); an
    outcome nobody claims is logged and dropped."""
    from .declaration import declarations

    for decl in declarations():
        if decl.module == outcome.module and decl.on_payment is not None:
            decl.on_payment(outcome)
            return
    logger.warning("payments.outcome_unclaimed module=%s kind=%s", outcome.module, outcome.kind)
