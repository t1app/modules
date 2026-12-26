"""The shop's prepared pages (spec 8956e8e): added to the site, with no AI call, when the
shop is turned on (or its prefix conflict is resolved), and to a site built from the
conversation while the shop is on. Their code is the kit's
(`packages/kit/src/modules/shop/pages/`), and their links follow the pages'
addresses, so a moved prefix needs no change to their code:

- the product page `/<products_prefix>/:slug/` (`shop.product`, filled at serve time);
- the category page `/<index_prefix>/:slug/` (`shop.category`, filled at serve time);
- the shop index `/<index_prefix>/` (`shop.index`), with a menu link;
- the cart `/<index_prefix>/cart/` (`shop.cart`), the checkout `/<index_prefix>/checkout/`
  (`shop.checkout`) and the thank-you page `/<index_prefix>/order/` (`shop.order`, where
  the payment page sends the buyer back with `?t=<token>`), out of the menu, the
  sitemap and search engines (`noindex`);
- the wishlist `/<index_prefix>/wishlist/` (`shop.wishlist`): the products the visitor
  hearted, out of the menu, the sitemap and search engines too.

Their texts come with them (CONTENT), as content.json entries under each page's `module`
value, and what each page is called (`site.pages.<name>.…`); the owner or the AI edits them like
any other text. `shop.words.…`, `shop.added.…`, `shop.full.…` and the heart's
`shop.wishlist.add` and `.remove` are what the shop's hooks and parts say by themselves (the
kit's slots.ts, READS), and the buying parts' texts (`shop.cart.*`, `shop.checkout.*`,
`shop.order.*`) are the slots their components read. How products look is the kit's product
family, which takes what the hooks give; its buttons' words are `site.…`."""

from takeone_core.contracts.declaration import PreparedPages
from takeone_core.themes.project import PageSpec

