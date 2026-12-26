"""Who manages the website on its own server, and what they may do: the hooks that take.one
fills there (takeone_core.contracts.platform). Every active user is an admin."""

import json

from django.contrib.auth import get_user_model
from takeone_core.capabilities import everything
from takeone_core.themes.content import CONTENT_PATH
from takeone_core.themes.models import SiteTheme

# Changing a page needs take.one's builder, which isn't here: its pages stay as they came.
# The panel then shows them and offers no change.
NEEDS_THE_BUILDER = frozenset({"cms.pages.edit", "cms.pages.publish"})


def owner(tenant):
    """Who gets the website's emails to its owner: the first admin."""
    return get_user_model().objects.filter(is_active=True).order_by("pk").first()


def contact_email(tenant) -> str:
    """`site.email` of the pages, which visitors' emails are answered to."""
    site = SiteTheme.objects.select_related("published_version").first()
    if site is None or site.published_version is None:
        return ""
    try:
        email = json.loads(site.published_version.files.get(CONTENT_PATH, "{}")).get("site.email")
    except ValueError:
        return ""
    return email if isinstance(email, str) else ""


def capabilities_of(user_id: int, tenant) -> frozenset[str]:
    return everything(user_id, tenant) - NEEDS_THE_BUILDER
