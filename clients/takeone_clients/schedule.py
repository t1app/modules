"""When the rules reach a client next: the `Due` rows (docs/specs/2026-12-26-clients-and-follow-
ups-design.md, part 3). The sending is sending.py's.

- **A happening rule** makes one Due for each happening of its kinds at or after `counts_from`:
  `h<happening id>`, due when the wait is over.
- **A quiet rule** keeps one Due a client, for the last happening of its kinds:
  `q<its time, UTC, to the minute>`, due `days` and the wait after it. A newer happening
  replaces it, so a client who came again starts the count again.
- **A date rule** has the Due of the next days (`WINDOW_DAYS`), made by the sweep each time it
  runs (`dates`): `d<year>` for a date every year, `d<YYYYMMDD>` for one date. A day is the
  website's own (its time zone). A wait before the date is in whole days.

**A rule doesn't reach back**: it counts what happens from `counts_from`, the time
it was switched on. Only `rebuild(rule, reach_back=True)`, after the owner said yes to the count
(`who_would`), sets the start back (counts_from None): a quiet rule then reaches every client
whose last happening is older, at once. A happening rule never reaches back, and a date rule
never sends for a day before the one it was switched on: a birthday is greeted on its day,
not late.

What was sent once for an occurrence (`Sent`) is never made due again."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Max, Q
from django.db.models.fields.json import KeyTextTransform
from django.utils import timezone
from takeone_core.contracts.modules import visit_me
from takeone_core.contracts.platform import site_details
from takeone_core.tenancy.context import current_tenant

from .models import Client, Due, Happening, Rule, Sent, Switched
from .rules import Blocks, Happened, OnDate, Quiet, kept

logger = logging.getLogger("takeone.clients")

SWEEP = "clients.send"
WINDOW_DAYS = 2  # a date rule's Due are made this many days ahead (and for today)

# (client id, occurrence) -> when it is due
Wanted = dict[tuple[int, str], datetime]


def wait_of(blocks: Blocks) -> timedelta:
    return timedelta(days=blocks.wait.days, hours=blocks.wait.hours)


def zone_of(time_zone: str) -> ZoneInfo | None:
    """The website's time zone, or None when it has none that is known."""
    if not time_zone:
        return None
    try:
        return ZoneInfo(time_zone)
    except Exception:  # ZoneInfoNotFoundError, ValueError on a path-like name
        return None


def website_zone() -> ZoneInfo | None:
    """The time zone of the website's newest saved version, published or not: rules are made
    and switched on before launch; the sweep sends only once it is published."""
    tenant = current_tenant()
    return zone_of(site_details(tenant, newest=True).time_zone) if tenant is not None else None


def quiet_occurrence(at: datetime) -> str:
    return f"q{at.astimezone(UTC):%Y%m%d%H%M}"


def date_occurrence(when: OnDate, day: date) -> str:
    """The occurrence of the date `day` (the client's date in the year it falls)."""
    return f"d{day.year}" if when.yearly else f"d{day:%Y%m%d}"


def stored_date(value) -> date | None:
    """A date field's value (ISO, service.field_value), or None."""
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _rules_on():
    for rule in Rule.objects.filter(on=True).order_by("pk"):
        if (blocks := kept(rule)) is not None:
            yield rule, blocks


def _sent(rule_id: int | None, prefix: str, client_ids=None) -> set[tuple[int, str]]:
    if rule_id is None:
        return set()
    found = Sent.objects.filter(rule_id=rule_id, occurrence__startswith=prefix)
    if client_ids is not None:
        found = found.filter(client_id__in=client_ids)
    return set(found.values_list("client_id", "occurrence"))


# --- what a rule wants due --------------------------------------------------------------------


