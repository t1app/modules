"""What every payment provider offers (Stripe is the first; spec "Providers"). A provider
talks to the outside; the service (service.py) keeps the records and the rules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

from takeone_core.contracts.payments import PaymentRequest

AccountState = Literal["needs_details", "ready", "restricted", "disconnected"]
EventKind = Literal[
    "paid",
    "failed",
    "expired",
    "refunded",
    "disputed",
    "dispute_closed",
    "dispute_lost",
    "account_updated",
    "account_disconnected",
]


class BadSignature(Exception):
    """A webhook whose signature doesn't check out."""


@dataclass(frozen=True)
class AccountStatus:
    state: str  # one of AccountState
    display_name: str
    dashboard_url: str


@dataclass(frozen=True)
class ProviderEvent:
    """One provider event, normalised. `amount_minor`: for "paid", the amount paid; for
    "refunded", the refunded total so far; for "dispute_lost", what the bank took back."""

    event_id: str
    account_id: str
    kind: EventKind
    provider_ref: str = ""  # the checkout's id (paid, failed, expired)
    provider_payment_ref: str = ""  # the payment's id (refunds, disputes)
    amount_minor: int = 0


class PaymentProvider(Protocol):
    key: str
    title: str

    def configured(self) -> bool: ...

    def own_key_mode(self) -> bool: ...

    def connect_url(self, state: str) -> str: ...

    def finish_connect(self, code: str) -> tuple[str, AccountStatus]: ...

    def account_status(self, account_id: str) -> AccountStatus: ...

    def disconnect(self, account_id: str) -> None: ...

    def start(
        self, account_id: str, payment_id: str, request: PaymentRequest
    ) -> tuple[str, str]: ...

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> ProviderEvent | None:
        """The event, None for one not used; BadSignature for a bad signature."""
        ...

    def payment_url(self, account_id: str, provider_payment_ref: str) -> str: ...
