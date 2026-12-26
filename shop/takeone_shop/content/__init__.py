"""What the owner manages in the panel, and programs through the content API
(takeone_core.contracts.content): one file for each content type, its description and the
functions it names. They only turn items into the API's values and back; every rule is the
services' (catalog.py, photos.py, stock.py, orders.py)."""

from takeone_core.contracts.content import ContentType

from .categories import CATEGORIES
from .orders import ORDERS
from .products import PRODUCTS


def content_types() -> tuple[ContentType, ...]:
    """In the order of the panel's menu."""
    return (PRODUCTS, ORDERS, CATEGORIES)
