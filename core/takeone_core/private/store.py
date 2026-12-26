"""Private files: the one owner of what a website keeps in `storages["private"]`, never public
and never without a time to go. Every file has a row (`PrivateFile`) with the time it expires.

- `save(area, name, content, expires)` makes the row, stores the object, and only then marks
  the row ready. A worker killed in between leaves a row that says where the object is.
- `open(id)` opens a ready, unexpired, complete file, and one that goes while it is read
  raises PrivateFileGone too. An error of the storage itself is raised as it is: it says
  nothing about the file.
- `extend(ids, expires)` gives files another time to go, those that haven't gone yet, and says
  which. With the time set to now they are gone for every reader, and their objects within a
  minute or two: a web request can let go of thousands so.
- `delete(id)` deletes one now, and `delete_on_commit(ids)` those of a change that may still be
  rolled back.
- `expire()` deletes the files past their time and the ones never finished, each claimed under
  a lock and its time looked at again: never one extended meanwhile. Each file asks
  for it when it is made (tenancy.visits), so it goes within minutes; an hourly round is the
  net. `sweep()` (daily) does that and also deletes objects without a row: a row made inside
  a transaction that never committed leaves one. A file that can't be deleted is logged and
  left for the next time; the others go.
- The sweep looks for those only under the areas registered here (`register_area`), and only
  at objects older than ORPHAN_AGE: a row in an open transaction is invisible to it.
- Objects are stored under `t/<schema>/<area>/<uuid>`; the file's own name is only in the row.
  Deleting a website deletes its whole prefix (media.storage.delete_tenant_files).

Everything runs in the current website's schema. Call `save` outside a transaction where
you can: inside one, its row isn't there yet for a sweep to find.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from functools import partial
from itertools import batched

from django.core.files import File
from django.core.files.storage import storages
from django.db import transaction
from django.db.models import Min, Q
from django.utils import timezone

from takeone_core.media.storage import files_under, media_prefix
from takeone_core.tenancy import visits
from takeone_core.tenancy.context import current_tenant, tenant_context

from .models import PrivateFile

logger = logging.getLogger("takeone.private")

EXPIRE = "private.expire"  # the sweep a file asks for (registered by PrivateConfig.ready)
ORPHAN_AGE = timedelta(hours=24)  # an unfinished file, or an object without a row
_AREA = re.compile(r"[a-z][a-z0-9_]{0,39}")
DELETE_AGAIN = timedelta(minutes=5)  # after a commit whose own deletions failed
_BATCH = 500

_areas: set[str] = set()


class PrivateFileGone(Exception):
    """No such file: unknown, unfinished, expired, or its object is missing or cut short."""


def register_area(area: str) -> None:
    """Make `area` a folder of files saved here, and only here (idempotent): the sweep
    deletes every old object in it that has no row."""
    if not _AREA.fullmatch(area):
        raise ValueError(f"area must match {_AREA.pattern}: {area!r}")
    _areas.add(area)


def _storage():
    return storages["private"]


def save(area: str, name: str, content: File, expires: datetime) -> PrivateFile:
    """Store `content` (a seekable file object, read from its start) in a registered area
    until `expires`. `name` is what people see. When storing fails, nothing is kept."""
    if area not in _areas:
        raise ValueError(f"unregistered area: {area!r}")
    size = content.seek(0, os.SEEK_END)
    content.seek(0)
    with transaction.atomic():  # never a file nobody comes for
        made = PrivateFile.objects.create(
            area=area,
            name=name,
            path=f"{media_prefix()}{area}/{uuid.uuid4().hex}",
            size=size,
            expires=expires,
        )
        visits.ask(EXPIRE, min(expires, made.created_at + ORPHAN_AGE))
    try:
        _storage().save(made.path, content)
        ready = PrivateFile.objects.filter(pk=made.pk).update(ready=True)
    except Exception:
        try:
            _discard(made)
        except Exception:  # the row stays, so the sweep tries again
            logger.exception("private.discard_failed id=%s", made.pk)
        raise
    if not ready:  # expired and swept while it was stored
        _storage().delete(made.path)
        raise PrivateFileGone
    made.ready = True
    return made


def open(file_id: int | None) -> File:
    """The file, opened for reading (the caller closes it). Raises PrivateFileGone, and so does
    reading it once it has gone."""
    found = _kept().filter(pk=file_id).first()
    if found is None:
        raise PrivateFileGone
    try:
        if _storage().size(found.path) != found.size:
            raise PrivateFileGone
        return _Reading(_storage().open(found.path, "rb"), found)
    except FileNotFoundError:
        raise PrivateFileGone from None


def _kept():
    """The files that are whole and haven't gone."""
    return PrivateFile.objects.filter(ready=True, expires__gt=timezone.now())


