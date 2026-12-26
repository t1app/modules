"""Product photos: the one way every door adds, changes and removes them (`add_photo`,
`attach`, `save_photos`).

A photo goes through the media pipeline (`takeone_core.media.images.ingest`): checked
to be an image, its metadata dropped, its original kept at most ORIGINAL_MAX_PIXELS
(resized once). Shop photos are their own media pool: they count against the
website's photo allowance (a plan limit, DEFAULT_PHOTO_ALLOWANCE by default) and not
against the general media library, and they skip its upload window. At most
MAX_PHOTOS per product; a photo may belong to one of its product's variants.

Photos also come as media keys (`attach`): a staged image (the chat's or the panel's) is
moved into the shop's pool there and then, within the allowance
(takeone_core.contracts.media.adopt); an image already in the shop's pool is shown again.
Any other key (the general library's, another website's, an unknown one) is refused."""

import hashlib
import logging
from collections.abc import Collection, Container
from dataclasses import dataclass
from enum import Enum

from django.db import transaction
from django.db.models import Max, Sum
from takeone_core import plans
from takeone_core.capabilities import Actor, require
from takeone_core.contracts.media import adopt
from takeone_core.contracts.modules import require_enabled
from takeone_core.media.images import MediaRejected, make_renditions, prepare
from takeone_core.media.limits import UNTAKEN, UploadLimited
from takeone_core.media.models import Media
from takeone_core.refusals import Refused as CoreRefused
from takeone_core.tenancy.context import current_tenant
from takeone_core.text import human_size

from .capabilities import EDIT
from .errors import NotFound, Refused
from .limits import DEFAULT_PHOTO_ALLOWANCE, MAX_PHOTOS, PHOTO_LIMIT
from .models import Product, ProductPhoto, Variant
from .purge import purge_shop

logger = logging.getLogger(__name__)

POOL = "shop"
ALT_MAX = 255  # ProductPhoto.alt

TOO_MANY_PHOTOS = f"A product has at most {MAX_PHOTOS} photos."
FULL = "This website's shop photo storage is full ({allowance}). Remove photos or ask us for more."
# A product photo named in a site's own code (the build refuses it: takeone_core.media).
IN_CODE = (
    "{path}: {key} is a photo of a shop product, which goes when the product's photos "
    "change. Show products with the shop's components, or use an image of the media "
    "library."
)
NOT_AN_IMAGE = "This file isn't an image we can use ({reason})."
NOT_THIS_PRODUCTS_VARIANT = "Variant {id} isn't one of this product's variants."
NO_PRODUCT = "This product doesn't exist (it may have been deleted)."
ALT_TOO_LONG = f"Keep the description of the photo to {ALT_MAX} characters."
NOT_YOUR_PHOTO = "A photo key isn't one of this website's photos."
# For the place in a form that a refusal is about.
GONE = "This photo isn't there any more."
VARIANT_GONE = "What this photo shows was removed meanwhile. Choose again."


class AlreadyThere(Exception):
    """add_photo(skip_same=True): the product already has a photo of these bytes."""


class _Keep(Enum):
    KEEP = "keep"


KEEP = _Keep.KEEP  # PhotoChange: leave it as it is


def allowance() -> int:
    """The website's shop photo storage, in bytes of originals."""
    return plans.limit(current_tenant(), PHOTO_LIMIT, DEFAULT_PHOTO_ALLOWANCE)


def used() -> int:
    """Bytes of shop photo originals stored on this website."""
    return Media.objects.filter(pool=POOL).aggregate(total=Sum("file_size"))["total"] or 0


def _full() -> Refused:
    return Refused("allowance", FULL.format(allowance=human_size(allowance())))


def _check_alt(alt, places: dict[str, str] | None = None) -> str:
    if not isinstance(alt, str) or len(alt) > ALT_MAX:
        raise Refused("invalid", ALT_TOO_LONG, places)
    return alt


def _check_variant(product_id: int, variant_id) -> None:
    if variant_id is None:
        return
    if (
        type(variant_id) is not int
        or not Variant.objects.filter(pk=variant_id, product_id=product_id).exists()
    ):
        raise Refused("invalid", NOT_THIS_PRODUCTS_VARIANT.format(id=variant_id))


def _check_room(product_id: int, variant_id) -> None:
    if not Product.objects.filter(pk=product_id).exists():
        raise NotFound(NO_PRODUCT)
    _check_variant(product_id, variant_id)
    if ProductPhoto.objects.filter(product_id=product_id).count() >= MAX_PHOTOS:
        raise Refused("limit_photos", TOO_MANY_PHOTOS)


