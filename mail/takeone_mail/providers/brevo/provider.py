"""Brevo's transactional email on its HTTP API (https://developers.brevo.com/reference), through
the safe fetcher to api.brevo.com alone, with the account's key in the `api-key` header. Only
the sending: Brevo's marketing contacts are another matter.

Sending: one POST /v3/smtp/email. Brevo documents no idempotency, so a repeat is kept safe by
how the answers count: "later" (tried again) only when the email certainly never reached Brevo
(the connection was never made, or its name never resolved) or Brevo said it took nothing (429,
503); "unknown" (never tried again) when it may have (no answer in time, the connection cut,
another 5xx, a 502 among them, which a gateway may give after Brevo took it), so an email
may be lost but is never sent twice. The message's key goes along as the `idempotencyKey`
header Brevo's reference shows, but nothing here counts on it.
401 is the account's refusal ("account": a bad or revoked key), and so are 402 (no credits
left), 403 and a 400 about the sender (one Brevo hasn't verified); another 4xx is "refused"
("address").

The webhook (Brevo's transactional webhooks) carries no signature: Brevo calls the address it
was given, and the secret goes with it as HTTP authentication, either Basic (the password; any
user name: `https://brevo:<secret>@.../hooks/mail/brevo/`) or a Bearer token (the webhook's
`auth` in Brevo's API). Without either, or with another secret, BadSignature.

The key goes in the `api-key` header only, and no error, repr or log here holds it, nor an
address: what Brevo answers is read for its id and its state, never logged."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from email.utils import parseaddr
from urllib.parse import quote

from takeone_core.contracts.notify import (
    AccountRefused,
    BadSignature,
    Domain,
    DomainRecord,
    MailEvent,
    Message,
    Sent,
)
from takeone_core.contracts.notify import (
    Unanswered as ServiceUnanswered,
)
from takeone_core.fetch import Fetcher, FetchError, never_connected

logger = logging.getLogger("takeone.mail")

API = "https://api.brevo.com/v3"
HOSTS = frozenset({"api.brevo.com"})
USER_AGENT = "take.one-mail/1.0 (+https://take.one)"
MAX_ANSWER = 256 * 1024
CHECK_WITHIN = 6.0  # seconds for each call of a domain check, inside a request
# Brevo's transactional webhook events that matter, and what each says.
EVENTS = {
    "delivered": "delivered",
    "hard_bounce": "bounced",
    "invalid_email": "bounced",
    "soft_bounce": "soft_bounced",
    "spam": "complained",
    "complaint": "complained",
    # Brevo's list of who stopped refused the address, or the reader stopped there.
    "blocked": "unsubscribed",
    "unsubscribed": "unsubscribed",
}
# Brevo's answer that nothing was taken. Not 502: a gateway may say so after Brevo took it.
TOOK_NOTHING = frozenset({429, 503})
ACCOUNT = frozenset({401, 402, 403})


class Unanswered(ServiceUnanswered):
    """Brevo answered something else than it documents."""


@dataclass
class Brevo:
    name: str = "brevo"
    title: str = "Brevo"
    # What Settings, Mail says of the key to paste.
    key_help: str = "An API key (v3) from Brevo's SMTP & API settings."
    # For tests: the safe fetcher's resolver and transport (None: the settings' defaults).
    resolver: object = None
    transport: object = None

    # --- sending ------------------------------------------------------------------------

    def send(self, account: str, message: Message, *, wait: float, within: float) -> Sent:
        payload: dict = {
            "sender": _address(message.from_email),
            "to": [{"email": message.to}],
            "subject": message.subject,
            "textContent": message.text,
            "headers": {**message.headers, "idempotencyKey": message.key[:256]},
        }
        if message.reply_to:
            payload["replyTo"] = _address(message.reply_to)
        try:
            fetcher = self._fetcher(account, wait, within)
            answer = fetcher.post(f"{API}/smtp/email", json.dumps(payload).encode())
        except FetchError as error:
            if never_connected(error):
                return Sent("later", error="network")
            return Sent("unknown", error="network")  # Brevo may have it: no repeat
        except Exception as error:
            return Sent("unknown", error=type(error).__name__)
        status = answer.status
        if 200 <= status < 300:
            found = _json(answer.content)
            message_id = found.get("messageId") if isinstance(found, dict) else None
            if not isinstance(message_id, str) or not message_id:
                # sent, but its events will find no website
                logger.warning("mail.no_id provider=brevo code=%s", status)
                message_id = ""
            return Sent("sent", message_id, code=status)
        if status in TOOK_NOTHING:
            return Sent("later", error="rate" if status == 429 else "server", code=status)
        if status >= 500:
            return Sent("unknown", error="server", code=status)
        if status in ACCOUNT or (status == 400 and _about_sender(answer.content)):
            return Sent("refused", error="account", code=status)
        return Sent("refused", error="address", code=status)

    # --- a sending domain ---------------------------------------------------------------

    def check_domain(self, account: str, domain: str) -> Domain:
        """GET /senders/domains/{name} (Brevo's "validate domain configuration": it looks at
        the DNS), after adding the domain when Brevo doesn't know it (404). Verified once Brevo
        calls it authenticated."""
        name = domain.strip().lower()
        path = f"/senders/domains/{quote(name, safe='')}"
        status, found = self._call(account, "GET", path)
        if status == 404:
            self._expect(*self._call(account, "POST", "/senders/domains", {"name": name}))
        # Asked to authenticate it now (a 4xx while the records are missing changes nothing),
        # then read again.
        self._call(account, "PUT", f"{path}/authenticate")
        found = self._expect(*self._call(account, "GET", path))
        return _domain(name, found)

    def _call(
        self, account: str, method: str, path: str, payload: dict | None = None
    ) -> tuple[int, object]:
        fetcher = self._fetcher(account, CHECK_WITHIN, CHECK_WITHIN)
        url = f"{API}{path}"
        if method == "GET":
            answer = fetcher.fetch(url)
        elif method == "PUT":
            answer = fetcher.put(url, json.dumps(payload or {}).encode())
        else:
            answer = fetcher.post(url, json.dumps(payload or {}).encode())
        if answer.status in ACCOUNT:
            raise AccountRefused(f"Brevo refused the account ({answer.status})")
        return answer.status, _json(answer.content)

    @staticmethod
    def _expect(status: int, found: object) -> dict:
        if not 200 <= status < 300:
            raise Unanswered(f"Brevo answered {status}")
        if not isinstance(found, dict):
            raise Unanswered("not an object")
        return found

    def _fetcher(self, account: str, wait: float, within: float) -> Fetcher:
        return Fetcher(
            resolver=self.resolver,
            transport=self.transport,
            only_hosts=HOSTS,
            respect_robots=False,
            max_redirects=0,
            max_bytes=MAX_ANSWER,
            connect_timeout=wait,
            total_timeout=within,
            user_agent=USER_AGENT,
            headers={
                "api-key": account,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

    # --- the webhook --------------------------------------------------------------------

    def read_webhook(self, body: bytes, headers: Mapping[str, str], secret: str) -> list[MailEvent]:
        _authorized(headers, secret)
        found = json.loads(body)
        each = found if isinstance(found, list) else [found]  # one event, or a batch of them
        # Brevo gives an event no id of its own: the call is known by its body, the same on
        # each of Brevo's tries.
        call = "sha256:" + hashlib.sha256(body).hexdigest()
        events = []
        for event in each:
            if not isinstance(event, dict):
                raise ValueError("not an event")
            said = EVENTS.get(str(event.get("event", "")).lower())
            message_id = event.get("message-id") or event.get("message_id")
            to = event.get("email")
            if said is None or not isinstance(message_id, str) or not message_id:
                continue
            if not isinstance(to, str) or not to:
                continue
            events.append(MailEvent(said, message_id, to, call))
        return events


def _authorized(headers: Mapping[str, str], secret: str) -> None:
    """Whether the call carries the secret, as Basic authentication's password or a Bearer
    token; BadSignature otherwise."""
    given = headers.get("Authorization") or headers.get("authorization") or ""
    scheme, _, credentials = given.strip().partition(" ")
    credentials = credentials.strip()
    if not (secret and scheme and credentials):
        raise BadSignature("unsigned")
    scheme = scheme.lower()
    if scheme == "bearer":
        token = credentials
    elif scheme == "basic":
        try:
            decoded = base64.b64decode(credentials, validate=True).decode()
        except (ValueError, binascii.Error, UnicodeDecodeError):
            raise BadSignature("unreadable") from None
        _, colon, token = decoded.partition(":")
        if not colon:
            raise BadSignature("unreadable")
    else:
        raise BadSignature("unsigned")
    if not hmac.compare_digest(token.encode(), secret.encode()):
        raise BadSignature("not our secret")


def _address(text: str) -> dict:
    name, email = parseaddr(text)
    found = {"email": email or text}
    if name:
        found["name"] = name
    return found


def _about_sender(content: bytes) -> bool:
    found = _json(content)
    said = found.get("message", "") if isinstance(found, dict) else ""
    return isinstance(said, str) and "sender" in said.lower()


def _json(content: bytes):
    try:
        return json.loads(content)
    except (ValueError, UnicodeDecodeError):
        return None


def _domain(name: str, found: dict) -> Domain:
    records = []
    listed = found.get("dns_records")
    for each in listed.values() if isinstance(listed, dict) else []:
        if not isinstance(each, dict):
            continue
        records.append(
            DomainRecord(
                kind=str(each.get("type", "")).upper(),
                name=str(each.get("host_name") or "@"),
                value=str(each.get("value", "")),
                found=each.get("status") is True,
            )
        )
    # Brevo has no failed state: a domain is authenticated, or not yet.
    state = "verified" if found.get("authenticated") is True else "pending"
    return Domain(name, state, tuple(records))
