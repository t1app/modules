from django.conf import settings
from django.db import models


class SignInCode(models.Model):
    """A code that was emailed to an admin (takeone_server.sign_in): for one browser, a few
    minutes and a few tries."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    browser_hash = models.CharField(max_length=64)
    code_hash = models.CharField(max_length=64)
    tries = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"a code of {self.created_at:%Y-%m-%d %H:%M}"