class _Reading(File):
    """An open private file. Some storages fetch the object only when it is first read, so it can
    go after it was opened: that is told as PrivateFileGone, any other error as it is."""

    def __init__(self, file, found: PrivateFile):
        super().__init__(file)
        self.size = found.size
        self._found = found

    def _told(self, call, *args):
        try:
            return call(*args)
        except Exception:
            if self._is_there():
                raise
            raise PrivateFileGone from None

    def _is_there(self) -> bool:
        try:
            still = _kept().filter(pk=self._found.pk).exists()
            return still and _storage().exists(self._found.path)
        except Exception:  # nobody can say now: the first error is the one to tell
            return True

    def read(self, *args):
        return self._told(self.file.read, *args)

    def readinto(self, *args):
        return self._told(self.file.readinto, *args)

    def readline(self, *args):
        return self._told(self.file.readline, *args)

    def readlines(self, *args):
        return self._told(self.file.readlines, *args)

    def seek(self, *args):
        return self._told(self.file.seek, *args)


def extend(file_ids: Iterable[int], expires: datetime) -> set[int]:
    """Have the files go at `expires`, later or sooner than they would; the ids of those it
    did, which are the ones that hadn't gone. At a time that is now or past, they are gone."""
    with transaction.atomic():
        # In one order, so that two of these never wait for each other.
        locked = _kept().filter(pk__in=list(file_ids)).order_by("pk").select_for_update()
        changed = set(locked.values_list("pk", flat=True))
        if changed:
            PrivateFile.objects.filter(pk__in=changed).update(expires=expires)
            visits.ask(EXPIRE, expires)
    return changed


def delete(file_id: int) -> None:
    """Delete the file and its row now (nothing for an unknown id)."""
    found = PrivateFile.objects.filter(pk=file_id).first()
    if found is not None:
        _discard(found)


def delete_on_commit(file_ids: Iterable[int]) -> None:
    """Delete the files when the current transaction commits. From then on they have
    expired, so nobody opens one, and one that can't be deleted now goes with a sweep."""
    files = PrivateFile.objects.filter(pk__in=list(file_ids))
    if not files:
        return
    now = timezone.now()
    files.update(expires=now)
    visits.ask(EXPIRE, now + DELETE_AGAIN)  # not at once: the commit is deleting them itself
    transaction.on_commit(partial(_delete_all, current_tenant(), list(files)))


def _delete_all(tenant, files: list[PrivateFile]) -> None:
    with tenant_context(tenant):
        for found in files:
            _tried(found.area, partial(_discard, found))


def _tried(area: str, delete: Callable[[], bool | None]) -> bool:
    """Whether `delete` worked (False from it: there was nothing to delete). On an error
    the log says what kind of file it was and what kind of error, never which file: a path or an
    error's text may name a person."""
    try:
        return delete() is not False
    except Exception as error:
        logger.warning("private.delete_failed area=%s error=%s", area, type(error).__name__)
        return False


def _discard(found: PrivateFile) -> None:
    """The object first: when that fails, the row still says where it is."""
    _storage().delete(found.path)
    found.delete()


def expire(now: datetime | None = None) -> int:
    """Delete this website's files past their time, and the ones still unfinished after
    ORPHAN_AGE; how many. Files another run of this is at are left to it."""
    now = now or timezone.now()
    unfinished = Q(ready=False, created_at__lt=now - ORPHAN_AGE)
    over = PrivateFile.objects.filter(Q(expires__lte=now) | unfinished)
    ended = 0
    for file_id, area in list(over.values_list("pk", "area")):
        claimed = over.filter(pk=file_id).select_for_update(skip_locked=True)
        ended += _tried(area, partial(_discard_claimed, claimed))
    return ended


def _discard_claimed(claimed) -> bool:
    with transaction.atomic():
        found = claimed.first()  # none: extended meanwhile, or another run has it
        if found is not None:
            _discard(found)
    return found is not None


def expire_and_next() -> datetime | None:
    """`expire`, and when this website's next file is to go."""
    expire()
    unfinished = Min("created_at", filter=Q(ready=False))
    left = PrivateFile.objects.aggregate(expires=Min("expires"), unfinished=unfinished)
    times = [left["expires"], left["unfinished"] and left["unfinished"] + ORPHAN_AGE]
    return min((time for time in times if time is not None), default=None)


def sweep(now: datetime | None = None) -> int:
    """`expire`, then delete this website's objects without a row, older than ORPHAN_AGE,
    in the registered areas; how many files in all."""
    now = now or timezone.now()
    ended = expire(now)
    for area in sorted(_areas):
        stored = files_under(f"{media_prefix()}{area}/", _storage())
        old = (path for path, modified in stored if modified < now - ORPHAN_AGE)
        for paths in batched(old, _BATCH, strict=False):
            known = set(PrivateFile.objects.filter(path__in=paths).values_list("path", flat=True))
            for path in paths:
                if path not in known:
                    ended += _tried(area, partial(_storage().delete, path))
    return ended
