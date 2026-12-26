"""The owner's email about a new answer: the form, the answers under their labels, and whom to
reply to. Files are never attached: the link leads to the answer in Admin, where they are.

A visitor is never emailed: with a form anybody could have an email sent to anybody.

Core sends it (`takeone_core.contracts.notify.email_owner`) and tries again later when the mail
server can't take it. A failure here is logged by its kind (its text may carry an address), never
raised: the answer is already kept, and the visitor was already told so."""

import logging

from django.template.loader import render_to_string
from takeone_core.contracts.modules import values
from takeone_core.contracts.notify import email_owner
from takeone_core.contracts.platform import content_link, site_address
from takeone_core.tenancy.context import tenant_context

from .models import Answer

logger = logging.getLogger("takeone.forms")

SUBJECT = "New answer from your website {address}: {form}"
LONGEST = 20_000  # characters of the answers in one email; Admin has the rest


def notify_owner_of(tenant, answer_id: int) -> None:
    """Email the owner of `tenant` the answer `answer_id`, in plain text (the on_commit callback
    may run after the request has left the website). Never raises."""
    try:
        with tenant_context(tenant):
            _notify(tenant, answer_id)
    except Exception as error:
        logger.error(
            "forms.notify failed tenant=%s answer=%s error=%s",
            tenant,
            answer_id,
            type(error).__name__,
        )


def _notify(tenant, answer_id: int) -> None:
    answer = Answer.objects.select_related("form").filter(pk=answer_id).first()
    if answer is None:
        logger.warning("forms.notify answer=%s is gone tenant=%s", answer_id, tenant)
        return
    address = site_address(tenant)
    text = "\n\n".join(f"{part['label']}\n{part['text']}" for part in answer.parts)
    body = render_to_string(
        "takeone_forms/email.txt",
        {
            "form": answer.form.name,
            "address": address,
            "page": answer.page,
            "answers": text[:LONGEST],
            "cut": len(text) > LONGEST,
            "files": answer.sent_files.exists(),
            "email": answer.email,
            "name": answer.name or answer.email,
            "link": content_link("forms", "answers", str(answer.pk)),
        },
    )
    # A self-host may have no address: its name then.
    subject = SUBJECT.format(address=address or tenant.display_name, form=answer.form.name)
    email_owner(subject, body, reply_to=answer.email, to=values("forms")["email"])
