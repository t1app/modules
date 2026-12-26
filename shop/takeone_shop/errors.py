"""The shop's refusals: a rule said no. `code` is stable for callers, `message` is
safe to show to the owner. Doors answer a code in CONFLICT_CODES with 409, `not_found`
with 404, `too_large` (an upload over the size a door takes) with 413 and the rest with
400 (takeone_core.refusals)."""

from takeone_core.refusals import Refused as CoreRefused

CODES = frozenset(
    {
        "invalid",
        "limit_products",
        "limit_variants",
        "limit_photos",
        "duplicate_sku",
        "duplicate_slug",
        "has_history",
        "stock_negative",
        "allowance",
        "not_an_image",
        # stock.py's own (Task 4), and an id that names nothing
        "stock_too_large",
        "stock_no_change",
        "not_found",
        # a door's: an upload over MEDIA_MAX_BYTES
        "too_large",
        # a website already has a scrape waiting (scrape/run.py)
        "scrape_busy",
        # orders.py: lines short of stock (orders.ShortLines), an order not in the
        # state an action needs
        "short_stock",
        "order_state",
        # a way of paying the shop doesn't offer (orders.NotOffered)
        "payment_not_offered",
        # too many orders on delivery from one buyer (orders.TooManyOnDelivery)
        "delivery_limit",
        # a save that would change a live product without the owner's word (catalog.py)
        "live",
        # options written for names the product doesn't have any more (catalog.py)
        "options_changed",
        # a part of a save that needs a right the actor hasn't (content/products.py)
        "not_allowed",
        # a visitor's wishlist holds MAX_WISHES already (wishlist.py)
        "wishlist_full",
    }
)
CONFLICT_CODES = frozenset(
    {
        "duplicate_sku",
        "duplicate_slug",
        "has_history",
        "short_stock",
        "order_state",
        "payment_not_offered",
        "options_changed",
        "wishlist_full",
    }
)


class Refused(CoreRefused):
    STATUS = {
        "not_allowed": 403,
        "delivery_limit": 429,
        **dict.fromkeys(CONFLICT_CODES, 409),
    }


class NotFound(Refused):
    """An id that names nothing on this website (or was deleted meanwhile)."""

    def __init__(self, message: str):
        super().__init__("not_found", message)


class InputRefused(Exception):
    """An input (a file, a scraped shop) can't be read; `message` says why, in words for
    the owner."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message