def source_hash(upload) -> str:
    """SHA-256 of the upload's bytes as given (ProductPhoto.source_hash)."""
    digest = hashlib.sha256()
    upload.seek(0)
    while chunk := upload.read(1024 * 1024):
        digest.update(chunk)
    upload.seek(0)
    return digest.hexdigest()


def add_photo(
    actor: Actor,
    product_id: int,
    upload,
    *,
    alt: str = "",
    variant_id: int | None = None,
    skip_same: bool = False,
) -> ProductPhoto:
    """Store `upload` as the product's last photo (of the variant `variant_id`, when
    given). Refused: `limit_photos`, `allowance`, `not_an_image`, `invalid`.

    Decoding, resizing and re-encoding (seconds for a large photo) happen before the
    transaction, and the renditions after it: the transaction holds the product row
    and the website's upload lock (Media.save) only while the rows go in, so the
    website's other uploads, a scrape's next photo among them, don't wait for them.
    The allowance is checked against the stored (cleaned) size. With `skip_same`, a
    photo whose bytes the product already has raises AlreadyThere (checked under the
    product's lock, so two scrapes can't both add it)."""
    require_enabled("shop")
    require(actor, EDIT)
    alt = _check_alt(alt)
    _check_room(product_id, variant_id)  # cheap refusals before decoding
    content_hash = source_hash(upload)
    if used() >= allowance():
        raise _full()  # nothing fits: refused before decoding
    try:
        media = prepare(upload, alt=alt, pool=POOL)
    except MediaRejected as rejected:
        raise Refused("not_an_image", NOT_AN_IMAGE.format(reason=rejected)) from None
    with transaction.atomic():
        # The product row is held while the photo goes in: the count stays true.
        locked = Product.objects.select_for_update().filter(pk=product_id)
        if not list(locked.values_list("pk", flat=True)):
            raise NotFound(NO_PRODUCT)
        _check_room(product_id, variant_id)
        if (
            skip_same
            and ProductPhoto.objects.filter(
                product_id=product_id, source_hash=content_hash
            ).exists()
        ):
            raise AlreadyThere()
        if used() + media.file_size > allowance():
            raise _full()  # Media.save checks again under the upload lock
        try:
            media.save()
        except UploadLimited:
            raise _full() from None
        photos = ProductPhoto.objects.filter(product_id=product_id)
        last = photos.aggregate(last=Max("order"))["last"]
        photo = ProductPhoto.objects.create(
            product_id=product_id,
            media=media,
            variant_id=variant_id,
            alt=alt,
            order=0 if last is None else last + 1,
            source_hash=content_hash,
        )
        purge_shop()
    try:
        make_renditions(media)
    except Exception:  # noqa: BLE001 - the photo is saved; renditions are made again on request
        logger.exception("shop photo %s: making its renditions failed", photo.pk)
    return photo


def attach(actor: Actor, product_id: int, keys: list[str], *, alt: str = "") -> list[ProductPhoto]:
    """Show the images `keys` (media keys) as the product's last photos, in this order;
    the new photos. A key given twice, or one the product already shows, is attached
    once. Runs inside the caller's transaction (all or none): a staged image moves into
    the shop's pool, its size counted against the allowance under the website's upload
    lock; a shop image is linked (photos may share one), with no upload lock. Refused:
    `invalid` (NOT_YOUR_PHOTO: a key that names no image of this website's shop or staging
    pools), `limit_photos`, `allowance`; NotFound for the product.

    Locks in the order every shop path takes them: the product's row, then the upload
    lock (add_photo's order; `catalog.save_items` locks a batch's products first)."""
    require_enabled("shop")
    require(actor, EDIT)
    alt = _check_alt(alt)
    if any(not isinstance(key, str) for key in keys):
        raise Refused("invalid", NOT_YOUR_PHOTO)
    keys = list(dict.fromkeys(keys))
    if not keys:
        return []
    with transaction.atomic():
        locked = Product.objects.select_for_update().filter(pk=product_id)
        if not list(locked.values_list("pk", flat=True)):
            raise NotFound(NO_PRODUCT)
        photos = ProductPhoto.objects.filter(product_id=product_id)
        shown = set(photos.filter(media__key__in=keys).values_list("media__key", flat=True))
        new = [key for key in keys if key not in shown]
        too_many = photos.count() + len(new) > MAX_PHOTOS
        try:
            media = adopt(new, POOL)
        except CoreRefused as refused:
            if refused.code == "allowance" and too_many:  # what more room wouldn't change
                raise Refused("limit_photos", TOO_MANY_PHOTOS) from None
            raise Refused(refused.code, refused.message) from None
        if too_many:
            raise Refused("limit_photos", TOO_MANY_PHOTOS)
        last = photos.aggregate(last=Max("order"))["last"]
        start = 0 if last is None else last + 1
        made = ProductPhoto.objects.bulk_create(
            ProductPhoto(product_id=product_id, media=m, alt=alt, order=start + i)
            for i, m in enumerate(media)
        )
        if made:
            purge_shop()
    return made


