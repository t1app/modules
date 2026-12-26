"""Postmark on its HTTP API (https://postmarkapp.com/developer), through the safe fetcher to
api.postmarkapp.com alone.

**The account** is a Server API token (`X-Postmark-Server-Token`), which sends; a domain is the
Account API's (`X-Postmark-Account-Token`). So `account` is "<server token>" or
"<server token>:<account token>"; with the server token alone, a domain check asks with it and
Postmark's 401 says AccountRefused.

**Sending:** one POST /email. Postmark knows no idempotency key, so a repeat of one that reached
it may send it twice: only what certainly never reached Postmark is "later" (no address for its
host, a connection never made, a 429, a 503 of its maintenance); an answer that never came after
the request went out, or another 5xx, is "unknown", and core doesn't try it again. 401 and the
ErrorCodes of the account (ACCOUNT_ERRORS: a bad token, a sender it hasn't confirmed, no
credits, an account still pending) are "refused" ("account"); another 4xx "refused" ("address").

**The webhook** (Delivery, Bounce, SpamComplaint) is not signed by Postmark: it comes with HTTP
Basic auth, set on the webhook in Postmark (`HttpAuth`), whose password is our secret; the user
name is not ours to check. One call is one event.

The tokens go in their headers only, and no error, repr or log here holds them, nor an address:
what Postmark answers is read for its id and its state, never logged."""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass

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
from takeone_core.fetch import Blocked, Fetcher, FetchError, never_connected

logger = logging.getLogger("takeone.mail")

API = "https://api.postmarkapp.com"
HOSTS = frozenset({"api.postmarkapp.com"})
USER_AGENT = "take.one-mail/1.0 (+https://take.one)"
MAX_ANSWER = 256 * 1024
CHECK_WITHIN = 4.0  # seconds for each of the (up to five) calls of a domain check, in a request
# Postmark's ErrorCodes (https://postmarkapp.com/developer/api/overview#error-codes) that are the
# account's: a bad token, no sender signature / not confirmed, not allowed to send (credits),
# pending approval.
ACCOUNT_ERRORS = frozenset({10, 400, 401, 405, 412})
# Bounce types (https://postmarkapp.com/developer/api/bounce-api#bounce-types): for good, for now;
# the rest (an auto-responder, a changed address, a challenge, ...) are no bounce.
FOR_GOOD = frozenset({"HardBounce", "BadEmailAddress", "ManuallyDeactivated"})
FOR_NOW = frozenset(
    {"SoftBounce", "Transient", "DnsError", "Blocked", "DMARCPolicy", "Undeliverable", "Unknown"}
)
# The reader stopped the emails at Postmark (its unsubscribe link, or a stream's suppression).
STOPPED = frozenset({"Unsubscribe", "SubscriptionChange"})
RETURN_PATH = "pm-bounces"  # the Return-Path subdomain a new domain is given


class Unanswered(ServiceUnanswered):
    """Postmark answered something else than it documents."""


