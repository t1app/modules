"""The shop's limits, one constant each (spec "Limits"; plan's global constraints)."""

MAX_PRODUCTS = 5000
MAX_VARIANTS = 100  # per product
MAX_PHOTOS = 20  # per product
SAVE_MAX = 100  # products one bulk save takes (the AI's tool and the API's)
MAX_OPTIONS = 3  # option names per product
NAME_MAX = 200
DESCRIPTION_MAX = 10_000
MAX_WISHES = 200  # per visitor

ORIGINAL_MAX_PIXELS = 40_000_000  # a shop original is resized to at most this
DEFAULT_PHOTO_ALLOWANCE = 5 * 1024**3  # plan limit "shop.photo_bytes", on originals
PHOTO_LIMIT = "shop.photo_bytes"

LINK_PHOTO_MAX_BYTES = 10 * 1024**2
SCRAPE_MAX_PRODUCTS = 500
