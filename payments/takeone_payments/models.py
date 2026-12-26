"""The payments records, in each website's own schema (the public routing table is
routing/models.py). No foreign keys to public tables (the sharding rule): plain values."""

from django.db import models
from django.db.models import Q
from django.utils import timezone


class ProviderAccount(models.Model):
    """The website's account at a provider (Stripe's `acct_…`). Kept when disconnected;
    at most one that isn't, per provider."""

    class State(models.TextChoices):
        NEEDS_DETAILS = "needs_details"
        READY = "ready"
        RESTRICTED = "restricted"
        DISCONNECTED = "disconnected"

    provider = models.CharField(max_length=40)
    account_id = models.CharField(max_length=255)
    display_name = models.CharField(max_length=200, blank=True)
    # The provider's dashboard, for the owner.
    dashboard_url = models.CharField(max_length=500, blank=True, default="", db_default="")
    state = models.CharField(max_length=20, choices=State.choices)
    connected_at = models.DateTimeField(default=timezone.now)
    disconnected_at = models.DateTimeField(null=True, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "account_id"], name="payments_account_once"
            ),
            models.UniqueConstraint(
                fields=["provider"],
                condition=~Q(state="disconnected"),
                name="payments_one_live_account_per_provider",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.provider} {self.account_id}"


class Payment(models.Model):
    """One payment a module asked for (`module`, `ref`), as the provider reports it. `label`:
    what it is for in the owner's words; empty when the module gave none."""

    class State(models.TextChoices):
        OPEN = "open"
        PAID = "paid"
        FAILED = "failed"
        EXPIRED = "expired"
        REFUNDED = "refunded"
        PARTIALLY_REFUNDED = "partially_refunded"

    id = models.CharField(max_length=40, primary_key=True)  # "pay_" + a random token
    provider = models.CharField(max_length=40)
    module = models.CharField(max_length=40)
    ref = models.CharField(max_length=100)
    label = models.CharField(max_length=100, blank=True, default="", db_default="")
    amount_minor = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    state = models.CharField(max_length=20, choices=State.choices, default=State.OPEN)
    refunded_minor = models.BigIntegerField(default=0)
    disputed = models.BooleanField(default=False)
    provider_ref = models.CharField(max_length=255, blank=True, db_index=True)
    provider_payment_ref = models.CharField(max_length=255, blank=True, db_index=True)
    provider_url = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.id


class PaymentEvent(models.Model):
    """A provider event already handled: one seen again does nothing."""

    provider = models.CharField(max_length=40)
    event_id = models.CharField(max_length=255)
    kind = models.CharField(max_length=40)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "event_id"], name="payments_event_once")
        ]

    def __str__(self) -> str:
        return f"{self.provider} {self.event_id}"
