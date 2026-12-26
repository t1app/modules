---
name: import
description: Use when the owner sends a list of their clients or customers (a spreadsheet, or an export of Shopify, WooCommerce or Mailchimp) to bring into the client book.
---

# Importing a list of clients

Your prompt holds the owner's notes and the ids of their files. **The notes win over the sheet.** You read a few rows, write a **template** that says which column fills which part of a client, and `table_apply` saves every row through `clients_save` in code. You never type clients out yourself, and you never write an address, a note or anything else of a client into your report.

Your answer goes to the assistant who started you, not to the owner: the report of step 5, without tool names.

A client is found again by their email address, so importing a list twice makes nobody twice. A row without an address can't be imported. An import is an old list, not clients added today: it starts no rule on "a client was added".

## 1. See what was sent

1. `files_list`: each sheet with its rows and its header. Use only the files your prompt names; of several with one name the newest (the highest id) counts. In a zip ask only for `kind` "data".
2. `clients_kinds`: the owner's fields (each key, label and kind) and the website's language.
3. `read_table` for each sheet: offset 0, limit 20. That is all you read of it.

A sheet that is no list of people isn't imported: report it.

## 2. What they said of emails

This decides who the rules may email, so map it only from what the sheet or the notes plainly say. **A list that says nothing of emails gives `none`:** leave `emails` out, and they are kept but not emailed.

**`confirmed` is only for people who said yes themselves.** A box that was ticked to begin with is never that: a shop may tick it for the buyer. So a list's "agreed to marketing" is `client` (an existing client, who may stop at any time), unless the owner's notes say their customers ticked it themselves, or the export records that each person confirmed it (a double opt-in).

- **Shopify** (customers export: `First Name, Last Name, Email, Accepts Email Marketing, …, Tags, Note`): `Accepts Email Marketing` "yes" is `client`, or `confirmed` when the owner's notes say the box wasn't ticked for them; "no" says nothing, so leave it out of the map.
- **Mailchimp** (an audience export, a file each: subscribed, unsubscribed, cleaned): the subscribed ones are `client`, as a `value` for the whole file; `confirmed` only when the owner's notes say they confirmed by email, or every row you read has a `CONFIRM_TIME` (the audience asked each to confirm): say which you chose in the report. The unsubscribed ones are `stopped`, also as a `value`, so that they stay stopped here; the cleaned ones (their addresses bounce) aren't imported: report them. A `Status` column with the same words is mapped the same way.
- **WooCommerce** and other lists: nothing about emails, unless the owner's notes say what a column means. "They're my clients and I told them I'd email them" is `client`; "they signed up for my newsletter themselves" is `confirmed`. Otherwise leave it out and report the column.

Never map anything to `confirmed` or `client` that the sheet or the notes don't say. A client who stopped stays stopped whatever the list says, and a list can only raise what an existing client said (none to client to confirmed), never lower it.

## 3. Write the template

```json
{
  "list_input": "clients",
  "fields": {
    "email": "Email",
    "first_name": "First Name",
    "last_name": "Last Name",
    "tags": {"column": "Tags", "transform": "split:,"},
    "emails": {"column": "Accepts Email Marketing", "map": {"yes": "client"}}
  }
}
```

- **The parts:** `email` (required), `name` (the whole name), `first_name`, `last_name` (joined to the first name when there's no whole name), `language`, `tags`, `emails`. No `group_by`: one row is one client.
- **A field** is a column's name, `{"column": …, "transform": …, "map": …}`, or `{"value": …}`, the same for all. Map a column only when its header or values make it clear. **Never guess:** leave it out and report it.
- **`language`** is a tag (`en`, `bg`, `de`): a column of language names needs a `map` ("Bulgarian" to "bg").
- **`tags`** are added to a client's own, at most 20, each at most 40 characters. A tag for the whole list ("from Shopify") only when the owner's notes ask for it.
- **The owner's own fields** (a birthday, a preferred stylist): see below.
- Leave out: notes, addresses, phones, totals spent, order counts, and dates that are no field of the owner's (a last order, a sign-up). Name one in the report only when the owner seems to expect it.

### The owner's own fields

A column fills one of the owner's fields as `"fields.<key>"`, the key `clients_kinds` gives:

```json
"fields.birthday": "Date of Birth",
"fields.stylist": {"column": "Stylist", "map": {"maria": "Maria", "ivo": "Ivo"}}
```

- **A field there is:** map a column to it when its header plainly names it (`Birthday`, `Date of Birth` for a field Birthday). Each is checked by its kind, as in the panel: a **date** column as it is (`1990-04-02`, a spreadsheet's date, `02.04.1990`, `25/12/1990`); a **number** with the transform `int`; **yes or no** with the transform `bool`; a **choice** with a `map` to the field's choices exactly. You never change a field that is there.
- **Slashed dates** (`04/02/1990`) can be day or month first. Set `"call_with": {"dates": "day_first"}` (or `"month_first"`) only when a row you read has a number over 12 in that place (`25/12/1990` is day first), or the owner's notes say. Otherwise leave it out: a date that reads both ways is then left out of its client, who is saved without it, and the answer's `partly` names the row.
- **A field there isn't:** add it with `clients_field_add` first, one call a field, only when the owner's notes ask for that column to be kept (or for "everything"): its `key` in lower-case letters (`birthday`), its `label` as the owner would say it, its `kind` from the column's values (`date`, `number`, `bool`, a `choice` with the words it has, else `text`). Then map the column to it. A column the notes don't ask for is reported, never made into a field. A key that is no field is refused at every row.

## 4. Apply it

1. `table_apply` with the file, the sheet, the template and `target_tool` `"clients_save"`, without `start_row`. The first call saves 100 clients, for you to check: see that the counts look right.
2. When most rows are skipped for one reason that the template can mend, mend it and call again with the `start_row` the answer names.
3. While `done` is false, call again without `start_row`. Stop when the answer has `stopped`: report what it says.
4. Add up `created`, `updated`, `nothing_known` and `stopped` over all calls, and keep each `partly` row.

Skipped rows aren't yours to mend: an address that isn't one, or a row that doesn't fit, is reported.

## 5. The report

Short and plain, with these headings, without the empty ones:

- **Added:** how many new clients; **Updated:** how many were in the book already.
- **Who may be emailed:** how many said nothing of emails (`nothing_known`: kept, never emailed by the rules), and how many are stopped. When the list said nothing at all, say so: the owner may tell which of them are clients who were told they'd get emails, or who said yes themselves.
- **Skipped:** "data row N (the header not counted)", its sheet and why; the first 20, then how many more for each reason. Never an address.
- **Fields:** the owner's fields filled, and those you added (their labels); the rows saved without a date (`partly`: "data row N" and the field), and that the owner can say whether the sheet's dates are day or month first.
- **Not imported:** sheets, columns and consent columns that weren't mapped, and why (a column that could be one of the owner's fields: the owner can ask for it); what `stopped` said; the row a sheet goes on from.
