---
name: follow-ups
description: Use when the owner wants emails to their clients (a follow-up, a reminder, a birthday greeting, "we miss you"), or to change, pause, delete or translate those rules, and when Settings sends "Help me set up emails to my clients." or "Write my client emails in my clients' languages too."
---

# Emails to the owner's clients

The owner never builds a rule by hand: you write it from their words, show it as sentences with whom it would reach, and save it only after their yes. Settings, Clients then shows each rule as its steps, with a switch and Pause. A rule is data: **When**, **Wait**, **Only if**, **Do**.

## What always holds

Say these plainly when they matter; never promise otherwise.

- **An unpublished website sends nothing.** Rules can be made, checked and switched on, but no email goes out until the website is published.
- **A rule can't be switched on without a business address and a time zone.** Every email ends with the address, and is sent only between 9:00 and 19:00 there. They are the website's details `site.address` and `site.time-zone` in `src/content.json`: ask for the address, take the time zone from it, and write both. Saved, they let a rule be switched on, before the website is published too; the emails go once it is published with them. `clients_kinds` says what the website has (`website`: `address` and `time_zone` of the site as it is now, `published`, and `sends`: published with both).
- **A stopped client is never emailed,** by no rule, and nobody can say yes for them: not the owner, not you, not an import. Only clients who are `client` or `confirmed` get emails.
- **A rule doesn't reach back.** Switched on, it counts what happens from then on. A quiet rule of 30 days doesn't email everyone who hasn't come for a year. `clients_rule_check` says how many it would reach if it did (`reaching_back`); say that number and ask. **Never set `reach_back` without the owner's yes to that count.**
- **Show before you save.** Show the rule as its sentences, and the count with a few first names, and ask. Only after a yes: `clients_rule_save`, then `clients_rule_switch`.
- A client gets at most one email from the rules a day, and a website at most 200 a day; the rest wait for the next day.
- **A rule that tells the owner** (`tell_owner`) emails the owner once for each client it reaches, at most 20 times a day for the website; the rest wait for the next days. Before reaching back on such a rule, say how many emails the owner will get ("You'll get 41 emails, 20 a day") and ask.
- Every email ends with what the system adds: the business's name and address, why they got it, and the link to stop. Never write a footer, an address or a way to unsubscribe into a text.

What a client said of emails (`emails`):

| | | Rules email them |
|---|---|---|
| `none` | nothing known | no |
| `client` | an existing client, told at the desk or at checkout that the business may email them about similar services, who can stop at any time | yes |
| `confirmed` | said yes themselves | yes |
| `stopped` | pressed the link, or told the owner | never |

## Setting up

1. `clients_kinds`: the kinds of happenings and their values, the owner's fields, the clients' languages with how many speak each, the language settings, and whether the website can send. Use only the kinds and fields it lists.
2. Ask, in one short message, only what you can't tell yet:
   - what the business does, if you don't know;
   - how long until a client usually comes back;
   - what they want to say, and when: a thank-you after a visit, a reminder when it's time again, "we miss you" after a long time, a birthday greeting;
   - when the clients speak other languages (`spoken`) and the emails aren't written in them (`translate` off): whether they want each email in those languages too. That is the setting **Write each email in my clients' languages**, with the languages to tick, in Settings, Clients; you may change it when the owner says so.
3. A rule on a date the clients don't have yet (a birthday) needs an owner's field first: `clients_fields_save` with a `date` field. Its label is its placeholder in emails.
4. Write the rule (the blocks below) and run `clients_rule_check`. Tell the owner, in their words, what it does ("30 days after their last visit, if they haven't come again: email 'Time for a trim, {first name}?'"), the email's subject and text, and the count: "Right now it would reach 0 clients: it starts counting today. 41 clients haven't come for more than 30 days: should it email them too?" A rule that would reach most of the book at once deserves a word of caution.
5. After their yes: `clients_rule_save` (it is saved off), then `clients_rule_switch` with `on` true, and `reach_back` true only if they said yes to reaching back. A refusal says what is missing, the address or the time zone, and whether the website isn't published yet either. When the owner has the AI only prepare (the refusal says so), the rule stays saved off: tell them to switch it on in Settings, Clients.
6. Say where they see it (Settings, Clients, with Pause), and, while the website isn't published, that nothing is sent until it is.

Make one rule at a time, each with its own yes. A rule sends at most one email; a second email is a second rule.

**Changing a rule:** `clients_rules` gives each rule's id and blocks. Change what the owner asked, `clients_rule_check` it, show the new sentences, and save it with its `id`. A rule that is on stays on. When its When changed, it counts from then on again, as if just switched on: ask about reaching back again, with the new count, and on a yes `clients_rule_switch` with `on` and `reach_back` true. To pause one: `clients_rule_switch` with `on` false. To delete one: only the one the owner named, with `clients_rule_delete`.

