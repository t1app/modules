"""The website's own account at a mail service (docs/decisions/modules.md, "Who sends the email"):
connect it with its key and the address to send from, check the sending domain's DNS records,
disconnect it; and what Settings, Mail and the AI's `mail_status` say of it (`overview`).

Each call checks its capability itself. Connecting, checking and disconnecting are a person's
(`require_person`): an API key never may, and no tool of the AI calls them. The key is sealed
(takeone_core.secrets) before it is kept, shown only by its last four characters, and is in no
answer, log, refusal or export; the provider is asked through the interface alone
(contracts.notify.Provider). A key the provider refuses is not kept."""

from __future__ import annotations

import logging

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from takeone_core import secrets
from takeone_core.capabilities import Actor, CapabilityDenied, require
from takeone_core.contracts.modules import is_enabled
from takeone_core.contracts.notify import AccountRefused, Domain
from takeone_core.refusals import Refused as CoreRefused

from .capabilities import MANAGE, VIEW
from .models import MailAccount
from .providers import provider, providers

logger = logging.getLogger("takeone.mail")

MODULE = "mail"
MAX_KEY = 300
KEY_REFUSED = "The mail service refused this key. Copy a new one from your account and try again."
UNREACHABLE = "The mail service couldn't be asked just now. Try again in a minute."
BAD_ADDRESS = "Write the address to send from, on your own domain, like hello@yourdomain.com."
BAD_KEY = "Paste the whole API key from your account."
NOT_CONNECTED = "No account is connected."
NO_SECRETS = "This server can't keep keys yet (it has no TAKEONE_SECRETS_KEY)."


class Refused(CoreRefused):
    STATUS = {"key_refused": 400, "unreachable": 503, "no_secrets": 503}


def require_person(actor: Actor) -> None:
    """MANAGE, held by a person: never an API key."""
    require(actor, MANAGE)
    if actor.user_id is None:
        raise CapabilityDenied(MANAGE)


def _offered(name: str):
    found = provider(name)
    if found is None:
        raise Refused("not_found", "This mail service isn't offered here.")
    return found


def _records(domain: Domain) -> list[dict]:
    return [
        {"kind": r.kind, "name": r.name, "value": r.value, "found": r.found, "priority": r.priority}
        for r in domain.records
    ]


def _ask(found, key: str, domain: str) -> Domain:
    try:
        return found.check_domain(key, domain)
    except AccountRefused:
        raise Refused("key_refused", KEY_REFUSED) from None
    except Exception as error:  # its text may carry the key: only its kind is logged
        logger.warning("mail.check_failed provider=%s error=%s", found.name, type(error).__name__)
        raise Refused("unreachable", UNREACHABLE) from None


def connect(actor: Actor, provider_name: str, key: object, from_email: object) -> dict:
    """Connect the account of `key` at `provider_name`, sending from `from_email`; its domain is
    added there and checked at once. It replaces an account connected before."""
    require_person(actor)
    found = _offered(provider_name)
    key = key.strip() if isinstance(key, str) else ""
    address = from_email.strip().lower() if isinstance(from_email, str) else ""
    if not 8 <= len(key) <= MAX_KEY or any(c.isspace() or not c.isprintable() for c in key):
        raise Refused("invalid", BAD_KEY, {"key": BAD_KEY})
    try:
        validate_email(address)
    except ValidationError:
        raise Refused("invalid", BAD_ADDRESS, {"from_email": BAD_ADDRESS}) from None
    domain_name = address.rpartition("@")[2]
    try:
        sealed = secrets.seal(key)
    except secrets.SecretsUnavailable:
        raise Refused("no_secrets", NO_SECRETS) from None
    domain = _ask(found, key, domain_name)
    with transaction.atomic():
        MailAccount.objects.all().delete()
        MailAccount.objects.create(
            provider=found.name,
            sealed_key=sealed,
            key_hint=secrets.last_four(key),
            from_email=address,
            domain=domain_name,
            domain_state=domain.state,
            records=_records(domain),
            checked_at=timezone.now(),
        )
    return overview(actor)


