"""Rate-limit housekeeping (found by Procrastinate's task autodiscovery)."""

from datetime import timedelta

from django.utils import timezone
from procrastinate.contrib.django import app

from .models import RateWindow

KEEP = timedelta(days=1)


def delete_old_windows() -> int:
    """Delete windows that started more than KEEP ago; returns how many."""
    deleted, _ = RateWindow.objects.filter(window_start__lt=timezone.now() - KEEP).delete()
    return deleted


@app.periodic(cron="41 * * * *")  # hourly
@app.task(queue="maintenance")
def prune_rate_windows(timestamp: int) -> int:
    return delete_old_windows()
