"""Rate limits counted in the database (D14), so a limit holds across every web process.

Each hit is one statement: an upsert of the (key, fixed window) row that returns the new
count. Windows older than a day are deleted by jobs.prune_rate_windows.
"""

import functools
import ipaddress
import time
from datetime import UTC, datetime

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.http.request import split_domain_port

from takeone_core.tenancy.context import current_tenant

from .errors import NO_CLIENT_IP, RATE_LIMITED_MESSAGE, NoClientIp, SiteRateLimited
from .models import RateWindow

_UPSERT = (
    f'INSERT INTO "{RateWindow._meta.db_table}" ("key", "window_start", "count") '
    "VALUES (%s, %s, 1) "
    'ON CONFLICT ("key", "window_start") '
    f'DO UPDATE SET "count" = "{RateWindow._meta.db_table}"."count" + 1 '
    'RETURNING "count"'
)


def _window(window_s: int, now: float) -> tuple[datetime, float]:
    """The start of the fixed window `now` falls in, and the seconds until it ends."""
    start = int(now // window_s) * window_s
    return datetime.fromtimestamp(start, UTC), start + window_s - now


def under_limit(key: str, limit: int, window_s: int) -> bool:
    """Count one hit of `key` in the current `window_s`-second window; True while the
    count is at most `limit`."""
    start, _left = _window(window_s, time.time())
    with connection.cursor() as cursor:
        cursor.execute(_UPSERT, [key, start])
        (count,) = cursor.fetchone()
    return count <= limit


def hits(key: str, window_s: int) -> int:
    """How many hits `key` has had in the current `window_s`-second window, without
    counting one (0 before the first)."""
    start, _left = _window(window_s, time.time())
    count = (
        RateWindow.objects.filter(key=key, window_start=start)
        .values_list("count", flat=True)
        .first()
    )
    return count or 0


def client_ip(request) -> str:
    """The client's IP address, in its one spelling: what settings.TAKEONE_CLIENT_IP_HEADER
    holds (X-Real-IP behind nginx in production), or REMOTE_ADDR when no header is set. No
    other header counts: a visitor can send any. PermissionDenied when the header is
    missing or isn't one address; REMOTE_ADDR never stands in for it, since behind a proxy
    it is everybody's. The sign-in package's limits read the same (test_client_ip.py)."""
    header = getattr(settings, "TAKEONE_CLIENT_IP_HEADER", None)
    given = request.headers.get(header) if header else request.META.get("REMOTE_ADDR")
    ip = (given or "").strip()
    host, port = split_domain_port(ip)
    if host and port:  # "192.0.2.1:4711", "[2001:db8::1]:443"
        ip = host.removeprefix("[").removesuffix("]")
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        raise PermissionDenied(NO_CLIENT_IP) from None


def network(ip: str) -> str:
    """What one client has for itself, to count it by: an IPv4 address, or the /64 of an IPv6 one,
    in which everybody has more addresses than any limit could count."""
    address = ipaddress.ip_address(ip)
    if address.version == 4:
        return ip
    if address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return str(ipaddress.ip_network((address, 64), strict=False))


def limit(
    scope: str,
    *,
    per_ip: tuple[int, int],
    per_site: tuple[int, int],
    message: str = RATE_LIMITED_MESSAGE,
):
    """A view decorator: at most `per_ip` = (hits, seconds) from one client (`network`) on this
    site (each site counts its own, so a busy shared IP on one site never throttles
    another) and `per_site` = (hits, seconds) for this site; over either,
    SiteRateLimited (429 `message`, Retry-After). A request whose client IP can't be
    told is refused with NoClientIp (403).

    A hit refused per IP isn't counted against the site, so one client can use up at
    most its own share of a site's limit."""

    def decorator(view):
        @functools.wraps(view)
        def wrapped(request, *args, **kwargs):
            try:
                ip = client_ip(request)
            except PermissionDenied:  # no client IP (the header is missing or no address)
                raise NoClientIp() from None
            schema = current_tenant().schema_name
            ip_limit, ip_window = per_ip
            if not under_limit(f"api:{scope}:ip:{schema}:{network(ip)}", ip_limit, ip_window):
                raise SiteRateLimited(message, retry_after=_window(ip_window, time.time())[1])
            site_limit, site_window = per_site
            site_key = f"api:{scope}:site:{schema}"
            if not under_limit(site_key, site_limit, site_window):
                raise SiteRateLimited(message, retry_after=_window(site_window, time.time())[1])
            return view(request, *args, **kwargs)

        wrapped.is_limited = True  # type: ignore[attr-defined]  # test_public_door.py asks
        return wrapped

    return decorator
