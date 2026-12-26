"""Version retention and the repository's clean-up: the daily sweep `themes.prune_versions`. And
the edge cache's further tries, `purge_edge_cache`."""

import logging

from django.db import transaction
from procrastinate import BaseRetryStrategy, RetryDecision
from procrastinate.contrib.django import app

from takeone_core.cache import get_edge_cache
from takeone_core.retry import retry_if_cut_off

from . import repository
from .builds import delete_output
from .files import lock_site
from .models import SiteTheme, SiteVersion

logger = logging.getLogger("takeone.themes")

KEEP_LAST = 100


class Steady(BaseRetryStrategy):
    """Again after 1, 2, 4 and 8 minutes, then every 10, for a day: by then the edge has
    forgotten a page or a picture by itself."""

    FIRST, LONGEST = 60, 600  # seconds
    TRIES = 147

    def get_retry_decision(self, *, exception, job) -> RetryDecision | None:
        if job.attempts >= self.TRIES:
            return None
        wait = min(self.FIRST * 2 ** min(job.attempts, 10), self.LONGEST)
        return RetryDecision(retry_in={"seconds": wait})


@retry_if_cut_off
@app.task(
    # Its name from when it was the platform's. The release before this one knows it by no
    # other, and its workers take these jobs during a deploy and after a rollback.
    name="takeone_platform.sites.jobs.purge_edge_cache",
    queue="maintenance",
    retry=Steady(),
)
def purge_edge_cache(tags: list[str]) -> None:
    """Tell the edge to forget these tags (takeone_core.cache.forget; tags only, no business
    data). Raises until the edge confirms, so Procrastinate tries again."""
    get_edge_cache().purge_tags(tags)


def prune_versions() -> int:
    """Delete the current website's versions except the last KEEP_LAST, the published one and
    pinned ones, tidy the repository, then the build outputs of the deleted ones. How many
    versions."""
    with transaction.atomic():
        lock_site()  # a save waits for this, or this for a save (themes.files)
        site = SiteTheme.current()
        keep = set(
            SiteVersion.objects.filter(site=site)
            .order_by("-number")
            .values_list("pk", flat=True)[:KEEP_LAST]
        )
        if site.published_version_id:
            keep.add(site.published_version_id)
        pruned = SiteVersion.objects.filter(site=site, pinned=False).exclude(pk__in=keep)
        prefixes = list(
            pruned.exclude(published_prefix="").values_list("published_prefix", flat=True)
        )
        deleted, _ = pruned.delete()
        commits = dict(SiteVersion.objects.filter(site=site).values_list("number", "commit"))
        if commits and (missing := repository.tidy(site.repository, commits)):
            logger.error("themes.commits_missing versions=%s", missing)
    for prefix in sorted(prefixes):
        delete_output(prefix)
    return deleted
