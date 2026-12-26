"""Brevo's contacts on its API v3 (https://developers.brevo.com/reference), through the safe
fetcher to api.brevo.com alone.

- **Connecting** is the owner's API key (Brevo, "SMTP & API", "API keys"), not a trip there and
  back: `connect_key` asks ".../account" with it and gives the Account. The key never expires;
  revoked there, a call answers 401 (Refused). Brevo has one host for every account, so
  `place` is "".
- **People** are contacts, by their address. A POST to ".../contacts" with `updateEnabled`
  adds or changes one: a stop is `emailBlacklisted` true (Brevo's own "unsubscribed from
  emails"); a yes adds them to the list with their names, and never sends `emailBlacklisted`
  false, so a contact who stopped there is never made emailable again from here. A person of
  whom nothing is known isn't sent. Brevo's contacts have no tags and no language field of
  their own: neither is sent. More than BATCH_FROM go as an import (".../contacts/import"),
  which Brevo runs by itself: the yeses in one, the stops in another with `emailBlacklist`.
- **Back:** `emailBlacklisted`, or the list among the contact's `listUnsubscribed`, is a stop;
  else a contact of the list is "client", or "confirmed" when Brevo recorded its double opt-in
  (the `DOUBLE_OPT-IN` attribute its forms set on the confirmation).
- **Events** go to ".../events" with the same key (Brevo's events API; the older tracker's
  separate `ma-key` isn't used). An account without it answers 403 or 404: the event is
  dropped (False) and the rest works.
- **The webhook** is Brevo's marketing webhook, account-wide; it has no signature, so its
  address holds a secret of ours (views.py). "unsubscribed", "spam" (a complaint) and
  "hardBounce" are a stop; "listAddition" is read from the API. Brevo posts JSON.

The key goes in the `api-key` header only, and no error, repr or log here holds it, nor an
address: what Brevo answers is read, never logged."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

from takeone_core.contracts.audience import Person, Said
from takeone_core.fetch import Fetcher, FetchError

from ...interface import (
    Account,
    Audience,
    Changes,
    Event,
    Heard,
    NotTaken,
    Pushed,
    Refused,
    Unreachable,
)

logger = logging.getLogger("takeone.marketing")

HOST = "api.brevo.com"
API = f"https://{HOST}/v3"
USER_AGENT = "take.one-marketing/1.0 (+https://take.one)"
MAX_ANSWER = 4 * 1024 * 1024  # a page of 500 contacts, their attributes too
WITHIN = 20.0  # seconds a call may take, in a job
PAGE = 500  # Brevo's most contacts a page
LISTS = 50  # Brevo's most lists a page; an account has a few
BATCH_FROM = 10  # more people than this in a push go as an import
MAX_KEY = 200
_KEY = re.compile(r"[A-Za-z0-9_-]{16,200}")
_LIST = re.compile(r"[0-9]{1,12}")
_EVENT = re.compile(r"[^A-Za-z0-9_-]+")
MAX_EVENT = 100
_PROPERTY = re.compile(r"[^A-Za-z0-9_]+")
MAX_PROPERTY = 500
STOPS = frozenset({"unsubscribed", "spam", "hardBounce"})
LOOKS = frozenset({"listAddition"})
DOUBLE_OPT_IN = "DOUBLE_OPT-IN"
_YES = frozenset({"1", "yes", "true"})


def _json(content: bytes):
    try:
        return json.loads(content or b"null")
    except (ValueError, UnicodeDecodeError):
        return None


def _when(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        found = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo is not None else None


def _list_id(audience_id: str) -> int:
    """The list's id as Brevo's number; Unreachable for one that isn't (so no path is made of
    it)."""
    if not isinstance(audience_id, str) or not _LIST.fullmatch(audience_id):
        raise Unreachable("not a Brevo list")
    return int(audience_id)


def _names(person: Person) -> dict[str, str]:
    """FIRSTNAME and LASTNAME: the first name, and the rest of the name after it."""
    first = person.first_name or (person.name.split()[0] if person.name.split() else "")
    rest = person.name
    if first and rest.startswith(first):
        rest = rest[len(first) :]
    elif person.first_name:
        rest = ""
    found = {"FIRSTNAME": first.strip(), "LASTNAME": rest.strip()}
    return {key: value for key, value in found.items() if value}


def _contact(person: Person, list_id: int) -> dict | None:
    """The POST of `person`, or None for one of whom nothing is known. Never
    `emailBlacklisted` false: a yes here never takes a stop there away."""
    if person.emails == "stopped":
        return {"email": person.email, "emailBlacklisted": True, "updateEnabled": True}
    if person.emails not in ("client", "confirmed"):
        return None
    body: dict = {"email": person.email, "listIds": [list_id], "updateEnabled": True}
    if names := _names(person):
        body["attributes"] = names
    return body


def _yes(value) -> bool:
    if value is True or (type(value) is int and value == 1):
        return True
    return isinstance(value, str) and value.strip().lower() in _YES


def _said(contact, list_id: int) -> Said | None:
    if not isinstance(contact, dict):
        return None
    email = contact.get("email")
    if not isinstance(email, str) or not email:
        return None
    attributes = contact.get("attributes") if isinstance(contact.get("attributes"), dict) else {}
    unsubscribed = contact.get("listUnsubscribed")
    left = isinstance(unsubscribed, list) and list_id in unsubscribed
    if contact.get("emailBlacklisted") is not False or left:
        # Anything but a plain "not blacklisted" is a stop: the safe direction.
        emails = "stopped"
    elif _yes(attributes.get(DOUBLE_OPT_IN)):
        emails = "confirmed"
    else:
        emails = "client"
    first = attributes.get("FIRSTNAME") if isinstance(attributes.get("FIRSTNAME"), str) else ""
    last = attributes.get("LASTNAME") if isinstance(attributes.get("LASTNAME"), str) else ""
    return Said(
        email=email,
        emails=emails,
        name=f"{first} {last}".strip(),
        first_name=first.strip(),
        at=_when(contact.get("modifiedAt")),
    )


def event_name(kind: str) -> str:
    """A happening's kind as Brevo's event's name: `shop.order_paid` is `shop_order_paid`."""
    return _EVENT.sub("_", kind)[:MAX_EVENT] or "happening"


