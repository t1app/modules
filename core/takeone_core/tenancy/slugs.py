import re
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError

RESERVED_SLUGS = frozenset(
    {
        "www", "app", "api", "auth", "admin", "mail", "static", "media", "preview", "help",
        "docs", "status", "blog", "billing", "dashboard", "assets", "cdn", "public", "cms",
        # Would read as take.one itself (login.take.one, support.take.one, ...).
        "login", "logout", "signin", "signup", "support", "secure", "verify", "pay",
        "account", "accounts",
        # Mail and other infrastructure hosts clients look up by name.
        "mta-sts", "autoconfig", "autodiscover", "webmail", "smtp", "imap", "pop",
        # A path of the app's API (GET /app/api/sites/check-name) a website can't shadow.
        "check-name",
    }
)  # fmt: skip

# 3-30 chars of [a-z0-9-], no leading/trailing hyphen, no "--".
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9]|-(?!-)){1,28}[a-z0-9]$")


def validate_slug(slug: str) -> None:
    if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug):
        raise ValidationError(
            "Use 3-30 lowercase letters, digits or single hyphens, "
            "not starting or ending with a hyphen.",
            code="invalid_slug",
        )
    if slug in RESERVED_SLUGS or slug == _media_label():
        raise ValidationError("This address is reserved.", code="reserved_slug")


def _media_label() -> str | None:
    """The media host's label when it is `<label>.<base domain>` (media.take.one): no
    website may take that name, or its address would be the bucket's."""
    host = urlsplit(getattr(settings, "MEDIA_PUBLIC_URL", "") or "").hostname or ""
    base = getattr(settings, "TAKEONE_BASE_DOMAIN", "")
    label, _, rest = host.partition(".")
    return label if base and rest == base else None


def schema_name_for(slug: str) -> str:
    return "t_" + slug.replace("-", "_")
