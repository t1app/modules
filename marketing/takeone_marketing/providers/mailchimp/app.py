"""Mailchimp on its Marketing API (https://mailchimp.com/developer/marketing/), through the safe
fetcher to login.mailchimp.com and the account's own data center alone.

- **Connecting** is Mailchimp's OAuth 2 (".../oauth2/authorize", then ".../oauth2/token"); its
  tokens don't expire. The metadata (".../oauth2/metadata") says the account's data center
  (`dc`), whose API is `https://<dc>.api.mailchimp.com/3.0`; a `dc` that isn't letters and
  digits is refused, so no other host is ever asked.
- **People** are members, by the MD5 of the lower-cased address. A PUT adds or changes one: a
  stop is `status` "unsubscribed"; a yes is only `status_if_new` "subscribed", so a member who
  stopped there is never subscribed again from here. A person of whom nothing is known isn't
  sent. Their tags are added (never taken away). Each stop goes on its own PUT; more than
  BATCH_FROM yeses go as one batch operation (".../batches"), whose failures the sync asks
  for (`batch_errors`). A person deleted here is deleted there for good (`erase`).
- **Back:** "unsubscribed" and "cleaned" are a stop; "subscribed" is "client", never
  "confirmed", since nothing there proves a confirmed opt-in;
  "pending", "transactional" and "archived" say nothing. Read in the order they changed.
- **Events** go to ".../members/<hash>/events", named after the happening's kind.
- **The webhook** has no signature: its address holds a secret of ours (views.py). It is
  registered on the list for the owner's and the members' own changes, never the API's (ours),
  so a push of ours doesn't come back.

The token goes in the Authorization header only, and no error, repr or log here holds it, nor
an address: what Mailchimp answers is read, never logged."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote, urlencode

from django.conf import settings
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

LOGIN = "login.mailchimp.com"
AUTHORIZE = f"https://{LOGIN}/oauth2/authorize"
TOKEN = f"https://{LOGIN}/oauth2/token"
METADATA = f"https://{LOGIN}/oauth2/metadata"
USER_AGENT = "take.one-marketing/1.0 (+https://take.one)"
_PLACE = re.compile(r"[a-z]{2,4}[0-9]{1,3}")
MAX_ANSWER = 4 * 1024 * 1024  # a page of 500 members, their fields only
WITHIN = 20.0  # seconds a call may take, in a job
PAGE = 500
LISTS = 100  # audiences read; an account has a few
BATCH_FROM = 10  # more people than this in a push go as one batch operation
MAX_EVENT = 30  # an event's name, as Mailchimp allows
_EVENT = re.compile(r"[^A-Za-z0-9_-]+")
_PROPERTY = re.compile(r"[^A-Za-z0-9_]+")
MAX_PROPERTY = 500
# The languages Mailchimp knows for a member (its "language" field); another one isn't sent.
LANGUAGES = frozenset(
    "en ar af be bg ca zh hr cs da nl et fa fi fr de el he hi hu is id ga it ja km ko lv lt mt "
    "ms mk no pl pt ro ru sr sk sl es sw sv ta th tr uk vi".split()
)
STOPS = frozenset({"unsubscribed", "cleaned"})
MEMBER_FIELDS = ",".join(
    f"members.{name}"
    for name in (
        "email_address",
        "status",
        "merge_fields",
        "language",
        "tags",
        "timestamp_opt",
        "ip_opt",
        "last_changed",
    )
)


def subscriber_hash(email: str) -> str:
    """Mailchimp's id of a member: the MD5 of the lower-cased address (not a secret)."""
    return hashlib.md5(email.strip().lower().encode(), usedforsecurity=False).hexdigest()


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


def _names(person: Person) -> dict[str, str]:
    """FNAME and LNAME: the first name, and the rest of the name after it."""
    first = person.first_name or (person.name.split()[0] if person.name.split() else "")
    rest = person.name
    if first and rest.startswith(first):
        rest = rest[len(first) :]
    elif person.first_name:
        rest = ""
    found = {"FNAME": first.strip(), "LNAME": rest.strip()}
    return {key: value for key, value in found.items() if value}


def _member(person: Person) -> dict | None:
    """The PUT of `person`, or None for one of whom nothing is known."""
    if person.emails == "stopped":
        return {
            "email_address": person.email,
            "status_if_new": "unsubscribed",
            "status": "unsubscribed",
        }
    if person.emails not in ("client", "confirmed"):
        return None
    body: dict = {"email_address": person.email, "status_if_new": "subscribed"}
    if names := _names(person):
        body["merge_fields"] = names
    if person.language in LANGUAGES:
        body["language"] = person.language
    return body


