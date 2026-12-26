"""Limits on storing new images in a business's media library.

Every image is stored with its renditions, so a business may add at most
BUILDER_UPLOADS_PER_WINDOW images per BUILDER_UPLOAD_WINDOW_MINUTES, and keep at most
TENANT_MEDIA_QUOTA_MB of images (originals, as stored after cleaning). Both are counted
from the business's Media rows, so they hold across workers.

Every new Media row is checked in Media.save, under a per-business lock held until the
row is committed, so two uploads at once can't both pass a check meant for one. Upload
views (the builder's chat image upload) also check before they decode the file, to
refuse early with a clear message. Runs in the business's schema.

Images live in pools. `general` (the media library) follows the rules above. Another
pool (the shop's photos) is registered by its module with its own allowance
(`register_pool`): only its own images count against it, and it may skip the window.
The general rules count only general images.

Core registers two pools itself (MediaConfig.ready), for images on their way to a module
(media.staging): `staging`, the chat's (TAKEONE_MEDIA_STAGING_BYTES, as much as one message's
zips may unpack to), and `forms`, the photos of the panel's forms that aren't saved yet
(TAKEONE_MEDIA_FORMS_BYTES). Both skip the window, and neither takes the other's room; images
nobody adopts are deleted.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.db.models import Sum
from django.utils import timezone

from takeone_core.text import human_size

MB = 1024 * 1024
GENERAL = "general"
STAGING = "staging"
STAGING_FULL = (
    "There's no room for more images from the chat right now ({allowance} at a time). "
    "Send fewer images at once."
)
STAGING_IN_CODE = (
    "{path}: {key} is an image from the chat that isn't kept. Use an image of the media library."
)


FORMS = "forms"
FORMS_FULL = (
    "There are too many new photos that aren't saved yet ({allowance} at most). Save what you "
    "have, or try again tomorrow."
)
FORMS_IN_CODE = (
    "{path}: {key} is a photo from a form that isn't kept. Use an image of the media library."
)
FORMS_MAX_PIXELS = 40_000_000  # nothing shows a photo larger than its display rendition
UNTAKEN = (STAGING, FORMS)  # the pools a module takes over from


class UploadLimited(Exception):
    def __init__(self, message: str, *, rate: bool):
        super().__init__(message)
        self.user_message = message
        self.rate = rate  # True: wait and retry; False: storage is full


def lock() -> None:
    """Take this business's upload lock until the current transaction ends (call it
    inside transaction.atomic). Uploads of other businesses don't wait."""
    schema = getattr(connection, "schema_name", "") or "public"  # single mode: one business
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            [f"takeone.media.upload:{schema}"],
        )


@dataclass(frozen=True)
class PoolRule:
    """A pool's rules. `allowance()` is its bytes (originals, as stored), read at each
    upload; `window` applies the general upload window to its own images;
    `full_message` is shown when it is full, with `{allowance}` (e.g. "5 GB"); an original
    of more than `max_pixels` is stored resized to fit them (images.prepare).

    A pool's images belong to its module and may go whenever the module changes them, so
    a site's own code never names one: the build refuses it with `in_code_message`
    (`{path}` and `{key}`)."""

    allowance: Callable[[], int]
    window: bool
    full_message: str
    in_code_message: str = (
        "{path}: {key} is an image a module manages, which can go when the module changes "
        "it. Show it with the module's components, or use an image of the media library."
    )
    max_pixels: int | None = None


NAME_MAX = 50  # Media.pool's column
_pools: dict[str, PoolRule] = {}


def register_pool(name: str, rule: PoolRule) -> None:
    """Give the pool `name` its own rules (a module's AppConfig.ready; core's for
    its own). Registering a
    name again replaces its rule; `general` keeps the settings' rules."""
    if name == GENERAL:
        raise ValueError("the general pool's rules are the settings'")
    if len(name) > NAME_MAX:
        raise ValueError(f"a pool's name has at most {NAME_MAX} characters: {name}")
    _pools[name] = rule


def pools() -> dict[str, PoolRule]:
    """The pools with their own rules (every one but `general`), by name."""
    return dict(_pools)


def rule_of(pool: str) -> PoolRule | None:
    """The rule of `pool`: None for `general`, ValueError for a pool nobody registered."""
    if pool == GENERAL:
        return None
    try:
        return _pools[pool]
    except KeyError:
        raise ValueError(f"unknown media pool: {pool}") from None


def _check_window(images) -> None:
    count = settings.BUILDER_UPLOADS_PER_WINDOW
    minutes = settings.BUILDER_UPLOAD_WINDOW_MINUTES
    since = timezone.now() - timedelta(minutes=minutes)
    if images.filter(created_at__gte=since).count() >= count:
        raise UploadLimited(
            f"You've uploaded {count} images in the last {minutes} minutes. "
            "Wait a few minutes, then try again.",
            rate=True,
        )


def _used(images) -> int:
    return images.aggregate(total=Sum("file_size"))["total"] or 0


def check_upload(size: int, pool: str = GENERAL) -> None:
    """Raise UploadLimited if this business may not store another `size`-byte image in
    `pool` (ValueError for a pool nobody registered)."""
    from .models import Media

    images = Media.objects.filter(pool=pool)
    if (rule := rule_of(pool)) is not None:
        if rule.window:
            _check_window(images)
        allowance = rule.allowance()
        if _used(images) + max(size, 0) > allowance:
            raise UploadLimited(
                rule.full_message.format(allowance=human_size(allowance)), rate=False
            )
        return
    _check_window(images)
    quota = settings.TENANT_MEDIA_QUOTA_MB * MB
    used = _used(images)
    if used + max(size, 0) > quota:
        raise UploadLimited(
            f"Your business has used its {human_size(quota)} of image storage. "
            "Contact us if you need more.",
            rate=False,
        )
