"""The rules of a password.

- `check(email, password)` gives the kept password that it is. An address without a visitor or
  without a password, and a wrong password, take the same time and get the same PasswordWrong:
  nobody learns who has a profile here.
- An address allows 20 tries an hour on a website, right ones too, counted before the password is
  looked at, so that tries sent at once don't slip through. Past that it is refused (429) the same
  way whether or not there is such a visitor. They can still come in with a code.
- `set_for(visitor, password)` keeps only its hash. At least 8 characters without the spaces around
  them, not only numbers, none of the 20,000 most used, and not the email itself. The caller has
  seen that the address is theirs. The address gets an email that says so (`tell`), so that somebody
  who read the inbox once can't make themselves a way in unnoticed.
- A session that a password opens is made while its row is locked (`hold`), and a new password locks
  the same row and then ends the other sessions: so a sign-in with the old one, under way
  meanwhile, is refused or its session goes too.
- The same letter can be written in two ways, and keyboards differ in it: both count as one (NFKC).
"""

import logging
import time
import unicodedata

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import (
    CommonPasswordValidator,
    MinimumLengthValidator,
    NumericPasswordValidator,
)
from django.core.exceptions import ValidationError
from django.template.loader import render_to_string
from takeone_core.contracts.notify import email_visitor
from takeone_core.contracts.platform import site_name
from takeone_core.siteapi.errors import RATE_LIMITED_MESSAGE, SiteRateLimited
from takeone_core.siteapi.limits import under_limit
from takeone_core.tenancy.context import current_tenant

from ...models import Visitor
from ...service import normalise_email
from ..email_code.codes import email_key
from .errors import PasswordWeak, PasswordWrong
from .models import VisitorPassword

logger = logging.getLogger("takeone.visitors.password")

SUBJECT = "Your password was changed"  # never the website's name: see email_code/codes.py
MIN_LENGTH = 8
MAX_LENGTH = 256  # hashing a longer one costs time and helps nobody
HOUR = 60 * 60
TRIES = (20, HOUR)  # per email, on one website
_RULES = (
    MinimumLengthValidator(MIN_LENGTH),
    CommonPasswordValidator(),
    NumericPasswordValidator(),
)


def _one_spelling(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


def require_strong(raw_email, password: str) -> None:
    """Raises PasswordWeak. It says the same for any address, so it may be asked first."""
    password = _one_spelling(password)
    email = normalise_email(raw_email) or ""
    if len(password.strip()) < MIN_LENGTH or len(password) > MAX_LENGTH:
        raise PasswordWeak()
    if password.lower() in (email, email.partition("@")[0]):
        raise PasswordWeak()
    try:
        for rule in _RULES:
            rule.validate(password)
    except ValidationError:
        raise PasswordWeak() from None


def check(raw_email, password: str) -> VisitorPassword:
    """The kept password that it is, or PasswordWrong."""
    email = normalise_email(raw_email)
    password = _one_spelling(password)
    if email is None or len(password) > MAX_LENGTH:
        raise PasswordWrong()
    key = f"{email_key('password', email)}:{current_tenant().schema_name}"
    if not under_limit(key, *TRIES):
        raise SiteRateLimited(RATE_LIMITED_MESSAGE, retry_after=HOUR - time.time() % HOUR)
    kept = VisitorPassword.objects.select_related("visitor").filter(visitor__email=email).first()
    if kept is None:
        make_password(password)  # as long as checking one takes
        raise PasswordWrong()

    def keep_newer(raw: str) -> None:  # Django's hash has got slower since
        newer = make_password(raw)
        if VisitorPassword.objects.filter(pk=kept.pk, hash=kept.hash).update(hash=newer):
            kept.hash = newer

    if not check_password(password, kept.hash, setter=keep_newer):
        raise PasswordWrong()
    return kept


def hold(checked: VisitorPassword) -> None:
    """Locks what `check` gave for the rest of the transaction; PasswordWrong when it was changed or
    is gone since."""
    if not VisitorPassword.objects.select_for_update().filter(pk=checked.pk, hash=checked.hash):
        raise PasswordWrong()


def set_for(visitor: Visitor, password: str) -> None:
    VisitorPassword.objects.update_or_create(
        visitor=visitor, defaults={"hash": make_password(_one_spelling(password))}
    )


def tell(visitor: Visitor) -> None:
    """Says to the visitor's address that a password was chosen. Never raises."""
    tenant = current_tenant()
    try:
        email_visitor(
            visitor.email,
            SUBJECT,
            render_to_string("takeone_visitors/password/changed.txt", {"site": site_name(tenant)}),
        )
    except Exception as error:  # its text may carry the address: only its kind
        logger.error(
            "visitors.tell_password failed tenant=%s error=%s", tenant, type(error).__name__
        )
