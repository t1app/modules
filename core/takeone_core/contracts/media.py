"""A module's photos. An image comes to a module as a media key: from a form of the panel
(`POST …/photos`) or from the chat. Until an item takes it, it is staged, and deleted after a
day. A module that stores photos has a media pool of its own
(`takeone_core.media.limits.register_pool`) and takes over with `adopt` what its item names.
What the public sees of a photo is `public_photo`.

The second half is the website's own image library: the pictures its pages name by key. These
functions check no right: whoever offers them does (`Use.in_live_version` says whether a change
would show on the live website). They refuse with `takeone_core.refusals.Refused`.

They know nothing of a reply that is running. A picture it has put into the library is named by
no version until the reply is saved, so it reads as unused here. Whoever offers `delete_picture`,
`bring_back_picture` (its `other_id` too) or `replace_picture` keeps such pictures from it."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from takeone_core.media.models import Media


def adopt(keys: Iterable[str], pool: str) -> "list[Media]":
    """The images `keys`, now in the module's `pool`: staged ones are moved there, and one
    that is there already is answered as it is (items may share an image). In the order of
    `keys`, each once.

    All or none. Refused with `invalid` for a key that names no staged image of this website
    and none of `pool`, and with `allowance` when the pool has no room for the new ones (its
    rule's `full_message`). Call it in the transaction that saves the item, once the item's
    row is locked: it takes the website's upload lock when an image has to move, and holds it
    until that transaction ends."""
    from takeone_core.media import staging

    return staging.adopt(keys, pool)


def public_photo(media: "Media", *, alt: str = "", origin: str) -> dict:
    """A photo as every public answer of a module gives it: `url` (a good default size) and
    `srcset`, whole addresses on the website's own host, with `width`, `height`, `alt` and
    `focal`. So any `<img src srcset>` shows it, and the kit's `<Image photo={…}>` too.

    `origin` is the host the answer is for, without a last slash: in an endpoint
    `takeone_core.themes.fillers.request_origin(request)`, in a page's filler
    `takeone_core.themes.fillers.origin()`. Never keep an answer for another host: a website
    is on its take.one address and on its own domain, and its policy loads images only from
    the one the page is on."""
    from takeone_core.media import serve

    return serve.public_photo(media, alt=alt, origin=origin)


# --- the website's image library -----------------------------------------------------------

# "live": the live website uses it. "newest": only the newest version does, or one that is
# still being built. "older": only older versions name it. "none": no version does.
Where = Literal["live", "newest", "older", "none"]

# How long a picture that no version names stays: since it was added, when none ever did, and
# since another took its place or the last version stopped naming it. A daily clean-up deletes it
# then (media.library.clean_up). A picture that was there before the clean-up existed counts from
# its first run.
ADDED_KEPT = timedelta(days=7)
UNUSED_KEPT = timedelta(days=30)


@dataclass(frozen=True)
class Use:
    """Where a picture is used. The page names are for the owner ("Home", "every product
    page"), as the pages were built. They can be empty while the picture is in use: a page may
    show it only after a click, or the version isn't built yet. So decide by the other three."""

    where: Where
    live_pages: tuple[str, ...]
    newest_pages: tuple[str, ...]
    in_live_version: bool  # the version that is live names it, perhaps only on a draft page
    in_newest_version: bool  # a new size or description needs a new version to show


@dataclass(frozen=True)
class Picture:
    """A picture of the library. `id` is its key without the "m/".

    A key can show another picture later (`replace_picture`). Who remembers a key for a file
    keeps the `file_hash` the picture had then beside it: while `picture(id).file_hash` is
    still the same, the key shows that file; else, or when the picture is gone, store the file
    again. Take the hash from here, not from the file as it was sent, which is cleaned before
    it is stored. Turning a picture changes it too; its description and focal point don't."""

    id: str
    key: str
    url: str  # an address that shows it in the panel
    description: str
    width: int
    height: int
    size: int  # bytes
    file_hash: str  # names what the picture shows
    added: datetime
    unused_since: datetime | None
    goes: datetime | None  # when it goes if no version names it by then; None: it is used
    former_of: str  # the id of the picture that took its place, for `bring_back_picture`; or ""
    use: Use


def pictures(
    *, q: str = "", use: Collection[Where] | None = None, page: int = 1, per_page: int = 50
) -> tuple[list[Picture], int]:
    """A page of the library, newest first, and how many there are in all: those with `q` in
    their description and, with `use`, those used in one of these ways."""
    from takeone_core.media import library

    return library.pictures(q=q, use=use, page=page, per_page=per_page)


def picture(id: str) -> Picture:
    """One picture. Refused: `not_found`."""
    from takeone_core.media import library

    return library.picture(id)


def used_on(id: str) -> Use:
    """Where a picture is used now. Refused: `not_found`."""
    from takeone_core.media import library

    return library.used_on(id)


def add_picture(key: str, description: str = "") -> Picture:
    """Take the picture `key`, which waits in the pool of the panel's forms, into the library.
    Refused: `invalid` (any other key, or a description that isn't one line of at most 255
    characters), `allowance` (the upload window or the library's quota)."""
    from takeone_core.media import library

    return library.add_picture(key, description)


def describe_picture(id: str, description: str) -> Picture:
    """Change its description. The pages show it from the next build and Deploy on. Refused:
    `not_found`, `invalid`."""
    from takeone_core.media import library

    return library.describe_picture(id, description)


def replace_picture(id: str, photo: str, *, may_change_live: bool) -> Picture:
    """Show the photo `photo`, a key that waits in the pool of the panel's forms, in the place of
    a picture: under the same key, at once and wherever it hangs. The old picture stays in the
    library under the key `photo`, unused, described "Before 23 December: ...". No quota applies.

    `may_change_live`: whether the caller may change the live website. It is checked while
    nothing can be deployed. Refused: `live` (it may not, and the live version names the
    picture), `already_there` (the photo is in the library: the same request came twice, and the
    first has worked), `not_found`, `invalid`."""
    from takeone_core.media import library

    return library.replace_picture(id, photo, may_change_live=may_change_live)


def bring_back_picture(id: str, other_id: str, *, may_change_live: bool) -> Picture:
    """Show the library picture `other_id` in the place of the picture `id`: the way back after
    `replace_picture`. No version may name `other_id`, or it would change there as well. The two
    trade places, so the same call again undoes it. `Picture.former_of` of `other_id` says where
    it was: it is still there after this, so a second look brings the other one back.

    Refused: `live` (as for `replace_picture`), `not_found` (either), `invalid`."""
    from takeone_core.media import library

    return library.bring_back_picture(id, other_id, may_change_live=may_change_live)


def delete_picture(id: str) -> None:
    """Delete a picture no version of the website names. Refused: `in_use` (the live website or
    the newest version uses it; the message names the pages), `only_older` (only older versions
    name it: `delete_picture_anyway`), `not_found`."""
    from takeone_core.media import library

    library.delete_picture(id, older_versions_too=False)


def delete_picture_anyway(id: str) -> None:
    """Delete a picture also when older versions name it: they show a gap there when they are
    restored. Refused: `in_use`, `not_found`."""
    from takeone_core.media import library

    library.delete_picture(id, older_versions_too=True)