NOT_TAKING_ORDERS = "This shop isn't taking orders yet."
CONTENT = {
    "site.pages.shop-product.title": "Product",
    "site.pages.shop-product.description": "One of our products.",
    "site.pages.shop-category.title": "Category",
    "site.pages.shop-category.description": "Products in this category.",
    "site.pages.shop.title": "Shop",
    "site.pages.shop.description": "Everything we sell.",
    "site.pages.shop-cart.title": "Cart",
    "site.pages.shop-cart.description": "What you're about to buy.",
    "site.pages.shop-checkout.title": "Checkout",
    "site.pages.shop-checkout.description": "Your details and delivery address.",
    "site.pages.shop-order.title": "Thank you",
    "site.pages.shop-order.description": "Your order.",
    "site.pages.shop-wishlist.title": "Wishlist",
    "site.pages.shop-wishlist.description": "What you'd like to come back to.",
    "shop.index.title": "Shop",
    "shop.index.empty": "New products are on their way.",
    "shop.index.nothing": "Nothing found.",
    "shop.product.order": "Add to cart",
    "shop.product.closed": NOT_TAKING_ORDERS,
    # What the shop says of its products, wherever they stand (slots.ts WORDS).
    "shop.words.in-stock": "In stock",
    "shop.words.left": "Only {left} left",
    "shop.words.sold-out": "Sold out",
    "shop.words.from": "From {price}",
    "shop.words.search": "Search",
    # What useAddToCart says.
    "shop.added.text": "Added to your cart.",
    "shop.added.action": "View your cart",
    "shop.full.text": "Your cart is full.",
    "shop.full.action": "View your cart",
    # The heart's names (WishlistButton).
    "shop.wishlist.add": "Add to wishlist",
    "shop.wishlist.remove": "Remove from wishlist",
    # The wishlist page.
    "shop.wishlist.title": "Your wishlist",
    "shop.wishlist.empty": "Nothing here yet. Tap the heart on a product to keep it here.",
    # The words of the kit's parts on the shop's pages: once for the whole website, which may
    # have them already.
    "site.products.before": "Was",
    "site.products.unavailable": "Not available",
    "site.products.quantity": "Quantity",
    "site.button.minus": "One fewer",
    "site.button.plus": "One more",
    "site.button.previous": "Previous",
    "site.button.next": "Next",
    "site.button.more": "Show more",
    "site.button.close": "Close",
    "site.ui.pages": "Pages",
    "site.ui.page": "Page",
    # The cart page.
    "shop.cart.title": "Your cart",
    "shop.cart.closed": NOT_TAKING_ORDERS,
    "shop.cart.empty": "Your cart is empty.",
    "shop.cart.quantity": "Quantity",
    "shop.cart.remove": "Remove",
    "shop.cart.gone": "No longer available",
    "shop.cart.left": "Only {left} left",
    "shop.cart.total": "Total",
    "shop.cart.checkout": "Checkout",
    "shop.cart.short": "Some items can't be bought as asked:",
    "shop.cart.error": "We couldn't load your cart. Please try again.",
    # The checkout page.
    "shop.checkout.title": "Checkout",
    "shop.checkout.contact": "Contact",
    "shop.checkout.email": "Email",
    "shop.checkout.name": "Full name",
    "shop.checkout.phone": "Phone (optional)",
    "shop.checkout.address": "Delivery address",
    "shop.checkout.line1": "Address",
    "shop.checkout.line2": "Apartment, suite, etc. (optional)",
    "shop.checkout.city": "City",
    "shop.checkout.postal-code": "Postal code",
    "shop.checkout.region": "State or region (optional)",
    "shop.checkout.country": "Country",
    "shop.checkout.choose": "Choose a country",
    "shop.checkout.note": "Note (optional)",
    "shop.checkout.summary": "Your order",
    "shop.checkout.total": "Total",
    "shop.checkout.pay": "Continue to payment",
    "shop.checkout.payment": "Payment",
    "shop.checkout.pay-online": "Pay online",
    "shop.checkout.pay-on-delivery": "Pay on delivery",
    "shop.checkout.on-delivery": "You pay when you get your order.",
    "shop.checkout.order": "Order and pay on delivery",
    "shop.checkout.not-offered": (
        "You can't pay that way any more. Check how you pay, then send your order again."
    ),
    "shop.checkout.delivery-limit": (
        "Too many orders to pay on delivery were sent. Please try again in an hour."
    ),
    "shop.checkout.required": "Please fill this in.",
    "shop.checkout.invalid-email": "Please enter a valid email address.",
    "shop.checkout.invalid": "Please check the fields marked below.",
    "shop.checkout.closed": NOT_TAKING_ORDERS,
    "shop.checkout.empty": "Your cart is empty.",
    "shop.checkout.back": "Back to your cart",
    "shop.checkout.error": "Something went wrong. Please try again.",
    "shop.checkout.again": "Your order wasn't sent. Please send it again.",
    # The box about emails, ticked to begin with (slots.ts ASKED_IF_WORDED).
    "shop.checkout.emails-ok": "May we email you about similar offers? You can stop at any time.",
    # The thank-you page.
    "shop.order.title": "Thank you",
    "shop.order.number": "Order {number}",
    "shop.order.paid": "Your payment went through. We've emailed you a confirmation.",
    "shop.order.awaiting": "We're waiting for your payment to be confirmed.",
    "shop.order.late": "Your payment hasn't been confirmed yet. We'll email you once it is.",
    "shop.order.unpaid": "This order wasn't paid.",
    "shop.order.refunded": "This order was refunded.",
    "shop.order.missing": "We couldn't find this order.",
    "shop.order.total": "Total",
    "shop.order.placed": "We have your order. We've emailed you a confirmation.",
    "shop.order.to-pay": "To pay on delivery",
    "shop.order.cancelled": "This order was cancelled.",
}


def pages(values: dict) -> PreparedPages:
    products, index = values["products_prefix"], values["index_prefix"]
    specs = [
        PageSpec(
            path=f"/{products}/:slug/",
            name="shop-product",
            in_nav=False,
            module="shop.product",
        ),
        PageSpec(
            path=f"/{index}/:slug/",
            name="shop-category",
            in_nav=False,
            module="shop.category",
        ),
        PageSpec(
            path=f"/{index}/",
            name="shop",
            in_nav=True,
            module="shop.index",
        ),
        PageSpec(
            path=f"/{index}/cart/",
            name="shop-cart",
            in_nav=False,
            noindex=True,
            module="shop.cart",
        ),
        PageSpec(
            path=f"/{index}/checkout/",
            name="shop-checkout",
            in_nav=False,
            noindex=True,
            module="shop.checkout",
        ),
        PageSpec(
            path=f"/{index}/order/",
            name="shop-order",
            in_nav=False,
            noindex=True,
            module="shop.order",
        ),
        PageSpec(
            path=f"/{index}/wishlist/",
            name="shop-wishlist",
            in_nav=False,
            noindex=True,
            module="shop.wishlist",
        ),
    ]
    sources = {
        "shop-product": "product",
        "shop-category": "category",
        "shop": "index",
        "shop-cart": "cart",
        "shop-checkout": "checkout",
        "shop-order": "order",
        "shop-wishlist": "wishlist",
    }
    return PreparedPages(sources=sources, pages=specs, content=dict(CONTENT))
