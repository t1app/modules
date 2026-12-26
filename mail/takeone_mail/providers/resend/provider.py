"""Resend on its HTTP API (https://resend.com/docs/api-reference), through the safe fetcher to
api.resend.com alone. Its webhooks are signed the Svix way (https://docs.svix.com, "Verifying
payloads manually").

Sending: one POST /emails with the message's key as `Idempotency-Key`, which Resend keeps a
day, so a repeat within it sends nothing more; core's tries end within three hours. So an
answer that never came, a 429 or a 5xx is "later"; 401 and 403 are the account's refusal
("account": a bad or revoked key, or a sender on a domain it hasn't verified); another 4xx is
"refused" ("address"); a 409 (the same key in use, or with another message) "unknown".

The key goes in the Authorization header only, and no error, repr or log here holds it, nor an
address: what Resend answers is read for its id and its state, never logged."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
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

API = "https://api.resend.com"
HOSTS = frozenset({"api.resend.com"})
USER_AGENT = "take.one-mail/1.0 (+https://take.one)"
MAX_ANSWER = 256 * 1024
TOLERANCE = 5 * 60  # seconds a webhook's timestamp may be off
CHECK_WITHIN = 6.0  # seconds for each of the three calls of a domain check, inside a request
# Resend's webhook event types that matter, and a bounce's type that is for good.
DELIVERED, BOUNCED, COMPLAINED = "email.delivered", "email.bounced", "email.complained"
FOR_GOOD = "permanent"
DOMAIN_STATE = {"verified": "verified", "failed": "failed"}  # the rest: pending


class Unanswered(ServiceUnanswered):
    """Resend answered something else than it documents."""


@dataclass
class Resend:
    name: str = "resend"
    title: str = "Resend"
    # What Settings, Mail says of the key to paste.
    key_help: str = "An API key with the right to send, from Resend's API Keys."
    # For tests: the safe fetcher's resolver and transport (None: the settings' defaults).
    resolver: object = None
    transport: object = None

    # --- sending ------------------------------------------------------------------------

    def send(self, account: str, message: Message, *, wait: float, within: float) -> Sent:
        payload = {
            "from": message.from_email,
            "to": [message.to],
            "subject": message.subject,
            "text": message.text,
        }
        if message.reply_to:
            payload["reply_to"] = message.reply_to
        if message.headers:
            payload["headers"] = dict(message.headers)
        try:
            fetcher = self._fetcher(account, wait, within, {"Idempotency-Key": message.key[:256]})
            answer = fetcher.post(f"{API}/emails", json.dumps(payload).encode())
        except FetchError as error:  # never reached, or no answer: the key holds a repeat once
            return Sent("later", error="network" if never_connected(error) else "no_answer")
        except Exception as error:
            return Sent("unknown", error=type(error).__name__)
        status = answer.status
        if 200 <= status < 300:
            found = _json(answer.content)
            message_id = found.get("id") if isinstance(found, dict) else None
            if not isinstance(message_id, str) or not message_id:
                # sent, but its events will find no website
                logger.warning("mail.no_id provider=resend code=%s", status)
                message_id = ""
            return Sent("sent", message_id, code=status)
        if status == 429:
            return Sent("later", error="rate", code=status)
        if status >= 500:
            return Sent("later", error="server", code=status)
        if status in (401, 403):
            return Sent("refused", error="account", code=status)
        if status == 409:
            return Sent("unknown", error="key", code=status)
        return Sent("refused", error="address", code=status)

    # --- a sending domain ---------------------------------------------------------------

    def check_domain(self, account: str, domain: str) -> Domain:
        name = domain.strip().lower()
        found = self._find_domain(account, name)
        if found is None:
            found = self._call(account, "POST", "/domains", {"name": name})
        domain_id = str(found.get("id", ""))
        if not domain_id:
            raise Unanswered("a domain without an id")
        self._call(account, "POST", f"/domains/{quote(domain_id, safe='')}/verify", {})
        found = self._call(account, "GET", f"/domains/{quote(domain_id, safe='')}")
        return _domain(name, found)

    def _find_domain(self, account: str, name: str) -> dict | None:
        listed = self._call(account, "GET", "/domains")
        for each in listed.get("data", []) if isinstance(listed.get("data"), list) else []:
            if isinstance(each, dict) and str(each.get("name", "")).lower() == name:
                return each
        return None

    def _call(self, account: str, method: str, path: str, payload: dict | None = None) -> dict:
        fetcher = self._fetcher(account, CHECK_WITHIN, CHECK_WITHIN)
        url = f"{API}{path}"
        if method == "GET":
            answer = fetcher.fetch(url)
        else:
            answer = fetcher.post(url, json.dumps(payload or {}).encode())
        if answer.status in (401, 403):
            raise AccountRefused(f"Resend refused the account ({answer.status})")
        if not 200 <= answer.status < 300:
            raise Unanswered(f"Resend answered {answer.status}")
        found = _json(answer.content)
        if not isinstance(found, dict):
            raise Unanswered("not an object")
        return found

    def _fetcher(
        self, account: str, wait: float, within: float, more: dict | None = None
    ) -> Fetcher:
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
                "Authorization": f"Bearer {account}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                **(more or {}),
            },
        )

    # --- the webhook --------------------------------------------------------------------

    def read_webhook(self, body: bytes, headers: Mapping[str, str], secret: str) -> list[MailEvent]:
        event_id = _verified(body, headers, secret)
        found = json.loads(body)
        if not isinstance(found, dict):
            raise ValueError("not an event")
        kind = found.get("type")
        data = found.get("data")
        if not isinstance(data, dict):
            raise ValueError("an event without its data")
        message_id = data.get("email_id")
        to = data.get("to")
        to = to[0] if isinstance(to, list) and to else to
        if not isinstance(message_id, str) or not message_id or not isinstance(to, str):
            return []
        if kind == DELIVERED:
            said = "delivered"
        elif kind == COMPLAINED:
            said = "complained"
        elif kind == BOUNCED:
            bounce = data.get("bounce")
            bounce_type = bounce.get("type", "") if isinstance(bounce, dict) else ""
            for_good = str(bounce_type).lower() == FOR_GOOD
            said = "bounced" if for_good else "soft_bounced"
        else:
            return []
        return [MailEvent(said, message_id, to, event_id)]


def _verified(body: bytes, headers: Mapping[str, str], secret: str) -> str:
    """The event's id once its Svix signature holds: an HMAC-SHA256 of "id.timestamp.body" with
    the secret (base64 after `whsec_`), within TOLERANCE of now. BadSignature otherwise."""

    def header(name: str) -> str:  # Svix's names, or the same as Standard Webhooks call them
        return headers.get(f"svix-{name}") or headers.get(f"webhook-{name}") or ""

    event_id, stamp, signatures = header("id"), header("timestamp"), header("signature")
    if not (secret and event_id and stamp and signatures):
        raise BadSignature("unsigned")
    try:
        when = int(stamp)
        key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    except (ValueError, binascii.Error):
        raise BadSignature("unreadable") from None
    if abs(time.time() - when) > TOLERANCE:
        raise BadSignature("too old or too new")
    signed = b".".join((event_id.encode(), stamp.encode(), body))
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    for each in signatures.split():
        version, _, given = each.partition(",")
        if version == "v1" and hmac.compare_digest(given, expected):
            return event_id
    raise BadSignature("no signature holds")


def _json(content: bytes):
    try:
        return json.loads(content)
    except (ValueError, UnicodeDecodeError):
        return None


def _domain(name: str, found: dict) -> Domain:
    records = []
    for each in found.get("records", []) if isinstance(found.get("records"), list) else []:
        if not isinstance(each, dict):
            continue
        priority = each.get("priority")
        records.append(
            DomainRecord(
                kind=str(each.get("type", "")),
                name=str(each.get("name", "")),
                value=str(each.get("value", "")),
                found=str(each.get("status", "")).lower() == "verified",
                priority=priority if isinstance(priority, int) else None,
            )
        )
    state = DOMAIN_STATE.get(str(found.get("status", "")).lower(), "pending")
    return Domain(name, state, tuple(records))
