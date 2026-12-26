"""What a marketing app is to this module (docs/plans/2026-12-26-marketing-apps.md): connect by
a trip there and back (OAuth), its lists, keeping people and their consent in step both ways,
its events, and its webhook. Each app is a folder of providers/, which imports nothing of
another app, and of the rest only this interface, the audience contract's data and the safe
fetcher (`takeone_core.fetch`). This module knows an app only through it.

The app's token is in `Account.token` only: no repr, error, log or answer here holds it, nor an
address."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from takeone_core.contracts.audience import Person, Said


@dataclass(frozen=True)
class Account:
    """A connected account: its token, where its API is (`place`), and what the owner calls
    it."""

    token: str = field(repr=False)
    place: str = ""
    name: str = ""
    # Called by the app with a new token when the one it was given was turned for another (a
    # rotated refresh token): it is sealed again in its place.
    renewed: Callable[[str], None] | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class Audience:
    """A list (Mailchimp's audience) the book may be kept in step with."""

    id: str
    name: str
    members: int = 0


@dataclass(frozen=True)
class Event:
    """A happening of the book, as the app's event: `name` like `shop_order_paid`, `values` as
    text."""

    email: str
    name: str
    at: datetime
    values: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Heard:
    """What a webhook call says. `said`: applied at once (a stop: the safe direction, which a
    forged call can't turn into an email), whatever list it names. `look`: something changed
    that only the app's API is trusted for (a yes, a profile): the sync reads it from there,
    when the call is of the list kept in step (`audience_id`, or one of `audiences`)."""

    audience_id: str
    said: Said | None = None
    look: bool = False
    audiences: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pushed:
    """What a push did: how many were sent; the addresses of the stops the app didn't take
    (tried again, never passed over); the id of a batch the app runs by itself, whose
    failures are asked for later (`batch_errors`)."""

    sent: int
    failed_stops: tuple[str, ...] = ()
    batch: str = ""


@dataclass(frozen=True)
class Changes:
    """A page of the app's changes, and whether there are more after it."""

    said: tuple[Said, ...]
    more: bool = False


class Refused(Exception):
    """The app refused the token (revoked, or the account gone): connect again."""


class NotTaken(Exception):
    """The app refused this one item for good (a 4xx but 404 and 429): it is given up."""


class Unreachable(Exception):
    """The app couldn't be asked, or answered what it doesn't document: try again later."""


# A push of at most this many people is sent one by one, never as a batch: what the sync
# sends again after a batch failed, and every stop.
ONE_BY_ONE = 10


class MarketingApp(Protocol):
    """An app. `connects_by` is "oauth" (a trip there and back) or "key" (the owner pastes
    one: `connect_key`, with `key_help`, what to paste); `webhook_body` is "form" or "json",
    how its webhook posts. An app may also have `batch_errors(account, batch_id) -> int | None`
    (how many of a batch failed; None while it runs), else its batches are trusted; and
    `hears_stops(hook_id) -> bool`, whether its webhook brings the stops (else the sync reads
    them every few minutes), True for one without it that has a webhook."""

    name: str  # the folder's: "mailchimp"
    title: str  # what the owner reads: "Mailchimp"
    connects_by: str
    webhook_body: str

    def configured(self) -> bool:
        """Whether this server has what connecting needs (an OAuth client, for "oauth")."""
        ...

    def connect_url(self, state: str, return_url: str, verifier: str) -> str:
        """Where the owner goes to allow it, coming back to `return_url` with `state`.
        `verifier` is this trip's own secret (a PKCE verifier), kept with the state's nonce
        and given back to `finish_connect` alone."""
        ...

    def finish_connect(self, code: str, return_url: str, verifier: str) -> Account: ...

    def connect_key(self, key: str) -> Account:
        """For "key": the account of the owner's key; Refused for one that isn't."""
        ...

    def audiences(self, account: Account) -> list[Audience]: ...

    def watch(self, account: Account, audience_id: str, url: str, secret: str) -> str:
        """Have the app call `url` when people of the list change; the webhook's id. `secret`
        is the one in `url`, for an app that signs its calls with a secret it is given."""
        ...

    def unwatch(self, account: Account, audience_id: str, hook_id: str) -> None:
        """Take that webhook away; one already gone is fine."""
        ...

    def disconnect(self, account: Account, audience_id: str, hook_id: str) -> None:
        """The owner disconnected: take the webhook away, give the access back where the app
        can (revoke a token). Done once, in the farewell sweep."""
        ...

    def push(self, account: Account, audience_id: str, people: Sequence[Person]) -> Pushed | int:
        """Bring the list in step with `people`, idempotent by address: a stop here becomes a
        stop there, each on its own call, never in a batch; a yes adds a person there who
        isn't, but never makes one who stopped there subscribed again; a person of whom
        nothing is known isn't sent. At most ONE_BY_ONE people go one by one. (A bare count is
        taken as a Pushed of it.)"""
        ...

    def erase(self, account: Account, audience_id: str, email: str) -> None:
        """The owner deleted this person here: delete them there for good. One not there is
        fine."""
        ...

    def push_event(self, account: Account, audience_id: str, event: Event) -> bool:
        """Tell the app of `event`; False when the person isn't on the list."""
        ...

    def changes(
        self, account: Account, audience_id: str, since: datetime | None, page: int
    ) -> Changes:
        """The people of the list changed since `since` (all for None), page by page from 0, the
        earliest change first."""
        ...

    def read_webhook(
        self, data: Mapping, *, body: bytes, headers: Mapping[str, str], secret: str
    ) -> Heard | None:
        """A webhook call: `data` its form or JSON object (`webhook_body`), with the raw `body`
        and `headers` for an app that signs it, and the `secret` of its address. None for one
        that changes nothing; ValueError for one that isn't the app's (or not signed so)."""
        ...
