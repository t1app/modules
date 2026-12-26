"""Edge cache purges by Cache-Tag (pages carry `Cache-Tag: site-<site.id>`).

`get_edge_cache()` returns the backend named by settings.TAKEONE_EDGE_CACHE:
`NoopEdgeCache` (default; dev, tests and self-hosting) or `CloudflareEdgeCache`.
`forget` is how a change tells the edge: it is tried again until it has worked.
"""

import logging
import time
from datetime import UTC, datetime
from hashlib import sha256
from typing import Protocol

import requests
from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string
from procrastinate.exceptions import AlreadyEnqueued

logger = logging.getLogger("takeone.cache")

# An answer made just before a change can reach the edge just after it was told to forget.
AGAIN_AFTER_S = 60


def tag_header(*tags: str) -> str:
    """A `Cache-Tag` header value: the tags comma-separated, as Cloudflare reads them (a
    space would join them into one tag that no purge matches). Tags are non-empty and
    hold no spaces or commas."""
    for tag in tags:
        if not tag or any(c in tag for c in ", "):
            raise ValueError(f"Not a cache tag: {tag!r}")
    return ",".join(tags)


class EdgeCache(Protocol):
    def purge_tags(self, tags: list[str]) -> None: ...


class EdgeCachePurgeError(RuntimeError):
    """The edge didn't confirm the purge; cached pages may be stale."""


class NoopEdgeCache:
    def purge_tags(self, tags: list[str]) -> None:
        return None


class CloudflareEdgeCache:
    """Cloudflare's purge-by-tag API (settings CLOUDFLARE_API_TOKEN, CLOUDFLARE_ZONE_ID)."""

    API = "https://api.cloudflare.com/client/v4/zones/{zone}/purge_cache"
    MAX_TAGS_PER_REQUEST = 30
    TIMEOUT_S = 10

    def __init__(self, api_token: str | None = None, zone_id: str | None = None):
        self.api_token = api_token or settings.CLOUDFLARE_API_TOKEN
        self.zone_id = zone_id or settings.CLOUDFLARE_ZONE_ID
        if not (self.api_token and self.zone_id):
            raise ValueError("Set CLOUDFLARE_API_TOKEN and CLOUDFLARE_ZONE_ID.")

    def purge_tags(self, tags: list[str]) -> None:
        unique = list(dict.fromkeys(t for t in tags if t))
        url = self.API.format(zone=self.zone_id)
        headers = {"Authorization": f"Bearer {self.api_token}"}
        for start in range(0, len(unique), self.MAX_TAGS_PER_REQUEST):
            batch = unique[start : start + self.MAX_TAGS_PER_REQUEST]
            try:
                response = requests.post(
                    url, json={"tags": batch}, headers=headers, timeout=self.TIMEOUT_S
                )
                body = response.json() if response.ok else {}
            except (requests.RequestException, ValueError) as e:
                raise EdgeCachePurgeError(f"Cloudflare purge failed: {e}") from e
            if not response.ok or not body.get("success"):
                errors = body.get("errors") if isinstance(body, dict) else None
                raise EdgeCachePurgeError(
                    f"Cloudflare purge failed: HTTP {response.status_code} {errors or ''}".strip()
                )


def get_edge_cache() -> EdgeCache:
    return import_string(settings.TAKEONE_EDGE_CACHE)()


def forget(tags: list[str], *, twice: bool = False) -> None:
    """Have the edge forget what carries these tags, once the running transaction commits. A
    failure is never raised: the job `purge_edge_cache` (themes.jobs) tries again until it has
    worked. With `twice`, for an address that stays the same, once more a minute or two later;
    that job is saved with the change itself, so it runs even if this process dies."""
    if twice:
        _repeat(tags)

    def now() -> None:
        try:
            get_edge_cache().purge_tags(tags)
        except Exception:
            logger.warning(
                "Edge cache purge of %s failed; trying again later.", tags, exc_info=True
            )
            _later(tags)

    transaction.on_commit(now, robust=True)


def _repeat(tags: list[str]) -> None:
    """The repeat. The changes of one minute share a job, which runs a whole minute after it is
    over: a page made just before the last of them has reached the edge by then."""
    minute = int(time.time()) // AGAIN_AFTER_S
    at = datetime.fromtimestamp((minute + 2) * AGAIN_AFTER_S, UTC)
    _later(tags, f"{minute}", schedule_at=at)


def _later(tags: list[str], share: str = "", **when) -> None:
    """The job that tells the edge again. One waits for the same tags and `share`, however many
    changes ask for it: it forgets for all of them. Until the transaction ends, another one that
    asks for the same waits for it."""
    from .themes.jobs import purge_edge_cache

    lock = sha256(",".join(tags).encode()).hexdigest()  # there may be thousands of them
    job = purge_edge_cache.configure(queueing_lock=f"purge:{lock}:{share}", **when)
    try:
        with transaction.atomic():  # a refusal must not spoil an outer transaction
            job.defer(tags=tags)
    except AlreadyEnqueued:
        pass
