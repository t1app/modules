"""The client book as a marketing app keeps in step with it (takeone_core.contracts.audience,
registered in apps.ready): who changed since a point, and what an app says of a person, through
the book's own rules.

- **A stop** always applies and is final (consent.py), kept as "app"; the client's waiting emails
  go (unsubscribe.drop_emailing). A stop for an address that is no client's is remembered
  (suppression.py), so whoever becomes a client with it later starts stopped. A stop applies
  while the module is off too: the law doesn't wait for a switch.
- **A yes** ("client", "confirmed") only raises what is known (consent.raise_emails): never out
  of a stop, and a person the app brings in whose address stopped before starts stopped. The
  marketing module gives "confirmed" only for an app's recorded double opt-in.
- **A person the app brings in** is added as an imported one: no `clients.added`, so no rule
  greets them as new today; with the app's tags. Never one whose client the owner deleted
  (suppression.erase): the owner may still add them by hand.
- **Their name and language:** the newer side wins (`Said.at` against `Client.changed_at`);
  without `at`, only empty ones are filled. Tags of a client there already are the book's.

No address is logged."""

from __future__ import annotations

from datetime import datetime

from django.db import transaction
from django.utils import timezone
from takeone_core.contracts.audience import Applied, Person, Said
from takeone_core.contracts.modules import is_enabled
from takeone_core.text import is_one_line

from .addresses import language_tag, normalise_email
from .consent import raise_emails, set_emails
from .models import Client
from .suppression import is_erased, remember, stop_if_suppressed
from .unsubscribe import drop_emailing

HOW = "app"
MAX_NAME = 200
MAX_FIRST_NAME = 100
MAX_TAGS = 20
MAX_TAG = 40
MAX_READ = 1000


def _line(value, most: int) -> str:
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())[:most]
    return value if is_one_line(value) else ""


def _tags(value) -> list[str]:
    if not isinstance(value, list | tuple):
        return []
    kept = [
        t.strip()
        for t in value
        if isinstance(t, str) and t.strip() and len(t.strip()) <= MAX_TAG and is_one_line(t)
    ]
    return list(dict.fromkeys(kept))[:MAX_TAGS]


def _person(client: Client) -> Person:
    return Person(
        id=client.pk,
        email=client.email,
        changed_at=client.changed_at,
        emails=client.emails,
        name=client.name,
        first_name=client.first_name,
        language=client.language,
        tags=tuple(t for t in client.tags if isinstance(t, str))
        if isinstance(client.tags, list)
        else (),
    )


class Book:
    """The `BookImpl`."""

    def changed(self, after: tuple[datetime, int] | None, limit: int) -> list[Person]:
        found = Client.objects.order_by("changed_at", "pk")
        if after is not None:
            at, pk = after
            found = found.filter(changed_at__gte=at).exclude(changed_at=at, pk__lte=pk)
        return [_person(client) for client in found[: max(0, min(limit, MAX_READ))]]

    def people(self, ids: list[int]) -> list[Person]:
        found = Client.objects.filter(pk__in=list(ids)[:MAX_READ]).order_by("pk")
        return [_person(client) for client in found]

    def stopped(self, after_id: int, limit: int) -> list[Person]:
        found = Client.objects.filter(emails="stopped", pk__gt=after_id).order_by("pk")
        return [_person(client) for client in found[: max(0, min(limit, MAX_READ))]]

    def apply(self, said: Said, app: str) -> Applied:
        email = normalise_email(getattr(said, "email", None))
        stop = said.emails == "stopped"
        if email is None or (not stop and not is_enabled("clients")):
            return "skipped"
        with transaction.atomic():
            client = Client.objects.select_for_update().filter(email=email).first()
            if client is None:
                if stop:
                    remember(email)
                    return "skipped"
                if said.emails not in ("client", "confirmed") or is_erased(email):
                    return "skipped"  # nobody new without a yes, nor one the owner deleted
                return self._add(email, said)
            changed = self._profile(client, said)
            if stop:
                if set_emails(client, "stopped", HOW):
                    transaction.on_commit(lambda: drop_emailing(client.pk))
                    return "changed"
            elif raise_emails(client, said.emails, HOW):
                return "changed"
        return "changed" if changed else "same"

    def _add(self, email: str, said: Said) -> Applied:
        client = Client.objects.create(
            email=email,
            name=_line(said.name, MAX_NAME),
            first_name=_line(said.first_name, MAX_FIRST_NAME),
            language=language_tag(said.language) if said.language else "",
            tags=_tags(said.tags),
        )
        if not stop_if_suppressed(client):  # stopped before: only they can say yes again
            set_emails(client, said.emails, HOW)
        return "added"

    def _profile(self, client: Client, said: Said) -> bool:
        """The app's name and language where they are newer, or fill an empty one."""
        newer = said.at is not None and timezone.is_aware(said.at) and said.at > client.changed_at
        changed = []
        for field, value in (
            ("name", _line(said.name, MAX_NAME)),
            ("first_name", _line(said.first_name, MAX_FIRST_NAME)),
            ("language", language_tag(said.language) if said.language else ""),
        ):
            if value and value != getattr(client, field) and (newer or not getattr(client, field)):
                setattr(client, field, value)
                changed.append(field)
        if changed:
            client.save(update_fields=changed)
        return bool(changed)
