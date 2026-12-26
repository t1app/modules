from django.db import models


class Timing(models.Model):
    """One measured step (takeone_core.timing). In the public schema: one table for every
    website."""

    session = models.CharField(max_length=100)
    key = models.CharField(max_length=64)
    started = models.DateTimeField(db_index=True)
    seconds = models.FloatField()
    ok = models.BooleanField(default=True)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [models.Index(fields=["key", "started"])]

    def __str__(self) -> str:
        return f"{self.session} {self.key} {self.seconds:.3f}s"