def _said(member) -> Said | None:
    if not isinstance(member, dict):
        return None
    email = member.get("email_address")
    if not isinstance(email, str) or not email:
        return None
    status = member.get("status")
    if status in STOPS:
        emails = "stopped"
    elif status == "subscribed":
        # Never "confirmed" (docs/decisions/modules.md): timestamp_opt and ip_opt may come
        # with any sign-up.
        emails = "client"
    else:
        emails = ""
    merges = member.get("merge_fields") if isinstance(member.get("merge_fields"), dict) else {}
    first = merges.get("FNAME") if isinstance(merges.get("FNAME"), str) else ""
    last = merges.get("LNAME") if isinstance(merges.get("LNAME"), str) else ""
    tags = member.get("tags") if isinstance(member.get("tags"), list) else []
    language = member.get("language")
    return Said(
        email=email,
        emails=emails,
        name=f"{first} {last}".strip(),
        first_name=first.strip(),
        language=language if isinstance(language, str) else "",
        tags=tuple(
            t["name"] for t in tags if isinstance(t, dict) and isinstance(t.get("name"), str)
        ),
        at=_when(member.get("last_changed")),
    )


def event_name(kind: str) -> str:
    """A happening's kind as Mailchimp's event's name: `shop.order_paid` is `shop_order_paid`."""
    return _EVENT.sub("_", kind)[:MAX_EVENT] or "happening"


def _properties(values: Mapping[str, str]) -> dict[str, str]:
    found = {}
    for key, value in values.items():
        name = _PROPERTY.sub("_", str(key))[:40]
        if name:
            found[name] = str(value)[:MAX_PROPERTY]
    return found


