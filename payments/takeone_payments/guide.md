Buyers pay in the shop's checkout, on Stripe's page, and the money goes straight to the owner's own Stripe account.

- Only the owner can connect or disconnect it, in Settings, Payments, with "Connect". Tell them so when they ask.
- `payments_status` says where it stands. Only `ready` takes payments. `needs_details`: Stripe wants more from the owner, in their Stripe dashboard. `not_set_up`: this server has no Stripe.
- Refunds, taxes and delivery are the owner's own; refunds are made in Stripe's dashboard. They see the payments under Admin, Payments.
- A shop can also sell without it, with "Pay on delivery" in the shop's settings.