def check(actor: Actor) -> dict:
    """Ask the service again about the domain; a check that goes through clears a refusal."""
    require_person(actor)
    account = MailAccount.objects.first()
    if account is None:
        raise Refused("not_found", NOT_CONNECTED)
    found = _offered(account.provider)
    try:
        key = secrets.open_sealed(account.sealed_key)
    except (secrets.CannotOpen, secrets.SecretsUnavailable):
        raise Refused("key_refused", KEY_REFUSED) from None
    try:
        domain = _ask(found, key, account.domain)
    except Refused as refused:
        if refused.code == "key_refused":
            MailAccount.objects.filter(pk=account.pk).update(refused_at=timezone.now())
        raise
    MailAccount.objects.filter(pk=account.pk).update(
        domain_state=domain.state,
        records=_records(domain),
        checked_at=timezone.now(),
        refused_at=None,
    )
    return overview(actor)


def disconnect(actor: Actor) -> None:
    """Forget the account and its key; the website's mail goes through take.one's again."""
    require_person(actor)
    MailAccount.objects.all().delete()


def mark_refused(account_id: int) -> None:
    """A send was refused by the account (a revoked key): the platform's sender until a check
    goes through again."""
    MailAccount.objects.filter(pk=account_id, refused_at=None).update(refused_at=timezone.now())


def sending_account() -> MailAccount | None:
    """The account the website's mail leaves through now, if any: the module on, the domain
    verified, no refusal since."""
    if not is_enabled(MODULE):
        return None
    return MailAccount.objects.filter(
        domain_state=MailAccount.State.VERIFIED, refused_at=None
    ).first()


# --- what Settings and the AI see ---------------------------------------------------------------

PLATFORM = "take.one's own sender"


def _using(account: MailAccount | None) -> str:
    if account is None:
        return PLATFORM
    if account.refused_at is not None:
        return f"{PLATFORM}: your account refused to send, so check its key again"
    if account.domain_state != MailAccount.State.VERIFIED:
        return f"{PLATFORM}, until your domain is verified"
    if not is_enabled(MODULE):
        return f"{PLATFORM}, while Mail is off"
    return f"Your {_title(account.provider)} account, from {account.from_email}"


def _title(name: str) -> str:
    found = provider(name)
    return found.title if found is not None else name


def _record_lines(records: list) -> str:
    lines = []
    for r in records if isinstance(records, list) else []:
        if not isinstance(r, dict):
            continue
        priority = f" (priority {r['priority']})" if r.get("priority") is not None else ""
        state = "found" if r.get("found") else "not found yet"
        lines.append(f"{r.get('kind')} {r.get('name')}{priority}: {r.get('value')} — {state}")
    return "\n".join(lines)


def _state(account: MailAccount | None, name: str) -> str:
    if account is None or account.provider != name:
        return "not_connected"
    return "refused" if account.refused_at is not None else account.domain_state


def overview(actor: Actor) -> dict:
    """Each provider's card, and which sender the website uses now. Never the key: only its last
    four characters, and those to Settings alone (`hint`)."""
    require(actor, VIEW)
    account = MailAccount.objects.first()
    using = _using(account)
    cards = []
    for name, found in providers().items():
        mine = account is not None and account.provider == name
        cards.append(
            {
                "key": name,
                "title": found.title,
                "state": _state(account, name),
                "using": using,
                "from_email": account.from_email if mine else "",
                "domain": account.domain if mine else "",
                "key_hint": account.key_hint if mine else "",
                "records": _record_lines(account.records) if mine else "",
                "checked_at": account.checked_at.isoformat(timespec="minutes")
                if mine and account.checked_at
                else "",
            }
        )
    return {"using": using, "providers": cards}
