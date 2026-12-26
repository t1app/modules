"""A website's visitors (the tenant schema: one website's visitors are its own).

A `Visitor` is the profile; each `Identity` is one way to sign in to it (a method and what the
method knows the person by). A method's own tables are in its folder (`methods/<name>/models.py`;
apps.py loads them). Session tokens are stored only as hashes. No foreign key leaves this
module's tables (the sharding rule)."""

from django.db import models
from django.db.models import Q


class Visitor(models.Model):
    # Normalised (stripped, lower-case) and proved to be theirs (methods.base.Proof); optional,
    # since a method may know no email, and unique when present.
    email = models.EmailField(max_length=254, null=True, blank=True)  # noqa: DJ001
    name = models.CharField(max_length=100, blank=True, default="")
    # A lower-case primary language tag ("bg"), service.language_tag; "": the website's own.
    language = models.CharField(max_length=10, blank=True, default="", db_default="")
    created = models.DateTimeField(auto_now_add=True)
    last_sign_in = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["email"],
                condition=Q(email__isnull=False),
                name="visitors_visitor_email_unique",
            )
        ]

    def __str__(self):
        return f"Visitor {self.pk}"


class Identity(models.Model):
    visitor = models.ForeignKey(Visitor, on_delete=models.CASCADE, related_name="identities")
    method = models.CharField(max_length=40)
    subject = models.CharField(max_length=254)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["method", "subject"], name="visitors_identity_method_subject_unique"
            )
        ]

    def __str__(self):
        return f"{self.method} identity {self.pk}"


class VisitorSession(models.Model):
    """A signed-in browser: the SHA-256 of its token, never the token."""

    visitor = models.ForeignKey(Visitor, on_delete=models.CASCADE, related_name="sessions")
    token_hash = models.CharField(max_length=64, unique=True)
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField(db_index=True)
    last_used = models.DateTimeField()

    def __str__(self):
        return f"Visitor session {self.pk}"
