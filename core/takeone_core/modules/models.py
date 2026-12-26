from django.db import connection, models

from . import states


class ModuleStates(models.QuerySet):
    """Its bulk writes send no signal, so they say themselves what the signals say of the
    others (ModulesConfig.ready): what was read is out of date (states.changed)."""

    def update(self, **values):
        written = super().update(**values)
        states.changed()
        return written

    def bulk_create(self, objs, *args, **kwargs):
        made = super().bulk_create(objs, *args, **kwargs)
        states.changed()
        return made


class ModuleState(models.Model):
    """One module on this website: its switch, its settings (the defaults are stored
    when it is turned on; `contracts.modules.values` merges any declared since) and its
    address-prefix conflicts (`{key: {path, title[, module]}}`, prefixes.py). Kept while
    the module is off; `service.delete_module_data` deletes it."""

    module = models.CharField(max_length=40, unique=True)
    enabled = models.BooleanField(default=False)
    values = models.JSONField(default=dict)
    conflicts = models.JSONField(default=dict)
    enabled_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ModuleStates.as_manager()

    def __str__(self):
        return f"{self.module} ({'on' if self.enabled else 'off'})"


class ApiKey(models.Model):
    """An API key for this website (D16, keys.py): the owner's programs call the key
    API with `Authorization: Bearer tk_<prefix>_<secret>`. Only the token's SHA-256 is
    stored; `prefix` finds the row and tells keys apart. `access` is what it was
    made for, "read" or "read_write"; what that gives is worked out at each request
    (capabilities.key_holding). A revoked key is kept, refused at once."""

    name = models.CharField(max_length=60)
    prefix = models.CharField(max_length=8, unique=True)
    token_hash = models.CharField(max_length=64)
    # "" in a row of the release before the column (capabilities.access_of).
    access = models.CharField(max_length=10, default="", db_default="")
    # Only that release reads it: what a key held when it was made. It goes in a later one.
    capabilities = models.JSONField(default=list)
    created_by_user_id = models.BigIntegerField()  # no FK: sharding rule
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.name} (tk_{self.prefix}_…)"


class ModuleExport(models.Model):
    """A module's data too big to send in the request (exports.py): the whole of it as one
    zip, or one table's CSV (`table`). Written by a job to private storage, downloadable by
    the website's members who may have that data until it expires. `starter` is who asked
    (capabilities.starter_of: plain ids), worked out again when the job runs."""

    class Status(models.TextChoices):
        PREPARING = "preparing"
        READY = "ready"
        FAILED = "failed"
        EXPIRED = "expired"

    module = models.CharField(max_length=40)
    table = models.CharField(max_length=40, blank=True)  # empty: every table, zipped
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PREPARING)
    starter = models.JSONField()
    rows = models.BigIntegerField(default=0)  # data rows written (headers not counted)
    size = models.BigIntegerField(default=0)  # bytes of the complete file
    # The PrivateFile, by its plain id: it is deleted when it expires, this row stays.
    file_id = models.BigIntegerField(null=True, blank=True)
    failure = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.module} export {self.pk} ({self.status})"


class KeptAnswer(models.Model):
    """The answer to a change that was asked for with an Idempotency-Key, for a repeat of the
    request (takeone_core.content.once). Made in the transaction of the change, so a row that
    others see is always `done`. `actor` is who asked ("person:5", "key:3"), `request` the
    SHA-256 of its method, address and body, `answer` the JSON that was sent back. `item`: the
    answer was too large, so it is read again from the item with this id."""

    actor = models.CharField(max_length=40)
    key = models.CharField(max_length=64)
    module = models.CharField(max_length=40)
    request = models.CharField(max_length=64)
    done = models.BooleanField(default=False)
    answer = models.TextField(blank=True)
    item = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["actor", "key"], name="kept_answer_key_unique")
        ]

    def __str__(self):
        return f"{self.module} answer {self.pk}"


# The lock's key is one 64-bit hash of this text and the website's schema, distinct
# from the other advisory keys (takeone.media.upload:, provisioning).
LOCK_NAMESPACE = "takeone.modules:"


def lock_website_modules() -> None:
    """Serialize every change to this website's modules (switches, settings, prefix
    conflicts) until the current transaction ends. Call it first inside the
    transaction, before any check, so checks and writes are one step: what was read before
    the lock is read again (states.forget)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s || current_schema(), 0))",
            [LOCK_NAMESPACE],
        )
    states.forget()
