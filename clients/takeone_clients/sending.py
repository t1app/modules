"""The sweep that does what the rules say when they are due (docs/specs/2026-12-26-clients-and-
follow-ups-design.md, parts 3, 4 and 6): `Sweep("send", "hourly", run_sweep)`, visited sooner
when a Due asks (schedule.py).

First, when the module was switched on again and that isn't caught up with yet
(`schedule.caught_up`), what fell due while it was off goes: nothing of then is sent, whether
the sweep or the switch's receiver comes first.

For each Due whose time has come, under its lock (a second run passes it over):

1. **The website isn't ready** (not published, or without an address, a time zone or a host for
   the link to stop): nothing is sent, and the Due waits a day.
2. **Outside 9:00 to 19:00** in the website's time zone: it waits for the morning.
3. **The rule no longer reads** (its blocks name a field, a kind or a language the website no
   longer has: `rules.check` refuses them): the Due goes, the rule is paused with the reason
   (`Rule.paused_because`), which its card in Settings shows, and the log has the rule's id.
4. **The client may not be emailed** (an email rule, and `emails` not client or confirmed), or
   **a marketing app's automations send the follow-ups** (contracts.audience.app_sends: never
   both sides; asked once a run), or the Due no longer fits (a newer happening of a quiet
   rule's kinds), or an Only if says no: the Due goes, and nothing is sent.
5. **One email from the rules a client a day** (the website's day): a second waits for the next
   morning. **At most `MAX_TELLS` words to the owner a website a day**, counted
   from the day's Sent rows of the rules that tell the owner: a Due beyond them waits for the
   next morning, as when the website's emails of the day are used up.
6. Else the `Sent` row is written (unique for the rule, the client and the occurrence) and the
   Due deleted in one transaction; the email goes after the commit (`notify.email_client`),
   unless the client stopped meanwhile, and its answer is kept on the Sent row. "refused"
   counts against the address, and the second refusal stops it; "limit" (the website's emails
   of the day are used up) and "account" (the sending account refused it: nothing of the
   address) take the Sent row back and put the Due at the next morning, striking nobody.
   "later" and "unknown" count as sent: core tries again what certainly wasn't. The rule's tags
   change once the email went (at once for a rule without one).

A client locked by another transaction (an unsubscribe, a happening) is left for the next run:
the sweep never waits for a client while it holds a Due, as those wait for the Due in turn.

Nothing here logs an address."""

from __future__ import annotations

import functools
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models import Min
from django.utils import timezone
from takeone_core.contracts import audience, notify
from takeone_core.contracts.happenings import Kind
from takeone_core.contracts.modules import is_enabled, visit_me
from takeone_core.contracts.platform import site_address, site_details
from takeone_core.tenancy.context import current_tenant

from . import unsubscribe
from .consent import set_emails
from .errors import Refused
from .models import MAX_BECAUSE, MAY_EMAIL, Client, Due, FieldDef, Footer, Happening, Rule, Sent
from .rules import (
    AddTag,
    Blocks,
    Email,
    FieldIs,
    Happened,
    NoNewer,
    NotWithin,
    OnDate,
    Quiet,
    RemoveTag,
    TagIs,
    TellOwner,
    ValueIs,
    check,
    known_kinds,
    website_language,
)
from .schedule import SWEEP, caught_up, dates, quiet_occurrence, stored_date, zone_of

logger = logging.getLogger("takeone.clients")

OPEN, CLOSE = 9, 19  # the sending hours, the website's
BATCH = 500  # Due rows a run; the rest at the next visit
REFUSALS = 2  # refused addresses that stop a client
MAX_SUBJECT = 200  # Sent.subject
MAX_TELLS = 20  # tell_owner a website a day
NO_LONGER_READS = "It names what the website no longer has."  # a paused rule's reason
DEFAULT_FOOTER = "You get this email as a client of {name}. To stop these emails:"
# A placeholder, with the one space before it, which goes too when it has no value.
_FILLED = re.compile(r"( ?)\{([^{}]*)\}")


