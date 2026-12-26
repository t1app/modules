"""The pages and the images as tables (takeone_core.contracts.exports). The pages, in the menu's
order, are entries of the site's files, not rows, and at most a few dozen: one page of the table
holds them all. The images are core's library, newest first."""

from django.utils import timezone
from takeone_core.contracts import media
from takeone_core.contracts.exports import IN_REQUEST_MAX, PAGE, Column, Export, Table
from takeone_core.themes.models import SiteTheme, SiteVersion
from takeone_core.themes.project import page_words, pages_json

from . import images
from .pages import VIEW

COLUMNS = (
    Column("title", "title", "text"),
    Column("path", "path", "text"),
    Column("seo_title", "seo_title", "text"),
    Column("description", "description", "text"),
    Column("in_nav", "in_menu", "bool"),
    Column("status", "status", "text"),
)
IMAGE_COLUMNS = (
    Column("id", "id", "text"),
    Column("description", "description", "text"),
    Column("use", "use", "text"),
    Column("live_pages", "live_pages", "list"),
    Column("newest_pages", "newest_pages", "list"),
    Column("width", "width", "number"),
    Column("height", "height", "number"),
    Column("size", "bytes", "number"),
    Column("added", "added", "datetime"),
    Column("goes", "deleted_on", "date"),
)


def _pages(after):
    version = SiteVersion.latest(SiteTheme.current())
    if version is None:
        return [], None
    words = page_words(version.files)
    return [
        {
            **words[page.name].model_dump(),
            "path": page.path,
            "in_nav": page.in_nav,
            "status": page.status,
        }
        for page in pages_json(version.files).pages
    ], None


def _images(after):
    page = after or 1
    found, total = media.pictures(page=page, per_page=PAGE)
    return [_image(picture) for picture in found], page + 1 if page * PAGE < total else None


def _image(picture: media.Picture) -> dict:
    return {
        "id": picture.id,
        "description": picture.description,
        "use": picture.use.where,
        "live_pages": list(picture.use.live_pages),
        "newest_pages": list(picture.use.newest_pages),
        "width": picture.width,
        "height": picture.height,
        "size": picture.size,
        "added": picture.added,
        "goes": timezone.localdate(picture.goes) if picture.goes else None,
    }


def _many_images() -> bool:
    return media.pictures(per_page=1)[1] > IN_REQUEST_MAX


def tables() -> Export:
    return Export(
        capability=VIEW,
        tables=(
            Table("pages", "Pages", COLUMNS, _pages),
            Table(
                "images",
                "Images",
                IMAGE_COLUMNS,
                _images,
                capability=images.VIEW,
                large=_many_images,
            ),
        ),
    )
