"""The website's marketing app (docs/plans/2026-12-26-marketing-apps.md): connecting it by the
app's trip there and back, choosing its list, disconnecting it; what Settings, Marketing and the
AI's `marketing_status` say of it (`overview`); who sends the follow-ups (`FollowUps`, the
contracts.audience implementation); and what the module hears: each happening the book keeps,
each change of the book, and an app's webhook (`heard`).

Each call checks its capability itself. Connecting, choosing, syncing and disconnecting are a
person's (`require_person`): an API key never may, and no tool of the AI calls them. The token
is sealed (takeone_core.secrets) when it is kept, and is in no answer, log, refusal or export.
Every call to the app is the sync's (sync.py), in a job, but the two of the return, which end
the trip there and back (views.py)."""

from __future__ import annotations

import hashlib
import logging
import secrets as random
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from takeone_core import secrets
from takeone_core.capabilities import Actor, CapabilityDenied, require
from takeone_core.contracts import audience
from takeone_core.contracts.happenings import Happening
from takeone_core.contracts.modules import require_enabled, visit_me
from takeone_core.contracts.platform import site_address
from takeone_core.refusals import Refused as CoreRefused
from takeone_core.tenancy.context import current_tenant

from .capabilities import MANAGE, VIEW
from .interface import Account, Heard
from .interface import Refused as AppRefused
from .models import Batch, Connection, Erase, Farewell, Pending, StopRetry
from .providers import provider, providers
from .routing.models import HookRoute
from .state import make_state

logger = logging.getLogger("takeone.marketing")

MODULE = "marketing"
SYNC = "marketing.sync"
FAREWELL = "marketing.farewell"
LAG = timedelta(minutes=2)  # a change of the book is pushed once it is this old (sync.py)
RETURN_PATH = "/app/marketing/{name}/return"
# The secret rides as `key`, which the access log writes as "-" (hub/access_log.py).
HOOK_PATH = "/hooks/marketing/{name}/?key={secret}"
MAX_VALUES = 20

NOT_OFFERED = "This marketing app isn't offered here."
NOT_SET_UP = "{title} can't be connected on this server yet: it has no OAuth app for it."
NOT_CONNECTED = "No marketing app is connected."
NO_SUCH_LIST = "There's no such list in your account. Read your lists again."
NO_SECRETS = "This server can't keep keys yet (it has no TAKEONE_SECRETS_KEY)."
KEY_REFUSED = "{title} refused this key. Copy a new one from your account and try again."
UNREACHABLE = "{title} couldn't be asked just now. Try again in a minute."
BAD_KEY = "Paste the whole API key from your account."
NOT_BY_KEY = "{title} connects with your API key: paste it under Connect."
TURN_OFF_FIRST = "{title} is connected: disconnect it in Settings, Marketing first."
MAX_KEY = 300


class Refused(CoreRefused):
    STATUS = {"not_set_up": 503, "no_secrets": 503, "key_refused": 400, "unreachable": 503}


def require_person(actor: Actor) -> None:
    """MANAGE, held by a person: never an API key."""
    require(actor, MANAGE)
    if actor.user_id is None:
        raise CapabilityDenied(MANAGE)


def by_key(app) -> bool:
    return getattr(app, "connects_by", "oauth") == "key"


def connectable(app) -> bool:
    """Whether `app` can be connected here: by the owner's key anywhere; by a trip there and
    back where the server has its OAuth app, on the hosted platform, whose host the OAuth app
    sends the owner back to (a self-host has no such return yet: docs/status.md)."""
    if by_key(app):
        return True
    return settings.TAKEONE_TENANCY == "multi" and app.configured()


def offered(name: str):
    found = provider(name)
    if found is None:
        raise Refused("not_found", NOT_OFFERED)
    return found


def _schema() -> str:
    tenant = current_tenant()
    if tenant is None:
        raise RuntimeError("marketing works inside a website")
    return tenant.schema_name


