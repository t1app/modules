from django.apps import AppConfig


class ShopConfig(AppConfig):
    name = "takeone_shop"
    label = "takeone_shop"
    verbose_name = "Shop"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.capabilities import register
        from takeone_core.contracts.declaration import declare
        from takeone_core.media.limits import PoolRule, register_pool

        from . import pages, photos, purge, wishlist
        from .capabilities import READ, SETTINGS, WRITE
        from .declaration import SHOP
        from .limits import ORIGINAL_MAX_PIXELS

        register(READ, keys="read")
        register(WRITE, keys="write")
        register([SETTINGS], keys="none")
        declare(SHOP)
        purge.connect()
        pages.connect()
        wishlist.connect()
        register_pool(
            photos.POOL,
            PoolRule(
                photos.allowance,
                window=False,
                full_message=photos.FULL,
                in_code_message=photos.IN_CODE,
                max_pixels=ORIGINAL_MAX_PIXELS,
            ),
        )