@dataclass
class Mailchimp:
    name: str = "mailchimp"
    title: str = "Mailchimp"
    connects_by: str = "oauth"
    webhook_body: str = "form"  # Mailchimp posts application/x-www-form-urlencoded
    # For tests: the safe fetcher's resolver and transport (None: the settings' defaults).
    resolver: object = None
    transport: object = None

    def configured(self) -> bool:
        return bool(
            settings.TAKEONE_MAILCHIMP_CLIENT_ID and settings.TAKEONE_MAILCHIMP_CLIENT_SECRET
        )

    # --- connecting -----------------------------------------------------------------------

    def connect_url(self, state: str, return_url: str, verifier: str = "") -> str:
        query = urlencode(
            [
                ("response_type", "code"),
                ("client_id", settings.TAKEONE_MAILCHIMP_CLIENT_ID),
                ("redirect_uri", return_url),
                ("state", state),
            ]
        )
        return f"{AUTHORIZE}?{query}"

    def finish_connect(self, code: str, return_url: str, verifier: str = "") -> Account:
        form = urlencode(
            [
                ("grant_type", "authorization_code"),
                ("client_id", settings.TAKEONE_MAILCHIMP_CLIENT_ID),
                ("client_secret", settings.TAKEONE_MAILCHIMP_CLIENT_SECRET),
                ("redirect_uri", return_url),
                ("code", code),
            ]
        ).encode()
        fetcher = self._fetcher({LOGIN}, {"Content-Type": "application/x-www-form-urlencoded"})
        answer = self._answer(lambda: fetcher.post(TOKEN, form))
        found = _json(answer.content)
        token = found.get("access_token") if isinstance(found, dict) else None
        if answer.status in (400, 401, 403):
            raise Refused("Mailchimp refused the code")
        if not 200 <= answer.status < 300 or not isinstance(token, str) or not token:
            raise Unreachable(f"Mailchimp answered {answer.status}")
        fetcher = self._fetcher({LOGIN}, {"Authorization": f"OAuth {token}"})
        answer = self._answer(lambda: fetcher.fetch(METADATA))
        meta = _json(answer.content)
        if answer.status in (401, 403):
            raise Refused("Mailchimp refused the token")
        place = meta.get("dc") if isinstance(meta, dict) else None
        if not 200 <= answer.status < 300 or not isinstance(place, str):
            raise Unreachable(f"Mailchimp answered {answer.status}")
        if not _PLACE.fullmatch(place):
            raise Unreachable("Mailchimp named no data center")
        name = meta.get("accountname")
        return Account(token, place, name[:200] if isinstance(name, str) else "")

    # --- the API --------------------------------------------------------------------------

    def _fetcher(self, hosts: set[str], headers: dict[str, str]) -> Fetcher:
        return Fetcher(
            resolver=self.resolver,
            transport=self.transport,
            only_hosts=frozenset(hosts),
            respect_robots=False,
            max_redirects=0,
            max_bytes=MAX_ANSWER,
            connect_timeout=5.0,
            total_timeout=WITHIN,
            user_agent=USER_AGENT,
            headers={"Accept": "application/json", **headers},
        )

    @staticmethod
    def _answer(call):
        try:
            return call()
        except FetchError as error:
            raise Unreachable(type(error).__name__) from None

    def _call(self, account: Account, method: str, path: str, payload=None):
        """(status, the answer's JSON) of a call to the account's API; Refused for 401 and 403,
        Unreachable for 429, a 5xx or no answer."""
        if not _PLACE.fullmatch(account.place):
            raise Unreachable("no data center")
        host = f"{account.place}.api.mailchimp.com"
        fetcher = self._fetcher(
            {host},
            {"Authorization": f"Bearer {account.token}", "Content-Type": "application/json"},
        )
        url = f"https://{host}/3.0{path}"
        body = json.dumps(payload).encode() if payload is not None else b""
        if method == "GET":
            answer = self._answer(lambda: fetcher.fetch(url))
        elif method == "PUT":
            answer = self._answer(lambda: fetcher.put(url, body))
        elif method == "DELETE":
            answer = self._answer(lambda: fetcher.delete(url))
        else:
            answer = self._answer(lambda: fetcher.post(url, body))
        if answer.status in (401, 403):
            raise Refused(f"Mailchimp refused the token ({answer.status})")
        if answer.status == 429 or answer.status >= 500:
            raise Unreachable(f"Mailchimp answered {answer.status}")
        return answer.status, _json(answer.content)

    def audiences(self, account: Account) -> list[Audience]:
        fields = "lists.id,lists.name,lists.stats.member_count"
        status, found = self._call(account, "GET", f"/lists?count={LISTS}&fields={fields}")
        if status != 200 or not isinstance(found, dict) or not isinstance(found.get("lists"), list):
            raise Unreachable(f"Mailchimp answered {status}")
        lists = []
        for each in found["lists"]:
            if not isinstance(each, dict) or not isinstance(each.get("id"), str):
                continue
            stats = each.get("stats") if isinstance(each.get("stats"), dict) else {}
            members = stats.get("member_count")
            lists.append(
                Audience(
                    each["id"][:100],
                    str(each.get("name") or each["id"])[:200],
                    members if type(members) is int else 0,
                )
            )
        return lists

    def connect_key(self, key: str) -> Account:
        raise Refused("Mailchimp connects by a trip there and back")

    def watch(self, account: Account, audience_id: str, url: str, secret: str = "") -> str:
        payload = {
            "url": url,
            "events": {
                "subscribe": True,
                "unsubscribe": True,
                "profile": True,
                "cleaned": True,
                "upemail": False,
                "campaign": False,
            },
            "sources": {"user": True, "admin": True, "api": False},
        }
        path = f"/lists/{quote(audience_id, safe='')}/webhooks"
        status, found = self._call(account, "POST", path, payload)
        hook = found.get("id") if isinstance(found, dict) else None
        if status != 200 or not isinstance(hook, str) or not hook:
            raise Unreachable(f"Mailchimp answered {status}")
        return hook[:100]

    def unwatch(self, account: Account, audience_id: str, hook_id: str) -> None:
        path = f"/lists/{quote(audience_id, safe='')}/webhooks/{quote(hook_id, safe='')}"
        status, _ = self._call(account, "DELETE", path)
        if status not in (200, 204, 404):
            raise Unreachable(f"Mailchimp answered {status}")

    # --- people and events ----------------------------------------------------------------

    def _operations(self, audience_id: str, people: Sequence[Person]) -> list[dict]:
        operations = []
        base = f"/lists/{quote(audience_id, safe='')}/members"
        for person in people:
            body = _member(person)
            if body is None:
                continue
            path = f"{base}/{subscriber_hash(person.email)}"
            operations.append({"method": "PUT", "path": path, "body": body})
            if person.tags and person.emails != "stopped":
                tags = [{"name": tag, "status": "active"} for tag in person.tags]
                operations.append(
                    {"method": "POST", "path": f"{path}/tags", "body": {"tags": tags}}
                )
        return operations

    def push(self, account: Account, audience_id: str, people: Sequence[Person]) -> Pushed:
        """Every stop on its own PUT, the addresses Mailchimp didn't take given back; the rest
        one by one up to BATCH_FROM, else as one batch."""
        stops = [p for p in people if p.emails == "stopped"]
        rest = [p for p in people if p.emails != "stopped"]
        failed = [
            person.email
            for person in stops
            if not self._send(account, self._operations(audience_id, [person]))
        ]
        sent = len(stops) - len(failed)
        operations = self._operations(audience_id, rest)
        yeses = sum(op["method"] == "PUT" for op in operations)
        if yeses > BATCH_FROM:
            batch = [
                {"method": op["method"], "path": op["path"], "body": json.dumps(op["body"])}
                for op in operations
            ]
            status, found = self._call(account, "POST", "/batches", {"operations": batch})
            batch_id = found.get("id") if isinstance(found, dict) else None
            if status != 200 or not isinstance(batch_id, str) or not batch_id:
                raise Unreachable(f"Mailchimp answered {status}")
            return Pushed(sent + yeses, tuple(failed), batch_id[:100])
        for person in rest:
            if _member(person) is not None and self._send(
                account, self._operations(audience_id, [person])
            ):
                sent += 1
        return Pushed(sent, tuple(failed))

    def _send(self, account: Account, operations: list[dict]) -> bool:
        """One person's calls; whether the member's PUT went (a 400: Mailchimp won't take
        them, logged by its code)."""
        went = True
        for op in operations:
            status, _ = self._call(account, op["method"], op["path"], op["body"])
            if not 200 <= status < 300:
                logger.warning("marketing.member_refused app=mailchimp code=%s", status)
                if op["method"] == "PUT":
                    went = False
        return went

    def batch_errors(self, account: Account, batch_id: str) -> int | None:
        """How many of a batch's operations failed, None while it runs (".../batches/<id>")."""
        status, found = self._call(account, "GET", f"/batches/{quote(batch_id, safe='')}")
        if status == 404:
            return 0  # gone there: nothing more to learn
        if status != 200 or not isinstance(found, dict):
            raise Unreachable(f"Mailchimp answered {status}")
        if found.get("status") != "finished":
            return None
        errored = found.get("errored_operations")
        return errored if type(errored) is int else 0

    def erase(self, account: Account, audience_id: str, email: str) -> None:
        """Delete the member for good (".../actions/delete-permanent"); one not there is fine."""
        path = (
            f"/lists/{quote(audience_id, safe='')}/members/{subscriber_hash(email)}"
            "/actions/delete-permanent"
        )
        status, _ = self._call(account, "POST", path)
        if status not in (200, 204, 404):
            raise (NotTaken if 400 <= status < 500 else Unreachable)(f"Mailchimp answered {status}")

    def disconnect(self, account: Account, audience_id: str, hook_id: str) -> None:
        """Mailchimp's tokens can't be revoked by an app: the webhook is taken away."""
        if audience_id and hook_id:
            self.unwatch(account, audience_id, hook_id)

    def push_event(self, account: Account, audience_id: str, event: Event) -> bool:
        path = f"/lists/{quote(audience_id, safe='')}/members/{subscriber_hash(event.email)}/events"
        payload = {
            "name": event_name(event.name),
            "properties": _properties(event.values),
            "occurred_at": event.at.isoformat(timespec="seconds"),
            "is_syncing": False,
        }
        status, _ = self._call(account, "POST", path, payload)
        if status == 404:
            return False
        if not 200 <= status < 300:
            logger.warning("marketing.event_refused app=mailchimp code=%s", status)
            return False
        return True

    def changes(
        self, account: Account, audience_id: str, since: datetime | None, page: int
    ) -> Changes:
        query = [
            ("count", str(PAGE)),
            ("offset", str(page * PAGE)),
            ("sort_field", "last_changed"),
            ("sort_dir", "ASC"),
        ]
        if since is not None:
            query.append(("since_last_changed", since.isoformat(timespec="seconds")))
        query.append(("fields", f"{MEMBER_FIELDS},total_items"))
        path = f"/lists/{quote(audience_id, safe='')}/members?{urlencode(query)}"
        status, found = self._call(account, "GET", path)
        if (
            status != 200
            or not isinstance(found, dict)
            or not isinstance(found.get("members"), list)
        ):
            raise Unreachable(f"Mailchimp answered {status}")
        said = tuple(s for s in (_said(m) for m in found["members"][:PAGE]) if s is not None)
        total = found.get("total_items")
        more = type(total) is int and (page + 1) * PAGE < total and len(found["members"]) == PAGE
        return Changes(said, more)

    # --- the webhook ----------------------------------------------------------------------

    def read_webhook(
        self, form: Mapping, *, body: bytes = b"", headers: Mapping | None = None, secret=""
    ) -> Heard | None:
        """Mailchimp signs nothing: the secret of the address was the authority (views.py)."""
        kind = form.get("type")
        audience_id = form.get("data[list_id]")
        if not isinstance(kind, str) or not isinstance(audience_id, str) or not audience_id:
            raise ValueError("not a Mailchimp webhook")
        if kind in ("unsubscribe", "cleaned"):
            email = form.get("data[email]")
            if not isinstance(email, str) or not email:
                raise ValueError("a stop without its address")
            return Heard(audience_id, said=Said(email=email, emails="stopped"))
        if kind in ("subscribe", "profile"):
            return Heard(audience_id, look=True)
        return None
