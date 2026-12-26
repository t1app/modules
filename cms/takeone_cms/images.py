"""The website's images as the owner manages them, the CMS's service: every door goes through
these functions. The pictures are core's library (takeone_core.contracts.media); here is who may
do what, and what a change means for the website.

**A picture of the live website changes only by a person's own hand.** Another picture in its
place shows to visitors at once, without Deploy. So it takes `cms.images.replace`, which no key
gets, and the AI is refused although it has the rights of the person it works for.

**What is built into a page follows with a new version:** a picture's description, its size and
the point it is cropped around. A change of a picture that the newest version names therefore
saves a version, which is built and waits for Deploy.

**The site's lock comes first,** before a picture's row: a change here may save a version, and
whoever saves one holds that lock before anything else.
"""

from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from django.db import transaction
from takeone_core.capabilities import Actor, require
from takeone_core.contracts import media
from takeone_core.contracts.media import Picture, Where
from takeone_core.contracts.platform import change_site, held_pictures
from takeone_core.refusals import Refused
from takeone_core.themes.models import InvalidProject, SiteTheme, SiteVersion

VIEW = "cms.images.view"
EDIT = "cms.images.edit"
REPLACE = "cms.images.replace"

REPLACED = "Photo replaced"  # the labels of the versions
DESCRIBED = "Photo description changed"

OTHER_WAY = "Instead, add a new picture and change the page to show it: that waits for Deploy."
DELETE_ANYWAY = 'If that is fine, use "Delete anyway".'
HELD = "The AI is working with this picture. Try again when its reply has ended."
NOT_FORMER = "This picture didn't make room for another one, so it has no place to go back to."
SEEN = "Visitors see the new picture now."
SEEN_AND_DEPLOY = f"{SEEN} Deploy to update its description and crop."
SEEN_LATER = "Visitors see the new picture after the next Deploy."
DESCRIBED_LATER = "Visitors get the new description after the next Deploy."


@dataclass(frozen=True)
class Changed:
    """`version`: the number of the website's version that was made, if one was."""

    picture: Picture
    notice: str = ""
    version: int | None = None


def list_images(
    actor: Actor, *, q: str = "", use: Collection[Where] | None = None, page: int, per_page: int
) -> tuple[list[Picture], int]:
    require(actor, VIEW)
    return media.pictures(q=q, use=use, page=page, per_page=per_page)


def get_image(actor: Actor, id: str) -> Picture:
    require(actor, VIEW)
    return media.picture(id)


def add_image(actor: Actor, photo: str, description: str) -> Picture:
    """`photo`: the key of a picture that waits in the pool of the panel's forms."""
    require(actor, EDIT)
    return media.add_picture(photo, description)


def change_image(
    actor: Actor, id: str, *, photo: str | None, description: str | None, context=None
) -> Changed:
    """Another picture in its place (`photo`, as for `add_image`), another description, or
    both, as one version of the website at most."""
    require(actor, EDIT)
    with transaction.atomic():
        _lock_site()
        if photo is not None:
            _refuse_held(id)
            # Before the description: the picture that goes is called after the one it had.
            with _the_other_way():
                media.replace_picture(id, photo, may_change_live=_may_change_live(actor))
        before = media.picture(id)
        described = description is not None and description.strip() != before.description
        if described:
            media.describe_picture(id, description)
        if photo is not None:
            return _replaced(actor, id, context)
        version = None
        if described and before.use.in_newest_version:
            version = _new_version(DESCRIBED, actor, context)
        return Changed(media.picture(id), DESCRIBED_LATER if version else "", version)


def bring_back(actor: Actor, id: str, *, context=None) -> Changed:
    """The former picture `id` back in its place. The one that is there now takes this one's
    id, so the same again undoes it. `Changed.picture`: the place, with what it shows now."""
    require(actor, EDIT)
    with transaction.atomic():
        _lock_site()
        place = media.picture(id).former_of
        if not place:
            raise Refused("invalid", NOT_FORMER)
        _refuse_held(id, place)
        with _the_other_way():
            media.bring_back_picture(place, id, may_change_live=_may_change_live(actor))
        return _replaced(actor, place, context)


def delete_image(actor: Actor, id: str, *, older_versions_too: bool = False) -> None:
    """Refused while the website uses it. One that only older versions name goes with
    `older_versions_too`."""
    require(actor, EDIT)
    with transaction.atomic():
        _lock_site()
        _refuse_held(id)
        if older_versions_too:
            media.delete_picture_anyway(id)
            return
        try:
            media.delete_picture(id)
        except Refused as refused:
            if refused.code == "only_older":
                raise Refused(refused.code, f"{refused.message} {DELETE_ANYWAY}") from None
            raise


def _lock_site() -> None:
    """No version is saved and nothing deployed from here on."""
    SiteTheme.objects.select_for_update().get(pk=SiteTheme.current().pk)


def _refuse_held(*ids: str) -> None:
    """One that a running reply has put into the library, for the version it will save."""
    if not held_pictures().isdisjoint(ids):
        raise Refused("held", HELD)


def _may_change_live(actor: Actor) -> bool:
    return actor.kind == "person" and REPLACE in actor.capabilities


@contextmanager
def _the_other_way() -> Iterator[None]:
    """Who may not change the live website is told what they can do."""
    try:
        yield
    except Refused as refused:
        if refused.code != "live":
            raise
        message = f"{refused.message} {OTHER_WAY}"
        raise Refused(refused.code, message, {"picture": message}) from None


def _replaced(actor: Actor, id: str, context) -> Changed:
    """After another picture took the place `id`: the version, and what visitors see."""
    picture = media.picture(id)
    use = picture.use
    version = _new_version(REPLACED, actor, context) if use.in_newest_version else None
    notice = ""
    if use.where == "live":
        notice = SEEN_AND_DEPLOY if version else SEEN
    elif use.where == "newest":
        notice = SEEN_LATER
    return Changed(picture, notice, version)


def _new_version(label: str, actor: Actor, context) -> int | None:
    """The newest files once more, to be built with what the pictures are now. None when they
    no longer pass the project's checks: the picture has changed all the same."""
    files = SiteVersion.latest(SiteTheme.current()).files
    try:
        with transaction.atomic():
            return change_site(files, label, actor, context=context)
    except InvalidProject:
        return None