@dataclass
class Postmark:
    name: str = "postmark"
    title: str = "Postmark"
    # What Settings, Mail says of the key to paste.
    key_help: str = (
        "Your server token and your account token, as server:account, both from Postmark's "
        "API Tokens."
    )
    # For tests: the safe fetcher's resolver and transport (None: the settings' defaults).
    resolver: object = None
    transport: object = None

    # --- sending ------------------------------------------------------------------------

    def send(self, account: str, message: Message, *, wait: float, within: float) -> Sent:
        payload: dict = {
            "From": message.from_email,
            "To": message.to,
            "Subject": message.subject,
            "TextBody": message.text,
        }
        if message.reply_to:
            payload["ReplyTo"] = message.reply_to
        if message.headers:
            payload["Headers"] = [{"Name": k, "Value": v} for k, v in message.headers.items()]
        reached = []
        try:
            server, _ = _tokens(account)
            fetcher = self._fetcher({"X-Postmark-Server-Token": server}, wait, within)
            inner = fetcher.transport

            def transport(request):
                reached.append(True)
                return inner(request)

            fetcher.transport = transport
            answer = fetcher.post(f"{API}/email", json.dumps(payload).encode())
        except FetchError as error:
            # Postmark counts no repeat once: tried again only if it certainly never got it.
            if not reached or isinstance(error, Blocked) or never_connected(error):
                return Sent("later", error="network")
            return Sent("unknown", error="network")
        except Exception as error:
            return Sent("unknown", error=type(error).__name__)
        status = answer.status
        found = _json(answer.content)
        found = found if isinstance(found, dict) else {}
        code = found.get("ErrorCode")
        if 200 <= status < 300 and code in (0, None):
            message_id = found.get("MessageID")
            if not isinstance(message_id, str) or not message_id:
                # sent, but its events will find no website
                logger.warning("mail.no_id provider=postmark code=%s", status)
                message_id = ""
            return Sent("sent", message_id, code=status)
        if status == 429:
            return Sent("later", error="rate", code=status)
        if status == 503:  # its maintenance: nothing was taken
            return Sent("later", error="server", code=status)
        if status >= 500:
            return Sent("unknown", error="server", code=status)
        if status == 401 or code in ACCOUNT_ERRORS:
            return Sent("refused", error="account", code=status)
        return Sent("refused", error="address", code=status)

    # --- a sending domain ---------------------------------------------------------------

    def check_domain(self, account: str, domain: str) -> Domain:
        """The domain, added when Postmark doesn't know it; Postmark is asked to look at its DNS
        now (PUT verifyDkim and verifyReturnPath: a refusal there, as records still missing,
        changes nothing but the account's), and what it found is read."""
        name = domain.strip().lower()
        found = self._find_domain(account, name)
        if found is None:
            added = {"Name": name, "ReturnPathDomain": f"{RETURN_PATH}.{name}"}
            found = self._call(account, "POST", "/domains", added)
        domain_id = found.get("ID")
        if not isinstance(domain_id, int) or isinstance(domain_id, bool):
            raise Unanswered("a domain without an id")
        for verify in ("verifyDkim", "verifyReturnPath"):
            try:
                self._call(account, "PUT", f"/domains/{domain_id}/{verify}")
            except Unanswered:  # the records aren't there yet: the GET says so
                pass
        return _domain(name, self._call(account, "GET", f"/domains/{domain_id}"))

    def _find_domain(self, account: str, name: str) -> dict | None:
        listed = self._call(account, "GET", "/domains?count=500&offset=0")
        domains = listed.get("Domains")
        for each in domains if isinstance(domains, list) else []:
            if isinstance(each, dict) and str(each.get("Name", "")).lower() == name:
                return each
        return None

    def _call(self, account: str, method: str, path: str, payload: dict | None = None) -> dict:
        _, token = _tokens(account)
        fetcher = self._fetcher({"X-Postmark-Account-Token": token}, CHECK_WITHIN, CHECK_WITHIN)
        url = f"{API}{path}"
        if method == "GET":
            answer = fetcher.fetch(url)
        elif method == "PUT":
            answer = fetcher.put(url, json.dumps(payload or {}).encode())
        else:
            answer = fetcher.post(url, json.dumps(payload or {}).encode())
        found = _json(answer.content)
        code = found.get("ErrorCode") if isinstance(found, dict) else None
        if answer.status in (401, 403) or code == 10:
            raise AccountRefused(f"Postmark refused the account ({answer.status})")
        if not 200 <= answer.status < 300:
            raise Unanswered(f"Postmark answered {answer.status} ({code})")
        if not isinstance(found, dict):
            raise Unanswered("not an object")
        return found

    def _fetcher(self, token: dict, wait: float, within: float) -> Fetcher:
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
            headers={"Content-Type": "application/json", "Accept": "application/json", **token},
        )

    # --- the webhook --------------------------------------------------------------------

    def read_webhook(self, body: bytes, headers: Mapping[str, str], secret: str) -> list[MailEvent]:
        _authorized(headers, secret)
        found = json.loads(body)
        if not isinstance(found, dict):
            raise ValueError("not an event")
        record = found.get("RecordType")
        message_id = found.get("MessageID")
        to = found.get("Recipient") if record == "Delivery" else found.get("Email")
        if not isinstance(message_id, str) or not message_id or not isinstance(to, str):
            return []
        if record == "Delivery":
            said = "delivered"
        elif record == "SpamComplaint":
            said = "complained"
        elif record == "Bounce":
            kind = found.get("Type")
            if kind == "SpamComplaint":
                said = "complained"
            elif kind in STOPPED:
                said = "unsubscribed"
            elif kind in FOR_GOOD:
                said = "bounced"
            elif kind in FOR_NOW:
                said = "soft_bounced"
            else:
                return []
        else:
            return []
        event_id = found.get("ID")
        call = f"{record}:{event_id if event_id not in (None, '') else message_id}"
        return [MailEvent(said, message_id, to, call)]


def _tokens(account: str) -> tuple[str, str]:
    """The server token, and the account token (the server's when it is not given)."""
    server, _, token = account.partition(":")
    return server, token or server


def _authorized(headers: Mapping[str, str], secret: str) -> None:
    """The call's Basic auth holds our secret as its password; BadSignature otherwise."""
    given = headers.get("Authorization") or headers.get("authorization") or ""
    scheme, _, encoded = given.partition(" ")
    if not (secret and scheme.lower() == "basic" and encoded):
        raise BadSignature("unsigned")
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode()
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise BadSignature("unreadable") from None
    _, colon, password = decoded.partition(":")
    if not colon or not hmac.compare_digest(password.encode(), secret.encode()):
        raise BadSignature("not our secret")


def _json(content: bytes):
    try:
        return json.loads(content)
    except (ValueError, UnicodeDecodeError):
        return None


def _domain(name: str, found: dict) -> Domain:
    records = []
    # A new domain's DKIM key, or a changed one, waits as "pending" until its record is found.
    pending = found.get("DKIMPendingHost")
    dkim_host = pending or found.get("DKIMHost")
    dkim_value = found.get("DKIMPendingTextValue") if pending else found.get("DKIMTextValue")
    if dkim_host:
        records.append(
            DomainRecord(
                kind="TXT",
                name=str(dkim_host),
                value=str(dkim_value or ""),
                found=not pending and found.get("DKIMVerified") is True,
            )
        )
    if found.get("ReturnPathDomain"):
        records.append(
            DomainRecord(
                kind="CNAME",
                name=str(found["ReturnPathDomain"]),
                value=str(found.get("ReturnPathDomainCNAMEValue") or ""),
                found=bool(found.get("ReturnPathDomainVerified")),
            )
        )
    # Verified once its DKIM is (a key that is changed keeps signing until the new one is found).
    state = "verified" if found.get("DKIMVerified") is True else "pending"
    return Domain(name, state, tuple(records))
