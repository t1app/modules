"""`manage.py timings [--days N] [--key PREFIX] [--recent N] [--session PREFIX]`: how long each
step took (takeone_core.timing). By default, per key over the last day: how many, how many
failed, the median, the 95th percentile and the slowest. With --recent, the newest N sessions
instead, each with its steps."""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from takeone_core.timing.records import recent, summary


def _s(seconds: float) -> str:
    return f"{seconds:.2f}s"


class Command(BaseCommand):
    help = "How long each step took: per key (typical and slowest), or the newest sessions."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=float, default=1.0, help="The window (default 1).")
        parser.add_argument("--key", default="", help="Only keys starting with this.")
        parser.add_argument("--recent", type=int, default=0, help="Show the newest N sessions.")
        parser.add_argument("--session", default="", help="With --recent: those starting so.")

    def handle(self, *args, **options):
        if options["recent"] > 0:
            for session, rows in recent(options["recent"], options["session"]):
                self.stdout.write(f"{session}  ({rows[0].started:%Y-%m-%d %H:%M:%S})")
                for row in rows:
                    if row.key.startswith(options["key"]):
                        details = " ".join(f"{k}={v}" for k, v in sorted(row.details.items()))
                        failed = "" if row.ok else "  FAILED"
                        line = f"  {row.key:<28} {_s(row.seconds):>9}{failed}  {details}"
                        self.stdout.write(line.rstrip())
            return
        since = timezone.now() - timedelta(days=options["days"])
        rows = summary(since, options["key"])
        if not rows:
            self.stdout.write("Nothing was measured in that window.")
            return
        header = f"{'key':<28} {'count':>6} {'failed':>6} {'median':>9} {'p95':>9} {'slowest':>9}"
        self.stdout.write(header)
        for row in rows:
            self.stdout.write(
                f"{row.key:<28} {row.count:>6} {row.failed:>6} {_s(row.median):>9}"
                f" {_s(row.p95):>9} {_s(row.slowest):>9}"
            )
