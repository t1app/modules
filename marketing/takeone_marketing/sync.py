"""The work with the app, in jobs (the sweeps `marketing.sync`, hourly as the net, and
`marketing.farewell`), visited sooner whenever there is something to do (service.py asks).

One run of `sync`, on a website with the module on and an app connected:

1. **The lists**, read when they aren't yet (just connected, or Read my lists again).
2. **The webhook** on the chosen list, registered when there is none: a new secret, its route
   kept by digest, and the address given to the app (the app checks it first: views.py).
3. **The book, pushed:** the people changed since the cursor (contracts.audience.changed), once
   their change is LAG old, PUSH a run; the app takes them by address, so pushing one twice is
   harmless. No stop may be lost on the way: every stop goes on its own call, and one the app
   didn't take is sent again (StopRetry); hourly, the hour behind the cursor is pushed again
   (a transaction that was open when the cursor passed); daily, every stopped person; a batch
   the app ran with failures is sent again one by one (Batch). **A person deleted here** is
   deleted there (Erase).
4. **The happenings, told** as the app's events, once each (Pending), once LAG old (their
   person pushed first); one whose person isn't on the list is dropped, so nobody the app
   doesn't have reaches its automations.
5. **The app's changes, taken** (the net under its webhook): a pass from where the last one
   began, POLL_PAGES pages a run, each person through the book's own rules (audience.apply).

A run holds the connection for LEASE (`busy_until`), so a second one at once does nothing. A
refusal of the token stops the sync until the owner connects again, and Settings says so; an
app that can't be asked is tried again after AGAIN. Nothing here logs an address or a token."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from takeone_core import secrets
from takeone_core.contracts import audience
from takeone_core.contracts.modules import is_enabled

from .interface import ONE_BY_ONE, Event, NotTaken, Pushed, Refused, Unreachable
from .models import Batch, Connection, Erase, Farewell, Pending, StopRetry
from .providers import provider
from .service import LAG, MODULE, account_of, hook_url, new_route, plainly

logger = logging.getLogger("takeone.marketing")

LEASE = timedelta(minutes=5)
AGAIN = timedelta(minutes=15)
SOON = timedelta(minutes=1)  # more of a big book: the next run
PUSH = 500  # people a run
EVENTS = 100  # happenings a run
POLL_PAGES = 4  # pages of the app's changes a run
OVERLAP = timedelta(minutes=1)  # a pass reads from a little before the last one began
MAX_TRIES = 5  # of a happening, or of a farewell, before it is given up
STOP_TRIES = 10  # of a stop the app didn't take; the daily pass of every stop is the net
RECHECK = timedelta(hours=1)  # the hour behind the cursor, pushed again this often
STOPS_EVERY = timedelta(days=1)  # every stopped person, pushed again this often
BATCH_DAYS = timedelta(days=1)  # a batch still running after this is let go, logged
ERASES = 100  # people deleted there a run
ERASE_FOR = timedelta(days=7)  # a delete the app can't take now is tried again this long
LISTEN = timedelta(minutes=5)  # where no webhook brings the stops, they are read this often
REFUSED = "The app refused the connection (its access was taken back): connect again."
UNREACHABLE = "The app couldn't be asked just now; it is tried again within the hour."
CANNOT_OPEN = "The connection's key can't be opened on this server: connect again."
NO_ADDRESS = "The website has no address the app can call: its stops are read every hour."


def _claim(now: datetime) -> Connection | None:
    with transaction.atomic():
        found = (
            Connection.objects.select_for_update(skip_locked=True)
            .filter(refused_at=None)
            .filter(Q(busy_until=None) | Q(busy_until__lt=now))
            .first()
        )
        if found is None:
            return None
        found.busy_until = now + LEASE
        found.save(update_fields=["busy_until"])
    return found


def _end(connection: Connection, fields: dict) -> None:
    """The run's end: what it did is kept, unless the owner chose another list meanwhile (its
    sync starts afresh); the connection is free again."""
    kept = Connection.objects.filter(pk=connection.pk, audience_id=connection.audience_id)
    if not kept.update(busy_until=None, **fields):
        Connection.objects.filter(pk=connection.pk).update(busy_until=None)


def _progress(connection: Connection, counts: dict) -> dict:
    """How far the run got: kept whether it ended well or not."""
    return {
        "counts": counts,
        "cursor_at": connection.cursor_at,
        "cursor_id": connection.cursor_id,
        "polled_at": connection.polled_at,
        "poll_page": connection.poll_page,
        "poll_started": connection.poll_started,
        "rechecked_at": connection.rechecked_at,
        "stops_at": connection.stops_at,
        "stops_after_id": connection.stops_after_id,
    }


def run_sync(now: datetime | None = None) -> datetime | None:
    """One run on the current website; when the next is needed, or None (the hourly net)."""
    now = now or timezone.now()
    if not is_enabled(MODULE):
        return None
    connection = _claim(now)
    if connection is None:
        return None
    app = provider(connection.provider)
    if app is None:
        _end(connection, {})
        return None
    try:
        account = account_of(connection)
    except (secrets.CannotOpen, secrets.SecretsUnavailable):
        _end(connection, {"failed": CANNOT_OPEN, "failed_at": now, "refused_at": now})
        return None
    counts = dict(connection.counts) if isinstance(connection.counts, dict) else {}
    try:
        later = _work(app, account, connection, counts, now)
    except Refused:
        logger.warning("marketing.refused app=%s", app.name)
        failed = {"failed": REFUSED, "failed_at": now, "refused_at": now}
        _end(connection, {**_progress(connection, counts), **failed})
        return None
    except Unreachable as error:
        logger.warning("marketing.unreachable app=%s error=%s", app.name, type(error).__name__)
        failed = {"failed": UNREACHABLE, "failed_at": now}
        _end(connection, {**_progress(connection, counts), **failed})
        return now + AGAIN
    except Exception:
        _end(connection, _progress(connection, counts))
        raise
    return later


def _work(app, account, connection: Connection, counts: dict, now: datetime) -> datetime | None:
    if connection.audiences_at is None:
        lists = app.audiences(account)
        connection.audiences = [{"id": a.id, "name": a.name, "members": a.members} for a in lists]
        connection.audiences_at = now
        Connection.objects.filter(pk=connection.pk).update(
            audiences=connection.audiences, audiences_at=now
        )
    if not connection.audience_id:
        _end(connection, {})
        return None
    failed = ""
    if not connection.hook_id:
        secret = new_route(app.name)
        url = hook_url(app.name, secret)
        if url:
            connection.hook_id = app.watch(account, connection.audience_id, url, secret)
            Connection.objects.filter(pk=connection.pk).update(hook_id=connection.hook_id)
        else:
            failed = NO_ADDRESS
    later = []
    later.append(_erase(app, account, connection, now))
    later.append(_batches(app, account, connection, counts, now))  # those of earlier runs
    later.append(_push(app, account, connection, counts, now))
    later.append(_nets(app, account, connection, counts, now))
    later.append(_events(app, account, connection, counts, now))
    later.append(_poll(app, account, connection, counts, now))
    _end(
        connection,
        {
            **_progress(connection, counts),
            "synced_at": now,
            "failed": failed,
            "failed_at": now if failed else None,
        },
    )
    hears = getattr(app, "hears_stops", lambda hook: bool(hook))
    if failed or not hears(connection.hook_id):  # no webhook brings the stops: read them soon
        later.append(now + LISTEN)
    found = [when for when in later if when is not None]
    return min(found) if found else None


def _send(app, account, connection: Connection, counts: dict, people) -> None:
    """Push `people`; the stops the app didn't take are kept to be sent again, a batch to be
    asked about."""
    pushed = app.push(account, connection.audience_id, people)
    if not isinstance(pushed, Pushed):
        pushed = Pushed(int(pushed or 0))
    counts["pushed"] = int(counts.get("pushed", 0)) + pushed.sent
    for email in pushed.failed_stops:
        retry, made = StopRetry.objects.get_or_create(email=email[:254])
        if not made:
            StopRetry.objects.filter(pk=retry.pk).update(tries=retry.tries + 1)
    if pushed.failed_stops:
        logger.warning("marketing.stops_refused app=%s n=%s", app.name, len(pushed.failed_stops))
    if pushed.batch:
        Batch.objects.create(batch_id=pushed.batch, people=[p.id for p in people])


def _push(app, account, connection: Connection, counts: dict, now: datetime):
    after = (connection.cursor_at, connection.cursor_id) if connection.cursor_at else None
    people = audience.changed(after, PUSH)
    ripe = [person for person in people if person.changed_at <= now - LAG]
    if ripe:
        _send(app, account, connection, counts, ripe)
        connection.cursor_at, connection.cursor_id = ripe[-1].changed_at, ripe[-1].id
    if len(ripe) < len(people):  # a change not old enough yet
        return people[len(ripe)].changed_at + LAG
    return now + SOON if len(people) == PUSH else None


def _nets(app, account, connection: Connection, counts: dict, now: datetime):
    """The stops sent again: those the app didn't take; hourly, the hour behind the cursor;
    daily, every stopped person, page by page."""
    later = None
    _retry_stops(app, account, connection, counts, now)
    if connection.rechecked_at is None or connection.stops_at is None:  # the clocks start
        connection.rechecked_at = connection.rechecked_at or now
        connection.stops_at = connection.stops_at or now  # the first pass sent everyone
    if connection.cursor_at and now - connection.rechecked_at >= RECHECK:
        behind = audience.changed((connection.cursor_at - RECHECK, 0), PUSH)
        behind = [
            p
            for p in behind
            if (p.changed_at, p.id) <= (connection.cursor_at, connection.cursor_id)
        ]
        if behind:
            _send(app, account, connection, counts, behind)
        connection.rechecked_at = now
    if now - connection.stops_at >= STOPS_EVERY or connection.stops_after_id:
        stopped = audience.stopped(connection.stops_after_id, PUSH)
        if stopped:
            _send(app, account, connection, counts, stopped)
        if len(stopped) == PUSH:
            connection.stops_after_id = stopped[-1].id
            later = now + SOON
        else:
            connection.stops_after_id, connection.stops_at = 0, now
    return later


def _retry_stops(app, account, connection: Connection, counts: dict, now: datetime) -> None:
    """The stops the app didn't take, sent again; each row goes only once its stop went, its
    tries carried on otherwise (a send that fails half way leaves them all queued)."""
    retries = list(StopRetry.objects.order_by("pk")[:PUSH])
    gone = [r for r in retries if r.tries >= STOP_TRIES]
    if gone:  # the daily pass of every stop is the net beyond them
        logger.warning("marketing.stops_given_up app=%s n=%s", app.name, len(gone))
        StopRetry.objects.filter(pk__in=[r.pk for r in gone]).delete()
    retries = [r for r in retries if r.tries < STOP_TRIES]
    if not retries:
        return
    pushed = app.push(account, connection.audience_id, [_stop(r.email, now) for r in retries])
    if not isinstance(pushed, Pushed):
        pushed = Pushed(int(pushed or 0))
    failed = set(pushed.failed_stops)
    counts["pushed"] = int(counts.get("pushed", 0)) + pushed.sent
    with transaction.atomic():
        for row in retries:
            if row.email in failed:
                StopRetry.objects.filter(pk=row.pk).update(tries=row.tries + 1)
            else:
                StopRetry.objects.filter(pk=row.pk).delete()


def _stop(email: str, now: datetime):
    return audience.Person(id=0, email=email, changed_at=now, emails="stopped")


def _batches(app, account, connection: Connection, counts: dict, now: datetime):
    """Ask about the batches the app ran; the people of one with failures are sent again one
    by one (ONE_BY_ONE at a time), and the failures logged by their number."""
    ask = getattr(app, "batch_errors", None)
    waiting = list(Batch.objects.order_by("pk")[:10])
    later = None
    for batch in waiting:
        errors = ask(account, batch.batch_id) if ask is not None else 0
        if errors is None:
            if now - batch.created_at < BATCH_DAYS:
                later = now + AGAIN
                continue
            logger.warning("marketing.batch_unfinished app=%s", app.name)
        elif errors:
            logger.warning("marketing.batch_failed app=%s n=%s", app.name, errors)
            people = audience.people([i for i in batch.people if type(i) is int])
            for start in range(0, len(people), ONE_BY_ONE):
                pushed = app.push(
                    account, connection.audience_id, people[start : start + ONE_BY_ONE]
                )
                for email in getattr(pushed, "failed_stops", ()):
                    StopRetry.objects.get_or_create(email=email[:254])
        Batch.objects.filter(pk=batch.pk).delete()
    return later


def _erase(app, account, connection: Connection, now: datetime):
    """The people the owner deleted here, deleted there too (those of this app, and those
    deleted while none was connected). Each on its own: one the app refuses for good (a 4xx) is
    given up, logged; one it can't take now (429, 5xx, no answer) is tried again for
    ERASE_FOR; none of them stops the rest of the sync. A refusal of the token ends the round
    (the push after it says so)."""
    erase = getattr(app, "erase", None)
    mine = Erase.objects.filter(provider__in=(app.name, "")).order_by("pk")
    waiting = list(mine.filter(Q(tried_at=None) | Q(tried_at__lt=now - AGAIN))[:ERASES])
    for row in waiting:
        Pending.objects.filter(email=row.email).delete()
        if erase is None:
            logger.warning("marketing.erase_unsupported app=%s", app.name)
            Erase.objects.filter(pk=row.pk).delete()
            continue
        try:
            erase(account, connection.audience_id, row.email)
        except Refused:
            break
        except NotTaken:
            logger.warning("marketing.erase_refused app=%s", app.name)
        except Exception as error:  # Unreachable, or anything the app raised: later
            if now - row.created_at < ERASE_FOR:
                Erase.objects.filter(pk=row.pk).update(tries=row.tries + 1, tried_at=now)
                logger.info("marketing.erase_later app=%s error=%s", app.name, type(error).__name__)
                continue
            logger.warning("marketing.erase_given_up app=%s", app.name)
        Erase.objects.filter(pk=row.pk).delete()
    return now + SOON if len(waiting) == ERASES else None


def _events(app, account, connection: Connection, counts: dict, now: datetime):
    waiting = list(Pending.objects.filter(created_at__lte=now - LAG).order_by("pk")[:EVENTS])
    for pending in waiting:
        event = Event(pending.email, pending.kind, pending.at, pending.values or {})
        try:
            told = app.push_event(account, connection.audience_id, event)
        except Unreachable:
            Pending.objects.filter(pk=pending.pk).update(tries=pending.tries + 1)
            Pending.objects.filter(pk=pending.pk, tries__gte=MAX_TRIES).delete()
            raise
        Pending.objects.filter(pk=pending.pk).delete()
        if told:
            counts["events"] = int(counts.get("events", 0)) + 1
    if len(waiting) == EVENTS:
        return now + SOON
    newer = Pending.objects.order_by("created_at").values_list("created_at", flat=True).first()
    return newer + LAG if newer is not None else None


def _poll(app, account, connection: Connection, counts: dict, now: datetime):
    if connection.poll_page == 0:
        connection.poll_started = now
    since = connection.polled_at
    for _ in range(POLL_PAGES):
        page = app.changes(account, connection.audience_id, since, connection.poll_page)
        for said in page.said:
            try:
                applied = audience.apply(plainly(said), app.name)
            except Exception as error:  # one person's trouble stops no other
                logger.error(
                    "marketing.apply_failed app=%s error=%s", app.name, type(error).__name__
                )
                continue
            if applied in ("added", "changed"):
                counts["taken"] = int(counts.get("taken", 0)) + 1
                if said.emails == "stopped":
                    counts["stopped"] = int(counts.get("stopped", 0)) + 1
        if not page.more:
            connection.polled_at = (connection.poll_started or now) - OVERLAP
            connection.poll_page = 0
            return None
        connection.poll_page += 1
    return now + SOON


# --- farewells -------------------------------------------------------------------------------


def run_farewell(now: datetime | None = None) -> datetime | None:
    """Take away the webhooks of apps disconnected, and give their access back (the app's
    `disconnect`, for a whole connection gone); one that can't be asked waits AGAIN, and is
    given up after MAX_TRIES. Whether the module is on or not."""
    now = now or timezone.now()
    again = False
    for farewell in list(Farewell.objects.order_by("pk")[:20]):
        app = provider(farewell.provider)
        try:
            if app is not None:
                if farewell.sealed_token:
                    account = account_of(farewell)
                else:  # another list of the connection there now: its own account
                    there = Connection.objects.filter(provider=farewell.provider).first()
                    if there is None:
                        raise LookupError("no connection to unwatch with")
                    account = account_of(there)
                if farewell.whole:
                    app.disconnect(account, farewell.audience_id, farewell.hook_id)
                elif farewell.hook_id:
                    app.unwatch(account, farewell.audience_id, farewell.hook_id)
        except Unreachable:
            if farewell.tries + 1 < MAX_TRIES:
                Farewell.objects.filter(pk=farewell.pk).update(tries=farewell.tries + 1)
                again = True
                continue
        except Exception as error:  # refused, a key that can't be opened: nothing more to do
            logger.info("marketing.farewell_given_up error=%s", type(error).__name__)
        Farewell.objects.filter(pk=farewell.pk).delete()
    return now + AGAIN if again or Farewell.objects.exists() else None
