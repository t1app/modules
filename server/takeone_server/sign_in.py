"""Signing in to /admin on a website's own server: with a code by email, or with a link that the
server's command line gives (`manage.py admin EMAIL`), which also works without email.

**There is no password, on purpose.** On take.one one signs in on take.one, away from every
website. Here the website's own pages, which an AI wrote, are on the same host, and a browser
offers a saved password to every page of a host: a bad script could read it. A code is of no use
to it: it works once, for a few minutes, in the browser that asked.

What else keeps those scripts away:

- The page is ours: no script at all runs on it, and it sends only to itself (`_policy`).
- Only somebody who goes there gets it, and only its own form is believed: a script's request
  says of itself that it is one (`is_visit`, `_is_its_form`).
- It can't be framed, and a page that opens it as a window loses hold of it
  (Cross-Origin-Opener-Policy, takeone_admin.views).

What it can't keep off: a page of the website may look like this one and ask for the code. So the
email says where a code belongs."""

import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.html import escape
from django.utils.http import urlencode
from django.views.decorators.http import require_http_methods
from takeone_admin import sessions, views
from takeone_core.contracts.notify import email_visitor
from takeone_core.siteapi.limits import client_ip, under_limit
from takeone_core.tenancy.context import current_tenant
from takeone_core.themes.csp import style_hash

from .models import SignInCode

PATH = "/_tk/admin/sign-in"
HASH = re.compile(r"[0-9a-f]{64}")
CODE_AGE = timedelta(minutes=10)
CODE_TRIES = 5
ASKS = (10, 600)  # by one address: how many, in how many seconds
CODES = (20, 3600)  # for one admin, whoever asks. The command line's link always works.
WRONG = "This code isn't right, or it is too old. Ask for a new one."
TOO_MANY = "Too many tries. Please wait ten minutes."
BAD_LINK = "This link was used already, or it is too old."
SENT = "If this address may sign in, a code is on its way to it. It works in this browser only."
NO_EMAIL = (
    "This server can't send emails yet. For a link to sign in with, run this on the server: "
    "python manage.py admin you@example.com"
)
_STYLE = (
    "body{font:16px/1.5 system-ui,sans-serif;margin:0;min-height:100vh;display:grid;"
    "place-items:center;background:#f6f6f7;color:#18181b}"
    "form{display:grid;gap:.75rem;width:min(20rem,calc(100vw - 2rem));padding:1.5rem;"
    "background:#fff;border:1px solid #d4d4d8;border-radius:.75rem;box-sizing:border-box}"
    "h1{font-size:1.25rem;margin:0}label{display:grid;gap:.25rem;font-size:.875rem}"
    "input{font:inherit;padding:.5rem;border:1px solid #a1a1aa;border-radius:.5rem}"
    "button{font:inherit;font-weight:600;padding:.6rem;border:0;border-radius:.5rem;"
    "background:#18181b;color:#fff;cursor:pointer}p{margin:0;font-size:.875rem;color:#52525b}"
    "p[role=alert]{color:#b91c1c}a{color:inherit}"
)


# --- the hooks (takeone_core.contracts.platform) ---------------------------------------------


def address(website, browser_hash: str, to: str) -> str:
    """TAKEONE_ADMIN_SIGN_IN."""
    return f"{PATH}?{urlencode({'browser': browser_hash, 'to': views.panel_page(to)})}"


def _name_of(user) -> str:
    """What the user's sessions stand on: gone with `manage.py admin EMAIL --sign-out`."""
    return hashlib.sha256(user.get_session_auth_hash().encode()).hexdigest()


def still_signed_in(user_id: int, sign_in: str) -> bool:
    """TAKEONE_STILL_SIGNED_IN."""
    user = _admins().filter(pk=user_id).first()
    return user is not None and hmac.compare_digest(_name_of(user), sign_in)


def _admins():
    return get_user_model().objects.filter(is_active=True)


# --- the code --------------------------------------------------------------------------------


def _code_hash(code: str, browser_hash: str) -> str:
    return salted_hmac("takeone_server.sign_in", f"{code}:{browser_hash}").hexdigest()


def send_code(email: str, browser_hash: str) -> None:
    """The job behind the first form. The form says the same to everybody, and takes as long: who
    is an admin is found out only here."""
    user = _admins().filter(username=email).first()
    if user is None or not under_limit(f"admin:codes:{user.pk}", *CODES):
        return
    code = f"{secrets.randbelow(10**8):08d}"
    SignInCode.objects.filter(created_at__lt=timezone.now() - CODE_AGE).delete()
    SignInCode.objects.create(
        user=user, browser_hash=browser_hash, code_hash=_code_hash(code, browser_hash)
    )
    website = current_tenant().display_name
    text = (
        f"{code} is your code to sign in to the admin of {website}.\n\n"
        f"It works for ten minutes, at https://{settings.WEBSITE_DOMAIN}/admin in the browser "
        "where you asked for it. Type it nowhere else, and give it to nobody.\n\n"
        "You didn't ask for it? Then you can ignore this email.\n"
    )
    email_visitor(user.email, f"{code}: sign in to {website}", text, retry=False)


