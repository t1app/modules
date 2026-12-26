"""Background tasks that may be run again when their worker died mid-way.

A worker can be killed while it runs a job (SIGKILL, out of memory, a deploy that
outlasted the worker's stop grace). Procrastinate then leaves the job "doing" for ever.
`recover_stalled_jobs` (takeone_platform.control.jobs) runs every minute: a cut-off job
of a task marked here is run again, once; any other task's is only logged.

Mark a task only when running it twice is harmless: it checks what was already done
(provisioning a business), or writes a "sent" marker before or atomically with what it
sends, so a second run skips it (verification codes, the waitlist email).

    @retry_if_cut_off
    @app.task(queue="default")
    def send_something(...): ...
"""

import json
import logging

from asgiref.sync import async_to_sync
from django.db import transaction
from procrastinate.contrib.django import app
from procrastinate.jobs import Status

logger = logging.getLogger("takeone.jobs")

SAFE_TO_RETRY: set[str] = set()


def retry_if_cut_off(task):
    """Mark a Procrastinate task as safe to run once more after a worker died in it."""
    SAFE_TO_RETRY.add(task.name)
    return task


FAIL_IF_CUT_OFF: set[str] = set()


def fail_if_cut_off(task):
    """Mark a Procrastinate task whose job is only marked failed after a worker died in it: what
    it did is ended elsewhere, and the job would hold its lock for good."""
    FAIL_IF_CUT_OFF.add(task.name)
    return task


def task_kwargs(job) -> dict:
    """A Procrastinate job's arguments as a dict (the Django connector leaves jsonb as
    text)."""
    kwargs = job.task_kwargs
    if isinstance(kwargs, str | bytes):
        try:
            kwargs = json.loads(kwargs)
        except ValueError:
            kwargs = {}
    return kwargs if isinstance(kwargs, dict) else {}


def fail_cut_off_job(job) -> bool:
    """Mark a cut-off ('doing') Procrastinate job failed. False if it was no longer
    'doing' or 'todo' (its worker, only presumed dead, finished it meanwhile)."""
    try:
        with transaction.atomic():  # a refused finish must not spoil an outer transaction
            async_to_sync(app.job_manager.finish_job_by_id_async)(
                job.id, status=Status.FAILED, delete_job=False
            )
    except Exception:
        logger.warning("jobs.cut_off_already_finished procrastinate_job=%s", job.id)
        return False
    return True


def defer_again(job) -> int:
    """Queue a FRESH Procrastinate job with the task, queue and arguments of the cut-off
    `job` (marked failed first, fail_cut_off_job); returns its id.

    Never the same job id: Procrastinate finishes a job whatever it is ('todo' or
    'doing'), so a worker that only looked dead (missed heartbeats) and returns later
    would mark a re-queued job of the same id done and it would never run again. Its
    late finish of the old, already failed, job is refused instead (an error in that
    worker's log, nothing else)."""
    fresh = job.evolve(
        id=None,
        status=None,
        attempts=0,
        worker_id=None,
        abort_requested=False,
        scheduled_at=None,  # as soon as a worker is free
        task_kwargs=task_kwargs(job),
    )
    return async_to_sync(app.job_manager.defer_job_async)(fresh).id
