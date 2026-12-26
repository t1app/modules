"""Sending an email to a website's owner, a visitor or a client (modules reach it through
`takeone_core.contracts.notify`).

The first try is made at once, through the website's sender (`contracts.notify.senders`; core's
own SMTP, smtp.py, when no module names one or the one named fails to). A second copy is worse
than a lost email, so only a try the sender answers "later" for is made again: after 1, 5, 30
and 120 minutes (RETRY_AFTER), then given up (`notify.failed`). "refused" is not tried again
(`notify.failed`), nor "unknown", which may have been sent (`notify.unknown`).

An email to be tried again waits in OutgoingEmail, and its job gets only the row's id. The
job claims the row, committed, before it sends: a claimed row is never sent by another run.
Every try carries the same key (the Message-ID). Before an email to a client is tried again,
the module that keeps the clients is asked whether they may still be emailed
(`contracts.notify.may_still_email`): one who stopped meanwhile gets nothing.

An email to a client (`email_client`) is signed with the website's details, carries the
headers of a one-press unsubscribe and its own sender, and counts towards the website's
limit of a day (ClientEmailDay), taken before the first try.

Nothing here raises to the caller, and a log line holds only the kind of a failure and the
server's reply code: an error's own text may carry an address.
"""

import enum
import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import make_msgid
from django.core.mail.utils import DNS_NAME
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Now
from django.utils import timezone

from takeone_core.contracts.notify import (
    Message,
    Sender,
    SendResult,
    Sent,
    may_still_email,
    senders,
)
from takeone_core.contracts.platform import (
    SiteDetails,
    site_address,
    site_details,
    site_email,
    site_owner,
)
from takeone_core.plans import limit
from takeone_core.tenancy.context import current_tenant

from .models import ClientEmailDay, OutgoingEmail
from .smtp import SMTP

logger = logging.getLogger("takeone.notify")

RETRY_AFTER = tuple(timedelta(minutes=m) for m in (1, 5, 30, 120))  # after each failed try
# Seconds one wait for the mail server may take, and a whole try. The first try runs inside a
# web request, and gunicorn kills a worker after 30 seconds (its default: deploy/Dockerfile
# sets no --timeout). A paid order sends two emails in one request, so two whole tries must
# stay well below that, or the second is never stored.
FIRST_TRY = (4, 8)
LATER_TRY = (30, 300)  # in the job; well below CLAIM_LASTS
KEEP = timedelta(hours=22)  # with the hourly sweep: 24 hours at most
CLAIM_LASTS = timedelta(hours=1)  # a try claimed for longer died: given up
# The emails to clients a website may send a day when its plan sets no number: one website's
# mailing can't spoil the sending address for all (a guess; docs/specs/
# 2026-12-26-clients-and-follow-ups-design.md, part 6).
CLIENT_EMAILS_PER_DAY = 200


class Result(enum.Enum):
    SENT = "sent"
    LATER = "later"  # nothing was sent, and it may work later
    FAILED = "failed"  # nothing was sent, and it won't work later
    UNKNOWN = "unknown"  # it may have been sent


SENDER_CHANGED = "sender_changed"  # a later try found another sender than the first's

# A sender's outcome as core's result.
RESULT = {
    "sent": Result.SENT,
    "later": Result.LATER,
    "refused": Result.FAILED,
    "unknown": Result.UNKNOWN,
}


def email_owner(subject: str, text: str, reply_to: str = "", to: str = "") -> None:
    try:
        tenant = current_tenant()
        if not to:
            owner = site_owner(tenant) if tenant is not None else None
            to = owner.email if owner is not None else ""
        if not to:
            logger.warning("notify.no_owner tenant=%s", tenant)
            return
        _first_try(to, subject, text, reply_to, retry=True)
    except Exception as error:
        _log_failed(error)


def email_visitor(to: str, subject: str, text: str, retry: bool = True) -> None:
    try:
        tenant = current_tenant()
        reply_to = site_email(tenant) if tenant is not None else ""
        _first_try(to, subject, text, reply_to, retry=retry)
    except Exception as error:
        _log_failed(error)


# What `email_client` answers for each result of its first try.
CLIENT_ANSWER: dict[Result, SendResult] = {
    Result.SENT: "sent",
    Result.LATER: "later",
    Result.FAILED: "refused",
    Result.UNKNOWN: "unknown",
}


