"""Visits: a website asks for one of its sweeps to run at a time of its own ("free this
order's stock in 45 minutes"), so nobody looks into every website to find the few with work.

`ask` belongs to the asker's transaction: the work and the visit are stored together, or
neither is. A job runs what is due every minute (`run_due`). For each visit it

1. claims it, in a transaction of its own: `due` is cleared and `claimed_until` set;
2. runs the sweep, with no lock held on the visit;
3. ends it under a lock on the row. The next time is the earlier of the one the sweep
   answered and the one asked for meanwhile; with neither, the row is deleted.

So nothing asked for is lost. What was asked for before the claim is work the sweep sees; what
came later is in `due`; and an ask not committed yet holds the row, which the end waits for.
The row isn't locked while the sweep runs, because the asker may hold what the sweep needs
next (a checkout holds the product's stock), and each would wait for the other.

A worker that dies leaves its claim, and after LEASE another one takes the visit: a sweep must
bear running twice at once. A visit that fails, or answers a time already past, is tried again
after AGAIN. Visits of a website that is suspended or being created wait until it is active
(a suspended one still gets those of a sweep that is for it too); a gone website's are deleted.
"""

from datetime import datetime, timedelta

from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from takeone_core.modules.states import read_once
from takeone_core.timing import measure

from . import sweeps
from .context import current_tenant, tenant_context
from .jobs import Visited, log_failed
from .models import PUBLIC_SCHEMA, Tenant, Visit

LEASE = timedelta(minutes=5)  # a visit that runs for longer: its worker died
AGAIN = timedelta(minutes=5)  # after a failure
RUN_FOR = timedelta(seconds=50)  # then the next minute's job goes on


def ask(reason: str, due: datetime) -> None:
    """Have the sweep `reason` run on the current website at `due`, or at the time already
    asked for when that is earlier."""
    if reason not in sweeps.found():
        raise ValueError(f"no sweep is named {reason!r}")
    tenant = current_tenant()
    if tenant is None:
        raise ValueError("only a website can ask for a visit")
    table = connection.ops.quote_name(Visit._meta.db_table)
    with connection.cursor() as cursor:
        # LEAST passes over a NULL: `due` is empty while a visit runs.
        cursor.execute(
            f"INSERT INTO {table} AS asked (schema_name, reason, due) VALUES (%s, %s, %s)"
            " ON CONFLICT (schema_name, reason)"
            " DO UPDATE SET due = LEAST(asked.due, EXCLUDED.due)",
            [tenant.schema_name, reason, due],
        )


def run_due() -> Visited:
    """Run the visits that are due, for RUN_FOR at most; how many went well and failed."""
    if hasattr(connection, "set_schema_to_public"):
        connection.set_schema_to_public()
    started = timezone.now()
    known = sweeps.found()
    website = Tenant.objects.filter(schema_name=OuterRef("schema_name"))
    _due(started).exclude(Exists(website)).delete()
    done = failed = 0
    while timezone.now() < started + RUN_FOR:
        visit = _claim(known)
        if visit is None:
            break
        if _run(visit, known[visit.reason]):
            done += 1
        else:
            failed += 1
    if done or failed:
        spent = (timezone.now() - started).total_seconds()
        measure.add("sweep.visits", spent, ok=not failed, done=done, failed=failed)
    return Visited(done, failed)


def _due(now: datetime):
    """The visits whose time has come: nobody runs them, or their worker died."""
    return Visit.objects.filter(
        Q(claimed_until=None, due__lte=now) | Q(claimed_until__lte=now),
    )


def _claim(known: dict[str, sweeps.Found]) -> Visit | None:
    """The next visit that is due, now this worker's. One that another worker is claiming is
    passed over, and one whose sweep this release doesn't know is left."""
    now = timezone.now()
    website = Tenant.objects.exclude(schema_name=PUBLIC_SCHEMA).filter(
        schema_name=OuterRef("schema_name")
    )
    for_suspended = [reason for reason, each in known.items() if each.sweep.suspended]
    with transaction.atomic():
        visit = (
            _due(now)
            .filter(
                Q(Exists(website.filter(status=sweeps.ACTIVE)))
                | Q(Exists(website.filter(status=sweeps.SUSPENDED)), reason__in=for_suspended),
                reason__in=list(known),
            )
            .select_for_update(skip_locked=True, of=("self",))
            .order_by("due")
            .first()
        )
        if visit is not None:
            visit.due, visit.claimed_until = None, now + LEASE
            visit.save(update_fields=["due", "claimed_until"])
    return visit


def _run(visit: Visit, each: sweeps.Found) -> bool:
    """Run the claimed visit and end it; whether it went well."""
    again, well = None, True
    try:
        tenant = Tenant.objects.filter(schema_name=visit.schema_name).first()
        if tenant is not None:
            with tenant_context(tenant), read_once():
                again = sweeps.run(each)
        now = timezone.now()
        if again is not None and again <= now:
            again = now + AGAIN
    except Exception as error:
        well, again = False, timezone.now() + AGAIN
        log_failed(visit.reason, visit.schema_name, error)
    _end(visit, again)
    return well


def _end(visit: Visit, again: datetime | None) -> None:
    with transaction.atomic():
        row = (
            Visit.objects.select_for_update()
            .filter(pk=visit.pk, claimed_until=visit.claimed_until)
            .first()
        )
        if row is None:  # the website is gone, or another worker has the visit now
            return
        times = [time for time in (row.due, again) if time is not None]
        if times:
            row.due, row.claimed_until = min(times), None
            row.save(update_fields=["due", "claimed_until"])
        else:
            row.delete()
