"""What the platform provides: the hooks it fills, one function each.

Each function is the only code that reads its setting, and reads it when called, so a
test may set or delete it. Without the setting (a self-host), the default applies; a
default that lives in core's machinery is named by dotted path, never imported.

| Function        | Setting                 | Unset (a self-host)                            |
|-----------------|-------------------------|------------------------------------------------|
| site_owner      | TAKEONE_SITE_OWNER      | None                                           |
| site_email      | TAKEONE_SITE_EMAIL      | ""                                             |
| change_site     | TAKEONE_SITE_CHANGE     | takeone_core.modules.service.save_site_change |
| capabilities_of | TAKEONE_CAPABILITIES_OF | takeone_core.capabilities.everything           |
| plan_limit      | TAKEONE_PLAN_LIMITS     | takeone_core.plans.no_plan                     |
| held_pictures   | TAKEONE_HELD_PICTURES   | none are held                                  |
| work_in_progress | TAKEONE_WORK_IN_PROGRESS | False                                        |
| live_page       | TAKEONE_LIVE_PAGE       | None: there is no preview                      |
| admin_sign_in   | TAKEONE_ADMIN_SIGN_IN   | "": there is no /admin                         |
| still_signed_in | TAKEONE_STILL_SIGNED_IN | False                                          |
| is_online       | TAKEONE_IS_ONLINE       | True                                           |

And what the website says of itself: `site_details` (its name, address, time zone and
language, from the published version, or with `newest` from the newest saved one).

And where things are: `site_address` (a website's host) and `dashboard_link` (a page of its
dashboard; `settings_page` names a module's settings, `website_settings_page` the website's
own) or `content_link` (one of the panel's), the only code that builds them.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.utils.module_loading import import_string

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser

# Every hook setting read here. A new hook goes into this list too: the boundary test
# (platform/tests/test_module_boundaries.py) checks no other code reads one.
HOOKS = (
    "TAKEONE_SITE_OWNER",
    "TAKEONE_SITE_EMAIL",
    "TAKEONE_SITE_CHANGE",
    "TAKEONE_CAPABILITIES_OF",
    "TAKEONE_PLAN_LIMITS",
    "TAKEONE_HELD_PICTURES",
    "TAKEONE_WORK_IN_PROGRESS",
    "TAKEONE_LIVE_PAGE",
    "TAKEONE_ADMIN_SIGN_IN",
    "TAKEONE_STILL_SIGNED_IN",
    "TAKEONE_IS_ONLINE",
)


def _hook(name: str, default: str) -> Callable:
    """The function named by the setting `name`, or by `default` when it is unset or
    empty."""
    return import_string(getattr(settings, name, None) or default)


def site_owner(tenant) -> "AbstractBaseUser | None":
    """The website's owner (TAKEONE_SITE_OWNER: tenant -> user or None), or None without
    the setting."""
    path = getattr(settings, "TAKEONE_SITE_OWNER", None)
    return import_string(path)(tenant) if path else None


def site_email(tenant) -> str:
    """The website's contact email (TAKEONE_SITE_EMAIL: tenant -> str), or "" without
    the setting."""
    path = getattr(settings, "TAKEONE_SITE_EMAIL", None)
    return import_string(path)(tenant) if path else ""


@dataclass(frozen=True)
class SiteDetails:
    name: str
    address: str
    time_zone: str
    language: str
    published: bool


def site_details(tenant, *, newest: bool = False) -> SiteDetails:
    """What the published website says of itself: `site.name`, `site.address` and
    `site.time-zone` of its `src/content.json`, and its default language. All "" and
    `published` False while nothing is published. With `newest`, the texts are the newest
    saved version's (the working site, which the owner edits), published or not; `published`
    still says whether a version is published."""
    import json

    from django.core.cache import cache

    from takeone_core.tenancy.context import tenant_context
    from takeone_core.themes.content import CONTENT_PATH
    from takeone_core.themes.models import SiteTheme

    with tenant_context(tenant):
        site = SiteTheme.objects.select_related("published_version").get()
        published = site.published_version is not None
        if newest:
            from takeone_core.themes.models import SiteVersion

            version = SiteVersion.latest(site)
        else:
            version = site.published_version
        if version is None:
            return SiteDetails("", "", "", "", published=published)
        # A version never changes: its texts are read once a day at most, not for every email.
        kept = f"site_details:{version.commit}"
        texts = cache.get(kept)
        if texts is None:
            content = json.loads(version.files.get(CONTENT_PATH) or "{}")
            content = content if isinstance(content, dict) else {}
            texts = {
                key: found.strip() if isinstance(found := content.get(key), str) else ""
                for key in ("site.name", "site.address", "site.time-zone")
            }
            cache.set(kept, texts, 24 * 60 * 60)
    return SiteDetails(
        name=texts["site.name"],
        address=texts["site.address"],
        time_zone=texts["site.time-zone"],
        language=site.default_language,
        published=published,
    )


def site_name(tenant) -> str:
    """What to call the website in an email: its name as its visitors see it, else the owner's
    title for it, else its address."""
    return site_details(tenant).name or tenant.title or site_address(tenant) or tenant.slug


def site_address(tenant) -> str:
    """The website's host, like `salon.take.one`; on a self-host its primary Domain, ""
    without one."""
    from takeone_core.tenancy import address

    return address.site_address(tenant)


def dashboard_link(tenant, path: str, *, same_host: bool = False) -> str:
    """The website's dashboard page `path`, like `content/cms/pages`, as a whole address (for
    an email); with `same_host` only its path, for a link or a redirect followed inside the
    app. "" on a self-host, which has no dashboard."""
    from takeone_core.tenancy import address

    return address.dashboard_link(tenant, path, same_host=same_host)


def settings_page(module: str, **query: object) -> str:
    """The page of `module`'s section in the dashboard's settings, for `dashboard_link`:
    `setting=<key>` points at a field, and a panel's notice reads its own parameter."""
    from takeone_core.tenancy import address

    return address.settings_page(module, **query)


