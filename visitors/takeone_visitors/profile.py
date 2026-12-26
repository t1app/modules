"""The visitors module's side of `takeone_core.contracts.visitors`: who is signed in, by the
session's token (api/door.py), as a profile of plain values."""

from __future__ import annotations

from takeone_core.contracts.modules import is_enabled
from takeone_core.contracts.visitors import Profile

from . import service


class SignedIn:
    def signed_in(self, request) -> Profile | None:
        if not is_enabled("visitors"):
            return None
        from .api.door import token_of

        visitor = service.visitor_for_token(token_of(request))
        if visitor is None:
            return None
        return Profile(
            id=visitor.pk,
            email=visitor.email,
            name=visitor.name,
            created=visitor.created,
            last_sign_in=visitor.last_sign_in,
            language=visitor.language,
        )
