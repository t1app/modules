"""A website's clients and the emails that follow up on them (docs/specs/2026-12-26-clients-and-
follow-ups-design.md, parts 1, 3 and 6). All of it is in the tenant schema, so one website's
clients are its own, and no foreign key leaves this module's tables: a visitor is a plain id
(contracts.visitors).

A `Client` is a person the business knows; each `Happening` is one thing that happened with
them, which the rules count; each `ConsentChange` is the proof of when and how their `emails`
changed. The owner's own fields are `FieldDef`s, and a client's values are kept by key in
`Client.fields`. A `Rule` is made of blocks; `Due` is when a rule will reach a client next, and
`Sent` what it sent, once for each (rule, client, occurrence)."""

import secrets

from django.db import models, transaction
from django.db.models.functions import Now
from django.utils import timezone

# What a client said of emails: none < client < confirmed, and stopped is final.
# Rules may email only `client` and `confirmed`.
EMAILS = (
    ("none", "Nothing known"),
    ("client", "An existing client, who may say no each time"),
    ("confirmed", "Said yes themselves"),
    ("stopped", "Stopped"),
)
EMAILS_ORDER = ("none", "client", "confirmed")
MAY_EMAIL = frozenset({"client", "confirmed"})
MAX_BECAUSE = 200  # Rule.paused_because

CONSENT_HOW = (
    ("checkout", "At checkout"),
    ("sign-up", "At sign-up"),
    ("module", "Told by a module"),
    ("owner", "By the owner"),
    ("import", "Imported"),
    ("unsubscribe", "Pressed the link to stop"),
    ("refused", "The mail server refused the address"),
    ("bounced", "The address takes no mail"),
    ("complained", "Marked an email as spam"),
    ("suppressed", "Stopped before, and added again"),
    ("app", "In the marketing app"),
)
HAPPENING_BY = (("owner", "The owner"), ("module", "A module"), ("key", "An API key"))
FIELD_KINDS = (
    ("text", "Text"),
    ("number", "Number"),
    ("date", "Date"),
    ("bool", "Yes or no"),
    ("choice", "A choice"),
)


class Client(models.Model):
    # In its normal form (addresses.normalise_email, the only rule): one client an address.
    email = models.EmailField(max_length=254, unique=True)
    name = models.CharField(max_length=200, blank=True, default="")
    first_name = models.CharField(max_length=100, blank=True, default="")
    # A lower-case primary language tag ("bg"); "": the website's own.
    language = models.CharField(max_length=10, blank=True, default="")
    visitor_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    emails = models.CharField(max_length=10, choices=EMAILS, default="none")
    tags = models.JSONField(default=list, blank=True)  # the owner's words
    fields = models.JSONField(default=dict, blank=True)  # the owner's fields, by FieldDef.key
    notes = models.TextField(blank=True, default="")  # the owner's, never in an email
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(null=True, blank=True)
    refusals = models.PositiveIntegerField(default=0)  # addresses the mail server refused
    # When the row last changed, set by every save: what a marketing app reads on from
    # (audience.py). A bulk update() doesn't move it, and is used only for the visitor's id.
    changed_at = models.DateTimeField(default=timezone.now, db_default=Now())

    class Meta:
        indexes = [
            models.Index(fields=["last_seen"], name="clients_client_last_seen"),
            models.Index(fields=["changed_at", "id"], name="clients_client_changed"),
        ]

    def __str__(self):
        return f"Client {self.pk}"

    def save(self, *args, **kwargs):
        """Saved with `changed_at` moved on, and the book's change told after the commit
        (contracts.audience.book_changed)."""
        self.changed_at = timezone.now()
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "changed_at"}
        super().save(*args, **kwargs)
        told_once(_tell_changed)


def told_once(tell) -> None:
    """`tell` after the commit, once a transaction however many rows it saves (an import of
    500 tells once); outside one, at once."""
    db = transaction.get_connection()
    if db.in_atomic_block and any(entry[1] is tell for entry in db.run_on_commit):
        return
    transaction.on_commit(tell)


def _tell_changed() -> None:
    from takeone_core.contracts.audience import book_changed

    book_changed.send_robust(sender=Client)


class Happening(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="happenings")
    kind = models.CharField(max_length=80)  # "<module>.<key>", like "shop.order_paid"
    at = models.DateTimeField()
    key = models.CharField(max_length=200)  # a happening recorded twice counts once
    by = models.CharField(max_length=10, choices=HAPPENING_BY)
    values = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["kind", "key"], name="clients_happening_kind_key")
        ]
        indexes = [models.Index(fields=["client", "kind", "at"], name="clients_happening_cka")]

    def __str__(self):
        return f"Happening {self.pk}"


