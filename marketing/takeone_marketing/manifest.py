"""The marketing module's manifest: its public tables, its addresses at a host's root (the
apps' return and their webhooks) and the apps' OAuth clients."""

from collections.abc import Mapping

from takeone_core.manifest import Manifest


def _settings(environ: Mapping[str, str]) -> dict[str, object]:
    def value(name: str) -> str:
        return environ.get(name, "").strip()

    return {
        # Mailchimp's OAuth app of this platform (providers/mailchimp/): registered at
        # https://admin.mailchimp.com/account/oauth2/, its redirect URI being
        # https://<platform host>/app/marketing/mailchimp/return. Without both, Mailchimp
        # isn't offered.
        "TAKEONE_MAILCHIMP_CLIENT_ID": value("TAKEONE_MAILCHIMP_CLIENT_ID"),
        "TAKEONE_MAILCHIMP_CLIENT_SECRET": value("TAKEONE_MAILCHIMP_CLIENT_SECRET"),
        # Klaviyo's OAuth app (providers/klaviyo/), its redirect URI
        # https://<platform host>/app/marketing/klaviyo/return. Brevo needs nothing: the owner's
        # own key connects it.
        "TAKEONE_KLAVIYO_CLIENT_ID": value("TAKEONE_KLAVIYO_CLIENT_ID"),
        "TAKEONE_KLAVIYO_CLIENT_SECRET": value("TAKEONE_KLAVIYO_CLIENT_SECRET"),
    }


MANIFEST = Manifest(
    app="takeone_marketing",
    # Which website an app's webhook is for, and the connect states' nonces.
    public_apps=("takeone_marketing.routing",),
    platform_urls="takeone_marketing.urls",  # the apps' return and their webhooks
    website_urls="takeone_marketing.hook_urls",  # the webhooks, on a self-host's one website
    # The apps' webhooks (views.py): the secret in the address is the authority.
    gate_public=(r"/hooks/marketing/[a-z0-9-]{1,40}/",),
    settings=_settings,
    # A client id in the shell never reaches a real service: none in tests.
    tests={
        "TAKEONE_MAILCHIMP_CLIENT_ID": "",
        "TAKEONE_MAILCHIMP_CLIENT_SECRET": "",
        "TAKEONE_KLAVIYO_CLIENT_ID": "",
        "TAKEONE_KLAVIYO_CLIENT_SECRET": "",
    },
)
