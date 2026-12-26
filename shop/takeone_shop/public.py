"""What the public may see of the catalogue: the shapes the site's own endpoints
(`api/site.py`) answer, and the products they may show.

Only public fields leave: no stock count (only `availability`, whose `left` is the
count when stock is low), no SKU, status, source, tags, cost or internal ids beyond the
variant ids a buyer picks between. Search reads names only, never SKUs."""

from django.db.models import Exists, OuterRef, Prefetch, Q
from takeone_core.contracts.media import public_photo
from takeone_core.contracts.modules import is_enabled, values
from takeone_core.contracts.payments import payments_ready

from .models import Category, Order, Product, ProductPhoto
from .stock import availability

PER_PAGE = 24


def visible(*, preview: bool):
    """The products the public sees (live ones), or a preview sees (drafts too); never
    archived ones."""
    states = [Product.Status.LIVE] + ([Product.Status.DRAFT] if preview else [])
    return Product.objects.filter(status__in=states).prefetch_related(
        "categories",
        "variants",
        Prefetch("photos", queryset=ProductPhoto.objects.select_related("media")),
    )


def search(products, *, q: str = "", category: str = ""):
    """`products` whose name has `q` (any case), in the category `category` (a slug)
    or its subcategories, newest first."""
    if q.strip():
        products = products.filter(name__icontains=q.strip())
    if category:
        products = products.filter(
            pk__in=Product.categories.through.objects.filter(
                Q(category__slug=category) | Q(category__parent__slug=category)
            ).values("product_id")
        )
    return products.order_by("-created_at", "-pk")


def shown_categories(*, preview: bool):
    """Every category for a preview. Publicly, only those holding a live product, directly
    or through a subcategory: an empty or draft-only category would show an empty page,
    or name products not yet released."""
    categories = Category.objects.select_related("parent")
    if preview:
        return categories
    live = Product.categories.through.objects.filter(product__status=Product.Status.LIVE)
    return categories.filter(
        Exists(live.filter(Q(category=OuterRef("pk")) | Q(category__parent=OuterRef("pk"))))
    )


def category_public(c: Category) -> dict:
    """A category for the site: its address, name and its parent's address (or None)."""
    return {"slug": c.slug, "name": c.name, "parent": c.parent.slug if c.parent else None}


def product_public(product: Product, *, line: int, currency: str, origin: str) -> dict:
    """A product for the site, with each variant's availability against the shop's low
    stock `line`, prices in minor units of `currency` and the photos' addresses on `origin`
    (the host the answer is for)."""
    variants = list(product.variants.all())
    return {
        "slug": product.slug,
        "name": product.name,
        "description": product.description,
        "categories": [{"slug": c.slug, "name": c.name} for c in product.categories.all()],
        "option_names": product.option_names,
        "price_from_minor": min((v.price_minor for v in variants), default=None),
        "currency": currency,
        "variants": [
            {
                "id": v.pk,
                "options": v.options,
                "price_minor": v.price_minor,
                "was_price_minor": v.was_price_minor,
                "availability": _availability(v, line),
            }
            for v in variants
        ],
        "photos": [
            {
                **public_photo(p.media, alt=p.alt, origin=origin),
                "variant_id": p.variant_id,
                # Only for the websites built with a runtime before 0.7.6, which make the
                # addresses themselves. Both go in the release after it, once the site
                # refresh has built every website again.
                "media": p.media.key,
                "v": p.media.version,
            }
            for p in product.photos.all()
        ],
        "seo_title": product.seo_title,
        "seo_description": product.seo_description,
    }


def _availability(variant, line: int) -> dict:
    shown = availability(variant, line)
    return {"state": shown.state, "left": shown.left}


def payment_methods() -> list[str]:
    """How a buyer can pay now: `online` (the website's payments are ready), `delivery`
    (the owner's setting), both in this order, or none."""
    offered = []
    if payments_ready():
        offered.append(Order.PaymentMethod.ONLINE.value)
    if values("shop")["pay_on_delivery"]:
        offered.append(Order.PaymentMethod.DELIVERY.value)
    return offered


def buying() -> dict:
    """What the public answers say of buying: `can_buy`, whether the shop takes orders now
    (it is on and offers a way to pay), and `payment_methods`, the ways it offers."""
    methods = payment_methods() if is_enabled("shop") else []
    return {"can_buy": bool(methods), "payment_methods": methods}
