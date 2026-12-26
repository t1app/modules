"""The owner-facing texts of the account's card in Settings (its declaration and the status
answer)."""

CONNECTED = "Stripe is connected."
CANCELLED = "You cancelled connecting Stripe. Nothing was changed."
CONNECT_FAILED = "Connecting Stripe didn't work. Try again."
CONFIRM_DISCONNECT = "Disconnect Stripe? Customers won't be able to pay until you connect it again."
YOURS = "Taxes, delivery and refunds are yours: refund a payment in your Stripe dashboard."

ACCOUNT_STATES = (
    ("not_connected", "Not connected"),
    ("needs_details", "Stripe needs more details from you"),
    ("ready", "Ready to take payments"),
    ("restricted", "Stripe has restricted this account"),
    ("not_set_up", "Stripe isn't set up on this server"),
    ("own_key", "Using this server's Stripe key"),
)
