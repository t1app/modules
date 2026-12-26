"""Klaviyo on its API (https://developers.klaviyo.com/en/reference/api_overview), through the safe
fetcher to a.klaviyo.com alone, every call with the `revision` it was written for. The
OAuth app is TAKEONE_KLAVIYO_CLIENT_ID and TAKEONE_KLAVIYO_CLIENT_SECRET.

- **Connecting** is Klaviyo's OAuth 2 with PKCE (www.klaviyo.com/oauth/authorize, then
  a.klaviyo.com/oauth/token, the client's id and secret as Basic). The verifier is the trip's
  own (made with the state, kept with its nonce: state.py), and only its SHA-256 (the
  challenge) goes in the address. The account keeps the **refresh token** (`Account.token`);
  an access token lives an hour, is made from it when needed and held in memory only. A
  refresh that answers another refresh token hands it back to be sealed (`Account.renewed`).
  Disconnecting revokes the refresh token (".../oauth/revoke"), which ends the install.
- **Consent is the account's** in Klaviyo, not a list's: a stop here is an unsubscribe from the
  account's email marketing (".../profile-subscription-bulk-delete-jobs", no list), so no flow
  of the owner's emails them. A yes is a subscribe job onto the list, only for those Klaviyo
  doesn't have as unsubscribed or suppressed: they are looked up first (an address that can't
  be looked up is never subscribed), so a person who stopped there is never subscribed again
  from here. Names, language and tags go by a profile import job (no consent with it). A
  person of whom nothing is known isn't sent. Every list of people goes in jobs of CHUNK, which
  Klaviyo runs by itself; one it refuses as a whole (a bad address) is sent one by one.
- **Back:** UNSUBSCRIBED, or any suppression (a bounce, a spam report, a list's), is a stop;
  SUBSCRIBED is "client", or "confirmed" when Klaviyo recorded its double opt-in (the module
  takes it as "client"); NEVER_SUBSCRIBED says
  nothing. The first pass reads the list's people; later ones every profile of the account
  changed since (Klaviyo can't filter a list's by that): a stop is taken from any, anything
  else only of the list's people.
- **The webhook** is Klaviyo's system webhooks, a paid add-on: `watch` registers one for the
  account's stops (unsubscribed, suppressed) with our secret as its `secret_key`; an account
  without the add-on answers 4xx and is read by the poll alone (POLL_ONLY). A call is signed:
  `Klaviyo-Signature` is the hex HMAC-SHA256 of the body and then `Klaviyo-Timestamp` under that
  key, and `meta.klaviyo_webhook_id` must be `Klaviyo-Webhook-Id`. It names a profile by its
  id only, so it only has the sync read the stops soon (`look`), from the API.
- **A stop** goes in a job of its own, one person each, never with others; **a person deleted
  here** is deleted there for good by a data privacy deletion job.
- **Events** go to ".../events" as a metric named after the happening's kind, so the owner's
  flows on it run; only for a person on the list, and with a `unique_id` so a retry is one.

Tokens go in the Authorization header only, and no error, repr or log here holds one, nor an
address: what Klaviyo answers is read, never logged."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

from django.conf import settings
from takeone_core.contracts.audience import Person, Said
from takeone_core.fetch import Fetcher, FetchError, never_connected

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

AUTHORIZE = "https://www.klaviyo.com/oauth/authorize"
HOST = "a.klaviyo.com"
TOKEN = f"https://{HOST}/oauth/token"
API = f"https://{HOST}/api"
REVISION = "2025-10-15"
SCOPES = (
    "accounts:read lists:read lists:write profiles:read profiles:write "
    "subscriptions:write events:write webhooks:read webhooks:write data-privacy:write"
)
REVOKE = f"https://{HOST}/oauth/revoke"
STOP_TOPICS = (
    "event:klaviyo.unsubscribed_from_email_marketing",
    "event:klaviyo.manually_suppressed_from_email_marketing",
)
USER_AGENT = "take.one-marketing/1.0 (+https://take.one)"
POLL_ONLY = "poll"  # the "webhook" of a connection that is read by the poll alone
MAX_ANSWER = 4 * 1024 * 1024
WITHIN = 20.0  # seconds a call may take, in a job
PAGE = 100  # profiles a page, Klaviyo's most
CHUNK = 100  # people a job or a lookup
LIST_PAGES = 10  # of Klaviyo's 10 lists a page; an account has a few
EARLY = 120.0  # seconds before its end an access token is made again
MAX_METRIC = 128
MAX_PROPERTY = 500
MAX_CURSORS = 1000
_EVENT = re.compile(r"[^A-Za-z0-9_-]+")
_ACCOUNT_ID = re.compile(r"[A-Za-z0-9]{1,40}")
_UNQUOTABLE = re.compile(r'["\\\x00-\x1f\x7f]')

IMPORT = "profile-bulk-import-job"
SUBSCRIBE = "profile-subscription-bulk-create-job"
UNSUBSCRIBE = "profile-subscription-bulk-delete-job"
JOB_PATHS = {
    IMPORT: "/profile-bulk-import-jobs",
    SUBSCRIBE: "/profile-subscription-bulk-create-jobs",
    UNSUBSCRIBE: "/profile-subscription-bulk-delete-jobs",
}


def _client_id() -> str:
    return getattr(settings, "TAKEONE_KLAVIYO_CLIENT_ID", "") or ""


def _client_secret() -> str:
    return getattr(settings, "TAKEONE_KLAVIYO_CLIENT_SECRET", "") or ""


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def challenge(of: str) -> str:
    return _b64(hashlib.sha256(of.encode()).digest())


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


def _quotable(email: str) -> bool:
    """Whether an address can stand in a filter of Klaviyo's ("..." without escapes)."""
    return bool(email) and not _UNQUOTABLE.search(email)


