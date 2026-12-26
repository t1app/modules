"""NAME.take.one/admin: the panel (modules/admin/ui) as a page of the website itself.

The website's own code runs on this host too: the AI writes it, and it may have read a stranger's
words. So nothing on a page may reach the panel. What keeps them apart:

- The page is ours. None of the website's files are in it, and its policy lets no script run but
  the panel's own (`_policy`).
- Only somebody who goes there gets it (`is_visit`): a script's `fetch` or a frame gets a 404,
  so the page's key can't be read that way. Browsers say themselves what a request is for.
- A page that opens it as a window loses hold of it: `Cross-Origin-Opener-Policy` differs
  between the two (themes.serve gives a website's pages OPENER_POLICY).
- Every request to the content needs the key of the page beside the cookie (sessions.py).

What it can't keep off: a page of the website may look like this one. It could ask for a
password, but the panel never does: one signs in on take.one."""

from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponse, HttpResponseNotFound, HttpResponseRedirect
from django.utils.encoding import iri_to_uri
from django.utils.html import escape
from takeone_core.contracts.platform import admin_sign_in
from takeone_core.tenancy.context import current_tenant
from takeone_core.themes.csp import origin, url_origin
from takeone_core.themes.project import is_admin
from takeone_core.themes.tools import page_of

from . import sessions

CODE = "tk_admin_code"  # its value never reaches the access log (hub/access_log.py)
START = "/admin"
API = "/_tk/admin/api"
NOT_BUILT = "The admin panel isn't built. Run `make panel-build`."
NOT_SIGNED_IN = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>Admin</title></head><body><h1>You aren't signed in yet</h1>"
    "<p>That took too long, or your browser refuses cookies here.</p>"
    '<p><a href="/admin">Try again</a></p></body></html>'
)


def is_visit(request) -> bool:
    """Somebody goes to this address in a tab. Browsers say so on https; what doesn't is none,
    or one too old. Over plain http (development) they never do."""
    if request.method != "GET":
        return False
    mode, dest = request.headers.get("Sec-Fetch-Mode"), request.headers.get("Sec-Fetch-Dest")
    if mode is None and dest is None:
        return not request.is_secure()
    return (mode, dest) == ("navigate", "document") and "Sec-Purpose" not in request.headers


def not_found() -> HttpResponse:
    response = HttpResponseNotFound("Not found", content_type="text/plain; charset=utf-8")
    return kept_apart(response)


def kept_apart(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Cross-Origin-Opener-Policy"] = "same-origin"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Frame-Options"] = "DENY"
    response["X-Robots-Tag"] = "noindex"
    if not response.has_header("Content-Security-Policy"):
        response["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    return response


def go(address: str) -> HttpResponse:
    return kept_apart(HttpResponseRedirect(address))


def put(response: HttpResponse, request, name: str, value: str, max_age: int) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        path="/",
        httponly=True,
        samesite="Lax",
        secure=settings.SESSION_COOKIE_SECURE or request.is_secure(),
    )


def _policy(request) -> str:
    """Scripts and styles only from the panel's own folder: everything else on this host may be
    the website's."""
    own = f"{request.scheme}://{request.get_host()}{settings.STATIC_URL}panel/"
    if url_origin(settings.STATIC_URL):
        own = f"{settings.STATIC_URL}panel/"
    media = url_origin(settings.MEDIA_URL) or ""
    return "; ".join(
        [
            "default-src 'none'",
            f"script-src {own}",
            f"style-src {own}",
            f"font-src {own}",
            f"img-src 'self' blob: data: {media}".strip(),
            "connect-src 'self'",
            "form-action 'none'",
            "base-uri 'none'",
            "frame-ancestors 'none'",
        ]
    )


def panel(request, path: str = "") -> HttpResponse:
    if not is_visit(request):
        return not_found()
    session = sessions.of(request)
    if session is None:
        return _to_the_sign_in(request)
    try:
        html = settings.TAKEONE_PANEL_INDEX.read_text(encoding="utf-8")
    except OSError:
        return kept_apart(HttpResponse(NOT_BUILT, status=503, content_type="text/plain"))
    website = current_tenant()
    meta = "".join(
        f'<meta name="tk-{name}" content="{escape(value)}">'
        for name, value in {
            "admin-key": session.page_key,
            "admin-api": f"{API}/{website.slug}",
            "website": website.display_name,
        }.items()
    )
    title = f"<title>{escape(website.display_name)}: Admin</title>"
    response = HttpResponse(html.replace("</head>", f"{meta}{title}</head>", 1))
    response["Content-Security-Policy"] = _policy(request)
    return kept_apart(response)


def _to_the_sign_in(request) -> HttpResponse:
    browser = sessions.new_secret()
    to = iri_to_uri(request.get_full_path())
    path = admin_sign_in(current_tenant(), sessions.digest(browser), to)
    if not path:
        return not_found()
    # On take.one, or on this very host where there is no other (a website's own server).
    alone = settings.TAKEONE_TENANCY == "single"
    there = path if alone else f"{origin(settings.TAKEONE_BASE_DOMAIN, request)}{path}"
    response = go(there)
    put(response, request, sessions.browser_cookie(), browser, sessions.BROWSER_AGE)
    return response


def panel_page(text: str) -> str:
    """`text` when it is an address of the panel on this host, else its start."""
    page = page_of(text)
    return page if is_admin(urlsplit(page).path) else START


def enter(request) -> HttpResponse:
    """Back from the sign-in, with a code."""
    if not is_visit(request):
        return not_found()
    token = sessions.buy(
        request.GET.get(CODE, ""),
        request.COOKIES.get(sessions.browser_cookie(), ""),
        request.COOKIES.get(sessions.session_cookie(), ""),
    )
    if token is None:
        return kept_apart(HttpResponse(NOT_SIGNED_IN, status=403))
    response = go(iri_to_uri(panel_page(request.GET.get("to", ""))))
    put(response, request, sessions.session_cookie(), token, sessions.COOKIE_AGE)
    put(response, request, sessions.browser_cookie(), "", 0)
    return response