def _platform(path: str) -> str:
    scheme = "http" if settings.DEBUG else "https"
    return f"{scheme}://{settings.TAKEONE_PLATFORM_HOSTS[0]}{path}"


def return_url(name: str) -> str:
    """Where the app sends the owner back: the platform's host (its OAuth app names it)."""
    return _platform(RETURN_PATH.format(name=name))


def hook_url(name: str, secret: str) -> str:
    """The webhook's address, with its secret: the platform's host, or a self-host's own."""
    path = HOOK_PATH.format(name=name, secret=secret)
    if settings.TAKEONE_TENANCY == "single":
        host = site_address(current_tenant())
        return f"https://{host}{path}" if host else ""
    return _platform(path)


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_route(name: str) -> str:
    """A new webhook secret of the current website for `name`, its route kept by digest (the
    website's earlier ones go); the secret itself is only in the address given to the app."""
    secret = random.token_urlsafe(32)
    schema = _schema()
    with transaction.atomic():
        HookRoute.objects.filter(schema_name=schema).delete()
        HookRoute.objects.create(provider=name, digest=digest(secret), schema_name=schema)
    return secret


def _forget_waiting() -> None:
    """What waited to be told to the app goes with the connection: the book has it all. Not
    the deletes (Erase): those addresses are gone here, so they are deleted there when that
    app is connected again."""
    for model in (Pending, StopRetry, Batch):
        model.objects.all().delete()


def _forget_routes() -> None:
    HookRoute.objects.filter(schema_name=_schema()).delete()


def account_of(connection: Connection | Farewell) -> Account:
    """The connection's account, its token opened; secrets.CannotOpen when it can't be. A token
    the app turns for another is sealed again in its place (`Account.renewed`)."""
    name = getattr(connection, "account", "")
    model, pk = type(connection), connection.pk

    def renewed(token: str) -> None:
        model.objects.filter(pk=pk).update(sealed_token=secrets.seal(token))

    return Account(
        secrets.open_sealed(connection.sealed_token), connection.place, name, renewed=renewed
    )


# --- connecting -------------------------------------------------------------------------------


def connect_url(actor: Actor, name: str) -> str:
    """Where the person goes to connect the website's account at `name`."""
    require_person(actor)
    require_enabled(MODULE)
    app = offered(name)
    if by_key(app):
        raise Refused("invalid", NOT_BY_KEY.format(title=app.title))
    if not connectable(app):
        raise Refused("not_set_up", NOT_SET_UP.format(title=app.title))
    state, verifier = make_state(_schema(), actor.user_id, name)
    return app.connect_url(state, return_url(name), verifier)


def connect_with_key(actor: Actor, name: str, key: object) -> dict:
    """Connect the account of the owner's `key` at an app that connects by one: it is asked
    once with it (in the request, as Settings, Mail's Connect), and a key it refuses isn't
    kept."""
    require_person(actor)
    require_enabled(MODULE)
    app = offered(name)
    if not by_key(app):
        raise Refused("not_found", NOT_OFFERED)
    key = key.strip() if isinstance(key, str) else ""
    if not 8 <= len(key) <= MAX_KEY or any(c.isspace() or not c.isprintable() for c in key):
        raise Refused("invalid", BAD_KEY, {"key": BAD_KEY})
    try:
        account = app.connect_key(key)
    except AppRefused:
        raise Refused("key_refused", KEY_REFUSED.format(title=app.title)) from None
    except Exception as error:  # its text may carry the key: only its kind is logged
        logger.warning("marketing.key_failed app=%s error=%s", name, type(error).__name__)
        raise Refused("unreachable", UNREACHABLE.format(title=app.title)) from None
    connect_account(name, account)
    return overview(actor)


def refuse_off() -> str | None:
    """Why the module can't be switched off now: a connected app would stop hearing the book's
    stops, and its choice of who sends the follow-ups would be lost."""
    connection = Connection.objects.first()
    if connection is None:
        return None
    app = provider(connection.provider)
    return TURN_OFF_FIRST.format(title=app.title if app is not None else connection.provider)


