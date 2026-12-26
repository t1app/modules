"""The widget with Admin on a live website (packages/kit/src/tools), for those who manage it.

A website doesn't know who is signed in at take.one, and its pages are cached for everybody
alike. So the owner's browser holds a note, a cookie of the website's own host, and the page
draws the widget where it finds one; a visitor's page loads nothing for it. The note says only
"show the widget", which is a link: whoever follows it is asked who they are.

- `/_tk/tools?tk_tools_pass=<pass>&to=<page>`: puts the note and goes on to the page. The pass
  comes from take.one (`make_pass`, control/open_website.py), which checked the membership. It is
  signed, for one host and PASS_MAX_AGE seconds; without a good one the page opens all the same.

The widget leads to `/admin?from=<page>` (takeone_admin), which then knows the way back.
"""

import re

from django.conf import settings
from django.core import signing
from django.http import HttpResponse, HttpResponseNotFound, HttpResponseRedirect
from django.utils.encoding import iri_to_uri

from takeone_core.tenancy.resolve import normalize_host

PARAM = "tk_tools_pass"  # its value never reaches the access log (hub/access_log.py)
SALT = "takeone_core.themes.tools"
PASS_MAX_AGE = 60  # seconds: the browser follows the redirect at once
COOKIE_MAX_AGE = 30 * 24 * 60 * 60
PAGE_MAX = 2000
_PAGE = re.compile(r"/(?![/\\])[^\\\x00-\x20\x7f]*")


def cookie_name() -> str:
    """Of the note, which the kit reads (packages/kit/src/tools/index.ts): so it isn't HttpOnly."""
    return "__Host-tk_tools" if settings.TAKEONE_HOST_COOKIES else "tk_tools"


def make_pass(host: str) -> str:
    return signing.dumps({"h": normalize_host(host)}, salt=SALT)


def page_of(text: str) -> str:
    """`text` when it is a page of this same website (a path, perhaps with a query), else "/"."""
    return text if len(text) <= PAGE_MAX and _PAGE.fullmatch(text) else "/"


def _pass_ok(request) -> bool:
    try:
        data = signing.loads(request.GET.get(PARAM, ""), salt=SALT, max_age=PASS_MAX_AGE)
    except signing.BadSignature:
        return False
    return isinstance(data, dict) and data.get("h") == normalize_host(request.get_host())


def _go(address: str) -> HttpResponse:
    response = HttpResponseRedirect(address)
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"  # the pass is in this address
    return response


def _not_found() -> HttpResponse:
    return HttpResponseNotFound("Not found", content_type="text/plain; charset=utf-8")


def show_tools(request) -> HttpResponse:
    if request.method != "GET":
        return _not_found()
    response = _go(iri_to_uri(page_of(request.GET.get("to", ""))))
    if _pass_ok(request):
        response.set_cookie(
            cookie_name(),
            "1",
            max_age=COOKIE_MAX_AGE,
            path="/",
            domain=None,
            httponly=False,
            samesite="Lax",
            secure=settings.SESSION_COOKIE_SECURE or request.is_secure(),
        )
    return response
