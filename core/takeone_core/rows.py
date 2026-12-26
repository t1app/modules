"""Asking the database for rows: the ids that texts write, the largest one there can be, and
one page of a list."""

from collections.abc import Iterable
from typing import NamedTuple

MAX_ID = 2**63 - 1  # the largest row id (bigint): the database refuses to look for a larger

PER_PAGE = 50
PER_PAGE_MAX = 200
PAGE_MAX = 10**6  # so that a huge page can't overflow the OFFSET


def row_ids(texts: Iterable[str]) -> list[int]:
    """The row ids that `texts` write, as the content API names items; a text that writes
    none is passed over, and so is another way to write one ("007")."""
    plain = (text for text in texts if text.isascii() and text.isdigit() and text[0] != "0")
    return [id_ for text in plain if (id_ := int(text)) <= MAX_ID]


class Page(NamedTuple):
    """A page within its bounds: its number (from 1), its size, and `rows`, the slice of the
    list it shows. A list's answer gives `number` and `size` as `page` and `per_page`."""

    number: int
    size: int

    @property
    def rows(self) -> slice:
        start = (self.number - 1) * self.size
        return slice(start, start + self.size)


def page_at(page: int, per_page: int = PER_PAGE, *, total: int | None = None) -> Page:
    """The page asked for, brought within bounds: 1 to PAGE_MAX, or to the last page of
    `total` rows when that is given, of 1 to PER_PAGE_MAX rows."""
    size = min(max(per_page, 1), PER_PAGE_MAX)
    last = PAGE_MAX if total is None else max(1, -(-total // size))
    return Page(min(max(page, 1), last), size)
