"""Codes that prove who reads an inbox: `ask(request, email)` emails a 6-digit code, and
`check(email, code)` says whose it is.

- A code lasts 10 minutes and allows 5 tries; the 6th is refused even when right.
- An email allows 20 wrong tries a day (a fixed UTC-day window), across its codes and across
  every website (the count is in the shared rate-window store, keyed by an HMAC of the email,
  never the address). Past that, `check` refuses even the right code and `ask` sends nothing,
  until the day ends.
- `ask` never says what it did. It sends nothing for a malformed email, or past a limit: 5 per
  email an hour across every website, 20 per IP an hour, and per website a day the larger of 500
  and twice its visitors. The first one past the website's limit emails its owner (notify.py).
- A new code for an email deletes that email's older unused codes, so only the newest works.
- Only an HMAC of the code (keyed with SECRET_KEY, bound to the email) is stored.
- Every failure is the same CodeInvalid, whatever the reason.
- Core sends the email, with the website's contact email as reply-to
  (`takeone_core.contracts.notify`), once: a code is of no use later, and the visitor can ask for
  a new one. Its subject never names the website (an owner chooses the title, and take.one's
  sender must not carry it to any inbox): the name is only in the plain-text body. A failure is
  logged by its kind only, never the address.

`check` counts a wrong try in a transaction of its own, so never call it inside another one: a
refused try must stay counted."""

import hashlib
import hmac
import logging
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest
from django.template.loader import render_to_string
from django.utils import timezone
from takeone_core.contracts.notify import email_visitor
from takeone_core.contracts.platform import site_name
from takeone_core.siteapi.errors import NoClientIp
from takeone_core.siteapi.limits import client_ip, hits, network, under_limit
from takeone_core.tenancy.context import current_tenant

from ...models import Visitor
from ...service import normalise_email
from . import notify
from .errors import CodeInvalid
from .models import SignInCode

logger = logging.getLogger("takeone.visitors.email")

CODE_DIGITS = 6
CODE_LIFETIME = timedelta(minutes=10)
MAX_ATTEMPTS = 5
HOUR = 60 * 60
DAY = 24 * HOUR
WRONG_TRIES = (20, DAY)  # wrong tries per email a day, on every website
PER_EMAIL = (5, HOUR)
SEND_PER_IP = (20, HOUR)
SEND_PER_SITE_MIN = 500  # a day; or twice the website's visitors, if more
# For every address that takes a code (siteapi.limits.limit), counted together.
TRIES_SCOPE = "visitors-verify"
TRY_PER_IP = (30, HOUR)
TRY_PER_SITE = (3000, HOUR)
SUBJECT = "Your sign-in code"
_NOT_DIGITS = re.compile(r"\D")


def code_hash(email: str, code: str) -> str:
    """The keyed hash stored for `code` sent to `email`."""
    message = f"visitors.code:{email}:{code}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()


def email_key(scope: str, email: str) -> str:
    """A rate-limit key for `email` under `scope`: an HMAC of the address, never the
    address, and no website in it, so it counts across every website."""
    digest = hmac.new(
        settings.SECRET_KEY.encode(), f"visitors.limit:{email}".encode(), hashlib.sha256
    ).hexdigest()
    return f"api:visitors-{scope}:email:{digest}"


def locked(email: str) -> bool:
    """Whether `email` has used up its wrong tries for the day."""
    return hits(email_key("wrong", email), WRONG_TRIES[1]) >= WRONG_TRIES[0]


def site_cap() -> int:
    """The website's daily sends: 500, or twice its visitors when that is more."""
    return max(SEND_PER_SITE_MIN, 2 * Visitor.objects.count())


def _may_send(request: HttpRequest, email: str) -> bool:
    """Count this send per IP, per website and per email (each only while the ones before it
    allow it); whether all three allow it."""
    try:
        ip = client_ip(request)
    except PermissionDenied:  # no client IP (the header is missing or no address)
        raise NoClientIp() from None
    schema = current_tenant().schema_name
    if not under_limit(f"api:visitors-send:ip:{schema}:{network(ip)}", *SEND_PER_IP):
        return False
    cap = site_cap()
    if not under_limit(f"api:visitors-send:site:{schema}", cap, DAY):
        notify.daily_limit_reached(cap)
        return False
    return under_limit(email_key("send", email), *PER_EMAIL)


def ask(request: HttpRequest, raw_email) -> None:
    """Email a new code to the address, unless a limit is reached; the caller answers the same
    either way."""
    email = normalise_email(raw_email)
    if email is not None and _may_send(request, email):
        send(email)


def send(raw_email: str) -> None:
    """Email a new code; nothing for a malformed address or one that is locked."""
    email = normalise_email(raw_email)
    if email is None or locked(email):
        return
    code = f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"
    with transaction.atomic():
        SignInCode.objects.filter(email=email, used=False).delete()
        SignInCode.objects.create(
            email=email, code_hash=code_hash(email, code), expires=timezone.now() + CODE_LIFETIME
        )
    _deliver(email, code)


def check(raw_email, raw_code) -> str:
    """The email that the code proves, or CodeInvalid. Non-digits in the code are ignored
    ("123 456"). A code proves it once."""
    email = normalise_email(raw_email)
    code = _NOT_DIGITS.sub("", raw_code[:64]) if isinstance(raw_code, str) else ""
    if email is None or len(code) != CODE_DIGITS:
        raise CodeInvalid()
    with transaction.atomic():
        row = (
            SignInCode.objects.select_for_update()
            .filter(email=email, used=False, expires__gt=timezone.now())
            .order_by("-created", "-pk")
            .first()
        )
        if row is None or row.attempts >= MAX_ATTEMPTS or locked(email):
            matched = False
        else:
            row.attempts += 1
            matched = hmac.compare_digest(row.code_hash, code_hash(email, code))
            row.used = matched
            row.save(update_fields=["attempts", "used"])
            if not matched:
                under_limit(email_key("wrong", email), *WRONG_TRIES)
    if not matched:  # raised after the commit, so the try is counted
        raise CodeInvalid()
    return email


def _deliver(email: str, code: str) -> None:
    tenant = current_tenant()
    try:
        email_visitor(
            email,
            SUBJECT,
            render_to_string(
                "takeone_visitors/email_code/code.txt",
                {"code": code, "site": site_name(tenant), "minutes": 10},
            ),
            retry=False,
        )
    except Exception as error:  # its text may carry the address: only its kind
        logger.error("visitors.send_code failed tenant=%s error=%s", tenant, type(error).__name__)
