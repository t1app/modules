"""Mailgun on its HTTP API (https://documentation.mailgun.com/docs/mailgun/api-reference/),
through the safe fetcher to api.mailgun.net and api.eu.mailgun.net alone.

**The account** is the private API key, with its region in front when it is the EU's:
"key-..." or "us:key-..." for the US (api.mailgun.net), "eu:key-..." for the EU
(api.eu.mailgun.net). A Mailgun account and its domains live in one region, and a key asks
only its own region's host; a key has no colon of its own, so the prefix can't be mistaken.

**Sending:** one form-encoded POST /v3/<domain>/messages, Basic auth "api:<key>", where
<domain> is the domain of the message's sender (the sending domain the account verified).
Mailgun keeps no idempotency key, so a repeat would send the email twice: only what certainly
never reached Mailgun is "later" (no connection made: refused, unresolved, a connect timeout,
a blocked address), and so are 429 (rate) and 503 (Mailgun not taking messages), which
queue nothing. An answer that never came, or another 5xx, is "unknown": it may be queued,
and is not tried again. 401, 402, 403 and 404 are the account's refusal ("account": a bad or
revoked key, a disabled account, a domain it hasn't, or a sandbox's); another 4xx is
"refused" ("address"). The id Mailgun answers is kept without its angle brackets, as its
webhooks give it.

**A domain:** GET /v4/domains/<name>, and POST /v4/domains to add it when it is not there
(404); the records are its sending ones (SPF and DKIM TXT, the tracking CNAME), never its
receiving MX, which would take the owner's own mail away. Then Mailgun is asked to look at its
DNS at once (PUT /v4/domains/<name>/verify), whose answer is the domain as it then stands.

**The webhook** is signed in its body: `signature.signature` is the hex HMAC-SHA256 of
timestamp + token with the account's webhook signing key, compared in constant time; a
timestamp more than TOLERANCE off is refused; the token is the call's id, so the webhook view
counts a replayed call once (it keeps ids longer than TOLERANCE). Events: failed with severity
permanent is "bounced", temporary "soft_bounced"; complained; delivered.

The key goes in the Authorization header only, and no error, repr or log here holds it, nor an
address: what Mailgun answers is read for its id and its state, never logged."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from email.utils import parseaddr
from urllib.parse import quote, urlencode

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

REGIONS = {"us": "api.mailgun.net", "eu": "api.eu.mailgun.net"}
HOSTS = frozenset(REGIONS.values())
USER_AGENT = "take.one-mail/1.0 (+https://take.one)"
MAX_ANSWER = 256 * 1024
MAX_WEBHOOK = 256 * 1024  # an event is a few kilobytes
TOLERANCE = 5 * 60  # seconds a webhook's timestamp may be off
CHECK_WITHIN = 6.0  # seconds for each of the calls of a domain check, inside a request
ACCOUNT_REFUSED = frozenset({401, 402, 403, 404})
LATER = {429: "rate", 503: "server"}
DOMAIN_STATE = {"active": "verified", "disabled": "failed"}  # the rest ("unverified"): pending


class Unanswered(ServiceUnanswered):
    """Mailgun answered something else than it documents."""


def region_and_key(account: str) -> tuple[str, str]:
    """The API's host and the bare key of an account: "eu:key", "us:key" or "key" (the US)."""
    region, colon, key = account.strip().partition(":")
    if not colon:
        return REGIONS["us"], region
    host = REGIONS.get(region.lower())
    if host is None:
        raise ValueError("an account's region is us or eu")
    return host, key.strip()


