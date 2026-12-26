"""How long things take: one way to measure, and one table.

    with measure("deploy", of=run.pk):          # the session
        with measure("deploy.build") as step:
            if not build():
                step.fail("the website's code has errors")
        measure.add("deploy.queue", seconds=waited)   # a time that is known already

- Each `measure` is one row (`models.Timing`): session, key, started, seconds, ok, details.
- The outermost one is the session, `<key> <website>:<of>`, and saves all the rows when it
  ends. So a job that fails and undoes its changes keeps its times: put `measure` outside the
  transaction. A process that is killed loses the times of its open session.
- An error marks the row as failed and goes on. The row says its kind and where it was raised,
  never its message, which may hold personal data: the table is every website's.
- `note(…)` adds details. They are for people who run the server: no personal data either.
- Measuring never fails what it measures. Threads and event loops with a copy of the context
  belong to the session.

`manage.py timings` shows them. A service without this database (the builds, the previews, the
screenshots) sends its seconds along with its answer, and whoever asked adds them.
"""

import logging
import re
import secrets
import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import Any

from django.utils import timezone

logger = logging.getLogger("takeone.timing")

KEY = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)*")
KEY_MAX = 64
TEXT_MAX = 200
SESSION_MAX = 100
_HERE = Path(__file__)


@dataclass
class Step:
    key: str
    started: datetime
    seconds: float = 0.0
    ok: bool = True
    details: dict[str, Any] = field(default_factory=dict)

    def note(self, **details: object) -> None:
        self.details.update({name: _plain(value) for name, value in details.items()})

    def fail(self, reason: str = "") -> None:
        """Mark it as failed, for a failure that raises nothing here."""
        self.ok = False
        if reason:
            self.note(error=reason)


_session: ContextVar[list[Step] | None] = ContextVar("takeone_timing", default=None)


def _plain(value: object) -> object:
    if value is None or isinstance(value, bool | int | float):
        return value
    return str(value)[:TEXT_MAX]


def _step(key: str, details: dict[str, object], started: datetime) -> Step:
    if len(key) > KEY_MAX or not KEY.fullmatch(key):
        raise ValueError(f"not a key to measure under: {key!r}")
    step = Step(key, started)
    step.note(**details)
    return step


class _Measure:
    @contextmanager
    def __call__(self, key: str, *, of: object = None, **details: object) -> Generator[Step]:
        """Time the block. `of`: what the session is of, such as the row a job works on."""
        step = _step(key, details, timezone.now())
        steps = _session.get()
        token = None
        if steps is None:
            steps = []
            token = _session.set(steps)
        clock = time.monotonic()
        try:
            yield step
        except BaseException as error:
            step.ok = False
            if "error" not in step.details:
                step.note(error=type(error).__name__, at=_place(error.__traceback__))
            raise
        finally:
            step.seconds = time.monotonic() - clock
            steps.append(step)
            if token is not None:
                _session.reset(token)
                _save(key, of, steps)

    def add(self, key: str, seconds: float, *, ok: bool = True, **details: object) -> None:
        """A time that is known already: how long somebody waited, or what a service said."""
        seconds = max(float(seconds), 0.0)
        step = _step(key, details, timezone.now() - timedelta(seconds=seconds))
        step.seconds, step.ok = seconds, ok
        steps = _session.get()
        if steps is None:
            _save(key, None, [step])
        else:
            steps.append(step)


measure = _Measure()


def _place(traceback: TracebackType | None) -> str:
    """The last place in our own code on the error's way: `sites/build.py:142`."""
    ours = last = ""
    while traceback is not None:
        path = Path(traceback.tb_frame.f_code.co_filename)
        last = f"{path.parent.name}/{path.name}:{traceback.tb_lineno}"
        if "takeone_" in str(path) and "site-packages" not in path.parts and path != _HERE:
            ours = last
        traceback = traceback.tb_next
    return ours or last


def _website() -> str:
    from takeone_core.tenancy.context import current_tenant

    try:
        website = current_tenant()
    except Exception:  # a server for one website that has none yet
        website = None
    return website.slug if website is not None else "-"


def _save(key: str, of: object, steps: list[Step]) -> None:
    from django.db import transaction

    from .models import Timing

    try:
        session = f"{key} {_website()}:{secrets.token_hex(4) if of is None else of}"[:SESSION_MAX]
        rows = [
            Timing(
                session=session,
                key=step.key,
                started=step.started,
                seconds=step.seconds,
                ok=step.ok,
                details=step.details,
            )
            for step in steps
        ]
        with transaction.atomic():  # inside another one, its failure undoes only this
            Timing.objects.bulk_create(rows)
    except Exception:
        logger.exception("timing.not_saved key=%s", key)
