"""The regular work inside every website: which sweeps there are, and a round of them.

A module declares its sweeps (`ModuleDeclaration.sweeps`); core's apps and the platform's
register theirs here in `AppConfig.ready`. A sweep is known by its reason, "<owner>.<name>".
Nothing else walks the websites on a schedule. The jobs that start a round are in
tenancy.jobs; a visit a website asks for is in tenancy.visits.
"""

import time
from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone

from takeone_core.contracts.declaration import declarations
from takeone_core.contracts.modules import Every, Sweep, is_enabled
from takeone_core.modules.states import read_once
from takeone_core.timing import measure

from .context import current_tenant
from .jobs import Visited, each_website, log_failed
from .models import Tenant

ACTIVE, SUSPENDED = Tenant.Status.ACTIVE, Tenant.Status.SUSPENDED


@dataclass(frozen=True)
class Found:
    reason: str
    sweep: Sweep
    module: str | None  # None: core's or the platform's own, always on


_registered: dict[str, Found] = {}


def register(owner: str, *sweeps: Sweep) -> None:
    """Add sweeps of core's or the platform's own."""
    for sweep in sweeps:
        _add(_registered, Found(f"{owner}.{sweep.name}", sweep, None))


def _add(to: dict[str, Found], each: Found) -> None:
    if each.reason in to:
        raise ValueError(f"two sweeps are named {each.reason}")
    to[each.reason] = each


def found() -> dict[str, Found]:
    """Every sweep, by its reason: the registered ones, then the modules'."""
    every = dict(_registered)
    for declared in declarations():
        for sweep in declared.sweeps:
            _add(every, Found(f"{declared.module}.{sweep.name}", sweep, declared.module))
    return every


def statuses(sweep: Sweep) -> tuple[str, ...]:
    """The websites it is for."""
    return (ACTIVE, SUSPENDED) if sweep.suspended else (ACTIVE,)


def run(each: Found) -> datetime | None:
    """Run the sweep inside the current website; when it is needed there next, or None.
    Nothing while its module is off, unless it is for that too."""
    if each.module is not None and not each.sweep.while_off and not is_enabled(each.module):
        return None
    again = each.sweep.run()
    if again is not None and not isinstance(again, datetime):
        raise TypeError(f"{each.reason} answers a time or None, not a {type(again).__name__}")
    return again


def walk(every: Every) -> Visited:
    """A full round: visit each website once and run there every sweep that is due `every` so
    often. One that fails is logged, and the website's others run. `failed` counts the
    websites where one did."""
    from .visits import ask

    due = [each for each in found().values() if each.sweep.every == every]
    if not due:
        return Visited(0, 0)
    seconds = {each.reason: 0.0 for each in due}
    failures = {each.reason: 0 for each in due}
    unwell = 0

    @read_once()
    def visit() -> None:
        nonlocal unwell
        tenant = current_tenant()
        well = True
        for each in due:
            if tenant.status not in statuses(each.sweep):
                continue
            started = time.monotonic()
            try:
                again = run(each)
                if again is not None:  # this also puts back a visit that was lost
                    ask(each.reason, again)
            except Exception as error:
                well = False
                failures[each.reason] += 1
                log_failed(each.reason, tenant.schema_name, error)
            seconds[each.reason] += time.monotonic() - started
        unwell += not well

    status = (ACTIVE, SUSPENDED) if any(each.sweep.suspended for each in due) else (ACTIVE,)
    visited = each_website(visit, statuses=status, name=f"every_{every}")
    for reason, spent in seconds.items():
        failed = failures[reason]
        measure.add(f"sweep.{reason}", spent, ok=not failed, failed=failed)
    return Visited(visited.done - unwell, visited.failed + unwell)


def after_enable(module: str) -> None:
    """`module` was switched on in the current website: what its sweeps left alone while it
    was off is due now (in the caller's transaction)."""
    from .visits import ask

    for each in found().values():
        if each.module == module and not each.sweep.while_off:
            ask(each.reason, timezone.now())
