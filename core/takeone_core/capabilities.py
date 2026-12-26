"""Capabilities: the one shared permission check every module's doors call.

Every action a module offers has a named capability (`shop.products.edit`, ...), which
the module registers at start-up. Before acting, a door (the dashboard, the AI's tools,
API keys, jobs) builds an `Actor` and calls `require(actor, name)`. A job keeps who
started it (`starter_of`) and works out what they may do when it runs (`actor_again`).

A person's set comes from the platform's hook,
`takeone_core.contracts.platform.capabilities_of`, so modules never import the platform.
Without it (a self-host), `everything` gives every registered capability to any active user
the install admitted. The AI acts with the chatting person's set. An API key reads, or reads
and writes, across every module: whoever registers a capability says which keys get it
(`keys`), and what one key holds is worked out at each request (`key_holding`).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from django.contrib.auth import get_user_model

from takeone_core.contracts.platform import capabilities_of

if TYPE_CHECKING:
    from takeone_core.modules.models import ApiKey

NO_CAPABILITY = "You don't have permission to do that on this website."
KEY_GONE = "The API key that started this was revoked."
NO_STARTER = "Nobody can be named as having started this."

# Which keys get a capability: none, every key, or only those that also write.
KeyUse = Literal["none", "read", "write"]
# What a key was made for.
KeyAccess = Literal["read", "read_write"]
_USES: dict[KeyAccess, tuple[KeyUse, ...]] = {"read": ("read",), "read_write": ("read", "write")}

_registered: dict[str, KeyUse] = {}
_owner_only: set[str] = set()


def register(names: Iterable[str], *, keys: KeyUse, owner_only: bool = False) -> None:
    """Make the capabilities `names` known (idempotent). `keys` says which API keys get
    them: "read" is for what only shows data, "write" for what a program may change, "none"
    for what only a person may do. `owner_only` ones are never given to collaborators
    (managing modules, API keys, ...), and so to no key. ValueError when that is broken, or
    when a name was registered with another `keys`."""
    names = set(names)
    if keys not in ("none", "read", "write"):
        raise ValueError(f"keys is none, read or write, not {keys!r}")
    if owner_only and keys != "none":
        raise ValueError(f"no API key may hold what only the owner may: {sorted(names)}")
    if changed := sorted(name for name in names if _registered.get(name, keys) != keys):
        raise ValueError(f"already registered with other keys: {changed}")
    _registered.update(dict.fromkeys(names, keys))
    if owner_only:
        _owner_only.update(names)


def registered() -> frozenset[str]:
    """Every capability any module registered."""
    return frozenset(_registered)


def owner_only() -> frozenset[str]:
    """The registered capabilities only a website's owner holds."""
    return frozenset(_owner_only)


def key_uses() -> dict[str, KeyUse]:
    """Every registered capability and which API keys get it."""
    return dict(_registered)


def for_keys(access: KeyAccess) -> frozenset[str]:
    """What a key made for `access` may hold, of every module installed now."""
    return frozenset(name for name, use in _registered.items() if use in _USES[access])


register(["modules.manage", "modules.delete_data"], keys="none", owner_only=True)
register(["keys.manage"], keys="none", owner_only=True)  # a website's API keys (modules.keys)


@dataclass(frozen=True)
class Actor:
    """Who is acting: a person, the AI for a person, or an API key, with their set."""

    kind: Literal["person", "ai", "key"]
    user_id: int | None
    key_id: int | None
    capabilities: frozenset[str]


class CapabilityDenied(Exception):
    """The actor lacks `capability`; `message` is safe to show."""

    def __init__(self, capability: str, message: str = NO_CAPABILITY):
        super().__init__(message)
        self.capability = capability
        self.message = message


def everything(user_id: int, tenant) -> frozenset[str]:
    """The self-host default: every registered capability for an active user.

    It ignores `tenant` on purpose: a self-host install runs one website, and core
    can't see the platform's memberships."""
    if get_user_model().objects.filter(pk=user_id, is_active=True).exists():
        return registered()
    return frozenset()


def _capabilities_of(user_id: int, tenant) -> frozenset[str]:
    return capabilities_of(user_id, tenant)


def person(user_id: int, tenant) -> Actor:
    """The person `user_id` acting on `tenant`."""
    return Actor("person", user_id, None, _capabilities_of(user_id, tenant))


def ai_for(user_id: int, tenant) -> Actor:
    """The AI acting for the person `user_id` on `tenant`, with that person's set."""
    return Actor("ai", user_id, None, _capabilities_of(user_id, tenant))


def for_key(key_id: int, capabilities: Iterable[str]) -> Actor:
    """The API key `key_id`, holding exactly `capabilities`."""
    return Actor("key", None, key_id, frozenset(capabilities))


def access_of(key: "ApiKey") -> KeyAccess:
    """What `key` was made for. The release before this one keeps no `access`, and it still
    makes keys while this one is deployed: theirs is read from the set it stores, by the rule
    of names that set was made by. Not by today's classes: changing one would turn an old
    read key into one that writes. Goes with the column `capabilities` in a later release
    (docs/status.md)."""
    if key.access:
        return key.access
    reads = all(name.endswith((".view", ".export")) for name in key.capabilities)
    return "read" if reads else "read_write"


def key_holding(key: "ApiKey", tenant) -> Actor | None:
    """`key` acting on `tenant`, as its maker is now: None while the maker holds nothing
    there (deactivated, or no longer a member), else what keys of its access may hold today
    and the maker holds too."""
    maker = _capabilities_of(key.created_by_user_id, tenant)
    if not maker:
        return None
    return for_key(key.pk, for_keys(access_of(key)) & maker)


class StarterGone(Exception):
    """Whoever started a job can't act on the website any more: their API key was revoked,
    or its maker holds nothing there. `message` is safe to show."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def starter_of(actor: Actor) -> dict:
    """Who started a job, as plain data to keep for it (`actor_again`). Never what they
    held: that is worked out again when the job runs."""
    return {"kind": actor.kind, "user_id": actor.user_id, "key_id": actor.key_id}


def actor_again(data: dict) -> Actor:
    """The job's starter (`starter_of`) acting on the current website as they are now. A
    person, or the AI for one, holds what the person holds there today: nothing once they
    left, so the job's own `require` refuses. A key holds what its access gives today and its
    maker holds; StarterGone when it was revoked or its maker holds nothing there."""
    from takeone_core.modules.models import ApiKey
    from takeone_core.tenancy.context import current_tenant

    tenant = current_tenant()
    match data:
        case {"kind": "person", "user_id": int(user_id)}:
            return person(user_id, tenant)
        case {"kind": "ai", "user_id": int(user_id)}:
            return ai_for(user_id, tenant)
        case {"kind": "key", "key_id": int(key_id)}:
            key = ApiKey.objects.filter(pk=key_id, revoked_at__isnull=True).first()
            actor = key and key_holding(key, tenant)
            if not actor:
                raise StarterGone(KEY_GONE)
            return actor
    raise StarterGone(NO_STARTER)


def require(actor: Actor, capability: str) -> None:
    """Refuse (CapabilityDenied) unless `actor` holds `capability`. Asking about a
    capability nobody registered is a programming error (ValueError)."""
    if capability not in _registered:
        raise ValueError(f"unregistered capability: {capability}")
    if capability not in actor.capabilities:
        raise CapabilityDenied(capability)
