"""The shop's capabilities (registered in apps.ready). None is owner-only. READ is what
every API key gets, WRITE what a key that also writes gets; no key changes the settings."""

VIEW = "shop.products.view"
EDIT = "shop.products.edit"
PUBLISH = "shop.products.publish"
STOCK = "shop.stock.adjust"
IMPORT = "shop.import"
EXPORT = "shop.export"
SETTINGS = "shop.settings.edit"
ORDERS_VIEW = "shop.orders.view"
ORDERS_MANAGE = "shop.orders.manage"  # mark as sent, cancel

READ = (VIEW, EXPORT, ORDERS_VIEW)
WRITE = (EDIT, PUBLISH, STOCK, IMPORT, ORDERS_MANAGE)
ALL = (*READ, *WRITE, SETTINGS)
