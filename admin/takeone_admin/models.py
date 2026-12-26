from django.db import models


class AdminSession(models.Model):
    """One browser signed in to this website's /admin (takeone_admin.sessions). It starts as a
    code, which buys the token once. Of the code, the token and the browser only the hash is
    here."""

    user_id = models.BigIntegerField()
    sign_in = models.CharField(max_length=64)  # what it stands on: contracts.platform
    code_hash = models.CharField(max_length=64, unique=True)
    browser_hash = models.CharField(max_length=64)
    # None: not bought yet. Many are, and "" may be there only once.
    token_hash = models.CharField(max_length=64, unique=True, null=True)  # noqa: DJ001
    # In the page, and on every request the page makes. Worth nothing without the cookie.
    page_key = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.user_id} since {self.created_at:%Y-%m-%d}"
