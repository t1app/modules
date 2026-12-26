"""The wishlist a signed-in visitor keeps in their account: the products they wished, by
the visitors module's id (takeone_core.contracts.visitors). The site's door (api/site.py)
answers it; an anonymous visitor's list is only in their browser (the kit).

- Only live products are shown and added: a slug of a draft, an archived or a missing
  product is skipped. A wish of a product archived later stays, hidden, and shows again
  when the product is live again; a deleted product takes its wishes with it.
- At most MAX_WISHES a visitor. `add` adds what fits, then refuses the rest.
- `visitors_removed` deletes the wishes of the visitors removed."""

from collections.abc import Iterable

from django.db import connection, transaction
from takeone_core.contracts.visitors import visitors_removed

from .errors import Refused
from .limits import MAX_WISHES
from .models import Product, Wish
from .public import visible

FULL = f"A wishlist holds at most {MAX_WISHES} products."
# The advisory lock's key: one 64-bit hash of this text, the visitor and the schema.
WISHES_LOCK = "takeone.shop.wishes:"


class WishlistFull(Refused):
    def __init__(self):
        super().__init__("wishlist_full", FULL)


def wished(visitor_id: int):
    """The live products `visitor_id` wished, newest wish first, prefetched as the
    site's answers show them."""
    return (
        visible(preview=False)
        .filter(wishes__visitor_id=visitor_id)
        .order_by("-wishes__created", "-wishes__pk")
    )


def add(visitor_id: int, slugs: Iterable[str]) -> None:
    """Wish the live products of `slugs`, in their order (the last is the newest); those
    already wished, and slugs that name no live product, are skipped. Raises WishlistFull
    after adding what fits under MAX_WISHES."""
    asked = list(dict.fromkeys(slugs))
    with transaction.atomic():
        _lock(visitor_id)  # the count and the insert are one step
        live = dict(
            Product.objects.filter(slug__in=asked, status=Product.Status.LIVE).values_list(
                "slug", "pk"
            )
        )
        have = set(Wish.objects.filter(visitor_id=visitor_id).values_list("product_id", flat=True))
        new = [live[slug] for slug in asked if slug in live and live[slug] not in have]
        fits = max(MAX_WISHES - len(have), 0)
        Wish.objects.bulk_create(
            [Wish(visitor_id=visitor_id, product_id=pk) for pk in new[:fits]],
            ignore_conflicts=True,
        )
    if len(new) > fits:
        raise WishlistFull()


def remove(visitor_id: int, slug: str) -> None:
    """Take the product `slug` off the list; nothing to take off is fine."""
    Wish.objects.filter(visitor_id=visitor_id, product__slug=slug).delete()


def forget(visitor_ids: Iterable[int]) -> None:
    """Delete every wish of `visitor_ids`."""
    Wish.objects.filter(visitor_id__in=list(visitor_ids)).delete()


def _lock(visitor_id: int) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s || %s || current_schema(), 0))",
            [WISHES_LOCK, str(visitor_id)],
        )


def _removed(sender, visitor_ids: tuple[int, ...], **kwargs) -> None:
    forget(visitor_ids)


def connect() -> None:
    visitors_removed.connect(_removed, dispatch_uid="takeone_shop.wishes_on_visitors_removed")
