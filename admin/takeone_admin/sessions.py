"""Who is signed in to this website's /admin. The website has its own sign-in, which opens
nothing but its panel; the account's (take.one's) never comes to this host.

1. /admin without a session gives the browser a secret of its own (`BROWSER`) and sends it to
   where one signs in (contracts.platform.admin_sign_in), with the secret's hash.
2. There, `open_code` makes a session for who is signed in, and a code: for that browser, once,
   within CODE_SECONDS.
3. Back here, `buy` gives a token for the code: the session's cookie.

A session lasts SESSION_AGE, and only while the sign-in it stands on does
(contracts.platform.still_signed_in): who signs out there is signed out here.

The cookie alone opens nothing, since the website's own scripts run on this host and their
requests carry it: `page_key` must come with it, and only the panel's page has that (views.py)."""

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from takeone_core.contracts.platform import still_signed_in

from .models import AdminSession

CODE_SECONDS = 60
SESSION_AGE = timedelta(days=14)
# The browser keeps the cookie longer than a sign-in may last, so that who signs in again goes on
# with the session as it was, the page's key too: a page that was left open can save what was
# typed in it. Until the session is SESSION_AGE old: then the key is a new one.
COOKIE_AGE = 30 * 24 * 60 * 60
BROWSER_AGE = 60 * 60  # as long as somebody may take to sign in

KEY_HEADER = "X-Admin-Key"


def _name(name: str) -> str:
    return f"__Host-{name}" if settings.TAKEONE_HOST_COOKIES else name


def session_cookie() -> str:
    return _name("tk_admin")


def browser_cookie() -> str:
    return _name("tk_admin_browser")


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def open_code(user_id: int, sign_in: str, browser_hash: str) -> str:
    """The code of a new session on the current website, for the browser with this secret."""
    code = new_secret()
    AdminSession.objects.create(
        user_id=user_id,
        sign_in=sign_in,
        code_hash=digest(code),
        browser_hash=browser_hash,
        page_key=new_secret(),
    )
    return code


def buy(code: str, browser: str, before: str) -> str | None:
    """The token for `code`, once and only for its own browser: shown by another one, or too
    late, it is spent. `before` is the token this browser had: the same person's session goes
    on."""
    with transaction.atomic():
        session = (
            AdminSession.objects.select_for_update()
            .filter(code_hash=digest(code), token_hash=None)
            .first()
        )
        if session is None:
            return None
        is_its_own = browser and hmac.compare_digest(session.browser_hash, digest(browser))
        now = timezone.now()
        if not is_its_own or session.created_at < now - timedelta(seconds=CODE_SECONDS):
            session.delete()
            return None
        token = new_secret()
        session.token_hash = digest(token)
        last = AdminSession.objects.filter(token_hash=digest(before)).first() if before else None
        if last is not None and last.user_id == session.user_id:
            if last.created_at >= now - SESSION_AGE:
                session.page_key, session.created_at = last.page_key, last.created_at
        session.save(update_fields=["token_hash", "page_key", "created_at"])
        if last is not None:
            last.delete()
    return token


def of(request) -> AdminSession | None:
    """The session of the request's cookie, while it holds."""
    token = request.COOKIES.get(session_cookie(), "")
    session = AdminSession.objects.filter(token_hash=digest(token)).first() if token else None
    if session is None or session.created_at < timezone.now() - SESSION_AGE:
        return None
    return session if still_signed_in(session.user_id, session.sign_in) else None


def of_the_page(request) -> AdminSession | None:
    """The same, for a request that only the panel's page can have made."""
    session = of(request)
    given = request.headers.get(KEY_HEADER, "")
    if session is None or not hmac.compare_digest(given.encode(), session.page_key.encode()):
        return None
    return session


def delete_expired() -> None:
    """A daily sweep: the sessions whose cookie is gone, and the codes nobody bought."""
    now = timezone.now()
    AdminSession.objects.filter(created_at__lt=now - timedelta(seconds=COOKIE_AGE)).delete()
    AdminSession.objects.filter(token_hash=None, created_at__lt=now - timedelta(hours=1)).delete()