def _emails_filter(emails: Sequence[str]) -> str:
    return f"any(email,{json.dumps(list(emails), separators=(',', ':'), ensure_ascii=False)})"


def _chunks(items: Sequence, size: int = CHUNK):
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _names(person: Person) -> dict[str, str]:
    """first_name and last_name: the first name, and the rest of the name after it."""
    first = person.first_name or (person.name.split()[0] if person.name.split() else "")
    rest = person.name
    if first and rest.startswith(first):
        rest = rest[len(first) :]
    elif person.first_name:
        rest = ""
    found = {"first_name": first.strip(), "last_name": rest.strip()}
    return {key: value for key, value in found.items() if value}


def _consent(email: str, consent: str) -> dict:
    marketing = {"consent": consent}
    return {
        "type": "profile",
        "attributes": {"email": email, "subscriptions": {"email": {"marketing": marketing}}},
    }


def _profile(person: Person) -> dict | None:
    """The import of what `person` is besides their consent, or None for nothing to say."""
    attributes: dict = dict(_names(person))
    properties: dict = {}
    if person.language:
        properties["language"] = person.language
    if person.tags:
        properties["tags"] = list(person.tags)
    if properties:
        attributes["properties"] = properties
    if not attributes:
        return None
    return {"type": "profile", "attributes": {"email": person.email, **attributes}}


def emails_of(attributes: Mapping) -> str:
    """What a profile's email marketing says of the person, as the audience contract says it."""
    marketing = _dict(_dict(_dict(attributes.get("subscriptions")).get("email")).get("marketing"))
    if not marketing:
        return ""
    consent = marketing.get("consent")
    if (
        consent == "UNSUBSCRIBED"
        or marketing.get("suppression")
        or marketing.get("list_suppressions")
    ):
        return "stopped"
    if consent == "SUBSCRIBED":
        return "confirmed" if marketing.get("double_optin") is True else "client"
    return ""


