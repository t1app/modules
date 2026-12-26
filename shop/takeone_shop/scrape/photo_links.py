"""Photos by link, fetched only through the safe fetcher (`takeone_core.fetch`: public
addresses only, at most 5 vetted redirects, capped size and time). An owner's own links
don't ask robots.txt (plan D11); a scraped shop's photos do (`robots=True`).

A photo by link is an image by its `Content-Type` and by its first bytes (`is_image`),
at most LINK_PHOTO_MAX_BYTES. One run's photo links share a budget (`PhotoLinks`): at
most LINKS_MAX links, LINKS_MAX_BYTES and LINKS_MAX_SECONDS in all. Every refusal is an
`InputRefused` with a plain message."""

from __future__ import annotations

import time
from collections.abc import Callable

from takeone_core.fetch import (
    DEFAULT_TOTAL_TIMEOUT,
    Blocked,
    DisallowedByRobots,
    Fetcher,
    FetchError,
    TimedOut,
    TooLarge,
    TooManyRedirects,
)
from takeone_core.text import human_size

from ..errors import InputRefused
from ..limits import LINK_PHOTO_MAX_BYTES

LINKS_MAX = 500  # photo links fetched in one run
LINKS_MAX_BYTES = 200 * 1024**2  # their bytes, in all
LINKS_MAX_SECONDS = 600  # their time, in all

BLOCKED = "This photo's link isn't a public web address we may fetch."
NOT_FETCHED = "We couldn't download this photo from its link."
TIMED_OUT = "This photo's link took too long to answer."
TOO_LARGE = f"This photo is over {human_size(LINK_PHOTO_MAX_BYTES)}."
TOO_MANY_REDIRECTS = "This photo's link sends us on through too many other addresses."
NOT_AN_IMAGE = "This photo's link doesn't give an image we can use."
ROBOTS = "This photo's site asks robots like ours not to fetch it, so we didn't."
BUDGET_SPENT = "As many photo links as one run may fetch were already fetched, so this one wasn't."

_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"}
_AVIF_BRANDS = {b"avif", b"avis"}


def is_image(head: bytes) -> bool:
    """An image the media pipeline takes, by its first bytes."""
    return (
        head.startswith(b"\xff\xd8\xff")  # JPEG
        or head.startswith(b"\x89PNG\r\n\x1a\n")
        or head.startswith((b"GIF87a", b"GIF89a"))
        or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
        or (head[4:8] == b"ftyp" and head[8:12] in _HEIF_BRANDS | _AVIF_BRANDS)
    )


def fetch_photo(
    url: str, fetcher: Fetcher, *, max_bytes: int = LINK_PHOTO_MAX_BYTES, robots: bool = False
) -> bytes:
    """The image at `url`, at most `max_bytes` (LINK_PHOTO_MAX_BYTES unless less is
    left of a budget), asking robots.txt only when `robots`. Raises InputRefused."""
    fetcher.respect_robots = robots
    fetcher.max_bytes = min(max_bytes, LINK_PHOTO_MAX_BYTES)
    try:
        result = fetcher.fetch(url)
    except DisallowedByRobots:
        raise InputRefused(ROBOTS) from None
    except Blocked:
        raise InputRefused(BLOCKED) from None
    except TooLarge:
        raise InputRefused(TOO_LARGE) from None
    except TooManyRedirects:
        raise InputRefused(TOO_MANY_REDIRECTS) from None
    except TimedOut:
        raise InputRefused(TIMED_OUT) from None
    except FetchError:
        raise InputRefused(NOT_FETCHED) from None
    if not 200 <= result.status < 300:
        raise InputRefused(NOT_FETCHED)
    kind = result.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if not kind.startswith("image/") or not is_image(result.content):
        raise InputRefused(NOT_AN_IMAGE)
    return result.content


class PhotoLinks:
    """One run's photo links, fetched one by one within its budgets: a count, bytes
    and time. `new_fetcher` makes the run's one fetcher; `robots`: ask robots.txt (a
    scraped shop's photos)."""

    def __init__(
        self,
        new_fetcher: Callable[[], Fetcher],
        *,
        clock=time.monotonic,
        robots: bool = False,
        seconds: float = LINKS_MAX_SECONDS,
    ):
        self._new_fetcher = new_fetcher
        self.robots = robots
        self.seconds = min(seconds, LINKS_MAX_SECONDS)
        self._fetcher: Fetcher | None = None
        self.clock = clock
        self.started = clock()
        self.count = 0
        self.bytes = 0

    def fetch(self, url: str) -> bytes:
        left = self.seconds - (self.clock() - self.started)
        if self.count >= LINKS_MAX or self.bytes >= LINKS_MAX_BYTES or left <= 0:
            raise InputRefused(BUDGET_SPENT)
        if self._fetcher is None:
            self._fetcher = self._new_fetcher()
        self.count += 1
        fetcher = self._fetcher
        fetcher.total_timeout = min(DEFAULT_TOTAL_TIMEOUT, left)
        most = LINKS_MAX_BYTES - self.bytes
        try:
            content = fetch_photo(url, fetcher, max_bytes=most, robots=self.robots)
        except InputRefused as refused:
            if refused.message == TOO_LARGE and most < LINK_PHOTO_MAX_BYTES:
                raise InputRefused(BUDGET_SPENT) from None
            raise
        self.bytes += len(content)
        return content
