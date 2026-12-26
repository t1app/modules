"""The emails' background jobs (found by Procrastinate's task autodiscovery)."""

from takeone_core.retry import retry_if_cut_off
from takeone_core.tenancy.jobs import tenant_task

from . import service


# Safe to run again: a run that began to send has claimed the row, and no other sends it.
@retry_if_cut_off
@tenant_task(queue="default")
def send_email_again(schema_name: str, email_id: int) -> None:
    """The next try of a waiting email (`service.try_again`)."""
    service.try_again(email_id)
