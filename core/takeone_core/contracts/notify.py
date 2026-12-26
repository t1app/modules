"""Emails a module sends about the current website: to its owner, to a visitor, or to one of
its clients; and the senders behind them.

They send at once and never raise. A failure is logged by its kind only, never with an
address, a subject or a text. A try that certainly sent nothing is made again in the
background, up to four times in about two and a half hours. The sender is
DEFAULT_FROM_EMAIL, but for an email to a client.

"Never raises" covers the sending only: a module keeps its own `try` around looking up its
row and rendering its text. Call them inside the website (`tenant_context`), after the
commit (`transaction.on_commit`).

**The senders** (docs/decisions/modules.md, "Who sends the email"). Core sends through a
`Sender`: its own SMTP one, unless a module plugs in `Senders` (`register_senders`), which
names the sender of the current website's mail, or None for core's own. A mail service (Resend,
Postmark, ...) is a `Provider`: it sends with an account's key, checks a sending domain and
reads its webhook; the module `mail` holds them, each in a folder of its own, and knows them
only by this interface. Without the module, or with no provider configured, every email goes
through SMTP.

**Back from the mail service:** a module that keeps the addresses (the clients) plugs in
`Recipients` (`register_recipients`): `heard` gets a webhook's event inside the website the
message was sent from, and core asks `may_email` again before it tries an email to a client
once more, as the client may have stopped meanwhile.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol

# How an email to a client went: "sent"; "later": nothing yet, it is tried again; "refused" by
# the mail server, not tried again (the address may be bad); "unknown": it may have been sent;
# "limit": the website sent its emails to clients of the day, and nothing was sent; "account":
# the sending account refused it (a key, a domain not verified, the sender's own standing),
# nothing was sent, and it says nothing of the address: the caller may try again later.
SendResult = Literal["sent", "later", "refused", "unknown", "limit", "account"]


def email_owner(subject: str, text: str, reply_to: str = "", to: str = "") -> None:
    """Email the website's owner (`contracts.platform.site_owner`), plain text; or `to`, the
    address the owner has set for a module's emails, never one a visitor gave. Without an owner
    and `to` nothing is sent, and a warning is logged."""
    from takeone_core.notify import service

    service.email_owner(subject, text, reply_to, to)


def email_visitor(to: str, subject: str, text: str, retry: bool = True) -> None:
    """Email a visitor, plain text; their replies go to the website's contact email
    (`contracts.platform.site_email`) when it has one. `retry=False` for what is of no use
    later, like a sign-in code."""
    from takeone_core.notify import service

    service.email_visitor(to, subject, text, retry)


def email_client(
    to: str, subject: str, text: str, *, unsubscribe_url: str, footer: str
) -> SendResult:
    """Email one of the website's clients something they didn't ask for just now (a follow-up),
    plain text, from TAKEONE_CLIENT_FROM_EMAIL in the website's name (its host without one);
    replies go to its contact email. Below `text` come `footer` (why they get it), the
    website's name and address as far as it has them (`contracts.platform.site_details`) and
    `unsubscribe_url`, which the headers `List-Unsubscribe` and `List-Unsubscribe-Post` name
    too, for one press in the reader's mail.

    At most `plan_limit(tenant, "client_emails_per_day")` a day (UTC), 200 when the plan sets
    none; past it, "limit". The caller checks that the website is published
    (`site_details(tenant).published`): core sends without checking. Whether the client may be
    emailed, and never twice, is the caller's to know too."""
    from takeone_core.notify import service

    return service.email_client(to, subject, text, unsubscribe_url=unsubscribe_url, footer=footer)


# --- the senders ---------------------------------------------------------------------------

# How one try went: "sent"; "later": nothing was sent, or the service will count a repeat with
# the same `Message.key` once, and it may work later; "refused": not sent, and it won't work
# later; "unknown": it may have been sent, so it is not tried again.
Outcome = Literal["sent", "later", "refused", "unknown"]


@dataclass(frozen=True)
class Message:
    """One email. `key` is the same on every try of it, and a service that knows keys counts a
    repeat once (Resend's `Idempotency-Key`); SMTP sends it as the Message-ID."""

    from_email: str
    to: str
    subject: str
    text: str
    key: str
    reply_to: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)

    def __repr__(self) -> str:  # never an address, a subject or a text
        return f"Message(key={self.key!r})"


