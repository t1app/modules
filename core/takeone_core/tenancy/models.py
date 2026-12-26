from django.core.exceptions import ValidationError
from django.db import models
from django_tenants.models import DomainMixin, TenantMixin

from .resolve import normalize_host
from .slugs import schema_name_for, validate_slug

PUBLIC_SLUG = "public"
PUBLIC_SCHEMA = "public"


class Tenant(TenantMixin):
    """One website. In multi mode each has its own Postgres schema.

    `slug` is the website's name and its address (<slug>.<base>), 1:1 and permanent.
    `title` is the human-friendly name, set later (by the assistant or in the website's
    settings), and may be empty until then.
    `ai_acts_live` is the owner's switch in Settings, General (ACTS_LIVE in
    takeone_core.contracts.tools): whether the AI may change what visitors and clients see
    right away. The AI never changes it.
    """

    class Status(models.TextChoices):
        PROVISIONING = "provisioning"
        ACTIVE = "active"
        SUSPENDED = "suspended"

    slug = models.CharField(max_length=30, unique=True, validators=[validate_slug])
    title = models.CharField(max_length=200, blank=True)
    description = models.TextField(max_length=500, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PROVISIONING)
    created_at = models.DateTimeField(auto_now_add=True)
    ai_acts_live = models.BooleanField(default=True, db_default=True)

    # Task 3 provisions schemas explicitly.
    auto_create_schema = False
    auto_drop_schema = False

    def __str__(self):
        return self.slug

    @property
    def display_name(self) -> str:
        """The title, or the name (the address) while there is no title."""
        return self.title or self.slug

    @property
    def is_public(self) -> bool:
        return self.schema_name == PUBLIC_SCHEMA

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.slug == PUBLIC_SLUG:
                # Only `ensure_public_tenant` creates this row; validate_slug rejects "public".
                self.schema_name = PUBLIC_SCHEMA
            else:
                validate_slug(self.slug)
                self.schema_name = schema_name_for(self.slug)
        else:
            # Slug and schema are fixed at creation: a change could point this tenant
            # at another business's (or a deleted tenant's leftover) schema.
            stored = (
                type(self)
                ._base_manager.using(self._state.db)
                .filter(pk=self.pk)
                .values_list("slug", "schema_name")
                .first()
            )
            if stored is not None and stored != (self.slug, self.schema_name):
                raise ValidationError("A tenant's slug and schema can't change.")
        super().save(*args, **kwargs)


class Domain(DomainMixin):
    """A hostname served by a tenant. Phase 0-1: only <slug>.<base> and platform hosts."""

    def save(self, *args, **kwargs):
        self.domain = normalize_host(self.domain)
        super().save(*args, **kwargs)


class Visit(models.Model):
    """A website asked for one of its sweeps to run at `due` (tenancy.visits, which alone
    writes it). One per website and sweep."""

    schema_name = models.CharField(max_length=63)
    reason = models.CharField(max_length=100)  # the sweep: "<module>.<its name>"
    # The earliest time asked for; none while a visit runs and nobody has asked since.
    due = models.DateTimeField(null=True)
    # A visit is running. After this time its worker counts as dead.
    claimed_until = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["schema_name", "reason"], name="one_visit_per_reason")
        ]
        indexes = [models.Index(fields=["due"])]

    def __str__(self):
        return f"{self.schema_name} {self.reason}"
