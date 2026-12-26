"""The shop on the website's own host (takeone_server.site_api): `GET /_tk/api/shop/products`,
`/shop/products/{slug}` and `/shop/categories`, read by the site's code and by anyone.

- Not found before the site's first deploy, unless a valid preview token of this website
  comes as `X-TK-Preview`.
- Publicly: live products only (`public.py` has the fields), cached at the edge for a
  minute with `Cache-Tag: site-<id>,shop-<id>`; `purge.py` clears `shop-<id>` when
  the catalogue changes, the shop is switched on or off, or a setting they show
  changes. Publicly, only categories holding a live product are listed.
- With a valid preview token: drafts too (never archived products), never cached
  (`private, no-store`). A request marked as a preview (the `X-TK-Preview` header or
  a `preview` query parameter) whose token isn't valid sees what the public sees, but
  is never edge-cached either: the edge ignores `Vary`, so a public copy stored under a
  preview address would hide the drafts from the owner's valid previews.
- `products?slugs=a,b,c`: the products shown among at most PER_PAGE addresses, in the
  order asked, cached like the rest; `category`, `q` and `page` are ignored beside it.
- Query text with control characters, a category that isn't a slug, or `slugs` with more
  than PER_PAGE addresses or one that isn't a slug, is 400 `invalid`; a product address
  that isn't a slug is 404 (none of them reaches the database).
- One rate limit for every catalogue endpoint: PER_IP per client IP and PER_SITE per
  website.
- The catalogue answers carry `can_buy`: whether the shop takes orders now, and
  `payment_methods`: how a buyer can pay (`online` while payments are ready, `delivery`
  while the owner's setting is on). Edge-cached like the rest: they may lag a minute
  behind.
- A photo has its finished addresses (`url`, `srcset`) on the host that was asked; the edge
  keeps each host's answers apart.

The wishlist of the visitor signed in (takeone_core.contracts.visitors), kept in their
account (wishlist.py). Every answer they give is `private, no-store`, errors too (a query
or body that breaks the schema is site_api's 400 `invalid`, `no-store`), deployed or
not; the catalogue's rate limit. takeone_server.site_api checks
the CSRF token of POST and DELETE first.

- `GET wishlist?page=`: `{signed_in: false}` while nobody is signed in (or visitor
  sign-in is off), else `{signed_in: true, slugs, products}`: every wished product shown
  now, newest wish first, and one page (PER_PAGE) of them in the form of `products`.
- `POST wishlist` `{products: [slug, …]}` (at most MAX_WISHES): wishes the live ones
  among them, in their order (the last is the newest); answers as GET's first page. 401
  `signed_out`; 409 `wishlist_full` with GET's answer beside the error, once what fits
  is added.
- `DELETE wishlist/{slug}`: 204, wished or not; 401 `signed_out`; 404 for an address
  that isn't a slug.

The checkout (`POST /_tk/api/shop/checkout`) and the order status the thank-you page
reads (`GET /_tk/api/shop/orders/{token}`) are never cached, and answer deployed or not:

- The checkout: takeone_server.site_api checks the CSRF token first and puts its age on
  `request.tk_csrf_age`; the honeypot (`website`) must stay empty and the token be
  MIN_SECONDS old, else it answers as if it worked (back to the cart) and does nothing.
  `payment` is `online` or `delivery`; left out (a website built before there was a
  choice), it is online, or the only way offered. It answers `{redirect_url}` (the
  provider's payment page, or the order's own page when it is paid on delivery); 409
  `payment_not_offered` with `payment_methods`, those there are, for a way the shop
  doesn't offer now; 429 `delivery_limit` over the limits for orders on delivery, which
  are tighter than the checkout's own and leave paying online open; 409 `short_stock` with
  `short: [{variant_id, available}]` for lines that can't be bought as asked (gone,
  not live, or short); 503 `payments_unavailable` with `reason: "not_taking_orders"`
  while the shop offers no way to pay (an order placed meanwhile is cancelled and
  its stock released); 502 `payment_not_started` when the provider failed or refused
  to start the payment (the order is cancelled the same way); 400 `invalid` for a body
  that breaks the schema.
- The order status: the number, status, how it is paid and whether it is, currency,
  total and lines, never the buyer's
  contact or address; one 404 for every token that names no order here.
"""