def _properties(values: Mapping[str, str]) -> dict[str, str]:
    found = {}
    for key, value in values.items():
        name = _PROPERTY.sub("_", str(key))[:40]
        if name:
            found[name] = str(value)[:MAX_PROPERTY]
    return found


def _since(since: datetime) -> str:
    """Brevo's `modifiedSince`: UTC, "YYYY-MM-DDTHH:mm:ss.SSSZ"."""
    moment = since.astimezone(UTC) if since.tzinfo is not None else since.replace(tzinfo=UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


@dataclass
class Brevo:
    name: str = "brevo"
    title: str = "Brevo"
    connects_by: str = "key"  # the owner's API key, never a trip there and back
    # For tests: the safe fetcher's resolver and transport (None: the settings' defaults).
    resolver: object = None
    transport: object = None

    key_help: str = "An API key from Brevo's SMTP & API, API keys."
    webhook_body: str = "json"  # Brevo posts JSON

    def configured(self) -> bool:
        """The server needs nothing of its own for Brevo: the owner's key connects it."""
        return True

    # --- connecting -----------------------------------------------------------------------

    def connect_url(self, state: str, return_url: str, verifier: str = "") -> str:
        raise Unreachable("Brevo connects with a key")

    def finish_connect(self, code: str, return_url: str, verifier: str = "") -> Account:
        raise Unreachable("Brevo connects with a key")

    def connect_key(self, key: str) -> Account:
        """The account of the owner's API key; Refused for one that isn't a key, or that Brevo
        refuses."""
        key = key.strip() if isinstance(key, str) else ""
        if not _KEY.fullmatch(key):
            raise Refused("That isn't a Brevo API key")
        status, found = self._call(Account(key), "GET", "/account")
        if status != 200 or not isinstance(found, dict):
            raise Unreachable(f"Brevo answered {status}")
        name = found.get("companyName")
        return Account(key, "", name[:200] if isinstance(name, str) else "")

    # --- the API --------------------------------------------------------------------------

    def _fetcher(self, key: str) -> Fetcher:
        return Fetcher(
            resolver=self.resolver,
            transport=self.transport,
            only_hosts=frozenset({HOST}),
            respect_robots=False,
            max_redirects=0,
            max_bytes=MAX_ANSWER,
            connect_timeout=5.0,
            total_timeout=WITHIN,
            user_agent=USER_AGENT,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "api-key": key,
            },
        )

    @staticmethod
    def _answer(call):
        try:
            return call()
        except FetchError as error:
            raise Unreachable(type(error).__name__) from None

    def _call(self, account: Account, method: str, path: str, payload=None, *, refuse=True):
        """(status, the answer's JSON) of a call to Brevo; Refused for 401 (and 403 with
        `refuse`), Unreachable for 429, a 5xx or no answer."""
        if not _KEY.fullmatch(account.token or ""):
            raise Refused("no Brevo key")
        fetcher = self._fetcher(account.token)
        url = f"{API}{path}"
        body = json.dumps(payload).encode() if payload is not None else b""
        if method == "GET":
            answer = self._answer(lambda: fetcher.fetch(url))
        elif method == "PUT":
            answer = self._answer(lambda: fetcher.put(url, body))
        elif method == "DELETE":
            answer = self._answer(lambda: fetcher.delete(url))
        else:
            answer = self._answer(lambda: fetcher.post(url, body))
        if answer.status == 401 or (refuse and answer.status == 403):
            raise Refused(f"Brevo refused the key ({answer.status})")
        if answer.status == 429 or answer.status >= 500:
            raise Unreachable(f"Brevo answered {answer.status}")
        return answer.status, _json(answer.content)

    def audiences(self, account: Account) -> list[Audience]:
        query = urlencode([("limit", str(LISTS)), ("offset", "0"), ("sort", "asc")])
        status, found = self._call(account, "GET", f"/contacts/lists?{query}")
        if status != 200 or not isinstance(found, dict):
            raise Unreachable(f"Brevo answered {status}")
        lists = []
        for each in found.get("lists") if isinstance(found.get("lists"), list) else []:
            if not isinstance(each, dict) or type(each.get("id")) is not int:
                continue
            members = each.get("uniqueSubscribers", each.get("totalSubscribers"))
            lists.append(
                Audience(
                    str(each["id"]),
                    str(each.get("name") or each["id"])[:200],
                    members if type(members) is int else 0,
                )
            )
        return lists

    def watch(self, account: Account, audience_id: str, url: str, secret: str = "") -> str:
        _list_id(audience_id)
        payload = {
            "url": url,
            "description": "take.one: stops and new people",
            "events": sorted(STOPS | LOOKS),
            "type": "marketing",
        }
        status, found = self._call(account, "POST", "/webhooks", payload)
        hook = found.get("id") if isinstance(found, dict) else None
        if status not in (200, 201) or type(hook) is not int:
            raise Unreachable(f"Brevo answered {status}")
        return str(hook)

    def unwatch(self, account: Account, audience_id: str, hook_id: str) -> None:
        if not _LIST.fullmatch(hook_id or ""):
            return  # not one of Brevo's: there is nothing there to take away
        status, _ = self._call(account, "DELETE", f"/webhooks/{hook_id}")
        if status not in (200, 204, 404):
            raise Unreachable(f"Brevo answered {status}")

    # --- people and events ----------------------------------------------------------------

    def push(self, account: Account, audience_id: str, people: Sequence[Person]) -> Pushed:
        """Every stop on its own POST, the addresses Brevo didn't take given back; the yeses
        one by one up to BATCH_FROM, else as one import."""
        list_id = _list_id(audience_id)
        failed, sent = [], 0
        for person in (p for p in people if p.emails == "stopped"):
            if self._send(account, _contact(person, list_id)):
                sent += 1
            else:
                failed.append(person.email)
        yeses = [
            b
            for b in (_contact(p, list_id) for p in people if p.emails != "stopped")
            if b is not None
        ]
        if len(yeses) > BATCH_FROM:
            return Pushed(sent + self._import(account, list_id, yeses), tuple(failed))
        sent += sum(self._send(account, body) for body in yeses)
        return Pushed(sent, tuple(failed))

    def _send(self, account: Account, body: dict) -> bool:
        status, _ = self._call(account, "POST", "/contacts", body)
        if 200 <= status < 300:
            return True
        logger.warning("marketing.member_refused app=brevo code=%s", status)  # this one only
        return False

    def erase(self, account: Account, audience_id: str, email: str) -> None:
        """Delete the contact for good (DELETE ".../contacts/<email>"); one not there is fine."""
        status, _ = self._call(account, "DELETE", f"/contacts/{quote(email, safe='')}")
        if status not in (200, 204, 404):
            raise (NotTaken if 400 <= status < 500 else Unreachable)(f"Brevo answered {status}")

    def disconnect(self, account: Account, audience_id: str, hook_id: str) -> None:
        """A key can't be given back by an app: the webhook is taken away."""
        self.unwatch(account, audience_id, hook_id)

    def _import(self, account: Account, list_id: int, bodies: list[dict]) -> int:
        yeses = [
            {"email": b["email"], **({"attributes": b["attributes"]} if "attributes" in b else {})}
            for b in bodies
            if not b.get("emailBlacklisted")
        ]
        stops = [{"email": b["email"]} for b in bodies if b.get("emailBlacklisted")]
        imports = []
        if stops:
            imports.append(
                {"jsonBody": stops, "emailBlacklist": True, "updateExistingContacts": True}
            )
        if yeses:
            imports.append(
                {
                    "jsonBody": yeses,
                    "listIds": [list_id],
                    "updateExistingContacts": True,
                    "emptyContactsAttributes": False,
                }
            )
        for payload in imports:
            status, _ = self._call(account, "POST", "/contacts/import", payload)
            if status not in (200, 201, 202):
                raise Unreachable(f"Brevo answered {status}")
        return len(bodies)

    def push_event(self, account: Account, audience_id: str, event: Event) -> bool:
        """Only for a contact on the list who isn't blacklisted, as the other apps: nobody
        Brevo doesn't have, or who stopped there, reaches its automations."""
        status, found = self._call(account, "GET", f"/contacts/{quote(event.email, safe='')}")
        found = found if isinstance(found, dict) else {}
        lists = found.get("listIds") if isinstance(found.get("listIds"), list) else []
        if status != 200 or found.get("emailBlacklisted") is not False:
            return False
        if _list_id(audience_id) not in lists:
            return False
        payload = {
            "event_name": event_name(event.name),
            "event_date": event.at.isoformat(timespec="seconds"),
            "identifiers": {"email_id": event.email},
            "event_properties": _properties(event.values),
        }
        status, _ = self._call(account, "POST", "/events", payload, refuse=False)
        if 200 <= status < 300:
            return True
        # 403/404: the account hasn't Brevo's events; 400: Brevo won't take this one.
        logger.warning("marketing.event_refused app=brevo code=%s", status)
        return False

    def changes(
        self, account: Account, audience_id: str, since: datetime | None, page: int
    ) -> Changes:
        list_id = _list_id(audience_id)
        query = [("limit", str(PAGE)), ("offset", str(page * PAGE)), ("sort", "asc")]
        if since is not None:
            query.append(("modifiedSince", _since(since)))
        path = f"/contacts/lists/{list_id}/contacts?{urlencode(query)}"
        status, found = self._call(account, "GET", path)
        if status == 404 or (status == 200 and found is None):  # no contacts changed there
            return Changes(())
        if (
            status != 200
            or not isinstance(found, dict)
            or not isinstance(found.get("contacts"), list)
        ):
            raise Unreachable(f"Brevo answered {status}")
        contacts = found["contacts"][:PAGE]
        said = tuple(s for s in (_said(c, list_id) for c in contacts) if s is not None)
        total = found.get("count")
        more = type(total) is int and (page + 1) * PAGE < total and len(contacts) == PAGE
        return Changes(said, more)

    # --- the webhook ----------------------------------------------------------------------

    def read_webhook(
        self, form: Mapping, *, body: bytes = b"", headers: Mapping | None = None, secret=""
    ) -> Heard | None:
        """Brevo's JSON body, as a mapping (it signs nothing: the address's secret was the
        authority). Its `list_id` names the lists the event is of, all of them heard; a stop
        is of the whole account, whatever list it names."""
        kind = form.get("event")
        if not isinstance(kind, str) or not kind:
            raise ValueError("not a Brevo webhook")
        lists = form.get("list_id")
        if type(lists) is int or (isinstance(lists, str) and _LIST.fullmatch(lists)):
            lists = [lists]
        if (not isinstance(lists, list) or not lists) and kind in STOPS:
            lists = [""]  # a stop is of the whole account: taken without its list
        if not isinstance(lists, list) or not lists:
            raise ValueError("a Brevo webhook without its list")
        first = lists[0]
        if first == "" and kind in STOPS:
            pass
        elif not (type(first) is int or (isinstance(first, str) and _LIST.fullmatch(first))):
            raise ValueError("a Brevo webhook without its list")
        audience_id = str(first)
        named = tuple(str(x) for x in lists if type(x) is int or isinstance(x, str))
        if kind in STOPS:
            email = form.get("email")
            if not isinstance(email, str) or not email:
                raise ValueError("a stop without its address")
            return Heard(audience_id, said=Said(email=email, emails="stopped"), audiences=named)
        if kind in LOOKS:
            return Heard(audience_id, look=True, audiences=named)
        return None
