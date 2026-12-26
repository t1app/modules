"""The website's image library: the pictures of the pool `general`, which its pages name by
their key. Everybody reaches it through takeone_core.contracts.media.

**Where a picture is used** has two sources. The pages (themes.pictures: those of the live output
as visitors get them, those of the newest version by their code) are named for the owner. What a
version's files name (`SiteVersion.named`) also finds a picture that a page shows only after a
click. So the pages say where a picture is, and both together say whether it may go.

**Order of the locks:** the site's row (themes.files.lock_site: no version is saved and nothing
deployed meanwhile), a version's row, the pictures' rows by id, the upload lock. A caller may be
in a transaction already (content.once), so nothing here locks a version without the site.

**After the commit** nothing fails the request, since what it asked for is done: every hook is
robust (Django logs its error), and the edge and the modules are told before a file is deleted.

**What goes by itself** is decided in one place, `_leaves`, which the daily `clean_up` and the
date in Admin both ask. A picture goes only when no version names it, however old that version
is, and no live page shows it; and nothing goes while a reply is at work on the
website, since it may use any of them. All of that is asked again under the site's lock just
before the pictures are deleted, a small group at a time.
"""

import logging
from collections.abc import Callable, Collection, Iterable
from datetime import datetime
from functools import cached_property, partial
from itertools import batched

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from takeone_core.cache import forget
from takeone_core.contracts.media import ADDED_KEPT, UNUSED_KEPT, Picture, Use, Where
from takeone_core.contracts.modules import media_changed
from takeone_core.contracts.platform import held_pictures, work_in_progress
from takeone_core.refusals import Refused
from takeone_core.rows import page_at
from takeone_core.text import is_one_line
from takeone_core.themes import files as version_files
from takeone_core.themes.models import SiteTheme, SiteVersion
from takeone_core.themes.pictures import Read, Shown, named_by_pages, shown_live

from . import limits
from .images import DISPLAY_SPEC, KEY_IN_TEXT_RE, KEY_RE, image_tag
from .limits import FORMS, GENERAL, UploadLimited
from .models import Media

logger = logging.getLogger("takeone.media")

GROUP = 20  # pictures the clean-up deletes in one transaction, which holds the site's lock
DESCRIPTION_MAX = 255  # Media.alt

NO_PICTURE = "There is no such image in this website's images."
NOT_WAITING = "This isn't a new photo of a form. Choose the picture again."
NOT_A_REPLACEMENT = "Choose the new picture again: this one can't take its place."
ALREADY_THERE = (
    "This photo is one of the website's images already. If you have just put it in a picture's "
    "place, that has worked."
)
REPLACEMENT_USED = (
    "The website uses that picture somewhere else, so it can't take this one's place. "
    "Upload it as a new photo instead."
)
LIVE = (
    "The live website uses this picture, and replacing it would change the live website "
    "without Deploy."
)
DESCRIPTION_WRONG = f"A description is one line of at most {DESCRIPTION_MAX} characters."
USED_LIVE = (
    "The live website uses this picture{pages}. Take it off there and deploy, then delete it."
)
USED_NEWEST = (
    "The newest version of the website uses this picture{pages}. Take it off there, then delete it."
)
USED_OLDER = (
    "An older version of the website uses this picture. Without it, that version has a gap "
    "there if you restore it."
)

# What describes the picture itself, so it goes with the file when two rows swap theirs. The
# key and the description (`alt`) stay: they belong to the place on the website.
OF_THE_FILE = (
    "title",
    "width",
    "height",
    "mime",
    "file_size",
    "file_hash",
    "focal_x",
    "focal_y",
)


# --- where a picture is used ---------------------------------------------------------------


