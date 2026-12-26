"""What a visitor does: send a file, then the form that names it. Every rule about it is here; the
door (api/site.py) only reads and answers."""

import functools
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from takeone_core import plans
from takeone_core.contracts import files
from takeone_core.contracts.modules import values
from takeone_core.siteapi.errors import SiteRateLimited
from takeone_core.siteapi.limits import network, under_limit
from takeone_core.tenancy.context import current_tenant

from . import proof
from .answers import WRONG, Part, Read, Wrong, read
from .limits import (
    DAY,
    DEFAULT_FILE_BYTES,
    FILE_BYTES,
    FILE_MAX,
    KEEP_MONTHS_MAX,
    KEPT_PER_FORM,
    KEPT_PER_SITE,
    KEPT_PER_VISITOR,
    UNNAMED_SECONDS,
)
from .models import Answer, Form, SentFile
from .notify import notify_owner_of
from .texts import FormTexts

AREA = "answers"  # the module's folder in the private storage (apps.py)
# Longer than any answer is kept: a file goes with its answer, and this is only the last resort.
LONGEST = timedelta(days=31 * (KEEP_MONTHS_MAX + 1))
LIMITED = "Too many messages. Try again later."


class Again(Exception):
    """The work of a proof is missing, or no longer good."""


@dataclass(frozen=True)
class Sent:
    """What came with a form besides its texts."""

    answers: dict
    page: str
    proof: str
    ip: str


def _hash(text: str) -> str:
    return sha256(text.encode()).hexdigest()


# --- a form -----------------------------------------------------------------------------------


def take(form: FormTexts, sent: Sent) -> None:
    """Keep the answers and email them to the owner. Raises NotThisForm, Wrong, Again and
    SiteRateLimited; then nothing is kept."""
    found = read(form, sent.answers)
    ticket = None
    if values("forms")["proof"]:
        ticket = proof.ticket_of(sent.proof, form.prefix)
        if not ticket:
            raise Again
    with transaction.atomic():
        kept = _form(form, found)
        answer = _answer(kept, found, sent.page, ticket)
        _take_files(form.prefix, answer, found)
        _check_limits(form.prefix, sent.ip)  # last: what is refused here or before isn't counted
        answer.parts = [{"label": part.label, "text": part.text} for part in found.parts]
        answer.words = "\n".join(part.text for part in found.parts)
        answer.save()
        transaction.on_commit(functools.partial(notify_owner_of, current_tenant(), answer.pk))


def _check_limits(prefix: str, ip: str) -> None:
    """The visitor's own limit first, so that one who is over it uses up nothing of the
    website's. A prefix may be as long as a key, so its hash is in the key."""
    here, form = f"forms:{current_tenant().schema_name}", _hash(prefix)
    for key, (most, seconds) in (
        (f"{here}:ip:{form}:{network(ip)}", KEPT_PER_VISITOR),
        (f"{here}:form:{form}", KEPT_PER_FORM),
        (f"{here}:site", KEPT_PER_SITE),
    ):
        if not under_limit(key, most, seconds):
            raise SiteRateLimited(LIMITED, retry_after=seconds)


def _form(form: FormTexts, found: Read) -> Form:
    """The form's row, with every label that this answer brings."""
    kept, _ = Form.objects.select_for_update().get_or_create(
        prefix=form.prefix, defaults={"name": form.name}
    )
    asked = kept.questions + [label for label in columns_of(found) if label not in kept.questions]
    if (kept.name, kept.questions) != (form.name, asked):
        kept.name, kept.questions = form.name, asked
        kept.save()
    return kept


def columns_of(found: Read) -> list[str]:
    return [column for column, _ in in_columns([(p.label, p.text) for p in found.parts])]


def in_columns(parts: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The parts with a name for each that no other has, as the columns of a sheet need it: a
    second "Name" is "Name (2)"."""
    seen: dict[str, int] = {}
    out = []
    for label, text in parts:
        seen[label] = seen.get(label, 0) + 1
        out.append((label if seen[label] == 1 else f"{label} ({seen[label]})", text))
    return out


def _answer(form: Form, found: Read, page: str, ticket: str | None) -> Answer:
    try:
        with transaction.atomic():
            return Answer.objects.create(
                form=form,
                parts=[],
                name=found.name,
                email=found.email,
                phone=found.phone,
                page=page,
                ticket=ticket,
            )
    except IntegrityError:  # this work was used already
        raise Again from None


# --- files ------------------------------------------------------------------------------------


def send_file(form: FormTexts, upload) -> dict:
    """Keep a file until its form names it: the token that only its sender learns. Raises NotTaken
    and SiteRateLimited."""
    checked = files.check(upload, FILE_MAX)
    token = token_urlsafe(32)
    # Its row first, so that files sent at the same moment count each other.
    row = SentFile.objects.create(
        form=form.prefix, token_hash=_hash(token), name=checked.name, size=checked.size
    )
    try:
        since = timezone.now() - timedelta(seconds=DAY)
        today = SentFile.objects.filter(created_at__gte=since).aggregate(all=Sum("size"))["all"]
        if today > plans.limit(current_tenant(), FILE_BYTES, DEFAULT_FILE_BYTES):
            raise SiteRateLimited(LIMITED, retry_after=DAY)  # no more files today
        until = timezone.now() + timedelta(seconds=UNNAMED_SECONDS)
        row.file_id = files.keep(AREA, checked, until)
        row.save(update_fields=["file_id"])
    except BaseException:
        row.delete()
        raise
    return {"token": token, "name": checked.name, "size": checked.size}


def _take_files(prefix: str, answer: Answer, found: Read) -> None:
    """Give the answer the files it names: those sent for this form that wait for one. Raises
    Wrong for a field whose file isn't there any more."""
    if not found.files:
        return
    waiting = {
        row.token_hash: row
        for row in SentFile.objects.select_for_update()
        .filter(token_hash__in=[_hash(t) for t in found.files], form=prefix, answer=None)
        .order_by("pk")
    }
    there = files.keep_until(
        [row.file_id for row in waiting.values() if row.file_id], timezone.now() + LONGEST
    )
    gone = {}
    for part in found.parts:
        rows = [waiting.get(_hash(token)) for token in part.files]
        if any(row is None or row.file_id not in there for row in rows):
            gone[part.name] = WRONG
            continue
        _give(answer, part, rows)
    if gone:
        raise Wrong(gone)


def _give(answer: Answer, part: Part, rows: list[SentFile]) -> None:
    if not rows:
        return
    part.text = ", ".join(row.name for row in rows)
    for row in rows:
        row.answer = answer
        row.save(update_fields=["answer"])
