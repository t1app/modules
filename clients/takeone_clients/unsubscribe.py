"""The one press that stops a rule's emails (docs/specs/2026-12-26-clients-and-follow-ups-design.md,
part 6): every email ends with a signed link on the website, `/_tk/api/clients/stop/<token>`, and
names it in `List-Unsubscribe` and `List-Unsubscribe-Post` (RFC 8058), so the reader's mail stops
them in one press. api/site.py is the door.

The token is the client's id signed with the website's own secret (suppression.secret, in the
module's table), not with SECRET_KEY: it goes along with the website's data to a self-host, and
outlives a change of SECRET_KEY. One website's link does nothing on another, and a changed one
nothing anywhere; a token signed the old way, with SECRET_KEY, is refused. It never expires, as
an old email's link must keep working. Stopping is final (consent.py): only the person can say
yes again."""

from __future__ import annotations

from django.core import signing
from django.db import transaction
from takeone_core.contracts.platform import site_address
from takeone_core.tenancy.context import current_tenant

from .consent import set_emails
from .models import Client, Due, Rule
from .rules import Email, kept
from .suppression import secret, secret_if_made

PATH = "/_tk/api/clients/stop/"
MAX_TOKEN = 300  # far more than a token of a client's id
SALT = "clients.stop"  # apart from the digests, which the same secret keys


def token(tenant, client: Client) -> str:
    """The token of `client`, on the current website (`tenant`'s)."""
    return signing.dumps({"c": client.pk}, key=secret(), salt=SALT)


def url(tenant, client: Client) -> str:
    """The link to stop, at the website's address; "" when it has none (a self-host without a
    domain), and nothing can then be sent."""
    host = site_address(tenant)
    return f"https://{host}{PATH}{token(tenant, client)}" if host else ""


def client_of(given: str) -> int | None:
    """The client id a token of the current website names, or None for any other text."""
    tenant = current_tenant()
    if tenant is None or not isinstance(given, str) or len(given) > MAX_TOKEN:
        return None
    key = secret_if_made()  # a stranger's text never makes the website's secret
    if key is None:
        return None
    try:
        data = signing.loads(given, key=key, salt=SALT)
    except signing.BadSignature:
        return None
    found = data.get("c") if isinstance(data, dict) else None
    return found if type(found) is int else None


def stop(given: str) -> bool:
    """Stop the emails of the client `given` names, kept with how="unsubscribe"; then the Due
    rows of the rules that email go (a rule that only tags them stays). Whether the token named
    one; a stopped client stays as they are.

    The Due rows go after the client's transaction, not inside it: the sweep holds a Due while
    it asks for the client (it never waits for one, sending.py), and the sweep asks about
    consent again before every email anyway."""
    client_id = client_of(given)
    if client_id is None:
        return False
    with transaction.atomic():
        client = Client.objects.select_for_update().filter(pk=client_id).first()
        if client is None:
            return False
        if client.emails != "stopped":
            set_emails(client, "stopped", "unsubscribe")
    drop_emailing(client_id)
    return True


def drop_emailing(client_id: int) -> None:
    """The waiting emails of a client who stopped go: the Due rows of the rules that email (a
    rule that only tags them stays)."""
    emailing = [
        rule.pk
        for rule in Rule.objects.filter(due__client_id=client_id).distinct()
        if (blocks := kept(rule)) is None or any(isinstance(do, Email) for do in blocks.do)
    ]
    Due.objects.filter(client_id=client_id, rule_id__in=emailing).delete()