def _farewell(connection: Connection, *, whole: bool, token: bool = False) -> bool:
    """Keep what takes the connection's webhook away there, in the farewell sweep: and, when
    the `whole` connection goes (disconnected or replaced), gives its access back too (the
    app's `disconnect`: Klaviyo revokes the old install). For another list of the same
    connection no token is copied: the sweep unwatches with the connection's own account."""
    if not whole and not (connection.hook_id and connection.audience_id):
        return False
    Farewell.objects.create(
        whole=whole,
        provider=connection.provider,
        sealed_token=connection.sealed_token if whole or token else "",
        place=connection.place,
        audience_id=connection.audience_id,
        hook_id=connection.hook_id,
    )
    return True


def connect_account(name: str, account: Account) -> None:
    """The account the trip there and back brought, on the current website: it replaces one
    connected before. Its lists are read by the sync, at once."""
    require_enabled(MODULE)
    try:
        sealed = secrets.seal(account.token)
    except secrets.SecretsUnavailable:
        raise Refused("no_secrets", NO_SECRETS) from None
    with transaction.atomic():
        old = Connection.objects.select_for_update().first()
        # The same account connected again (Klaviyo's `place` is its account id; Mailchimp's
        # its data center, and it revokes nothing): only its webhook goes, as giving its
        # access back would end the new install too.
        same = old is not None and old.provider == name and old.place == account.place != ""
        left = old is not None and _farewell(old, whole=not same, token=same)
        if old is not None and old.app_sends:
            transaction.on_commit(_follow_ups_changed)
        Connection.objects.all().delete()
        _forget_waiting()  # old happenings aren't told to a new account
        _forget_routes()
        Connection.objects.create(
            provider=name, sealed_token=sealed, place=account.place, account=account.name
        )
        visit_me(SYNC, timezone.now())
        if left:
            visit_me(FAREWELL, timezone.now())


def _connection() -> Connection:
    found = Connection.objects.select_for_update().first()
    if found is None:
        raise Refused("not_found", NOT_CONNECTED)
    return found


def choose_list(actor: Actor, audience_id: str) -> dict:
    """Keep the book in step with the list `audience_id` from now on: the whole book is pushed
    to it, and its people read, by the sync."""
    require_person(actor)
    with transaction.atomic():
        connection = _connection()
        chosen = next(
            (a for a in connection.audiences if isinstance(a, dict) and a.get("id") == audience_id),
            None,
        )
        if chosen is None:
            raise Refused("not_found", NO_SUCH_LIST)
        if connection.audience_id != audience_id:
            left = _farewell(connection, whole=False)
            _forget_routes()
            connection.audience_id = audience_id
            connection.audience_name = str(chosen.get("name", ""))[:200]
            connection.hook_id = ""
            connection.cursor_at, connection.cursor_id = None, 0
            connection.polled_at, connection.poll_page, connection.poll_started = None, 0, None
            connection.counts = {}
            connection.save()
            if left:
                visit_me(FAREWELL, timezone.now())
        visit_me(SYNC, timezone.now())
    return overview(actor)


def read_lists(actor: Actor) -> dict:
    """Read the account's lists again, in the sync."""
    require_person(actor)
    with transaction.atomic():
        connection = _connection()
        connection.audiences_at = None
        connection.save(update_fields=["audiences_at"])
        visit_me(SYNC, timezone.now())
    return overview(actor)


def sync_now(actor: Actor) -> dict:
    require_person(actor)
    with transaction.atomic():
        _connection()
        visit_me(SYNC, timezone.now())
    return overview(actor)