def _said(profile) -> Said | None:
    attributes = _dict(_dict(profile).get("attributes"))
    email = attributes.get("email")
    if not isinstance(email, str) or not email:
        return None
    first = attributes.get("first_name") if isinstance(attributes.get("first_name"), str) else ""
    last = attributes.get("last_name") if isinstance(attributes.get("last_name"), str) else ""
    properties = _dict(attributes.get("properties"))
    language = properties.get("language")
    tags = properties.get("tags") if isinstance(properties.get("tags"), list) else []
    return Said(
        email=email,
        emails=emails_of(attributes),
        name=f"{first.strip()} {last.strip()}".strip(),
        first_name=first.strip(),
        language=language if isinstance(language, str) else "",
        tags=tuple(tag for tag in tags if isinstance(tag, str)),
        at=_when(attributes.get("updated")),
    )


def metric_name(kind: str) -> str:
    """A happening's kind as Klaviyo's metric: `shop.order_paid` is `shop_order_paid`."""
    return _EVENT.sub("_", kind)[:MAX_METRIC] or "happening"


def _properties(values: Mapping[str, str]) -> dict[str, str]:
    found = {}
    for key, value in list(values.items())[:100]:
        name = str(key).strip()[:100]
        if name:
            found[name] = str(value)[:MAX_PROPERTY]
    return found


def _next(found) -> str | None:
    following = _dict(_dict(found).get("links")).get("next")
    return following if isinstance(following, str) and following.startswith(f"{API}/") else None


