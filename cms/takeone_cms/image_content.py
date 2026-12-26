"""What the owner manages of the website's images, in the panel and through the API
(takeone_core.contracts.content). The rules are in images.py."""

from django.utils import timezone
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.content import (
    Action,
    Can,
    Choice,
    Column,
    ContentType,
    Done,
    Field,
    Filter,
    ListQuery,
    Saved,
)
from takeone_core.contracts.media import Picture
from takeone_core.refusals import Refused
from takeone_core.text import human_size

from . import images
from .images import EDIT, VIEW

NO_PICTURE = "An image needs its picture. Choose another one, or delete the image."
USED_STAY = "Those that are in use stay."
TRADED = "The two have traded places: here is now the picture that was there."

USES = (
    Choice("live", "On the live website", "good"),
    Choice("newest", "Only in the newest version", "info"),
    Choice("older", "Only in older versions"),
    Choice("none", "Not used"),
)
FORMER = Choice("replaced", "Replaced")  # not used either: another one took its place


def _shown(picture: Picture) -> dict:
    where = picture.use.where
    return {
        "id": picture.id,
        "description": picture.description,
        "use": FORMER.value if where == "none" and picture.former_of else where,
        "measures": f"{picture.width} × {picture.height}",
        "size": human_size(picture.size),
        "added": picture.added.isoformat(),
    }


def _listed(picture: Picture) -> dict:
    return _shown(picture) | {"photo": picture.url}


def _whole(picture: Picture) -> dict:
    return _shown(picture) | {
        "picture": [{"media": picture.key, "url": picture.url, "alt": "", "for": None}],
        "live_pages": list(picture.use.live_pages),
        "newest_pages": list(picture.use.newest_pages),
        "goes": timezone.localdate(picture.goes).isoformat() if picture.goes else None,
    }


def _list(actor: Actor, query: ListQuery) -> tuple[list[dict], int]:
    use = [query.filters["use"]] if "use" in query.filters else None
    found, total = images.list_images(
        actor, q=query.q, use=use, page=query.page, per_page=query.per_page
    )
    return [_listed(picture) for picture in found], total


def _get(actor: Actor, id: str) -> dict:
    return _whole(images.get_image(actor, id))


def _add(actor: Actor, values: dict) -> Saved:
    require(actor, EDIT)
    [photo] = values["picture"]
    return Saved(_whole(images.add_image(actor, photo["media"], values["description"])))


def _edit(actor: Actor, id: str, changes: dict, *, context=None) -> Saved:
    changed = images.change_image(
        actor,
        id,
        photo=_new_photo(f"m/{id}", changes.get("picture")),
        description=changes.get("description"),
        context=context,
    )
    return Saved(_whole(changed.picture), changed.notice, changed.version)


def _new_photo(key: str, change: dict | None) -> str | None:
    """The photo that takes the place of the picture `key`, as a change of the field `picture`
    names it, whether that also removes the old one or not: there is only one."""
    if change is None:
        return None
    new = [photo["media"] for photo in change["set"] if photo["media"] != key]
    if not new and key in change["remove"]:
        raise Refused("invalid", NO_PICTURE, {"picture": NO_PICTURE})
    return new[0] if new else None


def _delete(actor: Actor, ids: list[str]) -> Done:
    """Those that nothing uses; one alone that is used is refused in words."""
    if len(ids) == 1:
        images.delete_image(actor, ids[0])
        return Done(1)
    count, notice = 0, ""
    for id in ids:
        try:
            images.delete_image(actor, id)
            count += 1
        except Refused as refused:
            if refused.code != "not_found":
                notice = USED_STAY
    return Done(count, notice)


def _delete_anyway(actor: Actor, ids: list[str]) -> Done:
    images.delete_image(actor, ids[0], older_versions_too=True)
    return Done(1)


def _bring_back(actor: Actor, ids: list[str], *, context=None) -> Done:
    changed = images.bring_back(actor, ids[0], context=context)
    return Done(1, f"{TRADED} {changed.notice}".strip(), changed.version)


IMAGES = ContentType(
    key="images",
    one="image",
    many="Images",
    title_field="description",
    table="images",
    note="The pictures of your website's own pages. A module's photos, such as a product's, are "
    "with what they belong to.",
    empty="No images yet. The pictures on your website's pages will be here.",
    search=True,
    fields=(
        Field(
            key="picture",
            kind="photos",
            label="Picture",
            help="If you choose another photo and save, it takes this one's place wherever the "
            "website shows it. Visitors of the live website see it at once, without Deploy.",
            required=True,
            min_items=1,
            max_items=1,
            captions=False,
        ),
        Field(
            key="description",
            kind="text",
            label="Description",
            help="What the picture shows, for people who can't see it and for search engines.",
            required=True,
            max_length=255,
        ),
        Field(
            key="use",
            kind="choice",
            label="Use",
            choices=(*USES, FORMER),
            read_only=True,
            aside=True,
        ),
        Field(
            key="live_pages",
            kind="tags",
            label="Pages of the live website",
            read_only=True,
            aside=True,
        ),
        Field(
            key="newest_pages",
            kind="tags",
            label="Pages of the newest version",
            read_only=True,
            aside=True,
        ),
        Field(
            key="goes",
            kind="date",
            label="Deleted on",
            help="No version of the website uses it, so it is deleted by itself then.",
            read_only=True,
            aside=True,
        ),
        Field(key="measures", kind="text", label="Measures", read_only=True, aside=True),
        Field(key="size", kind="text", label="File size", read_only=True, aside=True),
        Field(key="added", kind="datetime", label="Added", read_only=True, aside=True),
    ),
    columns=(
        Column(key="photo", kind="photo"),
        Column(key="description"),
        Column(key="use"),
        Column(key="measures", minor=True),
        Column(key="size", minor=True),
        Column(key="added", minor=True),
    ),
    filters=(Filter(key="use", label="Any use", choices=USES),),
    view=Can(VIEW, _list),
    get=_get,
    add=Can(EDIT, _add),
    edit=Can(EDIT, _edit, context=True),
    delete=Can(EDIT, _delete),
    actions=(
        Action(
            key="bring-back",
            label="Put it back",
            can=Can(EDIT, _bring_back, context=True),
            when=("use", (FORMER.value,)),
            confirm="Put this picture back in its old place? It shows there at once, also on the "
            "live website, and the one that is there now comes here.",
        ),
        Action(
            key="delete-anyway",
            label="Delete anyway",
            can=Can(EDIT, _delete_anyway),
            when=("use", ("older",)),
            confirm="Delete this picture although older versions of your website use it? If you "
            "restore one of them, it has a gap there. This can't be undone.",
            destructive=True,
        ),
    ),
)
