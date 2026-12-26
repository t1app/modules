"""Emails waiting to be tried again, and the count of the day's emails to clients, in the
website's schema."""

from datetime import UTC, date, datetime

from django.db import models


class OutgoingEmail(models.Model):
    """An email the mail server couldn't take yet (service.py). The row goes once the
    email is sent or given up, and after a day at the latest (service.sweep). Only here
    are its address, subject and text kept, never in a job's arguments or a log."""

    to = models.TextField()
    reply_to = models.TextField(blank=True)
    subject = models.TextField()
    text = models.TextField()
    message_id = models.TextField()  # the same on every try
    headers = models.JSONField(default=dict, db_default=models.Value({}, models.JSONField()))
    from_email = models.TextField(blank=True, default="", db_default="")  # "": DEFAULT_FROM_EMAIL
    # To a client (`email_client`): asked again before each later try whether they may still be
    # emailed.
    for_client = models.BooleanField(default=False, db_default=False)
    # The sender that made the first try (`Sender.ref`): every later try goes through it alone.
    # "": a row from before it was kept, tried through whichever sender there is.
    sender_ref = models.CharField(max_length=120, blank=True, default="", db_default="")
    tries = models.PositiveSmallIntegerField(default=1)  # made so far
    due = models.DateTimeField()  # the next try, not before
    claimed_at = models.DateTimeField(null=True, blank=True)  # a try has begun
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"email {self.pk}"


class ClientEmailDay(models.Model):
    """How many emails to the website's clients were tried on `day` (UTC): `email_client`
    sends none past the plan's limit of a day. Only today's row is kept."""

    day = models.DateField(unique=True)
    count = models.IntegerField(default=0)

    def __str__(self):
        return f"{self.day}: {self.count}"

    @staticmethod
    def today() -> date:
        return datetime.now(UTC).date()
