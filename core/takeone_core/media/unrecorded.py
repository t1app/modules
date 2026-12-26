"""Files without a record: the daily check of the public storage, the sweep `media.unrecorded`.

A website's folders `original_images/` and `images/` hold the originals and the renditions of
every pool, a shop's photos too, and nothing else. A file there that no row names is left over
from a worker that died between storing it and saving its row, or from a delete that the storage
refused.

**Many such files mean a wrong database, not rubbish**: a backup put back, or a staging server
on the production bucket. So the check stops, for the whole website, when more than a tenth of
one folder or more than MOST files have no row. In a folder of fewer than SMALL files a tenth says
nothing: there, one file is a lost one, and FEW are too many.

**In this release it only logs.** DELETES is the switch (docs/status.md), and it stays off around
a restore from a backup."""

import logging
from datetime import timedelta
from itertools import batched

from django.core.files.storage import default_storage
from django.utils import timezone

from .models import Media, MediaRendition
from .storage import files_under, media_prefix

logger = logging.getLogger("takeone.media")

DELETES = False
FOLDERS = ("original_images/", "images/")
OLD = timedelta(days=2)  # a row in an open transaction can't be seen
SHARE = 10  # one in so many files of a folder
SMALL, FEW = 20, 2
MOST = 50
NAMED = 3  # in the log
_BATCH = 500


def check() -> None:
    before = timezone.now() - OLD
    prefix = media_prefix()
    found: list[str] = []
    wrong = False
    for folder in FOLDERS:
        total, without = 0, []
        for batch in batched(files_under(prefix + folder), _BATCH, strict=False):
            total += len(batch)
            without += _without_a_row([name for name, stored in batch if stored < before])
        wrong = wrong or too_many(len(without), total)
        found += without
    if not found:
        return
    # A name is the key of a picture, with no word of the owner's in it.
    names = ", ".join(found[:NAMED])
    if wrong or len(found) > MOST:
        logger.error("media.unrecorded_stopped files=%s such as %s", len(found), names)
        return
    logger.warning("media.unrecorded files=%s such as %s", len(found), names)
    if DELETES:
        for name in found:
            _delete(name)


def too_many(without: int, total: int) -> bool:
    """Whether so many files without a row, of a folder's `total`, mean a wrong database."""
    return without >= FEW if total < SMALL else without * SHARE > total


def _without_a_row(names: list[str]) -> list[str]:
    """Those that no row of any pool names, whichever folder they are in."""
    known: set[str] = set()
    for model in (Media, MediaRendition):
        known |= set(model.objects.filter(file__in=names).values_list("file", flat=True))
    return [name for name in names if name not in known]


def _delete(name: str) -> None:
    try:
        if _without_a_row([name]):  # the last look
            default_storage.delete(name)
    except Exception as error:  # the others go, and this one tomorrow
        logger.warning("media.unrecorded_not_deleted error=%s", type(error).__name__)
