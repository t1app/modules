"""The addresses of the sign-in by password, under `/_tk/api/visitors/`:

- `POST sign-in/password` `{email, password}`: 200 `{visitor}` and the session's cookie, or one
  identical 400 `password_wrong` (passwords.check). 30 tries per IP an hour.
- `POST sign-in/password/code` `{email}`: 202 `{sent: true}` in every case: a code by email, for
  who is new here or has forgotten the password;
- `POST sign-in/password/set` `{email, code, password, lang?}`: with the code, the password is
  the visitor's from now on, they are signed in, and every other browser of theirs is signed
  out: 400 `password_weak` (the code is still good then) or `code_invalid`. The tries count with
  those of the sign-in by code. The address gets an email that its password was changed. `lang`:
  the page's language, a new visitor's (door.language_of)."""

from django.db import transaction
from django.http import HttpResponse, JsonResponse
from ninja import Field, Router, Schema
from takeone_core.siteapi.limits import limit

from ... import service
from ...api.door import language_of, let_in, method_door, signed_in
from ..base import Proof
from ..email_code import codes
from . import passwords

NAME = "password"
HOUR = 60 * 60
PER_IP = (30, HOUR)
PER_SITE = (3000, HOUR)
SENT = {"sent": True}

router = Router(tags=["visitors"])


class SignIn(Schema):
    email: str = Field(max_length=1000)
    password: str = Field(max_length=1000)


class CodeIn(Schema):
    email: str = Field(max_length=1000)


class SetIn(Schema):
    email: str = Field(max_length=1000)
    code: str = Field(max_length=64)
    password: str = Field(max_length=1000)
    lang: str = Field("", max_length=100)


@router.post("/visitors/sign-in/password")
@method_door(NAME)
@limit("visitors-password", per_ip=PER_IP, per_site=PER_SITE)
def sign_in(request, response: HttpResponse, data: SignIn):
    checked = passwords.check(data.email, data.password)
    email = checked.visitor.email
    with transaction.atomic():
        passwords.hold(checked)
        return let_in(request, response, NAME, Proof(subject=email, email=email))


@router.post("/visitors/sign-in/password/code")
@method_door(NAME)
def send_code(request, response: HttpResponse, data: CodeIn):
    """Email a code to choose a password with. The same answer whatever happened."""
    codes.ask(request, data.email)
    return JsonResponse(SENT, status=202)


@router.post("/visitors/sign-in/password/set")
@method_door(NAME)
@limit(codes.TRIES_SCOPE, per_ip=codes.TRY_PER_IP, per_site=codes.TRY_PER_SITE)
def set_password(request, response: HttpResponse, data: SetIn):
    passwords.require_strong(data.email, data.password)
    email = codes.check(data.email, data.code)
    with transaction.atomic():
        proof = Proof(subject=email, email=email)
        visitor, token = service.sign_in(NAME, proof, language=language_of(request, data.lang))
        passwords.set_for(visitor, data.password)
        service.end_other_sessions(visitor, token)
    passwords.tell(visitor)
    return signed_in(request, response, visitor, token)
