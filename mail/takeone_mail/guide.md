# Mail

The website's emails (to visitors, to clients, to the owner) leave through take.one's own sender,
or, once the owner connects one, through the owner's own account at a mail service (Resend), from
an address on their own domain.

- `mail_status` says which one is used now, and where the account stands: `not_connected`,
  `pending` (the domain's DNS records aren't all there yet), `verified`, `failed`, or `refused`
  (the service refused the key; take.one's sender is used meanwhile).
- **You never connect, check or disconnect an account, and you never ask for or repeat a key.**
  The owner does it in Settings, Mail: switch Mail on, press Connect, paste the API key from
  their account and the address to send from; then add the DNS records the card lists at their
  domain's provider, and press Check. Point them there, and help with the DNS records if asked.
- If they paste a key into the chat, say that it is better kept out of the chat, that they
  should paste it in Settings, Mail instead, and that they may want to make a new one.
