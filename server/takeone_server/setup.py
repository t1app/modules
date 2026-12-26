"""Makes the website on its own server from what was downloaded: the project's folder, with
`website.json`, `source/`, `pages/`, `data/`, `files/` and `stock/`. takeone_core.taking has the
format of the data; takeone_platform.sites.download writes it all.

`make` does it once, whole or not at all: a second start finds the website there."""

import json
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.files.storage import default_storage
from django.db import transaction
from takeone_core import taking
from takeone_core.taking import CantRead
from takeone_core.tenancy.models import Domain, Tenant
from takeone_core.tenancy.provision import provision_tenant
from takeone_core.themes.builds import new_output_prefix, store_output
from takeone_core.themes.models import SiteTheme, SiteVersion

from . import stock

ABOUT = "website.json"
SOURCE, PAGES, DATA, FILES, STOCK = "source", "pages", "data", "files", "stock"
LABEL = "Taken along from take.one"


@dataclass(frozen=True)
class Made:
    website: Tenant
    rows: int
    files: int
    pages: int


def website() -> Tenant | None:
    return Tenant.objects.first()


def make(folder: Path) -> Made:
    """The website of `folder`, which this server doesn't have yet. Raises CantRead."""
    about = _about(folder)
    files = _copy_files(folder)
    with transaction.atomic():
        tenant = Tenant.objects.create(
            slug=about["name"], title=about["title"], description=about["description"]
        )
        provision_tenant(tenant)
        rows = taking.read(folder / DATA)
        pages = _publish(folder, about)
    return Made(tenant, rows, files, pages)


def _about(folder: Path) -> dict:
    try:
        about = json.loads((folder / ABOUT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CantRead(f"There is no {ABOUT} in {folder}.") from None
    if about.get("format") != taking.FORMAT:
        raise CantRead("This download is of another version. Install what requirements.txt names.")
    return about


def _inside(folder: Path) -> list[tuple[str, Path]]:
    return [
        (path.relative_to(folder).as_posix(), path)
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    ]


def _copy_files(folder: Path) -> int:
    """The photos, each at its own name; one that is there already (an earlier start that broke
    off) stays."""
    wanted = _inside(folder / FILES)
    wanted += [(stock.original(path.stem), path) for _, path in _inside(folder / STOCK)]
    for name, path in wanted:
        if not default_storage.exists(name):
            with path.open("rb") as file:
                default_storage.save(name, File(file))
    return len(wanted)


def show_pages(folder: Path) -> int:
    """The pages of `folder` as they are now are live, as the website's next version."""
    with transaction.atomic():
        return _publish(folder, _about(folder))


def _publish(folder: Path, about: dict) -> int:
    """The folder's pages, live; how many."""
    site = SiteTheme.current()
    source = {name: path.read_text(encoding="utf-8") for name, path in _inside(folder / SOURCE)}
    version = SiteVersion.create_next(
        site, source, label=LABEL, created_by_action="taken_along", pinned=True
    )
    pages = {name: path.read_bytes() for name, path in _inside(folder / PAGES)}
    prefix = new_output_prefix()
    store_output(prefix, pages)
    version.take_output(prefix, about["runtime"])
    site.published_version = version
    site.default_language = about["language"]
    site.save(update_fields=["published_version", "default_language"])
    return sum(name.endswith(".html") for name in pages)


def at_its_domain(tenant: Tenant) -> None:
    """The website's address is the one in the settings, also after it moved."""
    domain = settings.WEBSITE_DOMAIN
    Domain.objects.filter(tenant=tenant).exclude(domain=domain).delete()
    Domain.objects.update_or_create(domain=domain, defaults={"tenant": tenant, "is_primary": True})