@dataclass
class Klaviyo:
    name: str = "klaviyo"
    title: str = "Klaviyo"
    connects_by: str = "oauth"
    webhook_body: str = "json"
    # For tests: the safe fetcher's resolver and transport (None: the settings' defaults).
    resolver: object = None
    transport: object = None
    clock: Callable[[], float] = field(default=time.monotonic, repr=False)
    # Access tokens by the refresh token's SHA-256: (token, until), in this process only.
    _access: dict = field(default_factory=dict, repr=False, compare=False)
    # The address of a page of changes: (key, page) -> its URL (Klaviyo pages by cursor).
    _cursors: dict = field(default_factory=dict, repr=False, compare=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def configured(self) -> bool:
        return bool(_client_id() and _client_secret())

    def forget(self) -> None:
        """Drop the access tokens and page addresses held (tests; a disconnect needs none)."""
        with self._lock:
            self._access.clear()
            self._cursors.clear()

    # --- connecting -----------------------------------------------------------------------

    def connect_url(self, state: str, return_url: str, verifier: str) -> str:
        query = urlencode(
            [
                ("response_type", "code"),
                ("client_id", _client_id()),
                ("redirect_uri", return_url),
                ("scope", SCOPES),
                ("state", state),
                ("code_challenge_method", "S256"),
                ("code_challenge", challenge(verifier)),
            ]
        )
        return f"{AUTHORIZE}?{query}"

    def _grant(self, form: list[tuple[str, str]], refused: str):
        """The token address's answer to `form`: (access, refresh, seconds)."""
        basic = base64.b64encode(f"{_client_id()}:{_client_secret()}".encode()).decode()
        fetcher = self._fetcher(
            {
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            }
        )
        answer = self._answer(lambda: fetcher.post(TOKEN, urlencode(form).encode()))
        if answer.status in (400, 401, 403):
            raise Refused(refused)
        found = _dict(_json(answer.content))
        access, refresh = found.get("access_token"), found.get("refresh_token")
        if (
            not 200 <= answer.status < 300
            or not isinstance(access, str)
            or not access
            or not isinstance(refresh, str)
            or not refresh
        ):
            raise Unreachable(f"Klaviyo answered {answer.status}")
        seconds = found.get("expires_in")
        return access, refresh, float(seconds) if type(seconds) is int and seconds > 0 else 3600.0

    def _keep(self, refresh: str, access: str, seconds: float) -> None:
        with self._lock:
            self._access[hashlib.sha256(refresh.encode()).hexdigest()] = (
                access,
                self.clock() + seconds - EARLY,
            )

    def finish_connect(self, code: str, return_url: str, verifier: str) -> Account:
        access, refresh, seconds = self._grant(
            [
                ("grant_type", "authorization_code"),
                ("code", code),
                ("code_verifier", verifier),
                ("redirect_uri", return_url),
            ],
            "Klaviyo refused the code",
        )
        self._keep(refresh, access, seconds)
        account = Account(refresh)
        status, found = self._call(account, "GET", "/accounts")
        data = _dict(found).get("data")
        first = _dict(data[0]) if isinstance(data, list) and data else {}
        if status != 200 or not first:
            raise Unreachable(f"Klaviyo answered {status}")
        place = first.get("id") if isinstance(first.get("id"), str) else ""
        contact = _dict(_dict(first.get("attributes")).get("contact_information"))
        name = contact.get("organization_name")
        return Account(
            refresh,
            place if _ACCOUNT_ID.fullmatch(place) else "",
            name[:200] if isinstance(name, str) else "",
        )

    def _token(self, account: Account) -> str:
        key = hashlib.sha256(account.token.encode()).hexdigest()
        with self._lock:
            held = self._access.get(key)
        if held is not None and held[1] > self.clock():
            return held[0]
        access, refresh, seconds = self._grant(
            [("grant_type", "refresh_token"), ("refresh_token", account.token)],
            "Klaviyo refused the refresh token",
        )
        if refresh != account.token:  # turned: the new one is sealed in the old one's place
            logger.info("marketing.refresh_token_turned app=klaviyo")
            if account.renewed is not None:
                account.renewed(refresh)
            self._keep(refresh, access, seconds)
        self._keep(account.token, access, seconds)
        return access

    def _drop(self, account: Account) -> None:
        with self._lock:
            self._access.pop(hashlib.sha256(account.token.encode()).hexdigest(), None)

    # --- the API --------------------------------------------------------------------------

    def _fetcher(self, headers: dict[str, str]) -> Fetcher:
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
            headers=headers,
        )

    @staticmethod
    def _answer(call):
        try:
            return call()
        except FetchError as error:
            sent = "nothing sent" if never_connected(error) else "maybe sent"
            raise Unreachable(f"{type(error).__name__} ({sent})") from None

    def _call(self, account: Account, method: str, path: str, payload=None, *, again=True):
        """(status, the answer's JSON) of a call to the API (`path` under it, or a page's
        address it gave); Refused for 401 and 403, Unreachable for 429, a 5xx or no answer."""
        url = path if path.startswith(f"{API}/") else f"{API}{path}"
        fetcher = self._fetcher(
            {
                "Authorization": f"Bearer {self._token(account)}",
                "revision": REVISION,
                "Accept": "application/vnd.api+json",
                "Content-Type": "application/vnd.api+json",
            }
        )
        if method == "GET":
            answer = self._answer(lambda: fetcher.fetch(url))
        elif method == "DELETE":
            answer = self._answer(lambda: fetcher.delete(url))
        else:
            body = json.dumps(payload).encode()
            answer = self._answer(lambda: fetcher.post(url, body))
        if answer.status == 401 and again:  # an access token that ended early: once more
            self._drop(account)
            return self._call(account, method, path, payload, again=False)
        if answer.status in (401, 403):
            raise Refused(f"Klaviyo refused the token ({answer.status})")
        if answer.status == 429 or answer.status >= 500:
            raise Unreachable(f"Klaviyo answered {answer.status}")
        return answer.status, _json(answer.content)

    def _page(self, account: Account, url: str) -> tuple[list, str | None]:
        status, found = self._call(account, "GET", url)
        data = _dict(found).get("data")
        if status != 200 or not isinstance(data, list):
            raise Unreachable(f"Klaviyo answered {status}")
        return data, _next(found)

    def audiences(self, account: Account) -> list[Audience]:
        lists: list[Audience] = []
        url: str | None = "/lists?" + urlencode([("fields[list]", "name")])
        for _ in range(LIST_PAGES):
            if url is None:
                break
            data, url = self._page(account, url)
            for each in data:
                each = _dict(each)
                if not isinstance(each.get("id"), str) or not each["id"]:
                    continue
                name = _dict(each.get("attributes")).get("name")
                lists.append(Audience(each["id"][:100], str(name or each["id"])[:200]))
        return lists

    def connect_key(self, key: str) -> Account:
        raise Refused("Klaviyo connects by a trip there and back")

    def hears_stops(self, hook_id: str) -> bool:
        """Whether its webhook brings the stops: not on an account without the add-on."""
        return bool(hook_id) and hook_id != POLL_ONLY

    def watch(self, account: Account, audience_id: str, url: str, secret: str) -> str:
        """A system webhook for the account's stops, signed with `secret`; POLL_ONLY where the
        account has no webhooks (an add-on): the poll reads them then."""
        payload = {
            "data": {
                "type": "webhook",
                "attributes": {"name": "take.one", "endpoint_url": url, "secret_key": secret},
                "relationships": {
                    "webhook-topics": {
                        "data": [{"type": "webhook-topic", "id": t} for t in STOP_TOPICS]
                    }
                },
            }
        }
        try:
            status, found = self._call(account, "POST", "/webhooks", payload)
        except Refused:  # 403: the account has no webhooks (or the scope): the poll alone
            return POLL_ONLY
        hook = _dict(_dict(found).get("data")).get("id")
        if status in (200, 201) and isinstance(hook, str) and hook:
            return hook[:100]
        if 400 <= status < 500:
            return POLL_ONLY
        raise Unreachable(f"Klaviyo answered {status}")

    def unwatch(self, account: Account, audience_id: str, hook_id: str) -> None:
        if not hook_id or hook_id == POLL_ONLY:
            return
        status, _ = self._call(account, "DELETE", f"/webhooks/{quote(hook_id, safe='')}")
        if status not in (200, 204, 404):
            raise Unreachable(f"Klaviyo answered {status}")

    def disconnect(self, account: Account, audience_id: str, hook_id: str) -> None:
        """Take the webhook away and revoke the refresh token, which ends the install there."""
        try:
            self.unwatch(account, audience_id, hook_id)
        except Refused:
            pass  # revoked already: the install is gone with it
        basic = base64.b64encode(f"{_client_id()}:{_client_secret()}".encode()).decode()
        fetcher = self._fetcher(
            {"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"}
        )
        form = urlencode([("token", account.token), ("token_type_hint", "refresh_token")])
        answer = self._answer(lambda: fetcher.post(REVOKE, form.encode()))
        self._drop(account)
        if answer.status >= 500 or answer.status == 429:
            raise Unreachable(f"Klaviyo answered {answer.status}")

    # --- people and events ----------------------------------------------------------------

    def _job(self, account: Account, kind: str, profiles: list[dict], list_id: str) -> int:
        attributes: dict = {"profiles": {"data": profiles}}
        if kind == SUBSCRIBE:
            attributes["custom_source"] = "take.one"
        data: dict = {"type": kind, "attributes": attributes}
        if list_id:
            data["relationships"] = {"list": {"data": {"type": "list", "id": list_id}}}
        status, _ = self._call(account, "POST", JOB_PATHS[kind], {"data": data})
        return status

    def _jobs(self, account: Account, kind: str, profiles: list[tuple[str, dict]], list_id=""):
        """The addresses of `profiles` Klaviyo took in jobs of `kind`."""
        done: set[str] = set()
        for chunk in _chunks(profiles):
            status = self._job(account, kind, [p for _, p in chunk], list_id)
            if 200 <= status < 300:
                done.update(email for email, _ in chunk)
                continue
            if status in (400, 422) and len(chunk) > 1:  # one bad address refuses them all
                for email, profile in chunk:
                    if 200 <= self._job(account, kind, [profile], list_id) < 300:
                        done.add(email)
                    else:
                        logger.warning("marketing.member_refused app=klaviyo job=%s", kind)
                continue
            logger.warning("marketing.job_refused app=klaviyo job=%s code=%s", kind, status)
        return done

    def _there(self, account: Account, emails: Sequence[str]) -> dict[str, str]:
        """What Klaviyo says of the consent of those of `emails` it has, by lower-cased address."""
        found: dict[str, str] = {}
        for chunk in _chunks([e for e in emails if _quotable(e)]):
            query = urlencode(
                [
                    ("filter", _emails_filter(chunk)),
                    ("additional-fields[profile]", "subscriptions"),
                    ("page[size]", str(CHUNK)),
                ]
            )
            data, _ = self._page(account, f"/profiles?{query}")
            for profile in data:
                attributes = _dict(_dict(profile).get("attributes"))
                if isinstance(attributes.get("email"), str):
                    found[attributes["email"].lower()] = emails_of(attributes)
        return found

    def _on_list(self, account: Account, audience_id: str, emails: Sequence[str]) -> set[str]:
        found: set[str] = set()
        path = f"/lists/{quote(audience_id, safe='')}/profiles"
        for chunk in _chunks([e for e in emails if _quotable(e)]):
            query = urlencode(
                [
                    ("filter", _emails_filter(chunk)),
                    ("fields[profile]", "email"),
                    ("page[size]", str(CHUNK)),
                ]
            )
            data, _ = self._page(account, f"{path}?{query}")
            for profile in data:
                email = _dict(_dict(profile).get("attributes")).get("email")
                if isinstance(email, str):
                    found.add(email.lower())
        return found

    def push(self, account: Account, audience_id: str, people: Sequence[Person]) -> Pushed:
        stops = [p for p in people if p.emails == "stopped"]
        yes = [p for p in people if p.emails in ("client", "confirmed")]
        sent: set[str] = set()
        failed = []
        for person in stops:  # each on a job of its own, the account's (no list)
            job = [(person.email, _consent(person.email, "UNSUBSCRIBED"))]
            if self._jobs(account, UNSUBSCRIBE, job):
                sent.add(person.email)
            else:
                failed.append(person.email)
        if yes:
            profiles = [(p.email, made) for p in yes if (made := _profile(p)) is not None]
            if profiles:
                sent |= self._jobs(account, IMPORT, profiles)
            there = self._there(account, [p.email for p in yes])
            subscribe = [
                (p.email, _consent(p.email, "SUBSCRIBED"))
                for p in yes
                if _quotable(p.email) and there.get(p.email.lower(), "") != "stopped"
            ]
            if subscribe:
                sent |= self._jobs(account, SUBSCRIBE, subscribe, audience_id)
        return Pushed(len(sent), tuple(failed))

    def erase(self, account: Account, audience_id: str, email: str) -> None:
        """A data privacy deletion job for the profile of `email` (202); Klaviyo runs it."""
        payload = {
            "data": {
                "type": "data-privacy-deletion-job",
                "attributes": {
                    "profile": {"data": {"type": "profile", "attributes": {"email": email}}}
                },
            }
        }
        status, _ = self._call(account, "POST", "/data-privacy-deletion-jobs", payload)
        if status not in (200, 202, 204, 404):
            raise (NotTaken if 400 <= status < 500 else Unreachable)(f"Klaviyo answered {status}")

    def push_event(self, account: Account, audience_id: str, event: Event) -> bool:
        if not _quotable(event.email):
            return False
        query = urlencode(
            [
                ("filter", f'equals(email,"{event.email}")'),
                ("fields[profile]", "email"),
                ("page[size]", "1"),
            ]
        )
        status, found = self._call(
            account, "GET", f"/lists/{quote(audience_id, safe='')}/profiles?{query}"
        )
        if status == 404:  # the list is gone
            return False
        data = _dict(found).get("data")
        if status != 200 or not isinstance(data, list):
            raise Unreachable(f"Klaviyo answered {status}")
        if not data:
            return False
        at = event.at.isoformat(timespec="seconds")
        unique = hashlib.sha256(f"{event.email.lower()}|{event.name}|{at}".encode()).hexdigest()
        payload = {
            "data": {
                "type": "event",
                "attributes": {
                    "properties": _properties(event.values),
                    "time": at,
                    "unique_id": unique[:64],
                    "metric": {
                        "data": {"type": "metric", "attributes": {"name": metric_name(event.name)}}
                    },
                    "profile": {"data": {"type": "profile", "attributes": {"email": event.email}}},
                },
            }
        }
        status, _ = self._call(account, "POST", "/events", payload)
        if not 200 <= status < 300:
            logger.warning("marketing.event_refused app=klaviyo code=%s", status)
            return False
        return True

    # --- changes, by the poll -------------------------------------------------------------

    @staticmethod
    def _first(audience_id: str, since: datetime | None) -> str:
        if since is None:  # everyone of the list
            query = [("additional-fields[profile]", "subscriptions"), ("page[size]", str(PAGE))]
            return f"/lists/{quote(audience_id, safe='')}/profiles?{urlencode(query)}"
        moment = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        query = [
            ("filter", f"greater-than(updated,{moment})"),
            ("sort", "updated"),
            ("additional-fields[profile]", "subscriptions"),
            ("page[size]", str(PAGE)),
        ]
        return f"/profiles?{urlencode(query)}"

    def _page_url(self, account: Account, key: tuple, first: str, page: int) -> str | None:
        """The address of page `page` (Klaviyo's cursors, kept; walked to from the nearest one
        kept when this process has none); None past the last."""
        with self._lock:
            if page == 0:
                for gone in [k for k in self._cursors if k[0] == key]:
                    del self._cursors[gone]
                return first
            if (key, page) in self._cursors:
                return self._cursors[(key, page)]
            start = max((n for (k, n) in self._cursors if k == key and n < page), default=0)
            url = first if start == 0 else self._cursors[(key, start)]
        for number in range(start, page):
            if url is None:
                return None
            _, url = self._page(account, url)
            self._remember(key, number + 1, url)
        return url

    def _remember(self, key: tuple, page: int, url: str | None) -> None:
        with self._lock:
            if len(self._cursors) >= MAX_CURSORS:
                self._cursors.clear()
            self._cursors[(key, page)] = url

    def changes(
        self, account: Account, audience_id: str, since: datetime | None, page: int
    ) -> Changes:
        first = self._first(audience_id, since)
        key = (hashlib.sha256(account.token.encode()).hexdigest()[:16], first)
        url = self._page_url(account, key, first, page)
        if url is None:
            return Changes(())
        data, following = self._page(account, url)
        self._remember(key, page + 1, following)
        said = [s for s in (_said(p) for p in data[:PAGE]) if s is not None]
        if since is not None:  # the account's profiles: of the list's people all, else stops
            on_list = self._on_list(
                account, audience_id, [s.email for s in said if s.emails != "stopped"]
            )
            said = [
                s if s.email.lower() in on_list else Said(email=s.email, emails="stopped")
                for s in said
                if s.emails == "stopped" or s.email.lower() in on_list
            ]
        return Changes(tuple(said), following is not None)

    # --- the webhook ----------------------------------------------------------------------

    def read_webhook(
        self, data: Mapping, *, body: bytes, headers: Mapping[str, str], secret: str
    ) -> Heard | None:
        """A system webhook's call, signed with our secret; a stop's topic has the sync read
        the stops (the call names a profile by id only)."""
        signature = headers.get("Klaviyo-Signature") or ""
        stamp = headers.get("Klaviyo-Timestamp") or ""
        if not signature or not stamp or not secret:
            raise ValueError("an unsigned call")
        made = hmac.new(secret.encode(), body, hashlib.sha256)
        made.update(stamp.encode())
        if not hmac.compare_digest(made.hexdigest(), signature):
            raise ValueError("a bad signature")
        meta = _dict(data.get("meta"))
        if meta.get("klaviyo_webhook_id") != headers.get("Klaviyo-Webhook-Id"):
            raise ValueError("another webhook's call")
        items = data.get("data") if isinstance(data.get("data"), list) else []
        if any(_dict(item).get("topic") in STOP_TOPICS for item in items):
            return Heard("", look=True)
        return None
