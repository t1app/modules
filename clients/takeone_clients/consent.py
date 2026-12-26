"""What a client said of emails, and the proof of each change (docs/specs/2026-12-26-clients-and-
follow-ups-design.md, part 6). The order is none < client < confirmed, and `stopped` is final:
only the person can say yes again, themselves, by a confirmed code (not built yet), so nothing
here moves a client out of it."""

from .errors import STOPPED, Refused
from .models import EMAILS, EMAILS_ORDER, Client, ConsentChange

STATES = frozenset(value for value, _ in EMAILS)


def set_emails(client: Client, state: str, how: str) -> bool:
    """Set `client`'s emails to `state` and keep the proof (`ConsentChange`), `how` being one of
    CONSENT_HOW. Whether it changed. A stopped client stays stopped: anything else is refused,
    at the field `emails`. Inside the caller's transaction, with the client locked."""
    if state not in STATES:
        raise ValueError(f"unknown emails state {state!r}")
    before = client.emails
    if state == before:
        return False
    if before == "stopped":
        raise Refused("stopped", STOPPED, {"emails": STOPPED})
    client.emails = state
    client.save(update_fields=["emails"])
    ConsentChange.objects.create(client=client, before=before, after=state, how=how)
    return True


def raise_emails(client: Client, said: str, how: str) -> bool:
    """What a happening said of emails: "" says nothing; `stopped` always applies;
    `client` and `confirmed` only raise the state (none to client, client to confirmed), and
    never touch a stopped client. Whether it changed."""
    if said == "stopped":
        return set_emails(client, "stopped", how)
    if said not in EMAILS_ORDER or client.emails not in EMAILS_ORDER:
        return False  # "", something unknown, or a stopped client
    if EMAILS_ORDER.index(said) <= EMAILS_ORDER.index(client.emails):
        return False
    return set_emails(client, said, how)
