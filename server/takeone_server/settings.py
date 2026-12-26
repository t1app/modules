"""The settings of a website's own server. The project's settings file does

    from takeone_server.settings import for_project
    globals().update(for_project(BASE_DIR))

and may change what it likes after that. All the owner sets is in the environment (.env)."""

import os
import secrets
from collections.abc import Mapping
from pathlib import Path

import dj_database_url
from django.conf import global_settings
from takeone_core.manifest import installed, module_settings

LOCAL = ("localhost", "127.0.0.1", "[::1]")


def read_env_file(path: Path, environ=os.environ) -> None:
    """`NAME=value` lines into the environment; what is set there already wins."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, equals, value = line.strip().partition("=")
        if equals and name and not name.startswith("#"):
            environ.setdefault(name.strip(), value.strip().strip("\"'"))


def _secret_key(data_dir: Path) -> str:
    """This server's own secret, made at its first start and kept with what it stores."""
    path = data_dir / "secret_key"
    data_dir.mkdir(parents=True, exist_ok=True)
    try:  # whole at once, so that two processes that start together have the same one
        made = path.with_name(f"secret_key.{secrets.token_hex(4)}")
        made.touch(mode=0o600)
        made.write_text(secrets.token_urlsafe(50))
        os.link(made, path)
    except FileExistsError:
        pass
    finally:
        made.unlink(missing_ok=True)
    return path.read_text().strip()


def _panel() -> Path:
    """The panel's built page: in the package as it is given out, else in this repository."""
    import takeone_admin

    package = Path(takeone_admin.__file__).resolve().parent
    given_out = package / "panel"
    return given_out if given_out.is_dir() else package.parent / "ui" / "dist"


