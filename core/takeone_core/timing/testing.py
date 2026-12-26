"""For tests: what is measured inside a block, without the table."""

from collections.abc import Generator
from contextlib import contextmanager

from takeone_core import timing


@contextmanager
def measured() -> Generator[list[timing.Step]]:
    steps: list[timing.Step] = []
    token = timing._session.set(steps)
    try:
        yield steps
    finally:
        timing._session.reset(token)
