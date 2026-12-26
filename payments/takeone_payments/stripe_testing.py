"""Testing the Stripe provider without the network: a fake HTTP client for StripeClient
(named by `TAKEONE_STRIPE_HTTP_CLIENT`) and signed webhook bodies."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from stripe import HTTPClient, WebhookSignature

NO_ANSWER = {"error": {"type": "invalid_request_error", "message": "No fake answer here."}}


class FakeStripeHTTP(HTTPClient):
    """Records each request as `(method, url, params, headers)` (params: the form fields,
    as Stripe encodes them, e.g. "line_items[0][quantity]") and answers the JSON set for
    its path with `answer`; a path without one answers 404."""

    name = "fake"

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, str, dict[str, str], dict[str, str]]] = []
        self.answers: dict[str, tuple[int, dict[str, Any]]] = {}

    def answer(self, path: str, body: dict[str, Any], status: int = 200) -> None:
        self.answers[path] = (status, body)

    def request(self, method, url, headers, post_data=None, *, _usage=None):
        parts = urlsplit(url)
        raw = post_data if post_data is not None else parts.query
        if isinstance(raw, bytes):
            raw = raw.decode()
        params = dict(parse_qsl(raw or "", keep_blank_values=True))
        self.calls.append((method.upper(), url, params, dict(headers or {})))
        status, body = self.answers.get(parts.path, (404, NO_ANSWER))
        return json.dumps(body), status, {}

    def request_stream(self, method, url, headers, post_data=None, *, _usage=None):
        raise NotImplementedError("the fake answers whole responses only")

    def close(self) -> None:
        pass


def signed(payload: dict[str, Any], secret: str) -> tuple[bytes, Mapping[str, str]]:
    """A webhook body and its headers, signed with `secret` as Stripe signs them."""
    body = json.dumps(payload)
    header = WebhookSignature.generate_signature_header(body, secret)
    return body.encode(), {"Stripe-Signature": header}
