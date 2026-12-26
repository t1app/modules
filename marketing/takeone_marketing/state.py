"""The connect state: what the app sends back to the return view, naming the website (its
schema), the person who asked and the app it was made for; signed, valid 10 minutes and used
once (its nonce is kept in routing.models.ConnectNonce until it comes back), with the trip's
own verifier (PKCE), which only the return reads."""

from __future__ import annotations

import secrets
from datetime import timedelta

from django.core import signing
from django.utils import timezone

from .routing.models import ConnectNonce

SALT = "takeone.marketing.connect"
MAX_AGE = 600  # seconds
MAX_LENGTH = 1000  # a state we made is far shorter


class BadState(Exception):
    """A state that is forged, too old or already used."""


def make_state(schema: str, user_id: int, provider: str) -> tuple[str, str]:
    """(the state, the trip's verifier)."""
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)  # 64 characters, as PKCE allows (43 to 128)
    ConnectNonce.objects.filter(created_at__lt=timezone.now() - timedelta(seconds=MAX_AGE)).delete()
    ConnectNonce.objects.create(nonce=nonce, verifier=verifier)
    state = signing.dumps({"s": schema, "u": user_id, "p": provider, "n": nonce}, salt=SALT)
    return state, verifier


def read_state(value: str) -> tuple[str, int, str, str]:
    """(schema, user_id, provider, verifier) of a state; its nonce is used up."""
    if not value or len(value) > MAX_LENGTH:
        raise BadState()
    try:
        data = signing.loads(value, salt=SALT, max_age=MAX_AGE)
        schema, user_id, provider = str(data["s"]), int(data["u"]), str(data["p"])
        nonce = str(data["n"])
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        raise BadState() from None
    fresh = timezone.now() - timedelta(seconds=MAX_AGE)
    found = ConnectNonce.objects.filter(nonce=nonce, created_at__gte=fresh).first()
    if found is None or not ConnectNonce.objects.filter(pk=found.pk).delete()[0]:
        raise BadState()
    return schema, user_id, provider, found.verifier
