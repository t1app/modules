"""Rate-limit counters (D14), in the shared schema: one row per key and fixed window."""

from django.db import models


class RateWindow(models.Model):
    """How many hits `key` had in the fixed window starting at `window_start`.

    Written only by limits.under_limit (one atomic upsert per hit); windows older than
    a day are deleted by jobs.prune_rate_windows."""

    key = models.CharField(max_length=200)
    window_start = models.DateTimeField()
    count = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["key", "window_start"], name="rate_window_unique")
        ]

    def __str__(self):
        return f"{self.key} @ {self.window_start:%Y-%m-%d %H:%M:%S}: {self.count}"
