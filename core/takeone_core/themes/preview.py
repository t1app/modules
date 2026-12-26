"""The signed token of the live preview (`?tk_preview=<token>`): it opens one website's preview,
drafts and all, for twelve hours, and nothing else. What the preview shows then is the platform's
(contracts.platform.live_page). The visitors' API takes it too, so that a preview's own pages
see what the preview shows (`X-TK-Preview`)."""

from django.core import signing

from takeone_core.tenancy.context import current_tenant

SALT = "tk-live-preview"
MAX_AGE = 12 * 3600  # seconds
PARAM = "tk_preview"


def make_preview_token() -> str:
    """A token for the current website's preview, valid for MAX_AGE."""
    return signing.dumps(current_tenant().schema_name, salt=SALT)


def opens_preview(token: str) -> bool:
    """Whether the token opens the current website's preview: not a bad, an expired or another
    website's."""
    try:
        schema = signing.loads(token, salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature:
        return False
    return schema == current_tenant().schema_name
