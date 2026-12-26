"""Settings, Clients (docs/modules/standard.md §3, panels): a card for each rule, with its
picture (`steps`), how many clients it will reach in the next seven days (for a rule with an
email only those who may be emailed), while the website isn't published that nothing is sent
yet, why the sweep paused it if it did (`Rule.paused_because`), and Pause or Resume; and a
card that says which of the clients' ticked languages the emails aren't written in yet. Both
panels send the owner back to the chat to set rules up or write them (`AskAI`). While a
marketing app is connected (contracts.audience), a card says who sends the follow-ups, the rules
or the app's automations, with the button to choose the other: never both. While the app sends,
the cards of the rules that email say they send nothing.

Their addresses are the module's owner door (`build_router`), at the app's door and the keys'.
Pause and Resume need RULES, which no API key holds: the rules send emails, and only a person
switches them."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpRequest
from django.utils import timezone
from ninja import Router, Schema
from takeone_core.capabilities import Actor, CapabilityDenied, require
from takeone_core.contracts import audience
from takeone_core.contracts.modules import require_enabled, values
from takeone_core.contracts.platform import site_details
from takeone_core.contracts.screens import Action, AskAI, Field, Panel
from takeone_core.tenancy.context import current_tenant

from .capabilities import RULES, VIEW
from .errors import NO_APP, Refused
from .languages import clients_languages, name
from .models import MAY_EMAIL, Due, Rule
from .rules import Email, kept, switch, website_language
from .sentences import sentences

SOON_DAYS = 7
MAX_CARDS = 200
STATUS = (("on", "On"), ("paused", "Paused"))
SET_UP = "Help me set up emails to my clients."
WRITE_LANGUAGES = "Write my client emails in my clients' languages too."
NOT_PUBLISHED = "Not published: nothing is sent yet"
APP_SENDS = "Sends nothing: {app}'s automations send your follow-ups"
SENDERS = (("rules", "Your rules here"), ("app", "Your marketing app's automations"))
TO_APP = (
    "Let {app}'s automations send your follow-ups? Your rules here that email are paused, so "
    "nobody gets a follow-up twice. Set up the automations in {app} first."
)
TO_RULES = (
    "Let your rules here send the follow-ups again? Turn off the automations in {app} first, "
    "so nobody gets a follow-up twice."
)


def panels() -> list[Panel]:
    return [
        Panel(
            "rules",
            "Emails to your clients",
            path="/clients/rules",
            items_key="rules",
            fields=(
                Field("id", "Rule", "text", hidden=True),  # the actions' {id}
                Field("name", "Rule", "text"),
                Field("status", "Status", "status", choices=STATUS),
                Field("steps", "What it does", "steps"),
                Field("soon", f"In the next {SOON_DAYS} days", "text"),
                Field("note", "Note", "text"),  # empty, and so left out, once published
                # Why the sweep paused it; empty, and so left out, for every other rule.
                Field("paused_because", "Paused because", "text"),
            ),
            actions=(
                Action(
                    "pause",
                    "Pause",
                    "/clients/rules/{id}/pause",
                    RULES,
                    shown_when=(("status", ("on",)),),
                ),
                Action(
                    "resume",
                    "Resume",
                    "/clients/rules/{id}/resume",
                    RULES,
                    shown_when=(("status", ("paused",)),),
                ),
            ),
            asks=(AskAI("set-up", "Set up with AI", SET_UP),),
        ),
        Panel(
            "follow-ups",
            "Who sends the follow-ups",
            path="/clients/follow-ups",
            items_key="apps",
            fields=(
                Field("app", "Marketing app", "text"),
                Field("sends", "Follow-ups come from", "status", choices=SENDERS),
                Field("note", "Good to know", "lines"),
            ),
            actions=(
                Action(
                    "to-app",
                    "Let the app send them",
                    "/clients/follow-ups/app",
                    RULES,
                    confirm="Your rules here that email are paused while the app sends, and "
                    "start again from the next happening when you choose them again.",
                    shown_when=(("sends", ("rules",)),),
                ),
                Action(
                    "to-rules",
                    "Let my rules send them",
                    "/clients/follow-ups/rules",
                    RULES,
                    confirm="Turn off the app's automations first, so nobody gets two. Your "
                    "rules don't reach back: quiet ones start again from the next happening.",
                    shown_when=(("sends", ("app",)),),
                ),
            ),
        ),
        Panel(
            "languages",
            "Your clients' languages",
            path="/clients/languages",
            items_key="missing",
            fields=(Field("lines", "Not written yet", "lines"),),
            asks=(AskAI("write-language", "Write it with AI", WRITE_LANGUAGES),),
        ),
    ]


# --- the cards --------------------------------------------------------------------------------


def rule_cards(actor: Actor) -> list[dict]:
    """A card of every rule: two queries, besides the website's language, its fields and
    whether it is published. "In the next 7 days" counts the clients due by then (those whose
    time has come too): for a rule with an email only those who may be emailed. Its Only if is
    asked when it is time, not here (`rules.reached` asks it, once, at a switch)."""
    require(actor, VIEW)
    from .service import owner_fields

    now = timezone.now()
    soon = {
        rule: (everyone, emailed)
        for rule, everyone, emailed in Due.objects.filter(
            due_at__lt=now + timedelta(days=SOON_DAYS)
        )
        .values("rule")
        .annotate(
            everyone=Count("client", distinct=True),
            emailed=Count("client", distinct=True, filter=Q(client__emails__in=MAY_EMAIL)),
        )
        .values_list("rule", "everyone", "emailed")
    }
    language, fields = website_language(), owner_fields()
    tenant = current_tenant()
    note = "" if tenant is None or site_details(tenant).published else NOT_PUBLISHED
    app = audience.follow_ups_app() if audience.app_sends() else ""
    cards = []
    for rule in Rule.objects.order_by("name", "pk")[:MAX_CARDS]:
        blocks = kept(rule)
        emails = blocks is None or any(isinstance(do, Email) for do in blocks.do)
        everyone, emailed = soon.get(rule.pk, (0, 0))
        cards.append(
            {
                "id": str(rule.pk),
                "name": rule.name,
                "status": "on" if rule.on else "paused",
                "steps": sentences(rule, language=language, fields=fields),
                "soon": str(0 if emails and app else emailed if emails else everyone),
                "note": APP_SENDS.format(app=app) if emails and app else note,
                "paused_because": "" if rule.on else rule.paused_because,
            }
        )
    return cards


def missing_languages(actor: Actor) -> list[str]:
    """A line for each ticked language that an email of the rules has no version in, while the
    emails are written in the clients' languages: "3 clients speak Bulgarian; the
    rules have no Bulgarian yet"."""
    require(actor, VIEW)
    chosen = values("clients")
    if not chosen.get("translate"):
        return []
    emails = [
        do
        for rule in Rule.objects.all()[:MAX_CARDS]
        if (blocks := kept(rule)) is not None
        for do in blocks.do
        if isinstance(do, Email)
    ]
    if not emails:
        return []
    website = website_language()
    speakers = {tag: n for tag, _, n in clients_languages()}
    lines = []
    for tag in chosen.get("languages") or []:
        having = sum(tag in email.subject for email in emails)
        n = speakers.get(tag, 0)
        if tag == website or having == len(emails) or n == 0:
            continue
        who = "1 client speaks" if n == 1 else f"{n} clients speak"
        what = "the rules have" if having == 0 else "some emails have"
        lines.append(f"{who} {name(tag)}; {what} no {name(tag)} yet")
    return lines