def forget(media_ids: Collection[int]) -> None:
    """Delete those of the shop's images `media_ids` that no product shows any more (their
    files go on commit). Their rows are locked first: a product that takes one meanwhile
    (`adopt`) waits, or is seen here."""
    images = Media.objects.filter(pk__in=media_ids, pool=POOL).order_by("pk").select_for_update()
    ids = set(images.values_list("pk", flat=True))
    shown = ProductPhoto.objects.filter(media_id__in=ids).values_list("media_id", flat=True)
    Media.objects.filter(pk__in=ids - set(shown)).delete()


@dataclass(frozen=True)
class PhotoChange:
    """A photo of a product by its media key, new or to change: its description and the variant
    it shows (None: the whole product). What is KEEP stays, or is empty for a new one."""

    key: str
    alt: str | _Keep = KEEP
    variant_id: int | None | _Keep = KEEP


def save_photos(
    actor: Actor,
    product_id: int,
    changes: list[PhotoChange],
    *,
    remove: Collection[str] = (),
    order: list[str] | None = None,
) -> None:
    """Remove the product's photos `remove`, change or add `changes`, and put them in the
    `order` of these keys; all of it or none. A new photo is a staged image or one of the
    shop's (`attach`). What none of these name stays, and comes after the ordered ones. A
    refusal's places are "photos.<position in `changes`>"."""
    require_enabled("shop")
    require(actor, EDIT)
    with transaction.atomic():
        locked = Product.objects.select_for_update().filter(pk=product_id)
        if not list(locked.values_list("pk", flat=True)):
            raise NotFound(NO_PRODUCT)
        photos = ProductPhoto.objects.filter(product_id=product_id).select_related("media")
        leaving = photos.filter(media__key__in=remove)
        images = list(leaving.values_list("media_id", flat=True))
        leaving.delete()
        forget(images)  # first: it makes room for the new ones

        shown = {photo.media.key: photo for photo in photos}
        shown |= _added(actor, product_id, [change.key for change in changes], shown)
        variants = Variant.objects.filter(product_id=product_id).values_list("pk", flat=True)
        variants = {None, KEEP, *variants} if changes else set()
        for n, change in enumerate(changes):
            photo = shown[change.key]
            if change.variant_id not in variants:
                message = NOT_THIS_PRODUCTS_VARIANT.format(id=change.variant_id)
                raise Refused("invalid", message, {f"photos.{n}.for": VARIANT_GONE})
            if change.variant_id is not KEEP:
                photo.variant_id = change.variant_id
            if change.alt is not KEEP:
                photo.alt = _check_alt(change.alt, {f"photos.{n}.alt": ALT_TOO_LONG})
        if order is not None:
            place = {key: n for n, key in enumerate(order)}
            last = len(place)
            # The sort keeps the order there is among those it doesn't name.
            for n, key in enumerate(sorted(shown, key=lambda key: place.get(key, last))):
                shown[key].order = n
        ProductPhoto.objects.bulk_update(shown.values(), ["alt", "variant", "order"])
        purge_shop()


def _added(
    actor: Actor, product_id: int, sent: list[str], shown: Container[str]
) -> dict[str, ProductPhoto]:
    """Attach those of the keys `sent` that aren't `shown` yet; the new photos by key."""
    try:
        made = attach(actor, product_id, [key for key in sent if key not in shown])
    except Refused as refused:
        places = {"photos": refused.message}
        if refused.code == "invalid":
            ours = Media.objects.filter(key__in=sent, pool__in=(POOL, *UNTAKEN))
            there = set(ours.values_list("key", flat=True))
            places = {f"photos.{n}": GONE for n, key in enumerate(sent) if key not in there}
        raise Refused(refused.code, refused.message, places) from None
    return {photo.media.key: photo for photo in made}