class _Uses:
    """Where the website's pictures are used, as the versions are now. Read once per object.

    `before`: another one, whose live pages needn't be read again. `site_locked`: whether the
    caller holds the site's lock."""

    def __init__(self, before: "_Uses | None" = None, *, site_locked: bool = False):
        self._read: Read = before._read if before else {}
        self._site_locked = site_locked
        site = SiteTheme.objects.select_related("published_version").first()
        self.live = site.published_version if site else None
        self.newest = SiteVersion.latest(site) if site else None
        if self.newest == self.live:
            self.newest = self.live  # one object: its files are read once

    @cached_property
    def live_pages(self) -> Shown:
        if self.live is None:
            return {}
        return shown_live(self.live, self._read, site_locked=self._site_locked)

    @cached_property
    def only_on_live_drafts(self) -> set[str]:
        """What the live version has on drafts alone, which its live website leaves out."""
        if self.live is None:
            return set()
        published = named_by_pages(self.live, drafts=False)
        return named_by_pages(self.live).keys() - published.keys() - self.live_pages.keys()

    @cached_property
    def newest_pages(self) -> Shown:
        return named_by_pages(self.newest) if self.newest else {}

    @cached_property
    def live_named(self) -> set[str]:
        return set(self.live.named) if self.live else set()

    @cached_property
    def newest_named(self) -> set[str]:
        return set(self.newest.named) if self.newest else set()

    @cached_property
    def ever_named(self) -> set[str]:
        return _named_by_any()

    def read_pages(self) -> "_Uses":
        """Read the live pages now. The first time after a deploy that can take a second, so a
        change reads them before it takes the site's lock, and hands them on as `before`."""
        _ = self.live_pages
        return self

    def of(self, key: str) -> Use:
        in_live = key in self.live_named or key in self.live_pages
        in_newest = key in self.newest_named or key in self.newest_pages
        # Named by the live version but on none of its live pages: a page may show it after a
        # click, so it counts as live, unless only its drafts name it.
        a_draft = in_newest and key in self.only_on_live_drafts
        where: Where
        if in_live and not a_draft:
            where = "live"
        elif in_newest:
            where = "newest"
        else:
            where = "older" if key in self.ever_named else "none"
        return Use(
            where=where,
            live_pages=tuple(self.live_pages.get(key, ())),
            newest_pages=tuple(self.newest_pages.get(key, ())),
            in_live_version=in_live,
            in_newest_version=in_newest,
        )


def _named_by_any() -> set[str]:
    return {key for keys in SiteVersion.objects.values_list("named", flat=True) for key in keys}


def used_on(id: str) -> Use:
    """contracts.media.used_on."""
    return _Uses().of(_found(id).key)


# --- reading -------------------------------------------------------------------------------


def _library():
    return Media.objects.filter(pool=GENERAL)


def _key(id: str) -> str:
    key = f"m/{id}"
    if not KEY_RE.fullmatch(key):
        raise Refused("not_found", NO_PICTURE)
    return key


def _found(id: str) -> Media:
    media = _library().filter(key=_key(id)).first()
    if media is None:
        raise Refused("not_found", NO_PICTURE)
    return media


def _address(media: Media) -> str:
    """The display size when that was made, else the original: reading makes nothing."""
    made = [each for each in media.renditions.all() if each.spec == DISPLAY_SPEC]
    return made[0].url if made else media.file.url


def _leaves(media: Media, now: datetime) -> datetime:
    """When an unused picture's time is over. The mark comes first: the former picture of a
    replace has one. Without a mark, a picture that a version may have named gets one at the
    next clean-up, so its time counts from now."""
    if media.unused_since is not None:
        return media.unused_since + UNUSED_KEPT
    if media.never_named:
        return media.created_at + ADDED_KEPT
    return now + UNUSED_KEPT


def _goes(media: Media, use: Use) -> datetime | None:
    if use.where != "none":
        return None
    now = timezone.now()
    return max(_leaves(media, now), now)  # past its time, it goes with the next clean-up


def _picture(media: Media, uses: _Uses) -> Picture:
    use = uses.of(media.key)
    return Picture(
        id=media.stem,
        key=media.key,
        url=_address(media),
        description=media.alt,
        width=media.width,
        height=media.height,
        size=media.file_size or 0,
        file_hash=media.file_hash,
        added=media.created_at,
        unused_since=media.unused_since,
        goes=_goes(media, use),
        former_of=media.former_of,
        use=use,
    )


def pictures(
    *, q: str, use: Collection[Where] | None, page: int, per_page: int
) -> tuple[list[Picture], int]:
    """contracts.media.pictures."""
    found = _library().order_by("-created_at", "-pk")
    if q := q.strip():
        found = found.filter(alt__icontains=q)
    uses = _Uses()
    if use is not None:
        keys = found.values_list("pk", "key")
        found = found.filter(pk__in=[pk for pk, key in keys if uses.of(key).where in use])
    rows = found.prefetch_related("renditions")[page_at(page, per_page).rows]
    return [_picture(media, uses) for media in rows], found.count()


def picture(id: str) -> Picture:
    """contracts.media.picture."""
    return _picture(_found(id), _Uses())


# --- changing ------------------------------------------------------------------------------