@dataclass(frozen=True)
class Sent:
    """How a try went, with the service's id of the message (for its webhook's events). `error`
    is a short word for the log, never personal data or a key: "account" when the account
    refused (a bad or revoked key, a domain it hasn't verified), "address", "rate", "server",
    "network", or an exception's class name; `code` the server's reply code, if it gave one."""

    outcome: Outcome
    message_id: str = ""
    error: str = ""
    code: int | None = None


class Sender(Protocol):
    """Who delivers core's emails: `name` is "smtp" or a provider's; `ref` names the sender and
    its account, never a key ("smtp", "resend:platform", "resend:own:7"). An email tried again
    goes only through the sender of the same `ref` as its first try, since a service counts a
    repeat once within one account alone; with another, it is given up."""

    name: str
    ref: str

    def send(self, message: Message, *, wait: float, within: float) -> Sent:
        """One try, never raising: at most `wait` seconds for any one answer, `within` in all."""
        ...


class Senders(Protocol):
    def sender(self) -> Sender | None:
        """The sender of the current website's mail (outside one: the platform's), or None for
        core's own SMTP."""
        ...


DomainState = Literal["verified", "pending", "failed"]


@dataclass(frozen=True)
class DomainRecord:
    """A DNS record the service wants for a sending domain, and whether it found it."""

    kind: str  # "TXT", "MX", "CNAME"
    name: str
    value: str
    found: bool
    priority: int | None = None


@dataclass(frozen=True)
class Domain:
    name: str
    state: DomainState
    records: tuple[DomainRecord, ...] = ()


MailEventKind = Literal["delivered", "bounced", "soft_bounced", "complained", "unsubscribed"]


@dataclass(frozen=True)
class MailEvent:
    """What a service says became of a message: delivered; bounced, for good ("bounced": the
    address doesn't take mail) or for now ("soft_bounced"); the reader complained (marked it
    as spam); or "unsubscribed": the reader stopped the emails at the service, or the service
    refused the address by its own list of who stopped (one policy for every provider: such a
    stop counts as the link to stop). `to` is the address; personal data, never in a log."""

    kind: MailEventKind
    message_id: str
    to: str
    event_id: str = ""

    def __repr__(self) -> str:
        return f"MailEvent({self.kind}, message_id={self.message_id!r})"


class BadSignature(Exception):
    """A webhook whose signature doesn't check out, or that is too old."""


class Unanswered(Exception):
    """The service couldn't be asked, or answered what it doesn't document: worth asking again
    later (a webhook then answers 503, so the service sends it again)."""


class AccountRefused(Exception):
    """The service refused the account's key (a bad or revoked one), when asked anything but a
    send (that answers `Sent(..., error="account")`)."""


class Provider(Protocol):
    """A mail service. `account` is the key of the account that sends: the platform's or a
    website owner's. Nothing here raises with the key in its text, or logs it."""

    name: str  # "resend": the folder's, and the webhook's address
    title: str  # "Resend"
    key_help: str  # what the owner pastes as `account`, as Settings, Mail says it

    def send(self, account: str, message: Message, *, wait: float, within: float) -> Sent:
        """As `Sender.send`, from that account."""
        ...

    def check_domain(self, account: str, domain: str) -> Domain:
        """Add `domain` to the account if it isn't there, ask the service to look at its DNS,
        and answer its state and the records it wants. AccountRefused for a refused key; any
        other exception for another failure to ask."""
        ...

    def read_webhook(self, body: bytes, headers: Mapping[str, str], secret: str) -> list[MailEvent]:
        """The events of one webhook call that matter (none for the rest), after its signature
        is checked with `secret`; BadSignature when it doesn't hold, ValueError for a body that
        isn't the service's."""
        ...


_senders: Senders | None = None


def register_senders(impl: Senders) -> None:
    global _senders
    _senders = impl


def senders() -> Senders | None:
    return _senders


# --- back from the mail service --------------------------------------------------------------


class Recipients(Protocol):
    def may_email(self, to: str) -> bool:
        """Whether a client of the current website at `to` may still be emailed."""
        ...

    def heard(self, event: MailEvent) -> None:
        """A service's event about a message of the current website's."""
        ...


_recipients: Recipients | None = None


def register_recipients(impl: Recipients) -> None:
    global _recipients
    _recipients = impl


def may_still_email(to: str) -> bool:
    """Asked before an email to a client is tried again; True when no module keeps clients."""
    return _recipients is None or _recipients.may_email(to)


def heard(event: MailEvent) -> None:
    """Tell the module that keeps the addresses, inside the website the message was sent from.
    It may raise: the webhook then answers so that the service sends it again."""
    if _recipients is not None:
        _recipients.heard(event)