class ConsentChange(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="consent_changes")
    at = models.DateTimeField(default=timezone.now)
    before = models.CharField(max_length=10, choices=EMAILS)
    after = models.CharField(max_length=10, choices=EMAILS)
    how = models.CharField(max_length=12, choices=CONSENT_HOW)

    def __str__(self):
        return f"Consent change {self.pk}"


class FieldDef(models.Model):
    """One of the owner's own fields of a client: `preferred_stylist`, `birthday`."""

    key = models.CharField(max_length=40, unique=True)
    label = models.CharField(max_length=80)
    kind = models.CharField(max_length=10, choices=FIELD_KINDS)
    choices = models.JSONField(default=list, blank=True)  # for `choice`: the words to pick
    position = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"Field {self.key}"


class Rule(models.Model):
    """When, wait, only if, do: its blocks. Switched on, it counts what happens from
    `counts_from` on, so it doesn't reach back unless the owner said so."""

    name = models.CharField(max_length=120)
    on = models.BooleanField(default=False)
    counts_from = models.DateTimeField(null=True, blank=True)
    blocks = models.JSONField(default=dict)
    changed = models.DateTimeField(auto_now=True)
    # Why the sweep paused it (it names what the website no longer has); "" once switched again.
    paused_because = models.CharField(max_length=MAX_BECAUSE, blank=True, default="", db_default="")

    def __str__(self):
        return f"Rule {self.pk}"


class Due(models.Model):
    """When `rule` will reach `client` for `occurrence` (which happening, quiet spell or date)."""

    rule = models.ForeignKey(Rule, on_delete=models.CASCADE, related_name="due")
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="due")
    due_at = models.DateTimeField(db_index=True)
    occurrence = models.CharField(max_length=40)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "client", "occurrence"], name="clients_due_once"
            )
        ]

    def __str__(self):
        return f"Due {self.pk}"


class Sent(models.Model):
    """What a rule sent: written before the email goes, so it never goes twice. It stays when
    the rule is deleted, with the rule's name."""

    rule = models.ForeignKey(
        Rule, on_delete=models.SET_NULL, null=True, blank=True, related_name="sent"
    )
    rule_name = models.CharField(max_length=120)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="sent")
    occurrence = models.CharField(max_length=40)
    at = models.DateTimeField(default=timezone.now)
    language = models.CharField(max_length=10, blank=True, default="")
    subject = models.CharField(max_length=200)
    result = models.CharField(max_length=10, blank=True, default="")  # notify's SendResult

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "client", "occurrence"], name="clients_sent_once"
            )
        ]
        indexes = [
            models.Index(fields=["at"], name="clients_sent_at"),  # the list, newest first
            models.Index(fields=["client", "at"], name="clients_sent_client_at"),
        ]

    def __str__(self):
        return f"Sent {self.pk}"


class Footer(models.Model):
    """The words before the link to stop, in one language; core adds the business's name and
    address. Without one, the English default."""

    language = models.CharField(max_length=10, unique=True)
    text = models.CharField(max_length=500)

    def __str__(self):
        return f"Footer {self.language}"


class Suppression(models.Model):
    """An address that stopped the emails, kept when its client is deleted, so that the person
    stays stopped if they are added again (by the owner or by a happening). Only a digest of the
    address (`suppression.digest`), never the address."""

    digest = models.CharField(max_length=64, unique=True)  # HMAC-SHA256, hex
    since = models.DateField(default=timezone.localdate)

    def __str__(self):
        return f"Suppression {self.pk}"


def _new_secret() -> str:
    return secrets.token_hex(32)


class Erased(models.Model):
    """An address whose client the owner deleted: a marketing app never brings it back
    (audience.py); the owner may still add it by hand. A digest, as a Suppression's."""

    digest = models.CharField(max_length=64, unique=True)  # HMAC-SHA256, hex
    since = models.DateField(default=timezone.localdate)

    def __str__(self):
        return f"Erased {self.pk}"


class SuppressionSecret(models.Model):
    """The website's own key of the suppression digests and of the links to stop (unsubscribe.py,
    with a salt of their own): one row (pk 1), made when first needed. Random, so a digest is no
    use without the website's data, and it goes along with them, so the links keep working on a
    self-host and after a change of SECRET_KEY."""

    secret = models.CharField(max_length=64, default=_new_secret)

    def __str__(self):
        return "Suppression secret"


class Switched(models.Model):
    """When the module was last switched off, and when its coming back on was caught up with
    (schedule.caught_up): one row (pk 1). Off later than caught up: it was switched on again,
    and what fell due while it was off still has to go before the sweep sends anything."""

    off_at = models.DateTimeField(null=True, blank=True)
    caught_up_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return "Switched"
