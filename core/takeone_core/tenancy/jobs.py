"""Background jobs. A job for one website is a @tenant_task, and work on many goes through
`each_website`. The sweeps (tenancy.sweeps) and the visits websites ask for (tenancy.visits)
are started here, on a queue and a worker of their own.

Uses the Procrastinate app of procrastinate.contrib.django; this module is found by
its task autodiscovery (PROCRASTINATE_AUTODISCOVER_MODULE_NAME = "jobs").
"""

import functools
import inspect
import logging
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from dataclasses import dataclass

from django.conf import settings
from django.db import connection
from procrastinate.contrib.django import app

from takeone_core.modules.states import read_once
from takeone_core.retry import retry_if_cut_off
from takeone_core.timing import measure

from .context import tenant_context
from .models import PUBLIC_SCHEMA, Tenant
from .provision import provision_tenant

logger = logging.getLogger("takeone.sweeps")


@dataclass(frozen=True)
class Visited:
    """How many websites (or visits) went well, and how many failed."""

    done: int
    failed: int


def each_website(
    fn: Callable[[], object],
    *,
    statuses: Iterable[str],
    name: str,
    on_failed: Callable[[Tenant, Exception], None] | None = None,
) -> Visited:
    """Run `fn` inside every website whose status is one of `statuses`, in name order. One
    website's failure, also to enter it, is logged by its kind and told to `on_failed`, and
    the next one goes on. The connection is on public afterwards. Timed as `sweep.<name>`."""
    multi = settings.TAKEONE_TENANCY == "multi"
    if multi:
        connection.set_schema_to_public()
    found = Tenant.objects.filter(status__in=list(statuses)).exclude(schema_name=PUBLIC_SCHEMA)
    done = failed = 0
    with measure(f"sweep.{name}") as step:
        try:
            for tenant in found.order_by("slug"):
                try:
                    with tenant_context(tenant):
                        fn()
                    done += 1
                except Exception as error:
                    failed += 1
                    log_failed(name, tenant.schema_name, error)
                    if on_failed is not None:
                        on_failed(tenant, error)
        finally:
            if multi:
                connection.set_schema_to_public()
            step.note(done=done, failed=failed)
    return Visited(done, failed)


def log_failed(name: str, schema_name: str, error: Exception) -> None:
    """The kind of the error only: its text may hold personal data."""
    logger.error("sweep.failed name=%s schema=%s error=%s", name, schema_name, type(error).__name__)
    # A lost database connection is opened again, not used for every website that follows.
    # Not inside a transaction, which it would break off.
    if not connection.in_atomic_block:
        connection.close_if_unusable_or_obsolete()


def _require_schema_name(task_kwargs: dict) -> None:
    schema_name = task_kwargs.get("schema_name")
    if not isinstance(schema_name, str) or not schema_name:
        raise TypeError("A tenant task must be deferred with schema_name=<tenant schema>.")


def tenant_task(*, waits: bool = False, **procrastinate_kwargs) -> Callable:
    """Declare a Procrastinate task that runs inside one business's schema.

        @tenant_task(queue="ai")
        def rebuild(schema_name: str, version_id: int) -> None: ...

        rebuild.defer(schema_name=tenant.schema_name, version_id=3)

    The function's first parameter must be `schema_name: str`; deferring without it
    raises TypeError. The body runs in tenant_context of that tenant (an unknown
    schema or "public" raises Tenant.DoesNotExist) and the connection is always back
    on public afterwards. Single mode runs the body without switching.

    With `pass_context=True` the function takes Procrastinate's JobContext first
    (`def run(context, schema_name: str, ...)`), for a long job that must notice a
    worker's shutdown (`context.should_abort()`).

    The website's module states are read once per job (modules.states). `waits=True` is for a
    job that waits long for something outside (a model, another site, the build service),
    while the owner may switch a module: it reads them each time it asks.
    """
    with_context = bool(procrastinate_kwargs.get("pass_context"))

    def decorate(func: Callable) -> Callable:
        params = list(inspect.signature(func).parameters)
        if with_context:
            if params[:2] != ["context", "schema_name"]:
                raise TypeError(
                    f"{func.__qualname__}: the first parameters must be context, schema_name."
                )
        elif not params or params[0] != "schema_name":
            raise TypeError(f"{func.__qualname__}: the first parameter must be schema_name.")
        if inspect.iscoroutinefunction(func):
            raise TypeError(f"{func.__qualname__}: tenant tasks must be sync functions.")

        def in_tenant(schema_name: str, call: Callable):
            multi = settings.TAKEONE_TENANCY == "multi"
            if multi:
                connection.set_schema_to_public()
            try:
                tenant = Tenant.objects.exclude(schema_name=PUBLIC_SCHEMA).get(
                    schema_name=schema_name
                )
                with tenant_context(tenant), nullcontext() if waits else read_once():
                    return call()
            finally:
                if multi:
                    connection.set_schema_to_public()

        if with_context:

            @functools.wraps(func)
            def run(context, schema_name: str, **kwargs):
                return in_tenant(schema_name, lambda: func(context, schema_name, **kwargs))

        else:

            @functools.wraps(func)
            def run(schema_name: str, **kwargs):
                return in_tenant(schema_name, lambda: func(schema_name, **kwargs))

        task = app.task(**procrastinate_kwargs)(run)

        # Every defer path (defer, defer_async, batch_*, configure().defer) builds
        # its job through the deferrer that configure() returns.
        configure = task.configure

        def checked_configure(**options):
            deferrer = configure(**options)
            make_new_job = deferrer.make_new_job

            def checked_make_new_job(**task_kwargs):
                job = make_new_job(**task_kwargs)
                _require_schema_name(job.task_kwargs)
                return job

            deferrer.make_new_job = checked_make_new_job
            return deferrer

        task.configure = checked_configure
        return task

    return decorate


@retry_if_cut_off  # provision_tenant finishes whatever an earlier run left undone
@app.task
def provision_tenant_job(tenant_id: int) -> None:
    """Set up a new business's schema (public job: it creates the schema)."""
    provision_tenant(Tenant.objects.get(pk=tenant_id))


# --- the sweeps and the visits --------------------------------------------------------------

# The rounds share a lock: one at a time, so the worker's second place stays free for the
# visits. A round whose worker died is run again (control.jobs.recover_stalled_jobs), which
# frees the lock too.


@retry_if_cut_off
@app.periodic(cron="17 * * * *")
@app.task(queue="sweeps", lock="sweep", queueing_lock="sweep_hourly")
def sweep_hourly(timestamp: int) -> None:
    _walk("hourly")


@retry_if_cut_off
@app.periodic(cron="11 3 * * *")
@app.task(queue="sweeps", lock="sweep", queueing_lock="sweep_daily")
def sweep_daily(timestamp: int) -> None:
    _walk("daily")


def _walk(every) -> None:
    from .sweeps import walk  # it uses each_website

    walk(every)


@retry_if_cut_off
@app.periodic(cron="* * * * *")
@app.task(queue="sweeps", queueing_lock="visit_websites")
def visit_websites(timestamp: int) -> None:
    """Run the visits that are due (`visits.run_due`)."""
    from .visits import run_due

    run_due()