@dataclass
class Website:
    """What a run needs of the website, read once."""

    tenant: object
    name: str  # what the footer calls the business
    host: str
    zone: ZoneInfo | None
    ready: bool  # published, with an address and a time zone, and a host for the link
    language: str
    rules: dict[int, Blocks | None] = field(default_factory=dict)  # checked anew, per run
    why: dict[int, str] = field(default_factory=dict)  # of a rule `check` refuses
    limited: bool = False  # the website's emails of the day are used up
    tells: int | None = None  # the words to the owner today, counted once a run (`_told_today`)
    app_sends: bool = False  # a marketing app sends the follow-ups: no rule emails


def _website() -> Website:
    tenant = current_tenant()
    details = site_details(tenant)
    host = site_address(tenant)
    zone = zone_of(details.time_zone)
    ready = details.published and bool(details.address) and zone is not None and bool(host)
    site = Website(tenant, details.name or host, host, zone, ready, website_language())
    site.app_sends = audience.app_sends()
    return site


def opening(now: datetime, zone: ZoneInfo, *, next_day: bool = False) -> datetime:
    """The next 9:00 in `zone`: today's while it is before it, else tomorrow's; with
    `next_day` always tomorrow's."""
    local = now.astimezone(zone)
    day = local.date()
    if next_day or local.hour >= OPEN:
        day += timedelta(days=1)
    return datetime.combine(day, time(OPEN), tzinfo=zone)


# --- the sweep --------------------------------------------------------------------------------


def run_sweep(now: datetime | None = None) -> datetime | None:
    """Do what is due on the current website; when the next Due is. Nothing while the module is
    off."""
    now = now or timezone.now()
    if not is_enabled("clients"):
        return None
    caught_up(now)
    dates(now)
    site = _website()
    due = Due.objects.filter(due_at__lte=now, rule__on=True).order_by("due_at", "pk")
    for due_id in list(due.values_list("pk", flat=True)[:BATCH]):
        try:
            _run(due_id, now, site)
        except Exception as error:  # one Due's trouble stops no other
            logger.error("clients.send_failed due=%s error=%s", due_id, type(error).__name__)
    return Due.objects.filter(rule__on=True).aggregate(next=Min("due_at"))["next"]


def _checked(site: Website, rule: Rule) -> Blocks | None:
    """The rule's blocks as `check` reads them today, or None when it refuses them (and why, in
    `site.why`)."""
    if rule.pk not in site.rules:
        try:
            site.rules[rule.pk] = check(rule.blocks)
        except Refused as refused:
            site.rules[rule.pk] = None
            site.why[rule.pk] = because(refused)
        except Exception:  # blocks that are no dict any more
            site.rules[rule.pk] = None
            site.why[rule.pk] = NO_LONGER_READS
    return site.rules[rule.pk]


def because(refused: Refused) -> str:
    """Why a rule no longer reads, for its card: what `check` says of each wrong place, once
    each, at most MAX_BECAUSE characters."""
    words = " ".join(dict.fromkeys(refused.fields.values())) or refused.message
    return words if len(words) <= MAX_BECAUSE else words[: MAX_BECAUSE - 1] + "…"


def _stale(due: Due, why: str) -> None:
    """The rule names what the website no longer has: it is paused, with `why`, and this Due
    goes."""
    due.delete()
    # Not waiting for the rule while holding the Due: a switch holds the rule, then its Due rows.
    # A rule locked now is paused by its next Due.
    rule = Rule.objects.select_for_update(skip_locked=True).filter(pk=due.rule_id).first()
    if rule is not None:
        rule.on = False
        rule.paused_because = why
        rule.save(update_fields=["on", "paused_because", "changed"])
    logger.warning("clients.rule_stale rule=%s", due.rule_id)


