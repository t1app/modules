"""The Content-Security-Policy of every HTML page served on a business host.

A build is the site's own code, so the policy is a second line of defence: the browser
runs no inline or outside scripts, loads scripts, styles and fonts only from the site
and images only from the site and the media bucket, submits no forms elsewhere, and
lets only the take.one editor frame a preview (nobody frames the live site). A page may
frame itself and the players of two video services and two maps (FRAMES), nothing else. Inline
style attributes are allowed (`style-src-attr 'unsafe-inline'`, D10): React and
animation libraries write them, and they can't run code.
"""

import base64
import hashlib
from urllib.parse import urlsplit

from django.conf import settings

# The players an owner may embed: each service's address without advertising cookies, and
# only its player, not its website. The kit's parts load one after the visitor presses play
# (packages/kit/src/media/address.ts has the same two).
VIDEO_FRAMES = ("https://www.youtube-nocookie.com", "https://player.vimeo.com")
# The maps an owner may show, of Google's website only the maps. The kit's <Map>
# loads one after the visitor presses its button (packages/kit/src/sections/Map.tsx).
MAP_FRAMES = (
    "https://www.openstreetmap.org",
    "https://www.google.com/maps",
    "https://www.google.com/maps/",
)
FRAMES = (*VIDEO_FRAMES, *MAP_FRAMES)


def url_origin(url: str) -> str | None:
    parts = urlsplit(url or "")
    if parts.scheme in ("http", "https") and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}"
    return None


def style_hash(css: str) -> str:
    digest = hashlib.sha256(css.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def origin(host: str, request=None) -> str:
    """`https://<host>`; in DEBUG `http://<host>` plus the port the browser asked at when it
    isn't 80/443 (local dev and e2e tests run every host on one server and port)."""
    if not settings.DEBUG:
        return f"https://{host}"
    port = urlsplit(f"//{request.get_host()}").port if request is not None else None
    port = str(port or "")
    return f"http://{host}" + (f":{port}" if port and port not in ("80", "443") else "")


def platform_origins(request=None) -> list[str]:
    """The take.one origins the editor runs on (TAKEONE_PLATFORM_HOSTS)."""
    return [origin(host, request) for host in settings.TAKEONE_PLATFORM_HOSTS]


def _socket_origin(request) -> str:
    """The WebSocket of the page's own host, by name: not every browser takes 'self' for it."""
    page = origin(urlsplit(f"//{request.get_host()}").hostname or "", request)
    return page.replace("http", "ws", 1)


def site_csp(
    request=None, *, preview: bool, style_hashes: tuple[str, ...] = (), nonce: str = ""
) -> str:
    """The policy of every HTML page served on a business host (the spec's, D10).

    `preview`: the editor's frame shows it, so the platform origins may frame it and
    images may also come from `blob:`; otherwise nobody may frame it. `request` gives
    the port of dev origins. `style_hashes` allow specific inline <style> blocks (our
    own plain pages, such as "Coming soon"); a build's own pages need none. `nonce`: the
    live preview's, whose style sheets are <style> elements with it, and whose changes come
    over a WebSocket of its own host.
    """
    media = url_origin(settings.MEDIA_URL)
    styles = [*style_hashes, *([f"'nonce-{nonce}'"] if nonce else [])]
    socket = f" {_socket_origin(request)}" if nonce else ""
    images = ["img-src 'self' data:", *(["blob:"] if preview else []), *([media] if media else [])]
    platform = " ".join(platform_origins(request)) if preview else ""
    directives = [
        "default-src 'self'",
        "script-src 'self'",
        " ".join(["style-src 'self'", *styles]),
        "style-src-attr 'unsafe-inline'",
        " ".join(images),
        "font-src 'self'",
        f"connect-src 'self'{socket}",
        # No service worker: it would see the address of every open tab of this host, the panel's
        # too (/admin), and stay when the code that started it is gone.
        "worker-src 'none'",
        " ".join(["frame-src 'self'", *FRAMES]),
        "form-action 'self'",
        "base-uri 'none'",
        "object-src 'none'",
        f"frame-ancestors {platform or chr(39) + 'none' + chr(39)}",
    ]
    return "; ".join(directives)


# The policy of every built asset that isn't a script (themes.serve): an `.svg` or
# `.html` a site's own files emit under assets/ and a visitor opens directly runs no
# script (`default-src 'none'`, and `sandbox` gives it an opaque origin) and is framed by
# nobody. An <img> or a stylesheet ignores its asset's policy, so nothing legit breaks.
ASSET_CSP = "; ".join(
    [
        "default-src 'none'",
        "img-src 'self' data:",
        "style-src 'self' 'unsafe-inline'",
        "font-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
        "sandbox",
    ]
)
