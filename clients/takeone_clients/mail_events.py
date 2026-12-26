"""What the mail service says back about the website's emails (`contracts.notify.Recipients`,
registered in apps.ready; docs/specs/2026-12-26-clients-and-follow-ups-design.md, part 9).

- **A hard bounce** (the address takes no mail) stops the client at once, kept as "bounced": a
  second email there would only hurt the sending address. A soft one (a full mailbox, for now)
  changes nothing: core's tries and the next rule's email are the second chance.
- **A complaint** (the reader marked it as spam) stops the client, kept as "complained": an
  objection, like the link to stop.
- **A stop at the service** (its own unsubscribe, or its list of who stopped refused the
  address) stops the client as the link to stop does, kept as "unsubscribe".
- Delivered changes nothing.

Each finds its client by the address in its normal form. An address that is no client's (a
visitor's sign-in code, a client deleted since) is remembered as stopped (suppression.py), so
whoever becomes a client with it later starts stopped. Stopping takes the client's
waiting emails away too (unsubscribe.drop_emailing). And `may_email`, which core asks before it
tries an email to a client again: only a client who may still be emailed. No address is
logged."""

from __future__ import annotations

from django.db import transaction
from takeone_core.contracts.notify import MailEvent

from .addresses import normal_form
from .consent import set_emails
from .models import MAY_EMAIL, Client
from .suppression import remember
from .unsubscribe import drop_emailing

# The event -> how it is kept. A stop at the service (its own unsubscribe, or its list of who
# stopped) is the link to stop's.
STOPS = {"bounced": "bounced", "complained": "complained", "unsubscribed": "unsubscribe"}


class Recipients:
    def may_email(self, to: str) -> bool:
        return Client.objects.filter(email=normal_form(to), emails__in=MAY_EMAIL).exists()

    def heard(self, event: MailEvent) -> None:
        how = STOPS.get(event.kind)
        if how is None:
            return
        with transaction.atomic():
            client = Client.objects.select_for_update().filter(email=normal_form(event.to)).first()
            if client is None:
                remember(event.to)
                return
            if client.emails == "stopped":
                return
            set_emails(client, "stopped", how)
        drop_emailing(client.pk)
