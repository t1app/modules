"""No writes from other origins (D15).

The app (take.one) and every customer site (<name>.take.one) share one registrable
domain, so browsers treat them as the same site: SameSite cookies go along with a form
POST or a `fetch(..., {credentials: "include"})` from any site's JavaScript. This
middleware refuses every unsafe request (POST, PUT, PATCH, DELETE…) that a browser says
came from another origin, with 403 `cross_origin`:

- `Sec-Fetch-Site` present: anything but `same-origin` or `none` (typed in, a bookmark);
- without it (older browsers): an `Origin` that isn't the request's own origin.

A request with neither header (servers, webhooks, mail providers) goes on to the usual
CSRF and signature checks. A view that other origins may write to marks itself with
`@cross_origin_exempt`: it must carry an authority of its own, such as a signed token.
"""

import functools

from django.http import JsonResponse

SAFE_METHODS = ("GET", "HEAD", "OPTIONS", "TRACE")
SAME_ORIGIN = ("same-origin", "none")
CROSS_ORIGIN = "cross_origin"
MESSAGE = "This request came from another website, so it was refused."


def cross_origin_exempt(view):
    """`view` (not an async one) as a view that other origins may write to; the one given
    stays as it is. The mark is kept by decorators around it that use functools.wraps. On a
    class-based view's `dispatch` (method_decorator) it holds for its subclasses too: they
    inherit it, so mark no class that others build on."""

    @functools.wraps(view)
    def exempt(*args, **kwargs):
        return view(*args, **kwargs)

    exempt.cross_origin_exempt = True
    return exempt


def own_origin(request) -> str:
    return f"{request.scheme}://{request.get_host()}".lower()


def cross_origin(request) -> bool:
    """Whether the browser says this request came from another origin."""
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None:
        return site.strip().lower() not in SAME_ORIGIN
    origin = request.headers.get("Origin")
    return origin is not None and origin.strip().lower() != own_origin(request)


def refused() -> JsonResponse:
    """The same error shape as the app's API and the site API."""
    response = JsonResponse({"error": {"code": CROSS_ORIGIN, "message": MESSAGE}}, status=403)
    response["Cache-Control"] = "no-store"
    return response


class SameOriginWritesMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        """Before the view (and before CsrfViewMiddleware's own process_view, which
        runs after this one): the view decides whether it is exempt."""
        if request.method in SAFE_METHODS or not cross_origin(request):
            return None
        if getattr(view_func, "cross_origin_exempt", False) is True:
            return None
        return refused()