def for_project(base_dir: Path, environ: Mapping[str, str] | None = None) -> dict[str, object]:
    if environ is None:
        read_env_file(base_dir / ".env")
        environ = os.environ

    def text(name: str, default: str = "") -> str:
        return environ.get(name, "").strip() or default

    def flag(name: str, default: str) -> bool:
        return text(name, default) == "1"

    domain = text("WEBSITE_DOMAIN", "localhost").lower()
    https = domain != "localhost"  # an address of its own is always behind a proxy with https
    data_dir = Path(text("DATA_DIR", str(base_dir / "stored")))
    secret_key = text("SECRET_KEY") or _secret_key(data_dir)
    modules = installed(environ)
    panel = _panel()
    values: dict[str, object] = {
        "BASE_DIR": base_dir,
        "SECRET_KEY": secret_key,
        "DEBUG": False,
        "ALLOWED_HOSTS": [domain, f"www.{domain}", *LOCAL],
        "WEBSITE_DOMAIN": domain,
        "WEBSITE_HTTPS": https,
        "WEBSITE_SENDS_EMAIL": bool(text("EMAIL_HOST")),
        "PASSWORD_RESET_TIMEOUT": 15 * 60,  # of the link that `manage.py admin` gives
        "INSTALLED_APPS": [
            "django.contrib.contenttypes",
            "django.contrib.auth",
            "django.contrib.staticfiles",
            "ninja",
            "procrastinate.contrib.django",
            "takeone_core.tenancy",
            "takeone_core.siteapi",
            "takeone_core.timing",
            *[app for module in modules for app in module.public_apps],
            "takeone_core.media",
            "takeone_core.themes",
            "takeone_core.modules",
            "takeone_core.notify",
            "takeone_core.private",
            "takeone_admin",
            *[module.app for module in modules],
            "takeone_server",
        ],
        "MIDDLEWARE": [
            "takeone_core.health.HealthzMiddleware",
            "takeone_core.framing.FrameOptionsMiddleware",
            "whitenoise.middleware.WhiteNoiseMiddleware",
            "takeone_core.modules.states.ReadOnceMiddleware",
            "takeone_core.tenancy.middleware.SingleTenantMiddleware",
            "django.middleware.security.SecurityMiddleware",
            "takeone_core.security.fetch_metadata.SameOriginWritesMiddleware",
            "django.middleware.common.CommonMiddleware",
        ],
        "ROOT_URLCONF": "takeone_server.urls",
        "TEMPLATES": [
            {"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}
        ],
        "TAKEONE_MODULE_WEBSITE_URLCONFS": [m.website_urls for m in modules if m.website_urls],
        # One website, in one schema. The models of the hosted servers stand on django-tenants,
        # which is installed and not used.
        "TAKEONE_TENANCY": "single",
        "TENANT_MODEL": "takeone_tenancy.Tenant",
        "TENANT_DOMAIN_MODEL": "takeone_tenancy.Domain",
        "TAKEONE_BASE_DOMAIN": domain,
        "TAKEONE_PLATFORM_HOSTS": [],
        "TAKEONE_VERSION": "own",
        "TAKEONE_DRAIN_FILE": str(data_dir / "draining"),
        "TAKEONE_EDGE_CACHE": "takeone_core.cache.NoopEdgeCache",
        "TAKEONE_FETCH_RESOLVER": "takeone_core.fetch.system_resolver",
        "TAKEONE_FETCH_TRANSPORT": "takeone_core.fetch.Urllib3Transport",
        "TAKEONE_FETCH_BLOCKED_HOSTS": [],
        "TAKEONE_FETCH_BLOCKED_IPS": [],
        # What take.one fills there (takeone_core.contracts.platform).
        "TAKEONE_SITE_OWNER": "takeone_server.people.owner",
        "TAKEONE_SITE_EMAIL": "takeone_server.people.contact_email",
        "TAKEONE_CAPABILITIES_OF": "takeone_server.people.capabilities_of",
        "TAKEONE_ADMIN_SIGN_IN": "takeone_server.sign_in.address",
        "TAKEONE_STILL_SIGNED_IN": "takeone_server.sign_in.still_signed_in",
        # Pictures.
        "MEDIA_MAX_BYTES": 20 * 1024 * 1024,
        "MEDIA_MAX_PIXELS": 50_000_000,
        "BUILDER_UPLOADS_PER_WINDOW": 300,
        "BUILDER_UPLOAD_WINDOW_MINUTES": 10,
        "TENANT_MEDIA_QUOTA_MB": int(text("PICTURES_MAX_MB", "20000")),
        "TAKEONE_MEDIA_STAGING_BYTES": 2 * 1024**3,
        "TAKEONE_MEDIA_FORMS_BYTES": 2 * 1024**3,
        "MEDIA_URL": "/media/",
        "MEDIA_ROOT": str(data_dir / "files"),
        "PRIVATE_MEDIA_ROOT": str(data_dir / "private"),
        "SITE_REPOSITORIES": str(data_dir / "repositories"),
        "SITE_REPOSITORIES_FSYNC": "all",
        "STORAGES": {
            "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
            "private": {
                "BACKEND": "django.core.files.storage.FileSystemStorage",
                "OPTIONS": {"location": str(data_dir / "private"), "base_url": None},
            },
            "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
        },
        "STATIC_URL": "/static/",
        "STATIC_ROOT": str(data_dir / "static"),
        "STATICFILES_DIRS": [("panel", panel)] if panel.is_dir() else [],
        "TAKEONE_PANEL_INDEX": panel / "index.html",
        "WHITENOISE_IMMUTABLE_FILE_TEST": r"^/static/panel/assets/",
        # Background work.
        "PROCRASTINATE_AUTODISCOVER_MODULE_NAME": "jobs",
        "PROCRASTINATE_WORKER_DEFAULTS": {"shutdown_graceful_timeout": 60},
        "STALLED_WORKER_SECONDS": 60,
        # Browsers and proxies.
        "SECURE_PROXY_SSL_HEADER": ("HTTP_X_FORWARDED_PROTO", "https"),
        "SECURE_CROSS_ORIGIN_OPENER_POLICY": "same-origin-allow-popups",
        "X_FRAME_OPTIONS": "DENY",
        "SESSION_COOKIE_SECURE": https,
        "CSRF_COOKIE_SECURE": https,
        "TAKEONE_HOST_COOKIES": https,
        # The visitor's address, as the proxy in front says it: else all of them would be one, and
        # share every limit. compose.yaml's proxy writes this header anew for each request.
        "TAKEONE_CLIENT_IP_HEADER": text("CLIENT_IP_HEADER", "X-Forwarded-For") if https else None,
        # Email.
        "EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend"
        if text("EMAIL_HOST")
        else "django.core.mail.backends.console.EmailBackend",
        "EMAIL_HOST": text("EMAIL_HOST", "localhost"),
        "EMAIL_PORT": int(text("EMAIL_PORT", "587")),
        "EMAIL_HOST_USER": text("EMAIL_HOST_USER"),
        "EMAIL_HOST_PASSWORD": text("EMAIL_HOST_PASSWORD"),
        "EMAIL_USE_TLS": flag("EMAIL_USE_TLS", "1"),
        "EMAIL_TIMEOUT": 20,
        "DEFAULT_FROM_EMAIL": text("EMAIL_FROM", f"no-reply@{domain}"),
        "DATABASES": {
            "default": dj_database_url.parse(
                text("DATABASE_URL", "postgres://website:website@localhost:5432/website")
            )
        },
        "CACHES": {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
        "DEFAULT_AUTO_FIELD": "django.db.models.BigAutoField",
        "USE_TZ": True,
        "TIME_ZONE": "UTC",
        "LANGUAGE_CODE": "en",
        "LOGGING": {
            "version": 1,
            "disable_existing_loggers": False,
            "handlers": {"console": {"class": "logging.StreamHandler"}},
            "root": {"handlers": ["console"], "level": "WARNING"},
        },
    }
    own = module_settings(modules, environ, taken={*vars(global_settings), *values})
    return {**values, **own}
