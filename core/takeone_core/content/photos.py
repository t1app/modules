"""One photo sent from a form of the panel, before its item is saved: into core's pool for
those (`forms`), where the module takes it over as it saves the item
(takeone_core.contracts.media.adopt). One that no item takes is deleted after a day
(takeone_core.media.staging)."""

import functools
import logging
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest
from ninja.errors import AuthenticationError

from takeone_core.media.images import DISPLAY_SPEC, MediaRejected, prepare
from takeone_core.media.limits import FORMS, UploadLimited
from takeone_core.refusals import Refused
from takeone_core.siteapi.errors import SiteApiError
from takeone_core.text import human_size

logger = logging.getLogger("takeone.media")

# What a multipart request carries besides its one file.
MULTIPART_OVERHEAD = 256 * 1024

TOO_LARGE = "That photo is over {size}. Choose a smaller one."
NOT_AN_IMAGE = "This file isn't an image we can use ({reason})."


def _too_large() -> Refused:
    size = human_size(settings.MEDIA_MAX_BYTES)
    return Refused("too_large", TOO_LARGE.format(size=size))


def size_first(signed_in: Callable[[HttpRequest], object] | None):
    """A view decorator: refuse (413) a photo whose request is too large for one photo before
    anything reads its body.

    Why before the capability check: Ninja's auth runs before the handler, and the app's CSRF
    check there parses the whole multipart body, so only a check outside the operation sees the
    request unread. A file that fits the request but not MEDIA_MAX_BYTES is refused by `store`.

    `signed_in` is a door's auth that reads the headers alone (the key door's): who fails it is
    told that and nothing of the size, which would say that there is such a website. The app's
    door has asked by now (control.active_website).

    `decorate_view` wraps `Operation.run`, a bound method of the mounted operation, so
    `run.__self__.api` is the API that mounted the router: its handlers answer the refusal in
    that door's format. Ninja (1.8) has no public way to reach the API from a view decorator;
    test_a_photo_that_is_too_big_is_refused_unread pins this across upgrades. Keep it the only
    decorator on the route."""

    def decorate(run):
        @functools.wraps(run)
        def checked(request, *args, **kwargs):
            try:
                length = int(request.META.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = 0
            if length <= settings.MEDIA_MAX_BYTES + MULTIPART_OVERHEAD:
                return run(request, *args, **kwargs)
            refused: Exception = _too_large()
            if signed_in is not None:
                try:
                    if not signed_in(request):
                        refused = AuthenticationError()
                except SiteApiError as over:  # too many requests
                    refused = over
            return run.__self__.api.on_exception(request, refused)

        return checked

    return decorate


def store(upload) -> dict:
    """`upload` staged: its media key and an address that shows it."""
    if upload.size is not None and upload.size > settings.MEDIA_MAX_BYTES:
        raise _too_large()
    try:
        media = prepare(upload, pool=FORMS)
        media.save()
    except MediaRejected as rejected:
        raise Refused("invalid", NOT_AN_IMAGE.format(reason=rejected)) from None
    except UploadLimited as full:
        raise Refused("allowance", full.user_message) from None
    try:
        url = media.get_rendition(DISPLAY_SPEC).url
    except Exception:  # noqa: BLE001 - the photo is stored; it is shown as it was sent
        logger.exception("content.photo_rendition_failed")
        url = media.file.url
    return {"media": media.key, "url": url}
