"""The background work of a website's own server: the codes to sign in with; and, when a worker
died in the middle of something (takeone_core.retry), its job is run again when that is harmless,
and else marked failed, so that it holds no lock."""

import logging

from asgiref.sync import async_to_sync
from django.conf import settings
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob
from procrastinate.exceptions import AlreadyEnqueued
from takeone_core.retry import SAFE_TO_RETRY, defer_again, fail_cut_off_job, task_kwargs

logger = logging.getLogger("takeone.jobs")

TRIES = 2  # what takes its worker down each time isn't tried for ever


def _failed_before(job) -> int:
    """How often this very work failed, this time too."""
    same = ProcrastinateJob.objects.filter(
        task_name=job.task_name, args=task_kwargs(job), status="failed"
    )
    return same.count()


@app.task(queue="default")
def send_sign_in_code(email: str, browser_hash: str) -> None:
    from .sign_in import send_code

    send_code(email, browser_hash)


@app.periodic(cron="* * * * *")
@app.task(queue="maintenance", queueing_lock="recover_cut_off")
def recover_cut_off(timestamp: int) -> None:
    stalled = async_to_sync(app.job_manager.get_stalled_jobs)(
        seconds_since_heartbeat=settings.STALLED_WORKER_SECONDS
    )
    for job in stalled:
        if not fail_cut_off_job(job):  # its worker finished it meanwhile
            continue
        again = job.task_name in SAFE_TO_RETRY and _failed_before(job) <= TRIES
        logger.warning("jobs.cut_off task=%s again=%s", job.task_name, again)
        if again:
            try:
                defer_again(job)
            except AlreadyEnqueued:  # a periodic one: the next waits already
                pass
