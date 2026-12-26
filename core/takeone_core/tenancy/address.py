"""Where a website and its dashboard are found (used through
`takeone_core.contracts.platform`)."""

from urllib.parse import urlencode

from django.conf import settings

from .models import Domain, Tenant

PANEL = "content/"  # the panel's pages among the dashboard's


def _single() -> bool:
    return settings.TAKEONE_TENANCY == "single"


def hosted_address(slug: str) -> str:
    """The host of the hosted website named `slug`, also before it exists."""
    return f"{slug}.{settings.TAKEONE_BASE_DOMAIN}"


def site_address(tenant: Tenant) -> str:
    """The website's host: `<slug>.<TAKEONE_BASE_DOMAIN>`; on a self-host its primary
    Domain, "" without one."""
    if not _single():
        return hosted_address(tenant.slug)
    primary = Domain.objects.filter(tenant=tenant, is_primary=True).first()
    return primary.domain if primary else ""


def dashboard_link(tenant: Tenant, path: str, *, same_host: bool = False) -> str:
    """The dashboard's page `path` of the website (`content/cms/pages`). A whole address, for an
    email; with `same_host` only its path, for a link or a redirect followed inside the app. A
    self-host has only the panel, at /admin: "" for any other page, without a domain, and where
    nobody signs in to it."""
    from takeone_core.contracts.platform import has_panel

    if _single():
        host = site_address(tenant)
        if not host or not path.startswith(PANEL) or not has_panel():
            return ""
        page = f"/admin/{path.removeprefix(PANEL)}"
        return page if same_host else f"https://{host}{page}"
    page = f"/app/sites/{tenant.slug}/{path.lstrip('/')}"
    return page if same_host else f"https://{settings.TAKEONE_BASE_DOMAIN}{page}"


def settings_page(module: str, **query: object) -> str:
    """`module`'s section of the dashboard's settings dialog (frontend/src/shell/dialogs.ts),
    as `dashboard_link` takes a page; `query` goes along, encoded."""
    return website_settings_page(f"module.{module}", **query)


def website_settings_page(section: str, **query: object) -> str:
    """The section `section` of the dashboard's settings dialog (`general`, `module.shop`), as
    `dashboard_link` takes a page; `query` goes along, encoded."""
    return "?" + urlencode({"dialog": section, **query})
