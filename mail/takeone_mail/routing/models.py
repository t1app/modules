"""Which website a provider's message was sent from, in the public schema: its webhook arrives
on the platform's host with no website. Plain values, no foreign keys (the sharding rule), no
address: the message's id names nobody. Kept 30 days (senders.forget_old_routes), and gone with
its website."""

from django.db import models


class MessageRoute(models.Model):
    provider = models.CharField(max_length=40)
    message_id = models.CharField(max_length=255)
    schema_name = models.CharField(max_length=63)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)  # KEEP: senders.py

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "message_id"], name="mail_route_once")
        ]

    def __str__(self) -> str:
        return f"{self.provider} {self.message_id} -> {self.schema_name}"


class SeenEvent(models.Model):
    """A webhook call already taken in, by the provider's id of it, for SEEN_FOR (views.py): a
    call sent again, by the provider or by whoever caught it, is taken in once."""

    provider = models.CharField(max_length=40)
    event_id = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "event_id"], name="mail_event_once")
        ]

    def __str__(self) -> str:
        return f"{self.provider} {self.event_id}"
