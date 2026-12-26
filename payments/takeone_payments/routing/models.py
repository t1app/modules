"""Which website a provider account belongs to, in the public schema: a webhook arrives
on the platform host with no website. Plain values, no foreign keys (the sharding rule).
A disconnected account's row stays (inactive), so a late refund still finds its
website."""

from django.db import models


class AccountRoute(models.Model):
    provider = models.CharField(max_length=40)
    account_id = models.CharField(max_length=255)
    schema_name = models.CharField(max_length=63)
    active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "account_id"], name="payments_route_once")
        ]

    def __str__(self) -> str:
        return f"{self.provider} {self.account_id} -> {self.schema_name}"


class ConnectNonce(models.Model):
    """A connect state's one-time nonce (state.py), until the state comes back or is
    too old. Here, not in the cache: the cache is per process, and the return may reach
    another web server than the one that made the state."""

    nonce = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self) -> str:
        return self.nonce
