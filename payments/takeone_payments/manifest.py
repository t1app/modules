"""The payments module's manifest: its public table, its addresses at a host's root and the
server's payment settings."""

from collections.abc import Mapping

from takeone_core.manifest import Manifest


def _settings(environ: Mapping[str, str]) -> dict[str, object]:
    def value(name: str) -> str:
        return environ.get(name, "").strip()

    return {
        # The payment providers this server offers (providers/).
        "TAKEONE_PAYMENT_PROVIDERS": ["takeone_payments.stripe.StripeProvider"],
        # Stripe (stripe.py): the platform's secret key, its Connect OAuth client id (empty:
        # own-key mode, the key's own account collects) and the signing secret of the
        # webhook for connected accounts.
        "SHOP_STRIPE_SECRET_KEY": value("SHOP_STRIPE_SECRET_KEY"),
        "SHOP_STRIPE_CONNECT_CLIENT_ID": value("SHOP_STRIPE_CONNECT_CLIENT_ID"),
        "SHOP_STRIPE_WEBHOOK_SECRET": value("SHOP_STRIPE_WEBHOOK_SECRET"),
        # A dotted path to the HTTP client class StripeClient uses (empty: Stripe's own).
        "TAKEONE_STRIPE_HTTP_CLIENT": value("TAKEONE_STRIPE_HTTP_CLIENT"),
    }


MANIFEST = Manifest(
    app="takeone_payments",
    # Which website a provider's account belongs to (webhooks arrive with none).
    public_apps=("takeone_payments.routing",),
    platform_urls="takeone_payments.urls",  # the provider's return and webhook
    website_urls="takeone_payments.webhook_urls",  # the webhook
    # The providers' webhooks (views.py): the signature is the authority.
    gate_public=(r"/payments/[a-z0-9-]{1,40}/webhook",),
    settings=_settings,
    # Keys in the shell must not reach the real Stripe: no keys, and every StripeClient gets
    # a fake HTTP client (tests that need keys and answers set their own).
    tests={
        "SHOP_STRIPE_SECRET_KEY": "",
        "SHOP_STRIPE_CONNECT_CLIENT_ID": "",
        "SHOP_STRIPE_WEBHOOK_SECRET": "",
        "TAKEONE_STRIPE_HTTP_CLIENT": "takeone_payments.stripe_testing.FakeStripeHTTP",
    },
)