def wanted(
    blocks: Blocks,
    counts_from: datetime | None,
    now: datetime,
    *,
    rule_id: int | None = None,
    client_ids: list[int] | None = None,
) -> Wanted:
    """The Due rows a rule of `blocks` counting from `counts_from` (None: from always) should
    have now, but for what it already sent (`rule_id`'s Sent); only of `client_ids` if given."""
    when = blocks.when
    if isinstance(when, Happened):
        return _happened(blocks, counts_from, rule_id, client_ids)
    if isinstance(when, Quiet):
        return _quiet(blocks, counts_from, rule_id, client_ids)
    zone = website_zone()
    return _dates(blocks, counts_from, now, zone, rule_id) if zone is not None else {}


def _happened(blocks, counts_from, rule_id, client_ids) -> Wanted:
    if counts_from is None:  # a happening rule never reaches back
        return {}
    found = Happening.objects.filter(kind__in=blocks.when.kinds, at__gte=counts_from)
    if client_ids is not None:
        found = found.filter(client_id__in=client_ids)
    sent, wait = _sent(rule_id, "h", client_ids), wait_of(blocks)
    return {
        (client_id, f"h{pk}"): at + wait
        for pk, client_id, at in found.values_list("pk", "client_id", "at")
        if (client_id, f"h{pk}") not in sent
    }


def _quiet(blocks, counts_from, rule_id, client_ids) -> Wanted:
    found = Happening.objects.filter(kind__in=blocks.when.kinds)
    if client_ids is not None:
        found = found.filter(client_id__in=client_ids)
    lasts = found.values("client_id").annotate(last=Max("at")).values_list("client_id", "last")
    sent = _sent(rule_id, "q", client_ids)
    span = timedelta(days=blocks.when.days) + wait_of(blocks)
    out = {}
    for client_id, last in lasts:
        if counts_from is not None and last < counts_from:
            continue
        key = (client_id, quiet_occurrence(last))
        if key not in sent:
            out[key] = last + span
    return out


def _dates(blocks, counts_from, now, zone, rule_id, client_ids=None) -> Wanted:
    """The occurrences sent in the next WINDOW_DAYS days (today included), but none for a day
    before the one the rule counts from."""
    when = blocks.when
    today = now.astimezone(zone).date()
    first = today if counts_from is None else max(today, counts_from.astimezone(zone).date())
    value = KeyTextTransform(when.field, "fields")
    sent, out = _sent(rule_id, "d", client_ids), {}
    for offset in range(WINDOW_DAYS + 1):
        send_day = today + timedelta(days=offset)
        if send_day < first:
            continue
        day = send_day - timedelta(days=blocks.wait.days)  # the client's date
        clients = Client.objects.annotate(value=value)
        if client_ids is not None:
            clients = clients.filter(pk__in=client_ids)
        if when.yearly:
            ends = [f"-{day:%m-%d}"]
            if day.month == 2 and day.day == 28 and not _leap(day.year):
                ends.append("-02-29")  # born on 29 February: greeted on the 28th
            either = Q()
            for end in ends:
                either |= Q(value__endswith=end)
            matching = clients.filter(either)
        else:
            matching = clients.filter(value=day.isoformat())
        due_at = datetime.combine(send_day, time(0), tzinfo=zone) + timedelta(
            hours=blocks.wait.hours
        )
        for client_id, stored in matching.values_list("pk", "value"):
            if stored_date(stored) is None:
                continue
            key = (client_id, date_occurrence(when, day))
            if key not in sent:
                out[key] = due_at
    return out


def _leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


# --- writing them -----------------------------------------------------------------------------


