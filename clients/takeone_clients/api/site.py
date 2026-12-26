"""The visitors' door of the module, on the website's host: the link at the end of every rule's
email (unsubscribe.py).

- `GET /_tk/api/clients/stop/<token>`: a small page with one button, and nothing changes: a
  mail program that opens links to check them must stop nobody.
- `POST /_tk/api/clients/stop/<token>`: stops the emails, and answers the same page saying so.
  The reader's mail program sends it by itself (RFC 8058, `List-Unsubscribe=One-Click` in the
  body), from no page of ours and without the site's CSRF token, so this view marks itself
  `@cross_origin_exempt`: the signed token is its authority (docs/decisions/security.md). The
  site door then asks it for no CSRF token, and keeps it open while the website is offline.

Both stay open while the module is off and while the pre-launch gate is on: a
person can always stop the emails, whatever the owner switched. Nothing is sent then anyway.

A token that isn't one (forged, changed, another website's) gets the same page and the same
answer, and changes nothing: the door tells nobody which tokens are good."""

from html import escape

from django.http import HttpResponse
from ninja import Router
from takeone_core.contracts.platform import site_address, site_details
from takeone_core.security.fetch_metadata import cross_origin_exempt
from takeone_core.siteapi.limits import limit
from takeone_core.siteapi.marks import open_while_off
from takeone_core.tenancy.context import current_tenant

from .. import unsubscribe
from ..rules import website_language

router = Router(tags=["clients"])

PER_ADDRESS = (30, 60)  # a reader presses once; a mail program checks a link or two
PER_SITE = (1200, 60)

# The page's words, by language; English when the website's isn't here.
WORDS = {
    "en": {
        "title": "Stop these emails",
        "ask": "Press the button, and {name} sends you no more of these emails.",
        "button": "Stop these emails",
        "done": "Done: {name} sends you no more of these emails.",
    },
}

PAGE = """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{title}</title>
<style>
body {{ font: 16px/1.5 system-ui, sans-serif; margin: 0; padding: 48px 16px; color: #1a1a1a;
  background: #fafafa; }}
main {{ max-width: 28rem; margin: 0 auto; }}
button {{ font: inherit; padding: 10px 18px; border: 0; border-radius: 6px; color: #fff;
  background: #1a1a1a; cursor: pointer; }}
</style>
</head>
<body>
<main>
<h1>{title}</h1>
{body}
</main>
</body>
</html>
"""
FORM = """<p>{ask}</p>
<form method="post">
<input type="hidden" name="List-Unsubscribe" value="One-Click">
<button type="submit">{button}</button>
</form>"""


def page(*, done: bool) -> HttpResponse:
    tenant = current_tenant()
    language = website_language()
    words = WORDS.get(language) or WORDS["en"]
    lang = language if language in WORDS else "en"
    name = escape(site_details(tenant).name or site_address(tenant) or "This website")
    if done:
        body = f"<p>{escape(words['done']).replace('{name}', name)}</p>"
    else:
        body = FORM.format(
            ask=escape(words["ask"]).replace("{name}", name), button=escape(words["button"])
        )
    response = HttpResponse(
        PAGE.format(lang=lang, title=escape(words["title"]), body=body),
        content_type="text/html; charset=utf-8",
    )
    # The token is in the address: no other page may learn it, frame it or keep it.
    response["Referrer-Policy"] = "no-referrer"
    response["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    )
    response["X-Robots-Tag"] = "noindex"
    response["Cache-Control"] = "no-store"
    return response


@router.get("/clients/stop/{token}")
@open_while_off
@limit("clients-stop-page", per_ip=PER_ADDRESS, per_site=PER_SITE)
def stop_page(request, token: str):
    """The page with the button; it changes nothing."""
    return page(done=False)


# The one-press unsubscribe (RFC 8058) comes from the reader's mail program, without the site's
# CSRF token, and webmail POSTs from its own origin; the signed token is what authorises it.
@router.post("/clients/stop/{token}")
@cross_origin_exempt
@open_while_off
@limit("clients-stop", per_ip=PER_ADDRESS, per_site=PER_SITE)
def stop(request, token: str):
    """Stops the emails of the client the token names; the same answer for any token."""
    unsubscribe.stop(token)
    return page(done=True)