def _run(due_id: int, now: datetime, site: Website) -> None:
    with transaction.atomic():
        due = (
            Due.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("rule")
            .filter(pk=due_id, due_at__lte=now, rule__on=True)
            .first()
        )
        if due is None:  # another run has it, or did it
            return
        if not site.ready:
            due.due_at = now + timedelta(days=1)
            due.save(update_fields=["due_at"])
            return
        if not OPEN <= now.astimezone(site.zone).hour < CLOSE:
            due.due_at = opening(now, site.zone)
            due.save(update_fields=["due_at"])
            return
        blocks = _checked(site, due.rule)
        if blocks is None:
            _stale(due, site.why.get(due.rule_id, NO_LONGER_READS))
            return
        email = next((do for do in blocks.do if isinstance(do, Email)), None)
        if email is not None and site.limited:
            due.due_at = opening(now, site.zone, next_day=True)
            due.save(update_fields=["due_at"])
            return
        # Never wait for a client while holding the Due: an unsubscribe or a happening holds the
        # client and then waits for its Due rows. A client locked elsewhere waits for the next run.
        client = Client.objects.select_for_update(skip_locked=True).filter(pk=due.client_id).first()
        if client is None:
            return
        if email is not None and (client.emails not in MAY_EMAIL or site.app_sends):
            due.delete()
            return
        fits, happening = passes(blocks, due.rule_id, client, due.occurrence, now, site.zone)
        if not fits:
            due.delete()
            return
        if email is not None and _emailed_today(client, now, site.zone):
            due.due_at = opening(now, site.zone, next_day=True)
            due.save(update_fields=["due_at"])
            return
        tells = any(isinstance(do, TellOwner) for do in blocks.do)
        if tells and _told_today(site, now) >= MAX_TELLS:
            due.due_at = opening(now, site.zone, next_day=True)
            due.save(update_fields=["due_at"])
            return
        _do(due, blocks, email, client, happening, now, site)
        if tells:
            site.tells = (site.tells or 0) + 1


def _told_today(site: Website, now: datetime) -> int:
    """How many Sent rows of today (the website's day) are of rules that tell the owner; read
    once a run, then counted on."""
    if site.tells is None:
        telling = [
            rule.pk
            for rule in Rule.objects.only("pk", "blocks")
            if isinstance(rule.blocks, dict)
            and any(
                isinstance(do, dict) and do.get("type") == "tell_owner"
                for do in rule.blocks.get("do") or []
            )
        ]
        start = datetime.combine(now.astimezone(site.zone).date(), time(0), tzinfo=site.zone)
        site.tells = Sent.objects.filter(rule_id__in=telling, at__gte=start).count()
    return site.tells


def _emailed_today(client: Client, now: datetime, zone: ZoneInfo) -> bool:
    start = datetime.combine(now.astimezone(zone).date(), time(0), tzinfo=zone)
    return Sent.objects.filter(client=client, at__gte=start).exclude(subject="").exists()


def _do(due, blocks, email, client, happening, now, site) -> None:
    """Write what was sent and do it: the email and the word to the owner after the commit."""
    rule = due.rule
    values = placeholder_values(blocks, client, happening, now, site.host)
    language, subject, text = "", "", ""
    if email is not None:
        language = client.language if client.language in email.subject else site.language
        # On one line, whatever a value holds: a subject is a header.
        subject = " ".join(fill(email.subject[language], values).split())[:MAX_SUBJECT]
        subject = subject or rule.name or "-"
        text = fill(email.text[language], values)
    try:
        with transaction.atomic():
            sent = Sent.objects.create(
                rule=rule,
                rule_name=rule.name,
                client=client,
                occurrence=due.occurrence,
                at=now,
                language=language,
                subject=subject,
            )
    except IntegrityError:  # sent once already for this occurrence: never twice
        due.delete()
        return
    due.delete()
    tells = [fill(do.text, values) for do in blocks.do if isinstance(do, TellOwner)]
    tags = tuple(do for do in blocks.do if isinstance(do, AddTag | RemoveTag))
    if email is None:
        _tags(client, tags)
        transaction.on_commit(functools.partial(_tell, rule.name, tells))
        return
    delivery = Delivery(
        sent_id=sent.pk,
        rule_id=rule.pk,
        rule_name=rule.name,
        client_id=client.pk,
        occurrence=due.occurrence,
        to=client.email,  # its domain in ASCII already (addresses.normal_form)
        subject=subject,
        text=text,
        url=unsubscribe.url(site.tenant, client),
        footer=footer(language, site.name),
        tells=tells,
        tags=tags,
        now=now,
    )
    transaction.on_commit(functools.partial(_deliver, delivery, site))


def _tags(client: Client, changes) -> None:
    """The rule's AddTag and RemoveTag on `client` (locked); at most service.MAX_TAGS."""
    from .service import MAX_TAGS

    tags = list(client.tags) if isinstance(client.tags, list) else []
    for do in changes:
        if isinstance(do, AddTag) and do.add not in tags and len(tags) < MAX_TAGS:
            tags.append(do.add)
        elif isinstance(do, RemoveTag) and do.remove in tags:
            tags.remove(do.remove)
    if tags != client.tags:
        client.tags = tags
        client.save(update_fields=["tags"])