import functools
import json
import re

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from ninja import Field, Query, Router, Schema
from pydantic import field_validator
from takeone_core.cache import tag_header
from takeone_core.contracts.modules import values
from takeone_core.contracts.payments import PaymentNotStarted, PaymentsUnavailable
from takeone_core.contracts.visitors import signed_in_visitor
from takeone_core.siteapi.csrf import PREVIEW_HEADER
from takeone_core.siteapi.errors import NOT_FOUND, NOT_FOUND_MESSAGE, SiteApiError, error_response
from takeone_core.siteapi.limits import client_ip, limit
from takeone_core.text import ONE_LINE
from takeone_core.themes.fillers import request_origin
from takeone_core.themes.models import SiteTheme
from takeone_core.themes.preview import opens_preview

from .. import orders, wishlist
from ..catalog import SLUG_PATTERN
from ..errors import Refused
from ..limits import MAX_PRODUCTS, MAX_WISHES
from ..models import Order
from ..public import (
    PER_PAGE,
    buying,
    category_public,
    product_public,
    search,
    shown_categories,
    visible,
)
from .schemas import PRODUCT_SLUG_MAX, CheckoutIn, OrderStatusOut, WishesIn

router = Router(tags=["shop"])

PER_IP = (120, 60)
PER_SITE = (6000, 60)
PUBLIC_CACHE = "public, max-age=0, s-maxage=60"
PREVIEW_CACHE = "private, no-store"
LAST_PAGE = MAX_PRODUCTS // PER_PAGE + 1
CATEGORY_SLUG_MAX = 60  # Category.slug
Q_MAX = 200
SLUGS_MAX = PER_PAGE * (PRODUCT_SLUG_MAX + 1)  # `slugs`: PER_PAGE addresses and commas
PREVIEW_PARAM = "preview"

shop_limit = limit("shop", per_ip=PER_IP, per_site=PER_SITE)

MIN_SECONDS = 3  # a person reads the checkout page before sending it
NOT_TAKING_ORDERS = "not_taking_orders"
NOT_TAKING_ORDERS_MESSAGE = "This shop isn't taking orders yet."
TOKEN_PATTERN = r"[A-Za-z0-9_-]{32}"


class ProductsQuery(Schema):
    category: str = Field("", max_length=CATEGORY_SLUG_MAX)
    q: str = Field("", max_length=Q_MAX, pattern=ONE_LINE)
    page: int = Field(1, ge=1, le=LAST_PAGE)
    slugs: str = Field("", max_length=SLUGS_MAX)

    @field_validator("category")
    @classmethod
    def _a_slug(cls, category: str) -> str:
        if category and not re.fullmatch(SLUG_PATTERN, category):
            raise ValueError("not a category address")
        return category

    @field_validator("slugs")
    @classmethod
    def _slugs(cls, slugs: str) -> str:
        asked = slugs.split(",") if slugs else []
        if len(asked) > PER_PAGE or not all(re.fullmatch(SLUG_PATTERN, s) for s in asked):
            raise ValueError(f"at most {PER_PAGE} product addresses")
        return slugs


def _open(request: HttpRequest, response: HttpResponse) -> bool:
    """Whether this is a preview (True) or public (False) request, with the answer's
    cache headers set; Http404 before the first deploy for a public request."""
    site = SiteTheme.current()
    preview = opens_preview(request.headers.get(PREVIEW_HEADER, ""))
    if not preview and site.published_version_id is None:
        raise Http404
    response["Vary"] = PREVIEW_HEADER
    if preview or PREVIEW_HEADER in request.headers or PREVIEW_PARAM in request.GET:
        response["Cache-Control"] = PREVIEW_CACHE
    else:
        response["Cache-Control"] = PUBLIC_CACHE
        response["Cache-Tag"] = tag_header(f"site-{site.pk}", f"shop-{site.pk}")
    return preview