def email_client(
    to: str, subject: str, text: str, *, unsubscribe_url: str, footer: str
) -> SendResult:
    """As `contracts.notify.email_client` says. Whether the website is published, and whether
    the client may be emailed, the caller checks (`site_details(...).published`); not here."""
    try:
        tenant = current_tenant()
        details = site_details(tenant)
        signed = _signed(text, footer, details, unsubscribe_url)
        if not _count_client_email(tenant):
            logger.warning("notify.limit tenant=%s", tenant)
            return "limit"
        result, sent = _first_try(
            to,
            subject,
            signed,
            site_email(tenant),
            retry=True,
            headers={
                "List-Unsubscribe": f"<{unsubscribe_url}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            },
            from_email=_client_sender(tenant, details.name),
            for_client=True,
        )
        if result is Result.FAILED and sent.error == "account":
            return "account"  # the account's refusal, not the address's
        return CLIENT_ANSWER[result]
    except Exception as error:  # it may have been sent, and a second copy is worse than none
        _log_failed(error)
        return "unknown"


def _count_client_email(tenant) -> bool:
    """Count one more email to a client today (UTC); False, counting none, once the day's
    limit is reached. The day's row is locked, so two senders can't both take the last one."""
    allowed = limit(tenant, "client_emails_per_day", CLIENT_EMAILS_PER_DAY)
    today = ClientEmailDay.today()
    with transaction.atomic():
        ClientEmailDay.objects.filter(day__lt=today).delete()  # only today's row is kept
        ClientEmailDay.objects.get_or_create(day=today)
        day = ClientEmailDay.objects.select_for_update().get(day=today)
        if day.count >= allowed:
            return False
        day.count += 1
        day.save(update_fields=["count"])
    return True


def _client_sender(tenant, name: str) -> str:
    """TAKEONE_CLIENT_FROM_EMAIL with the website's name for `{name}`, kept from breaking the
    address; without a name its host, else "A website". "" (DEFAULT_FROM_EMAIL) only without
    the setting: an email to a client never goes from the address of sign-up codes."""
    sender = getattr(settings, "TAKEONE_CLIENT_FROM_EMAIL", "")
    if not sender:
        return ""

    def clean(text: str) -> str:
        return " ".join("".join(c for c in text if c.isprintable() and c not in '<>",').split())

    if "{name}" in sender:
        name = clean(name) or clean(site_address(tenant)) or "A website"
        sender = sender.replace("{name}", name)
    return sender


def _signed(text: str, footer: str, details: SiteDetails, unsubscribe_url: str) -> str:
    """`text` with the signature: why they get it, who sends it (what of the website's name and
    address it has) and the link to stop."""
    who = ", ".join(part for part in (details.name, details.address) if part)
    return "\n".join((f"{text}\n\n-- ", footer, *([who] if who else []), unsubscribe_url))


def _first_try(
    to: str,
    subject: str,
    text: str,
    reply_to: str,
    *,
    retry: bool,
    headers: dict[str, str] | None = None,
    from_email: str = "",
    for_client: bool = False,
) -> tuple[Result, Sent]:
    """The first try, made at once, and stored for the next when it may work later and
    `retry` (LATER means stored then); how it went, and the sender's own answer. `headers`
    and `from_email` ("" is DEFAULT_FROM_EMAIL) go with every try."""
    email = OutgoingEmail(
        to=to,
        reply_to=reply_to,
        subject=str(subject),
        text=str(text),
        message_id=make_msgid(domain=DNS_NAME),
        headers=headers or {},
        from_email=from_email,
        for_client=for_client,
    )
    sent = _send(email, FIRST_TRY)
    result = RESULT[sent.outcome]
    if result is Result.LATER and retry:
        _wait(email, sent)
    elif result is not Result.SENT:
        _log(result, sent)
    return result, sent


def _wait(email: OutgoingEmail, sent: Sent) -> None:
    """Store `email` for its next try and queue the job, both or neither."""
    from .jobs import send_email_again

    tenant = current_tenant()
    email.due = timezone.now() + RETRY_AFTER[email.tries - 1]
    email.claimed_at = None
    with transaction.atomic():
        # force_update: a row the sweep deleted meanwhile stays deleted
        email.save(force_update=email.pk is not None)
        send_email_again.configure(schedule_at=email.due).defer(
            schema_name=tenant.schema_name, email_id=email.pk
        )
    logger.warning(
        "notify.later tenant=%s email=%s tries=%s error=%s code=%s",
        tenant,
        email.pk,
        email.tries,
        sent.error,
        sent.code,
    )


def try_again(email_id: int) -> None:
    """The job's work: the next try of the waiting email `email_id`. Nothing when it is
    gone, claimed by another run, or not due yet (a later job has it); nothing either, and
    the email goes, when it is to a client who may no longer be emailed."""
    try:
        with transaction.atomic(durable=True):  # the claim is committed before the sending
            claimed = OutgoingEmail.objects.filter(
                pk=email_id, claimed_at=None, due__lte=Now()
            ).update(claimed_at=timezone.now())
        if not claimed:
            return
        email = OutgoingEmail.objects.get(pk=email_id)
        if email.for_client and not may_still_email(email.to):
            logger.info("notify.no_longer tenant=%s email=%s", current_tenant(), email.pk)
            email.delete()
            return
        email.tries += 1
        sent = _send(email, LATER_TRY)
        if sent.error == SENDER_CHANGED:
            logger.error("notify.sender_changed tenant=%s email=%s", current_tenant(), email.pk)
            email.delete()
            return
        result = RESULT[sent.outcome]
        if result is Result.LATER and email.tries <= len(RETRY_AFTER):
            _wait(email, sent)
            return
        if result is not Result.SENT:
            _log(result, sent, email.pk)
        email.delete()
    except Exception as error:  # a row left claimed is given up by the sweep
        _log_failed(error)


def sweep() -> int:
    """Delete the current website's emails that waited too long (KEEP), and those whose try died
    while it was sending (sent or not, nobody knows); how many."""
    now = timezone.now()
    removed, _ = OutgoingEmail.objects.filter(
        Q(created_at__lt=now - KEEP) | Q(claimed_at__lt=now - CLAIM_LASTS)
    ).delete()
    if removed:
        logger.error("notify.given_up tenant=%s emails=%s", current_tenant(), removed)
    return removed


# --- one try -------------------------------------------------------------------------------


def _sender() -> Sender:
    """The current website's sender: the one a module names, else core's SMTP."""
    chosen = senders()
    if chosen is not None:
        try:
            found = chosen.sender()
        except Exception as error:  # the email still goes, the way it always could
            logger.error("notify.no_sender error=%s", type(error).__name__)
            found = None
        if found is not None:
            return found
    return SMTP


def _send(email: OutgoingEmail, timeouts: tuple[float, float]) -> Sent:
    """One try through the sender, within `timeouts` (one wait, the whole try)."""
    message = Message(
        from_email=email.from_email or settings.DEFAULT_FROM_EMAIL,
        to=email.to,
        subject=email.subject,
        text=email.text,
        key=email.message_id,
        reply_to=email.reply_to,
        headers=dict(email.headers),
    )
    sender = _sender()
    first = email.tries <= 1
    if not first and email.sender_ref and getattr(sender, "ref", "") != email.sender_ref:
        # Another sender (or account) now: it might send a second copy of what the first took
        # without answering. Given up instead.
        return Sent("refused", error=SENDER_CHANGED)
    sent = _try(sender, message, timeouts)
    if first and sent.outcome == "refused" and sent.error == "account":
        # The first try, refused by its account, so certainly not sent: the website's sender is
        # asked once more (the module behind it has heard, and gives another). Never after
        # "later" or "unknown", nor on a later try.
        again = _sender()
        if again != sender:
            sender, sent = again, _try(again, message, timeouts)
    if first:
        email.sender_ref = getattr(sender, "ref", "")[:120]
    return sent


def _try(sender: Sender, message: Message, timeouts: tuple[float, float]) -> Sent:
    wait, within = timeouts
    try:
        return sender.send(message, wait=wait, within=within)
    except Exception as error:  # a sender never raises; one that does may have sent
        return Sent("unknown", error=type(error).__name__)


# --- the log -------------------------------------------------------------------------------


def _log(result: Result, sent: Sent, email_id: int | None = None) -> None:
    logger.error(
        "notify.%s tenant=%s email=%s error=%s code=%s",
        "unknown" if result is Result.UNKNOWN else "failed",
        current_tenant(),
        email_id,
        sent.error,
        sent.code,
    )


def _log_failed(error: Exception) -> None:
    """Anything else that went wrong. The website isn't named: looking it up may be what
    failed."""
    logger.error("notify.failed error=%s", type(error).__name__)
