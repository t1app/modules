"""The proof of work, in place of a foreign CAPTCHA: a visitor's browser finds numbers that are
slow to find and quick to check, so whoever sends thousands of forms pays for each. The browser's
part is packages/kit/src/shared/form/proof.ts, and packages/kit/src/forms/REFERENCE.md, HumanCheck,
says what both do.

A ticket is signed, for one form of one website, and good for LASTS seconds and one form that is
taken: its random part is kept with the answer (`Answer.ticket`, unique), in the step that keeps the
answer. After a refusal the same work counts again.

How much: PUZZLES of BITS each are about 98,000 tries on average. Measured in Chromium
(2026-12-25): a fifth of a second on a computer, and 1.3 seconds with its processor slowed six
times, 1.7 at worst, as a slow phone is."""

import re
import secrets
from hashlib import sha256

from django.core import signing
from takeone_core.tenancy.context import current_tenant

PUZZLES = 24
BITS = 12
LASTS = 600

_SALT = "takeone_forms.proof"
_NUMBER = re.compile(r"0|[1-9][0-9]{0,15}")


def challenge(form: str) -> dict:
    """The work for one sending of `form`."""
    ticket = {"s": current_tenant().schema_name, "f": form, "n": secrets.token_hex(16)}
    token = signing.dumps(ticket, salt=_SALT)
    return {"token": token, "puzzles": PUZZLES, "bits": BITS, "lasts": LASTS}


def ticket_of(answer: str, form: str) -> str:
    """The random part of the ticket that `answer` did the work for; "" when it isn't one of ours
    for this form, is over, or the work isn't done."""
    token, *numbers = answer.split(" ")
    try:
        ticket = signing.loads(token, salt=_SALT, max_age=LASTS)
    except signing.BadSignature:
        return ""
    if (ticket["s"], ticket["f"]) != (current_tenant().schema_name, form):
        return ""
    return ticket["n"] if _solved(token, numbers) else ""


def _solved(token: str, numbers: list[str]) -> bool:
    if len(numbers) != PUZZLES or not all(_NUMBER.fullmatch(n) for n in numbers):
        return False
    for i, n in enumerate(numbers):
        key = sha256(f"{token} {i}".encode()).hexdigest()[:32]
        if int.from_bytes(sha256(f"{key}{n}".encode()).digest()[:4]) >> (32 - BITS):
            return False
    return True
