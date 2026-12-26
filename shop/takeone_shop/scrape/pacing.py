"""A scrape's fetcher (plan D11): the safe fetcher (`takeone_core.fetch`), paced
politely and within the scrape's budgets. The Fetcher itself has no pacing and isn't
changed; this wraps one.

- **Pacing:** a request to a host waits until `delay` seconds have passed since that
  host's last answer.
- **Budgets:** past the `deadline` (on the injected clock), or once `total_bytes` are
  read, or at the Fetcher's `max_pages`, every further fetch raises `Stop`, and
  `stopped` says why. Each page is at most `page_bytes`.
- **While parsing:** `check(fetcher)` raises `Stop` past the deadline too, so a long
  parse ends with the scrape.
- **Robots:** refusals by robots.txt are counted (`robots_refused`) and raised as the
  fetcher's DisallowedByRobots.

Everything else (`respect_robots`, `max_bytes`, `total_timeout`, ...) reads and writes
through to the wrapped Fetcher, so the photo links' code (`scrape.photo_links`) can use it."""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

from takeone_core.fetch import (
    DEFAULT_TOTAL_TIMEOUT,
    DisallowedByRobots,
    FetchResult,
    PageLimitReached,
)

DEADLINE, PAGES, BYTES = "deadline", "pages", "bytes"


class Stop(Exception):
    """The scrape's budget is spent: no more fetches. `reason` is DEADLINE, PAGES or
    BYTES."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Paced:
    _OWN = frozenset(
        {
            "inner", "delay", "clock", "sleep", "deadline", "page_bytes", "bytes_left",
            "stopped", "robots_refused", "_last",
        }
    )  # fmt: skip

    def __init__(
        self,
        fetcher,
        *,
        delay: float,
        clock: Callable[[], float],
        sleep: Callable[[float], None],
        deadline: float | None = None,
        page_bytes: int | None = None,
        total_bytes: int | None = None,
    ):
        self.inner = fetcher
        self.delay = delay
        self.clock = clock
        self.sleep = sleep
        self.deadline = deadline
        self.page_bytes = page_bytes
        self.bytes_left = total_bytes
        self.stopped: str | None = None
        self.robots_refused = 0
        self._last: dict[str, float] = {}

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def __setattr__(self, name, value):
        if name in Paced._OWN:
            object.__setattr__(self, name, value)
        else:
            setattr(self.inner, name, value)

    def _stop(self, reason: str):
        self.stopped = reason
        raise Stop(reason)

    def check(self) -> None:
        """Raise Stop when the scrape is already stopped or past its deadline (also
        called while parsing, between products)."""
        if self.stopped:
            raise Stop(self.stopped)
        if self.deadline is not None and self.clock() >= self.deadline:
            self._stop(DEADLINE)

    def fetch(self, url: str, *, sink=None) -> FetchResult:
        if self.stopped:
            raise Stop(self.stopped)
        host = (urlsplit(url).hostname or "").lower()
        last = self._last.get(host)
        if last is not None:
            wait = self.delay - (self.clock() - last)
            if wait > 0:
                self.sleep(wait)
        if self.deadline is not None:
            left = self.deadline - self.clock()
            if left <= 0:
                self._stop(DEADLINE)
            self.inner.total_timeout = min(DEFAULT_TOTAL_TIMEOUT, left)
        if self.bytes_left is not None:
            if self.bytes_left <= 0:
                self._stop(BYTES)
            most = self.bytes_left if self.page_bytes is None else self.page_bytes
            self.inner.max_bytes = min(most, self.bytes_left)
        try:
            result = self.inner.fetch(url, sink=sink)
        except PageLimitReached:
            self._stop(PAGES)
        except DisallowedByRobots:
            self.robots_refused += 1
            raise
        finally:
            self._last[host] = self.clock()
        if self.bytes_left is not None:
            self.bytes_left -= len(result.content)
        return result


def check(fetcher) -> None:
    """Stop when the scrape's budget is spent (a Paced fetcher; nothing for others)."""
    if isinstance(fetcher, Paced):
        fetcher.check()
