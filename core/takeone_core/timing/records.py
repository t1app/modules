"""Reading the timings, and deleting the old ones."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db.models import Aggregate, Count, FloatField, Max, Q
from django.utils import timezone

from .models import Timing

KEEP_DAYS = 30


class Percentile(Aggregate):
    """Postgres' percentile_cont: the value below which `fraction` of the rows lie."""

    function = "percentile_cont"
    template = "%(function)s(%(fraction)s) WITHIN GROUP (ORDER BY %(expressions)s)"
    output_field = FloatField()

    def __init__(self, expression, fraction: float, **extra):
        super().__init__(expression, fraction=float(fraction), **extra)


@dataclass(frozen=True)
class Summary:
    key: str
    count: int
    failed: int
    median: float
    p95: float
    slowest: float


def prune(now: datetime | None = None) -> int:
    before = (now or timezone.now()) - timedelta(days=KEEP_DAYS)
    deleted, _ = Timing.objects.filter(started__lt=before).delete()
    return deleted


def summary(since: datetime, prefix: str = "") -> list[Summary]:
    """Per key since `since` (those starting with `prefix`), slowest median first."""
    rows = (
        Timing.objects.filter(started__gte=since, key__startswith=prefix)
        .values("key")
        .annotate(
            count=Count("id"),
            failed=Count("id", filter=Q(ok=False)),
            median=Percentile("seconds", 0.5),
            p95=Percentile("seconds", 0.95),
            slowest=Max("seconds"),
        )
        .order_by("-median", "key")
    )
    return [Summary(**row) for row in rows]


def recent(sessions: int, prefix: str = "") -> list[tuple[str, list[Timing]]]:
    """The newest `sessions` (those starting with `prefix`), newest first, each with its steps
    in the order they ended."""
    newest = list(
        Timing.objects.filter(session__startswith=prefix)
        .values("session")
        .annotate(last=Max("started"))
        .order_by("-last", "session")
        .values_list("session", flat=True)[:sessions]
    )
    found: dict[str, list[Timing]] = {session: [] for session in newest}
    for row in Timing.objects.filter(session__in=newest).order_by("id"):
        found[row.session].append(row)
    return list(found.items())