def disconnect(actor: Actor) -> None:
    """Forget the connection and its token: nothing more is told to the app or taken from it,
    and the clients' rules send the follow-ups again. Its webhook is taken away there by the
    farewell sweep."""
    require_person(actor)
    with transaction.atomic():
        connection = Connection.objects.select_for_update().first()
        if connection is None:
            return
        left = _farewell(connection, whole=True)
        if connection.app_sends:
            transaction.on_commit(_follow_ups_changed)
        Connection.objects.all().delete()
        _forget_waiting()
        _forget_routes()
        if left:
            visit_me(FAREWELL, timezone.now())


def _follow_ups_changed() -> None:
    audience.follow_ups_changed.send_robust(sender=Connection)


def delete_all() -> None:
    """Delete the module's data, inside the caller's transaction: the connection and what waits
    to be told; the webhook there is still taken away (Farewell stays for that)."""
    connection = Connection.objects.first()
    if connection is not None and _farewell(connection, whole=True):
        visit_me(FAREWELL, timezone.now())
    Connection.objects.all().delete()
    _forget_waiting()
    _forget_routes()


# --- what Settings and the AI see -------------------------------------------------------------

STATES = (
    ("not_set_up", "Not offered on this server yet"),
    ("not_connected", "Not connected"),
    ("reading", "Connected: reading your lists"),
    ("choose_list", "Connected: choose the list to keep in step"),
    ("syncing", "Keeping in step: the first sync is running"),
    ("ready", "Kept in step"),
    ("refused", "The app refused the connection: connect again"),
)
CONNECTED = ("reading", "choose_list", "syncing", "ready", "refused")


def state_of(connection: Connection | None, name: str) -> str:
    app = provider(name)
    if connection is None or connection.provider != name:
        return "not_connected" if app is not None and connectable(app) else "not_set_up"
    if connection.refused_at is not None:
        return "refused"
    if connection.audiences_at is None:
        return "reading"
    if not connection.audience_id:
        return "choose_list"
    return "ready" if connection.synced_at is not None else "syncing"


def _counts(connection: Connection) -> str:
    counts = connection.counts if isinstance(connection.counts, dict) else {}
    lines = [
        f"{counts.get('pushed', 0)} sent there, {counts.get('events', 0)} happenings told",
        f"{counts.get('taken', 0)} changes taken from there, {counts.get('stopped', 0)} of them "
        "stops",
    ]
    return "\n".join(lines)


def _when(moment) -> str:
    return moment.isoformat(timespec="minutes") if moment else ""


def overview(actor: Actor) -> dict:
    """A card for each app this server knows, and the lists of the connected account. Never the
    token."""
    require(actor, VIEW)
    connection = Connection.objects.first()
    cards = []
    for name, app in providers().items():
        mine = connection is not None and connection.provider == name
        state = state_of(connection, name)
        cards.append(
            {
                "key": name,
                "title": app.title,
                "state": state,
                "account": connection.account if mine else "",
                "audience": connection.audience_name if mine else "",
                "sends": (
                    f"{app.title}'s automations" if connection.app_sends else "Your rules here"
                )
                if mine and connection.audience_id
                else "",
                "synced_at": _when(connection.synced_at) if mine else "",
                "counts": _counts(connection) if mine and connection.audience_id else "",
                "failed": connection.failed if mine else "",
            }
        )
    lists = []
    if connection is not None and connection.refused_at is None:
        for each in connection.audiences if isinstance(connection.audiences, list) else []:
            if isinstance(each, dict) and isinstance(each.get("id"), str):
                lists.append(
                    {
                        "id": each["id"],
                        "name": str(each.get("name", "")),
                        "members": str(each.get("members", 0)),
                        "chosen": "yes" if each["id"] == connection.audience_id else "no",
                    }
                )
    return {"apps": cards, "audiences": lists}


# --- who sends the follow-ups (contracts.audience) --------------------------------------------


