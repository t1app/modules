"""Rows made into products (moved from the import batches): rows sharing a product key
are one product's variants (`group`), and a group is matched to the existing catalogue
by variant SKU, then product slug, then normalised name (`match`, `name_index`).

The scrape uses them to keep products apart and to skip what the shop already has."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from ..columns import RowProblem
from ..models import Category, Product, Variant

PRODUCT_FIELDS = ("name", "description", "tags", "seo_title", "seo_description")
VARIANT_FIELDS = ("sku", "price_minor", "was_price_minor", "track_stock", "stock", "low_stock_line")


@dataclass
class Row:
    """One input row: its number (from 1), its values and problems (columns.py)."""

    number: int
    data: dict
    problems: list[RowProblem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class ProductGroup:
    key: str
    rows: list[Row]
    product_id: int | None = None

    def good(self) -> list[Row]:
        return [row for row in self.rows if row.ok]

    def first(self, key: str):
        """The first value of `key` among the group's good rows (else any row)."""
        for rows in (self.good(), self.rows):
            for row in rows:
                if key in row.data:
                    return row.data[key]
        return None


def norm_name(s: str) -> str:
    """A name compared loosely: accents dropped, case folded, punctuation as spaces."""
    text = unicodedata.normalize("NFKD", s or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = "".join(c if c.isalnum() else " " for c in text)
    return re.sub(r"\s+", " ", text).strip()


def _key(row: Row) -> str:
    if slug := row.data.get("product_slug"):
        return f"slug:{slug}"
    if name := norm_name(row.data.get("name", "")):
        return f"name:{name}"
    if sku := row.data.get("sku"):
        return f"sku:{sku}"
    return f"row:{row.number}"


def group(rows: list[Row]) -> list[ProductGroup]:
    """Rows sharing a `product_slug` (else a normalised name) are one product, in the
    order the products first appear."""
    groups: dict[str, ProductGroup] = {}
    for row in rows:
        key = _key(row)
        groups.setdefault(key, ProductGroup(key, [])).rows.append(row)
    return list(groups.values())


def name_index() -> dict[str, int]:
    """Every product's normalised name to its id (the oldest when names repeat)."""
    index: dict[str, int] = {}
    for pk, name in Product.objects.order_by("pk").values_list("pk", "name").iterator():
        index.setdefault(norm_name(name), pk)
    return index


def match(group: ProductGroup, names: dict[str, int] | None = None) -> int | None:
    """The existing product the group updates: by a row's variant SKU, then the
    product slug, then the normalised name; None for a new product."""
    skus = [row.data["sku"] for row in group.rows if row.data.get("sku")]
    if skus:
        found = dict(Variant.objects.filter(sku__in=skus).values_list("sku", "product_id"))
        for sku in skus:
            if sku in found:
                return found[sku]
    if slug := group.first("product_slug"):
        # An explicit slug decides: one naming nothing is a new product, never another
        # product found by its name.
        return Product.objects.filter(slug=slug).values_list("pk", flat=True).first()
    if name := norm_name(group.first("name") or ""):
        if names is None:
            names = name_index()
        return names.get(name)
    return None


def category_lookup() -> dict[tuple[str, ...], Category]:
    """Every category by its path of folded names (top level, or parent and child)."""
    found: dict[tuple[str, ...], Category] = {}
    for c in Category.objects.select_related("parent"):
        path = (c.parent.name, c.name) if c.parent_id else (c.name,)
        found.setdefault(tuple(n.casefold() for n in path), c)
    return found
