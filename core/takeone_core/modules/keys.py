"""API keys per website (D16): the owner's programs reach every module's key door with
one key, `Authorization: Bearer tk_<prefix>_<secret>`.

- Making, listing and revoking keys needs `keys.manage`, which only the owner holds.
- The token is returned once, by `create_key`. Only its SHA-256 is stored: the secret
  is 32 random bytes, so a plain hash can't be guessed back. `prefix` finds the row.
- A key keeps what it was made for, to read or to read and write. Its capabilities are
  worked out at each request (takeone_core.capabilities.key_holding): those that every
  module, also one added later, registered for such keys, and never more than its maker
  holds.
- `authenticate` runs in the website's schema: a key works only on its own website,
  and a revoked key is refused at once.
- Tokens never reach a log or a message; making and revoking are logged by prefix."""

import hashlib
import hmac
import logging
import re
import secrets
import string
from datetime import timedelta
from typing import get_args

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from takeone_core.capabilities import Actor, KeyAccess, for_keys, require

from .models import ApiKey

logger = logging.getLogger("takeone.keys")

MANAGE = "keys.manage"  # registered owner-only by takeone_core.capabilities
NAME_MAX = 60
PREFIX_ALPHABET = string.ascii_lowercase + string.digits
PREFIX_LENGTH = 8
LAST_USED_EVERY = timedelta(minutes=1)
# tk_ + 8 lowercase alphanumerics + _ + token_urlsafe(32) (43 characters).
TOKEN = re.compile(r"tk_([a-z0-9]{8})_[A-Za-z0-9_-]{43}")
_NO_KEY_HASH = hashlib.sha256(b"no such key").hexdigest()

KEY_NAME_MISSING = "Give the key a name."
KEY_NAME_TOO_LONG = f"Use at most {NAME_MAX} characters for the key's name."
KEY_NOT_FOUND = "No such key."


class KeyRefused(Exception):
    """A key rule said no; `message` is safe to show."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class KeyNotFound(Exception):
    """No key with that id on this website."""

    def __init__(self, message: str = KEY_NOT_FOUND):
        super().__init__(message)
        self.message = message


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now():
    return timezone.now()


def _new_prefix() -> str:
    return "".join(secrets.choice(PREFIX_ALPHABET) for _ in range(PREFIX_LENGTH))


def create_key(actor: Actor, name: str, access: KeyAccess) -> tuple[ApiKey, str]:
    """A new key named `name` with `access`, and its token: shown this once."""
    require(actor, MANAGE)
    if access not in get_args(KeyAccess):
        raise ValueError(f"unknown access: {access!r}")
    name = name.strip()
    if not name:
        raise KeyRefused(KEY_NAME_MISSING)
    if len(name) > NAME_MAX:
        raise KeyRefused(KEY_NAME_TOO_LONG)
    # For the release before `access`, which may still run (models.ApiKey).
    capabilities = sorted(for_keys(access) & actor.capabilities)
    for _ in range(5):
        prefix = _new_prefix()
        token = f"tk_{prefix}_{secrets.token_urlsafe(32)}"
        try:
            with transaction.atomic():
                key = ApiKey.objects.create(
                    name=name,
                    prefix=prefix,
                    token_hash=_hash(token),
                    access=access,
                    capabilities=capabilities,
                    created_by_user_id=actor.user_id,
                )
        except IntegrityError:
            # Only a taken prefix is tried again (36**8 makes a second clash unlikely);
            # any other integrity error is a fault.
            if ApiKey.objects.filter(prefix=prefix).exists():
                continue
            raise
        logger.info(
            "keys.created id=%s prefix=%s access=%s by=%s", key.pk, prefix, access, actor.user_id
        )
        return key, token
    raise RuntimeError("could not find a free key prefix")


def list_keys(actor: Actor) -> list[ApiKey]:
    """This website's keys, newest first, revoked ones included."""
    require(actor, MANAGE)
    return list(ApiKey.objects.order_by("-created_at", "-id"))


def revoke_key(actor: Actor, key_id: int) -> None:
    """Revoke the key `key_id` (KeyNotFound if this website has none). It is refused
    from now on; revoking it again changes nothing."""
    require(actor, MANAGE)
    key = ApiKey.objects.filter(pk=key_id).first()
    if key is None:
        raise KeyNotFound()
    if ApiKey.objects.filter(pk=key_id, revoked_at__isnull=True).update(revoked_at=_now()):
        logger.info("keys.revoked id=%s prefix=%s by=%s", key.pk, key.prefix, actor.user_id)


def authenticate(token: str) -> ApiKey | None:
    """The live key of this website whose token is `token`, or None. Its last use is
    recorded at most once a minute."""
    match = TOKEN.fullmatch(token) if isinstance(token, str) else None
    key = ApiKey.objects.filter(prefix=match.group(1)).first() if match else None
    # Compared even without a key, so the answer takes as long either way.
    good = hmac.compare_digest(
        _hash(token) if match else "", key.token_hash if key else _NO_KEY_HASH
    )
    if key is None or not good or key.revoked_at is not None:
        return None
    now = _now()
    if key.last_used_at is None or now - key.last_used_at >= LAST_USED_EVERY:
        stale = Q(last_used_at__isnull=True) | Q(last_used_at__lte=now - LAST_USED_EVERY)
        if ApiKey.objects.filter(stale, pk=key.pk).update(last_used_at=now):
            key.last_used_at = now
    return key
