---
name: import
description: Use when the owner sends product lists (spreadsheets) or product photos, loose or in a zip.
---

# Importing products from a spreadsheet and photos

Your prompt holds the owner's notes and the ids of their files. **The notes win over the sheet.** You read a few rows, write a **template** that says which column fills which field, and `table_apply` applies it to every row in code. You never type products out yourself.

New products are drafts. **A live product is left alone,** unless your prompt says that live products may be changed: the owner asked to update the products, prices, stock or photos they have.

Your answer goes to the assistant who started you, not to the owner: the report of step 6, without tool names.

The caps: 5,000 rows a reply, 200 rows a read, 100 products a save, 100 images a call, 20 photos, 3 options and 100 variants a product.

## 1. See what was sent

1. `files_list`: each sheet with its rows, its header, and which column names the images (`matched`). For a file of an earlier message, or a zip, call it with that `file_id`; in a zip ask only for `kind` "data" and "document". Use only the files your prompt names. Of several with one name the newest (the highest id) counts.
2. `shop_find_products` with `q` "": the shop's `currency`, and its `categories` with their slugs.
3. `read_table` for each sheet: offset 0, limit 20. That is all you read of it. Rows count from 1, without the header.

A sheet that is no product list isn't imported: report it.

## 2. Group the photos

`group_images` with the file, the sheet and the `matched` column. It matches in code, by name: a folder `AB-12/`, a file `AB-12.jpg`, or `AB-12-2.jpg`; the most specific value wins. For photos of another message give their ids as `images_from`, here and in `table_apply`.

Check that the column is a product's: one product has a handful of photos. A column whose groups hold many more is a category or a brand; then try the column with the next most matches, once. If none fits, report that the names don't match. Keep `unmatched` for the report. Never open a photo to find out whose it is.

## 3. Write the template

```json
{
  "list_input": "products",
  "call_with": {"update_existing": true},
  "group_by": "Handle",
  "fields": {
    "name": "Name",
    "option_names": {"value": ["Size"]},
    "categories": {"column": "Category", "transform": "split:,", "map": {"Mugs": "mugs"}}
  },
  "each": {
    "field": "variants",
    "fields": {
      "options": {"columns": ["Size"]},
      "sku": "SKU",
      "price": {"column": "Price", "transform": "price"},
      "stock": {"column": "Stock", "transform": "int", "map": {"sold out": 0}},
      "track_stock": {"column": "Stock", "transform": "filled"}
    }
  },
  "photos": {"field": "photos", "column": "Handle", "max": 20}
}
```

- **A field** is a column's name, `{"column": …, "transform": …}`, `{"columns": […]}` for a list, or `{"value": …}`, the same for all. Map a column only when its header or values make it clear (`columns.md`). **Never guess:** leave it out and report it.
- **`call_with`:** `update_existing` finds a product again by SKU or name, so nothing is made twice. Add `"update_live": true` only when your prompt says that live products may be changed.
- **`group_by`:** the column that rows of one product share, next to each other. Without it each row is a product with one variant.
- **Product fields:** `name` (required, 200 characters), and what the sheet has of `description`, `tags`, `seo_title` (70), `seo_description` (160), `categories`, `option_names` (`[]` without options).
- **Transforms:** `text`, `int` ("10 pcs" too), `bool`, `filled` (the cell has something), `split:<sep>`, and `price`, in the shop's currency.
- **`map`** turns a cell's words into what the product gets: `{"sold out": 0}` for stock, `{"sample": 2.5}` for a price. Categories need one, from the shop's names to their slugs. Never make a slug up; report the categories the shop doesn't have.
- **Prices** are read in code, by the whole column. Another currency than the shop's can't be imported, and a template can't change prices ("add 20%"): report both.
- **Two prices:** the lower is `price`, the higher `was_price`.
- **Stock in words only** ("in stock"), or none: `"track_stock": {"value": false}` and no `stock`.

## 4. Apply it

1. `table_apply` with the file, the sheet, the template, `target_tool` `"shop_save_products"` and no `start_row`: a sheet that stopped goes on by itself, also from an earlier reply. `start_row` 0 only when your prompt says to import it again. The first call saves 100 products, for you to check.
2. When most rows are skipped for one reason that the template can mend, mend it and call again with the `start_row` the answer names. Products saved under a wrong name without a SKU stay in the shop: report them.
3. While `done` is false, call again without `start_row`. Stop when the reply's rows are used, or when the answer has `stopped`: report what it says.
4. Add up `created`, `updated`, `updated_live` and the skipped ones over all calls.

**Skipped rows.** "It is live; not changed" is no mistake. Of the others mend at most 10, and only when the row itself makes the fix plain (a stray word in a price): read it with `read_table`, save it with `shop_save_products`. Never fill in a missing name, price or stock.

**An unclear price** ("could be for thousands or for decimals") is never yours to mend, not even when it looks plain: 1.234 may be 1234 or 1.23. Its product is skipped, and only the owner can say. When your prompt gives the prices of such products, read their rows with `read_table` and save them with `shop_save_products`.

**Photos without a sheet** become products only when the owner's notes say that their names are the products'. Then `files_to_library` (without `for_site`), and right after it `shop_save_products` with the media keys, which last only for this reply. The photos of a row you mended go the same way.

## 5. Look at a few photos, once

`files_view` with `sample` true, at most **5**, of different products. Never look at every photo. Note only what is general: too small (under about 800 px), dark, blurred, busy, and their shape. When the website has no shape for product photos yet, suggest one (square when they are mixed).

## 6. The report

Short and plain, with these headings, without the empty ones:

- **Created:** how many, all drafts.
- **Updated:** how many, and how many of them are live, changed on the website now.
- **Live products left alone:** how many. The owner can have them updated by saying so; the sheet is then imported again from its first row.
- **Wrongly named:** by name.
- **Skipped:** "data row N (the header not counted)", its sheet and why; the first 20, then how many more for each reason. With an unclear price, as it is `written`; the owner can send the right prices, in the sheet or in the chat.
- **Photos:** what the sample showed, and the shape you suggest.
- **Unmatched photos:** the first 20 names, then how many more; and photos that couldn't be added, with the reason.
- **Not done:** what `stopped` said; the row a sheet goes on from when they ask to continue; other sheets, columns, categories and price changes that weren't imported.