def _keep(
    rule: Rule,
    want: Wanted,
    *,
    one_a_client: bool,
    keep_later: bool = False,
    not_before: datetime | None = None,
) -> datetime | None:
    """Make the rule's Due rows of `want`, and move those there are to their time; with
    `one_a_client` (a quiet rule) a client's other Due of the rule goes; with `keep_later` (a
    date rule, made again at every sweep) a Due the sweep put off stays put off; with
    `not_before`, no new one is made that was due before it (a Due the sweep
    dropped, for a client it may not email then, isn't made again once they may). The earliest
    new time, for the visit."""
    if not want:
        return None
    clients = {client_id for client_id, _ in want}
    there = {
        (due.client_id, due.occurrence): due
        for due in Due.objects.filter(rule=rule, client_id__in=clients)
    }
    gone = [due.pk for key, due in there.items() if one_a_client and key not in want]
    Due.objects.filter(pk__in=gone).delete()
    moved = []
    for key, due_at in want.items():
        due = there.get(key)
        if due is None or due.due_at == due_at or (keep_later and due.due_at > due_at):
            continue
        due.due_at = due_at
        moved.append(due)
    Due.objects.bulk_update(moved, ["due_at"])
    made = [
        Due(rule=rule, client_id=client_id, occurrence=occurrence, due_at=due_at)
        for (client_id, occurrence), due_at in want.items()
        if (client_id, occurrence) not in there and (not_before is None or due_at >= not_before)
    ]
    Due.objects.bulk_create(made, ignore_conflicts=True)  # a second maker at the same time
    changed = [due.due_at for due in moved + made]
    return min(changed) if changed else None


def schedule_for(client: Client, happening: Happening) -> None:
    """Work out again when each rule that is on reaches `client`, now that `happening` was
    recorded: inside the transaction that recorded it, with the client locked."""
    earliest = []
    for rule, blocks in _rules_on():
        when = blocks.when
        if not isinstance(when, Happened | Quiet) or happening.kind not in when.kinds:
            continue
        if isinstance(when, Happened):
            if rule.counts_from is not None and happening.at < rule.counts_from:
                continue
            want = {(client.pk, f"h{happening.pk}"): happening.at + wait_of(blocks)}
        else:
            want = _quiet(blocks, rule.counts_from, rule.pk, [client.pk])
            if not want:  # its last happening is from before the rule counts
                continue
        if (at := _keep(rule, want, one_a_client=isinstance(when, Quiet))) is not None:
            earliest.append(at)
    if earliest:
        visit_me(SWEEP, min(earliest))


def rebuild(rule: Rule, reach_back: bool) -> int:
    """Work out the Due rows of `rule`, which is on, from what is known; after it was switched
    on or changed. With `reach_back` (only after the owner's yes to `who_would`'s count), a
    quiet or date rule counts from always: every client whose last happening is long enough ago
    is due at once. Without it, no new Due is made whose time is already past:
    those there are may move, but what the sweep dropped (a client it might not email then)
    isn't made again by a change of the rule's text; a date rule's today is made by the sweep
    (`dates`). The rule's Due rows there are then; 0 for a rule that is off."""
    now = timezone.now()
    with transaction.atomic():
        rule = Rule.objects.select_for_update().filter(pk=rule.pk).first()
        blocks = kept(rule) if rule is not None and rule.on else None
        if blocks is None:
            return 0
        if reach_back and not isinstance(blocks.when, Happened):
            rule.counts_from = None
            rule.save(update_fields=["counts_from", "changed"])
        want = wanted(blocks, rule.counts_from, now, rule_id=rule.pk)
        earliest = _keep(
            rule,
            want,
            one_a_client=isinstance(blocks.when, Quiet),
            keep_later=isinstance(blocks.when, OnDate),
            not_before=None if reach_back else now,
        )
        if earliest is not None:
            visit_me(SWEEP, earliest)
        return Due.objects.filter(rule=rule).count()


def module_switched(sender, module: str, enabled: bool, **kwargs) -> None:
    """`contracts.modules.module_switched`, on commit. Switched off: the time is kept
    (`Switched.off_at`). Switched on again: it is caught up with (`caught_up`)."""
    if module != "clients" or current_tenant() is None:
        return
    now = timezone.now()
    with transaction.atomic():
        row, _ = Switched.objects.select_for_update().get_or_create(pk=1)
        if not enabled:
            row.off_at = now
            row.save(update_fields=["off_at"])
            return
        # Off before this release, or its receiver lost: caught up with all the same.
        if row.off_at is None and row.caught_up_at is None:
            row.off_at = now
        _catch_up(row, now)


