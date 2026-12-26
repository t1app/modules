"""The mail module's manifest: its public table, the webhooks' address and the platform's
sender."""

from collections.abc import Mapping

from takeone_core.manifest import Manifest


def _settings(environ: Mapping[str, str]) -> dict[str, object]:
    def value(name: str, default: str = "") -> str:
        return environ.get(name, "").strip() or default

    return {
        # The platform's sender: "smtp" (core's own, EMAIL_HOST and friends) or a provider's
        # name (providers/<name>/), with the key of its account (as that provider's `key_help`
        # says) and the secret that signs its webhook: for Amazon SES, the ARN of the SNS topic
        # (or several, separated by spaces or commas) whose messages are taken. Without a key,
        # SMTP.
        "TAKEONE_SENDER": value("TAKEONE_SENDER", "smtp").lower(),
        "TAKEONE_SENDER_KEY": value("TAKEONE_SENDER_KEY"),
        "TAKEONE_SENDER_WEBHOOK_SECRET": value("TAKEONE_SENDER_WEBHOOK_SECRET"),
    }


MANIFEST = Manifest(
    app="takeone_mail",
    # Which website a provider's message belongs to (webhooks arrive with none).
    public_apps=("takeone_mail.routing",),
    platform_urls="takeone_mail.urls",  # the providers' webhooks
    website_urls="takeone_mail.urls",  # the same on a self-host's one website
    # The providers' webhooks (views.py): the signature is the authority.
    gate_public=(r"/hooks/mail/[a-z0-9-]{1,40}/",),
    settings=_settings,
    # A key in the shell never reaches a real service: core's SMTP (the test backend) in tests.
    tests={
        "TAKEONE_SENDER": "smtp",
        "TAKEONE_SENDER_KEY": "",
        "TAKEONE_SENDER_WEBHOOK_SECRET": "",
    },
)