def _shown(request, product, shop: dict) -> dict:
    return product_public(
        product,
        line=shop["low_stock_line"],
        currency=shop["currency"],
        origin=request_origin(request),
    )


def _product_list(request, items, total: int, page: int) -> dict:
    shop = values("shop")
    return {
        "items": [_shown(request, p, shop) for p in items],
        "total": total,
        "page": page,
        "per_page": PER_PAGE,
        **buying(),
    }


@router.get("/shop/products")
@shop_limit
def products(request, response: HttpResponse, filters: Query[ProductsQuery]):
    """One page (PER_PAGE) of the products shown, newest first, by name text and
    category (its subcategories too); or those shown among `slugs`, in their order."""
    preview = _open(request, response)
    if filters.slugs:
        asked = list(dict.fromkeys(filters.slugs.split(",")))
        found = {p.slug: p for p in visible(preview=preview).filter(slug__in=asked)}
        items = [found[slug] for slug in asked if slug in found]
        return _product_list(request, items, len(items), 1)
    found = search(visible(preview=preview), q=filters.q, category=filters.category)
    start = (filters.page - 1) * PER_PAGE
    return _product_list(request, found[start : start + PER_PAGE], found.count(), filters.page)


@router.get("/shop/products/{slug}")
@shop_limit
def product(request, response: HttpResponse, slug: str):
    """One product shown, by its address."""
    preview = _open(request, response)
    if not re.fullmatch(SLUG_PATTERN, slug):
        raise Http404
    found = visible(preview=preview).filter(slug=slug).first()
    if found is None:
        raise Http404
    return {**_shown(request, found, values("shop")), **buying()}


@router.get("/shop/categories")
@shop_limit
def categories(request, response: HttpResponse):
    """The categories shown (publicly: those holding a live product), in the owner's
    order."""
    preview = _open(request, response)
    return [category_public(c) for c in shown_categories(preview=preview)]


# --- The wishlist ---------------------------------------------------------------------

PRIVATE = "private, no-store"
LAST_WISH_PAGE = MAX_WISHES // PER_PAGE + 1
SIGNED_OUT = "You're not signed in."


class WishlistQuery(Schema):
    page: int = Field(1, ge=1, le=LAST_WISH_PAGE)


def _wishlist_door(view):
    """Every wishlist endpoint: `private, no-store` on every answer it gives, the rate
    limit's and the errors' too."""

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            answer = view(request, *args, **kwargs)
        except Http404:
            answer = error_response(NOT_FOUND, NOT_FOUND_MESSAGE, 404)
        except SiteApiError as error:
            answer = error.response()
        if isinstance(answer, HttpResponse):  # Ninja drops the temporal response then
            answer["Cache-Control"] = PRIVATE
        else:
            kwargs["response"]["Cache-Control"] = PRIVATE
        return answer

    return wrapped


def _signed_out() -> JsonResponse:
    return error_response("signed_out", SIGNED_OUT, 401)


def _wishlist(request, visitor_id: int, page: int = 1) -> dict:
    found = wishlist.wished(visitor_id)
    slugs = list(found.values_list("slug", flat=True))
    start = (page - 1) * PER_PAGE
    products = _product_list(request, found[start : start + PER_PAGE], len(slugs), page)
    return {"signed_in": True, "slugs": slugs, "products": products}


@router.get("/shop/wishlist")
@_wishlist_door
@shop_limit
def wishes(request, response: HttpResponse, filters: Query[WishlistQuery]):
    """The signed-in visitor's wishlist: every wished slug, and a page of the products."""
    visitor = signed_in_visitor(request)
    if visitor is None:
        return {"signed_in": False}
    return _wishlist(request, visitor.id, filters.page)