def _checked(description: str) -> str:
    description = description.strip()
    if len(description) > DESCRIPTION_MAX or not is_one_line(description):
        raise Refused("invalid", DESCRIPTION_WRONG, {"description": DESCRIPTION_WRONG})
    return description


def _locked(*keys: str) -> dict[str, Media]:
    """The rows of these keys, whatever their pool, locked in the order every path uses."""
    rows = Media.objects.filter(key__in=keys).order_by("pk").select_for_update()
    return {media.key: media for media in rows}


def add_picture(key: str, description: str) -> Picture:
    """contracts.media.add_picture."""
    description = _checked(description)
    with transaction.atomic():
        media = _locked(key).get(key)
        if media is None or media.pool != FORMS:
            raise Refused("invalid", NOT_WAITING)
        limits.lock()  # the count of the window and the quota, and the move, are one step
        try:
            limits.check_upload(media.file_size or 0, GENERAL)
        except UploadLimited as full:
            raise Refused("allowance", full.user_message) from None
        media.pool, media.alt = GENERAL, description
        # Added now: a picture that waited in the form for longer than the upload window
        # would otherwise not count in it.
        media.created_at = timezone.now()
        media.never_named = True
        media.save(update_fields=["pool", "alt", "created_at", "never_named"])
    return _picture(media, _Uses())


def describe_picture(id: str, description: str) -> Picture:
    """contracts.media.describe_picture."""
    description = _checked(description)
    # One statement: a full save could write back a file that a replace has just swapped.
    if not _library().filter(key=_key(id)).update(alt=description):
        raise Refused("not_found", NO_PICTURE)
    return picture(id)


def _before(description: str) -> str:
    """What the old picture is called once another took its place."""
    today = timezone.localdate()
    before = f"Before {today.day} {today:%B}"
    return (f"{before}: {description}" if description else before)[:DESCRIPTION_MAX]


def replace_picture(id: str, photo: str, *, may_change_live: bool) -> Picture:
    """contracts.media.replace_picture."""

    def check(other: Media | None) -> None:
        # Not swapped back when the same request comes twice.
        if other is not None and other.pool == GENERAL:
            raise Refused("already_there", ALREADY_THERE)
        if other is None or other.pool != FORMS:
            raise Refused("invalid", NOT_A_REPLACEMENT)

    return _swap(_key(id), photo, check, may_change_live)


def bring_back_picture(id: str, other_id: str, *, may_change_live: bool) -> Picture:
    """contracts.media.bring_back_picture."""

    def check(other: Media | None) -> None:
        if other is None or other.pool != GENERAL:
            raise Refused("not_found", NO_PICTURE)

    key, other_key = _key(id), _key(other_id)
    if key == other_key:
        raise Refused("invalid", NOT_A_REPLACEMENT)
    return _swap(key, other_key, check, may_change_live)


def _swap(
    key: str, other_key: str, check: Callable[[Media | None], None], may_change_live: bool
) -> Picture:
    """The picture `key` and the one that takes its place, which `check` may refuse, exchange
    their files; no file is copied or deleted. A rendition that is being made from either file
    finds, under the row's lock, that the row has another one now, and is made again
    (RenditionSource.create_rendition)."""
    before = _Uses().read_pages()
    with transaction.atomic():
        version_files.lock_site()
        uses = _Uses(before, site_locked=True).read_pages()
        rows = _locked(key, other_key)
        media, other = rows.get(key), rows.get(other_key)
        if media is None or media.pool != GENERAL:
            raise Refused("not_found", NO_PICTURE)
        check(other)
        use = uses.of(key)
        if use.in_live_version and not may_change_live:
            raise Refused("live", LIVE)
        if uses.of(other_key).where != "none":  # it would change there as well
            raise Refused("invalid", REPLACEMENT_USED)

        media.file, other.file = other.file.name, media.file.name
        for name in OF_THE_FILE:
            mine, others = getattr(media, name), getattr(other, name)
            setattr(media, name, others)
            setattr(other, name, mine)
        now = timezone.now()
        other.pool, other.alt, other.unused_since = GENERAL, _before(media.alt), now
        # `media` itself no longer has what another place may have shown before.
        media.former_of, other.former_of = "", media.stem
        # An unused picture counts its days from now: what it shows is new.
        media.unused_since = now if use.where == "none" else None
        media.never_named = other.never_named = False
        forget([image_tag(key), image_tag(other_key)], twice=True)
        transaction.on_commit(lambda: media_changed.send(sender=Media, key=key), robust=True)
        changed = ["pool", "alt", "unused_since", "never_named", "former_of"]
        for each in (media, other):
            each.save(update_fields=["file", *OF_THE_FILE, *changed])
            each.drop_renditions()
        for each in (media, other):  # so that a list shows small pictures again
            transaction.on_commit(partial(each.get_rendition, DISPLAY_SPEC), robust=True)
    return _picture(media, uses)


