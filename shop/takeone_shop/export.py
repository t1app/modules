"""The shop's data as tables (takeone_core.contracts.exports): the whole catalogue in the
template's columns (columns.py), so the file can be edited and read back; the stock history;
the orders; the categories; and the visitors' wishes. Core writes and delivers them.

- **One row per variant.** A product's own fields (name, description, status, categories,
  tags, SEO texts, photos) are on its first row only, so an edit has one place to go; every
  row carries `product_slug`, its options and its variant's fields. A subcategory is written
  `Parent>Child`, and `photos` holds the product's media keys (`m/<16>`).
- **One row per line bought** in the orders, the order's own fields on each. They hold the
  buyers' contact details, so that table also needs `shop.orders.view`.
- **The stock history has no content type**: nobody manages it. Each line is written once, by
  the change itself, and the owner looks at it in the download; what they manage, how many there
  are, is a cell of the product's.
"""

from __future__ import annotations

from django.db.models import Prefetch
from takeone_core.contracts.exports import IN_REQUEST_MAX, Column, Export, Table, page
from takeone_core.contracts.modules import values

from .capabilities import EXPORT, ORDERS_VIEW
from .columns import CATEGORY_SEPARATOR, TEMPLATE_COLUMNS
from .models import (
    Category,
    Order,
    OrderLine,
    Product,
    ProductPhoto,
    StockMovement,
    Variant,
    Wish,
)

PRODUCTS, STOCK, ORDERS, CATEGORIES = "products", "stock", "orders", "categories"
WISHES = "wishes"
OPTIONS_JOIN = " / "  # a variant's option values in one cell ("M / Red")


def _columns(kinds: dict[str, str], keys, currency_key: str = "currency") -> tuple[Column, ...]:
    """A column per key, its header the key itself; text unless `kinds` says otherwise."""
    return tuple(
        Column(key, key, kind, currency_key if kind == "money" else "")
        for key in keys
        for kind in [kinds.get(key, "text")]
    )


def _options(options: list) -> str:
    return OPTIONS_JOIN.join(map(str, options))


# --- Products ------------------------------------------------------------------------------

PRODUCT_COLUMNS = _columns(
    {
        "categories": "list",
        "tags": "list",
        "photos": "list",
        "price": "money",
        "was_price": "money",
        "track_stock": "bool",
        "stock": "number",
        "low_stock": "number",
    },
    TEMPLATE_COLUMNS,
)


OPTION_COLUMNS = [key for key in TEMPLATE_COLUMNS if key.startswith("option")]


def _category(category: Category) -> str:
    if category.parent_id:
        return CATEGORY_SEPARATOR.join([category.parent.name, category.name])
    return category.name


def _product_rows(product: Product, currency: str) -> list[dict]:
    """A row for each variant; what is the product's own is in the first one only."""
    whole = {
        "name": product.name,
        "description": product.description,
        "status": product.status,
        "categories": [_category(c) for c in product.categories.all()],
        "tags": product.tags,
        "seo_title": product.seo_title,
        "seo_description": product.seo_description,
        "photos": [p.media.key for p in product.photos.all()],
    }
    rows = []
    for variant in product.variants.all():
        row = {"product_slug": product.slug, "currency": currency}
        row |= dict.fromkeys(whole) if rows else whole
        row |= dict.fromkeys(OPTION_COLUMNS)
        named = zip(product.option_names, variant.options, strict=False)  # same length (rule)
        for n, (name, value) in enumerate(named, 1):
            row[f"option{n}_name"], row[f"option{n}_value"] = name, value
        row.update(
            sku=variant.sku,
            price=variant.price_minor,
            was_price=variant.was_price_minor,
            track_stock=variant.track_stock,
            stock=variant.stock,
            low_stock=variant.low_stock_line,
        )
        rows.append(row)
    return rows


def _products(after):
    products, after = page(
        Product.objects.prefetch_related(
            "variants",
            Prefetch("categories", queryset=Category.objects.select_related("parent")),
            Prefetch("photos", queryset=ProductPhoto.objects.select_related("media")),
        ),
        after,
        "pk",
    )
    currency = values("shop")["currency"]
    return [row for product in products for row in _product_rows(product, currency)], after


# --- Stock history -------------------------------------------------------------------------

STOCK_COLUMNS = _columns(
    {"change": "number", "stock_after": "number", "created_at": "datetime"},
    (
        "variant_sku",
        "product_slug",
        "options",
        "change",
        "stock_after",
        "reason",
        "actor_kind",
        "note",
        "created_at",
    ),
)