@dataclass
class Mailgun:
    name: str = "mailgun"
    title: str = "Mailgun"
    # What Settings, Mail says of the key to paste.
    key_help: str = (
        "Your private API key from Mailgun (not a Domain Sending Key, which can't check the "
        "domain); for its EU region, write eu: before it."
    )
    # For tests: the safe fetcher's resolver and transport (None: the settings' defaults).
    resolver: object = None
    transport: object = None

    # --- sending ------------------------------------------------------------------------

    def send(self, account: str, message: Message, *, wait: float, within: float) -> Sent:
        _, at, domain = parseaddr(message.from_email)[1].rpartition("@")
        domain = domain.strip().lower()
        if not (at and domain):
            return Sent("refused", error="address")
        fields = [
            ("from", message.from_email),
            ("to", message.to),
            ("subject", message.subject),
            ("text", message.text),
        ]
        if message.reply_to:
            fields.append(("h:Reply-To", message.reply_to))
        fields += [(f"h:{name}", value) for name, value in message.headers.items()]
        try:
            host, key = region_and_key(account)
        except ValueError:
            return Sent("refused", error="account")
        try:
            fetcher = self._fetcher(key, wait, within)
            url = f"https://{host}/v3/{quote(domain, safe='')}/messages"
            answer = fetcher.post(url, urlencode(fields).encode())
        except FetchError as error:
            if never_connected(error):
                return Sent("later", error="network")
            return Sent("unknown", error="network")  # it may be queued: no key makes it once
        except Exception as error:
            return Sent("unknown", error=type(error).__name__)
        status = answer.status
        if 200 <= status < 300:
            found = _json(answer.content)
            message_id = found.get("id") if isinstance(found, dict) else None
            if not isinstance(message_id, str) or not message_id.strip("<> "):
                # sent, but its events will find no website
                logger.warning("mail.no_id provider=mailgun code=%s", status)
                message_id = ""
            return Sent("sent", message_id.strip("<> "), code=status)
        if status in LATER:
            return Sent("later", error=LATER[status], code=status)
        if status >= 500:
            return Sent("unknown", error="server", code=status)
        if status in ACCOUNT_REFUSED:
            return Sent("refused", error="account", code=status)
        return Sent("refused", error="address", code=status)

    # --- a sending domain ---------------------------------------------------------------

    def check_domain(self, account: str, domain: str) -> Domain:
        name = domain.strip().lower()
        host, key = region_and_key(account)
        fetcher = self._fetcher(key, CHECK_WITHIN, CHECK_WITHIN)
        at = f"https://{host}/v4/domains/{quote(name, safe='')}"
        answer = fetcher.fetch(at)
        if answer.status == 404:
            answer = fetcher.post(f"https://{host}/v4/domains", urlencode({"name": name}).encode())
        if 200 <= answer.status < 300:
            # Asked to look at the DNS now; its answer is the domain as it then stands.
            verified = fetcher.put(f"{at}/verify")
            if 200 <= verified.status < 300 or verified.status in (401, 402, 403):
                answer = verified
        if answer.status in (401, 402, 403):
            raise AccountRefused(f"Mailgun refused the account ({answer.status})")
        if not 200 <= answer.status < 300:
            raise Unanswered(f"Mailgun answered {answer.status}")
        found = _json(answer.content)
        if not isinstance(found, dict) or not isinstance(found.get("domain"), dict):
            raise Unanswered("not a domain")
        return _domain(name, found)

    def _fetcher(self, key: str, wait: float, within: float) -> Fetcher:
        basic = base64.b64encode(f"api:{key}".encode()).decode()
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
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
        )

    # --- the webhook --------------------------------------------------------------------

    def read_webhook(self, body: bytes, headers: Mapping[str, str], secret: str) -> list[MailEvent]:
        if len(body) > MAX_WEBHOOK:
            raise ValueError("too large for an event")
        found = _json(body)
        if not isinstance(found, dict):
            raise BadSignature("unsigned")  # the signature is in the body: none, none checked
        token = _verified(found.get("signature"), secret)
        data = found.get("event-data")
        if not isinstance(data, dict):
            raise ValueError("an event without its data")
        kind = data.get("event")
        message = data.get("message")
        sent_headers = message.get("headers") if isinstance(message, dict) else None
        message_id = sent_headers.get("message-id") if isinstance(sent_headers, dict) else None
        to = data.get("recipient")
        if not isinstance(message_id, str) or not message_id.strip("<> "):
            return []
        if not isinstance(to, str) or not to:
            return []
        if kind == "delivered":
            said = "delivered"
        elif kind == "complained":
            said = "complained"
        elif kind == "unsubscribed":
            said = "unsubscribed"
        elif kind == "failed" and str(data.get("reason", "")).lower().startswith("suppress-"):
            said = "unsubscribed"  # Mailgun's own list of who stopped refused the address
        elif kind == "failed":
            for_good = str(data.get("severity", "")).lower() == "permanent"
            said = "bounced" if for_good else "soft_bounced"
        else:
            return []
        return [MailEvent(said, message_id.strip("<> "), to, token)]


def _verified(signature, secret: str) -> str:
    """The call's token once Mailgun's signature holds: the hex HMAC-SHA256 of timestamp +
    token with the webhook signing key, within TOLERANCE of now. BadSignature otherwise."""
    if not isinstance(signature, dict):
        raise BadSignature("unsigned")
    stamp, token, given = (signature.get(name) for name in ("timestamp", "token", "signature"))
    if not (secret and isinstance(stamp, str | int) and isinstance(token, str) and token):
        raise BadSignature("unsigned")
    if not isinstance(given, str) or not given:
        raise BadSignature("unsigned")
    try:
        when = int(stamp)
    except ValueError:
        raise BadSignature("unreadable") from None
    if abs(time.time() - when) > TOLERANCE:
        raise BadSignature("too old or too new")
    signed = f"{stamp}{token}".encode()
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(given.lower().encode(), expected.encode()):
        raise BadSignature("no signature holds")
    return token


def _json(content: bytes):
    try:
        return json.loads(content)
    except (ValueError, UnicodeDecodeError):
        return None


def _domain(name: str, found: dict) -> Domain:
    records = []
    listed = found.get("sending_dns_records")
    for each in listed if isinstance(listed, list) else []:
        if not isinstance(each, dict):
            continue
        priority = each.get("priority")
        try:
            priority = int(priority) if priority not in (None, "") else None
        except (TypeError, ValueError):
            priority = None
        records.append(
            DomainRecord(
                kind=str(each.get("record_type", "")).upper(),
                name=str(each.get("name", "")),
                value=str(each.get("value", "")),
                found=str(each.get("valid", "")).lower() == "valid",
                priority=priority,
            )
        )
    state = DOMAIN_STATE.get(str(found["domain"].get("state", "")).lower(), "pending")
    return Domain(name, state, tuple(records))
