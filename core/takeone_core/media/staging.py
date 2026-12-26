"""Images on their way to a module, in two pools (media.limits.UNTAKEN): the chat's in
`staging` (the platform's `files_to_library`), and in `forms` each photo of a form of the panel
that isn't saved yet (takeone_core.content.photos). A module takes them over as it saves its item
(`adopt`, which modules call as takeone_core.contracts.media.adopt). What no module took is
deleted: the chat's when its turn ends (`delete_staged`), all of it after KEEP (`purge`,
hourly)."""

from collections.abc import Iterable
from datetime import timedelta

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from takeone_core.refusals import Refused

from . import limits
from .limits import UNTAKEN, UploadLimited
from .models import Media

KEEP = timedelta(hours=24)

NOT_YOURS = "A photo key isn't one of this website's photos."


def _locked(found: QuerySet) -> QuerySet:
    """The rows locked in one order, so that two that lock the same ones never wait for each
    other."""
    return found.order_by("pk").select_for_update()


def adopt(keys: Iterable[str], pool: str) -> list[Media]:
    """contracts.media.adopt."""
    keys = list(dict.fromkeys(keys))
    if not keys:
        return []
    with transaction.atomic():
        # Held, so a concurrent change of the same image waits for this one.
        rows = _locked(Media.objects.filter(key__in=keys))
        found = {m.key: m for m in rows}
        if any(key not in found or found[key].pool not in (*UNTAKEN, pool) for key in keys):
            raise Refused("invalid", NOT_YOURS)
        media = [found[key] for key in keys]
        staged = [m for m in media if m.pool != pool]
        if staged:
            limits.lock()  # the allowance's count and the move are one step
            size = sum(m.file_size if m.file_size is not None else m.file.size for m in staged)
            try:
                limits.check_upload(size, pool)
            except UploadLimited as full:
                raise Refused("allowance", full.user_message) from None
            Media.objects.filter(pk__in=[m.pk for m in staged]).update(pool=pool)
            for m in staged:
                m.pool = pool
    return media


def _staged_ids(found: QuerySet) -> list[int]:
    """The ids of the media `found` that no module took yet, their rows locked until
    the transaction ends: a module adopting one (its pool changed) waits, then finds it
    either still staged (and kept) or gone."""
    return list(_locked(found.filter(pool__in=UNTAKEN)).values_list("pk", flat=True))


def delete_staged(found: QuerySet) -> int:
    """Delete the media `found` that are still in one of the two pools when deleted, never
    one a module adopted meanwhile: the rows are locked first, and the delete checks the
    pool again. Their storage objects go once that commits (media's post_delete), only
    for rows actually deleted. How many."""
    with transaction.atomic():
        ids = _staged_ids(found)
        deleted = Media.objects.filter(pk__in=ids, pool__in=UNTAKEN).delete()[1]
    return deleted.get(Media._meta.label, 0)


def purge() -> None:
    """The sweep `media.staged`: delete what nobody adopted within KEEP."""
    delete_staged(Media.objects.filter(created_at__lt=timezone.now() - KEEP))