def caught_up(now: datetime) -> None:
    """The module came back on: what fell due while it was off goes, and the rules
    that are on count from now, as a rule that is switched on does: being off was a pause for
    every rule. Once for each time it was switched off, whichever comes first: the switch's
    receiver, which runs just after the commit, or a sweep that runs before it. The sweep
    calls it first, so whatever the timing nothing of then is sent."""
    row = Switched.objects.filter(pk=1).first()
    if row is None or not _behind(row):
        return
    with transaction.atomic():
        row = Switched.objects.select_for_update().filter(pk=1).first()
        if row is not None:
            _catch_up(row, now)


def _behind(row: Switched) -> bool:
    return row.off_at is not None and (row.caught_up_at is None or row.caught_up_at < row.off_at)


def _catch_up(row: Switched, now: datetime) -> None:
    """Under the row's lock."""
    if not _behind(row):
        return
    Due.objects.filter(due_at__lte=now).delete()
    Rule.objects.filter(on=True).update(counts_from=now, changed=now)
    row.caught_up_at = max(now, row.off_at)
    row.save(update_fields=["off_at", "caught_up_at"])


def dates(now: datetime) -> None:
    """The sweep's part for date rules: the Due of the next days."""
    zone = website_zone()
    if zone is None:
        return
    for rule, blocks in _rules_on():
        if isinstance(blocks.when, OnDate):
            with transaction.atomic():
                want = _dates(blocks, rule.counts_from, now, zone, rule.pk)
                _keep(rule, want, one_a_client=False, keep_later=True)


def dates_changed(*clients: Client) -> None:
    """The owner changed the `clients`' own fields (or added them with a date): their date
    rules' Due rows are worked out anew, from the dates they hold now (a corrected birthday
    moves its Due, earlier too), for all of them together: an import of many costs the
    queries of one. Inside the transaction that saved the clients, with them locked."""
    ids = [client.pk for client in clients]
    if not ids:
        return
    zone = website_zone()
    earliest = []
    for rule, blocks in _rules_on():
        if not isinstance(blocks.when, OnDate):
            continue
        Due.objects.filter(rule=rule, client_id__in=ids, occurrence__startswith="d").delete()
        if zone is None:
            continue
        want = _dates(blocks, rule.counts_from, timezone.now(), zone, rule.pk, ids)
        if (at := _keep(rule, want, one_a_client=False)) is not None:
            earliest.append(at)
    if earliest:
        visit_me(SWEEP, min(earliest))


def who_would(rule_blocks, reach_back: bool) -> tuple[int, list[Client]]:
    """The dry run of a rule, as if it were switched on now: how many clients it would make
    due, and five of them, the soonest first. Only those it may email now (for a rule with an
    email) and whose Only if says yes now count. `rule_blocks` is checked first (`rules.check`:
    Refused when it doesn't read)."""
    from .rules import check

    blocks = rule_blocks if isinstance(rule_blocks, Blocks) else check(rule_blocks)
    now = timezone.now()
    reached = reaching(blocks, wanted(blocks, None if reach_back else now, now), now)
    return len(reached), reached[:5]


def reaching(blocks: Blocks, want: Wanted, now: datetime, rule_id: int | None = None):
    """The clients `want` reaches, each once, the soonest first: for a rule with an email only
    those it may email now, and only those whose Only if says yes at their time (asked now, as
    the sweep asks it then). The dry run's count (`who_would`), and the one a rule answers when
    it is switched on (rules.reached, with its `rule_id`: what it sent counts)."""
    from .models import MAY_EMAIL
    from .rules import Email
    from .sending import passes

    emails = any(isinstance(do, Email) for do in blocks.do)
    clients = Client.objects.in_bulk({client_id for client_id, _ in want})
    zone = website_zone()
    reached: dict[int, Client] = {}
    for (client_id, occurrence), due_at in sorted(want.items(), key=lambda item: item[1]):
        client = clients.get(client_id)
        if client is None or client_id in reached:
            continue
        if emails and client.emails not in MAY_EMAIL:
            continue
        if passes(blocks, rule_id, client, occurrence, max(now, due_at), zone)[0]:
            reached[client_id] = client
    return list(reached.values())
