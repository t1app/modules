"""Files that visitors of a website send, such as a CV with an application: checked by their
content (`check`), and kept in the website's private storage until a time each has (`keep`).
Nobody but the owner gets one, as a download of a content type (`content.Attachment`).

Not for the files an owner sends in the chat, which are the platform's, nor for the photos of a
website (contracts.media).

    AREA = "answers"                                  # a folder of the module's own,
    register_area(AREA)                               # named once, in AppConfig.ready
    checked = check(request.FILES["file"], most=10 * 1024**2)
    kept = keep(AREA, checked, until)                 # its id, for a row of the module's
    keep_until([kept], later)                         # which of them were still there
    drop([kept])                                      # when the current transaction commits
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal


class NotTaken(ValueError):
    """The file isn't let in: `why` is that it is no kind that is taken, or too large."""

    def __init__(self, why: Literal["type", "size"]):
        super().__init__(why)
        self.why = why


class FileGone(Exception):
    """The file isn't there any more."""


@dataclass(frozen=True)
class Checked:
    """A file that may be kept: its name for people, with the ending of what it is, and its
    content."""

    name: str
    content: Any

    @property
    def size(self) -> int:
        return self.content.size


def check(upload, most: int) -> Checked:
    """What was sent, as it may be kept: a picture without its hidden data, a PDF, an office
    document without macros or a plain text, of at most `most` bytes. Raises NotTaken."""
    from takeone_core.private import sent

    return sent.check(upload, most)


def register_area(area: str) -> None:
    """Name the module's folder of files, once, in AppConfig.ready."""
    from takeone_core.private import store

    store.register_area(area)


def keep(area: str, checked: Checked, until: datetime) -> int:
    """Store the file until then; its id. Call it outside a transaction."""
    from takeone_core.private import store

    return store.save(area, checked.name, checked.content, until).pk


def open_file(file: int) -> Any:
    """The file, open for reading; whoever asks closes it. Raises FileGone."""
    from takeone_core.private import store

    try:
        return store.open(file)
    except store.PrivateFileGone:
        raise FileGone from None


def keep_until(files: Iterable[int], until: datetime) -> set[int]:
    """Have the files go at that time instead; those that hadn't gone yet."""
    from takeone_core.private import store

    return store.extend(files, until)


def drop(files: Iterable[int]) -> None:
    """Delete the files when the current transaction commits."""
    from takeone_core.private import store

    store.delete_on_commit(files)
