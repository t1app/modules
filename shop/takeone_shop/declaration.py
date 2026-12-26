"""The shop's entry in the module catalogue: what it is, its settings per website
(each changed with `shop.settings.edit`) and its photo allowance. Deleting its data
is `catalog.delete_shop_data`; its export is `export.tables`. Payments'
outcomes for its orders come to `orders.on_payment`. The platform
knows the shop only through this: its door (api.site), its content types
(content/), its tools and guide for the chat's AI (assistant.py, guide.md), its import skill
(skills/import/) and the helper that works by it (`product-importer`). The shop never reads a
file: its tools take media keys and plain data. Its orders tell the client book of
themselves (`HAPPENINGS`, orders.py)."""

from takeone_core.contracts.declaration import (
    Assistant,
    Data,
    Doors,
    Helper,
    Limit,
    ModuleDeclaration,
    Setting,
    Settings,
    Website,
    skills_beside,
    text_beside,
)
from takeone_core.contracts.happenings import Kind, Value
from takeone_core.contracts.modules import Sweep
from takeone_core.money import CURRENCIES, NAMES

from . import catalog, export, orders, prepared
from .capabilities import SETTINGS, VIEW
from .content import content_types
from .limits import DEFAULT_PHOTO_ALLOWANCE, PHOTO_LIMIT

# What an order tells the client book (orders._tell_on_commit): the total in the shop's
# currency's whole units (24.5), and the order's number.
_ORDER_VALUES = (Value("total", "number", "Total"), Value("number", "number", "Order number"))
HAPPENINGS = (
    Kind(orders.PLACED, "An order to pay on delivery was placed", _ORDER_VALUES),
    Kind(orders.PAID, "An order was paid online", _ORDER_VALUES),
)

CURRENCY_LOCKED = "The currency can't change once the shop has products or orders."


def _site_routers():
    from .api.site import router

    return [router]


def _tools():
    from .assistant import tools

    return tools()


def _skills():
    return skills_beside(__file__, "import")


def _helpers() -> list[Helper]:
    """The product importer: the import skill as its prompt, on a small model (a sheet's
    rows mapped to products by the skill's rules), with only the file tools that read
    the owner's sheets and photos and the shop's find and save. Its "use when" line is the
    skill's."""
    [skill] = _skills()
    return [
        Helper(
            "product-importer",
            skill.description,
            skill="import",
            tools=(
                "files_list",
                "files_view",
                "read_table",
                "group_images",
                "files_to_library",
                "table_apply",
                "shop_find_products",
                "shop_save_products",
            ),
            size="small",
        )
    ]


def _validate(old: dict, new: dict) -> str | None:
    """Stored prices are minor units of the currency, so it is fixed once a product or
    an order exists."""
    from .models import Order, Product

    if new["currency"] != old["currency"] and (Product.objects.exists() or Order.objects.exists()):
        return CURRENCY_LOCKED
    return None


SHOP = ModuleDeclaration(
    module="shop",
    title="Shop",
    description="Sell products: a catalogue with variants, stock and photos",
    adds=(
        "A shop page with your categories",
        "A page for each product",
        "A menu link",
        "Products from a spreadsheet and photos you send in the chat, or from another shop",
    ),
    settings=Settings(
        view_capability=VIEW,
        fields=(
            Setting(
                "currency",
                "choice",
                "EUR",
                "Currency",
                "Your prices are in this currency. It can't change once you have products or "
                "orders.",
                SETTINGS,
                choices=tuple((code, f"{code} ({NAMES[code]})") for code in CURRENCIES),
            ),
            Setting(
                "low_stock_line",
                "int",
                5,
                "Low stock at",
                "At this many left or fewer, a product shows as low on stock (unless the "
                "variant has its own line).",
                SETTINGS,
                min=0,
                max=1000,
            ),
            Setting(
                "pay_on_delivery",
                "bool",
                False,
                "Pay on delivery",
                "Buyers can order now and pay you when they get their order.",
                SETTINGS,
            ),
            Setting(
                "index_prefix",
                "prefix",
                "shop",
                "Shop address",
                "Your shop page and its categories live under this address (/shop/).",
                SETTINGS,
            ),
            Setting(
                "products_prefix",
                "prefix",
                "products",
                "Product address",
                "Each product's page lives under this address (/products/<name>/).",
                SETTINGS,
            ),
        ),
        limits=(Limit(PHOTO_LIMIT, "Photo storage", "bytes", DEFAULT_PHOTO_ALLOWANCE),),
        validate=_validate,
    ),
    doors=Doors(site=_site_routers),
    website=Website(prepared_pages=prepared.pages),
    content=content_types,
    data=Data(export=export.tables, delete=catalog.delete_shop_data),
    assistant=Assistant(
        tools=_tools,
        guide=lambda: text_beside(__file__, "guide.md"),
        skills=_skills,
        helpers=_helpers,
    ),
    on_payment=orders.on_payment,
    happenings=HAPPENINGS,
    sweeps=(Sweep("release_stale", "hourly", orders.release_stale, while_off=False),),
)