@router.post("/shop/wishlist")
@_wishlist_door
@shop_limit
def wish(request, response: HttpResponse, data: WishesIn):
    """Wish these products; the list as GET's first page."""
    visitor = signed_in_visitor(request)
    if visitor is None:
        return _signed_out()
    try:
        wishlist.add(visitor.id, data.products)
    except wishlist.WishlistFull as full:
        refused = error_response(full.code, full.message, full.status)
        return _with(refused, **_wishlist(request, visitor.id))
    return _wishlist(request, visitor.id)


@router.delete("/shop/wishlist/{slug}")
@_wishlist_door
@shop_limit
def unwish(request, response: HttpResponse, slug: str):
    """Take a product off the list."""
    visitor = signed_in_visitor(request)
    if visitor is None:
        return _signed_out()
    if not re.fullmatch(SLUG_PATTERN, slug):
        raise Http404
    wishlist.remove(visitor.id, slug)
    return HttpResponse(status=204)


# --- Buying ---------------------------------------------------------------------------


def _shop_url(request: HttpRequest) -> str:
    """The shop's own address on this website: https (in development the request's
    scheme), the request's host (the website's own domain, routed by the Domain table)
    and the shop's index prefix."""
    scheme = request.scheme if settings.DEBUG else "https"
    return f"{scheme}://{request.get_host()}/{values('shop')['index_prefix']}"


def _not_taking_orders() -> JsonResponse:
    answer = error_response("payments_unavailable", NOT_TAKING_ORDERS_MESSAGE, 503)
    return _with(answer, reason=NOT_TAKING_ORDERS)


def _with(answer: JsonResponse, **extra) -> JsonResponse:
    """`answer` (the error format) with `extra` keys beside its `error`."""
    body = json.loads(answer.content)
    response = JsonResponse({**body, **extra}, status=answer.status_code)
    response["Cache-Control"] = "no-store"
    return response


@router.post("/shop/checkout")
@limit("shop-checkout", per_ip=(10, 60 * 60), per_site=(500, 24 * 60 * 60))
def checkout(request, data: CheckoutIn):
    """Place the order and send the buyer to pay for it, or to their order's page when
    they pay on delivery."""
    shop_url = _shop_url(request)
    too_fast = getattr(request, "tk_csrf_age", 0) < MIN_SECONDS
    if data.website or too_fast:
        return {"redirect_url": f"{shop_url}/cart/"}
    lines = [(line.variant_id, line.quantity) for line in data.lines]
    try:
        redirect_url = orders.checkout(
            lines, data.buyer(), shop_url, data.payment, ip=client_ip(request)
        )
    except orders.ShortLines as short:
        return _with(error_response(short.code, short.message, 409), short=short.lines)
    except orders.NotOffered as other:
        refused = error_response(other.code, other.message, other.status)
        return _with(refused, payment_methods=other.methods)
    except orders.TooManyOnDelivery as many:
        return error_response(many.code, many.message, many.status)
    except PaymentsUnavailable:
        return _not_taking_orders()
    except PaymentNotStarted as not_started:  # the provider failed or refused it
        return _with(error_response(not_started.code, not_started.message, not_started.status))
    except Refused as refused:  # lines or details the schema let through (summed > 99)
        return error_response("invalid", refused.message, 400)
    return {"redirect_url": redirect_url}


@router.get("/shop/orders/{token}", response=OrderStatusOut)
@limit("shop-order", per_ip=(60, 60), per_site=PER_SITE)
def order_status(request, token: str):
    """An order's number, status and lines, by its token (the thank-you page's)."""
    if not re.fullmatch(TOKEN_PATTERN, token):
        raise Http404
    order = Order.objects.filter(token=token).prefetch_related("lines").first()
    if order is None:
        raise Http404
    return {
        "number": order.number,
        "status": order.status,
        "payment_method": order.payment_method,
        "paid": order.paid_at is not None,
        "currency": order.currency,
        "total_minor": order.total_minor,
        "lines": [
            {
                "name": line.name,
                "options": line.options,
                "quantity": line.quantity,
                "unit_minor": line.unit_minor,
            }
            for line in order.lines.all()
        ],
    }