class FollowUps:
    """The `FollowUpsImpl`: an app may send the follow-ups once it is connected with a list.
    It holds while the connection does (the module can't be switched off while connected:
    `refuse_off`)."""

    def _connected(self) -> Connection | None:
        return Connection.objects.exclude(audience_id="").first()

    def app(self) -> str:
        connection = self._connected()
        if connection is None:
            return ""
        app = provider(connection.provider)
        return app.title if app is not None else connection.provider

    def app_sends(self) -> bool:
        connection = self._connected()
        return connection is not None and connection.app_sends

    def choose(self, app_sends: bool) -> None:
        Connection.objects.exclude(audience_id="").update(app_sends=app_sends)


# --- what the module hears --------------------------------------------------------------------


def _listening() -> Connection | None:
    """Asked once a transaction: the book tells its changes once each (models.told_once)."""
    return Connection.objects.exclude(audience_id="").filter(refused_at=None).first()


def _plain(values) -> dict:
    kept = {}
    for key, value in list(values.items())[:MAX_VALUES] if hasattr(values, "items") else []:
        if isinstance(key, str) and (value is None or isinstance(value, str | int | float | bool)):
            kept[key[:40]] = "" if value is None else str(value)[:500]
    return kept


def happening_recorded(sender, happening: Happening, **kwargs) -> None:
    """contracts.happenings.recorded: a happening the book kept, to tell the app as its event,
    once (by its kind and key), when its person's change has been pushed (LAG)."""
    if _listening() is None:
        return
    try:
        with transaction.atomic():
            Pending.objects.create(
                kind=happening.kind[:80],
                key=happening.key[:200],
                email=happening.email,
                at=happening.at,
                values=_plain(happening.values),
            )
    except IntegrityError:  # told before
        return
    visit_me(SYNC, timezone.now() + LAG)


def book_changed(sender, **kwargs) -> None:
    """contracts.audience.book_changed: a person of the book changed; pushed once LAG old."""
    if _listening() is not None:
        visit_me(SYNC, timezone.now() + LAG)


def people_deleted(sender, emails: tuple[str, ...] = (), **kwargs) -> None:
    """contracts.audience.people_deleted: the owner deleted them here; they are deleted in the
    app too, by the sync (in the app connected now, or else in the next one connected), and
    nothing of theirs waits to be told."""
    if not emails:
        return
    connection = Connection.objects.first()
    with transaction.atomic():
        Pending.objects.filter(email__in=list(emails)).delete()
        for email in emails:
            Erase.objects.update_or_create(
                email=email[:254],
                defaults={"provider": connection.provider if connection is not None else ""},
            )
        if connection is not None:
            visit_me(SYNC, timezone.now())


def plainly(said):
    """What an app says, with "confirmed" taken as "client": no app's record of a double
    opt-in is relied on (docs/decisions/modules.md)."""
    import dataclasses

    return dataclasses.replace(said, emails="client") if said.emails == "confirmed" else said


def heard(name: str, said: Heard) -> None:
    """What the app's webhook said, on the website it is for. A stop applies at once, whatever
    list it names (an app's stop may be of the whole account: never dropped); anything else is
    read from the app's API by the sync, when it is of the list kept in step (or names none)."""
    connection = Connection.objects.filter(provider=name).first()
    if connection is None:
        return
    if said.said is not None and said.said.emails == "stopped":
        if audience.apply(said.said, name) == "changed":
            _count(connection.pk, taken=1, stopped=1)
    lists = {said.audience_id, *said.audiences} - {""}
    if said.look and connection.audience_id and (not lists or connection.audience_id in lists):
        visit_me(SYNC, timezone.now())


def _count(connection_id: int, **more: int) -> None:
    with transaction.atomic():
        connection = Connection.objects.select_for_update().filter(pk=connection_id).first()
        if connection is None:
            return
        counts = dict(connection.counts) if isinstance(connection.counts, dict) else {}
        for key, n in more.items():
            counts[key] = int(counts.get(key, 0)) + n
        connection.counts = counts
        connection.save(update_fields=["counts"])
