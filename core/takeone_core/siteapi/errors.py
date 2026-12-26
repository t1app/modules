"""The site API's error format, the same as the app's (/app/api/): every non-2xx answer
under /_tk/api/ is {"error": {"code": <code>, "message": <visitor-facing text>}} with
Cache-Control: no-store. SameOriginWritesMiddleware's `cross_origin` refusal has this
shape too. The key door (takeone_server.key_api) answers in it as well; there a refusal may name its
places: `fields`, beside the message."""

import math
from collections.abc import Mapping

from django.http import JsonResponse

CSRF_FAILED = "csrf_failed"
RATE_LIMITED = "rate_limited"
INVALID = "invalid"
FORBIDDEN = "forbidden"
NOT_FOUND = "not_found"
METHOD_NOT_ALLOWED = "method_not_allowed"
NO_CLIENT_IP = "no_client_ip"
OFFLINE = "offline"
TOO_LARGE = "too_large"
SERVER_ERROR = "server_error"
# Ninja's HttpError statuses other than 400/404 keep their status, with these codes
# (any other 4xx: "refused").
HTTP_CODES = {
    401: "unauthorized",
    403: FORBIDDEN,
    405: METHOD_NOT_ALLOWED,
    409: "conflict",
    413: TOO_LARGE,
    429: RATE_LIMITED,
}
REFUSED = "refused"

CSRF_FAILED_MESSAGE = "This page was open too long. Reload it and try again."
RATE_LIMITED_MESSAGE = "Too many requests. Try again later."
INVALID_MESSAGE = "Check what you entered and try again."
NOT_FOUND_MESSAGE = "Not found."
METHOD_NOT_ALLOWED_MESSAGE = "This address doesn't take that kind of request."
NO_CLIENT_IP_MESSAGE = "We couldn't tell where this request came from, so it was refused."
OFFLINE_MESSAGE = "This website is taking a break. Try again another day."
TOO_LARGE_MESSAGE = "This is too much to send at once."
REFUSED_MESSAGE = "This request couldn't be completed."
SERVER_ERROR_MESSAGE = "Something went wrong on our side. Try again in a moment."


class SiteApiError(Exception):
    """Raised by an endpoint (or a check it makes): answered as error_response."""

    code = SERVER_ERROR
    status = 500

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

    def response(self) -> JsonResponse:
        return error_response(self.code, self.message, self.status)


class Offline(SiteApiError):
    """The website is offline (contracts.platform.is_online): nothing new is taken in."""

    code = OFFLINE
    status = 503

    def __init__(self):
        super().__init__(OFFLINE_MESSAGE)


class CsrfFailed(SiteApiError):
    code = CSRF_FAILED
    status = 403

    def __init__(self, message: str = CSRF_FAILED_MESSAGE):
        super().__init__(message)


class SiteRateLimited(SiteApiError):
    """Over a limit (siteapi.limits). Named apart from the credits' RateLimited."""

    code = RATE_LIMITED
    status = 429

    def __init__(self, message: str = RATE_LIMITED_MESSAGE, *, retry_after: float = 60):
        super().__init__(message)
        self.retry_after = max(1, math.ceil(retry_after))

    def response(self) -> JsonResponse:
        response = super().response()
        response["Retry-After"] = str(self.retry_after)
        return response


class NoClientIp(SiteApiError):
    """The client IP (for the rate limits) is unknown (limits.client_ip)."""

    code = NO_CLIENT_IP
    status = 403

    def __init__(self, message: str = NO_CLIENT_IP_MESSAGE):
        super().__init__(message)


def error_response(
    code: str, message: str, status: int, fields: Mapping[str, str] | None = None
) -> JsonResponse:
    error = {"code": code, "message": message}
    if fields:
        error["fields"] = dict(fields)
    response = JsonResponse({"error": error}, status=status)
    response["Cache-Control"] = "no-store"
    return response


def not_found_view(request, *args, **kwargs) -> JsonResponse:
    """Any /_tk/api/ path no module has."""
    return error_response(NOT_FOUND, NOT_FOUND_MESSAGE, 404)