def follow_ups(actor: Actor) -> list[dict]:
    """The card of who sends the follow-ups, while a marketing app is connected; else none."""
    require(actor, VIEW)
    app = audience.follow_ups_app()
    if not app:
        return []
    sends = "app" if audience.app_sends() else "rules"
    note = TO_RULES if sends == "app" else TO_APP
    return [{"app": app, "sends": sends, "note": note.format(app=app)}]


def choose_follow_ups(actor: Actor, app_sends: bool) -> str:
    """Have the connected app's automations send the follow-ups, or the rules: a person's, with
    RULES (the rules send emails). Refused while no app is connected."""
    require(actor, RULES)
    if actor.user_id is None:
        raise CapabilityDenied(RULES)
    require_enabled("clients")
    with transaction.atomic():
        try:
            audience.choose_follow_ups(app_sends)
        except audience.NoApp:
            raise Refused("not_found", NO_APP) from None
        start_again()
    return "app" if app_sends else "rules"


def start_again() -> None:
    """Who sends changed: the rules that email drop what they had due and count from now, so
    nothing waiting is sent by both sides and nothing reaches back (as a switch does)."""
    now = timezone.now()
    emailing = [
        rule.pk
        for rule in Rule.objects.all()
        if (blocks := kept(rule)) is None or any(isinstance(do, Email) for do in blocks.do)
    ]
    Due.objects.filter(rule_id__in=emailing).delete()
    Rule.objects.filter(pk__in=emailing, on=True).update(counts_from=now, changed=now)


# --- the owner door ---------------------------------------------------------------------------


class StepOut(Schema):
    block: str  # when, wait, only_if or do
    text: str


class RuleCardOut(Schema):
    id: str
    name: str
    status: str  # on or paused
    steps: list[StepOut]
    soon: str  # how many it reaches in the next seven days
    note: str  # NOT_PUBLISHED while the website isn't published, else ""
    paused_because: str  # why the sweep paused it, else ""


class RulesOut(Schema):
    rules: list[RuleCardOut]


class SwitchedOut(Schema):
    status: str


class FollowUpOut(Schema):
    app: str
    sends: str  # rules or app
    note: str


class FollowUpsOut(Schema):
    apps: list[FollowUpOut]  # one card while a marketing app is connected, else none


class SendsOut(Schema):
    sends: str


class LinesOut(Schema):
    lines: str


class LanguagesOut(Schema):
    missing: list[LinesOut]  # one card, or none when nothing is missing


def build_router(prefix: str, *, actor_of: Callable[[HttpRequest], Actor]) -> Router:
    router = Router(tags=["clients"])

    @router.get(f"{prefix}/rules", response=RulesOut)
    def rules(request, name: str):
        return {"rules": rule_cards(actor_of(request))}

    @router.post(f"{prefix}/rules/{{rule}}/pause", response=SwitchedOut)
    def pause(request, name: str, rule: int):
        switch(actor_of(request), rule, on=False)
        return {"status": "paused"}

    @router.post(f"{prefix}/rules/{{rule}}/resume", response=SwitchedOut)
    def resume(request, name: str, rule: int):
        switch(actor_of(request), rule, on=True)
        return {"status": "on"}

    @router.get(f"{prefix}/follow-ups", response=FollowUpsOut)
    def follow_ups_card(request, name: str):
        return {"apps": follow_ups(actor_of(request))}

    @router.post(f"{prefix}/follow-ups/{{side}}", response=SendsOut)
    def choose(request, name: str, side: str):
        if side not in ("app", "rules"):
            raise Refused("not_found", NO_APP)
        return {"sends": choose_follow_ups(actor_of(request), app_sends=side == "app")}

    @router.get(f"{prefix}/languages", response=LanguagesOut)
    def languages(request, name: str):
        lines = missing_languages(actor_of(request))
        return {"missing": [{"lines": "\n".join(lines)}] if lines else []}

    return router
