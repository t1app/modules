# Marketing: keeping the client book in step with a marketing app

The owner connects a marketing app (Mailchimp, Klaviyo, or Brevo with its API key) in
**Settings, Marketing**, and chooses the list to keep in step. Then the client book and the list keep in step by themselves, in the
background, both ways:

- **People and their consent.** Clients who may be emailed are added to the list; a stop on
  either side is a stop on both, within minutes. Someone subscribed in the app becomes a
  client here, but never one who stopped here: a stop is final.
- **A client deleted here** is deleted in the app too, and never brought back from it.
- **Tags** go to the app; the app's tags come only with the people it brings in.
- **Happenings** (an order paid, a visit) go to the app as its events, named after their
  kind ("shop" and "order paid" joined by an underscore), so the owner's automations there
  keep working.

`marketing_status` says how it stands. You never connect, choose the list or disconnect:
those are the owner's, in Settings, Marketing (the app's access is never yours). When the
owner asks, point them there.

**Who sends the follow-ups.** Once a list is kept in step, Settings, Clients says whether the
follow-up emails come from the rules here or from the app's automations: never both, so a
client never gets two. With the app, the rules here that email send nothing (their cards say
so). Change it with `clients_follow_ups_from` only on the owner's clear word, and say first
that the automations on the other side should be set up (or turned off) to match. While the
website's switch over the AI's live actions is off, the owner chooses it themselves in
Settings, Clients.