def _who_has(email: str, code: str, browser_hash: str):
    """The admin whose code this is, once; None for a wrong one, which counts as a try."""
    new_enough = timezone.now() - CODE_AGE
    with transaction.atomic():
        found = (
            SignInCode.objects.select_for_update()
            .filter(user__in=_admins().filter(username=email), browser_hash=browser_hash)
            .filter(created_at__gte=new_enough, tries__lt=CODE_TRIES)
            .order_by("-pk")
            .first()
        )
        if found is None:
            return None
        if not hmac.compare_digest(found.code_hash, _code_hash(code, browser_hash)):
            found.tries += 1
            found.save(update_fields=["tries"])
            return None
        user = found.user
        SignInCode.objects.filter(user=user).delete()
    return user


# --- the link --------------------------------------------------------------------------------


class _Links(PasswordResetTokenGenerator):
    """Django's: a link holds what the user was at that moment, their last sign-in too, so it
    works once, for settings.PASSWORD_RESET_TIMEOUT."""

    key_salt = "takeone_server.sign_in.link"

    def _make_hash_value(self, user, timestamp):
        """Django's takes the last sign-in to the second only: twice in one second is twice."""
        return f"{super()._make_hash_value(user, timestamp)}{user.last_login}"


_links = _Links()


def link_for(user) -> str:
    """A link that signs `user` in, for the server's command line."""
    local = settings.WEBSITE_DOMAIN == "localhost"
    origin = "http://localhost:8000" if local else f"https://{settings.WEBSITE_DOMAIN}"
    return f"{origin}{PATH}?{urlencode({'admin': user.pk, 'link': _links.make_token(user)})}"


def _by_link(request) -> HttpResponse:
    admin = request.GET.get("admin", "")
    user = _admins().filter(pk=admin).first() if re.fullmatch(r"\d{1,18}", admin) else None
    if user is None or not _links.check_token(user, request.GET["link"]):
        return _page(BAD_LINK, status=403)
    browser = sessions.new_secret()
    response = _signed_in(user, sessions.digest(browser), "")
    views.put(response, request, sessions.browser_cookie(), browser, sessions.BROWSER_AGE)
    return response


# --- the page --------------------------------------------------------------------------------


def _signed_in(user, browser_hash: str, to: str) -> HttpResponse:
    user.last_login = timezone.now()  # a link made before is spent
    user.save(update_fields=["last_login"])
    code = sessions.open_code(user.pk, _name_of(user), browser_hash)
    query = {views.CODE: code, "to": views.panel_page(to)}
    return views.go(f"/_tk/admin/enter?{urlencode(query)}")


def _is_its_form(request) -> bool:
    """The form was sent in a tab, from here. A browser that says nothing is an old one, or it
    is plain http: there the Origin has been checked (SameOriginWritesMiddleware)."""
    mode, dest = request.headers.get("Sec-Fetch-Mode"), request.headers.get("Sec-Fetch-Dest")
    if mode is None and dest is None:
        return not request.is_secure()
    return (mode, dest) == ("navigate", "document")


def _policy() -> str:
    return (
        f"default-src 'none'; style-src {style_hash(_STYLE)}; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )


def _page(problem: str = "", *, email: str = "", code: bool = False, status=200) -> HttpResponse:
    """`code`: it asks for the code that was sent to `email`, else for the email."""
    name, value = escape(current_tenant().display_name), escape(email)
    said = f'<p role="alert">{escape(problem)}</p>' if problem else ""
    if not settings.WEBSITE_SENDS_EMAIL:
        inside = f"<p>{escape(NO_EMAIL)}</p>"
    elif code:
        inside = (
            f'<p>{escape(SENT)}</p><input type="hidden" name="email" value="{value}">'
            '<label>Code <input name="code" inputmode="numeric" autocomplete="one-time-code" '
            'maxlength="20" required autofocus></label><button>Sign in</button>'
            f'<p><a href="{views.START}">Use another address, or ask for a new code</a></p>'
        )
    else:
        inside = (
            '<label>Email <input name="email" type="email" autocomplete="email" maxlength="254" '
            f'required autofocus value="{value}"></label><button>Send me a code</button>'
        )
    response = HttpResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{name}: Admin</title><style>{_STYLE}</style></head><body>"
        f'<form method="post"><h1>{name}</h1>{said}{inside}</form></body></html>',
        status=status,
    )
    response["Content-Security-Policy"] = _policy()
    return views.kept_apart(response)


@require_http_methods(["GET", "POST"])
def sign_in(request) -> HttpResponse:
    from .jobs import send_sign_in_code

    is_form = request.method == "POST"
    if not (_is_its_form(request) if is_form else views.is_visit(request)):
        return views.not_found()
    if not is_form and "link" in request.GET:
        return _by_link(request)
    browser_hash = request.GET.get("browser", "")
    if not HASH.fullmatch(browser_hash):
        return views.go(views.START)
    if not is_form or not settings.WEBSITE_SENDS_EMAIL:
        return _page()
    email = request.POST.get("email", "").strip().lower()[:254]
    if not under_limit(f"admin:sign-in:{client_ip(request)}", *ASKS):
        return _page(TOO_MANY, email=email, status=429)
    code = re.sub(r"\D", "", request.POST.get("code", ""))
    if "code" not in request.POST:
        send_sign_in_code.defer(email=email, browser_hash=browser_hash)
        return _page(email=email, code=True)
    user = _who_has(email, code, browser_hash)
    if user is None:
        return _page(WRONG, email=email, code=True, status=403)
    return _signed_in(user, browser_hash, request.GET.get("to", ""))