@dataclass(frozen=True)
class Delivery:
    sent_id: int
    rule_id: int
    rule_name: str
    client_id: int
    occurrence: str
    to: str
    subject: str
    text: str
    url: str
    footer: str
    tells: list[str]
    tags: tuple  # the rule's AddTag and RemoveTag, done once the email went
    now: datetime  # the run's


def _deliver(delivery: Delivery, site: Website) -> None:
    """After the commit: send, and keep what the mail server answered; then the rule's tags.

    The client is asked again first: one who stopped since the run (the link pressed in
    between) gets nothing, and the Sent row goes, as nothing was sent. Stopped is final, so it
    is never sent later either."""
    if not Client.objects.filter(pk=delivery.client_id, emails__in=MAY_EMAIL).exists():
        Sent.objects.filter(pk=delivery.sent_id).delete()
        return
    try:
        result = notify.email_client(
            delivery.to,
            delivery.subject,
            delivery.text,
            unsubscribe_url=delivery.url,
            footer=delivery.footer,
        )
    except Exception:  # it never raises; if it did, it may have sent
        result = "unknown"
    try:
        with transaction.atomic():
            # The client first, then its rows, as everyone else takes them (deleting a client
            # holds it and then deletes its Sent rows).
            client = Client.objects.select_for_update().filter(pk=delivery.client_id).first()
            if client is None:  # deleted meanwhile: its rows went with it
                return
            if result in ("limit", "account"):  # nothing sent, and nothing of the address
                site.limited = True  # the rest of this run would meet the same
                if result == "account":
                    logger.warning("clients.account_refused sent=%s", delivery.sent_id)
                _put_back(delivery, site.zone)
                return
            Sent.objects.filter(pk=delivery.sent_id).update(result=result)
            _tags(client, delivery.tags)
            if result == "refused":
                _refused(client)
    except Exception as error:
        logger.error("clients.sent_failed sent=%s error=%s", delivery.sent_id, type(error).__name__)
        return
    _tell(delivery.rule_name, delivery.tells)


def _put_back(delivery: Delivery, zone: ZoneInfo) -> None:
    """Nothing was sent: the Sent row goes, and the Due waits for the next morning."""
    Sent.objects.filter(pk=delivery.sent_id).delete()
    if not Rule.objects.filter(pk=delivery.rule_id).exists():
        return
    due_at = opening(delivery.now, zone, next_day=True)
    Due.objects.get_or_create(
        rule_id=delivery.rule_id,
        client_id=delivery.client_id,
        occurrence=delivery.occurrence,
        defaults={"due_at": due_at},
    )
    visit_me(SWEEP, due_at)


def _refused(client: Client) -> None:
    client.refusals += 1
    client.save(update_fields=["refusals"])
    if client.refusals >= REFUSALS and client.emails != "stopped":
        set_emails(client, "stopped", "refused")


def _tell(rule_name: str, tells: list[str]) -> None:
    for text in tells:
        notify.email_owner(rule_name, text)


# --- whether a Due still fits -----------------------------------------------------------------


def passes(
    blocks: Blocks, rule_id: int | None, client: Client, occurrence: str, now: datetime, zone
) -> tuple[bool, Happening | None]:
    """Whether the rule still reaches `client` for `occurrence` now: it still fits (a quiet
    rule's last happening is still the one it waited from), and every Only if says yes; with
    the happening it started from, if any."""
    when, happening, since = blocks.when, None, None
    if isinstance(when, Happened):
        happening = _happening(client, occurrence)
        if happening is None or happening.kind not in when.kinds:
            return False, None
        since = happening.at
    elif isinstance(when, Quiet):
        happening = last_of(client, when.kinds)
        if happening is None or quiet_occurrence(happening.at) != occurrence:
            return False, None  # they came again: the count started anew
        if happening.at + timedelta(days=when.days) > now:
            return False, None
        since = happening.at
    elif isinstance(when, OnDate):
        day = stored_date((client.fields or {}).get(when.field))
        if day is None or not occurrence.startswith("d"):
            return False, None
        if not when.yearly and occurrence != f"d{day:%Y%m%d}":
            return False, None  # the date changed
        since = datetime.combine(_in_year(day, _year(occurrence, day)), time(0), tzinfo=zone)
    return all(_holds(only, rule_id, client, happening, since, now) for only in blocks.only_if), (
        happening
    )


