"""The contracts' stand-ins, for every module's tests.

The `fake_payments` fixture (registered in the root conftest.py) installs a
`FakePayments` (a payments implementation with no provider) and restores whatever was
registered before:

    def test_checkout(fake_payments):
        ...
        assert fake_payments.requests[0].ref == order.ref

`declarations_restored()` forgets whatever is declared inside it, `registry_restored()`
whatever capabilities are registered.

`ContentClient` asks the content API (takeone_core.content.router) as the panel or a program
does, for a module's tests of its own content types:

    @pytest.mark.parametrize("door", CONTENT_DOORS)
    def test_an_order_is_marked_as_sent(shop, door):
        client = ContentClient(door, shop)
        assert client.post("/shop/orders/do/sent", {"ids": ["1001"]}).body["count"] == 1
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any, Literal, NamedTuple
from unittest import mock

import pytest
from django.apps import apps
from django.conf import settings
from django.test import Client
from django.utils.module_loading import import_string

from takeone_core import capabilities

from . import declaration, payments
from .payments import Collection, PaymentRequest


class FakePayments:
    def __init__(self, ready: bool = True):
        self._ready = ready
        self.requests: list[PaymentRequest] = []

    def ready(self) -> bool:
        return self._ready

    def collect(self, request: PaymentRequest) -> Collection:
        self.requests.append(request)
        n = len(self.requests)
        return Collection(f"pay_{n}", f"https://pay.test/{n}")


@pytest.fixture
def fake_payments():
    previous = payments._impl
    fake = FakePayments()
    payments.register_payments(fake)
    yield fake
    payments._impl = previous


@contextmanager
def declarations_restored() -> Iterator[None]:
    """For tests: whatever is declared inside is forgotten afterwards."""
    saved = dict(declaration._declared)
    try:
        yield
    finally:
        declaration._declared.clear()
        declaration._declared.update(saved)


@contextmanager
def registry_restored() -> Iterator[None]:
    """For tests: whatever capability is registered inside is forgotten afterwards."""
    saved = (dict(capabilities._registered), set(capabilities._owner_only))
    try:
        yield
    finally:
        capabilities._registered.clear()
        capabilities._registered.update(saved[0])
        capabilities._owner_only.clear()
        capabilities._owner_only.update(saved[1])


CONTENT_DOORS = ("app", "key")


class Answered(NamedTuple):
    """`body`: JSON as Python has it, a download's bytes, or None when nothing came back."""

    status: int
    body: Any


class ContentClient:
    """The content API of `website` through one of the owner's doors, as they are mounted:
    "app", for somebody signed in to take.one, or "key", for a program with an API key made for
    `access`. A path starts below `/content`.

    `may`: the capabilities the person holds, who for a key is the one who made it; without it,
    every one registered. `holds` is what that comes to at this door: a key never has a
    capability its registration doesn't give to keys. `name` tells one member from another. The
    app's door is the platform's: where that isn't mounted (a self-host), the test is skipped."""

    def __init__(
        self,
        door: Literal["app", "key"],
        website,
        *,
        may: Iterable[str] | None = None,
        access: capabilities.KeyAccess = "read_write",
        name: str = "content",
    ):
        self.website = website
        self.name = name
        self.may = capabilities.registered() if may is None else frozenset(may)
        if door == "app":
            if settings.TAKEONE_TENANCY != "multi":
                pytest.skip("the app's door is the platform's")
            self.client = Client(HTTP_HOST=settings.TAKEONE_BASE_DOMAIN)
            self.client.force_login(self._member())
            self.root = f"/app/api/sites/{website.slug}/content"
            self.holds = self.may
        else:
            self.client = Client(
                HTTP_HOST=settings.TAKEONE_BASE_DOMAIN,
                HTTP_AUTHORIZATION=f"Bearer {self._key(access)}",
            )
            self.root = f"/api/v1/websites/{website.slug}/content"
            self.holds = self.may & capabilities.for_keys(access)

    def _member(self):
        """Somebody signed in who belongs to the website, by the platform's own test helper."""
        verified_user = import_string("takeone_platform.control.testing.verified_user")
        user = verified_user(f"{self.name}@{self.website.slug}.example")
        members = apps.get_model("takeone_control", "Membership").objects
        members.get_or_create(user=user, tenant=self.website, defaults={"role": "collaborator"})
        return user

    def _key(self, access: capabilities.KeyAccess) -> str:
        from takeone_core.modules.keys import create_key
        from takeone_core.tenancy.context import tenant_context

        maker = capabilities.Actor("person", 1, None, capabilities.registered())
        with tenant_context(self.website):
            return create_key(maker, "Tests", access)[1]

    def get(self, path: str = "", **query: str | int) -> Answered:
        return self._send("get", path, query)

    def post(self, path: str, body: Any, *, key: str | None = None) -> Answered:
        """`key`: the request's Idempotency-Key."""
        return self._change("post", path, body, key)

    def patch(self, path: str, body: Any, *, key: str | None = None) -> Answered:
        return self._change("patch", path, body, key)

    def _change(self, method: str, path: str, body: Any, key: str | None) -> Answered:
        headers = {} if key is None else {"Idempotency-Key": key}
        sent = json.dumps(body)
        return self._send(method, path, sent, content_type="application/json", headers=headers)

    def upload(self, path: str, file) -> Answered:
        """`file`: a SimpleUploadedFile."""
        return self._send("post", path, {"file": file})

    def holding(self):
        """A context in which everybody holds `may`, as in this client's requests: for what
        runs after one, such as the job that prepares a big download."""
        return mock.patch.object(capabilities, "_capabilities_of", lambda user, site: self.may)

    def _send(self, method: str, path: str, *args, **options) -> Answered:
        from takeone_core.tenancy.context import tenant_context

        with self.holding(), tenant_context(self.website):  # and back to where the test is
            response = getattr(self.client, method)(self.root + path, *args, **options)
            if response.get("Content-Type", "").startswith("application/json"):
                return Answered(response.status_code, response.json())
            whole = b"".join(response.streaming_content) if response.streaming else response.content
        return Answered(response.status_code, whole or None)
