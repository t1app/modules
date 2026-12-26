from django.apps import AppConfig


class CmsConfig(AppConfig):
    name = "takeone_cms"
    label = "takeone_cms"
    verbose_name = "Content"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from takeone_core.capabilities import register
        from takeone_core.contracts.declaration import (
            Assistant,
            Data,
            Doors,
            ModuleDeclaration,
            declare,
            text_beside,
        )

        from . import images, pages

        register([pages.VIEW], keys="read")  # the owner's pages as entries (D17)
        register([pages.EDIT, pages.PUBLISH], keys="write")
        register([images.VIEW], keys="read")
        register([images.EDIT], keys="write")
        # It changes the live website without Deploy: a person's own click.
        register([images.REPLACE], keys="none")
        # The always-on module of the website's pages (at the root: no prefix) and images.
        declare(
            ModuleDeclaration(
                module="cms",
                title="Content",
                description="Your pages and images",
                always_on=True,
                content=_content,
                doors=Doors(site=_site_routers),
                data=Data(export=_export),
                assistant=Assistant(tools=_tools, guide=lambda: text_beside(__file__, "guide.md")),
            )
        )


def _content():
    from .content import PAGES
    from .image_content import IMAGES

    return (PAGES, IMAGES)


def _export():
    from .export import tables

    return tables()


def _site_routers():
    from .api_pages import public_router

    return [public_router]


def _tools():
    from .assistant import tools

    return tools()
