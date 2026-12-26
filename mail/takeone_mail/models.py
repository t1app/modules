"""The website's own account at a mail service, in the website's schema: one at most."""

from django.db import models


class MailAccount(models.Model):
    """The owner's account at `provider`, its key sealed (takeone_core.secrets) and shown only by
    `key_hint`. The website's mail leaves through it, from `from_email`, while its domain is
    verified and it hasn't refused a send since (`refused_at`)."""

    class State(models.TextChoices):
        PENDING = "pending", "Waiting for the DNS records"
        VERIFIED = "verified", "Verified"
        FAILED = "failed", "The records weren't found"

    provider = models.CharField(max_length=40)
    sealed_key = models.TextField()  # never shown, logged, exported or taken along
    key_hint = models.CharField(max_length=8)  # "…ABCD"
    from_email = models.EmailField(max_length=254)
    domain = models.CharField(max_length=253)
    domain_state = models.CharField(max_length=10, choices=State.choices, default=State.PENDING)
    records = models.JSONField(default=list, blank=True)  # [{kind, name, value, found, priority}]
    connected_at = models.DateTimeField(auto_now_add=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    refused_at = models.DateTimeField(null=True, blank=True)  # the account refused a send

    def __str__(self) -> str:
        return f"{self.provider} account for {self.domain}"