def _stock(after):
    """Every stock change, in the order they happened."""
    movements, after = page(StockMovement.objects.select_related("variant__product"), after, "pk")
    rows = [
        {
            "variant_sku": m.variant.sku,
            "product_slug": m.variant.product.slug,
            "options": _options(m.variant.options),
            "change": m.change,
            "stock_after": m.stock_after,
            "reason": m.reason,
            "actor_kind": m.actor_kind,
            "note": m.note,
            "created_at": m.created_at,
        }
        for m in movements
    ]
    return rows, after


# --- Orders --------------------------------------------------------------------------------

BUYER_FIELDS = (
    "email",
    "name",
    "phone",
    "line1",
    "line2",
    "city",
    "postal_code",
    "region",
    "country",
    "note",
)
ORDER_COLUMNS = _columns(
    {
        "order_number": "number",
        "created_at": "datetime",
        "paid_at": "datetime",
        "sent_at": "datetime",
        "total": "money",
        "refunded": "money",
        "disputed": "bool",
        "stock_short": "bool",
        "unit_price": "money",
        "quantity": "number",
    },
    (
        "order_number",
        "created_at",
        "status",
        "paid_at",
        "sent_at",
        "currency",
        "total",
        "refunded",
        "disputed",
        "stock_short",
        *BUYER_FIELDS,
        "item",
        "options",
        "sku",
        "unit_price",
        "quantity",
        "payment_method",  # last: an owner's spreadsheet counts on the columns before it
    ),
)


def _order_rows(order: Order) -> list[dict]:
    head = {
        "order_number": order.number,
        "created_at": order.created_at,
        "status": order.status,
        "payment_method": order.payment_method,
        "paid_at": order.paid_at,
        "sent_at": order.sent_at,
        "currency": order.currency,
        "total": order.total_minor,
        "refunded": order.refunded_minor,
        "disputed": order.disputed,
        "stock_short": order.stock_short,
        **{field: getattr(order, field) for field in BUYER_FIELDS},
    }
    return [
        {
            **head,
            "item": line.name,
            "options": _options(line.options),
            "sku": line.sku,
            "unit_price": line.unit_minor,
            "quantity": line.quantity,
        }
        for line in order.lines.all()
    ]


def _orders(after):
    """Every order, oldest first."""
    found, after = page(Order.objects.prefetch_related("lines"), after, "pk")
    return [row for order in found for row in _order_rows(order)], after


# --- Categories ----------------------------------------------------------------------------

CATEGORY_COLUMNS = _columns({}, ("name", "parent", "slug"))


def _categories(after):
    """In the owner's order; `parent` is the name of the category it is under."""
    found, after = page(Category.objects.select_related("parent"), after, "order", "pk")
    rows = [
        {"name": c.name, "parent": c.parent.name if c.parent else None, "slug": c.slug}
        for c in found
    ]
    return rows, after


# --- Wishes ------------------------------------------------------------------------------

WISH_COLUMNS = _columns(
    {"visitor_id": "number", "created": "datetime"}, ("visitor_id", "product_slug", "created")
)


def _wishes(after):
    """Every wish, oldest first; `visitor_id` is the visitors module's id of the visitor."""
    found, after = page(Wish.objects.select_related("product"), after, "pk")
    rows = [
        {"visitor_id": w.visitor_id, "product_slug": w.product.slug, "created": w.created}
        for w in found
    ]
    return rows, after


# --- The export ----------------------------------------------------------------------------


def _large(model) -> bool:
    return model.objects.count() > IN_REQUEST_MAX


def tables() -> Export:
    return Export(
        capability=EXPORT,
        tables=(
            Table(
                PRODUCTS,
                "Products",
                PRODUCT_COLUMNS,
                _products,
                large=lambda: _large(Variant),
                models=("Product", "Variant", "ProductPhoto"),
            ),
            Table(
                STOCK,
                "Stock history",
                STOCK_COLUMNS,
                _stock,
                large=lambda: _large(StockMovement),
                models=("StockMovement",),
                unlisted="The panel shows each product's stock, not every change of it.",
            ),
            Table(
                ORDERS,
                "Orders",
                ORDER_COLUMNS,
                _orders,
                capability=ORDERS_VIEW,
                large=lambda: _large(OrderLine),
                models=("Order", "OrderLine"),
            ),
            Table(
                CATEGORIES,
                "Categories",
                CATEGORY_COLUMNS,
                _categories,
                large=lambda: _large(Category),
                models=("Category",),
            ),
            Table(
                WISHES,
                "Wishes",
                WISH_COLUMNS,
                _wishes,
                large=lambda: _large(Wish),
                models=("Wish",),
                unlisted="Each visitor keeps their own wishlist on the website.",
            ),
        ),
        private={"OrderNumber": "The counter the next order's number comes from."},
    )
