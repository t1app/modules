"""What the three doors share: the app's (takeone_platform.api.core), the keys'
(takeone_server.key_api) and the visitors' (takeone_server.site_api) answer a refusal with the
same status and code, whichever module raised it. A module's message is written for the owner, so
the visitors' door puts a neutral one in its place (`visitor_answer`). What only one door has
(signed out, a wrong key, a CSRF token that expired, a fault of ours) is its own.

A door calls `answer_refusals(api, respond)` once and wraps its views in
`json_not_allowed`. `respond` puts an `Answer` in the door's own error response."""

import functools
import logging
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import NamedTuple

from django.core.exceptions import (
    RequestDataTooBig,
    TooManyFieldsSent,
    TooManyFilesSent,
)
from django.http import Http404, HttpResponse, HttpResponseNotAllowed
from ninja import NinjaAPI
from ninja.errors import ValidationError

from takeone_core.capabilities import CapabilityDenied
from takeone_core.contracts.modules import ModuleOff
from takeone_core.modules.service import SettingRefused
from takeone_core.refusals import Refused
from takeone_core.siteapi.errors import (
    FORBIDDEN,
    INVALID,
    INVALID_MESSAGE,
    METHOD_NOT_ALLOWED,
    METHOD_NOT_ALLOWED_MESSAGE,
    NOT_FOUND,
    NOT_FOUND_MESSAGE,
    REFUSED,
    REFUSED_MESSAGE,
    TOO_LARGE,
    TOO_LARGE_MESSAGE,
)

# A module raises these with words of its own.
WORDED = (CapabilityDenied, ModuleOff, SettingRefused, Refused)
# Django's own limits on a request's body, met as it is read.
TOO_MUCH = (RequestDataTooBig, TooManyFieldsSent, TooManyFilesSent)
SHARED = (*WORDED, *TOO_MUCH, ValidationError, Http404)


class Answer(NamedTuple):
    status: int
    code: str
    message: str
    fields: Mapping[str, str] = MappingProxyType({})  # the places a refusal names


def refusal_answer(refusal: Exception | HttpResponseNotAllowed) -> Answer:
    """The answer to one of SHARED, or to Ninja's own 405, which is a response and no
    exception. TypeError for anything else."""
    match refusal:
        case CapabilityDenied():
            return Answer(403, FORBIDDEN, refusal.message)
        case ModuleOff():
            return Answer(404, NOT_FOUND, refusal.message)
        case SettingRefused():
            return Answer(400, REFUSED, refusal.message)
        case Refused():
            return Answer(refusal.status, refusal.answer_code, refusal.message, refusal.fields)
        case ValidationError():
            return Answer(400, INVALID, INVALID_MESSAGE)
        case RequestDataTooBig() | TooManyFieldsSent() | TooManyFilesSent():
            return Answer(413, TOO_LARGE, TOO_LARGE_MESSAGE)
        case Http404():
            return Answer(404, NOT_FOUND, NOT_FOUND_MESSAGE)
        case HttpResponseNotAllowed():
            return Answer(405, METHOD_NOT_ALLOWED, METHOD_NOT_ALLOWED_MESSAGE)
    raise TypeError(f"not a shared refusal: {type(refusal).__name__}")


def visitor_answer(refusal: Exception) -> Answer:
    """`refusal_answer` for a visitor of the website: never a module's own words (nor the
    places it names), which may speak of the dashboard. A module that has something to say to a
    visitor catches its refusal and answers it itself."""
    answer = refusal_answer(refusal)
    if not isinstance(refusal, WORDED):
        return answer
    neutral = NOT_FOUND_MESSAGE if answer.status == 404 else REFUSED_MESSAGE
    return Answer(answer.status, answer.code, neutral)


Respond = Callable[[Answer], HttpResponse]


def logged_route(request) -> str:
    """The request's address for a visitors' log line: the route's pattern, because the
    address itself may hold a secret (`/shop/orders/{token}`)."""
    match = getattr(request, "resolver_match", None)
    return match.route if match else "-"


def answer_refusals(api: NinjaAPI, respond: Respond, *, visitors: logging.Logger | None = None):
    """Answer every one of SHARED that an endpoint of `api` raises. `visitors`: the log of a
    door that visitors use. It answers with `visitor_answer`, and a module's refusal nobody
    caught is logged there by its type, without its text."""

    def handler(request, exc):
        if visitors is None:
            return respond(refusal_answer(exc))
        if isinstance(exc, WORDED):
            visitors.warning(
                "siteapi.refused type=%s route=%s", type(exc).__name__, logged_route(request)
            )
        return respond(visitor_answer(exc))

    for kind in SHARED:
        api.add_exception_handler(kind, handler)


def json_not_allowed(view, respond: Respond):
    """`view` with Ninja's plain-text 405 in the door's error format (its Allow header
    kept)."""

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        if isinstance(response, HttpResponseNotAllowed):
            answer = respond(refusal_answer(response))
            answer["Allow"] = response["Allow"]
            return answer
        return response

    return wrapped
