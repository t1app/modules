"""The shop's background jobs (found by Procrastinate's task autodiscovery, plan D7)."""

from takeone_core.tenancy.jobs import tenant_task

from .scrape import run as scrape_run


@tenant_task(queue="imports", waits=True)
def scrape_shop(
    schema_name: str, base_url: str, own_shop: bool, starter: dict, origin_id: int | None = None
) -> None:
    """Scrape another shop and save its new products as drafts (`scrape.run`): the
    starter is resolved again (a revoked key ends it), and the chat that started it
    hears how it went. Deferred with a lock per website (`scrape.run.LOCK`), so a
    website's scrapes run one at a time."""
    scrape_run.in_job(base_url, own_shop, starter, origin_id)
