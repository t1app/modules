"""The visitor's profile on the website's own host (takeone_server.site_api,
`/_tk/api/visitors/…`), whatever way they signed in; the ways themselves have addresses of their
own (`methods/<name>/site.py`, `sign-in/<name>…`). What holds for all is in door.py.

- `GET me`: 200 `{visitor: {email, name, language} | null, methods: [name, …]}`: who is signed
  in, and the ways to sign in that the owner has switched on, in the order to show them.
  `language`: a lower-case primary tag (`bg`), or "" for the website's own.
- `PATCH me` `{name?, language?}`: 200 `{visitor}`; 400 `name_too_long` or `language_wrong`
  (nothing is changed then); 401 `signed_out` without a session.
- `POST sign-out`: 204, the session deleted and the cookie cleared.
- `DELETE me`: 204, the visitor, its identities and sessions deleted; 401 `signed_out`
  without a session."""

from django.db import transaction
from django.http import HttpResponse
from ninja import Field, Router, Schema
from takeone_core.siteapi.limits import limit

from .. import methods, service
from ..errors import SignedOut
from .door import clear, door, shown, token_of, visitor_of

router = Router(tags=["visitors"])

visitors_limit = limit("visitors", per_ip=(120, 60), per_site=(6000, 60))


class ProfileIn(Schema):
    name: str | None = Field(None, max_length=1000)
    language: str | None = Field(None, max_length=100)


@router.get("/visitors/me")
@door
@visitors_limit
def me(request, response: HttpResponse):
    """The visitor signed in, or null; and the ways to sign in here."""
    ways = [method.name for method in methods.offered()]
    return {"visitor": shown(visitor_of(request, response)), "methods": ways}


@router.patch("/visitors/me")
@door
@visitors_limit
def change(request, response: HttpResponse, data: ProfileIn):
    """Change the signed-in visitor's name, their language, or both: all or nothing."""
    visitor = visitor_of(request, response)
    if visitor is None:
        raise SignedOut()
    with transaction.atomic():
        if data.name is not None:
            visitor = service.update_name(visitor, data.name)
        if data.language is not None:
            visitor = service.update_language(visitor, data.language)
    return {"visitor": shown(visitor)}


@router.post("/visitors/sign-out")
@door
@visitors_limit
def sign_out(request, response: HttpResponse):
    """End this session (nothing to end is fine too)."""
    service.sign_out(token_of(request))
    answer = HttpResponse(status=204)
    clear(answer)
    return answer


@router.delete("/visitors/me")
@door
@visitors_limit
def delete_me(request, response: HttpResponse):
    """Delete the signed-in visitor's profile, identities and sessions."""
    visitor = visitor_of(request, response)
    if visitor is None:
        raise SignedOut()
    service.delete_visitor(visitor)
    answer = HttpResponse(status=204)
    clear(answer)
    return answer
