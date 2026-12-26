"""Stand-ins for the safe fetcher's network, for every module's tests (no live network).

`FakeResolver` answers DNS lookups from a dict (a public address by default) and
`FakeTransport` serves pages from a dict {url: (status, headers, body)}; robots.txt is
404 unless given. They behave like the ones in takeone_core's own test_fetch.py:

    fetcher = Fetcher(resolver=FakeResolver(), transport=FakeTransport(pages))
"""

from __future__ import annotations

import time

from takeone_core.fetch import Fetcher, TransportRequest, TransportResponse

PUBLIC_IP = "93.184.215.14"
PUBLIC_IP6 = "2606:2800:21f:cb07:6820:80da:af6b:8b2c"


class FakeResolver:
    def __init__(self, answers: dict[str, list[str]] | None = None, default=(PUBLIC_IP,)):
        self.answers = answers or {}
        self.default = list(default)
        self.calls: list[str] = []

    def __call__(self, host: str) -> list[str]:
        self.calls.append(host)
        return list(self.answers.get(host, self.default))


class FakeTransport:
    """Serves pages from a dict {url: (status, headers, body)}; robots.txt is 404 unless
    given. `body` can be bytes or a list of chunks; `delay` sleeps before each chunk."""

    def __init__(self, pages=None, delay: float = 0.0):
        self.pages = dict(pages or {})
        self.delay = delay
        self.requests: list[TransportRequest] = []

    def __call__(self, request: TransportRequest) -> TransportResponse:
        self.requests.append(request)
        url = f"{request.scheme}://{request.host}{request.target}"
        status, headers, body = self.pages.get(url, (404, {}, b"not found"))
        chunks = body if isinstance(body, list) else [body]
        delay = self.delay

        def stream():
            for chunk in chunks:
                if delay:
                    time.sleep(delay)
                yield chunk

        return TransportResponse(status=status, headers=dict(headers), chunks=stream())

    def page_requests(self):
        return [r for r in self.requests if r.target != "/robots.txt"]


def fake_fetcher(
    pages=None, resolver=None, **kwargs
) -> tuple[Fetcher, FakeTransport, FakeResolver]:
    """A Fetcher on the fakes: (fetcher, transport, resolver)."""
    transport = pages if isinstance(pages, FakeTransport) else FakeTransport(pages)
    resolver = resolver or FakeResolver()
    return Fetcher(resolver=resolver, transport=transport, **kwargs), transport, resolver
