"""A change that is asked for again is done once. Whoever changes something through the content
service may name it with a key: a request over HTTP in the header `Idempotency-Key` (`of_http`),
a call through a door without HTTP with a key of the door's (`of_call`). The first successful
answer is then kept in the website's schema (`KeptAnswer`), in the transaction of the change
itself, and a repeat gets that answer. So a lost answer, a second click or a program's retry adds
no second item and counts no stock twice.

- **The key's row is taken first**, before any lock of the module's: a repeat that comes while
  the first still runs waits on it, holding nothing, and then gets the first one's answer.
- **A refusal or an error keeps nothing**: the row goes with the transaction, and a repeat is
  tried anew.
- **A key belongs to who sent it** (a person, the AI for a person, an API key) and to one
  request: with another method, address or body it is refused. A door without HTTP says only its
  name and its key; what the call is, the service says, from what it is about to run (`Call.of`).
- **Who may do it is asked before, every time** (service.py): somebody who lost the right gets
  no kept answer. What they may see of an item is worked out anew for a repeat too.
- An answer holds what the item does, so it goes after KEEP (the sweep `content.answers`), and
  with the module's data (takeone_core.modules.service.delete_module_data)."""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone
from ninja.responses import NinjaJSONEncoder

from takeone_core.capabilities import Actor
from takeone_core.modules.models import KeptAnswer
from takeone_core.refusals import Refused

HEADER = "Idempotency-Key"
KEEP = timedelta(days=2)
# The sweep leaves a row a little longer than a request counts it, so none goes between a
# request's two looks at it.
SWEEP_AFTER = KEEP + timedelta(hours=1)
# Characters of JSON, which are bytes: it is ASCII. Small, as a program may send a new key with
# every request: a larger item is read again for a repeat.
ANSWER_MAX = 8 * 1024

BAD_KEY = f"{HEADER} must have 16 to 64 letters, digits, - or _."
NO_KEY = "The key of this call must be a text that isn't empty."
OTHER_REQUEST = f"This {HEADER} was used for another request. Send a new one."

_KEY = re.compile(r"[A-Za-z0-9_-]{16,64}")


class KeyReused(Refused):
    STATUS = {"key_reused": 409}


@dataclass(frozen=True)
class Request:
    """A change that may be sent again: its key, and what makes it this one and no other."""

    key: str  # as it was sent: `check_key`
    method: str
    path: str
    body: bytes


def of_http(request: HttpRequest) -> Request | None:
    """The request, when it has a key."""
    key = request.headers.get(HEADER)
    if key is None:
        return None
    return Request(key, request.method, request.path, request.body)


@dataclass(frozen=True)
class Call:
    """A change asked for through a door without HTTP; made with `of_call`."""

    door: str
    key: str
    position: int

    def of(self, what: tuple[str, ...], sent: Any) -> Request:
        """The request it is. `what`: the operation and all it is done to; `sent`: the rest that
        it is run with, as JSON has it. No method of HTTP is written like the one made here."""
        if not isinstance(self.key, str) or not self.key.strip():
            raise Refused("invalid", NO_KEY)
        key = hashlib.sha256(json.dumps([self.key, self.position]).encode()).hexdigest()
        body = json.dumps(sent, sort_keys=True).encode()
        return Request(key, f"call:{self.door}", json.dumps(what), body)


def of_call(door: str, key: str, position: int = 0) -> Call:
    """`door`: the door's name. `key`: the call's, any text that names it alone and stays the same
    when it is made again. `position`: which of the call's items this change is, as each item is a
    request of its own."""
    return Call(door, key, position)


def check_key(request: Request) -> None:
    if not _KEY.fullmatch(request.key):
        raise Refused("invalid", BAD_KEY)


def once(
    request: Request,
    actor: Actor,
    module: str,
    do: Callable[[], dict | None],
    whole: Callable[[str], dict],
) -> dict | None:
    """The answer's body: what `do` answers, or what it answered when this request came first.
    `whole` reads the item with an id, for an answer that was too large to keep."""
    asked = "\0".join((request.method, request.path)).encode() + b"\0" + request.body
    mine = {"actor": f"{actor.kind}:{actor.key_id or actor.user_id}", "key": request.key}
    with transaction.atomic():
        KeptAnswer.objects.filter(**mine, created_at__lt=timezone.now() - KEEP).delete()
        row = KeptAnswer(**mine, module=module, request=hashlib.sha256(asked).hexdigest())
        # Waits for a request that is making the same row. If that one commits, its row stays.
        KeptAnswer.objects.bulk_create([row], ignore_conflicts=True)
        kept = KeptAnswer.objects.get(**mine)
        if kept.request != row.request:
            raise KeyReused("key_reused", OTHER_REQUEST)
        if kept.done:  # a row of another transaction always is: it was committed whole
            body = json.loads(kept.answer)
            return body | {"item": whole(kept.item)} if kept.item else body
        body = do()
        kept.answer = json.dumps(body, cls=NinjaJSONEncoder)
        if len(kept.answer) > ANSWER_MAX and body and "item" in body:
            kept.item = body["item"]["id"]
            kept.answer = json.dumps(body | {"item": None}, cls=NinjaJSONEncoder)
        kept.done = True
        kept.save(update_fields=["answer", "item", "done"])
    return body


def purge() -> None:
    """The sweep `content.answers`."""
    KeptAnswer.objects.filter(created_at__lt=timezone.now() - SWEEP_AFTER).delete()
