from procrastinate.contrib.django import app

from .records import prune


@app.periodic(cron="23 4 * * *")  # daily
@app.task(queue="maintenance", queueing_lock="prune_timings")
def prune_timings(timestamp: int) -> int:
    """Delete the timings older than KEEP_DAYS; how many."""
    return prune()