def website_settings_page(section: str, **query: object) -> str:
    """The page of the website's own `section` of the dashboard's settings (`general`), for
    `dashboard_link`; `setting=<key>` points at a field."""
    from takeone_core.tenancy import address

    return address.website_settings_page(section, **query)


def content_link(module: str, type: str, id: str = "", *, same_host: bool = False) -> str:
    """The current website's page of the panel for the content type `type` of `module`, or
    for its item `id`: whole or only its path, as `dashboard_link` gives it. "" on a
    self-host, which has no panel yet."""
    from takeone_core.tenancy.context import current_tenant

    path = "/".join(part for part in ("content", module, type, id) if part)
    return dashboard_link(current_tenant(), path, same_host=same_host)


# The action a site change's version is created by.
SITE_CHANGE_ACTION = "pages"
DEFAULT_SITE_CHANGE = "takeone_core.modules.service.save_site_change"


def change_site(files: dict[str, str], label: str, actor, context=None) -> int:
    """Make a new version of the site's files (a CMS page rename, say) through
    TAKEONE_SITE_CHANGE; the new version's number. It may raise InvalidProject.
    take.one's changes the site during an AI turn too: the turn's save merges onto it.
    `context` is opaque to modules: whatever the caller was handed (the platform's AI
    tools pass the turn's job)."""
    return _hook("TAKEONE_SITE_CHANGE", DEFAULT_SITE_CHANGE)(files, label, actor, context=context)


DEFAULT_CAPABILITIES_OF = "takeone_core.capabilities.everything"


def capabilities_of(user_id: int, tenant) -> frozenset[str]:
    """The capabilities the person `user_id` holds on `tenant` (TAKEONE_CAPABILITIES_OF:
    `(user_id, tenant) -> frozenset[str]`)."""
    return frozenset(_hook("TAKEONE_CAPABILITIES_OF", DEFAULT_CAPABILITIES_OF)(user_id, tenant))


DEFAULT_PLAN_LIMITS = "takeone_core.plans.no_plan"


def plan_limit(tenant, name: str) -> int | None:
    """The plan limit `name` for `tenant` (TAKEONE_PLAN_LIMITS: `(tenant, name) -> int |
    None`), or None when the plan sets none."""
    return _hook("TAKEONE_PLAN_LIMITS", DEFAULT_PLAN_LIMITS)(tenant, name)


def held_pictures() -> frozenset[str]:
    """The ids of the current website's pictures (contracts.media) that a running reply has put
    into the library and hasn't saved a version with yet (TAKEONE_HELD_PICTURES: `() ->
    Collection[str]`), or none without the setting. No version names them, so they look unused:
    whoever deletes a picture or makes two trade places asks here first, under the lock on the
    site's row (as `takeone_core.contracts.media` says)."""
    path = getattr(settings, "TAKEONE_HELD_PICTURES", None)
    return frozenset(import_string(path)()) if path else frozenset()


def work_in_progress() -> bool:
    """Whether something is at work on the current website that may yet save a version with any
    picture of the library, also one nobody can name beforehand (TAKEONE_WORK_IN_PROGRESS: `() ->
    bool`; on take.one a reply that is queued or running), or False without the setting. What
    deletes pictures by itself asks here, under the lock on the site's row, and leaves them for
    another day."""
    path = getattr(settings, "TAKEONE_WORK_IN_PROGRESS", None)
    return bool(import_string(path)()) if path else False


def live_page() -> bytes | None:
    """The HTML of the current website's live preview (TAKEONE_LIVE_PAGE: `() -> bytes | None`),
    or None while there is none to show, and without the setting. Whoever asks has checked that
    the visitor may see drafts (takeone_core.themes.preview)."""
    path = getattr(settings, "TAKEONE_LIVE_PAGE", None)
    return import_string(path)() if path else None


def admin_sign_in(tenant, browser_hash: str, to: str) -> str:
    """Where one signs in to the website's own /admin (TAKEONE_ADMIN_SIGN_IN: `(tenant,
    browser_hash, to) -> str`), a path on take.one's host, or "" without the setting. From there
    the browser with this secret comes back with a code of `takeone_admin.sessions`, and goes on
    to the page `to`."""
    path = getattr(settings, "TAKEONE_ADMIN_SIGN_IN", None)
    return import_string(path)(tenant, browser_hash, to) if path else ""


def has_panel() -> bool:
    """Whether somebody can sign in to the website's own /admin."""
    return bool(getattr(settings, "TAKEONE_ADMIN_SIGN_IN", None))


def still_signed_in(user_id: int, sign_in: str) -> bool:
    """Whether the sign-in that a session of /admin stands on goes on (TAKEONE_STILL_SIGNED_IN:
    `(user_id, sign_in) -> bool`). `sign_in` is the name that whoever opened the session gave
    it."""
    path = getattr(settings, "TAKEONE_STILL_SIGNED_IN", None)
    return bool(import_string(path)(user_id, sign_in)) if path else False


def is_online(tenant) -> bool:
    """Whether visitors see the website's pages (TAKEONE_IS_ONLINE: `tenant -> bool`), or True
    without the setting. While it is False they see that it is taking a break; the preview, /admin
    and what is already ordered go on. Whoever changes the answer has the edge forget the pages."""
    path = getattr(settings, "TAKEONE_IS_ONLINE", None)
    return bool(import_string(path)(tenant)) if path else True