def _in_year(day: date, year: int) -> date:
    try:
        return day.replace(year=year)
    except ValueError:  # 29 February in a year without one
        return date(year, 2, 28)


def _year(occurrence: str, day: date) -> int:
    digits = occurrence[1:5]
    return int(digits) if digits.isdigit() else day.year


def _happening(client: Client, occurrence: str) -> Happening | None:
    pk = occurrence[1:]
    if not occurrence.startswith("h") or not pk.isdigit():
        return None
    return Happening.objects.filter(pk=int(pk), client=client).first()


def last_of(client: Client, kinds: list[str]) -> Happening | None:
    return Happening.objects.filter(client=client, kind__in=kinds).order_by("-at", "-pk").first()


def _holds(only, rule_id, client, happening, since, now) -> bool:
    if isinstance(only, TagIs):
        return (only.tag in (client.tags or [])) == only.has
    if isinstance(only, FieldIs):
        return compare((client.fields or {}).get(only.field), only.op, only.value)
    if isinstance(only, ValueIs):
        values = happening.values if happening is not None else {}
        return compare((values or {}).get(only.key), only.op, only.value)
    if isinstance(only, NoNewer):
        newer = Happening.objects.filter(client=client, kind__in=only.kinds)
        if since is not None:
            newer = newer.filter(at__gt=since)
        if happening is not None:
            newer = newer.exclude(pk=happening.pk)
        return not newer.exists()
    if isinstance(only, NotWithin):
        if rule_id is None:
            return True
        within = now - timedelta(days=only.days)
        return not Sent.objects.filter(rule_id=rule_id, client=client, at__gte=within).exists()
    return False


def _number(value) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def compare(value, op: str, target) -> bool:
    """A field's or a value's `value` against an Only if: `set`, `unset`, `is`, `is_not`,
    `below`, `above` (numbers with numbers, dates as their ISO text)."""
    present = value is not None and value != ""
    if op == "set":
        return present
    if op == "unset":
        return not present
    if op == "is":
        return present and value == target and type(value) is type(target)
    if op == "is_not":
        return not (present and value == target and type(value) is type(target))
    if _number(value) and _number(target):
        return value < target if op == "below" else value > target
    if isinstance(value, str) and isinstance(target, str) and stored_date(value) is not None:
        return value < target if op == "below" else value > target
    return False


# --- the texts --------------------------------------------------------------------------------


def _shown(value) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None:
        return ""
    return str(value)


def placeholder_values(
    blocks: Blocks, client: Client, happening: Happening | None, now: datetime, host: str
) -> dict[str, str]:
    """What each placeholder stands for, for this client: the owner's fields and the happening's
    values by their labels in lower case, then the usual ones."""
    values: dict[str, str] = {}
    for definition in FieldDef.objects.all():
        values[definition.label.lower()] = _shown((client.fields or {}).get(definition.key))
    when_kinds = getattr(blocks.when, "kinds", [])
    known = known_kinds()
    kinds: list[Kind] = [known[kind] for kind in when_kinds if kind in known]
    carried = happening.values if happening is not None else {}
    for kind in kinds:
        for value in kind.values:
            values.setdefault(value.label.lower(), _shown((carried or {}).get(value.key)))
    last = last_of(client, when_kinds) if when_kinds else None
    since = last.at if last is not None else client.last_seen
    values.update(
        {
            "first name": client.first_name,
            "name": client.name,
            "days since": str((now - since).days) if since is not None else "",
            "website": f"https://{host}" if host else "",
        }
    )
    return values


def fill(text: str, values: dict[str, str]) -> str:
    """`text` with each placeholder replaced; one without a value goes with the space before
    it ("Hi {first name}," is "Hi," without a first name)."""

    def one(found: re.Match) -> str:
        value = values.get(found.group(2), "")
        return found.group(1) + value if value else ""

    return _FILLED.sub(one, text)


def footer(language: str, name: str) -> str:
    """The words before the link to stop, in `language`: the module's own (`Footer`), else
    the English default."""
    words = Footer.objects.filter(language=language).values_list("text", flat=True).first()
    return (words or DEFAULT_FOOTER).replace("{name}", name)
