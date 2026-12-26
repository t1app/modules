"""The addresses of the sign-in by code, under `/_tk/api/visitors/`:

- `POST sign-in/email-code` `{email}`: 202 `{sent: true}` in every case (codes.ask);
- `POST sign-in/email-code/verify` `{email, code, lang?}`: 200 `{visitor}` and the session's
  cookie, or one identical 400 `code_invalid` for a wrong, expired, used or over-tried code. 30
  tries per IP an hour. `lang`: the page's language, a new visitor's (door.language_of)."""

from django.http import HttpResponse, JsonResponse
from ninja import Field, Router, Schema
from takeone_core.siteapi.limits import limit

from ...api.door import let_in, method_door
from ..base import Proof
from . import codes

NAME = "email-code"
SENT = {"sent": True}

router = Router(tags=["visitors"])


class SendIn(Schema):
    email: str = Field(max_length=1000)


class VerifyIn(Schema):
    email: str = Field(max_length=1000)
    code: str = Field(max_length=64)
    lang: str = Field("", max_length=100)


@router.post("/visitors/sign-in/email-code")
@method_door(NAME)
def send_code(request, response: HttpResponse, data: SendIn):
    """Email a sign-in code. The same answer whatever happened."""
    codes.ask(request, data.email)
    return JsonResponse(SENT, status=202)


@router.post("/visitors/sign-in/email-code/verify")
@method_door(NAME)
@limit(codes.TRIES_SCOPE, per_ip=codes.TRY_PER_IP, per_site=codes.TRY_PER_SITE)
def verify_code(request, response: HttpResponse, data: VerifyIn):
    """Sign in with the emailed code: the visitor, and the session's cookie."""
    email = codes.check(data.email, data.code)
    return let_in(request, response, NAME, Proof(subject=email, email=email), data.lang)