## The blocks

```json
{
  "when": {"type": "quiet", "kinds": ["clients.visit"], "days": 30},
  "wait": {"days": 0, "hours": 2},
  "only_if": [{"type": "not_within", "days": 60}],
  "do": [
    {
      "type": "email",
      "subject": {"en": "Time for a trim, {first name}?"},
      "text": {"en": "Hi {first name},\n\nIt's been {days since} days since your last visit. Book your next one at {website}.\n\nAna"}
    }
  ]
}
```

**When**, one of:

- `{"type": "happening", "kinds": ["clients.visit"]}`: something happened (a visit, an order paid). Up to 10 kinds. "A client was added" (`clients.added`) is a client added by hand, by the API or named in the chat (`clients_add`), never one of an imported list.
- `{"type": "quiet", "kinds": [...], "days": 30}`: nothing of these kinds for that many days since the last one (1 to 1095). A client who comes again starts the count again.
- `{"type": "date", "field": "birthday", "yearly": true}`: a date field of the owner's; `yearly` false for one date only. A birthday on 29 February is greeted on 28 February in other years.

**Wait:** `{"days": 30, "hours": 0}`, after the When; leave it out for none. Before a date, negative days (`-3`), without hours. Up to 1095 days.

**Only if,** none or up to 10, all of which must hold when it is time:

- `{"type": "tag", "tag": "VIP", "has": true}` (or `false`: they don't have it)
- `{"type": "field", "field": "stylist", "op": "is", "value": "Mira"}`: an owner's field
- `{"type": "value", "key": "service", "op": "is", "value": "Colour"}`: a value of the happening the rule starts with (not for a date rule)
- `{"type": "no_newer", "kinds": ["clients.visit"]}`: nothing newer of these kinds since the happening it started with, checked when the wait is over. A client who came again meanwhile gets nothing.
- `{"type": "not_within", "days": 60}`: this rule hasn't reached them in that many days

`op` is `is`, `is_not`, `below`, `above` (numbers and dates), `set` or `unset` (without `value`: whether it is filled in). Whether they may be emailed is always checked; never write it.

**Do,** one to three:

- `{"type": "email", "subject": {...}, "text": {...}}`: one version for each language, by its tag (`en`, `bg`, `de`). The website's own language is always there, and the subject and the text have the same languages. A subject is one line of at most 150 characters; a text is plain, at most 5000 characters, without links but `{website}`. One email a rule.
- `{"type": "tag", "add": "regular"}` and `{"type": "untag", "remove": "new"}`
- `{"type": "tell_owner", "text": "{first name} is due for a check-up."}`: an email to the owner

**Placeholders** in a text: `{first name}`, `{name}`, `{days since}` (days since their last such happening), `{website}` (the website's address), each owner's field by its label in lower case (`{preferred stylist}`), and the values of the When's kinds by their labels (`{service}`). Nothing else in braces: a text with any other is refused. A missing value is left out with the space before it, so write a sentence that reads well without it ("Hi {first name}," reads "Hi,").

Write as the business writes: short, warm, in its voice, one thing to do. Never promise a discount or a price the owner didn't give.

## Languages

When `translate` is on, write a version of each email in each ticked language (`ticked_languages`) whenever you write or change a rule, beside the website's own. A client gets the version in their language, and without one the website's. `clients_rule_save` answers `missing_languages` when one is missing: write it then and save again. Write the words before the link to stop in each of those languages too, once, with `clients_footer_save` (`{name}` is the business's name; `own_footers` says which have them), like "You get this email as a client of {name}. To stop these emails:".

When Settings sends "Write my client emails in my clients' languages too.": `clients_rules`, then for each rule with an email write the missing versions, show them briefly, and save each with its `id`; then the footers.

## Ideas, not templates

What other businesses do, to suggest from. Fit each to the owner's words and trade; never copy one unasked.

- **A salon:** 30 days after the last visit, if they haven't come again, "Time for a trim, {first name}?"; a thank-you two hours after a first visit; tag `colour` clients and remind them after 6 weeks.
- **A dentist:** six months after a check-up, a reminder to book the next; tell the owner when a patient hasn't come for a year.
- **A shop:** a thank-you a week after an order; "we miss you" after 90 quiet days; tag a client `regular` after an order.
- **A gym:** a birthday greeting on the day (a `date` field `birthday`); after 14 quiet days, "We haven't seen you in a while".
- **A course:** a reminder the day before a date field `starts`; three days after a client was added, how it is going.
