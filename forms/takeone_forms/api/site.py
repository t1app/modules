"""The visitors' door of the module, on the website's host:

- `POST /_tk/api/forms`: a form. `{"sent": true}`, or `{"wrong": {<name>: <slot>}}`, or
  `{"reason": "again", "challenge": …}` while the proof of work is on and its answer is missing or
  no longer good. Over a limit: 429.
- `POST /_tk/api/forms/files`: one file before its form, as the parts `form` and `file`.
  `{"token", "name", "size"}`, or `{"refused": "type" | "size"}`.
- `GET /_tk/api/forms/challenge?form=…`: the work for one sending of that form.

takeone_server.site_api checks the CSRF token before any of these runs and puts its age on
`request.tk_csrf_age`. **Spam:** the token must be at least MIN_SECONDS old, and so must the form by
what its <Honeypot> says, whose hidden field stays empty (`answers.by_a_machine`). Either refusal is
answered as if the form was sent, so a machine learns nothing.

**A form that the published website doesn't have is a 404. In the live preview** (a valid preview
token) nothing is kept or sent, and the answer is that of a form that arrived: its texts may be in
no version yet."""

import logging
from typing import Annotated, Any

from django.http import Http404, HttpRequest
from django.http.multipartparser import MultiPartParserError
from ninja import Router, Schema
from pydantic import ConfigDict, StringConstraints
from takeone_core.contracts.files import NotTaken
from takeone_core.siteapi.csrf import PREVIEW_HEADER
from takeone_core.siteapi.errors import (
    INVALID,
    INVALID_MESSAGE,
    TOO_LARGE,
    TOO_LARGE_MESSAGE,
    error_response,
)
from takeone_core.siteapi.limits import client_ip, limit
from takeone_core.tenancy.context import current_tenant
from takeone_core.text import ONE_LINE_CHAR
from takeone_core.themes.preview import opens_preview

from .. import proof, visitors
from ..answers import NotThisForm, Wrong, by_a_machine
from ..limits import (
    ASKED_PER_SITE,
    ASKED_PER_VISITOR,
    BODY_MAX,
    FILE_MAX,
    FILES_PER_SITE,
    FILES_PER_VISITOR,
    KEY_MAX,
    MIN_SECONDS,
)
from ..texts import FormTexts, form

logger = logging.getLogger("takeone.forms")
router = Router(tags=["forms"])

SENT = {"sent": True}
# The page's path (the kit sends location.pathname): printed after the website's address.
PAGE_PATTERN = rf"^/{ONE_LINE_CHAR}*$"
MULTIPART_ROOM = 64 * 1024  # what a request carries besides its one file

Prefix = Annotated[str, StringConstraints(max_length=KEY_MAX)]


class FormIn(Schema):
    model_config = ConfigDict(extra="forbid")

    form: Prefix
    page: Annotated[str, StringConstraints(max_length=200, pattern=PAGE_PATTERN)]
    answers: dict[str, Any]
    proof: Annotated[str, StringConstraints(max_length=2000)] = ""


def _in_preview(request: HttpRequest) -> bool:
    return opens_preview(request.headers.get(PREVIEW_HEADER, ""))


def _found(prefix: str) -> FormTexts:
    if (found := form(prefix)) is None:
        raise Http404
    return found


def _length(request: HttpRequest) -> int:
    try:
        return int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return 0


def _too_large():
    return error_response(TOO_LARGE, TOO_LARGE_MESSAGE, 413)


def _invalid():
    return error_response(INVALID, INVALID_MESSAGE, 400)


@router.post("/forms")
@limit("forms", per_ip=ASKED_PER_VISITOR, per_site=ASKED_PER_SITE, message=visitors.LIMITED)
def send_form(request, data: FormIn):
    """Keep the answers and email them to the owner once they are committed."""
    if _in_preview(request):
        return SENT
    if _length(request) > BODY_MAX:
        return _too_large()
    asked = _found(data.form)
    too_fast = getattr(request, "tk_csrf_age", 0) < MIN_SECONDS
    if by_a_machine(asked, data.answers) or too_fast:
        return SENT
    sent = visitors.Sent(data.answers, data.page, data.proof, client_ip(request))
    try:
        visitors.take(asked, sent)
    except NotThisForm:
        # A stranger, or a page whose fields and texts don't fit. Nobody else hears of it.
        logger.warning("forms.refused form=%s tenant=%s", asked.prefix, current_tenant())
        return _invalid()
    except Wrong as wrong:
        return {"wrong": wrong.names}
    except visitors.Again:
        return {"reason": "again", "challenge": proof.challenge(asked.prefix)}
    return SENT


@router.post("/forms/files")
@limit("forms-files", per_ip=FILES_PER_VISITOR, per_site=FILES_PER_SITE, message=visitors.LIMITED)
def send_file(request):
    """Keep one file until its form names it. The request's size is looked at before anything reads
    its body, so this takes no parameter of Ninja's."""
    if _length(request) > FILE_MAX + MULTIPART_ROOM:
        return {"refused": "size"}
    if _in_preview(request):
        return {"token": "preview", "name": "", "size": 0}
    try:
        asked, upload = _found(request.POST.get("form", "")), request.FILES.get("file")
    except MultiPartParserError:
        return _invalid()
    if upload is None or len(request.FILES) != 1:
        return _invalid()
    try:
        return visitors.send_file(asked, upload)
    except NotTaken as refused:
        return {"refused": refused.why}


@router.get("/forms/challenge")
@limit("forms-challenge", per_ip=ASKED_PER_VISITOR, per_site=ASKED_PER_SITE)
def get_challenge(request, form: str = ""):
    return proof.challenge(_found(form).prefix)
