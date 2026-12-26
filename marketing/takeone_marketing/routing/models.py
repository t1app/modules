"""In the public schema: which website an app's webhook is for (it arrives on the platform's host
with no website), and the connect states' one-time nonces. Plain values, no foreign keys (the
sharding rule)."""

from django.db import models


class HookRoute(models.Model):
    """A webhook's address names its secret (views.py); only its SHA-256 is kept here, so this
    table opens no website's webhook."""

    provider = models.CharField(max_length=40)
    digest = models.CharField(max_length=64, unique=True)  # SHA-256 of the secret, hex
    schema_name = models.CharField(max_length=63, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.provider} hook -> {self.schema_name}"


class ConnectNonce(models.Model):
    """A connect state's one-time nonce (state.py), until the state comes back or is too old.
    Here, not in the cache: the return may reach another web server than the one that made
    the state."""

    nonce = models.CharField(max_length=64, unique=True)
    # The trip's own secret (a PKCE verifier), given back to the app on the return alone.
    verifier = models.CharField(max_length=128, blank=True, default="", db_default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self) -> str:
        return self.nonce
