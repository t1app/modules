"""The website's marketing app, in the website's schema: one connection at most, the happenings
waiting to be told to it, and the farewells to apps disconnected (their webhook to take away)."""

from django.db import models


class Connection(models.Model):
    """The owner's account at `provider`, its OAuth token sealed (takeone_core.secrets): never
    shown, logged, exported or taken along. `place` is where its API is (Mailchimp's data
    center). The book is kept in step with the list `audience_id` once one is chosen; the
    webhook there is `hook_id`. `app_sends`: the app's automations send the follow-ups, and the
    clients' rules that email send nothing."""

    provider = models.CharField(max_length=40)
    sealed_token = models.TextField()  # never shown, logged, exported or taken along
    place = models.CharField(max_length=20)
    account = models.CharField(max_length=200, blank=True, default="")
    audiences = models.JSONField(default=list, blank=True)  # [{id, name, members}], as read
    audiences_at = models.DateTimeField(null=True, blank=True)  # when they were read
    audience_id = models.CharField(max_length=100, blank=True, default="")
    audience_name = models.CharField(max_length=200, blank=True, default="")
    hook_id = models.CharField(max_length=100, blank=True, default="")
    app_sends = models.BooleanField(default=False)
    # The book is pushed up to (cursor_at, cursor_id) (contracts.audience.changed).
    cursor_at = models.DateTimeField(null=True, blank=True)
    cursor_id = models.BigIntegerField(default=0)
    polled_at = models.DateTimeField(null=True, blank=True)  # the app's changes read up to
    # A pass over the app's changes, page by page: the next page, and when the pass began.
    poll_page = models.PositiveIntegerField(default=0)
    poll_started = models.DateTimeField(null=True, blank=True)
    busy_until = models.DateTimeField(null=True, blank=True)  # a sync runs (sync.py)
    # The nets under the cursor (sync.py): the last hour pushed again, hourly; every stopped
    # person pushed again, daily, page by page from `stops_after_id`.
    rechecked_at = models.DateTimeField(null=True, blank=True)
    stops_at = models.DateTimeField(null=True, blank=True)
    stops_after_id = models.BigIntegerField(default=0, db_default=0)
    synced_at = models.DateTimeField(null=True, blank=True)
    counts = models.JSONField(default=dict, blank=True)  # pushed, events, taken, stopped
    failed = models.CharField(max_length=300, blank=True, default="")  # plain words, no data
    failed_at = models.DateTimeField(null=True, blank=True)
    refused_at = models.DateTimeField(null=True, blank=True)  # the app refused the token
    connected_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.provider} connection"


class Pending(models.Model):
    """A happening of the client book to tell the app as its event, once (its kind and key).
    It holds a person's address: gone once told, or after MAX_TRIES (sync.py)."""

    kind = models.CharField(max_length=80)
    key = models.CharField(max_length=200)
    email = models.EmailField(max_length=254)
    at = models.DateTimeField()
    values = models.JSONField(default=dict, blank=True)
    tries = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["kind", "key"], name="marketing_pending_once")
        ]

    def __str__(self) -> str:
        return f"Pending {self.pk}"


class StopRetry(models.Model):
    """A stop the app didn't take, to send again (sync.py): a person's address, gone once it
    went; the daily pass of every stop is the net beyond MAX_TRIES."""

    email = models.EmailField(max_length=254, unique=True)
    tries = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Stop retry {self.pk}"


class Batch(models.Model):
    """A batch the app runs by itself, and the book's people in it: sent again one by one if
    any of it failed (sync.py)."""

    batch_id = models.CharField(max_length=100)
    people = models.JSONField(default=list)  # the book's ids
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Batch {self.pk}"


class Erase(models.Model):
    """A person the owner deleted from the book, to delete in the app too (sync.py): their
    address, gone once done."""

    email = models.EmailField(max_length=254, unique=True)
    # The app to delete them in: the one connected when they were deleted, kept for when it
    # is connected again; "": the next app connected.
    provider = models.CharField(max_length=40, blank=True, default="", db_default="")
    tries = models.PositiveSmallIntegerField(default=0)
    tried_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Erase {self.pk}"


class Farewell(models.Model):
    """An app disconnected, whose webhook is still to be taken away there (sync.py): its token
    sealed, until that is done or tried MAX_TRIES times."""

    provider = models.CharField(max_length=40)
    sealed_token = models.TextField()  # never shown, logged, exported or taken along
    place = models.CharField(max_length=20)
    audience_id = models.CharField(max_length=100, blank=True, default="")
    hook_id = models.CharField(max_length=100, blank=True, default="")
    whole = models.BooleanField(
        default=True, db_default=True
    )  # a disconnect: the access is given back too
    tries = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Farewell {self.pk}"