def delete_picture(id: str, *, older_versions_too: bool) -> None:
    """contracts.media.delete_picture and delete_picture_anyway."""
    key = _found(id).key
    before = _Uses().read_pages()
    with transaction.atomic():
        # A version that is being saved commits first and is seen here, or waits and is saved
        # once the picture is gone.
        version_files.lock_site()
        uses = _Uses(before, site_locked=True).read_pages()
        media = _locked(key).get(key)
        if media is None or media.pool != GENERAL:
            raise Refused("not_found", NO_PICTURE)
        use = uses.of(key)
        if use.in_live_version:
            raise Refused("in_use", USED_LIVE.format(pages=_on(use.live_pages)))
        if use.in_newest_version:
            raise Refused("in_use", USED_NEWEST.format(pages=_on(use.newest_pages)))
        if use.where == "older" and not older_versions_too:
            raise Refused("only_older", USED_OLDER)
        forget([image_tag(key)], twice=True)
        _delete(media)


def _delete(media: Media) -> None:
    """In the transaction that has found, under the site's lock, that it may go."""
    _library().filter(former_of=media.stem).update(former_of="")
    media.delete()  # its files go with it once this commits (media.signals)


def _on(pages: tuple[str, ...]) -> str:
    return f" ({', '.join(pages)})" if pages else ""


# --- the daily clean-up --------------------------------------------------------------------


def note_named(texts: Iterable[str]) -> set[str]:
    """A version with these texts is being saved, under the site's lock: its pictures aren't
    attempts any more, however soon that version goes. Their keys."""
    keys = {key for text in texts for key in KEY_IN_TEXT_RE.findall(text)}
    _library().filter(key__in=keys, never_named=True).update(never_named=False)
    return keys


def clean_up() -> None:
    """The sweep `media.unused`: note which of the current website's pictures no version names,
    and delete those whose time is over (`_leaves`), unless a reply is at work. The edge is told
    of all of them at once."""
    if not _library().exists():
        return
    uses = _Uses().read_pages()
    unused = _mark(uses)
    now = timezone.now()
    over = [media.key for media in _library().filter(pk__in=unused) if _leaves(media, now) <= now]
    deleted: list[str] = []
    try:
        for keys in batched(over, GROUP, strict=False):
            deleted += _delete_group(keys, uses)
    finally:
        if deleted:
            logger.info("media.unused_deleted pictures=%s", len(deleted))
            forget([image_tag(key) for key in deleted], twice=True)


def _mark(before: _Uses) -> list[int]:
    """Mark the unused pictures that need a mark, and take it from those named again. The ids
    of the unused ones that no running reply holds."""
    with transaction.atomic():
        version_files.lock_site()
        uses = _Uses(before, site_locked=True).read_pages()
        held = held_pictures()
        used, unused = [], []
        for media in _library().only("pk", "key"):
            if uses.of(media.key).where != "none":
                used.append(media.pk)
            elif media.stem not in held:
                unused.append(media.pk)
        noted = Q(unused_since__isnull=False) | Q(never_named=True)
        _library().filter(noted, pk__in=used).update(unused_since=None, never_named=False)
        _library().filter(pk__in=unused, unused_since=None, never_named=False).update(
            unused_since=timezone.now()
        )
    return unused


def _delete_group(keys: Collection[str], before: _Uses) -> list[str]:
    """The last look at these pictures, and the delete; the keys of those that went. A version
    that is being saved commits first and is seen, or waits; a reply that waits finds the picture
    gone when it saves, and says so."""
    deleted = []
    with transaction.atomic():
        version_files.lock_site()
        if work_in_progress():
            return []
        uses = _Uses(before, site_locked=True).read_pages()
        now = timezone.now()
        for media in _locked(*keys).values():
            if media.pool != GENERAL or uses.of(media.key).where != "none":
                continue
            if _leaves(media, now) > now:
                continue
            # One that can't be deleted is tried again tomorrow, and the others go.
            try:
                with transaction.atomic():
                    _delete(media)
            except Exception as error:
                logger.warning("media.not_deleted key=%s error=%s", media.key, type(error).__name__)
            else:
                deleted.append(media.key)
    return deleted
